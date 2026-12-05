"""проверяет содержимое и читаемость чернового протокола."""

from __future__ import annotations

import math
import re
from io import BytesIO

import pymupdf
from openpyxl import load_workbook

from app.database import SessionLocal
from app.models import Discrepancy


def _pdf_with_quantity(quantity: int) -> bytes:
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text(
            (72, 72),
            f"FM-1 | Foundation plate | Concrete B25 | 3000x2000x300 | {quantity} | pcs",
        )
        return document.tobytes()


def _upload(client, project_id: str, kind: str, name: str, quantity: int) -> str:
    response = client.post(
        f"/api/v1/projects/{project_id}/document-sets",
        data={"type": kind},
        files=[("files", (name, _pdf_with_quantity(quantity), "application/pdf"))],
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
    return client.get(f"/api/v1/projects/{project_id}/comparison-runs").json()[0]["id"]


def _workbook_text(workbook) -> str:
    return " ".join(
        str(value)
        for sheet in workbook.worksheets
        for row in sheet.iter_rows(values_only=True)
        for value in row
        if value is not None
    )


def _pdf_text_and_layout(content: bytes) -> str:
    with pymupdf.open(stream=content, filetype="pdf") as document:
        assert len(document) >= 1
        page_text = []
        for index, page in enumerate(document, start=1):
            lines: list[pymupdf.Rect] = []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    rectangle = pymupdf.Rect(line["bbox"])
                    assert all(math.isfinite(value) for value in (rectangle.x0, rectangle.y0, rectangle.x1, rectangle.y1))
                    assert page.rect.contains(rectangle)
                    lines.append(rectangle)
            for i, left in enumerate(lines):
                for right in lines[i + 1 :]:
                    common = left & right
                    if common.is_empty:
                        continue
                    vertical_ratio = common.height / min(left.height, right.height)
                    horizontal_ratio = common.width / min(left.width, right.width)
                    assert vertical_ratio < 0.5 or horizontal_ratio < 0.1, (
                        f"перекрытие текста на странице {index}: {left} / {right}"
                    )
            text = page.get_text()
            assert text.strip()
            footer = page.get_text(clip=pymupdf.Rect(0, page.rect.height * 0.88, page.rect.width, page.rect.height))
            assert re.search(r"\d", footer), f"нет номера страницы на странице {index}"
            page_text.append(text)
        return "\n".join(page_text)


def test_selected_run_exports_project_sources_decision_and_readable_pdf(client) -> None:
    project = client.post("/api/v1/projects", json={"name": "Пилотный корпус Ф1"})
    assert project.status_code == 201
    project_id = project.json()["id"]
    pd_id = _upload(client, project_id, "PD", "pd-kr.pdf", 2)
    first_rd_id = _upload(client, project_id, "RD", "rd-kzh-first.pdf", 3)
    second_rd_id = _upload(client, project_id, "RD", "rd-kzh-second.pdf", 4)
    first_run = _compare(client, project_id, pd_id, first_rd_id)
    findings = client.get(f"/api/v1/projects/{project_id}/discrepancies?run_id={first_run}")
    assert findings.status_code == 200
    assert len(findings.json()) == 1
    long_comment = "Инспектор проверил исходные листы ПД и РД; количество отличается. " * 3
    decision = client.patch(
        f"/api/v1/discrepancies/{findings.json()[0]['id']}",
        json={"status": "confirmed", "comment": long_comment},
    )
    assert decision.status_code == 200
    second_run = _compare(client, project_id, pd_id, second_rd_id)
    assert second_run != first_run

    endpoint = f"/api/v1/projects/{project_id}/protocol?run_id={first_run}"
    xlsx = client.get(f"{endpoint}&format=xlsx")
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    workbook = load_workbook(BytesIO(xlsx.content))
    assert workbook.sheetnames == ["Сводка", "Расхождения", "Источники"]
    workbook_text = _workbook_text(workbook)
    for fragment in (
        "Пилотный корпус Ф1",
        "pd-kr.pdf",
        "rd-kzh-first.pdf",
        "Подтверждено",
        long_comment,
        "2",
        "3",
    ):
        assert fragment.casefold() in workbook_text.casefold(), fragment
    assert "rd-kzh-second.pdf" not in workbook_text
    details = workbook["Расхождения"]
    assert details.auto_filter.ref
    assert details.freeze_panes
    comment_cells = [cell for row in details for cell in row if cell.value == long_comment]
    assert comment_cells
    assert all(cell.alignment.wrap_text for cell in comment_cells)

    pdf_response = client.get(f"{endpoint}&format=pdf")
    assert pdf_response.status_code == 200, pdf_response.text
    assert pdf_response.headers["content-type"].startswith("application/pdf")
    pdf_text = _pdf_text_and_layout(pdf_response.content)
    for fragment in ("Пилотный корпус Ф1", "pd-kr.pdf", "rd-kzh-first.pdf", "Подтверждено", long_comment[:30]):
        assert fragment.casefold() in pdf_text.casefold(), fragment
    assert "rd-kzh-second.pdf" not in pdf_text


def test_protocol_handles_empty_run_and_unknown_identifiers(client, project_id: str) -> None:
    pd_id = _upload(client, project_id, "PD", "pd-empty.pdf", 2)
    rd_id = _upload(client, project_id, "RD", "rd-empty.pdf", 2)
    run_id = _compare(client, project_id, pd_id, rd_id)
    assert client.get(f"/api/v1/projects/{project_id}/discrepancies?run_id={run_id}").json() == []
    endpoint = f"/api/v1/projects/{project_id}/protocol?run_id={run_id}"

    xlsx = client.get(f"{endpoint}&format=xlsx")
    assert xlsx.status_code == 200, xlsx.text
    workbook = load_workbook(BytesIO(xlsx.content))
    assert workbook.sheetnames == ["Сводка", "Расхождения", "Источники"]
    assert "нет расхождений" in _workbook_text(workbook).casefold()
    assert workbook["Расхождения"].auto_filter.ref
    assert workbook["Расхождения"].freeze_panes

    pdf = client.get(f"{endpoint}&format=pdf")
    assert pdf.status_code == 200, pdf.text
    assert "нет расхождений" in _pdf_text_and_layout(pdf.content).casefold()

    unknown_run = client.get(
        f"/api/v1/projects/{project_id}/protocol?format=pdf&run_id=00000000-0000-0000-0000-000000000000"
    )
    assert unknown_run.status_code == 404
    unknown_project = client.get(
        f"/api/v1/projects/00000000-0000-0000-0000-000000000000/protocol?format=xlsx&run_id={run_id}"
    )
    assert unknown_project.status_code == 404
    malformed_format = client.get(f"/api/v1/projects/{project_id}/protocol?format=docx&run_id={run_id}")
    assert malformed_format.status_code == 422


def test_long_protocol_paginates_without_text_overlap(client, project_id: str) -> None:
    pd_id = _upload(client, project_id, "PD", "pd-many.pdf", 2)
    rd_id = _upload(client, project_id, "RD", "rd-many.pdf", 3)
    run_id = _compare(client, project_id, pd_id, rd_id)
    with SessionLocal() as session:
        for index in range(40):
            session.add(
                Discrepancy(
                    project_id=project_id,
                    comparison_run_id=run_id,
                    type="parameter_mismatch",
                    criticality="medium",
                    status="pending",
                    field="quantity",
                    expected="2",
                    actual="3",
                    comment=f"Контрольная запись {index + 1}: проверка длинного протокола.",
                )
            )
        session.commit()
    response = client.get(f"/api/v1/projects/{project_id}/protocol?format=pdf&run_id={run_id}")
    assert response.status_code == 200, response.text
    with pymupdf.open(stream=response.content, filetype="pdf") as document:
        assert len(document) > 1
    text = _pdf_text_and_layout(response.content)
    assert "Контрольная запись 40" in text


def test_xlsx_keeps_user_text_starting_with_equals_as_plain_text(client, project_id: str) -> None:
    filename = "=1+1.pdf"
    position_name = "=1+1"
    comment = '=HYPERLINK("https://example.test","open")'
    pd_id = _upload(client, project_id, "PD", filename, 2)
    rd_id = _upload(client, project_id, "RD", "rd.pdf", 3)
    positions = client.get(f"/api/v1/projects/{project_id}/positions?document_set_id={pd_id}")
    assert positions.status_code == 200
    updated = client.patch(
        f"/api/v1/positions/{positions.json()[0]['id']}", json={"name": position_name}
    )
    assert updated.status_code == 200, updated.text
    run_id = _compare(client, project_id, pd_id, rd_id)
    findings = client.get(f"/api/v1/projects/{project_id}/discrepancies?run_id={run_id}")
    assert findings.status_code == 200
    assert findings.json()
    reviewed = client.patch(
        f"/api/v1/discrepancies/{findings.json()[0]['id']}",
        json={"status": "confirmed", "comment": comment},
    )
    assert reviewed.status_code == 200, reviewed.text

    exported = client.get(f"/api/v1/projects/{project_id}/protocol?format=xlsx&run_id={run_id}")
    assert exported.status_code == 200, exported.text
    workbook = load_workbook(BytesIO(exported.content), data_only=False)
    for text in (filename, position_name, comment):
        matching = [
            cell
            for sheet in workbook.worksheets
            for row in sheet
            for cell in row
            if cell.value == text
        ]
        assert matching, f"значение потеряно при экспорте: {text}"
        assert all(cell.data_type == "s" for cell in matching), text


def test_export_preserves_quantity_precision_without_a_unit(client, project_id: str) -> None:
    pd_id = _upload(client, project_id, "PD", "pd-precision.pdf", 1234567)
    rd_id = _upload(client, project_id, "RD", "rd-precision.pdf", 1234568)
    for document_set_id in (pd_id, rd_id):
        positions = client.get(f"/api/v1/projects/{project_id}/positions?document_set_id={document_set_id}").json()
        response = client.patch(f"/api/v1/positions/{positions[0]['id']}", json={"unit": None})
        assert response.status_code == 200
    run_id = _compare(client, project_id, pd_id, rd_id)
    endpoint = f"/api/v1/projects/{project_id}/protocol?run_id={run_id}"
    expected = "Количество: 1234567 → 1234568"

    xlsx = client.get(f"{endpoint}&format=xlsx")
    assert xlsx.status_code == 200
    assert expected in _workbook_text(load_workbook(BytesIO(xlsx.content)))

    pdf = client.get(f"{endpoint}&format=pdf")
    assert pdf.status_code == 200
    assert expected in _pdf_text_and_layout(pdf.content)
