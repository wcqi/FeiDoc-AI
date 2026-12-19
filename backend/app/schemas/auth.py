from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class DepartmentBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str


class UserMeResponse(BaseModel):
    id: int
    username: str
    email: str | None = None
    full_name: str
    role: str
    feishu_open_id: str | None = None
    is_active: bool
    last_login_at: datetime | None = None
    departments: list[DepartmentBrief] = Field(default_factory=list)
    dept_ids: list[int] = Field(default_factory=list)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserMeResponse
