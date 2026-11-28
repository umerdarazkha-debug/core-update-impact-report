#!/usr/bin/env python3
"""Core update impact report.

Reads Google Search Console data from before and after a Google core update,
compares the two periods page by page (and query by query when queries are in
the file), sorts every change into a likely cause and writes one offline HTML
report plus CSV files.

Daily export (one row per date and page, optionally per query):

    python report.py daily.csv --start 2026-03-05 --end 2026-03-19 --out report/

Search Console "Compare" export (the Pages.csv or Queries.csv you download
from the Performance report with two date ranges):

    python report.py Pages.csv --out report/

Standard library only. Python 3.9+.
"""
import argparse
import csv
import datetime as dt
import html
import io
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

VERSION = "1.0.0"

ALIASES = {
    "date": ["date", "datadate", "day"],
    "page": ["page", "pages", "toppages", "landingpage", "url", "address", "pageurl"],
    "query": ["query", "queries", "topqueries", "keyword", "searchquery", "searchterm"],
    "clicks": ["clicks", "click", "urlclicks", "totalclicks"],
    "impressions": ["impressions", "impression", "impr", "urlimpressions"],
    "position": ["position", "averageposition", "avgposition", "avgpos", "pos"],
    "sum_position": ["sumposition"],
}

CAUSES = {
    "ranking_loss": ("Ranking loss", "Average position dropped by a place or more. This is what a core update hit usually looks like."),
    "demand_loss": ("Fewer searches", "Positions held but impressions fell. People searched less: season, news cycle or a trend ending."),
    "ctr_loss": ("Fewer clicks per view", "Positions and impressions held but clicks fell. Look at the results page: AI Overviews, ads, new SERP features or a worse snippet."),
    "ranking_gain": ("Ranking gain", "Average position improved by a place or more."),
    "demand_gain": ("More searches", "Positions held and impressions rose."),
    "ctr_gain": ("More clicks per view", "Positions and impressions held and clicks rose."),
    "steady": ("Steady", "Clicks moved less than the change threshold."),
    "new": ("New", "No clicks or impressions before the update."),
    "gone": ("Gone", "No clicks or impressions after the update. Check that the page still exists and is indexed."),
    "low": ("Too little data", "Below the minimum clicks in both periods, so not classified."),
}
LOSS = ("ranking_loss", "demand_loss", "ctr_loss", "gone")
GAIN = ("ranking_gain", "demand_gain", "ctr_gain", "new")


class InputError(Exception):
    pass


# ---------- reading files ----------

def decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def sniff_delimiter(text):
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    counts = {d: first.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=counts.get)
    return best if counts[best] else ","


def slug(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def num(value):
    """Parses 1,234 / 1.234,5 / 12% / empty. Returns float or None."""
    if value is None:
        return None
    s = str(value).strip().replace(" ", "").replace(" ", "")
    if s in ("", "-", "--", "n/a", "N/A"):
        return None
    pct = s.endswith("%")
    s = s.rstrip("%")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) != 3:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return v / 100 if pct else v


def parse_date(s):
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%m/%d/%Y", "%d.%m.%Y", "%b %d, %Y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise InputError('Could not read the date "%s". Use YYYY-MM-DD.' % s)


def read_table(path):
    raw = Path(path).read_bytes()
    text = decode(raw)
    reader = csv.reader(io.StringIO(text), delimiter=sniff_delimiter(text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise InputError("The file %s has no data rows." % path)
    return rows[0], rows[1:]


def find_column(header, field):
    slugs = [slug(h) for h in header]
    for name in ALIASES[field]:
        if name in slugs:
            return slugs.index(name)
    return None


# ---------- compare export (two periods side by side) ----------

COMPARE_METRIC = re.compile(r"^(.*?)\s*(clicks|impressions|position|ctr)\s*$", re.I)


def period_days(label):
    """Guesses the length in days of a Search Console period label."""
    m = re.search(r"(\d+)\s*day", label, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+)\s*month", label, re.I)
    if m:
        return float(m.group(1)) * 30.44
    m = re.search(r"(\d+)\s*week", label, re.I)
    if m:
        return float(m.group(1)) * 7
    dates = date_range(label)
    if dates:
        return float((dates[1] - dates[0]).days + 1)
    return None


def date_range(label):
    parts = re.split(r"\s+(?:-|–|to)\s+", label.strip())
    if len(parts) != 2:
        return None
    out = []
    for p in parts:
        p = p.strip()
        d = None
        for fmt in ("%Y-%m-%d", "%m/%d/%y", "%m/%d/%Y", "%d/%m/%Y", "%b %d, %Y", "%d %b %Y", "%Y/%m/%d"):
            try:
                d = dt.datetime.strptime(p, fmt).date()
                break
            except ValueError:
                continue
        if d is None:
            return None
        out.append(d)
    return out if out[0] <= out[1] else None


def is_compare_export(header):
    labels = set()
    for h in header:
        m = COMPARE_METRIC.match(h.strip())
        if m and m.group(1).strip() and m.group(2).lower() == "clicks":
            labels.add(m.group(1).strip())
    return len(labels) >= 2


def read_compare(header, rows, swap=False):
    """Returns (kind, {key: {"before": metrics, "after": metrics}}, info)."""
    cols = defaultdict(dict)  # label -> metric -> index
    order = []
    for i, h in enumerate(header):
        m = COMPARE_METRIC.match(h.strip())
        if not m or not m.group(1).strip():
            continue
        label = m.group(1).strip()
        if label not in order:
            order.append(label)
        cols[label][m.group(2).lower()] = i
    labels = [l for l in order if "clicks" in cols[l]][:2]
    if len(labels) < 2:
        raise InputError("Could not find two Clicks columns for the two periods.")
    # Search Console puts the newer period first. Dates in the label win if present.
    after_label, before_label = labels[0], labels[1]
    ra, rb = date_range(after_label), date_range(before_label)
    if ra and rb and ra[0] < rb[0]:
        after_label, before_label = before_label, after_label
    elif re.search(r"previous|prior|earlier", after_label, re.I):
        after_label, before_label = before_label, after_label
    if swap:
        after_label, before_label = before_label, after_label
    dim = 0
    used = {i for l in labels for i in cols[l].values()}
    for i in range(len(header)):
        if i not in used:
            dim = i
            break
    days_b = period_days(before_label)
    days_a = period_days(after_label)
    if not days_b or not days_a:
        days_b = days_a = 1.0
    data = {}
    page_like = 0
    for r in rows:
        if dim >= len(r):
            continue
        key = r[dim].strip()
        if not key:
            continue
        if key.startswith("http"):
            page_like += 1
        item = {}
        for side, label, days in (("before", before_label, days_b), ("after", after_label, days_a)):
            c = cols[label]
            get = lambda f: num(r[c[f]]) if f in c and c[f] < len(r) else None
            item[side] = {
                "clicks": (get("clicks") or 0.0) / days,
                "impressions": (get("impressions") or 0.0) / days,
                "position": get("position"),
            }
        data[key] = item
    kind = "page" if page_like >= max(1, len(data) // 2) else "query"
    info = {
        "mode": "compare",
        "before_label": before_label,
        "after_label": after_label,
        "days_before": days_b,
        "days_after": days_a,
        "dimension": header[dim],
    }
    return kind, data, info


# ---------- daily export ----------

def read_daily(header, rows):
    idx = {f: find_column(header, f) for f in ALIASES}
    missing = [f for f in ("date", "clicks", "impressions") if idx[f] is None]
    if idx["page"] is None and idx["query"] is None:
        missing.append("page or query")
    if missing:
        raise InputError("Missing columns: %s. Columns found: %s" % (", ".join(missing), ", ".join(header)))
    out = []
    for r in rows:
        def cell(f):
            i = idx[f]
            return r[i] if i is not None and i < len(r) else ""
        try:
            d = parse_date(cell("date"))
        except InputError:
            continue
        clicks = num(cell("clicks")) or 0.0
        impr = num(cell("impressions")) or 0.0
        pos = num(cell("position"))
        if pos is None and idx["sum_position"] is not None:
            sp = num(cell("sum_position"))
            pos = (sp / impr + 1) if (sp is not None and impr) else None  # BigQuery is zero-based
        out.append({
            "date": d,
            "page": cell("page").strip() if idx["page"] is not None else "",
            "query": cell("query").strip() if idx["query"] is not None else "",
            "clicks": clicks,
            "impressions": impr,
            "position": pos,
        })
    if not out:
        raise InputError("No rows with a readable date.")
    return out, idx["page"] is not None, idx["query"] is not None


def windows(start, end, days, first, last):
    """Before and after windows around the rollout, weekday aligned."""
    before = (start - dt.timedelta(days=days), start - dt.timedelta(days=1))
    after_end = min(end + dt.timedelta(days=days), last)
    after_len = (after_end - end).days
    after_len -= after_len % 7
    if after_len < 7:
        raise InputError(
            "The data ends %s, less than 7 full days after the rollout ended (%s). "
            "Wait a week or pass an earlier --end." % (last, end))
    after = (end + dt.timedelta(days=1), end + dt.timedelta(days=after_len))
    if before[0] < first:
        blen = (start - first).days
        blen -= blen % 7
        if blen < 7:
            raise InputError("The data starts %s, less than 7 days before the rollout (%s)." % (first, start))
        before = (start - dt.timedelta(days=blen), start - dt.timedelta(days=1))
    return before, after


def aggregate(records, key, window):
    """Per-day averages for each key inside a window."""
    lo, hi = window
    ndays = (hi - lo).days + 1
    acc = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # clicks, impr, pos*impr, impr with pos
    for rec in records:
        if lo <= rec["date"] <= hi:
            k = key(rec)
            a = acc[k]
            a[0] += rec["clicks"]
            a[1] += rec["impressions"]
            if rec["position"] is not None and rec["impressions"]:
                a[2] += rec["position"] * rec["impressions"]
                a[3] += rec["impressions"]
    return {k: {"clicks": a[0] / ndays, "impressions": a[1] / ndays,
                "position": (a[2] / a[3]) if a[3] else None} for k, a in acc.items()}


def coverage(records, window):
    lo, hi = window
    have = {r["date"] for r in records if lo <= r["date"] <= hi}
    return len(have) / ((hi - lo).days + 1)


def pair(before, after):
    empty = {"clicks": 0.0, "impressions": 0.0, "position": None}
    return {k: {"before": before.get(k, empty), "after": after.get(k, empty)}
            for k in set(before) | set(after)}


# ---------- analysis ----------

def pct(a, b):
    if a == 0:
        return None if b == 0 else float("inf")
    return (b - a) / a


def classify(b, a, min_clicks, threshold, pos_move):
    if b["clicks"] < min_clicks and a["clicks"] < min_clicks:
        return "low"
    if b["clicks"] == 0 and b["impressions"] == 0:
        return "new"
    if a["clicks"] == 0 and a["impressions"] == 0:
        return "gone"
    dc = pct(b["clicks"], a["clicks"])
    if dc is not None and dc != float("inf") and abs(dc) < threshold:
        return "steady"
    down = a["clicks"] < b["clicks"]
    di = pct(b["impressions"], a["impressions"])
    pb, pa = b["position"], a["position"]
    if pb is not None and pa is not None:
        if down and pa - pb >= pos_move:
            return "ranking_loss"
        if not down and pb - pa >= pos_move:
            return "ranking_gain"
    # positions held: if impressions moved at least half as much as clicks, it is demand
    if di is not None and di != float("inf") and dc not in (None, float("inf")) and dc != 0 \
            and (di < 0) == down and di / dc >= 0.5:
        return "demand_loss" if down else "demand_gain"
    return "ctr_loss" if down else "ctr_gain"


def folder_of(url, depth):
    path = urlsplit(url).path if url.startswith("http") else url
    segs = [s for s in path.split("/") if s]
    dirs = segs if path.endswith("/") else segs[:-1]
    return "/" + "".join(s + "/" for s in dirs[:depth])


def rows_for(items, scale, min_clicks, threshold, pos_move):
    out = []
    for key, v in items.items():
        b, a = v["before"], v["after"]
        cause = classify(b, a, min_clicks / scale, threshold, pos_move)
        out.append({
            "key": key,
            "clicks_before": b["clicks"] * scale,
            "clicks_after": a["clicks"] * scale,
            "clicks_change": (a["clicks"] - b["clicks"]) * scale,
            "clicks_pct": pct(b["clicks"], a["clicks"]),
            "impr_before": b["impressions"] * scale,
            "impr_after": a["impressions"] * scale,
            "impr_pct": pct(b["impressions"], a["impressions"]),
            "pos_before": b["position"],
            "pos_after": a["position"],
            "cause": cause,
        })
    out.sort(key=lambda r: r["clicks_change"])
    return out


def is_brand(query, terms):
    q = query.lower()
    return any(t in q for t in terms)


def verdict(site, pages, folders, yoy):
    """Plain-language summary of what happened."""
    lines = []
    change = site["clicks_pct"]
    adjusted = change
    if yoy is not None and change is not None:
        adjusted = change - yoy
    if change is None:
        return "No clicks in the period before the update, so there is nothing to compare.", []
    headline_pct = adjusted if adjusted is not None else change
    lost = [p for p in pages if p["clicks_change"] < 0 and p["cause"] != "low"]
    total_loss = -sum(p["clicks_change"] for p in pages if p["clicks_change"] < 0)
    total_gain = sum(p["clicks_change"] for p in pages if p["clicks_change"] > 0)
    tracked = [p for p in pages if p["cause"] not in ("low",)]

    if headline_pct > -0.05 and headline_pct < 0.05:
        head = "No clear impact. Clicks per day moved %s." % fmt_pct(change)
    elif headline_pct >= 0.05:
        head = "You gained. Clicks per day rose %s." % fmt_pct(change)
    else:
        head = "You lost traffic. Clicks per day fell %s." % fmt_pct(change).lstrip("-+")
    if yoy is not None:
        lines.append("The same weeks last year moved %s, so the change beyond the usual season is about %s."
                     % (fmt_pct(yoy), fmt_pct(adjusted)))
        if change < -0.05 and adjusted > -0.03:
            lines.append("Most of this drop happened last year too. It looks seasonal, not like an update hit.")

    if total_loss > 0:
        top5 = sum(-p["clicks_change"] for p in pages[:5] if p["clicks_change"] < 0)
        share5 = top5 / total_loss
        biggest_folder = min(folders, key=lambda f: f["clicks_change"]) if folders else None
        fshare = (-biggest_folder["clicks_change"] / total_loss) if biggest_folder and biggest_folder["clicks_change"] < 0 else 0
        breadth = (sum(1 for p in tracked if p["cause"] in LOSS) / len(tracked)) if tracked else 0
        if fshare >= 0.5 and len(folders) > 1 and biggest_folder.get("lost_pages", 0) >= 3:
            lines.append("The loss is concentrated in %s, which accounts for %d%% of lost clicks across %d pages. "
                         "Compare that section with the rest of the site: content type, depth, freshness, "
                         "who wrote it." % (biggest_folder["key"], round(fshare * 100), biggest_folder["lost_pages"]))
        elif len(lost) <= 5:
            lines.append("Only %d page%s lost clicks. Start with %s." % (
                len(lost), "" if len(lost) == 1 else "s", "it" if len(lost) == 1 else "those"))
        elif share5 >= 0.6:
            lines.append("The loss is concentrated: the 5 biggest losing pages account for %d%% of all lost clicks. "
                         "Start with those pages." % round(share5 * 100))
        elif breadth >= 0.5:
            lines.append("The loss is broad: %d%% of pages with enough data lost clicks. A site-wide signal "
                         "(quality, trust, helpfulness) is more likely than one bad page." % round(breadth * 100))
        else:
            lines.append("The loss is spread unevenly across pages and sections. Work down the check-first list.")
        by_cause = defaultdict(float)
        for p in pages:
            if p["clicks_change"] < 0:
                by_cause[p["cause"]] += -p["clicks_change"]
        main = max(by_cause, key=by_cause.get)
        lines.append("Biggest cause of lost clicks: %s (%d%% of them). %s"
                     % (CAUSES[main][0].lower(), round(by_cause[main] / total_loss * 100), CAUSES[main][1]))
    if total_loss > 0 and total_gain / total_loss >= 0.01:
        lines.append("Pages that gained added back %d%% of what the losing pages lost."
                     % round(min(total_gain / total_loss, 9.99) * 100))
    return head, lines


def fmt_pct(v):
    if v is None:
        return "n/a"
    if v == float("inf"):
        return "new"
    return "%+.0f%%" % (v * 100) if abs(v) >= 0.01 or v == 0 else "%+.1f%%" % (v * 100)


def fmt_num(v):
    if v is None:
        return ""
    if v == 0:
        return "0"
    return "{:,.0f}".format(v) if abs(v) >= 10 else "{:,.1f}".format(v)


def fmt_pos(v):
    return "" if v is None else "%.1f" % v


# ---------- output ----------

def write_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(fields)
        for r in rows:
            w.writerow([csv_value(r.get(k)) for k in fields])


def csv_value(v):
    if isinstance(v, float):
        if v == float("inf"):
            return "new"
        return round(v, 4)
    return "" if v is None else v


CSS = """
:root{--bg:#f7f7f8;--card:#fff;--ink:#17181c;--muted:#5d6170;--line:#e4e5ea;--bad:#c4361f;--good:#1f7a4d;--accent:#2f5bd3;--shade:#2f5bd31a}
@media (prefers-color-scheme:dark){:root{--bg:#121316;--card:#1b1c21;--ink:#eceef3;--muted:#a0a4b2;--line:#2c2e36;--bad:#ff7a63;--good:#5fd39a;--accent:#7d9cff;--shade:#7d9cff26}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:28px 16px 60px}h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:34px 0 10px}
.sub{color:var(--muted);margin:0 0 20px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin-bottom:14px}
.verdict{font-size:20px;font-weight:650;margin:0 0 8px}.verdict+ul{margin:0;padding-left:20px}.verdict+ul li{margin:4px 0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:14px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}.kpi b{display:block;font-size:24px}.kpi span{color:var(--muted);font-size:13px}
.bad{color:var(--bad)}.good{color:var(--good)}.muted{color:var(--muted)}
.scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:12px}
table{border-collapse:collapse;width:100%;font-size:13.5px}th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{position:sticky;top:0;background:var(--card);color:var(--muted);font-weight:600}td:first-child,th:first-child{text-align:left;white-space:normal;word-break:break-all;min-width:220px}
tr:last-child td{border-bottom:0}.tag{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;border:1px solid var(--line);white-space:nowrap}
.tag.ranking_loss,.tag.gone{border-color:var(--bad);color:var(--bad)}.tag.ranking_gain,.tag.new{border-color:var(--good);color:var(--good)}
.legend{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:8px 18px;font-size:13.5px}.legend p{margin:0}
svg text{fill:var(--muted);font-size:11px}footer{margin-top:40px;color:var(--muted);font-size:12.5px}
"""


def svg_chart(series, rollout, before, after, last_year=None):
    """Daily clicks line with the rollout shaded and the two windows marked."""
    if not series:
        return ""
    days = sorted(series)
    w, h, pl, pr, pt, pb = 1000, 240, 46, 12, 14, 26
    top = max(max(series.values()), max(last_year.values()) if last_year else 0) or 1
    span = max(1, (days[-1] - days[0]).days)
    x = lambda d: pl + (d - days[0]).days / span * (w - pl - pr)
    y = lambda v: pt + (1 - v / top) * (h - pt - pb)
    parts = ['<svg viewBox="0 0 %d %d" width="100%%" role="img" aria-label="Clicks per day">' % (w, h)]
    for lo, hi, op in ((before[0], before[1], "0.5"), (after[0], after[1], "0.5"), (rollout[0], rollout[1], "1")):
        lo2, hi2 = max(lo, days[0]), min(hi, days[-1])
        if lo2 <= hi2:
            parts.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="var(--shade)" opacity="%s"/>'
                         % (x(lo2), pt, max(2, x(hi2) - x(lo2)), h - pt - pb, op))
    for frac in (0, 0.5, 1):
        yy = y(top * frac)
        parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--line)"/>' % (pl, w - pr, yy, yy))
        parts.append('<text x="%d" y="%.1f" text-anchor="end">%s</text>' % (pl - 6, yy + 4, fmt_num(top * frac)))
    if last_year:
        pts = " ".join("%.1f,%.1f" % (x(d), y(v)) for d, v in sorted(last_year.items()) if days[0] <= d <= days[-1])
        parts.append('<polyline points="%s" fill="none" stroke="var(--muted)" stroke-width="1" stroke-dasharray="3 3"/>' % pts)
    pts = " ".join("%.1f,%.1f" % (x(d), y(series[d])) for d in days)
    parts.append('<polyline points="%s" fill="none" stroke="var(--accent)" stroke-width="1.6"/>' % pts)
    for d, label in ((before[0], "before"), (rollout[0], "rollout"), (after[0], "after")):
        if days[0] <= d <= days[-1]:
            parts.append('<text x="%.1f" y="%d">%s</text>' % (x(d) + 3, h - 8, label))
    parts.append("</svg>")
    return "".join(parts)


def short(key):
    """Shows the path for full URLs so tables stay readable. CSVs keep the full URL."""
    if key.startswith("http"):
        parts = urlsplit(key)
        return parts.path + ("?" + parts.query if parts.query else "") or "/"
    return key


def table(rows, kind, limit):
    e = html.escape
    head = ("<tr><th>%s</th><th>Clicks before</th><th>Clicks after</th><th>Change</th><th>%%</th>"
            "<th>Impr. %%</th><th>Pos. before</th><th>Pos. after</th><th>Likely cause</th></tr>" % e(kind))
    body = []
    for r in rows[:limit]:
        cls = "bad" if r["clicks_change"] < 0 else ("good" if r["clicks_change"] > 0 else "")
        body.append(
            "<tr><td>%s</td><td>%s</td><td>%s</td><td class='%s'>%s</td><td class='%s'>%s</td><td>%s</td>"
            "<td>%s</td><td>%s</td><td><span class='tag %s'>%s</span></td></tr>" % (
                e(short(r["key"])), fmt_num(r["clicks_before"]), fmt_num(r["clicks_after"]), cls,
                ("+" if r["clicks_change"] > 0 else "") + fmt_num(r["clicks_change"]), cls, fmt_pct(r["clicks_pct"]),
                fmt_pct(r["impr_pct"]), fmt_pos(r["pos_before"]), fmt_pos(r["pos_after"]),
                r["cause"], e(CAUSES[r["cause"]][0])))
    more = ""
    if len(rows) > limit:
        more = "<p class='muted' style='padding:0 12px'>Showing %d of %d. All rows are in the CSV.</p>" % (limit, len(rows))
    return "<div class='scroll'><table>%s%s</table>%s</div>" % (head, "".join(body), more)


def render(ctx):
    e = html.escape
    site = ctx["site"]
    kpi = lambda big, small, cls="": "<div class='kpi'><b class='%s'>%s</b><span>%s</span></div>" % (cls, big, e(small))
    cls = "bad" if (site["clicks_pct"] or 0) < 0 else "good"
    k = [
        kpi(fmt_pct(site["clicks_pct"]), "clicks per day, after vs before", cls),
        kpi(fmt_pct(site["impr_pct"]), "impressions per day"),
        kpi("%s → %s" % (fmt_pos(site["pos_before"]) or "n/a", fmt_pos(site["pos_after"]) or "n/a"), "average position"),
    ]
    if ctx["yoy"] is not None:
        k.append(kpi(fmt_pct(ctx["yoy"]), "same weeks last year"))
    if ctx.get("brand"):
        b = ctx["brand"]
        k.append(kpi(fmt_pct(b["nonbrand_pct"]), "non-brand query clicks", "bad" if (b["nonbrand_pct"] or 0) < 0 else "good"))
        k.append(kpi(fmt_pct(b["brand_pct"]), "brand query clicks"))
    parts = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>",
             "<meta name='viewport' content='width=device-width,initial-scale=1'>",
             "<title>Core update impact report</title><style>%s</style></head><body><main>" % CSS,
             "<h1>Core update impact report</h1><p class='sub'>%s</p>" % e(ctx["period_text"]),
             "<div class='card'><p class='verdict'>%s</p><ul>%s</ul></div>" % (
                 e(ctx["head"]), "".join("<li>%s</li>" % e(l) for l in ctx["lines"])),
             "<div class='kpis'>%s</div>" % "".join(k)]
    if ctx.get("chart"):
        parts.append("<h2>Clicks per day</h2><div class='card'>%s<p class='muted' style='margin:6px 0 0;font-size:13px'>"
                     "Shaded: the before window, the rollout (darker) and the after window. %s</p></div>"
                     % (ctx["chart"], "Dashed: the same days a year earlier." if ctx.get("has_ly") else ""))
    if ctx["check_first"]:
        parts.append("<h2>Check these first</h2><p class='sub'>The pages that lost the most clicks, with the likely cause.</p>")
        parts.append(table(ctx["check_first"], ctx["kind_label"], 15))
    if ctx["folders"]:
        parts.append("<h2>By section</h2>")
        parts.append(table(ctx["folders"], "Section", 50))
    parts.append("<h2>All %ss</h2>" % ctx["kind_label"].lower())
    parts.append(table(ctx["items"], ctx["kind_label"], 300))
    if ctx.get("queries"):
        parts.append("<h2>Queries</h2>")
        parts.append(table(ctx["queries"], "Query", 200))
    parts.append("<h2>How causes are decided</h2><div class='card legend'>%s</div>" % "".join(
        "<p><span class='tag %s'>%s</span> %s</p>" % (c, e(CAUSES[c][0]), e(CAUSES[c][1])) for c in CAUSES))
    parts.append("<footer>Made with core-update-impact-report %s. Numbers are per-day averages scaled to the "
                 "length of the after window, so periods of different length compare fairly. Correlation with an "
                 "update date is not proof that the update caused a change.</footer></main></body></html>" % VERSION)
    return "".join(parts)


# ---------- main ----------

def build(args):
    header, rows = read_table(args.input)
    terms = [t.strip().lower() for t in (args.brand or "").split(",") if t.strip()]
    ctx = {"yoy": None, "chart": None, "has_ly": False, "brand": None, "queries": None}
    if is_compare_export(header):
        kind, data, info = read_compare(header, rows, swap=args.swap)
        scale = info["days_after"]
        items = rows_for(data, scale, args.min_clicks, args.threshold, args.position_change)
        ctx["period_text"] = "Before: %s. After: %s. From a Search Console comparison export (%s)." % (
            info["before_label"], info["after_label"], info["dimension"])
        if kind == "query" and terms:
            ctx["brand"] = brand_split(data, terms)
        site_b = sum_side(data, "before")
        site_a = sum_side(data, "after")
    else:
        if not args.start or not args.end:
            raise InputError("This is a daily export, so pass the rollout dates: --start YYYY-MM-DD --end YYYY-MM-DD.")
        start, end = parse_date(args.start), parse_date(args.end)
        if end < start:
            raise InputError("--end is before --start.")
        recs, has_page, has_query = read_daily(header, rows)
        first = min(r["date"] for r in recs)
        last = max(r["date"] for r in recs)
        before, after = windows(start, end, args.days, first, last)
        kind = "page" if has_page else "query"
        keyf = (lambda r: r["page"]) if has_page else (lambda r: r["query"])
        data = pair(aggregate(recs, keyf, before), aggregate(recs, keyf, after))
        scale = (after[1] - after[0]).days + 1
        items = rows_for(data, scale, args.min_clicks, args.threshold, args.position_change)
        site = pair(aggregate(recs, lambda r: "site", before), aggregate(recs, lambda r: "site", after))["site"]
        site_b, site_a = site["before"], site["after"]
        ctx["period_text"] = "Rollout %s to %s. Before: %s to %s (%d days). After: %s to %s (%d days)." % (
            start, end, before[0], before[1], (before[1] - before[0]).days + 1, after[0], after[1], scale)
        if has_page and has_query:
            q = pair(aggregate(recs, lambda r: r["query"], before), aggregate(recs, lambda r: r["query"], after))
            ctx["queries"] = rows_for(q, scale, args.min_clicks, args.threshold, args.position_change)
            if terms:
                ctx["brand"] = brand_split(q, terms)
        elif kind == "query" and terms:
            ctx["brand"] = brand_split(data, terms)
        # last year, same weekdays
        lb = (before[0] - dt.timedelta(days=364), before[1] - dt.timedelta(days=364))
        la = (after[0] - dt.timedelta(days=364), after[1] - dt.timedelta(days=364))
        if not args.no_yoy and coverage(recs, lb) >= 0.8 and coverage(recs, la) >= 0.8:
            ly = pair(aggregate(recs, lambda r: "site", lb), aggregate(recs, lambda r: "site", la)).get("site")
            if ly:
                ctx["yoy"] = pct(ly["before"]["clicks"], ly["after"]["clicks"])
        daily = defaultdict(float)
        lo_chart = before[0] - dt.timedelta(days=14)
        for r in recs:
            if r["date"] >= lo_chart:
                daily[r["date"]] += r["clicks"]
        ly_daily = None
        if ctx["yoy"] is not None:
            ly_daily = defaultdict(float)
            for r in recs:
                shifted = r["date"] + dt.timedelta(days=364)
                if lo_chart <= shifted <= last:
                    ly_daily[shifted] += r["clicks"]
            ctx["has_ly"] = True
        ctx["chart"] = svg_chart(dict(daily), (start, end), before, after, ly_daily)

    site_row = {
        "clicks_before": site_b["clicks"] * scale, "clicks_after": site_a["clicks"] * scale,
        "clicks_pct": pct(site_b["clicks"], site_a["clicks"]), "impr_pct": pct(site_b["impressions"], site_a["impressions"]),
        "pos_before": site_b["position"], "pos_after": site_a["position"],
    }
    folders = []
    if kind == "page":
        fdata = defaultdict(lambda: {"before": [0.0, 0.0, 0.0, 0.0], "after": [0.0, 0.0, 0.0, 0.0]})
        for key, v in data.items():
            f = folder_of(key, args.depth)
            for side in ("before", "after"):
                m = v[side]
                a = fdata[f][side]
                a[0] += m["clicks"]
                a[1] += m["impressions"]
                if m["position"] is not None and m["impressions"]:
                    a[2] += m["position"] * m["impressions"]
                    a[3] += m["impressions"]
        fitems = {f: {s: {"clicks": a[s][0], "impressions": a[s][1],
                          "position": (a[s][2] / a[s][3]) if a[s][3] else None} for s in ("before", "after")}
                  for f, a in fdata.items()}
        folders = rows_for(fitems, scale, args.min_clicks, args.threshold, args.position_change)
        lost_by_folder = defaultdict(int)
        for r in items:
            if r["cause"] in LOSS:
                lost_by_folder[folder_of(r["key"], args.depth)] += 1
        for f in folders:
            f["lost_pages"] = lost_by_folder.get(f["key"], 0)
    head, lines = verdict(site_row, items, folders, ctx["yoy"])
    ctx.update({
        "site": site_row, "items": items, "folders": folders, "head": head, "lines": lines,
        "kind_label": "Page" if kind == "page" else "Query",
        "check_first": [r for r in items if r["clicks_change"] < 0 and r["cause"] in LOSS][:15],
    })
    return ctx


def sum_side(data, side):
    c = sum(v[side]["clicks"] for v in data.values())
    i = sum(v[side]["impressions"] for v in data.values())
    pw = sum(v[side]["position"] * v[side]["impressions"] for v in data.values()
             if v[side]["position"] is not None)
    pi = sum(v[side]["impressions"] for v in data.values() if v[side]["position"] is not None)
    return {"clicks": c, "impressions": i, "position": (pw / pi) if pi else None}


def brand_split(data, terms):
    b = {k: v for k, v in data.items() if is_brand(k, terms)}
    n = {k: v for k, v in data.items() if not is_brand(k, terms)}
    sb, sn = sum_side(b, "before"), sum_side(n, "before")
    ab, an = sum_side(b, "after"), sum_side(n, "after")
    return {"brand_pct": pct(sb["clicks"], ab["clicks"]), "nonbrand_pct": pct(sn["clicks"], an["clicks"])}


FIELDS = ["key", "clicks_before", "clicks_after", "clicks_change", "clicks_pct", "impr_before", "impr_after",
          "impr_pct", "pos_before", "pos_after", "cause"]


def main(argv=None):
    p = argparse.ArgumentParser(description="Compare Search Console data before and after a Google core update.")
    p.add_argument("input", help="CSV export: daily rows with a date column, or a Search Console comparison export")
    p.add_argument("--start", help="first day of the update rollout (YYYY-MM-DD), daily exports only")
    p.add_argument("--end", help="last day of the update rollout (YYYY-MM-DD), daily exports only")
    p.add_argument("--days", type=int, default=28, help="length of the before and after windows (default 28)")
    p.add_argument("--out", default="core-update-report", help="output folder (default core-update-report)")
    p.add_argument("--brand", help="comma-separated brand terms to split brand and non-brand queries")
    p.add_argument("--min-clicks", type=float, default=10, help="clicks needed in a period to classify a row (default 10)")
    p.add_argument("--threshold", type=float, default=0.15, help="change in clicks counted as real (default 0.15 = 15%%)")
    p.add_argument("--position-change", type=float, default=1.0, help="position move counted as a ranking change (default 1.0)")
    p.add_argument("--depth", type=int, default=1, help="folder depth for sections (default 1)")
    p.add_argument("--no-yoy", action="store_true", help="skip the same-weeks-last-year check")
    p.add_argument("--swap", action="store_true", help="comparison export only: swap which period is before")
    p.add_argument("--version", action="version", version=VERSION)
    args = p.parse_args(argv)
    try:
        ctx = build(args)
    except (InputError, FileNotFoundError) as err:
        print("Error: %s" % err, file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(render(ctx), encoding="utf-8")
    name = "pages.csv" if ctx["kind_label"] == "Page" else "queries.csv"
    write_csv(out / name, ctx["items"], FIELDS)
    if ctx["folders"]:
        write_csv(out / "sections.csv", ctx["folders"], FIELDS)
    if ctx.get("queries"):
        write_csv(out / "queries.csv", ctx["queries"], FIELDS)
    summary = {"verdict": ctx["head"], "details": ctx["lines"], "period": ctx["period_text"],
               "clicks_change_pct": ctx["site"]["clicks_pct"], "same_weeks_last_year_pct": ctx["yoy"]}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(ctx["head"])
    for line in ctx["lines"]:
        print(" - " + line)
    print("Report: %s" % (out / "report.html"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
