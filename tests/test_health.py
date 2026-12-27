"""Health records: what's taken, how a resend and a delete land, and how days add up. All data is made up."""
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock
from datetime import date

from support import USER, ms

from hublib import daybook, health
from hublib.health import BadHealth
from hublib.log import HubLog

NOW = ms(2026, 3, 10, 14)
MINUTE = 60_000
# The phone's step counter as xrnfit named it before it said "phone": Health Connect's package for
# it, with a part that changed with each update, cut to 60 characters (made up here).
OLD_PHONE = "com.android.healthconnect.phone.j0a1b2c3d4e5f6a7b8c9d0e1f2a3"


def steps(rid, start, end, value, kind="steps"):
    """A steps record, or with [kind] another amount over a stretch: distance or active energy."""
    return {"id": rid, "kind": kind, "start": start, "end": end, "value": value}


def minutes(prefix, first, count, each, kind="steps"):
    """[count] one-minute records from [first], [each] in every one, as xrnfit sends the watch's."""
    return [steps(f"{prefix}{i}", first + i * MINUTE, first + (i + 1) * MINUTE, each, kind) for i in range(count)]


def beats(rid, *samples):
    return {"id": rid, "kind": "heart_rate", "samples": [list(s) for s in samples]}


def sleep(rid, start, end, *stages):
    rec = {"id": rid, "kind": "sleep", "start": start, "end": end}
    if stages:
        rec["stages"] = [list(s) for s in stages]
    return rec


def run(rid, kind, *samples):
    """An SpO2 or stress record: a run of samples, sent as heart rate is."""
    return {"id": rid, "kind": kind, "samples": [list(s) for s in samples]}


def weight(rid, at, kg, impedance=None):
    rec = {"id": rid, "kind": "weight", "start": at, "value": kg}
    if impedance is not None:
        rec["impedance"] = impedance
    return rec


class Store(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="xrnhub-health-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.log = HubLog(self.folder)

    def put(self, source="gadgetbridge", upsert=None, delete=None):
        doc = {"source": source}
        if upsert is not None:
            doc["upsert"] = upsert
        if delete is not None:
            doc["delete"] = delete
        return health.write(self.log, USER, doc, now_ms=NOW)

    @property
    def db(self):
        return self.log.db(USER)

    def rows(self, kind=None):
        sql = "SELECT source, rid, kind, start, value FROM health"
        found = self.db.execute(sql + (" WHERE kind = ?" if kind else "") + " ORDER BY start", (kind,) if kind else ())
        return found.fetchall()

    def day(self, date):
        return health.days(self.db, date, date).get(date)


class DeletingOne(Store):
    """One record taken back by hand: a guest's weighing the scale saved as the owner's (xrnfit)."""

    def setUp(self):
        super().setUp()
        self.put("xrnfit-scale", [weight("scale-1", ms(2026, 3, 9, 7), 78.4), weight("scale-2", ms(2026, 3, 10, 7), 61.0)])
        self.put("import-renpho", [weight("r1", ms(2026, 3, 10, 7), 61.0)])

    def gone(self, doc):
        return health.delete_one(self.log, USER, doc)

    def test_by_its_source_and_time_only_that_one_goes(self):
        self.assertEqual(self.gone({"source": "xrnfit-scale", "kind": "weight", "at": ms(2026, 3, 10, 7)}), 1)
        self.assertEqual([(s, r) for s, r, *_ in self.rows("weight")], [("xrnfit-scale", "scale-1"), ("import-renpho", "r1")])
        self.assertEqual(self.day("2026-03-10")["weightKg"], 61.0, "the other source's weighing stays")

    def test_by_its_id(self):
        self.assertEqual(self.gone({"source": "import-renpho", "id": "r1"}), 1)
        self.assertEqual(len(self.rows("weight")), 2)

    def test_one_already_gone_deletes_nothing_and_is_no_error(self):
        self.assertEqual(self.gone({"source": "xrnfit-scale", "id": "scale-9"}), 0)
        self.assertEqual(self.gone({"source": "xrnfit-scale", "kind": "weight", "at": ms(2026, 3, 8, 7)}), 0)
        self.assertEqual(self.gone({"source": "xrnfit-scale", "kind": "steps", "at": ms(2026, 3, 9, 7)}), 0)
        self.assertEqual(len(self.rows("weight")), 3)

    def test_a_heart_rate_record_goes_with_all_its_samples(self):
        self.put("xrnfit-watch", [beats("hr1", (ms(2026, 3, 10, 8), 70), (ms(2026, 3, 10, 9), 72))])
        self.assertEqual(self.gone({"source": "xrnfit-watch", "kind": "heart_rate", "at": ms(2026, 3, 10, 9)}), 1)
        self.assertEqual(self.rows("heart_rate"), [])

    def test_a_bad_ask_deletes_nothing(self):
        for doc in (None, [], {}, {"id": "scale-1"}, {"source": "Bad Source", "id": "scale-1"},
                    {"source": "xrnfit-scale"}, {"source": "xrnfit-scale", "id": "a b"},
                    {"source": "xrnfit-scale", "kind": "weight"}, {"source": "xrnfit-scale", "kind": "mood", "at": 1},
                    {"source": "xrnfit-scale", "kind": "weight", "at": "yesterday"},
                    {"source": "xrnfit-scale", "kind": "weight", "at": True},
                    {"source": "xrnfit-scale", "id": "scale-1", "kind": "weight", "at": ms(2026, 3, 9, 7)}):
            with self.assertRaises(BadHealth, msg=repr(doc)):
                self.gone(doc)
        self.assertEqual(len(self.rows("weight")), 3)


class Taking(Store):
    def test_every_kind_is_kept_and_counted_as_records(self):
        got = self.put(upsert=[
            steps("s1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 1200),
            beats("h1", (ms(2026, 3, 10, 9), 70), (ms(2026, 3, 10, 9, 1), 72), (ms(2026, 3, 10, 9, 2), 75)),
            {"id": "r1", "kind": "resting_heart_rate", "start": ms(2026, 3, 10, 8), "value": 56},
            sleep("z1", ms(2026, 3, 9, 23), ms(2026, 3, 10, 7)),
            weight("w1", ms(2026, 3, 10, 7, 5), 72.35, impedance=512),
        ])
        self.assertEqual(got, (5, 0))
        self.assertEqual(len(self.rows("heart_rate")), 3)  # a sample a row
        self.assertEqual(health.held(self.db), {"steps": 1, "heartRate": 3, "sleep": 1, "weight": 1, "spo2": 0,
                                                "stress": 0, "distance": 0, "activeEnergy": 0,
                                                "first": "2026-03-10", "last": "2026-03-10"})

    def test_distance_and_active_energy_are_amounts_over_a_stretch_like_steps(self):
        # The shape xrnfit sends from the watch's minutes: metres walked and kcal burnt moving.
        self.put("xrnfit-watch", upsert=[
            steps("d1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 1), 81.5, kind="distance"),
            steps("d2", ms(2026, 3, 10, 9, 1), ms(2026, 3, 10, 9, 2), 76, kind="distance"),
            steps("e1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 1), 4.6, kind="active_energy"),
        ])
        self.assertEqual([r[3:] for r in self.rows("distance")],
                         [(ms(2026, 3, 10, 9), 81.5), (ms(2026, 3, 10, 9, 1), 76.0)])
        self.put("xrnfit-watch", upsert=[steps("d1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 1), 90, kind="distance")])
        day = health.days(self.db, "2026-03-10", "2026-03-10")["2026-03-10"]
        self.assertEqual((day["distance"], day["activeEnergy"], day["steps"]), (166, 5, None))
        held = health.held(self.db)
        self.assertEqual((held["distance"], held["activeEnergy"]), (2, 1))

    def test_steps_come_in_buckets_counted_from_midnight(self):
        # What xrnfit's Day bars and active minutes ask for: the watch's minutes, by the minute or
        # the half hour.
        self.put("xrnfit-watch", upsert=[
            steps("m1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 1), 40),
            steps("m2", ms(2026, 3, 10, 9, 1), ms(2026, 3, 10, 9, 2), 60),
            steps("m3", ms(2026, 3, 10, 9, 31), ms(2026, 3, 10, 9, 32), 10),
        ])
        self.assertEqual(health.step_buckets(self.db, "2026-03-10", "2026-03-10", 30),
                         [(ms(2026, 3, 10, 9), 100), (ms(2026, 3, 10, 9, 30), 10)])
        self.assertEqual(health.step_buckets(self.db, "2026-03-10", "2026-03-10", 1),
                         [(ms(2026, 3, 10, 9), 40), (ms(2026, 3, 10, 9, 1), 60), (ms(2026, 3, 10, 9, 31), 10)])
        self.assertEqual(health.step_buckets(self.db, "2026-03-10", "2026-03-10", 1440), [(ms(2026, 3, 10), 110)])
        self.assertEqual(health.step_buckets(self.db, "2026-03-11", "2026-03-11", 30), [])

    def test_a_long_steps_record_is_shared_over_the_buckets_it_covers(self):
        # Google Fit's export has hours: all 600 in the hour's first minute would be a sprint.
        self.put("import-googlefit", upsert=[steps("h", ms(2026, 3, 10, 10), ms(2026, 3, 10, 11), 600)])
        self.assertEqual(health.step_buckets(self.db, "2026-03-10", "2026-03-10", 30),
                         [(ms(2026, 3, 10, 10), 300), (ms(2026, 3, 10, 10, 30), 300)])
        self.assertEqual(len(health.step_buckets(self.db, "2026-03-10", "2026-03-10", 1)), 60)

    def test_a_days_buckets_add_up_to_its_total(self):
        self.put("import-googlefit", upsert=[steps("h", ms(2026, 3, 10, 10), ms(2026, 3, 10, 11), 100)])
        thirds = health.step_buckets(self.db, "2026-03-10", "2026-03-10", 20)
        self.assertEqual([n for _, n in thirds], [33, 34, 33])
        self.assertEqual(sum(n for _, n in thirds), health.days(self.db, "2026-03-10", "2026-03-10")["2026-03-10"]["steps"])

    def test_buckets_take_the_source_that_counts_each_day(self):
        # Another app's steps don't add to the watch's day; on a day without the watch they count.
        self.put("some-app", upsert=[
            steps("a1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 1), 70),
            steps("a2", ms(2026, 3, 11, 9), ms(2026, 3, 11, 9, 1), 80),
        ])
        self.put("xrnfit-watch", upsert=[steps("w1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 1), 50)])
        self.assertEqual(health.step_buckets(self.db, "2026-03-10", "2026-03-11", 60),
                         [(ms(2026, 3, 10, 9), 50), (ms(2026, 3, 11, 9), 80)])

    def test_a_days_distance_comes_from_one_source_as_its_steps_do(self):
        # The watch and an export both count metres; adding them would walk the day twice.
        at = ms(2026, 3, 10, 9)
        self.put("import-googlefit", upsert=[steps("g", at, at + 3_600_000, 4000, kind="distance")])
        self.put("xrnfit-watch", upsert=[steps("w", at, at + 3_600_000, 3500, kind="distance")])
        self.assertEqual(health.days(self.db, "2026-03-10", "2026-03-10")["2026-03-10"]["distance"], 3500)

    def test_spo2_and_stress_are_runs_of_samples_kept_a_row_each(self):
        # The shape xrnfit sends: heart rate's, with a percentage or the watch's stress score.
        got = self.put("xrnfit-watch", upsert=[
            run("o1", "spo2", (ms(2026, 3, 10, 3), 96), (ms(2026, 3, 10, 4), 94.5)),
            run("t1", "stress", (ms(2026, 3, 10, 9), 31), (ms(2026, 3, 10, 9, 5), 44), (ms(2026, 3, 10, 9, 10), 12)),
        ])
        self.assertEqual(got, (2, 0))
        self.assertEqual([r[3:] for r in self.rows("spo2")], [(ms(2026, 3, 10, 3), 96.0), (ms(2026, 3, 10, 4), 94.5)])
        self.assertEqual(len(self.rows("stress")), 3)
        held = health.held(self.db)
        self.assertEqual((held["spo2"], held["stress"]), (2, 3))
        self.put("xrnfit-watch", upsert=[run("t1", "stress", (ms(2026, 3, 10, 9), 20))])  # a resend replaces
        self.assertEqual([r[3:] for r in self.rows("stress")], [(ms(2026, 3, 10, 9), 20.0)])
        self.assertEqual(self.put("xrnfit-watch", delete=["o1"]), (0, 1))
        self.assertEqual(self.rows("spo2"), [])

    def test_a_resend_replaces_the_record_whole(self):
        self.put(upsert=[beats("h1", (ms(2026, 3, 10, 9), 70), (ms(2026, 3, 10, 9, 1), 72))])
        self.put(upsert=[beats("h1", (ms(2026, 3, 10, 9, 5), 80))])
        self.assertEqual([r[3:] for r in self.rows()], [(ms(2026, 3, 10, 9, 5), 80.0)])
        self.put(upsert=[steps("s1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 10)] * 2)
        self.assertEqual(len(self.rows("steps")), 1)

    def test_the_same_id_from_another_source_is_another_record(self):
        self.put(upsert=[steps("s1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 10)])
        self.put("import-mifitness", upsert=[steps("s1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 20)])
        self.assertEqual(len(self.rows("steps")), 2)

    def test_a_delete_takes_every_row_of_its_record(self):
        self.put(upsert=[beats("h1", (ms(2026, 3, 10, 9), 70), (ms(2026, 3, 10, 9, 1), 72)),
                         weight("w1", ms(2026, 3, 10, 7), 70)])
        self.assertEqual(self.put(delete=["h1", "nothing-here"]), (0, 1))
        self.assertEqual([r[2] for r in self.rows()], ["weight"])
        self.assertEqual(self.put("someone-else", delete=["w1"]), (0, 0))  # only its own source's
        self.assertEqual(len(self.rows()), 1)

    def test_an_id_both_sent_and_deleted_ends_up_gone(self):
        self.assertEqual(self.put(upsert=[weight("w1", ms(2026, 3, 10, 7), 70)], delete=["w1"]), (1, 1))
        self.assertEqual(self.rows(), [])

    def test_the_store_survives_pruning(self):
        self.put(upsert=[weight("w1", ms(2001, 1, 1, 7), 70)])
        self.log.prune(USER)
        self.assertEqual(len(self.rows()), 1)

    def test_each_reading_says_when_it_came(self):
        self.put(upsert=[weight("w1", ms(2026, 3, 10, 7), 70)])
        self.assertEqual(health.size(self.db), (1, NOW))
        self.assertEqual(health.received_by_day(self.db, NOW - 1), {NOW: 1})
        self.assertEqual(health.received_by_day(self.db, NOW + 1), {})

    def test_what_the_records_take_on_disk(self):
        empty = health.stored_bytes(self.db)  # a page for the table and each index
        self.put(upsert=[beats("h", *[(ms(2026, 3, 10, 9) + i * 60_000, 70) for i in range(500)])])
        self.assertGreater(health.stored_bytes(self.db), empty + 8192)

        class NoDbstat:  # SQLite built without it
            def execute(self, *_):
                raise sqlite3.OperationalError("no such table: dbstat")

        self.assertIsNone(health.stored_bytes(NoDbstat()))


class Checking(Store):
    def assertRefused(self, doc, message=None):
        with self.assertRaises(BadHealth) as caught:
            health.write(self.log, USER, doc, now_ms=NOW)
        if message:
            self.assertIn(message, str(caught.exception))

    def test_bad_records_are_refused(self):
        at = ms(2026, 3, 10, 9)
        good = {"steps": steps("s", at, at + 60_000, 5), "beats": beats("h", (at, 70)),
                "sleep": sleep("z", at, at + 3_600_000), "weight": weight("w", at, 70),
                "spo2": run("o", "spo2", (at, 50), (at + 1, 100)), "stress": run("t", "stress", (at, 1), (at + 1, 100)),
                "distance": steps("d", at, at + 60_000, 0, kind="distance"),
                "energy": steps("e", at, at + health.DAY_MS, 10_000, kind="active_energy")}
        for name, bad in [
            ("steps", {"value": 100_001}), ("steps", {"value": -1}), ("steps", {"value": True}),
            ("steps", {"value": float("inf")}), ("steps", {"value": float("nan")}), ("steps", {"value": "5"}),
            ("steps", {"end": at}), ("steps", {"end": at + health.DAY_MS + 1}), ("steps", {"start": 1.5e12}),
            ("steps", {"start": health.EARLIEST_MS - 1}), ("steps", {"end": NOW + health.DAY_MS + 1}),
            ("steps", {"id": ""}), ("steps", {"id": "a/b"}), ("steps", {"id": "x" * 101}), ("steps", {"kind": "mood"}),
            ("beats", {"samples": []}), ("beats", {"samples": [[at, 300]]}), ("beats", {"samples": [[at, 19]]}),
            ("beats", {"samples": [[at]]}), ("beats", {"samples": [[True, 70]]}),
            ("beats", {"samples": [[at, 70]] * (health.MAX_SAMPLES + 1)}),
            ("sleep", {"end": at + health.DAY_MS + 1}), ("sleep", {"stages": [[at, at + 60_000, "dreaming"]]}),
            ("sleep", {"stages": [[at - 1, at + 60_000, "deep"]]}), ("sleep", {"stages": [[at + 60_000, at + 60_000, "deep"]]}),
            ("sleep", {"stages": [[at, at + 1, "deep"]] * (health.MAX_STAGES + 1)}), ("sleep", {"stages": "deep"}),
            ("weight", {"value": 1.9}), ("weight", {"value": 301}), ("weight", {"impedance": 5001}),
            ("weight", {"impedance": float("nan")}), ("weight", {"impedance": -1}),
            ("weight", {"body": {}}), ("weight", {"body": [13.6]}), ("weight", {"body": {"fat": 76}}),
            ("weight", {"body": {"fat": True}}), ("weight", {"body": {"mood": 3}}), ("weight", {"body": {"bmr": float("inf")}}),
            ("spo2", {"samples": [[at, 49]]}), ("spo2", {"samples": [[at, 101]]}), ("spo2", {"samples": [[at, "96"]]}),
            ("spo2", {"samples": []}), ("spo2", {"samples": [[at, 96]] * (health.MAX_SAMPLES + 1)}),
            ("spo2", {"samples": [[1.5e12, 96]]}), ("stress", {"samples": [[at, 0]]}),
            ("stress", {"samples": [[at, 101]]}), ("stress", {"samples": [[at, True]]}), ("stress", {"samples": [[at]]}),
            ("distance", {"value": 200_001}), ("distance", {"value": -1}), ("distance", {"value": "80"}),
            ("distance", {"end": at}), ("distance", {"end": at + health.DAY_MS + 1}),
            ("energy", {"value": 10_001}), ("energy", {"value": float("nan")}), ("energy", {"start": None}),
        ]:
            with self.subTest(name=name, bad=bad):
                self.assertRefused({"source": "gadgetbridge", "upsert": [{**good[name], **bad}]})
        for name in good:  # and each is fine as it was
            health.write(self.log, USER, {"source": "gadgetbridge", "upsert": [good[name]]}, now_ms=NOW)

    def test_a_weighing_keeps_the_scale_apps_own_figures(self):
        body = {"fat": 21.4, "musclePercent": 74.5, "waterPercent": 55.1, "visceral": 9, "bmr": 1712, "metabolicAge": 34}
        rec = {**weight("r1", ms(2026, 3, 10, 7, 5), 79.15), "body": body}
        health.write(self.log, USER, {"source": "import-renpho", "upsert": [rec]}, now_ms=NOW)
        found = health.weighings(self.log.db(USER), "2026-03-10", "2026-03-10")
        self.assertEqual(found, [(ms(2026, 3, 10, 7, 5), 79.15, None, "import-renpho", body, "r1")])

    def test_bad_batches_are_refused(self):
        one = [weight("w", ms(2026, 3, 10, 7), 70)]
        for doc in ([1], "x", {"upsert": one}, {"source": "Gadgetbridge", "upsert": one},
                    {"source": "a" * 61, "upsert": one}, {"source": "gadgetbridge"},
                    {"source": "gadgetbridge", "upsert": [], "delete": []},
                    {"source": "gadgetbridge", "upsert": {"w": one[0]}},
                    {"source": "gadgetbridge", "delete": [5]},
                    {"source": "gadgetbridge", "upsert": one * (health.MAX_RECORDS + 1)},
                    {"source": "gadgetbridge", "delete": ["w"] * (health.MAX_RECORDS + 1)}):
            with self.subTest(doc=str(doc)[:80]):
                self.assertRefused(doc)

    def test_a_bad_sample_says_what_it_is(self):
        at = ms(2026, 3, 10, 9)
        self.assertRefused({"source": "xrnfit-watch", "upsert": [run("o", "spo2", (at, 40))]}, "bad percent for spo2")
        self.assertRefused({"source": "xrnfit-watch", "upsert": [run("t", "stress", (at, 0))]}, "bad level for stress")
        self.assertRefused({"source": "xrnfit-watch", "upsert": [beats("h", (at, 300))]}, "bad bpm for heart_rate")

    def test_one_bad_record_refuses_the_whole_batch(self):
        at = ms(2026, 3, 10, 9)
        self.assertRefused({"source": "gadgetbridge",
                            "upsert": [weight("w", at, 70), weight("w2", at, 999)]}, "bad value for weight")
        self.assertEqual(self.rows(), [])

    def test_a_reading_a_day_ahead_is_taken_but_not_further(self):
        # A phone whose clock runs a little fast still lands; a year 2100 reading doesn't.
        self.put(upsert=[weight("w", NOW + health.DAY_MS - 1, 70)])
        self.assertRefused({"source": "gadgetbridge", "upsert": [weight("w", NOW + health.DAY_MS + 1, 70)]})

    def test_the_real_clock_is_used_when_none_is_given(self):
        recent = int(time.time() * 1000) - 60_000
        self.assertEqual(health.write(self.log, USER, {"source": "gadgetbridge", "upsert": [weight("w", recent, 70)]}),
                         (1, 0))


class Days(Store):
    def test_a_sleep_is_the_day_it_ends_on(self):
        self.put(upsert=[sleep("z", ms(2026, 3, 9, 23), ms(2026, 3, 10, 7))])
        self.assertIsNone(self.day("2026-03-09"))
        night = self.day("2026-03-10")["sleep"]
        self.assertEqual((night["minutes"], night["asleep"], night["start"], night["end"]),
                         (480, 480, ms(2026, 3, 9, 23), ms(2026, 3, 10, 7)))

    def test_a_sleeps_stages_add_up_and_awake_isnt_asleep(self):
        t = ms(2026, 3, 9, 23)
        m = 60_000
        self.put(upsert=[sleep("z", t, t + 300 * m, (t, t + 100 * m, "light"), (t + 100 * m, t + 160 * m, "deep"),
                               (t + 160 * m, t + 180 * m, "awake"), (t + 180 * m, t + 270 * m, "rem"),
                               (t + 270 * m, t + 300 * m, "asleep"))])
        night = self.day("2026-03-10")["sleep"]
        self.assertEqual({k: night[k] for k in ("minutes", "light", "deep", "awake", "rem", "asleep")},
                         {"minutes": 280, "light": 100, "deep": 60, "awake": 20, "rem": 90, "asleep": 30})

    def test_a_nap_and_the_night_make_the_days_sleep_at_the_nights_times(self):
        # Bedtime to waking from the night, not to the end of the afternoon's nap (it read 23:00 to 14:30).
        self.put(upsert=[sleep("night", ms(2026, 3, 9, 23), ms(2026, 3, 10, 6)),
                         sleep("nap", ms(2026, 3, 10, 14), ms(2026, 3, 10, 14, 30))])
        day = self.day("2026-03-10")["sleep"]
        self.assertEqual((day["minutes"], day["start"], day["end"]), (450, ms(2026, 3, 9, 23), ms(2026, 3, 10, 6)))
        # A shorter sleep before the night, and the night after it: the night's times all the same.
        self.put(upsert=[sleep("doze", ms(2026, 3, 11, 0, 30), ms(2026, 3, 11, 1, 15)),
                         sleep("late", ms(2026, 3, 11, 2), ms(2026, 3, 11, 9))])
        day = self.day("2026-03-11")["sleep"]
        self.assertEqual((day["minutes"], day["start"], day["end"]), (465, ms(2026, 3, 11, 2), ms(2026, 3, 11, 9)))

    def test_steps_count_on_the_day_they_start_on_this_machines_clock(self):
        self.put(upsert=[steps("late", ms(2026, 3, 9, 23, 30), ms(2026, 3, 9, 23, 59), 300),
                         steps("early", ms(2026, 3, 10, 0, 30), ms(2026, 3, 10, 1), 40),
                         steps("more", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 2.5)])
        self.assertEqual(self.day("2026-03-09")["steps"], 300)
        self.assertEqual(self.day("2026-03-10")["steps"], 42)

    def test_one_source_counts_each_day(self):
        # The watch and the Mi Fitness export both have the 10th: the watch's counts, not both.
        self.put("import-mifitness", upsert=[steps("a", ms(2026, 3, 9, 9), ms(2026, 3, 9, 10), 5000),
                                             steps("b", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 7000)])
        self.put(upsert=[steps("c", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 6000)])
        self.put("some-app", upsert=[steps("d", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 9000)])
        days = health.days(self.db, "2026-03-09", "2026-03-10")
        self.assertEqual((days["2026-03-09"]["steps"], days["2026-03-10"]["steps"]), (5000, 6000))

    def test_the_priority_runs_the_listed_sources_then_the_rest_by_name(self):
        order = sorted(["zeta", "import-googlefit", "alpha", "gadgetbridge", "import-renpho", "xrnfit-scale", "phone",
                        "import-mifitness", "xrnfit-watch", OLD_PHONE], key=health.rank)
        self.assertEqual(order, ["xrnfit-watch", "gadgetbridge", "xrnfit-scale", "import-mifitness", "import-renpho",
                                 "import-googlefit", OLD_PHONE, "phone", "alpha", "zeta"])

    def test_on_the_day_xrnfit_took_over_from_gadgetbridge_its_watch_data_counts(self):
        # Both sent the watch's file for that day: xrnfit's has the whole day, Gadgetbridge's stops early.
        self.put(upsert=[steps("gb", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 4000)])
        self.put("xrnfit-watch", upsert=[steps("xw", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 4000),
                                         steps("xw2", ms(2026, 3, 10, 18), ms(2026, 3, 10, 19), 2500)])
        self.assertEqual(health.days(self.db, "2026-03-10", "2026-03-10")["2026-03-10"]["steps"], 6500)

    def test_heart_rate_by_day_from_one_source(self):
        self.put(upsert=[beats("h", (ms(2026, 3, 10, 9), 60), (ms(2026, 3, 10, 10), 71), (ms(2026, 3, 10, 11), 150)),
                         {"id": "r", "kind": "resting_heart_rate", "start": ms(2026, 3, 10, 8), "value": 57},
                         {"id": "r2", "kind": "resting_heart_rate", "start": ms(2026, 3, 10, 20), "value": 55}])
        self.put("import-mifitness", upsert=[beats("x", (ms(2026, 3, 10, 9), 200))])
        self.assertEqual(self.day("2026-03-10")["heartRate"], {"min": 60, "avg": 94, "max": 150, "resting": 55})
        self.assertEqual(health.heart_rate(self.db, "2026-03-10", "2026-03-10"),
                         [(ms(2026, 3, 10, 9), 60), (ms(2026, 3, 10, 10), 71), (ms(2026, 3, 10, 11), 150)])
        self.assertEqual(health.latest_resting(self.db), 55)

    def test_spo2_and_stress_by_day_from_one_source(self):
        self.put("xrnfit-watch", upsert=[run("o", "spo2", (ms(2026, 3, 10, 2), 93), (ms(2026, 3, 10, 3), 98)),
                                         run("t", "stress", (ms(2026, 3, 10, 9), 20), (ms(2026, 3, 10, 13), 61),
                                             (ms(2026, 3, 9, 13), 5))])
        self.put("some-app", upsert=[run("o", "spo2", (ms(2026, 3, 10, 2), 50)), run("t", "stress", (ms(2026, 3, 11, 9), 80))])
        days = health.days(self.db, "2026-03-09", "2026-03-11")
        self.assertEqual(days["2026-03-10"]["spo2"], {"min": 93, "avg": 96, "max": 98})  # the watch's, not the app's too
        self.assertEqual(days["2026-03-10"]["stress"], {"min": 20, "avg": 40, "max": 61})
        self.assertEqual(days["2026-03-09"]["stress"], {"min": 5, "avg": 5, "max": 5})
        self.assertEqual((days["2026-03-09"]["spo2"], days["2026-03-11"]["stress"]["avg"]), (None, 80))

    def test_a_resting_rate_alone_still_makes_a_heart_rate(self):
        self.put(upsert=[{"id": "r", "kind": "resting_heart_rate", "start": ms(2026, 3, 10, 8), "value": 57}])
        self.assertEqual(self.day("2026-03-10")["heartRate"], {"min": None, "avg": None, "max": None, "resting": 57})

    def test_every_weighing_is_listed_and_a_days_weight_is_its_last(self):
        self.put("import-renpho", upsert=[weight("a", ms(2026, 3, 10, 7), 72.4)])
        self.put("xrnfit-scale", upsert=[weight("b", ms(2026, 3, 10, 21), 72.9, impedance=480)])
        self.assertEqual(self.day("2026-03-10")["weightKg"], 72.9)
        self.assertEqual(health.weighings(self.db, "2026-03-10", "2026-03-10"),
                         [(ms(2026, 3, 10, 7), 72.4, None, "import-renpho", None, "a"),
                          (ms(2026, 3, 10, 21), 72.9, 480, "xrnfit-scale", None, "b")])

    def test_nothing_held_reads_as_nothing(self):
        self.assertEqual(health.days(self.db, "2026-03-01", "2026-03-10"), {})
        self.assertIsNone(health.latest(self.db, "weight"))
        self.assertIsNone(health.latest_resting(self.db))
        self.assertEqual(health.held(self.db)["first"], None)


class Carried(Store):
    """Steps on a day the watch or the phone counts. The watch isn't worn every day, and where both
    count they never agree, so each quarter hour is whichever counted more."""

    def buckets(self, every):
        return health.step_buckets(self.db, "2026-03-10", "2026-03-10", every)

    def test_a_day_with_only_the_phones_steps_counts_them(self):
        self.put("phone", upsert=[steps("p1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 10), 800),
                                  steps("p2", ms(2026, 3, 10, 17), ms(2026, 3, 10, 17, 5), 300)])
        self.assertEqual(self.day("2026-03-10")["steps"], 1100)
        self.assertEqual(self.buckets(60), [(ms(2026, 3, 10, 9), 800), (ms(2026, 3, 10, 17), 300)])

    def test_a_day_with_only_the_watchs_steps_counts_them(self):
        self.put("xrnfit-watch", upsert=minutes("w", ms(2026, 3, 10, 9), 30, 40))
        self.assertEqual(self.day("2026-03-10")["steps"], 1200)
        self.assertEqual(self.buckets(15), [(ms(2026, 3, 10, 9), 600), (ms(2026, 3, 10, 9, 15), 600)])

    def test_each_quarter_hour_counts_whichever_counted_more(self):
        # 9:00 to 9:15 the watch has 300 and the phone 250; 9:15 to 9:30 the watch 150 and the phone
        # 400; 9:30 to 9:45 the watch was off and the phone has 200. Both counted the same walking
        # while the watch was on: the watch's 300, the phone's 400 and 200, not the 1,300 they add up to.
        self.put("xrnfit-watch", upsert=minutes("a", ms(2026, 3, 10, 9), 15, 20) + minutes("b", ms(2026, 3, 10, 9, 15), 15, 10))
        self.put("phone", upsert=[steps("p1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 10), 250),
                                  steps("p2", ms(2026, 3, 10, 9, 15), ms(2026, 3, 10, 9, 25), 400),
                                  steps("p3", ms(2026, 3, 10, 9, 30), ms(2026, 3, 10, 9, 40), 200)])
        self.assertEqual(self.day("2026-03-10")["steps"], 900)  # the watch first: 650, its 450 and the phone's 200
        self.assertEqual(self.buckets(15), [(ms(2026, 3, 10, 9), 300), (ms(2026, 3, 10, 9, 15), 400),
                                            (ms(2026, 3, 10, 9, 30), 200)])
        by_minute = self.buckets(1)  # the watch's minutes, then the phone's ten and ten shared out
        self.assertEqual(by_minute, [(ms(2026, 3, 10, 9, m), 20) for m in range(15)]
                         + [(ms(2026, 3, 10, 9, m), 40) for m in range(15, 25)]
                         + [(ms(2026, 3, 10, 9, m), 20) for m in range(30, 40)])
        self.assertEqual(daybook.body_view(self.db, date(2026, 3, 10))["steps"], 900)  # Today's health card

    def test_a_quarter_hour_the_watch_has_nothing_in_is_the_phones(self):
        # A record of none from the watch is a gap all the same.
        self.put("xrnfit-watch", upsert=[steps("w0", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 1), 0, kind="distance")])
        self.put("phone", upsert=[steps("p", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 5), 300, kind="distance")])
        self.assertEqual(self.day("2026-03-10")["distance"], 300)  # the old rule: the watch's 0

    def test_the_phone_fills_the_hours_the_watch_was_off(self):
        # The watch worn from 9:00 to 11:00, the phone carried from 8:00 to 20:00: the day is the
        # phone's hours either side and the watch's two, where it counted more.
        self.put("phone", upsert=[steps(f"p{h}", ms(2026, 3, 10, h), ms(2026, 3, 10, h + 1), 1000) for h in range(8, 20)])
        self.put("xrnfit-watch", upsert=minutes("w", ms(2026, 3, 10, 9), 120, 20))
        self.assertEqual(self.day("2026-03-10")["steps"], 12_400)  # the old rule: the watch's 2,400
        self.assertEqual(self.buckets(60), [(ms(2026, 3, 10, h), 1200 if h in (9, 10) else 1000) for h in range(8, 20)])
        self.assertEqual(daybook.body_view(self.db, date(2026, 3, 10))["steps"], 12_400)  # Today's health card

    def test_the_phone_under_its_old_name_is_the_phone_and_a_record_sent_twice_counts_once(self):
        # The name changed at 12:05, inside a quarter hour: both halves count. And after a start
        # over, xrnfit sends what Health Connect still holds again, under the new name.
        self.put(OLD_PHONE, upsert=[steps("p1", ms(2026, 3, 10, 12), ms(2026, 3, 10, 12, 5), 300)])
        self.put("phone", upsert=[steps("p2", ms(2026, 3, 10, 12, 5), ms(2026, 3, 10, 12, 10), 200),
                                  steps("p1", ms(2026, 3, 10, 12), ms(2026, 3, 10, 12, 5), 300)])
        self.assertEqual(self.day("2026-03-10")["steps"], 500)
        self.put("xrnfit-watch", upsert=minutes("w", ms(2026, 3, 10, 9), 15, 10))
        self.assertEqual(self.day("2026-03-10")["steps"], 650)  # the old rule: the watch's 150
        self.assertEqual(sum(n for _, n in self.buckets(1)), 650)

    def test_an_imported_day_keeps_its_one_source(self):
        # With no watch that day, an old app's export counts alone, as it always has.
        self.put("import-googlefit", upsert=[steps("g", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 600)])
        self.put("phone", upsert=[steps("p", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 30), 900)])
        self.assertEqual(self.day("2026-03-10")["steps"], 600)
        # With the watch, the watch and the phone count, and the export doesn't add to them.
        self.put("xrnfit-watch", upsert=minutes("w", ms(2026, 3, 10, 18), 10, 30))
        self.assertEqual(self.day("2026-03-10")["steps"], 1200)

    def test_distance_and_active_energy_count_as_steps_do(self):
        # The phone writes metres and kcal beside its steps, 1,000 m and 25 kcal a quarter hour. The
        # watch's 1,200 m stand for 9:00 to 9:15, where they're more; its 450 m from 9:15 and its 15
        # kcal are less than the phone's, so the phone's count there.
        at = ms(2026, 3, 10, 9)
        self.put("phone", upsert=[steps("pd", at, at + 3_600_000, 4000, kind="distance"),
                                  steps("pe", at, at + 3_600_000, 100, kind="active_energy")])
        self.put("xrnfit-watch", upsert=minutes("d", at, 15, 80, kind="distance") + minutes("d2", at + 15 * 60_000, 15, 30, kind="distance")
                 + minutes("e", at, 15, 1, kind="active_energy"))
        day = self.day("2026-03-10")
        self.assertEqual((day["distance"], day["activeEnergy"]), (4200, 100))  # the watch first: 3,650 and 90

    def test_a_record_across_a_quarter_hours_edge_is_shared_and_the_buckets_add_up(self):
        # The phone's 100 from 9:10 to 9:20: 50 before 9:15, alone there, so it counts; 50 after,
        # where the watch has 60, so the watch's count.
        self.put("phone", upsert=[steps("p", ms(2026, 3, 10, 9, 10), ms(2026, 3, 10, 9, 20), 100)])
        self.put("xrnfit-watch", upsert=minutes("w", ms(2026, 3, 10, 9, 15), 2, 30))
        by_minute = self.buckets(1)
        self.assertEqual(by_minute, [(ms(2026, 3, 10, 9, m), 10) for m in range(10, 15)]
                         + [(ms(2026, 3, 10, 9, 15), 30), (ms(2026, 3, 10, 9, 16), 30)])
        self.assertEqual(sum(n for _, n in by_minute), self.day("2026-03-10")["steps"])
        self.assertEqual(self.day("2026-03-10")["steps"], 110)


class Indexes(Store):
    """What Today's health card and the Overview read every minute or so goes through an index:
    the table gains a row for every minute of watch data, and the server is an old phone."""

    def test_todays_card_and_the_newest_readings_read_no_whole_table(self):
        # A whole-table count and a sort of every heart-rate sample ran on every /api/today: 43 and
        # 114 ms at a million rows on a laptop, several times that on the phone.
        self.put(upsert=[steps("s", ms(2026, 3, 10, 9), ms(2026, 3, 10, 10), 900),
                         beats("h", (ms(2026, 3, 10, 9), 70), (ms(2026, 3, 10, 9, 1), 72)),
                         sleep("n", ms(2026, 3, 9, 23), ms(2026, 3, 10, 7)),
                         {"id": "r", "kind": "resting_heart_rate", "start": ms(2026, 3, 10, 8), "value": 57},
                         weight("w", ms(2026, 3, 3, 7), 72.4), weight("v", ms(2026, 3, 10, 7), 72.1),
                         run("o", "spo2", (ms(2026, 3, 10, 2), 96)), run("t", "stress", (ms(2026, 3, 10, 9), 20))])
        ran = []
        self.db.set_trace_callback(ran.append)
        try:
            self.assertIsNotNone(daybook.body_view(self.db, date(2026, 3, 10)))
            for kind in ("heart_rate", "spo2", "stress", "weight"):
                self.assertIsNotNone(health.latest(self.db, kind))
            self.assertTrue(health.received_by_day(self.db, NOW - 1))
        finally:
            self.db.set_trace_callback(None)
        reads = [sql for sql in ran if sql.lstrip().upper().startswith("SELECT")]
        self.assertGreater(len(reads), 6)
        for sql in reads:
            plan = [row[3] for row in self.db.execute("EXPLAIN QUERY PLAN " + sql)]
            self.assertFalse([step for step in plan if step.startswith("SCAN")], (sql, plan))
            # A sort is fine over a few days' rows, not over every reading of a kind.
            bounded = any(">" in step for step in plan)
            self.assertFalse([step for step in plan if "TEMP B-TREE" in step and not bounded], (sql, plan))

    def test_a_database_made_before_the_indexes_gets_them(self):
        folder = os.path.join(self.folder, "older")
        os.makedirs(os.path.join(folder, "users", USER))
        old = sqlite3.connect(os.path.join(folder, "users", USER, "hub.sqlite"))
        old.executescript("""
            CREATE TABLE health(
                source TEXT NOT NULL, rid TEXT NOT NULL, kind TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER,
                day TEXT NOT NULL, value REAL NOT NULL, detail TEXT NOT NULL DEFAULT '{}', received INTEGER NOT NULL,
                PRIMARY KEY(source, rid, start));
            CREATE INDEX health_day ON health(kind, day, source);
            INSERT INTO health VALUES('gadgetbridge', 'w', 'weight', 1773086400000, NULL, '2026-03-10', 72.4, '{}', 1);
        """)
        old.close()
        db = HubLog(folder).db(USER)
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'health'")}
        self.assertLessEqual({"health_kind_start", "health_received"}, names)
        self.assertEqual(health.latest(db, "weight")[1], 72.4)
        db.close()



class Exporting(Store):
    """`health export` and the Data page's download: the only copy of the history, written out whole."""

    def setUp(self):
        super().setUp()
        self.sent = {
            "gadgetbridge": [steps("s1", NOW - 10 * MINUTE, NOW - 9 * MINUTE, 120),
                             beats("h1", (NOW - 5 * MINUTE, 61), (NOW - 4 * MINUTE, 64.5)),
                             sleep("n1", NOW - 9 * 3_600_000, NOW - 2 * 3_600_000,
                                   (NOW - 9 * 3_600_000, NOW - 5 * 3_600_000, "light"),
                                   (NOW - 5 * 3_600_000, NOW - 2 * 3_600_000, "deep"))],
            "xrnfit-scale": [{**weight("w1", NOW - 60 * MINUTE, 71.4, impedance=480), "body": {"fat": 18.5}}],
            "phone": [steps("d1", ms(2026, 3, 8, 9), ms(2026, 3, 8, 10), 3000, kind="distance")],
        }
        for source, records in self.sent.items():
            self.put(source, records)

    def text(self, fmt, lo=None, hi=None):
        return "".join(health.export(self.db, fmt, lo, hi, now_ms=NOW))

    def test_json_holds_each_record_as_it_was_sent(self):
        import json

        doc = json.loads(self.text("json"))
        self.assertEqual((doc["from"], doc["to"]), (None, None))
        got = {(r.pop("source"), r["id"]): r for r in doc["records"]}
        sleep_back = got[("gadgetbridge", "n1")]
        self.assertEqual(sleep_back.pop("minutes"), 420)
        self.assertEqual(sleep_back, self.sent["gadgetbridge"][2])
        self.assertEqual(got[("gadgetbridge", "s1")], self.sent["gadgetbridge"][0])
        self.assertEqual(got[("gadgetbridge", "h1")], self.sent["gadgetbridge"][1])
        self.assertEqual(got[("xrnfit-scale", "w1")], self.sent["xrnfit-scale"][0])
        self.assertEqual(got[("phone", "d1")], self.sent["phone"][0])
        self.assertEqual(len(got), 5)

    def test_a_json_copy_posted_back_gives_the_same_rows(self):
        import json

        before = self.db.execute("SELECT * FROM health ORDER BY source, rid, start").fetchall()
        doc = json.loads(self.text("json"))
        self.db.execute("DELETE FROM health")
        self.db.commit()
        by_source = {}
        for record in doc["records"]:
            by_source.setdefault(record.pop("source"), []).append(record)
        for source, records in by_source.items():
            self.put(source, records)
        after = self.db.execute("SELECT * FROM health ORDER BY source, rid, start").fetchall()
        self.assertEqual(after, before)

    def test_csv_has_a_line_a_row_with_exact_times(self):
        import csv
        import io
        from datetime import datetime

        lines = list(csv.reader(io.StringIO(self.text("csv"))))
        self.assertEqual(tuple(lines[0]), health.EXPORT_COLUMNS)
        self.assertEqual(len(lines) - 1, self.db.execute("SELECT COUNT(*) FROM health").fetchone()[0])
        beat = next(line for line in lines if line[1] == "h1" and line[6] == "64.5")
        self.assertEqual(datetime.fromisoformat(beat[4]).timestamp() * 1000, NOW - 4 * MINUTE)
        self.assertEqual((beat[2], beat[5], beat[7]), ("heart_rate", "", ""))
        weighed = next(line for line in lines if line[1] == "w1")
        self.assertEqual(weighed[6], "71.4")
        self.assertIn('"impedance":480', weighed[7])

    def test_a_range_keeps_its_days_only(self):
        import json

        doc = json.loads(self.text("json", "2026-03-08", "2026-03-08"))
        self.assertEqual([r["id"] for r in doc["records"]], ["d1"])
        self.assertEqual((doc["from"], doc["to"]), ("2026-03-08", "2026-03-08"))
        self.assertEqual(json.loads(self.text("json", "2026-03-11"))["records"], [])
        self.assertEqual(len(json.loads(self.text("json", None, "2026-03-09"))["records"]), 1)

    def test_a_long_history_comes_out_whole_across_batches(self):
        import json

        many = [steps(f"m{i}", ms(2026, 3, 1) + i * MINUTE, ms(2026, 3, 1) + (i + 1) * MINUTE, 1)
                for i in range(health.EXPORT_BATCH * 2 + 7)]
        for part in range(0, len(many), health.MAX_RECORDS):
            self.put("xrnfit-watch", many[part:part + health.MAX_RECORDS])
        pieces = list(health.export(self.db, "json", now_ms=NOW))
        self.assertGreater(len(pieces), 3, "written out a batch at a time")
        ids = [r["id"] for r in json.loads("".join(pieces))["records"]]
        self.assertEqual(len(ids), len(many) + 5)
        self.assertEqual(len(set(ids)), len(ids))

    def test_an_empty_store_exports_an_empty_list(self):
        import json

        self.db.execute("DELETE FROM health")
        self.assertEqual(json.loads(self.text("json"))["records"], [])
        self.assertEqual(self.text("csv").splitlines(), [",".join(health.EXPORT_COLUMNS)])

    def test_the_file_is_named_by_its_days(self):
        self.assertEqual(health.export_name("csv", today="2026-12-04"), "health-2026-12-04.csv")
        self.assertEqual(health.export_name("json", "2026-01-01", "2026-06-30", "2026-12-04"),
                         "health-2026-01-01-to-2026-06-30.json")
        self.assertEqual(health.export_name("json", "2026-01-01", None, "2026-12-04"), "health-2026-01-01-to-2026-12-04.json")


class ExportCommand(Store):
    """`xrnhub.py health export` on the server: a file written there, and nothing sent anywhere."""

    def setUp(self):
        super().setUp()
        import bcrypt

        self.put("xrnfit-scale", [weight("w1", NOW, 70.2)])
        self.put("gadgetbridge", [steps("s1", ms(2026, 2, 1, 9), ms(2026, 2, 1, 10), 900)])
        self.users = os.path.join(self.folder, "htpasswd")
        with open(self.users, "w") as f:
            f.write(f"{USER}:{bcrypt.hashpw(b'pw', bcrypt.gensalt(4)).decode()}\n")

    def run_cli(self, *args):
        import subprocess
        import sys

        from support import ROOT

        return subprocess.run([sys.executable, os.path.join(ROOT, "server", "xrnhub.py"), "health", "export",
                               "--data", self.folder, "--users", self.users, *args],
                              cwd=self.folder, capture_output=True, text=True, timeout=30)

    def test_it_writes_a_file_only_the_owner_reads(self):
        import json

        done = self.run_cli("--format", "json")
        self.assertEqual(done.returncode, 0, done.stderr)
        path = os.path.join(self.folder, f"health-{date.today().isoformat()}.json")
        self.assertEqual(sorted(r["id"] for r in json.load(open(path))["records"]), ["s1", "w1"])
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertIn("2 rows", done.stderr)
        self.assertEqual(done.stdout, "")

    def test_a_range_and_csv_to_a_chosen_file(self):
        out = os.path.join(self.folder, "march.csv")
        done = self.run_cli("--from", "2026-03-01", "--to", "2026-03-31", "--format", "csv", "--out", out)
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = open(out).read().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith("xrnfit-scale,w1,weight,2026-03-10,"))

    def test_standard_output_with_a_dash(self):
        done = self.run_cli("--format", "csv", "--out", "-")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(done.stdout.splitlines()), 3)

    def test_bad_input_is_refused_without_a_file(self):
        for args in (("--from", "2026-13-01"), ("--from", "2026-03-02", "--to", "2026-03-01"), ("--user", "nobody")):
            done = self.run_cli(*args)
            self.assertNotEqual(done.returncode, 0, args)
        self.assertFalse([n for n in os.listdir(self.folder) if n.startswith("health-")])


class Goals(Store):
    def test_a_goal_is_kept_and_replaced(self):
        self.assertEqual(health.goals(self.db), {})
        self.assertEqual(health.set_goals(self.log, USER, {"steps": 10000}, now_ms=NOW), {"steps": 10000})
        self.assertEqual(health.set_goals(self.log, USER, {"steps": 8000}, now_ms=NOW + 1), {"steps": 8000})
        self.assertEqual(health.goals(self.db), {"steps": 8000})

    def test_a_bad_goal_keeps_nothing(self):
        for bad in ({"steps": 999}, {"steps": 100_001}, {"steps": 1e4}, {"steps": None}, {"weight": 70}, {}, "steps", None):
            with self.assertRaises(health.BadHealth, msg=repr(bad)):
                health.set_goals(self.log, USER, bad, now_ms=NOW)
        self.assertEqual(health.goals(self.db), {})


class Live(Store):
    """The watch's own count of a day's steps so far, which xrnfit reads every few minutes: the watch
    lists the day's file only after midnight, so until then the records are the phone's alone."""

    def live(self, day, count, at=NOW, now_ms=NOW):
        return health.set_live(self.log, USER, {"day": day, "steps": count, "at": at}, now_ms=now_ms)

    def kept(self):
        return self.db.execute("SELECT day, steps, at FROM health_live ORDER BY day").fetchall()

    def test_the_highest_count_a_day_is_kept_and_a_lower_one_changes_nothing(self):
        self.assertEqual(self.live("2026-03-10", 4200, at=NOW - 600_000), 4200)
        self.assertEqual(self.live("2026-03-10", 3100, at=NOW - 300_000), 4200)  # sent late
        self.assertEqual(self.live("2026-03-10", 4200, at=NOW), 4200)  # sent again
        self.assertEqual(self.kept(), [("2026-03-10", 4200, NOW - 600_000)])
        self.assertEqual(self.live("2026-03-10", 5600, at=NOW), 5600)
        self.assertEqual(self.live("2026-03-09", 8000, at=NOW - 3_600_000), 8000)  # a day of its own
        self.assertEqual(self.kept(), [("2026-03-09", 8000, NOW - 3_600_000), ("2026-03-10", 5600, NOW)])

    def test_a_bad_count_keeps_nothing(self):
        good = {"day": "2026-03-10", "steps": 4200, "at": NOW}
        for bad in (None, [], "4200", {}, {k: v for k, v in good.items() if k != "day"},
                    {k: v for k, v in good.items() if k != "steps"}, {k: v for k, v in good.items() if k != "at"},
                    {**good, "day": "2026-02-30"}, {**good, "day": "10/03/2026"}, {**good, "day": "20260310"},
                    {**good, "day": 20260310}, {**good, "day": "2026-03-07"}, {**good, "day": "2026-03-13"},
                    {**good, "steps": -1}, {**good, "steps": 100_001}, {**good, "steps": 4200.5}, {**good, "steps": 4200.0},
                    {**good, "steps": True}, {**good, "steps": "4200"}, {**good, "steps": None},
                    {**good, "at": "now"}, {**good, "at": 1.5}, {**good, "at": True}, {**good, "at": NOW + 2 * 86_400_000}):
            with self.assertRaises(BadHealth, msg=repr(bad)):
                health.set_live(self.log, USER, bad, now_ms=NOW)
        self.assertEqual(self.kept(), [])
        # Two days either way of the server's today, and from none to 100,000, are taken.
        for day in ("2026-03-08", "2026-03-12"):
            self.assertEqual(self.live(day, 0), 0)
        self.assertEqual(self.live("2026-03-10", 100_000), 100_000)

    def test_a_days_steps_are_the_watchs_count_when_its_records_have_fewer(self):
        # All day the phone's 1,100 alone, and the watch says 4,200 so far.
        self.put("phone", upsert=[steps("p1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 10), 800),
                                  steps("p2", ms(2026, 3, 10, 12), ms(2026, 3, 10, 12, 5), 300)])
        self.live("2026-03-10", 4200)
        self.assertEqual(self.day("2026-03-10")["steps"], 4200)  # not 5,300: the same walking
        self.assertEqual(daybook.body_view(self.db, date(2026, 3, 10))["steps"], 4200)  # Today's health card
        self.assertEqual(self.day("2026-03-10")["distance"], None)  # steps alone

    def test_a_days_steps_are_its_records_when_they_have_more(self):
        # After midnight the watch's file is in, and counts a little more than its last count did.
        self.put("xrnfit-watch", upsert=minutes("w", ms(2026, 3, 10, 9), 30, 150))
        self.live("2026-03-10", 4200)
        self.assertEqual(self.day("2026-03-10")["steps"], 4500)

    def test_a_count_alone_makes_the_days_steps(self):
        self.live("2026-03-10", 4200)
        self.assertEqual(health.days(self.db, "2026-03-09", "2026-03-10"), {"2026-03-10": {**health.blank_day(), "steps": 4200}})

    def test_the_buckets_are_the_records_alone(self):
        # The count has no time of day to put it in.
        self.put("phone", upsert=[steps("p1", ms(2026, 3, 10, 9), ms(2026, 3, 10, 9, 10), 800)])
        before = health.step_buckets(self.db, "2026-03-10", "2026-03-10", 60)
        self.live("2026-03-10", 4200)
        self.assertEqual(health.step_buckets(self.db, "2026-03-10", "2026-03-10", 60), before)
        self.assertEqual(before, [(ms(2026, 3, 10, 9), 800)])

    def test_counts_more_than_14_days_old_go_when_a_new_one_comes(self):
        self.live("2026-03-08", 6000)
        self.live("2026-03-10", 4200)
        later = ms(2026, 3, 24, 14)  # the 8th is 16 days back, the 10th 14
        self.live("2026-03-24", 300, at=later, now_ms=later)
        self.assertEqual([day for day, _, _ in self.kept()], ["2026-03-10", "2026-03-24"])
        self.assertIsNone(self.day("2026-03-08"))


class KeptDays(Store):
    """days_of(): the summary of a range of days, worked out once until the health changes, one at a time."""

    def setUp(self):
        super().setUp()
        self.worked = 0
        real = health.days

        def counting(db, lo, hi):
            self.worked += 1
            return real(db, lo, hi)

        patcher = mock.patch.object(health, "days", side_effect=counting)
        patcher.start()
        self.addCleanup(patcher.stop)

    def steps_on_10th(self):
        return health.days_of(self.log, USER, "2026-03-09", "2026-03-10")["2026-03-10"]["steps"]

    def test_a_range_asked_again_is_not_worked_out_again(self):
        self.put("xrnfit-watch", minutes("w", ms(2026, 3, 10, 9), 10, 12))
        self.assertEqual(self.steps_on_10th(), 120)
        self.assertEqual(self.steps_on_10th(), 120)
        self.assertEqual(self.worked, 1)

    def test_new_steps_show_at_once(self):
        # A summary kept from before a batch would hide the batch: each write and delete counts.
        self.put("xrnfit-watch", minutes("w", ms(2026, 3, 10, 9), 10, 12))
        self.assertEqual(self.steps_on_10th(), 120)
        self.put("xrnfit-watch", minutes("v", ms(2026, 3, 10, 11), 5, 10))
        self.assertEqual(self.steps_on_10th(), 170)
        health.delete_one(self.log, USER, {"source": "xrnfit-watch", "id": "v0"})
        self.assertEqual(self.steps_on_10th(), 160)
        self.assertEqual(self.worked, 3)

    def test_the_watchs_count_shows_at_once_and_a_lower_one_works_nothing_out_again(self):
        self.put("xrnfit-watch", minutes("w", ms(2026, 3, 10, 9), 10, 12))
        self.assertEqual(self.steps_on_10th(), 120)
        health.set_live(self.log, USER, {"day": "2026-03-10", "steps": 900, "at": NOW}, now_ms=NOW)
        self.assertEqual(self.steps_on_10th(), 900)
        health.set_live(self.log, USER, {"day": "2026-03-10", "steps": 800, "at": NOW}, now_ms=NOW)
        self.assertEqual(self.steps_on_10th(), 900)
        self.assertEqual(self.worked, 2)

    def test_what_a_caller_changes_in_a_summary_stays_with_it(self):
        self.put("xrnfit-watch", minutes("w", ms(2026, 3, 10, 9), 10, 12))
        health.days_of(self.log, USER, "2026-03-09", "2026-03-10")["2026-03-10"]["steps"] = 0
        self.assertEqual(self.steps_on_10th(), 120)

    def test_another_hubs_folder_is_its_own(self):
        self.put("xrnfit-watch", minutes("w", ms(2026, 3, 10, 9), 10, 12))
        self.assertEqual(self.steps_on_10th(), 120)
        other = tempfile.mkdtemp(prefix="xrnhub-health-")
        self.addCleanup(shutil.rmtree, other)
        self.assertNotIn("2026-03-10", health.days_of(HubLog(other), USER, "2026-03-09", "2026-03-10"))

    def test_the_same_range_asked_together_is_worked_out_once(self):
        # xrnfit sends the same ranges together; three year-long ones at once took 15 to 17 s each on
        # the server where one took half a second. The second waits for the first and takes its answer.
        self.put("xrnfit-watch", minutes("w", ms(2026, 3, 10, 9), 10, 12))
        real = health.days
        started, release = threading.Event(), threading.Event()
        overlapped = []

        def slow(db, lo, hi):
            if started.is_set():
                overlapped.append(True)
            started.set()
            release.wait(5)
            return real.side_effect(db, lo, hi)

        found = []
        with mock.patch.object(health, "days", side_effect=slow):
            threads = [threading.Thread(target=lambda: found.append(self.steps_on_10th())) for _ in range(3)]
            for t in threads:
                t.start()
            started.wait(5)
            time.sleep(0.2)
            release.set()
            for t in threads:
                t.join(5)
        self.assertEqual(found, [120, 120, 120])
        self.assertEqual(overlapped, [])
        self.assertEqual(self.worked, 1)

if __name__ == "__main__":
    unittest.main()
