"""Create one login role and one owned database per service on Railway's managed Postgres.

Runs as the private Bootstrap service with ADMIN_DATABASE_URL=${{Postgres.DATABASE_URL}}.
Idempotent: existing roles get their password re-set (so rotating a password variable works),
existing databases are left untouched. Passwords are sent as quoted literals, never formatted raw.
"""
import os
import sys

import psycopg
from psycopg import sql

SERVICES = (("keycloak", "KEYCLOAK_DB_PASSWORD"), ("strix_web", "CONSOLE_DB_PASSWORD"), ("strix_worker", "WORKER_DB_PASSWORD"))


def main() -> int:
    admin = os.environ.get("ADMIN_DATABASE_URL")
    missing = [name for name in ["ADMIN_DATABASE_URL", *(v for _, v in SERVICES)] if not os.environ.get(name)]
    if missing:
        print("Missing required variables: " + ", ".join(missing), file=sys.stderr)
        return 1
    created = []
    with psycopg.connect(admin, autocommit=True) as c:
        for name, variable in SERVICES:
            password = sql.Literal(os.environ[variable])
            if c.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (name,)).fetchone():
                c.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(name), password))
            else:
                c.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(name), password))
                created.append("role " + name)
            if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
                c.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(name), sql.Identifier(name)))
                created.append("database " + name)
    print("created: " + (", ".join(created) if created else "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
