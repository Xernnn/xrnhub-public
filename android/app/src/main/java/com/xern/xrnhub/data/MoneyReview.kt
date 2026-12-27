package com.xern.xrnhub.data

import java.text.NumberFormat
import java.util.Currency
import kotlin.math.abs
import kotlinx.serialization.Serializable

/**
 * Review's money section, as the hub works it out from xrnwal's copy (server/hublib/moneyreview.py):
 * the month so far, the calendar year and the financial year, each against the one before, with what
 * subscriptions cost and what people owe. Amounts are whole cents in [currency]; your own part of a
 * shared bill only. Each `open` is a route of the wallet's laptop page (`#/bill/<id>`, `#/filter/...`).
 */
@Serializable
data class MoneyReview(
    val currency: String = "AUD",
    val fyStartMonth: Int = 7,
    val month: MoneyPeriod? = null,
    val year: MoneyPeriod? = null,
    val financialYear: MoneyPeriod? = null,
    val subscriptions: Subscriptions = Subscriptions(),
    val people: Owing = Owing(),
) {
    fun period(kind: String): MoneyPeriod? = when (kind) {
        "year" -> year
        "financialYear" -> financialYear
        else -> month
    }
}

@Serializable
data class MoneyPeriod(
    val kind: String = "",
    val label: String = "",
    val first: String = "",
    val last: String = "",
    val spentCents: Long = 0,
    /** Of what was spent, what counted against the budget, and what was left out of it. */
    val budgetSpentCents: Long = 0,
    val outsideCents: Long = 0,
    val earnedCents: Long = 0,
    /** None set: 0. A month's has what carried over in it; a year's is twelve months'. */
    val budgetCents: Long = 0,
    val savingsRate: Double? = null,
    val previous: PeriodBefore? = null,
    /** The same month a year before: months only. */
    val lastYear: PeriodBefore? = null,
    /** Days of it that have ended, and how many of those had no spending. */
    val days: Int = 0,
    val noSpendDays: Int = 0,
    val netWorth: WorthChange? = null,
    val open: PeriodLinks = PeriodLinks(),
    val categories: List<CategoryMove> = emptyList(),
    val up: List<CategoryMove> = emptyList(),
    val down: List<CategoryMove> = emptyList(),
    val largest: List<LargeBill> = emptyList(),
    /** A year's months, and where most went: years only. */
    val months: List<MonthSpend> = emptyList(),
    val shops: List<Shop> = emptyList(),
) {
    /** Left of the budget, below zero when over it; null with no budget. */
    val leftCents: Long? get() = budgetCents.takeIf { it > 0 }?.let { it - budgetSpentCents }
}

@Serializable
data class PeriodBefore(val label: String = "", val first: String = "", val last: String = "", val spentCents: Long = 0, val earnedCents: Long = 0)

@Serializable
data class PeriodLinks(
    val spent: String? = null,
    val earned: String? = null,
    val budget: String? = null,
    val noSpend: String? = null,
    val savings: String? = null,
    val netWorth: String? = null,
)

@Serializable
data class CategoryMove(
    val id: Long? = null,
    val name: String = "",
    val cents: Long = 0,
    val beforeCents: Long = 0,
    val changeCents: Long = 0,
    val share: Double = 0.0,
    val open: String? = null,
)

@Serializable
data class LargeBill(val id: Long = 0, val title: String = "", val category: String = "", val day: String = "", val cents: Long = 0, val open: String? = null)

/** A month not yet begun has nulls. */
@Serializable
data class MonthSpend(
    val first: String = "",
    val last: String = "",
    val spentCents: Long? = null,
    val budgetSpentCents: Long? = null,
    val outsideCents: Long? = null,
    val earnedCents: Long? = null,
    val open: String? = null,
)

@Serializable
data class Shop(val name: String = "", val cents: Long = 0, val count: Int = 0, val open: String? = null)

@Serializable
data class WorthChange(
    val startDay: String = "",
    val endDay: String = "",
    val startCents: Long = 0,
    val endCents: Long = 0,
    val changeCents: Long = 0,
    /** Only kinds with something in them: accounts, people, shares, crypto, super, property, vehicle, other. */
    val byKind: List<KindWorth> = emptyList(),
)

@Serializable
data class KindWorth(val kind: String = "", val startCents: Long = 0, val endCents: Long = 0)

@Serializable
data class Subscriptions(
    val count: Int = 0,
    val yearCents: Long = 0,
    val monthCents: Long = 0,
    val open: String? = null,
    val items: List<SubscriptionCost> = emptyList(),
)

@Serializable
data class SubscriptionCost(val id: Long = 0, val name: String = "", val cadence: String = "", val lastCents: Long = 0, val yearCents: Long = 0)

/** People's balances: above zero they owe you, below zero you owe them. */
@Serializable
data class Owing(val toYouCents: Long = 0, val byYouCents: Long = 0, val items: List<PersonOwing> = emptyList())

@Serializable
data class PersonOwing(val id: Long = 0, val name: String = "", val cents: Long = 0, val open: String? = null)

val WORTH_KIND_NAMES = mapOf(
    "accounts" to "Accounts", "people" to "People", "shares" to "Shares", "crypto" to "Crypto", "super" to "Super",
    "property" to "Property", "vehicle" to "Vehicles", "other" to "Other",
)

/** Whole units from a thousand up, as the Spending card's figures, and a true minus; a code the phone doesn't know is shown in the locale's own currency. */
fun money(cents: Long, currency: String): String {
    val format = NumberFormat.getCurrencyInstance()
    runCatching { format.currency = Currency.getInstance(currency) }
    format.maximumFractionDigits = if (abs(cents) >= 100_000) 0 else 2
    val shown = format.format(abs(cents) / 100.0)
    return if (cents < 0) "−$shown" else shown
}

/** A change with its sign: "+$5.00", "−$2.40", "±0". */
fun signedMoney(cents: Long, currency: String): String = when {
    cents > 0 -> "+${money(cents, currency)}"
    cents < 0 -> "−${money(-cents, currency)}"
    else -> "±0"
}

/** Up or down from the period before, as the other cards' tiles say it. */
fun moneyChange(now: Long, before: Long, currency: String): String {
    val gap = now - before
    return if (gap == 0L) "±0" else "${if (gap > 0) "▲" else "▼"} ${money(abs(gap), currency)}"
}

/**
 * Where a money figure opens on the phone: xrnwal's own links reach a bill and an account
 * (`xrnwal://bill/<id>`, `xrnwal://account/<id>`); any other wallet route opens the app, at its start.
 */
fun walletTarget(open: String?): Target {
    val found = open?.let(WALLET_ROUTE::matchEntire)
    val link = when (found?.groupValues?.get(1)) {
        "bill" -> "xrnwal://bill/${found.groupValues[2]}"
        "accounts" -> "xrnwal://account/${found.groupValues[2]}"
        else -> "xrnwal://home"
    }
    return Target("com.xern.xrnwal", link)
}

private val WALLET_ROUTE = Regex("#/(bill|accounts)/([0-9]{1,19})")
