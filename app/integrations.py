"""Slack and Linear: the text they receive, Linear's state rules, webhook verification and retry timing. No I/O here."""
import hashlib
import hmac
import json
import re

PRIORITY = {"critical": 1, "high": 2, "medium": 3, "low": 4, "info": 0}
CAP = 5  # automatic Linear issues per run; the rest go into one overflow issue
BACKOFF = (60, 300, 900, 3600)
EVERY = 21600  # after the backoff steps, every 6 hours
GIVE_UP = 86400  # 24 hours after the first try
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
ICON = {"critical": "🔴", "high": "🔴", "medium": "🟠", "low": "🔵", "info": "🔵"}
SLACK_URL = re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+")


class IntegrationError(Exception):
    """A failed call to Slack or Linear. Lasting ones (a revoked key, a removed webhook) need a person; rejected ones drop
    that one request; the rest pass and retry."""

    def __init__(self, message: str, lasting: bool, rejected: bool = False):
        super().__init__(message)
        self.lasting = lasting  # the integration needs reconnecting: stop sending until it is
        self.rejected = rejected  # only this request was refused (bad input): drop it, keep the integration


def state_group(state_type: str) -> str:
    return {"completed": "done", "canceled": "canceled"}.get(state_type or "", "open")


def _detail(f: dict, key: str) -> str:
    return str((f.get("details") or {}).get(key) or "").strip()


def issue_title(f: dict) -> str:
    return "[Strix] " + (f.get("title") or "Finding")[:240]


def issue_body(f: dict, steps, link: str) -> str:
    where = " · ".join(x for x in (f.get("application"), f.get("environment")) if x)
    lines = ["**Severity:** " + (f.get("severity") or "").capitalize()]
    if where:
        lines.append("**Where:** " + where)
    if f.get("endpoint"):
        lines.append("**Endpoint:** `" + " ".join(x for x in (f.get("method"), f.get("endpoint")) if x) + "`")
    for heading, keys in (("Description", ("description",)), ("Impact", ("impact",)), ("Remediation", ("remediation_steps", "remediation"))):
        text = next((_detail(f, k) for k in keys if _detail(f, k)), "")
        if text:
            lines += ["", "## " + heading, text]
    if steps:
        lines += ["", "## Steps to reproduce", str(steps).strip()]
    lines += ["", "[Open in Strix Console](" + link + ")"]
    return "\n".join(lines)


def steps_from(details, f: dict):
    """The reproduction steps the Worker kept for this finding in a run, matched by Strix id or title; None if absent."""
    details = [d for d in details or [] if isinstance(d, dict)]
    sid, title = str((f.get("details") or {}).get("id") or ""), str(f.get("title") or "").strip().lower()
    d = next((d for d in details if sid and str(d.get("id") or "") == sid), None) or \
        next((d for d in details if str(d.get("title") or "").strip().lower() == title), None)
    if not d:
        return None
    parts = [str(d["poc_description"]).strip()] if d.get("poc_description") else []
    if d.get("poc_script_code"):
        parts.append("```\n" + str(d["poc_script_code"]).strip() + "\n```")
    return "\n\n".join(parts) or None


def overflow_body(findings: list, run_label: str, base: str) -> str:
    lines = [f"{len(findings)} more critical/high findings from {run_label}. Create an issue per finding from the Console when you split this up.", ""]
    for f in findings:
        lines.append(f"- {(f.get('severity') or '').capitalize()} · [{f.get('title')}]({base}/app/findings?open={f['id']})")
    return "\n".join(lines)


def _counts(new: list) -> str:
    order = sorted({f.get("severity") or "info" for f in new}, key=lambda s: SEVERITY_RANK.get(s, 9))
    return ", ".join(f"{sum((f.get('severity') or 'info') == s for f in new)} {s.capitalize()}" for s in order)


def _plain(text, limit=160) -> str:
    """A name or text from outside in a Slack message: no mentions, links or formatting of its own. Claude and tested sites choose these too."""
    return str(text or "")[:limit].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _context(ctx: dict) -> str:
    return " · ".join(_plain(x) for x in (ctx.get("application"), ctx.get("environment"), ctx.get("source")) if x)


def _message(text: str, lines: list, link: str, link_label: str) -> dict:
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    if lines:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}})
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"<{link}|{link_label}>"}]})
    return {"text": text, "blocks": blocks}


def slack_run_new(ctx: dict, new: list, linear_note, link: str) -> dict:
    """A run found something new. Titles, severities and Linear keys only: never descriptions or reproduction details."""
    top = min((SEVERITY_RANK.get(f.get("severity") or "info", 9) for f in new), default=4)
    icon = ICON.get(next(s for s, r in SEVERITY_RANK.items() if r == top), "🔵")
    text = f"{icon} Strix · {_context(ctx)}\n{len(new)} new since the last run: {_counts(new)}"
    ranked = sorted(new, key=lambda f: (SEVERITY_RANK.get(f.get("severity") or "info", 9), f.get("first_seen") or 0))
    lines = [f"• {(f.get('severity') or '').capitalize()} · {_plain(f.get('title'), 300)}" + (f" · {f['linear_key']}" if f.get("linear_key") else "")
             for f in ranked[:5]]
    if len(new) > 5:
        lines.append(f"… and {len(new) - 5} more")
    if linear_note:
        lines.append(linear_note)
    return _message(text, lines, link, "Open the run")


def slack_run_quiet(ctx: dict, open_count: int, link: str) -> dict:
    return _message(f"✅ {_context(ctx)}: nothing new ({open_count} open)", [], link, "Open the run")


def slack_run_failed(ctx: dict, reason: str, link: str) -> dict:
    return _message(f"⚠️ {_context(ctx)} stopped: {_plain(reason, 300)}", [], link, "Open the run")


def slack_schedule_paused(name: str, reason: str, link: str) -> dict:
    return _message(f"⏸ {_plain(name)} paused: {_plain(reason, 300)}", [], link, "Open Applications")


def slack_schedule_skipped(name: str, reason: str, link: str) -> dict:
    return _message(f"⏭ {_plain(name)} skipped this time: {_plain(reason, 300)}", [], link, "Open Applications")


def slack_claude(counts: dict, dismissed: list, link: str) -> dict:
    """Claude changed findings over MCP: one line per batch, and the titles it dismissed, so a person can disagree."""
    total = sum(counts.values())
    said = [f"{n} {label}" for n, label in ((counts.get("fixed", 0), "fixed"), (counts.get("false_positive", 0), "false positive"), (counts.get("open", 0), "open")) if n]
    lines = [f"• Dismissed as a false positive: {_plain(t)}" for t in dismissed[:5]]
    if len(dismissed) > 5:
        lines.append(f"… and {len(dismissed) - 5} more")
    return _message(f"🤖 Claude updated {total} finding{'s' if total != 1 else ''}: {', '.join(said)}", lines, link, "Open Findings")


def slack_claude_change(action: str, what: str, name: str, detail: str, link: str) -> dict:
    """Claude created, changed, started or stopped something that runs or costs money (0.24.0)."""
    return _message(f"🤖 Claude {action} the {what} {_plain(name)}" + (f": {_plain(detail)}" if detail else ""), [], link,
                    "Open the run" if what == "assessment" else "Open Applications")


def slack_release(latest: str, current: str, notes_url: str, how_to_url: str) -> dict:
    """A newer Strix Console is out: what to click in Railway, and where the notes and steps are."""
    text = f"🆕 Strix Console {latest} is available (this Console runs {current})"
    lines = ["To update in Railway, click *Update* on each of the four services: Console, Worker, Keycloak and Bootstrap.",
             "Update the Worker only when no assessment is running: updating restarts it and stops a scan in progress."]
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}},
              {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}},
              {"type": "context", "elements": [{"type": "mrkdwn", "text": f"<{notes_url}|What's new> · <{how_to_url}|How to update>"}]}]
    return {"text": text, "blocks": blocks}


def verify_linear(raw: bytes, signature, secret: str, now_ms: int):
    """The parsed webhook body when the HMAC matches and it was sent within the last minute; otherwise None."""
    if not signature or not secret:
        return None
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(signature)):
        return None
    try:
        body = json.loads(raw)
        sent = int(body.get("webhookTimestamp"))
    except (ValueError, TypeError, AttributeError):
        return None
    return body if abs(now_ms - sent) <= 60_000 else None


def next_try(first_try: float, attempts: int, now: float):
    """When to try again after `attempts` failed tries; None once 24 hours have passed since the first."""
    if now - first_try >= GIVE_UP:
        return None
    return now + (BACKOFF[attempts] if attempts < len(BACKOFF) else EVERY)


def valid_slack_url(url: str) -> bool:
    return bool(url) and SLACK_URL.fullmatch(url) is not None


def pick_auto(new: list):
    """Open critical/high findings, most severe first then first reported; the first CAP get an issue each."""
    eligible = [f for f in new if f.get("severity") in ("critical", "high") and (f.get("status") or "open") == "open"]
    eligible.sort(key=lambda f: (SEVERITY_RANK[f["severity"]], f.get("first_seen") or 0))
    return eligible[:CAP], eligible[CAP:]
