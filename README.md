# RailGenius Strix Console

UI **0.25.0** · React 19.3.1 · Vite 8.4.2 · Tailwind CSS 4.3.5

An independent private-team interface for authorized Strix assessments, with Keycloak authentication. This is not the proprietary Strix hosted cloud product.

## What it does

- Public landing page at `/`; authenticated application at `/app`.
- Duplicate a prior assessment into an editable draft; authorization must be confirmed again and no scan launches automatically. Archive/restore preserves configuration, logs and reports; running assessments must be stopped before archiving.
- Direct routes: `/app/new`, `/app/assessments/{id}`, `/app/settings?tab=llm`, `/app/settings?tab=installation`, `/app/settings?tab=integrations`.
- OIDC authorization code flow with PKCE and Keycloak MFA. Login preserves application deep links. Server-side sessions end after 1 hour without activity (`SESSION_IDLE_MINUTES`, 15 to 120; Keycloak follows the same value) and after eight hours at most; rejected sessions initiate reauthentication.
- UI-managed installation name and exact target allowlist. This is **one shared installation**, not isolated customer workspaces. Scan history and LLM connections are per operator; installation name and allowed targets are shared.
- Per-operator LLM connections: OpenRouter, Vercel AI Gateway, OpenAI, Anthropic, Google Gemini, DeepSeek, Moonshot and Azure OpenAI custom deployments. Keys are encrypted with Fernet in PostgreSQL using `SETTINGS_ENCRYPTION_KEY`; keys are not returned to the frontend or saved in browser storage.
- Settings saves remain in place; a bounded searchable model combobox supports pointer and keyboard selection.
- Live model discovery uses fixed provider metadata endpoints. Catalog availability and metadata acceptance do not prove model/scan compatibility or access permissions. Strix 1.8.1 configures one primary model per assessment. Its versioned upstream guide recommends GLM-5.3 through OpenRouter or Vercel AI Gateway; this project has not independently benchmarked that claim.
- The private worker receives selected credentials over private networking, queues an encrypted root-only credential envelope, and supplies only scan-required environment values to the scanner. Credential envelopes are removed after launch/cancellation; interrupted jobs are not resumed automatically.
- Optional read-only GitHub App repository connection. Google/GitHub identity-provider sign-in is configured separately in Keycloak. Those integrations need owner-provided OAuth credentials and are not enabled by this repository alone.

## Workspaces

- A **workspace** holds applications, environments, assessment plans, personas and assessments, plus its own allowed target hostnames (Settings → Workspace). Switch or create one from the card at the top of the sidebar; each browser tab works in its own workspace (`X-Workspace`).
- Everyone who can sign in sees every workspace and every assessment in it: assessments are shared. Who started and who stopped an assessment is shown on it. Archiving is personal.
- A new workspace starts with no allowed hostnames, so nothing can be tested until someone adds them. An empty workspace can be deleted; the last one cannot.

## Findings and the overview

- **Overview** (the first page of a workspace) shows open findings by severity, what was found and fixed this week, accepted risk, each application's open findings, when each environment was last tested, and what is running now.
- **Findings** are tracked across assessments from UI 0.14.0 on. A finding is matched to an earlier one by its environment (or target host) and its endpoint and class, so a repeat in a later assessment adds an occurrence instead of a new finding.
- Statuses: **Open**, **Fixed**, **Accepted risk**, **False positive**, each with an optional note and who set it. A finding marked fixed that is found again reopens and is flagged **Reopened**.
- **Not found in last run** is only a hint: the last assessment of that environment did not report it. It never closes a finding; mark it fixed once you have checked.
- **Workspace logo:** Settings → Workspace → **Upload logo** (PNG, JPEG or WebP, up to 1 MB). It replaces the initials in the workspace switcher; the Console stores it re-encoded as a PNG of at most 256 px.
- **Model connections per workspace:** Settings → LLM connection → **Available in** makes a connection available in all workspaces or only the ones you pick. Assessments, plans and the copilot in a workspace offer only the connections available there; if your default isn't, the first one that is gets used. Keys stay private to your account.
- **Plans can be duplicated:** **Duplicate** on a plan opens a copy ("Name (copy)") to adjust and save as a new plan.
- **Graph, Timeline and Coverage (0.17.0):** a finished assessment shows what the agents did: how the goal was split into agent tasks, what each learned and which findings it reported (Graph), in what order (Timeline), and which hosts and paths they tested or only saw (Coverage). See "Assessment activity" below.
- **Slack and Linear (0.16.0):** a Slack channel hears about runs with something new, failed or stopped runs and paused schedules; new critical and high findings open Linear issues by themselves (5 per run), any finding has a **Create Linear issue** button, and status stays in step both ways. See "Slack and Linear" below.
- **Steady loading (0.15.1):** stepping between findings keeps the dialog size and loads the next one ahead; pages show their heading and placeholders while data loads, with no fake zeros or late push-down.
- **Schedules and CI triggers (0.15.0):** run an environment daily, weekly or from CI as its owner; schedules pause with a reason instead of failing quietly; scheduled runs show what is new since the last run. See "Schedules and CI triggers" below.
- **Agent-ready report (0.14.12):** the PDF and a new "Report for an AI agent (.md)" download list every finding of the run
  most severe first with stable IDs (F-1, F-2 ...): status and note, application and environment, endpoint, CWE, history,
  description, impact, remediation and, from this release on, the reproduction steps (PoC, analysis, evidence, how to verify
  the fix) kept with the run on the Worker. A section tells an AI agent how to work through them; the Strix narrative follows.
- **Report and dialogs (0.17.3):** the PDF has a cover with the goal and severity counts, a findings table that gives
  the title room (no justified word gaps), tinted severities, light rules, a running header and page numbers, and
  numbered lists that start past 1 stay lists. "Where" names the host when the endpoint wasn't recorded. Every
  confirmation (delete, start, repeat the last assessment) is the Console's own dialog, never the browser's.
- **Overview counts every finding (0.14.12):** Info is its own level (it was counted as nothing), a False positive tile sits
  beside Accepted risk, and "Highest open findings" lists the five most severe open findings.
- **Step through findings (0.14.11):** a finding opened from Findings or from an assessment has previous/next arrows (and the ←/→ keys) to move through the list without closing it.
- **Copilot knows the page you are on (0.14.10):** on an assessment it sees its status, budget, time limit, steps per agent, live progress and findings; on Findings it sees the list and the finding you opened. It can open pages for you and propose that page's actions (raise the budget, stop the assessment, change a finding's status) as a card you click.
- **Exploration graph and live findings (0.25.0):** an assessment's Graph is a canvas you pan and zoom, with a minimap: Start,
  agents, what they learned and the vulnerabilities they proved, in columns joined by labelled lines. Click an agent to
  light its chain, a vulnerability to open it. While an assessment runs, "Findings so far" lists what the agents have
  reported, newest first, each opening in place (description, impact, how to fix); tracking starts when it ends.
- **Claude sets up and runs assessments (0.24.0):** give an access key more than findings. With "setup", Claude creates and edits applications, environments and assessment plans; with "runs", it also starts and stops assessments and keeps schedules, within a weekly spending limit you set. Every change is listed with its old and new value.
- **Claude reads and updates findings (0.23.0):** the Console is an MCP server. Create an access key in Settings → Integrations, add it to Claude as a connector, and Claude can read reports and mark findings open, fixed or false positive. See "Claude (MCP)" below.
- **How long each assessment took (0.22.0):** the assessment page, the PDF report and the report for an AI agent show when it started, when it ended and the duration. Time in the queue is left out; runs from before 0.22.0 have no recorded start, so theirs is approximate.
- **Where each assessment came from (0.21.0):** every assessment shows whether it was started by hand, by a schedule or from CI. Filter the Assessments list by source (All, Manual, Scheduled, CI, with counts) or group it by source; the address keeps the view, so a refresh or a shared link shows the same list.
- **Your coding agent's reply, recorded in one click (0.20.0):** an assessment's findings carry the IDs its reports use (F-1, F-2 ...). Give a coding agent the report for an AI agent and the prompt from **Copy prompt for your coding agent**; paste its reply (`F-3 | fixed | what changed`) into Copilot on the assessment, and it proposes every finding's status and note in one card that you apply with one click.
- **Copilot answers read like a document (0.17.1):** tables, bold, lists, code and links in an answer are shown formatted instead of as raw Markdown symbols.
- **Copilot works inside dialogs:** with a plan, environment or persona dialog open, Copilot opens beside it and can fill every field, including a plan's skills.
- **Each assessment lists its findings** under Findings on its page, with their current status; a row opens the same detail as on the Findings page.
- **Deleting assessments.** In **Archived**, select finished assessments and choose **Delete selected**. After a confirmation, the Worker removes the report, logs, step map, stored results and run folder for everyone, and records who deleted it. Only archived, finished assessments can be deleted. Tracked findings keep their history; the deleted run shows as *Assessment deleted*.
- **The agent learns from earlier runs.** When an environment is assessed with a plan, the instructions sent to Strix end with a short brief of what earlier assessments of that environment found and what the team decided: still open (re-confirm briefly), fixed with its note (verify the fix and try to bypass it), accepted risk and false positives (do not report again). False positives set by Claude are the exception: the agent tests each once more. It is bounded to 6,000 characters, never shortens the plan's own instructions, and appears in the run's configuration. Turn off **Brief the agent on earlier findings** in a plan for a fresh-eyes test. Notes you write on findings go to the model provider with the run.

## Applications, environments, plans and personas

- **Applications** hold **environments** (Staging, Production…). An environment is a name and its targets. Up to 50 applications and 10 environments each.
- **Assessment plans** say how to test: focus, instructions, depth, budget, time limit, steps per agent and model connection. A plan can be used on any environment of the workspace.
- **Run…** on an environment picks its targets (all by default), a plan (the last one preselected) and its personas, and starts an assessment owned by whoever clicks. **Run again** repeats the last choice in one click.
- **Personas** are test accounts that belong to one environment (name, role, description, avatar, username, method). The sign-in page is one of the environment's targets plus a path such as `/login`. Copy a persona to reuse it in another environment. Passwords, TOTP seeds and session tokens are sealed with `PERSONA_SECRET` and never returned to the browser.
- During a scan, agents run `persona password customer-a`, `persona code customer-a` (current TOTP code; the seed never leaves the Worker) or `persona session customer-a`. The command talks to a loopback helper on the Worker (`PERSONA_HELPER_PORT`, default 48100) with a per-assessment token that is dropped when the scan ends.
- Every secret is scrubbed from stored logs, progress, step maps and reports, in raw, URL-encoded and JSON-escaped form. The brief that introduces the personas contains no secrets. Assessments with personas add the IDOR, function-level authorization and business-logic checks.

## Schedules and CI triggers (0.15.0)

An environment can run on a schedule: pick a plan, targets and personas, then **Daily**, **Weekly** (with days) or **CI only**,
a time and a time zone. A schedule runs as the operator who set it up, on their default connection in the workspace and
within their budget ceiling. Anyone in the workspace can see schedules and turn one off; only the owner edits, turns it
back on, deletes it or manages its CI token.

A schedule pauses itself, and says why on its row, when a run can't start for a lasting reason: the plan was edited
("Plan changed by Sam on 12 Dec: review", turned back on with **Use the updated plan**) or deleted, the budget is above
the owner's ceiling, or the owner hasn't signed in for 30 days. If the previous run is still going the slot is skipped; if
the Worker can't take a run it tries again at the next slot. Repository (white-box) plans can't be scheduled yet: GitHub
sign-ins expire after a few hours. Limits: 20 schedules per workspace, at most one timed run a day, 10 CI triggers an hour.

**CI trigger.** In the schedule dialog, **Create CI token** shows a token once. Save it as a CI secret and call:

```bash
curl -fsS -X POST "https://<your console>/api/trigger/<schedule id>" -H "Authorization: Bearer $STRIX_TRIGGER_TOKEN"
```

The answer (202) holds the run's `id`, a `status_url` (same token) with status and `findings.new` / `total` /
`by_severity`, and the assessment's `url`. 409 means the previous run is still going or the schedule is off (with the
reason); 429 means more than 10 triggers in an hour. The token only starts and reads this schedule's runs. Scheduled and CI
runs say so on the assessment ("Schedule: Weekly buyer check (runs as Alex)") with "N new since the last run".
Set `SCHEDULES_DISABLED=1` on the Console to stop timed runs (CI triggers still work).

## Assessment activity (0.17.0)

A finished assessment has an **Activity** panel with three tabs, all read from one record the Worker keeps when the run
ends (`run_events`):

- **Graph:** Goal → Agents (nested by who started whom) → What they learned (each agent's closing summary and its note
  titles) → Findings. Click an agent to highlight its branch and read its task and result; click a finding to open it.
- **Timeline:** agents starting and finishing, notes, findings and the end of the assessment, with time since the start.
  **Show all steps** adds every tool step; filter by agent.
- **Coverage:** per host, every path an agent sent something to ("tested by …") or only saw as a link on a page it
  opened ("seen, not tested"), with findings per path by severity. Hosts outside the run's targets are listed as
  **Out of scope**. It is not a full inventory of the application.

Nothing private is kept: no tool output except link URLs on opened pages, no query strings or fragments, credentials in
step texts masked, private reasoning (`think`) and note bodies left out. Runs from before 0.17.0 show a partial view
built from their step map (no tasks, summaries or pages seen): Timeline and Coverage only, no Graph.

## Slack and Linear (0.16.0)

Connect them per workspace in **Settings → Integrations**. Both secrets are stored encrypted and never shown again.

**Slack.** In Slack, add an *Incoming Webhook* to the channel and paste its URL (`https://hooks.slack.com/services/…`).
The channel gets one message when a run finds something new ("2 new since the last run: 1 High, 1 Medium", with the top
five titles and their Linear keys), a warning when a run fails, times out or stops at its budget, and a line when a
schedule pauses itself. Scheduled and CI runs with nothing new post a short "nothing new" line; manual ones stay quiet,
and stopping your own run never posts. Messages carry titles and severities only, never reproduction steps.

**Linear.** Paste a Linear API key (in Linear: Settings → Security & access → Personal API keys → New key), pick a team and optionally a label, and choose whether issues include the steps to
reproduce (anyone who can read the issue sees how to exploit it). Create the key as a dedicated member such as
"Strix bot": that member is the author of every issue and comment.
- A new critical or high finding opens an issue by itself: at most 5 per run, the most severe first; the rest are listed
  in one extra issue ("7 more critical/high findings from the run of 14 Dec"). Every finding also has a **Create Linear
  issue** button. One finding has one issue; later runs comment ("Seen again in the run of …") instead of filing more.
- Status moves both ways. Marking a finding fixed, accepted or a false positive in the Console moves the issue to Done
  or Canceled with a comment; closing the issue in Linear marks the finding fixed until the next run confirms it ("Not
  found in the run of …: fix confirmed") or finds it again, which reopens the issue.
- Linear sends changes back only when the key belongs to a Linear **admin** (who may create webhooks) and the Console is
  reachable over HTTPS. Otherwise Linear connects one way and the card says why. Linear calls
  `PUBLIC_BASE_URL/api/integrations/linear/webhook/<workspace>`; set `INTEGRATIONS_PUBLIC_URL` to use another public
  address (for example a tunnel to a local Console).
- Connecting never creates issues or messages for runs from before it.

Deliveries are queued: if Slack or Linear is down they are retried (after 1, 5, 15 and 60 minutes, then every 6 hours
for a day). A revoked key or removed webhook stops the queue and the card says "Needs reconnecting".

## Claude (MCP) (0.23.0, access levels 0.24.0)

The Console serves MCP (Streamable HTTP) at `PUBLIC_BASE_URL/mcp`, in the same service: nothing extra to deploy or set.

**Connect.** In **Settings → Integrations → Claude (MCP)**, create an access key; it is shown once. In Claude, add a
custom connector with the URL and the key (choose API key, sent as `Authorization: Bearer`; if Claude only offers
request headers, pick `authorization` and type `Bearer ` before the key). On Team and Enterprise an owner adds it for the
organization, and everyone who uses the connector uses that key. In Claude Code, set the key as an environment variable
and add it with `claude mcp add --transport http strix "$URL" --header "Authorization: Bearer $STRIX_MCP_KEY"`.

**Access levels.** Each key has one, and Claude only sees the tools of its level:

| Level | Claude can |
|---|---|
| Findings (default, and every key from 0.23.0) | Read reports and findings; mark findings open, fixed or false positive |
| Findings and setup | Also create and change applications, environments and assessment plans, and turn schedules off. It can't start anything |
| Findings, setup and runs | Also start, follow and stop assessments, and create, change and turn on schedules, within a weekly limit |

So with the last level you can ask: "Create the application Customer portal with a Staging environment, make an access
control plan for it and test it every Wednesday and Sunday at 7:00."

**The weekly limit** is in dollars per rolling 7 days, for what Claude starts and for the schedules it keeps. A queued or
running assessment counts its full budget, a finished one what it cost, or its full budget when the cost isn't known. Your
own budget ceiling still applies to each one. One key per workspace can have this level. Over the limit, a start is
refused and a scheduled run is skipped, with the reason on the schedule and in Slack.

**Schedules.** Claude keeps the schedules of the person who made the key, never a colleague's or one that CI can start. It
can turn one on only if it turned it off itself, or if its own plan edit paused it. Save or turn on a schedule in the
Console and it is yours again, outside the limit.

**Updating.** Update the Worker as well as the Console: with an older Worker, Claude's starts are refused and its schedules wait.

**Changing access.** The person who made the key can raise its level or limit; anyone in the workspace can lower or revoke
it. That turns off the key's schedules and can stop its running assessments. The card lists what Claude did last, with the
old and new value. Refresh the connector's tools in Claude after a change of level.

**Findings.** Claude can list assessments, read a report, list and read findings, and update up to 50 findings at once to
open, fixed or false positive. The last two need a note (the pull request, or why it is not real). Findings show "Claude
(key of <operator>)", linked Linear issues move, and Slack gets one line per batch with the titles Claude dismissed.

**What no key can do:** add an allowed host, raise a budget ceiling, accept a risk, change a finding a person accepted or
dismissed, delete or archive anything, read passwords or model keys, create personas, or run a plan with a GitHub
repository. There is no tool for it, so a tested page that tries to steer Claude can't reach it either.

**A wrong dismissal doesn't hide a hole.** The next assessment tests a false positive set by Claude once more, and it
reopens if it still reproduces. One set by a person keeps its meaning: do not report again. A fix that doesn't hold
reopens as before.

**The key.** Stored as a hash, for one workspace, limited to 120 calls a minute; calls are recorded for 30 days. It acts
as the operator who created it and pauses when they haven't signed in for 30 days. Revoke it on the same card. Anyone
holding it can read how to exploit that workspace's open findings and do what its level allows, so treat it like a password.

**Behind a firewall or IP allowlist.** Claude's connectors call from Anthropic's servers, not from your computer. Let
Anthropic's published outbound addresses reach the path `/mcp` only, and keep the rest of the Console closed. Those
addresses are shared by every Claude customer, so the key stays the real lock. See
https://platform.claude.com/docs/en/api/ip-addresses. Claude Code calls from the machine it runs on.

## Persona inboxes

A persona that signs in by email link gets a test inbox when it is created; any other persona can get one too, for
one-time codes or verification mail. Its address becomes the persona's username. During an assessment agents request
the link on the sign-in page and run `persona link NAME`, which waits up to a minute for mail that arrived after the
assessment started and returns the first link (or the code). The inbox's own password is sealed with the persona's
other secrets and scrubbed from logs and reports. Open a persona's address on the Personas page to see its last 7 days
of mail (subject, sender, time and links, never the body).

| Inbox type (`INBOX_PROVIDER`) | What it is | Needs |
|---|---|---|
| `mailtm` (default) | Free public disposable inbox from [mail.tm](https://mail.tm). Mail kept about 7 days. Test accounts only. | Nothing |
| `testmail` | Private inbox from testmail.app | `TESTMAIL_API_KEY`, `TESTMAIL_NAMESPACE` |
| `mailosaur` | Private inbox from Mailosaur | `MAILOSAUR_API_KEY`, `MAILOSAUR_SERVER` |
| `webhook` | Your own test subdomain, forwarded to the Console | `INBOUND_DOMAIN` and a forwarding rule: see `deploy/inbound/README.md` |

## Assessment copilot

**Copilot** is a side panel that opens on any page (the button at the top right, or ⌘K / Ctrl+K) without leaving it. It sees the page and the form that is open (never secret fields) and can fill that form for the operator to review and save, or propose an environment, plan and personas as cards. It is a Pydantic AI agent served by the Console over the AG-UI protocol (`POST /api/copilot`) and runs on the signed-in operator's default model connection. It reads the scope, ceilings, applications and personas (never their secrets), checks each draft against the scope and ceilings, and shows it as a card. Nothing is saved, run or spent until the operator clicks Save or Run, and persona secrets are always typed into the persona form by a person. The browser side uses `@ag-ui/client`; CopilotKit can replace the panel later without backend changes (its runtime-less mode is an Enterprise-tier feature).

## Validation and limits

The original Strix 1.8.1 Railway runtime passed candidate/fresh-install core tool/browser/persistence checks. The live preview passed HTTPS, real Keycloak MFA/PKCE, anonymous API rejection, authenticated private-worker connectivity, CSRF/target-scope rejection, settings save and deep-link navigation, and logout. Temporary validation accounts were removed.

Local tests cover encrypted provider storage, write-only readback, per-operator isolation, validation input redaction, allowlisted metadata-only provider checks/model discovery, key removal, bounded session renewal/expiry, private-worker authorization, encrypted queue credentials and cleanup.

**A real AI-driven assessment and real GitHub source connection remain unvalidated.** No real provider completion was requested by the automation during those checks. Owner-triggered attempts reached the provider and one reported exhausted OpenAI credits. The console now checks model/billing access with a bounded 16-output-token request before queuing a scan; this can incur provider usage. It does not expose a universal balance API or guarantee enough remaining credit for the full scan. A configured key is not proof of a successful assessment.

The initial live AI attempt exposed a wrapper import collision before scan startup; 0.2.2 imports the CLI module explicitly and validates `strix --help` during image builds. A completed AI assessment still requires separate validation.

The worker is a serial, trusted-team prototype with per-scan Unix identities. This is not a hardened hostile-tenant sandbox or a complete network egress boundary. Do not market it as a public multi-tenant scanning service. Reports are bounded plaintext downloads. Model budget estimates can overshoot; hosting is billed separately.

## Local development

Python 3.14, Node 24 and Docker Compose are required.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
python3 deploy/local_setup.py
docker compose -p rg-strix-ui-1212 --env-file .private/local.env -f compose.local.yaml up -d
python3 deploy/local_run.py
cd frontend
npm ci
npm run dev
```

Generated local credentials stay in `.private/`. The isolated local worker fixture is for integration testing only. Never enable fixture execution in a live deployment. The legacy `deploy/demo.py` previews the original 0.1 UI; use the Vite frontend for current design work.

For checks, run `python tests/test_launcher.py`, `python tests/test_settings.py`, `python tests/test_worker_queue.py`, `python tests/check_release.py` and `npm run build` in `frontend/`. Metadata calls in tests are mocked. No real scan is started by these checks.

Clean up only the exact recorded local test processes and the `rg-strix-ui-1212` Compose project/volume after testing; never target another app stack. Do not retain obsolete automation-created template clones or test projects.

## Railway deployment and credentials

See `deploy/railway/README.md` for service layout, first-login credentials, required references and how to put the Console on a custom domain (0.17.4: add the domain, redeploy Console and Keycloak; Keycloak updates the sign-in callback itself). New releases are announced in the Console (0.18.0): under the version in the sidebar and in the Settings heading, with what is new and how to update; workspaces with Slack connected also get one message per release in their channel. The Console asks GitHub for this repository's latest release at most every 6 hours and sends nothing about your deployment; set `UPDATE_CHECK_DISABLED=1` on the Console to turn the check off. For email, watch this repository on GitHub for releases (Watch → Custom → Releases). Keep `SESSION_SECRET`, `SETTINGS_ENCRYPTION_KEY`, `PERSONA_SECRET`, database secrets and worker tokens stable across deployments. Back up the encryption key separately with database recovery material; changing it without migration makes saved provider keys unreadable.

The current authenticated preview serves its compiled frontend and API on one origin. The frontend is static-build compatible; splitting it into a free Railway Website requires a separately validated cookie/CORS topology. Do not claim that migration is already complete. See `deploy/STATIC-HOSTING.md`.

Initial operator credentials force password change and MFA enrollment. Keycloak's `KC_BOOTSTRAP_ADMIN_USERNAME` and `KC_BOOTSTRAP_ADMIN_PASSWORD` bootstrap a temporary administrator on an empty database only; changing environment values later does not rotate existing accounts. Replace the temporary administrator after establishing permanent MFA-protected administration.

## Attribution

Assessment engine: [Strix](https://github.com/usestrix/strix), Apache-2.0. Authentication: [Keycloak](https://www.keycloak.org/). Original interface by RailGenius, inspired by general developer-dashboard patterns. No proprietary Strix Cloud or Mobbin assets are included.

## Target firewall preparation

The scanner connects from the **Worker** service’s outbound addresses. The console URL is an inbound address and cannot identify scan egress. Normal Railway egress is not a permanent allowlist. Static outbound IPv4 addresses require an eligible plan (currently Pro); enabling them requires redeployment, every assigned address must be included, and moving regions changes them. Addresses may be shared. No plan upgrade or firewall exception is enabled automatically.

For authorized tests, inspect the target firewall logs, scope any exception to the worker’s known static addresses, the intended target and test window, and remove temporary exceptions afterward. Vercel may apply WAF, bot or system-level mitigations; choose the rule corresponding to the observed block. Do not disable protections globally or treat an IP allowlist as authentication. See [Railway static egress](https://docs.railway.com/networking/static-outbound-ips) and [Vercel Firewall concepts](https://vercel.com/docs/vercel-firewall/firewall-concepts).

`MAX_SCAN_BUDGET_USD` on **both Console and Worker** controls the per-assessment ceiling, independently from Railway hosting. The default is $0.25 and the owner-approved deployment ceiling is $50, with a personal ceiling editable under Settings → Budgets; the request schema supports a finite amount up to the $50 deployed guard. Changing the ceiling does not authorize an agent to spend on model calls. Assessment budgets are estimates rather than guaranteed provider-side caps.

### Parallel scans and spend

| Variable (set on Console; Worker references it) | Default | Meaning |
|---|---|---|
| `MAX_CONCURRENT_SCANS` | 1 | Scans one Worker replica runs at the same time (1–8). Each scan gets its own folder, `/tmp`, mount namespace and proxy port. Scans on one replica still share its loopback network, so one scan's agents could read another's proxy history, including persona sign-ins: keep 1 when concurrent scans use different personas or teams, and add replicas instead. |
| `MAX_TOTAL_RUNNING_BUDGET` | 50 | Combined budget of all running scans, in USD. A queued scan waits ("Waiting for budget room") until it fits. Empty means no combined cap. |
| `MAX_AGENT_TURNS` | 500 | Most steps one agent may take (up to 5,000). Strix's own default is 500; budget and time limit still end the scan. |
| `MAX_QUEUED_SCANS` | 5 | Queued plus running scans allowed at once; more are refused with 429. |
| `SESSION_IDLE_MINUTES` | 60 | A sign-in ends after this many minutes without activity (15 to 120); eight hours is the maximum whatever this is. Set it on Console and Keycloak (or reference the Console value from Keycloak): Keycloak applies it on every start. |

Worst-case model spend at any moment is `min(MAX_TOTAL_RUNNING_BUDGET, replicas × MAX_CONCURRENT_SCANS × MAX_SCAN_BUDGET_USD)`. A running scan's budget can be raised from its details page, up to the operator's ceiling and within the combined cap; at its limit the scan still winds down and writes its report.

The Worker may run more than one replica: jobs are leased from Postgres, every replica appears on the Queue page, and if a replica stops, its scans are marked interrupted within about a minute. Each replica needs memory for `MAX_CONCURRENT_SCANS` browsers and proxies; raise the Worker's memory before raising either number.

### Personas and inboxes

| Variable | Set on | Default | Meaning |
|---|---|---|---|
| `PERSONA_SECRET` | Console | generated | Seals persona passwords, TOTP seeds, session tokens and inbox credentials. Keep it stable: changing it makes saved personas unreadable. |
| `INBOX_PROVIDER` | Console | `mailtm` | Test inbox type an email-link persona gets unless it picks another: `mailtm`, `testmail`, `mailosaur` or `webhook`. |
| `TESTMAIL_API_KEY` | Console (Worker references it) | empty | testmail.app API key, for `testmail` inboxes. |
| `TESTMAIL_NAMESPACE` | Console | empty | testmail.app namespace; addresses are `NAMESPACE.PERSONA@inbox.testmail.app`. |
| `MAILOSAUR_API_KEY` | Console (Worker references it) | empty | Mailosaur API key, for `mailosaur` inboxes. |
| `MAILOSAUR_SERVER` | Console | empty | Mailosaur server ID; addresses are `PERSONA@SERVER.mailosaur.net`. |
| `INBOUND_DOMAIN` | Console | empty | Your test subdomain for `webhook` inboxes; addresses are `PERSONA@INBOUND_DOMAIN`. |
| `INBOUND_SECRET` | Console | generated | Secret path segment of the public inbound URL `/inbound/<INBOUND_SECRET>`. Treat the URL as a password. |
| `CONSOLE_INTERNAL_URL` | Worker | Console's private address | Where the Worker reads own-domain mail, over Railway's private network only. |

Persona good practice:

- Use **dedicated test accounts** on staging, never a real person's account, and never production unless you accept the risk.
- Create **two per role** in different tenants or organisations (for example `customer-a` and `customer-b`), so agents can test whether one reaches the other's data.
- **Rotate** persona passwords after assessments that used them, and whenever a report or log is shared outside the team.
- The **model provider sees** whatever agents type, including persona passwords they use to sign in. Secrets are scrubbed from Strix Console's logs, progress and reports, but not from the provider's side. Use a provider and account you trust with test credentials.

Guided choices refresh from the latest stable Strix release’s official provider guide when the page is opened (cached for at most one hour). Labels distinguish upstream recommendations from inferred light/deep categories. Cybench’s official CSV is displayed separately, with task counts and methodology caveats; it is not an interchangeable Strix benchmark. No connection or assessment upgrades automatically.

Azure setup accepts a public `https://RESOURCE.openai.azure.com` root endpoint, private deployment name, API version and key. API-key authentication is supported; arbitrary custom gateway URLs, Entra ID and private-link setup are not included. Supply actual input/output token prices per million: deployment aliases may not be priced automatically. The key stays encrypted; validated Azure options and cost overrides are forwarded only to the private worker and dropped-privilege scanner. Live Azure access cannot be validated without the owner’s Azure resource/key.

An owner-triggered OpenAI scan subsequently passed basic access but was refused for cybersecurity risk. The UI explains the Daybreak API access requirement above raw diagnostics. A basic billing probe does not test cybersecurity permissions. Provider access must be approved and provisioned for the actual API organization/project; no automatic retry, provider switch or prompt rewrite is used to bypass a refusal.
