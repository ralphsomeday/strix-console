# Overview: is it getting safer? (UI 0.26.0)

## Intent
Ralph wants the Overview to answer, in this order: are my applications getting safer, then what is running now.
Spend is shown, but last. Inspired by ARTEX's overview; nothing copied (ARTEX is AGPL).

## Goals
- Headline row: Open now (with the change against 30 days ago), New in 30 days, Fixed in 30 days, Running now.
  Severity chips, Accepted risk and False positive stay one click from the filtered Findings page.
- "Open findings over time": stacked by severity, 30d / 3mo / 1y, rebuilt from the data we already keep.
- Each application card: open now against 30 days ago (▼ / ▲), and for each environment a line of the findings each
  finished test found, oldest to newest ("12 → 9 → 6").
- Running now: each running assessment with its newest live findings (from `/api/jobs/{id}/progress`).
- Spend in the last 30 days, small, at the bottom: total, tests, a bar per day.

## Non-goals / anti-goals
- No asset nodes, traffic or cache-hit numbers (we have no such data).
- No raw tool-call activity feed.
- Nothing existing in the database changes; no new table.

## Approaches (picked: 1 + 3)
1. Rebuild the past: a finding is open from `first_seen` until `status_at` if it is no longer open. Works today; a finding
   that was closed and reopened counts as open the whole time (rare, accepted).
2. Daily snapshots in a new table: exact, but empty for weeks. Not picked.
3. Per test: count `finding_occurrences` of each finished (`completed`) run per environment. Exact today.

## Decisions
- Trend: points at now − k days (k = 0..364, oldest first), starting no earlier than the day of the first finding.
  Close time for a non-open finding: `status_at`, else `last_seen`, else `first_seen`. Days are "k days ago", so no time
  zone is needed on the server; the browser labels them.
- Per test: the last 8 `completed` runs of each environment, by `job_environments.created`; failed, stopped and deleted
  runs are left out (they found only part). Each point: job id, ended, count by severity.
- Spend: a new Worker read `/jobs/spend?workspace=&days=30` (archived included) → per day cost, tokens and runs. An older
  Worker without it: the spend panel is hidden, the rest works.
- Overview keeps polling every 15 s; Running now polls progress of at most 3 running jobs.
- `/api/overview` keeps every field it has (Claude's MCP and other readers), and adds `trend`, `new_30d`, `fixed_30d`,
  `open_30d_ago`, per application `open_30d_ago`, per environment `tests`, and `spend`.
- Charts are plain SVG (no chart library): one stacked area, small per-test lines, spend bars. Colours from the severity
  tokens already in style.css. Accessible: each chart has a text summary for screen readers.

## After the review (decided by the builder)
- No 30-day baseline (`open_30d_ago: null`) for a scope with nothing tracked 30 days ago: "0 → 12" would read as
  getting less safe. A 0 → 0 change is not shown.
- Per-test counts leave out findings now marked false positive (not real issues); accepted risks still count.
- `finding_occurrences (job_id)` gets an index (web migration v18): the per-test counts run on every poll.
- The newest run of each environment is summarised in its own batch, and the Worker calls run together; a failing batch
  loses only its own jobs. Any odd spend answer hides spend instead of failing the Overview.
- Spend days are rolling 24-hour windows; a run exactly 30 days old is outside them.
