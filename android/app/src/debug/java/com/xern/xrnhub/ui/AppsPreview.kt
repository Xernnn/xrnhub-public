package com.xern.xrnhub.ui

// The Apps page's cards with made-up data, for rendering without a phone or a server:
//   android preview render "?:app" --fqn=com.xern.xrnhub.ui.AppsPreviewKt.AppsLight
// Debug only, since @Preview comes with ui-tooling, which only the debug build has.

import android.content.res.Configuration
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.xern.xrnhub.data.HubApp
import com.xern.xrnhub.data.Installed
import com.xern.xrnhub.data.LaptopVersion
import com.xern.xrnhub.data.PartVersion
import com.xern.xrnhub.data.Release
import com.xern.xrnhub.data.Repo

private val now = System.currentTimeMillis() / 1000.0
private val rule = HubApp(
    "xrnrule", "time",
    listOf("Phone", "Laptop", "Browser", "Server"), "xrnrule", "https://example.test/xrnrule", true, "xrnrule",
    packageName = "com.xern.xrnrule", web = "/xrnrule/", up = true, since = now - 23 * 86400, records = 27, unit = "reports", week = 13, lastIn = now - 1300,
    versions = listOf(PartVersion("Phone", "0.15.2"), PartVersion("Laptop", "0.16.1"), PartVersion("Browser", "2.5.2")),
    released = listOf(Release("phone", "0.15.2", 45), Release("extension", "2.5.2")),
)
private val loops = HubApp(
    "xrnloop", "time",
    listOf("Phone", "Laptop", "Server"), "xrnloop", "https://example.test/xrnloop", true, "xrnloop",
    packageName = "com.xern.xrnloop", web = "/xrnloop/", up = false, records = 960, unit = "check-ins", week = 22, lastIn = now - 400,
    versions = listOf(PartVersion(null, "2.11.0")),
)
private val cal = HubApp(
    "xrncal", "time", listOf("Phone", "Laptop", "Server"), "xrncal-desktop", "https://example.test/xrncal-desktop", true,
    "calendar", server = "calendar", packageName = "com.xern.xrncal", up = true, since = now - 9 * 86400,
    repos = listOf(Repo("Phone", "xrncal-android", "https://example.test/xrncal-android"), Repo("Laptop", "xrncal-desktop", "https://example.test/xrncal-desktop")),
    versions = listOf(PartVersion("Phone", "1.16.0"), PartVersion("Laptop", "1.11.0")),
    laptop = LaptopVersion("1.11.0", listOf("1.10.0"), now - 3600),
)
private val social = HubApp(
    "xrnsoc", "focus",
    listOf("Browser"), "xrnsoc", "https://example.test/xrnsoc", true, versions = listOf(PartVersion(null, "2.3.1")),
)
private val insta = HubApp(
    "xrnins", "play", listOf("Server", "Telegram"), "xrnins",
    "https://example.test/xrnins", true, "xrnins", web = "/xrnins/", up = true, since = now - 2 * 86400, records = 90,
    unit = "songs", week = 7, lastIn = now - 5000,
)
private val server = HubApp(
    "home-server", "server", listOf("Laptop"), "home-server",
    "https://example.test/home-server", false, backup = now - 4 * 86400,
)
private val fit = HubApp(
    "xrnfit", "life", listOf("Phone", "Server"), "xrnfit", "https://example.test/xrnfit", false,
    server = "xrnhub", packageName = "com.xern.xrnfit", up = true, since = now - 26 * 86400, lastIn = now - 90,
)

@Composable
private fun Cards() {
    Column(Modifier.background(colors.bg).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        AppCard(rule, Installed("0.15.1", 44), "https://example.test/xrnhub")
        AppCard(loops, Installed("2.11.0", 21100), "https://example.test/xrnhub")
        AppCard(cal, Installed("1.16.0", 33), null)
        AppCard(fit, null, null)
        AppCard(social, null, null)
        AppCard(insta, null, "https://example.test/xrnhub")
        AppCard(server, null, null)
    }
}

@Preview(widthDp = 390, heightDp = 2200)
@Composable
fun AppsLight() = HubTheme { Cards() }

@Preview(widthDp = 390, heightDp = 2200, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Composable
fun AppsDark() = HubTheme { Cards() }
