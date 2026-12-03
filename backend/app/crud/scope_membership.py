"""
CRUD operations for scope memberships (multi-tenant user-scope relationships).

This module provides database operations for managing scope memberships,
including invitations, role management, and member queries with user details.

Created: 2025-10-13
Author: Claude Code (Automated Implementation)
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import ScopeRole
from app.core.logging import get_logger
from app.crud.base import CRUDBase
from app.crud.user import user_crud
from app.models import (
    AuditLogNew,
    NotificationNew,
    NotificationType,
    Scope,
    ScopeMembership,
    UserNew,
)
from app.schemas.scope_membership import (
    ScopeMemberListResponse,
    ScopeMembershipCreate,
    ScopeMembershipResponse,
    ScopeMembershipUpdate,
)

# Default invitation validity period
INVITATION_VALIDITY_DAYS = 7

logger = get_logger(__name__)


def is_invitation_expired(expires_at: datetime | None, now: datetime) -> bool:
    """Return True if an invitation's expiry lies before `now`.

    Naive timestamps (SQLite returns them without tzinfo) are treated as UTC.
    """
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at < now


class ScopeMembershipCRUD(
    CRUDBase[ScopeMembership, ScopeMembershipCreate, ScopeMembershipUpdate]
):
    """
    CRUD operations for scope memberships.

    Extends CRUDBase with specialized methods for invitation workflow,
    role management, and member queries with user details.
    """

    def _resolve_target_user(
        self, db: Session, *, scope_id: UUID, obj_in: ScopeMembershipCreate
    ) -> tuple[UserNew, bool, str | None]:
        """Resolve an existing user by id/ORCID/email, or provision one if requested."""
        if obj_in.user_id is not None:
            user = (
                db.execute(select(UserNew).where(UserNew.id == obj_in.user_id))
                .scalars()
                .first()
            )
            if not user:
                logger.warning(
                    "Invitation creation failed: user not found",
                    user_id=str(obj_in.user_id),
                    scope_id=str(scope_id),
                )
                raise ValueError("User not found")
            return user, False, None

        user = None
        if obj_in.orcid_id:
            user = user_crud.get_by_orcid(db, orcid_id=obj_in.orcid_id)
        if user is None and obj_in.email:
            user = user_crud.get_by_email_case_insensitive(db, email=str(obj_in.email))
        if user is not None:
            if obj_in.orcid_id and not user.orcid_id:
                user.orcid_id = obj_in.orcid_id.strip()
            if obj_in.institution and not user.institution:
                user.institution = obj_in.institution.strip()
            return user, False, None

        if not obj_in.provision_user or not obj_in.email:
            raise ValueError(
                "No matching user found; pass provision_user=true with an email to create one"
            )
        fallback_name = obj_in.name or str(obj_in.email).split("@", 1)[0]
        created, setup_token = user_crud.create_provisioned_user(
            db,
            email=str(obj_in.email),
            name=fallback_name,
            orcid_id=obj_in.orcid_id,
            institution=obj_in.institution,
        )
        return created, True, setup_token

    def create_invitation_with_provisioning(
        self,
        db: Session,
        *,
        scope_id: UUID,
        invited_by_id: UUID,
        obj_in: ScopeMembershipCreate,
        direct: bool = False,
    ) -> tuple[ScopeMembership, UserNew, bool, str | None]:
        """Create a scope invitation/membership, optionally provisioning the user."""
        effective_direct = direct or bool(obj_in.auto_accept)
        user, user_created, setup_token = self._resolve_target_user(
            db, scope_id=scope_id, obj_in=obj_in
        )
        existing = (
            db.execute(
                select(ScopeMembership).where(
                    ScopeMembership.scope_id == scope_id,
                    ScopeMembership.user_id == user.id,
                )
            )
            .scalars()
            .first()
        )
        pending = existing is not None and existing.accepted_at is None
        expired = pending and is_invitation_expired(
            existing.expires_at if existing else None, datetime.now(UTC)
        )
        if (
            existing
            and existing.is_active
            and not (expired or (effective_direct and pending))
        ):
            logger.warning(
                "Invitation creation failed: user already a member",
                user_id=str(user.id),
                scope_id=str(scope_id),
                existing_membership_id=str(existing.id),
            )
            raise ValueError(
                "User already has a pending invitation to this scope"
                if pending
                else "User is already a member of this scope"
            )

        now = datetime.now(UTC)
        expires_at = now + timedelta(days=INVITATION_VALIDITY_DAYS)
        membership = existing or ScopeMembership(scope_id=scope_id, user_id=user.id)
        membership.role = obj_in.role.value
        membership.invited_by = invited_by_id
        membership.invited_at = now
        membership.accepted_at = now if effective_direct else None
        membership.expires_at = None if effective_direct else expires_at
        membership.is_active = True
        membership.team_id = obj_in.team_id
        membership.notes = obj_in.notes

        db.add(membership)
        if effective_direct:
            db.flush()
            scope = db.get(Scope, scope_id)
            db.add(
                AuditLogNew(
                    entity_type="scope_memberships",
                    entity_id=membership.id,
                    scope_id=scope_id,
                    operation="DIRECT_ADD",
                    changes={"user_id": str(user.id), "role": obj_in.role.value},
                    user_id=invited_by_id,
                )
            )
            db.add(
                NotificationNew(
                    user_id=user.id,
                    type=NotificationType.SCOPE_MEMBERSHIP_ADDED,
                    title="Added to a scope",
                    message=f"You were added to {scope.display_name if scope else scope_id}"
                    f" as {obj_in.role.value}",
                    link=f"/scopes/{scope_id}",
                )
            )
        db.commit()
        db.refresh(membership)
        db.refresh(user)
        logger.info(
            "Scope membership invitation created",
            membership_id=str(membership.id),
            scope_id=str(scope_id),
            user_id=str(user.id),
            email=user.email,
            role=obj_in.role.value,
            invited_by=str(invited_by_id),
            direct=effective_direct,
            user_created=user_created,
        )
        return membership, user, user_created, setup_token

    def create_invitation(
        self,
        db: Session,
        *,
        scope_id: UUID,
        invited_by_id: UUID,
        obj_in: ScopeMembershipCreate,
        direct: bool = False,
    ) -> ScopeMembership:
        """Create a new scope membership invitation (backward-compatible return)."""
        membership, _, _, _ = self.create_invitation_with_provisioning(
            db,
            scope_id=scope_id,
            invited_by_id=invited_by_id,
            obj_in=obj_in,
            direct=direct,
        )
        return membership

    def accept_invitation(
        self,
        db: Session,
        *,
        membership_id: UUID,
        user_id: UUID,
    ) -> ScopeMembership:
        """
        Accept a pending scope membership invitation.

        Args:
            db: Database session
            membership_id: Membership UUID
            user_id: UUID of user accepting invitation

        Returns:
            Updated ScopeMembership object

        Raises:
            ValueError: If membership not found or not pending
            ValueError: If user_id doesn't match membership
        """
        # Query with SELECT FOR SHARE (TOCTOU prevention)
        membership = (
            db.execute(
                select(ScopeMembership)
                .where(ScopeMembership.id == membership_id)
                .with_for_update(read=True)
            )
            .scalars()
            .first()
        )

        if not membership:
            logger.warning(
                "Accept invitation failed: membership not found",
                membership_id=str(membership_id),
                user_id=str(user_id),
            )
            raise ValueError("Invitation not found")

        if membership.user_id != user_id:
            logger.warning(
                "Accept invitation failed: user mismatch",
                membership_id=str(membership_id),
                expected_user_id=str(membership.user_id),
                actual_user_id=str(user_id),
            )
            raise ValueError("Invitation is not for this user")

        if membership.accepted_at is not None:
            logger.warning(
                "Accept invitation failed: already accepted",
                membership_id=str(membership_id),
                accepted_at=membership.accepted_at.isoformat(),
            )
            raise ValueError("Invitation already accepted")

        if is_invitation_expired(membership.expires_at, datetime.now(UTC)):
            logger.warning(
                "Accept invitation failed: expired",
                membership_id=str(membership_id),
                expires_at=str(membership.expires_at),
            )
            raise ValueError("Invitation has expired")

        # Accept invitation
        membership.accepted_at = datetime.now(UTC)
        db.commit()
        db.refresh(membership)

        logger.info(
            "Scope membership invitation accepted",
            membership_id=str(membership_id),
            user_id=str(user_id),
            scope_id=str(membership.scope_id),
            role=membership.role,
        )

        return membership

    def create_owner_membership(
        self, db: Session, *, scope_id: UUID, owner_id: UUID
    ) -> ScopeMembership:
        """
        Make a scope's creator its active admin (no invitation to accept).

        Invitations are always pending (accepted_at NULL grants no access), so
        the creator's own membership must be accepted immediately.
        """
        membership = self.create_invitation(
            db,
            scope_id=scope_id,
            invited_by_id=owner_id,
            obj_in=ScopeMembershipCreate(
                user_id=owner_id,
                email=None,
                team_id=None,
                role=ScopeRole.ADMIN,
                notes="Creator and initial scope administrator",
            ),
        )
        return self.accept_invitation(db, membership_id=membership.id, user_id=owner_id)

    def list_members(
        self,
        db: Session,
        *,
        scope_id: UUID,
        include_pending: bool = False,
    ) -> ScopeMemberListResponse:
        """
        List all members of a scope with user details.

        Performs JOIN with users table to include user information.
        Computes statistics (active count, pending count, role counts).

        Args:
            db: Database session
            scope_id: Scope UUID
            include_pending: Whether to include pending invitations

        Returns:
            ScopeMemberListResponse with members and statistics
        """
        # Base query with JOIN to users
        stmt = (
            select(
                ScopeMembership,
                UserNew.name,
                UserNew.email,
                UserNew.orcid_id,
                UserNew.is_agent,
            )
            .join(UserNew, ScopeMembership.user_id == UserNew.id)
            .where(ScopeMembership.scope_id == scope_id, ScopeMembership.is_active)
        )

        # Removed (inactive) memberships grant nothing and are never listed
        # Filter by acceptance status
        if not include_pending:
            stmt = stmt.where(ScopeMembership.accepted_at.isnot(None))

        # Execute query
        results = db.execute(stmt).all()

        # Build response objects
        members = []
        for membership, user_name, user_email, orcid_id, is_agent in results:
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
                user_username=user_name,
                user_email=user_email,
                user_full_name=user_name,
                user_orcid=orcid_id,
                user_is_agent=is_agent,
            )
            members.append(member_response)

        # Compute statistics
        total = len(members)
        active_count = sum(1 for m in members if m.is_active and not m.is_pending)
        pending_count = sum(1 for m in members if m.is_pending)

        # Count by role
        role_counts: dict[str, int] = {}
        for role in ScopeRole:
            role_counts[role.value] = sum(
                1
                for m in members
                if m.role == role and m.is_active and not m.is_pending
            )

        logger.debug(
            "Listed scope members",
            scope_id=str(scope_id),
            total=total,
            active_count=active_count,
            pending_count=pending_count,
            role_counts=role_counts,
        )

        return ScopeMemberListResponse(
            scope_id=scope_id,
            total=total,
            members=members,
            active_count=active_count,
            pending_count=pending_count,
            role_counts=role_counts,
        )

    def update_role(
        self,
        db: Session,
        *,
        membership_id: UUID,
        new_role: ScopeRole,
        updated_by_id: UUID,
    ) -> ScopeMembership:
        """
        Update a member's role in a scope.

        Args:
            db: Database session
            membership_id: Membership UUID
            new_role: New ScopeRole
            updated_by_id: UUID of user making the change

        Returns:
            Updated ScopeMembership object

        Raises:
            ValueError: If membership not found
        """
        # Query with SELECT FOR SHARE (TOCTOU prevention)
        membership = (
            db.execute(
                select(ScopeMembership)
                .where(ScopeMembership.id == membership_id)
                .with_for_update(read=True)
            )
            .scalars()
            .first()
        )

        if not membership:
            logger.warning(
                "Update role failed: membership not found",
                membership_id=str(membership_id),
            )
            raise ValueError("Membership not found")

        old_role = membership.role
        membership.role = new_role.value
        db.commit()
        db.refresh(membership)

        logger.info(
            "Scope membership role updated",
            membership_id=str(membership_id),
            user_id=str(membership.user_id),
            scope_id=str(membership.scope_id),
            old_role=old_role,
            new_role=new_role.value,
            updated_by=str(updated_by_id),
        )

        return membership

    def remove_member(
        self,
        db: Session,
        *,
        membership_id: UUID,
        removed_by_id: UUID,
    ) -> ScopeMembership:
        """
        Remove a member from a scope (soft delete - sets is_active=False).

        Args:
            db: Database session
            membership_id: Membership UUID
            removed_by_id: UUID of user removing the member

        Returns:
            Deactivated ScopeMembership object

        Raises:
            ValueError: If membership not found
        """
        # Query with SELECT FOR SHARE (TOCTOU prevention)
        membership = (
            db.execute(
                select(ScopeMembership)
                .where(ScopeMembership.id == membership_id)
                .with_for_update(read=True)
            )
            .scalars()
            .first()
        )

        if not membership:
            logger.warning(
                "Remove member failed: membership not found",
                membership_id=str(membership_id),
            )
            raise ValueError("Membership not found")

        membership.is_active = False
        db.commit()
        db.refresh(membership)

        logger.info(
            "Scope membership removed",
            membership_id=str(membership_id),
            user_id=str(membership.user_id),
            scope_id=str(membership.scope_id),
            role=membership.role,
            removed_by=str(removed_by_id),
        )

        return membership

    def get_user_scopes(
        self,
        db: Session,
        *,
        user_id: UUID,
        role_filter: ScopeRole | None = None,
    ) -> list[tuple[Scope, ScopeMembership]]:
        """
        Get all scopes a user is a member of, with membership details.

        Args:
            db: Database session
            user_id: User UUID
            role_filter: Optional role filter (e.g., only scopes where user is admin)

        Returns:
            List of (Scope, ScopeMembership) tuples
        """
        stmt = (
            select(Scope, ScopeMembership)
            .join(ScopeMembership, Scope.id == ScopeMembership.scope_id)
            .where(
                ScopeMembership.user_id == user_id,
                ScopeMembership.is_active == True,  # noqa: E712
                ScopeMembership.accepted_at.isnot(None),
            )
        )

        if role_filter:
            stmt = stmt.where(ScopeMembership.role == role_filter.value)

        results = db.execute(stmt).all()

        logger.debug(
            "Retrieved user scopes",
            user_id=str(user_id),
            role_filter=role_filter.value if role_filter else None,
            count=len(results),
        )

        # Convert Row objects to tuples
        return [(row[0], row[1]) for row in results]

    def get_user_role_in_scope(
        self,
        db: Session,
        *,
        user_id: UUID,
        scope_id: UUID,
    ) -> ScopeRole | None:
        """
        Get a user's role in a specific scope.

        Args:
            db: Database session
            user_id: User UUID
            scope_id: Scope UUID

        Returns:
            ScopeRole if user is an active member, None otherwise
        """
        membership = (
            db.execute(
                select(ScopeMembership).where(
                    ScopeMembership.user_id == user_id,
                    ScopeMembership.scope_id == scope_id,
                    ScopeMembership.is_active == True,  # noqa: E712
                    ScopeMembership.accepted_at.isnot(None),
                )
            )
            .scalars()
            .first()
        )

        if membership:
            return ScopeRole(membership.role)
        return None


# Create singleton instance
scope_membership_crud = ScopeMembershipCRUD(ScopeMembership)
