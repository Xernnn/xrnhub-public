"""Money in Review: the month's, the year's and the financial year's look at the wallet (xrnwal's
docs/next.md, part 8), worked out from its copy by the rules the phone and the laptop page count by:
only your own part of a bill is your spending, a split bill by its parts (allocation.py, through
daybook.wallet_bills, which leaves an archived ledger's bills out); balances, people and holdings as
wallet.py works them out, every bill in a balance whatever its ledger.

Each figure carries `open`, the wallet page's address for what it counts (its #/ routes: a
category's bills in the Filter, a bill, a person), so the laptop page and the phone app open the
same place. `now` is an argument, as everywhere.
"""
import calendar
from collections import Counter
from datetime import date, timedelta
from urllib.parse import quote

from .allocation import EXPENSE, INCOME
from .daybook import (
    accounting_label, accounting_month, carried, in_budget, labelled_month, overall_budget, setting, wallet_bills,
    wallet_settings,
)
from .wallet import WORTH_KINDS, Wallet, listed, text

FY_START = 7  # July, as xrnwal's fyStartMonth defaults
MOVES = 3  # categories up most, and down most
LARGEST = 5
SHOPS = 5
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")
TRACKED = 0  # a subscription's status: kept and shown
# How often a subscription comes, as xrnwal names it, and how many times a year that is.
PER_YEAR = {"week": 52, "weekly": 52, 0: 52, "month": 12, "monthly": 12, 1: 12, "year": 1, "yearly": 1, 2: 1}
# Its step, as xrnwal's subscriptions go: 7 days, or 1 or 12 months.
STEP_MONTHS = {52: 0, 12: 1, 1: 12}
SLACK_DAYS = 3  # give or take, as xrnwal finds a subscription's charges


def step_on(day, per_year):
    """[day] one step of a subscription that comes [per_year] times a year on: a week, or java.time's
    plusMonths (the same day, or the month's last when it has fewer)."""
    months = STEP_MONTHS[per_year]
    if not months:
        return day + timedelta(days=7)
    at = day.month - 1 + months
    year, month = day.year + at // 12, at % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def stopped(last_day, per_year, today):
    """Whether a subscription last charged on [last_day] has stopped by [today]: two charges missed,
    give or take 3 days. A day past what a calendar holds hasn't."""
    try:
        return step_on(step_on(last_day, per_year), per_year) + timedelta(days=SLACK_DAYS) < today
    except (OverflowError, ValueError):
        return False


def filter_at(first, last, kind=EXPENSE, category=None, words=None):
    """The wallet page's Filter over [first]..[last] (its filterHash): a category of 0 is none."""
    parts = ["#/filter"]
    if words:
        parts.append("q=" + quote(words, safe=""))
    parts.append(f"type={kind}")
    if category is not None:
        parts.append(f"category={category}")
    parts += [f"from={first.isoformat()}", f"to={last.isoformat()}"]
    return "/".join(parts)


def month_name(year, month):
    return f"{MONTH_NAMES[month - 1]} {year}"


def fy_of(day, start):
    """(first, last) of the financial year holding [day], which starts on the 1st of month [start]."""
    year = day.year if day.month >= start else day.year - 1
    return date(year, start, 1), date(year + 1, start, 1) - timedelta(days=1)


def fy_label(first, start):
    """"FY 2026–27", as xrnwal names one; a year that starts in January is just its year."""
    return f"FY {first.year}" if start == 1 else f"FY {first.year}–{(first.year + 1) % 100:02d}"


class Spending:
    """Your own spending and income over [first]..[last], counted as the wallet counts them: future-dated
    bills only with Include future on."""

    def __init__(self, bills, first, last, today, future, top_of):
        self.spent = self.counted = self.outside = self.earned = 0
        self.by_top = Counter()
        self.days = set()
        self.bills = []
        self.shops = {}
        for b, day, cents, parts in bills:
            if not first <= day <= last or (day > today and not future):
                continue
            if b.get("type") == INCOME:
                self.earned += cents
                continue
            if b.get("type") != EXPENSE:
                continue
            self.spent += cents
            if in_budget(b):
                self.counted += cents
            else:
                self.outside += cents
            for cid, part in parts:
                self.by_top[top_of(cid)] += part
            if cents > 0:
                self.days.add(day)
                self.bills.append((b, day, cents))
            note = text(b.get("note")).strip()
            if note and cents > 0:
                shop = self.shops.setdefault(note.casefold(), [note, 0, 0])
                shop[1] += cents
                shop[2] += 1


def savings_rate(earned, spent):
    """(income − spending) ÷ income, to three places; None with no income."""
    return round((earned - spent) / earned, 3) if earned > 0 else None


class Review:
    def __init__(self, doc, now):
        self.doc = doc
        self.wallet = Wallet(doc)
        self.settings = wallet_settings(doc)
        self.today = now.date()
        self.future = setting(self.settings, "includeFuture", True)
        self.fy_start = setting(self.settings, "fyStartMonth", FY_START, 1, 12)
        self.bills = wallet_bills(doc)
        self.categories = self.wallet.categories
        self.set_amount = overall_budget(doc, self.settings)
        self.worth = {}

    def top_of(self, cid):
        """The top-level category a category counts under, None for none."""
        c = self.categories.get(cid)
        if c is None:
            return None
        parent = c.get("parentId")
        return parent if parent in self.categories else cid

    def name_of(self, cid):
        c = self.categories.get(cid)
        return text(c.get("name")) if c else ""

    def spending(self, first, last):
        return Spending(self.bills, first, last, self.today, self.future, self.top_of)

    def net_worth(self, day):
        if day not in self.worth:
            self.worth[day] = self.wallet.net_worth(day)
        return self.worth[day]

    # ---- one period ------------------------------------------------------------------------------

    def period(self, kind, label, first, last, before, last_year=None):
        """The figures for [first]..[last]; [before] and [last_year] are (label, first, last) to compare
        with."""
        now = self.spending(first, last)
        prev = self.spending(before[1], before[2])
        # A month's budget is this month's, with what rollover carried into it (daybook.money_view); a
        # year's is twelve of the amount set, as budgets keep no history.
        if self.set_amount is None:
            budget = None
        elif kind == "month":
            budget = self.set_amount + carried(self.bills, self.settings, self.today, self.set_amount)
        else:
            budget = self.set_amount * 12
        end = min(last, self.today)
        finished = (min(last, self.today - timedelta(days=1)) - first).days + 1
        found = {
            "kind": kind, "label": label, "first": first.isoformat(), "last": last.isoformat(),
            "spentCents": now.spent, "budgetSpentCents": now.counted, "outsideCents": now.outside, "earnedCents": now.earned,
            "budgetCents": budget,
            "savingsRate": savings_rate(now.earned, now.spent),
            "previous": self.compared(prev, *before),
            "lastYear": self.compared(self.spending(last_year[1], last_year[2]), *last_year) if last_year else None,
            "days": max(finished, 0),
            "noSpendDays": sum(1 for i in range(max(finished, 0)) if first + timedelta(days=i) not in now.days),
            "netWorth": self.worth_change(first - timedelta(days=1), end) if end >= first else None,
            "open": {
                "spent": filter_at(first, last), "earned": filter_at(first, last, INCOME), "budget": "#/budget",
                "noSpend": "#/calendar", "savings": "#/reports", "netWorth": "#/accounts",
            },
        }
        found.update(self.moves(now, prev, first, last))
        found["largest"] = [{
            "id": b.get("id"), "title": text(b.get("note")).strip() or self.name_of(b.get("categoryId")) or "Expense",
            "category": self.name_of(b.get("categoryId")) or None, "day": day.isoformat(), "cents": cents,
            "open": f"#/bill/{b.get('id')}",
        } for b, day, cents in sorted(now.bills, key=lambda x: (-x[2], x[1]))[:LARGEST]]
        if kind != "month":
            found["months"] = self.months(first, last)
            found["shops"] = [{"name": name, "cents": cents, "count": count, "open": filter_at(first, last, words=name)}
                              for name, cents, count in sorted(now.shops.values(), key=lambda s: (-s[1], s[0]))[:SHOPS]]
        return found

    def compared(self, spending, label, first, last):
        return {"label": label, "first": first.isoformat(), "last": last.isoformat(),
                "spentCents": spending.spent, "earnedCents": spending.earned}

    def moves(self, now, prev, first, last):
        """Every top-level category spent on in either period, most first, with what it was before; and
        the three that rose most and the three that fell most."""
        rows = []
        for cid in set(now.by_top) | set(prev.by_top):
            cents, before = now.by_top.get(cid, 0), prev.by_top.get(cid, 0)
            if not cents and not before:
                continue
            rows.append({"id": cid, "name": self.name_of(cid) or "Other", "cents": cents, "beforeCents": before,
                         "changeCents": cents - before, "open": filter_at(first, last, category=cid if cid is not None else 0)})
        rows.sort(key=lambda r: (-r["cents"], -r["beforeCents"], r["name"]))
        spent = sum(r["cents"] for r in rows)
        for r in rows:
            r["share"] = round(r["cents"] / spent, 3) if spent > 0 else None
        up = sorted((r for r in rows if r["changeCents"] > 0), key=lambda r: (-r["changeCents"], r["name"]))[:MOVES]
        down = sorted((r for r in rows if r["changeCents"] < 0), key=lambda r: (r["changeCents"], r["name"]))[:MOVES]
        return {"categories": rows, "up": up, "down": down}

    def months(self, first, last):
        """Each calendar month of a year: your spending (and of it, what counted against the budget and
        what was left out of it) and income, None for one not begun."""
        found = []
        year, month = first.year, first.month
        while date(year, month, 1) <= last:
            start = date(year, month, 1)
            end = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1))
            started = start <= self.today
            spent = self.spending(start, end) if started else None
            found.append({"first": start.isoformat(), "last": end.isoformat(),
                          "spentCents": spent.spent if spent else None,
                          "budgetSpentCents": spent.counted if spent else None, "outsideCents": spent.outside if spent else None,
                          "earnedCents": spent.earned if spent else None, "open": filter_at(start, end)})
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return found

    def worth_change(self, start, end):
        """Net worth at the end of the day before a period and at its end (or today), and by kind."""
        a, b = self.net_worth(start), self.net_worth(end)
        return {
            "startDay": start.isoformat(), "endDay": end.isoformat(),
            "startCents": a["netCents"], "endCents": b["netCents"], "changeCents": b["netCents"] - a["netCents"],
            "byKind": [{"kind": k, "startCents": a["byKind"][k], "endCents": b["byKind"][k]}
                       for k in WORTH_KINDS if a["byKind"][k] or b["byKind"][k]],
        }

    # ---- the review --------------------------------------------------------------------------------

    def month(self):
        first, last = accounting_month(self.settings, self.today)
        before = accounting_month(self.settings, self.today, 1)
        year, month = accounting_label(self.settings, self.today)
        prev_year, prev_month = (year, month - 1) if month > 1 else (year - 1, 12)
        try:
            ago = labelled_month(self.settings, year - 1, month)
        except (ValueError, OverflowError):
            ago = None
        return self.period("month", month_name(year, month), first, last,
                           (month_name(prev_year, prev_month), *before),
                           (month_name(year - 1, month), *ago) if ago else None)

    def year(self):
        y = self.today.year
        return self.period("year", str(y), date(y, 1, 1), date(y, 12, 31), (str(y - 1), date(y - 1, 1, 1), date(y - 1, 12, 31)))

    def financial_year(self):
        first, last = fy_of(self.today, self.fy_start)
        before = fy_of(first - timedelta(days=1), self.fy_start)
        return self.period("financialYear", fy_label(first, self.fy_start), first, last,
                           (fy_label(before[0], self.fy_start), *before))

    def subscriptions(self):
        """The subscriptions kept as such (status Track), each at its last bill's cost a year: its
        repeating bill's bills, or else its category's bills named as it is. One with no bill yet, or
        that comes at a rate xrnwal doesn't name, costs nothing here. One whose last bill is more than
        two steps and 3 days before today has stopped (two charges missed, as xrnwal lists it under
        Ended): it is left out, as a cancelled one should be, without being untracked first."""
        items = []
        for sub in listed(self.doc, "subscriptions"):
            if sub.get("status") != TRACKED:
                continue
            cadence = sub.get("cadence")
            per_year = PER_YEAR.get(cadence.casefold() if isinstance(cadence, str) else cadence)
            names = {text(sub.get(k)).strip().casefold() for k in ("name", "key")} - {""}
            rid = sub.get("recurringId")
            mine = [(day, cents) for b, day, cents, _ in self.bills if b.get("type") == EXPENSE and (
                b.get("recurringId") == rid if rid is not None else
                (sub.get("categoryId") is None or b.get("categoryId") == sub.get("categoryId"))
                and text(b.get("note")).strip().casefold() in names)]
            last_day, last = max(mine) if mine else (None, None)
            if last_day is not None and per_year and stopped(last_day, per_year, self.today):
                continue
            items.append({"id": sub.get("id"), "name": text(sub.get("name")), "cadence": sub.get("cadence"),
                          "lastCents": last, "yearCents": last * per_year if last is not None and per_year else 0})
        items.sort(key=lambda s: (-s["yearCents"], s["name"]))
        total = sum(s["yearCents"] for s in items)
        return {"count": len(items), "yearCents": total, "monthCents": round(total / 12), "open": "#/subscriptions",
                "items": items}

    def people(self):
        """What each person owes you (above 0) or you owe them, as their balances stand."""
        items = []
        for p in self.wallet.people:
            if p.get("archived"):
                continue
            cents = self.wallet.in_base(self.wallet.balance(p), p.get("currency"))
            if cents:
                items.append({"id": p.get("id"), "name": text(p.get("name")), "cents": cents, "open": f"#/accounts/{p.get('id')}"})
        items.sort(key=lambda p: (-abs(p["cents"]), p["name"]))
        return {"toYouCents": sum(p["cents"] for p in items if p["cents"] > 0),
                "byYouCents": sum(p["cents"] for p in items if p["cents"] < 0), "items": items}


def build(doc, now):
    """The money section of Review; None without a wallet."""
    if not doc.get("bills") and not doc.get("accounts"):
        return None
    r = Review(doc, now)
    return {
        "currency": r.wallet.base,
        "fyStartMonth": r.fy_start,
        "month": r.month(),
        "year": r.year(),
        "financialYear": r.financial_year(),
        "subscriptions": r.subscriptions(),
        "people": r.people(),
    }

