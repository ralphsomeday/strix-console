"""0.13: existing data moves into the first workspace ('default'); names are unique per workspace; archive is per operator."""
import os, sys, pathlib
from unittest.mock import patch
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
import psycopg
from tests.pg import temporary_database


def upgrade(dsn, seed):
    from app.common import database
    from app.migrations import apply, WORKER_MIGRATIONS, WEB_MIGRATIONS
    with database() as c:
        apply(c, "worker", WORKER_MIGRATIONS[:6]); apply(c, "web", WEB_MIGRATIONS[:5])
    with database() as c:
        seed(c)
    with database() as c:
        apply(c, "worker", WORKER_MIGRATIONS); apply(c, "web", WEB_MIGRATIONS)


def test_existing_data_lands_in_default():
    from app.common import database
    with temporary_database() as dsn, patch.dict(os.environ, {"DATABASE_URL": dsn}):
        def seed(c):
            c.execute("INSERT INTO workspace_settings VALUES (1,'Acme')")
            c.execute("INSERT INTO workspace_scope VALUES (1,'[\"staging.acme.test\"]')")
            c.execute("INSERT INTO applications (id,name,created_by,created,updated) VALUES ('a1','Shop','x',0,0)")
            c.execute("INSERT INTO personas (id,name,role,login_url,username,login_method,sealed_secrets,created,updated) "
                      "VALUES ('p1','customer-a','Customer','https://x.test/','u','password','\\x00',0,0)")
            c.execute("INSERT INTO jobs (id,owner,scan,status,created,scanner_uid) VALUES ('j1','one','{}','completed',0,64001)")
        upgrade(dsn, seed)
        with database() as c:
            assert [dict(r) for r in c.execute("SELECT id,name,hosts FROM workspaces")] == [{'id': 'default', 'name': 'Acme', 'hosts': ['staging.acme.test']}]
            assert c.execute("SELECT workspace_id FROM applications").fetchone()['workspace_id'] == 'default'
            assert c.execute("SELECT workspace_id FROM personas").fetchone()['workspace_id'] == 'default'
            assert c.execute("SELECT workspace_id FROM jobs").fetchone()['workspace_id'] == 'default'
            c.execute("INSERT INTO workspaces (id,name,description,hosts,created) VALUES ('w2','Other','','[]',0)")
            c.execute("INSERT INTO applications (id,name,created_by,created,updated,workspace_id) VALUES ('a2','Shop','x',0,0,'w2')")
            c.execute("INSERT INTO personas (id,name,role,login_url,username,login_method,sealed_secrets,created,updated,workspace_id) "
                      "VALUES ('p2','customer-a','Customer','https://x.test/','u','password','\\x00',0,0,'w2')")
            c.execute("INSERT INTO job_archives VALUES ('j1','one',0)")
            c.execute("INSERT INTO job_archives VALUES ('j1','two',0)")
            c.execute("INSERT INTO job_artifacts VALUES ('j1','findings','\\x7b7d',0)")
            c.execute("INSERT INTO job_events VALUES ('j1',0,'two','cancel','')")
            c.execute("INSERT INTO operator_workspace VALUES ('one','w2')")
        for sql in ("INSERT INTO applications (id,name,created_by,created,updated,workspace_id) VALUES ('a3','Shop','x',0,0,'w2')",
                    "INSERT INTO workspaces (id,name,description,hosts,created) VALUES ('w3','Other','',NULL,0)"):
            try:
                with database() as c:
                    c.execute(sql)
            except psycopg.errors.UniqueViolation:
                continue
            raise AssertionError("duplicate accepted: " + sql)


def test_no_saved_settings():
    from app.common import database
    with temporary_database() as dsn, patch.dict(os.environ, {"DATABASE_URL": dsn}):
        upgrade(dsn, lambda c: None)
        with database() as c:
            assert [dict(r) for r in c.execute("SELECT id,name,hosts FROM workspaces")] == [{'id': 'default', 'name': 'Security workspace', 'hosts': None}]


test_existing_data_lands_in_default()
test_no_saved_settings()
print("Passed: existing data moves into the default workspace; names unique per workspace; archive per operator.")
