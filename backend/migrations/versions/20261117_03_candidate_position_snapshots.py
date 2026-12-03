"""сохранять неоднозначные позиции и данные старых сверок."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import MetaData, Table, inspect, or_, select, update

revision = "20261117_03"
down_revision = "20261117_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    discrepancy_columns = {item["name"] for item in inspector.get_columns("discrepancies")}
    for column in ("candidate_left_snapshots", "candidate_right_snapshots"):
        if column not in discrepancy_columns:
            op.add_column("discrepancies", sa.Column(column, sa.JSON(), nullable=True))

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
            "sheet_id": position["sheet_id"],
            "name": position["name"],
            "mark": position["mark"],
            "material": position["material"],
            "size": position["size"],
            "quantity": position["quantity"],
            "unit": position["unit"],
            "confidence": position["confidence"],
            "bbox": bbox,
            "source_text": position["source_text"],
            "review_status": position["review_status"],
        }

    # повторить заполнение пустых сторон для баз, где первая миграция уже
    # прошла до добавления этого шага.
    rows = bind.execute(
        select(discrepancies).where(
            or_(
                discrepancies.c.left_position_snapshot.is_(None),
                discrepancies.c.right_position_snapshot.is_(None),
                discrepancies.c.candidate_left_snapshots.is_(None),
                discrepancies.c.candidate_right_snapshots.is_(None),
            )
        )
    ).mappings()
    for row in rows:
        values = {}
        if row["left_position_snapshot"] is None:
            values["left_position_snapshot"] = snapshot(row["left_position_id"])
        if row["right_position_snapshot"] is None:
            values["right_position_snapshot"] = snapshot(row["right_position_id"])
        if row["candidate_left_snapshots"] is None and row["candidate_left_ids"] is not None:
            values["candidate_left_snapshots"] = [
                item for item in (snapshot(position_id) for position_id in row["candidate_left_ids"]) if item
            ]
        if row["candidate_right_snapshots"] is None and row["candidate_right_ids"] is not None:
            values["candidate_right_snapshots"] = [
                item for item in (snapshot(position_id) for position_id in row["candidate_right_ids"]) if item
            ]
        if values:
            bind.execute(update(discrepancies).where(discrepancies.c.id == row["id"]).values(**values))


def downgrade() -> None:
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("discrepancies")}
    for column in ("candidate_right_snapshots", "candidate_left_snapshots"):
        if column in columns:
            op.drop_column("discrepancies", column)
