package com.xern.xrnhub.data

import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.security.MessageDigest
import java.util.Base64
import java.util.zip.GZIPInputStream
import java.util.zip.GZIPOutputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * xrnpi's recordings, carried to the hub so a lost phone doesn't lose them. The piano has no network: it
 * lets this app, and only this app, read its recordings and put back ones it lacks (its TakesProvider,
 * behind a permission granted to this app's certificate).
 *
 * This phone's are what counts: a new or changed one is sent, and one deleted since the last round is
 * marked deleted on the hub, which keeps it 90 days more. What the hub has and this phone never had is
 * put back. Nothing on the phone is ever written over or deleted.
 *
 * The piano's store has an id, made with its files. A new id is a piano that is new or lost its data, not
 * one whose recordings were deleted, so nothing is marked deleted and all of the hub's come back.
 */
class PianoState(val id: String, val takes: Map<String, String>)

/** The piano on this phone; the recordings are the text of their files, by id. */
interface TakesPhone {
    /** Null when it won't answer. */
    fun state(): PianoState?

    /** Null when it's gone meanwhile. */
    fun read(take: String): ByteArray?

    /** False when it wouldn't take it. */
    fun put(take: String, text: ByteArray): Boolean
}

/** The hub's side (api/piano/takes): what it holds, by id, as SHA-256. */
interface TakesServer {
    fun list(): Map<String, String>
    fun read(take: String): ByteArray
    fun write(take: String, packed: String)
    fun gone(take: String)
}

/** What this app keeps of the last whole round: the piano's store, and which recordings it had. */
interface TakesMemory {
    val store: String?
    val held: Set<String>
    fun keep(store: String, held: Set<String>)
}

object TakesRules {
    /** Base64 characters in one push: inside the hub's body limit (256 KiB) with room for the rest. */
    const val MAX_PACKED = 250_000
    const val MAX_TEXT = 4 * 1024 * 1024

    fun sha256(text: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(text).joinToString("") { "%02x".format(it) }

    /** Null when it's too long for the hub. */
    fun pack(text: ByteArray): String? {
        if (text.size > MAX_TEXT) return null
        val out = ByteArrayOutputStream()
        GZIPOutputStream(out).use { it.write(text) }
        return Base64.getEncoder().encodeToString(out.toByteArray()).takeIf { it.length <= MAX_PACKED }
    }

    fun unpack(packed: String): ByteArray = GZIPInputStream(ByteArrayInputStream(Base64.getDecoder().decode(packed))).use { input ->
        val out = ByteArrayOutputStream()
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            out.write(buffer, 0, n)
            if (out.size() > MAX_TEXT) throw IOException("too long")
        }
        out.toByteArray()
    }
}

/** One round; what to remember of it: "synced", "no-access", or a short reason. Memory is kept only of a whole one. */
fun syncTakes(phone: TakesPhone, server: TakesServer, memory: TakesMemory): String {
    val state = phone.state() ?: return "no-access"
    val before = if (memory.store == state.id) memory.held else emptySet()
    val kept = server.list()
    var tooLong = 0
    for ((take, sha) in state.takes) {
        if (kept[take] == sha) continue
        val text = phone.read(take) ?: continue
        val packed = TakesRules.pack(text)
        if (packed == null) tooLong++ else server.write(take, packed)
    }
    val held = state.takes.keys.toMutableSet()
    for (take in before - state.takes.keys) if (take in kept) server.gone(take)
    for ((take, sha) in kept) {
        if (take in state.takes || take in before) continue
        val text = server.read(take)
        if (TakesRules.sha256(text) != sha) return "Sync failed"
        if (phone.put(take, text)) held += take
    }
    memory.keep(state.id, held)
    return if (tooLong > 0) "$tooLong too long to keep" else "synced"
}

@Serializable
private data class TakeName(val id: String, val sha256: String)

@Serializable
private data class TakeList(val takes: List<TakeName> = emptyList())

@Serializable
private data class TakeData(val data: String)

class PianoTakes(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("piano-takes", Context.MODE_PRIVATE)

    /** The last sync as the Apps page says it. */
    fun status(now: Long = System.currentTimeMillis()): String = when (val last = prefs.getString(LAST, null)) {
        null -> "Not synced"
        "synced" -> "Synced · ${sinceNow(prefs.getLong(LAST_AT, 0) / 1000.0, now / 1000.0)} ago"
        "no-access" -> "Update xrnpi"
        "none" -> "Not installed"
        else -> last
    }

    /** Syncs unless one went through less than [everyMs] ago. */
    suspend fun syncIfDue(hub: Hub, everyMs: Long, now: Long = System.currentTimeMillis()): String = LOCK.withLock {
        if (prefs.getString(LAST, null) == "synced" && now - prefs.getLong(LAST_AT, 0) in 0 until everyMs) return status(now)
        withContext(Dispatchers.IO) {
            val said = try {
                run(hub)
            } catch (e: CancellationException) {
                throw e
            } catch (e: HubProblem) {
                e.message.orEmpty()
            } catch (_: SecurityException) {
                "no-access"
            } catch (_: Exception) {
                "Sync failed"
            }
            prefs.edit().putString(LAST, said).apply { if (said == "synced") putLong(LAST_AT, now) }.apply()
        }
        status(now)
    }

    private fun run(hub: Hub): String {
        if (PianoUpdater.installedCode(app) == null) return "none"
        if (app.checkSelfPermission(PERMISSION) != PackageManager.PERMISSION_GRANTED) return "no-access"
        // Only ever with the piano itself, never another app answering to its name.
        @Suppress("DEPRECATION") // the flags overload is Android 13+
        if (app.packageManager.resolveContentProvider(AUTHORITY, 0)?.packageName != PIANO) return "no-access"
        return syncTakes(Provider(), Server(hub), Memory())
    }

    private class Server(private val hub: Hub) : TakesServer {
        override fun list() = docJson.decodeFromString(TakeList.serializer(), hub.get(TAKES)).takes.associate { it.id to it.sha256 }

        override fun read(take: String) = TakesRules.unpack(docJson.decodeFromString(TakeData.serializer(), hub.get("$TAKES/$take")).data)

        override fun write(take: String, packed: String) {
            hub.post(TAKES, buildJsonObject { put("id", take); put("data", packed) }.toString())
        }

        override fun gone(take: String) {
            hub.post(TAKES, buildJsonObject { put("id", take); put("gone", true) }.toString())
        }
    }

    /** xrnpi's TakesProvider. */
    private inner class Provider : TakesPhone {
        private val uri = Uri.parse("content://$AUTHORITY")

        override fun state(): PianoState? {
            val said = app.contentResolver.call(uri, "state", null, null) ?: return null
            val ids = said.getStringArray("takes") ?: return null
            val shas = said.getStringArray("sha256") ?: return null
            if (ids.size != shas.size) return null
            return PianoState(said.getString("id") ?: return null, ids.zip(shas).toMap())
        }

        override fun read(take: String): ByteArray? = try {
            app.contentResolver.openInputStream(Uri.parse("content://$AUTHORITY/$take"))?.use { it.readBytes() }
        } catch (_: java.io.FileNotFoundException) {
            null
        }

        override fun put(take: String, text: ByteArray): Boolean {
            val packed = ByteArrayOutputStream().also { out -> GZIPOutputStream(out).use { it.write(text) } }.toByteArray()
            return app.contentResolver.call(uri, "put", take, Bundle().apply { putByteArray("data", packed) })?.getBoolean("kept") == true
        }
    }

    private inner class Memory : TakesMemory {
        override val store: String? get() = prefs.getString(STORE, null)
        override val held: Set<String> get() = prefs.getStringSet(HELD, null).orEmpty().toSet()

        override fun keep(store: String, held: Set<String>) {
            prefs.edit().putString(STORE, store).putStringSet(HELD, held).commit()
        }
    }

    companion object {
        const val AUTHORITY = "com.xern.xrnpi.takes"
        const val PERMISSION = "com.xern.xrnpi.permission.SYNC_TAKES"
        private const val TAKES = "api/piano/takes"
        private const val STORE = "store"
        private const val HELD = "held"
        private const val LAST = "last"
        private const val LAST_AT = "lastAt"
        private val LOCK = Mutex() // the app and the background check each may start one
    }
}
