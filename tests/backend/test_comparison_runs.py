from __future__ import annotations

from test_api import _upload_set

from app.database import SessionLocal
from app.models import DocumentSet, Position, Sheet


def _comparison(client, project_id: str, pd_id: str, rd_id: str) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": pd_id, "right_document_set_id": rd_id},
    )
    assert response.status_code == 202, response.text
    return response.json()


def test_comparison_history_keeps_each_run(client, project_id: str, text_pdf: bytes) -> None:
    pd_id = _upload_set(client, project_id, "PD", text_pdf)
    rd_id = _upload_set(client, project_id, "RD", text_pdf)

    _comparison(client, project_id, pd_id, rd_id)
    _comparison(client, project_id, pd_id, rd_id)

    response = client.get(f"/api/v1/projects/{project_id}/comparison-runs")

    assert response.status_code == 200, response.text
    runs = response.json()
    assert len(runs) == 2
    assert runs[0]["id"] != runs[1]["id"]
    assert all(run["left_document_set_id"] == pd_id for run in runs)
    assert all(run["right_document_set_id"] == rd_id for run in runs)
    assert all(run["finding_count"] >= 0 for run in runs)
    assert all(run["created_at"] for run in runs)


def test_ambiguous_group_lists_all_candidates_and_resolves_selected_pair(
    client, project_id: str, text_pdf: bytes
) -> None:
    pd_id = _upload_set(client, project_id, "PD", text_pdf)
    rd_id = _upload_set(client, project_id, "RD", text_pdf)

    with SessionLocal() as session:
        sets = {sheet.document_set_id for sheet in session.query(Sheet).all()}
        assert {pd_id, rd_id}.issubset(sets)
        for document_set_id in (pd_id, rd_id):
            sheet = session.query(Sheet).filter_by(document_set_id=document_set_id).first()
            original = session.query(Position).filter_by(sheet_id=sheet.id).first()
            session.add(
                Position(
                    sheet_id=sheet.id,
                    name=f"{original.name} (другая позиция)",
                    mark=original.mark,
                    material=original.material,
                    size="другой размер",
                    quantity=original.quantity,
                    unit=original.unit,
                    confidence=0.8,
                    bbox_page=sheet.page_number,
                    bbox_x=0.2,
                    bbox_y=0.3,
                    bbox_width=0.4,
                    bbox_height=0.02,
                    source_text="повторная строка для проверки",
                )
            )
        session.commit()

    _comparison(client, project_id, pd_id, rd_id)
    discrepancies = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?type=ambiguous_match"
    ).json()
    assert len(discrepancies) == 1
    discrepancy_id = discrepancies[0]["id"]

    candidates_response = client.get(f"/api/v1/discrepancies/{discrepancy_id}/candidates")
    assert candidates_response.status_code == 200, candidates_response.text
    candidates = candidates_response.json()
    assert candidates["discrepancy_id"] == discrepancy_id
    assert len(candidates["left_positions"]) == 2
    assert len(candidates["right_positions"]) == 2
    assert {item["mark"] for item in candidates["left_positions"]} == {"FM-1"}
    assert {item["mark"] for item in candidates["right_positions"]} == {"FM-1"}
    assert all(item["sheet_id"] and item["bbox"] for item in candidates["left_positions"])
    assert all(item["sheet_id"] and item["bbox"] for item in candidates["right_positions"])
    assert all("source_text" in item and "review_status" in item for item in candidates["left_positions"])
    assert all("source_text" in item and "review_status" in item for item in candidates["right_positions"])

    selected_left = candidates["left_positions"][0]["id"]
    selected_right = candidates["right_positions"][1]["id"]
    generic_review = client.patch(
        f"/api/v1/discrepancies/{discrepancy_id}",
        json={"status": "confirmed", "comment": "Проверено"},
    )
    assert generic_review.status_code == 422

    resolved_response = client.post(
        f"/api/v1/discrepancies/{discrepancy_id}/resolve",
        json={"left_position_id": selected_left, "right_position_id": selected_right},
    )
    assert resolved_response.status_code == 200, resolved_response.text
    resolved = resolved_response.json()
    assert resolved["discrepancy"]["id"] == discrepancy_id
    assert resolved["discrepancy"]["status"] == "pending"
    assert resolved["discrepancy"]["left_position_id"] != selected_left
    assert resolved["discrepancy"]["right_position_id"] != selected_right
    assert resolved["discrepancy"]["manual_pair_count"] == 1
    assert resolved["discrepancy"]["can_undo_resolution"] is True
    assert isinstance(resolved["findings"], list)
    assert resolved["findings"]
    assert all(item["type"] == "parameter_mismatch" for item in resolved["findings"])

    undone_first = client.post(f"/api/v1/discrepancies/{discrepancy_id}/undo-resolution")
    assert undone_first.status_code == 200, undone_first.text
    assert undone_first.json()["discrepancy"]["status"] == "pending"
    assert undone_first.json()["discrepancy"]["manual_pair_count"] == 0
    assert undone_first.json()["discrepancy"]["can_undo_resolution"] is False
    restored = client.get(f"/api/v1/discrepancies/{discrepancy_id}/candidates").json()
    assert len(restored["left_positions"]) == 2
    assert len(restored["right_positions"]) == 2
    assert client.get(f"/api/v1/projects/{project_id}/discrepancies?type=parameter_mismatch").json() == []

    selected_left = restored["left_positions"][0]["id"]
    selected_right = restored["right_positions"][1]["id"]
    resolved_response = client.post(
        f"/api/v1/discrepancies/{discrepancy_id}/resolve",
        json={"left_position_id": selected_left, "right_position_id": selected_right},
    )
    assert resolved_response.status_code == 200, resolved_response.text

    remaining = client.get(f"/api/v1/discrepancies/{discrepancy_id}/candidates").json()
    assert len(remaining["left_positions"]) == 1
    assert len(remaining["right_positions"]) == 1
    final_pair = client.post(
        f"/api/v1/discrepancies/{discrepancy_id}/resolve",
        json={
            "left_position_id": remaining["left_positions"][0]["id"],
            "right_position_id": remaining["right_positions"][0]["id"],
        },
    )
    assert final_pair.status_code == 200, final_pair.text
    assert final_pair.json()["discrepancy"]["status"] == "confirmed"
    assert final_pair.json()["discrepancy"]["comment"] == "Инспектор вручную сопоставил все позиции группы"
    assert final_pair.json()["discrepancy"]["manual_pair_count"] == 2

    undone_final = client.post(f"/api/v1/discrepancies/{discrepancy_id}/undo-resolution")
    assert undone_final.status_code == 200, undone_final.text
    assert undone_final.json()["discrepancy"]["status"] == "pending"
    assert undone_final.json()["discrepancy"]["manual_pair_count"] == 1
    restored_final = client.get(f"/api/v1/discrepancies/{discrepancy_id}/candidates").json()
    assert len(restored_final["left_positions"]) == 1
    assert len(restored_final["right_positions"]) == 1
    final_pair = client.post(
        f"/api/v1/discrepancies/{discrepancy_id}/resolve",
        json={
            "left_position_id": restored_final["left_positions"][0]["id"],
            "right_position_id": restored_final["right_positions"][0]["id"],
        },
    )
    assert final_pair.status_code == 200, final_pair.text

    latest_finding = final_pair.json()["findings"][0]
    reviewed = client.patch(
        f"/api/v1/discrepancies/{latest_finding['id']}",
        json={"status": "confirmed", "comment": "Проверено инспектором"},
    )
    assert reviewed.status_code == 200, reviewed.text
    blocked_undo = client.post(f"/api/v1/discrepancies/{discrepancy_id}/undo-resolution")
    assert blocked_undo.status_code == 409
    reopened = client.patch(
        f"/api/v1/discrepancies/{latest_finding['id']}",
        json={"status": "pending", "comment": None},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "pending"
    undo_after_reopen = client.post(f"/api/v1/discrepancies/{discrepancy_id}/undo-resolution")
    assert undo_after_reopen.status_code == 200, undo_after_reopen.text
    assert undo_after_reopen.json()["discrepancy"]["manual_pair_count"] == 1

    run = client.get(f"/api/v1/projects/{project_id}/comparison-runs").json()[0]
    xlsx_export = client.get(
        f"/api/v1/projects/{project_id}/protocol?format=xlsx&run_id={run['id']}"
    )
    assert xlsx_export.status_code == 200, xlsx_export.text
    assert xlsx_export.content.startswith(b"PK")


def test_manual_resolution_rejects_positions_outside_project_or_wrong_side(
    client, project_id: str, text_pdf: bytes
) -> None:
    pd_id = _upload_set(client, project_id, "PD", text_pdf)
    rd_id = _upload_set(client, project_id, "RD", text_pdf)
    with SessionLocal() as session:
        for document_set_id in (pd_id, rd_id):
            sheet = session.query(Sheet).filter_by(document_set_id=document_set_id).first()
            original = session.query(Position).filter_by(sheet_id=sheet.id).first()
            session.add(
                Position(
                    sheet_id=sheet.id,
                    name=f"{original.name} (дубликат)",
                    mark=original.mark,
                    material=original.material,
                    size=original.size,
                    quantity=original.quantity,
                    unit=original.unit,
                    confidence=0.8,
                    bbox_page=sheet.page_number,
                    bbox_x=0.2,
                    bbox_y=0.3,
                    bbox_width=0.4,
                    bbox_height=0.02,
                    source_text="повторная строка для проверки",
                )
            )
        session.commit()
    _comparison(client, project_id, pd_id, rd_id)
    ambiguous = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?type=ambiguous_match"
    ).json()[0]
    discrepancy_id = ambiguous["id"]
    left_id = ambiguous["left_position_id"]
    right_id = ambiguous["right_position_id"]

    wrong_sides = client.post(
        f"/api/v1/discrepancies/{discrepancy_id}/resolve",
        json={"left_position_id": right_id, "right_position_id": left_id},
    )
    assert wrong_sides.status_code == 422

    other_project = client.post("/api/v1/projects", json={"name": "Другой проект"}).json()
    with SessionLocal() as session:
        other_set = DocumentSet(project_id=other_project["id"], type="PD")
        session.add(other_set)
        session.flush()
        other_sheet = Sheet(document_set_id=other_set.id, page_number=1, file_name="other.pdf")
        session.add(other_sheet)
        session.flush()
        foreign = Position(sheet_id=other_sheet.id, mark="FM-1", name="Чужая позиция")
        session.add(foreign)
        session.commit()
        foreign_id = foreign.id

    foreign_position = client.post(
        f"/api/v1/discrepancies/{discrepancy_id}/resolve",
        json={"left_position_id": foreign_id, "right_position_id": right_id},
    )
    assert foreign_position.status_code == 422
