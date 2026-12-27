#!/usr/bin/env python3
"""How far off a year of past forecasts was, by model and by way of blending them: what the rules in
server/hublib/wx_blend.py rest on.

    python3 tools/weather_history.py fetch <folder> <station> <lat> <lon> <first day> <last day>
    python3 tools/weather_history.py score <folder> <station> <hours from UTC>

`fetch` takes each model's forecasts as they stood one to seven days ahead (Open-Meteo's previous
runs) and what an airport reported (Iowa State's METAR archive), a month at a time and one request at
a time: Open-Meteo refuses several at once, and a long range takes it minutes. What is in the folder
already isn't asked for again, so one that stopped goes on where it was.

`score` goes by the place's own days, on one offset all year. Every correction and weight uses only
days already over when the forecast was made.
"""
import csv
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta

MODELS = ("ecmwf_ifs", "ecmwf_aifs025_single", "icon_seamless", "ukmo_seamless", "gfs_seamless")
LEADS = (1, 3, 5, 7)
RUNS = "https://previous-runs-api.open-meteo.com/v1/forecast"
METAR = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
WINDOW_DAYS = 30
PAUSE_S = 1.0
WET_MM = 1.0
LEARN = 30  # days a correction or a weight is worked out from


def get(url, tries=3):
    for left in range(tries - 1, -1, -1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "xrnhub"}), timeout=30) as r:
                return r.read()
        except (OSError, urllib.error.URLError) as e:
            if not left:
                raise SystemExit(f"stopped: {e}. Run it again later; what came is kept.")
            time.sleep(10)


def fetch(folder, station, lat, lon, first, last):
    os.makedirs(folder, exist_ok=True)
    first, last = date.fromisoformat(first), date.fromisoformat(last)
    path = os.path.join(folder, f"{station}.csv")
    if not os.path.exists(path):
        after = last + timedelta(days=1)
        body = get(METAR + "?" + urllib.parse.urlencode([
            ("station", station), ("data", "tmpf"), ("data", "wxcodes"), ("year1", first.year), ("month1", first.month),
            ("day1", first.day), ("year2", after.year), ("month2", after.month), ("day2", after.day), ("tz", "Etc/UTC"),
            ("format", "onlycomma"), ("latlon", "no"), ("missing", "M"), ("trace", "T"), ("report_type", 3), ("report_type", 4)]))
        with open(path, "wb") as f:
            f.write(body)
    hourly = [f"temperature_2m_previous_day{n}" for n in LEADS] + [f"precipitation_previous_day{n}" for n in LEADS]
    day = first
    while day <= last:
        end = min(day + timedelta(days=WINDOW_DAYS - 1), last)
        path = os.path.join(folder, f"{station}.{day}.json")
        if not os.path.exists(path):
            body = get(RUNS + "?" + urllib.parse.urlencode({
                "latitude": lat, "longitude": lon, "start_date": day, "end_date": end, "timezone": "GMT",
                "models": ",".join(MODELS), "hourly": ",".join(hourly)}))
            json.loads(body)["hourly"]
            with open(path, "wb") as f:
                f.write(body)
            print(day, len(body), flush=True)
            time.sleep(PAUSE_S)
        day = end + timedelta(days=1)


def load(folder, station, offset):
    """{day: (high, low, wet)} as measured, and {lead: {model: {day: (high, low, mm)}}} as forecast."""
    seen, rain = {}, defaultdict(bool)
    with open(os.path.join(folder, f"{station}.csv"), newline="") as f:
        for row in csv.DictReader(f):
            stamp = row["valid"].replace(" ", "T")
            hour = stamp[:13] + ":00"
            if stamp.endswith(":00") and row["tmpf"] != "M":
                seen[hour] = (float(row["tmpf"]) - 32) / 1.8
            codes = row["wxcodes"]
            rain[hour] |= any(c in codes for c in ("RA", "DZ", "SH", "TS")) and not codes.startswith("VC")
    times, columns = [], defaultdict(list)
    for name in sorted(n for n in os.listdir(folder) if n.startswith(station + ".2") and n.endswith(".json")):
        with open(os.path.join(folder, name)) as f:
            block = json.load(f)["hourly"]
        times += block.pop("time")
        for key, values in block.items():
            columns[key] += values
    local = [(datetime.fromisoformat(t) + timedelta(hours=offset)).date() for t in times]
    temps, wet = defaultdict(list), defaultdict(bool)
    for t, day in zip(times, local):
        if t in seen:
            temps[day].append(seen[t])
            wet[day] |= rain[t]
    measured = {d: (max(v), min(v), wet[d]) for d, v in temps.items() if len(v) >= 22}
    made = {}
    for lead in LEADS:
        made[lead] = {}
        for model in MODELS:
            degrees, mm = defaultdict(list), defaultdict(float)
            for i, day in enumerate(local):
                t = columns[f"temperature_2m_previous_day{lead}_{model}"][i]
                p = columns[f"precipitation_previous_day{lead}_{model}"][i]
                if t is not None and times[i] in seen:
                    degrees[day].append(t)
                mm[day] += p or 0
            made[lead][model] = {d: (max(v), min(v), mm[d]) for d, v in degrees.items() if len(v) >= 22}
    return measured, made


def blends(values, past):
    """Each way of making one figure from the models' [values] (by model); [past] gives the errors
    (forecast less measured) of the last LEARN days, by model."""
    given = list(values.values())
    mean = statistics.fmean(given)
    out = {"mean": mean, "median": statistics.median(given)}
    if len(given) > 2:
        out["trimmed"] = statistics.fmean(sorted(given)[1:-1])
    if all(len(past[m]) >= LEARN // 2 for m in values):
        bias = {m: statistics.fmean(past[m]) for m in values}
        weight = {m: 1 / (statistics.fmean(abs(e) for e in past[m]) + 0.3) ** 2 for m in values}
        left = {m: 1 / (statistics.fmean(abs(e - bias[m]) for e in past[m]) + 0.3) ** 2 for m in values}
        out["corrected"] = statistics.fmean(values[m] - bias[m] for m in values)
        out["half corrected"] = statistics.fmean(values[m] - bias[m] / 2 for m in values)
        out["weighted"] = sum(values[m] * weight[m] for m in values) / sum(weight.values())
        out["weighted+corrected"] = sum((values[m] - bias[m]) * left[m] for m in values) / sum(left.values())
    return out


def score(folder, station, offset):
    measured, made = load(folder, station, int(offset))
    print(f"{station}: {len(measured)} days measured, {sum(w for _, _, w in measured.values())} wet")
    for lead in LEADS:
        models = [m for m in MODELS if len(made[lead][m]) > 100]
        days = sorted(d for d in measured if all(d in made[lead][m] for m in models))
        print(f"\n{lead} day{'s' * (lead > 1)} ahead, {len(days)} days")
        for which, label in ((0, "high"), (1, "low")):
            errors = defaultdict(dict)
            for i, day in enumerate(days):
                truth = measured[day][which]
                values = {m: made[lead][m][day][which] for m in models}
                done = [d for d in days[max(0, i - LEARN - lead):i] if d <= day - timedelta(days=lead)]
                past = {m: [made[lead][m][d][which] - measured[d][which] for d in done] for m in models}
                for name, value in {**values, **blends(values, past)}.items():
                    errors[name][day] = value - truth
            shared = set.intersection(*(set(e) for e in errors.values()))
            print(f"  {label} ({len(shared)} days)")
            for name, e in sorted(errors.items(), key=lambda kv: statistics.fmean(abs(kv[1][d]) for d in shared)):
                off = [e[d] for d in shared]
                print(f"    {name:22}{statistics.fmean(map(abs, off)):5.2f}  bias {statistics.fmean(off):+5.2f}"
                      f"  over 3°: {100 * sum(abs(x) > 3 for x in off) / len(off):3.0f}%")
        right = {m: sum((made[lead][m][d][2] >= WET_MM) == measured[d][2] for d in days) for m in models}
        right["mean"] = sum((statistics.fmean(made[lead][m][d][2] for m in models) >= WET_MM) == measured[d][2] for d in days)
        right["most models"] = sum((sum(made[lead][m][d][2] >= WET_MM for m in models) * 2 > len(models)) == measured[d][2]
                                   for d in days)
        print("  wet or dry right: " + ", ".join(f"{m} {100 * n / len(days):.0f}%" for m, n in right.items()))


if __name__ == "__main__":
    ways = {"fetch": (fetch, 6), "score": (score, 3)}
    if len(sys.argv) < 2 or sys.argv[1] not in ways or len(sys.argv) - 2 != ways[sys.argv[1]][1]:
        raise SystemExit(__doc__)
    ways[sys.argv[1]][0](*sys.argv[2:])
