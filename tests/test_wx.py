"""The weather's parts: the Bureau's files, the blend, the score, the notices and the radar. No server is
called: the files, places, stations and radars here are made up."""
import ftplib
import json
import math
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import support
from support import USER

import xrnhub
from hublib import api, weather, wx_blend, wx_notices, wx_radar, wx_score, wx_sources
from hublib.log import HubLog
from test_weather import NOW_S, OFFSET, Clock, Fetcher, raw_forecast

ZONE = timezone(timedelta(seconds=OFFSET))
TODAY = "2027-01-15"  # 19:00 at the place
HOME = {"name": "Testville", "lat": -30.0, "lon": 150.0}
PNG = wx_radar.PNG + b"made up"


def forecast_xml(days=8, first_high=True, head='<?xml version="1.0" encoding="UTF-8"?>'):
    periods = []
    for i in range(days):
        day = (datetime.fromisoformat(TODAY) + timedelta(days=i)).date()
        high = f'<element type="air_temperature_maximum" units="Celsius">{30 + i}</element>' if i or first_high else ""
        low = f'<element type="air_temperature_minimum" units="Celsius">{15 + i}</element>' if i else ""
        periods.append(f'<forecast-period index="{i}" start-time-local="{day}T00:00:00+11:00"><element type="forecast_icon_code">'
                       f'{11 if i == 2 else 1}</element>{high}{low}<element type="precipitation_range">1 to 15 mm</element>'
                       f'<text type="precis">Shower or two.</text><text type="probability_of_precipitation">{10 * i}%</text>'
                       "</forecast-period>")
    return (f'{head}<product><forecast><area aac="NSW_FA001" type="region"/><area aac="NSW_PT900" description="Testville" '
            f'type="location">{"".join(periods)}</area></forecast></product>').encode()


def station_xml(at=NOW_S - 600, temp=27.5, mm=0.0, high=(TODAY, 31.5), low=(TODAY, 14.0), lat=-30.05, more=""):
    utc = datetime.fromtimestamp(at, timezone.utc).isoformat()
    return (f'<product><observations><station bom-id="900001" lat="{lat}" lon="150.05" description="Testville Airport">'
            f'<period time-utc="{utc}"><level><element type="air_temperature" units="Celsius">{temp}</element>'
            f'<element type="rel-humidity">44</element><element type="wind_spd_kmh">22</element><element type="wind_dir_deg">180</element>'
            f'<element type="rainfall" units="mm">{mm}</element>'
            f'<element type="maximum_air_temperature" start-time-local="{high[0]}T06:00:00+11:00">{high[1]}</element>'
            f'<element type="minimum_air_temperature" end-time-local="{low[0]}T09:00:00+11:00">{low[1]}</element>'
            f"{more}</level></period></station></observations></product>").encode()


def warning_xml(event="Storm", severity="Severe", sent=NOW_S - 600, until=NOW_S + 7200, area="NSW_PW900", kind="Alert",
                status="Actual"):
    def iso(s):
        return datetime.fromtimestamp(s, timezone.utc).isoformat()

    return (f'<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><identifier>Test-{sent}</identifier><sent>{iso(sent)}</sent>'
            f"<status>{status}</status><msgType>{kind}</msgType><scope>Public</scope><info><event>{event}</event>"
            f"<severity>{severity}</severity><expires>{iso(until)}</expires><headline>{event} warning for the Test District</headline>"
            f"<description>\n  Stay\n in. \n\n Really. </description><area><geocode><valueName>AMOC-AreaCode</valueName>"
            f"<value>{area}</value></geocode></area></info></alert>").encode()


class Ftp:
    """An FTP server holding [files]; a file that is an exception raises it."""

    def __init__(self, files):
        self.files = files
        self.read = []
        self.folder = ""

    def login(self):
        pass

    def close(self):
        pass

    def cwd(self, folder):
        self.folder = folder

    def nlst(self, like):
        import fnmatch

        held = [p.rsplit("/", 1)[1] for p in self.files if p.startswith(self.folder + "/") and fnmatch.fnmatch(p.rsplit("/", 1)[1], like)]
        if not held:
            raise ftplib.error_perm("550 No files found.")
        return held

    def retrbinary(self, command, keep):
        path = command.removeprefix("RETR ")
        self.read.append(path)
        if path not in self.files:
            raise ftplib.error_perm("550 Failed to open file.")
        data = self.files[path]
        if isinstance(data, Exception):
            raise data
        for i in range(0, len(data), 8192):
            keep(data[i:i + 8192])


def bureau(files):
    ftp = Ftp(files)
    return ftp, lambda: wx_sources.Bom(lambda: ftp)


FWO = wx_sources.BOM_FILES


def files(**over):
    held = {f"{FWO}/IDN11060.xml": forecast_xml(), f"{FWO}/IDN60920.xml": station_xml(), f"{FWO}/IDN90001.cap.xml": warning_xml()}
    held.update({f"{FWO}/{name}.xml": data for name, data in over.items()})
    return held


class Scratch(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="xrnhub-wx-")
        self.addCleanup(shutil.rmtree, self.folder)
        path = os.path.join(self.folder, "places.json")
        with open(path, "w") as f:
            json.dump({"places": [["NSW_PT900", "Testville", -30.0, 150.0, "NSW_PW900"], ["ACT_PT901", "Capital", -35.0, 149.0, "NSW_PW901"]],
                       "radars": [["IDR90", "Testville", -30.1, 150.1]]}, f)
        self.atlas = wx_sources.Map(path)

    def forecasts(self, held, *answers, clock=None, scores=True):
        self.ftp, connect = bureau(held)
        made = weather.Forecasts(Fetcher(*(answers or [raw_forecast()])), clock or Clock(), bom=connect, atlas=self.atlas)
        if scores:
            made.keep_in(self.folder)
            self.addCleanup(made.scores.close)
        return made


class TheBureau(Scratch):
    def test_its_word_leads_for_the_days_it_has_and_the_station_for_now(self):
        doc = self.forecasts(files()).weather(HOME)
        self.assertEqual((doc["now"]["temp"], doc["now"]["station"], doc["now"]["humidity"], doc["now"]["windDir"]),
                         (27.5, "Testville Airport", 44, 180))
        self.assertEqual(doc["now"]["at"], "2027-01-15T18:50:00+11:00")
        today, tomorrow, after = doc["days"][:3]
        self.assertEqual((today["max"], today["min"]), (31.5, 14.0), "hotter than it said, and the night's own low")
        self.assertEqual((tomorrow["max"], tomorrow["min"], tomorrow["rain"], tomorrow["words"], tomorrow["mmRange"], tomorrow["mm"]),
                         (31.0, 16.0, 10, "Shower or two", [1.0, 15.0], None))
        self.assertEqual(after["code"], 80)
        self.assertEqual([d["official"] for d in doc["days"]], [True] * 8 + [False] * 6)
        self.assertEqual(tomorrow["highs"], [25.0, 31.0], "the models' spread takes in what is shown")
        self.assertEqual((doc["warnings"][0]["event"], doc["warnings"][0]["text"]), ("Storm", "Stay in.\n\nReally."))
        self.assertEqual((doc["radar"]["id"], doc["official"]["name"]), ("IDR90", "Testville"))
        self.assertEqual(doc["sources"], ["Open-Meteo", "Bureau of Meteorology"])
        hours = [h["temp"] for h in doc["hours"] if h["at"].startswith(tomorrow["day"])]
        self.assertEqual((max(hours), min(hours)), (31.0, 16.0), "the hours reach the day's high and low")

    def test_todays_high_gone_from_the_evening_forecast_is_the_one_measured(self):
        doc = self.forecasts(files(IDN11060=forecast_xml(first_high=False))).weather(HOME)
        self.assertEqual(doc["days"][0]["max"], 31.5)

    def test_each_file_that_fails_leaves_its_part_out_and_the_rest_in(self):
        doc = self.forecasts(files(IDN11060=b"<product><fore")).weather(HOME)
        self.assertEqual((doc["days"][1]["official"], doc["now"]["temp"], len(doc["warnings"])), (False, 27.5, 1))
        doc = self.forecasts(files(IDN60920=ftplib.error_temp("421 busy"))).weather(HOME)
        self.assertEqual((doc["now"]["station"], doc["days"][1]["official"]), (None, True))
        gone = weather.Forecasts(Fetcher(raw_forecast()), Clock(), atlas=self.atlas,
                                 bom=lambda: wx_sources.Bom(mock.Mock(side_effect=OSError("down"))))
        doc = gone.weather(HOME)
        self.assertEqual((len(doc["days"]), doc["official"]), (14, {"name": "Testville", "forecast": False, "station": None, "warnings": False}))

    def test_a_file_that_is_too_long_or_holds_entities_is_refused(self):
        _, connect = bureau({"/a/long": b"x" * 5000, "/a/ok": b"y" * 5000})
        with connect() as bom:
            with self.assertRaises(wx_sources.Unreached):
                bom.read("/a/long", 4999)
            self.assertEqual(len(bom.read("/a/ok", 5000)), 5000)
        bomb = forecast_xml(head='<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "aaaa">]>')
        for data in (bomb, b"", b"\xff\xfe\x00", b"<product/>"):
            with self.assertRaises(wx_sources.Unreached):
                wx_sources.bom_forecast(data)
        with self.assertRaises(wx_sources.Unreached):
            wx_sources.bom_stations(b"<product/>")

    def test_figures_that_cant_be_the_weather_are_left_out(self):
        data = forecast_xml().replace(b">31<", b">310<").replace(b"10%", b"lots").replace(b"1 to 15 mm", b"some mm")
        day = wx_sources.bom_forecast(data)["NSW_PT900"][1]
        self.assertEqual((day["max"], day["rain"], day["mm"], day["min"]), (None, None, None, 16.0))
        with self.assertRaises(wx_sources.Unreached):
            wx_sources.bom_stations(station_xml(temp=99))

    def test_a_station_too_old_or_too_far_isnt_now(self):
        for old in (station_xml(at=NOW_S - 3 * 3600), station_xml(lat=-31.0), station_xml(at=NOW_S + 3600)):
            self.assertIsNone(self.forecasts(files(IDN60920=old)).weather(HOME)["now"]["station"])

    def test_only_warnings_in_force_for_the_places_district(self):
        for gone in (warning_xml(area="NSW_PW901"), warning_xml(until=NOW_S - 1), warning_xml(kind="Cancel"), warning_xml(status="Test"), b"<x"):
            doc = self.forecasts({k: gone if "cap" in k else v for k, v in files().items()}).weather(HOME)
            self.assertEqual(doc["warnings"], [])
        quiet = {k: v for k, v in files().items() if "cap" not in k}
        doc = self.forecasts(quiet).weather(HOME)
        self.assertEqual((doc["warnings"], doc["official"]["warnings"]), ([], True), "none is an answer, not a failure")

    def test_the_capital_is_in_new_south_waless_files(self):
        self.assertEqual(self.atlas.forecast(-35.01, 149.0), {"code": "ACT_PT901", "name": "Capital", "district": "NSW_PW901", "state": "NSW"})
        self.assertIsNone(self.atlas.forecast(-40, 100))
        self.assertIsNone(self.atlas.radar(10, 20))

    def test_the_real_table_has_every_state(self):
        real = wx_sources.Map()
        self.assertEqual({p[0].split("_")[0] for p in real.places} - {"ACT"}, set(wx_sources.BOM_FORECASTS))
        self.assertTrue(all(p[4] for p in real.places))
        self.assertGreater(len(real.radars), 50)

    def test_a_maps_towns_dont_run_into_each_other(self):
        real = wx_sources.Map()
        towns = real.towns(-37.852, 144.752, 128)
        self.assertEqual([t[0] for t in towns[:2]], ["Melbourne", "Geelong"])
        self.assertLessEqual(len(towns), wx_sources.MAX_TOWNS)
        for i, a in enumerate(towns):
            for b in towns[:i]:
                self.assertTrue(abs(a[1] - b[1]) * 111.2 > .13 * 128 or abs(a[2] - b[2]) * 87.8 > .48 * 128, (a, b))

    def test_a_state_is_read_once_for_all_its_places(self):
        forecasts = self.forecasts(files())
        forecasts.refresh([HOME, {"name": "Near", "lat": -30.1, "lon": 150.0}, {"name": "Capital", "lat": -35.0, "lon": 149.0}])
        self.assertEqual(len(self.ftp.read), 3)


class Blend(unittest.TestCase):
    def days(self, **kw):
        doc = wx_sources.models_of(raw_forecast(**kw))
        hours = wx_blend.hours_of(doc)
        return doc, hours, wx_blend.days_of(doc, hours)

    def test_a_model_that_ends_early_fades_out(self):
        last = wx_sources.MODELS[-1]
        _, hours, days = self.days(ends={last: 168})
        temps = [hours[i]["temp"] for i in range(9, 14 * 24, 24)]  # the same hour each day, where models differ by 1° each
        self.assertAlmostEqual(temps[5], 22.0)
        self.assertAlmostEqual(temps[8], 21.5)
        self.assertTrue(21.5 < temps[6] < 22.0, "its last day counts for less and less")
        self.assertEqual([len(d["by"]) for d in days[5:9]], [5, 5, 4, 4])

    def test_the_days_high_is_the_average_of_highs_not_of_hours(self):
        raw = raw_forecast()
        for n, model in enumerate(wx_sources.MODELS):  # each peaks at an hour of its own
            raw["hourly"][f"temperature_2m_{model}"] = [30.0 if i % 24 == 10 + n else 20.0 for i in range(14 * 24)]
        doc = wx_sources.models_of(raw)
        hours = wx_blend.hours_of(doc)
        days = wx_blend.days_of(doc, hours)
        self.assertEqual(max(h["temp"] for h in hours), 22.0)
        self.assertEqual(days[0]["max"], 30.0)

    def test_what_a_model_has_been_off_by_is_taken_away(self):
        doc = wx_sources.models_of(raw_forecast())
        warm = wx_sources.MODELS[4]
        days = wx_blend.days_of(doc, wx_blend.hours_of(doc), lambda model, ahead: (5.0, -5.0) if (model, ahead) == (warm, 1) else (0, 0))
        self.assertAlmostEqual(days[0]["max"], 27.0)
        self.assertAlmostEqual(days[1]["max"], 26.0)
        self.assertAlmostEqual(days[1]["min"], 18.0)
        self.assertAlmostEqual(days[1]["by"][warm]["max"], 29.0, msg="the score keeps what it said")

    def test_hours_meet_the_day_without_a_jump_at_midnight(self):
        _, hours, days = self.days()
        days[0].update(max=30.0)
        days[1].update(max=24.0, min=15.0)
        wx_blend.meet(hours, days)
        self.assertAlmostEqual(max(h["temp"] for h in hours[:24]), 30.0)
        self.assertAlmostEqual(max(h["temp"] for h in hours[24:48]), 24.0)
        self.assertLess(max(abs(a["temp"] - b["temp"]) for a, b in zip(hours, hours[1:])), 3.0)

    def test_wind_is_averaged_the_short_way_round(self):
        self.assertEqual(wx_blend.direction([(350, 10, 1), (10, 10, 1)]), 0)
        self.assertEqual(wx_blend.direction([(90, 30, 1), (0, 0, 1)]), 90)
        self.assertIsNone(wx_blend.direction([(0, 10, 1), (180, 10, 1)]))

    def test_pictures(self):
        cases = [({"cloud": 5, "code": 0}, 0), ({"cloud": 90, "code": 3}, 3), ({"mm": 0.5, "rain": 80, "code": 61}, 61),
                 ({"mm": 3.0, "rain": 80, "code": 80}, 81), ({"mm": 9.0, "rain": 90, "code": 63}, 65),
                 ({"mm": 1.0, "rain": 80, "code": 95}, 95), ({"mm": 1.0, "rain": 80, "code": 73}, 73),
                 ({"mm": 0.2, "rain": 60, "code": 51}, 51), ({"mm": 0.1, "rain": 20, "code": 61, "cloud": 60}, 2),
                 ({"code": 45, "cloud": 90}, 45), ({"cloud": None, "code": None}, None)]
        for over, code in cases:
            _, hours, days = self.days(**over)
            self.assertEqual(hours[12]["code"], code, over)
            if over.get("mm") != 0.1:
                self.assertEqual(days[0]["code"], code, over)


class Score(Scratch):
    def test_the_evenings_word_is_kept_once_and_scored_when_the_day_is_measured(self):
        clock = Clock()
        forecasts = self.forecasts(files(), clock=clock)
        forecasts.weather(HOME)
        scores, key = forecasts.scores, weather.key_of(HOME)
        rows = scores.db.execute("SELECT DISTINCT source FROM made WHERE day = '2027-01-16' AND ahead = 1").fetchall()
        self.assertEqual({r[0] for r in rows}, {"blend", "bom", *wx_sources.MODELS})
        scores.keep_made(key, TODAY, 20, [{"source": "bom", "day": "2027-01-16", "high": 99, "low": 0, "rain": 0}])
        self.assertEqual(scores.db.execute("SELECT high FROM made WHERE source='bom' AND ahead=1").fetchone()[0], 31.0)
        for i in range(48):
            at = NOW_S + 18000 + 1800 * i
            scores.keep_seen(key, wx_sources.bom_stations(station_xml(at=at, mm=0.5 * i, high=("2027-01-16", 20 + i / 8), low=("2027-01-16", 17.0)))[0], OFFSET)
        found = scores.table(key, "2027-01-17")
        self.assertEqual(found["station"], "Testville Airport")
        self.assertEqual(found["sources"]["bom"]["1"], {"high": 5.12, "low": 1.0, "wet": 0, "days": 1})
        high, _ = scores.off(key, "2027-01-17")("bom", 1)
        self.assertAlmostEqual(high, (31 - 25.875) / 6, msg="one day's error counts for little")
        self.assertEqual(scores.off(key, "2027-01-17")("bom", 3), (0.0, 0.0))

    def test_by_day_nothing_is_kept_yet(self):
        scores = wx_score.Scores(self.folder)
        self.addCleanup(scores.close)
        scores.keep_made("a", TODAY, 16, [{"source": "bom", "day": "2027-01-16", "high": 1, "low": 1, "rain": 1}])
        self.assertEqual(scores.db.execute("SELECT COUNT(*) FROM made").fetchone()[0], 0)

    def test_rain_is_added_up_over_the_nine_oclock_emptying_and_never_twice(self):
        scores = wx_score.Scores(self.folder)
        self.addCleanup(scores.close)
        for minutes, mm in ((0, 3.0), (30, 3.4), (30, 3.4), (60, 0.2), (90, 0.2), (120, 1.2)):
            scores.keep_seen("a", wx_sources.bom_stations(station_xml(at=NOW_S - 36000 + 60 * minutes, mm=mm))[0], OFFSET)
        mm, readings = scores.db.execute("SELECT mm, readings FROM seen WHERE day = ?", (TODAY,)).fetchone()
        self.assertAlmostEqual(mm, 0.4 + 0.2 + 1.0)
        self.assertEqual(readings, 5)

    def test_thirty_days_of_a_warm_model_bring_its_forecast_down(self):
        forecasts = self.forecasts(files())
        key = weather.key_of(HOME)
        warm = wx_sources.MODELS[4]
        with forecasts.scores.db as db:
            for i in range(1, 31):
                day = (datetime.fromisoformat(TODAY) - timedelta(days=i)).date().isoformat()
                db.execute("INSERT INTO made VALUES(?,?,1,?,30,10,0)", (key, day, warm))
                db.execute("INSERT INTO seen VALUES(?,?,23,10,0,48)", (key, day))
        self.assertAlmostEqual(forecasts.scores.off(key, TODAY)(warm, 1)[0], 7 * 30 / 35)
        forecasts.weather(HOME)
        kept = dict(forecasts.scores.db.execute("SELECT source, high FROM made WHERE day = '2027-01-16' AND ahead = 1"))
        self.assertAlmostEqual(kept["blend"], 27.0 - 6 / 5)
        self.assertAlmostEqual(kept[warm], 29.0)


class Notices(Scratch):
    def setUp(self):
        super().setUp()
        self.db = HubLog(self.folder).db(USER)
        self.now = NOW_S  # 19:00
        self.place = {"id": "a", "name": "Testville", "fetched": "2027-01-15T19:00:00+11:00", "warnings": [], "hours": [
            {"at": (datetime(2027, 1, 15, tzinfo=ZONE) + timedelta(hours=i)).isoformat(), "rain": 70 if i == 10 else 5} for i in range(48)],
            "days": [{"day": TODAY, "max": 35.0, "min": 20.0, "code": 0, "words": "Sunny", "rain": 0},
                     {"day": "2027-01-16", "max": 24.6, "min": 18.4, "code": 80, "words": None, "rain": 70}]}

    def at(self, hour, minute=0):
        return datetime(2027, 1, 15, hour, minute, tzinfo=ZONE).timestamp()

    def run_at(self, now_s, events=(), **prefs):
        wx_notices.run(self.db, [self.place], {**weather.NOTICES, **prefs}, events, now_s)
        return [(n["kind"], n["title"], n["text"]) for n in wx_notices.waiting(self.db, now_s)]

    def warn(self, severity="Severe", sent=0, hours=6, event="Storm"):
        at = datetime(2027, 1, 15, 10, tzinfo=ZONE) + timedelta(hours=sent)
        self.place["warnings"] = [{"event": event, "severity": severity, "headline": f"{severity} {event}", "sent": at.isoformat(),
                                   "until": (at + timedelta(hours=hours)).isoformat()}]

    def test_tomorrow_in_the_evening_once_with_the_change_said(self):
        self.assertEqual(self.run_at(self.at(19, 59)), [])
        said = [("tomorrow", "Tomorrow 25° / 18°", "10° colder · Showers · 70% rain")]
        self.assertEqual(self.run_at(self.at(20)), said)
        self.assertEqual(self.run_at(self.at(21)), said)
        self.assertEqual(self.run_at(self.at(20), change=False), said, "what was said stays as it was")

    def test_only_a_big_change_when_tomorrow_is_off(self):
        self.assertEqual(self.run_at(self.at(20), tomorrow=None, change=False), [])
        self.place["days"][1]["max"] = 28.0
        self.assertEqual(self.run_at(self.at(20), tomorrow=None), [])
        self.place["days"][1]["max"] = 43.0
        self.assertEqual(self.run_at(self.at(20), tomorrow=None)[0][2], "8° hotter · Showers · 70% rain")

    def test_a_server_back_hours_later_says_nothing_late(self):
        self.assertEqual(self.run_at(self.at(23, 30)), [])

    def test_rain_on_the_days_events_in_the_morning(self):
        def event(title, hour, length=1, day=15):
            start = datetime(2027, 1, day, hour, tzinfo=ZONE)
            return {"title": title, "start": start, "end": start + timedelta(hours=length)}

        events = [event("Walk", 9, 2), event("Lunch", 12), event("Point", 10, 0), event("Next day", 10, day=16)]
        self.assertEqual(self.run_at(self.at(6, 29), events), [])
        self.assertEqual(self.run_at(self.at(6, 30), [event("Lunch", 12)]), [])
        self.assertEqual(self.run_at(self.at(6, 35), events), [("rain", "Rain likely", "09:00 Walk 70%\n10:00 Point 70%")])
        self.assertEqual(self.run_at(self.at(6, 35) + 86400, []), [], "gone with its day")

    def test_a_warning_once_until_it_gets_worse_or_comes_back(self):
        self.warn()
        self.assertEqual(self.run_at(self.at(10)), [("warning", "Severe Storm", "Testville")])
        self.warn(sent=3)
        self.assertEqual(len(self.run_at(self.at(13))), 1, "the same one sent anew")
        self.warn(sent=8)
        self.assertEqual(len(self.run_at(self.at(18))), 1, "and again, since it was kept running")
        self.warn("Extreme", sent=9)
        self.assertEqual([t for _, t, _ in self.run_at(self.at(19))], ["Severe Storm", "Extreme Storm"])
        self.warn(sent=10)
        self.assertEqual(len(self.run_at(self.at(20), tomorrow=None, change=False)), 2, "less bad isn't news")
        self.warn(sent=30)
        self.assertEqual([t for _, t, _ in self.run_at(self.at(10) + 30 * 3600, tomorrow=None, change=False)], ["Severe Storm"], "back after it ended")

    def test_warnings_can_be_off(self):
        self.warn()
        self.assertEqual(self.run_at(self.at(10), warnings=False), [])


class Radar(Scratch):
    def held(self, count=16):
        names = [(datetime(2027, 1, 15, 7) + timedelta(minutes=5 * i)).strftime("IDR903.T.%Y%m%d%H%M.png") for i in range(count)]
        held = {f"{wx_sources.BOM_RADAR}/{n}": PNG for n in names}
        held.update({f"{wx_sources.BOM_LAYERS}/IDR903.{layer}.png": PNG for layer in ("background", "locations")})
        return names, held

    def test_the_last_hour_with_its_layers_each_picture_read_once(self):
        names, held = self.held()
        ftp, connect = bureau(held)
        clock = Clock()
        radar = wx_radar.Radar(connect, clock)
        doc = radar.doc(self.atlas.radar(-30, 150), "3")
        self.assertEqual([f["picture"] for f in doc["frames"]], names[-13:])
        self.assertEqual((doc["frames"][0]["at"], doc["km"], doc["layers"]),
                         ("2027-01-15T07:15:00+00:00", 128, ["IDR903.background.png", "IDR903.locations.png"]))
        self.assertEqual(radar.picture(names[-1]), PNG)
        self.assertIsNone(radar.picture(names[0]), "older than the hour")
        self.assertIsNone(radar.picture("../../users"))
        read = len(ftp.read)
        radar.doc(self.atlas.radar(-30, 150), "3")
        self.assertEqual(len(ftp.read), read)
        held[f"{wx_sources.BOM_RADAR}/IDR903.T.202701150820.png"] = PNG
        clock.now += wx_radar.FRESH_S
        self.assertEqual(len(radar.frames("IDR90", "3")), 13)
        self.assertCountEqual(ftp.read[read:], [f"{wx_sources.BOM_RADAR}/IDR903.T.202701150820.png", f"{wx_sources.BOM_LAYERS}/IDR903.topography.png",
                                           f"{wx_sources.BOM_LAYERS}/IDR903.waterways.png", f"{wx_sources.BOM_LAYERS}/IDR903.range.png"])
        clock.now += wx_radar.UNUSED_S + 1
        held.clear()
        with self.assertRaises(wx_sources.Unreached):
            radar.frames("IDR90", "4")
        self.assertEqual(radar.pictures, {}, "let go once no one asks")

    def test_what_isnt_a_picture_isnt_given(self):
        _, held = self.held(1)
        held[f"{wx_sources.BOM_RADAR}/IDR903.T.202701150700.png"] = b"<html>"
        radar = wx_radar.Radar(bureau(held)[1], Clock())
        with self.assertRaises(wx_sources.Unreached):
            radar.frames("IDR90", "3")

    def test_the_route(self):
        _, held = self.held()
        forecasts = weather.Forecasts(atlas=self.atlas)

        def get(**query):
            ask = api.Ask(None, None, USER, datetime(2027, 1, 15, 19), lambda name, fallback: query.get(name, fallback))
            with mock.patch.object(weather, "FORECASTS", forecasts), mock.patch.object(wx_radar, "RADAR", wx_radar.Radar(bureau(held)[1], Clock())):
                return api.answer("/api/v1/radar", ask)

        doc = get(lat="-30", lon="150")
        self.assertEqual((len(doc["frames"]), doc["towns"]), (13, [["Testville", -30.0, 150.0]]))
        self.assertIsNone(get(lat="-30", lon="150", km="256")["frames"])
        self.assertEqual(get(lat="10", lon="20"), {"id": None, "frames": []})
        for bad in ({}, {"lat": "nan", "lon": "1"}, {"lat": "1", "lon": "x"}, {"lat": "1", "lon": "2", "km": "5"}):
            with self.assertRaises(api.BadRequest):
                get(**bad)


class Rounds(Scratch):
    """The hub's own thread: what it reads for whom, and the notices it leaves."""

    def test_a_round_reads_each_place_once_and_leaves_the_notices(self):
        users = os.path.join(self.folder, "users")
        with open(users, "w") as f:
            f.write("tester:x\nsam:x\n")
        home = os.path.join(self.folder, "home")
        os.makedirs(home)
        hub = xrnhub.Hub(os.path.join(self.folder, "data"), users, home, os.path.join(support.ROOT, "web"))
        clock = Clock()
        forecasts = self.forecasts(files(), clock=clock)
        with mock.patch.object(weather, "FORECASTS", forecasts):
            hub.weather_tick()
            self.assertEqual(forecasts.fetch.urls, [], "no places, nothing asked")
            weather.set_places(hub.log, USER, {"places": [HOME]}, 0)
            weather.set_place(hub.log, "sam", HOME)
            hub.weather_tick()
            self.assertEqual(len(forecasts.fetch.urls), 1)
            self.assertEqual([n["title"] for n in wx_notices.waiting(hub.log.db(USER), NOW_S)], ["Storm warning for the Test District"])
            clock.now += 3600
            hub.weather_tick()
            self.assertEqual([n["kind"] for n in wx_notices.waiting(hub.log.db(USER), clock.now)], ["warning", "tomorrow"])


if __name__ == "__main__":
    unittest.main()
