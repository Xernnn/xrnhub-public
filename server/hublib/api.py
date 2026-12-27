"""The personal API: each xrn app's records as plain JSON, read-only, under /api/v1.

The pages' own endpoints (/api/today, /api/review) answer with what a page shows. These answer with
the records themselves, so a script or an assistant can ask its own questions: every transaction
since March, each habit entry this month, what's on next week. Like the rest of the hub they read
the services' files and change nothing; health is the one source the hub keeps itself, from what
xrnfit posts. xrntube's blocklist isn't here, and mail stays on the laptop.

The same rules hold everywhere (docs/api.md has the whole list):

- A moment is ISO 8601 with this machine's offset, "2026-11-15T16:04:00+11:00". A whole day is
  "2026-11-15".
- `from` and `to` are days, both included. Habits count habit days, which start at xrnloop's day
  start hour; everything else counts days on this machine's clock.
- Money is whole cents beside its currency code.
- Every answer is an object, so a field can be added without breaking a caller.

What leaves here is chosen field by field, never passed through: xrnrule's settings hold the
sentence that buys extra minutes, and xrnwal's hold its PIN's hash.
"""
import math
import os
import re
from datetime import date, datetime, time, timedelta

from . import daybook, health, search, weather, wx_notices, wx_radar, wx_sources
from .daybook import bill_base_cents, block_needs, block_view, habit_day, habit_done, habit_streak, in_ledgers, is_on, ms_of, number
from .sources import insta_db, insta_songs
from .wallet import HOLDING_KINDS, Wallet, listed, text

VERSION = 1
MAX_CALENDAR_DAYS = 400  # repeating events are worked out for every day asked for
MAX_HEALTH_DAYS = 400
MAX_HEART_DAYS = 7  # a sample a minute is 10,000 a week
MAX_STEP_BUCKETS = 10_000  # a week by the minute, or 56 days by the half hour with room to spare
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
LEDGER_IDS = re.compile(r"\d{1,18}(?:,\d{1,18})*")
# The days a range may name. Past either end the answers ran into what a clock can't do (year 1 has
# no timestamp, 9999-12-31 has no next day) or worked out a repeating event for every day up to a
# far year; well inside both is every day anyone has records for.
FIRST_DAY, LAST_DAY = date(1900, 1, 1), date(2100, 12, 31)
MARKS = {daybook.NO: "no", daybook.YES_AUTO: "auto", daybook.YES_MANUAL: "yes", daybook.SKIP: "skip"}
BILL_TYPES = {0: "expense", 1: "income", 2: "transfer"}
CATEGORY_TYPES = {0: "expense", 1: "income"}
ACCOUNT_KINDS = {0: "savings", 1: "credit"}
RULE_EVENT_KINDS = {"blocked", "unlock", "habit", "break", "bought", "rule", "would"}  # one newer than these is left out
RULE_EVENT_FIELDS = ("name", "target", "ms", "start", "what")


class BadRequest(ValueError):
    pass


class Ask:
    """One request: who, when, and its query string. [owner] is whether it's the server's owner, the
    first user in the users file: some sources are one person's and aren't kept per user."""

    def __init__(self, src, log, user, now, query, owner=True):
        self.src = src
        self.log = log
        self.user = user
        self.now = now
        self.query = query  # (name, fallback) -> the raw value
        self.owner = owner


ROUTES = {}


def route(path, about, params=""):
    def wrap(fn):
        ROUTES[path] = (fn, about, params)
        return fn

    return wrap


def answer(path, ask):
    """The answer for [path], or None when there's no such endpoint. Raises BadRequest."""
    hit = ROUTES.get(path.rstrip("/") or "/")
    return hit[0](ask) if hit else None


# ---- the shared rules --------------------------------------------------------------------------


def moment(ms):
    """Epoch milliseconds as ISO 8601 with the offset; None for a number no clock reaches."""
    if isinstance(ms, bool) or not isinstance(ms, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(ms / 1000).astimezone().isoformat(timespec="seconds")
    except (OverflowError, ValueError, OSError):
        return None


def local(when):
    """A naive local datetime as ISO 8601 with the offset it had then."""
    return when.astimezone().isoformat(timespec="seconds")


def ms_at(day):
    return int(datetime.combine(day, time()).timestamp() * 1000)


def day_param(ask, name, fallback):
    text = ask.query(name, "")
    if not text:
        return fallback
    if not DAY.fullmatch(text):
        raise BadRequest(f"{name} must be a day, as 2026-11-15")
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise BadRequest(f"{name} isn't a day there is") from None
    if not FIRST_DAY <= day <= LAST_DAY:
        raise BadRequest(f"{name} must be from {FIRST_DAY} to {LAST_DAY}")
    return day


def day_range(ask, today, back, ahead=0, most=None):
    first = day_param(ask, "from", today - timedelta(days=back))
    last = day_param(ask, "to", today + timedelta(days=ahead))
    if first > last:
        raise BadRequest("from is after to")
    if most and (last - first).days + 1 > most:
        raise BadRequest(f"at most {most} days at once")
    return first, last


def updated(*paths):
    """When the newest of a service's files last changed, or None if it has none."""
    stamps = []
    for path in paths:
        try:
            stamps.append(os.stat(path).st_mtime)
        except OSError:
            pass
    return moment(max(stamps) * 1000) if stamps else None


# ---- the index ---------------------------------------------------------------------------------


@route("/api/v1", "what's here: each endpoint, and what each source holds")
def index(ask):
    src = ask.src
    habits, _, start_hour = src.habits()
    wallet = src.wallet()
    rule = src.rule_state()
    loops = src.path("xrnloop", "loop.sqlite")
    flash = src.cards_db()
    return {
        "version": VERSION,
        "user": ask.user,
        "now": local(ask.now),
        "dayStartHour": start_hour,
        "sources": {
            "habits": {"from": "xrnloop", "habits": len(habits), "updated": updated(loops, loops + "-wal")},
            "calendar": {
                "from": "Radicale", "ready": src.calendar.ready, "calendars": len(src.calendar.calendars),
                "updated": moment(src.calendar.swept_at * 1000) if src.calendar.ready else None,
            },
            "money": {
                "from": "xrnwal", "transactions": len(listed(wallet, "bills")),
                "updated": updated(src.path("xrnwal", "state.json")),
            },
            "inventory": {
                "from": "xrnhome", "items": len(src.inventory()), "updated": updated(src.path("xrnhome", "state.json")),
            },
            "cards": {
                "from": "xrnlrn", "cards": card_count(src.card_decks()[1]),
                "updated": updated(flash, flash + "-wal"),
            },
            "songs": {
                "from": "xrnins", "songs": len(insta_songs(src.home)[0]) if ask.owner else 0,
                "updated": updated(*insta_files(src.home)) if ask.owner else None,
            },
            "blocks": {
                "from": "xrnrule", "blocks": len(dicts(rule.get("blocks"))),
                "updated": updated(src.path("xrnrule", "state.json"), src.path("xrnrule", "events.jsonl")),
            },
            "screenTime": {
                "from": "xrnrule", "devices": sorted(d for d in usage_days(src.rule_usage())),
                "updated": updated(src.path("xrnrule", "usage.json")),
            },
            "health": health_source(ask),
        },
        "endpoints": [{"path": p, "about": about, "params": params} for p, (_, about, params) in ROUTES.items()],
    }


def dicts(value):
    """A dict of records keyed by id, as xrnrule keeps them, as a list."""
    return [x for x in value.values() if isinstance(x, dict)] if isinstance(value, dict) else []


# ---- habits ------------------------------------------------------------------------------------


def habit_record(h):
    measurable = h["type"] == 1
    rec = {
        "id": h["id"],
        "name": h["name"],
        "question": h["question"],
        "description": h["description"],
        "kind": "measurable" if measurable else "yesno",
        "frequency": {"times": h["freqNum"], "days": h["freqDen"]},
        "archived": h["archived"],
    }
    if measurable:
        rec["target"] = {"value": h["targetValue"], "unit": h["unit"], "atMost": h["targetType"] == 1}
    return rec


@route("/api/v1/habits", "every habit, with today's mark and the current streak")
def habits(ask):
    found, entries, start_hour = ask.src.habits()
    today = habit_day(ask.now, start_hour)
    out = []
    for h in found:
        per_day = entries.get(h["id"], {})
        value = per_day.get(today.isoformat())
        out.append({
            **habit_record(h),
            "today": entry_mark(h, value) if value is not None and value >= 0 else None,
            "streak": habit_streak(h, per_day, today),
        })
    return {"today": today.isoformat(), "dayStartHour": start_hour, "habits": out}


def entry_mark(h, value):
    rec = {"done": habit_done(h, value)}
    if h["type"] == 1:
        rec["amount"] = value / 1000
    else:
        rec["mark"] = MARKS.get(value, "unknown")
    return rec


@route("/api/v1/habits/entries", "each habit's entries, day by day", "from, to (default: the last 30 days), habit")
def habit_entries(ask):
    src = ask.src
    found, entries, start_hour = src.habits()
    notes = src.entry_notes
    first, last = day_range(ask, habit_day(ask.now, start_hour), back=29)
    only = ask.query("habit", "")
    if only and only not in {h["id"] for h in found}:
        raise BadRequest("no such habit")
    lo, hi = first.isoformat(), last.isoformat()
    out = []
    for order, h in enumerate(found):
        if only and h["id"] != only:
            continue
        for day, value in entries.get(h["id"], {}).items():
            if not (lo <= day <= hi) or not DAY.fullmatch(day) or value < 0:
                continue
            rec = {"habit": h["id"], "name": h["name"], "date": day, **entry_mark(h, value)}
            note = notes.get((h["id"], day))
            if note:
                rec["note"] = note
            out.append((day, order, rec))
    out.sort(key=lambda r: r[:2])
    return {"from": lo, "to": hi, "entries": [r for _, _, r in out]}


# ---- calendar ----------------------------------------------------------------------------------


@route("/api/v1/calendar", "events in a range, repeats worked out",
       f"from, to (default: today and the next 30 days; at most {MAX_CALENDAR_DAYS} days)")
def calendar(ask):
    cal = ask.src.calendar
    first, last = day_range(ask, ask.now.date(), back=0, ahead=30, most=MAX_CALENDAR_DAYS)
    events = []
    for o in cal.between(first, last) if cal.ready else []:
        if o["allDay"]:
            start, end = o["start"].date().isoformat(), o["end"].date().isoformat()
        else:
            start, end = local(o["start"]), local(o["end"])
        events.append({
            "title": o["title"], "calendar": o["calendar"], "allDay": o["allDay"], "start": start, "end": end,
            "location": o.get("location", ""), "description": o.get("description", ""),
        })
    calendars = sorted(({"name": c["name"], "color": c["color"]} for c in cal.calendars.values()), key=lambda c: c["name"])
    return {"from": first.isoformat(), "to": last.isoformat(), "ready": cal.ready, "calendars": calendars,
            "events": events}


# ---- money -------------------------------------------------------------------------------------


def month_start_day(doc):
    settings = read_settings(doc)
    day = settings.get("startDay")
    return day if isinstance(day, int) and 1 <= day <= 31 else 1


def read_settings(doc):
    settings = doc.get("settings")
    if isinstance(settings, str):
        import json

        try:
            settings = json.loads(settings)
        except ValueError:
            settings = None
    return settings if isinstance(settings, dict) else {}


def epoch_day(value):
    """The wallet's days since 1970 as a day, or None."""
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    try:
        return (date(1970, 1, 1) + timedelta(days=value)).isoformat()
    except OverflowError:
        return None


def balance_record(w, a, kind=None):
    bal = w.balance(a)
    found = {"id": a.get("id"), "name": text(a.get("name"))}
    if kind is not None:
        found["kind"] = kind
    found.update({
        "currency": text(a.get("currency"), w.base), "balanceCents": bal, "balanceBaseCents": w.in_base(bal, a.get("currency")),
        "inNetWorth": bool(a.get("includeInTotal", True)), "archived": bool(a.get("archived")), "note": text(a.get("note")),
    })
    return found


def holding_record(w, h, today):
    v = w.holding_value(h, today)
    cost = v["costCents"]
    cost_base = w.in_base(cost, text(h.get("currency"), w.base)) if cost is not None else None
    return {
        "id": h.get("id"), "name": text(h.get("name")), "kind": HOLDING_KINDS.get(h.get("kind"), "other"),
        "symbol": text(h.get("symbol")) or None, "units": v["units"], "price": v["price"], "priceDay": v["priceDay"],
        "valuedOn": v["valuedOn"], "currency": v["currency"], "valueCents": v["valueCents"], "valueBaseCents": v["valueBaseCents"],
        "costCents": cost, "gainBaseCents": v["valueBaseCents"] - cost_base if cost_base is not None else None,
        "inNetWorth": bool(h.get("includeInTotal", True)), "archived": bool(h.get("archived")), "note": text(h.get("note")),
    }


def owed(people):
    """What people owe you, and what you owe them (below 0), in the base currency: everyone not archived."""
    kept = [p["balanceBaseCents"] for p in people if not p["archived"]]
    return {"toYouCents": sum(c for c in kept if c > 0), "byYouCents": sum(c for c in kept if c < 0)}


@route("/api/v1/money", "accounts, people and holdings with balances and values, net worth, categories, budgets, repeating bills, "
       "savings plans")
def money(ask):
    w = Wallet(ask.src.wallet())
    today = ask.now.date()
    accounts = [balance_record(w, a, ACCOUNT_KINDS.get(a.get("kind"), "savings")) for a in w.accounts]
    people = [balance_record(w, p) for p in w.people]
    holdings = [holding_record(w, h, today) for h in w.holdings]
    worth = w.net_worth(today, every_bill=True)
    categories = []
    for c in w.categories.values():
        name, parent = w.category(c.get("id"))
        categories.append({"id": c.get("id"), "name": name, "type": CATEGORY_TYPES.get(c.get("type"), "expense"),
                           "parent": parent, "active": bool(c.get("active", True))})
    budgets = [{"category": w.category(b.get("categoryId"))[0] if b.get("categoryId") is not None else None,
                "amountCents": number(b.get("amountCents"))} for b in listed(w.doc, "budgets")]
    recurring = []
    for r in listed(w.doc, "recurring"):
        if not w.in_use(r):
            continue
        start = r.get("startEpochDay")
        recurring.append({
            "type": BILL_TYPES.get(r.get("type"), "expense"), "amountCents": number(r.get("amountCents")),
            "currency": text(r.get("currency"), w.base), "category": w.category(r.get("categoryId"))[0],
            "account": w.account_names.get(r.get("accountId")), "note": text(r.get("note")),
            "starts": epoch_day(start),
            "repeats": {"kind": text(r.get("repeatKind")), "value": number(r.get("repeatValue"), 1), "every": number(r.get("every"), 1)},
            "times": number(r.get("times")) or None, "made": number(r.get("generated")),
        })
    deposits = listed(w.doc, "deposits")
    savings = [{
        "id": p.get("id"), "name": text(p.get("name")), "targetCents": number(p.get("targetCents")), "currency": text(p.get("currency"), w.base),
        "savedCents": number(p.get("startCents")) + sum(number(d.get("amountCents")) for d in deposits if d.get("planId") == p.get("id")),
        "account": w.account_names.get(p.get("accountId")), "note": text(p.get("note")),
    } for p in listed(w.doc, "plans")]
    return {
        "currency": w.base,
        "monthStartsOn": month_start_day(w.doc),
        "netWorth": worth,
        "accounts": accounts,
        "people": people,
        "owed": owed(people),
        "holdings": holdings,
        "categories": sorted(categories, key=lambda c: (c["type"], c["parent"] or c["name"], c["parent"] is not None, c["name"])),
        "budgets": budgets,
        "recurring": recurring,
        "savings": savings,
        "ledgers": [{"id": k, "name": text(x.get("name")), "archived": x.get("archived") is True}
                    for k, x in {x.get("id"): x for x in w.ledgers}.items()],
        "rates": {code: rate for code, rate in w.rates.items() if isinstance(code, str)},
    }


def split_of(w, bill, own, owes):
    """A split bill's parts, each with its category, its amount in the bill's currency and your own part
    of it in the base currency; and a shared bill's shares, what each person owes you for it. Neither
    for a bill that has none."""
    found = {}
    parts = w.split.parts.get(bill.get("id"))
    if parts:
        mine = dict(own)
        found["parts"] = [{
            "categoryId": cid, "category": w.category(cid)[0], "parentCategory": w.category(cid)[1],
            "amountCents": number(cents), "ownBaseCents": mine.get(cid, 0),
        } for cid, cents in parts]
    shares = w.split.shares.get(bill.get("id"))
    if shares and bill.get("type") == 0 and bill.get("accountId") not in w.person_ids:
        theirs = dict(owes)
        found["shares"] = [{"personId": pid, "person": w.account_names.get(pid), "amountCents": number(cents),
                            "baseCents": theirs.get(pid, 0)} for pid, cents in shares]
    return found


def ledgers_param(ask, w):
    """The ledgers asked for by `ledger`, ids with commas between, or None when none were."""
    found = ask.query("ledger", "")
    if not found:
        return None
    if not LEDGER_IDS.fullmatch(found):
        raise BadRequest("ledger must be ledger ids, as 1,3")
    ids = {int(x) for x in found.split(",")}
    if not ids <= set(w.ledger_names):
        raise BadRequest("no such ledger")
    return ids


@route("/api/v1/money/transactions", "expenses, income and transfers in a range, with totals",
       "from, to (default: the last 30 days), ledger (default: every ledger not archived); or id, for one transaction "
       "whenever it was")
def transactions(ask):
    w = Wallet(ask.src.wallet())
    one = ask.query("id", "")
    if one:
        bills = [b for b in w.bills if str(b.get("id")) == one]
        at = moment(bills[0]["atMillis"]) if bills else None
        first = last = date.fromisoformat(at[:10]) if at else ask.now.date()
    else:
        first, last = day_range(ask, ask.now.date(), back=29)
        lo, hi = ms_at(first), ms_at(last + timedelta(days=1))
        # An archived ledger's bills only when that ledger is asked for, as the wallet's Reports and
        # Search count one only once it is picked (xrnwal's docs/archived.md).
        picked = ledgers_param(ask, w)
        shown = w.in_use if picked is None else (lambda b: in_ledgers(b, picked))
        bills = sorted((b for b in w.bills if lo <= b["atMillis"] < hi and shown(b)), key=lambda b: b["atMillis"])
    out, spent, earned = [], 0, 0
    for b in bills:
        kind = BILL_TYPES.get(b.get("type"), "unknown")
        category, parent = w.category(b.get("categoryId"))
        in_base = bill_base_cents(b)
        own, owes = w.split.of(b)
        own_base = sum(cents for _, cents in own)
        rec = {
            "id": b.get("id"), "at": moment(b["atMillis"]), "type": kind,
            "amountCents": number(b.get("amountCents")), "currency": text(b.get("currency"), w.base), "baseCents": in_base,
            "category": category, "parentCategory": parent, "account": w.account_names.get(b.get("accountId")),
            "ledger": w.ledger_names.get(b.get("ledgerId")), "note": text(b.get("note")), "tags": w.tags.get(b.get("id"), []),
            "inBudget": bool(b.get("inBudget", True)), "repeating": b.get("recurringId") is not None,
            "hasPhoto": bool(b.get("photo")),
        }
        if kind == "transfer":
            rec["toAccount"] = w.account_names.get(b.get("toAccountId"))
            rec["feeCents"] = number(b.get("feeCents"))
        if isinstance(b.get("toAmountCents"), int):
            rec["toAmountCents"] = b["toAmountCents"]
        if kind in ("expense", "income"):
            rec["ownBaseCents"] = own_base
            rec.update(split_of(w, b, own, owes))
        if kind == "expense":
            spent += own_base
        elif kind == "income":
            earned += own_base
        out.append(rec)
    return {"from": first.isoformat(), "to": last.isoformat(), "currency": w.base,
            "totals": {"expenseCents": spent, "incomeCents": earned}, "transactions": out}


# ---- inventory ---------------------------------------------------------------------------------


@route("/api/v1/inventory", "everything in the home inventory, with what's on the shopping list and each item's history")
def inventory(ask):
    out = []
    for item in ask.src.inventory():
        use_by = daybook.use_by(item)
        out.append({
            "id": text(item.get("id")), "name": text(item.get("name")), "room": text(item.get("room")),
            "category": text(item.get("category")), "quantity": number(item.get("quantity")), "unit": text(item.get("unit")),
            "openedPercent": number(item.get("openedPercent"), None), "expires": text(item.get("expiryDate"), None),
            "useBy": use_by.isoformat() if use_by else None,
            "onShoppingList": daybook.on_buy_list(item, ask.now.date()),
            "restocksItself": bool(item.get("recurring")), "note": text(item.get("note")),
            "created": text(item.get("createdAt"), None), "updated": text(item.get("updatedAt"), None),
            "hasPhoto": bool(item.get("photo")),
            "history": [{
                "date": text(e.get("date")), "action": text(e.get("action")),
                "quantityBefore": number(e.get("quantityBefore"), None), "quantityAfter": number(e.get("quantityAfter"), None),
            } for e in listed(item, "history")],
        })
    out.sort(key=lambda i: (i["room"], i["category"], i["name"].lower()))
    return {"items": out}


# ---- cards ---------------------------------------------------------------------------------------


@route("/api/v1/cards", "xrnlrn's decks: their cards, and what is left of today in each")
def cards(ask):
    # Each deck's figures count the decks under it, as xrnlrn shows them.
    day, decks = ask.src.card_decks()
    return {"day": day, "decks": decks}


def card_count(decks):
    """Every card once: a deck's count has those of the decks under it, so only the topmost are added up."""
    names = {d["name"] for d in decks}
    def under_another(name):
        parts = name.split("::")
        return any("::".join(parts[:n]) in names for n in range(1, len(parts)))
    return sum(d["cards"] for d in decks if not under_another(d["name"]))


@route("/api/v1/cards/days", "cards answered day by day, what was left, and whether the day was done",
       "from, to (default: the last 30 days)")
def card_days(ask):
    first, last = day_range(ask, ask.now.date(), 29)
    rounds = ask.src.card_rounds(first, last)
    days = ask.src.card_days(first, last)
    # A day with nothing but rounds or steps has no line of its own in xrnlrn.
    alone = set(rounds) - {d["day"] for d in days}
    none = dict.fromkeys(("answered", "new", "again", "ms", "dueLeft", "newLeft"), 0)
    days = sorted(days + [{**none, "day": day, "done": False} for day in alone], key=lambda d: d["day"])
    return {"from": first.isoformat(), "to": last.isoformat(), "cards": card_count(ask.src.card_decks()[1]), "days": [{
        "day": d["day"], "answered": d["answered"], "new": d["new"], "again": d["again"], "minutes": round(d["ms"] / 60_000, 1),
        "dueLeft": d["dueLeft"], "newLeft": d["newLeft"], "done": d["done"], "rounds": rounds.get(d["day"], 0),
    } for d in days]}


# ---- songs ---------------------------------------------------------------------------------------


def insta_files(home):
    path = insta_db(home)
    return path, path + "-wal"


@route("/api/v1/songs", "the song-of-the-day list (xrnins): each day's song, and what's on hold")
def songs(ask):
    found, held = insta_songs(ask.src.home) if ask.owner else ([], [])
    out = [{
        "id": s["id"], "day": s["day"], "title": text(s["title"]), "artists": text(s["artists"]), "genre": text(s["genre"]),
        "added": moment(s["added"]) if s["added"] is not None else None,
    } for s in found]
    genres = {}
    for s in out:
        genres[s["genre"]] = genres.get(s["genre"], 0) + 1
    return {
        "latestDay": max((s["day"] for s in out), default=None),
        "genres": dict(sorted(genres.items(), key=lambda kv: -kv[1])),
        "songs": out,
        "onHold": [{"id": h["id"], "title": text(h["title"]), "artists": text(h["artists"]), "note": text(h["note"]),
                    "added": moment(h["added"]) if h["added"] is not None else None} for h in held],
    }


# ---- blocks ------------------------------------------------------------------------------------


@route("/api/v1/blocks", "xrnrule's blocks: what each covers, whether it's open, today's use, and the habits it waits for")
def blocks(ask):
    src = ask.src
    doc = src.rule_state()
    found, entries, start_hour = src.habits()
    day = habit_day(ask.now, start_hour)
    names = {h["id"]: h["name"] for h in found}
    out = []
    for b in dicts(doc.get("blocks")):
        view = block_view(b, doc, ask.now)
        out.append({
            "id": text(b.get("id")), "name": view["name"], "enabled": is_on(b, ms_of(ask.now)), "watching": view["watching"],
            "mode": text(b.get("mode"), "HABIT").lower(), "state": view["state"],
            "usedMs": view["usedMs"], "limitMs": view["limitMs"] or None,
            "opens": view["opens"], "opensLimit": view["opensLimit"] or None,
            "until": moment(view["until"]) if view["until"] else None, "caps": view["caps"],
            "apps": strings(b.get("targetPackages")), "sites": strings(b.get("targetSites")),
            "exceptSites": strings(b.get("exceptSites")), "desktopApps": strings(b.get("targetDesktopApps")),
            "needs": [{**n, "habitName": names.get(n["habit"])} for n in block_needs(b, doc, found, entries, day)],
        })
    out.sort(key=lambda b: b["name"].lower())
    return {"day": day.isoformat(), "blocks": out}


def strings(value):
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


@route("/api/v1/blocks/events", "what the devices logged: blocked opens, unlocks, habits done, breaks, changes to the rules",
       "from, to (default: the last 7 days; xrnrule keeps 120)")
def block_events(ask):
    src = ask.src
    first, last = day_range(ask, ask.now.date(), back=6)
    lo, hi = ms_at(first), ms_at(last + timedelta(days=1))
    names = {b.get("id"): text(b.get("name")) for b in dicts(src.rule_state().get("blocks"))}
    out = []
    for e in src.rule_events(lo):
        if e["at"] >= hi or text(e.get("t")) not in RULE_EVENT_KINDS:
            continue
        rec = {"at": moment(e["at"]), "type": e["t"], "device": text(e.get("d"), None)}
        if isinstance(e.get("block"), str):
            rec["blockId"] = e["block"]
            rec["block"] = names.get(e["block"])
        for key in RULE_EVENT_FIELDS:
            value = e.get(key)
            if isinstance(value, str) or (isinstance(value, (int, float)) and not isinstance(value, bool)):
                rec[key] = moment(value) if key == "start" else value
        out.append((e["at"], rec))
    out.sort(key=lambda r: r[0])
    return {"from": first.isoformat(), "to": last.isoformat(), "events": [r for _, r in out]}


def usage_days(doc):
    """{device: {day: use}} out of xrnrule's usage.json, only what has that shape."""
    days = doc.get("days") if isinstance(doc, dict) else None
    return {d: v for d, v in days.items() if isinstance(d, str) and isinstance(v, dict)} if isinstance(days, dict) else {}


def figures(value):
    """{key: ms} of whole, non-negative figures, most first."""
    if not isinstance(value, dict):
        return []
    found = [(k, ms) for k, ms in value.items()
             if isinstance(k, str) and isinstance(ms, int) and not isinstance(ms, bool) and ms >= 0]
    return sorted(found, key=lambda kv: (-kv[1], kv[0]))


@route("/api/v1/screen-time", "time per app and site, a day at a time, on each device that counts it (xrnrule: the laptop and the phone)",
       "from, to (default: the last 7 days; xrnrule keeps 120), device")
def screen_time(ask):
    first, last = day_range(ask, ask.now.date(), back=6)
    want = ask.query("device", "")
    doc = ask.src.rule_usage()
    names = doc.get("names") if isinstance(doc.get("names"), dict) else {}
    out = []
    for device, by_day in usage_days(doc).items():
        if want and device != want:
            continue
        for name, use in by_day.items():
            if not isinstance(name, str) or not DAY.fullmatch(name) or not isinstance(use, dict):
                continue
            try:
                day = date.fromisoformat(name)
            except ValueError:
                continue
            if not first <= day <= last:
                continue
            apps = figures(use.get("apps"))
            out.append({
                "day": name, "device": device, "totalMs": sum(ms for _, ms in apps),
                "apps": [{"id": a, "name": text(names.get(a), a), "ms": ms} for a, ms in apps],
                "sites": [{"host": h, "ms": ms} for h, ms in figures(use.get("sites"))],
            })
    out.sort(key=lambda r: (r["day"], r["device"]))
    return {"from": first.isoformat(), "to": last.isoformat(), "days": out}


# ---- the hub's own log -------------------------------------------------------------------------


@route("/api/v1/events", "what apps reported to the hub, such as xrnmail's waiting counts",
       "from, to (default: the last 7 days), app")
def hub_events(ask):
    first, last = day_range(ask, ask.now.date(), back=6)
    app = ask.query("app", "")
    rows = ask.log.between(ask.user, ms_at(first), ms_at(last + timedelta(days=1)), app or None)
    for r in rows:
        r["at"] = moment(r["at"])
    return {"from": first.isoformat(), "to": last.isoformat(), "events": rows}



# ---- health ------------------------------------------------------------------------------------


def health_source(ask):
    rows, received = health.size(ask.log.db(ask.user)) if ask.log else (0, None)
    return {"from": "xrnfit", "records": rows, "updated": moment(received) if received else None}


def sleep_record(day, source, start, end, stages):
    return {
        "day": day, "start": moment(start), "end": moment(end), "minutes": health.stage_minutes(start, end, stages)["minutes"],
        "source": source, "stages": [{"start": moment(lo), "end": moment(hi), "stage": name} for lo, hi, name in stages],
    }


def weighing(at, kg, impedance, source=None, body=None, rid=None):
    rec = {"at": moment(at), "kg": kg}
    if impedance is not None:
        rec["impedance"] = impedance
    if source is not None:
        rec["source"] = source
    if body:
        rec["body"] = body
    if rid is not None:  # with its source, what POST /api/health/delete takes
        rec["id"] = rid
    return rec


@route("/api/v1/health", "today's steps, distance and active energy, last night's sleep, heart rate, the latest "
       "weight, SpO2 and stress, the goals xrnfit keeps, "
       "and how much is kept")
def health_now(ask):
    db = ask.log.db(ask.user)
    today = ask.now.date()
    day = today.isoformat()
    yesterday = (today - timedelta(days=1)).isoformat()
    sessions = health.sleep_sessions(db, yesterday, day)
    nights = [s for s in sessions if s[0] == day] or [s for s in sessions if s[0] == yesterday]
    night = max(nights, key=lambda s: health.stage_minutes(s[2], s[3], s[4])["minutes"], default=None)
    last_beat = health.latest(db, "heart_rate")
    resting = health.latest_resting(db)
    heart = None
    if last_beat or resting is not None:
        heart = {"latest": {"at": moment(last_beat[0]), "bpm": health.whole(last_beat[1])} if last_beat else None,
                 "resting": resting}
    weight = health.latest(db, "weight")
    if weight:
        weight = weighing(weight[0], health.whole(weight[1]), health.impedance_of(weight[2]), body=health.body_of(weight[2]))
    spo2, stress = health.latest(db, "spo2"), health.latest(db, "stress")
    today_sums = health.days(db, day, day).get(day, {})
    return {
        "today": day,
        **{key: today_sums.get(key) for key in ("steps", "distance", "activeEnergy")},
        "sleep": sleep_record(*night) if night else None,
        "heartRate": heart,
        "weight": weight,
        "spo2": {"at": moment(spo2[0]), "percent": health.whole(spo2[1])} if spo2 else None,
        "stress": {"at": moment(stress[0]), "level": health.whole(stress[1])} if stress else None,
        "held": health.held(db),
        "goals": health.goals(db),
    }


@route("/api/v1/health/days", "steps, distance, active energy, sleep, heart rate, weight, SpO2 and stress, day by day",
       f"from, to (default: the last 30 days; at most {MAX_HEALTH_DAYS} days)")
def health_days(ask):
    first, last = day_range(ask, ask.now.date(), back=29, most=MAX_HEALTH_DAYS)
    found = health.days_of(ask.log, ask.user, first.isoformat(), last.isoformat())
    out = []
    day = first
    while day <= last:
        rec = found.get(day.isoformat()) or health.blank_day()
        sleep = rec["sleep"]
        if sleep:
            sleep = {**sleep, "start": moment(sleep["start"]), "end": moment(sleep["end"])}
        out.append({"date": day.isoformat(), "steps": rec["steps"], "sleep": sleep, "heartRate": rec["heartRate"],
                    "weightKg": rec["weightKg"], "spo2": rec["spo2"], "stress": rec["stress"],
                    "distance": rec["distance"], "activeEnergy": rec["activeEnergy"]})
        day += timedelta(days=1)
    return {"from": first.isoformat(), "to": last.isoformat(), "days": out}


@route("/api/v1/health/heart-rate", "every heart-rate sample",
       f"from, to (default: today; at most {MAX_HEART_DAYS} days)")
def health_heart_rate(ask):
    first, last = day_range(ask, ask.now.date(), back=0, most=MAX_HEART_DAYS)
    samples = health.heart_rate(ask.log.db(ask.user), first.isoformat(), last.isoformat())
    return {"from": first.isoformat(), "to": last.isoformat(),
            "samples": [{"at": moment(at), "bpm": bpm} for at, bpm in samples]}


@route("/api/v1/health/spo2", "every SpO2 sample", f"from, to (default: today; at most {MAX_HEART_DAYS} days)")
def health_spo2(ask):
    first, last = day_range(ask, ask.now.date(), back=0, most=MAX_HEART_DAYS)
    found = health.samples(ask.log.db(ask.user), "spo2", first.isoformat(), last.isoformat())
    return {"from": first.isoformat(), "to": last.isoformat(),
            "samples": [{"at": moment(at), "percent": value} for at, value in found]}


@route("/api/v1/health/stress", "every stress sample", f"from, to (default: today; at most {MAX_HEART_DAYS} days)")
def health_stress(ask):
    first, last = day_range(ask, ask.now.date(), back=0, most=MAX_HEART_DAYS)
    found = health.samples(ask.log.db(ask.user), "stress", first.isoformat(), last.isoformat())
    return {"from": first.isoformat(), "to": last.isoformat(),
            "samples": [{"at": moment(at), "level": value} for at, value in found]}


@route("/api/v1/health/steps", "steps summed in buckets of a few minutes, from each day's midnight",
       f"from, to (default: today), every (minutes, 1-1440, default 60; at most {MAX_STEP_BUCKETS} buckets)")
def health_steps(ask):
    first, last = day_range(ask, ask.now.date(), back=0, most=MAX_HEALTH_DAYS)
    asked = ask.query("every", "60")
    if not asked.isdigit() or not 1 <= int(asked) <= 1440:
        raise BadRequest("every must be whole minutes from 1 to 1440")
    every = int(asked)
    days = (last - first).days + 1
    if days * math.ceil(1440 / every) > MAX_STEP_BUCKETS:
        raise BadRequest(f"at most {MAX_STEP_BUCKETS} buckets at once: fewer days, or a bigger every")
    found = health.step_buckets(ask.log.db(ask.user), first.isoformat(), last.isoformat(), every)
    return {"from": first.isoformat(), "to": last.isoformat(), "every": every,
            "buckets": [[at, steps] for at, steps in found]}


@route("/api/v1/search", "everything found by its words: calendar, money, home, habits, bookmarks, open tabs, photos, songs",
       "q (what to find), source (one of them alone), limit (results a source: 5, or 50 with source, the most)")
def searched(ask):
    return search.endpoint(ask)


@route("/api/v1/health/sleep", "each sleep with its stages", "from, to (default: the last 30 days)")
def health_sleep(ask):
    first, last = day_range(ask, ask.now.date(), back=29)
    sessions = health.sleep_sessions(ask.log.db(ask.user), first.isoformat(), last.isoformat())
    return {"from": first.isoformat(), "to": last.isoformat(), "sessions": [sleep_record(*s) for s in sessions]}


@route("/api/v1/health/weight", "every weighing", "from, to (default: the last 365 days)")
def health_weight(ask):
    first, last = day_range(ask, ask.now.date(), back=364)
    found = health.weighings(ask.log.db(ask.user), first.isoformat(), last.isoformat())
    return {"from": first.isoformat(), "to": last.isoformat(), "weighings": [weighing(*w) for w in found]}


# ---- exchange rates ----------------------------------------------------------------------------


@route("/api/v1/rates", "the newest day's exchange rates, how much of each currency one US dollar buys "
       "(xrnwal's server fetches them once a day; day null before the first)")
def rates(ask):
    found = ask.src.exchange_rates()
    if found is None:
        return {"day": None, "source": None, "usd": {}}
    usd = {code: rate for code, rate in found["usd"].items()
           if isinstance(rate, (int, float)) and not isinstance(rate, bool) and rate > 0}
    return {"day": found["date"], "source": found["source"], "usd": usd}


# ---- weather -----------------------------------------------------------------------------------


@route("/api/v1/weather", "the weather now, by the hour for a day and by the day for a week, at the watch's place "
       "(place null before one is picked, now null when no source can be reached)")
def weather_now(ask):
    where = weather.place(ask.log.db(ask.user))
    if where is None:
        return {"place": None}
    try:
        found = weather.FORECASTS.short(where)
    except weather.Unreached:
        found = {"fetched": None, "timezone": None, "now": None, "hours": [], "days": [], "source": weather.SOURCE}
    return {"place": where, **found}


@route("/api/v1/forecast", "every place kept: now, 48 hours, 14 days, the air, the warnings in force and its radar; "
       "and the notices to show")
def forecast(ask):
    db = ask.log.db(ask.user)
    kept, watch = weather.places(db), weather.place(db)
    weather.FORECASTS.refresh([where for where in kept["places"] if not weather.FORECASTS.ready(where)])
    found = []
    for where in kept["places"]:
        try:
            found.append(weather.FORECASTS.weather(where))
        except weather.Unreached:
            found.append({"id": weather.key_of(where), **where, "fetched": None, "now": None, "hours": [], "days": [],
                          "warnings": []})
    return {"version": kept["version"], "watch": weather.key_of(watch) if watch else None, "places": found,
            "settings": kept["notices"], "notices": wx_notices.waiting(db, weather.FORECASTS.clock())}


@route("/api/v1/forecast/detail", "one place kept, in columns: every hour of the fortnight, the air's hours and what each "
       "model says by itself (hours null when no source can be reached)", "place (its id)")
def forecast_detail(ask):
    wanted = ask.query("place", "")
    where = next((w for w in weather.places(ask.log.db(ask.user))["places"] if weather.key_of(w) == wanted), None)
    if where is None:
        raise BadRequest("place must be the id of one kept")
    try:
        return weather.FORECASTS.detail(where)
    except weather.Unreached:
        return {"id": wanted, "timezone": None, "fetched": None, "hours": None, "air": None, "models": []}


@route("/api/v1/weather/places", "places named like the words, for picking the weather's (from Open-Meteo; "
       "places null when it can't be reached)", f"q (2 to {weather.MAX_QUERY} characters)")
def weather_places(ask):
    query = weather.query_of(ask.query("q", ""))
    if query is None:
        raise BadRequest(f"q must be 2 to {weather.MAX_QUERY} characters")
    try:
        return {"places": weather.FORECASTS.search(query)}
    except weather.Unreached:
        return {"places": None}


@route("/api/v1/weather/scores", "how near each source's forecasts came over the last 30 days, at the nearest station "
       "to each place kept")
def weather_scores(ask):
    scores = weather.FORECASTS.scores
    names = {"blend": "Blend", "bom": weather.BUREAU, **wx_sources.MODEL_NAMES}
    return {"names": names, "places": [
        {"id": weather.key_of(where), "name": where["name"], **scores.table(weather.key_of(where), ask.now.date().isoformat())}
        for where in (weather.places(ask.log.db(ask.user))["places"] if scores else [])]}


@route("/api/v1/radar", "the last hour of rain radar nearest a place, as the names of its pictures and map layers, "
       "each at /api/v1/radar/<name> (frames null when it can't be reached)", "lat, lon, km (64, 128 or 256; 128)")
def radar(ask):
    try:
        lat, lon = weather.coordinate(float(ask.query("lat", "")), 90), weather.coordinate(float(ask.query("lon", "")), 180)
    except ValueError:
        lat = lon = None
    size = {str(km): size for size, km in wx_sources.RADAR_KM.items()}.get(ask.query("km", "128"))
    if lat is None or lon is None or size is None:
        raise BadRequest("lat and lon must be a place's, and km 64, 128 or 256")
    near = weather.FORECASTS.atlas.radar(lat, lon)
    if near is None:
        return {"id": None, "frames": []}
    towns = weather.FORECASTS.atlas.towns(near["lat"], near["lon"], wx_sources.RADAR_KM[size])
    try:
        return {**wx_radar.RADAR.doc(near, size), "towns": towns}
    except weather.Unreached:
        return {**near, "km": wx_sources.RADAR_KM[size], "layers": [], "frames": None, "towns": towns}
