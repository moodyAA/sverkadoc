from __future__ import annotations


def test_health_check(client) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_project_and_list_projects(client) -> None:
    created = client.post("/api/v1/projects", json={"name": "Сверка КР и КЖ"})

    assert created.status_code == 201
    project = created.json()
    assert project["name"] == "Сверка КР и КЖ"
    assert project["id"]
    assert project["created_at"]

    listed = client.get("/api/v1/projects")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [project["id"]]


def test_project_can_be_renamed_and_name_is_normalized(client, project_id: str) -> None:
    renamed = client.patch(f"/api/v1/projects/{project_id}", json={"name": "  Новый корпус  "})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Новый корпус"
    assert client.get(f"/api/v1/projects/{project_id}").json()["name"] == "Новый корпус"

    for name in ("", "   ", "К" * 121):
        invalid = client.patch(f"/api/v1/projects/{project_id}", json={"name": name})
        assert invalid.status_code == 422


def test_project_name_validation(client) -> None:
    blank = client.post("/api/v1/projects", json={"name": ""})
    too_long = client.post("/api/v1/projects", json={"name": "К" * 121})

    assert blank.status_code == 422
    assert too_long.status_code == 422


def test_unknown_project_returns_not_found(client) -> None:
    response = client.get("/api/v1/projects/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not found"}


def test_project_can_be_archived_and_restored_without_losing_data(client, project_id: str) -> None:
    archived = client.post(f"/api/v1/projects/{project_id}/archive")
    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None

    listed = client.get("/api/v1/projects")
    assert next(item for item in listed.json() if item["id"] == project_id)["archived_at"] is not None

    restored = client.post(f"/api/v1/projects/{project_id}/restore")
    assert restored.status_code == 200
    assert restored.json()["archived_at"] is None
    assert client.get(f"/api/v1/projects/{project_id}").status_code == 200


def test_delete_project_removes_project_and_document_data(client, project_id: str, text_pdf: bytes) -> None:
    document_set_id = _upload_set(client, project_id, "PD", text_pdf)
    assert client.get(f"/api/v1/projects/{project_id}/document-sets").json()[0]["id"] == document_set_id

    deleted = client.delete(f"/api/v1/projects/{project_id}")

    assert deleted.status_code == 204
    assert client.get(f"/api/v1/projects/{project_id}").status_code == 404
    assert all(item["id"] != project_id for item in client.get("/api/v1/projects").json())

    from app.database import SessionLocal
    from app.models import DocumentSet, Position, Sheet, StoredFile

    with SessionLocal() as session:
        assert session.get(DocumentSet, document_set_id) is None
        assert session.query(Position).count() == 0
        assert session.query(Sheet).count() == 0
        assert session.query(StoredFile).count() == 0


def test_delete_project_is_rejected_while_upload_job_is_running(client, project_id: str) -> None:
    from app.database import SessionLocal
    from app.models import Job

    with SessionLocal() as session:
        session.add(Job(project_id=project_id, task_type="process_document_set", status="running"))
        session.commit()

    response = client.delete(f"/api/v1/projects/{project_id}")

    assert response.status_code == 409
    assert "обрабатывается" in response.json()["detail"].lower()
    assert client.get(f"/api/v1/projects/{project_id}").status_code == 200


def test_upload_rejects_non_pdf_file(client, project_id: str) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": "PD"},
        files=[("files", ("notes.txt", b"not a PDF", "text/plain"))],
    )

    assert response.status_code == 422
    assert "PDF" in response.json()["detail"]


def test_upload_rejects_empty_pdf(client, project_id: str) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": "RD"},
        files=[("files", ("empty.pdf", b"", "application/pdf"))],
    )

    assert response.status_code == 422
    assert response.json()["detail"]


def test_upload_rejects_duplicate_file_names(client, project_id: str, text_pdf: bytes) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": "RD"},
        files=[
            ("files", ("same.pdf", text_pdf, "application/pdf")),
            ("files", ("same.pdf", text_pdf, "application/pdf")),
        ],
    )

    assert response.status_code == 422
    assert "Повторяющееся" in response.json()["detail"]


def test_upload_checks_total_size_for_the_document_set(client, project_id: str, text_pdf: bytes, monkeypatch) -> None:
    from app.config import settings

    endpoint = f"/api/v1/projects/{project_id}/document-sets"
    files = [
        ("files", ("kr1.pdf", text_pdf, "application/pdf")),
        ("files", ("kr2.pdf", text_pdf, "application/pdf")),
    ]
    total_bytes = 2 * len(text_pdf)
    monkeypatch.setattr(settings, "max_upload_total_bytes", total_bytes - 1)

    too_large = client.post(endpoint, data={"type": "PD"}, files=files)

    assert too_large.status_code == 413
    assert "Общий размер" in too_large.json()["detail"]
    assert client.get(endpoint).json() == []

    monkeypatch.setattr(settings, "max_upload_total_bytes", total_bytes)
    accepted = client.post(endpoint, data={"type": "PD"}, files=files)

    assert accepted.status_code == 202, accepted.text
    job = client.get(f"/api/v1/jobs/{accepted.json()['id']}").json()
    assert job["status"] == "succeeded", job
    assert job["result"]["file_count"] == 2


def test_upload_rejects_pdf_without_text_layer(client, project_id: str, blank_pdf: bytes) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": "RD"},
        files=[("files", ("blank.pdf", blank_pdf, "application/pdf"))],
    )

    assert response.status_code == 422
    assert "текст" in response.json()["detail"].lower()


def test_processing_fails_when_text_pdf_contains_no_positions(client, project_id: str) -> None:
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "Пояснительная записка. Общие указания по проекту.")
    try:
        content = document.tobytes()
    finally:
        document.close()

    uploaded = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": "PD"},
        files=[("files", ("notes.pdf", content, "application/pdf"))],
    )

    assert uploaded.status_code == 202, uploaded.text
    job = client.get(f"/api/v1/jobs/{uploaded.json()['id']}")
    assert job.status_code == 200
    assert job.json()["status"] == "failed"
    assert "позиц" in job.json()["message"].lower()


def test_sheet_file_returns_only_the_source_pdf(client, project_id: str, text_pdf: bytes) -> None:
    uploaded = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": "RD"},
        files=[("files", ("kzh.pdf", text_pdf, "application/pdf"))],
    )

    assert uploaded.status_code == 202, uploaded.text
    sheets = client.get(f"/api/v1/projects/{project_id}/sheets")
    assert sheets.status_code == 200
    assert len(sheets.json()) == 1

    positions = client.get(f"/api/v1/projects/{project_id}/positions")
    assert positions.status_code == 200
    assert positions.json()[0]["material"] == "Concrete B25"
    assert positions.json()[0]["quantity"] == 2
    assert positions.json()[0]["bbox"] is not None

    source = client.get(f"/api/v1/sheets/{sheets.json()[0]['id']}/file")
    assert source.status_code == 200
    assert source.headers["content-type"].startswith("application/pdf")
    assert source.content.startswith(b"%PDF")


def test_discrepancy_status_can_be_confirmed(client, project_id: str) -> None:
    from app.database import SessionLocal
    from app.models import Discrepancy

    with SessionLocal() as session:
        discrepancy = Discrepancy(
            project_id=project_id,
            type="missing",
            criticality="critical",
            status="pending",
        )
        session.add(discrepancy)
        session.commit()
        discrepancy_id = discrepancy.id

    response = client.patch(
        f"/api/v1/discrepancies/{discrepancy_id}",
        json={"status": "confirmed", "comment": "Проверено инспектором"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"
    assert response.json()["comment"] == "Проверено инспектором"
    assert response.json()["left_position"] is None
    assert response.json()["right_position"] is None


def _upload_set(client, project_id: str, doc_type: str, text_pdf: bytes) -> str:
    response = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": doc_type},
        files=[("files", (f"{doc_type.lower()}.pdf", text_pdf, "application/pdf"))],
    )
    assert response.status_code == 202, response.text
    job = client.get(f"/api/v1/jobs/{response.json()['id']}")
    assert job.status_code == 200
    assert job.json()["status"] == "succeeded", job.text
    return job.json()["result"]["document_set_id"]


def test_comparison_requires_pd_to_rd_and_distinct_sets(client, project_id: str, text_pdf: bytes) -> None:
    pd_id = _upload_set(client, project_id, "PD", text_pdf)
    rd_id = _upload_set(client, project_id, "RD", text_pdf)

    reversed_sets = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": rd_id, "right_document_set_id": pd_id},
    )
    assert reversed_sets.status_code == 422
    assert "ПД" in reversed_sets.json()["detail"]

    same_set = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": pd_id, "right_document_set_id": pd_id},
    )
    assert same_set.status_code == 422
    assert "сам с собой" in same_set.json()["detail"]


def test_repeated_comparison_preserves_reviewed_finding(client, project_id: str, text_pdf: bytes) -> None:
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "FM-1 | Foundation plate | Concrete B25 | 3000x2000x300 | 3 | pcs")
    try:
        mismatch_pdf = document.tobytes()
    finally:
        document.close()

    pd_id = _upload_set(client, project_id, "PD", text_pdf)
    rd_id = _upload_set(client, project_id, "RD", mismatch_pdf)
    first = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": pd_id, "right_document_set_id": rd_id},
    )
    assert first.status_code == 202, first.text
    first_run = client.get(f"/api/v1/projects/{project_id}/comparison-runs").json()[0]
    first_findings = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={first_run['id']}"
    ).json()
    finding = first_findings[0]

    reviewed = client.patch(
        f"/api/v1/discrepancies/{finding['id']}",
        json={"status": "confirmed", "comment": "Проверено повторно"},
    )
    assert reviewed.status_code == 200, reviewed.text

    repeated = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": pd_id, "right_document_set_id": rd_id},
    )
    assert repeated.status_code == 202, repeated.text
    current = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={first_run['id']}"
    ).json()
    preserved = next(item for item in current if item["id"] == finding["id"])
    assert preserved["status"] == "confirmed"
    assert preserved["comment"] == "Проверено повторно"


def test_discrepancy_includes_position_context(client, project_id: str) -> None:
    from app.database import SessionLocal
    from app.models import Discrepancy, Position

    with SessionLocal() as session:
        # позиция связана с листом, поэтому для ответа создаём простые записи.
        from app.models import DocumentSet, Sheet

        document_set = DocumentSet(project_id=project_id, type="PD")
        session.add(document_set)
        session.flush()
        sheet = Sheet(document_set_id=document_set.id, page_number=1, file_name="pd.pdf")
        session.add(sheet)
        session.flush()
        position = Position(
            sheet_id=sheet.id,
            mark="КЖ-1",
            name="Плита",
            quantity=2,
            unit="шт",
            confidence=0.8,
            bbox_page=1,
            bbox_x=0.1,
            bbox_y=0.2,
            bbox_width=0.3,
            bbox_height=0.02,
            source_text="КЖ-1 | Плита | 2 шт",
            review_status="accepted",
        )
        session.add(position)
        session.flush()
        discrepancy = Discrepancy(
            project_id=project_id,
            type="missing",
            criticality="critical",
            status="pending",
            left_position_id=position.id,
            sheet_id=sheet.id,
        )
        session.add(discrepancy)
        session.commit()
        discrepancy_id = discrepancy.id
        position_id = position.id
        source_sheet_id = sheet.id

    response = client.get(f"/api/v1/projects/{project_id}/discrepancies")
    assert response.status_code == 200
    item = next(row for row in response.json() if row["id"] == discrepancy_id)
    assert item["left_position"] == {
        "id": position_id,
        "mark": "КЖ-1",
        "name": "Плита",
        "material": None,
        "size": None,
        "quantity": 2.0,
        "unit": "шт",
        "sheet_id": source_sheet_id,
        "bbox": {"page": 1, "x": 0.1, "y": 0.2, "width": 0.3, "height": 0.02},
        "source_text": "КЖ-1 | Плита | 2 шт",
        "confidence": 0.8,
        "review_status": "accepted",
    }
    assert item["right_position"] is None
