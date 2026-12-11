package com.xern.xrnhub.data

import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import java.net.URI
import java.net.URISyntaxException
import java.net.URLEncoder
import java.time.DateTimeException
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * Where a search result opens on the phone, from the app, verb and ids the hub names (docs/search.md,
 * "Opening a result"). A fixed table, as the web page's (web/search-links.js): an id that doesn't look like
 * its app's, or an address that isn't http(s), gives null, and the row is dimmed rather than guessed at.
 * Every target only shows something.
 *
 * [data] is the address of a VIEW intent to [app], or to whatever opens web pages when that's null; or
 * [activity] is one of [app]'s by name, with [extras].
 */
data class Target(val app: String?, val data: String? = null, val activity: String? = null, val extras: Map<String, String> = emptyMap())

private val ID = Regex("[A-Za-z0-9._-]{1,64}")
private val NUMBER = Regex("[0-9]{1,19}")
private val ALBUM = Regex("[0-9a-f]{32}")
private val DAY = Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}")
private val MOMENT = Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}(:[0-9]{2})?([+-][0-9]{2}:[0-9]{2}|Z)?)?")
private val UID = Regex("[^\\x00-\\x1f\\x7f]{1,255}")
private val WEB = Regex("(https?)(://([^/?#\\s\\\\\\p{Cc}]+)(?:[/?#][^\\s\\p{Cc}]*)?)", RegexOption.IGNORE_CASE)
private const val LONGEST_ADDRESS = 8192

private fun String?.fitting(pattern: Regex): String? = this?.takeIf(pattern::matches)
private fun part(text: String): String = URLEncoder.encode(text, "UTF-8").replace("+", "%20")

/** [hub] is the address signed in to, whose other pages (xrnins's) are on the same host. */
fun targetOf(open: Opens?, hub: String, zone: ZoneId = ZoneId.systemDefault()): Target? = when ("${open?.app} ${open?.verb}") {
    "xrncal event" -> open!!.uid.fitting(UID)?.let { uid -> moment(open.at, zone)?.let { calendar(it, mapOf("uid" to uid)) } }
    "xrncal day" -> moment(open!!.at, zone)?.let { calendar(it) }
    "xrnimg album" -> open!!.id.fitting(ALBUM)?.let { Target("com.xern.xrnimg", "xrnimg://album/$it") }
    "xrnimg place" -> open!!.id.fitting(NUMBER)?.let { Target("com.xern.xrnimg", "xrnimg://place/$it") }
    "xrnimg day" -> open!!.day.fitting(DAY)?.let { Target("com.xern.xrnimg", "xrnimg://day/$it") }
    "xrnimg search" -> open!!.q?.trim()?.take(Find.MAX_QUERY)?.takeIf(String::isNotEmpty)?.let { Target("com.xern.xrnimg", "xrnimg://search?q=${part(it)}") }
    "xrnwal bill", "xrnwal account", "xrnwal plan" -> open!!.id.fitting(NUMBER)?.let { Target("com.xern.xrnwal", "xrnwal://${open.verb}/$it") }
    "xrnhome item" -> open!!.id.fitting(ID)?.let { Target("com.xern.xrnhome", "xrnhome://item/$it") }
    "xrnloop habit" -> open!!.id.fitting(ID)?.let { Target("com.xern.xrnloop", "xrnloop://habit/$it") }
    "xrnins song" -> open!!.id.fitting(NUMBER)?.let { id -> origin(hub)?.let { Target(null, "$it/xrnins/#song/$id") } }
    "xrnins page" -> origin(hub)?.let { Target(null, "$it/xrnins/") }
    // Both apps let only this one in by these doors (their search/Entry.kt).
    "xrnmail thread" -> open!!.account.fitting(UID)?.let { account ->
        open.thread.fitting(UID)?.let { Target("com.xern.xrnmail", activity = "com.xern.xrnmail.OpenThread", extras = mapOf("account" to account, "thread" to it)) }
    }
    "xrnnote note" -> open!!.id.fitting(ID)?.let { Target("com.xern.xrnnote", activity = "com.xern.xrnnote.OpenNote", extras = mapOf("id" to it)) }
    "web open" -> webAddress(open!!.url)?.let { Target(null, it) }
    else -> null
}

private fun calendar(millis: Long, extras: Map<String, String> = emptyMap()) = Target("com.xern.xrncal", "content://com.android.calendar/time/$millis", extras = extras)

/** A moment in ms: a clock time without an offset is this phone's, and a day its noon, the same day in the next zones too. */
private fun moment(at: String?, zone: ZoneId): Long? = try {
    val text = at.fitting(MOMENT)
    when {
        text == null -> null
        text.length == 10 -> LocalDate.parse(text).atTime(12, 0).atZone(zone).toInstant().toEpochMilli()
        text.endsWith("Z") || text.lastIndexOf('+') > 10 || text.lastIndexOf('-') > 10 -> OffsetDateTime.parse(text).toInstant().toEpochMilli()
        else -> LocalDateTime.parse(text).atZone(zone).toInstant().toEpochMilli()
    }
} catch (_: DateTimeException) {
    null
}

/** An http(s) address with a host, its scheme in lower case, which is how Android matches one. */
private fun webAddress(url: String?): String? {
    val (scheme, rest, authority) = url?.takeIf { it.length <= LONGEST_ADDRESS }?.let(WEB::matchEntire)?.destructured ?: return null
    return if (authority.substringAfterLast('@').substringBefore(':').isEmpty()) null else scheme.lowercase() + rest
}

private fun origin(hub: String): String? = try {
    URI(hub).let { uri -> uri.rawAuthority?.let { "${uri.scheme}://$it" } }
} catch (_: URISyntaxException) {
    null
}

fun intentOf(target: Target): Intent {
    val intent = if (target.activity != null) Intent().setComponent(ComponentName(target.app!!, target.activity)) else Intent(Intent.ACTION_VIEW, Uri.parse(target.data))
    if (target.app == null) intent.addCategory(Intent.CATEGORY_BROWSABLE) else if (target.activity == null) intent.setPackage(target.app)
    for ((name, value) in target.extras) intent.putExtra(name, value)
    return intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
}

/** Opens results in their apps. */
class Opener(private val context: Context) {
    /** Whether there's something to open it in: a row without is dimmed. */
    fun opens(target: Target?): Boolean = target != null && (target.app == null || installed(target.app))

    private fun installed(app: String): Boolean = try {
        context.packageManager.getPackageInfo(app, 0)
        true
    } catch (_: PackageManager.NameNotFoundException) {
        false
    }

    /** An app from before its links, or one that won't take this, opens on its start screen instead. */
    fun open(target: Target): Boolean =
        start(intentOf(target)) || target.app != null && context.packageManager.getLaunchIntentForPackage(target.app)?.let(::start) == true

    private fun start(intent: Intent): Boolean = try {
        context.startActivity(intent)
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (_: SecurityException) {
        false
    }
}
