"""Deterministic integration fixture. It does NOT run Strix or an AI assessment."""
import os
import sys
import time
from pathlib import Path

assert "WORKER_TOKEN" not in os.environ
assert "SESSION_SECRET" not in os.environ
def json_limit(line):
    import json
    return float(json.loads(line)["max_budget_usd"])


print("INTEGRATION TEST FIXTURE — not an AI penetration test", flush=True)
if "cancel" in sys.argv[1]:
    time.sleep(120)
else:
    time.sleep(2 if "slow" in sys.argv[1] else .5)
    if "budget" in sys.argv[1]:
        # Stands in for runtime/budget_control.py: wait for the Worker's budget line on stdin.
        line = sys.stdin.readline()
        print("Budget raised to %g" % json_limit(line) if line else "No budget change", flush=True)
    leak = ""
    if "persona" in sys.argv[1]:
        # Stands in for an agent running `persona password buyer-a`, then echoing the secret in every form.
        import json as _j, urllib.parse, urllib.request
        req = urllib.request.Request(os.environ["PERSONA_HELPER_URL"] + "/helper/password/buyer-a",
                                     headers={"Authorization": "Bearer " + os.environ["PERSONA_HELPER_TOKEN"]})
        leak = urllib.request.urlopen(req, timeout=5).read().decode()
        print("raw", leak, "url", urllib.parse.quote(leak), "plus", urllib.parse.quote_plus(leak), "json", _j.dumps(leak)[1:-1],
              "token", os.environ["PERSONA_HELPER_TOKEN"], flush=True)
    output = Path("strix_runs/fixture")
    output.mkdir(parents=True)
    print("Output  strix_runs/fixture", flush=True)
    import json, sqlite3
    (output / ".state").mkdir()
    (output / ".state" / "agents.json").write_text(json.dumps({"statuses": {"r": "completed"}, "names": {"r": "Root agent"}, "parent_of": {"r": None}}))
    db = sqlite3.connect(output / ".state" / "agents.db")
    db.execute("create table agent_messages (id integer primary key, session_id text, message_data text, created_at text)")
    for name in ("terminal_execute", "browser_action"):
        db.execute("insert into agent_messages (session_id, message_data, created_at) values ('r', ?, '2026-12-12 19:00:00')",
                   (json.dumps({"type": "function_call", "name": name, "arguments": json.dumps({"password": leak})}),))
    db.commit()
    db.close()
    if "findings" in sys.argv[1] or "persona" in sys.argv[1]:
        # Stands in for Strix's vulnerabilities.json: tracked fields plus PoC and evidence that must never be kept.
        found = [{"id": "v1", "title": "IDOR on orders", "severity": "High", "endpoint": "/api/orders/42", "cvss": 8.1,
                  "description": "Order 42 readable by another buyer while signed in with " + leak, "poc_script_code": "curl -s https://localhost/api/orders/42 -H 'Cookie: s=" + leak + "'",
                  "poc_description": "Sign in as the buyer, then request another buyer's order", "technical_analysis": "No ownership check on GET /api/orders/{id}",
                  "fix_verification": "The same request returns 404", "code_locations": [{"file": "api/orders.py", "start_line": 10, "end_line": 14}],
                  "http_exchange": {"request": "GET /api/orders/42"}},
                 {"id": "v2", "title": "Reflected XSS", "severity": "medium", "endpoint": "/search"}]
        if "symlink" in sys.argv[1]:
            Path("elsewhere.json").write_text(json.dumps(found))
            (output / "vulnerabilities.json").symlink_to(Path("elsewhere.json").resolve())
        else:
            (output / "vulnerabilities.json").write_text(json.dumps(found))
    # Fixed fixture usage figures (no model is called).
    (output / "run.json").write_text('{"llm_usage": {"input_tokens": 4000, "output_tokens": 500, '
                                     '"input_tokens_details": {"cached_tokens": 1000}, "cost": 0.0123}}')
    report = "INTEGRATION TEST FIXTURE\nNo real security assessment was performed.\n"
    if leak:
        report += "Logged in with " + leak + "\n"
    if "oversize" in sys.argv[1]:
        report += "x" * (2_000_001 - len(report))
    (output / "penetration_test_report.md").write_text(report)
    print("Fixture completed", flush=True)
    sys.exit(2)
