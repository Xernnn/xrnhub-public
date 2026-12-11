package com.xern.xrnhub.data

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.SocketTimeoutException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.util.Base64

/** What can go wrong asking the hub, each with what the page does about it. */
sealed class HubProblem(message: String) : IOException(message)
class SignedOut : HubProblem("Sign in again")
open class NotOwner(message: String = "Owner only") : HubProblem(message)

/** A 403 to a device login: a right token that doesn't name this service, so not a wrong password. */
class NotForDevice : NotOwner("Not allowed for this device")
class WrongDeviceLogin : HubProblem("Wrong device login")
class TooSoon : HubProblem("Too many tries")
class WrongLogin : HubProblem("Wrong username or password")
class Unreachable(cause: IOException? = null) : HubProblem("Can't reach the server") {
    init {
        if (cause != null) initCause(cause)
    }
}
class Refused(val code: Int) : HubProblem("The server said $code")

/** A download that broke off part way, kept to resume: how it broke, as the Apps page says it. */
class DownloadStalled : HubProblem("Download stalled")
class DownloadBroke : HubProblem("Download broke off")
class NoSpace : HubProblem("No space")

private const val SESSION_COOKIE = "xrn_session"
private const val CLIENT_HEADER = "X-Xrn-Client"
private const val CLIENT = "xrnhub-android"
private const val CONNECT_TIMEOUT = 10_000
private const val READ_TIMEOUT = 20_000
private const val END_TIMEOUT = 5_000 // signing out goes on without the server
const val DOWNLOAD_READ_TIMEOUT = 60_000 // between two reads of a download, not for the whole of it
private const val DEFAULT_PATH = "/xrnhub"
private val LOOPBACK = setOf("127.0.0.1", "localhost")

/**
 * The hub's address from whatever was pasted: a bare host, a page's URL with a #fragment, or the
 * full thing. Anything that isn't https is refused, since a password and a session go over it. A
 * debug build may also use this device's own loopback, for a test server over adb reverse.
 */
fun normalAddress(text: String, allowLoopback: Boolean = false): String? {
    val raw = text.trim().trimEnd('/')
    if (raw.isEmpty()) return null
    val uri = runCatching { URI(if ("://" in raw) raw else "https://$raw") }.getOrNull() ?: return null
    val host = uri.host ?: return null
    val secure = uri.scheme == "https" || (uri.scheme == "http" && allowLoopback && host in LOOPBACK)
    if (!secure) return null
    val port = if (uri.port > 0) ":${uri.port}" else ""
    val path = uri.path.orEmpty().trimEnd('/').ifEmpty { DEFAULT_PATH }
    return "${uri.scheme}://$host$port$path"
}

private fun open(url: String, method: String): HttpURLConnection {
    val connection = URL(url).openConnection() as HttpURLConnection
    connection.requestMethod = method
    connection.instanceFollowRedirects = false // a session isn't for wherever a redirect points
    connection.useCaches = false
    connection.connectTimeout = CONNECT_TIMEOUT
    connection.readTimeout = READ_TIMEOUT
    connection.setRequestProperty(CLIENT_HEADER, CLIENT)
    return connection
}

private fun HttpURLConnection.send(body: ByteArray) {
    doOutput = true
    setFixedLengthStreamingMode(body.size)
    outputStream.use { it.write(body) }
}

/** Every call waits on the network, so run them off the main thread. */
private fun <T> reaching(call: () -> T): T = try {
    call()
} catch (e: HubProblem) {
    throw e
} catch (e: IOException) {
    throw Unreachable(e)
}

private fun HttpURLConnection.answer(device: Boolean = false): String {
    // Reading to the end, and never disconnecting, leaves the connection open for the next poll,
    // which saves a TLS handshake every three seconds.
    refuseUnlessOk(device)
    return inputStream.bufferedReader().use { it.readText() }
}

/** [device]: the request went with a device login, whose 403 means it doesn't reach this service. */
private fun HttpURLConnection.refuseUnlessOk(device: Boolean = false) {
    val code = responseCode
    if (code in 200..299) return
    val _ = errorStream?.use { it.readBytes() }
    throw when (code) {
        401 -> SignedOut()
        403 -> if (device) NotForDevice() else NotOwner()
        429 -> TooSoon()
        else -> Refused(code)
    }
}

private fun errorStream(connection: HttpURLConnection) {
    val _ = runCatching { connection.errorStream?.use { it.readBytes() } }
}

private val CONTENT_RANGE = Regex("bytes (\\d+)-\\d+/\\d+")

/** Where a 206's part starts, from "bytes 100-199/200"; -1 when it doesn't say. */
private fun startOf(range: String?): Long = range?.let { CONTENT_RANGE.matchEntire(it.trim()) }?.groupValues?.get(1)?.toLongOrNull() ?: -1L

private val COOKIE_VALUE = Regex("(?:^|[;,\\s])$SESSION_COOKIE=([^;\\s]+)")

private fun HttpURLConnection.sessionCookie(): String =
    headerFields.filterKeys { it.equals("Set-Cookie", ignoreCase = true) }.values.flatten()
        .firstNotNullOfOrNull { COOKIE_VALUE.find(it)?.groupValues?.get(1) }
        ?.takeIf { it.isNotEmpty() } ?: throw Refused(responseCode)

private val DEVICE_LOGIN = Regex("xrndev_[A-Za-z0-9]+_[A-Za-z0-9_-]+")

/** A device login as pasted (`xrndev_<id>_<secret>`, made on the server with xrn-device), or null. */
fun deviceLogin(text: String): String? = text.trim().takeIf { DEVICE_LOGIN.matches(it) }

/** Whether the hub takes [token]: it reads the Apps page with it, as any signed-in device may. */
fun checkDeviceLogin(address: String, token: String) {
    try {
        Hub(address, "", token).get("api/apps")
    } catch (_: SignedOut) {
        throw WrongDeviceLogin()
    }
}

/** Trades a password for a session; only the session is kept. */
fun askForSession(address: String, user: String, password: String): String = reaching {
    val connection = open("$address/api/session", "POST")
    val pair = Base64.getEncoder().encodeToString("$user:$password".toByteArray())
    connection.setRequestProperty("Authorization", "Basic $pair")
    connection.send(ByteArray(0))
    try {
        connection.answer()
    } catch (_: SignedOut) {
        throw WrongLogin()
    }
    connection.sessionCookie()
}

/**
 * The hub, asked with a session cookie, or with a device login ([token]) when there is one: then every
 * request carries `Authorization: Bearer` instead, and nothing is renewed (the hub's /api/session
 * takes no token).
 */
class Hub(private val address: String, private val cookie: String, private val token: String? = null) {
    private val device = token != null

    /**
     * The server's clock minus this phone's, from the Date header of the last answer, or null before
     * one. The monitor's times are the server's, so they're compared with its clock, not the phone's.
     */
    @Volatile var clockGapMs: Long? = null
        private set

    private fun request(path: String, method: String): HttpURLConnection = open("$address/$path", method).apply {
        if (token != null) setRequestProperty("Authorization", "Bearer $token") else setRequestProperty("Cookie", "$SESSION_COOKIE=$cookie")
    }

    fun get(path: String): String = reaching {
        val connection = request(path, "GET")
        val body = connection.answer(device)
        connection.date.takeIf { it > 0 }?.let { clockGapMs = it - System.currentTimeMillis() }
        body
    }

    fun post(path: String, body: String): String = reaching {
        val connection = request(path, "POST")
        connection.setRequestProperty("Content-Type", "application/json")
        connection.send(body.toByteArray())
        connection.answer(device)
    }

    /**
     * A file the hub serves, into [to], picking up after what [to] already holds when [tag] (the
     * ETag the server gave for it) is known: `Range` with `If-Range`, so a part of another build is
     * never finished with this one. [onStart] gets the answer's ETag before the body, so a download
     * that breaks off can resume. More than [maxBytes] in all stops it. A failure before the server
     * answers is [Unreachable]; once the body has started, a stall is [DownloadStalled], a cut
     * connection [DownloadBroke], a full disk [NoSpace], and what came stays in [to].
     */
    fun download(
        path: String, to: File, maxBytes: Long, tag: String? = null, readTimeoutMs: Int = DOWNLOAD_READ_TIMEOUT,
        onStart: (String?) -> Unit = {}, onBytes: (Long) -> Unit = {},
    ) {
        val have = if (to.isFile) to.length() else 0L
        val connection = request(path, "GET").apply {
            readTimeout = readTimeoutMs
            if (have > 0 && tag != null) {
                setRequestProperty("Range", "bytes=$have-")
                setRequestProperty("If-Range", tag)
            }
        }
        val code = reaching { connection.responseCode }
        val etag = connection.getHeaderField("ETag")
        if (code == 416) { // what's here is already all of it, or of another file: the caller checks
            errorStream(connection)
            onStart(etag)
            return
        }
        if (code != 206) reaching { connection.refuseUnlessOk(device) }
        val from = if (code == 206) startOf(connection.getHeaderField("Content-Range")) else 0L
        if (code == 206 && from != have) { // not where this part stops: start again
            connection.disconnect()
            to.delete()
            return download(path, to, maxBytes, null, readTimeoutMs, onStart, onBytes)
        }
        onStart(etag)
        val expected = connection.getHeaderFieldLong("Content-Length", -1L).takeIf { it >= 0 }?.let { from + it }
        var total = from
        try {
            connection.inputStream.use { input ->
                FileOutputStream(to, code == 206).use { output ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        val n = try {
                            input.read(buffer)
                        } catch (_: SocketTimeoutException) {
                            throw DownloadStalled()
                        } catch (e: IOException) {
                            throw DownloadBroke().apply { initCause(e) }
                        }
                        if (n < 0) break
                        total += n
                        if (total > maxBytes) throw IOException("bigger than the server said")
                        try {
                            output.write(buffer, 0, n)
                        } catch (e: IOException) {
                            throw if ("ENOSPC" in e.message.orEmpty() || "No space" in e.message.orEmpty()) NoSpace() else e
                        }
                        onBytes(total)
                    }
                }
            }
        } catch (e: IOException) {
            connection.disconnect() // a connection cut mid-body isn't one to ask on again
            throw e
        }
        if (expected != null && total < expected) {
            connection.disconnect()
            throw DownloadBroke()
        }
    }

    /** A new session for a live one, so an app in regular use is never signed out. */
    fun renew(): String = reaching {
        val connection = request("api/session", "POST")
        connection.send(ByteArray(0))
        connection.answer()
        connection.sessionCookie()
    }

    /** Ends this session on the server, so a copy of its cookie stops working too. */
    fun endSession() {
        reaching {
            val connection = request("api/session", "DELETE")
            connection.connectTimeout = END_TIMEOUT
            connection.readTimeout = END_TIMEOUT
            connection.answer()
        }
    }
}
