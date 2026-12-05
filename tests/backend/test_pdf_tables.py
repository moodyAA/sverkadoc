from __future__ import annotations

import pymupdf

from app.services.comparison import find_differences
from app.services.pdf import extract_pdf_pages, extract_position_candidates


def _foundation_specs_pdf(volume: str, extra_row: str = "") -> bytes:
    columns = (260, 302, 414, 540, 591, 664)
    headers = ("Поз.", "Обозначение", "Наименование", "Кол.", "Примечание")
    values = ("", "ГОСТ 19903-2015", "БСГ В15", volume, "м.куб.")
    with pymupdf.open() as document:
        page = document.new_page(width=700, height=500)
        font_name = "table-cyrillic"
        page.insert_font(fontname=font_name, fontbuffer=pymupdf.Font("helv").buffer)
        for foundation, top in (("Ф3", 100), ("Ф4", 250)):
            page.insert_text(
                (columns[0] + 8, top - 12),
                f"Спецификация элементов фундамента {foundation}",
                fontname=font_name,
                fontsize=10,
            )
            for x in columns:
                page.draw_line((x, top), (x, top + 50))
            for y in (top, top + 25, top + 50):
                page.draw_line((columns[0], y), (columns[-1], y))
            for baseline, cells in ((top + 16, headers), (top + 41, values)):
                for x, text in zip(columns, cells):
                    if text:
                        page.insert_text((x + 5, baseline), text, fontname=font_name, fontsize=9)
        if extra_row:
            page.insert_text((105, 430), extra_row)
        return document.tobytes()


def test_foundation_specs_compare_quantities_in_separate_tables() -> None:
    pd_page, = extract_pdf_pages(_foundation_specs_pdf("0,30"))
    rd_page, = extract_pdf_pages(_foundation_specs_pdf("0,45"))

    pd_rows = extract_position_candidates(pd_page)
    rd_rows = extract_position_candidates(rd_page)
    assert [(row.mark, row.quantity, row.unit) for row in pd_rows] == [
        ("Ф3 / бетон", 0.30, "м³"),
        ("Ф4 / бетон", 0.30, "м³"),
    ]
    assert [(row.mark, row.quantity, row.unit) for row in rd_rows] == [
        ("Ф3 / бетон", 0.45, "м³"),
        ("Ф4 / бетон", 0.45, "м³"),
    ]
    assert all("ГОСТ 19903-2015" in row.source_text for row in pd_rows + rd_rows)

    findings = find_differences(pd_rows, rd_rows)
    assert len(findings) == 2
    for finding in findings:
        assert finding.type == "parameter_mismatch"
        assert finding.field == "quantity"
        assert float(finding.expected) == 0.30
        assert float(finding.actual) == 0.45
        assert finding.left.mark == finding.right.mark


def test_finds_structured_rows_outside_recognized_grid() -> None:
    page, = extract_pdf_pages(_foundation_specs_pdf(
        "0,30",
        "K-7 | Foundation plate | Concrete B25 | 3000x2000x300 | 2 | pcs",
    ))

    candidates = extract_position_candidates(page)

    assert [row.mark for row in candidates] == ["Ф3 / бетон", "Ф4 / бетон", "K-7"]
    assert candidates[-1].quantity == 2
