from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.auth import DepartmentBrief

UserRole = Literal["super_admin", "dept_admin", "member"]


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(min_length=6, max_length=128)
    email: str | None = Field(default=None, max_length=128)
    full_name: str = Field(default="", max_length=64)
    role: UserRole = "member"
    feishu_open_id: str | None = Field(default=None, max_length=64)
    feishu_union_id: str | None = Field(default=None, max_length=64)
    department_ids: list[int] = Field(default_factory=list)
    is_active: bool = True


class UserUpdate(BaseModel):
    email: str | None = Field(default=None, max_length=128)
    full_name: str | None = Field(default=None, max_length=64)
    role: UserRole | None = None
    password: str | None = Field(default=None, min_length=6, max_length=128)
    feishu_open_id: str | None = Field(default=None, max_length=64)
    feishu_union_id: str | None = Field(default=None, max_length=64)
    department_ids: list[int] | None = None
    is_active: bool | None = None


class UserDepartmentsUpdate(BaseModel):
    department_ids: list[int] = Field(default_factory=list)
    primary_department_id: int | None = None


class UserResponse(BaseModel):
    id: int
    username: str
    email: str | None = None
    full_name: str
    role: str
    feishu_open_id: str | None = None
    feishu_union_id: str | None = None
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    departments: list[DepartmentBrief] = Field(default_factory=list)
    dept_ids: list[int] = Field(default_factory=list)
