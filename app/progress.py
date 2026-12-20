"""Live progress of a running Strix scan, read from its run folder.

Strix 1.8.1 keeps its live state in ``strix_runs/<run>/``: agent names and statuses in
``.state/agents.json``, every agent message and tool call in ``.state/agents.db`` (SQLite, WAL,
table ``agent_messages``), and findings in ``vulnerabilities.json``. The scan process owns and
writes these files; this module only reads them, refuses symlinks and files owned by anyone but
the scan user, and never returns tool output (which can hold target response bodies).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path

SEVERITIES = ("critical", "high", "medium", "low", "info")
_ARG_KEYS = ("action", "command", "url", "target", "path", "query", "code")
_RUN_NAME = re.compile(rb"Output\s+strix_runs/([A-Za-z0-9][A-Za-z0-9._-]{0,200})")


def empty() -> dict:
    return {"agents": [], "findings": dict.fromkeys(SEVERITIES, 0), "found": [], "steps": [], "last_activity": None, "usage": None}


LIVE_FINDINGS = 50
LIVE_TEXT = 600


def live_findings(vulns, names: dict) -> list[dict]:
    """The newest findings of a running scan for the live view, in file order (new ones arrive at the end): the tracked
    fields only (findings.KEEP, so never the PoC, evidence or HTTP exchanges), the agent named, and n, the place in the
    file, as a stable key. The Worker redacts the snapshot and only then cuts long text (clip_found)."""
    from .findings import sanitise
    records = [v for v in vulns if isinstance(v, dict)] if isinstance(vulns, list) else []
    start = max(0, len(records) - LIVE_FINDINGS)
    out = []
    for n, (raw, item) in enumerate(zip(records[start:], sanitise(records[start:], limit=LIVE_FINDINGS)), start):
        item.pop("id", None)
        item.setdefault("severity", "low")
        agent = raw.get("agent_id")
        item["agent"] = _clip(names.get(agent), 80) if isinstance(agent, str) and isinstance(names.get(agent), str) else None
        item["n"] = n
        out.append(item)
    return out


def clip_found(found) -> list[dict]:
    """Long text cut for the live view (at most ~90 KB per poll). Run after redaction, so a secret that crosses the cut
    is already gone and never leaves a prefix behind."""
    out = []
    for item in found if isinstance(found, list) else []:
        if isinstance(item, dict):
            out.append({k: (v if not isinstance(v, str) or len(v) <= LIVE_TEXT else v[: LIVE_TEXT - 1] + "…") for k, v in item.items()})
    return out


def run_name_from_log(head: bytes) -> str | None:
    """The run folder name Strix prints in its start banner ("Output  strix_runs/<name>")."""
    match = _RUN_NAME.search(head or b"")
    name = match.group(1).decode() if match else None
    return name if name and ".." not in name else None


def _owned(path: Path, uid: int) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_uid == uid and info.st_nlink == 1


def _read_json(path: Path, uid: int, limit: int = 2_000_000):
    if not _owned(path, uid) or os.lstat(path).st_size > limit:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            return json.loads(f.read(limit))
    except (OSError, ValueError):
        return None


def _clip(text: str, size: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= size else text[: size - 1] + "…"


def _iso(value) -> str:
    try:
        parsed = datetime.fromisoformat(str(value).strip())
    except ValueError:
        return str(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _tool_text(item: dict) -> str:
    name = str(item.get("name") or "tool")
    try:
        args = json.loads(item.get("arguments") or "{}")
    except (TypeError, ValueError):
        args = {}
    detail = ""
    if isinstance(args, dict):
        parts = [str(args[k]) for k in _ARG_KEYS if isinstance(args.get(k), (str, int, float))]
        if not parts:
            parts = [str(v) for v in args.values() if isinstance(v, str)][:1]
        detail = " ".join(parts[:2])
    return _clip(f"{name} · {detail}" if detail else name, 200)


def _note_text(item: dict) -> str:
    content = item.get("content")
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    return _clip(content or "", 200)


def _steps(db: Path, uid: int, names: dict, limit: int) -> list[dict]:
    if not _owned(db, uid):
        return []
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "select session_id, message_data, created_at from agent_messages order by id desc limit 400"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    steps = []
    for agent_id, data, created in reversed(rows):
        try:
            item = json.loads(data)
        except (TypeError, ValueError):
            continue
        if not isinstance(item, dict):
            continue
        kind, text = None, ""
        if item.get("type") == "function_call":
            kind, text = "tool", _tool_text(item)
        elif item.get("role") == "assistant" and item.get("type") in (None, "message"):
            kind, text = "note", _note_text(item)
        if kind and text:
            steps.append({"at": _iso(created), "agent": names.get(agent_id, "Agent"), "kind": kind, "text": text})
    return steps[-limit:]


def _step_counts(db: Path, uid: int) -> dict:
    """Tool calls per agent so far: about one per agent step, to compare with the run's steps-per-agent limit."""
    if not _owned(db, uid):
        return {}
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute("select session_id, count(*) from agent_messages "
                                "where json_extract(message_data, '$.type') = 'function_call' group by session_id").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {str(agent): int(count) for agent, count in rows}


def scan_progress(run_dir: Path, *, expected_uid: int, limit: int = 25) -> dict:
    result = empty()
    state = run_dir / ".state"
    agents = _read_json(state / "agents.json", expected_uid) or {}
    statuses = agents.get("statuses") if isinstance(agents, dict) else None
    names = agents.get("names") if isinstance(agents, dict) and isinstance(agents.get("names"), dict) else {}
    if isinstance(statuses, dict):
        counts = _step_counts(state / "agents.db", expected_uid)
        result["agents"] = [{"name": _clip(names.get(a, a), 80), "status": _clip(s, 30), "steps": counts.get(str(a), 0)}
                            for a, s in statuses.items()]
    vulns = _read_json(run_dir / "vulnerabilities.json", expected_uid)
    for vuln in vulns if isinstance(vulns, list) else []:
        severity = str(vuln.get("severity") or "").lower().strip() if isinstance(vuln, dict) else ""
        result["findings"][severity if severity in SEVERITIES else "low"] += 1
    result["found"] = live_findings(vulns, names)
    result["steps"] = _steps(state / "agents.db", expected_uid, names, limit)
    from .usage import usage_from_run_record
    result["usage"] = usage_from_run_record(_read_json(run_dir / "run.json", expected_uid) or {})
    times = []
    for path in (run_dir / "run.json", state / "agents.json", state / "agents.db", state / "agents.db-wal",
                 run_dir / "vulnerabilities.json"):
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_uid == expected_uid:
            times.append(info.st_mtime)
    result["last_activity"] = max(times) if times else None
    return result
