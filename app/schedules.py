"""Schedules: when a schedule runs next, its CI token, and what a run found that the schedule's previous run did not.

Slots are local wall-clock times in the schedule's timezone, so a 07:00 schedule stays at 07:00 across DST changes."""
import hashlib
import re
import secrets
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CADENCES = ("daily", "weekly", "ci")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def validate_rule(cadence: str, days: list[int], time_of_day: str, tz: str) -> None:
    if cadence not in CADENCES:
        raise ValueError("Choose daily, weekly or CI only")
    if not TIME.match(time_of_day or ""):
        raise ValueError("Use a time like 07:00")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Unknown timezone")
    if cadence == "weekly":
        if not days:
            raise ValueError("Pick at least one day")
        if any(not isinstance(d, int) or d < 0 or d > 6 for d in days):
            raise ValueError("Days run from Monday (0) to Sunday (6)")


def next_slot(cadence: str, days: list[int], time_of_day: str, tz: str, after: float) -> float | None:
    """The first slot strictly after `after` (epoch seconds), or None for a CI-only schedule."""
    if cadence == "ci":
        return None
    zone = ZoneInfo(tz)
    hour, minute = (int(x) for x in time_of_day.split(":"))
    start = datetime.fromtimestamp(after, zone).date()
    for offset in range(9):
        day = start + timedelta(days=offset)
        if cadence == "weekly" and day.weekday() not in days:
            continue
        slot = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).timestamp()
        if slot > after:
            return slot
    return None


def new_token() -> tuple[str, str, str]:
    """A fresh CI token, its sha256 (the only thing stored) and the last four characters shown as a hint."""
    token = "strix_trg_" + secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest(), token[-4:]


def token_matches(token: str, sha256_hex: str | None) -> bool:
    if not token or not sha256_hex:
        return False
    return secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), sha256_hex)


def new_since_previous(c, job_id: str, previous_job_id: str | None) -> list[str]:
    """Tracked findings this job reported that the previous run did not (all of them for a first run)."""
    rows = c.execute(
        "SELECT o.finding_id FROM finding_occurrences o WHERE o.job_id=? AND NOT EXISTS "
        "(SELECT 1 FROM finding_occurrences p WHERE p.finding_id=o.finding_id AND p.job_id=?) ORDER BY o.finding_id",
        (job_id, previous_job_id or ""),
    ).fetchall()
    return [r["finding_id"] for r in rows]
