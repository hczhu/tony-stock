#!/usr/bin/env python3
"""Email the rendered portfolio page to myself (weekly host cron job).

Two modes:

  email_portfolio.py [--url URL] [--to ADDR] [--dry-run]
      Run on the host. Renders the page in the tony-stock container's headless
      Chromium (this same file, `--render` mode, via `docker exec`), then sends
      it with the gws CLI: the page as the HTML body (Gmail strips its scripts
      and interactive charts) plus the full rendered page as an .html
      attachment to open in a browser. The recipient defaults to the account
      gws is signed in as. --dry-run writes the message to a file instead.

  email_portfolio.py --render URL
      Run inside the container (needs Playwright + Chromium). Loads URL, lets
      the page's JavaScript run, and prints the rendered HTML to stdout.

The message goes up as a raw RFC 822 upload (`gws gmail users messages send
--upload`), so the page's size is not limited by the command line.
"""
import argparse
import datetime
import email.message
import email.policy
import json
import os
import re
import subprocess
import sys
import tempfile

DEFAULT_URL = "http://localhost:8888/smart-stocker/portfolio.html"
CONTAINER = "tony-stock"
CONTAINER_SELF = "/opt/tony-stock/scripts/email_portfolio.py"
GWS = os.path.expanduser("~/.local/bin/gws")


def render(url):
    """Return the page's HTML after its scripts have run (container only)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            channel="chromium",
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_page(viewport={"width": 1400, "height": 900},
                                locale="en-US", timezone_id="America/Los_Angeles")
        page.goto(url, wait_until="networkidle", timeout=120_000)
        page.wait_for_timeout(2000)  # let charts finish drawing
        html = page.content()
        browser.close()
    return html


def gws_json(args, cwd=None):
    proc = subprocess.run([GWS] + args, capture_output=True, text=True, cwd=cwd)
    if proc.returncode:
        sys.exit(f"gws {args[0]} {args[1]} failed ({proc.returncode}): {proc.stdout}{proc.stderr}")
    out = proc.stdout
    return json.loads(out[out.find("{"):])  # skip any keyring notice


def without_scripts(html):
    return re.sub(r"<script\b.*?</script>", "", html, flags=re.S | re.I)


def build_message(html, to, today):
    msg = email.message.EmailMessage(policy=email.policy.SMTP)
    msg["To"] = to
    msg["Subject"] = f"Weekly portfolio snapshot - {today}"
    msg.set_content(f"The portfolio page as of {today} is attached (portfolio-{today}.html).")
    msg.add_alternative(without_scripts(html), subtype="html")
    msg.add_attachment(html.encode("utf-8"), maintype="text", subtype="html",
                       filename=f"portfolio-{today}.html")
    return msg


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--render", metavar="URL", help="print the rendered page (container mode)")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--to", help="recipient (default: the account gws is signed in as)")
    ap.add_argument("--dry-run", action="store_true", help="write the message to a file, don't send")
    args = ap.parse_args()

    if args.render:
        sys.stdout.write(render(args.render))
        return

    print(f"===== {datetime.datetime.now():%Y-%m-%d %H:%M} =====", flush=True)
    html = subprocess.run(
        ["docker", "exec", CONTAINER, "python3", CONTAINER_SELF, "--render", args.url],
        capture_output=True, text=True, check=True,
    ).stdout
    # The publish step keeps the last good page, but make sure this is it.
    if "<table" not in html or len(html) < 20_000:
        sys.exit(f"render looks wrong ({len(html)} bytes); not sending")

    today = datetime.date.today().isoformat()
    to = args.to or gws_json(["auth", "status"])["user"]
    msg = build_message(html, to, today)

    if args.dry_run:
        path = os.path.join(tempfile.gettempdir(), f"portfolio-{today}.eml")
        with open(path, "wb") as f:
            f.write(msg.as_bytes())
        print(f"dry run: {len(html)} bytes rendered, message for {to} in {path}")
        return
    # gws only uploads files under its working directory, so run it in the
    # temp dir that holds the message.
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "message.eml"), "wb") as f:
            f.write(msg.as_bytes())
        sent = gws_json(["gmail", "users", "messages", "send",
                         "--params", json.dumps({"userId": "me"}),
                         "--upload", "message.eml", "--upload-content-type", "message/rfc822"],
                        cwd=tmp)
    print(f"sent: {len(html)} bytes rendered, message id {sent.get('id')}")


if __name__ == "__main__":
    main()
