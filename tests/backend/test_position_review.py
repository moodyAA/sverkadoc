from __future__ import annotations

from test_api import _upload_set

from app.database import SessionLocal
from app.models import MatchPair, Position, Sheet


def _compare(client, project_id: str, pd_id: str, rd_id: str) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/comparisons",
        json={"left_document_set_id": pd_id, "right_document_set_id": rd_id},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _positions_by_set(pd_id: str, rd_id: str) -> dict[str, Position]:
    with SessionLocal() as session:
        sheets = session.query(Sheet).filter(Sheet.document_set_id.in_((pd_id, rd_id))).all()
        sheet_to_set = {sheet.id: sheet.document_set_id for sheet in sheets}
        return {
            sheet_to_set[position.sheet_id]: position
            for position in session.query(Position).filter(Position.sheet_id.in_(sheet_to_set)).all()
        }


def test_position_patch_edits_fields_and_preserves_null_and_omitted_semantics(
    client, project_id: str, text_pdf: bytes
) -> None:
    document_set_id = _upload_set(client, project_id, "PD", text_pdf)
    extracted = client.get(
        f"/api/v1/projects/{project_id}/positions?document_set_id={document_set_id}"
    ).json()
    position = extracted[0]
    assert position["source_text"] is not None
    assert position["review_status"] == "needs_review"

    edited = client.patch(
        f"/api/v1/positions/{position['id']}",
        json={"quantity": 4, "material": None},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["quantity"] == 4
    assert edited.json()["material"] is None
    assert edited.json()["name"] == position["name"]
    assert edited.json()["review_status"] == "edited"

    explicitly_reviewed = client.patch(
        f"/api/v1/positions/{position['id']}",
        json={"mark": None, "review_status": "accepted"},
    )
    assert explicitly_reviewed.status_code == 200, explicitly_reviewed.text
    assert explicitly_reviewed.json()["mark"] is None
    assert explicitly_reviewed.json()["review_status"] == "accepted"
    assert explicitly_reviewed.json()["quantity"] == 4

    invalid = client.patch(f"/api/v1/positions/{position['id']}", json={"name": "   "})
    assert invalid.status_code == 422

    invalid_status = client.patch(
        f"/api/v1/positions/{position['id']}", json={"review_status": "approved"}
    )
    assert invalid_status.status_code == 422
    missing = client.patch(
        "/api/v1/positions/00000000-0000-0000-0000-000000000000",
        json={"review_status": "accepted"},
    )
    assert missing.status_code == 404


def test_excluded_candidates_are_omitted_from_comparison(client, project_id: str, text_pdf: bytes) -> None:
    pd_id = _upload_set(client, project_id, "PD", text_pdf)
    rd_id = _upload_set(client, project_id, "RD", text_pdf)
    positions = _positions_by_set(pd_id, rd_id)

    for position in positions.values():
        response = client.patch(
            f"/api/v1/positions/{position.id}", json={"review_status": "excluded"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["review_status"] == "excluded"

    _compare(client, project_id, pd_id, rd_id)
    run = client.get(f"/api/v1/projects/{project_id}/comparison-runs").json()[0]
    findings = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={run['id']}"
    ).json()
    assert findings == []
    with SessionLocal() as session:
        assert session.query(MatchPair).filter_by(comparison_run_id=run["id"]).count() == 0


def test_discrepancy_exposes_both_source_sheets_and_row_boxes(
    client, project_id: str, text_pdf: bytes
) -> None:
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
    positions = _positions_by_set(pd_id, rd_id)
    pd_position = positions[pd_id]
    rd_position = positions[rd_id]

    with SessionLocal() as session:
        stored_pd = session.get(Position, pd_position.id)
        stored_rd = session.get(Position, rd_position.id)
        stored_pd.bbox_page, stored_pd.bbox_x, stored_pd.bbox_y = 1, 0.11, 0.21
        stored_pd.bbox_width, stored_pd.bbox_height = 0.31, 0.02
        stored_pd.source_text = "PD row · quantity 2"
        stored_rd.bbox_page, stored_rd.bbox_x, stored_rd.bbox_y = 1, 0.22, 0.42
        stored_rd.bbox_width, stored_rd.bbox_height = 0.41, 0.03
        stored_rd.source_text = "RD row · quantity 3"
        session.commit()

    _compare(client, project_id, pd_id, rd_id)
    run = client.get(f"/api/v1/projects/{project_id}/comparison-runs").json()[0]
    findings = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={run['id']}"
    ).json()
    finding = next(item for item in findings if item["type"] == "parameter_mismatch")

    assert finding["match_method"] == "exact_mark"
    assert finding["match_score"] == 1.0
    assert finding["left_position"]["sheet_id"] == pd_position.sheet_id
    assert finding["right_position"]["sheet_id"] == rd_position.sheet_id
    assert finding["left_position"]["bbox"]["x"] == 0.11
    assert finding["right_position"]["bbox"]["x"] == 0.22
    assert finding["left_position"]["source_text"] == "PD row · quantity 2"
    assert finding["right_position"]["source_text"] == "RD row · quantity 3"


def test_automatic_fuzzy_match_is_persisted_with_attribute_score(
    client, project_id: str, text_pdf: bytes
) -> None:
    pd_id = _upload_set(client, project_id, "PD", text_pdf)
    rd_id = _upload_set(client, project_id, "RD", text_pdf)
    positions = _positions_by_set(pd_id, rd_id)

    with SessionLocal() as session:
        right = session.get(Position, positions[rd_id].id)
        right.mark = "FM-1A"
        session.commit()

    _compare(client, project_id, pd_id, rd_id)
    run = client.get(f"/api/v1/projects/{project_id}/comparison-runs").json()[0]
    with SessionLocal() as session:
        pairs = session.query(MatchPair).filter_by(comparison_run_id=run["id"]).all()

    assert len(pairs) == 1
    assert pairs[0].method == "fuzzy_attributes"
    assert pairs[0].score >= 0.92


def test_old_comparison_keeps_position_snapshot_after_extraction_edit(
    client, project_id: str, text_pdf: bytes
) -> None:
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
    positions = _positions_by_set(pd_id, rd_id)
    pd_position = positions[pd_id]

    _compare(client, project_id, pd_id, rd_id)
    first_run = client.get(f"/api/v1/projects/{project_id}/comparison-runs").json()[0]
    old_finding = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={first_run['id']}"
    ).json()[0]
    assert old_finding["left_position"]["quantity"] == 2
    assert old_finding["expected"] == "2.0"

    edited = client.patch(f"/api/v1/positions/{pd_position.id}", json={"quantity": 9})
    assert edited.status_code == 200, edited.text

    historical = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?run_id={first_run['id']}"
    ).json()[0]
    assert historical["left_position"]["quantity"] == 2
    assert historical["expected"] == "2.0"
    assert historical["actual"] == "3.0"


def test_ambiguous_candidate_list_keeps_snapshot_after_source_edit(
    client, project_id: str, text_pdf: bytes
) -> None:
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "FM-1 | Foundation plate | Concrete B25 | 3000x2000x300 | 2 | pcs")
    page.insert_text((72, 110), "FM-1 | Stair landing | Concrete B25 | 1500x1200x200 | 1 | pcs")
    try:
        duplicate_pdf = document.tobytes()
    finally:
        document.close()

    pd_id = _upload_set(client, project_id, "PD", duplicate_pdf)
    rd_id = _upload_set(client, project_id, "RD", text_pdf)
    _compare(client, project_id, pd_id, rd_id)
    ambiguous = client.get(
        f"/api/v1/projects/{project_id}/discrepancies?type=ambiguous_match"
    ).json()[0]

    candidate_url = f"/api/v1/discrepancies/{ambiguous['id']}/candidates"
    before = client.get(candidate_url).json()
    original = next(
        item for item in before["left_positions"] if item["name"] == "Foundation plate"
    )
    updated = client.patch(
        f"/api/v1/positions/{original['id']}",
        json={"name": "Edited foundation plate"},
    )
    assert updated.status_code == 200, updated.text

    historical_candidates = client.get(candidate_url).json()
    original_snapshot = next(
        item for item in historical_candidates["left_positions"] if item["id"] == original["id"]
    )
    assert original_snapshot["name"] == "Foundation plate"
    assert original_snapshot["source_text"] == original["source_text"]
