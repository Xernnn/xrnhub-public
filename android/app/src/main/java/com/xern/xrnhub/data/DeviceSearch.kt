package com.xern.xrnhub.data

import android.content.Context
import android.net.Uri
import android.os.CancellationSignal
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withTimeoutOrNull

/**
 * This phone's own mail and notes, which the hub never has: asked of xrnmail and xrnnote themselves, through
 * the read-only provider each opens to this app's certificate only. An app that isn't here, is from before its
 * search, or doesn't let this one in has no group. What's typed goes as an argument, never in the address,
 * which Android can log; nothing here logs or keeps anything.
 */
class DeviceSearch(private val context: Context) {
    private class Source(val name: String, val app: String, val path: String) {
        val authority get() = "$app.search"
        val permission get() = "$app.permission.SEARCH"
    }

    suspend fun search(typed: String): List<SearchGroup> = coroutineScope {
        val now = LocalDateTime.now()
        SOURCES.map { s -> async { ask(s, typed)?.let { rows -> deviceGroup(s.name, rows, typed, now, ::clock) } } }.awaitAll().filterNotNull()
    }

    private fun clock(at: Long): LocalDateTime = LocalDateTime.ofInstant(Instant.ofEpochMilli(at), ZoneId.systemDefault())

    /** Waited for a little, and not at all once another search takes this one's place: the app may be slow to start, or stuck. */
    private suspend fun ask(source: Source, typed: String): List<DeviceRow>? {
        val stop = CancellationSignal()
        val asking = ASKING.async { query(source, typed, stop) }
        return try {
            withTimeoutOrNull(WAIT_MS) { asking.await() }
        } finally {
            stop.cancel()
        }
    }

    private fun query(source: Source, typed: String, stop: CancellationSignal): List<DeviceRow>? {
        // That it's the app itself, behind its own permission: what's typed isn't handed to one that took its address.
        val provider = context.packageManager.resolveContentProvider(source.authority, 0) ?: return null
        if (provider.packageName != source.app || provider.readPermission != source.permission) return null
        return try {
            context.contentResolver.query(Uri.parse("content://${source.authority}/${source.path}"), null, null, arrayOf(typed), null, stop)?.use { c ->
                val id = c.getColumnIndexOrThrow("id")
                val title = c.getColumnIndexOrThrow("title")
                val sub = c.getColumnIndexOrThrow("sub")
                val at = c.getColumnIndexOrThrow("at")
                val snippet = c.getColumnIndexOrThrow("snippet")
                val account = c.getColumnIndex("account")
                buildList {
                    while (size < GROUP_MOST && c.moveToNext()) {
                        add(DeviceRow(c.getString(id) ?: continue, c.getString(title).orEmpty(), c.getString(sub).orEmpty(), c.getLong(at), c.getString(snippet).orEmpty(), if (account < 0) "" else c.getString(account).orEmpty()))
                    }
                }
            }
        } catch (_: RuntimeException) {
            null // not let in (SecurityException), cancelled, or its process gone
        }
    }

    private companion object {
        const val WAIT_MS = 5_000L
        val SOURCES = listOf(Source("mail", "com.xern.xrnmail", "threads"), Source("notes", "com.xern.xrnnote", "notes"))

        /** Not the tab's own scope: a call to an app that's stuck can't be cut short, and nothing should wait for it. */
        val ASKING = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}
