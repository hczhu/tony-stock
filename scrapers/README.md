# scrapers

Standalone utility scripts for scraping content. Designed to run **inside the
`tony-stock` container**, which ships Playwright + headless Chromium (installed
via `tony-stock.Dockerfile`).

## scrape_urls.py

Reads URLs from **stdin** (one per line; blank lines and `#` comments ignored)
and saves what each yields into an output directory using headless Chromium:

| URL yields | Saved as |
|---|---|
| a direct file (PDF, xlsx, zip, …) | that file, named from `Content-Disposition` or the URL |
| a download triggered by the page | the download, with its suggested filename |
| a plain HTML page | the **rendered** DOM as `.html` |

If navigation fails at the network layer (e.g. `ERR_HTTP2_PROTOCOL_ERROR` on
some CDNs), it falls back to the browser context's HTTP client (shares
cookies/UA); those rows are tagged `file*`.

### Rendering JS pages & bot walls

To capture what a human actually sees, the scraper runs the **full Chromium in
new-headless mode** (`channel="chromium"` — the default `headless_shell`
advertises `HeadlessChrome` and is trivially flagged), with the automation flag
hidden and a realistic context (locale / timezone / `Accept-Language`). For
HTML pages it waits for `networkidle` and then waits out interstitial
bot-checks (e.g. Cloudflare's "Just a moment…") before saving.

Some sites use a **strict bot wall** (notably Cloudflare's *managed challenge*)
that headless browsers — even patched ones — cannot pass. When the challenge
never clears, the row is tagged **`challenge`** and printed as a `WARN`: the
saved `.html` is the placeholder, *not* the real content, so it is **not**
written to `download_log.tsv` (a later run will retry). These sites simply
can't be scraped with this tool; use a real browser session or a dedicated
anti-bot service.

### Download log (skip already-downloaded URLs)

Each successful download appends a line to `download_log.tsv` in the output
dir: `<saved filename>\t<URL>`. On startup the script reads this log and
**skips** any URL already present, so re-running the same `urls.txt` only
fetches new ones. Delete the log (or the line) to force a re-download.

### Usage

```bash
# inside the container (script is baked in at /opt/scrapers/ after a rebuild)
echo "https://example.com/file.pdf" | python3 /opt/scrapers/scrape_urls.py -o /out
python3 /opt/scrapers/scrape_urls.py -o /out < urls.txt

# from the host, against the running container
docker exec -i tony-stock python3 /opt/scrapers/scrape_urls.py -o /tmp/scraped < urls.txt
docker cp tony-stock:/tmp/scraped ./scraped     # copy results back out
```

Options: `-o/--output DIR` (default `./scraped`), `--timeout SECONDS`
(default 60), `--user-agent STR`.

### Notes

- The Dockerfile installs the browser; the change takes effect after a rebuild:
  `bash deploy-tony-stock.sh` (or `bash build-tony-stock.sh && bash run-tony-stock.sh`).
- The container mounts `/var/www/smart-stocker` and `/opt/smart-stock` from the
  host; write output to a mounted path, or `docker cp` results out as above.

## scrape_aws_accelerator_prices.py

Records EC2 GPU / Trainium / Inferentia rental prices from AWS's official APIs
(via boto3, installed in the container) as a daily history in the **"AWS"
worksheet** of the "GPU&ASIC pricing" spreadsheet
(`19rqW5crirhEEuz-lfcmoeB7aQPJW_T_7d8sOxTPhhM0`):

- Header rows: `Date`, then one column group per accelerator (H100, H200,
  B200, B300, GB200, Inferentia2, Trainium, Trainium2, Trainium3, ...) with
  five sub-columns: On-Demand, 1-year RI, 3-year RI, Capacity Block (24 h,
  `--cb-hours`) and Spot **hour rate per accelerator**, averaged over that
  accelerator's instance types.
- Each run writes one row: it overwrites today's row if present, else inserts
  a new row at the top (newest first). Older rows are never rewritten.
- Watched chips come from `ec2:DescribeInstanceTypes`, not a hardcoded list:
  NVIDIA P-family GPUs newer than A100 and AWS Trainium / Inferentia2. New
  chips (Vera Rubin, Trainium4, ...) get a new column group automatically.
- Only instances with at least 8 accelerators (`--min-accel`). Each chip is
  priced in the first `REGION_PREFERENCE` region that sells it (us-east-1,
  then us-east-2, ...); `--regions` overrides.

```bash
python3 scrape_aws_accelerator_prices.py              # upsert today's row
python3 scrape_aws_accelerator_prices.py --dry-run    # print it as CSV instead
```

- If the sheet's header layout differs from the script's (e.g. after adding
  columns), it refuses to write; `--reset-sheet` clears the sheet and starts
  over (its rows are lost).
- AWS credentials: defaults to `--profile diag` (or `$AWS_PROFILE`), which has
  `pricing:GetProducts`, `ec2:DescribeRegions`, `ec2:DescribeInstanceTypes`,
  `ec2:DescribeSpotPriceHistory` and `ec2:DescribeCapacityBlockOfferings`.
- GB200 is rack-scale, sold only as UltraServer Capacity Blocks (Dallas Local
  Zone), and priced separately (`ULTRASERVERS`). AWS hides those offerings
  from accounts without a Capacity Block limit increase
  (`CapacityBlockDescribeLimitExceeded`), so its columns stay blank for now.

## scrape_railway_stats.py

Records Railway's public usage counters from <https://railway.com/stats> in the
**"Railway stats" worksheet** of the "AI Demand" spreadsheet
(`1D4T49GIdN8Ksme1NjxGVddUcH08YgqXmigzE5_ARfX0`): `Date`, `Users M`,
`Services M` (all-time totals), `Deploys M`, `Requests B`, `Logs T` (last 30
days). The page server-renders the numbers into its HTML, so a plain HTTP GET
is enough. Each value is a formula over the raw count (`=5173047/10^6`).

- Each run writes one row for today's UTC date: it overwrites that row if
  present, else inserts a new row 2 (newest first), so a date never repeats.
- Runs daily at 05:30 UTC (`railway-stats` cron, log
  `/var/log/railway-stats.log`) and as a step of `scripts/run-all-viz.sh --scrape`.

```bash
python3 scrape_railway_stats.py              # upsert today's row
python3 scrape_railway_stats.py --dry-run    # print the numbers only
python3 test_scrape_railway_stats.py         # offline parser tests
```

## scrape_x_posts.py

Saves recent posts from an X profile (default `@hzhu_`) as
`<user>-posts.json` and `<user>-posts.md` (newest first, times in UTC). Logged
out, X shows only a handful of posts, so it signs in with your own browser
cookies and reads the post data X's web app loads, scrolling back until it
passes the cutoff.

Cookies live in `~/.x_cookies.json` (mode 600, outside the repo): paste
`auth_token` and `ct0` from a logged-in x.com tab (DevTools > Application >
Cookies > https://x.com). They expire every few weeks; the script says so when
they do.

```bash
docker exec -i tony-stock python3 /opt/tony-stock/scrapers/scrape_x_posts.py \
    --cookies - --out-dir /opt/tony-stock/x-posts < ~/.x_cookies.json
```

The output lands in `~/tony-stock/x-posts/` (gitignored). Flags: `--days N`
(default 30), `--max-posts N` (default 200), `--replies` (replies to others; your own threads are always
kept), `--retweets`,
`--user HANDLE`.

`--replies` scrapes both the Posts and Replies tabs (the Replies tab lacks
top-level posts). Each post records its thread (`conversation_id`) and, when
loaded, the post it answers (`parent`) and the thread's first post (`root`).
`scripts/x-posts-to-memos.sh` builds on this to write stock memos (see
AGENTS.md).
