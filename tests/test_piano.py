"""xrnpi's recordings through the hub (hublib/piano.py). Every tune here is made up."""
import base64
import gzip
import hashlib
import json
import unittest

import support  # noqa: F401  (puts server/ on the path)
from support import USER

import test_keyboard
from hublib import piano

TUNE = b"xrnpi 2\nA made-up tune\nwith piano\n0 60 80\n400 60 0\n"
FIRST, SECOND = "001700000000000", "001700000100000"
DAY = 86_400_000


def packed(text):
    return base64.b64encode(gzip.compress(text)).decode()


class Takes(test_keyboard.Served):
    def setUp(self):
        super().setUp()
        self.db = self.hub.log.db(USER)
        with self.db:
            self.db.execute("DELETE FROM piano_takes")

    def post(self, doc, **how):
        status, body, _ = self.call("POST", "/api/piano/takes", doc, **how)
        return status, json.loads(body) if status == 200 else body.decode()

    def listed(self, **how):
        return [t["id"] for t in json.loads(self.call("GET", "/xrnhub/api/piano/takes", **how)[1])["takes"]]

    def test_nothing_answers_without_the_login(self):
        self.post({"id": FIRST, "data": packed(TUNE)})
        for path in ("/api/piano/takes", f"/api/piano/takes/{FIRST}", f"/api/piano/takes/{SECOND}"):
            self.assertEqual(self.call("GET", path, user=None)[0], 401, path)
            self.assertEqual(self.call("GET", path, password="wrong")[0], 401, path)
        self.assertEqual(self.post({"id": FIRST, "gone": True}, user=None)[0], 401)
        self.assertEqual(self.listed(), [FIRST])

    def test_a_recording_comes_back_as_it_was_sent(self):
        sha = hashlib.sha256(TUNE).hexdigest()
        self.assertEqual(self.post({"id": FIRST, "data": packed(TUNE)}), (200, {"id": FIRST, "sha256": sha}))
        got = json.loads(self.call("GET", f"/api/piano/takes/{FIRST}")[1])
        self.assertEqual((got["sha256"], gzip.decompress(base64.b64decode(got["data"]))), (sha, TUNE))
        self.assertEqual(self.call("GET", f"/api/piano/takes/{SECOND}")[0], 404)

    def test_each_account_has_its_own(self):
        self.post({"id": FIRST, "data": packed(TUNE)})
        self.assertEqual(self.listed(user=test_keyboard.OTHER), [])
        self.assertEqual(self.call("GET", f"/api/piano/takes/{FIRST}", user=test_keyboard.OTHER)[0], 404)

    def test_a_changed_one_replaces_the_one_before(self):
        self.post({"id": FIRST, "data": packed(TUNE)})
        renamed = TUNE.replace(b"made-up", b"renamed")
        self.post({"id": FIRST, "data": packed(renamed)})
        got = json.loads(self.call("GET", f"/api/piano/takes/{FIRST}")[1])
        self.assertEqual(gzip.decompress(base64.b64decode(got["data"])), renamed)
        self.assertEqual(self.listed(), [FIRST])

    def test_a_deleted_one_is_kept_90_days_and_then_dropped(self):
        for take in (FIRST, SECOND):
            piano.write(self.db, {"id": take, "data": packed(TUNE)}, 0)
        piano.write(self.db, {"id": FIRST, "gone": True}, 1000)
        self.assertEqual(self.listed(), [SECOND])
        self.assertEqual(self.call("GET", f"/api/piano/takes/{FIRST}")[0], 404)
        piano.write(self.db, {"id": FIRST, "gone": True}, 50 * DAY)  # said twice, it goes no later
        self.assertEqual(piano.purge(self.db, 90 * DAY + 1000), 0)
        self.assertEqual(piano.purge(self.db, 90 * DAY + 1001), 1)
        self.assertEqual(self.listed(), [SECOND])

    def test_the_daily_prune_drops_them(self):
        piano.write(self.db, {"id": FIRST, "data": packed(TUNE)}, 0)
        piano.write(self.db, {"id": FIRST, "gone": True}, 1000)
        self.hub.log.prune(USER)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM piano_takes").fetchone()[0], 0)

    def test_one_sent_again_after_its_deletion_is_back(self):
        self.post({"id": FIRST, "data": packed(TUNE)})
        self.post({"id": FIRST, "gone": True})
        self.post({"id": FIRST, "data": packed(TUNE)})
        self.assertEqual(self.listed(), [FIRST])
        self.assertEqual(piano.purge(self.db, 10**15), 0)

    def test_what_is_not_a_recording_is_refused(self):
        good = packed(TUNE)
        for doc in ([], {}, {"id": FIRST}, {"id": "../x", "data": good}, {"id": FIRST + "\n", "data": good}, {"id": 1, "data": good},
                    {"id": FIRST, "data": "?"}, {"id": FIRST, "data": 5}, {"id": FIRST, "data": packed(b"hello")},
                    {"id": FIRST, "data": base64.b64encode(TUNE).decode()}, {"id": FIRST, "data": good, "gone": True},
                    {"id": FIRST, "data": base64.b64encode(gzip.compress(TUNE)[:-4]).decode()},
                    {"id": FIRST, "data": base64.b64encode(gzip.compress(TUNE) + b"more").decode()}, {"id": FIRST, "gone": False}):
            self.assertEqual(self.post(doc)[0], 400, doc)
        self.assertEqual(self.listed(), [])

    def test_a_small_body_that_unpacks_to_a_huge_one_is_refused(self):
        bomb = packed(b"xrnpi 2\n" + b"0" * 50_000_000)
        self.assertLess(len(bomb), 100_000)
        self.assertEqual(self.post({"id": FIRST, "data": bomb}), (400, "too long"))

    def test_there_is_a_most(self):
        old, piano.MAX_TAKES = piano.MAX_TAKES, 1
        self.addCleanup(setattr, piano, "MAX_TAKES", old)
        self.assertEqual(self.post({"id": FIRST, "data": packed(TUNE)})[0], 200)
        self.assertEqual(self.post({"id": SECOND, "data": packed(TUNE)})[0], 400)
        self.assertEqual(self.post({"id": FIRST, "data": packed(TUNE)})[0], 200)


if __name__ == "__main__":
    unittest.main()
