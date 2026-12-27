#!/usr/bin/env python3
"""xrnhub: one page over every xrn app on the home server.

The server reads the other services' files read-only and writes nothing back; its own records are
the events apps send it, the nudges that fired, the health records xrnfit sends (kept for good:
there's no other copy), and the monitor's history of the phone it runs on.
The page ticks habits itself, through xrnloop's own API on the same origin. Same habits as the
other sync services: standard library plus `bcrypt`, published under a path (/xrnhub) by a reverse
proxy such as Tailscale Funnel, which may or may not strip that prefix.

    GET    /health                  200 "ok", no login (for monitoring)
    POST   /api/session             with Basic auth: sets the shared sign-in cookie
    DELETE /api/session             signs this browser out, and ends its cookie for good on every
                                    server that shares it (hublib/login.py)
    GET    /api/today               today across every app
    GET    /api/day?date=D          one day in full
    GET    /api/review[?fresh=1]    the long view: a year, each habit, hours, temptations
    GET    /api/services            which services answer
    GET    /api/apps                every project, with what the hub can see of each: up or down, what
                                    it holds, when it last wrote here, its released versions
    GET    /api/rules               the nudge rules, which put cards on Today
    PUT    /api/rules               replaces the rules; needs If-Match: "<version>" (a card's Turn off)
    POST   /api/nudges/dismiss      {"rule"}: hides that nudge for the rest of the day
    POST   /api/events              {"events": [{app, kind, at, title?, value?, detail?}]}
    POST   /api/health              {"source", "upsert": [{id, kind, ...}], "delete": [id]}: steps,
                                    heart rate, sleep, weight, SpO2 and stress, replaced whole by
                                    (source, id)
    POST   /api/health/delete       {"source", "id"} or {"source", "kind", "at": ms}: one record taken
                                    back by hand (a guest's weighing); answers {deleted}, 0 if gone
    POST   /api/health/goals        {"steps": N}: the goals xrnfit keeps, which /api/v1/health gives
                                    back as "goals"; answers {goals}
    POST   /api/health/live         {"day", "steps", "at": ms}: the watch's own count of a day's steps
                                    so far, which that day's steps never read less than (the highest
                                    sent is kept); answers {"ok": true, steps}, the day's count kept
    POST   /api/weather/place       {"name", "lat", "lon"} from /api/v1/weather/places, or
                                    {"name": null}: the watch's place, which /api/v1/weather gives the
                                    weather at (hublib/weather.py); answers {place}
    PUT    /api/weather/places      {"places": [{"name", "lat", "lon", …}], "notices": {…}} with
                                    If-Match: every place kept, in order, and which notices are
                                    wanted; answers the list as kept (412 when it has changed)

    xrnkey, the keyboard, which has no network of its own; the phone app talks for it
    (hublib/keyboard.py):
    GET    /api/keyboard/update             its newest release as its release script published it,
                                            {versionCode, versionName, apk, size, sha256}; 404 if none
    GET    /api/keyboard/update/<apk>       that APK; Range: bytes=N- (and If-Range: <ETag>) gets
                                            the rest of a download that broke off, 206
    GET    /api/keyboard/words?since=N      its personal words changed after seq N, a page at a time
                                            (&limit=, at most 20000): {seq, next, more, words:
                                            [[key, count, at]]}, a deleted word's count null; 410
                                            {purged} for an N from before deleted words were purged
    POST   /api/keyboard/words              {"base": N, "changes": [[key, count|null, at], ...]}: what
                                            changed on a device since it read N, at most 5000 and
                                            the body limit at once; answers {from, seq}. 409, nothing
                                            applied, when it would delete too many words, unless it
                                            also says "clearAll": true

    xrnfit, which has no server of its own, fetches its own releases the same way (its
    scripts/release.py publishes them to <data>/update/xrnfit/):
    GET    /api/xrnfit/update               its newest release, {versionCode, versionName, apk, size,
                                            sha256}; 404 if none
    GET    /api/xrnfit/update/<apk>         that APK, resumable with Range as the keyboard's
    GET    /api/xrntool/update              the same for xrntool, and its APK under it
    GET    /api/xrnwea/update               the same for xrnwea, and its APK under it
    GET    /api/xrnpi/update                the same for xrnpi, the piano, which has no network of its
                                            own either: the phone app talks for it

    xrnpi's recordings (hublib/piano.py):
    GET    /api/piano/takes                 {takes: [{id, sha256}]}, every one kept
    GET    /api/piano/takes/<id>            {id, sha256, data}, data its gzipped text in base64
    POST   /api/piano/takes                 {"id", "data"} keeps one, {"id", "gone": true} marks it
                                            deleted (dropped after 90 days); answers {id, sha256}

    The personal API, read-only (docs/api.md). A read-only token works here and nowhere else:
    GET    /api/v1                        what's here, and what each source holds
    GET    /api/v1/habits                 each habit, with today's mark and its streak
    GET    /api/v1/habits/entries         ?from=&to=&habit=
    GET    /api/v1/calendar               ?from=&to=, repeats worked out
    GET    /api/v1/money                  accounts and balances, categories, budgets, repeats, savings
    GET    /api/v1/money/transactions     ?from=&to=, or ?id= for one
    GET    /api/v1/inventory              the home inventory and shopping list
    GET    /api/v1/cards                  xrnlrn's decks and what is left of today
    GET    /api/v1/cards/days             ?from=&to=, what was answered and whether the day was done
    GET    /api/v1/songs                  the song-of-the-day list and what's on hold (the owner's)
    GET    /api/v1/blocks                 xrnrule's blocks and today's use
    GET    /api/v1/blocks/events          ?from=&to=, what the devices logged
    GET    /api/v1/events                 ?from=&to=&app=, what apps reported here
    GET    /api/v1/health                 today's steps, distance and active energy, last night's sleep,
                                          heart rate, latest weight, SpO2 and stress
    GET    /api/v1/health/days            ?from=&to=, each day's steps, distance, active energy, sleep,
                                          heart rate, weight, SpO2 and stress
    GET    /api/v1/health/heart-rate      ?from=&to=, every sample (at most 7 days)
    GET    /api/v1/health/spo2            ?from=&to=, every SpO2 sample (at most 7 days)
    GET    /api/v1/health/stress          ?from=&to=, every stress sample (at most 7 days)
    GET    /api/v1/health/steps           ?from=&to=&every=, steps in buckets of `every` minutes
    GET    /api/v1/health/sleep           ?from=&to=, each sleep with its stages
    GET    /api/v1/health/weight          ?from=&to=, every weighing
    GET    /api/v1/search                 ?q=&source=&limit=, everything above found by its words, with
                                          the bookmarks, open tabs and photo albums (hublib/search.py).
                                          The text searched for is never in the log (SEARCHED)
    GET    /api/v1/weather                now, 24 hours and 7 days at the watch's place
    GET    /api/v1/forecast               every place kept: now, 48 hours, 14 days, warnings, notices
    GET    /api/v1/forecast/detail        ?place=, one of them by the hour for 14 days, with each model's own
    GET    /api/v1/weather/scores         how near each source came at each place over 30 days
    GET    /api/v1/radar                  ?lat=&lon=&km=, the last hour's rain pictures nearest a place
    GET    /api/v1/radar/<name>           one of those pictures or map layers, a PNG
    GET    /api/v1/rates                  the newest day's exchange rates, as xrnwal's server keeps them
    GET    /api/v1/weather/places         ?q=, places to pick from, from Open-Meteo's place search

    The monitor, for the first user in the users file only:
    GET    /api/server/now?since=MS       every gauge and service, live points since MS, and xrnfit's
                                          card (`health`); &feed=1 adds the latest requests; &live=0
                                          (a page not being looked at) doesn't keep the phone
                                          sampling every 3 s; &lean=1 (the widget, the phone's
                                          background check) is the readings and problems alone
    GET    /api/server/history?range=R    charts; R is 1h 6h 24h 7d 30d 90d; &service=NAME for one,
                                          xrnfit too (its requests to the hub)
    GET    /api/server/names              which services the pages chart ({charts}) and whose logs they
                                          pick ({logs}), in order: what the monitor watches
    GET    /api/server/services           30 days of uptime, what went wrong, xrnfit's readings a day
    GET    /api/server/traffic?range=R    requests by service, busiest paths, who's calling
    GET    /api/server/data               what each app holds, what came in, how long the disk lasts
    GET    /api/server/security           sign-ins, refused requests, devices, what's public
    GET    /api/server/logs               ?service=&level=&q=&limit=; xrnfit's are the hub's health lines;
                                          &routine=0 leaves out requests answered 2xx/3xx, &sig= keeps one message
    GET    /api/server/logstats?range=R   lines by level and service over time, warnings and errors by
                                          message; &service=NAME for one
    GET    /api/server/health-export      ?format=csv|json&from=&to=: the health history as a file to keep
                                          (`xrnhub.py health export` writes the same on the server)
    POST   /api/server/restart            {"service"}: restarts it; the hub, ssh and Tailscale can't be

Everything under /api needs Basic auth, a device token (`Authorization: Bearer xrndev_...`: a login
of its own for one device and the services it names, made and revoked by the server's owner in
device-tokens.json beside the users file; hublib/devices.py), or the sign-in cookie with an
X-Xrn-Client header; /api/v1 also takes a read-only token, `Authorization: Bearer xrnhub_...`. A
device token can't make a cookie. Any other path serves web/.

    python3 xrnhub.py --data ~/xrnhub/data --users ~/.config/xrn-sync/users --home ~
    python3 xrnhub.py token add|list|revoke ... --data ~/xrnhub/data --users ~/.config/xrn-sync/users
"""
import argparse
import faulthandler
import gzip
import hashlib
import ipaddress
import json
import os
import re
import signal
import sys
import threading
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hublib import api, apps, daybook, devices, health, keyboard, laptop, login, logscan, metrics, piano, review, rules, search, stuck, tokens, weather, wx_notices, wx_radar  # noqa: E402
from hublib.inventory import Inventory  # noqa: E402
from hublib.log import BadEvent, HubLog  # noqa: E402
from hublib.machine import BY_NAME, SERVICES, Machine, answers  # noqa: E402
from hublib.sources import Sources, parse_day, read_json  # noqa: E402
from hublib.watcher import FIT, LEVELS, BadRestart, TooSoon, Watcher, service_names  # noqa: E402

MAX_BODY = 256 * 1024
# How many lists and objects deep a request body may go. The apps' own nest a handful. Within
# MAX_BODY, json.loads raises RecursionError past some 10,000 levels (52,000 on Python 3.14), and on
# 3.14 json.dumps, which stores an event's detail, gives up on objects some 29,000 deep.
MAX_DEPTH = 64
PREFIX = "/xrnhub"
TICK_S = 60  # how often the background work looks for something to do
RULES_EVERY_S = 300
PRUNE_EVERY_S = 86400
WEATHER_EVERY_S = 300  # each source is asked only once its own answer is old (weather.FRESH_S)
REVIEW_CACHE_S = 60
SERVICE_CACHE_S = 30
MONITOR_STALE_S = 180  # the monitor checks every minute; past this its word is too old to repeat
FIT_CACHE_S = 60  # the Overview asks every 3 seconds; xrnfit sends every few minutes
WEB_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}
WEB_NAME = re.compile(r"(?:fonts/|apps/)?[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
# How long a download may wait on a reader that has stopped reading before it gives up. A phone on
# mobile data behind a VPN stalls for a minute and more; at the handler's own 60 s the 40 MB
# keyboard APK was cut off and had to start again.
DOWNLOAD_STALL_S = 15 * 60
BYTE_RANGE = re.compile(r"bytes=(\d{0,15})-(\d{0,15})")
DAY_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}")
# The releases kept here as the keyboard's are, for the apps that update themselves from the hub.
APP_UPDATES = {f"/api/{app}/update": app for app in ("xrnfit", "xrntool", "xrnwea", "xrnpi")}
MAX_LOG_LINES = 300
MAX_LOG_SEARCH = 80
BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
        "connect-src 'self'; manifest-src 'self'; base-uri 'self'; form-action 'none'; frame-ancestors 'none'"
    ),
}


class Hub:
    """What the handler and the background thread share."""

    def __init__(self, data, users, home, web, machine=None):
        self.data = data
        self.home = home
        self.web = web
        self.login = login.Login(users, data)
        self.tokens = tokens.Tokens(data, self.login.names)
        self.devices = devices.DeviceTokens(users, "xrnhub")
        self.log = HubLog(data)
        self.sources = {}
        self.sources_lock = threading.Lock()
        self.rules_lock = threading.Lock()
        self.review_cache = {}
        self.fit_cache = {}
        self.service_cache = (0, [])
        self.last_rules = 0
        self.last_prune = 0
        self.last_weather_prune = -PRUNE_EVERY_S
        self.weather_wanted = threading.Event()  # set when a place is added, so it's read at once
        prefix = os.environ.get("PREFIX", sys.prefix)
        self.machine = machine or Machine(home, prefix)
        self.monitor = Watcher(
            self.machine, metrics.Store(data),
            Inventory(home, self.login.names, self.source, self.machine.prefix, self.log),
            plug_path=os.path.join(data, "smart-plug"),
        )
        self.apps = apps.AppsPage(home, hub_data=data)

    def source(self, user):
        with self.sources_lock:
            if user not in self.sources:
                self.sources[user] = Sources(self.home, user)
            return self.sources[user]

    def rules_path(self, user):
        return os.path.join(self.data, "users", user, "rules.json")

    def read_rules(self, user):
        doc = read_json(self.rules_path(user))
        if isinstance(doc, dict) and isinstance(doc.get("rules"), list):
            offered = doc.get("offered")
            if not isinstance(offered, list):
                offered = rules.FIRST_STARTERS
            try:
                saved = rules.clean_rules(doc["rules"])
                return {"version": int(doc.get("version", 1)), "rules": rules.with_new_starters(saved, offered)}
            except (rules.BadRule, ValueError, TypeError):
                pass
        return {"version": 0, "rules": rules.starter_rules()}

    def write_rules(self, user, version, new_rules):
        path = self.rules_path(user)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            # Every starter there is has now been offered: one deleted in this save doesn't come back.
            json.dump({"version": version, "rules": new_rules, "offered": rules.starter_ids()}, f,
                      ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def run_rules(self, user, now=None):
        now = now or datetime.now()
        src = self.source(user)
        today = daybook.today_view(src, self.log, now)
        f = rules.facts(today, rules.soon_list(src, now), now)
        return rules.run_due(self.read_rules(user)["rules"], f, today["day"], self.log, user)

    def today(self, user, now=None):
        """Today's page, with the nudges that hold this minute. Checking them here as well means a
        card goes the moment you tick the last habit, not at the next background pass."""
        now = now or datetime.now()
        src = self.source(user)
        view = daybook.today_view(src, self.log, now)
        f = rules.facts(view, rules.soon_list(src, now), now)
        saved = self.read_rules(user)["rules"]
        rules.run_due(saved, f, view["day"], self.log, user)
        view["nudges"] = rules.live(saved, f, self.log.dismissed(user, view["day"]))
        # How many are turned off: Today lists the rules to turn back on only while any is.
        view["nudgesOff"] = sum(1 for rule in saved if not rule["on"])
        view["weather"] = weather.glance(self.log.db(user))
        return view

    def review(self, user, fresh=False):
        hit = self.review_cache.get(user)
        if hit and not fresh and time.monotonic() - hit[0] < REVIEW_CACHE_S:
            return hit[1]
        now = datetime.now()
        src = self.source(user)
        result = review.build(src, now, daybook.day_table(src, now), self.log.db(user))
        self.review_cache[user] = (time.monotonic(), result)
        return result

    def fit_card(self, user):
        """xrnfit's card on the Overview, kept a minute: it counts the health table, and the page
        asks every few seconds. A batch xrnfit sends drops it, so "last sent" is never a minute
        behind what came in."""
        hit = self.fit_cache.get(user)
        if hit and time.monotonic() - hit[0] < FIT_CACHE_S:
            return hit[1]
        card = apps.fit_card(self.log, user, self.source(user), self.monitor.data, datetime.now())
        self.fit_cache[user] = (time.monotonic(), card)
        return card

    def services(self):
        """Which services answer, as the monitor found at its last minute's pass, so the header
        and the Overview agree. Probed here only before that pass has run, or once it is
        MONITOR_STALE_S old, and then kept SERVICE_CACHE_S."""
        answering = self.monitor.answering
        if answering and self.monitor.clock() - self.monitor.last_minute < MONITOR_STALE_S:
            # Down as the alerts have it: an open incident, after DOWN_AFTER_S. One missed probe
            # (a restart, a slow answer on the busy phone) had the sidebar say "down" alone.
            down = {target for kind, target in self.monitor.store.open_incidents() if kind == "down"}
            return [{"name": s.name, "up": s.name not in down}
                    for s in SERVICES if s.health and s.name != "xrnhub"]
        at, known = self.service_cache
        if time.monotonic() - at < SERVICE_CACHE_S and known:
            return known
        found = [
            {"name": s.name, "up": answers(s.port, s.health, 1.5)} for s in SERVICES if s.health and s.name != "xrnhub"
        ]
        self.service_cache = (time.monotonic(), found)
        return found

    def weather_tick(self):
        """One round of the weather: what's due for every user's places, then each user's notices."""
        forecasts = weather.FORECASTS
        users = {user: weather.places(self.log.db(user)) for user in self.login.names()}
        wanted = {weather.key_of(where): where for kept in users.values() for where in kept["places"]}
        watched = [weather.place(self.log.db(user)) for user in users]
        wanted.update((weather.key_of(where), where) for where in watched if where)
        if not wanted:
            return
        forecasts.refresh(wanted.values())
        forecasts.read_usual(wanted.values())
        now = datetime.now()
        for user, kept in users.items():
            ready = [forecasts.weather(where) for where in kept["places"] if forecasts.ready(where)]
            # The first is whose day the notices are about, so without it there are none yet.
            if not ready or ready[0]["id"] != weather.key_of(kept["places"][0]):
                continue
            calendar = self.source(user).calendar
            events = [{"title": o["title"], "start": o["start"].astimezone(), "end": o["end"].astimezone()}
                      for o in (calendar.between(now.date(), now.date() + timedelta(days=1)) if calendar.ready else []) if not o["allDay"]]
            wx_notices.run(self.log.db(user), ready, kept["notices"], events, forecasts.clock())
        if forecasts.scores and time.monotonic() - self.last_weather_prune >= PRUNE_EVERY_S:
            forecasts.scores.prune(now.date().isoformat())
            self.last_weather_prune = time.monotonic()

    def background_tick(self):
        """One pass: the calendar and rules, each when due, and what search needs read before it is first
        asked. Nothing here stops the next."""
        names = self.login.names()
        for user in names:
            self.source(user).calendar.refresh()
        clock = time.monotonic()
        rules_due = clock - self.last_rules >= RULES_EVERY_S or not self.last_rules
        prune_due = clock - self.last_prune >= PRUNE_EVERY_S or not self.last_prune
        for user in names:
            if rules_due:
                self.run_rules(user)
            if prune_due:
                self.log.prune(user)
        for i, user in enumerate(names):
            search.finder(self.source(user)).warm(owner=i == 0)
        self.last_rules = clock if rules_due else self.last_rules
        self.last_prune = clock if prune_due else self.last_prune


def weather_rounds(hub):
    """Keeps the forecasts read, so no app waits for them: its own thread, since a slow source would hold
    up the rules."""
    while True:
        try:
            hub.weather_tick()
        except Exception as e:  # noqa: BLE001 - a bad file must not end the loop
            sys.stderr.write(f"weather: {type(e).__name__}: {e}\n")
        hub.weather_wanted.wait(WEATHER_EVERY_S)
        hub.weather_wanted.clear()


def background(hub):
    while True:
        try:
            hub.background_tick()
        except Exception as e:  # noqa: BLE001 - a bad file must not end the loop
            sys.stderr.write(f"background: {type(e).__name__}: {e}\n")
        time.sleep(TICK_S)


def client_address(handler):
    """Who a wrong login is counted for. Behind the local proxy that's the last X-Forwarded-For
    hop, the one the proxy added: anything before it came from the caller, who could make up a
    new address for every guess. The header is only trusted from a loopback peer, for the same
    reason. An IPv6 address counts as its /64: a line comes with at least that many, so counted
    one by one its owner had a new address for every guess and never reached the limit."""
    addr = caller(handler)
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return addr
    if ip.version == 4:
        return addr
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return f"{ipaddress.IPv6Address(int(ip) >> 64 << 64)}/64"


def caller(handler):
    """The caller's address as the proxy saw it: the last X-Forwarded-For hop, from a loopback peer
    only (client_address says why). The log names the same, so a proxy that appends can't make a
    line the monitor's reader doesn't take for a request."""
    peer = handler.client_address[0]
    forwarded = handler.headers.get("X-Forwarded-For")
    return forwarded.split(",")[-1].strip() if forwarded and peer in ("127.0.0.1", "::1") else peer


def from_another_site(headers):
    """Whether a request came from another site's page. A browser that was once given the password
    in its own sign-in box sends it again with a form any site posts here, and a text/plain form
    body can be JSON. The browser says where the page was in Sec-Fetch-Site; one too old for that
    still sends Origin with a POST, held against this host's name (or the proxy's X-Forwarded-Host).
    The apps, xrnmail and the bar widgets send neither."""
    origin = (headers.get("Origin") or "").strip().lower()
    if origin.startswith(("chrome-extension://", "moz-extension://")):
        return False
    site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site:
        return site in ("cross-site", "same-site")
    scheme, _, host = origin.partition("://")
    if scheme not in ("http", "https"):
        return False  # no Origin, or "null"
    ours = [headers.get("Host") or "", *(headers.get("X-Forwarded-Host") or "").split(",")]
    return host_key(host) not in {host_key(h) for h in ours if h.strip()}


def host_key(host):
    """A host as Origin and Host both write it: lower case, without the default port."""
    return host.strip().lower().removesuffix(":443").removesuffix(":80")


def nested_within(value, limit):
    """Whether no list or object in [value] sits more than [limit] deep, the outermost being 1.
    Walked with a list of its own, not by recursion, so any depth is measured without a stack."""
    todo = [(value, 1)] if isinstance(value, (dict, list)) else []
    while todo:
        value, depth = todo.pop()
        if depth > limit:
            return False
        for v in value.values() if isinstance(value, dict) else value:
            if isinstance(v, (dict, list)):
                todo.append((v, depth + 1))
    return True


# What send() gzips. Fonts and pictures are packed already.
PACKED = ("text/", "application/json", "application/manifest+json", "image/svg+xml")

ETAGS = {}  # web file -> ((mtime ns, size, inode), its ETag)


def etag_of(path):
    """A web file's ETag, hashed again only when the file changes: a page load revalidates some
    20 files, fonts among them, and most answers are a 304."""
    st = os.stat(path)
    stamp = st.st_mtime_ns, st.st_size, st.st_ino
    hit = ETAGS.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    with open(path, "rb") as f:
        tag = '"' + hashlib.sha256(f.read()).hexdigest()[:16] + '"'
    ETAGS[path] = (stamp, tag)
    return tag


# The request line and X-Forwarded-For come from the caller. Written to the log as they are, a
# control character in them could rewrite the terminal the log is read in, or (a \r) start a line
# of its own for the monitor's log reader (hublib/logscan.py). Escaped as http.server's own
# log_message, replaced here, does.
LOG_ESCAPES = str.maketrans({**{c: f"\\x{c:02x}" for c in (*range(0x20), *range(0x7F, 0xA0))}, "\\": "\\\\"})


# What someone searches for stays out of the log, on every route that takes a q=: everything after it goes,
# whatever was typed unescaped into an address included, up to the HTTP version.
SEARCHED = re.compile(r"((?:[?&]|%3f|%26)q(?:=|%3d)).*?(?= HTTP/[\d.]+$|$)", re.I | re.S)


class Handler(BaseHTTPRequestHandler):
    server_version = "xrnhub/1"
    sys_version = ""  # the Server header named the Python version too
    protocol_version = "HTTP/1.1"
    timeout = 60
    hub = None
    watch = None  # a stuck.Watch: each request is noted while it runs
    served = 0  # requests answered on this connection

    def handle_one_request(self):
        """After the first request, waiting for the next is waiting on a kept-alive connection:
        Tailscale Funnel's proxy holds idle ones open, and they're closed after `timeout`. One that
        times out with no new request begun has simply ended, so it closes without a word. That was
        some 30 lines an hour, each under the address of the connection's last caller. A timeout
        on the first request, or partway through one, is still logged by http.server."""
        if self.served:
            try:
                begun = self.rfile.peek(1)
            except TimeoutError:
                begun = b""
            if not begun:
                self.close_connection = True
                return
        try:
            super().handle_one_request()
        finally:
            if self.watch:
                self.watch.end()
        self.served += 1

    def parse_request(self):
        self.body_read = False
        if not super().parse_request():
            return False
        # Before the login, which a page elsewhere can have the browser pass for it.
        if self.command not in ("GET", "HEAD", "OPTIONS") and from_another_site(self.headers):
            self.send(403, "refused: sent from another site's page")
            return False
        if self.watch:
            self.watch.begin("".join(caller(self).split()) or "-", self.command, self.path)
        return True

    def log_request(self, code="-", size="-"):
        line = SEARCHED.sub(r"\1…", self.requestline)
        self.log_message('"%s" %s %s', line, getattr(code, "value", code), size)

    def log_error(self, fmt, *a):
        # http.server quotes a request line it couldn't read, "Bad request syntax ('GET /api/...')", and the
        # line is logged by log_request as well, without what was searched for.
        self.log_message(fmt, *(x.partition(" (")[0] if isinstance(x, str) else x for x in a))

    def log_message(self, fmt, *a):
        headers = getattr(self, "headers", None)  # none yet on a request line that didn't parse
        who = "".join(caller(self).split()) or "-" if headers else "-"
        sys.stderr.write(f"{who} {fmt % a}".translate(LOG_ESCAPES) + "\n")

    def route(self):
        path = self.path.partition("?")[0]
        if path == PREFIX or path.startswith(PREFIX + "/"):
            path = path[len(PREFIX):] or "/"
        return path

    def query(self, name, fallback):
        for part in self.path.partition("?")[2].split("&"):
            key, _, value = part.partition("=")
            if key == name:
                return value
        return fallback

    def send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None, cache="no-store"):
        if isinstance(body, str):
            body = body.encode(errors="replace")  # half an emoji in someone's title mustn't cost the whole answer
        packs = ctype.startswith(PACKED)
        if packs and len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            body = gzip.compress(body, 6)  # the phone asks over mobile data, and JSON packs to a quarter or less
            headers = {**(headers or {}), "Content-Encoding": "gzip"}
        self.send_response(code)
        self.send_header("Cache-Control", cache)
        for k, v in BASE_HEADERS.items():
            self.send_header(k, v)
        if code != 304:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if packs:
                self.send_header("Vary", "Accept-Encoding")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if self.headers.get("Transfer-Encoding") or (
                self.headers.get("Content-Length") not in (None, "0") and not self.body_read):
            # Refused before reading it, or sent chunked, which body() never reads: left in the
            # pipe, it would pass for the next request.
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD" and code != 304:
            self.wfile.write(body)

    def send_json(self, doc, headers=None):
        body = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
        self.send(200, body, "application/json; charset=utf-8", headers)

    def body(self):
        """The request's JSON, or None once an error has been answered."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.send(400, "bad Content-Length")
            return None
        if length <= 0 or length > MAX_BODY:
            self.send(413, "body missing or too large")
            return None
        raw = self.rfile.read(length)
        self.body_read = True
        try:
            doc = json.loads(raw)
            deep = not nested_within(doc, MAX_DEPTH)
        except ValueError:
            self.send(400, "body must be JSON")
            return None
        except RecursionError:  # past the parser's depth: it ended with no answer, and a traceback
            deep = True
        if deep:
            # Or parsed, and too deep to store: an event's detail is written with json.dumps, which
            # raised RecursionError on 3.14. Refused before anything is done with it.
            self.send(400, f"body nested deeper than {MAX_DEPTH} levels")
            return None
        return doc

    def who(self, token_ok=False):
        """The signed-in user, or None once a refusal has been answered. [token_ok] lets a read-only
        API token stand in for the password: only the personal API's reads pass it."""
        auth = self.hub.login
        header = self.headers.get("Authorization")
        if not header and self.headers.get("X-Xrn-Client"):
            user = auth.check_session(self.headers.get("Cookie"))
            if user:
                return user
        addr = client_address(self)
        if header and header.startswith("Bearer "):
            # A token is looked at before the count: its 256-bit secret is out of any guesser's
            # reach, so a right one is never refused for the wrong passwords others sent from the
            # same address (one stale app on the laptop locked out the window, the widgets and the
            # scripts behind it). It settles nothing either. A wrong one is counted below.
            user, elsewhere = self.hub.devices.check(header)
            if elsewhere:
                # A device token for other services: its secret was right, so it guessed nothing,
                # and a 401 would say the token is wrong.
                self.send(403, "this device's login doesn't reach xrnhub")
                return None
            if not user and token_ok:
                user, outside = self.hub.tokens.check(header, self.route())
                if outside:  # a read-only token limited to other parts of the API: as above
                    self.send(403, "this token doesn't reach that")
                    return None
            if user:
                return user
        # A password holds a place in the count while it is checked (reserve_guess).
        if not (auth.reserve_guess(addr) if header else not auth.locked_out(addr)):
            if header:  # as below: a request with no password guessed nothing, and isn't held
                time.sleep(login.FAIL_DELAY_S)
            self.send(429, "too many wrong passwords; try again later",
                      headers={"Retry-After": str(login.FAIL_WINDOW_S)})
            return None
        right = None
        try:
            # A password already found right is a session, not a login: it settles nothing. A
            # device sending its password with every request cleared the count for its whole
            # address, so a guesser behind the same one never ran out of guesses.
            user = auth.cached_basic(header)
            if not user:
                user = auth.check_basic(header)
                right = True if user else False
        finally:
            if header:
                auth.settle_guess(addr, login.basic_login(header)[0], right)
        if not user:
            if header:
                time.sleep(login.FAIL_DELAY_S)
            # A page's own fetch must see a plain 401, not the browser's password box.
            challenge = {} if self.headers.get("X-Xrn-Client") else {"WWW-Authenticate": 'Basic realm="xrnhub"'}
            self.send(401, "login required", headers=challenge)
            return None
        return user

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.route()
        if path == "/health":
            return self.send(200, "ok")
        if not path.startswith("/api/"):
            return self.serve_web(path)
        if path.startswith("/api/server/"):
            return self.get_server(path)
        if path == "/api/v1" or path.startswith("/api/v1/"):
            return self.get_v1(path)
        if path in ("/api/keyboard/update", "/api/keyboard/words") or path.startswith("/api/keyboard/update/"):
            return self.get_keyboard(path)
        if path == "/api/piano/takes" or path.startswith("/api/piano/takes/"):
            return self.get_takes(path)
        for held, app in APP_UPDATES.items():
            if path == held or path.startswith(held + "/"):
                return self.get_app_update(path, held, app)
        known = ("/api/today", "/api/day", "/api/review", "/api/services", "/api/rules", "/api/apps")
        if path not in known:
            return self.send(404, "not found")
        user = self.who()
        if not user:
            return None
        hub = self.hub
        if path == "/api/today":
            return self.send_json(hub.today(user))
        if path == "/api/day":
            day = self.parse_past_day(self.query("date", ""))
            if day is None:
                return self.send(400, "bad date")
            return self.send_json(daybook.day_view(hub.source(user), hub.log, datetime.now(), day))
        if path == "/api/review":
            return self.send_json(hub.review(user, fresh=self.query("fresh", "") == "1"))
        if path == "/api/services":
            return self.send_json({"services": hub.services()})
        if path == "/api/apps":
            owner = user == next(iter(hub.login.names()), None)
            return self.send_json(hub.apps.answer(user, owner, hub.monitor, hub.log, hub.source(user)))
        doc = hub.read_rules(user)
        return self.send_json({"rules": doc["rules"]}, {"ETag": f'"{doc["version"]}"'})

    def get_v1(self, path):
        user = self.who(token_ok=True)
        if not user:
            return None
        if path.startswith("/api/v1/radar/"):
            # A picture never changes once taken, and a map layer hardly ever, so a page may keep them.
            picture = wx_radar.RADAR.picture(path.removeprefix("/api/v1/radar/"))
            if picture is None:
                return self.send(404, "not found")
            return self.send(200, picture, "image/png", cache="private, max-age=3600")
        ask = api.Ask(self.hub.source(user), self.hub.log, user, datetime.now(),
                      lambda name, fallback: unquote(self.query(name, fallback), errors="replace"),
                      owner=user == next(iter(self.hub.login.names()), None))
        try:
            doc = api.answer(path, ask)
        except api.BadRequest as e:
            return self.send(400, str(e))
        except Exception as e:  # noqa: BLE001
            if path.rstrip("/") != "/api/v1/search":
                raise
            # A traceback can quote the text searched for.
            self.log_error("search failed: %s", type(e).__name__)
            return self.send(500, "search failed")
        if doc is None:
            return self.send(404, "not found")
        if path.rstrip("/") != "/api/v1/forecast":
            return self.send_json(doc)
        # The phone asks every half hour, and every time it's opened: what it has already isn't sent again. The tag is
        # the body's own SHA-256, so the phone works it out from the copy it keeps.
        body = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode(errors="replace")
        tag = f'"{hashlib.sha256(body).hexdigest()}"'
        if self.headers.get("If-None-Match") == tag:
            return self.send(304, headers={"ETag": tag})
        return self.send(200, body, "application/json; charset=utf-8", {"ETag": tag})

    def get_keyboard(self, path):
        # The login comes first, so a caller without one can't even tell whether a release exists.
        user = self.who()
        if not user:
            return None
        if path == "/api/keyboard/words":
            try:
                since = int(self.query("since", "0"))
                limit = int(self.query("limit", str(keyboard.PAGE)))
            except ValueError:
                return self.send(400, "bad since or limit")
            if since < 0 or not 1 <= limit <= keyboard.MAX_PAGE:
                return self.send(400, "bad since or limit")
            try:
                return self.send_json(keyboard.pull(self.hub.log.db(user), since, limit))
            except keyboard.WordsPurged as e:
                return self.send_purged(e)
        return self.send_release(path, "/api/keyboard/update", keyboard.APP)

    def get_takes(self, path):
        user = self.who()
        if not user:
            return None
        db = self.hub.log.db(user)
        if path == "/api/piano/takes":
            return self.send_json(piano.listing(db))
        found = piano.read(db, path.removeprefix("/api/piano/takes/"))
        return self.send_json(found) if found else self.send(404, "not found")

    def get_app_update(self, path, route, app):
        # As the keyboard's: the login first, a session or the phone's device login.
        if not self.who():
            return None
        return self.send_release(path, route, app)

    def send_release(self, path, route, app):
        """[app]'s release at [route] (app.json, cleaned), or its APK at [route]/<apk>."""
        if path == route:
            found = keyboard.release(self.hub.data, app)
            return self.send_json(found) if found else self.send(404, "no release yet")
        found = keyboard.apk_path(self.hub.data, path.removeprefix(route + "/"), app)
        if not found:
            return self.send(404, "not found")
        return self.send_file(found, "application/vnd.android.package-archive")

    def send_file(self, path, ctype):
        """A file streamed as it is: an APK runs to tens of megabytes, too many to read in whole. A
        download that broke off picks up where it stopped: `Range: bytes=N-` gets the rest (206),
        and `If-Range` with the ETag makes sure the part kept is of this same file, else the whole
        file comes again (200). A reader that stalls is waited for DOWNLOAD_STALL_S."""
        try:
            f = open(path, "rb")
        except OSError:
            return self.send(404, "not found")
        with f:
            # The release script swaps files in by rename, so the file opened is one whole version.
            st = os.fstat(f.fileno())
            size = st.st_size
            tag = f'"{st.st_size:x}-{st.st_mtime_ns:x}-{st.st_ino:x}"'
            part = self.byte_range(size, tag)
            if part == "unsatisfiable":
                return self.send(416, "range not satisfiable", headers={"Content-Range": f"bytes */{size}", "ETag": tag})
            first, last = part or (0, size - 1)
            self.send_response(206 if part else 200)
            self.send_header("Cache-Control", "no-store")
            for k, v in BASE_HEADERS.items():
                self.send_header(k, v)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(max(last - first + 1, 0)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", tag)
            if part:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            if self.command != "HEAD":
                f.seek(first)
                left = last - first + 1
                self.connection.settimeout(DOWNLOAD_STALL_S)
                try:
                    while left > 0:
                        chunk = f.read(min(left, 64 * 1024))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
                finally:
                    self.connection.settimeout(self.timeout)
        return None

    def byte_range(self, size, tag):
        """(first, last) for a single `Range: bytes=...` this file can answer with a part, None for
        the whole file (no Range, one this server doesn't take, or an If-Range of another version),
        or "unsatisfiable" for one that starts past the end."""
        m = BYTE_RANGE.fullmatch((self.headers.get("Range") or "").strip())
        if not m or not (m[1] or m[2]):
            return None
        if_range = self.headers.get("If-Range")
        if if_range is not None and if_range.strip() != tag:
            return None
        if not m[1]:  # the last N bytes
            n = int(m[2])
            return (max(size - n, 0), size - 1) if n and size else None
        first = int(m[1])
        last = min(int(m[2]), size - 1) if m[2] else size - 1
        if m[2] and int(m[2]) < first:
            return None
        if first >= size:
            return "unsatisfiable"
        return first, last

    def owner(self):
        """The signed-in owner, or None once a refusal has been answered. The monitor shows every
        visitor's address and can restart things, which a second account has no business doing."""
        user = self.who()
        if user and user != next(iter(self.hub.login.names()), None):
            self.send(403, "only the server's owner can see this")
            return None
        return user

    def get_server(self, path):
        known = ("now", "history", "services", "traffic", "data", "security", "logs", "logstats", "names", "health-export")
        page = path.removeprefix("/api/server/")
        if page not in known:
            return self.send(404, "not found")
        user = self.owner()
        if not user:
            return None
        watcher = self.hub.monitor
        if page == "now":
            try:
                since = int(self.query("since", "0"))
            except ValueError:
                return self.send(400, "bad since")
            lean = self.query("lean", "") == "1"
            doc = watcher.now_doc(since, feed=self.query("feed", "") == "1", live=self.query("live", "1") != "0", lean=lean)
            # The laptop's backups, which only it can see fail (hublib/laptop.py), with the server's own.
            doc["problems"] = laptop.problems(self.hub.log, user) + doc["problems"]
            if not lean:
                # xrnfit has no service to list, so it comes as a card of its own.
                doc["health"] = self.hub.fit_card(user)
                # And what the laptop's privacy check last reported (hublib/laptop.py).
                doc["laptop"] = laptop.card(self.hub.log, user)
            return self.send_json(doc)
        if page == "names":
            return self.send_json(service_names())
        if page == "services":
            return self.send_json(watcher.services_doc())
        if page == "data":
            return self.send_json(watcher.data_doc() or {"pending": True})
        if page == "security":
            return self.send_json(watcher.security_doc())
        if page == "logs":
            return self.get_logs(watcher)
        if page == "health-export":
            return self.get_health_export(user)
        range_name = self.query("range", "24h")
        if range_name not in metrics.RANGES:
            return self.send(400, "bad range")
        if page == "traffic":
            return self.send_json(watcher.traffic_doc(range_name))
        service = self.query("service", "")
        if service and service not in BY_NAME and service != FIT:
            return self.send(400, "bad service")
        if page == "logstats":
            return self.send_json(watcher.log_stats(range_name, service or None))
        return self.send_json(watcher.history_doc(range_name, service or None))

    def get_health_export(self, user):
        """The health history as a file to keep, for the owner alone: tokens don't reach here."""
        fmt = self.query("format", "json")
        if fmt not in health.EXPORT_FORMATS:
            return self.send(400, "format is csv or json")
        days = []
        for name in ("from", "to"):
            text = self.query(name, "")
            day = None
            if text:
                try:
                    day = date.fromisoformat(text) if DAY_TEXT.fullmatch(text) else None
                except ValueError:
                    day = None
                if day is None or not 1900 <= day.year <= 2100:
                    return self.send(400, f"bad {name}")
            days.append(day.isoformat() if day else None)
        lo, hi = days
        if lo and hi and lo > hi:
            return self.send(400, "from is after to")
        name = health.export_name(fmt, lo, hi, date.today().isoformat())
        ctype = "text/csv; charset=utf-8" if fmt == "csv" else "application/json; charset=utf-8"
        pieces = health.export(self.hub.log.db(user), fmt, lo, hi)
        return self.send_stream(pieces, ctype, {"Content-Disposition": f'attachment; filename="{name}"'})

    def send_stream(self, pieces, ctype, headers):
        """A 200 written out as its [pieces] come, chunked: the whole of it is never held at once."""
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        for k, v in BASE_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Transfer-Encoding", "chunked")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command == "HEAD":
            return None
        self.connection.settimeout(DOWNLOAD_STALL_S)
        try:
            for piece in pieces:
                data = piece.encode()
                if data:
                    self.wfile.write(b"%x\r\n%b\r\n" % (len(data), data))
            self.wfile.write(b"0\r\n\r\n")
        finally:
            self.connection.settimeout(self.timeout)
        return None

    def get_logs(self, watcher):
        service = self.query("service", "")
        level = self.query("level", "info")
        if (service and service not in BY_NAME and service != FIT) or level not in LEVELS:
            return self.send(400, "bad filter")
        try:
            limit = min(max(int(self.query("limit", "150")), 1), MAX_LOG_LINES)
        except ValueError:
            return self.send(400, "bad limit")
        text = unquote(self.query("q", ""), errors="replace")[:MAX_LOG_SEARCH]
        said = unquote(self.query("sig", ""), errors="replace")[:logscan.MAX_SIGNATURE]
        routine = self.query("routine", "1") != "0"
        return self.send_json({"lines": watcher.log_lines(service, level, text, limit, routine, said)})

    def post_restart(self):
        if not self.owner():
            return None
        doc = self.body()
        if doc is None:
            return None
        name = doc.get("service") if isinstance(doc, dict) else None
        try:
            worked, said = self.hub.monitor.restart(name)
        except BadRestart:
            return self.send(400, "that service can't be restarted from here")
        except TooSoon:
            return self.send(429, "restarted a moment ago")
        return self.send_json({"ok": worked, "said": said})

    def do_POST(self):
        path = self.route()
        if path == "/api/server/restart":
            return self.post_restart()
        if path == "/api/session":
            # A device token can't become a cookie, which every page here would take for 30 days.
            header = self.headers.get("Authorization")
            if header and not header.startswith("Basic "):
                return self.send(401, "login required")
            user = self.who()
            if not user:
                return None
            cookie = login.session_cookie(self.hub.login.make_session(user), login.SESSION_S)
            return self.send(200, '{"ok":true}', "application/json", {"Set-Cookie": cookie})
        if path not in ("/api/events", "/api/nudges/dismiss", "/api/health", "/api/health/delete", "/api/health/goals",
                        "/api/health/live", "/api/keyboard/words", "/api/piano/takes", "/api/weather/place"):
            return self.send(404, "not found")
        user = self.who()
        if not user:
            return None
        doc = self.body()
        if doc is None:
            return None
        if path == "/api/nudges/dismiss":
            return self.post_dismiss(user, doc)
        if path == "/api/health":
            return self.post_health(user, doc)
        if path == "/api/health/delete":
            try:
                gone = health.delete_one(self.hub.log, user, doc)
            except health.BadHealth as e:
                return self.send(400, str(e))
            self.hub.fit_cache.pop(user, None)
            return self.send_json({"deleted": gone})
        if path == "/api/health/goals":
            try:
                kept = health.set_goals(self.hub.log, user, doc)
            except health.BadHealth as e:
                return self.send(400, str(e))
            return self.send_json({"goals": kept})
        if path == "/api/health/live":
            try:
                kept = health.set_live(self.hub.log, user, doc)
            except health.BadHealth as e:
                return self.send(400, str(e))
            self.hub.fit_cache.pop(user, None)  # the Overview's card shows today's steps
            return self.send_json({"ok": True, "steps": kept})
        if path == "/api/keyboard/words":
            return self.post_words(user, doc)
        if path == "/api/piano/takes":
            try:
                return self.send_json(piano.write(self.hub.log.db(user), doc))
            except piano.BadTake as e:
                return self.send(400, str(e))
        if path == "/api/weather/place":
            try:
                kept = weather.set_place(self.hub.log, user, doc)
            except weather.BadPlace as e:
                return self.send(400, str(e))
            self.hub.weather_wanted.set()
            return self.send_json({"place": kept})
        events = doc.get("events") if isinstance(doc, dict) else None
        if not isinstance(events, list) or not 1 <= len(events) <= 200:
            return self.send(400, 'body must be {"events": [...]}')
        try:
            added = self.hub.log.add(user, events)
        except BadEvent as e:
            return self.send(400, str(e))
        return self.send_json({"added": added})

    def post_health(self, user, doc):
        try:
            upserted, deleted = health.write(self.hub.log, user, doc)
        except health.BadHealth as e:
            return self.send(400, str(e))
        self.hub.fit_cache.pop(user, None)
        return self.send_json({"upserted": upserted, "deleted": deleted})

    def post_words(self, user, doc):
        try:
            return self.send_json(keyboard.push(self.hub.log.db(user), doc))
        except keyboard.BadWords as e:
            return self.send(400, str(e))
        except keyboard.TooManyDeletions as e:
            # Nothing applied: the device keeps its base and asks its owner (`"clearAll": true`).
            refused = {"error": "too many deletions", "deleting": e.deleting, "held": e.held, "limit": e.limit}
            return self.send(409, json.dumps(refused), "application/json; charset=utf-8")
        except keyboard.WordsPurged as e:
            return self.send_purged(e)

    def send_purged(self, e):
        """A cursor from before the tombstones were purged: the device syncs as if for the first time."""
        return self.send(410, json.dumps({"error": "words purged", "purged": e.purged}), "application/json; charset=utf-8")

    def parse_past_day(self, text):
        """A date that has happened, inside what the hub keeps; None otherwise."""
        day = parse_day(text) if isinstance(text, str) else None
        now = datetime.now()
        if day is None or day > now.date() or day < now.date() - timedelta(days=daybook.HISTORY_DAYS):
            return None
        return day

    def post_dismiss(self, user, doc):
        rule = doc.get("rule") if isinstance(doc, dict) else None
        if not isinstance(rule, str) or not rules.RULE_ID.fullmatch(rule):
            return self.send(400, "bad rule")
        hub = self.hub
        src = hub.source(user)
        _, _, start_hour = src.habits()
        hub.log.dismiss(user, rule, daybook.habit_day(datetime.now(), start_hour).isoformat())
        return self.send_json({"ok": True})

    def put_places(self):
        user = self.who()
        if not user:
            return None
        doc = self.body()
        if doc is None:
            return None
        want = (self.headers.get("If-Match") or "").strip().removeprefix("W/").strip('"')
        if not want:
            return self.send(428, "If-Match required")
        try:
            kept = weather.set_places(self.hub.log, user, doc, int(want) if want.isdecimal() and len(want) < 16 else -1)
        except weather.BadPlace as e:
            return self.send(400, str(e))
        except weather.Changed:
            now = weather.places(self.hub.log.db(user))["version"]
            return self.send(412, "changed since you read it", headers={"ETag": f'"{now}"'})
        self.hub.weather_wanted.set()
        return self.send_json(kept, {"ETag": f'"{kept["version"]}"'})

    def do_PUT(self):
        if self.route() == "/api/weather/places":
            return self.put_places()
        if self.route() != "/api/rules":
            return self.send(404, "not found")
        user = self.who()
        if not user:
            return None
        doc = self.body()
        if doc is None:
            return None
        try:
            cleaned = rules.clean_rules(doc.get("rules") if isinstance(doc, dict) else None)
        except rules.BadRule as e:
            return self.send(400, str(e))
        want = (self.headers.get("If-Match") or "").strip().removeprefix("W/").strip('"')
        if not want:
            return self.send(428, "If-Match required")
        hub = self.hub
        with hub.rules_lock:
            cur = hub.read_rules(user)
            if want != str(cur["version"]):
                return self.send(412, "changed since you read it", headers={"ETag": f'"{cur["version"]}"'})
            version = cur["version"] + 1
            hub.write_rules(user, version, cleaned)
        return self.send_json({"ok": True, "rules": cleaned}, {"ETag": f'"{version}"'})

    def do_DELETE(self):
        if self.route() != "/api/session":
            return self.send(404, "not found")
        # Emptying the browser's cookie alone left any copy of it signing in for its full 30 days.
        self.hub.login.end_session(self.headers.get("Cookie"))
        return self.send(200, '{"ok":true}', "application/json",
                         {"Set-Cookie": login.session_cookie("", 0)})

    def serve_web(self, path):
        name = "index.html" if path in ("", "/") else path.lstrip("/")
        if not WEB_NAME.fullmatch(name) or ".." in name:
            return self.send(404, "not found")
        ctype = WEB_TYPES.get(os.path.splitext(name)[1])
        full = os.path.join(self.hub.web, name)
        if ctype is None or not os.path.isfile(full):
            return self.send(404, "not found")
        tag = etag_of(full)
        if self.headers.get("If-None-Match") == tag:
            return self.send(304, headers={"ETag": tag}, cache="no-cache")
        with open(full, "rb") as f:
            return self.send(200, f.read(), ctype, {"ETag": tag}, cache="no-cache")


class HubServer(ThreadingHTTPServer):
    """The server, quiet about callers that hang up. A connection reset or a broken pipe is the
    other end going away, mid-answer or between requests: one line says so. socketserver printed
    some 20 lines of traceback for each, which the monitor's log view showed as an error. Anything
    else is a fault here and keeps its traceback."""

    daemon_threads = True
    # Five, the default, is fewer than the files a page asks for together: the rest waited a second
    # for their next try, or were cut off.
    request_queue_size = 128

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionError, TimeoutError)):
            sys.stderr.write(f"{client_address[0]} connection dropped: {error!r}".translate(LOG_ESCAPES) + "\n")
            return
        super().handle_error(request, client_address)


def main():
    if sys.argv[1:2] == ["token"]:
        return tokens.cli(sys.argv[2:])
    if sys.argv[1:2] == ["health"]:
        return health.cli(sys.argv[2:])
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5238)
    p.add_argument("--data", required=True, help="where the hub's own records live")
    p.add_argument("--users", required=True, help="htpasswd file with bcrypt hashes")
    p.add_argument("--home", default="~", help="the folder holding the other services' data")
    p.add_argument("--web", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
    args = p.parse_args()
    data = os.path.expanduser(args.data)
    os.makedirs(data, mode=0o700, exist_ok=True)
    hub = Hub(data, os.path.expanduser(args.users), os.path.expanduser(args.home), os.path.expanduser(args.web))
    Handler.hub = hub
    Handler.watch = stuck.Watch()
    threading.Thread(target=Handler.watch.run, daemon=True).start()
    # `kill -USR1 <pid>` writes every thread's stack to the log, for a hub that's stuck elsewhere.
    faulthandler.register(signal.SIGUSR1, all_threads=True)
    threading.Thread(target=background, args=(hub,), daemon=True).start()
    weather.FORECASTS.keep_in(data)
    threading.Thread(target=weather_rounds, args=(hub,), daemon=True).start()
    threading.Thread(target=hub.monitor.run, daemon=True).start()
    srv = HubServer((args.host, args.port), Handler)
    sys.stderr.write(f"xrnhub on http://{args.host}:{args.port}, data in {data}\n")
    srv.serve_forever()


if __name__ == "__main__":
    main()
