from __future__ import annotations

from app.services.comparison import (
    compare_positions,
    normalize_mark,
    normalize_text,
    normalize_unit,
    position_match_score,
)
from app.services.pdf import ExtractedBlock, ExtractedPage, extract_position_candidates


def position(mark: str, **overrides):
    result = {
        "name": "Плита фундаментная",
        "mark": mark,
        "material": "Бетон B25",
        "size": "3000 x 2000 x 300",
        "quantity": 2,
        "unit": "шт",
    }
    result.update(overrides)
    return result


def test_normalizers_make_spacing_and_mark_separators_deterministic() -> None:
    assert normalize_text("  Бетон   B25 ") == "бетон b25"
    assert normalize_mark(" ФМ – 1 ") == "фм1"


def test_equal_normalized_positions_have_no_findings() -> None:
    findings = compare_positions(
        [position("ФМ-1")],
        [position(" фм 1 ", material=" бетон  B25 ", size="3000 X 2000 X 300")],
    )

    assert findings == []


def test_parameter_difference_is_reported_with_expected_and_actual_values() -> None:
    findings = compare_positions([position("ФМ-1", quantity=2)], [position("ФМ-1", quantity=3)])

    assert {
        "type": "parameter_mismatch",
        "field": "quantity",
        "expected": "2",
        "actual": "3",
    } in findings


def test_missing_and_extra_positions_are_not_silently_matched() -> None:
    findings = compare_positions(
        [position("ФМ-1")],
        [position("ФМ-2", name="Задвижка стальная", material="Чугун", size="DN200")],
    )

    assert {finding["type"] for finding in findings} == {"missing", "extra"}


def test_duplicate_marks_are_flagged_for_manual_review() -> None:
    findings = compare_positions(
        [position("ФМ-1"), position("ФМ-1", name="Плита под колонну")],
        [position("ФМ-1")],
    )

    assert any(finding["type"] == "ambiguous_match" for finding in findings)


def test_units_and_decimal_quantities_are_normalized() -> None:
    assert normalize_unit("м.куб.") == "м3"
    assert compare_positions(
        [position("ФМ-1", quantity=0.15, unit="м3")],
        [position("ФМ-1", quantity="0,15", unit="м.куб.")],
    ) == []


def test_match_score_is_high_for_equivalent_realistic_rows() -> None:
    score = position_match_score(
        position("1", name="∅10 A-I ГОСТ 34028-2016 L=1640", quantity=4, unit="шт"),
        position("1", name="∅10 A-I ГОСТ 34028-2016 L=1640", quantity=4, unit="шт"),
    )
    assert score >= 0.95


def test_pdf_candidate_parser_reconstructs_autocad_style_spec_row() -> None:
    page = ExtractedPage(
        page_number=3,
        text="1 ∅10 A-I ГОСТ 34028-2016 L=1640 4 1,01",
        code="357-20-КЖ",
        section="КЖ",
        mark=None,
        blocks=(
            ExtractedBlock(
                text="1 ∅10 A-I ГОСТ 34028-2016 L=1640 4 1,01",
                x=0.1,
                y=0.2,
                width=0.8,
                height=0.02,
            ),
        ),
    )

    candidates = extract_position_candidates(page)

    assert len(candidates) == 1
    assert candidates[0].mark == "1"
    assert candidates[0].quantity == 4
    assert candidates[0].size == "L=1640"


def test_pdf_candidate_parser_rejects_malformed_delimited_row() -> None:
    page = ExtractedPage(
        page_number=1,
        text="FM-1 | служебная строка | материал | 10 | не число | шт",
        code=None,
        section=None,
        mark=None,
        blocks=(
            ExtractedBlock(
                text="FM-1 | служебная строка | материал | 10 | не число | шт",
                x=0.1,
                y=0.2,
                width=0.8,
                height=0.02,
            ),
        ),
    )

    assert extract_position_candidates(page) == []
