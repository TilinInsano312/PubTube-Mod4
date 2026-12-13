"""Test the E2E harness against a loopback fixture, not the real M3 service."""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def test_auth_write_is_opt_in_and_does_not_record_secrets(tmp_path):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            seen.append((self.command, self.path, self.headers.get("X-Correlation-ID")))
            if self.path == "/api/health":
                self.respond(200)
            elif self.path == "/api/dashboard":
                self.respond(401)
            elif self.path == "/api/auth/me":
                assert self.headers.get("Authorization") == "Bearer only-test-token"
                self.respond(200)
            else:
                self.respond(404)

        def do_POST(self):
            seen.append((self.command, self.path, self.headers.get("X-Correlation-ID")))
            if self.path == "/api/auth/login":
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert data["email"] == "e2e-test@example.invalid"
                self.respond(200, {"access_token": "only-test-token"}, cookie=True)
            elif self.path in ("/api/auth/refresh", "/api/auth/logout"):
                assert self.headers.get("X-CSRF-Protection") == "1"
                assert "test-cookie" in self.headers.get("Cookie", "")
                self.respond(200 if self.path.endswith("refresh") else 204)
            else:
                self.respond(404)

        def respond(self, status, body=None, cookie=False):
            self.send_response(status)
            if cookie:
                self.send_header("Set-Cookie", "pubtube_refresh=test-cookie; Path=/api/auth")
            self.end_headers()
            if body:
                self.wfile.write(json.dumps(body).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    script = Path(__file__).resolve().parents[2] / "scripts/e2e/run_e2e.py"
    fixture_base = f"http://127.0.0.1:{server.server_port}"
    env = dict(os.environ, E2E_BASE_URL=fixture_base, E2E_TARGET_ENV="dev", E2E_CONFIRM_BASE_URL=fixture_base,
               E2E_REPORT_DIR=str(tmp_path), E2E_MODE="auth-write", E2E_TEST_ACCOUNT_CONFIRMED="yes",
               E2E_TEST_EMAIL="e2e-test@example.invalid", E2E_TEST_PASSWORD="only-test-password")
    env.pop("E2E_REGISTER_TEST_USER", None)
    try:
        result = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        report = json.loads((tmp_path / "results.json").read_text())
        assert len(report["results"]) == 6
        assert all(item["passed"] for item in report["results"])
        assert len({item[2] for item in seen}) == 1
        output = (tmp_path / "results.json").read_text() + (tmp_path / "results.md").read_text()
        assert all(secret not in output for secret in ("only-test-password", "only-test-token", "test-cookie"))
        assert not any(item[1] == "/api/auth/register" for item in seen)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
