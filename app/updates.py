"""Is a newer Strix Console release out? Reads this repository's GitHub Releases, at most every 6 hours.

0.19.0: also lists every newer stable release with its notes (cleaned to plain markdown) for the What's new dialog.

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


MAX_RELEASES, MAX_NOTES = 10, 4000
_HTML = re.compile(r"<[^>]*>")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]*)\)")


def _github(url):
    return url if isinstance(url, str) and url.startswith(RELEASES + "/") else RELEASES


def clean_notes(body):
    """Release notes as plain markdown: no HTML, no images, links kept only when they point to github.com."""
    text = body if isinstance(body, str) else ""
    text = _IMAGE.sub("", _HTML.sub("", text.replace("\r\n", "\n")))
    text = _LINK.sub(lambda m: m.group(0) if m.group(2).startswith("https://github.com/") else m.group(1), text).strip()
    return text if len(text) <= MAX_NOTES else text[:MAX_NOTES].rstrip() + "…"


def _status(latest=None, notes=RELEASES, releases=()):
    newer = bool(latest and _parse(CURRENT) and _parse(latest) > _parse(CURRENT))
    return {"current": CURRENT, "latest": latest, "available": newer, "notes_url": notes if newer else None,
            "how_to_url": HOW_TO, "disabled": False, "releases": list(releases) if newer else []}


def _stable(items):
    if not isinstance(items, list):
        raise ValueError("Not a release list")
    found = [d for d in items if isinstance(d, dict) and not d.get("draft") and not d.get("prerelease") and _parse(d.get("tag_name"))]
    return sorted(found, key=lambda d: _parse(d["tag_name"]), reverse=True)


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
                r = await c.get(f"https://api.github.com/repos/{REPO}/releases", params={"per_page": 20}, headers={"Accept": "application/vnd.github+json"})
                r.raise_for_status()
                stable = _stable(r.json())
            if not stable:
                raise ValueError("No stable release")
            running = _parse(CURRENT)
            newer = [{"version": d["tag_name"].lstrip("v"), "date": str(d.get("published_at") or "")[:10], "url": _github(d.get("html_url")),
                      "notes": clean_notes(d.get("body"))} for d in stable if running and _parse(d["tag_name"]) > running][:MAX_RELEASES]
            _cache = _status(stable[0]["tag_name"].lstrip("v"), _github(stable[0].get("html_url")), newer)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            _cache = None
        return _cache or _status()
