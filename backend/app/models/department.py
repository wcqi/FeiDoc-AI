from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, BigIntPK, TimestampMixin

if TYPE_CHECKING:
    from app.models.document import DocumentDepartment
    from app.models.user import UserDepartment


class Department(Base, TimestampMixin):
    __tablename__ = "departments"
    __table_args__ = (
        Index("idx_departments_parent_id", "parent_id"),
        Index("idx_departments_path", "path"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("departments.id", ondelete="SET NULL"),
        nullable=True,
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False, default="/")
    feishu_dept_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    user_links: Mapped[list["UserDepartment"]] = relationship(
        back_populates="department",
        cascade="all, delete-orphan",
    )
    document_links: Mapped[list["DocumentDepartment"]] = relationship(
        back_populates="department",
        cascade="all, delete-orphan",
    )
