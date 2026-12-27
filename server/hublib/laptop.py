"""What the laptop says of itself: its privacy check, as a card on the Server page's Overview, and
its backups, whose problems stand with the server's.

home-server's laptop/laptop-privacy-check posts an event to /api/events whenever the set of its
checks that aren't as set changes, on its first run, and, unchanged, again every 20 hours: app
xrnlaptop, kind state.privacy, the number of those checks as the value, and in the detail the list
of them, each a check's id and a few words ("screen-lock", "after 1800 s"), with how many checks ran
and which were skipped. The card is the newest such event, bounded here, since anything with the
sync login can post one; None before the first. It says what the laptop last reported, `since` the
first of the unbroken run of events saying the same (a repost isn't a change), and `at` when it was
last heard. A card whose newest event is older than STALE_S is `stale`: the check itself has
stopped (its timer, the laptop off), and "As set" can't be taken at its word.

The backups run on the laptop, so only it knows when one fails, and it used to say so on its own
screen alone. home-server's laptop/laptop-backup-report posts what is wrong with them (kind
state.backups, in the detail a list of [name, words, since ms]) when that changes and every 20
hours; `problems` gives them the shape of the monitor's incidents, kind "laptop", with a title of
their own, so the pages show them and the phone app alerts on them. A laptop that has said nothing
of either kind for STALE_S is a problem itself: nothing is being backed up.
"""
import re
import time

APP, KIND = "xrnlaptop", "state.privacy"
BACKUPS = "state.backups"
QUIET = "quiet"
TITLES = {
    "backup": "No daily backup", "backup-check": "Backup damaged", "backup-plain": "Backup not encrypted",
    "backup-key": "Backup key missing", "key-bundle": "Key bundle is old", "files": "Copy of the files is old",
    "photos": "Copy of the photos is damaged", "photos-phone": "Phone's photos not backed up",
    "data": "Data looks wrong", "drill": "Restore drill failed", "offsite": "Proton copy is old", "offsite-check": "Proton copy failed its check",
}
CHECK = re.compile(r"[a-z][a-z0-9-]{0,39}")
MAX_ITEMS = 20
MAX_SAID = 120
MAX_COUNT = 10_000
STALE_S = 2 * 86400  # a day's post, and a day's grace for a laptop that was off


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < MAX_COUNT else 0


def since(log, user, at):
    """When the laptop began saying what its newest event, at [at], says: the first event after the
    newest one that said something else. The check writes the same findings the same way each time,
    so a repost's detail is the same text; a few indexed lookups, however long the run."""
    db = log.db(user)
    newest = db.execute("SELECT detail FROM events WHERE app = ? AND kind = ? AND at = ? ORDER BY id DESC LIMIT 1",
                        (APP, KIND, at)).fetchone()
    other = db.execute(
        "SELECT at FROM events WHERE app = ? AND kind = ? AND at < ? AND detail != ? ORDER BY at DESC LIMIT 1",
        (APP, KIND, at, newest[0] if newest else ""),
    ).fetchone()
    first = db.execute(
        "SELECT MIN(at) FROM events WHERE app = ? AND kind = ? AND at > ?",
        (APP, KIND, other[0] if other else -1),
    ).fetchone()
    return first[0] if first and first[0] is not None else at


def card(log, user, now=None):
    now = time.time() if now is None else now
    last = log.latest(user, APP, KIND)
    if not last:
        return None
    detail = last["detail"] if isinstance(last["detail"], dict) else {}
    items = detail.get("drift") if isinstance(detail.get("drift"), list) else []
    drift = [{"check": i[0], "said": i[1][:MAX_SAID]} for i in items
             if isinstance(i, list) and len(i) == 2 and isinstance(i[0], str) and CHECK.fullmatch(i[0])
             and isinstance(i[1], str)][:MAX_ITEMS]
    skipped = detail.get("skipped") if isinstance(detail.get("skipped"), list) else []
    return {
        "at": last["at"],
        "since": since(log, user, last["at"]),
        "drift": drift,
        "more": count(detail.get("more")),
        "checks": count(detail.get("checks")),
        "skipped": [s for s in skipped if isinstance(s, str) and CHECK.fullmatch(s)][:MAX_ITEMS],
        "stale": now - last["at"] / 1000 > STALE_S,
    }


def problems(log, user, now=None):
    """The laptop's backup problems as the monitor's incidents are listed, newest first."""
    now = time.time() if now is None else now
    last = log.latest(user, APP, BACKUPS)
    if not last:
        return []  # a laptop whose check doesn't say yet
    found = []

    def add(name, title, started, detail):
        found.append({"kind": "laptop", "target": name, "title": title, "started": started, "ended": None, "detail": detail})

    detail = last["detail"] if isinstance(last["detail"], dict) else {}
    listed = detail.get("problems") if isinstance(detail.get("problems"), list) else []
    for item in listed[:MAX_ITEMS]:
        if not (isinstance(item, list) and len(item) == 3 and isinstance(item[0], str) and CHECK.fullmatch(item[0])
                and isinstance(item[1], str) and type(item[2]) is int and 0 <= item[2] <= now * 1000 + 86400_000):
            continue
        if item[0] != QUIET and all(p["target"] != item[0] for p in found):
            add(item[0], TITLES.get(item[0], "Backup problem"), item[2] // 1000, item[1][:MAX_SAID])
    privacy = log.latest(user, APP, KIND)
    heard = max(last["at"], privacy["at"] if privacy else 0) / 1000
    if now - heard > STALE_S:
        add(QUIET, "Laptop has gone quiet", int(heard), f"{int((now - heard) // 86400)} days ago")
    return sorted(found, key=lambda p: -p["started"])
