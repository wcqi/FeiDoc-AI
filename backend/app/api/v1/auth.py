from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, extract_active_dept_ids, get_current_user
from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError
from app.core.security import create_access_token, verify_password
from app.db.session import get_db
from app.models import User
from app.schemas.auth import DepartmentBrief, LoginRequest, TokenResponse, UserMeResponse

router = APIRouter(prefix="/auth", tags=["auth"])


def serialize_user_me(user: User) -> UserMeResponse:
    departments = [
        DepartmentBrief(
            id=link.department.id,
            name=link.department.name,
            code=link.department.code,
        )
        for link in user.department_links
        if link.department is not None and link.department.is_active
    ]
    departments.sort(key=lambda d: d.id)
    return UserMeResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        feishu_open_id=user.feishu_open_id,
        is_active=user.is_active,
        last_login_at=user.last_login_at,
        departments=departments,
        dept_ids=extract_active_dept_ids(user),
    )


@router.post("/login", response_model=TokenResponse, summary="用户名密码登录获取 JWT")
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    user = await db.scalar(select(User).where(User.username == body.username.strip()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise UnauthorizedError("用户名或密码错误")
    if not user.is_active:
        raise UnauthorizedError("账号已被禁用，请联系管理员")

    user.last_login_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(user)

    settings = get_settings()
    token = create_access_token(subject=user.id, role=user.role)
    return TokenResponse(
        access_token=token,
        expires_in=settings.access_token_expire_minutes * 60,
        user=serialize_user_me(user),
    )


@router.get("/me", response_model=UserMeResponse, summary="获取当前登录用户信息与部门权限")
async def get_me(current_user: CurrentUser = Depends(get_current_user)) -> UserMeResponse:
    return serialize_user_me(current_user.user_orm)
