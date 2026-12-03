"""сохранять историю ручных пар, чтобы можно было отменить выбор."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261105_03"
down_revision = "20261105_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("discrepancies")}
    if "manual_resolution_history" not in columns:
        op.add_column("discrepancies", sa.Column("manual_resolution_history", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("discrepancies", "manual_resolution_history")
