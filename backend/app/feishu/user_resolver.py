from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import get_sync_session_factory
from app.models import User


@dataclass(slots=True)
class ResolvedFeishuUser:
    user_id: int
    username: str
    full_name: str
    dept_ids: list[int]
    dept_names: list[str]


def resolve_feishu_user(
    open_id: str,
    *,
    session_factory: sessionmaker[Session] | None = None,
) -> ResolvedFeishuUser | None:
    """Resolve Feishu open_id to an active PostgreSQL user and their authorized department IDs.

    Fails closed (returns None) when open_id is empty, unbound, or belongs to an inactive user.
    """
    cleaned = (open_id or "").strip()
    if not cleaned:
        return None

    factory = session_factory or get_sync_session_factory()
    with factory() as db:
        user = db.scalar(
            select(User).where(User.feishu_open_id == cleaned, User.is_active.is_(True))
        )
        if user is None:
            return None

        active_links = [
            link
            for link in user.department_links
            if link.department is None or link.department.is_active
        ]
        dept_ids = sorted({int(link.department_id) for link in active_links})
        dept_names = sorted(
            {link.department.name for link in active_links if link.department is not None}
        )
        return ResolvedFeishuUser(
            user_id=user.id,
            username=user.username,
            full_name=user.full_name or user.username,
            dept_ids=dept_ids,
            dept_names=dept_names,
        )
