"""Where the weather comes from, read and cut down to plain figures.

- Open-Meteo (open-meteo.com: free for non-commercial use, no key): five weather models' forecasts
  for any place, its air quality, the sea beside it, what its days are usually like, and its place search.
- The Bureau of Meteorology's public files (ftp.bom.gov.au, free for personal use; what it gives is
  © Bureau of Meteorology and isn't passed on): its own forecast for 684 Australian places, what its
  stations measured, the warnings in force, and the radar's pictures.

Both see the server's address and no login or name. FTP has no protection on the way, so a file from
there is read as if anyone had written it: a size limit, no entities, and no figure that couldn't be
the weather. A source that can't be read raises Unreached and the others carry on.
"""
import ftplib
import io
import json
import math
import os
import re
import statistics
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

AGENT = "xrnhub"
TIMEOUT_S = 15
MAX_JSON = 1024 * 1024
MAX_FILE = 4 * 1024 * 1024
MAX_PICTURE = 256 * 1024
MAX_TEXT = 4000

FORECAST = "https://api.open-meteo.com/v1/forecast"
AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"
MARINE = "https://marine-api.open-meteo.com/v1/marine"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
# The models, most of a year's scoring behind the choice (tools/weather_history.py).
MODELS = ("ecmwf_ifs", "ecmwf_aifs025_single", "icon_seamless", "ukmo_seamless", "gfs_seamless")
MODEL_NAMES = {"ecmwf_ifs": "ECMWF", "ecmwf_aifs025_single": "ECMWF AI", "icon_seamless": "ICON",
               "ukmo_seamless": "UK Met Office", "gfs_seamless": "GFS"}
DAYS = 14
HOURLY = {"temp": "temperature_2m", "feels": "apparent_temperature", "dew": "dew_point_2m",
          "humidity": "relative_humidity_2m", "mm": "precipitation", "rain": "precipitation_probability",
          "code": "weather_code", "cloud": "cloud_cover", "windKmh": "wind_speed_10m", "gustKmh": "wind_gusts_10m",
          "windDir": "wind_direction_10m", "pressureHpa": "pressure_msl", "uv": "uv_index"}

# What the air is made of, each on the US index's own scale, so they compare and the worst is the index.
AIR_HOURLY = {"aqi": "us_aqi", "pm25": "us_aqi_pm2_5", "pm10": "us_aqi_pm10", "no2": "us_aqi_nitrogen_dioxide",
              "o3": "us_aqi_ozone", "so2": "us_aqi_sulphur_dioxide", "co": "us_aqi_carbon_monoxide"}
AIR_DAYS = 5

SEA_HOURLY = {"waveM": "wave_height", "waveDir": "wave_direction", "waveS": "wave_period", "temp": "sea_surface_temperature"}
SEA_RANGE = {"waveM": (0, 40), "waveDir": (0, 360), "waveS": (0, 60), "temp": (-5, 45)}
SEA_DAYS = 7

# What a day is usually like: years of one record (ERA5), moved by how far one of the MODELS stood from it over
# the days both have. That model's own archive goes back two years only.
USUAL_PAST, USUAL_MODEL = "era5_seamless", "ecmwf_ifs"
USUAL_FROM = 2014
USUAL_LATE_DAYS = 7  # the record is so far behind
USUAL_NEAR = 7  # days either side of a date that count for it
USUAL_LEAST = 60  # figures a date needs, four years of 15 days; and days both must have

BOM_HOST = "ftp.bom.gov.au"
BOM_FILES = "/anon/gen/fwo"
BOM_RADAR = "/anon/gen/radar"
BOM_LAYERS = "/anon/gen/radar_transparencies"
# Each state's précis forecast; the stations' file is the state's letter and 60920. The ACT is in
# New South Wales's.
BOM_FORECASTS = {"NSW": "IDN11060", "VIC": "IDV10753", "QLD": "IDQ11295", "SA": "IDS10044", "WA": "IDW14199",
                 "TAS": "IDT16710", "NT": "IDD10207"}
NEAR_FORECAST_KM = 20
NEAR_STATION_KM = 25
NEAR_RADAR_KM = 200
RADAR_KM = {"4": 64, "3": 128, "2": 256}
MAX_TOWNS = 12
KM_A_DEGREE = 111.2
CITIES = frozenset(("Sydney", "Newcastle", "Wollongong", "Canberra", "Melbourne", "Geelong", "Ballarat", "Bendigo", "Brisbane",
                    "Cairns", "Townsville", "Mackay", "Rockhampton", "Bundaberg", "Toowoomba", "Adelaide", "Mount Gambier", "Perth", "Bunbury",
                    "Geraldton", "Albany", "Kalgoorlie", "Broome", "Hobart", "Launceston", "Devonport", "Darwin", "Alice Springs", "Katherine",
                    "Dubbo", "Tamworth", "Wagga Wagga", "Albury", "Coffs Harbour", "Port Macquarie", "Orange", "Bathurst", "Goulburn", "Mildura"))
RADAR_LAYERS = ("background", "topography", "waterways", "locations", "range")
# The Bureau's forecast icons as the WMO codes every reader of the weather already draws.
BOM_ICONS = {1: 0, 2: 0, 3: 2, 4: 3, 6: 1, 8: 61, 9: 1, 10: 45, 11: 80, 12: 63, 13: 1, 14: 0, 15: 73, 16: 95,
             17: 80, 18: 82, 19: 95}
PLACES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bom_places.json")


class Unreached(OSError):
    pass


# ---- figures ----------------------------------------------------------------------------------


def number(value, low=-math.inf, high=math.inf):
    """[value] when it's a finite number from [low] to [high], else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value if low <= value <= high else None


def whole(value):
    value = number(value)
    return None if value is None else int(round(value))


def figure(text, low, high):
    """A number in a file's text, from [low] to [high], else None."""
    try:
        return number(float(text), low, high)
    except (TypeError, ValueError):
        return None


def when(text):
    """An ISO 8601 time with an offset as epoch seconds, else None."""
    try:
        at = datetime.fromisoformat(text)
        return None if at.tzinfo is None else int(at.timestamp())
    except (TypeError, ValueError, OverflowError):
        return None


def km(lat, lon, to_lat, to_lon):
    """How far apart two places are, over the ground."""
    a, b = math.radians(lat), math.radians(to_lat)
    c = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(to_lon - lon) / 2) ** 2
    return 12742 * math.asin(min(1, math.sqrt(c)))


# ---- Open-Meteo -------------------------------------------------------------------------------


def fetch_json(url):
    """GET [url] as JSON. Raises Unreached for anything but a whole JSON answer."""
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as answer:
            body = answer.read(MAX_JSON + 1)
    except (OSError, ValueError) as e:
        raise Unreached(type(e).__name__) from None
    if len(body) > MAX_JSON:
        raise Unreached("answer too long")
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise Unreached("not JSON") from None


def models_url(lat, lon):
    return FORECAST + "?" + urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "models": ",".join(MODELS), "hourly": ",".join(HOURLY.values()),
        "daily": "sunrise,sunset", "timezone": "auto", "forecast_days": DAYS, "timeformat": "unixtime",
    })


def air_url(lat, lon):
    return AIR + "?" + urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "current": "us_aqi,pm2_5,pm10", "hourly": ",".join(AIR_HOURLY.values()),
        "forecast_days": AIR_DAYS, "timezone": "auto", "timeformat": "unixtime",
    })


def models_of(raw):
    """Open-Meteo's answer for MODELS: {"offset", "timezone", "times": [epoch s], "models": {model: {field:
    [figures]}}, "suns": {day's midnight: (sunrise, sunset)}}. Raises Unreached for anything else."""
    hourly = raw.get("hourly") if isinstance(raw, dict) else None
    times = hourly.get("time") if isinstance(hourly, dict) else None
    if not isinstance(times, list) or not times or any(whole(t) is None for t in times):
        raise Unreached("not a forecast")
    times = [whole(t) for t in times][:DAYS * 24 + 2]
    if any(b - a != 3600 for a, b in zip(times, times[1:])):
        raise Unreached("not by the hour")
    offset = whole(raw.get("utc_offset_seconds")) or 0
    zone = raw.get("timezone")
    models = {}
    for model in MODELS:
        fields = {}
        for field, name in HOURLY.items():
            values = hourly.get(f"{name}_{model}")
            values = values if isinstance(values, list) else []
            fields[field] = [number(values[i]) if i < len(values) else None for i in range(len(times))]
        if any(t is not None for t in fields["temp"]):
            models[model] = fields
    if not models:
        raise Unreached("no model answered")
    suns = {}
    daily = raw.get("daily") if isinstance(raw.get("daily"), dict) else {}
    days = daily.get("time") if isinstance(daily.get("time"), list) else []
    for i, day in enumerate(days[:DAYS]):
        for model in MODELS:
            rise, sets = (column(daily, f"{name}_{model}", i) for name in ("sunrise", "sunset"))
            if whole(day) is not None and rise and sets:
                suns[whole(day)] = (whole(rise), whole(sets))
                break
    return {"offset": offset if abs(offset) <= 18 * 3600 else 0,
            "timezone": zone if isinstance(zone, str) and len(zone) <= 64 else None,
            "times": times, "models": models, "suns": suns}


def column(block, name, i):
    values = block.get(name)
    return number(values[i]) if isinstance(values, list) and i < len(values) else None


def air_of(raw):
    """The air now: {"aqi" (the US scale), "pm25", "pm10"} with `hourly` (air_hours_of), or None."""
    current = raw.get("current") if isinstance(raw, dict) else None
    if not isinstance(current, dict) or number(current.get("us_aqi"), 0, 1000) is None:
        return None
    return {"aqi": whole(current["us_aqi"]), "pm25": number(current.get("pm2_5"), 0), "pm10": number(current.get("pm10"), 0),
            "hourly": air_hours_of(raw.get("hourly"))}


def air_hours_of(hourly):
    """The air by the hour: {"times": [epoch s], a field of AIR_HOURLY: [figures]}, or None when it isn't so."""
    times = hourly.get("time") if isinstance(hourly, dict) else None
    if not isinstance(times, list) or not times or any(whole(t) is None for t in times):
        return None
    times = [whole(t) for t in times][:AIR_DAYS * 24 + 2]
    if any(b - a != 3600 for a, b in zip(times, times[1:])):
        return None
    out = {"times": times}
    for field, name in AIR_HOURLY.items():
        values = hourly.get(name)
        values = values if isinstance(values, list) else []
        out[field] = [whole(number(values[i], 0, 1000)) if i < len(values) else None for i in range(len(times))]
    return out if any(v is not None for v in out["aqi"]) else None


def sea_url(lat, lon):
    return MARINE + "?" + urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "hourly": ",".join(SEA_HOURLY.values()), "forecast_days": SEA_DAYS,
        "timezone": "auto", "timeformat": "unixtime",
    })


def sea_of(raw):
    """The sea by the hour: {"times": [epoch s], a field of SEA_HOURLY: [figures]}. Empty for a place with none
    near, which is an answer too: there every figure is null. Raises Unreached for anything else."""
    hourly = raw.get("hourly") if isinstance(raw, dict) else None
    times = hourly.get("time") if isinstance(hourly, dict) else None
    if not isinstance(times, list) or not times or any(whole(t) is None for t in times):
        raise Unreached("not the sea")
    times = [whole(t) for t in times][:SEA_DAYS * 24 + 2]
    if any(b - a != 3600 for a, b in zip(times, times[1:])):
        raise Unreached("not by the hour")
    out = {"times": times}
    for field, name in SEA_HOURLY.items():
        values = hourly.get(name)
        values = values if isinstance(values, list) else []
        out[field] = [number(values[i], *SEA_RANGE[field]) if i < len(values) else None for i in range(len(times))]
    return out if any(v is not None for field in ("waveM", "temp") for v in out[field]) else {}


def usual_url(lat, lon, today):
    """Every day from USUAL_FROM until just before [today], a date."""
    return ARCHIVE + "?" + urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "start_date": f"{USUAL_FROM}-01-01",
        "end_date": (today - timedelta(days=USUAL_LATE_DAYS)).isoformat(),
        "daily": "temperature_2m_max,temperature_2m_min", "models": f"{USUAL_PAST},{USUAL_MODEL}", "timezone": "auto",
    })


def usual_of(raw):
    """What each date's high and low usually are, as USUAL_MODEL would have them: {"12-23": [high, low]}, the average
    over the years of the days within USUAL_NEAR of it. 29 February goes by the 28th's. Raises Unreached for
    anything else."""
    daily = raw.get("daily") if isinstance(raw, dict) else None
    days = daily.get("time") if isinstance(daily, dict) else None
    if not isinstance(days, list):
        raise Unreached("not an archive")
    dates = [f"{date(2001, 1, 1) + timedelta(days=i):%m-%d}" for i in range(365)]
    out = {}
    for name in ("temperature_2m_max", "temperature_2m_min"):
        by_date, apart = {}, []
        for i, day in enumerate(days):
            past, model = (number(column(daily, f"{name}_{m}", i), -90, 60) for m in (USUAL_PAST, USUAL_MODEL))
            if past is None or not isinstance(day, str):
                continue
            by_date.setdefault(day[5:], []).append(past)
            if model is not None:
                apart.append(model - past)
        if len(apart) < USUAL_LEAST:
            raise Unreached("too little to compare")
        moved = statistics.median(apart)
        for i, at in enumerate(dates):
            near = [v for by in range(-USUAL_NEAR, USUAL_NEAR + 1) for v in by_date.get(dates[(i + by) % 365], ())]
            if len(near) < USUAL_LEAST:
                raise Unreached("too little of the past")
            out.setdefault(at, []).append(round(statistics.fmean(near) + moved, 1))
    out["02-29"] = out["02-28"]
    return out


# ---- the Bureau's files -----------------------------------------------------------------------


class Bom:
    """The Bureau's FTP server, one session for a round of files. [connect] gives an ftplib.FTP
    (tests pass their own)."""

    def __init__(self, connect=None):
        self.connect = connect or (lambda: ftplib.FTP(BOM_HOST, timeout=TIMEOUT_S))
        self.ftp = None

    def __enter__(self):
        try:
            self.ftp = self.connect()
            self.ftp.login()
        except ftplib.all_errors as e:
            raise Unreached(type(e).__name__) from None
        return self

    def __exit__(self, *_):
        try:
            self.ftp.close()
        except ftplib.all_errors:
            pass

    def read(self, path, most=MAX_FILE):
        held = io.BytesIO()

        def keep(part):
            if held.tell() + len(part) > most:
                raise Unreached("file too long")
            held.write(part)

        try:
            self.ftp.retrbinary("RETR " + path, keep)
        except Unreached:
            raise
        except ftplib.all_errors as e:
            raise Unreached(type(e).__name__) from None
        return held.getvalue()

    def names(self, folder, like):
        """The names in [folder] that match [like], the server's own wildcards; none is []."""
        try:
            self.ftp.cwd(folder)
            return sorted(os.path.basename(name) for name in self.ftp.nlst(like))
        except ftplib.error_perm as e:
            if str(e).startswith("550"):
                return []  # nothing matches: no warning in force
            raise Unreached("error_perm") from None
        except ftplib.all_errors as e:
            raise Unreached(type(e).__name__) from None


def tree(data):
    """The XML in [data]. Nothing the Bureau sends declares a document type, and entities are the one way
    a short file becomes a huge one, so a file with one is refused."""
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise Unreached("a document type in the file")
    try:
        return ET.fromstring(data)
    except (ET.ParseError, ValueError, LookupError):
        raise Unreached("not XML") from None


def bom_forecast(data):
    """The Bureau's forecast by place code: {"NSW_PT131": [{"day", "max", "min", "code", "rain", "mm",
    "words"}]}. A figure it leaves out is None: today's high and low go once they have passed."""
    found = {}
    for area in tree(data).iter("area"):
        if area.get("type") != "location" or not area.get("aac"):
            continue
        days = []
        for period in area.iter("forecast-period"):
            day = (period.get("start-time-local") or "")[:10]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                continue
            said = {child.get("type"): (child.text or "").strip() for child in period}
            icon = figure(said.get("forecast_icon_code"), 1, 99)
            days.append({
                "day": day,
                "max": figure(said.get("air_temperature_maximum"), -60, 60),
                "min": figure(said.get("air_temperature_minimum"), -60, 60),
                "code": None if icon is None else BOM_ICONS.get(int(icon)),
                "rain": figure((said.get("probability_of_precipitation") or "").rstrip("%"), 0, 100),
                "mm": rain_range(said.get("precipitation_range")),
                "words": said.get("precis", "").rstrip(".")[:80] or None,
            })
        if days:
            found[area.get("aac")] = days[:8]
    if not found:
        raise Unreached("no places in the forecast")
    return found


def rain_range(text):
    """"1 to 15 mm" as [1, 15], "20 mm" as [20, 20]; None for none given."""
    parts = re.fullmatch(r"(\d{1,4}(?:\.\d)?)(?: to (\d{1,4}(?:\.\d)?))? mm", text or "")
    if not parts:
        return None
    low = float(parts[1])
    return [low, float(parts[2]) if parts[2] else low]


def bom_stations(data):
    """What each station last measured. `high` is the day's so far (06:00 to 21:00) and `low` the night's
    (18:00 to 09:00), each with the day it counts for, as the Bureau's own forecast means them."""
    found = []
    for station in tree(data).iter("station"):
        lat, lon = figure(station.get("lat"), -90, 90), figure(station.get("lon"), -180, 180)
        period = station.find("period")
        at = when(period.get("time-utc")) if period is not None else None
        if lat is None or lon is None or at is None:
            continue
        said = {e.get("type"): e for e in period.iter("element")}

        def value(name, low, high):
            return figure(said[name].text, low, high) if name in said else None

        def extreme(name, edge):
            day = (said[name].get(edge) or "")[:10] if name in said else ""
            degrees = value(name, -60, 60)
            return {"day": day, "temp": degrees} if degrees is not None and len(day) == 10 else None

        temp = value("air_temperature", -60, 60)
        if temp is None:
            continue
        found.append({
            "id": station.get("bom-id") or "", "name": (station.get("description") or station.get("stn-name") or "")[:60],
            "lat": lat, "lon": lon, "at": at, "temp": temp, "feels": value("apparent_temp", -80, 80),
            "dew": value("dew_point", -80, 60), "humidity": value("rel-humidity", 0, 100),
            "windKmh": value("wind_spd_kmh", 0, 400), "gustKmh": value("gust_kmh", 0, 450),
            "windDir": value("wind_dir_deg", 0, 360), "pressureHpa": value("msl_pres", 850, 1090),
            "mmSince9": value("rainfall", 0, 2000), "cloud": value("cloud_oktas", 0, 8),
            "high": extreme("maximum_air_temperature", "start-time-local"),
            "low": extreme("minimum_air_temperature", "end-time-local"),
        })
    if not found:
        raise Unreached("no stations in the file")
    return found


CAP = "{urn:oasis:names:tc:emergency:cap:1.2}"


def bom_warning(data):
    """One warning as the Bureau's CAP file gives it: {"id", "event", "headline", "text", "severity", "sent",
    "until", "areas" (district codes), "over"}, or None for a test or one that isn't for the public."""
    root = tree(data)

    def said(node, name, most=200):
        return " ".join((node.findtext(CAP + name) or "").split())[:most]

    info = root.find(CAP + "info")
    if info is None or said(root, "status") != "Actual" or said(root, "scope") != "Public":
        return None
    text = (info.findtext(CAP + "description") or "").strip()
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text)]
    areas = {code.findtext(CAP + "value") or "" for code in info.iter(CAP + "geocode")
             if code.findtext(CAP + "valueName") == "AMOC-AreaCode"}
    sent = when(said(root, "sent"))
    if sent is None or not said(info, "headline"):
        return None
    return {
        "id": said(root, "identifier"), "event": said(info, "event"), "headline": said(info, "headline"),
        "text": "\n\n".join(p for p in paragraphs if p)[:MAX_TEXT], "severity": said(info, "severity"),
        "sent": sent, "until": when(said(info, "expires")), "areas": sorted(a for a in areas if a),
        "over": said(root, "msgType") == "Cancel" or said(info, "responseType") == "AllClear",
    }


# ---- which of the Bureau's a place belongs to -------------------------------------------------


class Map:
    """The Bureau's forecast places and radars (bom_places.json, made by tools/bom_places.py)."""

    def __init__(self, path=PLACES):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        self.places = doc["places"]
        self.radars = doc["radars"]

    def forecast(self, lat, lon):
        """The nearest place the Bureau forecasts for: {"code", "name", "district", "state"}, or None when
        there is none within NEAR_FORECAST_KM."""
        away, best = min(((km(lat, lon, p[2], p[3]), p) for p in self.places), key=lambda hit: hit[0])
        if away > NEAR_FORECAST_KM:
            return None
        state = best[0].split("_")[0]
        return {"code": best[0], "name": best[1], "district": best[4], "state": "NSW" if state == "ACT" else state}

    def radar(self, lat, lon):
        """The nearest radar: {"id", "name", "lat", "lon"}, or None when none is within NEAR_RADAR_KM."""
        away, best = min(((km(lat, lon, r[2], r[3]), r) for r in self.radars), key=lambda hit: hit[0])
        return {"id": best[0], "name": best[1], "lat": best[2], "lon": best[3]} if away <= NEAR_RADAR_KM else None

    def towns(self, lat, lon, reach):
        """Names for a map of [reach] km to each side of its middle: [[name, lat, lon]], the cities first, then
        what's nearest the middle, none where its name would run into another's."""
        kept = []
        for p in sorted((p for p in self.places if km(lat, lon, p[2], p[3]) < 2 * reach), key=lambda p: (p[1] not in CITIES, km(lat, lon, p[2], p[3]))):
            up, across = (p[2] - lat) * KM_A_DEGREE / reach, (p[3] - lon) * KM_A_DEGREE * math.cos(math.radians(lat)) / reach
            if abs(up) < .9 and abs(across) < .78 and all(abs(up - u) > .14 or abs(across - a) > .5 for u, a, _ in kept):
                kept.append((up, across, [p[1], p[2], p[3]]))
        return [town for _, _, town in kept[:MAX_TOWNS]]


def nearest_station(stations, lat, lon, now_s, old_s=2 * 3600):
    """The nearest station that measured within [old_s], or None when none is within NEAR_STATION_KM."""
    near = [(km(lat, lon, s["lat"], s["lon"]), s) for s in stations if -600 <= now_s - s["at"] <= old_s]
    away, best = min(near, key=lambda hit: hit[0], default=(math.inf, None))
    return best if away <= NEAR_STATION_KM else None
