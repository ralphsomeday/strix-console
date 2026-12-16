"""When an assessment ran and for how long.

jobs.created is when it was queued; jobs.started (0.22.0) is when a Worker picked it up. Older runs have no started:
their duration counts from the queue time and is approximate.
"""


def run_time(job: dict) -> dict:
    started, ended = job.get("started"), job.get("ended")
    approximate = False
    if started is None and job.get("status") != "queued":
        never_ran = job.get("status") in ("cancelled", "interrupted") and not job.get("worker_id")
        if not never_ran:
            started, approximate = job.get("created"), True
    seconds = max(0, round(ended - started)) if started is not None and ended is not None else None
    return {"started": started, "ended": ended, "seconds": seconds, "approximate": approximate}


def duration_text(seconds) -> str:
    """Same wording as duration() in the UI."""
    hours, minutes, secs = int(seconds) // 3600, int(seconds) % 3600 // 60, int(seconds) % 60
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def duration_line(job: dict) -> str:
    """The Duration row of the reports."""
    ran = job.get("run_time") or run_time(job)
    if ran["seconds"] is None:
        return "-"
    text = duration_text(ran["seconds"])
    return f"about {text} (includes any time in the queue)" if ran["approximate"] else text
