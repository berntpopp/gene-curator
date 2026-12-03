"""Email/ORCID scope member provisioning and password-setup redemption tests."""

import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import (
    create_access_token,
    get_password_hash,
    hash_personal_access_token,
)
from app.models import Scope, ScopeMembership, UserNew

pytestmark = pytest.mark.unit


def _auth(user: UserNew) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {create_access_token(data={'sub': str(user.id)})}"
    }


def _scope_admin(db: Session, scope: Scope) -> UserNew:
    admin = UserNew(
        id=uuid4(),
        email=f"scope-admin-{uuid4().hex[:6]}@test.org",
        hashed_password=get_password_hash("AdminPass!123"),
        name="Scope Admin",
        role="user",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.add(
        ScopeMembership(
            scope_id=scope.id,
            user_id=admin.id,
            role="admin",
            accepted_at=datetime.now(UTC),
            is_active=True,
        )
    )
    db.commit()
    return admin


def test_provision_new_user_by_email_and_redeem_password_setup(
    client: TestClient, db_session: Session, test_scope: Scope
) -> None:
    admin = _scope_admin(db_session, test_scope)
    resp = client.post(
        f"/api/v1/scopes/{test_scope.id}/invitations",
        headers=_auth(admin),
        json={
            "email": "Expert.New@Example.org",
            "name": "Dr. New Expert",
            "orcid_id": "0000-0002-1825-0097",
            "institution": "Charite Berlin",
            "role": "reviewer",
            "provision_user": True,
            "auto_accept": True,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["user_created"] is True
    assert data["is_pending"] is False
    assert data["user_email"] == "expert.new@example.org"
    assert data["user_orcid"] == "0000-0002-1825-0097"
    assert data["setup_url"] and "token=" in data["setup_url"]

    token = data["setup_url"].split("token=", 1)[1]
    setup_resp = client.post(
        "/api/v1/auth/setup-password",
        json={"token": token, "new_password": "FreshPassword!2026"},
    )
    assert setup_resp.status_code == 200, setup_resp.text

    # Single-use: second redemption must fail
    replay = client.post(
        "/api/v1/auth/setup-password",
        json={"token": token, "new_password": "AnotherPassword!2026"},
    )
    assert replay.status_code == 400

    # User can now log in with their new password and see orcid_id + institution on /me
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "expert.new@example.org", "password": "FreshPassword!2026"},
    )
    assert login_resp.status_code == 200, login_resp.text
    me_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {login_resp.json()['access_token']}"},
    )
    assert me_resp.status_code == 200
    me = me_resp.json()
    assert me["orcid_id"] == "0000-0002-1825-0097"
    assert me["institution"] == "Charite Berlin"


def test_invite_matches_existing_user_by_orcid_or_email_without_duplicating(
    client: TestClient, db_session: Session, test_scope: Scope
) -> None:
    admin = _scope_admin(db_session, test_scope)
    existing = UserNew(
        id=uuid4(),
        email="existing@example.org",
        hashed_password=get_password_hash("ExistingPass!1"),
        name="Dr. Existing",
        role="user",
        orcid_id="0000-0001-5109-3700",
        is_active=True,
    )
    db_session.add(existing)
    db_session.commit()

    resp = client.post(
        f"/api/v1/scopes/{test_scope.id}/invitations",
        headers=_auth(admin),
        json={
            "email": "different-alias@example.org",
            "orcid_id": "0000-0001-5109-3700",
            "role": "curator",
            "provision_user": True,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["user_id"] == str(existing.id)
    assert data["user_created"] is False
    assert data["setup_url"] is None
    assert data["is_pending"] is True


def test_expired_setup_token_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    raw_token = secrets.token_urlsafe(24)
    user = UserNew(
        id=uuid4(),
        email="expired@example.org",
        hashed_password=get_password_hash("OldPass!123"),
        name="Expired User",
        role="user",
        is_active=True,
        password_setup_token_hash=hash_personal_access_token(raw_token),
        password_setup_expires_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(user)
    db_session.commit()

    resp = client.post(
        "/api/v1/auth/setup-password",
        json={"token": raw_token, "new_password": "NewPassword!2026"},
    )
    assert resp.status_code == 400


def test_email_invite_without_provision_user_returns_400(
    client: TestClient, db_session: Session, test_scope: Scope
) -> None:
    admin = _scope_admin(db_session, test_scope)
    resp = client.post(
        f"/api/v1/scopes/{test_scope.id}/invitations",
        headers=_auth(admin),
        json={"email": "nobody@example.org", "role": "reviewer"},
    )
    assert resp.status_code == 400
