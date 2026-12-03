"""сохранять значения позиций для каждого расхождения."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import MetaData, Table, inspect, or_, select, update

revision = "20261117_02"
down_revision = "20261117_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {item["name"] for item in inspect(bind).get_columns("discrepancies")}
    if "left_position_snapshot" not in columns:
        op.add_column("discrepancies", sa.Column("left_position_snapshot", sa.JSON(), nullable=True))
    if "right_position_snapshot" not in columns:
        op.add_column("discrepancies", sa.Column("right_position_snapshot", sa.JSON(), nullable=True))

    metadata = MetaData()
    discrepancies = Table("discrepancies", metadata, autoload_with=bind)
    positions = Table("positions", metadata, autoload_with=bind)
    position_rows = {
        item["id"]: item
        for item in bind.execute(select(positions)).mappings()
    }

    def snapshot(position_id: str | None) -> dict | None:
        position = position_rows.get(position_id) if position_id else None
        if position is None:
            return None
        bbox_values = (
            position["bbox_page"], position["bbox_x"], position["bbox_y"],
            position["bbox_width"], position["bbox_height"],
        )
        bbox = None if any(value is None for value in bbox_values) else {
            "page": bbox_values[0], "x": bbox_values[1], "y": bbox_values[2],
            "width": bbox_values[3], "height": bbox_values[4],
        }
        return {
            "id": position["id"],
            "mark": position["mark"],
            "name": position["name"],
            "material": position["material"],
            "size": position["size"],
            "quantity": position["quantity"],
            "unit": position["unit"],
            "sheet_id": position["sheet_id"],
            "bbox": bbox,
            "source_text": position["source_text"],
            "confidence": position["confidence"],
            "review_status": position["review_status"],
        }

    rows = bind.execute(
        select(discrepancies).where(
            or_(
                discrepancies.c.left_position_snapshot.is_(None),
                discrepancies.c.right_position_snapshot.is_(None),
            )
        )
    ).mappings()
    for row in rows:
        values = {}
        if row["left_position_snapshot"] is None:
            values["left_position_snapshot"] = snapshot(row["left_position_id"])
        if row["right_position_snapshot"] is None:
            values["right_position_snapshot"] = snapshot(row["right_position_id"])
        if values:
            bind.execute(update(discrepancies).where(discrepancies.c.id == row["id"]).values(**values))


def downgrade() -> None:
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("discrepancies")}
    if "right_position_snapshot" in columns:
        op.drop_column("discrepancies", "right_position_snapshot")
    if "left_position_snapshot" in columns:
        op.drop_column("discrepancies", "left_position_snapshot")
