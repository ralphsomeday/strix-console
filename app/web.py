import asyncio
import contextlib
import logging
from datetime import datetime
import os
import secrets
import time
import base64
import hashlib
import re
import json
import uuid
import ipaddress
from urllib.parse import quote, urlencode, urlsplit
from pydantic import BaseModel, Field, ValidationError
from typing import Literal
from pathlib import Path

import httpx
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from cryptography.fernet import Fernet

from .provider_preflight import check_model
from . import personas
from . import copilot
from . import inbox
from . import findings as tracked
from . import integrations, linear, slack
from . import run_events
from . import overview_history
from .integrations import IntegrationError
from . import logos
from . import mcp, mcp_spend
from .goals import GOALS as PLAN_GOALS, SAFETY
from .provider_options import azure_options
from .model_guidance import guidance
from .updates import read_version, update_status
from .agent_report import compose, one_finding, report_refs, overview as report_overview
from . import schedules
from .run_time import duration_text, run_time
from .report_pdf import render_pdf
from .common import FingerprintInput, ScanInput, database, enforce_scope, max_agent_turns, max_scan_minutes, require_secret, session_idle_seconds, security_headers
from .migrations import WEB_MIGRATIONS, apply

PROVIDERS = {
    "azure": (None, "azure"),
    "openai": ("https://api.openai.com/v1/models", "bearer"),
    "anthropic": ("https://api.anthropic.com/v1/models", "anthropic"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/models", "google"),
    "openrouter": ("https://openrouter.ai/api/v1/auth/key", "bearer"),
    "vercel_ai_gateway": ("https://ai-gateway.vercel.sh/v1/models", "bearer"),
    "deepseek": ("https://api.deepseek.com/models", "bearer"),
    "moonshot": ("https://api.moonshot.ai/v1/models", "bearer"),
}
class LlmSettings(BaseModel):
    connection_id: str | None = Field(default=None, max_length=40)
    name: str = Field(default="", max_length=60)
    provider: str = Field(max_length=30)
    model: str = Field(min_length=1, max_length=160)
    api_key: str = Field(default="", max_length=1024)
    endpoint: str = Field(default="", max_length=300)
    api_version: str = Field(default="2024-10-21", max_length=30)
    input_cost_per_mtok: float | None = Field(default=None,gt=0,le=10000)
    output_cost_per_mtok: float | None = Field(default=None,gt=0,le=10000)
    available_in: str | None = Field(default=None, pattern=r"^(all|selected)$")  # None keeps what is saved
    workspaces: list[str] = Field(default_factory=list, max_length=50)
class RunConfig(BaseModel):
    """The saved part of an assessment form; targets live on the environment."""
    goal: str | None = Field(default=None, max_length=20, pattern=r"^[a-z_]+$")
    mode: str = Field(default="standard", pattern=r"^(quick|standard|deep)$")
    budget_usd: float = Field(default=1, ge=0.05, le=1000)
    timeout_minutes: int = Field(default=60, ge=1, le=1440)
    max_turns: int = Field(default=500, ge=1, le=5000)
    skills: list[str] = Field(default_factory=list, max_length=20)
    instructions: str = Field(default="", max_length=8000)
    llm_connection_id: str | None = Field(default=None, max_length=40)
    repository: str | None = Field(default=None, max_length=300)
    use_history: bool = True  # tell the agent what earlier assessments of the environment found and what the team decided


class ApplicationIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=500)


class EnvironmentIn(BaseModel):
    """What gets tested. Run settings live in assessment plans; personas belong to the environment."""
    name: str = Field(min_length=1, max_length=60)
    targets: list[str] = Field(min_length=1, max_length=10)


class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    run_config: RunConfig


class RunIn(BaseModel):
    """Run an environment: omitted fields reuse the environment's last run."""
    plan_id: str | None = Field(default=None, max_length=80)
    targets: list[str] | None = Field(default=None, max_length=10)
    persona_ids: list[str] | None = Field(default=None, max_length=10)
    run_config: RunConfig | None = None  # a focus chosen on the spot instead of a saved plan


class ScheduleIn(BaseModel):
    """A schedule: an environment's plan, targets and personas, run daily, weekly or only from CI."""
    name: str = Field(min_length=1, max_length=60)
    plan_id: str = Field(max_length=80)
    targets: list[str] = Field(min_length=1, max_length=10)
    persona_ids: list[str] = Field(default_factory=list, max_length=10)
    cadence: Literal["daily", "weekly", "ci"]
    days: list[int] = Field(default_factory=list, max_length=7)
    time_of_day: str = Field(default="07:00", max_length=8)
    timezone: str = Field(default="UTC", max_length=64)


class PersonaCopy(BaseModel):
    environment_id: str = Field(min_length=1, max_length=80)
    login_target: str = Field(min_length=1, max_length=500)
    name: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")


class BudgetRaise(BaseModel):
    budget_usd: float = Field(gt=0, le=1000)


class BudgetSettings(BaseModel):
    default_budget: float = Field(ge=0.05, le=1000)
    ceiling_budget: float = Field(ge=0.05, le=1000)
class ModelDiscovery(BaseModel):
    connection_id: str | None = Field(default=None, max_length=40)
    provider: str = Field(max_length=30)
    api_key: str = Field(default="", max_length=1024)
class WorkspaceSettings(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    allowed_hosts: list[str] | None = Field(default=None, max_length=25)


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=500)


class WorkspaceUpdate(WorkspaceIn):
    allowed_hosts: list[str] = Field(default_factory=list, max_length=25)


class FindingStatus(BaseModel):
    status: Literal["open", "fixed", "accepted", "false_positive"]
    note: str = Field(default="", max_length=1000)


class SlackIn(BaseModel):
    url: str = Field(min_length=1, max_length=300)
    channel_label: str = Field(default="", max_length=80)


class McpAccess(BaseModel):
    """What an access key may do. `authorized`: the person may have this workspace's allowed hosts tested, later ones too."""
    level: Literal["findings", "setup", "runs"] = "findings"
    weekly_limit: float | None = Field(default=None, ge=0.05, le=10000)
    authorized: bool = False
    stop_runs: bool = False  # when the key loses "runs": also stop what it has queued or running


class McpKeyIn(McpAccess):
    name: str = Field(min_length=1, max_length=60)


class LinearKey(BaseModel):
    api_key: str | None = Field(default=None, max_length=200)
    team_id: str | None = Field(default=None, max_length=64)


class LinearIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=200)
    team_id: str = Field(min_length=1, max_length=64)
    label_id: str | None = Field(default=None, max_length=64)
    include_steps: bool = True


class WorkspaceChoice(BaseModel):
    id: str = Field(min_length=1, max_length=64)




def record_sign_in(c, subject: str, name: str) -> None:
    """The operator's display name and when they last signed in (schedules pause after 30 days without one)."""
    c.execute("INSERT INTO operator_profiles (subject, display_name, last_sign_in) VALUES (?,?,?) ON CONFLICT(subject) "
              "DO UPDATE SET display_name=excluded.display_name, last_sign_in=excluded.last_sign_in", (subject, name, time.time()))

def create_app():
    base = os.environ["PUBLIC_BASE_URL"].rstrip("/")
    issuer = os.environ["OIDC_ISSUER"].rstrip("/")
    production = os.environ.get("APP_ENV", "production") == "production"
    if production and (not base.startswith("https://") or not issuer.startswith("https://")):
        raise RuntimeError("Production requires HTTPS for dashboard and OIDC issuer")
    if not production and not base.startswith(("http://localhost:", "http://127.0.0.1:")):
        raise RuntimeError("Local configuration must bind to loopback")
    cookie_secret = require_secret(os.environ.get("SESSION_SECRET"), "SESSION_SECRET")
    worker_key = require_secret(os.environ.get("WORKER_TOKEN"), "WORKER_TOKEN")
    worker_url = os.environ["WORKER_URL"].rstrip("/")
    personas.check_key()
    with database() as c:
        apply(c, "web", WEB_MIGRATIONS)
    settings_secret = require_secret(os.environ.get("SETTINGS_ENCRYPTION_KEY", cookie_secret), "SETTINGS_ENCRYPTION_KEY")
    settings_seal = Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings_secret.encode()).digest()))
    def llm_connection(subject, connection_id=None, workspace_id=None):
        """The operator's chosen saved connection, or their default when none is named. Never another operator's.
        With a workspace, only a connection available there: a named one elsewhere is refused, and the default is
        skipped for the first connection that is available."""
        here = "(workspaces IS NULL OR workspaces @> jsonb_build_array(?::text))"
        with database() as c:
            if connection_id:
                row = c.execute("SELECT * FROM llm_profiles WHERE subject=? AND id=?", (subject, connection_id)).fetchone()
                if not row:
                    raise HTTPException(404, "That model connection was not found")
                if workspace_id and not available_in(row, workspace_id):
                    raise HTTPException(422, f"The model connection {row['name']} is not available in this workspace. Pick another one, or change where it is available in Settings")
            elif workspace_id:
                row = c.execute(f"SELECT * FROM llm_profiles WHERE subject=? AND {here} ORDER BY is_default DESC, created LIMIT 1", (subject, workspace_id)).fetchone()
            else:
                row = c.execute("SELECT * FROM llm_profiles WHERE subject=? ORDER BY is_default DESC, created LIMIT 1", (subject,)).fetchone()
        if not row:return None
        result=dict(row)
        result["options"]=json.loads(result["options"] or "{}")
        return result
    def available_in(row, workspace_id):
        return row.get("workspaces") is None or workspace_id in row["workspaces"]
    def connection_scope(data, existing):
        """None means every workspace; a list names the workspaces the connection is available in."""
        if data.available_in is None:
            return (existing or {}).get("workspaces")
        if data.available_in == "all":
            return None
        chosen = list(dict.fromkeys(data.workspaces))
        if not chosen:
            raise HTTPException(422, "Pick at least one workspace, or make the connection available in all workspaces")
        if any(not workspace_row(w) for w in chosen):
            raise HTTPException(422, "One of the chosen workspaces no longer exists")
        return chosen
    def public_connection(row):
        return {"id": row["id"], "name": row["name"], "provider": row["provider"], "model": row["model"],
                "is_default": bool(row["is_default"]), "key_configured": True, "workspaces": row.get("workspaces"), **(row["options"] if isinstance(row["options"], dict) else json.loads(row["options"] or "{}"))}
    def store_connection(subject, data, existing):
        key, model = validate_llm(data, existing)
        options = connection_options(data, existing)
        scope = connection_scope(data, existing)
        if data.provider=="azure" and not re.fullmatch(r"[A-Za-z0-9_.-]+",model.removeprefix("azure/")):
            raise HTTPException(422,"Enter the Azure deployment name, not a URL")
        name = (data.name or (existing or {}).get("name") or "Default").strip()
        if not name or any(ord(x) < 32 for x in name):
            raise HTTPException(422, "Give the connection a name")
        encrypted = settings_seal.encrypt(key.encode()).decode()
        now = time.time()
        with database() as c:
            if existing:
                c.execute("UPDATE llm_profiles SET name=?, provider=?, model=?, encrypted_key=?, options=?, workspaces=?::jsonb, updated=? WHERE id=? AND subject=?",
                          (name, data.provider, model, encrypted, json.dumps(options), None if scope is None else json.dumps(scope), now, existing["id"], subject))
                cid = existing["id"]
            else:
                cid = secrets.token_hex(8)
                first = c.execute("SELECT 1 FROM llm_profiles WHERE subject=?", (subject,)).fetchone() is None
                c.execute("INSERT INTO llm_profiles (id, subject, name, provider, model, encrypted_key, options, is_default, created, updated, workspaces) VALUES (?,?,?,?,?,?,?,?,?,?,?::jsonb)",
                          (cid, subject, name, data.provider, model, encrypted, json.dumps(options), first, now, now, None if scope is None else json.dumps(scope)))
        return public_connection(llm_connection(subject, cid))
    def budgets(subject):
        hard=float(os.environ.get("MAX_SCAN_BUDGET_USD","10"))
        with database() as c:
            row=c.execute("SELECT * FROM operator_budgets WHERE subject=?",(subject,)).fetchone()
        ceiling=min(row["ceiling_budget"] if row else hard,hard)
        return {"default_budget":min(row["default_budget"] if row else .25,ceiling),"ceiling_budget":ceiling,"deployment_ceiling":hard}
    def connection_options(data,existing):
        if data.provider!="azure":return {}
        old=existing.get("options",{}) if existing and existing["provider"]=="azure" else {}
        input_cost=data.input_cost_per_mtok or old.get("input_cost_per_mtok")
        output_cost=data.output_cost_per_mtok or old.get("output_cost_per_mtok")
        if input_cost is None or output_cost is None:
            raise HTTPException(422,"Enter both token prices so Strix can estimate spending for your custom deployment")
        return azure_options(data.endpoint or old.get("endpoint",""),data.api_version,input_cost,output_cost)
    def workspace_row(workspace_id):
        if not isinstance(workspace_id, str) or not re.fullmatch(r"[a-z0-9-]{1,64}", workspace_id):
            return None
        with database() as c:
            row = c.execute("SELECT id, name, description, hosts, logo_updated FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
        return dict(row) if row else None
    def current_workspace(request, user):
        """The tab's X-Workspace if it exists, else this operator's last choice, else 'default', else the oldest."""
        with database() as c:
            remembered = c.execute("SELECT workspace_id FROM operator_workspace WHERE subject=?", (user["subject"],)).fetchone()
        for candidate in (request.headers.get("x-workspace"), remembered and remembered["workspace_id"], "default"):
            if row := workspace_row(candidate):
                return row | {"hosts": workspace_hosts(row["id"])}
        with database() as c:
            row = dict(c.execute("SELECT id, name, description, hosts, logo_updated FROM workspaces ORDER BY created, id LIMIT 1").fetchone())
        return row | {"hosts": workspace_hosts(row["id"])}
    def validate_workspace_name(raw):
        name = raw.strip()
        if not name or any(ord(x) < 32 for x in name):
            raise HTTPException(422, "Enter a workspace name")
        return name
    def validate_hosts(raw_hosts):
        hosts = []
        for raw in raw_hosts:
            host = raw.strip().lower()
            if len(host) > 253:
                raise HTTPException(422, "Use exact hostnames or IP addresses, without URL paths or wildcards")
            try:
                ipaddress.ip_address(host)
            except ValueError:
                if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or ".." in host:
                    raise HTTPException(422, "Use exact hostnames or IP addresses, without URL paths or wildcards")
            if host not in hosts:
                hosts.append(host)
        return hosts
    async def workspace_counts(workspace_id, subject, strict=False):
        """Applications and personas from the Console's database; assessments from the Worker, which has its own.
        strict: raise if the Worker can't answer (deleting a workspace must not orphan its assessments)."""
        with database() as c:
            counts = {k: c.execute(q, (workspace_id,)).fetchone()["n"] for k, q in (
                ("applications", "SELECT count(*) AS n FROM applications WHERE workspace_id=?"),
                ("personas", "SELECT count(*) AS n FROM personas WHERE workspace_id=?"))}
        try:
            counts["assessments"] = (await worker("GET", "/jobs/count?workspace=" + quote(workspace_id), subject)).json()["n"]
        except HTTPException:
            if strict:
                raise
            counts["assessments"] = None
        return counts
    def logo_url(row):
        return f"/api/workspaces/{row['id']}/logo?v={int(row['logo_updated'] * 1000)}" if row.get("logo_updated") else None
    def public_workspace(row):
        return {"id": row["id"], "name": row["name"], "description": row["description"], "hosts": workspace_hosts(row["id"]), "logo": logo_url(row)}
    def operator_name(subject):
        with database() as c:
            row = c.execute("SELECT display_name FROM operator_profiles WHERE subject=?", (subject,)).fetchone()
        return row["display_name"] if row else "Operator"
    def status_author(status_by):
        """Who set a finding's status: an operator by name, or "Linear: ..." and "Claude (...)" as stored."""
        if not status_by or status_by.startswith("Linear: ") or tracked.set_by_ai(status_by):
            return status_by or None
        return operator_name(status_by)
    def workspace_hosts(workspace_id="default"):
        """A workspace's allowed hosts; NULL (only ever on 'default') falls back to SCAN_ALLOWED_HOSTS as before 0.13."""
        row = workspace_row(workspace_id)
        if row and row["hosts"] is not None:
            return list(row["hosts"])
        if workspace_id == "default":
            return [x.strip().lower() for x in os.environ.get("SCAN_ALLOWED_HOSTS", "").split(",") if x.strip()]
        return []
    def validate_llm(data, existing):
        if data.provider not in PROVIDERS or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,159}", data.model):
            raise HTTPException(422, "Choose a supported provider and a valid model identifier")
        key = data.api_key
        if not key and existing and existing["provider"] == data.provider:
            key = settings_seal.decrypt(existing["encrypted_key"].encode()).decode()
        if len(key) < 10 or any(ord(x) < 33 or ord(x) > 126 for x in key):
            raise HTTPException(422, "Enter a valid API key; an existing key can be retained for the same provider")
        model = data.model if data.model.startswith(data.provider + "/") else data.provider + "/" + data.model
        return key, model
    seal = Fernet(base64.urlsafe_b64encode(hashlib.sha256(cookie_secret.encode()).digest()))
    @contextlib.asynccontextmanager
    async def lifespan(app):
        task = None
        if os.environ.get("SCHEDULES_DISABLED") != "1":
            async def schedule_loop():
                """Start due schedules once a minute. Each schedule is claimed by moving its next run first, so several
                Console copies never start it twice; one failing schedule never stops the others."""
                while True:
                    await asyncio.sleep(60)
                    try:
                        await app.state.run_due_schedules()
                    except Exception:
                        logging.getLogger("strix.schedules").exception("Schedule tick failed")
                    for step in (app.state.settle_mcp, app.state.notice_runs, app.state.notice_release, app.state.deliver_outbox):  # Slack and Linear
                        try:
                            await step()
                        except Exception:
                            logging.getLogger("strix.integrations").exception("Integrations tick failed")
            task = asyncio.create_task(schedule_loop())
        try:
            yield
        finally:
            if task:
                task.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(SessionMiddleware, secret_key=cookie_secret, session_cookie="strix_session",
                       https_only=production, same_site="lax", max_age=8 * 3600)
    # The cookie lasts the eight-hour maximum: Starlette re-sends it only when the session changes, so a shorter max
    # age ended every sign-in that long after signing in, however active. The server enforces the idle timeout.
    oauth = OAuth()
    oauth.register("keycloak", client_id=os.environ["OIDC_CLIENT_ID"],
                   client_secret=os.environ["OIDC_CLIENT_SECRET"],
                   server_metadata_url=issuer + "/.well-known/openid-configuration",
                   client_kwargs={"scope": "openid profile", "code_challenge_method": "S256"})
    github_ready = bool(os.environ.get("GITHUB_CLIENT_ID") and os.environ.get("GITHUB_CLIENT_SECRET"))
    if github_ready:
        oauth.register("github", client_id=os.environ["GITHUB_CLIENT_ID"], client_secret=os.environ["GITHUB_CLIENT_SECRET"],
                       authorize_url="https://github.com/login/oauth/authorize", access_token_url="https://github.com/login/oauth/access_token",
                       client_kwargs={"scope": ""})

    def github_token(subject):
        with database() as c:
            row = c.execute("SELECT * FROM github_connections WHERE subject=? AND expires>?", (subject, time.time())).fetchone()
        if not row:
            raise HTTPException(409, "Connect your GitHub App account before selecting a repository")
        return seal.decrypt(row["encrypted_token"].encode()).decode()

    async def github_get(path, token):
        async with httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=False) as client:
            r = await client.get("https://api.github.com" + path, headers={"Authorization": "Bearer " + token,
                                 "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        if r.status_code != 200:
            raise HTTPException(409, "GitHub access could not be verified; reconnect and check repository installation permissions")
        return r.json()

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Never reflect secret-bearing request inputs in validation responses.
        errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.middleware("http")
    async def headers(request, call_next):
        return security_headers(await call_next(request))

    def identity(request, mutate=False):
        sid = request.session.get("sid", "")
        with database() as c:
            current = time.time()
            row = c.execute("SELECT * FROM sessions WHERE sid=? AND expires>?", (sid, current)).fetchone()
            deadline = c.execute("SELECT expires FROM session_deadlines WHERE sid=?", (sid,)).fetchone()
            if row is not None and deadline is not None and deadline["expires"] <= current:
                c.execute("DELETE FROM sessions WHERE sid=?", (sid,))
                row = None
            if row is not None:
                # Extend active sessions within the original eight-hour absolute deadline.
                absolute = deadline["expires"] if deadline else row["expires"]
                c.execute("UPDATE sessions SET expires=? WHERE sid=?", (min(current + session_idle_seconds(), absolute), sid))
        if row is None:
            raise HTTPException(401, "Your session has expired. Sign in again to continue")
        if mutate:
            if request.headers.get("origin") != base:
                raise HTTPException(403, "Invalid request origin")
            if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), row["csrf"]):
                raise HTTPException(403, "Invalid CSRF token")
        return dict(row)

    async def worker(method, path, subject, repository_token=None, llm=None, workspace=None, **kwargs):
        headers = {"X-Worker-Token": worker_key, "X-Operator": subject}
        if workspace:
            headers["X-Workspace"] = workspace
        if method == "POST" and path in ("/jobs", "/fingerprint"):
            # every target was checked against the workspace scope by the Console before this call
            body = kwargs["json"].get("scan", kwargs["json"])
            headers["X-Approved-Target"] = ",".join(sorted({urlsplit(t).hostname.lower() for t in body["targets"]}))
        if llm:
            headers["X-LLM-API-Key"] = settings_seal.decrypt(llm["encrypted_key"].encode()).decode()
            headers["X-LLM-Model"] = llm["model"]
            if llm.get("options"):
                headers["X-LLM-Options"] = json.dumps(llm["options"])
        if repository_token:
            headers["X-Repository-Token"] = repository_token
        async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
            try:
                r = await client.request(method, worker_url + path,
                                         headers=headers, **kwargs)
            except httpx.RequestError:
                raise HTTPException(503, "The scan worker is unavailable")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", "Worker request failed")
                said = isinstance(detail, str) and detail != "Worker request failed"
            except (ValueError, AttributeError):
                detail, said = "Worker request failed", False
            exc = HTTPException(r.status_code, detail)
            exc.refused = r.status_code < 500 or said  # it answered and said why, so it did nothing
            raise exc
        return r

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    inbound_secret = os.environ.get("INBOUND_SECRET", "")
    public_host = urlsplit(base).hostname
    MAIL_LIMIT, MAIL_DAYS = 1024 * 1024, 7

    def purge_mail(c):
        c.execute("DELETE FROM persona_mail WHERE received<?", (time.time() - MAIL_DAYS * 86400,))

    def inbound_parts(content_type: str, body: bytes) -> tuple[list[str], bytes]:
        """Recipients and raw MIME from a Cloudflare Email Worker (message/rfc822) or SendGrid Inbound Parse with raw (multipart)."""
        from email import policy
        from email.parser import BytesParser
        if content_type.startswith("multipart/form-data"):
            form = BytesParser(policy=policy.default).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
            fields = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True) or b"" for p in form.iter_parts()}
            raw = fields.get("email", b"")
            to = fields.get("to", b"").decode(errors="replace")
        else:
            raw, to = body, ""
        msg = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
        import email.utils
        # Python 3.14's strict getaddresses returns nothing if any field is empty, so parse each non-empty field alone.
        fields = [f for f in [to] + [str(msg.get(h, "")) for h in ("to", "cc", "delivered-to")] if f.strip()]
        found = [a for f in fields for _, a in email.utils.getaddresses([f]) if a]
        return [a.lower() for a in found], raw

    @app.post("/inbound/{secret}", status_code=202)
    async def inbound(secret: str, request: Request):
        if not inbound_secret or not secrets.compare_digest(secret, inbound_secret):
            raise HTTPException(404)
        body = await request.body()
        with database() as c:
            purge_mail(c)
            if len(body) > MAIL_LIMIT:
                return {"stored": 0}
            recipients, raw = inbound_parts(request.headers.get("content-type", ""), body)
            extra = request.headers.get("x-envelope-to", "").lower()
            wanted = set(recipients + ([extra] if extra else []))
            known = [r["inbox_address"] for r in c.execute("SELECT inbox_address FROM personas WHERE inbox_address IS NOT NULL").fetchall()
                     if r["inbox_address"].lower() in wanted]
            for address in known:
                c.execute("INSERT INTO persona_mail VALUES (?,?,?,?)", (str(uuid.uuid4()), address.lower(), time.time(), raw))
        return {"stored": len(known)}

    @app.get("/internal/persona-mail/{address}")
    def persona_mail(address: str, request: Request, since: float = 0):
        if request.url.hostname == public_host:
            raise HTTPException(404)
        if not secrets.compare_digest(request.headers.get("x-worker-token", ""), worker_key):
            raise HTTPException(401)
        with database() as c:
            purge_mail(c)
            row = c.execute("SELECT raw, received FROM persona_mail WHERE address=? AND received>=? ORDER BY received DESC LIMIT 1",
                            (address.lower(), since)).fetchone()
        if not row:
            raise HTTPException(404)
        message = inbox.parse_rfc822(bytes(row["raw"]))
        message["received"] = row["received"]
        return message

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(Path(__file__).parent / "static/favicon.ico", media_type="image/x-icon")

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent / "static/index.html")

    @app.get("/app")
    @app.get("/app/{path:path}")
    def app_page(path: str = ""):
        return FileResponse(Path(__file__).parent / "static/index.html")

    @app.get("/login")
    async def login(request: Request):
        destination = request.query_params.get("next", "/app")
        if len(destination) > 1024 or not (destination == "/app" or destination.startswith("/app/")) or "\\" in destination or any(ord(c) < 32 for c in destination):
            destination = "/app"
        request.session["return_to"] = destination
        try:
            return await oauth.keycloak.authorize_redirect(request, base + "/auth/callback")
        except (httpx.RequestError, httpx.HTTPStatusError):
            request.session.clear()
            return RedirectResponse("/?login=unavailable", status_code=303)

    @app.get("/auth/callback")
    async def callback(request: Request):
        try:
            token = await oauth.keycloak.authorize_access_token(request)
        except Exception:
            request.session.clear()
            raise HTTPException(401, "Sign-in verification failed")
        user = token.get("userinfo") or {}
        # Authlib validates the signed ID token, issuer, audience, nonce and expiry.
        if user.get("iss") != issuer or not user.get("sub") or "/strix-operators" not in user.get("groups", []):
            request.session.clear()
            raise HTTPException(403, "This account is not a Strix operator")
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with database() as c:
            c.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
            c.execute("INSERT INTO sessions VALUES (?,?,?,?)", (sid, user["sub"], csrf, time.time() + session_idle_seconds()))
            c.execute("INSERT INTO session_deadlines VALUES (?,?)", (sid, time.time() + 8 * 3600))
            record_sign_in(c, user["sub"], str(user.get("name") or user.get("preferred_username") or "Operator")[:100])
        destination = request.session.get("return_to", "/app")
        request.session.clear()
        request.session["sid"] = sid
        return RedirectResponse(destination, status_code=303)

    @app.get("/api/me")
    async def me(request: Request):
        user = identity(request)
        status = (await worker("GET", "/status", user["subject"])).json()
        with database() as c:
            connected = c.execute("SELECT subject FROM github_connections WHERE subject=? AND expires>?", (user["subject"], time.time())).fetchone() is not None
        return {"subject": user["subject"], "display_name": operator_name(user["subject"]), "csrf": user["csrf"], "github_ready": github_ready, "github_connected": connected, **status, "ready": bool(status["ready"] or llm_connection(user["subject"])), "workspace_name": (ws := current_workspace(request, user))["name"], "workspace": {"id": ws["id"], "name": ws["name"], "logo": logo_url(ws)}, "allowed_hosts": ws["hosts"], "budget_settings": budgets(user["subject"]), "max_budget_usd": budgets(user["subject"])["ceiling_budget"]}

    @app.get("/api/model-guidance")
    async def model_guidance(request: Request):
        identity(request)
        return await guidance()

    @app.get("/api/updates")
    async def updates(request: Request):
        """Whether a newer Strix Console release is out, and what each newer release brings (GitHub Releases, at most every 6 hours)."""
        identity(request)
        return await update_status()

    @app.put("/api/settings/budget")
    def save_budget(request: Request, data: BudgetSettings):
        user=identity(request,True)
        hard=float(os.environ.get("MAX_SCAN_BUDGET_USD","10"))
        if data.default_budget>data.ceiling_budget or data.ceiling_budget>hard:
            raise HTTPException(422,"Default must not exceed your ceiling, and your ceiling must not exceed the deployment limit")
        with database() as c:
            c.execute("INSERT INTO operator_budgets VALUES(?,?,?) ON CONFLICT(subject) DO UPDATE SET default_budget=excluded.default_budget,ceiling_budget=excluded.ceiling_budget",(user["subject"],data.default_budget,data.ceiling_budget))
        return budgets(user["subject"])

    @app.post("/api/settings/llm/models")
    async def discover_models(request: Request, data: ModelDiscovery):
        user = identity(request, True)
        if data.provider not in PROVIDERS:
            raise HTTPException(422, "Choose a supported provider or model gateway")
        public_catalogue = data.provider in {"openrouter", "vercel_ai_gateway"}
        key = ""
        existing = llm_connection(user["subject"], data.connection_id)
        if data.provider=="azure":raise HTTPException(422,"Enter your Azure deployment name; a public model catalog does not list private deployments")
        if data.api_key or (existing and existing["provider"] == data.provider):
            key, _ = validate_llm(LlmSettings(provider=data.provider, model="catalogue", api_key=data.api_key), existing)
        elif not public_catalogue:
            raise HTTPException(422, "Enter your API key first to load this provider's models")
        url, kind = PROVIDERS[data.provider]
        if data.provider == "openrouter":
            url = "https://openrouter.ai/api/v1/models"
        headers = {}
        if key:
            headers = {"Authorization": "Bearer " + key} if kind == "bearer" else ({"x-api-key": key, "anthropic-version": "2023-06-01"} if kind == "anthropic" else {"x-goog-api-key": key})
        try:
            async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
                response = await client.get(url, headers=headers)
            if response.status_code != 200:
                raise HTTPException(422, "Model discovery was rejected; check the provider key and permissions, or enter an exact model ID")
            body = response.json()
        except (httpx.RequestError, ValueError):
            raise HTTPException(502, "Model discovery is unavailable; you can still enter an exact model ID")
        models = []
        for item in (body.get("data", body.get("models", [])) or [])[:3000]:
            raw = item.get("id") or item.get("name", "").removeprefix("models/")
            if not isinstance(raw, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,159}", raw):
                continue
            supported = item.get("supported_parameters")
            if supported is not None and not any(x in supported for x in ["tools", "tool_choice"]):
                continue
            generation = item.get("supportedGenerationMethods")
            if generation is not None and "generateContent" not in generation:
                continue
            if data.provider == "openai" and any(x in raw.lower() for x in ["embedding", "whisper", "tts", "dall-e", "image", "moderation", "realtime", "audio", "transcribe"]):
                continue
            models.append({"id": raw, "name": str(item.get("displayName") or item.get("name") or raw)[:180]})
        return {"provider": data.provider, "models": sorted(models, key=lambda x:x["id"])[:1500], "catalogue_only": True, "message": "Available catalogue entries, not a guarantee of tool compatibility or account access. No model completion was requested."}

    @app.get("/api/settings")
    def settings(request: Request):
        user = identity(request)
        ws = current_workspace(request, user)
        connection = llm_connection(user["subject"], workspace_id=ws["id"])
        return {"workspace_name": ws["name"], "workspace": {"id": ws["id"], "name": ws["name"], "logo": logo_url(ws)}, "allowed_hosts": ws["hosts"], "llm": public_connection(connection) if connection else {"provider": "openai", "model": "", "key_configured": False}, "budget_settings": budgets(user["subject"])}

    @app.put("/api/settings/workspace")
    def save_workspace(request: Request, data: WorkspaceSettings):
        """Settings → Workspace: name and allowed hosts of the tab's current workspace."""
        user = identity(request, True)
        ws = current_workspace(request, user)
        name = validate_workspace_name(data.name)
        hosts = validate_hosts(data.allowed_hosts) if data.allowed_hosts is not None else None
        update_workspace(ws["id"], name, ws["description"], hosts)
        return {"workspace_name": name, "allowed_hosts": workspace_hosts(ws["id"])}

    def update_workspace(workspace_id, name, description, hosts):
        with database() as c:
            if c.execute("SELECT 1 FROM workspaces WHERE name=? AND id<>?", (name, workspace_id)).fetchone():
                raise HTTPException(409, "A workspace with this name already exists")
            if hosts is None:
                c.execute("UPDATE workspaces SET name=?, description=? WHERE id=?", (name, description, workspace_id))
            else:
                c.execute("UPDATE workspaces SET name=?, description=?, hosts=?::jsonb WHERE id=?", (name, description, json.dumps(hosts), workspace_id))

    @app.get("/api/workspaces")
    async def list_workspaces(request: Request):
        user = identity(request)
        current = current_workspace(request, user)["id"]
        with database() as c:
            rows = [dict(r) for r in c.execute("SELECT id, name, description, hosts, logo_updated FROM workspaces ORDER BY lower(name)")]
        return {"current": current, "workspaces": [public_workspace(r) | await workspace_counts(r["id"], user["subject"]) for r in rows]}

    @app.post("/api/workspaces")
    def create_workspace(request: Request, data: WorkspaceIn):
        identity(request, True)
        name = validate_workspace_name(data.name)
        workspace_id = secrets.token_hex(8)
        with database() as c:
            if c.execute("SELECT 1 FROM workspaces WHERE name=?", (name,)).fetchone():
                raise HTTPException(409, "A workspace with this name already exists")
            c.execute("INSERT INTO workspaces (id, name, description, hosts, created) VALUES (?,?,?,'[]'::jsonb,?)",
                      (workspace_id, name, data.description.strip(), time.time()))
        return public_workspace(workspace_row(workspace_id))

    @app.put("/api/workspaces/current")
    def choose_workspace(request: Request, data: WorkspaceChoice):
        user = identity(request, True)
        if not workspace_row(data.id):
            raise HTTPException(404, "Workspace not found")
        with database() as c:
            c.execute("INSERT INTO operator_workspace VALUES (?,?) ON CONFLICT (subject) DO UPDATE SET workspace_id=excluded.workspace_id",
                      (user["subject"], data.id))
        return {"id": data.id}

    @app.put("/api/workspaces/{workspace_id}")
    def edit_workspace(request: Request, workspace_id: str, data: WorkspaceUpdate):
        identity(request, True)
        if not workspace_row(workspace_id):
            raise HTTPException(404, "Workspace not found")
        update_workspace(workspace_id, validate_workspace_name(data.name), data.description.strip(), validate_hosts(data.allowed_hosts))
        return public_workspace(workspace_row(workspace_id))

    @app.put("/api/workspaces/{workspace_id}/logo")
    async def upload_logo(request: Request, workspace_id: str):
        """The request body is the image itself (PNG, JPEG or WebP, at most 1 MB)."""
        identity(request, True)
        if not workspace_row(workspace_id):
            raise HTTPException(404, "Workspace not found")
        if int(request.headers.get("content-length") or 0) > logos.MAX_BYTES:
            raise HTTPException(413, "Use an image of at most 1 MB")
        data = b""
        async for chunk in request.stream():
            data += chunk
            if len(data) > logos.MAX_BYTES:
                raise HTTPException(413, "Use an image of at most 1 MB")
        try:
            png = await asyncio.to_thread(logos.normalise, data)
        except logos.LogoError as exc:
            raise HTTPException(422, str(exc))
        with database() as c:
            c.execute("UPDATE workspaces SET logo=?, logo_updated=? WHERE id=?", (png, time.time(), workspace_id))
        return public_workspace(workspace_row(workspace_id))

    @app.delete("/api/workspaces/{workspace_id}/logo")
    def remove_logo(request: Request, workspace_id: str):
        identity(request, True)
        if not workspace_row(workspace_id):
            raise HTTPException(404, "Workspace not found")
        with database() as c:
            c.execute("UPDATE workspaces SET logo=NULL, logo_updated=NULL WHERE id=?", (workspace_id,))
        return public_workspace(workspace_row(workspace_id))

    @app.get("/api/workspaces/{workspace_id}/logo")
    def workspace_logo(request: Request, workspace_id: str):
        identity(request)
        if not workspace_row(workspace_id):
            raise HTTPException(404, "Workspace not found")
        with database() as c:
            row = c.execute("SELECT logo FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
        if not row or row["logo"] is None:
            raise HTTPException(404, "This workspace has no logo")
        return Response(bytes(row["logo"]), media_type="image/png", headers={
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=31536000, immutable"})  # the URL changes with every upload

    @app.delete("/api/workspaces/{workspace_id}")
    async def delete_workspace(request: Request, workspace_id: str):
        user = identity(request, True)
        if not workspace_row(workspace_id):
            raise HTTPException(404, "Workspace not found")
        if any((await workspace_counts(workspace_id, user["subject"], strict=True)).values()):
            raise HTTPException(409, "Move or delete its applications, personas and assessments first")
        with database() as c:
            if c.execute("SELECT count(*) AS n FROM workspaces").fetchone()["n"] <= 1:
                raise HTTPException(409, "Keep at least one workspace")
            c.execute("DELETE FROM operator_workspace WHERE workspace_id=?", (workspace_id,))
            c.execute("DELETE FROM mcp_calls WHERE key_id IN (SELECT id FROM mcp_keys WHERE workspace_id=?)", (workspace_id,))
            c.execute("DELETE FROM mcp_keys WHERE workspace_id=?", (workspace_id,))
            c.execute("DELETE FROM mcp_runs WHERE workspace_id=?", (workspace_id,))
            c.execute("DELETE FROM mcp_changes WHERE workspace_id=?", (workspace_id,))
            c.execute("DELETE FROM workspaces WHERE id=?", (workspace_id,))
        return {"deleted": workspace_id}

    @app.put("/api/settings/llm")
    def save_llm(request: Request, data: LlmSettings):
        """Update the named connection, or the default one (creating it if there is none)."""
        user = identity(request, True)
        return store_connection(user["subject"], data, llm_connection(user["subject"], data.connection_id))

    @app.delete("/api/settings/llm")
    def remove_llm(request: Request):
        user = identity(request, True)
        if (existing := llm_connection(user["subject"])):
            remove_connection(request, existing["id"])
        return {"key_configured": llm_connection(user["subject"]) is not None}

    @app.get("/api/settings/llm/connections")
    def list_connections(request: Request):
        user = identity(request)
        with database() as c:
            rows = c.execute("SELECT * FROM llm_profiles WHERE subject=? ORDER BY created", (user["subject"],)).fetchall()
        ws = current_workspace(request, user)["id"]
        return [public_connection(dict(r)) | {"available_here": available_in(dict(r), ws)} for r in rows]

    @app.post("/api/settings/llm/connections")
    def add_connection(request: Request, data: LlmSettings):
        user = identity(request, True)
        if not data.api_key:
            raise HTTPException(422, "Enter the API key for the new connection")
        with database() as c:
            if c.execute("SELECT count(*) AS n FROM llm_profiles WHERE subject=?", (user["subject"],)).fetchone()["n"] >= 20:
                raise HTTPException(422, "Up to 20 model connections can be saved")
        return store_connection(user["subject"], data, None)

    @app.put("/api/settings/llm/connections/{connection_id}")
    def update_connection(request: Request, connection_id: str, data: LlmSettings):
        user = identity(request, True)
        return store_connection(user["subject"], data, llm_connection(user["subject"], connection_id))

    @app.post("/api/settings/llm/connections/{connection_id}/default")
    def make_default(request: Request, connection_id: str):
        user = identity(request, True)
        llm_connection(user["subject"], connection_id)
        with database() as c:
            c.execute("UPDATE llm_profiles SET is_default=FALSE WHERE subject=? AND is_default", (user["subject"],))
            c.execute("UPDATE llm_profiles SET is_default=TRUE WHERE subject=? AND id=?", (user["subject"], connection_id))
        return public_connection(llm_connection(user["subject"], connection_id))

    @app.delete("/api/settings/llm/connections/{connection_id}")
    def remove_connection(request: Request, connection_id: str):
        user = identity(request, True)
        gone = llm_connection(user["subject"], connection_id)
        with database() as c:
            c.execute("DELETE FROM llm_profiles WHERE subject=? AND id=?", (user["subject"], connection_id))
            if gone["is_default"]:
                c.execute("UPDATE llm_profiles SET is_default=TRUE WHERE id=(SELECT id FROM llm_profiles WHERE subject=? ORDER BY created LIMIT 1)", (user["subject"],))
            if c.execute("SELECT 1 FROM llm_profiles WHERE subject=?", (user["subject"],)).fetchone() is None:
                # last one gone: clear the legacy copy too so it is not migrated back on a fresh database
                c.execute("DELETE FROM llm_connections WHERE subject=?", (user["subject"],))
                c.execute("DELETE FROM llm_connection_options WHERE subject=?", (user["subject"],))
        return {"removed": True}

    @app.post("/api/settings/llm/preflight")
    async def preflight(request: Request, data: LlmSettings):
        user = identity(request, True)
        existing = llm_connection(user["subject"], data.connection_id)
        key, model = validate_llm(data, existing)
        return await check_model(data.provider, model, key, connection_options(data, existing))

    @app.post("/api/settings/llm/verify")
    async def verify_llm(request: Request, data: LlmSettings):
        user = identity(request, True)
        key, model = validate_llm(data, llm_connection(user["subject"], data.connection_id))
        if data.provider=="azure":raise HTTPException(422,"Use the model and billing test for private Azure deployments")
        url, kind = PROVIDERS[data.provider]
        headers = {"Authorization": "Bearer " + key} if kind == "bearer" else ({"x-api-key": key, "anthropic-version": "2023-06-01"} if kind == "anthropic" else {"x-goog-api-key": key})
        try:
            async with httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=False) as client:
                response = await client.get(url, headers=headers)
        except httpx.RequestError:
            raise HTTPException(502, "Provider connection could not be checked; try again later")
        if response.status_code != 200:
            raise HTTPException(422, "Provider rejected the credentials or the credential check; check the key and its permissions")
        return {"ok": True, "message": "Credentials accepted. No model completion was requested. A real assessment is still needed to verify model compatibility."}

    @app.get("/github/connect")
    async def github_connect(request: Request):
        identity(request)
        if not github_ready:
            raise HTTPException(409, "Configure a read-only GitHub App OAuth client first")
        return await oauth.github.authorize_redirect(request, base + "/github/callback")

    @app.get("/github/callback")
    async def github_callback(request: Request):
        user = identity(request)
        if not github_ready:
            raise HTTPException(409, "GitHub connection is not configured")
        try:
            token = await oauth.github.authorize_access_token(request)
        except OAuthError:
            raise HTTPException(401, "GitHub connection verification failed")
        await github_get("/user", token["access_token"])
        # GitHub App user access tokens expire; request reconnection rather than retain refresh tokens.
        expires = min(float(token.get("expires_at", time.time() + 3600)), time.time() + 3600)
        encrypted = seal.encrypt(token["access_token"].encode()).decode()
        with database() as c:
            c.execute("DELETE FROM github_connections WHERE subject=?", (user["subject"],))
            c.execute("INSERT INTO github_connections VALUES (?,?,?)", (user["subject"], encrypted, expires))
        return RedirectResponse("/", status_code=303)

    @app.get("/api/github/repositories")
    async def repositories(request: Request):
        user = identity(request)
        token = github_token(user["subject"])
        installations = await github_get("/user/installations?per_page=100", token)
        result = []
        for install in installations.get("installations", []):
            if os.environ.get("GITHUB_APP_ID") and str(install.get("app_id")) != os.environ["GITHUB_APP_ID"]:
                continue
            permissions = install.get("permissions", {})
            if permissions.get("contents") != "read" or any(x == "write" for x in permissions.values()):
                continue
            repos = await github_get(f"/user/installations/{int(install['id'])}/repositories?per_page=100", token)
            result.extend({"id": x["id"], "name": x["full_name"], "url": "https://github.com/" + x["full_name"], "private": x["private"], "size_kb": x.get("size", 0)}
                          for x in repos.get("repositories", []))
        return result

    @app.post("/logout")
    def logout(request: Request):
        identity(request, True)
        with database() as c:
            c.execute("DELETE FROM sessions WHERE sid=?", (request.session.get("sid"),))
            c.execute("DELETE FROM session_deadlines WHERE sid=?", (request.session.get("sid"),))
        request.session.clear()
        return {"ok": True}

    @app.get("/api/jobs")
    async def jobs(request: Request, archived: bool = False):
        user = identity(request)
        ws = current_workspace(request, user)
        items = (await worker("GET", "/jobs?archived=" + str(archived).lower(), user["subject"], workspace=ws["id"])).json()
        links = environment_links([j["id"] for j in items])
        people = job_persona_list([j["id"] for j in items])
        how = trigger_links([j["id"] for j in items])
        return [shared_job(j) | {"environment": links.get(j["id"]), "personas": people.get(j["id"], []),
                                 "trigger": how.get(j["id"]) or {"kind": "manual"}} for j in items]

    def shared_job(item):
        """Names instead of subjects: who started and stopped it, and which workspace it belongs to."""
        if not isinstance(item, dict) or "id" not in item:
            return item
        ws = workspace_row(item.get("workspace_id") or "default")
        return item | {"started_by": operator_name(item["started_by"]) if item.get("started_by") else None,
                       "stopped_by": operator_name(item["stopped_by"]) if item.get("stopped_by") else None,
                       "workspace": {"id": ws["id"], "name": ws["name"], "logo": logo_url(ws)} if ws else None}

    def job_persona_list(job_ids):
        """job id -> [{name, role, avatar}] of the personas it ran with (a deleted persona keeps its name, loses its colour)."""
        if not job_ids:
            return {}
        with database() as c:
            rows = c.execute("SELECT j.job_id, j.name, p.role, p.avatar FROM job_personas j LEFT JOIN personas p ON p.id=j.persona_id "
                             "WHERE j.job_id = ANY(?) ORDER BY j.name", (list(job_ids),)).fetchall()
        out = {}
        for r in rows:
            out.setdefault(r["job_id"], []).append({"name": r["name"], "role": r["role"] or "", "avatar": r["avatar"] or "slate"})
        return out

    def environment_links(job_ids):
        """job id -> {id, name, application_id, application} for runs started from a saved environment."""
        if not job_ids:
            return {}
        with database() as c:
            rows = c.execute("SELECT j.job_id, j.plan_name, e.id, e.name, a.id AS application_id, a.name AS application FROM job_environments j "
                             "JOIN environments e ON e.id=j.environment_id JOIN applications a ON a.id=e.application_id "
                             "WHERE j.job_id = ANY(?)", (list(job_ids),)).fetchall()
        return {r["job_id"]: {"id": r["id"], "name": r["name"], "application_id": r["application_id"], "application": r["application"],
                              "plan": r["plan_name"]} for r in rows}

    def trigger_links(job_ids):
        """job id -> how the run started: by hand, by a schedule's timer or from CI, and whose run it is."""
        if not job_ids:
            return {}
        with database() as c:
            rows = c.execute("SELECT j.job_id, j.trigger, j.schedule_id, s.name AS schedule_name, p.display_name FROM job_environments j "
                             "LEFT JOIN schedules s ON s.id=j.schedule_id LEFT JOIN operator_profiles p ON p.subject=j.started_by "
                             "WHERE j.job_id = ANY(?)", (list(job_ids),)).fetchall()
        return {r["job_id"]: {"kind": r["trigger"] or "manual", "schedule_id": r["schedule_id"], "schedule_name": r["schedule_name"],
                              "runs_as": r["display_name"]} for r in rows}

    def new_since(job_id):
        """What a scheduled or CI run found that the same schedule's previous run did not."""
        with database() as c:
            me = c.execute("SELECT schedule_id, created FROM job_environments WHERE job_id=?", (job_id,)).fetchone()
            if not me or not me["schedule_id"]:
                return None
            prev = c.execute("SELECT job_id FROM job_environments WHERE schedule_id=? AND created<? AND job_id<>? ORDER BY created DESC LIMIT 1",
                             (me["schedule_id"], me["created"], job_id)).fetchone()
            ids = schedules.new_since_previous(c, job_id, prev["job_id"] if prev else None)
        return {"count": len(ids), "finding_ids": ids, "previous_job": prev["job_id"] if prev else None}

    # --- Applications and environments (shared by everyone in the workspace) ---
    def check_environment(user, data, workspace_id):
        """An environment's targets: valid URLs inside its workspace's scope."""
        hosts = workspace_hosts(workspace_id)
        try:
            scan = ScanInput(targets=data.targets, authorized=True, **RunConfig().model_dump(exclude={"llm_connection_id", "repository"}))
        except ValueError as exc:
            raise HTTPException(422, "Check the targets: " + str(exc).splitlines()[-1][:200])
        for target in scan.targets:
            if urlsplit(target).hostname.lower() not in hosts:
                raise HTTPException(422, f"{urlsplit(target).hostname} is outside the workspace scope; add it in Settings → Installation first")
        return scan.targets

    def check_plan(cfg):
        """A plan's limits against the installation's; the runner's own budget ceiling is checked when it runs."""
        ceiling = float(os.environ.get("MAX_SCAN_BUDGET_USD", "1"))
        if cfg.budget_usd > ceiling + 1e-9:
            raise HTTPException(422, f"The most one assessment may spend is ${ceiling:.2f}")
        if cfg.timeout_minutes > max_scan_minutes():
            raise HTTPException(422, f"The time limit can be at most {max_scan_minutes()} minutes")
        if cfg.max_turns > max_agent_turns():
            raise HTTPException(422, f"Steps per agent can be at most {max_agent_turns()}")

    def environment_row(r, runs, plans, people):
        last = r.get("last_run")
        if last:
            last = {"plan_id": last.get("plan_id"), "plan": plans.get(last.get("plan_id")), "targets": last.get("targets") or [],
                    "persona_ids": last.get("persona_ids") or []}
        return {"id": r["id"], "application_id": r["application_id"], "name": r["name"], "targets": r["targets"], "last_run": last,
                "personas": people.get(r["id"], []), "runs": runs.get(r["id"], []), "updated": r["updated"]}

    def table_exists(c, name):
        return c.execute("SELECT to_regclass(?) AS t", (name,)).fetchone()["t"] is not None

    @app.get("/api/applications")
    def applications(request: Request):
        ws = current_workspace(request, identity(request))
        with database() as c:
            apps = [dict(r) for r in c.execute("SELECT id, name, description, updated, workspace_id FROM applications WHERE workspace_id=? ORDER BY lower(name)", (ws["id"],))]
            envs = [dict(r) for r in c.execute("SELECT e.* FROM environments e JOIN applications a ON a.id=e.application_id "
                                               "WHERE a.workspace_id=? ORDER BY e.created", (ws["id"],))]
            runs = {}
            for r in c.execute("SELECT environment_id, job_id FROM job_environments ORDER BY created DESC"):
                if len(runs.setdefault(r["environment_id"], [])) < 20:
                    runs[r["environment_id"]].append(r["job_id"])
            plans = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM assessment_plans WHERE workspace_id=?", (ws["id"],))}
            people = {}
            for r in c.execute("SELECT id, environment_id FROM personas WHERE workspace_id=? AND environment_id IS NOT NULL ORDER BY name", (ws["id"],)):
                people.setdefault(r["environment_id"], []).append(r["id"])
        return [a | {"environments": [environment_row(e, runs, plans, people) for e in envs if e["application_id"] == a["id"]]} for a in apps]

    def saved_name(data):
        name = data.name.strip()
        if not name:
            raise HTTPException(422, "Enter a name")
        return name

    # put_*: create, or change with an id. The UI's routes and Claude's tools (MCP) both save through these.
    def put_application(c, subject, workspace_id, data, application_id=None):
        now, name, description = time.time(), saved_name(data), data.description.strip()
        if not application_id and c.execute("SELECT count(*) AS n FROM applications WHERE workspace_id=?", (workspace_id,)).fetchone()["n"] >= 50:
            raise HTTPException(409, "A workspace holds up to 50 applications")
        if c.execute("SELECT 1 FROM applications WHERE workspace_id=? AND lower(name)=lower(?) AND id<>?", (workspace_id, name, application_id or "")).fetchone():
            raise HTTPException(409, "An application with this name already exists")
        if application_id:
            c.execute("UPDATE applications SET name=?, description=?, updated=? WHERE id=?", (name, description, now, application_id))
        else:
            application_id = uuid.uuid4().hex
            c.execute("INSERT INTO applications (id, name, description, created_by, created, updated, workspace_id) VALUES (?,?,?,?,?,?,?)",
                      (application_id, name, description, subject, now, now, workspace_id))
        return {"id": application_id, "name": name, "description": description}

    @app.post("/api/applications")
    def create_application(request: Request, data: ApplicationIn):
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            return put_application(c, user["subject"], ws["id"], data) | {"workspace_id": ws["id"], "environments": []}

    @app.put("/api/applications/{application_id}")
    def update_application(request: Request, application_id: str, data: ApplicationIn):
        user = identity(request, True)
        with database() as c:
            return put_application(c, user["subject"], application_workspace(c, application_id), data, application_id)

    @app.delete("/api/applications/{application_id}")
    def delete_application(request: Request, application_id: str):
        identity(request, True)
        with database() as c:
            if c.execute("SELECT 1 FROM schedules s JOIN environments e ON e.id=s.environment_id WHERE e.application_id=? LIMIT 1",
                         (application_id,)).fetchone():
                raise HTTPException(409, "Delete its schedules first")
            if not c.execute("DELETE FROM applications WHERE id=? RETURNING id", (application_id,)).fetchone():
                raise HTTPException(404, "Application not found")
        return {"deleted": application_id}

    def application_workspace(c, application_id):
        row = c.execute("SELECT workspace_id FROM applications WHERE id=?", (application_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Application not found")
        return row["workspace_id"]

    def environment_workspace(environment_id):
        with database() as c:
            row = c.execute("SELECT a.workspace_id FROM environments e JOIN applications a ON a.id=e.application_id WHERE e.id=?", (environment_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Environment not found")
        return row["workspace_id"]


    def put_environment(c, application_id, data, targets, environment_id=None):
        now, name = time.time(), saved_name(data)
        if not environment_id and c.execute("SELECT count(*) AS n FROM environments WHERE application_id=?", (application_id,)).fetchone()["n"] >= 10:
            raise HTTPException(409, "An application holds up to 10 environments")
        if c.execute("SELECT 1 FROM environments WHERE application_id=? AND lower(name)=lower(?) AND id<>?", (application_id, name, environment_id or "")).fetchone():
            raise HTTPException(409, "This application already has an environment with that name")
        if environment_id:
            c.execute("UPDATE environments SET name=?, targets=?::jsonb, updated=? WHERE id=?", (name, json.dumps(targets), now, environment_id))
        else:
            environment_id = uuid.uuid4().hex
            c.execute("INSERT INTO environments (id, application_id, name, targets, created, updated) VALUES (?,?,?,?::jsonb,?,?)",
                      (environment_id, application_id, name, json.dumps(targets), now, now))
            c.execute("UPDATE applications SET updated=? WHERE id=?", (now, application_id))
        return {"id": environment_id, "application_id": application_id, "name": name, "targets": targets}

    @app.post("/api/applications/{application_id}/environments")
    def create_environment(request: Request, application_id: str, data: EnvironmentIn):
        user = identity(request, True)
        with database() as c:
            workspace = application_workspace(c, application_id)
        targets = check_environment(user, data, workspace)
        with database() as c:
            return put_environment(c, application_id, data, targets) | {"last_run": None, "personas": [], "runs": []}

    @app.put("/api/environments/{environment_id}")
    def update_environment(request: Request, environment_id: str, data: EnvironmentIn):
        user = identity(request, True)
        targets = check_environment(user, data, environment_workspace(environment_id))
        with database() as c:
            return put_environment(c, environment_of(c, environment_id)["application_id"], data, targets, environment_id)

    @app.delete("/api/environments/{environment_id}")
    def delete_environment(request: Request, environment_id: str):
        identity(request, True)
        with database() as c:
            if c.execute("SELECT 1 FROM schedules WHERE environment_id=? LIMIT 1", (environment_id,)).fetchone():
                raise HTTPException(409, "Delete its schedules first")
            if not c.execute("DELETE FROM environments WHERE id=? RETURNING id", (environment_id,)).fetchone():
                raise HTTPException(404, "Environment not found")
        return {"deleted": environment_id}

    # --- Assessment plans: how to test, reusable across the workspace's environments ---
    def public_plan(r):
        return {"id": r["id"], "name": r["name"], "run_config": r["config"], "updated": r["updated"]}

    @app.get("/api/plans")
    def list_plans(request: Request):
        ws = current_workspace(request, identity(request))
        with database() as c:
            return [public_plan(r) for r in c.execute("SELECT * FROM assessment_plans WHERE workspace_id=? ORDER BY lower(name)", (ws["id"],))]

    def put_plan(c, by, workspace_id, data, plan_id=None):
        """`by`: the operator's subject, or "Claude (key of ...)" for a change over MCP."""
        now, name, config = time.time(), saved_name(data), json.dumps(data.run_config.model_dump())
        if not plan_id and c.execute("SELECT count(*) AS n FROM assessment_plans WHERE workspace_id=?", (workspace_id,)).fetchone()["n"] >= 50:
            raise HTTPException(409, "A workspace holds up to 50 assessment plans")
        if c.execute("SELECT 1 FROM assessment_plans WHERE workspace_id=? AND lower(name)=lower(?) AND id<>?", (workspace_id, name, plan_id or "")).fetchone():
            raise HTTPException(409, "An assessment plan with this name already exists")
        if plan_id:
            return c.execute("UPDATE assessment_plans SET name=?, config=?::jsonb, updated=?, updated_by=? WHERE id=? RETURNING *",
                             (name, config, now, by, plan_id)).fetchone()
        return c.execute("INSERT INTO assessment_plans (id, workspace_id, name, config, created_by, created, updated) VALUES (?,?,?,?::jsonb,?,?,?) RETURNING *",
                         (uuid.uuid4().hex, workspace_id, name, config, by, now, now)).fetchone()

    @app.post("/api/plans")
    def create_plan(request: Request, data: PlanIn):
        user = identity(request, True)
        ws = current_workspace(request, user)
        check_plan(data.run_config)
        with database() as c:
            return public_plan(put_plan(c, user["subject"], ws["id"], data))

    @app.put("/api/plans/{plan_id}")
    def update_plan(request: Request, plan_id: str, data: PlanIn):
        user = identity(request, True)
        check_plan(data.run_config)
        with database() as c:
            old = c.execute("SELECT workspace_id FROM assessment_plans WHERE id=? FOR UPDATE", (plan_id,)).fetchone()
            if not old:
                raise HTTPException(404, "Assessment plan not found")
            c.execute("UPDATE schedules SET plan_edit_key=NULL WHERE plan_id=?", (plan_id,))  # now a person's edit waits for review too
            return public_plan(put_plan(c, user["subject"], old["workspace_id"], data, plan_id))

    @app.delete("/api/plans/{plan_id}")
    def delete_plan(request: Request, plan_id: str):
        identity(request, True)
        with database() as c:
            if not c.execute("DELETE FROM assessment_plans WHERE id=? RETURNING id", (plan_id,)).fetchone():
                raise HTTPException(404, "Assessment plan not found")
        return {"deleted": plan_id}

    # --- Schedules: an environment's plan run daily, weekly or from CI, as the operator who set it up ---
    SCHEDULE_NO_REPOSITORY = "Schedules can't use repository plans yet: GitHub sign-ins expire after a few hours"
    SCHEDULE_LIMIT = 20

    def owner_user(subject):
        with database() as c:
            row = c.execute("SELECT display_name FROM operator_profiles WHERE subject=?", (subject,)).fetchone()
        return {"subject": subject, "name": row["display_name"] if row else "an operator"}

    def schedule_event(c, schedule_id, actor, kind, detail=None, job_id=None):
        c.execute("INSERT INTO schedule_events (schedule_id, job_id, at, actor, kind, detail) VALUES (?,?,?,?,?,?)",
                  (schedule_id, job_id, time.time(), actor, kind, detail))

    def public_schedule(r, viewer):
        with database() as c:
            owner = c.execute("SELECT display_name FROM operator_profiles WHERE subject=?", (r["owner"],)).fetchone()
            plan = c.execute("SELECT name FROM assessment_plans WHERE id=?", (r["plan_id"],)).fetchone()
            key = c.execute("SELECT name FROM mcp_keys WHERE id=?", (r["mcp_key_id"],)).fetchone() if r["mcp_key_id"] else None
        item = {k: r[k] for k in ("id", "workspace_id", "environment_id", "plan_id", "name", "targets", "persona_ids", "cadence", "days",
                                  "time_of_day", "timezone", "enabled", "owner", "token_hint", "next_run", "last_job", "last_status",
                                  "created", "updated")}
        return item | {"has_token": bool(r["token_hash"]), "owner_name": owner["display_name"] if owner else "an operator",
                       "can_edit": viewer == r["owner"], "claude_key": key["name"] if key else None, "plan_name": plan["name"] if plan else None,
                       "last_run": {"id": r["last_job"], "new": (new_since(r["last_job"]) or {}).get("count")} if r["last_job"] else None}

    def schedule_environment(request, user, environment_id):
        """The environment, if it belongs to the tab's workspace."""
        ws = current_workspace(request, user)
        with database() as c:
            env = environment_of(c, environment_id)
        if env["workspace_id"] != ws["id"]:
            raise HTTPException(404, "Environment not found")
        return env

    def check_schedule(c, env, data, schedule_id=None):
        """Every rule a schedule must meet before it is saved; returns the plan row."""
        name = data.name.strip()
        if not name:
            raise HTTPException(422, "Name the schedule")
        try:
            schedules.validate_rule(data.cadence, data.days, data.time_of_day, data.timezone)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        plan = c.execute("SELECT * FROM assessment_plans WHERE id=?", (data.plan_id,)).fetchone()
        if not plan or plan["workspace_id"] != env["workspace_id"]:
            raise HTTPException(404, "Assessment plan not found")
        if (plan["config"] or {}).get("repository"):
            raise HTTPException(422, SCHEDULE_NO_REPOSITORY)
        if set(data.targets) - set(env["targets"]):
            raise HTTPException(422, "Only this environment's targets can be tested in this run")
        own = {r["id"] for r in c.execute("SELECT id FROM personas WHERE environment_id=?", (env["id"],))}
        if set(data.persona_ids) - own:
            raise HTTPException(422, "Personas must belong to this environment")
        if c.execute("SELECT 1 FROM schedules WHERE workspace_id=? AND lower(name)=lower(?) AND id<>?",
                     (env["workspace_id"], name, schedule_id or "")).fetchone():
            raise HTTPException(422, "A schedule with this name already exists")
        if not schedule_id and c.execute("SELECT count(*) AS n FROM schedules WHERE workspace_id=?", (env["workspace_id"],)).fetchone()["n"] >= SCHEDULE_LIMIT:
            raise HTTPException(422, f"A workspace can have at most {SCHEDULE_LIMIT} schedules")
        return plan

    def own_schedule(c, schedule_id, user, *, owner_only):
        row = c.execute("SELECT * FROM schedules WHERE id=?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Schedule not found")
        if owner_only and row["owner"] != user["subject"]:
            raise HTTPException(403, f"Only {owner_user(row['owner'])['name']} can change this schedule")
        return row

    def local_time(row, at, fmt):
        try:
            zone = schedules.ZoneInfo(row["timezone"])
        except Exception:
            zone = schedules.ZoneInfo("UTC")
        return datetime.fromtimestamp(at, zone).strftime(fmt).lstrip("0")

    def pause_schedule(row, reason, actor="scheduler", off_by="other"):
        with database() as c:
            c.execute("UPDATE schedules SET enabled=FALSE, next_run=NULL, last_status=?, updated=?, off_by=? WHERE id=?", (reason, time.time(), off_by, row["id"]))
            schedule_event(c, row["id"], actor, "paused", reason)
            if c.execute("SELECT 1 FROM integrations WHERE workspace_id=? AND kind='slack' AND enabled AND sealed IS NOT NULL", (row["workspace_id"],)).fetchone():
                enqueue(c, row["workspace_id"], "slack", "schedule_paused", {"name": row["name"], "reason": reason, "link": f"{base}/app/applications"})

    def plan_editor(plan):
        return plan["updater"] or (plan["updated_by"] if tracked.set_by_ai(plan["updated_by"]) else "someone")

    async def fire_schedule(row, *, trigger, now):
        """Start one run of a schedule as its owner. Outcomes: started (with job_id), skipped (the previous run is still
        going), paused (a lasting reason the owner must fix: the schedule turns off and says why) or retry (passing trouble)."""
        owner = owner_user(row["owner"])
        with database() as c:
            seen = c.execute("SELECT last_sign_in FROM operator_profiles WHERE subject=?", (row["owner"],)).fetchone()
            plan = c.execute("SELECT p.*, o.display_name AS updater FROM assessment_plans p LEFT JOIN operator_profiles o ON o.subject=p.updated_by "
                             "WHERE p.id=?", (row["plan_id"],)).fetchone()
        last_seen = seen["last_sign_in"] if seen else None
        if (last_seen or row["created"]) < now - 30 * 86400:
            reason = (f"Paused: {owner['name']} hasn't signed in since {local_time(row, last_seen, '%d %b')}" if last_seen
                      else f"Paused: {owner['name']} hasn't signed in for 30 days")
            pause_schedule(row, reason)
            return {"schedule_id": row["id"], "outcome": "paused", "detail": reason}
        if not plan:
            pause_schedule(row, "Plan deleted")
            return {"schedule_id": row["id"], "outcome": "paused", "detail": "Plan deleted"}
        if plan["updated"] > row["plan_seen"] + 1e-6:
            reason = f"Plan changed by {plan_editor(plan)} on {local_time(row, plan['updated'], '%d %b')}: review"
            pause_schedule(row, reason, off_by="plan")
            return {"schedule_id": row["id"], "outcome": "paused", "detail": reason}
        if row["last_job"]:
            try:
                previous = (await worker("GET", "/jobs/" + row["last_job"], row["owner"])).json()
            except HTTPException:
                previous = {}
            if previous.get("status") in ("queued", "running"):
                reason = f"Skipped: the previous run was still going ({local_time(row, now, '%H:%M')})"
                with database() as c:
                    c.execute("UPDATE schedules SET last_status=? WHERE id=?", (reason, row["id"]))
                    schedule_event(c, row["id"], "scheduler", "skipped", reason, row["last_job"])
                return {"schedule_id": row["id"], "outcome": "skipped", "detail": reason, "job_id": row["last_job"]}
        if row["mcp_key_id"]:
            await settle_mcp(row["mcp_key_id"])
        try:
            result = await run_environment_core(owner, row["environment_id"],
                                                RunIn(plan_id=row["plan_id"], targets=list(row["targets"]), persona_ids=list(row["persona_ids"])),
                                                trigger=trigger, schedule_id=row["id"], key_id=row["mcp_key_id"])
        except mcp_spend.OverLimit as exc:  # it stays on and tries again at its next time
            reason = f"Skipped on {local_time(row, now, '%d %b')}, Claude's weekly limit: {exc}"
            with database() as c:
                c.execute("UPDATE schedules SET last_status=? WHERE id=? AND enabled", (reason, row["id"]))
                schedule_event(c, row["id"], "scheduler", "skipped", reason)
                if integration(c, row["workspace_id"], "slack"):
                    enqueue(c, row["workspace_id"], "slack", "schedule_skipped", {"name": row["name"], "reason": f"Claude's weekly limit: {exc}", "link": f"{base}/app/applications"})
            return {"schedule_id": row["id"], "outcome": "skipped", "detail": reason}
        except HTTPException as exc:
            if exc.status_code in (403, 404, 409, 422):
                pause_schedule(row, str(exc.detail)[:300])
                return {"schedule_id": row["id"], "outcome": "paused", "detail": str(exc.detail)[:300]}
            failure = exc
        except Exception as exc:  # never let one schedule stop the others; the cause is logged, not shown
            logging.getLogger("strix.schedules").exception("Schedule %s could not start", row["id"])
            failure = exc
        else:
            with database() as c:
                c.execute("UPDATE schedules SET last_job=?, last_status=NULL WHERE id=?", (result["id"], row["id"]))
                schedule_event(c, row["id"], "scheduler" if trigger == "schedule" else "ci", "started", trigger, result["id"])
            return {"schedule_id": row["id"], "outcome": "started", "detail": "", "job_id": result["id"]}
        why = f" ({WORKER_OLD})" if getattr(failure, "detail", None) == WORKER_OLD else ""
        reason = f"Couldn't start at {local_time(row, now, '%H:%M')}: will try at the next slot{why}"
        with database() as c:
            c.execute("UPDATE schedules SET last_status=? WHERE id=?", (reason, row["id"]))
        return {"schedule_id": row["id"], "outcome": "retry", "detail": reason, "status": getattr(failure, "status_code", 503)}

    async def run_due_schedules(now=None):
        now = time.time() if now is None else now
        with database() as c:
            due = c.execute("SELECT * FROM schedules WHERE enabled AND next_run IS NOT NULL AND next_run<=? ORDER BY next_run", (now,)).fetchall()
        out = []
        for row in due:
            following = schedules.next_slot(row["cadence"], row["days"], row["time_of_day"], row["timezone"], now)
            with database() as c:  # claim it: only the copy that moves next_run starts it
                claimed = c.execute("UPDATE schedules SET next_run=? WHERE id=? AND enabled AND next_run=? RETURNING *",
                                    (following, row["id"], row["next_run"])).fetchone()
            if claimed:
                out.append(await fire_schedule(dict(claimed), trigger="schedule", now=now))
        return out

    app.state.run_due_schedules = run_due_schedules

    @app.get("/api/environments/{environment_id}/schedules")
    def list_schedules(request: Request, environment_id: str):
        user = identity(request)
        schedule_environment(request, user, environment_id)
        with database() as c:
            rows = c.execute("SELECT * FROM schedules WHERE environment_id=? ORDER BY lower(name)", (environment_id,)).fetchall()
        return [public_schedule(r, user["subject"]) for r in rows]

    def put_schedule(c, subject, env, data, old=None, key_id=None):
        """Create or change a schedule. `key_id`: Claude's key it is under; a person's save (None) takes it away from a key."""
        plan = check_schedule(c, env, data, old["id"] if old else None)
        now, rule = time.time(), (data.cadence, data.days, data.time_of_day, data.timezone)
        values = (plan["id"], data.name.strip(), json.dumps(list(dict.fromkeys(data.targets))), json.dumps(list(dict.fromkeys(data.persona_ids))),
                  data.cadence, json.dumps(sorted(set(data.days))), data.time_of_day, data.timezone, schedules.next_slot(*rule, now), plan["updated"], now, key_id)
        if old:
            return c.execute("UPDATE schedules SET plan_id=?, name=?, targets=?::jsonb, persona_ids=?::jsonb, cadence=?, days=?::jsonb, time_of_day=?, timezone=?, "
                             "next_run=CASE WHEN enabled THEN ? ELSE NULL END, plan_seen=?, updated=?, mcp_key_id=?, plan_edit_key=NULL WHERE id=? RETURNING *",
                             (*values, old["id"])).fetchone()
        return c.execute("INSERT INTO schedules (plan_id, name, targets, persona_ids, cadence, days, time_of_day, timezone, next_run, plan_seen, updated, mcp_key_id, "
                         "id, workspace_id, environment_id, enabled, owner, created) VALUES (?,?,?::jsonb,?::jsonb,?,?::jsonb,?,?,?,?,?,?,?,?,?,TRUE,?,?) RETURNING *",
                         (*values, uuid.uuid4().hex, env["workspace_id"], env["id"], subject, now)).fetchone()

    def turn_on(c, row, plan, key_id=None):
        """Turn a schedule on, accepting the plan as it is now."""
        now = time.time()
        return c.execute("UPDATE schedules SET enabled=TRUE, last_status=NULL, plan_seen=?, next_run=?, updated=?, mcp_key_id=?, plan_edit_key=NULL, off_by=NULL WHERE id=? RETURNING *",
                         (plan["updated"], schedules.next_slot(row["cadence"], row["days"], row["time_of_day"], row["timezone"], now), now, key_id, row["id"])).fetchone()

    @app.post("/api/environments/{environment_id}/schedules", status_code=201)
    def create_schedule(request: Request, environment_id: str, data: ScheduleIn):
        user = identity(request, True)
        env = schedule_environment(request, user, environment_id)
        with database() as c:
            row = put_schedule(c, user["subject"], env, data)
            schedule_event(c, row["id"], user["subject"], "edited", "created")
        return public_schedule(row, user["subject"])

    @app.put("/api/schedules/{schedule_id}")
    def update_schedule(request: Request, schedule_id: str, data: ScheduleIn):
        user = identity(request, True)
        with database() as c:
            old = own_schedule(c, schedule_id, user, owner_only=True)
            row = put_schedule(c, user["subject"], environment_of(c, old["environment_id"]), data, old)
            schedule_event(c, schedule_id, user["subject"], "edited")
        return public_schedule(row, user["subject"])

    @app.post("/api/schedules/{schedule_id}/off")
    def schedule_off(request: Request, schedule_id: str):
        """Anyone in the workspace can turn a schedule off; only its owner can turn it back on."""
        user = identity(request, True)
        with database() as c:
            own_schedule(c, schedule_id, user, owner_only=False)
            name = owner_user(user["subject"])["name"]
            row = c.execute("UPDATE schedules SET enabled=FALSE, next_run=NULL, last_status=?, updated=?, off_by='person' WHERE id=? RETURNING *",
                            (f"Turned off by {name} on {time.strftime('%d %b', time.gmtime())}", time.time(), schedule_id)).fetchone()
            schedule_event(c, schedule_id, user["subject"], "turned_off")
        return public_schedule(row, user["subject"])

    @app.post("/api/schedules/{schedule_id}/resume")
    def schedule_resume(request: Request, schedule_id: str):
        """The owner turns it on again, accepting the plan as it is now."""
        user = identity(request, True)
        with database() as c:
            old = own_schedule(c, schedule_id, user, owner_only=True)
            plan = c.execute("SELECT * FROM assessment_plans WHERE id=?", (old["plan_id"],)).fetchone()
            if not plan:
                raise HTTPException(422, "The plan was deleted: pick another plan for this schedule")
            row = turn_on(c, old, plan)
            schedule_event(c, schedule_id, user["subject"], "resumed")
        return public_schedule(row, user["subject"])

    @app.post("/api/schedules/{schedule_id}/token")
    def schedule_token(request: Request, schedule_id: str):
        """A new CI token for this schedule, shown once; any earlier token stops working."""
        user = identity(request, True)
        token, digest, hint = schedules.new_token()
        with database() as c:
            own_schedule(c, schedule_id, user, owner_only=True)
            c.execute("UPDATE schedules SET token_hash=?, token_hint=?, updated=?, mcp_key_id=NULL WHERE id=?", (digest, hint, time.time(), schedule_id))
            schedule_event(c, schedule_id, user["subject"], "token_created", "ends in " + hint)
        return {"token": token, "hint": hint,
                "snippet": f'curl -fsS -X POST "{base}/api/trigger/{schedule_id}" -H "Authorization: Bearer $STRIX_TRIGGER_TOKEN"'}

    @app.delete("/api/schedules/{schedule_id}/token")
    def revoke_schedule_token(request: Request, schedule_id: str):
        user = identity(request, True)
        with database() as c:
            own_schedule(c, schedule_id, user, owner_only=True)
            c.execute("UPDATE schedules SET token_hash=NULL, token_hint=NULL, updated=? WHERE id=?", (time.time(), schedule_id))
            schedule_event(c, schedule_id, user["subject"], "token_revoked")
        return {"revoked": schedule_id}

    def trigger_schedule_row(request, schedule_id):
        """The schedule a CI token belongs to. Any failure is the same 401, so a caller learns nothing about other schedules."""
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        row = None
        if token and re.fullmatch(r"[a-f0-9]{32}", schedule_id or ""):
            with database() as c:
                row = c.execute("SELECT * FROM schedules WHERE id=?", (schedule_id,)).fetchone()
        if not row or not schedules.token_matches(token, row["token_hash"]):
            raise HTTPException(401, "Invalid trigger token")
        return dict(row)

    @app.post("/api/trigger/{schedule_id}", status_code=202)
    async def trigger_schedule(request: Request, schedule_id: str):
        """Start the schedule's assessment from CI, as the schedule's owner. Token only: no session, no CSRF."""
        row = trigger_schedule_row(request, schedule_id)
        now = time.time()
        with database() as c:
            if c.execute("SELECT count(*) AS n FROM schedule_triggers WHERE schedule_id=? AND at>?", (schedule_id, now - 3600)).fetchone()["n"] >= 10:
                raise HTTPException(429, "Too many triggers: at most 10 an hour")
            c.execute("INSERT INTO schedule_triggers VALUES (?,?)", (schedule_id, now))
        if not row["enabled"]:
            raise HTTPException(409, "This schedule is off" + (": " + row["last_status"] if row["last_status"] else ""))
        out = await fire_schedule(row, trigger="ci", now=now)
        if out["outcome"] == "skipped":
            return JSONResponse(status_code=409, content={"detail": "The previous run is still going", "id": out["job_id"]})
        if out["outcome"] == "paused":
            raise HTTPException(409, "This schedule is off: " + out["detail"])
        if out["outcome"] == "retry":
            raise HTTPException(503, "The assessment couldn't start: try again in a few minutes")
        job_id = out["job_id"]
        return {"id": job_id, "status_url": f"/api/trigger/{schedule_id}/runs/{job_id}", "url": f"{base}/app/assessments/{job_id}"}

    @app.get("/api/trigger/{schedule_id}/runs/{job_id}")
    async def trigger_run_status(request: Request, schedule_id: str, job_id: str):
        """A CI-friendly view of one of this schedule's runs."""
        row = trigger_schedule_row(request, schedule_id)
        with database() as c:
            link = c.execute("SELECT 1 FROM job_environments WHERE job_id=? AND schedule_id=?", (job_id, schedule_id)).fetchone()
        if not link:
            raise HTTPException(404, "Run not found")
        item = (await worker("GET", "/jobs/" + job_id, row["owner"])).json()
        if item.get("status") not in ("queued", "running"):
            await sync_findings(row["owner"])
        return {"status": item.get("status"), "created": item.get("created"), "finished": item.get("ended"),
                "findings": run_findings(row, job_id, item), "url": f"{base}/app/assessments/{job_id}"}

    def run_findings(row, job_id, item):
        with database() as c:
            sev = [r["severity"] for r in c.execute("SELECT f.severity FROM finding_occurrences o JOIN findings f ON f.id=o.finding_id "
                                                    "WHERE o.job_id=? AND f.workspace_id=?", (job_id, row["workspace_id"]))]
        levels = ("critical", "high", "medium", "low", "info")
        return {"new": (new_since(job_id) or {}).get("count", 0), "total": len(sev),
                "by_severity": {s: sum(1 for x in sev if (x if x in levels else "low") == s) for s in levels}}

    @app.delete("/api/schedules/{schedule_id}")
    def delete_schedule(request: Request, schedule_id: str):
        user = identity(request, True)
        with database() as c:
            own_schedule(c, schedule_id, user, owner_only=True)
            c.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))
            c.execute("DELETE FROM schedule_triggers WHERE schedule_id=?", (schedule_id,))
            schedule_event(c, schedule_id, user["subject"], "deleted")
        return {"deleted": schedule_id}

    # --- Assessment copilot (AG-UI; CopilotKit talks to it directly) ---
    @app.post("/api/copilot")
    async def copilot_run(request: Request):
        user = identity(request, True)
        # The panel may name one of the operator's own connections; llm_connection never returns someone else's (404).
        chosen = (request.headers.get("x-copilot-connection") or "").strip()[:40] or None
        here = current_workspace(request, user)["id"]
        try:
            connection = llm_connection(user["subject"], chosen, here)
        except HTTPException as exc:
            if exc.status_code != 422:
                raise  # unknown, or another operator's: never theirs
            connection = llm_connection(user["subject"], None, here)  # the remembered pick is not available in this workspace
        if not connection:
            raise HTTPException(409, "Save a model connection in Settings before using the copilot")
        key = settings_seal.decrypt(connection["encrypted_key"].encode()).decode()
        from pydantic_ai.ui.ag_ui import AGUIAdapter
        from pydantic_ai.usage import UsageLimits
        ws = current_workspace(request, user)
        deps = copilot.Deps(subject=user["subject"], workspace_id=ws["id"], hosts=ws["hosts"], budget_ceiling=budgets(user["subject"])["ceiling_budget"],
                            max_minutes=max_scan_minutes(), max_turns=max_agent_turns())
        return await AGUIAdapter.dispatch_request(request, agent=copilot.agent, model=copilot.build_model(connection, key), deps=deps,
                                                  usage_limits=UsageLimits(request_limit=16), timeout=180)

    # --- Personas (workspace-wide; secrets are write-only) ---
    def persona_saved(row):
        return list(personas.unseal(row["sealed_secrets"]).keys())

    def check_persona(data, existing_secrets, workspace_id):
        host = (urlsplit(data.login_url).hostname or "").lower()
        if host not in workspace_hosts(workspace_id):
            raise HTTPException(422, f"Persona {data.name}'s login URL is outside the workspace scope")
        merged = existing_secrets | data.secrets()
        missing = [k for k in personas.required_for(data.login_method) if not merged.get(k)]
        if missing:
            raise HTTPException(422, "This login method needs: " + ", ".join(m.replace("_", " ") for m in missing))
        return merged

    def environment_of(c, environment_id):
        row = c.execute("SELECT e.id, e.name, e.targets, a.id AS application_id, a.name AS application, a.workspace_id FROM environments e "
                        "JOIN applications a ON a.id=e.application_id WHERE e.id=?", (environment_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Environment not found")
        return dict(row)

    def sign_in_url(env, target, path):
        """One of the environment's targets plus a path; the path can never move the sign-in to another host."""
        if target not in env["targets"]:
            raise HTTPException(422, "Pick the sign-in site from this environment's targets")
        path = (path or "/").strip()
        if not path.startswith("/") or path.startswith("//") or "\\" in path or any(ch.isspace() for ch in path):
            raise HTTPException(422, "The sign-in path starts with a single / and has no spaces, for example /login")
        base = urlsplit(target)
        url = f"{base.scheme}://{base.netloc}{path}"
        if urlsplit(url).netloc != base.netloc:
            raise HTTPException(422, "The sign-in path can't point to another site")
        return url

    def persona_login(c, data, environment):
        """Resolve where a persona signs in; inside an environment a target + path, otherwise its stored URL."""
        if environment is None:
            if not data.login_url:
                raise HTTPException(422, "Enter the sign-in page")
            return data.login_url
        if data.login_target is None and data.login_url:
            target = next((t for t in environment["targets"] if urlsplit(t).netloc == urlsplit(data.login_url).netloc), None)
            if target is None:
                raise HTTPException(422, "Pick the sign-in site from this environment's targets")
            return sign_in_url(environment, target, urlsplit(data.login_url).path or "/")
        return sign_in_url(environment, data.login_target, data.login_path)

    def name_taken(c, name, workspace_id, environment_id, persona_id=""):
        if environment_id:
            return c.execute("SELECT 1 FROM personas WHERE environment_id=? AND name=? AND id<>?", (environment_id, name, persona_id)).fetchone()
        return c.execute("SELECT 1 FROM personas WHERE workspace_id=? AND environment_id IS NULL AND name=? AND id<>?",
                         (workspace_id, name, persona_id)).fetchone()

    def persona_view(row, envs):
        e = envs.get(row.get("environment_id"))
        return personas.public_persona(row, persona_saved(row)) | {
            "environment": {"id": e["id"], "name": e["name"], "application_id": e["application_id"], "application": e["application"]} if e else None}

    def environment_names(c, workspace_id):
        return {r["id"]: dict(r) for r in c.execute("SELECT e.id, e.name, a.id AS application_id, a.name AS application FROM environments e "
                                                    "JOIN applications a ON a.id=e.application_id WHERE a.workspace_id=?", (workspace_id,))}

    @app.get("/api/personas")
    def list_personas(request: Request, environment: str | None = None):
        ws = current_workspace(request, identity(request))
        with database() as c:
            q, args = "SELECT * FROM personas WHERE workspace_id=?", [ws["id"]]
            if environment:
                q, args = q + " AND environment_id=?", args + [environment]
            rows = [dict(r) for r in c.execute(q + " ORDER BY name", tuple(args))]
            envs = environment_names(c, ws["id"])
        return [persona_view(r, envs) for r in rows]

    def with_inbox(data, merged):
        """Give the persona a test inbox when it asks for one or signs in by email link; keep the one it has."""
        wanted = data.inbox_provider or (os.environ.get("INBOX_PROVIDER") or "mailtm" if data.login_method == "email_link" else None)
        current = merged.get("inbox")
        if wanted and not (current and current["provider"] == wanted):
            try:
                with inbox.client() as client:
                    merged = merged | {"inbox": inbox.create_inbox(wanted, data.name, client=client, settings=inbox.settings())}
            except (inbox.InboxError, httpx.HTTPError) as e:
                raise HTTPException(409, str(e) if isinstance(e, inbox.InboxError) else "The inbox provider could not be reached")
        box = merged.get("inbox") or {}
        username = box["address"] if data.login_method == "email_link" and box else data.username
        return merged, box.get("provider"), box.get("address"), username

    def save_new_persona(request, data):
        user = identity(request, True)
        with database() as c:
            environment = environment_of(c, data.environment_id) if data.environment_id else None
            workspace_id = environment["workspace_id"] if environment else current_workspace(request, user)["id"]
            data = data.model_copy(update={"login_url": persona_login(c, data, environment)})
        merged = check_persona(data, {}, workspace_id)
        with database() as c:
            if c.execute("SELECT count(*) AS n FROM personas WHERE workspace_id=?", (workspace_id,)).fetchone()["n"] >= personas.LIMIT:
                raise HTTPException(409, f"A workspace holds up to {personas.LIMIT} personas")
            if name_taken(c, data.name, workspace_id, data.environment_id):
                raise HTTPException(409, "A persona with this name already exists" + (" in this environment" if environment else ""))
        merged, provider, address, username = with_inbox(data, merged)
        now = time.time()
        new_id = uuid.uuid4().hex
        with database() as c:
            c.execute("INSERT INTO personas (id,name,role,description,avatar,login_url,username,login_method,sealed_secrets,inbox_provider,inbox_address,created,updated,workspace_id,environment_id) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (new_id, data.name, data.role.strip(), data.description.strip(), data.avatar, data.login_url,
                      username, data.login_method, personas.seal(merged), provider, address, now, now, workspace_id, data.environment_id))
            row = dict(c.execute("SELECT * FROM personas WHERE id=?", (new_id,)).fetchone())
            return persona_view(row, environment_names(c, workspace_id))

    @app.post("/api/personas")
    def create_persona(request: Request, data: personas.PersonaIn):
        return save_new_persona(request, data)

    @app.post("/api/environments/{environment_id}/personas")
    def create_environment_persona(request: Request, environment_id: str, data: personas.PersonaIn):
        """Personas are made inside an environment and belong to it."""
        return save_new_persona(request, data.model_copy(update={"environment_id": environment_id}))

    @app.put("/api/personas/{persona_id}")
    def update_persona(request: Request, persona_id: str, data: personas.PersonaIn):
        identity(request, True)
        with database() as c:
            old = c.execute("SELECT * FROM personas WHERE id=?", (persona_id,)).fetchone()
            if not old:
                raise HTTPException(404, "Persona not found")
            environment_id = data.environment_id or old["environment_id"]
            environment = environment_of(c, environment_id) if environment_id else None
            if environment and environment["workspace_id"] != old["workspace_id"]:
                raise HTTPException(422, "A persona can only move to an environment in its own workspace")
            if data.login_target is None and not data.login_url:
                data = data.model_copy(update={"login_url": old["login_url"]})
            data = data.model_copy(update={"login_url": persona_login(c, data, environment), "environment_id": environment_id})
            if name_taken(c, data.name, old["workspace_id"], environment_id, persona_id):
                raise HTTPException(409, "A persona with this name already exists" + (" in this environment" if environment else ""))
        merged = check_persona(data, personas.unseal(old["sealed_secrets"]), old["workspace_id"])
        merged, provider, address, username = with_inbox(data, merged)
        with database() as c:
            c.execute("UPDATE personas SET name=?, role=?, description=?, avatar=?, login_url=?, username=?, login_method=?, sealed_secrets=?, "
                      "inbox_provider=?, inbox_address=?, updated=?, environment_id=? WHERE id=?",
                      (data.name, data.role.strip(), data.description.strip(), data.avatar, data.login_url, username, data.login_method,
                       personas.seal(merged), provider, address, time.time(), environment_id, persona_id))
            row = dict(c.execute("SELECT * FROM personas WHERE id=?", (persona_id,)).fetchone())
            return persona_view(row, environment_names(c, old["workspace_id"]))

    @app.post("/api/personas/{persona_id}/copy")
    def copy_persona(request: Request, persona_id: str, data: PersonaCopy):
        """The same account details in another environment of the workspace, signing in at the same path on one of its targets."""
        identity(request, True)
        with database() as c:
            old = c.execute("SELECT * FROM personas WHERE id=?", (persona_id,)).fetchone()
            if not old:
                raise HTTPException(404, "Persona not found")
            environment = environment_of(c, data.environment_id)
            if environment["workspace_id"] != old["workspace_id"]:
                raise HTTPException(422, "A persona can only be copied within its workspace")
            parts = urlsplit(old["login_url"])
            url = sign_in_url(environment, data.login_target, (parts.path or "/") + (("?" + parts.query) if parts.query else ""))
            name = data.name or old["name"]
            if name_taken(c, name, old["workspace_id"], environment["id"]):
                raise HTTPException(409, "A persona with this name already exists in that environment")
            new_id, now = uuid.uuid4().hex, time.time()
            c.execute("INSERT INTO personas (id,name,role,description,avatar,login_url,username,login_method,sealed_secrets,inbox_provider,inbox_address,created,updated,workspace_id,environment_id) "
                      "SELECT ?,?,role,description,avatar,?,username,login_method,sealed_secrets,inbox_provider,inbox_address,?,?,workspace_id,? FROM personas WHERE id=?",
                      (new_id, name, url, now, now, environment["id"], persona_id))
            row = dict(c.execute("SELECT * FROM personas WHERE id=?", (new_id,)).fetchone())
            return persona_view(row, environment_names(c, old["workspace_id"]))

    @app.get("/api/personas/{persona_id}/inbox")
    def persona_inbox(request: Request, persona_id: str):
        """The persona's latest 10 messages from the last 7 days: who, what, when and the links. No bodies."""
        identity(request)
        with database() as c:
            row = c.execute("SELECT * FROM personas WHERE id=?", (persona_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Persona not found")
            box = personas.unseal(row["sealed_secrets"]).get("inbox")
            if not box:
                return []
            since = time.time() - MAIL_DAYS * 86400
            if box["provider"] == "webhook":
                found = []
                for m in c.execute("SELECT raw, received FROM persona_mail WHERE address=? AND received>=? ORDER BY received DESC LIMIT 10",
                                   (box["address"].lower(), since)).fetchall():
                    found.append(inbox.parse_rfc822(bytes(m["raw"])) | {"received": m["received"]})
        if box["provider"] != "webhook":
            try:
                with inbox.client() as client:
                    found = inbox.recent_messages(box, since=since, client=client, settings=inbox.settings(), limit=10)
            except (inbox.InboxError, httpx.HTTPError) as e:
                raise HTTPException(409, str(e) if isinstance(e, inbox.InboxError) else "The inbox provider could not be reached")
        return [{k: m[k] for k in ("id", "received", "from", "subject", "links", "codes")} for m in found]

    @app.delete("/api/personas/{persona_id}")
    def delete_persona(request: Request, persona_id: str):
        identity(request, True)
        with database() as c:
            if not c.execute("DELETE FROM personas WHERE id=? RETURNING id", (persona_id,)).fetchone():
                raise HTTPException(404, "Persona not found")
        return {"deleted": persona_id}

    @app.post("/api/environments/{environment_id}/run", status_code=202)
    async def run_environment(request: Request, environment_id: str, data: RunIn | None = None):
        """Run some or all of an environment's targets with an assessment plan, signing in as its personas. Omitted choices repeat
        the environment's last run; the run is owned by whoever starts it."""
        return await run_environment_core(identity(request, True), environment_id, data or RunIn(), request=request)

    async def run_environment_core(user, environment_id, data, *, trigger="manual", schedule_id=None, request=None, key_id=None):
        """Start an environment run as `user`. Schedules, CI triggers and Claude call this without a request (no repository
        plans). With `key_id` it counts towards that key's weekly limit: reserved before the Worker is asked (reserve_run)."""
        with database() as c:
            env = c.execute("SELECT * FROM environments WHERE id=?", (environment_id,)).fetchone()
            if not env:
                raise HTTPException(404, "Environment not found")
            workspace_id = environment_of(c, environment_id)["workspace_id"]
            last = env["last_run"] or {}
            plan_id = data.plan_id or (None if data.run_config else last.get("plan_id"))
            plan = c.execute("SELECT * FROM assessment_plans WHERE id=?", (plan_id,)).fetchone() if plan_id else None
            if plan and plan["workspace_id"] != workspace_id:
                plan = None
            if not plan and (data.plan_id or not data.run_config):
                if data.plan_id:
                    raise HTTPException(404, "Assessment plan not found")
                raise HTTPException(422, "Choose an assessment plan")
            targets = data.targets if data.targets is not None else [t for t in last.get("targets") or [] if t in env["targets"]] or list(env["targets"])
            if not targets:
                raise HTTPException(422, "Choose at least one target")
            if set(targets) - set(env["targets"]):
                raise HTTPException(422, "Only this environment's targets can be tested in this run")
            own = {r["id"] for r in c.execute("SELECT id FROM personas WHERE environment_id=?", (environment_id,))}
            chosen = data.persona_ids if data.persona_ids is not None else [p for p in last.get("persona_ids") or [] if p in own]
            if set(chosen) - own:
                raise HTTPException(422, "Personas must belong to this environment")
            mine = {r["id"] for r in c.execute("SELECT id FROM llm_profiles WHERE subject=?", (user["subject"],))}
        cfg = (dict(plan["config"]) if plan else data.run_config.model_dump()) | {"personas": list(dict.fromkeys(chosen))}
        if trigger != "manual":
            if cfg.get("repository"):
                raise HTTPException(422, SCHEDULE_NO_REPOSITORY)
            ceiling = budgets(user["subject"])["ceiling_budget"]
            if float(cfg.get("budget_usd") or 0) > ceiling + 1e-9:
                raise HTTPException(422, f"Budget above {user.get('name') or 'the owner'}'s ceiling (${ceiling:.2f})")
        if cfg.pop("use_history", True):
            await sync_findings(user["subject"])
            with database() as c:
                room = 8000 - len(cfg.get("instructions") or "") - 2  # the plan's own instructions are never cut
                brief = tracked.history_brief(c, workspace_id, environment_id, min(tracked.HISTORY_LIMIT, room)) if room > 200 else ""
            if brief:
                cfg["instructions"] = ((cfg.get("instructions") or "").rstrip() + "\n\n" + brief).strip()
        if cfg.get("llm_connection_id") not in mine:
            cfg["llm_connection_id"] = None  # someone else's saved connection: use the runner's default
        try:
            scan = ScanInput(targets=list(dict.fromkeys(targets)), authorized=True, **cfg)
        except ValueError as exc:
            raise HTTPException(422, "This plan can't run: " + str(exc).splitlines()[-1][:200])
        if key_id:
            return await start_counted(key_id, user, scan, workspace_id, {
                "environment_id": environment_id, "plan_id": plan["id"], "plan_name": plan["name"], "targets": list(dict.fromkeys(targets)),
                "persona_ids": list(dict.fromkeys(chosen)), "budget_usd": scan.budget_usd, "started_by": user["subject"], "trigger": trigger, "schedule_id": schedule_id})
        result = await start_scan(request, user, scan, workspace_id)
        with database() as c:
            c.execute("INSERT INTO job_environments (job_id, environment_id, started_by, created, plan_id, plan_name, schedule_id, trigger) "
                      "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                      (result["id"], environment_id, user["subject"], time.time(), plan["id"] if plan else None, plan["name"] if plan else "Custom",
                       schedule_id, trigger))
            if trigger == "manual":
                c.execute("UPDATE environments SET last_run=?::jsonb WHERE id=?",
                          (json.dumps({"plan_id": plan["id"] if plan else None, "targets": list(dict.fromkeys(targets)), "persona_ids": list(dict.fromkeys(chosen))}), environment_id))
        return result

    def reserve_run(key_id, record):
        """Count a start towards the key's weekly limit before it is made. Returns its request id, whether it is new, and its time: an
        earlier start whose answer got lost is repeated under the same id, so the Worker queues it once."""
        now = time.time()
        with database() as c:
            key = c.execute("SELECT level, revoked FROM mcp_keys WHERE id=? FOR UPDATE", (key_id,)).fetchone()
            if not record["schedule_id"]:
                for r in c.execute("SELECT * FROM mcp_runs WHERE environment_id=? AND active AND ended IS NULL ORDER BY at", (record["environment_id"],)).fetchall():
                    if r["job_id"]:
                        raise HTTPException(409, ENVIRONMENT_BUSY + r["job_id"])
                    if r["key_id"] == key_id and r["request"] == record and key["level"] == "runs" and not key["revoked"]:
                        c.execute("UPDATE mcp_runs SET at=? WHERE request_id=?", (now, r["request_id"]))  # or it expires under this start
                        return r["request_id"], False, now
                    raise HTTPException(409, "An earlier start for this environment is still being confirmed. Repeat it with the same arguments, or try again in 10 minutes")
            request_id = uuid.uuid4().hex
            mcp_spend.reserve(c, key_id, request_id, record["budget_usd"], record, schedule_id=record["schedule_id"], now=now)
        return request_id, True, now

    WORKER_OLD = "The Worker runs an older version that can't count these runs: update the Worker service in Railway first"

    ENVIRONMENT_BUSY = "This environment is already being tested. Follow or stop that assessment first: "

    async def start_counted(key_id, user, scan, workspace_id, record):
        if not (await worker("GET", "/status", user["subject"])).json().get("request_ids"):
            raise HTTPException(503, WORKER_OLD)  # services update one by one; without request ids a repeat could pay twice
        request_id, new, at = reserve_run(key_id, record)
        try:
            result = await start_scan(None, user, scan, workspace_id, request_id)
        except HTTPException as exc:
            if new and not getattr(exc, "unconfirmed", False):  # refused: nothing runs. Otherwise settle_mcp finds out
                with database() as c:
                    mcp_spend.release(c, request_id, at)
            raise
        with database() as c:
            link_run(c, request_id, result["id"])
        return result

    def link_run(c, request_id, job_id, late=False):
        """A counted start was queued: tie the job to its environment, once. `late`: its answer got lost and the minute loop found it."""
        run = mcp_spend.started(c, request_id, job_id)
        if not run:
            return
        q = run["request"]
        c.execute("INSERT INTO job_environments (job_id, environment_id, started_by, created, plan_id, plan_name, schedule_id, trigger) "
                  "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                  (job_id, q["environment_id"], q["started_by"], run["at"], q["plan_id"], q["plan_name"], q["schedule_id"], q["trigger"]))
        c.execute("INSERT INTO job_personas SELECT ?, id, name FROM personas WHERE id = ANY(?) ON CONFLICT DO NOTHING", (job_id, q["persona_ids"]))
        if q["schedule_id"]:
            if late:
                c.execute("UPDATE schedules SET last_job=?, last_status=NULL WHERE id=?", (job_id, q["schedule_id"]))
                schedule_event(c, q["schedule_id"], "scheduler", "started", q["trigger"], job_id)
            return
        access = {"id": run["key_id"], "workspace_id": run["workspace_id"]}
        name = run_name(c, q["environment_id"])
        log_change(c, access, "started", "assessment", job_id, name)
        tell_slack(c, access, "started", "assessment", name, f"plan {q['plan_name']}, up to ${q['budget_usd']:.2f}", "/app/assessments/" + job_id)

    def run_name(c, environment_id):
        row = c.execute("SELECT a.name AS application, e.name FROM environments e JOIN applications a ON a.id=e.application_id WHERE e.id=?", (environment_id,)).fetchone()
        return f"{row['application']} · {row['name']}" if row else "a deleted environment"

    @app.post("/api/jobs", status_code=202)
    async def launch(request: Request, scan: ScanInput):
        user = identity(request, True)
        return await start_scan(request, user, scan, current_workspace(request, user)["id"])

    PERSONA_SKILLS = ("vulnerabilities/idor", "vulnerabilities/broken_function_level_authorization", "vulnerabilities/business_logic")

    def persona_bundle(scan, workspace_id):
        """Load the chosen personas, check their login hosts, add those hosts and the access-control skills to the scan."""
        if not scan.personas:
            return scan, []
        ids = list(dict.fromkeys(scan.personas))
        with database() as c:
            rows = {r["id"]: dict(r) for r in c.execute("SELECT * FROM personas WHERE id = ANY(?)", (ids,))}
        if set(ids) - set(rows):
            raise HTTPException(404, "One of the chosen personas no longer exists")
        if any(r["workspace_id"] != workspace_id for r in rows.values()):
            raise HTTPException(422, "Personas must belong to this workspace")
        if len({r["name"] for r in rows.values()}) < len(rows):
            raise HTTPException(422, "Two chosen personas share a name; pick one per name")
        hosts = workspace_hosts(workspace_id)
        targets = list(scan.targets)
        bundle = []
        for pid in ids:
            p = rows[pid]
            parts = urlsplit(p["login_url"])
            if (parts.hostname or "").lower() not in hosts:
                raise HTTPException(422, f"Persona {p['name']}'s login URL is outside the workspace scope")
            if parts.hostname.lower() not in {(urlsplit(t).hostname or "").lower() for t in targets}:
                targets.append(f"{parts.scheme}://{parts.netloc}/")
            bundle.append({k: p[k] for k in ("name", "role", "description", "login_url", "username", "login_method")} | personas.unseal(p["sealed_secrets"]))
        if len(targets) > 10:
            raise HTTPException(422, "With the personas' sign-in sites this assessment would have more than 10 targets")
        skills = list(dict.fromkeys(list(scan.skills) + [s for s in PERSONA_SKILLS if len(scan.skills) < 20]))[:20]
        return scan.model_copy(update={"targets": targets, "target": targets[0], "skills": skills, "personas": ids}), bundle

    async def start_scan(request, user, scan, workspace_id, request_id=None):
        scan, bundle = persona_bundle(scan, workspace_id)
        enforce_scope(scan, hosts=workspace_hosts(workspace_id))
        if scan.budget_usd>budgets(user["subject"])["ceiling_budget"]:
            raise HTTPException(422,"Assessment budget exceeds your ceiling. Adjust your budget settings first.")
        repo_token = None
        if scan.repository:
            allowed = await repositories(request)
            if scan.repository not in {x["url"] for x in allowed}:
                raise HTTPException(403, "Select a repository granted to the configured read-only GitHub App")
            selected = next(x for x in allowed if x["url"] == scan.repository)
            if selected["size_kb"] > 50000:
                raise HTTPException(422, "This prototype accepts repositories up to 50 MB")
            repo_token = github_token(user["subject"])
        connection = llm_connection(user["subject"], scan.llm_connection_id, workspace_id)
        if not connection:
            raise HTTPException(409, "Save an LLM connection that is available in this workspace before starting an assessment")
        provider_key = settings_seal.decrypt(connection["encrypted_key"].encode()).decode()
        await check_model(connection["provider"], connection["model"], provider_key, connection.get("options",{}))
        try:
            result = (await worker("POST", "/jobs", user["subject"], workspace=workspace_id, repository_token=repo_token, llm=connection,
                                   json={"scan": scan.model_dump(), "persona_bundle": bundle} | ({"request_id": request_id} if request_id else {}))).json()
        except HTTPException as exc:
            exc.unconfirmed = not getattr(exc, "refused", False)  # no answer, or a failure halfway: it may have been queued
            raise
        if bundle:
            with database() as c:
                for pid, b in zip(scan.personas, bundle):
                    c.execute("INSERT INTO job_personas VALUES (?,?,?) ON CONFLICT DO NOTHING", (result["id"], pid, b["name"]))
        return result

    @app.get("/api/jobs/{job_id}")
    async def job(request: Request, job_id: str):
        user = identity(request)
        item = shared_job((await worker("GET", "/jobs/" + job_id, user["subject"])).json())
        if isinstance(item, dict) and item.get("id") == job_id:
            item |= {"environment": environment_links([job_id]).get(job_id), "personas": job_persona_list([job_id]).get(job_id, []),
                     "trigger": trigger_links([job_id]).get(job_id) or {"kind": "manual"}}
            if item["trigger"]["kind"] != "manual":
                if item.get("status") not in ("queued", "running"):
                    await sync_findings(user["subject"])  # so the count is right on the first look
                item["new_since_previous"] = new_since(job_id)
        return item

    @app.get("/api/jobs/{job_id}/agent-map")
    async def agent_map(request: Request, job_id: str):
        user = identity(request)
        return Response((await worker("GET", f"/jobs/{job_id}/agent-map", user["subject"])).content, media_type="application/json")

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(request: Request, job_id: str):
        """What the agents did and touched: one shape for the Graph, Timeline and Coverage tabs, partial for older runs."""
        user = identity(request)
        job = (await worker("GET", "/jobs/" + job_id, user["subject"])).json()
        try:
            data = (await worker("GET", f"/jobs/{job_id}/events", user["subject"])).json()
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            try:
                data = run_events.from_agent_map((await worker("GET", f"/jobs/{job_id}/agent-map", user["subject"])).json())
            except HTTPException as exc2:
                if exc2.status_code == 404:
                    raise HTTPException(404, "No activity was recorded for this assessment")
                raise
        target_urls = [str(t) for t in (job.get("targets") or [job.get("target")]) if t]
        target_keys = [k for k in (run_events.host_key(t) for t in target_urls) if k]
        targets = list(dict.fromkeys(run_events.bare_host(k) for k in target_keys))
        await sync_findings(user["subject"])
        ws = current_workspace(request, user)
        rows = tracked_findings(ws["id"], None, None, None, None, None, job_id)
        by_title: dict[str, list] = {}
        for e in data.get("events") or []:
            if e.get("kind") == "finding":
                by_title.setdefault(run_events.title_key(e.get("title") or ""), []).append(e)
        hosts = (data.get("coverage") or {}).setdefault("hosts", {})
        found = []
        for r in rows:
            same = by_title.get(run_events.title_key(r["title"] or "")) or []
            event = same.pop(0) if same else None
            if event is not None:
                event["finding_id"] = r["id"]
            found.append({"id": r["id"], "title": r["title"], "severity": r["severity"], "status": r["status"],
                          "method": r.get("method"), "endpoint": r["endpoint"], "agent": event.get("agent") if event else None})
            if r["endpoint"]:
                host = run_events.host_key(r["endpoint"]) or run_events.host_key(str(r.get("target") or "")) or (target_keys[0] if target_keys else None)
                if host:
                    entry = hosts.setdefault(host, {"paths": {}})["paths"].setdefault(
                        tracked.normalise_path(r["endpoint"]), {"tested": [], "first": None})
                    counts = entry.setdefault("findings", {})
                    counts[r["severity"]] = counts.get(r["severity"], 0) + 1
        in_scope = lambda h: any(run_events.bare_host(h) == t or run_events.bare_host(h).endswith("." + t) for t in targets)
        reached = lambda h: any(p.get("tested") or p.get("findings") for p in hosts[h].get("paths", {}).values())
        outside = sorted(h for h in hosts if not in_scope(h))
        # Only hosts an agent sent something to count as out of scope; links seen on a page are listed apart.
        return data | {"findings": found, "targets": targets, "out_of_scope": [h for h in outside if reached(h)],
                       "seen_elsewhere": [h for h in outside if not reached(h)]}

    @app.post("/api/fingerprint")
    async def fingerprint(request: Request, data: FingerprintInput):
        user = identity(request, mutate=True)
        hosts = set(current_workspace(request, user)["hosts"])  # the tab's workspace scope, like every other check
        allowed = [t for t in data.targets if (urlsplit(t).hostname or "").lower() in hosts]
        found = {}
        if allowed:
            for item in (await worker("POST", "/fingerprint", user["subject"], json={"targets": allowed})).json():
                found[item["url"]] = item
        return [found.get(t) or {"url": t, "reachable": False, "technologies": [], "skills": [],
                                 "note": "This hostname is not in the operator-configured target allowlist"}
                for t in data.targets]

    @app.get("/api/strix/skills")
    async def strix_skills(request: Request):
        user = identity(request)
        return (await worker("GET", "/strix/skills", user["subject"])).json()

    @app.get("/api/jobs/{job_id}/progress")
    async def job_progress(request: Request, job_id: str):
        user = identity(request)
        return (await worker("GET", "/jobs/" + job_id + "/progress", user["subject"])).json()

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel(request: Request, job_id: str):
        user = identity(request, True)
        return shared_job((await worker("POST", "/jobs/" + job_id + "/cancel", user["subject"])).json())

    @app.post("/api/jobs/{job_id}/budget")
    async def raise_budget(request: Request, job_id: str, data: BudgetRaise):
        user = identity(request, True)
        ceiling = budgets(user["subject"])["ceiling_budget"]
        if data.budget_usd > ceiling + 1e-9:
            raise HTTPException(422, f"Your budget ceiling is ${ceiling:.2f}; raise it in Settings first")
        return shared_job((await worker("POST", "/jobs/" + job_id + "/budget", user["subject"], json=data.model_dump())).json())

    TESTS_SHOWN, TESTS_LOOKBACK = 8, 16  # per environment: the finished tests drawn, out of its latest runs
    SEVERITY_ORDER = "CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END"

    def finding_view(r):
        return {"id": r["id"], "title": r["title"], "severity": r["severity"], "status": r["status"], "reopened": r["reopened"],
                "not_found": r["not_found_job"] is not None, "application": r["application"], "environment": r["environment"],
                "application_id": r["application_id"], "environment_id": r["environment_id"], "endpoint": r["endpoint"],
                "first_seen": r["first_seen"], "last_seen": r["last_seen"], "last_job": r["last_job"], "occurrences": r["occurrences"],
                "linear": {"key": r["linear_key"], "url": r["linear_url"], "state_type": r["linear_state"]} if r.get("linear_key") else None}

    FINDING_SELECT = ("SELECT f.*, a.name AS application, e.name AS environment, "
                      "(SELECT count(*) FROM finding_occurrences o WHERE o.finding_id=f.id) AS occurrences, "
                      "lk.issue_key AS linear_key, lk.issue_url AS linear_url, lk.last_state_type AS linear_state, lk.team_id AS linear_team "
                      "FROM findings f LEFT JOIN applications a ON a.id=f.application_id LEFT JOIN environments e ON e.id=f.environment_id "
                      "LEFT JOIN finding_links lk ON lk.finding_id=f.id AND NOT lk.unlinked ")

    async def sync_findings(subject):
        """Ingest the Worker's new findings artifacts. The Worker has its own database, so they come over its API;
        if the Worker is unavailable the findings already ingested are shown."""
        with database() as c:
            after, after_id = tracked.ingest_cursor(c), ""
        for _ in range(50):
            try:
                page = (await worker("GET", "/findings-artifacts?" + urlencode({"after": after, "after_id": after_id, "limit": 200}), subject)).json()
            except HTTPException:
                return
            if not isinstance(page, list) or not page:
                return
            with database() as c:
                tracked.ingest_items(c, page)
            after, after_id = page[-1]["created"], page[-1]["job_id"]
            if len(page) < 200:
                return

    def tracked_findings(workspace_id, finding_id=None, status=None, severity=None, application=None, environment=None, job=None, ids=None):
        where, args = ["f.workspace_id=?"], [workspace_id]
        if ids:  # "N new since the last run" links to exactly those findings
            where.append("f.id = ANY(?)")
            args.append(list(ids))
        if job:  # the findings one assessment reported
            where.append("EXISTS (SELECT 1 FROM finding_occurrences o WHERE o.finding_id=f.id AND o.job_id=?)")
            args.append(job)
        for column, value in (("f.id", finding_id), ("f.status", status), ("f.severity", severity), ("f.application_id", application), ("f.environment_id", environment)):
            if value:
                where.append(column + "=?")
                args.append(value)
        with database() as c:
            return [dict(r) for r in c.execute(FINDING_SELECT + "WHERE " + " AND ".join(where) + f" ORDER BY {SEVERITY_ORDER}, f.last_seen DESC, f.title, f.id LIMIT 1000", args)]

    def job_tracked(workspace_id, job_id):
        """The tracked findings one assessment reported, as its reports list them (0.19.1: also numbers them in the UI)."""
        tracked = []
        with database() as c:
            for r in c.execute(
                    FINDING_SELECT.replace("SELECT f.*", "SELECT f.*, run.details->>'id' AS strix_id, p.display_name AS status_by_name")
                    + "JOIN finding_occurrences run ON run.finding_id=f.id LEFT JOIN operator_profiles p ON p.subject=f.status_by "
                    "WHERE f.workspace_id=? AND run.job_id=? ORDER BY " + SEVERITY_ORDER + ", f.title", (workspace_id, job_id)):
                r = dict(r)
                tracked.append({k: r.get(k) for k in ("id", "strix_id", "title", "severity", "status", "status_note", "status_at",
                                                      "application", "environment", "endpoint", "method", "target", "cwe",
                                                      "first_seen")}
                               | {"times_seen": r.get("occurrences"), "status_by": r.get("status_by_name") or r.get("status_by"), "details": r.get("details") or {}})
        return tracked

    @app.get("/api/findings")
    async def list_findings(request: Request, status: str = "", severity: str = "", application: str = "", environment: str = "", job: str = "",
                            ids: str = ""):
        user = identity(request)
        await sync_findings(user["subject"])
        ws = current_workspace(request, user)
        wanted = [x for x in ids.split(",") if x][:200]
        rows = tracked_findings(ws["id"], None, status, severity, application, environment, job, wanted or None)
        if not job:
            return [finding_view(r) for r in rows]
        # One assessment: each finding carries its ID in that assessment's reports, and the list follows the report order.
        refs = report_refs(job_tracked(ws["id"], job))
        views = [finding_view(r) | {"ref": refs.get(str(r["id"]))} for r in rows]
        return sorted(views, key=lambda v: int(v["ref"][2:]) if v["ref"] else 10**6)

    @app.get("/api/overview")
    async def overview(request: Request):
        """The workspace at a glance, safety first: open findings by severity now, 30 days ago and over time (rebuilt from
        the findings table), this week's and this month's new and fixed, each application's open findings, each
        environment's last run and what its last finished tests found, what is running now, and the last 30 days' spend."""
        user = identity(request)
        ws = current_workspace(request, user)
        levels = overview_history.LEVELS
        now = time.time()
        week, month = now - 7 * 86400, now - 30 * 86400
        await sync_findings(user["subject"])
        with database() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT application_id, severity, status, first_seen, last_seen, status_at, not_found_job FROM findings WHERE workspace_id=?", (ws["id"],))]
            top = [{k: r[k] for k in ("id", "title", "severity", "application", "environment", "endpoint", "last_seen")} for r in c.execute(
                FINDING_SELECT + "WHERE f.workspace_id=? AND f.status='open' ORDER BY " + SEVERITY_ORDER + ", f.last_seen DESC, f.id LIMIT 5", (ws["id"],))]
            apps = [dict(r) for r in c.execute("SELECT id, name FROM applications WHERE workspace_id=? ORDER BY lower(name)", (ws["id"],))]
            envs = [dict(r) for r in c.execute(
                "SELECT e.id, e.name, e.application_id FROM environments e JOIN applications a ON a.id=e.application_id "
                "WHERE a.workspace_id=? ORDER BY e.created, lower(e.name)", (ws["id"],))]
            # each environment's latest runs, newest first: the newest is its last run, the finished ones are its tests
            recent = {}
            for r in c.execute(
                    "SELECT environment_id, job_id FROM (SELECT je.environment_id, je.job_id, row_number() OVER "
                    "(PARTITION BY je.environment_id ORDER BY je.created DESC) AS n FROM job_environments je "
                    "JOIN environments e ON e.id=je.environment_id JOIN applications a ON a.id=e.application_id WHERE a.workspace_id=?) x "
                    "WHERE n<=? ORDER BY environment_id, n", (ws["id"], TESTS_LOOKBACK)):
                recent.setdefault(r["environment_id"], []).append(r["job_id"])
        newest = {env: ids[0] for env, ids in recent.items()}
        older = sorted({j for ids in recent.values() for j in ids[1:]} - set(newest.values()))

        async def summarise(ids):
            """Status, end and cost of up to 200 jobs; a failing batch loses only its own jobs."""
            try:
                return {j["id"]: j for j in (await worker("GET", "/jobs/summary?ids=" + ",".join(ids), user["subject"])).json()}
            except (HTTPException, ValueError, KeyError, TypeError):
                return {}

        async def active_jobs():
            try:
                return [j for j in await jobs(request) if j.get("status") in ("queued", "running")]
            except HTTPException:
                return []

        async def spend_30d():
            try:  # an older Worker has no spend read, or answers oddly: the Overview shows the rest
                days = (await worker("GET", "/jobs/spend?" + urlencode({"workspace": ws["id"], "days": 30}), user["subject"])).json()
                return {"days": 30, "total_usd": round(sum(float(d["cost_usd"]) for d in days), 6), "runs": sum(int(d["runs"]) for d in days),
                        "by_day": [{"day": int(d["day"]), "cost_usd": float(d["cost_usd"]), "runs": int(d["runs"])} for d in days]}
            except (HTTPException, ValueError, KeyError, TypeError):
                return None
        # The newest run of each environment goes in its own batches, so an older batch failing never hides a last run;
        # the Worker calls run together instead of one after another.
        first = sorted(set(newest.values()))
        batches = [first[i:i + 200] for i in range(0, len(first), 200)] + [older[i:i + 200] for i in range(0, len(older), 200)]
        *parts, active, spend = await asyncio.gather(*(summarise(b) for b in batches), active_jobs(), spend_30d())
        summary = {k: v for part in parts for k, v in part.items()}
        last = {env: {"job_id": job, "status": summary[job]["status"], "ended": summary[job]["ended"], "cost_usd": summary[job]["cost_usd"]}
                for env, job in newest.items() if job in summary}
        finished = {env: [j for j in ids if summary.get(j, {}).get("status") == "completed"][:TESTS_SHOWN][::-1] for env, ids in recent.items()}
        found = {}
        if any(finished.values()):
            with database() as c:
                for r in c.execute("SELECT o.job_id, coalesce(o.severity, f.severity) AS severity, count(*) AS n FROM finding_occurrences o "
                                   "JOIN findings f ON f.id=o.finding_id WHERE f.workspace_id=? AND f.status<>'false_positive' AND o.job_id = ANY(?) GROUP BY 1, 2",
                                   (ws["id"], [j for ids in finished.values() for j in ids])):
                    level = r["severity"] if r["severity"] in levels else "info"
                    found.setdefault(r["job_id"], dict.fromkeys(levels, 0))[level] += r["n"]

        def tests_of(env_id):
            return [{"job_id": j, "ended": summary[j]["ended"], "found": found.get(j, dict.fromkeys(levels, 0)),
                     "total": sum(found.get(j, {}).values())} for j in finished.get(env_id, [])]

        def counts(items):
            return {level: sum(1 for f in items if f["status"] == "open" and f["severity"] == level) for level in levels}
        result_apps = []
        for a in apps:
            mine = [f for f in rows if f["application_id"] == a["id"]]
            result_apps.append({"id": a["id"], "name": a["name"], "open": counts(mine), "open_30d_ago": overview_history.baseline(mine, month),
                                "not_found": sum(1 for f in mine if f["status"] == "open" and f["not_found_job"]),
                                "environments": [{"id": e["id"], "name": e["name"], "last_run": (
                                    {k: last[e["id"]][k] for k in ("job_id", "status", "ended", "cost_usd")} if e["id"] in last else None),
                                    "tests": tests_of(e["id"])}
                                    for e in envs if e["application_id"] == a["id"]]})
        return {"workspace": {"id": ws["id"], "name": ws["name"], "logo": logo_url(ws)}, "open": counts(rows),
                "open_30d_ago": overview_history.baseline(rows, month), "trend": overview_history.open_series(rows, now),
                "new_7d": sum(1 for f in rows if (f["first_seen"] or 0) >= week),
                "fixed_7d": sum(1 for f in rows if f["status"] == "fixed" and (f["status_at"] or 0) >= week),
                "new_30d": sum(1 for f in rows if (f["first_seen"] or 0) >= month),
                "fixed_30d": sum(1 for f in rows if f["status"] == "fixed" and (f["status_at"] or 0) >= month),
                "accepted": sum(1 for f in rows if f["status"] == "accepted"),
                "false_positive": sum(1 for f in rows if f["status"] == "false_positive"), "top": top,
                "applications": result_apps, "running": active, "spend": spend}

    @app.get("/api/findings/{finding_id}")
    async def finding_detail(request: Request, finding_id: str, sync: bool = True):
        user = identity(request)
        if sync:
            await sync_findings(user["subject"])
        rows = tracked_findings(current_workspace(request, user)["id"], finding_id)
        if not rows:
            raise HTTPException(404, "Finding not found")
        r = rows[0]
        with database() as c:
            seen = [dict(o) for o in c.execute("SELECT o.job_id, o.severity, o.seen, (d.job_id IS NOT NULL) AS deleted FROM finding_occurrences o "
                                               "LEFT JOIN deleted_jobs d ON d.job_id=o.job_id WHERE o.finding_id=? ORDER BY o.seen DESC LIMIT 200", (finding_id,))]
            first_deleted = bool(r["first_job"] and c.execute("SELECT 1 FROM deleted_jobs WHERE job_id=?", (r["first_job"],)).fetchone())
        with database() as c:
            ing = c.execute("SELECT settings FROM integrations WHERE workspace_id=? AND kind='linear' AND enabled AND sealed IS NOT NULL",
                            (r["workspace_id"],)).fetchone()
        view = finding_view(r)
        if view["linear"]:
            view["linear"]["synced"] = bool(ing) and ing["settings"].get("team_id") == r["linear_team"]
        confirmed = None
        if r.get("confirmed_job") and r["status"] == "fixed":
            with database() as c:
                at = c.execute("SELECT seen FROM finding_occurrences WHERE job_id=? LIMIT 1", (r["confirmed_job"],)).fetchone()
                at = at or c.execute("SELECT created FROM job_environments WHERE job_id=?", (r["confirmed_job"],)).fetchone()
            confirmed = {"job_id": r["confirmed_job"], "at": at and (at.get("seen") or at.get("created"))}
        return view | {"linear_available": bool(ing), "fix_confirmed": confirmed,
                                  "details": r["details"], "status_note": r["status_note"], "status_at": r["status_at"],
                                  "status_by": status_author(r["status_by"]), "occurrences": seen,
                                  "occurrence_count": r["occurrences"], "first_job": r["first_job"], "first_job_deleted": first_deleted, "not_found_job": r["not_found_job"]}

    # --- Integrations: one Slack channel and one Linear team per workspace (secrets sealed, never returned) ---
    hooks_base = (os.environ.get("INTEGRATIONS_PUBLIC_URL") or base).rstrip("/")
    hooks_reachable = hooks_base.startswith("https://") and (urlsplit(hooks_base).hostname or "") not in ("localhost", "127.0.0.1")

    def integration(c, workspace_id, kind):
        """The workspace's enabled integration with its secret unsealed (server-side only), or None."""
        row = c.execute("SELECT * FROM integrations WHERE workspace_id=? AND kind=? AND enabled AND sealed IS NOT NULL",
                        (workspace_id, kind)).fetchone()
        if not row:
            return None
        row = dict(row)
        secret = settings_seal.decrypt(row.pop("sealed").encode()).decode()
        row["secret"] = json.loads(secret) if kind == "linear" else secret
        return row

    def public_integrations(workspace_id):
        out = {"slack": {"connected": False}, "linear": {"connected": False}, "mcp": public_mcp(workspace_id)}
        with database() as c:
            for r in c.execute("SELECT kind, settings, connected_at, connected_by, last_ok, last_error FROM integrations "
                               "WHERE workspace_id=? AND enabled AND sealed IS NOT NULL", (workspace_id,)):
                st = r["settings"] or {}
                common = {"connected": True, "connected_at": r["connected_at"], "connected_by_name": operator_name(r["connected_by"]),
                          "last_ok": r["last_ok"], "last_error": r["last_error"]}
                if r["kind"] == "slack":
                    out["slack"] = common | {"channel_label": st.get("channel_label") or ""}
                else:
                    out["linear"] = common | {k: st.get(k) for k in ("team_id", "team_name", "team_key", "label_id", "label_name", "include_steps", "one_way_reason")} \
                        | {"two_way": bool(st.get("webhook_id"))}
        return out

    def save_integration(workspace_id, kind, secret, settings, subject):
        sealed = settings_seal.encrypt((json.dumps(secret) if kind == "linear" else secret).encode()).decode()
        with database() as c:
            c.execute("INSERT INTO integrations (workspace_id, kind, sealed, settings, enabled, connected_at, connected_by) VALUES (?,?,?,?,TRUE,?,?) "
                      "ON CONFLICT (workspace_id, kind) DO UPDATE SET sealed=excluded.sealed, settings=excluded.settings, enabled=TRUE, "
                      "connected_at=CASE WHEN integrations.enabled AND integrations.sealed IS NOT NULL THEN integrations.connected_at ELSE excluded.connected_at END, "
                      "connected_by=excluded.connected_by, last_error=NULL",
                      (workspace_id, kind, sealed, json.dumps(settings), time.time(), subject))

    @app.get("/api/integrations")
    def get_integrations(request: Request):
        user = identity(request)
        return public_integrations(current_workspace(request, user)["id"])

    @app.put("/api/integrations/slack")
    def put_slack(request: Request, data: SlackIn):
        user = identity(request, True)
        ws = current_workspace(request, user)
        url = data.url.strip()
        if not integrations.valid_slack_url(url):
            raise HTTPException(422, "Paste the Slack incoming webhook URL (https://hooks.slack.com/services/…)")
        save_integration(ws["id"], "slack", url, {"channel_label": data.channel_label.strip()}, user["subject"])
        return public_integrations(ws["id"])

    @app.post("/api/integrations/slack/test")
    async def test_slack(request: Request):
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            row = integration(c, ws["id"], "slack")
        if not row:
            raise HTTPException(409, "Connect Slack in Settings → Integrations first")
        try:
            await slack.post(row["secret"], {"text": "Strix Console is connected to this channel."})
        except IntegrationError as exc:
            if exc.lasting:  # only what a person must fix marks the card "Needs reconnecting"
                with database() as c:
                    c.execute("UPDATE integrations SET last_error=? WHERE workspace_id=? AND kind='slack'", (str(exc), ws["id"]))
            raise HTTPException(422, str(exc))
        with database() as c:
            c.execute("UPDATE integrations SET last_ok=?, last_error=NULL WHERE workspace_id=? AND kind='slack'", (time.time(), ws["id"]))
        return {"ok": True}

    def linear_refused(exc):
        return HTTPException(422, "Linear rejected the API key" if exc.lasting else str(exc))

    @app.post("/api/integrations/linear/teams")
    async def linear_teams(request: Request, data: LinearKey):
        """The key's teams, and the chosen team's labels; without a key, the workspace's saved one."""
        user = identity(request, True)
        key = (data.api_key or "").strip()
        if not key:
            with database() as c:
                key = ((integration(c, current_workspace(request, user)["id"], "linear") or {}).get("secret") or {}).get("api_key")
        if not key:
            raise HTTPException(422, "Paste a Linear API key")
        try:
            teams = await linear.teams(key)
            labels = (await linear.team_setup(key, data.team_id))["labels"] if data.team_id and any(t["id"] == data.team_id for t in teams) else []
            return {"teams": teams, "labels": labels}
        except IntegrationError as exc:
            raise linear_refused(exc)

    @app.put("/api/integrations/linear")
    async def put_linear(request: Request, data: LinearIn):
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            existing = integration(c, ws["id"], "linear")
        key = (data.api_key or "").strip() or (existing or {}).get("secret", {}).get("api_key")
        if not key:
            raise HTTPException(422, "Paste a Linear API key")
        try:
            team = next((t for t in await linear.teams(key) if t["id"] == data.team_id), None)
            if not team:
                raise HTTPException(422, "Pick one of the key's Linear teams")
            setup = await linear.team_setup(key, team["id"])
        except IntegrationError as exc:
            raise linear_refused(exc)
        label = next((l for l in setup.pop("labels") if l["id"] == data.label_id), None) if data.label_id else None
        old = existing["settings"] if existing else {}
        secret, hook, reason = None, None, ""
        if old.get("webhook_id") and old.get("team_id") == team["id"] and existing["secret"].get("api_key") == key:
            hook, secret = old["webhook_id"], existing["secret"].get("webhook_secret")  # same team, same key: keep the webhook
        else:
            if old.get("webhook_id"):
                with contextlib.suppress(IntegrationError):
                    await linear.delete_webhook(existing["secret"]["api_key"], old["webhook_id"])
            if not hooks_reachable:
                reason = "This Console isn't reachable from the internet, so Linear can't send status changes back"
            else:
                secret = secrets.token_hex(32)
                try:
                    hook = await linear.create_webhook(key, team["id"], f"{hooks_base}/api/integrations/linear/webhook/{ws['id']}", secret)
                except IntegrationError as exc:
                    secret = None
                    reason = ("Linear refused the webhook: the key's owner must be a Linear admin" if exc.lasting or exc.rejected
                              else "Linear was unavailable when connecting; save again to sync status from Linear")
        settings = setup | {"team_id": team["id"], "team_key": team["key"], "team_name": team["name"],
                            "label_id": label and label["id"], "label_name": label and label["name"],
                            "include_steps": data.include_steps, "webhook_id": hook, "one_way_reason": reason}
        save_integration(ws["id"], "linear", {"api_key": key, "webhook_secret": secret}, settings, user["subject"])
        return public_integrations(ws["id"])

    @app.delete("/api/integrations/{kind}")
    async def delete_integration(request: Request, kind: Literal["slack", "linear"]):
        """Disconnect: the secrets are cleared; Linear links stay visible but nothing syncs."""
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            row = integration(c, ws["id"], kind)
        if row and kind == "linear" and row["settings"].get("webhook_id"):
            with contextlib.suppress(IntegrationError):
                await linear.delete_webhook(row["secret"]["api_key"], row["settings"]["webhook_id"])
        with database() as c:
            c.execute("UPDATE integrations SET sealed=NULL, enabled=FALSE, last_error=NULL WHERE workspace_id=? AND kind=?", (ws["id"], kind))
            c.execute("UPDATE integration_outbox SET done_at=?, error='Disconnected' WHERE workspace_id=? AND kind=? AND done_at IS NULL",
                      (time.time(), ws["id"], kind))
        return public_integrations(ws["id"])

    # --- Announcing finished runs (Slack) and Linear issues: queued in integration_outbox, delivered with retries ---
    FAILED = {"failed": "it failed", "timed_out": "it hit the time limit", "interrupted": "the Worker restarted during the run",
              "cancelled": "it was stopped"}
    STATE_TYPE = {"todo": "unstarted", "done": "completed", "canceled": "canceled"}

    def enqueue(c, workspace_id, kind, event, payload):
        now = time.time()
        c.execute("INSERT INTO integration_outbox (workspace_id, kind, event, payload, queued_at, next_try) VALUES (?,?,?,?::jsonb,?,?)",
                  (workspace_id, kind, event, json.dumps(payload), now, 0))

    def run_day(at):
        return time.strftime("%-d %b", time.gmtime(at or time.time()))

    def stop_reason(job):
        """Why a finished run deserves a warning, or None. A person stopping their own run is not one."""
        status = job.get("status")
        if status == "cancelled" and job.get("stopped_by"):
            return None
        if status in FAILED:
            return FAILED[status]
        usage, budget = job.get("usage") or {}, job.get("budget_usd")
        if budget and (usage.get("cost_usd") or 0) >= .97 * float(budget):
            return "it reached the budget"
        return None

    async def notice_release(now=None):
        """Queue one Slack message per workspace with Slack connected when a newer Strix Console release is out.
        Claimed in release_notices, so each version is posted once per workspace, whatever the number of Console copies."""
        st = await update_status()
        if not st.get("available"):
            return
        now = time.time() if now is None else now
        with database() as c:
            for r in c.execute("SELECT workspace_id FROM integrations WHERE kind='slack' AND enabled AND sealed IS NOT NULL").fetchall():
                if c.execute("INSERT INTO release_notices VALUES (?,?,?) ON CONFLICT DO NOTHING RETURNING version",
                             (st["latest"], r["workspace_id"], now)).fetchone():
                    enqueue(c, r["workspace_id"], "slack", "release", {k: st[k] for k in ("latest", "current", "notes_url", "how_to_url")})

    async def notice_runs(now=None):
        """Announce each finished run once per connected integration (claimed in run_notices, so several Console copies
        never announce it twice). Runs from before an integration was connected are never announced."""
        now = time.time() if now is None else now
        with database() as c:
            connected = [dict(r) for r in c.execute("SELECT workspace_id, kind, connected_at, connected_by FROM integrations WHERE enabled AND sealed IS NOT NULL")]
            if not connected:
                return []
            pending = [dict(r) for r in c.execute(
                "SELECT j.job_id, j.created, j.trigger, j.schedule_id, j.started_by, i.kind, i.connected_by, a.workspace_id, "
                "a.name AS application, e.name AS environment, s.name AS schedule FROM job_environments j "
                "JOIN environments e ON e.id=j.environment_id JOIN applications a ON a.id=e.application_id "
                "JOIN integrations i ON i.workspace_id=a.workspace_id AND i.enabled AND i.sealed IS NOT NULL AND j.created >= i.connected_at "
                "LEFT JOIN schedules s ON s.id=j.schedule_id "
                "WHERE NOT EXISTS (SELECT 1 FROM run_notices n WHERE n.job_id=j.job_id AND n.kind=i.kind) ORDER BY j.created LIMIT 200")]
        if not pending:
            return []
        subject = pending[0]["connected_by"]
        with contextlib.suppress(HTTPException):
            await sync_findings(subject)
        jobs = {}
        for jid in dict.fromkeys(p["job_id"] for p in pending):
            try:
                jobs[jid] = (await worker("GET", "/jobs/" + jid, subject)).json()
            except HTTPException as exc:
                jobs[jid] = None if exc.status_code == 404 else "unknown"
        out = []
        for p in pending:
            job = jobs[p["job_id"]]
            stale = now - p["created"] > 7 * 86400
            if job == "unknown" and not stale:
                continue  # the Worker is unavailable: try next tick
            if not isinstance(job, dict) or job.get("status") in (None, "queued", "running"):
                if stale:
                    with database() as c:
                        c.execute("INSERT INTO run_notices VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING", (p["job_id"], p["kind"], p["workspace_id"], "skipped", now))
                continue
            with database() as c:
                ingested = c.execute("SELECT 1 FROM findings_ingested WHERE job_id=?", (p["job_id"],)).fetchone()
                if not ingested and not stale and now - (job.get("ended") or now) < 600:
                    continue  # its findings haven't arrived yet
                if not c.execute("INSERT INTO run_notices VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING job_id",
                                 (p["job_id"], p["kind"], p["workspace_id"], "noticed", now)).fetchone():
                    continue
                announce(c, p, job)
            out.append({"job_id": p["job_id"], "kind": p["kind"]})
        return out

    def announce(c, p, job):
        """Queue what one finished run means for one integration (inside the claiming transaction)."""
        jid, ws = p["job_id"], p["workspace_id"]
        new = [dict(r) for r in c.execute(
            FINDING_SELECT + "WHERE f.workspace_id=? AND (f.first_job=? OR EXISTS (SELECT 1 FROM finding_changes x WHERE x.finding_id=f.id "
            "AND x.job_id=? AND x.kind='reopened'))", (ws, jid, jid))]
        label = f"the run of {run_day(job.get('ended'))} · {p['application']} · {p['environment']}"
        if p["kind"] == "slack":
            source = (p["schedule"] or "Schedule") if p["trigger"] == "schedule" else ("CI: " + (p["schedule"] or "trigger")) if p["trigger"] == "ci" \
                else "started by " + mcp.actor(operator_name(p["started_by"])) if p["trigger"] == "claude" else "manual run by " + operator_name(p["started_by"])
            ctx = {"application": p["application"], "environment": p["environment"], "source": source}
            reason = stop_reason(job)
            payload = {"job_id": jid, "ctx": ctx, "link": f"{base}/app/assessments/{jid}", "reason": reason}
            if new:
                enqueue(c, ws, "slack", "run_new", payload | {"finding_ids": [f["id"] for f in new]})
            elif reason:
                enqueue(c, ws, "slack", "run_failed", payload)
            elif p["trigger"] != "manual":
                open_count = c.execute("SELECT count(*) AS n FROM findings WHERE environment_id=(SELECT environment_id FROM job_environments WHERE job_id=?) "
                                       "AND status='open'", (jid,)).fetchone()["n"]
                enqueue(c, ws, "slack", "run_quiet", payload | {"open_count": open_count})
            return
        linked_ids = {r["finding_id"] for r in c.execute("SELECT finding_id FROM finding_links WHERE finding_id = ANY(?)", ([f["id"] for f in new],))}
        first, rest = integrations.pick_auto([f for f in new if f["id"] not in linked_ids])
        for f in first:
            enqueue(c, ws, "linear", "create", {"finding_id": f["id"], "job_id": jid, "auto": True})
        if rest:
            enqueue(c, ws, "linear", "create_overflow", {"job_id": jid, "finding_ids": [f["id"] for f in rest], "label": label})
        for ch in c.execute("SELECT x.id, x.finding_id, x.kind FROM finding_changes x JOIN finding_links l ON l.finding_id=x.finding_id AND NOT l.unlinked "
                            "WHERE x.job_id=? AND NOT x.done ORDER BY x.id", (jid,)).fetchall():
            if ch["kind"] == "reopened":
                enqueue(c, ws, "linear", "set_state", {"finding_id": ch["finding_id"], "state": "todo", "body": f"Found again in {label}."})
            elif ch["kind"] == "seen_again":
                enqueue(c, ws, "linear", "comment", {"finding_id": ch["finding_id"], "body": f"Seen again in {label}."})
            else:
                enqueue(c, ws, "linear", "comment", {"finding_id": ch["finding_id"], "body": f"Not found in {label}: fix confirmed."})
        c.execute("UPDATE finding_changes SET done=TRUE WHERE job_id=?", (jid,))

    def finding_for(c, workspace_id, finding_id):
        row = c.execute(FINDING_SELECT + "WHERE f.workspace_id=? AND f.id=?", (workspace_id, finding_id)).fetchone()
        return dict(row) if row else None

    async def linear_create(row, ing, finding_id, created_by, job_id=None, relink=False):
        """Open the Linear issue for one finding (once: a finding with a link, even an unlinked one, never gets another
        automatically; a person's relink replaces an unlinked one only once the new issue exists)."""
        st, key = ing["settings"], ing["secret"]["api_key"]
        with database() as c:
            f = finding_for(c, row["workspace_id"], finding_id)
            if not f or c.execute("SELECT 1 FROM finding_links WHERE finding_id=? AND (NOT unlinked OR NOT ?)", (finding_id, relink)).fetchone():
                return None
        steps = None
        if st.get("include_steps"):
            with contextlib.suppress(HTTPException):
                details = (await worker("GET", f"/jobs/{job_id or f['last_job']}/findings-detail", ing["connected_by"])).json().get("findings")
                steps = integrations.steps_from(details, f)
        issue = await linear.create_issue(key, st["team_id"], integrations.issue_title(f),
                                          integrations.issue_body(f, steps, f"{base}/app/findings?open={finding_id}"),
                                          integrations.PRIORITY.get(f.get("severity") or "info", 0), st.get("label_id"))
        with database() as c:
            c.execute("INSERT INTO finding_links (finding_id, workspace_id, issue_id, issue_key, issue_url, team_id, created_by, created, last_state_type) "
                      "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (finding_id) DO UPDATE SET issue_id=excluded.issue_id, issue_key=excluded.issue_key, "
                      "issue_url=excluded.issue_url, team_id=excluded.team_id, created_by=excluded.created_by, created=excluded.created, "
                      "last_state_type=excluded.last_state_type, unlinked=FALSE WHERE finding_links.unlinked",
                      (finding_id, row["workspace_id"], issue["id"], issue["identifier"], issue["url"], st["team_id"], created_by, time.time(), issue["state_type"]))
        return issue

    def slack_message(row):
        p, event = row["payload"], row["event"]
        if event == "release":
            return integrations.slack_release(p["latest"], p["current"], p["notes_url"], p["how_to_url"])
        if event == "schedule_skipped":
            return integrations.slack_schedule_skipped(p["name"], p["reason"], p["link"])
        if event == "claude_change":
            return integrations.slack_claude_change(p["action"], p["what"], p["name"], p["detail"], p["link"])
        if event == "claude_updates":
            return integrations.slack_claude(p["counts"], p["dismissed"], p["link"])
        if event == "schedule_paused":
            return integrations.slack_schedule_paused(p["name"], p["reason"], p["link"])
        if event == "run_quiet":
            return integrations.slack_run_quiet(p["ctx"], p["open_count"], p["link"])
        if event == "run_failed":
            return integrations.slack_run_failed(p["ctx"], p["reason"], p["link"])
        with database() as c:
            new = [dict(r) | {"linear_key": r["issue_key"]} for r in c.execute(
                "SELECT f.id, f.title, f.severity, f.first_seen, l.issue_key, l.created_by FROM findings f "
                "LEFT JOIN finding_links l ON l.finding_id=f.id AND NOT l.unlinked WHERE f.id = ANY(?)", (p["finding_ids"],))]
            over = c.execute("SELECT payload->>'issue_key' AS k, jsonb_array_length(payload->'finding_ids') AS n FROM integration_outbox "
                             "WHERE kind='linear' AND event='create_overflow' AND payload->>'job_id'=? AND payload->>'issue_key' IS NOT NULL", (p["job_id"],)).fetchone()
            opened = c.execute("SELECT count(*) AS n FROM integration_outbox WHERE kind='linear' AND event='create' AND payload->>'job_id'=? "
                               "AND done_at IS NOT NULL AND error IS NULL", (p["job_id"],)).fetchone()["n"]
        note = (f"{opened} issue{'s' if opened != 1 else ''} opened in Linear" + (f", {over['n']} more listed in {over['k']}" if over else "")) if opened or over else None
        if p.get("reason"):
            note = ((note + "\n") if note else "") + f"⚠️ Stopped early: {p['reason']}"
        return integrations.slack_run_new(p["ctx"], new, note, p["link"])

    async def send(row, ing):
        p, event = row["payload"], row["event"]
        if row["kind"] == "slack":
            return await slack.post(ing["secret"], slack_message(row))
        key, st = ing["secret"]["api_key"], ing["settings"]
        if event == "create":
            return await linear_create(row, ing, p["finding_id"], "auto" if p.get("auto") else p.get("by") or "auto", p.get("job_id"), bool(p.get("relink")))
        if event == "create_overflow":
            with database() as c:
                fs = [dict(r) for r in c.execute("SELECT id, title, severity FROM findings WHERE id = ANY(?) ORDER BY severity, first_seen", (p["finding_ids"],))]
            issue = await linear.create_issue(key, st["team_id"], f"[Strix] {len(fs)} more critical/high findings from {p['label']}",
                                              integrations.overflow_body(fs, p["label"], base),
                                              1 if any(f["severity"] == "critical" for f in fs) else 2, st.get("label_id"))
            with database() as c:
                c.execute("UPDATE integration_outbox SET payload = payload || ?::jsonb WHERE id=?", (json.dumps({"issue_key": issue["identifier"]}), row["id"]))
            return
        with database() as c:
            link = c.execute("SELECT * FROM finding_links WHERE finding_id=? AND NOT unlinked", (p["finding_id"],)).fetchone()
            if not link or link["team_id"] != st.get("team_id"):
                return  # unlinked, or an issue of a team this workspace no longer syncs with
            if event == "set_state":  # its echo matches this, so it changes nothing; last_state_type moves only on success
                c.execute("UPDATE finding_links SET pending_state_type=? WHERE finding_id=?", (STATE_TYPE[p["state"]], p["finding_id"]))
        if event == "set_state":
            state_id = st.get({"todo": "todo_state_id", "done": "done_state_id", "canceled": "canceled_state_id"}[p["state"]])
            if state_id:
                await linear.set_state(key, link["issue_id"], state_id)
                with database() as c:
                    c.execute("UPDATE finding_links SET last_state_type=?, pending_state_type=NULL WHERE finding_id=? AND pending_state_type=?",
                              (STATE_TYPE[p["state"]], p["finding_id"], STATE_TYPE[p["state"]]))
        if p.get("body"):
            await linear.comment(key, link["issue_id"], p["body"])

    async def deliver_outbox(now=None):
        """Send what is due, oldest first, Linear before Slack (so a run's message can name its issues). Each row is claimed by bumping its attempts (compare-and-set) and moving its next
        try before sending, so two Console copies never send it twice. A lasting failure stops that integration's queue."""
        now = time.time() if now is None else now
        delivered = 0
        with database() as c:
            due = [dict(r) for r in c.execute("SELECT * FROM integration_outbox WHERE done_at IS NULL ORDER BY kind='slack', id LIMIT 200")]
        held = set()  # each integration's queue goes out in order: an older row waiting or failing holds back the younger ones
        for row in due:
            lane = (row["workspace_id"], row["kind"])
            if lane in held or row["next_try"] > now:
                held.add(lane)
                continue
            first = row["first_try"] or now
            retry_at = integrations.next_try(first, row["attempts"], now)
            with database() as c:
                if retry_at is None:
                    c.execute("UPDATE integration_outbox SET done_at=?, error=? WHERE id=? AND done_at IS NULL",
                              (now, "Gave up after 24 hours: " + (row["error"] or ""), row["id"]))
                    continue  # a passing failure never asks for reconnecting
                claimed = c.execute("UPDATE integration_outbox SET attempts=attempts+1, first_try=?, next_try=? WHERE id=? AND attempts=? AND done_at IS NULL "
                                    "RETURNING *", (first, retry_at, row["id"], row["attempts"])).fetchone()
                ing = integration(c, row["workspace_id"], row["kind"]) if claimed else None
                if claimed and not ing:
                    c.execute("UPDATE integration_outbox SET done_at=?, error='Disconnected' WHERE id=?", (now, row["id"]))
            if not claimed or not ing:
                continue
            try:
                await send(dict(claimed), ing)
            except IntegrationError as exc:
                with database() as c:
                    if exc.lasting:
                        c.execute("UPDATE integration_outbox SET done_at=?, error=? WHERE workspace_id=? AND kind=? AND done_at IS NULL",
                                  (now, str(exc), row["workspace_id"], row["kind"]))
                        c.execute("UPDATE integrations SET last_error=? WHERE workspace_id=? AND kind=?", (str(exc), row["workspace_id"], row["kind"]))
                    else:
                        c.execute("UPDATE integration_outbox SET error=?, done_at=CASE WHEN ? THEN ? ELSE done_at END WHERE id=?",
                                  (str(exc), exc.rejected, now, row["id"]))
                        if not exc.rejected:
                            held.add(lane)
                continue
            except Exception:
                logging.getLogger("strix.integrations").exception("Delivery %s failed", row["id"])
                with database() as c:
                    c.execute("UPDATE integration_outbox SET error='Unexpected error; retrying' WHERE id=?", (row["id"],))
                held.add(lane)
                continue
            with database() as c:
                c.execute("UPDATE integration_outbox SET done_at=?, error=NULL WHERE id=?", (now, row["id"]))
                c.execute("UPDATE integrations SET last_ok=?, last_error=NULL WHERE workspace_id=? AND kind=?", (now, row["workspace_id"], row["kind"]))
            delivered += 1
        with database() as c:
            c.execute("DELETE FROM integration_outbox WHERE done_at < ?", (now - 30 * 86400,))
        return delivered

    app.state.notice_runs = notice_runs
    app.state.notice_release = notice_release
    app.state.deliver_outbox = deliver_outbox

    MOVE = {"fixed": ("done", "Marked fixed in Strix by {who}"), "accepted": ("canceled", "Accepted as a risk in Strix by {who}"),
            "false_positive": ("canceled", "Marked a false positive in Strix by {who}"), "open": ("todo", "Reopened in Strix by {who}")}

    def move_linear(c, workspace_id, finding_id, status, who, note):
        """A person's status change moves the linked issue, unless it is already in that group (so no ping-pong)."""
        link = c.execute("SELECT COALESCE(l.pending_state_type, l.last_state_type) AS last_state_type, l.team_id FROM finding_links l JOIN integrations i ON i.workspace_id=l.workspace_id "
                         "AND i.kind='linear' AND i.enabled AND i.sealed IS NOT NULL AND i.settings->>'team_id'=l.team_id "
                         "WHERE l.finding_id=? AND NOT l.unlinked", (finding_id,)).fetchone()
        state, text = MOVE[status]
        if link and integrations.state_group(link["last_state_type"]) != {"todo": "open"}.get(state, state):
            enqueue(c, workspace_id, "linear", "set_state", {"finding_id": finding_id, "state": state,
                                                             "body": text.format(who=who) + (f": {note}" if note else ".")})

    @app.post("/api/findings/{finding_id}/linear")
    async def create_linear_issue(request: Request, finding_id: str):
        """The Create Linear issue button: sent at once; queued if Linear is briefly unavailable."""
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            f = finding_for(c, ws["id"], finding_id)
            if not f:
                raise HTTPException(404, "Finding not found")
            if f["linear_key"]:
                raise HTTPException(409, f"Already linked to {f['linear_key']}")
            ing = integration(c, ws["id"], "linear")
            if not ing:
                raise HTTPException(409, "Connect Linear in Settings → Integrations first")
        try:  # a person may link a new issue after the old one was deleted in Linear (relink)
            await linear_create({"workspace_id": ws["id"]}, ing, finding_id, user["subject"], relink=True)
        except IntegrationError as exc:
            if exc.lasting or exc.rejected:
                raise HTTPException(422, str(exc))
            with database() as c:
                enqueue(c, ws["id"], "linear", "create", {"finding_id": finding_id, "by": user["subject"], "relink": True})
            return JSONResponse(status_code=202, content={"detail": "Linear is unavailable; the issue will be created when Linear is back"})
        return await finding_detail(request, finding_id, sync=False)

    @app.post("/api/integrations/linear/webhook/{workspace_id}")
    async def linear_webhook(request: Request, workspace_id: str):
        """Linear → Console. Signed with the workspace's webhook secret and at most a minute old; only a person's move of a
        linked issue to another group (open, done, canceled) changes the finding. Our own moves come back as echoes and
        match last_state_type, so they change nothing."""
        raw = await request.body()
        with database() as c:
            ing = integration(c, workspace_id, "linear") if workspace_row(workspace_id) else None
        body = integrations.verify_linear(raw, request.headers.get("linear-signature"), ((ing or {}).get("secret") or {}).get("webhook_secret") or "",
                                          int(time.time() * 1000)) if ing else None
        if body is None:
            raise HTTPException(401, "Invalid signature")
        data, now = body.get("data") or {}, time.time()
        if body.get("type") != "Issue" or not isinstance(data, dict):
            return {"ok": True}
        with database() as c:
            link = c.execute("SELECT * FROM finding_links WHERE workspace_id=? AND issue_id=? AND NOT unlinked", (workspace_id, str(data.get("id")))).fetchone()
            if not link:
                return {"ok": True}
            if body.get("action") == "remove":
                c.execute("UPDATE finding_links SET unlinked=TRUE WHERE finding_id=?", (link["finding_id"],))
                return {"ok": True}
            new_type = str((data.get("state") or {}).get("type") or "")
            if body.get("action") != "update" or not (body.get("updatedFrom") or {}).get("stateId") or not new_type:
                return {"ok": True}
            before, after = integrations.state_group(link["last_state_type"]), integrations.state_group(new_type)
            echo = link["pending_state_type"] and integrations.state_group(link["pending_state_type"]) == after
            c.execute("UPDATE finding_links SET last_state_type=?, pending_state_type=CASE WHEN ? THEN NULL ELSE pending_state_type END "
                      "WHERE finding_id=?", (new_type, bool(echo), link["finding_id"]))
            if echo or before == after:
                return {"ok": True}  # our own move coming back, or a move inside a group
            c.execute("UPDATE finding_links SET pending_state_type=NULL WHERE finding_id=?", (link["finding_id"],))
            actor = str((body.get("actor") or {}).get("name") or "someone")[:80]
            status, note = {"done": ("fixed", f"Closed in Linear by {actor} ({link['issue_key']}); the next run confirms"),
                            "canceled": ("accepted", f"Canceled in Linear by {actor}"),
                            "open": ("open", f"Reopened in Linear by {actor}")}[after]
            c.execute("UPDATE findings SET status=?, status_note=?, status_by=?, status_at=?, confirmed_job=NULL, "
                      "reopened=CASE WHEN ?='open' THEN FALSE ELSE reopened END WHERE id=?",
                      (status, note, "Linear: " + actor, now, status, link["finding_id"]))
            # the latest human action wins: drop Console moves still queued from before it
            c.execute("UPDATE integration_outbox SET done_at=?, error='Superseded by a change in Linear' WHERE kind='linear' AND event='set_state' "
                      "AND done_at IS NULL AND payload->>'finding_id'=? AND queued_at<=?", (now, link["finding_id"], now))
        return {"ok": True}

    def write_status(c, workspace_id, finding_id, status, note, by, name):
        """A person's or Claude's decision on a finding; the linked Linear issue follows. None when it isn't in this workspace."""
        row = c.execute("UPDATE findings SET status=?, status_note=?, status_by=?, status_at=?, confirmed_job=NULL, "
                        "reopened=CASE WHEN ?='open' THEN FALSE ELSE reopened END WHERE id=? AND workspace_id=? RETURNING id",
                        (status, note, by, time.time(), status, finding_id, workspace_id)).fetchone()
        if row:
            move_linear(c, workspace_id, finding_id, status, name, note)
        return row

    @app.put("/api/findings/{finding_id}/status")
    async def set_finding_status(request: Request, finding_id: str, data: FindingStatus):
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            row = write_status(c, ws["id"], finding_id, data.status, data.note.strip(), user["subject"], operator_name(user["subject"]))
        if not row:
            raise HTTPException(404, "Finding not found")
        return await finding_detail(request, finding_id, sync=False)

    @app.get("/api/queue")
    async def queue(request: Request):
        user = identity(request)
        data = (await worker("GET", "/queue", user["subject"])).json()
        for j in data.get("jobs", []):
            ws = workspace_row(j.get("workspace_id") or "")
            j |= {"started_by": operator_name(j["started_by"]), "workspace": ws["name"] if ws else None}
        return data

    @app.post("/api/jobs/{job_id}/archive")
    async def archive(request: Request, job_id: str):
        user = identity(request, True)
        return shared_job((await worker("POST", "/jobs/" + job_id + "/archive", user["subject"])).json())

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(request: Request, job_id: str):
        """Delete an archived, finished assessment for good. The Worker decides whether it may; then the Console forgets its
        environment and persona links. Tracked findings keep their history; their occurrence shows as deleted."""
        user = identity(request, True)
        result = (await worker("DELETE", "/jobs/" + job_id, user["subject"])).json()
        with database() as c:
            c.execute("DELETE FROM job_environments WHERE job_id=?", (job_id,))
            c.execute("DELETE FROM job_personas WHERE job_id=?", (job_id,))
            c.execute("INSERT INTO deleted_jobs VALUES (?,?,?) ON CONFLICT DO NOTHING", (job_id, user["subject"], time.time()))
        return result

    @app.post("/api/jobs/{job_id}/restore")
    async def restore(request: Request, job_id: str):
        user = identity(request, True)
        return shared_job((await worker("POST", "/jobs/" + job_id + "/restore", user["subject"])).json())

    @app.get("/api/jobs/{job_id}/report")
    async def report(request: Request, job_id: str):
        user = identity(request)
        r = await worker("GET", "/jobs/" + job_id + "/report", user["subject"])
        return Response(r.content, media_type="text/markdown", headers={"Content-Disposition": 'attachment; filename="strix-report.md"'})

    # --- MCP: Claude works on this workspace with an access key: findings (0.23.0), setup and runs by level (0.24.0) ---
    def public_mcp(workspace_id):
        now = time.time()
        with database() as c:
            keys = [dict(r) for r in c.execute("SELECT k.*, p.display_name, p.last_sign_in FROM mcp_keys k "
                                               "LEFT JOIN operator_profiles p ON p.subject=k.created_by WHERE k.workspace_id=? AND k.revoked IS NULL "
                                               "ORDER BY k.created, k.id", (workspace_id,))]
            for k in keys:
                runs = k["level"] == "runs"
                k["used"] = round(mcp_spend.used(c, k["id"], now), 4) if runs else None
                k["schedules"] = [r["name"] for r in c.execute("SELECT name FROM schedules WHERE mcp_key_id=? AND enabled ORDER BY lower(name)", (k["id"],))] if runs else []
                k["running"] = len([r for r in mcp_spend.unsettled(c, k["id"]) if not r["ended"]]) if runs else 0
        return {"url": hooks_base + "/mcp", "reachable": hooks_reachable,
                "keys": [{k: r[k] for k in ("id", "name", "hint", "created", "last_used", "created_by", "level", "weekly_limit", "used", "schedules", "running")}
                         | {"created_by_name": r["display_name"] or "Operator", "paused": (r["last_sign_in"] or 0) < now - mcp.AWAY_SECONDS} for r in keys]}

    def check_mcp_access(c, workspace_id, data, key_id=""):
        """The rules for level "runs": a limit, and one such key per workspace, so its limit is all Claude can spend there."""
        if data.level != "runs":
            return None
        if data.weekly_limit is None:
            raise HTTPException(422, "Set a weekly spending limit")
        other = c.execute("SELECT name FROM mcp_keys WHERE workspace_id=? AND level='runs' AND revoked IS NULL AND id<>?", (workspace_id, key_id)).fetchone()
        if other:
            raise HTTPException(409, f"Only one key per workspace can run assessments, and {other['name']} has that access. Change or revoke it first")
        return data.weekly_limit

    @app.post("/api/integrations/mcp/keys")
    def create_mcp_key(request: Request, data: McpKeyIn):
        user = identity(request, True)
        ws = current_workspace(request, user)
        name = " ".join(data.name.split())
        if not name:
            raise HTTPException(422, "Give the key a name, such as Claude")
        key, digest, hint = mcp.new_key()
        with database() as c:
            c.execute("SELECT id FROM workspaces WHERE id=? FOR UPDATE", (ws["id"],))
            if c.execute("SELECT count(*) AS n FROM mcp_keys WHERE workspace_id=? AND revoked IS NULL", (ws["id"],)).fetchone()["n"] >= mcp.KEYS_PER_WORKSPACE:
                raise HTTPException(409, f"At most {mcp.KEYS_PER_WORKSPACE} keys: revoke one you no longer use")
            limit = check_mcp_access(c, ws["id"], data)
            if data.level == "runs" and not data.authorized:
                raise HTTPException(422, MCP_CONFIRM)
            c.execute("INSERT INTO mcp_keys (id, workspace_id, name, key_hash, hint, created_by, created, level, weekly_limit) VALUES (?,?,?,?,?,?,?,?,?)",
                      (uuid.uuid4().hex, ws["id"], name, digest, hint, user["subject"], time.time(), data.level, limit))
        return {"key": key, "url": hooks_base + "/mcp", "integrations": public_integrations(ws["id"])}

    MCP_CONFIRM = "Confirm that you are allowed to have this workspace's allowed hosts tested"

    def end_mcp_runs(c, key, reason):
        """The key can no longer run anything: its schedules leave it, and the ones that are on turn off."""
        c.execute("UPDATE schedules SET mcp_key_id=NULL WHERE mcp_key_id=? AND NOT enabled", (key["id"],))
        for s in c.execute("UPDATE schedules SET enabled=FALSE, next_run=NULL, off_by='person', mcp_key_id=NULL, last_status=?, updated=? "
                           "WHERE mcp_key_id=? RETURNING id", (reason, time.time(), key["id"])).fetchall():
            schedule_event(c, s["id"], "scheduler", "turned_off", reason)

    async def stop_mcp_runs(key_id, subject):
        """Stop what the key has queued or running. One that can't be stopped goes on; the answer says how many."""
        await settle_mcp(key_id)
        with database() as c:
            live = [r for r in mcp_spend.unsettled(c, key_id) if not r["ended"]]
        jobs = [r["job_id"] for r in live if r["job_id"]]
        failed = len(live) - len(jobs)  # started a moment ago, not confirmed yet
        for job_id in jobs:
            try:
                await worker("POST", f"/jobs/{job_id}/cancel", subject)
            except HTTPException as exc:
                failed += exc.status_code != 404
        await settle_mcp(key_id)
        return failed

    @app.put("/api/integrations/mcp/keys/{key_id}/access")
    async def change_mcp_access(request: Request, key_id: str, data: McpAccess):
        """Anyone in the workspace lowers a key's level or limit; only the person it acts as raises them."""
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            c.execute("SELECT id FROM workspaces WHERE id=? FOR UPDATE", (ws["id"],))
            key = c.execute("SELECT * FROM mcp_keys WHERE id=? AND workspace_id=? AND revoked IS NULL FOR UPDATE", (key_id, ws["id"])).fetchone()
            if not key:
                raise HTTPException(404, "Key not found")
            raises = not mcp.allows(key["level"], data.level)
            if (raises or (data.level == key["level"] == "runs" and (data.weekly_limit or 0) > key["weekly_limit"])) and key["created_by"] != user["subject"]:
                raise HTTPException(403, f"Only {operator_name(key['created_by'])} can give this key more access: it acts in their name")
            limit = check_mcp_access(c, ws["id"], data, key_id)
            if data.level == "runs" and raises and not data.authorized:
                raise HTTPException(422, MCP_CONFIRM)
            c.execute("UPDATE mcp_keys SET level=?, weekly_limit=? WHERE id=?", (data.level, limit, key_id))
            ends = key["level"] == "runs" and data.level != "runs"
            if ends:
                end_mcp_runs(c, key, f"Turned off on {time.strftime('%d %b', time.gmtime())}: Claude's key {key['name']} can no longer run assessments")
        failed = await stop_mcp_runs(key_id, user["subject"]) if ends and data.stop_runs else 0
        return public_integrations(ws["id"]) | {"not_stopped": failed}

    @app.delete("/api/integrations/mcp/keys/{key_id}")
    async def revoke_mcp_key(request: Request, key_id: str, stop_runs: bool = False):
        user = identity(request, True)
        ws = current_workspace(request, user)
        with database() as c:
            row = c.execute("UPDATE mcp_keys SET revoked=?, revoked_by=? WHERE id=? AND workspace_id=? AND revoked IS NULL RETURNING *",
                            (time.time(), user["subject"], key_id, ws["id"])).fetchone()
            if not row:
                raise HTTPException(404, "Key not found")
            end_mcp_runs(c, row, f"Turned off on {time.strftime('%d %b', time.gmtime())}: Claude's key {row['name']} was revoked")
        failed = await stop_mcp_runs(key_id, user["subject"]) if stop_runs else 0
        return public_integrations(ws["id"]) | {"not_stopped": failed}

    async def settle_mcp(key_id=None, now=None):
        """Every minute for all keys, and for one key before a start: turn reservations into what the runs cost, and find out
        about starts whose answer never came. Found, the run is tied to its environment; never arrived, it stops counting."""
        now = time.time() if now is None else now
        with database() as c:
            rows = mcp_spend.unsettled(c, key_id)
            subject = c.execute("SELECT created_by FROM mcp_keys WHERE id=?", (rows[0]["key_id"],)).fetchone() if rows else None
        if not subject:
            return
        ids, asked = (",".join(r[k] for r in rows if (k == "job_id") == bool(r["job_id"])) for k in ("job_id", "request_id"))
        try:
            jobs = (await worker("GET", f"/jobs/summary?ids={ids}&request_ids={asked}", subject["created_by"])).json()
        except HTTPException:
            return  # the Worker is away: what was reserved stays reserved
        by_id, by_request = {j["id"]: j for j in jobs}, {j.get("request_id"): j for j in jobs}
        with database() as c:
            for r in rows:
                job = by_id.get(r["job_id"]) if r["job_id"] else by_request.get(r["request_id"])
                if not r["job_id"]:
                    if not job:
                        mcp_spend.release(c, r["request_id"], now - mcp_spend.RELEASE_AFTER)
                        continue
                    link_run(c, r["request_id"], job["id"], late=True)
                mcp_spend.settle(c, r["request_id"], job, now)

    app.state.settle_mcp = settle_mcp

    def mcp_access(request):
        """The key behind a call. Wrong, revoked and paused keys all get the same 401."""
        key = mcp.bearer(request.headers.get("authorization", ""))
        row, now = None, time.time()
        if key.startswith("strix_mcp_") and len(key) < 200:
            with database() as c:
                row = c.execute("SELECT k.*, p.display_name FROM mcp_keys k JOIN workspaces w ON w.id=k.workspace_id JOIN operator_profiles p ON p.subject=k.created_by "
                                "WHERE k.key_hash=? AND k.revoked IS NULL AND p.last_sign_in>=?", (mcp.key_hash(key), now - mcp.AWAY_SECONDS)).fetchone()
        if not row:
            raise HTTPException(401, "Invalid access key", headers={"WWW-Authenticate": 'Bearer realm="Strix Console"'})
        return dict(row)

    def record_mcp_call(access, call):
        """Every call is kept for 30 days and counted: the rate limit holds across Console copies."""
        now = time.time()
        with database() as c:
            c.execute("UPDATE mcp_keys SET last_used=? WHERE id=?", (now, access["id"]))  # also makes one key's calls count one after the other
            if c.execute("SELECT count(*) AS n FROM mcp_calls WHERE key_id=? AND at>?", (access["id"], now - 60)).fetchone()["n"] >= mcp.CALLS_PER_MINUTE:
                raise HTTPException(429, "Too many calls: wait a minute", headers={"Retry-After": "60"})
            c.execute("INSERT INTO mcp_calls (key_id, at, call) VALUES (?,?,?)", (access["id"], now, call))
            c.execute("DELETE FROM mcp_calls WHERE key_id=? AND at<?", (access["id"], now - 30 * 86400))

    def mcp_day(at):
        return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(at)) if at else None

    def mcp_finding(r, ref=None):
        return {k: v for k, v in {
            "id": r["id"], "ref": ref, "title": r["title"], "severity": r["severity"], "status": r["status"], "note": r["status_note"],
            "set_by": status_author(r["status_by"]), "set_at": mcp_day(r["status_at"]), "reopened": r["reopened"] or None,
            "not_found_by_latest_run": True if r["not_found_job"] else None, "application": r["application"], "environment": r["environment"],
            "where": " ".join(x for x in (r["method"], r["endpoint"]) if x), "first_seen": mcp_day(r["first_seen"]), "last_seen": mcp_day(r["last_seen"]),
            "times_seen": r["occurrences"], "last_assessment": r["last_job"], "linear": r.get("linear_key")}.items() if v not in (None, "")}

    async def mcp_job(access, job_id):
        """One of this workspace's assessments. Another workspace's reads exactly like one that doesn't exist."""
        job = None
        if re.fullmatch(r"[a-f0-9]{32}", job_id):
            try:
                job = (await worker("GET", "/jobs/" + job_id, access["created_by"])).json()
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise mcp.ToolError("The scan worker is unavailable: try again in a minute") from None
        if not isinstance(job, dict) or (job.get("workspace_id") or "default") != access["workspace_id"]:
            raise mcp.ToolError("No such assessment in this workspace. Use list_assessments for the ids.")
        return job

    async def mcp_list_assessments(access, args):
        try:
            items = (await worker("GET", "/jobs?archived=false", access["created_by"], workspace=access["workspace_id"])).json()
        except HTTPException:
            raise mcp.ToolError("The scan worker is unavailable: try again in a minute") from None
        items = [j for j in items if (j.get("workspace_id") or "default") == access["workspace_id"]]
        items = sorted(items, key=lambda j: (-(j.get("created") or 0), j["id"]))[:args.get("limit", 20)]
        ids = [j["id"] for j in items]
        links, how = environment_links(ids), trigger_links(ids)
        with database() as c:
            counts = {r["job_id"]: r for r in c.execute("SELECT o.job_id, count(*) AS n, count(*) FILTER (WHERE f.status='open') AS open FROM finding_occurrences o "
                                                        "JOIN findings f ON f.id=o.finding_id WHERE f.workspace_id=? AND o.job_id = ANY(?) GROUP BY o.job_id",
                                                        (access["workspace_id"], ids))}
        out = []
        for j in items:
            link, trigger, ran, n = links.get(j["id"]) or {}, how.get(j["id"]) or {"kind": "manual"}, j.get("run_time") or run_time(j), counts.get(j["id"])
            out.append({k: v for k, v in {
                "id": j["id"], "status": j["status"], "source": trigger["kind"], "schedule": trigger.get("schedule_name"),
                "application": link.get("application"), "environment": link.get("name"), "targets": j.get("targets") or [j.get("target")],
                "started": mcp_day(ran["started"]), "ended": mcp_day(ran["ended"]), "duration": None if ran["seconds"] is None else duration_text(ran["seconds"]),
                "findings": n["n"] if n else 0, "open_findings": n["open"] if n else 0}.items() if v not in (None, "")})
        data = {"assessments": out}
        return mcp.as_text(data), data

    async def mcp_get_report(access, args):
        job = await mcp_job(access, args["assessment_id"])
        if job.get("status") in ("queued", "running"):
            raise mcp.ToolError("This assessment is still running: its report is ready when it ends")
        text = compose(*await report_data(access["created_by"], access["workspace_id"], job), include_meta=True)
        text, total = mcp.part_of(text, args.get("part", 1))
        part = args.get("part", 1)
        more = f"\n\n[Part {part} of {total}.{f' Call get_report again with part {part + 1}.' if part < total else ''}]" if total > 1 else ""
        return (mcp.EVIDENCE + "\n[Record results with update_findings, using the id in each finding's Reference row.]\n\n" + text + more), None

    async def mcp_list_findings(access, args):
        refs, job = {}, args.get("assessment_id")
        if job:
            await mcp_job(access, job)
        await sync_findings(access["created_by"])
        rows = tracked_findings(access["workspace_id"], None, args.get("status"), args.get("severity"), job=job)
        if job:
            refs = report_refs(job_tracked(access["workspace_id"], job))
            rows.sort(key=lambda r: int(refs.get(r["id"], "F-999999")[2:]))
        offset, limit = args.get("offset", 0), args.get("limit", 100)
        data = {"total": len(rows), "findings": [mcp_finding(r, refs.get(r["id"])) for r in rows[offset:offset + limit]]}
        if offset + limit < len(rows):
            data["next_offset"] = offset + limit
        return mcp.as_text(data), data

    async def mcp_get_finding(access, args):
        await sync_findings(access["created_by"])
        rows = tracked_findings(access["workspace_id"], args["finding_id"])
        if not rows:
            raise mcp.ToolError("No such finding in this workspace. Use list_findings for the ids.")
        r = rows[0]
        try:  # reproduction steps stay with the run on the Worker
            details = (await worker("GET", "/jobs/" + r["last_job"] + "/findings-detail", access["created_by"])).json().get("findings")
        except HTTPException:
            details = None
        seen = job_tracked(access["workspace_id"], r["last_job"])
        data = {"finding": mcp_finding(r, report_refs(seen).get(r["id"]))}
        return mcp.as_text(data) + "\n\n" + one_finding(seen, details, r["id"]), data

    async def mcp_update_findings(access, args):
        """Each update stands alone: a wrong one is returned with its reason and the others still count."""
        ws_id, who = access["workspace_id"], mcp.actor(access["display_name"])
        updated, unchanged, rejected, dismissed = [], [], [], []
        with database() as c:
            for u in args["updates"]:
                try:
                    finding_id, status, note = mcp.check_update(u)
                    row = c.execute("SELECT id, title, status, status_note, status_by FROM findings WHERE id=? AND workspace_id=? FOR UPDATE", (finding_id, ws_id)).fetchone()
                    if not row:
                        raise mcp.ToolError("No such finding in this workspace")
                    if row["status"] in ("accepted", "false_positive") and not tracked.set_by_ai(row["status_by"]):
                        raise mcp.ToolError("A person decided this one (" + {"accepted": "accepted risk", "false_positive": "false positive"}[row["status"]]
                                            + "): ask them to change it in the Console")
                except mcp.ToolError as exc:
                    rejected.append({"finding_id": str(u.get("finding_id") if isinstance(u, dict) else "")[:80], "reason": str(exc)})
                    continue
                if row["status"] == status and (row["status_note"] or "") == note:
                    unchanged.append(finding_id)
                    continue
                write_status(c, ws_id, finding_id, status, note, who, who)
                updated.append({"finding_id": finding_id, "title": row["title"], "status": status})
                if status == "false_positive":
                    dismissed.append(row["title"])
            if updated and integration(c, ws_id, "slack"):
                counts = {s: sum(1 for x in updated if x["status"] == s) for s in ("fixed", "false_positive", "open")}
                enqueue(c, ws_id, "slack", "claude_updates", {"counts": counts, "dismissed": dismissed, "link": f"{base}/app/findings"})
        data = {"updated": updated, "unchanged": unchanged, "rejected": rejected}
        return mcp.as_text(data), data

    # Setup (level "setup"): the UI's own save functions, for the key's workspace, changing only the fields that were sent.
    SETUP_PAGE = "/app/applications"

    def mcp_key(c, access, level):
        """The key as it is now, locked: revoking or lowering it waits for this change, or this change is refused."""
        key = c.execute("SELECT * FROM mcp_keys WHERE id=? AND revoked IS NULL FOR UPDATE", (access["id"],)).fetchone()
        if not key or not mcp.allows(key["level"], level):
            raise mcp.ToolError("This key's access was just changed in the Console: ask the team")
        return key

    def mcp_row(c, access, table, object_id, what, join=""):
        """A row of this key's workspace, locked. Another workspace's reads exactly like one that doesn't exist."""
        row = c.execute(f"SELECT t.* FROM {table} t {join} WHERE t.id=? AND {'a' if join else 't'}.workspace_id=? FOR UPDATE OF t", (object_id, access["workspace_id"])).fetchone()
        if not row:
            raise mcp.ToolError(f"{what} not found. get_setup lists the ids.")
        return dict(row)

    OF_ENVIRONMENT = "JOIN applications a ON a.id=t.application_id"

    def required_to_create(args, what, *names):
        for n in names:
            if args.get(n) in (None, "", []):
                raise mcp.ToolError(f"{n} is required to create {what}")

    def log_change(c, access, action, kind, object_id, name, old=None, new=None):
        """What people see under Recent changes; only fields that differ are kept."""
        fields = [k for k in new or {} if old is None or old.get(k) != new[k]]
        pick = lambda d: json.dumps({k: d.get(k) for k in fields}) if d is not None and fields else None
        c.execute("INSERT INTO mcp_changes (key_id, workspace_id, at, action, kind, object_id, name, old, new) VALUES (?,?,?,?,?,?,?,?::jsonb,?::jsonb)",
                  (access["id"], access["workspace_id"], time.time(), action, kind, object_id, name, pick(old), pick(new)))

    def tell_slack(c, access, action, what, name, detail, link):
        if integration(c, access["workspace_id"], "slack"):
            enqueue(c, access["workspace_id"], "slack", "claude_change", {"action": action, "what": what, "name": name, "detail": detail, "link": base + link})

    def mcp_saved(kind, item, saved, **more):
        data = {"saved": saved, kind: item, "link": base + SETUP_PAGE} | {k: v for k, v in more.items() if v}
        return mcp.as_text(data), data

    def plan_view(r, short=False):
        cfg = r["config"] or {}
        text = cfg.get("instructions") or ""
        out = {"id": r["id"], "name": r["name"], "goal": cfg.get("goal"), "depth": cfg.get("mode"), "budget_usd": cfg.get("budget_usd"),
               "timeout_minutes": cfg.get("timeout_minutes"), "max_steps": cfg.get("max_turns"), "skills": cfg.get("skills") or [],
               "use_history": cfg.get("use_history", True), "instructions": text[:500] if short else text}
        if short and len(text) > 500:
            out["instructions_cut"] = "Call get_setup with this plan_id for the full text"
        if cfg.get("repository"):
            out["people_only"] = "Uses a GitHub repository: only a person can change or run it"
        return out

    def schedule_view(r, names, access):
        """A schedule as Claude sees it, with what it may do with it."""
        days = list(mcp.WEEKDAYS) if r["cadence"] == "daily" else [mcp.WEEKDAYS[d] for d in r["days"]] if r["cadence"] == "weekly" else []
        out = {"id": r["id"], "name": r["name"], "environment_id": r["environment_id"], "plan_id": r["plan_id"], "targets": r["targets"],
               "persona_ids": r["persona_ids"], "days": days, "time": r["time_of_day"] if days else None, "timezone": r["timezone"] if days else None,
               "from_ci": True if r["cadence"] == "ci" or r["token_hash"] else None, "on": r["enabled"], "status": r["last_status"],
               "next_run": mcp_day(r["next_run"]), "owner": names.get(r["owner"], "an operator"), "last_assessment": r["last_job"],
               "counts_towards_weekly_limit": True if r["mcp_key_id"] == access["id"] else None,
               "people_only": None if r["owner"] == access["created_by"] and r["cadence"] != "ci" and not r["token_hash"] else "You can read it and turn it off"}
        return {k: v for k, v in out.items() if v is not None}

    async def mcp_get_setup(access, args):
        ws_id = access["workspace_id"]
        try:
            skills = (await worker("GET", "/strix/skills", access["created_by"])).json()
        except HTTPException:
            skills = []
        if access["level"] == "runs":
            await settle_mcp(access["id"])
        with database() as c:
            apps = c.execute("SELECT id, name, description FROM applications WHERE workspace_id=? ORDER BY lower(name), id", (ws_id,)).fetchall()
            envs = c.execute(f"SELECT t.id, t.name, t.targets, t.application_id FROM environments t {OF_ENVIRONMENT} WHERE a.workspace_id=? ORDER BY t.created, t.id", (ws_id,)).fetchall()
            people = c.execute("SELECT id, name, role, environment_id FROM personas WHERE workspace_id=? AND environment_id IS NOT NULL ORDER BY name, id", (ws_id,)).fetchall()
            plans = c.execute("SELECT * FROM assessment_plans WHERE workspace_id=? ORDER BY lower(name), id", (ws_id,)).fetchall()
            timed = c.execute("SELECT * FROM schedules WHERE workspace_id=? ORDER BY lower(name), id", (ws_id,)).fetchall()
            names = {r["subject"]: r["display_name"] for r in c.execute("SELECT subject, display_name FROM operator_profiles")}
            spent = mcp_spend.used(c, access["id"]) if access["level"] == "runs" else 0
        long = sum(len((p["config"] or {}).get("instructions") or "") for p in plans if p["id"] != args.get("plan_id")) > 40_000
        limits = {"budget_usd_per_assessment": budgets(access["created_by"])["ceiling_budget"], "timeout_minutes": max_scan_minutes(), "max_steps": max_agent_turns()}
        if access["level"] == "runs":
            limits["weekly"] = weekly_view(access["weekly_limit"], spent)
        data = {"applications": [dict(a) | {"environments": [
                    {"id": e["id"], "name": e["name"], "targets": e["targets"],
                     "personas": [{k: p[k] for k in ("id", "name", "role")} for p in people if p["environment_id"] == e["id"]]}
                    for e in envs if e["application_id"] == a["id"]]} for a in apps],
                "plans": [plan_view(p, short=long and p["id"] != args.get("plan_id")) for p in plans],
                "schedules": [schedule_view(r, names, access) for r in timed],
                "allowed_hosts": workspace_hosts(ws_id), "limits": limits, "skills_available": skills}
        return mcp.as_text(data), data

    def weekly_view(limit, spent):
        return {"limit_usd": limit, "used_usd": round(spent, 2), "left_usd": round(max(0, limit - spent), 2)}

    async def mcp_save_application(access, args):
        object_id = args.get("application_id")
        if not object_id:
            required_to_create(args, "an application", "name")
        with database() as c:
            mcp_key(c, access, "setup")
            old = mcp_row(c, access, "applications", object_id, "Application") if object_id else None
            before = {"name": old["name"], "description": old["description"] or ""} if old else None
            data = ApplicationIn(**((before or {}) | {k: args[k] for k in ("name", "description") if k in args}))
            item = put_application(c, access["created_by"], access["workspace_id"], data, object_id)
            after = {"name": item["name"], "description": item["description"]}
            if before == after:
                return mcp_saved("application", item, "unchanged")
            log_change(c, access, "changed" if old else "created", "application", item["id"], item["name"], before, after)
        return mcp_saved("application", item, "changed" if old else "created")

    async def mcp_save_environment(access, args):
        object_id, user = args.get("environment_id"), {"subject": access["created_by"]}
        if not object_id:
            required_to_create(args, "an environment", "application_id", "name", "targets")
        with database() as c:
            mcp_key(c, access, "setup")
            old = mcp_row(c, access, "environments", object_id, "Environment", OF_ENVIRONMENT) if object_id else None
            if old and args.get("application_id") not in (None, old["application_id"]):
                raise mcp.ToolError("An environment stays with its application: leave application_id out")
            parent = old["application_id"] if old else mcp_row(c, access, "applications", args["application_id"], "Application")["id"]
            before = {"name": old["name"], "targets": old["targets"]} if old else None
            data = EnvironmentIn(**((before or {}) | {k: args[k] for k in ("name", "targets") if k in args}))
            targets = check_environment(user, data, access["workspace_id"]) if "targets" in args else old["targets"]
            item = put_environment(c, parent, data, targets, object_id)
            after = {"name": item["name"], "targets": targets}
            if before == after:
                return mcp_saved("environment", item, "unchanged")
            log_change(c, access, "changed" if old else "created", "environment", item["id"], item["name"], before, after)
            gone = set(before["targets"]) - set(targets) if old else set()
            stuck = [s["name"] for s in c.execute("SELECT name, targets FROM schedules WHERE environment_id=? AND enabled ORDER BY name", (item["id"],)) if gone & set(s["targets"])]
        note = f"Schedules that use a removed URL pause at their next run: {', '.join(stuck)}" if stuck else None
        return mcp_saved("environment", item, "changed" if old else "created", note=note)

    PLAN_FIELDS = {"goal": "goal", "depth": "mode", "budget_usd": "budget_usd", "timeout_minutes": "timeout_minutes", "max_steps": "max_turns",
                   "skills": "skills", "instructions": "instructions", "use_history": "use_history"}

    async def mcp_save_plan(access, args):
        object_id, who = args.get("plan_id"), mcp.actor(access["display_name"])
        if not object_id:
            required_to_create(args, "a plan", "name")
        sent = {field: args[k] for k, field in PLAN_FIELDS.items() if k in args}
        if sent.get("skills"):
            if any(not re.fullmatch(r"[a-z0-9_]+/[a-z0-9_]+", x) for x in sent["skills"]):
                raise mcp.ToolError("Skills are named <category>/<name>: take them from skills_available in get_setup")
            with contextlib.suppress(HTTPException):  # the Worker checks them again at the start
                known = (await worker("GET", "/strix/skills", access["created_by"])).json()
                if unknown := [x for x in sent["skills"] if x not in known]:
                    raise mcp.ToolError(f"Unknown skill {unknown[0]}: take them from skills_available in get_setup")
        if "instructions" in sent and SAFETY.strip() not in sent["instructions"]:
            sent["instructions"] = sent["instructions"].strip() + SAFETY
            if len(sent["instructions"]) > 8000:
                raise mcp.ToolError(f"instructions is too long: at most {8000 - len(SAFETY)} characters, because the rules of engagement are added")
        with database() as c:
            key = mcp_key(c, access, "setup")
            old = mcp_row(c, access, "assessment_plans", object_id, "Assessment plan") if object_id else None
            if old and (old["config"] or {}).get("repository"):
                raise mcp.ToolError("This plan uses a GitHub repository: only a person can change or run it")
            if old:
                config = old["config"]
            else:
                goal = PLAN_GOALS[sent.get("goal", "full")]
                config = {"goal": "full", "mode": goal["mode"], "budget_usd": budgets(access["created_by"])["default_budget"], "timeout_minutes": min(goal["minutes"], max_scan_minutes()),
                          "max_turns": min(goal["turns"], max_agent_turns()), "skills": goal["skills"], "instructions": (goal["instructions"] + SAFETY).strip()}
            data = PlanIn(name=args.get("name", old["name"] if old else ""), run_config=RunConfig(**(config | sent)))
            check_plan(data.run_config)
            before = {"name": old["name"]} | RunConfig(**old["config"]).model_dump() if old else None
            after = {"name": data.name.strip()} | data.run_config.model_dump()
            if before == after:
                return mcp_saved("plan", plan_view(old), "unchanged")
            row = put_plan(c, who, access["workspace_id"], data, object_id)
            mine, review = schedules_after_edit(c, key, old, row) if old else ([], [])
            log_change(c, access, "changed" if old else "created", "plan", row["id"], row["name"], before, after)
        ceiling = budgets(access["created_by"])["ceiling_budget"]
        note = f"Its budget is above {access['display_name']}'s ceiling of ${ceiling:.2f}, so this key can't run it" if data.run_config.budget_usd > ceiling + 1e-9 else None
        return mcp_saved("plan", plan_view(row), "changed" if old else "created", schedules_going_on=mine, schedules_to_review=review, note=note)

    def schedules_after_edit(c, key, old, new):
        """After Claude edits a plan, the key owner's own schedules go on with it, under the key ("runs" only). All others pause
        at their next run, as after a person's edit. One where an earlier edit still waits for its owner always does."""
        c.execute("UPDATE schedules SET plan_edit_key=NULL WHERE plan_id=? AND plan_edit_key<>? AND plan_seen<?-1e-6", (new["id"], key["id"], old["updated"]))
        c.execute("UPDATE schedules SET plan_edit_key=? WHERE plan_id=? AND (plan_seen>=?-1e-6 OR plan_edit_key=?)", (key["id"], new["id"], old["updated"], key["id"]))
        mine = []
        if key["level"] == "runs":
            mine = c.execute("UPDATE schedules SET plan_seen=?, plan_edit_key=NULL, mcp_key_id=? WHERE plan_id=? AND enabled AND owner=? AND cadence<>'ci' "
                             "AND token_hash IS NULL AND plan_edit_key=? RETURNING id, name", (new["updated"], key["id"], new["id"], key["created_by"], key["id"])).fetchall()
        review = c.execute("SELECT s.id, s.name, p.display_name FROM schedules s LEFT JOIN operator_profiles p ON p.subject=s.owner WHERE s.plan_id=? AND s.enabled "
                           "AND s.plan_seen<?-1e-6 ORDER BY lower(s.name), s.id", (new["id"], new["updated"])).fetchall()
        return [dict(r) for r in mine], [{"id": r["id"], "name": r["name"], "owner": r["display_name"] or "an operator"} for r in review]

    async def mcp_turn_off_schedule(access, args):
        with database() as c:
            mcp_key(c, access, "setup")
            row = mcp_row(c, access, "schedules", args["schedule_id"], "Schedule")
            if not row["enabled"]:  # who or what turned it off stays on record: that decides who may turn it on
                return mcp_saved("schedule", {"id": row["id"], "name": row["name"], "on": False}, "unchanged", note="It was already off: " + (row["last_status"] or "turned off"))
            who = mcp.actor(access["display_name"])
            c.execute("UPDATE schedules SET enabled=FALSE, next_run=NULL, last_status=?, updated=?, off_by=? WHERE id=?",
                      (f"Turned off by {who} on {time.strftime('%d %b', time.gmtime())}", time.time(), "key:" + access["id"], row["id"]))
            schedule_event(c, row["id"], who, "turned_off")
            log_change(c, access, "turned_off", "schedule", row["id"], row["name"])
            tell_slack(c, access, "turned off", "schedule", row["name"], "", SETUP_PAGE)
        return mcp_saved("schedule", {"id": row["id"], "name": row["name"], "on": False}, "turned off")

    # Runs (level "runs"): start, follow and stop assessments, and keep schedules, within the key's weekly limit.
    def schedule_fields(c, r):
        """A schedule as people read it, for the change log."""
        plan = c.execute("SELECT name FROM assessment_plans WHERE id=?", (r["plan_id"],)).fetchone()
        people = c.execute("SELECT name FROM personas WHERE id = ANY(?) ORDER BY name", (r["persona_ids"],)).fetchall()
        days = "Every day" if r["cadence"] == "daily" else ", ".join(mcp.WEEKDAYS[d].capitalize() for d in r["days"])
        return {"name": r["name"], "plan": plan["name"] if plan else "", "targets": r["targets"], "personas": [p["name"] for p in people],
                "when": f"{days} at {r['time_of_day']} ({r['timezone']})"}

    def changeable_schedule(c, access, schedule_id):
        """The key owner's own timed schedule; anything else Claude can only read and turn off."""
        row = mcp_row(c, access, "schedules", schedule_id, "Schedule")
        if row["owner"] != access["created_by"]:
            raise mcp.ToolError(f"This schedule belongs to {owner_user(row['owner'])['name']}: only they can change it or turn it on")
        if row["cadence"] == "ci" or row["token_hash"]:
            raise mcp.ToolError("This schedule can be started from CI: only a person can change it or turn it on")
        return row

    def plan_waits(c, access, row):
        """Someone else's plan edit its owner hasn't reviewed; saving or turning on would accept it."""
        plan = c.execute("SELECT * FROM assessment_plans WHERE id=?", (row["plan_id"],)).fetchone()
        if plan and plan["updated"] > row["plan_seen"] + 1e-6 and row["plan_edit_key"] != access["id"]:
            raise mcp.ToolError(f"Its plan {plan['name']} was changed and waits for review: {access['display_name']} can review it and turn the schedule on in the Console")
        return plan

    def budget_note(access, plan, what):
        budget, ceiling = float((plan["config"] or {}).get("budget_usd") or 0), budgets(access["created_by"])["ceiling_budget"]
        if budget > min(ceiling, access["weekly_limit"]) + 1e-9:
            return f"{what} may spend ${budget:.2f}, above the {'weekly limit of $%.2f' % access['weekly_limit'] if budget > access['weekly_limit'] else 'ceiling of $%.2f' % ceiling}: its runs won't start until its plan's budget is lower"
        return None

    async def mcp_save_schedule(access, args):
        object_id = args.get("schedule_id")
        if not object_id:
            required_to_create(args, "a schedule", "environment_id", "name", "plan_id", "days", "time")
        with database() as c:
            access = access | dict(mcp_key(c, access, "runs"))
            old = changeable_schedule(c, access, object_id) if object_id else None
            own_edit = False  # this key's plan edit still waits: saving accepts it, so the schedule goes under the key
            if old:
                plan = plan_waits(c, access, old)
                own_edit = bool(plan and plan["updated"] > old["plan_seen"] + 1e-6)
                if args.get("environment_id") not in (None, old["environment_id"]):
                    raise mcp.ToolError("A schedule stays with its application and environment: create a new one for another environment")
            env = mcp_row(c, access, "environments", old["environment_id"] if old else args["environment_id"], "Environment", OF_ENVIRONMENT) | {"workspace_id": access["workspace_id"]}
            mine = [r["id"] for r in c.execute("SELECT id FROM personas WHERE environment_id=? ORDER BY name, id LIMIT 10", (env["id"],))]
            base_rule = {k: old[k] for k in ("name", "plan_id", "targets", "persona_ids", "cadence", "days", "time_of_day", "timezone")} if old \
                else {"targets": env["targets"], "persona_ids": mine, "timezone": "UTC"}
            sent = {field: args[k] for k, field in {"name": "name", "plan_id": "plan_id", "targets": "targets", "persona_ids": "persona_ids",
                                                    "time": "time_of_day", "timezone": "timezone"}.items() if k in args}
            if "days" in args:
                days = sorted({mcp.WEEKDAYS.index(d) for d in args["days"]})
                sent |= {"cadence": "daily", "days": []} if len(days) == 7 else {"cadence": "weekly", "days": days}
            before = schedule_fields(c, old) if old else None
            row = put_schedule(c, access["created_by"], env, ScheduleIn(**(base_rule | sent)), old, access["id"])
            after = schedule_fields(c, row)
            names = {access["created_by"]: access["display_name"]}
            if old and old["off_by"] == "plan" and old["plan_edit_key"] == access["id"]:  # it may turn it on again after this save
                c.execute("UPDATE schedules SET off_by=? WHERE id=?", ("key:" + access["id"], old["id"]))
            if before == after and not own_edit:
                c.execute("UPDATE schedules SET mcp_key_id=? WHERE id=?", (old["mcp_key_id"], old["id"]))
                return mcp_saved("schedule", schedule_view(dict(row) | {"mcp_key_id": old["mcp_key_id"]}, names, access), "unchanged")
            action = "changed" if old else "created"
            schedule_event(c, row["id"], mcp.actor(access["display_name"]), "edited", None if old else "created")
            log_change(c, access, action, "schedule", row["id"], row["name"], before, after)
            tell_slack(c, access, action, "schedule", row["name"], f"{after['when']}, plan {after['plan']}", SETUP_PAGE)
            plan = c.execute("SELECT * FROM assessment_plans WHERE id=?", (row["plan_id"],)).fetchone()
        return mcp_saved("schedule", schedule_view(row, names, access), action, note=budget_note(access, plan, "A run"))

    async def mcp_turn_on_schedule(access, args):
        with database() as c:
            access = access | dict(mcp_key(c, access, "runs"))
            row = changeable_schedule(c, access, args["schedule_id"])
            names = {access["created_by"]: access["display_name"]}
            if row["enabled"]:
                return mcp_saved("schedule", schedule_view(row, names, access), "unchanged", note="It was already on")
            plan = plan_waits(c, access, row)
            if not plan or not (row["off_by"] == "key:" + access["id"] or (row["off_by"] == "plan" and row["plan_edit_key"] == access["id"])):
                raise mcp.ToolError(f"This key didn't turn it off ({row['last_status'] or 'turned off'}): ask {access['display_name']} to turn it on in the Console")
            row = turn_on(c, row, plan, access["id"])
            schedule_event(c, row["id"], mcp.actor(access["display_name"]), "resumed")
            log_change(c, access, "turned_on", "schedule", row["id"], row["name"])
            tell_slack(c, access, "turned on", "schedule", row["name"], schedule_fields(c, row)["when"], SETUP_PAGE)
        return mcp_saved("schedule", schedule_view(row, names, access), "turned on", note=budget_note(access, plan, "A run"))

    def run_started(access, job_id, request):
        with database() as c:
            data = {"started": True, "assessment": {"id": job_id, "name": run_name(c, request["environment_id"]), "plan": request["plan_name"], "budget_usd": request["budget_usd"]},
                    "weekly": weekly_view(access["weekly_limit"], mcp_spend.used(c, access["id"])), "link": f"{base}/app/assessments/{job_id}"}
        return mcp.as_text(data), data

    async def mcp_start_assessment(access, args):
        env_id, user = args["environment_id"], {"subject": access["created_by"], "name": access["display_name"]}
        LOST = "SELECT * FROM mcp_runs WHERE key_id=? AND environment_id=? AND schedule_id IS NULL AND active AND ended IS NULL AND job_id IS NULL"
        with database() as c:
            access = access | dict(mcp_key(c, access, "runs"))
            env = mcp_row(c, access, "environments", env_id, "Environment", OF_ENVIRONMENT)
            plan = mcp_row(c, access, "assessment_plans", args["plan_id"], "Assessment plan")
            mine = [r["id"] for r in c.execute("SELECT id FROM personas WHERE environment_id=? ORDER BY name, id LIMIT 10", (env_id,))]
            lost = c.execute(LOST, (access["id"], env_id)).fetchone()
        wanted = {"plan_id": plan["id"], "targets": list(dict.fromkeys(args.get("targets", env["targets"]))), "persona_ids": list(dict.fromkeys(args.get("persona_ids", mine)))}
        await settle_mcp(access["id"])
        with database() as c:
            if lost and all(lost["request"][k] == v for k, v in wanted.items()):
                found = c.execute("SELECT * FROM mcp_runs WHERE request_id=? AND job_id IS NOT NULL", (lost["request_id"],)).fetchone()
                if found:  # this call repeats a start whose answer got lost: here is that assessment
                    return run_started(access, found["job_id"], found["request"])
            recent = [r["job_id"] for r in c.execute("SELECT job_id FROM job_environments WHERE environment_id=? ORDER BY created DESC LIMIT 50", (env_id,))]
        if recent:
            states = (await worker("GET", "/jobs/summary?ids=" + ",".join(recent), access["created_by"])).json()
            if busy := next((j["id"] for j in states if j["status"] in mcp_spend.LIVE), None):
                raise mcp.ToolError(ENVIRONMENT_BUSY + busy)
        try:
            result = await run_environment_core(user, env_id, RunIn(**wanted), trigger="claude", key_id=access["id"])
        except mcp_spend.OverLimit as exc:
            raise mcp.ToolError(f"Not started: {exc}") from None
        except HTTPException as exc:
            if getattr(exc, "unconfirmed", False):
                raise mcp.ToolError("The scan worker didn't answer in time, so it isn't certain that this started. Call start_assessment again with the same arguments: it won't start a second one") from None
            raise
        with database() as c:
            request = c.execute("SELECT request FROM mcp_runs WHERE job_id=?", (result["id"],)).fetchone()["request"]
        return run_started(access, result["id"], request)

    async def mcp_get_assessment(access, args):
        job = await mcp_job(access, args["assessment_id"])
        live, ran = job.get("status") in mcp_spend.LIVE, job.get("run_time") or run_time(job)
        progress = (await worker("GET", f"/jobs/{job['id']}/progress", access["created_by"])).json()
        counts = {k: v for k, v in (progress.get("findings") or {}).items() if v}
        if not live:
            await sync_findings(access["created_by"])
            with database() as c:
                if c.execute("SELECT 1 FROM findings_ingested WHERE job_id=?", (job["id"],)).fetchone():
                    counts = {r["severity"]: r["n"] for r in c.execute("SELECT f.severity, count(*) AS n FROM finding_occurrences o JOIN findings f ON f.id=o.finding_id "
                                                                       "WHERE o.job_id=? AND f.workspace_id=? GROUP BY f.severity", (job["id"], access["workspace_id"]))}
        link, trigger = environment_links([job["id"]]).get(job["id"]) or {}, trigger_links([job["id"]]).get(job["id"]) or {"kind": "manual"}
        item = {"id": job["id"], "status": job["status"], "phase": progress.get("phase") if live else None, "source": trigger["kind"], "schedule": trigger.get("schedule_name"),
                "application": link.get("application"), "environment": link.get("name"), "started": mcp_day(ran["started"]), "ended": mcp_day(ran["ended"]),
                "duration": None if ran["seconds"] is None else duration_text(ran["seconds"]), "time_limit_minutes": job.get("timeout_minutes"),
                "steps": len(progress.get("steps") or []) or None, "agents": len(progress.get("agents") or []) or None,
                "last_activity": mcp_day(progress.get("last_activity")) if live else None, "spent_usd": (job.get("usage") or {}).get("cost_usd"),
                "budget_usd": job.get("budget_usd"), "findings": counts}
        with database() as c:
            own = c.execute("SELECT budget_usd FROM mcp_runs WHERE job_id=?", (job["id"],)).fetchone()
        if item["budget_usd"] is None and own:
            item["budget_usd"] = own["budget_usd"]
        data = {"assessment": {k: v for k, v in item.items() if v is not None}, "link": f"{base}/app/assessments/{job['id']}"}
        return mcp.as_text(data), data

    async def mcp_stop_assessment(access, args):
        job = await mcp_job(access, args["assessment_id"])
        with database() as c:
            mcp_key(c, access, "runs")
            run = c.execute("SELECT * FROM mcp_runs WHERE key_id=? AND job_id=?", (access["id"], job["id"])).fetchone()
        if not run:
            raise mcp.ToolError("Only an assessment that this key or one of its schedules started can be stopped. A person can stop this one in the Console")
        data = {"assessment": {"id": job["id"], "status": job["status"]}, "link": f"{base}/app/assessments/{job['id']}"}
        if job["status"] not in mcp_spend.LIVE:
            data["note"] = "It had already ended"
            return mcp.as_text(data), data
        after = (await worker("POST", f"/jobs/{job['id']}/cancel", access["created_by"])).json()
        with database() as c:
            name = run_name(c, run["environment_id"])
            log_change(c, access, "stopped", "assessment", job["id"], name)
            tell_slack(c, access, "stopped", "assessment", name, "", "/app/assessments/" + job["id"])
        await settle_mcp(access["id"])
        data["assessment"]["status"] = after.get("status")
        return mcp.as_text(data), data

    FIELD_LABEL = {"name": "Name", "description": "Description", "targets": "Targets", "goal": "Goal", "mode": "Depth", "budget_usd": "Budget",
                   "timeout_minutes": "Time limit", "max_turns": "Steps per agent", "skills": "Skills", "instructions": "Instructions",
                   "use_history": "Use of history", "plan": "Plan", "personas": "Personas", "when": "When", "llm_connection_id": "Model"}

    def change_text(field, value):
        if value is None or value == "" or value == []:
            return ""
        if field == "budget_usd":
            return f"${value:.2f}"
        if field == "timeout_minutes":
            return f"{value} minutes"
        if field == "goal":
            return PLAN_GOALS.get(value, {}).get("title", value)
        return ", ".join(map(str, value)) if isinstance(value, list) else ("On" if value else "Off") if isinstance(value, bool) else str(value)

    @app.get("/api/integrations/mcp/changes")
    def mcp_changes(request: Request):
        """The last 20 things Claude did here, with old and new values, so a person can put one back."""
        ws = current_workspace(request, identity(request))
        with database() as c:
            rows = c.execute("SELECT x.*, k.name AS key_name FROM mcp_changes x LEFT JOIN mcp_keys k ON k.id=x.key_id WHERE x.workspace_id=? ORDER BY x.id DESC LIMIT 20", (ws["id"],)).fetchall()
        return [{k: r[k] for k in ("id", "at", "action", "kind", "name", "key_name")} | {
                    "link": "/app/assessments/" + r["object_id"] if r["kind"] == "assessment" else SETUP_PAGE,
                    "changes": [{"field": FIELD_LABEL.get(f, f), "old": change_text(f, r["old"].get(f)), "new": change_text(f, v)} for f, v in (r["new"] or {}).items()] if r["old"] else []}
                for r in rows]

    MCP_TOOLS = {"list_assessments": mcp_list_assessments, "get_report": mcp_get_report, "list_findings": mcp_list_findings,
                 "get_finding": mcp_get_finding, "update_findings": mcp_update_findings, "get_setup": mcp_get_setup,
                 "save_application": mcp_save_application, "save_environment": mcp_save_environment, "save_plan": mcp_save_plan,
                 "turn_off_schedule": mcp_turn_off_schedule, "save_schedule": mcp_save_schedule, "turn_on_schedule": mcp_turn_on_schedule,
                 "start_assessment": mcp_start_assessment, "get_assessment": mcp_get_assessment, "stop_assessment": mcp_stop_assessment}

    async def run_mcp_tool(access, tool, args):
        """What a person would read on screen when a save is refused, Claude reads as the tool's result."""
        try:
            return await MCP_TOOLS[tool](access, args)
        except ValidationError as exc:
            first = exc.errors()[0]
            raise mcp.ToolError(f"{first['loc'][-1] if first['loc'] else 'value'}: {first['msg']}") from None
        except HTTPException as exc:
            raise mcp.ToolError(str(exc.detail)) from None

    @app.post("/mcp")
    async def mcp_endpoint(request: Request):
        """Streamable HTTP without a session: the access key is the only way in, a signed-in browser is not."""
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/") not in (base, hooks_base) + mcp.ORIGINS:
            raise HTTPException(403, "Origin not allowed")
        access = mcp_access(request)
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > mcp.BODY_LIMIT:
                raise HTTPException(413, "Message too large")
        try:
            message = json.loads(raw)
        except (ValueError, RecursionError):
            record_mcp_call(access, "unreadable")
            return JSONResponse(mcp.error(None, -32700, "Not valid JSON"), status_code=400)
        method = message.get("method") if isinstance(message, dict) else None
        name = message["params"].get("name") if method == "tools/call" and isinstance(message.get("params"), dict) else None
        record_mcp_call(access, str(name if name in mcp.NAMES else method)[:60])
        reply = await mcp.answer(message, read_version(), lambda tool, args: run_mcp_tool(access, tool, args), access["level"])
        return Response(status_code=202) if reply is None else JSONResponse(reply)

    async def report_parts(request: Request, job_id: str):
        """The job, the findings this run produced as the Console tracks them (this workspace only), the reproduction
        details kept with the run on the Worker, and the Strix narrative; the last two may be missing on older runs."""
        user = identity(request)
        ws = current_workspace(request, user)
        return await report_data(user["subject"], ws["id"], (await worker("GET", "/jobs/" + job_id, user["subject"])).json(), job_id)

    async def report_data(subject, workspace_id, job, job_id=None):
        job_id = job_id or job["id"]
        job = job | {"trigger": trigger_links([job_id]).get(job_id)}
        try:
            await sync_findings(subject)
        except HTTPException:
            pass
        tracked = job_tracked(workspace_id, job_id)
        try:
            details = (await worker("GET", "/jobs/" + job_id + "/findings-detail", subject)).json().get("findings")
        except HTTPException:
            details = None
        try:
            narrative = (await worker("GET", "/jobs/" + job_id + "/report", subject)).content.decode("utf-8", "replace")
        except HTTPException:
            narrative = ""
        return job, tracked, details, narrative

    @app.get("/api/jobs/{job_id}/report-agent.md")
    async def report_agent(request: Request, job_id: str):
        job, tracked, details, narrative = await report_parts(request, job_id)
        return Response(compose(job, tracked, details, narrative, include_meta=True), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="strix-report-{job_id[:12]}-for-agents.md"'})

    @app.get("/api/jobs/{job_id}/report.pdf")
    async def report_pdf(request: Request, job_id: str):
        job, tracked, details, narrative = await report_parts(request, job_id)
        data = await asyncio.to_thread(render_pdf, compose(job, tracked, details, narrative, include_meta=False, wrap=90), job, report_overview(tracked, details))
        return Response(data, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="strix-report-{job_id[:12]}.pdf"'})

    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
    return app
