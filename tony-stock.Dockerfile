FROM python:3.11-slim

RUN apt-get update && apt-get install -y \
    nginx \
    cron \
    logrotate \
    git \
    curl \
    gh \
    unzip \
    poppler-utils \
    imagemagick \
    && rm -rf /var/lib/apt/lists/*

# AWS CLI v2 (official installer).
RUN curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip \
    && unzip -q /tmp/awscliv2.zip -d /tmp \
    && /tmp/aws/install \
    && rm -rf /tmp/awscliv2.zip /tmp/aws

# Google Workspace CLI (gws), used by scripts/email_portfolio.py to send mail.
# Pinned release, checked against its published SHA-256. Its sign-in is not in
# the image: run-tony-stock.sh mounts the host's ~/.config/gws read-only.
ARG GWS_VERSION=0.22.5
ARG GWS_SHA256=4db473dde4b1ab872e4ff35d769b0d4af1f1a6441a605e79d5cf8ada9c87e920
RUN curl -fsSL "https://github.com/googleworkspace/cli/releases/download/v${GWS_VERSION}/google-workspace-cli-x86_64-unknown-linux-musl.tar.gz" -o /tmp/gws.tar.gz \
    && echo "${GWS_SHA256}  /tmp/gws.tar.gz" | sha256sum -c - \
    && mkdir /tmp/gws \
    && tar -xzf /tmp/gws.tar.gz -C /tmp/gws \
    && install -m 0755 /tmp/gws/gws /usr/local/bin/gws \
    && rm -rf /tmp/gws.tar.gz /tmp/gws

RUN pip install --no-cache-dir \
    jinja2 \
    python-dateutil \
    gspread \
    oauth2client \
    requests \
    beautifulsoup4 \
    boto3

# Headless-browser scraper (scrapers/scrape_urls.py). Installs Playwright and
# Chromium with its system dependencies. The browser goes in /opt, linked from
# the default cache path, so users other than root can run it.
RUN pip install --no-cache-dir playwright \
    && PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright playwright install --with-deps chromium \
    && mkdir -p /root/.cache \
    && ln -s /opt/ms-playwright /root/.cache/ms-playwright

# Unprivileged user for the jobs that run headless Claude Code (it refuses
# --dangerously-skip-permissions as root). UID 1000 matches the owner of the
# mounted repo and credentials. The directories are mount points or their
# parents: created here so Docker does not create them owned by root.
RUN useradd --uid 1000 --create-home --shell /bin/bash hc \
    && install -d -o hc -g hc /home/hc/.cache /home/hc/.config /home/hc/.cron-logs \
        /home/hc/.local /home/hc/.local/bin /home/hc/.local/share \
        /home/hc/.local/state /home/hc/.local/state/x-posts \
    && ln -s /opt/ms-playwright /home/hc/.cache/ms-playwright

# Claude Code, pinned. Its sign-in is not in the image: run-tony-stock.sh mounts
# the long-lived token (~/.config/claude/cron-oauth-token) read-only.
ARG CLAUDE_VERSION=2.1.358
USER hc
RUN curl -fsSL https://claude.ai/install.sh | HOME=/home/hc bash -s "${CLAUDE_VERSION}" \
    && HOME=/home/hc /home/hc/.local/bin/claude --version
USER root

RUN mkdir -p /opt/smart-stock /var/www/smart-stocker

# Standalone utility scripts (e.g. the headless-browser scraper).
COPY scrapers/ /opt/scrapers/

COPY nginx-smart-stocker.conf /etc/nginx/sites-available/smart-stocker
RUN ln -sf /etc/nginx/sites-available/smart-stocker /etc/nginx/sites-enabled/smart-stocker \
    && rm -f /etc/nginx/sites-enabled/default

# Renders the dashboard and publishes it. The publish step validates the render
# (a network blip leaves smart-stocker.py unable to reach Google OAuth, so it
# emits a data-less page and still exits 0) and stages the temp file inside the
# web root so the final mv is an atomic same-filesystem rename.
COPY --chmod=0755 scripts/publish-portfolio.sh /usr/local/bin/publish-portfolio.sh
RUN echo '*/15 * * * * root /usr/local/bin/publish-portfolio.sh' \
    > /etc/cron.d/smart-stocker \
    && chmod 0644 /etc/cron.d/smart-stocker

# Daily: refresh the stock-screening trend reports (one HTML per sheet) into
# /var/www/smart-stocker/screening/. Uses the gspread backend (service-account
# key already in the image); snapshot goes to /tmp so it never dirties the
# mounted /opt/smart-stock git tree.
RUN echo '0 6 * * * root cd /opt/smart-stock && /usr/local/bin/python3 screening_cube_viz.py --fetch --snapshot /tmp/screening_snapshot.json >> /var/log/screening-cube.log 2>&1' \
    > /etc/cron.d/screening-cube \
    && chmod 0644 /etc/cron.d/screening-cube

# Daily (06:15 UTC, just after screening-cube): publish the screening trend
# reports to the tickertick.com S3 bucket. AWS creds come from the runtime-
# mounted /root/.aws (HOME=/root so the CLI finds them under cron); requires the
# tickertick_indexer IAM user to allow s3:PutObject/ListBucket on charts/.
# ~/.aws is also mounted at /home/hc/.aws so an absolute credentials symlink
# resolves (see run-tony-stock.sh).
RUN echo '15 6 * * * root HOME=/root /usr/local/bin/aws s3 sync /var/www/smart-stocker/screening s3://tickertick.com/charts >> /var/log/charts-s3-sync.log 2>&1' \
    > /etc/cron.d/charts-s3-sync \
    && chmod 0644 /etc/cron.d/charts-s3-sync

# Credentials are NOT baked into the image; run-tony-stock.sh bind-mounts them
# read-only at runtime (~/.smart-stocker-google-api.json, ~/.yahoo-finance.api-key.txt,
# ~/.aws) so secrets never end up in an image layer.

# Daily (16:00 UTC = midnight Taiwan time, UTC+8): append new Nanya monthly
# revenue rows to the "Nanya monthly revenue" sheet. Scrapes only the current
# year so each run is fast; idempotent (skips already-present rows).
# Scraper crons run from the live-mounted repo (/opt/tony-stock, bind-mounted at
# runtime) rather than the baked /opt/scrapers/ copy, so edits to a scraper take
# effect on the next run without an image rebuild.
RUN echo '0 16 * * * root /usr/local/bin/python3 /opt/tony-stock/scrapers/scrape_nanya_revenue.py --year $(date +\%Y) >> /var/log/nanya-revenue.log 2>&1' \
    > /etc/cron.d/nanya-revenue \
    && chmod 0644 /etc/cron.d/nanya-revenue

# Daily (05:00 UTC): refresh the OpenRouter top-model weekly-usage sheet. Keeps
# the current week's pace projection fresh and finalizes completed weeks. The
# script fetches everything it needs (no args) and is idempotent.
RUN echo '0 5 * * * root HOME=/root /usr/local/bin/python3 /opt/tony-stock/scrapers/scrape_openrouter_usage.py >> /var/log/openrouter-usage.log 2>&1' \
    > /etc/cron.d/openrouter-usage \
    && chmod 0644 /etc/cron.d/openrouter-usage

# Daily (16:30 UTC = 00:30 Taiwan time): append new TSMC monthly revenue rows to
# the "TSMC monthly revenue" sheet. The TSMC investor site is behind a Cloudflare
# JS challenge, so the scraper drives a real (non-headless) Chromium; it
# self-re-execs under xvfb-run when there is no X display. Scrapes only the
# current year; idempotent (skips already-present rows).
RUN echo '30 16 * * * root HOME=/root /usr/local/bin/python3 /opt/tony-stock/scrapers/scrape_tsmc_revenue.py --year $(date +\%Y) >> /var/log/tsmc-revenue.log 2>&1' \
    > /etc/cron.d/tsmc-revenue \
    && chmod 0644 /etc/cron.d/tsmc-revenue

# Daily (14:00 UTC = 9-10 am US Eastern): upsert today's row of AWS GPU /
# Trainium / Inferentia rental prices (On-Demand, RI, Capacity Block, Spot per
# accelerator-hour) in the "AWS" sheet of the "GPU&ASIC pricing" spreadsheet.
# Uses the `diag` AWS profile from the mounted /root/.aws; idempotent (rerunning
# the same day overwrites that day's row).
RUN echo '0 14 * * * root HOME=/root /usr/local/bin/python3 /opt/tony-stock/scrapers/scrape_aws_accelerator_prices.py >> /var/log/aws-accelerator-prices.log 2>&1' \
    > /etc/cron.d/aws-accelerator-prices \
    && chmod 0644 /etc/cron.d/aws-accelerator-prices

# Daily (05:30 UTC, before the 06:00 chart render): upsert today's row of
# Railway's public usage counters
# (users, services, 30-day deploys / requests / logs from railway.com/stats) in
# the "Railway stats" sheet of the "AI Demand" spreadsheet. Idempotent (rerunning
# the same UTC day overwrites that day's row).
RUN echo '30 5 * * * root HOME=/root /usr/local/bin/python3 /opt/tony-stock/scrapers/scrape_railway_stats.py >> /var/log/railway-stats.log 2>&1' \
    > /etc/cron.d/railway-stats \
    && chmod 0644 /etc/cron.d/railway-stats

# Weekly (Saturdays 16:00 UTC = 8 am PST / 9 am PDT): email the rendered
# portfolio page to the account gws is signed in as. Runs from the live-mounted
# repo; gws reads its sign-in from the read-only /run/gws-config mount.
RUN echo '0 16 * * 6 root HOME=/root /usr/local/bin/python3 /opt/tony-stock/scripts/email_portfolio.py >> /var/log/email-portfolio.log 2>&1' \
    > /etc/cron.d/email-portfolio \
    && chmod 0644 /etc/cron.d/email-portfolio

# Headless Claude jobs, run as hc from the live-mounted repo at the path they
# use on the host. Both are scheduled in Pacific time, but cron runs in UTC, so
# each has two UTC slots (PDT and PST) and the date test lets only one through.
# They log to the mounted ~/.cron-logs, not /var/log.
#
# Weekdays 4 pm Pacific: IBKR Daily Trade Report emails -> trading spreadsheet.
RUN echo '0 0,23 * * * hc [ "$(TZ=America/Los_Angeles date +\%H)" = 16 ] && [ "$(TZ=America/Los_Angeles date +\%u)" -le 5 ] && /home/hc/tony-stock/scripts/sync-ib-trades.sh' \
    > /etc/cron.d/sync-ib-trades \
    && chmod 0644 /etc/cron.d/sync-ib-trades

# Daily 9 pm Pacific: X posts and replies -> stock-research memos.
RUN echo '0 4,5 * * * hc [ "$(TZ=America/Los_Angeles date +\%H)" = 21 ] && /home/hc/tony-stock/scripts/x-posts-to-memos.sh 7' \
    > /etc/cron.d/x-posts-to-memos \
    && chmod 0644 /etc/cron.d/x-posts-to-memos

# Daily (07:30 UTC): rotate the cron logs so they don't grow unbounded
# (smart-stocker.log in particular grows every 15 min). copytruncate keeps the
# same inode so the append-mode cron jobs keep writing without a restart.
COPY --chmod=0644 tony-stock-logrotate.conf /etc/logrotate.d/tony-stock-logs
RUN echo '30 7 * * * root /usr/sbin/logrotate --state /var/lib/logrotate/tony-stock.status /etc/logrotate.d/tony-stock-logs >> /var/log/logrotate.log 2>&1' \
    > /etc/cron.d/logrotate \
    && chmod 0644 /etc/cron.d/logrotate

COPY entrypoint-tony-stock.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
