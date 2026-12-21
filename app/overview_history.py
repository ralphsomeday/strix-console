"""Open findings over time, rebuilt from what the findings table keeps (no history table): a finding is open from its
first_seen until it was closed. A closed finding without status_at (older rows) was closed when last seen, else when
first seen. A finding closed and reopened counts as open the whole time: the table keeps only its latest change."""
import math

LEVELS = ("critical", "high", "medium", "low", "info")
DAY = 86400


def _span(row):
    """(opened, closed or None) of a finding, or None when it has no first_seen."""
    opened = row.get("first_seen")
    if opened is None:
        return None
    if row.get("status") == "open":
        return opened, None
    closed = row.get("status_at") or row.get("last_seen") or opened
    return opened, max(closed, opened)


def _level(row):
    return row.get("severity") if row.get("severity") in LEVELS else "info"


def open_at(rows, t):
    """Open findings by severity at time t."""
    out = dict.fromkeys(LEVELS, 0)
    for r in rows:
        span = _span(r)
        if span and span[0] <= t and (span[1] is None or span[1] > t):
            out[_level(r)] += 1
    return out


def baseline(rows, t):
    """Open findings by severity at time t, or None when nothing in this scope was tracked yet by then: a scope first
    tested 3 days ago has no 30-day baseline, and 0 -> 12 would read as getting less safe."""
    if not any(r.get("first_seen") is not None and r["first_seen"] <= t for r in rows):
        return None
    return open_at(rows, t)


def open_series(rows, now, days=365):
    """Open findings by severity at now - k days, oldest first, from the day of the first finding (at most days back)."""
    spans = [(s, _level(r)) for r in rows if (s := _span(r))]
    if not spans:
        return []
    back = min(days, max(0, math.floor((now - min(s[0] for s, _ in spans)) / DAY)))
    # Point i is at now - (back - i) days. A finding counts at points whose time is in [opened, closed): a difference array.
    times = [now - (back - i) * DAY for i in range(back + 1)]
    diff = {level: [0] * (back + 2) for level in LEVELS}
    for (opened, closed), level in spans:
        first = min(back + 1, max(0, math.ceil((opened - times[0]) / DAY)))
        while first > 0 and times[first - 1] >= opened:
            first -= 1
        while first <= back and times[first] < opened:
            first += 1
        last = back + 1
        if closed is not None:
            last = min(back + 1, max(0, math.ceil((closed - times[0]) / DAY)))
            while last > 0 and times[last - 1] >= closed:
                last -= 1
            while last <= back and times[last] < closed:
                last += 1
        if first < last:
            diff[level][first] += 1
            diff[level][last] -= 1
    points, running = [], dict.fromkeys(LEVELS, 0)
    for i, t in enumerate(times):
        for level in LEVELS:
            running[level] += diff[level][i]
        points.append({"at": t} | running)
    return points
