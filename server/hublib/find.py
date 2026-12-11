"""Finding and ranking for "search everything": what a query means, which things match, in what order.

This file stands alone, on the standard library only: it knows no service's files and opens none.
The hub gives it things to search (hublib/search.py), the laptop's helper ships a copy of it for
the laptop's mail, and the phone app has a Kotlin port. tests/search_cases.json holds the answers
all of them must give, so a change here changes that file too.

**Words.** Text is folded (fold: lower case, accents off, đ to d) and split on anything that isn't a
letter or a digit. Every word typed must match the start of a word somewhere in the thing: "dent"
finds "Dentist". A word of one letter counts in titles only.

**Dates and amounts.** "today", "yesterday", "13 June", "June 2025", "2025", "2025-06" and
"2025-06-13" match a thing's day, "12.50" and "$12.50" a bill's amount. Without a currency sign they
match as words side by side too, so "japan 2025" finds an album called that, "yesterday" the song,
and "may" isn't only a month.

**Score**, whole numbers, higher first:

    where the words matched      all in the title 600; some there, some elsewhere 400; none there 200
    the title against the query  the same 300, starts with it 200, two or more words in order 50 (the best one)
    rank "named"                 50: a habit, home item, album, place, bookmark, account, savings plan
    rank "event"                 by whole days from today: 0 to 7 ahead 150, to 30 ahead 100, 7 back 60
    rank "dated"                 100, halved for every whole 90 days of age (100, 50, 25, 12, ...)

A date or an amount that matched as one isn't a word, so it adds nothing. Ties go to what is closest
to now (the newest of what's past, the next of what's ahead), then A to Z, then by id. Things without
a time come after those with one.

Times here are clock times without a zone: `now`, `at` and the days are all on the same clock.
"""
import heapq
import re
import unicodedata
from datetime import date, datetime, timedelta

MAX_QUERY = 200  # characters of a query that count
MAX_WORDS = 20
MAX_TITLE = 300  # characters of a title and of the other fields that are searched
MAX_OTHER = 1500
TOP = 4  # the best results overall
TOP_EACH = 2  # of them from one source
# The sources, in the order that settles a tie between two of them.
SOURCES = ("calendar", "money", "home", "habits", "bookmarks", "tabs", "photos", "songs", "mail", "notes")
PLAIN, NAMED, EVENT, DATED = range(4)
RANKS = {"": PLAIN, "named": NAMED, "event": EVENT, "dated": DATED}

MONTHS = {name: i + 1 for i, names in enumerate((
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
    ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"),
    ("november", "nov"), ("december", "dec"))) for name in names}
# Letters that don't come apart into a plain one and its accent (xrnimg's photolib/search.py).
FOLD = str.maketrans({"đ": "d", "Đ": "d", "ð": "d", "Ð": "d", "ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "ß": "ss",
                      "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ı": "i"})
WORD = re.compile(r"[^\W_]+")
# "1,250.00" and "$1,250": the only commas inside a number. Any other comma parts two words.
GROUPED = re.compile(r"(?<![\d.,])(?:[$€£¥₫]\d{1,3}(?:,\d{3})+|\d{1,3}(?:,\d{3})+(?=\.\d))")
AMOUNT = re.compile(r"[-+−]?([$€£¥₫])?[-+−]?([0-9]{1,12})(?:\.([0-9]{1,2}))?(₫)?")
EPOCH = datetime(1970, 1, 1)
NO_SPAN = (1, 0)  # a day there isn't, as 30 February 2025: nothing is on it
YEAR_DAYS = 366


# ---- words --------------------------------------------------------------------------------------


def fold(text):
    """Lower case, without accents, as people type: "Đà Lạt" is "da lat"."""
    if text.isascii():
        return text.lower()
    text = unicodedata.normalize("NFKD", text.translate(FOLD))
    # A sigma at a word's end is the same letter as one inside it.
    return "".join([c for c in text if not unicodedata.combining(c)]).lower().replace("ς", "σ")


def words(text):
    """The folded words of [text]."""
    return WORD.findall(fold(text))


def spaced(found):
    """Words as a thing holds them: a space before each, so " dent" is the start of one."""
    return "".join([" " + w for w in found])


# ---- what can be found ----------------------------------------------------------------------------


def minutes(when):
    """A clock time (a datetime without a zone, or a day, which starts at midnight) in minutes."""
    if not isinstance(when, datetime):
        when = datetime(when.year, when.month, when.day)
    return int((when - EPOCH).total_seconds() // 60)


class Item:
    """One thing that can be found.

    hay is its title's words, a line break, then its other fields' words; cut is where the title's end.
    at is when it is, in minutes (None for no time), and day that day's number, for its rank; first
    and last are the days a date finds it on, as day numbers (0 for none). ref is whatever its source
    needs to draw it."""

    __slots__ = ("id", "title", "hay", "cut", "rank", "at", "day", "first", "last", "cents", "ref")


def item(id, title, other=(), rank="", at=None, days=None, cents=None, ref=None, wordless=False):
    """An Item. [other] is its other fields' texts, [at] a datetime or a day, [days] the (first, last) a
    date finds it on (a day is its own pair), [cents] an amount an amount finds it by. [wordless]: only
    dates find it, not its title's words (a day's photos, called "13 June 2025")."""
    it = Item()
    it.id = id
    it.title = title
    head = "" if wordless else spaced(words(title[:MAX_TITLE]))
    tail = spaced(words(" ".join([o for o in other if o])[:MAX_OTHER]))
    it.hay = f"{head}\n{tail}" if tail else head
    it.cut = len(head)
    it.rank = RANKS[rank]
    it.ref = ref
    it.cents = abs(cents) if cents is not None else None
    place(it, at, days)
    return it


def place(it, at, days):
    """Puts an Item at a time and on its days: a repeating event moves on as its days pass."""
    it.at = None if at is None else minutes(at)
    it.day = 0 if at is None else at.toordinal()
    if days is None:
        it.first = it.last = 0
    else:
        first, last = days if isinstance(days, tuple) else (days, days)
        it.first, it.last = first.toordinal(), last.toordinal()


class Pool:
    """One source's Items, with their words beside them, which is what each search runs over."""

    def __init__(self, items=()):
        self.items = list(items)
        self.hays = [it.hay for it in self.items]


# ---- what was typed --------------------------------------------------------------------------------


class Loose:
    """A date or an amount: it matches the thing's day or amount, or its own words side by side."""

    __slots__ = ("span", "month", "day", "cents", "pattern", "known")

    def __init__(self, text="", span=None, month=None, day=None, cents=None):
        self.span = span  # (first, last) day numbers, when a year was given
        self.month, self.day = month, day  # in any year, when none was
        self.cents = cents
        self.pattern = spaced(words(text)) or None
        self.known = {}  # day number -> whether it is on this month (and day): thousands of things share a day

    def met_by(self, it):
        """Whether the thing is on this date, or of this amount."""
        if self.cents is not None:
            return it.cents == self.cents
        if not it.first:
            return False
        if self.span:
            return it.first <= self.span[1] and it.last >= self.span[0]
        if it.first == it.last:
            return self.on(it.first)
        return it.last - it.first >= YEAR_DAYS or any(self.on(n) for n in range(it.first, it.last + 1))

    def on(self, n):
        hit = self.known.get(n)
        if hit is None:
            day = date.fromordinal(n)
            hit = self.known[n] = day.month == self.month and (self.day is None or day.day == self.day)
        return hit


class Query:
    """What a query asks for. patterns are its words, each with a space before it, as things hold
    them; loose its dates and amounts."""

    __slots__ = ("patterns", "loose", "whole", "named")

    def __init__(self, patterns, loose, whole):
        self.patterns = patterns
        self.loose = loose
        self.whole = whole  # every word typed, in order, dates' and amounts' too
        self.named = "".join(patterns)  # the same without those

    def __bool__(self):
        return bool(self.patterns or self.loose)


def parse(text, today):
    """A Query from what was typed, on the day [today]."""
    text = GROUPED.sub(lambda m: m[0].replace(",", ""), text[:MAX_QUERY])
    tokens = [t for t in re.split(r"[\s,]+", text) if t][:MAX_WORDS]
    folded = [fold(t) for t in tokens] + ["", ""]
    patterns, loose, whole = [], [], []
    i = 0
    while i < len(tokens):
        found, taken = dated(folded, i, today)
        if not found:
            found, taken = amount(tokens[i]), 1
        if found:
            loose.append(found)
            whole += words(" ".join(tokens[i:i + taken]))
        else:
            mine = words(tokens[i])
            patterns += [" " + w for w in mine]
            whole += mine
        i += taken
    return Query(patterns, loose, spaced(whole))


def dated(folded, i, today):
    """(a Loose, how many tokens it takes) for a date starting at token [i], or (None, 1)."""
    t, nxt, after = folded[i], folded[i + 1], folded[i + 2]
    if t in ("today", "yesterday"):
        n = today.toordinal() - (t == "yesterday")
        return Loose(t, span=(n, n)), 1
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t) and is_year(t[:4]):
        span = span_of(int(t[:4]), int(t[5:7]), int(t[8:]))
        return (Loose(t, span=span), 1) if span != NO_SPAN else (None, 1)
    if re.fullmatch(r"\d{4}-\d{2}", t) and is_year(t[:4]) and 1 <= int(t[5:]) <= 12:
        return Loose(t, span=span_of(int(t[:4]), int(t[5:]))), 1
    if is_day(t) and nxt in MONTHS:
        year = int(after) if is_year(after) else None
        return on_date(" ".join(folded[i:i + (3 if year else 2)]), year, MONTHS[nxt], int(t)), 3 if year else 2
    if t in MONTHS:
        day = int(nxt) if is_day(nxt) else None
        rest = after if day else nxt
        year = int(rest) if is_year(rest) else None
        taken = 1 + bool(day) + bool(year)
        return on_date(" ".join(folded[i:i + taken]), year, MONTHS[t], day), taken
    if is_year(t):
        return Loose(t, span=span_of(int(t))), 1
    return None, 1


def on_date(text, year, month, day):
    if year:
        return Loose(text, span=span_of(year, month, day))
    return Loose(text, month=month, day=day)


def span_of(year, month=None, day=None):
    """The first and last day numbers of a year, a month or a day; NO_SPAN for a day there isn't."""
    try:
        first = date(year, month or 1, day or 1)
    except ValueError:
        return NO_SPAN
    if day:
        return first.toordinal(), first.toordinal()
    if month and month < 12:
        end = date(year, month + 1, 1)
    else:
        end = date(year + 1, 1, 1)
    return first.toordinal(), end.toordinal() - 1


def is_year(t):
    return bool(re.fullmatch(r"[0-9]{4}", t)) and 1900 <= int(t) <= 2200


def is_day(t):
    return bool(re.fullmatch(r"[0-9]{1,2}", t)) and 1 <= int(t) <= 31


def amount(token):
    """A Loose for a number with a decimal point or a currency sign, else None. With the sign it can
    only be an amount; without, "3.14" may as well be a version."""
    m = AMOUNT.fullmatch(token)
    if not m:
        return None
    sign, whole, part, after = m.groups()
    if part is None and not sign and not after:
        return None
    cents = int(whole) * 100 + int((part or "0").ljust(2, "0"))
    return Loose("" if sign or after else token, cents=cents)


# ---- matching and scoring ----------------------------------------------------------------------------


def matches(pool, query):
    """The places in [pool] of what the query's words may find. Its dates and amounts are left to
    score(): they are looked up thing by thing, and only in what the words have left."""
    hays = pool.hays
    long = sorted([p for p in query.patterns if len(p) > 2], key=len, reverse=True)
    if long:
        first, *rest = long
        hits = [i for i, h in enumerate(hays) if first in h]
        for p in rest:
            hits = [i for i in hits if p in hays[i]]
    else:
        hits = range(len(hays))
    items = pool.items
    for p in query.patterns:
        if len(p) == 2:
            hits = [i for i in hits if hays[i].find(p, 0, items[i].cut) >= 0]
    return hits


def likeness(it, text, count):
    """What the title's being like the typed words [text] is worth; [count] is how many there are."""
    if not text:
        return 0
    if it.hay.startswith(text, 0, it.cut):
        return 300 if it.cut == len(text) else 200
    if count < 2:
        return 0
    pos = 0
    for w in text[1:].split(" "):
        pos = it.hay.find(" " + w, pos, it.cut)
        if pos < 0:
            return 0
        pos += 1
    return 50


def score(it, query, today):
    """A thing's score for a query whose words it holds; None if a date or an amount doesn't match it."""
    hay, cut = it.hay, it.cut
    inside = outside = 0
    for p in query.patterns:
        if hay.find(p, 0, cut) >= 0:
            inside += 1
        else:
            outside += 1
    if query.loose:
        for token in query.loose:
            at = hay.find(token.pattern) if token.pattern else -1
            if 0 <= at < cut:
                inside += 1
            elif token.met_by(it):
                pass
            elif at >= 0:
                outside += 1
            else:
                return None
    points = 200 if not inside else 400 if outside else 600
    if inside:
        points += max(likeness(it, query.whole, query.whole.count(" ")),
                      likeness(it, query.named, len(query.patterns)) if query.loose else 0)
    return points + bonus(it, today)


def bonus(it, today):
    """What being opened by name, or the time it is, is worth."""
    if it.rank == NAMED:
        return 50
    if not it.day or it.rank == PLAIN:
        return 0
    ahead = it.day - today
    if it.rank == EVENT:
        return 150 if 0 <= ahead <= 7 else 100 if 7 < ahead <= 30 else 60 if -7 <= ahead < 0 else 0
    return 100 >> min(-ahead // 90, 7) if ahead < 0 else 100


FAR = 1 << 40  # minutes: further from now than any time there is


def find(pool, query, now, limit=5):
    """(how many match, [(score, Item)] for the best [limit])."""
    if not query:
        return 0, []
    items, today, clock = pool.items, now.toordinal(), minutes(now)
    rows = []
    for i in matches(pool, query):
        it = items[i]
        points = score(it, query, today)
        if points is not None:
            rows.append((-points, FAR if it.at is None else abs(it.at - clock), it.hay, it.id, i))
    best = heapq.nsmallest(limit, rows)
    return len(rows), [(-r[0], items[r[-1]]) for r in best]


def search(pools, query, now, limit=5):
    """[(source, how many, [(score, Item)])], the source with the best result first; [limit] is at least 1. [pools] is
    {source: Pool}; a source with nothing found is left out."""
    clock = minutes(now)
    groups = []
    for source, pool in pools.items():
        count, rows = find(pool, query, now, limit)
        if count:
            groups.append((source, count, rows))
    return sorted(groups, key=lambda g: standing(g[0], *g[2][0], clock))


def standing(source, points, it, clock):
    """What orders results from different sources: as within one, then the order of SOURCES."""
    return (-points, FAR if it.at is None else abs(it.at - clock), it.hay,
            SOURCES.index(source) if source in SOURCES else len(SOURCES), it.id)


def top(groups, now):
    """["source:id"] of the best TOP results of search()'s groups, at most TOP_EACH from one source."""
    clock = minutes(now)
    rows = [(source, points, it) for source, _, found in groups for points, it in found[:TOP_EACH]]
    rows.sort(key=lambda r: standing(*r, clock))
    return [f"{source}:{it.id}" for source, _, it in rows[:TOP]]


# ---- what to draw bold ---------------------------------------------------------------------------------


def marks(title, query):
    """The spans of [title] the query matched, as [start, end) pairs in UTF-16 units, which is how the
    pages, the panel and the phone count characters: an emoji is two."""
    hay, starts, ends = [], [], []
    unit = 0
    inside = False  # in a word
    for c in title[:MAX_TITLE]:
        size = 2 if ord(c) > 0xFFFF else 1
        for f in fold(c):
            if f == "_" or not f.isalnum():
                inside = False
                continue
            if not inside:
                hay.append(" ")
                starts.append(unit)
                ends.append(unit)
                inside = True
            hay.append(f)
            starts.append(unit)
            ends.append(unit + size)
        unit += size
    hay = "".join(hay)
    spans = []
    for p in [*query.patterns, *(t.pattern for t in query.loose if t.pattern)]:
        at = hay.find(p)
        while at >= 0:
            spans.append((starts[at + 1], ends[at + len(p) - 1]))
            at = hay.find(p, at + 1)
    joined = []
    for start, end in sorted(spans):
        if joined and start <= joined[-1][1]:
            joined[-1][1] = max(joined[-1][1], end)
        else:
            joined.append([start, end])
    return joined
