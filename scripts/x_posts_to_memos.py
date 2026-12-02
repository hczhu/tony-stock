#!/usr/bin/env python3
"""Bookkeeping for the X-posts-to-memos pipeline (scripts/x-posts-to-memos.sh).

    queue   Compare the latest scrape (x-posts/<user>-posts.json) with the
            processed-posts state and write x-posts/queue.json: the new posts
            grouped by thread, with the thread's earlier posts and any memos
            that already link to it. A post whose own link already appears in
            a memo counts as done ("already-in-memo") and is not queued.
            Exits 3 when nothing is new.
    record  Read x-posts/results.json (written by the memo-writing Claude run)
            and mark the queued posts it handled as processed. Posts it did not
            report, or reported as "error", stay queued for the next run.

State lives outside the repos: ~/.local/state/x-posts/processed.json maps each
post id to what happened to it (memo path or skip reason).
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
POSTS_DIR = REPO / "x-posts"
QUEUE = POSTS_DIR / "queue.json"
RESULTS = POSTS_DIR / "results.json"
RESEARCH = REPO / "stock-research"
MEMO_DIRS = ("memos", "earnings", "theses")
STATE = Path.home() / ".local/state/x-posts/processed.json"
NOTHING_NEW = 3


def load_state():
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        return {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    tmp.replace(STATE)


def linked_status_ids():
    """Map each X status id linked from a research file to those files
    (repo-relative paths)."""
    pattern = re.compile(r"/status/(\d+)")
    links = {}
    for d in MEMO_DIRS:
        for path in sorted((RESEARCH / d).rglob("*.md")):
            if path.name.endswith(" 2.md"):
                continue
            try:
                text = path.read_text(errors="ignore")
            except OSError:
                continue
            rel = str(path.relative_to(RESEARCH))
            for sid in set(pattern.findall(text)):
                links.setdefault(sid, []).append(rel)
    return links


def cmd_queue(args):
    posts = json.loads((POSTS_DIR / f"{args.user}-posts.json").read_text())
    state = load_state()
    links = linked_status_ids()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    already = 0
    for p in posts:
        if p["id"] not in state and p["id"] in links:
            state[p["id"]] = {"action": "already-in-memo", "memo": links[p["id"]][0],
                              "reason": "post link already in a memo", "at": now}
            already += 1
    if already:
        save_state(state)
        print(f"{already} posts already have a memo; marked done", file=sys.stderr)
    threads = {}
    for p in posts:
        threads.setdefault(p["conversation_id"], []).append(p)

    queue = []
    for conv_id, items in threads.items():
        items.sort(key=lambda p: p["created_at"])
        new = [p for p in items if p["id"] not in state]
        if not new:
            continue
        root = next((p["root"] for p in items if p.get("root")), None)
        if not root and items[0]["id"] == conv_id:
            root = {k: items[0][k] for k in ("id", "url", "author", "created_at", "text")}
        ids = {conv_id} | {p["id"] for p in items}
        queue.append({
            "conversation_id": conv_id,
            "thread_url": root["url"] if root else f"https://x.com/i/status/{conv_id}",
            "root": root,
            "posts": [dict(p, is_new=p["id"] not in state) for p in items],
            "existing_memos": sorted({m for i in ids for m in links.get(i, [])}),
        })
    queue.sort(key=lambda t: t["posts"][0]["created_at"])

    RESULTS.unlink(missing_ok=True)
    if not queue:
        QUEUE.unlink(missing_ok=True)
        print("no new posts", file=sys.stderr)
        return NOTHING_NEW
    QUEUE.write_text(json.dumps({
        "user": args.user,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "threads": queue,
    }, indent=2, ensure_ascii=False) + "\n")
    n_new = sum(p["is_new"] for t in queue for p in t["posts"])
    print(f"{n_new} new posts in {len(queue)} threads -> {QUEUE}", file=sys.stderr)
    return 0


def cmd_record(args):
    if not QUEUE.exists():
        print("no queue; nothing to record", file=sys.stderr)
        return 0
    queued = {p["id"] for t in json.loads(QUEUE.read_text())["threads"]
              for p in t["posts"] if p["is_new"]}
    try:
        results = json.loads(RESULTS.read_text())
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"no usable {RESULTS.name} ({e}); all {len(queued)} posts stay queued",
              file=sys.stderr)
        return 1
    state = load_state()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    done = 0
    for r in results:
        pid = str(r.get("id"))
        if pid not in queued or r.get("action") in (None, "error"):
            continue
        state[pid] = {"action": r["action"], "memo": r.get("memo"),
                      "reason": r.get("reason"), "at": now}
        done += 1
    save_state(state)
    left = len(queued) - done
    print(f"recorded {done} posts; {left} left for the next run", file=sys.stderr)
    for r in results:
        print(f"  {r.get('id')}: {r.get('action')} {r.get('memo') or ''} "
              f"{('- ' + r['reason']) if r.get('reason') else ''}".rstrip(), file=sys.stderr)
    return 0 if left == 0 else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=("queue", "record"))
    ap.add_argument("--user", default="hzhu_")
    args = ap.parse_args()
    sys.exit({"queue": cmd_queue, "record": cmd_record}[args.command](args))


if __name__ == "__main__":
    main()
