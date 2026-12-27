"""Health records: steps, distance, active energy, heart rate, sleep, weight, SpO2 and stress, kept in
hub.sqlite for good.

xrnfit posts them to /api/health from the phone: the watch's, which it now fetches from the watch
itself (source xrnfit-watch; before 2026-11-16 Gadgetbridge did, source gadgetbridge), the
scale's, and whatever else is in Health Connect. The history importer posts what the old apps held.
Unlike everything else the hub shows, there's nowhere else to read these from: this table is the
copy, so it's never pruned, and it lives in hub.sqlite, which the laptop's backup copies.

A record is a sender's whole reading under its own id. Sending it again replaces every row it had,
so a resend after a lost answer changes nothing, and a delete takes all of them. A heart-rate, SpO2
or stress record is a run of samples and keeps one row each.

The same day can come from two sources: the watch through xrnfit and through Gadgetbridge on the
day xrnfit took over, or the watch and an export that covers the weeks before. Adding them would count that day twice, so for each day and kind one
source counts, the first in PRIORITY that has something that day. Weighings don't add up, so every
source's are listed.

Steps, distance and active energy differ when that first source is the watch or the phone's own
step counter (CARRIED): the watch isn't worn every day, and where both count, the two never agree.
Each quarter hour of such a day counts whichever of them has more in it, so the phone fills the hours
and days the watch was off, and a worn hour is the higher of the two counts.

A day's sleep is every sleep that ends on it, the night and any nap, added up; its bedtime and
waking are the night's, the longest of them.

The watch lists a day's activity file only after midnight (or when it restarts), so all day long the
day's step records are the phone's alone, far short of what the watch shows. xrnfit reads the
watch's own count of the day's steps so far every few minutes and posts it to /api/health/live; the
highest it has sent for a day is kept in health_live, and the day's steps read never less than it.
It's the same walking the records count, so it's never added to them, and it has no time of day, so
no quarter hour or bucket gets it. Once the watch's file is in, its records hold those steps and the
count matters no more; it goes after LIVE_KEEP_DAYS.
"""
import copy
import json
import math
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta
from itertools import groupby
from operator import itemgetter

SOURCE = re.compile(r"[a-z][a-z0-9.-]{0,59}")
RECORD_ID = re.compile(r"[A-Za-z0-9._:-]{1,100}")
STAGES = ("awake", "light", "deep", "rem", "asleep")
KINDS = ("steps", "heart_rate", "resting_heart_rate", "sleep", "weight", "spo2", "stress", "distance", "active_energy")
# Kinds sent as an amount over a stretch of time, which add up over a day, and their names in a day's
# summary.
AMOUNTS = {"steps": "steps", "distance": "distance", "active_energy": "activeEnergy"}
# Kinds sent as runs of [epoch ms, value] samples, one row each, and what a sample's value is.
SAMPLED = {"heart_rate": "bpm", "spo2": "percent", "stress": "level"}
PRIORITY = ("xrnfit-watch", "gadgetbridge", "xrnfit-scale", "import-mifitness", "import-renpho", "import-googlefit",
            "phone")
# The sources that count steps as they're taken: the watch on the wrist, through xrnfit or Gadgetbridge
# before it, and the phone in a pocket. winners() gives each quarter hour to whichever counted more.
WATCH = ("xrnfit-watch", "gadgetbridge")
CARRIED = WATCH + ("phone",)
# What xrnfit called the phone's counter before 27 Nov 2026: Health Connect's package for it, with a
# part after it that changed with each Health Connect update, cut to 60 characters.
PHONE_PACKAGE = "com.android.healthconnect.phone"
QUARTER_MS = 15 * 60_000
MAX_RECORDS = 1000
MAX_SAMPLES = 2000
MAX_STAGES = 200
DAY_MS = 86_400_000
EARLIEST_MS = 946_684_800_000  # 2000-01-01T00:00:00Z
MINUTE_MS = 60_000
LIMITS = {  # kind: the values a reading can plausibly have
    "steps": (0, 100_000),
    "heart_rate": (20, 250),
    "resting_heart_rate": (20, 200),
    "weight": (2, 300),
    "spo2": (50, 100),  # %: under 50 is a failed reading, not a person walking about
    "stress": (1, 100),  # the watch's score; its 0 means "not measured", and xrnfit leaves those out
    "distance": (0, 200_000),  # metres in one record, at most a day long
    "active_energy": (0, 10_000),  # kcal burnt moving, resting metabolism left out
}
MAX_IMPEDANCE = 5000
# A scale app's own body-composition figures for a weighing (Renpho's export has all of these), and
# the range each can have. They're kept as sent: an importer brings the old app's numbers along.
BODY = {
    "fat": (1, 75), "fatKg": (0, 300), "fatFreeKg": (0, 300), "muscleKg": (0, 300), "musclePercent": (0, 100),
    "skeletalPercent": (0, 100), "skeletalKg": (0, 300), "boneKg": (0, 20), "bonePercent": (0, 100),
    "proteinPercent": (0, 100), "waterPercent": (0, 100), "subcutaneousPercent": (0, 100),
    "visceral": (0, 60), "bmr": (300, 10_000), "metabolicAge": (5, 120), "bmi": (5, 100),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS health(
    source TEXT NOT NULL, rid TEXT NOT NULL, kind TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER,
    day TEXT NOT NULL, value REAL NOT NULL, detail TEXT NOT NULL DEFAULT '{}', received INTEGER NOT NULL,
    PRIMARY KEY(source, rid, start));
CREATE INDEX IF NOT EXISTS health_day ON health(kind, day, source);
CREATE INDEX IF NOT EXISTS health_kind_start ON health(kind, start);
CREATE INDEX IF NOT EXISTS health_received ON health(received);
CREATE INDEX IF NOT EXISTS health_source_received ON health(source, received);
CREATE TABLE IF NOT EXISTS health_goals(kind TEXT PRIMARY KEY, value REAL NOT NULL, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS health_live(day TEXT PRIMARY KEY, steps INTEGER NOT NULL, at INTEGER NOT NULL);
"""
# The goals xrnfit keeps, which it sends so the other screens (the laptop's bar) colour a day as the
# phone does, and the range each can have.
GOALS = {"steps": (1000, 100_000)}
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
LIVE_NEAR_DAYS = 2  # how far from the server's today a day the watch counts can be, either way
LIVE_KEEP_DAYS = 14  # the watch's file has come in long before: its records hold those steps


class BadHealth(ValueError):
    pass


# ---- what may be stored ------------------------------------------------------------------------


def day_of(ms):
    """The day [ms] falls on, on this machine's clock, as 2026-11-15."""
    return datetime.fromtimestamp(ms / 1000).date().isoformat()


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def moment_ms(value, now_ms, what):
    """[value] as a time a reading can have: whole milliseconds since 2000, at most a day ahead."""
    if isinstance(value, bool) or not isinstance(value, int) or not EARLIEST_MS <= value <= now_ms + DAY_MS:
        raise BadHealth(f"bad {what}")
    return value


def reading(value, kind, what="value"):
    lo, hi = LIMITS[kind]
    if not is_number(value) or not lo <= value <= hi:
        raise BadHealth(f"bad {what} for {kind}")
    return float(value)


def span(raw, now_ms, kind):
    start = moment_ms(raw.get("start"), now_ms, "start")
    end = moment_ms(raw.get("end"), now_ms, "end")
    if end <= start:
        raise BadHealth(f"{kind} ends before it starts")
    if end - start > DAY_MS:
        raise BadHealth(f"{kind} longer than a day")
    return start, end


def stage_list(raw, start, end, now_ms):
    stages = raw.get("stages", [])
    if not isinstance(stages, list) or len(stages) > MAX_STAGES:
        raise BadHealth("bad stages")
    out = []
    for stage in stages:
        if not isinstance(stage, list) or len(stage) != 3 or stage[2] not in STAGES:
            raise BadHealth("bad stage")
        lo, hi = moment_ms(stage[0], now_ms, "stage start"), moment_ms(stage[1], now_ms, "stage end")
        if not start <= lo < hi <= end:
            raise BadHealth("a stage outside its sleep")
        out.append([lo, hi, stage[2]])
    return out


def asleep_ms(start, end, stages):
    """Time asleep: every stage but awake, or the whole session when it has no stages."""
    if not stages:
        return end - start
    return sum(hi - lo for lo, hi, name in stages if name != "awake")


def clean_record(raw, now_ms):
    """A record as rows: (rid, kind, start, end, day, value, detail), one per sample for the SAMPLED
    kinds. Raises BadHealth."""
    if not isinstance(raw, dict):
        raise BadHealth("a record must be an object")
    rid, kind = raw.get("id"), raw.get("kind")
    if not isinstance(rid, str) or not RECORD_ID.fullmatch(rid):
        raise BadHealth("bad id")
    if kind not in KINDS:
        raise BadHealth("bad kind")
    if kind in AMOUNTS:
        start, end = span(raw, now_ms, kind)
        return rid, [(rid, kind, start, end, day_of(start), reading(raw.get("value"), kind), "{}")]
    if kind in SAMPLED:
        samples = raw.get("samples")
        if not isinstance(samples, list) or not 1 <= len(samples) <= MAX_SAMPLES:
            raise BadHealth("bad samples")
        rows = {}
        for sample in samples:
            if not isinstance(sample, list) or len(sample) != 2:
                raise BadHealth("bad sample")
            at = moment_ms(sample[0], now_ms, "sample time")
            rows[at] = (rid, kind, at, None, day_of(at), reading(sample[1], kind, SAMPLED[kind]), "{}")
        return rid, list(rows.values())
    if kind == "sleep":
        start, end = span(raw, now_ms, kind)
        stages = stage_list(raw, start, end, now_ms)
        detail = json.dumps({"stages": stages}, separators=(",", ":")) if stages else "{}"
        minutes = asleep_ms(start, end, stages) / MINUTE_MS
        return rid, [(rid, kind, start, end, day_of(end), minutes, detail)]
    start = moment_ms(raw.get("start"), now_ms, "start")
    value = reading(raw.get("value"), kind)
    extra = {}
    if kind == "weight" and raw.get("impedance") is not None:
        impedance = raw["impedance"]
        if not is_number(impedance) or not 0 <= impedance <= MAX_IMPEDANCE:
            raise BadHealth("bad impedance")
        extra["impedance"] = impedance
    if kind == "weight" and raw.get("body") is not None:
        extra["body"] = clean_body(raw["body"])
    detail = json.dumps(extra, separators=(",", ":"), allow_nan=False) if extra else "{}"
    return rid, [(rid, kind, start, None, day_of(start), value, detail)]


def clean_body(raw):
    """A weighing's body-composition figures as they may be kept: known names, plausible values."""
    if not isinstance(raw, dict) or not raw:
        raise BadHealth("bad body")
    for name, value in raw.items():
        if name not in BODY:
            raise BadHealth(f"bad body figure {name}"[:60])
        lo, hi = BODY[name]
        if not is_number(value) or not lo <= value <= hi:
            raise BadHealth(f"bad body {name}")
    return dict(raw)


def clean_batch(doc, now_ms):
    """(source, [(rid, rows)], [rid]) from a POST body. Raises BadHealth: one bad record refuses the
    whole batch, so a sender never has to work out which half landed."""
    if not isinstance(doc, dict):
        raise BadHealth('body must be {"source", "upsert": [...], "delete": [...]}')
    source = doc.get("source")
    if not isinstance(source, str) or not SOURCE.fullmatch(source):
        raise BadHealth("bad source")
    upsert, delete = doc.get("upsert", []), doc.get("delete", [])
    if upsert is None:
        upsert = []
    if delete is None:
        delete = []
    if not isinstance(upsert, list) or not isinstance(delete, list):
        raise BadHealth("upsert and delete must be lists")
    if not upsert and not delete:
        raise BadHealth("nothing to upsert or delete")
    if len(upsert) > MAX_RECORDS or len(delete) > MAX_RECORDS:
        raise BadHealth(f"at most {MAX_RECORDS} records at once")
    records = [clean_record(r, now_ms) for r in upsert]
    for rid in delete:
        if not isinstance(rid, str) or not RECORD_ID.fullmatch(rid):
            raise BadHealth("bad id to delete")
    return source, records, list(dict.fromkeys(delete))


def write(log, user, doc, now_ms=None):
    """Applies a POST body in one transaction: the upserts, then the deletes, so an id in both ends
    up gone. Returns (records upserted, records deleted that were here). Raises BadHealth."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    source, records, delete = clean_batch(doc, now_ms)
    db = log.db(user)
    deleted = 0
    with db:
        for rid, rows in records:
            db.execute("DELETE FROM health WHERE source = ? AND rid = ?", (source, rid))
            db.executemany(
                "INSERT OR REPLACE INTO health(source, rid, kind, start, end, day, value, detail, received)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                [(source, *row, now_ms) for row in rows],
            )
        for rid in delete:
            deleted += db.execute("DELETE FROM health WHERE source = ? AND rid = ?", (source, rid)).rowcount > 0
    changed(log, user)
    return len(records), deleted


def delete_one(log, user, doc):
    """Deletes one record a person picked, as xrnfit's weighing list does for a guest the scale took
    for its owner: {"source", "id"} as it was sent, or {"source", "kind", "at"} for the record of that
    kind from that source starting (or with a sample) at that epoch ms, with every row it has. How
    many records went: 0 when none is there (already gone), which is no error. Raises BadHealth."""
    if not isinstance(doc, dict):
        raise BadHealth('body must be {"source", "id"} or {"source", "kind", "at"}')
    source, rid, kind, at = doc.get("source"), doc.get("id"), doc.get("kind"), doc.get("at")
    if not isinstance(source, str) or not SOURCE.fullmatch(source):
        raise BadHealth("bad source")
    if rid is not None and (kind is not None or at is not None):
        raise BadHealth("an id, or a kind and a time, not both")
    db = log.db(user)
    with db:
        if rid is not None:
            if not isinstance(rid, str) or not RECORD_ID.fullmatch(rid):
                raise BadHealth("bad id")
            rids = [rid]
        else:
            if kind not in KINDS:
                raise BadHealth("bad kind")
            if isinstance(at, bool) or not isinstance(at, int) or not 0 <= at < 2**53:
                raise BadHealth("bad time")
            rids = [r for r, in db.execute(
                "SELECT DISTINCT rid FROM health WHERE source = ? AND kind = ? AND start = ?", (source, kind, at))]
        gone = 0
        for r in rids:
            gone += db.execute("DELETE FROM health WHERE source = ? AND rid = ?", (source, r)).rowcount > 0
    changed(log, user)
    return gone


def set_goals(log, user, doc, now_ms=None):
    """Keeps the goals in a POST body, {"steps": 10000}: each a whole number in its GOALS range.
    Returns every goal now kept. Raises BadHealth, and keeps nothing, for a body with a bad one."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if not isinstance(doc, dict) or not doc:
        raise BadHealth('body must be {"steps": N}')
    for kind, value in doc.items():
        if kind not in GOALS:
            raise BadHealth("bad goal")
        lo, hi = GOALS[kind]
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise BadHealth(f"{kind} goal must be a whole number from {lo} to {hi}")
    db = log.db(user)
    with db:
        db.executemany("INSERT OR REPLACE INTO health_goals(kind, value, at) VALUES(?,?,?)",
                       [(kind, value, now_ms) for kind, value in doc.items()])
    return goals(db)


def goals(db):
    """The goals kept, {"steps": 10000}; empty before xrnfit has sent any."""
    return {kind: whole(value) for kind, value in db.execute("SELECT kind, value FROM health_goals ORDER BY kind")}


def set_live(log, user, doc, now_ms=None):
    """Keeps the watch's own count of a day's steps so far in a POST body, {"day": "2026-11-15",
    "steps": 8123, "at": epoch ms when the watch said it}, if it's more than the count kept for that
    day: the count only grows through a day, so one sent late or again changes nothing. Counts of days
    more than LIVE_KEEP_DAYS ago go. Returns the day's count now kept. Raises BadHealth, and keeps
    nothing, for a bad body."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if not isinstance(doc, dict):
        raise BadHealth('body must be {"day", "steps", "at"}')
    day, steps = doc.get("day"), doc.get("steps")
    try:
        day = date.fromisoformat(day) if isinstance(day, str) and DAY.fullmatch(day) else None
    except ValueError:  # 2026-02-30
        day = None
    if day is None:
        raise BadHealth("day must be a day, as 2026-11-15")
    today = datetime.fromtimestamp(now_ms / 1000).date()
    if abs((day - today).days) > LIVE_NEAR_DAYS:
        raise BadHealth(f"day must be within {LIVE_NEAR_DAYS} days of today")
    lo, hi = LIMITS["steps"]
    if isinstance(steps, bool) or not isinstance(steps, int) or not lo <= steps <= hi:
        raise BadHealth(f"steps must be a whole number from {lo} to {hi}")
    at = moment_ms(doc.get("at"), now_ms, "at")
    db = log.db(user)
    with db:
        grew = db.execute(
            "INSERT INTO health_live(day, steps, at) VALUES(?,?,?)"
            " ON CONFLICT(day) DO UPDATE SET steps = excluded.steps, at = excluded.at"
            " WHERE excluded.steps > health_live.steps", (day.isoformat(), steps, at),
        ).rowcount
        gone = db.execute("DELETE FROM health_live WHERE day < ?",
                          ((today - timedelta(days=LIVE_KEEP_DAYS)).isoformat(),)).rowcount
        kept = db.execute("SELECT steps FROM health_live WHERE day = ?", (day.isoformat(),)).fetchone()[0]
    if grew or gone:
        changed(log, user)
    return kept


def live_steps(db, lo_day, hi_day):
    """{day: the watch's own count of its steps} for the days that have one, of [lo_day] to [hi_day]."""
    return dict(db.execute("SELECT day, steps FROM health_live WHERE day BETWEEN ? AND ?", (lo_day, hi_day)))


# ---- reading it back ---------------------------------------------------------------------------


def named(source):
    """[source] by its name now: the phone's counter under one of its old names is "phone"."""
    return "phone" if source.startswith(PHONE_PACKAGE) else source


def rank(source):
    """Sort key: the sources in PRIORITY first, in its order, then the rest alphabetically."""
    name = named(source)
    return (PRIORITY.index(name), source) if name in PRIORITY else (len(PRIORITY), source)


def chosen(db, kind, lo_day, hi_day):
    """{day: the source that counts that day} for [kind]."""
    best = {}
    rows = db.execute(
        "SELECT DISTINCT day, source FROM health WHERE kind = ? AND day BETWEEN ? AND ?", (kind, lo_day, hi_day),
    )
    for day, source in rows:
        if day not in best or rank(source) < rank(best[day]):
            best[day] = source
    return best


def whole(value):
    """A number as an int when it is one, so 8123.0 steps read as 8123."""
    return int(value) if float(value).is_integer() else value


def stages_of(detail):
    try:
        found = json.loads(detail).get("stages", [])
    except (ValueError, AttributeError):
        return []
    return [s for s in found if isinstance(s, list) and len(s) == 3] if isinstance(found, list) else []


def sleep_sessions(db, lo_day, hi_day):
    """The sessions that count, each as (day, source, start, end, stages), oldest first."""
    best = chosen(db, "sleep", lo_day, hi_day)
    rows = db.execute(
        "SELECT day, source, start, end, detail FROM health WHERE kind = 'sleep' AND day BETWEEN ? AND ?"
        " ORDER BY start", (lo_day, hi_day),
    )
    return [(day, source, start, end, stages_of(detail)) for day, source, start, end, detail in rows
            if best.get(day) == source]


def stage_minutes(start, end, stages):
    """Minutes in each stage, and asleep (everything but awake) as `minutes`."""
    spent = dict.fromkeys(STAGES, 0)
    if stages:
        for lo, hi, name in stages:
            spent[name] += hi - lo
    else:
        spent["asleep"] = end - start
    out = {"minutes": round(sum(v for k, v in spent.items() if k != "awake") / MINUTE_MS)}
    out.update({k: round(v / MINUTE_MS) for k, v in spent.items()})
    return out


# How often each user's health rows changed in this process, by data folder and user: write(),
# delete_one() and set_live() (the watch's count, when it grew or an old one went), the only writers,
# count one each once their transaction is in. A summary worked out at one count is still right while
# the count stays.
_changes = {}
_changes_lock = threading.Lock()
# days_of()'s summaries, newest last: (data folder, user, first day, last day) -> (count, days).
_days_kept = OrderedDict()
_days_lock = threading.Lock()
DAYS_KEPT = 32


def changed(log, user):
    """Counts a change to [user]'s health rows, so summaries worked out before it aren't used again."""
    with _changes_lock:
        key = (log.data_dir, user)
        _changes[key] = _changes.get(key, 0) + 1


def change_count(log, user):
    with _changes_lock:
        return _changes.get((log.data_dir, user), 0)


def days_of(log, user, lo_day, hi_day):
    """days() for [user]'s health, worked out once until it changes, and one at a time.

    A year of days reads every step, distance and energy record in it, and the database driver lets
    go of Python's lock and takes it back for each row: three such reads at once took 15 to 17 s
    each on the server's phone where one alone took half a second, past xrnfit's 20 s wait, and xrnfit
    sends the same ranges together when it starts and after each batch it posts. Worked out in turn,
    the second of two alike waits for the first and takes its answer."""
    key = (log.data_dir, user, lo_day, hi_day)
    with _days_lock:
        count = change_count(log, user)
        kept = _days_kept.get(key)
        if kept is not None and kept[0] == count:
            _days_kept.move_to_end(key)
            return copy.deepcopy(kept[1])
        found = days(log.db(user), lo_day, hi_day)
        # The count read before the reading: a change during it leaves this one older than the next.
        _days_kept[key] = (count, found)
        _days_kept.move_to_end(key)
        while len(_days_kept) > DAYS_KEPT:
            _days_kept.popitem(last=False)
        return copy.deepcopy(found)


def blank_day():
    """A day with nothing in it, as days() and the API write one."""
    return {"steps": None, "sleep": None, "heartRate": None, "weightKg": None, "spo2": None, "stress": None,
            "distance": None, "activeEnergy": None}


def spread(db, kind, lo_day, hi_day):
    """{day: (min, mean, max)} of a SAMPLED kind, from the source that counts each day."""
    best = chosen(db, kind, lo_day, hi_day)
    rows = db.execute(
        "SELECT day, source, MIN(value), AVG(value), MAX(value) FROM health"
        " WHERE kind = ? AND day BETWEEN ? AND ? GROUP BY day, source", (kind, lo_day, hi_day),
    )
    return {day: (low, mean, high) for day, source, low, mean, high in rows if best.get(day) == source}


def days(db, lo_day, hi_day):
    """{day: {"steps", "sleep", "heartRate", "weightKg", "spo2", "stress"}} for the days that have
    anything; times in the sleep stay epoch ms for the caller to write out. Every figure of a day's
    steps the hub gives comes from here: a day's steps are its records' or the watch's own count of
    them, whichever is more (live_steps)."""
    out = {}

    def at(day):
        return out.setdefault(day, blank_day())

    for kind, key in AMOUNTS.items():
        for day, sources in counted(db, kind, lo_day, hi_day).items():
            at(day)[key] = round(day_total(day, sources))
    for day, count in live_steps(db, lo_day, hi_day).items():
        # The higher, never the two added up: the watch counted the walking the records count.
        held = at(day)["steps"]
        at(day)["steps"] = count if held is None else max(held, count)
    for day, (low, mean, high) in spread(db, "heart_rate", lo_day, hi_day).items():
        at(day)["heartRate"] = {"min": whole(low), "avg": round(mean), "max": whole(high), "resting": None}
    best = chosen(db, "resting_heart_rate", lo_day, hi_day)
    for day, source, value in db.execute(
        "SELECT day, source, value FROM health WHERE kind = 'resting_heart_rate' AND day BETWEEN ? AND ?"
        " ORDER BY start", (lo_day, hi_day),
    ):
        if best.get(day) == source:
            heart = at(day)["heartRate"]
            if heart is None:
                heart = at(day)["heartRate"] = {"min": None, "avg": None, "max": None, "resting": None}
            heart["resting"] = whole(value)  # the day's last, as rows come oldest first
    for kind in ("spo2", "stress"):
        for day, (low, mean, high) in spread(db, kind, lo_day, hi_day).items():
            at(day)[kind] = {"min": whole(low), "avg": round(mean), "max": whole(high)}
    longest = {}  # day: the minutes asleep in its longest sleep so far, the night
    for day, _, start, end, stages in sleep_sessions(db, lo_day, hi_day):
        night = stage_minutes(start, end, stages)
        sleep = at(day)["sleep"]
        if sleep is None:
            at(day)["sleep"] = {**night, "start": start, "end": end}
        else:  # a nap and the night, from the same source: the day's sleep is both, at the night's times
            for key, value in night.items():
                sleep[key] += value
            if night["minutes"] > longest[day]:
                sleep["start"], sleep["end"] = start, end
        longest[day] = max(longest.get(day, 0), night["minutes"])
    for day, value in db.execute(
        "SELECT day, value FROM health WHERE kind = 'weight' AND day BETWEEN ? AND ? ORDER BY start", (lo_day, hi_day),
    ):
        at(day)["weightKg"] = whole(value)
    return out


def samples(db, kind, lo_day, hi_day):
    """[(ms, value)] of a SAMPLED kind from the source that counts each day, oldest first."""
    best = chosen(db, kind, lo_day, hi_day)
    rows = db.execute(
        "SELECT day, source, start, value FROM health WHERE kind = ? AND day BETWEEN ? AND ? ORDER BY start",
        (kind, lo_day, hi_day),
    )
    return [(start, whole(value)) for day, source, start, value in rows if best.get(day) == source]


def heart_rate(db, lo_day, hi_day):
    """[(ms, bpm)] from the source that counts each day, oldest first."""
    return samples(db, "heart_rate", lo_day, hi_day)


def midnight_ms(day):
    """Local midnight at the start of [day] (2026-11-15), in epoch ms."""
    return int(datetime.fromisoformat(day).timestamp() * 1000)


def shares(start, end, value, zero, every):
    """[(bucket start, part start, part end, part of value)]: a record over the buckets of [every] ms
    counted from [zero] that it covers, shared out by how much of it falls in each, so an old
    export's hour doesn't all land in its first minute."""
    lo = zero + (start - zero) // every * every
    if end <= lo + every:  # most records: the watch's minutes
        return [(lo, start, end, value)]
    out = []
    while lo < end:
        a, b = max(start, lo), min(end, lo + every)
        if b > a:
            out.append((lo, a, b, value * (b - a) / (end - start)))
        lo += every
    return out


def counted(db, kind, lo_day, hi_day):
    """{day: {source: [(start, end, amount)]}}: the records that make each day's figure of an AMOUNTS
    kind. The first source in PRIORITY that has something that day counts alone, as for every kind;
    but when that is the watch or the phone, every CARRIED source that day counts, and winners()
    picks between them quarter hour by quarter hour. Imported days, and another app's, stay one
    source's. The phone's counter under all its names is one source, "phone", and a record sent
    under two of them (the same one sent again after a start over) counts once."""
    rows = db.execute(  # in the index's order, so grouping them needs no sort
        "SELECT day, source, start, end, value FROM health WHERE kind = ? AND day BETWEEN ? AND ? ORDER BY day, source",
        (kind, lo_day, hi_day),
    )
    out = {}
    for day, of_day in groupby(rows, key=itemgetter(0)):
        sources = {}
        for source, of_source in groupby(of_day, key=itemgetter(1)):
            records = [(start, end if end and end > start else start + 1, value) for _, _, start, end, value in of_source]
            name = named(source)
            if name in sources:  # the phone under a second name that day
                records = list(dict.fromkeys(sources[name] + records))
            sources[name] = records
        best = min(sources, key=rank)
        keep = CARRIED if best in CARRIED else (best,)
        out[day] = {name: records for name, records in sources.items() if name in keep}
    return out


def winners(day, sources):
    """{quarter hour's start: (source, amount)}: for each quarter hour from [day]'s midnight, the
    source of [sources] that counts it: the one with more in it, and between equal ones the first in
    PRIORITY. Adding them would count the same walking twice, and the owner asked for the higher
    (2026-12-01) over the watch's own. A record across a quarter hour's edge is shared out by time,
    each part counting in its own quarter."""
    zero = midnight_ms(day)
    amounts = {}
    for source, records in sources.items():
        for start, end, value in records:
            lo = zero + (start - zero) // QUARTER_MS * QUARTER_MS
            if end <= lo + QUARTER_MS:  # most records, without the call
                amounts[lo, source] = amounts.get((lo, source), 0) + value
                continue
            for lo, _, _, part in shares(start, end, value, zero, QUARTER_MS):
                amounts[lo, source] = amounts.get((lo, source), 0) + part
    ranks, out = {source: rank(source) for source in sources}, {}
    for (lo, source), amount in amounts.items():
        first = (-amount, ranks[source])
        held = out.get(lo)
        if held is None or first < held[2]:
            out[lo] = (source, amount, first)
    return {lo: (source, amount) for lo, (source, amount, _) in out.items()}


def day_total(day, sources):
    """A day's figure from what counted() has for it: one source's sum, or each quarter hour's winner's."""
    if len(sources) == 1:
        return sum(value for records in sources.values() for _, _, value in records)
    return sum(amount for _, amount in winners(day, sources).values())


def day_parts(day, sources):
    """[(start, end, amount)] that add up to day_total(): one source's records, or each quarter
    hour's part of its winner's."""
    if len(sources) == 1:
        return next(iter(sources.values()))
    won, zero = winners(day, sources), midnight_ms(day)
    return [(a, b, part) for source, records in sources.items() for start, end, value in records
            for lo, a, b, part in shares(start, end, value, zero, QUARTER_MS) if won[lo][0] == source]


def step_buckets(db, lo_day, hi_day, every_minutes):
    """[(bucket start ms, steps)]: each day's steps as counted() has them, summed in buckets of
    [every_minutes] counted from each day's local midnight, oldest first, empty buckets left out.
    Each day's buckets add up to its total in days(), except on a day the watch's own count, which
    has no time of day, is more than its records."""
    every = every_minutes * MINUTE_MS
    sums = {}
    for day, sources in counted(db, "steps", lo_day, hi_day).items():
        zero = midnight_ms(day)
        for start, end, value in day_parts(day, sources):
            for lo, _, _, part in shares(start, end, value, zero, every):
                sums[lo] = sums.get(lo, 0) + part
    # Whole steps that still add up to the day's total: each bucket gets the rounded running sum's
    # step, so two half hours of 2160.5 come out 2160 and 2161, not 2160 twice.
    out, day, run = [], None, 0.0
    for at, total in sorted(sums.items()):
        if day_of(at) != day:
            day, run = day_of(at), 0.0
        whole_steps = round(run + total) - round(run)
        run += total
        if whole_steps > 0:
            out.append((at, whole_steps))
    return out


def impedance_of(detail):
    try:
        value = json.loads(detail).get("impedance")
    except (ValueError, AttributeError):
        return None
    return whole(value) if is_number(value) else None


def body_of(detail):
    """The scale app's own figures kept with a weighing, or None."""
    try:
        body = json.loads(detail).get("body")
    except (ValueError, AttributeError):
        return None
    return body if isinstance(body, dict) and body else None


def weighings(db, lo_day, hi_day):
    """[(ms, kg, impedance or None, source, body or None, id)], every source's, oldest first."""
    rows = db.execute(
        "SELECT start, value, detail, source, rid FROM health WHERE kind = 'weight' AND day BETWEEN ? AND ? ORDER BY start",
        (lo_day, hi_day),
    )
    return [(start, whole(value), impedance_of(detail), source, body_of(detail), rid)
            for start, value, detail, source, rid in rows]


def latest(db, kind):
    """(ms, value, detail) of the newest reading of [kind], or None."""
    return db.execute(
        "SELECT start, value, detail FROM health WHERE kind = ? ORDER BY start DESC LIMIT 1", (kind,),
    ).fetchone()


def latest_resting(db):
    """The newest day's resting heart rate, from the source that counts that day."""
    found = resting_day(db)
    return found[1] if found else None


def resting_day(db):
    """(day, bpm) of the newest day with a resting heart rate, from the source that counts that
    day, or None."""
    row = db.execute("SELECT MAX(day) FROM health WHERE kind = 'resting_heart_rate'").fetchone()
    if not row or row[0] is None:
        return None
    best = chosen(db, "resting_heart_rate", row[0], row[0])[row[0]]
    value = db.execute(
        "SELECT value FROM health WHERE kind = 'resting_heart_rate' AND day = ? AND source = ? ORDER BY start DESC LIMIT 1",
        (row[0], best),
    ).fetchone()
    return row[0], whole(value[0])


WEEK_BACK = (4, 14)  # days before the newest weighing that can stand for "a week ago"


def weight_trend(db):
    """The newest weighing as {"at", "kg"}, with "change" against the weighing nearest a week before
    it, and "since" (that one's time); the two are None when nothing was weighed 4 to 14 days before.
    Every source's weighings count, as everywhere for weight. None when nothing was ever weighed."""
    last = latest(db, "weight")
    if not last:
        return None
    at, kg = last[0], whole(last[1])
    lo, hi = WEEK_BACK
    rows = db.execute(
        "SELECT start, value FROM health WHERE kind = 'weight' AND start BETWEEN ? AND ?",
        (at - hi * DAY_MS, at - lo * DAY_MS),
    ).fetchall()
    before = min(rows, key=lambda r: abs(at - 7 * DAY_MS - r[0]), default=None)
    return {
        "at": at, "kg": kg,
        "change": whole(round(last[1] - before[1], 1)) if before else None,
        "since": before[0] if before else None,
    }


def held(db):
    """How much is kept: rows of each kind (a run of samples counts each one) and the first and last
    day."""
    counts = dict(db.execute("SELECT kind, COUNT(*) FROM health GROUP BY kind").fetchall())
    first, last = db.execute("SELECT MIN(day), MAX(day) FROM health").fetchone()
    return {
        "steps": counts.get("steps", 0), "heartRate": counts.get("heart_rate", 0), "sleep": counts.get("sleep", 0),
        "weight": counts.get("weight", 0), "spo2": counts.get("spo2", 0), "stress": counts.get("stress", 0),
        "distance": counts.get("distance", 0), "activeEnergy": counts.get("active_energy", 0),
        "first": first, "last": last,
    }


def stored_bytes(db):
    """What the health table and its indexes take in the database file, or None where SQLite was
    built without its dbstat table."""
    try:
        row = db.execute(
            "SELECT SUM(pgsize) FROM dbstat WHERE name IN (SELECT name FROM sqlite_master WHERE tbl_name = 'health')"
        ).fetchone()
    except sqlite3.OperationalError:  # no such table: dbstat
        return None
    return row[0] or 0


def received_by_day(db, since_ms):
    """{received ms: rows} for the batches written since [since_ms]: one write is one moment."""
    return dict(db.execute(
        "SELECT received, COUNT(*) FROM health WHERE received >= ? GROUP BY received", (since_ms,),
    ).fetchall())


def last_received(db, source=None):
    """When the newest record (of [source], if given) arrived, in ms, or None when none ever has.
    Asked on its own, MAX reads one entry of an index; beside COUNT(*) it read the whole table."""
    if source is None:
        return db.execute("SELECT MAX(received) FROM health").fetchone()[0]
    return db.execute("SELECT MAX(received) FROM health WHERE source = ?", (source,)).fetchone()[0]


def size(db):
    """(rows, when the newest arrived in ms or None), for the API's index. The count reads every
    row of an index: Today and the Overview ask last_received instead."""
    return db.execute("SELECT COUNT(*) FROM health").fetchone()[0], last_received(db)


# ---- the export --------------------------------------------------------------------------------
# This table is the only copy of the health history, so it can be written out whole: as JSON, a
# record a sender's reading in the shape /api/health takes it (with its source), so a copy could be
# posted back; or as CSV, a line a row, for a spreadsheet. Nothing leaves the server for it: the
# command writes a file on it, and the owner's own request downloads one.

EXPORT_FORMATS = ("csv", "json")
EXPORT_COLUMNS = ("source", "id", "kind", "day", "start", "end", "value", "detail")
EXPORT_BATCH = 500  # rows read and written out at a time; a year of heart rate is half a million


def export_rows(db, lo_day=None, hi_day=None):
    """Every row kept, a record's rows together and in time order, of the days [lo_day] to [hi_day]
    (either open). The order is the table's own key, so nothing is sorted."""
    where, args = [], []
    if lo_day:
        where.append("day >= ?")
        args.append(lo_day)
    if hi_day:
        where.append("day <= ?")
        args.append(hi_day)
    sql = "SELECT source, rid, kind, start, end, day, value, detail FROM health"
    if where:
        sql += " WHERE " + " AND ".join(where)
    return db.execute(sql + " ORDER BY source, rid, start", args)


def export_record(rows):
    """One record's rows as /api/health takes the record, with its source."""
    source, rid, kind = rows[0][:3]
    found = {"source": source, "id": rid, "kind": kind}
    if kind in SAMPLED:
        found["samples"] = [[r[3], whole(r[6])] for r in rows]
        return found
    _, _, _, start, end, _, value, detail = rows[0]
    found["start"] = start
    if kind in AMOUNTS:
        found.update(end=end, value=whole(value))
    elif kind == "sleep":
        found.update(end=end, minutes=whole(round(value, 3)))
        stages = stages_of(detail)
        if stages:
            found["stages"] = stages
    else:
        found["value"] = whole(value)
        impedance, body = impedance_of(detail), body_of(detail)
        if impedance is not None:
            found["impedance"] = impedance
        if body:
            found["body"] = body
    return found


def iso_ms(ms):
    """[ms] as a local time with its offset, to the millisecond: exact, and a spreadsheet reads it."""
    if ms is None:
        return ""
    return datetime.fromtimestamp(ms / 1000).astimezone().isoformat(timespec="milliseconds")


def export(db, fmt, lo_day=None, hi_day=None, now_ms=None):
    """The rows of [lo_day] to [hi_day] (all, without them) as text in [fmt], a piece at a time, so
    the whole history is never held at once."""
    rows = export_rows(db, lo_day, hi_day)
    if fmt == "csv":
        import csv
        import io

        out = io.StringIO()
        write = csv.writer(out, lineterminator="\n").writerow
        write(EXPORT_COLUMNS)
        while batch := rows.fetchmany(EXPORT_BATCH):
            for source, rid, kind, start, end, day, value, detail in batch:
                write((source, rid, kind, day, iso_ms(start), iso_ms(end), whole(value), "" if detail == "{}" else detail))
            yield out.getvalue()
            out.seek(0)
            out.truncate()
        yield out.getvalue()
        return
    head = {"exported": iso_ms(now_ms if now_ms is not None else int(time.time() * 1000)), "from": lo_day, "to": hi_day}
    yield json.dumps(head, separators=(",", ":"))[:-1] + ',"records":['
    first = True
    record = []
    while batch := rows.fetchmany(EXPORT_BATCH):
        pieces = []
        for row in batch:
            if record and row[:3] != record[0][:3]:
                pieces.append(("" if first else ",") + "\n" + json.dumps(export_record(record), separators=(",", ":")))
                first = False
                record = []
            record.append(row)
        yield "".join(pieces)
    if record:
        yield ("" if first else ",") + "\n" + json.dumps(export_record(record), separators=(",", ":"))
    yield "\n]}\n"


def export_name(fmt, lo_day=None, hi_day=None, today=None):
    """The file's name: health-<today>, or health-<from>-to-<to> for a part."""
    if lo_day or hi_day:
        return f"health-{lo_day or 'start'}-to-{hi_day or today}.{fmt}"
    return f"health-{today}.{fmt}"


def cli(argv):
    """`xrnhub.py health export`: the health history written to a file on this machine."""
    import argparse
    import os
    import sys
    from datetime import date

    from . import login

    def day(text):
        try:
            found = date.fromisoformat(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} isn't a day, as 2026-11-15") from None
        if not 1900 <= found.year <= 2100:
            raise argparse.ArgumentTypeError("a day from 1900 to 2100")
        return found.isoformat()

    p = argparse.ArgumentParser(prog="xrnhub.py health", description="The health history, kept only in the hub.")
    p.add_argument("action", choices=("export",))
    p.add_argument("--from", dest="lo", type=day, help="the first day (default: the first kept)")
    p.add_argument("--to", dest="hi", type=day, help="the last day (default: the last kept)")
    p.add_argument("--format", choices=EXPORT_FORMATS, default="json")
    p.add_argument("--out", help="the file to write (default: health-<day>.<format> here; - for standard output)")
    p.add_argument("--user", help="whose (default: the first user in the users file)")
    p.add_argument("--data", required=True, help="the hub's data folder")
    p.add_argument("--users", required=True, help="the htpasswd file the hub reads")
    args = p.parse_args(argv)
    if args.lo and args.hi and args.lo > args.hi:
        sys.exit("--from is after --to")
    names = login.read_names(os.path.expanduser(args.users))
    user = args.user or next(iter(names), None)
    if not user or user not in names:
        sys.exit(f"no such user in {args.users}")
    path = os.path.join(os.path.expanduser(args.data), "users", user, "hub.sqlite")
    if not os.path.isfile(path):
        sys.exit(f"{user} has no health kept here")
    from urllib.parse import quote

    db = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=5)
    try:
        pieces = export(db, args.format, args.lo, args.hi)
        if args.out == "-":
            for piece in pieces:
                sys.stdout.write(piece)
            return
        out = args.out or export_name(args.format, args.lo, args.hi, date.today().isoformat())
        tmp = f"{out}.{os.getpid()}.tmp"
        try:
            # Health is the owner's alone: the file is theirs to read, as hub.sqlite is.
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                for piece in pieces:
                    f.write(piece)
            os.replace(tmp, out)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        rows = db.execute("SELECT COUNT(*) FROM health" + (" WHERE day BETWEEN ? AND ?" if args.lo or args.hi else ""),
                          (args.lo or "0000", args.hi or "9999") if args.lo or args.hi else ()).fetchone()[0]
        print(f"Wrote {rows} rows of {user}'s health to {out}.", file=sys.stderr)
    except sqlite3.Error as e:
        sys.exit(f"can't read {path}: {e}")
    finally:
        db.close()
