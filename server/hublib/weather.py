"""The weather at the places each user keeps, for every app that shows it: xrnwea on the phone, the
watch (through xrnfit), and the hub's own page.

The places are names with their coordinates from Open-Meteo's place search, a town or suburb's centre and
never a device's position; nothing here asks where anyone is. One of them is the watch's, which xrnfit
picks.

Each place's forecast is put together from what was last read (wx_sources):
- the hours, and the days for which there is nothing better: five models blended (wx_blend), each put
  right by what it has been off by at the nearest station (wx_score);
- in Australia, the Bureau of Meteorology's own forecast for the first week's days, the nearest station's
  reading for now, and the warnings in force.
A source that can't be reached leaves its last answer standing until it's too old, and then its part out."""
import json
import math
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import wx_blend, wx_notices, wx_score, wx_sources
from .wx_sources import (BOM_FILES, BOM_FORECASTS, MODELS, Bom, Map, Unreached, air_of, air_url, bom_forecast,
                         bom_stations, bom_warning, fetch_json, models_of, models_url, nearest_station, sea_of, sea_url, usual_of, usual_url, whole)

SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_place(
    id INTEGER PRIMARY KEY CHECK (id = 1), name TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
    at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS weather_list(
    id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL, doc TEXT NOT NULL, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS weather_notices(
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, at INTEGER NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
    until INTEGER);
"""

GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
SOURCE = "Open-Meteo"
BUREAU = "Bureau of Meteorology"
MAX_NAME = 80
MAX_QUERY = 60
MAX_PLACES = 8  # a search's answers
MAX_KEPT = 12  # places kept
SEARCH_FRESH_S = 3600
# How old each part may be before it's asked for again, and before it's no longer shown.
FRESH_S = {"models": 3600, "air": 3600, "forecast": 3600, "stations": 1200, "warnings": 600, "sea": 3600}
STALE_S = {"models": 12 * 3600, "air": 6 * 3600, "forecast": 24 * 3600, "stations": 2 * 3600, "warnings": 2 * 3600,
           "sea": 12 * 3600}
SIDE_BY_SIDE = 4
MADE_S = 300  # how long a place's forecast stands once put together, while nothing new is read: a round of the server's own
USUAL_EVERY_S = 3600  # years of days count for hundreds of ordinary questions, and a day has so many
USUAL_RETRY_S = 6 * 3600
RETRY_S = 300  # after a source failed, so a page doesn't wait on it each time
HOURS, DAYS = 48, 14
SHORT_HOURS, SHORT_DAYS = 24, 7  # /api/v1/weather, what the watch takes
GLANCE_HOURS = 12  # the Today page's tile
NOTICES = {"warnings": True, "rain": "06:30", "tomorrow": "20:00", "change": True}


class BadPlace(ValueError):
    pass


class Changed(Exception):
    """The list isn't the version the caller read."""


# ---- the places -------------------------------------------------------------------------------


def coordinate(value, most):
    """[value] rounded to two places (about a kilometre), or None when it isn't one within ±[most]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > most:
        return None
    return round(float(value), 2)


def clean_place(doc):
    """{"name", "lat", "lon", "area", "country"} from a caller, checked. Raises BadPlace."""
    if not isinstance(doc, dict):
        raise BadPlace("a place must be an object")
    name = doc.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME or not plain(name):
        raise BadPlace(f"name must be 1 to {MAX_NAME} characters")
    lat, lon = coordinate(doc.get("lat"), 90), coordinate(doc.get("lon"), 180)
    if lat is None or lon is None:
        raise BadPlace("lat must be a number from -90 to 90, and lon from -180 to 180")
    kept = {"name": name.strip(), "lat": lat, "lon": lon}
    for field in ("area", "country"):
        if isinstance(doc.get(field), str) and plain(doc[field]) and doc[field].strip():
            kept[field] = doc[field].strip()[:MAX_NAME]
    return kept


def plain(value):
    return not any(ord(c) < 32 or ord(c) == 127 for c in value)


def key_of(where):
    return f"{where['lat']:.2f},{where['lon']:.2f}"


def place(db):
    """The watch's place, {"name", "lat", "lon"}, or None before one is picked."""
    row = db.execute("SELECT name, lat, lon FROM weather_place WHERE id = 1").fetchone()
    return {"name": row[0], "lat": row[1], "lon": row[2]} if row else None


def set_place(log, user, doc, now_ms=None):
    """Keeps the watch's place from a POST body, {"name": "…", "lat": -33.87, "lon": 151.21}, adding it to
    the places when it isn't one, or forgets it with {"name": null}. Returns the place now kept, or
    None. Raises BadPlace, and keeps nothing, for a bad body."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if not isinstance(doc, dict) or "name" not in doc:
        raise BadPlace('body must be {"name", "lat", "lon"}, or {"name": null}')
    db = log.db(user)
    if doc["name"] is None:
        with db:
            db.execute("DELETE FROM weather_place")
        return None
    kept = clean_place(doc)
    listed = places(db)
    with db:
        keep_watch(db, kept, now_ms)
        if key_of(kept) not in map(key_of, listed["places"]) and len(listed["places"]) < MAX_KEPT:
            write_list(db, listed, {**listed, "places": [*listed["places"], kept]}, now_ms)
    return place(db)


def keep_watch(db, kept, now_ms):
    db.execute("INSERT OR REPLACE INTO weather_place(id, name, lat, lon, at) VALUES(1,?,?,?,?)",
               (kept["name"], kept["lat"], kept["lon"], now_ms))


def write_list(db, old, new, now_ms):
    doc = {"places": new["places"], "notices": new["notices"]}
    db.execute("INSERT OR REPLACE INTO weather_list(id, version, doc, at) VALUES(1,?,?,?)",
               (old["version"] + 1, json.dumps(doc, ensure_ascii=False, separators=(",", ":")), now_ms))


def places(db):
    """{"version", "places", "notices"}: the places in their order, the first being the main one. Before any
    list is written it's the watch's place alone, version 0."""
    row = db.execute("SELECT version, doc FROM weather_list WHERE id = 1").fetchone()
    if row:
        doc = json.loads(row[1])
        return {"version": row[0], "places": doc["places"], "notices": {**NOTICES, **doc.get("notices", {})}}
    watch = place(db)
    return {"version": 0, "places": [watch] if watch else [], "notices": dict(NOTICES)}


def glance(db):
    """The main place's weather as the Today page's tile shows it, from what has been read already: the page
    never waits for a source. None without a place or a forecast."""
    kept = places(db)["places"]
    if not kept or not FORECASTS.ready(kept[0]):
        return None
    try:
        full = FORECASTS.weather(kept[0])
    except Unreached:  # it went too old to show just now
        return None
    now, hours = full["now"], full["hours"][:GLANCE_HOURS]
    if now is None or not hours:
        return None
    today = next((d for d in full["days"] if d["day"] == hours[0]["at"][:10]), None)
    return {
        "name": full["name"], "temp": now["temp"], "words": wx_notices.words_for(now["code"], now["day"]),
        "high": today and today["max"], "low": today and today["min"], "rain": today and today["rain"],
        "warning": next(({"event": w["event"], "headline": w["headline"]} for w in full["warnings"]), None),
        # The first hour is the one at hand: it reads as the temperature now does.
        "hours": [{"at": h["at"], "temp": h["temp"] if i or now["temp"] is None else now["temp"], "rain": h["rain"]}
                  for i, h in enumerate(hours)],
    }


def set_places(log, user, doc, version, now_ms=None):
    """Writes the whole list, {"places": […], "notices": {…}}, over [version]; `notices` may be left out. The
    watch's place moves to the first when it's no longer in the list. Raises BadPlace or Changed."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if not isinstance(doc, dict) or not isinstance(doc.get("places"), list) or len(doc["places"]) > MAX_KEPT:
        raise BadPlace(f'body must be {{"places": […]}}, at most {MAX_KEPT}')
    kept = [clean_place(p) for p in doc["places"]]
    if len(set(map(key_of, kept))) != len(kept):
        raise BadPlace("the same place twice")
    db = log.db(user)
    db.execute("BEGIN IMMEDIATE")  # two phones' lists read and written one after the other
    with db:
        old = places(db)
        if old["version"] != version:
            raise Changed()
        write_list(db, old, {"places": kept, "notices": clean_notices(doc.get("notices", {}), old["notices"])}, now_ms)
        watch = place(db)
        if kept and (watch is None or key_of(watch) not in map(key_of, kept)):
            keep_watch(db, kept[0], now_ms)
    return places(db)


def clean_notices(doc, old):
    """Which notices are wanted: `warnings` and `change` on or off, `rain` and `tomorrow` at a time of day or
    off (null)."""
    if not isinstance(doc, dict) or any(name not in NOTICES for name in doc):
        raise BadPlace("notices must be " + ", ".join(NOTICES))
    kept = dict(old)
    for name, value in doc.items():
        if isinstance(NOTICES[name], bool):
            if not isinstance(value, bool):
                raise BadPlace(f"{name} must be true or false")
        elif value is not None:
            try:
                value = datetime.strptime(value, "%H:%M").strftime("%H:%M")
            except (TypeError, ValueError):
                raise BadPlace(f'{name} must be a time, as "06:30", or null') from None
        kept[name] = value
    return kept


# ---- reading the sources ----------------------------------------------------------------------


class Forecasts:
    """What each source last said, and each place's forecast out of it. [fetch] takes a URL and gives its
    JSON, [bom] opens the Bureau's server, [clock] gives seconds (tests pass their own)."""

    def __init__(self, fetch=fetch_json, clock=time.time, bom=Bom, atlas=None):
        self.fetch = fetch
        self.clock = clock
        self.bom = bom
        self.atlas = atlas or Map()
        self.scores = None
        self.usuals = {}  # place -> (the year it was read in, wx_sources.usual_of)
        self.usual_asked = -math.inf  # when the archive last was
        self.kept = {}  # (part, place or state) -> (read at, what it said)
        self.tried = {}  # the same -> when it last failed
        self.found = {}  # query -> (read at, places)
        self.reads = 0  # how many answers have come in
        self.made = {}  # place -> (reads then, half hour, put together at, its forecast)
        self.lock = threading.Lock()
        self.fetching = threading.Lock()  # one round at a time: a burst of requests makes one call

    def keep_in(self, folder):
        self.scores = wx_score.Scores(folder)

    def due(self, key):
        now = self.clock()
        with self.lock:
            kept, failed = self.kept.get(key), self.tried.get(key)
        return (kept is None or now - kept[0] >= FRESH_S[key[0]]) and (failed is None or now - failed >= RETRY_S)

    def held(self, part, key):
        """What [part] last said for [key], or None once it's too old."""
        with self.lock:
            kept = self.kept.get((part, key))
        return kept[1] if kept and self.clock() - kept[0] < STALE_S[part] else None

    def keep(self, key, said):
        with self.lock:
            self.kept[key] = (self.clock(), said)
            self.reads += 1
            self.tried.pop(key, None)

    def failed(self, key):
        with self.lock:
            self.tried[key] = self.clock()

    def refresh(self, wanted):
        """Reads whatever is due for the places [wanted]: each of Open-Meteo's two services one request after
        another, as it asks, and beside them the Bureau, each state on a connection of its own."""
        wanted = list(wanted)
        if not wanted:  # else a page that has all it needs would wait for a round under way
            return
        with self.fetching:
            states = {near["state"] for near in (self.atlas.forecast(w["lat"], w["lon"]) for w in wanted) if near}
            rounds = [lambda: self.read_open_meteo("models", models_url, models_of, wanted),
                      lambda: self.read_open_meteo("air", air_url, air_of, wanted),
                      lambda: self.read_open_meteo("sea", sea_url, sea_of, wanted)]
            for state in sorted(states):
                due = [key for key in ((part, state) for part in ("forecast", "stations", "warnings")) if self.due(key)]
                if due:
                    rounds.append(lambda due=due: self.read_bureau(due))
            with ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
                for done in [pool.submit(one) for one in rounds]:
                    done.result()
            with self.lock:
                now = self.clock()
                self.kept = {k: v for k, v in self.kept.items() if now - v[0] < STALE_S[k[0]]}

    def read_open_meteo(self, part, url, read, wanted):
        for where in wanted:
            key = (part, key_of(where))
            if self.due(key):
                try:
                    self.keep(key, read(self.fetch(url(where["lat"], where["lon"]))))
                except Unreached:
                    self.failed(key)

    def usual(self, key):
        """(year, dates) for the place [key], or None before it has been read."""
        with self.lock:
            kept = self.usuals.get(key)
        if kept is None and self.scores:
            kept = self.scores.usual(key)
            if kept:
                with self.lock:
                    self.usuals[key] = kept
        return kept

    def read_usual(self, wanted):
        """Reads what the days are usually like for the first of [wanted] it isn't known for, or not since last
        year: one place in USUAL_EVERY_S, and never while a page waits."""
        if 0 <= self.clock() - self.usual_asked < USUAL_EVERY_S:
            return
        today = datetime.fromtimestamp(self.clock(), timezone.utc).date()
        for where in wanted:
            key, now = key_of(where), self.clock()
            kept = self.usual(key)
            with self.lock:
                failed = self.tried.get(("usual", key))
            if kept and kept[0] >= today.year or failed is not None and now - failed < USUAL_RETRY_S:
                continue
            self.usual_asked = now
            try:
                found = usual_of(self.fetch(usual_url(where["lat"], where["lon"], today)))
            except Unreached:
                self.failed(("usual", key))
                return
            if self.scores:
                self.scores.keep_usual(key, today.year, found)
            with self.lock:
                self.usuals[key] = (today.year, found)
                self.reads += 1
            return

    def read_bureau(self, due):
        try:
            with self.bom() as bom:
                for part, state in due:
                    try:
                        self.keep((part, state), self.bureau_part(bom, part, state))
                    except Unreached:
                        self.failed((part, state))
        except Unreached:
            for key in due:
                self.failed(key)

    @staticmethod
    def bureau_part(bom, part, state):
        product = BOM_FORECASTS[state]
        if part == "forecast":
            return bom_forecast(bom.read(f"{BOM_FILES}/{product}.xml"))
        if part == "stations":
            return bom_stations(bom.read(f"{BOM_FILES}/{product[:3]}60920.xml"))
        found = []
        for name in bom.names(BOM_FILES, f"{product[:3]}*.cap.xml")[:40]:
            try:
                warning = bom_warning(bom.read(f"{BOM_FILES}/{name}", 512 * 1024))
            except Unreached:
                continue  # one warning that can't be read doesn't hide the others
            if warning:
                found.append(warning)
        return found

    # ---- a place's forecast -------------------------------------------------------------------

    def ready(self, where):
        """Whether there's a forecast for [where] without asking anyone."""
        return self.held("models", key_of(where)) is not None

    def weather(self, where):
        """[where]'s whole forecast (docs/api.md), reading first what it has never had. Raises Unreached when
        there's nothing to show. It's put together once for everyone who asks before something new is read, or MADE_S
        have passed, or the half hour is over: callers share it, so none may change it."""
        if not self.ready(where):
            self.refresh([where])
        models = self.held("models", key_of(where))
        if models is None:
            raise Unreached("no forecast")
        now_s, name = self.clock(), json.dumps(where, sort_keys=True)
        with self.lock:
            reads, made = self.reads, self.made.get(name)
        if made and made[:2] == (reads, now_s // 1800) and 0 <= now_s - made[2] < MADE_S:
            return made[3]
        full = self.assemble(where, models)
        with self.lock:
            self.made = {k: v for k, v in self.made.items() if now_s - v[2] < MADE_S}
            self.made[name] = (reads, now_s // 1800, now_s, full)
        return full

    def worked(self, where, models, now_s):
        """What [where]'s forecast is made of: {"hours", "days"} blended, put right and met, with the Bureau's
        "official" days, "station" and "warnings" beside them and the "blended" days before its word went on them."""
        key, zone = key_of(where), timezone(timedelta(seconds=models["offset"]))
        today = datetime.fromtimestamp(now_s, zone).date().isoformat()
        near = self.atlas.forecast(where["lat"], where["lon"])
        official, station, warnings = [], None, []
        if near:
            official = (self.held("forecast", near["state"]) or {}).get(near["code"], [])
            station = nearest_station(self.held("stations", near["state"]) or [], where["lat"], where["lon"], now_s)
            warnings = [w for w in self.held("warnings", near["state"]) or []
                        if near["district"] in w["areas"] and not w["over"] and (w["until"] is None or w["until"] > now_s)]
        hours = wx_blend.hours_of(models)
        off = self.scores.off(key, today) if self.scores else (lambda source, ahead: (0.0, 0.0))
        days = wx_blend.days_of(models, hours, off)
        blended = [{"source": "blend", "day": d["day"], "high": d["max"], "low": d["min"], "rain": d["rain"]} for d in days]
        self.headline(days, official, station, today)
        wx_blend.meet(hours, days)
        return {"zone": zone, "today": today, "near": near, "official": official, "station": station, "warnings": warnings,
                "hours": hours, "days": days, "blended": blended}

    def assemble(self, where, models):
        now_s = self.clock()
        key, made = key_of(where), self.worked(where, models, now_s)
        zone, today, near, station, hours, days = (made[k] for k in ("zone", "today", "near", "station", "hours", "days"))
        official, warnings = made["official"], made["warnings"]
        if self.scores and station:
            self.keep_score(key, models["offset"], days, made["blended"], official, station, today, now_s)
        air = self.held("air", key)
        self.beside_usual(key, days)
        return {
            "id": key, **where, "timezone": models["timezone"], "fetched": iso(self.read_at("models", key), zone),
            "now": self.now(hours, station, models, now_s, zone),
            "hours": [hour_doc(h, models, zone) for h in hours if h["at"] > now_s - 3600][:HOURS],
            "days": [day_doc(d, models, zone) for d in days if d["day"] >= today][:DAYS],
            "air": air and {k: air[k] for k in ("aqi", "pm25", "pm10")},
            "sea": self.sea_now(key, now_s),
            "warnings": [{**{k: w[k] for k in ("id", "event", "headline", "text", "severity")},
                          "sent": iso(w["sent"], zone), "until": iso(w["until"], zone)} for w in warnings],
            "radar": self.atlas.radar(where["lat"], where["lon"]),
            "official": {"name": near["name"], "forecast": bool(official), "station": station["name"] if station else None,
                         "warnings": self.held("warnings", near["state"]) is not None} if near else None,
            "sources": [SOURCE] + ([BUREAU] if official or station or warnings else []),
        }

    def detail(self, where):
        """Every hour at [where] there's a forecast for, the air's, and what each model says by itself (docs/api.md).
        In columns: a fortnight of hours is 336, and a name on every figure would be most of the answer."""
        if not self.ready(where):
            self.refresh([where])
        key, now_s = key_of(where), self.clock()
        models = self.held("models", key)
        if models is None:
            raise Unreached("no forecast")
        made = self.worked(where, models, now_s)
        zone = made["zone"]
        left = [i for i, h in enumerate(made["hours"]) if h["at"] > now_s - 3600 and h["temp"] is not None]
        first, last = (left[0], left[-1] + 1) if left else (0, 0)
        hours = [hour_doc(h, models, zone) for h in made["hours"][first:last]]
        air = (self.held("air", key) or {}).get("hourly")

        def left_of(held, fields):
            since = next((i for i, at in enumerate(held["times"]) if at > now_s - 3600), None) if held else None
            return None if since is None else {"from": iso(held["times"][since], zone), **{k: held[k][since:] for k in fields}}

        return {
            "id": key, "timezone": models["timezone"], "fetched": iso(self.read_at("models", key), zone),
            "hours": {"from": hours[0]["at"], **{k: [h[k] for h in hours] for k in hours[0] if k != "at"}} if hours else None,
            "air": left_of(air, wx_sources.AIR_HOURLY),
            "sea": left_of(self.held("sea", key), wx_sources.SEA_HOURLY),
            "models": [{"id": m, "name": wx_sources.MODEL_NAMES[m],
                        **{k: [rounded(v) for v in fields[k][first:last]] for k in ("temp", "mm", "windKmh")}}
                       for m, fields in models["models"].items()],
        }

    def beside_usual(self, key, days):
        """Puts on each of [days] what its high and low usually are (`usual`). The past is one model's own, so it's
        moved by how far the forecast as it's shown stands from that model's, over all the days alike. Part of
        that is only what the two make of this fortnight, so it counts for less, as in wx_score.off."""
        dates = (self.usual(key) or (0, {}))[1]
        same = [(d, d["by"][wx_sources.USUAL_MODEL]) for d in days if wx_sources.USUAL_MODEL in d["by"]]
        if not dates or not same:
            return
        moved = [sum(d[k] - model[k] for d, model in same) / (len(same) + wx_score.SLOW) for k in ("max", "min")]
        for day in days:
            usual = dates.get(day["day"][5:])
            if usual:
                day["usual"] = [usual[0] + moved[0], usual[1] + moved[1]]

    def sea_now(self, key, now_s):
        """The sea at this hour, or None where there is none."""
        sea = self.held("sea", key)
        spot = next((i for i, at in enumerate(sea["times"]) if at <= now_s < at + 3600), None) if sea else None
        found = None if spot is None else {k: sea[k][spot] for k in wx_sources.SEA_HOURLY}
        return found if found and (found["waveM"] is not None or found["temp"] is not None) else None

    def read_at(self, part, key):
        with self.lock:
            kept = self.kept.get((part, key))
        return kept[0] if kept else None

    @staticmethod
    def headline(days, official, station, today):
        """Puts the Bureau's word on each day it has one for, and on today what was measured: its high once the
        station has passed it, and the night's low."""
        said = {d["day"]: d for d in official}
        for day in days:
            bureau = said.get(day["day"])
            day["official"], day["words"], day["range"] = bool(bureau), None, None
            if bureau:
                for field, theirs in (("max", "max"), ("min", "min"), ("code", "code"), ("rain", "rain")):
                    if bureau[theirs] is not None:
                        day[field] = bureau[theirs]
                day["words"], day["range"] = bureau["words"], bureau["mm"]
                if bureau["mm"]:
                    day["mm"] = None  # the blend's amount beside the Bureau's range would be a second opinion
            if day["day"] == today and station:
                high, low = station["high"], station["low"]
                if high and high["day"] == today:
                    day["max"] = max(day["max"], high["temp"])
                if low and low["day"] == today:
                    day["min"] = low["temp"]
            day["highs"] = [min(day["highs"][0], day["max"]), max(day["highs"][1], day["max"])]
            day["lows"] = [min(day["lows"][0], day["min"]), max(day["lows"][1], day["min"])]

    def keep_score(self, key, offset, days, blended, official, station, today, now_s):
        rows = list(blended)
        rows += [{"source": "bom", "day": d["day"], "high": d["max"], "low": d["min"], "rain": d["rain"]} for d in official]
        rows += [{"source": m, "day": d["day"], "high": b["max"], "low": b["min"], "rain": b["rain"]}
                 for d in days for m, b in d["by"].items()]
        self.scores.keep_seen(key, station, offset)
        self.scores.keep_made(key, today, datetime.fromtimestamp(now_s, timezone(timedelta(seconds=offset))).hour, rows)

    @staticmethod
    def now(hours, station, models, now_s, zone):
        """The weather now: the station's reading where there is one, with what it doesn't measure from the hours."""
        found = wx_blend.at_moment(hours, now_s)
        if found is None and station is None:
            return None
        found = found or {}
        if station:
            found = {**found, **{k: station[k] for k in ("temp", "feels", "dew", "humidity", "windKmh", "gustKmh", "windDir",
                                                         "pressureHpa") if station[k] is not None}}
        return {
            "at": iso(station["at"] if station else now_s, zone), "station": station["name"] if station else None,
            "temp": rounded(found.get("temp")), "feels": rounded(found.get("feels")), "code": found.get("code"),
            "day": daylight(models, now_s), "humidity": whole(found.get("humidity")), "dew": rounded(found.get("dew")),
            "windKmh": rounded(found.get("windKmh")), "gustKmh": rounded(found.get("gustKmh")),
            "windDir": whole(found.get("windDir")), "uv": rounded(found.get("uv")),
            "pressureHpa": rounded(found.get("pressureHpa")), "cloud": whole(found.get("cloud")),
            "mmSince9": rounded(station["mmSince9"]) if station else None,
        }

    def short(self, where):
        """[where]'s forecast as the watch takes it: now, SHORT_HOURS and SHORT_DAYS."""
        full = self.weather(where)
        now = full["now"]
        return {
            "fetched": full["fetched"], "timezone": full["timezone"],
            "now": now and {k: now[k] for k in ("at", "temp", "feels", "code", "day", "humidity", "windKmh", "windDir", "uv",
                                                "pressureHpa")},
            "hours": [{k: h[k] for k in ("at", "temp", "code", "rain", "windKmh", "windDir")} for h in full["hours"][:SHORT_HOURS]],
            "days": [{k: d[k] for k in ("day", "max", "min", "code", "rain", "uv", "sunrise", "sunset")}
                     for d in full["days"][:SHORT_DAYS]],
            "source": ", ".join(full["sources"]),
        }

    def search(self, query):
        """Places named like [query], at most MAX_PLACES: {"name", "area", "country", "lat", "lon"}.
        Raises Unreached."""
        key = query.casefold()
        now = self.clock()
        with self.lock:
            kept = self.found.get(key)
            if kept and now - kept[0] < SEARCH_FRESH_S:
                return kept[1]
        url = GEOCODE + "?" + urllib.parse.urlencode({"name": query, "count": MAX_PLACES, "language": "en", "format": "json"})
        found = places_of(self.fetch(url))
        with self.lock:
            self.found = {k: v for k, v in self.found.items() if now - v[0] < SEARCH_FRESH_S}
            self.found[key] = (now, found)
        return found


FORECASTS = Forecasts()


# ---- shaping the answers ----------------------------------------------------------------------


def rounded(value):
    return None if value is None else round(float(value), 1)


def iso(seconds, zone):
    if seconds is None:
        return None
    try:
        return datetime.fromtimestamp(seconds, zone).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


def daylight(models, at):
    """Whether the sun is up at [at]; None for a day whose sunrise isn't known."""
    for midnight, (rise, sets) in models["suns"].items():
        if midnight <= at < midnight + 86400:
            return rise <= at < sets
    return None


def hour_doc(hour, models, zone):
    return {"at": iso(hour["at"], zone), "temp": rounded(hour["temp"]), "feels": rounded(hour["feels"]), "code": hour["code"],
            "day": daylight(models, hour["at"]), "rain": whole(hour["rain"]), "mm": rounded(hour["mm"]),
            "windKmh": rounded(hour["windKmh"]), "gustKmh": rounded(hour["gustKmh"]), "windDir": whole(hour["windDir"]),
            "uv": rounded(hour["uv"]), "humidity": whole(hour["humidity"]), "dew": rounded(hour["dew"]),
            "cloud": whole(hour["cloud"]), "pressureHpa": rounded(hour["pressureHpa"])}


def day_doc(day, models, zone):
    midnight = int(datetime.fromisoformat(day["day"]).replace(tzinfo=zone).timestamp())
    rise, sets = models["suns"].get(midnight, (None, None))
    amounts = [b["mm"] for b in day["by"].values() if b["mm"] is not None]
    between = day["range"] or ([min(amounts), max(amounts)] if amounts else None)
    return {"day": day["day"], "max": rounded(day["max"]), "min": rounded(day["min"]),
            "highs": [rounded(v) for v in day["highs"]], "lows": [rounded(v) for v in day["lows"]], "code": day["code"],
            "words": day["words"], "rain": whole(day["rain"]), "mm": rounded(day["mm"]),
            "mmRange": between and [rounded(v) for v in between], "uv": rounded(day["uv"]), "gustKmh": rounded(day["gustKmh"]),
            "sunrise": iso(rise, zone), "sunset": iso(sets, zone), "official": day["official"],
            "usual": [rounded(v) for v in day["usual"]] if day.get("usual") else None}


def text(value, most=MAX_NAME):
    return value.strip()[:most] if isinstance(value, str) and value.strip() else None


def places_of(raw):
    """Open-Meteo's place search as /api/v1/weather/places gives it."""
    if not isinstance(raw, dict):
        raise Unreached("not a place search")
    found = []
    for hit in raw.get("results") or []:
        if not isinstance(hit, dict):
            continue
        name = text(hit.get("name"))
        lat, lon = coordinate(hit.get("latitude"), 90), coordinate(hit.get("longitude"), 180)
        if name is None or lat is None or lon is None:
            continue
        found.append({"name": name, "area": text(hit.get("admin1")), "country": text(hit.get("country")),
                      "lat": lat, "lon": lon})
        if len(found) == MAX_PLACES:
            break
    return found


def query_of(value):
    """A place search's words, or None when they can't be one."""
    value = value.strip() if isinstance(value, str) else ""
    return value if 2 <= len(value) <= MAX_QUERY and plain(value) else None
