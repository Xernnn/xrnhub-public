"""The Apps page: the catalogue, what's joined into it, and its endpoint."""
import base64
import gzip
import http.client
import json
import math
import os
import re
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

import bcrypt

import support
from support import USER, habit, make_loops, make_rule, write_json

import xrnhub
from hublib import apps, health, inventory, login, machine, watcher
from hublib.log import HubLog
from hublib.sources import Sources

PW = "correct horse"
NOW = int(datetime(2026, 11, 17, 12, 0, 0).timestamp())
# As GitHub has them on 2026-11-21: every repo but these six is public; xrnmark, started private on
# 2026-11-26, the seventh, and xrndrop, xrndoc and xrnlrn (xrndocs and xrncards until 2026-12-16), on
# 2026-12-10, xrntool and xrnwea on 2026-12-20, and xrnpi on
# 2026-12-23.
PRIVATE = {"xrnnote", "xrnimg", "xrnfit", "xrnlatro", "xrnhub", "home-server", "xrnmark", "xrndrop", "xrndoc", "xrnlrn",
           "xrntool", "xrnwea", "xrnpi"}
ANDROID = os.path.join(support.ROOT, "android", "app", "src", "main")
WEB = os.path.join(support.ROOT, "web")


def release_files(home, folder, phone=None, extension=None):
    top = os.path.join(home, folder, "data", "update")
    os.makedirs(top, exist_ok=True)
    if phone is not None:
        with open(os.path.join(top, "app.json"), "w", encoding="utf-8") as f:
            f.write(phone if isinstance(phone, str) else json.dumps(phone))
    if extension is not None:
        with open(os.path.join(top, "updates.xml"), "w", encoding="utf-8") as f:
            f.write("<?xml version='1.0' encoding='UTF-8'?>\n<gupdate xmlns='http://www.google.com/update2/response' "
                    "protocol='2.0'>\n  <app appid='abcdefghijklmnopabcdefghijklmnop'>\n    <updatecheck "
                    f"codebase='https://example.test/x.crx' version='{extension}' hash_sha256='00' />\n  </app>\n</gupdate>\n")


class Catalogue(unittest.TestCase):
    def test_there_are_twenty_seven_projects_each_once(self):
        self.assertEqual(len(apps.APPS), 27)
        self.assertEqual(len({a.name for a in apps.APPS}), 27)
        self.assertEqual(len({a.repo for a in apps.APPS}), 27)

    def test_xrnmail_runs_on_the_phone_too_and_shares_its_settings_through_its_own_service(self):
        # xrnmail-android (2026-11-26) is xrnmail on the phone, one project with the laptop app: the
        # card names both, the phone's package, and xrnmail-sync, which keeps no mail.
        mail = apps.BY_NAME["xrnmail"]
        self.assertEqual((mail.runs, mail.service, mail.holds, mail.package, mail.repo, mail.public),
                         (("Phone", "Laptop", "Server"), "xrnmail", "xrnmail", "com.xern.xrnmail", "xrnmail", True))
        self.assertEqual(machine.BY_NAME["xrnmail"][:6], ("xrnmail", "xrnmail-sync", 5243, "/health", "xrnmail-sync", True))

    def test_xrnmark_is_a_private_extension_with_a_service_of_its_own(self):
        # xrnmark (2026-11-26) syncs bookmarks and tabs between Zen and the phone's Quetta through
        # xrnmark-sync, which the monitor watches and may restart like the other sync services.
        mark = apps.BY_NAME["xrnmark"]
        self.assertEqual((mark.group, mark.runs, mark.service, mark.holds, mark.package, mark.web, mark.public),
                         ("focus", ("Browser", "Server"), "xrnmark", "xrnmark", None, None, False))
        self.assertEqual(apps.versions_of(mark), [{"on": None, "version": "0.3.2"}])
        self.assertEqual(machine.BY_NAME["xrnmark"][:7],
                         ("xrnmark", "xrnmark-sync", 5244, "/health", "xrnmark-sync", True, "xrnmark-sync.py"))

    def test_xrndrop_runs_on_both_devices_and_its_drops_are_never_opened(self):
        drop = apps.BY_NAME["xrndrop"]
        self.assertEqual((drop.group, drop.runs, drop.service, drop.holds, drop.package, drop.web, drop.public),
                         ("focus", ("Phone", "Laptop", "Server"), "xrndrop", "xrndrop", "com.xern.xrndrop", None, False))
        self.assertEqual(machine.BY_NAME["xrndrop"][:7],
                         ("xrndrop", "xrndrop-sync", 5246, "/health", "xrndrop-sync", True, "xrndrop-sync.py"))
        self.assertIn("xrndrop", watcher.service_names()["logs"])
        self.assertIn("xrndrop", inventory.BY_FILES, "a drop is sealed: counted by its files, never read")

    def test_xrndoc_and_xrnlrn_run_on_the_phone_with_a_page_each(self):
        for name, group, port in (("xrndoc", "life", 5247), ("xrnlrn", "time", 5248)):
            app = apps.BY_NAME[name]
            self.assertEqual((app.group, app.runs, app.service, app.holds, app.package, app.web, app.public),
                             (group, ("Phone", "Laptop", "Server"), name, name, f"com.xern.{name}", f"/{name}/", False))
            self.assertEqual(machine.BY_NAME[name][:7],
                             (name, f"{name}-sync", port, "/health", f"{name}-sync", True, f"{name}-sync.py"))
            self.assertIn(name, watcher.service_names()["logs"])
        self.assertIn("xrndoc", inventory.BY_FILES, "a paper is sealed: counted by its files, never read")

    def test_xrndoc_and_xrnlrn_go_by_their_new_names_and_their_cards_know_the_old_apps(self):
        # xrndocs and xrncards until 2026-12-16. Each installs as a new app beside the old one until
        # its first sync, so its row names the old package too.
        doc, lrn = apps.BY_NAME["xrndoc"], apps.BY_NAME["xrnlrn"]
        self.assertEqual(apps.catalogue_row(doc) | {"versions": None}, {
            "name": "xrndoc", "group": "life", "runs": ["Phone", "Laptop", "Server"], "repo": "xrndoc",
            "repoUrl": "https://github.com/Xernnn/xrndoc",
            "repos": [{"on": None, "repo": "xrndoc", "url": "https://github.com/Xernnn/xrndoc"}],
            "public": False, "logo": "apps/xrndoc.svg", "service": "xrndoc", "server": "xrndoc",
            "package": "com.xern.xrndoc", "oldPackage": "com.xern.xrndocs", "web": "/xrndoc/", "versions": None,
        })
        self.assertEqual((lrn.repo, lrn.logo, lrn.service, lrn.holds, lrn.web, lrn.package, lrn.old_package),
                         ("xrnlrn", "apps/xrnlrn.svg", "xrnlrn", "xrnlrn", "/xrnlrn/", "com.xern.xrnlrn", "com.xern.xrncards"))
        self.assertEqual([a.name for a in apps.APPS if a.old_package], ["xrnlrn", "xrndoc"])
        self.assertIsNone(apps.catalogue_row(apps.BY_NAME["xrnrule"])["oldPackage"])

    def test_xrnwal_has_a_laptop_page_of_its_own_numbered_apart_from_the_phone_app(self):
        # Phone only until 16 Dec 2026, when xrnwal-sync began to serve its own page, which the hub
        # window shows as the Wallet.
        wal = apps.BY_NAME["xrnwal"]
        self.assertEqual((wal.group, wal.runs, wal.service, wal.holds, wal.package, wal.web, wal.public),
                         ("life", ("Phone", "Laptop", "Server"), "xrnwal", "xrnwal", "com.xern.xrnwal", "/xrnwal/", True))
        self.assertEqual(apps.versions_of(wal), [{"on": "Phone", "version": "2.6.0"}, {"on": "Laptop", "version": "0.8.0"}])
        row = apps.catalogue_row(wal)
        self.assertEqual((row["runs"], row["web"], row["oldPackage"]), (["Phone", "Laptop", "Server"], "/xrnwal/", None))

    def test_xrnmoni_runs_on_the_childs_devices_with_its_hub_on_the_server(self):
        # Parked until 27 Nov 2026, when it was deployed for the owner's child: an agent on the
        # laptop and the phone, an extension, and its hub on the home server (port 5245, /xrnmoni).
        moni = apps.BY_NAME["xrnmoni"]
        self.assertEqual((moni.runs, moni.service, moni.holds, moni.web),
                         (("Phone", "Laptop", "Browser", "Server"), "xrnmoni", "xrnmoni", "/xrnmoni/"))
        self.assertIsNone(moni.package, "it runs on the child's phone, not on the one the hub app is on")
        self.assertEqual(apps.versions_of(moni), [{"on": "Phone", "version": "0.2.4"}, {"on": "Laptop", "version": "1.2.3"}, {"on": "Browser", "version": "1.2.3"}])
        self.assertEqual(machine.BY_NAME["xrnmoni"][:7], ("xrnmoni", "xrnmoni", 5245, "/health", "xrnmoni", True, "xrnmoni.py"))
        self.assertIn("xrnmoni", watcher.service_names()["charts"])
        self.assertIn("xrnmoni", inventory.BY_FILES, "the child's screen time is counted by its files, never read")

    def test_xrnzic_is_two_public_forks_the_server_has_no_part_in(self):
        zic = apps.BY_NAME["xrnzic"]
        self.assertEqual((zic.group, zic.runs, zic.service, zic.holds, zic.kept_by, zic.package, zic.public),
                         ("play", ("Phone", "Laptop"), None, None, None, "com.xern.xrnzic", True))
        self.assertEqual([r["repo"] for r in apps.repos_of(zic)], ["xrnzic-android", "xrnzic"])

    def test_every_app_has_a_version_that_parses(self):
        # Most cards showed no version: only the update channels gave one (2026-11-26).
        for a in apps.APPS:
            with self.subTest(a.name):
                versions = apps.versions_of(a)
                if a.name == "home-server":  # notes and laptop scripts, numbered nowhere
                    self.assertEqual(versions, [])
                    continue
                self.assertTrue(versions)
                for v in versions:
                    self.assertTrue(apps.VERSION.fullmatch(v["version"]), v)
                    self.assertEqual(v["version"].count("."), 2, v)
                places = [v["on"] for v in versions]
                if places != [None]:
                    # Numbered apart only where the parts differ, each a place it runs, in the card's order.
                    self.assertGreater(len(places), 1)
                    self.assertGreater(len({v["version"] for v in versions}), 1)
                    self.assertEqual(places, [p for p in a.runs if p in places])

    def test_xrncal_lists_its_phone_app_its_package_and_both_repos(self):
        # xrncal-android (com.xern.xrncal) replaced One Calendar on the phone, and the card said only
        # Laptop and Server.
        cal = apps.BY_NAME["xrncal"]
        self.assertEqual((cal.runs, cal.package), (("Phone", "Laptop", "Server"), "com.xern.xrncal"))
        self.assertEqual(apps.versions_of(cal), [{"on": "Phone", "version": "1.16.0"}, {"on": "Laptop", "version": "1.11.0"}])
        self.assertEqual(apps.repos_of(cal), [
            {"on": "Phone", "repo": "xrncal-android", "url": "https://github.com/Xernnn/xrncal-android"},
            {"on": "Laptop", "repo": "xrncal-desktop", "url": "https://github.com/Xernnn/xrncal-desktop"},
        ])
        self.assertEqual(cal.repo, "xrncal-desktop")  # the repo it started in, for a phone app from before repos

    def test_each_repo_belongs_to_one_app_and_a_place_it_runs(self):
        every = [r["repo"] for a in apps.APPS for r in apps.repos_of(a)]
        self.assertEqual(len(every), len(set(every)))
        for a in apps.APPS:
            listed = apps.repos_of(a)
            self.assertIn(a.repo, [r["repo"] for r in listed], a.name)
            if a.repos:
                self.assertGreater(len(listed), 1, a.name)
                self.assertLessEqual({r["on"] for r in listed}, set(a.runs), a.name)
            else:
                self.assertEqual(listed, [{"on": None, "repo": a.repo, "url": apps.GITHUB + a.repo}], a.name)

    def test_the_hubs_own_version_is_its_phone_apps_and_its_laptop_windows(self):
        with open(os.path.join(support.ROOT, "android", "app", "build.gradle.kts"), encoding="utf-8") as f:
            phone = re.search(r'versionName = "([^"]+)"', f.read())[1]
        with open(os.path.join(support.ROOT, "desktop", "package.json"), encoding="utf-8") as f:
            laptop = json.load(f)["version"]
        # One number while they keep step, or one each.
        shown = {v["on"]: v["version"] for v in apps.versions_of(apps.BY_NAME["xrnhub"])}
        self.assertEqual((phone, laptop), (shown.get("Phone", shown.get(None)), shown.get("Laptop", shown.get(None))))

    def test_the_keyboard_the_monitor_and_the_game_are_listed(self):
        # xrnkey, xrnmoni and xrnlatro joined ~/Documents/Projects on 2026-11-20 and weren't on the page.
        key, moni, latro = (apps.BY_NAME[name] for name in ("xrnkey", "xrnmoni", "xrnlatro"))
        self.assertEqual((key.group, key.runs, key.package, key.public),
                         ("focus", ("Phone", "Laptop", "Server"), "com.xern.xrnkey", True))
        self.assertEqual((moni.group, moni.public), ("focus", True))
        self.assertEqual((latro.group, latro.runs, latro.public), ("play", ("Laptop",), False))
        for a in (key, moni, latro):
            self.assertEqual(a.logo, f"apps/{a.name}.svg")

    def test_xrnloop_and_xrnins_go_by_their_new_names(self):
        # xrnloops and xrninsta until 2026-11-30.
        loop, ins = apps.BY_NAME["xrnloop"], apps.BY_NAME["xrnins"]
        self.assertEqual(apps.catalogue_row(loop) | {"versions": None}, {
            "name": "xrnloop", "group": "time", "runs": ["Phone", "Laptop", "Server"], "repo": "xrnloop",
            "repoUrl": "https://github.com/Xernnn/xrnloop",
            "repos": [{"on": None, "repo": "xrnloop", "url": "https://github.com/Xernnn/xrnloop"}],
            "public": True, "logo": "apps/xrnloop.svg", "service": "xrnloop", "server": "xrnloop",
            "package": "com.xern.xrnloop", "oldPackage": None, "web": "/xrnloop/", "versions": None,
        })
        self.assertEqual((ins.repo, ins.logo, ins.service, ins.holds, ins.web, ins.package),
                         ("xrnins", "apps/xrnins.svg", "xrnins", "xrnins", "/xrnins/", None))

    def test_every_project_sits_in_a_group_and_no_group_is_empty(self):
        groups = [g.id for g in apps.GROUPS]
        self.assertEqual(len(groups), len(set(groups)))
        self.assertEqual({a.group for a in apps.APPS}, set(groups))

    def test_each_runs_somewhere_it_can(self):
        for a in apps.APPS:
            self.assertTrue(a.runs, a.name)
            self.assertLessEqual(set(a.runs), set(apps.RUNS_ON), a.name)
            self.assertEqual(len(a.runs), len(set(a.runs)), a.name)

    def test_the_public_ones_are_the_public_repos(self):
        # xrnloop, xrnrule, xrnwal, xrnmail, xrnsheet and xrnins went public on 2026-11-21, and
        # their cards still said "Private repo".
        self.assertEqual({a.repo for a in apps.APPS if not a.public}, PRIVATE)

    def test_an_app_with_a_server_has_a_service_the_monitor_watches(self):
        for a in apps.APPS:
            if a.service:
                self.assertIn(a.service, machine.BY_NAME, a.name)
                self.assertIn("Server", a.runs, a.name)
        watched = {s.name for s in machine.SERVICES if s.port}
        self.assertEqual({a.service for a in apps.APPS if a.service}, watched)

    def test_every_app_on_the_server_names_the_service_it_talks_to(self):
        for a in apps.APPS:
            if "Server" in a.runs:
                self.assertIn(apps.server_of(a), machine.BY_NAME, a.name)
            else:
                self.assertIsNone(apps.server_of(a), a.name)
            if a.kept_by:  # kept by another service only when it has none of its own
                self.assertIsNone(a.service, a.name)
        self.assertEqual(apps.server_of(apps.BY_NAME["xrnfit"]), "xrnhub")
        self.assertEqual(apps.server_of(apps.BY_NAME["xrntool"]), "xrnhub")
        self.assertEqual(apps.server_of(apps.BY_NAME["xrnwea"]), "xrnhub")
        self.assertEqual(apps.server_of(apps.BY_NAME["xrnpi"]), "xrnhub")
        # The keyboard has no network: the hub keeps its releases and its words.
        self.assertEqual(apps.server_of(apps.BY_NAME["xrnkey"]), "xrnhub")

    def test_every_logo_is_in_the_page(self):
        for a in apps.APPS:
            self.assertTrue(os.path.isfile(os.path.join(WEB, a.logo)), a.logo)
            self.assertTrue(xrnhub.WEB_NAME.fullmatch(a.logo), a.logo)

    def test_every_project_has_a_logo_in_the_phone_app(self):
        for a in apps.APPS:
            name = a.name.replace("-", "_")
            self.assertTrue(os.path.isfile(os.path.join(ANDROID, "res", "drawable-nodpi", f"logo_{name}.png")), a.name)

    def test_the_phone_app_may_look_up_every_other_package(self):
        # Android 11 on hides other apps' packages from an app that doesn't name them.
        with open(os.path.join(ANDROID, "AndroidManifest.xml"), encoding="utf-8") as f:
            manifest = f.read()
        queries = re.search(r"<queries>(.*?)</queries>", manifest, re.S)
        self.assertIsNotNone(queries)
        named = set(re.findall(r'<package android:name="([\w.]+)"', queries[1]))
        # A renamed app's old package too, while the phone may have it beside the new one.
        packages = {p for a in apps.APPS for p in (a.package, a.old_package) if p}
        self.assertEqual(named, packages - {"com.xern.xrnhub"})
        self.assertLessEqual({"com.xern.xrndocs", "com.xern.xrncards"}, named)

    def test_packages_are_the_familys_ids(self):
        for a in apps.APPS:
            if a.package:
                self.assertEqual(a.package, f"com.xern.{a.name}")
                self.assertIn("Phone", a.runs, a.name)

    def test_web_pages_are_on_this_host(self):
        for a in apps.APPS:
            if a.web:
                self.assertRegex(a.web, r"^/xrn[a-z]+/$")
                self.assertEqual(a.web, f"/{a.service}/")



def _hex_rgb(value):
    return [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def _linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _contrast(a, b):
    def lum(value):
        r, g, b_ = (_linear(c) for c in _hex_rgb(value))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b_
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _oklch(value):
    r, g, b = (_linear(c) for c in _hex_rgb(value))
    l_, m, s = (x ** (1 / 3) for x in (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b,
                                        0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b,
                                        0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b))
    L = 0.2104542553 * l_ + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l_ - 2.4285922050 * m + 0.4505937099 * s
    b_ = 0.0259040371 * l_ + 0.7827717662 * m - 0.8086757660 * s
    return L, (a * a + b_ * b_) ** 0.5, math.degrees(math.atan2(b_, a)) % 360


class ChartColours(unittest.TestCase):
    """A service's line and bars are in its tile's colour, on the web page and in the phone app."""

    @classmethod
    def setUpClass(cls):
        def read(*parts):
            with open(os.path.join(support.ROOT, *parts), encoding="utf-8") as f:
                return f.read()
        css = read("web", "style.css")
        light, dark = css.split("@media (prefers-color-scheme: dark)", 1)
        token = r"(--[\w-]+):\s*(#[0-9a-fA-F]{6});"
        cls.light = {k: v.upper() for k, v in re.findall(token, light)}
        cls.dark = {**cls.light, **{k: v.upper() for k, v in re.findall(token, dark.split("\n}\n", 1)[0])}}
        logos = re.search(r"const LOGOS = \{(.*?)\};", read("web", "serverkit.js"), re.S)[1]
        cls.logos = dict(re.findall(r'(\w+): "([^"]+)"', logos))
        colors = re.search(r"const COLORS = \{(.*?)\};", read("web", "charts.js"), re.S)[1]
        cls.web = dict(re.findall(r'(\w+): "var\((--[\w-]+)\)"', colors))
        theme = read("android", "app", "src", "main", "java", "com", "xern", "xrnhub", "ui", "Theme.kt")
        pair = r"ServiceColor\(Color\(0xFF(\w{6})\)(?:, Color\(0xFF(\w{6})\))?\)"
        system = re.search(r"SYSTEM_COLOR = " + pair, theme)
        cls.phone = {name: ("#" + lt, "#" + (dk or lt)) for name, lt, dk in re.findall(r'"(\w+)" to ' + pair, theme)}
        cls.phone.update({name: ("#" + system[1], "#" + (system[2] or system[1]))
                          for name in re.findall(r'"(\w+)" to SYSTEM_COLOR', theme)})

    def tile(self, name):
        with open(os.path.join(WEB, self.logos[name]), encoding="utf-8") as f:
            return re.search(r'<rect [^>]*fill="(#[0-9A-Fa-f]{6})"', f.read())[1].upper()

    def test_every_service_the_monitor_watches_has_a_tile_and_a_colour(self):
        for name in [s.name for s in machine.SERVICES] + ["xrnfit"]:
            self.assertIn(name, self.logos, name)
            self.assertIn(name, self.web, name)
            self.assertIn(name, self.phone, name)

    def test_each_service_draws_in_its_tiles_colour(self):
        for name, token in self.web.items():
            with self.subTest(name):
                self.assertEqual(self.light[token], self.tile(name))
                self.assertEqual(self.phone[name][0], self.tile(name))

    def test_in_dark_mode_each_is_a_lighter_step_of_its_tile_readable_on_the_card(self):
        card = self.dark["--surface"]
        for name, token in self.web.items():
            with self.subTest(name):
                shade, tile = self.dark[token], self.tile(name)
                self.assertEqual(self.phone[name][1], shade)
                self.assertGreaterEqual(_contrast(shade, card), 3.0)
                (l1, c1, h1), (l2, _, h2) = _oklch(tile), _oklch(shade)
                self.assertGreaterEqual(l2, l1 - 0.005)
                if c1 > 0.05:
                    self.assertLess(abs((h2 - h1 + 180) % 360 - 180), 4)


    def test_the_hubs_own_colour_is_its_slate_tile(self):
        # Where the colour stands for the hub: the installed page's colour and the phone's notifications.
        slate = self.tile("xrnhub")
        with open(os.path.join(WEB, "manifest.webmanifest"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["theme_color"].upper(), slate)
        watch = os.path.join(ANDROID, "java", "com", "xern", "xrnhub", "data", "Watch.kt")
        with open(watch, encoding="utf-8") as f:
            self.assertEqual("#" + re.search(r"SLATE = 0xFF(\w{6})", f.read())[1].upper(), slate)

    def test_a_lone_series_stays_a_dark_neutral_that_reads_on_the_meters_tracks(self):
        # It stands for no app, and the hub's light slate is under 3:1 on the --surface-2 tracks.
        self.assertLess(_contrast(self.tile("xrnhub"), self.light["--surface-2"]), 3)
        self.assertGreaterEqual(_contrast(self.light["--series"], self.light["--surface-2"]), 4.5)
        self.assertGreaterEqual(_contrast(self.dark["--series"], self.dark["--surface-2"]), 3)

class ServiceLists(unittest.TestCase):
    """The Server page's charts and log picker list what the monitor watches, as the server says."""

    def test_every_service_is_charted_and_its_log_can_be_picked(self):
        names = watcher.service_names()
        with_port = [s.name for s in machine.SERVICES if s.port]
        self.assertEqual(sorted(names["charts"]), sorted(with_port + ["xrnfit"]))
        logged = [s.name for s in machine.SERVICES if s.name != "tailscale"]
        self.assertEqual(sorted(names["logs"]), sorted(logged + ["xrnfit"]))
        for name in ("xrnimg", "xrnnote", "xrnmail", "xrnmark"):  # missing from both until 27 Nov
            self.assertIn(name, names["charts"])
            self.assertIn(name, names["logs"])
        # xrnfit is kept by the hub, so it follows it, as on the Services page.
        self.assertEqual(names["logs"][names["logs"].index("xrnhub") + 1], "xrnfit")
        self.assertEqual(names["logs"][-1], "ssh")

    def test_a_service_added_to_the_monitor_appears_by_itself(self):
        added = machine.Service("xrnmoni", "xrnmoni", 5245, "/health", "xrnmoni", True, "xrnmoni.py")
        names = watcher.service_names((*machine.SERVICES, added))
        self.assertIn("xrnmoni", names["charts"])
        self.assertIn("xrnmoni", names["logs"])

    def test_the_web_page_keeps_no_list_of_its_own(self):
        for name in ("charts.js", "server-logs.js", "server-data.js", "server-traffic.js", "server.js"):
            with open(os.path.join(WEB, name), encoding="utf-8") as f:
                text = f.read()
            names = r'\s*"(?:calendar|ssh|xrn\w+)",'
            self.assertIsNone(re.search(r"\[" + names * 3, text), name)


class Releasing(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="xrnhub-releases-")
        self.addCleanup(shutil.rmtree, self.home)
        self.releases = apps.Releases(self.home)

    def test_a_phone_release_comes_from_app_json(self):
        release_files(self.home, "xrnrule-sync", phone={"versionCode": 16, "versionName": "0.2.16", "apk": "x.apk"})
        self.assertEqual(self.releases.of("xrnrule-sync"), [{"kind": "phone", "version": "0.2.16", "code": 16}])

    def test_an_extension_release_comes_from_updates_xml(self):
        release_files(self.home, "xrntube-sync", extension="2.1.10")
        self.assertEqual(self.releases.of("xrntube-sync"), [{"kind": "extension", "version": "2.1.10", "code": None}])

    def test_a_folder_can_hand_out_both(self):
        release_files(self.home, "xrnrule-sync", phone={"versionCode": 16, "versionName": "0.2.16"}, extension="2.3.6")
        self.assertEqual([r["kind"] for r in self.releases.of("xrnrule-sync")], ["phone", "extension"])

    def test_no_update_folder_is_no_release(self):
        self.assertEqual(self.releases.of("xrnwal-sync"), [])

    def test_a_renamed_service_hands_out_from_its_old_folder_until_its_deploy_moves_it(self):
        # xrndoc was xrndocs until 2026-12-16; its deploy moves ~/xrndocs-sync to ~/xrndoc-sync.
        release_files(self.home, "xrndocs-sync", phone={"versionCode": 3, "versionName": "0.1.2"})
        self.assertEqual(self.releases.of("xrndoc-sync"), [{"kind": "phone", "version": "0.1.2", "code": 3}])
        release_files(self.home, "xrndoc-sync", phone={"versionCode": 4, "versionName": "0.2.0"})
        self.assertEqual(self.releases.of("xrndoc-sync"), [{"kind": "phone", "version": "0.2.0", "code": 4}])

    def test_a_release_file_that_says_something_odd_is_left_out(self):
        for phone in ("not json", "[1, 2]", {"versionName": "<b>1</b>", "versionCode": 3}, {"versionName": 2},
                      {"versionName": "1.0-beta"}, {"versionName": "1." * 30}):
            with self.subTest(phone=phone):
                release_files(self.home, "a-sync", phone=phone)
                self.assertEqual(apps.Releases(self.home).of("a-sync"), [])
        for extension in ("2.1<script>", "", "1.2.3.4.5"):
            with self.subTest(extension=extension):
                release_files(self.home, "b-sync", extension=extension)
                self.assertEqual(apps.Releases(self.home).of("b-sync"), [])

    def test_a_code_that_isnt_a_whole_number_is_dropped_and_the_name_kept(self):
        for code in (True, "16", 1.5, -1, 2**40):
            release_files(self.home, "a-sync", phone={"versionName": "1.1.0", "versionCode": code})
            self.assertEqual(apps.Releases(self.home).of("a-sync"), [{"kind": "phone", "version": "1.1.0", "code": None}])

    def test_a_huge_file_isnt_read(self):
        release_files(self.home, "a-sync", phone=json.dumps({"versionName": "1.0", "pad": "x" * apps.MAX_RELEASE_BYTES}))
        self.assertEqual(self.releases.of("a-sync"), [])

    def test_a_new_release_is_read_again(self):
        release_files(self.home, "xrnhome-sync", phone={"versionCode": 7, "versionName": "1.1.0"})
        self.assertEqual(self.releases.of("xrnhome-sync")[0]["version"], "1.1.0")
        with mock.patch.object(apps, "phone_release", wraps=apps.phone_release) as parse:
            self.releases.of("xrnhome-sync")
            self.assertEqual(parse.call_count, 0)  # unchanged: not read again
        release_files(self.home, "xrnhome-sync", phone={"versionCode": 8, "versionName": "1.2.0"})
        later = time.time() + 5
        os.utime(os.path.join(self.home, "xrnhome-sync", "data", "update", "app.json"), (later, later))
        self.assertEqual(self.releases.of("xrnhome-sync")[0], {"kind": "phone", "version": "1.2.0", "code": 8})


def service_row(name, state="run", since=NOW - 86400, answers=True):
    return {"name": name, "state": state, "since": since, "answers": answers}


class Joining(unittest.TestCase):
    """The live part, from a watcher made up in place: what the monitor and inventory last saw."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="xrnhub-apps-")
        self.addCleanup(shutil.rmtree, self.root)
        self.home = os.path.join(self.root, "home")
        os.makedirs(self.home)
        self.log = HubLog(os.path.join(self.root, "data"))
        self.src = Sources(self.home, USER)
        self.page = apps.AppsPage(self.home, clock=lambda: NOW)
        days = [(datetime.fromtimestamp(NOW).date() - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
        self.watcher = SimpleNamespace(
            current={"services": [service_row(s.name) for s in machine.SERVICES]},
            data={
                "at": NOW - 120,
                "apps": [
                    {"name": "xrnloop", "records": 812, "unit": "check-ins"},
                    {"name": "xrnhome", "records": 30, "unit": "items"},
                    {"name": "calendar", "records": 70, "unit": "events"},
                ],
                "fed": {"days": days, "apps": {"xrnloop": [1] * 23 + [0, 2, 3, 0, 4, 5, 6]}},
                "backup": NOW - 5 * 3600,
            },
        )

    def build(self, owner=True):
        doc = self.page.build(USER, owner, self.watcher, self.log, self.src)
        return doc, {a["name"]: a for a in doc["apps"]}

    def test_the_answer_lists_every_project_in_its_groups(self):
        doc, _ = self.build()
        self.assertEqual([a["name"] for a in doc["apps"]], [a.name for a in apps.APPS])
        self.assertEqual([g["id"] for g in doc["groups"]], [g.id for g in apps.GROUPS])
        self.assertEqual(doc["counted"], NOW - 120)
        xrnhome = next(a for a in doc["apps"] if a["name"] == "xrnhome")
        self.assertEqual(xrnhome["repoUrl"], "https://github.com/Xernnn/xrnhome")
        self.assertTrue(xrnhome["public"])
        self.assertEqual(xrnhome["web"], "/xrnhome/")
        self.assertEqual(xrnhome["package"], "com.xern.xrnhome")
        self.assertEqual(xrnhome["versions"], [{"on": None, "version": "1.12.0"}])
        self.assertEqual(xrnhome["repos"], [{"on": None, "repo": "xrnhome", "url": "https://github.com/Xernnn/xrnhome"}])
        cal = next(a for a in doc["apps"] if a["name"] == "xrncal")
        self.assertEqual([(v["on"], v["version"]) for v in cal["versions"]], [("Phone", "1.16.0"), ("Laptop", "1.11.0")])
        self.assertEqual([r["repo"] for r in cal["repos"]], ["xrncal-android", "xrncal-desktop"])
        self.assertEqual(cal["repoUrl"], "https://github.com/Xernnn/xrncal-desktop")

    def test_a_service_is_up_only_while_it_runs_and_answers(self):
        self.watcher.current["services"] = [
            service_row("xrnloop"), service_row("xrnrule", state="down", since=NOW - 60),
            service_row("xrnhome", answers=False),
        ]
        _, by = self.build()
        self.assertTrue(by["xrnloop"]["up"])
        self.assertEqual(by["xrnloop"]["since"], NOW - 86400)
        self.assertFalse(by["xrnrule"]["up"])
        self.assertIsNone(by["xrnrule"]["since"])
        self.assertFalse(by["xrnhome"]["up"])  # running, but holding its port without answering
        self.assertIsNone(by["xrnwal"]["up"])  # the monitor hasn't said
        self.assertIsNone(by["xrnmail"]["up"])  # nothing on the server to be up

    def test_xrnfit_is_up_and_down_with_the_hub_that_keeps_its_data(self):
        self.watcher.current["services"] = [service_row("xrnhub", since=NOW - 7200), service_row("xrnwal")]
        _, by = self.build()
        self.assertEqual((by["xrnfit"]["server"], by["xrnfit"]["service"]), ("xrnhub", None))
        self.assertEqual(by["xrnwal"]["server"], "xrnwal")
        self.assertIsNone(by["xrnsheet"]["server"])
        self.assertTrue(by["xrnfit"]["up"])
        self.assertEqual(by["xrnfit"]["since"], NOW - 7200)
        self.watcher.current["services"] = [service_row("xrnhub", state="down")]
        _, by = self.build()
        self.assertFalse(by["xrnfit"]["up"])
        self.assertIsNone(by["xrnfit"]["since"])

    def test_what_each_holds_comes_from_the_inventory(self):
        _, by = self.build()
        self.assertEqual((by["xrnloop"]["records"], by["xrnloop"]["unit"]), (812, "check-ins"))
        self.assertEqual(by["xrnloop"]["week"], 20)  # the last seven days: 0 + 2 + 3 + 0 + 4 + 5 + 6
        self.assertEqual(by["xrncal"]["records"], 70)  # the monitor calls it calendar
        self.assertIsNone(by["xrnhome"]["week"])  # items carry no dates to count
        self.assertIsNone(by["xrnwal"]["records"])  # not in this sweep
        self.assertIsNone(by["xrnmail"]["records"])

    def test_xrnfits_records_show_once_the_inventory_counts_them(self):
        _, by = self.build()
        self.assertIsNone(by["xrnfit"]["records"])
        self.watcher.data["apps"].append({"name": "xrnfit", "records": 5120, "unit": "records"})
        self.watcher.data["fed"]["apps"]["xrnfit"] = [0] * 29 + [40]
        _, by = self.build()
        self.assertEqual((by["xrnfit"]["records"], by["xrnfit"]["unit"], by["xrnfit"]["week"]), (5120, "records", 40))

    def test_last_in_is_the_newest_thing_the_app_wrote_here(self):
        make_loops(self.home, [habit("a", "Gym")], [])
        loops = self.src.path("xrnloop", "loop.sqlite")
        os.utime(loops, (NOW - 3600, NOW - 3600))
        make_rule(self.home, {"blocks": {}})
        os.utime(self.src.path("xrnrule", "state.json"), (NOW - 7200, NOW - 7200))
        os.utime(self.src.path("xrnrule", "events.jsonl"), (NOW - 600, NOW - 600))
        support.make_calendar(self.home, "uni", [support.ics("UID:1", "DTSTART:20261117T090000", "SUMMARY:Lecture")])
        os.utime(os.path.join(self.src.calendar.root, "uni"), (NOW - 900, NOW - 900))
        _, by = self.build()
        self.assertEqual(by["xrnloop"]["lastIn"], NOW - 3600)
        self.assertEqual(by["xrnrule"]["lastIn"], NOW - 600)
        self.assertEqual(by["xrncal"]["lastIn"], NOW - 900)
        self.assertIsNone(by["xrnwal"]["lastIn"])

    def laptop_says(self, name, detail, at=NOW - 300):
        self.log.add(USER, [{"app": "xrnlaptop", "kind": f"state.version.{name}", "at": at * 1000, "detail": detail}])

    def test_the_laptop_says_which_version_is_installed_and_which_still_runs(self):
        self.laptop_says("xrncal", {"version": "1.2.0"}, at=NOW - 7200)
        self.laptop_says("xrncal", {"version": "1.3.0", "running": ["1.2.0", "1.3.0", "1.2.0"]})
        self.laptop_says("xrnhub", {"version": "1.1.4", "running": []})
        _, by = self.build()
        self.assertEqual(by["xrncal"]["laptop"], {"version": "1.3.0", "running": ["1.2.0"], "at": NOW - 300})
        self.assertEqual(by["xrnhub"]["laptop"], {"version": "1.1.4", "running": [], "at": NOW - 300})
        self.assertIsNone(by["xrnmail"]["laptop"])  # not heard from

    def test_a_laptop_report_is_read_only_for_apps_on_the_laptop_and_only_as_versions(self):
        self.laptop_says("xrnchips", {"version": "1.3.0"})  # a phone app: nothing on the laptop to say
        self.laptop_says("xrnsheet", {"version": "<b>9</b>", "running": ["x", 3]})
        self.laptop_says("xrnmail", {"version": None, "running": ["1.2.9"]})
        _, by = self.build()
        self.assertIsNone(by["xrnchips"]["laptop"])
        self.assertIsNone(by["xrnsheet"]["laptop"])
        self.assertEqual(by["xrnmail"]["laptop"], {"version": None, "running": ["1.2.9"], "at": NOW - 300})

    def test_a_version_report_is_no_sync(self):
        self.laptop_says("xrncal", {"version": "1.3.0"})
        _, by = self.build()
        self.assertIsNone(by["xrncal"]["lastIn"])

    def test_xrnmark_last_synced_when_a_browser_last_wrote_its_bookmarks_tabs_or_a_sent_tab(self):
        _, by = self.build()
        self.assertIsNone(by["xrnmark"]["lastIn"])
        for name, at in (("bookmarks.json", NOW - 7200), ("tabs.json", NOW - 60), ("sent.json", NOW - 3600)):
            write_json(self.src.path("xrnmark", name), {"version": 1})
            os.utime(self.src.path("xrnmark", name), (at, at))
        _, by = self.build()
        self.assertEqual(by["xrnmark"]["lastIn"], NOW - 60)

    def test_xrnnote_shows_its_files_and_when_they_last_changed_never_what_is_in_them(self):
        # Every note it holds is ciphertext, so the card has the inventory's count of files and the
        # times of notes.sqlite and its -wal: nothing read from inside them.
        self.watcher.data["apps"].append({"name": "xrnnote", "records": 41, "unit": "files"})
        notes = self.src.path("xrnnote", "notes.sqlite")
        os.makedirs(os.path.dirname(notes))
        for name, at in (("notes.sqlite", NOW - 7200), ("notes.sqlite-wal", NOW - 120)):
            with open(self.src.path("xrnnote", name), "wb") as f:
                f.write(b"\x01 made-up ciphertext")
            os.utime(self.src.path("xrnnote", name), (at, at))
        _, by = self.build()
        notes_app = by["xrnnote"]
        self.assertEqual((notes_app["records"], notes_app["unit"], notes_app["week"]), (41, "files", None))
        self.assertEqual(notes_app["lastIn"], NOW - 120)
        self.assertEqual((notes_app["service"], notes_app["web"], notes_app["package"]),
                         ("xrnnote", "/xrnnote/", "com.xern.xrnnote"))

    def test_an_app_with_no_server_of_its_own_is_heard_from_through_the_hub(self):
        self.log.add(USER, [{"app": "xrnmail", "kind": "batch", "at": (NOW - 300) * 1000, "value": 4}])
        health.write(self.log, USER, {"source": "xrnfit-watch", "upsert": [
            {"id": "s1", "kind": "steps", "start": (NOW - 7200) * 1000, "end": (NOW - 3600) * 1000, "value": 900},
        ]}, (NOW - 60) * 1000)
        _, by = self.build()
        self.assertEqual(by["xrnmail"]["lastIn"], NOW - 300)
        self.assertEqual(by["xrnfit"]["lastIn"], NOW - 60)
        self.assertIsNone(by["xrnsoc"]["lastIn"])

    def test_the_keyboard_is_heard_from_through_its_words(self):
        from hublib import keyboard

        keyboard.push(self.log.db(USER), {"base": 0, "changes": [["phở", 3, 1]]}, (NOW - 90) * 1000)
        _, by = self.build()
        self.assertEqual(by["xrnkey"]["lastIn"], NOW - 90)

    def test_the_piano_is_heard_from_through_its_recordings(self):
        from hublib import piano

        text = b"xrnpi 2\nA made-up tune\nwith piano\n0 60 80\n400 60 0\n"
        data = base64.b64encode(gzip.compress(text)).decode()
        piano.write(self.log.db(USER), {"id": "001700000000000", "data": data}, (NOW - 40) * 1000)
        _, by = self.build()
        self.assertEqual(by["xrnpi"]["lastIn"], NOW - 40)

    def test_the_keyboards_release_is_the_one_the_hub_keeps(self):
        data = os.path.join(self.root, "data")
        page = apps.AppsPage(self.home, clock=lambda: NOW, hub_data=data)
        build = lambda: {a["name"]: a for a in page.build(USER, True, self.watcher, self.log, self.src)["apps"]}
        self.assertEqual(build()["xrnkey"]["released"], [])
        write_json(os.path.join(data, "update", "xrnkey", "app.json"),
                   {"versionCode": 21, "versionName": "0.10.0", "apk": "xrnkey-21.apk", "size": 9, "sha256": "0" * 64})
        by = build()
        self.assertEqual(by["xrnkey"]["released"], [{"kind": "phone", "version": "0.10.0", "code": 21}])
        self.assertEqual(by["xrnfit"]["released"], [])  # kept by the hub too, with nothing released

    def test_the_home_server_card_shows_the_last_backup(self):
        _, by = self.build()
        self.assertEqual(by["home-server"]["backup"], NOW - 5 * 3600)
        self.assertIsNone(by["xrnhub"]["backup"])

    def test_releases_are_joined_by_service(self):
        release_files(self.home, "xrnrule-sync", phone={"versionCode": 16, "versionName": "0.2.16"}, extension="2.3.6")
        release_files(self.home, "xrntube-sync", extension="2.1.10")
        _, by = self.build()
        self.assertEqual([r["version"] for r in by["xrnrule"]["released"]], ["0.2.16", "2.3.6"])
        self.assertEqual(by["xrntube"]["released"], [{"kind": "extension", "version": "2.1.10", "code": None}])
        self.assertEqual(by["xrnloop"]["released"], [])
        self.assertEqual(by["xrnmail"]["released"], [])
        self.assertEqual(by["xrnmark"]["released"], [])
        release_files(self.home, "xrnmark-sync", extension="0.1.0")
        _, by = self.build()
        self.assertEqual(by["xrnmark"]["released"], [{"kind": "extension", "version": "0.1.0", "code": None}])

    def test_another_account_sees_the_catalogue_and_no_more(self):
        release_files(self.home, "xrnhome-sync", phone={"versionCode": 7, "versionName": "1.1.0"})
        doc, by = self.build(owner=False)
        self.assertFalse(doc["owner"])
        for row in doc["apps"]:
            for key in ("records", "unit", "week", "lastIn", "since", "backup", "laptop"):
                self.assertNotIn(key, row, row["name"])
        self.assertTrue(by["xrnloop"]["up"])
        self.assertEqual(by["xrnhome"]["released"][0]["version"], "1.1.0")
        self.assertEqual(by["xrnhome"]["versions"], [{"on": None, "version": "1.12.0"}])  # the catalogue's, for anyone

    def test_before_the_monitor_has_looked_everything_reads_as_unknown(self):
        self.watcher.current, self.watcher.data = {}, None
        doc, by = self.build()
        self.assertIsNone(doc["counted"])
        self.assertTrue(all(row["up"] is None for row in doc["apps"]))
        self.assertIsNone(by["xrnloop"]["records"])
        self.assertIsNone(by["home-server"]["backup"])

    def test_an_answer_is_kept_for_a_little_while(self):
        first = self.page.answer(USER, True, self.watcher, self.log, self.src)
        self.watcher.data["apps"][0]["records"] = 900
        self.assertIs(self.page.answer(USER, True, self.watcher, self.log, self.src), first)
        self.assertIsNot(self.page.answer(USER, False, self.watcher, self.log, self.src), first)
        with mock.patch.object(apps, "CACHE_S", 0):
            fresh = self.page.answer(USER, True, self.watcher, self.log, self.src)
        self.assertEqual(next(a for a in fresh["apps"] if a["name"] == "xrnloop")["records"], 900)


def at(hour, minute=0, day=17):
    """Epoch ms on a day around NOW, 2026-11-17 12:00."""
    return support.ms(2026, 11, day, hour, minute)


class FitCard(unittest.TestCase):
    """xrnfit's card on the Server page's Overview, which lists services and so had no place for it."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="xrnhub-fit-card-")
        self.addCleanup(shutil.rmtree, self.root)
        self.home = os.path.join(self.root, "home")
        os.makedirs(self.home)
        self.log = HubLog(os.path.join(self.root, "data"))
        self.src = Sources(self.home, USER)
        days = [(datetime.fromtimestamp(NOW).date() - timedelta(days=i)).isoformat() for i in range(29, -1, -1)]
        self.data = {"at": NOW - 120, "apps": [{"name": "xrnfit", "records": 9, "unit": "readings"}],
                     "fed": {"days": days, "apps": {"xrnfit": [5] * 23 + [0, 1, 2, 3, 4, 5, 40]}}}

    def send(self, source, records, received_s=NOW - 600):
        health.write(self.log, USER, {"source": source, "upsert": records}, received_s * 1000)

    def card(self, now=NOW, data=True):
        return apps.fit_card(self.log, USER, self.src, self.data if data else None, datetime.fromtimestamp(now))

    def stock(self):
        self.send("xrnfit-watch", [
            {"id": "s1", "kind": "steps", "start": at(9), "end": at(10), "value": 4200},
            {"id": "s2", "kind": "steps", "start": at(10), "end": at(11), "value": 1300},
            {"id": "n1", "kind": "sleep", "start": at(23, day=16), "end": at(6, 30)},
            {"id": "r1", "kind": "resting_heart_rate", "start": at(8), "value": 61},
            {"id": "o1", "kind": "spo2", "samples": [[at(4), 95], [at(5), 97]]},
            {"id": "t1", "kind": "stress", "samples": [[at(10, 30), 31]]},
        ])
        self.send("xrnfit-scale", [{"id": "w1", "kind": "weight", "start": at(7), "value": 78.4}], NOW - 300)

    def test_it_says_when_xrnfit_last_sent_as_its_apps_row_does(self):
        self.stock()
        card = self.card()
        page = apps.AppsPage(self.home, clock=lambda: NOW)
        watcher = SimpleNamespace(current={"services": []}, data=self.data)
        row = next(a for a in page.build(USER, True, watcher, self.log, self.src)["apps"] if a["name"] == "xrnfit")
        self.assertEqual(card["lastIn"], NOW - 300)
        self.assertEqual(card["lastIn"], row["lastIn"])
        self.assertEqual(card["week"], 55)  # the last seven days: 1 + 2 + 3 + 4 + 5 + 40 and a 0
        self.assertEqual(card["week"], row["week"])
        self.assertFalse(card["late"])

    def test_it_has_todays_figures_as_the_today_page_works_them_out(self):
        self.stock()
        card = self.card()
        self.assertEqual(card["day"], "2026-11-17")
        self.assertEqual(card["steps"], 5500)
        self.assertEqual(card["sleep"]["minutes"], 450)
        self.assertEqual(card["sleep"]["day"], "2026-11-17")
        self.assertEqual(card["resting"], {"day": "2026-11-17", "bpm": 61})
        self.assertEqual((card["weight"]["kg"], card["weight"]["at"]), (78.4, at(7)))
        self.assertEqual(card["spo2"], {"at": at(5), "percent": 97})
        self.assertEqual(card["stress"], {"at": at(10, 30), "level": 31})
        today = health.days(self.log.db(USER), "2026-11-17", "2026-11-17")["2026-11-17"]
        self.assertEqual(card["steps"], today["steps"])

    def test_before_the_day_starts_it_is_still_yesterdays_page(self):
        # 01:30 belongs to the day before, as on Today: the habit day starts at 03:00.
        self.send("xrnfit-watch", [{"id": "s1", "kind": "steps", "start": at(9, day=16), "end": at(10, day=16), "value": 800}],
                  NOW - 12 * 3600)
        card = self.card(now=NOW - 10 * 3600 - 1800)
        self.assertEqual((card["day"], card["steps"]), ("2026-11-16", 800))

    def test_it_is_late_once_nothing_has_come_in_for_six_hours(self):
        self.send("xrnfit-watch", [{"id": "s1", "kind": "steps", "start": at(5), "end": at(6), "value": 10}], NOW - 6 * 3600)
        self.assertFalse(self.card()["late"])
        self.assertTrue(self.card(now=NOW + 1)["late"])

    def test_an_event_from_xrnfit_counts_as_hearing_from_it_but_not_from_the_watch(self):
        self.send("xrnfit-watch", [{"id": "s1", "kind": "steps", "start": at(1), "end": at(2), "value": 10}], NOW - 8 * 3600)
        self.log.add(USER, [{"app": "xrnfit", "kind": "state.watch", "at": (NOW - 120) * 1000}])
        card = self.card()
        self.assertEqual(card["lastIn"], NOW - 120)
        self.assertTrue(card["late"])

    def test_the_phones_own_steps_dont_keep_a_dead_watch_green(self):
        # xrnfit also forwards the phone's step counter from Health Connect; with the watch link
        # dead those still arrived, and the Overview's xrnfit dot never turned amber.
        self.send("xrnfit-watch", [{"id": "s1", "kind": "steps", "start": at(1), "end": at(2), "value": 10}], NOW - 9 * 3600)
        self.send("com.android.healthconnect.phone", [{"id": "p1", "kind": "steps", "start": at(11), "end": at(11, 30), "value": 300}],
                  NOW - 120)
        self.send("xrnfit-scale", [{"id": "w1", "kind": "weight", "start": at(7), "value": 78.4}], NOW - 60)
        card = self.card()
        self.assertEqual((card["lastIn"], card["watchIn"]), (NOW - 60, NOW - 9 * 3600))
        self.assertTrue(card["late"])
        self.send("xrnfit-watch", [{"id": "s2", "kind": "steps", "start": at(11), "end": at(12), "value": 10}], NOW - 30)
        self.assertFalse(self.card()["late"])

    def test_without_a_watch_it_goes_by_whatever_xrnfit_sent(self):
        self.send("xrnfit-scale", [{"id": "w1", "kind": "weight", "start": at(7), "value": 78.4}], NOW - 60)
        card = self.card()
        self.assertIsNone(card["watchIn"])
        self.assertFalse(card["late"])
        self.assertTrue(self.card(now=NOW + 6 * 3600)["late"])

    def test_with_nothing_ever_sent_it_says_so_and_is_not_late(self):
        self.data["fed"]["apps"] = {}
        card = self.card()
        self.assertIsNone(card["lastIn"])
        self.assertFalse(card["late"])
        self.assertEqual(card["week"], 0)  # counted, and none came
        for key in ("steps", "sleep", "resting", "weight", "spo2", "stress"):
            self.assertIsNone(card[key], key)

    def test_before_the_inventory_has_counted_the_week_is_unknown(self):
        self.stock()
        card = self.card(data=False)
        self.assertIsNone(card["week"])
        self.assertEqual(card["lastIn"], NOW - 300)


class Endpoint(unittest.TestCase):
    """/api/apps over HTTP, on a made-up phone the monitor has looked at once."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="xrnhub-apps-routes-")
        cls.phone = support.FakePhone(os.path.join(cls.folder, "phone"))
        for i, service in enumerate(machine.SERVICES):
            cls.phone.service(service.runit, 100 + i, since=time.time() - 3600)
        cls.phone.supervised(machine.SERVICES)
        make_loops(cls.phone.home, [habit("a", "Gym")], [("a", datetime.now().date().isoformat(), 2)])
        make_rule(cls.phone.home, {"blocks": {}, "settings": {"overridePhrase": "secret sentence"}})
        write_json(os.path.join(cls.phone.home, "xrnwal-sync", "data", "users", USER, "state.json"),
                   {"version": 1, "data": {"bills": [{"atMillis": int(time.time() * 1000)}], "pinHash": "secret-hash"}})
        release_files(cls.phone.home, "xrnrule-sync", phone={"versionCode": 16, "versionName": "0.2.16"}, extension="2.3.6")
        cls.users = os.path.join(cls.folder, "users")
        hashed = bcrypt.hashpw(PW.encode(), bcrypt.gensalt(4)).decode()
        with open(cls.users, "w") as f:
            f.write(f"{USER}:{hashed}\nguest:{hashed}\n")
        cls.hub = xrnhub.Hub(os.path.join(cls.folder, "data"), cls.users, cls.phone.home, WEB, machine=cls.phone.machine())
        login.FAIL_DELAY_S = 0
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), xrnhub.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        now = cls.hub.monitor.clock()
        cls.hub.monitor.minute_tick(now)
        cls.hub.monitor.sweep(now)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.hub.monitor.store.db.close()
        shutil.rmtree(cls.folder)

    def setUp(self):
        xrnhub.Handler.hub = self.hub

    def call(self, path, user=USER):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        if user:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{PW}".encode()).decode()
        conn.request("GET", path, headers=headers)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        return res.status, data

    def test_it_needs_a_login(self):
        self.assertEqual(self.call("/api/apps", user=None)[0], 401)

    def test_it_answers_with_or_without_the_prefix(self):
        for path in ("/api/apps", "/xrnhub/api/apps"):
            status, body = self.call(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(len(json.loads(body)["apps"]), 27, path)

    def test_the_owner_sees_the_live_state(self):
        by = {a["name"]: a for a in json.loads(self.call("/api/apps")[1])["apps"]}
        self.assertTrue(by["xrnloop"]["up"])
        self.assertIsNotNone(by["xrnloop"]["since"])
        self.assertEqual((by["xrnloop"]["records"], by["xrnloop"]["unit"]), (1, "check-ins"))
        self.assertEqual(by["xrnloop"]["week"], 1)
        self.assertEqual(by["xrnwal"]["records"], 1)
        self.assertIsNotNone(by["xrnwal"]["lastIn"])
        self.assertEqual([r["version"] for r in by["xrnrule"]["released"]], ["0.2.16", "2.3.6"])
        self.assertEqual([(v["on"], v["version"]) for v in by["xrnrule"]["versions"]], [("Phone", "0.16.0"), ("Laptop", "0.17.0"), ("Browser", "2.6.0")])
        self.assertIsNone(by["xrnhub"]["records"])  # its own records belong to the apps that send them

    def test_a_second_account_sees_no_live_state(self):
        status, body = self.call("/api/apps", user="guest")
        self.assertEqual(status, 200)
        row = next(a for a in json.loads(body)["apps"] if a["name"] == "xrnloop")
        self.assertTrue(row["up"])
        self.assertNotIn("records", row)

    def test_nothing_private_leaves_with_it(self):
        body = self.call("/api/apps")[1]
        for secret in (b"secret sentence", b"secret-hash", self.phone.home.encode()):
            self.assertNotIn(secret, body)

    def test_every_logo_is_served(self):
        for a in apps.APPS:
            self.assertEqual(self.call(f"/{a.logo}", user=None)[0], 200, a.logo)


if __name__ == "__main__":
    unittest.main()
