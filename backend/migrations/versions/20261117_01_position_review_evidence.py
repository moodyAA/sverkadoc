"""сохранять исходную строку и статус её проверки инспектором."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261117_01"
down_revision = "20261105_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("positions")}
    if "source_text" not in columns:
        op.add_column("positions", sa.Column("source_text", sa.Text(), nullable=True))
    if "review_status" not in columns:
        op.add_column(
            "positions",
            sa.Column(
                "review_status",
                sa.String(length=16),
                nullable=False,
                server_default="needs_review",
            ),
        )
        op.alter_column("positions", "review_status", server_default=None)


def downgrade() -> None:
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("positions")}
    if "review_status" in columns:
        op.drop_column("positions", "review_status")
    if "source_text" in columns:
        op.drop_column("positions", "source_text")
