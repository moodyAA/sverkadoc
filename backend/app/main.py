import asyncio
import json
import logging
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .config import settings
from .database import SessionLocal, get_session
from .models import (
    ComparisonRun,
    Discrepancy,
    DocumentSet,
    Job,
    MatchPair,
    Position,
    Project,
    Sheet,
    StoredFile,
)
from .schemas import (
    AmbiguityCandidatesOut,
    Box,
    ComparisonCreate,
    ComparisonRunOut,
    DiscrepancyOut,
    DiscrepancyPatch,
    DocumentSetOut,
    JobOut,
    PositionOut,
    PositionPatch,
    PositionSummary,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    ResolveAmbiguityIn,
    ResolveAmbiguityOut,
    SheetOut,
    SheetPatch,
)
from .services.comparison import ComparisonFinding, find_differences
from .services.pdf import PdfValidationError, extract_pdf_pages, extract_position_candidates
from .services.protocol import PositionSource, ProtocolContext, SourceFile, build_pdf, build_xlsx

logger = logging.getLogger(__name__)
app = FastAPI(title="СверкаДок API", version="0.1.0", openapi_url="/api/v1/openapi.json")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup() -> None:
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    app.state.job_tasks = set()
    with SessionLocal() as session:
        interrupted = list(session.scalars(select(Job).where(Job.status.in_(["queued", "running"]))))
        resumable: list[str] = []
        for job in interrupted:
            if job.task_type == "process_document_set" and job.payload:
                job.status = "queued"
                job.message = "Задача восстановлена после перезапуска"
                resumable.append(job.id)
            else:
                job.status = "failed"
                job.progress = 100
                job.message = "Обработка прервана перезапуском приложения. Повторите действие."
        if interrupted:
            session.commit()
    for job_id in resumable:
        task = asyncio.create_task(asyncio.to_thread(_process_document_set_from_payload, job_id))
        app.state.job_tasks.add(task)
        task.add_done_callback(app.state.job_tasks.discard)


@app.on_event("shutdown")
async def shutdown() -> None:
    tasks = list(getattr(app.state, "job_tasks", set()))
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/v1/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, session: Session = Depends(get_session)) -> Project:
    project = Project(name=payload.name)
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@app.get("/api/v1/projects", response_model=list[ProjectOut])
def list_projects(session: Session = Depends(get_session)) -> list[Project]:
    return list(session.scalars(select(Project).order_by(Project.created_at.desc())))


@app.get("/api/v1/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, session: Session = Depends(get_session)) -> Project:
    return _project_or_404(session, project_id)


@app.patch("/api/v1/projects/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: str, payload: ProjectUpdate, session: Session = Depends(get_session)
) -> Project:
    project = _project_or_404(session, project_id)
    project.name = payload.name
    session.commit()
    session.refresh(project)
    return project


@app.post("/api/v1/projects/{project_id}/archive", response_model=ProjectOut)
def archive_project(project_id: str, session: Session = Depends(get_session)) -> Project:
    project = _project_or_404(session, project_id)
    project.archived_at = datetime.now(UTC)
    session.commit()
    session.refresh(project)
    return project


@app.post("/api/v1/projects/{project_id}/restore", response_model=ProjectOut)
def restore_project(project_id: str, session: Session = Depends(get_session)) -> Project:
    project = _project_or_404(session, project_id)
    project.archived_at = None
    session.commit()
    session.refresh(project)
    return project


@app.delete("/api/v1/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: str, session: Session = Depends(get_session)) -> Response:
    _project_or_404(session, project_id)
    document_set_ids = list(session.scalars(select(DocumentSet.id).where(DocumentSet.project_id == project_id)))
    sheet_ids = list(session.scalars(select(Sheet.id).where(Sheet.document_set_id.in_(document_set_ids)))) if document_set_ids else []
    stored_paths = list(
        session.scalars(select(StoredFile.storage_path).where(StoredFile.document_set_id.in_(document_set_ids)))
    ) if document_set_ids else []
    jobs = list(session.scalars(select(Job).where(Job.project_id == project_id)))
    if any(job.status in {"queued", "running"} for job in jobs):
        raise HTTPException(
            status_code=409,
            detail="Нельзя удалить проект, пока обрабатывается комплект. Дождитесь завершения задачи.",
        )
    staged_paths: list[Path] = []
    for job in jobs:
        if not job.payload:
            continue
        try:
            payload = json.loads(job.payload)
            staged_paths.extend(Path(item["path"]) for item in payload.get("files", []))
        except (TypeError, ValueError, KeyError):
            continue

    run_ids = list(session.scalars(select(ComparisonRun.id).where(ComparisonRun.project_id == project_id)))
    if run_ids:
        session.query(MatchPair).filter(MatchPair.comparison_run_id.in_(run_ids)).delete(synchronize_session=False)
    session.query(Discrepancy).filter(Discrepancy.project_id == project_id).delete(synchronize_session=False)
    if run_ids:
        session.query(ComparisonRun).filter(ComparisonRun.id.in_(run_ids)).delete(synchronize_session=False)
    session.query(Job).filter(Job.project_id == project_id).delete(synchronize_session=False)
    if sheet_ids:
        session.query(Position).filter(Position.sheet_id.in_(sheet_ids)).delete(synchronize_session=False)
        session.query(Sheet).filter(Sheet.id.in_(sheet_ids)).delete(synchronize_session=False)
    if document_set_ids:
        session.query(StoredFile).filter(StoredFile.document_set_id.in_(document_set_ids)).delete(synchronize_session=False)
        session.query(DocumentSet).filter(DocumentSet.id.in_(document_set_ids)).delete(synchronize_session=False)
    session.query(Project).filter(Project.id == project_id).delete(synchronize_session=False)
    session.commit()

    for stored_path in stored_paths:
        Path(stored_path).unlink(missing_ok=True)
    for staged_path in staged_paths:
        staged_path.unlink(missing_ok=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/api/v1/projects/{project_id}/document-sets", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def upload_document_set(
    project_id: str,
    background_tasks: BackgroundTasks,
    type: Literal["PD", "RD"] = Form(...),
    files: list[UploadFile] = File(...),
    session: Session = Depends(get_session),
) -> JobOut:
    _project_or_404(session, project_id)
    if not files:
        raise HTTPException(status_code=422, detail="Добавьте хотя бы один PDF")
    uploads: list[tuple[str, bytes]] = []
    uploaded_names: set[str] = set()
    total_bytes = 0
    for upload in files:
        if not upload.filename or not upload.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=422, detail="Разрешены только PDF-файлы")
        safe_name = Path(upload.filename).name
        if safe_name in uploaded_names:
            raise HTTPException(status_code=422, detail=f"Повторяющееся имя файла: {safe_name}")
        uploaded_names.add(safe_name)
        remaining_bytes = settings.max_upload_total_bytes - total_bytes
        content = await upload.read(min(settings.max_upload_bytes, remaining_bytes) + 1)
        if not content:
            raise HTTPException(status_code=422, detail=f"Файл {upload.filename} пуст")
        if len(content) > settings.max_upload_bytes:
            limit_mb = settings.max_upload_bytes / (1024 * 1024)
            raise HTTPException(
                status_code=422,
                detail=f"Файл {safe_name} превышает допустимый размер {limit_mb:g} МБ",
            )
        total_bytes += len(content)
        if total_bytes > settings.max_upload_total_bytes:
            limit_mb = settings.max_upload_total_bytes / (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"Общий размер PDF в комплекте превышает {limit_mb:g} МБ",
            )
        uploads.append((safe_name, content))

    for safe_name, content in uploads:
        try:
            extract_pdf_pages(content)
        except PdfValidationError as error:
            raise HTTPException(status_code=422, detail=f"{safe_name}: {error}") from error

    job = Job(project_id=project_id, task_type="process_document_set", status="queued", progress=0, message="Комплект ожидает обработки")
    document_set = DocumentSet(project_id=project_id, type=type)
    session.add_all([job, document_set])
    session.flush()
    staged_files: list[dict[str, str]] = []
    try:
        staging_dir = settings.storage_dir / "staging"
        staging_dir.mkdir(parents=True, exist_ok=True)
        for index, (safe_name, content) in enumerate(uploads):
            staged_path = staging_dir / f"{job.id}-{index}.pdf"
            staged_path.write_bytes(content)
            staged_files.append({"name": safe_name, "path": str(staged_path)})
        job.payload = json.dumps({"document_set_id": document_set.id, "files": staged_files})
        session.commit()
        session.refresh(job)
    except Exception:
        session.rollback()
        for item in staged_files:
            Path(item["path"]).unlink(missing_ok=True)
        raise
    background_tasks.add_task(_process_document_set_from_payload, job.id)
    return _job_out(job)


def _process_document_set_from_payload(job_id: str) -> None:
    staged: list[tuple[str, Path]] = []
    cleanup_paths: set[Path] = set()
    document_paths: set[Path] = set()
    document_set_id: str | None = None
    with SessionLocal() as session:
        job = session.get(Job, job_id)
        if not job or job.task_type != "process_document_set" or job.status not in {"queued", "running"}:
            return
        error_message = "Не удалось восстановить файлы задачи. Загрузите комплект повторно."
        try:
            payload = json.loads(job.payload or "{}")
            stored_set_id = payload["document_set_id"]
            if not isinstance(stored_set_id, str):
                raise TypeError("некорректный комплект в задаче")
            document_set = session.get(DocumentSet, stored_set_id)
            if not document_set or document_set.project_id != job.project_id:
                raise ValueError("комплект задачи не найден")
            document_set_id = document_set.id
            for item in payload["files"]:
                name = item["name"]
                staged.append((name, Path(item["path"])))
                document_paths.add(settings.storage_dir / f"{document_set_id}-{name}")
            uploads = [(name, path.read_bytes()) for name, path in staged]

            error_message = "Не удалось обработать комплект"
            job.status, job.progress, job.message = "running", 10, "Обработка PDF началась"
            session.commit()

            # убрать записи, которые могли остаться от прошлой обработки по файлам.
            previous_paths = _clear_document_set_contents(session, document_set_id)
            sheet_count, position_count = _process_document_set(session, document_set_id, uploads)
            job.status, job.progress, job.message = "succeeded", 100, f"Комплект обработан: {position_count} позиций"
            job.result = json.dumps({
                "document_set_id": document_set_id,
                "file_count": len(uploads),
                "file_names": [name for name, _ in uploads],
                "sheet_count": sheet_count,
                "position_count": position_count,
            })
            job.payload = None
            session.commit()
        except Exception as error:  # noqa: BLE001 - обновить состояние задачи и убрать неполный комплект.
            session.rollback()
            if document_set_id:
                cleanup_paths.update(_clear_document_set_contents(session, document_set_id))
                session.query(DocumentSet).filter(DocumentSet.id == document_set_id).delete(synchronize_session=False)
            message = str(error) if isinstance(error, PdfValidationError) else error_message
            job.status, job.progress, job.message = "failed", 100, message
            job.payload = None
            job.result = None
            session.commit()
            cleanup_paths.update(document_paths)
        else:
            cleanup_paths.update(previous_paths - document_paths)

    cleanup_paths.update(path for _, path in staged)
    for path in cleanup_paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("не удалось удалить временный файл %s", path, exc_info=True)


def _process_document_set(session: Session, document_set_id: str, uploads: list[tuple[str, bytes]]) -> tuple[int, int]:
    sheet_count = 0
    position_count = 0
    for safe_name, content in uploads:
        target = settings.storage_dir / f"{document_set_id}-{safe_name}"
        target.write_bytes(content)
        session.add(StoredFile(document_set_id=document_set_id, original_name=safe_name, storage_path=str(target)))
        for page in extract_pdf_pages(content):
            sheet = Sheet(
                document_set_id=document_set_id,
                page_number=page.page_number,
                code=page.code,
                section=page.section,
                mark=page.mark,
                file_name=safe_name,
            )
            session.add(sheet)
            session.flush()
            candidates = extract_position_candidates(page)
            position_count += len(candidates)
            _store_position_candidates(session, sheet, candidates)
            sheet_count += 1
    if position_count == 0:
        raise PdfValidationError(
            "Не удалось извлечь ни одной позиции спецификации; комплект нельзя считать обработанным"
        )
    return sheet_count, position_count


def _processing_document_set_ids(session: Session, project_id: str) -> set[str]:
    ids: set[str] = set()
    payloads = session.scalars(select(Job.payload).where(
        Job.project_id == project_id,
        Job.task_type == "process_document_set",
        Job.status.in_(("queued", "running")),
        Job.payload.is_not(None),
    ))
    for payload in payloads:
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("document_set_id"), str):
            ids.add(data["document_set_id"])
    return ids


@app.get("/api/v1/projects/{project_id}/document-sets", response_model=list[DocumentSetOut])
def list_document_sets(project_id: str, session: Session = Depends(get_session)) -> list[DocumentSetOut]:
    _project_or_404(session, project_id)
    processing_ids = _processing_document_set_ids(session, project_id)
    document_sets = [
        item for item in session.scalars(select(DocumentSet).where(DocumentSet.project_id == project_id))
        if item.id not in processing_ids
    ]
    upload_order: dict[str, list[str]] = {}
    for job_result in session.scalars(select(Job.result).where(Job.project_id == project_id, Job.result.is_not(None))):
        try:
            result_data = json.loads(job_result)
        except (TypeError, ValueError):
            continue
        if isinstance(result_data, dict) and isinstance(result_data.get("file_names"), list):
            upload_order[result_data.get("document_set_id", "")] = result_data["file_names"]
    result: list[DocumentSetOut] = []
    for document_set in document_sets:
        stored_files = list(session.scalars(select(StoredFile).where(StoredFile.document_set_id == document_set.id)))
        names = [item.original_name for item in stored_files]
        ordered_names = upload_order.get(document_set.id)
        if ordered_names is not None and sorted(ordered_names) == sorted(names):
            names = ordered_names
        result.append(DocumentSetOut(
            id=document_set.id,
            type=document_set.type,
            file_count=len(stored_files),
            file_names=names,
            sheet_count=len(list(session.scalars(select(Sheet).where(Sheet.document_set_id == document_set.id)))),
            created_at=document_set.created_at,
        ))
    return result


@app.delete("/api/v1/projects/{project_id}/document-sets/{document_set_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document_set(project_id: str, document_set_id: str, session: Session = Depends(get_session)) -> Response:
    _project_or_404(session, project_id)
    document_set = session.get(DocumentSet, document_set_id)
    if not document_set or document_set.project_id != project_id:
        raise _not_found()

    jobs = list(session.scalars(select(Job).where(Job.project_id == project_id)))
    if any(job.status in {"queued", "running"} for job in jobs):
        raise HTTPException(
            status_code=409,
            detail="Нельзя удалить комплект, пока выполняется задача проекта. Дождитесь её завершения.",
        )

    stored_paths = list(session.scalars(
        select(StoredFile.storage_path).where(StoredFile.document_set_id == document_set_id)
    ))
    sheet_ids = list(session.scalars(select(Sheet.id).where(Sheet.document_set_id == document_set_id)))
    position_ids = list(session.scalars(select(Position.id).where(Position.sheet_id.in_(sheet_ids)))) if sheet_ids else []
    run_ids = list(session.scalars(
        select(ComparisonRun.id).where(
            ComparisonRun.project_id == project_id,
            or_(ComparisonRun.left_document_set_id == document_set_id,
                ComparisonRun.right_document_set_id == document_set_id),
        )
    ))

    if run_ids:
        session.query(MatchPair).filter(MatchPair.comparison_run_id.in_(run_ids)).delete(synchronize_session=False)
    discrepancy_conditions = []
    if run_ids:
        discrepancy_conditions.append(Discrepancy.comparison_run_id.in_(run_ids))
    if position_ids:
        discrepancy_conditions.extend((
            Discrepancy.left_position_id.in_(position_ids),
            Discrepancy.right_position_id.in_(position_ids),
        ))
    if sheet_ids:
        discrepancy_conditions.append(Discrepancy.sheet_id.in_(sheet_ids))
    if discrepancy_conditions:
        session.query(Discrepancy).filter(or_(*discrepancy_conditions)).delete(synchronize_session=False)
    if run_ids:
        session.query(ComparisonRun).filter(ComparisonRun.id.in_(run_ids)).delete(synchronize_session=False)
    if position_ids:
        session.query(Position).filter(Position.id.in_(position_ids)).delete(synchronize_session=False)
    if sheet_ids:
        session.query(Sheet).filter(Sheet.id.in_(sheet_ids)).delete(synchronize_session=False)
    session.query(StoredFile).filter(StoredFile.document_set_id == document_set_id).delete(synchronize_session=False)
    session.delete(document_set)

    for job in jobs:
        if not job.result:
            continue
        try:
            result = json.loads(job.result)
        except (TypeError, ValueError):
            continue
        if isinstance(result, dict) and (
            result.get("document_set_id") == document_set_id or result.get("comparison_run_id") in run_ids
        ):
            session.delete(job)
    session.commit()

    for stored_path in stored_paths:
        Path(stored_path).unlink(missing_ok=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/v1/projects/{project_id}/sheets", response_model=list[SheetOut])
def list_sheets(
    project_id: str,
    document_set_id: str | None = None,
    query: str | None = None,
    section: str | None = None,
    mark: str | None = None,
    session: Session = Depends(get_session),
) -> list[Sheet]:
    _project_or_404(session, project_id)
    document_ids = _document_set_ids(session, project_id, document_set_id)
    statement = select(Sheet).where(Sheet.document_set_id.in_(document_ids))
    for column, value in ((Sheet.section, section), (Sheet.mark, mark)):
        if value:
            statement = statement.where(column.ilike(f"%{value}%"))
    if query:
        statement = statement.where((Sheet.code.ilike(f"%{query}%")) | (Sheet.file_name.ilike(f"%{query}%")))
    return list(session.scalars(statement.order_by(Sheet.page_number)))


@app.patch("/api/v1/sheets/{sheet_id}", response_model=SheetOut)
def update_sheet(sheet_id: str, payload: SheetPatch, session: Session = Depends(get_session)) -> Sheet:
    sheet = session.get(Sheet, sheet_id)
    if not sheet:
        raise _not_found()
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(sheet, field, value)
    session.commit()
    session.refresh(sheet)
    return sheet


@app.get("/api/v1/sheets/{sheet_id}/file")
def get_sheet_file(sheet_id: str, session: Session = Depends(get_session)) -> FileResponse:
    """вернуть исходный pdf, которому принадлежит выбранный лист."""
    sheet = session.get(Sheet, sheet_id)
    if not sheet:
        raise _not_found()
    stored_file = session.scalar(
        select(StoredFile)
        .where(StoredFile.document_set_id == sheet.document_set_id)
        .where(StoredFile.original_name == sheet.file_name)
    )
    if not stored_file:
        raise _not_found()
    source_path = Path(stored_file.storage_path)
    if not source_path.is_file():
        raise HTTPException(status_code=404, detail="Source PDF is unavailable")
    return FileResponse(source_path, media_type="application/pdf", filename=stored_file.original_name)


@app.get("/api/v1/projects/{project_id}/positions", response_model=list[PositionOut])
def list_positions(
    project_id: str,
    document_set_id: str | None = None,
    sheet_id: str | None = None,
    query: str | None = None,
    mark: str | None = None,
    session: Session = Depends(get_session),
) -> list[PositionOut]:
    _project_or_404(session, project_id)
    document_ids = _document_set_ids(session, project_id, document_set_id)
    sheet_ids = [sheet_id] if sheet_id else list(session.scalars(select(Sheet.id).where(Sheet.document_set_id.in_(document_ids))))
    statement = select(Position).where(Position.sheet_id.in_(sheet_ids))
    if mark:
        statement = statement.where(Position.mark.ilike(f"%{mark}%"))
    if query:
        statement = statement.where((Position.name.ilike(f"%{query}%")) | (Position.mark.ilike(f"%{query}%")))
    return [_position_out(item) for item in session.scalars(statement)]


@app.patch("/api/v1/positions/{position_id}", response_model=PositionOut)
def update_position(
    position_id: str,
    payload: PositionPatch,
    session: Session = Depends(get_session),
) -> PositionOut:
    position = session.get(Position, position_id)
    if not position:
        raise _not_found()
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="Укажите поле позиции или статус проверки")
    if "name" in changes and changes["name"] is None:
        raise HTTPException(status_code=422, detail="Наименование позиции не может быть пустым")
    if "review_status" in changes and changes["review_status"] is None:
        raise HTTPException(status_code=422, detail="Укажите статус проверки позиции")
    for field, value in changes.items():
        setattr(position, field, value)
    if any(field != "review_status" for field in changes) and "review_status" not in changes:
        position.review_status = "edited"
    session.commit()
    session.refresh(position)
    return _position_out(position)


@app.post("/api/v1/projects/{project_id}/comparisons", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def compare_document_sets(project_id: str, payload: ComparisonCreate, session: Session = Depends(get_session)) -> JobOut:
    _project_or_404(session, project_id)
    left, right = session.get(DocumentSet, payload.left_document_set_id), session.get(DocumentSet, payload.right_document_set_id)
    if not left or not right or left.project_id != project_id or right.project_id != project_id:
        raise _not_found()
    if {left.id, right.id} & _processing_document_set_ids(session, project_id):
        raise HTTPException(status_code=409, detail="Комплект ещё обрабатывается. Дождитесь завершения загрузки.")
    if left.id == right.id:
        raise HTTPException(status_code=422, detail="Нельзя сравнивать комплект сам с собой")
    if left.type != "PD" or right.type != "RD":
        raise HTTPException(status_code=422, detail="Для сверки выберите исходный комплект ПД и сравниваемый комплект РД")
    run = ComparisonRun(
        project_id=project_id,
        left_document_set_id=left.id,
        right_document_set_id=right.id,
        status="running",
        discrepancy_count=0,
    )
    session.add(run)
    session.flush()
    job = Job(project_id=project_id, status="running", progress=20, message="Сопоставление позиций")
    session.add(job)
    left_positions = _positions_for_set(session, left.id)
    right_positions = _positions_for_set(session, right.id)
    run_findings = 0
    stored_pairs: set[tuple[str, str]] = set()
    for finding in find_differences(left_positions, right_positions):
        if finding.type == "matched":
            _store_match_pair(session, run.id, finding.left, finding.right, finding.match_method, finding.match_score)
            continue
        if finding.match_method and finding.left and finding.right:
            pair_key = (finding.left.id, finding.right.id)
            if pair_key not in stored_pairs:
                _store_match_pair(session, run.id, finding.left, finding.right, finding.match_method, finding.match_score)
                stored_pairs.add(pair_key)
        position = finding.left or finding.right
        run_findings += 1
        session.add(
            Discrepancy(
                project_id=project_id,
                comparison_run_id=run.id,
                type=finding.type,
                criticality="critical" if finding.type in {"missing", "extra", "parameter_mismatch"} else "non_critical",
                field=finding.field,
                expected=finding.expected,
                actual=finding.actual,
                left_position_id=getattr(finding.left, "id", None),
                right_position_id=getattr(finding.right, "id", None),
                sheet_id=getattr(position, "sheet_id", None),
                bbox_page=getattr(position, "bbox_page", None),
                bbox_x=getattr(position, "bbox_x", None),
                bbox_y=getattr(position, "bbox_y", None),
                bbox_width=getattr(position, "bbox_width", None),
                bbox_height=getattr(position, "bbox_height", None),
                candidate_left_ids=[item.id for item in finding.candidate_left] or None,
                candidate_right_ids=[item.id for item in finding.candidate_right] or None,
                left_position_snapshot=_position_snapshot(finding.left),
                right_position_snapshot=_position_snapshot(finding.right),
                candidate_left_snapshots=[_position_out_snapshot(item) for item in finding.candidate_left] or None,
                candidate_right_snapshots=[_position_out_snapshot(item) for item in finding.candidate_right] or None,
            )
        )
    session.flush()
    run.status, run.discrepancy_count = "succeeded", run_findings
    job.status, job.progress, job.message, job.result = "succeeded", 100, "Сверка завершена", json.dumps({"comparison_run_id": run.id, "discrepancy_count": run_findings})
    session.commit()
    return _job_out(job)


@app.get("/api/v1/projects/{project_id}/comparison-runs", response_model=list[ComparisonRunOut])
def list_comparison_runs(project_id: str, session: Session = Depends(get_session)) -> list[ComparisonRunOut]:
    _project_or_404(session, project_id)
    runs = session.scalars(
        select(ComparisonRun).where(ComparisonRun.project_id == project_id).order_by(ComparisonRun.created_at.desc())
    )
    return [
        ComparisonRunOut(
            id=run.id,
            left_document_set_id=run.left_document_set_id,
            right_document_set_id=run.right_document_set_id,
            created_at=run.created_at,
            finding_count=run.discrepancy_count,
        )
        for run in runs
    ]


@app.get("/api/v1/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, session: Session = Depends(get_session)) -> JobOut:
    job = session.get(Job, job_id)
    if not job:
        raise _not_found()
    return _job_out(job)


@app.get("/api/v1/projects/{project_id}/discrepancies", response_model=list[DiscrepancyOut])
def list_discrepancies(
    project_id: str,
    type: Literal["missing", "extra", "parameter_mismatch", "ambiguous_match"] | None = None,
    criticality: Literal["critical", "non_critical"] | None = None,
    status: Literal["pending", "confirmed", "rejected"] | None = None,
    sheet_id: str | None = None,
    run_id: str | None = None,
    session: Session = Depends(get_session),
) -> list[DiscrepancyOut]:
    _project_or_404(session, project_id)
    statement = select(Discrepancy).where(Discrepancy.project_id == project_id)
    if run_id:
        run = session.get(ComparisonRun, run_id)
        if not run or run.project_id != project_id:
            raise _not_found()
        statement = statement.where(Discrepancy.comparison_run_id == run_id)
    else:
        latest = session.scalar(
            select(ComparisonRun).where(ComparisonRun.project_id == project_id).order_by(ComparisonRun.created_at.desc())
        )
        if latest:
            statement = statement.where(Discrepancy.comparison_run_id == latest.id)
    for column, value in ((Discrepancy.type, type), (Discrepancy.criticality, criticality), (Discrepancy.status, status), (Discrepancy.sheet_id, sheet_id)):
        if value:
            statement = statement.where(column == value)
    return [_discrepancy_out(session, item) for item in session.scalars(statement)]


@app.get("/api/v1/discrepancies/{discrepancy_id}/candidates", response_model=AmbiguityCandidatesOut)
def get_ambiguity_candidates(discrepancy_id: str, session: Session = Depends(get_session)) -> AmbiguityCandidatesOut:
    discrepancy = session.get(Discrepancy, discrepancy_id)
    if not discrepancy:
        raise _not_found()
    if discrepancy.type != "ambiguous_match":
        raise HTTPException(status_code=422, detail="Кандидаты доступны только для неоднозначной марки")
    left_ids = (
        discrepancy.candidate_left_ids
        if discrepancy.candidate_left_ids is not None
        else ([discrepancy.left_position_id] if discrepancy.left_position_id else [])
    )
    right_ids = (
        discrepancy.candidate_right_ids
        if discrepancy.candidate_right_ids is not None
        else ([discrepancy.right_position_id] if discrepancy.right_position_id else [])
    )
    left_positions = _ambiguity_candidates(session, discrepancy, "left", left_ids)
    right_positions = _ambiguity_candidates(session, discrepancy, "right", right_ids)
    return AmbiguityCandidatesOut(
        discrepancy_id=discrepancy.id,
        mark=(left_positions[0].mark if left_positions and left_positions[0] else None)
        or (right_positions[0].mark if right_positions and right_positions[0] else None),
        left_positions=left_positions,
        right_positions=right_positions,
    )


@app.post("/api/v1/discrepancies/{discrepancy_id}/resolve", response_model=ResolveAmbiguityOut)
def resolve_ambiguity(
    discrepancy_id: str,
    payload: ResolveAmbiguityIn,
    session: Session = Depends(get_session),
) -> ResolveAmbiguityOut:
    discrepancy = session.get(Discrepancy, discrepancy_id)
    if not discrepancy:
        raise _not_found()
    if discrepancy.type != "ambiguous_match" or not discrepancy.comparison_run_id:
        raise HTTPException(status_code=422, detail="Расхождение не является неоднозначной группой")
    if discrepancy.status != "pending":
        raise HTTPException(status_code=409, detail="Эта группа уже обработана инспектором")
    run = session.get(ComparisonRun, discrepancy.comparison_run_id)
    left = session.get(Position, payload.left_position_id)
    right = session.get(Position, payload.right_position_id)
    left_sheet = session.get(Sheet, left.sheet_id) if left else None
    right_sheet = session.get(Sheet, right.sheet_id) if right else None
    if (
        not run or not left or not right or not left_sheet or not right_sheet
        or left_sheet.document_set_id != run.left_document_set_id
        or right_sheet.document_set_id != run.right_document_set_id
        or payload.left_position_id not in (discrepancy.candidate_left_ids or [])
        or payload.right_position_id not in (discrepancy.candidate_right_ids or [])
    ):
        raise HTTPException(status_code=422, detail="Выберите позиции из списка кандидатов этой сверки")

    left_snapshot = _candidate_summary_for_id(session, discrepancy, "left", left.id)
    right_snapshot = _candidate_summary_for_id(session, discrepancy, "right", right.id)
    left_evidence = left_snapshot or _position_summary(left)
    right_evidence = right_snapshot or _position_summary(right)

    pair = session.scalar(
        select(MatchPair).where(
            MatchPair.comparison_run_id == run.id,
            MatchPair.left_position_id == left.id,
            MatchPair.right_position_id == right.id,
        )
    )
    pair_created = False
    if not pair:
        pair = MatchPair(
            comparison_run_id=run.id,
            left_position_id=left.id,
            right_position_id=right.id,
            method="manual",
            score=1.0,
        )
        session.add(pair)
        session.flush()
        pair_created = True
    left_candidates = list(discrepancy.candidate_left_ids or [])
    right_candidates = list(discrepancy.candidate_right_ids or [])
    left_index = left_candidates.index(left.id)
    right_index = right_candidates.index(right.id)
    findings_out: list[DiscrepancyOut] = []
    for finding in find_differences([left_evidence], [right_evidence]):
        if finding.type == "matched":
            continue
        mismatch = Discrepancy(
            project_id=discrepancy.project_id,
            comparison_run_id=run.id,
            type=finding.type,
            criticality="critical",
            status="pending",
            field=finding.field,
            expected=finding.expected,
            actual=finding.actual,
            left_position_id=left.id,
            right_position_id=right.id,
            sheet_id=left_evidence.sheet_id,
            bbox_page=left_evidence.bbox.page if left_evidence.bbox else None,
            bbox_x=left_evidence.bbox.x if left_evidence.bbox else None,
            bbox_y=left_evidence.bbox.y if left_evidence.bbox else None,
            bbox_width=left_evidence.bbox.width if left_evidence.bbox else None,
            bbox_height=left_evidence.bbox.height if left_evidence.bbox else None,
            left_position_snapshot=_position_snapshot(left_evidence),
            right_position_snapshot=_position_snapshot(right_evidence),
        )
        session.add(mismatch)
        session.flush()
        findings_out.append(_discrepancy_out(session, mismatch))
    remaining_left = [item_id for item_id in (discrepancy.candidate_left_ids or []) if item_id != left.id]
    remaining_right = [item_id for item_id in (discrepancy.candidate_right_ids or []) if item_id != right.id]
    old_left_snapshots = discrepancy.candidate_left_snapshots or _candidate_snapshots_for_ids(session, left_candidates)
    old_right_snapshots = discrepancy.candidate_right_snapshots or _candidate_snapshots_for_ids(session, right_candidates)
    left_snapshot_by_id = {item["id"]: item for item in old_left_snapshots if item.get("id")}
    right_snapshot_by_id = {item["id"]: item for item in old_right_snapshots if item.get("id")}
    discrepancy.candidate_left_ids = remaining_left
    discrepancy.candidate_right_ids = remaining_right
    discrepancy.candidate_left_snapshots = [
        left_snapshot_by_id[item_id] for item_id in remaining_left if item_id in left_snapshot_by_id
    ]
    discrepancy.candidate_right_snapshots = [
        right_snapshot_by_id[item_id] for item_id in remaining_right if item_id in right_snapshot_by_id
    ]
    if remaining_left and remaining_right:
        # оставить группу открытой, чтобы инспектор сопоставил остальные позиции.
        discrepancy.left_position_id = remaining_left[0]
        discrepancy.right_position_id = remaining_right[0]
        discrepancy.comment = "Пара сопоставлена вручную; выберите следующую пару в группе"
        left_sample = _position_summary_from_snapshot(discrepancy.candidate_left_snapshots[0])
        if left_sample:
            discrepancy.sheet_id = left_sample.sheet_id
            discrepancy.bbox_page = left_sample.bbox.page if left_sample.bbox else None
            discrepancy.bbox_x = left_sample.bbox.x if left_sample.bbox else None
            discrepancy.bbox_y = left_sample.bbox.y if left_sample.bbox else None
            discrepancy.bbox_width = left_sample.bbox.width if left_sample.bbox else None
            discrepancy.bbox_height = left_sample.bbox.height if left_sample.bbox else None
            discrepancy.left_position_snapshot = _position_snapshot(left_sample)
        right_sample = _position_summary_from_snapshot(discrepancy.candidate_right_snapshots[0])
        if right_sample:
            discrepancy.right_position_snapshot = _position_snapshot(right_sample)
    else:
        discrepancy.status = "confirmed"
        discrepancy.left_position_id = left.id
        discrepancy.right_position_id = right.id
        discrepancy.sheet_id = left_evidence.sheet_id
        discrepancy.bbox_page = left_evidence.bbox.page if left_evidence.bbox else None
        discrepancy.bbox_x = left_evidence.bbox.x if left_evidence.bbox else None
        discrepancy.bbox_y = left_evidence.bbox.y if left_evidence.bbox else None
        discrepancy.bbox_width = left_evidence.bbox.width if left_evidence.bbox else None
        discrepancy.bbox_height = left_evidence.bbox.height if left_evidence.bbox else None
        discrepancy.left_position_snapshot = _position_snapshot(left_evidence)
        discrepancy.right_position_snapshot = _position_snapshot(right_evidence)
        discrepancy.comment = "Инспектор вручную сопоставил все позиции группы"
        for position_id in remaining_left:
            unmatched_position = session.get(Position, position_id)
            if unmatched_position:
                summary = _position_summary_from_snapshot(left_snapshot_by_id.get(position_id))
                findings_out.append(
                    _create_unmatched_finding(session, discrepancy, run, unmatched_position, "missing", summary)
                )
        for position_id in remaining_right:
            unmatched_position = session.get(Position, position_id)
            if unmatched_position:
                summary = _position_summary_from_snapshot(right_snapshot_by_id.get(position_id))
                findings_out.append(
                    _create_unmatched_finding(session, discrepancy, run, unmatched_position, "extra", summary)
                )
    run.discrepancy_count += len(findings_out)
    history = list(discrepancy.manual_resolution_history or [])
    history.append({
        "left_position_id": left.id,
        "right_position_id": right.id,
        "left_index": left_index,
        "right_index": right_index,
        "match_pair_id": pair.id,
        "match_pair_created": pair_created,
        "finding_ids": [item.id for item in findings_out],
        "previous_comment": None,
        "left_position_snapshot": _position_snapshot(left_evidence),
        "right_position_snapshot": _position_snapshot(right_evidence),
        "candidate_left_snapshots": old_left_snapshots,
        "candidate_right_snapshots": old_right_snapshots,
    })
    discrepancy.manual_resolution_history = history
    session.commit()
    session.refresh(discrepancy)
    return ResolveAmbiguityOut(discrepancy=_discrepancy_out(session, discrepancy), findings=findings_out)


@app.post(
    "/api/v1/discrepancies/{discrepancy_id}/undo-resolution",
    response_model=ResolveAmbiguityOut,
)
def undo_ambiguity_resolution(
    discrepancy_id: str, session: Session = Depends(get_session)
) -> ResolveAmbiguityOut:
    discrepancy = session.get(Discrepancy, discrepancy_id)
    if not discrepancy:
        raise _not_found()
    history = list(discrepancy.manual_resolution_history or [])
    if discrepancy.type != "ambiguous_match" or not history:
        raise HTTPException(status_code=409, detail="Нет ручной пары, которую можно изменить")

    last_pair = history[-1]
    finding_ids = last_pair.get("finding_ids", [])
    generated = list(session.scalars(select(Discrepancy).where(Discrepancy.id.in_(finding_ids)))) if finding_ids else []
    if any(item.status != "pending" for item in generated):
        raise HTTPException(
            status_code=409,
            detail="Нельзя изменить пару: сначала отмените решения по созданным расхождениям",
        )
    run = session.get(ComparisonRun, discrepancy.comparison_run_id) if discrepancy.comparison_run_id else None
    if not run:
        raise HTTPException(status_code=409, detail="Запуск сверки больше недоступен")

    left_id = last_pair["left_position_id"]
    right_id = last_pair["right_position_id"]
    left_candidates = list(discrepancy.candidate_left_ids or [])
    right_candidates = list(discrepancy.candidate_right_ids or [])
    if left_id not in left_candidates:
        left_candidates.insert(min(last_pair.get("left_index", len(left_candidates)), len(left_candidates)), left_id)
    if right_id not in right_candidates:
        right_candidates.insert(min(last_pair.get("right_index", len(right_candidates)), len(right_candidates)), right_id)
    discrepancy.candidate_left_ids = left_candidates
    discrepancy.candidate_right_ids = right_candidates
    discrepancy.candidate_left_snapshots = last_pair.get("candidate_left_snapshots") or _candidate_snapshots_for_ids(
        session, left_candidates
    )
    discrepancy.candidate_right_snapshots = last_pair.get("candidate_right_snapshots") or _candidate_snapshots_for_ids(
        session, right_candidates
    )
    discrepancy.left_position_id = left_id
    discrepancy.right_position_id = right_id
    discrepancy.status = "pending"
    discrepancy.comment = "Последняя пара отменена. Выберите соответствующие позиции заново."
    left = session.get(Position, left_id)
    left_summary = _position_summary_from_snapshot(last_pair.get("left_position_snapshot")) or _position_summary(left)
    if left:
        discrepancy.sheet_id = left_summary.sheet_id if left_summary else left.sheet_id
        discrepancy.bbox_page = left_summary.bbox.page if left_summary and left_summary.bbox else None
        discrepancy.bbox_x = left_summary.bbox.x if left_summary and left_summary.bbox else None
        discrepancy.bbox_y = left_summary.bbox.y if left_summary and left_summary.bbox else None
        discrepancy.bbox_width = left_summary.bbox.width if left_summary and left_summary.bbox else None
        discrepancy.bbox_height = left_summary.bbox.height if left_summary and left_summary.bbox else None
    discrepancy.left_position_snapshot = _position_snapshot(left_summary or left)
    right = session.get(Position, right_id)
    right_summary = _position_summary_from_snapshot(last_pair.get("right_position_snapshot")) or _position_summary(right)
    discrepancy.right_position_snapshot = _position_snapshot(right_summary or right)

    if finding_ids:
        session.query(Discrepancy).filter(Discrepancy.id.in_(finding_ids)).delete(synchronize_session=False)
    if last_pair.get("match_pair_created"):
        pair = session.get(MatchPair, last_pair.get("match_pair_id"))
        if pair:
            session.delete(pair)
    run.discrepancy_count = max(0, run.discrepancy_count - len(finding_ids))
    discrepancy.manual_resolution_history = history[:-1] or None
    session.commit()
    session.refresh(discrepancy)
    return ResolveAmbiguityOut(discrepancy=_discrepancy_out(session, discrepancy), findings=[])


@app.patch("/api/v1/discrepancies/{discrepancy_id}", response_model=DiscrepancyOut)
def update_discrepancy(discrepancy_id: str, payload: DiscrepancyPatch, session: Session = Depends(get_session)) -> DiscrepancyOut:
    discrepancy = session.get(Discrepancy, discrepancy_id)
    if not discrepancy:
        raise _not_found()
    if discrepancy.type == "ambiguous_match":
        raise HTTPException(status_code=422, detail="Сначала выберите позиции ПД и РД для этой группы")
    discrepancy.status, discrepancy.comment = payload.status, payload.comment
    session.commit()
    session.refresh(discrepancy)
    return _discrepancy_out(session, discrepancy)


def _create_unmatched_finding(
    session: Session,
    group: Discrepancy,
    run: ComparisonRun,
    position: Position,
    finding_type: str,
    position_snapshot: PositionSummary | None = None,
) -> DiscrepancyOut:
    evidence = position_snapshot or _position_summary(position)
    finding = Discrepancy(
        project_id=group.project_id,
        comparison_run_id=run.id,
        type=finding_type,
        criticality="critical",
        status="pending",
        left_position_id=position.id if finding_type == "missing" else None,
        right_position_id=position.id if finding_type == "extra" else None,
        sheet_id=evidence.sheet_id if evidence else position.sheet_id,
        bbox_page=evidence.bbox.page if evidence and evidence.bbox else None,
        bbox_x=evidence.bbox.x if evidence and evidence.bbox else None,
        bbox_y=evidence.bbox.y if evidence and evidence.bbox else None,
        bbox_width=evidence.bbox.width if evidence and evidence.bbox else None,
        bbox_height=evidence.bbox.height if evidence and evidence.bbox else None,
        left_position_snapshot=_position_snapshot(evidence) if finding_type == "missing" else None,
        right_position_snapshot=_position_snapshot(evidence) if finding_type == "extra" else None,
    )
    session.add(finding)
    session.flush()
    return _discrepancy_out(session, finding)


@app.get("/api/v1/projects/{project_id}/protocol")
def export_protocol(
    project_id: str,
    format: Literal["xlsx", "pdf"] = Query(...),
    run_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> Response:
    project = _project_or_404(session, project_id)
    if run_id:
        run = session.get(ComparisonRun, run_id)
        if not run or run.project_id != project_id:
            raise _not_found()
    else:
        run = session.scalar(
            select(ComparisonRun).where(ComparisonRun.project_id == project_id).order_by(ComparisonRun.created_at.desc())
        )
    discrepancies = list(session.scalars(
        select(Discrepancy).where(Discrepancy.comparison_run_id == run.id)
    )) if run else []
    type_order = {"parameter_mismatch": 0, "missing": 1, "extra": 2, "ambiguous_match": 3}
    discrepancies.sort(key=lambda item: (type_order.get(item.type, 9), item.id))
    locations = _protocol_locations(session, discrepancies)
    position_details = _protocol_position_details(session, discrepancies)
    context = _protocol_context(session, project, run)
    position_sources = _protocol_sources(session, position_details)
    if format == "xlsx":
        return Response(
            build_xlsx(discrepancies, locations, position_details, context, position_sources),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=protocol.xlsx"},
        )
    return Response(build_pdf(discrepancies, locations, position_details, context, position_sources), media_type="application/pdf", headers={"Content-Disposition": "attachment; filename=protocol.pdf"})


def _protocol_context(session: Session, project: Project, run: ComparisonRun | None) -> ProtocolContext:
    files: list[SourceFile] = []
    if run:
        for kind, document_set_id in (("ПД / КР", run.left_document_set_id), ("РД / КЖ", run.right_document_set_id)):
            stored = list(session.scalars(
                select(StoredFile)
                .where(StoredFile.document_set_id == document_set_id)
                .order_by(StoredFile.original_name, StoredFile.id)
            ))
            sheets = list(session.scalars(select(Sheet).where(Sheet.document_set_id == document_set_id)))
            sheet_counts = Counter(sheet.file_name for sheet in sheets)
            position_counts = Counter()
            if sheets:
                sheet_by_id = {sheet.id: sheet.file_name for sheet in sheets}
                for sheet_id in session.scalars(select(Position.sheet_id).where(Position.sheet_id.in_(sheet_by_id))):
                    position_counts[sheet_by_id[sheet_id]] += 1
            files.extend(
                SourceFile(kind, item.original_name, sheet_counts[item.original_name], position_counts[item.original_name])
                for item in stored
            )
    return ProtocolContext(project.name, run.id if run else None, run.created_at if run else None, datetime.now(UTC), tuple(files))


def _protocol_sources(
    session: Session,
    position_details: dict[str, tuple[dict[str, object] | None, dict[str, object] | None]],
) -> dict[str, tuple[PositionSource | None, PositionSource | None]]:
    sheet_ids = {
        side.get("sheet_id")
        for pair in position_details.values()
        for side in pair
        if side and side.get("sheet_id")
    }
    sheets = {sheet.id: sheet for sheet in session.scalars(select(Sheet).where(Sheet.id.in_(sheet_ids)))} if sheet_ids else {}

    def source(side: dict[str, object] | None) -> PositionSource | None:
        sheet = sheets.get(side.get("sheet_id")) if side else None
        return PositionSource(sheet.file_name, sheet.page_number) if sheet else None

    return {item_id: (source(pair[0]), source(pair[1])) for item_id, pair in position_details.items()}


def _project_or_404(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if not project:
        raise _not_found()
    return project


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Not found")


def _finding_key(finding: ComparisonFinding) -> tuple[str | None, ...]:
    return (
        finding.type,
        finding.field,
        finding.expected,
        finding.actual,
        getattr(getattr(finding, "left", None), "id", None),
        getattr(getattr(finding, "right", None), "id", None),
    )


def _discrepancy_key(item: Discrepancy) -> tuple[str | None, ...]:
    return (item.type, item.field, item.expected, item.actual, item.left_position_id, item.right_position_id)


def _document_set_ids(session: Session, project_id: str, requested_id: str | None) -> list[str]:
    processing_ids = _processing_document_set_ids(session, project_id)
    ids = [
        item for item in session.scalars(select(DocumentSet.id).where(DocumentSet.project_id == project_id))
        if item not in processing_ids
    ]
    if requested_id:
        if requested_id not in ids:
            raise _not_found()
        return [requested_id]
    return ids


def _positions_for_set(session: Session, document_set_id: str) -> list[Position]:
    sheet_ids = list(session.scalars(select(Sheet.id).where(Sheet.document_set_id == document_set_id)))
    return (
        list(
            session.scalars(
                select(Position)
                .where(Position.sheet_id.in_(sheet_ids))
                .where(Position.review_status != "excluded")
            )
        )
        if sheet_ids
        else []
    )


def _protocol_locations(session: Session, discrepancies: list[Discrepancy]) -> dict[str | None, tuple[str, str]]:
    sheet_ids = {item.sheet_id for item in discrepancies if item.sheet_id}
    sheets = {item.id: item for item in session.scalars(select(Sheet).where(Sheet.id.in_(sheet_ids)))} if sheet_ids else {}
    locations: dict[str | None, tuple[str, str]] = {None: ("не определено", "не определено")}
    for item in discrepancies:
        sheet = sheets.get(item.sheet_id)
        sheet_label = f"{sheet.section or 'раздел не определён'}, лист {sheet.page_number}" if sheet else "не определено"
        box = _box_from_model(item)
        zone = (
            f"стр. {box.page}: x={box.x:.3f}, y={box.y:.3f}, w={box.width:.3f}, h={box.height:.3f}"
            if box
            else "не определено"
        )
        locations[item.sheet_id] = (sheet_label, zone)
    return locations


def _protocol_position_details(
    session: Session, discrepancies: list[Discrepancy]
) -> dict[str, tuple[dict[str, object] | None, dict[str, object] | None]]:
    position_ids = {
        position_id
        for item in discrepancies
        for position_id in (item.left_position_id, item.right_position_id)
        if position_id
    }
    positions = {
        item.id: item
        for item in session.scalars(select(Position).where(Position.id.in_(position_ids)))
    } if position_ids else {}

    def summary(snapshot: dict | None, position_id: str | None) -> dict[str, object] | None:
        if snapshot:
            parsed = _position_summary_from_snapshot(snapshot)
            if parsed:
                return {
                    "mark": parsed.mark,
                    "name": parsed.name,
                    "material": parsed.material,
                    "size": parsed.size,
                    "quantity": parsed.quantity,
                    "unit": parsed.unit,
                    "sheet_id": parsed.sheet_id,
                }
        position = positions.get(position_id) if position_id else None
        if position is None:
            return None
        return {
            "mark": position.mark,
            "name": position.name,
            "material": position.material,
            "size": position.size,
            "quantity": position.quantity,
            "unit": position.unit,
            "sheet_id": position.sheet_id,
        }

    return {
        item.id: (
            summary(item.left_position_snapshot, item.left_position_id),
            summary(item.right_position_snapshot, item.right_position_id),
        )
        for item in discrepancies
    }


def _clear_document_set_contents(session: Session, document_set_id: str) -> set[Path]:
    """убрать записи файлов, листов и позиций из текущей транзакции."""
    paths = {
        Path(path) for path in session.scalars(
            select(StoredFile.storage_path).where(StoredFile.document_set_id == document_set_id)
        )
    }
    sheet_ids = list(session.scalars(select(Sheet.id).where(Sheet.document_set_id == document_set_id)))
    if sheet_ids:
        session.query(Position).filter(Position.sheet_id.in_(sheet_ids)).delete(synchronize_session=False)
    session.query(Sheet).filter(Sheet.document_set_id == document_set_id).delete(synchronize_session=False)
    session.query(StoredFile).filter(StoredFile.document_set_id == document_set_id).delete(synchronize_session=False)
    return paths


def _store_position_candidates(session: Session, sheet: Sheet, candidates: list[object]) -> None:
    for candidate in candidates:
        block = candidate.block
        session.add(
            Position(
                sheet_id=sheet.id,
                mark=candidate.mark,
                name=candidate.name,
                material=candidate.material,
                size=candidate.size,
                quantity=candidate.quantity,
                unit=candidate.unit,
                confidence=candidate.confidence,
                source_text=candidate.source_text,
                review_status="needs_review",
                bbox_page=sheet.page_number,
                bbox_x=block.x,
                bbox_y=block.y,
                bbox_width=block.width,
                bbox_height=block.height,
            )
        )


def _box_from_model(item: Position | Discrepancy) -> Box | None:
    values = (item.bbox_page, item.bbox_x, item.bbox_y, item.bbox_width, item.bbox_height)
    if any(value is None for value in values):
        return None
    return Box(page=values[0], x=values[1], y=values[2], width=values[3], height=values[4])


def _position_out(item: Position) -> PositionOut:
    return PositionOut(
        id=item.id, sheet_id=item.sheet_id, name=item.name, mark=item.mark, material=item.material, size=item.size,
        quantity=item.quantity, unit=item.unit, confidence=item.confidence, bbox=_box_from_model(item),
        source_text=item.source_text, review_status=item.review_status,
    )


def _position_out_snapshot(item: Position) -> dict:
    return _position_out(item).model_dump(mode="json")


def _position_out_from_snapshot(snapshot: dict | None) -> PositionOut | None:
    if not snapshot:
        return None
    try:
        return PositionOut.model_validate(snapshot)
    except ValidationError:
        return None


def _candidate_snapshots_for_ids(session: Session, position_ids: list[str]) -> list[dict]:
    snapshots = []
    for position_id in position_ids:
        position = session.get(Position, position_id)
        if position:
            snapshots.append(_position_out_snapshot(position))
    return snapshots


def _ambiguity_candidates(
    session: Session, discrepancy: Discrepancy, side: Literal["left", "right"], position_ids: list[str]
) -> list[PositionOut]:
    snapshots = getattr(discrepancy, f"candidate_{side}_snapshots")
    snapshots_by_id = {item.get("id"): item for item in snapshots or [] if item.get("id")}
    candidates = []
    for position_id in position_ids:
        snapshot = _position_out_from_snapshot(snapshots_by_id.get(position_id))
        if snapshot:
            candidates.append(snapshot)
            continue
        position = session.get(Position, position_id)
        if position:
            candidates.append(_position_out(position))
    return candidates


def _candidate_summary_for_id(
    session: Session, discrepancy: Discrepancy, side: Literal["left", "right"], position_id: str
) -> PositionSummary | None:
    snapshots = getattr(discrepancy, f"candidate_{side}_snapshots")
    snapshot = next((item for item in snapshots or [] if item.get("id") == position_id), None)
    if snapshot:
        summary = _position_summary_from_snapshot(snapshot)
        if summary:
            return summary
    position = session.get(Position, position_id)
    return _position_summary(position)


def _position_summary(item: Position | None) -> PositionSummary | None:
    if item is None:
        return None
    return PositionSummary(
        id=item.id,
        mark=item.mark,
        name=item.name,
        material=item.material,
        size=item.size,
        quantity=item.quantity,
        unit=item.unit,
        sheet_id=item.sheet_id,
        bbox=_box_from_model(item),
        source_text=item.source_text,
        confidence=item.confidence,
        review_status=item.review_status,
    )


def _position_snapshot(item: Position | PositionSummary | None) -> dict | None:
    summary = item if isinstance(item, PositionSummary) else _position_summary(item)
    return summary.model_dump(mode="json") if summary else None


def _position_summary_from_snapshot(snapshot: dict | None) -> PositionSummary | None:
    if not snapshot:
        return None
    try:
        return PositionSummary.model_validate(snapshot)
    except ValidationError:
        return None


def _discrepancy_out(session: Session, item: Discrepancy) -> DiscrepancyOut:
    history = item.manual_resolution_history or []
    last_finding_ids = history[-1].get("finding_ids", []) if history else []
    last_findings = list(session.scalars(select(Discrepancy.status).where(Discrepancy.id.in_(last_finding_ids)))) if last_finding_ids else []
    pair = None
    if item.comparison_run_id and item.left_position_id and item.right_position_id:
        pair = session.scalar(
            select(MatchPair)
            .where(MatchPair.comparison_run_id == item.comparison_run_id)
            .where(MatchPair.left_position_id == item.left_position_id)
            .where(MatchPair.right_position_id == item.right_position_id)
        )
    return DiscrepancyOut(
        id=item.id, project_id=item.project_id, type=item.type, criticality=item.criticality, status=item.status,
        field=item.field, expected=item.expected, actual=item.actual, left_position_id=item.left_position_id,
        right_position_id=item.right_position_id, sheet_id=item.sheet_id, bbox=_box_from_model(item), comment=item.comment,
        left_position=(
            _position_summary_from_snapshot(item.left_position_snapshot)
            or _position_summary(session.get(Position, item.left_position_id) if item.left_position_id else None)
        ),
        right_position=(
            _position_summary_from_snapshot(item.right_position_snapshot)
            or _position_summary(session.get(Position, item.right_position_id) if item.right_position_id else None)
        ),
        manual_pair_count=len(history),
        can_undo_resolution=item.type == "ambiguous_match" and bool(history) and all(status == "pending" for status in last_findings),
        match_method=pair.method if pair else None,
        match_score=pair.score if pair else None,
    )


def _store_match_pair(
    session: Session,
    run_id: str,
    left: Position,
    right: Position,
    method: str | None,
    score: float | None,
) -> MatchPair:
    existing = session.scalar(
        select(MatchPair)
        .where(MatchPair.comparison_run_id == run_id)
        .where(MatchPair.left_position_id == left.id)
        .where(MatchPair.right_position_id == right.id)
    )
    if existing:
        return existing
    pair = MatchPair(
        comparison_run_id=run_id,
        left_position_id=left.id,
        right_position_id=right.id,
        method=method or "manual",
        score=score if score is not None else 1.0,
    )
    session.add(pair)
    session.flush()
    return pair


def _job_out(item: Job) -> JobOut:
    return JobOut(
        id=item.id, status=item.status, progress=item.progress, message=item.message,
        result=json.loads(item.result) if item.result else None,
    )
