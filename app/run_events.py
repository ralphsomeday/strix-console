"""What the agents of one run did, in order, and what they touched: the data behind the Graph, Timeline and Coverage tabs.

Read from Strix's run folder at the end of the run (.state/agents.json, .state/agents.db, vulnerabilities.json) with
the Step map's rules: only files owned by the scan user, tool name + one key argument per step, texts clipped. Tool
output is never kept, except the URLs on pages a browser opened ("seen, not tested"). Every URL loses its query string
and fragment, and anything that looks like a credential in a step text is masked.
"""
from __future__ import annotations

import json
import re
import sqlite3
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .findings import normalise_path
from .progress import SEVERITIES, _clip, _iso, _owned, _read_json

QUIET = {"think"}  # private reasoning: never shown, not even as a step
NOT_TOUCHING = {"think", "create_note", "update_note", "list_notes", "get_note", "delete_note", "create_agent",
                "agent_finish", "finish_scan", "send_message_to_agent", "wait_for_agents", "view_agent_graph", "stop_agent"}
FINAL = {"completed", "failed", "stopped", "cancelled", "finished", "error"}
URL = re.compile(r"https?://[^\s'\"<>`)\]}]+", re.I)
LINK = re.compile(r"""(?:href|src)\s*=\s*["']([^"'#][^"']*)["']""", re.I)
WORDS = r"password|passwd|pwd|secret|api[_-]?key|access[_-]?token|token|session(?:id)?|cookie|authorization|auth"
CREDENTIAL = re.compile(
    r"(?i)\b(bearer|basic|token)\s+[^\s'\"]+"                                     # Bearer abc
    r"|((?:" + WORDS + r")[\"']?\s*[=:]\s*[\"']?)(?:(?:bearer|basic)\s+)?[^\s'\"&,;}]+"  # password="x", "token": "x"
    r"|((?:^|\s)(?:-u\s*|--user[\s=]))\S+"                                          # curl -u user:pass
    r"|(\s-p)(?=\S)\S+"                                                               # mysql -ppass
    r"|eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]*"                                               # a JWT on its own
    r"|\b[\w.%-]+:[^\s@/'\"]+@")                                                     # user:pass@host
MAX_PATHS = 2000
NAME_ONLY = {"update_note", "list_notes", "get_note", "delete_note", "send_message_to_agent", "agent_finish",
             "finish_scan", "wait_for_agents", "view_agent_graph", "stop_agent"}  # free-text arguments: the tool name says enough
STEP_KEYS = ("action", "command", "url", "target", "path", "query", "code")


def _mask(m: re.Match) -> str:
    if m.group(1):
        return m.group(1) + " •••"
    for g in (2, 3, 4):
        if m.group(g):
            return m.group(g) + "•••"
    return "•••@" if m.group(0).endswith("@") else "•••"


def _url(m: re.Match) -> str:
    url = m.group(0).split("?", 1)[0].split("#", 1)[0]
    return re.sub(r"^(https?://)[^/@\s]*@", r"\1", url, flags=re.I)


def scrub(text) -> str:
    """Text safe to keep and show: URLs without user, query or fragment, credentials masked."""
    return CREDENTIAL.sub(_mask, URL.sub(_url, str(text)))


def clean(text, limit: int) -> str | None:
    return _clip(scrub(text), limit) or None if text else None


def host_key(url: str) -> str | None:
    """The Coverage key of a URL's host: lower case, no trailing dot, IPv6 in brackets, the port when not the default."""
    try:
        parts = urlsplit(str(url).strip())
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not host:
        return None
    if ":" in host:
        host = f"[{host}]"
    if port and port != {"http": 80, "https": 443}[scheme]:
        host = f"{host}:{port}"
    return host


def bare_host(key: str) -> str:
    return key[1:key.index("]")] if key.startswith("[") and "]" in key else key.split(":")[0]


def _step_text(name: str, args: dict) -> str:
    if name == "create_note":
        return f"create_note · {args.get('title')}"
    if name == "create_agent":
        return f"create_agent · {args.get('name')}"
    if name == "create_vulnerability_report":
        return f"create_vulnerability_report · {args.get('title')}"
    if name in NAME_ONLY:
        return name
    parts = [str(args[k]) for k in STEP_KEYS if isinstance(args.get(k), (str, int, float))][:2]
    return f"{name} · {' '.join(parts)}" if parts else name


def _args(item: dict) -> dict:
    try:
        args = json.loads(item.get("arguments") or "{}")
    except (TypeError, ValueError):
        return {}
    return args if isinstance(args, dict) else {}


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


class Coverage:
    def __init__(self):
        self.hosts: dict[str, dict] = {}
        self.count = 0
        self.dropped = 0

    def add(self, url: str, agent: str | None, at: str, tested: bool) -> None:
        host = host_key(url)
        if not host:
            return
        try:
            path = normalise_path(urlsplit(url.strip()).path or "/")
        except ValueError:
            return
        entry = self.hosts.get(host, {}).get("paths", {}).get(path)
        if entry is None:
            if self.count >= MAX_PATHS:
                self.dropped += 1
                return
            self.count += 1
            entry = self.hosts.setdefault(host, {"paths": {}})["paths"][path] = {"tested": [], "first": at}
        if tested and agent and agent not in entry["tested"]:
            entry["tested"].append(agent)

    def result(self) -> dict:
        return {"hosts": self.hosts, "paths_dropped": self.dropped}


def build_run_events(run_dir: Path, *, expected_uid: int, cap_bytes: int = 2_000_000) -> dict | None:
    state = run_dir / ".state"
    graph = _read_json(state / "agents.json", expected_uid)
    db = state / "agents.db"
    if not isinstance(graph, dict) or not _owned(db, expected_uid):
        return None
    statuses = graph.get("statuses") if isinstance(graph.get("statuses"), dict) else {}
    names = graph.get("names") if isinstance(graph.get("names"), dict) else {}
    parents = graph.get("parent_of") if isinstance(graph.get("parent_of"), dict) else {}
    by_name = {str(v): k for k, v in names.items()}
    steps: dict[str, int] = {}
    first: dict[str, str] = {}
    last: dict[str, str] = {}
    created: dict[str, tuple[str, str]] = {}  # agent id -> (time, task) from the parent's create_agent call
    finished: dict[str, dict] = {}
    reports: dict[tuple[str, str], str] = {}
    events: list[dict] = []
    coverage = Coverage()
    calls: dict[str, tuple[str, dict]] = {}  # call id -> (tool, args), to read the page a browser call opened
    last_call: dict[str, tuple[str, dict]] = {}
    page: dict[str, str] = {}  # agent -> URL of the page its browser shows
    scan_end = None
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute("select session_id, message_data, created_at from agent_messages order by id")
            for agent, data, stamp in rows:
                try:
                    item = json.loads(data)
                except (TypeError, ValueError):
                    continue
                if not isinstance(item, dict):
                    continue
                at = _iso(stamp)
                kind = item.get("type")
                if kind == "function_call":
                    name, args = str(item.get("name") or "tool"), _args(item)
                    steps[agent] = steps.get(agent, 0) + 1
                    first.setdefault(agent, at)
                    last[agent] = at
                    if item.get("call_id"):
                        calls[str(item["call_id"])] = (name, args)
                    last_call[agent] = (name, args)
                    if name == "create_agent" and isinstance(args.get("name"), str):
                        child = by_name.get(args["name"])
                        if child and child not in created:
                            created[child] = (at, clean(args.get("task"), 600))
                    elif name == "agent_finish":
                        finished[agent] = {"at": at, "summary": clean(args.get("result_summary"), 1000),
                                           "success": args.get("success") is not False}
                    elif name == "finish_scan":
                        scan_end = {"kind": "scan_finished", "agent": agent, "at": at,
                                    "summary": clean(args.get("executive_summary"), 2000)}
                    elif name == "create_vulnerability_report":
                        reports.setdefault((agent, str(args.get("title") or "")), at)
                    elif name == "create_note" and args.get("title"):
                        events.append({"kind": "note", "agent": agent, "at": at, "title": _clip(scrub(args["title"]), 200)})
                    if name not in QUIET:
                        events.append({"kind": "step", "agent": agent, "at": at, "text": _clip(scrub(_step_text(name, args)), 200)})
                    if name not in NOT_TOUCHING:
                        base = None
                        for value in _strings(args):
                            for url in URL.findall(value):
                                coverage.add(url, agent, at, True)
                                base = base or url
                        if name == "create_vulnerability_report" and isinstance(args.get("endpoint"), str) and isinstance(args.get("target"), str):
                            coverage.add(urljoin(args["target"], args["endpoint"]), agent, at, True)
                        if name.startswith("browser") and base:
                            page[agent] = base
                elif kind == "function_call_output":
                    name, args = calls.get(str(item.get("call_id") or ""), last_call.get(agent, ("", {})))
                    if not name.startswith("browser"):
                        continue
                    output = item.get("output")
                    output = output if isinstance(output, str) else json.dumps(output)
                    here = page.get(agent)
                    for link in LINK.findall(output[:500_000]):
                        link = unescape(link).strip()
                        if link.lower().startswith(("javascript:", "mailto:", "data:", "tel:")):
                            continue
                        coverage.add(urljoin(here, link) if here else link, agent, at, False)
                    for url in URL.findall(output[:500_000]):
                        coverage.add(url, agent, at, False)
                elif item.get("role") == "assistant":
                    first.setdefault(agent, at)
                    last[agent] = at
        finally:
            conn.close()
    except sqlite3.Error:
        return None

    ids = list(dict.fromkeys([*statuses, *parents, *steps, *first]))
    vulns = _read_json(run_dir / "vulnerabilities.json", expected_uid)
    end = max(last.values(), default=None)
    for vuln in vulns if isinstance(vulns, list) else []:
        if not isinstance(vuln, dict):
            continue
        agent = vuln.get("agent_id") if vuln.get("agent_id") in ids else None
        if agent is None:  # no usable agent id: the agent that filed a report with this title reported it
            agent = next((a for (a, t) in reports if t == str(vuln.get("title") or "")), None)
        title = title_key(vuln.get("title") or "Untitled finding")
        level = str(vuln.get("severity") or "").lower().strip()
        at = reports.get((agent, str(vuln.get("title") or ""))) or (last.get(agent) if agent else None) or end
        events.append({"kind": "finding", "agent": agent, "at": at, "title": title,
                       "severity": level if level in SEVERITIES else "low", "method": _clip(str(vuln.get("method") or ""), 10) or None,
                       "endpoint": _clip(scrub(str(vuln.get("endpoint") or "")), 300) or None,
                       "target": _clip(scrub(str(vuln.get("target") or "")), 300) or None})
    finishers = {scan_end["agent"]} if scan_end else set()
    for agent in ids:
        start = created.get(agent, (None, None))[0] or first.get(agent)
        if start:
            events.append({"kind": "agent_started", "agent": agent, "at": start, "task": created.get(agent, (None, None))[1]})
        if agent in finished:
            events.append({"kind": "agent_finished", "agent": agent, **finished[agent]})
        elif agent not in finishers and str(statuses.get(agent, "")).lower() in FINAL and last.get(agent):
            events.append({"kind": "agent_finished", "agent": agent, "at": last[agent], "summary": None,
                           "success": str(statuses.get(agent)).lower() == "completed"})
    if scan_end:
        events.append(scan_end)
    order = {"agent_started": 0, "step": 1, "note": 2, "finding": 3, "agent_finished": 4, "scan_finished": 5}
    events = [e for e in events if e.get("at")]
    events.sort(key=lambda e: (e["at"], order[e["kind"]]))
    agents = [{"id": _clip(str(a), 80), "name": _clip(str(names.get(a, a)), 80),
               "parent": parents.get(a) if isinstance(parents.get(a), str) else None,
               "status": _clip(str(statuses.get(a, "unknown")), 30), "steps": steps.get(a, 0),
               "task": created.get(a, (None, None))[1], "summary": finished.get(a, {}).get("summary"),
               "success": finished.get(a, {}).get("success"), "first": first.get(a), "last": last.get(a)} for a in ids]
    started = min((e["at"] for e in events), default=None)
    result = {"version": 1, "partial": False, "started": started, "agents": agents, "events": events,
              "coverage": coverage.result(), "steps_dropped": 0}
    return _cap(result, cap_bytes)


def title_key(title) -> str:
    """A finding title as the events keep it, so the Console can match its own findings to them."""
    return _clip(scrub(title), 200)


def _cap(result: dict, cap_bytes: int) -> dict:
    """Drop the oldest steps of each agent until the whole fits; milestones always stay."""
    if len(json.dumps(result)) <= cap_bytes:
        return result
    total = sum(1 for e in result["events"] if e["kind"] == "step")
    keep = max((sum(1 for e in result["events"] if e["kind"] == "step" and e["agent"] == a["id"]) for a in result["agents"]), default=0)
    while keep > 0:
        keep //= 2
        seen: dict[str, int] = {}
        kept = []
        for e in reversed(result["events"]):
            if e["kind"] == "step":
                seen[e["agent"]] = seen.get(e["agent"], 0) + 1
                if seen[e["agent"]] > keep:
                    continue
            kept.append(e)
        trial = dict(result, events=kept[::-1])
        trial["steps_dropped"] = total - sum(1 for e in trial["events"] if e["kind"] == "step")
        if len(json.dumps(trial)) <= cap_bytes or keep == 0:
            return trial
    return result


def from_agent_map(agent_map: dict) -> dict:
    """The same shape from an older run's Step map: no tasks, summaries, notes or pages seen, so it says partial."""
    coverage = Coverage()
    events: list[dict] = []
    agents = []
    for a in agent_map.get("agents") or []:
        if not isinstance(a, dict) or not a.get("id"):
            continue
        agent = str(a["id"])
        agents.append({"id": agent, "name": a.get("name") or agent, "parent": a.get("parent"), "status": a.get("status") or "unknown",
                       "steps": a.get("steps") or 0, "task": None, "summary": None, "success": None,
                       "first": a.get("first"), "last": a.get("last")})
        if a.get("first"):
            events.append({"kind": "agent_started", "agent": agent, "at": a["first"], "task": None})
        for t in a.get("timeline") or []:
            if not isinstance(t, dict) or not t.get("at"):
                continue
            text = scrub(t.get("text") or "")
            events.append({"kind": "step", "agent": agent, "at": t["at"], "text": _clip(text, 200)})
            if t.get("kind") == "tool":
                for url in URL.findall(str(t.get("text") or "")):
                    if not url.endswith("…"):
                        coverage.add(url, agent, t["at"], True)
        if a.get("last") and str(a.get("status", "")).lower() in FINAL:
            events.append({"kind": "agent_finished", "agent": agent, "at": a["last"], "summary": None,
                           "success": str(a.get("status")).lower() == "completed"})
    order = {"agent_started": 0, "step": 1, "agent_finished": 4}
    events.sort(key=lambda e: (e["at"], order[e["kind"]]))
    return {"version": 1, "partial": True, "started": min((e["at"] for e in events), default=None), "agents": agents,
            "events": events, "coverage": coverage.result(), "steps_dropped": 0}
