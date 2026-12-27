package com.xern.xrnhub.ui

import android.content.pm.PackageManager
import android.os.Build
import androidx.annotation.DrawableRes
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.pm.PackageInfoCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.xern.xrnhub.R
import com.xern.xrnhub.data.AppsDoc
import com.xern.xrnhub.data.HubApp
import com.xern.xrnhub.data.Installed
import com.xern.xrnhub.data.Fact
import com.xern.xrnhub.data.Install
import com.xern.xrnhub.data.KEYBOARD
import com.xern.xrnhub.data.KeyboardRelease
import com.xern.xrnhub.data.KeyboardUpdater
import com.xern.xrnhub.data.PIANO
import com.xern.xrnhub.data.PianoUpdater
import com.xern.xrnhub.data.WordsLift
import com.xern.xrnhub.data.WordsSync
import com.xern.xrnhub.data.appsInOrder
import com.xern.xrnhub.data.factsOf
import com.xern.xrnhub.data.installedOf
import com.xern.xrnhub.data.newerRelease
import com.xern.xrnhub.data.packagesOf
import com.xern.xrnhub.data.Tap
import com.xern.xrnhub.data.readyWords
import com.xern.xrnhub.data.tapDoes
import com.xern.xrnhub.data.tapWords
import com.xern.xrnhub.data.updateWords
import java.net.URI
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@DrawableRes
private fun appLogo(name: String): Int? = when (name) {
    "xrncal" -> R.drawable.logo_xrncal
    "xrnloop" -> R.drawable.logo_xrnloop
    "xrnrule" -> R.drawable.logo_xrnrule
    "xrnwal" -> R.drawable.logo_xrnwal
    "xrnhome" -> R.drawable.logo_xrnhome
    "xrnimg" -> R.drawable.logo_xrnimg
    "xrnnote" -> R.drawable.logo_xrnnote
    "xrnfit" -> R.drawable.logo_xrnfit
    "xrnmail" -> R.drawable.logo_xrnmail
    "xrntube" -> R.drawable.logo_xrntube
    "xrnsoc" -> R.drawable.logo_xrnsoc
    "xrnmark" -> R.drawable.logo_xrnmark
    "xrnmoni" -> R.drawable.logo_xrnmoni
    "xrndrop" -> R.drawable.logo_xrndrop
    "xrndoc" -> R.drawable.logo_xrndoc
    "xrnlrn" -> R.drawable.logo_xrnlrn
    "xrnkey" -> R.drawable.logo_xrnkey
    "xrntool" -> R.drawable.logo_xrntool
    "xrnwea" -> R.drawable.logo_xrnwea
    "xrnpi" -> R.drawable.logo_xrnpi
    "xrnzic" -> R.drawable.logo_xrnzic
    "xrnsheet" -> R.drawable.logo_xrnsheet
    "xrnins" -> R.drawable.logo_xrnins
    "xrnchips" -> R.drawable.logo_xrnchips
    "xrnlatro" -> R.drawable.logo_xrnlatro
    "xrnhub" -> R.drawable.logo_xrnhub
    "home-server" -> R.drawable.logo_home_server
    else -> null
}

@DrawableRes
private fun placeIcon(place: String): Int? = when (place) {
    "Phone" -> R.drawable.ic_place_phone
    "Laptop" -> R.drawable.ic_place_laptop
    "Browser" -> R.drawable.ic_place_browser
    "Server" -> R.drawable.ic_tab_server
    "Telegram" -> R.drawable.ic_place_telegram
    else -> null
}

/**
 * Each package's version on this phone. Android 11 on answers only for the packages the manifest's
 * <queries> names; one it can't see reads as not installed.
 */
private fun installedOn(pm: PackageManager, packages: List<String>): Map<String, Installed> =
    packages.mapNotNull { name ->
        val info = try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                pm.getPackageInfo(name, PackageManager.PackageInfoFlags.of(0))
            } else {
                @Suppress("DEPRECATION")
                pm.getPackageInfo(name, 0)
            }
        } catch (_: PackageManager.NameNotFoundException) {
            null
        }
        info?.let { name to Installed(it.versionName.orEmpty(), PackageInfoCompat.getLongVersionCode(it)) }
    }.toMap()

@Composable
fun AppsPage() {
    val doc = rememberDoc<AppsDoc>("api/apps")
    val context = LocalContext.current
    var installed by remember { mutableStateOf(emptyMap<String, Installed>()) }
    // Read again each time the app comes back to the front: an update may have gone in meanwhile.
    var resumes by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { resumes += 1 }
    val packages = doc.value?.apps?.let(::packagesOf).orEmpty()
    // And once an update this app installs has gone in, which needn't leave the app.
    LaunchedEffect(packages, resumes, KeyboardUpdater.putIn, PianoUpdater.putIn) {
        installed = withContext(Dispatchers.IO) { installedOn(context.packageManager, packages) }
    }
    val data = doc.value ?: return Waiting(doc.failed)
    val model = LocalModel.current
    val address = model.session?.address
    // xrnkey's card also has its update, which this app installs, and its words' sync.
    val keyboard = KeyboardCard(
        model.keyboardOffer, KeyboardUpdater.state, model.wordsSync.words, model::installKeyboard,
        paused = model.wordsSync == WordsSync.Paused, onLift = model::liftWords, question = KeyboardUpdater.question != null,
    )
    // xrnpi's too, and its recordings'.
    val piano = KeyboardCard(
        model.pianoOffer, PianoUpdater.state, model.takesSync, model::installPiano,
        question = PianoUpdater.question != null, label = "Recordings", app = PIANO,
    )

    Page(doc.loading, doc::refresh) {
        appsInOrder(data).forEach { app ->
            item(key = "app-${app.name}") {
                AppCard(app, installedOf(app, installed), address, when (app.packageName) { KEYBOARD -> keyboard; PIANO -> piano; else -> null })
            }
        }
    }
}

/**
 * What xrnkey's card adds, and xrnpi's: the update this app can install, how that's going, and the words' sync,
 * with the owner's two ways out of a paused one.
 */
internal class KeyboardCard(
    val update: KeyboardRelease?,
    val install: Install,
    val words: String,
    val onInstall: () -> Unit,
    val paused: Boolean = false,
    val onLift: (WordsLift) -> Unit = {},
    /** Whether Android's question is held to ask again. */
    val question: Boolean = false,
    /** What it syncs, and which app's card it is. */
    val label: String = "Words",
    val app: String = KEYBOARD,
)

@Composable
private fun AppLogo(name: String, size: Dp) {
    val logo = appLogo(name)
    if (logo == null) {
        Box(Modifier.size(size).clip(RoundedCornerShape(size * 0.25f)).background(colors.surface2))
    } else {
        Image(painterResource(logo), null, Modifier.size(size).clip(RoundedCornerShape(size * 0.25f)))
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun AppCard(app: HubApp, installed: Installed?, address: String?, keyboard: KeyboardCard? = null) {
    val p = colors
    val uri = LocalUriHandler.current
    HubCard(null) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            AppLogo(app.name, 44.dp)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(app.name, style = Type.heading.copy(fontSize = 18.sp, lineHeight = 22.sp), color = p.text)
                Spacer(Modifier.height(4.dp))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    app.runs.forEach { Place(it) }
                }
            }
        }
        Facts(app, installed, keyboard)
        Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Visibility(app.isPublic, app.repos.size > 1)
            Spacer(Modifier.weight(1f))
            val page = app.web?.let { path -> address?.let { runCatching { URI(it).resolve(path).toString() }.getOrNull() } }
            // Out by the link's own padding, so its words line up with the facts above.
            Row(Modifier.offset(x = 10.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                // openUri throws when nothing on the phone opens links; a tap that does nothing is better.
                if (page != null) CardLink("Open", filled = true) { val _ = runCatching { uri.openUri(page) } }
                // An app in more than one repo links each, by the place it's for.
                if (app.repos.size > 1) {
                    app.repos.forEach { repo -> CardLink(repo.on ?: repo.repo) { val _ = runCatching { uri.openUri(repo.url) } } }
                } else if (app.repoUrl.isNotEmpty()) {
                    CardLink("GitHub") { val _ = runCatching { uri.openUri(app.repoUrl) } }
                }
            }
        }
    }
}

@Composable
private fun Place(place: String) {
    val p = colors
    Row(
        Modifier.clip(RoundedCornerShape(50)).background(p.surface2).padding(start = 6.dp, end = 8.dp, top = 2.dp, bottom = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        placeIcon(place)?.let {
            Icon(painterResource(it), null, Modifier.size(12.dp), tint = p.muted)
            Spacer(Modifier.width(4.dp))
        }
        Text(place, style = Type.label, color = p.muted)
    }
}

@Composable
private fun Visibility(isPublic: Boolean, several: Boolean) {
    val p = colors
    val shape = RoundedCornerShape(50)
    val base = Modifier.clip(shape)
    Text(
        (if (isPublic) "Public " else "Private ") + (if (several) "repos" else "repo"),
        (if (isPublic) base.border(1.dp, p.outline, shape) else base.background(p.surface2)).padding(horizontal = 8.dp, vertical = 2.dp),
        style = Type.label,
        color = if (isPublic) p.text else p.muted,
    )
}

@Composable
private fun CardLink(text: String, filled: Boolean = false, onClick: () -> Unit) {
    val p = colors
    Text(
        text,
        Modifier
            .clip(RoundedCornerShape(9.dp))
            .background(if (filled) p.surface2 else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 6.dp),
        style = Type.label.copy(fontSize = 13.sp),
        color = if (filled) p.text else p.muted,
    )
}

@Composable
private fun Facts(app: HubApp, installed: Installed?, keyboard: KeyboardCard?) {
    val p = colors
    val rows = factsOf(app, installed) + listOfNotNull(keyboard?.let { Fact(it.label, it.words, bad = it.paused) })
    val news = newerRelease(app, installed)
    if (rows.isEmpty()) return
    Spacer(Modifier.height(10.dp))
    Box(Modifier.fillMaxWidth().height(1.dp).background(p.line))
    Spacer(Modifier.height(6.dp))
    rows.forEach { FactLine(it) }
    if (keyboard != null) {
        if (keyboard.paused) PausedWordsRow(keyboard.onLift)
        KeyboardUpdateRow(keyboard)
    } else if (news != null && installed != null) {
        Text(
            updateWords(news),
            Modifier.fillMaxWidth().padding(top = 6.dp).clip(RoundedCornerShape(10.dp)).background(p.warnBg)
                .padding(horizontal = 10.dp, vertical = 7.dp),
            style = Type.body,
            color = p.warn,
            fontWeight = FontWeight.Medium,
        )
    }
}

/** A words sync paused for deleting too much: put the hub's words back, or delete them everywhere (two taps). */
@Composable
private fun PausedWordsRow(lift: (WordsLift) -> Unit) {
    var sure by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(top = 4.dp).offset(x = 10.dp), horizontalArrangement = Arrangement.End) {
        CardLink("Restore", filled = true) {
            sure = false
            lift(WordsLift.Restore)
        }
        CardLink(if (sure) "Confirm delete" else "Delete everywhere") {
            if (!sure) {
                sure = true
            } else {
                sure = false
                lift(WordsLift.DeleteEverywhere)
            }
        }
    }
}

/** "Keyboard update ready · 0.10.0", installed on a tap; then how it's going. */
@Composable
private fun KeyboardUpdateRow(keyboard: KeyboardCard) {
    val p = colors
    val update = keyboard.update
    val tap = tapDoes(keyboard.install, keyboard.question)
    if (update != null) {
        Row(
            Modifier.fillMaxWidth().padding(top = 6.dp).clip(RoundedCornerShape(10.dp)).background(p.warnBg)
                .clickable(enabled = tap != Tap.NOTHING, onClick = keyboard.onInstall)
                .padding(horizontal = 10.dp, vertical = 7.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(readyWords(update, keyboard.app), Modifier.weight(1f), style = Type.body, color = p.warn, fontWeight = FontWeight.Medium)
            Text(tapWords(keyboard.install, keyboard.question), style = Type.label.copy(fontSize = 13.sp), color = p.warn, fontWeight = FontWeight.Medium)
        }
    }
    keyboard.install.words?.let { said ->
        Text(said, Modifier.fillMaxWidth().padding(top = 6.dp), style = Type.small,
            color = if (keyboard.install is Install.Failed) p.bad else p.muted, textAlign = TextAlign.End)
    }
}

@Composable
private fun FactLine(fact: Fact) {
    val p = colors
    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(fact.label, style = Type.small, color = p.muted)
        Spacer(Modifier.width(12.dp))
        Row(Modifier.weight(1f), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
            fact.dot?.let {
                Dot(it)
                Spacer(Modifier.width(6.dp))
            }
            fact.logo?.takeIf(::hasLogo)?.let {
                Logo(it, 16.dp)
                Spacer(Modifier.width(6.dp))
            }
            Text(fact.value, style = Type.number, color = if (fact.bad) p.bad else p.text, textAlign = TextAlign.End)
        }
    }
}
