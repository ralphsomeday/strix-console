"""The assessment report as Markdown, written so that a person or an AI agent can fix every finding from it alone:
each finding the Console tracks (status, note, where, when) with the reproduction steps kept with the run on the
Worker, most severe first with stable IDs (F-1, F-2 ...), then the Strix agent's own narrative as an appendix."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .run_time import duration_line, run_time

SEVERITIES = ("critical", "high", "medium", "low", "info")
STATUS = {"open": "Open", "fixed": "Fixed", "accepted": "Accepted risk", "false_positive": "False positive"}
NOT_CAPTURED = ("_Reproduction steps were not captured for this run. Assessments before Strix Console 0.14.12 kept only "
                "the summary; run the assessment again to get them._")
AGENT_GUIDE = """## For an AI agent fixing these findings

You are reading a security assessment of the application described above. Work through it like this:

1. Take the findings in order (most severe first) and refer to each by its ID (F-1, F-2, ...) in commits, pull requests and replies.
2. Reproduce a finding before changing code, using its reproduction steps against a local or staging copy of the
   application. Never run them against production or real customer data.
3. Fix the root cause, not the single request shown: look for the same pattern elsewhere (other endpoints, other roles).
4. Add a regression test that fails before your fix and passes after it, then check "How to verify the fix".
5. Leave findings marked Accepted risk or False positive alone unless you are asked to revisit them; their notes say why.
6. Values such as [persona ... secret] were redacted from the scan; ask for test credentials rather than guessing them.
7. Finish with one line per ID you worked on, in this exact form, so the Console's Copilot can record it:
   `F-3 | fixed | what you changed and where (commit or file)`. The status is one of fixed (you changed the code),
   open (not fixed yet: say why, for example could not reproduce or needs a decision), accepted (a person accepted
   the risk: say who) or false_positive (not a real issue: say why). Keep each note under 300 characters.
"""


def _sev(s) -> str:
    s = str(s or "").strip().lower()
    return s if s in SEVERITIES else "low"


def _date(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OSError):
        return "-"


def _cell(value) -> str:
    return str(value if value not in (None, "") else "-").replace("|", "\\|").replace("\n", " ")


def _where(f: dict) -> str:
    """Method and endpoint; when Strix recorded no endpoint, the target's host, so the row never reads just "POST"."""
    method, endpoint = f.get("method"), f.get("endpoint")
    if endpoint:
        return " ".join(x for x in (method, endpoint) if x)
    target = str(f.get("target") or "").strip()
    host = (urlsplit(target).netloc if "://" in target else target.split(" ")[0]) if target else ""
    return " · ".join(x for x in (method, host) if x) or "-"


def overview(tracked: list[dict], details: list[dict] | None) -> dict:
    """Severity counts and the application · environment, for the PDF cover."""
    items = _items(tracked, details)
    return {"counts": {s: sum(1 for f in items if _sev(f.get("severity")) == s) for s in SEVERITIES},
            "place": " · ".join(x for x in (items[0].get("application"), items[0].get("environment")) if x) if items else ""}


def _fence(code: str, lang: str = "", wrap: int = 0) -> str:
    if wrap:
        code = "\n".join(line[i:i + wrap] or "" for line in code.splitlines() for i in range(0, max(len(line), 1), wrap))
    longest = max((len(m) for m in re.findall(r"`+", code)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{lang}\n{code.rstrip()}\n{ticks}"


def _demote(markdown: str, levels: int = 2) -> str:
    """Push the Strix narrative's headings under the appendix heading, leaving code blocks alone."""
    out, fence = [], None
    for line in markdown.splitlines():
        m = re.match(r"^(\s*)(`{3,}|~{3,})", line)
        if m:
            mark = m.group(2)
            fence = None if fence and mark.startswith(fence) else (fence or mark)
        elif not fence and re.match(r"^#{1,6} ", line):
            line = "#" * levels + line
            line = re.sub(r"^#{7,}", "######", line)
        out.append(line)
    return "\n".join(out)


def source_line(job: dict) -> str:
    """How the run started: by hand, by a schedule, from CI or by Claude."""
    t = job.get("trigger") or {}
    if t.get("kind") == "claude":
        return f"Claude (key of {t['runs_as']})" if t.get("runs_as") else "Claude"
    name = {"schedule": "Schedule", "ci": "CI"}.get(t.get("kind"), "Manual")
    return f"{name}: {t['schedule_name']}" if t.get("schedule_name") else name


def _meta(job: dict) -> str:
    ran = job.get("run_time") or run_time(job)
    usage = job.get("usage") or {}
    budget = float(job.get("budget_usd") or 0)
    cost = f"${usage['cost_usd']:.2f} of ${budget:.2f} budget" if usage.get("cost_usd") is not None else f"budget ${budget:.2f}"
    rows = [("Assessment", job.get("id")), ("Targets", ", ".join(job.get("targets") or [job.get("target") or ""])),
            ("Started by", source_line(job)), ("Started", _date(ran["started"])), ("Ended", _date(ran["ended"])), ("Duration", duration_line(job)), ("Status", job.get("status")),
            ("Scan depth", job.get("mode")), ("Model", job.get("configured_model")), ("Cost", cost),
            ("Steps", job.get("total_steps")), ("Goal", job.get("goal"))]
    text = "| | |\n|---|---|\n" + "\n".join(f"| {k} | {_cell(v)} |" for k, v in rows)
    skills = job.get("skills") or []
    text += "\n\n**Strix skills used**\n\n" + ("\n".join(f"- {s}" for s in skills) if skills else "- none")
    if job.get("instructions"):
        text += "\n\n**Instructions given to the agent**\n\n" + "\n".join("> " + line for line in str(job["instructions"]).splitlines())
    return text


def _items(tracked: list[dict], details: list[dict] | None) -> list[dict]:
    """One entry per finding of this run: the Console's tracked finding with the Worker's detail matched by Strix id
    (or title), or the Worker's detail alone when the Console has not tracked the run."""
    details = [d for d in details or [] if isinstance(d, dict)]
    by_id = {str(d["id"]): d for d in details if d.get("id")}
    by_title = {str(d.get("title") or "").strip().lower(): d for d in details if d.get("title")}
    items, used = [], set()
    for t in tracked:
        d = by_id.get(str(t.get("strix_id") or "")) or by_title.get(str(t.get("title") or "").strip().lower())
        if d is not None:
            used.add(id(d))
        merged = dict(d or {}) | {k: v for k, v in (t.get("details") or {}).items() if v not in (None, "")}
        merged |= {k: v for k, v in t.items() if k != "details" and v not in (None, "")}
        merged["_detail"] = d is not None
        items.append(merged)
    for d in details:
        if id(d) not in used and not tracked:
            items.append(dict(d) | {"_detail": True})
    items.sort(key=lambda x: (SEVERITIES.index(_sev(x.get("severity"))), -float(x.get("cvss") or 0), str(x.get("title") or "")))
    return items


def report_refs(tracked: list[dict]) -> dict[str, str]:
    """The report ID (F-1, F-2 ...) of each tracked finding of a run, numbered exactly as compose() numbers them."""
    return {str(f["id"]): f"F-{n}" for n, f in enumerate(_items(tracked, None), 1) if f.get("id")}


def one_finding(tracked: list[dict], details: list[dict] | None, finding_id: str) -> str:
    """One finding of a run as its report shows it, under the same ID (F-3)."""
    return next((_finding(n, f, 0) for n, f in enumerate(_items(tracked, details), 1) if str(f.get("id")) == finding_id), "")


def _finding(n: int, f: dict, wrap: int) -> str:
    sev = _sev(f.get("severity")).capitalize()
    where = _where(f)
    status = STATUS.get(f.get("status") or "", "")
    if status and f.get("status_by"):
        status += f" (set by {f['status_by']}" + (f" on {_date(f['status_at'])[:10]}" if f.get("status_at") else "") + ")"
    rows = [("Severity", sev + (f" · CVSS {f['cvss']}" if f.get("cvss") not in (None, "") else "")),
            ("Status", status or "Not tracked"), ("Note", f.get("status_note")),
            ("Application", " · ".join(x for x in (f.get("application"), f.get("environment")) if x)),
            ("Where", where), ("Target", f.get("target")),
            ("Weakness", " · ".join(str(x) for x in (f.get("cwe"), f.get("cve")) if x)), ("Confidence", f.get("confidence")),
            ("History", (f"First seen {_date(f['first_seen'])[:10]} · Seen in {f.get('times_seen') or 1} assessment"
                         + ("s" if (f.get("times_seen") or 1) != 1 else "")) if f.get("first_seen") else None),
            ("Reference", f"Console finding {f['id']}" if f.get("id") else None)]
    out = [f"### F-{n} · {sev} · {f.get('title') or 'Untitled finding'}", "",
           "| | |\n|---|---|\n" + "\n".join(f"| {k} | {_cell(v)} |" for k, v in rows if v not in (None, ""))]
    def section(title, text):
        if text not in (None, ""):
            out.extend(["", f"#### {title}", "", str(text).strip()])
    section("Description", f.get("description"))
    section("Impact", f.get("impact"))
    if f.get("_detail"):
        section("Technical analysis", f.get("technical_analysis"))
        steps = []
        if f.get("poc_description"):
            steps.append(str(f["poc_description"]).strip())
        if f.get("poc_script_code"):
            steps.append(_fence(str(f["poc_script_code"]), wrap=wrap))
        section("How to reproduce", "\n\n".join(steps) or "_The scan recorded no reproduction steps for this finding._")
        if f.get("evidence"):
            section("Evidence", _fence(str(f["evidence"]), wrap=wrap))
        if f.get("code_locations"):
            section("Code locations", "\n".join(f"- `{c}`" for c in f["code_locations"]))
    else:
        section("How to reproduce", NOT_CAPTURED)
    section("Remediation", f.get("remediation_steps"))
    if f.get("_detail"):
        section("How to verify the fix", f.get("fix_verification"))
        section("Assumptions", f.get("assumptions"))
    return "\n".join(out)


def compose(job: dict, tracked: list[dict], details: list[dict] | None, strix_report: str, *, include_meta: bool = True,
            wrap: int = 0) -> str:
    items = _items(tracked, details)
    place = " · ".join(x for x in (items[0].get("application"), items[0].get("environment")) if x) if items else ""
    title = f"# Security assessment: {place or ', '.join(job.get('targets') or [job.get('target') or ''])}"
    parts = [title, "",
             "> This report contains working exploit details (proof-of-concept requests and code). Share it only with "
             "the people and agents who fix this application."]
    if include_meta:
        parts += ["", _meta(job)]
    counts = {s: sum(1 for f in items if _sev(f.get("severity")) == s) for s in SEVERITIES}
    parts += ["", "## Findings at a glance", ""]
    if items:
        parts.append(" · ".join(f"{counts[s]} {s.capitalize()}" for s in SEVERITIES))
        parts.append("")
        parts.append("| ID | Severity | Title | Where | Status |\n|---|---|---|---|---|")
        parts += [f"| F-{n} | {_sev(f.get('severity')).capitalize()} | {_cell(f.get('title'))} | "
                  f"{_cell(_where(f))} | {_cell(STATUS.get(f.get('status') or '', 'Not tracked'))} |"
                  for n, f in enumerate(items, 1)]
        parts += ["", AGENT_GUIDE.rstrip(), "", "## Findings"]
        for n, f in enumerate(items, 1):
            parts += ["", _finding(n, f, wrap)]
    else:
        parts.append("No findings were reported for this assessment.")
    if (strix_report or "").strip():
        parts += ["", "## Appendix: the agent's own report", "", _demote(strix_report.strip())]
    return "\n".join(parts).rstrip() + "\n"
