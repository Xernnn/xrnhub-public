"""One forecast out of several models' (wx_sources.models_of), with how far they disagree.

Over a year at Sydney's airport (tools/weather_history.py, December 2025 to December 2026) tomorrow's
high was off by 1.45° from ECMWF alone, 0.99° from the five models' average, and 0.89° once each model
was put right by what it had been off by over the last 30 days; a week ahead, 2.5°, 2.0° and 1.85°.
Hanoi's gained much the same, and weighting the better models more was worth 0.04° at most. So each
model is put right first, where a station measures what it was off by (wx_score), and then they
count the same.

A day's high is the average of each model's own high, not the highest of the averaged hours: models
put the afternoon's peak at different hours, and averaging those first flattens it. The hours are
then moved to meet the day's high and low, so a page never shows 28° for the day over hours that
stop at 26°.
"""
import math
import statistics
from datetime import datetime, timedelta, timezone

FADE_H = 24  # a model whose forecast ends is let go over its last day, not dropped at once
WET_MM = 0.2
WET_CHANCE = 40
DAY_WET_MM = 1.0
DAY_FROM, DAY_TO = 6, 21  # the hours a day's picture is of
MOST_MOVED = 6.0  # degrees an hour may be moved to meet the day's high or low

THUNDER = {95, 96, 99}
SNOW = {71, 73, 75, 77, 85, 86}
SHOWERS = {80, 81, 82}
DRIZZLE = {51, 53, 55, 56, 57}
RAIN = {61, 63, 65, 66, 67}
FOG = {45, 48}


def weights(fields):
    """How much one model counts at each hour: 1, falling to nothing over its last day when it ends early."""
    temps = fields["temp"]
    last = max((i for i, t in enumerate(temps) if t is not None), default=-1)
    ends = last < len(temps) - 1
    return [0.0 if t is None else min(1.0, (last + 1 - i) / FADE_H) if ends else 1.0 for i, t in enumerate(temps)]


def average(pairs):
    """The weighted average of (figure, weight) pairs that have a figure, or None."""
    pairs = [(v, w) for v, w in pairs if v is not None and w > 0]
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total else None


def direction(pairs):
    """Where the wind comes from, averaged as arrows as long as the wind is strong: 350° and 10° make 0°."""
    east = sum(math.sin(math.radians(d)) * s * w for d, s, w in pairs)
    north = sum(math.cos(math.radians(d)) * s * w for d, s, w in pairs)
    return None if math.hypot(east, north) < 1e-6 else round(math.degrees(math.atan2(east, north))) % 360


def share(codes, kinds):
    """How much of the weight in [codes], (code, weight) pairs, is on one of [kinds]."""
    total = sum(w for _, w in codes)
    return sum(w for c, w in codes if c in kinds) / total if total else 0.0


def wet_code(codes, mm):
    """The WMO code for rain of [mm] in an hour, of the kind most of the wet models say."""
    wet = [(c, w) for c, w in codes if c >= 51]
    if share(wet, SNOW) > 0.5:
        return 71 if mm < 0.5 else 73 if mm < 2 else 75
    if share(codes, THUNDER) >= 0.4:
        return 95
    if share(wet, SHOWERS) > 0.5:
        return 80 if mm < 2 else 81 if mm < 7 else 82
    if mm < 0.3 and share(wet, DRIZZLE) >= 0.5:
        return 51
    return 61 if mm < 2 else 63 if mm < 7 else 65


def dry_code(codes, cloud):
    if share(codes, FOG) >= 0.5:
        return 45
    if cloud is None:
        return None
    return 0 if cloud < 15 else 1 if cloud < 40 else 2 if cloud < 75 else 3


def hours_of(doc):
    """Each hour blended, one dict an hour with the fields of wx_sources.HOURLY and `at` (epoch s)."""
    models = doc["models"]
    weight = {m: weights(f) for m, f in models.items()}
    out = []
    for i, at in enumerate(doc["times"]):
        hour = {"at": at}
        for field in ("temp", "feels", "dew", "humidity", "mm", "rain", "cloud", "windKmh", "gustKmh", "pressureHpa", "uv"):
            hour[field] = average([(f[field][i], weight[m][i]) for m, f in models.items()])
        # A gust is never less than the wind, which it can come out as where a model gives no gusts.
        if hour["gustKmh"] is not None and hour["windKmh"] is not None:
            hour["gustKmh"] = max(hour["gustKmh"], hour["windKmh"])
        hour["windDir"] = direction([(f["windDir"][i], f["windKmh"][i], weight[m][i]) for m, f in models.items()
                                     if f["windDir"][i] is not None and f["windKmh"][i] is not None])
        codes = [(int(f["code"][i]), weight[m][i]) for m, f in models.items() if f["code"][i] is not None and weight[m][i] > 0]
        wet = (hour["mm"] or 0) >= WET_MM and ((hour["rain"] is None or hour["rain"] >= WET_CHANCE)
                                              or share(codes, set(range(51, 100))) >= 0.5)
        hour["code"] = wet_code(codes, hour["mm"]) if wet else dry_code(codes, hour["cloud"])
        out.append(hour)
    return out


def days_of(doc, hours, off=lambda model, ahead: (0.0, 0.0)):
    """Each whole day at the place: the models' highs and lows averaged, with the least and most any model
    gives (`highs`, `lows`), and each model's own for the score (`by`). [off] says how far off a model's
    highs and lows have been so many days ahead, which is taken away first; `by` stays as the model had it."""
    zone = timezone(timedelta(seconds=doc["offset"]))
    grouped = {}
    for i, at in enumerate(doc["times"]):
        grouped.setdefault(datetime.fromtimestamp(at, zone).date().isoformat(), []).append(i)
    days = []
    for day, spots in grouped.items():
        if len(spots) < 22:  # the first or last of the answer, cut short (a clock change leaves 23)
            continue
        by = {}
        for model, fields in doc["models"].items():
            temps = [fields["temp"][i] for i in spots]
            if None in temps:
                continue
            mm = [fields["mm"][i] for i in spots]
            chances = [fields["rain"][i] for i in spots if fields["rain"][i] is not None]
            by[model] = {"max": max(temps), "min": min(temps), "mm": None if None in mm else sum(mm),
                         "rain": max(chances) if chances else None}
        if not by:
            continue
        mine = [hours[i] for i in spots]
        daytime = [h for h in mine if DAY_FROM <= datetime.fromtimestamp(h["at"], zone).hour < DAY_TO]
        put_right = {m: off(m, len(days)) for m in by}
        highs = [b["max"] - put_right[m][0] for m, b in by.items()]
        lows = [b["min"] - put_right[m][1] for m, b in by.items()]
        mm = average([(b["mm"], 1) for b in by.values()])
        rain = average([(b["rain"], 1) for b in by.values()])
        uv = [h["uv"] for h in mine if h["uv"] is not None]
        days.append({
            "day": day, "max": statistics.fmean(highs), "min": statistics.fmean(lows),
            "highs": [min(highs), max(highs)], "lows": [min(lows), max(lows)], "mm": mm, "rain": rain,
            "code": day_code(daytime or mine, mm, rain), "uv": max(uv) if uv else None,
            "gustKmh": max((h["gustKmh"] for h in mine if h["gustKmh"] is not None), default=None),
            "by": by, "spots": spots,
        })
    return days


def day_code(hours, mm, rain):
    """The picture for a day: its rain when there's enough to plan around, else its cloud."""
    codes = [h["code"] for h in hours if h["code"] is not None]
    if not codes:
        return None
    if (mm or 0) >= DAY_WET_MM and (rain is None or rain >= WET_CHANCE):
        wet = [c for c in codes if c >= 51]
        if wet:
            return max(wet, key=lambda c: (c in THUNDER, wet.count(c), c))
    clouds = [h["cloud"] for h in hours if h["cloud"] is not None]
    if codes.count(45) * 2 > len(codes):
        return 45
    return dry_code([], statistics.fmean(clouds)) if clouds else max(set(codes), key=codes.count)


def meet(hours, days):
    """Moves the hours' temperatures (and how warm they feel) so each day's hours reach its high and low. What
    an hour is moved by runs straight from one of those hours to the next, so nothing jumps at midnight."""
    pins = []
    for day in days:
        temps = [(hours[i]["temp"], i) for i in day["spots"] if hours[i]["temp"] is not None]
        if not temps:
            continue
        for (temp, i), wanted in ((min(temps), day["min"]), (max(temps), day["max"])):
            if wanted is not None:
                pins.append((i, max(-MOST_MOVED, min(MOST_MOVED, wanted - temp))))
    pins.sort()
    if not pins:
        return
    k = 0
    for i, hour in enumerate(hours):
        while k + 1 < len(pins) and pins[k + 1][0] <= i:
            k += 1
        (a, by), (b, to) = pins[k], pins[min(k + 1, len(pins) - 1)]
        moved = by if i <= a or a == b else by + (to - by) * (i - a) / (b - a)
        for field in ("temp", "feels"):
            if hour[field] is not None:
                hour[field] += moved
    # The hour beside the peak can pass it by a little, moved nearly as much.
    for day in days:
        for i in day["spots"]:
            if hours[i]["temp"] is not None:
                hours[i]["temp"] = max(day["min"], min(day["max"], hours[i]["temp"]))


def at_moment(hours, now_s):
    """The hours' figures at [now_s], between the hour before and the one after; None outside them."""
    for a, b in zip(hours, hours[1:]):
        if a["at"] <= now_s < b["at"]:
            part = (now_s - a["at"]) / (b["at"] - a["at"])
            found = dict(a)
            for field in ("temp", "feels", "dew", "humidity", "windKmh", "gustKmh", "pressureHpa", "uv", "cloud"):
                if a[field] is not None and b[field] is not None:
                    found[field] = a[field] + (b[field] - a[field]) * part
            return found
    return None
