#!/usr/bin/env python3
"""Builds the made-up sample data in this folder.

The site, pages, numbers and the "update" dates are all invented. They are
shaped so the report has something to find:

- /guides/   most pages lose 2 to 4 positions during the rollout (an update hit)
- /reviews/  steady
- /shop/     loses impressions every March, last year too (seasonal demand)
- /blog/     two posts keep their positions but lose clicks per view (SERP change)

    python examples/make_sample.py
"""
import csv
import datetime as dt
import math
import random
from pathlib import Path

HERE = Path(__file__).parent
SITE = "https://www.example.com"
START, END = dt.date(2026, 3, 5), dt.date(2026, 3, 19)   # sample rollout
FIRST, LAST = dt.date(2025, 2, 1), dt.date(2026, 4, 30)

PAGES = [
    # path, base impressions/day, base position, group
    ("/guides/how-to-pick-a-tent/", 900, 3.2, "hit"),
    ("/guides/sleeping-bag-temperature-ratings/", 700, 2.6, "hit"),
    ("/guides/layering-for-cold-hikes/", 520, 4.1, "hit"),
    ("/guides/water-filter-vs-purifier/", 480, 3.8, "hit"),
    ("/guides/trail-shoe-sizing/", 410, 5.0, "hit"),
    ("/guides/first-overnight-hike-checklist/", 380, 2.9, "steady"),
    ("/guides/camp-stove-fuel-types/", 260, 6.2, "hit"),
    ("/reviews/best-budget-tents/", 650, 4.4, "steady"),
    ("/reviews/best-headlamps/", 520, 3.5, "steady"),
    ("/reviews/best-trekking-poles/", 430, 5.1, "steady"),
    ("/reviews/best-camp-chairs/", 300, 6.0, "steady"),
    ("/reviews/best-rain-jackets/", 280, 4.9, "steady"),
    ("/shop/tents/", 600, 2.1, "seasonal"),
    ("/shop/sleeping-bags/", 450, 2.4, "seasonal"),
    ("/shop/stoves/", 220, 3.0, "seasonal"),
    ("/shop/", 380, 1.4, "steady"),
    ("/blog/what-is-a-footprint/", 700, 1.8, "ctr"),
    ("/blog/how-long-do-tents-last/", 560, 2.2, "ctr"),
    ("/blog/packing-list-weekend/", 240, 4.6, "steady"),
    ("/blog/new-trail-maps-2026/", 0, 3.0, "new"),
    ("/", 520, 1.2, "steady"),
    ("/about/", 40, 1.1, "steady"),
]

QUERIES = {
    "/guides/how-to-pick-a-tent/": ["how to pick a tent", "tent buying guide"],
    "/shop/tents/": ["buy tent online", "pinequill tents"],
    "/blog/what-is-a-footprint/": ["what is a tent footprint", "tent footprint meaning"],
    "/": ["pinequill", "pinequill outdoor"],
    "/reviews/best-budget-tents/": ["best budget tent", "cheap tents"],
}


def ctr_at(pos):
    return 0.32 * math.exp(-0.38 * (pos - 1))


def ramp(d):
    if d < START:
        return 0.0
    if d > END:
        return 1.0
    return (d - START).days / (END - START).days


def season(d):
    # camping demand dips in March, recovers in April (both years)
    doy = d.timetuple().tm_yday
    return 1.0 - 0.32 * math.exp(-((doy - 80) / 14.0) ** 2)


def day_rows(rng):
    rows = []
    d = FIRST
    while d <= LAST:
        weekday = 1.08 if d.weekday() >= 5 else 0.97
        for path, base, pos0, group in PAGES:
            if group == "new" and d <= END:
                continue
            impr = (base or 300) * weekday * rng.uniform(0.9, 1.1)
            pos = pos0 + rng.uniform(-0.3, 0.3)
            cfac = 1.0
            if group == "hit":
                pos += ramp(d) * (2.0 + (len(path) % 3))
                impr *= 1 - 0.25 * ramp(d)
            elif group == "seasonal":
                impr *= season(d)
            elif group == "ctr":
                cfac = 1 - 0.45 * ramp(d)
            impr = round(impr)
            clicks = round(impr * ctr_at(pos) * cfac * rng.uniform(0.9, 1.1))
            rows.append((d.isoformat(), SITE + path, clicks, impr, round(pos, 2)))
        d += dt.timedelta(days=1)
    return rows


def write_daily(rows):
    with open(HERE / "sample-daily.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "page", "clicks", "impressions", "position"])
        w.writerows(rows)


def write_compare(rows):
    """Mimics the Pages.csv from the Performance report in Compare mode."""
    before = (START - dt.timedelta(days=28), START - dt.timedelta(days=1))
    after = (END + dt.timedelta(days=1), END + dt.timedelta(days=28))
    acc = {}
    for d, page, c, i, p in rows:
        day = dt.date.fromisoformat(d)
        for side, (lo, hi) in (("a", after), ("b", before)):
            if lo <= day <= hi:
                a = acc.setdefault(page, {"a": [0, 0, 0.0], "b": [0, 0, 0.0]})[side]
                a[0] += c
                a[1] += i
                a[2] += p * i
    lab = lambda w: "%s - %s" % (w[0].strftime("%-m/%-d/%y"), w[1].strftime("%-m/%-d/%y"))
    la, lb = lab(after), lab(before)
    with open(HERE / "sample-compare-pages.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Top pages", la + " Clicks", lb + " Clicks", la + " Impressions", lb + " Impressions",
                    la + " CTR", lb + " CTR", la + " Position", lb + " Position"])
        for page, s in sorted(acc.items(), key=lambda kv: -kv[1]["a"][0]):
            out = [page, s["a"][0], s["b"][0], s["a"][1], s["b"][1]]
            for side in ("a", "b"):
                out.append("%.2f%%" % (100 * s[side][0] / s[side][1]) if s[side][1] else "0%")
            for side in ("a", "b"):
                out.append("%.1f" % (s[side][2] / s[side][1]) if s[side][1] else "")
            w.writerow(out)


def write_queries(rng):
    """Small daily page + query file to show the query table and the brand split."""
    with open(HERE / "sample-daily-queries.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "page", "query", "clicks", "impressions", "position"])
        d = START - dt.timedelta(days=35)
        while d <= LAST:
            for path, queries in QUERIES.items():
                group = next(g for p, _, _, g in PAGES if p == path)
                pos0 = next(p0 for p, _, p0, _ in PAGES if p == path)
                for n, q in enumerate(queries):
                    impr = round(rng.uniform(60, 90) * (1.6 if n == 0 else 1.0))
                    pos = pos0 + rng.uniform(-0.3, 0.3)
                    cfac = 1.0
                    if group == "hit":
                        pos += 3 * ramp(d)
                    elif group == "seasonal":
                        impr = round(impr * season(d))
                    elif group == "ctr":
                        cfac = 1 - 0.45 * ramp(d)
                    clicks = round(impr * ctr_at(pos) * cfac)
                    w.writerow([d.isoformat(), SITE + path, q, clicks, impr, round(pos, 2)])
            d += dt.timedelta(days=1)


if __name__ == "__main__":
    rng = random.Random(7)
    rows = day_rows(rng)
    write_daily(rows)
    write_compare(rows)
    write_queries(random.Random(11))
    print("Wrote sample-daily.csv (%d rows), sample-compare-pages.csv, sample-daily-queries.csv" % len(rows))
