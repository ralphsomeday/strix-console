"""Test inboxes for personas, so agents can finish email sign-in links and one-time codes.
Providers: mail.tm (free, public disposable inboxes), testmail.app and Mailosaur (paid, private), or an own-domain
webhook (mail for a domain you control forwarded to the Console)."""
import email.utils
import html as htmllib
import re
import secrets
from datetime import datetime

import httpx

PROVIDERS = ("mailtm", "testmail", "mailosaur", "webhook")
MAILTM = "https://api.mail.tm"


class InboxError(Exception):
    pass


PROVIDER_SETTINGS = ("INBOUND_DOMAIN", "TESTMAIL_API_KEY", "TESTMAIL_NAMESPACE", "MAILOSAUR_API_KEY", "MAILOSAUR_SERVER",
                     "CONSOLE_INTERNAL_URL", "WORKER_TOKEN")


def client() -> httpx.Client:
    return httpx.Client(timeout=15, trust_env=False, follow_redirects=False)


def settings() -> dict:
    import os
    return {k: os.environ.get(k, "") for k in PROVIDER_SETTINGS}


def extract_links_and_codes(text: str, html: str) -> tuple[list[str], list[str]]:
    """http(s) links in order of appearance, deduplicated and unescaped; standalone 6–8 digit codes."""
    blob = htmllib.unescape(f"{text or ''}\n{html or ''}")
    links = []
    for url in re.findall(r"https?://[^\s\"'<>)\]]+", blob):
        url = url.rstrip(".,;:!?")
        if url not in links:
            links.append(url)
    plain = re.sub(r"<[^>]+>", " ", blob)
    plain = re.sub(r"https?://\S+", " ", plain)
    codes = list(dict.fromkeys(re.findall(r"(?<![\d.,/-])\d{6,8}(?![\d,/-]|\.\d)", plain)))
    return links, codes


def _check(r: httpx.Response, name: str) -> httpx.Response:
    if r.status_code == 429:
        raise InboxError(f"{name} is rate-limiting; try again in a minute")
    if r.status_code >= 400:
        raise InboxError(f"{name} answered {r.status_code}")
    return r


def _need(settings: dict, *keys: str):
    missing = [k for k in keys if not settings.get(k)]
    if missing:
        raise InboxError(f"Set {missing[0]} first")


def _ts(value) -> float:
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


def _message(id_, received, sender, subject, text, html) -> dict:
    links, codes = extract_links_and_codes(text, html)
    return {"id": str(id_), "received": received, "from": sender or "", "subject": subject or "", "text": (text or "")[:4000],
            "links": links, "codes": codes}


def create_inbox(provider: str, label: str, *, client: httpx.Client, settings: dict) -> dict:
    """A new inbox for one persona: what to seal, including its address."""
    label = re.sub(r"[^a-z0-9-]", "-", label.lower())[:40]
    if provider == "mailtm":
        domains = _check(client.get(MAILTM + "/domains"), "mail.tm").json().get("hydra:member", [])
        domain = next((d["domain"] for d in domains if d.get("isActive")), None)
        if not domain:
            raise InboxError("mail.tm has no active domain right now")
        address, password = f"{label}-{secrets.token_hex(4)}@{domain}", secrets.token_urlsafe(24)
        account = _check(client.post(MAILTM + "/accounts", json={"address": address, "password": password}), "mail.tm").json()
        return {"provider": "mailtm", "address": address, "password": password, "account_id": account.get("id", "")}
    if provider == "testmail":
        _need(settings, "TESTMAIL_API_KEY", "TESTMAIL_NAMESPACE")
        ns = settings["TESTMAIL_NAMESPACE"]
        return {"provider": "testmail", "address": f"{ns}.{label}@inbox.testmail.app", "namespace": ns, "tag": label}
    if provider == "mailosaur":
        _need(settings, "MAILOSAUR_API_KEY", "MAILOSAUR_SERVER")
        server = settings["MAILOSAUR_SERVER"]
        return {"provider": "mailosaur", "address": f"{label}@{server}.mailosaur.net", "server": server}
    if provider == "webhook":
        _need(settings, "INBOUND_DOMAIN")
        return {"provider": "webhook", "address": f"{label}@{settings['INBOUND_DOMAIN'].lower()}"}
    raise InboxError("Unknown inbox provider")


def recent_messages(creds: dict, *, since: float, client: httpx.Client, settings: dict | None = None, limit: int = 10) -> list[dict]:
    """Messages received at or after `since` (epoch seconds), newest first, at most `limit`."""
    settings = settings or {}
    provider = creds["provider"]
    if provider == "mailtm":
        token = _check(client.post(MAILTM + "/token", json={"address": creds["address"], "password": creds["password"]}), "mail.tm").json()["token"]
        auth = {"Authorization": "Bearer " + token}
        items = _check(client.get(MAILTM + "/messages", headers=auth), "mail.tm").json().get("hydra:member", [])
        fresh = sorted((m for m in items if _ts(m["createdAt"]) >= since), key=lambda m: _ts(m["createdAt"]), reverse=True)[:limit]
        out = []
        for item in fresh:
            m = _check(client.get(f"{MAILTM}/messages/{item['id']}", headers=auth), "mail.tm").json()
            html = "".join(m.get("html") or []) if isinstance(m.get("html"), list) else (m.get("html") or "")
            out.append(_message(m["id"], _ts(m["createdAt"]), (m.get("from") or {}).get("address"), m.get("subject"), m.get("text"), html))
        return out
    if provider == "testmail":
        _need(settings, "TESTMAIL_API_KEY")
        r = _check(client.get("https://api.testmail.app/api/json", params={"apikey": settings["TESTMAIL_API_KEY"], "namespace": creds["namespace"],
                   "tag": creds["tag"], "timestamp_from": int(since * 1000), "limit": limit, "livequery": "false"}), "testmail.app").json()
        emails = sorted(r.get("emails") or [], key=lambda e: e.get("timestamp", 0), reverse=True)[:limit]
        return [_message(e.get("id"), _ts(e.get("timestamp", 0)), e.get("from"), e.get("subject"), e.get("text"), e.get("html")) for e in emails]
    if provider == "mailosaur":
        _need(settings, "MAILOSAUR_API_KEY")
        auth = httpx.BasicAuth(settings["MAILOSAUR_API_KEY"], "")
        found = _check(client.post("https://mailosaur.com/api/messages/search", params={"server": creds["server"],
                       "receivedAfter": datetime.fromtimestamp(since).astimezone().isoformat()}, json={"sentTo": creds["address"]}, auth=auth), "Mailosaur").json()
        items = sorted((m for m in found.get("items") or [] if _ts(m["received"]) >= since), key=lambda m: _ts(m["received"]), reverse=True)[:limit]
        out = []
        for item in items:
            m = _check(client.get(f"https://mailosaur.com/api/messages/{item['id']}", auth=auth), "Mailosaur").json()
            sender = (m.get("from") or [{}])[0].get("email")
            out.append(_message(m["id"], _ts(m["received"]), sender, m.get("subject"), (m.get("text") or {}).get("body"), (m.get("html") or {}).get("body")))
        return out
    if provider == "webhook":
        _need(settings, "CONSOLE_INTERNAL_URL", "WORKER_TOKEN")
        r = client.get(settings["CONSOLE_INTERNAL_URL"].rstrip("/") + "/internal/persona-mail/" + creds["address"], params={"since": since},
                       headers={"X-Worker-Token": settings["WORKER_TOKEN"]})
        if r.status_code == 404:
            return []
        return [_check(r, "The Console").json()]
    raise InboxError("Unknown inbox provider")


def latest_message(creds: dict, *, since: float, client: httpx.Client, settings: dict | None = None) -> dict | None:
    """The newest message received at or after `since` (epoch seconds), or None."""
    found = recent_messages(creds, since=since, client=client, settings=settings, limit=1)
    return found[0] if found else None


def parse_rfc822(raw: bytes) -> dict:
    """A stored inbound email as a Message."""
    from email import policy
    from email.parser import BytesParser
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    text = html = ""
    for part in msg.walk():
        if part.get_content_type() == "text/plain" and not text:
            text = part.get_content()
        elif part.get_content_type() == "text/html" and not html:
            html = part.get_content()
    received = email.utils.parsedate_to_datetime(msg["date"]).timestamp() if msg["date"] else None
    return _message(msg.get("message-id", ""), received, msg.get("from"), msg.get("subject"), text, html)
