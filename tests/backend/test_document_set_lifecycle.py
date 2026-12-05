from __future__ import annotations

import json
from pathlib import Path

import pytest


def _upload(client, project_id: str, kind: str, pdf: bytes, *names: str) -> str:
    response = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": kind},
        files=[("files", (name, pdf, "application/pdf")) for name in names],
    )
    assert response.status_code == 202, response.text
    job = client.get(f"/api/v1/jobs/{response.json()['id']}")
    assert job.status_code == 200
    assert job.json()["status"] == "succeeded", job.text
    return job.json()["result"]["document_set_id"]


def _compare(client, project_id: str, pd_id: str, rd_id: str) -> str:
    response = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": pd_id, "right_document_set_id": rd_id},
    )
    assert response.status_code == 202, response.text
    job = client.get(f"/api/v1/jobs/{response.json()['id']}")
    assert job.status_code == 200
    assert job.json()["status"] == "succeeded", job.text
    return job.json()["result"]["comparison_run_id"]


def test_document_set_lists_original_file_names_in_upload_order(client, project_id: str, text_pdf: bytes) -> None:
    set_id = _upload(client, project_id, "PD", text_pdf, "kr-1.pdf", "kr-2.pdf")

    response = client.get(f"/api/v1/projects/{project_id}/document-sets")

    assert response.status_code == 200
    document_set = next(item for item in response.json() if item["id"] == set_id)
    assert document_set["file_count"] == 2
    assert document_set["file_names"] == ["kr-1.pdf", "kr-2.pdf"]


def test_delete_document_set_removes_only_its_runs_and_files(client, project_id: str, text_pdf: bytes) -> None:
    import fitz

    from app.database import SessionLocal
    from app.models import (
        ComparisonRun,
        Discrepancy,
        DocumentSet,
        MatchPair,
        Position,
        Sheet,
        StoredFile,
    )

    mismatch_document = fitz.open()
    mismatch_page = mismatch_document.new_page()
    mismatch_page.insert_text((72, 72), "FM-1 | Foundation plate | Concrete B25 | 3000x2000x300 | 3 | pcs")
    try:
        mismatch_pdf = mismatch_document.tobytes()
    finally:
        mismatch_document.close()

    removed_pd = _upload(client, project_id, "PD", text_pdf, "old-pd.pdf")
    kept_pd = _upload(client, project_id, "PD", text_pdf, "new-pd.pdf")
    first_rd = _upload(client, project_id, "RD", mismatch_pdf, "first-rd.pdf")
    kept_rd = _upload(client, project_id, "RD", mismatch_pdf, "kept-rd.pdf")
    removed_run = _compare(client, project_id, removed_pd, first_rd)
    kept_run = _compare(client, project_id, kept_pd, kept_rd)

    removed_findings = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={removed_run}"
    ).json()
    kept_findings = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={kept_run}"
    ).json()
    assert any(item["type"] == "parameter_mismatch" for item in removed_findings)
    assert any(item["type"] == "parameter_mismatch" for item in kept_findings)
    reviewed = client.patch(
        f"/api/v1/discrepancies/{removed_findings[0]['id']}",
        json={"status": "confirmed", "comment": "Проверено"},
    )
    assert reviewed.status_code == 200, reviewed.text

    with SessionLocal() as session:
        removed_file = session.query(StoredFile).filter_by(document_set_id=removed_pd).one()
        removed_path = Path(removed_file.storage_path)
        removed_sheet = session.query(Sheet).filter_by(document_set_id=removed_pd).one()
        removed_sheet_id = removed_sheet.id
        assert session.query(Position).filter_by(sheet_id=removed_sheet_id).count() > 0
        assert session.query(Discrepancy).filter_by(comparison_run_id=removed_run).count() > 0
        assert session.query(MatchPair).filter_by(comparison_run_id=removed_run).count() > 0
        assert session.query(Discrepancy).filter_by(comparison_run_id=kept_run).count() > 0
        assert session.query(MatchPair).filter_by(comparison_run_id=kept_run).count() > 0
        assert removed_path.exists()

    deleted = client.delete(f"/api/v1/projects/{project_id}/document-sets/{removed_pd}")

    assert deleted.status_code == 204, deleted.text
    assert removed_path.exists() is False
    assert client.get(f"/api/v1/sheets/{removed_sheet_id}/file").status_code == 404
    remaining = client.get(f"/api/v1/projects/{project_id}/document-sets")
    assert remaining.status_code == 200
    assert {item["id"] for item in remaining.json()} == {kept_pd, first_rd, kept_rd}
    runs = client.get(f"/api/v1/projects/{project_id}/comparison-runs")
    assert runs.status_code == 200
    assert [item["id"] for item in runs.json()] == [kept_run]
    assert client.get(f"/api/v1/projects/{project_id}/protocol?format=xlsx&run_id={removed_run}").status_code == 404
    assert client.get(f"/api/v1/projects/{project_id}/protocol?format=xlsx&run_id={kept_run}").status_code == 200
    assert client.patch(
        f"/api/v1/discrepancies/{removed_findings[0]['id']}",
        json={"status": "pending"},
    ).status_code == 404
    preserved_findings = client.get(f"/api/v1/projects/{project_id}/discrepancies?run_id={kept_run}")
    assert preserved_findings.status_code == 200
    assert {item["id"] for item in preserved_findings.json()} == {item["id"] for item in kept_findings}

    with SessionLocal() as session:
        assert session.get(DocumentSet, removed_pd) is None
        assert session.get(ComparisonRun, removed_run) is None
        assert session.get(ComparisonRun, kept_run) is not None
        assert session.query(StoredFile).filter_by(document_set_id=removed_pd).count() == 0
        assert session.query(Sheet).filter_by(id=removed_sheet_id).count() == 0
        assert session.query(Position).filter_by(sheet_id=removed_sheet_id).count() == 0
        assert session.query(Discrepancy).filter_by(comparison_run_id=removed_run).count() == 0
        assert session.query(MatchPair).filter_by(comparison_run_id=removed_run).count() == 0
        assert session.query(Discrepancy).filter_by(comparison_run_id=kept_run).count() > 0
        assert session.query(MatchPair).filter_by(comparison_run_id=kept_run).count() > 0


def test_delete_document_set_rejects_missing_or_foreign_set(client, project_id: str, text_pdf: bytes) -> None:
    other_project = client.post("/api/v1/projects", json={"name": "Другой проект"}).json()["id"]
    foreign_set = _upload(client, other_project, "RD", text_pdf, "foreign.pdf")
    endpoint = f"/api/v1/projects/{project_id}/document-sets"

    assert client.delete(f"{endpoint}/{foreign_set}").status_code == 404
    assert client.delete(f"{endpoint}/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.delete(f"/api/v1/projects/00000000-0000-0000-0000-000000000000/document-sets/{foreign_set}").status_code == 404
    assert client.get(f"/api/v1/projects/{other_project}/document-sets").json()[0]["id"] == foreign_set


def test_delete_document_set_is_rejected_during_active_project_job(client, project_id: str, text_pdf: bytes) -> None:
    from app.database import SessionLocal
    from app.models import Job

    set_id = _upload(client, project_id, "PD", text_pdf, "pd.pdf")
    with SessionLocal() as session:
        session.add(Job(project_id=project_id, task_type="process_document_set", status="running"))
        session.commit()

    deleted = client.delete(f"/api/v1/projects/{project_id}/document-sets/{set_id}")

    assert deleted.status_code == 409
    assert client.get(f"/api/v1/projects/{project_id}/document-sets").json()[0]["id"] == set_id


@pytest.mark.parametrize("job_status", ["queued", "running"])
def test_processing_document_set_is_not_selectable_for_comparison(
    client, project_id: str, text_pdf: bytes, tmp_path: Path, job_status: str
) -> None:
    from app.database import SessionLocal
    from app.models import DocumentSet, Job, StoredFile

    rd_id = _upload(client, project_id, "RD", text_pdf, "ready-rd.pdf")
    staged_path = tmp_path / "pending-pd.pdf"
    staged_path.write_bytes(text_pdf)
    with SessionLocal() as session:
        pending = DocumentSet(project_id=project_id, type="PD")
        session.add(pending)
        session.flush()
        pending_id = pending.id
        session.add(StoredFile(
            document_set_id=pending_id,
            original_name="pending-pd.pdf",
            storage_path=str(staged_path),
        ))
        session.add(Job(
            project_id=project_id,
            task_type="process_document_set",
            status=job_status,
            payload=json.dumps({"document_set_id": pending_id, "files": []}),
        ))
        session.commit()

    listed = client.get(f"/api/v1/projects/{project_id}/document-sets")
    assert listed.status_code == 200
    assert {item["id"] for item in listed.json()} == {rd_id}

    compared = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": pending_id, "right_document_set_id": rd_id},
    )
    assert compared.status_code == 409


def _interrupted_upload(project_id: str, pdf: bytes, tmp_path: Path) -> tuple[str, str, list[Path], Path]:
    from app.database import SessionLocal
    from app.models import DocumentSet, Job, Position, Sheet, StoredFile

    staged = [tmp_path / "stage-1.pdf", tmp_path / "stage-2.pdf"]
    old_file = tmp_path / "old-copy.pdf"
    for path in [*staged, old_file]:
        path.write_bytes(pdf)
    with SessionLocal() as session:
        document_set = DocumentSet(project_id=project_id, type="PD")
        session.add(document_set)
        session.flush()
        document_set_id = document_set.id
        sheet = Sheet(document_set_id=document_set_id, page_number=1, file_name="kr-1.pdf")
        session.add(sheet)
        session.add(StoredFile(document_set_id=document_set_id, original_name=sheet.file_name, storage_path=str(old_file)))
        session.flush()
        session.add(Position(sheet_id=sheet.id, name="Старая позиция"))
        job = Job(
            project_id=project_id,
            task_type="process_document_set",
            status="running",
            payload=json.dumps({
                "document_set_id": document_set_id,
                "files": [{"name": f"kr-{index}.pdf", "path": str(path)} for index, path in enumerate(staged, 1)],
            }),
        )
        session.add(job)
        session.flush()
        job_id = job.id
        session.commit()
    return job_id, document_set_id, staged, old_file


def test_interrupted_upload_retries_without_duplicating_partial_rows(
    client, project_id: str, text_pdf: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import main
    from app.database import SessionLocal
    from app.models import Sheet, StoredFile

    job_id, document_set_id, staged, old_file = _interrupted_upload(project_id, text_pdf, tmp_path)
    extract = main.extract_pdf_pages
    calls = 0

    class Interrupted(BaseException):
        pass

    def interrupt_second_file(content: bytes):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise Interrupted()
        return extract(content)

    with monkeypatch.context() as patch:
        patch.setattr(main, "extract_pdf_pages", interrupt_second_file)
        with pytest.raises(Interrupted):
            main._process_document_set_from_payload(job_id)

    with SessionLocal() as session:
        assert session.query(StoredFile).filter_by(document_set_id=document_set_id).count() == 1
        assert session.query(Sheet).filter_by(document_set_id=document_set_id).count() == 1
    assert all(path.exists() for path in staged)

    main._process_document_set_from_payload(job_id)
    main._process_document_set_from_payload(job_id)

    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "succeeded"
    assert job["result"]["sheet_count"] == 2
    assert job["result"]["position_count"] == 2
    listed = client.get(f"/api/v1/projects/{project_id}/document-sets").json()[0]
    assert listed["file_names"] == ["kr-1.pdf", "kr-2.pdf"]
    assert listed["sheet_count"] == 2
    positions = client.get(f"/api/v1/projects/{project_id}/positions?document_set_id={document_set_id}").json()
    assert len(positions) == 2
    assert all(position["name"] != "Старая позиция" for position in positions)
    assert not any(path.exists() for path in [*staged, old_file])


def test_missing_staged_pdf_removes_partial_set_and_leftover_files(client, project_id: str, text_pdf: bytes, tmp_path: Path) -> None:
    from app.main import _process_document_set_from_payload

    job_id, document_set_id, staged, old_file = _interrupted_upload(project_id, text_pdf, tmp_path)
    staged[-1].unlink()

    _process_document_set_from_payload(job_id)

    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert "Не удалось восстановить файлы задачи" in job["message"]
    assert client.get(f"/api/v1/projects/{project_id}/document-sets").json() == []
    assert client.get(
        f"/api/v1/projects/{project_id}/positions?document_set_id={document_set_id}"
    ).status_code == 404
    assert not any(path.exists() for path in [*staged, old_file])
