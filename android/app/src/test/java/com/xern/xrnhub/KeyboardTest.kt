package com.xern.xrnhub

import com.xern.xrnhub.data.Committed
import com.xern.xrnhub.data.KeyboardRelease
import com.xern.xrnhub.data.KeyboardState
import com.xern.xrnhub.data.Refused
import com.xern.xrnhub.data.WordChange
import com.xern.xrnhub.data.WordRules
import com.xern.xrnhub.data.WordsKeyboard
import com.xern.xrnhub.data.WordsLift
import com.xern.xrnhub.data.WordsMemory
import com.xern.xrnhub.data.WordsPage
import com.xern.xrnhub.data.WordsPushed
import com.xern.xrnhub.data.WordsServer
import com.xern.xrnhub.data.docJson
import com.xern.xrnhub.data.downloadProblem
import com.xern.xrnhub.data.keyboardUpdate
import com.xern.xrnhub.data.readyWords
import com.xern.xrnhub.data.rows
import com.xern.xrnhub.data.sha256Of
import com.xern.xrnhub.data.syncRound
import com.xern.xrnhub.data.syncWords
import com.xern.xrnhub.data.usable
import java.io.File
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.long
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** xrnkey through this app: its updates and its words. Made-up words and builds only. */
class KeyboardTest {
    @get:Rule val tmp = TemporaryFolder()

    private val sha = "ab".repeat(32)
    private fun release(code: Long = 21, apk: String = "xrnkey-21.apk", size: Long = 9, sha256: String = sha) =
        KeyboardRelease(code, "0.10.0", apk, size, sha256)

    // ---- updates --------------------------------------------------------------------------------

    @Test fun only_a_newer_build_than_the_installed_one_is_offered() {
        assertEquals(release(), keyboardUpdate(release(code = 21), installedCode = 20))
        assertNull(keyboardUpdate(release(code = 21), installedCode = 21)) // the same
        assertNull(keyboardUpdate(release(code = 21), installedCode = 22)) // older than what's here
        assertNull(keyboardUpdate(release(code = 21), installedCode = null)) // no keyboard on this phone
        assertNull(keyboardUpdate(null, installedCode = 20))
        assertEquals("Keyboard update ready · 0.10.0", readyWords(release()))
    }

    @Test fun a_release_that_names_no_plain_apk_or_hash_is_none() {
        for (bad in listOf(release(apk = "../x.apk"), release(apk = "x.zip"), release(apk = ""), release(size = 0),
            release(size = 300L * 1024 * 1024), release(sha256 = "AB".repeat(32)), release(sha256 = "ab"), release(code = 0))) {
            assertNull(bad.toString(), usable(bad))
            assertNull(keyboardUpdate(bad, installedCode = 1))
        }
    }

    @Test fun the_hubs_app_json_reads_with_more_in_it() {
        val text = """{"versionCode":21,"versionName":"0.10.0","apk":"xrnkey-21.apk","size":9,"sha256":"$sha","built":"x"}"""
        assertEquals(release(), docJson.decodeFromString(KeyboardRelease.serializer(), text))
    }

    @Test fun a_download_must_be_the_size_and_hash_app_json_says() {
        val file = tmp.newFile("xrnkey-21.apk").apply { writeBytes("made up!!".toByteArray()) }
        val good = release(size = 9, sha256 = sha256Of(file))
        assertNull(downloadProblem(file, good))
        assertEquals("Download damaged", downloadProblem(file, good.copy(sha256 = sha)))
        assertEquals("Download damaged", downloadProblem(file, good.copy(size = 10)))
        file.writeBytes("made up?!".toByteArray()) // same size, other bytes
        assertEquals("Download damaged", downloadProblem(file, good))
        assertEquals("Download missing", downloadProblem(File(tmp.root, "none.apk"), good))
    }

    // ---- the words' rules -----------------------------------------------------------------------

    @Test fun what_changed_on_the_phone_since_the_last_sync() {
        val base = mapOf("phở" to 3.0, "bún" to 2.0, "ăn phở" to 2.0)
        val local = mapOf("phở" to 4.0, "bún" to 2.0, "chè" to 2.0)
        assertEquals(
            listOf(WordChange("phở", 4.0, 99), WordChange("chè", 2.0, 99), WordChange("ăn phở", null, 99)),
            WordRules.localChanges(base, local, first = false, now = 99),
        )
        // A first sync sends at 0, which only adds, and deletes nothing.
        assertEquals(local.map { (k, c) -> WordChange(k, c, 0) }, WordRules.localChanges(base, local, first = true, now = 99))
    }

    @Test fun the_patch_is_only_what_differs_as_the_keyboard_keeps_it() {
        val local = mapOf("phở" to 3.0, "bún" to 2.0, "chè" to 0.333333)
        val remote = mapOf("phở" to 3.0, "bún" to null, "cơm" to 2.5, "chè" to 1.0 / 3, "gone" to null, "xôi" to 7.123456789)
        assertEquals("bún\t-\ncơm\t2.5\nxôi\t7.12346\n", WordRules.patch(local, remote))
        assertEquals(mapOf("phở" to 3.0, "chè" to 0.333333, "cơm" to 2.5, "xôi" to 7.12346), WordRules.nextBase(local, remote))
        assertEquals("phở\t3\nxôi\t7.12346\n", WordRules.format(mapOf("phở" to 3.0, "xôi" to 7.12346)))
    }

    @Test fun pushes_and_patch_parts_stay_within_what_each_side_takes() {
        val many = (0 until WordRules.MAX_CHANGES + 2).map { WordChange("từ$it", 1.0, 5) }
        assertEquals(listOf(WordRules.MAX_CHANGES, 2), WordRules.pushes(many).map { it.size })
        val long = (0 until 3000).map { WordChange("x".repeat(60), 1.0, 5) }
        WordRules.pushes(long).forEach { assertTrue(WordRules.pushBody(0, it).toByteArray().size <= 256 * 1024) }
        val patch = (0 until 20_000).joinToString("") { "từ$it\t2\n" }
        val parts = WordRules.parts(patch)
        assertTrue(parts.size > 1)
        assertEquals(patch, parts.joinToString(""))
        parts.forEach { assertTrue(it.length <= WordRules.MAX_PART && it.endsWith("\n")) }
    }

    @Test fun a_push_is_the_json_the_hub_takes_and_a_page_reads_back() {
        val body = Json.parseToJsonElement(WordRules.pushBody(7, listOf(WordChange("phở", 3.0, 5), WordChange("bún", null, 6))))
        assertEquals(7L, body.jsonObject["base"]!!.jsonPrimitive.long)
        assertEquals("""[["phở",3.0,5],["bún",null,6]]""", body.jsonObject["changes"]!!.jsonArray.toString())
        val page = docJson.decodeFromString(WordsPage.serializer(), """{"seq":3,"next":2,"more":true,"words":[["phở",3.0,5],["bún",null,6]]}""")
        assertEquals(listOf("phở" to 3.0, "bún" to null), page.rows())
    }

    // ---- a whole sync, against a stand-in for the hub with its merge rule -----------------------

    /**
     * The hub's keyboard words (hublib/keyboard.py), in memory, with its pages two rows long. With
     * [guard], it refuses (409) a push deleting more than max(20, 25 %) of what it holds, unless
     * `clearAll` says the owner asked.
     */
    private class FakeHub(val guard: Boolean = false) : WordsServer {
        val rows = LinkedHashMap<String, Triple<Double?, Long, Long>>() // count, at, seq
        var seq = 0L
        val clearAlls = mutableListOf<Boolean>()
        var purged = 0L // the newest seq of tombstones it has purged (hub-server's S-c)

        /**
         * Forgets deletions, as the hub does after 90 days, and gives what's left new numbers above
         * them, so a first sync paging from 0 never asks from below [purged].
         */
        fun purge() {
            purged = seq
            rows.entries.removeAll { it.value.first == null }
            rows.keys.toList().forEach { k -> rows[k] = rows.getValue(k).copy(third = ++seq) }
        }

        override fun push(base: Long, changes: List<WordChange>, clearAll: Boolean): WordsPushed {
            if (base in 1 until purged) throw Refused(410)
            clearAlls += clearAll
            val held = live().size
            val deleting = changes.count { it.count == null && rows[it.key]?.first != null }
            if (guard && !clearAll && deleting > maxOf(20, held / 4)) throw Refused(409)
            val before = seq
            for (c in changes) {
                val old = rows[c.key]
                val new: Pair<Double?, Long> = when {
                    old == null || old.third <= base -> c.count to c.at
                    c.count != null && old.first != null -> maxOf(c.count, old.first!!) to maxOf(c.at, old.second)
                    c.count == null && old.first == null -> null to maxOf(c.at, old.second)
                    c.at > old.second || (c.at == old.second && c.count != null) -> c.count to c.at
                    else -> old.first to old.second
                }
                if (old != null && new == (old.first to old.second)) continue
                seq++
                rows[c.key] = Triple(new.first, new.second, seq)
            }
            return WordsPushed(before, seq)
        }

        override fun pull(since: Long): WordsPage {
            if (since in 1 until purged) throw Refused(410)
            val after = rows.entries.filter { it.value.third > since }.sortedBy { it.value.third }
            val page = after.take(2)
            return WordsPage(seq, page.lastOrNull()?.value?.third ?: since, after.size > 2, page.map { (k, v) ->
                JsonArray(listOf(JsonPrimitive(k), v.first?.let(::JsonPrimitive) ?: JsonNull, JsonPrimitive(v.second)))
            })
        }

        fun live() = rows.filterValues { it.first != null }.mapValues { it.value.first!! }
    }

    /** A device: its table, and what it kept of the last round. */
    private class Device(var table: Map<String, Double>) {
        var base: Map<String, Double> = emptyMap()
        var cursor = 0L
        var first = true

        fun sync(hub: FakeHub, now: Long) {
            val round = syncRound(hub, table, base, cursor, first, now)
            table = parseBack(table, round.patch)
            base = round.base
            cursor = round.cursor
            first = false
        }

        /** The keyboard applying a patch, as its WordsTable does. */
        private fun parseBack(table: Map<String, Double>, patch: String): Map<String, Double> {
            val out = LinkedHashMap(table)
            patch.lineSequence().filter { it.isNotEmpty() }.forEach { line ->
                val (k, v) = line.split('\t')
                if (v == "-") out.remove(k) else out[k] = v.toDouble()
            }
            return out
        }
    }

    @Test fun two_devices_end_up_with_the_union_and_a_deletion_reaches_both() {
        val hub = FakeHub()
        val phone = Device(mapOf("phở" to 3.0, "ăn phở" to 2.0))
        val laptop = Device(mapOf("bún" to 9.0))
        phone.sync(hub, 10)
        laptop.sync(hub, 20)
        phone.sync(hub, 30)
        val all = mapOf("phở" to 3.0, "ăn phở" to 2.0, "bún" to 9.0)
        assertEquals(all, phone.table)
        assertEquals(all, laptop.table)

        phone.table = phone.table - "phở" - "ăn phở" // forgotten on the phone
        phone.sync(hub, 40)
        laptop.sync(hub, 50)
        assertEquals(mapOf("bún" to 9.0), laptop.table)
        assertEquals(mapOf("bún" to 9.0), hub.live())
    }

    @Test fun both_changing_one_word_keep_the_larger_and_a_fade_goes_through() {
        val hub = FakeHub()
        val phone = Device(mapOf("phở" to 3.0))
        val laptop = Device(emptyMap())
        phone.sync(hub, 10)
        laptop.sync(hub, 20)
        phone.table = mapOf("phở" to 5.0)
        laptop.table = mapOf("phở" to 7.0)
        phone.sync(hub, 30)
        laptop.sync(hub, 40)
        phone.sync(hub, 50)
        assertEquals(7.0, phone.table["phở"])
        assertEquals(7.0, laptop.table["phở"])
        phone.table = mapOf("phở" to 6.3) // the month's fade: a count can go down
        phone.sync(hub, 60)
        laptop.sync(hub, 70)
        assertEquals(6.3, laptop.table["phở"])
    }

    @Test fun a_keyboard_that_lost_its_words_gets_them_back_and_deletes_nothing() {
        val hub = FakeHub()
        val phone = Device(mapOf("phở" to 3.0, "bún" to 2.0))
        phone.sync(hub, 10)
        val reinstalled = Device(emptyMap()) // a new table id: a first sync again
        reinstalled.sync(hub, 20)
        assertEquals(mapOf("phở" to 3.0, "bún" to 2.0), reinstalled.table)
        assertEquals(mapOf("phở" to 3.0, "bún" to 2.0), hub.live())
    }

    @Test fun nothing_changed_sends_nothing_and_patches_nothing() {
        val hub = FakeHub()
        val phone = Device(mapOf("phở" to 2.71828))
        phone.sync(hub, 10)
        val round = syncRound(hub, phone.table, phone.base, phone.cursor, first = false, now = 20)
        assertEquals(0, round.sent)
        assertEquals("", round.patch)
    }

    // ---- the whole sync with the keyboard: a mass deletion pauses --------------------------------

    /** A phone: the keyboard's provider over [held], and what the hub app kept of the last round. */
    private class Phone(var held: Map<String, Double>, val id: String = "table-1") : WordsKeyboard, WordsMemory {
        var cleared = 0L
        var text: String? = null // the file as it reads, when that isn't [held]
        var loses = false // restarted between put and commit: an older keyboard applies nothing and says 0/0/0
        var countsLines = false // a keyboard that answers with the lines it went through
        var fadedKeys = emptySet<String>() // what its monthly fade dropped
        val puts = mutableListOf<String>()
        override var table: String? = null
        override var cursor = 0L
        override var syncedAt = 0L
        var kept: Map<String, Double> = emptyMap()

        override fun state() = KeyboardState(learn = true, sync = true, id = id, cleared = cleared)
        override fun words() = text ?: WordRules.format(held)
        override fun put(token: String, text: String) {
            puts += text
        }

        /** As the keyboard's WordsTable applies a patch. */
        override fun commit(token: String, lines: Int): Committed {
            val patch = if (loses) "" else puts.joinToString("")
            puts.clear()
            val out = LinkedHashMap(held)
            var set = 0
            var deleted = 0
            patch.lineSequence().filter { it.isNotEmpty() }.forEach { line ->
                val (k, v) = line.split('\t')
                if (v == "-") {
                    if (out.remove(k) != null) deleted++
                } else {
                    out[k] = v.toDouble()
                    set++
                }
            }
            held = out
            return Committed(set, deleted, 0, if (countsLines) patch.lineSequence().count { it.isNotEmpty() } else null)
        }

        override fun faded() = fadedKeys
        override fun base() = kept
        override fun keep(table: String, base: Map<String, Double>, cursor: Long) {
            this.table = table
            kept = base
            this.cursor = cursor
        }

        fun sync(hub: WordsServer, now: Long, lift: WordsLift = WordsLift.None): String =
            syncWords(this, hub, this, now, lift).also { if (it == "synced") syncedAt = now }
    }

    private fun words(n: Int, from: Int = 0) = (from until from + n).associate { "từ$it" to 2.0 }

    @Test fun an_emptied_word_file_deletes_nothing_anywhere_and_pauses() {
        val hub = FakeHub()
        val phone = Phone(words(30))
        val laptop = Device(emptyMap())
        assertEquals("synced", phone.sync(hub, 10))
        laptop.sync(hub, 20)
        phone.text = "" // a power-off just after a save left the file empty; the table's id is the same
        assertEquals("paused", phone.sync(hub, 30))
        laptop.sync(hub, 40)
        assertEquals(words(30), hub.live())
        assertEquals(words(30), laptop.table)
        // Even a handful of words: an empty file says nothing about them.
        val small = Phone(words(3), id = "table-2")
        val other = FakeHub()
        small.sync(other, 10)
        small.text = "# xrnkey: words and word pairs learned on this device\n"
        assertEquals("paused", small.sync(other, 20))
        assertEquals(words(3), other.live())
    }

    @Test fun a_round_that_would_delete_most_words_pauses_and_sends_nothing() {
        val hub = FakeHub()
        val phone = Phone(words(100))
        phone.sync(hub, 10)
        val seq = hub.seq
        phone.held = words(40) // cut short: 60 of 100 gone
        assertEquals("paused", phone.sync(hub, 20))
        assertEquals(seq, hub.seq)
        assertEquals(words(100), hub.live())
        assertEquals(words(100), phone.kept) // the last good round stays the starting point
    }

    @Test fun a_few_deletions_and_the_monthly_fade_still_go_through() {
        assertFalse(WordRules.tooManyGone(words(100), words(80))) // 20 deleted by hand
        assertFalse(WordRules.tooManyGone(words(1000), words(750))) // the fade drops a quarter
        assertTrue(WordRules.tooManyGone(words(1000), words(749)))
        assertTrue(WordRules.tooManyGone(words(60), words(39))) // 21 is past both
        assertFalse(WordRules.tooManyGone(words(30), words(10))) // 20 always may go, even two thirds of a small table
        assertTrue(WordRules.tooManyGone(words(5), emptyMap())) // but never all of them
        assertFalse(WordRules.tooManyGone(emptyMap(), emptyMap()))

        val hub = FakeHub()
        val phone = Phone(words(1000))
        phone.sync(hub, 10)
        phone.held = words(800, from = 200) // the month's fade took 200
        assertEquals("synced", phone.sync(hub, 20))
        assertEquals(words(800, from = 200), hub.live())
    }

    @Test fun restore_brings_the_hubs_words_back_and_deletes_nothing() {
        val hub = FakeHub()
        val phone = Phone(words(100))
        phone.sync(hub, 10)
        phone.held = words(10) + mapOf("mới" to 1.0)
        assertEquals("paused", phone.sync(hub, 20))
        assertEquals("synced", phone.sync(hub, 30, WordsLift.Restore))
        assertEquals(words(100) + mapOf("mới" to 1.0), phone.held)
        assertEquals(words(100) + mapOf("mới" to 1.0), hub.live())
        assertEquals("synced", phone.sync(hub, 40)) // and the next round is an ordinary one
    }

    @Test fun delete_everywhere_lifts_the_pause_for_one_round_and_says_so_to_the_hub() {
        val hub = FakeHub(guard = true)
        val phone = Phone(words(100))
        val laptop = Device(emptyMap())
        phone.sync(hub, 10)
        laptop.sync(hub, 20)
        phone.held = words(5)
        assertEquals("paused", phone.sync(hub, 30))
        assertEquals("synced", phone.sync(hub, 40, WordsLift.DeleteEverywhere))
        assertEquals(true, hub.clearAlls.last())
        laptop.sync(hub, 50)
        assertEquals(words(5), hub.live())
        assertEquals(words(5), laptop.table)
        phone.held = words(2)
        assertEquals("synced", phone.sync(hub, 60)) // three is under the limit, and asks for no lift
        assertEquals(false, hub.clearAlls.last())
    }

    @Test fun clear_all_on_the_keyboard_since_the_last_round_deletes_everywhere() {
        val hub = FakeHub(guard = true)
        val phone = Phone(words(100))
        phone.sync(hub, 10)
        phone.held = emptyMap()
        phone.cleared = 5 // a Clear all from before the last round says nothing now
        assertEquals("paused", phone.sync(hub, 20))
        phone.cleared = 15
        assertEquals("synced", phone.sync(hub, 30))
        assertEquals(emptyMap<String, Double>(), hub.live())
    }

    @Test fun the_hubs_own_guard_pauses_the_round_and_keeps_the_base() {
        val hub = FakeHub()
        val phone = Phone(words(100))
        phone.sync(hub, 10)
        phone.held = words(85) // 15 deleted here, but the laptop deleted others this hour: the hub says 409
        val kept = phone.kept
        val cursor = phone.cursor
        val refusing = object : WordsServer by hub {
            override fun push(base: Long, changes: List<WordChange>, clearAll: Boolean): WordsPushed = throw Refused(409)
        }
        assertEquals("paused", phone.sync(refusing, 20))
        assertEquals(kept, phone.kept)
        assertEquals(cursor, phone.cursor)
        assertEquals(words(100), hub.live())
    }

    // ---- a patch the keyboard didn't take -------------------------------------------------------

    @Test fun a_patch_the_keyboard_lost_fails_the_round_and_keeps_the_last_base() {
        val hub = FakeHub()
        val phone = Phone(words(3))
        val laptop = Device(emptyMap())
        phone.sync(hub, 10)
        laptop.sync(hub, 20)
        laptop.table = laptop.table + words(2, from = 50) // two words added on the laptop
        laptop.sync(hub, 30)
        val kept = phone.kept
        phone.loses = true
        assertTrue(phone.sync(hub, 40) != "synced")
        assertEquals(kept, phone.kept) // not marked applied
        assertEquals(words(3), phone.held)
        // The next round, with the keyboard whole again, brings them, and deletes nothing.
        phone.loses = false
        assertEquals("synced", phone.sync(hub, 50))
        assertEquals(words(3) + words(2, from = 50), phone.held)
        assertEquals(words(3) + words(2, from = 50), hub.live())
    }

    @Test fun a_commit_counts_as_taken_only_when_every_line_is_accounted_for() {
        // A keyboard that counts lines says so; a delete of a word it dropped meanwhile still counts there.
        assertTrue(Committed(set = 1, deleted = 0, skipped = 0, lines = 2).took(2))
        assertFalse(Committed(set = 2, deleted = 0, skipped = 0, lines = 1).took(2)) // a part lost
        // An older keyboard: what it set, deleted and skipped must add up.
        assertTrue(Committed(set = 1, deleted = 1, skipped = 0).took(2))
        assertFalse(Committed(set = 0, deleted = 0, skipped = 0).took(2)) // the token it didn't hold
        assertFalse(Committed(set = 1, deleted = 0, skipped = 0).took(2))

        val hub = FakeHub()
        val phone = Phone(words(3))
        phone.countsLines = true
        phone.sync(hub, 10)
        hub.push(hub.seq, listOf(WordChange("mới", 1.0, 15)))
        assertEquals("synced", phone.sync(hub, 20))
        assertEquals(1.0, phone.held["mới"])
    }

    // ---- deletions the hub has purged -----------------------------------------------------------

    @Test fun a_cursor_older_than_the_hubs_purge_runs_the_round_as_a_first_one() {
        val hub = FakeHub()
        val phone = Phone(words(3))
        val laptop = Device(emptyMap())
        phone.sync(hub, 10)
        laptop.sync(hub, 20)
        laptop.table = laptop.table - "từ0" + words(2, from = 50)
        laptop.sync(hub, 30)
        phone.held = phone.held + mapOf("mới" to 1.0)
        hub.purge() // its tombstone for từ0 is gone, and so is what the phone's cursor pointed past
        assertEquals("synced", phone.sync(hub, 40))
        // Adds only: the phone's words and the laptop's meet, and từ0, held here, comes back.
        val all = words(3) + words(2, from = 50) + mapOf("mới" to 1.0)
        assertEquals(all, phone.held)
        assertEquals(all, hub.live())
        assertEquals(hub.seq, phone.cursor)
        assertEquals("synced", phone.sync(hub, 50))
    }

    @Test fun a_410_on_a_first_round_fails_it_and_never_loops() {
        val hub = FakeHub()
        val phone = Phone(words(3))
        phone.sync(hub, 10)
        var asked = 0
        val gone = object : WordsServer by hub {
            override fun pull(since: Long): WordsPage {
                asked++
                throw Refused(410)
            }
        }
        assertEquals("The server said 410", runCatching { phone.sync(gone, 20) }.exceptionOrNull()?.message)
        assertEquals(2, asked) // the round, then once as a first round
        assertEquals("synced", phone.sync(hub, 30))
    }

    // ---- the monthly fade isn't a deletion ------------------------------------------------------

    @Test fun words_the_fade_dropped_stay_on_the_hub_and_the_laptop_and_dont_count_as_deletions() {
        val hub = FakeHub(guard = true)
        val phone = Phone(words(100))
        val laptop = Device(emptyMap())
        phone.sync(hub, 10)
        laptop.sync(hub, 20)
        // The fade dropped 40 seldom-typed words (more than the guard lets go), and the owner deleted one.
        phone.held = words(59, from = 41)
        phone.fadedKeys = words(40).keys
        assertEquals("synced", phone.sync(hub, 30))
        laptop.sync(hub, 40)
        assertEquals(words(40) + words(59, from = 41), hub.live()) // only từ40, deleted by hand, went
        assertEquals(words(40) + words(59, from = 41), laptop.table)
        assertEquals(words(59, from = 41), phone.kept)
        assertEquals("synced", phone.sync(hub, 50)) // and nothing is owed next time
        assertEquals(words(40) + words(59, from = 41), hub.live())
    }
}
