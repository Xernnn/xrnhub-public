package com.xern.xrnhub.ui

// The Search page with made-up results, for rendering without a phone or a server:
//   android preview render "?:app" --fqn=com.xern.xrnhub.ui.SearchPreviewKt.SearchLight

import android.content.res.Configuration
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.tooling.preview.Preview
import com.xern.xrnhub.data.DeviceRow
import com.xern.xrnhub.data.Findings
import com.xern.xrnhub.data.Opens
import com.xern.xrnhub.data.SearchAnswer
import com.xern.xrnhub.data.SearchGroup
import com.xern.xrnhub.data.SearchResult
import com.xern.xrnhub.data.deviceGroup
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneOffset

private val now = LocalDateTime.parse("2026-12-11T10:00")
private fun at(when_: String) = LocalDateTime.parse(when_).toInstant(ZoneOffset.UTC).toEpochMilli()
private fun clock(ms: Long) = LocalDateTime.ofInstant(Instant.ofEpochMilli(ms), ZoneOffset.UTC)

private val hub = SearchAnswer(
    groups = listOf(
        SearchGroup("calendar", 2, listOf(
            SearchResult("calendar", "1", "Dentist", "Wed 16 Dec 09:00 · Personal", null, 1050, listOf(listOf(0, 7)), Opens("xrncal", "event")),
            SearchResult("calendar", "2", "Check-up with the dentist", "Mon 7 Dec 15:00 · Personal", null, 660, listOf(listOf(18, 25)), Opens("xrncal", "event")),
        )),
        SearchGroup("money", 14, (1..5).map {
            SearchResult("money", "$it", if (it == 1) "Dentist" else "Dentist, visit $it", "$it Nov · Health · Everyday", "−$${40 + it}", 980 - it, listOf(listOf(0, 7)), Opens("xrnwal", "bill"))
        }),
        SearchGroup("habits", 1, listOf(SearchResult("habits", "h", "Floss", "Dentist said so", "12 days", 450, emptyList(), null))),
    ),
    top = listOf("calendar:1", "money:1", "money:2", "calendar:2"),
    jump = listOf(Opens("xrnimg", "search", q = "dentist"), Opens("xrnnote", "search", q = "dentist")),
)
private val mail = deviceGroup("mail", listOf(
    DeviceRow("a", "Your dentist appointment", "Harbour Dental", at("2026-12-11T08:12"), "Please bring the referral form to the dentist on Wednesday", "alex@example.org"),
    DeviceRow("b", "Receipt", "Harbour Dental", at("2026-06-02T11:00"), "Thank you for seeing the dentist with us", "alex@example.com"),
), "dentist", now, ::clock)!!
private val notes = deviceGroup("notes", listOf(DeviceRow("n", "Questions for the dentist", "Health", at("2026-12-09T21:00"), "")), "dentist", now, ::clock)!!

@Composable
private fun Sheet(typed: String, found: Findings?) = HubTheme {
    Box(Modifier.fillMaxSize().background(colors.bg)) {
        SearchContent(typed, {}, found, close = {}, opens = { it != null }, open = {}, showRest = {}, focus = false)
    }
}

@Composable
private fun Results() = Sheet("dentist", Findings("dentist", hub, listOf(mail, notes)))

@Composable
private fun Offline() = Sheet("dentist", Findings("dentist", null, listOf(mail, notes), failed = "Offline"))

@Preview(widthDp = 400, heightDp = 1650)
@Composable
fun SearchLight() = Results()

@Preview(widthDp = 400, heightDp = 1650, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Composable
fun SearchDark() = Results()

@Preview(widthDp = 400, heightDp = 900)
@Composable
fun SearchOfflineLight() = Offline()

@Preview(widthDp = 400, heightDp = 900, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Composable
fun SearchOfflineDark() = Offline()

@Preview(widthDp = 400, heightDp = 300, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Composable
fun SearchNothingDark() = Sheet("zebra", Findings("zebra", SearchAnswer(), emptyList()))

@Preview(widthDp = 400, heightDp = 300)
@Composable
fun SearchEmptyLight() = Sheet("", null)
