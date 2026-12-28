#!/bin/bash
set -e

# Everything the container needs from the host lives in this checkout and in its
# owner's home directory. Take the home from the owner, not $HOME: systemd runs
# this script as root. Paths inside the container are fixed.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OWNER="$(stat -c %U "$REPO")"
HOST_HOME="$(getent passwd "$OWNER" | cut -d: -f6)"

# Files the jobs cannot work without. Docker would silently create a missing one
# as an empty directory, so stop before touching the running container.
for f in .smart-stocker-google-api.json .yahoo-finance.api-key.txt .aws \
         .config/gws .config/gh .config/claude/cron-oauth-token \
         .gitconfig .x_cookies.json; do
    [ -e "$HOST_HOME/$f" ] || { echo "missing $HOST_HOME/$f" >&2; exit 1; }
done

docker stop tony-stock 2>/dev/null || true
docker rm tony-stock 2>/dev/null || true

mkdir -p /var/www/smart-stocker/charts "$REPO/smart-stock/screening"
for d in "$HOST_HOME/.cron-logs" "$HOST_HOME/.local/state/x-posts"; do
    [ -d "$d" ] || install -d -o "$OWNER" "$d"
done

# ~/.config/gws (the gws CLI sign-in, for the weekly portfolio email and the
# trade sync) is mounted read-only; each run copies it to a private temp dir,
# because gws rewrites its token cache and must not touch the host's files.
#
# ~/.aws is also mounted at its host path so symlinks inside it with absolute
# targets (e.g. credentials -> /home/hc/.aws/aws_credentials.<profile>) still
# resolve in the container; otherwise the AWS CLI finds no credentials.
#
# The /home/hc mounts are for the headless Claude jobs (sync-ib-trades and
# x-posts-to-memos), which run as user hc. Credentials are read-only; only the
# repo, the logs and the list of processed X posts are writable.
docker run -d \
    --name tony-stock \
    --network host \
    --restart unless-stopped \
    -v /var/www/smart-stocker:/var/www/smart-stocker \
    -v "$REPO/smart-stock:/opt/smart-stock" \
    -v "$REPO:/opt/tony-stock" \
    -v "$HOST_HOME/.smart-stocker-google-api.json:/root/.smart-stocker-google-api.json:ro" \
    -v "$HOST_HOME/.yahoo-finance.api-key.txt:/root/.yahoo-finance.api-key.txt:ro" \
    -v "$HOST_HOME/.aws:/root/.aws:ro" \
    -v "$HOST_HOME/.aws:$HOST_HOME/.aws:ro" \
    -v "$HOST_HOME/.config/gws:/run/gws-config:ro" \
    -v "$REPO:/home/hc/tony-stock" \
    -v "$HOST_HOME/.config/claude:/home/hc/.config/claude:ro" \
    -v "$HOST_HOME/.config/gh:/home/hc/.config/gh:ro" \
    -v "$HOST_HOME/.gitconfig:/home/hc/.gitconfig:ro" \
    -v "$HOST_HOME/.x_cookies.json:/home/hc/.x_cookies.json:ro" \
    -v "$HOST_HOME/.cron-logs:/home/hc/.cron-logs" \
    -v "$HOST_HOME/.local/state/x-posts:/home/hc/.local/state/x-posts" \
    tony-stock
