from __future__ import annotations

from app.services.comparison import find_differences, position_match_score


def position(mark: str, **overrides):
    result = {
        "name": "Плита фундаментная",
        "mark": mark,
        "material": "Бетон B25",
        "size": "3000x2000x300",
        "quantity": 2,
        "unit": "шт",
    }
    result.update(overrides)
    return result


def test_identity_score_uses_name_and_mark_not_comparison_fields() -> None:
    left = position("КЖ-1")
    right = position(
        "КЖ-1",
        material="Сталь",
        size="100x100",
        quantity=99,
        unit="компл",
    )

    assert position_match_score(left, right) == 1.0


def test_unique_fuzzy_pair_above_threshold_is_accepted() -> None:
    left = position("КЖ-1")
    right = position("КЖ-1А")

    findings = find_differences([left], [right])

    assert len(findings) == 1
    assert findings[0].type == "matched"
    assert findings[0].match_method == "fuzzy_attributes"
    assert 0.92 <= findings[0].match_score < 1.0


def test_fuzzy_identity_survives_real_quantity_size_and_unit_differences() -> None:
    left = position("КЖ-1", quantity=2, size="3000x2000x300", unit="шт")
    right = position("КЖ-1А", quantity=3, size="3000x2000x350", unit="компл")

    findings = find_differences([left], [right])

    assert {finding.type for finding in findings} == {"parameter_mismatch"}
    assert {finding.field for finding in findings} == {"quantity", "size", "unit"}
    assert all(finding.match_method == "fuzzy_attributes" for finding in findings)


def test_close_fuzzy_candidates_remain_ambiguous() -> None:
    left = position("КЖ-1")
    best = position("КЖ-1А")
    close = position("КЖ-1Б", unit="компл")

    findings = find_differences([left], [best, close])

    assert len(findings) == 1
    assert findings[0].type == "ambiguous_match"
    assert findings[0].candidate_left == (left,)
    assert findings[0].candidate_right == (best, close)


def test_duplicate_exact_marks_are_still_ambiguous() -> None:
    left_one = position("КЖ-1")
    left_two = position("КЖ-1", name="Площадка лестницы")
    right = position("КЖ-1")

    findings = find_differences([left_one, left_two], [right])

    assert len(findings) == 1
    assert findings[0].type == "ambiguous_match"
    assert findings[0].candidate_left == (left_one, left_two)
    assert findings[0].candidate_right == (right,)


def test_non_plausible_fuzzy_positions_remain_missing_and_extra() -> None:
    left = position("КЖ-1")
    right = position(
        "ОВ-99",
        name="Клапан обратный",
        material="Сталь",
        size="DN150",
        quantity=1,
        unit="шт",
    )

    findings = find_differences([left], [right])

    assert {finding.type for finding in findings} == {"missing", "extra"}
