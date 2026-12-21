import asyncio
import logging
import contextlib
import json
import os
import re
import secrets
import signal
import stat
import shutil
import sys
import time
import uuid
import subprocess
import base64
import hashlib
from cryptography.fernet import Fernet
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, HTTPException, Request, Query
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError
from fastapi.responses import Response

from .provider_options import azure_options
from .agent_map import build_agent_map
from .run_events import build_run_events
from . import findings
from .usage import public_usage, usage_from_log, usage_from_run_record
from .progress import SEVERITIES, clip_found, empty as empty_progress, run_name_from_log, scan_progress
from .common import FingerprintInput, ScanInput, database, enforce_scope, max_agent_turns, max_concurrent_scans, max_queued_scans, max_scan_minutes, require_secret, total_budget_cap
from .isolation import SANDBOX_ROOT, isolate
from .persona_brief import persona_brief
from .run_time import run_time
from .redact import redact, redact_json, redaction_values
from . import persona_helper
from .personas import PersonaSecret
from .jobqueue import HEARTBEAT_SECONDS, LEASE_SECONDS, RECOVERY_SECONDS, claim, heartbeat, lost_jobs, recover_expired, waiting_for_budget
from .strix_cmd import available_skills, build_strix_command
from .fingerprint import fingerprint_all
from .migrations import WORKER_MIGRATIONS, apply


def save_usage(c, job_id, usage):
    c.execute("UPDATE jobs SET cost_usd=?,input_tokens=?,cached_tokens=?,output_tokens=?,usage_source=? WHERE id=?",
              (usage["cost_usd"], usage["input_tokens"], usage["cached_tokens"], usage["output_tokens"], usage["usage_source"], job_id))


def reap_scanner(uid, run=subprocess.run):
    """Kill everything the scan user left running: Caido and agent tools are started with setsid
    and escape the scan's process group, then hold ports and memory for later scans."""
    run(["pkill", "-KILL", "-u", str(uid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def create_app():
    root = Path(os.environ.get("WORKER_DATA_DIR", "/var/lib/strix-worker"))
    root.mkdir(parents=True, exist_ok=True, mode=0o711)
    root.chmod(0o711)
    (root / "runs").mkdir(mode=0o711, exist_ok=True)
    key = require_secret(os.environ.get("WORKER_TOKEN"), "WORKER_TOKEN")
    fixture = os.environ.get("FIXTURE_EXECUTOR") == "1"
    if fixture and os.environ.get("APP_ENV") != "test":
        raise RuntimeError("The fixture executor is forbidden outside the test environment")
    real_ready = bool(os.environ.get("LLM_API_KEY") and os.environ.get("STRIX_LLM"))
    with database() as c:
        apply(c, "worker", WORKER_MIGRATIONS)
        # Interrupt only scans whose Worker stopped renewing its lease; queued scans and other replicas' scans stay.
        recover_expired(c, now=time.time())
        # Assessments finished before usage was recorded: take it from the stored end-of-scan summary
        # (re-derived each start, so a parser fix also corrects earlier backfills).
        for pending in c.execute("SELECT a.job_id, a.content FROM job_artifacts a JOIN jobs j ON j.id=a.job_id "
                                 "WHERE a.kind='log_tail' AND (j.cost_usd IS NULL OR j.usage_source='log')").fetchall():
            if found := usage_from_log(bytes(pending["content"]).decode(errors="replace")):
                save_usage(c, pending["job_id"], found)
        # Severity counts for runs stored before they were recorded: from the step map when it has them,
        # or all zero when the map shows no findings at all. Otherwise left unknown.
        for pending in c.execute("SELECT a.job_id, a.content FROM job_artifacts a JOIN jobs j ON j.id=a.job_id "
                                 "WHERE a.kind='agent_map' AND j.severities IS NULL").fetchall():
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                stored = json.loads(bytes(pending["content"]))
                counts = stored.get("severities")
                if counts is None and not any(a.get("findings") for a in stored.get("agents", [])):
                    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
                if counts is not None:
                    c.execute("UPDATE jobs SET severities=?::jsonb WHERE id=?", (json.dumps(counts), pending["job_id"]))
    secret_dir = root / "secrets"
    secret_dir.mkdir(mode=0o700, exist_ok=True)
    job_seal = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))
    # Interrupted jobs are never resumed; erase their transient credential envelopes.
    for credential in secret_dir.iterdir():
        if credential.is_file() and not credential.is_symlink():
            credential.unlink()
    processes = {}
    persona_tokens = {}  # helper token -> (job id, persona bundle), only while that job runs on this Worker
    scrub_values = {}    # job id -> secret value -> label, for everything stored or served about the job
    HELPER_PORT = int(os.environ.get("PERSONA_HELPER_PORT") or 48100)

    def scrub(job_id, data):
        return redact(data, scrub_values.get(job_id, {})) if data else data
    task = None
    worker_id = secrets.token_hex(6)  # this process, as recorded on the jobs it claims

    def paused():
        return os.environ.get("ASSESSMENTS_PAUSED") == "1"

    def auth(request):
        if not secrets.compare_digest(request.headers.get("x-worker-token", ""), key):
            raise HTTPException(401, "Worker authentication required")
        owner = request.headers.get("x-operator", "")
        if not owner or len(owner) > 256:
            raise HTTPException(403, "Operator identity required")
        return owner

    def workspace_of(request):
        """The workspace a list or a new job belongs to (X-Workspace from the Console)."""
        ws = request.headers.get("x-workspace", "")
        if not re.fullmatch(r"[a-z0-9-]{1,64}", ws):
            raise HTTPException(422, "Workspace required")
        return ws

    SHARED = ("SELECT jobs.*, CASE WHEN a.job_id IS NULL THEN 0 ELSE 1 END AS archived, "
              "(SELECT e.subject FROM job_events e WHERE e.job_id=jobs.id AND e.action='cancel' ORDER BY e.at DESC LIMIT 1) AS stopped_by "
              "FROM jobs LEFT JOIN job_archives a ON a.job_id=jobs.id AND a.owner=? ")

    def event(c, job_id, subject, action, detail=""):
        c.execute("INSERT INTO job_events VALUES (?,?,?,?,?)", (job_id, time.time(), subject, action, detail))

    def row(job_id, viewer):
        """Any operator may open any assessment; 'archived' is the viewer's own."""
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise HTTPException(404, "Scan not found")
        with database() as c:
            item = c.execute(SHARED + "WHERE jobs.id=?", (viewer, job_id)).fetchone()
        if item is None:
            raise HTTPException(404, "Scan not found")
        return dict(item)

    def public(item):
        return {k: item.get(k) for k in ("id", "status", "created", "ended", "exit_code", "detail", "configured_model", "worker_id", "workspace_id", "stopped_by")} | {"started_by": item.get("owner")} | json.loads(item["scan"]) | {"archived": bool(item.get("archived", False)), "usage": public_usage(item), "total_steps": item.get("total_steps"), "severities": item.get("severities"), "run_time": run_time(item)}

    async def terminate(proc):
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()

    def report_candidates(folder):
        for name in ("penetration_test_report.md", "report.md"):
            yield from sorted(folder.glob(f"strix_runs/*/{name}"))

    def job_workspace(job_id):
        """Host folder of one job's scan; inside the scan's mount namespace it is SANDBOX_ROOT."""
        return root / "runs" / job_id if fixture else Path(os.environ.get("SCAN_JOBS_ROOT", SANDBOX_ROOT + "/jobs")) / job_id

    async def execute(item, slot=0):
        job_id = item["id"]
        scan = ScanInput.model_validate_json(item["scan"])
        folder = root / "runs" / job_id
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        env = {k: v for k, v in os.environ.items() if k in {
            "PATH", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
            "AGENT_BROWSER_EXECUTABLE_PATH", "AGENT_BROWSER_ARGS", "STRIX_LLM", "LLM_API_KEY", "LLM_API_BASE",
            "RAILWAY_PROJECT_ID", "STRIX_RUNTIME_BACKEND", "STRIX_DISABLE_PROXY",
        }}
        credentials = {}
        with database() as c:
            sealed = c.execute("SELECT sealed FROM job_credentials WHERE job_id=?", (job_id,)).fetchone()
        if sealed:
            credentials = json.loads(job_seal.decrypt(bytes(sealed["sealed"])))
        if credentials.get("llm_key"):
            env["LLM_API_KEY"] = credentials["llm_key"]
            env["STRIX_LLM"] = credentials["llm_model"]
            if env["STRIX_LLM"].startswith("azure/"):
                options=azure_options(credentials.get("llm_options",{}).get("endpoint",""),credentials.get("llm_options",{}).get("api_version",""))
                env.update(AZURE_API_KEY=credentials["llm_key"],AZURE_API_BASE=options["endpoint"],AZURE_API_VERSION=options["api_version"],LLM_API_BASE=options["endpoint"])
                prices=credentials["llm_options"]
                if prices.get("input_cost_per_mtok") and prices.get("output_cost_per_mtok"):
                    env.update(STRIX_LLM_INPUT_COST_PER_MTOK=str(prices["input_cost_per_mtok"]),STRIX_LLM_OUTPUT_COST_PER_MTOK=str(prices["output_cost_per_mtok"]))
        if credentials.get("personas"):
            helper_token = secrets.token_urlsafe(32)
            persona_tokens[helper_token] = (job_id, credentials["personas"], time.time())
            scrub_values[job_id] = redaction_values(credentials["personas"], helper_token)
            env.update(PERSONA_HELPER_URL=f"http://127.0.0.1:{HELPER_PORT}", PERSONA_HELPER_TOKEN=helper_token)
        workspace = job_workspace(job_id)
        inner = workspace if fixture else Path(SANDBOX_ROOT)  # the same folder as the scan sees it
        if not fixture:
            jobs_root = workspace.parent
            jobs_root.mkdir(parents=True, exist_ok=True, mode=0o711)
            if jobs_root.is_symlink() or workspace.is_symlink():
                raise RuntimeError("Invalid worker workspace")
            if workspace.exists():
                shutil.rmtree(workspace)  # only this job's own folder, left over from an interrupted run
            workspace.mkdir(mode=0o700)
        home = workspace / "home"
        env.update(HOME=str(inner / "home"), PYTHONUNBUFFERED="1", OPENAI_AGENTS_DISABLE_TRACING="1",
                   STRIX_CAIDO_PORT=str(48080 + slot), STRIX_CONSOLE_BUDGET_CONTROL="1")
        home.mkdir(mode=0o700)
        if fixture:
            cmd = [sys.executable, str(Path(__file__).parent.parent / "tests/fixture_scan.py"), scan.target]
        else:
            cmd = None  # built once the optional repository checkout is in place
        # Dedicated worker only: the dashboard/Keycloak credentials never enter this environment.
        # Production runner must drop to a separate UID; local tests run as the existing nonroot user.
        uid = item["scanner_uid"]
        group = int(os.environ.get("SCAN_GID", str(uid)))
        kwargs = {}
        if os.getuid() == 0:
            for path in (folder, workspace, home):
                os.chown(path, uid, group)
            account = "rgscan" + str(uid)
            subprocess.run(["groupadd", "--gid", str(group), account], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                subprocess.run(["useradd", "--uid", str(uid), "--gid", str(group), "--home-dir", env["HOME"], "--no-create-home", "--shell", "/bin/bash", account], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                subprocess.run(["groupdel", account], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                raise
            # Real scans drop privileges inside their own mount namespace (isolate); the fixture drops them here.
            kwargs = {"user": uid, "group": group, "extra_groups": []} if fixture else {}
        elif not fixture:
            raise RuntimeError("Production worker requires a controller able to drop scanner privileges")
        log_path = folder / "scan.log"
        detail = None
        code = None
        status = "failed"
        source_path = None
        writer = None
        try:
            if scan.repository:
                # Fetch source before dropping privileges. GitHub access tokens are never passed to Strix.
                repo_token = credentials.get("repository_token", "")
                header = "AUTHORIZATION: basic " + __import__("base64").b64encode(("x-access-token:" + repo_token).encode()).decode()
                git_env = {"PATH": os.environ["PATH"], "HOME": str(root), "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_0": header}
                source = workspace / "source"
                git = await asyncio.create_subprocess_exec("git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never",
                    "-c", "http.followRedirects=false", "clone", "--depth", "1", "--no-recurse-submodules", scan.repository, str(source),
                    env=git_env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
                try:
                    await asyncio.wait_for(git.wait(), 90)
                except asyncio.TimeoutError:
                    await terminate(git)
                    raise RuntimeError("Repository checkout timed out")
                finally:
                    forget_credentials(job_id)
                if git.returncode:
                    raise RuntimeError("Repository checkout failed")
                if os.getuid() == 0:
                    for directory, dirs, files in os.walk(source):
                        os.chown(directory, uid, group)
                        for name in files:
                            os.chown(Path(directory) / name, uid, group, follow_symlinks=False)
                source_path = inner / "source"
            if cmd is None:
                instruction_file = None
                text = scan.instructions + persona_brief(credentials.get("personas") or [])
                if text.strip():
                    instruction_file = folder / "instructions.txt"
                    fd = os.open(instruction_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o400)
                    with os.fdopen(fd, "w") as f:
                        f.write(text)
                    if os.getuid() == 0:
                        os.chown(instruction_file, uid, group)
                cmd = build_strix_command(scan, executable=os.environ.get("STRIX_EXECUTABLE", "/usr/local/bin/strix"),
                                          instruction_file=instruction_file, source=source_path)
                if os.getuid() == 0:
                    cmd = isolate(cmd, root=workspace, uid=uid, gid=group)
            with log_path.open("wb") as log:
                if os.getuid() == 0:
                    os.fchown(log.fileno(), uid, group)
                proc = await asyncio.create_subprocess_exec(*cmd, cwd=workspace, env=env, stdout=log, stdin=asyncio.subprocess.PIPE,
                                                            stderr=asyncio.subprocess.STDOUT, start_new_session=True, **kwargs)
                forget_credentials(job_id)
                with database() as c:  # the limit the scan started with; raises after this are sent on its stdin
                    c.execute("UPDATE jobs SET budget_sent=budget_usd WHERE id=?", (job_id,))
                processes[job_id] = proc
                writer = asyncio.create_task(write_progress(item, folder, workspace))
                if row(job_id, item["owner"])["status"] == "cancelled":
                    await terminate(proc)
                await asyncio.wait_for(proc.wait(), scan.timeout_minutes * 60)
                code = proc.returncode
                status = "completed" if code in (0, 2) else "failed"
                if code == 2:
                    detail = "Scan returned findings; review the report"
        except asyncio.TimeoutError:
            status, detail = "timed_out", "Stopped at the configured wall-clock limit"
            await terminate(proc)
            code = proc.returncode
        except Exception as exc:
            detail = type(exc).__name__ + ": worker could not complete this scan"
        finally:
            if writer is not None:
                writer.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await writer
            finished = processes.pop(job_id, None)
            if finished is not None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(finished.pid, signal.SIGKILL)
            if os.getuid() == 0:
                reap_scanner(uid)
                subprocess.run(["userdel", "rgscan" + str(uid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                subprocess.run(["groupdel", "rgscan" + str(uid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            forget_credentials(job_id)
            for token in [t for t, entry in persona_tokens.items() if entry[0] == job_id]:
                del persona_tokens[token]
            with contextlib.suppress(Exception):
                save_progress(item, folder, workspace)  # last snapshot, kept after the folder is gone
            with database() as c:
                c.execute("UPDATE jobs SET cancel_requested=FALSE WHERE id=?", (job_id,))
                extra = store_artifacts(c, job_id, folder, workspace, uid, status)
                if extra:
                    detail = (detail + ". " if detail else "") + extra
                c.execute("UPDATE jobs SET status=?,ended=?,exit_code=?,detail=? WHERE id=? AND status='running'",
                          (status, time.time(), code, detail, job_id))
            scrub_values.pop(job_id, None)
            if not fixture:
                shutil.rmtree(workspace, ignore_errors=True)  # this job's folder only; artifacts are in Postgres

    PROGRESS_SECONDS = 3

    def live_progress(item, folder, workspace):
        """Snapshot of a running scan from its own folder, plus the last 16 KB of its log."""
        log = folder / "scan.log"
        head = safe_artifact(log, limit=65536, prefix=True, expected_uid=item["scanner_uid"]) or b""
        uid = item["scanner_uid"] if os.getuid() == 0 else os.getuid()
        data = empty_progress()
        name = run_name_from_log(head)
        if name and (workspace / "strix_runs" / name).is_dir():
            data = scan_progress(workspace / "strix_runs" / name, expected_uid=uid)
        with contextlib.suppress(OSError):
            info = os.lstat(log)
            if stat.S_ISREG(info.st_mode):
                data["last_activity"] = max(filter(None, (data["last_activity"], info.st_mtime)))
        data["phase"] = "running" if name else "starting"
        values = scrub_values.get(item["id"], {})
        data = redact_json(data, values)
        data["found"] = clip_found(data.get("found"))
        return data, redact(safe_artifact(log, limit=16000, tail=True, expected_uid=item["scanner_uid"]), values)

    def save_progress(item, folder, workspace):
        data, tail = live_progress(item, folder, workspace)
        with database() as c:
            c.execute("INSERT INTO job_progress VALUES (?,?::jsonb,?,?) ON CONFLICT (job_id) DO UPDATE SET "
                      "snapshot=excluded.snapshot, log_tail=excluded.log_tail, updated=excluded.updated",
                      (item["id"], json.dumps(data), tail, time.time()))

    async def write_progress(item, folder, workspace):
        while True:
            try:
                await asyncio.to_thread(save_progress, item, folder, workspace)
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.getLogger("strix.worker").exception("Progress snapshot failed; retrying")
            await asyncio.sleep(PROGRESS_SECONDS)

    def stored_progress(job_id):
        with database() as c:
            return c.execute("SELECT snapshot, log_tail, updated FROM job_progress WHERE job_id=?", (job_id,)).fetchone()

    REPORT_LIMIT = 2_000_000

    def store_artifacts(c, job_id, folder, workspace, uid, status=None):
        """Copy the bounded report and log head/tail into job_artifacts; return an extra detail message or None."""
        def put(kind, data):
            data = scrub(job_id, data)
            c.execute("INSERT INTO job_artifacts VALUES (?,?,?,?) ON CONFLICT (job_id, kind) DO UPDATE SET content=excluded.content, created=excluded.created",
                      (job_id, kind, data, time.time()))
        message = None
        try:
            # Export only bounded text reports, never HOME, .git, provider configuration or viewer cookies.
            for report in report_candidates(workspace):
                if report.is_symlink() or not report.resolve().is_relative_to(workspace.resolve()):
                    continue
                if report.stat().st_size > REPORT_LIMIT:
                    message = "Report exceeded the 2 MB export limit"
                    continue
                data = safe_artifact(report, limit=REPORT_LIMIT, expected_uid=uid)
                if data is not None:
                    put("report", data)
                    message = None
                    break
        except OSError:
            message = "Report export failed. Execution output is available."
        log = folder / "scan.log"
        if log.exists():
            for kind, options in (("log_head", {"limit": 65536, "prefix": True}), ("log_tail", {"limit": 16000, "tail": True})):
                data = safe_artifact(log, expected_uid=uid, **options)
                if data is not None:
                    put(kind, data)
            # Cost and tokens: exact from Strix's run record, else from its end-of-scan summary.
            head = safe_artifact(log, expected_uid=uid, limit=65536, prefix=True) or b""
            usage = None
            if name := run_name_from_log(head):
                record = safe_artifact(workspace / "strix_runs" / name / "run.json", limit=REPORT_LIMIT, expected_uid=uid)
                with contextlib.suppress(ValueError):
                    usage = usage_from_run_record(json.loads(record)) if record else None
            if usage is None:
                usage = usage_from_log((safe_artifact(log, expected_uid=uid, limit=16000, tail=True) or b"").decode(errors="replace"))
            if usage is not None:
                save_usage(c, job_id, usage)
            if name:
                expected = uid if os.getuid() == 0 else os.getuid()
                if (agent_map := build_agent_map(workspace / "strix_runs" / name, expected_uid=expected)) is not None:
                    put("agent_map", json.dumps(agent_map).encode())
                    c.execute("UPDATE jobs SET total_steps=?, severities=?::jsonb WHERE id=?",
                              (agent_map["total_steps"], json.dumps(agent_map["severities"]), job_id))
                with contextlib.suppress(Exception):  # the Graph, Timeline and Coverage tabs; never fails the run
                    if (events := build_run_events(workspace / "strix_runs" / name, expected_uid=expected)) is not None:
                        put("run_events", json.dumps(events).encode())
        with contextlib.suppress(Exception):
            store_findings(c, job_id, workspace, uid, status)
        return message

    def store_findings(c, job_id, workspace, uid, status):
        """The scan's findings, trimmed to the tracked fields and scrubbed, kept for every end status (never raises to the caller)."""
        runs = workspace / "strix_runs"
        if not runs.is_dir() or runs.is_symlink():
            return
        for run_dir in sorted(runs.iterdir()):
            if run_dir.is_symlink() or not run_dir.is_dir():
                continue
            raw = safe_artifact(run_dir / "vulnerabilities.json", limit=2_000_000, expected_uid=uid)
            if raw is None:
                continue
            try:
                records = json.loads(raw)
            except ValueError:
                continue
            found = redact_json(findings.sanitise(records), scrub_values.get(job_id, {}))
            job = c.execute("SELECT workspace_id, scan FROM jobs WHERE id=?", (job_id,)).fetchone()
            scan = json.loads(job["scan"]) if job else {}
            targets = scan.get("targets") or ([scan["target"]] if scan.get("target") else [])
            data = {"job": {"id": job_id, "status": status, "ended": time.time(), "workspace_id": job["workspace_id"] if job else None,
                            "targets": targets}, "findings": found}
            c.execute("INSERT INTO job_artifacts VALUES (?,?,?,?) ON CONFLICT (job_id, kind) DO UPDATE SET content=excluded.content, created=excluded.created",
                      (job_id, "findings", json.dumps(data).encode(), time.time()))
            detail = {"findings": redact_json(findings.sanitise_detail(records), scrub_values.get(job_id, {}))}
            c.execute("INSERT INTO job_artifacts VALUES (?,?,?,?) ON CONFLICT (job_id, kind) DO UPDATE SET content=excluded.content, created=excluded.created",
                      (job_id, "findings_detail", json.dumps(detail).encode(), time.time()))
            return

    def artifacts(job_id):
        with database() as c:
            return {r["kind"]: bytes(r["content"]) for r in c.execute("SELECT kind, content FROM job_artifacts WHERE job_id=?", (job_id,))}

    async def consume():
        """Claim jobs while this Worker has a free scan slot; each claimed job runs in its own task and slot."""
        free = list(range(max_concurrent_scans()))
        running = set()

        async def run(item, slot):
            try:
                await execute(dict(item), slot)
            except Exception:
                forget_credentials(item["id"])
                with database() as c:
                    c.execute("UPDATE jobs SET status='failed',ended=?,detail='Worker setup failed' WHERE id=? AND status IN ('queued','running')", (time.time(), item["id"]))
            finally:
                free.append(slot)
                free.sort()

        try:
            while True:
                try:
                    if not free:
                        await asyncio.sleep(.3)
                        continue
                    with database() as c:
                        item = claim(c, worker_id, budget_cap=total_budget_cap(), now=time.time())
                    if not item:
                        await asyncio.sleep(1)
                        continue
                    task = asyncio.create_task(run(item, free.pop(0)))
                    running.add(task)
                    task.add_done_callback(running.discard)
                    await asyncio.sleep(.05)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # One bad iteration (e.g. Postgres briefly unreachable) must never end the queue.
                    logging.getLogger("strix.worker").exception("Job consumer iteration failed; retrying")
                    await asyncio.sleep(2)
        finally:
            for task in list(running):
                task.cancel()
            if running:
                await asyncio.gather(*running, return_exceptions=True)

    def forget_credentials(job_id):
        with database() as c:
            c.execute("DELETE FROM job_credentials WHERE job_id=?", (job_id,))

    WORKER_SEEN_SECONDS = LEASE_SECONDS

    def send_budgets():
        """Send budget raises to this Worker's running scans (one JSON line on the scan's stdin)."""
        with database() as c:
            rows = c.execute("SELECT id, budget_usd FROM jobs WHERE worker_id=? AND status='running' "
                             "AND budget_sent IS NOT NULL AND budget_usd > budget_sent", (worker_id,)).fetchall()
        for item in rows:
            proc = processes.get(item["id"])
            if proc is None or proc.stdin is None or proc.stdin.is_closing():
                continue
            proc.stdin.write((json.dumps({"max_budget_usd": item["budget_usd"]}) + "\n").encode())
            with database() as c:
                c.execute("UPDATE jobs SET budget_sent=? WHERE id=?", (item["budget_usd"], item["id"]))

    def announce():
        now = time.time()
        with database() as c:
            c.execute("INSERT INTO workers VALUES (?,?,?,?) ON CONFLICT (worker_id) DO UPDATE SET slots=excluded.slots, last_seen=excluded.last_seen",
                      (worker_id, max_concurrent_scans(), now, now))
            c.execute("DELETE FROM workers WHERE last_seen < ?", (now - 3600,))

    async def keep_leases():
        """Renew this Worker's leases, stop scans cancelled from any replica, and interrupt abandoned ones."""
        last_recovery = 0.0
        connected_since = time.time()
        while True:
            try:
                announce()
                send_budgets()
                with database() as c:
                    cancelled = heartbeat(c, worker_id, now=time.time())
                    cancelled += lost_jobs(c, worker_id, list(processes))
                for job_id in dict.fromkeys(cancelled):
                    if proc := processes.get(job_id):
                        await terminate(proc)
                if connected_since is None:
                    connected_since = time.time()
                # After an outage, recover others' scans only once every replica has had a full lease to check back in.
                if time.time() - last_recovery >= RECOVERY_SECONDS and time.time() - connected_since >= LEASE_SECONDS:
                    with database() as c:
                        recover_expired(c, now=time.time())
                    last_recovery = time.time()
            except asyncio.CancelledError:
                raise
            except Exception:
                connected_since = None
                logging.getLogger("strix.worker").exception("Lease upkeep failed; retrying")
            await asyncio.sleep(HEARTBEAT_SECONDS)

    def safe_artifact(path, *, limit, tail=False, prefix=False, expected_uid=None):
        expected_uid = (expected_uid or int(os.environ.get("SCAN_UID", "1000"))) if os.getuid() == 0 else os.getuid()
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                info = os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != expected_uid or info.st_nlink != 1:
                    return None
                if not (tail or prefix) and info.st_size > limit:
                    return None
                if tail:
                    f.seek(max(0, info.st_size - limit))
                return f.read(limit)
        except OSError:
            return None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal task
        task = asyncio.create_task(consume())
        leases = asyncio.create_task(keep_leases())
        app.state.persona_helper = await persona_helper.serve(persona_tokens, HELPER_PORT)
        yield
        app.state.persona_helper.close()
        task.cancel()
        leases.cancel()
        for proc in list(processes.values()):
            await terminate(proc)
        with contextlib.suppress(Exception):
            with database() as c:
                c.execute("DELETE FROM workers WHERE worker_id=?", (worker_id,))
        with contextlib.suppress(asyncio.CancelledError):
            await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.persona_tokens = persona_tokens

    @app.get("/healthz")
    def health():
        if task is None or task.done():
            raise HTTPException(503, "Job consumer is not running")
        try:
            with database() as c:
                c.execute("SELECT 1")
        except Exception:
            raise HTTPException(503, "Database unavailable")
        return {"status": "ok"}

    @app.get("/status")
    def status(request: Request):
        auth(request)
        return {"ready": real_ready or fixture, "fixture": fixture, "paused": paused(), "request_ids": True,
                "allowed_hosts": [x.strip() for x in os.environ.get("SCAN_ALLOWED_HOSTS", "").split(",") if x.strip()],
                "max_budget_usd": float(os.environ.get("MAX_SCAN_BUDGET_USD", "1")),
                "max_scan_minutes": max_scan_minutes(), "max_agent_turns": max_agent_turns()}

    @app.get("/strix/skills")
    def strix_skills(request: Request):
        auth(request)
        return available_skills()

    @app.post("/fingerprint")
    async def fingerprint(request: Request, data: FingerprintInput):
        auth(request)
        approved = request.headers.get("x-approved-target")
        hosts = {x.strip().lower() for x in (approved.split(",") if approved else os.environ.get("SCAN_ALLOWED_HOSTS", "").split(",")) if x.strip()}
        if any(urlsplit(t).hostname.lower() not in hosts for t in data.targets):
            raise HTTPException(403, "This hostname is not in the operator-configured target allowlist")
        return await fingerprint_all(data.targets, hosts)

    @app.get("/jobs")
    def jobs(request: Request, archived: bool = False):
        viewer = auth(request)
        ws = workspace_of(request)
        with database() as c:
            condition = "IS NOT NULL" if archived else "IS NULL"
            rows = c.execute(SHARED + "WHERE jobs.workspace_id=? AND a.job_id " + condition + " ORDER BY jobs.created DESC LIMIT 50", (viewer, ws)).fetchall()
        return [public(dict(item)) for item in rows]

    @app.post("/jobs", status_code=202)
    def launch(request: Request, payload: dict = Body(...)):
        """Body is the scan, or {"scan": ..., "persona_bundle": [...]}; persona secrets are sealed with the other credentials.
        With a "request_id" a repeated start (the answer got lost) returns the job it already queued."""
        owner = auth(request)
        workspace = workspace_of(request)
        request_id = payload.get("request_id")
        if request_id is not None and not (isinstance(request_id, str) and re.fullmatch(r"[0-9a-f]{32}", request_id)):
            raise HTTPException(422, "Invalid request id")

        def queued_before():
            with database() as c:
                found = request_id and c.execute("SELECT id FROM jobs WHERE request_id=?", (request_id,)).fetchone()
            return public(row(found["id"], owner)) if found else None
        if again := queued_before():
            return again
        try:
            scan = ScanInput.model_validate(payload["scan"] if "scan" in payload else payload)
            bundle = [PersonaSecret.model_validate(p).model_dump(exclude_none=True) for p in payload.get("persona_bundle") or []]
        except ValidationError as exc:
            raise RequestValidationError(exc.errors())
        if len(bundle) > 10:
            raise HTTPException(422, "At most 10 personas per assessment")
        if paused():
            raise HTTPException(503, "New assessments are paused by the operator")
        approved = request.headers.get("x-approved-target")
        enforce_scope(scan, hosts=approved.split(",") if approved else None)
        cap = total_budget_cap()
        if cap is not None and scan.budget_usd > cap:
            raise HTTPException(422, f"This assessment's budget is above the combined running-budget cap of ${cap:.2f}")
        unknown = sorted(set(scan.skills) - set(available_skills()))
        if unknown:
            raise HTTPException(422, "Unknown Strix skill: " + ", ".join(unknown))
        if not (real_ready or fixture or (request.headers.get("x-llm-api-key") and request.headers.get("x-llm-model"))):
            raise HTTPException(409, "Configure an LLM provider and a dedicated API key before starting a real scan")
        job_id = uuid.uuid4().hex
        with database() as c:
            if c.execute("SELECT count(*) AS n FROM jobs WHERE status IN ('queued','running')").fetchone()["n"] >= max_queued_scans():
                raise HTTPException(429, "The scan queue is full")
            credentials = {"llm_key": request.headers.get("x-llm-api-key", ""), "llm_model": request.headers.get("x-llm-model", ""), "repository_token": request.headers.get("x-repository-token", "")}
            if credentials["llm_model"].startswith("azure/"):
                try:options=json.loads(request.headers.get("x-llm-options","{}"))
                except ValueError:raise HTTPException(422,"Invalid Azure options")
                credentials["llm_options"]=azure_options(options.get("endpoint",""),options.get("api_version",""),options.get("input_cost_per_mtok"),options.get("output_cost_per_mtok"))
            if bundle:
                credentials["personas"] = bundle
            if scan.repository and not credentials["repository_token"]:
                raise HTTPException(403, "Repository access token missing")
            uid = 10000 + secrets.randbelow(2**30 - 10000)  # UNIQUE; a collision fails this launch, never shares a uid
            configured_model = credentials["llm_model"] if credentials["llm_key"] else os.getenv("STRIX_LLM")
            inserted = c.execute("INSERT INTO jobs (id,owner,scan,status,created,scanner_uid,configured_model,budget_usd,workspace_id,request_id) VALUES (?,?,?,?,?,?,?,?,?,?) "
                                 "ON CONFLICT (request_id) WHERE request_id IS NOT NULL DO NOTHING RETURNING id",
                                 (job_id, owner, scan.model_dump_json(), "queued", time.time(), uid, configured_model or None, scan.budget_usd, workspace, request_id)).fetchone()
            if inserted:
                c.execute("INSERT INTO job_credentials VALUES (?,?,?)",
                          (job_id, job_seal.encrypt(json.dumps(credentials).encode()), time.time()))
        return public(row(job_id, owner)) if inserted else queued_before()

    @app.get("/jobs/summary")
    def jobs_summary(request: Request, ids: str = Query("", max_length=200 * 33), request_ids: str = Query("", max_length=200 * 33)):
        """Status, times and cost of the given jobs, also found by the request id of their start (ids come from the Console's own records)."""
        auth(request)
        wanted, asked = ([i for i in text.split(",") if re.fullmatch(r"[0-9a-f]{32}", i)][:200] for text in (ids, request_ids))
        if not wanted and not asked:
            return []
        with database() as c:
            return [dict(r) for r in c.execute("SELECT id, status, started, ended, cost_usd, input_tokens, output_tokens, request_id FROM jobs "
                                               "WHERE id = ANY(?) OR request_id = ANY(?)", (wanted, asked))]

    @app.get("/jobs/count")
    def jobs_count(request: Request, workspace: str = Query(..., max_length=64)):
        """How many assessments a workspace has, archived included: a workspace with assessments can't be deleted."""
        auth(request)
        with database() as c:
            return {"n": c.execute("SELECT count(*) AS n FROM jobs WHERE workspace_id=?", (workspace,)).fetchone()["n"]}

    @app.get("/jobs/spend")
    def jobs_spend(request: Request, workspace: str = Query(..., max_length=64), days: int = Query(30, ge=1, le=366)):
        """A workspace's spend per day for the Overview, archived assessments included: day k is k days ago, only days with runs."""
        auth(request)
        now = time.time()
        with database() as c:
            rows = c.execute("SELECT created, cost_usd, input_tokens, output_tokens FROM jobs WHERE workspace_id=? AND created>=?",
                             (workspace, now - days * 86400)).fetchall()
        out = {}
        for r in rows:
            k = max(0, int((now - r["created"]) // 86400))
            d = out.setdefault(k, {"day": k, "cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0, "runs": 0})
            d["cost_usd"] = round(d["cost_usd"] + (r["cost_usd"] or 0), 6)
            d["input_tokens"] += r["input_tokens"] or 0
            d["output_tokens"] += r["output_tokens"] or 0
            d["runs"] += 1
        return [out[k] for k in sorted(out)]

    @app.get("/jobs/{job_id}")
    def detail(request: Request, job_id: str):
        item = row(job_id, auth(request))
        tail = ""
        startup = b""
        stored = artifacts(job_id) if item["status"] not in {"queued", "running"} else {}
        if "log_tail" in stored:
            startup = stored.get("log_head", b"")
            tail = stored["log_tail"].decode(errors="replace")
        else:
            log = root / "runs" / job_id / "scan.log"
            if not log.exists() and (saved := stored_progress(job_id)) and saved["log_tail"] is not None:
                tail = bytes(saved["log_tail"]).decode(errors="replace")  # running on another Worker
            if log.exists():
                startup = safe_artifact(log, limit=65536, prefix=True, expected_uid=item["scanner_uid"]) or b""
                data = scrub(job_id, safe_artifact(log, limit=16000, tail=True, expected_uid=item["scanner_uid"]))
                tail = data.decode(errors="replace") if data is not None else "Log unavailable"
        marker = "strix.runtime.caido_handle: Caido bootstrap failed"
        return public(item) | {
            "log": tail,
            "caido_startup_failed": marker.encode() in startup or marker in tail,
        }

    @app.post("/jobs/{job_id}/cancel")
    async def cancel(request: Request, job_id: str):
        viewer = auth(request)
        item = row(job_id, viewer)
        if item["status"] in {"queued", "running"}:
            with database() as c:
                if c.execute("UPDATE jobs SET status='cancelled',ended=?,cancel_requested=TRUE WHERE id=? AND status IN ('queued','running') RETURNING id",
                             (time.time(), job_id)).fetchone():
                    event(c, job_id, viewer, "cancel")
                c.execute("DELETE FROM job_credentials WHERE job_id=?", (job_id,))
            if proc := processes.get(job_id):  # on another replica, its lease upkeep stops it within HEARTBEAT_SECONDS
                await terminate(proc)
        return public(row(job_id, viewer))

    class BudgetChange(BaseModel):
        budget_usd: float = Field(gt=0, le=1000)

    @app.post("/jobs/{job_id}/budget")
    async def raise_budget(request: Request, job_id: str, data: BudgetChange):
        """Raise a queued or running assessment's budget, within the per-scan and combined caps."""
        viewer = auth(request)
        item = row(job_id, viewer)
        new = round(data.budget_usd, 2)
        if item["status"] not in {"queued", "running"}:
            raise HTTPException(409, "Only a queued or running assessment's budget can be raised")
        current = item["budget_usd"] or json.loads(item["scan"])["budget_usd"]
        if new <= current + 1e-9:
            raise HTTPException(409, f"Enter an amount above the current budget of ${current:.2f}")
        ceiling = float(os.environ.get("MAX_SCAN_BUDGET_USD", "1"))
        if new > ceiling + 1e-9:
            raise HTTPException(422, f"The most one assessment may spend is ${ceiling:.2f}")
        with database() as c:
            c.execute("SELECT pg_advisory_xact_lock(7406311)")  # same lock as claim(): the combined cap stays true
            cap = total_budget_cap()
            status = c.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()["status"]  # re-read under the lock
            if status == "queued" and cap is not None and new > cap + 1e-9:
                raise HTTPException(422, f"Running assessments may spend ${cap:.2f} combined, so a queued one can't be given more")
            if status == "running" and cap is not None:
                others = c.execute("SELECT COALESCE(sum(budget_usd), 0) AS s FROM jobs WHERE status='running' AND id<>?", (job_id,)).fetchone()["s"]
                if others + new > cap + 1e-9:
                    raise HTTPException(422, f"Running assessments may spend ${cap:.2f} combined; ${max(cap - others, 0):.2f} is left for this one")
            done = c.execute("UPDATE jobs SET budget_usd=?, scan=(scan::jsonb || jsonb_build_object('budget_usd', ?::double precision))::text "
                             "WHERE id=? AND status IN ('queued','running') RETURNING id", (new, new, job_id)).fetchone()
            if done is not None:
                event(c, job_id, viewer, "budget", f"{new:.2f}")
        if done is None:
            raise HTTPException(409, "Only a queued or running assessment's budget can be raised")
        send_budgets()  # this Worker's scan now; another replica's within its next heartbeat
        return public(row(job_id, viewer))

    @app.get("/findings-artifacts")
    def findings_artifacts(request: Request, after: float = 0, after_id: str = Query("", max_length=64), limit: int = Query(100, ge=1, le=200)):
        """Findings artifacts ordered by (created, job_id), after a cursor: the Console has its own database and ingests
        these into its tracked findings."""
        auth(request)
        with database() as c:
            rows = c.execute("SELECT job_id, created, content FROM job_artifacts WHERE kind='findings' AND (created, job_id) > (?, ?) "
                             "ORDER BY created, job_id LIMIT ?", (after, after_id, limit)).fetchall()
        out = []
        for r in rows:
            try:
                content = json.loads(bytes(r["content"]))
            except ValueError:
                content = None
            out.append({"job_id": r["job_id"], "created": r["created"], "content": content})
        return out

    @app.get("/queue")
    def queue(request: Request):
        """What the Queue page shows: capacity, budget in use, and every queued or running scan (shared, like assessments)."""
        auth(request)
        now = time.time()
        with database() as c:
            workers = [dict(r) for r in c.execute("SELECT worker_id, slots, started, last_seen FROM workers WHERE last_seen >= ? ORDER BY started",
                                                   (now - WORKER_SEEN_SECONDS,))]
            running = [dict(r) for r in c.execute("SELECT id, owner, worker_id, budget_usd FROM jobs WHERE status='running'")]
            listed = [{"id": r["id"], "workspace_id": r["workspace_id"], "started_by": r["owner"], "status": r["status"], "worker_id": r["worker_id"]}
                      for r in c.execute("SELECT id, workspace_id, owner, status, worker_id FROM jobs WHERE status IN ('queued','running') ORDER BY created")]
            blocked = waiting_for_budget(c, budget_cap=total_budget_cap())
        for w in workers:
            mine = [r for r in running if r["worker_id"] == w["worker_id"]]
            w |= {"running": len(mine), "jobs": [r["id"] for r in mine]}
        return {"running": len(running), "max_concurrent": sum(w["slots"] for w in workers),
                "budget_in_use": round(sum(r["budget_usd"] or 0 for r in running), 4),
                "budget_cap": total_budget_cap(), "waiting_for_budget": blocked, "workers": workers, "jobs": listed, "now": now}

    @app.post("/jobs/{job_id}/archive")
    def archive(request: Request, job_id: str):
        viewer = auth(request)
        item = row(job_id, viewer)
        if item["status"] in {"queued", "running"}:
            raise HTTPException(409, "Stop the assessment before archiving it")
        with database() as c:
            c.execute("INSERT INTO job_archives VALUES (?,?,?) ON CONFLICT(job_id, owner) DO NOTHING", (job_id, viewer, time.time()))
        return public(row(job_id, viewer))

    @app.delete("/jobs/{job_id}")
    def delete_job(request: Request, job_id: str):
        """Delete a finished assessment the viewer archived: its row, artifacts, progress, sealed credentials, archive marks
        and run folder. The deletion itself stays in job_events."""
        viewer = auth(request)
        item = row(job_id, viewer)
        if item["status"] in {"queued", "running"}:
            raise HTTPException(409, "Stop the assessment before deleting it")
        if not item["archived"]:
            raise HTTPException(409, "Archive the assessment before deleting it")
        with database() as c:
            for table in ("job_artifacts", "job_progress", "job_credentials", "job_archives"):
                c.execute(f"DELETE FROM {table} WHERE job_id=?", (job_id,))
            c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            event(c, job_id, viewer, "delete")
        shutil.rmtree(root / "runs" / job_id, ignore_errors=True)  # this job's folders only
        shutil.rmtree(job_workspace(job_id), ignore_errors=True)
        return {"deleted": job_id}

    @app.post("/jobs/{job_id}/restore")
    def restore(request: Request, job_id: str):
        viewer = auth(request)
        row(job_id, viewer)
        with database() as c:
            c.execute("DELETE FROM job_archives WHERE job_id=? AND owner=?", (job_id, viewer))
        return public(row(job_id, viewer))

    @app.get("/jobs/{job_id}/progress")
    def progress(request: Request, job_id: str):
        item = row(job_id, auth(request))
        base = {"now": time.time(), "steps": [], "agents": [], "findings": dict.fromkeys(SEVERITIES, 0)}
        if item["status"] == "queued":
            return base | {"live": True, "phase": "queued", "last_activity": None}
        saved = stored_progress(job_id)
        if item["status"] != "running":
            last = dict(saved["snapshot"]) if saved else {}
            return base | last | {"live": False, "phase": item["status"], "last_activity": last.get("last_activity")}
        folder = root / "runs" / job_id
        if (folder / "scan.log").exists():
            data, _ = live_progress(item, folder, job_workspace(job_id))
        elif saved:
            data = dict(saved["snapshot"])  # running on another Worker: its last snapshot
        else:
            data = empty_progress() | {"phase": "starting"}
        return base | data | {"live": True}

    @app.get("/jobs/{job_id}/agent-map")
    def agent_map(request: Request, job_id: str):
        row(job_id, auth(request))
        if (data := artifacts(job_id).get("agent_map")) is None:
            raise HTTPException(404, "No step map was recorded for this assessment")
        return Response(data, media_type="application/json")

    @app.get("/jobs/{job_id}/events")
    def run_events(request: Request, job_id: str):
        row(job_id, auth(request))
        if (data := artifacts(job_id).get("run_events")) is None:
            raise HTTPException(404, "No activity was recorded for this assessment")
        return Response(data, media_type="application/json")

    @app.get("/jobs/{job_id}/report")
    def report(request: Request, job_id: str):
        item = row(job_id, auth(request))
        if item["status"] not in {"completed", "failed", "timed_out", "cancelled", "interrupted"}:
            raise HTTPException(409, "The scan has not finished")
        if (data := artifacts(job_id).get("report")) is not None:
            return Response(data, media_type="text/plain")
        raise HTTPException(404, "No report artifact was produced; inspect scan status and logs")

    @app.get("/jobs/{job_id}/findings-detail")
    def findings_detail(request: Request, job_id: str):
        """Findings with reproduction details, for the Console's assessment report only."""
        item = row(job_id, auth(request))
        if (data := artifacts(job_id).get("findings_detail")) is not None:
            return Response(data, media_type="application/json")
        raise HTTPException(404, "No reproduction details were kept for this assessment")

    return app
