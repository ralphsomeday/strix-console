import os
import secrets
import time
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator


def _check_url(value):
    p = urlsplit(value)
    if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password or p.fragment:
        raise ValueError("Use an HTTP(S) URL without credentials or fragments")
    if any(ord(c) < 33 for c in value) or "\\" in value:
        raise ValueError("Invalid URL")
    return value


class FingerprintInput(BaseModel):
    targets: list[str] = Field(min_length=1, max_length=10)

    @field_validator("targets")
    @classmethod
    def target_urls(cls, value):
        return [_check_url(v.strip()) for v in value]


class ScanInput(BaseModel):
    target: str = Field(default="", max_length=2048)  # = targets[0], kept for older jobs and the list view
    targets: list[str] = Field(default_factory=list, max_length=10)
    instructions: str = Field(default="", max_length=8000)
    skills: list[str] = Field(default_factory=list, max_length=20)
    personas: list[str] = Field(default_factory=list, max_length=10)  # persona ids; secrets travel sealed, never here
    max_turns: int = Field(ge=1, le=5000, default=500)  # operator ceiling: MAX_AGENT_TURNS
    llm_connection_id: str | None = Field(default=None, max_length=40)
    goal: str | None = Field(default=None, max_length=20, pattern=r"^[a-z_]+$")  # the goal card chosen in the form  # Console only: which saved connection
    mode: str = "quick"
    budget_usd: float = Field(ge=0.05, le=1000)
    timeout_minutes: int = Field(ge=1, le=1440, default=5)  # operator ceiling: MAX_SCAN_MINUTES
    authorized: bool = False
    repository: str | None = Field(default=None, max_length=300)

    @field_validator("repository")
    @classmethod
    def github_repository(cls, value):
        if value is None or value == "":
            return None
        import re
        if not re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
            raise ValueError("Select a GitHub repository URL without credentials or extra path components")
        return value.removesuffix(".git")

    @model_validator(mode="before")
    @classmethod
    def one_target_list(cls, data):
        if isinstance(data, dict) and not data.get("targets") and data.get("target"):
            data = {**data, "targets": [data["target"]]}
        return data

    @field_validator("targets")
    @classmethod
    def target_urls(cls, value):
        if not value:
            raise ValueError("Add at least one target")
        return [_check_url(v) for v in value]

    @model_validator(mode="after")
    def first_target(self):
        self.target = self.targets[0]
        return self

    @field_validator("skills")
    @classmethod
    def skill_names(cls, value):
        import re
        if any(not re.fullmatch(r"[a-z0-9_]+/[a-z0-9_]+", v) for v in value):
            raise ValueError("Skills are named <category>/<name>")
        return list(dict.fromkeys(value))

    @field_validator("mode")
    @classmethod
    def scan_mode(cls, value):
        if value not in {"quick", "standard", "deep"}:
            raise ValueError("Unknown scan mode")
        return value


def session_idle_seconds() -> int:
    """SESSION_IDLE_MINUTES: a sign-in ends after this long without activity. Default 60, kept between 15 and 120;
    the eight-hour maximum applies whatever this is. Keycloak's idle timeout follows the same variable."""
    raw = (os.environ.get("SESSION_IDLE_MINUTES") or "").strip()
    minutes = int(raw) if raw.isdigit() else 60
    return max(15, min(120, minutes)) * 60


def max_scan_minutes() -> int:
    """Operator-configured ceiling for one assessment's time limit (default 4 hours, never above 24)."""
    return max(1, min(1440, int(os.environ.get("MAX_SCAN_MINUTES", "240"))))


def total_budget_cap() -> float | None:
    """MAX_TOTAL_RUNNING_BUDGET (USD): the sum of running scans' budgets may not exceed it. Empty = no cap."""
    value = os.environ.get("MAX_TOTAL_RUNNING_BUDGET", "50").strip()
    return max(0.0, float(value)) if value else None


def max_concurrent_scans() -> int:
    """MAX_CONCURRENT_SCANS: scans one Worker runs at the same time (1-8, each in its own mount namespace)."""
    try:
        value = int(os.environ.get("MAX_CONCURRENT_SCANS") or "1")
    except ValueError:
        value = 1
    return min(8, max(1, value))


def max_queued_scans() -> int:
    return max(1, int(os.environ.get("MAX_QUEUED_SCANS") or "5"))


def max_agent_turns() -> int:
    """Operator ceiling for Strix steps per agent: MAX_AGENT_TURNS, default 500 (Strix's own default), at most 5000.
    Strix accepts any positive number; budget and time limit are what end a scan."""
    try:
        value = int(os.environ.get("MAX_AGENT_TURNS") or "500")
    except ValueError:
        value = 500
    return max(1, min(5000, value))


def enforce_scope(scan: ScanInput, hosts=None):
    hosts = {x.strip().lower() for x in (hosts if hosts is not None else os.environ.get("SCAN_ALLOWED_HOSTS", "").split(",")) if x.strip()}
    if not scan.authorized:
        raise HTTPException(422, "Confirm that you are authorized to test this target")
    for target in scan.targets:
        if not hosts or urlsplit(target).hostname.lower() not in hosts:
            raise HTTPException(403, "This hostname is not in the operator-configured target allowlist")
    if scan.budget_usd > float(os.environ.get("MAX_SCAN_BUDGET_USD", "1")):
        raise HTTPException(422, "Requested scan budget exceeds the configured maximum")
    if scan.timeout_minutes > max_scan_minutes():
        raise HTTPException(422, f"Requested time limit exceeds the configured maximum of {max_scan_minutes()} minutes")
    if scan.max_turns > max_agent_turns():
        raise HTTPException(422, f"Requested step limit exceeds the configured maximum of {max_agent_turns()} steps")


def database():
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("DATABASE_URL is required")
    import psycopg
    from psycopg.rows import dict_row

    class PostgreSQL:
        def __enter__(self):
            self.connection = psycopg.connect(dsn, row_factory=dict_row)
            return self

        def execute(self, sql, args=()):
            return self.connection.execute(sql.replace("?", "%s"), args)

        def __exit__(self, kind, value, tb):
            try:
                self.connection.rollback() if kind else self.connection.commit()
            finally:
                self.connection.close()
    return PostgreSQL()


def require_secret(value, label):
    if not value or len(value) < 32:
        raise RuntimeError(f"{label} must contain at least 32 random characters")
    return value


def security_headers(response):
    """Strict defaults on every response. A route may only tighten the CSP (to default-src 'none') and opt into private
    caching (immutable, versioned URLs such as workspace logos); anything else it set is replaced."""
    own_csp, own_cache = response.headers.get("Content-Security-Policy", ""), response.headers.get("Cache-Control", "")
    response.headers.update({
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
    })
    if own_csp.startswith("default-src 'none'"):
        response.headers["Content-Security-Policy"] = own_csp
    if own_cache.startswith("private, max-age="):
        response.headers["Cache-Control"] = own_cache
    return response
