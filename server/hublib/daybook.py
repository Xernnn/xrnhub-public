"""What a day looks like across every app: today's page, one day in full, and the table the long
view reads.

Days are habit days, as in xrnloop and xrnrule: 01:30 still belongs to the day before when the
day starts at 03:00. Everything takes `now` as an argument (a naive local datetime), so the tests
can stand on any day.
"""
import calendar
import math
import re
from datetime import date, datetime, timedelta

from . import health
from .allocation import Allocator
from .sources import days_between, parse_day

# xrnloop's entry values, the same as xrnrule's HabitEntry.
NO, YES_AUTO, YES_MANUAL, SKIP = 0, 1, 2, 3
EXPENSE, INCOME = 0, 1
EXPIRY_DAYS = 7
MAX_OPEN_DAYS = 365  # the most days the app lets an open one keep
HISTORY_DAYS = 400
RECENT_DAYS = 14  # the strip above the habits: far enough back to catch up on a lapse
COUNTDOWN_WORDS = ("deadline", "birthday", "payment", "exam")  # calendars worth counting down to
COUNTDOWN_DAYS = 90
COUNTDOWN_SHOW = 5
TICKS_TO = "/xrnloop/api/changes"  # where the page sends a tick: xrnloop's own API, on this origin


def number(value, fallback=0):
    """[value] if it is a number, else [fallback]. The other apps' files are read as they come: a
    string where a number belongs (a bad import, a changed field) shows less, it never fails a page."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else fallback


def habit_day(now, start_hour):
    return (now - timedelta(hours=start_hour)).date()


def ms_of(moment):
    return int(moment.timestamp() * 1000)


def habit_done(habit, value):
    """Whether an entry meets the habit: a tick, or an amount (thousandths) past its target."""
    if value is None or value < 0:
        return False
    if habit["type"] == 1:
        amount, target = value / 1000, number(habit["targetValue"])
        return amount <= target if habit["targetType"] == 1 else amount >= target
    return value in (YES_AUTO, YES_MANUAL)


def is_daily(habit):
    return habit["freqNum"] >= habit["freqDen"]


def habit_state(habit, value):
    """A day's mark on a habit. Not daily, it counts only when done; skipped, it doesn't count at
    all: neither lowers the score. A skip is the entry 3 for every kind of habit, never an amount:
    as 0.003 it sat under any at-most limit (done) and short of any at-least target (missed)."""
    skipped = streak_skip(value)
    done = habit_done(habit, value) and not skipped
    return {"done": done, "skipped": skipped, "counts": (done or is_daily(habit)) and not skipped}


def streak_skip(value):
    """Whether a day's entry is a skip as a streak reads it, whatever the habit's kind. Loop keeps a
    skip as the entry 3, which a number habit reads as 0.003 of its amount: short of any "at least"
    target, under any "at most" limit. Loop 2.3.2 (upstream 2ecabbb) lets it through a number habit's
    streak too, as xrnloop does on the phone and the web, so it is looked at before the amount."""
    return value == SKIP


def habit_streak(habit, per_day, day):
    """Days in a row up to [day], done or skipped, for any kind of habit: a skip is a day of the run,
    as xrnloop's streaks (on the phone and the web) and xrnrule's count it. A day not entered yet is
    still open, so it doesn't end the run behind it."""
    if not is_daily(habit):
        return 0
    run = 0
    when = day
    value = per_day.get(when.isoformat())
    if not (streak_skip(value) or habit_done(habit, value)):
        when -= timedelta(days=1)
    while True:
        value = per_day.get(when.isoformat())
        if not (streak_skip(value) or habit_done(habit, value)):
            return run
        run += 1
        when -= timedelta(days=1)


def habit_rows(src, habits, entries, day):
    """The list for a day, with what the page needs to write a tick back through xrnloop."""
    key = day.isoformat()
    rows = []
    for h in habits:
        if h["archived"]:
            continue
        per_day = entries.get(h["id"], {})
        value = per_day.get(key)
        rows.append({
            **habit_state(h, value),
            "id": h["id"],
            "name": h["name"],
            "color": h["color"],
            "type": h["type"],
            "targetType": h["targetType"],
            "targetValue": h["targetValue"],
            "unit": h["unit"],
            "daily": is_daily(h),
            "value": value,
            "notes": src.entry_notes.get((h["id"], key), ""),
            "mtime": src.entry_times.get((h["id"], key), 0),
            # The rule xrnloop's server wrote this day with ("weight", "calendar", ...), or None
            # when it was entered by hand: the page marks it, so a wrong one stands out.
            "auto": src.entry_auto.get((h["id"], key)),
            "streak": habit_streak(h, per_day, day),
        })
    return rows


def recent_days(habits, entries, today, count=RECENT_DAYS):
    """One small summary a day, oldest first, for the strip."""
    active = [h for h in habits if not h["archived"]]
    found = []
    for back in range(count - 1, -1, -1):
        day = today - timedelta(days=back)
        key = day.isoformat()
        rows = []
        logged = 0
        for h in active:
            value = entries.get(h["id"], {}).get(key)
            rows.append(habit_state(h, value))
            logged += value is not None and value >= 0
        found.append({**habit_score(rows), "day": key, "logged": logged})
    return found


def habit_score(rows):
    counted = [r for r in rows if r["counts"]]
    return {
        "done": sum(1 for r in counted if r["done"]),
        "total": len(counted),
    }


def day_start_ms(now):
    return ms_of(now.replace(hour=0, minute=0, second=0, microsecond=0))


def window_active(days, window, now):
    days = days if isinstance(days, list) else []
    iso = now.isoweekday()
    if not isinstance(window, dict):
        return iso in days
    minute = now.hour * 60 + now.minute
    lo, hi = number(window.get("startMinuteOfDay")), number(window.get("endMinuteOfDay"))
    if lo <= hi:
        return iso in days and lo <= minute < hi
    if minute >= lo:
        return iso in days
    if minute < hi:
        return (7 if iso == 1 else iso - 1) in days
    return False


def schedule_active(schedule, now):
    """BlockEngine.scheduleActive (I20, I30): any of its windows; one past midnight belongs to the day
    it starts on. No schedule is every day, all day; days left empty are none."""
    schedule = schedule if isinstance(schedule, dict) else {}
    days = schedule.get("activeDays")
    if window_active([1, 2, 3, 4, 5, 6, 7] if days is None else days, schedule.get("activeWindow"), now):
        return True
    more = schedule.get("moreWindows")
    return any(window_active(w.get("days"), w.get("window"), now)
               for w in (more if isinstance(more, list) else []) if isinstance(w, dict))


def whole(value):
    """[value] if it is a finite number, else 0: what can be counted, or cut to whole weeks."""
    return value if number(value, None) is not None and math.isfinite(value) else 0


def entries_of(value):
    """The dicts in [value]'s list, such as a block's caps: none when it isn't a list."""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def is_on(block, wall):
    """Whether [block] is on (I58): turned off until a time, it counts as on again once that has come,
    as on the devices, which turn it on when they next look."""
    return block.get("enabled") is not False or 0 < number(block.get("offUntilWall")) <= wall


def only_watches(block):
    """Whether [block] only counts what it would have stopped, and stops nothing (I63)."""
    return number(block.get("watchSinceWall")) > 0


def caps_of(block):
    """[block]'s limits within its limit (I64): its caps of some minutes. One of none is no cap, and a
    block that only goes by its hours or a lockdown has none, whatever it kept from before."""
    if (block.get("mode") or "HABIT") not in ("ALLOWANCE", "HABIT"):
        return []
    return [c for c in entries_of(block.get("caps")) if number(c.get("ms")) > 0]


def rules_of(block):
    """xrnrule's Block's derived rules (Model.kt hasRowRule, hasLimit, limitComesFirst; I32, I44, I64):
    its mode, whether it has daily minutes, its opens a day, whether it has a row rule and a limit, and
    whether its free minutes or opens come before its habit."""
    mode = block.get("mode") or "HABIT"
    daily = number(block.get("dailyAllowanceMs")) > 0
    opens = number(block.get("opensPerDay"))
    some = daily or opens > 0 or bool(caps_of(block))
    row = mode in ("ALLOWANCE", "HABIT") and number(block.get("sessionMs")) > 0 and number(block.get("sessionBreakMs")) > 0
    has_limit = mode == "ALLOWANCE" or (mode == "HABIT" and (some or row))
    limit_first = mode == "HABIT" and some and not block.get("habitFirst")
    return mode, daily, opens, row, has_limit, limit_first


def epoch_day(day):
    return day.toordinal() - date(1970, 1, 1).toordinal()


def limit_on(block, day):
    """[block]'s daily limit on [day], an epoch day, in ms (Model.kt limitOn, I65): the weekday's own or
    the everyday one, less what its weeks of getting shorter have taken, never under where it stops
    or a minute; 0 when it has none. tests/limit-cases.json holds xrnrule's own cases for it."""
    everyday = whole(block.get("dailyAllowanceMs"))
    if everyday <= 0:
        return 0
    by_day = block.get("limitByDay")
    own = whole(by_day.get(str((day + 3) % 7 + 1))) if isinstance(by_day, dict) else 0  # day 0 was a Thursday
    base = own if own > 0 else everyday
    step = block.get("stepDown")
    step = step if isinstance(step, dict) else {}
    each = whole(step.get("stepMs"))
    if each <= 0:
        return base
    weeks = max(0, int((day - whole(step.get("fromDay"))) / 7))
    return max(base - min(base, weeks * each), min(base, max(whole(step.get("toMs")), 60_000)))


def limit_today(doc, block, now):
    """Today's daily limit (BlockEngine.limitTodayMs, I65), with half of what yesterday left where the
    block carries that over: not once its day is past, and never where each device has its own."""
    today = epoch_day(now.date())
    base = limit_on(block, today)
    if base <= 0 or not block.get("carryHalf") or block.get("perDevice") or not rules_of(block)[4]:
        return base
    carry = doc.get("carry")
    found = carry.get(block.get("id")) if isinstance(carry, dict) else None
    return base + (whole(found.get("ms")) if isinstance(found, dict) and found.get("day") == today else 0)


def local_day(wall_ms):
    """The local date [wall_ms] falls on, or None for a time no clock reaches."""
    try:
        return datetime.fromtimestamp(wall_ms / 1000).date()
    except (OverflowError, OSError, ValueError):
        return None


def block_uses(doc, block):
    """Each device's report of its use of [block] (§2.4): its day, minutes, opens and run in a row.
    xrnrule keeps the use of a block with only caps or a wind-down in `moreUse`."""
    for part in (doc.get("allowance"), doc.get("moreUse")):
        found = part.get(block.get("id")) if isinstance(part, dict) else None
        if isinstance(found, dict):
            return [u for u in found.values() if isinstance(u, dict)]
    return []


def uses_today(doc, block, now):
    today = now.date()
    return [u for u in block_uses(doc, block) if local_day(number(u.get("dayStartWall"))) == today]


def together(block, figures):
    """The devices' figures added up, or, each device its own (I33), the one that has used the most."""
    return max([0, *figures]) if block.get("perDevice") else sum(figures)


def use_today(doc, block, now):
    """Today's minutes and opens of [block] on its devices (I19, I52)."""
    uses = uses_today(doc, block, now)
    return (together(block, [number(u.get("ms")) for u in uses]),
            together(block, [number(u.get("opens")) for u in uses]))


CAP_TARGETS = {"apps": "app", "desktopApps": "desk", "sites": "site"}  # a cap's lists, and their keys' kind


def cap_view(doc, block, cap, now):
    """One of [block]'s caps (I64): what it is for, its minutes, and today's use of those together."""
    targets = {field: [t for t in cap[field] if isinstance(t, str)] if isinstance(cap.get(field), list) else []
               for field in CAP_TARGETS}
    keys = [f"{kind}:{t}" for field, kind in CAP_TARGETS.items() for t in targets[field]]
    used = [u["targets"] for u in uses_today(doc, block, now) if isinstance(u.get("targets"), dict)]
    return {**targets, "usedMs": together(block, [sum(number(u.get(k)) for k in keys) for u in used]),
            "limitMs": number(cap.get("ms")), "shut": False}


def hours_began(schedule, now):
    """When the stretch of [schedule]'s hours that is on now began, in ms, or None outside them
    (xrnrule's Hours.around, I66). Windows that overlap or follow one another are one stretch."""
    days = schedule.get("activeDays")
    windows = [([1, 2, 3, 4, 5, 6, 7] if days is None else days, schedule.get("activeWindow")),
               *((w.get("days"), w.get("window")) for w in entries_of(schedule.get("moreWindows")))]
    midnight = datetime(now.year, now.month, now.day)
    stretches = []
    for ahead in range(-8, 9):
        day = midnight + timedelta(days=ahead)
        for on, window in windows:
            window = window if isinstance(window, dict) else {"startMinuteOfDay": 0, "endMinuteOfDay": 1440}
            lo, hi = whole(window.get("startMinuteOfDay")), whole(window.get("endMinuteOfDay"))
            if lo != hi and isinstance(on, list) and day.isoweekday() in on:
                stretches.append((ms_of(day + timedelta(minutes=lo)),
                                  ms_of(day + timedelta(minutes=hi if lo < hi else hi + 1440))))
    wall = ms_of(now)
    began = ends = None
    for lo, hi in sorted(stretches):
        if ends is None or lo > ends:
            if ends is not None and began <= wall < ends:
                break
            began, ends = lo, hi
        else:
            ends = max(ends, hi)
    return began if ends is not None and began <= wall < ends else None


WIND_DOWN_SPAN_MS = 3_600_000  # how long blocked hours can be eased into, from when they begin


def outside_on(doc, block, now):
    """A focus event or night that is on now for [block] (I76: followFocus / followBed), or None."""
    if not block.get("followFocus") and not block.get("followBed"):
        return None
    wall = ms_of(now)
    best = None
    outside = doc.get("outside")
    if not isinstance(outside, dict):
        return None
    for h in outside.values():
        if not isinstance(h, dict):
            continue
        kind = h.get("kind")
        if kind == "focus" and not block.get("followFocus"):
            continue
        if kind == "bed" and not block.get("followBed"):
            continue
        if kind not in ("focus", "bed"):
            continue
        start, end = number(h.get("startWall")), number(h.get("endWall"))
        if start <= wall < end and (best is None or end > number(best.get("endWall"))):
            best = h
    return best


def wind_down_left(doc, block, now):
    """The free minutes left at the start of the blocked hours on now (BlockEngine.windDownLeftMs,
    I66), in ms: none once they've been on for an hour."""
    free = number(block.get("windDownMs"))
    hours = block.get("schedule") if block.get("mode") == "SCHEDULE" else block.get("blockedHours")
    if free <= 0 or not isinstance(hours, dict) or not schedule_active(hours, now):
        return 0
    began = hours_began(hours, now)
    if began is None or ms_of(now) - began >= WIND_DOWN_SPAN_MS:
        return 0
    used = [number(u.get("windMs")) for u in block_uses(doc, block) if began <= number(u.get("windStartWall")) <= ms_of(now)]
    return max(0, free - together(block, used))


def block_view(block, doc, now):
    """One block for the page: its state, its use today (minutes and opens) against today's limit,
    its caps, and when what holds it or opens it now ends. The state is xrnrule's own status page's
    (server/web/blocks.js blockStatus), which reads the shared state by the engine's rules
    (BlockEngine.isBlocking and blockReason): off until a day and only watching, breaks, what holds a
    block until a time, blocked hours and the free minutes they start with, the row rule's forced
    break, the day's minutes and opens, and a HABIT block's free minutes coming before its habit (I19,
    I25, I32, I44, I50, I52, I58, I63-I66, I69). What only a device knows isn't in the shared state (a
    wait before an app opens, I53; which device it is, I42), so a block reads as it holds on the
    devices it names."""
    wall = ms_of(now)
    bid = block.get("id")
    mode, _, opens, row, has_limit, limit_first = rules_of(block)
    used_ms, used_opens = use_today(doc, block, now)
    limit_ms = limit_today(doc, block, now)
    caps = [cap_view(doc, block, c, now) for c in caps_of(block)]
    view = {"name": str(block.get("name") or ""), "usedMs": used_ms, "limitMs": limit_ms,
            "opens": used_opens, "opensLimit": opens, "watching": False, "caps": caps}

    def of(key):
        found = doc.get(key)
        item = found.get(bid) if isinstance(found, dict) else None
        return item if isinstance(item, dict) else {}

    def ends(item):
        """When a break, lockdown, unlock or bought minutes end, if that's still to come; else 0."""
        item = item if isinstance(item, dict) else {}
        end = number(item.get("startedAtWall")) + number(item.get("durationMs"))
        return end if end > wall else 0

    def state(name, until=0):
        return {**view, "state": name, "until": until or None}

    if not is_on(block, wall):
        return state("off", number(block.get("offUntilWall")))
    if only_watches(block):
        return {**state("off"), "watching": True}
    lock = block.get("lock")
    locked = isinstance(lock, dict) and wall < number(lock.get("untilWall"))  # I39, and I60's lock hours
    held = ends(of("lockdowns")) or ends(of("holds"))  # I21, I69: on a block of any kind
    # I25, I50: a break lifts a SOFT block that is neither a lockdown, nor locked, nor held.
    pause = ends(doc.get("pause"))
    if (block.get("enforcementTier") or "SOFT") != "SOFT" or mode == "LOCKDOWN" or locked or held:
        pause = 0
    schedule_on = schedule_active(block.get("schedule"), now)
    # I34, none while locked (I50). A per-device block's are kept by device (I33): open while any runs.
    by_device = [g for g in (doc.get("deviceOverrides") or {}).values() if isinstance(g, dict) and g.get("blockId") == block.get("id")]
    bought = 0 if locked else max([ends(of("overrides")), *map(ends, by_device)])
    session = session_until(of("sessions"), now)
    # I64: a spent cap shuts its own targets, until what opens a used-up limit opens it.
    lifted = pause or (mode == "ALLOWANCE" and bought) or (limit_first and session is not None)
    if has_limit and schedule_on and not lifted:
        for c in caps:
            c["shut"] = c["usedMs"] >= c["limitMs"]

    if held:
        return state("blocked", held)
    if pause:
        return state("open", pause)

    # I76: a focus event or bedtime, as blocked hours, with no wind-down; bought minutes lift them.
    if outside_on(doc, block, now) and not bought:
        return state("blocked")

    # I44, I66: blocked hours, or a SCHEDULE block's schedule; only bought minutes lift them, or the
    # free ones at their start.
    in_hours = schedule_on if mode == "SCHEDULE" else (isinstance(block.get("blockedHours"), dict)
                                                      and schedule_active(block["blockedHours"], now))
    easing = wind_down_left(doc, block, now) > 0
    if in_hours and not bought and not easing:
        return state("blocked")
    if mode == "LOCKDOWN":
        return state("off")
    if mode == "SCHEDULE":
        return state("open", bought) if bought or easing else state("off")

    # I32: a forced break holds through bought minutes and an unlock alike.
    rests = [number((u.get("run") if isinstance(u.get("run"), dict) else {}).get("breakUntilWall"))
             for u in block_uses(doc, block)] if row else []
    rest = max(rests, default=0)
    if has_limit and schedule_on and rest > wall:
        return state("blocked", rest)

    # I19, I52, I65: the day's minutes or opens gone. A habit gets past that only with its limit first.
    spent = (limit_ms > 0 and used_ms >= limit_ms) or (opens > 0 and used_opens >= opens)
    if has_limit and not limit_first and schedule_on and spent and not (mode == "ALLOWANCE" and bought):
        return state("blocked")
    if mode == "HABIT" and schedule_on and (not limit_first or spent):
        if session is not None:
            return state("open", session)
        return state("blocked")  # waiting for the habit, or earned and not yet opened
    if not schedule_on and not easing:
        return state("off")
    return state("open", bought)


def session_until(session, now):
    """When a HABIT block's unlock ends, in ms: 0 for a self-paced one still open, which lasts by its
    use within the day it began (I41), and None when there's none running."""
    if session.get("selfPaced"):
        use = session.get("usedMs")
        use = sum(number(v) for v in use.values()) if isinstance(use, dict) else 0
        running = use < number(session.get("durationMs")) and number(session.get("startedAtWall")) >= day_start_ms(now)
        return 0 if running else None
    end = number(session.get("startedAtWall")) + number(session.get("durationMs"))
    return end if end > ms_of(now) else None


def round_half_up(x):
    """Kotlin's roundToLong, which the wallet rounds with: a half goes up, so 2.5 is 3 and -2.5 is -2.
    Python's round() sends a half to the even side, 2.5 to 2, a cent away from what the app shows."""
    return math.floor(x + 0.5)


def bill_base_cents(bill):
    """A bill's worth in the wallet's base currency, as the app works it out (Money.convert)."""
    try:
        return round_half_up(bill.get("amountCents", 0) * float(bill.get("rate", 1.0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def wallet_settings(wallet):
    """xrnwal's settings, which it keeps as a JSON string inside its state; {} when unreadable."""
    settings = wallet.get("settings")
    if isinstance(settings, str):
        import json

        try:
            settings = json.loads(settings)
        except ValueError:
            settings = None
    return settings if isinstance(settings, dict) else {}


def base_currency(wallet):
    return str(wallet_settings(wallet).get("baseCurrency") or "AUD")[:3]


def setting(settings, key, fallback, lo=None, hi=None):
    """One setting as the app would read it: the default when missing, mistyped or out of range."""
    value = settings.get(key, fallback)
    if isinstance(fallback, bool):
        return value if isinstance(value, bool) else fallback
    if not isinstance(value, int) or isinstance(value, bool) or (lo is not None and not lo <= value <= hi):
        return fallback
    return value


# PeriodRules' WeekendRule: a start that lands on a weekend stays, moves back to Friday, or on to Monday.
NO_CHANGE, EARLIER, LATER = 0, 1, 2


def month_anchor(year, month, start_day, weekend):
    """The first day of the accounting month that starts in [year]-[month] (PeriodRules.anchor)."""
    day = date(year, month, min(start_day, calendar.monthrange(year, month)[1]))
    if day.weekday() >= 5 and weekend == EARLIER:
        return day - timedelta(days=day.weekday() - 4)
    if day.weekday() >= 5 and weekend == LATER:
        return day + timedelta(days=7 - day.weekday())
    return day


def shift_month(year, month, steps):
    index = year * 12 + month - 1 + steps
    return index // 12, index % 12 + 1


def accounting_month(settings, today, back=0):
    """(first, last) of the accounting month holding [today], or [back] months before it, as xrnwal
    works it out (PeriodRules.monthOf and monthRange): it starts on the Start of Month day, moved off a
    weekend if asked, and ends the day before the next one starts. Which month it is labelled with
    (Belonging) doesn't move its days."""
    start_day = setting(settings, "startDay", 1, 1, 31)
    weekend = setting(settings, "weekendRule", NO_CHANGE, 0, 2)
    year, month = today.year, today.month
    while month_anchor(year, month, start_day, weekend) > today:
        year, month = shift_month(year, month, -1)
    while month_anchor(*shift_month(year, month, 1), start_day, weekend) <= today:
        year, month = shift_month(year, month, 1)
    year, month = shift_month(year, month, -back)
    following = month_anchor(*shift_month(year, month, 1), start_day, weekend)
    return month_anchor(year, month, start_day, weekend), following - timedelta(days=1)


def month_index(year, month):
    return year * 12 + month - 1


def accounting_label(settings, today):
    """The (year, month) the app names the accounting month holding [today] by (PeriodRules.monthOf):
    the month its first day starts in, or the one after with Belonging set to the next month."""
    start_day = setting(settings, "startDay", 1, 1, 31)
    weekend = setting(settings, "weekendRule", NO_CHANGE, 0, 2)
    year, month = today.year, today.month
    while month_anchor(year, month, start_day, weekend) > today:
        year, month = shift_month(year, month, -1)
    while month_anchor(*shift_month(year, month, 1), start_day, weekend) <= today:
        year, month = shift_month(year, month, 1)
    return shift_month(year, month, 1) if setting(settings, "belonging", 0, 0, 1) == 1 else (year, month)


def labelled_month(settings, year, month):
    """(first, last) of the accounting month the app names [year]-[month] (PeriodRules.monthRange)."""
    start_day = setting(settings, "startDay", 1, 1, 31)
    weekend = setting(settings, "weekendRule", NO_CHANGE, 0, 2)
    if setting(settings, "belonging", 0, 0, 1) == 1:
        year, month = shift_month(year, month, -1)
    following = month_anchor(*shift_month(year, month, 1), start_day, weekend)
    return month_anchor(year, month, start_day, weekend), following - timedelta(days=1)


ROLLOVER_MONTH = re.compile(r"([0-9]{4})-(0[1-9]|1[0-2])")


def rollover_from(settings):
    """xrnwal's rollover start (`rolloverFrom`, "2026-10") as (year, month), or None: the key is left
    out while rollover is off, and one that can't be read counts as off, as in the app."""
    text = settings.get("rolloverFrom")
    found = ROLLOVER_MONTH.fullmatch(text) if isinstance(text, str) else None
    return (int(found[1]), int(found[2])) if found else None


def carried(bills, settings, today, amount):
    """Rollover (Stats.carried): what the accounting months from `rolloverFrom` up to, but not including,
    the one holding [today] left of [amount] each, less what they spent over it. Spending is counted
    as the budget card counts it: every ledger, only bills in the budget, future ones only with Include
    future on. Nothing is carried into the start month or before it, or with rollover off. The amount
    is today's for every month, as budgets keep no history. A start month whose days no calendar
    reaches (year 0000, or 0001-01 named for the month before it) is rollover off."""
    start = rollover_from(settings)
    if start is None:
        return 0
    current = accounting_label(settings, today)
    months = month_index(*current) - month_index(*start)
    if months <= 0:
        return 0
    try:
        first = labelled_month(settings, *start)[0]
    except (ValueError, OverflowError):
        return 0
    last = labelled_month(settings, *shift_month(*current, -1))[1]
    future = setting(settings, "includeFuture", True)
    spent = sum(cents for b, day, cents, _ in bills
                if b.get("type") == EXPENSE and in_budget(b) and first <= day <= last and (future or day <= today))
    return amount * months - spent


def bill_date(bill):
    """The day a bill is on, where it was entered (Bill.date): at its offset from UTC when it has one,
    else in this machine's zone, as the app reads a bill from before it kept the offset. None for a
    time no calendar reaches."""
    at = bill.get("atMillis")
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return None
    offset = bill.get("offsetSeconds")
    try:
        if isinstance(offset, int) and not isinstance(offset, bool) and abs(offset) <= 18 * 3600:
            return (datetime(1970, 1, 1) + timedelta(milliseconds=at, seconds=offset)).date()
        return datetime.fromtimestamp(at / 1000).date()
    except (OverflowError, ValueError, OSError):
        return None


def entered_ms(bill):
    """When this machine's clock read what the bill's own clock read where it was entered (Bill.dateTime),
    for the day log: a bill entered at 23:30 in a zone four hours behind is 23:30 on its own day there,
    not 03:30 the next morning. A bill without an offset is at its moment as it is. None for a time no
    clock reaches."""
    at = bill.get("atMillis")
    if not isinstance(at, (int, float)) or isinstance(at, bool):
        return None
    offset = bill.get("offsetSeconds")
    try:
        here = datetime.fromtimestamp(at / 1000).astimezone().utcoffset().total_seconds()
    except (OverflowError, ValueError, OSError):
        return None
    if isinstance(offset, int) and not isinstance(offset, bool) and abs(offset) <= 18 * 3600:
        return int(at + (offset - here) * 1000)
    return int(at)


def in_budget(bill):
    """Whether a bill counts against the budget. xrnwal's bills carry `inBudget`, true unless it
    was switched off on the bill (or on the repeating bill that made it), as for rent."""
    return bill.get("inBudget") is not False


def an_id(value):
    return isinstance(value, int) and not isinstance(value, bool)


def archived_ledgers(wallet):
    """The ids of the ledgers archived in xrnwal (copy version 5, its docs/archived.md): kept for the
    record, their bills and repeating bills count nowhere but on their own page there. Only a ledger
    that says `archived: true` is; one from an older copy, without the field, is in use."""
    ledgers = wallet.get("ledgers") if isinstance(wallet, dict) else None
    if not isinstance(ledgers, list):
        return frozenset()
    return frozenset(x["id"] for x in ledgers if isinstance(x, dict) and x.get("archived") is True and an_id(x.get("id")))


def in_ledgers(row, ids):
    """Whether a bill or repeating bill is in one of the ledgers [ids] (a set)."""
    ledger = row.get("ledgerId")
    return an_id(ledger) and ledger in ids


def wallet_bills(wallet):
    """(bill, its day, your own part of it in the base currency, that part by category as [(category
    id, cents)]) for every expense and income that has a day, in a ledger in use: an archived
    ledger's bills count in no figure. Your own part is the bill less what people owe you for it,
    shared out over its categories when it was split (allocation.py, the rule the phone and the
    page count by too)."""
    found = []
    split = Allocator(wallet)
    archived = archived_ledgers(wallet)
    for b in wallet.get("bills") or []:
        if not isinstance(b, dict) or b.get("type") not in (EXPENSE, INCOME) or in_ledgers(b, archived):
            continue
        day = bill_date(b)
        if day is not None:
            parts, _ = split.of(b)
            found.append((b, day, sum(cents for _, cents in parts), parts))
    return found


def overall_budget(wallet, settings):
    """The monthly budget's amount, or None when there's none or Budget is off in the app's settings."""
    if not setting(settings, "budgetEnabled", True):
        return None
    amount = next(
        (b.get("amountCents") for b in wallet.get("budgets") or [] if isinstance(b, dict) and b.get("categoryId") is None),
        None,
    )
    amount = number(amount, None)
    return amount if amount and amount > 0 else None


def default_ledger(wallet):
    """The ledger xrnwal's Home opens on, or None for every ledger: its default ledger
    (docs/default-ledger.md), the first not archived by sort, then id. Another ledger picked there is a
    filter for the moment, which goes no further than the device, so the homeLedger a 2.0 or 2.1
    phone left in the copy is read no more. A copy naming no ledger in use counts every ledger."""
    archived = archived_ledgers(wallet)
    ledgers = wallet.get("ledgers") if isinstance(wallet, dict) else None
    in_use = [x for x in ledgers if isinstance(x, dict) and an_id(x.get("id")) and x["id"] not in archived] if isinstance(ledgers, list) else []
    if not in_use:
        return None
    return min(in_use, key=lambda x: (x.get("sort") if an_id(x.get("sort")) else 0, x["id"]))["id"]


def money_view(wallet, now):
    """The month so far as xrnwal's Home shows it as it opens, on the default ledger (default_ledger),
    and the budget as its Budget card works it out (Stats.overall): the accounting month, every ledger
    in use, expenses only, and only bills counted in the
    budget, each only as far as it is your own spending (a shared bill less what people owe you, a
    split bill by its parts' categories: wallet_bills); with rollover on, the budget is the amount set plus what earlier months carried (`cents`
    and the top level's `budgetCents`; `setCents` and `carriedCents` apart). Rent marked as outside the budget is spent, but not against the budget. Future-dated bills
    count when the app's Include future setting is on, as they do there."""
    bills = wallet_bills(wallet)
    if not bills and not wallet.get("accounts"):
        return None
    settings = wallet_settings(wallet)
    today = now.date()
    first, last = accounting_month(settings, today)
    future = setting(settings, "includeFuture", True)
    ledger = default_ledger(wallet)
    names = {c.get("id"): str(c.get("name") or "") for c in wallet.get("categories") or [] if isinstance(c, dict)}
    spent_today = spent_month = earned_month = 0
    counted_today = counted_month = outside = 0
    per_day = [0] * ((last - first).days + 1)
    by_category = {}
    for b, day, cents, parts in bills:
        if not first <= day <= last or (day > today and not future):
            continue
        if b.get("type") == INCOME:
            earned_month += cents if ledger is None or b.get("ledgerId") == ledger else 0
            continue
        if ledger is None or b.get("ledgerId") == ledger:
            spent_month += cents
            spent_today += cents if day == today else 0
            for cid, part in parts:
                label = names.get(cid) or ""
                by_category[label] = by_category.get(label, 0) + part
        if in_budget(b):
            counted_month += cents
            counted_today += cents if day == today else 0
            per_day[(day - first).days] += cents
        else:
            outside += cents
    set_amount = overall_budget(wallet, settings)
    # With rollover on, the month may spend what the months since its start left, or less after an
    # overspend (Stats.overall); without it, the amount set.
    carry = carried(bills, settings, today, set_amount) if set_amount is not None else 0
    amount = set_amount + carry if set_amount is not None else None
    days_left = (last - today).days + 1 if first <= today <= last else 0
    left = amount - counted_month if amount is not None else None
    top = sorted(by_category.items(), key=lambda kv: -kv[1])[:3]
    return {
        "currency": base_currency(wallet),
        "todayCents": spent_today,
        "monthCents": spent_month,
        "earnedCents": earned_month,
        "budgetCents": amount,
        "top": [{"name": k, "cents": v} for k, v in top if k],
        "budget": {
            "first": first.isoformat(),
            "last": last.isoformat(),
            "cents": amount,
            "setCents": set_amount,
            "carriedCents": carry,
            "spentCents": counted_month,
            "todayCents": counted_today,
            "outsideCents": outside,
            "leftCents": left,
            "daysLeft": days_left,
            # What's left to spend each day to the month's end (BudgetStatus.dailyAverageCents).
            "perDayCents": max(left, 0) // days_left if left is not None and days_left else None,
            "days": per_day,
        },
    }


# xrnhome's own rules for its To buy list (src/utils/constants.js: isOnBuyList, needsRebuy,
# isAlmostOut, getRestockRule), read off its file the same way.
ALMOST_OUT_PERCENT = 20


def tracks_opened(item):
    value = item.get("openedPercent")
    return isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isnan(value)


def almost_out(item):
    """Down to the item's restock rule: its count, its open one's percent, or either; out always counts."""
    quantity = number(item.get("quantity"))
    if quantity <= 0:
        return True
    tracking = tracks_opened(item)
    units = item.get("restockUnits")
    if not (isinstance(units, (int, float)) and not isinstance(units, bool) and math.isfinite(units)):
        units, percent, match = (1, ALMOST_OUT_PERCENT, "all") if tracking else (0, None, "all")
    else:
        percent = item.get("restockPercent")
        percent = percent if tracking and isinstance(percent, (int, float)) and math.isfinite(percent) else None
        match = "any" if item.get("restockMatch") == "any" else "all"
    low = quantity <= units
    if percent is None:
        return low
    open_low = number(item.get("openedPercent")) <= percent
    if match == "any":
        return low or (open_low and not item.get("openCovered"))
    return low and open_low


def moment_day(when):
    """The day here of a moment the app wrote in UTC: 22:00Z is the next morning in Sydney."""
    try:
        at = datetime.fromisoformat(str(when))
        return (at.astimezone() if at.tzinfo else at).date()
    except (ValueError, OverflowError, OSError):
        return None


def use_by(item):
    """The day an item is good until, as the app counts it: the printed date, or the open one's
    (the day it was opened and the days it keeps) when that comes first. None without either."""
    printed = parse_day(item.get("expiryDate")) if item.get("expiryDate") else None
    keeps, opened = item.get("keepsOpenDays"), None
    if (item.get("openedAt") and isinstance(keeps, int) and not isinstance(keeps, bool)
            and 0 < keeps <= MAX_OPEN_DAYS and number(item.get("quantity")) > 0):
        opened = moment_day(item["openedAt"])
    if opened is not None:
        opened += timedelta(days=keeps)
    return min((d for d in (printed, opened) if d is not None), default=None)


def on_buy_list(item, today):
    """The app's To buy: put on the list by hand (and not snoozed, as the API has always said), or a
    re-buy item that is low or whose stock has expired, unless snoozed for this trip or never suggested."""
    if item.get("wanted") and not item.get("snoozed"):
        return True
    if not item.get("recurring") or item.get("neverRecommend") or item.get("snoozed"):
        return False
    if almost_out(item):
        return True
    expiry = use_by(item)
    return number(item.get("quantity")) > 0 and expiry is not None and expiry < today


def home_view(items, now):
    if not items:
        return None
    today = now.date()
    shopping, shopping_open = [], []
    expiring = []
    for item in items:
        name = str(item.get("name") or "")
        if on_buy_list(item, today):
            shopping.append(name)
            shopping_open.append(item_open(item))
        if number(item.get("quantity")) > 0:
            expiry = use_by(item)
            if expiry and (expiry - today).days <= EXPIRY_DAYS:
                expiring.append({"name": name, "days": (expiry - today).days, **opening(item_open(item))})
    expiring.sort(key=lambda e: e["days"])
    # shoppingOpen: what each of shopping opens, in the same order, null for one without an id.
    return {"shopping": shopping, "shoppingOpen": shopping_open, "expiring": expiring, "items": len(items)}


# What a thing on Today opens, named as a search result names it (docs/search.md, "Opening a result"):
# the page turns either into a link by the same table, which also checks the ids.


def item_open(item):
    return {"app": "xrnhome", "verb": "item", "id": str(item["id"])} if item.get("id") is not None else None


def event_open(o):
    if not o["uid"]:
        return None
    at = o["start"].date().isoformat() if o["allDay"] else o["start"].astimezone().isoformat(timespec="seconds")
    return {"app": "xrncal", "verb": "event", "uid": o["uid"], "at": at}


def opening(target):
    return {"open": target} if target else {}


def occurrence_view(o):
    return {
        "start": o["start"].isoformat(timespec="minutes"),
        "end": o["end"].isoformat(timespec="minutes"),
        "allDay": o["allDay"],
        "title": o["title"],
        "calendar": o["calendar"],
        "color": o["color"],
        **opening(event_open(o)),
    }


def item_done(habit, item, value):
    """Whether a habit item has one unlock's worth of its habit on its day, as xrnrule's engine reads
    it (I23, I36): a check only a manual tick, or an automatic one for an item that counts the goal
    (a skip is 0); an "at least" habit one day's share of its goal, the goal over its days rounded
    up, at least one thousandth; an "at most" habit never, since it opens no block."""
    if value is None:
        return False
    if habit["type"] != 1:
        return value == YES_MANUAL or (value == YES_AUTO and item.get("countsGoal") is True)
    if habit["targetType"] == 1:
        return False
    goal = round(number(habit["targetValue"]) * 1000)
    days = max(1, int(number(habit["freqDen"], 1)))
    return max(0, value) >= max(1, -(-goal // days))


def block_needs(block, doc, habits, entries, day):
    """What a habit-gated block is waiting for, read the way xrnrule's contract says: a habit item
    looks at the habit's own day, anything else at its tick."""
    by_id = {h["id"]: h for h in habits}
    found = []
    items = [i for i in (doc.get("items") or {}).values() if isinstance(i, dict) and i.get("blockId") == block.get("id")]
    for item in sorted(items, key=lambda i: i.get("order") or 0):
        habit = by_id.get(item.get("habitId"))
        if habit:
            when = day - timedelta(days=1) if item.get("linkedDay") == "YESTERDAY" else day
            done = item_done(habit, item, entries.get(habit["id"], {}).get(when.isoformat()))
        else:
            done = bool(item.get("done"))
        found.append({"text": str(item.get("text") or ""), "habit": habit["id"] if habit else None, "done": done})
    return found


def countdowns(src, now):
    """What's ahead in the calendars worth counting down to, soonest first. The next one from each
    calendar has its place before a second from any, so a run of assignments can't hide a renewal."""
    if not src.calendar.ready:
        return []
    today = now.date()
    found = []
    for o in src.calendar.between(today, today + timedelta(days=COUNTDOWN_DAYS)):
        when = o["start"].date()
        if when < today or not any(word in o["calendar"].lower() for word in COUNTDOWN_WORDS):
            continue
        found.append({
            "title": o["title"], "calendar": o["calendar"], "color": o["color"],
            "date": when.isoformat(), "days": (when - today).days, **opening(event_open(o)),
        })
    nearest = {}
    for i, item in enumerate(found):
        nearest.setdefault(item["calendar"], i)
    firsts = list(nearest.values())
    others = [i for i in range(len(found)) if i not in firsts]
    return [found[i] for i in sorted((firsts + others)[:COUNTDOWN_SHOW])]


def body_view(db, day):
    """The health card on Today: [day]'s steps so far, the night that ended that morning (or the one
    before, until it comes in), the newest resting heart rate and the newest weighing, with its
    change over about a week. [day] is the page's habit day, and health is read under the same date
    in the health table, which keeps calendar days: so from midnight to the day's start hour the
    card still shows the day the page shows, and the steps walked in those hours count the next
    morning, when the page turns over. None when no health has ever come in."""
    received = health.last_received(db)
    if received is None:
        return None
    first = day - timedelta(days=RECENT_DAYS - 1)
    found = health.days(db, first.isoformat(), day.isoformat())
    recent = [found.get((first + timedelta(days=i)).isoformat()) or health.blank_day() for i in range(RECENT_DAYS)]
    key, before = day.isoformat(), (day - timedelta(days=1)).isoformat()
    today = recent[-1]
    night, night_day = today["sleep"], key
    if night is None:
        night, night_day = recent[-2]["sleep"], before
    # The night is the longest of the day's sleeps, as in health.days() and xrnfit; the rest are naps.
    longest = max((health.stage_minutes(start, end, stages)["minutes"]
                   for _, _, start, end, stages in health.sleep_sessions(db, night_day, night_day)), default=0) if night else 0
    resting = health.resting_day(db)
    return {
        "day": key,
        "steps": today["steps"],
        "distance": today["distance"],  # metres, and kcal burnt moving; None before any came in today
        "activeEnergy": today["activeEnergy"],
        # minutes: the night and any nap; nap: how many of them were naps, 0 without one.
        "sleep": {"day": night_day, "minutes": night["minutes"], "nap": night["minutes"] - longest,
                  "start": night["start"], "end": night["end"]} if night else None,
        "resting": {"day": resting[0], "bpm": resting[1]} if resting else None,
        "weight": health.weight_trend(db),
        "updated": received,
        # The fortnight up to [day], oldest first, a number or None a day: steps, minutes asleep (the
        # night that ended that morning), resting heart rate and weight.
        "recent": {
            "first": first.isoformat(),
            "steps": [r["steps"] for r in recent],
            "asleep": [r["sleep"]["minutes"] if r["sleep"] else None for r in recent],
            "resting": [(r["heartRate"] or {}).get("resting") for r in recent],
            "weightKg": [r["weightKg"] for r in recent],
        },
    }


def cards_view(src, day):
    """What xrnlrn has left to review on [day]: the cards due (those still being learnt with them) and the
    new ones, over the decks that count, and how many were answered. None before xrnlrn has written the day."""
    line = next(iter(src.card_days(day, day)), None)
    return {"due": line["dueLeft"], "new": line["newLeft"], "answered": line["answered"]} if line else None


def today_view(src, log, now):
    habits, entries, start_hour = src.habits()
    day = habit_day(now, start_hour)
    rows = habit_rows(src, habits, entries, day)
    doc = src.rule_state()
    blocks = []
    for b in (doc.get("blocks") or {}).values():
        if isinstance(b, dict):
            blocks.append({**block_view(b, doc, now), "needs": block_needs(b, doc, habits, entries, day)})
    day_ms = ms_of(datetime(day.year, day.month, day.day, start_hour))
    # One stamped after now hasn't happened, and was counted every day until its own came.
    now_ms = ms_of(now)
    hits = [e for e in src.rule_events(day_ms) if e.get("t") == "blocked" and e["at"] <= now_ms]
    agenda = []
    whole_day = []
    if src.calendar.ready:
        lo = datetime(day.year, day.month, day.day)
        hi = lo + timedelta(days=1, hours=start_hour)
        for o in src.calendar.between(day, day + timedelta(days=1)):
            if o["allDay"] or o["end"] >= now:
                agenda.append(occurrence_view(o))
            if not o["allDay"] and o["start"] < hi and o["end"] > lo:
                whole_day.append(occurrence_view(o))
    return {
        "day": day.isoformat(),
        "dayStartHour": start_hour,
        "now": now.isoformat(timespec="minutes"),
        "habits": {**habit_score(rows), "items": rows, "writeTo": TICKS_TO},
        "recent": recent_days(habits, entries, day),
        "blocks": {"items": blocks, "hits": len(hits)},
        # items: what's still to come, with the all-day ones; day: every timed event of the day,
        # those over too, from its midnight to the next day's start.
        "calendar": {"ready": src.calendar.ready, "items": agenda[:12], "day": whole_day[:40]},
        "countdowns": countdowns(src, now),
        "money": money_view(src.wallet(), now),
        "home": home_view(src.inventory(), now),
        "mail": log.latest(src.user, "xrnmail"),
        "health": body_view(log.db(src.user), day),
        "cards": cards_view(src, day),
    }


def day_view(src, log, now, day):
    """One day in full: its habits, what was on, what else happened, and the body. Health is the
    health table's own day of the same date (the calendar day; a sleep counts on the day it ended),
    as everywhere the pages show it."""
    habits, entries, start_hour = src.habits()
    rows = habit_rows(src, habits, entries, day)
    agenda = []
    if src.calendar.ready:
        # Something that ran on from the night before belongs to that night's page.
        agenda = [occurrence_view(o) for o in src.calendar.between(day, day) if o["allDay"] or o["start"].date() == day]
    return {
        "day": day.isoformat(),
        "habits": {**habit_score(rows), "items": rows, "writeTo": TICKS_TO},
        "calendar": {"ready": src.calendar.ready, "items": agenda},
        "log": [e for e in happenings(src, log, now, day, day)["items"] if e["kind"] not in ("habit", "event")],
        "spentCents": spent_between(src.wallet(), *span_ms(start_hour, now, day, day)),
        "health": health.days(log.db(src.user), day.isoformat(), day.isoformat()).get(day.isoformat()),
    }


def span_ms(start_hour, now, first, last):
    """The moments habit days first..last run from and to, no later than [now], in epoch ms."""
    after = last + timedelta(days=1)
    return (ms_of(datetime(first.year, first.month, first.day, start_hour)),
            min(ms_of(now), ms_of(datetime(after.year, after.month, after.day, start_hour))))


def spent_between(wallet, lo_ms, hi_ms):
    """What the expenses happenings() lists for those moments come to, each as far as it is your own
    spending (wallet_bills), as xrnwal adds up a day. None without any."""
    own = [cents for b, _, cents, _ in wallet_bills(wallet)
           if b.get("type") == EXPENSE and (at := entered_ms(b)) is not None and lo_ms <= at <= hi_ms]
    return sum(own) if own else None


def happenings(src, log, now, first, last):
    """What happened across days first..last, newest first. Only finished things: no future
    calendar events."""
    habits, entries, start_hour = src.habits()
    times = src.entry_times
    lo_ms, hi_ms = span_ms(start_hour, now, first, last)
    found = []
    for h in habits:
        for key, value in entries.get(h["id"], {}).items():
            day = parse_day(key)
            if day is None or not first <= day <= last or not habit_done(h, value):
                continue
            noon = ms_of(datetime(day.year, day.month, day.day, 12))
            at = times.get((h["id"], key), noon)
            if abs(at - noon) > 26 * 3600 * 1000:  # ticked long after the day it's for
                at = noon
            found.append({"at": at, "app": "xrnloop", "kind": "habit", "title": h["name"]})
    block_names = {b.get("id"): b.get("name") for b in (src.rule_state().get("blocks") or {}).values() if isinstance(b, dict)}
    for e in src.rule_events(lo_ms):
        t = e.get("t")
        if t == "blocked":
            found.append({"at": e["at"], "app": "xrnrule", "kind": "blocked", "title": str(e.get("name") or e.get("target") or "")})
        elif t == "unlock":
            found.append({
                "at": e["at"], "app": "xrnrule", "kind": "unlock",
                "title": str(block_names.get(e.get("block")) or ""),
                "value": round((e.get("ms") or 0) / 60000),
            })
    wallet = src.wallet()
    names = {c.get("id"): str(c.get("name") or "") for c in wallet.get("categories") or [] if isinstance(c, dict)}
    archived = archived_ledgers(wallet)
    for b in wallet.get("bills") or []:
        if not isinstance(b, dict) or in_ledgers(b, archived):
            continue
        at = entered_ms(b)
        if at is not None and lo_ms <= at <= hi_ms and b.get("type") in (EXPENSE, INCOME):
            found.append({
                "at": at, "app": "xrnwal", "kind": "spent" if b["type"] == EXPENSE else "earned",
                "title": str(b.get("note") or names.get(b.get("categoryId")) or ""),
                "cents": bill_base_cents(b),
            })
    if src.calendar.ready:
        for o in src.calendar.between(first, last):
            if o["allDay"] or o["end"] > now:
                continue
            found.append({"at": ms_of(o["start"]), "app": "xrncal", "kind": "event", "title": o["title"]})
    # state.* is an app saying where it stands, for its card; it isn't something that happened.
    found += [e for e in log.events(src.user, lo_ms) if not e["kind"].startswith("state.")]
    found = [e for e in found if lo_ms <= e["at"] <= hi_ms]
    found.sort(key=lambda e: -e["at"])
    return {"currency": base_currency(wallet), "items": found[:600]}


def day_table(src, now, days=HISTORY_DAYS):
    """One row per finished day, for the long view: which habits were done, and what to show."""
    habits, entries, start_hour = src.habits()
    today = habit_day(now, start_hour)
    stamps = sorted(k for per in entries.values() for k in per)
    if not stamps:
        return []
    first = max(parse_day(stamps[0]) or today, today - timedelta(days=days))
    last = today - timedelta(days=1)
    if first > last:
        return []
    spans = {}
    for h in habits:
        keys = sorted(entries.get(h["id"], {}))
        if keys:
            # One that's still in the list hasn't stopped, however long since its last entry; its
            # quiet days should count against "was this day logged", not shrink the question.
            spans[h["id"]] = (parse_day(keys[0]), parse_day(keys[-1]) if h["archived"] else last)
    rows = []
    for day in days_between(first, last):
        key = day.isoformat()
        done = {}
        logged = 0
        for h in habits:
            span = spans.get(h["id"])
            if not span or not span[0] <= day <= span[1]:
                continue  # before it existed or after it stopped: it says nothing about this day
            value = entries.get(h["id"], {}).get(key)
            if value is not None and value >= 0:
                logged += 1
            if streak_skip(value):  # any kind of habit's: never done, never missed
                continue
            ok = habit_done(h, value)
            if ok or is_daily(h):
                done[h["id"]] = ok
        # What a page shows for the day, however little was logged. A tick on an old day has to
        # show up, even when the day is too thin to count below.
        shown = sum(done.values()) / len(done) if logged and done else None
        if logged < math.ceil(len(done) / 3):
            done = {}  # hardly touched: nobody logged this day, which isn't the same as doing nothing
        rows.append({"day": day, "shown": shown, "habits": done})
    return rows
