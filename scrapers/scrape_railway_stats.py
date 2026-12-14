#!/usr/bin/env python3
"""Record Railway's public usage stats (https://railway.com/stats), one row per day.

The stats page is server-rendered and embeds the live counters in its HTML,
e.g. `stats:{totalUsers:5173047,...,totalRequestsLastMonth:372401781618}`, so a
plain HTTP GET is enough (no browser). Each run writes one row to the
"Railway stats" worksheet of the "AI Demand" spreadsheet:

    row 1:  Date | Users M | Services M | Deploys M | Requests B | Logs T
    row 2+: one row per date, newest first

Users and services are all-time totals; deploys, requests and logs cover the
last 30 days. Each value is written as a formula over the raw count (e.g.
`=5173047/10^6`), so the exact figure stays visible in the cell.

If a row for today's date (UTC) exists it is overwritten; otherwise a new row
is inserted at the top (row 2). Only that row is written.

    python3 scrape_railway_stats.py            # upsert today's row
    python3 scrape_railway_stats.py --dry-run  # print the numbers, write nothing

Credentials: the service-account key at ~/.smart-stocker-google-api.json
(override with $SMART_STOCKER_CREDENTIAL or --credential).
"""
import argparse
import os
import re
import sys
from datetime import date, datetime, timezone

import requests

URL = "https://railway.com/stats"
SPREADSHEET_ID = "1D4T49GIdN8Ksme1NjxGVddUcH08YgqXmigzE5_ARfX0"  # "AI Demand"
SHEET_NAME = "Railway stats"
HEADER_ROWS = 1
CREDENTIAL_PATH = os.environ.get(
    "SMART_STOCKER_CREDENTIAL",
    os.path.expanduser("~/.smart-stocker-google-api.json"),
)

# (sheet column header, key in the page's embedded stats object, divisor)
COLUMNS = [
    ("Users M", "totalUsers", "10^6"),
    ("Services M", "totalServices", "10^6"),
    ("Deploys M", "totalDeploymentsLastMonth", "10^6"),
    ("Requests B", "totalRequestsLastMonth", "10^9"),
    ("Logs T", "totalLogsLastMonth", "10^12"),
]


def fetch_page(url=URL):
    resp = requests.get(url, timeout=30, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    })
    resp.raise_for_status()
    return resp.text


def parse_stats(html):
    """{stats key: int} for every key in COLUMNS; exits if any is missing."""
    stats = {}
    for _, key, _ in COLUMNS:
        # Matches both the JS-literal form (totalUsers:123) and JSON ("totalUsers":123).
        m = re.search(r'\b%s"?\s*:\s*"?(\d+)' % key, html)
        if m:
            stats[key] = int(m.group(1))
    missing = [key for _, key, _ in COLUMNS if key not in stats]
    if missing:
        sys.exit(f"railway stats: {', '.join(missing)} not found in {URL} "
                 "(page layout changed?)")
    return stats


def data_row(day, stats):
    return [day.isoformat()] + [f"={stats[key]}/{div}" for _, key, div in COLUMNS]


def find_date_row(ws, day):
    """(1-based sheet row holding `day` in column A or None, whether any data
    rows exist)."""
    serial = (day - date(1899, 12, 30)).days  # Sheets date serial number
    col = ws.col_values(1, value_render_option="UNFORMATTED_VALUE")
    data = col[HEADER_ROWS:]
    for i, v in enumerate(data, start=HEADER_ROWS + 1):
        if v == serial or str(v) == day.isoformat():
            return i, True
    return None, any(v != "" for v in data)


def write_sheet(day, stats, credential_path):
    import gspread
    from google.oauth2.service_account import Credentials

    creds = Credentials.from_service_account_file(credential_path, scopes=[
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/drive",
    ])
    client = gspread.authorize(creds, http_client=gspread.BackOffHTTPClient)
    ws = client.open_by_key(SPREADSHEET_ID).worksheet(SHEET_NAME)

    header = ["Date"] + [name for name, _, _ in COLUMNS]
    if ws.row_values(1)[:len(header)] != header:
        sys.exit(f"'{SHEET_NAME}' row 1 is not {header}; not writing.")

    values = data_row(day, stats)
    last = chr(ord("A") + len(values) - 1)
    first = HEADER_ROWS + 1
    row, has_data = find_date_row(ws, day)
    if row:
        ws.update([values], f"A{row}:{last}{row}", value_input_option="USER_ENTERED")
        print(f"overwrote row {row} ({day}) in '{SHEET_NAME}'", file=sys.stderr)
    elif not has_data:
        if ws.row_count < first:
            ws.add_rows(first - ws.row_count)
        ws.update([values], f"A{first}:{last}{first}", value_input_option="USER_ENTERED")
        print(f"wrote first row ({day}) in '{SHEET_NAME}'", file=sys.stderr)
        row = first
    else:
        ws.insert_row(values, index=first, value_input_option="USER_ENTERED")
        print(f"inserted {day} at row {first} of '{SHEET_NAME}'", file=sys.stderr)
        row = first
    # Set formats explicitly: an inserted row inherits its neighbours' format.
    ws.batch_format([
        {"range": f"A{row}", "format": {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd"}}},
        {"range": f"B{row}:{last}{row}",
         "format": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.000"}}},
    ])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true",
                    help="print the scraped numbers instead of writing to the sheet")
    ap.add_argument("--credential", default=CREDENTIAL_PATH,
                    help="Google service-account key (default: %(default)s)")
    args = ap.parse_args()

    stats = parse_stats(fetch_page())
    day = datetime.now(timezone.utc).date()
    for name, key, div in COLUMNS:
        print(f"  {name:<11} {stats[key]:>20,}", file=sys.stderr)
    if args.dry_run:
        print("\t".join(data_row(day, stats)))
        return
    write_sheet(day, stats, args.credential)
    print(f"Done: Railway stats for {day}.", file=sys.stderr)


if __name__ == "__main__":
    main()
