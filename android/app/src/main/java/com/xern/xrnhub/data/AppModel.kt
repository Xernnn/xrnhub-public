package com.xern.xrnhub.data

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.xern.xrnhub.BuildConfig
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

private const val RING_STALE_MS = 2 * 60_000L
private const val KEYBOARD_LOOK_MS = 10 * 60_000L // how often coming to the front asks for a new keyboard
private const val WORDS_EVERY_MS = 30 * 60_000L // and syncs its words

/** The sign-in, the live numbers, and the last copy of each page for showing at once. */
class AppModel(app: Application) : AndroidViewModel(app) {
    private val store = SessionStore(app)
    private val pages = PageCache()

    var session by mutableStateOf(store.load())
        private set
    var now by mutableStateOf<NowDoc?>(null)
        private set
    var ring by mutableStateOf(emptyList<Point>())
        private set
    var misses by mutableIntStateOf(0)
        private set
    var ownerOnly by mutableStateOf(false)
        private set

    /** What a refusal of the Server pages says: owner only, or a device login that doesn't reach the hub. */
    var refusedWords by mutableStateOf("Owner only")
        private set

    /** Why the sign-in page is back, when the hub ended the sign-in: "Sign in again". */
    var notice by mutableStateOf<String?>(null)
        private set

    /**
     * Search, over the page it was opened on; null while it's closed. Held here, so a turn to dark while a
     * result is open in its app leaves it as it was, and never in the app's saved state, which Android writes down.
     */
    var searching by mutableStateOf<Searching?>(null)
        private set

    /** xrnkey's release the hub holds, when it's newer than the keyboard on this phone as last read. */
    var keyboardUpdate by mutableStateOf<KeyboardRelease?>(null)
        private set

    /** The update to offer: [keyboardUpdate], unless the installer has put it in since. */
    val keyboardOffer: KeyboardRelease? get() = stillOffered(keyboardUpdate, KeyboardUpdater.putIn)

    var wordsSync by mutableStateOf(KeyboardWords(app).status())
        private set
    /** The same for xrnpi, the piano, and its recordings' sync. */
    var pianoUpdate by mutableStateOf<KeyboardRelease?>(null)
        private set
    val pianoOffer: KeyboardRelease? get() = stillOffered(pianoUpdate, PianoUpdater.putIn)
    var takesSync by mutableStateOf(PianoTakes(app).status())
        private set
    private var pianoRelease: KeyboardRelease? = null
    private var keyboardRelease: KeyboardRelease? = null
    private var keyboardLookedAt = 0L
    private var namesAsked = false
    private var clockGapMs = 0L

    val address: String get() = store.lastAddress ?: BuildConfig.DEFAULT_ADDRESS
    val user: String get() = store.lastUser ?: BuildConfig.DEFAULT_USER

    private val hub: Hub? get() = session?.hub()

    /** The server's clock, as of its last answer: what the monitor's sample times are measured by. */
    fun serverNow(): Long = System.currentTimeMillis() + clockGapMs

    init {
        if (session != null) Watch.start(app)
        renewIfOld()
        // The piano may have been too old to give its recordings until this very update: don't wait for the next opening.
        viewModelScope.launch {
            snapshotFlow { PianoUpdater.putIn }.filterNotNull().collect { hub?.let { takesSync = PianoTakes(app).syncIfDue(it, 0) } }
        }
    }

    private fun renewIfOld() {
        val held = session ?: return
        if (!held.isOld(System.currentTimeMillis())) return
        viewModelScope.launch {
            // A failed renewal changes nothing: the session holds until it really expires.
            runCatching { withContext(Dispatchers.IO) { held.hub().renew() } }
                .onSuccess { cookie -> store.renew(held, cookie, System.currentTimeMillis())?.let { session = it } }
        }
    }

    /** A new sign-in: what the old one was refused no longer holds, and the server checks start again. */
    private fun keep(next: Session) {
        store.save(next)
        session = next
        ownerOnly = false
        refusedWords = "Owner only"
        Watch.start(getApplication())
    }

    /**
     * The hub refused [held] (a 401). The phone signs out, unless the background check kept a newer
     * session meanwhile: then that's the one asked with from now on, and this returns true.
     */
    private fun refused(held: Session, e: SignedOut): Boolean {
        val kept = store.forgetRefused(held)
        if (kept != null) {
            session = kept
            return true
        }
        forget()
        notice = e.message
        return false
    }

    /** Null when signed in, otherwise what to tell the person. A device login works in place of the password. */
    suspend fun signIn(address: String, user: String, password: String): String? {
        val where = normalAddress(address, BuildConfig.DEBUG) ?: return "That isn't an https address"
        val name = user.trim()
        return try {
            val token = deviceLogin(password)
            if (token != null) {
                withContext(Dispatchers.IO) { checkDeviceLogin(where, token) }
                keep(Session(where, name, "", System.currentTimeMillis(), token))
            } else {
                val cookie = withContext(Dispatchers.IO) { askForSession(where, name, password) }
                keep(Session(where, name, cookie, System.currentTimeMillis()))
            }
            notice = null
            Watch.start(getApplication())
            null
        } catch (_: TooSoon) {
            "Too many wrong passwords. Try again in 15 minutes."
        } catch (e: HubProblem) {
            e.message
        }
    }

    /**
     * A device login pasted in Settings: checked with the hub, then kept sealed and sent in place of
     * the session. Null when it's kept, otherwise what to say.
     */
    suspend fun setDeviceLogin(text: String): String? {
        val held = session ?: return "Sign in again"
        val token = deviceLogin(text) ?: return "Not a device login"
        return try {
            withContext(Dispatchers.IO) { checkDeviceLogin(held.address, token) }
            keep(withDeviceLogin(held, token))
            // The session it replaces ends on the server too, as signing out ends it; not waited for.
            if (held.cookie.isNotEmpty()) {
                viewModelScope.launch(Dispatchers.IO) { val _ = runCatching { Hub(held.address, held.cookie).endSession() } }
            }
            null
        } catch (e: HubProblem) {
            e.message
        }
    }

    /** Back to the password: the device login replaced the session, so that's signing in again. */
    fun removeDeviceLogin() {
        val held = session ?: return
        if (held.cookie.isEmpty()) forget() else keep(held.copy(token = null))
    }

    /** Ends the session on the server as well as here; without the server it still ends here. */
    fun signOut() {
        session?.takeIf { it.cookie.isNotEmpty() }?.let { held ->
            // Started before the cookie is forgotten, and not waited for. A device login is ended on the server, by xrn-device.
            viewModelScope.launch(Dispatchers.IO) { val _ = runCatching { Hub(held.address, held.cookie).endSession() } }
        }
        forget()
    }

    /** The server has ended the session already, or is being told to. */
    private fun forget() {
        Watch.stop(getApplication())
        store.forgetCookie()
        session = null
        now = null
        ring = emptyList()
        misses = 0
        ownerOnly = false
        refusedWords = "Owner only"
        keyboardUpdate = null
        keyboardRelease = null
        pianoUpdate = null
        pianoRelease = null
        keyboardLookedAt = 0L
        namesAsked = false
        pages.clear()
        closeSearch()
    }

    /** Where a tapped alert asked to go, until the app is there: signed out, that is after signing in. */
    var going by mutableStateOf<Place?>(null)
        private set

    fun goTo(place: Place) {
        going = place
    }

    fun arrived() {
        going = null
    }

    fun openSearch() {
        searching = Searching()
    }

    fun closeSearch() {
        searching = null
    }

    @Suppress("UNCHECKED_CAST")
    fun <T : Any> cached(path: String): T? = pages[path] as T?

    /** One answer of the hub's, kept nowhere. */
    private suspend fun <T : Any> ask(path: String, serializer: KSerializer<T>): T {
        val held = session ?: throw SignedOut()
        val asking = held.hub()
        try {
            val doc = withContext(Dispatchers.IO) { docJson.decodeFromString(serializer, asking.get(path)) }
            asking.clockGapMs?.let { clockGapMs = it }
            return doc
        } catch (e: SignedOut) {
            // Refused: asked again once with a session kept since, else nothing more until the login is entered again.
            if (refused(held, e)) return ask(path, serializer)
            throw e
        }
    }

    /**
     * The hub's answer for Search. Unlike a page's it isn't put in [pages]: what was searched for, and
     * what was found, go when it closes.
     */
    suspend fun search(typed: String, source: String? = null, limit: Int? = null): SearchAnswer =
        ask(searchPath(typed, source, limit), SearchAnswer.serializer())

    suspend fun <T : Any> fetch(path: String, serializer: KSerializer<T>): T {
        try {
            return ask(path, serializer).also { pages[path] = it }
        } catch (e: NotOwner) {
            ownerOnly = true
            refusedWords = e.message.orEmpty()
            throw e
        }
    }

    /** Which services the Server pages show, as the server says; asked once a session, kept if it fails. */
    fun lookAtServiceNames() {
        if (namesAsked || session == null) return
        namesAsked = true
        viewModelScope.launch {
            try {
                ServiceList.take(fetch("api/server/names", ServiceNames.serializer()))
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                namesAsked = false // an older server (404) or no network: the list held stays, and the next visit asks
            }
        }
    }

    /** One look at the phone. Reading it is what makes it sample every few seconds. */
    suspend fun poll(feed: Boolean) {
        val newest = ring.lastOrNull()?.at
        // After a while away, the server's minute rows fill the charts better than the old ring.
        val fresh = newest == null || serverNow() - newest > RING_STALE_MS
        val since = if (fresh) 0 else newest
        try {
            val doc = fetch("api/server/now?since=$since${if (feed) "&feed=1" else ""}", NowDoc.serializer())
            now = doc
            misses = 0
            ring = merged(ring, doc.samples, fresh)
        } catch (e: CancellationException) {
            throw e
        } catch (_: NotOwner) {
            // Said on the page instead.
        } catch (_: SignedOut) {
            // Back to the sign-in page.
        } catch (_: Exception) {
            misses += 1
        }
    }

    /**
     * The app came to the front: whether the hub has a newer keyboard (asked at most every
     * [KEYBOARD_LOOK_MS]; what's installed is read every time, so an update just made shows at once),
     * and the keyboard's words if they're due a sync. The piano's update and recordings, the same.
     */
    fun lookAtKeyboard() {
        val app = getApplication<Application>()
        val asking = hub ?: return
        val now = System.currentTimeMillis()
        val look = now - keyboardLookedAt >= KEYBOARD_LOOK_MS
        if (look) keyboardLookedAt = now
        viewModelScope.launch {
            if (look) {
                runCatching { withContext(Dispatchers.IO) { KeyboardUpdater.latest(asking) } }
                    .onSuccess { keyboardRelease = it }
                runCatching { withContext(Dispatchers.IO) { PianoUpdater.latest(asking) } }
                    .onSuccess { pianoRelease = it }
            }
            val installed = withContext(Dispatchers.IO) { KeyboardUpdater.installedCode(app) }
            keyboardUpdate = keyboardUpdate(keyboardRelease, installed)
            if (keyboardUpdate == null && KeyboardUpdater.state !is Install.Waiting) KeyboardUpdater.state = Install.Idle
            pianoUpdate = keyboardUpdate(pianoRelease, withContext(Dispatchers.IO) { PianoUpdater.installedCode(app) })
            if (pianoUpdate == null && PianoUpdater.state !is Install.Waiting) PianoUpdater.state = Install.Idle
            wordsSync = KeyboardWords(app).syncIfDue(asking, WORDS_EVERY_MS)
            takesSync = PianoTakes(app).syncIfDue(asking, WORDS_EVERY_MS)
        }
    }

    /** A paused words sync, lifted on the Apps page: the hub's words back, or the deletions everywhere. */
    fun liftWords(lift: WordsLift) {
        val asking = hub ?: return
        viewModelScope.launch { wordsSync = KeyboardWords(getApplication()).sync(asking, lift = lift) }
    }

    /** The Apps page's Install: download, check and hand the keyboard to Android's installer. */
    fun installKeyboard() {
        val release = keyboardOffer ?: return
        val asking = hub ?: return
        if (tapDoes(KeyboardUpdater.state, KeyboardUpdater.question != null) == Tap.NOTHING) return
        viewModelScope.launch { KeyboardUpdater.install(getApplication(), asking, release) }
    }

    fun installPiano() {
        val release = pianoOffer ?: return
        val asking = hub ?: return
        if (tapDoes(PianoUpdater.state, PianoUpdater.question != null) == Tap.NOTHING) return
        viewModelScope.launch { PianoUpdater.install(getApplication(), asking, release) }
    }

    /** What to show once it's done. */
    suspend fun restart(name: String): String {
        val held = session ?: return "Signed out"
        val asking = held.hub()
        val body = buildJsonObject { put("service", name) }.toString()
        return try {
            restartWords(name, withContext(Dispatchers.IO) { asking.post("api/server/restart", body) })
        } catch (_: TooSoon) {
            "Restarted a moment ago"
        } catch (e: SignedOut) {
            if (refused(held, e)) restart(name) else e.message.orEmpty()
        } catch (e: HubProblem) {
            e.message.orEmpty()
        }
    }
}
