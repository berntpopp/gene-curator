"""Admin-issued password setup links for existing accounts (#700)."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import (
    create_access_token,
    get_password_hash,
    hash_personal_access_token,
)
from app.models import AuditLogNew, Scope, ScopeMembership, UserNew

pytestmark = pytest.mark.unit

OLD, NEW = "OldPassword!2026", "NewPassword!2026"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _member(db: Session, **overrides: Any) -> UserNew:
    fields: dict[str, Any] = {
        "email": f"member-{uuid4().hex[:6]}@test.org",
        "hashed_password": get_password_hash(OLD),
        "name": "Member",
        "role": "user",
        "is_active": True,
        **overrides,
    }
    user = UserNew(id=uuid4(), **fields)
    db.add(user)
    db.commit()
    return user


def _issue(client: TestClient, token: str, user_id: object) -> Any:
    return client.post(f"/api/v1/users/{user_id}/setup-link", headers=_bearer(token))


def _link_token(client: TestClient, admin_token: str, user: UserNew) -> str:
    response = _issue(client, admin_token, user.id)
    assert response.status_code == 201, response.text
    url: str = response.json()["setup_url"]
    assert "/setup-password?token=" in url
    return url.split("token=", 1)[1]


def _redeem(client: TestClient, token: str, password: str = NEW) -> int:
    return client.post(
        "/api/v1/auth/setup-password",
        json={"token": token, "new_password": password},
    ).status_code


def _login(client: TestClient, user: UserNew, password: str) -> Any:
    return client.post(
        "/api/v1/auth/login", json={"email": user.email, "password": password}
    )


def test_new_link_sets_the_password_once_and_replaces_the_earlier_link(
    client: TestClient, db_session: Session, admin_token: str
) -> None:
    user = _member(db_session)
    first = _link_token(client, admin_token, user)
    second = _link_token(client, admin_token, user)

    db_session.refresh(user)
    assert user.password_setup_token_hash == hash_personal_access_token(second)
    assert _login(client, user, OLD).status_code == 200  # issuing alone changes nothing

    assert _redeem(client, first) == 400
    assert _redeem(client, second) == 200
    assert _login(client, user, NEW).status_code == 200
    assert _login(client, user, OLD).status_code == 401
    assert _redeem(client, second, "Another!2026") == 400


def test_password_change_cancels_an_unused_link(
    client: TestClient, db_session: Session, admin_token: str
) -> None:
    user = _member(db_session)
    token = _link_token(client, admin_token, user)
    reset = client.put(
        f"/api/v1/users/{user.id}/password",
        json={"new_password": NEW},
        headers=_bearer(admin_token),
    )
    assert reset.status_code == 200
    assert _redeem(client, token, "Another!2026") == 400
    assert _login(client, user, NEW).status_code == 200


def test_link_lasts_seven_days(
    client: TestClient, db_session: Session, admin_token: str
) -> None:
    user = _member(db_session)
    body = _issue(client, admin_token, user.id).json()
    left = datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < left <= timedelta(days=7)

    user.password_setup_expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    assert _redeem(client, body["setup_url"].split("token=", 1)[1]) == 400


@pytest.mark.parametrize("overrides", [{"is_agent": True}, {"is_active": False}])
def test_agent_and_deactivated_accounts_get_no_link(
    client: TestClient,
    db_session: Session,
    admin_token: str,
    overrides: dict[str, bool],
) -> None:
    user = _member(db_session, **overrides)
    assert _issue(client, admin_token, user.id).status_code == 400
    db_session.refresh(user)
    assert user.password_setup_token_hash is None


def test_link_issued_before_deactivation_is_refused(
    client: TestClient, db_session: Session, admin_token: str
) -> None:
    user = _member(db_session)
    token = _link_token(client, admin_token, user)
    user.is_active = False
    db_session.commit()
    assert _redeem(client, token) == 400


def test_unknown_user_is_404(client: TestClient, admin_token: str) -> None:
    assert _issue(client, admin_token, uuid4()).status_code == 404


def test_only_application_admins_can_issue(
    client: TestClient, db_session: Session, test_scope: Scope
) -> None:
    user, scope_admin, plain = (_member(db_session) for _ in range(3))
    for member, role in ((user, "curator"), (scope_admin, "admin")):
        db_session.add(
            ScopeMembership(
                scope_id=test_scope.id,
                user_id=member.id,
                role=role,
                accepted_at=datetime.now(UTC),
            )
        )
    db_session.commit()
    for caller in (scope_admin, plain):
        token = create_access_token({"sub": str(caller.id)})
        assert _issue(client, token, user.id).status_code == 403
    db_session.refresh(user)
    assert user.password_setup_token_hash is None


def test_audit_entry_names_actor_and_account_but_no_token(
    client: TestClient,
    db_session: Session,
    admin_token: str,
    test_user_admin: UserNew,
) -> None:
    user = _member(db_session)
    token = _link_token(client, admin_token, user)
    entry = db_session.scalars(
        select(AuditLogNew).where(AuditLogNew.entity_id == user.id)
    ).one()
    assert entry.operation == "ISSUE_PASSWORD_SETUP_LINK"
    assert (entry.entity_type, entry.user_id) == ("users", test_user_admin.id)
    stored = str({c.key: getattr(entry, c.key) for c in entry.__mapper__.column_attrs})
    assert token not in stored
    assert hash_personal_access_token(token) not in stored


def test_redeeming_ends_existing_sessions(
    client: TestClient, db_session: Session, admin_token: str
) -> None:
    user = _member(db_session)
    session = _login(client, user, OLD).json()

    def alive(tokens: dict[str, str]) -> tuple[int, int]:
        me = client.get("/api/v1/auth/me", headers=_bearer(tokens["access_token"]))
        renewed = client.post(
            "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        return me.status_code, renewed.status_code

    link = _link_token(client, admin_token, user)
    assert alive(session) == (200, 200)
    assert _redeem(client, link) == 200
    assert alive(session) == (401, 401)
    assert alive(_login(client, user, NEW).json()) == (200, 200)
