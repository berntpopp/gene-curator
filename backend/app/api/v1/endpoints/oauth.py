"""OAuth 2.1 consent and OIDC UserInfo endpoints (#462).

Consent routes are session-only so a personal or OAuth access token cannot mint
another grant. ``GET /userinfo`` accepts Bearer OAuth/JWT tokens for external
Relying Parties such as Kidney-Genetics DB.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_active_user, reject_personal_access_token
from app.mcp import oauth
from app.models import Scope, ScopeMembership, UserNew

router = APIRouter()


class OAuthAuthorizationRequest(BaseModel):
    """A pending OAuth client authorization, as the consent page shows it."""

    client_name: str
    redirect_uri: str
    scopes: list[str]


class OAuthConsent(BaseModel):
    approve: bool


class OAuthConsentRedirect(BaseModel):
    """Where the browser goes next: the client's redirect URI with code or error."""

    redirect_url: str


class OAuthUserScope(BaseModel):
    """Active scope membership returned in OIDC UserInfo."""

    scope_id: UUID
    scope_name: str
    role: str


class OAuthUserInfo(BaseModel):
    """OIDC-compatible identity claims for the authenticated user."""

    sub: str
    name: str | None = None
    email: str | None = None
    orcid_id: str | None = None
    institution: str | None = None
    role: str
    scopes: list[OAuthUserScope]


_GONE = HTTPException(
    status_code=status.HTTP_404_NOT_FOUND,
    detail="Authorization request not found or expired; start again in your client",
)


@router.get(
    "/authorizations/{request_id}",
    response_model=OAuthAuthorizationRequest,
    dependencies=[Depends(reject_personal_access_token)],
)
def get_oauth_authorization(
    request_id: UUID,
    db: Session = Depends(get_db),
    _user: UserNew = Depends(get_current_active_user),
) -> OAuthAuthorizationRequest:
    """OAuth consent: the client and access an OAuth client asks for."""
    found = oauth.pending_request(db, request_id)
    if found is None:
        raise _GONE
    return OAuthAuthorizationRequest(**found)


@router.post(
    "/authorizations/{request_id}",
    response_model=OAuthConsentRedirect,
    dependencies=[Depends(reject_personal_access_token)],
)
def decide_oauth_authorization(
    request_id: UUID,
    body: OAuthConsent,
    db: Session = Depends(get_db),
    user: UserNew = Depends(get_current_active_user),
) -> OAuthConsentRedirect:
    """OAuth consent: approve or deny an OAuth client's access to your account."""
    url = oauth.consent(db, request_id, user.id, body.approve)
    if url is None:
        raise _GONE
    return OAuthConsentRedirect(redirect_url=url)


@router.get("/userinfo", response_model=OAuthUserInfo)
def get_oauth_userinfo(
    request: Request,
    db: Session = Depends(get_db),
    user: UserNew = Depends(get_current_active_user),
) -> OAuthUserInfo:
    """OIDC UserInfo endpoint returning identity and active scope memberships."""
    token_scopes: list[str] | None = getattr(request.state, "token_scopes", None)
    if token_scopes is not None and not ({"openid", "read"} & set(token_scopes)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token lacks required 'openid' or 'read' scope",
        )
    include_email = token_scopes is None or bool({"email", "read"} & set(token_scopes))
    include_profile = token_scopes is None or bool(
        {"profile", "openid", "read"} & set(token_scopes)
    )
    rows = db.execute(
        select(ScopeMembership.scope_id, Scope.name, ScopeMembership.role)
        .join(Scope, Scope.id == ScopeMembership.scope_id)
        .where(
            ScopeMembership.user_id == user.id,
            ScopeMembership.is_active == True,  # noqa: E712
            ScopeMembership.accepted_at.isnot(None),
            Scope.is_active == True,  # noqa: E712
        )
        .order_by(Scope.name)
    ).all()
    return OAuthUserInfo(
        sub=str(user.id),
        name=user.name if include_profile else None,
        email=user.email if include_email else None,
        orcid_id=user.orcid_id if include_profile else None,
        institution=user.institution if include_profile else None,
        role=user.role.value if hasattr(user.role, "value") else str(user.role),
        scopes=[
            OAuthUserScope(scope_id=sid, scope_name=sname, role=role)
            for sid, sname, role in rows
        ],
    )
