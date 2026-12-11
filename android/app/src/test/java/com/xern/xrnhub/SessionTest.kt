package com.xern.xrnhub

import com.xern.xrnhub.data.Session
import com.xern.xrnhub.data.afterRefusal
import com.xern.xrnhub.data.renewed
import com.xern.xrnhub.data.withDeviceLogin
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SessionTest {
    private val held = Session("https://home.example/xrnhub", "alex", "old", madeAt = 1_000)

    @Test fun a_renewal_replaces_the_session_it_started_from() {
        assertEquals(held.copy(cookie = "new", madeAt = 9_000), renewed(held, held, "new", 9_000))
    }

    @Test fun a_renewal_that_ends_after_signing_out_is_dropped() {
        assertNull(renewed(null, held, "new", 9_000))
    }

    @Test fun a_device_login_takes_the_sessions_place_rather_than_sitting_beside_it() {
        // The cookie the password got opens every sync service; once the device login is sent in its
        // place it was kept, sealed and never renewed, for the rest of its 30 days.
        val next = withDeviceLogin(held, "xrndev_0123abcd_made-up")
        assertEquals("", next.cookie)
        assertEquals("xrndev_0123abcd_made-up", next.token)
        assertEquals(held.address to held.user, next.address to next.user)
    }

    @Test fun a_renewal_that_ends_after_signing_in_again_is_dropped() {
        assertNull(renewed(held.copy(cookie = "typed in since", madeAt = 5_000), held, "new", 9_000))
        assertNull(renewed(held.copy(address = "https://other.example/xrnhub"), held, "new", 9_000))
    }

    @Test fun a_refusal_of_the_old_cookie_leaves_the_session_renewed_since() {
        // The background check renewed the session while the app still asked with the old cookie; the
        // old one's 401 then forgot the new one too, and the phone was signed out for nothing.
        val renewedSince = held.copy(cookie = "new", madeAt = 9_000)
        assertEquals(renewedSince, afterRefusal(renewedSince, held))
        assertEquals(held.copy(token = "xrndev_0123abcd_made-up", cookie = ""), afterRefusal(held.copy(token = "xrndev_0123abcd_made-up", cookie = ""), held))
        // The one refused is still the one held (only its time differs, or nothing): it goes.
        assertNull(afterRefusal(held, held))
        assertNull(afterRefusal(held.copy(madeAt = 5_000), held))
        assertNull(afterRefusal(null, held))
    }
}
