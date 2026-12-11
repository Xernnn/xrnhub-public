package com.xern.xrnhub

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import com.xern.xrnhub.data.DownloadBroke
import com.xern.xrnhub.data.DownloadStalled
import com.xern.xrnhub.data.Hub
import com.xern.xrnhub.data.KeyboardRelease
import com.xern.xrnhub.data.NoSpace
import com.xern.xrnhub.data.NotOwner
import com.xern.xrnhub.data.Refused
import com.xern.xrnhub.data.SignedOut
import com.xern.xrnhub.data.Unreachable
import com.xern.xrnhub.data.failedWords
import com.xern.xrnhub.data.fetchRelease
import java.io.File
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.util.Collections
import java.util.concurrent.Executors
import kotlin.random.Random
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/**
 * The keyboard's APK through the hub, against a stand-in that answers as the hub's send_file does
 * (Range, If-Range, 206, 416, ETag) and can cut the connection or stop mid-way. Made-up bytes only.
 */
class DownloadTest {
    @get:Rule val tmp = TemporaryFolder()

    private lateinit var server: HttpServer
    private lateinit var hub: Hub
    private val apk = Random(7).nextBytes(300 * 1024)
    private var etag = "\"build-1\""
    private val ranges = Collections.synchronizedList(mutableListOf<String?>())

    /** What the next answers do: cut after so many bytes, or stop for so long, once each. */
    private val cuts = Collections.synchronizedList(mutableListOf<Int>())
    private val stalls = Collections.synchronizedList(mutableListOf<Int>())
    private var refuse: Int? = null

    @Before fun start() {
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.executor = Executors.newCachedThreadPool()
        server.createContext("/") { answer(it) }
        server.start()
        hub = Hub("http://127.0.0.1:${server.address.port}/xrnhub", "cookie")
    }

    @After fun stop() = server.stop(0)

    private fun answer(x: HttpExchange) {
        val range = x.requestHeaders.getFirst("Range")
        ranges += range
        refuse?.let {
            x.sendResponseHeaders(it, -1)
            x.close()
            return
        }
        x.responseHeaders.add("ETag", etag)
        x.responseHeaders.add("Accept-Ranges", "bytes")
        val ifRange = x.requestHeaders.getFirst("If-Range")
        var first = 0
        val ask = range?.removePrefix("bytes=")?.removeSuffix("-")?.toIntOrNull()
        if (ask != null && (ifRange == null || ifRange == etag)) {
            if (ask >= apk.size) {
                x.responseHeaders.add("Content-Range", "bytes */${apk.size}")
                x.sendResponseHeaders(416, -1)
                x.close()
                return
            }
            first = ask
            x.responseHeaders.add("Content-Range", "bytes $first-${apk.size - 1}/${apk.size}")
        }
        x.sendResponseHeaders(if (first > 0) 206 else 200, (apk.size - first).toLong())
        val out = x.responseBody
        val cut = synchronized(cuts) { cuts.removeFirstOrNull() }
        val stall = synchronized(stalls) { stalls.removeFirstOrNull() }
        try {
            if (cut != null) {
                out.write(apk, first, cut)
                out.flush()
                throw Cut() // the server drops the connection with the body unfinished
            }
            if (stall != null) {
                out.write(apk, first, stall)
                out.flush()
                Thread.sleep(1_500) // longer than the phone waits between two reads
                first += stall
            }
            out.write(apk, first, apk.size - first)
            out.close()
        } catch (e: Cut) {
            throw e
        } catch (_: Exception) {
            // The phone hung up.
        }
    }

    private class Cut : RuntimeException("cut")

    private val release get() = KeyboardRelease(26, "0.11.4", "xrnkey-26.apk", apk.size.toLong(), sha256(apk))

    private fun sha256(bytes: ByteArray) =
        java.security.MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    private fun fetch(dir: File = tmp.root, waits: List<Long> = listOf(0, 0, 0), room: () -> Long = { Long.MAX_VALUE }) =
        runBlocking { fetchRelease(hub, dir, release, waits, readTimeoutMs = 400, room = room) }

    @Test fun a_whole_download_is_checked_and_kept() {
        val file = fetch()
        assertArrayEquals(apk, file.readBytes())
        assertEquals(listOf<String?>(null), ranges.toList())
        assertEquals(file, fetch()) // already here: nothing asked
        assertEquals(1, ranges.size)
    }

    @Test fun a_cut_download_resumes_where_it_stopped_instead_of_from_zero() {
        cuts += 100 * 1024
        val file = fetch()
        assertArrayEquals(apk, file.readBytes())
        assertEquals(2, ranges.size)
        assertEquals("bytes=${100 * 1024}-", ranges[1])
    }

    @Test fun a_stall_longer_than_the_phone_waits_is_resumed_too() {
        stalls += 50 * 1024
        val file = fetch()
        assertArrayEquals(apk, file.readBytes())
        assertTrue(ranges[1]!!.startsWith("bytes="))
        assertFalse(ranges[1] == "bytes=0-")
    }

    @Test fun out_of_tries_it_says_what_happened_and_keeps_the_part() {
        repeat(3) { stalls += 10 * 1024 }
        val stalled = assertThrows(DownloadStalled::class.java) { fetch(waits = listOf(0, 0)) }
        assertEquals("Download stalled", failedWords(stalled))
        assertTrue(File(tmp.root, "xrnkey-26.apk.part").length() >= 10 * 1024)
        repeat(4) { cuts += 1024 }
        val broke = assertThrows(DownloadBroke::class.java) { fetch(waits = listOf(0, 0, 0)) }
        assertEquals("Download broke off", failedWords(broke))
        // And the next tap carries on from all of that.
        val file = fetch()
        assertArrayEquals(apk, file.readBytes())
    }

    @Test fun a_part_of_another_build_under_the_same_name_starts_again() {
        cuts += 100 * 1024
        assertThrows(DownloadBroke::class.java) { fetch(waits = emptyList()) }
        etag = "\"build-2\"" // the release script swapped the file in meanwhile; If-Range no longer matches
        val file = fetch()
        assertArrayEquals(apk, file.readBytes())
        assertEquals("bytes=${100 * 1024}-", ranges.last()) // asked to resume, given it whole (200)
    }

    @Test fun a_part_that_is_already_whole_is_finished_without_a_body() {
        File(tmp.root, "xrnkey-26.apk.part").writeBytes(apk)
        File(tmp.root, "xrnkey-26.apk.etag").writeText(etag)
        val file = fetch()
        assertArrayEquals(apk, file.readBytes())
        assertEquals("bytes=${apk.size}-", ranges.single()) // 416, and the part checks out
    }

    @Test fun a_damaged_part_is_fetched_once_more_from_the_start() {
        File(tmp.root, "xrnkey-26.apk.part").writeBytes(ByteArray(apk.size)) // whole length, wrong bytes
        File(tmp.root, "xrnkey-26.apk.etag").writeText(etag)
        val file = fetch()
        assertArrayEquals(apk, file.readBytes())
        assertEquals(listOf("bytes=${apk.size}-", null), ranges.toList())
    }

    @Test fun refusals_and_a_full_disk_say_so_without_trying_again() {
        refuse = 401
        assertEquals("Sign in again", failedWords(assertThrows(SignedOut::class.java) { fetch() }))
        refuse = 403
        assertEquals("Not allowed for this device", failedWords(assertThrows(NotOwner::class.java) { fetch() }))
        refuse = 404
        assertEquals("Server refused", failedWords(assertThrows(Refused::class.java) { fetch() }))
        assertEquals(3, ranges.size) // one ask each
        refuse = null
        assertEquals("No space", failedWords(assertThrows(NoSpace::class.java) { fetch(room = { 1024 }) }))
        assertEquals(3, ranges.size)
    }

    @Test fun a_server_that_is_off_is_unreachable_not_a_broken_download() {
        val port = ServerSocket(0).use { it.localPort }
        val off = Hub("http://127.0.0.1:$port/xrnhub", "cookie")
        val e = assertThrows(Unreachable::class.java) {
            runBlocking { fetchRelease(off, tmp.root, release, waits = emptyList()) }
        }
        assertEquals("Can't reach the server", failedWords(e))
    }
}
