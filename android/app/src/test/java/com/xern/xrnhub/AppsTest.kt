package com.xern.xrnhub

import com.xern.xrnhub.data.AppGroup
import com.xern.xrnhub.data.AppsDoc
import com.xern.xrnhub.data.Fact
import com.xern.xrnhub.data.HubApp
import com.xern.xrnhub.data.Installed
import com.xern.xrnhub.data.LaptopVersion
import com.xern.xrnhub.data.PartVersion
import com.xern.xrnhub.data.Release
import com.xern.xrnhub.data.Repo
import com.xern.xrnhub.data.appsInOrder
import com.xern.xrnhub.data.compareVersions
import com.xern.xrnhub.data.docJson
import com.xern.xrnhub.data.factsOf
import com.xern.xrnhub.data.holdsWords
import com.xern.xrnhub.data.installedOf
import com.xern.xrnhub.data.laptopWords
import com.xern.xrnhub.data.newerRelease
import com.xern.xrnhub.data.otherReleases
import com.xern.xrnhub.data.packagesOf
import com.xern.xrnhub.data.releaseWords
import com.xern.xrnhub.data.serviceWords
import com.xern.xrnhub.data.updateWords
import com.xern.xrnhub.data.versionWords
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppsTest {
    private val now = 1_800_000_000.0
    private fun app(vararg released: Release) = HubApp("xrnrule", packageName = "com.xern.xrnrule", released = released.toList())

    /** tests/demo_server.py --fixtures writes this one too: the real hub's answer on a made-up phone. */
    private fun fixture(): AppsDoc = docJson.decodeFromString(AppsDoc.serializer(), javaClass.getResource("/apps.json")!!.readText())

    @Test fun the_hubs_answer_reads_in_full() {
        val doc = fixture()
        assertTrue(doc.owner)
        assertEquals(27, doc.apps.size)
        assertEquals(listOf("time", "life", "focus", "play", "server"), doc.groups.map { it.id })
        val rule = doc.apps.first { it.name == "xrnrule" }
        assertEquals("com.xern.xrnrule", rule.packageName)
        assertEquals(listOf("Phone", "Laptop", "Browser", "Server"), rule.runs)
        assertEquals(Release("phone", "0.2.17", 17), rule.released.first())
        assertEquals("/xrnrule/", rule.web)
        assertEquals(true, rule.up)
        assertTrue(doc.apps.first { it.name == "xrnhome" }.isPublic)
        assertTrue(rule.isPublic)
        assertFalse(doc.apps.first { it.name == "xrnhub" }.isPublic)
        assertEquals("check-ins", doc.apps.first { it.name == "xrnloop" }.unit)
        assertNull(doc.apps.first { it.name == "xrnsoc" }.packageName)
        assertEquals(listOf(PartVersion("Phone", "0.7.0"), PartVersion("Browser", "2.3.10")), rule.versions)
        assertEquals(listOf(Repo(null, "xrnrule", "https://github.com/Xernnn/xrnrule")), rule.repos)
        val cal = doc.apps.first { it.name == "xrncal" }
        assertEquals(listOf("Phone", "Laptop", "Server"), cal.runs)
        assertEquals("com.xern.xrncal", cal.packageName)
        assertEquals(listOf("xrncal-android", "xrncal-desktop"), cal.repos.map { it.repo })
        // Every app but home-server, which is notes and scripts, has a version.
        assertEquals(listOf("home-server"), doc.apps.filter { it.versions.isEmpty() }.map { it.name })
    }

    @Test fun the_manifest_names_every_package_the_hub_lists() {
        // Unit tests run in the module's folder. Android 11 on hides a package the manifest doesn't name.
        val manifest = File("src/main/AndroidManifest.xml").readText()
        val named = Regex("""<package android:name="([\w.]+)"""").findAll(manifest).map { it.groupValues[1] }.toSet()
        // A renamed app's old package too, while the phone may have it beside the new one.
        val listed = packagesOf(fixture().apps).toSet() - "com.xern.xrnhub"
        assertEquals(listed, named)
    }

    @Test fun versions_compare_number_by_number() {
        assertEquals(1, compareVersions("0.2.10", "0.2.9"))
        assertEquals(-1, compareVersions("0.2.9", "0.2.10"))
        assertEquals(0, compareVersions("1.1", "1.1.0"))
        assertEquals(1, compareVersions("2.0", "1.99.99"))
        assertEquals(0, compareVersions("0.2.16-debug", "0.2.16"))
        assertEquals(1, compareVersions("1.0.1", ""))
    }

    @Test fun a_higher_code_on_the_server_is_an_update() {
        val release = Release("phone", "0.2.17", 17)
        assertEquals(release, newerRelease(app(release), Installed("0.2.16", 16)))
        assertNull(newerRelease(app(release), Installed("0.2.17", 17)))
        assertNull(newerRelease(app(release), Installed("0.2.18", 18)))
    }

    @Test fun the_code_decides_over_the_name_since_android_does() {
        // Android only installs a higher versionCode over an app, whatever the names say.
        assertNull(newerRelease(app(Release("phone", "0.3.0", 16)), Installed("0.2.16", 16)))
        assertEquals("0.2.16", newerRelease(app(Release("phone", "0.2.16", 17)), Installed("0.2.16", 16))?.version)
    }

    @Test fun without_a_code_the_names_decide() {
        assertEquals("1.2.0", newerRelease(app(Release("phone", "1.2.0")), Installed("1.1.0", 7))?.version)
        assertNull(newerRelease(app(Release("phone", "1.1.0")), Installed("1.1.0", 7)))
        assertEquals("1.2.0", newerRelease(app(Release("phone", "1.2.0", 8)), Installed("1.1.0", 0))?.version)
    }

    @Test fun only_a_phone_release_can_update_the_phone_and_only_if_installed() {
        assertNull(newerRelease(app(Release("extension", "9.9.9")), Installed("1.0", 1)))
        assertNull(newerRelease(app(Release("phone", "9.9.9", 99)), null))
        assertNull(newerRelease(app(), Installed("1.0", 1)))
    }

    @Test fun a_renamed_app_shows_its_old_package_while_only_that_is_installed() {
        // xrndoc and xrnlrn were xrndocs and xrncards until 2026-12-16 and install as new apps,
        // beside the old ones until their first sync. Without the old package their cards would say
        // "Not installed" while the phone had only the old app.
        val doc = fixture().apps.first { it.name == "xrndoc" }
        assertEquals("com.xern.xrndocs", doc.oldPackage)
        assertEquals(listOf("com.xern.xrndoc", "com.xern.xrndocs"), packagesOf(listOf(doc)))
        assertEquals("com.xern.xrncards", fixture().apps.first { it.name == "xrnlrn" }.oldPackage)
        assertTrue("com.xern.xrncards" in packagesOf(fixture().apps))
        val old = Installed("0.1.2", 3)
        val new = Installed("0.2.0", 4)
        assertEquals(old, installedOf(doc, mapOf("com.xern.xrndocs" to old)))
        assertEquals(new, installedOf(doc, mapOf("com.xern.xrndocs" to old, "com.xern.xrndoc" to new)))
        assertNull(installedOf(doc, emptyMap()))
        assertNull(installedOf(HubApp("xrnsoc"), mapOf("com.xern.xrndocs" to old)))
        assertNull(fixture().apps.first { it.name == "xrnrule" }.oldPackage)
    }

    @Test fun an_update_is_said_plainly() {
        assertEquals("Update: 0.2.17", updateWords(Release("phone", "0.2.17", 17)))
    }

    @Test fun facts_read_like_the_web_page() {
        val loops = HubApp(
            "xrnloop", service = "xrnloop", packageName = "com.xern.xrnloop", up = true, since = now - 3 * 86400,
            records = 812, unit = "check-ins", week = 54, lastIn = now - 300,
        )
        assertEquals(
            listOf(
                Fact("Server", "xrnloop · Up · 3 days", dot = true, logo = "xrnloop"),
                Fact("Holds", "812 check-ins · 54 this week"),
                Fact("Last sync", "5m ago"),
                Fact("Version", "2.3.9"),
                Fact("On this phone", "2.3.3"),
            ),
            factsOf(loops.copy(versions = listOf(PartVersion(null, "2.3.9"))), Installed("2.3.3", 20303), now),
        )
        assertEquals("Not installed", factsOf(loops, null, now).last().value)
        assertEquals(emptyList<Fact>(), factsOf(HubApp("xrnsoc"), null, now))
    }

    @Test fun the_laptop_says_what_it_has_installed_as_the_web_page_does() {
        val mail = fixture().apps.first { it.name == "xrnmail" }
        assertEquals(LaptopVersion("1.0.0", listOf("0.9.9"), 1795626000.0), mail.laptop)
        val facts = factsOf(mail, Installed("0.1.0", 1), now)
        assertEquals(listOf(Fact("On the laptop", "1.0.0 · running 0.9.9"), Fact("On this phone", "0.1.0")), facts.takeLast(2))
        assertEquals("1.3.0", laptopWords(LaptopVersion("1.3.0")))
        assertEquals("running 1.1.2", laptopWords(LaptopVersion(null, listOf("1.1.2"))))
        assertNull(laptopWords(LaptopVersion()))
        assertNull(fixture().apps.first { it.name == "xrnloop" }.laptop)
        assertTrue(factsOf(fixture().apps.first { it.name == "xrnloop" }, null, now).none { it.label == "On the laptop" })
    }

    @Test fun the_server_fact_names_the_service_the_app_talks_to() {
        // xrnfit has none of its own: the hub keeps what it sends, and it's up or down with the hub.
        val fit = HubApp("xrnfit", server = "xrnhub", up = true, since = now - 7200)
        assertEquals(Fact("Server", "xrnhub · Up · 2h", dot = true, logo = "xrnhub"), factsOf(fit, null, now).first())
        val cal = HubApp("xrncal", service = "calendar", server = "calendar", up = false)
        assertEquals(Fact("Server", "xrncal · Down", dot = false, logo = "calendar"), factsOf(cal, null, now).first())
        assertEquals("xrnhub", fixture().apps.first { it.name == "xrnfit" }.server)
        assertNull(fixture().apps.first { it.name == "xrnfit" }.service)
    }

    @Test fun a_service_says_whether_its_up() {
        assertEquals("Not heard from yet", serviceWords(HubApp("a", service = "a"), now))
        assertEquals("Down", serviceWords(HubApp("a", service = "a", up = false, since = now - 60), now))
        assertEquals("Up", serviceWords(HubApp("a", service = "a", up = true), now))
        assertEquals("Up · 2h", serviceWords(HubApp("a", service = "a", up = true, since = now - 7200), now))
    }

    @Test fun holdings_leave_out_a_quiet_week() {
        assertNull(holdsWords(HubApp("a")))
        assertEquals("30 items", holdsWords(HubApp("a", records = 30, unit = "items")))
        assertEquals("30 items", holdsWords(HubApp("a", records = 30, unit = "items", week = 0)))
    }

    @Test fun an_old_backup_reads_as_bad() {
        val server = HubApp("home-server", backup = now - 4 * 86400)
        assertEquals(Fact("Last backup", "4 days ago", bad = true), factsOf(server, null, now).single())
        assertFalse(factsOf(server.copy(backup = now - 3600), null, now).single().bad)
    }

    @Test fun a_version_is_the_apps_one_number_or_each_places() {
        assertEquals("1.3.1", versionWords(listOf(PartVersion(null, "1.3.1"))))
        assertEquals("Phone 1.0.0 · Laptop 1.2.0", versionWords(listOf(PartVersion("Phone", "1.0.0"), PartVersion("Laptop", "1.2.0"))))
    }

    @Test fun a_release_shows_only_where_it_isnt_the_repos_version() {
        val rule = HubApp(
            "xrnrule", versions = listOf(PartVersion("Phone", "0.7.0"), PartVersion("Browser", "2.3.10")),
            released = listOf(Release("phone", "0.2.23", 23), Release("extension", "2.3.10")),
        )
        // The phone app's 0.7.0 isn't out yet; the extension the server hands out is the repo's.
        assertEquals(listOf(Release("phone", "0.2.23", 23)), otherReleases(rule))
        assertEquals(
            listOf(Fact("Version", "Phone 0.7.0 · Browser 2.3.10"), Fact("Released", "Phone app 0.2.23")),
            factsOf(rule, null, now),
        )
        val home = HubApp("xrnhome", versions = listOf(PartVersion(null, "1.3")), released = listOf(Release("phone", "1.3.0", 12)))
        assertEquals(listOf(Fact("Version", "1.3")), factsOf(home, null, now))
        // A hub from before versions: every release, as it was.
        assertEquals(listOf(Fact("Released", "Phone app 1.3.0")), factsOf(home.copy(versions = emptyList()), null, now))
    }

    @Test fun releases_are_named_by_kind() {
        assertEquals("Phone app 0.2.16 · Extension 2.3.6", releaseWords(listOf(Release("phone", "0.2.16", 16), Release("extension", "2.3.6"))))
    }

    @Test fun the_cards_keep_the_groups_order_without_their_headings() {
        val doc = AppsDoc(
            groups = listOf(AppGroup("time"), AppGroup("play")),
            apps = listOf(HubApp("a", group = "play"), HubApp("b", group = "time"), HubApp("c", group = "gone"), HubApp("d", group = "time")),
        )
        assertEquals(listOf("b", "d", "a", "c"), appsInOrder(doc).map { it.name })
        // An answer with no groups at all still lists every app, as it came.
        assertEquals(listOf("a", "b", "c", "d"), appsInOrder(doc.copy(groups = emptyList())).map { it.name })
        assertEquals(fixture().apps.size, appsInOrder(fixture()).size)
    }
}
