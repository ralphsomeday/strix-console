# MCP server: Claude reads and updates findings (UI 0.23.0), then starts by itself (0.24.0)

Status: step 1 approved and built (0.23.0). Step 2 is not approved to build yet.

Decided while building: a small hand-written endpoint instead of the MCP library (five tools, no session, no new
dependency); Claude never changes a finding a person accepted or dismissed; a person can confirm a false positive set by
Claude, which makes it final.

## Why
The owner wants a loop that runs without opening the Console: a scheduled scan finds something, Slack gets a short
summary, Claude picks the findings up, fixes them or dismisses them with a reason, and the next scan checks the result
and knows more than the last one.

## What exists
- Slack gets a summary of new findings per run (incoming webhook). That is enough: no report in Slack.
- The next scan of an environment is told about earlier findings, their status and the team's note (`history_brief`),
  at most 3,000 characters, notes cut at 300. Fixed ones are re-tested.
- Findings change status only from a signed-in browser, or from Linear.

## Goals, step 1 (0.23.0): the MCP server
- The Console serves MCP at `/mcp` (Streamable HTTP). Same service: no new Railway service or variable, so the template
  gets it with the normal update.
- **Settings → Integrations → Claude (MCP):** create an access key (shown once), see when it was last used, revoke it.
  The card shows the URL and how to add it as a connector in Claude.
- Tools: `list_assessments`, `get_report`, `list_findings`, `get_finding`, `update_findings` (several at once: ID,
  status, note).
- Claude may set **open**, **fixed** and **false positive**. A note is required for the last two.
- Findings show who changed them ("Claude, key of <operator>"), and linked Linear issues move as they do today.
- Slack gets one line per batch: "Claude updated 4 findings: 3 fixed, 1 false positive", with the dismissed titles.
- More memory for the next scan: up to 6,000 characters, notes up to 500, within the existing instruction limit.

## Goals, step 2 (0.24.0): start Claude after a scan
- The same card takes the API trigger of a Claude scheduled task (URL and token, stored encrypted). When a run ends with
  new or reopened findings, the Console calls it once with the assessment ID.
- Until then, a Claude scheduled task at a fixed time after each scan (for example Wednesday and Sunday at noon) does the
  same job with no Console change.

## Non-goals
- No full report in Slack and no replies read from Slack.
- Claude cannot start or stop scans, spend budget, set "accepted risk", delete anything, or read personas, passwords,
  model keys or settings.
- The Console does not merge code. Claude opens a pull request in its own environment; who merges is decided there.

## Safeguards
- **A wrong "false positive" must not hide a real hole.** One set by Claude is re-checked by the next scan, and reopened
  if it still reproduces. One set by a person keeps today's meaning: do not report again.
- **"Fixed" means a fix exists:** set it when the pull request is open, with its link in the note. If it is not live by
  the next scan, the finding reopens by itself.
- The key is stored as a hash, works for one workspace, acts as the operator who made it and stops with their access.
  Wrong keys get the same 401; calls are rate limited and recorded.
- Reports quote text from the tested site. Tool results label it as evidence, not instructions.

## Approaches
1. **MCP in the Console, with an access key (chosen):** Claude connectors accept a fixed `Authorization` header, so no
   sign-in flow is needed. Anyone holding the key can read exploit details of that workspace until it is revoked.
2. MCP with OAuth through Keycloak: each person signs in as themselves. Needs client registration and public metadata on
   every installation, much more setup. Can be added later on the same URL.
3. A separate MCP service: one more service to deploy and pay for, and a second path to the same data.

For starting Claude: the task's API trigger (chosen; Anthropic marks it experimental, so it stays optional and a failed
call shows on the card and in Slack). Mentioning @Claude from the Slack webhook was dropped: the docs do not say it
reacts to messages posted by apps.

## To prove before release
- A real Claude connector can add the URL with a key, list findings and update one (on a test installation).
- Whether a scheduled task can call `update_findings` without a person approving; if not, the card explains the setting.
- The Console must be reachable from the internet over HTTPS; the card says so when it is not.

## Left to the builder
- MCP library or a small hand-written endpoint, paging and size limits, exact wording (docs/ui-guidelines.md).
