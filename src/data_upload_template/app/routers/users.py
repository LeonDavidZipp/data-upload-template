"""Endpoints about the signed-in user."""

from fastapi import APIRouter

from ...db import UserRead
from ..dependencies import UserDep

users_router = APIRouter(tags=["users"])


@users_router.get("/me")
def get_me(user: UserDep) -> UserRead:
    """Returns the signed-in user; the first request creates them.

    Returns:
        The user's stored profile.
    """
    return UserRead.model_validate(user)
