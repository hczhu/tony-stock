#!/usr/bin/env python3
"""Scrape recent posts from an X (Twitter) profile into JSON + Markdown.

Drives headless Chromium signed in with your own browser cookies and reads the
post data X's web app loads (the GraphQL user-timeline responses, e.g.
``UserOriginalsTimeline`` / ``UserRepliesTimeline``), scrolling until posts are
older than the cutoff. Logged out, X shows only a few posts, so the cookies are required.

Cookies: a JSON file with the two cookies from a logged-in x.com tab
(DevTools > Application > Cookies > https://x.com)::

    {"auth_token": "...", "ct0": "..."}

A cookie-export list (``[{"name": "auth_token", "value": "..."}, ...]``) also
works. Keep the file private (mode 600); the cookies expire every few weeks.

Output (in --out-dir): ``<user>-posts.json`` (one object per post, newest
first) and ``<user>-posts.md`` (readable list). Times are UTC.

Runs inside the tony-stock container (Playwright + Chromium). Pass the cookie
file on stdin, since ~ isn't mounted there::

    docker exec -i tony-stock python3 /opt/tony-stock/scrapers/scrape_x_posts.py \\
        --cookies - --out-dir /opt/tony-stock/x-posts < ~/.x_cookies.json

    --days 30          only posts from the last N days (default 30)
    --max-posts 200    stop after N posts (default 200)
    --replies          include replies to others (also scrapes the "Replies" tab);
                       replies to yourself (threads) are always kept
    --retweets         include reposts of other people's posts
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

DEFAULT_USER = "hzhu_"
DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
# Stop scrolling after this many scrolls that load nothing new.
IDLE_SCROLLS = 4


def load_cookies(path):
    raw = sys.stdin.read() if path == "-" else Path(path).expanduser().read_text()
    data = json.loads(raw)
    if isinstance(data, list):
        data = {c.get("name"): c.get("value") for c in data if isinstance(c, dict)}
    cookies = {k: data.get(k) for k in ("auth_token", "ct0")}
    missing = [k for k, v in cookies.items() if not v or str(v).startswith("PASTE_")]
    if missing:
        sys.exit(f"cookie file is missing {', '.join(missing)}; paste the value(s) "
                 "from a logged-in x.com tab (DevTools > Application > Cookies).")
    return [
        {"name": name, "value": str(value), "domain": ".x.com", "path": "/",
         "secure": True, "httpOnly": name == "auth_token", "sameSite": "None"}
        for name, value in cookies.items()
    ]


# --------------------------------------------------------------------------- #
# Parsing X's GraphQL timeline JSON
# --------------------------------------------------------------------------- #

def _instructions(payload):
    user = (payload.get("data") or {}).get("user") or {}
    result = user.get("result") or {}
    for key in ("timeline_v2", "timeline"):
        tl = result.get(key)
        if tl:
            # Shape: {"timeline": {"instructions": [...]}}
            return (tl.get("timeline") or tl).get("instructions") or []
    return []


def _tweet_results(payload):
    """Yield every tweet result in a timeline response, in timeline order."""
    for ins in _instructions(payload):
        entries = ins.get("entries") or ([ins["entry"]] if ins.get("entry") else [])
        for entry in entries:
            content = entry.get("content") or {}
            items = [content.get("itemContent")]
            # Conversation modules (self-threads, replies) hold several items.
            items += [(i.get("item") or {}).get("itemContent") for i in content.get("items") or []]
            for ic in items:
                if ic and ic.get("tweet_results", {}).get("result"):
                    yield ic["tweet_results"]["result"], entry.get("entryId", "")


def _unwrap(result):
    # Posts with limited visibility are wrapped one level deeper.
    if result.get("__typename") == "TweetWithVisibilityResults":
        return result.get("tweet") or {}
    return result


def _screen_name(result):
    user = ((result.get("core") or {}).get("user_results") or {}).get("result") or {}
    return (user.get("core") or {}).get("screen_name") or (user.get("legacy") or {}).get("screen_name")


def _text(result):
    legacy = result.get("legacy") or {}
    note = (((result.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {})
    text = note.get("text")
    if not text:
        text = legacy.get("full_text") or ""
        # Skip the leading @mentions X prepends to replies.
        start = (legacy.get("display_text_range") or [0])[0]
        text = text[start:]
    urls = ((note.get("entity_set") or {}).get("urls") or []) + ((legacy.get("entities") or {}).get("urls") or [])
    for u in urls:
        if u.get("url") and u.get("expanded_url"):
            text = text.replace(u["url"], u["expanded_url"])
    # Drop the trailing t.co link X appends for attached media.
    for m in (legacy.get("extended_entities") or legacy.get("entities") or {}).get("media") or []:
        if m.get("url"):
            text = text.replace(m["url"], "")
    return text.strip()


def parse_tweet(result, entry_id=""):
    result = _unwrap(result)
    legacy = result.get("legacy") or {}
    if not result.get("rest_id") or not legacy.get("created_at"):
        return None
    author = _screen_name(result) or ""
    created = parsedate_to_datetime(legacy["created_at"]).astimezone(timezone.utc)
    post = {
        "id": result["rest_id"],
        "url": f"https://x.com/{author}/status/{result['rest_id']}",
        "created_at": created.isoformat(),
        "author": author,
        "text": _text(result),
        "is_reply": bool(legacy.get("in_reply_to_status_id_str")),
        "in_reply_to": legacy.get("in_reply_to_screen_name"),
        "in_reply_to_id": legacy.get("in_reply_to_status_id_str"),
        # Id of the thread's first post (same as "id" for a top-level post).
        "conversation_id": legacy.get("conversation_id_str") or result["rest_id"],
        "is_retweet": False,
        "pinned": "pin" in entry_id.lower(),
        "likes": legacy.get("favorite_count"),
        "reposts": legacy.get("retweet_count"),
        "replies": legacy.get("reply_count"),
        "quotes": legacy.get("quote_count"),
        "bookmarks": legacy.get("bookmark_count"),
        "views": int(((result.get("views") or {}).get("count")) or 0) or None,
        "media": [m.get("media_url_https") for m in
                  (legacy.get("extended_entities") or {}).get("media") or [] if m.get("media_url_https")],
        "quoted": None,
    }
    rt = (legacy.get("retweeted_status_result") or {}).get("result")
    if rt:
        inner = parse_tweet(rt) or {}
        post.update(is_retweet=True, text=inner.get("text", post["text"]),
                    quoted={"author": inner.get("author"), "url": inner.get("url")})
    q = (result.get("quoted_status_result") or {}).get("result")
    if q:
        inner = parse_tweet(q)
        if inner:
            post["quoted"] = {"author": inner["author"], "url": inner["url"], "text": inner["text"]}
    return post


# --------------------------------------------------------------------------- #
# Scraping
# --------------------------------------------------------------------------- #

def scrape(user, cookies, cutoff, max_posts, replies, timeout_s):
    """Return every post the timeline loaded, including other people's posts
    shown as thread context."""
    from playwright.sync_api import sync_playwright

    posts = {}
    oldest = [None]
    own = [0]

    def on_response(resp):
        if "/graphql/" not in resp.url:
            return
        # Match by shape, not operation name: X renames these (UserTweets
        # became UserOriginalsTimeline, UserTweetsAndReplies became
        # UserRepliesTimeline).
        op = resp.url.split("/graphql/", 1)[1].split("?", 1)[0].split("/")[-1]
        if not op.startswith("User"):
            return
        try:
            payload = resp.json()
        except Exception:
            return
        for result, entry_id in _tweet_results(payload):
            post = parse_tweet(result, entry_id)
            if not post:
                continue
            if post["id"] in posts:
                continue
            posts[post["id"]] = post
            # Only the user's own posts drive the cutoff: a reply today can
            # sit under someone else's weeks-old post.
            if post["author"].lower() == user.lower() and not post["pinned"]:
                own[0] += 1
                if oldest[0] is None or post["created_at"] < oldest[0]:
                    oldest[0] = post["created_at"]

    with sync_playwright() as p:
        # Full Chromium in new-headless mode with the automation flag hidden;
        # X serves a blank page to the default headless shell.
        browser = p.chromium.launch(
            headless=True, channel="chromium",
            args=["--no-sandbox", "--disable-dev-shm-usage",
                  "--disable-blink-features=AutomationControlled"])
        context = browser.new_context(
            user_agent=DEFAULT_UA, locale="en-US", viewport={"width": 1280, "height": 1000},
            extra_http_headers={"Accept-Language": "en-US,en;q=0.9"})
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        context.add_cookies(cookies)
        page = context.new_page()
        page.on("response", on_response)

        # The posts tab holds top-level posts and self-threads; the replies
        # tab holds replies (with the posts they answer) but not the
        # top-level posts, so --replies scrapes both.
        tabs = [""] + (["/with_replies"] if replies else [])
        for tab in tabs:
            oldest[0], own[0] = None, 0
            before = len(posts)
            page.goto(f"https://x.com/{user}{tab}", wait_until="domcontentloaded",
                      timeout=timeout_s * 1000)
            page.wait_for_timeout(6000)
            if "/login" in page.url or "/i/flow/login" in page.url:
                browser.close()
                sys.exit("X redirected to the login page: the cookies have expired or "
                         "are wrong. Paste fresh auth_token and ct0 values.")
            if len(posts) == before and not tab:
                browser.close()
                sys.exit("no timeline data loaded. The cookies may have expired, or X "
                         "changed its page; try fresh cookies first.")

            idle = 0
            while idle < IDLE_SCROLLS:
                count = len(posts)
                if own[0] >= max_posts or (oldest[0] and oldest[0] < cutoff.isoformat()):
                    break
                page.mouse.wheel(0, 5000)
                page.wait_for_timeout(2500)
                idle = idle + 1 if len(posts) == count else 0
        browser.close()
    return list(posts.values())


def select(posts, user, cutoff, max_posts, replies, retweets):
    out = []
    for post in posts:
        if post["created_at"] < cutoff.isoformat():
            continue
        if post["is_retweet"]:
            if not retweets:
                continue
        elif post["author"].lower() != user.lower():
            continue  # other people's posts shown in reply threads
        if post["is_reply"] and not replies and \
                (post["in_reply_to"] or "").lower() != user.lower():
            continue  # keep self-replies: they continue a thread
        out.append(post)
    out.sort(key=lambda p: p["created_at"], reverse=True)
    return out[:max_posts]


def add_thread_context(posts, loaded):
    """Attach the post each reply answers ("parent") and the thread's first
    post ("root") when the timeline loaded them, so a reader sees what a reply
    was about."""
    by_id = {p["id"]: p for p in loaded}

    def brief(p):
        return {k: p[k] for k in ("id", "url", "author", "created_at", "text")} if p else None

    for post in posts:
        post["parent"] = brief(by_id.get(post.get("in_reply_to_id")))
        root = by_id.get(post["conversation_id"])
        post["root"] = brief(root) if root and root["id"] != post["id"] else None
    return posts


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #

def _quote_block(text):
    return "\n".join("> " + line if line else ">" for line in text.splitlines())


def to_markdown(user, posts, days):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# @{user} posts, last {days} days", "",
             f"{len(posts)} posts, scraped {now}. Times are UTC.", ""]
    for p in posts:
        when = datetime.fromisoformat(p["created_at"]).strftime("%Y-%m-%d %H:%M")
        kind = f" · repost of @{p['quoted']['author']}" if p["is_retweet"] else (
            "" if not p["is_reply"] else
            " · thread" if (p["in_reply_to"] or "").lower() == user.lower() else
            f" · reply to @{p['in_reply_to']}")
        lines += [f"## {when}{kind}", "", f"[{p['url']}]({p['url']})", ""]
        parent = p.get("parent")
        if parent and parent["author"].lower() != user.lower():
            lines += [f"Replying to @{parent['author']} ([link]({parent['url']})):", "",
                      _quote_block(parent["text"]), "", "Reply:", ""]
        lines += [_quote_block(p["text"]), ""]
        q = p.get("quoted")
        if q and q.get("text") is not None:
            lines += [f"Quoting @{q['author']} ([link]({q['url']})):", "",
                      _quote_block(q["text"]), ""]
        for m in p["media"]:
            lines.append(f"![media]({m})")
        if p["media"]:
            lines.append("")
        stats = [f"{p[k]:,} {k}" for k in ("views", "likes", "reposts", "replies", "bookmarks")
                 if p.get(k)]
        if stats:
            lines += [" · ".join(stats), ""]
    return "\n".join(lines)


def _match_owner(path):
    """When run as root (in the container), give the path its parent
    directory's owner, so the host user can edit the output."""
    if os.geteuid() != 0:
        return
    st = path.parent.stat()
    os.chown(path, st.st_uid, st.st_gid)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--user", default=DEFAULT_USER, help="X handle without @ (default %(default)s)")
    ap.add_argument("--cookies", default="~/.x_cookies.json",
                    help="cookie JSON file, or - for stdin (default %(default)s)")
    ap.add_argument("--out-dir", default="x-posts", help="output directory (default %(default)s)")
    ap.add_argument("--days", type=int, default=30, help="posts from the last N days (default 30)")
    ap.add_argument("--max-posts", type=int, default=200, help="at most N posts (default 200)")
    ap.add_argument("--replies", action="store_true", help="include replies")
    ap.add_argument("--retweets", action="store_true", help="include reposts")
    ap.add_argument("--timeout", type=int, default=60, help="page-load timeout, seconds")
    args = ap.parse_args()

    cookies = load_cookies(args.cookies)
    cutoff = datetime.now(timezone.utc) - timedelta(days=args.days)
    raw = scrape(args.user, cookies, cutoff, args.max_posts, args.replies, args.timeout)
    posts = select(raw, args.user, cutoff, args.max_posts, args.replies, args.retweets)
    add_thread_context(posts, raw)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _match_owner(out)
    json_path = out / f"{args.user}-posts.json"
    md_path = out / f"{args.user}-posts.md"
    json_path.write_text(json.dumps(posts, indent=2, ensure_ascii=False) + "\n")
    md_path.write_text(to_markdown(args.user, posts, args.days) + "\n")
    for path in (json_path, md_path):
        _match_owner(path)
    print(f"{len(posts)} posts from the last {args.days} days "
          f"({len(raw)} timeline items loaded) -> {json_path}, {md_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
