# Assessment source: tag, filter and group (UI 0.21.0)

## Why
Ralph wants to tell at a glance whether an assessment was started by hand, by a schedule or from CI, and to look at
each kind on its own: one-off tests apart from the recurring ones.

## What exists
Every assessment already records how it started (`job_environments.trigger`: manual, schedule or ci, plus
`schedule_id`), and `GET /api/jobs` already returns it per job as `trigger: {kind, schedule_name, ...}`. Rows from before
0.15.0 have no trigger and count as manual, which is true. Scheduled and CI rows show "Schedule: name" / "CI: name";
manual rows show nothing.

## Goals
- Every row on the Assessments page (Recent and Archived) shows its source: **Manual**, **Schedule** or **CI**; for
  schedules and CI, the schedule's name stays as today.
- A filter above the list: **All · Manual · Scheduled · CI**, each with its count.
- A **Group by source** switch: three sections, Manual, Scheduled, CI, each newest first, each with its count; empty
  sections are left out.
- Filter and grouping live in the address (`?source=ci&group=source`), so a refresh, a shared link or Back keeps them.
- Copilot sees each assessment's source on that page.

## Non-goals
- No grouping per schedule (Ralph chose by source).
- No database change and no backfill: the source is already stored.
- Findings pages and reports do not change.

## Approaches
1. **Filter and group in the browser (chosen):** the list already carries the source; the page filters and groups what
   it has. No server change, instant.
2. Filter on the server (`/api/jobs?source=`): only worth it if the list were paged; it is not (it shows recent
   history), and counts per source would need a second query.
3. Per-schedule groups: dropped, Ralph picked by source.

## Details left to the builder
- Selection and bulk actions keep working on what is shown; "select all" selects the visible rows only.
- An empty filter says so in one line ("No scheduled assessments yet") instead of an empty table.
- Wording and spacing follow docs/ui-guidelines.md; the filter matches the existing Recent / Archived tabs.
