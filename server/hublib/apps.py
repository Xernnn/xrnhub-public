"""The Apps page: every project in ~/Documents/Projects, and what the hub can see of each.

Where an app runs, whether its repo is public and which version its repo is at live nowhere a
program could read, so the catalogue is written here by hand. The version is the number on each
repo's default branch, one for the app or one a place where its parts are numbered apart (xrncal's
phone and laptop apps, xrnrule's phone app and extension); a version commit in any repo changes it
here too. What changes on its own is joined in from what the hub already has, and nothing new is
scanned for it:

    up, since    the monitor's last look at each service (watcher.current)
    records      the inventory's last sweep (watcher.data), by the same name the Data page uses
    week         of those, how many came in over the last 7 days, for apps whose records carry dates
    lastIn       when the app last wrote here: its own files' times, the newest event it sent the hub,
                 the newest health record (xrnfit), the last change to the keyboard's words (xrnkey)
                 or to the piano's recordings (xrnpi)
    laptop       what the laptop has of an app that runs there, as the laptop last said (laptop_version):
                 the version installed, and any other one still running from an earlier install
    released     the newest release the server hands out, from a service's update/ folder: a phone
                 app's app.json, an extension's updates.xml; for an app the hub keeps (xrnkey,
                 xrnfit, xrntool, xrnwea, xrnpi), from the hub's own update/<app>/. The page shows it only where it isn't
                 the catalogue's version: an update not handed out yet, or a catalogue behind its repo

The live part reads the owner's files and sums every account's records, so it's for the owner, as
the monitor is; any other account gets the catalogue, up or down, and the releases. An answer is
kept for a little while, since the page asks again every minute and the facts change slower.

xrnfit, xrnkey, xrntool, xrnwea and xrnpi have no service: the hub keeps xrnfit's health, xrnkey's words,
xrnwea's places and forecasts, xrnpi's recordings, and all five apps' releases. Their rows name the hub as their server, so the card says which one it talks
to, as every other app's does, and is up or down with the hub. The
Server page's Overview has a card for xrnfit, fit_card(), built from the same lastIn and week as its
row here, and Services lists it from that card.
"""
import json
import os
import re
import threading
import time
from collections import namedtuple

from . import daybook, health, keyboard, piano
from .log import APP_NAME
from .machine import BY_NAME as SERVICES, home_folder
from .sources import insta_db

CACHE_S = 30
WEEK_DAYS = 7
# xrnfit sends every few minutes while the watch is near the phone. Hours of nothing means it has
# stopped: HyperOS refusing its service without Autostart, or the watch out of reach.
LATE_S = 6 * 3600
WATCH_SOURCE = "xrnfit-watch"  # the watch's own records: what says it still sends
GITHUB = "https://github.com/Xernnn/"
RUNS_ON = ("Phone", "Laptop", "Browser", "Server", "Telegram")
MAX_RELEASE_BYTES = 64 * 1024
# A version as the apps number them. Anything else in a release file is left out rather than shown.
VERSION = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}")
# The laptop's report of an app's version (desktop/installed.js, in the hub window): app xrnlaptop,
# kind state.version.<app>, detail {"version": installed or null, "running": [other versions running]}.
LAPTOP_APP = "xrnlaptop"
LAPTOP_KIND = "state.version."
MAX_RUNNING = 4
UPDATE_CHECK = re.compile(r"<updatecheck\b[^>]*?\bversion=['\"]([^'\"]{1,40})['\"]")

Group = namedtuple("Group", "id title")
# service: the monitor's name for its server, if it has one. holds: the inventory's name for what it
# keeps there. package: its Android application id. web: its own page on this host. kept_by: the
# service that keeps its data when it has none of its own. version: its repo's version, or
# ((place, version), ...) where its parts are numbered apart. repos: ((place, repo), ...) for an app
# in more than one repo; [repo] is then the one it started in. old_package: the application id it had
# before a rename, which the phone may still have installed beside the new one.
App = namedtuple("App", "name group runs repo public logo service holds package web kept_by version repos old_package",
                 defaults=(None, None, None, None, None, None, None, None))

GROUPS = (
    Group("time", "Time and habits"),
    Group("life", "Money, home and health"),
    Group("focus", "Focus, mail and typing"),
    Group("play", "Music and play"),
    Group("server", "The home server"),
)

APPS = (
    App("xrncal", "time",
        ("Phone", "Laptop", "Server"), "xrncal-desktop", True, "apps/xrncal.svg", service="calendar", holds="calendar",
        package="com.xern.xrncal", version=(("Phone", "1.16.0"), ("Laptop", "1.11.0")),
        repos=(("Phone", "xrncal-android"), ("Laptop", "xrncal-desktop"))),
    App("xrnloop", "time",
        ("Phone", "Laptop", "Server"), "xrnloop", True, "apps/xrnloop.svg", service="xrnloop",
        holds="xrnloop", package="com.xern.xrnloop", web="/xrnloop/", version="2.11.0"),
    App("xrnnote", "time",
        ("Phone", "Laptop", "Server"), "xrnnote", False, "apps/xrnnote.svg", service="xrnnote",
        holds="xrnnote", package="com.xern.xrnnote", web="/xrnnote/", version="1.8.0"),
    # The laptop daemon has no number of its own.
    App("xrnrule", "time",
        ("Phone", "Laptop", "Browser", "Server"), "xrnrule", True, "apps/xrnrule.svg", service="xrnrule",
        holds="xrnrule", package="com.xern.xrnrule", web="/xrnrule/", version=(("Phone", "0.15.2"), ("Laptop", "0.16.1"), ("Browser", "2.5.2"))),
    # Flashcards and their history, in place of Anki (10 Dec 2026), and courses (20 Dec 2026). xrnlrn was xrncards until
    # 2026-12-16, and installs as a new app: the old one stays on the phone until the new one has
    # synced, so its card falls back to it. old_package goes once it's removed.
    App("xrnlrn", "time",
        ("Phone", "Laptop", "Server"), "xrnlrn", False, "apps/xrnlrn.svg", service="xrnlrn",
        holds="xrnlrn", package="com.xern.xrnlrn", web="/xrnlrn/", version="0.16.0",
        old_package="com.xern.xrncards"),
    # A calculator and converter, and a clock; later an infrared remote (20 Dec 2026). No server of its
    # own: the hub gives it the day's exchange rates and the last nights, and keeps its releases.
    App("xrntool", "time",
        ("Phone", "Server"), "xrntool", False, "apps/xrntool.svg", package="com.xern.xrntool",
        kept_by="xrnhub", version="0.7.0"),
    # The weather, in place of Weawow (20 Dec 2026). The hub reads it, blends it and keeps the places.
    App("xrnwea", "time",
        ("Phone", "Server"), "xrnwea", False, "apps/xrnwea.svg", package="com.xern.xrnwea",
        kept_by="xrnhub", version="0.8.0"),
    # The laptop's is a page of xrnwal-sync's own (16 Dec 2026), numbered apart from the phone app.
    App("xrnwal", "life",
        ("Phone", "Laptop", "Server"), "xrnwal", True, "apps/xrnwal.svg", service="xrnwal", holds="xrnwal",
        package="com.xern.xrnwal", web="/xrnwal/", version=(("Phone", "2.6.0"), ("Laptop", "0.8.0"))),
    App("xrnhome", "life",
        ("Phone", "Laptop", "Server"), "xrnhome", True, "apps/xrnhome.svg", service="xrnhome", holds="xrnhome",
        package="com.xern.xrnhome", web="/xrnhome/", version="1.12.0"),
    App("xrnimg", "life",
        ("Phone", "Laptop", "Server"), "xrnimg", False, "apps/xrnimg.svg", service="xrnimg",
        holds="xrnimg", package="com.xern.xrnimg", web="/xrnimg/", version="0.24.0"),
    # Important papers, sealed on the device that scans or imports them (10 Dec 2026). xrndoc was
    # xrndocs until 2026-12-16, and installs as a new app beside the old one, as xrnlrn does.
    App("xrndoc", "life",
        ("Phone", "Laptop", "Server"), "xrndoc", False, "apps/xrndoc.svg", service="xrndoc",
        holds="xrndoc", package="com.xern.xrndoc", web="/xrndoc/", version="0.5.0",
        old_package="com.xern.xrndocs"),
    App("xrnfit", "life",
        ("Phone", "Server"), "xrnfit", False, "apps/xrnfit.svg", holds="xrnfit", package="com.xern.xrnfit",
        kept_by="xrnhub", version="1.21.0"),
    # The phone app is xrnmail-android, a repo of its own that isn't public yet; the card links xrnmail.
    App("xrnmail", "focus",
        ("Phone", "Laptop", "Server"), "xrnmail", True, "apps/xrnmail.svg", service="xrnmail",
        holds="xrnmail", package="com.xern.xrnmail", version=(("Phone", "0.15.0"), ("Laptop", "1.11.0"))),
    App("xrntube", "focus",
        ("Browser", "Server"), "xrntube", True, "apps/xrntube.svg", service="xrntube", holds="xrntube",
        version="2.4.0"),
    App("xrnsoc", "focus",
        ("Browser",), "xrnsoc", True, "apps/xrnsoc.svg", version="2.3.1"),
    App("xrnmark", "focus",
        ("Browser", "Server"), "xrnmark", False, "apps/xrnmark.svg", service="xrnmark", holds="xrnmark",
        version="0.3.2"),
    # Files, the clipboard, codes and notices between the phone and the laptop (10 Dec 2026).
    App("xrndrop", "focus",
        ("Phone", "Laptop", "Server"), "xrndrop", False, "apps/xrndrop.svg", service="xrndrop",
        holds="xrndrop", package="com.xern.xrndrop", version=(("Phone", "0.5.0"), ("Laptop", "0.4.0"))),
    # The owner's child's devices (27 Nov 2026): an agent on the laptop and the phone, an extension,
    # and its hub on the home server. The laptop agent carries the extension's number (since 1.2.0);
    # the hub has none of its own.
    App("xrnmoni", "focus",
        ("Phone", "Laptop", "Browser", "Server"), "xrnmoni", True, "apps/xrnmoni.svg", service="xrnmoni",
        holds="xrnmoni", web="/xrnmoni/",
        version=(("Phone", "0.2.4"), ("Laptop", "1.2.3"), ("Browser", "1.2.3"))),
    App("xrnkey", "focus",
        ("Phone", "Laptop", "Server"), "xrnkey", True, "apps/xrnkey.svg", package="com.xern.xrnkey",
        kept_by="xrnhub", version=(("Phone", "0.19.0"), ("Laptop", "1.5.0"))),
    # A piano to play on, in place of Perfect Piano (23 Dec 2026). No network of its own: the hub's phone app
    # installs its releases and carries its recordings here.
    App("xrnpi", "play",
        ("Phone", "Server"), "xrnpi", False, "apps/xrnpi.svg", package="com.xern.xrnpi",
        kept_by="xrnhub", version="0.6.0"),
    # YouTube Music (26 Dec 2026): forks of Limusic's two apps that follow its releases. Each updates
    # itself from its own repo on GitHub, so nothing here hands them out.
    App("xrnzic", "play",
        ("Phone", "Laptop"), "xrnzic", True, "apps/xrnzic.svg", package="com.xern.xrnzic",
        version="0.3.0",  # each has its own; one number while they are the same
        repos=(("Phone", "xrnzic-android"), ("Laptop", "xrnzic"))),
    App("xrnsheet", "play",
        ("Laptop",), "xrnsheet", True, "apps/xrnsheet.svg", version="0.5.2"),
    App("xrnins", "play",
        ("Server", "Telegram"), "xrnins", True, "apps/xrnins.svg", service="xrnins", holds="xrnins",
        web="/xrnins/", version="1.5.0"),
    App("xrnchips", "play",
        ("Phone",), "xrnchips", True, "apps/xrnchips.svg", package="com.xern.xrnchips", version="0.7.0"),
    App("xrnlatro", "play",
        ("Laptop",), "xrnlatro", False, "apps/xrnlatro.svg", version="0.3.0"),
    App("xrnhub", "server",
        ("Server", "Phone", "Laptop"), "xrnhub", False, "icon.svg", service="xrnhub", package="com.xern.xrnhub",
        version=(("Phone", "1.14.0"), ("Laptop", "1.11.0"))),
    # Notes and laptop scripts, numbered nowhere.
    App("home-server", "server",
        ("Laptop",), "home-server", False, "apps/home-server.svg"),
)
BY_NAME = {a.name: a for a in APPS}


def server_of(app):
    """The service an app talks to on the home server: its own, or the one that keeps its data."""
    return app.service or app.kept_by


def versions_of(app):
    """[{on, version}]: the app's one version with `on` None, or each place's where they differ."""
    if app.version is None:
        return []
    if isinstance(app.version, str):
        return [{"on": None, "version": app.version}]
    return [{"on": place, "version": version} for place, version in app.version]


def repos_of(app):
    """[{on, repo, url}]: the app's one repo with `on` None, or each place's."""
    pairs = app.repos or ((None, app.repo),)
    return [{"on": place, "repo": repo, "url": GITHUB + repo} for place, repo in pairs]


def catalogue_row(app):
    return {
        "name": app.name, "group": app.group, "runs": list(app.runs), "repo": app.repo,
        "repoUrl": GITHUB + app.repo, "repos": repos_of(app), "public": app.public, "logo": app.logo,
        "service": app.service, "server": server_of(app), "package": app.package, "oldPackage": app.old_package,
        "web": app.web, "versions": versions_of(app),
    }


def stamp(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def newest(*stamps):
    """The latest of some times in seconds, as a whole second, or None if none is known."""
    found = [s for s in stamps if s is not None]
    return int(max(found)) if found else None


class Releases:
    """What each service hands out in its update/ folder, read again only when a file changes."""

    def __init__(self, home):
        self.home = home
        self.lock = threading.Lock()
        self.seen = {}  # path -> (mtime_ns, size, what it said)

    def read(self, path, parse):
        try:
            st = os.stat(path)
        except OSError:
            return None
        key = (st.st_mtime_ns, st.st_size)
        with self.lock:
            hit = self.seen.get(path)
        if hit and hit[0] == key:
            return hit[1]
        found = None
        if st.st_size <= MAX_RELEASE_BYTES:
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    found = parse(f.read())
            except OSError:
                found = None
        with self.lock:
            self.seen[path] = (key, found)
        return found

    def of(self, folder):
        """[{kind, version, code?}]: the phone app's release, then the extension's."""
        return self.at(os.path.join(home_folder(self.home, folder), "data", "update"))

    def at(self, top):
        """What one update/ folder hands out."""
        found = []
        phone = self.read(os.path.join(top, "app.json"), phone_release)
        if phone:
            found.append(phone)
        extension = self.read(os.path.join(top, "updates.xml"), extension_release)
        if extension:
            found.append(extension)
        return found


def phone_release(text):
    """An app's app.json, as scripts/release.mjs writes it: {"versionName", "versionCode", ...}."""
    try:
        doc = json.loads(text)
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    name, code = doc.get("versionName"), doc.get("versionCode")
    if not isinstance(name, str) or not VERSION.fullmatch(name):
        return None
    if isinstance(code, bool) or not isinstance(code, int) or not 0 < code < 2**31:
        code = None
    return {"kind": "phone", "version": name, "code": code}


def extension_release(text):
    """A browser extension's updates.xml, the file a browser's own updater reads."""
    match = UPDATE_CHECK.search(text)
    if not match or not VERSION.fullmatch(match[1]):
        return None
    return {"kind": "extension", "version": match[1], "code": None}


def written(src, name):
    """When [name] last wrote one of its files here for this user, in seconds, or None. Each app keeps
    different files; these are the ones every write of its changes."""
    if name == "xrncal":
        # Radicale swaps an event in by rename and removes one by unlinking it, so a calendar's folder
        # changes with every write. Its .Radicale.cache is a folder of its own and doesn't touch it.
        try:
            folders = [e for e in os.scandir(src.calendar.root) if e.is_dir() and not e.name.startswith(".")]
        except OSError:
            return None
        return newest(*(stamp(f.path) for f in folders))
    files = {
        "xrnloop": ("loop.sqlite", "loop.sqlite-wal"),
        "xrnrule": ("state.json", "events.jsonl"),
        "xrnwal": ("state.json",),
        "xrnhome": ("state.json",),
        "xrntube": ("state.json",),
        "xrnnote": ("notes.sqlite", "notes.sqlite-wal"),  # ciphertext: only its times are read
        "xrnmail": ("state.json",),  # the settings both of xrnmail's devices share; no mail is here
        "xrnmark": ("bookmarks.json", "tabs.json", "sent.json"),  # bookmarks and tabs, never history
        "xrndrop": ("feed.json",),  # its counter, which moves with every drop and ring
        "xrndoc": ("docs.sqlite", "docs.sqlite-wal"),  # ciphertext: only its times are read
        "xrnlrn": ("cards.sqlite", "cards.sqlite-wal"),
    }.get(name)
    if files:
        return newest(*(stamp(src.path(name, f)) for f in files))
    if name == "xrnins":
        db = insta_db(src.home)
        return newest(stamp(db), stamp(db + "-wal"))
    return None


def came_in(fed, name):
    """How many of [name]'s dated records came in over the last week, or None if it has no dates."""
    days = (fed or {}).get("apps", {}).get(name)
    if not days:
        return None
    return sum(v or 0 for v in days[-WEEK_DAYS:])


class AppsPage:
    def __init__(self, home, clock=time.time, hub_data=None):
        self.home = home
        self.hub_data = hub_data  # the hub's own data folder, which holds the releases of apps it keeps
        self.clock = clock
        self.releases = Releases(home)
        self.lock = threading.Lock()
        self.kept = {}  # (user, owner) -> (monotonic, answer)

    def answer(self, user, owner, watcher, log, src):
        key = (user, owner)
        with self.lock:
            hit = self.kept.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
        doc = self.build(user, owner, watcher, log, src)
        with self.lock:
            self.kept[key] = (time.monotonic(), doc)
        return doc

    def build(self, user, owner, watcher, log, src):
        services = {row["name"]: row for row in (watcher.current or {}).get("services") or []}
        data = watcher.data or {}
        holdings = {row["name"]: row for row in data.get("apps") or []}
        apps = []
        for app in APPS:
            row = catalogue_row(app)
            service = services.get(server_of(app)) if server_of(app) else None
            row["up"] = (service["state"] == "run" and service.get("answers") is not False) if service else None
            folder = SERVICES[app.service].folder if app.service in SERVICES else None
            if folder:
                row["released"] = self.releases.of(folder)
            elif app.kept_by == "xrnhub" and self.hub_data:
                row["released"] = self.releases.at(os.path.join(self.hub_data, "update", app.name))
            else:
                row["released"] = []
            if owner:
                row.update(self.live(app, service, holdings, data, log, user, src))
            apps.append(row)
        return {
            "at": int(self.clock()),
            "counted": data.get("at"),
            "owner": owner,
            "groups": [g._asdict() for g in GROUPS],
            "apps": apps,
        }

    def live(self, app, service, holdings, data, log, user, src):
        held = holdings.get(app.holds) if app.holds else None
        return {
            "since": newest(service.get("since")) if service and service["state"] == "run" else None,
            "records": held["records"] if held else None,
            "unit": held["unit"] if held else None,
            "week": came_in(data.get("fed"), app.holds) if held else None,
            "lastIn": last_in(app, log, user, src),
            "backup": data.get("backup") if app.name == "home-server" else None,
            "laptop": laptop_version(log, user, app.name) if "Laptop" in app.runs else None,
        }


def laptop_version(log, user, name):
    """{version, running, at} for [name] as the laptop last reported it, or None: `version` is what is
    installed (None when the laptop couldn't tell), `running` any other version still open from an
    earlier install, `at` when it said so, in seconds. Anything with the sync login can post an event,
    so only version-shaped strings are kept."""
    last = log.latest(user, LAPTOP_APP, LAPTOP_KIND + name)
    if not last:
        return None
    detail = last["detail"] if isinstance(last["detail"], dict) else {}
    version = detail.get("version")
    version = version if isinstance(version, str) and VERSION.fullmatch(version) else None
    running = detail.get("running") if isinstance(detail.get("running"), list) else []
    running = list(dict.fromkeys(v for v in running if isinstance(v, str) and VERSION.fullmatch(v) and v != version))
    if version is None and not running:
        return None
    return {"version": version, "running": running[:MAX_RUNNING], "at": int(last["at"] / 1000)}


def last_in(app, log, user, src):
    """When [app] last wrote here for [user], in whole seconds, or None: the newest of its own files'
    times, the newest event it sent the hub, for xrnfit the newest health record, for xrnkey the
    last change to its words, and for xrnpi the last change to its recordings."""
    reported = None
    if APP_NAME.fullmatch(app.name):
        last = log.latest(user, app.name)
        reported = last["at"] / 1000 if last else None
    received = None
    if app.name == "xrnfit":
        received = health.last_received(log.db(user))
        received = received / 1000 if received else None
    elif app.name == "xrnkey":
        received = keyboard.last_written(log.db(user))
    elif app.name == "xrnpi":
        received = piano.last_written(log.db(user))
    return newest(written(src, app.name), reported, received)


def fit_card(log, user, src, data, now):
    """xrnfit on the Overview: when it last sent something and how many readings came in this week,
    as its row on the Apps page has them, and today's figures as the Today page's health card works
    them out, with the newest SpO2 and stress beside them. `lastIn` is None when nothing ever came
    in; `watchIn` is when the watch's own records last did. `late` once the watch has sent nothing for
    LATE_S: xrnfit also forwards the phone's step counter and the scale's weighings, which kept the
    card green while the watch was dead. With no watch record ever, anything xrnfit sent counts.
    [data] is the inventory's last sweep, or None before the first, and the week is None with it.
    Times in the figures are epoch ms, as on Today."""
    db = log.db(user)
    day = daybook.habit_day(now, src.habits()[2])
    body = daybook.body_view(db, day) or {}
    last = last_in(BY_NAME["xrnfit"], log, user, src)
    watch = health.last_received(db, WATCH_SOURCE)
    watch = watch / 1000 if watch else None
    heard = watch if watch is not None else last
    week = came_in(data.get("fed"), "xrnfit") if data else None
    spo2, stress = health.latest(db, "spo2"), health.latest(db, "stress")
    return {
        "lastIn": last,
        "watchIn": watch,
        "late": heard is not None and now.timestamp() - heard > LATE_S,
        "week": week if week is not None or not data else 0,
        "day": day.isoformat(),
        "steps": body.get("steps"),
        "sleep": body.get("sleep"),
        "resting": body.get("resting"),
        "weight": body.get("weight"),
        "spo2": {"at": spo2[0], "percent": health.whole(spo2[1])} if spo2 else None,
        "stress": {"at": stress[0], "level": health.whole(stress[1])} if stress else None,
    }
