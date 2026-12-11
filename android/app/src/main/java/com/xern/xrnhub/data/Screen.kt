package com.xern.xrnhub.data

import kotlinx.serialization.Serializable
import kotlin.math.abs
import kotlin.math.roundToLong

/**
 * Review's screen time, as xrnrule's devices count it (the hub's review.screen): each device's time a
 * day over the habit strips' 30 days, oldest first, and the last finished week's top apps and sites
 * (the seven days to yesterday). A day's time is its apps' time; a site's is part of its browser's,
 * so sites are listed and never added in. The web page's Screen tile and card read the same.
 */
@Serializable
data class Screen(
    val first: String = "",
    val week: ScreenWeek = ScreenWeek(),
    val devices: List<ScreenDevice> = emptyList(),
    val apps: List<ScreenApp> = emptyList(),
    val sites: List<ScreenSite> = emptyList(),
)

@Serializable
data class ScreenWeek(val first: String = "", val last: String = "")

/** A device's time a day in ms, one a day from [Screen.first]; 0 is a day it sent nothing. */
@Serializable
data class ScreenDevice(val device: String = "", val ms: List<Long> = emptyList())

@Serializable
data class ScreenApp(val id: String = "", val name: String = "", val device: String = "", val ms: Long = 0)

@Serializable
data class ScreenSite(val host: String = "", val ms: Long = 0)

private const val MINUTE_MS = 60_000.0
private const val SCREEN_WEEK = 7

/** The days the strips cover: the longest device's. */
val Screen.dayCount: Int get() = devices.maxOfOrNull { it.ms.size } ?: 0

/** Every device's time a day, in minutes, oldest first. */
fun Screen.totals(): List<Double> = List(dayCount) { i -> devices.sumOf { it.ms.getOrElse(i) { 0L } } / MINUTE_MS }

/** A device's time a day in minutes, or null on a day it sent nothing (no bar). */
fun ScreenDevice.dayMinutes(days: Int): List<Double?> = List(days) { i -> ms.getOrElse(i) { 0L }.takeIf { it > 0 }?.div(MINUTE_MS) }

/**
 * The average a day of the last finished week and of the week before, in minutes: the seven days to
 * yesterday, today being still under way, as the web page's tile counts them. Null for a week the
 * strips don't reach.
 */
fun Screen.weekAverages(): Pair<Double?, Double?> {
    val values = totals()
    val end = values.size - 1
    fun average(from: Int, to: Int): Double? = values.subList(from.coerceAtLeast(0), to.coerceAtLeast(0)).takeIf { it.isNotEmpty() }?.average()
    if (end < 1) return null to null
    return average(end - SCREEN_WEEK, end) to average(end - 2 * SCREEN_WEEK, end - SCREEN_WEEK)
}

/** One device's time over the last finished week, in minutes. */
fun ScreenDevice.weekMinutes(): Double {
    val end = ms.size - 1
    if (end < 1) return 0.0
    return ms.subList((end - SCREEN_WEEK).coerceAtLeast(0), end).sum() / MINUTE_MS
}

/** A device id as xrnrule's pages say it: the phone, the laptop, or its own name. */
fun deviceName(device: String): String = when (device) {
    "phone" -> "Phone"
    "laptop" -> "Laptop"
    else -> device
}

/** Minutes as "12h 46m", "45m", "3h": an amount, never turned into days. */
fun span(minutes: Double): String {
    val total = minutes.coerceAtLeast(0.0).roundToLong()
    val hours = total / 60
    val rest = total % 60
    return when {
        hours == 0L -> "${rest}m"
        rest == 0L -> "${hours}h"
        else -> "${hours}h ${rest}m"
    }
}

/** The week's change in screen time: "▼ 12m", "▲ 1h 5m", "±0", by the minute. */
fun spanChange(now: Double, before: Double): String {
    val gap = now.roundToLong() - before.roundToLong()
    return if (gap == 0L) "±0" else "${if (gap > 0) "▲" else "▼"} ${span(abs(gap).toDouble())}"
}
