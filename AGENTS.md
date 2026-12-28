# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Workflow rules

- Never push commits directly to `main` or `master` on **any repo** in this project (tony-stock, smart-stock, Logseq-files, code_recipes, stock-research). Always create a branch, open a PR, and merge the PR.
- For code changes, make a plan and get confirmation before implementing. Non-code changes (docs, config) can proceed without confirmation.

## Repo structure

This repo orchestrates a stock investing dashboard. Key sub-repos cloned under the root (gitignored, not submodules):

- `smart-stock/` — the Python app that generates HTML reports; entry point is `smart-stocker.py`
- `code_recipes/` — shared utilities and dotfiles
- `Logseq-files/` — personal notes and trading logs
- `stock-research/` — all stock memo files (moved from Logseq-files/pages/stock-memos/); `stock-research/tech-notes/` holds personal technical learning notes (AI/ML, inference, semiconductors, tools)

## Docker image: tony-stock

The dashboard runs as a Docker container named `tony-stock`.

```bash
bash build-tony-stock.sh    # build image (copies credentials from ~ into context, cleans up on exit)
bash run-tony-stock.sh      # stop any running container, start fresh
bash deploy-tony-stock.sh   # build + install systemd service + start
```

**Runtime mounts:**
- `/home/hc/tony-stock/smart-stock` → `/opt/smart-stock` (live code, no rebuild needed for app changes)
- `/var/www/smart-stocker` → `/var/www/smart-stocker` (HTML output, persisted on host)

**Cron jobs** (inside container, defined in `tony-stock.Dockerfile`):
- `smart-stocker` (every 15 min): runs `scripts/publish-portfolio.sh`, which renders
  `smart-stocker.py` and replaces `portfolio.html` only if the render is usable.
  Note `smart-stocker.py` exits 0 even when it cannot reach Google OAuth — it emits
  structurally valid HTML with no portfolio data — so the publish step checks for
  data rows rather than merely a non-empty file. The temp file is staged inside
  `/var/www/smart-stocker/` so the final `mv` is an atomic same-filesystem rename;
  staging in `/tmp` would cross a filesystem boundary (container overlay vs. host
  bind mount), making `mv` a non-atomic copy that nginx can read mid-write.
- `screening-cube` (daily 06:00 UTC): runs `screening_cube_viz.py --fetch` to regenerate the stock-screening trend reports (see below).
- `railway-stats` (daily 05:30 UTC, before the 06:00 chart render): runs `scrapers/scrape_railway_stats.py`, which upserts today's row of Railway's usage counters in the "Railway stats" tab of the "AI Demand" spreadsheet.
- `email-portfolio` (Saturdays 16:00 UTC = 8am PST / 9am PDT): runs `scripts/email_portfolio.py` to email the rendered portfolio page (see "Weekly portfolio email" below).
- `sync-ib-trades` (weekdays 4pm Pacific): headless Claude adds trades from IBKR's Daily Trade Report emails to the trading spreadsheet (`scripts/sync-ib-trades.sh`). Log: `~/.cron-logs/sync-ib-trades.log`.
- `x-posts-to-memos` (daily 9pm Pacific): headless Claude turns X posts into memos (see "X posts → stock memos" below).

The two headless Claude jobs run as user `hc` (UID 1000), because Claude Code
refuses `--dangerously-skip-permissions` as root. They sign in with the
long-lived token from `claude setup-token`, not `~/.claude`, and see the repo at
`/home/hc/tony-stock`. The Claude version is pinned in `tony-stock.Dockerfile`
(`CLAUDE_VERSION`). Each has two UTC cron slots and a Pacific-time test, so
daylight saving needs no change.

**Nginx** listens on port 8888 (host network):
- `http://<host>:8888/` → redirects to `portfolio.html`
- `http://<host>:8888/smart-stocker/` → directory listing of all output files
- `http://<host>:8888/smart-stocker/screening/` → stock-screening trend reports (`index.html` + one per sheet)

## Credentials (runtime bind-mounts, never baked into the image)

`run-tony-stock.sh` bind-mounts these from `~` into the container **read-only**
at runtime, so secrets never end up in an image layer:
- `~/.smart-stocker-google-api.json` → `/root/.smart-stocker-google-api.json` (Google Sheets via gspread/oauth2client)
- `~/.yahoo-finance.api-key.txt` → `/root/.yahoo-finance.api-key.txt` (Yahoo Finance API)
- `~/.aws` → `/root/.aws` (AWS CLI credentials/config)
- `~/.config/gws` → `/run/gws-config` (the gws CLI sign-in, for the weekly portfolio email and the trade sync). gws rewrites its token cache on every run, so each job works on a private temp copy and never writes the host's files.
- For the headless Claude jobs, under `/home/hc/`: `~/.config/claude` (`cron-oauth-token`), `~/.config/gh` (GitHub sign-in), `~/.gitconfig` (commit identity) and `~/.x_cookies.json` (X sign-in).

`~/.cron-logs` and `~/.local/state/x-posts` (the list of processed X posts) are
mounted writable. Single-file mounts such as `~/.x_cookies.json` can go stale
when an editor replaces the file; run `docker restart tony-stock` after changing one.

### Moving to another host

1. On the old host, stop the container (`sudo systemctl disable --now tony-stock`) so the jobs don't run twice.
2. Clone this repo and the sub-repos under it, owned by a user with UID 1000.
3. Copy to that user's home, keeping mode 600: `~/.smart-stocker-google-api.json`, `~/.yahoo-finance.api-key.txt`, `~/.aws`, `~/.config/gws`, `~/.config/gh`, `~/.config/claude/cron-oauth-token`, `~/.gitconfig`, `~/.x_cookies.json`. Also copy `~/.local/state/x-posts`. `run-tony-stock.sh` stops if a credential is missing.
4. If the user or path differs, update `ExecStart` in `tony-stock.service`; also check that absolute symlinks in `~/.aws` still resolve.
5. Run `bash deploy-tony-stock.sh`.

## Stock trading advice

- When adding trading records, also provide brief unsolicited feedback on trading behavior — e.g. "you are trading too much", "this looks like revenge trading", "consider position sizing", etc. Be direct and honest.
- When giving investment suggestions or answering questions about holdings/trades, read stock memos from `stock-research/` and trading logs from `Logseq-files/` for context on the user's thesis, notes, and prior reasoning before responding.

## Stock trading spreadsheet

Spreadsheet ID: `1oxtcfl2V4ff3eUMW4954IChpx9eFAoB83QMrZERPSgA`. One sheet per year (`txn.YYYY`), rows in reverse chronological order. When adding rows: copy `Name` and `Diversity` from prior rows with the same ticker; keep `Date` as a date type (not string); the `Amount` (share quantity) must be a whole integer — round dollar-based/fractional fills to the nearest whole share (positive = buy, negative = sell). Record any trade fee (e.g. an ETF fee) in the `Commission` column. Use `gws sheets` commands to read/write via the Google Workspace CLI (`~/.local/bin/gws`).

For **real-time stock prices**, read the `Prices` sheet of the same spreadsheet (columns: `Ticker`, `Price`, `Change`, `Marketcap $B`, `Name`, `Premium%`). It has live quotes — use it to value positions / compute unrealized P&L instead of the IBKR MCP or external price APIs.

For **trade confirmations**, search Gmail with the label `ib-trades` (e.g. `label:ib-trades`, or `label:ib-trades newer_than:7d`). IBKR's TradingAssistant sends one email per fill; the full trade is in the subject line, e.g. `BOUGHT 10 RBLX Jan21'28 140 CALL @ 3.81` or `SOLD 200 MINT @ 100.52`. These subjects carry the full option contract details (strike, expiry, call/put) — use them to reconcile or back-fill the transaction sheet.

## Stock screening trend reports

`smart-stock/screening_cube_viz.py` visualizes the "Stock screening" spreadsheet
(ID `1K4m1h_0RqYlouCKhVP4WXpN_UtSJHnfVoLucvYYGhYk`), which is a `company × metric ×
quarter` data cube — each tab stacks quarterly slabs (quarter label in column A,
companies down the rows, metrics across the columns).

It generates one self-contained HTML report per cube-shaped tab (plus an
`index.html`), each with two tabs: **Trends** (small-multiples line charts, one
panel per metric) and **Scatter** (Gapminder-style X/Y/size bubbles with a
quarter slider). Tabs that aren't a quarter×company×metric cube (e.g. Payment,
DD) are skipped.

```bash
# default: render from the committed snapshot, no network → /var/www/smart-stocker/screening/
python3 screening_cube_viz.py
python3 screening_cube_viz.py --fetch          # refresh data from the sheet first
python3 screening_cube_viz.py --sheets SaaS    # limit to specific tabs
python3 screening_cube_viz.py --out /tmp/x     # render elsewhere
```

- **Data backends** (`--backend`, default `auto`): `gspread` (uses the
  service-account key, works in the container) or `gws` (the CLI, host/dev use).
  `auto` picks `gspread` when the key exists.
- **Snapshot**: committed at `smart-stock/data/screening_snapshot.json` so the
  default run needs no network. The daily cron writes its snapshot to `/tmp`
  instead, to avoid dirtying the mounted `/opt/smart-stock` git tree.
- The daily refresh happens automatically via the `screening-cube` cron. To
  refresh on demand:

```bash
docker exec tony-stock bash -c "cd /opt/smart-stock && python3 screening_cube_viz.py --fetch --snapshot /tmp/screening_snapshot.json"
```

To run every chart job on demand (the same steps as the daily crons), use the
master script — it regenerates all chart pages and the index:

```bash
docker exec tony-stock bash /opt/tony-stock/scripts/run-all-viz.sh            # fetch sheets + render
docker exec tony-stock bash /opt/tony-stock/scripts/run-all-viz.sh --scrape --s3   # + scrapers first, S3 upload after
```

`--no-fetch` renders from the saved snapshots instead; `--help` lists the flags.

### Updating the "Stock screening" spreadsheet

When filling in or editing numbers in the spreadsheet:

1. **Use formulas wherever possible.** Enter each raw number once and reference
   it elsewhere, instead of copying it into several cells. For example, write
   `=O17*F17/Z17*10^6` rather than a computed value.
2. **Reuse the previous quarter's formula.** A new quarter's row should use the
   same formula structure as the same company's row in the prior quarter.
3. **Carry forward missing numbers.** If a number is still unavailable after a
   best-effort search, reuse the previous quarter's value (for example,
   employee headcount, which most companies report only annually).
4. **Estimate when reasonable.** If a figure can be sensibly derived (from a
   guidance range midpoint, a disclosed mix percentage, or a partial-period
   figure), estimate it, and tell the user which cells are estimates.

## X posts → stock memos

`scripts/x-posts-to-memos.sh [DAYS]` (container cron, daily 9pm PT, default
last 7 days) scrapes the user's X posts and replies
(`scrapers/scrape_x_posts.py --replies`, signed in with
`~/.x_cookies.json`), queues the ones not yet processed by thread
(`scripts/x_posts_to_memos.py queue`), and runs headless Claude
(`scripts/x-posts-to-memos.prompt.md`) to create or extend stock-research
memos for the meaningful ones and merge them via a PR. Each run scrapes the
past 7 days. Posts whose link already appears in a memo are skipped. Processed
posts are tracked in `~/.local/state/x-posts/processed.json`; a post stays
queued until a run records it. Log: `~/.cron-logs/x-posts-to-memos.log`. When the log says the
cookies expired, re-paste `auth_token` and `ct0` into `~/.x_cookies.json` and
run `docker restart tony-stock`. Run it by hand with
`docker exec -u hc -e HOME=/home/hc tony-stock /home/hc/tony-stock/scripts/x-posts-to-memos.sh`.

## Weekly portfolio email

`scripts/email_portfolio.py` (container cron `email-portfolio`, Saturdays 16:00
UTC = 8am PST / 9am PDT) renders
`http://localhost:8888/smart-stocker/portfolio.html` in the container's headless
Chromium and emails it with the gws CLI (installed in the image, pinned
version) to the account gws is signed in as: the page as the HTML body (Gmail
strips its scripts and interactive charts) plus the full rendered page as an
`.html` attachment. `--dry-run` writes the message to a file instead of
sending; `--to` overrides the recipient. Log: `/var/log/email-portfolio.log`
in the container. Run it by hand with
`docker exec tony-stock python3 /opt/tony-stock/scripts/email_portfolio.py --dry-run`.
If gws's sign-in expires, sign in again on the host (`gws auth login`); the
container reads the host's `~/.config/gws`.

## Updating the web server after a smart-stock code change

After merging a PR in smart-stock, run inside the container to refresh immediately:

```bash
docker exec tony-stock /usr/local/bin/publish-portfolio.sh
```
