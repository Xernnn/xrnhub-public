"""The wallet's standing, worked out from xrnwal's copy as the app works it out: each account's
balance, what each person owes you or you owe them, what each holding is worth, and net worth from
all three, now or at the end of any day.

Balances follow Snapshot.kt (balance(), adjustmentsOf(), effectOn(), depositsInto() and
depositsOutOf()); if one changes there, change it here. People and holdings come with xrnwal's copy
version 4 (its docs/next.md, parts 3 and 6):

- A person is an account of kind 2. Their balance is what they owe you (above 0) or you owe them
  (below 0): bills paid from them, transfers to and from them, and their shares of bills you paid
  (allocation.py).
- A holding is priced (shares and funds, crypto: units bought and sold as lots, at the latest price the
  server fetched for its symbol on or before the day) or valued (super, property, vehicle, other: the
  latest value typed in on or before the day). Amounts in another currency are at the copy's rates.

A ledger can be archived since copy version 5 (xrnwal's docs/archived.md): its bills and repeating
bills are left out of every list and figure the hub shows (Wallet.in_use, daybook.wallet_bills), but
a balance still counts them, as the app's do: a bill is money that moved, whatever its ledger.
"""
import math
from datetime import date, datetime, time, timedelta

from .allocation import EXPENSE, PERSON, Allocator, half_away
from .daybook import archived_ledgers, base_currency, in_ledgers, number, round_half_up

INCOME, TRANSFER = 1, 2
SAVINGS, CREDIT = 0, 1
HOLDING_KINDS = {0: "shares", 1: "crypto", 2: "super", 3: "property", 4: "vehicle", 5: "other"}
PRICED = {0, 1}  # units at a fetched price; the rest are values typed in
# Net worth by kind, in this order: the accounts you pay from, people, then each kind of holding.
WORTH_KINDS = ("accounts", "people", *HOLDING_KINDS.values())
EPOCH = date(1970, 1, 1)


def listed(doc, key):
    found = doc.get(key) if isinstance(doc, dict) else None
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def text(value, fallback=""):
    return value if isinstance(value, str) else fallback


def good_rate(value):
    """A rate the sums can use: a stored rate that's zero, negative or not finite counts as 1, as a
    missing one does in the app."""
    rate = number(value, 1.0)
    return rate if math.isfinite(rate) and rate > 0 else 1.0


def units_of(value):
    """A lot's units: xrnwal keeps them as text ("12.5", "-3") so none is lost to a float; a number is
    read too. Anything else is no units."""
    if isinstance(value, str):
        try:
            found = float(value.strip())
        except ValueError:
            return 0
        return found if found == found and abs(found) != float("inf") else 0
    return number(value)


def epoch_day(value):
    """A copy's day (days since 1970) as a number, or None."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def day_number(day):
    return (day - EPOCH).days


def end_of(day):
    """Epoch ms where [day] ends on this machine's clock: what is dated before it is in the day's balance."""
    return int(datetime.combine(day + timedelta(days=1), time()).timestamp() * 1000)


class Wallet:
    """The wallet's records with names put in, and balances worked out as the app does."""

    def __init__(self, doc):
        self.doc = doc
        self.base = base_currency(doc)
        self.rates = {r.get("code"): good_rate(r.get("rate")) for r in listed(doc, "rates")}
        self.all_accounts = listed(doc, "accounts")
        self.accounts = [a for a in self.all_accounts if a.get("kind") != PERSON]
        self.people = [a for a in self.all_accounts if a.get("kind") == PERSON]
        self.person_ids = {a.get("id") for a in self.people if a.get("id") is not None}
        self.adjustments = [a for a in listed(doc, "adjustments")
                            if isinstance(a.get("atMillis"), (int, float)) and not isinstance(a.get("atMillis"), bool)]
        self.bills = [b for b in listed(doc, "bills") if isinstance(b.get("atMillis"), (int, float))]
        self.bill_by_id = {b.get("id"): b for b in self.bills if b.get("id") is not None}
        self.categories = {c.get("id"): c for c in listed(doc, "categories")}
        self.account_names = {a.get("id"): text(a.get("name")) for a in self.all_accounts}
        self.ledgers = listed(doc, "ledgers")
        self.ledger_names = {x.get("id"): text(x.get("name")) for x in self.ledgers}
        self.archived_ledgers = archived_ledgers(doc)
        self.split = Allocator(doc)
        tag_names = {t.get("id"): text(t.get("name")) for t in listed(doc, "tags")}
        self.tags = {}
        for bt in listed(doc, "billTags"):
            if bt.get("tagId") in tag_names:
                self.tags.setdefault(bt.get("billId"), []).append(tag_names[bt["tagId"]])
        self.holdings = listed(doc, "holdings")
        self.lots, self.valuations, self.prices = {}, {}, {}
        for lot in listed(doc, "lots"):
            if epoch_day(lot.get("epochDay")) is not None:
                self.lots.setdefault(lot.get("holdingId"), []).append(lot)
        for v in listed(doc, "valuations"):
            if epoch_day(v.get("epochDay")) is not None:
                self.valuations.setdefault(v.get("holdingId"), []).append(v)
        for p in listed(doc, "prices"):
            price = number(p.get("price"), None)
            if epoch_day(p.get("epochDay")) is not None and price is not None and math.isfinite(price):
                self.prices.setdefault(p.get("symbol"), []).append(p)
        for rows in (*self.valuations.values(), *self.prices.values()):
            rows.sort(key=lambda r: r["epochDay"])

    def in_use(self, row):
        """Whether a bill or repeating bill is in a ledger in use. An archived ledger's are left out of
        every list and figure, but not out of a balance: a bill is money that moved, whatever its
        ledger (xrnwal's docs/archived.md)."""
        return not in_ledgers(row, self.archived_ledgers)

    def rate(self, code):
        return 1.0 if code == self.base else self.rates.get(code, 1.0)

    def in_base(self, cents, code):
        return round_half_up(cents * self.rate(code))

    def category(self, cid):
        """(name, its parent's name) for a category id."""
        c = self.categories.get(cid)
        if not c:
            return None, None
        parent = self.categories.get(c.get("parentId"))
        return text(c.get("name")), text(parent.get("name")) if parent else None

    # ---- balances --------------------------------------------------------------------------------

    def in_account_currency(self, bill, account, cents):
        if bill.get("currency") == account.get("currency"):
            return cents
        return round_half_up(round_half_up(cents * good_rate(bill.get("rate"))) * (1.0 / self.rate(account.get("currency"))))

    def landed(self, bill, account):
        if bill.get("currency") == account.get("currency"):
            return number(bill.get("amountCents"))
        fixed = bill.get("toAmountCents")
        return fixed if isinstance(fixed, int) else self.in_account_currency(bill, account, number(bill.get("amountCents")))

    def effect_on(self, bill, account):
        aid, kind, total = account.get("id"), bill.get("type"), 0
        if kind == EXPENSE and bill.get("accountId") == aid:
            total -= self.landed(bill, account)
        elif kind == INCOME and bill.get("accountId") == aid:
            total += self.landed(bill, account)
        elif kind == TRANSFER:
            if bill.get("accountId") == aid:
                cents = number(bill.get("amountCents")) + number(bill.get("feeCents"))
                total -= self.in_account_currency(bill, account, cents)
            if bill.get("toAccountId") == aid:
                total += self.landed(bill, account)
        return total

    def shared_to(self, account, after=None, until=None):
        """What a person owes you for bills you paid (their shares), in their account's currency; with
        [after] and [until] (epoch ms), only bills dated after the one and before the other. A share is
        only ever on an expense paid from one of your own accounts (allocation.py)."""
        total = 0
        for bid, shares in self.split.shares.items():
            bill = self.bill_by_id.get(bid)
            if (bill is None or bill.get("type") != EXPENSE or bill.get("accountId") in self.person_ids
                    or (after is not None and bill["atMillis"] <= after) or (until is not None and bill["atMillis"] >= until)):
                continue
            for pid, cents in shares:
                if pid == account.get("id") and isinstance(cents, int) and not isinstance(cents, bool):
                    total += self.in_account_currency(bill, account, cents)
        return total

    def plan_in_account(self, cents, plan, account):
        """A plan's [cents] in [account]'s currency, at today's rates (Snapshot.inAccount)."""
        if cents == 0 or plan.get("currency") == account.get("currency"):
            return cents
        return round_half_up(round_half_up(cents * self.rate(plan.get("currency"))) * (1.0 / self.rate(account.get("currency"))))

    def deposits(self, account, field, after=None, until=None):
        total = 0
        deposits = listed(self.doc, "deposits")
        for plan in listed(self.doc, "plans"):
            if field == "accountId" and plan.get("accountId") != account.get("id"):
                continue
            cents = sum(number(d.get("amountCents")) for d in deposits if d.get("planId") == plan.get("id")
                        and (field == "accountId" or d.get("fromAccountId") == account.get("id"))
                        and (after is None or number(d.get("atMillis")) > after)
                        and (until is None or number(d.get("atMillis")) < until))
            total += self.plan_in_account(cents, plan, account)
        return total

    def deposits_into(self, account, after=None, until=None):
        """What savings plans paid into [account]; with [after] and [until] (epoch ms), only what came
        between them."""
        return self.deposits(account, "accountId", after, until)

    def deposits_out_of(self, account, after=None, until=None):
        """What savings plan deposits took out of [account], the one each names as paid from
        (fromAccountId), in its own currency. A deposit from before deposits named one (no
        fromAccountId) took nothing out."""
        return self.deposits(account, "fromAccountId", after, until)

    def latest_correction(self, account, until=None):
        """The account's newest balance correction before [until] (the latest moment, then the highest
        id), or None."""
        mine = [a for a in self.adjustments if a.get("accountId") == account.get("id") and (until is None or a["atMillis"] < until)]
        return max(mine, key=lambda a: (a["atMillis"], number(a.get("id")))) if mine else None

    def balance(self, account, until=None):
        """The opening balance and every bill and deposit, in or out, or, once the balance has been corrected in
        the wallet, the latest correction and only what came after it. A bill at the very moment of
        the correction was already in it. With [until] (epoch ms), the balance just before then. A
        person's balance has their shares of bills you paid in it too."""
        latest = self.latest_correction(account, until)
        at = latest["atMillis"] if latest is not None else None
        start = number(latest.get("afterCents")) if latest is not None else number(account.get("openingCents"))
        moved = sum(self.effect_on(b, account) for b in self.bills
                    if (at is None or b["atMillis"] > at) and (until is None or b["atMillis"] < until))
        owed = self.shared_to(account, at, until) if account.get("kind") == PERSON else 0
        return (start + moved + owed + self.deposits_into(account, at, until) - self.deposits_out_of(account, at, until))

    # ---- holdings --------------------------------------------------------------------------------

    def holding_value(self, holding, day):
        """What [holding] was worth at the end of [day]: {"units", "price", "priceDay", "valueCents" and
        "currency" (the price's or the holding's), "valueBaseCents", "costCents" (what its lots cost, in
        the holding's currency; None without lots), "valuedOn"}. A priced holding without a price by then
        is worth 0, its priceDay None."""
        upto = day_number(day)
        currency = text(holding.get("currency"), self.base)
        lots = [lot for lot in self.lots.get(holding.get("id"), []) if lot["epochDay"] <= upto]
        cost = sum(number(lot.get("cents")) for lot in lots) if lots else None
        found = {"units": None, "price": None, "priceDay": None, "valuedOn": None, "currency": currency, "costCents": cost}
        if holding.get("kind") in PRICED:
            units = sum(units_of(lot.get("units")) for lot in lots)
            units = round(units, 10)  # what float sums leave of a sale: 0.3 - 0.1 - 0.2 isn't quite 0
            rows = [p for p in self.prices.get(holding.get("symbol"), []) if p["epochDay"] <= upto]
            found["units"] = units
            if rows:
                row = rows[-1]
                found.update(price=number(row.get("price")), priceDay=(EPOCH + timedelta(days=row["epochDay"])).isoformat(),
                             currency=text(row.get("currency"), currency))
                cents = half_away(units * found["price"] * 100)
            else:
                cents = 0
        else:
            rows = [v for v in self.valuations.get(holding.get("id"), []) if v["epochDay"] <= upto]
            cents = number(rows[-1].get("valueCents")) if rows else 0
            found["valuedOn"] = (EPOCH + timedelta(days=rows[-1]["epochDay"])).isoformat() if rows else None
        found["valueCents"] = cents
        found["valueBaseCents"] = self.in_base(cents, found["currency"])
        return found

    # ---- net worth -------------------------------------------------------------------------------

    def counts(self, row):
        return bool(row.get("includeInTotal", True)) and not row.get("archived")

    def net_worth(self, day, every_bill=False):
        """Net worth at the end of [day]: accounts, people and holdings marked to count and not archived,
        all in the base currency. {"assetsCents", "debtsCents", "netCents", "byKind": {kind: cents}} with
        every kind of WORTH_KINDS. A credit account, or anything below zero, is a debt; a person is owed
        to you above zero, and you owe them below. With [every_bill], balances are the app's own, with
        every bill in them however late it is dated, as its Accounts page shows them; holdings are
        valued at [day] all the same."""
        until = None if every_bill else end_of(day)
        by_kind = dict.fromkeys(WORTH_KINDS, 0)
        assets = debts = 0
        rows = [("accounts", a, self.in_base(self.balance(a, until), a.get("currency"))) for a in self.accounts if self.counts(a)]
        rows += [("people", p, self.in_base(self.balance(p, until), p.get("currency"))) for p in self.people if self.counts(p)]
        rows += [(HOLDING_KINDS.get(h.get("kind"), "other"), h, self.holding_value(h, day)["valueBaseCents"])
                 for h in self.holdings if self.counts(h)]
        for kind, row, cents in rows:
            by_kind[kind] += cents
            if (kind == "accounts" and row.get("kind") == CREDIT) or cents < 0:
                debts += cents
            else:
                assets += cents
        return {"assetsCents": assets, "debtsCents": debts, "netCents": assets + debts, "byKind": by_kind}
