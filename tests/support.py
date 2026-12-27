"""A made-up home folder laid out as the home server's is, for the tests. All the data is invented."""
import json
import os
import sqlite3
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))

USER = "tester"
ICS_HEAD = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
ICS_TAIL = "END:VCALENDAR\r\n"


def ms(*when):
    return int(datetime(*when).timestamp() * 1000)


def ics(*lines):
    return ICS_HEAD + "BEGIN:VEVENT\r\n" + "\r\n".join(lines) + "\r\nEND:VEVENT\r\n" + ICS_TAIL


def write_json(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f)


def habit(uuid, name, **over):
    data = {
        "name": name, "archived": False, "position": 0, "type": 0, "targetType": 0, "targetValue": 0,
        "unit": "", "freqNum": 1, "freqDen": 1, "color": 1, "description": "", "question": "", "reminder": None,
    }
    data.update(over)
    return uuid, data


def make_loops(home, habits, entries, day_start=3, user=USER):
    """xrnloop's database for [user]."""
    folder = os.path.join(home, "xrnloop-sync", "data", "users", user)
    os.makedirs(folder, exist_ok=True)
    db = sqlite3.connect(os.path.join(folder, "loop.sqlite"))
    db.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
        CREATE TABLE habits(uuid TEXT PRIMARY KEY, data TEXT NOT NULL, mtime INTEGER NOT NULL,
                            deleted INTEGER NOT NULL DEFAULT 0, seq INTEGER NOT NULL);
        CREATE TABLE entries(habit TEXT NOT NULL, date TEXT NOT NULL, value INTEGER NOT NULL,
                             notes TEXT NOT NULL DEFAULT '', mtime INTEGER NOT NULL, seq INTEGER NOT NULL DEFAULT 0,
                             PRIMARY KEY(habit, date));
    """)
    db.execute("INSERT INTO meta VALUES('day_start_hour', ?)", (day_start,))
    for uuid, data in habits:
        db.execute("INSERT INTO habits VALUES(?,?,?,?,?)", (uuid, json.dumps(data), 1, 0, 1))
    for uuid, day, value in entries:
        db.execute("INSERT INTO entries(habit, date, value, mtime) VALUES(?,?,?,?)",
                   (uuid, day, value, ms(*map(int, day.split("-")), 12)))
    db.commit()
    db.close()


def make_rule(home, data, events=(), user=USER):
    folder = os.path.join(home, "xrnrule-sync", "data", "users", user)
    write_json(os.path.join(folder, "state.json"), {"version": 1, "updated": "", "by": "", "data": data})
    with open(os.path.join(folder, "events.jsonl"), "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")


def make_wallet(home, data, user=USER):
    write_json(os.path.join(home, "xrnwal-sync", "data", "users", user, "state.json"),
               {"version": 1, "updated": "", "by": "", "data": data})


# ---- a version-4 wallet ---------------------------------------------------------------------------
# xrnwal's copy version 4 (its docs/next.md): split and shared bills, people, holdings with lots,
# valuations and prices, subscriptions and tax labels. Every name and figure is made up. Rows made
# since version 4 have ids as xrnwal now gives them: (ms since 2026-01-01T00:00Z) * 128 + 0..127.
ID_EPOCH_MS = 1767225600000


def new_id(*when, k=0):
    return (ms(*when) - ID_EPOCH_MS) * 128 + k


def epoch_day(y, m, d):
    from datetime import date

    return (date(y, m, d) - date(1970, 1, 1)).days


V4_NOW = datetime(2026, 11, 20, 15, 0)
SAM, KIM = new_id(2026, 10, 1, 9), new_id(2026, 10, 1, 9, k=1)
WORK, DONATIONS = new_id(2026, 7, 1, 9), new_id(2026, 7, 1, 9, k=1)
EVERYDAY, CARD, TRAVEL = 1, 2, 3
GROCERIES, HOUSEHOLD, EATING_OUT, TRANSPORT, FUN, SUBSCRIPTIONS, RENT, SALARY = 2, 3, 4, 5, 6, 7, 8, 20
SHOP, DINNER, CINEMA, SETTLE, TAXI, BUY = (new_id(2026, 11, 3, 12), new_id(2026, 11, 8, 19), new_id(2026, 11, 10, 20),
                                         new_id(2026, 11, 15, 10), new_id(2026, 11, 5, 18), new_id(2026, 10, 20, 9))
VAS, BTC, SUPER, FLAT, CAR, WATCH = (new_id(2026, 10, 20, 9, k=i + 1) for i in range(6))
STREAMLY, CLOUD, GYM = (new_id(2026, 11, 1, 9, k=i) for i in range(3))


def wallet_v4():
    """A made-up version-4 wallet around 2026-11-20 (V4_NOW), base currency AUD with one US dollar
    account: what Today, Review and the money API are tested on."""
    bills = []

    def bill(when, kind, cents, account, category=None, note="", bid=None, **over):
        bills.append({"id": bid or len(bills) + 1, "ledgerId": 1, "type": kind, "categoryId": category, "accountId": account,
                      "amountCents": cents, "currency": "AUD", "rate": 1.0, "atMillis": ms(*when),
                      "offsetSeconds": int(datetime(*when).astimezone().utcoffset().total_seconds()),
                      "inBudget": True, "note": note, **over})

    for y, m in ((2025, 11), (2026, 7), (2026, 9), (2026, 10), (2026, 11)):
        bill((y, m, 1, 8), 1, 380000 if y == 2025 else 400000, EVERYDAY, SALARY, "Pay")
    for y, m, cents in ((2025, 11, 1499), (2026, 9, 1499), (2026, 10, 1599), (2026, 11, 1599)):
        bill((y, m, 12, 7), 0, cents, CARD, SUBSCRIPTIONS, "Streamly")
    for m in (10, 11):
        bill((2026, m, 1, 9), 0, 180000, EVERYDAY, RENT, "Rent", inBudget=False, recurringId=1)
    bill((2025, 11, 6, 12), 0, 9000, EVERYDAY, GROCERIES, "Groceries")
    bill((2025, 11, 20, 20), 0, 1000, EVERYDAY, FUN, "Arcade")
    bill((2026, 3, 2, 9), 0, 9900, CARD, SUBSCRIPTIONS, "Cloud storage")
    bill((2026, 7, 15, 12), 0, 6000, EVERYDAY, GROCERIES, "Groceries")
    bill((2026, 9, 10, 12), 0, 7000, EVERYDAY, GROCERIES, "Groceries")
    bill((2026, 10, 4, 12), 0, 8000, EVERYDAY, GROCERIES, "Groceries")
    bill((2026, 10, 9, 8), 0, 5000, EVERYDAY, TRANSPORT, "Train pass", taxId=WORK)
    bill((2026, 10, 15, 21), 0, 3000, EVERYDAY, FUN, "Arcade")
    bill((2026, 10, 22, 19), 0, 6000, EVERYDAY, EATING_OUT, "Noodle bar")
    bill((2026, 10, 20, 9), 2, 100000, EVERYDAY, None, "VAS", bid=BUY)
    # November: split, shared, paid by someone else, settled, and one in US dollars.
    bill((2026, 11, 3, 12), 0, 10000, EVERYDAY, GROCERIES, "Supermarket", bid=SHOP)
    bill((2026, 11, 5, 18), 0, 2000, TRAVEL, TRANSPORT, "Taxi", bid=TAXI, currency="USD", rate=1.5, taxId=WORK)
    bill((2026, 11, 8, 19), 0, 9000, CARD, EATING_OUT, "Dinner", bid=DINNER)
    bill((2026, 11, 10, 20), 0, 2400, SAM, FUN, "Cinema", bid=CINEMA)
    bill((2026, 11, 15, 10), 2, 3000, SAM, None, "Settle up", bid=SETTLE, toAccountId=EVERYDAY)
    bill((2026, 11, 19, 12), 0, 4500, EVERYDAY, GROCERIES, "Groceries", bid=new_id(2026, 11, 19, 12))
    holdings = [
        {"id": VAS, "name": "Index fund", "kind": 0, "symbol": "VAS.AX", "currency": "AUD"},
        {"id": BTC, "name": "Coins", "kind": 1, "symbol": "BTC", "currency": "USD"},
        {"id": SUPER, "name": "Super", "kind": 2, "symbol": "", "currency": "AUD"},
        {"id": FLAT, "name": "Flat", "kind": 3, "symbol": "", "currency": "AUD"},
        {"id": CAR, "name": "Car", "kind": 4, "symbol": "", "currency": "AUD"},
        {"id": WATCH, "name": "Watch", "kind": 5, "symbol": "", "currency": "AUD", "includeInTotal": False},
    ]
    for i, h in enumerate(holdings):
        h.update({"includeInTotal": h.get("includeInTotal", True), "archived": False, "sort": i, "note": ""})
    return {
        "settings": json.dumps({"baseCurrency": "AUD", "startDay": 1, "includeFuture": True, "budgetEnabled": True,
                                "fyStartMonth": 7, "ratesAuto": True}),
        "ledgers": [{"id": 1, "name": "Daily"}],
        "accounts": [
            {"id": EVERYDAY, "name": "Everyday", "kind": 0, "currency": "AUD", "openingCents": 300000},
            {"id": CARD, "name": "Card", "kind": 1, "currency": "AUD", "openingCents": 0},
            {"id": TRAVEL, "name": "Travel", "kind": 0, "currency": "USD", "openingCents": 20000},
            {"id": SAM, "name": "Sam", "kind": 2, "currency": "AUD", "openingCents": 0},
            {"id": KIM, "name": "Kim", "kind": 2, "currency": "AUD", "openingCents": 0},
        ],
        "categories": [{"id": i, "name": n, "type": t, "parentId": p, "taxId": tax} for i, n, t, p, tax in (
            (1, "Food", 0, None, None), (GROCERIES, "Groceries", 0, 1, None), (HOUSEHOLD, "Household", 0, None, None),
            (EATING_OUT, "Eating out", 0, 1, None), (TRANSPORT, "Transport", 0, None, WORK), (FUN, "Fun", 0, None, None),
            (SUBSCRIPTIONS, "Subscriptions", 0, None, None), (RENT, "Rent", 0, None, None), (SALARY, "Salary", 1, None, None))],
        "budgets": [{"id": 1, "categoryId": None, "amountCents": 150000}],
        "rates": [{"code": "USD", "rate": 1.5}],
        "recurring": [{"id": 1, "ledgerId": 1, "type": 0, "categoryId": RENT, "accountId": EVERYDAY, "amountCents": 180000,
                       "currency": "AUD", "note": "Rent", "startEpochDay": epoch_day(2026, 10, 1), "repeatKind": "MONTHLY",
                       "repeatValue": 1}],
        "bills": bills,
        "billParts": [{"billId": SHOP, "categoryId": GROCERIES, "amountCents": 7000, "note": ""},
                      {"billId": SHOP, "categoryId": HOUSEHOLD, "amountCents": 3000, "note": "Soap"}],
        "billShares": [{"billId": DINNER, "accountId": SAM, "amountCents": 3000},
                       {"billId": DINNER, "accountId": KIM, "amountCents": 3000},
                       {"billId": TAXI, "accountId": KIM, "amountCents": 400}],
        "holdings": holdings,
        "lots": [
            {"id": new_id(2026, 10, 20, 9, k=10), "holdingId": VAS, "epochDay": epoch_day(2026, 10, 20), "units": "10", "cents": 100000, "billId": BUY},
            {"id": new_id(2026, 11, 12, 9), "holdingId": VAS, "epochDay": epoch_day(2026, 11, 12), "units": "2", "cents": 20500, "billId": None},
            {"id": new_id(2026, 11, 18, 9), "holdingId": VAS, "epochDay": epoch_day(2026, 11, 18), "units": "-1", "cents": -10400, "billId": None},
            {"id": new_id(2026, 9, 1, 9), "holdingId": BTC, "epochDay": epoch_day(2026, 9, 1), "units": "0.01", "cents": 60000, "billId": None},
        ],
        "valuations": [{"holdingId": h, "epochDay": epoch_day(*d), "valueCents": c} for h, d, c in (
            (SUPER, (2026, 7, 1), 2500000), (SUPER, (2026, 10, 31), 2600000), (SUPER, (2026, 11, 15), 2650000),
            (FLAT, (2026, 1, 1), 50000000), (CAR, (2026, 6, 1), 1200000), (CAR, (2026, 11, 1), 1100000),
            (WATCH, (2026, 3, 1), 50000))],
        "prices": [{"symbol": sym, "epochDay": epoch_day(*d), "price": p, "currency": cur} for sym, d, p, cur in (
            ("VAS.AX", (2026, 10, 20), 100.0, "AUD"), ("VAS.AX", (2026, 10, 31), 98.5, "AUD"),
            ("VAS.AX", (2026, 11, 14), 103.2, "AUD"), ("VAS.AX", (2026, 11, 19), 104.0, "AUD"),
            ("BTC", (2026, 10, 31), 70000.0, "USD"), ("BTC", (2026, 11, 19), 80000.0, "USD"))],
        "subscriptions": [
            {"id": STREAMLY, "key": "streamly", "name": "Streamly", "categoryId": SUBSCRIPTIONS, "cadence": "MONTHLY", "status": 0, "recurringId": None},
            {"id": CLOUD, "key": "cloud storage", "name": "Cloud storage", "categoryId": SUBSCRIPTIONS, "cadence": "YEARLY", "status": 0, "recurringId": None},
            {"id": GYM, "key": "arcade", "name": "Arcade", "categoryId": FUN, "cadence": "MONTHLY", "status": 1, "recurringId": None},
        ],
        "taxKinds": [{"id": WORK, "name": "Work", "sort": 0}, {"id": DONATIONS, "name": "Donations", "sort": 1}],
        "views": [],
    }


def make_home(home, items, user=USER):
    write_json(os.path.join(home, "xrnhome-sync", "data", "users", user, "state.json"),
               {"version": 1, "updated": "", "by": "", "data": {"items": items}})


def make_cards(home, decks=(), days=(), user=USER, under="xrnlrn-sync", runs=()):
    """xrnlrn's two tables that the hub reads, as its server makes them: decks (id, name, day, cards, new,
    learning, due) and days (day, answered, new, again, ms, dueLeft, newLeft, done). [under] is its server's
    folder, xrncards-sync before 2026-12-16. runs (day since 1970, deleted ms or None) are its practice rounds."""
    path = os.path.join(home, under, "data", "users", user, "cards.sqlite")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE days(day TEXT PRIMARY KEY, answered INTEGER NOT NULL, new INTEGER NOT NULL,
            again INTEGER NOT NULL, ms INTEGER NOT NULL, dueLeft INTEGER NOT NULL, newLeft INTEGER NOT NULL,
            done INTEGER NOT NULL);
        CREATE TABLE decks_today(deck TEXT PRIMARY KEY, name TEXT NOT NULL, day TEXT NOT NULL,
            cards INTEGER NOT NULL, new INTEGER NOT NULL, learning INTEGER NOT NULL, due INTEGER NOT NULL);
        CREATE TABLE records(kind TEXT NOT NULL, id TEXT NOT NULL, deleted INTEGER, gone INTEGER,
            purged INTEGER NOT NULL DEFAULT 0, body TEXT NOT NULL);""")
    db.executemany("INSERT INTO records(kind, id, deleted, body) VALUES('run', ?, ?, ?)", [
        (str(i), deleted, json.dumps({"course": ["kana", 1, 1], "day": [day, 1, 1]})) for i, (day, deleted) in enumerate(runs)])
    db.executemany("INSERT INTO decks_today VALUES(?,?,?,?,?,?,?)", decks)
    db.executemany("INSERT INTO days VALUES(?,?,?,?,?,?,?,?)", days)
    db.commit()
    db.close()
    return path


def make_insta(home, songs, holds=()):
    """xrnins' database as its server makes it: songs (title, artists, day, genre, added ms or None)
    and holds (title, artists, note)."""
    folder = os.path.join(home, "xrnins", "data")
    os.makedirs(folder, exist_ok=True)
    db = sqlite3.connect(os.path.join(folder, "xrnins.sqlite"))
    db.executescript("""
        CREATE TABLE songs(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, artists TEXT NOT NULL,
            day INTEGER NOT NULL, genre TEXT NOT NULL, added INTEGER, updated INTEGER NOT NULL);
        CREATE TABLE holds(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, artists TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '', added INTEGER, updated INTEGER NOT NULL);
    """)
    db.executemany("INSERT INTO songs(title, artists, day, genre, added, updated) VALUES(?,?,?,?,?,1)", songs)
    db.executemany("INSERT INTO holds(title, artists, note, added, updated) VALUES(?,?,?,NULL,1)", holds)
    db.commit()
    db.close()


def make_calendar(home, name, files, display=None, color="#1c6fd8ff", user=USER):
    folder = os.path.join(home, "radicale", "collections", "collection-root", user, name)
    os.makedirs(folder, exist_ok=True)
    write_json(os.path.join(folder, ".Radicale.props"),
               {"D:displayname": display or name, "ICAL:calendar-color": color, "tag": "VCALENDAR"})
    for i, text in enumerate(files):
        with open(os.path.join(folder, f"{i}.ics"), "w", encoding="utf-8") as f:
            f.write(text)


def make_marks(home, nodes=None, devices=None, user=USER):
    """What xrnmark-sync keeps: [nodes] as {id: (parent, title, url, or None for a folder[, added ms])}, and
    [devices] as {id: (name, updated ms, [(title, url)])}."""
    folder = os.path.join(home, "xrnmark-sync", "data", "users", user)
    if nodes is not None:
        tree = {}
        for i, (nid, (parent, title, url, *added)) in enumerate(nodes.items()):
            tree[nid] = {"kind": "bookmark" if url is not None else "folder", "parent": parent, "pos": f"a{i}", "title": title}
            if url is not None:
                tree[nid]["url"] = url
            if added:
                tree[nid]["ct"] = added[0]
        write_json(os.path.join(folder, "bookmarks.json"), {
            "version": 1, "updated": "", "by": "", "tag": "", "data": {"schema": 1, "nodes": tree, "tombstones": {}}})
    if devices is not None:
        write_json(os.path.join(folder, "tabs.json"), {"version": 1, "devices": {
            did: {"name": name, "updated": at, "tabs": [{"title": t, "url": u} for t, u in tabs]}
            for did, (name, at, tabs) in devices.items()}})


def make_photos(home, items, albums=(), places=(), user=USER):
    """xrnimg's library as far as the hub reads it: [items] dicts over its columns, [albums] as (id, title,
    description, [item ids][, deleted]), [places] as (id, name, region, country)."""
    path = os.path.join(home, "xrnimg-sync", "data", "users", user, "photos.sqlite")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE items(id TEXT PRIMARY KEY, kind TEXT NOT NULL, taken_utc INTEGER, tz_min INTEGER,
            edit_utc INTEGER, edit_tz INTEGER, archived INTEGER NOT NULL DEFAULT 0, trashed_at INTEGER,
            created INTEGER NOT NULL, place_id INTEGER, city_id INTEGER);
        CREATE TABLE albums(id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            created INTEGER NOT NULL, updated INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE album_items(album_id TEXT NOT NULL, item_id TEXT NOT NULL, member INTEGER NOT NULL,
            PRIMARY KEY(album_id, item_id));
    """)
    for it in items:
        row = {"kind": "photo", "created": 1, **it}
        db.execute(f"INSERT INTO items({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
    for aid, title, about, members, *deleted in albums:
        db.execute("INSERT INTO albums VALUES(?,?,?,1,1,?)", (aid, title, about, int(bool(deleted and deleted[0]))))
        db.executemany("INSERT INTO album_items VALUES(?,?,1)", [(aid, m) for m in members])
    db.commit()
    db.close()
    if places:
        db = sqlite3.connect(os.path.join(home, "xrnimg-sync", "data", "places.sqlite"))
        db.execute("CREATE TABLE places(id INTEGER PRIMARY KEY, name TEXT, region TEXT, country TEXT)")
        db.executemany("INSERT INTO places VALUES(?,?,?,?)", places)
        db.commit()
        db.close()


class FakePhone:
    """A made-up phone: the /proc, /sys, runit and log trees the monitor reads, in a temp folder,
    with everything Android lets an app see and invented numbers in it."""

    def __init__(self, root):
        self.root = root
        self.prefix = os.path.join(root, "usr")
        self.proc = os.path.join(root, "proc")
        self.sys = os.path.join(root, "sys")
        self.home = os.path.join(root, "home")
        self.commands = {}  # program name -> (exit code, output)
        self.api = {}  # local API path -> text
        self.ran = []
        for folder in (self.proc, self.sys, self.home):
            os.makedirs(folder, exist_ok=True)
        self.put(os.path.join(self.proc, "meminfo"),
                 "MemTotal:  8000000 kB\nMemFree: 100000 kB\nMemAvailable: 3000000 kB\nSwapTotal: 1000 kB\nSwapFree: 400 kB\n")

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def zone(self, index, kind, milli):
        folder = os.path.join(self.sys, "class", "thermal", f"thermal_zone{index}")
        self.put(os.path.join(folder, "type"), kind + "\n")
        self.put(os.path.join(folder, "temp"), f"{milli}\n")

    def core(self, index, now_khz, max_khz):
        folder = os.path.join(self.sys, "devices", "system", "cpu", f"cpu{index}", "cpufreq")
        self.put(os.path.join(folder, "scaling_cur_freq"), f"{now_khz}\n")
        self.put(os.path.join(folder, "cpuinfo_max_freq"), f"{max_khz}\n")

    def service(self, runit, pid, state="run", since=None):
        folder = os.path.join(self.prefix, "var", "service", runit, "supervise")
        self.put(os.path.join(folder, "stat"), state + "\n")
        self.put(os.path.join(folder, "pid"), f"{pid}\n" if pid else "")
        if since:
            os.utime(os.path.join(folder, "pid"), (since, since))

    def process(self, pid, ticks=100, rss_pages=1000, rchar=5000, wchar=2000, disk=4096, name="python (3.14)",
                parent=0, argv=None):
        tail = ["S", str(parent)] + ["0"] * 9 + [str(ticks), "0"] + ["0"] * 4 + ["5"] + ["0"] * 3 + [str(rss_pages)] + ["0"] * 20
        self.put(os.path.join(self.proc, str(pid), "stat"), f"{pid} ({name}) " + " ".join(tail) + "\n")
        if argv is not None:
            with open(os.path.join(self.proc, str(pid), "cmdline"), "wb") as f:
                f.write(b"".join(a.encode() + b"\0" for a in argv))
        self.put(os.path.join(self.proc, str(pid), "io"),
                 f"rchar: {rchar}\nwchar: {wchar}\nsyscr: 1\nsyscw: 1\nread_bytes: 0\nwrite_bytes: {disk}\n")

    def supervised(self, services, first_pid=100, root=9000):
        """runit as the phone runs it: one runsvdir, a runsv for each service under it, and each
        service's program under its runsv, at first_pid, first_pid + 1, ..."""
        self.process(root, parent=1, name="runsvdir", argv=[f"{self.prefix}/bin/runsvdir", f"{self.prefix}/var/service"])
        for i, service in enumerate(services):
            self.process(root + 1 + i, parent=root, name="runsv", argv=["runsv", service.runit])
            self.program(service, first_pid + i, parent=root + 1 + i)

    def program(self, service, pid, parent, **counters):
        """A service's own process, run the way its runit run file runs it."""
        argv = ["python", f"{self.home}/{service.folder}/{service.program}", "--port", str(service.port)]
        if service.name == "calendar":
            argv = [f"{self.prefix}/bin/python3.14", f"{self.prefix}/bin/radicale"]
        elif service.port is None:
            argv = [service.program, "-D"]
        self.process(pid, parent=parent, argv=argv, **counters)

    def log(self, runit, *lines, name="current"):
        path = os.path.join(self.prefix, "var", "log", "sv", runit, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.writelines(line + "\n" for line in lines)
        return path

    def run(self, args, timeout=None):
        self.ran.append(args)
        return self.commands.get(args[0], (None, ""))

    def machine(self):
        from hublib.machine import Machine

        phone = self

        class Fake(Machine):
            def answers(self, service):
                return phone.commands.get(f"answers:{service.name}", True)

        return Fake(self.home, self.prefix, proc=self.proc, sys_dir=self.sys, run=self.run, local_api=self.api.get)


def stamp_of(when):
    """A datetime as svlogd writes it: in UTC."""
    from datetime import timezone

    return when.astimezone(timezone.utc).strftime("%Y-%m-%d_%H:%M:%S.12345")
