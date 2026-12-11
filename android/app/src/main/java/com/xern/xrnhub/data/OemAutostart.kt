package com.xern.xrnhub.data

import android.annotation.SuppressLint
import android.app.AppOpsManager
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.provider.Settings

/**
 * What lets the background check run while the app is closed, as xrnrule's OemAutostart and
 * xrnimg's Battery row have it. HyperOS turns Autostart off at every install, and without it the
 * check's job is never started once the app's process is gone: on 26 Nov xrnhub's was "ignore", so
 * its server alerts most likely never ran. Battery optimisation lets Android put a seldom-opened
 * app's jobs off to about once a day.
 */
object OemAutostart {
    private const val MIUI_AUTOSTART_OP = 10008

    /** Whether Autostart is on, or null where the phone won't say (only Xiaomi's can be read). */
    fun enabled(context: Context): Boolean? {
        if ("xiaomi" !in Build.MANUFACTURER.lowercase()) return null
        return runCatching {
            val check = AppOpsManager::class.java.getMethod("checkOpNoThrow", Int::class.java, Int::class.java, String::class.java)
            opAllows(check.invoke(context.getSystemService(AppOpsManager::class.java), MIUI_AUTOSTART_OP, Process.myUid(), context.packageName) as? Int)
        }.getOrNull()
    }

    /** An app op's mode as on or off; null for one that leaves it to something else. */
    fun opAllows(mode: Int?): Boolean? = when (mode) {
        AppOpsManager.MODE_ALLOWED -> true
        AppOpsManager.MODE_IGNORED, AppOpsManager.MODE_ERRORED -> false
        else -> null
    }

    /** HyperOS's Autostart list; the app's own settings page on any other phone. */
    fun open(context: Context) {
        val miui = Intent().setComponent(ComponentName("com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity"))
        val details = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${context.packageName}"))
        start(context, miui, details)
    }

    fun batteryExempt(context: Context): Boolean =
        context.getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(context.packageName) == true

    /** Android's own question, "let xrnhub always run in the background?"; the list of apps if it can't be asked. */
    @SuppressLint("BatteryLife") // installed by hand, never through Play, whose policy this check is
    fun askBattery(context: Context) {
        val ask = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}"))
        start(context, ask, Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
    }

    private fun start(context: Context, vararg intents: Intent) {
        for (intent in intents) {
            try {
                context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                return
            } catch (_: ActivityNotFoundException) {
                // The next page.
            } catch (_: SecurityException) {
                // Not exported on this build.
            }
        }
    }
}

/** What stops the background check, as short labels: nothing when all is set (or the phone won't say). */
fun backgroundIssues(autostart: Boolean?, batteryExempt: Boolean): List<String> =
    listOfNotNull("Autostart off".takeIf { autostart == false }, "Battery optimised".takeIf { !batteryExempt })

/** The last background check that reached the server, as the Settings page says it; late past an hour. */
fun lastCheckWords(heardAtMs: Long, nowMs: Long): Pair<String, Boolean> =
    if (heardAtMs <= 0) "Never" to true else "${sinceNow(heardAtMs / 1000.0, nowMs / 1000.0)} ago" to (nowMs - heardAtMs > 3_600_000L)
