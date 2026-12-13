"""The part of the instruction file that introduces the personas. Names and methods only, never a secret."""

COMMANDS = {
    "password": ("password",),
    "password_totp": ("password", "code"),
    "email_link": ("link",),
    "session": ("session",),
}


def persona_brief(bundle: list[dict]) -> str:
    if not bundle:
        return ""
    lines = ["", "## Personas", "",
             "You can sign in to the application as the people below. Their secrets are never in this brief: run the",
             "`persona` command in the terminal when you need one, use it at once, and never write it into notes, findings or the report.",
             "`persona list` shows who is available. For an email sign-in, request the link on the sign-in page first, then run",
             "`persona link NAME`: it waits up to a minute and prints `link URL` and `code NNNNNN` lines from the newest mail.", ""]
    for p in bundle:
        cmds = " and ".join(f"`persona {c} {p['name']}`" for c in COMMANDS.get(p["login_method"], ()))
        what = {"password": "password", "password_totp": "password, then a one-time code", "email_link": "a sign-in link sent by email",
                "session": "a ready session token"}[p["login_method"]]
        about = f" {p['description'].strip()}" if p.get("description", "").strip() else ""
        lines.append(f"- **{p['name']}** ({p['role']}).{about} Signs in at {p['login_url']} as `{p['username']}` with {what}: {cmds}.")
    lines += ["",
              "Test what each persona can reach that it should not: sign in as one persona, then try to read or change another",
              "persona's data, and try actions reserved for a different role (cross-role and cross-tenant access). Say in each",
              "finding which persona did what."]
    return "\n".join(lines) + "\n"
