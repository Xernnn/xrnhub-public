"""How one wallet bill counts: towards your own spending or income by category, and towards what
people owe you. xrnwal's docs/cases/allocation.json is the rule, and the phone, the laptop page and
the hub all run its cases (here tests/wallet_allocation.json), so a figure agrees to the cent
wherever it is worked out.

- Only expenses and incomes count; a transfer gives nothing here.
- A bill's parts (`billParts`: one per category, adding up to the bill) share it out over several
  categories. A bill without parts is one part, its own category and its whole amount.
- A bill's shares (`billShares`) are what people owe you for an expense you paid. Only your own part,
  the amount less the shares, is your spending. It is converted to the base currency once and then
  shared out over the parts in proportion, the cents left over going one each to the parts with the
  largest remainders (a tie to the larger part, then the lower category id).
- A person's balance goes up by each share, converted, and down by the whole bill when the person
  paid it (the bill's account is the person).

Parts that don't add up to the bill (a copy damaged on the way) count as the bill's own category,
the whole amount: the totals stay right even where the split can't be trusted.
"""
import math

EXPENSE, INCOME, TRANSFER = 0, 1, 2
PERSON = 2  # an account of this kind is a person: names only, nobody else signs in


def whole(value):
    """[value] as whole cents, or None for anything that isn't one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def half_away(x):
    """[x] rounded to whole cents, a half away from zero (2.5 is 3, -2.5 is -3), as the case file says.
    Raises OverflowError for a figure no wallet holds (infinity)."""
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def bill_rate(bill):
    """The bill's rate to the base currency as it was saved, or None when it can't be read."""
    try:
        rate = float(bill.get("rate", 1.0))
    except (TypeError, ValueError, OverflowError):
        return None
    return rate if math.isfinite(rate) else None


def category_order(cid):
    """Category ids in order, none (an uncategorised bill) first."""
    return (cid is not None, cid if isinstance(cid, (int, float)) and not isinstance(cid, bool) else 0)


def allocate(bill, parts=(), shares=(), paid_by_person=False):
    """(byCategory, people) for [bill]: [(category id, cents in the base currency)] in category order with
    nothing for a part that comes to 0, and [(person account id, cents in the base currency)] by which
    that person's balance changes, in id order. [parts] and [shares] are (id, cents) pairs in the bill's
    currency; [paid_by_person] says the bill's account is a person."""
    try:
        return allocated(bill, parts, shares, paid_by_person)
    except (OverflowError, ValueError):
        return [], []  # an amount or rate past what any wallet holds: it counts for nothing


def allocated(bill, parts, shares, paid_by_person):
    kind = bill.get("type")
    amount = whole(bill.get("amountCents"))
    rate = bill_rate(bill)
    if kind not in (EXPENSE, INCOME) or isinstance(kind, bool) or amount is None or rate is None:
        return [], []
    split = {}
    for cid, cents in parts:
        cents = whole(cents)
        if cents is None or cents < 0:
            split = None
            break
        split[cid] = split.get(cid, 0) + cents
    if not split or amount <= 0 or sum(split.values()) != amount:
        split = {bill.get("categoryId"): amount}
    owed = {}
    # Shares are only ever on an expense paid from one of your own accounts.
    if kind == EXPENSE and not paid_by_person:
        for pid, cents in shares:
            cents = whole(cents)
            if cents is not None:
                owed[pid] = owed.get(pid, 0) + cents
    own_base = half_away((amount - sum(owed.values())) * rate)
    if len(split) == 1:
        given = {cid: own_base for cid in split}
    else:
        # amount > 0 here: parts of at least 0 that add up to it.
        given = {cid: own_base * cents // amount for cid, cents in split.items()}
        left = own_base - sum(given.values())
        ranked = sorted(split, key=lambda cid: (-(own_base * split[cid] % amount), -split[cid], category_order(cid)))
        for cid in ranked[:left]:
            given[cid] += 1
    by_category = sorted(((cid, cents) for cid, cents in given.items() if cents), key=lambda kv: category_order(kv[0]))
    people = {pid: half_away(cents * rate) for pid, cents in owed.items()}
    if paid_by_person:
        pid = bill.get("accountId")
        people[pid] = people.get(pid, 0) - half_away(amount * rate)
    return by_category, sorted(people.items(), key=lambda kv: category_order(kv[0]))


class Allocator:
    """Every bill's parts and shares in a wallet copy, ready to allocate bill by bill. A copy from before
    version 4 has neither, and every bill is then its own category, all yours."""

    def __init__(self, wallet):
        self.parts, self.shares = {}, {}
        for key, into, field in (("billParts", self.parts, "categoryId"), ("billShares", self.shares, "accountId")):
            rows = wallet.get(key) if isinstance(wallet, dict) else None
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and row.get("billId") is not None:
                    into.setdefault(row["billId"], []).append((row.get(field), row.get("amountCents")))
        accounts = wallet.get("accounts") if isinstance(wallet, dict) else None
        self.people = {a.get("id") for a in accounts
                       if isinstance(a, dict) and a.get("kind") == PERSON and a.get("id") is not None} \
            if isinstance(accounts, list) else set()

    def of(self, bill):
        bid = bill.get("id")
        return allocate(bill, self.parts.get(bid, ()), self.shares.get(bid, ()), bill.get("accountId") in self.people)

    def is_split(self, bill):
        return bill.get("id") in self.parts or bill.get("id") in self.shares
