# How xrnhub works

## Why it reads files

The hub runs on the same machine as the services it shows, so it reads their files. That needs no
stored password and adds no load to them.

| App | What it reads | How |
|---|---|---|
| xrnloop | `xrnloop-sync/data/users/<user>/loop.sqlite` | SQLite, opened read-only |
| xrnrule | `xrnrule-sync/data/users/<user>/state.json`, `events.jsonl` | JSON, swapped in by rename |
| xrnwal | `xrnwal-sync/data/users/<user>/state.json` | JSON, swapped in by rename |
| xrnhome | `xrnhome-sync/data/users/<user>/state.json` | JSON, swapped in by rename |
| Calendar | `radicale/collections/collection-root/<user>/*/*.ics` | Parsed once, again when a file changes |
| xrnins | `xrnins/data/xrnins.sqlite`, one list, the owner's | SQLite, opened read-only, for the API |
| xrnmail | `xrnmail-sync/data/users/<user>/state.json`, the settings its laptop and phone apps share (never mail) | JSON, swapped in by rename; only its threads are counted |
| xrnmark | `xrnmark-sync/data/users/<user>/bookmarks.json`, the bookmark tree its browsers share (never history) | JSON, swapped in by rename; counted for the Apps page, and read for search, with `tabs.json`, each browser's open tabs |
| xrnimg | `xrnimg-sync/data/users/<user>/photos.sqlite`, for the Data and Apps pages and search, and `xrnimg-sync/data/places.sqlite`, the names of places | SQLite, opened read-only; when each item came in, and for search the albums' titles, the places' names and how many photos a day has, trash left out |
| xrnlrn | `xrnlrn-sync/data/users/<user>/cards.sqlite`, its `days` table alone | SQLite, opened read-only; only how many cards were answered each day |
| xrnnote, xrnmoni, xrndrop, xrndoc | their folders (xrnmoni's `data/`, its installers in `downloads/` aside) | Never opened: their files are counted and their sizes and times read, as xrnnote holds ciphertext, xrnmoni a child's screen time, xrndrop sealed drops on their way and xrndoc sealed papers |

xrndoc was called xrndocs until 2026-12-16, with its folder, runit service and log all
`xrndocs-sync` and its public path `/xrndocs`; xrnlrn was xrncards, with `xrncards-sync` and
`/xrncards`. Each one's own deploy moves them, and that can land before the hub's or after it, so
while only the old names are there the hub reads those (`machine.home_folder`, `Machine.runit_path`)
and the Server page counts the old public path as published (`watcher.published`). The new names win
as soon as the folder has moved, with no restart; the old paths stay published as aliases for the old
phone apps until those are gone. The monitor's history kept under the old names takes the new ones
the first time the hub starts (`metrics.RENAMED`). The phone has each new app (`com.xern.xrndoc`,
`com.xern.xrnlrn`) beside the old one until it has synced, so the Apps page shows the old one's
version while it is the only one there (`oldPackage`). All of these go once both deploys have run and
the old phone apps are gone.

A service that isn't set up, or a file that won't parse, reads as empty. The page shows less; it
doesn't fall over.

The cost is coupling to those formats. `server/hublib/sources.py` is the only file that knows them,
bar two small things the Apps page needs: which files' times say an app last wrote, and the update
folders' `app.json` and `updates.xml` (both in `hublib/apps.py`).

## Why ticks go through xrnloop

A habit ticked here has to be a real tick: on the phone at its next sync, and counted by xrnrule. So
the browser writes it, with `POST /xrnloop/api/changes`, the same call xrnloop's own web app makes.
The sign-in cookie is shared and the origin is the same, so this needs no stored password, and the
hub's server stays read-only on everything it doesn't own. The day's answer says where to send it
(`habits.writeTo`), so the path can follow a rename.

A write carries `max(now, the record's mtime + 1)`, and the record's notes, so it wins over what it
replaces and doesn't wipe a note. The tile changes first and comes back if the write fails. Writes go
one at a time, so quick taps can't land out of order. If a write loses to a newer record from another
device, the page reads the truth back.

A day xrnloop's server wrote by one of its own rules says which in its database (`entries.auto`,
since 2026-12-04; xrnloop's XRNLOOP.md, "Where a tick came from"), and each habit row on `/api/today`
and `/api/day` carries it as `auto` ("weight", "calendar", ... or null), which Today draws as a bolt.
A write from here doesn't send it, and the server clears it on any write that changes the day, so
the tile drops the bolt when tapped. An older xrnloop-sync has no such column: nothing is marked.

xrnrule is different: its state is one merged document with tamper rules, so nothing here writes it.
The page shows what a block is waiting for, and unlocking stays on the devices. That is also why a
nudge can only show a card.

## What the hub keeps

Only these are its own, in `data/users/<user>/`:

- `hub.sqlite`: events apps send to `/api/events` and which nudges fired, kept 400 days; the
  health records xrnfit sends to `/api/health`, kept for good; and xrnkey's personal words
  (`keyboard_words`), kept for good too, a deletion for 90 days (see "The keyboard"); and xrnpi's
  recordings (`piano_takes`), the same (see "The piano"). Health is the one source with no
  copy anywhere else: Health Connect on the phone keeps only what's recent, and the vendor apps it
  replaced are gone. It sits in `hub.sqlite` because the laptop's backup copies that file with
  SQLite's backup, so it's consistent even mid-write. `xrnhub.py health export` and the Data page's
  download write it out as JSON or CSV too (api.md, "Exporting health").
- `monitor.sqlite`: the monitor's history, one file for the machine. Losing it loses charts, nothing
  else, so it isn't backed up.
- `rules.json`: the nudge rules. Edits need `If-Match`, so two tabs can't overwrite each other.
- `tokens.json`: the read-only API tokens, as SHA-256 hashes, each with the parts of `/api/v1` it
  may read if it was limited. Losing it loses the tokens, nothing else. `tokens-seen.json` beside it
  says when each was last used, written at most every 10 minutes.
- `update/<app>/` for xrnkey, xrnfit, xrntool, xrnwea and xrnpi: the app's newest release, an `app.json`
  and its APK, which each app's release script copies in. Not backed up: the script can publish it
  again.

Everything else is worked out from the sources on each request.

## Days

A day is a habit day, as in xrnloop and xrnrule: 01:30 belongs to the day before when the day
starts at 03:00. The start hour comes from xrnloop.

A day counts toward this week's score only if at least a third of its habits have an entry. Otherwise it
wasn't logged, which isn't the same as doing nothing. A habit that isn't archived hasn't stopped,
however long since its last entry, so its quiet days still count against "was this day logged".
Pages still show a thin day: a tick on an old day has to appear even if the day is too thin to count.

A habit's month shows its share of the days anything was logged, for the same reason.

Health keeps its own days, the calendar's: a reading counts on the day it starts, a sleep on the
day it ends (`hublib/health.py`). A page that shows a date shows that date's health, without moving
it to habit days. So between midnight and the day's start hour, while the pages still show
yesterday, the health they show is yesterday's calendar day too, and the steps walked after
midnight appear in the morning, when the page turns over. Nothing is counted twice or lost, and on
Review each column is the same date for the habit strips and the health strips beneath them.
Moving health onto habit days instead would make a page's Monday a different Monday from the
API's and from the one xrnfit shows on the phone.

## Screen time on Review

xrnrule's devices send their time per app and site a day to xrnrule-sync, which keeps it in
`usage.json`; the hub reads that file as it reads the others, and never writes it. Review's Screen
card has a strip per device over the habit strips' 30 days (the devices name their days by the
calendar, kept as dates, like health), with the last finished week's average a day and total, and
that week's top apps and sites (the seven days to yesterday, as the tiles' weeks). A day's time is
its apps' time; a site's time is part of its browser's, as xrnrule's own page counts it, so sites
are listed but never added in. An app is counted per device, since a laptop app and a phone package
are two. A device id starting "phone" or "laptop" is that device. The Screen tile is the same figure
for all devices, against the week before. Nothing about blocks: the Screen card on Today and the
Stopped card are for those.

The phone app's Review draws the same tile and card from the same field (`screen` in
`/api/review`): the tile as "Screen a day" with the change by the minute, the card as a strip a
device with its average a day and its week, then the apps (with their device when there are two)
and the sites. An older hub without the field shows neither.

## Health on the pages

Review has a card for it beside the habits: a strip per measure over the habit strips' 30 days,
with the month's average and the latest. Steps and sleep are amounts, drawn as bars from zero;
resting heart rate, weight, SpO2 and stress are levels, drawn as dots between the month's lowest
and highest, so a kilo shows. Each strip has its own scale and no two share an axis. A measure
that hasn't come in this month gets no row, and the card goes when nothing has. Today's steps are
left out of the steps average: a day still going would pull it down all morning. A tap on a day
opens the day sheet, which lists that day's health with the sleep's stages, where there's room for
them. The table under the card has every number, so nothing depends on hovering.

Distance and active energy (since 2026-11-17, sent by xrnfit from the watch's minutes) are kept and
served by the API, day by day and as today's totals, but no page draws them yet: they follow
steps so closely that a strip each would mostly repeat the steps one.

Today has a tile for each of four: the day's steps so far, the night that ended that morning (the
night before until it comes in), the newest resting heart rate and the newest weighing, each over
the last two weeks. Steps and sleep are bars against the fortnight's average, the other two dots.
When nothing has come in for six hours, the steps tile says when the last reading did instead of
the average. A weight's change is against the weighing nearest a week before it, from 4 to 14 days
back, and every source's weighings count, as they do for weight everywhere; with none in that span
the tile gives the weight alone. The phone app has no Today, so these are the page's only.

Things on Today open in their own apps through the Search page's table (`docs/search.md`, "Opening a
result"). `/api/today` names what each opens as a search result does, in `open`, on calendar items,
countdowns and what's about to expire; `home.shopping` stays a list of names, with what they open
beside it in `home.shoppingOpen`, in the same order, null for one without an id. The page draws
those without anything to open as plain rows.

## Nudges

A rule is a list of conditions, all of which must hold. Its one effect is a card on Today, checked
each time the page asks, so a card goes the moment it stops being true. A card's menu hides it for
the rest of the day, or turns its rule off: the page reads the rules and saves them back with that
one off, under `If-Match`, and puts the switch onto the newer rules once if they changed in between.
Today's answer counts the rules that are off (`nudgesOff`), and while any is, the page lists every
rule with its switch at its foot, folded. Each rule that fires is written down once a day in
`hub.sqlite`, in the background too, and a dismissal is kept against that. A time in a rule ("after
20:00") counts the hours after midnight as the habit day's they are: with days starting at 03:00,
00:30 is still after 20:00, until the new day begins.

"Not weighed yet" (`not_weighed`, after 20:00) is there for ⚖️, which xrnloop's server closes to X
when a habit day ends without a weighing: it holds when no weighing of any source started in the
habit day so far (its start hour to the next day's, as xrnloop counts it), and never for someone
who has never weighed in. It came after the first six starters, so `rules.json` keeps `offered`, the
starters a saved list has seen: a list saved before it (no `offered`, so the first six) gains it at
the end on its next read, and every save marks all of them offered, so one deleted stays deleted.

There was a Nudges page for writing rules, with a list of what fired lately. It went on 2026-11-20,
since only the cards were ever used. `PUT /api/rules` still takes a whole new list, so a rule can
still be written by hand.

## The monitor

`hublib/machine.py` is the only file that knows where the phone keeps things. Android shuts most of
`/proc` to apps: `/proc/stat`, `/proc/loadavg`, `/proc/uptime`, `/proc/net/*`, `/proc/diskstats` and
the battery files in `/sys` are all refused, even though the services run as one Linux user and can
read each other's `/proc/<pid>`. What's left:

| Wanted | Where it comes from |
| --- | --- |
| Uptime, load | `sysinfo(2)`, which needs no file |
| Overall CPU | Not available. Load average, core speeds and each service's own CPU stand in |
| Each service | `/proc/<pid>/stat` and `io`, with the pid from runit's `supervise/` |
| Supervision | Every `/proc/<pid>/cmdline` and parent the services' user can see: runsvdir, each runsv, each program |
| Temperature | `/sys/class/thermal`. Zones are found once, then only the CPU and battery ones read |
| Network | Tailscale's local API. All public traffic goes through it, so its totals are what matter |
| Battery, Wi-Fi | `termux-battery-status`, `termux-wifi-connectioninfo` |
| Requests | The services' logs. They hold no response sizes, so bytes per request are unknown |

Anything that gives no answer reads as None and the page shows less. Wi-Fi and Tailscale output is
cut down to the fields shown: no network name, MAC address, keys or peer addresses.

**Sampling.** A sample a minute goes to the database, always. An open page polls every 3 seconds
while someone is at it (its window has the focus and there was input in the last 10 minutes), and
that alone turns on sampling at that speed; 20 seconds after the last such poll it stops. Left open
otherwise, the page asks once a minute with `live=0`, which keeps the phone at its minute's pace: a
Server page left on an unfocused window once made 22,812 polls in a day and held the hub at 3.5 %
of a core. The bar widget and the phone's background check, which want only the readings and the
problems, ask with `lean=1`: no points, no feed, no xrnfit or laptop card, and no faster sampling. One sample
of everything took a few milliseconds on the phone, and the Termux commands about 75 ms each, so
those run once a minute at most.

**Liveness is an answer, not a connection.** Once a minute each service is asked for its health
page, with 3 seconds to reply, and anything short of a server error counts as up. It used to be a
TCP connect, which on 2026-11-15 called xrnloop and xrntube up for half an hour while the public
address gave 502: Android had killed runit's supervisor, and the old programs it left behind still
held the ports and took connections but never replied. The request leaves a line in the service's
log; the log reader drops that one line (the health path, asked from the phone itself), so the
check never shows as traffic.

**Supervision.** The same minute reads every process the services' user can see and checks runit
itself: exactly one runsvdir, a runsv for each service whose parent is that runsvdir, and no copy of
a service's program whose parent is pid 1. Without runsvdir a service that stops stays stopped; a
copy nobody supervises can hold the port so the supervised one can't start, and a restart from the
page won't reach it. These are the `supervisor` and `unsupervised` problems. They need a person:
the fix (stop the left-over pid, restart runit or the phone) is in the home-server README. The
laptop's `homeserver` report makes the same check, worded the same way.

**Keeping it small.** Minutes stay 8 days, then hours stay 400. An hour row keeps `n`, how many
minutes went into it, so uptime stays true after rolling up. Traffic is added to its hour row when
it's read, not rolled up later, because a log read for the first time carries minutes older than
the 8 days. Paths and addresses are capped per day: a scanner can make up as many as it likes.

**Logs.** `logscan.Follower` keeps an inode and offset per folder, saved with the counts they
produced, so a restart picks up at the same line. svlogd renames `current` when it rotates, so a
rotated file keeps its inode and can be finished. Query strings are stripped on the way in and
never leave `logscan`: they aren't needed and could hold anything.

The hub's own log keeps to what happened. Funnel's proxy holds kept-alive connections open, and
one closed for idling after a request isn't news, so it goes unlogged; a timeout before the first
request or partway through one is still a line. A caller that resets or hangs up mid-answer is one
line, `connection dropped`, where socketserver printed a traceback the log view counted as an
error. Every other exception keeps its traceback.

xrnins' bots say what state they're in when it changes (`bot: ok`, `covers bot: badchat: …`,
`covers: missing: …`). Any state but `ok` is a warning, though the line has no alarming word: it
means a bot answers no one, or a cover isn't going out.

**Problems.** Each minute the page's conditions are checked and incidents opened and closed in
`incidents`. A service that stops answering only counts after 90 seconds, since a restart takes a
few. A reading that goes missing can't close a problem it would have to clear. A restart, a reboot
or a gap in the samples is noted as something that happened.

**Restart.** `sv restart` on a fixed list: Radicale, the twelve sync services, xrnins and xrnmoni. Never the hub, which
couldn't answer; never ssh or Tailscale, which could cut off the only way in. Once a minute per
service. It's the only thing here that acts on another service, and it touches no data.

**Names.** The page calls Radicale `xrncal`, after the app that syncs with it, though xrncal itself
runs on the laptop. The API and `monitor.sqlite` keep the name `calendar`, so renaming it on the page
leaves past charts whole. The logos in `web/apps/` are copies from each app's repo, so a new icon
there has to be copied here. Tailscale and ssh aren't xrn apps: they get a plain grey tile, not the
family's marked one and not Tailscale's own logo.

**xrnfit.** It has no service of its own: the health it sends lives in the hub's `hub.sqlite`. The
Data page still counts it as xrnfit's, since that's whose data it is: a row a reading (each
heart-rate, SpO2 or stress sample is one, as the API's `held` counts them), "came in" on the day a
row was written, so a resend counts again on its new day, and the bytes the health table takes,
from SQLite's `dbstat`, moved off the hub's share so nothing is counted twice. A reading a minute
from the watch makes it much the biggest bar on "Came in"; the table under the chart keeps the
small ones readable. Its logo is violet like xrnins', so as with xrnloop and xrnwal its line
is dashed and the stacks keep the two apart. Its traffic is counted the same way: a request in the
hub's log to `/api/health` (xrnfit sending) or under `/api/v1/health` (xrnfit, or a script, reading
health) counts as xrnfit's on the Server and Traffic pages, not the hub's. Before 2026-11-17 it
counted as the hub's, and the pages showed no trace of xrnfit at all.

**xrnfit on the Overview.** The Overview listed only services, so xrnfit never showed on the first
page anyone sees, though it sends more than everything else together. It sits in the Overview's
list of services and on the Services page right after the hub: a dot, and how long ago it last
sent; on Services its strip counts the readings that came in each day. It used to have a card of
its own under a status banner, with today's figures; the Server pages' redesign (#25) dropped both,
and Today and Review show those figures. It comes in `/api/server/now` as `health`, beside
`services` rather than among them, because everything that reads `services` takes a row for a runit
service that is up or down and can be restarted. `health` carries when it last sent something and
how many readings came in this week (the Apps page's Last sync and week, from the same code), and
today's steps, sleep, resting heart rate and weight as Today's tiles work them out, with the newest
SpO2 and stress. It is kept a minute, since the page asks every 3 seconds and "last sent" reads the
whole health table (a million rows take about 0.2 s on the laptop); a batch from xrnfit drops it, so
"12m ago" is never behind. After six hours with nothing the dot turns amber: xrnfit sends every few
minutes while the watch is in reach, so a quiet morning means it has stopped, most likely HyperOS
refusing its service without Autostart.

**The laptop on the Overview** (since 26 Nov 2026). home-server's `laptop/laptop-privacy-check`
re-runs the laptop privacy audit's cheap checks every hour (DNS through the tunnel, the kill
switch, listeners, ufw, new autostart entries, user units and Zen extensions, plaintext secrets and
the rest) and posts to `/api/events` when the set of checks that aren't as set changes: app
`xrnlaptop`, kind `state.privacy`, that set in the detail as `[check, words]` pairs, with how many
checks ran and which were skipped. `/api/server/now` carries the newest one as `laptop`
(`hublib/laptop.py`), bounded there since anything with the sync login can post one, and the
Overview shows it as a "Laptop" card under the services: a row per check that isn't as set, or
"As set", and since when. No card before the first event. Said only on a change, a check that had
stopped (its timer, the laptop off) left "As set" up for good. So the check also says it,
unchanged, every 20 hours (since 2 Dec 2026), and a card whose newest event is over two days old is
`stale`: it shows how long ago the laptop was last heard, in amber. A repost isn't a change: the
card's `since` is the first of the unbroken run of events whose detail is the same text, which the
check writes the same way each time, and `at` the newest.

**Blocks on Today.** xrnrule's engine runs on the devices; the hub sees only the state they share
through xrnrule-sync. `daybook.block_view` reads that state the way xrnrule's own status page does
(`server/web/blocks.js` there, `blockStatus`), by the engine's rules: off until a day and only
watching, breaks, what is held until a time, blocked hours and the free minutes they start with, the
row rule's forced break, the day's minutes and opens, caps within a limit, each device its own limit,
and a habit block's free minutes before its habit. What only a device knows, such as the wait before
an app opens, isn't shared, so neither page shows it. When xrnrule's rules change, both readings
change together: what a limit is on a day is checked against xrnrule's own cases, copied from its
`docs/limit-cases.json` to `tests/limit-cases.json`.

**Who sees it.** The monitor shows every visitor's address and can restart things, so it's for the
first account in the users file. Any other account gets 403 and keeps the other pages.

## Charts

Calendar hours use the colours set in the calendar, so a colour means the same thing here and there.
They fail a generated palette's lightness and chroma checks but pass colour-blind and normal-vision
separation, and the legend and table carry the names anyway. Habit tiles use xrnloop's colours.

Each service keeps one colour on every Server chart, from a palette checked for colour blindness in
both themes; two of them fall under 3:1 against the light surface, so every chart has a legend and a
table view. Green, amber and red mean status and nothing else, and always come with words. A gap in
a line means nothing was measured, so it stays a gap. There's no second axis anywhere: two measures
get two charts.

## The phone app

**Native, not the page in a box.** The app is Compose, drawing its own charts on a canvas, so a tap
answers at once and scrolling stays smooth. It repeats no logic the server owns: every reading comes
from the API, and only how numbers read is written twice, in `web/serverkit.js` and
`android/.../data/Words.kt`, the Apps page's words in `web/apps.js` and `data/Apps.kt`, and the ranking of search results in
`hublib/find.py` and `data/Find.kt`, which the phone needs for its own mail and notes. Each pair
has to stay in step; the last one is held to it by `tests/search_cases.json`, which both run.

**Charts on a touchscreen.** There's no hover, and a finger hides what's under it, so there's no
floating tooltip. A press or a drag moves a crosshair, and the numbers change in a line above the
plot, always in the same place. Each chart keeps its Table view, so nothing depends on colour alone.

**Asking only while looked at.** Polling runs while the app is on screen and a live page is open.
Reading `/api/server/now` is what switches the phone to sampling every few seconds, so leaving the app
lets the server go back to once a minute. Connections stay open between polls, which saves a TLS
handshake every three seconds.

**Alerts come from your phone asking, not the server telling.** A push needs a third party holding a
device token and the server's news, and it can't report the case that matters most: a server that's
off can't send anything. So a background job on the phone asks every 15 minutes, the shortest gap
Android gives ordinary apps, and an answer that doesn't come is itself the alert. The cost is delay:
Android puts jobs off further while a phone sits idle, so this tells you within the hour, not the
minute. It reads the same `problems` list as the Overview's alerts, so the two can't disagree.

The job is a plain JobScheduler job, not WorkManager, and that's load-bearing. While the app's
process is alive, even idle, WorkManager runs due work inside it rather than as a job, and Android
blocks the network for idle apps. The check then fails instantly and looks exactly like an outage,
which is how the first version raised a false alarm on the real phone. A real job gets the network.
If Android refuses it anyway, that's recorded as not having asked, never as the server being gone,
and six hours of that gets its own note, because a monitor that stops in silence is the worst kind.

One failed check is retried after two minutes, and only a second failure alerts, since a network
blink isn't an outage. Each problem is said once, and when it's over its note is replaced by a silent
one in a separate channel, so "back to normal" never wakes anyone and can be switched off alone.
Wording says "Server" where the page says "Phone": a notification reading "Battery low" lands on the
phone in your hand. The job also renews the session, so alerts outlast a month of not opening the
app, and if the session does end it says so once and stops, rather than failing in silence.

**The sign-in.** The password goes once, over https, to `POST /api/session`, and only the session
comes back to be kept, sealed with a keystore key. Sessions last 30 days and the same call renews a
live one, so an app in regular use never asks again. A failed renewal changes nothing. Redirects are
never followed, since a session isn't for wherever one points. Debug builds alone may use plain http,
and only to this device's own loopback, for the demo server.

**Read-only, bar one button.** The app can restart a service, as the page can, behind a confirmation.
It can't tick habits: the day sheet shows them, and fixing one stays on the web page.

## The personal API

`/api/v1` (`hublib/api.py`, described in [api.md](api.md)) answers with records, not pages: every
transaction in a range, each habit entry, the calendar with its repeats worked out. It's built on
the same `Sources` as the pages, so the coupling to each app's format stays in `sources.py`; what
it adds is choosing fields and naming them for someone who hasn't read the apps' code.

**Field by field.** Nothing passes through whole. xrnrule's settings hold the sentence that buys
minutes and xrnwal's hold the PIN's hash and salt; a record copied as it is would carry the next
field either app adds. Tests check for both.

**Balances are the wallet's arithmetic, copied.** An account's balance isn't stored: the app works
it out from the opening balance, every bill, fees and savings deposits, with amounts in another
currency fixed at the rate they were saved with; once the balance has been corrected, from the
latest correction and only what came after it. `api.Wallet` follows `Snapshot.kt` line for line,
rounding halves up as Kotlin's `roundToLong` does. A change to how the app sums has to be made here
too.

**Tokens, not the password.** The sync password writes to every service, so it's the wrong thing
to give a script or an assistant. A token is checked only on `GET /api/v1/...`; everywhere else it
reads as a wrong password. Only a SHA-256 of its 256-bit secret is kept: nothing guesses that, so
there's no need for bcrypt's cost on every request. Tokens are made on the server's command line,
not over the network, so a stolen session can't mint one. Wrong ones count toward the same lockout
as wrong passwords; a right one, read-only or a device login, is looked at before that count, so
the lockout never refuses it (one stale app's wrong password locked the laptop's window, widgets
and scripts out for 15 minutes), and it clears nothing.

**The laptop window on a device login.** A device login can't become the shared cookie, so the
window (`desktop/device.js`) sends it as a header on each request to the pages it shows, matched by
the first part of the address, and the servers take a Bearer header before the cookie. A wrong one
counts toward the lockout like a wrong password, so the window sends a new one nowhere until one
request has found it right, and drops it at its first 401; a 403 sends only that service's pages
back to the cookie. Once the hub takes it, the window forgets the sync password.

**The laptop window asks before something unsaved goes.** A page says it holds something in its
`beforeunload`, as for any browser. Electron asks nothing by itself: a reload of such a page is
dropped in silence, and closing the window ends every page without asking it, or letting it send
what its `pagehide` would. So the window asks (Stay, Leave), with the page in front, before a
reload, Sign out and closing; a page that holds something isn't closed for being idle, nor loaded
again after the window signs itself in; and the window goes once its pages' last requests are
through, four seconds at most. A page that doesn't answer within a second holds nothing back.

**The calendar keeps a little more.** Events now hold their location and description, for the API,
cut at 200 and 1,000 characters: there are some 9,500 in memory on the phone, and an invitation can
carry pages of joining instructions.

## Search

`/api/v1/search` ([search.md](search.md) is the whole plan, the laptop's and the phone's parts too) is in
three files. `hublib/find.py` says what a query means, what matches and in which order, and knows
no service: the laptop's helper ships a copy for its mail, and the phone app has a Kotlin port.
`tests/search_cases.json` is what all of them must answer. `hublib/search.py` holds what each service has
to find and how a result is named, and `sources.py` reads the files, as for everything else.

**The index is in memory.** For each source it's the things' folded words, one string a thing, which
Python's own substring search goes through in a few milliseconds for 50,000; only what has all the words
is scored. Nothing about a result is written out until it's one of those shown. It's some 30 MB for
50,000 things, which is also the most a source keeps, the newest.

**It's read again when a file changes, and nothing waits for that.** Each search looks at the files' size,
time and inode, at most once a second. A source that changed is read by the search that noticed; others
meanwhile get what there was. After a start the background pass reads everything, after the calendar,
so nobody's first search does. A source that takes long to read, or changes all the time (a photo import),
is read again only after ten times as long as the last reading took. No lock here is shared with the
monitor or the pages. The calendar's files are parsed by its own sweep; search keeps each file's
things until the sweep parses it again, or until a repeating event's time is over and its next one comes.

**A file that can't be read** (half written, damaged) leaves what was found in it before.

**What's typed is never kept.** It's in the address, so `Handler` takes everything after `q=` out of each
line it logs, on every route, and the quoted half of http.server's own "Bad request" lines. An error while
searching is logged by its type alone, since a traceback can quote the text. Answers aren't cached.

**A row says what to open, not how**: an app, a verb and ids, checked against what that app's ids look like.
Each surface has its own table from those to an address. The one address passed on is a bookmark's or a
tab's, and only http or https.

## The Apps page

Twenty projects, each with where it runs and whether its repo is public, and then whatever the
hub can see of it right now: figures and short labels, no description of what each app is for.

**The catalogue is written by hand.** Where an app runs lives nowhere a program could read, so
`hublib/apps.py` lists it: the places, the repo, the version, the monitor's name for its server,
the inventory's name for what it holds, its Android package and its own page on this host. A new
project is a new line there, a logo in `web/apps/` and `res/drawable-nodpi/`, and, if it's a phone
app, its package in the manifest's `<queries>`; `tests/test_apps.py` fails until all of those are
in. The products some apps are modelled on aren't named on the cards: the
family keeps other products' names out of its apps, and each README says what it follows.

**Joined, not scanned.** `/api/apps` reads nothing the hub wasn't reading already:

| On a card | From |
|---|---|
| Server up or down, for how long | The monitor's last look, as on the Server page |
| What it holds, how much came in this week | The inventory's last sweep, every 10 minutes, by the Data page's names; dated records only for the week |
| Last sync | The newest of the app's own files' times here, the newest event it sent the hub, xrnfit's newest health record, the last change to xrnkey's words |
| Last backup (home-server) | The inventory's newest backup copy (the Data page lists each database's own) |
| Version | The catalogue: the number on the repo's default branch, one a place where the parts are numbered apart |
| Released, where it isn't the version | The service's `data/update/`: a phone app's `app.json`, an extension's `updates.xml`; for xrnkey, the hub's own `update/xrnkey/` |
| On the laptop | The laptop window's newest `state.version.<app>` event: the version installed, and an older one still open |

xrnfit's count comes from the inventory once it counts health records, under the name `xrnfit`; the
page needs no change for it. xrnnote is counted by its files, never opened: every note, task and
attachment there is ciphertext the phone or its page made, so the hub has its size, its files and
their times (`notes.sqlite` and its `-wal` for Last sync), and nothing from inside them. xrnmail's
count is the threads its devices share a snooze, reminder or pin for, from xrnmail-sync's document,
which holds no mail; `state.json` is its Last sync. xrnmark's is the bookmarks in xrnmark-sync's
tree, folders and separators left out; its Last sync is the newest of `bookmarks.json`, `tabs.json`
and `sent.json`, so a device's open tabs count as a sync. An answer is kept 30 seconds, and the release files are read again
only when they change, so a page polling every minute costs a few `stat`s.

**Versions are written down; releases are read.** Since 2026-11-26 every card has its version, the
number on its repo's default branch, written in the catalogue: one number, or one a place where
the parts are numbered apart (xrncal's phone and laptop apps, xrnrule's phone app and extension,
xrnmail's and xrnkey's phone and laptop). home-server, notes and scripts, has none. A version
commit in any repo changes the catalogue too. 1.0 means the app has replaced what it was built to
replace and is used every day; 0.x, that it's still catching up. The update channels (xrnrule's
phone app and extension, xrnhome's phone app, xrntube's and xrnmark's extensions, the hub's copy of xrnkey) say
what the server hands out, and a card shows that beside the version only where the two differ,
so an update not out yet stands out. An app in more than one repo (xrncal: `xrncal-android` and
`xrncal-desktop`) links each by the place it's for. The phone app reads its own phone's with PackageManager,
which from Android 11 answers only for packages the manifest names. An update counts by
versionCode when both sides have one, as Android's installer does, and by the dotted name
otherwise. Zen's extensions aren't seen at all.

**The laptop says its own** (since 9 Dec 2026). The laptop window (`desktop/installed.js`) works out
which version of each laptop app is installed, and which older one still runs from before a
reinstall, about 30 seconds after it starts and every six hours while open, and posts them to
`/api/events` when they changed since its start: app `xrnlaptop`, kind `state.version.<app>`, detail
`{"version": installed or null, "running": [other versions open]}`, nothing else. An AppImage can't
say its version without running, but each one starts through its launcher with
`--appimage-extract-and-run` and `TMPDIR=~/.cache/<app>`, so it unpacks itself into
`appimage_extracted_<MD5 of the AppImage>/` there, whose `<app>.desktop` has `X-AppImage-Version`:
the copy named after the installed file's MD5 is the installed version (known once it has been
started since the install), and a process whose program is in another copy is a window still open
on an older one. The MD5s are kept in the window's profile against each file's size and time.
xrnkey is a pacman package, whose folder in pacman's database is named after its version. The
card reads the newest event per app ("On the laptop 1.3.0 · running 1.2.3"), only for apps that
run on the laptop and only version-shaped strings, since anything with the sync login can post one;
a `state.` kind keeps it out of the day log, and as `xrnlaptop`'s it is no app's Last sync. The
xrnrule daemon, the scripts and xrnlatro have no number to say.

**Who sees what.** The live part reads the owner's files and sums every account's records, so it's
the owner's, like the monitor. Anyone else signed in gets the catalogue, up or down, and the
releases.

## The keyboard

xrnkey, the owner's keyboard, has no network permission by design, so the hub stands in for it:
the hub keeps its releases and its personal words, and the phone app does its talking. On the Apps
page it is "kept by" the hub, as xrnfit is.

**Updates.** xrnkey's release script copies the APK and an `app.json` (versionCode, versionName,
the APK's name, size and SHA-256) into `data/update/xrnkey/`, APK first and `app.json` last.
`GET /api/keyboard/update` answers with that `app.json`, and `GET /api/keyboard/update/<apk>`
streams the APK, both behind the login (the login comes first, so a stranger can't even tell
whether a release exists); only a plain `.apk` name in that folder is served. A download that broke
off picks up where it stopped: `Range: bytes=N-` with `If-Range: <ETag>` gets the rest as a 206, or
the whole file again if the ETag is of another build. A reader that stops reading is waited for
15 minutes, not the handler's 60 s, which cut the 40 MB off on mobile data. When the phone app
comes to the front (at most every 10 minutes) it asks, and if the versionCode is above the
keyboard's on that phone, xrnkey's card says **Keyboard update ready** with the version, and the
Apps tab gets a dot: no notification. A tap downloads it, checks the size, the SHA-256, the package
and the versionCode, and hands it to a `PackageInstaller` session. Android shows its own
confirmation, and installs only an APK signed like the keyboard already there, so a server that's
been tampered with can't push another one. If the app has gone to the back by the time Android
asks, Android blocks the question without a word, so the app keeps it and the card's button turns
to Confirm, which asks again. Once the hub app has installed it, Android 12 and later may let later
updates through without asking; the installer's answer names the build it put in, and the card
stops offering it at once.

**Words.** The keyboard learns counts of words and word pairs ("phở", "ăn phở"); it lets the hub
app read them and send back changes through its provider, behind a permission it grants this app's
certificate by name (knownSigner), and only while its own Settings have learning and Sync on. The
hub keeps one row per word or pair: a count, or a tombstone once deleted, so a word removed on one
device goes from every other one instead of coming back with the next device that still has it.
Every write takes the next `seq`, and a device asks for what changed since the one it last saw
(`GET /api/keyboard/words?since=`, a page at a time).

A device sends what changed on it since its last sync, with that number (`POST /api/keyboard/words`,
`{"base", "changes": [[key, count|null, at]]}`):

- a row nobody else wrote since then takes the device's value as it is, so a count can go down
  (the phone fades its counts once a month) as well as up, and a word can go;
- a row someone else wrote meanwhile is merged: the larger of two counts, or the later of a count
  and a deletion;
- a first sync sends `at` 0, which never beats a deletion. A phone whose keyboard lost its words
  (its table's id changes with its files) or a hub app installed again adds what it has, and
  revives nothing deleted elsewhere.

On the phone, a round that would delete every word, or more than 20 and more than a quarter of
them, is far likelier a words file cut short (a power-off just after a save) than the owner deleting
them, so the app sends nothing, keeps its last good round, and xrnkey's card says **Sync paused**.
The monthly fade and words deleted one by one stay under that. Only the owner lifts it: Clear all
on the keyboard since the last round (the keyboard says when), **Delete everywhere** on the card
(two taps), which sends that round with `"clearAll": true`, or **Restore**, which runs the round as
a first one and puts the hub's words back.

A push that would delete more live words than one round may is refused whole, with a 409 and the
figures (`{"error": "too many deletions", "deleting", "held", "limit"}`): more than 20, and more than
a quarter of the words held, counting what other pushes deleted in the last hour, since the devices
send a round in parts of 5000. A word file that came back empty after a power cut otherwise sent a
deletion for every word, and the merge took them all, on the server and then on every device. Clear
all, or the owner saying to delete them everywhere, sends `"clearAll": true`, which the guard lets
through.

A deleted word's tombstone is kept 90 days, then the daily prune drops it, so a wrongly learned name
or a Clear all doesn't stay in plain text in `hub.sqlite` and every backup for good. The hub
remembers the newest `seq` it dropped; a device asking from before it (`since` or `base` above 0
and below it) gets a 410 with `{"error": "words purged", "purged"}`, and syncs as if for the first
time. The words still there from before that `seq` take new numbers above the newest, so a first
sync paging up from 0 never asks from below it; a device that had read them reads them once more. A word deleted elsewhere more than 90 days ago that such a device still holds comes back.
Keeping the tombstones as hashes instead was turned down: a word's plain SHA-256 is reversed by a
word list, and a keyed one needs a key every device shares.

The answer says which `seq` it started from, so a device that was the only writer needn't read its
own changes back. The phone app syncs when it comes to the front (at most every 30 minutes) and
from its background check (at most every 6 hours); the laptop's `xk-sync`, in xrnkey's repo,
every hour. The words aren't end-to-end encrypted: they sit behind the sync login in `hub.sqlite`,
as the health records do. Only counts of words and pairs are kept, never sentences.

## The piano

xrnpi, the piano, has no network permission either, and the hub stands in for it the same way.

**Updates** are the keyboard's, from `data/update/xrnpi/` at `/api/xrnpi/update`; its card says
**Update ready** with the version.

**Recordings.** Each is a small text of notes and times. The phone app reads them through xrnpi's
provider, behind a permission granted to the hub app's certificate alone, when it comes to the front
and from its background check (at most every 6 hours). It compares their SHA-256 with what the server
lists, sends what is new or changed, and marks here what was deleted on the phone, which is kept 90
days more. It never writes over or deletes a recording on the phone. One the server holds and the
phone lacks is put back, unless this phone had it at the last round, when it was deleted there. The
piano's store has an id made with its files: with a new id (a new phone, or its data cleared)
nothing counts as deleted, and everything held here is put back.

## Security

- The origin is shared with the other services on the host, so the page never builds HTML from
  data: everything goes in through `textContent`, and a test greps for the ways round that. The CSP
  allows no inline scripts or styles.
- Login is the shared `xrn_session` cookie, which counts only with an `X-Xrn-Client` header, or Basic
  auth for devices. Ten wrong passwords from one address in 15 minutes get a 429. A right password
  clears only the mistakes made under its own name from that address; a password the hub already
  knows is right (a device syncing), a token and a cookie clear nothing. A right token gets
  through a lockout; a password, even the right one, waits it out.
- Signing out (`DELETE /api/session`, the page's sign-out button) ends that cookie on the server,
  not only in the browser, and on every server that takes it: a SHA-256 of it is kept in
  `signed-out.json` beside the users file and `session.key` until it would have run out, and the
  hub, xrnloop-sync, xrnrule-sync and xrnins all refuse what it lists (each signs out into it
  too, under a lock on `signed-out.json.lock`). The cookie's format is unchanged. The hub's own
  `<data>/signed-out.json` from before is moved onto that list at start and renamed
  `signed-out.json.migrated`. A new sync password ends every session everywhere.
- xrnrule's settings hold the sentence that buys extra minutes. `block_view` picks the fields it
  passes on, so they stay on the server. A test checks.
- `/api/events` keeps metadata. xrnmail reports how many messages are waiting, never who from.
  A kind starting `state.` says where an app stands: its card reads the newest one, and a day's log
  leaves it out.
- `/api/apps` passes on counts, times and versions, nothing from inside a file: a release whose
  version isn't digits and dots is left out, and a release file over 64 KB isn't read.
- `/api/health` takes the sync password or the cookie, never a read-only token, so a script that can
  read your heart rate can't write one. It refuses a whole batch for one implausible reading (a
  bpm of 300, a weight of 900 kg, a time in 2100), so a bad sender can't quietly skew a chart.
  Read-only tokens do read health, like everything else under `/api/v1`, unless made with
  `--paths` that leave it out.
- **Health data stays reachable over Funnel** (decided 27 Nov 2026, after the question of 15 Nov).
  The history back to 2019 is in `hub.sqlite` behind `/xrnhub`, which anyone can reach, guarded by
  the sync login, device logins and read-only tokens; that is accepted, and narrowed instead of moved:
  - Tailscale only was ruled out: the phone's Proton VPN lockdown keeps it off the tailnet.
  - Encrypting it on the phone was ruled out: the hub's Today, Review and Overview, and xrnloop's
    weight auto-tick, read it here.
  - xrnfit moves from the password (and the 30-day cookie it traded it for) to a device token made
    for `xrnhub` alone, so a lost phone is one `xrn-device revoke`, not a new password everywhere.
  - Read-only API tokens record when each was last used (`token list`) and can be limited to parts
    of `/api/v1`: the auto-ticks need `health/weight`, `calendar`, `money/transactions` and
    `inventory`, not heart rate, sleep or money balances.
  - A right token is never refused by the wrong-password lockout, and a wrong one counts as a wrong
    password.
  - What stays: every service shares one web address and one `xrn_session` cookie (`Path=/`), so a
    script injected into any one page would reach them all. The pages build no markup from data
    and the CSP allows no inline scripts for that reason.

## Not built yet

- Logging time from the hub: the calendar has its own password, and the hub stores none.
- One backup and one update system across the apps.
- A sync layer the apps could share in place of their own servers.
