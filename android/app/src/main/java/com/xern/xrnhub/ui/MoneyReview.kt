package com.xern.xrnhub.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.xern.xrnhub.data.CategoryMove
import com.xern.xrnhub.data.MoneyPeriod
import com.xern.xrnhub.data.MoneyReview
import com.xern.xrnhub.data.Opener
import com.xern.xrnhub.data.WORTH_KIND_NAMES
import com.xern.xrnhub.data.dayPlain
import com.xern.xrnhub.data.money
import com.xern.xrnhub.data.moneyChange
import com.xern.xrnhub.data.signedMoney
import com.xern.xrnhub.data.walletTarget
import java.time.LocalDate
import kotlin.math.abs
import kotlin.math.roundToInt

private val PERIODS = listOf("month" to "Month", "year" to "Year", "financialYear" to "FY")
private val CHANGE_COLUMN = 84.dp
private val MONTH_BARS = 64.dp

/**
 * Review's money, as the web page's two cards: the figures for the month, the year or the financial
 * year (one switch for both), and net worth with what people owe. Each figure opens xrnwal: a bill or
 * a person at itself, anything else at the app's start.
 */
@Composable
internal fun MoneySection(review: MoneyReview, start: String = "month", open: (String?) -> Unit = rememberWalletOpener()) {
    var kind by rememberSaveable { mutableStateOf(start) }
    val period = review.period(kind) ?: review.month ?: return
    val cur = review.currency
    val tone = colorOf("xrnwal")
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Segments(PERIODS, period.kind, { kind = it })
        Tiles(figures(review, period, open))
        HubCard(period.label) {
            Compared(period, cur)
            if (period.months.any { it.spentCents != null }) MonthBars(period)
            Ranked("Up", period.up, cur, open)
            Ranked("Down", period.down, cur, open)
            if (period.kind != "month") Ranked("Categories", period.categories, cur, open, change = false)
            if (period.shops.isNotEmpty()) {
                Heading("Shops")
                val most = period.shops.maxOf { it.cents }.coerceAtLeast(1)
                RankList(period.shops.map { RankRow(it.name, money(it.cents, cur), it.cents.toDouble() / most, color = tone, onClick = { open(it.open) }) })
            }
            if (period.largest.isNotEmpty()) {
                Heading("Largest")
                val most = period.largest.maxOf { it.cents }.coerceAtLeast(1)
                RankList(period.largest.map {
                    RankRow(it.title, money(it.cents, cur), it.cents.toDouble() / most, color = tone, note = dayPlain(it.day), onClick = { open(it.open) })
                })
            }
        }
        if (period.netWorth != null) WorthCard(review, period, open)
    }
}

@Composable
private fun rememberWalletOpener(): (String?) -> Unit {
    val context = LocalContext.current
    val opener = remember(context) { Opener(context) }
    return { opener.open(walletTarget(it)) }
}

private fun figures(review: MoneyReview, p: MoneyPeriod, open: (String?) -> Unit): List<TileData> {
    val cur = review.currency
    val left = p.leftCents
    val subs = review.subscriptions
    return listOfNotNull(
        TileData("Spent", money(p.spentCents, cur), p.previous?.let { moneyChange(p.spentCents, it.spentCents, cur) }, onClick = { open(p.open.spent) }),
        left?.let {
            TileData(if (it < 0) "Over" else "Left", money(abs(it), cur), tone = if (it < 0) Tone.Bad else Tone.Plain, onClick = { open(p.open.budget) })
        },
        TileData("In", money(p.earnedCents, cur), onClick = { open(p.open.earned) }),
        p.savingsRate?.let { TileData("Saved", "${(it * 100).roundToInt()}%", onClick = { open(p.open.savings) }) },
        TileData("No spend", "${p.noSpendDays}/${p.days}", onClick = { open(p.open.noSpend) }),
        subs.takeIf { it.count > 0 }?.let {
            TileData("Subscriptions", money(if (p.kind == "month") it.monthCents else it.yearCents, cur), onClick = { open(it.open) })
        },
    )
}

@Composable
private fun Heading(text: String) {
    Text(text, Modifier.padding(top = 14.dp, bottom = 8.dp), style = Type.label, color = colors.muted)
}

/** Green for the better way, red for the worse; the same is plain. */
@Composable
private fun better(gain: Long): Color = when {
    gain > 0 -> colors.good
    gain < 0 -> colors.bad
    else -> colors.muted
}

/** The period before, and for a month the same month a year ago: what each spent and the change. */
@Composable
private fun Compared(p: MoneyPeriod, cur: String) {
    listOfNotNull(p.previous, p.lastYear).forEach { before ->
        Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(before.label, Modifier.weight(1f), style = Type.body, color = colors.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(money(before.spentCents, cur), style = Type.number, color = colors.text)
            Text(
                moneyChange(p.spentCents, before.spentCents, cur), Modifier.width(CHANGE_COLUMN),
                style = Type.small, color = better(before.spentCents - p.spentCents), textAlign = TextAlign.End,
            )
        }
    }
}

/** A year's months that have begun: what counted against the budget, and above it what was left out. */
@Composable
private fun MonthBars(p: MoneyPeriod) {
    val months = p.months
    val most = months.maxOf { it.spentCents ?: 0 }.coerceAtLeast(1).toFloat()
    val tone = colorOf("xrnwal")
    val rest = colors.line
    Spacer(Modifier.height(12.dp))
    Row(Modifier.fillMaxWidth().height(MONTH_BARS), horizontalArrangement = Arrangement.spacedBy(3.dp), verticalAlignment = Alignment.Bottom) {
        months.forEach { m ->
            val counted = (m.budgetSpentCents ?: 0).coerceAtLeast(0) / most
            val outside = (m.outsideCents ?: 0).coerceAtLeast(0) / most
            Column(Modifier.weight(1f).fillMaxHeight(), verticalArrangement = Arrangement.Bottom) {
                Column(Modifier.fillMaxWidth().fillMaxHeight((counted + outside).coerceIn(0f, 1f)).clip(RoundedCornerShape(3.dp))) {
                    val whole = (counted + outside).takeIf { it > 0f } ?: 1f
                    if (outside > 0f) Box(Modifier.fillMaxWidth().weight(outside / whole).background(rest))
                    if (counted > 0f) Box(Modifier.fillMaxWidth().weight(counted / whole).background(tone))
                }
            }
        }
    }
    Row(Modifier.fillMaxWidth().padding(top = 2.dp, bottom = 4.dp), horizontalArrangement = Arrangement.spacedBy(3.dp)) {
        months.forEach { m ->
            val initial = runCatching { LocalDate.parse(m.first).month.name.take(1) }.getOrDefault("")
            Text(initial, Modifier.weight(1f), style = Type.tiny, color = colors.muted, textAlign = TextAlign.Center)
        }
    }
}

@Composable
private fun Ranked(title: String, rows: List<CategoryMove>, cur: String, open: (String?) -> Unit, change: Boolean = true) {
    if (rows.isEmpty()) return
    Heading(title)
    val size = { r: CategoryMove -> if (change) abs(r.changeCents) else r.cents }
    val most = rows.maxOf(size).coerceAtLeast(1).toDouble()
    RankList(rows.map { r ->
        RankRow(
            r.name, if (change) signedMoney(r.changeCents, cur) else money(r.cents, cur), size(r) / most,
            color = if (change && r.changeCents < 0) colors.muted else colorOf("xrnwal"),
            note = if (change) null else "${(r.share * 100).roundToInt()}%",
            onClick = { open(r.open) },
        )
    })
}

@Composable
private fun WorthCard(review: MoneyReview, p: MoneyPeriod, open: (String?) -> Unit) {
    val worth = p.netWorth ?: return
    val cur = review.currency
    val people = review.people
    HubCard("Net worth") {
        Row(Modifier.fillMaxWidth().clickable { open(p.open.netWorth) }, verticalAlignment = Alignment.Bottom) {
            Text(money(worth.endCents, cur), style = Type.value, color = colors.text)
            Spacer(Modifier.width(8.dp))
            Text(moneyChange(worth.endCents, worth.startCents, cur), Modifier.padding(bottom = 4.dp), style = Type.small, color = better(worth.changeCents))
        }
        if (people.toYouCents > 0) WorthRow("Owed to you", money(people.toYouCents, cur)) { open(p.open.netWorth) }
        if (people.byYouCents < 0) WorthRow("You owe", money(-people.byYouCents, cur)) { open(p.open.netWorth) }
        Spacer(Modifier.height(6.dp))
        worth.byKind.forEach { k ->
            val gain = k.endCents - k.startCents
            WorthRow(WORTH_KIND_NAMES[k.kind] ?: k.kind, money(k.endCents, cur), signedMoney(gain, cur), better(gain)) { open(p.open.netWorth) }
        }
        if (people.items.isNotEmpty()) {
            Heading("People")
            val most = people.items.maxOf { abs(it.cents) }.coerceAtLeast(1).toDouble()
            RankList(people.items.map {
                RankRow(
                    it.name, signedMoney(it.cents, cur), abs(it.cents) / most,
                    color = if (it.cents < 0) colors.muted else colorOf("xrnwal"), onClick = { open(it.open) },
                )
            })
        }
    }
}

@Composable
private fun WorthRow(label: String, value: String, change: String? = null, tint: Color = colors.muted, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = Type.body, color = colors.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(value, style = Type.number, color = colors.text)
        if (change != null) Text(change, Modifier.width(CHANGE_COLUMN), style = Type.small, color = tint, textAlign = TextAlign.End)
    }
}
