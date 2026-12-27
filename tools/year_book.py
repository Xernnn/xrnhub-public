#!/usr/bin/env python3
"""A year as a book: a cover, then two pages a month with its photos, songs of the day and habits.

    python3 tools/year_book.py <year> <folder> --hub <address of xrnhub> --photos <address of xrnimg>
                               [--mirror ~/Backups/xrnimg] [--chrome <headless chromium>]

Everything is read, nothing is sent: habits and songs from the hub's API (its token in the keyring, or
XRNHUB_TOKEN), the photo list from xrnimg (its login in the keyring's netrc), and the pictures
themselves from the laptop's own mirror. The folder gets book.html, book.pdf and year.json.

Photos: those in the album "Year <year>" in xrnimg come first. A month with fewer than SHOWN of them is
filled with camera photos, each from a day of its own, spread over the month; never a screenshot or one
archived or in the bin.

year.json is the owner's and is only ever added to: a title, a line for each month, and which habits are
shown. Money and health aren't in the book at all.
"""
import argparse
import calendar
import concurrent.futures
import datetime
import html
import json
import netrc
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

SHOWN = 6
CAMERA = 6_000_000  # pixels: a phone's camera makes more, a saved or sent picture less
ARCHIVED, TRASHED, DAMAGED, SCREENSHOT = 2, 4, 32, 256
SONG_EPOCH, SONG_EPOCH_DAY = datetime.date(2026, 10, 18), 263  # as xrnins counts its days
MONTHS = calendar.month_name[1:]


def song_date(day):
    return SONG_EPOCH + datetime.timedelta(days=day - SONG_EPOCH_DAY)


def usable(item):
    """Whether a row of xrnimg's index can be in the book: a sound photo, not hidden away."""
    return item[5] == 0 and not item[6] & (ARCHIVED | TRASHED | DAMAGED)


def pick(items, chosen, month, shown=SHOWN):
    """The month's photos in order of time: the album's first, then camera photos of days without one."""
    mine = [i for i in items if i[2].startswith(month) and usable(i)]
    out = [i for i in mine if i[0] in chosen]
    if len(out) > shown:
        return sorted(spread(sorted(out, key=lambda i: i[10]), shown), key=lambda i: i[10])
    days = {}
    for i in mine:
        if not i[6] & SCREENSHOT and i[3] * i[4] >= CAMERA:
            days.setdefault(i[2], []).append(i)
    for i in out:
        days.pop(i[2], None)
    # The middle one of a day: neither the first try nor the last.
    one = [sorted(v, key=lambda i: i[10])[len(v) // 2] for _, v in sorted(days.items())]
    return sorted(out + spread(one, shown - len(out)), key=lambda i: i[10])


def spread(row, n):
    """[n] of a row, as evenly as they come."""
    if n <= 0:
        return []
    return row if len(row) <= n else [row[int((k + 0.5) * len(row) / n)] for k in range(n)]


def habit_rows(entries, habits, year, month):
    """Each habit's days of a month, in the habits' own order; one never done that month is left out."""
    done = {}
    for e in entries:
        if e.get("done"):
            done.setdefault(e["habit"], set()).add(e["date"])
    size = calendar.monthrange(year, month)[1]
    rows = []
    for h in habits:
        days = [f"{year}-{month:02}-{d:02}" in done.get(h["id"], ()) for d in range(1, size + 1)]
        if any(days):
            rows.append((h["name"], days))
    return rows


def merged(kept, year, habits):
    """year.json with what is missing from it; nothing the owner wrote changes."""
    out = dict(kept)
    out.setdefault("title", str(year))
    out["months"] = {m: (kept.get("months") or {}).get(m, "") for m in MONTHS}
    shown = dict(kept.get("habits") or {})
    for h in habits:
        shown.setdefault(h["name"], True)
    out["habits"] = shown
    return out


CSS = """
@page{size:297mm 210mm;margin:0}*{box-sizing:border-box}html,body{margin:0;background:#fff;color:#1b1b1a}
body{font:9.5pt/1.45 "MiSans Latin","Noto Sans CJK JP",sans-serif}
section{width:297mm;height:210mm;padding:13mm;page-break-after:always;overflow:hidden;position:relative}
section:last-child{page-break-after:auto}h1,h2,p{margin:0}
.cover{padding:0}.cover img{width:100%;height:100%;object-fit:cover}.cover.bare{display:flex;align-items:flex-end;padding:20mm}
.cover h1{font-size:64pt;font-weight:500;line-height:1}.cover:not(.bare) h1{position:absolute;left:16mm;bottom:14mm;color:#fff;text-shadow:0 0 6mm #0009}
.photos{display:grid;gap:3mm;height:100%;min-height:0}.photos img{width:100%;height:100%;min-height:0;min-width:0;object-fit:cover;display:block}
.n1{grid:1fr/1fr}.n2{grid:1fr/1fr 1fr}.n3{grid:1fr 1fr/2fr 1fr}.n3 :first-child{grid-row:span 2}.n4{grid:1fr 1fr/1fr 1fr}
.n5{grid:1fr 1fr/repeat(6,1fr)}.n5 img{grid-column:span 2}.n5 :nth-child(-n+2){grid-column:span 3}.n6{grid:1fr 1fr/repeat(3,1fr)}
.facts{display:flex;flex-direction:column}.facts h2{font-size:30pt;font-weight:500;line-height:1.1}.line{font-size:13pt;margin-top:2mm;color:#444}
.low{margin-top:auto;display:grid;grid-template-columns:1fr 1fr;gap:12mm;align-items:end}
.songs{display:grid;grid-template-columns:7mm 1fr;gap:.6mm 2mm;font-size:8pt;line-height:1.35}.songs b{font-weight:400;color:#888;text-align:right}
.songs span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.songs i{font-style:normal;color:#888}
.habit{margin-top:3mm}.habit p{display:flex;justify-content:space-between}.habit p b{font-weight:400;color:#888}.days{display:flex;gap:1mm;margin-top:.8mm}
.days i{flex:1;height:2.6mm;border-radius:.6mm;background:#ececea}.days i.on{background:#3d6b57}
"""


def page(year, words, months, cover):
    e = html.escape
    out = [f"<!doctype html><meta charset=utf-8><title>{e(words['title'])}</title><style>{CSS}</style>"]
    title = f"<h1>{e(words['title'])}</h1>"
    out.append(f'<section class="cover"><img src="{e(cover)}">{title}</section>' if cover else f'<section class="cover bare">{title}</section>')
    for name, photos, songs, habits in months:
        line = words["months"].get(name, "").strip()
        if not (photos or songs or habits or line):
            continue
        if photos:
            out.append(f'<section><div class="photos n{len(photos)}">' + "".join(f'<img src="{e(p)}">' for p in photos) + "</div></section>")
        out.append(f'<section class="facts"><h2>{name}</h2>' + (f'<p class="line">{e(line)}</p>' if line else "") + '<div class="low"><div class="songs">')
        out += [f"<b>{d.day}</b><span>{e(t)} <i>{e(a)}</i></span>" for d, t, a in songs]
        out.append("</div><div>")
        for habit, days in habits:
            bars = "".join('<i class="on"></i>' if on else "<i></i>" for on in days)
            out.append(f'<div class="habit"><p>{e(habit)}<b>{sum(days)}</b></p><div class="days">{bars}</div></div>')
        out.append("</div></div></section>")
    return "\n".join(out)


def ask(url, headers):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
        return json.load(r)


def secret(name):
    if os.environ.get("XRNHUB_TOKEN"):
        return os.environ["XRNHUB_TOKEN"]
    return subprocess.run(["xrn-secret", "get", name], check=True, capture_output=True, text=True).stdout.strip()


def basic(address, path):
    import base64
    login = netrc.netrc(path).authenticators(urllib.parse.urlsplit(address).hostname)
    if not login:
        sys.exit("No login for the photos in " + path)
    return {"Authorization": "Basic " + base64.b64encode(f"{login[0]}:{login[2]}".encode()).decode()}


def write(path, text):
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".new", path)


def printed(sha, home, folder):
    """The picture as the book uses it: turned upright, at most 2,400 px, without what the camera wrote in it."""
    to = os.path.join(folder, "pictures", sha[:16] + ".jpg")
    if not os.path.exists(to):
        source = os.path.join(home, "blobs", sha[:2], sha)
        if not os.path.exists(source):
            return None
        done = subprocess.run(["magick", source + "[0]", "-auto-orient", "-resize", "2400x2400>", "-strip", "-quality", "88", to + ".new.jpg"], capture_output=True,
                              env={**os.environ, "MAGICK_THREAD_LIMIT": "2"})
        if done.returncode or not os.path.exists(to + ".new.jpg"):
            return None
        os.replace(to + ".new.jpg", to)
    return "pictures/" + os.path.basename(to)


def chromium():
    base = os.path.expanduser("~/.cache/ms-playwright")
    for root, _, files in sorted(os.walk(base), reverse=True):
        for f in ("chrome-headless-shell", "headless_shell"):
            if f in files:
                return os.path.join(root, f)
    return shutil.which("chromium")


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("year", type=int)
    a.add_argument("folder")
    a.add_argument("--hub", required=True)
    a.add_argument("--photos", required=True)
    a.add_argument("--mirror", default=os.path.expanduser("~/Backups/xrnimg"))
    a.add_argument("--netrc", default=os.path.join(os.environ.get("XDG_RUNTIME_DIR", ""), "xrn-secret", "hub.netrc"))
    a.add_argument("--chrome", default=None)
    a = a.parse_args(argv)
    os.umask(0o077)
    os.makedirs(os.path.join(a.folder, "pictures"), exist_ok=True)

    hub, token = a.hub.rstrip("/") + "/api/v1", {"Authorization": "Bearer " + secret("hub-api-token")}
    habits = ask(hub + "/habits", token)["habits"]
    entries = []
    for m in range(1, 13):
        last = calendar.monthrange(a.year, m)[1]
        entries += ask(f"{hub}/habits/entries?from={a.year}-{m:02}-01&to={a.year}-{m:02}-{last}", token)["entries"]
    songs = ask(hub + "/songs", token)["songs"]

    login, img = basic(a.photos, a.netrc), a.photos.rstrip("/")
    items = ask(img + "/api/index", login)["items"]
    albums = ask(img + "/api/albums", login)["albums"]
    album = next((x for x in albums if x["title"].strip().lower() == f"year {a.year}" and not x["deleted"]), None)
    chosen = {i if isinstance(i, str) else i["id"] for i in ask(f"{img}/api/albums/{album['id']}", login)["items"]} if album else set()
    users = [u for u in os.listdir(os.path.join(a.mirror, "users")) if os.path.isdir(os.path.join(a.mirror, "users", u, "blobs"))]
    if len(users) != 1:
        sys.exit("The mirror holds more than one person's photos" if users else "No photos in the mirror")
    home = os.path.join(a.mirror, "users", users[0])

    kept_at = os.path.join(a.folder, "year.json")
    kept = {}
    if os.path.exists(kept_at):
        with open(kept_at, encoding="utf-8") as f:
            kept = json.load(f)  # a slip of the pen in it stops here, and it stays as it is
    words = merged(kept, a.year, habits)
    write(kept_at, json.dumps(words, ensure_ascii=False, indent=2) + "\n")

    shown = [h for h in habits if words["habits"].get(h["name"], True)]
    months, missing, count = [], 0, 0
    taken = [pick(items, chosen, f"{a.year}-{m:02}") for m in range(1, 13)]
    shas = {i[1] for month in taken for i in month}
    with concurrent.futures.ThreadPoolExecutor(4) as four:
        made = dict(zip(shas, four.map(lambda sha: printed(sha, home, a.folder), shas)))
    for m, name in enumerate(MONTHS, 1):
        picked = [made[i[1]] for i in taken[m - 1]]
        missing += picked.count(None)
        photos = [p for p in picked if p]
        count += len(photos)
        played = sorted((song_date(s["day"]), s["title"], s["artists"]) for s in songs if (song_date(s["day"]).year, song_date(s["day"]).month) == (a.year, m))
        months.append((name, photos, played, habit_rows(entries, shown, a.year, m)))
    cover = next((i for i in sorted(items, key=lambda i: i[10]) if i[2].startswith(str(a.year)) and usable(i) and i[6] & 1), None)
    write(os.path.join(a.folder, "book.html"), page(a.year, words, months, cover and printed(cover[1], home, a.folder)))

    chrome = a.chrome or chromium()
    if not chrome:
        sys.exit("book.html is written; no Chromium to print it with")
    with tempfile.TemporaryDirectory() as profile:
        pdf = os.path.abspath(os.path.join(a.folder, "book.pdf"))
        subprocess.run([chrome, "--headless", "--no-sandbox", "--user-data-dir=" + profile, "--no-pdf-header-footer", "--print-to-pdf=" + pdf + ".new",
                        "file://" + urllib.parse.quote(os.path.abspath(os.path.join(a.folder, "book.html")))], check=True, capture_output=True, timeout=300)
        os.replace(pdf + ".new", pdf)
    print(f"{count} photos ({len(chosen)} in the album), {sum(len(m[2]) for m in months)} songs, {len(shown)} habits" + (f"; {missing} photos not on this laptop" if missing else ""))


if __name__ == "__main__":
    main()
