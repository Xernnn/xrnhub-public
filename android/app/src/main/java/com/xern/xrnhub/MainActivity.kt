package com.xern.xrnhub

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import com.xern.xrnhub.data.AppModel
import com.xern.xrnhub.data.placeIn
import com.xern.xrnhub.ui.App
import com.xern.xrnhub.ui.HubTheme

class MainActivity : ComponentActivity() {
    private val model by viewModels<AppModel>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        // Made again (a turn to dark, a return after Android ended it), it stays where it was by then.
        if (savedInstanceState == null) placeIn(intent)?.let(model::goTo)
        setContent { HubTheme { App(model) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        placeIn(intent)?.let(model::goTo)
    }
}
