package com.xern.xrnhub

import com.xern.xrnhub.data.Find
import java.io.File
import java.time.LocalDate
import java.time.LocalDateTime
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The port of the hub's find.py against the cases both must answer (tests/search_cases.json). */
class FindTest {
    private val cases = Json.parseToJsonElement(File(System.getProperty("xrnhub.searchCases")!!).readText()).jsonObject
    private val now = LocalDateTime.parse("2026-12-10T10:00")

    private val JsonElement.text get() = jsonPrimitive.content
    private fun clock(text: String): LocalDateTime = if (text.length == 10) LocalDate.parse(text).atStartOfDay() else LocalDateTime.parse(text)
    private fun JsonObject.some(key: String): JsonElement? = this[key].takeIf { it != null && it != JsonNull }

    private fun pools(things: JsonArray): Map<String, List<Find.Item>> = things.map { it.jsonObject }.groupBy({ it.getValue("source").text }) { t ->
        Find.item(
            t.getValue("id").text, t.getValue("title").text, t.some("other")?.jsonArray?.map { it.text }.orEmpty(),
            when (val rank = t.some("rank")?.text.orEmpty()) {
                "" -> Find.Rank.PLAIN
                "named" -> Find.Rank.NAMED
                "event" -> Find.Rank.EVENT
                "dated" -> Find.Rank.DATED
                else -> error(rank)
            },
            t.some("at")?.let { clock(it.text) }, t.some("days")?.jsonArray?.let { (a, b) -> LocalDate.parse(a.text) to LocalDate.parse(b.text) },
            t.some("cents")?.jsonPrimitive?.long, t.some("wordless")?.jsonPrimitive?.boolean ?: false,
        )
    }

    @Test fun folding() {
        for ((text, folded) in cases.getValue("fold").jsonArray.map { it.jsonArray }) assertEquals(text.text, folded.text, Find.fold(text.text))
    }

    @Test fun words() {
        for ((text, words) in cases.getValue("words").jsonArray.map { it.jsonArray }) assertEquals(text.text, words.jsonArray.map { it.text }, Find.words(text.text))
    }

    @Test fun what_is_found_and_in_which_order() {
        val sets = cases.getValue("sets").jsonObject.mapValues { pools(it.value.jsonArray) }
        val searches = cases.getValue("searches").jsonArray.map { it.jsonObject }
        assertTrue("there are some", searches.size > 20)
        for (case in searches) {
            val at = clock(case.getValue("now").text)
            val says = "${case.getValue("set").text}: ${case.getValue("q").text}"
            val groups = Find.search(sets.getValue(case.getValue("set").text), Find.parse(case.getValue("q").text, at.toLocalDate()), at, case["limit"]?.jsonPrimitive?.int ?: 5)
            val wanted = case.getValue("groups").jsonArray.map { g ->
                Triple(g.jsonArray[0].text, g.jsonArray[1].jsonPrimitive.int, g.jsonArray[2].jsonArray.map { it.jsonArray[0].text to it.jsonArray[1].jsonPrimitive.int })
            }
            assertEquals(says, wanted, groups.map { g -> Triple(g.source, g.count, g.hits.map { it.item.id to it.score }) })
            assertEquals(says, case.getValue("top").jsonArray.map { it.jsonPrimitive.contentOrNull }, Find.top(groups, at))
        }
    }

    @Test fun what_is_bold() {
        for (case in cases.getValue("marks").jsonArray.map { it.jsonObject }) {
            val query = Find.parse(case.getValue("q").text, clock(case.getValue("now").text).toLocalDate())
            assertEquals(case.toString(), case.getValue("marks").jsonArray.map { m -> m.jsonArray.map { it.jsonPrimitive.int } }, Find.marks(case.getValue("title").text, query))
        }
    }

    // As tests/test_search.py has it.
    @Test fun only_the_first_20_words_and_200_characters_count() {
        val typed = (0 until 20).joinToString(" ") { "w${it}x" }
        val items = listOf(Find.item("a", typed))
        fun found(q: String) = Find.find("home", items, Find.parse(q, now.toLocalDate()), now)
        assertNotNull(found("$typed other"))
        assertNotNull(found("w0x" + " ".repeat(197) + "other"))
        assertNull(found("w0x" + " ".repeat(190) + "other"))
    }

    @Test fun nothing_typed_finds_nothing() {
        val items = listOf(Find.item("a", "Dentist"))
        for (q in listOf("", "  ", "%", "*", ",,,")) assertNull(q, Find.find("home", items, Find.parse(q, now.toLocalDate()), now))
    }
}
