package com.xern.xrnhub.data

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.net.URLEncoder
import java.time.LocalDateTime
import java.util.Locale
import kotlinx.serialization.Serializable

/**
 * What the hub's /api/v1/search says, and this phone's own mail and notes put among it. None of it is
 * kept: not in [PageCache], not on disk, only while Search is open.
 */

/** What a result opens: the app, a verb and its ids ([targetOf]). */
@Serializable
data class Opens(
    val app: String = "", val verb: String = "", val id: String? = null, val uid: String? = null, val at: String? = null,
    val name: String? = null, val day: String? = null, val q: String? = null, val url: String? = null,
    val account: String? = null, val thread: String? = null,
)

/** [marks] are the spans of [title] to draw bold. [snippet] is this phone's own: the text around what was found in it. */
@Serializable
data class SearchResult(
    val source: String = "", val id: String = "", val title: String = "", val sub: String = "", val figure: String? = null,
    val score: Int = 0, val marks: List<List<Int>> = emptyList(), val open: Opens? = null, val snippet: String = "",
) {
    val key: String get() = "$source:$id"
}

@Serializable
data class SearchGroup(val source: String = "", val count: Int = 0, val results: List<SearchResult> = emptyList())

/** [ready] is false while the hub still reads a source: asked again in a moment, it has more. */
@Serializable
data class SearchAnswer(
    val ready: Boolean = true, val groups: List<SearchGroup> = emptyList(), val top: List<String> = emptyList(), val jump: List<Opens> = emptyList(),
)

/** A source's app, whose tile heads its group, and its name; null for one this version doesn't know. */
fun sourceNames(source: String): Pair<String, String>? = when (source) {
    "calendar" -> "calendar" to "Calendar"
    "money" -> "xrnwal" to "Money"
    "home" -> "xrnhome" to "Home"
    "habits" -> "xrnloop" to "Habits"
    "bookmarks" -> "xrnmark" to "Bookmarks"
    "tabs" -> "xrnmark" to "Tabs"
    "photos" -> "xrnimg" to "Photos"
    "songs" -> "xrnins" to "Songs"
    "mail" -> "xrnmail" to "Mail"
    "notes" -> "xrnnote" to "Notes"
    else -> null
}

/** What a search has found so far: [hub]'s answer and this phone's, for [typed]. */
data class Findings(
    val typed: String,
    /** Null until the hub answers, or when it can't: then [failed] says why. */
    val hub: SearchAnswer? = null,
    /** Null until the phone's own apps have answered. */
    val device: List<SearchGroup>? = null,
    val failed: String? = null,
    /** The sources "+N" was tapped for. */
    val whole: Set<String> = emptySet(),
)

/** Search while it's open: what's typed and what that found, in memory alone. */
class Searching {
    var typed by mutableStateOf("")
    var found by mutableStateOf<Findings?>(null)
}

const val GROUP_SHOWS = 5
const val GROUP_MOST = 50

/** The hub's address for a search of [typed]. */
fun searchPath(typed: String, source: String? = null, limit: Int? = null): String {
    // As the hub counts them: the first 200 characters, one outside the first plane being one.
    val q = if (typed.codePointCount(0, typed.length) <= Find.MAX_QUERY) typed else typed.substring(0, typed.offsetByCodePoints(0, Find.MAX_QUERY))
    return "api/v1/search?q=${URLEncoder.encode(q, "UTF-8").replace("+", "%20")}" + (source?.let { "&source=$it" } ?: "") + (limit?.let { "&limit=$it" } ?: "")
}

/** Only from two characters on, as every app's search asks. */
fun searchable(typed: String): Boolean = typed.trim().let { it.codePointCount(0, it.length) } >= 2

/** A row of a search provider on this phone (xrnmail's, xrnnote's SearchProvider says what each is). */
data class DeviceRow(val id: String, val title: String, val sub: String, val at: Long, val snippet: String, val account: String = "")

/**
 * An app's [rows] as a group of results, ranked as the hub ranks its own, or null when there's none.
 * The app has found every word typed, some where only it can see: so the query's own words stand among
 * each row's other fields, and only its title's make a difference.
 */
fun deviceGroup(source: String, rows: List<DeviceRow>, typed: String, now: LocalDateTime, clock: (Long) -> LocalDateTime): SearchGroup? {
    val query = Find.parse(typed, now.toLocalDate())
    val several = rows.mapTo(mutableSetOf()) { it.account }.size > 1
    val mail = source == "mail"
    val byId = rows.associateBy { if (mail) "${it.account} ${it.id}" else it.id }
    val items = byId.map { (id, row) ->
        val at = clock(row.at)
        Find.item(id, row.title.ifBlank { if (mail) "No subject" else "No title" }, listOf(query.held), if (mail) Find.Rank.DATED else Find.Rank.PLAIN, at, at.toLocalDate().let { it to it })
    }
    val found = Find.find(source, items, query, now, GROUP_MOST) ?: return null
    return SearchGroup(source, found.count, found.hits.map { hit ->
        val row = byId.getValue(hit.item.id)
        SearchResult(
            source, hit.item.id, hit.item.title, listOf(row.sub.take(80), dayWords(clock(row.at), now), if (several) row.account else "").filter(String::isNotEmpty).joinToString(" · "),
            score = hit.score, marks = Find.marks(hit.item.title, query), snippet = row.snippet,
            open = if (mail) Opens("xrnmail", "thread", account = row.account, thread = row.id) else Opens("xrnnote", "note", id = row.id),
        )
    })
}

private val MONTH_NAMES = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

/** When, as the hub writes it in its rows: today's time, else the day, with another year's. */
internal fun dayWords(at: LocalDateTime, now: LocalDateTime): String = when {
    at.toLocalDate() == now.toLocalDate() -> String.format(Locale.ROOT, "%02d:%02d", at.hour, at.minute)
    at.year == now.year -> "${at.dayOfMonth} ${MONTH_NAMES[at.monthValue - 1]}"
    else -> "${at.dayOfMonth} ${MONTH_NAMES[at.monthValue - 1]} ${at.year}"
}

/**
 * The hub's answer with this phone's groups among it, by the same scores. Without the hub's, they're the
 * answer. Its way into xrnnote's own search goes: the notes are right here.
 */
fun withDevice(hub: SearchAnswer?, device: List<SearchGroup>): SearchAnswer {
    val doc = hub ?: SearchAnswer()
    val found = (doc.groups + device).flatMap { it.results }.associateBy { it.key }
    // Sorting keeps the order of equals, which is the hub's own.
    val top = (doc.top + device.flatMap { g -> g.results.take(Find.TOP_EACH).map { it.key } }).sortedByDescending { found[it]?.score ?: 0 }
    return doc.copy(
        groups = (doc.groups + device).filter { it.results.isNotEmpty() }.sortedByDescending { it.results[0].score },
        top = top.take(Find.TOP),
        jump = doc.jump.filter { it.app != "xrnnote" },
    )
}

/** The best results over everything, when more than one source has any. */
fun SearchAnswer.best(): List<SearchResult> {
    if (groups.count { sourceNames(it.source) != null } < 2) return emptyList()
    val found = groups.filter { sourceNames(it.source) != null }.flatMap { it.results }.associateBy { it.key }
    return top.mapNotNull(found::get)
}

/** What "+N" under a group says, or 0 for none. [shown] are the results on the page already. */
fun SearchGroup.more(shown: Int): Int = if (shown >= GROUP_MOST) 0 else minOf(count, GROUP_MOST) - shown
