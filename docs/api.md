# The personal API

Everything the xrn apps know about you, as plain JSON, under `/xrnhub/api/v1`. It only reads: each
answer is worked out when it's asked for, from the services' files, or for health from what xrnfit
posts to the hub. It's meant for scripts, and later for an assistant.

What's in it: habits (xrnloop), the calendar (Radicale), money (xrnwal), the home inventory
(xrnhome), flashcards (xrnlrn), the song-of-the-day list (xrnins), blocks, what the devices logged and their screen
time (xrnrule), what
apps report to the hub, and health: steps, heart rate, sleep, weight, SpO2 and stress (xrnfit). What
isn't: the bookmarks, open tabs and photo library themselves (xrnmark, xrnimg), which only
`/api/v1/search` finds things in; xrntube's blocklist; mail (it stays on the laptop; xrnmail only sends counts), and the
server monitor, which keeps its own pages under `/api/server`.

## Signing in

Use a read-only token:

```sh
curl -H "Authorization: Bearer xrnhub_…" https://<server>/xrnhub/api/v1
```

A token reads `/api/v1` and nothing else. It can't tick a habit, post an event, see the monitor or
sign a browser in. The sync password, which works here too, can write to every service, so give a
script a token instead.

Tokens are made on the server, which keeps only their hash:

```sh
cd ~/xrnhub
python xrnhub.py token add "laptop scripts" --data ~/xrnhub/data --users ~/.config/xrn-sync/users
python xrnhub.py token add "auto ticks" --paths health/weight,calendar,money/transactions,inventory ...
python xrnhub.py token add "search panel" --paths search ...
python xrnhub.py token list ...       # id, when it was made, when it was last used, its name, what it reads
python xrnhub.py token revoke <id> ...
```

`add` prints the token once. A token reads its user's data: the first user in the users file
unless `--user` says otherwise. With `--paths` it reads only those parts of `/api/v1` (each with
what's under it: `health` covers `health/weight`); anywhere else it gets a 403, which isn't counted
as a wrong login. A path that isn't part of the API is refused when the token is made. Without
`--paths` it reads all of `/api/v1`, as every token made before 27 Nov 2026 does. When each token
was last used is written to `tokens-seen.json` beside `tokens.json`, at most every 10 minutes, and
`list` shows it. It stops working when it's revoked, or when its user leaves the
users file, and the running hub notices either at once. A new sync password doesn't end it: after a
leak, revoke the tokens too. Wrong tokens count toward the same limit as
wrong passwords: ten from one address in 15 minutes, then 429. Using a right token clears none of
them, and the limit never refuses a right one.

A **device token** (`Bearer xrndev_…`) is something else: a full login for one device, in place of
the sync password, to the services it was made for. One made for `xrnhub` reads `/api/v1` too, and
everything else the password reaches here, but can't sign a browser in. They're made and revoked
on the server in `device-tokens.json` beside the users file (`server/hublib/devices.py`); give a
script a read-only token all the same.

## How answers read

- **Times** are ISO 8601 with the server's offset: `"2026-11-15T16:04:00+11:00"`. A whole day is
  `"2026-11-15"`.
- **Ranges** are `from` and `to`, both days, both included, each from 1900-01-01 to 2100-12-31.
  Each endpoint says what it does without them. A habit day starts at xrnloop's day start hour (`dayStartHour`, 3 by default), so 01:30
  belongs to the day before. Everything else counts days on the server's clock.
- **Money** is whole cents, with the currency code beside it. `baseCents` and `…BaseCents` are in
  the wallet's base currency (`currency` on `/money`).
- **Every answer is an object**, so new fields can appear. A caller should ignore what it doesn't know.
- **Errors** are plain text: 400 for a bad parameter (`from must be a day, as 2026-11-15`), 401 with
  no or a wrong login, 404 for a path that isn't here, 429 after too many wrong logins.
- A source that isn't set up reads as empty, not as an error.

## Endpoints

### `GET /api/v1`

What's here. `sources` says how much each app holds and when its files last changed (`updated`);
`endpoints` lists every path below with a line about it and its parameters.

### `GET /api/v1/habits`

Every habit in xrnloop's order, archived ones included.

```json
{"today": "2026-11-15", "dayStartHour": 3, "habits": [
  {"id": "…", "name": "Gym", "question": "Did you go?", "description": "", "kind": "yesno",
   "frequency": {"times": 3, "days": 7}, "archived": false,
   "today": {"done": true, "mark": "yes"}, "streak": 4},
  {"id": "…", "name": "Water", "kind": "measurable", "target": {"value": 8, "unit": "glasses", "atMost": false},
   "today": {"done": false, "amount": 5.0}, "streak": 0, "…": "…"}]}
```

- `kind` is `yesno` or `measurable`. A measurable habit has a `target`; `atMost` means staying under
  it is the goal.
- `today` is null when nothing is entered yet.
- `streak` counts days in a row for daily habits (0 for the others). A skipped day is one of them,
  on a number habit as on a yes/no one, as xrnloop counts it, and today not done yet doesn't end it.

### `GET /api/v1/habits/entries?from=&to=&habit=`

Entries day by day; by default the last 30 habit days. `habit` is an id from `/habits`.

```json
{"from": "2026-10-17", "to": "2026-11-15", "entries": [
  {"habit": "…", "name": "Gym", "date": "2026-11-14", "done": true, "mark": "yes", "note": "legs"},
  {"habit": "…", "name": "Water", "date": "2026-11-14", "done": true, "amount": 9.0}]}
```

`mark` is `yes` (ticked), `auto` (filled in by xrnloop because the habit's frequency was already
met), `no` or `skip`. A day with no entry isn't listed. `note` appears only when there is one.

### `GET /api/v1/calendar?from=&to=`

Events in the range, each repeat worked out; by default today and the next 30 days, at most 400
days at once.

```json
{"from": "2026-11-15", "to": "2026-12-15", "ready": true,
 "calendars": [{"name": "Work", "color": "#1c6fd8"}],
 "events": [
  {"title": "Standup", "calendar": "Work", "allDay": false,
   "start": "2026-11-16T09:00:00+11:00", "end": "2026-11-16T09:15:00+11:00",
   "location": "Room 4", "description": "…"},
  {"title": "Holiday", "calendar": "Personal", "allDay": true, "start": "2026-11-20", "end": "2026-11-22"}]}
```

- An all-day event's `end` is the day after its last, as iCalendar writes it: the holiday above is
  the 20th and the 21st.
- `ready` is false for the first few seconds after the hub starts, while it reads the calendar; the
  list is empty until then.
- `location` and `description` are cut at 200 and 1,000 characters.

### `GET /api/v1/money`

The wallet's standing: accounts, people and holdings with their balances and values, net worth,
categories, budgets, repeating bills and savings plans.

```json
{"currency": "AUD", "monthStartsOn": 1,
 "netWorth": {"assetsCents": 2523600, "debtsCents": -17400, "netCents": 2506200,
              "byKind": {"accounts": 105000, "people": 1200, "shares": 114400, "crypto": 120000, "super": 2165600,
                         "property": 0, "vehicle": 0, "other": 0}},
 "accounts": [{"id": 1, "name": "Everyday", "kind": "savings", "currency": "AUD", "balanceCents": 120000,
               "balanceBaseCents": 120000, "inNetWorth": true, "archived": false, "note": ""}],
 "people": [{"id": 3018700800000, "name": "Sam", "currency": "AUD", "balanceCents": -2400, "balanceBaseCents": -2400,
             "inNetWorth": true, "archived": false, "note": ""}],
 "owed": {"toYouCents": 3600, "byYouCents": -2400},
 "holdings": [{"id": 3228364800001, "name": "Index fund", "kind": "shares", "symbol": "VAS.AX", "units": 11,
               "price": 104.0, "priceDay": "2026-11-19", "valuedOn": null, "currency": "AUD", "valueCents": 114400,
               "valueBaseCents": 114400, "costCents": 110100, "gainBaseCents": 4300, "inNetWorth": true,
               "archived": false, "note": ""}],
 "categories": [{"id": 11, "name": "Coffee", "type": "expense", "parent": "Food", "active": true}],
 "budgets": [{"category": null, "amountCents": 150000}, {"category": "Coffee", "amountCents": 3000}],
 "recurring": [{"type": "expense", "amountCents": 2000, "currency": "AUD", "category": "Rent", "account": "Everyday",
                "note": "", "starts": "2026-01-05", "repeats": {"kind": "MONTHLY", "value": 5, "every": 1},
                "times": null, "made": 3}],
 "savings": [{"id": 1, "name": "Trip", "targetCents": 200000, "currency": "AUD", "savedCents": 2500, "account": "Everyday", "note": ""}],
 "ledgers": [{"id": 1, "name": "Daily", "archived": false}, {"id": 2, "name": "2019", "archived": true}],
 "rates": {"VND": 0.00006}}
```

- Balances are worked out as the app does: the opening balance, every bill, transfers and their
  fees, and savings deposits, with amounts in another currency at the rate they were saved with. A
  deposit adds to its plan's account and, when it names the account it was paid from
  (`fromAccountId`, since xrnwal's round 2), comes out of that one, at today's rate where the
  currencies differ.
  Once an account's balance has been corrected in the app, it is the latest correction plus only
  the bills and deposits dated after it.
- **People** (xrnwal's copy version 4) are names, accounts of kind 2 that nobody signs in to, listed
  apart from `accounts`. A person's balance is what they owe you (above 0) or you owe them (below 0):
  their shares of bills you paid, less bills they paid for you, with transfers to and from them
  (settling up). `owed` adds up everyone not archived, in the base currency.
- **Holdings**: `kind` is `shares` (shares and funds), `crypto`, `super`, `property`, `vehicle` or
  `other`. Shares and crypto are priced: `units` is what the lots bought less what they sold up to
  today, at the latest price the wallet's server fetched for `symbol` on or before today (`price`,
  in `currency`, from `priceDay`); with no price yet the value is 0 and `priceDay` null. The others are
  valued: the latest value typed in on or before today (`valuedOn`), and `units` is null.
  `valueCents` is in `currency`, rounded to the cent (a half away from zero), and `valueBaseCents` at
  today's rate. `costCents` is what the lots cost, in the holding's own currency (null without lots),
  and `gainBaseCents` the value less that cost, both in the base currency.
- Net worth counts accounts, people and holdings marked to count, not archived. A credit account,
  or any below zero, is a debt. `byKind` splits it: the accounts you pay from, people, then each
  kind of holding, every kind always there.
- A budget with a null `category` is the whole month's. A month starts on `monthStartsOn`.
  `amountCents` is the amount set; what xrnwal's Rollover carries into a month isn't in it.
- `recurring.times` is null for a bill that repeats for ever; `made` is how many have been entered.
- `ledgers` are every ledger, each with `archived` (xrnwal's copy version 5; false in an older copy).
  An archived ledger is kept for the record: its repeating bills aren't in `recurring`, and its bills
  are left out of `/money/transactions` unless it is asked for, and out of search, Today, Review and
  the budget. Balances and net worth still count them, as the wallet does: a bill is money that
  moved, whatever its ledger.
- `rates` turn one unit of each currency into the base currency.

### `GET /api/v1/money/transactions?from=&to=&ledger=`

Every expense, income and transfer in the range, oldest first; by default the last 30 days. There's
no limit on the range: `from=2000-01-01` gets them all. `?id=` instead answers with one, whenever it
was and whatever its ledger, or with none.

Without `ledger`, an archived ledger's bills are left out. `ledger` is one ledger id from `/money`, or
several with commas between (`ledger=1,3`), and lists exactly those ledgers' bills, archived or not.

```json
{"from": "2026-10-17", "to": "2026-11-15", "currency": "AUD",
 "totals": {"expenseCents": 84250, "incomeCents": 500000},
 "transactions": [
  {"id": 2, "at": "2026-11-14T08:12:00+11:00", "type": "expense", "amountCents": 550, "currency": "AUD",
   "baseCents": 550, "ownBaseCents": 550, "category": "Coffee", "parentCategory": "Food", "account": "Card",
   "ledger": "Daily", "note": "flat white", "tags": ["work"], "inBudget": true, "repeating": false, "hasPhoto": false},
  {"id": 3384576000000, "type": "expense", "amountCents": 10000, "baseCents": 10000, "ownBaseCents": 10000,
   "category": "Groceries", "parts": [
    {"categoryId": 2, "category": "Groceries", "parentCategory": "Food", "amountCents": 7000, "ownBaseCents": 7000},
    {"categoryId": 3, "category": "Household", "parentCategory": null, "amountCents": 3000, "ownBaseCents": 3000}],
   "…": "…"},
  {"id": 3443097600000, "type": "expense", "amountCents": 9000, "baseCents": 9000, "ownBaseCents": 3000,
   "category": "Eating out", "shares": [
    {"personId": 3018700800000, "person": "Sam", "amountCents": 3000, "baseCents": 3000},
    {"personId": 3018700800001, "person": "Kim", "amountCents": 3000, "baseCents": 3000}], "…": "…"},
  {"id": 3, "type": "transfer", "account": "Everyday", "toAccount": "Dong", "feeCents": 300,
   "toAmountCents": 170000000, "…": "…"}]}
```

- `baseCents` is the whole bill in the base currency, at the rate it was saved with. `ownBaseCents`
  (expenses and incomes) is your own part of it: the bill less what people owe you for it (`shares`),
  converted once. A bill a person paid for you (its `account` is one of `people` on `/money`) is all
  yours, and you owe it to them.
- A split bill lists its `parts`, one per category: each part's amount in the bill's currency, and its
  share of your own part in the base currency, the cents left over from sharing out going to the
  parts with the largest remainders. `category` stays the bill's own, its largest part. A shared bill
  lists its `shares`, what each person owes you for it. Neither is there on a bill without them. The
  rule is xrnwal's (its `docs/cases/allocation.json`), the same on the phone and the laptop page.
- `totals` are in the base currency, transfers left out, and count only your own part of each bill,
  of the bills listed.
- `toAmountCents` is what landed in an account of another currency, in that account's currency.
- Photos stay on the server; `hasPhoto` says there is one.

### `GET /api/v1/inventory`

Everything in xrnhome, by room and category.

```json
{"items": [
  {"id": "…", "name": "Milk", "room": "food", "category": "Fridge", "quantity": 0, "unit": "bottle",
   "openedPercent": null, "expires": null, "useBy": null, "onShoppingList": true, "restocksItself": true, "note": "",
   "created": "2026-01-01T00:00:00.000Z", "updated": "2026-11-14T08:00:00.000Z", "hasPhoto": true,
   "history": [{"date": "2026-11-14T08:00:00.000Z", "action": "Used 1 bottle", "quantityBefore": 1, "quantityAfter": 0}]}]}
```

`expires` is the printed date. `useBy` is the day that counts, `YYYY-MM-DD`: the printed one, or the open
one's (the day it was opened and the days it keeps) when that comes first.

`onShoppingList` is the app's To buy: what was put on the list, and re-buy items that are low or
whose stock has expired, leaving out what was snoozed for this trip. `created`, `updated` and history dates are as the app
wrote them, in UTC.

### `GET /api/v1/cards`

xrnlrn's decks, by name, and what is left of today in each.

```json
{"day": "2026-12-11",
 "decks": [{"id": "…", "name": "Languages", "cards": 45, "new": 5, "learning": 1, "due": 14},
           {"id": "…", "name": "Languages::Japanese", "cards": 40, "new": 5, "learning": 1, "due": 12}]}
```

- A deck's figures have those of the decks under it, as in xrnlrn: add up only the topmost.
- `day` is the day they are of: xrnlrn's days start at its own day start (3 by default) in the
  owner's time zone. null with no decks.

### `GET /api/v1/cards/days?from=&to=`

What was answered day by day, oldest first. Without a range, the last 30 days.

```json
{"from": "2026-11-12", "to": "2026-12-11", "cards": 52,
 "days": [{"day": "2026-12-11", "answered": 31, "new": 10, "again": 4, "minutes": 10.1, "dueLeft": 0, "newLeft": 0, "done": true, "rounds": 2}]}
```

- `done` is true once something was answered and nothing is left, over the decks that count.
  `dueLeft` has the learning cards due before the day ends. A day on which nothing was due has
  `answered`, `dueLeft` and `newLeft` at 0, and `done` false.
- `cards` is how many there are in all, so a day with nothing due can be told from having no cards.
- `rounds` is how many practice rounds of a course were gone through: a minute, a stage, a week's race.
  They aren't in `answered`; a lesson's questions are.
- Cards answered offline count once the phone has synced, on the day they were answered.

### `GET /api/v1/songs`

The song-of-the-day list kept by the xrnins bot, oldest day first, and what's on hold.

```json
{"latestDay": 291, "genres": {"VPOP": 125, "USUK": 71},
 "songs": [{"id": 2, "day": -5, "title": "…", "artists": "…, …", "genre": "VPOP", "added": null},
           {"id": 300, "day": 291, "title": "…", "artists": "…", "genre": "JPOP", "added": "2026-11-16T21:04:11+11:00"}],
 "onHold": [{"id": 2, "title": "…", "artists": "", "note": "…", "added": null}]}
```

- `artists` is as the bot keeps it, several separated by commas.
- `added` is null for songs brought over from the Google Sheet, which kept no times.
- It's one person's list, so it's the server owner's (the first user in the users file); anyone
  else gets empty lists.

### `GET /api/v1/blocks`

xrnrule's blocks: what each one covers, whether it's open now, today's use, and what it waits for.

```json
{"day": "2026-11-15", "blocks": [
  {"id": "…", "name": "Social", "enabled": true, "mode": "allowance", "state": "open",
   "usedMs": 600000, "limitMs": 1800000, "opens": 2, "opensLimit": null, "until": null, "watching": false,
   "caps": [{"apps": [], "desktopApps": [], "sites": ["example.com"], "usedMs": 600000, "limitMs": 600000, "shut": true}],
   "apps": ["com.example.feed"], "sites": ["example.com"], "exceptSites": [], "desktopApps": [],
   "needs": [{"text": "Go to the gym", "habit": "…", "habitName": "Gym", "done": true}]}]}
```

- `mode` is `habit`, `allowance`, `schedule` or `lockdown`; `state` is `open`, `blocked` or `off`.
  `until` is when what holds it or opens it now ends: an unlock, a break, a lockdown, a forced
  break after time in a row, or bought minutes. For a block turned off until a time it is that time;
  `enabled` is true again once it has come.
- `watching` is true for a block that only counts what it would have stopped; its `state` is `off`.
- `usedMs` and `opens` are today's use of its limit, every device's together, or the most any one
  device used where each has its own; `limitMs` and `opensLimit` are null when it has none.
- `limitMs` is today's limit: the weekday's own if it has one, less what a limit that gets shorter
  each week has lost, and with half of what yesterday left where the block carries that over.
- `caps` are limits for some of a block's targets within it. A `shut` one's targets are blocked while
  the rest of an `open` block isn't.
- This is a reading, as the hub's Today page and xrnrule's own status page show it, by the engine's
  rules. The devices' own engine decides what's actually blocked; a wait before an app opens is
  only on the device.
- xrnrule's settings, the sentence that buys extra minutes among them, never leave the server.

### `GET /api/v1/blocks/events?from=&to=`

What the devices logged, oldest first; by default the last 7 days. xrnrule keeps 120.

```json
{"from": "2026-11-09", "to": "2026-11-15", "events": [
  {"at": "2026-11-14T21:03:00+11:00", "type": "blocked", "device": "phone-…", "name": "Feed", "target": "com.example.feed"},
  {"at": "2026-11-15T07:00:00+11:00", "type": "unlock", "device": "laptop-…", "blockId": "…", "block": "Games",
   "ms": 3600000, "start": "2026-11-15T07:00:00+11:00"}]}
```

`type` is `blocked` (something blocked was opened), `unlock`, `habit` (a habit done toward a block),
`break`, `bought` (minutes bought with the sentence), `would` (something a block that only watches
would have stopped) or `rule` (a block's rules were changed: `what` is `add`, `delete`, `off`, `on`,
`watch`, `lock`, `unlock`, `ease` or `edit`, and `ms` how long it's off or locked for). `block` is
null for a block that has since been deleted; a `rule` event's `name` still has what it was called.
A kind the hub doesn't know yet is left out.

### `GET /api/v1/screen-time?from=&to=&device=`

Time per app and site, a day at a time, on each device that counts it (the laptop and the phone,
each its own row); by default the last 7 days. xrnrule keeps 120.

```json
{"from": "2026-11-09", "to": "2026-11-15", "days": [
  {"day": "2026-11-15", "device": "laptop", "totalMs": 7200000,
   "apps": [{"id": "zen", "name": "Zen Browser", "ms": 5400000}, {"id": "steam", "name": "Steam", "ms": 1800000}],
   "sites": [{"host": "example.org", "ms": 2400000}]},
  {"day": "2026-11-15", "device": "phone", "totalMs": 3600000,
   "apps": [{"id": "com.example.reader", "name": "Reader", "ms": 3600000}],
   "sites": [{"host": "example.org", "ms": 600000}]}]}
```

- `day` is the device's own date. `totalMs` is the apps' time: a site's time is part of its
  browser's, so the sites don't add to it. The devices' rows aren't added up: a day's total over
  both is the sum of its rows.
- Apps and sites come most first. An app's `id` is the laptop's app id or the phone's package, and
  its `name` the one that device gave, or the id when it gave none.
- Not counted: on the laptop, a locked or sleeping laptop, three minutes and more without input;
  on the phone, the screen off (an app's time is Android's own count); on both, block pages and
  private windows as sites (xrnrule's `docs/laptop-screen-time.md`).
- `device` keeps one device's days (`laptop` or `phone`).

### `GET /api/v1/events?from=&to=&app=`

What apps reported to the hub with `POST /api/events`, oldest first; by default the last 7 days.
Today that's xrnmail's counts: how many messages are waiting, and when the next batch lands.

```json
{"from": "2026-11-09", "to": "2026-11-15", "events": [
  {"at": "2026-11-15T09:00:00+11:00", "app": "xrnmail", "kind": "state.held", "title": "", "value": 4,
   "detail": {"held": 4, "nextBatch": 1763200800000}}]}
```

At most 2,000 events come back at once; ask for a shorter range to see the rest.

### `GET /api/v1/search?q=&source=&limit=`

Everything the hub can find by its words: the calendar, money, the home inventory, habits, xrnmark's
bookmarks and open tabs, xrnimg's albums, places and days, and the owner's songs. Best first, each with
what to open.

```json
{"q": "dent", "ready": true,
 "groups": [{"source": "calendar", "count": 3, "results": [
   {"source": "calendar", "kind": "event", "id": "personal/ab12", "title": "Dentist",
    "sub": "Wed 16 Dec 09:00 · Personal", "figure": null, "when": "2026-12-16T09:00:00+11:00",
    "score": 950, "marks": [[0, 4]],
    "open": {"app": "xrncal", "verb": "event", "uid": "ab12", "at": "2026-12-16T09:00:00+11:00"}}]}],
 "top": ["calendar:personal/ab12", "money:bill/3"],
 "jump": [{"app": "xrnimg", "verb": "search", "q": "dent"}], "took": 18}
```

- `q` is percent-encoded, spaces as `%20`. Its first 200 characters and 20 words count. Every word must
  match the start of a word in the thing, accents and case aside ("da lat" finds "Đà Lạt"); one letter
  matches titles only. Empty, or over 1,000 characters, is a 400.
- "today", "yesterday", "13 June", "June 2025", "2025", "2025-06" and "2025-06-13" find what is on those
  days, "12.50" and "$12.50" a bill of that amount. Without the currency sign they find the same words in
  text too: "japan 2025" is an album's title, and "june 2025" what happened then.
- A group is one source: `calendar`, `money`, `home`, `habits`, `bookmarks`, `tabs`, `photos`, `songs`.
  `count` is all that match, `results` the best 5. With `source=` it's that one alone, up to 50, and
  `limit=` takes fewer. The group with the best result comes first.
- `top` names the best 4 of all the results shown, at most 2 from one source, as `source:id`.
- `id` is a result's own within its source. `kind` is `event`; `bill`, `account`, `plan` or `repeat` (a
  repeating bill); `item`; `habit`; `bookmark`; `tab`; `album`, `place` or `day`; `song` or `hold`.
- `marks` are the spans of `title` that matched, [start, end) in UTF-16 units, as JavaScript and Kotlin
  count. `sub` and `figure` are ready to show. `when` is null for a thing without a time; a repeating
  event is one result, at its next time.
- `open` says what to open, never how: an app, a verb and ids (`xrncal` event `uid` `at`, or day `at`;
  `xrnwal` bill, account or plan `id`; `xrnhome` item `id`; `xrnloop` habit `id`; `xrnimg` album `id`,
  place `id` and `name`, day `day`, or search `q`; `xrnins` song `id`, or page). A bookmark's or a tab's is
  `{"app": "web", "verb": "open", "url"}`, always http or https. Null is a thing that can't be opened: an
  address of another kind, an id that isn't one.
- `jump` are the apps whose own search may find more, with the query.
- `ready` is false while something is still being read, as for a moment after the hub starts; what's
  there is answered with. A change to a file is found at the next search, the calendar's within a minute
  or two.
- What's searched for is never in the server's log, nor kept.

## Health

Steps, distance, active energy, heart rate, sleep, weight, SpO2 and stress. xrnfit sends them from
the phone: the watch's,
which it fetches from the watch itself (before 2026-11-16 Gadgetbridge did), the phone's own step
counter's (source `phone`), and the scale's weighings. The history importer sends what the old apps
held. The hub keeps them for good, since
there's no other copy (see "Sending health records" below).

- **One source a day.** Sources can overlap (the watch through xrnfit and through Gadgetbridge on
  the day xrnfit took over; the watch and an old app's export), so for each day and kind (steps,
  distance, active energy, heart rate, resting heart rate, sleep, SpO2, stress) one source counts: the first of `xrnfit-watch`,
  `gadgetbridge`, `xrnfit-scale`, `import-mifitness`, `import-renpho`, `import-googlefit`, `phone` that has
  something that day, then any other by name. Weighings don't add up, so every source's are listed.
- **The higher of the watch and the phone.** The watch isn't worn every day, and where both count
  they never agree. On a day whose first source is the watch (`xrnfit-watch`, `gadgetbridge`) or the
  phone, steps, distance and active energy are counted a quarter hour at a time from midnight, each
  quarter hour taking whichever of the two has more in it (since 2026-12-01; from 2026-12-01's
  morning until then, the watch's wherever it had anything). So the phone fills the hours and days
  the watch was off, and a worn hour reads the higher count. A record across a quarter hour's edge is
  shared out by time. The phone's counter under its older
  names (`com.android.healthconnect.phone…`, before 2026-11-27) is `phone`, and a record sent under
  two names counts once.
- **Never less than the watch says.** The watch lists a day's activity only after midnight (or when
  it restarts), so until then the day's records are the phone's alone. xrnfit reads the watch's own
  count of the day's steps so far every few minutes and sends it (`POST /api/health/live`, below), and
  a day's `steps` is the higher of its records' total and that count: never the two added up, since
  they count the same walking. The count has no time of day, so the buckets of `/steps` don't have
  it. Once the watch's activity is in, its records hold those steps.
- **Days** are on the server's clock. A reading belongs to the day it starts on, and a sleep to the
  day it ends on: Monday night's sleep is Tuesday's.
- **Asleep** is every stage but `awake`: `light`, `deep`, `rem`, and `asleep` (a source that doesn't
  say which). A sleep without stages counts whole as `asleep`. Time between stages isn't counted.

### `GET /api/v1/health`

Today at a glance.

```json
{"today": "2026-11-15", "steps": 4321, "distance": 3180, "activeEnergy": 164,
 "sleep": {"day": "2026-11-15", "start": "2026-11-14T23:10:00+11:00", "end": "2026-11-15T06:40:00+11:00",
           "minutes": 412, "source": "gadgetbridge", "stages": [{"start": "…", "end": "…", "stage": "light"}]},
 "heartRate": {"latest": {"at": "2026-11-15T16:02:00+11:00", "bpm": 72}, "resting": 56},
 "weight": {"at": "2026-11-15T07:05:00+11:00", "kg": 72.35, "impedance": 512},
 "spo2": {"at": "2026-11-15T04:12:00+11:00", "percent": 96},
 "stress": {"at": "2026-11-15T15:55:00+11:00", "level": 31},
 "held": {"steps": 2911, "heartRate": 86400, "sleep": 120, "weight": 40, "spo2": 3100, "stress": 2400,
          "distance": 2600, "activeEnergy": 2600, "first": "2026-06-12", "last": "2026-11-15"},
 "goals": {"steps": 10000}}
```

- `steps` is null before anything has come in today, and so are `distance` (metres) and
  `activeEnergy` (kcal burnt moving, resting metabolism left out). All three are today's totals;
  `steps` is never less than the watch's own count of today so far.
- `sleep` is last night's: the longest that ends today, or yesterday's until today's lands. Null if neither.
- `heartRate.latest` is the newest sample from any source. `resting` is the newest day's resting rate.
- `weight` is the newest weighing. `impedance` is there when the scale measured one.
- `spo2` and `stress` are the newest sample from any source: blood oxygen in percent, and the watch's
  stress score from 1 to 100. Null until one has come in.
- `held` counts rows (each heart-rate, SpO2 or stress sample is one, and so is each steps, distance
  or active-energy record), and gives the first and last day with anything.
- `goals` holds the goals xrnfit keeps on the phone and sends with `POST /api/health/goals
  {"steps": N}` (the same logins as sending health records; a whole number from 1,000 to 100,000).
  Empty until it has sent one. The laptop's bar colours today's steps by it, as the phone does.

### `GET /api/v1/health/days?from=&to=`

Day by day, every day in the range, empty ones too; by default the last 30, at most 400 at once.

```json
{"from": "2026-11-14", "to": "2026-11-15", "days": [
  {"date": "2026-11-14", "steps": 8123,
   "sleep": {"minutes": 412, "deep": 80, "light": 250, "rem": 60, "awake": 22, "asleep": 0,
             "start": "2026-11-13T23:10:00+11:00", "end": "2026-11-14T06:54:00+11:00"},
   "heartRate": {"min": 48, "avg": 71, "max": 152, "resting": 56}, "weightKg": 72.3,
   "spo2": {"min": 92, "avg": 96, "max": 99}, "stress": {"min": 8, "avg": 31, "max": 77},
   "distance": 6040, "activeEnergy": 312},
  {"date": "2026-11-15", "steps": null, "sleep": null, "heartRate": null, "weightKg": null, "spo2": null, "stress": null,
   "distance": null, "activeEnergy": null}]}
```

- Sleep minutes are whole minutes per stage, and `minutes` is the time asleep. A nap and the night
  from the same source add up, and `start`/`end` are the night's, the longest of them
  (`/api/v1/health/sleep` has each on its own).
- `heartRate` has the day's samples and its resting rate. Either may be null when only the other came in.
- `weightKg` is the day's last weighing.
- `spo2` and `stress` are the lowest, mean and highest of the day's samples, whole numbers, or null
  when none came that day.
- `steps` is never less than the watch's own count of the day (above); the count alone makes a day's
  `steps` when no records came.
- `distance` (metres) and `activeEnergy` (kcal) are the day's totals, whole numbers, counted as
  steps are; null when none came.

### `GET /api/v1/health/heart-rate?from=&to=`

Every sample, oldest first; by default today, at most 7 days at once (a sample a minute is 10,000 a week).

```json
{"from": "2026-11-15", "to": "2026-11-15", "samples": [{"at": "2026-11-15T00:00:00+11:00", "bpm": 58}]}
```

### `GET /api/v1/health/spo2?from=&to=` and `GET /api/v1/health/stress?from=&to=`

The same as heart rate: every sample from the source that counts each day, oldest first; by default
today, at most 7 days at once.

```json
{"from": "2026-11-15", "to": "2026-11-15", "samples": [{"at": "2026-11-15T04:12:00+11:00", "percent": 96}]}
{"from": "2026-11-15", "to": "2026-11-15", "samples": [{"at": "2026-11-15T15:55:00+11:00", "level": 31}]}
```

### `GET /api/v1/health/steps?from=&to=&every=`

Steps summed in buckets of `every` minutes (1 to 1440, default 60), counted from each day's local
midnight, oldest first; by default today. A day's steps are counted as in `/days`: each quarter hour
has the steps of whichever of the watch and the phone counted more in it.

```json
{"from": "2026-11-15", "to": "2026-11-15", "every": 30,
 "buckets": [[1794697200000, 412], [1794699000000, 1306]]}
```

- Each bucket is `[start in epoch ms, steps]`, kept as numbers because a day by the minute is 1,440
  of them. Buckets with no steps are left out.
- A record longer than a minute (an old export's hour) is shared out over the buckets it covers by
  how much of it falls in each. A day's buckets add up to its `steps` in `/days`, except while the
  watch's own count of the day is more than its records: the rest has no time of day to go in.
- At most 10,000 buckets at once (days × buckets a day): a week by the minute, or 56 days by the
  half hour, fits.

### `GET /api/v1/health/sleep?from=&to=`

Each sleep with its stages, oldest first; by default the last 30 days.

```json
{"from": "2026-10-17", "to": "2026-11-15", "sessions": [
  {"day": "2026-11-15", "start": "2026-11-14T23:10:00+11:00", "end": "2026-11-15T06:40:00+11:00", "minutes": 412,
   "source": "gadgetbridge", "stages": [{"start": "2026-11-14T23:10:00+11:00", "end": "2026-11-14T23:55:00+11:00", "stage": "light"}]}]}
```

`stages` is empty when the source didn't say.

### `GET /api/v1/health/weight?from=&to=`

Every weighing, every source's, oldest first; by default the last 365 days, with no limit:
`from=2000-01-01` gets them all.

```json
{"from": "2025-11-16", "to": "2026-11-15", "weighings": [
  {"at": "2026-11-15T07:05:00+11:00", "kg": 72.35, "impedance": 512, "source": "xrnfit-scale", "id": "scale-1763150700000"},
  {"at": "2026-06-20T07:30:00+10:00", "kg": 74.1, "source": "import-renpho", "id": "r-2026-06-20-0730",
   "body": {"fat": 21.4, "musclePercent": 74.5, "waterPercent": 55.1, "visceral": 9, "bmr": 1712, "metabolicAge": 34}}]}
```

`body` is there when the weighing came with a scale app's own body-composition figures (Renpho's
export has them). It's kept as that app worked it out; xrnfit works out its own from `impedance`.
`id` is the record's id under its `source`: with the sync login (not a read-only token),
`POST /xrnhub/api/health/delete {"source", "id"}` (or `{"source", "kind", "at": <epoch ms>}`) deletes
it, as xrnfit does for a guest's weighing; it answers `{"deleted": 1}`, or 0 if it was gone.

### Sending health records

Not part of the read-only API, and a read-only token can't do it: `POST /api/health` takes the
sync password, a device token made for `xrnhub`, or the page's sign-in cookie, as `/api/events` does.

```json
{"source": "gadgetbridge",
 "upsert": [
   {"id": "r1", "kind": "steps", "start": 1794700000000, "end": 1794700060000, "value": 42},
   {"id": "r2", "kind": "heart_rate", "samples": [[1794700000000, 71], [1794700060000, 74]]},
   {"id": "r3", "kind": "resting_heart_rate", "start": 1794700000000, "value": 56},
   {"id": "r4", "kind": "sleep", "start": 1794650000000, "end": 1794680000000,
    "stages": [[1794650000000, 1794655000000, "light"], [1794655000000, 1794660000000, "deep"]]},
   {"id": "r5", "kind": "weight", "start": 1794700000000, "value": 72.35, "impedance": 512},
   {"id": "r6", "kind": "spo2", "samples": [[1794690000000, 96], [1794693600000, 94]]},
   {"id": "r7", "kind": "stress", "samples": [[1794700000000, 31], [1794700300000, 44]]},
   {"id": "r8", "kind": "distance", "start": 1794700000000, "end": 1794700060000, "value": 38.5},
   {"id": "r10", "kind": "active_energy", "start": 1794700000000, "end": 1794700060000, "value": 2.4}],
 "delete": ["r9"]}
```

- A record is replaced whole by its `(source, id)`, so sending it again changes nothing, and a
  delete takes all of it. Upserts land before deletes, so an id in both ends up gone.
- `source` matches `[a-z][a-z0-9.-]{0,59}`, and `id` matches `[A-Za-z0-9._:-]{1,100}`. Times are
  whole epoch milliseconds from 2000 to a day from now.
- `distance` (metres) and `active_energy` (kcal burnt moving, resting metabolism left out) are
  shaped like `steps`: an amount over `start`..`end`, which add up over a day.
- `spo2` and `stress` are shaped like `heart_rate`: a run of `[epoch ms, value]` samples, kept a row
  each. An SpO2 sample is blood oxygen in percent; a stress sample is the watch's score.
- Plausible values only: at most 100,000 steps, 200,000 m or 10,000 kcal in a record of at most a
  day, 20–250 bpm (resting
  20–200), 2–300 kg, an impedance of 0–5,000 Ω, SpO2 of 50–100 %, stress of 1–100 (the watch's 0
  means it didn't measure, so leave those out), and a sleep of at most a day whose stages lie inside it.
- A weighing may carry `body`, the scale app's own figures, each within its range:
  - `fat` 1–75 (%), `fatKg`, `fatFreeKg`, `muscleKg`, `skeletalKg` 0–300 (kg);
  - `musclePercent`, `skeletalPercent`, `bonePercent`, `proteinPercent`, `waterPercent`,
    `subcutaneousPercent` 0–100 (%);
  - `boneKg` 0–20, `visceral` 0–60 (rating), `bmr` 300–10,000 (kcal), `metabolicAge` 5–120, `bmi` 5–100.

  Any other name refuses the batch.
- At most 1,000 records and 1,000 deletes in a request, 2,000 samples in a heart-rate, SpO2 or stress
  record, 200 stages in a sleep, and 256 KB in all.
- One bad record refuses the batch with a 400 that says why, and nothing lands. The answer is
  `{"upserted": 5, "deleted": 1}`, counting records; a delete of an id that isn't there counts 0.

### The watch's count so far

`POST /api/health/live` takes the same logins as `POST /api/health`, not a read-only token. xrnfit
sends the watch's own count of a day's steps so far, read off the watch every few minutes:

```json
{"day": "2026-11-15", "steps": 6120, "at": 1794700000000}
```

- `day` is a day as `2026-11-15`, at most 2 days either side of the server's today. `steps` is a
  whole number from 0 to 100,000, and `at` (when the watch said it) whole epoch milliseconds from
  2000 to a day from now. Anything else is a 400 that says why, and keeps nothing.
- The hub keeps the highest count sent for each day, with its `at`: a count only grows through a
  day, so a lower one, sent late or again, changes nothing. Counts of days more than 14 days ago go
  when a new one comes in; the watch's activity has long since come in for them.
- The answer is `{"ok": true, "steps": 6120}`, the day's count now kept.
- It isn't a health record: it isn't in `held` or the export, and it raises only a day's `steps`
  (see "Never less than the watch says" above).

### Exporting health

Not part of `/api/v1` either: the whole history goes to the server's owner alone. On the server,
`python xrnhub.py health export [--from D] [--to D] [--format csv|json] [--out FILE] [--user U]
--data D --users U` writes it to a file (mode 600; `--out -` prints it), and the Data page's Health
export downloads the same from `GET /api/server/health-export?format=&from=&to=`, which takes the
owner's sign-in and no token. `from` and `to` are days, either left out for all of it.

- JSON: `{"exported", "from", "to", "records": [...]}`, each record as `POST /api/health` takes it,
  with its `source`; a sleep adds `minutes`, which a post ignores. Posting the records back, a source
  at a time and 1,000 to a request, gives the same rows. A range cuts a run of samples at its edge.
- CSV: `source,id,kind,day,start,end,value,detail`, a line a row (a sample is a row); `start` and
  `end` are local times to the millisecond with their offset, and `detail` is a sleep's stages or a
  weighing's impedance and `body` as JSON.

### xrnfit on the Server page

Not part of the read-only API either: the monitor's `GET /api/server/now`, which only the first
account in the users file can read and a token can't, carries `health`, which the Overview and
Services pages draw as xrnfit's row, since xrnfit has no service to list among `services`.

```json
"health": {"lastIn": 1794904178, "late": false, "week": 4870, "day": "2026-11-17",
           "steps": 7342, "sleep": {"day": "2026-11-17", "minutes": 412, "start": 1794828960000, "end": 1794856980000},
           "resting": {"day": "2026-11-17", "bpm": 61},
           "weight": {"at": 1794859800000, "kg": 78.4, "change": -0.3, "since": 1794341400000},
           "spo2": {"at": 1794857400000, "percent": 97}, "stress": {"at": 1794902400000, "level": 31}}
```

- `lastIn` is when xrnfit last sent anything, in epoch seconds, as `/api/apps` has it: the newest
  health record or event. Null if nothing ever came. `late` is true once that's over six hours ago.
- `week` is how many readings came in over the last seven days, as the Apps page counts them, from
  the inventory's sweep every 10 minutes; null before its first.
- The rest is the Today page's health tiles for the habit day `day`, with the newest SpO2 and stress
  sample from any day. Times inside are epoch milliseconds, and each figure is null until one is in.
- It's kept for a minute, and a batch to `/api/health` drops it.

### xrnfit's, xrntool's, xrnwea's and xrnpi's releases

Not part of the read-only API either: the apps update themselves from the hub, as the hub's phone
app updates the keyboard. xrntool's and xrnwea's are the same at `/api/xrntool/update` and
`/api/xrnwea/update`, from `<data>/update/<app>/`, and xrnpi's at `/api/xrnpi/update`, which the hub's phone app
installs for it. xrnfit's `scripts/release.py` puts the APK and an `app.json` naming it in the hub's
`<data>/update/xrnfit/`, and the phone reads them with the login it sends health with (the sync
password, a device token made for `xrnhub`, or the sign-in cookie); a read-only token can't.

- `GET /api/xrnfit/update` answers the newest release, or 404 when there's none:

  ```json
  {"versionCode": 27, "versionName": "1.3.0", "apk": "xrnfit-27.apk", "size": 9437184,
   "sha256": "<64 hex>"}
  ```

- `GET /api/xrnfit/update/<apk>` is that APK. `Range: bytes=N-`, with `If-Range: <ETag>`, gets the
  rest of a download that broke off (206). Only a plain file name in that folder is served.

## Exchange rates

### `GET /api/v1/rates`

The newest day's rates, which xrnwal's server fetches once a day and keeps for every user. xrntool's
converter reads them. `usd` is how much of each currency one US dollar buys; `day` is the day they
are of (UTC), and `day` and `source` are null and `usd` empty before the first.

```json
{"day": "2026-12-19", "source": "made-up", "usd": {"USD": 1.0, "AUD": 1.5, "VND": 25000}}
```

## Weather

The weather at the places each user keeps (`server/hublib/weather.py`). A place is a town or suburb from
the place search, never a device's position: nothing here asks where anyone is. Two sources, both of
which see the server's address and the place's coordinates or state, and no login or name:

- **Open-Meteo** (open-meteo.com: free for non-commercial use, no key): five models' forecasts, which
  `wx_blend.py` makes one of, the air quality, the waves and the sea's temperature, the days' highs and lows
  since 2014 (once a year for each place, kept in `weather.sqlite`), and the place search.
- **The Bureau of Meteorology's public files** (free for personal use, not to be passed on; whatever shows
  them says "© Bureau of Meteorology"), for a place in Australia: its own forecast for the days it has
  one, the nearest station's reading for now, the warnings in force, and the radar.

The server reads them on its own, each when it is old (the models, air and the Bureau's forecast after an
hour, the sea too, stations after 20 minutes, warnings after 10). One that can't be reached leaves its last answer
standing for a while (`STALE_S`), then its part is left out or null.

### `GET /api/v1/weather`

The watch's place, which xrnfit picks and passes on to the watch.

```json
{"place": {"name": "Testville", "lat": 10.12, "lon": 20.46},
 "fetched": "2027-01-15T19:00:00+11:00", "timezone": "Etc/GMT-11", "source": "Open-Meteo",
 "now": {"at": "2027-01-15T19:00:00+11:00", "temp": 24.6, "feels": 26.1, "code": 2, "day": true,
         "humidity": 61, "windKmh": 14.4, "windDir": 135, "uv": 7.9, "pressureHpa": 1012.3},
 "hours": [{"at": "2027-01-15T19:00:00+11:00", "temp": 24.1, "code": 3, "rain": 10, "windKmh": 9.5, "windDir": 200}],
 "days": [{"day": "2027-01-15", "max": 28.5, "min": 17.2, "code": 80, "rain": 55, "uv": 9.1,
           "sunrise": "2027-01-15T05:01:00+11:00", "sunset": "2027-01-15T20:00:00+11:00"}]}
```

- `{"place": null}` before a place is picked, with nothing fetched.
- `now` is null, and `hours` and `days` empty, when there's no forecast to give. Any figure no source
  gives is null.
- `hours` is 24 hours from this one, `days` 7 days from today, in the place's own time.
- `code` is a WMO weather code (0 clear, 1–3 cloud, 45/48 fog, 51–57 drizzle, 61–67 rain, 71–77 snow,
  80–82 showers, 85/86 snow showers, 95–99 thunderstorms). `rain` is the chance of rain in percent,
  `windDir` degrees the wind comes from.

### `GET /api/v1/forecast`

Every place kept, the main one first, as xrnwea shows them:
`{"version", "watch", "places", "settings", "notices"}`. `version` is the list's, for writing it;
`watch` the id of the watch's place. Each place:

- `id` ("lat,lon"), `name`, `lat`, `lon`, `area`, `country`, `timezone`, `fetched`, `sources`.
- `now`: as above, with `dew`, `gustKmh`, `cloud`, and `station`, the name of the station that measured it
  (null: worked out from the hours), and `mmSince9`, the rain in that station's gauge since nine in the morning.
- `hours`: 48, each also with `feels`, `mm`, `gustKmh`, `uv`, `humidity`, `dew`, `cloud`, `pressureHpa` and `day`
  (whether the sun is up).
- `days`: 14, each also with `gustKmh`; `highs` and `lows`, the least and most any model gives; `mm`, the
  blend's rain, and `mmRange`, from least to most; `words`, the Bureau's own; and `official`, whether the day
  is the Bureau's (then `mmRange` is its range and `mm` null when it gives one). `usual` is the high and low the date
  usually has, `[26.1, 19.4]`, over the years since 2014; null until it has been read.
- `air`: `aqi` (the US scale), `pm25`, `pm10`. `radar`: the nearest one within 200 km, or null.
- `sea`: at this hour, `waveM` (metres), `waveDir` (degrees they come from), `waveS` (seconds between them) and
  `temp`. Null where there's no sea near.
- `warnings`: those in force for the place's district, each `id`, `event`, `headline`, `text`, `severity`,
  `sent`, `until`.
- `official`: null outside Australia, else the Bureau's `name` for the place, the `station`, and whether its
  `forecast` and `warnings` could be read. `"warnings": false` means nobody knows, not that there are none.

The answer carries an `ETag`, the SHA-256 of its body as text, quoted. Sent back as `If-None-Match` it gets a 304 with
no body while nothing has changed.

`notices` are those to show now, each `id` (show it once), `kind` (`warning`, `rain`, `tomorrow`), `at` (ms),
`title` and `text`. `settings` says which are wanted: `warnings` and `change` true or false, `rain` and
`tomorrow` a time of day or null.

### `GET /api/v1/forecast/detail?place=`

One place kept, by its `id`, with what is too much to send for all of them each time: `{"id", "timezone",
"fetched", "hours", "air", "sea", "models"}`. An `id` that isn't kept is a 400.

- `hours`: columns, each a list with a figure for every hour from this one to the fortnight's last:
  `{"from": "2027-01-15T19:00:00+11:00", "temp": [24.1, …], "rain": [10, …], …}`, the names as in
  `/api/v1/forecast`. Null when there's no forecast to give.
- `air`: the same for up to 5 days: `aqi`, and what it's made of (`pm25`, `pm10`, `no2`, `o3`, `so2`, `co`),
  all on the US index's scale. Null when it can't be read.
- `sea`: the same for up to 7 days, its four fields. Null where there's none.
- `models`: what each says by itself, `{"id", "name", "temp", "mm", "windKmh"}`, columns that begin with
  `hours` and are null past a model's end.

### `PUT /api/weather/places`

`{"places": [{"name", "lat", "lon", "area", "country"}], "notices": {…}}` with `If-Match: "<version>"` writes
the whole list, at most 12; `notices` may hold only what changes, or be left out. It answers the list as
kept, 412 when it has changed since (read it again), or 428 without `If-Match`. When the watch's place is
taken off the list, the first takes its turn. The same logins as `POST /api/health`.

### `GET /api/v1/weather/scores`

How near each source came over the last 30 days: `{"names": {source: name}, "places": [{"id", "name",
"station", "days", "sources": {source: {"1": {"high", "low", "wet", "days"}}}}]}`, for 1, 3, 5 and 7 days
ahead. `high` and `low` are the average error in degrees at the nearest station, `wet` the percentage of
days rightly called wet or dry. Each evening's word is kept as it stood. Nothing for places abroad,
where no station is read.

### `GET /api/v1/radar?lat=&lon=&km=`

The last hour of the nearest radar, `km` (64, 128 or 256) from its middle to each side: `{"id", "name",
"lat", "lon", "km", "layers": [name], "towns": [[name, lat, lon]], "frames": [{"at", "picture"}]}`, oldest
first. `frames` is null when
it can't be read, and `id` null when no radar is near. Each name is a 512 × 512 PNG at
`/api/v1/radar/<name>`: the frames go on top of the layers.

### `GET /api/v1/weather/places?q=`

Places named like `q` (2 to 60 characters), at most 8, from Open-Meteo's place search:
`{"places": [{"name": "Testville", "area": "North", "country": "Nowhere", "lat": 10.12, "lon": 20.46}]}`,
or `{"places": null}` when it can't be reached. Coordinates are rounded to two places, about a
kilometre. The words searched for are never in the log.

### `POST /api/weather/place`

`{"name", "lat", "lon"}`, one of the places above, makes it the watch's place and adds it to the list;
`{"name": null}` leaves the watch without one. It answers `{"place": …}` with the place now kept (or null).
It takes the same logins as `POST /api/health` (the password, the sign-in cookie or a device login), not a
read-only token.

## Not built yet

- Mail: what xrnmail would copy to the server, and so what this could serve, is still to be decided.
- Writing anything through the API. Ticks still go through xrnloop's own API, as the hub's page
  does, and health comes in through `POST /api/health`, not `/api/v1`.
