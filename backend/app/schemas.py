from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Название не может быть пустым")
        return value


class ProjectUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Название не может быть пустым")
        return value


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    created_at: datetime
    archived_at: datetime | None


class Box(BaseModel):
    page: int = Field(ge=1)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(ge=0, le=1)
    height: float = Field(ge=0, le=1)


class SheetPatch(BaseModel):
    code: str | None = Field(default=None, max_length=120)
    section: str | None = Field(default=None, max_length=80)
    mark: str | None = Field(default=None, max_length=80)


class SheetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    document_set_id: str
    page_number: int
    code: str | None
    section: str | None
    mark: str | None
    file_name: str


class PositionOut(BaseModel):
    id: str
    sheet_id: str
    name: str
    mark: str | None
    material: str | None
    size: str | None
    quantity: float | None
    unit: str | None
    confidence: float
    bbox: Box | None
    source_text: str | None
    review_status: Literal["needs_review", "accepted", "edited", "excluded"]


class PositionPatch(BaseModel):
    mark: str | None = Field(default=None, max_length=120)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    material: str | None = Field(default=None, max_length=255)
    size: str | None = Field(default=None, max_length=120)
    quantity: float | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=32)
    review_status: Literal["needs_review", "accepted", "edited", "excluded"] | None = None

    @field_validator("name")
    @classmethod
    def normalize_position_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Наименование позиции не может быть пустым")
        return value


class DocumentSetOut(BaseModel):
    id: str
    type: Literal["PD", "RD"]
    file_count: int
    file_names: list[str]
    sheet_count: int
    created_at: datetime


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    status: Literal["queued", "running", "succeeded", "failed"]
    progress: int
    message: str
    result: dict | None


class ComparisonCreate(BaseModel):
    left_document_set_id: str
    right_document_set_id: str


class ComparisonRunOut(BaseModel):
    id: str
    left_document_set_id: str
    right_document_set_id: str
    created_at: datetime
    finding_count: int


class AmbiguityCandidatesOut(BaseModel):
    discrepancy_id: str
    mark: str | None
    left_positions: list[PositionOut]
    right_positions: list[PositionOut]


class ResolveAmbiguityIn(BaseModel):
    left_position_id: str
    right_position_id: str


class DiscrepancyPatch(BaseModel):
    status: Literal["pending", "confirmed", "rejected"]
    comment: str | None = Field(default=None, max_length=2000)


class PositionSummary(BaseModel):
    """данные позиции, связанные с расхождением."""

    id: str
    mark: str | None
    name: str
    material: str | None
    size: str | None
    quantity: float | None
    unit: str | None
    sheet_id: str
    bbox: Box | None
    source_text: str | None
    confidence: float
    review_status: Literal["needs_review", "accepted", "edited", "excluded"]


class DiscrepancyOut(BaseModel):
    id: str
    project_id: str
    type: Literal["missing", "extra", "parameter_mismatch", "ambiguous_match"]
    criticality: Literal["critical", "non_critical"]
    status: Literal["pending", "confirmed", "rejected"]
    field: str | None
    expected: str | None
    actual: str | None
    left_position_id: str | None
    right_position_id: str | None
    sheet_id: str | None
    bbox: Box | None
    comment: str | None
    manual_pair_count: int = 0
    can_undo_resolution: bool = False
    left_position: PositionSummary | None
    right_position: PositionSummary | None
    match_method: Literal["exact_mark", "fuzzy_attributes", "manual"] | None
    match_score: float | None


class ResolveAmbiguityOut(BaseModel):
    discrepancy: DiscrepancyOut
    findings: list[DiscrepancyOut]
