"""Loopback-only HTTP helper behind the `persona` command. A running scan proves who it is with its own
per-job token and gets its own personas' secrets; TOTP seeds never leave, only the current code."""
import asyncio
import os
import time
from urllib.parse import unquote, urlsplit

from . import inbox
from .totp import totp

ACTIONS = {"list", "password", "code", "session", "link"}


def answer(tokens: dict, auth: str, action: str, name: str) -> tuple[int, str]:
    entry = tokens.get(auth.removeprefix("Bearer ").strip()) if auth.startswith("Bearer ") else None
    if entry is None:
        return 401, "This scan has no access to personas"
    if action not in ACTIONS:
        return 404, "Unknown persona action"
    bundle, started = entry[1], (entry[2] if len(entry) > 2 else 0.0)
    if action == "list":
        return 200, "\n".join(f"{p['name']}\t{p['role']}\t{p['login_method']}\t{p['username']}\t{p['login_url']}" for p in bundle)
    persona = next((p for p in bundle if p["name"] == name), None)
    if persona is None:
        return 404, f"No persona named {name} in this assessment"
    if action == "link":
        return newest_link(persona, started)
    if action == "code":
        return (200, totp(persona["totp_secret"])) if persona.get("totp_secret") else (404, f"{name} has no one-time code")
    field = {"password": "password", "session": "session_token"}[action]
    return (200, persona[field]) if persona.get(field) else (404, f"{name} has no {action} saved")


def _site(host: str) -> str:
    """The sign-in site's registrable part, roughly: the last two labels (auth.app.example.com -> example.com)."""
    labels = (host or "").lower().split(".")
    return ".".join(labels[-2:])


def sign_in_lines(message: dict, login_url: str) -> list[str]:
    """Links on the sign-in site (never elsewhere: anyone can mail a guessable test address) and one-time codes."""
    site = _site(urlsplit(login_url).hostname or "")
    links = [u for u in message["links"] if (h := (urlsplit(u).hostname or "").lower()) and (h == site or h.endswith("." + site))]
    return [f"link {u}" for u in links] + [f"code {c}" for c in message["codes"]]


def newest_link(persona: dict, started: float) -> tuple[int, str]:
    """Sign-in links and codes from the newest useful mail since the scan started; waits up to PERSONA_LINK_WAIT seconds."""
    box = persona.get("inbox")
    if not box:
        return 404, f"{persona['name']} has no test inbox"
    deadline = time.monotonic() + float(os.environ.get("PERSONA_LINK_WAIT", "60"))
    while True:
        try:
            with inbox.client() as client:
                messages = inbox.recent_messages(box, since=started, client=client, settings=inbox.settings(), limit=5)
        except Exception as e:  # provider down or rate-limiting: tell the agent, never the credentials
            return 503, str(e) if isinstance(e, inbox.InboxError) else "The inbox provider could not be reached"
        for message in messages:
            if lines := sign_in_lines(message, persona["login_url"]):
                return 200, "\n".join(lines)
        if time.monotonic() >= deadline:
            return 404, f"No sign-in email for {persona['name']} since this assessment started; request the link first, then run this again"
        time.sleep(5)


async def serve(tokens: dict, port: int):
    async def handle(reader, writer):
        status, text = 400, "Bad request"
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:] if l)}
            parts = path.split("?")[0].strip("/").split("/")
            if method == "GET" and len(parts) == 3 and parts[0] == "helper":
                status, text = await asyncio.to_thread(answer, tokens, headers.get("authorization", ""), unquote(parts[1]), unquote(parts[2]))
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
            pass
        body = text.encode()
        reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found", 503: "Service Unavailable"}[status]
        writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
                     "Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + body)
        try:
            await writer.drain()
        finally:
            writer.close()

    return await asyncio.start_server(handle, "127.0.0.1", port)
