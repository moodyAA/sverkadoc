import {
  FormEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { GlobalWorkerOptions, getDocument } from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "./api";
import type {
  ComparisonRun,
  Discrepancy,
  DocumentSetType,
  Job,
  Position,
  PositionReviewStatus,
  Project,
  Sheet,
} from "./types";

GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

const jobLabel: Record<Job["status"], string> = {
  queued: "В очереди",
  running: "Обработка",
  succeeded: "Готово",
  failed: "Ошибка",
};

const discrepancyLabel: Record<Discrepancy["type"], string> = {
  missing: "Отсутствует",
  extra: "Лишнее",
  parameter_mismatch: "Параметры не совпадают",
  ambiguous_match: "Неоднозначная пара",
};

const fieldLabel: Record<string, string> = {
  name: "наименование",
  material: "материал",
  size: "размеры",
  quantity: "количество",
  unit: "единица измерения",
};

function positionSummaryLabel(position: Discrepancy["left_position"]): string {
  if (!position) return "Нет позиции";
  return [position.mark, position.name].filter(Boolean).join(" · ") || "Позиция без марки";
}

function ErrorMessage({ error }: { error: unknown }) {
  const message =
    error instanceof Error ? error.message : "Произошла неизвестная ошибка";
  return (
    <p className="notice notice-error" role="alert">
      {message}
    </p>
  );
}

function EmptyState({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

function JobProgress({
  jobId,
  onComplete,
}: {
  jobId: string;
  onComplete: (job: Job) => void;
}) {
  const completedJobId = useRef<string | null>(null);
  const jobQuery = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.getJob(jobId),
    refetchInterval: (query) =>
      query.state.data?.status === "queued" ||
      query.state.data?.status === "running"
        ? 1000
        : false,
  });

  useEffect(() => {
    const job = jobQuery.data;
    if (
      job &&
      (job.status === "succeeded" || job.status === "failed") &&
      completedJobId.current !== job.id
    ) {
      completedJobId.current = job.id;
      onComplete(job);
    }
  }, [jobQuery.data, onComplete]);

  if (jobQuery.isError) return <ErrorMessage error={jobQuery.error} />;
  if (!jobQuery.data)
    return <p className="subtle">Получение статуса задачи…</p>;
  const job = jobQuery.data;
  return (
    <div className={`job job-${job.status}`} aria-live="polite">
      <div className="job-title">
        <strong>{jobLabel[job.status]}</strong>
        <span>{job.progress}%</span>
      </div>
      <progress value={job.progress} max="100">
        {job.progress}%
      </progress>
      <span>{job.message}</span>
    </div>
  );
}

function PositionReviewRow({
  position,
  sheet,
  projectId,
  onOpen,
}: {
  position: Position;
  sheet: Sheet | undefined;
  projectId: string;
  onOpen: () => void;
}) {
  const client = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [values, setValues] = useState({
    mark: position.mark ?? "",
    name: position.name,
    material: position.material ?? "",
    size: position.size ?? "",
    quantity: position.quantity === null ? "" : String(position.quantity),
    unit: position.unit ?? "",
  });
  const update = useMutation({
    mutationFn: (patch: Parameters<typeof api.updatePosition>[1]) => api.updatePosition(position.id, patch),
    onSuccess: () => {
      setEditing(false);
      void client.invalidateQueries({ queryKey: ["positions", projectId] });
    },
  });
  const confidence = position.confidence ?? 0;
  const reviewStatus = position.review_status ?? "needs_review";
  const save = () => {
    const parsedQuantity = values.quantity.trim() ? Number(values.quantity.replace(",", ".")) : null;
    if (parsedQuantity !== null && !Number.isFinite(parsedQuantity)) return;
    update.mutate({
      mark: values.mark.trim() || null,
      name: values.name.trim(),
      material: values.material.trim() || null,
      size: values.size.trim() || null,
      quantity: parsedQuantity,
      unit: values.unit.trim() || null,
      review_status: "edited",
    });
  };
  const setStatus = (status: PositionReviewStatus) => update.mutate({ review_status: status });
  const editField = (key: keyof typeof values, value: string) => setValues((current) => ({ ...current, [key]: value }));

  return (
    <li className={`position-review-row${reviewStatus === "excluded" ? " position-excluded" : ""}`}>
      <div className="position-review-heading">
        <strong>{position.mark || "Без марки"} · {position.name}</strong>
        <span className={`confidence ${confidence < 0.75 ? "confidence-low" : ""}`}>Уверенность {Math.round(confidence * 100)}%</span>
      </div>
      <p className="position-review-values">
        {[position.material, position.size, position.quantity !== null ? `${position.quantity} ${position.unit ?? ""}`.trim() : position.unit]
          .filter(Boolean).join(" · ") || "Параметры не извлечены"}
      </p>
      <div className="position-evidence">
        <span>Источник: {sheet?.file_name ?? "PDF"}, лист {sheet?.page_number ?? position.bbox?.page ?? "—"}</span>
        <code>{position.source_text || "Исходная строка не сохранена"}</code>
        {position.bbox && <small>Зона строки на листе: {Math.round(position.bbox.x * 100)}%, {Math.round(position.bbox.y * 100)}%</small>}
      </div>
      {reviewStatus === "excluded" ? (
        <div className="position-review-actions">
          <span className="status status-rejected">Исключена из сверки</span>
          <button type="button" className="secondary-button" disabled={update.isPending} onClick={() => setStatus("needs_review")}>Вернуть позицию</button>
          <button type="button" className="text-button" onClick={onOpen}>Открыть источник</button>
        </div>
      ) : editing ? (
        <div className="position-editor">
          <label>Марка<input value={values.mark} onChange={(event) => editField("mark", event.target.value)} /></label>
          <label>Наименование<input value={values.name} onChange={(event) => editField("name", event.target.value)} /></label>
          <label>Материал<input value={values.material} onChange={(event) => editField("material", event.target.value)} /></label>
          <label>Размеры<input value={values.size} onChange={(event) => editField("size", event.target.value)} /></label>
          <label>Количество<input inputMode="decimal" value={values.quantity} onChange={(event) => editField("quantity", event.target.value)} /></label>
          <label>Ед. изм.<input value={values.unit} onChange={(event) => editField("unit", event.target.value)} /></label>
          <div className="position-review-actions">
            <button type="button" disabled={!values.name.trim() || update.isPending} onClick={save}>{update.isPending ? "Сохраняем…" : "Сохранить исправление"}</button>
            <button type="button" className="secondary-button" disabled={update.isPending} onClick={() => setEditing(false)}>Отмена</button>
          </div>
        </div>
      ) : (
        <div className="position-review-actions">
          <button type="button" className="secondary-button" onClick={onOpen}>Открыть лист в PDF</button>
          <button type="button" className="secondary-button" onClick={() => setEditing(true)}>Исправить поля</button>
          {reviewStatus !== "accepted" && <button type="button" onClick={() => setStatus("accepted")} disabled={update.isPending}>Позиция верна</button>}
          <button type="button" className="text-button" onClick={() => setStatus("excluded")} disabled={update.isPending}>Исключить как ошибочную</button>
        </div>
      )}
      {update.isError && <ErrorMessage error={update.error} />}
      {update.isSuccess && !editing && <small className="position-update-success">Изменение сохранено для следующих запусков сверки.</small>}
    </li>
  );
}

function PositionReviewPanel({
  projectId,
  preferredSetId,
  onOpenPosition,
}: {
  projectId: string;
  preferredSetId: string;
  onOpenPosition: (position: Position, sheet: Sheet | undefined) => void;
}) {
  const documentSets = useQuery({
    queryKey: ["documentSets", projectId],
    queryFn: () => api.listDocumentSets(projectId),
  });
  const [selectedSetId, setSelectedSetId] = useState("");
  const orderedSets = useMemo(
    () => [...(documentSets.data ?? [])].sort((left, right) =>
      new Date(right.created_at ?? 0).getTime() - new Date(left.created_at ?? 0).getTime()
    ),
    [documentSets.data],
  );
  useEffect(() => {
    if (preferredSetId && orderedSets.some((item) => item.id === preferredSetId)) {
      setSelectedSetId(preferredSetId);
    }
  }, [orderedSets, preferredSetId]);
  useEffect(() => {
    if (!selectedSetId || !orderedSets.some((item) => item.id === selectedSetId)) {
      setSelectedSetId(orderedSets[0]?.id ?? "");
    }
  }, [orderedSets, selectedSetId]);
  const selectedSet = orderedSets.find((item) => item.id === selectedSetId);
  const positions = useQuery({
    queryKey: ["positions", projectId, selectedSetId],
    queryFn: () => {
      const params = new URLSearchParams();
      if (selectedSetId) params.set("document_set_id", selectedSetId);
      return api.listPositions(projectId, params);
    },
    enabled: Boolean(selectedSetId),
  });
  const sheets = useQuery({
    queryKey: ["sheets", projectId, selectedSetId],
    queryFn: () => api.listSheets(projectId, new URLSearchParams({ document_set_id: selectedSetId })),
    enabled: Boolean(selectedSetId),
  });
  const sheetById = new Map((sheets.data ?? []).map((sheet) => [sheet.id, sheet]));
  const visiblePositions = (positions.data ?? []).filter((item) => item.review_status !== "excluded");
  const excludedPositions = (positions.data ?? []).filter((item) => item.review_status === "excluded");
  const needsReviewCount = visiblePositions.filter((item) => item.review_status === "needs_review" || (item.confidence ?? 0) < 0.75).length;

  return (
    <section className="panel extraction-report" aria-labelledby="position-review-title">
      <div className="report-heading">
        <div>
          <p className="eyebrow">Шаг 2</p>
          <strong id="position-review-title">Позиции и извлечение</strong>
          <span>Проверка необязательна для каждой строки. Исправьте спорные позиции; исключённые не попадут в сверку.</span>
        </div>
        {selectedSet && <span className="report-state">{selectedSet.type === "PD" ? "ПД / КР" : "РД / КЖ"}</span>}
      </div>
      {documentSets.isError && <ErrorMessage error={documentSets.error} />}
      {documentSets.data && documentSets.data.length > 0 && (
        <label className="position-set-picker">
          Комплект для проверки
          <select value={selectedSetId} onChange={(event) => setSelectedSetId(event.target.value)}>
            {orderedSets.map((item) => (
              <option key={item.id} value={item.id}>
                {item.type === "PD" ? "ПД / КР" : "РД / КЖ"} · {item.file_count} файл(а) · {item.created_at ? new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeStyle: "short" }).format(new Date(item.created_at)) : "дата неизвестна"}
              </option>
            ))}
          </select>
        </label>
      )}
      {documentSets.isLoading && <p className="subtle">Загружаем сохранённые комплекты…</p>}
      {documentSets.data?.length === 0 && !documentSets.isLoading && <EmptyState>Сначала загрузите комплект PDF.</EmptyState>}
      {selectedSet && (
        <dl className="report-metrics">
          <div><dt>Листов</dt><dd>{selectedSet.sheet_count}</dd></div>
          <div><dt>Позиции</dt><dd>{positions.isLoading ? "…" : visiblePositions.length}</dd></div>
          <div><dt>На проверку</dt><dd>{positions.isLoading ? "…" : needsReviewCount}</dd></div>
        </dl>
      )}
      {positions.isError && <ErrorMessage error={positions.error} />}
      {positions.isLoading && <p className="report-note">Загружаем сохранённые позиции…</p>}
      {positions.data?.length === 0 && !positions.isLoading && <EmptyState>В комплекте нет извлечённых позиций.</EmptyState>}
      {visiblePositions.length > 0 && (
        <details className="position-review" open>
          <summary>Позиции для сверки ({visiblePositions.length})</summary>
          <p className="report-note">Исправления и решения сохраняются в проекте и останутся после перезагрузки.</p>
          <ul className="position-review-list">
            {visiblePositions.map((item) => <PositionReviewRow key={item.id} position={item} sheet={sheetById.get(item.sheet_id)} projectId={projectId} onOpen={() => onOpenPosition(item, sheetById.get(item.sheet_id))} />)}
          </ul>
        </details>
      )}
      {excludedPositions.length > 0 && (
        <details className="position-review position-excluded-section">
          <summary>Исключённые позиции ({excludedPositions.length})</summary>
          <p className="report-note">Исключённые позиции не участвуют в сверке. Их можно вернуть в список.</p>
          <ul className="position-review-list">
            {excludedPositions.map((item) => (
              <PositionReviewRow key={item.id} position={item} sheet={sheetById.get(item.sheet_id)} projectId={projectId} onOpen={() => onOpenPosition(item, sheetById.get(item.sheet_id))} />
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function ProjectSidebar({
  selected,
  onSelect,
}: {
  selected: Project | null;
  onSelect: (project: Project | null) => void;
}) {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [projectFilter, setProjectFilter] = useState<"active" | "archived">("active");
  const [openMenuProjectId, setOpenMenuProjectId] = useState<string | null>(null);
  const [renameProjectId, setRenameProjectId] = useState<string | null>(null);
  const [renameName, setRenameName] = useState("");
  const [deleteProjectId, setDeleteProjectId] = useState<string | null>(null);
  const projectMenuRef = useRef<HTMLDivElement>(null);
  const projectMenuTriggerRef = useRef<HTMLButtonElement>(null);
  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: api.listProjects,
  });
  const createProject = useMutation({
    mutationFn: api.createProject,
    onSuccess: async (project) => {
      await client.invalidateQueries({ queryKey: ["projects"] });
      onSelect(project);
      setName("");
    },
  });
  const deleteProject = useMutation({
    mutationFn: (projectId: string) => api.deleteProject(projectId),
    onSuccess: async (_, projectId) => {
      await client.invalidateQueries({ queryKey: ["projects"] });
      setDeleteProjectId(null);
      if (selected?.id === projectId) onSelect(null);
    },
  });
  const renameProject = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => api.renameProject(id, name),
    onSuccess: async (project) => {
      await client.invalidateQueries({ queryKey: ["projects"] });
      if (selected?.id === project.id) onSelect(project);
      setRenameProjectId(null);
      setRenameName("");
    },
  });
  const archiveProject = useMutation({
    mutationFn: (projectId: string) => api.archiveProject(projectId),
    onSuccess: async (project) => {
      await client.invalidateQueries({ queryKey: ["projects"] });
      if (selected?.id === project.id) onSelect(null);
    },
  });
  const restoreProject = useMutation({
    mutationFn: (projectId: string) => api.restoreProject(projectId),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["projects"] }),
  });
  const visibleProjects = (projects.data ?? []).filter((project) =>
    projectFilter === "archived" ? Boolean(project.archived_at) : !project.archived_at
  );

  useEffect(() => {
    if (!openMenuProjectId) return;
    projectMenuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpenMenuProjectId(null);
        projectMenuTriggerRef.current?.focus();
      }
    };
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (projectMenuRef.current && !projectMenuRef.current.contains(event.target as Node)) {
        setOpenMenuProjectId(null);
      }
    };
    const closeOnFocusOutside = (event: FocusEvent) => {
      if (projectMenuRef.current && !projectMenuRef.current.contains(event.target as Node)) {
        setOpenMenuProjectId(null);
      }
    };
    document.addEventListener("keydown", closeOnEscape);
    document.addEventListener("mousedown", closeOnOutsideClick);
    document.addEventListener("focusin", closeOnFocusOutside);
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
      document.removeEventListener("mousedown", closeOnOutsideClick);
      document.removeEventListener("focusin", closeOnFocusOutside);
    };
  }, [openMenuProjectId]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed) createProject.mutate(trimmed);
  }

  function beginRename(project: Project) {
    renameProject.reset();
    setDeleteProjectId(null);
    setRenameProjectId(project.id);
    setRenameName(project.name);
  }

  function submitRename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = renameName.trim();
    if (renameProjectId && trimmed && trimmed.length <= 120) {
      renameProject.mutate({ id: renameProjectId, name: trimmed });
    }
  }

  return (
    <aside className="sidebar" aria-label="Проекты">
      <div>
        <p className="eyebrow">СверкаДок</p>
        <h1>Проверка ПД и РД</h1>
      </div>
      <form className="new-project" onSubmit={submit}>
        <label htmlFor="project-name">Новый проект</label>
        <input
          id="project-name"
          value={name}
          maxLength={120}
          onChange={(event) => setName(event.target.value)}
          placeholder="Например, ЖК Северный"
          required
        />
        <button type="submit" disabled={createProject.isPending}>
          {createProject.isPending ? "Создаём…" : "Создать проект"}
        </button>
        {createProject.isError && <ErrorMessage error={createProject.error} />}
      </form>
      <nav className="project-list" aria-label="Список проектов">
        <label className="project-filter">
          Проекты
          <select value={projectFilter} onChange={(event) => setProjectFilter(event.target.value as "active" | "archived")}>
            <option value="active">Активные</option>
            <option value="archived">Архив</option>
          </select>
        </label>
        {projects.isLoading && <p className="subtle">Загрузка проектов…</p>}
        {projects.isError && <ErrorMessage error={projects.error} />}
        {visibleProjects.length === 0 && (
          <EmptyState>{projectFilter === "archived" ? "Архив пуст." : "Активных проектов пока нет."}</EmptyState>
        )}
        {visibleProjects.map((project) => (
          <div className="project-row" key={project.id}>
            <div className="project-menu-anchor" ref={openMenuProjectId === project.id ? projectMenuRef : undefined}>
              <button
                type="button"
                className="project-menu-trigger"
                ref={openMenuProjectId === project.id ? projectMenuTriggerRef : undefined}
                aria-label={`Действия проекта «${project.name}»`}
                aria-haspopup="menu"
                aria-expanded={openMenuProjectId === project.id}
                onClick={() => setOpenMenuProjectId((current) => current === project.id ? null : project.id)}
              >
                <span aria-hidden="true">•••</span>
              </button>
              {openMenuProjectId === project.id && (
                <div
                  className="project-menu"
                  role="menu"
                  aria-label={`Действия проекта «${project.name}»`}
                  onKeyDown={(event) => {
                    const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
                    const currentIndex = items.indexOf(document.activeElement as HTMLButtonElement);
                    if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Home" || event.key === "End") {
                      event.preventDefault();
                      const nextIndex = event.key === "Home"
                        ? 0
                        : event.key === "End"
                        ? items.length - 1
                        : (currentIndex + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
                      items[nextIndex]?.focus();
                    }
                  }}
                >
                  <button type="button" role="menuitem" onClick={() => {
                    setOpenMenuProjectId(null);
                    beginRename(project);
                  }}>
                    Переименовать проект
                  </button>
                  <button type="button" role="menuitem" onClick={() => {
                    if (project.archived_at) restoreProject.mutate(project.id);
                    else archiveProject.mutate(project.id);
                    setOpenMenuProjectId(null);
                  }}>
                    {project.archived_at ? "Восстановить проект" : "Архивировать проект"}
                  </button>
                  <button type="button" role="menuitem" className="menu-danger" onClick={() => {
                    setOpenMenuProjectId(null);
                    setRenameProjectId(null);
                    setRenameName("");
                    setDeleteProjectId(project.id);
                  }}>
                    Удалить проект
                  </button>
                </div>
              )}
            </div>
            <button
              className={
                selected?.id === project.id ? "project active" : "project"
              }
              onClick={() => onSelect(project)}
            >
              <span>{project.name}</span>
              <small>
                {new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium" }).format(
                  new Date(project.created_at)
                )}
              </small>
            </button>
            {renameProjectId === project.id && (
              <form className="project-action-panel" onSubmit={submitRename}>
                <label htmlFor={`rename-project-${project.id}`}>Новое название проекта</label>
                <input
                  id={`rename-project-${project.id}`}
                  value={renameName}
                  maxLength={120}
                  autoFocus
                  required
                  onChange={(event) => setRenameName(event.target.value)}
                />
                <div className="project-action-buttons">
                  <button type="submit" disabled={!renameName.trim() || renameProject.isPending}>
                    {renameProject.isPending ? "Сохраняем…" : "Сохранить"}
                  </button>
                  <button type="button" className="secondary-button" disabled={renameProject.isPending} onClick={() => {
                    setRenameProjectId(null);
                    setRenameName("");
                    renameProject.reset();
                  }}>
                    Отмена
                  </button>
                </div>
                {renameProject.isError && <ErrorMessage error={renameProject.error} />}
              </form>
            )}
            {deleteProjectId === project.id && (
              <div className="project-action-panel" role="group" aria-label={`Подтверждение удаления проекта «${project.name}»`}>
                <p>Удалить «{project.name}» со всеми PDF и результатами? Отменить это действие нельзя.</p>
                <div className="project-action-buttons">
                  <button type="button" className="menu-danger-action" disabled={deleteProject.isPending} onClick={() => deleteProject.mutate(project.id)}>
                    {deleteProject.isPending ? "Удаляем…" : "Удалить проект"}
                  </button>
                  <button type="button" className="secondary-button" disabled={deleteProject.isPending} onClick={() => setDeleteProjectId(null)}>
                    Отмена
                  </button>
                </div>
              </div>
            )}
          </div>
        ))}
      </nav>
      {archiveProject.isError && <ErrorMessage error={archiveProject.error} />}
      {renameProject.isError && <ErrorMessage error={renameProject.error} />}
      {restoreProject.isError && <ErrorMessage error={restoreProject.error} />}
      {deleteProject.isError && <ErrorMessage error={deleteProject.error} />}
    </aside>
  );
}

function UploadPanel({ projectId, onProcessedSet }: { projectId: string; onProcessedSet: (documentSetId: string) => void }) {
  const client = useQueryClient();
  const [type, setType] = useState<DocumentSetType>("PD");
  const [files, setFiles] = useState<File[]>([]);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [fileError, setFileError] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const upload = useMutation({
    mutationFn: () => api.uploadDocumentSet(projectId, type, files),
    onSuccess: (job) => setJobId(job.id),
  });
  const finish = useCallback((job: Job) => {
    if (job.status === "succeeded") {
      setFiles([]);
      setFileInputKey((value) => value + 1);
      const documentSetId = job.result?.document_set_id;
      if (typeof documentSetId === "string") onProcessedSet(documentSetId);
    }
    void client.invalidateQueries({ queryKey: ["documentSets", projectId] });
    void client.invalidateQueries({ queryKey: ["sheets", projectId] });
    void client.invalidateQueries({ queryKey: ["allSheets", projectId] });
    void client.invalidateQueries({ queryKey: ["positions", projectId] });
  }, [client, onProcessedSet, projectId]);
  const addFiles = (incoming: File[]) => {
    const pdfFiles = incoming.filter((file) => file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf"));
    setFileError(pdfFiles.length === incoming.length ? "" : "Можно добавить только PDF-файлы.");
    setFiles((current) => {
      const merged = [...current];
      for (const file of pdfFiles) {
        if (!merged.some((item) => item.name === file.name && item.size === file.size && item.lastModified === file.lastModified)) merged.push(file);
      }
      return merged;
    });
  };

  return (
    <section className="panel upload-panel" aria-labelledby="upload-title">
      <div>
        <p className="eyebrow">Шаг 1</p>
        <h2 id="upload-title">Загрузите комплект</h2>
      </div>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (files.length) {
            setJobId(null);
            upload.mutate();
          }
        }}
      >
        <fieldset>
          <legend>Тип документации</legend>
          <label>
            <input
              type="radio"
              name="doc-type"
              checked={type === "PD"}
              onChange={() => setType("PD")}
            />{" "}
            ПД / КР
          </label>
          <label>
            <input
              type="radio"
              name="doc-type"
              checked={type === "RD"}
              onChange={() => setType("RD")}
            />{" "}
            РД / КЖ
          </label>
        </fieldset>
        <p className="upload-context">Сейчас добавляется комплект <strong>{type === "PD" ? "ПД / КР" : "РД / КЖ"}</strong>. Сначала выберите нужный тип, затем добавьте все PDF этого комплекта.</p>
        <div
          className={`file-dropzone${isDragging ? " file-dropzone-active" : ""}`}
          aria-label="Добавить PDF-файлы в комплект"
          onDragOver={(event) => { event.preventDefault(); setIsDragging(true); }}
          onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setIsDragging(false); }}
          onDrop={(event) => { event.preventDefault(); setIsDragging(false); addFiles(Array.from(event.dataTransfer.files)); }}
        >
          <strong>Добавьте PDF-файлы</strong>
          <span>Перетащите сюда или выберите на компьютере</span>
          <input
            key={fileInputKey}
            id="pdf-files"
            type="file"
            accept="application/pdf,.pdf"
            multiple
            className="sr-only"
            onChange={(event) => { addFiles(Array.from(event.target.files ?? [])); event.currentTarget.value = ""; }}
          />
          <label className="browse-files" htmlFor="pdf-files">Выбрать PDF-файлы</label>
        </div>
        {fileError && <p className="notice notice-error" role="alert">{fileError}</p>}
        {files.length > 0 && (
          <div className="selected-files">
            <div className="selected-files-heading"><strong>Файлы комплекта ({files.length})</strong><button type="button" className="text-button" aria-label="Очистить список файлов" onClick={() => { setFiles([]); setFileError(""); }}>Очистить всё</button></div>
            <ul>{files.map((file, index) => (
              <li key={`${file.name}-${file.size}-${file.lastModified}`}><span title={file.name}>{file.name}<small>{(file.size / 1024 / 1024).toFixed(1)} МБ</small></span><button type="button" className="remove-file" aria-label={`Удалить файл ${file.name}`} onClick={() => setFiles((current) => current.filter((_, fileIndex) => fileIndex !== index))}>×</button></li>
            ))}</ul>
          </div>
        )}
        <button type="submit" disabled={files.length === 0 || upload.isPending}>
          {upload.isPending ? "Загружаем…" : files.length ? `Загрузить ${files.length} ${files.length === 1 ? "файл" : "файла"} и обработать` : "Выберите PDF для загрузки"}
        </button>
        {upload.isError && <ErrorMessage error={upload.error} />}
      </form>
      {jobId && <JobProgress jobId={jobId} onComplete={finish} />}
    </section>
  );
}

function SheetRegistry({
  projectId,
  onPickSheet,
}: {
  projectId: string;
  onPickSheet: (sheet: Sheet) => void;
}) {
  const [query, setQuery] = useState("");
  const [section, setSection] = useState("");
  const params = useMemo(() => {
    const value = new URLSearchParams();
    if (query) value.set("query", query);
    if (section) value.set("section", section);
    return value;
  }, [query, section]);
  const sheets = useQuery({
    queryKey: ["sheets", projectId, params.toString()],
    queryFn: () => api.listSheets(projectId, params),
  });
  return (
    <section className="panel registry" aria-labelledby="registry-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Реестр</p>
          <h2 id="registry-title">Реестр листов</h2>
          <p className="subtle">Шифр, раздел и марка берутся из штампа листа. Если поле не распознано однозначно, оно остаётся пустым.</p>
        </div>
      </div>
      <div className="filters">
        <label>
          Поиск
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Шифр, марка, имя файла"
          />
        </label>
        <label>
          Раздел
          <input
            value={section}
            onChange={(event) => setSection(event.target.value)}
            placeholder="КЖ"
          />
        </label>
      </div>
      {sheets.isLoading && <p className="subtle">Загрузка реестра…</p>}
      {sheets.isError && <ErrorMessage error={sheets.error} />}
      {sheets.data?.length === 0 && (
        <EmptyState>После обработки PDF здесь появятся листы.</EmptyState>
      )}
      {sheets.data && sheets.data.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Лист</th>
                <th>Шифр</th>
                <th>Раздел</th>
                <th>Марка</th>
                <th>Файл</th>
              </tr>
            </thead>
            <tbody>
              {sheets.data.map((sheet) => (
                <tr key={sheet.id}>
                  <td>
                    <button
                      className="table-button"
                      onClick={() => onPickSheet(sheet)}
                    >
                      № {sheet.page_number}
                    </button>
                  </td>
                  <td>{sheet.code ?? "—"}</td>
                  <td>{sheet.section ?? "—"}</td>
                  <td>{sheet.mark ?? "—"}</td>
                  <td>{sheet.file_name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function DiscrepancyPanel({
  projectId,
  onSelect,
  onOpenCandidate,
  selectedRunId,
  onRunChange,
}: {
  projectId: string;
  onSelect: (item: Discrepancy) => void;
  onOpenCandidate: (position: Position, side: "left" | "right") => void;
  selectedRunId: string;
  onRunChange: (runId: string) => void;
}) {
  const client = useQueryClient();
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const [order, setOrder] = useState<"criticality" | "type">("criticality");
  const [comments, setComments] = useState<Record<string, string>>({});
  const [openCandidatesId, setOpenCandidatesId] = useState<string | null>(null);
  const runs = useQuery({
    queryKey: ["comparisonRuns", projectId],
    queryFn: () => api.listComparisonRuns(projectId),
  });
  const documentSets = useQuery({
    queryKey: ["documentSets", projectId],
    queryFn: () => api.listDocumentSets(projectId),
  });
  const documentSetById = new Map((documentSets.data ?? []).map((set) => [set.id, set]));
  const formatDate = (value: string) => new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(new Date(value));
  const runLabel = (run: ComparisonRun, index: number) => {
    const date = formatDate(run.created_at);
    const count = run.finding_count;
    const remainder100 = count % 100;
    const remainder10 = count % 10;
    const word = remainder100 >= 11 && remainder100 <= 14
      ? "результатов"
      : remainder10 === 1
      ? "результат"
      : remainder10 >= 2 && remainder10 <= 4
      ? "результата"
      : "результатов";
    return `Запуск ${index + 1} · ${date} · ${count} ${word}`;
  };
  const selectedRun = runs.data?.find((run) => run.id === selectedRunId);
  const runDetails = (run: ComparisonRun) => {
    const pd = documentSetById.get(run.left_document_set_id);
    const rd = documentSetById.get(run.right_document_set_id);
    const fileCount = (count: number) => {
      const remainder100 = count % 100;
      const remainder10 = count % 10;
      const word = remainder100 >= 11 && remainder100 <= 14
        ? "файлов"
        : remainder10 === 1
        ? "файл"
        : remainder10 >= 2 && remainder10 <= 4
        ? "файла"
        : "файлов";
      return `${count} ${word}`;
    };
    const setLabel = (type: "ПД / КР" | "РД / КЖ", set: typeof pd) => set
      ? `${type}: ${fileCount(set.file_count)}, добавлен ${formatDate(set.created_at ?? run.created_at)}`
      : `${type}: комплект недоступен`;
    return `${setLabel("ПД / КР", pd)} → ${setLabel("РД / КЖ", rd)}`;
  };
  useEffect(() => {
    if (!selectedRunId && runs.data?.length) onRunChange(runs.data[0].id);
    if (selectedRunId && runs.data && !runs.data.some((run) => run.id === selectedRunId)) {
      onRunChange(runs.data[0]?.id ?? "");
    }
  }, [runs.data, selectedRunId]);
  const params = useMemo(() => {
    const value = new URLSearchParams();
    if (type) value.set("type", type);
    if (status) value.set("status", status);
    if (selectedRunId) value.set("run_id", selectedRunId);
    return value;
  }, [type, status, selectedRunId]);
  const discrepancies = useQuery({
    queryKey: ["discrepancies", projectId, params.toString()],
    queryFn: () => api.listDiscrepancies(projectId, params),
    enabled: Boolean(selectedRunId),
  });
  const review = useMutation({
    mutationFn: ({ id, reviewStatus, comment }: {
      id: string;
      reviewStatus: "pending" | "confirmed" | "rejected";
      comment: string;
    }) => api.reviewDiscrepancy(id, reviewStatus, comment.trim() || null),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: ["discrepancies", projectId] }),
  });
  const items = useMemo(
    () =>
      [...(discrepancies.data ?? [])].sort((left, right) => {
        if (order === "criticality")
          return (
            Number(right.criticality === "critical") -
            Number(left.criticality === "critical")
          );
        return discrepancyLabel[left.type].localeCompare(
          discrepancyLabel[right.type],
          "ru"
        );
      }),
    [discrepancies.data, order]
  );

  return (
    <section
      className="panel discrepancies"
      aria-labelledby="discrepancy-title"
    >
      <div className="section-heading">
        <div>
          <p className="eyebrow">Шаг 4</p>
          <h2 id="discrepancy-title">Расхождения</h2>
          <p className="comparison-help">
            Выберите строку, чтобы открыть лист и принять решение. Здесь показаны результаты выбранного запуска.
          </p>
        </div>
        <span className="count">{items.length}</span>
      </div>
      <div className="filters three">
        <label>
          Результаты сверки
          <select aria-label="Выбранный запуск сверки" value={selectedRunId} onChange={(event) => onRunChange(event.target.value)}>
            {(runs.data ?? []).map((run, index) => (
              <option key={run.id} value={run.id}>
                {runLabel(run, index)}
              </option>
            ))}
          </select>
          <small className="history-help">Список переключает просмотр уже выполненных сверок. Чтобы запустить новую, выберите комплекты и нажмите «Сверить комплекты» в шаге 3.</small>
          {selectedRun && <small className="selected-run-details">Сравнивались комплекты: {runDetails(selectedRun)}</small>}
        </label>
        <label>
          Тип
          <select
            value={type}
            onChange={(event) => setType(event.target.value)}
          >
            <option value="">Все</option>
            {Object.entries(discrepancyLabel).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Статус
          <select
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          >
            <option value="">Все</option>
            <option value="pending">На проверке</option>
            <option value="confirmed">Подтверждено</option>
            <option value="rejected">Отклонено</option>
          </select>
        </label>
        <label>
          Сортировка
          <select
            value={order}
            onChange={(event) =>
              setOrder(event.target.value as "criticality" | "type")
            }
          >
            <option value="criticality">По критичности</option>
            <option value="type">По типу</option>
          </select>
        </label>
      </div>
      {runs.isError && <ErrorMessage error={runs.error} />}
      {runs.data?.length === 0 && !runs.isLoading && (
        <EmptyState>Сначала загрузите комплекты и запустите сверку.</EmptyState>
      )}
      {discrepancies.isLoading && <p className="subtle">Ищем расхождения…</p>}
      {discrepancies.isError && <ErrorMessage error={discrepancies.error} />}
      {items.length === 0 && !discrepancies.isLoading && (
        <EmptyState>
          После запуска сверки здесь появятся расхождения.
        </EmptyState>
      )}
      <ul className="discrepancy-list">
        {items.map((item) => (
          <li
            key={item.id}
            className={item.criticality === "critical" ? "critical" : ""}
          >
            <button
              className="discrepancy-content"
              onClick={() => onSelect(item)}
            >
              <span className="badge">{discrepancyLabel[item.type]}</span>
              <strong>
                {item.field
                  ? "Параметр отличается"
                  : item.type === "missing"
                  ? "Позиция ПД отсутствует в РД"
                  : item.type === "extra"
                  ? "Позиция есть только в РД"
              : "Повтор марки — проверьте группу"}
              </strong>
              <div className="comparison-direction">
                <div className={`comparison-side${item.left_position ? "" : " empty"}`}>
                    <span className="side-label">ПД</span>
                  <span className="side-value">
                    {positionSummaryLabel(item.left_position)}
                  </span>
                </div>
                <span className="comparison-arrow" aria-hidden="true">→</span>
                <div className={`comparison-side${item.right_position ? "" : " empty"}`}>
                    <span className="side-label">РД</span>
                  <span className="side-value">
                    {positionSummaryLabel(item.right_position)}
                  </span>
                </div>
              </div>
              {item.field && (
                <span className="comparison-field-value">
                  {fieldLabel[item.field] ?? item.field}: {item.expected ?? "—"} → {item.actual ?? "—"}
                </span>
              )}
              {item.type === "ambiguous_match" && (
                <span className="comparison-hint">Марка встречается несколько раз. Выберите соответствующую позицию из каждой стороны.</span>
              )}
              {(item.match_method || item.match_score !== null) && (
                <span className="match-explanation">
                  {item.match_method === "exact_mark" ? "Пара найдена по точной марке" :
                    item.match_method === "fuzzy_attributes" ? "Пара найдена по сходству характеристик" :
                    item.match_method === "manual" ? "Пара сопоставлена инспектором" : "Способ сопоставления не указан"}
                  {item.match_score !== null && ` · оценка пары ${Math.round(item.match_score * 100)}%`}
                </span>
              )}
            </button>
            {(item.left_position?.source_text || item.right_position?.source_text) && (
              <details className="comparison-source-details">
                <summary>Исходные строки из PDF</summary>
                {item.left_position?.source_text && <div><strong>ПД · лист {item.left_position.bbox?.page ?? "—"}</strong><code>{item.left_position.source_text}</code></div>}
                {item.right_position?.source_text && <div><strong>РД · лист {item.right_position.bbox?.page ?? "—"}</strong><code>{item.right_position.source_text}</code></div>}
              </details>
            )}
            {item.type === "ambiguous_match" && (item.status === "pending" || item.manual_pair_count > 0) && (
              <AmbiguousResolution
                discrepancy={item}
                onOpenCandidate={onOpenCandidate}
                expanded={openCandidatesId === item.id}
                onToggle={() => setOpenCandidatesId((current) => current === item.id ? null : item.id)}
                onResolved={() => {
                  setOpenCandidatesId(null);
                  void client.invalidateQueries({ queryKey: ["discrepancies", projectId] });
                }}
                onChanged={() => {
                  void client.invalidateQueries({ queryKey: ["discrepancies", projectId] });
                }}
                onUndo={() => {
                  setOpenCandidatesId(item.id);
                  void client.invalidateQueries({ queryKey: ["discrepancies", projectId] });
                }}
              />
            )}
            <div className="review-actions">
              <span className={`status status-${item.status}`}>
                {item.status === "pending"
                  ? "На проверке"
                  : item.status === "confirmed"
                  ? "Подтверждено"
                  : "Отклонено"}
              </span>
              {item.status === "pending" && item.type !== "ambiguous_match" && (
                <div className="review-form">
                  <label className="sr-only" htmlFor={`comment-${item.id}`}>
                    Комментарий к решению
                  </label>
                  <input
                    id={`comment-${item.id}`}
                    aria-label="Комментарий к решению"
                    value={comments[item.id] ?? ""}
                    maxLength={2000}
                    onChange={(event) =>
                      setComments((current) => ({
                        ...current,
                        [item.id]: event.target.value,
                      }))
                    }
                    placeholder="Комментарий к решению"
                  />
                  <button
                    aria-label="Подтвердить расхождение"
                    title="Подтвердить расхождение"
                    className="icon-button approve"
                    disabled={review.isPending}
                    onClick={() =>
                      review.mutate({
                        id: item.id,
                        reviewStatus: "confirmed",
                        comment: comments[item.id] ?? "",
                      })
                    }
                  >
                    <span aria-hidden="true">✓</span>
                    <span className="button-text">Подтвердить</span>
                  </button>
                  <button
                    aria-label="Отклонить расхождение"
                    title="Отклонить расхождение"
                    className="icon-button reject"
                    disabled={review.isPending}
                    onClick={() =>
                      review.mutate({
                        id: item.id,
                        reviewStatus: "rejected",
                        comment: comments[item.id] ?? "",
                      })
                    }
                  >
                    <span aria-hidden="true">×</span>
                    <span className="button-text">Отклонить</span>
                  </button>
                </div>
              )}
              {item.status !== "pending" && item.type !== "ambiguous_match" && (
                <button
                  type="button"
                  className="secondary-button"
                  aria-label="Вернуть расхождение на проверку"
                  disabled={review.isPending}
                  onClick={() => review.mutate({ id: item.id, reviewStatus: "pending", comment: "" })}
                >
                  Вернуть на проверку
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
      {review.isError && <ErrorMessage error={review.error} />}
    </section>
  );
}

function AmbiguousResolution({
  discrepancy,
  expanded,
  onToggle,
  onOpenCandidate,
  onResolved,
  onChanged,
  onUndo,
}: {
  discrepancy: Discrepancy;
  expanded: boolean;
  onToggle: () => void;
  onOpenCandidate: (position: Position, side: "left" | "right") => void;
  onResolved: () => void;
  onChanged: () => void;
  onUndo: () => void;
}) {
  const [leftId, setLeftId] = useState("");
  const [rightId, setRightId] = useState("");
  const [resolution, setResolution] = useState<Discrepancy[]>([]);
  const [morePairs, setMorePairs] = useState(false);
  const candidates = useQuery({
    queryKey: ["discrepancyCandidates", discrepancy.id],
    queryFn: () => api.getDiscrepancyCandidates(discrepancy.id),
    enabled: expanded,
  });
  useEffect(() => {
    if (!candidates.data) return;
    setLeftId((current) =>
      candidates.data.left_positions.some((position) => position.id === current)
        ? current
        : candidates.data.left_positions[0]?.id || ""
    );
    setRightId((current) =>
      candidates.data.right_positions.some((position) => position.id === current)
        ? current
        : candidates.data.right_positions[0]?.id || ""
    );
  }, [candidates.data]);
  const resolve = useMutation({
    mutationFn: () => api.resolveDiscrepancy(discrepancy.id, leftId, rightId),
    onSuccess: (result) => {
      setResolution(result.findings);
      setMorePairs(result.discrepancy.status === "pending");
      onChanged();
    },
  });
  const undo = useMutation({
    mutationFn: () => api.undoDiscrepancyResolution(discrepancy.id),
    onSuccess: async () => {
      setResolution([]);
      setMorePairs(false);
      setLeftId("");
      setRightId("");
      resolve.reset();
      await candidates.refetch();
      onUndo();
    },
  });
  const summary = (position: Position) =>
    [position.mark, position.name, position.material, position.size,
      position.quantity !== null ? `${position.quantity} ${position.unit ?? ""}`.trim() : position.unit]
      .filter(Boolean)
      .join(" · ");

  return (
    <div className="ambiguity-resolution">
      <div className="ambiguity-actions">
        {discrepancy.status === "pending" && (
          <button type="button" className="secondary-button" onClick={onToggle}>
            {expanded ? "Скрыть варианты" : discrepancy.manual_pair_count > 0 ? "Выбрать следующую пару" : "Выбрать соответствующие позиции"}
          </button>
        )}
        {discrepancy.manual_pair_count > 0 && (
          <button
            type="button"
            className="secondary-button"
            disabled={undo.isPending || !discrepancy.can_undo_resolution}
            onClick={() => undo.mutate()}
          >
            {undo.isPending ? "Возвращаем пару…" : "Изменить последнюю пару"}
          </button>
        )}
      </div>
      {discrepancy.manual_pair_count > 0 && !discrepancy.can_undo_resolution && (
        <p className="comparison-hint" role="status">Чтобы изменить пару, сначала верните созданные ею расхождения на проверку.</p>
      )}
      {discrepancy.status === "confirmed" && discrepancy.can_undo_resolution && !expanded && (
        <p className="comparison-hint">Если пара была выбрана неверно, отмените последнюю и выберите позиции заново.</p>
      )}
      {undo.isError && <ErrorMessage error={undo.error} />}
      {expanded && (
        <div className="candidate-picker">
          {candidates.isLoading && <p className="subtle">Загружаем варианты…</p>}
          {candidates.isError && <ErrorMessage error={candidates.error} />}
          {candidates.data && (
            <>
              {discrepancy.manual_pair_count > 0 && !resolve.isSuccess && (
                <p className="comparison-hint candidate-picker-help">Сначала проверьте позиции ПД и РД. Выбор сохранится только после нажатия «Сравнить выбранную пару».</p>
              )}
              <div className="candidate-choice">
                <label>
                  Позиция в ПД
                  <select value={leftId} onChange={(event) => setLeftId(event.target.value)}>
                    {candidates.data.left_positions.map((position) => (
                      <option key={position.id} value={position.id}>
                        {summary(position)} · лист {position.bbox?.page ?? "—"}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={!leftId}
                  onClick={() => {
                    const candidate = candidates.data.left_positions.find((position) => position.id === leftId);
                    if (candidate) onOpenCandidate(candidate, "left");
                  }}
                >
                  Открыть выбранную позицию ПД
                </button>
              </div>
              <div className="candidate-choice">
                <label>
                  Позиция в РД
                  <select value={rightId} onChange={(event) => setRightId(event.target.value)}>
                    {candidates.data.right_positions.map((position) => (
                      <option key={position.id} value={position.id}>
                        {summary(position)} · лист {position.bbox?.page ?? "—"}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  className="secondary-button"
                  disabled={!rightId}
                  onClick={() => {
                    const candidate = candidates.data.right_positions.find((position) => position.id === rightId);
                    if (candidate) onOpenCandidate(candidate, "right");
                  }}
                >
                  Открыть выбранную позицию РД
                </button>
              </div>
              <button
                type="button"
                disabled={!leftId || !rightId || resolve.isPending}
                onClick={() => resolve.mutate()}
              >
                {resolve.isPending ? "Сопоставляем…" : "Сравнить выбранную пару"}
              </button>
            </>
          )}
          {resolve.isError && <ErrorMessage error={resolve.error} />}
          {resolution.length > 0 && (
            <div className="resolved-findings" role="status">
              <strong>Пара выбрана. Различия полей:</strong>
              {resolution.map((finding) => (
                <span key={finding.id}>
                  {(finding.field && fieldLabel[finding.field]) || finding.field || "Поле"}: {finding.expected ?? "—"} → {finding.actual ?? "—"}
                </span>
              ))}
            </div>
          )}
          {resolution.length === 0 && resolve.isSuccess && (
            <div className="resolved-findings" role="status">Пара выбрана, различий по проверенным полям нет.</div>
          )}
          {resolve.isSuccess && (
            <>
              {morePairs && <p className="comparison-hint">В группе остались позиции. Выберите следующую пару.</p>}
              <button
                type="button"
                className="secondary-button"
                onClick={() => {
                  setResolution([]);
                  setMorePairs(false);
                  setLeftId("");
                  setRightId("");
                  resolve.reset();
                  void candidates.refetch();
                  onResolved();
                }}
              >
                {morePairs ? "Следующая пара" : "Готово"}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function PdfPreview({
  sheet,
  discrepancy,
  position,
  positionSide,
  sheets,
}: {
  sheet: Sheet | null;
  discrepancy: Discrepancy | null;
  position: Position | null;
  positionSide: "ПД" | "РД" | null;
  sheets: Sheet[];
}) {
  const [sourceSide, setSourceSide] = useState<"left" | "right">("left");
  const leftSource = discrepancy?.left_position ?? null;
  const rightSource = discrepancy?.right_position ?? null;
  const activeSource = discrepancy
    ? sourceSide === "left" ? leftSource ?? rightSource : rightSource ?? leftSource
    : position;
  const viewerSheet = activeSource?.sheet_id
    ? sheets.find((item) => item.id === activeSource.sheet_id) ?? sheet
    : sheet;
  const viewerSheetId = viewerSheet?.id;
  const pageNumber = (activeSource ? activeSource.bbox : discrepancy?.bbox)?.page ?? viewerSheet?.page_number;
  const hasBothSources = Boolean(leftSource && rightSource);

  useEffect(() => {
    setSourceSide(leftSource ? "left" : "right");
  }, [discrepancy?.id, leftSource?.id, rightSource?.id]);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [isRendering, setIsRendering] = useState(false);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1.35);

  useEffect(() => {
    if (!viewerSheetId || pageNumber === undefined || !canvasRef.current) return;
    let disposed = false;
    const task = getDocument({ url: api.sheetFileUrl(viewerSheetId) });
    setIsRendering(true);
    setRenderError(null);

    void task.promise
      .then(async (document) => {
        const page = await document.getPage(pageNumber);
        const viewport = page.getViewport({ scale: zoom });
        const canvas = canvasRef.current;
        const context = canvas?.getContext("2d");
        if (!canvas || !context || disposed) return;
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        await page.render({ canvas, canvasContext: context, viewport }).promise;
      })
      .catch(() => {
        if (!disposed) setRenderError("Не удалось открыть PDF. Повторите загрузку листа или проверьте, что файл доступен.");
      })
      .finally(() => {
        if (!disposed) setIsRendering(false);
      });

    return () => {
      disposed = true;
      void task.destroy();
    };
  }, [viewerSheetId, pageNumber, position?.id, discrepancy?.id, zoom]);

  return (
    <section className="panel viewer" aria-labelledby="viewer-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Проверка на листе</p>
          <h2 id="viewer-title">PDF-просмотр</h2>
          {positionSide && !discrepancy && <small className="selected-source-label">Выбранная позиция-кандидат из {positionSide}</small>}
        </div>
        {viewerSheet && (
          <span className="sheet-label">
            {viewerSheet.file_name}, лист {pageNumber}
          </span>
        )}
      </div>
      {viewerSheet && (
        <div className="pdf-tools" aria-label="Масштаб PDF">
          <button type="button" aria-label="Уменьшить масштаб" disabled={zoom <= 0.75} onClick={() => setZoom((value) => Math.max(0.75, Number((value - 0.2).toFixed(2))))}>−</button>
          <span>{Math.round((zoom / 1.35) * 100)}%</span>
          <button type="button" aria-label="Увеличить масштаб" disabled={zoom >= 3} onClick={() => setZoom((value) => Math.min(3, Number((value + 0.2).toFixed(2))))}>+</button>
          <button type="button" className="pdf-reset" onClick={() => setZoom(1.35)}>Сбросить</button>
          <span className="pdf-pan-hint">При увеличении перемещайтесь прокруткой.</span>
        </div>
      )}
      {hasBothSources && (
        <div className="source-side-switch" role="group" aria-label="Источник расхождения">
          <span>Смотреть источник:</span>
          <button type="button" className={sourceSide === "left" ? "active" : ""} onClick={() => setSourceSide("left")}>ПД</button>
          <button type="button" className={sourceSide === "right" ? "active" : ""} onClick={() => setSourceSide("right")}>РД</button>
        </div>
      )}
      <div className="paper" aria-label="Область просмотра PDF">
        {!viewerSheet && (
          <div className="viewer-empty">
            <strong>Выберите лист или расхождение</strong>
            <span>После загрузки и обработки здесь откроется лист PDF.</span>
          </div>
        )}
        {viewerSheet && (
          <div className="pdf-page">
            {isRendering && <span className="pdf-status">Загрузка PDF…</span>}
            <div className="pdf-canvas-wrap">
              <canvas ref={canvasRef} />
            </div>
            {renderError && (
              <div className="viewer-empty">
                <strong>PDF недоступен</strong>
                <span>{renderError}</span>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

function ComparisonPanel({ projectId }: { projectId: string }) {
  const client = useQueryClient();
  const documentSets = useQuery({
    queryKey: ["documentSets", projectId],
    queryFn: () => api.listDocumentSets(projectId),
  });
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  useEffect(() => {
    const sets = documentSets.data ?? [];
    if (!left) setLeft(sets.find((item) => item.type === "PD")?.id ?? "");
    if (!right) setRight(sets.find((item) => item.type === "RD")?.id ?? "");
  }, [documentSets.data, left, right]);
  const compare = useMutation({
    mutationFn: () => api.compare(projectId, left, right),
    onSuccess: (job) => setJobId(job.id),
  });
  const finish = () =>
    void Promise.all([
      client.invalidateQueries({ queryKey: ["discrepancies", projectId] }),
      client.invalidateQueries({ queryKey: ["comparisonRuns", projectId] }),
    ]);
  const pdSets = (documentSets.data ?? []).filter((item) => item.type === "PD");
  const rdSets = (documentSets.data ?? []).filter((item) => item.type === "RD");
  return (
    <section className="panel comparison" aria-labelledby="comparison-title">
      <div>
        <p className="eyebrow">Шаг 3</p>
        <h2 id="comparison-title">Запустите сверку</h2>
      </div>
      {documentSets.isError && <ErrorMessage error={documentSets.error} />}
      {documentSets.data && documentSets.data.length < 2 && (
        <EmptyState>
          Загрузите один комплект ПД и один РД, чтобы начать сверку.
        </EmptyState>
      )}
      {documentSets.data && documentSets.data.length >= 2 && (
        <>
          <div className="comparison-fields">
            <label>
              ПД · исходный комплект
              <select
                value={left}
                onChange={(event) => setLeft(event.target.value)}
              >
                {pdSets.map((item) => (
                  <option key={item.id} value={item.id}>
                    ПД · {item.file_count} файл(а)
                    {item.created_at
                      ? ` · ${new Intl.DateTimeFormat("ru-RU", { dateStyle: "short" }).format(new Date(item.created_at))}`
                      : ""}
                  </option>
                ))}
              </select>
            </label>
            <label>
              РД · сравниваемый комплект
              <select
                value={right}
                onChange={(event) => setRight(event.target.value)}
              >
                {rdSets.map((item) => (
                  <option key={item.id} value={item.id}>
                    РД · {item.file_count} файл(а)
                    {item.created_at
                      ? ` · ${new Intl.DateTimeFormat("ru-RU", { dateStyle: "short" }).format(new Date(item.created_at))}`
                      : ""}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <button
            disabled={!pdSets.some((item) => item.id === left) || !rdSets.some((item) => item.id === right) || compare.isPending}
            onClick={() => compare.mutate()}
          >
            {compare.isPending ? "Запускаем…" : "Сверить комплекты"}
          </button>
        </>
      )}
      {compare.isError && <ErrorMessage error={compare.error} />}
      {jobId && <JobProgress jobId={jobId} onComplete={() => finish()} />}
    </section>
  );
}

function Workspace({ project }: { project: Project }) {
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [discrepancy, setDiscrepancy] = useState<Discrepancy | null>(null);
  const [position, setPosition] = useState<Position | null>(null);
  const [positionSide, setPositionSide] = useState<"ПД" | "РД" | null>(null);
  const [preferredPositionSetId, setPreferredPositionSetId] = useState("");
  const [selectedRunId, setSelectedRunId] = useState("");
  const allSheets = useQuery({
    queryKey: ["allSheets", project.id],
    queryFn: () => api.listSheets(project.id, new URLSearchParams()),
  });
  return (
    <main className="workspace">
      <header className="workspace-header">
        <div>
          <p className="eyebrow">Текущий проект</p>
          <h1>{project.name}</h1>
        </div>
        <div className="exports">
          <span>Черновой протокол</span>
          <a href={api.protocolUrl(project.id, "xlsx", selectedRunId || undefined)}>XLSX</a>
          <a href={api.protocolUrl(project.id, "pdf", selectedRunId || undefined)}>PDF</a>
        </div>
      </header>
      <div className="top-grid">
        <UploadPanel projectId={project.id} onProcessedSet={setPreferredPositionSetId} />
        <ComparisonPanel projectId={project.id} />
      </div>
      <SheetRegistry
        projectId={project.id}
        onPickSheet={(nextSheet) => {
          setSheet(nextSheet);
          setDiscrepancy(null);
          setPosition(null);
          setPositionSide(null);
        }}
      />
      <PositionReviewPanel
        projectId={project.id}
        preferredSetId={preferredPositionSetId}
        onOpenPosition={(nextPosition, sourceSheet) => {
          setPosition(nextPosition);
          setPositionSide(null);
          setDiscrepancy(null);
          setSheet(sourceSheet ?? allSheets.data?.find((candidate) => candidate.id === nextPosition.sheet_id) ?? null);
        }}
      />
      <div className="review-grid">
        <DiscrepancyPanel
          projectId={project.id}
          selectedRunId={selectedRunId}
          onRunChange={setSelectedRunId}
          onOpenCandidate={(candidate, side) => {
            setPosition(candidate);
            setPositionSide(side === "left" ? "ПД" : "РД");
            setDiscrepancy(null);
            setSheet(allSheets.data?.find((item) => item.id === candidate.sheet_id) ?? null);
          }}
          onSelect={(item) => {
            setDiscrepancy(item);
            setPosition(null);
            setPositionSide(null);
            setSheet(
              allSheets.data?.find(
                (candidate) => candidate.id === item.sheet_id
              ) ?? null
            );
          }}
        />
        <PdfPreview sheet={sheet} discrepancy={discrepancy} position={position} positionSide={positionSide} sheets={allSheets.data ?? []} />
      </div>
    </main>
  );
}

export function App() {
  const [selectedProject, setSelectedProject] = useState<Project | null>(null);
  return (
    <div className="app-shell">
      <ProjectSidebar
        selected={selectedProject}
        onSelect={setSelectedProject}
      />
      {selectedProject ? (
        <Workspace key={selectedProject.id} project={selectedProject} />
      ) : (
        <main className="welcome">
          <p className="eyebrow">MVP</p>
          <h1>Сверка ПД/КР и РД/КЖ</h1>
          <p>
            Создайте проект, затем загрузите векторные PDF-комплекты. Система
            подготовит черновой протокол, а финальное решение останется за
            инспектором.
          </p>
        </main>
      )}
    </div>
  );
}
