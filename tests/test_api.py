"""The personal API, /api/v1: each source's records, and the read-only tokens. All data is made up."""
import base64
import contextlib
import http.client
import io
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
from datetime import date, datetime
from unittest import mock

import bcrypt

import support
from support import USER, habit, ics, make_calendar, make_cards, make_home, make_insta, make_loops, make_rule, make_wallet, ms, write_json

import xrnhub
from hublib import api, daybook, health, login, tokens
from hublib.log import HubLog
from hublib.sources import Sources
from hublib.wallet import WORTH_KINDS

NOW = datetime(2026, 3, 10, 14, 0)
PW = "correct horse"


def ask(src, log=None, now=NOW, owner=True, **query):
    return api.Ask(src, log, USER, now, lambda name, fallback: query.get(name, fallback), owner=owner)


def get(path, src, log=None, now=NOW, owner=True, **query):
    return api.answer(path, ask(src, log, now, owner, **query))


class Folder(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-api-")
        self.addCleanup(shutil.rmtree, self.home)

    def src(self):
        s = Sources(self.home, USER)
        s.calendar.sweep()
        return s


class Habits(Folder):
    def setUp(self):
        super().setUp()
        make_loops(self.home, [
            habit("gym", "Gym", question="Did you go?", position=0),
            habit("water", "Water", type=1, targetValue=8, unit="glasses", position=1),
            habit("read", "Read", freqNum=3, freqDen=7, position=2),
        ], [
            ("gym", "2026-03-08", 2), ("gym", "2026-03-09", 2), ("gym", "2026-03-10", 3),
            ("water", "2026-03-09", 9000), ("water", "2026-03-10", 5000),
            ("read", "2026-02-01", 2), ("read", "2026-03-10", 1),
        ])

    def test_each_habit_says_what_kind_it_is_and_how_today_stands(self):
        doc = get("/api/v1/habits", self.src())
        self.assertEqual(doc["today"], "2026-03-10")
        gym, water, read = doc["habits"]
        self.assertEqual((gym["kind"], gym["question"], gym["today"]), ("yesno", "Did you go?", {"done": False, "mark": "skip"}))
        self.assertEqual(gym["streak"], 3)  # a skip is a day of the run, today's too, as xrnloop counts it
        self.assertEqual(water["kind"], "measurable")
        self.assertEqual(water["target"], {"value": 8, "unit": "glasses", "atMost": False})
        self.assertEqual(water["today"], {"done": False, "amount": 5.0})
        self.assertEqual(read["frequency"], {"times": 3, "days": 7})
        self.assertEqual(read["today"], {"done": True, "mark": "auto"})

    def test_entries_come_day_by_day_within_the_range(self):
        doc = get("/api/v1/habits/entries", self.src(), **{"from": "2026-03-09", "to": "2026-03-10"})
        self.assertEqual([(e["habit"], e["date"]) for e in doc["entries"]],
                         [("gym", "2026-03-09"), ("water", "2026-03-09"), ("gym", "2026-03-10"),
                          ("water", "2026-03-10"), ("read", "2026-03-10")])
        self.assertEqual(doc["entries"][1], {"habit": "water", "name": "Water", "date": "2026-03-09", "done": True, "amount": 9.0})

    def test_entries_default_to_the_last_30_habit_days(self):
        # 01:00 belongs to the day before when days start at 03:00.
        doc = get("/api/v1/habits/entries", self.src(), now=datetime(2026, 3, 11, 1, 0))
        self.assertEqual((doc["from"], doc["to"]), ("2026-02-09", "2026-03-10"))
        self.assertNotIn("2026-02-01", [e["date"] for e in doc["entries"]])

    def test_entries_for_one_habit_and_its_notes(self):
        import sqlite3
        db = sqlite3.connect(os.path.join(self.home, "xrnloop-sync", "data", "users", USER, "loop.sqlite"))
        db.execute("UPDATE entries SET notes = 'legs' WHERE habit = 'gym' AND date = '2026-03-09'")
        db.commit()
        db.close()
        doc = get("/api/v1/habits/entries", self.src(), habit="gym")
        self.assertEqual([e["date"] for e in doc["entries"]], ["2026-03-08", "2026-03-09", "2026-03-10"])
        self.assertEqual(doc["entries"][1]["note"], "legs")
        self.assertNotIn("note", doc["entries"][0])

    def test_a_habit_that_isnt_there_is_a_bad_request(self):
        with self.assertRaises(api.BadRequest):
            get("/api/v1/habits/entries", self.src(), habit="nope")

    def test_ranges_are_checked(self):
        for bad in ({"from": "2026-3-1"}, {"from": "2026-02-30"}, {"from": "2026-03-10", "to": "2026-03-01"}):
            with self.assertRaises(api.BadRequest, msg=bad):
                get("/api/v1/habits/entries", self.src(), **bad)

    def test_a_day_no_clock_reaches_is_a_bad_request_on_every_range(self):
        # A day at the calendar's ends passed the pattern, and then the endpoint raised: year 1 has
        # no timestamp here, the day after 9999-12-31 isn't a date, and a repeat worked out up to a
        # far year ran on for every day between. The connection closed with no answer and a
        # traceback in the log, which the Logs page counts as an error.
        log = HubLog(self.home)
        self.addCleanup(lambda: log.db(USER).close())
        for path in [p for p, (_, _, params) in api.ROUTES.items() if "from" in params]:
            for bad in ({"from": "0001-01-01"}, {"to": "9999-12-31"}, {"from": "2500-01-01", "to": "2500-01-02"}):
                with self.subTest(path=path, ask=bad), self.assertRaises(api.BadRequest):
                    get(path, self.src(), log, **bad)


class Calendar(Folder):
    def test_events_carry_where_and_what_for_with_their_offset(self):
        make_calendar(self.home, "work", [
            ics("UID:a", "SUMMARY:Standup", "LOCATION:Room 4\\, level 2", "DESCRIPTION:Bring notes\\nand coffee",
                "DTSTART:20260310T090000", "DTEND:20260310T091500"),
            ics("UID:b", "SUMMARY:Holiday", "DTSTART;VALUE=DATE:20260312", "DTEND;VALUE=DATE:20260314"),
        ], display="Work")
        doc = get("/api/v1/calendar", self.src())
        self.assertEqual((doc["from"], doc["to"], doc["ready"]), ("2026-03-10", "2026-04-09", True))
        self.assertEqual(doc["calendars"], [{"name": "Work", "color": "#1c6fd8"}])
        standup, holiday = doc["events"]
        self.assertEqual(standup["start"], datetime(2026, 3, 10, 9, 0).astimezone().isoformat())
        self.assertEqual((standup["location"], standup["description"]), ("Room 4, level 2", "Bring notes\nand coffee"))
        self.assertEqual((holiday["allDay"], holiday["start"], holiday["end"]), (True, "2026-03-12", "2026-03-14"))
        self.assertEqual(holiday["location"], "")

    def test_a_range_is_capped(self):
        with self.assertRaises(api.BadRequest):
            get("/api/v1/calendar", self.src(), **{"from": "2026-01-01", "to": "2027-03-01"})


class Money(Folder):
    def wallet(self, **over):
        doc = {
            "settings": json.dumps({"baseCurrency": "AUD", "startDay": 15, "pinHash": "never-shown", "lockSalt": "salt"}),
            "ledgers": [{"id": 1, "name": "Daily"}],
            "accounts": [
                {"id": 1, "name": "Everyday", "kind": 0, "currency": "AUD", "openingCents": 10000, "includeInTotal": True},
                {"id": 2, "name": "Card", "kind": 1, "currency": "AUD", "openingCents": 0, "includeInTotal": True},
                {"id": 3, "name": "Dong", "kind": 0, "currency": "VND", "openingCents": 0, "includeInTotal": True},
                {"id": 4, "name": "Old", "kind": 0, "currency": "AUD", "openingCents": 500, "archived": True},
            ],
            "categories": [
                {"id": 10, "type": 0, "name": "Food", "parentId": None},
                {"id": 11, "type": 0, "name": "Coffee", "parentId": 10},
                {"id": 20, "type": 1, "name": "Salary", "parentId": None},
            ],
            "tags": [{"id": 1, "name": "work"}],
            "billTags": [{"billId": 2, "tagId": 1}],
            "bills": [
                {"id": 1, "ledgerId": 1, "type": 1, "categoryId": 20, "accountId": 1, "amountCents": 50000,
                 "currency": "AUD", "rate": 1.0, "atMillis": ms(2026, 3, 1, 9)},
                {"id": 2, "ledgerId": 1, "type": 0, "categoryId": 11, "accountId": 2, "amountCents": 550,
                 "currency": "AUD", "rate": 1.0, "note": "flat white", "atMillis": ms(2026, 3, 9, 8)},
                {"id": 3, "ledgerId": 1, "type": 2, "accountId": 1, "toAccountId": 3, "amountCents": 10000,
                 "feeCents": 300, "toAmountCents": 170000000, "currency": "AUD", "rate": 1.0, "atMillis": ms(2026, 3, 9, 10)},
                {"id": 4, "ledgerId": 1, "type": 0, "categoryId": 10, "accountId": 1, "amountCents": 2000,
                 "currency": "AUD", "rate": 1.0, "atMillis": ms(2026, 1, 5, 12), "recurringId": 7, "photo": "/x/y.jpg"},
            ],
            "budgets": [{"id": 1, "categoryId": None, "amountCents": 100000}, {"id": 2, "categoryId": 11, "amountCents": 3000}],
            "recurring": [{"id": 7, "type": 0, "categoryId": 10, "accountId": 1, "amountCents": 2000, "currency": "AUD",
                           "startEpochDay": 20458, "repeatKind": "MONTHLY", "repeatValue": 5, "every": 1, "times": 0, "generated": 3}],
            "plans": [{"id": 1, "name": "Trip", "targetCents": 200000, "startCents": 0, "currency": "AUD", "accountId": 1}],
            "deposits": [{"id": 1, "planId": 1, "amountCents": 2500, "atMillis": ms(2026, 3, 2)}],
            "rates": [{"code": "VND", "rate": 0.00006}],
        }
        doc.update(over)
        make_wallet(self.home, doc)

    def test_balances_net_worth_and_names(self):
        self.wallet()
        doc = get("/api/v1/money", self.src())
        by = {a["name"]: a for a in doc["accounts"]}
        # 100.00 opening + 500.00 salary - 20.00 rent - (100.00 + 3.00 fee) sent + 25.00 saved for the trip
        self.assertEqual(by["Everyday"]["balanceCents"], 10000 + 50000 - 2000 - 10300 + 2500)
        self.assertEqual(by["Card"]["balanceCents"], -550)
        # What landed in VND was fixed when it was saved, so a new rate doesn't move it.
        self.assertEqual(by["Dong"]["balanceCents"], 170000000)
        self.assertEqual(by["Dong"]["balanceBaseCents"], 10200)
        net = 50200 + 10200 - 550
        self.assertEqual(doc["netWorth"], {"assetsCents": 50200 + 10200, "debtsCents": -550, "netCents": net,
                                           "byKind": {**dict.fromkeys(WORTH_KINDS, 0), "accounts": net}})
        self.assertEqual((doc["people"], doc["holdings"], doc["owed"]), ([], [], {"toYouCents": 0, "byYouCents": 0}))
        self.assertEqual((doc["currency"], doc["monthStartsOn"]), ("AUD", 15))
        self.assertEqual([(b["category"], b["amountCents"]) for b in doc["budgets"]], [(None, 100000), ("Coffee", 3000)])
        coffee = next(c for c in doc["categories"] if c["name"] == "Coffee")
        self.assertEqual((coffee["parent"], coffee["type"]), ("Food", "expense"))
        self.assertEqual(doc["recurring"][0]["starts"], "2026-01-05")
        self.assertEqual(doc["savings"][0]["savedCents"], 2500)

    def test_a_balance_correction_holds_the_balance_from_then_on(self):
        # The wallet's Snapshot.balance(): once corrected, the latest correction and only what came
        # after it. Everyday reads 500.00 from 3 Mar 12:00, so the salary (1 Mar), the rent (5 Jan)
        # and the deposit (2 Mar) before it no longer count; the transfer after it (9 Mar) still does.
        self.wallet(adjustments=[
            {"id": 1, "accountId": 1, "atMillis": ms(2026, 2, 1, 12), "beforeCents": 8000, "afterCents": 9000},
            {"id": 2, "accountId": 1, "atMillis": ms(2026, 3, 3, 12), "beforeCents": 60500, "afterCents": 50000},
            {"id": 3, "accountId": 2, "atMillis": ms(2026, 3, 9, 8), "beforeCents": -550, "afterCents": -1000},
        ])
        by = {a["name"]: a for a in get("/api/v1/money", self.src())["accounts"]}
        self.assertEqual(by["Everyday"]["balanceCents"], 50000 - 10300)
        # A bill at the very moment of the correction was already in it.
        self.assertEqual(by["Card"]["balanceCents"], -1000)
        self.assertEqual(by["Dong"]["balanceCents"], 170000000)

    def test_a_deposit_after_a_correction_still_counts(self):
        self.wallet(adjustments=[{"id": 1, "accountId": 1, "atMillis": ms(2026, 3, 1, 12), "beforeCents": 1, "afterCents": 80000}],
                    deposits=[{"id": 1, "planId": 1, "amountCents": 2500, "atMillis": ms(2026, 3, 2)},
                              {"id": 2, "planId": 1, "amountCents": 700, "atMillis": ms(2026, 2, 2)}])
        by = {a["name"]: a for a in get("/api/v1/money", self.src())["accounts"]}
        self.assertEqual(by["Everyday"]["balanceCents"], 80000 - 10300 + 2500)

    def test_a_deposit_leaves_the_account_it_was_paid_from(self):
        # xrnwal's Snapshot.depositsOutOf: a deposit made since deposits name the account they came
        # out of (fromAccountId) takes its amount out of that account, at today's rate where the
        # currencies differ; one from before took nothing out. The hub showed the paying account too
        # high by every such deposit.
        self.wallet(deposits=[
            {"id": 1, "planId": 1, "amountCents": 2500, "atMillis": ms(2026, 3, 2), "fromAccountId": 2},
            {"id": 2, "planId": 1, "amountCents": 1000, "atMillis": ms(2026, 3, 3), "fromAccountId": 3},
            {"id": 3, "planId": 1, "amountCents": 700, "atMillis": ms(2026, 2, 2)},
        ])
        by = {a["name"]: a for a in get("/api/v1/money", self.src())["accounts"]}
        self.assertEqual(by["Everyday"]["balanceCents"], 10000 + 50000 - 2000 - 10300 + 2500 + 1000 + 700)
        self.assertEqual(by["Card"]["balanceCents"], -550 - 2500)
        # 10.00 AUD at today's rate, 0.00006 AUD a dong.
        self.assertEqual(by["Dong"]["balanceCents"], 170000000 - 16666667)

    def test_a_deposit_out_of_an_account_after_its_correction_still_counts(self):
        self.wallet(adjustments=[{"id": 1, "accountId": 2, "atMillis": ms(2026, 3, 2, 12), "beforeCents": 0, "afterCents": -1000}],
                    deposits=[{"id": 1, "planId": 1, "amountCents": 2500, "atMillis": ms(2026, 3, 2), "fromAccountId": 2},
                              {"id": 2, "planId": 1, "amountCents": 300, "atMillis": ms(2026, 3, 5), "fromAccountId": 2}])
        by = {a["name"]: a for a in get("/api/v1/money", self.src())["accounts"]}
        self.assertEqual(by["Card"]["balanceCents"], -1000 - 550 - 300)

    def test_the_wallets_lock_never_leaves(self):
        self.wallet()
        body = json.dumps([get("/api/v1/money", self.src()), get("/api/v1/money/transactions", self.src())])
        for secret in ("never-shown", "salt", "pinHash", "/x/y.jpg"):
            self.assertNotIn(secret, body)

    def test_transactions_in_a_range_with_totals(self):
        self.wallet()
        doc = get("/api/v1/money/transactions", self.src())
        self.assertEqual((doc["from"], doc["to"]), ("2026-02-09", "2026-03-10"))
        self.assertEqual([t["id"] for t in doc["transactions"]], [1, 2, 3])
        self.assertEqual(doc["totals"], {"expenseCents": 550, "incomeCents": 50000})
        coffee = doc["transactions"][1]
        self.assertEqual((coffee["category"], coffee["parentCategory"], coffee["account"], coffee["tags"], coffee["note"]),
                         ("Coffee", "Food", "Card", ["work"], "flat white"))
        sent = doc["transactions"][2]
        self.assertEqual((sent["type"], sent["toAccount"], sent["feeCents"], sent["toAmountCents"]),
                         ("transfer", "Dong", 300, 170000000))
        older = get("/api/v1/money/transactions", self.src(), **{"from": "2026-01-01", "to": "2026-01-31"})
        self.assertEqual([(t["id"], t["repeating"], t["hasPhoto"]) for t in older["transactions"]], [(4, True, True)])

    def test_a_half_cent_rounds_up_as_the_app_does(self):
        # 5 cents at 0.5 is 2.5: the app's roundToLong says 3, Python's round() said 2.
        self.wallet(bills=[{"id": 1, "ledgerId": 1, "type": 0, "accountId": 1, "amountCents": 5, "currency": "USD",
                            "rate": 0.5, "atMillis": ms(2026, 3, 9)}])
        doc = get("/api/v1/money/transactions", self.src())
        self.assertEqual(doc["transactions"][0]["baseCents"], 3)
        self.assertEqual(daybook.bill_base_cents({"amountCents": 5, "rate": 0.5}), 3)

    def test_a_bad_rate_counts_as_one(self):
        self.wallet(rates=[{"code": "VND", "rate": 0}], bills=[])
        by = {a["name"]: a for a in get("/api/v1/money", self.src())["accounts"]}
        self.assertEqual(by["Dong"]["balanceBaseCents"], 0)

    def test_no_wallet_is_empty_not_an_error(self):
        doc = get("/api/v1/money", self.src())
        self.assertEqual((doc["accounts"], doc["netWorth"]["netCents"]), ([], 0))
        self.assertEqual(get("/api/v1/money/transactions", self.src())["transactions"], [])

    def with_an_archived_ledger(self):
        """The wallet above with an old ledger, archived (copy version 5), holding a repeating bill
        of 9 March and a coffee of the same day."""
        self.wallet(
            version=5,
            ledgers=[{"id": 1, "name": "Daily", "archived": False}, {"id": 2, "name": "2019", "archived": True}],
            recurring=[{"id": 7, "ledgerId": 1, "type": 0, "categoryId": 10, "accountId": 1, "amountCents": 2000, "currency": "AUD",
                        "startEpochDay": 20458, "repeatKind": "MONTHLY", "repeatValue": 5, "times": 0, "generated": 3},
                       {"id": 8, "ledgerId": 2, "type": 0, "categoryId": 10, "accountId": 4, "amountCents": 900, "currency": "AUD",
                        "note": "Old gym", "startEpochDay": 20458, "repeatKind": "MONTHLY", "repeatValue": 9, "times": 0}])
        path = os.path.join(self.home, "xrnwal-sync", "data", "users", USER, "state.json")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        doc["data"]["bills"] += [
            {"id": 5, "ledgerId": 2, "type": 0, "categoryId": 10, "accountId": 4, "amountCents": 900, "currency": "AUD",
             "rate": 1.0, "atMillis": ms(2026, 3, 9, 7), "recurringId": 8},
            {"id": 6, "ledgerId": 2, "type": 0, "categoryId": 11, "accountId": 2, "amountCents": 450, "currency": "AUD",
             "rate": 1.0, "note": "flat white", "atMillis": ms(2026, 3, 9, 9)},
        ]
        support.write_json(path, doc)

    def test_an_archived_ledgers_transactions_are_left_out(self):
        # xrnloop's server ticks a habit off this list, reading only `at` and `repeating`: the old
        # ledger's repeating bill must not tick it.
        self.with_an_archived_ledger()
        doc = get("/api/v1/money/transactions", self.src())
        self.assertEqual([(t["id"], t["repeating"]) for t in doc["transactions"]], [(1, False), (2, False), (3, False)])
        self.assertEqual(doc["totals"], {"expenseCents": 550, "incomeCents": 50000})

    def test_a_ledger_asked_for_is_listed_archived_or_not(self):
        self.with_an_archived_ledger()
        old = get("/api/v1/money/transactions", self.src(), ledger="2")
        self.assertEqual([(t["id"], t["ledger"], t["repeating"]) for t in old["transactions"]], [(5, "2019", True), (6, "2019", False)])
        self.assertEqual(old["totals"], {"expenseCents": 1350, "incomeCents": 0})
        both = get("/api/v1/money/transactions", self.src(), ledger="1,2")
        self.assertEqual([t["id"] for t in both["transactions"]], [1, 5, 2, 6, 3])
        self.assertEqual([t["id"] for t in get("/api/v1/money/transactions", self.src(), ledger="1")["transactions"]], [1, 2, 3])
        # One bill asked for by its id is there whatever its ledger, as the wallet still opens it.
        self.assertEqual([t["id"] for t in get("/api/v1/money/transactions", self.src(), id="6")["transactions"]], [6])
        for bad in ("x", "1,", ",1", "1;2", "-1", "1.0", "1, 2"):
            with self.subTest(ledger=bad), self.assertRaises(api.BadRequest):
                get("/api/v1/money/transactions", self.src(), ledger=bad)
        with self.assertRaises(api.BadRequest) as caught:
            get("/api/v1/money/transactions", self.src(), ledger="1,9")
        self.assertEqual(str(caught.exception), "no such ledger")

    def test_ledgers_say_whether_they_are_archived_and_an_archived_ones_repeating_bills_are_not_listed(self):
        self.with_an_archived_ledger()
        doc = get("/api/v1/money", self.src())
        self.assertEqual(doc["ledgers"], [{"id": 1, "name": "Daily", "archived": False}, {"id": 2, "name": "2019", "archived": True}])
        self.assertEqual([(r["amountCents"], r["note"]) for r in doc["recurring"]], [(2000, "")])
        # Its bills still left their accounts: the archived account Old, opened at 5.00, and Card.
        by = {a["name"]: a["balanceCents"] for a in doc["accounts"]}
        self.assertEqual((by["Old"], by["Card"]), (500 - 900, -550 - 450))

    def test_a_ledger_from_before_copy_version_5_is_in_use(self):
        self.wallet(ledgers=[{"id": 1, "name": "Daily"}])
        self.assertEqual(get("/api/v1/money", self.src())["ledgers"], [{"id": 1, "name": "Daily", "archived": False}])


class Rates(Folder):
    def keep(self, day, usd, **over):
        write_json(os.path.join(self.home, "xrnwal-sync", "data", "rates", f"{day}.json"),
                   {"date": day, "source": "made-up", "usd": usd, **over})

    def test_before_the_first_day_there_are_none(self):
        self.assertEqual(get("/api/v1/rates", self.src()), {"day": None, "source": None, "usd": {}})

    def test_the_newest_days_rates_against_the_dollar(self):
        self.keep("2026-03-09", {"USD": 1.0, "AUD": 1.4})
        self.keep("2026-03-10", {"USD": 1.0, "AUD": 1.5, "VND": 25000, "XXX": "no", "YYY": -1, "ZZZ": True})
        write_json(os.path.join(self.home, "xrnwal-sync", "data", "rates", "notes.json"), {"usd": {"USD": 9}})
        self.assertEqual(get("/api/v1/rates", self.src()),
                         {"day": "2026-03-10", "source": "made-up", "usd": {"USD": 1.0, "AUD": 1.5, "VND": 25000}})

    def test_a_day_that_cant_be_read_gives_way_to_the_one_before(self):
        self.keep("2026-03-09", {"USD": 1.0, "AUD": 1.4})
        with open(os.path.join(self.home, "xrnwal-sync", "data", "rates", "2026-03-10.json"), "w") as f:
            f.write('{"date": "2026-03-10", "usd": {"US')
        self.assertEqual(get("/api/v1/rates", self.src())["day"], "2026-03-09")


class Cards(Folder):
    DECKS = [("d2", "Languages::Japanese", "2026-03-10", 40, 5, 1, 12), ("d1", "Languages", "2026-03-10", 45, 5, 1, 14),
             ("d3", "networks", "2026-03-10", 7, 0, 0, 0)]
    DAYS = [("2026-02-08", 3, 0, 0, 9000, 0, 0, 1), ("2026-03-09", 31, 10, 4, 605000, 0, 0, 1), ("2026-03-10", 12, 2, 1, 90000, 14, 5, 0)]

    def test_the_decks_and_what_is_left_of_today(self):
        make_cards(self.home, self.DECKS, self.DAYS)
        doc = get("/api/v1/cards", self.src())
        self.assertEqual("2026-03-10", doc["day"])
        self.assertEqual(["Languages", "Languages::Japanese", "networks"], [d["name"] for d in doc["decks"]])
        self.assertEqual({"id": "d2", "name": "Languages::Japanese", "cards": 40, "new": 5, "learning": 1, "due": 12}, doc["decks"][1])
        source = get("/api/v1", self.src())["sources"]["cards"]
        self.assertEqual(("xrnlrn", 52), (source["from"], source["cards"]), "a deck's cards have those of the decks under it")
        self.assertIsNotNone(source["updated"])

    def test_the_days_in_a_range(self):
        make_cards(self.home, self.DECKS, self.DAYS)
        doc = get("/api/v1/cards/days", self.src())
        self.assertEqual(("2026-02-09", "2026-03-10"), (doc["from"], doc["to"]))
        self.assertEqual(52, doc["cards"])
        self.assertEqual([
            {"day": "2026-03-09", "answered": 31, "new": 10, "again": 4, "minutes": 10.1, "dueLeft": 0, "newLeft": 0, "done": True, "rounds": 0},
            {"day": "2026-03-10", "answered": 12, "new": 2, "again": 1, "minutes": 1.5, "dueLeft": 14, "newLeft": 5, "done": False, "rounds": 0},
        ], doc["days"])
        older = get("/api/v1/cards/days", self.src(), **{"from": "2026-02-01", "to": "2026-02-28"})
        self.assertEqual(["2026-02-08"], [d["day"] for d in older["days"]])

    def test_steps_of_both_devices_are_rounds_also_on_a_day_without_a_card(self):
        path = make_cards(self.home, self.DECKS, self.DAYS[1:] if self.DAYS[0][0] < "2026-03" else self.DAYS)
        db = sqlite3.connect(path)
        day = (date(2026, 3, 9) - date(1970, 1, 1)).days
        db.execute("INSERT INTO records(kind, id, body) VALUES('settings', 'owner', ?)", (json.dumps({
            "stepDaysPhone": [{str(day): 2, str(day + 2): 1, "x": 5}, 1], "stepDaysLaptop": [{str(day): 1}, 1], "stepLength": ["short", 1]}),))
        db.commit()
        db.close()
        doc = get("/api/v1/cards/days", self.src(), **{"from": "2026-03-08", "to": "2026-03-11"})
        self.assertEqual([("2026-03-09", 31, 3), ("2026-03-10", 12, 0), ("2026-03-11", 0, 1)], [(d["day"], d["answered"], d["rounds"]) for d in doc["days"]])

    def test_practice_rounds_are_counted_on_their_day_apart_from_the_answers(self):
        day = (date(2026, 3, 10) - date(1970, 1, 1)).days
        make_cards(self.home, self.DECKS, self.DAYS, runs=[(day, None), (day, None), (day, 5), (day - 1, None), (day - 200, None)])
        doc = get("/api/v1/cards/days", self.src())
        self.assertEqual([("2026-03-09", 31, 1), ("2026-03-10", 12, 2)], [(d["day"], d["answered"], d["rounds"]) for d in doc["days"]],
                         "a deleted one and one from another month are left out")

    def test_no_cards_or_a_file_that_wont_open_is_empty_not_an_error(self):
        empty = {"day": None, "decks": []}
        self.assertEqual(empty, get("/api/v1/cards", self.src()))
        self.assertEqual({"from": "xrnlrn", "cards": 0, "updated": None}, get("/api/v1", self.src())["sources"]["cards"])
        path = make_cards(self.home)
        self.assertEqual(empty, get("/api/v1/cards", self.src()))
        with open(path, "wb") as f:
            f.write(b"not a database" * 100)
        self.assertEqual((empty, []), (get("/api/v1/cards", self.src()), get("/api/v1/cards/days", self.src())["days"]))

    def test_the_old_folder_is_read_until_the_deploy_moves_it(self):
        # xrnlrn was xrncards until 2026-12-16; its deploy moves ~/xrncards-sync to ~/xrnlrn-sync, before
        # the hub's or after it.
        make_cards(self.home, self.DECKS, self.DAYS, under="xrncards-sync")
        self.assertEqual(["Languages", "Languages::Japanese", "networks"], [d["name"] for d in get("/api/v1/cards", self.src())["decks"]])
        self.assertEqual(2, len(get("/api/v1/cards/days", self.src())["days"]))
        source = get("/api/v1", self.src())["sources"]["cards"]
        self.assertEqual((52, True), (source["cards"], source["updated"] is not None))
        # Moved: the new folder wins.
        make_cards(self.home, self.DECKS[2:], ())
        self.assertEqual(["networks"], [d["name"] for d in get("/api/v1/cards", self.src())["decks"]])
        self.assertEqual(7, get("/api/v1", self.src())["sources"]["cards"]["cards"])

    def test_a_token_for_the_cards_reads_their_days_and_nothing_else(self):
        self.assertEqual(["/api/v1/cards"], tokens.clean_paths(["cards"], api.ROUTES))


class Inventory(Folder):
    def test_items_and_the_shopping_list(self):
        make_home(self.home, [
            {"id": "m", "name": "milk", "room": "food", "category": "Fridge", "quantity": 0, "unit": "bottle",
             "wanted": True, "expiryDate": None, "photo": "/xrnhome/photos/abc", "createdAt": "2026-01-01T00:00:00.000Z",
             "history": [{"date": "2026-03-09T08:00:00.000Z", "action": "Used 1 bottle", "quantityBefore": 1, "quantityAfter": 0}]},
            {"id": "s", "name": "Soap", "room": "household", "category": "Bathroom", "quantity": 3, "wanted": True, "snoozed": True},
        ])
        items = get("/api/v1/inventory", self.src())["items"]
        self.assertEqual([i["name"] for i in items], ["milk", "Soap"])
        milk, soap = items
        self.assertEqual((milk["onShoppingList"], soap["onShoppingList"]), (True, False))
        self.assertEqual(milk["history"][0]["action"], "Used 1 bottle")
        self.assertTrue(milk["hasPhoto"])
        self.assertNotIn("/xrnhome/photos/abc", json.dumps(items))



    def test_a_re_buy_item_that_ran_out_is_on_the_shopping_list_as_in_the_app(self):
        make_home(self.home, [{"id": "r", "name": "Rice", "recurring": True, "quantity": 0},
                              {"id": "t", "name": "Tea", "recurring": True, "quantity": 5}])
        items = get("/api/v1/inventory", self.src())["items"]
        self.assertEqual([(i["name"], i["onShoppingList"]) for i in items], [("Rice", True), ("Tea", False)])
class Songs(Folder):
    def setUp(self):
        super().setUp()
        make_insta(self.home, [
            ("Second Day", "Ca Sĩ Mẫu", 2, "VPOP", ms(2026, 3, 9, 20)),
            ("Before It Began", "Alex Example", -3, "INST", None),
            ("First Day", "Alex Example, Ca Sĩ Mẫu", 1, "VPOP", None),
        ], [("Later Maybe", "", "find the key")])

    def test_the_list_by_day_with_whats_on_hold(self):
        doc = get("/api/v1/songs", self.src())
        self.assertEqual([(s["day"], s["title"]) for s in doc["songs"]],
                         [(-3, "Before It Began"), (1, "First Day"), (2, "Second Day")])
        self.assertEqual(doc["songs"][2]["added"], datetime(2026, 3, 9, 20).astimezone().isoformat())
        self.assertIsNone(doc["songs"][0]["added"])  # imported from the sheet, which kept no times
        self.assertEqual((doc["latestDay"], doc["genres"]), (2, {"VPOP": 2, "INST": 1}))
        self.assertEqual(doc["onHold"], [{"id": 1, "title": "Later Maybe", "artists": "", "note": "find the key", "added": None}])
        self.assertEqual(get("/api/v1", self.src())["sources"]["songs"]["songs"], 3)

    def test_its_the_owners_alone(self):
        doc = get("/api/v1/songs", self.src(), owner=False)
        self.assertEqual((doc["songs"], doc["onHold"], doc["latestDay"]), ([], [], None))
        self.assertEqual(get("/api/v1", self.src(), owner=False)["sources"]["songs"], {"from": "xrnins", "songs": 0, "updated": None})

    def test_no_bot_is_an_empty_list(self):
        os.remove(os.path.join(self.home, "xrnins", "data", "xrnins.sqlite"))
        self.assertEqual(get("/api/v1/songs", self.src())["songs"], [])


class Blocks(Folder):
    def setUp(self):
        super().setUp()
        make_loops(self.home, [habit("gym", "Gym")], [("gym", "2026-03-10", 2)])
        day_start = ms(2026, 3, 10)
        make_rule(self.home, {
            "blocks": {
                "b1": {"id": "b1", "name": "Social", "mode": "ALLOWANCE", "dailyAllowanceMs": 1800000, "opensPerDay": 4,
                       "targetSites": ["example.com"], "targetPackages": ["com.example.feed"], "schedule": None},
                "b2": {"id": "b2", "name": "Games", "mode": "HABIT", "targetDesktopApps": ["game"]},
            },
            "items": {"i1": {"id": "i1", "blockId": "b2", "text": "Go to the gym", "habitId": "gym", "order": 0}},
            "allowance": {"b1": {"phone-1": {"ms": 600000, "opens": 1, "dayStartWall": day_start}}},
            "settings": {"overridePhrase": "I really do need more minutes"},
        }, events=[
            {"t": "blocked", "at": ms(2026, 3, 9, 21), "d": "phone-1", "name": "Feed", "target": "com.example.feed"},
            {"t": "unlock", "at": ms(2026, 3, 10, 7), "d": "laptop-1", "block": "b2", "ms": 3600000, "start": ms(2026, 3, 10, 7)},
            {"t": "break", "at": ms(2026, 2, 1), "d": "phone-1", "ms": 60000},
        ])

    def test_each_block_with_its_state_use_and_needs(self):
        doc = get("/api/v1/blocks", self.src())
        games, social = doc["blocks"]
        self.assertEqual((social["state"], social["usedMs"], social["limitMs"]), ("open", 600000, 1800000))
        self.assertEqual((social["opens"], social["opensLimit"], games["opensLimit"]), (1, 4, None))
        self.assertEqual((social["sites"], social["apps"]), (["example.com"], ["com.example.feed"]))
        self.assertEqual(games["needs"], [{"text": "Go to the gym", "habit": "gym", "done": True, "habitName": "Gym"}])
        self.assertEqual(games["desktopApps"], ["game"])

    def test_the_phrase_that_buys_minutes_never_leaves(self):
        body = json.dumps([get("/api/v1/blocks", self.src()), get("/api/v1/blocks/events", self.src()),
                           get("/api/v1", self.src())])
        self.assertNotIn("I really do need", body)
        self.assertNotIn("overridePhrase", body)

    def test_events_in_a_range_with_block_names(self):
        doc = get("/api/v1/blocks/events", self.src())
        self.assertEqual([e["type"] for e in doc["events"]], ["blocked", "unlock"])
        unlock = doc["events"][1]
        self.assertEqual((unlock["block"], unlock["device"], unlock["ms"]), ("Games", "laptop-1", 3600000))
        self.assertEqual(unlock["start"], datetime(2026, 3, 10, 7).astimezone().isoformat())

    def test_changes_to_the_rules_and_what_a_watching_block_let_by(self):
        at = ms(2026, 3, 10, 8)
        make_rule(self.home, {"blocks": {"b1": {"id": "b1", "name": "Social"}}}, events=[
            {"t": "rule", "at": at, "d": "phone-1", "block": "gone", "name": "Old games", "what": "delete"},
            {"t": "would", "at": at + 1, "d": "phone-1", "block": "b1", "target": "example.com"},
            {"t": "from a newer xrnrule", "at": at + 2, "d": "phone-1"}, {"t": ["blocked"], "at": at + 3}, {"at": at + 4},
        ])
        rule, would = get("/api/v1/blocks/events", self.src())["events"]
        self.assertEqual((rule["type"], rule["what"], rule["block"], rule["name"]), ("rule", "delete", None, "Old games"))
        self.assertEqual((would["type"], would["block"], would["target"]), ("would", "Social", "example.com"))

    def test_a_blocks_caps_and_whether_it_only_watches(self):
        make_rule(self.home, {"blocks": {
            "b1": {"id": "b1", "name": "Social", "mode": "ALLOWANCE", "caps": [{"ms": 600000, "sites": ["example.com", 5]}]},
            "b2": {"id": "b2", "name": "Video", "mode": "ALLOWANCE", "watchSinceWall": 1},
            "b3": {"id": "b3", "name": "Work", "mode": "ALLOWANCE", "enabled": False, "offUntilWall": ms(2026, 3, 9)},
        }, "allowance": {"b1": {"phone-1": {"ms": 600000, "dayStartWall": ms(2026, 3, 10), "targets": {"site:example.com": 600000}}}}}, events=[])
        social, video, work = get("/api/v1/blocks", self.src())["blocks"]
        self.assertEqual((social["state"], social["caps"]), ("open", [
            {"apps": [], "desktopApps": [], "sites": ["example.com"], "usedMs": 600000, "limitMs": 600000, "shut": True}]))
        self.assertEqual((video["state"], video["watching"], video["enabled"]), ("off", True, True))
        self.assertEqual((work["state"], work["enabled"]), ("open", True), "its day to come back on has come")


class ScreenTime(Folder):
    def setUp(self):
        super().setUp()
        support.write_json(os.path.join(self.home, "xrnrule-sync", "data", "users", USER, "usage.json"), {
            "days": {
                "laptop": {
                    "2026-03-10": {"apps": {"zen": 5400000, "steam": 1800000, "odd": "3", "bad": -1},
                                   "sites": {"example.org": 2400000, "news.example.com": 600000}},
                    "2026-03-09": {"apps": {"zen": 600000}, "sites": {}},
                    "2026-02-01": {"apps": {"zen": 999}, "sites": {}},  # before the week
                    "not-a-day": {"apps": {"zen": 1}},
                },
                "laptop-2": {"2026-03-10": {"apps": {"org.example.Editor": 60000}, "sites": {}}},
                # The phone sends its packages, its sites and the names it shows (xrnrule's UsageUpload).
                "phone": {
                    "2026-03-10": {"apps": {"com.example.reader": 3600000, "com.example.chat": 300000},
                                   "sites": {"example.org": 600000}},
                    "2026-03-09": {"apps": {"com.example.reader": 60000}, "sites": {}},
                },
            },
            "names": {"zen": "Zen Browser", "steam": "Steam", "com.example.reader": "Reader"},
        })

    @staticmethod
    def row(doc, day, device):
        return next(d for d in doc["days"] if (d["day"], d["device"]) == (day, device))

    def test_each_day_on_each_device_with_its_apps_and_sites_most_first(self):
        doc = get("/api/v1/screen-time", self.src())
        self.assertEqual((doc["from"], doc["to"]), ("2026-03-04", "2026-03-10"))
        self.assertEqual([(d["day"], d["device"]) for d in doc["days"]],
                         [("2026-03-09", "laptop"), ("2026-03-09", "phone"),
                          ("2026-03-10", "laptop"), ("2026-03-10", "laptop-2"), ("2026-03-10", "phone")])
        today = self.row(doc, "2026-03-10", "laptop")
        self.assertEqual(today["totalMs"], 7200000)  # the apps': the sites are part of the browser's
        self.assertEqual(today["apps"], [{"id": "zen", "name": "Zen Browser", "ms": 5400000},
                                         {"id": "steam", "name": "Steam", "ms": 1800000}])
        self.assertEqual(today["sites"], [{"host": "example.org", "ms": 2400000}, {"host": "news.example.com", "ms": 600000}])
        self.assertEqual(self.row(doc, "2026-03-10", "laptop-2")["apps"][0]["name"], "org.example.Editor")  # no name given: its id

    def test_the_phones_days_come_beside_the_laptops_each_its_own(self):
        doc = get("/api/v1/screen-time", self.src())
        phone = self.row(doc, "2026-03-10", "phone")
        self.assertEqual(phone["totalMs"], 3900000)  # its own apps' alone, not the laptop's too
        self.assertEqual(phone["apps"], [{"id": "com.example.reader", "name": "Reader", "ms": 3600000},
                                         {"id": "com.example.chat", "name": "com.example.chat", "ms": 300000}])
        self.assertEqual(phone["sites"], [{"host": "example.org", "ms": 600000}])
        self.assertEqual(self.row(doc, "2026-03-10", "laptop")["sites"][0], {"host": "example.org", "ms": 2400000})
        only = get("/api/v1/screen-time", self.src(), device="phone")
        self.assertEqual([(d["day"], d["device"], d["totalMs"]) for d in only["days"]],
                         [("2026-03-09", "phone", 60000), ("2026-03-10", "phone", 3900000)])

    def test_a_range_and_one_device(self):
        doc = get("/api/v1/screen-time", self.src(), **{"from": "2026-02-01", "to": "2026-02-28", "device": "laptop"})
        self.assertEqual([(d["day"], d["totalMs"]) for d in doc["days"]], [("2026-02-01", 999)])
        self.assertEqual(get("/api/v1/screen-time", self.src(), device="tablet")["days"], [])
        with self.assertRaises(api.BadRequest):
            get("/api/v1/screen-time", self.src(), **{"from": "last week"})

    def test_none_kept_is_no_days(self):
        os.remove(os.path.join(self.home, "xrnrule-sync", "data", "users", USER, "usage.json"))
        self.assertEqual(get("/api/v1/screen-time", self.src())["days"], [])
        self.assertEqual(get("/api/v1", self.src())["sources"]["screenTime"], {"from": "xrnrule", "devices": [], "updated": None})

    def test_the_index_names_the_devices_that_count(self):
        self.assertEqual(get("/api/v1", self.src())["sources"]["screenTime"]["devices"], ["laptop", "laptop-2", "phone"])


class Index(Folder):
    def test_it_lists_every_endpoint_and_what_each_source_holds(self):
        make_loops(self.home, [habit("gym", "Gym")], [])
        doc = get("/api/v1", self.src())
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["sources"]["habits"]["habits"], 1)
        self.assertIsNotNone(doc["sources"]["habits"]["updated"])
        self.assertIsNone(doc["sources"]["money"]["updated"])  # no wallet here
        paths = [e["path"] for e in doc["endpoints"]]
        self.assertEqual(paths, list(api.ROUTES))
        self.assertNotIn("xrntube", json.dumps(doc))
        self.assertEqual(doc["sources"]["health"], {"from": "xrnfit", "records": 0, "updated": None})

    def test_an_unknown_path_has_no_answer(self):
        self.assertIsNone(get("/api/v1/tube", self.src()))
        self.assertIsNotNone(get("/api/v1/", self.src()))


class HubEvents(Folder):
    def test_events_in_a_range_with_their_detail(self):
        data = os.path.join(self.home, "hubdata")
        log = HubLog(data)
        log.add(USER, [
            {"app": "xrnmail", "kind": "state.held", "at": ms(2026, 3, 9, 12), "value": 4, "detail": {"held": 4}},
            {"app": "xrnsheet", "kind": "ping", "at": ms(2026, 3, 9, 13)},
            {"app": "xrnmail", "kind": "batch", "at": ms(2026, 2, 1), "value": 1},
        ])
        doc = get("/api/v1/events", self.src(), log, app="xrnmail")
        self.assertEqual(len(doc["events"]), 1)
        self.assertEqual(doc["events"][0]["detail"], {"held": 4})
        self.assertEqual(doc["events"][0]["at"], datetime(2026, 3, 9, 12).astimezone().isoformat())
        self.assertEqual(len(get("/api/v1/events", self.src(), log)["events"]), 2)


class Health(Folder):
    def setUp(self):
        super().setUp()
        self.log = HubLog(os.path.join(self.home, "hubdata"))
        t = ms(2026, 3, 9, 23)
        put = lambda source, *records: health.write(self.log, USER, {"source": source, "upsert": list(records)})
        put("gadgetbridge",
            {"id": "s1", "kind": "steps", "start": ms(2026, 3, 10, 9), "end": ms(2026, 3, 10, 10), "value": 4321},
            {"id": "s0", "kind": "steps", "start": ms(2026, 3, 8, 9), "end": ms(2026, 3, 8, 10), "value": 9000},
            {"id": "h1", "kind": "heart_rate", "samples": [[ms(2026, 3, 10, 9), 64], [ms(2026, 3, 10, 13), 80]]},
            {"id": "h0", "kind": "heart_rate", "samples": [[ms(2026, 3, 2, 9), 70]]},
            {"id": "r1", "kind": "resting_heart_rate", "start": ms(2026, 3, 10, 8), "value": 56},
            {"id": "z1", "kind": "sleep", "start": t, "end": t + 7 * 3_600_000,
             "stages": [[t, t + 3 * 3_600_000, "light"], [t + 3 * 3_600_000, t + 7 * 3_600_000, "deep"]]})
        put("import-mifitness",
            {"id": "s9", "kind": "steps", "start": ms(2026, 3, 10, 0), "end": ms(2026, 3, 10, 23), "value": 99})
        put("import-renpho", {"id": "w0", "kind": "weight", "start": ms(2025, 3, 1, 7), "value": 75})
        put("xrnfit-scale", {"id": "w1", "kind": "weight", "start": ms(2026, 3, 10, 7), "value": 72.35, "impedance": 512})

    def test_now_has_today_last_night_heart_rate_and_the_latest_weight(self):
        doc = get("/api/v1/health", self.src(), self.log)
        self.assertEqual((doc["today"], doc["steps"]), ("2026-03-10", 4321))
        self.assertEqual((doc["sleep"]["day"], doc["sleep"]["minutes"], doc["sleep"]["source"]), ("2026-03-10", 420, "gadgetbridge"))
        self.assertEqual(doc["sleep"]["stages"][1], {"start": datetime(2026, 3, 10, 2).astimezone().isoformat(),
                                                     "end": datetime(2026, 3, 10, 6).astimezone().isoformat(), "stage": "deep"})
        self.assertEqual(doc["heartRate"], {"latest": {"at": datetime(2026, 3, 10, 13).astimezone().isoformat(), "bpm": 80},
                                            "resting": 56})
        self.assertEqual(doc["weight"], {"at": datetime(2026, 3, 10, 7).astimezone().isoformat(), "kg": 72.35, "impedance": 512})
        self.assertEqual(doc["held"], {"steps": 3, "heartRate": 3, "sleep": 1, "weight": 2, "spo2": 0, "stress": 0,
                                       "distance": 0, "activeEnergy": 0, "first": "2025-03-01", "last": "2026-03-10"})
        self.assertEqual((doc["spo2"], doc["stress"]), (None, None))

    def test_last_night_is_yesterdays_before_tonights_lands(self):
        doc = get("/api/v1/health", self.src(), self.log, now=datetime(2026, 3, 11, 9))
        self.assertEqual((doc["sleep"]["day"], doc["steps"]), ("2026-03-10", None))

    def test_nothing_kept_reads_as_empty(self):
        doc = get("/api/v1/health", self.src(), HubLog(os.path.join(self.home, "empty")))
        self.assertEqual({k: doc[k] for k in ("steps", "sleep", "heartRate", "weight")},
                         {"steps": None, "sleep": None, "heartRate": None, "weight": None})

    def test_the_same_days_asked_again_are_not_worked_out_again(self):
        # xrnfit asks the same ranges again and again, a year at a time; with nothing new in between,
        # the summary from the first answer serves (three year-long ones together took 15 to 17 s).
        real, worked = health.days, []
        with mock.patch.object(health, "days", side_effect=lambda *a: worked.append(a) or real(*a)):
            first = get("/api/v1/health/days", self.src(), self.log, **{"from": "2026-03-08", "to": "2026-03-10"})
            again = get("/api/v1/health/days", self.src(), self.log, **{"from": "2026-03-08", "to": "2026-03-10"})
        self.assertEqual(again, first)
        self.assertEqual(len(worked), 1)

    def test_days_list_every_day_in_the_range(self):
        doc = get("/api/v1/health/days", self.src(), self.log, **{"from": "2026-03-08", "to": "2026-03-10"})
        self.assertEqual([d["date"] for d in doc["days"]], ["2026-03-08", "2026-03-09", "2026-03-10"])
        empty, today = doc["days"][1], doc["days"][2]
        self.assertEqual(empty, {"date": "2026-03-09", "steps": None, "sleep": None, "heartRate": None, "weightKg": None,
                                 "spo2": None, "stress": None, "distance": None, "activeEnergy": None})
        self.assertEqual(today["steps"], 4321)  # the watch's day, not the export's too
        self.assertEqual(today["heartRate"], {"min": 64, "avg": 72, "max": 80, "resting": 56})
        self.assertEqual({k: today["sleep"][k] for k in ("minutes", "light", "deep", "awake")},
                         {"minutes": 420, "light": 180, "deep": 240, "awake": 0})
        self.assertEqual(today["sleep"]["start"], datetime(2026, 3, 9, 23).astimezone().isoformat())
        self.assertEqual(today["weightKg"], 72.35)

    def test_spo2_and_stress_come_by_day_and_as_the_latest_reading(self):
        health.write(self.log, USER, {"source": "xrnfit-watch", "upsert": [
            {"id": "o1", "kind": "spo2", "samples": [[ms(2026, 3, 10, 2), 95], [ms(2026, 3, 10, 4), 97]]},
            {"id": "t1", "kind": "stress", "samples": [[ms(2026, 3, 10, 9), 22], [ms(2026, 3, 10, 12), 48]]}]})
        day = get("/api/v1/health/days", self.src(), self.log, **{"from": "2026-03-10", "to": "2026-03-10"})["days"][0]
        self.assertEqual((day["spo2"], day["stress"]), ({"min": 95, "avg": 96, "max": 97}, {"min": 22, "avg": 35, "max": 48}))
        doc = get("/api/v1/health", self.src(), self.log)
        self.assertEqual(doc["spo2"], {"at": datetime(2026, 3, 10, 4).astimezone().isoformat(), "percent": 97})
        self.assertEqual(doc["stress"], {"at": datetime(2026, 3, 10, 12).astimezone().isoformat(), "level": 48})
        self.assertEqual((doc["held"]["spo2"], doc["held"]["stress"]), (2, 2))

    def test_distance_and_active_energy_come_by_day_and_as_todays_totals(self):
        health.write(self.log, USER, {"source": "xrnfit-watch", "upsert": [
            {"id": "d1", "kind": "distance", "start": ms(2026, 3, 10, 9), "end": ms(2026, 3, 10, 10), "value": 3200},
            {"id": "d2", "kind": "distance", "start": ms(2026, 3, 9, 9), "end": ms(2026, 3, 9, 10), "value": 1500},
            {"id": "e1", "kind": "active_energy", "start": ms(2026, 3, 10, 9), "end": ms(2026, 3, 10, 10), "value": 210.4}]})
        found = get("/api/v1/health/days", self.src(), self.log, **{"from": "2026-03-09", "to": "2026-03-10"})["days"]
        self.assertEqual([(d["distance"], d["activeEnergy"]) for d in found], [(1500, None), (3200, 210)])
        doc = get("/api/v1/health", self.src(), self.log)
        self.assertEqual((doc["distance"], doc["activeEnergy"]), (3200, 210))
        self.assertEqual((doc["held"]["distance"], doc["held"]["activeEnergy"]), (2, 1))

    def test_the_phones_steps_count_in_the_hours_the_watch_was_off(self):
        health.write(self.log, USER, {"source": "phone", "upsert": [
            {"id": "p1", "kind": "steps", "start": ms(2026, 3, 10, 12), "end": ms(2026, 3, 10, 13), "value": 2000}]})
        self.assertEqual(get("/api/v1/health", self.src(), self.log)["steps"], 6321)  # was the watch's 4,321
        day = get("/api/v1/health/days", self.src(), self.log, **{"from": "2026-03-10", "to": "2026-03-10"})["days"][0]
        self.assertEqual(day["steps"], 6321)
        self.assertEqual(get("/api/v1/health/steps", self.src(), self.log)["buckets"],
                         [[ms(2026, 3, 10, 9), 4321], [ms(2026, 3, 10, 12), 2000]])

    def test_the_watchs_own_count_raises_a_days_steps_and_never_adds_to_them(self):
        live = lambda day, count: health.set_live(self.log, USER, {"day": day, "steps": count, "at": ms(2026, 3, 10, 13)},
                                                  now_ms=ms(2026, 3, 10, 14))
        live("2026-03-10", 7000)  # more than the 4,321 the records have
        live("2026-03-09", 2500)  # a day with no records at all
        live("2026-03-08", 5000)  # less than the 9,000 the records have
        self.assertEqual(get("/api/v1/health", self.src(), self.log)["steps"], 7000)
        days = get("/api/v1/health/days", self.src(), self.log, **{"from": "2026-03-08", "to": "2026-03-10"})["days"]
        self.assertEqual([d["steps"] for d in days], [9000, 2500, 7000])
        self.assertEqual(days[1]["distance"], None)
        # The buckets are the records', with no time of day to put the rest in.
        self.assertEqual(get("/api/v1/health/steps", self.src(), self.log)["buckets"], [[ms(2026, 3, 10, 9), 4321]])
        self.assertEqual(get("/api/v1/health/steps", self.src(), self.log, **{"from": "2026-03-09", "to": "2026-03-09"})["buckets"], [])

    def test_days_default_to_the_last_30_and_stop_at_400(self):
        doc = get("/api/v1/health/days", self.src(), self.log)
        self.assertEqual((doc["from"], doc["to"], len(doc["days"])), ("2026-02-09", "2026-03-10", 30))
        with self.assertRaises(api.BadRequest):
            get("/api/v1/health/days", self.src(), self.log, **{"from": "2025-01-01", "to": "2026-03-10"})

    def test_heart_rate_samples_default_to_today_and_stop_at_a_week(self):
        doc = get("/api/v1/health/heart-rate", self.src(), self.log)
        self.assertEqual([s["bpm"] for s in doc["samples"]], [64, 80])
        doc = get("/api/v1/health/heart-rate", self.src(), self.log, **{"from": "2026-03-04"})
        self.assertEqual(len(doc["samples"]), 2)
        with self.assertRaises(api.BadRequest) as caught:
            get("/api/v1/health/heart-rate", self.src(), self.log, **{"from": "2026-03-03"})
        self.assertEqual(str(caught.exception), "at most 7 days at once")

    def test_steps_come_in_buckets_of_every_minutes(self):
        doc = get("/api/v1/health/steps", self.src(), self.log, every="30")
        self.assertEqual(doc, {"from": "2026-03-10", "to": "2026-03-10", "every": 30,
                               "buckets": [[ms(2026, 3, 10, 9), 2160], [ms(2026, 3, 10, 9, 30), 2161]]})
        self.assertEqual(get("/api/v1/health/steps", self.src(), self.log)["every"], 60)
        # 56 days by the half hour, xrnfit's "usual by this time", is allowed.
        get("/api/v1/health/steps", self.src(), self.log, every="30", **{"from": "2026-01-14"})
        for every in ("0", "1441", "abc", "-5", "1.5"):
            with self.subTest(every=every), self.assertRaises(api.BadRequest):
                get("/api/v1/health/steps", self.src(), self.log, every=every)
        with self.assertRaises(api.BadRequest) as caught:  # 8 days by the minute
            get("/api/v1/health/steps", self.src(), self.log, every="1", **{"from": "2026-03-03"})
        self.assertIn("at most 10000 buckets", str(caught.exception))

    def test_spo2_and_stress_samples_default_to_today_and_stop_at_a_week(self):
        health.write(self.log, USER, {"source": "xrnfit-watch", "upsert": [
            {"id": "o1", "kind": "spo2", "samples": [[ms(2026, 3, 10, 2), 95], [ms(2026, 3, 9, 4), 97]]},
            {"id": "t1", "kind": "stress", "samples": [[ms(2026, 3, 10, 9), 22]]}]})
        doc = get("/api/v1/health/spo2", self.src(), self.log)
        self.assertEqual(doc, {"from": "2026-03-10", "to": "2026-03-10",
                               "samples": [{"at": datetime(2026, 3, 10, 2).astimezone().isoformat(), "percent": 95}]})
        doc = get("/api/v1/health/spo2", self.src(), self.log, **{"from": "2026-03-09"})
        self.assertEqual([s["percent"] for s in doc["samples"]], [97, 95])
        doc = get("/api/v1/health/stress", self.src(), self.log)
        self.assertEqual(doc["samples"], [{"at": datetime(2026, 3, 10, 9).astimezone().isoformat(), "level": 22}])
        for path in ("/api/v1/health/spo2", "/api/v1/health/stress"):
            with self.subTest(path=path), self.assertRaises(api.BadRequest):
                get(path, self.src(), self.log, **{"from": "2026-03-03"})

    def test_sleep_sessions_with_their_stages(self):
        doc = get("/api/v1/health/sleep", self.src(), self.log)
        self.assertEqual(len(doc["sessions"]), 1)
        self.assertEqual([s["stage"] for s in doc["sessions"][0]["stages"]], ["light", "deep"])

    def test_weighings_from_every_source_for_a_year(self):
        doc = get("/api/v1/health/weight", self.src(), self.log)
        self.assertEqual(doc["from"], "2025-03-11")
        self.assertEqual(doc["weighings"], [{"at": datetime(2026, 3, 10, 7).astimezone().isoformat(), "kg": 72.35,
                                             "impedance": 512, "source": "xrnfit-scale", "id": "w1"}])
        doc = get("/api/v1/health/weight", self.src(), self.log, **{"from": "2000-01-01"})
        self.assertEqual([w["source"] for w in doc["weighings"]], ["import-renpho", "xrnfit-scale"])
        self.assertNotIn("impedance", doc["weighings"][0])
        self.assertNotIn("body", doc["weighings"][1])

    def test_a_weighing_brings_the_scale_apps_own_figures(self):
        body = {"fat": 21.4, "bmr": 1712}
        rec = {"id": "rb", "kind": "weight", "start": ms(2026, 3, 9, 7), "value": 79.15, "body": body}
        health.write(self.log, USER, {"source": "import-renpho", "upsert": [rec]}, now_ms=ms(2026, 3, 10, 14))
        doc = get("/api/v1/health/weight", self.src(), self.log, **{"from": "2026-03-09", "to": "2026-03-09"})
        self.assertEqual(doc["weighings"][0]["body"], body)

    def test_the_index_counts_what_is_kept(self):
        doc = get("/api/v1", self.src(), self.log)
        self.assertEqual(doc["sources"]["health"]["records"], 10)  # a heart-rate sample is a row
        self.assertIsNotNone(doc["sources"]["health"]["updated"])


def token_parts(token):
    """(id, secret) of a token. The secret is URL-safe base64, whose letters include "_", so a token
    can't be split on "_": one in 64 secrets starts with it and about half hold one."""
    return tokens.TOKEN.fullmatch(token).groups()


class Tokens(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp(prefix="xrnhub-tokens-")
        self.addCleanup(shutil.rmtree, self.data)
        self.names = [USER]
        self.store = tokens.Tokens(self.data, lambda: self.names)

    def test_a_token_reads_as_its_user_and_only_its_hash_is_kept(self):
        token = self.store.add(USER, "scripts")
        self.assertRegex(token, tokens.TOKEN)
        self.assertEqual(self.store.user_for(f"Bearer {token}"), USER)
        with open(self.store.path(USER)) as f:
            kept = f.read()
        self.assertNotIn(token_parts(token)[1], kept)
        self.assertEqual(os.stat(self.store.path(USER)).st_mode & 0o777, 0o600)

    def test_a_secret_with_underscores_reads_and_is_never_kept(self):
        # This test split the token on "_" and looked for the third piece in the file: for a secret
        # starting with "_" that was "", which every file holds, and for one with "_" a little way in,
        # a letter or two that the hashes often hold. About one run in 40 failed.
        secret = "_" + "Ab_9" * 10 + "_A"
        drawn = {32: base64.urlsafe_b64decode(secret + "="), 4: bytes.fromhex("0a0b0c0d")}
        with mock.patch.object(tokens.secrets, "token_bytes", side_effect=lambda n: drawn[n]):
            token = self.store.add(USER, "scripts")
        self.assertEqual(token, f"xrnhub_0a0b0c0d_{secret}")
        self.assertEqual(token_parts(token), ("0a0b0c0d", secret))
        self.assertEqual(self.store.user_for(f"Bearer {token}"), USER)
        with open(self.store.path(USER)) as f:
            kept = f.read()
        self.assertNotIn(secret, kept)
        self.assertNotIn(token_parts(token)[1], kept)
        self.assertTrue(self.store.revoke(USER, "0a0b0c0d"))
        self.assertIsNone(self.store.user_for(f"Bearer {token}"))

    def test_a_wrong_revoked_or_orphaned_token_reads_as_no_one(self):
        token = self.store.add(USER, "scripts")
        token_id = token_parts(token)[0]
        self.assertIsNone(self.store.user_for(f"Bearer {token[:-1]}{'A' if token[-1] != 'A' else 'B'}"))
        self.assertIsNone(self.store.user_for(f"Basic {token}"))
        self.assertIsNone(self.store.user_for("Bearer xrnhub_zz_short"))
        self.names = []  # taken out of the users file
        self.assertIsNone(self.store.user_for(f"Bearer {token}"))
        self.names = [USER]
        self.assertTrue(self.store.revoke(USER, token_id))
        self.assertIsNone(self.store.user_for(f"Bearer {token}"))
        self.assertFalse(self.store.revoke(USER, token_id))

    def test_a_token_with_paths_reads_those_and_nothing_else(self):
        # Every token read all of /api/v1 (money, calendar, health, screen time), the auto-ticks'
        # one too, which needs four of its answers.
        token = self.store.add(USER, "auto ticks", paths=["/api/v1/health/weight", "/api/v1/calendar"])
        bearer = f"Bearer {token}"
        self.assertEqual(self.store.check(bearer, "/api/v1/health/weight"), (USER, False))
        self.assertEqual(self.store.check(bearer, "/api/v1/calendar/"), (USER, False))
        for elsewhere in ("/api/v1", "/api/v1/money", "/api/v1/health", "/api/v1/health/weightless", "/api/v1/calendars"):
            self.assertEqual(self.store.check(bearer, elsewhere), (None, True), elsewhere)
        self.assertIsNone(self.store.user_for(bearer, "/api/v1/money"))
        everything = self.store.add(USER, "laptop")
        self.assertEqual(self.store.check(f"Bearer {everything}", "/api/v1/money"), (USER, False))
        self.assertEqual(self.store.check("Bearer xrnhub_00000000_" + "A" * 43, "/api/v1"), (None, False))

    def test_a_path_is_a_part_of_the_api_or_it_is_refused(self):
        self.assertEqual(tokens.clean_paths(["health/weight", "/api/v1/calendar", "money"], api.ROUTES),
                         ["/api/v1/health/weight", "/api/v1/calendar", "/api/v1/money"])
        for bad in (["health/wieght"], ["/api/today"], ["../server"], [""], ["health/weight?from=x"]):
            with self.assertRaises(ValueError, msg=bad):
                tokens.clean_paths(bad, api.ROUTES)

    def test_when_a_token_was_last_used_is_written_now_and_then(self):
        clock = [1_800_000_000.0]
        store = tokens.Tokens(self.data, lambda: self.names, clock=lambda: clock[0])
        token = store.add(USER, "scripts")
        token_id = token_parts(token)[0]
        self.assertEqual(store.last_used(USER), {})
        store.check(f"Bearer {token}", "/api/v1")
        self.assertEqual(store.last_used(USER), {token_id: 1_800_000_000})
        clock[0] += 300
        store.check(f"Bearer {token}", "/api/v1")
        self.assertEqual(store.last_used(USER), {token_id: 1_800_000_000}, "not written on every request")
        clock[0] += 301
        store.check(f"Bearer {token}", "/api/v1")
        self.assertEqual(store.last_used(USER), {token_id: 1_800_000_601})
        self.assertEqual(os.stat(store.seen_path(USER)).st_mode & 0o777, 0o600)
        store.check(f"Bearer {token[:-1]}{'A' if token[-1] != 'A' else 'B'}", "/api/v1")  # a wrong one isn't a use
        self.assertEqual(store.last_used(USER), {token_id: 1_800_000_601})

    def test_names_are_checked(self):
        for bad in ("", "x" * 61, "line\nbreak"):
            with self.assertRaises(ValueError):
                self.store.add(USER, bad)

    def test_the_command_line_adds_lists_and_revokes(self):
        users = os.path.join(self.data, "users.htpasswd")
        with open(users, "w") as f:
            f.write(f"{USER}:x\nsomeone:y\n")
        args = ["--data", self.data, "--users", users]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            tokens.cli(["add", "laptop", *args])
        token = out.getvalue().strip()
        self.assertEqual(self.store.user_for(f"Bearer {token}"), USER)  # the first user, by default
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tokens.cli(["list", *args])
        self.assertIn("laptop", out.getvalue())
        self.assertNotIn(token, out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            tokens.cli(["revoke", token_parts(token)[0], *args])
        self.assertIsNone(self.store.user_for(f"Bearer {token}"))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            tokens.cli(["add", "x", "--user", "nobody", *args])

    def test_the_command_line_limits_paths_and_lists_last_use(self):
        users = os.path.join(self.data, "users.htpasswd")
        with open(users, "w") as f:
            f.write(f"{USER}:x\n")
        args = ["--data", self.data, "--users", users]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            tokens.cli(["add", "auto ticks", "--paths", "health/weight,calendar,money/transactions,inventory", *args])
        token = out.getvalue().strip()
        self.assertEqual(self.store.check(f"Bearer {token}", "/api/v1/inventory"), (USER, False))
        self.assertEqual(self.store.check(f"Bearer {token}", "/api/v1/money"), (None, True))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            tokens.cli(["list", *args])
        listed = out.getvalue()
        self.assertIn("used", listed)
        self.assertIn("/api/v1/health/weight /api/v1/calendar /api/v1/money/transactions /api/v1/inventory", listed)
        self.assertNotIn("never", listed)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            tokens.cli(["add", "typo", "--paths", "health/wieght", *args])
        self.assertEqual(len(self.store.read(USER)), 1)


class OverHttp(unittest.TestCase):
    """Who may read /api/v1, through the real server."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="xrnhub-api-http-")
        cls.home = os.path.join(cls.folder, "home")
        os.makedirs(cls.home)
        cls.users = os.path.join(cls.folder, "users")
        with open(cls.users, "w") as f:
            f.write(f"{USER}:{bcrypt.hashpw(PW.encode(), bcrypt.gensalt(4)).decode()}\n")
        make_loops(cls.home, [habit("gym", "Gym")], [])
        cls.hub = xrnhub.Hub(os.path.join(cls.folder, "data"), cls.users, cls.home, os.path.join(support.ROOT, "web"))
        xrnhub.Handler.hub = cls.hub
        login.FAIL_DELAY_S = 0
        cls.srv = xrnhub.HubServer(("127.0.0.1", 0), xrnhub.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.token = cls.hub.tokens.add(USER, "tests")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.folder)

    def setUp(self):
        self.hub.login.failures.clear()

    def call(self, method, path, auth=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Authorization": auth} if auth else {}
        data = json.dumps(body).encode() if body is not None else None
        if data:
            headers["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        out = r.read()
        c.close()
        return r.status, out

    def basic(self):
        return "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()

    def test_a_token_reads_the_api_under_either_path(self):
        for path in ("/api/v1", "/xrnhub/api/v1/habits", "/api/v1/habits/entries?from=2026-01-01&to=2026-01-02"):
            status, out = self.call("GET", path, f"Bearer {self.token}")
            self.assertEqual(status, 200, path)
            self.assertIsInstance(json.loads(out), dict)

    def test_the_owner_is_the_first_user(self):
        make_insta(self.home, [("Only Song", "Someone", 1, "MISC", None)])
        status, out = self.call("GET", "/api/v1/songs", f"Bearer {self.token}")
        self.assertEqual((status, [s["title"] for s in json.loads(out)["songs"]]), (200, ["Only Song"]))

    def test_the_password_reads_it_too(self):
        self.assertEqual(self.call("GET", "/api/v1/habits", self.basic())[0], 200)

    def test_a_token_reads_nothing_else_and_writes_nothing(self):
        bearer = f"Bearer {self.token}"
        for path in ("/api/today", "/api/review", "/api/rules", "/api/server/now"):
            self.assertEqual(self.call("GET", path, bearer)[0], 401, path)
        self.assertEqual(self.call("POST", "/api/events", bearer, {"events": [{"app": "x", "kind": "y", "at": 1}]})[0], 401)
        heavier = {"source": "gadgetbridge", "upsert": [{"id": "w", "kind": "weight", "start": ms(2026, 3, 10), "value": 200}]}
        self.assertEqual(self.call("POST", "/api/health", bearer, heavier)[0], 401)
        today = datetime.now()
        count = {"day": today.date().isoformat(), "steps": 99_000, "at": int(today.timestamp() * 1000)}
        self.assertEqual(self.call("POST", "/api/health/live", bearer, count)[0], 401)
        status, out = self.call("GET", "/api/v1/health", bearer)
        self.assertEqual(status, 200)
        self.assertIsNone(json.loads(out)["steps"])
        self.assertEqual(self.call("POST", "/api/session", bearer)[0], 401)

    def test_a_token_outside_its_paths_is_refused_and_guessed_nothing(self):
        limited = self.hub.tokens.add(USER, "auto ticks", paths=["/api/v1/health/weight"])
        self.assertEqual(self.call("GET", "/xrnhub/api/v1/health/weight", f"Bearer {limited}")[0], 200)
        for _ in range(login.FAIL_LIMIT + 2):
            status, out = self.call("GET", "/api/v1/money", f"Bearer {limited}")
            self.assertEqual((status, out), (403, b"this token doesn't reach that"))
        self.assertEqual(self.call("GET", "/api/v1/habits", self.basic())[0], 200, "not locked out")

    def test_no_login_or_a_wrong_token_is_refused_and_counted(self):
        self.assertEqual(self.call("GET", "/api/v1")[0], 401)
        wrong = "Bearer xrnhub_00000000_" + "A" * 43
        for _ in range(10):
            self.assertEqual(self.call("GET", "/api/v1", wrong)[0], 401)
        self.assertEqual(self.call("GET", "/api/v1", wrong)[0], 429)

    def test_a_token_in_use_gives_no_guesses_back(self):
        # Every right login cleared its address's whole count, a token's too: a token holder (or
        # anyone behind the same address as a script using one) could guess the password nine
        # times, use the token once, and go on for ever. docs/api.md: a token risks what it can
        # see, never what it can change.
        wrong = "Basic " + base64.b64encode(f"{USER}:nope".encode()).decode()
        for _ in range(login.FAIL_LIMIT - 1):
            self.assertEqual(self.call("GET", "/api/v1", wrong)[0], 401)
            self.assertEqual(self.call("GET", "/api/v1", f"Bearer {self.token}")[0], 200)
        self.assertEqual(self.call("GET", "/api/v1", wrong)[0], 401)
        self.assertEqual(self.call("GET", "/api/v1", wrong)[0], 429)

    def test_bad_requests_and_unknown_paths(self):
        bearer = f"Bearer {self.token}"
        status, out = self.call("GET", "/api/v1/calendar?from=yesterday", bearer)
        self.assertEqual((status, out), (400, b"from must be a day, as 2026-11-15"))
        self.assertEqual(self.call("GET", "/api/v1/tube", bearer)[0], 404)


if __name__ == "__main__":
    unittest.main()
