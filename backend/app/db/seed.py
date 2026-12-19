import logging

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.core.security import hash_password
from app.db.session import get_sync_db
from app.models import Department, User, UserDepartment

logger = logging.getLogger(__name__)


def seed_initial_data() -> None:
    """Idempotently create root department and initial super_admin account."""
    settings = get_settings()
    with get_sync_db() as db:
        hq = db.scalar(select(Department).where(Department.code == "HQ"))
        if hq is None:
            hq = Department(name="总部", code="HQ", path="/", description="默认顶级部门")
            db.add(hq)
            db.flush()
            hq.path = f"/{hq.id}/"
            logger.info("Created default department: HQ (id=%s)", hq.id)

        admin = db.scalar(select(User).where(User.username == settings.init_admin_username))
        if admin is None:
            admin = User(
                username=settings.init_admin_username,
                email="admin@feidoc.local",
                password_hash=hash_password(settings.init_admin_password),
                full_name="系统管理员",
                role="super_admin",
                is_active=True,
            )
            db.add(admin)
            db.flush()
            db.add(
                UserDepartment(
                    user_id=admin.id,
                    department_id=hq.id,
                    is_primary=True,
                    role_in_dept="manager",
                )
            )
            logger.info("Created default super_admin user: %s", admin.username)

        db.commit()


if __name__ == "__main__":
    setup_logging()
    seed_initial_data()
