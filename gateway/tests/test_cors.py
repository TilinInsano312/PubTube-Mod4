"""Verify browser preflight and authentication failures with configured CORS."""
import os
import subprocess
import sys
from pathlib import Path


def test_preflight_is_origin_scoped_and_authentication_remains_enabled():
    code = '''
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    headers = {"Origin": "https://ui.example", "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    response = client.options("/api/dashboard", headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://ui.example"
    assert response.headers["access-control-allow-credentials"] == "true"
    response = client.get("/api/dashboard", headers={"Origin": "https://ui.example"})
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == "https://ui.example"
    headers["Origin"] = "https://other.example"
    assert client.options("/api/dashboard", headers=headers).status_code == 400
'''
    env = dict(os.environ, GATEWAY_CORS_ORIGINS="https://ui.example", OTEL_TRACES_EXPORTER="none",
               PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
