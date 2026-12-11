package com.xern.xrnhub.data

import java.text.Normalizer
import java.time.DateTimeException
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.temporal.ChronoUnit
import kotlin.math.abs

/**
 * Finding and ranking, as the hub's server does it (server/hublib/find.py, whose words on what a
 * query means, what matches and how it's scored hold here too): the port ranks this phone's own mail
 * and notes, and tests/search_cases.json is what both must answer, so a change there is one here.
 *
 * Times are clock times without a zone, as there: `now`, `at` and the days are all on one clock.
 */
object Find {
    const val MAX_QUERY = 200
    const val MAX_WORDS = 20
    const val MAX_TITLE = 300
    private const val MAX_OTHER = 1500
    const val TOP = 4
    const val TOP_EACH = 2
    private const val YEAR_DAYS = 366
    private const val MINUTES_A_DAY = 1440L

    /** Day 1 is 1 January of year 1, as Python counts, so that 0 is no day. */
    private const val EPOCH_DAY = 719_163L

    /** Further from now, in minutes, than any time there is. */
    private const val FAR = 1L shl 40

    /** The sources, in the order that settles a tie between two of them. */
    val SOURCES = listOf("calendar", "money", "home", "habits", "bookmarks", "tabs", "photos", "songs", "mail", "notes")

    enum class Rank { PLAIN, NAMED, EVENT, DATED }

    private val MONTHS: Map<String, Int> = listOf(
        "january jan", "february feb", "march mar", "april apr", "may", "june jun", "july jul", "august aug", "september sep sept",
        "october oct", "november nov", "december dec",
    ).flatMapIndexed { i, names -> names.split(' ').map { it to i + 1 } }.toMap()

    // ---- words ---------------------------------------------------------------------------------

    /** Letters that don't come apart into a plain one and its accent. */
    private val LETTERS = mapOf(
        'đ' to "d", 'Đ' to "d", 'ð' to "d", 'Ð' to "d", 'ø' to "o", 'Ø' to "o", 'ł' to "l", 'Ł' to "l", 'ß' to "ss",
        'æ' to "ae", 'Æ' to "ae", 'œ' to "oe", 'Œ' to "oe", 'ı' to "i",
    )

    /** Lower case, without accents, as people type: "Đà Lạt" is "da lat". */
    fun fold(text: String): String {
        if (text.all { it.code < 128 }) return text.lowercase()
        val plain = buildString { for (c in text) append(LETTERS[c] ?: c) }
        val apart = Normalizer.normalize(plain, Normalizer.Form.NFKD)
        return buildString { apart.codePoints().forEach { if (!combining(it)) appendCodePoint(it) } }.lowercase().replace('ς', 'σ')
    }

    /**
     * Whether a character combines with the one before it, as Python's unicodedata.combining says: an
     * accent does, a Thai vowel sign doesn't. Java doesn't say, but a character that does is put in
     * order before the last one of all (U+0345) when text is taken apart, and any other stays put.
     */
    private fun combining(point: Int): Boolean {
        val type = Character.getType(point).toByte()
        if (type != Character.NON_SPACING_MARK && type != Character.COMBINING_SPACING_MARK && type != Character.ENCLOSING_MARK) return false
        if (point == 0x345) return true
        val pair = "ͅ" + String(Character.toChars(point))
        return Normalizer.normalize(pair, Normalizer.Form.NFD) != pair
    }

    private val WORD = Regex("[\\p{L}\\p{N}]+")

    /** The folded words of [text]. */
    fun words(text: String): List<String> = WORD.findAll(fold(text)).map { it.value }.toList()

    /** Words as a thing holds them: a space before each, so " dent" is the start of one. */
    private fun spaced(found: List<String>): String = found.joinToString("") { " $it" }

    /** The first [count] characters, a letter outside the first plane being one, as Python counts. */
    private fun first(text: String, count: Int): String =
        if (text.length <= count || text.codePointCount(0, text.length) <= count) text else text.substring(0, text.offsetByCodePoints(0, count))

    // ---- what can be found -----------------------------------------------------------------------

    private fun minutes(at: LocalDateTime): Long = at.toLocalDate().toEpochDay() * MINUTES_A_DAY + at.hour * 60 + at.minute

    private fun number(day: LocalDate): Long = day.toEpochDay() + EPOCH_DAY

    /**
     * One thing that can be found. [hay] is its title's words, a line break, then its other fields'
     * words; [cut] is where the title's end.
     */
    class Item internal constructor(
        val id: String, val title: String, internal val hay: String, internal val cut: Int, internal val rank: Rank,
        internal val at: Long?, internal val day: Long, internal val first: Long, internal val last: Long, internal val cents: Long?,
    )

    /**
     * An [Item]. [other] is its other fields' texts, [at] when it is, [days] the first and last day a date
     * finds it on, [cents] an amount an amount finds it by. [wordless]: only dates find it.
     */
    fun item(
        id: String, title: String, other: List<String> = emptyList(), rank: Rank = Rank.PLAIN, at: LocalDateTime? = null,
        days: Pair<LocalDate, LocalDate>? = null, cents: Long? = null, wordless: Boolean = false,
    ): Item {
        val head = if (wordless) "" else spaced(words(first(title, MAX_TITLE)))
        val tail = spaced(words(first(other.filter(String::isNotEmpty).joinToString(" "), MAX_OTHER)))
        return Item(
            id, title, if (tail.isEmpty()) head else "$head\n$tail", head.length, rank, at?.let(::minutes), at?.let { number(it.toLocalDate()) } ?: 0,
            days?.let { number(it.first) } ?: 0, days?.let { number(it.second) } ?: 0, cents?.let(::abs),
        )
    }

    // ---- what was typed --------------------------------------------------------------------------

    /** A date or an amount: it matches the thing's day or amount, or its own words side by side ([pattern]). */
    internal class Loose(
        text: String, val days: LongRange? = null, val month: Int = 0, val day: Int? = null, val cents: Long? = null,
    ) {
        val pattern: String? = spaced(words(text)).ifEmpty { null }

        fun metBy(it: Item): Boolean = when {
            cents != null -> it.cents == cents
            it.first == 0L -> false
            days != null -> it.first <= days.last && it.last >= days.first
            else -> it.last - it.first >= YEAR_DAYS || (it.first..it.last).any(::on)
        }

        private fun on(n: Long): Boolean = LocalDate.ofEpochDay(n - EPOCH_DAY).let { it.monthValue == month && (day == null || it.dayOfMonth == day) }
    }

    /** What a query asks for: its words, each with a space before it, and its dates and amounts. */
    class Query internal constructor(internal val patterns: List<String>, internal val loose: List<Loose>, internal val whole: String) {
        internal val named: String = patterns.joinToString("")
        val isEmpty: Boolean get() = patterns.isEmpty() && loose.isEmpty()

        /**
         * The query's own words, for a thing whose app has already found them all in it, somewhere that
         * isn't handed over: put among its other fields, they're held there, as the laptop's helper
         * does with mail.
         */
        val held: String get() = named + loose.mapNotNull { it.pattern }.joinToString("")
    }

    /** "1,250.00" and "$1,250": the only commas inside a number. Any other comma parts two words. */
    private val GROUPED = Regex("(?<![\\p{Nd}.,])(?:[$€£¥₫]\\p{Nd}{1,3}(?:,\\p{Nd}{3})+|\\p{Nd}{1,3}(?:,\\p{Nd}{3})+(?=\\.\\p{Nd}))")
    private val AMOUNT = Regex("[-+−]?([$€£¥₫])?[-+−]?([0-9]{1,12})(?:\\.([0-9]{1,2}))?(₫)?")
    private val FULL_DAY = Regex("(\\p{Nd}{4})-(\\p{Nd}{2})-(\\p{Nd}{2})")
    private val FULL_MONTH = Regex("(\\p{Nd}{4})-(\\p{Nd}{2})")
    private val YEAR = Regex("[0-9]{4}")
    private val DAY = Regex("[0-9]{1,2}")

    fun parse(text: String, today: LocalDate): Query {
        val tokens = GROUPED.replace(first(text, MAX_QUERY)) { it.value.replace(",", "") }
            .split { it.isWhitespace() || it == ',' }.take(MAX_WORDS)
        val folded = tokens.map(::fold)
        val patterns = mutableListOf<String>()
        val loose = mutableListOf<Loose>()
        val whole = mutableListOf<String>()
        var i = 0
        while (i < tokens.size) {
            val (found, taken) = dated(folded, i, today) ?: (amount(tokens[i]) to 1)
            if (found != null) {
                loose += found
                whole += words(tokens.subList(i, i + taken).joinToString(" "))
            } else {
                val mine = words(tokens[i])
                patterns += mine.map { " $it" }
                whole += mine
            }
            i += taken
        }
        return Query(patterns, loose, spaced(whole))
    }

    private inline fun String.split(parts: (Char) -> Boolean): List<String> {
        val out = mutableListOf<String>()
        val one = StringBuilder()
        for (c in this) if (!parts(c)) one.append(c) else if (one.isNotEmpty()) { out += one.toString(); one.clear() }
        if (one.isNotEmpty()) out += one.toString()
        return out
    }

    private fun isYear(t: String) = YEAR.matches(t) && t.toInt() in 1900..2200
    private fun isDay(t: String) = DAY.matches(t) && t.toInt() in 1..31

    /** A date starting at token [i], and how many tokens it takes. */
    private fun dated(folded: List<String>, i: Int, today: LocalDate): Pair<Loose, Int>? {
        val t = folded[i]
        val next = folded.getOrElse(i + 1) { "" }
        if (t == "today" || t == "yesterday") return Loose(t, number(today).let { if (t == "today") it..it else it - 1..it - 1 }) to 1
        FULL_DAY.matchEntire(t)?.destructured?.let { (y, m, d) ->
            if (isYear(y)) return span(y.toInt(), m.toInt(), d.toInt())?.let { Loose(t, it) to 1 }
        }
        FULL_MONTH.matchEntire(t)?.destructured?.let { (y, m) ->
            if (isYear(y) && m.toInt() in 1..12) return Loose(t, span(y.toInt(), m.toInt())) to 1
        }
        val named = MONTHS[next]
        if (isDay(t) && named != null) return onDate(folded, i, 2, folded.getOrElse(i + 2) { "" }, named, t.toInt())
        MONTHS[t]?.let { month ->
            val day = next.takeIf(::isDay)?.toInt()
            return onDate(folded, i, if (day != null) 2 else 1, if (day != null) folded.getOrElse(i + 2) { "" } else next, month, day)
        }
        return if (isYear(t)) Loose(t, span(t.toInt())) to 1 else null
    }

    /** A month, and maybe its day, taking [taken] tokens, with the year after it if [year] is one. */
    private fun onDate(folded: List<String>, i: Int, taken: Int, year: String, month: Int, day: Int?): Pair<Loose, Int> {
        val all = if (isYear(year)) taken + 1 else taken
        val text = folded.subList(i, i + all).joinToString(" ")
        return (if (isYear(year)) Loose(text, span(year.toInt(), month, day) ?: NO_DAYS) else Loose(text, month = month, day = day)) to all
    }

    /** A day there isn't, as 30 February 2025: nothing is on it. */
    private val NO_DAYS = 1L..0L

    /** The day numbers of a year, a month or a day; null for a day there isn't. */
    private fun span(year: Int, month: Int? = null, day: Int? = null): LongRange? = try {
        val first = LocalDate.of(year, month ?: 1, day ?: 1)
        val after = if (day != null) first.plusDays(1) else if (month != null) first.plusMonths(1) else first.plusYears(1)
        number(first) until number(after)
    } catch (_: DateTimeException) {
        null
    }

    /** A number with a decimal point or a currency sign. With the sign it's only an amount; "3.14" may be a version. */
    private fun amount(token: String): Loose? {
        val m = AMOUNT.matchEntire(token) ?: return null
        val sign = m.groups[1] != null || m.groups[4] != null
        val part = m.groups[3]?.value
        if (part == null && !sign) return null
        return Loose(if (sign) "" else token, cents = m.groupValues[2].toLong() * 100 + (part ?: "0").padEnd(2, '0').toLong())
    }

    // ---- matching and scoring --------------------------------------------------------------------

    /** Whether the thing has every word: one of a letter, in its title. */
    private fun holds(it: Item, query: Query): Boolean =
        query.patterns.all { p -> if (p.length == 2) inTitle(it, p) else p in it.hay }

    private fun inTitle(it: Item, pattern: String): Boolean = it.hay.indexOf(pattern).let { at -> at >= 0 && at + pattern.length <= it.cut }

    /** What the title's being like the typed words [text] is worth. */
    private fun likeness(it: Item, text: String, count: Int): Int {
        if (text.isEmpty()) return 0
        if (text.length <= it.cut && it.hay.startsWith(text)) return if (it.cut == text.length) 300 else 200
        if (count < 2) return 0
        val title = it.hay.substring(0, it.cut)
        var at = 0
        for (w in text.substring(1).split(' ')) {
            at = title.indexOf(" $w", at)
            if (at < 0) return 0
            at += 1
        }
        return 50
    }

    /** A thing's score for a query whose words it holds; null if a date or an amount doesn't match it. */
    private fun score(it: Item, query: Query, today: Long): Int? {
        var inside = 0
        var outside = 0
        for (p in query.patterns) if (inTitle(it, p)) inside++ else outside++
        for (token in query.loose) {
            val at = token.pattern?.let(it.hay::indexOf) ?: -1
            when {
                at >= 0 && at < it.cut -> inside++
                token.metBy(it) -> Unit
                at >= 0 -> outside++
                else -> return null
            }
        }
        var points = if (inside == 0) 200 else if (outside > 0) 400 else 600
        if (inside > 0) {
            points += maxOf(
                likeness(it, query.whole, query.whole.count { c -> c == ' ' }),
                if (query.loose.isNotEmpty()) likeness(it, query.named, query.patterns.size) else 0,
            )
        }
        return points + bonus(it, today)
    }

    /** What being opened by name, or the time it is, is worth. */
    private fun bonus(it: Item, today: Long): Int {
        if (it.rank == Rank.NAMED) return 50
        if (it.day == 0L || it.rank == Rank.PLAIN) return 0
        val ahead = it.day - today
        return when {
            it.rank == Rank.EVENT -> if (ahead in 0..7) 150 else if (ahead in 8..30) 100 else if (ahead in -7..-1) 60 else 0
            ahead < 0 -> 100 shr minOf(-ahead / 90, 7L).toInt()
            else -> 100
        }
    }

    class Hit(val score: Int, val item: Item)

    class Group(val source: String, val count: Int, val hits: List<Hit>)

    private class Standing(val score: Int, val away: Long, val hay: String, val source: Int, val id: String) : Comparable<Standing> {
        override fun compareTo(other: Standing): Int = ORDER.compare(this, other)

        private companion object {
            /** The best score, then what is closest to now, then A to Z, then the source and the id. */
            val ORDER = compareByDescending<Standing> { it.score }.thenBy { it.away }.thenBy { it.hay }.thenBy { it.source }.thenBy { it.id }
        }
    }

    private fun standing(source: String, hit: Hit, clock: Long): Standing =
        Standing(hit.score, hit.item.at?.let { abs(it - clock) } ?: FAR, hit.item.hay, SOURCES.indexOf(source).let { if (it < 0) SOURCES.size else it }, hit.item.id)

    /** How many of [items] match, and the best [limit]; null when none does. */
    fun find(source: String, items: List<Item>, query: Query, now: LocalDateTime, limit: Int = 5): Group? {
        if (query.isEmpty) return null
        val today = number(now.toLocalDate())
        val clock = minutes(now.truncatedTo(ChronoUnit.MINUTES))
        val hits = items.filter { holds(it, query) }.mapNotNull { score(it, query, today)?.let { points -> Hit(points, it) } }
        if (hits.isEmpty()) return null
        return Group(source, hits.size, hits.sortedBy { standing(source, it, clock) }.take(limit))
    }

    /** The sources with something found, the one with the best result first. */
    fun search(pools: Map<String, List<Item>>, query: Query, now: LocalDateTime, limit: Int = 5): List<Group> =
        pools.mapNotNull { (source, items) -> find(source, items, query, now, limit) }.sortedBy { standing(it.source, it.hits[0], minutes(now)) }

    /** "source:id" of the best [TOP] results of [groups], at most [TOP_EACH] from one source. */
    fun top(groups: List<Group>, now: LocalDateTime): List<String> =
        groups.flatMap { g -> g.hits.take(TOP_EACH).map { standing(g.source, it, minutes(now)) to "${g.source}:${it.item.id}" } }
            .sortedBy { it.first }.take(TOP).map { it.second }

    // ---- what to draw bold -------------------------------------------------------------------------

    /** The spans of [title] the query matched, as [start, end) pairs in UTF-16 units. */
    fun marks(title: String, query: Query): List<List<Int>> {
        val text = first(title, MAX_TITLE)
        val hay = StringBuilder()
        val starts = mutableListOf<Int>()
        val ends = mutableListOf<Int>()
        fun put(part: String, start: Int, end: Int) {
            hay.append(part)
            repeat(part.length) {
                starts += start
                ends += end
            }
        }
        var unit = 0
        var inside = false // in a word
        while (unit < text.length) {
            val size = Character.charCount(text.codePointAt(unit))
            fold(text.substring(unit, unit + size)).codePoints().forEach { f ->
                val part = String(Character.toChars(f))
                if (!WORD.matches(part)) {
                    inside = false
                } else {
                    if (!inside) put(" ", unit, unit)
                    inside = true
                    put(part, unit, unit + size)
                }
            }
            unit += size
        }
        val spans = mutableListOf<List<Int>>()
        for (p in query.patterns + query.loose.mapNotNull { it.pattern }) {
            var at = hay.indexOf(p)
            while (at >= 0) {
                spans += listOf(starts[at + 1], ends[at + p.length - 1])
                at = hay.indexOf(p, at + 1)
            }
        }
        val joined = mutableListOf<List<Int>>()
        for (span in spans.sortedWith(compareBy({ it[0] }, { it[1] }))) {
            val before = joined.lastOrNull()
            if (before != null && span[0] <= before[1]) joined[joined.lastIndex] = listOf(before[0], maxOf(before[1], span[1])) else joined += span
        }
        return joined
    }
}
