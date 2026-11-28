"""Tests for report.py. Run: python -m unittest discover tests"""
import csv
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import report  # noqa: E402


def m(clicks, impr, pos):
    return {"clicks": clicks, "impressions": impr, "position": pos}


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write(path, header, rows, delimiter=","):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=delimiter)
        w.writerow(header)
        w.writerows(rows)


def daily_file(path, start, end, pages, first, last):
    """pages: {url: (clicks_before, clicks_after, impr_before, impr_after, pos_before, pos_after)}"""
    rows = []
    d = first
    while d <= last:
        after = d > end
        for url, (cb, ca, ib, ia, pb, pa) in pages.items():
            rows.append([d.isoformat(), url, ca if after else cb, ia if after else ib, pa if after else pb])
        d += dt.timedelta(days=1)
    write(path, ["date", "page", "clicks", "impressions", "position"], rows)


class Classify(unittest.TestCase):
    def c(self, b, a):
        return report.classify(b, a, min_clicks=1, threshold=0.15, pos_move=1.0)

    def test_ranking_loss(self):
        self.assertEqual(self.c(m(100, 1000, 3), m(40, 800, 6)), "ranking_loss")

    def test_ranking_gain(self):
        self.assertEqual(self.c(m(40, 800, 6), m(100, 1000, 3)), "ranking_gain")

    def test_demand_loss(self):
        self.assertEqual(self.c(m(100, 1000, 3), m(70, 700, 3.2)), "demand_loss")

    def test_ctr_loss(self):
        self.assertEqual(self.c(m(100, 1000, 3), m(55, 1000, 3)), "ctr_loss")

    def test_steady(self):
        self.assertEqual(self.c(m(100, 1000, 3), m(95, 980, 3.1)), "steady")

    def test_new_and_gone(self):
        self.assertEqual(self.c(m(0, 0, None), m(20, 300, 4)), "new")
        self.assertEqual(self.c(m(20, 300, 4), m(0, 0, None)), "gone")

    def test_low_data(self):
        self.assertEqual(report.classify(m(3, 50, 8), m(1, 40, 9), 10, 0.15, 1.0), "low")

    def test_no_position_falls_back(self):
        self.assertEqual(self.c(m(100, 1000, None), m(50, 1000, None)), "ctr_loss")


class Parsing(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(report.num("1,234"), 1234)
        self.assertEqual(report.num("1.234,5"), 1234.5)
        self.assertEqual(report.num("3,5"), 3.5)
        self.assertAlmostEqual(report.num("12.5%"), 0.125)
        self.assertIsNone(report.num(""))

    def test_folder(self):
        self.assertEqual(report.folder_of("https://www.example.com/blog/post/", 1), "/blog/")
        self.assertEqual(report.folder_of("https://www.example.com/blog/post", 1), "/blog/")
        self.assertEqual(report.folder_of("https://www.example.com/a/b/c/", 2), "/a/b/")
        self.assertEqual(report.folder_of("https://www.example.com/", 1), "/")
        self.assertEqual(report.folder_of("https://www.example.com/about", 1), "/")

    def test_period_days(self):
        self.assertEqual(report.period_days("Last 28 days"), 28)
        self.assertEqual(report.period_days("Last 7 days"), 7)
        self.assertEqual(report.period_days("3/1/26 - 3/28/26"), 28)
        self.assertAlmostEqual(report.period_days("Last 3 months"), 91.32, places=1)

    def test_compare_detection(self):
        self.assertTrue(report.is_compare_export(["Top pages", "Last 28 days Clicks", "Previous 28 days Clicks"]))
        self.assertFalse(report.is_compare_export(["date", "page", "clicks", "impressions"]))


class Windows(unittest.TestCase):
    def test_weekday_aligned_and_shrunk(self):
        start, end = dt.date(2026, 3, 5), dt.date(2026, 3, 19)
        before, after = report.windows(start, end, 28, dt.date(2026, 1, 1), dt.date(2026, 4, 2))
        self.assertEqual(before, (dt.date(2026, 2, 5), dt.date(2026, 3, 4)))
        self.assertEqual(after, (dt.date(2026, 3, 20), dt.date(2026, 4, 2)))  # 14 days
        self.assertEqual(((after[1] - after[0]).days + 1) % 7, 0)

    def test_too_little_after(self):
        with self.assertRaises(report.InputError):
            report.windows(dt.date(2026, 3, 5), dt.date(2026, 3, 19), 28, dt.date(2026, 1, 1), dt.date(2026, 3, 24))


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_report(self, *args):
        out = self.dir / "out"
        code = report.main([*map(str, args), "--out", str(out), "--no-yoy"])
        return code, out

    def test_daily_section_hit(self):
        start, end = dt.date(2026, 3, 5), dt.date(2026, 3, 19)
        pages = {"https://www.example.com/guides/%d/" % i: (50, 15, 500, 400, 3, 7) for i in range(4)}
        pages.update({"https://www.example.com/shop/%d/" % i: (50, 50, 500, 500, 2, 2) for i in range(4)})
        f = self.dir / "d.csv"
        daily_file(f, start, end, pages, dt.date(2026, 1, 20), dt.date(2026, 4, 20))
        code, out = self.run_report(f, "--start", start, "--end", end)
        self.assertEqual(code, 0)
        s = json.loads((out / "summary.json").read_text())
        self.assertIn("lost", s["verdict"])
        self.assertTrue(any("/guides/" in line for line in s["details"]))
        self.assertAlmostEqual(s["clicks_change_pct"], -0.35, places=2)
        rows = (read_rows(out / "pages.csv"))
        self.assertEqual({r["cause"] for r in rows if "/guides/" in r["key"]}, {"ranking_loss"})
        self.assertEqual({r["cause"] for r in rows if "/shop/" in r["key"]}, {"steady"})
        self.assertTrue((out / "sections.csv").exists())
        self.assertIn("<svg", (out / "report.html").read_text())

    def test_rollout_days_are_ignored(self):
        start, end = dt.date(2026, 3, 5), dt.date(2026, 3, 19)
        f = self.dir / "d.csv"
        rows = []
        d = dt.date(2026, 1, 20)
        while d <= dt.date(2026, 4, 20):
            c = 9999 if start <= d <= end else 50
            rows.append([d.isoformat(), "https://www.example.com/a/", c, 500, 3])
            d += dt.timedelta(days=1)
        write(f, ["Date", "Page", "Clicks", "Impressions", "Position"], rows)
        code, out = self.run_report(f, "--start", start, "--end", end)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads((out / "summary.json").read_text())["clicks_change_pct"], 0)

    def test_compare_export_orders_periods_by_date(self):
        f = self.dir / "Pages.csv"
        # older period written first on purpose
        write(f, ["Top pages", "2/5/26 - 3/4/26 Clicks", "3/20/26 - 4/16/26 Clicks",
                  "2/5/26 - 3/4/26 Impressions", "3/20/26 - 4/16/26 Impressions",
                  "2/5/26 - 3/4/26 Position", "3/20/26 - 4/16/26 Position"],
              [["https://www.example.com/a/", 1000, 500, 10000, 9000, "3.0", "6.0"],
               ["https://www.example.com/b/", 800, 800, 8000, 8000, "2.0", "2.0"]])
        code, out = self.run_report(f)
        self.assertEqual(code, 0)
        rows = {r["key"]: r for r in read_rows(out / "pages.csv")}
        self.assertEqual(rows["https://www.example.com/a/"]["cause"], "ranking_loss")
        self.assertEqual(float(rows["https://www.example.com/a/"]["clicks_before"]), 1000)

    def test_compare_semicolon_and_comma_decimals(self):
        f = self.dir / "Queries.csv"
        write(f, ["Top queries", "Last 28 days Clicks", "Previous 28 days Clicks",
                  "Last 28 days Impressions", "Previous 28 days Impressions",
                  "Last 28 days Position", "Previous 28 days Position"],
              [["acme tents", "1.200", "1.000", "9.000", "9.100", "2,1", "2,2"],
               ["how to pick a tent", "300", "900", "8.000", "8.200", "7,5", "3,1"]], delimiter=";")
        code, out = self.run_report(f, "--brand", "acme")
        self.assertEqual(code, 0)
        rows = {r["key"]: r for r in read_rows(out / "queries.csv")}
        self.assertEqual(rows["how to pick a tent"]["cause"], "ranking_loss")
        self.assertIn("non-brand", (out / "report.html").read_text())

    def test_daily_needs_dates(self):
        f = self.dir / "d.csv"
        write(f, ["date", "page", "clicks", "impressions"], [["2026-03-01", "https://www.example.com/", 1, 10]])
        code, _ = self.run_report(f)
        self.assertEqual(code, 2)

    def test_missing_columns(self):
        f = self.dir / "d.csv"
        write(f, ["day", "visits"], [["2026-03-01", 5]])
        code, _ = self.run_report(f, "--start", "2026-03-05", "--end", "2026-03-19")
        self.assertEqual(code, 2)

    def test_bigquery_sum_position(self):
        start, end = dt.date(2026, 3, 5), dt.date(2026, 3, 19)
        rows = []
        d = dt.date(2026, 1, 20)
        while d <= dt.date(2026, 4, 20):
            after = d > end
            impr = 100
            rows.append([d.isoformat(), "https://www.example.com/x/", 10 if after else 30, impr,
                         (5 if after else 1) * impr])  # zero-based sum: pos 6 vs 2
            d += dt.timedelta(days=1)
        f = self.dir / "bq.csv"
        write(f, ["data_date", "url", "clicks", "impressions", "sum_position"], rows)
        code, out = self.run_report(f, "--start", start, "--end", end)
        self.assertEqual(code, 0)
        r = read_rows(out / "pages.csv")[0]
        self.assertAlmostEqual(float(r["pos_before"]), 2.0)
        self.assertAlmostEqual(float(r["pos_after"]), 6.0)
        self.assertEqual(r["cause"], "ranking_loss")


class Sample(unittest.TestCase):
    def test_sample_story(self):
        sample = ROOT / "examples" / "sample-daily.csv"
        if not sample.exists():
            self.skipTest("run examples/make_sample.py first")
        with tempfile.TemporaryDirectory() as t:
            code = report.main([str(sample), "--start", "2026-03-05", "--end", "2026-03-19", "--out", t])
            self.assertEqual(code, 0)
            s = json.loads((Path(t) / "summary.json").read_text())
            self.assertIsNotNone(s["same_weeks_last_year_pct"])
            rows = {r["key"].split(".com")[1]: r["cause"] for r in read_rows(Path(t) / "pages.csv")}
            self.assertEqual(rows["/guides/how-to-pick-a-tent/"], "ranking_loss")
            self.assertEqual(rows["/blog/what-is-a-footprint/"], "ctr_loss")
            self.assertEqual(rows["/shop/tents/"], "demand_loss")
            self.assertEqual(rows["/reviews/best-headlamps/"], "steady")
            self.assertEqual(rows["/blog/new-trail-maps-2026/"], "new")


if __name__ == "__main__":
    unittest.main()
