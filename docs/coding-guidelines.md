# Strix Console coding guidelines

How we build and change this project. Read this before a change; check the change against it before a release.
Screen-level rules (forms, spacing, wording, dialogs) live in [ui-guidelines.md](ui-guidelines.md) and are part of these guidelines.

## The stack

| Layer | What we use | Where |
|---|---|---|
| Console API | FastAPI on Python 3.14, psycopg 3 | `app/web.py` |
| Worker | Python, runs Strix scans, owns the job queue | `app/worker.py`, `app/jobqueue.py` |
| Database | PostgreSQL only (no SQLite, no second store) | `app/migrations.py` |
| UI | React 19 + Vite, plain CSS in one stylesheet, lucide icons | `frontend/src/main.jsx`, `frontend/src/style.css` |
| Copilot | AG-UI `HttpAgent` in the browser, pydantic-ai `AGUIAdapter` on `/api/copilot` | `frontend/src/copilot.jsx`, `frontend/src/bridge.js`, `app/copilot.py` |
| Sign-in | Keycloak, OIDC code flow with PKCE, server-side sessions | `app/web.py` |
| Hosting | Railway template: Console, Worker, Postgres, Keycloak | `railway/`, `README.md` |

Don't add a framework, state library, CSS framework or database to solve one problem. Reuse what is here.

## Working method

- **Test first.** Every behaviour change and every bug fix starts with a test that fails for the right reason, then the code that makes it pass. A test that passes before the fix proves nothing; fix the test.
- **A bug fix names its cause.** Find the cause first (console error, log line, data shape), write the regression test around that cause, and say in the test's docstring what broke and since when.
- **Run the whole suite before a commit or a deploy**, not only the file you touched (`suite.sh`; it must print `suite N/N passed`). New test files are added to `.github/workflows/checks.yml`.
- **Build the UI after every UI change** (`npm run build`). A build error is a failing test.
- **Check the screen in a browser** before calling a UI change done: the mock server with fixtures, at desktop, tablet (768) and phone (375) widths. Measure, don't eyeball: no horizontal scroll, panels contain their children, the page doesn't jump.
- **Small, reviewable commits.** A commit message says what the user gets ("Queue page no longer crashes…"), ends with the co-author line, and is never chained to a deploy with `;` after tests.
- **Record decisions.** When you choose between two reasonable readings of a request, write one line in the plan ledger: what you decided, why, and what it costs if wrong.

## UI (React)

- **One file per concern, as today.** Pages and components live in `main.jsx`; Copilot in `copilot.jsx`; shared hooks in `bridge.js`. A new page is a function component plus a route plus a `PAGES` entry.
- **Render text, never objects.** API fields can change shape (for example `workspace` went from a name to `{id, name}`). Print through a small formatter (`workspaceName(w)`, `money(x)`, `envLabel(e)`) that accepts the old and new shape. A raw `{job.workspace}` in JSX crashed the Queue page (React error #31).
- **Guard every API value you index into.** Treat lists as `Array.isArray(x) ? x : []`, optional objects as `x?.y`. A blank screen from one bad field is a bug.
- **Class names are namespaced to their component** (`live-steps-pinned`, `copilot-send`). Never use bare utility words (`fixed`, `hidden`, `flex`, `active`): the stylesheet already has utilities with those names, and `.fixed` once took the step list out of the page.
- **Live content never moves the page.** Anything that grows while you watch (agent steps, worker output, chat) sits in a pane with a fixed height that scrolls itself (`useFollow` + `FollowToggle`). Auto-scroll follows the newest line, turns off when the reader scrolls up, back on at the end. Panes set `overflow-anchor:none` and `overscroll-behavior:contain`.
- **Polling is quiet.** Poll every 5 s at most, stop on unmount, and keep the previous data while a request is in flight (no skeleton flash on refresh).
- **Motion:** transitions only on `transform` and `opacity`, 250 ms or less, and nothing moves under `prefers-reduced-motion` (`test_motion`).
- **Forms that the Copilot can fill** publish themselves with `useCopilotForm(kind, values, fill)`; the Copilot never posts on its own, the operator submits.
- **Version:** every UI rebuild bumps the UI version (`VERSION`, `package.json`, `package-lock.json`, README) and the sidebar shows it.

## UX

- Recommend, don't interrogate: preselect the sensible choice (environment targets, all personas, the recommended focus) and label it "Recommended"; let the operator change it.
- Explain limits before they bite: show steps, time and budget against their limits while a scan runs, warn at 80 %, and after a scan stops at a limit say which one and offer a follow-up with higher limits.
- Every concept heading has a `<Help>` tip; actions name their object ("Start assessment", not "Run").
- Empty states say what to do next, with the button to do it.
- Copy and placeholders are generic: this is a public template (no customer or company names).

## Backend (FastAPI, Worker)

- **Each service has its own database** (`strix_web` for the Console, `strix_worker` for the Worker, on one Postgres server). Console code never queries Worker tables (`jobs`, `job_artifacts`, `job_archives`…): it asks the Worker's API. `test_service_databases` enforces this; tests of Console features serve Worker data through the mocked Worker, not by creating Worker tables in the Console's test database.
- **Postgres is the only database.** SQL uses `?` placeholders through `database()`; never build SQL with string formatting from input.
- **Migrations only add.** `ALTER TABLE … ADD COLUMN IF NOT EXISTS`, new tables, new indexes, dropping constraints. Never drop tables, columns or rows; never rewrite stored data in place.
- **Validate at the edge with pydantic models** (`RunIn`, `RunConfig`): bounded lengths, enums for modes, numbers capped by the operator's ceilings. Reject with 422 and a sentence a person can act on.
- **Status codes mean something:** 404 for a thing that doesn't exist or isn't yours (don't reveal which), 403 for a missing permission, 409 for a state conflict, 422 for bad input.
- **Responses keep their shape.** Adding a field is fine; changing a field's type (string → object) needs every consumer updated in the same change, with a test.
- **Workspaces scope everything.** Every query for applications, environments, plans, personas and jobs filters by the tab's workspace (`X-Workspace`); a plan or persona from another workspace is treated as absent.
- **The Worker owns scans.** The Console never runs Strix; it queues jobs. Progress and usage are read from Strix's own run files (`run.json`, `agents.db`) and stored, so a finished assessment still shows them.
- **`/healthz` returns exactly `{"status":"ok"}`**, nothing more.
- **Fail soft on optional data.** A missing run file, an unreadable progress database or an unknown model gives an empty or partial answer, never a 500.

## Security

- **Secrets never leave the server.** LLM keys and persona passwords are encrypted with Fernet in Postgres (`SETTINGS_ENCRYPTION_KEY`), sent to the Worker over private networking as a root-only envelope, and deleted after launch. Never return them to the browser, log them, or put them in URLs.
- **No secret in the repo or the template.** No LLM key, no default password; secrets are generated locally and never printed.
- **The server decides when a sign-in ends.** Starlette re-sends the session cookie only when the session changes, so
  the cookie's max age is the eight-hour maximum, never the idle timeout (a 15-minute max age ended every sign-in 15
  minutes after signing in). Idle expiry is `session_idle_seconds()` in the `sessions` table, and Keycloak's
  `ssoSessionIdleTimeout` follows the same `SESSION_IDLE_MINUTES` (`test_session_idle`).
- **State changes need a session and the CSRF token** (`identity(request, True)` + `X-CSRF-Token`). Reads need a session.
- **Authorization on every object.** Look things up by id *and* owner or workspace; a guessed id from another operator or workspace gets 404 (see the Copilot connection header test).
- **Calls home are anonymous, rare and optional.** A check the Console makes on its own (latest release, model guidance) sends no credentials, cookies or deployment details, caches its answer (6 hours for releases, so a release shows up the same day), stays quiet when the remote is down, and can be turned off with a variable (`UPDATE_CHECK_DISABLED=1`). Links taken from the answer are only passed on if they point where expected (`test_update_check`).
- **Scans only hit allowed hosts.** Targets must be in the workspace's allowlist; a new workspace allows nothing.
- **Redact before storing or showing logs** (`app/redact.py`). Worker output shown in the UI is private to signed-in operators.
  Cut long text only after redacting it: a secret cut in half no longer matches its scrub value and leaves a prefix.
- **History is rebuilt, not stored twice.** The findings table keeps each finding's latest status only; the Overview
  trend counts a finding open from `first_seen` until `status_at` (else `last_seen`). Per-test counts come from
  `finding_occurrences`. Add a history table only if a rule needs exact reopen cycles. Keep these reads linear in rows
  (difference arrays), because the Overview polls every 15 s.
- **A new Worker read is optional for the Console.** The Console must work against the previous Worker (updates go
  Worker first, but not always): catch its 404 and hide that part (`spend: null`), as `/jobs/spend` does.
- **Test-only switches stay in test.** `FIXTURE_EXECUTOR=1` only with `APP_ENV=test`, never in production.
- **Images are pinned by digest.** Dependencies are updated on purpose, not by floating tags.
- **Reproduction details stay on the Worker.** PoC code and evidence are kept only in the Worker's `findings_detail`
  artifact (redacted like the logs) and read by the Console when it builds a report; the Console's findings tables keep
  the descriptive fields only (`findings.KEEP`). Anything that renders them fences code with more backticks than it holds.
- **Every severity level is counted.** Strix reports `info` as well as critical to low: a count, tile or filter that lists
  only four levels silently drops findings (the Overview did until 0.14.12). Use `SEVERITIES` from `app/progress.py`.
- **Machine tokens are hashed and narrow.** A CI token is stored as its sha256 only, compared with `compare_digest`,
  never logged or put in Copilot state, and opens exactly one schedule's trigger and status URL; every failure is the
  same 401.
- **An agent's reach is its tool list, per access level.** A person picks the key's level; `app/mcp.py` lists its tools
  (`test_mcp_access` pins them). No level deletes, accepts a risk, returns a secret, or changes allowed hosts, ceilings,
  members or keys: text from a tested site could ask for it. Adding a tool or a level is an owner's decision. It takes
  only its access key, never a browser session. Tools save through the same functions as the UI's routes.
  What an AI decides is weaker than what a person decides: it never overturns a person's decision, and its false
  positives are tested again and reopen. Text from a tested site is labelled as evidence in every tool result.
- **Money an agent spends is reserved before it is spent** (`app/mcp_spend.py`): the full budget, in one transaction with
  the key's row locked, then settled to the real cost. An unknown cost counts in full. A start that may be repeated
  carries a request id, so a lost answer never pays twice (`test_mcp_runs`).
  A reservation expires only as old as it was read, so a repeat can't lose it (`test_mcp_limit_holds`).
- **The Console and Worker update at different moments.** When the Console relies on something new in the Worker, the
  Worker says so in `/status` and the Console refuses with the step to take until it does.
- **Names in Slack messages are escaped** (`_plain`): people, Claude and tested sites choose them.
- **Integrations talk only to their fixed hosts.** Slack goes to `https://hooks.slack.com/services/…` (checked by
  pattern) and Linear to `https://api.linear.app/graphql`, without redirects or proxy settings. Their secrets are sealed
  like model keys, never returned, logged or put in Copilot state, and errors never quote them. Slack gets titles and
  severities only, never reproduction details.
- **Webhooks prove who sent them.** Linear's are checked with HMAC-SHA256 (`compare_digest`) and a one-minute time window
  before anything is read; an echo of a change the Console made itself (same state group as last sent) changes nothing,
  and the latest human change wins over a queued one.
- **Run records keep what happened, not what was returned.** `run_events` keeps tool names with one key argument,
  agent tasks and summaries and note titles; URLs lose their query string and fragment, credentials in step texts are
  masked (`run_events.scrub`), and the only tool output read is link URLs on pages a browser opened. Every stored
  artifact still goes through the persona-secret scrub. Every free text kept goes through `scrub`, not only step texts:
  agent tasks, summaries and finding titles carried tokens in query strings until they did. `scrub` covers
  `password="x"`, JSON `"token": "x"`, `curl -u user:pass`, `mysql -pX`, bare JWTs and `user:pass@` in URLs; a step
  shows only known argument keys, never "the first string" (that showed note bodies and agent messages).
- **A finding belongs to the agent that reported it.** Use Strix's `agent_id` when it names a known agent, else the
  agent whose `create_vulnerability_report` call has the same title; only then "Agent not recorded".
- **Coverage claims only what an agent did.** A host is out of scope only if an agent sent something to it; hosts only
  linked from a page are listed apart. Hosts are keyed by `run_events.host_key` everywhere (port kept when not the
  default, IPv6 in brackets), so findings and coverage land on the same host.
- **Untrusted text is data.** Scan output, report text and model replies are shown as text (React escapes it); never `dangerouslySetInnerHTML`, never executed.

- **Uploaded images are re-encoded, never served as sent.** Accept PNG, JPEG or WebP only (never SVG: it can carry
  script), cap the size before reading it all, refuse huge pixel counts before decoding, and store a re-encoded PNG.
  Serve it with `nosniff` and `Content-Security-Policy: default-src 'none'`. `security_headers` lets a route only tighten
  the CSP to `default-src 'none'` and opt into `private, max-age=` caching for versioned URLs; anything else is replaced.

## Data safety and deploys

- Production changes only at cutover, with the owner's explicit approval. Work happens on the test project.
- Never delete or overwrite production data: the Postgres volume, the old Worker volume, or job, archive and artifact rows.
- Deploy only after a green suite. Deploy the Console freely; **check that no scan is running before deploying the Worker**, because a Worker restart ends running scans.
- Deploy with `railway up --service X --ci`; set variables with `railway variables --set`. Never `railway config apply` on the test project.
- After a deploy, verify: `/healthz`, the served bundle name matches `frontend/dist`, and the service logs have no traceback.
- Starting a real scan spends model credit: only with the owner's go-ahead.
- **First-boot settings do not follow later changes.** Keycloak's realm import, the bootstrap admin and the initial operator are applied once, on an empty database; Railway variables such as `RAILWAY_PUBLIC_DOMAIN` are filled in at deploy time. Anything that must track a variable after install (like the Console's sign-in callback) is re-applied on every start, and the docs say which services to redeploy (`test_keycloak_domain_sync`).

## Cost and usage figures

- Cost and tokens come from Strix's own run record (`run.json` → `llm_usage.cost`, written by Strix while it runs); steps are counted from Strix's `agents.db`. The Console does no pricing of its own and never invents a price.
- Figures read from the summary Strix prints at the end are rounded and marked `usage_source='log'`.
- Strix's figure is an estimate from list prices. When the provider bills differently (gateway markup, cached-token discounts, a model missing from Strix's price table), the provider's own dashboard is the truth for billing.

## Background loops

- **Claim before acting.** A loop that several Console copies may run (the scheduler) claims each item with a
  compare-and-set UPDATE (move `next_run` from the value it read) and only the copy whose UPDATE returns the row acts.
  Never hold a transaction open across Worker or network calls.
- **Advance first, then act,** so a crash or a slow call never fires the same slot twice, and a Console that was down
  for days starts one run, not one per missed slot.
- **Lasting versus passing failures.** A cause the owner must fix (budget, plan changed or deleted, owner away) pauses
  the item with a reason and stops retrying; a passing one (Worker down, previous run still going) skips or retries at
  the next slot. One item's failure never stops the loop. Classify by the cause, not the status code alone: the model
  preflight answers 503 for a provider that is unreachable, rate-limiting or down, and 409 only for what a person must
  fix (bad key, no credit, no model access).
- **Outbound messages go through the outbox.** Slack posts and Linear calls are queued in `integration_outbox` and
  delivered by the loop: claimed by bumping `attempts` (compare-and-set), retried with backoff for a day, stopped for the
  whole integration on a lasting failure (revoked key), dropped alone when only that request was refused. Each
  integration's queue goes out in order: an older row that is waiting or failing holds back the younger ones.
  The Console records the issue state it sent only after Linear accepted it (`pending_state_type` until then), so
  its echo is recognised and a failed move never makes a later move inside a group look like a reopen. A run is
  announced once per integration (`run_notices`), and only runs started after the integration was connected. A new
  Strix Console release is posted once per workspace's Slack (`release_notices`), also to a Slack connected later
  (`test_release_slack`).
- **Deleting a parent never trips a child's foreign key.** When a child row must not vanish silently (a schedule under
  an environment), the parent's delete checks for it and answers 409 with what to do, at every level that cascades
  (application and environment), instead of a 500.

## PDF report (fpdf2 `write_html`)

- fpdf2 justifies table cells and multiplies a heading's `b_margin` by its font size: give every `td`/`th`
  `align="left"` and keep heading `b_margin` at 0.3 or less, or narrow columns spread their words apart and headings
  float above their text. Size the findings table's columns (the title gets most of the width).
- CommonMark lets only a list starting at 1 interrupt a paragraph; `_split_lists` adds the blank line so an agent's
  "**Short-term**\n3. ..." stays a list. Preview changes by rendering a sample to PNG (PDFKit) and looking at it.
- `web.py` defines its routes as functions inside `create_app` (`overview`, `report_pdf` ...), and they shadow module
  imports of the same name: import helpers under a distinct name (`overview as report_overview`).
- fpdf2 continues the page wherever `header()` leaves the cursor: end the running header with
  `set_y(self.t_margin)`, or the text that flows onto a new page prints on top of the header (`test_report_pdf_layout`).
- Code blocks are not left to `write_html` (it gives them no box): `_code_block` draws each as a shaded, bordered box
  like a Slack code block, hard-wraps long lines and continues a long block in a new box on the next page. fpdf2
  draws no shade behind inline text, so inline code gets a colour only.

- **Text from outside is cleaned on the server.** Release notes fetched from GitHub reach the page as plain markdown: the server strips HTML and images, keeps a link only when it points to `https://github.com/`, and caps the length (`clean_notes` in `app/updates.py`). The page renders them with the text-only `Markdown` component, never as HTML.

- **Every ORDER BY ends in a unique column.** Without one, Postgres may return tied rows in a different order after any update, so a list jumps when a row is saved (0.19.1: findings of one run share `last_seen`).

- **Tests run without node_modules.** CI's Python checks have Node but no frontend packages. A test that runs a frontend module in Node imports only dependency-free files, or a copy with its React import removed (`test_copilot_agent_reply`). Check by running it with `frontend/node_modules` moved away.

- **A Copilot tool never has a bare object parameter.** Before an OpenAI-compatible model sees a tool, pydantic-ai closes every object schema, so `{type:'object'}` with no listed fields becomes an object that may contain nothing, and the model can only send `{}` (0.20.0–0.20.2: every page action arrived empty). Free-form arguments are a string of JSON text; structured ones list their fields. `test_copilot_tool_schemas` runs every tool in `frontend/src/copilot-tools.js` through the real pydantic-ai path to a fake gateway and fails on any such parameter. When a model-driven feature fails, first look at what the model was given and what it sent (the card's **What Copilot sent**), before changing the code that reads it.

- **`jobs.created` is when a run was queued, not when it started.** Anything about how long a run took uses `run_time()` (`app/run_time.py`), which reads `jobs.started` and says when it had to estimate.
