package com.xern.xrnhub.data

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentSender
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.IntentCompat
import androidx.core.content.pm.PackageInfoCompat
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable

/**
 * xrnkey's updates and xrnpi's, through this app. xrnpi's are the keyboard's in every way but where they
 * are kept ([PianoUpdater]). The keyboard has no network permission at all, so this app
 * fetches its releases from the hub (`GET api/keyboard/update`, which xrnkey's release script
 * publishes), shows "Keyboard update ready" on the Apps page when one is newer than the keyboard on
 * this phone, and on a tap downloads it, checks its SHA-256 and gives it to Android's installer.
 * Android shows its own confirmation, and installs it only if it's signed with the key of the
 * keyboard already here. Once this app has installed the keyboard, Android 12 and later may let later
 * updates through without asking (USER_ACTION_NOT_REQUIRED).
 */
const val KEYBOARD = "com.xern.xrnkey"
const val PIANO = "com.xern.xrnpi"
private const val KEYBOARD_RELEASES = "api/keyboard/update"
const val MAX_APK_BYTES = 200L * 1024 * 1024
private val APK_NAME = Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,80}\\.apk")
private val SHA256 = Regex("[0-9a-f]{64}")

/** What the hub says of the newest release: app.json as the release script wrote it. */
@Serializable
data class KeyboardRelease(
    val versionCode: Long = 0,
    val versionName: String = "",
    val apk: String = "",
    val size: Long = 0,
    val sha256: String = "",
)

/** A release this app can download: a plain file name, a size and a SHA-256. Null otherwise. */
fun usable(release: KeyboardRelease?): KeyboardRelease? = release?.takeIf {
    it.versionCode > 0 && APK_NAME.matches(it.apk) && it.size in 1..MAX_APK_BYTES && SHA256.matches(it.sha256)
}

/**
 * The release to offer, or null: one newer than the keyboard on this phone, by versionCode, the only
 * thing Android takes as an update. Not when the keyboard isn't on this phone at all.
 */
fun keyboardUpdate(release: KeyboardRelease?, installedCode: Long?): KeyboardRelease? {
    val offered = usable(release) ?: return null
    if (installedCode == null) return null
    return offered.takeIf { it.versionCode > installedCode }
}

fun sha256Of(file: File): String {
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().use { input ->
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            digest.update(buffer, 0, n)
        }
    }
    return digest.digest().joinToString("") { "%02x".format(it) }
}

/** Why a download mustn't go to the installer, or null: it must be app.json's size and SHA-256. */
fun downloadProblem(file: File, release: KeyboardRelease): String? = when {
    !file.isFile -> "Download missing"
    file.length() != release.size || sha256Of(file) != release.sha256 -> "Download damaged"
    else -> null
}

fun readyWords(release: KeyboardRelease, app: String = KEYBOARD): String =
    "${if (app == KEYBOARD) "Keyboard update" else "Update"} ready · ${release.versionName}"

/**
 * The update still to offer once the installer has put [putIn] in: a release at or below it is on
 * the phone now, though what's installed is read again only when the app next comes to the front.
 */
fun stillOffered(offer: KeyboardRelease?, putIn: Long?): KeyboardRelease? =
    offer?.takeUnless { putIn != null && it.versionCode <= putIn }

/** What a tap on the update does: nothing while one runs, Android's question again while it waits for an answer, else a new try. */
enum class Tap { NOTHING, ASK_AGAIN, START }

fun tapDoes(state: Install, question: Boolean): Tap = when {
    state == Install.Downloading || state is Install.Fetching || state == Install.Installing -> Tap.NOTHING
    state == Install.Waiting && question -> Tap.ASK_AGAIN
    else -> Tap.START
}

/** The update row's button. */
fun tapWords(state: Install, question: Boolean): String = when (tapDoes(state, question)) {
    Tap.NOTHING -> "…"
    Tap.ASK_AGAIN -> "Confirm"
    Tap.START -> "Install"
}

/** Waits between tries of a download that broke off: on mobile data it often comes back in a minute. */
val DOWNLOAD_WAITS_MS = listOf(2_000L, 5_000L, 15_000L, 30_000L, 60_000L)
private const val SPARE_BYTES = 8L * 1024 * 1024 // room left beside the APK, and for copying it to the installer

/** A failure worth another try: the network, or the server for a moment (a restart behind Funnel). */
private fun passing(e: HubProblem): Boolean =
    e is DownloadStalled || e is DownloadBroke || e is Unreachable || (e is Refused && e.code in 500..599)

/**
 * The release's APK in [dir], from what's already there when it's whole. A download that breaks off
 * keeps its part and resumes from it after each of [waits], and a part that comes out damaged is
 * fetched again once from the start. [room] is the free space where it's written.
 */
suspend fun fetchRelease(
    hub: Hub, dir: File, release: KeyboardRelease, waits: List<Long> = DOWNLOAD_WAITS_MS,
    readTimeoutMs: Int? = null, room: () -> Long = { dir.usableSpace }, releases: String = KEYBOARD_RELEASES, progress: (Long) -> Unit = {},
): File {
    dir.mkdirs()
    val file = File(dir, release.apk)
    if (downloadProblem(file, release) == null) return file
    val part = File(dir, "${release.apk}.part")
    val tagFile = File(dir, "${release.apk}.etag")
    // One release is enough to keep, with the part of this one that broke off.
    dir.listFiles()?.filter { it != part && it != tagFile }?.forEach { it.delete() }
    if (part.length() > release.size) part.delete()
    var tries = 0
    var fresh = false
    while (true) {
        if (room() < release.size - part.length() + SPARE_BYTES) throw NoSpace()
        val tag = tagFile.takeIf { it.isFile && part.isFile }?.readText()?.trim()?.takeIf { it.isNotEmpty() }
        try {
            hub.download(
                "$releases/${release.apk}", part, release.size, tag,
                readTimeoutMs ?: DOWNLOAD_READ_TIMEOUT,
                onStart = { etag -> if (etag != null) tagFile.writeText(etag) else tagFile.delete() },
                onBytes = progress,
            )
        } catch (e: HubProblem) {
            if (!passing(e) || tries >= waits.size) throw e
            delay(waits[tries++])
            continue
        }
        val problem = downloadProblem(part, release)
        if (problem == null) break
        part.delete()
        tagFile.delete()
        if (fresh) throw IOException(problem)
        fresh = true // once more, from nothing
    }
    tagFile.delete()
    if (!part.renameTo(file)) throw IOException("couldn't keep it")
    return file
}

/** A failed install as the Apps page says it: short, and what actually happened. */
fun failedWords(e: Exception): String = when (e) {
    is SignedOut -> "Sign in again"
    is NotOwner -> "Not allowed for this device"
    is Refused -> "Server refused"
    is HubProblem -> e.message.orEmpty()
    else -> if (e.message == "Download damaged" || e.message == "Download missing") "Download damaged" else "Download failed"
}

/** Where an install stands, for the Apps page. */
sealed class Install(val words: String?) {
    data object Idle : Install(null)
    data object Downloading : Install("Downloading…")
    class Fetching(percent: Int) : Install("Downloading… $percent %")
    data object Installing : Install("Installing…")
    data object Waiting : Install("Waiting for you to confirm")
    data object Done : Install("Updated")
    class Failed(why: String) : Install(why)
}

val KeyboardUpdater = AppUpdater(KEYBOARD, KEYBOARD_RELEASES, "keyboard")
val PianoUpdater = AppUpdater(PIANO, "api/xrnpi/update", "piano")

/** One app this one installs: its [packageName], where the hub has its [releases], and the cache [folder] they come down to. */
class AppUpdater internal constructor(val packageName: String, private val releases: String, private val folder: String) {
    var state by mutableStateOf<Install>(Install.Idle)

    /** The versionCode the installer last put in, in this process: no longer to be offered. */
    var putIn by mutableStateOf<Long?>(null)
        internal set

    /**
     * Android's own question, kept while it waits for an answer: started from the installer's
     * broadcast, it's blocked without a word when the app isn't in front (switched away
     * mid-download), so a tap on Confirm asks it again from the app.
     */
    var question by mutableStateOf<Intent?>(null)
        private set

    /** Its versionCode on this phone, or null when it isn't installed. */
    fun installedCode(context: Context): Long? = try {
        val info = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.packageManager.getPackageInfo(packageName, PackageManager.PackageInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION")
            context.packageManager.getPackageInfo(packageName, 0)
        }
        PackageInfoCompat.getLongVersionCode(info)
    } catch (_: PackageManager.NameNotFoundException) {
        null
    }

    /** The hub's newest release, or null when it has none. */
    fun latest(hub: Hub): KeyboardRelease? = try {
        usable(docJson.decodeFromString(KeyboardRelease.serializer(), hub.get(releases)))
    } catch (e: Refused) {
        if (e.code == 404) null else throw e
    }

    /** Called from a tap: download, check, install. Its progress is [state]. */
    suspend fun install(context: Context, hub: Hub, release: KeyboardRelease) {
        val app = context.applicationContext
        if (tapDoes(state, question != null) == Tap.ASK_AGAIN && askAgain(app)) return
        if (!app.packageManager.canRequestPackageInstalls()) {
            // Android's own page for it; the next tap goes through.
            val _ = runCatching {
                context.startActivity(
                    Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${app.packageName}"))
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                )
            }
            state = Install.Failed("Allow xrnhub to install apps, then tap again")
            return
        }
        tracked { download(app, hub, release) }
    }

    /**
     * Runs a download and install that shows itself in [state]. One cancelled with the screen it was
     * started from (the app swiped away mid-download, its process kept) left the card on "Downloading…"
     * for good: a tap does nothing while one runs, and only the process ending reset it.
     */
    internal suspend fun tracked(work: suspend () -> Unit) {
        try {
            work()
        } catch (e: CancellationException) {
            // What the installer said since (waiting for you, done) stays.
            if (state == Install.Downloading || state is Install.Fetching || state == Install.Installing) state = Install.Idle
            throw e
        }
    }

    private suspend fun download(app: Context, hub: Hub, release: KeyboardRelease) {
        state = Install.Downloading
        val file = try {
            withContext(Dispatchers.IO) {
                fetchRelease(hub, File(app.cacheDir, folder), release, releases = releases) { got ->
                    val percent = (got * 100 / release.size.coerceAtLeast(1)).toInt().coerceIn(0, 100)
                    if ((state as? Install.Fetching)?.words != "Downloading… $percent %") state = Install.Fetching(percent)
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            state = Install.Failed(failedWords(e))
            return
        }
        state = Install.Installing
        val problem = withContext(Dispatchers.IO) {
            try {
                checkArchive(app, file, release) ?: run {
                    commit(app, file, release)
                    null
                }
            } catch (e: Exception) {
                "Couldn't install: ${e.message}"
            }
        }
        if (problem != null) state = Install.Failed(problem)
    }

    /** Why the file isn't this app's release, or null. Android checks the key itself. */
    private fun checkArchive(context: Context, file: File, release: KeyboardRelease): String? {
        @Suppress("DEPRECATION") // the flags overload is Android 13+
        val info = context.packageManager.getPackageArchiveInfo(file.path, 0) ?: return "Not an app"
        if (info.packageName != packageName) return "Not the right app"
        if (PackageInfoCompat.getLongVersionCode(info) != release.versionCode) return "Not the build the server named"
        return null
    }

    private fun commit(context: Context, file: File, release: KeyboardRelease) {
        val installer = context.packageManager.packageInstaller
        // An older try may still be waiting for an answer; only the newest may ask.
        installer.mySessions.filter { it.appPackageName == packageName }.forEach { old -> val _ = runCatching { installer.abandonSession(old.sessionId) } }
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(packageName)
            setSize(file.length())
            // Once this app installed it, Android 12 and later needn't ask every time.
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            }
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                session.openWrite("app.apk", 0, file.length()).use { out ->
                    file.inputStream().use { it.copyTo(out) }
                    session.fsync(out)
                }
                session.commit(KeyboardInstallResult.sender(context, id, packageName, release.versionCode))
            }
        } catch (e: Exception) {
            val _ = runCatching { installer.abandonSession(id) }
            throw e
        }
    }

    /** Android's question, from [KeyboardInstallResult]: kept, and asked at once if the app may. */
    internal fun waitFor(context: Context, confirm: Intent?) {
        state = Install.Waiting
        question = confirm
        askAgain(context)
    }

    /** Asks Android's question again; false when there's none to ask or it couldn't be shown. */
    private fun askAgain(context: Context): Boolean {
        val confirm = question ?: return false
        return runCatching { context.startActivity(Intent(confirm).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess
    }

    /** From [KeyboardInstallResult]: how it went, with the build it was ([versionCode], when it says). */
    internal fun finished(context: Context, status: Int, message: String?, versionCode: Long?) {
        if (settled(status, message, versionCode)) File(context.cacheDir, folder).deleteRecursively()
    }

    /** What the installer's last word leaves on the card; true when the app went in. */
    internal fun settled(status: Int, message: String?, versionCode: Long?): Boolean {
        question = null
        state = when (status) {
            PackageInstaller.STATUS_SUCCESS -> Install.Done
            PackageInstaller.STATUS_FAILURE_ABORTED -> Install.Failed("Not confirmed")
            else -> Install.Failed(message ?: "Android refused it")
        }
        if (status == PackageInstaller.STATUS_SUCCESS && versionCode != null) putIn = maxOf(putIn ?: 0, versionCode)
        return status == PackageInstaller.STATUS_SUCCESS
    }
}

/**
 * Where Android's installer says how it went. Not exported: only the installer, through the
 * PendingIntent [sender] makes, reaches it, so the confirmation it carries is the system's own.
 */
class KeyboardInstallResult : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val updater = if (intent.getStringExtra(EXTRA_PACKAGE) == PIANO) PianoUpdater else KeyboardUpdater
        when (val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            // A tap started this, but the download took a while: the app may not be in front any more.
            PackageInstaller.STATUS_PENDING_USER_ACTION ->
                updater.waitFor(context, IntentCompat.getParcelableExtra(intent, Intent.EXTRA_INTENT, Intent::class.java))
            else -> updater.finished(
                context, status, intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE),
                intent.getLongExtra(EXTRA_VERSION, 0).takeIf { it > 0 },
            )
        }
    }

    companion object {
        private const val EXTRA_VERSION = "com.xern.xrnhub.keyboardVersion"
        private const val EXTRA_PACKAGE = "com.xern.xrnhub.package"

        /** Where the installer answers for session [sessionId], which installs build [versionCode] of [packageName]. */
        fun sender(context: Context, sessionId: Int, packageName: String, versionCode: Long): IntentSender = PendingIntent.getBroadcast(
            context,
            sessionId,
            Intent(context, KeyboardInstallResult::class.java).putExtra(EXTRA_VERSION, versionCode).putExtra(EXTRA_PACKAGE, packageName),
            // Mutable: the installer writes the result into it.
            PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0),
        ).intentSender
    }
}
