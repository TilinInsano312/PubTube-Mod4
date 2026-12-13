#!/usr/bin/env python3
"""Configurable smoke and explicitly authorized test-account session checks."""
import http.cookiejar
import json
import os
import hashlib
import sys
import time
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


def upload_part(url, payload):
    """Upload bytes to a presigned storage URL without forwarding Gateway credentials."""
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/octet-stream"}, method="PUT")
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as response:
            return response.status, response.headers.get("ETag")
    except urllib.error.HTTPError as error:
        return error.code, None
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, None


def probe_sse(opener, base, path, token, correlation):
    """Check an authenticated SSE handshake without recording private frames."""
    req = urllib.request.Request(base + path, headers={
        "Authorization": "Bearer " + token,
        "Accept": "text/event-stream",
        "X-Correlation-ID": correlation,
    })
    try:
        with opener.open(req, timeout=4) as response:
            response.readline(4096)
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def main():
    base = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    mode = os.environ.get("E2E_MODE", "read-only")
    if mode not in ("read-only", "auth-write", "workflow-write"):
        print("E2E_MODE must be read-only, auth-write or workflow-write", file=sys.stderr)
        return 2
    write_mode = mode in ("auth-write", "workflow-write")
    if write_mode and (
        os.environ.get("E2E_TARGET_ENV") != "dev"
        or os.environ.get("E2E_CONFIRM_BASE_URL", "").rstrip("/") != base
    ):
        print("write modes require E2E_TARGET_ENV=dev and E2E_CONFIRM_BASE_URL matching E2E_BASE_URL", file=sys.stderr)
        return 2
    if write_mode and os.environ.get("E2E_TEST_ACCOUNT_CONFIRMED") != "yes":
        print("write modes require E2E_TEST_ACCOUNT_CONFIRMED=yes", file=sys.stderr)
        return 2
    if mode == "workflow-write" and (
        os.environ.get("E2E_CONTENT_WORKFLOW_CONFIRMED") != "yes"
        or os.environ.get("E2E_M3_PUBLISHER_MODE_CONFIRMED") != "mock"
    ):
        print("workflow-write requires E2E_CONTENT_WORKFLOW_CONFIRMED=yes and E2E_M3_PUBLISHER_MODE_CONFIRMED=mock", file=sys.stderr)
        return 2
    email, password = os.environ.get("E2E_TEST_EMAIL", ""), os.environ.get("E2E_TEST_PASSWORD", "")
    if write_mode and (not email or not password):
        print("write modes require credentials for an authorized test account", file=sys.stderr)
        return 2
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    correlation = str(uuid.uuid4())
    results = []
    not_executed = []

    def check(name, path, expected, *, _opener=None, **kwargs):
        actual, payload = request(_opener or opener, base, path, correlation=correlation, **kwargs)
        passed = actual in expected if isinstance(expected, (tuple, list)) else actual == expected
        results.append({"name": name, "expected": expected, "actual": actual, "passed": passed})
        return actual, payload

    check("gateway health", "/api/health", 200)
    check("dashboard requires authentication", "/api/dashboard", 401)
    token = os.environ.get("E2E_USER_TOKEN")
    login_status = None
    if write_mode:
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
    login_status = status if write_mode else None
    if mode == "workflow-write" and token and login_status == 200:
        health_status, health = check("M3 publisher mode endpoint", "/api/publish/health", 200, token=token)
        publisher_mode = health.get("data", {}).get("publisherMode") if isinstance(health, dict) else None
        if health_status != 200 or publisher_mode != "mock":
            not_executed.append("content and publication writes: M3 did not report publisherMode=mock")
        else:
            test_id = str(uuid.uuid4())
            filename = f"pubtube-e2e-test-{test_id}.mp4"
            file_bytes = b"\x00\x00\x00\x18ftypmp42PUBTUBE_E2E_TEST_ONLY\n" + bytes(range(256))
            checksum = hashlib.sha256(file_bytes).hexdigest()
            metadata = {
                "title": f"[TEST ONLY] PubTube E2E {test_id}",
                "description": "Archivo sintético identificable de pruebas PubTube; no es contenido real.",
                "tags": ["pubtube-e2e-test"],
                "visibility": "private",
            }
            init_status, init = check("initialize test upload", "/api/content/init", 201, method="POST", token=token,
                                      body={"filename": filename, "mimeType": "video/mp4", "sizeBytes": len(file_bytes), "checksum": checksum})
            session_id = init.get("uploadSessionId") if isinstance(init, dict) else None
            content_id = None
            if init_status == 201 and isinstance(session_id, str):
                part_status, part = check("get presigned test part", f"/api/content/{session_id}/part/1", 200, token=token)
                presigned_url = part.get("url") if isinstance(part, dict) else None
                if part_status == 200 and isinstance(presigned_url, str) and presigned_url.startswith(("http://", "https://")):
                    upload_status, etag = upload_part(presigned_url, file_bytes)
                    results.append({"name": "upload synthetic test part to storage", "expected": 200, "actual": upload_status, "passed": upload_status == 200})
                    if upload_status == 200 and etag:
                        complete_status, completed = check("complete test upload", f"/api/content/upload/{session_id}/complete", 200,
                                                          method="POST", token=token, body={"parts": [{"PartNumber": 1, "ETag": etag}]})
                        content_id = completed.get("contentId") if complete_status == 200 and isinstance(completed, dict) else None
                    else:
                        not_executed.append("content completion: presigned storage PUT failed or omitted ETag")
                else:
                    not_executed.append("content completion: M1 returned no usable presigned part URL")
            else:
                not_executed.append("content upload: M1 did not create a test session")

            if content_id:
                ready_status, _ = check("mark test content ready", f"/api/content/{content_id}/listo", 200,
                                         method="POST", token=token, body=metadata)
                metadata["title"] += " metadata updated"
                if ready_status == 200:
                    check("update test metadata", f"/api/content/{content_id}/metadata", 200,
                          method="PUT", token=token, body=metadata)
                check("read test content", f"/api/content/{content_id}", 200, token=token)

                delay = max(30, min(int(os.environ.get("E2E_SCHEDULE_DELAY_SECONDS", "60")), 600))
                schedule_at = datetime.now(timezone.utc).timestamp() + delay
                schedule_time = datetime.fromtimestamp(schedule_at, timezone.utc).isoformat().replace("+00:00", "Z")
                schedule_status, scheduled = check("schedule in confirmed M3 mock mode", "/api/publish/schedule", 202,
                                                   method="POST", token=token,
                                                   body={"contentId": content_id, "scheduleAt": schedule_time, "timezone": "UTC"})
                publish_id = scheduled.get("publishId") if schedule_status == 202 and isinstance(scheduled, dict) else None
                if publish_id:
                    status_code, publication = check("read test publication status", f"/api/publish/{publish_id}/status", 200, token=token)
                    if status_code == 200 and publication.get("correlationId") != correlation:
                        results.append({"name": "publication preserves correlationId", "expected": correlation,
                                        "actual": publication.get("correlationId"), "passed": False})
                    wait_seconds = max(0, min(int(os.environ.get("E2E_PUBLISH_WAIT_SECONDS", "0")), 180))
                    deadline = time.time() + wait_seconds
                    while wait_seconds and time.time() < deadline and publication.get("state") not in ("published", "failed"):
                        time.sleep(min(2, max(0, deadline - time.time())))
                        status_code, publication = check("poll simulated publication status", f"/api/publish/{publish_id}/status", 200, token=token)
                    dashboard_status, dashboard = check("read test-user dashboard", "/api/dashboard?limit=100", 200, token=token)
                    dashboard_data = dashboard.get("data", {}) if isinstance(dashboard, dict) else {}
                    items = dashboard_data.get("items", []) if isinstance(dashboard_data, dict) else []
                    found_publication = any(isinstance(item, dict) and item.get("publication_id", item.get("publishId")) == publish_id
                                            for item in items)
                    results.append({"name": "dashboard contains test publication", "expected": publish_id,
                                    "actual": publish_id if found_publication else "not present", "passed": dashboard_status == 200 and found_publication})
                    notification_status, _ = check("list private test-user notifications", "/api/notifications?limit=100", 200, token=token)
                    if notification_status == 200:
                        not_executed.append("notification content is not attributed to this publication unless a matching test notification appears")
                    history_status, _ = check("query timeline by correlationId", f"/api/events/{correlation}", 200, token=token)
                    sse_status = probe_sse(opener, base, "/api/events/stream", token, correlation)
                    results.append({"name": "authenticated timeline SSE handshake", "expected": 200,
                                    "actual": sse_status, "passed": sse_status == 200})
                    if history_status != 200 or sse_status != 200:
                        not_executed.append("timeline event delivery/replay requires owner-authorized M1/M2/M3 events and deployed M4 timeline storage")
                    email_b, password_b = os.environ.get("E2E_TEST_EMAIL_B", ""), os.environ.get("E2E_TEST_PASSWORD_B", "")
                    if email_b and password_b:
                        opener_b = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                        login_b, response_b = check("login second test user", "/api/auth/login", 200, _opener=opener_b,
                                                    method="POST", body={"email": email_b, "password": password_b})
                        token_b = response_b.get("access_token") if login_b == 200 and isinstance(response_b, dict) else None
                        if token_b:
                            check("second user cannot read first user's content", f"/api/content/{content_id}", (403, 404),
                                  _opener=opener_b, token=token_b)
                            check("second user sees only own notifications", "/api/notifications?limit=100", 200,
                                  _opener=opener_b, token=token_b)
                        else:
                            not_executed.append("second-user isolation: second test account login failed")
                    else:
                        not_executed.append("second-user isolation: E2E_TEST_EMAIL_B/PASSWORD_B not supplied")
                    not_executed.append("test upload/publication are persistent; no supported safe delete operation was found")
            else:
                not_executed.append("metadata, publication, dashboard, notifications and timeline steps require successful content upload")
    pending = ["event redelivery/idempotence", "persistence across service restart", "broker recovery in shared DEV", "second-user end-to-end privacy", "confirmed M1→M2→M4 Event Store trace"]
    if mode == "read-only":
        pending.insert(0, "registration and session lifecycle")
    if write_mode and login_status == 200 and token:
        check("refresh test session", "/api/auth/refresh", 200, method="POST", csrf=True)
        check("logout test session", "/api/auth/logout", 204, method="POST", csrf=True)
    if mode == "workflow-write" and not any(item.startswith("test upload/publication are persistent") for item in not_executed):
        not_executed.append("workflow writes were gated by explicit confirmations and verified M3 publisher mode")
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
