"""Search everything: one box over the calendar, money, the home inventory, habits, bookmarks, open
tabs, photos and songs, at /api/v1/search (docs/search.md has the whole plan, docs/api.md the answer).

What a query means and what comes first is find.py's. Here is what each service has to find, read
through sources.py like everything else, and how each thing is named in an answer.

The index is in memory only: each source's things with their words folded, built when it is first
asked for (or by the background pass after a start) and again only once its files have changed,
looked at no more than once a second. A request never waits for another one's reading: it answers
with what there was before, or without that source, and says `ready: false`.

What was typed is never kept and never logged, here or in xrnhub.py's log lines: an error says which
source failed and how, not on what.
"""
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import unquote, urlsplit

from . import api, daybook, find, ical
from .sources import RACY_S, Unreadable, file_stamp, insta_db, insta_songs

CHECK_S = 1  # a source's files are looked at this often, however fast someone types
REST = 10  # and read again no sooner than this many times as long as the last reading took
CALENDAR_AGE_S = 60  # a search finding the last sweep older than this starts another
GROUP = 5  # results a source, in an answer with all of them
MOST = 50  # and at most, with one source asked for
MAX_TEXT = 1000  # past this it's no query but a paste gone wrong; find.MAX_QUERY of it count
MAX_ITEMS = 50_000  # things kept a source, the newest
MAX_URL = 8192  # xrnmark's own limit on an address it opens
WEB_ADDRESS = re.compile(r"https?://[^\s\x00-\x1f\x7f]+", re.I)
UID = re.compile(r"[^\x00-\x1f\x7f]{1,255}")
ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
ALBUM = re.compile(r"[0-9a-f]{32}")
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
               "December")
REPEATS = {"DAILY": "Daily", "WEEKLY": "Weekly", "EVERY_N_DAYS": "Every few days", "MONTHLY": "Monthly", "YEARLY": "Yearly"}
SYMBOLS = {"AUD": "$", "CAD": "$", "CNY": "¥", "EUR": "€", "GBP": "£", "HKD": "HK$", "INR": "₹", "JPY": "¥", "KRW": "₩",
           "NZD": "$", "SGD": "$", "THB": "฿", "TWD": "NT$", "USD": "$", "VND": "₫"}
NO_CENTS = {"VND", "JPY", "KRW"}


# ---- how things read -----------------------------------------------------------------------------------


def joined(*parts):
    return " · ".join(p for p in parts if p)


def day_words(day, today):
    """"Tue 16 Dec", or "16 Dec 2024" once it's another year's and not just around the corner."""
    if day.year == today.year or abs((day - today).days) <= 60:
        return f"{DAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}"
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def range_words(first, last):
    """An album's days: "13 Jun 2025", "13–20 Jun 2025", "Jun – Aug 2025", "Dec 2024 – Jan 2025"."""
    if not first or not last:
        return ""
    a, b = MONTHS[first.month - 1], MONTHS[last.month - 1]
    if first == last:
        return f"{first.day} {a} {first.year}"
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}–{last.day} {a} {first.year}"
    return f"{a} – {b} {last.year}" if first.year == last.year else f"{a} {first.year} – {b} {last.year}"


def cash(cents, currency, base, sign=""):
    """An amount as the wallet writes it: "−$24.50", "₫45,000". Another currency's dollars say whose."""
    symbol = SYMBOLS.get(currency) or f"{currency} "
    if symbol == "$" and currency != base:
        symbol = f"{currency[:2]}$"
    value = abs(cents)
    digits = f"{value // 100:,}" if currency in NO_CENTS and value % 100 == 0 else f"{value // 100:,}.{value % 100:02d}"
    return f"{sign or ('−' if cents < 0 else '')}{symbol}{digits}"


def quantity(value):
    value = daybook.number(value)
    return str(int(value)) if value == int(value) else f"{value:g}"


def whole_cents(value):
    """An amount from the wallet's file in whole cents, 0 for anything that isn't one."""
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) < 1e15 else 0


def clock_time(ms):
    """Epoch milliseconds as a naive local datetime, or None past what a clock can say."""
    try:
        return datetime.fromtimestamp(ms / 1000) if isinstance(ms, (int, float)) and not isinstance(ms, bool) else None
    except (OverflowError, ValueError, OSError):
        return None


# ---- each source ------------------------------------------------------------------------------------------


class Source:
    """What one service has to find. stamp() says, cheaply, whether its files are as they were: None
    when it isn't set up. items() reads them; show() is one result, as an answer gives it."""

    name = ""

    def __init__(self, src):
        self.src = src

    def files(self):
        return ()

    def stamp(self, now):
        stamps = tuple(file_stamp(p) for p in self.files())
        return stamps if any(stamps) else None

    def items(self, now):
        return []

    def show(self, it, now):
        return {}


class Calendar(Source):
    """The events' files, as the background sweep last found them. A file's things are worked out
    once and kept until it changes, or until a repeating event in it is over and its next time comes."""

    name = "calendar"

    def __init__(self, src):
        super().__init__(src)
        self.known = {}  # path -> (the sweep's own pair for it, its items, when they need working out again)
        self.due = None

    def stamp(self, now):
        # The time a repeat is over is part of it: `due` moves on as it is read again.
        return (self.src.calendar.version, self.due is not None and now >= self.due)

    def items(self, now):
        parsed, _ = self.src.calendar.files()
        known, found = {}, []
        for path, pair in parsed.items():
            hit = self.known.get(path)
            if not hit or hit[0] is not pair or (hit[2] is not None and now >= hit[2]):
                hit = (pair, *self.file_items(path, pair[1], now))
            known[path] = hit
            found += hit[1]
        self.known = known
        self.due = min((hit[2] for hit in known.values() if hit[2] is not None), default=None)
        return found

    def file_items(self, path, events, now):
        """([Item], when one of them moves on). A series is one thing, at the next time it's on; a time of
        it changed on its own counts as the series', unless it was given another title."""
        series = {e.get("uid"): e for e in events if e.get("rrule") and "recurrence_id" not in e}
        moved, alone = {}, []
        for e in events:
            master = series.get(e.get("uid"))
            if master is not None and e is not master and "recurrence_id" in e and find.fold(e["title"]) == find.fold(master["title"]):
                moved.setdefault(e["uid"], []).append(e)
            else:
                alone.append(e)
        found, due = [], None
        for e in alone:
            repeats = bool(e.get("rrule"))
            times = [t for t in (ical.coming(x, now) for x in ([e, *moved.get(e.get("uid"), ())] if repeats else [e])) if t]
            if not times:
                continue
            ahead = [t for t in times if t[1] > now or t[0] >= now]
            lo, hi = min(ahead) if ahead else max(times)
            if repeats and ahead:
                over = max(hi, lo + timedelta(minutes=1))
                due = over if due is None else min(due, over)
            last = (hi - timedelta(microseconds=1) if hi > lo else hi).date()
            uid = e.get("uid") or ""
            key = f"{e['calendar']}/{uid or path.rsplit('/', 1)[-1]}" + (f"@{lo:%Y%m%dT%H%M}" if "recurrence_id" in e else "")
            found.append(find.item(
                key, e["title"], (e.get("location"), e.get("description")), rank="event", at=lo, days=(lo.date(), last),
                ref=(uid, e["calendar"], e["all_day"], lo)))
        return found, due

    def show(self, it, now):
        uid, folder, all_day, lo = it.ref
        calendars = self.src.calendar.files()[1]
        when = lo.date().isoformat() if all_day else api.local(lo)
        time_of_day = "" if all_day else f" {lo:%H:%M}"
        opens = {"app": "xrncal", "verb": "event", "uid": uid, "at": when} if UID.fullmatch(uid) else {
            "app": "xrncal", "verb": "day", "at": when}
        return {"kind": "event", "sub": joined(day_words(lo.date(), now.date()) + time_of_day,
                                               calendars.get(folder, {}).get("name", folder)),
                "when": when, "open": opens}


def readable(src, path):
    """Raises Unreadable for a JSON file that can't be read, which its reader takes for an empty one: what was
    found in it before still stands."""
    if src.cached_json(path) is None:
        raise Unreadable(path)


class Money(Source):
    """xrnwal's bills, accounts, savings plans and repeating bills: an archived ledger's bills and
    repeating bills aren't searched, as the wallet's own Search leaves them out until that ledger is
    picked (its docs/archived.md)."""

    name = "money"

    def files(self):
        return (self.src.path("xrnwal", "state.json"),)

    def items(self, now):
        readable(self.src, self.files()[0])
        w = api.Wallet(self.src.wallet())
        doc, found, newest = w.doc, [], {}
        named = {cid: [n for n in w.category(cid) if n] for cid in w.categories}
        for b in w.bills:
            at = clock_time(b["atMillis"])
            if at is None or b.get("id") is None or not w.in_use(b):
                continue
            title, fields = self.called(w, b, named)
            found.append(find.item(
                f"bill/{b['id']}", title, [*fields, *w.tags.get(b["id"], ())], rank="dated", at=at, days=at.date(),
                cents=whole_cents(b.get("amountCents")), ref=("bill", w, b)))
            if b.get("recurringId") is not None and b["atMillis"] >= newest.get(b["recurringId"], b)["atMillis"]:
                newest[b["recurringId"]] = b
        for r in api.listed(doc, "recurring"):
            if not w.in_use(r):
                continue
            title, fields = self.called(w, r, named)
            found.append(find.item(f"repeat/{r.get('id')}", title, fields, cents=whole_cents(r.get("amountCents")),
                                   ref=("repeat", w, r, newest.get(r.get("id")))))
        for a in w.accounts:
            found.append(find.item(f"account/{a.get('id')}", api.text(a.get("name")), (api.text(a.get("note")),),
                                   rank="named", ref=("account", w, a)))
        for p in api.listed(doc, "plans"):
            found.append(find.item(f"plan/{p.get('id')}", api.text(p.get("name")), (api.text(p.get("note")),),
                                   rank="named", ref=("plan", w, p)))
        return found

    def called(self, w, bill, named):
        """(a bill's title, its other fields' names): its note, or without one what it was spent on."""
        category = named.get(bill.get("categoryId"), [])
        accounts = [w.account_names.get(bill.get(k)) for k in ("accountId", "toAccountId")]
        note = api.text(bill.get("note")).strip()
        if note:
            return note, [*category, *accounts]
        if category:
            return category[0], [*category[1:], *accounts]
        return api.BILL_TYPES.get(bill.get("type"), "bill").capitalize(), accounts

    def show(self, it, now):
        kind, w, rec, *more = it.ref
        rid = str(rec.get("id"))
        opens = {"app": "xrnwal", "verb": kind, "id": rid} if ID.fullmatch(rid) else None
        currency = api.text(rec.get("currency"), w.base)
        if kind == "account":
            return {"kind": kind, "sub": joined("Account", "Archived" if rec.get("archived") else ""),
                    "figure": cash(w.balance(rec), currency, w.base), "open": opens}
        if kind == "plan":
            return {"kind": kind, "sub": "Savings plan", "figure": cash(whole_cents(rec.get("targetCents")), currency, w.base),
                    "open": opens}
        category, _ = w.category(rec.get("categoryId"))
        paid = w.account_names.get(rec.get("accountId"))
        into = w.account_names.get(rec.get("toAccountId")) if rec.get("type") == 2 else None
        figure = cash(whole_cents(rec.get("amountCents")), currency, w.base, {0: "−", 1: "+"}.get(rec.get("type"), ""))
        rest = joined(category if category != it.title else "", f"{paid} → {into}" if paid and into else paid)
        if kind == "repeat":
            # It has no page of its own: the newest bill it made stands for it.
            last = str(more[0].get("id")) if more[0] else ""
            return {"kind": kind, "sub": joined(REPEATS.get(rec.get("repeatKind"), "Repeats"), rest), "figure": figure,
                    "open": {"app": "xrnwal", "verb": "bill", "id": last} if ID.fullmatch(last) else None}
        return {"kind": kind, "sub": joined(day_words(clock_time(rec["atMillis"]).date(), now.date()), rest), "figure": figure,
                "when": api.moment(rec["atMillis"]), "open": opens}


class Home(Source):
    """xrnhome's items."""

    name = "home"

    def files(self):
        return (self.src.path("xrnhome", "state.json"),)

    def items(self, now):
        readable(self.src, self.files()[0])
        return [find.item(str(i.get("id")), api.text(i.get("name")),
                          [api.text(i.get(k)) for k in ("room", "category", "note")], rank="named", ref=i)
                for i in self.src.inventory() if i.get("id") is not None]

    def show(self, it, now):
        i = it.ref
        held = joined_by_space(quantity(i.get("quantity")), api.text(i.get("unit")))
        return {"kind": "item", "sub": joined(api.text(i.get("room")), api.text(i.get("category"))),
                "figure": "To buy" if daybook.on_buy_list(i, now.date()) else held,
                "open": {"app": "xrnhome", "verb": "item", "id": it.id} if ID.fullmatch(it.id) else None}


def joined_by_space(*parts):
    return " ".join(p for p in parts if p)


class Habits(Source):
    """xrnloop's habits, archived ones too."""

    name = "habits"

    def files(self):
        path = self.src.path("xrnloop", "loop.sqlite")
        return path, path + "-wal"

    def items(self, now):
        return [find.item(h["id"], h["name"], (h["question"], h["description"]), rank="named", ref=h)
                for h in self.src.habits()[0]]

    def show(self, it, now):
        # Today's mark and the streak are read as they are now: the habits' own file is what changed last.
        h = it.ref
        _, entries, start_hour = self.src.habits()
        today = daybook.habit_day(now, start_hour)
        per_day = entries.get(h["id"], {})
        streak = daybook.habit_streak(h, per_day, today)
        return {"kind": "habit",
                # An emoji for a name says little alone, so its question comes with it.
                "sub": joined(h["question"] if not find.words(h["name"]) else "",
                              "Archived" if h["archived"] else self.today(h, per_day.get(today.isoformat()))),
                "figure": f"{streak} {'day' if streak == 1 else 'days'}" if streak else None,
                "open": {"app": "xrnloop", "verb": "habit", "id": it.id} if ID.fullmatch(it.id) else None}

    def today(self, h, value):
        if value is None or value < 0:
            return "Not yet"
        if value == daybook.SKIP:
            return "Skipped"
        if h["type"] == 1:
            return joined_by_space(quantity(value / 1000), h["unit"])
        return "Done" if daybook.habit_done(h, value) else "Missed"


def web_address(url):
    """(its host without "www.", the words of its host and path) of an http(s) address a browser may be
    told to open, or None for any other: javascript:, file:, one with a space or no host in it."""
    if len(url) > MAX_URL or not WEB_ADDRESS.fullmatch(url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if not host:
        return None
    host = host.removeprefix("www.")
    return host, f"{host} {unquote(parts.path, errors='replace')}"


class Bookmarks(Source):
    """The bookmarks xrnmark's browsers share."""

    name = "bookmarks"

    def files(self):
        return (self.src.path("xrnmark", "bookmarks.json"),)

    def items(self, now):
        found = []
        for b in self.src.bookmarks():
            page = web_address(b["url"])
            host, address = page or ("", "")
            # A title made of nothing would be a row with no name.
            found.append(find.item(
                b["id"], b["title"] or host or b["url"][:find.MAX_TITLE], (address, *(() if b["rooted"] else b["folders"])),
                rank="named", at=clock_time(b["added"]),
                ref=("bookmark", " / ".join(b["folders"]), host, b["url"] if page else None, b["added"])))
        return found

    def show(self, it, now):
        kind, sub, host, url, at = it.ref
        return {"kind": kind, "sub": sub, "figure": host or None, "when": api.moment(at),
                "open": {"app": "web", "verb": "open", "url": url} if url else None}


class Tabs(Bookmarks):
    """Every device's open tabs."""

    name = "tabs"

    def files(self):
        return (self.src.path("xrnmark", "tabs.json"),)

    def stamp(self, now):
        stamps = super().stamp(now)
        return (*stamps, now.toordinal()) if stamps else None  # a device goes unlisted by the day

    def items(self, now):
        found = []
        for t in self.src.tabs(int(now.timestamp() * 1000)):
            page = web_address(t["url"])
            host, address = page or ("", "")
            found.append(find.item(t["id"], t["title"] or host or t["url"][:find.MAX_TITLE], (address,), at=clock_time(t["seen"]),
                                   ref=("tab", t["device"], host, t["url"] if page else None, t["seen"])))
        return found


class Photos(Source):
    """xrnimg's albums and places by name, and its days by date. Anything else in a photo is for
    xrnimg's own search, which the answer's jump row opens."""

    name = "photos"

    def files(self):
        library, names = self.src.photo_files()
        return library, library + "-wal", names

    def stamp(self, now):
        stamps = super().stamp(now)
        return stamps if stamps and stamps[0] else None  # the place names alone are no library

    def items(self, now):
        doc, found = self.src.photos(), []
        for a in doc["albums"]:
            days = (a["first"], a["last"]) if a["first"] and a["last"] else None
            found.append(find.item(f"album/{a['id']}", a["title"], (a["description"],), rank="named", at=a["last"], days=days,
                                   ref=("album", a)))
        for p in doc["places"]:
            found.append(find.item(f"place/{p['id']}" if p["page"] else f"suburb/{p['id']}", p["name"], (p["region"], p["country"]),
                                   rank="named", ref=("place", p)))
        for day, count in doc["days"]:
            found.append(find.item(f"day/{day.isoformat()}", f"{day.day} {MONTH_NAMES[day.month - 1]} {day.year}", rank="dated", at=day,
                                   days=day, wordless=True, ref=("day", {"day": day, "count": count})))
        return found

    def show(self, it, now):
        kind, rec = it.ref
        out = {"kind": kind, "figure": f"{rec['count']:,}", "when": None}
        if kind == "album":
            out["sub"] = range_words(rec["first"], rec["last"])
            out["open"] = {"app": "xrnimg", "verb": "album", "id": rec["id"]} if ALBUM.fullmatch(str(rec["id"])) else None
        elif kind == "place":
            out["sub"] = ", ".join(p for p in (rec["region"], rec["country"]) if p and p != rec["name"])
            # A suburb has no page in xrnimg, whose places are cities: its search finds the photos. The
            # name goes along for the phone, where a place is only searched for.
            out["open"] = ({"app": "xrnimg", "verb": "place", "id": str(rec["id"]), "name": rec["name"]} if rec["page"]
                           else {"app": "xrnimg", "verb": "search", "q": rec["name"]})
        else:
            out["sub"] = DAYS[rec["day"].weekday()]
            out["when"] = rec["day"].isoformat()
            out["open"] = {"app": "xrnimg", "verb": "day", "day": out["when"]}
        return out


class Songs(Source):
    """xrnins' song of the day list and what's on hold: one person's, the server owner's."""

    name = "songs"

    def files(self):
        path = insta_db(self.src.home)
        return path, path + "-wal"

    def items(self, now):
        songs, holds = insta_songs(self.src.home)
        found = []
        for s in songs:
            at = clock_time(s["added"])
            found.append(find.item(f"song/{s['id']}", api.text(s["title"]), (api.text(s["artists"]), api.text(s["genre"])),
                                   rank="dated", at=at, days=at.date() if at else None, ref=("song", s)))
        for s in holds:
            at = clock_time(s["added"])
            found.append(find.item(f"hold/{s['id']}", api.text(s["title"]), (api.text(s["artists"]), api.text(s["note"])),
                                   rank="dated", at=at, days=at.date() if at else None, ref=("hold", s)))
        return found

    def show(self, it, now):
        kind, s = it.ref
        out = {"kind": kind, "when": api.moment(s["added"]), "sub": joined(api.text(s["artists"]), api.text(s.get("genre")))}
        if kind == "song":
            return {**out, "figure": f"Day {s['day']}", "open": {"app": "xrnins", "verb": "song", "id": str(s["id"])}}
        return {**out, "figure": "On hold", "open": {"app": "xrnins", "verb": "page"}}


KINDS = (Calendar, Money, Home, Habits, Bookmarks, Tabs, Photos, Songs)
NAMES = tuple(k.name for k in KINDS)
OWNERS = {"songs"}  # kept for the server's owner, not per user


# ---- the index ------------------------------------------------------------------------------------------


class Slot:
    """One source's index as last built."""

    def __init__(self, source):
        self.source = source
        self.lock = threading.Lock()  # held by the thread reading it again
        self.pool = None
        self.stamp = None
        self.checked = self.built = float("-inf")
        self.cost = 0  # seconds the last reading took
        self.error = None  # what the last reading failed on, so a file that stays damaged is logged once


class Finder:
    """One user's index, and the answers from it."""

    def __init__(self, src):
        self.src = src
        self.slots = {kind.name: Slot(kind(src)) for kind in KINDS}

    def pool(self, name, now):
        """[name]'s Pool, read again if its files have changed; None while its first reading is under way.
        One thread reads, the others go on with what there is, and nothing else in the hub waits: no lock
        here is held by, or shared with, anything but search."""
        slot = self.slots[name]
        if slot.pool is not None and time.monotonic() - slot.checked < CHECK_S:
            return slot.pool
        if name == "calendar" and not self.src.calendar.ready:
            return None
        if not slot.lock.acquire(blocking=False):
            return slot.pool
        try:
            self.read(slot, now)
        finally:
            slot.lock.release()
        return slot.pool

    def read(self, slot, now):
        clock, wall = time.monotonic(), time.time()
        stamp = slot.source.stamp(now)
        if slot.pool is not None:
            if stamp == slot.stamp:
                slot.checked = clock
                return
            if clock - slot.built < REST * slot.cost:
                return  # a library being filled changes all the time, and isn't read again all the time
        try:
            items = slot.source.items(now) if stamp is not None else []
        except (Unreadable, sqlite3.Error) as e:
            self.failed(slot, e)
            stamp = None  # being written, most likely: looked at again
        except Exception as e:  # noqa: BLE001 - one odd record mustn't take the other sources with it
            self.failed(slot, e)
        else:
            if len(items) > MAX_ITEMS:
                items = sorted(items, key=lambda it: it.at or 0, reverse=True)[:MAX_ITEMS]
            slot.pool = find.Pool(items)
            slot.error = None
            stamp = slot.source.stamp(now) if slot.source.name == "calendar" else stamp
        slot.pool = slot.pool or find.Pool()
        slot.stamp = stamp if settled(stamp, wall) else "again"
        slot.built = slot.checked = time.monotonic()
        slot.cost = slot.built - clock

    def failed(self, slot, e):
        # Which source and how; never the message, which can quote what's in the file.
        if slot.error != type(e).__name__:
            slot.error = type(e).__name__
            sys.stderr.write(f"search: {slot.source.name} not read: {slot.error}\n")

    def warm(self, owner, now=None):
        """Builds what hasn't been yet, so the first search after a start needn't, and keeps the calendar's
        repeats up to date. Run by the background pass."""
        now = now or datetime.now()
        for name, slot in self.slots.items():
            if (slot.pool is None or name == "calendar") and (owner or name not in OWNERS):
                self.pool(name, now)

    def answer(self, text, now, owner, source=None, limit=GROUP):
        started = time.monotonic()
        query = find.parse(text, now.date())
        self.src.calendar.freshen(CALENDAR_AGE_S)
        pools, ready = {}, True
        for name in (source,) if source else NAMES:
            if name in OWNERS and not owner:
                continue
            pool = self.pool(name, now)
            if pool is None:
                ready = False
            else:
                pools[name] = pool
        groups = find.search(pools, query, now, limit)
        return {
            "q": text,
            "ready": ready,
            "groups": [{"source": name, "count": count, "results": [self.result(name, it, points, query, now) for points, it in rows]}
                       for name, count, rows in groups],
            "top": find.top(groups, now),
            "jump": self.jumps(text, query) if not source else [],
            "took": round((time.monotonic() - started) * 1000),
        }

    def result(self, name, it, points, query, now):
        out = {"source": name, "kind": name, "id": it.id, "title": it.title[:find.MAX_TITLE], "sub": "", "figure": None,
               "when": None, "score": points, "marks": find.marks(it.title, query), "open": None}
        try:
            out.update(self.slots[name].source.show(it, now))
        except Exception as e:  # noqa: BLE001 - its row says less; the rest of the answer stands
            self.failed(self.slots[name], e)
        return out

    def jumps(self, text, query):
        """The apps whose own search finds more: xrnimg's, and xrnnote's, whose notes the hub can't read."""
        if not query:
            return []
        there = (("xrnimg", self.src.photo_files()[0]), ("xrnnote", self.src.path("xrnnote", "notes.sqlite")))
        typed = text.strip()[:find.MAX_QUERY]
        return [{"app": app, "verb": "search", "q": typed} for app, path in there if file_stamp(path)]


def settled(stamp, wall):
    """Whether a file changed long enough before it was read that a later change must show in its stamp."""
    stamps = [s for s in stamp or () if isinstance(s, tuple)]
    return all(abs(wall - s[0] / 1e9) > RACY_S for s in stamps)


making = threading.Lock()


def finder(src):
    """[src]'s Finder: one for as long as the hub runs."""
    with making:
        if src.finder is None:
            src.finder = Finder(src)
        return src.finder


def endpoint(ask):
    """GET /api/v1/search (api.py registers it)."""
    text = ask.query("q", "")
    if not text.strip():
        raise api.BadRequest("q is empty")
    if len(text) > MAX_TEXT:
        raise api.BadRequest(f"q is over {MAX_TEXT} characters")
    source = ask.query("source", "") or None
    if source and source not in NAMES:
        raise api.BadRequest(f"source must be one of {', '.join(NAMES)}")
    limit = ask.query("limit", "") or str(MOST if source else GROUP)
    if not re.fullmatch(r"[0-9]{1,3}", limit) or not 1 <= int(limit) <= MOST:
        raise api.BadRequest(f"limit must be from 1 to {MOST}")
    return finder(ask.src).answer(text, ask.now, ask.owner, source, int(limit))
