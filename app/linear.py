"""Linear's GraphQL API, called only at https://api.linear.app/graphql with the workspace's API key."""
import httpx

from .integrations import IntegrationError

URL = "https://api.linear.app/graphql"
LASTING_CODES = {"AUTHENTICATION_ERROR", "FORBIDDEN", "UNAUTHENTICATED"}
PASSING_CODES = {"RATELIMITED", "INTERNAL_SERVER_ERROR"}


async def call(key: str, query: str, variables: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            r = await client.post(URL, json={"query": query, "variables": variables},
                                  headers={"Authorization": key, "Content-Type": "application/json"})
    except httpx.HTTPError:
        raise IntegrationError("Could not reach Linear", lasting=False) from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    errors = body.get("errors") if isinstance(body, dict) else None
    codes = {str(((e or {}).get("extensions") or {}).get("code") or "").upper() for e in errors or []}
    message = str((errors or [{}])[0].get("message") or "")[:200] if errors else ""
    if r.status_code in (401, 403) or codes & LASTING_CODES:
        raise IntegrationError("Linear rejected the API key or its permissions" + (f": {message}" if message else ""), lasting=True)
    if r.status_code == 429 or r.status_code >= 500 or codes & PASSING_CODES:
        raise IntegrationError(f"Linear is unavailable (HTTP {r.status_code})", lasting=False)
    if errors or r.status_code != 200:
        raise IntegrationError("Linear refused the request" + (f": {message}" if message else ""), lasting=False, rejected=True)
    return body.get("data") or {}


async def teams(key: str) -> list:
    data = await call(key, "query { teams(first: 100) { nodes { id key name } } }", {})
    return [{k: t[k] for k in ("id", "key", "name")} for t in data["teams"]["nodes"]]


async def team_setup(key: str, team_id: str) -> dict:
    data = await call(key, "query($id: String!) { team(id: $id) { states { nodes { id type position } } labels { nodes { id name } } } }",
                      {"id": team_id})
    states = sorted(data["team"]["states"]["nodes"], key=lambda s: s.get("position") or 0)
    first = lambda kind: next((s["id"] for s in states if s["type"] == kind), None)
    return {"done_state_id": first("completed"), "canceled_state_id": first("canceled"), "todo_state_id": first("unstarted"),
            "labels": [{"id": l["id"], "name": l["name"]} for l in data["team"]["labels"]["nodes"]]}


async def create_issue(key: str, team_id: str, title: str, body: str, priority: int, label_id=None) -> dict:
    inp = {"teamId": team_id, "title": title, "description": body, "priority": priority}
    if label_id:
        inp["labelIds"] = [label_id]
    data = await call(key, "mutation($input: IssueCreateInput!) { issueCreate(input: $input) { success issue { id identifier url state { type } } } }",
                      {"input": inp})
    issue = data["issueCreate"]["issue"]
    return {"id": issue["id"], "identifier": issue["identifier"], "url": issue["url"], "state_type": (issue.get("state") or {}).get("type")}


async def comment(key: str, issue_id: str, body: str) -> None:
    await call(key, "mutation($input: CommentCreateInput!) { commentCreate(input: $input) { success } }",
               {"input": {"issueId": issue_id, "body": body}})


async def set_state(key: str, issue_id: str, state_id: str) -> None:
    await call(key, "mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success } }",
               {"id": issue_id, "input": {"stateId": state_id}})


async def create_webhook(key: str, team_id: str, url: str, secret: str) -> str:
    data = await call(key, "mutation($input: WebhookCreateInput!) { webhookCreate(input: $input) { success webhook { id } } }",
                      {"input": {"url": url, "teamId": team_id, "resourceTypes": ["Issue"], "secret": secret}})
    return data["webhookCreate"]["webhook"]["id"]


async def delete_webhook(key: str, webhook_id: str) -> None:
    await call(key, "mutation($id: String!) { webhookDelete(id: $id) { success } }", {"id": webhook_id})
