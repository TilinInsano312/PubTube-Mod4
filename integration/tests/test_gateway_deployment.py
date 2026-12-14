"""Deployment checks must work even against old containers."""

import io
import json
from urllib.error import URLError

from scripts.ops.check_gateway import check


def test_deployment_check_detects_version_drift_and_unreachable_module(capsys):
    env = {"MODULE1_URL": "http://m1", "NOTIFICATIONS_URL": "http://notifications"}
    gateway = {"/api/content/init": {"post": {}}}
    notifications = {}
    offline = True

    def open_url(url, timeout):
        assert timeout == 5
        if url == "http://m1/health" and offline:
            raise URLError("private connection details")
        paths = notifications if url.startswith("http://notifications/") else gateway
        response = io.BytesIO(json.dumps({"paths": paths}).encode())
        response.status = 200
        return response

    assert not check(open_url, env)
    report = capsys.readouterr().out
    assert "FAIL GET /api/notifications/stream" in report
    assert "FAIL MODULE1_URL" in report
    assert "private connection details" not in report
    offline = False
    gateway["/api/notifications/stream"] = {"get": {}}
    assert not check(open_url, env)
    notifications["/notifications/stream"] = {"get": {}}
    assert check(open_url, env)
