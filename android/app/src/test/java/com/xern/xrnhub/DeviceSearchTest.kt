package com.xern.xrnhub

import android.content.ContentProvider
import android.content.ContentValues
import android.content.pm.ProviderInfo
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import com.xern.xrnhub.data.DeviceSearch
import com.xern.xrnhub.data.SearchGroup
import java.io.File
import java.util.Collections
import javax.xml.parsers.DocumentBuilderFactory
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLog

/** This phone's own mail and notes, asked of their apps: stand-ins here, with made-up rows. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class DeviceSearchTest {
    /** An app's search provider. Robolectric makes it by its class, so what it answers is kept outside. */
    open class Stand(private val answer: (List<String>) -> Cursor?) : ContentProvider() {
        override fun onCreate() = true
        override fun query(uri: Uri, projection: Array<out String>?, selection: String?, args: Array<out String>?, sort: String?): Cursor? {
            asked += "$uri ${args?.toList()} $selection"
            return answer(args.orEmpty().toList())
        }
        override fun getType(uri: Uri): String? = null
        override fun insert(uri: Uri, values: ContentValues?): Uri? = null
        override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = 0
        override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = 0
    }

    class Mail : Stand({ mail() })
    class Notes : Stand({ notes() })

    companion object {
        /** Both apps are asked at once, each on a thread of its own. */
        val asked: MutableList<String> = Collections.synchronizedList(mutableListOf())
        var mail: () -> Cursor? = { null }
        var notes: () -> Cursor? = { null }

        private val AT = java.time.LocalDateTime.now().minusDays(1).atZone(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli()
        fun oneMail(): Cursor = MatrixCursor(arrayOf("account", "id", "title", "sub", "at", "snippet")).apply { addRow(arrayOf<Any>("alex@example.org", "t1", "Dentist", "Sam Lee", AT, "")) }
        fun oneNote(): Cursor = MatrixCursor(arrayOf("id", "title", "sub", "at", "snippet")).apply { addRow(arrayOf<Any>("n1", "Dentist", "Health", AT, "")) }
    }

    private val app get() = RuntimeEnvironment.getApplication()

    @Before fun start() {
        asked.clear()
        mail = ::oneMail
        notes = ::oneNote
    }

    private fun install(kind: Class<out Stand>, name: String, owner: String = name, permission: String? = "$name.permission.SEARCH") {
        val info = ProviderInfo().apply {
            authority = "$name.search"
            packageName = owner
            this.name = kind.name
            readPermission = permission
            exported = true
        }
        Robolectric.buildContentProvider(kind).create(info)
        shadowOf(app.packageManager).addOrUpdateProvider(info)
    }

    private fun search(typed: String): List<SearchGroup> = runBlocking { DeviceSearch(app).search(typed) }

    @Test fun mail_and_notes_are_asked_with_the_words_as_an_argument() {
        install(Mail::class.java, "com.xern.xrnmail")
        install(Notes::class.java, "com.xern.xrnnote")
        val groups = search("dent%ist")
        assertEquals(listOf("content://com.xern.xrnmail.search/threads [dent%ist] null", "content://com.xern.xrnnote.search/notes [dent%ist] null"), asked.sorted())
        // The app said its row has both words, "dent" and "ist", so it stays, though its title has only one.
        assertEquals(listOf("mail", "notes"), groups.map { it.source })
        assertEquals("t1", groups[0].results.single().open?.thread)
        assertEquals("n1", groups[1].results.single().open?.id)
    }

    @Test fun an_app_that_isnt_here_or_refuses_leaves_its_group_out() {
        assertEquals(emptyList<SearchGroup>(), search("dentist"))
        install(Notes::class.java, "com.xern.xrnnote")
        assertEquals(listOf("notes"), search("dentist").map { it.source })
        // Mail is here, and doesn't let this app in; or has nothing to say; or answers in another shape.
        install(Mail::class.java, "com.xern.xrnmail")
        for (answer in listOf<() -> Cursor?>({ throw SecurityException("not you") }, { null }, { MatrixCursor(arrayOf("x")).apply { addRow(arrayOf(1)) } }, { throw IllegalStateException("gone") })) {
            mail = answer
            assertEquals(listOf("notes"), search("dentist").map { it.source })
        }
        mail = ::oneMail
        assertEquals(listOf("mail", "notes"), search("dentist").map { it.source })
    }

    @Test fun another_app_by_the_same_address_is_not_told_what_was_typed() {
        install(Mail::class.java, "com.xern.xrnmail", owner = "com.example.other")
        install(Notes::class.java, "com.xern.xrnnote", permission = null)
        assertEquals(emptyList<SearchGroup>(), search("dentist"))
        assertEquals(emptyList<String>(), asked)
    }

    @Test fun nothing_typed_or_found_is_logged() {
        install(Mail::class.java, "com.xern.xrnmail")
        mail = { throw IllegalStateException("dentist") }
        ShadowLog.clear()
        search("dentist")
        assertTrue(ShadowLog.getLogs().none { "dentist" in "${it.msg} ${it.throwable}".lowercase() })
    }

    @Test fun the_manifest_sees_both_providers_and_asks_for_their_permissions() {
        val manifest = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(File("src/main/AndroidManifest.xml"))
        fun all(tag: String, attribute: String) = manifest.getElementsByTagName(tag).let { n -> (0 until n.length).map { n.item(it).attributes.getNamedItem(attribute)?.nodeValue } }
        for (app in listOf("com.xern.xrnmail", "com.xern.xrnnote")) {
            assertTrue(app, "$app.permission.SEARCH" in all("uses-permission", "android:name"))
            assertTrue(app, "$app.search" in all("provider", "android:authorities"))
        }
    }
}
