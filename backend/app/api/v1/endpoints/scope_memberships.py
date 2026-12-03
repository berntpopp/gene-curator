"""
Scope membership management API endpoints (RLS-based multi-tenant architecture).

This module provides endpoints for managing scope memberships, including invitations,
role updates, and member removal. All operations use RLS for secure access control.

Key Features:
- Invitation workflow (invite, accept, pending status)
- Role-based access control (admin can manage, members can view)
- Member listing with user details (JOIN query)
- Soft delete support (deactivation instead of hard delete)
- User search for invitations (scope admin only)

Created: 2025-10-13
Author: Claude Code (Automated Implementation)
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.capabilities import MANAGE_MEMBERS, VIEW, audit
from app.core.config import settings
from app.core.database import get_db
from app.core.deps import (
    get_current_active_user,
    require_capability,
    require_signed_in_approver,
)
from app.core.enums import ScopeRole
from app.core.logging import get_logger
from app.core.search_text import MAX_SEARCH, NO_NUL, escape_like
from app.crud.scope_membership import scope_membership_crud
from app.models import Scope, ScopeMembership, User, UserNew
from app.schemas.auth import UserResponse
from app.schemas.scope_membership import (
    ScopeMemberListResponse,
    ScopeMembershipCreate,
    ScopeMembershipResponse,
    ScopeMembershipUpdate,
)

logger = get_logger(__name__)

router = APIRouter()


def _is_active_admin(membership: ScopeMembership) -> bool:
    return (
        membership.role == ScopeRole.ADMIN.value
        and membership.is_active
        and membership.accepted_at is not None
    )


def _other_active_admins(db: Session, scope_id: UUID, membership_id: UUID) -> int:
    count = db.execute(
        select(func.count(ScopeMembership.id)).where(
            ScopeMembership.scope_id == scope_id,
            ScopeMembership.id != membership_id,
            ScopeMembership.role == ScopeRole.ADMIN.value,
            ScopeMembership.is_active == True,  # noqa: E712
            ScopeMembership.accepted_at.isnot(None),
        )
    ).scalar()
    return count or 0


def _new_member_response(
    membership: ScopeMembership,
    *,
    user: UserNew | None = None,
    user_created: bool = False,
    setup_token: str | None = None,
) -> ScopeMembershipResponse:
    setup_url = (
        f"{settings.GENE_CURATOR_FRONTEND_URL.rstrip('/')}/setup-password?token={setup_token}"
        if setup_token
        else None
    )
    return ScopeMembershipResponse(
        id=membership.id,
        scope_id=membership.scope_id,
        user_id=membership.user_id,
        role=ScopeRole(membership.role),
        invited_by=membership.invited_by,
        invited_at=membership.invited_at,
        accepted_at=membership.accepted_at,
        is_active=membership.is_active,
        is_pending=membership.accepted_at is None,
        team_id=membership.team_id,
        notes=membership.notes,
        user_username=user.name if user else None,
        user_email=user.email if user else None,
        user_full_name=user.name if user else None,
        user_orcid=user.orcid_id if user else None,
        user_is_agent=user.is_agent if user else False,
        user_created=user_created,
        setup_url=setup_url,
    )


@router.get("/{scope_id}/users/search", response_model=list[UserResponse])
def search_users_for_invitation(
    *,
    db: Session = Depends(get_db),
    scope_id: UUID,
    q: str = Query(
        ...,
        min_length=1,
        max_length=MAX_SEARCH,
        pattern=NO_NUL,
        description="Search query (name, email, or institution)",
    ),
    limit: int = Query(10, ge=1, le=50, description="Maximum number of results"),
    scope: Scope = Depends(require_capability(MANAGE_MEMBERS, active_only=False)),
) -> list[UserNew]:
    """
    Search users for invitation to a scope (scope admin only).

    Returns users who are NOT already members of this scope.
    Searches by name, email, or institution.

    Args:
        db: Database session
        scope_id: Scope UUID
        q: Search query string
        limit: Maximum results to return
        scope: Scope object (dependency ensures admin access)

    Returns:
        List of matching users (excluding existing members)
    """
    # Get existing member user IDs for this scope
    existing_member_ids = (
        db.execute(
            select(ScopeMembership.user_id).where(
                ScopeMembership.scope_id == scope_id,
                ScopeMembership.is_active == True,  # noqa: E712
            )
        )
        .scalars()
        .all()
    )

    # Search users excluding existing members
    term = f"%{escape_like(q)}%"
    search_filter = or_(
        UserNew.name.ilike(term, escape="\\"),
        UserNew.email.ilike(term, escape="\\"),
        UserNew.institution.ilike(term, escape="\\"),
    )

    stmt = (
        select(UserNew).where(search_filter).where(UserNew.is_active == True)  # noqa: E712
    )

    # Exclude existing members
    if existing_member_ids:
        stmt = stmt.where(UserNew.id.notin_(existing_member_ids))

    stmt = stmt.limit(limit)

    users = db.execute(stmt).scalars().all()

    logger.debug(
        "User search for scope invitation",
        scope_id=str(scope_id),
        query=q,
        results_count=len(users),
        excluded_member_count=len(existing_member_ids),
    )

    return list(users)


@router.post(
    "/{scope_id}/invitations",
    response_model=ScopeMembershipResponse,
    status_code=status.HTTP_201_CREATED,
)
def invite_member(
    *,
    db: Session = Depends(get_db),
    scope_id: UUID,
    invitation_in: ScopeMembershipCreate,
    request: Request,
    scope: Scope = Depends(require_capability(MANAGE_MEMBERS, active_only=False)),
    current_user: User = Depends(get_current_active_user),
) -> ScopeMembershipResponse:
    """
    Invite a member to a scope (scope admin only).

    Creates a pending invitation for an existing user (user_id; email invitations
    are not supported yet). The response has is_pending=true and accepted_at=null:
    the invitee gets no scope access until they accept it themselves with
    accept_invitation (POST /scopes/{scope_id}/invitations/{membership_id}/accept),
    using the returned id as membership_id. The invitee sees it in
    get_my_pending_invitations (GET /me/invitations) and may decline it instead.
    To give a user access at once without their consent step, a platform or scope
    admin uses add_member (POST /scopes/{scope_id}/members) instead.

    Args:
        db: Database session
        scope_id: Scope UUID
        invitation_in: Invitation data (user_id or email, role, notes)
        scope: Scope object (dependency ensures admin access)
        current_user: Current user (inviter)

    Returns:
        Created ScopeMembershipResponse

    Raises:
        HTTPException 400: User not found or already a member
    """
    # a token adding a reviewer it controls would lift the approval gate (#560)
    require_signed_in_approver(request, scope, "Member changes")
    try:
        (
            membership,
            target_user,
            user_created,
            setup_token,
        ) = scope_membership_crud.create_invitation_with_provisioning(
            db,
            scope_id=scope_id,
            invited_by_id=current_user.id,
            obj_in=invitation_in,
        )

        logger.info(
            "Scope membership invitation created",
            scope_id=str(scope_id),
            scope_name=scope.name,
            invited_user_id=str(target_user.id),
            invited_email=target_user.email,
            role=invitation_in.role.value,
            invited_by=str(current_user.id),
            invited_by_username=current_user.name,
            user_created=user_created,
        )

        return _new_member_response(
            membership,
            user=target_user,
            user_created=user_created,
            setup_token=setup_token,
        )

    except ValueError as e:
        logger.warning(
            "Scope membership invitation failed",
            scope_id=str(scope_id),
            error=str(e),
            invited_by=str(current_user.id),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e


@router.post(
    "/{scope_id}/members",
    response_model=ScopeMembershipResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_member(
    *,
    db: Session = Depends(get_db),
    scope_id: UUID,
    member_in: ScopeMembershipCreate,
    request: Request,
    scope: Scope = Depends(require_capability(MANAGE_MEMBERS, active_only=False)),
    current_user: User = Depends(get_current_active_user),
) -> ScopeMembershipResponse:
    """
    Add an existing user to a scope as an accepted member in one step (platform or
    scope admin only; scope admin is the highest role, so any role may be given).

    Unlike invite_member, there is no invitation to accept: the response has
    is_pending=false, the role takes effect immediately, the add is written to the
    audit log and the user gets a notification. You cannot add yourself. Use
    invite_member when the user should consent first.
    """
    require_signed_in_approver(request, scope, "Member changes")
    if member_in.user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot add yourself to a scope",
        )
    try:
        (
            membership,
            target_user,
            user_created,
            setup_token,
        ) = scope_membership_crud.create_invitation_with_provisioning(
            db,
            scope_id=scope_id,
            invited_by_id=current_user.id,
            obj_in=member_in,
            direct=True,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)
        ) from e
    logger.info(
        "Scope member added directly",
        scope_id=str(scope_id),
        user_id=str(target_user.id),
        role=member_in.role.value,
        added_by=str(current_user.id),
        user_created=user_created,
    )
    return _new_member_response(
        membership,
        user=target_user,
        user_created=user_created,
        setup_token=setup_token,
    )


@router.post(
    "/{scope_id}/invitations/{membership_id}/accept",
    response_model=ScopeMembershipResponse,
)
def accept_invitation(
    *,
    db: Session = Depends(get_db),
    scope_id: UUID,
    membership_id: UUID,
    current_user: User = Depends(get_current_active_user),
) -> ScopeMembershipResponse:
    """
    Accept a scope membership invitation.

    The current user must be the invited user. This endpoint is for accepting
    pending invitations (when accepted_at is NULL).

    Args:
        db: Database session
        scope_id: Scope UUID
        membership_id: Membership UUID
        current_user: Current user (must be invited user)

    Returns:
        Updated ScopeMembershipResponse

    Raises:
        HTTPException 404: No such invitation in this scope
        HTTPException 400: User mismatch, already accepted or expired
    """
    invite = db.get(ScopeMembership, membership_id)
    if invite is None or invite.scope_id != scope_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found"
        )
    try:
        membership = scope_membership_crud.accept_invitation(
            db,
            membership_id=membership_id,
            user_id=current_user.id,
        )

        logger.info(
            "Scope membership invitation accepted",
            scope_id=str(scope_id),
            membership_id=str(membership_id),
            user_id=str(current_user.id),
            user_username=current_user.name,
            role=membership.role,
        )

        # Build response
        member_response = ScopeMembershipResponse(
            id=membership.id,
            scope_id=membership.scope_id,
            user_id=membership.user_id,
            role=ScopeRole(membership.role),
            invited_by=membership.invited_by,
            invited_at=membership.invited_at,
            accepted_at=membership.accepted_at,
            is_active=membership.is_active,
            is_pending=False,
            team_id=membership.team_id,
            notes=membership.notes,
            user_username=current_user.name,
            user_email=current_user.email,
            user_full_name=current_user.name,
            user_orcid=current_user.orcid_id,
        )

        return member_response

    except ValueError as e:
        logger.warning(
            "Accept invitation failed",
            scope_id=str(scope_id),
            membership_id=str(membership_id),
            user_id=str(current_user.id),
            error=str(e),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e


@router.get("/{scope_id}/members", response_model=ScopeMemberListResponse)
def list_members(
    *,
    db: Session = Depends(get_db),
    scope_id: UUID,
    include_pending: bool = False,
    scope: Scope = Depends(require_capability(VIEW, active_only=False)),
) -> ScopeMemberListResponse:
    """
    List all members of a scope with statistics.

    Any scope member can view the member list. Returns member details including
    user information, roles, and membership statistics.

    Args:
        db: Database session
        scope_id: Scope UUID
        include_pending: Include pending invitations
        scope: Scope object (dependency ensures member access)

    Returns:
        ScopeMemberListResponse with members and statistics
    """
    member_list = scope_membership_crud.list_members(
        db,
        scope_id=scope_id,
        include_pending=include_pending,
    )

    logger.debug(
        "Listed scope members",
        scope_id=str(scope_id),
        total_members=member_list.total,
        active_members=member_list.active_count,
        pending_invitations=member_list.pending_count,
    )

    return member_list


@router.patch("/{scope_id}/members/{user_id}", response_model=ScopeMembershipResponse)
def update_member_role(
    *,
    db: Session = Depends(get_db),
    scope_id: UUID,
    user_id: UUID,
    update_data: ScopeMembershipUpdate,
    request: Request,
    scope: Scope = Depends(require_capability(MANAGE_MEMBERS, active_only=False)),
    current_user: User = Depends(get_current_active_user),
) -> ScopeMembershipResponse:
    """
    Update a member's role in a scope (scope admin only).

    Scope admins can update member roles, active status, and notes.
    Cannot update invitation fields (invited_by, invited_at, accepted_at).

    Args:
        db: Database session
        scope_id: Scope UUID
        user_id: User UUID to update
        update_data: Update data (role, is_active, notes)
        scope: Scope object (dependency ensures admin access)
        current_user: Current user (updater)

    Returns:
        Updated ScopeMembershipResponse

    Raises:
        HTTPException 404: Membership not found
        HTTPException 400: Invalid update (e.g., last admin)
    """
    # Get membership by scope_id and user_id
    membership = db.execute(
        select(ScopeMembership).where(
            ScopeMembership.scope_id == scope_id,
            ScopeMembership.user_id == user_id,
        )
    ).scalar_one_or_none()

    if not membership:
        logger.warning(
            "Update member failed: membership not found",
            scope_id=str(scope_id),
            user_id=str(user_id),
            updated_by=str(current_user.id),
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Membership not found",
        )

    # a token neither grants review rights nor takes them from the human reviewers
    if update_data.role not in (None, membership.role) or update_data.is_active not in (
        None,
        membership.is_active,
    ):
        require_signed_in_approver(request, scope, "Member changes")

    # Never leave a scope without an active admin
    demotes = update_data.role is not None and update_data.role != ScopeRole.ADMIN
    deactivates = update_data.is_active is False
    if (
        _is_active_admin(membership)
        and (demotes or deactivates)
        and _other_active_admins(db, scope_id, membership.id) == 0
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot demote or deactivate the last admin of a scope",
        )

    # Update role if provided
    if update_data.role:
        audit(  # before update_role(), whose commit writes it with the change
            db,
            current_user,
            MANAGE_MEMBERS,
            scope_id,
            ("scope_memberships", membership.id),
            {
                "user_id": user_id,
                "old_role": membership.role,
                "new_role": update_data.role,
            },
        )
        membership = scope_membership_crud.update_role(
            db,
            membership_id=membership.id,
            new_role=update_data.role,
            updated_by_id=current_user.id,
        )

    # Update is_active if provided
    if update_data.is_active is not None:
        membership.is_active = update_data.is_active
        db.commit()
        db.refresh(membership)

    # Update notes if provided
    if update_data.notes is not None:
        membership.notes = update_data.notes
        db.commit()
        db.refresh(membership)

    logger.info(
        "Scope membership updated",
        scope_id=str(scope_id),
        membership_id=str(membership.id),
        user_id=str(user_id),
        new_role=update_data.role.value if update_data.role else None,
        updated_by=str(current_user.id),
        updated_by_username=current_user.name,
    )

    # Build response
    member_response = ScopeMembershipResponse(
        id=membership.id,
        scope_id=membership.scope_id,
        user_id=membership.user_id,
        role=ScopeRole(membership.role),
        invited_by=membership.invited_by,
        invited_at=membership.invited_at,
        accepted_at=membership.accepted_at,
        is_active=membership.is_active,
        is_pending=membership.accepted_at is None,
        team_id=membership.team_id,
        notes=membership.notes,
        user_username=None,  # Could join with UserNew here if needed
        user_email=None,
        user_full_name=None,
        user_orcid=None,
    )

    return member_response


@router.delete("/{scope_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    *,
    db: Session = Depends(get_db),
    scope_id: UUID,
    user_id: UUID,
    request: Request,
    scope: Scope = Depends(require_capability(MANAGE_MEMBERS, active_only=False)),
    current_user: User = Depends(get_current_active_user),
) -> None:
    """
    Remove a member from a scope (scope admin only).

    Performs soft delete by setting is_active=False. The membership record is retained
    for audit purposes. Scope admins cannot remove themselves if they are the last admin.

    Args:
        db: Database session
        scope_id: Scope UUID
        user_id: User UUID to remove
        scope: Scope object (dependency ensures admin access)
        current_user: Current user (remover)

    Raises:
        HTTPException 404: Membership not found
        HTTPException 400: Cannot remove last admin
    """
    # Get membership
    membership = db.execute(
        select(ScopeMembership).where(
            ScopeMembership.scope_id == scope_id,
            ScopeMembership.user_id == user_id,
        )
    ).scalar_one_or_none()

    if not membership:
        logger.warning(
            "Remove member failed: membership not found",
            scope_id=str(scope_id),
            user_id=str(user_id),
            removed_by=str(current_user.id),
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Membership not found",
        )

    require_signed_in_approver(request, scope, "Member changes")

    # Prevent removing last admin
    if (
        _is_active_admin(membership)
        and _other_active_admins(db, scope_id, membership.id) == 0
    ):
        logger.warning(
            "Remove member failed: cannot remove last admin",
            scope_id=str(scope_id),
            user_id=str(user_id),
            removed_by=str(current_user.id),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove the last admin from a scope",
        )

    audit(  # before remove_member(), whose commit writes it with the change
        db,
        current_user,
        MANAGE_MEMBERS,
        scope_id,
        ("scope_memberships", membership.id),
        {"user_id": user_id, "removed": True},
    )
    # Remove member (soft delete)
    scope_membership_crud.remove_member(
        db,
        membership_id=membership.id,
        removed_by_id=current_user.id,
    )

    logger.info(
        "Scope member removed",
        scope_id=str(scope_id),
        membership_id=str(membership.id),
        user_id=str(user_id),
        removed_by=str(current_user.id),
        removed_by_username=current_user.name,
    )
