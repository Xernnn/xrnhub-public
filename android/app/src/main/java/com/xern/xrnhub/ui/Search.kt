package com.xern.xrnhub.ui

import android.view.inputmethod.EditorInfo
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.union
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.InterceptPlatformTextInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.PlatformTextInputMethodRequest
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import com.xern.xrnhub.R
import com.xern.xrnhub.data.DeviceSearch
import com.xern.xrnhub.data.Find
import com.xern.xrnhub.data.Findings
import com.xern.xrnhub.data.GROUP_MOST
import com.xern.xrnhub.data.GROUP_SHOWS
import com.xern.xrnhub.data.HubProblem
import com.xern.xrnhub.data.Opener
import com.xern.xrnhub.data.Opens
import com.xern.xrnhub.data.SearchResult
import com.xern.xrnhub.data.Searching
import com.xern.xrnhub.data.Unreachable
import com.xern.xrnhub.data.best
import com.xern.xrnhub.data.more
import com.xern.xrnhub.data.searchable
import com.xern.xrnhub.data.sourceNames
import com.xern.xrnhub.data.targetOf
import com.xern.xrnhub.data.withDevice
import java.time.LocalDate
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.SerializationException

private const val WAIT_MS = 150L // without a key, before it's searched for
private const val AGAIN_MS = 1000L // while the hub is still reading something
private const val AGAIN_TIMES = 20

/**
 * One box over every app's data (docs/search.md): the hub's answer, with this phone's own mail and notes
 * among it. What's typed and found is in [held] alone, and goes when the page closes: nothing of it is
 * cached, or put in the app's saved state.
 */
@Composable
internal fun SearchPage(held: Searching, close: () -> Unit) {
    val model = LocalModel.current
    val context = LocalContext.current
    val device = remember(context) { DeviceSearch(context.applicationContext) }
    val opener = remember(context) { Opener(context) }
    val scope = rememberCoroutineScope()
    val typed = held.typed
    // The keyboard comes up for a new search, not over what one found when the screen is made again.
    val fresh = remember(held) { held.typed.isEmpty() }
    // Apps come and go while this is open: a row is dimmed by what's installed now.
    val resumes = rememberResumes()

    LaunchedEffect(typed) {
        if (!searchable(typed)) {
            held.found = null
            return@LaunchedEffect
        }
        delay(WAIT_MS)
        // The last search's results stay until this one's first are in, then go together.
        fun put(change: (Findings) -> Findings) {
            held.found = change(held.found?.takeIf { it.typed == typed } ?: Findings(typed))
        }
        launch {
            val mine = device.search(typed)
            put { it.copy(device = mine) }
        }
        for (again in 0..AGAIN_TIMES) {
            val answer = try {
                model.search(typed)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                put { it.copy(hub = null, failed = searchFailed(e)) }
                break
            }
            // A group already shown whole stays whole.
            put { f -> f.copy(hub = answer.copy(groups = answer.groups.map { g -> f.hub?.groups?.firstOrNull { it.source == g.source && it.source in f.whole } ?: g }), failed = null) }
            if (answer.ready) break
            delay(AGAIN_MS)
        }
    }

    SearchContent(
        typed, { held.typed = it }, held.found, close,
        opens = remember(resumes, model.address) { { o: Opens? -> opener.opens(targetOf(o, model.address)) } },
        open = { o -> targetOf(o, model.address)?.let(opener::open) },
        showRest = { source ->
            val mine = held.found
            if (mine != null && mine.device.orEmpty().any { it.source == source }) {
                held.found = mine.copy(whole = mine.whole + source)
            } else if (mine != null) {
                scope.launch {
                    val rest = try {
                        model.search(mine.typed, source, GROUP_MOST).groups.firstOrNull { it.source == source }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (_: Exception) {
                        null
                    } ?: return@launch
                    held.found = held.found?.takeIf { it.typed == mine.typed }?.let { f ->
                        f.copy(hub = f.hub?.let { h -> h.copy(groups = h.groups.map { if (it.source == source) rest else it }) }, whole = f.whole + source)
                    } ?: held.found
                }
            }
        },
        focus = fresh,
    )
}

/** Why there's nothing from the hub: "Offline", or what it said. */
internal fun searchFailed(e: Exception): String = when (e) {
    is Unreachable -> "Offline"
    is HubProblem -> e.message.orEmpty()
    is SerializationException -> "Unreadable answer"
    else -> "Offline"
}

@Composable
internal fun SearchContent(
    typed: String, onTyped: (String) -> Unit, found: Findings?, close: () -> Unit, opens: (Opens?) -> Boolean, open: (Opens) -> Unit,
    showRest: (String) -> Unit, focus: Boolean,
) {
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().statusBarsPadding().padding(start = 4.dp, end = 16.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(close) { Icon(painterResource(R.drawable.ic_back), "Back", tint = colors.text) }
            SearchBox(typed, onTyped, focus, Modifier.weight(1f))
        }
        if (found == null) return@Column
        val doc = remember(found.hub, found.device) { withDevice(found.hub, found.device.orEmpty()) }
        val top = remember(doc) { doc.best() }
        val groups = doc.groups.filter { sourceNames(it.source) != null }
        val query = remember(found.typed) { Find.parse(found.typed, LocalDate.now()) }
        // Above the keyboard, and the phone's own bar without it.
        val below = WindowInsets.ime.union(WindowInsets.navigationBars).asPaddingValues().calculateBottomPadding()
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 20.dp + below),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            // Over this phone's own results, so it's seen with the keyboard up.
            val says = found.failed ?: "No results".takeIf { found.hub?.ready == true && found.device != null && groups.isEmpty() }
            if (says != null) item("says") { Empty(says, Modifier.padding(horizontal = 14.dp)) }
            if (top.isNotEmpty()) {
                item("top") {
                    SearchCard {
                        GroupHead("Top")
                        top.forEach { ResultRow(it, query, opens, open, withTile = true) }
                    }
                }
            }
            items(groups, { it.source }) { group ->
                val (app, name) = sourceNames(group.source)!!
                val shown = if (group.source in found.whole) group.results else group.results.take(GROUP_SHOWS)
                SearchCard {
                    GroupHead(name, app, group.count)
                    shown.forEach { ResultRow(it, query, opens, open, withTile = false) }
                    val more = group.more(shown.size)
                    if (more > 0) {
                        Text(
                            "+$more", Modifier.fillMaxWidth().clickable { showRest(group.source) }.padding(horizontal = 14.dp, vertical = 9.dp),
                            style = Type.label, color = colors.muted,
                        )
                    }
                }
            }
            if (doc.jump.any(opens)) {
                item("jump") {
                    SearchCard { doc.jump.filter(opens).forEach { JumpRow(it) { open(it) } } }
                }
            }
        }
    }
}

@OptIn(ExperimentalComposeUiApi::class)
@Composable
private fun SearchBox(typed: String, onTyped: (String) -> Unit, focus: Boolean, modifier: Modifier) {
    val focused = remember { FocusRequester() }
    val keyboard = LocalSoftwareKeyboardController.current
    if (focus) {
        LaunchedEffect(Unit) {
            focused.requestFocus()
            keyboard?.show()
        }
    }
    Row(
        modifier.clip(RoundedCornerShape(14.dp)).background(colors.surface).padding(start = 12.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(painterResource(R.drawable.ic_search), null, Modifier.size(20.dp), tint = colors.muted)
        Spacer(Modifier.width(10.dp))
        Box(Modifier.weight(1f).padding(vertical = 13.dp)) {
            if (typed.isEmpty()) Text("Search", style = Type.body, color = colors.muted)
            // The keyboard is asked not to learn from what's typed here, as a private window asks it.
            InterceptPlatformTextInput({ request, next ->
                next.startInputMethod(PlatformTextInputMethodRequest { info ->
                    request.createInputConnection(info).also { info.imeOptions = info.imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING }
                })
            }) {
                BasicTextField(
                    typed, onTyped, Modifier.fillMaxWidth().focusRequester(focused).semantics { contentDescription = "Search" },
                    textStyle = Type.body.copy(color = colors.text), singleLine = true, cursorBrush = SolidColor(colors.text),
                    keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { keyboard?.hide() }),
                )
            }
        }
        if (typed.isEmpty()) {
            Spacer(Modifier.size(40.dp))
        } else {
            Box(Modifier.size(40.dp).clip(CircleShape).clickable { onTyped("") }, Alignment.Center) {
                Icon(painterResource(R.drawable.ic_clear), "Clear", Modifier.size(18.dp), tint = colors.muted)
            }
        }
    }
}

/** A card whose rows run to its edges, so a press lights the whole of one. */
@Composable
private fun SearchCard(rows: @Composable () -> Unit) {
    Column(Modifier.fillMaxWidth().clip(CARD_SHAPE).background(colors.surface).padding(vertical = 6.dp)) { rows() }
}

@Composable
private fun GroupHead(name: String, app: String? = null, count: Int? = null) {
    Row(Modifier.fillMaxWidth().padding(start = 14.dp, end = 14.dp, top = 6.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        if (app != null) {
            Logo(app, 20.dp)
            Spacer(Modifier.width(8.dp))
        }
        Text(name, Modifier.weight(1f).semantics { heading() }, style = Type.cardTitle, color = colors.text)
        if (count != null) Text(com.xern.xrnhub.data.count(count.toDouble()), style = Type.small, color = colors.muted)
    }
}

/** One result; dimmed when nothing on this phone opens it. */
@Composable
private fun ResultRow(result: SearchResult, query: Find.Query, opens: (Opens?) -> Boolean, open: (Opens) -> Unit, withTile: Boolean) {
    val can = remember(result.open, opens) { opens(result.open) }
    Row(
        Modifier.fillMaxWidth().then(if (can) Modifier.clickable { open(result.open!!) } else Modifier.alpha(0.45f)).padding(horizontal = 14.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (withTile) {
            Logo(sourceNames(result.source)!!.first, 26.dp)
            Spacer(Modifier.width(10.dp))
        }
        Column(Modifier.weight(1f)) {
            Text(marked(result.title, result.marks), style = Type.body, color = colors.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (result.sub.isNotEmpty()) Text(result.sub, style = Type.small, color = colors.muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (result.snippet.isNotEmpty()) {
                Text(marked(result.snippet, remember(result.snippet, query) { Find.marks(result.snippet, query) }), style = Type.small, color = colors.muted, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        result.figure?.let {
            Spacer(Modifier.width(10.dp))
            Text(it, style = Type.number, color = colors.text, maxLines = 1)
        }
    }
}

/** An app whose own search takes it further. */
@Composable
private fun JumpRow(jump: Opens, open: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = open).padding(horizontal = 14.dp, vertical = 8.dp).semantics { contentDescription = "${jump.app}: ${jump.q}" },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Logo(jump.app, 26.dp)
        Spacer(Modifier.width(10.dp))
        Text(jump.q.orEmpty(), Modifier.weight(1f), style = Type.body, color = colors.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Icon(painterResource(R.drawable.ic_search), null, Modifier.size(18.dp), tint = colors.muted)
    }
}

/** [text] with [marks] bold; spans that don't fit it are left out. */
internal fun marked(text: String, marks: List<List<Int>>): AnnotatedString = buildAnnotatedString {
    var at = 0
    for (span in marks) {
        val (start, end) = span.takeIf { it.size == 2 } ?: continue
        if (start < at || end <= start || end > text.length) continue
        append(text, at, start)
        withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(text, start, end) }
        at = end
    }
    append(text, at, text.length)
}
