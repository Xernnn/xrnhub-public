package com.xern.xrnhub

import android.content.ComponentName
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInfo
import com.xern.xrnhub.data.Opener
import com.xern.xrnhub.data.Opens
import com.xern.xrnhub.data.Target
import com.xern.xrnhub.data.intentOf
import com.xern.xrnhub.data.targetOf
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

private const val HUB = "https://home.example.ts.net/xrnhub"
private const val ALBUM = "0123456789abcdef0123456789abcdef"
private const val HABIT = "6f1d0c9a5b7e4c3d8a2f1e0b9c8d7a6f"

/** Where each kind of result opens, and what can't be opened. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class SearchLinksTest {
    private val sydney = ZoneId.of("Australia/Sydney")
    private fun target(open: Opens?) = targetOf(open, HUB, sydney)

    // ---- the table, one case a verb -----------------------------------------------------------------

    @Test fun each_kind_of_result_opens_at_one_address() {
        val table = mapOf(
            Opens("xrncal", "event", uid = "dentist@made.up", at = "2026-12-16T09:00:00+11:00") to
                Target("com.xern.xrncal", "content://com.android.calendar/time/1797372000000", extras = mapOf("uid" to "dentist@made.up")),
            Opens("xrncal", "day", at = "2026-12-16T09:00:00+11:00") to Target("com.xern.xrncal", "content://com.android.calendar/time/1797372000000"),
            Opens("xrnimg", "album", id = ALBUM) to Target("com.xern.xrnimg", "xrnimg://album/$ALBUM"),
            Opens("xrnimg", "place", id = "12", name = "Đà Lạt") to Target("com.xern.xrnimg", "xrnimg://place/12"),
            Opens("xrnimg", "day", day = "2025-06-13") to Target("com.xern.xrnimg", "xrnimg://day/2025-06-13"),
            Opens("xrnimg", "search", q = "Đà Lạt & a+b") to Target("com.xern.xrnimg", "xrnimg://search?q=%C4%90%C3%A0%20L%E1%BA%A1t%20%26%20a%2Bb"),
            Opens("xrnwal", "bill", id = "41") to Target("com.xern.xrnwal", "xrnwal://bill/41"),
            Opens("xrnwal", "account", id = "2") to Target("com.xern.xrnwal", "xrnwal://account/2"),
            Opens("xrnwal", "plan", id = "3") to Target("com.xern.xrnwal", "xrnwal://plan/3"),
            Opens("xrnhome", "item", id = "lz4k-1a.b_2") to Target("com.xern.xrnhome", "xrnhome://item/lz4k-1a.b_2"),
            Opens("xrnloop", "habit", id = HABIT) to Target("com.xern.xrnloop", "xrnloop://habit/$HABIT"),
            Opens("xrnins", "song", id = "7") to Target(null, "https://home.example.ts.net/xrnins/#song/7"),
            Opens("xrnins", "page") to Target(null, "https://home.example.ts.net/xrnins/"),
            Opens("xrnmail", "thread", account = "alex@example.org", thread = "<a@x>") to
                Target("com.xern.xrnmail", activity = "com.xern.xrnmail.OpenThread", extras = mapOf("account" to "alex@example.org", "thread" to "<a@x>")),
            Opens("xrnnote", "note", id = "made-up-note-0001") to Target("com.xern.xrnnote", activity = "com.xern.xrnnote.OpenNote", extras = mapOf("id" to "made-up-note-0001")),
            Opens("web", "open", url = "HTTPS://example.org/a?b=c d#e".replace(" ", "%20")) to Target(null, "https://example.org/a?b=c%20d#e"),
        )
        for ((open, wanted) in table) assertEquals("${open.app} ${open.verb}", wanted, target(open))
    }

    @Test fun an_all_day_event_is_a_moment_on_that_day_here() {
        // Noon in Sydney, which is still the 16th there; the 16th's midnight in UTC is 11 in the morning.
        assertEquals("content://com.android.calendar/time/1797382800000", target(Opens("xrncal", "event", uid = "u", at = "2026-12-16"))?.data)
        for (zone in listOf("Pacific/Kiritimati", "America/Los_Angeles", "UTC")) {
            val ms = targetOf(Opens("xrncal", "day", at = "2026-12-16"), HUB, ZoneId.of(zone))!!.data!!.substringAfterLast('/').toLong()
            assertEquals(zone, "2026-12-16", java.time.Instant.ofEpochMilli(ms).atZone(ZoneId.of(zone)).toLocalDate().toString())
        }
    }

    @Test fun what_isnt_an_apps_id_opens_nothing() {
        val bad = listOf(
            null, Opens(), Opens("xrncal", "event", at = "2026-12-16"), Opens("xrncal", "event", uid = "a\nb", at = "2026-12-16"), Opens("xrncal", "event", uid = "u", at = "soon"),
            Opens("xrncal", "day"), Opens("xrncal", "day", at = "2026-02-30"), Opens("xrnimg", "album", id = "trip"), Opens("xrnimg", "album", id = "$ALBUM/x"),
            Opens("xrnimg", "place", id = "1/2"), Opens("xrnimg", "day", day = "13 June"), Opens("xrnimg", "search", q = "  "), Opens("xrnwal", "bill", id = "41/delete"),
            Opens("xrnwal", "bill", id = "-1"), Opens("xrnwal", "wipe", id = "1"), Opens("xrnhome", "item", id = "a/b"), Opens("xrnhome", "item", id = ""), Opens("xrnloop", "habit", id = "x?y"),
            Opens("xrnloop", "habit"), Opens("xrnins", "song"), Opens("xrnins", "song", id = "7x"), Opens("xrnmail", "thread", account = "alex@example.org"),
            Opens("xrnmail", "thread", account = "", thread = "t"), Opens("xrnnote", "note", id = "a b"), Opens("xrnnote", "search", q = "x"), Opens("films", "open", id = "1"),
        )
        for (open in bad) assertNull("$open", target(open))
        for (url in listOf(null, "", "javascript:alert(1)", "file:///etc/hosts", "intent://x#Intent;end", "content://x/y", "http://", "https:///x", "https://a b/", "https://:80/", "https://u@/",
            "xrnimg://album/x", "https://example.org/\n", "https://example.org/" + "x".repeat(9000))) {
            assertNull(url, target(Opens("web", "open", url = url)))
        }
    }

    // ---- as Android takes it --------------------------------------------------------------------------

    private val app get() = RuntimeEnvironment.getApplication()

    @Test fun an_app_is_named_and_only_a_web_page_may_go_to_any() {
        val image = intentOf(target(Opens("xrnimg", "album", id = ALBUM))!!)
        assertEquals(listOf(Intent.ACTION_VIEW, "com.xern.xrnimg", "xrnimg://album/$ALBUM"), listOf(image.action, image.`package`, image.dataString))
        // The apps' links aren't for web pages, so their filters don't have this category.
        assertNull(image.categories)
        val event = intentOf(target(Opens("xrncal", "event", uid = "u@x", at = "2026-12-16"))!!)
        assertEquals("u@x", event.getStringExtra("uid"))
        val web = intentOf(target(Opens("web", "open", url = "https://example.org/"))!!)
        assertNull(web.`package`)
        assertEquals(setOf(Intent.CATEGORY_BROWSABLE), web.categories)
        val note = intentOf(target(Opens("xrnnote", "note", id = "made-up-note-0001"))!!)
        assertEquals(ComponentName("com.xern.xrnnote", "com.xern.xrnnote.OpenNote"), note.component)
        assertEquals("made-up-note-0001", note.getStringExtra("id"))
        assertTrue(image.flags and Intent.FLAG_ACTIVITY_NEW_TASK != 0)
    }

    /** An app on this phone: its start screen, and the links it takes. */
    private fun install(name: String, scheme: String? = null) {
        val packages = shadowOf(app.packageManager)
        packages.installPackage(PackageInfo().apply { packageName = name })
        val main = ComponentName(name, "$name.Main")
        packages.addActivityIfNotPresent(main)
        packages.addIntentFilterForActivity(main, IntentFilter(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_LAUNCHER) })
        if (scheme == null) return
        val links = ComponentName(name, "$name.Links")
        packages.addActivityIfNotPresent(links)
        packages.addIntentFilterForActivity(links, IntentFilter(Intent.ACTION_VIEW).apply { addCategory(Intent.CATEGORY_DEFAULT); addDataScheme(scheme) })
    }

    @Test fun an_app_too_old_for_its_links_opens_on_its_start_screen_and_one_that_isnt_here_stays_shut() {
        shadowOf(app).checkActivities(true)
        val opener = Opener(app)
        val bill = target(Opens("xrnwal", "bill", id = "41"))!!
        assertFalse("not installed, so its row is dimmed", opener.opens(bill))
        assertFalse(opener.open(bill))
        assertFalse(opener.opens(null))

        install("com.xern.xrnwal")
        assertTrue(opener.opens(bill))
        assertTrue(opener.open(bill))
        assertEquals(Intent.ACTION_MAIN, shadowOf(app).nextStartedActivity.action)

        install("com.xern.xrnimg", "xrnimg")
        assertTrue(opener.open(target(Opens("xrnimg", "album", id = ALBUM))!!))
        assertEquals("xrnimg://album/$ALBUM", shadowOf(app).nextStartedActivity.dataString)

        // Mail from before its search has no such door.
        install("com.xern.xrnmail")
        assertTrue(opener.open(target(Opens("xrnmail", "thread", account = "alex@example.org", thread = "t"))!!))
        assertEquals("com.xern.xrnmail", shadowOf(app).nextStartedActivity.component?.packageName)
    }
}
