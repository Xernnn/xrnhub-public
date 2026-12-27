import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import support
from support import USER, habit, ics, make_calendar, make_cards, make_home, make_loops, make_rule, make_wallet, ms
from hublib import daybook, health, rules, sources
from hublib.log import HubLog
from hublib.sources import Sources

NOW = datetime(2026, 11, 6, 15, 0)
WEEK_AGO = date(2026, 10, 31)
BARE = SimpleNamespace(entry_times={}, entry_notes={}, entry_auto={})


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-test-")
        self.addCleanup(shutil.rmtree, self.home)
        self.log = HubLog(self.home + "/hub")

    def src(self):
        s = Sources(self.home, USER)
        s.calendar.sweep()
        return s


class HabitLogic(unittest.TestCase):
    def test_habit_day_starts_late(self):
        self.assertEqual(daybook.habit_day(datetime(2026, 11, 6, 1, 30), 3), date(2026, 11, 5))
        self.assertEqual(daybook.habit_day(datetime(2026, 11, 6, 3, 0), 3), date(2026, 11, 6))

    def test_ticks(self):
        h = {"type": 0, "targetType": 0, "targetValue": 0}
        self.assertEqual([daybook.habit_done(h, v) for v in (None, -1, 0, 1, 2, 3)],
                         [False, False, False, True, True, False])

    def test_at_least_is_in_thousandths(self):
        h = {"type": 1, "targetType": 0, "targetValue": 2.0}
        self.assertTrue(daybook.habit_done(h, 2000))
        self.assertFalse(daybook.habit_done(h, 1999))

    def test_at_most(self):
        h = {"type": 1, "targetType": 1, "targetValue": 2.0}
        self.assertTrue(daybook.habit_done(h, 2000))
        self.assertFalse(daybook.habit_done(h, 2001))

    def test_a_weekly_habit_only_counts_when_done(self):
        weekly = {"id": "w", "name": "W", "archived": False, "type": 0, "targetType": 0, "targetValue": 0,
                  "freqNum": 3, "freqDen": 7, "unit": "", "color": 1}
        rows = daybook.habit_rows(BARE, [weekly], {}, date(2026, 11, 6))
        self.assertEqual(daybook.habit_score(rows), {"done": 0, "total": 0})
        rows = daybook.habit_rows(BARE, [weekly], {"w": {"2026-11-06": 2}}, date(2026, 11, 6))
        self.assertEqual(daybook.habit_score(rows), {"done": 1, "total": 1})

    def test_a_skipped_day_leaves_the_score_alone(self):
        h = {"id": "a", "name": "A", "archived": False, "type": 0, "targetType": 0, "targetValue": 0,
             "freqNum": 1, "freqDen": 1, "unit": "", "color": 1}
        rows = daybook.habit_rows(BARE, [h], {"a": {"2026-11-06": 3}}, date(2026, 11, 6))
        self.assertEqual(daybook.habit_score(rows)["total"], 0)
        self.assertTrue(rows[0]["skipped"])


    def test_a_number_habits_skip_is_skipped_never_done_and_never_a_miss(self):
        # The entry 3 is 0.003 of an amount: under an at-most limit it read as done (a tick on Today
        # and a higher score), short of an at-least target as a miss (a lower one).
        base = {"archived": False, "type": 1, "freqNum": 1, "freqDen": 1, "unit": "", "color": 1}
        at_most = {**base, "id": "m", "name": "Screen", "targetType": 1, "targetValue": 45}
        at_least = {**base, "id": "l", "name": "Run", "targetType": 0, "targetValue": 2}
        for h in (at_most, at_least):
            self.assertEqual(daybook.habit_state(h, daybook.SKIP), {"done": False, "skipped": True, "counts": False}, h["name"])
        rows = daybook.habit_rows(BARE, [at_most, at_least], {"m": {"2026-11-06": 3}, "l": {"2026-11-06": 3}}, date(2026, 11, 6))
        self.assertEqual(daybook.habit_score(rows), {"done": 0, "total": 0})
        self.assertEqual([(r["done"], r["skipped"]) for r in rows], [(False, True), (False, True)])

class Blocks(unittest.TestCase):
    def view(self, block, doc=None):
        return daybook.block_view({"id": "b", "name": "YouTube", **block}, doc or {}, NOW)

    def test_off(self):
        self.assertEqual(self.view({"enabled": False})["state"], "off")

    def test_habit_block_blocks_until_opened(self):
        self.assertEqual(self.view({"mode": "HABIT"})["state"], "blocked")

    def test_session_opens_it(self):
        doc = {"sessions": {"b": {"startedAtWall": daybook.ms_of(NOW) - 1000, "durationMs": 60000}}}
        view = self.view({"mode": "HABIT"}, doc)
        self.assertEqual(view["state"], "open")
        self.assertEqual(view["until"], daybook.ms_of(NOW) + 59000)

    def test_limit_counts_todays_use_across_devices(self):
        today = daybook.day_start_ms(NOW)
        doc = {"allowance": {"b": {
            "phone": {"dayStartWall": today, "ms": 600000},
            "laptop": {"dayStartWall": today, "ms": 300000},
            "stale": {"dayStartWall": today - 86400000, "ms": 9999999},
        }}}
        view = self.view({"mode": "ALLOWANCE", "dailyAllowanceMs": 1800000}, doc)
        self.assertEqual((view["state"], view["usedMs"]), ("open", 900000))
        view = self.view({"mode": "ALLOWANCE", "dailyAllowanceMs": 900000}, doc)
        self.assertEqual(view["state"], "blocked")

    def test_outside_its_hours(self):
        schedule = {"activeDays": [1, 2, 3, 4, 5, 6, 7],
                    "activeWindow": {"startMinuteOfDay": 18 * 60, "endMinuteOfDay": 22 * 60}, "moreWindows": []}
        self.assertEqual(self.view({"mode": "SCHEDULE", "schedule": schedule})["state"], "off")

    def test_overnight_window_runs_past_midnight(self):
        window = {"startMinuteOfDay": 22 * 60, "endMinuteOfDay": 6 * 60}
        self.assertTrue(daybook.window_active([5], window, datetime(2026, 11, 7, 1, 0)))  # Sat 01:00, Friday's window
        self.assertFalse(daybook.window_active([6], window, datetime(2026, 11, 7, 1, 0)))

    def test_lockdown(self):
        wall = daybook.ms_of(NOW)
        doc = {"lockdowns": {"b": {"startedAtWall": wall - 1000, "durationMs": 60000}}}
        self.assertEqual(self.view({"mode": "LOCKDOWN"}, doc)["state"], "blocked")
        self.assertEqual(self.view({"mode": "LOCKDOWN"})["state"], "off")


class BlockCase(unittest.TestCase):
    """Blocks and shared state as xrnrule's devices write them."""

    MIN = 60_000
    WALL = daybook.ms_of(NOW)
    TODAY = daybook.day_start_ms(NOW)
    SESSION = {"b": {"blockId": "b", "startedAtWall": WALL - MIN, "durationMs": 5 * MIN}}
    PAUSE = {"startedAtWall": WALL - MIN, "durationMs": 15 * MIN}
    LOCKED = {"untilWall": WALL + 86_400_000, "setAtWall": WALL - 86_400_000}

    def block(self, **over):
        """A block as the devices write it: every field there."""
        return {"id": "b", "name": "Feeds", "enabled": True, "mode": "HABIT", "enforcementTier": "SOFT",
                "schedule": {"activeDays": [1, 2, 3, 4, 5, 6, 7], "activeWindow": None, "moreWindows": []},
                "dailyAllowanceMs": 0, "sessionMs": 0, "sessionBreakMs": 0, "perDevice": False, "selfPaced": False,
                "devices": "BOTH", "blockedHours": None, "habitFirst": False, "lock": None, "opensPerDay": 0,
                "openWaitS": 0, **over}

    def used(self, ms, opens=0, **more):
        return {"allowance": {"b": {"phone": {"dayStartWall": self.TODAY, "ms": ms, "opens": opens}}}, **more}

    def hours(self, start, end):
        return {"activeDays": [1, 2, 3, 4, 5, 6, 7],
                "activeWindow": {"startMinuteOfDay": start * 60, "endMinuteOfDay": end * 60}, "moreWindows": []}

    def state(self, doc, block):
        return daybook.block_view(block, doc, NOW)["state"]


class BlocksAsXrnruleHoldsThem(BlockCase):
    """Every kind of block reads as xrnrule's engine holds it (BlockEngine.isBlocking, blockReason),
    the cases of xrnrule's own status page (server/status.test.mjs) over the same shared state. The
    hub knew daily minutes, schedules and lockdowns only, so it said "open" for a block whose opens
    were gone, inside blocked hours, on a row-rule break, or with a habit-first limit used up."""

    def test_the_days_opens_count_like_its_minutes(self):
        allowance = self.block(mode="ALLOWANCE", opensPerDay=3)
        self.assertEqual(self.state(self.used(0, 1), allowance), "open")
        self.assertEqual(self.state(self.used(0, 3), allowance), "blocked")
        view = daybook.block_view(allowance, self.used(0, 2), NOW)
        self.assertEqual((view.get("opens"), view.get("opensLimit")), (2, 3))
        # On a habit block the limit comes first: the opens, then the habit.
        self.assertEqual(self.state(self.used(0, 1), self.block(opensPerDay=3)), "open")
        self.assertEqual(self.state(self.used(0, 3), self.block(opensPerDay=3)), "blocked")

    def test_a_habit_blocks_free_minutes_come_first_then_the_habit(self):
        b = self.block(dailyAllowanceMs=30 * self.MIN)
        self.assertEqual(self.state(self.used(10 * self.MIN), b), "open")
        self.assertEqual(self.state(self.used(30 * self.MIN), b), "blocked")
        self.assertEqual(self.state(self.used(30 * self.MIN, sessions=self.SESSION), b), "open")

    def test_habit_first_and_a_used_up_limit_holds_through_an_unlock(self):
        b = self.block(dailyAllowanceMs=30 * self.MIN, habitFirst=True)
        self.assertEqual(self.state(self.used(5 * self.MIN), b), "blocked")
        self.assertEqual(self.state(self.used(5 * self.MIN, sessions=self.SESSION), b), "open")
        self.assertEqual(self.state(self.used(30 * self.MIN, sessions=self.SESSION), b), "blocked")

    def test_blocked_hours_hold_outright_and_only_inside_them(self):
        inside = self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, blockedHours=self.hours(14, 16))
        self.assertEqual(self.state(self.used(0), inside), "blocked")
        outside = self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, blockedHours=self.hours(16, 17))
        self.assertEqual(self.state(self.used(0), outside), "open")
        # A habit can't open blocked hours.
        self.assertEqual(self.state({"sessions": self.SESSION}, self.block(blockedHours=self.hours(14, 16))), "blocked")

    def test_a_focus_event_or_bedtime_blocks_as_its_hours_do(self):
        # I76: followFocus / followBed; no wind-down inside; a block that does not follow stays open.
        focus = {"outside": {"focus:1": {"kind": "focus", "startWall": self.WALL - self.MIN,
                                         "endWall": self.WALL + 60 * self.MIN}}}
        b = self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, followFocus=True)
        self.assertEqual(self.state({**self.used(0), **focus}, b), "blocked")
        self.assertEqual(self.state(self.used(0), b), "open")
        self.assertEqual(self.state({**self.used(0), **focus},
                                   self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN)), "open")
        bed = {"outside": {"bed:1": {"kind": "bed", "startWall": self.WALL - self.MIN,
                                     "endWall": self.WALL + 60 * self.MIN}}}
        self.assertEqual(self.state({**self.used(0), **bed},
                                   self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, followBed=True)),
                         "blocked")
        winding = self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, followFocus=True,
                             blockedHours=self.hours(14, 16), windDownMs=20 * self.MIN)
        self.assertEqual(self.state({**self.used(0), **focus}, winding), "blocked")

    def test_a_locked_block_isnt_lifted_by_a_break_or_bought_minutes(self):
        b = self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN)
        grant = {"b": {"blockId": "b", "startedAtWall": self.WALL - self.MIN, "durationMs": 10 * self.MIN, "deviceId": "phone"}}
        self.assertEqual(self.state(self.used(30 * self.MIN, pause=self.PAUSE), b), "open")
        self.assertEqual(self.state(self.used(30 * self.MIN, pause=self.PAUSE), {**b, "lock": self.LOCKED}), "blocked")
        self.assertEqual(self.state(self.used(30 * self.MIN, overrides=grant), b), "open")
        self.assertEqual(self.state(self.used(30 * self.MIN, overrides=grant), {**b, "lock": self.LOCKED}), "blocked")
        # A break doesn't lift a hardcore block, and bought minutes don't open a habit.
        self.assertEqual(self.state(self.used(30 * self.MIN, pause=self.PAUSE), {**b, "enforcementTier": "HARDCORE"}), "blocked")
        self.assertEqual(self.state({"overrides": grant}, self.block()), "blocked")

    def test_minutes_bought_past_a_per_device_block_are_kept_by_device(self):
        # xrnrule 0.16 keeps them apart, so buying on the phone doesn't throw away the laptop's.
        b = self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, perDevice=True)
        def grant(device, ago):
            return {"blockId": "b", "startedAtWall": self.WALL - ago * self.MIN, "durationMs": 10 * self.MIN, "deviceId": device}
        mine = {"b@phone": grant("phone", 20), "b@laptop": grant("laptop", 1)}
        self.assertEqual(self.state(self.used(30 * self.MIN, deviceOverrides=mine), b), "open")
        self.assertEqual(self.state(self.used(30 * self.MIN, deviceOverrides={"b@phone": mine["b@phone"]}), b), "blocked", "run out")
        other = {"c@laptop": {**grant("laptop", 1), "blockId": "c"}}
        self.assertEqual(self.state(self.used(30 * self.MIN, deviceOverrides=other), b), "blocked", "another block's")

    def test_a_forced_break_in_a_row_holds_until_it_ends(self):
        b = self.block(mode="ALLOWANCE", dailyAllowanceMs=60 * self.MIN, sessionMs=20 * self.MIN, sessionBreakMs=10 * self.MIN)
        resting = {"allowance": {"b": {"laptop": {"dayStartWall": self.TODAY, "ms": 20 * self.MIN,
                                                   "run": {"ms": 20 * self.MIN, "breakUntilWall": self.WALL + 5 * self.MIN}}}}}
        view = daybook.block_view(b, resting, NOW)
        self.assertEqual((view["state"], view["until"]), ("blocked", self.WALL + 5 * self.MIN))
        resting["allowance"]["b"]["laptop"]["run"]["breakUntilWall"] = self.WALL - 1
        self.assertEqual(self.state(resting, b), "open")

    def test_each_device_its_own_limit_counts_the_one_that_used_most(self):
        both = {"allowance": {"b": {"phone": {"dayStartWall": self.TODAY, "ms": 20 * self.MIN},
                                    "laptop": {"dayStartWall": self.TODAY, "ms": 20 * self.MIN}}}}
        own = self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, perDevice=True)
        self.assertEqual((self.state(both, own), daybook.block_view(own, both, NOW)["usedMs"]), ("open", 20 * self.MIN))
        self.assertEqual(self.state(both, {**own, "perDevice": False}), "blocked")

    def test_a_self_paced_unlock_lasts_by_its_use(self):
        paced = {"b": {"blockId": "b", "selfPaced": True, "startedAtWall": self.TODAY + self.MIN,
                       "durationMs": 10 * self.MIN, "usedMs": {"phone": 4 * self.MIN}}}
        self.assertEqual(self.state({"sessions": paced}, self.block()), "open")
        paced["b"]["usedMs"]["laptop"] = 6 * self.MIN
        self.assertEqual(self.state({"sessions": paced}, self.block()), "blocked")

    def test_a_schedule_block_opens_only_by_bought_minutes(self):
        b = self.block(mode="SCHEDULE", schedule=self.hours(14, 16))
        grant = {"b": {"blockId": "b", "startedAtWall": self.WALL - self.MIN, "durationMs": 10 * self.MIN}}
        self.assertEqual(self.state({}, b), "blocked")
        self.assertEqual(self.state({"overrides": grant}, b), "open")
        self.assertEqual(self.state({}, {**b, "schedule": {**self.hours(14, 16), "activeDays": []}}), "off")


class BlockRulesThatStay(BlockCase):
    """The rules xrnrule 0.12 added (I58-I69), as its own status page reads them (server/status.test.mjs
    there). Read by the older ones, a block off until a day stayed off past it, one that only watches
    looked blocked, and a limit was the same every day."""

    # NOW is Friday 6 November, 15:00.
    DAY = 86_400_000
    EPOCH_DAY = (NOW - datetime(1970, 1, 1)).days

    def limit(self, **over):
        return self.block(mode="ALLOWANCE", dailyAllowanceMs=30 * self.MIN, **over)

    def view(self, doc, block, now=NOW):
        return daybook.block_view(block, doc, now)

    def test_a_days_limit_is_xrnrules_case_by_case(self):
        # The same bytes as docs/limit-cases.json in xrnrule's repo, which its engine and its status
        # page run too: change them there, and copy the file here.
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "limit-cases.json"), encoding="utf-8") as f:
            cases = json.load(f)["cases"]
        self.assertGreaterEqual(len(cases), 16)
        for case in cases:
            with self.subTest(case["name"]):
                self.assertEqual(daybook.limit_on(case["block"], case["day"]), case["limitMs"])

    def test_a_limit_field_of_another_shape_is_the_everyday_limit(self):
        for odd in ({"limitByDay": [1]}, {"limitByDay": {"5": "60"}}, {"stepDown": 5}, {"stepDown": {"stepMs": float("nan")}}):
            self.assertEqual(daybook.limit_on(self.limit(**odd), self.EPOCH_DAY), 30 * self.MIN, odd)
        self.assertEqual(daybook.limit_on(self.limit(stepDown={"stepMs": 60_000, "fromDay": float("-inf")}), 14), 28 * self.MIN)

    def test_the_weekdays_own_limit_and_what_yesterday_left_count(self):
        friday = self.limit(limitByDay={"5": 45 * self.MIN})
        view = self.view(self.used(40 * self.MIN), friday)
        self.assertEqual((view["state"], view["limitMs"]), ("open", 45 * self.MIN))
        keeps = self.limit(carryHalf=True)
        carry = {"b": {"day": self.EPOCH_DAY, "ms": 10 * self.MIN}}
        view = self.view(self.used(35 * self.MIN, carry=carry), keeps)
        self.assertEqual((view["state"], view["limitMs"]), ("open", 40 * self.MIN))
        self.assertEqual(self.state(self.used(40 * self.MIN, carry=carry), keeps), "blocked")
        # Not another day's, nor for a block that carries nothing, nor with a limit each.
        old = {"b": {"day": self.EPOCH_DAY - 1, "ms": 10 * self.MIN}}
        self.assertEqual(self.view({"carry": old}, keeps)["limitMs"], 30 * self.MIN)
        self.assertEqual(self.view({"carry": carry}, self.limit())["limitMs"], 30 * self.MIN)
        self.assertEqual(self.view({"carry": carry}, {**keeps, "perDevice": True})["limitMs"], 30 * self.MIN)

    def test_a_block_off_until_a_time_says_so_and_is_on_once_it_has_come(self):
        until = self.WALL + self.DAY
        view = self.view({}, self.limit(enabled=False, offUntilWall=until))
        self.assertEqual((view["state"], view["until"]), ("off", until))
        self.assertIsNone(self.view({}, self.limit(enabled=False))["until"])
        due = self.limit(enabled=False, offUntilWall=self.WALL)
        self.assertEqual(self.state(self.used(0), due), "open")
        self.assertEqual(self.state(self.used(30 * self.MIN), due), "blocked")

    def test_a_block_that_only_watches_stops_nothing(self):
        b = self.limit(watchSinceWall=self.WALL - self.DAY, blockedHours=self.hours(14, 16),
                       caps=[{"ms": self.MIN, "sites": ["example.org"]}])
        doc = {"allowance": {"b": {"phone": {"dayStartWall": self.TODAY, "ms": 60 * self.MIN,
                                             "targets": {"site:example.org": 5 * self.MIN}}}},
               "lockdowns": {"b": {"startedAtWall": self.WALL - self.MIN, "durationMs": self.DAY}}}
        view = self.view(doc, b)
        self.assertEqual((view["state"], view["watching"], view["usedMs"]), ("off", True, 60 * self.MIN))
        self.assertEqual([c["shut"] for c in view["caps"]], [False])
        self.assertFalse(self.view(doc, {**b, "enabled": False})["watching"])

    def test_a_spent_cap_shuts_its_own_targets_and_the_block_stays_open(self):
        cap = {"ms": 10 * self.MIN, "apps": ["com.example.feed"], "desktopApps": ["feed"], "sites": ["example.org"]}
        b = self.limit(caps=[cap, {"ms": 5 * self.MIN, "sites": ["x.com"]}, {"ms": 0, "sites": ["none.example"]}])
        doc = {"allowance": {"b": {
            "phone": {"dayStartWall": self.TODAY, "ms": 12 * self.MIN, "targets": {"app:com.example.feed": 4 * self.MIN, "site:example.org": 3 * self.MIN}},
            "laptop": {"dayStartWall": self.TODAY, "ms": self.MIN, "targets": {"desk:feed": 3 * self.MIN, "site:x.com": self.MIN}},
            "old": {"dayStartWall": self.TODAY - self.DAY, "ms": self.MIN, "targets": {"site:x.com": 60 * self.MIN}},
        }}}

        def caps(doc, block):
            return [(c["usedMs"] // self.MIN, c["shut"]) for c in self.view(doc, block)["caps"]]

        self.assertEqual(caps(doc, b), [(10, True), (1, False)])
        self.assertEqual(self.view(doc, b)["caps"][1], {"apps": [], "desktopApps": [], "sites": ["x.com"],
                                                        "usedMs": self.MIN, "limitMs": 5 * self.MIN, "shut": False})
        self.assertEqual(self.state(doc, b), "open")
        self.assertEqual(caps(doc, {**b, "perDevice": True}), [(7, False), (1, False)])
        # What opens a used-up limit opens a cap: a break, bought minutes, a habit with its limit first.
        grant = {"b": {"startedAtWall": self.WALL - self.MIN, "durationMs": 10 * self.MIN}}
        self.assertFalse(caps({**doc, "pause": self.PAUSE}, b)[0][1])
        self.assertFalse(caps({**doc, "overrides": grant}, b)[0][1])
        habit = {**b, "mode": "HABIT", "dailyAllowanceMs": 0}
        self.assertEqual((self.state(doc, habit), caps(doc, habit)[0][1]), ("open", True))
        self.assertFalse(caps({**doc, "sessions": self.SESSION}, habit)[0][1])
        self.assertTrue(caps({**doc, "sessions": self.SESSION}, {**habit, "habitFirst": True})[0][1])
        self.assertFalse(caps(doc, {**b, "schedule": self.hours(16, 17)})[0][1])
        self.assertEqual(caps(doc, {**b, "mode": "SCHEDULE"}), [])

    def test_blocked_hours_can_begin_with_free_minutes(self):
        def wind(began, minutes):
            return {"allowance": {"b": {"phone": {"dayStartWall": self.TODAY, "ms": 0, "windStartWall": began, "windMs": minutes * self.MIN}}}}

        b = self.limit(blockedHours=self.hours(15, 17), windDownMs=20 * self.MIN)
        self.assertEqual(self.state({}, b), "open")
        self.assertEqual(self.state(wind(self.WALL, 19), b), "open")
        self.assertEqual(self.state(wind(self.WALL, 20), b), "blocked")
        self.assertEqual(self.state(wind(self.WALL - self.DAY, 20), b), "open", "yesterday's hours had their own")
        earlier = self.hours(15, 17)
        earlier["activeWindow"]["startMinuteOfDay"] -= 10
        self.assertEqual(self.state(wind(self.WALL, 20), {**b, "blockedHours": earlier}), "blocked", "begun earlier, no new minutes")
        # Only in the hours' first hour, windows that follow one another being one stretch.
        self.assertEqual(self.state({}, {**b, "blockedHours": self.hours(14, 17)}), "blocked")
        joined = {**self.hours(13, 15), "moreWindows": [{"days": [5], "window": {"startMinuteOfDay": 900, "endMinuteOfDay": 1020}}]}
        self.assertEqual(self.state({}, {**b, "blockedHours": joined}), "blocked")
        self.assertEqual(self.state({}, {**b, "blockedHours": {**joined, "activeDays": [1]}}), "open")
        # A used-up limit holds through them, and a SCHEDULE block has them too.
        self.assertEqual(self.state(self.used(30 * self.MIN), b), "blocked")
        self.assertEqual(self.state({}, self.block(mode="SCHEDULE", schedule=self.hours(15, 17), windDownMs=5 * self.MIN)), "open")
        # Where devices keep the use of a block with no limit of its own.
        apart = {"moreUse": wind(self.TODAY - 15 * self.MIN, 5)["allowance"]}
        # Hours past midnight began the evening before.
        late = datetime(2026, 11, 6, 0, 30)
        night = {"activeDays": [1, 2, 3, 4, 5, 6, 7], "activeWindow": {"startMinuteOfDay": 1425, "endMinuteOfDay": 360}}
        self.assertEqual(daybook.wind_down_left(wind(self.TODAY - 15 * self.MIN, 5), {**b, "blockedHours": night}, late), 15 * self.MIN)
        self.assertEqual(daybook.wind_down_left(apart, {**b, "blockedHours": night}, late), 15 * self.MIN)

    def test_held_until_a_time_a_block_of_any_kind_is_shut(self):
        grant = {"b": {"startedAtWall": self.WALL - self.MIN, "durationMs": 10 * self.MIN}}
        for b in (self.limit(), self.block(), self.block(mode="SCHEDULE", schedule=self.hours(18, 20))):
            doc = self.used(0, pause=self.PAUSE, sessions=self.SESSION, overrides=grant,
                            lockdowns={"b": {"startedAtWall": self.WALL - self.MIN, "durationMs": 61 * self.MIN}})
            view = self.view(doc, b)
            self.assertEqual((view["state"], view["until"]), ("blocked", self.WALL + 60 * self.MIN))
            apart = {**doc, "lockdowns": {}, "holds": doc["lockdowns"]}  # where devices keep it for a block of another kind
            self.assertEqual(self.state(apart, b), "blocked")
            doc["lockdowns"]["b"]["durationMs"] = self.MIN
            self.assertNotEqual(self.state(doc, b), "blocked", "over, it holds nothing")
        # A lockdown block that isn't running still has its blocked hours.
        self.assertEqual(self.state({}, self.block(mode="LOCKDOWN")), "off")
        self.assertEqual(self.state({}, self.block(mode="LOCKDOWN", blockedHours=self.hours(14, 16))), "blocked")


class Money(unittest.TestCase):
    def test_spending_in_base_currency(self):
        wallet = {
            "settings": json.dumps({"baseCurrency": "AUD"}),
            "accounts": [{}],
            "categories": [{"id": 1, "name": "Food"}],
            "budgets": [{"categoryId": None, "amountCents": 100000}],
            "bills": [
                {"type": 0, "amountCents": 1000, "rate": 1.0, "atMillis": ms(2026, 11, 6, 9), "categoryId": 1},
                {"type": 0, "amountCents": 1000000, "rate": 0.0001, "atMillis": ms(2026, 11, 2, 9), "categoryId": 1},
                {"type": 1, "amountCents": 5000, "rate": 1.0, "atMillis": ms(2026, 11, 2, 9)},
                {"type": 2, "amountCents": 7777, "rate": 1.0, "atMillis": ms(2026, 11, 6, 9)},
                {"type": 0, "amountCents": 9999, "rate": 1.0, "atMillis": ms(2026, 10, 30, 9)},
            ],
        }
        view = daybook.money_view(wallet, NOW)
        self.assertEqual(view["todayCents"], 1000)
        self.assertEqual(view["monthCents"], 1100)
        self.assertEqual(view["earnedCents"], 5000)
        self.assertEqual(view["budgetCents"], 100000)
        self.assertEqual(view["top"], [{"name": "Food", "cents": 1100}])

    def test_a_bill_with_an_impossible_time_or_amount_is_left_out(self):
        wallet = {"accounts": [{}], "bills": [
            {"type": 0, "amountCents": 1000, "rate": 1.0, "atMillis": ms(2026, 11, 6, 9)},
            {"type": 0, "amountCents": 500, "rate": 1.0, "atMillis": 1e300},
            {"type": 0, "amountCents": 500, "rate": 1.0, "atMillis": 10**20},
            {"type": 0, "amountCents": 1e308, "rate": 1e308, "atMillis": ms(2026, 11, 6, 10)},
        ]}
        self.assertEqual(daybook.money_view(wallet, NOW)["todayCents"], 1000)

    def test_no_wallet_shows_nothing(self):
        self.assertIsNone(daybook.money_view({}, NOW))


class Rollover(unittest.TestCase):
    """xrnwal's rollover (RolloverTest there): a month's rest of the monthly budget carries into the
    next, or its overspend comes off it, from the month `rolloverFrom` names."""

    TODAY = datetime(2026, 12, 10, 15, 0)

    def bill(self, y, m, d, cents, kind=0, in_budget=True, ledger=1):
        return {"id": len(self.bills) + 1, "ledgerId": ledger, "type": kind, "amountCents": cents, "rate": 1.0,
                "inBudget": in_budget, "atMillis": ms(y, m, d, 12)}

    def setUp(self):
        # A $1.000 budget; October spent $800 of it (and $300 rent outside it), November $1.100,
        # December $200 so far. A $50 category budget, which doesn't roll over.
        self.bills = []
        for args in ((2026, 9, 20, 150_000), (2026, 10, 3, 50_000), (2026, 10, 18, 30_000, 0, True, 2),
                     (2026, 10, 1, 30_000, 0, False), (2026, 10, 20, 400_000, 1), (2026, 11, 9, 110_000),
                     (2026, 12, 2, 20_000)):
            self.bills.append(self.bill(*args))

    def wallet(self, bills=None, **settings):
        return {
            "settings": json.dumps({"baseCurrency": "AUD", **settings}),
            "ledgers": [{"id": 1, "name": "General"}, {"id": 2, "name": "Trip"}],
            "accounts": [{}],
            "budgets": [{"categoryId": None, "amountCents": 100_000}, {"categoryId": 7, "amountCents": 5_000}],
            "bills": self.bills if bills is None else bills,
        }

    def carried(self, today, bills=None, **settings):
        settings = {"rolloverFrom": "2026-10", **settings}
        w = self.wallet(bills, **settings)
        return daybook.carried(daybook.wallet_bills(w), daybook.wallet_settings(w), today, 100_000)

    def test_each_month_carries_what_the_months_before_it_left_or_overspent(self):
        self.assertEqual(self.carried(date(2026, 9, 15)), 0)
        self.assertEqual(self.carried(date(2026, 10, 15)), 0)
        self.assertEqual(self.carried(date(2026, 11, 15)), 20_000)  # October left $200
        self.assertEqual(self.carried(date(2026, 12, 10)), 10_000)  # then November spent $100 over
        # Into January: December left $800 of its own $1.000, on top of the $100.
        self.assertEqual(self.carried(date(2027, 1, 5)), 90_000)

    def test_the_months_budget_is_the_set_one_plus_what_was_carried(self):
        budget = daybook.money_view(self.wallet(rolloverFrom="2026-10"), self.TODAY)
        b = budget["budget"]
        self.assertEqual((b["cents"], b["setCents"], b["carriedCents"]), (110_000, 100_000, 10_000))
        self.assertEqual(budget["budgetCents"], 110_000)  # what the bar widget reads
        self.assertEqual((b["spentCents"], b["leftCents"]), (20_000, 90_000))
        # $900 over the 22 days from the 10th to the 31st, today included.
        self.assertEqual(b["perDayCents"], 90_000 // 22)

    def test_a_start_month_no_calendar_reaches_is_rollover_off(self):
        # Year 0000 matched the month's pattern, and its accounting month starts in year 0, which
        # date() refuses: the ValueError took down Today, /api/today, Review and the bar widgets.
        for settings in ({"rolloverFrom": "0000-06"}, {"rolloverFrom": "0001-01", "belonging": 1}):
            b = daybook.money_view(self.wallet(**settings), self.TODAY)["budget"]
            self.assertEqual((b["cents"], b["carriedCents"]), (100_000, 0), settings)

    def test_off_each_month_stands_alone_as_before(self):
        b = daybook.money_view(self.wallet(), self.TODAY)["budget"]
        self.assertEqual((b["cents"], b["setCents"], b["carriedCents"], b["leftCents"]), (100_000, 100_000, 0, 80_000))
        self.assertEqual(b["perDayCents"], 80_000 // 22)

    def test_no_budget_or_budget_off_has_none(self):
        view = daybook.money_view(self.wallet(rolloverFrom="2026-10", budgetEnabled=False), self.TODAY)
        self.assertEqual((view["budgetCents"], view["budget"]["cents"], view["budget"]["leftCents"]), (None, None, None))
        w = self.wallet(rolloverFrom="2026-10")
        w["budgets"] = [b for b in w["budgets"] if b["categoryId"] is not None]
        self.assertIsNone(daybook.money_view(w, self.TODAY)["budget"]["cents"])

    def test_a_month_that_cant_be_read_is_off(self):
        for start in ("December", "2026-13", "2026-1", 202610, None):
            self.assertEqual(self.carried(date(2026, 12, 10), rolloverFrom=start), 0, start)

    def test_accounting_months_carry_as_the_start_day_places_them(self):
        # Months start on the 25th: "October" runs from Oct 25 to Nov 24.
        bills = [self.bill(2026, 10, 24, 99_000), self.bill(2026, 11, 20, 30_000), self.bill(2026, 11, 26, 50_000)]
        self.assertEqual(self.carried(date(2026, 11, 30), bills, startDay=25), 70_000)
        # Named by the month after (Belonging): the same days are "November", so from "2026-10" the
        # month before it (Sep 25 to Oct 24) counts too.
        self.assertEqual(self.carried(date(2026, 11, 30), bills, startDay=25, belonging=1), 2 * 100_000 - 129_000)

    def test_include_future_counts_this_months_bills_and_the_carried_months_are_all_past(self):
        # The app also counts a future month's carry, where Include future decides whether bills
        # after today in the months before count; the hub only asks for today's month, whose carried
        # months are over, so it is the same either way. This month's own future bills still follow it.
        later = self.bills + [self.bill(2026, 12, 20, 5_000)]
        on = daybook.money_view(self.wallet(later, rolloverFrom="2026-10"), self.TODAY)["budget"]
        off = daybook.money_view(self.wallet(later, rolloverFrom="2026-10", includeFuture=False), self.TODAY)["budget"]
        self.assertEqual((on["carriedCents"], off["carriedCents"]), (10_000, 10_000))
        self.assertEqual((on["leftCents"], off["leftCents"]), (85_000, 90_000))

    def test_an_overspend_carried_past_the_budget_leaves_nothing_to_spend(self):
        # A $2.500 September over a $1.000 budget from September: October starts $500 under nothing.
        bills = self.bills + [self.bill(2026, 9, 2, 100_000)]
        view = daybook.money_view(self.wallet(bills, rolloverFrom="2026-09"), datetime(2026, 10, 2, 9))
        b = view["budget"]
        self.assertEqual((b["cents"], b["carriedCents"]), (-50_000, -150_000))
        self.assertLess(b["leftCents"], 0)
        self.assertEqual(b["perDayCents"], 0)


class Budget(unittest.TestCase):
    """The budget as xrnwal's Budget card works it out (Stats.budget), so both show one number."""

    def wallet(self, bills, **settings):
        return {
            "settings": json.dumps({"baseCurrency": "AUD", **settings}),
            "accounts": [{}],
            "budgets": [{"categoryId": None, "amountCents": 100000}, {"categoryId": 1, "amountCents": 100}],
            "bills": [{"type": 0, "rate": 1.0, **b} for b in bills],
        }

    def test_a_bill_left_out_of_the_budget_is_spent_but_not_against_it(self):
        # Rent is marked in xrnwal as outside the budget (inBudget false) and the wallet leaves it
        # out of its budget, but the hub put it against the budget all the same.
        view = daybook.money_view(self.wallet([
            {"amountCents": 150000, "atMillis": ms(2026, 11, 1, 9), "inBudget": False},
            {"amountCents": 2000, "atMillis": ms(2026, 11, 6, 9), "inBudget": True},
            {"amountCents": 500, "atMillis": ms(2026, 11, 6, 10)},
            {"amountCents": 9000, "atMillis": ms(2026, 11, 6, 11), "inBudget": False},
        ]), NOW)
        budget = view["budget"]
        self.assertEqual(view["monthCents"], 161500)
        self.assertEqual((budget["spentCents"], budget["todayCents"], budget["outsideCents"]), (2500, 2500, 159000))
        self.assertEqual((budget["cents"], budget["leftCents"]), (100000, 97500))
        # 25 days are left, today among them, as the app counts them.
        self.assertEqual((budget["daysLeft"], budget["perDayCents"]), (25, 3900))
        self.assertEqual(budget["days"][5], 2500)

    def test_the_nudges_see_what_counts_against_the_budget(self):
        view = daybook.money_view(self.wallet([
            {"amountCents": 150000, "atMillis": ms(2026, 11, 6, 9), "inBudget": False},
            {"amountCents": 2000, "atMillis": ms(2026, 11, 6, 9)},
        ]), NOW)
        f = rules.facts({"habits": {"done": 0, "total": 0}, "money": view, "blocks": {"hits": 0}}, [], NOW)
        self.assertEqual((f["spent_day"], f["spent_month"]), (20, 20))

    def test_the_month_starts_on_the_wallets_start_of_month(self):
        view = daybook.money_view(self.wallet([
            {"amountCents": 100, "atMillis": ms(2026, 10, 14, 9)},
            {"amountCents": 200, "atMillis": ms(2026, 10, 15, 9)},
            {"amountCents": 400, "atMillis": ms(2026, 11, 6, 9)},
        ], startDay=15), NOW)
        self.assertEqual((view["budget"]["first"], view["budget"]["last"]), ("2026-10-15", "2026-11-14"))
        self.assertEqual((view["monthCents"], view["budget"]["spentCents"]), (600, 600))

    def test_a_start_on_a_weekend_moves_as_the_wallet_says(self):
        # 1 November 2026 is a Sunday.
        settings = {"startDay": 1}
        self.assertEqual(daybook.accounting_month(settings, date(2026, 11, 6)), (date(2026, 11, 1), date(2026, 11, 30)))
        earlier = daybook.accounting_month({**settings, "weekendRule": daybook.EARLIER}, date(2026, 10, 31))
        self.assertEqual(earlier, (date(2026, 10, 30), date(2026, 11, 30)))
        later = daybook.accounting_month({**settings, "weekendRule": daybook.LATER}, date(2026, 11, 1))
        self.assertEqual(later, (date(2026, 10, 1), date(2026, 11, 1)))
        self.assertEqual(daybook.accounting_month({"startDay": 31}, date(2026, 11, 6)), (date(2026, 10, 31), date(2026, 11, 29)))
        self.assertEqual(daybook.accounting_month(settings, date(2026, 1, 6), back=2), (date(2025, 11, 1), date(2025, 11, 30)))

    def test_a_bill_later_this_month_counts_only_when_the_wallet_includes_the_future(self):
        bills = [{"amountCents": 100, "atMillis": ms(2026, 11, 6, 9)}, {"amountCents": 900, "atMillis": ms(2026, 11, 20, 9)}]
        self.assertEqual(daybook.money_view(self.wallet(bills), NOW)["budget"]["spentCents"], 1000)
        self.assertEqual(daybook.money_view(self.wallet(bills, includeFuture=False), NOW)["budget"]["spentCents"], 100)
        # Later today is today, either way.
        later = [{"amountCents": 300, "atMillis": ms(2026, 11, 6, 22)}]
        self.assertEqual(daybook.money_view(self.wallet(later, includeFuture=False), NOW)["budget"]["todayCents"], 300)

    def test_a_budget_switched_off_in_the_wallet_is_none(self):
        view = daybook.money_view(self.wallet([], budgetEnabled=False), NOW)
        self.assertIsNone(view["budgetCents"])
        self.assertIsNone(view["budget"]["leftCents"])

    def test_a_bill_keeps_the_day_it_was_entered_on(self):
        # 23:30 in Sydney on the 5th is 12:30 UTC; read where it was entered, it is still the 5th.
        bill = {"atMillis": int(datetime(2026, 11, 5, 12, 30, tzinfo=timezone.utc).timestamp() * 1000), "offsetSeconds": 11 * 3600}
        self.assertEqual(daybook.bill_date(bill), date(2026, 11, 5))
        self.assertEqual(daybook.bill_date({**bill, "offsetSeconds": -4 * 3600}), date(2026, 11, 5))
        self.assertEqual(daybook.bill_date({**bill, "offsetSeconds": 13 * 3600}), date(2026, 11, 6))

    def test_today_counts_the_default_ledger_and_the_budget_spans_every_ledger(self):
        # xrnwal's Home opens on its default ledger, the first in use by sort, then id; another one
        # picked there stays on the device (docs/default-ledger.md). Reading the homeLedger a 2.1 phone
        # left in the copy, the hub kept counting a ledger Home no longer opened on.
        wallet = self.wallet([
            {"amountCents": 100, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 1},
            {"amountCents": 300, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 2},
        ], activeLedger=2, homeLedger=2)
        wallet["ledgers"] = [{"id": 1, "sort": 0}, {"id": 2, "sort": 1}]
        view = daybook.money_view(wallet, NOW)
        self.assertEqual((view["monthCents"], view["todayCents"], view["budget"]["spentCents"]), (100, 100, 400))
        wallet["ledgers"][1]["sort"] = -1  # moved before ledger 1 in My Ledgers
        self.assertEqual(daybook.money_view(wallet, NOW)["monthCents"], 300)

    def test_ledgers_sort_first_by_their_order_then_by_id(self):
        for ledgers, want in (
            ([{"id": 2}, {"id": 1}], 1),
            ([{"id": 1, "sort": 3}, {"id": 2, "sort": 2}], 2),
            ([{"id": 4, "sort": 1}, {"id": 3, "sort": 1}], 3),
            # An order that isn't a whole number is 0, as the app reads it.
            ([{"id": 1, "sort": 1}, {"id": 2, "sort": "0"}], 2),
            ([{"id": 1, "sort": 1}, {"id": 2, "sort": True}], 2),
            ([{"id": 1, "sort": 1}, {"id": 2, "sort": None}], 2),
        ):
            self.assertEqual(daybook.default_ledger({"ledgers": ledgers}), want, ledgers)

    def test_a_copy_naming_no_ledger_in_use_counts_every_ledger(self):
        bills = [
            {"amountCents": 100, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 1},
            {"amountCents": 300, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 2},
        ]
        for ledgers in (None, [], "junk", [{"id": "1"}, {"id": True}, {"id": 1.0}, "junk"]):
            wallet = self.wallet(bills, homeLedger=2)
            if ledgers is not None:
                wallet["ledgers"] = ledgers
            self.assertIsNone(daybook.default_ledger(wallet), ledgers)
            view = daybook.money_view(wallet, NOW)
            self.assertEqual((view["monthCents"], view["todayCents"]), (400, 400), ledgers)

    def test_an_archived_ledger_counts_in_neither_today_nor_the_budget(self):
        # xrnwal's copy version 5: an archived ledger's bills count nowhere outside its own page,
        # in the budget or not, but its income neither.
        bills = [
            {"amountCents": 100, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 1},
            {"amountCents": 300, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 2, "inBudget": True},
            {"amountCents": 700, "atMillis": ms(2026, 11, 2, 9), "ledgerId": 2, "inBudget": False},
            {"type": 1, "amountCents": 5000, "atMillis": ms(2026, 11, 2, 9), "ledgerId": 2},
        ]
        wallet = self.wallet(bills)
        wallet["ledgers"] = [{"id": 1, "archived": False}, {"id": 2, "archived": True}]
        view = daybook.money_view(wallet, NOW)
        self.assertEqual((view["todayCents"], view["monthCents"], view["earnedCents"]), (100, 100, 0))
        self.assertEqual((view["budget"]["spentCents"], view["budget"]["outsideCents"], view["budget"]["days"][5]), (100, 0, 100))
        wallet["ledgers"][1]["archived"] = False  # back in use, it counts again
        self.assertEqual(daybook.money_view(wallet, NOW)["budget"]["spentCents"], 400)

    def test_with_the_first_ledger_archived_today_counts_the_next_in_use(self):
        # As for a ledger since deleted: Home opens on the first ledger still in use.
        wallet = self.wallet([
            {"amountCents": 100, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 1},
            {"amountCents": 200, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 2},
            {"amountCents": 300, "atMillis": ms(2026, 11, 6, 9), "ledgerId": 3},
        ], homeLedger=1)
        wallet["ledgers"] = [{"id": 1, "archived": True}, {"id": 2, "sort": 5, "archived": False}, {"id": 3, "sort": 2}]
        self.assertEqual(daybook.default_ledger(wallet), 3)
        self.assertEqual(daybook.money_view(wallet, NOW)["monthCents"], 300)
        wallet["ledgers"][0]["archived"] = False
        self.assertEqual(daybook.default_ledger(wallet), 1)
        self.assertEqual(daybook.money_view(wallet, NOW)["monthCents"], 100)

    def test_only_a_ledger_that_says_it_is_archived_is(self):
        for odd in (None, 1, "true", "yes", [], {}):
            wallet = {"ledgers": [{"id": 2, "archived": odd}, {"id": [2], "archived": True}, "junk"]}
            self.assertEqual(daybook.archived_ledgers(wallet), frozenset(), odd)
        self.assertEqual(daybook.archived_ledgers({"ledgers": "junk"}), frozenset())
        # A bill naming its ledger oddly is in use, and nothing breaks on it.
        for ledger in ([2], {"a": 1}, "2", 2.0, True, None):
            self.assertFalse(daybook.in_ledgers({"ledgerId": ledger}, frozenset({2})), ledger)


@contextmanager
def sydney():
    before = os.environ.get("TZ")
    os.environ["TZ"] = "Australia/Sydney"
    time.tzset()
    try:
        yield
    finally:
        os.environ.pop("TZ")
        if before is not None:
            os.environ["TZ"] = before
        time.tzset()


class Home(unittest.TestCase):
    def test_shopping_and_expiring(self):
        items = [
            {"name": "Milk", "wanted": True, "quantity": 0},
            {"name": "Snoozed", "wanted": True, "snoozed": True, "quantity": 0},
            {"name": "Eggs", "quantity": 4, "expiryDate": "2026-11-08T00:00:00.000Z"},
            {"name": "Rice", "quantity": 1, "expiryDate": "2027-11-08"},
            {"name": "Gone", "quantity": 0, "expiryDate": "2026-11-07"},
        ]
        view = daybook.home_view(items, NOW)
        self.assertEqual(view["shopping"], ["Milk"])
        self.assertEqual(view["expiring"], [{"name": "Eggs", "days": 2}])

    def test_an_open_one_expires_by_the_days_it_keeps(self):
        # NOW is 6 November: opened on the 4th and good for four days is the 8th.
        opened = {"quantity": 2, "openedAt": "2026-11-04T12:00:00.000Z", "keepsOpenDays": 4}
        items = [
            {"name": "Milk", **opened, "expiryDate": "2026-12-20"},
            {"name": "Cream", **opened, "expiryDate": "2026-11-07"},
            {"name": "Pesto", **opened},
            {"name": "None left", **opened, "quantity": 0},
            {"name": "Days not said", **opened, "keepsOpenDays": None},
        ]
        self.assertEqual(daybook.home_view(items, NOW)["expiring"],
                         [{"name": "Cream", "days": 1}, {"name": "Milk", "days": 2}, {"name": "Pesto", "days": 2}])
        for odd in ("4", True, -3, 0, 2.5, 10 ** 12, [4], {"a": 1}):
            self.assertEqual(daybook.home_view([{"name": "Odd", **opened, "keepsOpenDays": odd}], NOW)["expiring"], [], odd)
        self.assertEqual(daybook.home_view([{"name": "Odd", **opened, "openedAt": "soon"}], NOW)["expiring"], [])
        # Opened at breakfast in Sydney, which is still the day before in UTC.
        with sydney():
            early = {"name": "Milk", **opened, "openedAt": "2026-11-03T22:00:00.000Z"}
            self.assertEqual(daybook.home_view([early], NOW)["expiring"], [{"name": "Milk", "days": 2}])
        gone_off = {"name": "Yoghurt", "recurring": True, **opened, "openedAt": "2026-10-20T12:00:00.000Z"}
        self.assertEqual(daybook.home_view([gone_off], NOW)["shopping"], ["Yoghurt"])


    def test_the_shopping_list_is_the_apps_to_buy(self):
        # The app's To buy: anything put on the list, and re-buy items that are low or whose stock
        # has expired, unless snoozed for this trip or never suggested.
        items = [
            {"name": "Milk", "wanted": True, "quantity": 0},
            {"name": "Ran out", "recurring": True, "quantity": 0},
            {"name": "Down to two", "recurring": True, "quantity": 2, "restockUnits": 2},
            {"name": "Plenty", "recurring": True, "quantity": 3, "restockUnits": 1},
            {"name": "Gone off", "recurring": True, "quantity": 2, "expiryDate": "2026-11-01"},
            {"name": "Not this trip", "recurring": True, "snoozed": True, "quantity": 0},
            {"name": "Never", "recurring": True, "neverRecommend": True, "quantity": 0},
            {"name": "Last one nearly empty", "recurring": True, "quantity": 1, "openedPercent": 10},
            {"name": "Last one half full", "recurring": True, "quantity": 1, "openedPercent": 50},
            {"name": "Either, open one low", "recurring": True, "quantity": 4, "openedPercent": 15,
             "restockUnits": 1, "restockPercent": 25, "restockMatch": "any"},
            {"name": "Either, already rebought", "recurring": True, "quantity": 4, "openedPercent": 15,
             "restockUnits": 1, "restockPercent": 25, "restockMatch": "any", "openCovered": True},
            {"name": "One-off ran out", "quantity": 0},
        ]
        self.assertEqual(daybook.home_view(items, NOW)["shopping"],
                         ["Milk", "Ran out", "Down to two", "Gone off", "Last one nearly empty", "Either, open one low"])


class Whole(Base):
    def fill(self):
        make_loops(self.home, [habit("a", "Gym", position=1), habit("b", "Read", position=2)],
                   [("a", "2026-11-06", 2), ("a", "2026-11-05", 2), ("b", "2026-11-05", 0)])
        make_rule(self.home, {
            "blocks": {"b1": {"id": "b1", "name": "YouTube", "mode": "ALLOWANCE", "dailyAllowanceMs": 1800000}},
            "settings": {"overridePhrase": "never show this"},
        }, [{"d": "phone", "t": "blocked", "at": ms(2026, 11, 6, 10), "target": "com.x", "name": "X"}])
        make_wallet(self.home, {"accounts": [{}], "bills": [
            {"type": 0, "amountCents": 1234, "rate": 1.0, "atMillis": ms(2026, 11, 6, 9), "note": "Lunch"},
        ]})
        make_home(self.home, [{"name": "Milk", "wanted": True, "quantity": 0}])
        make_calendar(self.home, "personal", [
            ics("UID:1", "DTSTART:20261106T170000", "DTEND:20261106T180000", "SUMMARY:Dinner"),
            ics("UID:2", "DTSTART:20261106T090000", "DTEND:20261106T100000", "SUMMARY:Over already"),
        ], display="Personal")

    def test_today_across_apps(self):
        self.fill()
        view = daybook.today_view(self.src(), self.log, NOW)
        self.assertEqual(view["day"], "2026-11-06")
        self.assertEqual((view["habits"]["done"], view["habits"]["total"]), (1, 2))
        self.assertEqual(view["blocks"]["hits"], 1)
        self.assertEqual([e["title"] for e in view["calendar"]["items"]], ["Dinner"])
        self.assertEqual(view["calendar"]["items"][0]["calendar"], "Personal")
        self.assertEqual(view["money"]["todayCents"], 1234)
        self.assertEqual(view["home"]["shopping"], ["Milk"])

    def test_things_on_today_say_what_they_open(self):
        make_calendar(self.home, "personal", [
            ics("UID:walk@x", "DTSTART;TZID=Australia/Sydney:20261031T170000", "DTEND;TZID=Australia/Sydney:20261031T180000",
                "RRULE:FREQ=DAILY", "SUMMARY:Walk"),
            ics("DTSTART:20261106T190000", "DTEND:20261106T200000", "SUMMARY:No UID"),
        ], display="Personal")
        make_calendar(self.home, "dl", [
            ics("UID:essay", "DTSTART;VALUE=DATE:20261106", "DTEND;VALUE=DATE:20261107", "SUMMARY:Essay"),
        ], display="Deadlines")
        make_home(self.home, [{"id": 7, "name": "Milk", "wanted": True, "quantity": 0}, {"name": "Tea", "wanted": True, "quantity": 0},
                              {"id": "e-1", "name": "Eggs", "quantity": 4, "expiryDate": "2026-11-08"}])
        with sydney():
            view = daybook.today_view(self.src(), self.log, NOW)
        essay = {"app": "xrncal", "verb": "event", "uid": "essay", "at": "2026-11-06"}
        walk = {"app": "xrncal", "verb": "event", "uid": "walk@x", "at": "2026-11-06T17:00:00+11:00"}
        opens = {(e["title"], e["start"][:10]): e.get("open") for e in view["calendar"]["items"]}
        self.assertEqual(opens, {("Essay", "2026-11-06"): essay, ("Walk", "2026-11-06"): walk, ("No UID", "2026-11-06"): None,
                                 ("Walk", "2026-11-07"): {**walk, "at": "2026-11-07T17:00:00+11:00"}})  # each time, its own
        self.assertEqual([c["open"] for c in view["countdowns"]], [essay])
        # The names stay a list of names, which the bar widget and the rules read; the ids are beside it.
        self.assertEqual(view["home"]["shopping"], ["Milk", "Tea"])
        self.assertEqual(view["home"]["shoppingOpen"], [{"app": "xrnhome", "verb": "item", "id": "7"}, None])
        self.assertEqual(view["home"]["expiring"],
                         [{"name": "Eggs", "days": 2, "open": {"app": "xrnhome", "verb": "item", "id": "e-1"}}])

    def mark_auto(self, *marks):
        """xrnloop-sync's database since 2026-12-04: entries.auto names the rule that wrote one."""
        path = os.path.join(self.home, "xrnloop-sync", "data", "users", USER, "loop.sqlite")
        db = sqlite3.connect(path)
        db.execute("ALTER TABLE entries ADD COLUMN auto TEXT NOT NULL DEFAULT ''")
        for habit_id, day, rule in marks:
            db.execute("UPDATE entries SET auto = ? WHERE habit = ? AND date = ?", (rule, habit_id, day))
        db.commit()
        db.close()

    def test_a_tick_the_server_made_is_marked_with_its_rule(self):
        self.fill()
        self.mark_auto(("a", "2026-11-06", "weight"), ("b", "2026-11-05", "weight"))
        rows = {r["name"]: r for r in daybook.today_view(self.src(), self.log, NOW)["habits"]["items"]}
        self.assertEqual((rows["Gym"]["auto"], rows["Read"]["auto"]), ("weight", None), "a day with nothing has no mark")
        day = {r["name"]: r for r in daybook.day_view(self.src(), self.log, NOW, date(2026, 11, 5))["habits"]["items"]}
        self.assertEqual((day["Gym"]["auto"], day["Read"]["auto"]), (None, "weight"), "a closing to X too")

    def test_a_tick_made_by_hand_or_read_from_an_older_server_has_no_mark(self):
        self.fill()
        rows = daybook.today_view(self.src(), self.log, NOW)["habits"]["items"]
        self.assertEqual([r["auto"] for r in rows], [None, None], "no auto column: an xrnloop-sync from before")
        self.mark_auto()
        rows = daybook.today_view(self.src(), self.log, NOW)["habits"]["items"]
        self.assertEqual([r["auto"] for r in rows], [None, None], "an empty one: entered by hand")

    def test_both_days_say_where_a_tick_goes(self):
        # xrnloop's own API, on the same origin.
        self.fill()
        self.assertEqual(daybook.today_view(self.src(), self.log, NOW)["habits"]["writeTo"], "/xrnloop/api/changes")
        day = daybook.day_view(self.src(), self.log, NOW, NOW.date())
        self.assertEqual(day["habits"]["writeTo"], "/xrnloop/api/changes")

    def test_the_whole_day_has_the_events_already_over(self):
        self.fill()
        view = daybook.today_view(self.src(), self.log, NOW)
        self.assertEqual([e["title"] for e in view["calendar"]["day"]], ["Over already", "Dinner"])
        self.assertEqual(view["dayStartHour"], 3)

    def test_a_number_written_as_text_by_another_app_shows_less_but_never_fails_today(self):
        # A string where a number belongs, from a bad import or a field changed in xrnhome, xrnrule
        # or xrnloop, raised TypeError, and the whole Today page said "Can't reach the server".
        make_loops(self.home, [habit("a", "Water", type=1, targetValue="2000")], [("a", "2026-11-06", 2500000)])
        make_rule(self.home, {
            "blocks": {"b1": {"id": "b1", "name": "YouTube", "mode": "ALLOWANCE", "dailyAllowanceMs": "1800000"}},
            "allowance": {"b1": {"phone": {"ms": "600000", "dayStartWall": daybook.day_start_ms(NOW)}}},
            "sessions": {"b1": {"startedAtWall": "1", "durationMs": None}},
        })
        make_home(self.home, [{"name": "Eggs", "quantity": "6", "expiryDate": "2026-11-07"}])
        view = daybook.today_view(self.src(), self.log, NOW)
        self.assertEqual(view["home"]["expiring"], [])  # a quantity that isn't a number counts as none
        self.assertEqual([b["state"] for b in view["blocks"]["items"]], ["open"])

    def test_a_blocked_open_stamped_after_now_is_not_one_of_today(self):
        # xrnrule took any time, so one stamped years ahead was counted every day.
        make_rule(self.home, {"blocks": {}}, [
            {"d": "phone", "t": "blocked", "at": ms(2026, 11, 6, 10), "target": "com.x"},
            {"d": "phone", "t": "blocked", "at": ms(2026, 11, 6, 16), "target": "com.x"},  # an hour on
            {"d": "phone", "t": "blocked", "at": ms(2030, 1, 1, 0), "target": "com.x"},
        ])
        self.assertEqual(daybook.today_view(self.src(), self.log, NOW)["blocks"]["hits"], 1)

    def test_the_override_sentence_never_leaves(self):
        self.fill()
        text = json.dumps(daybook.today_view(self.src(), self.log, NOW))
        self.assertNotIn("never show this", text)

    def test_state_reports_feed_the_card_but_are_not_on_the_timeline(self):
        at = int(NOW.timestamp() * 1000) - 3600000
        self.log.add(USER, [
            {"app": "xrnmail", "kind": "batch", "at": at - 1000, "value": 3},
            {"app": "xrnmail", "kind": "state.held", "at": at, "value": 2, "detail": {"held": 2}},
        ])
        items = daybook.happenings(self.src(), self.log, NOW, WEEK_AGO, NOW.date())["items"]
        self.assertEqual([e["kind"] for e in items if e["app"] == "xrnmail"], ["batch"])
        self.assertEqual(daybook.today_view(self.src(), self.log, NOW)["mail"]["detail"], {"held": 2})

    def test_the_newer_kinds_xrnrule_logs_are_not_stopped_opens(self):
        # A change to a block's rules, what a block that only watches let by, and a kind not known yet.
        at = int(NOW.timestamp() * 1000) - 3600000
        make_rule(self.home, {"blocks": {"b": {"id": "b", "name": "Social"}}}, events=[
            {"t": "rule", "at": at, "block": "b", "name": "Social", "what": "off", "ms": 60000},
            {"t": "would", "at": at + 1, "block": "b", "target": "example.com"},
            {"t": "later", "at": at + 2}, {"t": {"odd": 1}, "at": at + 3}, {"at": at + 4},
            {"t": "blocked", "at": at + 5, "name": "Feed"},
        ])
        self.assertEqual(daybook.today_view(self.src(), self.log, NOW)["blocks"]["hits"], 1)
        items = daybook.happenings(self.src(), self.log, NOW, WEEK_AGO, NOW.date())["items"]
        self.assertEqual([(e["kind"], e["title"]) for e in items if e["app"] == "xrnrule"], [("blocked", "Feed")])

    def test_timeline_is_past_only_and_newest_first(self):
        self.fill()
        items = daybook.happenings(self.src(), self.log, NOW, WEEK_AGO, NOW.date())["items"]
        titles = [e["title"] for e in items]
        self.assertIn("Over already", titles)
        self.assertNotIn("Dinner", titles)
        self.assertEqual(sorted((e["at"] for e in items), reverse=True), [e["at"] for e in items])
        self.assertEqual({"xrnloop", "xrnrule", "xrnwal", "xrncal"}, {e["app"] for e in items})

    def test_a_bill_is_in_the_day_log_at_the_time_it_was_where_it_was_entered(self):
        # Entered at 23:30 on the 4th in a zone four hours behind this machine's: the log read its
        # moment on this clock, 03:30 on the 5th, and put it in the wrong day.
        moment = ms(2026, 11, 5, 3, 30)
        here = int(datetime.fromtimestamp(moment / 1000).astimezone().utcoffset().total_seconds())
        make_wallet(self.home, {"categories": [{"id": 1, "name": "Food"}], "bills": [
            {"id": 1, "type": 0, "categoryId": 1, "amountCents": 900, "rate": 1.0, "atMillis": moment,
             "offsetSeconds": here - 4 * 3600, "note": "Late dinner"},
            {"id": 2, "type": 0, "categoryId": 1, "amountCents": 500, "rate": 1.0, "atMillis": ms(2026, 11, 4, 12), "note": "No offset"},
        ]})
        fourth = daybook.happenings(self.src(), self.log, NOW, date(2026, 11, 4), date(2026, 11, 4))["items"]
        self.assertEqual([(e["title"], e["at"]) for e in fourth],
                         [("Late dinner", ms(2026, 11, 4, 23, 30)), ("No offset", ms(2026, 11, 4, 12))])
        fifth = daybook.happenings(self.src(), self.log, NOW, date(2026, 11, 5), date(2026, 11, 5))["items"]
        self.assertEqual([e["title"] for e in fifth if e["app"] == "xrnwal"], [])

    def test_an_archived_ledgers_bills_are_not_in_the_day_log(self):
        make_wallet(self.home, {"ledgers": [{"id": 1, "archived": False}, {"id": 2, "name": "Old", "archived": True}], "bills": [
            {"id": 1, "ledgerId": 1, "type": 0, "amountCents": 900, "rate": 1.0, "atMillis": ms(2026, 11, 4, 12), "note": "Lunch"},
            {"id": 2, "ledgerId": 2, "type": 0, "amountCents": 500, "rate": 1.0, "atMillis": ms(2026, 11, 4, 13), "note": "Old lunch"},
            {"id": 3, "ledgerId": 2, "type": 1, "amountCents": 500, "rate": 1.0, "atMillis": ms(2026, 11, 4, 14), "note": "Old pay"},
        ]})
        day = daybook.day_view(self.src(), self.log, NOW, date(2026, 11, 4))
        self.assertEqual([e["title"] for e in day["log"] if e["app"] == "xrnwal"], ["Lunch"])

    def test_a_day_in_full_adds_up_what_was_spent(self):
        def bill(n, cents, at, **more):
            return {"id": n, "ledgerId": 1, "type": 0, "amountCents": cents, "rate": 1.0, "atMillis": at, **more}

        make_wallet(self.home, {
            "ledgers": [{"id": 1, "archived": False}, {"id": 2, "archived": True}],
            "accounts": [{"id": 1, "kind": 0}, {"id": 9, "name": "Sam", "kind": 2}],
            "bills": [bill(1, 900, ms(2026, 11, 4, 12)), bill(2, 250, ms(2026, 11, 5, 1)),  # before the day turns over
                      bill(3, 9000, ms(2026, 11, 4, 19)), bill(4, 5000, ms(2026, 11, 4, 9), type=1),
                      bill(5, 700, ms(2026, 11, 4, 13), ledgerId=2), bill(6, 4000, ms(2026, 11, 5, 12))],
            "billShares": [{"billId": 3, "accountId": 9, "amountCents": 6000}],  # Sam owes two thirds of it
        })
        spent = lambda day: daybook.day_view(self.src(), self.log, NOW, day)["spentCents"]  # noqa: E731
        self.assertEqual(spent(date(2026, 11, 4)), 900 + 250 + 3000)
        self.assertEqual(spent(date(2026, 11, 5)), 4000)
        self.assertIsNone(spent(date(2026, 11, 3)))  # nothing spent says nothing

    def test_a_row_carries_what_a_tick_needs_to_win(self):
        self.fill()
        src = self.src()
        rows = daybook.today_view(src, self.log, NOW)["habits"]["items"]
        gym = next(r for r in rows if r["name"] == "Gym")
        self.assertEqual((gym["id"], gym["value"], gym["type"]), ("a", 2, 0))
        self.assertEqual(gym["mtime"], ms(2026, 11, 6, 12))
        self.assertEqual(gym["notes"], "")

    def test_streaks_run_through_skips_and_an_open_today(self):
        h = {"type": 0, "targetType": 0, "targetValue": 0, "freqNum": 1, "freqDen": 1}
        per_day = {"2026-11-05": 2, "2026-11-04": 3, "2026-11-03": 2, "2026-11-01": 2}
        self.assertEqual(daybook.habit_streak(h, per_day, date(2026, 11, 6)), 3)
        self.assertEqual(daybook.habit_streak(h, {**per_day, "2026-11-06": 2}, date(2026, 11, 6)), 4)
        self.assertEqual(daybook.habit_streak(h, per_day, date(2026, 11, 7)), 0)

    def streak_of(self, habit, values):
        """habit_streak on 2026-11-06 over entries for the 6th, 5th, 4th, … in that order."""
        per_day = {(date(2026, 11, 6) - timedelta(days=i)).isoformat(): v for i, v in enumerate(values)}
        return daybook.habit_streak({"freqNum": 1, "freqDen": 1, "targetType": 0, "targetValue": 0, **habit},
                                    per_day, date(2026, 11, 6))

    def test_a_skip_keeps_an_at_least_number_habits_streak_going(self):
        # As xrnloop (and Loop 2.3.2, upstream 2ecabbb) now has it: a skip is the entry 3, 0.003 of
        # an amount, which fell short of "at least 2" and ended the run as a miss would.
        run = {"type": 1, "targetType": 0, "targetValue": 2}
        self.assertEqual(self.streak_of(run, [2000, daybook.SKIP, 2000]), 3)

    def test_a_skip_is_a_day_of_the_run_for_every_kind_and_a_miss_ends_each(self):
        # xrnloop's StreakList, its web app's computeStreaks and xrnrule's LoopRules.streaks make a
        # streak of days in a row that are done or skipped: done, skip, done is 3 there, and was 2 here.
        screen = {"type": 1, "targetType": 1, "targetValue": 45}
        run = {"type": 1, "targetType": 0, "targetValue": 2}
        yes_no = {"type": 0}
        # 0.003 is under any limit, so an at-most skip used to count as a day done.
        self.assertEqual(self.streak_of(screen, [30000, daybook.SKIP, 30000]), 3)
        self.assertEqual(self.streak_of(yes_no, [daybook.YES_MANUAL, daybook.SKIP, daybook.YES_MANUAL]), 3)
        self.assertEqual(self.streak_of(run, [2000, 1000, 2000]), 1)
        self.assertEqual(self.streak_of(run, [2000, -1, 2000]), 1)
        self.assertEqual(self.streak_of(run, [2000, None, 2000]), 1)
        self.assertEqual(self.streak_of(yes_no, [daybook.YES_MANUAL, daybook.NO, daybook.YES_MANUAL]), 1)
        # Skipped today is a day of it too; not entered yet, today is still open.
        self.assertEqual(self.streak_of(run, [daybook.SKIP, 2000, 2000]), 3)
        self.assertEqual(self.streak_of(run, [None, 2000, 2000]), 2)
        self.assertEqual(self.streak_of(yes_no, [daybook.SKIP, daybook.NO]), 1)

    def test_an_at_most_habit_counts_a_low_number_and_not_a_blank(self):
        h = {"type": 1, "targetType": 1, "targetValue": 2, "freqNum": 1, "freqDen": 1}
        self.assertTrue(daybook.habit_done(h, 0))
        self.assertTrue(daybook.habit_done(h, 2000))
        self.assertFalse(daybook.habit_done(h, 3000))
        self.assertFalse(daybook.habit_done(h, None))
        self.assertFalse(daybook.habit_done(h, -1))

    def test_the_strip_shows_fourteen_days_ending_today(self):
        self.fill()
        strip = daybook.today_view(self.src(), self.log, NOW)["recent"]
        self.assertEqual(len(strip), 14)
        self.assertEqual(strip[-1]["day"], "2026-11-06")
        self.assertEqual((strip[-1]["done"], strip[-1]["logged"]), (1, 1))
        self.assertEqual((strip[-2]["done"], strip[-2]["logged"]), (1, 2))
        self.assertEqual(strip[0]["logged"], 0)

    def test_a_block_says_what_it_waits_for(self):
        make_loops(self.home, [habit("a", "Gym"), habit("b", "Read")],
                   [("a", "2026-11-06", 2), ("b", "2026-11-05", 2)])
        make_rule(self.home, {
            "blocks": {"b1": {"id": "b1", "name": "Games", "mode": "HABIT"}},
            "items": {
                "2": {"id": "2", "blockId": "b1", "text": "Read", "order": 1, "habitId": "b", "linkedDay": "YESTERDAY"},
                "1": {"id": "1", "blockId": "b1", "text": "Gym", "order": 0, "habitId": "a", "linkedDay": "TODAY"},
                "3": {"id": "3", "blockId": "b1", "text": "Tidy", "order": 2, "habitId": None, "done": False},
                "4": {"id": "4", "blockId": "other", "text": "Not here", "order": 0},
            },
        })
        needs = daybook.today_view(self.src(), self.log, NOW)["blocks"]["items"][0]["needs"]
        self.assertEqual([(n["text"], n["done"]) for n in needs], [("Gym", True), ("Read", True), ("Tidy", False)])

    def test_a_blocks_habit_item_is_done_as_xrnrule_counts_it(self):
        # xrnrule's I23 and I36: a check counts only a manual tick (an automatic one only for an item
        # that counts the goal), never a skip; an "at least" habit one day's share of its goal; an
        # "at most" habit never opens a block, so it is never done.
        make_loops(self.home, [habit("a", "Gym"), habit("s", "Stretch"),
                               habit("m", "Screen", type=1, targetType=1, targetValue=45),
                               habit("r", "Run", type=1, targetValue=2), habit("w", "Walk", type=1, targetValue=7, freqDen=7)],
                   [("a", "2026-11-06", 3), ("s", "2026-11-06", 1), ("m", "2026-11-06", 1000),
                    ("r", "2026-11-06", 1999), ("w", "2026-11-06", 1000)])
        items = {str(i): {"id": str(i), "blockId": "b1", "text": t, "order": i, "habitId": h, "linkedDay": "TODAY", **extra}
                 for i, (t, h, extra) in enumerate([("Gym", "a", {}), ("Stretch", "s", {}), ("Stretch goal", "s", {"countsGoal": True}),
                                                    ("Screen", "m", {}), ("Run", "r", {}), ("Walk", "w", {})])}
        make_rule(self.home, {"blocks": {"b1": {"id": "b1", "name": "Games", "mode": "HABIT"}}, "items": items})
        needs = daybook.today_view(self.src(), self.log, NOW)["blocks"]["items"][0]["needs"]
        self.assertEqual([(n["text"], n["done"]) for n in needs],
                         [("Gym", False), ("Stretch", False), ("Stretch goal", True), ("Screen", False), ("Run", False), ("Walk", True)])

    def test_countdowns_take_named_calendars_only(self):
        make_calendar(self.home, "dl", [
            ics("UID:1", "DTSTART;VALUE=DATE:20261120", "DTEND;VALUE=DATE:20261121", "SUMMARY:Essay"),
            ics("UID:2", "DTSTART;VALUE=DATE:20261001", "DTEND;VALUE=DATE:20261002", "SUMMARY:Gone"),
        ], display="Deadlines")
        make_calendar(self.home, "other", [
            ics("UID:3", "DTSTART;VALUE=DATE:20261110", "DTEND;VALUE=DATE:20261111", "SUMMARY:Holiday"),
        ], display="Event")
        found = daybook.today_view(self.src(), self.log, NOW)["countdowns"]
        self.assertEqual([(c["title"], c["days"]) for c in found], [("Essay", 14)])

    def dated(self, name, display, *items):
        """A calendar of all-day events, each (title, days from NOW)."""
        day = lambda n: (NOW.date() + timedelta(days=n)).strftime("%Y%m%d")  # noqa: E731
        make_calendar(self.home, name, [
            ics(f"UID:{name}-{i}", f"DTSTART;VALUE=DATE:{day(n)}", f"DTEND;VALUE=DATE:{day(n + 1)}", f"SUMMARY:{title}")
            for i, (title, n) in enumerate(items)], display=display)

    def counted(self):
        return [(c["title"], c["days"]) for c in daybook.today_view(self.src(), self.log, NOW)["countdowns"]]

    def test_a_run_of_assignments_leaves_room_for_a_paper_in_another_calendar(self):
        self.dated("uni", "Deadlines Uni", *((f"Report {n}", n * 7) for n in range(1, 7)))
        self.dated("papers", "Deadlines", ("Passport", 80))
        self.assertEqual(self.counted(),
                         [("Report 1", 7), ("Report 2", 14), ("Report 3", 21), ("Report 4", 28), ("Passport", 80)])

    def test_the_place_kept_for_a_calendar_is_in_date_order_too(self):
        self.dated("uni", "Deadlines Uni", *((f"Report {n}", n * 7) for n in range(1, 7)))
        self.dated("papers", "Deadlines", ("Over", -3), ("Lease", 10), ("Passport", 80))
        self.assertEqual(self.counted(),
                         [("Report 1", 7), ("Lease", 10), ("Report 2", 14), ("Report 3", 21), ("Report 4", 28)])

    def test_one_calendar_alone_fills_all_five_countdowns(self):
        self.dated("uni", "Deadlines", *((f"Report {n}", n * 7) for n in range(1, 7)))
        self.assertEqual(self.counted(), [(f"Report {n}", n * 7) for n in range(1, 6)])

    def test_more_than_five_calendars_show_the_five_soonest(self):
        for n in range(1, 8):
            self.dated(f"c{n}", f"Exam {n}", (f"Paper {n}", 80 - n * 10), (f"Resit {n}", 81))
        self.assertEqual(self.counted(), [(f"Paper {n}", 80 - n * 10) for n in range(7, 2, -1)])

    def test_a_day_in_full(self):
        self.fill()
        view = daybook.day_view(self.src(), self.log, NOW, date(2026, 11, 6))
        self.assertEqual({e["title"] for e in view["calendar"]["items"]}, {"Dinner", "Over already"})
        self.assertEqual({e["kind"] for e in view["log"]}, {"blocked", "spent"})

    def test_a_day_in_full_has_the_bodys_day(self):
        night = ms(2026, 11, 5, 23)
        health.write(self.log, USER, {"source": "xrnfit-watch", "upsert": [
            {"id": "s", "kind": "steps", "start": ms(2026, 11, 6, 9), "end": ms(2026, 11, 6, 10), "value": 4321},
            {"id": "z", "kind": "sleep", "start": night, "end": night + 7 * 3_600_000,
             "stages": [[night, night + 2 * 3_600_000, "light"], [night + 2 * 3_600_000, night + 7 * 3_600_000, "rem"]]},
            {"id": "t", "kind": "stress", "samples": [[ms(2026, 11, 6, 9), 20], [ms(2026, 11, 6, 10), 40]]},
            {"id": "x", "kind": "steps", "start": ms(2026, 11, 5, 9), "end": ms(2026, 11, 5, 10), "value": 99},
        ]}, now_ms=ms(2026, 11, 6, 12))
        found = daybook.day_view(self.src(), self.log, NOW, date(2026, 11, 6))["health"]
        self.assertEqual(found["steps"], 4321)
        self.assertEqual((found["sleep"]["minutes"], found["sleep"]["light"], found["sleep"]["rem"]), (420, 120, 300))
        self.assertEqual(found["stress"], {"min": 20, "avg": 30, "max": 40})
        self.assertIsNone(daybook.day_view(self.src(), self.log, NOW, date(2026, 11, 4))["health"])

    def test_the_weighing_nudge_reads_todays_page(self):
        make_loops(self.home, [habit("a", "Gym")], [], day_start=3)
        nudge = next(r for r in rules.starter_rules() if r["id"] == "not-weighed")
        evening = datetime(2026, 11, 6, 21, 0)

        def fires(now):
            view = daybook.today_view(self.src(), self.log, now)
            return rules.evaluate(nudge, rules.facts(view, [], now))[0]

        self.assertFalse(fires(evening))  # nothing was ever weighed
        weigh = lambda rid, *when: health.write(self.log, USER, {"source": "xrnfit-scale", "upsert": [  # noqa: E731
            {"id": rid, "kind": "weight", "start": ms(*when), "value": 71.4}]}, now_ms=ms(2026, 11, 6, 12))
        weigh("a", 2026, 11, 5, 7, 30)
        self.assertTrue(fires(evening))
        self.assertTrue(fires(datetime(2026, 11, 7, 1, 0)))  # the day runs to 03:00
        self.assertFalse(fires(datetime(2026, 11, 6, 19, 0)))
        weigh("b", 2026, 11, 6, 20, 15)
        self.assertFalse(fires(evening))

    def test_a_day_in_full_leaves_last_night_on_last_night(self):
        make_calendar(self.home, "c", [
            ics("UID:1", "DTSTART:20261105T220000", "DTEND:20261106T010000", "SUMMARY:Late one"),
            ics("UID:2", "DTSTART:20261106T090000", "DTEND:20261106T100000", "SUMMARY:Morning"),
        ])
        view = daybook.day_view(self.src(), self.log, NOW, date(2026, 11, 6))
        self.assertEqual([e["title"] for e in view["calendar"]["items"]], ["Morning"])

    def test_a_day_in_full_stops_where_the_habit_day_stops(self):
        make_loops(self.home, [habit("a", "Gym")], [])
        make_rule(self.home, {}, [
            {"t": "blocked", "at": ms(2026, 11, 5, 4), "name": "In"},
            {"t": "blocked", "at": ms(2026, 11, 6, 1), "name": "Still in"},
            {"t": "blocked", "at": ms(2026, 11, 6, 4), "name": "Out"},
        ])
        view = daybook.day_view(self.src(), self.log, NOW, date(2026, 11, 5))
        self.assertEqual({e["title"] for e in view["log"]}, {"In", "Still in"})

    def test_day_table_leaves_a_habit_out_before_it_began(self):
        make_loops(self.home, [habit("a", "Old"), habit("b", "New")],
                   [("a", "2026-10-01", 2), ("a", "2026-10-15", 0), ("a", "2026-11-04", 2),
                    ("b", "2026-11-03", 2), ("b", "2026-11-04", 2)])
        rows = daybook.day_table(self.src(), NOW)
        by_day = {r["day"].isoformat(): r for r in rows}
        self.assertNotIn("b", by_day["2026-10-15"]["habits"])
        self.assertEqual(by_day["2026-10-15"]["habits"], {"a": False})
        self.assertEqual(by_day["2026-11-04"]["habits"], {"a": True, "b": True})
        self.assertEqual(rows[-1]["day"], date(2026, 11, 5))

    def test_day_table_leaves_a_number_habits_skip_out_of_the_day(self):
        make_loops(self.home, [habit("a", "Gym"), habit("m", "Screen", type=1, targetType=1, targetValue=45),
                               habit("l", "Run", type=1, targetValue=2)],
                   [("a", "2026-11-04", 2), ("m", "2026-11-04", 3), ("l", "2026-11-04", 3),
                    ("m", "2026-11-03", 30000), ("l", "2026-11-03", 2000)])
        by_day = {r["day"].isoformat(): r for r in daybook.day_table(self.src(), NOW)}
        self.assertEqual(by_day["2026-11-04"]["habits"], {"a": True})

    def test_a_day_nobody_logged_is_not_a_bad_day(self):
        habits = [habit(f"h{i}", f"H{i}") for i in range(9)]
        full = [(f"h{i}", "2026-11-01", 2) for i in range(9)] + [(f"h{i}", "2026-11-05", 2) for i in range(9)]
        make_loops(self.home, habits, full + [("h0", "2026-11-03", 2)])
        rows = daybook.day_table(self.src(), NOW)
        by_day = {r["day"].isoformat(): r for r in rows}
        self.assertEqual(len(by_day["2026-11-01"]["habits"]), 9)
        self.assertEqual(by_day["2026-11-03"]["habits"], {})  # one tick of nine
        self.assertEqual(by_day["2026-11-04"]["habits"], {})  # nothing at all

    def test_quiet_habits_still_count_toward_whether_a_day_was_logged(self):
        habits = [habit(f"h{i}", f"H{i}") for i in range(9)]
        early = [(f"h{i}", "2026-10-20", 2) for i in range(9)]
        make_loops(self.home, habits, early + [("h0", "2026-11-03", 2), ("h0", "2026-11-04", 2)])
        rows = daybook.day_table(self.src(), NOW)
        self.assertEqual({r["day"].isoformat(): r for r in rows}["2026-11-03"]["habits"], {})

    def test_an_archived_habit_does_stop(self):
        habits = [habit("a", "Old", archived=True), habit("b", "B"), habit("c", "C")]
        entries = [("a", "2026-10-20", 2), ("b", "2026-10-20", 2), ("c", "2026-10-20", 2),
                   ("b", "2026-11-03", 2), ("c", "2026-11-03", 2)]
        make_loops(self.home, habits, entries)
        rows = daybook.day_table(self.src(), NOW)
        self.assertNotIn("a", {r["day"].isoformat(): r for r in rows}["2026-11-03"]["habits"])

    def test_a_day_of_real_noes_still_counts(self):
        habits = [habit(f"h{i}", f"H{i}") for i in range(6)]
        make_loops(self.home, habits, [(f"h{i}", "2026-11-03", 0) for i in range(6)] + [("h0", "2026-11-04", 2)])
        rows = daybook.day_table(self.src(), NOW)
        by_day = {r["day"].isoformat(): r for r in rows}
        self.assertEqual(sum(by_day["2026-11-03"]["habits"].values()), 0)
        self.assertEqual(len(by_day["2026-11-03"]["habits"]), 6)

    def test_missing_services_read_as_empty(self):
        view = daybook.today_view(self.src(), self.log, NOW)
        self.assertEqual(view["habits"]["items"], [])
        self.assertIsNone(view["money"])
        self.assertIsNone(view["home"])
        self.assertIsNone(view["health"])

    def test_broken_files_read_as_empty(self):
        make_wallet(self.home, {"bills": []})
        with open(f"{self.home}/xrnwal-sync/data/users/{USER}/state.json", "w") as f:
            f.write("{ not json")
        self.assertIsNone(daybook.today_view(self.src(), self.log, NOW)["money"])

    def test_nothing_opens_a_source_for_writing(self):
        self.fill()
        before = {}
        import os

        for folder, _, files in os.walk(self.home):
            if "/hub" in folder:
                continue
            for name in files:
                if not name.endswith(("-wal", "-shm")):
                    path = os.path.join(folder, name)
                    with open(path, "rb") as f:
                        before[path] = (f.read(), os.stat(path).st_mtime_ns)
        src = self.src()
        daybook.today_view(src, self.log, NOW)
        daybook.happenings(src, self.log, NOW, WEEK_AGO, NOW.date())
        daybook.day_table(src, NOW)
        for path, (body, stamp) in before.items():
            with open(path, "rb") as f:
                self.assertEqual(f.read(), body, path)
            self.assertEqual(os.stat(path).st_mtime_ns, stamp, path)



class SourceCaches(Base):
    """Today, Review and the nudges ask every minute for every habit entry ever made, the devices'
    whole log and the calendar; each is worked out again only when its files change."""

    def settle(self, path, mtime_ns=None):
        """As if [path] last changed a minute ago (or at [mtime_ns]): past the racy window."""
        stamp = mtime_ns or time.time_ns() - 60 * 10**9
        os.utime(path, ns=(stamp, stamp))
        return stamp

    def test_habits_are_read_again_only_when_the_database_changes(self):
        make_loops(self.home, [habit("a", "Gym")], [("a", "2026-11-05", 2)])
        src = Sources(self.home, USER)
        path = src.path("xrnloop", "loop.sqlite")
        writer = sqlite3.connect(path)  # as xrnloop's server holds it: WAL, commits not yet checkpointed
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE meta SET value = 4 WHERE key = 'day_start_hour'")
        writer.commit()
        main = self.settle(path)
        self.settle(path + "-wal")
        with mock.patch.object(sources.sqlite3, "connect", wraps=sqlite3.connect) as opened:
            for _ in range(3):
                self.assertEqual(src.habits()[1:], ({"a": {"2026-11-05": 2}}, 4))
        self.assertEqual(opened.call_count, 1)
        # A tick lands in the write-ahead log alone; the database file itself is untouched.
        writer.execute("INSERT INTO entries(habit, date, value, mtime) VALUES('a', '2026-11-06', 2, 5)")
        writer.commit()
        self.settle(path, main)
        self.settle(path + "-wal")
        self.assertEqual(src.habits()[1], {"a": {"2026-11-05": 2, "2026-11-06": 2}})
        self.assertEqual(src.entry_times[("a", "2026-11-06")], 5)

    def test_a_database_that_just_changed_is_not_trusted_to_its_mtime(self):
        # A phone's clock ticks file times in steps of a few ms: two commits inside one step leave
        # the same mtime, so a read between them can't be kept on the mtime alone.
        make_loops(self.home, [habit("a", "Gym")], [])
        src = Sources(self.home, USER)
        os.utime(src.path("xrnloop", "loop.sqlite"))  # changed just now
        with mock.patch.object(sources.sqlite3, "connect", wraps=sqlite3.connect) as opened:
            src.habits()
            src.habits()
        self.assertEqual(opened.call_count, 2)

    def test_the_devices_log_is_parsed_once_then_only_what_is_added(self):
        make_rule(self.home, {"blocks": {}}, [{"t": "blocked", "at": 1000}, {"t": "unlock", "at": 2000}])
        src = Sources(self.home, USER)
        path = src.path("xrnrule", "events.jsonl")
        with mock.patch.object(sources.json, "loads", wraps=json.loads) as parsed:
            self.assertEqual([e["at"] for e in src.rule_events()], [1000, 2000])
            self.assertEqual([e["at"] for e in src.rule_events(1500)], [2000])
        self.assertEqual(parsed.call_count, 2)
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"t":"blocked","at":3000}\nnot json\n{"t":"blocked","at":40')  # the last still being written
        with mock.patch.object(sources.json, "loads", wraps=json.loads) as parsed:
            self.assertEqual([e["at"] for e in src.rule_events()], [1000, 2000, 3000])
        self.assertEqual(parsed.call_count, 2)
        with open(path, "a", encoding="utf-8") as f:
            f.write('00}\n')
        self.assertEqual([e["at"] for e in src.rule_events(2500)], [3000, 4000])
        # xrnrule drops old events by writing a new file in its place.
        make_rule(self.home, {"blocks": {}}, [{"t": "unlock", "at": 3000}, {"t": "blocked", "at": 5000}])
        self.assertEqual([e["at"] for e in src.rule_events()], [3000, 5000])
        os.remove(path)
        self.assertEqual(src.rule_events(), [])

    def test_a_log_rewritten_in_place_is_read_again(self):
        make_rule(self.home, {"blocks": {}}, [{"t": "blocked", "at": 1000}])
        src = Sources(self.home, USER)
        path = src.path("xrnrule", "events.jsonl")
        self.assertEqual([e["at"] for e in src.rule_events()], [1000])
        with open(path, "w", encoding="utf-8") as f:  # same file, same length up to here, other lines
            f.write('{"t":"blocked","at":7000}\n{"t":"blocked","at":8000}\n')
        self.assertEqual([e["at"] for e in src.rule_events()], [7000, 8000])

    def write_event(self, name, title, start):
        make_calendar(self.home, "personal", [
            ics("UID:1", f"DTSTART:{start}T090000", f"DTEND:{start}T100000", "RRULE:FREQ=DAILY", f"SUMMARY:{title}"),
        ], display=name)

    def test_a_sweep_that_finds_nothing_changed_keeps_what_was_worked_out(self):
        # Each sweep threw the memo away, so the next Today and Review worked every repeating
        # event out again from its first date, every minute, with nothing changed.
        self.write_event("Personal", "Standup", "20200106")
        cal = self.src().calendar
        week = cal.between(date(2026, 11, 6), date(2026, 11, 13))
        self.assertEqual(len(week), 8)
        cal.sweep()
        self.assertIs(cal.between(date(2026, 11, 6), date(2026, 11, 13)), week)
        # A changed file, a new name for the calendar, a file gone: each is seen at the next sweep.
        path = os.path.join(cal.root, "personal", "0.ics")
        self.write_event("Personal", "Retro", "20200106")
        self.settle(path, os.stat(path).st_mtime_ns + 10**9)
        cal.sweep()
        self.assertEqual({o["title"] for o in cal.between(date(2026, 11, 6), date(2026, 11, 13))}, {"Retro"})
        self.write_event("Work", "Retro", "20200106")
        cal.sweep()
        self.assertEqual({o["calendar"] for o in cal.between(date(2026, 11, 6), date(2026, 11, 13))}, {"Work"})
        os.remove(path)
        cal.sweep()
        self.assertEqual(cal.between(date(2026, 11, 6), date(2026, 11, 13)), [])


class BaseCents(unittest.TestCase):
    def test_a_half_cent_rounds_up_as_the_wallet_does(self):
        # 5 cents at 0.5 is 2.5. The app's roundToLong makes it 3, and -2.5 makes -2: a half goes up.
        # Python's round() sent 2.5 to the even side, 2, so a day's spending could be a cent off the app's.
        self.assertEqual(daybook.bill_base_cents({"amountCents": 5, "rate": 0.5}), 3)
        self.assertEqual(daybook.bill_base_cents({"amountCents": -5, "rate": 0.5}), -2)
        self.assertEqual(daybook.bill_base_cents({"amountCents": 1234, "rate": 1.0}), 1234)


class Cards(Base):
    def cards(self, now=NOW):
        return daybook.today_view(self.src(), self.log, now)["cards"]

    def test_today_has_the_cards_left_to_review(self):
        make_cards(self.home, days=[("2026-11-05", 30, 5, 2, 60_000, 0, 0, 1), ("2026-11-06", 12, 3, 1, 60_000, 26, 8, 0)])
        self.assertEqual(self.cards(), {"due": 26, "new": 8, "answered": 12})
        self.assertEqual(self.cards(datetime(2026, 11, 7, 1)), {"due": 26, "new": 8, "answered": 12})  # still the 6th
        self.assertIsNone(self.cards(datetime(2026, 11, 7, 9)))  # xrnlrn hasn't written the 7th

    def test_no_cards_app_is_no_cards(self):
        self.assertIsNone(self.cards())


class Body(Base):
    def put(self, source, *records):
        health.write(self.log, USER, {"source": source, "upsert": list(records)}, now_ms=ms(2026, 11, 6, 14))

    def body(self, now=NOW):
        return daybook.today_view(self.src(), self.log, now)["health"]

    def test_today_has_the_days_steps_last_night_resting_and_weight(self):
        night = ms(2026, 11, 5, 23)
        self.put("xrnfit-watch",
                 {"id": "s1", "kind": "steps", "start": ms(2026, 11, 6, 9), "end": ms(2026, 11, 6, 10), "value": 4000},
                 {"id": "s2", "kind": "steps", "start": ms(2026, 11, 6, 12), "end": ms(2026, 11, 6, 13), "value": 321},
                 {"id": "z", "kind": "sleep", "start": night, "end": night + 7 * 3_600_000},
                 {"id": "r", "kind": "resting_heart_rate", "start": ms(2026, 11, 6, 6), "value": 54})
        self.put("xrnfit-scale",
                 {"id": "w0", "kind": "weight", "start": ms(2026, 10, 30, 7), "value": 73.1},
                 {"id": "w1", "kind": "weight", "start": ms(2026, 11, 6, 7), "value": 72.6})
        body = self.body()
        self.assertEqual((body["day"], body["steps"]), ("2026-11-06", 4321))
        self.assertEqual(body["sleep"], {"day": "2026-11-06", "minutes": 420, "nap": 0, "start": night, "end": night + 7 * 3_600_000})
        self.assertEqual(body["resting"], {"day": "2026-11-06", "bpm": 54})
        self.assertEqual(body["weight"], {"at": ms(2026, 11, 6, 7), "kg": 72.6, "change": -0.5, "since": ms(2026, 10, 30, 7)})
        self.assertEqual(body["updated"], ms(2026, 11, 6, 14))
        recent = body["recent"]
        self.assertEqual(recent["first"], "2026-10-24")
        self.assertEqual((len(recent["steps"]), recent["steps"][-1], recent["steps"][-2]), (14, 4321, None))
        self.assertEqual((recent["asleep"][-1], recent["resting"][-1]), (420, 54))
        self.assertEqual((recent["weightKg"][-8], recent["weightKg"][-1]), (73.1, 72.6))

    def test_today_has_the_days_distance_and_active_energy_and_none_before_any(self):
        self.put("xrnfit-watch",
                 {"id": "d0", "kind": "distance", "start": ms(2026, 11, 5, 9), "end": ms(2026, 11, 5, 10), "value": 900},
                 {"id": "d1", "kind": "distance", "start": ms(2026, 11, 6, 9), "end": ms(2026, 11, 6, 10), "value": 3140},
                 {"id": "e1", "kind": "active_energy", "start": ms(2026, 11, 6, 9), "end": ms(2026, 11, 6, 10), "value": 187})
        body = self.body()
        self.assertEqual((body["distance"], body["activeEnergy"]), (3140, 187))
        tomorrow = self.body(datetime(2026, 11, 7, 9))
        self.assertEqual((tomorrow["distance"], tomorrow["activeEnergy"]), (None, None))

    def test_a_nap_is_told_apart_from_the_night(self):
        night, nap = ms(2026, 11, 5, 23), ms(2026, 11, 6, 13)
        self.put("xrnfit-watch",
                 {"id": "n", "kind": "sleep", "start": nap, "end": nap + 34 * 60_000},
                 {"id": "z", "kind": "sleep", "start": night, "end": night + 370 * 60_000})
        body = self.body(datetime(2026, 11, 6, 15))
        self.assertEqual(body["sleep"], {"day": "2026-11-06", "minutes": 404, "nap": 34,
                                         "start": night, "end": night + 370 * 60_000})
        self.assertEqual(body["recent"]["asleep"][-1], 404)  # the day's bar is still both

    def test_before_tonights_sleep_lands_the_night_before_shows(self):
        self.put("xrnfit-watch", {"id": "z", "kind": "sleep", "start": ms(2026, 11, 4, 23), "end": ms(2026, 11, 5, 6)},
                 {"id": "r", "kind": "resting_heart_rate", "start": ms(2026, 11, 2, 6), "value": 57})
        body = self.body()
        self.assertEqual((body["sleep"]["day"], body["steps"]), ("2026-11-05", None))
        self.assertEqual(body["resting"], {"day": "2026-11-02", "bpm": 57})  # the newest, however old

    def test_after_midnight_the_card_is_still_the_pages_day(self):
        # At 01:30 the page is still the 6th, so the card is the 6th's calendar day; the 7th's first
        # steps wait for the morning, when the page turns over.
        self.put("xrnfit-watch",
                 {"id": "a", "kind": "steps", "start": ms(2026, 11, 6, 20), "end": ms(2026, 11, 6, 21), "value": 9000},
                 {"id": "b", "kind": "steps", "start": ms(2026, 11, 7, 0, 30), "end": ms(2026, 11, 7, 1), "value": 40})
        make_loops(self.home, [habit("a", "Gym")], [])
        self.assertEqual(self.body(datetime(2026, 11, 7, 1, 30))["steps"], 9000)
        self.assertEqual(self.body(datetime(2026, 11, 7, 8))["steps"], 40)

    def test_a_weight_change_is_against_the_weighing_nearest_a_week_back(self):
        self.put("xrnfit-scale",
                 {"id": "a", "kind": "weight", "start": ms(2026, 10, 20, 7), "value": 75},  # 17 days: too far
                 {"id": "b", "kind": "weight", "start": ms(2026, 10, 28, 7), "value": 73.4},  # 9 days
                 {"id": "c", "kind": "weight", "start": ms(2026, 10, 31, 7), "value": 73.2},  # 6 days: nearest 7
                 {"id": "d", "kind": "weight", "start": ms(2026, 11, 4, 7), "value": 72.9},  # 2 days: too near
                 {"id": "e", "kind": "weight", "start": ms(2026, 11, 6, 7), "value": 72.95})
        weight = self.body()["weight"]
        self.assertEqual((weight["change"], weight["since"]), (-0.2, ms(2026, 10, 31, 7)))

    def test_no_weighing_a_week_back_is_no_change(self):
        self.put("xrnfit-scale", {"id": "a", "kind": "weight", "start": ms(2026, 10, 1, 7), "value": 75},
                 {"id": "b", "kind": "weight", "start": ms(2026, 11, 6, 7), "value": 72})
        self.assertEqual(self.body()["weight"], {"at": ms(2026, 11, 6, 7), "kg": 72, "change": None, "since": None})


if __name__ == "__main__":
    unittest.main()
