package com.xern.xrnhub

import android.content.pm.PackageInstaller
import com.xern.xrnhub.data.Install
import com.xern.xrnhub.data.KeyboardRelease
import com.xern.xrnhub.data.KeyboardUpdater
import com.xern.xrnhub.data.Tap
import com.xern.xrnhub.data.stillOffered
import com.xern.xrnhub.data.tapDoes
import com.xern.xrnhub.data.tapWords
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class InstallStateTest {
    @After fun idle() {
        KeyboardUpdater.state = Install.Idle
        KeyboardUpdater.putIn = null
    }

    private fun cancelledAt(reached: Install): Install = runBlocking {
        val started = CompletableDeferred<Unit>()
        val job = launch {
            KeyboardUpdater.tracked {
                KeyboardUpdater.state = reached
                started.complete(Unit)
                awaitCancellation()
            }
        }
        started.await()
        job.cancelAndJoin()
        KeyboardUpdater.state
    }

    @Test fun a_download_cancelled_with_its_screen_leaves_the_card_free_to_try_again() {
        // The app swiped away mid-download, its process kept: the card said "Downloading… 40 %" until
        // the process ended, and Install did nothing meanwhile.
        assertEquals(Install.Idle, cancelledAt(Install.Fetching(40)))
        assertEquals(Install.Idle, cancelledAt(Install.Downloading))
        assertEquals(Install.Idle, cancelledAt(Install.Installing))
    }

    @Test fun what_the_installer_said_stays_when_the_screen_goes() {
        assertEquals(Install.Waiting, cancelledAt(Install.Waiting))
        assertEquals(Install.Done, cancelledAt(Install.Done))
    }

    private val offer = KeyboardRelease(28, "0.12.1", "xrnkey-0.12.1.apk", 1_000, "a".repeat(64))

    @Test fun a_keyboard_the_installer_put_in_is_no_longer_offered() {
        // Android 12 on asks only the first time, so an update could go in without the app leaving the
        // front; the card went on offering it, and the Apps tab its dot, until the app next came back.
        assertEquals(offer, stillOffered(offer, KeyboardUpdater.putIn))
        assertTrue(KeyboardUpdater.settled(PackageInstaller.STATUS_SUCCESS, null, 28))
        assertEquals(Install.Done, KeyboardUpdater.state)
        assertNull(stillOffered(offer, KeyboardUpdater.putIn))
        // One published since is offered all the same.
        assertEquals(offer.copy(versionCode = 29), stillOffered(offer.copy(versionCode = 29), KeyboardUpdater.putIn))
    }

    @Test fun an_install_that_didnt_go_in_leaves_the_update_offered() {
        assertFalse(KeyboardUpdater.settled(PackageInstaller.STATUS_FAILURE_ABORTED, null, 28))
        assertEquals("Not confirmed", KeyboardUpdater.state.words)
        assertFalse(KeyboardUpdater.settled(PackageInstaller.STATUS_FAILURE_INCOMPATIBLE, "signatures differ", 28))
        assertEquals("signatures differ", KeyboardUpdater.state.words)
        assertEquals(offer, stillOffered(offer, KeyboardUpdater.putIn))
    }

    @Test fun while_androids_question_waits_a_tap_asks_it_again() {
        // Started from the installer's broadcast after a long download, the question was blocked without
        // a word if the app had gone to the back; the card said "Waiting for you to confirm" and only
        // a new download could ask again.
        assertEquals(Tap.ASK_AGAIN, tapDoes(Install.Waiting, question = true))
        assertEquals("Confirm", tapWords(Install.Waiting, question = true))
        assertEquals(Tap.START, tapDoes(Install.Waiting, question = false))
        assertEquals(Tap.NOTHING, tapDoes(Install.Fetching(40), question = true))
        assertEquals("…", tapWords(Install.Installing, question = false))
        assertEquals("Install", tapWords(Install.Failed("Not confirmed"), question = false))
    }
}
