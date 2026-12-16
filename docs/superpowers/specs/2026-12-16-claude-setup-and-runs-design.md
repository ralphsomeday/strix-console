# Claude sets up and runs assessments (UI 0.24.0)

Status: access levels chosen by the owner; this design waits for approval. Builds on `2026-12-16-mcp-server-design.md`
(0.23.0). Starting Claude by itself after a scan, planned there as 0.24.0, moves to a later version.

## Why
The owner wants to ask Claude for what they do in the Console today: "Add our customer portal, test staging every
Wednesday and Sunday at 7:00 with a standard plan, focus on access control." With findings (0.23.0) that makes the whole
loop possible without opening the Console.

## Goals
- Each access key has a level, chosen when it is made:

| Level | Claude can |
|---|---|
| **Findings** (default, and every existing key) | What 0.23.0 does |
| **Findings and setup** | Also create and edit applications, environments and assessment plans, and turn schedules off |
| **Findings, setup and runs** | Also create, edit and turn on schedules, and start, follow and stop assessments, within a weekly spending limit |

- People see what Claude did: on the card, in Slack for anything that spends money, and as the source of an assessment.

## Non-goals: these stay in the Console
- Passwords, test accounts (personas), model keys, Claude's own keys, CI tokens, Slack and Linear connections, members.
- Allowed hosts and budget ceilings. Claude reads text from tested sites, so a page could try to steer it. With these
  fixed it can't test a new host or raise its own limits.
- Accepting a risk, deleting or archiving anything, raising the budget of a running assessment, creating workspaces.
- Plans with a GitHub repository: they need a person's GitHub sign-in. Claude can't add, remove or run one.

## Tools
`tools/list` only offers what the key's level allows; a call above the level is refused with the level it needs.

| Tool | Level | Does |
|---|---|---|
| `get_setup` | setup | Applications, environments, targets, persona names and roles, plans, schedules, allowed hosts, and the limits that apply |
| `save_application` | setup | Create, or change name and description |
| `save_environment` | setup | Create, or change name and targets |
| `save_plan` | setup | Create, or change name, goal, depth, budget, time limit, steps, skills, custom instructions, use of history |
| `turn_off_schedule` | setup | Turn any schedule of the workspace off |
| `save_schedule` | runs | Create, or change name, plan, targets, personas, days, time and timezone. Daily or weekly only |
| `turn_on_schedule` | runs | See "Schedules" |
| `start_assessment` | runs | Start an environment with a saved plan, targets and personas |
| `get_assessment` | runs | Status, progress, spend and number of findings |
| `stop_assessment` | runs | Stop an assessment started by this key or by one of its schedules |

- A save with an id changes only the fields sent; without an id it creates. Same limits, name rules and messages as the
  UI: both call the same functions.
- A result says what was saved, with ids and a link to the page, so Claude can show it.
- Ids from another workspace read exactly like ids that don't exist.

## Spending limit (level "runs")
- Required, in dollars per 7 days (rolling), prefilled with $10. It comes on top of the budget ceiling of the key's
  owner and the installation's limits, which still apply to each assessment.
- It covers assessments Claude starts and runs of schedules under the key (below).
- A finished assessment counts what it cost; a queued or running one counts its full budget. If the cost is unknown, the
  full budget counts; that includes a run that used tokens but reports $0, as models without a known price do. The check
  and the reservation are one step, so two calls at once can't both pass.
- A workspace has at most one key with "runs", so this limit is all Claude can spend there. Money a person adds to a
  running assessment in the Console doesn't count: a run never counts more than its original budget.
- A start that the Worker refuses gives its reservation back. After a timeout the reservation stays, and the retry carries
  the same request id to the Worker, which returns the assessment it already queued instead of a second one.
- Over the limit, a start is refused with what is left and when more frees up. A scheduled run is skipped, says why on
  the schedule and in Slack, and tries again at its next time.

## Schedules
- A schedule Claude creates runs as the key's owner and belongs to them, as if they had made it.
- Claude can edit and turn on only schedules of the key's owner. Saving or turning one on puts it under the key: its runs
  count towards the limit. When a person saves or turns it on in the Console, it leaves the key and its limit.
- Claude can turn on only a schedule that it turned off itself, or that paused because of its own plan edit. One that a
  person turned off, or that paused for a colleague's plan edit or another problem, needs its owner. So each schedule
  records who or what turned it off.
- CI schedules, and timed ones with a CI token, never go under a key: Claude can read them and turn them off, nothing
  else. Editing their plan pauses them as today, and the result of `save_plan` names them.
- Today, editing a plan pauses every schedule using it until its owner reviews it. That stays, with one exception: when a
  "runs" key edits a plan, enabled daily and weekly schedules of the key's owner accept the new plan and go under the key,
  unless a colleague's earlier edit still waits for review. Otherwise the loop stops each time Claude improves a plan.
  Other people's schedules still pause.
- Revoking a key or lowering it below "runs" turns off the schedules under it. The dialog names them first. Their owner
  can turn them on again, which takes them over. If Claude's assessments are still queued or running, the dialog offers to
  stop them too; otherwise they finish.
- A paused key (owner away 30 days) needs nothing new: schedules already pause for the same reason.

## Starting an assessment
- Targets must be in the environment, hosts in the workspace's allowed hosts, personas in the environment, as today.
- Refused while that environment already has a queued or running assessment, so a repeated call can't pay twice.
- It uses the plan's model connection when it belongs to the key's owner, else the owner's default, as schedules do.
- Source is **Claude**: a tag, filter and group next to Manual, Schedule and CI, and in the reports. Scheduled runs stay
  "Schedule". Slack gets the same end summary as for scheduled runs.

## Screens: Settings, Integrations, Claude (MCP)
- **Create key:** name, then three radio options with one line each. "Runs" also shows the weekly limit and a required
  checkbox: "I'm allowed to have this workspace's allowed hosts tested, including hosts added later", with today's hosts
  listed. Raising an existing key to "runs" asks it again. Only people can add hosts.
- **Key row:** level and, for "runs", "$3.20 of $10 used in the last 7 days".
- **Change access:** level and limit of an existing key, because Claude can't edit a saved connector's key. Only the
  person who made the key can raise either; anyone in the workspace can lower them or revoke the key. After a change of
  level, Claude may need the connector's tools refreshed; the card says so.
- **Recent changes:** the last 20 things Claude created, changed, started or stopped, with time, key and link. A change
  shows the old and new value, so a person can put it back.
- Slack: one line when Claude creates, changes or turns a schedule on or off, or starts or stops an assessment. Not for
  applications, environments and plans.

## Data
- `mcp_keys`: level (default "findings") and weekly limit. `schedules`: the key it is under and who or what turned it off,
  both empty for all existing ones. The Worker's jobs: the request id of a start.
- New tables: runs counted per key (budget reserved, final cost) and the change log. Kept when a key is revoked, removed
  with the workspace. Additive only; existing keys keep working unchanged.

## Approaches
1. **Access levels on each key (chosen):** works unattended within limits a person set once.
2. Approve each change in the Console: safer, but every change waits for a person, so the loop stops.
3. One key that can do everything: simplest, but every key that only needs findings could also spend money.

## To prove
- Each level's tools with the official MCP client, and refusals one level up.
- Two starts at once at the edge of the limit: one passes. A failed start gives its reservation back.
- The sentence under "Why", from a real Claude connector on a test installation, gives the right setup.
- Before building: the 0.23.0 connector works against a deployed Console.

## Public texts
The README, the release notes and the drafted template page and article say Claude can't start scans. They change with
this version to: only with a key that allows runs, within its weekly limit.

## Left to the builder
Exact tool schemas, table names, wording (docs/ui-guidelines.md), and how progress is summarised.
