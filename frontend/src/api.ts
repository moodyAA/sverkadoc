import type {
  Discrepancy,
  DiscrepancyCandidates,
  DocumentSet,
  DocumentSetType,
  Job,
  ComparisonRun,
  ManualResolution,
  Position,
  PositionReviewStatus,
  Project,
  Sheet,
} from "./types";

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "/api/v1").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${apiBase}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...init?.headers,
    },
  });

  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const fallback = response.status === 413 && init?.body instanceof FormData
      ? "Комплект слишком большой. Уменьшите суммарный размер PDF и повторите загрузку."
      : "Не удалось выполнить запрос";
    const detail = Array.isArray(body?.detail)
      ? body.detail.map((item) => item.msg ?? "Некорректные данные").join(", ")
      : typeof body?.detail === "string"
        ? body.detail
        : fallback;
    throw new ApiError(detail, response.status);
  }

  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  listProjects: () => request<Project[]>("/projects"),
  createProject: (name: string) =>
    request<Project>("/projects", { method: "POST", body: JSON.stringify({ name }) }),
  renameProject: (id: string, name: string) =>
    request<Project>(`/projects/${id}`, { method: "PATCH", body: JSON.stringify({ name }) }),
  deleteProject: (id: string) => request<void>(`/projects/${id}`, { method: "DELETE" }),
  archiveProject: (id: string) => request<Project>(`/projects/${id}/archive`, { method: "POST" }),
  restoreProject: (id: string) => request<Project>(`/projects/${id}/restore`, { method: "POST" }),
  listDocumentSets: (projectId: string) => request<DocumentSet[]>(`/projects/${projectId}/document-sets`),
  deleteDocumentSet: (projectId: string, documentSetId: string) =>
    request<void>(`/projects/${projectId}/document-sets/${documentSetId}`, { method: "DELETE" }),
  listSheets: (projectId: string, params: URLSearchParams) =>
    request<Sheet[]>(`/projects/${projectId}/sheets?${params.toString()}`),
  updateSheet: (sheetId: string, patch: { code?: string | null; section?: string | null; mark?: string | null }) =>
    request<Sheet>(`/sheets/${sheetId}`, { method: "PATCH", body: JSON.stringify(patch) }),
  listPositions: (projectId: string, params: URLSearchParams) =>
    request<Position[]>(`/projects/${projectId}/positions?${params.toString()}`),
  updatePosition: (
    id: string,
    patch: {
      mark?: string | null;
      name?: string;
      material?: string | null;
      size?: string | null;
      quantity?: number | null;
      unit?: string | null;
      review_status?: PositionReviewStatus;
    },
  ) => request<Position>(`/positions/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  uploadDocumentSet: (projectId: string, type: DocumentSetType, files: File[]) => {
    const body = new FormData();
    body.set("type", type);
    files.forEach((file) => body.append("files", file));
    return request<Job>(`/projects/${projectId}/document-sets`, { method: "POST", body });
  },
  compare: (projectId: string, leftDocumentSetId: string, rightDocumentSetId: string) =>
    request<Job>(`/projects/${projectId}/comparisons`, {
      method: "POST",
      body: JSON.stringify({
        left_document_set_id: leftDocumentSetId,
        right_document_set_id: rightDocumentSetId,
      }),
    }),
  listComparisonRuns: (projectId: string) =>
    request<ComparisonRun[]>(`/projects/${projectId}/comparison-runs`),
  getJob: (jobId: string) => request<Job>(`/jobs/${jobId}`),
  listDiscrepancies: (projectId: string, params: URLSearchParams) =>
    request<Discrepancy[]>(`/projects/${projectId}/discrepancies?${params.toString()}`),
  getDiscrepancyCandidates: (id: string) =>
    request<DiscrepancyCandidates>(`/discrepancies/${id}/candidates`),
  resolveDiscrepancy: (id: string, leftPositionId: string, rightPositionId: string) =>
    request<ManualResolution>(`/discrepancies/${id}/resolve`, {
      method: "POST",
      body: JSON.stringify({ left_position_id: leftPositionId, right_position_id: rightPositionId }),
    }),
  undoDiscrepancyResolution: (id: string) =>
    request<ManualResolution>(`/discrepancies/${id}/undo-resolution`, { method: "POST" }),
  reviewDiscrepancy: (id: string, status: "pending" | "confirmed" | "rejected", comment: string | null) =>
    request<Discrepancy>(`/discrepancies/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status, comment }),
    }),
  sheetFileUrl: (sheetId: string) => `${apiBase}/sheets/${sheetId}/file`,
  protocolUrl: (projectId: string, format: "xlsx" | "pdf", runId?: string) =>
    `${apiBase}/projects/${projectId}/protocol?format=${format}${runId ? `&run_id=${encodeURIComponent(runId)}` : ""}`,
};
