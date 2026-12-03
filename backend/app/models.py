from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def new_id() -> str:
    return str(uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime)


class DocumentSet(Base):
    __tablename__ = "document_sets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    type: Mapped[str] = mapped_column(String(2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class StoredFile(Base):
    __tablename__ = "stored_files"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_set_id: Mapped[str] = mapped_column(ForeignKey("document_sets.id"), index=True)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)


class Sheet(Base):
    __tablename__ = "sheets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_set_id: Mapped[str] = mapped_column(ForeignKey("document_sets.id"), index=True)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    code: Mapped[str | None] = mapped_column(String(120))
    section: Mapped[str | None] = mapped_column(String(80))
    mark: Mapped[str | None] = mapped_column(String(80))
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)


class Position(Base):
    __tablename__ = "positions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    sheet_id: Mapped[str] = mapped_column(ForeignKey("sheets.id"), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    mark: Mapped[str | None] = mapped_column(String(120), index=True)
    material: Mapped[str | None] = mapped_column(String(255))
    size: Mapped[str | None] = mapped_column(String(120))
    quantity: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(32))
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    source_text: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(String(16), default="needs_review", nullable=False)
    bbox_page: Mapped[int | None] = mapped_column(Integer)
    bbox_x: Mapped[float | None] = mapped_column(Float)
    bbox_y: Mapped[float | None] = mapped_column(Float)
    bbox_width: Mapped[float | None] = mapped_column(Float)
    bbox_height: Mapped[float | None] = mapped_column(Float)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), index=True)
    task_type: Mapped[str | None] = mapped_column(String(40))
    payload: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="В очереди")
    result: Mapped[str | None] = mapped_column(Text)


class ComparisonRun(Base):
    __tablename__ = "comparison_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    left_document_set_id: Mapped[str] = mapped_column(ForeignKey("document_sets.id"))
    right_document_set_id: Mapped[str] = mapped_column(ForeignKey("document_sets.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="succeeded")
    discrepancy_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MatchPair(Base):
    __tablename__ = "match_pairs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    comparison_run_id: Mapped[str] = mapped_column(ForeignKey("comparison_runs.id"), index=True)
    left_position_id: Mapped[str] = mapped_column(ForeignKey("positions.id"))
    right_position_id: Mapped[str] = mapped_column(ForeignKey("positions.id"))
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)


class Discrepancy(Base):
    __tablename__ = "discrepancies"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    comparison_run_id: Mapped[str | None] = mapped_column(ForeignKey("comparison_runs.id"), index=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    criticality: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    field: Mapped[str | None] = mapped_column(String(80))
    expected: Mapped[str | None] = mapped_column(Text)
    actual: Mapped[str | None] = mapped_column(Text)
    left_position_id: Mapped[str | None] = mapped_column(ForeignKey("positions.id"))
    right_position_id: Mapped[str | None] = mapped_column(ForeignKey("positions.id"))
    sheet_id: Mapped[str | None] = mapped_column(ForeignKey("sheets.id"))
    bbox_page: Mapped[int | None] = mapped_column(Integer)
    bbox_x: Mapped[float | None] = mapped_column(Float)
    bbox_y: Mapped[float | None] = mapped_column(Float)
    bbox_width: Mapped[float | None] = mapped_column(Float)
    bbox_height: Mapped[float | None] = mapped_column(Float)
    comment: Mapped[str | None] = mapped_column(Text)
    candidate_left_ids: Mapped[list[str] | None] = mapped_column(JSON)
    candidate_right_ids: Mapped[list[str] | None] = mapped_column(JSON)
    candidate_left_snapshots: Mapped[list[dict] | None] = mapped_column(JSON)
    candidate_right_snapshots: Mapped[list[dict] | None] = mapped_column(JSON)
    left_position_snapshot: Mapped[dict | None] = mapped_column(JSON)
    right_position_snapshot: Mapped[dict | None] = mapped_column(JSON)
    manual_resolution_history: Mapped[list[dict] | None] = mapped_column(JSON)
