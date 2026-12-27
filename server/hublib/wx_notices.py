"""What the weather is worth interrupting someone for, worked out here so the phone only has to show it.

- a warning from the Bureau for a saved place's district: once, and again only when it gets worse or
  comes back after it had ended (the Bureau sends a running one anew every few hours);
- rain on the day's timed events, in the morning;
- tomorrow, in the evening, saying how much hotter or colder when that is a lot; or that alone.
Each is kept by an id the phone shows once. Times of day are the main place's."""
from datetime import datetime, timedelta

BIG_CHANGE = 8
LIKELY = 50
KEEP_MS = 14 * 86400 * 1000
SHOW_MS = 36 * 3600 * 1000
LATE_H = 3  # a morning or evening notice more than this late isn't given: the server was off
RANK = {"Minor": 1, "Moderate": 2, "Severe": 3, "Extreme": 4}
WORDS = {0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog", 95: "Thunderstorms",
         96: "Thunderstorms", 99: "Thunderstorms"}


def words_for(code, day=False):
    """A code in a word or two; with [day], as it's said while the sun is up."""
    if day and code in (0, 1):
        return "Mostly sunny" if code else "Sunny"
    if code in WORDS:
        return WORDS[code]
    for least, name in ((85, "Snow showers"), (80, "Showers"), (71, "Snow"), (61, "Rain"), (51, "Drizzle")):
        if code is not None and code >= least:
            return name
    return None


def degrees(value):
    return f"{round(value)}°"


def run(db, places, prefs, events, now_s):
    """Adds what is due now for the forecasts [places] (the main one first; weather.Forecasts.weather) and the
    day's [events] ({"title", "start", "end"}, times with their offset)."""
    if not places:
        return
    now = datetime.fromtimestamp(now_s, datetime.fromisoformat(places[0]["fetched"]).tzinfo)
    with db:
        if prefs["warnings"]:
            for place in places:
                for warning in place["warnings"]:
                    warn(db, place, warning, now_s)
        for made in (morning(places[0], prefs, events, now), evening(places[0], prefs, now)):
            if made:
                db.execute("INSERT OR IGNORE INTO weather_notices VALUES(?,?,?,?,?,?)",
                           (made["id"], made["kind"], int(now_s * 1000), made["title"], made["text"], made["until"]))
        db.execute("DELETE FROM weather_notices WHERE at < ?", (int(now_s * 1000) - KEEP_MS,))


def warn(db, place, warning, now_s):
    """The warning's notice, unless one for it stands already. The id holds its event, how bad it is and the
    place, and when it began, so a worse one or one after a break is a new notice."""
    stem = f"warning:{place['id']}:{warning['event']}:"
    until = ms(warning["until"]) or int((now_s + 86400) * 1000)
    sent = ms(warning["sent"])
    rank = RANK.get(warning["severity"], 0)
    running = db.execute("SELECT id FROM weather_notices WHERE substr(id, 1, ?) = ? AND until >= ?",
                         (len(stem), stem, sent)).fetchall()
    standing = [hit[0] for hit in running if int(hit[0][len(stem):].split(":")[0]) >= rank]
    if standing:
        db.executemany("UPDATE weather_notices SET until = MAX(until, ?) WHERE id = ?", [(until, one) for one in standing])
        return
    db.execute("INSERT OR IGNORE INTO weather_notices VALUES(?,?,?,?,?,?)",
               (f"{stem}{rank}:{sent}", "warning", int(now_s * 1000), warning["headline"], place["name"], until))


def ms(text):
    return None if text is None else int(datetime.fromisoformat(text).timestamp() * 1000)


def time_for(clock, now):
    """Whether [now] is at or up to LATE_H past the time of day [clock] (None: never)."""
    if clock is None:
        return False
    hour, minute = map(int, clock.split(":"))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return due <= now < due + timedelta(hours=LATE_H)


def end_of_day(now):
    return int((now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp() * 1000)


def morning(place, prefs, events, now):
    if not time_for(prefs["rain"], now):
        return None
    wet = []
    for event in events:
        start, end = event["start"], max(event["end"], event["start"] + timedelta(minutes=1))
        if end <= now or start.astimezone(now.tzinfo).date() != now.date():
            continue
        chance = max((h["rain"] or 0 for h in place["hours"]
                      if datetime.fromisoformat(h["at"]) < end and datetime.fromisoformat(h["at"]) + timedelta(hours=1) > start),
                     default=0)
        if chance >= LIKELY:
            wet.append(f"{start.astimezone(now.tzinfo):%H:%M} {event['title'][:40]} {chance}%")
    if not wet:
        return None
    return {"id": f"rain:{now.date()}", "kind": "rain", "title": "Rain likely", "text": "\n".join(wet[:4]), "until": end_of_day(now)}


def evening(place, prefs, now):
    if not time_for(prefs["tomorrow"] or ("20:00" if prefs["change"] else None), now):
        return None
    by_day = {d["day"]: d for d in place["days"]}
    today, next_day = by_day.get(now.date().isoformat()), by_day.get((now.date() + timedelta(days=1)).isoformat())
    if not next_day or next_day["max"] is None:
        return None
    change = round(next_day["max"]) - round(today["max"]) if today and today["max"] is not None else 0
    big = f"{abs(change)}° {'hotter' if change > 0 else 'colder'}" if prefs["change"] and abs(change) >= BIG_CHANGE else None
    if not prefs["tomorrow"] and not big:
        return None
    said = [big, next_day["words"] or words_for(next_day["code"]), f"{next_day['rain']}% rain" if next_day["rain"] is not None else None]
    low = f" / {degrees(next_day['min'])}" if next_day["min"] is not None else ""
    return {"id": f"tomorrow:{next_day['day']}", "kind": "tomorrow", "title": f"Tomorrow {degrees(next_day['max'])}{low}",
            "text": " · ".join(s for s in said if s), "until": end_of_day(now + timedelta(days=1))}


def waiting(db, now_s):
    """The notices still worth showing, oldest first."""
    now_ms = int(now_s * 1000)
    rows = db.execute("SELECT id, kind, at, title, text FROM weather_notices WHERE at >= ? AND (until IS NULL OR until > ?) "
                      "ORDER BY at, id", (now_ms - SHOW_MS, now_ms))
    return [{"id": i, "kind": k, "at": a, "title": t, "text": x} for i, k, a, t, x in rows]
