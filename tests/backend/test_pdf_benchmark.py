from __future__ import annotations

import json
import re
from pathlib import Path

from app.services.comparison import find_differences
from app.services.pdf import (
    ExtractedBlock,
    ExtractedPage,
    extract_pdf_pages,
    extract_position_candidates,
)

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PATH = ROOT / "tests/fixtures/pdf_extraction_golden.json"


def _normalize(value: str) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", value.casefold())


def _candidate_key(candidate) -> tuple[str, str, float | None, str | None]:
    return (
        _normalize(candidate.mark),
        _normalize(candidate.name),
        candidate.quantity,
        _normalize(candidate.unit) if candidate.unit else None,
    )


def _expected_key(row: dict) -> tuple[str, str, float | None, str | None]:
    return (
        _normalize(row["mark"]),
        _normalize(row["name"]),
        float(row["quantity"]),
        _normalize(row["unit"]),
    )


def test_reference_pdf_golden_precision_recall_and_row_bbox() -> None:
    """проверяет качество извлечения на контрольных pdf."""
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    expected_minimum = golden["precision_recall_minimum"]
    bbox_hit_minimum = golden["bbox_row_hit_rate_minimum"]

    for filename, metadata in golden["sets"].items():
        pages = extract_pdf_pages((ROOT / "tests" / "fixtures" / filename).read_bytes())
        candidates = [candidate for page in pages for candidate in extract_position_candidates(page)]
        expected_rows = metadata["rows"]
        expected = [_expected_key(row) for row in expected_rows]
        predicted = [_candidate_key(candidate) for candidate in candidates]

        true_positives = sum(key in expected for key in predicted)
        precision = true_positives / max(1, len(predicted))
        recall = true_positives / max(1, len(expected))
        assert precision >= expected_minimum, f"{filename}: precision={precision:.3f}"
        assert recall >= expected_minimum, f"{filename}: recall={recall:.3f}"
        assert len(predicted) == len(set(predicted)), f"{filename}: duplicate extracted positions"

        candidate_by_key = {_candidate_key(candidate): candidate for candidate in candidates}
        expected_page_height = 595.0
        bbox_hits = 0
        for row in expected_rows:
            candidate = candidate_by_key[_expected_key(row)]
            box = candidate.block
            center_y = box.y + box.height / 2
            # у контрольной строки известна высота. оставляем запас на шрифт,
            # но не принимаем рамки размером со страницу или весь блок.
            expected_center_y = (expected_page_height - row["baseline_y"] + 2.5) / expected_page_height
            if abs(center_y - expected_center_y) <= 0.02 and 0 < box.height < 0.06:
                bbox_hits += 1
        bbox_hit_rate = bbox_hits / max(1, len(expected_rows))
        assert bbox_hit_rate >= bbox_hit_minimum, f"{filename}: row bbox hit rate={bbox_hit_rate:.3f}"
        assert all(0 <= candidate.confidence <= 1 for candidate in candidates)


def test_reference_pair_golden_discrepancies_match_expected_types() -> None:
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    sets = {}
    for filename in golden["sets"]:
        pages = extract_pdf_pages((ROOT / "tests" / "fixtures" / filename).read_bytes())
        sets[filename] = [
            candidate for page in pages for candidate in extract_position_candidates(page)
        ]

    pd_rows = sets["pd-check.pdf"]
    rd_rows = sets["rd-check.pdf"]
    findings = find_differences(pd_rows, rd_rows)
    observed = []
    for finding in findings:
        if finding.type == "matched":
            continue
        position = finding.left or finding.right
        item = {"mark": position.mark, "type": finding.type}
        if finding.field:
            item.update(
                field=finding.field,
                expected=finding.expected,
                actual=finding.actual,
            )
        observed.append(item)

    def same_finding(actual: dict, expected: dict) -> bool:
        if actual["mark"] != expected["mark"] or actual["type"] != expected["type"]:
            return False
        if "field" not in expected:
            return True
        return (
            actual.get("field") == expected["field"]
            and float(actual["expected"]) == float(expected["expected"])
            and float(actual["actual"]) == float(expected["actual"])
        )

    for expected in golden["expected_findings"]:
        assert any(same_finding(actual, expected) for actual in observed), (
            f"Expected {expected}; got {observed}"
        )
    assert len(observed) == len(golden["expected_findings"]), observed


def test_parser_reconstructs_multiline_table_cell_as_one_row() -> None:
    page = ExtractedPage(
        page_number=2,
        text="КЖ-7 | Плита\nперекрытия | бетон B25 | 6000x3000x220 | 4 | шт",
        code="357-20-КЖ",
        section="КЖ",
        mark="КЖ-7",
        blocks=(
            ExtractedBlock(
                text="КЖ-7 | Плита",
                x=0.08,
                y=0.31,
                width=0.22,
                height=0.02,
            ),
            ExtractedBlock(
                text="перекрытия | бетон B25 | 6000x3000x220 | 4 | шт",
                x=0.08,
                y=0.335,
                width=0.48,
                height=0.02,
            ),
        ),
    )

    candidates = extract_position_candidates(page)

    assert len(candidates) == 1
    assert candidates[0].mark == "КЖ-7"
    assert _normalize(candidates[0].name) == _normalize("Плита перекрытия")
    assert candidates[0].quantity == 4
    assert candidates[0].unit == "шт"
    assert candidates[0].block.height < 0.06


def test_parser_rejects_prose_and_malformed_specification_rows() -> None:
    page = ExtractedPage(
        page_number=1,
        text="КЖ-8 предусмотрена в примечании.\nКЖ-9 | Плита | бетон B25 | 6000 | нет числа | шт",
        code=None,
        section="КЖ",
        mark=None,
        blocks=(
            ExtractedBlock("КЖ-8 предусмотрена в примечании.", 0.08, 0.2, 0.6, 0.02),
            ExtractedBlock("КЖ-9 | Плита | бетон B25 | 6000 | нет числа | шт", 0.08, 0.3, 0.6, 0.02),
        ),
    )

    assert extract_position_candidates(page) == []


def test_low_confidence_candidate_stays_marked_for_inspector_review() -> None:
    """низкая уверенность сохраняется и не повышается сама."""
    page = ExtractedPage(
        page_number=1,
        text="КЖ-10 Плита перекрытия бетон B25 L=6000 2 1,01",
        code=None,
        section="КЖ",
        mark=None,
        blocks=(
            ExtractedBlock(
                "КЖ-10 Плита перекрытия бетон B25 L=6000 2 1,01",
                0.08,
                0.3,
                0.7,
                0.02,
            ),
        ),
    )

    candidates = extract_position_candidates(page)

    assert len(candidates) == 1
    assert candidates[0].confidence < 0.75
    assert candidates[0].quantity == 2
    assert candidates[0].unit == "шт"


def test_fallback_does_not_read_drawing_dimensions_as_a_position() -> None:
    text = "2 2 1300 76 1248 76 L=1248 1225 1400"
    page = ExtractedPage(
        page_number=1,
        text=text,
        code=None,
        section=None,
        mark=None,
        blocks=(ExtractedBlock(text, 0.08, 0.3, 0.7, 0.02),),
    )

    assert extract_position_candidates(page) == []
