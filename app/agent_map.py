"""Agent map of a finished scan: which agent started which, each one's steps, findings and timeline.

Read from Strix's run folder (.state/agents.json, .state/agents.db, vulnerabilities.json) with the same
rules as the live view: only files owned by the scan user, tool name + one key argument, never tool output.
"""
from __future__ import annotations

import json
import sqlite3
from collections import deque
from pathlib import Path

from .progress import SEVERITIES, _clip, _iso, _note_text, _owned, _read_json, _tool_text


def build_agent_map(run_dir: Path, *, expected_uid: int, per_agent: int = 200, cap_bytes: int = 2_000_000) -> dict | None:
    state = run_dir / ".state"
    graph = _read_json(state / "agents.json", expected_uid)
    db = state / "agents.db"
    if not isinstance(graph, dict) or not _owned(db, expected_uid):
        return None
    statuses = graph.get("statuses") if isinstance(graph.get("statuses"), dict) else {}
    names = graph.get("names") if isinstance(graph.get("names"), dict) else {}
    parents = graph.get("parent_of") if isinstance(graph.get("parent_of"), dict) else {}
    steps: dict[str, int] = {}
    timelines: dict[str, deque] = {}
    first: dict[str, str] = {}
    last: dict[str, str] = {}
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute("select session_id, message_data, created_at from agent_messages order by id")
            for agent_id, data, created in rows:
                try:
                    item = json.loads(data)
                except (TypeError, ValueError):
                    continue
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "function_call":
                    kind, text = "tool", _tool_text(item)
                    steps[agent_id] = steps.get(agent_id, 0) + 1
                elif item.get("role") == "assistant" and item.get("type") in (None, "message"):
                    kind, text = "note", _note_text(item)
                else:
                    continue
                at = _iso(created)
                first.setdefault(agent_id, at)
                last[agent_id] = at
                if text:
                    timelines.setdefault(agent_id, deque(maxlen=per_agent)).append({"at": at, "kind": kind, "text": text})
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    findings: dict[str, int] = {}
    severities = dict.fromkeys(SEVERITIES, 0)
    vulns = _read_json(run_dir / "vulnerabilities.json", expected_uid)
    for vuln in vulns if isinstance(vulns, list) else []:
        if not isinstance(vuln, dict):
            continue
        level = str(vuln.get("severity") or "").lower().strip()
        severities[level if level in SEVERITIES else "low"] += 1
        if vuln.get("agent_id"):
            findings[vuln["agent_id"]] = findings.get(vuln["agent_id"], 0) + 1
    ids = list(dict.fromkeys([*statuses, *parents, *steps]))
    agents = [{"id": _clip(str(a), 80), "name": _clip(str(names.get(a, a)), 80),
               "parent": parents.get(a) if isinstance(parents.get(a), str) else None,
               "status": _clip(str(statuses.get(a, "unknown")), 30), "steps": steps.get(a, 0),
               "findings": findings.get(a, 0), "first": first.get(a), "last": last.get(a),
               "timeline": list(timelines.get(a, ()))} for a in ids]
    result = {"total_steps": sum(steps.values()), "agents": agents, "severities": severities}
    keep = per_agent
    while len(json.dumps(result)) > cap_bytes and keep > 0:
        keep //= 2
        for agent in agents:
            agent["timeline"] = agent["timeline"][-keep:] if keep else []
    return result
