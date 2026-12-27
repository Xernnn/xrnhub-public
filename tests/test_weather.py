"""The weather at the place xrnfit picks (hublib/weather.py). Open-Meteo is never called: every answer
here is made up, at made-up coordinates."""
import base64
import hashlib
import http.client
import json
import math
import os
import shutil
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import bcrypt

import support
from support import USER

import xrnhub
from hublib import api, login, weather, wx_notices, wx_sources
from hublib.log import HubLog

PW = "correct horse"
NOW_S = 1_800_000_000  # 2027-01-15 08:00 UTC
OFFSET = 11 * 3600


def raw_forecast(days=14, offset=OFFSET, ends=None, **over):
    """Open-Meteo's answer for the five models, by the hour from the place's midnight. Model n is n degrees
    warmer than the first; [ends] gives the hour a model's figures stop at; [over] replaces a field
    (by its name in wx_sources.HOURLY) in every model."""
    midnight = NOW_S - (NOW_S + offset) % 86400
    count = days * 24
    hourly = {"time": [midnight + 3600 * i for i in range(count)]}
    for n, model in enumerate(wx_sources.MODELS):
        figures = {"temp": [20.0 + n + 5 * math.sin(math.pi * (i % 24 - 9) / 12) for i in range(count)],
                   "feels": [21.0 + n] * count, "dew": [12.0] * count, "humidity": [61] * count, "mm": [0.0] * count,
                   "rain": [10] * count, "code": [2] * count, "cloud": [50] * count, "windKmh": [14.0] * count,
                   "gustKmh": [25.0] * count, "windDir": [135] * count, "pressureHpa": [1012.3] * count,
                   "uv": [7.0 if 9 <= i % 24 <= 15 else 0.0 for i in range(count)] if model == "gfs_seamless" else [None] * count}
        for field, value in over.items():
            figures[field] = [value] * count
        for field, name in wx_sources.HOURLY.items():
            stop = (ends or {}).get(model, count)
            hourly[f"{name}_{model}"] = [v if i < stop else None for i, v in enumerate(figures[field])]
    starts = [midnight + 86400 * i for i in range(days)]
    daily = {"time": starts}
    for model in wx_sources.MODELS:
        daily[f"sunrise_{model}"] = [at + 5 * 3600 + 60 for at in starts]
        daily[f"sunset_{model}"] = [at + 20 * 3600 for at in starts]
    return {"latitude": 10.0, "longitude": 20.0, "utc_offset_seconds": offset, "timezone": "Etc/GMT-11",
            "hourly": hourly, "daily": daily}


AIR_FROM = NOW_S - (NOW_S + OFFSET) % 86400
RAW_AIR = {"current": {"time": NOW_S, "us_aqi": 58, "pm2_5": 9.5, "pm10": 14.5},
           "hourly": {"time": [AIR_FROM + 3600 * i for i in range(120)],
                      **{name: [n + i % 24 for i in range(120)] for n, name in enumerate(wx_sources.AIR_HOURLY.values())}}}


def raw_sea(**figures):
    """The marine answer for a week from the place's midnight, [figures] by their names in wx_sources.SEA_HOURLY."""
    return {"hourly": {"time": [AIR_FROM + 3600 * i for i in range(168)],
                       **{name: figures.get(field, [None] * 168) for field, name in wx_sources.SEA_HOURLY.items()}}}


RAW_INLAND = raw_sea()
RAW_SEA = raw_sea(waveM=[1 + i / 100 for i in range(168)], waveDir=[90] * 168, waveS=[7.5] * 168, temp=[21.0] * 168)


def raw_past(high=20.0, low=10.0, years=range(2017, 2027), apart=0.0, **odd):
    """The archive's answer: every day [high] and [low], but for the dates in [odd] ("d0115"). Over the last year there's
    the model's own too, [apart] degrees warmer."""
    days = [date(years[0], 1, 1) + timedelta(days=i) for i in range((date(years[-1] + 1, 1, 1) - date(years[0], 1, 1)).days)]
    return {"daily": {"time": [d.isoformat() for d in days],
                      **{f"temperature_2m_{k}_{m}": [at(d) + by if by is not None and d.year >= since else None for d in days]
                         for k, at in (("max", lambda d: odd.get(f"d{d:%m%d}", high)), ("min", lambda d: low))
                         for m, by, since in ((wx_sources.USUAL_PAST, 0, 0), (wx_sources.USUAL_MODEL, apart, years[-1]))}}}


class Fetcher:
    """Answers each forecast with the next of [answers], the last again and again; an exception is raised.
    The air has an answer of its own."""

    def __init__(self, *answers, air=RAW_AIR, sea=RAW_INLAND, past=None):
        self.answers = list(answers)
        self.air, self.sea, self.past = air, sea, past
        self.pasts = []  # the archive's questions
        self.urls = []

    def __call__(self, url):
        if urlsplit(url).netloc.startswith("air-quality"):
            answer = self.air
        elif urlsplit(url).netloc.startswith("marine"):
            answer = self.sea
        elif urlsplit(url).netloc.startswith("archive"):
            self.pasts.append(url)
            answer = self.past or wx_sources.Unreached("no archive")
        else:
            self.urls.append(url)
            answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


def no_bureau():
    raise AssertionError("the Bureau isn't asked about a place abroad")


class Clock:
    def __init__(self, now=NOW_S):
        self.now = now

    def __call__(self):
        return self.now


class Place(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-weather-")
        self.addCleanup(shutil.rmtree, self.home)
        self.log = HubLog(self.home)

    def test_a_place_is_kept_rounded_and_forgotten(self):
        kept = weather.set_place(self.log, USER, {"name": "  Testville ", "lat": 10.123456, "lon": -20.987})
        self.assertEqual(kept, {"name": "Testville", "lat": 10.12, "lon": -20.99})
        self.assertEqual(weather.place(self.log.db(USER)), kept)
        moved = weather.set_place(self.log, USER, {"name": "Elsewhere", "lat": -45, "lon": 170})
        self.assertEqual(weather.place(self.log.db(USER)), moved)
        self.assertIsNone(weather.set_place(self.log, USER, {"name": None}))
        self.assertIsNone(weather.place(self.log.db(USER)))

    def test_a_bad_place_keeps_nothing(self):
        weather.set_place(self.log, USER, {"name": "Testville", "lat": 1, "lon": 2})
        for doc in ([], {}, {"lat": 1, "lon": 2}, {"name": "", "lat": 1, "lon": 2}, {"name": "x" * 81, "lat": 1, "lon": 2},
                    {"name": "Bell\x07", "lat": 1, "lon": 2}, {"name": 7, "lat": 1, "lon": 2},
                    {"name": "Testville", "lat": 91, "lon": 2}, {"name": "Testville", "lat": 1, "lon": -180.5},
                    {"name": "Testville", "lat": True, "lon": 2}, {"name": "Testville", "lat": float("nan"), "lon": 2},
                    {"name": "Testville", "lat": "1", "lon": 2}, {"name": "Testville", "lat": 1}):
            with self.assertRaises(weather.BadPlace, msg=repr(doc)):
                weather.set_place(self.log, USER, doc)
        self.assertEqual(weather.place(self.log.db(USER)), {"name": "Testville", "lat": 1.0, "lon": 2.0})

    def test_each_user_has_their_own(self):
        weather.set_place(self.log, USER, {"name": "Testville", "lat": 1, "lon": 2})
        self.assertIsNone(weather.place(self.log.db("sam")))


class List(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-weather-")
        self.addCleanup(shutil.rmtree, self.home)
        self.log = HubLog(self.home)
        self.db = self.log.db(USER)

    def test_the_watchs_place_from_before_the_list_is_its_first(self):
        self.assertEqual(weather.places(self.db)["places"], [])
        with self.db:
            self.db.execute("INSERT INTO weather_place VALUES(1, 'Testville', 1.0, 2.0, 0)")
        self.assertEqual(weather.places(self.db), {"version": 0, "places": [{"name": "Testville", "lat": 1.0, "lon": 2.0}],
                                                   "notices": weather.NOTICES})

    def test_places_are_kept_in_order_and_an_old_version_is_refused(self):
        a, b = {"name": "A", "lat": 1, "lon": 2, "area": "North", "colour": "red"}, {"name": "B", "lat": 3, "lon": 4}
        kept = weather.set_places(self.log, USER, {"places": [a, b]}, 0)
        self.assertEqual(kept["version"], 1)
        self.assertEqual(kept["places"][0], {"name": "A", "lat": 1.0, "lon": 2.0, "area": "North"})
        self.assertEqual([p["name"] for p in weather.set_places(self.log, USER, {"places": [b, a]}, 1)["places"]], ["B", "A"])
        with self.assertRaises(weather.Changed):
            weather.set_places(self.log, USER, {"places": []}, 1)
        self.assertEqual(len(weather.places(self.db)["places"]), 2)

    def test_the_watch_follows_a_place_taken_off_the_list(self):
        a, b = {"name": "A", "lat": 1, "lon": 2}, {"name": "B", "lat": 3, "lon": 4}
        weather.set_places(self.log, USER, {"places": [a, b]}, 0)
        self.assertEqual(weather.place(self.db)["name"], "A", "the first, when none was picked")
        weather.set_place(self.log, USER, b)
        weather.set_places(self.log, USER, {"places": [b, a]}, 1)
        self.assertEqual(weather.place(self.db)["name"], "B")
        weather.set_places(self.log, USER, {"places": [a]}, 2)
        self.assertEqual(weather.place(self.db)["name"], "A")
        weather.set_places(self.log, USER, {"places": []}, 3)
        self.assertEqual(weather.place(self.db)["name"], "A", "an empty list doesn't take the watch's weather")

    def test_a_place_picked_for_the_watch_joins_the_list_once(self):
        place = {"name": "A", "lat": 1, "lon": 2}
        weather.set_place(self.log, USER, place)
        weather.set_place(self.log, USER, place)
        weather.set_place(self.log, USER, {"name": "B", "lat": 3, "lon": 4})
        self.assertEqual([p["name"] for p in weather.places(self.db)["places"]], ["A", "B"])

    def test_bad_lists_and_notices_keep_nothing(self):
        place = {"name": "A", "lat": 1, "lon": 2}
        for doc in (None, {}, {"places": {}}, {"places": [place, place]}, {"places": [{**place, "lat": 91}]},
                    {"places": [{**place, "lat": i} for i in range(13)]}, {"places": [], "notices": {"rain": "25:00"}},
                    {"places": [], "notices": {"warnings": 1}}, {"places": [], "notices": {"hail": True}},
                    {"places": [], "notices": []}):
            with self.assertRaises(weather.BadPlace, msg=repr(doc)):
                weather.set_places(self.log, USER, doc, 0)
        self.assertEqual(weather.places(self.db)["version"], 0)
        kept = weather.set_places(self.log, USER, {"places": [], "notices": {"rain": None, "tomorrow": "7:05"}}, 0)
        self.assertEqual(kept["notices"], {"warnings": True, "rain": None, "tomorrow": "07:05", "change": True})


TESTVILLE = {"name": "Testville", "lat": 10.0, "lon": 20.0}


def abroad(*answers, clock=None, **kw):
    return weather.Forecasts(Fetcher(*answers, **kw), clock or Clock(), bom=no_bureau)


class Assembled(unittest.TestCase):
    def test_the_watch_gets_every_field_it_reads(self):
        doc = abroad(raw_forecast()).short(TESTVILLE)
        self.assertEqual(set(doc), {"fetched", "timezone", "now", "hours", "days", "source"})
        self.assertEqual(doc["now"], {"at": "2027-01-15T19:00:00+11:00", "temp": 24.5, "feels": doc["now"]["feels"], "code": 2,
                                      "day": True, "humidity": 61, "windKmh": 14.0, "windDir": 135, "uv": 0.0,
                                      "pressureHpa": 1012.3})
        self.assertEqual((doc["fetched"], doc["timezone"]), ("2027-01-15T19:00:00+11:00", "Etc/GMT-11"))
        self.assertEqual((len(doc["hours"]), len(doc["days"])), (24, 7))
        self.assertEqual(doc["hours"][0], {"at": "2027-01-15T19:00:00+11:00", "temp": 24.5, "code": 2, "rain": 10,
                                           "windKmh": 14.0, "windDir": 135})
        self.assertEqual(doc["days"][0], {"day": "2027-01-15", "max": 27.0, "min": 17.0, "code": 2, "rain": 10, "uv": 7.0,
                                          "sunrise": "2027-01-15T05:01:00+11:00", "sunset": "2027-01-15T20:00:00+11:00"})
        self.assertEqual(doc["days"][6]["day"], "2027-01-21")
        self.assertEqual(doc["source"], "Open-Meteo")

    def test_a_place_abroad_has_the_blend_and_nothing_of_the_bureaus(self):
        doc = abroad(raw_forecast()).weather(TESTVILLE)
        self.assertEqual((doc["official"], doc["radar"], doc["warnings"], doc["air"]["aqi"]), (None, None, [], 58))
        self.assertEqual((len(doc["hours"]), len(doc["days"])), (48, 14))
        day = doc["days"][1]
        self.assertEqual((day["max"], day["highs"], day["lows"], day["official"]), (27.0, [25.0, 29.0], [15.0, 19.0], False))

    def test_the_detail_has_every_hour_left_in_columns_of_one_length(self):
        doc = abroad(raw_forecast(ends={"ukmo_seamless": 100})).detail(TESTVILLE)
        hours = doc["hours"]
        self.assertEqual(hours["from"], "2027-01-15T19:00:00+11:00")
        self.assertEqual({len(v) for k, v in hours.items() if k != "from"}, {14 * 24 - 19})
        self.assertEqual([hours[k][0] for k in ("temp", "code", "day", "rain", "humidity", "dew", "cloud", "pressureHpa", "windDir")],
                         [24.5, 2, True, 10, 61, 12.0, 50, 1012.3, 135])
        self.assertEqual([m["name"] for m in doc["models"]], ["ECMWF", "ECMWF AI", "ICON", "UK Met Office", "GFS"])
        self.assertEqual({len(m[k]) for m in doc["models"] for k in ("temp", "mm", "windKmh")}, {14 * 24 - 19})
        first, short = doc["models"][0], doc["models"][3]
        self.assertEqual((first["temp"][0], short["temp"][100 - 19 - 1], short["temp"][100 - 19]), (22.5, 18.0, None))

    def test_the_details_air_is_by_the_hour_from_this_one(self):
        air = abroad(raw_forecast()).detail(TESTVILLE)["air"]
        self.assertEqual((air["from"], len(air["aqi"])), ("2027-01-15T19:00:00+11:00", 120 - 19))
        self.assertEqual([air[k][0] for k in wx_sources.AIR_HOURLY], [19 + n for n in range(7)])
        self.assertEqual(set(abroad(raw_forecast()).weather(TESTVILLE)["air"]), {"aqi", "pm25", "pm10"})

    def test_air_that_isnt_by_the_hour_leaves_the_rest(self):
        short, gap = {"time": [NOW_S], "us_aqi": []}, {"time": [NOW_S, NOW_S + 60], "us_aqi": [1, 2]}
        for hourly in (None, [], {}, {"time": "now"}, {"time": [None]}, short, gap):
            doc = abroad(raw_forecast(), air={**RAW_AIR, "hourly": hourly}).detail(TESTVILLE)
            self.assertIsNone(doc["air"], msg=repr(hourly))
            self.assertEqual(len(doc["models"]), 5)
        self.assertIsNone(abroad(raw_forecast(), air=weather.Unreached("down")).detail(TESTVILLE)["air"])

    def test_a_day_west_of_greenwich_is_that_places_day(self):
        doc = abroad(raw_forecast(offset=-8 * 3600)).weather(TESTVILLE)
        self.assertEqual(doc["now"]["at"], "2027-01-15T00:00:00-08:00")
        self.assertEqual(doc["days"][0]["day"], "2027-01-15")
        self.assertIs(doc["now"]["day"], False)

    def test_a_figure_no_model_gives_is_null_not_made_up(self):
        raw = raw_forecast(uv="high", dew=None, humidity=float("inf"), feels=True)
        doc = abroad(raw).weather(TESTVILLE)
        self.assertEqual([doc["now"][k] for k in ("uv", "dew", "humidity", "feels")], [None] * 4)
        self.assertEqual(doc["days"][0]["uv"], None)
        self.assertIsNone(abroad(raw_forecast(), air={"current": {"us_aqi": None}}).weather(TESTVILLE)["air"])
        self.assertIsNone(abroad(raw_forecast(), air=weather.Unreached("down")).weather(TESTVILLE)["air"])

    def test_an_answer_that_isnt_a_forecast_is_unreached(self):
        gap = raw_forecast()
        gap["hourly"]["time"][5] += 60
        for raw in (None, [], {"error": True, "reason": "x"}, {"hourly": []}, {"hourly": {"time": ["now"]}}, gap,
                    raw_forecast(temp=None)):
            with self.assertRaises(weather.Unreached):
                abroad(raw).weather(TESTVILLE)

    def test_the_request_carries_the_place_and_nothing_of_anyone(self):
        for url, host in ((wx_sources.models_url(-12.34, 56.78), "api.open-meteo.com"),
                          (wx_sources.air_url(-12.34, 56.78), "air-quality-api.open-meteo.com")):
            parts = urlsplit(url)
            query = parse_qs(parts.query)
            self.assertEqual((parts.scheme, parts.netloc), ("https", host))
            self.assertEqual((query["latitude"], query["longitude"]), (["-12.34"], ["56.78"]))
            self.assertEqual((query["timezone"], query["timeformat"]), (["auto"], ["unixtime"]))
        self.assertEqual(wx_sources.AGENT, "xrnhub")


class SeaAndUsual(unittest.TestCase):
    WHERE = {"name": "Testville", "lat": 10.0, "lon": 20.0}

    def test_the_sea_now_and_by_the_hour(self):
        f = abroad(raw_forecast(), sea=RAW_SEA)
        hour = (NOW_S - AIR_FROM) // 3600
        self.assertEqual(f.weather(self.WHERE)["sea"], {"waveM": 1 + hour / 100, "waveDir": 90, "waveS": 7.5, "temp": 21.0})
        sea = f.detail(self.WHERE)["sea"]
        self.assertEqual(datetime.fromisoformat(sea["from"]).timestamp(), AIR_FROM + hour * 3600)
        self.assertEqual({len(sea[k]) for k in wx_sources.SEA_HOURLY}, {168 - hour})

    def test_inland_there_is_none_and_it_isnt_asked_again(self):
        asked = []
        fetch = Fetcher(raw_forecast())
        f = weather.Forecasts(lambda url: (asked.append(url), fetch(url))[1], Clock(), bom=no_bureau)
        self.assertIsNone(f.weather(self.WHERE)["sea"])
        self.assertIsNone(f.detail(self.WHERE)["sea"])
        f.refresh([self.WHERE])
        self.assertEqual(sum("marine" in url for url in asked), 1)

    def test_a_sea_that_cant_be_read_or_makes_no_sense_leaves_the_forecast(self):
        for bad in (wx_sources.Unreached("down"), {}, {"hourly": {"time": [1, 2]}}, raw_sea(waveM=[900.0] * 168, temp=["x"] * 168)):
            full = abroad(raw_forecast(), sea=bad).weather(self.WHERE)
            self.assertIsNone(full["sea"])
            self.assertEqual(len(full["days"]), 14)

    def test_a_days_usual_is_the_average_of_the_days_about_it(self):
        usual = wx_sources.usual_of(raw_past(d0115=35.0))
        self.assertEqual(usual["01-15"], [21.0, 10.0])
        self.assertEqual(usual["01-08"], [21.0, 10.0])
        self.assertEqual(usual["01-07"], [20.0, 10.0])
        self.assertEqual(wx_sources.usual_of(raw_past(d1231=35.0))["01-05"], [21.0, 10.0])  # over the new year
        self.assertEqual(usual["02-29"], usual["02-28"])
        self.assertEqual(len(usual), 366)
        self.assertEqual(wx_sources.usual_of(raw_past(apart=-1.5))["06-01"], [18.5, 8.5])  # as the model has it

    def test_too_little_of_the_past_is_no_usual(self):
        for bad in ({}, [], {"daily": {"time": None}}, raw_past(years=range(2024, 2027)), raw_past(apart=None)):
            with self.assertRaises(wx_sources.Unreached):
                wx_sources.usual_of(bad)

    def test_the_usual_is_moved_to_where_the_forecast_stands(self):
        """The first model, whose past it is, is 2 degrees colder than the five's average here, of which 14 / (14 + 5) count."""
        f = abroad(raw_forecast(), past=raw_past())
        self.assertEqual({d["usual"] for d in f.weather(self.WHERE)["days"]}, {None})
        f.read_usual([self.WHERE])
        self.assertEqual([d["usual"] for d in f.weather(self.WHERE)["days"]], [[21.5, 11.5]] * 14)

    def test_the_past_is_read_once_a_year_a_place_at_a_time_and_kept(self):
        home = tempfile.mkdtemp(prefix="xrnhub-weather-")
        self.addCleanup(shutil.rmtree, home)
        clock, fetch, other = Clock(), Fetcher(raw_forecast(), past=raw_past()), {"name": "Elsewhere", "lat": 11.0, "lon": 20.0}
        f = weather.Forecasts(fetch, clock, bom=no_bureau)
        f.keep_in(home)
        for later, n in ((0, 1), (300, 1), (3600, 2), (7200, 2)):
            clock.now = NOW_S + later
            f.read_usual([self.WHERE, other])
            self.assertEqual(len(fetch.pasts), n)
        self.assertIn("end_date=2027-01-08", fetch.pasts[0])
        f.scores.close()
        again = weather.Forecasts(fetch, clock, bom=no_bureau)
        again.keep_in(home)
        self.addCleanup(lambda: again.scores.close())
        again.read_usual([self.WHERE, other])
        self.assertEqual(len(fetch.pasts), 2)
        clock.now += 366 * 86400
        again.read_usual([self.WHERE])
        self.assertEqual(len(fetch.pasts), 3)

    def test_an_archive_that_failed_is_left_alone_for_hours(self):
        fetch, clock = Fetcher(raw_forecast()), Clock()
        f = weather.Forecasts(fetch, clock, bom=no_bureau)
        for later, n in ((0, 1), (3600, 1), (6 * 3600, 2)):
            clock.now = NOW_S + later
            f.read_usual([self.WHERE])
            self.assertEqual(len(fetch.pasts), n)


class Fetching(unittest.TestCase):
    def test_a_place_is_fetched_once_while_fresh(self):
        fetch, clock = Fetcher(raw_forecast()), Clock()
        forecasts = weather.Forecasts(fetch, clock, bom=no_bureau)
        forecasts.refresh([TESTVILLE])
        clock.now += weather.FRESH_S["models"] - 1
        forecasts.refresh([TESTVILLE])
        self.assertEqual(len(fetch.urls), 1)
        clock.now += 2
        forecasts.refresh([TESTVILLE])
        self.assertEqual(len(fetch.urls), 2)
        forecasts.refresh([TESTVILLE, {"name": "Elsewhere", "lat": 3.0, "lon": 4.0}])
        self.assertEqual(len(fetch.urls), 3, "another place is its own")

    def test_the_last_answer_stands_in_while_unreached_until_stale(self):
        clock = Clock()
        forecasts = abroad(raw_forecast(), weather.Unreached("down"), clock=clock)
        first = forecasts.weather(TESTVILLE)
        clock.now += weather.FRESH_S["models"] + 1
        forecasts.refresh([TESTVILLE])
        self.assertEqual(forecasts.weather(TESTVILLE)["fetched"], first["fetched"])
        clock.now = NOW_S + weather.STALE_S["models"] + 1
        with self.assertRaises(weather.Unreached):
            forecasts.weather(TESTVILLE)

    def test_a_forecast_is_put_together_once_until_something_new_is_read(self):
        clock = Clock()
        forecasts = abroad(raw_forecast(), clock=clock)
        first = forecasts.weather(TESTVILLE)
        with mock.patch.object(forecasts, "assemble", wraps=forecasts.assemble) as put:
            clock.now += 60
            self.assertIs(forecasts.weather(TESTVILLE), first)
            put.assert_not_called()
            self.assertEqual(forecasts.weather({**TESTVILLE, "name": "Renamed"})["name"], "Renamed")
            clock.now = NOW_S + weather.MADE_S
            self.assertIsNot(forecasts.weather(TESTVILLE), first)
            second = forecasts.weather(TESTVILLE)
            forecasts.keep(("air", weather.key_of(TESTVILLE)), None)
            self.assertIsNone(forecasts.weather(TESTVILLE)["air"], "what has just been read is in it at once")
            self.assertIsNotNone(second["air"])

    def test_an_hour_that_is_over_goes_at_once(self):
        clock = Clock(NOW_S + 3590)
        forecasts = abroad(raw_forecast(), clock=clock)
        before = forecasts.weather(TESTVILLE)["hours"][0]["at"]
        clock.now += 20
        self.assertNotEqual(forecasts.weather(TESTVILLE)["hours"][0]["at"], before)

    def test_who_has_all_they_need_doesnt_wait_for_a_round_under_way(self):
        forecasts = abroad(raw_forecast())
        forecasts.refresh([TESTVILLE])
        done = threading.Event()

        def ask():
            forecasts.refresh(w for w in [TESTVILLE] if not forecasts.ready(w))
            forecasts.weather(TESTVILLE)
            done.set()

        with forecasts.fetching:  # a slow source is being read
            threading.Thread(target=ask, daemon=True).start()
            self.assertTrue(done.wait(2))

    def test_a_source_that_failed_is_left_alone_a_while(self):
        fetch, clock = Fetcher(weather.Unreached("down")), Clock()
        forecasts = weather.Forecasts(fetch, clock, bom=no_bureau)
        for _ in range(3):
            with self.assertRaises(weather.Unreached):
                forecasts.weather(TESTVILLE)
        self.assertEqual(len(fetch.urls), 1)
        clock.now += weather.RETRY_S
        with self.assertRaises(weather.Unreached):
            forecasts.weather(TESTVILLE)
        self.assertEqual(len(fetch.urls), 2)

    def test_places_are_searched_once_an_hour_and_shaped(self):
        hits = [{"name": "Testville", "latitude": 10.123, "longitude": 20.456, "admin1": "North", "country": "Nowhere"},
                {"name": "No Coordinates"}, "junk", {"name": " ", "latitude": 1, "longitude": 1}]
        hits += [{"name": f"Testville {i}", "latitude": i, "longitude": i} for i in range(12)]
        fetch, clock = Fetcher({"results": hits}), Clock()
        forecasts = weather.Forecasts(fetch, clock)
        found = forecasts.search("Testville")
        self.assertEqual(found[0], {"name": "Testville", "area": "North", "country": "Nowhere", "lat": 10.12, "lon": 20.46})
        self.assertEqual(found[1], {"name": "Testville 0", "area": None, "country": None, "lat": 0.0, "lon": 0.0})
        self.assertEqual(len(found), weather.MAX_PLACES)
        self.assertEqual(forecasts.search("testville"), found)
        self.assertEqual(len(fetch.urls), 1)
        self.assertEqual(urlsplit(fetch.urls[0]).netloc, "geocoding-api.open-meteo.com")
        self.assertEqual(weather.Forecasts(Fetcher({}), Clock()).search("Nowhere"), [])

    def test_a_search_needs_two_to_sixty_plain_characters(self):
        self.assertEqual(weather.query_of("  Te "), "Te")
        for bad in ("", "T", " T ", "x" * 61, "Test\nville", None):
            self.assertIsNone(weather.query_of(bad), repr(bad))


class Api(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-weather-api-")
        self.addCleanup(shutil.rmtree, self.home)
        self.log = HubLog(self.home)

    def get(self, path, forecasts, **query):
        ask = api.Ask(None, self.log, USER, datetime(2027, 1, 15, 19), lambda name, fallback: query.get(name, fallback))
        with mock.patch.object(weather, "FORECASTS", forecasts):
            return api.answer(path, ask)

    def test_no_place_no_weather_and_no_fetch(self):
        fetch = Fetcher(raw_forecast())
        self.assertEqual(self.get("/api/v1/weather", weather.Forecasts(fetch, Clock())), {"place": None})
        self.assertEqual(fetch.urls, [])

    def test_the_weather_at_the_place_picked(self):
        weather.set_place(self.log, USER, {"name": "Testville", "lat": 10, "lon": 20})
        doc = self.get("/api/v1/weather", weather.Forecasts(Fetcher(raw_forecast()), Clock()))
        self.assertEqual(doc["place"], {"name": "Testville", "lat": 10.0, "lon": 20.0})
        self.assertEqual((doc["now"]["temp"], len(doc["hours"]), len(doc["days"])), (24.5, 24, 7))

    def test_unreached_is_the_place_with_no_weather(self):
        weather.set_place(self.log, USER, {"name": "Testville", "lat": 10, "lon": 20})
        doc = self.get("/api/v1/weather", weather.Forecasts(Fetcher(weather.Unreached("down")), Clock()))
        self.assertEqual((doc["place"]["name"], doc["now"], doc["hours"], doc["days"]), ("Testville", None, [], []))

    def test_places_by_their_words(self):
        forecasts = weather.Forecasts(Fetcher({"results": [{"name": "Testville", "latitude": 1, "longitude": 2}]}), Clock())
        self.assertEqual(self.get("/api/v1/weather/places", forecasts, q="Test")["places"][0]["name"], "Testville")
        with self.assertRaises(api.BadRequest):
            self.get("/api/v1/weather/places", forecasts, q="T")
        down = weather.Forecasts(Fetcher(weather.Unreached("down")), Clock())
        self.assertEqual(self.get("/api/v1/weather/places", down, q="Test"), {"places": None})

    def test_one_places_detail_by_its_id(self):
        weather.set_places(self.log, USER, {"places": [TESTVILLE]}, 0)
        doc = self.get("/api/v1/forecast/detail", abroad(raw_forecast()), place="10.00,20.00")
        self.assertEqual((doc["id"], doc["hours"]["temp"][0], len(doc["models"])), ("10.00,20.00", 24.5, 5))
        for other in ("", "3.00,4.00", "x"):
            with self.assertRaises(api.BadRequest):
                self.get("/api/v1/forecast/detail", abroad(raw_forecast()), place=other)
        down = self.get("/api/v1/forecast/detail", abroad(weather.Unreached("down")), place="10.00,20.00")
        self.assertEqual((down["hours"], down["air"], down["models"]), (None, None, []))

    def test_the_index_lists_them(self):
        self.assertIn("/api/v1/weather", api.ROUTES)
        self.assertIn("/api/v1/weather/places", api.ROUTES)

    def test_every_place_kept_with_the_one_unreached_among_them(self):
        weather.set_places(self.log, USER, {"places": [TESTVILLE, {"name": "Elsewhere", "lat": 3, "lon": 4}]}, 0)
        forecasts = abroad(raw_forecast(), weather.Unreached("down"))
        doc = self.get("/api/v1/forecast", forecasts)
        self.assertEqual((doc["version"], doc["watch"], doc["notices"], doc["settings"]), (1, "10.00,20.00", [], weather.NOTICES))
        self.assertEqual([(p["name"], len(p["days"])) for p in doc["places"]], [("Testville", 14), ("Elsewhere", 0)])
        self.assertIsNone(doc["places"][1]["now"])


class Glance(unittest.TestCase):
    """The Today page's tile."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-glance-")
        self.addCleanup(shutil.rmtree, self.home)
        self.log = HubLog(self.home)

    def glance(self, forecasts):
        with mock.patch.object(weather, "FORECASTS", forecasts):
            return weather.glance(self.log.db(USER))

    def test_the_main_places_day_with_this_hour_as_it_is_now(self):
        weather.set_places(self.log, USER, {"places": [TESTVILLE, {"name": "Elsewhere", "lat": 3, "lon": 4}]}, 0)
        forecasts = abroad(raw_forecast())
        full = forecasts.weather(TESTVILLE)
        found = self.glance(forecasts)
        self.assertEqual((found["name"], found["temp"], found["words"], found["high"], found["low"], found["rain"], found["warning"]),
                         ("Testville", 24.5, "Partly cloudy", 27.0, 17.0, 10, None))
        self.assertEqual([h["at"] for h in found["hours"]], [h["at"] for h in full["hours"][:12]])
        self.assertEqual([h["temp"] for h in found["hours"]], [24.5] + [h["temp"] for h in full["hours"][1:12]])
        warned = {**full, "warnings": [{"event": "Wind", "headline": "Wind warning", "text": "…", "severity": "Minor"}], "now": {**full["now"], "temp": 19.0}}
        with mock.patch.object(forecasts, "weather", lambda where: warned):
            found = self.glance(forecasts)
        self.assertEqual((found["warning"], found["hours"][0]["temp"]), ({"event": "Wind", "headline": "Wind warning"}, 19.0))

    def test_the_page_never_waits_for_a_source(self):
        fetch = Fetcher(raw_forecast())
        self.assertIsNone(self.glance(weather.Forecasts(fetch, Clock())))
        weather.set_places(self.log, USER, {"places": [TESTVILLE]}, 0)
        self.assertIsNone(self.glance(weather.Forecasts(fetch, Clock())))
        self.assertEqual(fetch.urls, [])

    def test_a_clear_sky_is_sunny_while_the_sun_is_up(self):
        self.assertEqual([wx_notices.words_for(c, day) for day in (True, False) for c in (0, 1, 2)],
                         ["Sunny", "Mostly sunny", "Partly cloudy", "Clear", "Mostly clear", "Partly cloudy"])


class OverHttp(unittest.TestCase):
    """Picking the place through the real server: the logins that may, and what it answers."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="xrnhub-weather-http-")
        home = os.path.join(cls.folder, "home")
        os.makedirs(home)
        users = os.path.join(cls.folder, "users")
        with open(users, "w") as f:
            f.write(f"{USER}:{bcrypt.hashpw(PW.encode(), bcrypt.gensalt(4)).decode()}\n")
        cls.hub = xrnhub.Hub(os.path.join(cls.folder, "data"), users, home, os.path.join(support.ROOT, "web"))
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
        patch = mock.patch.object(weather, "FORECASTS", weather.Forecasts(Fetcher(raw_forecast()), Clock()))
        patch.start()
        self.addCleanup(patch.stop)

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

    def test_the_owner_picks_a_place_and_reads_its_weather(self):
        place = {"name": "Testville", "lat": 10.5, "lon": 20.25}
        status, out = self.call("POST", "/xrnhub/api/weather/place", self.basic(), place)
        self.assertEqual((status, json.loads(out)), (200, {"place": place}))
        status, out = self.call("GET", "/api/v1/weather", self.basic())
        doc = json.loads(out)
        self.assertEqual((status, doc["place"], doc["now"]["code"]), (200, place, 2))
        status, out = self.call("POST", "/api/weather/place", self.basic(), {"name": None})
        self.assertEqual((status, json.loads(out)), (200, {"place": None}))

    def test_the_list_is_written_over_the_version_read(self):
        def put(body, version=None, auth=None):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            headers = {"Authorization": auth or self.basic(), "Content-Type": "application/json"}
            if version is not None:
                headers["If-Match"] = f'"{version}"'
            c.request("PUT", "/xrnhub/api/weather/places", body=json.dumps(body).encode(), headers=headers)
            r = c.getresponse()
            out = r.read()
            c.close()
            return r.status, out, r.headers.get("ETag")

        version = json.loads(self.call("GET", "/api/v1/forecast", self.basic())[1])["version"]
        body = {"places": [{"name": "Testville", "lat": 10.5, "lon": 20.25}]}
        self.assertEqual(put(body)[0], 428)
        status, out, tag = put(body, version)
        self.assertEqual((status, json.loads(out)["version"], tag), (200, version + 1, f'"{version + 1}"'))
        self.assertEqual(put(body, version)[::2], (412, f'"{version + 1}"'))
        self.assertEqual(put(body, "x")[0], 412)
        self.assertEqual(put({"places": 1}, version + 1)[0], 400)
        self.assertEqual(put(body, version + 1, f"Bearer {self.token}")[0], 401, "a read-only token can't")

    def test_the_today_page_has_the_main_places(self):
        today = lambda: json.loads(self.call("GET", "/xrnhub/api/today", self.basic())[1])["weather"]
        self.call("POST", "/api/weather/place", self.basic(), {"name": "Testville", "lat": 10, "lon": 20})
        self.call("GET", "/api/v1/forecast", self.basic())  # reads every place there is
        self.assertEqual((today()["name"], len(today()["hours"])), ("Testville", 12))

    def test_a_forecast_the_caller_has_isnt_sent_again(self):
        kept = weather.places(self.hub.log.db(USER))
        weather.set_places(self.hub.log, USER, {"places": [{"name": "Testville", "lat": 10.5, "lon": 20.25}]}, kept["version"])

        def ask(tag=None):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("GET", "/api/v1/forecast", headers={"Authorization": self.basic(), **({"If-None-Match": tag} if tag else {})})
            r = c.getresponse()
            out = r.read()
            c.close()
            return r.status, r.getheader("ETag"), out

        status, tag, out = ask()
        self.assertEqual((status, tag), (200, f'"{hashlib.sha256(out).hexdigest()}"'))
        self.assertEqual(ask(tag), (304, tag, b""))
        self.assertEqual(ask('"another"')[0], 200)
        weather.FORECASTS.clock.now += 3600
        self.assertEqual(ask(tag)[0], 200, "an hour on it's another forecast")

    def test_a_bad_place_is_refused(self):
        status, out = self.call("POST", "/api/weather/place", self.basic(), {"name": "Testville", "lat": 100, "lon": 0})
        self.assertEqual(status, 400)

    def test_a_read_only_token_reads_the_weather_but_cant_pick_the_place(self):
        bearer = f"Bearer {self.token}"
        self.assertEqual(self.call("GET", "/api/v1/weather", bearer)[0], 200)
        self.assertEqual(self.call("POST", "/api/weather/place", bearer, {"name": None})[0], 401)

    def test_no_login_no_weather(self):
        self.assertEqual(self.call("GET", "/api/v1/weather")[0], 401)
        self.assertEqual(self.call("POST", "/api/weather/place", None, {"name": None})[0], 401)


if __name__ == "__main__":
    unittest.main()
