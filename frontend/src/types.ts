export type DocumentSetType = "PD" | "RD";
export type JobStatus = "queued" | "running" | "succeeded" | "failed";
export type DiscrepancyType =
  | "missing"
  | "extra"
  | "parameter_mismatch"
  | "ambiguous_match";
export type Criticality = "critical" | "non_critical";
export type ReviewStatus = "pending" | "confirmed" | "rejected";
export type PositionReviewStatus = "needs_review" | "accepted" | "edited" | "excluded";

export interface Project {
  id: string;
  name: string;
  created_at: string;
  archived_at: string | null;
}

export interface DocumentSet {
  id: string;
  type: DocumentSetType;
  file_count: number;
  file_names: string[];
  sheet_count: number;
  created_at?: string;
}

export interface BoundingBox {
  page: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Sheet {
  id: string;
  document_set_id: string;
  page_number: number;
  code: string | null;
  section: string | null;
  mark: string | null;
  file_name: string;
}

export interface Position {
  id: string;
  sheet_id: string;
  name: string;
  mark: string | null;
  material: string | null;
  size: string | null;
  quantity: number | null;
  unit: string | null;
  confidence: number | null;
  bbox: BoundingBox | null;
  source_text: string | null;
  review_status: PositionReviewStatus;
}

export type PositionSummary = Pick<
  Position,
  | "id"
  | "mark"
  | "name"
  | "material"
  | "size"
  | "quantity"
  | "unit"
  | "sheet_id"
  | "bbox"
  | "source_text"
  | "confidence"
  | "review_status"
>;

export interface Job {
  id: string;
  status: JobStatus;
  progress: number;
  message: string;
  result: Record<string, unknown> | null;
}

export interface Discrepancy {
  id: string;
  project_id: string;
  type: DiscrepancyType;
  criticality: Criticality;
  status: ReviewStatus;
  field: string | null;
  expected: string | null;
  actual: string | null;
  left_position_id: string | null;
  right_position_id: string | null;
  left_position: PositionSummary | null;
  right_position: PositionSummary | null;
  sheet_id: string | null;
  bbox: BoundingBox | null;
  comment: string | null;
  match_method: "exact_mark" | "fuzzy_attributes" | "manual" | null;
  match_score: number | null;
  manual_pair_count: number;
  can_undo_resolution: boolean;
}

export interface ComparisonRun {
  id: string;
  left_document_set_id: string;
  right_document_set_id: string;
  created_at: string;
  finding_count: number;
}

export interface DiscrepancyCandidates {
  discrepancy_id: string;
  mark: string | null;
  left_positions: Position[];
  right_positions: Position[];
}

export interface ManualResolution {
  discrepancy: Discrepancy;
  findings: Discrepancy[];
}
