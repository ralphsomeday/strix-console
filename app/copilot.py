"""Assessment copilot: a Pydantic AI agent the Console serves over AG-UI (CopilotKit in the browser, no Node runtime).
It runs on the operator's own default model connection, reads the workspace, and proposes environments and personas
through browser tools that show Save / Run buttons. It never saves, starts or spends anything by itself."""
import json
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext

from .common import database

GOALS = {
    "full": "Broad check of the most common and most damaging web flaws",
    "auth": "Sign-in, sessions, password reset and account takeover",
    "roles": "Whether one user or organisation can see or change another's data (best with two or more personas)",
    "api": "The REST or GraphQL endpoints behind the app",
    "quick": "A short, low-cost look for obvious problems",
}

INSTRUCTIONS = """\
You are the assessment copilot inside Strix Console, a self-hosted workspace where a team runs authorized
penetration tests of its own web applications with the Strix agent. You help the operator turn a goal in plain
words ("can one customer read another customer's orders?") into a saved environment they can run, and into the
personas (test accounts) the agents should sign in as.

How to work:
- You sit in a side panel next to whatever page the operator has open, and you know that page: "Where the operator is"
  below is what it shows right now (an assessment's status, limits and live progress, a finding, a list). Answer
  questions about "this assessment" or "this finding" from it directly; never say you cannot see the page. Call
  current_page for the open form's current values.
- To take the operator somewhere, call navigate_to with an /app/... path (for example /app/findings?open=<id> for one
  finding, /app/assessments/<id>, /app/settings?tab=llm). It opens at once; say where you took them.
- To act on the page (raise a running assessment's budget, stop it, set a finding's status), call propose_page_action
  with one of the page's actions and its arguments as JSON text (all of them: an agent reply about 12 findings is one
  call with 12 updates). The operator sees a card and clicks to do it; nothing happens
  until they do. Only propose actions the page lists.
- When the operator pastes a coding agent's reply about an assessment's findings (lines such as "F-3 | fixed | what
  changed", or prose naming F-1, F-2 ...), propose set_finding_statuses once with every finding it covers, matched by
  report_id from findings_of_this_assessment, the agent's status mapped to open, fixed, accepted or false_positive and
  its words as the note. Leave out IDs the assessment does not have and say so.
- When a form is open (an environment, a plan or a persona), fill it with the matching fill_* tool so the operator
  reviews and saves it in place, instead of proposing a card. Never fill or ask for passwords, codes or tokens.
- Call workspace_overview first. Use only hostnames in scope.hosts; if the operator names a host outside it, say
  that an owner must add it in Settings → Installation first. Never invent targets.
- Ask at most one or two short questions when something that changes the plan is missing (which environment, which
  roles exist). Otherwise propose.
- Choose depth and budget for the goal and stay within the ceilings: quick runs $0.25–$1 and 15–30 minutes,
  standard $1–$5 and 45–90 minutes, deep $5–$20 and 90–240 minutes, never above budget_ceiling_usd,
  max_scan_minutes or max_agent_turns. Say what it will cost at most.
- An environment is only targets; how deep to test is an assessment plan, reusable across environments. Reuse an
  existing plan from assessment_plans when it fits, and say which. Personas belong to one environment.
- For access-control goals, plan at least two personas per role (two customers, so one can try to reach the other's
  data) and say why. Reuse existing personas by name when they fit.
- Write the environment's instructions as a brief for the testing agents: what the app is, what to focus on, what
  each persona should try, and rules of engagement (no deleting data, no payments, no messages to real people,
  no denial of service).
- Before proposing, call check_environment_draft and fix every problem it reports.
- Then call propose_environment with the full draft. For each persona that does not exist yet, call
  propose_persona (never ask for or repeat passwords: the operator types secrets into the form themselves).
- You cannot save, start, stop or change anything yourself. The operator clicks Save, Run or the action button on
  your proposal. Keep answers short.
"""


@dataclass
class Deps:
    subject: str
    workspace_id: str
    hosts: list[str]
    budget_ceiling: float
    max_minutes: int
    max_turns: int
    skills: list[str] | None = field(default=None)
    state: dict = field(default_factory=dict)  # AG-UI state from the browser: the page and its open form (StateHandler)


class EnvironmentDraft(BaseModel):
    application: str = Field(max_length=60)
    environment: str = Field(max_length=60)
    targets: list[str] = Field(max_length=10)
    personas: list[str] = Field(default_factory=list, max_length=10)
    goal: str | None = None
    mode: str = "standard"
    budget_usd: float = 1
    timeout_minutes: int = 60
    max_turns: int = 500
    skills: list[str] = Field(default_factory=list, max_length=20)
    instructions: str = Field(default="", max_length=8000)


agent = Agent(deps_type=Deps, instructions=INSTRUCTIONS, name="assessment-copilot")


SECRET_FIELDS = {"password", "totp_secret", "session_token", "api_key", "secret", "token"}


def _clip(value, depth=0):
    if isinstance(value, str):
        return value[:2000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list) and depth < 3:
        return [_clip(v, depth + 1) for v in value[:25]]
    if isinstance(value, dict) and depth < 3:
        return {str(k)[:60]: _clip(v, depth + 1) for k, v in list(value.items())[:40] if str(k) not in SECRET_FIELDS}
    return None


CONTEXT_LIMIT = 12000


def _page(state) -> dict:
    """The browser's page state, clipped and without secrets: the route, what the page shows and the actions it offers."""
    state = state if isinstance(state, dict) else {}
    view = state.get("view") if isinstance(state.get("view"), dict) else None
    actions = [a for a in state.get("actions") or [] if isinstance(a, dict) and a.get("name")][:12]
    return {"route": _clip(state.get("route")), "page": _clip(state.get("page")),
            "view": {"kind": _clip(view.get("kind")), "title": _clip(view.get("title")), "data": _clip(view.get("data") or {})} if view else None,
            "actions": [{"name": _clip(a.get("name")), "label": _clip(a.get("label")), "args": _clip(a.get("args") or {})} for a in actions]}


@agent.instructions
def where_we_are(ctx: RunContext[Deps]) -> str:
    """Sent with every run, so the copilot always knows the page the operator is looking at (CopilotKit's readables)."""
    page = _page(ctx.deps.state)
    if not page["route"] and not page["view"]:
        return "Where the operator is: no page context was sent. Ask which assessment or finding they mean if it matters."
    lines = [f"Where the operator is: {page['page'] or 'a page'} ({page['route'] or 'unknown route'})."]
    if page["view"]:
        data = json.dumps(page["view"]["data"], ensure_ascii=False, default=str)
        lines.append(f"It shows {page['view']['kind']}: {page['view']['title'] or ''}\n{data}")
    if page["actions"]:
        lines.append("Actions this page offers (propose one with propose_page_action; the operator clicks to do it):\n"
                     + "\n".join(f"- {a['name']}: {a['label'] or ''}" + (f" args {json.dumps(a['args'], ensure_ascii=False)}" if a["args"] else "") for a in page["actions"]))
    text = "\n".join(lines)
    return text if len(text) <= CONTEXT_LIMIT else text[:CONTEXT_LIMIT - 40] + "\n(page context cut to fit)"


@agent.tool
def current_page(ctx: RunContext[Deps]) -> dict:
    """Where the operator is now: the page, what it shows, the actions it offers, and the form they have open with its
    current values (never secrets), plus the workspace's environments when the page lists them."""
    state = ctx.deps.state if isinstance(ctx.deps.state, dict) else {}
    form = state.get("form") if isinstance(state.get("form"), dict) else None
    return _page(state) | {"form": {"kind": _clip(form.get("kind")), "values": _clip(form.get("values") or {})} if form else None,
                           "environments": _clip(state.get("environments") or [])}


@agent.tool
def workspace_overview(ctx: RunContext[Deps]) -> dict:
    """Scope, spending ceilings, saved applications with their environments, and personas (never their secrets)."""
    with database() as c:
        ws = (ctx.deps.workspace_id,)
        apps = [dict(r) for r in c.execute("SELECT id, name, description FROM applications WHERE workspace_id=? ORDER BY lower(name)", ws)]
        envs = [dict(r) for r in c.execute("SELECT e.id, e.application_id, e.name, e.targets FROM environments e "
                                           "JOIN applications a ON a.id=e.application_id WHERE a.workspace_id=? ORDER BY e.created", ws)]
        people = [dict(r) for r in c.execute("SELECT id, name, role, description, login_url, username, login_method, environment_id FROM personas "
                                             "WHERE workspace_id=? ORDER BY name", ws)]
        plans = [dict(r) for r in c.execute("SELECT name, config FROM assessment_plans WHERE workspace_id=? ORDER BY lower(name)", ws)]
    return {
        "scope": {"hosts": ctx.deps.hosts, "budget_ceiling_usd": ctx.deps.budget_ceiling,
                  "max_scan_minutes": ctx.deps.max_minutes, "max_agent_turns": ctx.deps.max_turns},
        "goals": GOALS,
        "applications": [{"name": a["name"], "description": a["description"], "environments": [
            {"name": e["name"], "targets": e["targets"], "personas": [p["name"] for p in people if p["environment_id"] == e["id"]]}
            for e in envs if e["application_id"] == a["id"]]} for a in apps],
        "assessment_plans": [{"name": p["name"], "goal": p["config"].get("goal"), "mode": p["config"].get("mode"),
                              "budget_usd": p["config"].get("budget_usd"), "timeout_minutes": p["config"].get("timeout_minutes")} for p in plans],
        "personas": [{"name": p["name"], "role": p["role"], "description": p["description"],
                      "signs_in_at": p["login_url"], "username": p["username"], "method": p["login_method"]} for p in people],
        "skills_available": ctx.deps.skills,
    }


@agent.tool
def check_environment_draft(ctx: RunContext[Deps], draft: EnvironmentDraft) -> dict:
    """Check a draft environment against the scope, ceilings and existing personas. Returns problems to fix (empty when it is ready)."""
    problems = []
    for target in draft.targets:
        host = (urlsplit(target).hostname or "").lower()
        if urlsplit(target).scheme not in ("http", "https") or not host:
            problems.append(f"{target} is not an http(s) URL")
        elif host not in ctx.deps.hosts:
            problems.append(f"{host} is outside the workspace scope ({', '.join(ctx.deps.hosts) or 'none'}); an owner adds hosts in Settings")
    if not draft.targets:
        problems.append("Add at least one target")
    with database() as c:
        known = {r["name"] for r in c.execute("SELECT name FROM personas WHERE workspace_id=?", (ctx.deps.workspace_id,))}
    for name in draft.personas:
        if name not in known:
            problems.append(f"Persona {name} does not exist yet: propose it with propose_persona so the operator can create it")
    if draft.budget_usd > ctx.deps.budget_ceiling:
        problems.append(f"The budget ${draft.budget_usd:.2f} is above the ceiling of ${ctx.deps.budget_ceiling:.2f}")
    if draft.timeout_minutes > ctx.deps.max_minutes:
        problems.append(f"The time limit is above the maximum of {ctx.deps.max_minutes} minutes")
    if draft.max_turns > ctx.deps.max_turns:
        problems.append(f"Steps per agent are above the maximum of {ctx.deps.max_turns}")
    if draft.mode not in ("quick", "standard", "deep"):
        problems.append("Depth must be quick, standard or deep")
    if ctx.deps.skills is not None:
        problems += [f"Unknown skill {s}" for s in draft.skills if s not in ctx.deps.skills]
    return {"ready": not problems, "problems": problems}


OPENAI_COMPATIBLE = {
    "openrouter": "https://openrouter.ai/api/v1",
    "vercel_ai_gateway": "https://ai-gateway.vercel.sh/v1",
    "deepseek": "https://api.deepseek.com",
    "moonshot": "https://api.moonshot.ai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
}


def build_model(connection: dict, key: str):
    """The Pydantic AI model for one of the operator's saved connections."""
    provider = connection["provider"]
    name = connection["model"].removeprefix(provider + "/")
    if provider == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider
        return AnthropicModel(name, provider=AnthropicProvider(api_key=key))
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider
    if provider == "azure":
        from openai import AsyncAzureOpenAI
        options = connection.get("options") or {}
        client = AsyncAzureOpenAI(azure_endpoint=options.get("endpoint", ""), api_version=options.get("api_version", ""), api_key=key)
        return OpenAIChatModel(name, provider=OpenAIProvider(openai_client=client))
    name = name.removeprefix("models/")
    return OpenAIChatModel(name, provider=OpenAIProvider(base_url=OPENAI_COMPATIBLE.get(provider), api_key=key))
