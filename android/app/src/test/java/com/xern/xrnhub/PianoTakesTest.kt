package com.xern.xrnhub

import com.xern.xrnhub.data.PIANO
import com.xern.xrnhub.data.KeyboardRelease
import com.xern.xrnhub.data.PianoState
import com.xern.xrnhub.data.TakesMemory
import com.xern.xrnhub.data.TakesPhone
import com.xern.xrnhub.data.TakesRules
import com.xern.xrnhub.data.TakesServer
import com.xern.xrnhub.data.Unreachable
import com.xern.xrnhub.data.readyWords
import com.xern.xrnhub.data.syncTakes
import kotlin.random.Random
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The piano's recordings, between a phone and a hub made of maps. Every tune is made up. */
class PianoTakesTest {
    private class FakeHub : TakesServer {
        val held = mutableMapOf<String, String>()
        val deleted = mutableListOf<String>()
        var writes = 0
        var fails = false

        override fun list() = if (fails) throw Unreachable(java.io.IOException("off")) else held.mapValues { TakesRules.sha256(it.value.toByteArray()) }
        override fun read(take: String) = held.getValue(take).toByteArray()
        override fun write(take: String, packed: String) { writes++; held[take] = TakesRules.unpack(packed).decodeToString() }
        override fun gone(take: String) { deleted += take; held -= take }
    }

    private class Piano(var id: String = "store-1", vararg takes: Pair<String, String>) : TakesPhone, TakesMemory {
        val takes = mutableMapOf(*takes)
        override var store: String? = null
        override var held: Set<String> = emptySet()

        override fun state() = PianoState(id, takes.mapValues { TakesRules.sha256(it.value.toByteArray()) })
        override fun read(take: String) = takes[take]?.toByteArray()
        override fun put(take: String, text: ByteArray): Boolean { check(take !in takes); takes[take] = text.decodeToString(); return true }
        override fun keep(store: String, held: Set<String>) { this.store = store; this.held = held }
        fun sync(hub: TakesServer) = syncTakes(this, hub, this)
    }

    private val a = "001700000000000" to "xrnpi 2\nOne\nwith piano\n0 60 80\n"
    private val b = "001700000100000" to "xrnpi 2\nTwo\nwith harp\n0 64 80\n"

    @Test fun `new and changed recordings go up, and nothing else does`() {
        val hub = FakeHub()
        val piano = Piano("store-1", a, b)
        assertEquals("synced", piano.sync(hub))
        assertEquals(mapOf(a, b), hub.held)
        piano.sync(hub)
        assertEquals(2, hub.writes)
        piano.takes[a.first] = a.second.replace("One", "Renamed")
        piano.sync(hub)
        assertEquals(3, hub.writes)
        assertEquals(piano.takes, hub.held)
    }

    @Test fun `one deleted on the phone goes from the hub and doesn't come back`() {
        val hub = FakeHub()
        val piano = Piano("store-1", a, b)
        piano.sync(hub)
        piano.takes -= a.first
        repeat(2) { piano.sync(hub) }
        assertEquals(listOf(a.first), hub.deleted)
        assertEquals(mapOf(b), piano.takes)
    }

    @Test fun `a new phone gets them all back, and a cleared one deletes nothing`() {
        val hub = FakeHub()
        val piano = Piano("store-1", a, b)
        piano.sync(hub)
        val new = Piano("store-2")
        new.sync(hub)
        assertEquals(mapOf(a, b), new.takes)
        // The same phone, its piano's data cleared: this app still remembers the round before.
        piano.id = "store-3"
        piano.takes.clear()
        piano.sync(hub)
        assertEquals(mapOf(a, b), piano.takes)
        assertEquals(emptyList<String>(), hub.deleted)
    }

    @Test fun `a round that fails remembers nothing, and the next one catches up`() {
        val hub = FakeHub()
        val piano = Piano("store-1", a, b)
        piano.sync(hub)
        piano.takes -= a.first
        hub.fails = true
        assertTrue(runCatching { piano.sync(hub) }.isFailure)
        hub.fails = false
        piano.sync(hub)
        assertEquals(listOf(a.first), hub.deleted)
    }

    @Test fun `one too long for the hub stays on the phone, is said, and holds up no other`() {
        val hub = FakeHub()
        val noise = Random(3)
        val long = "xrnpi 2\nLong\nwith piano\n" + (0 until 200_000).joinToString("") { "${it * 7 + noise.nextInt(7)} ${noise.nextInt(20, 110)} ${noise.nextInt(1, 100)}\n" }
        assertNull(TakesRules.pack(long.toByteArray()))
        val piano = Piano("store-1", a.first to long, b)
        assertEquals("1 too long to keep", piano.sync(hub))
        assertEquals(mapOf(b), hub.held)
        assertEquals(long, piano.takes[a.first])
    }

    @Test fun `half an hour of playing fits`() {
        val noise = Random(4)
        val text = "xrnpi 2\nLong\nwith piano\n" + (0 until 30 * 60 * 16).joinToString("") { "${it * 62 + noise.nextInt(60)} ${noise.nextInt(30, 100)} ${noise.nextInt(30, 100)}\n" }
        assertTrue(TakesRules.pack(text.toByteArray()) != null)
        assertEquals(text, TakesRules.unpack(TakesRules.pack(text.toByteArray())!!).decodeToString())
    }

    @Test fun `the piano's update isn't called the keyboard's`() {
        assertEquals("Update ready · 0.4.1", readyWords(KeyboardRelease(7, "0.4.1", "xrnpi-7.apk", 9, "a".repeat(64)), PIANO))
    }
}
