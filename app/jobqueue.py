"""Leased job queue in Postgres, so several Worker replicas (and several scans per Worker) can share it.

A Worker claims a queued job by setting status='running', worker_id and lease_until. It extends the leases of its
own running jobs every HEARTBEAT_SECONDS. Any Worker interrupts running jobs whose lease has expired, so a
restarted or killed replica never takes the others' scans with it.
"""
LEASE_SECONDS = 60
HEARTBEAT_SECONDS = 15
RECOVERY_SECONDS = 30
_CLAIM_LOCK = 7_406_311  # one claim at a time across Workers: keeps the running-budget sum exact


def claim(c, worker_id, *, budget_cap, now):
    """Claim the oldest queued job (strict FIFO) if it fits under the running-budget cap; else None."""
    c.execute("SELECT pg_advisory_xact_lock(?)", (_CLAIM_LOCK,))
    item = c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1 FOR UPDATE SKIP LOCKED").fetchone()
    if item is None:
        return None
    if budget_cap is not None:
        running = c.execute("SELECT COALESCE(sum(budget_usd), 0) AS s FROM jobs WHERE status='running'").fetchone()["s"]
        if running + (item["budget_usd"] or 0) > budget_cap + 1e-9:
            return None
    c.execute("UPDATE jobs SET status='running', worker_id=?, lease_until=?, started=? WHERE id=?",
              (worker_id, now + LEASE_SECONDS, now, item["id"]))
    return dict(item) | {"status": "running", "worker_id": worker_id, "lease_until": now + LEASE_SECONDS, "started": now}


def waiting_for_budget(c, *, budget_cap):
    """True when the oldest queued job is held back only by the running-budget cap."""
    if budget_cap is None:
        return False
    item = c.execute("SELECT budget_usd FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
    if item is None:
        return False
    running = c.execute("SELECT COALESCE(sum(budget_usd), 0) AS s FROM jobs WHERE status='running'").fetchone()["s"]
    return running + (item["budget_usd"] or 0) > budget_cap + 1e-9


def heartbeat(c, worker_id, *, now):
    """Extend this Worker's running leases; return ids of its jobs with a cancel request."""
    c.execute("UPDATE jobs SET lease_until=? WHERE worker_id=? AND status='running'", (now + LEASE_SECONDS, worker_id))
    return [r["id"] for r in c.execute("SELECT id FROM jobs WHERE worker_id=? AND cancel_requested ORDER BY created",
                                       (worker_id,))]


def recover_expired(c, *, now):
    """Interrupt running jobs whose lease expired, and queued jobs that lost their credentials; return the count."""
    rows = c.execute(
        "UPDATE jobs SET status='interrupted', ended=?, detail=CASE WHEN status='running' THEN "
        "'The Worker running this assessment stopped' ELSE 'Queued before a Worker update; start it again' END "
        "WHERE (status='running' AND (lease_until IS NULL OR lease_until < ?) "
        "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.worker_id=jobs.worker_id AND w.last_seen >= ?)) "
        "OR (status='queued' AND NOT EXISTS (SELECT 1 FROM job_credentials k WHERE k.job_id=jobs.id)) RETURNING id",
        (now, now, now - LEASE_SECONDS)).fetchall()
    for r in rows:
        c.execute("DELETE FROM job_credentials WHERE job_id=?", (r["id"],))
    return len(rows)


def lost_jobs(c, worker_id, job_ids):
    """Of the scans this Worker is running, those no longer running as its own in the database (another replica
    interrupted them after an outage): stop them so status and spend stay truthful."""
    if not job_ids:
        return []
    mine = {r["id"] for r in c.execute("SELECT id FROM jobs WHERE id = ANY(?) AND worker_id=? AND status='running'", (list(job_ids), worker_id))}
    return [j for j in job_ids if j not in mine]
