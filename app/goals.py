"""What a plan starts from per goal: the same texts, skills, depth, minutes and steps as the UI's goal cards (GOALS and
SAFETY in frontend/src/main.jsx; test_mcp_setup compares the two). Used for plans Claude creates over MCP."""

SAFETY = ("\n\nRules of engagement: do not delete data, submit payments, send messages or emails to real people, or run "
          "denial-of-service tests.")
RULES = "Rules of engagement:"

GOALS = {
    "full": {"title": "Full check of my web app", "mode": "standard", "minutes": 60, "turns": 500,
        "skills": ["vulnerabilities/idor", "vulnerabilities/broken_function_level_authorization",
        "vulnerabilities/business_logic", "vulnerabilities/authentication_jwt", "vulnerabilities/xss",
        "vulnerabilities/sql_injection", "vulnerabilities/ssrf", "vulnerabilities/mass_assignment",
        "vulnerabilities/information_disclosure", "vulnerabilities/csrf"],
        "instructions": ("Assess the whole application the way a real attacker would. Map the pages and API calls first, then test "
                         "sign-in, access control between users, input handling (injection, XSS, SSRF) and anything that exposes "
                         "data it should not. Report only issues you can reproduce, with the exact request.")},
    "auth": {"title": "Logins and account security", "mode": "standard", "minutes": 45, "turns": 400,
        "skills": ["vulnerabilities/authentication_jwt", "vulnerabilities/csrf", "vulnerabilities/open_redirect",
        "vulnerabilities/business_logic", "vulnerabilities/race_conditions", "vulnerabilities/information_disclosure",
        "protocols/oauth"],
        "instructions": ("Focus on how users sign in and stay signed in: login, sign-up, password reset, magic links, session and "
                         "token handling, logout, and any OAuth or SSO flow. Look for ways to take over another account or to stay "
                         "signed in after you should not be. Keep login attempts per account low so no real account gets locked.")},
    "roles": {"title": "Roles and data separation", "mode": "deep", "minutes": 90, "turns": 800,
        "skills": ["vulnerabilities/idor", "vulnerabilities/broken_function_level_authorization",
        "vulnerabilities/mass_assignment", "vulnerabilities/business_logic", "vulnerabilities/information_disclosure"],
        "instructions": ("Focus on access control. For every object you can reach (records, files, invoices, messages), check "
                         "whether a different user, role or organisation can read, change or delete it by changing an ID or calling"
                         " the API directly. Check whether a lower role can reach admin-only actions. Name the roles you find and "
                         "which boundary each issue breaks.")},
    "api": {"title": "API check", "mode": "standard", "minutes": 60, "turns": 600,
        "skills": ["custom/api_spec_testing", "vulnerabilities/idor",
        "vulnerabilities/broken_function_level_authorization", "vulnerabilities/mass_assignment",
        "vulnerabilities/authentication_jwt", "vulnerabilities/sql_injection", "vulnerabilities/nosql_injection",
        "vulnerabilities/ssrf"],
        "instructions": ("Focus on the API the app uses. Find its endpoints (from the front-end code, API documentation or "
                         "traffic), then test authentication, authorisation per object and per action, input validation and "
                         "injection, and responses that return more data than the screen shows.")},
    "quick": {"title": "Quick health check", "mode": "quick", "minutes": 15, "turns": 150,
        "skills": ["vulnerabilities/information_disclosure", "vulnerabilities/xss", "vulnerabilities/open_redirect"],
        "instructions": ("Do a short pass for obvious problems: exposed files and secrets, debug pages, missing security headers, "
                         "reflected XSS and open redirects. Keep it brief.")},
    "custom": {"title": "Custom", "mode": "quick", "minutes": 60, "turns": 500,
        "skills": [],
        "instructions": ""},
}
