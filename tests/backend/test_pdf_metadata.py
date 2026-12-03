from __future__ import annotations

from app.services.pdf import ExtractedBlock, extract_sheet_metadata


def _block(text: str, *, x: float = 0.1, y: float = 0.2) -> ExtractedBlock:
    return ExtractedBlock(text=text, x=x, y=y, width=0.2, height=0.02)


def test_title_block_code_wins_over_body_measurement_and_tu_number() -> None:
    body = (
        _block("стали ст31-г=3-1мм."),
        _block("ТУ 5769-001-14361167-2006", x=0.6, y=0.4),
        _block("357-20-КМ", x=0.3, y=0.6),
    )
    title_block = (
        _block("357-20-КР2.ГЧ", x=0.7, y=0.9),
        _block("Стадия Лист Листов", x=0.75, y=0.94),
    )

    code, section, mark = extract_sheet_metadata(body + title_block)

    assert (code, section, mark) == ("357-20-КР2.ГЧ", "КР", None)


def test_sro_identifier_and_position_mark_are_not_sheet_code_or_mark() -> None:
    blocks = (
        _block("СРО-П-182-02042013"),
        _block("Позиция КЖ-1"),
        _block("357-20-КЖ", x=0.8, y=0.82),
        _block("Стадия Лист Листов", x=0.75, y=0.9),
    )

    code, section, mark = extract_sheet_metadata(blocks)

    assert (code, section, mark) == ("357-20-КЖ", "КЖ", None)


def test_km_section_is_derived_from_title_block_code() -> None:
    blocks = (
        _block("357-20-КМ", x=0.75, y=0.85),
        _block("Стадия Лист Листов", x=0.75, y=0.9),
    )

    code, section, mark = extract_sheet_metadata(blocks)

    assert (code, section, mark) == ("357-20-КМ", "КМ", None)


def test_body_references_do_not_fill_title_block_metadata() -> None:
    blocks = (
        _block("357-20-КР2.ПЗ", x=0.2, y=0.3),
        _block("Марка: Ф-1", x=0.4, y=0.4),
        _block("3-1мм"),
    )

    assert extract_sheet_metadata(blocks) == (None, None, None)


def test_mark_is_extracted_only_from_explicit_title_block_label() -> None:
    blocks = (
        _block("Позиция КЖ-1", x=0.6, y=0.8),
        _block("357-20-КЖ", x=0.7, y=0.82),
        _block("Марка: Ф-1", x=0.68, y=0.9),
        _block("Стадия Лист Листов", x=0.75, y=0.92),
    )

    code, section, mark = extract_sheet_metadata(blocks)

    assert (code, section, mark) == ("357-20-КЖ", "КЖ", "Ф-1")


def test_closer_code_candidate_in_title_block_wins_over_nearby_reference() -> None:
    blocks = (
        _block("357-20-КМ", x=0.72, y=0.82),
        _block("357-20-КЖ", x=0.72, y=0.9),
        _block("Стадия Лист Листов", x=0.75, y=0.91),
    )

    assert extract_sheet_metadata(blocks) == (
        "357-20-КЖ",
        "КЖ",
        None,
    )
