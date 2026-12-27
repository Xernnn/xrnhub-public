"""xrnkey through the hub: its releases and its personal words (hublib/keyboard.py). Every word here is
made up."""
import base64
import hashlib
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest

import bcrypt

import support
from support import USER

import xrnhub
from hublib import keyboard, login
from hublib.log import HubLog

PW = "correct horse"
OTHER = "visitor"
NOW = 1_800_000_000_000


class Merging(unittest.TestCase):
    """What a row becomes: the device's value when it saw the row, a merge when someone else wrote it."""

    def test_a_new_key_is_taken_as_sent(self):
        self.assertEqual(keyboard.merged(None, 3.0, 10, 0), (3.0, 10))
        self.assertEqual(keyboard.merged(None, None, 10, 0), (None, 10))

    def test_a_device_that_saw_the_row_replaces_it_so_counts_can_fall_and_words_go(self):
        self.assertEqual(keyboard.merged((5.0, 10, 7), 4.5, 20, 7), (4.5, 20))  # the phone's monthly fade
        self.assertEqual(keyboard.merged((5.0, 10, 7), None, 20, 9), (None, 20))  # deleted
        self.assertEqual(keyboard.merged((None, 10, 7), 2.0, 20, 7), (2.0, 20))  # typed again after a deletion

    def test_two_devices_counting_at_once_keep_the_larger(self):
        self.assertEqual(keyboard.merged((5.0, 30, 8), 3.0, 20, 7), (5.0, 30))
        self.assertEqual(keyboard.merged((2.0, 30, 8), 3.0, 20, 7), (3.0, 30))

    def test_a_deletion_against_a_count_goes_to_the_later(self):
        self.assertEqual(keyboard.merged((5.0, 30, 8), None, 20, 7), (5.0, 30))
        self.assertEqual(keyboard.merged((5.0, 10, 8), None, 20, 7), (None, 20))
        self.assertEqual(keyboard.merged((None, 30, 8), 3.0, 20, 7), (None, 30))
        self.assertEqual(keyboard.merged((None, 10, 8), 3.0, 20, 7), (3.0, 20))
        self.assertEqual(keyboard.merged((None, 20, 8), 3.0, 20, 7), (3.0, 20))  # a tie keeps the word

    def test_a_first_sync_adds_but_never_brings_a_deletion_back(self):
        # at 0 and base 0: a phone that lost its words, or a hub app installed again.
        self.assertEqual(keyboard.merged((None, 10, 8), 3.0, 0, 0), (None, 10))
        self.assertEqual(keyboard.merged((2.0, 10, 8), 3.0, 0, 0), (3.0, 10))
        self.assertEqual(keyboard.merged((4.0, 10, 8), 3.0, 0, 0), (4.0, 10))


class Store(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="xrnhub-keyboard-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.db = HubLog(self.folder).db(USER)

    def push(self, base, *changes, now=NOW):
        return keyboard.push(self.db, {"base": base, "changes": [list(c) for c in changes]}, now)

    def test_the_phone_and_the_laptop_end_up_with_the_union(self):
        first = self.push(0, ("phở", 3, 0), ("ăn phở", 2, 0))  # the phone's first sync
        self.assertEqual(first, {"from": 0, "seq": 2})
        laptop = keyboard.pull(self.db, 0)
        self.assertEqual(laptop["words"], [["phở", 3.0, 0], ["ăn phở", 2.0, 0]])
        self.assertEqual((laptop["seq"], laptop["next"], laptop["more"]), (2, 2, False))
        self.push(2, ("bún", 9, NOW - 5))  # the laptop adds one, having seen both
        phone = keyboard.pull(self.db, 2)
        self.assertEqual(phone["words"], [["bún", 9.0, NOW - 5]])

    def test_a_word_removed_on_one_device_goes_everywhere(self):
        self.push(0, ("phở", 3, 0), ("bún", 2, 0))
        self.push(2, ("phở", None, NOW - 10))
        self.assertEqual(keyboard.pull(self.db, 2)["words"], [["phở", None, NOW - 10]])
        self.assertEqual(keyboard.held(self.db), 1)
        # A device that still has it and hasn't heard counts it again: the deletion is later, and wins.
        self.push(2, ("phở", 5, NOW - 20))
        self.assertEqual(keyboard.pull(self.db, 0)["words"][-1], ["phở", None, NOW - 10])

    def test_both_sides_changing_one_word_keep_the_larger_count(self):
        self.push(0, ("phở", 3, 0))
        self.push(1, ("phở", 7, NOW - 10))  # the laptop
        answer = self.push(1, ("phở", 4, NOW - 5))  # the phone, which hadn't seen the laptop's 7
        self.assertEqual(answer["from"], 2)  # someone wrote after its base: it has to read back
        self.assertEqual(keyboard.pull(self.db, 1)["words"], [["phở", 7.0, NOW - 5]])

    def test_a_change_that_changes_nothing_takes_no_number(self):
        self.push(0, ("phở", 3, 5))
        self.assertEqual(self.push(1, ("phở", 3, 5)), {"from": 1, "seq": 1})

    def test_a_time_in_the_future_counts_as_now(self):
        self.push(0, ("phở", 3, NOW + 86_400_000))
        self.assertEqual(keyboard.pull(self.db, 0)["words"], [["phở", 3.0, NOW]])

    def test_a_page_at_a_time(self):
        self.push(0, *[(f"từ{i}", 2, 0) for i in range(7)])
        page = keyboard.pull(self.db, 0, limit=3)
        self.assertEqual(([w[0] for w in page["words"]], page["next"], page["more"]), (["từ0", "từ1", "từ2"], 3, True))
        page = keyboard.pull(self.db, 6, limit=3)
        self.assertEqual(([w[0] for w in page["words"]], page["next"], page["more"]), (["từ6"], 7, False))
        self.assertEqual(keyboard.pull(self.db, 7), {"seq": 7, "next": 7, "more": False, "words": []})

    def test_only_what_the_keyboard_learns_gets_in(self):
        good = ["phở", "ăn phở", "<s> phở", "<p> bún", "<num> phở", "x" * 64]
        for key in good:
            self.assertEqual(keyboard.clean_key(key), key)
        bad = ["", "<s>", "<unk>", "<unk> phở", "phở <num>", "a b c", " phở", "phở ", "a\tb", "a\nb", "#phở", "x" * 65, "phở <s>", 3, None]
        for key in bad:
            with self.assertRaises(keyboard.BadWords, msg=repr(key)):
                keyboard.clean_key(key)

    def test_a_bad_change_refuses_the_whole_push(self):
        bodies = [
            None, [], {"changes": [["phở", 1, 0]]}, {"base": -1, "changes": [["phở", 1, 0]]},
            {"base": True, "changes": [["phở", 1, 0]]}, {"base": 0, "changes": []},
            {"base": 0, "changes": [["phở", 1]]}, {"base": 0, "changes": [["phở", 0, 0]]},
            {"base": 0, "changes": [["phở", -2, 0]]}, {"base": 0, "changes": [["phở", 2e9, 0]]},
            {"base": 0, "changes": [["phở", float("nan"), 0]]}, {"base": 0, "changes": [["phở", True, 0]]},
            {"base": 0, "changes": [["phở", 1, -1]]}, {"base": 0, "changes": [["phở", 1, 1.5]]},
            {"base": 0, "changes": [["bún", 1, 0], ["a b c", 1, 0]]},
            {"base": 0, "changes": [["phở", 1, 0]] * (keyboard.MAX_CHANGES + 1)},
        ]
        for body in bodies:
            with self.assertRaises(keyboard.BadWords, msg=repr(body)[:80]):
                keyboard.push(self.db, body, NOW)
        self.assertEqual(keyboard.held(self.db), 0)


class MassDeletions(unittest.TestCase):
    """One emptied word file on a device must not delete the words everywhere (Do first #4)."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="xrnhub-keyboard-mass-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.db = HubLog(self.folder).db(USER)

    def push(self, base, changes, now=NOW, **extra):
        return keyboard.push(self.db, {"base": base, "changes": [list(c) for c in changes], **extra}, now)

    def words(self, n):
        self.push(0, [(f"từ{i}", 2, 0) for i in range(n)])
        return keyboard.newest_seq(self.db)

    def test_an_emptied_file_deletes_nothing(self):
        base = self.words(100)
        with self.assertRaises(keyboard.TooManyDeletions) as refused:
            self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(100)])
        self.assertEqual((refused.exception.deleting, refused.exception.held, refused.exception.limit), (100, 100, 25))
        self.assertEqual(keyboard.held(self.db), 100)
        self.assertEqual(keyboard.newest_seq(self.db), base)  # nothing written, so nothing to read back

    def test_a_refused_push_applies_none_of_its_other_changes(self):
        base = self.words(100)
        with self.assertRaises(keyboard.TooManyDeletions):
            self.push(base, [("bún", 4, NOW - 1), *[(f"từ{i}", None, NOW - 1) for i in range(30)]])
        self.assertEqual(keyboard.pull(self.db, base)["words"], [])

    def test_a_few_deletions_go_through_however_few_words_there_are(self):
        base = self.words(3)
        self.push(base, [("từ0", None, NOW - 1), ("từ1", None, NOW - 1)])
        self.assertEqual(keyboard.held(self.db), 1)
        base = self.words(200)
        self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(20)])  # 20 of 200: at most 20, or a quarter
        self.assertEqual(keyboard.held(self.db), 180)

    def test_a_quarter_of_the_words_may_go_and_no_more(self):
        base = self.words(1000)
        with self.assertRaises(keyboard.TooManyDeletions):
            self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(251)])
        self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(250)])
        self.assertEqual(keyboard.held(self.db), 750)

    def test_a_round_split_into_parts_is_counted_whole_for_an_hour(self):
        # Both clients send at most 5000 changes a push, so a big emptied file comes in parts.
        base = self.words(1000)
        self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(200)])
        with self.assertRaises(keyboard.TooManyDeletions) as refused:
            self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(200, 400)], now=NOW + 60_000)
        self.assertEqual((refused.exception.deleting, refused.exception.held), (400, 1000))
        self.assertEqual(keyboard.held(self.db), 800)
        # An hour on, that first part is history: 200 of the 800 left is a quarter.
        self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(200, 400)], now=NOW + 3_601_000)
        self.assertEqual(keyboard.held(self.db), 600)

    def test_a_word_already_deleted_is_not_counted_again(self):
        base = self.words(40)
        self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(10)], clearAll=True)
        self.push(keyboard.newest_seq(self.db), [(f"từ{i}", None, NOW - 2) for i in range(40) if i < 10 or i == 39])
        self.assertEqual(keyboard.held(self.db), 29)

    def test_clear_all_deletes_every_word_and_doesnt_count_later(self):
        base = self.words(100)
        self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(100)], clearAll=True)
        self.assertEqual(keyboard.held(self.db), 0)
        self.push(keyboard.newest_seq(self.db), [(f"mới{i}", 2, NOW) for i in range(4)])
        self.push(keyboard.newest_seq(self.db), [("mới0", None, NOW + 1)], now=NOW + 1000)  # 1 of 4, not 101 of 104
        self.assertEqual(keyboard.held(self.db), 3)

    def test_clear_all_is_a_json_true_and_nothing_else(self):
        base = self.words(100)
        for flag in (1, "yes", None, [], {}):
            with self.assertRaises(keyboard.BadWords, msg=repr(flag)):
                self.push(base, [("từ0", None, NOW - 1)], clearAll=flag)
        with self.assertRaises(keyboard.TooManyDeletions):
            self.push(base, [(f"từ{i}", None, NOW - 1) for i in range(100)], clearAll=False)
        self.assertEqual(keyboard.held(self.db), 100)


class Tombstones(unittest.TestCase):
    """A deleted word was kept as a plain-text tombstone for good, in every backup (K6)."""

    DAY = 86_400_000

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="xrnhub-keyboard-purge-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.log = HubLog(self.folder)
        self.db = self.log.db(USER)

    def push(self, base, changes, now):
        return keyboard.push(self.db, {"base": base, "changes": [list(c) for c in changes]}, now)

    def keys(self):
        return {k for k, in self.db.execute("SELECT key FROM keyboard_words")}

    def test_a_deletion_older_than_90_days_goes_for_good(self):
        old = NOW - 100 * self.DAY
        self.push(0, [("tên riêng", 2, 0), ("phở", 3, 0), ("bún", 2, 0)], now=old)  # seq 1-3
        self.push(3, [("tên riêng", None, old)], now=old)  # seq 4
        self.push(4, [("bún", None, NOW - self.DAY)], now=NOW - self.DAY)  # seq 5, recent
        self.assertEqual(keyboard.purge(self.db, NOW), 1)
        self.assertEqual(self.keys(), {"phở", "bún"})
        self.assertEqual(keyboard.held(self.db), 1)
        self.assertEqual(keyboard.purge(self.db, NOW), 0)

    def test_a_cursor_from_before_the_purge_is_told_to_start_again(self):
        old = NOW - 100 * self.DAY
        self.push(0, [("phở", 3, 0), ("bún", 2, 0)], now=old)
        self.push(2, [("bún", None, old)], now=old)  # seq 3
        self.push(3, [("chè", 1, NOW - 1)], now=NOW - 1)  # seq 4
        keyboard.purge(self.db, NOW)
        for since in (1, 2):
            with self.assertRaises(keyboard.WordsPurged) as gone:
                keyboard.pull(self.db, since)
            self.assertEqual(gone.exception.purged, 3)
            with self.assertRaises(keyboard.WordsPurged):
                self.push(since, [("phở", 5, NOW)], now=NOW)
        # phở, from before the purged tombstone, moved above it: a first sync pages from 0 freely.
        self.assertEqual([w[0] for w in keyboard.pull(self.db, 0)["words"]], ["chè", "phở"])
        self.assertEqual(keyboard.pull(self.db, 4)["words"], [["phở", 3.0, 0]])
        self.assertEqual(self.push(0, [("phở", 4, 0)], now=NOW)["from"], 5)

    def test_the_numbers_never_go_back_when_the_newest_row_is_purged(self):
        old = NOW - 100 * self.DAY
        self.push(0, [("phở", 3, 0), ("bún", 2, 0)], now=old)
        self.push(2, [("bún", None, old)], now=old)  # seq 3, the newest
        self.db.execute("DELETE FROM keyboard_words WHERE key = 'phở'")
        self.db.commit()
        keyboard.purge(self.db, NOW)
        self.assertEqual(keyboard.newest_seq(self.db), 3)
        self.assertEqual(keyboard.pull(self.db, 3), {"seq": 3, "next": 3, "more": False, "words": []})
        self.assertEqual(self.push(3, [("chè", 1, NOW)], now=NOW), {"from": 3, "seq": 4})

    def test_a_first_round_pages_through_everything_after_a_purge(self):
        # Words older than the newest purged tombstone kept their low seq, so page 2 of a first
        # round (since = page 1's last seq, below the purge mark) was answered 410, and so was the
        # retry: word sync stopped for good once more than a page of words was that old.
        old = NOW - 100 * self.DAY
        self.push(0, [(f"từ{i}", 2, 0) for i in range(7)], now=old)  # seq 1-7
        self.push(7, [("bún", 2, 0)], now=old)  # seq 8
        self.push(8, [("bún", None, old)], now=old)  # seq 9, purged below
        self.push(9, [("chè", 1, NOW - 1)], now=NOW - 1)  # seq 10
        keyboard.purge(self.db, NOW)
        since, got = 0, []
        while True:
            page = keyboard.pull(self.db, since, limit=3)
            got += [w[0] for w in page["words"]]
            since = page["next"]
            if not page["more"]:
                break
        self.assertEqual(sorted(got), sorted([f"từ{i}" for i in range(7)] + ["chè"]))
        self.assertGreaterEqual(min(seq for seq, in self.db.execute("SELECT seq FROM keyboard_words")),
                                keyboard.purged_seq(self.db))
        # A device that had read everything before the purge reads the moved rows once more, as they are.
        again = keyboard.pull(self.db, 10)
        self.assertEqual(sorted(w[0] for w in again["words"]), [f"từ{i}" for i in range(7)])
        self.assertTrue(all(w[1] == 2.0 for w in again["words"]))

    def test_the_daily_prune_purges_them(self):
        old = int(time.time() * 1000) - 100 * self.DAY
        self.push(0, [("tên riêng", 2, 0)], now=old)
        self.push(1, [("tên riêng", None, old)], now=old)
        self.log.prune(USER)
        self.assertEqual(self.keys(), set())


class Served(unittest.TestCase):
    """A hub on a free port, with two accounts, and nothing published."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="xrnhub-keyboard-http-")
        cls.home = os.path.join(cls.folder, "home")
        os.makedirs(cls.home)
        cls.users = os.path.join(cls.folder, "users")
        with open(cls.users, "w") as f:
            for name in (USER, OTHER):
                f.write(f"{name}:{bcrypt.hashpw(PW.encode(), bcrypt.gensalt(4)).decode()}\n")
        cls.data = os.path.join(cls.folder, "data")
        cls.hub = xrnhub.Hub(cls.data, cls.users, cls.home, os.path.join(support.ROOT, "web"))
        login.FAIL_DELAY_S = 0
        cls.srv = xrnhub.HubServer(("127.0.0.1", 0), xrnhub.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.folder)

    def setUp(self):
        xrnhub.Handler.hub = self.hub
        self.hub.login.failures.clear()
        shutil.rmtree(keyboard.release_folder(self.data), ignore_errors=True)
        db = self.hub.log.db(USER)
        with db:  # each test starts with no words
            for table in ("keyboard_words", "keyboard_deleted", "keyboard_meta"):
                db.execute(f"DELETE FROM {table}")

    def call(self, method, path, body=None, user=USER, password=PW, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = dict(headers or {})
        if user:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        conn.request(method, path, body=data, headers=headers)
        res = conn.getresponse()
        out = res.read()
        got = {k.lower(): v for k, v in res.getheaders()}
        conn.close()
        return res.status, out, got

    def publish(self, code=21, apk=b"PK\x03\x04 a made-up keyboard"):
        folder = keyboard.release_folder(self.data)
        os.makedirs(folder, exist_ok=True)
        name = f"xrnkey-{code}.apk"
        with open(os.path.join(folder, name), "wb") as f:
            f.write(apk)
        doc = {"versionCode": code, "versionName": "0.10.0", "apk": name, "size": len(apk),
               "sha256": hashlib.sha256(apk).hexdigest(), "built": "made up"}
        with open(os.path.join(folder, "app.json"), "w") as f:
            json.dump(doc, f)
        return doc


class Endpoints(Served):
    def test_nothing_answers_without_the_login(self):
        self.publish()
        for path in ("/api/keyboard/update", "/api/keyboard/update/xrnkey-21.apk", "/api/keyboard/words",
                     "/xrnhub/api/keyboard/update", "/api/keyboard/update/missing.apk"):
            self.assertEqual(self.call("GET", path, user=None)[0], 401, path)
            self.assertEqual(self.call("GET", path, password="wrong")[0], 401, path)
        self.assertEqual(self.call("POST", "/api/keyboard/words", {"base": 0, "changes": [["phở", 1, 0]]}, user=None)[0], 401)
        self.assertEqual(keyboard.held(self.hub.log.db(USER)), 0)

    def test_the_release_and_its_apk(self):
        self.assertEqual(self.call("GET", "/api/keyboard/update")[0], 404)
        sent = self.publish()
        status, body, headers = self.call("GET", "/xrnhub/api/keyboard/update")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {k: sent[k] for k in ("versionCode", "versionName", "apk", "size", "sha256")})
        self.assertEqual(headers["cache-control"], "no-store")
        status, body, headers = self.call("GET", "/xrnhub/api/keyboard/update/xrnkey-21.apk")
        self.assertEqual((status, hashlib.sha256(body).hexdigest()), (200, sent["sha256"]))
        self.assertEqual(headers["content-type"], "application/vnd.android.package-archive")
        self.assertEqual(int(headers["content-length"]), sent["size"])
        status, body, headers = self.call("HEAD", "/api/keyboard/update/xrnkey-21.apk")
        self.assertEqual((status, body, int(headers["content-length"])), (200, b"", sent["size"]))

    def test_a_broken_download_picks_up_where_it_stopped(self):
        apk = bytes(range(256)) * 40
        self.publish(apk=apk)
        path = "/api/keyboard/update/xrnkey-21.apk"
        status, body, headers = self.call("GET", path)
        self.assertEqual((status, headers["accept-ranges"]), (200, "bytes"))
        tag = headers["etag"]
        status, body, headers = self.call("GET", path, headers={"Range": "bytes=1000-"})
        self.assertEqual((status, body), (206, apk[1000:]))
        self.assertEqual(headers["content-range"], f"bytes 1000-{len(apk) - 1}/{len(apk)}")
        self.assertEqual(int(headers["content-length"]), len(apk) - 1000)
        self.assertEqual(headers["etag"], tag)
        status, body, headers = self.call("GET", path, headers={"Range": "bytes=0-9", "If-Range": tag})
        self.assertEqual((status, body, headers["content-range"]), (206, apk[:10], f"bytes 0-9/{len(apk)}"))
        status, body, _ = self.call("GET", path, headers={"Range": "bytes=-16"})
        self.assertEqual((status, body), (206, apk[-16:]))
        status, body, _ = self.call("GET", path, headers={"Range": f"bytes=10-{len(apk) + 50}"})
        self.assertEqual((status, body), (206, apk[10:]))
        status, body, headers = self.call("HEAD", path, headers={"Range": "bytes=1000-"})
        self.assertEqual((status, body, int(headers["content-length"])), (206, b"", len(apk) - 1000))

    def test_a_range_past_the_end_or_of_another_version_is_not_served_as_part(self):
        apk = b"PK\x03\x04" + b"k" * 500
        self.publish(apk=apk)
        path = "/api/keyboard/update/xrnkey-21.apk"
        status, _, headers = self.call("GET", path, headers={"Range": f"bytes={len(apk)}-"})
        self.assertEqual((status, headers["content-range"]), (416, f"bytes */{len(apk)}"))
        # A .part kept from another build of the same name: the whole file, not its tail.
        status, body, _ = self.call("GET", path, headers={"Range": "bytes=100-", "If-Range": '"someoneelse"'})
        self.assertEqual((status, body), (200, apk))
        for wrong in ("bytes=abc", "bytes=5-2", "items=0-3", "bytes=0-3,10-20", "bytes=-0"):
            status, body, _ = self.call("GET", path, headers={"Range": wrong})
            self.assertEqual((status, body), (200, apk), wrong)

    def test_a_reader_that_stalls_longer_than_the_timeout_still_gets_it_all(self):
        # Over mobile data and a VPN the phone's reads stall for a minute and more; the server cut
        # the download at its 60 s socket timeout, and the 40 MB started again from zero.
        apk = os.urandom(1024) * (24 * 1024)
        self.publish(apk=apk)
        old = xrnhub.Handler.timeout
        xrnhub.Handler.timeout = 0.5
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            auth = "Basic " + base64.b64encode(f"{USER}:{PW}".encode()).decode()
            conn.request("GET", "/api/keyboard/update/xrnkey-21.apk", headers={"Authorization": auth})
            res = conn.getresponse()
            got = res.read(64 * 1024)
            time.sleep(1.5)
            got += res.read()
            conn.close()
        finally:
            xrnhub.Handler.timeout = old
        self.assertEqual(len(got), len(apk))
        self.assertEqual(hashlib.sha256(got).digest(), hashlib.sha256(apk).digest())

    def test_only_a_plain_apk_name_in_the_release_folder_is_served(self):
        self.publish()
        with open(os.path.join(self.data, "secret.apk"), "wb") as f:
            f.write(b"not for anyone")
        for name in ("app.json", "missing.apk", "../secret.apk", "..%2Fsecret.apk", ".hidden.apk", "x.apk/",
                     "%2e%2e/secret.apk"):
            self.assertEqual(self.call("GET", f"/api/keyboard/update/{name}")[0], 404, name)

    def test_a_release_file_that_doesnt_read_is_no_release(self):
        folder = keyboard.release_folder(self.data)
        os.makedirs(folder)
        for text in ("{", "[]", '{"versionCode": 21}', json.dumps({
                "versionCode": 21, "versionName": "0.10.0", "apk": "../x.apk", "size": 3, "sha256": "0" * 64})):
            with open(os.path.join(folder, "app.json"), "w") as f:
                f.write(text)
            self.assertEqual(self.call("GET", "/api/keyboard/update")[0], 404, text)

    def test_words_go_up_and_come_back_down_for_the_same_account_only(self):
        status, body, _ = self.call("POST", "/api/keyboard/words",
                                    {"base": 0, "changes": [["phở", 3, 0], ["ăn phở", 2.5, 0]]})
        self.assertEqual((status, json.loads(body)), (200, {"from": 0, "seq": 2}))
        status, body, _ = self.call("GET", "/xrnhub/api/keyboard/words?since=0")
        self.assertEqual(json.loads(body)["words"], [["phở", 3.0, 0], ["ăn phở", 2.5, 0]])
        status, body, _ = self.call("GET", "/api/keyboard/words?since=1&limit=1")
        self.assertEqual(json.loads(body), {"seq": 2, "next": 2, "more": False, "words": [["ăn phở", 2.5, 0]]})
        status, body, _ = self.call("GET", "/api/keyboard/words", user=OTHER)
        self.assertEqual(json.loads(body)["words"], [])

    def test_a_mass_deletion_is_answered_409_with_the_figures(self):
        changes = [[f"từ{i}", 2, 0] for i in range(40)]
        status, body, _ = self.call("POST", "/api/keyboard/words", {"base": 0, "changes": changes})
        base = json.loads(body)["seq"]
        gone = [[f"từ{i}", None, NOW] for i in range(40)]
        status, body, headers = self.call("POST", "/api/keyboard/words", {"base": base, "changes": gone})
        self.assertEqual(status, 409)
        self.assertTrue(headers["content-type"].startswith("application/json"))
        self.assertEqual(json.loads(body), {"error": "too many deletions", "deleting": 40, "held": 40, "limit": 20})
        self.assertEqual(keyboard.held(self.hub.log.db(USER)), 40)
        status, body, _ = self.call("POST", "/api/keyboard/words", {"base": base, "changes": gone, "clearAll": True})
        self.assertEqual(status, 200)
        self.assertEqual(keyboard.held(self.hub.log.db(USER)), 0)

    def test_an_old_cursor_after_a_purge_is_answered_410(self):
        db = self.hub.log.db(USER)
        old = int(time.time() * 1000) - 100 * 86_400_000
        keyboard.push(db, {"base": 0, "changes": [["phở", 3, 0], ["bún", 2, 0]]}, old)
        keyboard.push(db, {"base": 2, "changes": [["bún", None, old]]}, old)
        keyboard.purge(db)
        for method, path, body in (("GET", "/api/keyboard/words?since=1", None),
                                   ("POST", "/api/keyboard/words", {"base": 1, "changes": [["chè", 1, 0]]})):
            status, out, headers = self.call(method, path, body)
            self.assertEqual(status, 410, method)
            self.assertTrue(headers["content-type"].startswith("application/json"))
            self.assertEqual(json.loads(out), {"error": "words purged", "purged": 3})
        self.assertEqual(self.call("GET", "/api/keyboard/words?since=0")[0], 200)

    def test_a_bad_ask_is_refused(self):
        for query in ("since=x", "since=-1", "limit=0", f"limit={keyboard.MAX_PAGE + 1}"):
            self.assertEqual(self.call("GET", f"/api/keyboard/words?{query}")[0], 400, query)
        self.assertEqual(self.call("POST", "/api/keyboard/words", {"base": 0, "changes": [["a b c", 1, 0]]})[0], 400)
        self.assertEqual(self.call("POST", "/api/keyboard/words", raw=b"not json")[0], 400)
        self.assertEqual(self.call("PUT", "/api/keyboard/words", {"base": 0, "changes": []})[0], 404)


class FitReleases(Served):
    """xrnfit's releases, on the keyboard's channel under its own name: every update was a cable and
    an adb install, and now the phone fetches them from /api/xrnfit/update with the login it sends
    health with. The keyboard's routes stay as they were (Endpoints, above)."""

    def setUp(self):
        super().setUp()
        shutil.rmtree(keyboard.release_folder(self.data, "xrnfit"), ignore_errors=True)
        for name in ("device-tokens.json", "tokens.json"):
            for folder in (self.folder, self.data):
                try:
                    os.remove(os.path.join(folder, name))
                except FileNotFoundError:
                    pass

    def publish_fit(self, code=27, apk=b"PK\x03\x04 a made-up fitness app"):
        folder = keyboard.release_folder(self.data, "xrnfit")
        os.makedirs(folder, exist_ok=True)
        name = f"xrnfit-{code}.apk"
        with open(os.path.join(folder, name), "wb") as f:
            f.write(apk)
        doc = {"versionCode": code, "versionName": "1.3.0", "apk": name, "size": len(apk),
               "sha256": hashlib.sha256(apk).hexdigest()}
        with open(os.path.join(folder, "app.json"), "w") as f:
            json.dump(doc, f)
        return doc

    def device_login(self, services=("xrnhub",)):
        """A device login as xrn-device makes one (hublib/devices.py), written beside the users file."""
        token_id = os.urandom(4).hex()
        secret = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        entry = {"id": token_id, "user": USER, "device": "phone", "services": list(services),
                 "sha256": hashlib.sha256(secret.encode()).hexdigest(), "created": 1764115200}
        path = os.path.join(os.path.dirname(self.users), "device-tokens.json")
        with open(path + ".new", "w") as f:
            json.dump({"tokens": [entry]}, f)
        os.replace(path + ".new", path)
        return f"xrndev_{token_id}_{secret}"

    def test_no_release_is_404_then_the_release_and_its_apk(self):
        self.assertEqual(self.call("GET", "/api/xrnfit/update")[0], 404)
        sent = self.publish_fit()
        status, body, headers = self.call("GET", "/xrnhub/api/xrnfit/update")
        self.assertEqual((status, json.loads(body)), (200, sent))
        self.assertEqual(headers["cache-control"], "no-store")
        status, body, headers = self.call("GET", "/xrnhub/api/xrnfit/update/xrnfit-27.apk")
        self.assertEqual((status, hashlib.sha256(body).hexdigest()), (200, sent["sha256"]))
        self.assertEqual(headers["content-type"], "application/vnd.android.package-archive")
        tag = headers["etag"]
        status, body, _ = self.call("GET", "/api/xrnfit/update/xrnfit-27.apk", headers={"Range": "bytes=4-", "If-Range": tag})
        self.assertEqual((status, body), (206, b" a made-up fitness app"))

    def test_no_login_gets_nothing_and_a_read_only_token_neither(self):
        self.publish_fit()
        read_only = self.hub.tokens.add(USER, "a script")
        elsewhere = self.device_login(services=("xrnloop",))
        for path in ("/api/xrnfit/update", "/api/xrnfit/update/xrnfit-27.apk", "/api/xrnfit/update/missing.apk"):
            self.assertEqual(self.call("GET", path, user=None)[0], 401, path)
            self.assertEqual(self.call("GET", path, password="wrong")[0], 401, path)
            self.assertEqual(self.call("GET", path, user=None, headers={"Authorization": f"Bearer {read_only}"})[0], 401, path)
            self.assertEqual(self.call("GET", path, user=None, headers={"Authorization": f"Bearer {elsewhere}"})[0], 403, path)

    def test_the_phones_session_or_device_login_reaches_it(self):
        sent = self.publish_fit()
        cookie = self.call("POST", "/api/session")[2]["set-cookie"].split(";")[0]
        status, body, _ = self.call("GET", "/xrnhub/api/xrnfit/update", user=None,
                                    headers={"Cookie": cookie, "X-Xrn-Client": "xrnfit-android"})
        self.assertEqual((status, json.loads(body)["versionCode"]), (200, sent["versionCode"]))
        token = self.device_login()
        status, body, _ = self.call("GET", "/xrnhub/api/xrnfit/update/xrnfit-27.apk", user=None,
                                    headers={"Authorization": f"Bearer {token}"})
        self.assertEqual((status, hashlib.sha256(body).hexdigest()), (200, sent["sha256"]))

    def test_each_app_gets_its_own_release_and_only_a_plain_apk_name(self):
        self.publish()  # the keyboard's
        self.assertEqual(self.call("GET", "/api/xrnfit/update")[0], 404)
        self.assertEqual(self.call("GET", "/api/xrnfit/update/xrnkey-21.apk")[0], 404)
        self.publish_fit()
        self.assertEqual(json.loads(self.call("GET", "/api/keyboard/update")[1])["apk"], "xrnkey-21.apk")
        self.assertEqual(self.call("GET", "/api/keyboard/update/xrnfit-27.apk")[0], 404)
        for name in ("app.json", "../xrnkey/xrnkey-21.apk", "..%2Fxrnkey%2Fxrnkey-21.apk", ".hidden.apk", "x.apk/"):
            self.assertEqual(self.call("GET", f"/api/xrnfit/update/{name}")[0], 404, name)
        self.assertEqual(self.call("GET", "/api/xrnfit/updates")[0], 404)

    def test_the_other_apps_releases_are_kept_the_same_way_under_their_own_names(self):
        for app in ("xrntool", "xrnwea", "xrnpi"):
            with self.subTest(app):
                self.releases_of(app)

    def releases_of(self, app):
        shutil.rmtree(keyboard.release_folder(self.data, app), ignore_errors=True)
        self.publish_fit()
        phone = {"Authorization": f"Bearer {self.device_login()}"}
        self.assertEqual(self.call("GET", f"/xrnhub/api/{app}/update", user=None)[0], 401)
        self.assertEqual(self.call("GET", f"/xrnhub/api/{app}/update", user=None, headers=phone)[0], 404)
        folder = keyboard.release_folder(self.data, app)
        os.makedirs(folder, exist_ok=True)
        apk = b"PK\x03\x04 a made-up calculator"
        with open(os.path.join(folder, f"{app}-2.apk"), "wb") as f:
            f.write(apk)
        doc = {"versionCode": 2, "versionName": "0.1.1", "apk": f"{app}-2.apk", "size": len(apk),
               "sha256": hashlib.sha256(apk).hexdigest()}
        with open(os.path.join(folder, "app.json"), "w") as f:
            json.dump(doc, f)
        status, body, _ = self.call("GET", f"/xrnhub/api/{app}/update", user=None, headers=phone)
        self.assertEqual((status, json.loads(body)), (200, doc))
        self.assertEqual(self.call("GET", f"/xrnhub/api/{app}/update/{app}-2.apk", user=None, headers=phone)[:2], (200, apk))
        self.assertEqual(self.call("GET", f"/api/{app}/update/xrnfit-27.apk")[0], 404)


if __name__ == "__main__":
    unittest.main()
