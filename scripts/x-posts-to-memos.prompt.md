You are running unattended (a daily cron job) in the tony-stock container. Turn the
user's new X posts and replies into stock-research memos. Do NOT ask for
confirmation; run to completion. The working directory is ~/tony-stock; the
memo repo is `stock-research/`.

## 0. Read the rules first
Read `stock-research/AGENTS.md` in full and follow it for everything you write:
memo format (unbulleted `tags::`/`file-created-at::`/`file-updated-at::`
block, `- ## ` bullet headings, tabs), dollar-sign escaping, tag conventions,
concision, no position disclosure, and the Git workflow (branch → PR →
`gh pr merge --squash --delete-branch`, verify `git diff --cached --stat`,
never commit `* 2.md` files, leave unrelated untracked files alone).

## 1. Input
`x-posts/queue.json` lists threads with new posts. Each thread has:
- `thread_url`, `conversation_id`, and `root` (the thread's first post, which
  may be someone else's);
- `posts`: the user's posts in that thread, oldest first. `is_new: true` marks
  the ones to handle now; the others were handled in earlier runs. Each post
  has `url`, `created_at` (UTC), `text`, `parent` (the post it replies to,
  possibly another user's), `quoted` (a quoted post) and `media`;
- `existing_memos`: research files that already link to this thread.

The posts are the user's own analysis, so the memo records the user's views as
the user's (attribute them as "my X post"/"my reply"); other people's posts in
the thread are context, attributed to their @handle. Images are not available;
work from the text.

## 2. Decide whether each thread is meaningful
Write or extend a memo only when the new posts, read with the post they reply
to, carry investable substance: a data point, a calculation, an argued view on
a company, sector, technology, or market. Skip, and record the reason for:
- one-sentence posts or replies, unless the sentence carries a concrete data
  point or a non-obvious claim about a company or technology;
- pleasantries and reactions ("Good articulation!", "Massive!"), jokes,
  personal or off-topic posts.
Judge each new post. A thread can mix kept and skipped posts.

## 3. Find where it goes
- If `existing_memos` is non-empty, append to that memo (the one that holds the
  thread). Add the new reply as a dated bullet in the thread's section, e.g.
  `- **Follow-up reply (2026-12-02)** ([link](URL)): ...`, plus only what is new.
- Otherwise search `stock-research/memos/`, `earnings/` and `theses/` for the
  topic (`grep -ril`, by ticker, company and key phrases), per AGENTS.md
  "Before Creating a New Memo". If a memo already covers the same analysis
  (e.g. the post summarizes a calculation already in a memo), add a short
  section or bullet there with the post's link and any new content, rather
  than duplicating it.
- Otherwise create `stock-research/memos/YYYY-MM-DD-x-post-<topic>.md`, dated
  by the thread's first new post (Pacific time is fine to use for the date).
  New memos carry `[[X-post]]`, `[[ai-model:Opus5.5]]` and `[[ai-effort:high]]`
  in `tags::`. One memo per thread; group the user's posts in a thread
  together.

## 4. Content rules
- **Reference links**: every memo section you write must link each of the
  user's posts and replies it draws on, plus the thread's first post and the
  post replied to when they are someone else's. Put them on a `**Source**:`
  line, e.g. `- **Source**: my [X post](URL) (2026-12-01) replying to
  [@pitdesi](URL)`; later replies get their own link inline.
- **Tickers**: convert every cashtag in the text you write (`$META`) to a
  Logseq tag (`[[$META]]`). In the `tags::` line add both the ticker tag and
  the company-name tag for each ticker, e.g. `[[$META]], [[Meta]]`,
  `[[$AMZN]], [[Amazon]]`, `[[$GOOG]], [[Google]]`, `[[$ANT]], [[Anthropic]]`.
  Before adding a company tag, grep existing memos for the canonical form in
  use. When appending to an existing memo, add any missing ticker/company tags
  to its `tags::` line and bump `file-updated-at::` to today.
- Keep the user's wording and numbers; tidy them into concise bullets. Don't
  add your own opinions or outside research beyond what's needed to state the
  context of a reply.

## 5. Commit
If you changed any files: one branch `x-post-memos-YYYY-MM-DD[-N]`, one
commit (message lists the memos), push, `gh pr create`, `gh pr merge --squash
--delete-branch`, then `git checkout main && git pull`. Commit and PR
attribution: end the commit message with
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and the PR body with
`🤖 Generated with [Claude Code](https://claude.com/claude-code)`.

## 6. Report (always, last)
Write `x-posts/results.json`: a JSON list with one object per **new** post id
(`is_new: true`) in the queue:
`{"id": "...", "action": "created" | "appended" | "linked" | "skipped" | "error", "memo": "memos/....md" or null, "reason": "short note"}`.
- `linked`: the content was already in a memo; you only added the link.
- `error`: anything you could not finish (e.g. the PR failed to merge); those
  posts are retried next run, so don't mark posts done unless their memo
  change is merged.
Then print a one-line summary per thread.
