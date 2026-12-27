<p align="center">
  <img src="web/icon.svg" width="72" height="72" alt="">
</p>

<h1 align="center">xrnhub</h1>

The home server, watched: what it's doing right now, how much it holds, who's calling it and what
went wrong. Beside that, the one page to open each day over every xrn app: tick your habits, see
what's next, how much screen time is left and how the budget stands, then see where the year went.

The server **reads the other apps' data and never writes to it**, so removing the hub changes
nothing. The page ticks habits through xrnloop's own API under the shared sign-in, so a tick lands
exactly as if the xrnloop app had made it, and xrnrule counts it toward unlocks. The one thing it
can do to another service is restart it, when you press the button. What it keeps of its own is
the health xrnfit sends it, the events other apps report, its nudge rules, its API tokens,
the weather it fetches and the places it's for, the keyboard's personal
words, the piano's recordings, five phone apps' releases, and the monitor's history.

It comes three ways: the web pages the server hands out, a phone app (`android/`) and a
laptop window (`desktop/`). All three read the same API.

The public repo is a copy, published from a private working repo by `scripts/publish-public.sh`:
each snapshot is one commit, with no history, checked first for private addresses, keys and names.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/server-dark.png">
  <img src="docs/screenshots/server.png" alt="The Server page's Overview over 7 days: tiles for load, CPU speed, memory, temperature, battery, storage, network, Wi-Fi, uptime and services, then a chart for each">
</picture>

The Server page's Overview, over the last 7 days.

<p>
  <img src="docs/screenshots/today.png" width="73%" alt="Today on a laptop: two nudge cards, tiles for the budget, the weather, steps, sleep, resting heart rate, weight, mail and cards, the habits beside the day's calendar, and screen time and home">
  <img src="docs/screenshots/today-phone.png" width="22%" alt="Today at phone width: nudges, the habits, the budget, and the weather and steps below, with the tabs along the bottom">
</p>

Today on a laptop and at phone width.

Everything in these screenshots is made up, served by `tests/demo_server.py`.

## Pages

### Server

The page it opens on. Only the first account in the users file can see it; anyone else gets 403
here and keeps the other pages.

- **Overview:** a chip for each thing that's wrong right now (nothing at all when all is well),
  then ten tiles: load, CPU speed, memory, temperature, battery, storage, network, Wi-Fi, uptime
  and services, each a figure with a small picture of it. Below them, charts of load, the
  services' CPU, memory, CPU and battery temperature, network and requests by service, live or over
  1 hour to 90 days, and every service with a dot and how long it's been up. Under them, a Laptop
  card: what the laptop's hourly privacy check last found not as set (home-server's
  `laptop-privacy-check`) and since when it has said so; once the check has been quiet for two
  days, how long ago it was last heard, in amber.
- **Services:** each one's state, uptime, CPU, memory, requests an hour and 30 days of uptime, then
  a timeline of everything that happened: downs, restarts, problems, reboots and gaps in the data.
  Open one for its figures since it started, charts of CPU, memory, requests and warnings, its 30
  days, its warnings and errors grouped by what they say, and a Restart button. The hub, ssh and
  Tailscale have no such button: restarting those could cut you off.
- **xrnfit** is listed right after the hub, which keeps what it sends. It has no process here, so
  its row says when it last sent (amber after six hours without the watch) and its strip how many
  readings came in each day; its page has the readings this week, its requests split into sent and
  read, its 30 days and its lines in the hub's log. The Overview's service list has it in the same
  place.
- **Traffic:** requests, changes saved, refused and failed; requests by service over time (apps
  checking in on a timer are hidden unless you ask); answers by status; each service's share; the
  busiest paths; who's calling; and the last 15 minutes of requests as they arrive.
- **Data:** how much each app holds and how many records, what came in and what was saved each
  day, bytes through the network, each app's size over time, how long the disk will last at the
  current rate, each database's last backup (amber after a day), and a download of the health
  history as CSV or JSON.
- **Security:** failed sign-ins, refused requests, lockouts and sign-ins; 30 days of sign-ins by
  service and address; refused paths and callers; your Tailscale devices; and what's open to the
  internet through Funnel.
- **Logs:** every service's log in one place: lines by level, warnings by service, warnings and
  errors grouped by what they say, and the newest lines, by service, level or words. Requests
  answered 2xx or 3xx stay out unless you ask: Traffic counts those.

<p>
  <img src="docs/screenshots/services.png" width="49%" alt="Services: every service with its uptime, CPU, memory, requests an hour and 30 days of uptime, and a timeline of what happened">
  <img src="docs/screenshots/traffic.png" width="49%" alt="Traffic over the last hour: requests, saved, refused and failed, requests by service, answers by status and a table by service">
</p>
<p>
  <img src="docs/screenshots/data.png" width="49%" alt="Data: the total held split by app, network totals, disk free and how long it lasts, the oldest backup, a table of what each app holds, each database's last backup, and charts of what came in and was saved each day">
  <img src="docs/screenshots/security.png" width="49%" alt="Security: sign-ins and failures, refused paths and callers, the Tailscale devices and the paths open to the internet">
</p>

Services, Traffic, Data and Security.

The monitor tells you when the phone is unplugged, low, hot or nearly full, when a service is down
or stops answering, when its Funnel path is gone ("off the internet"), when runit itself is in
trouble (no supervisor, or an old copy of a service holding its port), and when a database's backup
is old or missing, each database on its own: the same limits as the laptop's daily check.
What only the laptop can see fail, it posts (home-server's `laptop-backup-report`): no daily backup,
a damaged or unencrypted one, the key bundle, the restore drill, the Proton copy. Those stand with the
rest, and so does a laptop that has said nothing in two days.
With a smart plug charging the phone on a schedule, a file `smart-plug` in the hub's data folder
(`floor=40` and `max_off_hours=6` by default, as the laptop's `~/.config/homeserver-check/smart-plug`)
makes off the charger fine above the floor for that long; below it, or longer, it is said.
Android hides the phone's overall CPU figure and network counters from apps, so the page shows load
average, CPU speed and each service's own CPU, and counts bytes at Tailscale.

### Today

- **Nudges** at the top, when something needs saying, such as "Deadline close" or "Big spending
  day": a card that goes by itself when its condition stops holding. Its ⋯ menu hides it for the
  rest of the day, or turns its rule off. While any rule is off, the rules sit folded at the foot of
  the page, each with its switch. Seven rules come built in (a deadline or exam coming up, habits
  still open in the evening, lots of blocked opens, a big spending day, the shopping list piling
  up, and **Not weighed yet** from 20:00 while no weighing came in that habit day, since ⚖️ closes
  to X at the day's end); `PUT /api/rules` takes a new list.
- **Tiles:** the budget left this month with a burn-up chart, what was spent today, what's left a
  day and what was spent outside the budget (xrnwal's own per-bill setting, over its accounting
  month), with what xrnwal's Rollover carried in from earlier months when it is on; the weather at the main place
  kept in xrnwea, now, over the next twelve hours and for the day, with a warning in force by name;
  the day's steps with how far and the
  kcal burnt moving, last night's sleep with a nap told apart, resting heart rate and weight, each over the last two
  weeks (xrnfit); how many emails xrnmail is holding and when the next batch goes; and how many cards xrnlrn has
  left to review today, with the new ones and those done (it opens xrnlrn).
- **Habits:** a tap grid (hold one to skip it, `1`-`9` on a keyboard), with the last two weeks above
  it so a missed day is one tap away. A habit that a locked block is waiting for shows a padlock,
  and one xrnloop's server ticked by a rule of its own (a weighing, the calendar) shows a bolt.
- **Calendar:** the day as a ribbon, what's on now and next with how long until it, all-day events,
  and countdowns to what's in calendars named for deadlines, exams, birthdays or payments.
- **Screen:** minutes left on each xrnrule limit (or opens left, on a limit of opens alone), how
  many opens were stopped today, and which habits each locked block is waiting for. A block reads
  as xrnrule's own status page reads it.
- **Home:** the shopping list and what's about to expire, from xrnhome.

A card with nothing to say isn't drawn. The page asks again every minute and whenever it comes back
into view, and only the parts whose data changed are redrawn. An event, a countdown, a limit, a
gate, or an item to buy or about to expire opens in its own app, by the links Search uses.

### Review

<img src="docs/screenshots/review.png" alt="Review: the week in tiles, every day of the year, each habit over 30 days, health over 30 days, screen time by device, app and site, calendar hours a week, stopped opens by block and by hour, spending a month against the budget, this month by category, then money for the month and net worth by kind">

- **The week in tiles:** habits done, steps a day, sleep a night, screen time a day and opens
  stopped, each against the week before. Under them, **Week**: the last finished week's screen time,
  habits done and tries at blocked things in one line.
- **Every day** of the year, with each weekday's average at the end of its row.
- **Habits:** each one's last 30 days, its share, its streak now and its best, weakest first.
- **Health:** steps, sleep, resting heart rate, weight, SpO2 and stress over the same 30 days, with
  the month's average and the latest. Steps and sleep are bars from zero; the others are dots
  between the month's lowest and highest, each on its own scale.
- **Screen time**, as xrnrule's laptop and phone count it: a strip a device over the same 30 days,
  with last week's average a day and total, and last week's top apps (with their device) and sites.
  Late use stands beside each night's sleep, once xrnrule has sent hours.
- **Hours** a week in each calendar, in the calendar's own colours.
- **Stopped:** what xrnrule stopped over 90 days, by block and by hour of the day.
- **Spending:** each month against the budget, with what was outside it, and **this month**: spent,
  carried (with Rollover on), left, outside and money in, by category.
- **Money**, for the month, the year or the financial year: spent against the budget and the period
  before, money in, the share saved, days without spending, subscriptions, what rose and fell, and the
  largest bills; a year adds its months and top shops. Beside it, **Net worth** by kind, and what people
  owe you and you owe them. Each figure opens xrnwal's page at what it counts.

Tap any day to see it in full: fix its habits, see what was on, what xrnrule and the other apps
logged with what was spent added up, and the day's health with the sleep's stages. Charts have a Table view, so nothing
depends on hovering or colour.

### Apps

<img src="docs/screenshots/apps.png" alt="Apps: a row of every project's tile, then a card for each with where it runs, its server and how long it's been up, what it holds, its last sync, its version and whether its repo is public">

All 27 projects, each with where it runs (phone, laptop, browser, server, Telegram), whether
its repo is public, and what the hub can see of it: which server it talks to (xrnfit's is the hub)
and whether that's up, what it holds and how much came in this week, when it last synced, and its
version, each part's where they're numbered apart, with the server's release beside it where that
isn't the same. The tiles along the top jump to each card. Cards with as many facts
share a row. **On the laptop** is what the laptop has installed, and an older version still
running from before a reinstall, as the laptop window last found it. The phone app adds the
version on that phone, and says when the server has a newer one. For xrnkey and xrnpi, the
keyboard and the piano, which have no network of their own, it also installs it: the keyboard's card says
**Keyboard update ready** with the version, the Apps tab gets a dot, and a tap downloads the APK
(picking up where a cut download stopped), checks its SHA-256 and hands it to Android's installer.
The same card says when the keyboard's personal words last synced.
It copies the piano's recordings to the hub too. The list is written by hand, in
`server/hublib/apps.py`, versions included: a new project needs a line there, and a version commit
changes its number there.

### Search

<img src="docs/screenshots/search.png" alt="Search for japan: the best four results with their apps' tiles, then photos, money, bookmarks and the rest, each with how many there are">

One box over every app's data: the calendar, money, the home inventory, habits, bookmarks and open
tabs (xrnmark), photo albums, places and days (xrnimg), and songs. The best four come first, then each
source with how many match, and `+N` for the rest of one. Words match from their start, accents aside
("da lat" finds "Đà Lạt"); so do days ("13 June", "June 2025", "today") and amounts ("$12.50"). Each result
opens in the app that owns it, an event through the laptop's `xrncal:` links, and a bill, an account or
a savings plan over the page. The last rows take the same words to
xrnimg's and xrnnote's own search. The address keeps the search (`#search/dent`), and nothing else
does: the server never logs it.

### Keys

On a keyboard: `s` or `h` for Server, `t` for Today, `r` for Review, `a` for Apps, `/` or `Ctrl+K` for
Search. There, `↑` `↓` pick a result, `Tab` the next group, `Enter` opens it and `Esc` clears the box. On Today, `1`-`9`
tick a habit, `←` `→` change day and `t` comes back to today. On a chart, `←` `→` step through it.

## Personal API

Under the pages sits a read-only JSON API over the same data: habits and their entries, the
calendar with its repeats worked out, money (balances, transactions, budgets), the home inventory,
the song-of-the-day list, xrnlrn's decks and days, xrnrule's blocks and logs, the laptop's and the phone's screen time, what
apps report to the hub, and health (steps, heart rate, sleep, weight, SpO2 and stress, which xrnfit
sends to `POST /api/health` and the hub keeps). It also has what the hub fetches itself: the day's
exchange rates, and the weather with its warnings and radar (from Open-Meteo and the Bureau of Meteorology), which
xrnwea, xrntool and xrnfit's watch use. `/api/v1/search?q=` finds things in all of it by their
words, and in xrnmark's bookmarks and open tabs and xrnimg's albums, places and days. It's for
scripts, and later an assistant. Sign in with a read-only token made on the server, which can read
`/api/v1` and nothing else, or only the parts of it that `--paths` names; `token list` shows when
each was last used:

```sh
python xrnhub.py token add "laptop scripts" --data ~/xrnhub/data --users ~/.config/xrn-sync/users
curl -H "Authorization: Bearer xrnhub_…" https://<server>/xrnhub/api/v1/money/transactions?from=2026-11-01
```

[docs/api.md](docs/api.md) has every endpoint and field, and how xrnfit sends health. xrntube's
blocklist and mail are left out.

The hub is the only copy of the health history, so it comes out as a file of its own: on the server,

```sh
python xrnhub.py health export --format csv [--from 2026-01-01] [--to 2026-06-30] \
  --data ~/xrnhub/data --users ~/.config/xrn-sync/users
```

writes `health-<day>.csv` (or `.json`) beside you, readable only by you; or the Data page's Health
export downloads the same.

## Phone app

<img src="docs/screenshots/phone-app.png" alt="The phone app's Overview with its tiles, Review with the week, every day and each habit, and Apps with its cards, one showing an update waiting">

The phone app's Overview, Review and Apps, rendered from its Compose previews with made-up data
(the page tabs and the bottom bar aren't part of the previews).

`android/` is a native Android app, in Kotlin and Compose (Android 8 and up), with
the Server pages (Overview, Services, Traffic, Data, Security, Logs), Review (with screen time and
money, as on the web page) and Apps, and Search from the top bar of each
(`docs/search.md`: the hub's results, with this phone's own mail and notes asked of xrnmail and
xrnnote, each opening in its app). Today stays
on the web page, and so does fixing a habit: the day sheet shows them, but the app can't tick. It
reads the same API as the page, so a change to a reading on the server reaches both. Its charts are
drawn natively; a press or a drag moves a crosshair, with the numbers in a line above the plot.

```sh
cd android
./gradlew :app:testDebugUnitTest      # unit tests
ANDROID_USER_HOME=$HOME/.android ./gradlew :app:assembleRelease   # app/build/outputs/apk/release/app-release.apk
adb install -r app/build/outputs/apk/release/app-release.apk
```

Release builds are signed with the debug key in `~/.android`. Newer Android Gradle Plugins look in
`~/.config/.android` unless `ANDROID_USER_HOME` says otherwise, and a build signed with another key
won't install over the app. Check with `apksigner verify --print-certs` before installing.

To fill in the sign-in page, put `hub.address` and `hub.user` in `android/local.properties`, which
git ignores. It only ever connects over https. Sign in once: the phone keeps a session, encrypted
with a key in its keystore, and renews it as you use the app, so the password isn't stored. The top
bar's ⋯ menu signs out, after a second tap to confirm. A device login (`xrndev_…`, made on the server
with `xrn-device`, home-server `docs/device-tokens.md`) can go in place of the password, on the
sign-in page or under ⋯ → Settings: it is kept sealed the same way and sent as `Authorization:
Bearer` on every request instead of the session, which it replaces (the session is ended on the
server), so the phone holds nothing that opens the other services; taking the device login out
signs the app out. A refused login (401) stops every request until you sign in again, unless the
background check renewed the session meanwhile, which then takes over; a 403 to a device login
reads "Not allowed for this device", and the background check stops with a note that the alerts
are off. Nothing of the app goes into Google's backup or a move to a new phone.

Settings also show what the background check needs from the phone: HyperOS's Autostart, which every
install turns off and without which the check never starts once the app is closed, the battery
exemption, and when a check last reached the server. While one of the first two is off, ⋯ has a dot.

While you're signed in, the phone checks the server about every 15 minutes, app open or not, and
sends a notification when a service goes down, the server is unplugged, low, hot or nearly out of
disk, a backup is late, Tailscale stops, or the server can't be reached at all. It says each thing
once, then quietly replaces that note when it's over. A tap on one opens what it is about: the
service's page, the Data page for a late backup or a full disk, the Overview for the rest. Turning off xrnhub's notifications in Android
stops the checks too.

Open a release build before trusting it. Shrinking only happens there, so a debug build and the
unit tests can all pass while the installed app dies on launch.

To try it without a server, run the real hub on a made-up phone, then sign in to
`http://127.0.0.1:15238/xrnhub` as `tester` from a debug build:

```sh
python3 tests/demo_server.py /tmp/an-empty-folder     # the password lands in that folder
adb reverse tcp:15238 tcp:15238
```

To try alerts, signal that server to break something, then run the check, which saves waiting 15
minutes. Run it the way Android does: a broadcast or anything else that wakes the app also lifts
Android's block on idle apps, and hides the failure this is meant to find.

```sh
kill -USR1 <its pid>                                # stops xrnrule and pulls the charger out
adb shell cmd jobscheduler run -f com.xern.xrnhub 1 # a minute later, once the hub has noticed
```

The app's JSON tests read that server's real answers. If an answer changes shape, regenerate them:

```sh
python3 tests/demo_server.py /tmp/an-empty-folder --port 15239 --fixtures android/app/src/test/resources
```

Every page renders in a preview (`app/src/debug/.../ui/*Preview.kt`), so the screens can be checked
without a phone: `android preview render "?:app" --fqn=com.xern.xrnhub.ui.OverviewPreviewKt.OverviewLight`.

## Laptop app

<img src="docs/screenshots/laptop-app.png" alt="The laptop app in a dark theme: the sidebar with Server, Today, Review, Apps and Search, then Habits, Blocks, Home, Insta, Photos, Notes, Documents, Cards and Wallet, each with its app's tile, and the Review page on a rounded sheet beside it">

The laptop app on Review, in a made-up dark desktop theme.

`desktop/` is a window that holds every page on the home server, so none of them needs a
browser tab: the hub's Server, Today, Review, Apps and Search down a sidebar, then the habits web app,
xrnrule's Blocks page, xrnhome's laptop version, the song list, xrnimg's photo library,
xrnnote's notes, xrndoc's documents, xrnlrn's cards and xrnwal's wallet. Each page is the server's own, drawn on a rounded sheet beside the sidebar and
kept loaded once opened, so going back to one is instant and it is where you left it. A page left
in the background for half an hour is closed, and opens again at the address it was at. A page that
holds something unsaved stays open, and the window asks before it is loaded again, signed out or
closed with the window. A link from
one page to another (the hub's Habits icon, the habits app's Blocks button) switches pages; a link
to anywhere else opens in the usual browser, and a calendar or mail result of Search in xrncal or
xrnmail (`xrncal:` and `xrnmail:` links, the only apps' links it lets out).

With the helper `xrn-search` installed in `~/.local/bin`, Search shows this laptop's mail too
(`mail.js`). The helper reads it on the laptop, and nothing about it goes to the server. Without the
helper there is no Mail group.

It signs in with a device login when the desktop's keyring holds one: the token xrn-secret copies
at login into `$XDG_RUNTIME_DIR/xrn-secret/hub-window.header` (keyring entry `hub-window`), else
the bar widgets' `hub.header` (`hub-device`), one line
`Authorization: Bearer xrndev_<id>_<secret>` (`device.js`).
The window puts that header on its requests to the pages it shows, and to nothing else, so no page
signs in, nothing is renewed and the window keeps no password; the first start then asks only for
the server's address. Make the token for the services the pages are on, from the laptop:

```sh
ssh <server> '~/.local/bin/xrn-device add hub-window --services xrnhub,xrnloop,xrnrule,xrnhome,xrnins,xrnimg,xrnnote,xrndoc,xrnlrn,xrnwal' | xrn-secret set hub-window
xrn-secret runtime
```

A page whose service the token doesn't name falls back to its own sign-in. A revoked token is
dropped at its first refusal (so it can't lock the laptop's address out) until the file changes, and
Sign out holds it back until the address is confirmed again. Without a device login, the first
start asks for the address and the sync password, and signs every page in at once; the password is
kept in the system keyring, which answers the pages that ask for it with a password box (xrnhome's
laptop version). About 30 seconds after it starts, and every six hours
while open, it tells the hub which version of xrncal, xrnmail, xrnsheet, this window and xrnkey
the laptop has installed, and any older one still running, for the Apps page (`installed.js`). The
sidebar marks a page whose server is down, and its
last line says whether all is well; the button beside it opens the settings, with the address, the
account (or the device login's id, for `xrn-device revoke`) and Sign out.

The frame takes the desktop's colours from the current Omarchy theme
(`~/.local/state/omarchy/current/theme/colors.toml`) and changes with it, and the pages follow the
theme's light or dark. Off Omarchy it follows the system's. Radicale's own page is left out: it only
makes and renames calendars, which xrncal does, and wants the calendar password every time.

`Ctrl+1`…`Ctrl+9` go to Server, Today, Review, Apps, Habits, Blocks, Home, Insta and Photos (Search has `Ctrl+K`), `Ctrl+F` finds words on
the open page (`Enter` and `Shift+Enter` go through the matches, `Esc` closes; Insta takes it to its own search), `Ctrl+R` or
`F5` reloads one (`Ctrl+Shift+R` without the cache), `Alt+←` `Alt+→` go back and forward, `Ctrl+=` `Ctrl+-` `Ctrl+0` zoom and `Ctrl+Q` quits.
A page in full screen has the whole window and keeps all of these for itself: an xrnlrn drill is
answered with the desktop's own shortcuts, `Super+W` among them, which the window has the compositor
hold back until the drill ends.
`xrnhub --page=today` opens a page, in the window already open if there is one, and
`xrnhub --open=/xrnimg/#search/beach` one of them at an address of its own; the launcher entry has
Today, Review and Server as actions.

```sh
cd desktop
npm test                 # unit tests
npm run test:window      # the app for real, headless, against tests/demo_server.py
npm start                # try it from the checkout
npm run app:install      # tests, then ~/Applications/xrnhub.AppImage and its launcher entry
```

`app:install` runs both test suites first and stops if either fails.

It keeps its settings and the pages' sign-in in `~/.config/xrnhub-desktop`. The launcher runs the
AppImage unpacked into `~/.cache/xrnhub`, so it doesn't depend on a FUSE mount staying up. It is
Electron with no build step: `main.js` holds the window and its rules, `pages.js` which address
belongs to which page, `theme.js` the frame's colours, `device.js` the device login, `logins.js` the password boxes,
`mail.js` the mail helper, `hub-preload.js` the one call the hub's page has to it,
`installed.js` the laptop apps' versions, and `shell/` the sidebar.

## Search panel

`launcher/` is Search as a panel over the Omarchy desktop, opened by a key or the Omarchy menu: one box,
the best nine results, and Enter opens one in its app. Two parts:

- `xrn-search`, a helper in Python's standard library. It reads xrnmail's mail file on the laptop,
  in a way that changes nothing there, and asks the hub for the rest with a read-only token that
  can only search. The laptop window uses it too, for mail alone.
- `omarchy-plugin/`, the panel (`<user>.xrnsearch`), in the desktop's own colours and font.

```sh
python3 server/xrnhub.py token add "search panel" --paths search --data ./data --users <htpasswd file>    # on the server
launcher/install.sh https://<server>/xrnhub    # on the laptop; says what's left to do
```

The token goes in the login keyring as `hub-search` (home-server's `xrn-secret`). The panel says
"Offline" without it, or when the hub doesn't answer, and mail still shows. `launcher/find.py` is a copy of
`server/hublib/find.py`, and a test holds them equal. `docs/search.md` has the rest.

## Running it

Python 3.11 or newer, plus `bcrypt`.

```sh
python3 server/xrnhub.py --port 5238 --web web \
  --data ./data --users <htpasswd file> --home <folder holding the services' data>
```

Open `http://127.0.0.1:5238/xrnhub/` and sign in with a user from the htpasswd file. To see every
page filled in without a home server, run `python3 tests/demo_server.py <empty folder>` instead: it
prints where it listens and where the password is.

To install it on a home server next to the other sync services (Termux, runit and Tailscale Funnel):

```sh
server/deploy.sh [--force] [ssh-host]
```

It ships only a clean `main`: with uncommitted or untracked changes in `server/` or `web/`, or on
another branch, it changes nothing (`--force` sends them anyway). It runs the tests first and
changes nothing if they fail, then copies `xrnhub.py`, `hublib/` and
`web/` across, sets up the runit service on first use and restarts it after that. The hub's own data
stays in `~/xrnhub/data` on the server.

A request still being answered after 20 seconds is written to the log with the stack of the thread
working on it (`server/hublib/stuck.py`), and again every ten minutes while it goes on. For a hub
stuck somewhere else, `kill -USR1 <its pid>` writes every thread's stack to the log.

`tools/year_book.py` makes a year into an A4 book, two pages a month, of xrnimg's photos, the songs of the day
and the habits. It runs on the laptop with a read-only token and sends nothing; its first lines say how.

### How it fits together

The hub runs on the same machine as the services it shows, so it reads their files: xrnloop's
SQLite, xrnrule's, xrnwal's, xrnhome's, xrnmail's and xrnmark's JSON, xrnimg's photo index,
Radicale's calendars and xrnins' song list, and it counts xrnnote's, xrnmoni's and xrndoc's files
without opening them. Of xrnlrn it reads its decks' names and counts and what was done each day, not the cards.
That needs no stored password and adds no load to them, and `server/hublib/sources.py` is the only
file that knows those formats. A service that isn't set up, or a file that won't parse, reads as
empty: the page shows less and doesn't fall over. Apps can also report to the hub
(`POST /api/events`, such as xrnmail saying how many emails it's holding), and xrnfit posts health
to `POST /api/health`, which the hub keeps in `hub.sqlite`; `POST /api/health/delete` takes one
record back out, such as a guest's weighing or a night the watch made up. xrnkey, the keyboard, has no network, so the hub
keeps its releases (`data/update/xrnkey/`, which its release script fills) and its personal words
(`/api/keyboard/words`, which the phone app and the laptop's `xk-sync` sync with): see
[docs/design.md](docs/design.md), "The keyboard".

Sign-in is the shared `xrn_session` cookie, or for devices Basic auth or a device login
(`Authorization: Bearer xrndev_…`, home-server `docs/device-tokens.md`), against the users file all
the sync services share. Ten wrong passwords from one address in 15 minutes get a 429, and signing
out ends the cookie on every server that takes it.

[docs/design.md](docs/design.md) explains each choice: why it reads files, days, nudges, the
monitor, the phone app's alerts, the API and security.

## Limits

- Android shuts most of `/proc` to apps, so there is no overall CPU figure for the phone.
- Versions are each repo's number, written into `server/hublib/apps.py` by hand, with what an update
  channel hands out beside it where that differs. The phone app sees what its own phone has, and
  the laptop window what the laptop has (an AppImage's version once it has been started since it
  was installed); Zen's extensions report none.
- Health counts one source a day for each measure, so a day that changed source shows one source's
  figures. Steps, distance and active energy are the exception since 1 Dec 2026: each quarter hour
  counts whichever of the watch and the phone counted more. Distance and active energy are
  small figures under Today's steps; no page draws them over time.
- Health keeps calendar days, so between midnight and the habit day's start (3:00 by default) the
  pages show yesterday's health beside yesterday's habits.
- The hub stores no calendar password, so it can't add events or log time.

## Tests

```sh
cd tests && python3 -m unittest test_health test_ical test_daybook test_rules test_review test_monitor test_server test_api test_apps test_keyboard test_piano test_search test_stuck test_launcher test_weather test_wx test_wallet test_deploy test_year_book
cd android && ./gradlew :app:testDebugUnitTest
node --test tests/web/*.test.mjs    # the Search page's and the search panel's rules, without a browser
cd desktop && npm test && npm run test:window
cd tests && python3 -m unittest test_public    # scripts/: the public copy's snapshot and scan
```

CI runs the server, web and laptop window's unit tests once per pull request, and the phone app's when `android/` changes; a newer
push cancels the older run, and **Run workflow** runs either on `main` by hand. They use made-up
data. Never add real data to this repo.

## Licence

[MIT](LICENSE) © Xernnn.

The pages, the phone app and the laptop app are set in MiSans by Xiaomi, used under the MiSans
font licence (free for commercial use when the software notes that it uses MiSans). The font files,
in `web/fonts/` and `android/app/src/main/res/font/`, are not covered by this repository's licence.
https://hyperos.mi.com/font/en/
The phone app's numbers are a font of their own, `xrn_hand.ttf`, drawn for the xrn apps.
