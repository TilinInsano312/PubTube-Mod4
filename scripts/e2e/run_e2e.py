#!/usr/bin/env python3
"""Configurable smoke and explicitly authorized test-account session checks."""
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not forward credentials or cookies to an unexpected location."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(opener, base, path, *, method="GET", token=None, body=None, correlation=None, csrf=False):
    headers = {"X-Correlation-ID": correlation or str(uuid.uuid4())}
    if token:
        headers["Authorization"] = "Bearer " + token
    if csrf:
        headers["X-CSRF-Protection"] = "1"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=10) as response:
            raw = response.read(1024 * 1024)
            try:
                parsed = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                parsed = {}
            return response.status, parsed
    except urllib.error.HTTPError as error:
        return error.code, {}
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, {}


def main():
    base = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    mode = os.environ.get("E2E_MODE", "read-only")
    if mode not in ("read-only", "auth-write"):
        print("E2E_MODE must be read-only or auth-write", file=sys.stderr)
        return 2
    if mode == "auth-write" and os.environ.get("E2E_TEST_ACCOUNT_CONFIRMED") != "yes":
        print("auth-write requires E2E_TEST_ACCOUNT_CONFIRMED=yes", file=sys.stderr)
        return 2
    email, password = os.environ.get("E2E_TEST_EMAIL", ""), os.environ.get("E2E_TEST_PASSWORD", "")
    if mode == "auth-write" and (not email or not password):
        print("auth-write requires credentials for an authorized test account", file=sys.stderr)
        return 2
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    correlation = str(uuid.uuid4())
    results = []
    not_executed = []

    def check(name, path, expected, **kwargs):
        actual, payload = request(opener, base, path, correlation=correlation, **kwargs)
        results.append({"name": name, "expected": expected, "actual": actual, "passed": actual == expected})
        return actual, payload

    check("gateway health", "/api/health", 200)
    check("dashboard requires authentication", "/api/dashboard", 401)
    token = os.environ.get("E2E_USER_TOKEN")
    if mode == "auth-write":
        registration_ok = True
        if os.environ.get("E2E_REGISTER_TEST_USER") == "yes":
            status, _ = check("register test user", "/api/auth/register", 201, method="POST",
                              body={"displayName": "PubTube E2E test", "email": email, "password": password})
            registration_ok = status == 201
        else:
            not_executed.append("registration: E2E_REGISTER_TEST_USER not enabled")
        status, response = (None, {})
        if registration_ok:
            status, response = check("login test user", "/api/auth/login", 200, method="POST",
                                     body={"email": email, "password": password})
        token = response.get("access_token") if status == 200 else None
        if status == 200 and (not isinstance(token, str) or not token):
            results.append({"name": "login returned access token", "expected": "present", "actual": "missing", "passed": False})
            token = None
            not_executed.extend(["authenticated profile: login omitted token", "refresh test session: login omitted token"])
        if status != 200:
            not_executed.extend(["authenticated profile", "refresh test session", "logout test session"])
    if token:
        check("authenticated profile", "/api/auth/me", 200, token=token)
    elif mode == "read-only":
        not_executed.append("authenticated profile: E2E_USER_TOKEN not supplied")
    if mode == "auth-write" and status == 200:
        if token:
            check("refresh test session", "/api/auth/refresh", 200, method="POST", csrf=True)
        check("logout test session", "/api/auth/logout", 204, method="POST", csrf=True)
    pending = ["content upload", "events", "publishing", "persistence", "idempotence", "isolation", "recovery", "end-to-end tracing"]
    if mode == "read-only":
        pending.insert(0, "registration and session lifecycle")
    report = {"timestamp": datetime.now(timezone.utc).isoformat(), "mode": mode, "correlationId": correlation,
              "results": results, "not_executed": not_executed, "not_implemented": pending}
    destination = Path(os.environ.get("E2E_REPORT_DIR", "e2e-results"))
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    lines = [f"# E2E: {mode}", "", f"UTC: {report['timestamp']}", f"CorrelationId: {correlation}", ""]
    lines += [f"- {item['name']}: {'PASS' if item['passed'] else 'FAIL'} (HTTP {item['actual']})" for item in results]
    lines += ["", "Not executed:"] + [f"- {name}" for name in not_executed]
    lines += ["", "Pending scenarios:"] + [f"- {name}" for name in pending]
    (destination / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{sum(item['passed'] for item in results)}/{len(results)} checks passed; reports: {destination}")
    return 0 if all(item["passed"] for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())
