import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from .base import BaseDB, Page
from .models import User

EmailStr = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$",
    ),
]


class CurrentUser(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., description="Keycloak sub claim")
    email: EmailStr = Field(..., description="User's verified email address")
    name: str | None = None
    preferred_username: str | None = None
    groups: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)


class UsersDB(BaseDB):
    """Create, read and update operations on users."""

    def upsert(self, user: CurrentUser) -> User:
        """Creates the user on first sign-in, or refreshes their profile.

        One ``INSERT … ON CONFLICT DO UPDATE`` statement keyed on the Keycloak
        id, so concurrent first requests of the same user cannot collide.

        Args:
            user: The signed-in user, as read from the token.

        Returns:
            The user, with the profile from the token.
        """
        statement = insert(User).values(
            keycloak_id=user.id,
            email=user.email,
            name=user.name,
            preferred_username=user.preferred_username,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[User.keycloak_id],
            set_={
                "email": statement.excluded.email,
                "name": statement.excluded.name,
                "preferred_username": statement.excluded.preferred_username,
                "updated_at": func.now(),
            },
        ).returning(User)
        with self._sessions.begin() as session:
            return session.scalars(statement).one()

    def get(self, user_id: uuid.UUID) -> User | None:
        """Returns one user.

        Args:
            user_id: The user's id.

        Returns:
            The user, or ``None`` if it does not exist.
        """
        with self._sessions() as session:
            return session.get(User, user_id)

    def get_by_email(self, email: str) -> User | None:
        """Returns the user with an email address, compared case-insensitively.

        Users only exist once they have signed in at least once.

        Args:
            email: The email address.

        Returns:
            The user, or ``None`` if nobody with this address has signed in. If
            several users share it, the one who signed up first.
        """
        query = (
            select(User)
            .where(User.email == email.strip().lower())
            .order_by(User.created_at, User.id)
            .limit(1)
        )
        with self._sessions() as session:
            return session.scalar(query)

    def list(self, *, limit: int | None = 50, offset: int = 0) -> Page[User]:
        """Lists users, ordered by email address.

        Args:
            limit: The most users to return; ``None`` returns all.
            offset: How many users to skip, for paging.

        Returns:
            The users on the requested page, and how many there are in all.
        """
        query = select(User).order_by(User.email, User.id)
        with self._sessions() as session:
            return self._page(session, query, limit=limit, offset=offset)
