"""Made-up weather for the demo server and the app's checks: Open-Meteo's answers and the Bureau's files, for any
place, with a little of everything in them. No server is called."""
import ftplib
import fnmatch
import math
import struct
import zlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import support  # noqa: F401  (puts the server on the path)
from hublib import wx_sources

HOUR, DAY = 3600, 86400
# Each day's: the high and low, how much rain and when, the cloud, what the Bureau says.
DAYS = ((27, 17, 0, 0, 20, "Mostly sunny", 3), (33, 19, 0, 0, 5, "Sunny", 1), (24, 18, 9, 15, 95, "Rain at times", 12),
        (21, 14, 3, 8, 70, "Shower or two", 11), (23, 13, 0, 0, 40, "Partly cloudy", 3), (26, 15, 22, 17, 90, "Possible storm", 16),
        (22, 13, 0, 0, 100, "Cloudy", 4))
RAIN = ((245, 245, 255), (180, 180, 255), (120, 120, 255), (20, 20, 255), (0, 216, 195), (0, 150, 144), (255, 255, 0), (255, 150, 0), (255, 0, 0))


def zone_of(lat, lon):
    """The demo's places are in three; one in summer time, one never in it, one abroad."""
    return "Asia/Tokyo" if lat > 0 or lon < 142 else "Australia/Brisbane" if lat > -28.5 else "Australia/Melbourne"


def offset_of(lat, lon, now):
    return int(datetime.fromtimestamp(now, ZoneInfo(zone_of(lat, lon))).utcoffset().total_seconds())


def midnight(now, offset):
    return now - (now + offset) % DAY


def fetch(url, clock):
    asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    now = int(clock())
    if "name" in asked:
        names = (("Riverton", -37.81, 144.96), ("Riverton Heights", -42.88, 147.33), ("North Riverton", 35.01, 135.77))
        return {"results": [{"name": n, "latitude": a, "longitude": o, "admin1": "Made-up State", "country": "Nowhere"}
                            for n, a, o in names if asked["name"].casefold() in n.casefold()]}
    if urlsplit(url).netloc.startswith("air-quality"):
        asked_at = (float(asked["latitude"]), float(asked["longitude"]))
        begins = midnight(now, offset_of(*asked_at, now))
        hourly = {"time": [begins + HOUR * i for i in range(wx_sources.AIR_DAYS * 24)]}
        for n, (field, name) in enumerate(wx_sources.AIR_HOURLY.items()):
            most = 1.0 if n < 2 else 0.75 - n / 12  # the fine dust is the worst of them, so it's the index
            hourly[name] = [round((42 + 34 * math.sin(math.pi * (i - 20) / 24)) * most) for i in range(len(hourly["time"]))]
        return {"current": {"time": now, "us_aqi": 42, "pm2_5": 8.1, "pm10": 13.0}, "hourly": hourly}
    lat, lon = float(asked["latitude"]), float(asked["longitude"])
    if urlsplit(url).netloc.startswith("marine"):
        begins, count = midnight(now, offset_of(lat, lon, now)), wx_sources.SEA_DAYS * 24
        sea = lat < -30  # the one abroad is inland
        swell = [round(1.4 + .8 * math.sin(i / 17), 2) if sea else None for i in range(count)]
        return {"hourly": {"time": [begins + HOUR * i for i in range(count)], "wave_height": swell,
                           "wave_direction": [(150 + i // 6) % 360 if sea else None for i in range(count)],
                           "wave_period": [round(8 + 2 * math.sin(i / 30), 1) if sea else None for i in range(count)],
                           "sea_surface_temperature": [round(19.5 + .6 * math.sin(i / 24), 1) if sea else None for i in range(count)]}}
    if urlsplit(url).netloc.startswith("archive"):
        first, last = (datetime.strptime(asked[k], "%Y-%m-%d") for k in ("start_date", "end_date"))
        dates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        year = [math.cos(math.pi * d.timetuple().tm_yday / 182.6) * (1 if lat < 0 else -1) for d in dates]
        return {"daily": {"time": [f"{d:%Y-%m-%d}" for d in dates], **{f"temperature_2m_{k}_{m}": [round(mid + most * y, 1) for y in year]
                             for k, mid, most in (("max", 19, 5), ("min", 10, 4)) for m in (wx_sources.USUAL_PAST, wx_sources.USUAL_MODEL)}}}
    offset = offset_of(lat, lon, now)
    start, count = midnight(now, offset), wx_sources.DAYS * 24
    # A place further from the equator is colder, and each starts the round on a day of its own.
    colder, turn = max(0, abs(lat) - 35) * 0.8, int(abs(lat))
    hourly = {"time": [start + HOUR * i for i in range(count)]}
    for n, model in enumerate(wx_sources.MODELS):
        stop = {2: 180, 3: 168}.get(n, count)
        columns = {field: [] for field in wx_sources.HOURLY}
        for i in range(count):
            day, hour = divmod(i, 24)
            high, low, mm, at, cloud = DAYS[(day + turn) % 7][:5] if day else DAYS[(turn % 2) * 2][:5]
            apart = (n - 2) * (0.3 + 0.25 * day)
            temp = (high + low) / 2 + (high - low) / 2 * math.sin(math.pi * (hour - 9) / 12) - colder + apart
            wet = mm * math.exp(-((hour - at) / 2.5) ** 2) / 4.4
            figures = {"temp": temp, "feels": temp - 1.5 if wet else temp + 1, "dew": low - 4 - colder, "humidity": 88 if wet > .2 else 55,
                       "mm": wet if wet > .05 else 0, "rain": min(95, round(90 * min(1, wet * 2))) if mm else 3, "cloud": cloud,
                       "code": (95 if mm > 20 else 63 if mm > 5 else 80) if wet > .2 else 3 if cloud > 80 else 2 if cloud > 30 else 0,
                       "windKmh": 12 + 10 * math.sin(math.pi * hour / 24) + day, "gustKmh": 22 + 18 * math.sin(math.pi * hour / 24) + day,
                       "windDir": (140 + 25 * day + hour) % 360, "pressureHpa": 1016 - 3 * math.sin(day), "uv": max(0.0, 10 * math.sin(math.pi * (hour - 6) / 13)) * (1 - cloud / 180) if n == 4 else None}
            for field, value in figures.items():
                columns[field].append(None if i >= stop or value is None else round(value, 2))
        hourly.update({f"{name}_{model}": columns[field] for field, name in wx_sources.HOURLY.items()})
    daily = {"time": [start + DAY * i for i in range(wx_sources.DAYS)]}
    for model in wx_sources.MODELS:
        daily[f"sunrise_{model}"] = [at + 5 * HOUR + 2460 for at in daily["time"]]
        daily[f"sunset_{model}"] = [at + 20 * HOUR + 360 for at in daily["time"]]
    return {"utc_offset_seconds": offset, "timezone": zone_of(lat, lon), "hourly": hourly, "daily": daily}


def png(width, height, colours, rows):
    """A palette PNG; colour 0 is see-through."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0))
            + chunk(b"PLTE", b"".join(bytes(c) for c in colours)) + chunk(b"tRNS", b"\0") + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows)))
            + chunk(b"IEND", b""))


def rain_picture(step):
    """Two showers crossing, with the Bureau's grey bar on top as its own pictures have."""
    blobs = [(120 + 11 * step, 300 - 6 * step, 60), (330 + 8 * step, 180 + 5 * step, 38), (60 + 14 * step, 120, 25)]
    rows = []
    for y in range(512):
        row = bytearray(512)
        if y < 16:
            row = bytearray([10]) * 512
        else:
            for cx, cy, size in blobs:
                across = size * 1.6
                if abs(y - cy) < across:
                    for x in range(max(0, int(cx - across)), min(512, int(cx + across))):
                        near = 1 - math.hypot(x - cx, (y - cy) * 1.3) / across + 0.12 * math.sin(x / 5) * math.cos(y / 4)
                        if near > 0:
                            row[x] = max(row[x], min(9, 1 + int(near * 10)))
        rows.append(bytes(row))
    return png(512, 512, ((0, 0, 0), *RAIN, (192, 192, 192)), rows)


def land_picture():
    """Land to the left of a wavy coast, sea to the right, in the Bureau's colours."""
    rows = []
    for y in range(512):
        coast = int(330 + 40 * math.sin(y / 60) + 14 * math.sin(y / 17))
        rows.append(bytes([1]) * coast + bytes([3]) * 2 + bytes([2]) * (510 - coast))
    return png(512, 512, ((0, 0, 0), (224, 216, 184), (192, 216, 232), (192, 128, 0)), rows)


class Bureau:
    """Its FTP server, as wx_sources.Bom uses one, with a file made up for whatever is asked."""

    def __init__(self, clock, atlas):
        self.clock, self.atlas, self.folder = clock, atlas, ""

    def login(self):
        pass

    def close(self):
        pass

    def cwd(self, folder):
        self.folder = folder

    def nlst(self, like):
        if "radar" in self.folder:
            now = int(self.clock()) // 300 * 300
            return [like.replace("*", datetime.fromtimestamp(now - 300 * i, timezone.utc).strftime("%Y%m%d%H%M")) for i in range(14, 0, -1)]
        if fnmatch.fnmatch("IDV21037.cap.xml", like):
            return ["IDV21037.cap.xml"]
        raise ftplib.error_perm("550 No files found.")

    def retrbinary(self, command, keep):
        name = command.rsplit("/", 1)[1]
        if name.endswith(".png"):
            if ".T." in name:
                at = datetime.strptime(name.split(".T.")[1][:12], "%Y%m%d%H%M").replace(tzinfo=timezone.utc).timestamp()
                data = rain_picture(int(at // 300 % 14))
            elif ".background." in name:
                data = land_picture()
            else:
                raise ftplib.error_perm("550 Failed to open file.")
        elif name.endswith(".cap.xml"):
            data = self.warning()
        elif "60920" in name:
            data = self.stations(name[2])
        else:
            data = self.forecast(next(s for s, f in wx_sources.BOM_FORECASTS.items() if name.startswith(f)))
        for i in range(0, len(data), 8192):
            keep(data[i:i + 8192])

    def here(self, lat, lon):
        return timezone(timedelta(seconds=offset_of(lat, lon, self.clock())))

    def forecast(self, state):
        areas = []
        for code, name, lat, lon, _ in self.atlas.places:
            if not code.startswith(state):
                continue
            colder, turn = max(0, abs(lat) - 35) * 0.8, int(abs(lat))
            today = datetime.fromtimestamp(self.clock(), self.here(lat, lon)).date()
            periods = []
            for i in range(7):
                high, low, mm, _, _, words, icon = DAYS[(i + turn) % 7] if i else DAYS[(turn % 2) * 2]
                periods.append(f'<forecast-period start-time-local="{today + timedelta(days=i)}T00:00:00+10:00"><element type="forecast_icon_code">{icon}</element>'
                               f'<element type="air_temperature_minimum">{round(low - colder)}</element><element type="air_temperature_maximum">{round(high - colder)}</element>'
                               f'<element type="precipitation_range">{mm // 3} to {mm * 2} mm</element><text type="precis">{words}.</text>'
                               f'<text type="probability_of_precipitation">{80 if mm else 5}%</text></forecast-period>')
            areas.append(f'<area aac="{code}" description="{name}" type="location">{"".join(periods)}</area>')
        return f"<product><forecast>{''.join(areas)}</forecast></product>".encode()

    def stations(self, letter):
        at = datetime.fromtimestamp(self.clock() // 600 * 600, timezone.utc).isoformat()
        found = [p for p in self.atlas.places if p[0].startswith(letter)]
        return ("<product><observations>" + "".join(
            f'<station bom-id="{i}" lat="{p[2]}" lon="{p[3]}" description="{p[1]} Airport"><period time-utc="{at}"><level>'
            f'<element type="air_temperature">{24.3 - max(0, abs(p[2]) - 35) * 0.8:.1f}</element><element type="apparent_temp">{22.9 - max(0, abs(p[2]) - 35) * 0.8:.1f}</element>'
            '<element type="rel-humidity">56</element><element type="dew_point">12.4</element><element type="wind_spd_kmh">17</element><element type="gust_kmh">28</element>'
            '<element type="wind_dir_deg">180</element><element type="msl_pres">1016.2</element><element type="rainfall">4.2</element></level></period></station>' for i, p in enumerate(found)) + "</observations></product>").encode()

    def warning(self):
        now = int(self.clock())
        sent, until = (datetime.fromtimestamp(s, timezone.utc).isoformat() for s in (now // DAY * DAY, now // DAY * DAY + 2 * DAY))
        return (f'<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><identifier>made-up</identifier><sent>{sent}</sent><status>Actual</status><msgType>Alert</msgType><scope>Public</scope>'
                f"<info><event>Severe Thunderstorm</event><severity>Severe</severity><expires>{until}</expires><headline>Severe thunderstorm warning for the Central district</headline>"
                "<description>Made up for trying the app. Thunderstorms are likely to bring damaging winds and large hail over the next few hours.\n\n"
                "Move cars under cover and away from trees.\n\nKeep clear of creeks and storm drains.</description>"
                "<area><geocode><valueName>AMOC-AreaCode</valueName><value>VIC_PW007</value></geocode></area></info></alert>").encode()


def forecasts(weather, clock):
    """A Forecasts (hublib/weather.py) on all of it."""
    atlas = wx_sources.Map()
    return weather.Forecasts(lambda url: fetch(url, clock), clock, bom=lambda: wx_sources.Bom(lambda: Bureau(clock, atlas)), atlas=atlas)
