"""Read-only API tokens: what a script or an assistant holds instead of the password.

The sync password signs in to every xrn service and can write to all of them: replace xrnrule's
blocks, empty a wallet. A token reads /api/v1 on the hub and nothing else, so handing one out risks
what it can see, never what it can change, and revoking it touches no device.

A token reads `xrnhub_<id>_<secret>`. Only a SHA-256 of the secret is kept, in
`<data>/users/<user>/tokens.json`, so a copy of that file signs no one in. The secret is 32 random
bytes, which no guessing reaches, so a fast hash is enough and no bcrypt is paid per request. A
user taken out of the users file loses their tokens with it.

Made and revoked on the server itself, where the data folder is:

    python3 xrnhub.py token add NAME [--paths health/weight,calendar,...] [--user USER] --data D --users U
    python3 xrnhub.py token list [--user USER] --data D --users U
    python3 xrnhub.py token revoke ID [--user USER] --data D --users U

`--paths` limits a token to those parts of /api/v1 (each with what's under it); a token made without
reads all of it. Elsewhere it is answered 403, which isn't a wrong login. When each token was last
used goes to tokens-seen.json beside tokens.json, at most every SEEN_S, and `token list` shows it.

The running server reads the file again when it changes, so a new or revoked token counts at once.
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time

from . import login

PREFIX = "xrnhub_"
TOKEN = re.compile(r"xrnhub_([0-9a-f]{8})_([A-Za-z0-9_-]{43})")
TOKEN_ID = re.compile(r"[0-9a-f]{8}")
NAME = re.compile(r"[^\x00-\x1f\x7f]{1,60}")
MAX_TOKENS = 50
API = "/api/v1"
API_PATH = re.compile(r"/api/v1(?:/[a-z0-9-]+)*")
SEEN_S = 600  # when a token was last used is written down at most this often


def clean_paths(paths, routes):
    """[paths] as a token keeps them: each "/api/v1/..." (given with or without that start), a part
    of the API [routes] has, so a typo can't make a token that reads nothing. Raises ValueError."""
    out = []
    for raw in paths:
        path = raw.strip().rstrip("/")
        if path and not path.startswith("/"):
            path = f"{API}/{path}"
        if not API_PATH.fullmatch(path) or not any(r == path or r.startswith(path + "/") for r in routes):
            raise ValueError(f"no part of the API is {raw!r}")
        if path not in out:
            out.append(path)
    if not out:
        raise ValueError("give at least one path")
    return out


def reaches(entry, path):
    """Whether a token's entry reads [path]: any, without paths; else a path it lists, or under one."""
    paths = entry.get("paths")
    if not isinstance(paths, list):
        return True
    path = path.rstrip("/") or "/"
    return any(isinstance(p, str) and (path == p or path.startswith(p + "/")) for p in paths)


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


class Tokens:
    def __init__(self, data_dir, names, clock=time.time):
        self.data_dir = data_dir
        self.names = names  # the users file's users, read fresh each time
        self.clock = clock
        self.lock = threading.Lock()
        self.cache = {}  # user -> (mtime, tokens)
        self.seen = {}  # user -> {id: unix seconds}, as tokens-seen.json has them

    def path(self, user):
        return os.path.join(self.data_dir, "users", user, "tokens.json")

    def seen_path(self, user):
        return os.path.join(self.data_dir, "users", user, "tokens-seen.json")

    def last_used(self, user):
        """{token id: when it was last used, unix seconds}, as written down."""
        try:
            with open(self.seen_path(user), encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError, RecursionError):
            return {}
        return {k: v for k, v in doc.items() if isinstance(v, int)} if isinstance(doc, dict) else {}

    def note(self, user, token_id):
        """Writes down that [token_id] was used now, if it last was SEEN_S ago or more: one small
        write per token per SEEN_S, never one per request."""
        now = int(self.clock())
        with self.lock:
            seen = self.seen.get(user)
            if seen is None:
                seen = self.seen[user] = self.last_used(user)
            if now - seen.get(token_id, 0) < SEEN_S:
                return
            listed = {t.get("id") for t in self.cache.get(user, (0, []))[1]}
            seen = self.seen[user] = {k: v for k, v in seen.items() if k in listed}  # revoked ones go
            seen[token_id] = now
            path = self.seen_path(user)
            try:
                tmp = f"{path}.{os.getpid()}.tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(seen, f, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            except OSError as e:  # the read counts all the same
                sys.stderr.write(f"{path} not written: {e}\n")

    def read(self, user):
        path = self.path(user)
        try:
            stamp = os.stat(path).st_mtime_ns
        except OSError:
            return []
        with self.lock:
            hit = self.cache.get(user)
            if hit and hit[0] == stamp:
                return hit[1]
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            doc = None
        found = doc.get("tokens") if isinstance(doc, dict) else None
        found = [t for t in found if isinstance(t, dict)] if isinstance(found, list) else []
        with self.lock:
            self.cache[user] = (stamp, found)
        return found

    def write(self, user, found):
        path = self.path(user)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"tokens": found}, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def check(self, header, path=API):
        """(user, False) for a `Authorization: Bearer xrnhub_...` that reads [path]; (None, True) for
        a right token whose paths don't include it; (None, False) for anything else."""
        if not header or not header.startswith("Bearer "):
            return None, False
        m = TOKEN.fullmatch(header[7:].strip())
        if not m:
            return None, False
        token_id, secret = m.groups()
        want = digest(secret)
        for user in self.names():
            for t in self.read(user):
                if t.get("id") == token_id and hmac.compare_digest(str(t.get("sha256", "")), want):
                    if not reaches(t, path):
                        return None, True
                    self.note(user, token_id)
                    return user, False
        return None, False

    def user_for(self, header, path=API):
        """The user a `Authorization: Bearer xrnhub_...` header belongs to, if it reads [path], else None."""
        return self.check(header, path)[0]

    def add(self, user, name, paths=None):
        """A new token's full text, shown once; only its hash is kept. With [paths] (from
        clean_paths) it reads only those parts of /api/v1."""
        if not NAME.fullmatch(name):
            raise ValueError("a name is 1 to 60 characters, with no control characters")
        found = self.read(user)
        if len(found) >= MAX_TOKENS:
            raise ValueError(f"{user} already has {MAX_TOKENS} tokens; revoke one first")
        taken = {t.get("id") for t in found}
        token_id = secrets.token_hex(4)
        while token_id in taken:
            token_id = secrets.token_hex(4)
        secret = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        entry = {"id": token_id, "name": name, "sha256": digest(secret), "created": int(time.time())}
        if paths:
            entry["paths"] = list(paths)
        self.write(user, [*found, entry])
        return f"{PREFIX}{token_id}_{secret}"

    def revoke(self, user, token_id):
        found = self.read(user)
        kept = [t for t in found if t.get("id") != token_id]
        if len(kept) == len(found):
            return False
        self.write(user, kept)
        return True


def cli(argv):
    p = argparse.ArgumentParser(prog="xrnhub.py token", description="Read-only tokens for /api/v1.")
    p.add_argument("action", choices=("add", "list", "revoke"))
    p.add_argument("what", nargs="?", help="add: the token's name, for you to recognise it; revoke: its id")
    p.add_argument("--user", help="whose data it reads (default: the first user in the users file)")
    p.add_argument("--paths", help="add: the parts of /api/v1 it may read, comma-separated, such as "
                                   "health/weight,calendar (default: all of it)")
    p.add_argument("--data", required=True, help="the hub's data folder")
    p.add_argument("--users", required=True, help="the htpasswd file the hub reads")
    args = p.parse_args(argv)
    names = login.read_names(os.path.expanduser(args.users))
    user = args.user or next(iter(names), None)
    if not user or user not in names:
        sys.exit(f"no such user in {args.users}")
    store = Tokens(os.path.expanduser(args.data), lambda: names)
    if args.action == "add":
        if not args.what:
            sys.exit("give the token a name, such as: token add laptop-scripts")
        try:
            paths = None
            if args.paths is not None:
                from . import api  # the routes; only the command line needs them

                paths = clean_paths(args.paths.split(","), api.ROUTES)
            text = store.add(user, args.what, paths)
        except ValueError as e:
            sys.exit(str(e))
        print(text)
        where = " ".join(paths) if paths else "/xrnhub/api/v1"
        print(f"Reads {user}'s data at {where}. It isn't shown again; revoke it with: token revoke {text[7:15]}",
              file=sys.stderr)
    elif args.action == "list":
        used = store.last_used(user)
        for t in store.read(user):
            made = time.strftime("%Y-%m-%d %H:%M", time.localtime(t.get("created", 0)))
            last = used.get(t.get("id"))
            last = f"used {time.strftime('%Y-%m-%d %H:%M', time.localtime(last))}" if last else "never used"
            paths = t.get("paths")
            reads = " ".join(p for p in paths if isinstance(p, str)) if isinstance(paths, list) else "all of /api/v1"
            print(f"{t.get('id')}  {made}  {last}  {t.get('name')}  {reads}")
    else:
        if not args.what or not TOKEN_ID.fullmatch(args.what):
            sys.exit("give the id that `token list` shows")
        if not store.revoke(user, args.what):
            sys.exit(f"{user} has no token {args.what}")
        print(f"Revoked {args.what}.", file=sys.stderr)
