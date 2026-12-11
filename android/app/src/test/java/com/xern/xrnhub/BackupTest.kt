package com.xern.xrnhub

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Test
import org.w3c.dom.Document
import org.w3c.dom.Element

/** What leaves the phone in a backup, or a move to a new phone, held to the manifest: nothing. */
class BackupTest {
    private val android = "http://schemas.android.com/apk/res/android"
    private val everything = setOf("root", "file", "database", "sharedpref", "external", "device_root")

    private fun xml(path: String): Document =
        DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }.newDocumentBuilder().parse(File(path))

    private fun excluded(rules: Document, kind: String): Set<String> {
        val part = rules.getElementsByTagName(kind).item(0) as Element? ?: return emptySet()
        assertEquals("$kind takes nothing in", 0, part.getElementsByTagName("include").length)
        val nodes = part.getElementsByTagName("exclude")
        return (0 until nodes.length).map { (nodes.item(it) as Element).getAttribute("domain") }.toSet()
    }

    @Test fun nothing_goes_to_a_new_phone_or_to_the_cloud() {
        // allowBackup="false" alone doesn't stop Android 12's device-to-device transfer, so a move to a
        // new phone copied the keyboard's words and the sealed sign-in; only dataExtractionRules does.
        val app = xml("src/main/AndroidManifest.xml").getElementsByTagName("application").item(0) as Element
        assertEquals("false", app.getAttributeNS(android, "allowBackup"))
        assertEquals("@xml/data_extraction_rules", app.getAttributeNS(android, "dataExtractionRules"))
        val rules = xml("src/main/res/xml/data_extraction_rules.xml")
        assertEquals(everything, excluded(rules, "device-transfer"))
        assertEquals(everything, excluded(rules, "cloud-backup"))
    }
}
