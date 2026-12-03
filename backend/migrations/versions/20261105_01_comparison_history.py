"""добавить историю сверок, ручные пары и список кандидатов."""

from alembic import op
from sqlalchemy import JSON, Column, ForeignKey, String, Text, inspect

from app import models  # noqa: F401
from app.database import Base

revision = "20261105_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # создать новые таблицы, сохранив прежние таблицы и данные.
    Base.metadata.create_all(bind=bind)
    inspector = inspect(bind)
    existing = {column["name"] for column in inspector.get_columns("jobs")}
    if "project_id" not in existing:
        op.add_column("jobs", Column("project_id", String(36), ForeignKey("projects.id"), nullable=True))
        op.create_index("ix_jobs_project_id", "jobs", ["project_id"])
    if "task_type" not in existing:
        op.add_column("jobs", Column("task_type", String(40), nullable=True))
    if "payload" not in existing:
        op.add_column("jobs", Column("payload", Text, nullable=True))
    existing = {column["name"] for column in inspector.get_columns("discrepancies")}
    additions = (
        ("comparison_run_id", Column("comparison_run_id", String(36), ForeignKey("comparison_runs.id"), nullable=True)),
        ("candidate_left_ids", Column("candidate_left_ids", JSON, nullable=True)),
        ("candidate_right_ids", Column("candidate_right_ids", JSON, nullable=True)),
    )
    for name, column in additions:
        if name not in existing:
            op.add_column("discrepancies", column)
    if "comparison_run_id" not in existing:
        op.create_index("ix_discrepancies_comparison_run_id", "discrepancies", ["comparison_run_id"])


def downgrade() -> None:
    # сохранить данные пользователя при откате и не удалять таблицы.
    pass
