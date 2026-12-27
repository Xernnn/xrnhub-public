"""A request that runs far too long is named in the log, with where it is."""
import base64
import http.client
import os
import shutil
import tempfile
import threading
import unittest

import bcrypt

import support
from support import USER

import xrnhub
from hublib import login, stuck


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def wait_here(started, release):
    started.set()
    release.wait(10)


class Watch(unittest.TestCase):
    def setUp(self):
        self.said = []
        self.clock = Clock()
        self.watch = stuck.Watch(write=self.said.append, clock=self.clock, stuck_s=20, again_s=600)

    def run_in_thread(self, method, path):
        started, release = threading.Event(), threading.Event()

        def work():
            self.watch.begin("192.0.2.9", method, path)
            try:
                wait_here(started, release)
            finally:
                self.watch.end()

        t = threading.Thread(target=work)
        t.start()
        started.wait(5)
        return t, release

    def test_a_request_running_past_the_limit_is_named_with_its_stack_once_then_every_ten_minutes(self):
        t, release = self.run_in_thread("GET", "/api/v1/health/days?from=2019-01-01&to=2019-12-31")
        try:
            self.clock.now += 19
            self.assertEqual(self.watch.check(), 0)
            self.clock.now += 2
            self.assertEqual(self.watch.check(), 1)
            line = self.said[0]
            self.assertIn("192.0.2.9 still answering after 21 s: GET /api/v1/health/days", line)
            self.assertNotIn("2019", line)  # the query stays out of the log
            self.assertIn("wait_here", line)  # where the thread is
            self.clock.now += 300
            self.assertEqual(self.watch.check(), 0)
            self.clock.now += 300
            self.assertEqual(self.watch.check(), 1)
            self.assertIn("after 621 s", self.said[1])
        finally:
            release.set()
            t.join(5)
        self.assertEqual(self.watch.running, {})
        self.clock.now += 3600
        self.assertEqual(self.watch.check(), 0)

    def test_requests_that_end_in_time_say_nothing(self):
        self.watch.begin("-", "GET", "/api/apps")
        self.watch.end()
        self.clock.now += 3600
        self.assertEqual(self.watch.check(), 0)
        self.assertEqual(self.said, [])


class Served(unittest.TestCase):
    """The server notes each request while it's answered, and forgets it after, answered or refused."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="xrnhub-stuck-")
        home = os.path.join(cls.folder, "home")
        os.makedirs(home)
        users = os.path.join(cls.folder, "users")
        with open(users, "w") as f:
            f.write(f"{USER}:{bcrypt.hashpw(b'pw', bcrypt.gensalt(4)).decode()}\n")
        cls.hub = xrnhub.Hub(os.path.join(cls.folder, "data"), users, home, os.path.join(support.ROOT, "web"))
        xrnhub.Handler.hub = cls.hub
        login.FAIL_DELAY_S = 0
        cls.seen = []
        cls.watch = stuck.Watch(write=lambda text: None)
        real_begin = cls.watch.begin

        def begin(who, method, path):
            cls.seen.append((method, path.partition("?")[0]))
            real_begin(who, method, path)

        cls.watch.begin = begin
        xrnhub.Handler.watch = cls.watch
        cls.srv = xrnhub.HubServer(("127.0.0.1", 0), xrnhub.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        xrnhub.Handler.watch = None
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.folder)

    def test_each_request_is_noted_and_forgotten(self):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        auth = {"Authorization": "Basic " + base64.b64encode(f"{USER}:pw".encode()).decode()}
        for path, headers in (("/health", {}), ("/api/apps?x=1", auth), ("/api/apps", {})):
            c.request("GET", path, headers=headers)
            c.getresponse().read()
        c.close()
        self.assertEqual(self.seen, [("GET", "/health"), ("GET", "/api/apps"), ("GET", "/api/apps")])
        self.assertEqual(self.watch.running, {})


if __name__ == "__main__":
    unittest.main()
