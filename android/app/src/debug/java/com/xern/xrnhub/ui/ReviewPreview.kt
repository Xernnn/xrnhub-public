package com.xern.xrnhub.ui

// The Review page and a day's sheet, made-up data (PreviewData.kt), for rendering without a phone or a server:
//   android preview render "?:app" --fqn=com.xern.xrnhub.ui.ReviewPreviewKt.ReviewLight
// Debug only, since @Preview comes with ui-tooling, which only the debug build has.

import android.content.res.Configuration
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp

@Composable
private fun Review() = PageFrame { ReviewBody(Fake.review) }

@Composable
private fun Day() = PageFrame {
    Box(Modifier.background(colors.surface)) {
        DayContent(Fake.day.day, Fake.review.year.first().day, Fake.day.day, Fake.day, null) {}
    }
}

@Preview(widthDp = 390, heightDp = 2500)
@Composable
fun ReviewLight() = Review()

@Preview(widthDp = 390, heightDp = 2500, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Composable
fun ReviewDark() = Review()

/** Screen time from the phone alone: no device beside each app. */
@Preview(widthDp = 390, heightDp = 2400)
@Composable
fun ReviewPhoneOnly() = PageFrame {
    val screen = Fake.review.screen!!
    ReviewBody(Fake.review.copy(screen = screen.copy(devices = screen.devices.take(1), apps = screen.apps.filter { it.device == "phone" })))
}

@Preview(widthDp = 390, heightDp = 760)
@Composable
fun DayLight() = Day()

/** The money section alone: the month, as it opens, or the year. */
@Composable
private fun Money(start: String = "month") = PageFrame {
    Box(Modifier.padding(16.dp)) { MoneySection(Fake.review.money!!, start) {} }
}

@Preview(widthDp = 390, heightDp = 1500)
@Composable
fun MoneyLight() = Money()

@Preview(widthDp = 390, heightDp = 1500, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Composable
fun MoneyDark() = Money()

@Preview(widthDp = 390, heightDp = 1700)
@Composable
fun MoneyYearLight() = Money("year")
