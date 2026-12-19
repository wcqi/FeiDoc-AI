from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, extract_active_dept_ids, require_roles
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.security import hash_password
from app.db.session import get_db
from app.models import Department, User, UserDepartment
from app.schemas.auth import DepartmentBrief
from app.schemas.common import MessageResponse, PaginatedResponse
from app.schemas.user import UserCreate, UserDepartmentsUpdate, UserResponse, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


def _serialize_user(user: User) -> UserResponse:
    depts = [
        DepartmentBrief(
            id=link.department.id,
            name=link.department.name,
            code=link.department.code,
        )
        for link in user.department_links
        if link.department is not None
    ]
    depts.sort(key=lambda d: d.id)
    return UserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        feishu_open_id=user.feishu_open_id,
        feishu_union_id=user.feishu_union_id,
        is_active=user.is_active,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
        updated_at=user.updated_at,
        departments=depts,
        dept_ids=extract_active_dept_ids(user),
    )


async def _validate_dept_ids(db: AsyncSession, dept_ids: list[int]) -> list[int]:
    unique_ids = sorted({int(d) for d in dept_ids})
    if not unique_ids:
        return []
    found = set((await db.scalars(select(Department.id).where(Department.id.in_(unique_ids)))).all())
    missing = set(unique_ids) - found
    if missing:
        raise BadRequestError(f"部门 ID 不存在: {sorted(missing)}")
    return unique_ids


@router.get("", response_model=PaginatedResponse[UserResponse], summary="分页查询用户列表")
async def list_users(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: str | None = Query(default=None),
    department_id: int | None = Query(default=None),
    _: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[UserResponse]:
    stmt = select(User)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                User.username.ilike(kw),
                User.full_name.ilike(kw),
                User.email.ilike(kw),
                User.feishu_open_id.ilike(kw),
            )
        )
    if department_id is not None:
        stmt = stmt.join(UserDepartment, UserDepartment.user_id == User.id).where(
            UserDepartment.department_id == department_id
        )

    total = int((await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    users = list(
        (
            await db.scalars(
                stmt.order_by(User.id.asc()).offset((page - 1) * page_size).limit(page_size)
            )
        ).all()
    )
    return PaginatedResponse(
        items=[_serialize_user(u) for u in users],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=UserResponse, status_code=201, summary="创建用户并绑定部门")
async def create_user(
    body: UserCreate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    if body.role == "super_admin" and current_user.role != "super_admin":
        raise BadRequestError("仅超级管理员可创建超级管理员账号")

    username = body.username.strip()
    if await db.scalar(select(User).where(User.username == username)):
        raise ConflictError(f"用户名 '{username}' 已存在")

    email = body.email.strip() if body.email else None
    if email and await db.scalar(select(User).where(User.email == email)):
        raise ConflictError(f"邮箱 '{email}' 已被占用")

    feishu_open_id = body.feishu_open_id.strip() if body.feishu_open_id else None
    if feishu_open_id and await db.scalar(
        select(User).where(User.feishu_open_id == feishu_open_id)
    ):
        raise ConflictError("该飞书 open_id 已绑定其他用户")

    valid_dept_ids = await _validate_dept_ids(db, body.department_ids)

    user = User(
        username=username,
        email=email,
        password_hash=hash_password(body.password),
        full_name=body.full_name.strip(),
        role=body.role,
        feishu_open_id=feishu_open_id,
        feishu_union_id=body.feishu_union_id.strip() if body.feishu_union_id else None,
        is_active=body.is_active,
    )
    db.add(user)
    await db.flush()

    for idx, dept_id in enumerate(valid_dept_ids):
        db.add(
            UserDepartment(
                user_id=user.id,
                department_id=dept_id,
                is_primary=(idx == 0),
                role_in_dept="member",
            )
        )

    await db.commit()
    await db.refresh(user)
    return _serialize_user(user)


@router.put("/{user_id}", response_model=UserResponse, summary="更新用户信息及部门")
async def update_user(
    user_id: int,
    body: UserUpdate,
    current_user: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise NotFoundError("用户不存在")

    data = body.model_dump(exclude_unset=True)
    if data.get("role") == "super_admin" and current_user.role != "super_admin":
        raise BadRequestError("仅超级管理员可分配超级管理员角色")

    if "email" in data:
        email = data["email"].strip() if data["email"] else None
        if email and await db.scalar(
            select(User).where(User.email == email, User.id != user_id)
        ):
            raise ConflictError(f"邮箱 '{email}' 已被占用")
        user.email = email

    if "feishu_open_id" in data:
        open_id = data["feishu_open_id"].strip() if data["feishu_open_id"] else None
        if open_id and await db.scalar(
            select(User).where(User.feishu_open_id == open_id, User.id != user_id)
        ):
            raise ConflictError("该飞书 open_id 已绑定其他用户")
        user.feishu_open_id = open_id

    if "feishu_union_id" in data:
        user.feishu_union_id = (
            data["feishu_union_id"].strip() if data["feishu_union_id"] else None
        )

    if data.get("password"):
        user.password_hash = hash_password(data["password"])

    for field in ("full_name", "role", "is_active"):
        if field in data and data[field] is not None:
            setattr(user, field, data[field])

    if "department_ids" in data and data["department_ids"] is not None:
        valid_dept_ids = await _validate_dept_ids(db, data["department_ids"])
        user.department_links.clear()
        await db.flush()
        for idx, dept_id in enumerate(valid_dept_ids):
            user.department_links.append(
                UserDepartment(
                    user_id=user.id,
                    department_id=dept_id,
                    is_primary=(idx == 0),
                    role_in_dept="member",
                )
            )

    await db.commit()
    await db.refresh(user)
    return _serialize_user(user)


@router.put("/{user_id}/departments", response_model=UserResponse, summary="更新用户所属部门")
async def set_user_departments(
    user_id: int,
    body: UserDepartmentsUpdate,
    _: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise NotFoundError("用户不存在")

    valid_dept_ids = await _validate_dept_ids(db, body.department_ids)
    user.department_links.clear()
    await db.flush()

    primary_id = body.primary_department_id
    for idx, dept_id in enumerate(valid_dept_ids):
        is_primary = dept_id == primary_id if primary_id in valid_dept_ids else idx == 0
        user.department_links.append(
            UserDepartment(
                user_id=user.id,
                department_id=dept_id,
                is_primary=is_primary,
                role_in_dept="member",
            )
        )

    await db.commit()
    await db.refresh(user)
    return _serialize_user(user)


@router.delete("/{user_id}", response_model=MessageResponse, summary="删除用户")
async def delete_user(
    user_id: int,
    current_user: CurrentUser = Depends(require_roles("super_admin")),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    if user_id == current_user.id:
        raise BadRequestError("不能删除当前登录管理员账号")
    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise NotFoundError("用户不存在")

    await db.delete(user)
    await db.commit()
    return MessageResponse(message="用户已删除")
