import os, sys, pathlib, threading
from unittest.mock import patch
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
import psycopg
from tests.pg import temporary_database

LEGACY_JOBS = ("CREATE TABLE jobs (id TEXT PRIMARY KEY, owner TEXT NOT NULL, scan TEXT NOT NULL, status TEXT NOT NULL, "
               "created DOUBLE PRECISION NOT NULL, ended DOUBLE PRECISION, exit_code INTEGER, detail TEXT, scanner_uid INTEGER NOT NULL UNIQUE)")


def test_fresh_database():
    from app.common import database
    from app.migrations import apply, WORKER_MIGRATIONS
    with temporary_database() as dsn, patch.dict(os.environ, {"DATABASE_URL": dsn}):
        with database() as c:
            assert apply(c, "worker", WORKER_MIGRATIONS) == list(range(1, len(WORKER_MIGRATIONS) + 1)) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
        with database() as c:
            assert apply(c, "worker", WORKER_MIGRATIONS) == []


def test_adopts_legacy_schema():
    from app.common import database
    from app.migrations import apply, WORKER_MIGRATIONS
    with temporary_database() as dsn, patch.dict(os.environ, {"DATABASE_URL": dsn}):
        with psycopg.connect(dsn) as c:
            c.execute(LEGACY_JOBS)
            c.execute("INSERT INTO jobs VALUES ('legacy','one','{}','completed',1,2,0,NULL,10001)")
        with database() as c:
            apply(c, "worker", WORKER_MIGRATIONS)
        with psycopg.connect(dsn) as c:
            assert c.execute("SELECT id, configured_model FROM jobs").fetchall() == [("legacy", None)]


def test_concurrent_apply():
    from app.common import database
    from app.migrations import apply, WORKER_MIGRATIONS
    with temporary_database() as dsn, patch.dict(os.environ, {"DATABASE_URL": dsn}):
        errors = []
        def run():
            try:
                with database() as c:
                    apply(c, "worker", WORKER_MIGRATIONS)
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=run) for _ in range(4)]
        [t.start() for t in threads]; [t.join() for t in threads]
        assert not errors, errors
        with psycopg.connect(dsn) as c:
            assert c.execute("SELECT version, count(*) FROM schema_migrations WHERE service='worker' GROUP BY 1 ORDER BY 1").fetchall() == [(v, 1) for v in range(1, len(WORKER_MIGRATIONS) + 1)]


def test_web_migrations():
    from app.common import database
    from app.migrations import apply, WEB_MIGRATIONS
    with temporary_database() as dsn, patch.dict(os.environ, {"DATABASE_URL": dsn}):
        with database() as c:
            assert apply(c, "web", WEB_MIGRATIONS) == list(range(1, 19))
        with psycopg.connect(dsn) as c:
            tables = {r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
        assert {"sessions", "session_deadlines", "operator_profiles", "github_connections", "llm_connections",
                "llm_connection_options", "operator_budgets", "workspace_settings", "workspace_scope", "release_notices", "mcp_keys", "mcp_calls", "mcp_runs", "mcp_changes"} <= tables


def test_missing_database_url():
    from app.common import database
    with patch.dict(os.environ, {}, clear=True):
        try:
            database()
        except RuntimeError as exc:
            assert "DATABASE_URL is required" in str(exc)
        else:
            raise AssertionError("database() must require DATABASE_URL")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("Passed: fresh, legacy-adopting, concurrent and web migrations; DATABASE_URL required.")
