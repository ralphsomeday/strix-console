"""Is a newer Strix Console release out? Reads this repository's latest GitHub Release, at most every 6 hours.

The request carries no credentials and nothing about the deployment. UPDATE_CHECK_DISABLED=1 turns it off.
"""
import asyncio, os, re, time
from pathlib import Path
import httpx

REPO = "ralphsomeday/strix-console"
RELEASES = f"https://github.com/{REPO}/releases"
HOW_TO = f"https://github.com/{REPO}/blob/main/deploy/railway/README.md#updates"
FRESH, RETRY = 6 * 3600, 3600  # a new release shows up the same day; 4 anonymous calls a day at most
_cache = None
_checked = 0
_lock = asyncio.Lock()


def read_version():
    try:
        return (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
    except OSError:
        return ""


CURRENT = read_version()


def _parse(v):
    m = re.fullmatch(r"v?([0-9]+)\.([0-9]+)\.([0-9]+)", v or "")
    return tuple(int(x) for x in m.groups()) if m else None


def _status(latest=None, notes=RELEASES):
    newer = bool(latest and _parse(CURRENT) and _parse(latest) > _parse(CURRENT))
    return {"current": CURRENT, "latest": latest, "available": newer, "notes_url": notes if newer else None,
            "how_to_url": HOW_TO, "disabled": False}


async def update_status():
    global _cache, _checked
    if os.environ.get("UPDATE_CHECK_DISABLED") == "1":
        return {**_status(), "disabled": True}
    async with _lock:
        if _checked and time.time() - _checked < (FRESH if _cache else RETRY):
            return _cache or _status()
        _checked = time.time()
        try:
            async with httpx.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as c:
                r = await c.get(f"https://api.github.com/repos/{REPO}/releases/latest", headers={"Accept": "application/vnd.github+json"})
                r.raise_for_status()
                d = r.json()
            tag = d.get("tag_name") or ""
            if d.get("draft") or d.get("prerelease") or not _parse(tag):
                raise ValueError("Not a stable release")
            notes = d.get("html_url") or ""
            if not notes.startswith(RELEASES + "/"):
                notes = RELEASES
            _cache = _status(tag.lstrip("v"), notes)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            _cache = None
        return _cache or _status()
