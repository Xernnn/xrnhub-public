# Search everything (in xrnhub): feature spec

One search box over the owner's own apps' data: mail, calendar, bookmarks and open tabs, notes,
photos, xrnwal bills, xrnhome items, xrnins songs and xrnloop habits. It replaces opening six apps
to find one thing. It isn't a new app. It's a part of xrnhub, which already reads most of these
services' files on the home server. It isn't modelled on any product: the result list follows what
a desktop launcher does (type, arrow, Enter), and every result opens in the app that owns it.

Decided with the owner on 10 Dec 2026: the box is in three places: (1) the laptop launcher, (2) a
Search page in xrnhub's web UI and its laptop window, (3) a Search tab in the xrnhub phone app that
opens results in the right phone app. Since 1.8.1 (20 Dec 2026) the phone's is a button in the top bar
instead of a tab.

## Answers (10 Dec 2026)

- **Laptop:** its own search panel on its own key, plus a "Search" row in the Omarchy menu that opens
  it. Omarchy's menu stays on Super+Space.
- Defaults until the owner says otherwise: notes themselves in the hub laptop window come later;
  laptop mail is read from xrnmail's file directly (read-only), so it works with xrnmail closed.

## Terms

- **Source**: one kind of data searched: Mail, Calendar, Bookmarks, Tabs, Notes, Photos, Money,
  Home, Songs, Habits.
- **Result**: one thing found: an event, a bill, an album, a note… It has a title, a short second
  line, a figure on the right, a time, a score and an **open target**.
- **Open target**: what to open, as an app, a verb and ids (`xrncal` · `event` · uid and start).
  Each surface turns it into its own way of opening the thing. It is never a command, an intent or
  a URL to run as given, except a bookmark's or tab's own http(s) address.
- **Jump row**: a result that opens another app's own search with the query filled in ("Notes ·
  dentist", "Photos · beach"). It's used where that app's search is better, or the only one possible.
- **Server sources**: those xrnhub reads on the home server (Calendar, Bookmarks, Tabs, Photos,
  Money, Home, Songs, Habits). **Device sources**: those searched only where they are kept (Mail on
  the laptop and on the phone, Notes on the phone).

## Day one (must have)

1. `GET /api/v1/search?q=` on xrnhub: server sources, ranked, with open targets. The hub keeps its
   index in memory and writes no new file.
2. A Search tab in the hub's web UI and laptop window, keyboard-first. In the window it also shows
   this laptop's mail.
3. The laptop search panel: server sources plus this laptop's mail. Enter opens the
   right app.
4. Search in the xrnhub phone app: server sources plus the phone's own mail (xrnmail-android)
   and notes (xrnnote), read on the phone through each app's search provider.
5. Every result opens the owning app at that thing, on each surface (table under "Opening a
   result"), with the deep links each app needs added.
6. The search text is never logged or stored anywhere. Mail and note text never reach the server.

## Later (not now)

- Notes in the laptop window as real results while the Notes page is unlocked there:
  the window's process hands the query to the Notes view's preload, which posts it to its own page
  only. No other page on the server's shared origin can ask.
- xrnrule blocks, screen-time sites and health days ("weight 2025") as sources.
- Boost what was opened before, counted only on each device.
- A phone home-screen search widget.
- Older mail on the mail servers from the panel, as xrnmail's own search does (`server-search.ts`).
  For now the Mail jump row opens xrnmail's search, which does it.

## Out of scope

- Writing anything. Search only reads, and xrnhub stays read-only toward every service.
- A copy of any service's data on the hub's disk, a search history, or "recent searches". These
  would be new stores of private text.
- Notes on the server or in the hub, in any form, even hashed words: hashed words can be guessed.
- Photo content (faces, objects, text in pictures). xrnimg has no AI features.
- xrntube's blocklist and the server monitor.
- Other people's data: on a hub with several users, a user searches only their own (songs: the
  owner only, as `/api/v1/songs`).

## Sources

| Source | Searched where | Fields matched | Second line · figure | New read for the hub? |
|---|---|---|---|---|
| Calendar | hub (Radicale files, the existing `CalendarIndex`) | title, location, description | day and time · calendar name | no |
| Bookmarks | hub (xrnmark-sync `bookmarks.json`) | title, address host and path, folder names | folder path · host | **yes** |
| Tabs | hub (xrnmark-sync `tabs.json`) | title, address | device name · host | **yes** |
| Photos | hub (xrnimg `photos.sqlite`, read-only) | album titles and descriptions; place names; dates | album: dates · count; place: count; day: count | **yes** |
| Money | hub (xrnwal `state.json`) | bill note, category and parent, tags, account, amount; account, savings plan and repeating-bill names | date · category · account; signed amount | no |
| Home | hub (xrnhome `state.json`) | name, room, category, note | room · category; quantity and unit, "To buy" | no |
| Songs | hub (xrnins database) | title, artists, genre; held songs | genre; "Day 291" or "On hold" | no |
| Habits | hub (xrnloop database) | name, question, description | today's mark or amount; streak | no |
| Mail | laptop: xrnmail's `mail.sqlite` (FTS5 table `search`); phone: xrnmail-android's store (FTS4) | subject, sender, body | sender · date; account | device only |
| Notes | phone: xrnnote's Room database (plain text inside Android's file encryption) | title, text; not hidden, not deleted | folder · date | device only |

- **Repeating events** are one result per series, timed at the next occurrence from now, or the
  last one if the series has ended.
- **Photos by word** beyond albums and places (descriptions, file names, phone folders) are left
  to xrnimg's own search grammar (`photolib/search.py`): the hub adds a jump row instead of copying
  the grammar.
- **Tabs** include every device's, each labelled with its device's name, as xrnmark shows them.
- **Money** leaves out an archived ledger's bills and repeating bills (xrnwal's copy version 5), as the
  wallet's own Search does until that ledger is picked. Accounts show their balances, which still
  count them.

## Finding and ranking

One module, `server/hublib/find.py`. The laptop helper uses the same file, and a case file
`tests/search_cases.json` holds the expected orders, which the phone's Kotlin port runs too.

- **Folding**: lower case, accents off, and đ/Đ → d, as xrnimg's `fold` does, so "da lat" finds
  "Đà Lạt" and "pho" finds "Phở". Words are split on anything that isn't a letter or digit.
- **Every word must match** the start of a word somewhere in the result's fields, so "dent"
  finds "Dentist". At most 20 words and 200 characters; the rest is ignored.
- **Dates and amounts** are read first, with xrnimg's date grammar (today, yesterday, 13 June,
  June 2025, 2025-06, 2025-06-13). A date word matches a result's day, or the same words in its
  text, so an album called "Japan 2025", the song "Yesterday" and a "May trip" are still found. A
  number with a decimal point ("12.50") matches a bill's amount, or its own digits in the text
  ("Python 3.14"); one with a currency sign ("$12.5") only the amount. What matched as a date or an
  amount alone adds nothing to the score.
- **One letter** matches titles only. Bodies (descriptions, notes, mail text) count from 2.
- **Score** (whole numbers, higher first):
  - where the words matched: all in the title 600, the title and other fields 400, none in the
    title 200;
  - the title: the same as the query +300, starts with it +200, two or more words in the typed order +50 (the best one
    of the three);
  - things you open by name (habit, home item, album, place, bookmark, account, savings plan) +50;
  - time: an event in the next 7 days +150, the next 30 +100, the past 7 +60; anything dated (mail,
    bills, songs, photo days) +100 halved every 90 days of age;
  - ties: what is closest to now (the newest of what's past, the next of what's ahead), then the title
    A–Z.
- **Top**: the best 4 results overall, at most 2 from one source, then each source's group,
  ordered by its best score. A group shows 5, and "+N" shows the rest, up to 50.

## The answer

`GET /api/v1/search?q=<text>[&source=<name>][&limit=<n>]`. With `source`, the answer has that
source's results only, up to `limit` (at most 50). It's listed in `/api/v1`. A read-only token made
with `--paths search` reads this and nothing else.

```json
{"q": "dent", "ready": true, "took": 18,
 "groups": [{"source": "calendar", "count": 3, "results": [
   {"source": "calendar", "kind": "event", "id": "…", "title": "Dentist",
    "sub": "Tue 16 Dec 09:00 · Personal", "figure": null, "when": "2026-12-16T09:00:00+11:00",
    "score": 1150, "marks": [[0, 4]],
    "open": {"app": "xrncal", "verb": "event", "uid": "…", "at": "2026-12-16T09:00:00+11:00"}}]}],
 "top": ["calendar:…", "money:…"],
 "jump": [{"app": "xrnimg", "verb": "search", "q": "dent"}]}
```

- `marks` are the matched spans in `title`, to draw them bold.
- `ready` is false while the calendar's first sweep runs. Sources not set up are left out.
- Errors as the rest of the API: 400 for an empty or over-long `q`, 401, 429.

## Opening a result

Each surface has a fixed table from (app, verb) to how it opens. An id that doesn't fit its app's
pattern, or an address that isn't http(s), leaves the row unopenable (dimmed), never guessed at.

| Target | Laptop panel and window | Hub page in a browser | Phone (hub app) |
|---|---|---|---|
| xrncal event / day | `xrncal://event/<uid>?at=…` (new) opens xrncal at the event | the same link | xrncal-android: the day (`content://com.android.calendar/time/<ms>`, exists) plus extra `uid` (new): the event opens if found |
| bookmark, tab | the address in the usual browser (Zen) | the address | the address (`ACTION_VIEW`, Quetta) |
| xrnimg album / place / day / search | xrnhub window: `/xrnimg/#album/<id>` or `#search/<q>` (both exist) | same page paths | xrnimg: `xrnimg://album/<id>`, `xrnimg://place/<id>`, `xrnimg://day/<yyyy-mm-dd>`, `xrnimg://search?q=` (new) |
| xrnwal bill, account, plan | xrnhub window, Wallet page (xrnwal's laptop page, since 0.2.0): `/xrnwal/#/bill/<id>` (the bill open over Home), `#/accounts/<id>`, `#/savings/<id>` | same page paths | xrnwal: `xrnwal://bill/<id>`, `xrnwal://account/<id>`, `xrnwal://plan/<id>` (new) |
| xrnhome item | xrnhub window: `/xrnhome/#/item/<id>` (route new) | same | xrnhome: `xrnhome://item/<id>` (scheme new, Expo Linking) |
| xrnrule page (Today's limits and gates) | xrnhub window: `/xrnrule/`, which has no address for one block | same | not used: the hub app has no Today |
| xrnlrn page (Today's cards) | xrnhub window: `/xrnlrn/` | same | not used: the hub app has no Today |
| xrnins song | xrnhub window: `/xrnins/#song/<id>` (route new) | same | the xrnins page in the browser |
| xrnloop habit | xrnhub window: `/xrnloop/#/habit/<uuid>` (exists) | same | xrnloop: `xrnloop://habit/<uuid>` (new; it looks up the row id and starts ShowHabitActivity) |
| xrnmail thread | `xrnmail://thread/<account>/<thread>` (new), reusing the notices' `open-thread` | no Mail group | xrnmail-android: explicit intent with the thread id (new, guarded by its search permission) |
| xrnnote note | jump row only: xrnhub window, `/xrnnote/#search/<q>` (route new); the page asks the passphrase if locked | jump row, same path | xrnnote: explicit intent with the note id (new, guarded) |

- On the phone (`data/SearchLinks.kt`) an app's link is a `VIEW` intent to that app by name, never to
  whatever else takes the address. An all-day event's date becomes noon of that day there. An app too
  old for its link opens on its start screen, and a result whose app isn't installed is dimmed.
- The laptop opens xrnhub pages through the window: `xrnhub --open=/xrnimg/#search/beach` (new,
  beside `--page=`). It's checked by `pages.openFromArgs` to be one of the window's own pages at its own
  path (no API address, no `?query`), and the running window takes it (single instance).
- `xrncal://` and `xrnmail://` are registered by each app's desktop entry
  (`x-scheme-handler/…`, `%U`). They only ever show something: no link creates, sends, moves or
  deletes, as xrnmail's `mailto:` handling already only fills a draft. A web page that opens one
  learns nothing.
- The xrnhub window lets out only `xrncal:` and `xrnmail:` among non-web links, through the existing
  one-a-second gate.

## Hub: Search page (web and laptop window)

### What it shows
- A "Search" tab beside Today, Review, Apps and Server (`#search`, `#search/<q>`), and a Search row
  in the window's sidebar.
- The box, then Top, then the groups, each headed by its app tile and count ("Calendar 3").
- A row: tile, title with the match in bold, the second line, the figure on the right.
- In the laptop window only: a "Mail" group from this laptop (below). In a browser there is none.
- Nothing under an empty box. No results: "No results". Hub not answering: "Offline".

### What you can do
- **Type**: results after 120 ms without a key; `/` or Ctrl+K anywhere on the hub focuses the box.
- **↑ ↓**, **Enter** opens, **Tab** jumps to the next group, **Esc** clears.
- **+N** on a group: the rest of that source, up to 50.
- **A wallet bill, account or plan**: the Wallet page, at it.
- The address keeps the query (`#search/<q>`), so Back works. The query isn't kept anywhere else:
  not in localStorage, which every page on the server's shared origin can read.

### Mail in the laptop window
- The window's own process runs the laptop helper (`xrn-search --serve --only mail`) and hands its
  results to the hub's view only, through a preload that only that view has (`desktop/mail.js`,
  `hub-preload.js`). The other pages' views have no preload, and the window checks who asks.
- The page puts the group among the server's by its score. What's typed goes to the helper on its
  input, and nothing about mail goes to the server.
- The helper runs while someone searches and is ended after a minute without a question. One that
  doesn't answer in 3 seconds is no Mail group for that question.
- Helper not installed, or xrnmail's file missing: no Mail group.

## Laptop: search panel (Omarchy shell plugin `<user>.xrnsearch`)

### What it shows
- An overlay from Omarchy's kit (`OverlayWindow`, the reference being `plugins/emojis`; the kit's
  `KeyboardPanel` grows out of a bar widget, and this has none): the box, then one list of at most 9
  rows, at most 3 from one source, each with its app tile. Then the jump rows that apply
  ("Notes · dentist", "Photos · dentist", "Mail · dentist"), the first two when the hub answers.
- Everything in it is drawn as plain text. A row with nothing to open is dimmed, and the arrows
  pass it.
- Follows the Omarchy theme, font and language, as the bar widgets do.
- The foot: "Offline" when the hub doesn't answer. Mail still shows.

### What you can do
- **Open it**: from the "Search" row in the Omarchy menu (user extension
  `~/.config/omarchy/extensions/omarchy-menu.jsonc`, row `search`, aliases "find"), or its own key.
  Super+E was free when it was built (December 2026), and is what the installer suggests.
- **Type**: from 2 characters. **↑ ↓ Enter** opens; **Esc** closes. Rows that arrive late are put
  in place without moving the selected row. The first rows wait up to 150 ms for both answers.

### The helper `xrn-search`
- Python 3 standard library only, installed to `~/.local/lib/xrn-search` by `launcher/install.sh` in
  the xrnhub repo, with its copy of `find.py`, and started by `~/.local/bin/xrn-search`.
- `xrn-search --serve`: one JSON line in per query, one out per answer, for as long as the panel is
  open. Started when it opens, ended when it closes. In: `{"id": 7, "q": "dent", "limit": 5}`. Out:
  `{"id": 7, "groups": [{"source", "count", "results"}]}`, each group as in `/api/v1/search`, with
  the same `id`; answers may come in any order. A mail result opens
  `{"app": "xrnmail", "verb": "thread", "account": …, "thread": …}`. The window starts it with
  `--only mail` (`desktop/test/helper.js` is the stand-in its tests use).
- Without `--only` a question has an answer from each side as it comes, marked `"from": "mail"` or
  `"from": "hub"`, with the jump rows it gives (`"jump": [{"app", "verb": "search", "q"}]`). The
  hub's says `"offline": true` when it doesn't answer, and is said again while the hub is still
  reading something (`ready: false`). Only the newest question is answered.
- In: `{"open": <a result's open>}` opens it.
- The hub's address is in `~/.config/xrn-search/config.json` (`{"server": "https://…/xrnhub"}`).
- Server sources: `GET /api/v1/search` with a read-only token made with `--paths search`, kept in
  the login keyring as `hub-search` (`xrn-secret`), read from its RAM copy
  (`$XDG_RUNTIME_DIR/xrn-secret/hub-search.token`). 3-second timeout.
- Ten refused logins lock the whole house out, so a refused token is never sent twice: its hash is
  kept in `$XDG_RUNTIME_DIR/xrn-search/refused`, and until the token is another one the panel says
  "Offline". After a 429 it waits as long as the hub says.
- Mail: xrnmail's `mail.sqlite` opened read-only with `query_only`, FTS5 `MATCH` on the folded
  words. Plain `mode=ro` isn't enough: it changes the `-shm` file while xrnmail is open, and leaves a
  new one behind when it's closed. So it's opened with `readonly_shm=1` where there's a `-wal`, and
  with `immutable=1` where there's none (then read again if one has appeared meanwhile). Nothing on
  disk changes, and xrnmail never waits for it.
- Of the mail it reads only the columns listed in xrnmail's `docs/design.md`, under a new heading "Read by
  xrn-search", and only for `user_version` values it knows. Otherwise there is no Mail group, never
  wrong results.
- Opening runs fixed argument lists (`xdg-open <checked address or scheme link>`, the xrnhub
  AppImage with `--open=`), never a shell string built from result text. They're started with
  `systemd-run --user --scope`, so what opens outlives the panel and the shell; `uwsm-app` would
  write the whole argument list, so someone's search, in the journal.

## Phone: Search (xrnhub app)

### What it shows
- A button in the top bar, beside the menu, on every tab and on Settings. It opens Search as a page
  over the one it was tapped on: a back arrow and the box, focused with the keyboard up.
- Top, then groups, as the web page. Mail and Notes come from the phone itself.
- "Offline": server groups are gone and Mail and Notes still show.
- No way into xrnnote's own search: the notes are right there. xrnimg's is.

### What you can do
- Type (from 2 characters, 150 ms), tap a row to open it in its app, "+N" for more.
- **Back**, the phone's or the arrow, closes it, on the tab it was opened from, scrolled to where it was.
- Coming back from a result finds the search as it was left. Closing Search forgets it.
- An app that isn't installed, or that hasn't granted its search: that group is left out.

### Reading the phone's own mail and notes
- xrnmail-android and xrnnote each get a read-only `SearchProvider`
  (`com.xern.xrnmail.search`, `com.xern.xrnnote.search`). Each takes a query of 2 or more
  characters and returns at most 50 rows: id, title (subject), sender or folder, time, and a
  snippet of 80 characters around the match. Nothing can list everything.
- Each is guarded by its own permission (`com.xern.<app>.permission.SEARCH`,
  `signature|knownSigner`), granted to the hub app's certificate by digest, as xrnkey's `SYNC_WORDS`
  does (`@array/hub_certs`). The hub is signed with the debug key and these two with the release
  key, which is why knownSigner is needed. The note and thread "open" activities need the same
  permission, so no other app can open a note by id.
- xrnnote: hidden notes, Recently deleted and recordings are never returned. A switch in Settings,
  "In xrnhub search", is on by default.
- The words go as the query's argument, never in its address, which Android can write to its event log.
  They're matched as words only (a date finds mail that says it, not mail of that day), at least one of two
  letters; what's typed never reaches SQL as a pattern.
- What each app opens by id comes in by an `activity-alias` of its own: one behind the permission for the
  hub, one that isn't exported for the app's own notices. Their screens used to take the id from any app.
- Below Android 12, which doesn't know knownSigner, the hub isn't let in.
- The hub app adds the providers' authorities to its `<queries>`. It ranks their rows with the
  Kotlin port of `find.py`, checked against `search_cases.json`.
- What's typed and found lives only in memory while Search is open, never in the hub app's `PageCache`
  or its saved state. If Android ends the app meanwhile, it comes back on the tab underneath.

## What each part gains

- **xrnhub server**: `hublib/find.py`; readers for xrnmark (bookmarks, tabs) and xrnimg (albums,
  places, days), all read-only; `/api/v1/search`; `search` as a token path; `docs/api.md`. The log
  line shows `q=…` in place of the search text, for every route.
- **xrnhub web**: the Search tab. Demo data for it in `tests/demo_server.py`.
- **xrnhub desktop**: the Search sidebar row, `--open=`, the `xrncal:`/`xrnmail:` allowance, and the
  mail bridge to the hub view.
- **xrnhub phone**: Search, the provider client, the intent table, and `<queries>`.
- **xrnhub `launcher/`**: `xrn-search`, the plugin, the menu row, `install.sh`.
- **xrncal-desktop**: `xrncal://event|day` in `second-instance` and at start; the desktop entry's
  MimeType. **xrncal-android**: the `uid` extra on the existing time link.
- **xrnmail**: `xrnmail://thread|search`; the "Read by xrn-search" contract and its test.
  **xrnmail-android**: SearchProvider, permission, open-thread entry.
- **xrnnote**: SearchProvider, permission, open-note entry, the Settings switch; page routes
  `#search/<q>` and `#note/<id>` (after unlock).
- **xrnimg** phone, **xrnwal**, **xrnloop**, **xrnhome**: the deep links in the table. **xrnhome**
  web: `#/item/<id>`. **xrnins** web: `#song/<id>`.
- **home-server laptop scripts**: `hub-search` in `xrn-secret` and its RAM copy.
- Each app that changes gets its version bump, and xrnhub's `server/hublib/apps.py` gets the new
  numbers (`xrn-ship`).

## Data and privacy

- **The hub** keeps its search index in memory only: folded text of what it already reads, plus
  xrnmark's bookmarks and tabs and xrnimg's album titles, place names and dates. It writes no file,
  and nothing new is in the nightly backup. A restart builds it again.
- **New reads**: xrnmark-sync's `bookmarks.json` and `tabs.json`, and xrnimg's `photos.sqlite` and
  `places.sqlite`, opened read-only like the others. Files only, never another service's HTTP API
  with a stored password.
- **The search text** goes to the hub over the Funnel's HTTPS with a login, and is never logged:
  `log_message` replaces it, with a test. Answers are `no-store`.
- **Mail** is searched only on the laptop (xrnmail's file) and on the phone (xrnmail-android's
  store). It never goes to the server: in the hub window it passes from the window's own process to
  the hub view, and nowhere else.
- **Notes** are searched only on the phone (xrnnote's provider) and in xrnnote's own page after it's
  unlocked. The hub never holds note text, keys or words.
- **On the phone**, other apps can't use the providers (signature permission), and the results
  aren't cached to disk.
- **Logins**: the panel uses a read-only token limited to `search`; the phone app its device login;
  the web page its session.
- Nothing goes anywhere but the home server. No analytics.
- **Public repos** (xrncal-*, xrnhome, xrnloop, xrnmail, xrnnote…) get only deep links and
  providers, with made-up test data and no server address.

## Freshness and offline

| What | When a change shows up |
|---|---|
| Money, Home, Habits, Bookmarks, Tabs, Photos, Songs | at the next search after the file changes (each source is rebuilt when its file's stamp moves; checked at most once a second) |
| Calendar | within 5 minutes (the existing background sweep); a search older than 60 s since the last sweep starts one |
| Mail, Notes | at once (read live on the device) |

- Hub not reachable: server groups are left out and "Offline" shows. Device groups still show.
- Hub just started: `ready: false` until the calendar's first sweep; the other sources are there.
- Speed: under 150 ms on the home server for 50,000 results' worth of text. The panel shows local
  mail first and the server groups when they arrive.

## Tests

- **Hub** (`tests/test_search.py`, made-up data for every source):
  - folding (Vietnamese, accents);
  - every word must match; prefixes; one-letter rule; dates and amounts;
  - the orders in `search_cases.json`; Top's at most 2 per source;
  - each reader against made-up files, and a source not set up reads as empty;
  - a file changed under the same size is read again;
  - repeating events timed at the next occurrence;
  - `--paths search` reads search and nothing else, and a search-only token can't read `/api/v1/money`;
  - a non-http(s) bookmark has no open target;
  - the log line never holds the query;
  - the speed bound on 50,000 made-up results (a laptop-side guard).
- **Hub web** (`node --test`): rows built without `innerHTML` from data; keys; `#search/<q>`
  round trip; wallet results linking to the Wallet page. `demo_server.py` has data to search.
- **Hub desktop**: `--open=` accepts only the window's pages; only `xrncal:` and `xrnmail:` get out;
  the mail bridge exists in the hub view and in no other; `test:window` searches the demo server.
- **Hub phone**: the Kotlin ranking against `search_cases.json`; the intent table, one case per
  verb, and bad ids refused; a missing app or a refused provider leaves its group out; Search opened and
  closed over a tab, and a result opened from it.
- **Laptop helper**: made-up `mail.sqlite` built by xrnmail's own migrations (copied fixture),
  unknown `user_version` → no Mail; a stub hub, a timeout → Offline; opening runs argument lists.
- **xrnmail**: the "Read by xrn-search" columns exist after every migration; `xrnmail://` links
  only show.
- **xrnmail-android, xrnnote**: provider permission declared with the hub's digest; hidden and
  deleted notes never returned; row and snippet limits; a short query returns nothing.
- **Each deep link**: its app opens the right thing on made-up data, and a bad id opens the app's
  start screen.
- **The plugin**: `omarchy agent look plugin` with the helper in demo mode.

## Order of work

1. Hub server: `find.py`, the readers, the endpoint, the token path (deploy).
2. Hub web Search tab, then the window (`--open=`, the mail bridge).
3. The laptop helper and the panel, and `xrncal://` and `xrnmail://`.
4. Phone deep links, app by app, then the two providers, then the hub app's Search tab.
