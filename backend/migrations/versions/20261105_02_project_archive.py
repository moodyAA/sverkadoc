"""добавить архивацию проектов с возможностью восстановления."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261105_02"
down_revision = "20261105_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("projects")}
    if "archived_at" not in columns:
        op.add_column("projects", sa.Column("archived_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "archived_at")
