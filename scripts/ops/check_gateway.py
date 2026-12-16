"""Run inside the Gateway container via stdin, including on older images."""

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

REQUIRED = (
    ("/api/content/init", "post"),
    ("/api/dashboard", "get"),
    ("/api/events/stream", "get"),
    ("/api/notifications/stream", "get"),
)


def check_routes(open_url, base, required):
    ok = True
    try:
        with open_url(base + "/openapi.json", timeout=5) as response:
            paths = json.load(response)["paths"]
        for path, method in required:
            present = method in paths.get(path, {})
            print("PASS" if present else "FAIL", method.upper(), path)
            ok &= present
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print("FAIL OpenAPI", type(exc).__name__)
        ok = False

    return ok


def check(open_url, env):
    base = "http://127.0.0.1:" + env.get("GATEWAY_PORT", "8000")
    ok = check_routes(open_url, base, REQUIRED)
    dependencies = {
        "MODULE1_URL": "/health",
        "MODULE2_URL": "/health",
        "MODULE3_URL": "/health",
        "DASHBOARD_URL": "/api/health",
        "NOTIFICATIONS_URL": "/health",
    }
    for key, path in dependencies.items():
        origin = env.get(key, "").rstrip("/")
        if not origin:
            print("FAIL", key, "missing in container environment")
            ok = False
            continue
        try:
            with open_url(origin + path, timeout=5) as response:
                if response.status != 200:
                    raise ValueError("unexpected status")
            print("PASS", key, path)
            if key == "MODULE3_URL":
                ok &= check_routes(open_url, origin, (("/api/publish", "get"),))
            if key == "NOTIFICATIONS_URL":
                ok &= check_routes(open_url, origin, (("/notifications/stream", "get"),))
        except HTTPError as exc:
            print("FAIL", key, "HTTP", exc.code)
            ok = False
        except (OSError, ValueError) as exc:
            reason = exc.reason if isinstance(exc, URLError) else exc
            print("FAIL", key, type(reason).__name__)
            ok = False
    return ok


if __name__ == "__main__":
    sys.exit(0 if check(build_opener(ProxyHandler({})).open, os.environ) else 1)
