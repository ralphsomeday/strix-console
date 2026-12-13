"""One plain request per target to see what it is built with, so the form can pick matching Strix skills."""
import asyncio
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 512 * 1024
TIMEOUT = 6
MAX_REDIRECTS = 3

# (name, skills, test on lower-cased headers and body)
SIGNALS = [
    ("Next.js", ["frameworks/nextjs"],
     lambda h, b: "next.js" in h.get("x-powered-by", "") or "__next_data__" in b or "/_next/" in b),
    ("Supabase", ["technologies/supabase"], lambda h, b: "supabase.co" in b or "supabase-js" in b),
    ("Firebase", ["technologies/firebase"],
     lambda h, b: "firebaseapp.com" in b or "firebaseio.com" in b or "/__/firebase/" in b),
    ("Auth0", ["technologies/auth0", "protocols/oauth"], lambda h, b: ".auth0.com" in b or "auth0-spa-js" in b),
    ("OAuth sign-in", ["protocols/oauth"],
     lambda h, b: "accounts.google.com" in b or "login.microsoftonline.com" in b or "/oauth/authorize" in b),
    ("GraphQL", ["protocols/graphql"], lambda h, b: "/graphql" in b or "__typename" in b),
    ("Django", ["frameworks/django"],
     lambda h, b: "csrftoken=" in h.get("set-cookie", "") or "csrfmiddlewaretoken" in b),
    ("Spring", ["frameworks/springboot"], lambda h, b: "jsessionid=" in h.get("set-cookie", "")),
    ("FastAPI", ["frameworks/fastapi"], lambda h, b: "fastapi" in b and "openapi.json" in b),
    ("API documentation", ["custom/api_spec_testing"],
     lambda h, b: "swagger-ui" in b or "openapi.json" in b or "redoc" in b),
    ("Login form", ["vulnerabilities/authentication_jwt", "vulnerabilities/csrf"],
     lambda h, b: 'type="password"' in b or "type='password'" in b or "type=password" in b),
]


def detect(headers, body):
    h = {k.lower(): str(v).lower() for k, v in dict(headers).items()}
    b = (body or "").lower()
    return [{"name": name, "skills": list(skills)} for name, skills, test in SIGNALS if test(h, b)]


def _result(url, reachable, found=(), note=""):
    skills = []
    for t in found:
        skills += [s for s in t["skills"] if s not in skills]
    return {"url": url, "reachable": reachable, "technologies": [t["name"] for t in found],
            "skills": skills, "note": note}


async def fingerprint(url, hosts):
    """GET the page; redirects are followed only to hosts on the allowlist, and at most MAX_BYTES are read."""
    allowed = {x.strip().lower() for x in hosts if x.strip()}
    current = url
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, trust_env=False,
                                 headers={"User-Agent": "StrixConsole-fingerprint/1"}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(current)
            if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in allowed:
                note = "Redirected to a host outside the allowlist; not followed" if current != url \
                    else "This hostname is not in the operator-configured target allowlist"
                return _result(url, current != url, note=note)
            try:
                async with client.stream("GET", current) as r:
                    if r.is_redirect and r.headers.get("location"):
                        current = urljoin(current, r.headers["location"])
                        continue
                    data = b""
                    async for chunk in r.aiter_bytes():
                        data += chunk
                        if len(data) >= MAX_BYTES:
                            break
                    body = data[:MAX_BYTES].decode(r.encoding or "utf-8", errors="replace")
                    return _result(url, True, detect(r.headers, body))
            except (httpx.HTTPError, asyncio.TimeoutError):
                return _result(url, False, note="Could not reach this target")
    return _result(url, True, note="Too many redirects")


async def fingerprint_all(urls, hosts):
    return list(await asyncio.gather(*(fingerprint(u, hosts) for u in urls)))
