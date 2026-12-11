package com.xern.xrnhub

import android.os.Bundle
import android.os.Parcel
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.runtime.saveable.rememberSaveable
import com.xern.xrnhub.data.Opens
import com.xern.xrnhub.data.SearchAnswer
import com.xern.xrnhub.data.SearchGroup
import com.xern.xrnhub.data.SearchResult
import com.xern.xrnhub.data.Unreachable
import com.xern.xrnhub.ui.Findings
import com.xern.xrnhub.ui.HubTheme
import com.xern.xrnhub.ui.SearchContent
import com.xern.xrnhub.ui.searchFailed
import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowLooper

/** The Search tab keeps what's typed and found to itself. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class, qualifiers = "w393dp-h873dp-xxhdpi")
class SearchPageTest {
    /** A bundle as it's written down, its text readable. */
    private fun written(state: Bundle): String {
        val parcel = Parcel.obtain()
        try {
            parcel.writeBundle(state)
            val bytes = parcel.marshall()
            return String(bytes, Charsets.UTF_16LE) + String(bytes, Charsets.UTF_8)
        } finally {
            parcel.recycle()
        }
    }

    // Android writes an activity's saved state where it keeps its own, for a process that ends.
    @Test fun nothing_typed_or_found_is_in_the_saved_state() {
        val rows = (1..40).map { SearchResult("money", "bill-$it", "Dentist $it", "Health", score = 900, open = Opens("xrnwal", "bill", id = "$it")) }
        val found = Findings("dentist", SearchAnswer(groups = listOf(SearchGroup("money", 40, rows))), emptyList(), whole = setOf("money"))
        val controller = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        controller.get().setContent {
            val _ = rememberSaveable { "kept on purpose" }
            HubTheme { SearchContent("dentist", {}, found, opens = { true }, open = {}, showRest = {}) }
        }
        ShadowLooper.idleMainLooper()
        val saved = written(Bundle().also(controller::saveInstanceState)).lowercase()
        assertTrue("what is saved shows here", "kept on purpose" in saved)
        for (word in listOf("dentist", "bill-1", "health")) assertFalse(word, word in saved)
        // And the page around it, which holds what's typed.
        assertFalse("rememberSaveable" in File("src/main/java/com/xern/xrnhub/ui/Search.kt").readText())
    }

    @Test fun the_search_is_asked_past_the_page_cache() {
        val model = File("src/main/java/com/xern/xrnhub/data/AppModel.kt").readText()
        val search = model.substringAfter("suspend fun search(").substringBefore("suspend fun <T : Any> fetch(")
        assertTrue(search, "ask(searchPath(" in search && "pages" !in search)
        val ask = model.substringAfter("private suspend fun <T : Any> ask(").substringBefore("\n    }\n\n")
        assertFalse(ask, "pages[" in ask)
    }

    @Test fun a_hub_out_of_reach_says_offline() {
        assertEquals("Offline", searchFailed(Unreachable()))
        assertEquals("Unreadable answer", searchFailed(kotlinx.serialization.SerializationException("dentist")))
    }
}
