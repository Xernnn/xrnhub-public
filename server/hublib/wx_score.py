"""How near each forecast came, so the next can be put right and the app can show which to trust.

Every evening what each source says of the next seven days is kept as it stands; every reading of the
nearest station is added to what its day came to. Where no station measures (abroad) nothing is kept.
It is the weather's alone and no user's, so it has a database of its own beside theirs; losing it
loses only the score, and the blend then learns again.
"""
import json
import os
import sqlite3
import statistics
import threading
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS made(
    place TEXT NOT NULL, day TEXT NOT NULL, ahead INTEGER NOT NULL, source TEXT NOT NULL,
    high REAL, low REAL, rain REAL, PRIMARY KEY(place, day, ahead, source)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS seen(
    place TEXT NOT NULL, day TEXT NOT NULL, high REAL, low REAL, mm REAL NOT NULL DEFAULT 0,
    readings INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(place, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS gauge(
    place TEXT PRIMARY KEY, station TEXT NOT NULL, name TEXT NOT NULL, at INTEGER NOT NULL, mm REAL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS usual(place TEXT PRIMARY KEY, year INTEGER NOT NULL, doc TEXT NOT NULL) WITHOUT ROWID;
"""
EVENING_H = 17  # a day's forecasts are kept as they stand from this hour, the place's own
AHEAD = 7
LEARN_DAYS = 30
SLOW = 5  # so few days count for less: 5 days' error is taken half, 30 days' nearly whole
KEEP_DAYS = 400
WET_MM = 0.2  # what the Bureau's chance of rain is the chance of
MIN_READINGS = 30  # of 48 half hours, for a day's rain to be known
SCORED = (1, 3, 5, 7)


class Scores:
    def __init__(self, folder):
        self.path = os.path.join(folder, "weather.sqlite")
        self.lock = threading.Lock()  # one connection, every use under it
        self.db = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        with self.lock:
            self.db.close()

    def keep_made(self, place, today, hour, rows):
        """[rows] ({"source", "day", "high", "low", "rain"}) as today's word on the days ahead, once it's
        evening. The first kept stands: what came later the same evening isn't a day ahead any more."""
        if hour < EVENING_H:
            return
        first = datetime.fromisoformat(today).date()
        kept = []
        for row in rows:
            ahead = (datetime.fromisoformat(row["day"]).date() - first).days
            if 1 <= ahead <= AHEAD and (row["high"] is not None or row["low"] is not None):
                kept.append((place, row["day"], ahead, row["source"], row["high"], row["low"], row["rain"]))
        with self.lock, self.db:
            self.db.executemany("INSERT OR IGNORE INTO made VALUES(?,?,?,?,?,?,?)", kept)

    def keep_seen(self, place, station, offset):
        """One reading of the [place]'s station."""
        with self.lock, self.db:
            last = self.db.execute("SELECT station, at, mm FROM gauge WHERE place = ?", (place,)).fetchone()
            if last and last[0] == station["id"] and station["at"] <= last[1]:
                return
            for field, column, keep in (("high", "high", "MAX"), ("low", "low", "MIN")):
                hit = station[field]
                if hit:
                    self.db.execute(
                        f"INSERT INTO seen(place, day, {column}) VALUES(?,?,?) ON CONFLICT(place, day) DO UPDATE SET "
                        f"{column} = {keep}(COALESCE({column}, excluded.{column}), excluded.{column})",
                        (place, hit["day"], hit["temp"]))
            mm, fell = station["mmSince9"], 0.0
            if mm is not None and last and last[0] == station["id"] and last[2] is not None:
                # The gauge is emptied at nine: less than before means it has started again.
                fell = mm - last[2] if mm >= last[2] else mm
            day = datetime.fromtimestamp(station["at"], timezone(timedelta(seconds=offset))).date().isoformat()
            self.db.execute(
                "INSERT INTO seen(place, day, mm, readings) VALUES(?,?,?,?) ON CONFLICT(place, day) DO UPDATE SET "
                "mm = mm + excluded.mm, readings = readings + excluded.readings", (place, day, fell, int(mm is not None)))
            self.db.execute("INSERT OR REPLACE INTO gauge VALUES(?,?,?,?,?)",
                            (place, station["id"], station["name"], station["at"], mm))

    def keep_usual(self, place, year, doc):
        """What the [place]'s days are usually like, as read in [year]."""
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO usual VALUES(?,?,?)", (place, year, json.dumps(doc, separators=(",", ":"))))

    def usual(self, place):
        """(the year it was read in, what keep_usual kept), or None."""
        with self.lock:
            row = self.db.execute("SELECT year, doc FROM usual WHERE place = ?", (place,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def off(self, place, today):
        """How far off each source's highs and lows have been over the LEARN_DAYS before [today], for
        wx_blend.days_of: a function of (source, days ahead) giving (high, low), 0 where nothing is known."""
        since = (datetime.fromisoformat(today).date() - timedelta(days=LEARN_DAYS)).isoformat()
        with self.lock:
            rows = self.db.execute(
                "SELECT source, ahead, SUM(made.high - seen.high), COUNT(made.high - seen.high), "
                "SUM(made.low - seen.low), COUNT(made.low - seen.low) FROM made JOIN seen USING(place, day) "
                "WHERE place = ? AND day >= ? AND day < ? GROUP BY source, ahead", (place, since, today)).fetchall()
        known = {(s, a): ((high or 0) / (n + SLOW), (low or 0) / (m + SLOW)) for s, a, high, n, low, m in rows}
        return lambda source, ahead: known.get((source, max(1, min(AHEAD, ahead))), (0.0, 0.0))

    def table(self, place, today):
        """The last LEARN_DAYS' average error: {"station", "days", "sources": {source: {"1": {"high", "low",
        "wet", "days"}}}}, `wet` the percentage of days called wet or dry rightly."""
        since = (datetime.fromisoformat(today).date() - timedelta(days=LEARN_DAYS)).isoformat()
        with self.lock:
            rows = self.db.execute(
                "SELECT source, ahead, made.high, made.low, rain, seen.high, seen.low, mm, readings, day FROM made "
                "JOIN seen USING(place, day) WHERE place = ? AND day >= ? AND day < ?", (place, since, today)).fetchall()
            station = self.db.execute("SELECT name FROM gauge WHERE place = ?", (place,)).fetchone()
        sources, found = {}, {}
        for source, ahead, high, low, rain, was_high, was_low, mm, readings, _ in rows:
            if ahead not in SCORED:
                continue
            hit = found.setdefault((source, ahead), ([], [], []))
            if high is not None and was_high is not None:
                hit[0].append(abs(high - was_high))
            if low is not None and was_low is not None:
                hit[1].append(abs(low - was_low))
            if rain is not None and readings >= MIN_READINGS:
                hit[2].append((rain >= 50) == (mm >= WET_MM))
        for (source, ahead), (highs, lows, wets) in sorted(found.items()):
            sources.setdefault(source, {})[str(ahead)] = {
                "high": round(statistics.fmean(highs), 2) if highs else None,
                "low": round(statistics.fmean(lows), 2) if lows else None,
                "wet": round(100 * sum(wets) / len(wets)) if wets else None, "days": max(len(highs), len(lows)),
            }
        return {"station": station[0] if station else None, "days": len({r[9] for r in rows}), "sources": sources}

    def prune(self, today):
        before = (datetime.fromisoformat(today).date() - timedelta(days=KEEP_DAYS)).isoformat()
        with self.lock, self.db:
            for name in ("made", "seen"):
                self.db.execute(f"DELETE FROM {name} WHERE day < ?", (before,))
