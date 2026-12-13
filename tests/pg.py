"""Throwaway PostgreSQL databases for tests. Requires TEST_DATABASE_URL (an admin DSN)."""
import contextlib
import os
import secrets

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


@contextlib.contextmanager
def temporary_database():
    admin = os.environ.get("TEST_DATABASE_URL")
    if not admin:
        raise RuntimeError("Set TEST_DATABASE_URL to an admin PostgreSQL DSN to run database tests")
    name = "strix_test_" + secrets.token_hex(6)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(**(conninfo_to_dict(admin) | {"dbname": name}))
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
