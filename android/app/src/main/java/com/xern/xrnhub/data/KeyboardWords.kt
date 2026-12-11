package com.xern.xrnhub.data

import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import java.io.File
import java.io.FileNotFoundException
import java.math.BigDecimal
import java.math.MathContext
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * xrnkey's personal words, carried between the keyboard and the hub, which the laptop's keyboard
 * syncs with too. The keyboard has no network: it lets this app, and only this app, read its words
 * and patch them (its WordsProvider, behind a permission granted to this app's certificate), and only
 * while its Settings have "Learn words" and "Sync through xrnhub" on.
 *
 * A sync: read the keyboard's table; send the hub what changed since the last sync (the difference
 * from the table as it was then, kept here); read back what changed on the hub since then; hand the
 * keyboard the difference as a patch; keep the result as the next sync's starting point. The hub
 * merges (hublib/keyboard.py): a word removed on one device goes from all of them, and of two counts
 * changed at once the larger stays.
 *
 * The keyboard's table has an id, made with its files. A table with a new id is one that lost its
 * words (its data cleared, or installed afresh), not one whose words were all deleted: its first sync
 * sends `at` 0, which only adds, and nothing it lacks is deleted anywhere.
 *
 * A table that read as empty, or one missing more than [WordRules.MAX_GONE] words and a quarter of
 * them, is far likelier a file cut short (a power-off just after a save) than the owner deleting
 * them, so that round sends nothing and pauses. Only the owner lifts it: Clear all on the keyboard
 * since the last round, "Delete everywhere" here, or "Restore", which runs the round as a first one.
 */
data class WordChange(val key: String, val count: Double?, val at: Long)

object WordRules {
    const val MAX_CHANGES = 5000 // the hub's limit for one push
    const val MAX_PUSH_BYTES = 200 * 1024 // and well inside its body limit
    const val MAX_PART = 100_000 // characters in one part of a patch to the keyboard
    const val MAX_GONE = 20 // deletions a round may always send; above it, at most a quarter of the words

    /** A count as the keyboard keeps it (%.6g), so what's kept here is what it will read back. */
    fun kept(count: Double): Double = BigDecimal(count).round(MathContext(6)).toDouble()

    /** "key<TAB>count" lines, '#' lines ignored, as the keyboard writes its file. */
    fun parse(text: String): Map<String, Double> {
        val out = LinkedHashMap<String, Double>()
        text.lineSequence().forEach { raw ->
            val line = raw.removeSuffix("\r")
            if (line.isEmpty() || line.startsWith("#")) return@forEach
            val tab = line.lastIndexOf('\t')
            if (tab <= 0) return@forEach
            val count = line.substring(tab + 1).toDoubleOrNull() ?: return@forEach
            if (count > 0.0 && count <= 1e9) out[line.substring(0, tab)] = count
        }
        return out
    }

    /** A count as the keyboard prints one: 3, 2.7, 0.531441. */
    fun number(count: Double): String = BigDecimal(count).round(MathContext(6)).stripTrailingZeros().toPlainString()

    fun format(table: Map<String, Double>): String = table.entries.joinToString("") { (k, c) -> "$k\t${number(c)}\n" }

    /** What changed on the phone since [base]. A first sync sends `at` 0 and deletes nothing. */
    fun localChanges(base: Map<String, Double>, local: Map<String, Double>, first: Boolean, now: Long): List<WordChange> {
        val at = if (first) 0L else now
        val out = local.filter { (k, c) -> first || base[k] != c }.map { (k, c) -> WordChange(k, c, at) }.toMutableList()
        if (!first) base.keys.filter { it !in local }.forEach { out += WordChange(it, null, now) }
        return out
    }

    /** What the keyboard must change to match the hub: "key<TAB>count" sets, "key<TAB>-" deletes. */
    fun patch(local: Map<String, Double>, remote: Map<String, Double?>): String = buildString {
        for ((key, count) in remote) {
            if (count == null) {
                if (key in local) append(key).append("\t-\n")
            } else if (local[key] != kept(count)) {
                append(key).append('\t').append(number(count)).append('\n')
            }
        }
    }

    /** The table both sides hold after the sync: the phone's, with the hub's changes in. */
    fun nextBase(local: Map<String, Double>, remote: Map<String, Double?>): Map<String, Double> {
        val out = LinkedHashMap(local)
        for ((key, count) in remote) if (count == null) out.remove(key) else out[key] = kept(count)
        return out
    }

    /**
     * Whether going from [base] to [local] would delete too much for one round to be trusted: every
     * word, or more than max([MAX_GONE], 25 % of [base]) of them. The monthly fade drops a few at a
     * time, and the owner deletes words one by one; a file cut short loses them all at once.
     */
    fun tooManyGone(base: Map<String, Double>, local: Map<String, Double>): Boolean {
        if (base.isEmpty()) return false
        if (local.isEmpty()) return true
        val gone = base.keys.count { it !in local }
        return gone > MAX_GONE && gone * 4 > base.size
    }

    /** The changes in pushes the hub takes: at most [MAX_CHANGES], and [MAX_PUSH_BYTES] of JSON. */
    fun pushes(changes: List<WordChange>): List<List<WordChange>> {
        val out = mutableListOf<List<WordChange>>()
        var part = mutableListOf<WordChange>()
        var size = 0
        for (change in changes) {
            val n = json(change).toString().toByteArray().size + 1
            if (part.isNotEmpty() && (part.size >= MAX_CHANGES || size + n > MAX_PUSH_BYTES)) {
                out += part
                part = mutableListOf()
                size = 0
            }
            part += change
            size += n
        }
        if (part.isNotEmpty()) out += part
        return out
    }

    private fun json(c: WordChange) = buildJsonArray {
        add(JsonPrimitive(c.key))
        add(c.count?.let(::JsonPrimitive) ?: JsonNull)
        add(JsonPrimitive(c.at))
    }

    /** [clearAll]: the owner asked for these deletions, so the hub's own mass-deletion guard lets them by. */
    fun pushBody(base: Long, changes: List<WordChange>, clearAll: Boolean = false): String = buildJsonObject {
        put("base", base)
        put("changes", buildJsonArray { changes.forEach { add(json(it)) } })
        if (clearAll) put("clearAll", true)
    }.toString()

    /** A patch in parts the keyboard takes in one call each, split between lines. */
    fun parts(patch: String): List<String> {
        val out = mutableListOf<String>()
        var start = 0
        while (start < patch.length) {
            var end = minOf(patch.length, start + MAX_PART)
            if (end < patch.length) end = patch.lastIndexOf('\n', end - 1).takeIf { it >= start }?.plus(1) ?: end
            out += patch.substring(start, end)
            start = end
        }
        return out
    }
}

/** The hub's side of a sync (api/keyboard/words). */
interface WordsServer {
    fun push(base: Long, changes: List<WordChange>, clearAll: Boolean = false): WordsPushed
    fun pull(since: Long): WordsPage
}

/** What a sync round leaves: the patch for the keyboard, the next starting point, what went each way. */
data class Round(val patch: String, val base: Map<String, Double>, val cursor: Long, val sent: Int, val got: Int)

/**
 * One sync round against [server], from the keyboard's table [local] and the last round's [base]
 * and [cursor] ([first]: no last round for this table).
 */
fun syncRound(
    server: WordsServer, local: Map<String, Double>, base: Map<String, Double>, cursor: Long, first: Boolean, now: Long,
    clearAll: Boolean = false,
): Round {
    val changes = WordRules.localChanges(if (first) emptyMap() else base, local, first, now)
    val from = if (first) 0L else cursor
    var clean = true
    var reached = from
    for (part in WordRules.pushes(changes)) {
        val answer = server.push(from, part, clearAll)
        clean = clean && answer.from == reached // nobody else wrote in between
        reached = answer.seq
    }
    // Pushed with nobody writing in between: what the hub has since is only this.
    var since = if (changes.isNotEmpty() && clean) reached else from
    val remote = LinkedHashMap<String, Double?>()
    do {
        val page = server.pull(since)
        page.rows().forEach { (k, c) -> remote[k] = c }
        since = page.next
    } while (page.more)
    return Round(WordRules.patch(local, remote), WordRules.nextBase(local, remote), since, changes.size, remote.size)
}

/** The keyboard's words provider, as a sync reaches it. */
interface WordsKeyboard {
    /** Null when it won't answer. */
    fun state(): KeyboardState?

    /** Its words file as it reads now; null when it can't be opened. */
    fun words(): String?

    fun put(token: String, text: String)

    /** Applies the parts put under [token] at once; [lines] is how many lines they hold. */
    fun commit(token: String, lines: Int): Committed

    /** The keys its monthly fade dropped (not deleted by the owner); none from a keyboard too old to say. */
    fun faded(): Set<String> = emptySet()
}

/** [cleared]: when the owner last pressed Clear all on the keyboard, 0 for never or a keyboard that doesn't say. */
data class KeyboardState(val learn: Boolean, val sync: Boolean, val id: String?, val cleared: Long = 0)

/** What the keyboard says a commit did; [lines], from a keyboard that counts them, is every line it went through. */
data class Committed(val set: Int, val deleted: Int, val skipped: Int, val lines: Int? = null) {
    /**
     * Whether the keyboard went through all [sent] lines. An older keyboard that never got the
     * parts (restarted between put and commit) answers 0/0/0; then what it set, deleted and skipped
     * must add up, and a delete of a word it dropped meanwhile fails one round, which the next mends.
     */
    fun took(sent: Int): Boolean = if (lines != null) lines == sent else set + deleted + skipped == sent
}

/** What this app keeps of the last good round. */
interface WordsMemory {
    /** The table id the base is for; null before any round. */
    val table: String?
    val cursor: Long

    /** When the last round went through, by this phone's clock; 0 for never. */
    val syncedAt: Long

    fun base(): Map<String, Double>

    fun keep(table: String, base: Map<String, Double>, cursor: Long)
}

/** What the owner asked of a paused sync. */
enum class WordsLift { None, Restore, DeleteEverywhere }

/**
 * One sync between the keyboard and the hub; what to remember of it: "synced", "off", "no-access",
 * "paused", or a short reason it failed. Nothing is kept unless the whole round went through.
 */
fun syncWords(keyboard: WordsKeyboard, server: WordsServer, memory: WordsMemory, now: Long, lift: WordsLift = WordsLift.None): String {
    val state = keyboard.state() ?: return "no-access"
    val id = state.id
    if (!state.learn || !state.sync || id == null) return "off"
    val local = WordRules.parse(keyboard.words() ?: return "no-access")
    val first = memory.table != id || lift == WordsLift.Restore
    // A word the fade dropped here isn't one deleted: no tombstone, so the hub and the laptop keep it,
    // and it leaves this phone's base (xrnkey-words contract, section 5).
    val faded = if (first) emptySet() else keyboard.faded().filter { it !in local }.toSet()
    val base = if (first) emptyMap() else memory.base() - faded
    // The owner's own say: Clear all on the keyboard since the last round, or "Delete everywhere".
    val sayso = lift == WordsLift.DeleteEverywhere || (state.cleared > 0 && state.cleared > memory.syncedAt)
    if (!first && !sayso && WordRules.tooManyGone(base, local)) return "paused"
    val round = try {
        syncRound(server, local, base, memory.cursor, first, now, clearAll = sayso)
    } catch (e: Refused) {
        if (e.code == 409) return "paused" // the hub's own guard: too many deletions this hour
        // The hub purged deletions older than this round's cursor: start again from nothing, adding only.
        if (e.code == 410 && !first) return syncWords(keyboard, server, memory, now, WordsLift.Restore)
        throw e
    }
    if (round.patch.isNotEmpty()) {
        val token = UUID.randomUUID().toString()
        WordRules.parts(round.patch).forEach { keyboard.put(token, it) }
        val lines = round.patch.lineSequence().count { it.isNotEmpty() }
        // Not taken, the round isn't kept: the next one starts from the last that was.
        if (!keyboard.commit(token, lines).took(lines)) return "Sync failed"
    }
    memory.keep(id, round.base, round.cursor)
    return "synced"
}

@Serializable
data class WordsPage(val seq: Long = 0, val next: Long = 0, val more: Boolean = false, val words: List<JsonArray> = emptyList())

@Serializable
data class WordsPushed(val from: Long = -1, val seq: Long = 0)

/** A page's rows as key -> count, null for a deletion. */
fun WordsPage.rows(): List<Pair<String, Double?>> = words.mapNotNull { row ->
    val key = (row.getOrNull(0) as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return@mapNotNull null
    val count = row.getOrNull(1)?.let { if (it is JsonNull) null else it.jsonPrimitive.double }
    key to count
}

/** How the last sync went, for the Apps page. */
sealed class WordsSync(val words: String) {
    data object Never : WordsSync("Not synced")
    data object NoKeyboard : WordsSync("Not installed")
    data object NoAccess : WordsSync("Update the keyboard")
    data object Off : WordsSync("Off in the keyboard")
    data object Paused : WordsSync("Sync paused")
    class Synced(at: Long, now: Long) : WordsSync("Synced · ${sinceNow(at / 1000.0, now / 1000.0)} ago")
    class Failed(why: String) : WordsSync(why)
}

class KeyboardWords(context: Context) {
    private val app = context.applicationContext
    private val dir = File(app.filesDir, "keyboard-words")
    private val prefs = app.getSharedPreferences("keyboard-words", Context.MODE_PRIVATE)

    /** The last sync as the page says it. */
    fun status(now: Long = System.currentTimeMillis()): WordsSync = when (prefs.getString(LAST, null)) {
        null -> WordsSync.Never
        "synced" -> WordsSync.Synced(prefs.getLong(LAST_AT, 0), now)
        "off" -> WordsSync.Off
        "paused" -> WordsSync.Paused
        "no-access" -> WordsSync.NoAccess
        "no-keyboard" -> WordsSync.NoKeyboard
        else -> WordsSync.Failed(prefs.getString(LAST, null).orEmpty())
    }

    /** Syncs unless one went through less than [everyMs] ago. */
    suspend fun syncIfDue(hub: Hub, everyMs: Long, now: Long = System.currentTimeMillis()): WordsSync {
        if (prefs.getString(LAST, null) == "synced" && now - prefs.getLong(LAST_AT, 0) < everyMs) return status(now)
        return sync(hub, now)
    }

    suspend fun sync(hub: Hub, now: Long = System.currentTimeMillis(), lift: WordsLift = WordsLift.None): WordsSync = LOCK.withLock {
        withContext(Dispatchers.IO) {
            val said = try {
                run(hub, now, lift)
            } catch (e: HubProblem) {
                e.message.orEmpty()
            } catch (e: SecurityException) {
                "no-access"
            } catch (e: Exception) {
                "Sync failed"
            }
            prefs.edit().putString(LAST, said).apply { if (said == "synced") putLong(LAST_AT, now) }.apply()
            status(now)
        }
    }

    /** One sync; what to remember of it ("synced", "off", ...). */
    private fun run(hub: Hub, now: Long, lift: WordsLift): String {
        if (KeyboardUpdater.installedCode(app) == null) return "no-keyboard"
        if (app.checkSelfPermission(PERMISSION) != PackageManager.PERMISSION_GRANTED) return "no-access"
        // The words go only to the keyboard itself, never to another app answering to its name.
        @Suppress("DEPRECATION") // the flags overload is Android 13+
        if (app.packageManager.resolveContentProvider(AUTHORITY, 0)?.packageName != KEYBOARD) return "no-access"
        val server = object : WordsServer {
            override fun push(base: Long, changes: List<WordChange>, clearAll: Boolean) =
                docJson.decodeFromString(WordsPushed.serializer(), hub.post(WORDS, WordRules.pushBody(base, changes, clearAll)))

            override fun pull(since: Long) = docJson.decodeFromString(WordsPage.serializer(), hub.get("$WORDS?since=$since"))
        }
        return syncWords(Provider(), server, Memory(), now, lift)
    }

    /** The keyboard's WordsProvider. */
    private inner class Provider : WordsKeyboard {
        private val uri = Uri.parse("content://$AUTHORITY")

        override fun state(): KeyboardState? = app.contentResolver.call(uri, "state", null, null)?.let {
            KeyboardState(it.getBoolean("learn"), it.getBoolean("sync"), it.getString("id"), it.getLong("cleared", 0L))
        }

        override fun words(): String? = app.contentResolver.openInputStream(Uri.parse("content://$AUTHORITY/words"))
            ?.use { it.readBytes().toString(Charsets.UTF_8) }

        override fun put(token: String, text: String) {
            app.contentResolver.call(uri, "put", token, Bundle().apply { putString("text", text) })
        }

        override fun faded(): Set<String> = try {
            app.contentResolver.openInputStream(Uri.parse("content://$AUTHORITY/faded"))?.use { input ->
                input.readBytes().toString(Charsets.UTF_8).lineSequence().map { it.removeSuffix("\r") }.filter { it.isNotEmpty() }.toSet()
            }.orEmpty()
        } catch (_: FileNotFoundException) {
            emptySet() // a keyboard from before it kept the list
        }

        override fun commit(token: String, lines: Int): Committed {
            val said = app.contentResolver.call(uri, "commit", token, Bundle().apply { putInt("lines", lines) })
                ?: throw IllegalStateException("no answer")
            return Committed(
                said.getInt("set"), said.getInt("deleted"), said.getInt("skipped"),
                if (said.containsKey("lines")) said.getInt("lines") else null,
            )
        }
    }

    /** The last good round: the base in a file, the rest in prefs. */
    private inner class Memory : WordsMemory {
        override val table: String? get() = prefs.getString(TABLE, null)
        override val cursor: Long get() = prefs.getLong(CURSOR, 0)
        override val syncedAt: Long get() = prefs.getLong(LAST_AT, 0)

        override fun base(): Map<String, Double> = baseFile().takeIf { it.isFile }?.let { WordRules.parse(it.readText()) }.orEmpty()

        override fun keep(table: String, base: Map<String, Double>, cursor: Long) {
            dir.mkdirs()
            val tmp = File(dir, "base.tsv.part")
            tmp.writeText(WordRules.format(base))
            if (!tmp.renameTo(baseFile())) throw IllegalStateException("couldn't keep the words")
            prefs.edit().putString(TABLE, table).putLong(CURSOR, cursor).commit()
        }
    }

    private fun baseFile() = File(dir, "base.tsv")

    companion object {
        const val AUTHORITY = "com.xern.xrnkey.words"
        const val PERMISSION = "com.xern.xrnkey.permission.SYNC_WORDS"
        const val WORDS = "api/keyboard/words"
        private const val TABLE = "table"
        private const val CURSOR = "cursor"
        private const val LAST = "last"
        private const val LAST_AT = "lastAt"
        private val LOCK = Mutex() // the app and the background check each may start one
    }
}
