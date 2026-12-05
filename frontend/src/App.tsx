import {
  FormEvent,
  type ReactNode,
  type Ref,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { GlobalWorkerOptions, getDocument, type RenderTask } from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api, ApiError } from "./api";
import type {
  ComparisonRun,
  Discrepancy,
  DocumentSet,
  DocumentSetType,
  Job,
  Position,
  PositionReviewStatus,
  Project,
  Sheet,
} from "./types";

GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

const selectedProjectStorageKey = "sverkadoc-selected-project";

function readSelectedProject(): Project | null {
  try {
    const stored = window.localStorage.getItem(selectedProjectStorageKey);
    if (!stored) return null;
    const project = JSON.parse(stored) as Project;
    return typeof project.id === "string"
      && typeof project.name === "string"
      && typeof project.created_at === "string"
      && (project.archived_at === null || typeof project.archived_at === "string")
      ? project
      : null;
  } catch {
    return null;
  }
}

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

type SourceSide = "left" | "right";

const sourceSideLabel: Record<SourceSide, "ПД" | "РД"> = { left: "ПД", right: "РД" };

type DiscrepancySelection = { item: Discrepancy; side: SourceSide };
type PreviewPair = Pick<Discrepancy, "left_position" | "right_position">;

function positionSummaryLabel(position: Discrepancy["left_position"]): string {
  if (!position) return "Нет позиции";
  return [position.mark, position.name].filter(Boolean).join(" · ") || "Позиция без марки";
}

function fileCountLabel(count: number): string {
  const mod100 = count % 100;
  const mod10 = count % 10;
  const word = mod100 >= 11 && mod100 <= 14 ? "файлов" : mod10 === 1 ? "файл" : mod10 >= 2 && mod10 <= 4 ? "файла" : "файлов";
  return `${count} ${word}`;
}

function comparisonValue(field: string | null, value: string | null, unit?: string | null) {
  if (value === null) return "—";
  if (field !== "quantity") return value;
  return [value.replace(".", ","), unit].filter(Boolean).join(" ");
}

function ErrorMessage({ error }: { error: unknown }) {
  const message =
    error instanceof Error ? error.message : "Произошла неизвестная ошибка";
  return (
    <Alert variant="destructive" className="notice notice-error">
      <AlertDescription>{message}</AlertDescription>
    </Alert>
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
      <Progress value={job.progress} aria-label={`Обработка: ${job.progress}%`} />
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
        {reviewStatus === "needs_review" && (position.confidence ?? 0) < 0.75 && (
          <span className="status status-pending">Проверьте извлечение</span>
        )}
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
  const needsReviewCount = visiblePositions.filter((item) => item.review_status === "needs_review").length;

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
  createInputRef,
}: {
  selected: Project | null;
  onSelect: (project: Project | null) => void;
  createInputRef: Ref<HTMLInputElement>;
}) {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [projectFilter, setProjectFilter] = useState<"active" | "archived">("active");
  const [filterOpen, setFilterOpen] = useState(false);
  const [openMenuProjectId, setOpenMenuProjectId] = useState<string | null>(null);
  const [renameProjectId, setRenameProjectId] = useState<string | null>(null);
  const [renameName, setRenameName] = useState("");
  const [deleteProjectId, setDeleteProjectId] = useState<string | null>(null);
  const [collapsedAfterAction, setCollapsedAfterAction] = useState(false);
  const sidebarRef = useRef<HTMLElement>(null);
  const projectMenuRef = useRef<HTMLDivElement>(null);
  const projectMenuTriggerRef = useRef<HTMLButtonElement>(null);
  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: api.listProjects,
  });
  const sidebarPinned = filterOpen || Boolean(openMenuProjectId || renameProjectId || deleteProjectId);

  function closeProjectActions() {
    setOpenMenuProjectId(null);
    setRenameProjectId(null);
    setRenameName("");
    setDeleteProjectId(null);
  }

  function collapseAfterProjectSelection() {
    closeProjectActions();
    setCollapsedAfterAction(true);
    const activeElement = document.activeElement;
    if (activeElement instanceof HTMLElement && sidebarRef.current?.contains(activeElement)) {
      activeElement.blur();
    }
  }
  const createProject = useMutation({
    mutationFn: api.createProject,
    onSuccess: async (project) => {
      await client.invalidateQueries({ queryKey: ["projects"] });
      onSelect(project);
      setName("");
      collapseAfterProjectSelection();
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
    if (!selected || !projects.data) return;
    const latestProject = projects.data.find((project) => project.id === selected.id);
    if (!latestProject || latestProject.archived_at) {
      onSelect(null);
    } else if (latestProject.name !== selected.name || latestProject.created_at !== selected.created_at) {
      onSelect(latestProject);
    }
  }, [onSelect, projects.data, selected]);

  useEffect(() => {
    if (!openMenuProjectId) return;
    projectMenuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpenMenuProjectId(null);
        projectMenuTriggerRef.current?.focus();
      }
    };
    const closeOnOutsideClick = (event: PointerEvent) => {
      if (projectMenuRef.current && !projectMenuRef.current.contains(event.target as Node)) {
        setOpenMenuProjectId(null);
      }
    };
    document.addEventListener("keydown", closeOnEscape);
    document.addEventListener("pointerdown", closeOnOutsideClick);
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
      document.removeEventListener("pointerdown", closeOnOutsideClick);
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
    <aside
      ref={sidebarRef}
      className={`sidebar${sidebarPinned ? " sidebar-pinned" : ""}${collapsedAfterAction ? " sidebar-action-collapsed" : ""}`}
      aria-label="Проекты"
      tabIndex={0}
      onMouseEnter={() => setCollapsedAfterAction(false)}
      onMouseLeave={() => setCollapsedAfterAction(false)}
      onFocusCapture={() => setCollapsedAfterAction(false)}
    >
      <span className="sidebar-reveal" aria-hidden="true">›</span>
      <div>
        <h1 className="brand-title">СверкаДок</h1>
      </div>
      <form className="new-project" onSubmit={submit}>
        <label htmlFor="project-name">Новый проект</label>
        <input
          ref={createInputRef}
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
      <div className="project-browser">
        <div className="project-filter">
          <span className="project-filter-label">Проекты</span>
          <Select
            value={projectFilter}
            onOpenChange={setFilterOpen}
            onValueChange={(value) => {
              if (value === "active" || value === "archived") {
                closeProjectActions();
                setProjectFilter(value);
              }
            }}
          >
            <SelectTrigger aria-label="Показать проекты" className="project-filter-trigger w-full min-w-0">
              <SelectValue placeholder="Выберите проекты">{(value) => value === "active" ? "Активные проекты" : value === "archived" ? "Архивные проекты" : "Выберите проекты"}</SelectValue>
            </SelectTrigger>
            <SelectContent className="project-filter-options">
              <SelectItem value="active">Активные проекты</SelectItem>
              <SelectItem value="archived">Архивные проекты</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <nav className="project-list" aria-label="Список проектов">
        {projects.isLoading && <p className="subtle">Загрузка проектов…</p>}
        {projects.isError && <ErrorMessage error={projects.error} />}
        {visibleProjects.length === 0 && (
          <EmptyState>{projectFilter === "archived" ? "Архив пуст." : "Активных проектов пока нет."}</EmptyState>
        )}
        {visibleProjects.map((project) => (
          <div className="project-row" key={project.id} ref={openMenuProjectId === project.id ? projectMenuRef : undefined}>
            <button
              type="button"
              className="project-menu-trigger"
              ref={openMenuProjectId === project.id ? projectMenuTriggerRef : undefined}
              aria-label={`Действия проекта «${project.name}»`}
              aria-haspopup="menu"
              aria-expanded={openMenuProjectId === project.id}
              onClick={() => {
                closeProjectActions();
                setOpenMenuProjectId(openMenuProjectId === project.id ? null : project.id);
              }}
            >
              <span aria-hidden="true">•••</span>
            </button>
            <button
              type="button"
              className={selected?.id === project.id ? "project active" : "project"}
              onClick={() => {
                onSelect(project);
                collapseAfterProjectSelection();
              }}
            >
              <span>{project.name}</span>
              <small>
                {new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium" }).format(
                  new Date(project.created_at)
                )}
              </small>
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
      </div>
      {archiveProject.isError && <ErrorMessage error={archiveProject.error} />}
      {renameProject.isError && <ErrorMessage error={renameProject.error} />}
      {restoreProject.isError && <ErrorMessage error={restoreProject.error} />}
      {deleteProject.isError && <ErrorMessage error={deleteProject.error} />}
    </aside>
  );
}

function UploadPanel({ projectId, onProcessedSet }: { projectId: string; onProcessedSet: (documentSetId: string) => void }) {
  const client = useQueryClient();
  const [pdFiles, setPdFiles] = useState<File[]>([]);
  const [rdFiles, setRdFiles] = useState<File[]>([]);
  const [fileErrors, setFileErrors] = useState<Record<DocumentSetType, string>>({ PD: "", RD: "" });
  const [draggingType, setDraggingType] = useState<DocumentSetType | null>(null);
  const [jobs, setJobs] = useState<Array<{ type: DocumentSetType; id: string }>>([]);
  const setFilesByType = (type: DocumentSetType, update: (current: File[]) => File[]) => {
    (type === "PD" ? setPdFiles : setRdFiles)(update);
  };
  const pdUpload = useMutation({
    mutationFn: (files: File[]) => api.uploadDocumentSet(projectId, "PD", files),
    onSuccess: (job, submittedFiles) => {
      setFilesByType("PD", (current) => current.filter((file) => !submittedFiles.includes(file)));
      setJobs((current) => [...current, { type: "PD", id: job.id }]);
    },
  });
  const rdUpload = useMutation({
    mutationFn: (files: File[]) => api.uploadDocumentSet(projectId, "RD", files),
    onSuccess: (job, submittedFiles) => {
      setFilesByType("RD", (current) => current.filter((file) => !submittedFiles.includes(file)));
      setJobs((current) => [...current, { type: "RD", id: job.id }]);
    },
  });
  const uploading = pdUpload.isPending || rdUpload.isPending;
  const finish = useCallback((job: Job) => {
    if (job.status === "succeeded") {
      const documentSetId = job.result?.document_set_id;
      if (typeof documentSetId === "string") onProcessedSet(documentSetId);
    }
    void client.invalidateQueries({ queryKey: ["documentSets", projectId] });
    void client.invalidateQueries({ queryKey: ["sheets", projectId] });
    void client.invalidateQueries({ queryKey: ["allSheets", projectId] });
    void client.invalidateQueries({ queryKey: ["positions", projectId] });
  }, [client, onProcessedSet, projectId]);
  const addFiles = (type: DocumentSetType, incoming: File[]) => {
    const pdfFiles = incoming.filter((file) => file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf"));
    setFileErrors((current) => ({ ...current, [type]: pdfFiles.length === incoming.length ? "" : "Можно добавить только PDF-файлы." }));
    setFilesByType(type, (current) => {
      const merged = [...current];
      for (const file of pdfFiles) {
        if (!merged.some((item) => item.name === file.name && item.size === file.size && item.lastModified === file.lastModified)) merged.push(file);
      }
      return merged;
    });
  };
  const renderFileGroup = (type: DocumentSetType, title: string, description: string, files: File[]) => (
    <Card className="upload-document-group" key={type}>
      <CardHeader className="upload-document-heading grid-cols-[1fr_auto] px-0 pt-0">
        <div><CardTitle className="upload-document-title text-[0.9rem] leading-snug font-semibold text-foreground">{title}</CardTitle><CardDescription className="upload-document-description">{description}</CardDescription></div>
        <Badge variant="secondary" className="upload-file-count">{fileCountLabel(files.length)}</Badge>
      </CardHeader>
      <CardContent className="upload-group-content grid gap-2.5 px-0 pb-0">
      <div
        className={`file-dropzone${draggingType === type ? " file-dropzone-active" : ""}`}
        aria-label={`Добавить PDF-файлы: ${title}`}
        onDragOver={(event) => { event.preventDefault(); setDraggingType(type); }}
        onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDraggingType(null); }}
        onDrop={(event) => { event.preventDefault(); setDraggingType(null); addFiles(type, Array.from(event.dataTransfer.files)); }}
      >
        <strong>Перетащите PDF сюда</strong>
        <span>или добавьте файлы с компьютера</span>
        <input
          id={type === "PD" ? "pd-files" : "rd-files"}
          type="file"
          accept="application/pdf,.pdf"
          multiple
          className="sr-only"
          onChange={(event) => { addFiles(type, Array.from(event.target.files ?? [])); event.currentTarget.value = ""; }}
        />
        <label className="browse-files" htmlFor={type === "PD" ? "pd-files" : "rd-files"}>Выбрать PDF</label>
      </div>
      {fileErrors[type] && <p className="notice notice-error" role="alert">{fileErrors[type]}</p>}
      {files.length > 0 && (
        <div className="selected-files">
          <div className="selected-files-heading"><strong>Добавленные файлы</strong><button type="button" className="text-button" aria-label={`Очистить список файлов ${type}`} onClick={() => { setFilesByType(type, () => []); setFileErrors((current) => ({ ...current, [type]: "" })); }}>Очистить</button></div>
          <ul>{files.map((file, index) => (
            <li key={`${file.name}-${file.size}-${file.lastModified}`}><span title={file.name}>{file.name}<small>{(file.size / 1024 / 1024).toFixed(1)} МБ</small></span><button type="button" className="remove-file" aria-label={`Удалить файл ${file.name}`} onClick={() => setFilesByType(type, (current) => current.filter((_, fileIndex) => fileIndex !== index))}>×</button></li>
          ))}</ul>
        </div>
      )}
      {type === "PD" && pdUpload.isError && <ErrorMessage error={pdUpload.error} />}
      {type === "RD" && rdUpload.isError && <ErrorMessage error={rdUpload.error} />}
      </CardContent>
    </Card>
  );

  return (
    <section className="panel upload-panel" aria-labelledby="upload-title">
      <div>
        <p className="eyebrow">Шаг 1</p>
        <h2 id="upload-title">Добавьте документы для сверки</h2>
      </div>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!uploading) {
            if (pdFiles.length) pdUpload.mutate([...pdFiles]);
            if (rdFiles.length) rdUpload.mutate([...rdFiles]);
          }
        }}
      >
        <p className="upload-context">Добавьте файлы ПД и РД в свои области. Можно загрузить оба комплекта одним нажатием или начать с одного.</p>
        <div className="upload-document-grid">
          {renderFileGroup("PD", "Проектная документация", "ПД / КР", pdFiles)}
          {renderFileGroup("RD", "Рабочая документация", "РД / КЖ", rdFiles)}
        </div>
        <Button type="submit" disabled={(!pdFiles.length && !rdFiles.length) || uploading}>
            {uploading ? "Отправляем файлы…" : `Загрузить и обработать${pdFiles.length + rdFiles.length ? ` · ${fileCountLabel(pdFiles.length + rdFiles.length)}` : ""}`}
        </Button>
      </form>
      {jobs.map((job) => <div key={job.id} className="upload-job-group"><strong>{job.type === "PD" ? "Проектная документация" : "Рабочая документация"}</strong><JobProgress jobId={job.id} onComplete={finish} /></div>)}
    </section>
  );
}

function SheetRegistryEditor({ projectId, sheet, onPickSheet }: {
  projectId: string;
  sheet: Sheet;
  onPickSheet: (sheet: Sheet) => void;
}) {
  const client = useQueryClient();
  const [values, setValues] = useState({ code: sheet.code ?? "", section: sheet.section ?? "", mark: sheet.mark ?? "" });
  const normalized = {
    code: values.code.trim() || null,
    section: values.section.trim() || null,
    mark: values.mark.trim() || null,
  };
  const changed = normalized.code !== sheet.code || normalized.section !== sheet.section || normalized.mark !== sheet.mark;
  const update = useMutation({
    mutationFn: () => api.updateSheet(sheet.id, normalized),
    onSuccess: (updated) => {
      setValues({ code: updated.code ?? "", section: updated.section ?? "", mark: updated.mark ?? "" });
      client.setQueryData<Sheet[]>(["sheets", projectId, sheet.document_set_id], (current) =>
        current?.map((item) => item.id === updated.id ? updated : item)
      );
      client.setQueryData<Sheet[]>(["allSheets", projectId], (current) =>
        current?.map((item) => item.id === updated.id ? updated : item)
      );
      onPickSheet(updated);
      void Promise.all([
        client.invalidateQueries({ queryKey: ["sheets", projectId] }),
        client.invalidateQueries({ queryKey: ["allSheets", projectId] }),
      ]);
    },
  });
  const edit = (key: keyof typeof values, value: string) => setValues((current) => ({ ...current, [key]: value }));
  return (
    <details id="registry-editor" tabIndex={-1} className="registry-editor">
      <summary>Исправить обозначения страницы {sheet.page_number}</summary>
      <form className="registry-editor-form" onSubmit={(event) => { event.preventDefault(); if (changed && !update.isPending) update.mutate(); }} aria-label="Исправить обозначения выбранного листа">
        <div className="registry-editor-heading">
          <strong>{sheet.file_name} · страница {sheet.page_number}</strong>
          <span>Обозначения можно исправить или оставить пустыми. Имя файла и номер страницы не меняются.</span>
        </div>
        <div className="registry-editor-fields">
          <div className="registry-editor-field">
            <label htmlFor={`registry-code-${sheet.id}`}>Шифр</label>
            <div className="registry-edit-input"><input id={`registry-code-${sheet.id}`} value={values.code} maxLength={120} placeholder="не определён" onChange={(event) => edit("code", event.target.value)} /><button type="button" className="text-button" aria-label="Очистить шифр" disabled={!values.code} onClick={() => edit("code", "")}>Очистить</button></div>
          </div>
          <div className="registry-editor-field">
            <label htmlFor={`registry-section-${sheet.id}`}>Раздел</label>
            <div className="registry-edit-input"><input id={`registry-section-${sheet.id}`} value={values.section} maxLength={80} placeholder="не определён" onChange={(event) => edit("section", event.target.value)} /><button type="button" className="text-button" aria-label="Очистить раздел" disabled={!values.section} onClick={() => edit("section", "")}>Очистить</button></div>
          </div>
          <div className="registry-editor-field">
            <label htmlFor={`registry-mark-${sheet.id}`}>Марка</label>
            <div className="registry-edit-input"><input id={`registry-mark-${sheet.id}`} value={values.mark} maxLength={80} placeholder="не определена" onChange={(event) => edit("mark", event.target.value)} /><button type="button" className="text-button" aria-label="Очистить марку" disabled={!values.mark} onClick={() => edit("mark", "")}>Очистить</button></div>
          </div>
        </div>
        <button type="submit" disabled={!changed || update.isPending}>{update.isPending ? "Сохраняем…" : "Сохранить обозначения"}</button>
        {update.isError && <ErrorMessage error={update.error} />}
        {update.isSuccess && !changed && <small className="position-update-success" role="status">Обозначения сохранены.</small>}
      </form>
    </details>
  );
}

function SheetRegistry({ projectId, preferredSetId, onPickSheet, onClearSheet }: { projectId: string; preferredSetId: string; onPickSheet: (sheet: Sheet) => void; onClearSheet: () => void }) {
  const [selection, setSelection] = useState<{ type: DocumentSetType | ""; fileKey: string }>({ type: "", fileKey: "" });
  const [selectedSheetId, setSelectedSheetId] = useState("");
  const appliedPreferredSetId = useRef("");
  const documentSets = useQuery({
    queryKey: ["documentSets", projectId],
    queryFn: () => api.listDocumentSets(projectId),
  });
  const orderedSets = useMemo(() => [...(documentSets.data ?? [])].sort((a, b) =>
    new Date(b.created_at ?? 0).getTime() - new Date(a.created_at ?? 0).getTime()
  ), [documentSets.data]);
  const preferredSet = orderedSets.find((item) => item.id === preferredSetId);
  const pendingPreferredSet = Boolean(preferredSet && appliedPreferredSetId.current !== preferredSetId);
  const selectedType = pendingPreferredSet
    ? preferredSet!.type
    : selection.type || orderedSets[0]?.type || "";
  const fileOptions = useMemo(() => orderedSets
    .filter((item) => item.type === selectedType)
    .flatMap((item) => item.file_names.map((fileName) => ({
      key: `${item.id}::${fileName}`,
      set: item,
      fileName,
    }))), [orderedSets, selectedType]);
  const preferredFileKey = preferredSet?.file_names[0]
    ? `${preferredSet.id}::${preferredSet.file_names[0]}`
    : "";
  const selectedFileKey = pendingPreferredSet && preferredSet?.type === selectedType
    ? preferredFileKey
    : fileOptions.some((item) => item.key === selection.fileKey)
      ? selection.fileKey
      : fileOptions[0]?.key ?? "";
  const selectedFileOption = fileOptions.find((item) => item.key === selectedFileKey);
  useEffect(() => {
    if (!preferredSet || !pendingPreferredSet) return;
    setSelection({
      type: preferredSet.type,
      fileKey: preferredFileKey,
    });
    setSelectedSheetId("");
    onClearSheet();
    appliedPreferredSetId.current = preferredSetId;
  }, [onClearSheet, pendingPreferredSet, preferredFileKey, preferredSet, preferredSetId]);
  const selectedSet = selectedFileOption?.set;
  const selectedFile = selectedFileOption?.fileName ?? "";
  const sheets = useQuery({
    queryKey: ["sheets", projectId, selectedSet?.id],
    queryFn: () => api.listSheets(projectId, new URLSearchParams({ document_set_id: selectedSet!.id })),
    enabled: Boolean(selectedSet),
  });
  const visibleSheets = (sheets.data ?? []).filter((item) => item.file_name === selectedFile)
    .sort((a, b) => a.page_number - b.page_number);
  useEffect(() => {
    if (selectedSheetId && !visibleSheets.some((item) => item.id === selectedSheetId)) setSelectedSheetId("");
  }, [selectedSheetId, visibleSheets]);
  const selectedSheet = visibleSheets.find((item) => item.id === selectedSheetId);
  const pickSheet = (sheet: Sheet, focusViewer = true) => {
    setSelectedSheetId(sheet.id);
    onPickSheet(sheet);
    if (focusViewer) document.getElementById("pdf-viewer")?.focus();
  };
  return (
    <section className="panel registry" aria-labelledby="registry-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Реестр</p>
          <h2 id="registry-title">Листы загруженных PDF</h2>
          <p className="subtle">Сначала выберите тип документации, затем нужный PDF. Номер ниже — физическая страница PDF. Обозначения можно исправить вручную.</p>
        </div>
      </div>
      {documentSets.isError && <ErrorMessage error={documentSets.error} />}
      {documentSets.isLoading && <p className="subtle">Загружаем комплекты…</p>}
      {documentSets.data?.length === 0 && <EmptyState>Загрузите комплект PDF, чтобы увидеть его страницы.</EmptyState>}
      {documentSets.data && documentSets.data.length > 0 && (
        <div className="registry-pickers">
          <label>Документация
            <Select value={selectedType} onValueChange={(value) => { if (value !== "PD" && value !== "RD") return; setSelection({ type: value, fileKey: "" }); setSelectedSheetId(""); onClearSheet(); }}>
              <SelectTrigger aria-label="Тип документации" className="w-full min-w-0 text-white"><SelectValue className="text-white" placeholder="Выберите тип">{(value) => value === "PD" ? "Проектная документация" : value === "RD" ? "Рабочая документация" : "Выберите тип"}</SelectValue></SelectTrigger>
              <SelectContent className="registry-select-options bg-[#202020] text-[#f2f2f2] ring-[#383838]">
                <SelectItem value="PD">Проектная документация</SelectItem>
                <SelectItem value="RD">Рабочая документация</SelectItem>
              </SelectContent>
            </Select>
          </label>
          <label>Файл документации
            <Select value={selectedFileKey} onValueChange={(value) => { if (!value) return; setSelection((current) => ({ ...current, fileKey: value })); setSelectedSheetId(""); onClearSheet(); }} disabled={fileOptions.length === 0}>
              <SelectTrigger aria-label="Файл документации" title={selectedFileOption?.fileName ?? "Выберите PDF"} className="registry-file-trigger w-full min-w-0 text-white"><SelectValue className="min-w-0 truncate text-white" placeholder="Выберите PDF">{(value) => fileOptions.find((option) => option.key === value)?.fileName ?? "Выберите PDF"}</SelectValue></SelectTrigger>
              <SelectContent className="registry-select-options bg-[#202020] text-[#f2f2f2] ring-[#383838]">
                {fileOptions.map((option) => {
                  const shortName = option.fileName.length > 52 ? `${option.fileName.slice(0, 27)}…${option.fileName.slice(-22)}` : option.fileName;
                  return <SelectItem key={option.key} value={option.key} title={option.fileName} className="max-w-[min(24rem,calc(100vw-2rem))]"><span className="min-w-0 truncate">{shortName}</span></SelectItem>;
                })}
              </SelectContent>
            </Select>
          </label>
        </div>
      )}
      {!documentSets.isLoading && documentSets.data && documentSets.data.length > 0 && !fileOptions.length && <EmptyState>Для выбранного типа документации PDF пока нет.</EmptyState>}
      {selectedSet && sheets.isLoading && <p className="subtle">Загружаем страницы комплекта…</p>}
      {sheets.isError && <ErrorMessage error={sheets.error} />}
      {selectedSet && sheets.data && selectedFile && (
        <div className="registry-body">
          <p className="registry-count">{selectedFile}: {visibleSheets.length} стр.</p>
          {visibleSheets.length > 0 ? (
            <ul className="registry-sheet-list">{visibleSheets.map((sheet) => (
              <li key={sheet.id}>
                <button type="button" className={`registry-sheet${selectedSheetId === sheet.id ? " is-selected" : ""}`} aria-pressed={selectedSheetId === sheet.id} onClick={() => pickSheet(sheet)}>
                  <strong>Страница {sheet.page_number}</strong>
                  <small>Обозначения · шифр: {sheet.code || "не определён"} · раздел: {sheet.section || "не определён"} · марка: {sheet.mark || "не определена"}</small>
                </button>
              </li>
            ))}</ul>
          ) : <EmptyState>В этом файле листы не найдены.</EmptyState>}
          {selectedSheet && <SheetRegistryEditor key={selectedSheet.id} projectId={projectId} sheet={selectedSheet} onPickSheet={(updated) => pickSheet(updated, false)} />}
        </div>
      )}
    </section>
  );
}

function DiscrepancySource({
  side,
  position,
  sheet,
  selected,
  candidate,
  onOpen,
}: {
  side: SourceSide;
  position: Discrepancy["left_position"];
  sheet: Sheet | undefined;
  selected: boolean;
  candidate: boolean;
  onOpen: (button: HTMLButtonElement) => void;
}) {
  const label = sourceSideLabel[side];
  if (!position) {
    return (
      <div className="comparison-side empty">
        <span className="side-label">{label}</span>
        <span className="side-value">Нет позиции</span>
        <small>Позиция не найдена в извлечённых данных.</small>
      </div>
    );
  }
  const page = sheet?.page_number ?? position.bbox?.page;
  return (
    <button
      type="button"
      className="comparison-side comparison-source"
      aria-controls="pdf-viewer"
      aria-pressed={selected}
      onClick={(event) => onOpen(event.currentTarget)}
    >
      <span className="side-label">Открыть лист {label}</span>
      <span className="side-value">{candidate ? "Кандидат: " : ""}{positionSummaryLabel(position)}</span>
      {(sheet || page) && <small>{sheet?.file_name}{sheet && page ? ", " : ""}{page ? `страница ${page}` : ""}</small>}
    </button>
  );
}

function DiscrepancyPanel({
  projectId,
  sheets,
  selection,
  onSelect,
  onPairChange,
  selectedRunId,
  onRunChange,
}: {
  projectId: string;
  sheets: ReadonlyMap<string, Sheet>;
  selection: DiscrepancySelection | null;
  onSelect: (item: Discrepancy, side: SourceSide, button: HTMLButtonElement) => void;
  onPairChange: (id: string) => void;
  selectedRunId: string;
  onRunChange: (runId: string) => void;
}) {
  const client = useQueryClient();
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const [order, setOrder] = useState<"criticality" | "type">("criticality");
  const [comments, setComments] = useState<Record<string, string>>({});
  const [openCandidatesId, setOpenCandidatesId] = useState<string | null>(null);
  const [previewPair, setPreviewPair] = useState<(PreviewPair & { id: string }) | null>(null);
  const changePreviewPair = useCallback((id: string, pair: PreviewPair) => {
    setPreviewPair({ id, ...pair });
  }, []);
  const runs = useQuery({
    queryKey: ["comparisonRuns", projectId],
    queryFn: () => api.listComparisonRuns(projectId),
  });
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
  useEffect(() => {
    if (!selectedRunId && runs.data?.length) onRunChange(runs.data[0].id);
    if (selectedRunId && runs.data && !runs.data.some((run) => run.id === selectedRunId)) {
      onRunChange(runs.data[0]?.id ?? "");
    }
  }, [runs.data, selectedRunId, onRunChange]);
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
          <h2 id="discrepancy-title" tabIndex={-1}>Расхождения</h2>
          <p className="comparison-help">
            Нажмите на позицию ПД или РД, чтобы открыть её исходный лист.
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
      {selectedRun && items.length === 0 && !discrepancies.isPending && !discrepancies.isError && (
        <EmptyState>
          {type || status ? "По выбранным фильтрам ничего не найдено." : "В этом запуске расхождения не найдены."}
        </EmptyState>
      )}
      <ul className="discrepancy-list">
        {items.map((item) => {
          const sources = openCandidatesId === item.id && previewPair?.id === item.id
            ? { ...item, left_position: previewPair.left_position, right_position: previewPair.right_position }
            : item;
          return (
          <li
            key={item.id}
            className={item.criticality === "critical" ? "critical" : ""}
          >
            <div className="discrepancy-content">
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
                <DiscrepancySource
                  side="left"
                  position={sources.left_position}
                  sheet={sheets.get(sources.left_position?.sheet_id ?? "")}
                  candidate={item.type === "ambiguous_match" && item.status === "pending"}
                  selected={selection?.item.id === item.id && selection.side === "left" && selection.item.left_position?.id === sources.left_position?.id}
                  onOpen={(button) => onSelect(sources, "left", button)}
                />
                <span className="comparison-arrow" aria-hidden="true">→</span>
                <DiscrepancySource
                  side="right"
                  position={sources.right_position}
                  sheet={sheets.get(sources.right_position?.sheet_id ?? "")}
                  candidate={item.type === "ambiguous_match" && item.status === "pending"}
                  selected={selection?.item.id === item.id && selection.side === "right" && selection.item.right_position?.id === sources.right_position?.id}
                  onOpen={(button) => onSelect(sources, "right", button)}
                />
              </div>
              {item.field && (
                <span className="comparison-field-value">
                  {fieldLabel[item.field] ?? item.field}: {comparisonValue(item.field, item.expected, item.left_position?.unit)} → {comparisonValue(item.field, item.actual, item.right_position?.unit)}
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
            </div>
            {(sources.left_position?.source_text || sources.right_position?.source_text) && (
              <details className="comparison-source-details">
                <summary>Исходные строки из PDF</summary>
                {sources.left_position?.source_text && <div><strong>ПД · лист {sources.left_position.bbox?.page ?? "—"}</strong><code>{sources.left_position.source_text}</code></div>}
                {sources.right_position?.source_text && <div><strong>РД · лист {sources.right_position.bbox?.page ?? "—"}</strong><code>{sources.right_position.source_text}</code></div>}
              </details>
            )}
            {item.type === "ambiguous_match" && (item.status === "pending" || item.manual_pair_count > 0) && (
              <AmbiguousResolution
                discrepancy={item}
                onPreviewPair={changePreviewPair}
                expanded={openCandidatesId === item.id}
                onToggle={() => {
                  setPreviewPair(null);
                  setOpenCandidatesId((current) => current === item.id ? null : item.id);
                }}
                onResolved={() => {
                  setOpenCandidatesId(null);
                  void client.invalidateQueries({ queryKey: ["discrepancies", projectId] });
                }}
                onChanged={() => {
                  onPairChange(item.id);
                  void client.invalidateQueries({ queryKey: ["discrepancies", projectId] });
                }}
                onUndo={() => {
                  onPairChange(item.id);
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
          );
        })}
      </ul>
      {review.isError && <ErrorMessage error={review.error} />}
    </section>
  );
}

function AmbiguousResolution({
  discrepancy,
  expanded,
  onToggle,
  onPreviewPair,
  onResolved,
  onChanged,
  onUndo,
}: {
  discrepancy: Discrepancy;
  expanded: boolean;
  onToggle: () => void;
  onPreviewPair: (id: string, pair: PreviewPair) => void;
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
  useEffect(() => {
    if (!expanded || !candidates.data || !leftId || !rightId) return;
    const left = candidates.data.left_positions.find((position) => position.id === leftId);
    const right = candidates.data.right_positions.find((position) => position.id === rightId);
    if (left && right) onPreviewPair(discrepancy.id, { left_position: left, right_position: right });
  }, [candidates.data, discrepancy.id, expanded, leftId, onPreviewPair, rightId]);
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
              {!resolve.isSuccess && (
                <p className="comparison-hint candidate-picker-help">Выбранные позиции можно открыть кнопками ПД и РД выше. Чтобы сохранить пару, нажмите «Сравнить выбранную пару».</p>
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
                  {(finding.field && fieldLabel[finding.field]) || finding.field || "Поле"}: {comparisonValue(finding.field, finding.expected, finding.left_position?.unit)} → {comparisonValue(finding.field, finding.actual, finding.right_position?.unit)}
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

const defaultPdfZoom = 1.35;
const maxPdfZoom = 3;
const maxPdfPixels = 8_000_000;

function PdfPage({ sheetId, pageNumber, zoom }: {
  sheetId: string;
  pageNumber: number;
  zoom: number;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) {
      setStatus("error");
      return;
    }
    let disposed = false;
    let renderTask: RenderTask | undefined;
    const task = getDocument({ url: api.sheetFileUrl(sheetId) });

    void task.promise
      .then(async (document) => {
        const page = await document.getPage(pageNumber);
        if (disposed) return;
        const naturalSize = page.getViewport({ scale: 1 });
        const previewWidth = canvas.closest(".paper")?.clientWidth || naturalSize.width;
        const targetWidth = previewWidth * (maxPdfZoom / defaultPdfZoom) * Math.min(window.devicePixelRatio || 1, 2);
        const pixelLimit = Math.sqrt(maxPdfPixels / (naturalSize.width * naturalSize.height));
        const viewport = page.getViewport({ scale: Math.min(targetWidth / naturalSize.width, pixelLimit) });
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        renderTask = page.render({ canvas, canvasContext: context, viewport });
        await renderTask.promise;
        if (!disposed) setStatus("ready");
      })
      .catch(() => {
        if (!disposed) setStatus("error");
      });

    return () => {
      disposed = true;
      renderTask?.cancel();
      void task.destroy().catch(() => {});
    };
  }, [sheetId, pageNumber]);

  return (
    <div className="pdf-page">
      {status === "loading" && <span className="pdf-status" role="status">Загрузка PDF…</span>}
      <div
        className="pdf-canvas-wrap"
        hidden={status !== "ready"}
        style={{ width: `${(zoom / defaultPdfZoom) * 100}%` }}
      >
        <canvas ref={canvasRef} />
      </div>
      {status === "error" && (
        <div className="viewer-empty" role="alert">
          <strong>PDF недоступен</strong>
          <span>Не удалось открыть лист. Проверьте, что исходный файл доступен.</span>
        </div>
      )}
    </div>
  );
}

function pdfSource(position: Discrepancy["left_position"] | undefined, sheets: ReadonlyMap<string, Sheet>, sheet?: Sheet | null) {
  const sheetId = position?.sheet_id ?? sheet?.id;
  if (!sheetId) return null;
  const sourceSheet = sheets.get(sheetId) ?? (sheet?.id === sheetId ? sheet : undefined);
  const pageNumber = sourceSheet?.page_number ?? position?.bbox?.page;
  if (pageNumber === undefined) return null;
  return { sheetId, pageNumber, label: `${sourceSheet?.file_name ? `${sourceSheet.file_name}, ` : ""}страница ${pageNumber}` };
}

function PdfSourcePane({ side, source, zoom }: {
  side: SourceSide;
  source: NonNullable<ReturnType<typeof pdfSource>>;
  zoom: number;
}) {
  const label = `Лист ${sourceSideLabel[side]}`;
  return (
    <section className="pdf-source-pane" aria-label={label}>
      <div className="pdf-source-heading">
        <strong>{label}</strong>
        <span className="sheet-label">{source.label}</span>
      </div>
      <div className="paper paper-fit" tabIndex={0} role="group" aria-label={`Прокрутка листа ${sourceSideLabel[side]}`}>
        <PdfPage key={`${source.sheetId}:${source.pageNumber}`} sheetId={source.sheetId} pageNumber={source.pageNumber} zoom={zoom} />
      </div>
    </section>
  );
}

function PdfPreview({
  sheet,
  position,
  selection,
  sheets,
  viewerRef,
  onSideChange,
  onReturn,
}: {
  sheet: Sheet | null;
  position: Position | null;
  selection: DiscrepancySelection | null;
  sheets: ReadonlyMap<string, Sheet>;
  viewerRef: Ref<HTMLElement>;
  onSideChange: (side: SourceSide) => void;
  onReturn: () => void;
}) {
  const [zoom, setZoom] = useState(defaultPdfZoom);
  const [pairedId, setPairedId] = useState<string | null>(null);
  const [wideViewer, setWideViewer] = useState(false);
  useEffect(() => {
    const query = window.matchMedia("(min-width: 1200px)");
    const update = () => setWideViewer(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  const leftSource = pdfSource(selection?.item.left_position, sheets);
  const rightSource = pdfSource(selection?.item.right_position, sheets);
  const source = selection
    ? (selection.side === "left" ? leftSource : rightSource)
    : pdfSource(position, sheets, sheet);
  const canPair = Boolean(wideViewer && leftSource && rightSource);
  const paired = canPair && selection?.item.id === pairedId;
  const openSide = (side: SourceSide) => {
    setPairedId(null);
    onSideChange(side);
  };

  return (
    <section id="pdf-viewer" className="panel viewer" aria-labelledby="viewer-title" tabIndex={-1} ref={viewerRef}>
      <div className="section-heading">
        <div>
          <p className="eyebrow">Проверка на листе</p>
          <h2 id="viewer-title">PDF-просмотр</h2>
        </div>
        {source && !paired && (
          <span className="sheet-label" aria-live="polite">
            {selection && `${sourceSideLabel[selection.side]} · `}
            {source.label}
          </span>
        )}
      </div>
      {selection && (
        <div className="source-side-switch" role="group" aria-label="Источник расхождения">
          {leftSource && <button type="button" aria-pressed={!paired && selection.side === "left"} onClick={() => openSide("left")}>ПД</button>}
          {rightSource && <button type="button" aria-pressed={!paired && selection.side === "right"} onClick={() => openSide("right")}>РД</button>}
          {canPair && (
            <button type="button" className="pdf-mode" onClick={() => setPairedId(paired ? null : selection.item.id)}>
              {paired ? "Открыть один лист" : "Показать ПД и РД рядом"}
            </button>
          )}
          <button type="button" className="source-return-button" onClick={onReturn}>К расхождению</button>
        </div>
      )}
      {sheet && !position && !selection && (
        <div className="source-side-switch">
          <button type="button" onClick={() => {
            const editor = document.getElementById("registry-editor") as HTMLDetailsElement | null;
            if (editor) { editor.open = true; editor.focus(); }
          }}>К обозначениям листа</button>
        </div>
      )}
      {(source || paired) && (
        <div className="pdf-tools" aria-label="Масштаб PDF">
          <button type="button" aria-label="Уменьшить масштаб" disabled={zoom <= 0.75} onClick={() => setZoom((value) => Math.max(0.75, Number((value - 0.2).toFixed(2))))}>−</button>
          <span>{Math.round((zoom / defaultPdfZoom) * 100)}%</span>
          <button type="button" aria-label="Увеличить масштаб" disabled={zoom >= maxPdfZoom} onClick={() => setZoom((value) => Math.min(maxPdfZoom, Number((value + 0.2).toFixed(2))))}>+</button>
          <button type="button" className="pdf-reset" onClick={() => setZoom(defaultPdfZoom)}>Сбросить</button>
          <span className="pdf-pan-hint">При увеличении перемещайтесь прокруткой.</span>
        </div>
      )}
      {paired && leftSource && rightSource ? (
        <div className="pdf-source-pair">
          <PdfSourcePane side="left" source={leftSource} zoom={zoom} />
          <PdfSourcePane side="right" source={rightSource} zoom={zoom} />
        </div>
      ) : (
        <div className={source ? "paper paper-fit" : "paper paper-empty"} tabIndex={source ? 0 : undefined} role="group" aria-label="Область просмотра PDF">
          {source ? (
            <PdfPage key={`${source.sheetId}:${source.pageNumber}`} sheetId={source.sheetId} pageNumber={source.pageNumber} zoom={zoom} />
          ) : selection || position ? (
            <div className="viewer-empty">
              <strong>Лист пока недоступен</strong>
              <span>Не удалось определить страницу источника.</span>
            </div>
          ) : (
            <div className="viewer-empty">
              <strong>Выберите лист или позицию в расхождении</strong>
              <span>После загрузки и обработки здесь откроется лист PDF.</span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function ComparisonPanel({
  projectId,
  preferredSetId,
  selectedRunId,
  onRunSelect,
  onDocumentSetDeleted,
}: {
  projectId: string;
  preferredSetId: string;
  selectedRunId: string;
  onRunSelect: (runId: string) => void;
  onDocumentSetDeleted: (setId: string, affectedRunIds: string[]) => void;
}) {
  const client = useQueryClient();
  const documentSets = useQuery({
    queryKey: ["documentSets", projectId],
    queryFn: () => api.listDocumentSets(projectId),
  });
  const runs = useQuery({
    queryKey: ["comparisonRuns", projectId],
    queryFn: () => api.listComparisonRuns(projectId),
  });
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobRunning, setJobRunning] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [confirmRerun, setConfirmRerun] = useState(false);
  const appliedPreferredSetId = useRef("");
  const orderedSets = useMemo(
    () => [...(documentSets.data ?? [])].sort((a, b) =>
      new Date(b.created_at ?? 0).getTime() - new Date(a.created_at ?? 0).getTime()
    ),
    [documentSets.data],
  );
  const pdSets = orderedSets.filter((item) => item.type === "PD");
  const rdSets = orderedSets.filter((item) => item.type === "RD");
  useEffect(() => {
    setLeft((current) => pdSets.some((item) => item.id === current) ? current : pdSets[0]?.id ?? "");
    setRight((current) => rdSets.some((item) => item.id === current) ? current : rdSets[0]?.id ?? "");
  }, [orderedSets]);
  useEffect(() => {
    if (!preferredSetId || appliedPreferredSetId.current === preferredSetId) return;
    const set = orderedSets.find((item) => item.id === preferredSetId);
    if (!set) return;
    if (set.type === "PD") setLeft(set.id);
    else setRight(set.id);
    appliedPreferredSetId.current = preferredSetId;
  }, [orderedSets, preferredSetId]);
  const compare = useMutation({
    mutationFn: () => api.compare(projectId, left, right),
    onSuccess: (job) => {
      setConfirmRerun(false);
      setJobId(job.id);
      setJobRunning(true);
    },
  });
  const finish = useCallback(async (job: Job) => {
    setJobRunning(false);
    if (job.status !== "succeeded") return;
    await Promise.all([
      client.invalidateQueries({ queryKey: ["discrepancies", projectId] }),
      client.invalidateQueries({ queryKey: ["comparisonRuns", projectId] }),
    ]);
    const runId = job.result?.comparison_run_id;
    if (typeof runId === "string") {
      onRunSelect(runId);
      document.getElementById("discrepancy-title")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [client, onRunSelect, projectId]);
  const deleteSet = useMutation({
    mutationFn: (setId: string) => api.deleteDocumentSet(projectId, setId),
    onSuccess: async (_, setId) => {
      const affectedRunIds = (runs.data ?? [])
        .filter((run) => run.left_document_set_id === setId || run.right_document_set_id === setId)
        .map((run) => run.id);
      setConfirmDeleteId(null);
      setConfirmRerun(false);
      setLeft((current) => current === setId ? "" : current);
      setRight((current) => current === setId ? "" : current);
      client.setQueryData<ComparisonRun[]>(["comparisonRuns", projectId], (current) =>
        current?.filter((run) => !affectedRunIds.includes(run.id))
      );
      client.setQueryData<DocumentSet[]>(["documentSets", projectId], (current) =>
        current?.filter((set) => set.id !== setId)
      );
      onDocumentSetDeleted(setId, affectedRunIds);
      await Promise.all([
        client.invalidateQueries({ queryKey: ["documentSets", projectId] }),
        client.invalidateQueries({ queryKey: ["comparisonRuns", projectId] }),
        client.invalidateQueries({ queryKey: ["allSheets", projectId] }),
        client.invalidateQueries({ queryKey: ["sheets", projectId] }),
        client.invalidateQueries({ queryKey: ["positions", projectId] }),
        client.invalidateQueries({ queryKey: ["discrepancies", projectId] }),
      ]);
    },
  });
  const hasBothSets = pdSets.length > 0 && rdSets.length > 0;
  const hasSelectedPair = pdSets.some((set) => set.id === left) && rdSets.some((set) => set.id === right);
  const pairRuns = (runs.data ?? []).filter((run) =>
    run.left_document_set_id === left && run.right_document_set_id === right
  );
  const latestPairRun = pairRuns[0];
  const formatDate = (value?: string) => value
    ? new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeStyle: "short" }).format(new Date(value))
    : "дата неизвестна";
  const renderSetChoices = (type: DocumentSetType, sets: DocumentSet[], selectedId: string, onSelect: (id: string) => void) => (
    <fieldset className="comparison-set-group">
      <legend>{type === "PD" ? "Исходный комплект ПД / КР" : "Сравниваемый комплект РД / КЖ"}</legend>
      {sets.length === 0 ? (
        <p className="empty">{type === "PD" ? "ПД ещё не загружен" : "РД ещё не загружен"}</p>
      ) : (
        <div className="comparison-set-list">
          {sets.map((set) => {
            const affectedCount = (runs.data ?? []).filter((run) =>
              run.left_document_set_id === set.id || run.right_document_set_id === set.id
            ).length;
            const deleting = confirmDeleteId === set.id;
            return (
              <div key={set.id} className={`comparison-set-card${selectedId === set.id ? " is-selected" : ""}`}>
                <div className="comparison-set-heading">
                  <input
                    id={`set-choice-${set.id}`}
                    type="radio"
                    name={`set-choice-${type}`}
                    checked={selectedId === set.id}
                    onChange={() => { onSelect(set.id); setConfirmRerun(false); }}
                  />
                  <label htmlFor={`set-choice-${set.id}`}>
                    <strong>{set.file_names.length === 1 ? set.file_names[0] : `${set.file_names.length} PDF в комплекте`}</strong>
                    <small>Загружен {formatDate(set.created_at)} · {set.sheet_count} листов</small>
                  </label>
                  <button
                    type="button"
                    className="comparison-set-delete"
                    aria-label={`Удалить комплект ${set.file_names.join(", ")}`}
                    disabled={deleteSet.isPending || runs.isPending || runs.isError}
                    onClick={() => setConfirmDeleteId(deleting ? null : set.id)}
                  >
                    Удалить
                  </button>
                </div>
                {set.file_names.length > 1 && <ul className="comparison-file-names">{set.file_names.map((name, index) => <li key={`${name}-${index}`}>{name}</li>)}</ul>}
                {deleting && (
                  <div className="comparison-delete-confirm" role="group" aria-label="Подтвердить удаление комплекта">
                    <p>Удалить эти PDF и связанные данные?</p>
                    <ul>{set.file_names.map((name, index) => <li key={`${name}-${index}`}>{name}</li>)}</ul>
                    <p>Связанных запусков сверки: {affectedCount}. Их результаты и решения тоже исчезнут.</p>
                    <div className="comparison-action-row">
                      <button type="button" className="menu-danger-action" disabled={deleteSet.isPending} onClick={() => deleteSet.mutate(set.id)}>Удалить комплект</button>
                      <button type="button" className="secondary-button" onClick={() => setConfirmDeleteId(null)}>Отмена</button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </fieldset>
  );
  return (
    <section className="panel comparison" aria-labelledby="comparison-title">
      <div>
        <p className="eyebrow">Шаг 3</p>
        <h2 id="comparison-title">Выберите комплекты и сверьте</h2>
        <p className="comparison-intro">Выберите по одному загруженному комплекту с каждой стороны. Уже готовую сверку можно открыть без повторной обработки.</p>
      </div>
      {documentSets.isError && <ErrorMessage error={documentSets.error} />}
      {runs.isError && <ErrorMessage error={runs.error} />}
      {documentSets.data && (
        <div className="comparison-sets">
          {renderSetChoices("PD", pdSets, left, setLeft)}
          {renderSetChoices("RD", rdSets, right, setRight)}
        </div>
      )}
      {deleteSet.isError && <ErrorMessage error={deleteSet.error} />}
      {hasSelectedPair && (
        <div className="comparison-launch">
          <div className="comparison-pair-summary">
            <strong>Выбраны {pdSets.find((set) => set.id === left)?.file_names.join(", ")} → {rdSets.find((set) => set.id === right)?.file_names.join(", ")}</strong>
            {latestPairRun ? (
              <span>Эта пара уже сверялась {formatDate(latestPairRun.created_at)}. Готовых запусков: {pairRuns.length}. Новая сверка учтёт последние исправления позиций.</span>
            ) : (
              <span>Эта пара ещё не сверялась.</span>
            )}
          </div>
          {latestPairRun && (
            <button
              type="button"
              onClick={() => {
                onRunSelect(latestPairRun.id);
                document.getElementById("discrepancy-title")?.scrollIntoView({ behavior: "smooth", block: "start" });
              }}
            >
              {selectedRunId === latestPairRun.id ? "Перейти к готовому результату" : "Показать готовый результат"}
            </button>
          )}
          {!latestPairRun && (
            <button type="button" disabled={compare.isPending || jobRunning} onClick={() => compare.mutate()}>
              {compare.isPending || jobRunning ? "Сверяем…" : "Сверить выбранные комплекты"}
            </button>
          )}
          {latestPairRun && !confirmRerun && (
            <button type="button" className="secondary-button" disabled={compare.isPending || jobRunning} onClick={() => setConfirmRerun(true)}>Запустить новую сверку</button>
          )}
          {latestPairRun && confirmRerun && (
            <div className="comparison-rerun-confirm" role="group" aria-label="Подтвердить повторную сверку">
              <p>Создать ещё один запуск для выбранной пары? Старые результаты сохранятся в истории.</p>
              <div className="comparison-action-row">
                <button type="button" disabled={compare.isPending || jobRunning} onClick={() => compare.mutate()}>Создать новый запуск</button>
                <button type="button" className="secondary-button" onClick={() => setConfirmRerun(false)}>Отмена</button>
              </div>
            </div>
          )}
        </div>
      )}
      {documentSets.data && !hasBothSets && (
        <EmptyState>{pdSets.length ? "Загрузите комплект РД, чтобы начать сверку." : rdSets.length ? "Загрузите комплект ПД, чтобы начать сверку." : "Загрузите один комплект ПД и один РД, чтобы начать сверку."}</EmptyState>
      )}
      {compare.isError && <ErrorMessage error={compare.error} />}
      {jobId && <JobProgress jobId={jobId} onComplete={finish} />}
    </section>
  );
}

function Workspace({ project }: { project: Project }) {
  const [sheet, setSheet] = useState<Sheet | null>(null);
  const [selection, setSelection] = useState<DiscrepancySelection | null>(null);
  const [position, setPosition] = useState<Position | null>(null);
  const [preferredPositionSetId, setPreferredPositionSetId] = useState("");
  const [selectedRunId, setSelectedRunId] = useState("");
  const viewerRef = useRef<HTMLElement>(null);
  const sourceButtonRef = useRef<HTMLButtonElement>(null);
  const allSheets = useQuery({
    queryKey: ["allSheets", project.id],
    queryFn: () => api.listSheets(project.id, new URLSearchParams()),
  });
  const comparisonRuns = useQuery({
    queryKey: ["comparisonRuns", project.id],
    queryFn: () => api.listComparisonRuns(project.id),
  });
  const selectedRunExists = comparisonRuns.data?.some((run) => run.id === selectedRunId) ?? false;
  const sheetsById = useMemo(() => new Map(allSheets.data?.map((item) => [item.id, item])), [allSheets.data]);
  const changeRun = useCallback((runId: string) => {
    setSelectedRunId(runId);
    setSelection(null);
  }, []);
  const documentSetDeleted = useCallback((setId: string, affectedRunIds: string[]) => {
    setSheet((current) => current?.document_set_id === setId ? null : current);
    setPosition(null);
    setSelection(null);
    setPreferredPositionSetId((current) => current === setId ? "" : current);
    setSelectedRunId((current) => affectedRunIds.includes(current) ? "" : current);
  }, []);

  return (
    <main className="workspace">
      <header className="workspace-header">
        <div>
          <p className="eyebrow">Текущий проект</p>
          <h1>{project.name}</h1>
        </div>
        <div className="exports">
          <span>Черновой протокол</span>
          {selectedRunExists ? (
            <>
              <a href={api.protocolUrl(project.id, "xlsx", selectedRunId)}>XLSX</a>
              <a href={api.protocolUrl(project.id, "pdf", selectedRunId)}>PDF</a>
            </>
          ) : <small>Доступен после сверки</small>}
        </div>
      </header>
      <div className="top-grid">
        <UploadPanel projectId={project.id} onProcessedSet={setPreferredPositionSetId} />
        <ComparisonPanel
          projectId={project.id}
          preferredSetId={preferredPositionSetId}
          selectedRunId={selectedRunId}
          onRunSelect={changeRun}
          onDocumentSetDeleted={documentSetDeleted}
        />
      </div>
      <SheetRegistry
        projectId={project.id}
        preferredSetId={preferredPositionSetId}
        onClearSheet={() => {
          setSheet(null);
          setPosition(null);
          setSelection(null);
        }}
        onPickSheet={(nextSheet) => {
          setSheet(nextSheet);
          setSelection(null);
          setPosition(null);
        }}
      />
      <PositionReviewPanel
        projectId={project.id}
        preferredSetId={preferredPositionSetId}
        onOpenPosition={(nextPosition, sourceSheet) => {
          setPosition(nextPosition);
          setSelection(null);
          setSheet(sourceSheet ?? null);
          viewerRef.current?.focus();
        }}
      />
      <div className="review-grid">
        <DiscrepancyPanel
          projectId={project.id}
          sheets={sheetsById}
          selection={selection}
          selectedRunId={selectedRunId}
          onRunChange={changeRun}
          onPairChange={(id) => {
            setSelection((current) => current?.item.id === id ? null : current);
          }}
          onSelect={(item, side, button) => {
            setSelection({ item, side });
            setPosition(null);
            setSheet(null);
            sourceButtonRef.current = button;
            if (!window.matchMedia("(min-width: 1200px)").matches) viewerRef.current?.focus();
          }}
        />
        <PdfPreview
          sheet={sheet}
          position={position}
          selection={selection}
          sheets={sheetsById}
          viewerRef={viewerRef}
          onSideChange={(side) => setSelection((current) => current ? { ...current, side } : null)}
          onReturn={() => {
            const button = sourceButtonRef.current;
            if (button?.isConnected) button.focus();
            else document.getElementById("discrepancy-title")?.focus();
          }}
        />
      </div>
    </main>
  );
}

export function App() {
  const [selectedProject, setSelectedProject] = useState<Project | null>(readSelectedProject);
  const createProjectInputRef = useRef<HTMLInputElement>(null);
  const selectProject = useCallback((project: Project | null) => {
    setSelectedProject(project);
  }, []);
  useEffect(() => {
    try {
      if (selectedProject) window.localStorage.setItem(selectedProjectStorageKey, JSON.stringify(selectedProject));
      else window.localStorage.removeItem(selectedProjectStorageKey);
    } catch {
      // выбор проекта продолжает работать, даже если хранилище браузера недоступно
    }
  }, [selectedProject]);
  return (
    <div className="app-shell">
      <ProjectSidebar
        selected={selectedProject}
        onSelect={selectProject}
        createInputRef={createProjectInputRef}
      />
      {selectedProject ? (
        <Workspace key={selectedProject.id} project={selectedProject} />
      ) : (
        <main className="welcome">
          <div className="welcome-card">
            <p className="eyebrow">Начало работы</p>
            <h1>Создайте проект для сверки</h1>
            <p>Добавьте проектную и рабочую документацию, чтобы сопоставить позиции и подготовить черновик протокола. Уже созданный проект можно выбрать в боковой панели слева.</p>
            <button type="button" onClick={() => createProjectInputRef.current?.focus()}>Создать проект</button>
          </div>
        </main>
      )}
    </div>
  );
}
