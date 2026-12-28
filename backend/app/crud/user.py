"""
User CRUD operations.
"""

import secrets
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.search_text import escape_like
from app.core.security import (
    get_password_hash,
    hash_personal_access_token,
    verify_password,
)
from app.crud.base import CRUDBase
from app.models import (
    AuditLogNew,
    ScopeMembership,
    UserNew as User,
    UserRoleNew as UserRole,
)
from app.schemas.auth import UserCreate, UserUpdate

# A unique tie-break (id) keeps offset paging stable
NAME_ORDER = (func.lower(User.name), User.email, User.id)

logger = get_logger(__name__)


class CRUDUser(CRUDBase[User, UserCreate, UserUpdate]):
    """CRUD operations for User model."""

    def get_by_email(self, db: Session, *, email: str) -> User | None:
        """Get user by email address."""
        stmt = select(User).where(User.email == email)
        return db.execute(stmt).scalars().first()

    def get_by_email_case_insensitive(self, db: Session, *, email: str) -> User | None:
        """Get user by lowercase-normalized email address."""
        stmt = select(User).where(func.lower(User.email) == email.strip().lower())
        return db.execute(stmt).scalars().first()

    def get_by_orcid(self, db: Session, *, orcid_id: str) -> User | None:
        """Get user by ORCID identifier."""
        stmt = select(User).where(User.orcid_id == orcid_id.strip())
        return db.execute(stmt).scalars().first()

    def create_provisioned_user(
        self,
        db: Session,
        *,
        email: str,
        name: str,
        orcid_id: str | None = None,
        institution: str | None = None,
        validity_days: int = 7,
    ) -> tuple[User, str]:
        """Create an active user with an unusable password and a 7-day setup token."""
        raw_token = secrets.token_urlsafe(32)
        db_obj = User(
            email=email.strip().lower(),
            hashed_password=get_password_hash(secrets.token_urlsafe(48)),
            name=name.strip(),
            role="user",
            institution=institution.strip() if institution else None,
            orcid_id=orcid_id.strip() if orcid_id else None,
            expertise_areas=[],
            is_active=True,
            is_agent=False,
            password_setup_token_hash=hash_personal_access_token(raw_token),
            password_setup_expires_at=datetime.now(UTC) + timedelta(days=validity_days),
        )
        db.add(db_obj)
        db.flush()
        return db_obj, raw_token

    def issue_password_setup_token(
        self, db: Session, *, user: User, issued_by_id: UUID, validity_days: int = 7
    ) -> tuple[str, datetime]:
        """Replace any earlier setup token of an existing account; returns token and expiry."""
        raw_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(days=validity_days)
        user.password_setup_token_hash = hash_personal_access_token(raw_token)
        user.password_setup_expires_at = expires_at
        db.add(
            AuditLogNew(
                entity_type="users",
                entity_id=user.id,
                operation="ISSUE_PASSWORD_SETUP_LINK",
                changes={"expires_at": expires_at.isoformat()},
                user_id=issued_by_id,
            )
        )
        db.commit()
        return raw_token, expires_at

    def redeem_password_setup_token(
        self, db: Session, *, token: str, new_password: str
    ) -> User | None:
        """Redeem a single-use password setup token; returns the user or None."""
        token_hash = hash_personal_access_token(token)
        user = (
            db.execute(select(User).where(User.password_setup_token_hash == token_hash))
            .scalars()
            .first()
        )
        if user is None or not user.is_active or user.is_agent:
            return None
        expires = user.password_setup_expires_at
        if expires is None:
            return None
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires < datetime.now(UTC):
            return None
        user.hashed_password = get_password_hash(new_password)
        user.password_setup_token_hash = None
        user.password_setup_expires_at = None
        db.commit()
        db.refresh(user)
        return user

    def create(self, db: Session, *, obj_in: UserCreate) -> User:
        """Create a new user with hashed password."""
        db_obj = User(
            email=obj_in.email,
            hashed_password=get_password_hash(obj_in.password),
            name=obj_in.name,
            role=obj_in.role,
            institution=obj_in.institution,
            orcid_id=obj_in.orcid_id,
            expertise_areas=obj_in.expertise_areas or [],
            is_active=obj_in.is_active,
            is_agent=obj_in.is_agent,
        )
        db.add(db_obj)
        db.commit()
        db.refresh(db_obj)
        return db_obj

    def update_user(
        self, db: Session, *, user_id: UUID | str, user_update: UserUpdate
    ) -> User | None:
        """Update user data."""
        db_obj = self.get(db, id=user_id)
        if not db_obj:
            return None

        update_data = user_update.model_dump(exclude_unset=True)

        # Handle password update separately
        if "password" in update_data:
            update_data["hashed_password"] = get_password_hash(
                update_data.pop("password")
            )

        for key, value in update_data.items():
            setattr(db_obj, key, value)

        db.commit()
        db.refresh(db_obj)
        return db_obj

    def update_password(
        self, db: Session, *, user_id: UUID | str, new_password: str
    ) -> bool:
        """Update user password."""
        db_obj = self.get(db, id=user_id)
        if not db_obj:
            return False

        db_obj.hashed_password = get_password_hash(new_password)
        # A setup link issued earlier must not outlive the new password
        db_obj.password_setup_token_hash = None
        db_obj.password_setup_expires_at = None
        db.commit()
        return True

    def authenticate(self, db: Session, *, email: str, password: str) -> User | None:
        """Authenticate user by email and password."""
        logger.debug("Attempting to authenticate user", email=email)

        user = self.get_by_email(db, email=email)
        if not user:
            logger.warning("User not found in database", email=email)
            return None
        if user.is_agent:  # #639: agent accounts sign in with a token, never a password
            logger.warning("Password sign-in refused for an agent account", email=email)
            return None

        logger.debug(
            "User found, verifying password",
            email=email,
            user_id=str(user.id),
            has_hashed_password=bool(user.hashed_password),
            hashed_password_length=len(user.hashed_password)
            if user.hashed_password
            else 0,
        )

        password_valid = verify_password(password, user.hashed_password)

        if not password_valid:
            logger.warning(
                "Password verification failed",
                email=email,
                user_id=str(user.id),
            )
            return None

        logger.info(
            "User authenticated successfully",
            email=email,
            user_id=str(user.id),
            role=user.role.value,
        )
        return user

    def is_active(self, user: User) -> bool:
        """Check if user is active."""
        return user.is_active

    def is_admin(self, user: User) -> bool:
        """Check if user has admin role."""
        return user.role == UserRole.ADMIN

    def has_role(self, user: User, role: UserRole) -> bool:
        """Check if user has specific role."""
        return user.role == role

    def has_any_role(self, user: User, roles: list[UserRole]) -> bool:
        """Check if user has any of the specified roles."""
        return user.role in roles

    def get_by_role(
        self, db: Session, *, role: UserRole, skip: int = 0, limit: int = 100
    ) -> Sequence[User]:
        """Get users by role."""
        stmt = (
            select(User)
            .where(User.role == role)
            .where(User.is_active)
            .offset(skip)
            .limit(limit)
        )
        return db.execute(stmt).scalars().all()

    def get_multi(
        self, db: Session, *, skip: int = 0, limit: int = 100
    ) -> Sequence[User]:
        """Users by name, so pages never repeat or skip a row between loads (B19)."""
        stmt = select(User).order_by(*NAME_ORDER).offset(skip).limit(limit)
        return db.execute(stmt).scalars().all()

    def search(
        self, db: Session, *, query: str, skip: int = 0, limit: int = 100
    ) -> Sequence[User]:
        """Search users by name or email."""
        stmt = select(User).order_by(*NAME_ORDER)

        if query:
            term = f"%{escape_like(query)}%"
            search_filter = or_(
                User.name.ilike(term, escape="\\"),
                User.email.ilike(term, escape="\\"),
                User.institution.ilike(term, escape="\\"),
            )
            stmt = stmt.where(search_filter)

        stmt = stmt.offset(skip).limit(limit)
        return db.execute(stmt).scalars().all()

    def get_statistics(self, db: Session) -> dict[str, Any]:
        """Get user statistics."""
        total_users = db.execute(select(func.count(User.id))).scalar() or 0
        active_users = (
            db.execute(select(func.count(User.id)).where(User.is_active)).scalar() or 0
        )

        role_counts: dict[str, int] = {}
        for role in UserRole:
            count = (
                db.execute(
                    select(func.count(User.id)).where(User.role == role)
                ).scalar()
                or 0
            )
            role_counts[role.value] = count

        return {
            "total_users": total_users,
            "active_users": active_users,
            "inactive_users": total_users - active_users,
            "role_distribution": role_counts,
        }

    def get_user_activity(self, db: Session, *, user_id: UUID | str) -> dict[str, Any]:
        """Get user activity summary."""
        user = self.get(db, id=user_id)
        if not user:
            return {}

        scope_count = (
            db.query(func.count(ScopeMembership.id))
            .filter(
                ScopeMembership.user_id == user.id,
                ScopeMembership.is_active == True,  # noqa: E712
            )
            .scalar()
        )

        return {
            "user_id": str(user.id),
            "name": user.name,
            "email": user.email,
            "role": user.role.value,
            "last_login": user.last_login,
            "scope_count": scope_count or 0,
            "expertise_areas": len(user.expertise_areas) if user.expertise_areas else 0,
            "is_active": user.is_active,
        }

    def get_users_by_scope(
        self, db: Session, *, scope_id: UUID, skip: int = 0, limit: int = 100
    ) -> Sequence[User]:
        """Get users assigned to a specific scope via scope_memberships."""
        # Use subquery to find user IDs with active membership in the scope
        user_ids_subquery = (
            db.query(ScopeMembership.user_id)
            .filter(
                ScopeMembership.scope_id == scope_id,
                ScopeMembership.is_active == True,  # noqa: E712 - SQLAlchemy requires ==
            )
            .subquery()
        )

        stmt = (
            select(User)
            .where(User.id.in_(select(user_ids_subquery)))
            .where(User.is_active == True)  # noqa: E712
            .offset(skip)
            .limit(limit)
        )
        return db.execute(stmt).scalars().all()

    def assign_to_scope(
        self, db: Session, *, user_id: UUID, scope_id: UUID, role: str = "viewer"
    ) -> User | None:
        """Assign user to scope via scope_memberships table."""
        user = self.get(db, user_id)
        if not user:
            return None

        # Check if membership already exists
        existing = (
            db.query(ScopeMembership)
            .filter(
                ScopeMembership.user_id == user_id,
                ScopeMembership.scope_id == scope_id,
            )
            .first()
        )

        if existing:
            # Reactivate if inactive
            if not existing.is_active:
                existing.is_active = True
                existing.role = role
                db.commit()
            return user

        # Create new membership
        membership = ScopeMembership(
            user_id=user_id,
            scope_id=scope_id,
            role=role,
            is_active=True,
        )
        db.add(membership)
        db.commit()
        db.refresh(user)
        return user

    def remove_from_scope(
        self, db: Session, *, user_id: UUID, scope_id: UUID
    ) -> User | None:
        """Remove user from scope via scope_memberships table (soft delete)."""
        user = self.get(db, user_id)
        if not user:
            return None

        membership = (
            db.query(ScopeMembership)
            .filter(
                ScopeMembership.user_id == user_id,
                ScopeMembership.scope_id == scope_id,
            )
            .first()
        )

        if membership:
            membership.is_active = False
            db.commit()

        return user

    def update_last_login(self, db: Session, user_id: str) -> bool:
        """Update user's last login timestamp."""
        user = self.get(db, id=user_id)
        if not user:
            return False

        from datetime import UTC, datetime

        user.last_login = datetime.now(UTC)
        db.commit()
        return True


# Create instance
user_crud = CRUDUser(User)
