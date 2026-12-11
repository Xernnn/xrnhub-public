package com.xern.xrnhub.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.xern.xrnhub.data.OemAutostart
import com.xern.xrnhub.data.Watch
import com.xern.xrnhub.data.lastCheckWords
import kotlinx.coroutines.launch

/** What the background check needs from the phone, read again each time the app comes back. */
@Composable
internal fun rememberResumes(): Int {
    var resumes by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { resumes += 1 }
    return resumes
}

@Composable
fun SettingsPage() {
    val context = LocalContext.current
    val resumes = rememberResumes()
    val autostart = remember(resumes) { OemAutostart.enabled(context) }
    val battery = remember(resumes) { OemAutostart.batteryExempt(context) }
    val (lastCheck, late) = remember(resumes) { lastCheckWords(Watch.lastHeard(context), System.currentTimeMillis()) }
    val model = LocalModel.current
    Page(refreshing = false, onRefresh = {}) {
        item { DeviceLoginCard(model.session?.token != null, model::setDeviceLogin, model::removeDeviceLogin) }
        item {
            HubCard("Server checks") {
                SettingRow("Autostart", when (autostart) {
                    true -> "On"
                    false -> "Turn on"
                    null -> "Open"
                }, bad = autostart == false) { val _ = runCatching { OemAutostart.open(context) } }
                Line()
                SettingRow("Battery", if (battery) "Unrestricted" else "Allow", bad = !battery, onClick = if (battery) null else {
                    { OemAutostart.askBattery(context) }
                })
                Line()
                SettingRow("Last check", lastCheck, bad = late)
            }
        }
    }
}

/**
 * A device login (`xrndev_…`, made on the server) pasted once: sent in place of the session from
 * then on, so the phone holds nothing that opens the other services.
 */
@Composable
private fun DeviceLoginCard(on: Boolean, set: suspend (String) -> String?, remove: () -> Unit) {
    val scope = rememberCoroutineScope()
    var typed by remember { mutableStateOf("") }
    var problem by remember { mutableStateOf<String?>(null) }
    var waiting by remember { mutableStateOf(false) }
    var sure by remember { mutableStateOf(false) }
    HubCard("Sign-in") {
        if (on) {
            SettingRow("Device login", if (sure) "Confirm remove" else "Remove", bad = sure) {
                if (!sure) sure = true else {
                    sure = false
                    remove()
                }
            }
        } else {
            OutlinedTextField(
                typed,
                {
                    typed = it
                    problem = null
                },
                Modifier.fillMaxWidth(),
                label = { Text("Device login") },
                singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
            )
            problem?.let { Text(it, Modifier.padding(top = 6.dp), style = Type.body, color = colors.bad) }
            SettingRow("", if (waiting) "Checking" else "Use", onClick = if (typed.isBlank() || waiting) null else {
                {
                    waiting = true
                    scope.launch {
                        problem = set(typed)
                        if (problem == null) typed = ""
                        waiting = false
                    }
                }
            })
        }
    }
}

@Composable
private fun Line() = Box(Modifier.fillMaxWidth().height(1.dp).background(colors.line))

@Composable
internal fun SettingRow(label: String, value: String, bad: Boolean = false, onClick: (() -> Unit)? = null) {
    val base = Modifier.fillMaxWidth()
    Row((if (onClick != null) base.clickable(onClick = onClick) else base).padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = Type.body, color = colors.text)
        Text(value, style = Type.label, color = if (bad) colors.bad else colors.muted)
    }
}
