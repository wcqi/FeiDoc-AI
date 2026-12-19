from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.db.session import get_db
from app.models import Department
from app.schemas.common import MessageResponse
from app.schemas.department import (
    DepartmentCreate,
    DepartmentResponse,
    DepartmentTreeNode,
    DepartmentUpdate,
)

router = APIRouter(prefix="/departments", tags=["departments"])


def _build_tree(depts: list[Department]) -> list[DepartmentTreeNode]:
    nodes = {
        dept.id: DepartmentTreeNode.model_validate(dept, from_attributes=True) for dept in depts
    }
    roots: list[DepartmentTreeNode] = []
    for dept in depts:
        node = nodes[dept.id]
        if dept.parent_id is not None and dept.parent_id in nodes:
            nodes[dept.parent_id].children.append(node)
        else:
            roots.append(node)
    return roots


@router.get("", response_model=list[DepartmentResponse] | list[DepartmentTreeNode], summary="获取部门列表或部门树")
async def list_departments(
    tree: bool = Query(default=False, description="是否以树形结构返回"),
    include_inactive: bool = Query(default=False),
    _: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DepartmentResponse] | list[DepartmentTreeNode]:
    stmt = select(Department).order_by(Department.sort_order.asc(), Department.id.asc())
    if not include_inactive:
        stmt = stmt.where(Department.is_active.is_(True))
    depts = list((await db.scalars(stmt)).all())
    if tree:
        return _build_tree(depts)
    return [DepartmentResponse.model_validate(d, from_attributes=True) for d in depts]


@router.post("", response_model=DepartmentResponse, status_code=201, summary="创建部门")
async def create_department(
    body: DepartmentCreate,
    _: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> DepartmentResponse:
    existing = await db.scalar(select(Department).where(Department.code == body.code.strip()))
    if existing is not None:
        raise ConflictError(f"部门编码 '{body.code}' 已存在")

    if body.feishu_dept_id:
        dup_feishu = await db.scalar(
            select(Department).where(Department.feishu_dept_id == body.feishu_dept_id.strip())
        )
        if dup_feishu is not None:
            raise ConflictError("该飞书部门 ID 已绑定其他部门")

    parent_path = "/"
    if body.parent_id is not None:
        parent = await db.scalar(select(Department).where(Department.id == body.parent_id))
        if parent is None:
            raise NotFoundError("上级部门不存在")
        parent_path = parent.path

    dept = Department(
        name=body.name.strip(),
        code=body.code.strip(),
        parent_id=body.parent_id,
        path=parent_path,
        feishu_dept_id=body.feishu_dept_id.strip() if body.feishu_dept_id else None,
        description=body.description,
        sort_order=body.sort_order,
    )
    db.add(dept)
    await db.flush()
    dept.path = f"{parent_path}{dept.id}/"
    await db.commit()
    await db.refresh(dept)
    return DepartmentResponse.model_validate(dept, from_attributes=True)


@router.put("/{dept_id}", response_model=DepartmentResponse, summary="更新部门信息")
async def update_department(
    dept_id: int,
    body: DepartmentUpdate,
    _: CurrentUser = Depends(require_roles("super_admin", "dept_admin")),
    db: AsyncSession = Depends(get_db),
) -> DepartmentResponse:
    dept = await db.scalar(select(Department).where(Department.id == dept_id))
    if dept is None:
        raise NotFoundError("部门不存在")

    data = body.model_dump(exclude_unset=True)
    if "code" in data and data["code"]:
        code = data["code"].strip()
        dup = await db.scalar(
            select(Department).where(Department.code == code, Department.id != dept_id)
        )
        if dup is not None:
            raise ConflictError(f"部门编码 '{code}' 已存在")
        dept.code = code

    if "feishu_dept_id" in data:
        feishu_id = data["feishu_dept_id"].strip() if data["feishu_dept_id"] else None
        if feishu_id:
            dup_f = await db.scalar(
                select(Department).where(
                    Department.feishu_dept_id == feishu_id, Department.id != dept_id
                )
            )
            if dup_f is not None:
                raise ConflictError("该飞书部门 ID 已绑定其他部门")
        dept.feishu_dept_id = feishu_id

    if "parent_id" in data:
        new_parent_id = data["parent_id"]
        if new_parent_id == dept_id:
            raise BadRequestError("不能将部门设为自身的上级部门")
        old_path = dept.path
        if new_parent_id is None:
            new_path = f"/{dept.id}/"
        else:
            parent = await db.scalar(select(Department).where(Department.id == new_parent_id))
            if parent is None:
                raise NotFoundError("上级部门不存在")
            if parent.path.startswith(old_path):
                raise BadRequestError("不能将部门移动到其子部门下")
            new_path = f"{parent.path}{dept.id}/"
        dept.parent_id = new_parent_id
        dept.path = new_path

        # Keep materialized paths consistent for descendants
        descendants = list(
            (
                await db.scalars(
                    select(Department).where(
                        Department.path.like(f"{old_path}%"), Department.id != dept_id
                    )
                )
            ).all()
        )
        for child in descendants:
            child.path = new_path + child.path[len(old_path) :]

    for field in ("name", "description", "sort_order", "is_active"):
        if field in data and data[field] is not None:
            val = data[field].strip() if isinstance(data[field], str) else data[field]
            setattr(dept, field, val)

    await db.commit()
    await db.refresh(dept)
    return DepartmentResponse.model_validate(dept, from_attributes=True)


@router.delete("/{dept_id}", response_model=MessageResponse, summary="删除部门")
async def delete_department(
    dept_id: int,
    _: CurrentUser = Depends(require_roles("super_admin")),
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    dept = await db.scalar(select(Department).where(Department.id == dept_id))
    if dept is None:
        raise NotFoundError("部门不存在")

    child = await db.scalar(select(Department).where(Department.parent_id == dept_id))
    if child is not None:
        raise ConflictError("请先删除或移出下属子部门")

    await db.delete(dept)
    await db.commit()
    return MessageResponse(message="部门已删除")
