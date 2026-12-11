"""xrnkey, the owner's keyboard, through the hub: its releases, and its personal words.

The keyboard has no network permission at all, by design, so the hub's phone app does its talking:
it fetches a new release here and hands it to Android's installer, and it carries the personal words
between the keyboard and this server, where the laptop's keyboard picks them up too.

Releases. xrnkey's release script (android/scripts/release.py in its repo) copies the APK and an
app.json naming it into <data>/update/xrnkey/, the way each sync service keeps its own releases in
its update/ folder. The phone app reads app.json, downloads the APK it names, checks the SHA-256 and
gives it to the installer, which only takes an APK signed like the keyboard already on the phone.
xrnfit, which has no server of its own either, keeps its releases the same way in <data>/update/xrnfit/
(its scripts/release.py) and fetches them itself: the release helpers below take the app's name.

Personal words. What the keyboard learned: words ("phở") and word pairs ("ăn phở", the word typed
before and the word), each with a count, one row per key in the owner's hub.sqlite. A word deleted on
any device stays as a tombstone (count NULL) for TOMBSTONE_DAYS, so the deletion reaches every other
device rather than being brought back by the next one that still has it. Every write takes the next number in `seq`,
and a device asks for what changed since the number it last saw.

A device sends what changed on it since its last sync, with that number (`base`):

- a row nobody else has written since then takes the device's value as it is, so a count can go
  down as well as up (the phone's counts fade once a month) and a word can go;
- a row another device wrote meanwhile is merged: of two counts the larger stays, and between a
  count and a deletion the later one wins;
- a device's first sync sends `at` 0, which never beats a deletion: a phone that lost its words, or
  a hub app installed again, adds what it has without reviving what was deleted elsewhere.

A tombstone goes after TOMBSTONE_DAYS (purge, from the daily prune), so a deleted word doesn't stay
in plain text for good. A device whose cursor is from before that is answered WordsPurged (410) and
syncs as if for the first time: a word deleted elsewhere that long ago, which it still has, comes
back.

The words are kept like the health records beside them: behind the sync login, in the file the
backup copies, readable by whoever holds the server. Only counts of words and pairs are ever sent,
never sentences.
"""
import json
import math
import os
import re
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS keyboard_words(
    key TEXT PRIMARY KEY, count REAL, at INTEGER NOT NULL, seq INTEGER NOT NULL, written INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS keyboard_words_seq ON keyboard_words(seq);
CREATE TABLE IF NOT EXISTS keyboard_deleted(written INTEGER NOT NULL, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS keyboard_meta(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
"""

APP = "xrnkey"
MAX_RELEASE_JSON = 16 * 1024
MAX_APK_BYTES = 200 * 1024 * 1024
APK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.apk")
VERSION = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}")
SHA256 = re.compile(r"[0-9a-f]{64}")

MAX_CHANGES = 5000  # a push: well inside the server's body limit at the longest keys
PAGE = 5000
MAX_PAGE = 20000
MAX_COUNT = 1e9  # the keyboard's own limit (core/learn.cpp)
MAX_TOKEN = 64  # bytes, as the keyboard learns them
MAX_AT = 2**53
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MARKS = ("<s>", "<p>", "<num>")  # a sentence's start, a pause and a number, which stand before a word

# A push may delete at most this many live words, or this share of those held, whichever is more,
# counting what other pushes deleted in the last MASS_WINDOW_MS: the clients send a round in parts.
MASS_WORDS = 20
MASS_SHARE = 0.25
MASS_WINDOW_MS = 3600 * 1000
TOMBSTONE_DAYS = 90  # a deleted word is kept this long, for devices that have been away, then goes

WRITE_LOCK = threading.Lock()  # one writer at a time, so each takes the next seq


class BadWords(ValueError):
    pass


class WordsPurged(Exception):
    """A device's cursor from before the newest purge: it may have missed a deletion that's gone."""

    def __init__(self, purged):
        super().__init__("words purged")
        self.purged = purged


class TooManyDeletions(Exception):
    """A push that would delete more of the words than one round may (MASS_WORDS, MASS_SHARE)."""

    def __init__(self, deleting, held, limit):
        super().__init__("too many deletions")
        self.deleting, self.held, self.limit = deleting, held, limit


# ---- releases ----------------------------------------------------------------------------------


def release_folder(data, app=APP):
    """Where [app]'s release script puts its APK and app.json: xrnkey's unless another is named."""
    return os.path.join(data, "update", app)


def clean_release(doc):
    """app.json as the release script writes it, with only what the phone needs; None if it's not one."""
    if not isinstance(doc, dict):
        return None
    code, name, apk, size, sha = (doc.get(k) for k in ("versionCode", "versionName", "apk", "size", "sha256"))
    if isinstance(code, bool) or not isinstance(code, int) or not 0 < code < 2**31:
        return None
    if not isinstance(name, str) or not VERSION.fullmatch(name):
        return None
    if not isinstance(apk, str) or not APK_NAME.fullmatch(apk):
        return None
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_APK_BYTES:
        return None
    if not isinstance(sha, str) or not SHA256.fullmatch(sha):
        return None
    return {"versionCode": code, "versionName": name, "apk": apk, "size": size, "sha256": sha}


def release(data, app=APP):
    """The newest release [app]'s script published, or None when there is none (or it doesn't read)."""
    path = os.path.join(release_folder(data, app), "app.json")
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_RELEASE_JSON + 1)
    except OSError:
        return None
    if len(raw) > MAX_RELEASE_JSON:
        return None
    try:
        return clean_release(json.loads(raw))
    except ValueError:
        return None


def apk_path(data, name, app=APP):
    """Where a published APK of [app] is, or None. Only a plain file name, so no path leaves the folder."""
    if not APK_NAME.fullmatch(name or ""):
        return None
    path = os.path.join(release_folder(data, app), name)
    return path if os.path.isfile(path) else None


# ---- personal words ----------------------------------------------------------------------------


def learnable(token, first=False):
    """A token the keyboard learns (core/learn.cpp): a word, not a number, pause or unknown. A
    pair's first token may also be one of MARKS."""
    if first and token in MARKS:
        return True
    return bool(token) and not token.startswith("<") and len(token.encode("utf-8")) <= MAX_TOKEN


def clean_key(key):
    if not isinstance(key, str) or CONTROL.search(key) or key.startswith("#"):
        raise BadWords("bad key")
    parts = key.split(" ")
    if len(parts) == 1 and learnable(parts[0]):
        return key
    if len(parts) == 2 and learnable(parts[0], first=True) and learnable(parts[1]):
        return key
    raise BadWords("bad key")


def clean_count(count):
    if count is None:
        return None
    if isinstance(count, bool) or not isinstance(count, (int, float)) or not math.isfinite(count):
        raise BadWords("bad count")
    if not 0 < count <= MAX_COUNT:
        raise BadWords("bad count")
    return float(count)


def clean_push(doc, now_ms):
    """(base, [(key, count or None, at)], clear_all) from a POST body. Raises BadWords: one bad
    change refuses the whole push, so a device never has to work out which part landed. A time in
    the future is taken as now: a phone whose clock ran ahead must not win every merge after it."""
    if not isinstance(doc, dict):
        raise BadWords('body must be {"base", "changes": [[key, count, at], ...]}')
    base, changes, clear_all = doc.get("base"), doc.get("changes"), doc.get("clearAll", False)
    if isinstance(base, bool) or not isinstance(base, int) or base < 0:
        raise BadWords("bad base")
    if not isinstance(clear_all, bool):
        raise BadWords("clearAll is true or false")
    if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_CHANGES:
        raise BadWords(f"changes must be a list of 1 to {MAX_CHANGES}")
    out = {}
    for change in changes:
        if not isinstance(change, list) or len(change) != 3:
            raise BadWords("a change is [key, count, at]")
        key, count, at = change
        if isinstance(at, bool) or not isinstance(at, int) or not 0 <= at < MAX_AT:
            raise BadWords("bad time")
        out[clean_key(key)] = (clean_count(count), min(at, now_ms))
    return base, [(k, c, at) for k, (c, at) in out.items()], clear_all


def merged(stored, count, at, base):
    """What a row becomes when a device that last saw `base` sends (count, at): (count, at)."""
    if stored is None:
        return count, at
    old_count, old_at, old_seq = stored
    if old_seq <= base:  # the device saw this row, and changed it since
        return count, at
    if count is not None and old_count is not None:  # both counted meanwhile: the larger
        return max(count, old_count), max(at, old_at)
    if count is None and old_count is None:
        return None, max(at, old_at)
    # A count against a deletion: the later wins, and a tie keeps the word.
    if at > old_at or (at == old_at and count is not None):
        return count, at
    return old_count, old_at


def purged_seq(db):
    """The newest seq a purge removed, 0 before any: a cursor below it may have missed a deletion."""
    row = db.execute("SELECT value FROM keyboard_meta WHERE key = 'purged'").fetchone()
    return row[0] if row else 0


def newest_seq(db):
    # Never below what was purged: had the newest row been a purged tombstone, the next write would
    # take a number a device had already read past.
    top = db.execute("SELECT COALESCE(MAX(seq), 0) FROM keyboard_words").fetchone()[0]
    return max(top, purged_seq(db))


def check_cursor(db, cursor):
    """Raises WordsPurged for a cursor (a pull's since, a push's base) from before the last purge.
    0, a first sync, is always fine: it reads everything there is."""
    purged = purged_seq(db)
    if 0 < cursor < purged:
        raise WordsPurged(purged)


def push(db, doc, now_ms=None):
    """Applies a device's changes in one transaction. Returns {"from": the newest seq before them,
    "seq": the newest after}: when `from` is the device's base, nobody else wrote in between, and it
    needn't read its own changes back. Raises BadWords, or TooManyDeletions with nothing applied.

    A device whose word file came back empty (a power cut just after a save) sends a deletion for
    every word it had, and the merge above lets them all through: the words went on the server and
    on every other device at their next sync. So a push that would delete more than MASS_WORDS live
    words and more than MASS_SHARE of them is refused whole, unless it says `"clearAll": true`, what
    a device sends for Clear all or once its owner has said to delete them everywhere."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    base, changes, clear_all = clean_push(doc, now_ms)
    with WRITE_LOCK, db:
        check_cursor(db, base)
        before = seq = newest_seq(db)
        writes, deleting = [], 0
        for key, count, at in changes:
            stored = db.execute("SELECT count, at, seq FROM keyboard_words WHERE key = ?", (key,)).fetchone()
            new_count, new_at = merged(stored, count, at, base)
            if stored is not None and (new_count, new_at) == (stored[0], stored[1]):
                continue  # nothing changes: no new seq, so no device reads it back for nothing
            if new_count is None and stored is not None and stored[0] is not None:
                deleting += 1
            writes.append((key, new_count, new_at))
        if deleting and not clear_all:
            db.execute("DELETE FROM keyboard_deleted WHERE written <= ?", (now_ms - MASS_WINDOW_MS,))
            recent = db.execute("SELECT COALESCE(SUM(n), 0) FROM keyboard_deleted").fetchone()[0]
            had = held(db) + recent
            limit = max(MASS_WORDS, int(had * MASS_SHARE))
            if deleting + recent > limit:
                raise TooManyDeletions(deleting + recent, had, limit)
            db.execute("INSERT INTO keyboard_deleted(written, n) VALUES(?,?)", (now_ms, deleting))
        for key, new_count, new_at in writes:
            seq += 1
            db.execute(
                "INSERT OR REPLACE INTO keyboard_words(key, count, at, seq, written) VALUES(?,?,?,?,?)",
                (key, new_count, new_at, seq, now_ms),
            )
    return {"from": before, "seq": seq}


def pull(db, since, limit=PAGE):
    """What changed after `since`, oldest first, at most `limit` rows: {"seq": the newest there is,
    "next": the seq to ask from next, "more": whether there is more, "words": [[key, count, at]]}.
    A deleted word's count is null. Raises WordsPurged for a `since` from before the last purge."""
    check_cursor(db, since)
    rows = db.execute(
        "SELECT key, count, at, seq FROM keyboard_words WHERE seq > ? ORDER BY seq LIMIT ?", (since, limit + 1),
    ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "seq": newest_seq(db),
        "next": rows[-1][3] if rows else since,
        "more": more,
        "words": [[k, c, at] for k, c, at, _ in rows],
    }


def purge(db, now_ms=None):
    """Drops the tombstones written more than TOMBSTONE_DAYS ago, so a deleted word (a name, a code
    word, all of a Clear all) doesn't stay here and in every backup for good, and remembers the
    newest seq it dropped. How many it dropped.

    The rows still there from before that seq take new numbers above the newest, in their order,
    as they are: a first sync reads a page at a time, asking from the last seq of the page before,
    and with a row below the mark that ask looked like a cursor from before the purge (410), the
    retry too, so sync stopped for good. A device that had read them reads them once more."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    cut = now_ms - TOMBSTONE_DAYS * 86_400_000
    with WRITE_LOCK, db:
        top = db.execute(
            "SELECT MAX(seq) FROM keyboard_words WHERE count IS NULL AND written < ?", (cut,)).fetchone()[0]
        if top is None:
            return 0
        gone = db.execute("DELETE FROM keyboard_words WHERE count IS NULL AND written < ?", (cut,)).rowcount
        seq = newest_seq(db)
        below = [k for k, in db.execute("SELECT key FROM keyboard_words WHERE seq <= ? ORDER BY seq", (top,))]
        for key in below:
            seq += 1
            db.execute("UPDATE keyboard_words SET seq = ? WHERE key = ?", (seq, key))
        db.execute("INSERT OR REPLACE INTO keyboard_meta(key, value) VALUES('purged', ?)",
                   (max(top, purged_seq(db)),))
    return gone


def last_written(db):
    """When a device last changed a word here, in epoch seconds, or None."""
    row = db.execute("SELECT MAX(written) FROM keyboard_words").fetchone()
    return row[0] / 1000 if row and row[0] else None


def held(db):
    """How many words and pairs are kept (deletions not counted)."""
    return db.execute("SELECT COUNT(*) FROM keyboard_words WHERE count IS NOT NULL").fetchone()[0]
