# Core Update Impact Report: see what a Google core update did to your site

A free, offline tool that compares your Google Search Console data from before and after a Google core update. It tells you whether you were hit, where (which pages and sections) and the likely cause of each change: lost rankings, fewer searches, or fewer clicks per view. It writes one HTML report plus CSV files.

![Sample report](docs/screenshot.png)

- **Standard library Python only.** No installs, no API keys, no account. Python 3.9 or newer.
- **Runs on your machine.** Your export never leaves your computer.
- **Two kinds of input:** a daily export (best) or the comparison CSV you download from the Search Console Performance report.

## What you get

- **A verdict in plain words.** For example: "You lost traffic. Clicks per day fell 29%. The loss is concentrated in /guides/, which accounts for 64% of lost clicks across 6 pages."
- **A seasonality check.** If your daily data goes back a year, the report compares the same weeks last year, so a normal seasonal dip is not mistaken for an update hit.
- **A likely cause for every page:**

| Cause | What changed | What it usually means |
|---|---|---|
| Ranking loss | Average position worse by 1 or more | The classic update hit |
| Fewer searches | Position held, impressions fell | Season, news cycle or a trend ending, not the update |
| Fewer clicks per view | Position and impressions held, clicks fell | The results page changed: AI Overviews, ads, new features, or a weaker snippet |
| Gone | No data after the update | Check the page still exists and is indexed |
| New | No data before the update | A page that started ranking |

  Gains get the same three labels.
- **A "check these first" list** of the pages that lost the most clicks.
- **A section view** that groups pages by folder (`/blog/`, `/guides/`) so you can see whether one part of the site took the hit.
- **A brand vs non-brand split** for queries, if you pass your brand terms.
- **A daily clicks chart** with the before window, the rollout and the after window shaded, plus last year as a dashed line.
- **Files:** `report.html`, `pages.csv` (or `queries.csv`), `sections.csv` and `summary.json`.

## Quick start

```bash
git clone https://github.com/umerdarazkha-debug/core-update-impact-report
cd core-update-impact-report

# try it on the made-up sample data
python3 report.py examples/sample-daily.csv --start 2026-03-05 --end 2026-03-19 --out sample-out
open sample-out/report.html        # macOS; on Windows: start sample-out\report.html
```

With your own data:

```bash
# daily export: pass the first and last day of the update rollout
python3 report.py my-daily-export.csv --start YYYY-MM-DD --end YYYY-MM-DD --out report

# Search Console comparison export: no dates needed
python3 report.py Pages.csv --out report
```

Get the rollout dates from the [Google Search Status Dashboard](https://status.search.google.com/), which lists every announced ranking update with its start and end.

## Getting your data

### Option 1: daily export (recommended)

One row per day and page. Query is optional. With daily data the tool can skip the rollout days, line up weekdays, use exactly 28 days on each side and check the same weeks last year.

Ways to get it:

- **Data Studio (formerly Looker Studio), free, no code.** Connect the Search Console source with the "URL impression" table, add a table with `Date` and `Landing Page` as dimensions and `Url Clicks`, `Impressions` and `Average Position` as metrics, set the date range, then export to CSV.
- **Search Console API.** Query with the dimensions `date` and `page` (and `query` if you want query rows).
- **BigQuery bulk export.** Export `data_date`, `url`, `query`, `clicks`, `impressions`, `sum_position` from `searchdata_url_impression`. The tool reads `sum_position` and converts it, since BigQuery counts positions from zero.

The Search Console web interface cannot give you daily rows per page. Its "Dates" tab is for the whole site only.

Columns are matched by name, case-insensitive: `date` / `data_date`, `page` / `url` / `landing page`, `query`, `clicks`, `impressions`, `position` / `average position` / `sum_position`. Comma, semicolon, tab and pipe separators work, and so do European number formats like `1.234,5`.

### Option 2: the comparison export (quickest)

1. Open Search Console > Performance > Search results.
2. Click the date filter, choose **Compare**, and set a custom range for before and after the update. Leave the rollout days out of both, and use the same number of days on each side.
3. Open the **Pages** tab (or **Queries**) and click **Export** > **Download CSV**. Use `Pages.csv` (or `Queries.csv`) from the download.

The tool finds the two periods from the column names and works out which one is earlier from the dates in them. If it guesses wrong, add `--swap`. This mode has no daily rows, so there is no chart and no last-year check.

## How it decides

1. **Windows.** For daily data: the 28 days before the rollout starts and the 28 days after it ends. Rollout days are ignored. If there are fewer than 28 days after, the window shrinks to whole weeks (at least 7 days), so every weekday counts the same.
2. **Per-day averages.** Each page's clicks and impressions are averaged per day and then scaled to the length of the after window, so periods of different length compare fairly. Position is weighted by impressions.
3. **Cause per page.** A page needs at least 10 clicks in one of the two periods (`--min-clicks`). A change under 15% (`--threshold`) is "steady". If position moved by 1 or more (`--position-change`), it is a ranking change. If position held and impressions moved at least half as much as clicks, it is a demand change. Anything else is a change in clicks per view.
4. **Verdict.** The site-wide change, minus last year's change for the same weeks if available. Then: does one section hold half or more of the lost clicks, do 5 pages hold 60% or more, or did more than half of all pages lose? And which cause accounts for the most lost clicks?

## Options

| Option | Default | What it does |
|---|---|---|
| `--start`, `--end` | | First and last day of the rollout (daily exports only) |
| `--days` | 28 | Length of the before and after windows |
| `--out` | `core-update-report` | Output folder |
| `--brand` | | Comma-separated brand terms, for the brand vs non-brand split |
| `--min-clicks` | 10 | Clicks needed in a period to classify a row |
| `--threshold` | 0.15 | Smallest change in clicks counted as real (0.15 = 15%) |
| `--position-change` | 1.0 | Smallest position move counted as a ranking change |
| `--depth` | 1 | Folder depth for sections (2 turns `/blog/seo/` into its own section) |
| `--no-yoy` | | Skip the same-weeks-last-year check |
| `--swap` | | Comparison export only: swap which period is before |

## What the data cannot tell you

- **Timing is not proof.** Other things change during a rollout: your own site changes, competitors, seasonality, tracking problems. The report shows what moved and when, not why Google moved it.
- **Search Console hides some queries** for privacy, so query totals are lower than page totals.
- **Average position is an average.** A page can rank for hundreds of queries, and a small shift in which queries it shows for can move the average without a real ranking change.
- **Rollouts are noisy.** Rankings often bounce for a week or two after an update ends. Run the report again 4 weeks after the rollout for a steadier read.
- **"Fewer clicks per view" names a symptom.** Check the actual results page for your top queries to see what took the clicks.

## What was tested

22 unit tests (`python3 -m unittest discover tests`) cover cause labels, number and date parsing, window logic, both input types, semicolon files with European decimals, BigQuery `sum_position`, missing columns, and the sample story end to end.

The tool has only been run on made-up files built to look like real exports. It has not been run on a real Search Console export yet. If a real file does not load, please open an issue with the header row (no data needed).

The sample site, pages, numbers and "update" dates in `examples/` are all invented. `examples/make_sample.py` rebuilds them.

## Privacy

Everything runs locally. The tool makes no network requests and the report loads no external files.

## FAQ

**Which update dates should I use?** The start and end dates from the Google Search Status Dashboard. If an update is still rolling out, wait until it ends plus at least 7 days.

**Do I need a year of data?** No. Without it you get everything except the last-year check.

**My traffic fell but every page says "Fewer searches".** Then rankings held and demand dropped. Look at the last-year line: if it fell too, it is seasonal.

**Can it read Google Analytics data?** No. It needs Search Console data, because positions and impressions are what separate a ranking loss from the other causes.

## License

MIT. See [LICENSE](LICENSE).
