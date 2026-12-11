package com.xern.xrnhub

import com.xern.xrnhub.data.ReviewDoc
import com.xern.xrnhub.data.Screen
import com.xern.xrnhub.data.ScreenDevice
import com.xern.xrnhub.data.deviceName
import com.xern.xrnhub.data.docJson
import com.xern.xrnhub.data.dayMinutes
import com.xern.xrnhub.data.span
import com.xern.xrnhub.data.spanChange
import com.xern.xrnhub.data.totals
import com.xern.xrnhub.data.weekAverages
import com.xern.xrnhub.data.weekMinutes
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** Review's screen time on the phone: the same weeks and figures as the web page's Screen tile and card. */
class ScreenTest {
    private val minute = 60_000L

    /** 22 days: the week before last at 1h a day, last week at 2h on the phone and 30m on the laptop, today 5h. */
    private val screen = Screen(
        first = "2026-03-01",
        devices = listOf(
            ScreenDevice("phone", List(7) { 0L } + List(7) { 60 * minute } + List(7) { 120 * minute } + 300 * minute),
            ScreenDevice("laptop", List(14) { 0L } + List(7) { 30 * minute } + 0L),
        ),
    )

    @Test fun the_tile_is_last_weeks_average_a_day_against_the_week_before_leaving_today_out() {
        val (now, before) = screen.weekAverages()
        assertEquals(150.0, now!!, 1e-9)
        assertEquals(60.0, before!!, 1e-9)
        assertEquals("▲ 1h 30m", spanChange(now, before))
        assertEquals("▼ 12m", spanChange(48.0, 60.0))
        assertEquals("±0", spanChange(60.2, 59.9))
    }

    @Test fun a_month_too_short_for_the_week_before_averages_what_there_is() {
        val young = Screen(devices = listOf(ScreenDevice("phone", listOf(30 * minute, 90 * minute, 10 * minute))))
        val (now, before) = young.weekAverages()
        assertEquals(60.0, now!!, 1e-9)
        assertNull(before)
        assertEquals(null to null, Screen().weekAverages())
    }

    @Test fun each_device_has_its_week_and_its_days_and_a_day_it_sent_nothing_is_no_bar() {
        val (phone, laptop) = screen.devices
        assertEquals(840.0, phone.weekMinutes(), 1e-9)
        assertEquals(210.0, laptop.weekMinutes(), 1e-9)
        val days = laptop.dayMinutes(screen.totals().size)
        assertNull(days[0])
        assertEquals(30.0, days[14]!!, 1e-9)
        assertNull(days.last())
        assertEquals(300.0, screen.totals().last(), 1e-9)
    }

    @Test fun times_read_in_hours_and_minutes_never_in_days() {
        assertEquals("0m", span(0.0))
        assertEquals("45m", span(45.0))
        assertEquals("3h", span(180.0))
        assertEquals("12h 46m", span(766.0))
        assertEquals("40h 5m", span(2405.0)) // a laptop's week
        assertEquals("1h", span(59.6)) // never "60m"
        assertEquals("Phone", deviceName("phone"))
        assertEquals("Laptop", deviceName("laptop"))
        assertEquals("tablet", deviceName("tablet"))
    }

    @Test fun an_older_hub_without_screen_time_reads_as_none() {
        val doc = docJson.decodeFromString(ReviewDoc.serializer(), """{"day":"2026-03-22","loggedDays":3,"windowDays":30}""")
        assertNull(doc.screen)
    }
}
