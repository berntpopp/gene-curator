"""OIDC discovery and UserInfo flow on the existing OAuth 2.1 + PKCE server."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_password_hash
from app.models import Scope, ScopeMembership, UserNew
from tests.api.test_mcp_oauth import (
    approve,
    authorize,
    exchange,
    pkce,
    register,
    whoami,
)

pytestmark = pytest.mark.unit


def test_openid_configuration_discovery(client: TestClient) -> None:
    resp = client.get("/.well-known/openid-configuration")
    assert resp.status_code == 200, resp.text
    meta = resp.json()
    assert meta["authorization_endpoint"].endswith("/authorize")
    assert meta["token_endpoint"].endswith("/token")
    assert meta["userinfo_endpoint"].endswith("/api/v1/oauth/userinfo")
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert {"openid", "profile", "email"}.issubset(set(meta["scopes_supported"]))


def test_oidc_pkce_flow_returns_userinfo_and_blocks_non_oidc_endpoints(
    client: TestClient, db_session: Session, test_scope: Scope
) -> None:
    user = UserNew(
        id=uuid4(),
        email="oidc-curator@example.org",
        hashed_password=get_password_hash("OidcPass!2026"),
        name="Dr. OIDC Curator",
        role="user",
        orcid_id="0000-0002-1825-0097",
        institution="University Hospital",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.add(
        ScopeMembership(
            scope_id=test_scope.id,
            user_id=user.id,
            role="reviewer",
            accepted_at=datetime.now(UTC),
            is_active=True,
        )
    )
    db_session.commit()

    session_jwt = create_access_token(data={"sub": str(user.id)})
    client_id = register(
        client, client_name="Kidney-Genetics DB", scope="openid profile email"
    )["client_id"]
    verifier, challenge = pkce()
    req_id = authorize(client, client_id, challenge, scope="openid profile email")
    code = approve(client, session_jwt, req_id)
    tok_resp = exchange(client, client_id, code, verifier)
    assert tok_resp.status_code == 200, tok_resp.text
    access_token = tok_resp.json()["access_token"]

    # /userinfo returns persistent sub, profile, email, ORCID, and active scopes
    info_resp = client.get(
        "/api/v1/oauth/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert info_resp.status_code == 200, info_resp.text
    info = info_resp.json()
    assert info["sub"] == str(user.id)
    assert info["email"] == "oidc-curator@example.org"
    assert info["name"] == "Dr. OIDC Curator"
    assert info["orcid_id"] == "0000-0002-1825-0097"
    assert info["institution"] == "University Hospital"
    assert any(
        s["scope_id"] == str(test_scope.id) and s["role"] == "reviewer"
        for s in info["scopes"]
    )

    # Least privilege: OIDC-only token cannot call regular API endpoints or MCP tools
    me_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me_resp.status_code == 403

    mcp_resp = whoami(client, access_token)
    assert mcp_resp.status_code == 401
