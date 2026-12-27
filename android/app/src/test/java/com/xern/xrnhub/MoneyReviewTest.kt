package com.xern.xrnhub

import com.xern.xrnhub.data.MoneyPeriod
import com.xern.xrnhub.data.MoneyReview
import com.xern.xrnhub.data.Target
import com.xern.xrnhub.data.money
import com.xern.xrnhub.data.moneyChange
import com.xern.xrnhub.data.signedMoney
import com.xern.xrnhub.data.walletTarget
import java.util.Locale
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** Review's money section on the phone: its figures, and where a tap on one opens xrnwal. */
class MoneyReviewTest {
    private val before = Locale.getDefault()

    @Before fun australian() = Locale.setDefault(Locale.forLanguageTag("en-AU"))

    @After fun back() = Locale.setDefault(before)

    @Test fun a_bill_and_a_person_open_at_themselves_in_xrnwal() {
        assertEquals(Target("com.xern.xrnwal", "xrnwal://bill/3384576000000"), walletTarget("#/bill/3384576000000"))
        assertEquals(Target("com.xern.xrnwal", "xrnwal://account/3018700800001"), walletTarget("#/accounts/3018700800001"))
    }

    @Test fun anything_else_opens_xrnwal_at_its_start() {
        val start = Target("com.xern.xrnwal", "xrnwal://home")
        for (open in listOf("#/filter/type=0/from=2026-11-01/to=2026-11-30", "#/budget", "#/accounts", "#/subscriptions", null, "",
            "#/bill/12; rm", "#/bill/", "#/bill/12345678901234567890", "javascript:alert(1)", "#/bill/1/../../x")) {
            assertEquals(open, start, walletTarget(open))
        }
    }

    @Test fun amounts_are_whole_units_from_a_thousand_up_in_the_wallets_currency() {
        assertEquals("$12.50", money(1250, "AUD"))
        assertEquals("$1,850", money(185_000, "AUD"))
        assertTrue(money(1250, "USD").let { it.endsWith("12.50") && it != money(1250, "AUD") }) // "USD", "US$": as the phone's locale says it
        assertEquals("$0.00", money(0, "not a code"))
        assertEquals("−$23.50", money(-2350, "AUD"))
        assertEquals("−$2,350", money(-235_000, "AUD"))
        assertEquals("+$30.00", signedMoney(3000, "AUD"))
        assertEquals("−$26.00", signedMoney(-2600, "AUD"))
        assertEquals("±0", signedMoney(0, "AUD"))
        assertEquals("▲ $3.00", moneyChange(203_899, 203_599, "AUD"))
        assertEquals("▼ $790.96", moneyChange(265_828, 344_924, "AUD"))
        assertEquals("±0", moneyChange(5, 5, "AUD"))
    }

    @Test fun left_is_the_budget_less_what_counted_against_it() {
        assertEquals(126_101L, MoneyPeriod(budgetCents = 150_000, budgetSpentCents = 23_899, spentCents = 203_899).leftCents)
        assertEquals(-1_000L, MoneyPeriod(budgetCents = 10_000, budgetSpentCents = 11_000).leftCents)
        assertNull(MoneyPeriod(budgetSpentCents = 11_000).leftCents)
    }

    @Test fun the_switch_falls_back_to_the_month() {
        val month = MoneyPeriod(kind = "month")
        val year = MoneyPeriod(kind = "year")
        val fy = MoneyPeriod(kind = "financialYear")
        val review = MoneyReview(month = month, year = year, financialYear = fy)
        assertEquals(year, review.period("year"))
        assertEquals(fy, review.period("financialYear"))
        assertEquals(month, review.period("month"))
        assertEquals(month, review.period("week"))
    }
}
