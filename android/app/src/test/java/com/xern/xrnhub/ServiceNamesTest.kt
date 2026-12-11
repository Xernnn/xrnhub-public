package com.xern.xrnhub

import com.xern.xrnhub.data.FeedRow
import com.xern.xrnhub.data.LOG_PICKS
import com.xern.xrnhub.data.SERVICE_ORDER
import com.xern.xrnhub.data.ServiceList
import com.xern.xrnhub.data.ServiceNames
import com.xern.xrnhub.data.docJson
import com.xern.xrnhub.data.feedLanes
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Which services the Server pages chart and whose logs they pick: the server's list, or the last known. */
class ServiceNamesTest {
    @After fun reset() {
        ServiceList.names = ServiceNames()
    }

    @Test fun every_service_the_monitor_watches_is_charted_and_pickable_before_the_server_says() {
        for (name in listOf("xrnimg", "xrnnote", "xrnmail", "xrnmark")) {
            assertTrue(name, name in SERVICE_ORDER)
            assertTrue(name, name in LOG_PICKS)
        }
        assertTrue("ssh" in LOG_PICKS)
        // xrnwal and xrnfit stay far apart in the stacks, for red-green colour blindness.
        assertTrue(SERVICE_ORDER.indexOf("xrnfit") - SERVICE_ORDER.indexOf("xrnwal") > 3)
    }

    @Test fun the_servers_answer_replaces_the_lists_and_a_new_service_shows_by_itself() {
        val answer = docJson.decodeFromString(
            ServiceNames.serializer(),
            """{"charts":["xrnloop","xrnhub","calendar","xrnfit","xrnmoni"],"logs":["calendar","xrnhub","xrnfit","xrnmoni","ssh"],"more":1}""",
        )
        ServiceList.take(answer)
        assertEquals(listOf("xrnloop", "xrnhub", "calendar", "xrnfit", "xrnmoni"), SERVICE_ORDER)
        assertEquals(listOf("calendar", "xrnhub", "xrnfit", "xrnmoni", "ssh"), LOG_PICKS)
        val feed = listOf(FeedRow(at = 1000.0, service = "xrnmoni"), FeedRow(at = 1000.0, service = "xrnloop"))
        assertEquals(listOf("xrnloop", "xrnmoni"), feedLanes(feed, 2000.0, withTimers = true).map { it.name })
    }

    @Test fun an_empty_answer_keeps_what_is_known() {
        ServiceList.take(ServiceNames(charts = emptyList(), logs = emptyList()))
        assertTrue("xrnimg" in SERVICE_ORDER)
    }
}
