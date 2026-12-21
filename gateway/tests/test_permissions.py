from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.permissions import (
    AuthenticationRequired, Permission, PermissionDenied, authentication_required_response,
    permission_denied_response, require_permission,
)
from app.core.config import settings
from app.middleware.jwt_auth import JWTAuthenticationMiddleware


@pytest.mark.parametrize("role", ["user", "viewer"])
@pytest.mark.parametrize("permission", list(Permission))
def test_role_matrix(role, permission):
    from types import SimpleNamespace

    request = SimpleNamespace(state=SimpleNamespace(jwt_claims={"kind": "user", "role": role}))
    restricted = {"content:write", "publish:schedule", "publish:retry", "reports:manage"}
    if role == "viewer" and permission.value in restricted:
        with pytest.raises(PermissionDenied):
            require_permission(permission)(request)
    else:
        require_permission(permission)(request)


def test_permission_dependency_with_real_jwt_middleware(monkeypatch):
    key = "test-only-permissions-key-32-bytes"
    for name, value in {
        "jwt_secret": key, "jwt_algorithm": "HS256", "jwt_issuer": "",
        "jwt_audience": "", "public_test_routes": False,
    }.items():
        monkeypatch.setattr(settings, name, value)

    app = FastAPI()
    app.add_middleware(JWTAuthenticationMiddleware)
    app.add_exception_handler(AuthenticationRequired, authentication_required_response)
    app.add_exception_handler(PermissionDenied, permission_denied_response)
    calls = []

    @app.post("/schedule", dependencies=[Depends(require_permission(Permission.PUBLISH_SCHEDULE))])
    def schedule():
        calls.append("scheduled")
        return {"ok": True}

    def token(**claims):
        return jwt.encode({"sub": "test-account", "exp": datetime.now(timezone.utc) + timedelta(minutes=5), **claims},
                          key, algorithm="HS256")

    with TestClient(app) as client:
        assert client.post("/schedule").status_code == 401
        for invalid in ("invalid", token(exp=1, kind="user", role="user")):
            assert client.post("/schedule", headers={"Authorization": f"Bearer {invalid}"}).status_code == 401
        for claims in (
            {"kind": "user", "role": "viewer"}, {"kind": "user", "role": "unknown"},
            {"kind": "user"}, {"role": "user"}, {"kind": "service", "role": "user"},
        ):
            response = client.post("/schedule", headers={
                "Authorization": f"Bearer {token(**claims)}", "X-User-Role": "user",
            })
            assert response.status_code == 403
            assert response.json()["code"] == "INSUFFICIENT_PERMISSIONS"
        assert calls == []
        assert client.post("/schedule", headers={
            "Authorization": f"Bearer {token(kind='user', role='user')}",
        }).status_code == 200
        assert calls == ["scheduled"]
