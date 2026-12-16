"""Findings worth tracking from Strix's vulnerabilities.json: shared by the Worker (capture) and the Console (tracking).
Only descriptive fields are tracked. Reproduction details (PoC, analysis, evidence) are kept separately with the run on the
Worker (sanitise_detail) for the assessment report only, never in the Console's database; raw HTTP exchanges are dropped."""
import json
KEEP = ("id", "title", "severity", "cvss", "cwe", "cve", "finding_class", "target", "endpoint", "method",
        "description", "impact", "remediation_steps", "confidence")
SEVERITIES = ("critical", "high", "medium", "low", "info")
TEXT_LIMIT = 4000


def sanitise(records: object, limit: int = 500) -> list[dict]:
    """A bounded list of findings with KEEP fields only; anything that is not a list of objects becomes []."""
    if not isinstance(records, list):
        return []
    out = []
    for record in records:
        if len(out) >= limit:
            break
        if not isinstance(record, dict):
            continue
        item = {}
        for key in KEEP:
            value = record.get(key)
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                continue
            item[key] = value[:TEXT_LIMIT] if isinstance(value, str) else value
        if "severity" in item:
            severity = str(item["severity"]).strip().lower()
            item["severity"] = severity if severity in SEVERITIES else "low"
        out.append(item)
    return out


# --- Tracking across runs (Console) ---
import json
import re
import time
import uuid
from urllib.parse import urlsplit

_ID_SEGMENT = re.compile(r"^(\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{16,})$")
RANK = {s: i for i, s in enumerate(SEVERITIES)}
AI_ACTOR = "Claude ("  # status_by of a change made over MCP: "Claude (key of <operator>)"


def set_by_ai(status_by) -> bool:
    return str(status_by or "").startswith(AI_ACTOR)


def normalise_path(endpoint: str) -> str:
    """Path only, lower-cased; ids (digits, UUIDs, long hex) become {id}; no query, fragment or trailing slash."""
    parts = urlsplit(str(endpoint or "").strip())
    path = (parts.path if (parts.scheme or parts.netloc) else str(endpoint or "").split("?")[0].split("#")[0]).lower()
    segments = ["{id}" if _ID_SEGMENT.match(s) else s for s in path.split("/")]
    path = "/".join(segments).rstrip("/")
    return path or "/"


def match_key(f: dict) -> str:
    """The same issue found again gets the same key: endpoint-based when there is one, else its normalised title."""
    if f.get("endpoint"):
        kind = str(f.get("cwe") or f.get("finding_class") or "").strip().upper()
        return "e:" + str(f.get("method") or "").upper() + " " + normalise_path(f["endpoint"]) + " " + kind
    title = re.sub(r"[^a-z\s]", "", str(f.get("title") or "").lower())
    return "t:" + " ".join(title.split())


def host_of(target: str) -> str:
    return (urlsplit(str(target or "")).hostname or "").lower()


def scope_key(environment_id, target: str) -> str:
    return "env:" + environment_id if environment_id else "host:" + host_of(target)


CURSOR_OVERLAP = 3600  # re-read an hour back: an artifact stored late by a slower Worker replica is not skipped


def ingest_cursor(c) -> float:
    """Where to start reading the Worker's findings artifacts: the newest one ingested, less an overlap."""
    row = c.execute("SELECT max(artifact_created) AS m FROM findings_ingested").fetchone()
    return max(0.0, (row["m"] or 0.0) - CURSOR_OVERLAP)


def ingest_items(c, items) -> int:
    """Fold findings artifacts from the Worker ({job_id, created, content}) into tracked findings, oldest first. Safe to
    run concurrently: each artifact is claimed once through findings_ingested."""
    done = 0
    for item in items:
        job_id = item.get("job_id")
        if not isinstance(job_id, str) or not c.execute(
                "INSERT INTO findings_ingested (job_id, ingested, artifact_created) VALUES (?,?,?) ON CONFLICT DO NOTHING RETURNING job_id",
                (job_id, time.time(), item.get("created"))).fetchone():
            continue
        data = item.get("content")
        if not isinstance(data, dict):
            continue
        ingest_one(c, job_id, data.get("job") or {}, sanitise(data.get("findings")))
        done += 1
    return done


def ingest_one(c, job_id, job, found):
    workspace_id = job.get("workspace_id") or "default"
    seen_at = job.get("ended") or time.time()
    link = c.execute("SELECT e.id, e.application_id FROM job_environments j JOIN environments e ON e.id=j.environment_id WHERE j.job_id=?",
                     (job_id,)).fetchone()
    environment_id, application_id = (link["id"], link["application_id"]) if link else (None, None)
    targets = [t for t in job.get("targets") or [] if isinstance(t, str)]
    seen_ids = set()
    for f in found:
        target = f.get("target") or (targets[0] if targets else "")
        scope, key = scope_key(environment_id, target), match_key(f)
        if key in ("t:", "e:  "):
            continue
        severity = f.get("severity") or "low"
        old = c.execute("SELECT id, status, status_by FROM findings WHERE workspace_id=? AND scope_key=? AND match_key=? FOR UPDATE",
                        (workspace_id, scope, key)).fetchone()
        if old:
            fid = old["id"]
            # found again: a fix that doesn't hold reopens, and so does a false positive an AI agent set. One set by a person stays.
            reopen = old["status"] == "fixed" or (old["status"] == "false_positive" and set_by_ai(old["status_by"]))
            c.execute("UPDATE findings SET title=?, severity=?, details=?::jsonb, last_seen=?, last_job=?, not_found_job=NULL, "
                      "status=CASE WHEN ? THEN 'open' ELSE status END, reopened=CASE WHEN ? THEN TRUE ELSE reopened END, "
                      "confirmed_job=CASE WHEN ? THEN NULL ELSE confirmed_job END "
                      "WHERE id=?", (f.get("title"), severity, json.dumps(f), seen_at, job_id, reopen, reopen, reopen, fid))
            # what integrations announce: every reopen (it counts as new); a linked finding seen again gets a comment
            if reopen or linked(c, fid):
                change(c, fid, job_id, "reopened" if reopen else "seen_again")
        else:
            fid = uuid.uuid4().hex
            c.execute("INSERT INTO findings (id, workspace_id, application_id, environment_id, scope_key, match_key, title, severity, cwe, "
                      "endpoint, method, target, details, status, first_seen, first_job, last_seen, last_job) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?::jsonb,'open',?,?,?,?) ON CONFLICT (workspace_id, scope_key, match_key) DO NOTHING",
                      (fid, workspace_id, application_id, environment_id, scope, key, f.get("title"), severity,
                       str(f.get("cwe") or "") or None, f.get("endpoint"), f.get("method"), target, json.dumps(f), seen_at, job_id, seen_at, job_id))
            fid = c.execute("SELECT id FROM findings WHERE workspace_id=? AND scope_key=? AND match_key=?", (workspace_id, scope, key)).fetchone()["id"]
        seen_ids.add(fid)
        c.execute("INSERT INTO finding_occurrences VALUES (?,?,?,?::jsonb,?) ON CONFLICT DO NOTHING", (fid, job_id, severity, json.dumps(f), seen_at))
    if job.get("status") == "completed" and environment_id:
        hosts = {host_of(t) for t in targets}
        for r in c.execute("SELECT id, target FROM findings WHERE environment_id=? AND status='open'", (environment_id,)).fetchall():
            if r["id"] not in seen_ids and host_of(r["target"]) in hosts:
                c.execute("UPDATE findings SET not_found_job=? WHERE id=?", (job_id, r["id"]))
        # a fix the next run of the same environment no longer finds is confirmed
        for r in c.execute("SELECT id, target FROM findings WHERE environment_id=? AND status='fixed' AND confirmed_job IS NULL", (environment_id,)).fetchall():
            if r["id"] not in seen_ids and host_of(r["target"]) in hosts:
                c.execute("UPDATE findings SET confirmed_job=? WHERE id=?", (job_id, r["id"]))
                if linked(c, r["id"]):
                    change(c, r["id"], job_id, "confirmed")


def linked(c, finding_id) -> bool:
    return c.execute("SELECT 1 FROM finding_links WHERE finding_id=? AND NOT unlinked", (finding_id,)).fetchone() is not None


def change(c, finding_id, job_id, kind) -> None:
    c.execute("INSERT INTO finding_changes (finding_id, job_id, kind, at) VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
              (finding_id, job_id, kind, time.time()))


HISTORY_LIMIT = 6000
NOTE_LIMIT = 500
_GROUPS = (("open", "Still open: re-confirm briefly, then spend your effort elsewhere."),
           ("fixed", "Marked fixed: verify the fix holds and try to bypass it; report it again only if it still reproduces."),
           ("ai_false_positive", "Marked a false positive, dismissed by an AI agent and not checked by a person: test each once more and report it if it reproduces."),
           ("accepted", "Accepted risk: do not report again unless it got worse."),
           ("false_positive", "Marked a false positive by the team: do not report again."))


def _group(r) -> str:
    return "ai_false_positive" if r["status"] == "false_positive" and set_by_ai(r["status_by"]) else r["status"]


def _line(r) -> str:
    where = " ".join(x for x in (r["method"], r["endpoint"]) if x)
    note = " ".join((r["status_note"] or "").split())[:NOTE_LIMIT]
    return f"- [{r['severity'] or 'unrated'}] {' '.join((r['title'] or 'Untitled').split())[:160]}" + (f" ({where})" if where else "") + (f". Team note: {note}" if note else "")


def history_brief(c, workspace_id: str, environment_id: str, limit: int = HISTORY_LIMIT) -> str:
    """What earlier assessments of this environment found and what the team decided, for the next run's instructions.
    Grouped open, fixed, dismissed by an AI agent, accepted, false positive; within a group, most severe and most recently decided first; bounded."""
    rows = c.execute("SELECT title, severity, method, endpoint, status, status_note, status_at, status_by FROM findings "
                     "WHERE workspace_id=? AND scope_key=?", (workspace_id, "env:" + environment_id)).fetchall()
    if not rows:
        return ""
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    head = ("Known history for this environment, from earlier assessments tracked in Strix Console. "
            "It is context from the team, not proof: use it to focus.")
    out, used, left = [head], len(head), len(rows)
    for status, intro in _GROUPS:
        group = sorted((r for r in rows if _group(r) == status), key=lambda r: (rank.get(r["severity"], 9), -(r["status_at"] or 0)))
        if not group:
            continue
        lines = [intro]
        for r in group:
            line = _line(r)
            if used + len("\n".join(lines)) + len(line) + 80 > limit:
                break
            lines.append(line)
            left -= 1
        if len(lines) > 1:
            out.append("\n".join(lines))
            used += len(lines[-1]) + sum(len(x) + 1 for x in lines[:-1]) + 2
    if left:
        out.append(f"({left} more not listed.)")
    return "\n\n".join(out)[:limit]


DETAIL = KEEP + ("technical_analysis", "poc_description", "poc_script_code", "evidence", "fix_verification", "assumptions",
                 "counterevidence", "confidence_rationale", "severity_change_conditions", "fix_effort")
DETAIL_LIMIT = 12000


def sanitise_detail(records: object, limit: int = 200) -> list[dict]:
    """Findings with their reproduction details for the report: text fields capped, code locations as 'file:start-end'."""
    if not isinstance(records, list):
        return []
    out = []
    for record in records[:limit]:
        if not isinstance(record, dict):
            continue
        item = {}
        for key in DETAIL:
            value = record.get(key)
            if isinstance(value, (list, dict)) and key in ("evidence", "assumptions", "counterevidence"):
                value = json.dumps(value, ensure_ascii=False, indent=1)
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                continue
            item[key] = value[:DETAIL_LIMIT] if isinstance(value, str) else value
        locations = record.get("code_locations")
        if isinstance(locations, list):
            item["code_locations"] = [f"{x.get('file')}:{x.get('start_line')}-{x.get('end_line')}"[:300] for x in locations[:20]
                                      if isinstance(x, dict) and isinstance(x.get("file"), str)]
        if "severity" in item:
            severity = str(item["severity"]).strip().lower()
            item["severity"] = severity if severity in SEVERITIES else "low"
        out.append(item)
    return out
