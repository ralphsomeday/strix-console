# Overview trends Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native, chosen by Ralph as for 0.15–0.25).

**Goal:** Overview answers "getting safer?" first, then "what is running", then spend (UI 0.26.0).
**Spec:** docs/superpowers/specs/2026-12-21-overview-trends-design.md

## Global Constraints
- No new table, no change to existing rows; `/api/overview` keeps every existing field.
- Bump VERSION, frontend/package.json, package-lock (2 places), README line 3 to 0.26.0.
- New tests are listed in .github/workflows/checks.yml.

## Review Focus
- A workspace with no findings: no trend chart, no NaN, no empty SVG.
- A finding closed without `status_at` (old rows): closed at `last_seen`/`first_seen`, never negative counts.
- An environment with only failed runs: no per-test line.
- Older Worker without `/jobs/spend`: overview still 200, spend `null`.
- Phone width: charts scale to the card, no horizontal overflow.

### Task 1: overview history (app/overview_history.py, tests/test_overview_trend.py)
`open_series(rows, now, days=365) -> list[dict]` (oldest first, keys `at` + severities) and
`open_at(rows, t) -> dict`; rows have severity, status, first_seen, status_at, last_seen.

### Task 2: Worker `/jobs/spend` (app/worker.py, tests/test_worker_reads.py)
`GET /jobs/spend?workspace=&days=` (1..366) → `[{"day": k, "cost_usd", "input_tokens", "output_tokens", "runs"}]`, k days
ago, only days with runs; archived included; other workspaces never.

### Task 3: `/api/overview` additions (app/web.py, tests/test_overview.py)
`trend`, `new_30d`, `fixed_30d`, `open_30d_ago`, app `open_30d_ago`, env `tests` (≤8 completed runs, counts by
severity), `spend` (`{"days":30,"total_usd","runs","by_day"}` or null).

### Task 4: Overview UI (frontend/src/overview-charts.jsx, main.jsx, style.css, tests/test_overview_ui.py)
Headline row, TrendChart (range 30/90/365), per-app ▼/▲ and per-env TestLine, RunningNow with live findings, SpendPanel.
Pure helpers in frontend/src/overview-model.js tested from Python via node.

### Task 5: version, guidelines, suite, browser check, final review.
