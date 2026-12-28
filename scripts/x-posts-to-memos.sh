#!/usr/bin/env bash
# Turn new X posts and replies into stock-research memos.
#   1. Scrape recent posts and replies (scrapers/scrape_x_posts.py, signed in
#      with ~/.x_cookies.json).
#   2. Queue the posts not yet processed, grouped by thread
#      (scripts/x_posts_to_memos.py queue).
#   3. A headless Claude run judges each thread and creates or extends memos,
#      then merges them via a stock-research PR (x-posts-to-memos.prompt.md).
#   4. Mark the handled posts as processed (x_posts_to_memos.py record).
# Usage: x-posts-to-memos.sh [DAYS]   (default 7: how far back to scrape)
# Runs in the tony-stock container as user hc: daily 9pm Pacific, from
# /etc/cron.d/x-posts-to-memos (tony-stock.Dockerfile). Logs to
# ~/.cron-logs/x-posts-to-memos.log.
set -u

export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
export DISABLE_AUTOUPDATER=1  # the image pins the Claude version
export TZ=America/Los_Angeles  # the container runs in UTC; log and memo dates are Pacific
DAYS="${1:-7}"
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
LOG="$HOME/.cron-logs/x-posts-to-memos.log"
mkdir -p "$(dirname "$LOG")"

if [ -f "$LOG" ] && [ "$(stat -c%s "$LOG" 2>/dev/null || echo 0)" -gt 1048576 ]; then
  mv -f "$LOG" "$LOG.1"
fi

# Long-lived token from `claude setup-token` (see sync-ib-trades.sh).
TOKEN_FILE="$HOME/.config/claude/cron-oauth-token"
if [ -r "$TOKEN_FILE" ]; then
  export CLAUDE_CODE_OAUTH_TOKEN="$(cat "$TOKEN_FILE")"
fi

# Cron has no SSH agent, and the GitHub SSH keys need a passphrase, so git
# reaches GitHub over HTTPS with the gh CLI's stored token instead. This is set
# for this script only (the pull below and the Claude run's branch push); the
# global git config and the repos' SSH remotes are unchanged. The empty helper
# clears the ones in the global config, which point at a gh path that does not
# exist here.
export GIT_CONFIG_COUNT=3
export GIT_CONFIG_KEY_0="url.https://github.com/.insteadOf"
export GIT_CONFIG_VALUE_0="git@github.com:"
export GIT_CONFIG_KEY_1="credential.https://github.com.helper"
export GIT_CONFIG_VALUE_1=""
export GIT_CONFIG_KEY_2="credential.https://github.com.helper"
export GIT_CONFIG_VALUE_2="!gh auth git-credential"
export GIT_TERMINAL_PROMPT=0

run() {
  echo "===== $(date '+%Y-%m-%d %H:%M:%S %Z') (last $DAYS days) ====="
  cd "$REPO" || return 1

  python3 scrapers/scrape_x_posts.py --cookies "$HOME/.x_cookies.json" \
      --out-dir "$REPO/x-posts" --replies --days "$DAYS" \
      || { echo "scrape failed"; return 1; }

  python3 "$HERE/x_posts_to_memos.py" queue
  case $? in
    0) ;;
    3) return 0 ;;  # nothing new
    *) echo "queue failed"; return 1 ;;
  esac

  (cd stock-research && git checkout -q main) \
      || { echo "stock-research: cannot check out main; skipping"; return 1; }
  (cd stock-research && git pull -q) \
      || { echo "stock-research: git pull failed (error above); skipping"; return 1; }

  claude -p "$(cat "$HERE/x-posts-to-memos.prompt.md")" \
    --model claude-opus-5-5 \
    --effort high \
    --dangerously-skip-permissions \
    </dev/null

  python3 "$HERE/x_posts_to_memos.py" record
}

# One run at a time (a manual run can overlap the cron).
exec 9>"$HOME/.cron-logs/x-posts-to-memos.lock"
flock -n 9 || { echo "another run is in progress" >>"$LOG"; exit 0; }
{ run; echo; } >>"$LOG" 2>&1
