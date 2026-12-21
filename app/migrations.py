"""Versioned PostgreSQL migrations, applied at service start-up.

Each list entry is one version (1-based). Entries are append-only: never edit a shipped
version. Every statement is idempotent so an installation created before this table
existed is adopted without losing rows.
"""
import time

WORKER_MIGRATIONS = [
    # v1: schema created by Strix Console 0.3.x, plus the configured_model column.
    """
    CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, scan TEXT NOT NULL, status TEXT NOT NULL,
        created DOUBLE PRECISION NOT NULL, ended DOUBLE PRECISION, exit_code INTEGER, detail TEXT, scanner_uid INTEGER NOT NULL UNIQUE);
    CREATE TABLE IF NOT EXISTS job_archives (job_id TEXT PRIMARY KEY, owner TEXT NOT NULL, archived_at DOUBLE PRECISION NOT NULL);
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS configured_model TEXT;
    """,
    # v2: reports and final logs live in the database so a redeploy or volume change cannot lose them.
    """
    CREATE TABLE IF NOT EXISTS job_artifacts (job_id TEXT NOT NULL REFERENCES jobs(id),
        kind TEXT NOT NULL CHECK (kind IN ('report','log_head','log_tail')), content BYTEA NOT NULL,
        created DOUBLE PRECISION NOT NULL, PRIMARY KEY (job_id, kind));
    """,
    # v3: LLM cost and tokens per assessment.
    """
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cost_usd DOUBLE PRECISION;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS input_tokens BIGINT;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cached_tokens BIGINT;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS output_tokens BIGINT;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS usage_source TEXT;
    """,
    # v4: agent map artifact and total step count per assessment.
    """
    ALTER TABLE job_artifacts DROP CONSTRAINT IF EXISTS job_artifacts_kind_check;
    ALTER TABLE job_artifacts ADD CONSTRAINT job_artifacts_kind_check CHECK (kind IN ('report','log_head','log_tail','agent_map'));
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS total_steps INTEGER;
    """,
    # v5: leased queue (several Workers), per-job credentials and progress in Postgres, running-budget cap.
    """
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS worker_id TEXT;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS lease_until DOUBLE PRECISION;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT FALSE;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS budget_usd DOUBLE PRECISION;
    UPDATE jobs SET budget_usd = (scan::jsonb->>'budget_usd')::double precision WHERE budget_usd IS NULL;
    CREATE TABLE IF NOT EXISTS job_credentials (job_id TEXT PRIMARY KEY REFERENCES jobs(id), sealed BYTEA NOT NULL,
        created DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS job_progress (job_id TEXT PRIMARY KEY REFERENCES jobs(id), snapshot JSONB NOT NULL,
        log_tail BYTEA, updated DOUBLE PRECISION NOT NULL);
    CREATE INDEX IF NOT EXISTS jobs_queued ON jobs (created) WHERE status = 'queued';
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS severities JSONB;
    """,
    # v6: Workers announce themselves for the Queue page; live budget changes reach the owning Worker.
    """
    CREATE TABLE IF NOT EXISTS workers (worker_id TEXT PRIMARY KEY, slots INTEGER NOT NULL,
        started DOUBLE PRECISION NOT NULL, last_seen DOUBLE PRECISION NOT NULL);
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS budget_sent DOUBLE PRECISION;
    """,
    # v7 (UI 0.13): a job belongs to a workspace ('default' until the Console says otherwise); archive is per operator;
    # the findings artifact feeds tracked findings; who stopped a scan or raised its budget is recorded.
    """
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS workspace_id TEXT NOT NULL DEFAULT 'default';
    CREATE INDEX IF NOT EXISTS jobs_workspace ON jobs (workspace_id, created DESC);
    ALTER TABLE job_archives DROP CONSTRAINT IF EXISTS job_archives_pkey;
    ALTER TABLE job_archives ADD CONSTRAINT job_archives_pkey PRIMARY KEY (job_id, owner);
    ALTER TABLE job_artifacts DROP CONSTRAINT IF EXISTS job_artifacts_kind_check;
    ALTER TABLE job_artifacts ADD CONSTRAINT job_artifacts_kind_check CHECK (kind IN ('report','log_head','log_tail','agent_map','findings'));
    CREATE TABLE IF NOT EXISTS job_events (job_id TEXT NOT NULL, at DOUBLE PRECISION NOT NULL, subject TEXT NOT NULL,
        action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS job_events_job ON job_events (job_id, at);
    """,
    # v8 (0.14.12): findings with reproduction details, kept with the run for the assessment report.
    """
    ALTER TABLE job_artifacts DROP CONSTRAINT IF EXISTS job_artifacts_kind_check;
    ALTER TABLE job_artifacts ADD CONSTRAINT job_artifacts_kind_check
        CHECK (kind IN ('report','log_head','log_tail','agent_map','findings','findings_detail'));
    """,
    # v9 (0.17.0): what the agents did and touched, for the Graph, Timeline and Coverage tabs.
    """
    ALTER TABLE job_artifacts DROP CONSTRAINT IF EXISTS job_artifacts_kind_check;
    ALTER TABLE job_artifacts ADD CONSTRAINT job_artifacts_kind_check
        CHECK (kind IN ('report','log_head','log_tail','agent_map','findings','findings_detail','run_events'));
    """,
    # v10 (0.22.0): when a Worker picked the run up, so its duration leaves out the time in the queue.
    """
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS started DOUBLE PRECISION;
    """,
    # v11 (0.24.0): a start repeated after a timeout carries the same request id and gets the job it already queued.
    """
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS request_id TEXT;
    CREATE UNIQUE INDEX IF NOT EXISTS jobs_request ON jobs (request_id) WHERE request_id IS NOT NULL;
    """,
]

WEB_MIGRATIONS = [
    # v1: schema created by Strix Console 0.3.x.
    """
    CREATE TABLE IF NOT EXISTS sessions (sid TEXT PRIMARY KEY, subject TEXT NOT NULL, csrf TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS session_deadlines (sid TEXT PRIMARY KEY, expires DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS operator_profiles (subject TEXT PRIMARY KEY, display_name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS github_connections (subject TEXT PRIMARY KEY, encrypted_token TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS llm_connections (subject TEXT PRIMARY KEY, provider TEXT NOT NULL, model TEXT NOT NULL, encrypted_key TEXT NOT NULL, updated DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS llm_connection_options (subject TEXT PRIMARY KEY, options TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS operator_budgets (subject TEXT PRIMARY KEY, default_budget DOUBLE PRECISION NOT NULL, ceiling_budget DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS workspace_settings (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS workspace_scope (id INTEGER PRIMARY KEY, hosts TEXT NOT NULL);
    """,
    # v2: several named LLM connections per operator, one default. The single legacy key becomes "Default";
    # the legacy tables are kept untouched.
    """
    CREATE TABLE IF NOT EXISTS llm_profiles (id TEXT PRIMARY KEY, subject TEXT NOT NULL, name TEXT NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, encrypted_key TEXT NOT NULL, options TEXT NOT NULL DEFAULT '{}',
        is_default BOOLEAN NOT NULL DEFAULT FALSE, created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS llm_profiles_one_default ON llm_profiles (subject) WHERE is_default;
    INSERT INTO llm_profiles (id, subject, name, provider, model, encrypted_key, options, is_default, created, updated)
    SELECT gen_random_uuid()::text, l.subject, 'Default', l.provider, l.model, l.encrypted_key,
           COALESCE(o.options, '{}'), TRUE, l.updated, l.updated
    FROM llm_connections l LEFT JOIN llm_connection_options o ON o.subject = l.subject
    WHERE NOT EXISTS (SELECT 1 FROM llm_profiles p WHERE p.subject = l.subject);
    """,
    # v3 (UI 0.11): saved applications and environments; a run links back to its environment.
    """
    CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL, created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS environments (id TEXT PRIMARY KEY, application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        name TEXT NOT NULL, targets JSONB NOT NULL, run_config JSONB NOT NULL, created DOUBLE PRECISION NOT NULL,
        updated DOUBLE PRECISION NOT NULL, UNIQUE (application_id, name));
    CREATE TABLE IF NOT EXISTS job_environments (job_id TEXT PRIMARY KEY, environment_id TEXT NOT NULL REFERENCES environments(id) ON DELETE CASCADE,
        started_by TEXT NOT NULL, created DOUBLE PRECISION NOT NULL);
    CREATE INDEX IF NOT EXISTS job_environments_env ON job_environments (environment_id, created DESC);
    """,
    # v4 (UI 0.11): workspace personas with sealed secrets; environments choose theirs; runs record who was used.
    """
    CREATE TABLE IF NOT EXISTS personas (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '', avatar TEXT NOT NULL DEFAULT 'teal', login_url TEXT NOT NULL, username TEXT NOT NULL,
        login_method TEXT NOT NULL CHECK (login_method IN ('password','password_totp','email_link','session')),
        sealed_secrets BYTEA NOT NULL, inbox_provider TEXT, inbox_address TEXT,
        created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS environment_personas (environment_id TEXT NOT NULL REFERENCES environments(id) ON DELETE CASCADE,
        persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE, PRIMARY KEY (environment_id, persona_id));
    CREATE TABLE IF NOT EXISTS job_personas (job_id TEXT NOT NULL, persona_id TEXT NOT NULL, name TEXT NOT NULL,
        PRIMARY KEY (job_id, persona_id));
    """,
    # v5 (UI 0.12): mail received for persona addresses on the operator's own domain; kept 7 days.
    """
    CREATE TABLE IF NOT EXISTS persona_mail (id TEXT PRIMARY KEY, address TEXT NOT NULL, received DOUBLE PRECISION NOT NULL, raw BYTEA NOT NULL);
    CREATE INDEX IF NOT EXISTS persona_mail_address_received ON persona_mail (address, received);
    """,
    # v6 (UI 0.13): several workspaces; everything that existed belongs to the first one, 'default'. NULL hosts on
    # 'default' means "fall back to SCAN_ALLOWED_HOSTS", exactly as before. Legacy workspace_settings/scope are kept.
    """
    CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '',
        hosts JSONB, created DOUBLE PRECISION NOT NULL);
    INSERT INTO workspaces (id, name, description, hosts, created)
        SELECT 'default', COALESCE((SELECT name FROM workspace_settings WHERE id=1), 'Security workspace'), '',
               (SELECT hosts::jsonb FROM workspace_scope WHERE id=1), extract(epoch FROM now())
        ON CONFLICT (id) DO NOTHING;
    ALTER TABLE applications ADD COLUMN IF NOT EXISTS workspace_id TEXT NOT NULL DEFAULT 'default' REFERENCES workspaces(id);
    ALTER TABLE applications DROP CONSTRAINT IF EXISTS applications_name_key;
    ALTER TABLE applications DROP CONSTRAINT IF EXISTS applications_workspace_name_key;
    ALTER TABLE applications ADD CONSTRAINT applications_workspace_name_key UNIQUE (workspace_id, name);
    ALTER TABLE personas ADD COLUMN IF NOT EXISTS workspace_id TEXT NOT NULL DEFAULT 'default' REFERENCES workspaces(id);
    ALTER TABLE personas DROP CONSTRAINT IF EXISTS personas_name_key;
    ALTER TABLE personas DROP CONSTRAINT IF EXISTS personas_workspace_name_key;
    ALTER TABLE personas ADD CONSTRAINT personas_workspace_name_key UNIQUE (workspace_id, name);
    CREATE TABLE IF NOT EXISTS operator_workspace (subject TEXT PRIMARY KEY, workspace_id TEXT NOT NULL);
    """,
    # v7 (UI 0.13): an environment is what gets tested, an assessment plan how. Each environment's old run settings become
    # a plan "<application> · <environment>" it remembers; a persona belongs to one environment. environments.run_config
    # and environment_personas are kept, unread.
    """
    CREATE TABLE IF NOT EXISTS assessment_plans (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        name TEXT NOT NULL, config JSONB NOT NULL, created_by TEXT NOT NULL, created DOUBLE PRECISION NOT NULL,
        updated DOUBLE PRECISION NOT NULL, CONSTRAINT assessment_plans_workspace_name_key UNIQUE (workspace_id, name));
    ALTER TABLE environments ADD COLUMN IF NOT EXISTS last_run JSONB;
    ALTER TABLE environments ALTER COLUMN run_config SET DEFAULT '{}'::jsonb;
    ALTER TABLE job_environments ADD COLUMN IF NOT EXISTS plan_id TEXT;
    ALTER TABLE job_environments ADD COLUMN IF NOT EXISTS plan_name TEXT;
    INSERT INTO assessment_plans (id, workspace_id, name, config, created_by, created, updated)
        SELECT 'plan-' || e.id, a.workspace_id, left(a.name || ' · ' || e.name, 60), e.run_config, a.created_by, e.created, e.updated
        FROM environments e JOIN applications a ON a.id = e.application_id
        ON CONFLICT DO NOTHING;
    UPDATE environments e SET last_run = jsonb_build_object('plan_id', 'plan-' || e.id, 'targets', e.targets, 'persona_ids',
            COALESCE((SELECT jsonb_agg(ep.persona_id ORDER BY ep.persona_id) FROM environment_personas ep WHERE ep.environment_id = e.id), '[]'::jsonb))
        WHERE e.last_run IS NULL AND EXISTS (SELECT 1 FROM assessment_plans p WHERE p.id = 'plan-' || e.id);
    ALTER TABLE personas ADD COLUMN IF NOT EXISTS environment_id TEXT REFERENCES environments(id) ON DELETE SET NULL;
    UPDATE personas p SET environment_id = (
            SELECT ep.environment_id FROM environment_personas ep JOIN environments e ON e.id = ep.environment_id
            WHERE ep.persona_id = p.id
            ORDER BY EXISTS (SELECT 1 FROM jsonb_array_elements_text(e.targets) t
                             WHERE lower(substring(t FROM '^https?://([^/:?#]+)')) = lower(substring(p.login_url FROM '^https?://([^/:?#]+)'))) DESC,
                     e.created, e.id
            LIMIT 1)
        WHERE p.environment_id IS NULL;
    ALTER TABLE personas DROP CONSTRAINT IF EXISTS personas_workspace_name_key;
    CREATE UNIQUE INDEX IF NOT EXISTS personas_environment_name ON personas (environment_id, name) WHERE environment_id IS NOT NULL;
    CREATE UNIQUE INDEX IF NOT EXISTS personas_unassigned_name ON personas (workspace_id, name) WHERE environment_id IS NULL;
    """,
    # v8: tracked findings — one row per issue per workspace and scope, the scans it was seen in, and which scans were folded in.
    """
    CREATE TABLE IF NOT EXISTS findings (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        application_id TEXT NULL, environment_id TEXT NULL, scope_key TEXT NOT NULL, match_key TEXT NOT NULL,
        title TEXT, severity TEXT, cwe TEXT, endpoint TEXT, method TEXT, target TEXT, details JSONB,
        status TEXT NOT NULL CHECK (status IN ('open','fixed','accepted','false_positive')),
        reopened BOOLEAN NOT NULL DEFAULT FALSE, not_found_job TEXT NULL,
        first_seen DOUBLE PRECISION, first_job TEXT, last_seen DOUBLE PRECISION, last_job TEXT,
        status_note TEXT NOT NULL DEFAULT '', status_by TEXT, status_at DOUBLE PRECISION,
        UNIQUE (workspace_id, scope_key, match_key));
    CREATE INDEX IF NOT EXISTS findings_workspace ON findings (workspace_id, status);
    CREATE TABLE IF NOT EXISTS finding_occurrences (finding_id TEXT REFERENCES findings(id) ON DELETE CASCADE, job_id TEXT,
        severity TEXT, details JSONB, seen DOUBLE PRECISION, PRIMARY KEY (finding_id, job_id));
    CREATE TABLE IF NOT EXISTS findings_ingested (job_id TEXT PRIMARY KEY, ingested DOUBLE PRECISION);
    """,
    # v8: the Worker has its own database; the Console pages through its findings artifacts by (created, job_id).
    """
    ALTER TABLE findings_ingested ADD COLUMN IF NOT EXISTS artifact_created DOUBLE PRECISION;
    """,
    """
    CREATE TABLE IF NOT EXISTS deleted_jobs (job_id TEXT PRIMARY KEY, deleted_by TEXT NOT NULL, deleted_at DOUBLE PRECISION NOT NULL);
    """,
    """
    ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS logo BYTEA;
    ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS logo_updated DOUBLE PRECISION;
    """,
    # v12 (UI 0.14.9): a model connection is available in every workspace (NULL) or only in the listed ones.
    """
    ALTER TABLE llm_profiles ADD COLUMN IF NOT EXISTS workspaces JSONB;
    """,
    # v13 (UI 0.15.0): schedules and CI triggers on environments; who started a run; who last edited a plan; last sign-in.
    """
    CREATE TABLE IF NOT EXISTS schedules (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
        environment_id TEXT NOT NULL REFERENCES environments(id), plan_id TEXT NOT NULL, name TEXT NOT NULL,
        targets JSONB NOT NULL, persona_ids JSONB NOT NULL, cadence TEXT NOT NULL, days JSONB NOT NULL DEFAULT '[]',
        time_of_day TEXT NOT NULL, timezone TEXT NOT NULL, enabled BOOLEAN NOT NULL, owner TEXT NOT NULL,
        token_hash TEXT, token_hint TEXT, next_run DOUBLE PRECISION, last_job TEXT, last_status TEXT,
        plan_seen DOUBLE PRECISION NOT NULL, created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS schedules_workspace_name ON schedules (workspace_id, lower(name));
    CREATE INDEX IF NOT EXISTS schedules_due ON schedules (enabled, next_run);
    CREATE TABLE IF NOT EXISTS schedule_events (id BIGSERIAL PRIMARY KEY, schedule_id TEXT NOT NULL, job_id TEXT,
        at DOUBLE PRECISION NOT NULL, actor TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT);
    CREATE INDEX IF NOT EXISTS schedule_events_schedule ON schedule_events (schedule_id, at);
    CREATE TABLE IF NOT EXISTS schedule_triggers (schedule_id TEXT NOT NULL, at DOUBLE PRECISION NOT NULL);
    CREATE INDEX IF NOT EXISTS schedule_triggers_schedule ON schedule_triggers (schedule_id, at);
    ALTER TABLE job_environments ADD COLUMN IF NOT EXISTS schedule_id TEXT;
    ALTER TABLE job_environments ADD COLUMN IF NOT EXISTS trigger TEXT;
    ALTER TABLE operator_profiles ADD COLUMN IF NOT EXISTS last_sign_in DOUBLE PRECISION;
    ALTER TABLE assessment_plans ADD COLUMN IF NOT EXISTS updated_by TEXT;
    """,
    # v14: Slack and Linear per workspace; runs announced once per integration; a queue delivered with retries.
    """
    CREATE TABLE IF NOT EXISTS integrations (workspace_id TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('slack','linear')),
        sealed TEXT, settings JSONB NOT NULL DEFAULT '{}', enabled BOOLEAN NOT NULL DEFAULT TRUE, connected_at DOUBLE PRECISION,
        connected_by TEXT, last_ok DOUBLE PRECISION, last_error TEXT, PRIMARY KEY (workspace_id, kind));
    CREATE TABLE IF NOT EXISTS finding_links (finding_id TEXT PRIMARY KEY REFERENCES findings(id) ON DELETE CASCADE,
        workspace_id TEXT NOT NULL, issue_id TEXT NOT NULL, issue_key TEXT NOT NULL, issue_url TEXT, team_id TEXT,
        created_by TEXT, created DOUBLE PRECISION, last_state_type TEXT, pending_state_type TEXT, unlinked BOOLEAN NOT NULL DEFAULT FALSE);
    CREATE INDEX IF NOT EXISTS finding_links_issue ON finding_links (issue_id);
    CREATE TABLE IF NOT EXISTS run_notices (job_id TEXT NOT NULL, kind TEXT NOT NULL, workspace_id TEXT NOT NULL,
        outcome TEXT, decided_at DOUBLE PRECISION, PRIMARY KEY (job_id, kind));
    CREATE TABLE IF NOT EXISTS finding_changes (id BIGSERIAL PRIMARY KEY, finding_id TEXT NOT NULL, job_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('reopened','seen_again','confirmed')), at DOUBLE PRECISION,
        done BOOLEAN NOT NULL DEFAULT FALSE, UNIQUE (finding_id, job_id, kind));
    CREATE TABLE IF NOT EXISTS integration_outbox (id BIGSERIAL PRIMARY KEY, workspace_id TEXT NOT NULL, kind TEXT NOT NULL,
        event TEXT NOT NULL, payload JSONB NOT NULL DEFAULT '{}', attempts INTEGER NOT NULL DEFAULT 0,
        first_try DOUBLE PRECISION, next_try DOUBLE PRECISION, queued_at DOUBLE PRECISION, done_at DOUBLE PRECISION, error TEXT);
    CREATE INDEX IF NOT EXISTS integration_outbox_due ON integration_outbox (done_at, next_try);
    ALTER TABLE findings ADD COLUMN IF NOT EXISTS confirmed_job TEXT;
    """,
    # v15: each new Strix Console release is posted once per workspace's Slack.
    """
    CREATE TABLE IF NOT EXISTS release_notices (version TEXT NOT NULL, workspace_id TEXT NOT NULL, at DOUBLE PRECISION,
        PRIMARY KEY (version, workspace_id));
    """,
    # v16: access keys for the MCP server (Claude reads and updates findings). Only a hash is stored; a revoked key keeps its row.
    """
    CREATE TABLE IF NOT EXISTS mcp_keys (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE,
        hint TEXT NOT NULL, created_by TEXT NOT NULL, created DOUBLE PRECISION NOT NULL, last_used DOUBLE PRECISION,
        revoked DOUBLE PRECISION, revoked_by TEXT);
    CREATE INDEX IF NOT EXISTS mcp_keys_workspace ON mcp_keys (workspace_id);
    CREATE TABLE IF NOT EXISTS mcp_calls (id BIGSERIAL PRIMARY KEY, key_id TEXT NOT NULL, at DOUBLE PRECISION NOT NULL, call TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS mcp_calls_recent ON mcp_calls (key_id, at);
    """,
    # v17 (UI 0.24.0): what a key may do, the runs counted towards its weekly limit, and what Claude changed. A schedule knows
    # which key it runs under, who or what turned it off, and whether every plan edit its owner hasn't seen came from that key.
    """
    ALTER TABLE mcp_keys ADD COLUMN IF NOT EXISTS level TEXT NOT NULL DEFAULT 'findings';
    ALTER TABLE mcp_keys ADD COLUMN IF NOT EXISTS weekly_limit DOUBLE PRECISION;
    CREATE UNIQUE INDEX IF NOT EXISTS mcp_keys_one_runs ON mcp_keys (workspace_id) WHERE level='runs' AND revoked IS NULL;
    ALTER TABLE schedules ADD COLUMN IF NOT EXISTS mcp_key_id TEXT;
    ALTER TABLE schedules ADD COLUMN IF NOT EXISTS off_by TEXT;
    ALTER TABLE schedules ADD COLUMN IF NOT EXISTS plan_edit_key TEXT;
    CREATE TABLE IF NOT EXISTS mcp_runs (request_id TEXT PRIMARY KEY, key_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
        environment_id TEXT NOT NULL, schedule_id TEXT, at DOUBLE PRECISION NOT NULL, budget_usd DOUBLE PRECISION NOT NULL,
        job_id TEXT, cost_usd DOUBLE PRECISION, ended DOUBLE PRECISION, active BOOLEAN NOT NULL DEFAULT TRUE, request JSONB NOT NULL DEFAULT '{}');
    CREATE INDEX IF NOT EXISTS mcp_runs_key ON mcp_runs (key_id, at);
    CREATE INDEX IF NOT EXISTS mcp_runs_job ON mcp_runs (job_id);
    CREATE TABLE IF NOT EXISTS mcp_changes (id BIGSERIAL PRIMARY KEY, key_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
        at DOUBLE PRECISION NOT NULL, action TEXT NOT NULL, kind TEXT NOT NULL, object_id TEXT NOT NULL, name TEXT NOT NULL,
        old JSONB, new JSONB);
    CREATE INDEX IF NOT EXISTS mcp_changes_recent ON mcp_changes (workspace_id, id DESC);
    """,
    # v18 (UI 0.26.0): the Overview counts what each finished test found every 15 s, by job.
    """
    CREATE INDEX IF NOT EXISTS finding_occurrences_job ON finding_occurrences (job_id);
    """,
]


def apply(c, service: str, migrations: list[str]) -> list[int]:
    """Apply unapplied versions in order inside the caller's transaction; return the versions applied."""
    raw = c.connection
    # The lock is held until the surrounding transaction ends, so a concurrent start-up waits, then sees the versions as applied.
    raw.execute("SELECT pg_advisory_xact_lock(hashtext('strix:schema_migrations'))")
    raw.execute("CREATE TABLE IF NOT EXISTS schema_migrations (service TEXT NOT NULL, version INTEGER NOT NULL, "
                "applied DOUBLE PRECISION NOT NULL, PRIMARY KEY (service, version))")
    done = {r["version"] for r in raw.execute("SELECT version FROM schema_migrations WHERE service=%s", (service,))}
    applied = []
    for version, statements in enumerate(migrations, start=1):
        if version in done:
            continue
        raw.execute(statements)
        raw.execute("INSERT INTO schema_migrations VALUES (%s, %s, %s)", (service, version, time.time()))
        applied.append(version)
    return applied
