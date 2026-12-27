"""xrnpi's recordings, kept here so a lost or new phone doesn't lose them.

The piano has no network permission at all, by design, so the hub's phone app does its talking, as it
does the keyboard's (keyboard.py, which also has the releases of both): it reads the recordings from
the piano and sends the new and changed ones here, and on a phone whose piano is new it puts back
what this server holds.

A recording is a small text of notes and times, no sound. It is kept packed (gzip) under the id its
file has on the phone, in the owner's hub.sqlite, which the backup copies. This server only stores the
text: it checks that it is one of xrnpi's, and its size, and reads nothing else in it.

One deleted on the phone is marked and kept GONE_DAYS more, then dropped (purge, from the daily prune).
"""
import base64
import binascii
import hashlib
import re
import time
import zlib

SCHEMA = """
CREATE TABLE IF NOT EXISTS piano_takes(
    id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, body BLOB NOT NULL, written INTEGER NOT NULL, gone INTEGER);
"""

APP = "xrnpi"
TAKE_ID = re.compile(r"[0-9]{15}")  # when it was made, in ms, as its file is named on the phone
FIRST_LINE = re.compile(rb"xrnpi [0-9]{1,3}\n")
MAX_TEXT = 4 * 1024 * 1024
MAX_TAKES = 5000
GONE_DAYS = 90


class BadTake(ValueError):
    pass


def unpack(body):
    """The text in a gzip body, or BadTake: never more than MAX_TEXT, whatever the body says it holds."""
    try:
        d = zlib.decompressobj(wbits=31)
        text = d.decompress(body, MAX_TEXT + 1)
    except zlib.error:
        raise BadTake("bad data") from None
    if len(text) > MAX_TEXT:
        raise BadTake("too long")
    if not d.eof or d.unused_data:
        raise BadTake("bad data")
    return text


def write(db, doc, now_ms=None):
    """One recording kept ({"id", "data": base64 of its gzipped text}) or marked deleted ({"id",
    "gone": true}). Returns {"id", "sha256"} of what is kept now, sha256 None for a deleted one."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if not isinstance(doc, dict):
        raise BadTake('body must be {"id", "data"} or {"id", "gone": true}')
    take, data = doc.get("id"), doc.get("data")
    if not isinstance(take, str) or not TAKE_ID.fullmatch(take):
        raise BadTake("bad id")
    if doc.get("gone") is True and data is None:
        with db:
            db.execute("UPDATE piano_takes SET gone = ?, written = ? WHERE id = ? AND gone IS NULL", (now_ms, now_ms, take))
        return {"id": take, "sha256": None}
    if not isinstance(data, str) or "gone" in doc:
        raise BadTake("bad data")
    try:
        body = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise BadTake("bad data") from None
    text = unpack(body)
    if not FIRST_LINE.match(text):
        raise BadTake("not a recording")
    sha = hashlib.sha256(text).hexdigest()
    with db:
        held = db.execute("SELECT COUNT(*) FROM piano_takes WHERE id != ?", (take,)).fetchone()[0]
        if held >= MAX_TAKES:
            raise BadTake("too many recordings")
        db.execute("INSERT OR REPLACE INTO piano_takes(id, sha256, body, written, gone) VALUES(?,?,?,?,NULL)",
                   (take, sha, body, now_ms))
    return {"id": take, "sha256": sha}


def listing(db):
    """Every recording kept, the oldest first; the deleted ones aren't named."""
    rows = db.execute("SELECT id, sha256 FROM piano_takes WHERE gone IS NULL ORDER BY id")
    return {"takes": [{"id": i, "sha256": sha} for i, sha in rows]}


def read(db, take):
    """One recording as it was sent, or None."""
    row = db.execute("SELECT sha256, body FROM piano_takes WHERE id = ? AND gone IS NULL", (take,)).fetchone()
    return {"id": take, "sha256": row[0], "data": base64.b64encode(row[1]).decode()} if row else None


def purge(db, now_ms=None):
    """Drops the recordings deleted more than GONE_DAYS ago. How many."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    with db:
        return db.execute("DELETE FROM piano_takes WHERE gone < ?", (now_ms - GONE_DAYS * 86_400_000,)).rowcount


def last_written(db):
    """When the phone last changed a recording here, in epoch seconds, or None."""
    row = db.execute("SELECT MAX(written) FROM piano_takes").fetchone()
    return row[0] / 1000 if row and row[0] else None
