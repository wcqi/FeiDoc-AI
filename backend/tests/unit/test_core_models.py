import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.exceptions import UnauthorizedError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db.base import Base
from app.models import Department, Document, DocumentDepartment, QALog, User, UserDepartment


def test_password_hashing_and_jwt_roundtrip() -> None:
    hashed = hash_password("Secret@123")
    assert hashed != "Secret@123"
    assert verify_password("Secret@123", hashed)
    assert not verify_password("WrongPassword", hashed)

    token = create_access_token(subject=42, role="super_admin")
    payload = decode_access_token(token)
    assert payload["sub"] == "42"
    assert payload["role"] == "super_admin"

    with pytest.raises(UnauthorizedError):
        decode_access_token("not.a.valid.jwt")


def test_orm_schema_and_relationships() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as db:
        dept = Department(name="研发部", code="ENG", path="/1/")
        user = User(
            username="alice",
            email="alice@example.com",
            password_hash=hash_password("Pass@123"),
            full_name="Alice",
            role="member",
            feishu_open_id="ou_test_alice",
        )
        db.add_all([dept, user])
        db.flush()

        db.add(UserDepartment(user_id=user.id, department_id=dept.id, is_primary=True))
        doc = Document(
            title="架构规范",
            file_name="arch.md",
            file_ext="md",
            file_size=128,
            file_hash="a" * 64,
            storage_path="/tmp/arch.md",
            uploader_id=user.id,
        )
        db.add(doc)
        db.flush()

        db.add(DocumentDepartment(document_id=doc.id, department_id=dept.id, granted_by=user.id))
        log = QALog(
            trace_id="trace-001",
            user_id=user.id,
            source="web",
            question="测试问题",
            answer="测试回答",
            queried_dept_ids=[dept.id],
            retrieved_chunks=[{"doc_id": doc.id, "score": 0.91}],
        )
        db.add(log)
        db.commit()

        fetched_user = db.scalar(select(User).where(User.username == "alice"))
        assert fetched_user is not None
        assert [link.department_id for link in fetched_user.department_links] == [dept.id]

        fetched_doc = db.scalar(select(Document).where(Document.id == doc.id))
        assert fetched_doc is not None
        assert [link.department_id for link in fetched_doc.department_links] == [dept.id]
