from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token
from app.db.session import get_async_session_factory, get_db
from app.models import User

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(slots=True)
class CurrentUser:
    id: int
    username: str
    full_name: str
    role: str
    dept_ids: list[int]
    is_active: bool
    user_orm: User


def extract_active_dept_ids(user: User) -> list[int]:
    return sorted(
        {
            int(link.department_id)
            for link in user.department_links
            if link.department is None or link.department.is_active
        }
    )


async def load_user_from_token(token: str, db: AsyncSession) -> CurrentUser:
    payload = decode_access_token(token)
    raw_sub = payload.get("sub")
    if raw_sub is None:
        raise UnauthorizedError("令牌缺少用户标识")
    try:
        user_id = int(raw_sub)
    except (TypeError, ValueError) as exc:
        raise UnauthorizedError("无效的用户标识") from exc

    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise UnauthorizedError("账号不存在或已被禁用")

    return CurrentUser(
        id=user.id,
        username=user.username,
        full_name=user.full_name,
        role=user.role,
        dept_ids=extract_active_dept_ids(user),
        is_active=user.is_active,
        user_orm=user,
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("请先登录")
    return await load_user_from_token(credentials.credentials, db)


def require_roles(*allowed_roles: str) -> Callable[..., CurrentUser]:
    async def _guard(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if current_user.role not in allowed_roles:
            raise ForbiddenError("权限不足，需要管理员角色")
        return current_user

    return _guard


async def jwt_chat_auth_resolver(request: Request) -> dict[str, object] | None:
    """Resolve Bearer JWT from request into authoritative PG user & department IDs for chat SSE."""
    auth_header = request.headers.get("authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        return None
    token = auth_header[7:].strip()
    if not token:
        return None

    session_factory = (
        getattr(request.app.state, "db_session_factory", None) or get_async_session_factory()
    )
    async with session_factory() as db:
        try:
            current = await load_user_from_token(token, db)
        except UnauthorizedError:
            return None
        return {
            "id": current.id,
            "username": current.username,
            "role": current.role,
            "dept_ids": current.dept_ids,
        }
