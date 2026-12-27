"""Read-only views of the other xrn services' data, from their files on this machine.

The hub runs next to them, so it reads what they wrote instead of asking for it over HTTP with a
stored password. Their writes swap files in by rename, so a read sees one whole version; the habits
database opens read-only, which SQLite allows beside a live writer. Nothing here opens a file for
writing. A service that isn't set up, or a file that won't parse, reads as empty: the hub shows
less, it never falls over.

What leaves this module is what the pages need and no more. In particular xrnrule's settings hold
the sentence that buys extra minutes, and they stay here.
"""
import json
import os
import re
import sqlite3
import threading
import time
from datetime import date, timedelta
from urllib.parse import quote

from . import ical
from .machine import home_folder

MAX_ICS = 1024 * 1024  # one event; anything bigger isn't a calendar entry
CAL_REFRESH_S = 300
CAL_MEMO_SIZE = 16  # the same few ranges are asked for over and over between sweeps
# The folders every browser has, by xrnmark's ids for them, and how deep its folders may nest.
MARK_ROOTS = {"toolbar": "Toolbar", "menu": "Menu", "other": "Other", "mobile": "Mobile"}
MARK_DEPTH = 1000
MARK_GONE_MS = 30 * 86400 * 1000  # xrnmark-sync's DEVICE_GONE_MS
RATES_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.json")
RACY_S = 2  # a file read this soon after it changed may change again under the same mtime


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class Sources:
    def __init__(self, home, user):
        self.home = home
        self.user = user
        self._json_cache = {}
        self.calendar = CalendarIndex(os.path.join(home, "radicale", "collections", "collection-root", user))
        self.entry_times = {}
        self.entry_notes = {}
        self.entry_auto = {}  # (habit, day): the xrnloop server's rule that wrote the entry, as "weight"
        self._habits_hit = None  # (the files' stamps, when read, (habits, entries, start hour), times, notes, auto)
        self.finder = None  # what search.py keeps of this user's things
        self._rule_lock = threading.Lock()
        self._rule_log = None  # (device, inode, bytes read, the last line read, the events in them)

    def path(self, service, *parts):
        return os.path.join(home_folder(self.home, f"{service}-sync"), "data", "users", self.user, *parts)

    def cached_json(self, path):
        """A parsed file, read again only when it changes; xrnrule's is big and asked for often."""
        try:
            stamp = os.stat(path).st_mtime_ns
        except OSError:
            return None
        hit = self._json_cache.get(path)
        if hit and hit[0] == stamp:
            return hit[1]
        doc = read_json(path)
        self._json_cache[path] = (stamp, doc)
        return doc

    # ---- xrnloop -----------------------------------------------------------------------------

    def habits(self):
        """(habits, {habit uuid: {date string: value}}, the hour a habit day starts). Read again
        only when the database or its write-ahead log changes: Today, Review and the nudges each
        ask, every minute, and every entry ever made is in it. Callers only read what comes back."""
        path = self.path("xrnloop", "loop.sqlite")
        stamp = file_stamp(path), file_stamp(path + "-wal")
        if stamp[0] is None:
            return [], {}, 3
        hit = self._habits_hit
        if hit and hit[0] == stamp and hit[1] - max(s[0] for s in stamp if s) / 1e9 > RACY_S:
            self.entry_times, self.entry_notes, self.entry_auto = hit[3], hit[4], hit[5]
            return hit[2]
        read_at = time.time()
        try:
            db = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=2)
        except sqlite3.Error:
            return [], {}, 3
        try:
            meta = dict(db.execute("SELECT key, value FROM meta"))
            habits = []
            for uuid, data in db.execute("SELECT uuid, data FROM habits WHERE deleted = 0"):
                try:
                    h = json.loads(data)
                except ValueError:
                    continue
                if not isinstance(h, dict):
                    continue
                habits.append({
                    "id": uuid,
                    "name": str(h.get("name") or ""),
                    "question": str(h.get("question") or ""),
                    "description": str(h.get("description") or ""),
                    "archived": bool(h.get("archived")),
                    "position": h.get("position") or 0,
                    "type": h.get("type") or 0,
                    "targetType": h.get("targetType") or 0,
                    "targetValue": h.get("targetValue") or 0,
                    "unit": str(h.get("unit") or ""),
                    "freqNum": h.get("freqNum") or 1,
                    "freqDen": h.get("freqDen") or 1,
                    "color": h.get("color"),
                })
            habits.sort(key=lambda h: h["position"])
            entries = {}
            times = {}
            notes = {}
            auto = {}
            # Which of the server's own rules wrote an entry (xrnloop-sync since 2026-12-04, "Where a
            # tick came from" in its XRNLOOP.md): '' for one made by hand. An older database has no
            # such column, and then nothing is marked.
            marked = "auto" in {r[1] for r in db.execute("PRAGMA table_info(entries)")}
            sql = f"SELECT habit, date, value, notes, mtime, {'auto' if marked else chr(39) * 2} FROM entries"
            for habit, day, value, text, mtime, rule in db.execute(sql):
                entries.setdefault(habit, {})[day] = value
                times[(habit, day)] = mtime
                if text:
                    notes[(habit, day)] = text
                if rule and isinstance(rule, str):
                    auto[(habit, day)] = rule
            # A tick from the page has to carry these back: a newer time to win, the note to keep it.
            self.entry_times = times
            self.entry_notes = notes
            self.entry_auto = auto
            found = habits, entries, meta.get("day_start_hour", 3)
            self._habits_hit = (stamp, read_at, found, times, notes, auto)
            return found
        except sqlite3.Error:
            return [], {}, 3
        finally:
            db.close()

    # ---- xrnrule -----------------------------------------------------------------------------

    def rule_state(self):
        doc = self.cached_json(self.path("xrnrule", "state.json"))
        data = (doc or {}).get("data") if isinstance(doc, dict) else None
        return data if isinstance(data, dict) else {}

    def rule_events(self, since_ms=0):
        """The devices' log: blocked opens, habits done, unlocks. Newest last. xrnrule only appends
        to the file, or writes a new one when it drops old events, so each line is parsed once: a
        later read takes the lines added since, unless the file was replaced or no longer holds
        the last line read where it was."""
        path = self.path("xrnrule", "events.jsonl")
        with self._rule_lock:
            try:
                with open(path, "rb") as f:
                    st = os.fstat(f.fileno())
                    seen = self._rule_log
                    if not (seen and seen[:2] == (st.st_dev, st.st_ino) and st.st_size >= seen[2]
                            and still_there(f, seen[2], seen[3])):
                        seen = (st.st_dev, st.st_ino, 0, b"", [])
                    f.seek(seen[2])
                    data = f.read()
            except OSError:
                self._rule_log = None
                return []
            end = data.rfind(b"\n") + 1  # a line still being written waits for its newline
            lines = data[:end].splitlines(keepends=True)
            found = seen[4]
            for line in lines:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and isinstance(e.get("at"), (int, float)):
                    found.append(e)
            self._rule_log = (*seen[:2], seen[2] + end, lines[-1] if lines else seen[3], found)
            return [e for e in found if e["at"] >= since_ms]

    def rule_usage(self):
        """The devices' screen time as xrnrule-sync keeps it (usage.json; the laptop and the phone
        send it): {"days": {device: {"YYYY-MM-DD": {"apps": {app id: ms}, "sites": {host: ms}}}},
        "names": {app id: name}}. Empty when there's none."""
        doc = self.cached_json(self.path("xrnrule", "usage.json"))
        return doc if isinstance(doc, dict) else {}

    # ---- xrnwal ---------------------------------------------------------------------------

    def wallet(self):
        doc = self.cached_json(self.path("xrnwal", "state.json"))
        data = (doc or {}).get("data") if isinstance(doc, dict) else None
        return data if isinstance(data, dict) else {}

    def exchange_rates(self):
        """The newest day's exchange rates xrnwal-sync has: {"date", "source", "usd": {code: units per
        US dollar}}, a file a day for every user (rates aren't anyone's). None before the first. A day
        whose file can't be read gives way to the one before it."""
        folder = os.path.join(home_folder(self.home, "xrnwal-sync"), "data", "rates")
        try:
            days = sorted((n for n in os.listdir(folder) if RATES_FILE.fullmatch(n)), reverse=True)
        except OSError:
            return None
        for name in days[:7]:
            doc = self.cached_json(os.path.join(folder, name))
            if isinstance(doc, dict) and isinstance(doc.get("usd"), dict) and doc["usd"]:
                return {"date": name.removesuffix(".json"), "source": doc.get("source"), "usd": doc["usd"]}
        return None

    # ---- xrntube ------------------------------------------------------------------------------

    def channel_count(self):
        doc = self.cached_json(self.path("xrntube", "state.json"))
        data = (doc or {}).get("data", doc) if isinstance(doc, dict) else None
        channels = data.get("channels") if isinstance(data, dict) else None
        return len(channels) if isinstance(channels, (list, dict)) else 0

    # ---- xrnhome -----------------------------------------------------------------------------

    def inventory(self):
        doc = self.cached_json(self.path("xrnhome", "state.json"))
        data = (doc or {}).get("data") if isinstance(doc, dict) else None
        items = data.get("items") if isinstance(data, dict) else None
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    # ---- xrnmark (for search) ----------------------------------------------------------------

    def bookmarks(self):
        """[{"id", "title", "url", "folders", "added"}] from the bookmark tree xrnmark's browsers share
        (its docs/spec.md): `folders` are the names on the way down to it, `added` epoch ms or None.
        Not kept here as the other files are: the tree runs to megabytes, and search keeps its own."""
        doc = read_whole(self.path("xrnmark", "bookmarks.json"))
        data = doc.get("data") if isinstance(doc, dict) else None
        nodes = data.get("nodes") if isinstance(data, dict) else None
        nodes = {k: n for k, n in nodes.items() if isinstance(n, dict)} if isinstance(nodes, dict) else {}
        paths = {root: (name,) for root, name in MARK_ROOTS.items()}

        def path_of(nid):
            """The folders down to and including [nid], walked up without recursion: a damaged tree can
            hold a loop, which ends at the first folder met twice."""
            climbed, seen = [], set()
            while nid not in paths and nid in nodes and nid not in seen and len(climbed) < MARK_DEPTH:
                seen.add(nid)
                climbed.append(nid)
                nid = nodes[nid].get("parent")
                if not isinstance(nid, str):
                    break
            above = paths.get(nid, ()) if isinstance(nid, str) else ()
            for folder in reversed(climbed):
                # A name under the browser's own folders stands without theirs: "Uni", not "Toolbar / Uni".
                name = nodes[folder].get("title")
                above = (above if nodes[folder].get("parent") not in MARK_ROOTS else ()) + (
                    (name,) if isinstance(name, str) and name else ())
                paths[folder] = above
            return above

        found = []
        for nid, node in nodes.items():
            url, title, parent = node.get("url"), node.get("title"), node.get("parent")
            if node.get("kind") != "bookmark" or not isinstance(url, str):
                continue
            added = node.get("ct")
            found.append({
                "id": nid, "title": title if isinstance(title, str) else "", "url": url,
                "folders": path_of(parent) if isinstance(parent, str) else (),
                "rooted": parent in MARK_ROOTS if isinstance(parent, str) else False,
                "added": added if isinstance(added, int) and not isinstance(added, bool) and added > 0 else None,
            })
        return found

    def tabs(self, now_ms):
        """[{"id", "title", "url", "device", "seen"}]: every device's open tabs as xrnmark-sync last heard
        them, the devices it has stopped listing (30 days unheard) left out."""
        doc = read_whole(self.path("xrnmark", "tabs.json"))
        devices = doc.get("devices") if isinstance(doc, dict) else None
        found = []
        for device, entry in devices.items() if isinstance(devices, dict) else ():
            seen = entry.get("updated") if isinstance(entry, dict) else None
            if not isinstance(seen, int) or isinstance(seen, bool) or now_ms - seen >= MARK_GONE_MS:
                continue
            name, tabs = entry.get("name"), entry.get("tabs")
            for i, tab in enumerate(tabs if isinstance(tabs, list) else ()):
                if isinstance(tab, dict) and isinstance(tab.get("url"), str):
                    title = tab.get("title")
                    found.append({"id": f"{device}/{i}", "title": title if isinstance(title, str) else "",
                                  "url": tab["url"], "device": name if isinstance(name, str) else "", "seen": seen})
        return found

    # ---- xrnlrn ------------------------------------------------------------------------------

    def card_decks(self):
        """(the day they are of, [deck]): what xrnlrn-sync last wrote down of each deck, in its order there:
        its name with those over it ("Languages::Japanese"), its cards and what is left of that day, each with the
        decks' under it."""
        rows = self._cards("SELECT deck, name, day, cards, new, learning, due FROM decks_today ORDER BY name COLLATE NOCASE, deck")
        return rows[0][2] if rows else None, [
            dict(zip(("id", "name", "cards", "new", "learning", "due"), (*r[:2], *r[3:]))) for r in rows]

    def card_days(self, first, last):
        """The lines of xrnlrn's `days` from [first] to [last], oldest first. Its days start at its own day
        start in the owner's zone, and count only the decks that count. A day nothing was open on has no line."""
        return [dict(zip(("day", "answered", "new", "again", "ms", "dueLeft", "newLeft"), r), done=bool(r[7])) for r in self._cards(
            "SELECT day, answered, new, again, ms, dueLeft, newLeft, done FROM days WHERE day BETWEEN ? AND ? ORDER BY day",
            first.isoformat(), last.isoformat())]

    def card_rounds(self, first, last):
        """{day: how many practice rounds were gone through on it}: a minute, a stage or a week's race of a
        course, which xrnlrn keeps as `run` records and not as answers. A lesson's questions are answers.
        A step of the day (since xrnlrn 0.12.0) is one too: each device keeps how many it did on which day,
        for 60 days."""
        zero = date(1970, 1, 1)
        rounds = {(zero + timedelta(days=day)).isoformat(): n for day, n in self._cards(
            "SELECT json_extract(body, '$.day[0]') AS day, COUNT(*) FROM records WHERE kind='run' AND deleted IS NULL "
            "AND gone IS NULL AND purged=0 AND day BETWEEN ? AND ? GROUP BY day",
            (first - zero).days, (last - zero).days)}
        for (days,) in self._cards(
                "SELECT json_extract(body, '$.stepDays' || d.name || '[0]') FROM records, "
                "(SELECT 'Phone' AS name UNION SELECT 'Laptop') AS d WHERE kind='settings' AND id='owner'"):
            try:
                kept = json.loads(days or "{}")
            except ValueError:
                continue
            for day, n in kept.items() if isinstance(kept, dict) else ():
                if day.isdigit() and type(n) is int and n > 0 and (first - zero).days <= int(day) <= (last - zero).days:
                    name = (zero + timedelta(days=int(day))).isoformat()
                    rounds[name] = rounds.get(name, 0) + n
        return rounds

    def cards_db(self):
        """xrnlrn's database for this user. xrnlrn was xrncards until 2026-12-16: until its deploy has moved
        ~/xrncards-sync to ~/xrnlrn-sync, only the old folder has it."""
        path = self.path("xrnlrn", "cards.sqlite")
        old = self.path("xrncards", "cards.sqlite")
        return old if not os.path.exists(path) and os.path.exists(old) else path

    def _cards(self, sql, *values):
        path = self.cards_db()
        if not os.path.exists(path):
            return []
        try:
            db = open_read_only(path)
            try:
                return db.execute(sql, values).fetchall()
            finally:
                db.close()
        except (Unreadable, sqlite3.Error):
            return []

    # ---- xrnimg (for search) -----------------------------------------------------------------

    def photo_files(self):
        """(the user's library, the place names every library shares)."""
        return self.path("xrnimg", "photos.sqlite"), os.path.join(self.home, "xrnimg-sync", "data", "places.sqlite")

    def photos(self):
        """{"albums", "places", "days"} of xrnimg's library, for finding them: names, dates and counts, never a
        photo, its file name or where exactly it was taken. Raises Unreadable.

        albums  [{"id", "title", "description", "count", "first", "last"}], the days as dates or None
        places  [{"id", "name", "region", "country", "count", "page"}]: what xrnimg's Places page groups by
                (the city, where there is one), and with `page` False the suburbs inside those
        days    [(date, count)]

        A photo's day is the one on the clock where it was taken, as xrnimg has it (library.py,
        LOCAL_TIME). The trash is left out everywhere, the archive from places and days, as there."""
        library, names = self.photo_files()
        local = "(COALESCE(i.edit_utc, i.taken_utc, i.created) + COALESCE(i.edit_tz, i.tz_min, 0) * 60000)"
        db = open_read_only(library)
        try:
            albums = [
                {"id": aid, "title": str(title or ""), "description": str(about or ""), "count": count,
                 "first": day_of_ms(first), "last": day_of_ms(last)}
                for aid, title, about, count, first, last in db.execute(
                    f"SELECT a.id, a.title, a.description, COUNT(i.id), MIN({local}), MAX({local}) FROM albums a "
                    "LEFT JOIN album_items ai ON ai.album_id = a.id AND ai.member = 1 "
                    "LEFT JOIN items i ON i.id = ai.item_id AND i.trashed_at IS NULL "
                    "WHERE a.deleted = 0 GROUP BY a.id")]
            shown = "i.trashed_at IS NULL AND i.archived = 0"
            days = {}
            # Whole days since 1970, rounded down before it too.
            for n, count in db.execute(
                    f"SELECT ({local} - (({local} % 86400000) + 86400000) % 86400000) / 86400000 AS n, COUNT(*) "
                    f"FROM items i WHERE {shown} GROUP BY n"):
                day = day_of_ms(n * 86400000) if isinstance(n, int) else None
                if day:
                    days[day] = count
            grouped = db.execute(f"SELECT COALESCE(i.city_id, i.place_id) AS p, COUNT(*) FROM items i WHERE {shown} "
                                 "AND p IS NOT NULL GROUP BY p").fetchall()
            inside = db.execute(f"SELECT i.place_id, COUNT(*) FROM items i WHERE {shown} AND i.city_id IS NOT NULL "
                                "AND i.place_id IS NOT NULL AND i.place_id <> i.city_id GROUP BY i.place_id").fetchall()
        except (sqlite3.Error, OverflowError) as e:
            raise Unreadable(library) from e
        finally:
            db.close()
        places = []
        if (grouped or inside) and os.path.exists(names):
            db = open_read_only(names)
            try:
                known = {}
                wanted = sorted({p for p, _ in [*grouped, *inside] if isinstance(p, int)})
                for i in range(0, len(wanted), 500):
                    some = wanted[i:i + 500]
                    known.update((r[0], r[1:]) for r in db.execute(
                        f"SELECT id, name, region, country FROM places WHERE id IN ({','.join('?' * len(some))})", some))
            except sqlite3.Error as e:
                raise Unreadable(names) from e
            finally:
                db.close()
            for rows, page in ((grouped, True), (inside, False)):
                for pid, count in rows:
                    if pid in known:
                        name, region, country = (str(v or "") for v in known[pid])
                        places.append({"id": pid, "name": name, "region": region, "country": country, "count": count,
                                       "page": page})
        return {"albums": albums, "places": places, "days": sorted(days.items())}


class Unreadable(Exception):
    """A file that's there and can't be read just now (being written, damaged): what was read from it
    before still stands. Says which file, nothing from inside it."""


def read_whole(path):
    """A JSON file's content, {} when there is none. Raises Unreadable, where read_json says None."""
    if not os.path.exists(path):
        return {}
    doc = read_json(path)
    if doc is None:
        raise Unreadable(path)
    return doc


def open_read_only(path):
    try:
        return sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error as e:
        raise Unreadable(path) from e


def day_of_ms(ms):
    """The day of a clock time kept as if it were UTC, or None."""
    try:
        return date(1970, 1, 1) + timedelta(days=ms // 86400000) if isinstance(ms, int) else None
    except OverflowError:
        return None


def file_stamp(path):
    """(mtime ns, size, inode) of a file, or None when it isn't there."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino


def still_there(f, offset, line):
    """Whether [line] still ends at [offset] in the open file [f]."""
    if offset < len(line):
        return False
    f.seek(offset - len(line))
    return f.read(len(line)) == line


def insta_db(home):
    """xrnins' database, ~/xrnins/data/xrnins.sqlite."""
    return os.path.join(home, "xrnins", "data", "xrnins.sqlite")


def insta_songs(home):
    """(songs, holds) from xrnins, the song-of-the-day bot, oldest day first. It's one person's list
    and isn't kept per user, so the API shows it to the server's owner only."""
    path = insta_db(home)
    if not os.path.exists(path):
        return [], []
    try:
        db = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return [], []
    try:
        db.row_factory = sqlite3.Row
        songs = [dict(r) for r in db.execute("SELECT id, title, artists, day, genre, added FROM songs ORDER BY day, id")]
        holds = [dict(r) for r in db.execute("SELECT id, title, artists, note, added FROM holds ORDER BY id")]
        return songs, holds
    except sqlite3.Error:
        return [], []
    finally:
        db.close()


class CalendarIndex:
    """Every event, parsed once and read again only when its file changes.

    A sweep stats some 8,000 files, so it runs in the background, every CAL_REFRESH_S (refresh), and
    a request only ever reads the last finished list. A sweep that finds nothing changed keeps the
    list and what between() worked out from it. `ready` stays False until the first sweep ends."""

    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.sweeping = threading.Lock()  # held by whichever thread is at it
        self.parsed = {}  # path -> (mtime, events)
        self.events = []
        self.calendars = {}  # folder -> {"name", "color"}
        self.memo = {}  # (first, last) -> what between() found; callers only read it
        self.ready = False
        self.version = 0  # goes up with each change to the list, so what's worked out from it can tell
        self.swept_at = 0
        self.checked = 0  # time.monotonic() of the last sweep

    def refresh(self):
        """A sweep, when the last is CAL_REFRESH_S old or none has finished yet."""
        if self.ready and time.monotonic() - self.checked < CAL_REFRESH_S:
            return False
        self.sweep()
        return True

    def freshen(self, age):
        """Starts a sweep on a thread of its own when the last is [age] seconds old and none is at it: a
        search takes the list there is, and the next one finds what has come in since."""
        if self.ready and time.monotonic() - self.checked < age or not self.sweeping.acquire(blocking=False):
            return

        def run():
            try:
                self._sweep()
            finally:
                self.sweeping.release()

        threading.Thread(target=run, daemon=True).start()

    def files(self):
        """({path: (mtime, its events)}, {folder: {"name", "color"}}) of the last finished sweep. A file
        that hasn't changed keeps the same pair, so whoever works something out from it can tell."""
        with self.lock:
            return self.parsed, self.calendars

    def sweep(self):
        with self.sweeping:
            self._sweep()

    def _sweep(self):
        parsed = {}
        calendars = {}
        events = []
        changed = False
        try:
            folders = [e for e in os.scandir(self.root) if e.is_dir() and not e.name.startswith(".")]
        except OSError:
            folders = []
        for folder in folders:
            props = read_json(os.path.join(folder.path, ".Radicale.props")) or {}
            calendars[folder.name] = {
                "name": str(props.get("D:displayname") or folder.name),
                "color": normal_color(props.get("ICAL:calendar-color")),
            }
            try:
                files = [e for e in os.scandir(folder.path) if e.name.endswith(".ics") and e.is_file()]
            except OSError:
                continue
            for entry in files:
                try:
                    st = entry.stat()
                except OSError:
                    continue
                hit = self.parsed.get(entry.path)
                if hit and hit[0] == st.st_mtime_ns:
                    parsed[entry.path] = hit
                else:
                    parsed[entry.path] = (st.st_mtime_ns, read_ics(entry.path, st.st_size, folder.name))
                    changed = True
                events += parsed[entry.path][1]
        # Every file found was one parsed before, unchanged: only a file gone or a calendar renamed
        # or recoloured is left to tell.
        changed = changed or len(parsed) != len(self.parsed) or calendars != self.calendars
        with self.lock:
            if changed or not self.ready:
                self.parsed, self.events, self.calendars = parsed, events, calendars
                self.memo = {}
                self.version += 1
            self.ready = True
            self.swept_at = time.time()
            self.checked = time.monotonic()

    def between(self, first, last):
        """Occurrences touching days first..last, soonest first, as plain dicts."""
        with self.lock:
            hit = self.memo.get((first, last))
            events, calendars = self.events, self.calendars
        if hit is not None:
            return hit
        found = []
        for ev in events:
            for lo, hi in ical.occurrences(ev, first, last):
                cal = calendars.get(ev["calendar"], {})
                found.append({
                    "start": lo,
                    "end": hi,
                    "allDay": ev["all_day"],
                    "uid": ev.get("uid", ""),
                    "title": ev["title"],
                    "calendar": cal.get("name", ev["calendar"]),
                    "color": cal.get("color"),
                    "location": ev.get("location", ""),
                    "description": ev.get("description", ""),
                })
        found.sort(key=lambda o: (o["start"], not o["allDay"], o["title"]))
        with self.lock:
            if len(self.memo) >= CAL_MEMO_SIZE:
                self.memo = {}
            self.memo[(first, last)] = found
        return found


def read_ics(path, size, calendar_id):
    if size > MAX_ICS:
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            events = ical.parse_ics(f.read())
    except OSError:
        return []
    for ev in events:
        ev["calendar"] = calendar_id
    return events


def normal_color(value):
    """#rrggbb from Radicale's #rrggbbaa; anything else isn't passed on to a page."""
    if isinstance(value, str) and len(value) in (7, 9) and value.startswith("#"):
        hexa = value[1:]
        if all(c in "0123456789abcdefABCDEF" for c in hexa):
            return value[:7]
    return None


def days_between(first, last):
    span = (last - first).days
    return [first + timedelta(days=i) for i in range(span + 1)]


def parse_day(text):
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None
