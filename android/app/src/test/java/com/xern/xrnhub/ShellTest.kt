package com.xern.xrnhub

import android.Manifest
import android.app.Application
import android.content.Intent
import android.content.pm.PackageInfo
import android.os.Bundle
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsFocused
import androidx.compose.ui.test.assertIsNotDisplayed
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.getBoundsInRoot
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasScrollToNodeAction
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModelProvider
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import androidx.test.platform.app.InstrumentationRegistry
import com.sun.net.httpserver.HttpServer
import com.xern.xrnhub.data.AppModel
import com.xern.xrnhub.data.Place
import com.xern.xrnhub.data.Session
import com.xern.xrnhub.data.placeIn
import com.xern.xrnhub.data.wayTo
import com.xern.xrnhub.ui.TabSaver
import java.net.InetSocketAddress
import java.util.concurrent.Executors
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

private const val FOUND = """{"ready":true,"groups":[{"source":"money","count":1,"results":[
    {"source":"money","id":"7","title":"Dentist check-up","sub":"3 Nov · Health","figure":"−$40","score":900,
    "open":{"app":"xrnwal","verb":"bill","id":"7"}}]}],"top":[],"jump":[]}"""

/** The whole app, signed in to a hub with made-up answers: its tabs, and Search over them. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class, qualifiers = "w393dp-h873dp-xxhdpi")
class ShellTest {
    @get:Rule val compose = createEmptyComposeRule()

    private val phone: Application = ApplicationProvider.getApplicationContext()
    private lateinit var server: HttpServer
    private lateinit var scenario: ActivityScenario<MainActivity>
    @Volatile private var signedOut = false

    @Before fun open() {
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.executor = Executors.newCachedThreadPool()
        server.createContext("/") { asked ->
            val body = when (asked.requestURI.path) {
                "/xrnhub/api/apps" -> javaClass.getResource("/apps.json")!!.readText()
                "/xrnhub/api/v1/search" -> FOUND
                else -> null
            }?.toByteArray()
            asked.sendResponseHeaders(if (signedOut) 401 else if (body == null) 404 else 200, if (signedOut || body == null) -1 else body.size.toLong())
            if (!signedOut && body != null) asked.responseBody.write(body)
            asked.close()
        }
        server.start()
        shadowOf(phone).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        shadowOf(phone.packageManager).installPackage(PackageInfo().apply { packageName = "com.xern.xrnwal" })
        scenario = ActivityScenario.launch(MainActivity::class.java)
        // Kept from a sign-in, it's sealed with a key of the phone's keystore, which there is none of here.
        val session = Session("http://127.0.0.1:${server.address.port}/xrnhub", "alex", "made-up", System.currentTimeMillis())
        scenario.onActivity { AppModel::class.java.getDeclaredMethod("setSession", Session::class.java).apply { isAccessible = true }(model(it), session) }
    }

    @After fun close() {
        scenario.close()
        server.stop(0)
    }

    private fun model(activity: MainActivity) = ViewModelProvider(activity)[AppModel::class.java]
    private val isTab = SemanticsMatcher.keyIsDefined(SemanticsProperties.Selected)
    private fun tab(name: String) = compose.onNode(isTab and hasContentDescription(name))
    private val box get() = compose.onNode(hasSetTextAction() and hasContentDescription("Search"))
    private val button get() = compose.onNode(hasContentDescription("Search") and SemanticsMatcher.keyNotDefined(SemanticsActions.SetText))
    private fun back() = scenario.onActivity { it.onBackPressedDispatcher.onBackPressed() }
    private fun shows(text: String) = compose.waitUntil(10_000) { compose.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty() }

    private fun lookFor(text: String) {
        button.performClick()
        box.performTextInput(text)
        shows("Dentist check-up")
    }

    @Test fun search_is_beside_the_menu_on_every_tab_and_not_among_them() {
        val tabs = compose.onAllNodes(isTab).fetchSemanticsNodes().map { node ->
            // Icons alone: nothing under them in words.
            assertFalse(SemanticsProperties.Text in node.config)
            node.config[SemanticsProperties.ContentDescription].single()
        }
        assertEquals(listOf("Server", "Review", "Apps"), tabs)
        fun beside() {
            val search = button.assertIsDisplayed().getBoundsInRoot()
            val more = compose.onNodeWithContentDescription("More").getBoundsInRoot()
            assertEquals("48 dp buttons, side by side", 48.dp, more.left - search.left)
            assertEquals(search.top to search.bottom, more.top to more.bottom)
        }
        for (name in tabs) {
            tab(name).performClick().assertIsSelected()
            beside()
        }
        compose.onNodeWithContentDescription("More").performClick()
        compose.onNodeWithText("Settings").performClick()
        compose.onNodeWithText("Server checks").assertIsDisplayed()
        beside()
    }

    @Test fun closing_search_is_back_on_the_tab_where_it_was_scrolled_to() {
        tab("Apps").performClick()
        shows("xrncal")
        compose.onNode(hasScrollToNodeAction()).performScrollToNode(hasText("xrnsheet"))
        val card = compose.onAllNodesWithText("xrnsheet").onFirst()
        val where = card.assertIsDisplayed().getBoundsInRoot()

        for (arrow in listOf(false, true)) {
            button.performClick()
            box.assertIsDisplayed().assertIsFocused().performTextInput("dentist")
            shows("Dentist check-up")
            card.assertIsNotDisplayed()
            tab("Apps").assertIsNotDisplayed()
            if (arrow) compose.onNodeWithContentDescription("Back").performClick() else back()
            box.assertDoesNotExist()
            tab("Apps").assertIsDisplayed().assertIsSelected()
            assertEquals(where, card.assertIsDisplayed().getBoundsInRoot())
        }
        // What was typed went with it, and Back goes on as it did.
        button.performClick()
        box.assertTextEquals("")
        compose.onNodeWithText("Dentist check-up").assertDoesNotExist()
        back()
        back()
        tab("Server").assertIsSelected()
    }

    @Test fun a_search_is_still_there_after_a_result_is_opened() {
        lookFor("dentist")
        compose.onNodeWithText("Dentist check-up").performClick()
        assertEquals("xrnwal://bill/7", shadowOf(phone).nextStartedActivity.dataString)
        scenario.moveToState(Lifecycle.State.CREATED)
        scenario.moveToState(Lifecycle.State.RESUMED)
        box.assertTextEquals("dentist")
        compose.onNodeWithText("Dentist check-up").assertIsDisplayed()
        // The phone turned dark meanwhile: the activity is made again.
        scenario.recreate()
        box.assertTextEquals("dentist")
        compose.onNodeWithText("Dentist check-up").assertIsDisplayed()
        back()
        tab("Server").assertIsDisplayed().assertIsSelected()
    }

    @Test fun the_apps_saved_state_holds_nothing_of_a_search() {
        lookFor("dentist")
        val state = Bundle()
        scenario.onActivity { InstrumentationRegistry.getInstrumentation().callActivityOnSaveInstanceState(it, state) }
        val saved = written(state).lowercase()
        assertTrue("the tab is saved", "server" in saved)
        assertFalse("dentist" in saved)
    }

    @Test fun a_search_goes_when_the_hub_ends_the_sign_in() {
        button.performClick()
        signedOut = true
        box.performTextInput("dentist")
        shows("Sign in")
        scenario.onActivity { assertNull(model(it).searching) }
    }

    @Test fun a_tapped_alert_opens_its_service_over_wherever_the_app_was() {
        fun tap(place: String) = scenario.onActivity { InstrumentationRegistry.getInstrumentation().callActivityOnNewIntent(it, wayTo(phone, place)) }
        tab("Apps").performClick()
        lookFor("dentist")
        tap("services/xrnloop")
        box.assertDoesNotExist()
        tab("Server").assertIsDisplayed().assertIsSelected()
        compose.onNodeWithContentDescription("Back to services").assertIsDisplayed()
        compose.onNodeWithText("xrnloop").assertIsDisplayed()
        back() // to the list it is in, as from a tap on it there
        compose.onNodeWithContentDescription("Back to services").assertDoesNotExist()
        tab("Server").assertIsSelected()
        tap("settings")
        compose.onNodeWithText("Server checks").assertIsDisplayed()
        tap("") // an alert about the sign-in: the app as it was left
        compose.onNodeWithText("Server checks").assertIsDisplayed()
    }

    @Test fun an_alerts_place_is_not_gone_to_again_from_the_recent_apps() {
        val way = wayTo(phone, "services/xrnloop")
        assertEquals(Place("services", "xrnloop"), placeIn(way))
        assertNull(placeIn(way.addFlags(Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY)))
        assertNull(placeIn(Intent(Intent.ACTION_MAIN)))
        assertFalse(wayTo(phone, "services/xrnloop").filterEquals(wayTo(phone, "services/xrnrule")))
    }

    @Test fun a_tab_kept_from_before_search_moved_comes_back_as_server() {
        assertEquals("server", TabSaver.restore("search"))
        for (kept in listOf("server", "review", "apps", "settings")) assertEquals(kept, TabSaver.restore(kept))
    }
}
