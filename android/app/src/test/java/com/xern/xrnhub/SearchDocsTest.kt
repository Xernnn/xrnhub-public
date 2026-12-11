package com.xern.xrnhub

import com.xern.xrnhub.data.DeviceRow
import com.xern.xrnhub.data.Opens
import com.xern.xrnhub.data.SearchAnswer
import com.xern.xrnhub.data.SearchGroup
import com.xern.xrnhub.data.SearchResult
import com.xern.xrnhub.data.best
import com.xern.xrnhub.data.deviceGroup
import com.xern.xrnhub.data.docJson
import com.xern.xrnhub.data.more
import com.xern.xrnhub.data.searchPath
import com.xern.xrnhub.data.searchable
import com.xern.xrnhub.data.withDevice
import com.xern.xrnhub.ui.marked
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The hub's answer read, and this phone's own mail and notes ranked and put among it. Made-up mail only. */
class SearchDocsTest {
    private val now = LocalDateTime.parse("2026-12-10T10:00")
    private fun ms(at: String) = LocalDateTime.parse(at).toInstant(ZoneOffset.UTC).toEpochMilli()
    private fun clock(at: Long) = LocalDateTime.ofInstant(Instant.ofEpochMilli(at), ZoneOffset.UTC)
    private fun group(source: String, typed: String, vararg rows: DeviceRow) = deviceGroup(source, rows.toList(), typed, now, ::clock)
    private fun result(source: String, id: String, score: Int) = SearchResult(source, id, "$source $id", score = score)

    @Test fun the_answer_is_read_with_what_this_version_doesnt_know_left_out() {
        val doc = docJson.decodeFromString(SearchAnswer.serializer(), """
            {"q": "dent", "ready": false, "took": 18, "groups": [{"source": "calendar", "count": 3, "results": [
              {"source": "calendar", "kind": "event", "id": "1", "title": "Dentist", "sub": "Wed 16 Dec 09:00", "figure": null, "when": "2026-12-16T09:00:00+11:00",
               "score": 1150, "marks": [[0, 4]], "open": {"app": "xrncal", "verb": "event", "uid": "u@x", "at": "2026-12-16T09:00:00+11:00", "new": 1}},
              {"source": "calendar", "id": "2", "title": "Off", "open": null}]}],
             "top": ["calendar:1"], "jump": [{"app": "xrnimg", "verb": "search", "q": "dent"}]}""")
        assertFalse(doc.ready)
        assertEquals(3, doc.groups[0].count)
        assertEquals(Opens("xrncal", "event", uid = "u@x", at = "2026-12-16T09:00:00+11:00"), doc.groups[0].results[0].open)
        assertNull(doc.groups[0].results[1].open)
        assertEquals(listOf(listOf(0, 4)), doc.groups[0].results[0].marks)
        assertEquals("dent", doc.jump[0].q)
    }

    @Test fun mail_is_ranked_as_the_laptop_ranks_it_and_notes_without_their_age() {
        val mail = group(
            "mail", "dentist form",
            DeviceRow("old", "Dentist form", "Sam Lee", ms("2025-01-01T09:00"), "", "alex@example.org"),
            DeviceRow("text", "Hello", "Sam Lee", ms("2026-12-10T08:30"), "the dentist's form", "alex@example.org"),
            DeviceRow("new", "Your dentist", "Clinic", ms("2026-12-01T09:00"), "", "alex@example.com"),
        )!!
        assertEquals(listOf("alex@example.org old", "alex@example.com new", "alex@example.org text"), mail.results.map { it.id })
        // All in the title and as typed; the title and the text; the text alone. Newer mail has more of the 100 for its age.
        assertEquals(listOf(900 + (100 shr 7), 500, 300), mail.results.map { it.score })
        assertEquals("Clinic · 1 Dec · alex@example.com", mail.results[1].sub)
        assertEquals("Sam Lee · 08:30 · alex@example.org", mail.results[2].sub)
        assertEquals("Sam Lee · 1 Jan 2025 · alex@example.org", mail.results[0].sub)
        assertEquals(listOf(listOf(5, 12)), mail.results[1].marks)
        assertEquals(Opens("xrnmail", "thread", account = "alex@example.com", thread = "new"), mail.results[1].open)

        val notes = group("notes", "dentist", DeviceRow("n1", "Dentist", "Health", ms("2020-01-01T09:00"), ""), DeviceRow("n2", "", "", ms("2026-12-01T09:00"), "see the dentist"))!!
        assertEquals(listOf(900, 200), notes.results.map { it.score })
        assertEquals(listOf("Health · 1 Jan 2020", "1 Dec"), notes.results.map { it.sub })
        assertEquals(Opens("xrnnote", "note", id = "n1"), notes.results[0].open)
        assertEquals("see the dentist", notes.results[1].snippet)
        assertNull(group("notes", "dentist"))
    }

    @Test fun the_phones_groups_go_among_the_hubs_by_their_scores() {
        val hub = SearchAnswer(
            groups = listOf(SearchGroup("calendar", 3, listOf(result("calendar", "a", 1050), result("calendar", "b", 660))), SearchGroup("tabs", 1, listOf(result("tabs", "t", 800)))),
            top = listOf("calendar:a", "tabs:t", "calendar:b"), jump = listOf(Opens("xrnimg", "search", q = "x"), Opens("xrnnote", "search", q = "x")),
        )
        val mail = SearchGroup("mail", 3, listOf(result("mail", "1", 1000), result("mail", "2", 900), result("mail", "3", 890)))
        val notes = SearchGroup("notes", 1, listOf(result("notes", "n", 200)))
        val doc = withDevice(hub, listOf(mail, notes))
        assertEquals(listOf("calendar", "mail", "tabs", "notes"), doc.groups.map { it.source })
        // The best four, two at most from one source.
        assertEquals(listOf("calendar:a", "mail:1", "mail:2", "tabs:t"), doc.best().map { it.key })
        assertEquals("the notes are here, so nothing leads to their own search", listOf("xrnimg"), doc.jump.map { it.app })
        // Offline, the phone's own still show; a lone group has no Top over it.
        assertEquals(listOf("mail", "notes"), withDevice(null, listOf(mail, notes)).groups.map { it.source })
        assertEquals(emptyList<SearchResult>(), withDevice(null, listOf(mail)).best())
        assertEquals(hub.groups, withDevice(hub, emptyList()).groups)
    }

    @Test fun a_source_from_a_newer_hub_is_left_out_of_top() {
        val doc = SearchAnswer(groups = listOf(SearchGroup("calendar", 1, listOf(result("calendar", "a", 9))), SearchGroup("films", 1, listOf(result("films", "f", 8)))), top = listOf("calendar:a", "films:f"))
        assertEquals(emptyList<SearchResult>(), doc.best())
    }

    @Test fun the_rest_of_a_group_is_up_to_fifty() {
        val group = SearchGroup("money", 120, emptyList())
        assertEquals(45, group.more(5))
        assertEquals(0, group.more(50))
        assertEquals(7, SearchGroup("money", 12).more(5))
        assertEquals(0, SearchGroup("money", 5).more(5))
    }

    @Test fun what_is_typed_goes_encoded_and_from_two_characters_on() {
        assertEquals("api/v1/search?q=%C4%90%C3%A0%20L%E1%BA%A1t%20%26%20a%2Bb%23", searchPath("Đà Lạt & a+b#"))
        assertEquals("api/v1/search?q=dent&source=money&limit=50", searchPath("dent", "money", 50))
        assertEquals(200, searchPath("x".repeat(500)).substringAfter("q=").length)
        assertEquals(listOf(false, false, false, true, true), listOf("", " a ", "🎂", "ab", "đi").map(::searchable))
    }

    @Test fun spans_that_dont_fit_the_title_are_left_out() {
        fun bold(text: String, vararg marks: List<Int>) = marked(text, marks.toList()).let { a -> a.spanStyles.map { a.text.substring(it.start, it.end) } }
        assertEquals(listOf("Dent", "ist"), bold("Dentist", listOf(0, 4), listOf(4, 7)))
        assertEquals(emptyList<String>(), bold("Dentist", listOf(3), listOf(-1, 2), listOf(5, 5), listOf(0, 99)))
        assertEquals("Dentist", marked("Dentist", listOf(listOf(0, 99))).text)
        assertTrue(marked("", emptyList()).text.isEmpty())
    }
}
