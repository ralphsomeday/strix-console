"""The weekly spending limit of a Claude access key with level "runs" (0.24.0).

A start reserves its full budget before anything is sent to the Worker, with the key's row locked, so two starts at once
can't both pass. When the run ends, the reservation becomes what it cost. What isn't known counts in full."""
import json
import time

WINDOW = 7 * 86400
FINAL_AFTER = 600  # a cancelled run stores its last usage a little after it ends
RELEASE_AFTER = 600  # a start the Worker still doesn't know by then never arrived
LIVE = ("queued", "running")


class OverLimit(Exception):
    """The start doesn't fit in the limit; the text says what is left and when more frees up."""


def _rows(c, key_id, now):
    return c.execute("SELECT request_id, at, active, ended, COALESCE(cost_usd, budget_usd) AS amount FROM mcp_runs WHERE key_id=? "
                     "AND (at>? OR (active AND job_id IS NOT NULL)) ORDER BY at, request_id", (key_id, now - WINDOW)).fetchall()


def used(c, key_id, now=None):
    return sum(r["amount"] for r in _rows(c, key_id, time.time() if now is None else now))


def reserve(c, key_id, request_id, budget, request, *, schedule_id=None, now=None):
    """Count a start before it is made. Raises OverLimit; returns the key's row, locked until the transaction ends."""
    now = time.time() if now is None else now
    key = c.execute("SELECT * FROM mcp_keys WHERE id=? AND revoked IS NULL AND level='runs' FOR UPDATE", (key_id,)).fetchone()
    if not key:
        raise OverLimit("this key can no longer start assessments")
    limit, rows = float(key["weekly_limit"] or 0), _rows(c, key_id, now)
    taken = sum(r["amount"] for r in rows)
    if taken + budget > limit + 1e-9:
        raise OverLimit(_why(budget, limit, taken, rows, now))
    c.execute("INSERT INTO mcp_runs (request_id, key_id, workspace_id, environment_id, schedule_id, at, budget_usd, active, request) "
              "VALUES (?,?,?,?,?,?,?,TRUE,?::jsonb)", (request_id, key_id, key["workspace_id"], request["environment_id"], schedule_id, now,
                                                      budget, json.dumps(request)))
    return key


def _why(budget, limit, taken, rows, now):
    if budget > limit + 1e-9:
        return f"its budget of ${budget:.2f} never fits in the weekly limit of ${limit:.2f}: use a plan with a lower budget"
    left, free_at = limit - taken, None
    for r in rows:
        left += r["amount"]
        if left + 1e-9 >= budget:
            free_at = max(r["at"] + WINDOW, now)
            break
    text = f"${max(0, limit - taken):.2f} of the weekly ${limit:.2f} is left and this run may spend ${budget:.2f}"
    if free_at:
        text += f". Enough frees up on {time.strftime('%d %b %H:%M UTC', time.gmtime(free_at))}"
        if any(r["active"] and not r["ended"] for r in rows):
            text += ", or sooner when a running assessment costs less than its budget"
    return text


def started(c, request_id, job_id):
    """The Worker queued it. Returns the run the first time, so what follows from a start happens once."""
    return c.execute("UPDATE mcp_runs SET job_id=? WHERE request_id=? AND job_id IS NULL RETURNING *", (job_id, request_id)).fetchone()


def release(c, request_id, until):
    """The start was refused or never arrived: nothing ran, nothing counts. Only as it was at `until`: a repeat of the start
    takes the reservation over with a newer time, and then it is the repeat's."""
    c.execute("DELETE FROM mcp_runs WHERE request_id=? AND job_id IS NULL AND at<=?", (request_id, until))


def unsettled(c, key_id=None):
    return [dict(r) for r in c.execute("SELECT * FROM mcp_runs WHERE active AND (key_id=? OR ?::text IS NULL) ORDER BY at, request_id LIMIT 200",
                                       (key_id, key_id))]


def cost_of(job, budget):
    """What an ended run counts, or None when that isn't known (the full budget counts). Never more than its first budget."""
    cost, tokens = job.get("cost_usd"), (job.get("input_tokens") or 0) + (job.get("output_tokens") or 0)
    if cost is None:
        return 0.0 if "started" in job and job["started"] is None else None  # cancelled while it waited in the queue
    if not cost and (tokens or "input_tokens" not in job):
        return None  # a model without a known price reports $0
    return min(float(cost), budget)


def settle(c, request_id, job, now=None):
    """Take over what the Worker says about a run; job None means the Worker no longer has it."""
    now = time.time() if now is None else now
    row = c.execute("SELECT budget_usd FROM mcp_runs WHERE request_id=? FOR UPDATE", (request_id,)).fetchone()
    if not row or (job or {}).get("status") in LIVE:
        return
    final = job is None or (job.get("ended") or 0) < now - FINAL_AFTER
    c.execute("UPDATE mcp_runs SET cost_usd=?, ended=?, active=? WHERE request_id=?",
              (cost_of(job, row["budget_usd"]) if job else None, (job or {}).get("ended") or now, not final, request_id))
