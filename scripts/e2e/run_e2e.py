#!/usr/bin/env python3
"""Non-destructive DEV smoke checks. Full write scenarios are not implemented."""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path


def request(base, path, token=None):
    headers = {"X-Correlation-ID": str(uuid.uuid4())}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def main():
    base = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("E2E_USER_TOKEN")
    results = []
    for name, path, auth, expected in [
        ("gateway health", "/api/health", None, 200),
        ("dashboard requires authentication", "/api/dashboard", None, 401),
    ]:
        actual = request(base, path, auth)
        results.append({"name": name, "expected": expected, "actual": actual, "passed": actual == expected})
    if token:
        actual = request(base, "/api/auth/me", token)
        results.append({"name": "authenticated profile", "expected": 200, "actual": actual, "passed": actual == 200})
    report = {"timestamp": datetime.now(timezone.utc).isoformat(), "mode": "read-only", "results": results,
              "not_implemented": ["registration and session lifecycle", "content upload", "events", "publishing", "persistence", "idempotence", "isolation", "recovery", "end-to-end tracing"]}
    destination = Path(os.environ.get("E2E_REPORT_DIR", "e2e-results"))
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    lines = ["# E2E: read-only smoke", "", f"UTC: {report['timestamp']}", ""]
    lines += [f"- {item['name']}: {'PASS' if item['passed'] else 'FAIL'} (HTTP {item['actual']})" for item in results]
    lines += ["", "Full write scenarios are not implemented."]
    (destination / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{sum(item['passed'] for item in results)}/{len(results)} checks passed; reports: {destination}")
    return 0 if all(item["passed"] for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())
