"""The laptop helper, launcher/xrn-search, run as the panel and the xrnhub window run it: against made-up
mail in a file made by xrnmail's own statements, and a stand-in for the hub that answers as it's told."""
import hashlib
import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone

import support
from xrnmail_schema import VERSIONS

LAUNCHER = os.path.join(support.ROOT, "launcher")
HELPER = os.path.join(LAUNCHER, "xrn-search")
TOKEN = "xrnhub_0123abcd_" + "t" * 43
OTHER = "xrnhub_0123abcd_" + "u" * 43
ME, WORK = "alex@example.com", "alex@work.example"

loader = importlib.machinery.SourceFileLoader("xrn_search", HELPER)
helper = importlib.util.module_from_spec(importlib.util.spec_from_loader("xrn_search", loader))
sys.dont_write_bytecode, before = True, sys.dont_write_bytecode
loader.exec_module(helper)
sys.dont_write_bytecode = before


def snapshot(folder):
    """Every file under [folder], with its bytes and the moment it last changed."""
    found = {}
    for root, _, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                found[os.path.relpath(path, folder)] = (hashlib.sha256(f.read()).hexdigest(), os.stat(path).st_mtime_ns)
    return found


class Mail:
    """xrnmail's file, written as xrnmail writes it."""

    def __init__(self, home, version=len(VERSIONS)):
        self.folder = os.path.join(home, ".config", "xrnmail")
        os.makedirs(self.folder, exist_ok=True)
        self.path = os.path.join(self.folder, "mail.sqlite")
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        for sql in VERSIONS[:version]:
            self.db.executescript(sql)
        self.db.execute(f"PRAGMA user_version = {version}")
        self.uid = 0

    def add(self, subject, body="", sender="Reception", address="hello@dentist.example", thread=None, account=ME, days=1, **more):
        self.uid += 1
        arrived = int((time.time() - days * 86400) * 1000)
        row = {"account": account, "uid": self.uid, "thread": thread or f"t{self.uid}", "subject": subject, "from_name": sender,
               "from_address": address, "arrived": arrived, "release_at": arrived, **more}
        cursor = self.db.execute(f"INSERT INTO messages({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
        fold = str.maketrans("đĐ", "dd")  # as xrnmail's foldForSearch
        self.db.execute("INSERT INTO search(rowid, subject, sender, body) VALUES(?, ?, ?, ?)",
                        (cursor.lastrowid, subject.translate(fold), f"{sender} {address}".translate(fold), body.translate(fold)))
        return cursor.lastrowid

    def close(self):
        self.db.close()


class Helper:
    """A running xrn-search."""

    def __init__(self, test, home, *more, runtime=None, path=None):
        self.home, self.more = home, more
        env = {"HOME": home, "PATH": path or "/usr/bin:/bin", "TZ": "UTC"}
        if runtime:
            env["XDG_RUNTIME_DIR"] = runtime
        self.child = subprocess.Popen([sys.executable, "-I", HELPER, "--serve", *more], env=env, cwd="/",
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        test.addCleanup(self.end)

    def send(self, message):
        self.child.stdin.write((message if isinstance(message, bytes) else json.dumps(message).encode()) + b"\n")
        self.child.stdin.flush()

    def line(self):
        return json.loads(self.child.stdout.readline())

    def ask(self, q, limit=5, id=1):
        self.send({"id": id, "q": q, "limit": limit})
        if self.more:
            return self.line()
        both = {}
        while len(both) < 2:
            answer = self.line()
            if answer["id"] == id:
                both[answer["from"]] = answer
        return both

    def end(self):
        """What it said of its errors."""
        if self.child.stdin.closed:
            return b""
        self.child.stdin.close()
        self.child.stdout.close()
        self.child.wait(10)
        said = self.child.stderr.read()
        self.child.stderr.close()
        return said


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="xrn-search-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.home = os.path.join(self.folder, "home")
        self.runtime = os.path.join(self.folder, "run")
        os.makedirs(self.home)
        os.makedirs(os.path.join(self.runtime, "xrn-secret"))


class CopyTests(unittest.TestCase):
    def test_find_is_the_hubs_own(self):
        with open(os.path.join(LAUNCHER, "find.py"), "rb") as mine, open(os.path.join(support.ROOT, "server", "hublib", "find.py"), "rb") as hubs:
            self.assertEqual(mine.read(), hubs.read(), "cp server/hublib/find.py launcher/find.py")

    def test_the_schema_here_is_the_newest_version_known(self):
        self.assertEqual(max(helper.KNOWN), len(VERSIONS))


class MailTests(Base):
    def setUp(self):
        super().setUp()
        self.mail = Mail(self.home)
        self.addCleanup(self.mail.close)

    def find(self, q, limit=5):
        """(count, the titles found) for [q]."""
        if not hasattr(self, "window"):
            self.window = Helper(self, self.home, "--only", "mail")
        answer = self.window.ask(q, limit)
        self.assertEqual(set(answer), {"id", "groups"})
        group = answer["groups"][0] if answer["groups"] else {"count": 0, "results": []}
        return group["count"], [r["title"] for r in group["results"]]

    def test_a_result(self):
        self.mail.add("Dentist on 🎂 day", "See you", thread="18f<a b>", days=400)
        when = datetime.now().astimezone() - timedelta(days=400)
        window = Helper(self, self.home, "--only", "mail")
        answer = window.ask("day dent", id=7)
        self.assertEqual(answer["id"], 7)
        [group] = answer["groups"]
        self.assertEqual((group["source"], group["count"]), ("mail", 1))
        [row] = group["results"]
        self.assertEqual(row["open"], {"app": "xrnmail", "verb": "thread", "account": ME, "thread": "18f<a b>"})
        self.assertEqual(row["marks"], [[0, 4], [14, 17]])  # UTF-16: the cake is two
        self.assertTrue(row["sub"].startswith("Reception · "))
        self.assertTrue(row["sub"].endswith(f" {when.year}"))
        self.assertEqual((row["source"], row["kind"], row["figure"]), ("mail", "thread", None))
        self.assertIsInstance(row["id"], str)

    def test_words_in_the_subject_sender_and_body_by_their_starts(self):
        self.mail.add("Đà Lạt", "Phở at noon", sender="Mai Trần", address="mai@example.com")
        self.mail.add("Smørrebrød", "æble", sender="", address="cafe@example.com")
        self.mail.add("Invoice", "for the dentist", sender="Billing", address="billing@example.com")
        for q, titles in (("da lat", ["Đà Lạt"]), ("đà", ["Đà Lạt"]), ("pho mai", ["Đà Lạt"]), ("tran lat noon", ["Đà Lạt"]), ("smør", ["Smørrebrød"]),
                          ("æble", ["Smørrebrød"]), ("dent", ["Invoice"]), ("inv dent bill", ["Invoice"]), ("entist", []), ("dent zzz", []),
                          ("d", ["Đà Lạt"]), ("", []), ("  ", []), ("!?", []), ('"dent" OR *', []), ("subject:dent", []), ("dentist)", ["Invoice"])):
            self.assertEqual(self.find(q)[1], titles, q)

    def test_dates_and_amounts(self):
        day = datetime.now(timezone.utc) - timedelta(days=40)  # the helper's clock: it runs on UTC
        self.mail.add("Lunch", days=40)
        self.mail.add("Report 2019", days=1)
        self.mail.add("Receipt", "total 12.50", days=2)
        self.assertEqual(self.find(f"{day:%Y-%m-%d}")[1], ["Lunch"])
        self.assertEqual(self.find(f"lunch {day:%B} {day.year}")[1], ["Lunch"])
        self.assertEqual(self.find(f"{day.day} {day:%b} lunch")[1], ["Lunch"])
        self.assertEqual(self.find("lunch 2019")[1], [])
        self.assertEqual(self.find("2019")[1], ["Report 2019"])
        self.assertEqual(self.find("yesterday")[1], ["Report 2019"])
        self.assertEqual(self.find("12.50")[1], ["Receipt"])
        self.assertEqual(self.find("$12.50")[1], [])
        self.assertEqual(self.find("2025-02-30 lunch")[1], [])

    def test_the_subject_comes_first_however_old(self):
        self.mail.add("Dentist", days=3000, thread="old")
        for i in range(30):
            self.mail.add(f"Newsletter {i}", "ask your dentist", days=i)
        count, titles = self.find("dentist", 2)
        self.assertEqual((count, titles), (31, ["Dentist", "Newsletter 0"]))

    def test_one_row_a_thread(self):
        self.mail.add("Dentist", days=5, thread="a")
        self.mail.add("Re: Dentist", days=1, thread="a")
        self.mail.add("Dentist", days=9, thread="a", account=WORK)
        window = Helper(self, self.home, "--only", "mail")
        [group] = window.ask("dentist")["groups"]
        self.assertEqual(group["count"], 2)
        self.assertEqual([(r["title"], r["open"]["account"]) for r in group["results"]], [("Dentist", ME), ("Dentist", WORK)])
        self.assertEqual([r["sub"].split(" · ")[-1] for r in group["results"]], [ME, WORK])

    def test_mail_that_is_not_to_be_seen(self):
        self.mail.add("Dentist one")
        self.mail.add("Dentist held", release_at=int((time.time() + 3600) * 1000))  # waiting for its batch
        self.mail.add("Dentist hidden", hidden=1)
        self.mail.add("Dentist bin", bin=1)
        self.mail.db.execute("INSERT INTO outside(id, used) VALUES(?, 1)", (self.mail.add("Dentist fetched for a search"),))
        self.assertEqual(self.find("dentist"), (1, ["Dentist one"]))

    def test_a_strangers_words_are_one_plain_line(self):
        self.mail.add("<b>Dentist</b>\x1b[31m\n " + "x" * 5000, sender="<img src=x>\r\n")
        [row] = Helper(self, self.home, "--only", "mail").ask("dentist")["groups"][0]["results"]
        self.assertTrue(row["title"].startswith("<b>Dentist</b>"))
        self.assertLessEqual(len(row["title"]), 300)
        self.assertFalse(any(ord(c) < 32 or c == " " for c in row["title"] + row["sub"]))

    def test_every_version_it_knows_and_no_other(self):
        for version in range(9, len(VERSIONS) + 1):
            home = os.path.join(self.folder, f"v{version}")
            mail = Mail(home, version)
            mail.add("Dentist")
            found = bool(Helper(self, home, "--only", "mail").ask("dentist")["groups"])
            self.assertEqual(found, version in helper.KNOWN, version)
            mail.db.execute("PRAGMA user_version = 99")
            self.assertEqual(Helper(self, home, "--only", "mail").ask("dentist")["groups"], [])
            mail.close()

    def test_no_mail_at_all(self):
        home = os.path.join(self.folder, "empty")
        os.makedirs(os.path.join(home, ".config", "xrnmail"))
        window = Helper(self, home, "--only", "mail")
        self.assertEqual(window.ask("dentist"), {"id": 1, "groups": []})
        with open(os.path.join(home, ".config", "xrnmail", "mail.sqlite"), "w") as f:
            f.write("not a database" * 1000)
        self.assertEqual(window.ask("dentist", id=2), {"id": 2, "groups": []})
        self.assertEqual(os.listdir(os.path.join(home, ".config", "xrnmail")), ["mail.sqlite"])

    def test_one_line_for_every_question_whatever_comes_in(self):
        self.mail.add("Dentist")
        window = Helper(self, self.home, "--only", "mail")
        for i in range(5):
            window.send({"id": i, "q": "dent"})
        for line in (b"", b"rubbish", b"[]", b"7", b'{"id": "x", "q": "dent"}', b'{"id": 1}', b'{"id": 1, "q": 5}', b'{"id": true, "q": "dent"}',
                     b"[" * 5000, b"\xff\xfe", b'{"open": {"app": "web", "verb": "open", "url": "https://example.com"}}'):
            window.send(line)
        window.send({"id": 99, "q": "dent", "limit": 10**9})
        self.assertEqual([window.line()["id"] for _ in range(6)], [0, 1, 2, 3, 4, 99])


class FileTests(Base):
    """xrnmail's file is only ever read, and never in xrnmail's way."""

    def setUp(self):
        super().setUp()
        self.mail = Mail(self.home)
        self.addCleanup(self.mail.close)
        self.mail.add("Dentist")
        self.window = Helper(self, self.home, "--only", "mail")

    def count(self):
        groups = self.window.ask("dentist")["groups"]
        return groups[0]["count"] if groups else 0

    def unchanged(self, folder=None):
        folder = folder or self.mail.folder
        before = snapshot(folder)
        found = self.count()
        self.assertEqual(snapshot(folder), before)
        return found

    def test_while_xrnmail_is_open(self):
        self.assertEqual(self.unchanged(), 1)

    def test_while_xrnmail_is_writing(self):
        self.mail.db.execute("BEGIN IMMEDIATE")
        self.mail.add("Dentist again")
        self.assertEqual(self.unchanged(), 1)
        self.mail.db.execute("COMMIT")
        self.assertEqual(self.unchanged(), 2)

    def test_after_the_write_ahead_log_starts_over(self):
        self.assertEqual(self.mail.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
        self.assertEqual(self.unchanged(), 1)
        self.mail.add("Dentist again")
        self.assertEqual(self.unchanged(), 2)

    def test_after_xrnmail_has_closed(self):
        self.mail.close()
        self.assertEqual(os.listdir(self.mail.folder), ["mail.sqlite"])
        self.assertEqual(self.unchanged(), 1)

    def test_after_xrnmail_was_killed(self):
        self.mail.db.execute("PRAGMA wal_autocheckpoint = 0")
        self.mail.add("Dentist again")
        home = os.path.join(self.folder, "killed")
        shutil.copytree(self.mail.folder, os.path.join(home, ".config", "xrnmail"))
        self.window = Helper(self, home, "--only", "mail")
        self.assertEqual(self.unchanged(os.path.join(home, ".config", "xrnmail")), 2)

    def test_a_file_that_cannot_be_written(self):
        self.mail.close()
        os.chmod(self.mail.path, 0o400)
        os.chmod(self.mail.folder, 0o500)
        self.addCleanup(os.chmod, self.mail.folder, 0o700)
        self.assertEqual(self.count(), 1)

    def test_xrnmail_writes_and_closes_during_a_search(self):
        def meanwhile(db):
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 1)
            began = time.monotonic()
            self.mail.db.execute("PRAGMA busy_timeout = 0")  # a lock in its way would fail it at once
            self.mail.add("Dentist again")
            self.mail.db.execute("PRAGMA wal_checkpoint(PASSIVE)")
            self.assertLess(time.monotonic() - began, 1)
            # The search still sees the mail as it was.
            return db.execute("SELECT count(*) FROM messages").fetchone()[0]

        self.assertEqual(helper.in_mail(self.mail.path, meanwhile), 1)

        def closing(db):
            db.execute("SELECT count(*) FROM messages").fetchone()
            self.mail.close()
            return db.execute("SELECT count(*) FROM messages").fetchone()[0]

        self.assertEqual(helper.in_mail(self.mail.path, closing), 2)
        self.mail.db = sqlite3.connect(self.mail.path, isolation_level=None)  # and it opens as ever
        self.mail.add("A third dentist")
        self.assertEqual(self.mail.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(self.count(), 3)

    def test_xrnmail_started_in_the_middle_of_a_search(self):
        self.mail.close()
        looks = []

        def starting(db):
            looks.append(1)
            if len(looks) == 1:  # it was read as a file nobody has open, and now somebody has
                self.mail.db = sqlite3.connect(self.mail.path, isolation_level=None)
                self.mail.add("Dentist again")
            return db.execute("SELECT count(*) FROM messages").fetchone()[0]

        self.assertEqual(helper.in_mail(self.mail.path, starting), 2)
        self.assertEqual(len(looks), 2)

    def test_nothing_can_be_written_through_it(self):
        for opened in (True, False):
            if not opened:
                self.mail.close()
            db, live = helper.connect(self.mail.path)
            self.assertEqual(live, opened)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM messages")
            db.close()

    def test_a_search_that_takes_too_long_is_given_up(self):
        was, helper.MAIL_S = helper.MAIL_S, 0.1
        self.addCleanup(setattr, helper, "MAIL_S", was)
        endless = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n"
        began = time.monotonic()
        self.assertIsNone(helper.in_mail(self.mail.path, lambda db: db.execute(endless).fetchone()))
        self.assertLess(time.monotonic() - began, 5)


class StandIn(http.server.BaseHTTPRequestHandler):
    """The hub, answering as [say] does: (status, body, headers), or None to hang up."""

    protocol_version = "HTTP/1.1"
    say, asked = None, None

    def do_GET(self):
        self.asked.append((self.path, self.headers.get("Authorization")))
        said = self.say(len(self.asked))
        if said is None:
            self.close_connection = True
            return
        status, body, headers = said
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in {"Content-Length": str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def result(source="money", id="1", title="Dentist", **more):
    return {"source": source, "kind": "bill", "id": id, "title": title, "sub": "2 Dec · Health", "figure": "−$80.00", "when": "2026-12-02",
            "score": 900, "marks": [[0, 4]], "open": {"app": "xrnwal", "verb": "bill", "id": id}, **more}


def answer(*results, ready=True, jump=()):
    groups = {}
    for r in results:
        groups.setdefault(r["source"], []).append(r)
    return 200, {"q": "", "ready": ready, "took": 1, "groups": [{"source": s, "count": len(g), "results": g} for s, g in groups.items()],
                 "top": [], "jump": list(jump)}, {}


class HubTests(Base):
    def setUp(self):
        super().setUp()
        self.asked = []
        self.say = lambda n: answer(result())
        handler = type("Handler", (StandIn,), {"say": lambda _, n: self.say(n), "asked": self.asked})
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *_: None  # the helper hangs up on an answer that's too long
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.configure(f"http://127.0.0.1:{self.server.server_address[1]}/xrnhub")
        self.give(TOKEN)

    def configure(self, address):
        folder = os.path.join(self.home, ".config", "xrn-search")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "config.json"), "w") as f:
            json.dump({"server": address}, f)

    def give(self, token):
        with open(os.path.join(self.runtime, "xrn-secret", "hub-search.token"), "w") as f:
            f.write(token)

    def panel(self, **more):
        return Helper(self, self.home, runtime=self.runtime, **more)

    def test_the_hubs_answer_and_the_mails(self):
        mail = Mail(self.home)
        self.addCleanup(mail.close)
        mail.add("Dentist")
        self.say = lambda n: answer(result(), jump=[{"app": "xrnimg", "verb": "search", "q": "đà lạt & co"}, {"app": "evil", "verb": "search", "q": "x"}])
        said = self.panel().ask("đà lạt & co", limit=3)
        self.assertEqual(self.asked, [("/xrnhub/api/v1/search?q=%C4%91%C3%A0%20l%E1%BA%A1t%20%26%20co&limit=3", f"Bearer {TOKEN}")])
        self.assertFalse(said["hub"]["offline"])
        self.assertEqual([r["title"] for r in said["hub"]["groups"][0]["results"]], ["Dentist"])
        self.assertEqual(said["hub"]["jump"], [{"app": "xrnimg", "verb": "search", "q": "đà lạt & co"}])
        self.assertEqual(said["mail"]["jump"], [{"app": "xrnmail", "verb": "search", "q": "đà lạt & co"}])
        self.assertEqual(self.panel().ask("dentist")["mail"]["groups"][0]["count"], 1)

    def test_a_refused_login_is_not_tried_again_not_even_by_the_next_start(self):
        mail = Mail(self.home)
        self.addCleanup(mail.close)
        mail.add("Dentist")
        self.say = lambda n: (401, b"sign in", {})
        panel = self.panel()
        for i in range(5):
            said = panel.ask("dentist", id=i)
            self.assertTrue(said["hub"]["offline"])
            self.assertEqual(said["mail"]["groups"][0]["count"], 1)  # the mail still shows
        panel.end()
        for _ in range(3):
            self.assertTrue(self.panel().ask("dentist")["hub"]["offline"])
        self.assertEqual(len(self.asked), 1)
        note = os.path.join(self.runtime, "xrn-search", "refused")
        with open(note) as f:
            self.assertNotIn(TOKEN[16:], f.read())
        self.assertEqual(stat.S_IMODE(os.stat(note).st_mode), 0o600)
        # A new token is another matter.
        self.give(OTHER + "\n")
        self.say = lambda n: answer(result())
        self.assertFalse(self.panel().ask("dentist")["hub"]["offline"])
        self.assertEqual(self.asked[-1][1], f"Bearer {OTHER}")

    def test_a_new_token_is_taken_up_by_the_panel_that_is_open(self):
        self.say = lambda n: (403, b"", {})
        panel = self.panel()
        self.assertTrue(panel.ask("dentist", id=1)["hub"]["offline"])
        self.give(OTHER)
        self.say = lambda n: answer(result())
        self.assertFalse(panel.ask("dentist", id=2)["hub"]["offline"])

    def test_it_waits_when_told_to(self):
        self.say = lambda n: (429, b"", {"Retry-After": "900"})
        panel = self.panel()
        for i in range(3):
            self.assertTrue(panel.ask("dentist", id=i)["hub"]["offline"])
        self.assertEqual(len(self.asked), 1)

    def test_without_a_good_token_or_address_nothing_is_asked(self):
        for token in ("", "xrnhub_x", TOKEN + "x", "Basic abc", TOKEN[:-1] + "\r\nX: y"):
            self.give(token)
            self.assertTrue(self.panel().ask("dentist")["hub"]["offline"], token)
        self.give(TOKEN)
        port = self.server.server_address[1]
        for address in ("", None, 7, f"http://localhost.example:{port}", f"http://user:pw@127.0.0.1:{port}/xrnhub", f"http://127.0.0.1:{port}/xrnhub?x=1",
                        "ftp://127.0.0.1/xrnhub", "https://"):
            self.configure(address)
            self.assertTrue(self.panel().ask("dentist")["hub"]["offline"], address)
        self.assertEqual(self.asked, [])

    def test_answers_that_are_no_answer(self):
        for said in ((500, b"", {}), (302, b"", {"Location": "/elsewhere"}), (200, b"not json", {}), (200, b"[" * 50000, {}), (200, b"[]", {}),
                     (200, b'{"x": "' + b"x" * (2 * 1024 * 1024) + b'"}', {})):
            self.say = lambda n, said=said: said
            self.assertTrue(self.panel().ask("dentist")["hub"]["offline"], said[:1])
        self.assertEqual({p.split("?")[0] for p, _ in self.asked}, {"/xrnhub/api/v1/search"})

    def test_a_connection_dropped_meanwhile_is_made_again_once(self):
        panel = self.panel()
        self.assertFalse(panel.ask("dentist", id=1)["hub"]["offline"])
        self.say = lambda n: None if n == 2 else answer(result())
        self.assertFalse(panel.ask("dentist", id=2)["hub"]["offline"])
        self.say = lambda n: None
        self.assertTrue(panel.ask("dentist", id=3)["hub"]["offline"])
        self.assertLessEqual(len(self.asked), 5)

    def test_a_slow_hub_is_offline(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.say = lambda n: release.wait(20) and None
        began = time.monotonic()
        self.assertTrue(self.panel().ask("dentist")["hub"]["offline"])
        self.assertLess(time.monotonic() - began, 6)

    def test_it_asks_again_while_the_hub_is_still_reading(self):
        self.say = lambda n: answer(ready=False) if n < 3 else answer(result())
        panel = self.panel()
        panel.send({"id": 1, "q": "dentist"})
        groups = [a["groups"] for a in (panel.line() for _ in range(4)) if a["from"] == "hub"]
        self.assertEqual([len(g) for g in groups], [0, 0, 1])

    def test_someone_typing_is_answered_for_the_last_letter(self):
        first, release = threading.Event(), threading.Event()
        self.say = lambda n: first.set() or (release.wait(2) if n == 1 else None) and answer() or answer(result())
        panel = self.panel()
        for i, q in enumerate(("de", "den", "dent", "denti", "dentist")):
            panel.send({"id": i, "q": q})
            first.wait(5)
        time.sleep(0.5)  # the other four are in
        release.set()
        seen = []
        while ("hub", 4) not in seen or ("mail", 4) not in seen:
            said = panel.line()
            seen.append((said["from"], said["id"]))
        self.assertEqual([p for p, _ in self.asked], [f"/xrnhub/api/v1/search?q={q}&limit=5" for q in ("de", "dentist")])

    def test_what_the_panel_could_not_draw_is_left_out(self):
        bad = [result("mail"), result("notes"), result("evil"), result(id=5), result(title=None), result(title="<b>a\nb</b>", id="2"),
               result(id="3", marks=[[0, 99], [2, 1], "x", [0, True], [1, 3]], sub=7, figure="x" * 500, score="9"),
               result(id="4", open={"app": "web", "verb": "open", "url": "javascript:alert(1)"}), result(id="5", open={"app": ["x"], "verb": {}})]
        self.say = lambda n: answer(*bad)
        [group] = self.panel().ask("dentist", limit=50)["hub"]["groups"]
        self.assertEqual([r["id"] for r in group["results"]], ["2", "3", "4", "5"])
        plain, odd, unsafe, _ = group["results"]
        self.assertEqual((plain["title"], plain["marks"]), ("<b>a b</b>", []))
        self.assertEqual((odd["marks"], odd["sub"], len(odd["figure"]), odd["score"]), ([[1, 3]], "", 40, 0))
        self.assertIsNone(unsafe["open"])

    def test_what_is_typed_is_left_nowhere(self):
        mail = Mail(self.home)
        self.addCleanup(mail.close)
        mail.add("Dentist")
        secret = "zqxjv"
        before = snapshot(self.folder)
        panel = self.panel()
        for i, say in enumerate((lambda n: answer(result(title=secret)), lambda n: (200, b"{" + secret.encode(), {}), lambda n: None, lambda n: (401, b"", {}))):
            self.say = say
            panel.ask(f"{secret} {i}", id=i)
            with open(f"/proc/{panel.child.pid}/cmdline", "rb") as f:
                self.assertNotIn(secret.encode(), f.read())
        panel.send(b'{"id": 1, "q": "' + secret.encode())
        self.assertNotIn(secret.encode(), panel.end())
        after = snapshot(self.folder)
        self.assertEqual(set(after) - set(before), {os.path.join("run", "xrn-search", "refused")})
        for name in after:
            with open(os.path.join(self.folder, name), "rb") as f:
                self.assertNotIn(secret.encode(), f.read(), name)

    def test_the_real_hub_takes_a_token_made_for_search(self):
        import xrnhub
        from hublib import api, login, tokens
        data = os.path.join(self.folder, "data")
        support.make_home(self.home, [{"id": "1", "name": "Dentist's lamp", "quantity": 1}], user=support.USER)
        users = os.path.join(self.folder, "users")
        with open(users, "w") as f:
            f.write(f"{support.USER}:x\n")
        hub = xrnhub.Hub(data, users, self.home, os.path.join(support.ROOT, "web"))
        hub.background_tick()
        delay, login.FAIL_DELAY_S = login.FAIL_DELAY_S, 0
        self.addCleanup(setattr, login, "FAIL_DELAY_S", delay)
        was = getattr(xrnhub.Handler, "hub", None)
        xrnhub.Handler.hub = hub
        self.addCleanup(setattr, xrnhub.Handler, "hub", was)
        server = xrnhub.HubServer(("127.0.0.1", 0), xrnhub.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.configure(f"http://127.0.0.1:{server.server_address[1]}")
        self.give(hub.tokens.add(support.USER, "search panel", paths=tokens.clean_paths(["search"], api.ROUTES)))
        said = self.panel().ask("dent lamp")
        self.assertEqual([r["title"] for g in said["hub"]["groups"] for r in g["results"]], ["Dentist's lamp"])
        self.assertEqual(said["hub"]["groups"][0]["results"][0]["open"], {"app": "xrnhome", "verb": "item", "id": "1"})


class OpeningTests(Base):
    """What's run to open a result, with stand-ins for the programs."""

    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.folder, "bin")
        self.ran = os.path.join(self.folder, "ran")
        os.makedirs(self.bin)

    def program(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(f'#!/bin/sh\nprintf "%s\\0" "$0" "$@" > "{self.ran}.new" && mv "{self.ran}.new" "{self.ran}"\n')
        os.chmod(path, 0o755)

    def run_open(self, opens):
        if os.path.exists(self.ran):
            os.remove(self.ran)
        panel = Helper(self, self.home, runtime=self.runtime, path=f"{self.bin}:/usr/bin:/bin")
        panel.send({"open": opens})
        panel.end()  # the panel closes as it opens something
        end = time.monotonic() + 2
        while not os.path.exists(self.ran) and time.monotonic() < end:
            time.sleep(0.02)
        if not os.path.exists(self.ran):
            return None
        with open(self.ran) as f:
            return f.read().split("\0")[:-1]

    def test_a_link_goes_to_xdg_open_in_a_scope_of_its_own(self):
        self.program(os.path.join(self.bin, "systemd-run"))
        name, *argv = self.run_open({"app": "web", "verb": "open", "url": "https://example.com/a b"}) or ["nothing"]
        self.assertEqual(name, "nothing")  # a space: no address
        name, *argv = self.run_open({"app": "web", "verb": "open", "url": "https://example.com/$(id);`id`?q='a'"})
        self.assertTrue(name.endswith("/systemd-run"))
        self.assertEqual(argv[:3], ["--user", "--scope", "--quiet"])
        self.assertEqual(argv[argv.index("--") + 1:], ["xdg-open", "https://example.com/$(id);%60id%60?q=%27a%27"])
        self.assertFalse(any("example" in a for a in argv[:argv.index("--")]))  # systemd writes its description in the journal

    def test_a_page_of_the_servers_goes_to_the_window_or_else_the_browser(self):
        self.program(os.path.join(self.bin, "systemd-run"))
        folder = os.path.join(self.home, ".config", "xrn-search")
        os.makedirs(folder)
        with open(os.path.join(folder, "config.json"), "w") as f:
            json.dump({"server": "https://hub.example/xrnhub"}, f)
        item = {"app": "xrnhome", "verb": "item", "id": "lamp-1"}
        self.assertEqual(self.run_open(item)[-2:], ["xdg-open", "https://hub.example/xrnhome/#/item/lamp-1"])
        image = os.path.join(self.home, "Applications", "xrnhub.AppImage")
        self.program(image)
        argv = self.run_open(item)
        self.assertEqual(argv[argv.index("--") + 1:], ["env", "NO_CLEANUP=1", f"TMPDIR={self.home}/.cache/xrnhub", image, "--appimage-extract-and-run",
                                                       "--open=/xrnhome/#/item/lamp-1"])

    def test_what_is_not_in_the_table_opens_nothing(self):
        self.program(os.path.join(self.bin, "systemd-run"))
        self.program(os.path.join(self.bin, "xdg-open"))
        for opens in ({"app": "web", "verb": "open", "url": "file:///etc/passwd"}, {"app": "xrnhome", "verb": "item", "id": "../x"}, "x", None):
            self.assertIsNone(self.run_open(opens), opens)


class InstallTests(Base):
    def install(self, *args):
        env = {"HOME": self.home, "PATH": "/usr/bin:/bin", "USER": "alex"}
        return subprocess.run(["sh", os.path.join(LAUNCHER, "install.sh"), *args], env=env, cwd="/", capture_output=True, text=True, check=False)

    def test_it_installs_for_this_user_and_again(self):
        menu = os.path.join(self.home, ".config", "omarchy", "extensions", "omarchy-menu.jsonc")
        os.makedirs(os.path.dirname(menu))
        with open(menu, "w") as f:
            f.write("{\n  // mine\n}\n")
        before = snapshot(os.path.dirname(menu))
        done = self.install("https://hub.example/xrnhub")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(snapshot(os.path.dirname(menu)), before)  # the owner's own: its row is printed
        command = os.path.join(self.home, ".local", "bin", "xrn-search")
        self.assertTrue(os.access(command, os.X_OK))
        with open(os.path.join(self.home, ".config", "xrn-search", "config.json")) as f:
            self.assertEqual(json.load(f), {"server": "https://hub.example/xrnhub"})
        mail = Mail(self.home)
        mail.add("Dentist")
        mail.close()
        said = subprocess.run([command, "--serve", "--only", "mail"], input='{"id": 1, "q": "dent"}\n', env={"HOME": self.home, "PATH": "/usr/bin:/bin"},
                              capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(said.stdout)["groups"][0]["count"], 1)
        [plugin] = os.listdir(os.path.join(self.home, ".config", "omarchy", "plugins"))
        folder = os.path.join(self.home, ".config", "omarchy", "plugins", plugin)
        with open(os.path.join(folder, "manifest.json")) as f:
            self.assertEqual(json.load(f)["id"], plugin)
        self.assertTrue(plugin.endswith(".xrnsearch"))
        for root, _, files in os.walk(folder):
            for name in files:
                self.assertFalse(os.path.islink(os.path.join(root, name)), name)
                with open(os.path.join(root, name), "rb") as f:
                    self.assertNotIn(b"@USER@", f.read(), name)
        for tile in ("xrncal", "xrnwal", "xrnhome", "xrnloop", "xrnmark", "xrnimg", "xrnins", "xrnmail", "xrnnote"):
            self.assertTrue(os.path.exists(os.path.join(folder, "apps", f"{tile}.svg")), tile)
        self.assertIn(f'"action":"omarchy-shell shell toggle {plugin}"', done.stdout)
        # Again, as an update: what was there before and isn't any more goes, and the address stays.
        with open(os.path.join(folder, "Old.qml"), "w") as f:
            f.write("")
        self.assertEqual(self.install().returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(folder, "Old.qml")))
        with open(os.path.join(self.home, ".config", "xrn-search", "config.json")) as f:
            self.assertEqual(json.load(f), {"server": "https://hub.example/xrnhub"})

    def test_an_address_that_is_none(self):
        for address in ("http://hub.example/xrnhub", "hub.example", 'https://x"; rm -rf ~', "https://a b", "https://x/\n"):
            done = self.install(address)
            self.assertNotEqual(done.returncode, 0, address)
            self.assertEqual(os.listdir(self.home), [])

    def test_without_omarchy_only_the_command(self):
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".config", "omarchy")))


if __name__ == "__main__":
    unittest.main()
