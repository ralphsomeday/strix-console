# Claude sets up and runs assessments: build plan (UI 0.24.0)

**Goal:** access keys with a level, so Claude can set up and, within a weekly limit, run assessments over MCP.
**Spec:** [the design](../specs/2026-12-16-claude-setup-and-runs-design.md). Executed inline, test first, one fresh review.
**Constraints:** additive migrations; existing keys behave as in 0.23.0; UI routes and tools call the same functions.

## Files
| File | Holds |
|---|---|
| `app/mcp.py` | Tool list per level, argument checks, level labels. No database |
| `app/mcp_spend.py` (new) | The weekly limit: used, reserve, settle, release. Takes a connection |
| `app/goals.py` (new) | The UI's goals and the rules of engagement, for plans Claude creates |
| `app/web.py` | Shared save functions, the tools, key routes, the settle step of the minute loop |
| `app/worker.py` | `request_id` on a job; `/jobs/summary` also says tokens, start and request id |
| `app/migrations.py` | Web v17, Worker v11 |

## Decisions, beyond the design
- A reservation counts for 7 days from its start, and for as long as its run is queued or running.
- A cost becomes final 10 minutes after the end: a cancelled run's last usage arrives late. A run that never left the
  queue cost nothing. Everything else unknown counts the full budget.
- The minute loop asks the Worker about starts whose answer never came: found, the run is linked to its environment;
  still unknown after 10 minutes, the reservation is released. Otherwise such a run would show without an environment.
- Turning off a schedule that is already off changes nothing, so Claude can't take over "who turned it off".
- Claude can't save a schedule while a colleague's plan edit waits for its owner: saving would accept that edit.
- Making a CI token takes a schedule away from the key.
- Plans Claude creates start from the UI's goal texts and always keep the rules of engagement.

## Tasks
1. Levels, limit, change log: `tests/test_mcp_access.py`.
2. Setup tools: `tests/test_mcp_setup.py`.
3. Runs and schedules: `tests/test_mcp_runs.py`, `tests/test_worker_request_id.py`.
4. UI: `tests/test_mcp_access_ui.py`, `tests/test_assessment_source.py`.
5. Texts and version 0.24.0, `checks.yml`, migration counts.
6. Full suite, official MCP client per level, browser at three widths, fresh review of the branch.
