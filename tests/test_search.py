"""Search everything: what matches and in which order (tests/search_cases.json, which every port of
find.py runs too), what each service has to find, and who may ask."""
import base64
import concurrent.futures
import http.client
import io
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta
from unittest import mock
from urllib.parse import quote

import bcrypt

import support
from support import USER, habit, ics, make_calendar, make_home, make_insta, make_loops, make_marks, make_photos, make_wallet, ms

import xrnhub
from hublib import api, find, ical, login, search, tokens
from hublib.sources import Sources

NOW = datetime(2026, 12, 10, 10)
PW = "correct horse"
HABIT = "0123456789abcdef0123456789abcdef"
ALBUM = "a" * 32

with open(os.path.join(support.ROOT, "tests", "search_cases.json"), encoding="utf-8") as cases:
    CASES = json.load(cases)


def when(text):
    return None if text is None else datetime.fromisoformat(text)


def pools(things):
    """{source: Pool} of a set in search_cases.json."""
    found = {}
    for t in things:
        days = t.get("days")
        found.setdefault(t["source"], []).append(find.item(
            t["id"], t["title"], t.get("other", ()), rank=t.get("rank", ""), at=when(t.get("at")),
            days=tuple(when(d).date() for d in days) if days else None, cents=t.get("cents"),
            wordless=t.get("wordless", False)))
    return {source: find.Pool(items) for source, items in found.items()}


class Cases(unittest.TestCase):
    def test_folding(self):
        for text, folded in CASES["fold"]:
            self.assertEqual(find.fold(text), folded, text)

    def test_words(self):
        for text, words in CASES["words"]:
            self.assertEqual(find.words(text), words, text)

    def test_what_is_found_and_in_which_order(self):
        sets = {name: pools(things) for name, things in CASES["sets"].items()}
        for case in CASES["searches"]:
            with self.subTest(q=case["q"], set=case["set"]):
                now = when(case["now"])
                groups = find.search(sets[case["set"]], find.parse(case["q"], now.date()), now, case.get("limit", 5))
                self.assertEqual([[s, n, [[it.id, points] for points, it in rows]] for s, n, rows in groups], case["groups"])
                self.assertEqual(find.top(groups, now), case["top"])
                for source in {t.split(":")[0] for t in case["top"]}:
                    self.assertLessEqual(len([t for t in case["top"] if t.startswith(source + ":")]), 2)

    def test_what_is_bold(self):
        for case in CASES["marks"]:
            self.assertEqual(find.marks(case["title"], find.parse(case["q"], when(case["now"]).date())), case["marks"], case)

    def test_only_the_first_20_words_and_200_characters_count(self):
        pool = {"home": find.Pool([find.item("a", " ".join(f"w{i}x" for i in range(20)))])}
        typed = " ".join(f"w{i}x" for i in range(20))
        self.assertTrue(find.search(pool, find.parse(typed + " other", NOW.date()), NOW))
        self.assertTrue(find.search(pool, find.parse("w0x" + " " * 197 + "other", NOW.date()), NOW))
        self.assertFalse(find.search(pool, find.parse("w0x" + " " * 190 + "other", NOW.date()), NOW))

    def test_it_stands_alone(self):
        # The laptop's helper ships a copy of the one file.
        with open(find.__file__, encoding="utf-8") as f:
            for line in re.findall(r"^\s*(?:from|import) .*", f.read(), re.M):
                self.assertRegex(line, r"^(import (heapq|re|unicodedata)|from datetime import .*)$")


class NextTime(unittest.TestCase):
    def coming(self, *lines, now=NOW):
        return ical.coming(ical.parse_ics(ics(*lines))[0], now)

    def test_a_repeating_event_is_at_its_next_time(self):
        weekly = ("DTSTART:20200106T090000", "DTEND:20200106T100000", "RRULE:FREQ=WEEKLY", "SUMMARY:Class")
        self.assertEqual(self.coming(*weekly)[0], datetime(2026, 12, 14, 9))
        self.assertEqual(self.coming(*weekly, now=datetime(2026, 12, 14, 9, 30))[0], datetime(2026, 12, 14, 9))  # on now
        self.assertEqual(self.coming(*weekly, now=datetime(2026, 12, 14, 10))[0], datetime(2026, 12, 21, 9))
        self.assertEqual(self.coming(*weekly, "EXDATE:20261214T090000")[0], datetime(2026, 12, 21, 9))

    def test_one_that_is_over_is_at_its_last(self):
        self.assertEqual(self.coming("DTSTART:20200106T090000", "DTEND:20200106T100000", "RRULE:FREQ=DAILY;COUNT=3", "SUMMARY:x")[0],
                         datetime(2020, 1, 8, 9))
        self.assertEqual(self.coming("DTSTART:20200106T090000", "DTEND:20200106T100000",
                                     "RRULE:FREQ=WEEKLY;UNTIL=20200120T235959", "SUMMARY:x")[0], datetime(2020, 1, 20, 9))
        self.assertIsNone(self.coming("DTSTART:20200106T090000", "DTEND:20200106T100000", "RRULE:FREQ=DAILY;COUNT=1",
                                      "EXDATE:20200106T090000", "SUMMARY:x"))

    def test_a_birthday_on_29_february_is_found_years_ahead(self):
        self.assertEqual(self.coming("DTSTART;VALUE=DATE:20200229", "RRULE:FREQ=YEARLY", "SUMMARY:x")[0].date(), date(2028, 2, 29))

    def test_it_agrees_with_the_calendar(self):
        rng = random.Random(3)
        rules = ["FREQ=DAILY;INTERVAL=3", "FREQ=WEEKLY;BYDAY=MO,TH", "FREQ=WEEKLY;INTERVAL=2;BYDAY=FR", "FREQ=MONTHLY;BYDAY=2TU",
                 "FREQ=MONTHLY;BYMONTHDAY=-1", "FREQ=YEARLY", "FREQ=WEEKLY;UNTIL=20261220T000000Z", "FREQ=DAILY;COUNT=40"]
        for rule in rules:
            for _ in range(12):
                start = datetime(2026, rng.randint(1, 12), rng.randint(1, 28), rng.randint(0, 23))
                text = ics(f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{start + timedelta(hours=rng.randint(1, 30)):%Y%m%dT%H%M%S}",
                           f"RRULE:{rule}", "SUMMARY:x")
                event = ical.parse_ics(text)[0]
                times = [t for t in ical.occurrences(event, NOW.date() - timedelta(days=3), NOW.date() + timedelta(days=500))
                         if t[1] > NOW]
                found = ical.coming(event, NOW)
                if times:
                    self.assertEqual(found, min(times), (rule, start))
                elif found:
                    self.assertLessEqual(found[1], NOW, (rule, start))


class Home(unittest.TestCase):
    """A made-up home folder, and one user's Finder over it."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-search-")
        self.addCleanup(shutil.rmtree, self.home)

    def ask(self, q, owner=True, now=NOW, src=None, **params):
        if src is None:
            src = self.src = getattr(self, "src", None) or Sources(self.home, USER)
            if not src.calendar.ready:
                src.calendar.sweep()
        params = {"q": q, **{k: str(v) for k, v in params.items()}}
        return api.answer("/api/v1/search", api.Ask(src, None, src.user, now, lambda n, f: params.get(n, f), owner=owner))

    def only(self, q, name, **more):
        """The results of one source."""
        return next((g["results"] for g in self.ask(q, **more)["groups"] if g["source"] == name), [])

    def later(self):
        """The Finder's once-a-second look at the files, due again."""
        for slot in self.src.finder.slots.values():
            slot.checked = slot.built = float("-inf")


class Readers(Home):
    def test_nothing_set_up_finds_nothing(self):
        doc = self.ask("anything")
        self.assertEqual((doc["groups"], doc["top"], doc["jump"], doc["ready"]), ([], [], [], True))

    def test_calendar(self):
        make_calendar(self.home, "cal1", [
            ics("UID:d1", "DTSTART:20261216T090000", "DTEND:20261216T100000", "SUMMARY:Dentist", "LOCATION:High Street",
                "DESCRIPTION:Bring the form"),
            ics("UID:d2", "DTSTART;VALUE=DATE:20261225", "DTEND;VALUE=DATE:20261227", "SUMMARY:Đà Lạt"),
            ics("UID:d3", "DTSTART:20240216T090000", "DTEND:20240216T100000", "SUMMARY:Old form"),
        ], display="Personal")
        found = self.only("dent", "calendar")[0]
        self.assertEqual({k: found[k] for k in ("kind", "id", "title", "sub", "figure", "marks")}, {
            "kind": "event", "id": "cal1/d1", "title": "Dentist", "sub": "Wed 16 Dec 09:00 · Personal", "figure": None,
            "marks": [[0, 4]]})
        self.assertTrue(found["when"].startswith("2026-12-16T09:00:00"))
        self.assertEqual(found["open"], {"app": "xrncal", "verb": "event", "uid": "d1", "at": found["when"]})
        self.assertEqual([r["title"] for r in self.only("form", "calendar")], ["Old form", "Dentist"])
        self.assertEqual(self.only("high street", "calendar")[0]["title"], "Dentist")
        whole = self.only("da lat", "calendar")[0]
        self.assertEqual((whole["sub"], whole["when"]), ("Fri 25 Dec · Personal", "2026-12-25"))
        self.assertEqual([r["title"] for r in self.only("26 december", "calendar")], ["Đà Lạt"])
        self.assertEqual(self.only("old", "calendar")[0]["sub"], "16 Feb 2024 09:00 · Personal")

    def test_a_series_is_one_result_at_its_next_time(self):
        series = ("UID:w", "DTSTART:20260202T090000", "DTEND:20260202T100000", "RRULE:FREQ=WEEKLY", "SUMMARY:Pilates")
        moved = ics("UID:w", "RECURRENCE-ID:20261214T090000", "DTSTART:20261215T180000", "DTEND:20261215T190000", "SUMMARY:Pilates")
        renamed = ics("UID:w", "RECURRENCE-ID:20261221T090000", "DTSTART:20261221T090000", "DTEND:20261221T100000", "SUMMARY:Pilates party")
        inner = [part[part.index("BEGIN:VEVENT"):part.index("END:VCALENDAR")] for part in (moved, renamed)]
        text = ics(*series)
        text = text[:text.index("END:VCALENDAR")] + "".join(inner) + text[text.index("END:VCALENDAR"):]
        make_calendar(self.home, "cal1", [text])
        rows = self.only("pilates", "calendar")
        self.assertEqual([(r["title"], r["when"][:16]) for r in rows],
                         [("Pilates", "2026-12-15T18:00"), ("Pilates party", "2026-12-21T09:00")])
        self.assertEqual(len({r["id"] for r in rows}), 2)
        self.later()
        rows = self.only("pilates", "calendar", now=datetime(2026, 12, 16))  # it moves on by itself
        self.assertEqual([r["when"][:16] for r in rows if r["title"] == "Pilates"], ["2026-12-28T09:00"])

    def test_an_event_without_a_uid_opens_its_day(self):
        make_calendar(self.home, "cal1", [ics("DTSTART:20261216T090000", "DTEND:20261216T100000", "SUMMARY:Dentist")])
        self.assertEqual(self.only("dentist", "calendar")[0]["open"]["verb"], "day")

    def test_money(self):
        make_wallet(self.home, {
            "settings": json.dumps({"baseCurrency": "AUD"}),
            "accounts": [{"id": 1, "name": "Card", "currency": "AUD", "openingCents": 100000}, {"id": 2, "name": "Euro cash", "currency": "EUR"}],
            "categories": [{"id": 1, "name": "Health", "type": 0}, {"id": 2, "name": "Teeth", "type": 0, "parentId": 1}],
            "tags": [{"id": 9, "name": "claimable"}], "billTags": [{"billId": 1, "tagId": 9}],
            "bills": [
                {"id": 1, "type": 0, "categoryId": 2, "accountId": 1, "amountCents": 12450, "currency": "AUD", "rate": 1.0,
                 "note": "Dental clean", "atMillis": ms(2026, 12, 2, 12)},
                {"id": 2, "type": 1, "categoryId": None, "accountId": 1, "amountCents": 5000, "currency": "AUD", "rate": 1.0,
                 "note": "", "atMillis": ms(2025, 1, 2, 12)},
                {"id": 3, "type": 0, "categoryId": 2, "accountId": 2, "amountCents": 1250, "currency": "USD", "rate": 1.5, "note": "",
                 "atMillis": ms(2026, 12, 9, 12), "recurringId": 7},
            ],
            "recurring": [{"id": 7, "type": 0, "categoryId": 2, "accountId": 2, "amountCents": 1250, "currency": "USD", "note": "Night guard",
                           "repeatKind": "MONTHLY"}, {"id": 8, "type": 0, "categoryId": 1, "note": "Never made", "amountCents": 100}],
            "plans": [{"id": 4, "name": "Braces", "targetCents": 300000, "currency": "AUD"}],
        })
        bill = self.only("dent", "money")[0]
        self.assertEqual({k: bill[k] for k in ("kind", "id", "title", "sub", "figure", "open")}, {
            "kind": "bill", "id": "bill/1", "title": "Dental clean", "sub": "Wed 2 Dec · Teeth · Card", "figure": "−$124.50",
            "open": {"app": "xrnwal", "verb": "bill", "id": "1"}})
        for q in ("claimable", "health dental", "$124.50", "124.50", "2 december", "dental card"):
            self.assertIn("bill/1", [r["id"] for r in self.only(q, "money")], q)
        self.assertEqual([(r["id"], r["title"], r["figure"]) for r in self.only("$12.50", "money")],
                         [("bill/3", "Teeth", "−US$12.50"), ("repeat/7", "Night guard", "−US$12.50")])
        self.assertEqual([(r["title"], r["figure"], r["sub"]) for r in self.only("income", "money")],
                         [("Income", "+$50.00", "2 Jan 2025 · Card")])
        night = self.only("night", "money")[0]
        self.assertEqual((night["kind"], night["sub"], night["open"]["id"]), ("repeat", "Monthly · Teeth · Euro cash", "3"))
        self.assertIsNone(self.only("never", "money")[0]["open"])
        card = self.only("card", "money")[0]
        self.assertEqual((card["kind"], card["figure"], card["open"]["verb"]), ("account", "$925.50", "account"))
        plan = self.only("braces", "money")[0]
        self.assertEqual((plan["kind"], plan["figure"], plan["open"]), ("plan", "$3,000.00", {"app": "xrnwal", "verb": "plan", "id": "4"}))

    def test_an_archived_ledgers_bills_and_repeating_bills_are_not_found(self):
        # xrnwal's copy version 5. The launcher's search asks here too, so neither shows it either.
        bill = {"type": 0, "categoryId": 1, "accountId": 1, "currency": "AUD", "rate": 1.0}
        make_wallet(self.home, {
            "version": 5, "settings": json.dumps({"baseCurrency": "AUD"}),
            "ledgers": [{"id": 1, "name": "Main", "archived": False}, {"id": 2, "name": "2019", "archived": True}],
            "accounts": [{"id": 1, "name": "Dental fund", "currency": "AUD", "openingCents": 0}],
            "categories": [{"id": 1, "name": "Health", "type": 0}],
            "bills": [
                {**bill, "id": 1, "ledgerId": 1, "amountCents": 12450, "note": "Dental clean", "atMillis": ms(2026, 12, 2, 12)},
                {**bill, "id": 2, "ledgerId": 2, "amountCents": 9900, "note": "Dental check", "atMillis": ms(2019, 6, 2, 12)},
                {**bill, "id": 3, "ledgerId": 2, "amountCents": 3000, "note": "Dental guard", "atMillis": ms(2019, 7, 2, 12),
                 "recurringId": 7},
            ],
            "recurring": [
                {**bill, "id": 7, "ledgerId": 2, "amountCents": 3000, "note": "Dental guard", "repeatKind": "MONTHLY"},
                {**bill, "id": 8, "ledgerId": 1, "amountCents": 2000, "note": "Dental plan", "repeatKind": "MONTHLY"},
            ],
        })
        self.assertEqual([r["id"] for r in self.only("dental", "money")], ["bill/1", "account/1", "repeat/8"])
        # Its bills still moved money: the account's balance has them.
        self.assertEqual(self.only("dental fund", "money")[0]["figure"], "−$253.50")  # 124.50 + 99.00 + 30.00

    def test_one_transaction_by_its_id(self):
        make_wallet(self.home, {"settings": "{}", "bills": [
            {"id": i, "type": 0, "amountCents": 100 * i, "currency": "AUD", "rate": 1.0, "atMillis": ms(2020 + i, 1, 2, 12)} for i in (1, 2)]})
        src = Sources(self.home, USER)
        ask = lambda i: api.answer("/api/v1/money/transactions", api.Ask(src, None, USER, NOW, lambda n, f: i if n == "id" else f))  # noqa: E731
        doc = ask("2")
        self.assertEqual(([t["id"] for t in doc["transactions"]], doc["from"], doc["to"]), ([2], "2022-01-02", "2022-01-02"))
        self.assertEqual(ask("3")["transactions"], [])

    def test_home(self):
        make_home(self.home, [
            {"id": "1700-ab", "name": "Dental floss", "room": "Bathroom", "category": "Care", "quantity": 2, "unit": "packs"},
            {"id": "1701-ab", "name": "Rice", "room": "Kitchen", "quantity": 0, "wanted": True, "note": "the dented tin"},
            {"id": "../etc", "name": "Odd"},
        ])
        floss, rice = self.only("dent", "home")
        self.assertEqual((floss["title"], floss["sub"], floss["figure"], floss["open"]),
                         ("Dental floss", "Bathroom · Care", "2 packs", {"app": "xrnhome", "verb": "item", "id": "1700-ab"}))
        self.assertEqual((rice["title"], rice["figure"], rice["marks"]), ("Rice", "To buy", []))
        self.assertIsNone(self.only("odd", "home")[0]["open"])

    def test_habits(self):
        today = NOW.date()
        make_loops(self.home, [
            habit(HABIT, "Brush teeth"), habit("b" * 32, "🦷", question="Dental care done?"),
            habit("c" * 32, "Old dental habit", archived=True), habit("d" * 32, "Water", type=1, unit="L", targetValue=2),
        ], [(HABIT, (today - timedelta(days=n)).isoformat(), 2) for n in range(3)] + [("d" * 32, today.isoformat(), 1500)])
        brush = self.only("brush", "habits")[0]
        self.assertEqual((brush["sub"], brush["figure"], brush["open"]),
                         ("Done", "3 days", {"app": "xrnloop", "verb": "habit", "id": HABIT}))
        self.assertEqual([(r["title"], r["sub"]) for r in self.only("dental", "habits")],
                         [("Old dental habit", "Archived"), ("🦷", "Dental care done? · Not yet")])
        self.assertEqual(self.only("water", "habits")[0]["sub"], "1.5 L")

    def test_bookmarks(self):
        make_marks(self.home, {
            "f1": ("toolbar", "Uni", None), "f2": ("f1", "Chemistry", None), "loop1": ("loop2", "Round", None), "loop2": ("loop1", "And round", None),
            "m1": ("f2", "Periodic table", "https://www.elements.example/table?secret=1", ms(2026, 1, 2)),
            "m2": ("other", "", "http://plain.example/a%20page"),
            "m3": ("f1", "Run me", "javascript:alert(1)"), "m4": ("f1", "Local", "file:///etc/passwd"),
            "m5": ("f1", "Spaced", "https://bad.example/a b"), "m6": ("loop1", "Lost", "https://lost.example/"),
            "m7": ("gone", "Orphan", "https://orphan.example/"), "m8": ("f1", "No host", "https:///path"),
        })
        table = self.only("periodic", "bookmarks")[0]
        self.assertEqual((table["sub"], table["figure"], table["open"]),
                         ("Uni / Chemistry", "elements.example",
                          {"app": "web", "verb": "open", "url": "https://www.elements.example/table?secret=1"}))
        for q in ("chem", "uni", "elements", "table"):
            self.assertIn("m1", [r["id"] for r in self.only(q, "bookmarks")], q)
        self.assertEqual(self.only("secret", "bookmarks"), [])  # an address's query isn't searched
        self.assertEqual(self.only("toolbar", "bookmarks"), [])
        self.assertEqual([(r["title"], r["sub"]) for r in self.only("plain page", "bookmarks")], [("plain.example", "Other")])
        for q in ("run me", "local", "spaced", "no host"):
            self.assertIsNone(self.only(q, "bookmarks")[0]["open"], q)
        self.assertTrue(self.only("lost", "bookmarks"))
        self.assertEqual(self.only("orphan", "bookmarks")[0]["sub"], "")

    def test_tabs(self):
        recent, old = int(NOW.timestamp() * 1000) - 3600_000, int((NOW - timedelta(days=31)).timestamp() * 1000)
        make_marks(self.home, devices={"p": ("Phone", recent, [("Dentist near me", "https://maps.example/dentist"), ("New tab", "about:newtab")]),
                                       "g": ("Old phone", old, [("Dentist then", "https://old.example/")])})
        rows = self.only("dent", "tabs")
        self.assertEqual([(r["title"], r["sub"], r["figure"], r["open"]["url"]) for r in rows],
                         [("Dentist near me", "Phone", "maps.example", "https://maps.example/dentist")])
        self.assertIsNone(self.only("new tab", "tabs")[0]["open"])

    def test_photos(self):
        day = lambda *d: int((datetime(*d) - datetime(1970, 1, 1)).total_seconds() * 1000)  # noqa: E731 - UTC, as xrnimg keeps it
        make_photos(self.home, [
            # 23:30 UTC on the 12th, at +10 hours: the 13th where it was taken.
            {"id": "i1", "taken_utc": day(2025, 6, 12, 23, 30), "tz_min": 600, "place_id": 11, "city_id": 10},
            {"id": "i2", "taken_utc": day(2025, 6, 20, 1), "tz_min": 0, "place_id": 10, "city_id": 10},
            {"id": "i3", "taken_utc": day(2025, 6, 13, 1), "edit_utc": day(2025, 8, 1, 1), "edit_tz": 0},
            {"id": "i4", "taken_utc": day(2025, 6, 13, 1), "trashed_at": 5, "place_id": 12},
            {"id": "i5", "taken_utc": day(2025, 6, 13, 1), "archived": 1},
        ], albums=[(ALBUM, "Beach days", "Summer in Đà Nẵng", ["i1", "i2", "i4"]), ("b" * 32, "Gone beach", "", ["i1"], 1),
                   ("c" * 32, "Beach, empty", "", [])],
            places=[(10, "Sydney", "New South Wales", "Australia"), (11, "Bondi", "New South Wales", "Australia"), (12, "Trash Town", "", "")])
        self.assertEqual([(r["title"], r["sub"], r["figure"]) for r in self.only("beach", "photos")],
                         [("Beach days", "13–20 Jun 2025", "2"), ("Beach, empty", "", "0")])
        self.assertEqual(self.only("da nang", "photos")[0]["open"], {"app": "xrnimg", "verb": "album", "id": ALBUM})
        sydney = self.only("sydney", "photos")[0]
        self.assertEqual((sydney["sub"], sydney["figure"], sydney["open"]),
                         ("New South Wales, Australia", "2", {"app": "xrnimg", "verb": "place", "id": "10", "name": "Sydney"}))
        self.assertEqual(self.only("bondi", "photos")[0]["open"], {"app": "xrnimg", "verb": "search", "q": "Bondi"})
        self.assertEqual(self.only("trash", "photos"), [])
        days = [r for r in self.only("13 june 2025", "photos") if r["kind"] == "day"]
        self.assertEqual([(r["title"], r["sub"], r["figure"], r["when"], r["open"]["day"]) for r in days],
                         [("13 June 2025", "Fri", "1", "2025-06-13", "2025-06-13")])
        self.assertEqual([r["title"] for r in self.only("august 2025", "photos")], ["1 August 2025"])
        self.assertEqual(self.ask("beach")["jump"], [{"app": "xrnimg", "verb": "search", "q": "beach"}])

    def test_songs_are_the_owners(self):
        make_insta(self.home, [("Blue Monday", "A Band", 291, "Pop", ms(2026, 12, 1))], holds=[("Blue Friday", "B Band", "")])
        self.assertEqual([(r["kind"], r["figure"], r["sub"]) for r in self.only("blue", "songs")],
                         [("song", "Day 291", "A Band · Pop"), ("hold", "On hold", "B Band")])
        self.assertEqual(self.only("blue", "songs", owner=False), [])
        self.assertEqual(self.only("blue", "songs", owner=False, source="songs"), [])

    def test_notes_are_only_jumped_to(self):
        path = os.path.join(self.home, "xrnnote-sync", "data", "users", USER, "notes.sqlite")
        os.makedirs(os.path.dirname(path))
        open(path, "wb").close()
        self.assertEqual(self.ask(" the plan ")["jump"], [{"app": "xrnnote", "verb": "search", "q": "the plan"}])

    def test_every_open_target_is_an_app_and_a_verb(self):
        self.test_photos()
        for group in self.ask("beach")["groups"]:
            for r in group["results"]:
                self.assertRegex(r["open"]["app"], "^[a-z]+$")


class Keeping(Home):
    """The index: read again when a file changes, and only then."""

    def item(self, name):
        make_home(self.home, [{"id": "1", "name": name, "quantity": 1}])

    def test_a_file_changed_under_the_same_size_is_read_again(self):
        self.item("Lamp")
        self.assertTrue(self.only("lamp", "home"))
        self.item("Sofa")  # within the same second, the same length
        self.later()
        self.assertTrue(self.only("sofa", "home"))
        self.assertFalse(self.only("lamp", "home"))

    def test_an_unchanged_file_is_not_read_again(self):
        self.item("Lamp")
        path = os.path.join(self.home, "xrnhome-sync", "data", "users", USER, "state.json")
        os.utime(path, (time.time() - 60,) * 2)
        self.ask("lamp")
        with mock.patch.object(search.Home, "items", side_effect=AssertionError("read again")):
            self.later()
            self.assertTrue(self.only("lamp", "home"))

    def test_files_are_looked_at_once_a_second(self):
        self.item("Lamp")
        self.ask("lamp")
        with mock.patch.object(search, "file_stamp", side_effect=search.file_stamp) as looked:
            self.ask("lamp", source="home")
            self.ask("lamp", source="home")
            self.assertEqual([c for c in looked.mock_calls if "xrnhome" in str(c)], [])

    def test_a_source_changing_all_the_time_is_not_read_all_the_time(self):
        self.item("Lamp")
        self.ask("lamp")
        slot = self.src.finder.slots["home"]
        slot.cost, slot.checked = 5, float("-inf")  # it took 5 s a moment ago
        self.item("Sofa")
        self.assertTrue(self.only("lamp", "home"))
        slot.built -= 51
        self.assertTrue(self.only("sofa", "home"))

    def test_a_damaged_file_keeps_what_was_there(self):
        self.item("Lamp")
        make_photos(self.home, [], albums=[(ALBUM, "Lamps", "", [])])
        self.assertTrue(self.only("lamp", "home"))
        for path in (os.path.join(self.home, "xrnhome-sync", "data", "users", USER, "state.json"),
                     os.path.join(self.home, "xrnimg-sync", "data", "users", USER, "photos.sqlite")):
            with open(path, "w") as f:
                f.write("{half a file about lampshades")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            for _ in range(3):
                self.later()
                self.assertTrue(self.only("lamp", "home"))
                self.assertTrue(self.only("lamp", "photos"))
        self.assertEqual(said.getvalue().count("\n"), 2)  # once each, not once a search
        self.assertNotIn("lamp", said.getvalue())

    def test_one_odd_record_does_not_stop_the_rest(self):
        self.item("Lamp")
        with mock.patch.object(search.Money, "items", side_effect=ZeroDivisionError("lamp")), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            make_wallet(self.home, {})
            self.assertTrue(self.only("lamp", "home"))
        self.assertIn("money not read: ZeroDivisionError", said.getvalue())
        self.assertNotIn("lamp", said.getvalue())

    def test_a_search_never_waits_for_another_ones_reading(self):
        self.item("Lamp")
        gate, reading = threading.Event(), threading.Event()
        real = search.Home.items

        def slow(source, now):
            reading.set()
            gate.wait(10)
            return real(source, now)

        self.src = Sources(self.home, USER)
        self.src.calendar.sweep()
        with mock.patch.object(search.Home, "items", slow), concurrent.futures.ThreadPoolExecutor(1) as other:
            first = other.submit(self.ask, "lamp")
            self.assertTrue(reading.wait(10))
            doc = self.ask("lamp")
            self.assertEqual((doc["ready"], doc["groups"]), (False, []))
            gate.set()
            self.assertEqual(len(first.result(10)["groups"]), 1)
        self.assertTrue(self.ask("lamp")["ready"])

    def test_not_ready_until_the_calendar_has_been_swept(self):
        self.src = Sources(self.home, USER)
        with mock.patch.object(self.src.calendar, "freshen"):
            self.assertFalse(self.ask_unswept("x")["ready"])
            self.src.calendar.sweep()
            self.assertTrue(self.ask_unswept("x")["ready"])

    def ask_unswept(self, q):
        return search.finder(self.src).answer(q, NOW, True)

    def test_an_old_sweep_is_done_again_beside_the_search(self):
        make_calendar(self.home, "cal1", [])
        self.ask("dentist")
        calendar = self.src.calendar
        make_calendar(self.home, "cal1", [ics("UID:d1", "DTSTART:20261216T090000", "DTEND:20261216T100000", "SUMMARY:Dentist")])
        version = calendar.version
        self.ask("dentist")
        self.assertEqual(calendar.version, version)  # swept a moment ago
        calendar.checked -= 61
        self.ask("dentist")
        for _ in range(200):
            if calendar.version != version:
                break
            time.sleep(0.01)
        self.later()
        self.assertTrue(self.only("dentist", "calendar"))

    def test_the_background_pass_reads_everything_before_anyone_asks(self):
        self.item("Lamp")
        src = Sources(self.home, USER)
        src.calendar.sweep()
        search.finder(src).warm(owner=False, now=NOW)
        slots = search.finder(src).slots
        self.assertEqual({n for n, s in slots.items() if s.pool is None}, {"songs"})
        with mock.patch.object(search.Home, "items", side_effect=AssertionError("read again")):
            search.finder(src).warm(owner=False, now=NOW)
            self.assertTrue(self.only("lamp", "home", src=src))

    def test_only_so_much_is_kept(self):
        make_wallet(self.home, {"settings": "{}", "bills": [
            {"id": i, "type": 0, "note": "Lunch", "amountCents": 100, "atMillis": ms(2026, 1, 1) + i * 86400_000} for i in range(30)]})
        with mock.patch.object(search, "MAX_ITEMS", 10):
            rows = self.only("lunch", "money", source="money", limit=50)
        self.assertEqual([r["id"] for r in rows], [f"bill/{i}" for i in range(29, 19, -1)])


class Asking(Home):
    def test_a_source_alone_gives_up_to_50(self):
        make_home(self.home, [{"id": str(i), "name": f"Box {i}", "quantity": 1} for i in range(60)])
        group = self.ask("box")["groups"][0]
        self.assertEqual((group["count"], len(group["results"])), (60, 5))
        doc = self.ask("box", source="home")
        self.assertEqual((len(doc["groups"][0]["results"]), doc["jump"]), (50, []))
        self.assertEqual(len(self.ask("box", source="home", limit=7)["groups"][0]["results"]), 7)

    def test_bad_asks(self):
        for params in ({"q": ""}, {"q": "  \n "}, {"q": "x" * 1001}, {"q": "x", "source": "mail"}, {"q": "x", "limit": "0"},
                       {"q": "x", "limit": "51"}, {"q": "x", "limit": "-1"}, {"q": "x", "limit": "ten"}):
            with self.assertRaises(api.BadRequest, msg=params):
                self.ask(**params)
        self.ask("x" * 1000)

    def test_strange_text_answers(self):
        make_home(self.home, [{"id": "1", "name": "Lamp \ud83d", "quantity": 1}])
        for q in ("%", "'\"\\", "a\x00b", "‮", "🎂", "(((", "[a-z]*", "-5", "₫", "$", "." * 100, "9" * 100, "0000-00-00", "\ud800"):
            self.ask(q)


class Speed(unittest.TestCase):
    def test_50000_results_are_searched_fast_enough_for_the_phone(self):
        """The home server's bound is 150 ms; a laptop is some 4 to 8 times faster than that phone. Best of a
        few, and in the processor's time, so a busy machine isn't taken for a slow search."""
        rng = random.Random(1)
        bits = "an bo ca da en fi go ha in ju ka lo mi no or pa qui ro sa te un vi wo xa yo ze".split()
        vocabulary = ["".join(rng.choice(bits) for _ in range(rng.randint(1, 4))) for _ in range(8000)]
        text = lambda low, high: " ".join(rng.choice(vocabulary) for _ in range(rng.randint(low, high)))  # noqa: E731
        sets = {}
        for source, rank, count in (("calendar", "event", 10000), ("money", "dated", 15000), ("bookmarks", "named", 20000),
                                    ("photos", "dated", 5000)):
            items = []
            for i in range(count):
                day = (NOW - timedelta(days=rng.randint(-60, 2000))).date()
                items.append(find.item(str(i), text(1, 6), (text(3, 25),), rank=rank, at=day, days=day, cents=rng.randint(100, 100000)))
            sets[source] = find.Pool(items)
        slowest = 0
        for q in ("a", "an", "ca", "da lo", "june", "june 2025", "2025", "12.50", "today", "ca da en 2025", "zzzz"):
            best = min(self.once(sets, q) for _ in range(5))
            slowest = max(slowest, best)
        self.assertLess(slowest, 0.12)

    def once(self, sets, q):
        started = time.thread_time()
        groups = find.search(sets, find.parse(q, NOW.date()), NOW)
        find.top(groups, NOW)
        return time.thread_time() - started


class OverHttp(unittest.TestCase):
    """Who may search, and what the log says of it, through the real server."""

    SECRET = "zanzibarwort"

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="xrnhub-search-http-")
        cls.home = os.path.join(cls.folder, "home")
        os.makedirs(cls.home)
        cls.users = os.path.join(cls.folder, "users")
        hashed = bcrypt.hashpw(PW.encode(), bcrypt.gensalt(4)).decode()
        with open(cls.users, "w") as f:
            f.write(f"{USER}:{hashed}\nalex:{hashed}\n")
        make_home(cls.home, [{"id": "1", "name": "Tester's lamp", "quantity": 1}])
        make_home(cls.home, [{"id": "1", "name": "Alex's lamp", "quantity": 1}], user="alex")
        make_insta(cls.home, [("Lamp song", "A Band", 1, "Pop", None)])
        cls.hub = xrnhub.Hub(os.path.join(cls.folder, "data"), cls.users, cls.home, os.path.join(support.ROOT, "web"))
        cls.hub.background_tick()
        xrnhub.Handler.hub = cls.hub
        login.FAIL_DELAY_S = 0
        cls.srv = xrnhub.HubServer(("127.0.0.1", 0), xrnhub.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.folder)

    def setUp(self):
        self.hub.login.failures.clear()

    def basic(self, user=USER, pw=PW):
        return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()

    def call(self, path, auth=None, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, headers={"Authorization": auth} if auth else {})
        r = c.getresponse()
        out = r.read()
        c.close()
        return r.status, out

    def titles(self, path, auth):
        status, out = self.call(path, auth)
        self.assertEqual(status, 200, out)
        return [(g["source"], r["title"]) for g in json.loads(out)["groups"] for r in g["results"]]

    def test_each_user_finds_their_own_and_the_songs_are_the_owners(self):
        self.assertEqual(self.titles("/api/v1/search?q=lamp", self.basic()), [("songs", "Lamp song"), ("home", "Tester's lamp")])
        self.assertEqual(self.titles("/xrnhub/api/v1/search?q=lamp", self.basic("alex")), [("home", "Alex's lamp")])
        self.assertEqual(self.titles("/api/v1/search?q=lamp&source=songs", self.basic("alex")), [])
        self.assertEqual(self.call("/api/v1/search?q=lamp")[0], 401)

    def test_a_search_token_searches_and_reads_nothing_else(self):
        paths = tokens.clean_paths(["search"], api.ROUTES)
        bearer = "Bearer " + self.hub.tokens.add(USER, "panel", paths=paths)
        self.assertEqual(self.call("/api/v1/search?q=lamp", bearer)[0], 200)
        for path in api.ROUTES:
            if path != "/api/v1/search":
                self.assertEqual(self.call(path, bearer)[0], 403, path)
        self.assertIn(self.call("/api/today", bearer)[0], (401, 403))

    def test_a_token_for_other_paths_does_not_gain_search(self):
        for scope, status in ((["/api/v1/money", "/api/v1/calendar"], 403), (None, 200), (["/api/v1"], 200)):
            bearer = "Bearer " + self.hub.tokens.add(USER, "scripts", paths=scope)
            self.assertEqual(self.call("/api/v1/search?q=lamp", bearer)[0], status, scope)

    def test_it_is_listed_and_answers_are_not_stored(self):
        doc = json.loads(self.call("/api/v1", self.basic())[1])
        self.assertIn("/api/v1/search", [e["path"] for e in doc["endpoints"]])
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/v1/search?q=lamp", headers={"Authorization": self.basic()})
        self.assertEqual(c.getresponse().headers["Cache-Control"], "no-store")
        c.close()

    def raw(self, data):
        """Bytes sent as they are, and all that comes back."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            out = b""
            while True:
                part = s.recv(65536)
                if not part:
                    return out
                out += part

    def said(self, act):
        """What the log says while [act] runs. The line is written before the answer is sent."""
        with mock.patch("sys.stderr", new_callable=io.StringIO) as log:
            act()
            for _ in range(100):
                if log.getvalue():
                    break
                time.sleep(0.01)
            return log.getvalue()

    def test_what_is_searched_for_is_never_logged(self):
        word = self.SECRET
        auth = f"Authorization: {self.basic()}\r\n".encode()
        tail = b"Host: x\r\n" + auth + b"Connection: close\r\n\r\n"
        asks = {
            "search": lambda: self.call(f"/api/v1/search?q={word}", self.basic()),
            "with more": lambda: self.call(f"/xrnhub/api/v1/search?source=home&q=a&b={word}&limit=3", self.basic()),
            "head": lambda: self.call(f"/api/v1/search?q={word}", self.basic(), method="HEAD"),
            "post": lambda: self.call(f"/api/v1/search?q={word}", self.basic(), method="POST"),
            "no login": lambda: self.call(f"/api/v1/search?q={word}"),
            "too long": lambda: self.call(f"/api/v1/search?q={word * 200}", self.basic()),
            "bad source": lambda: self.call(f"/api/v1/search?q={word}&source=nope", self.basic()),
            "the log page": lambda: self.call(f"/api/server/logs?level=error&q={word}", self.basic()),
            "no such page": lambda: self.call(f"/nothing?q={word}", self.basic()),
            "encoded": lambda: self.call(f"/api/v1/search%3Fq%3D{word}", self.basic()),
            "capital": lambda: self.call(f"/api/v1/search?Q={word}", self.basic()),
            "spaces": lambda: self.raw(f"GET /api/v1/search?q=one {word} two HTTP/1.1\r\n".encode() + tail),
            "a fake version": lambda: self.raw(f"GET /api/v1/search?q={word} HTTP/9x.{word}\r\n".encode() + tail),
            "a fake version in it": lambda: self.raw(f"GET /api/v1/search?q=a HTTP/1.1 {word} HTTP/1.1\r\n".encode() + tail),
            "http 0.9": lambda: self.raw(f"GET /api/v1/search?q={word}\r\n".encode()),
            "http 0.9, another method": lambda: self.raw(f"PUT /api/v1/search?q={word}\r\n".encode()),
            "a method there isn't": lambda: self.raw(f"FIND /api/v1/search?q={word} HTTP/1.1\r\n".encode() + tail),
            "http 2": lambda: self.raw(f"GET /api/v1/search?q={word} HTTP/2.0\r\n".encode() + tail),
        }
        for name, act in asks.items():
            with self.subTest(name):
                log = self.said(act)
                self.assertTrue(log)
                self.assertNotIn(word, log)
        self.assertIn('"GET /api/v1/search?q=… HTTP/1.1" 200', self.said(asks["search"]))

    def test_an_error_while_searching_does_not_quote_it(self):
        with mock.patch.object(find, "parse", side_effect=ValueError(f"bad text {self.SECRET}")):
            log = self.said(lambda: self.assertEqual(self.call(f"/api/v1/search?q={self.SECRET}", self.basic())[0], 500))
        self.assertIn("search failed: ValueError", log)
        self.assertNotIn(self.SECRET, log)

    def test_half_an_emoji_in_a_name_does_not_cost_the_answer(self):
        with mock.patch.object(search.Home, "show", return_value={"sub": "\ud83d"}):
            self.assertEqual(self.call("/api/v1/search?q=lamp", self.basic())[0], 200)

    def test_spaces_and_accents_in_an_address(self):
        self.assertEqual(self.titles(f"/api/v1/search?q={quote('lámp tester')}", self.basic()), [("home", "Tester's lamp")])


if __name__ == "__main__":
    unittest.main()
