import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from app.services.pdf_tables import TableRow, Word, extract_table_rows


class PdfValidationError(ValueError):
    pass


@dataclass(frozen=True)
class ExtractedBlock:
    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class ExtractedPage:
    page_number: int
    text: str
    code: str | None
    section: str | None
    mark: str | None
    blocks: tuple[ExtractedBlock, ...]
    table_positions: tuple["PositionCandidate", ...] = ()


@dataclass(frozen=True)
class PositionCandidate:
    """кандидат позиции, собранный из строки спецификации."""

    mark: str
    name: str
    material: str | None
    size: str | None
    quantity: float | None
    unit: str | None
    confidence: float
    block: ExtractedBlock
    source_text: str


@dataclass(frozen=True)
class PopplerPage:
    blocks: tuple[ExtractedBlock, ...]
    words: tuple[Word, ...]


_MARK_RE = re.compile(
    r"^(?P<mark>(?:[А-ЯA-Z]{1,4}[- ]?\d+[А-ЯA-Z0-9-]*|\d{1,2}))\s+(?P<rest>.+)$",
    flags=re.IGNORECASE,
)
_DETAIL_RE = re.compile(
    r"(?:ГОСТ|ОСТ|СП\s*\d|L\s*=|[∅Ø]\s*\d|\b[ВB]\s*\d{2}\b|\bбетон\b|\bарматур\w*\b|\bфундамент\w*\b|\bтруб\w*\b|\bкг\b|\bм[ .]?куб)",
    flags=re.IGNORECASE,
)
_SHEET_CODE_RE = re.compile(
    r"(?<![А-ЯA-Z0-9])(?P<code>\d{2,4}-\d{1,3}-(?:КР|КЖ|КМ|ОВ|СП)\d*(?:\.[А-ЯA-Z0-9-]+)?)(?![А-ЯA-Z0-9])",
    flags=re.IGNORECASE,
)
_SECTION_LABEL_RE = re.compile(r"\bраздел\s*[:№-]?\s*(КР|КЖ|КМ|ОВ)\b", flags=re.IGNORECASE)
_MARK_LABEL_RE = re.compile(r"\bмарка\s*[:№-]\s*([А-ЯA-Z0-9][А-ЯA-Z0-9./-]{0,39})", flags=re.IGNORECASE)


def extract_position_candidates(page: ExtractedPage) -> list[PositionCandidate]:
    """взять строки из таблицы и проверить отдельные строки за её пределами.

    если на листе есть таблица, вне неё принимаем лишь явно разделённые поля.
    размеры и примечания рядом с чертежом не считаем позициями.
    """
    candidates = list(page.table_positions)
    if candidates and not any("|" in block.text or ";" in block.text for block in page.blocks):
        return candidates
    seen = {(candidate.mark.casefold(), candidate.name.casefold()) for candidate in candidates}
    for row in _candidate_rows(page.blocks):
        line = re.sub(r"\s+", " ", row.text).strip()
        candidate = _candidate_from_line(line, row, allow_inferred=not page.table_positions)
        if candidate is None:
            continue
        x, y = row.x + row.width / 2, row.y + row.height / 2
        if any(
            table.block.x <= x <= table.block.x + table.block.width
            and table.block.y <= y <= table.block.y + table.block.height
            for table in page.table_positions
        ):
            continue
        key = (candidate.mark.casefold(), candidate.name.casefold())
        if key in seen:
            continue
        seen.add(key)
        candidates.append(candidate)
    return candidates


def _candidate_rows(blocks: tuple[ExtractedBlock, ...]) -> list[ExtractedBlock]:
    """объединить строку с маркой и расположенные рядом продолжения.

    poppler и pymupdf возвращают координаты строк. строка с распознанной маркой
    начинает новую позицию. следующие короткие строки добавляются к ней, пока
    не встретится другая марка или граница между строками и столбцами. так
    область подсветки не захватывает весь абзац.
    """
    ordered = sorted(blocks, key=lambda item: (item.y, item.x))
    starters = [index for index, block in enumerate(ordered) if _MARK_RE.match(re.sub(r"\s+", " ", block.text).strip())]
    if not starters:
        return ordered

    rows: list[ExtractedBlock] = []
    starter_set = set(starters)
    for starter_number, index in enumerate(starters):
        start = ordered[index]
        next_starter = starters[starter_number + 1] if starter_number + 1 < len(starters) else len(ordered)
        members = [start]
        start_right = start.x + start.width
        for candidate in ordered[index + 1 : next_starter]:
            vertical_gap = candidate.y - (members[-1].y + members[-1].height)
            if vertical_gap > 0.025 or candidate.y - start.y > 0.06:
                break
            # оставить продолжение в том же столбце, не захватывая соседние.
            if candidate.x > start_right + 0.35:
                continue
            members.append(candidate)
        rows.append(_join_blocks(members))

    # сохранить и строки без распознанной в начале марки: они могут быть
    # размечены явными разделителями.
    rows.extend(block for i, block in enumerate(ordered) if i not in starter_set and not any(
        index < i < (starters[position + 1] if position + 1 < len(starters) else len(ordered))
        and abs(block.y - ordered[index].y) <= 0.06
        for position, index in enumerate(starters)
    ))
    return sorted(rows, key=lambda item: (item.y, item.x))


def _join_blocks(blocks: list[ExtractedBlock]) -> ExtractedBlock:
    ordered = sorted(blocks, key=lambda item: (item.y, item.x))
    x_min = min(item.x for item in ordered)
    y_min = min(item.y for item in ordered)
    x_max = max(item.x + item.width for item in ordered)
    y_max = max(item.y + item.height for item in ordered)
    return ExtractedBlock(
        text=" ".join(re.sub(r"\s+", " ", item.text).strip() for item in ordered if item.text.strip()),
        x=x_min,
        y=y_min,
        width=max(0.0, x_max - x_min),
        height=max(0.0, y_max - y_min),
    )


def _candidate_from_line(line: str, block: ExtractedBlock, *, allow_inferred: bool) -> PositionCandidate | None:
    cells = [value.strip() for value in re.split(r"\s*[;|]\s*", line) if value.strip()]
    if len(cells) >= 6 and _is_mark(cells[0]):
        quantity = _parse_number(cells[4])
        if quantity is None or len(cells[1]) < 3 or not cells[5]:
            return None
        return PositionCandidate(
            mark=cells[0],
            name=cells[1][:255],
            material=cells[2][:255] or None,
            size=cells[3][:120] or None,
            quantity=quantity,
            unit=cells[5][:32] or None,
            confidence=0.9,
            block=block,
            source_text=line,
        )

    if not allow_inferred:
        return None
    match = _MARK_RE.match(line)
    if not match:
        return None
    mark, rest = match.group("mark"), match.group("rest")
    if len(rest) < 4 or not re.search(r"[А-ЯA-Z]", rest, flags=re.IGNORECASE):
        return None
    if not _DETAIL_RE.search(rest):
        return None
    trailing = re.search(
        r"(?<![\w.,+\-–—])(?P<quantity>\d+(?:[.,]\d+)?)\s+(?P<mass>\d+(?:[.,]\d+)?)\s*$",
        rest,
    )
    quantity = _parse_number(trailing.group("quantity")) if trailing else None
    quantity_is_size = bool(trailing and rest[: trailing.start()].rstrip().endswith("="))
    if quantity_is_size:
        quantity = _parse_number(trailing.group("mass"))
    if quantity is None:
        return None
    unit = "шт" if quantity is not None else None
    row_text = rest[: trailing.start()].strip() if trailing else rest
    if quantity_is_size and trailing:
        row_text = f"{row_text}{trailing.group('quantity')}"
    row_text = re.sub(r"^(?:\d+\s+)+(?=[^\d\s])", "", row_text).strip()
    # размер на чертеже без названия или обозначения детали не является позицией.
    without_length = re.sub(
        r"\bL\s*=\s*\d+(?:[.,]\d+)?(?:\s*(?:мм|см|м)\b)?", "", row_text, flags=re.IGNORECASE
    )
    if not re.search(r"[А-ЯЁA-Z]", without_length, flags=re.IGNORECASE):
        return None
    size, material = _position_attributes(row_text)
    # количество уже найдено, поэтому для такой строки задана одна оценка.
    # это оценка по правилам, а не вероятность правильного распознавания.
    confidence = 0.72
    return PositionCandidate(
        mark=mark,
        name=row_text[:255],
        material=material,
        size=size,
        quantity=quantity,
        unit=unit,
        confidence=confidence,
        block=block,
        source_text=line,
    )


def _position_attributes(name: str, designation: str = "") -> tuple[str | None, str | None]:
    size = _match(r"(?:L\s*=\s*[^ ]+|\d+(?:[.,]\d+)?\s*[xх×]\s*[^,; ]+)", name)
    material = _match(
        r"(?:бетон\s*(?:класса\s*)?[A-ZА-Я]?\d{1,3}|\bБСГ\s+[ВB]\d+(?:[.,]\d+)?"
        r"|[A-ZА-Я]\s*[-]?\s*\d{2,3}(?!\d)|ГОСТ\s*\d[\d.-]*)",
        f"{name} {designation}",
    )
    return (size[:120] if size else None, material[:255] if material else None)


def _table_candidate(row: TableRow, page_width: float, page_height: float) -> PositionCandidate:
    x0, y0, x1, y1 = row.bounds
    left = max(0.0, min(1.0, x0 / page_width))
    top = max(0.0, min(1.0, y0 / page_height))
    right = max(left, min(1.0, x1 / page_width))
    bottom = max(top, min(1.0, y1 / page_height))
    size, material = _position_attributes(row.name, row.designation)
    return PositionCandidate(
        mark=row.mark,
        name=row.name[:255],
        material=material,
        size=size,
        quantity=row.quantity,
        unit=row.unit,
        confidence=0.9 if row.unit else 0.72,
        block=ExtractedBlock(row.source_text, left, top, right - left, bottom - top),
        source_text=row.source_text,
    )


def _is_mark(value: str) -> bool:
    return bool(re.fullmatch(r"(?:[А-ЯA-Z]{1,4}[- ]?\d+[А-ЯA-Z0-9-]*|\d{1,2})", value, re.IGNORECASE))


def _parse_number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value.replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def extract_pdf_pages(content: bytes) -> list[ExtractedPage]:
    """проверить текстовый pdf и получить основные данные листов без распознавания сканов."""
    if not content.startswith(b"%PDF"):
        raise PdfValidationError("Файл не является корректным PDF")
    try:
        import pymupdf as fitz

        document = fitz.open(stream=content, filetype="pdf")
    except Exception as error:  # pymupdf может выдавать ошибки своего формата.
        raise PdfValidationError("Не удалось прочитать PDF") from error
    try:
        poppler_pages = _extract_poppler_pages(content)
        pages = []
        for number, page in enumerate(document, start=1):
            poppler_page = poppler_pages.get(number)
            poppler_blocks = poppler_page.blocks if poppler_page else ()
            text = "\n".join(block.text for block in poppler_blocks).strip()
            if not text:
                text = page.get_text("text").strip()
            if not text:
                continue
            page_rect = page.rect
            blocks = list(poppler_blocks)
            if not blocks:
                blocks = _extract_pymupdf_line_blocks(page, page_rect)
            code, section, mark = extract_sheet_metadata(tuple(blocks))
            table_rows = extract_table_rows(page)
            if not table_rows and poppler_page:
                # перенести координаты слов poppler на размеры той же страницы pymupdf.
                words = [word.scale(page_rect.width, page_rect.height) for word in poppler_page.words]
                table_rows = extract_table_rows(page, words)
            pages.append(
                ExtractedPage(
                    page_number=number,
                    text=text,
                    code=code,
                    section=section,
                    mark=mark,
                    blocks=tuple(blocks),
                    table_positions=tuple(
                        _table_candidate(row, page_rect.width, page_rect.height) for row in table_rows
                    ),
                )
            )
    finally:
        document.close()
    if not pages:
        raise PdfValidationError("PDF не содержит текстового слоя")
    return pages


def _extract_poppler_pages(content: bytes) -> dict[int, PopplerPage]:
    """использовать poppler, если pymupdf неверно читает шрифты autocad."""
    if shutil.which("pdftotext") is None:
        return {}
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temporary:
            temporary.write(content)
            temporary_path = temporary.name
        result = subprocess.run(
            ["pdftotext", "-bbox-layout", "-cropbox", "-enc", "UTF-8", temporary_path, "-"],
            capture_output=True,
            check=False,
            timeout=20,
        )
        if result.returncode != 0:
            return {}
        root = ET.fromstring(result.stdout)
    except (OSError, ET.ParseError, subprocess.SubprocessError):
        return {}
    finally:
        if temporary_path:
            try:
                import os

                os.unlink(temporary_path)
            except OSError:
                pass

    pages: dict[int, PopplerPage] = {}
    page_nodes = root.findall(".//{*}page")
    if not page_nodes:
        page_nodes = root.findall(".//page")
    for page_number, page_node in enumerate(page_nodes, start=1):
        page_width = float(page_node.attrib.get("width", "1")) or 1.0
        page_height = float(page_node.attrib.get("height", "1")) or 1.0
        blocks: list[ExtractedBlock] = []
        page_words: list[Word] = []
        line_nodes = page_node.findall(".//{*}line")
        if not line_nodes:
            line_nodes = page_node.findall(".//line")
        for line_node in line_nodes:
            words = [word for word in list(line_node) if word.tag.rsplit("}", 1)[-1] == "word"]
            values = [" ".join(word.itertext()).strip() for word in words]
            values = [value for value in values if value]
            if not values:
                continue
            for word in words:
                word_text = " ".join(word.itertext()).strip()
                if word_text:
                    page_words.append(Word(word_text, (
                        float(word.attrib.get("xMin", "0")) / page_width,
                        float(word.attrib.get("yMin", "0")) / page_height,
                        float(word.attrib.get("xMax", "0")) / page_width,
                        float(word.attrib.get("yMax", "0")) / page_height,
                    )))
            x_min = float(line_node.attrib.get("xMin", "0"))
            y_min = float(line_node.attrib.get("yMin", "0"))
            x_max = float(line_node.attrib.get("xMax", str(x_min)))
            y_max = float(line_node.attrib.get("yMax", str(y_min)))
            blocks.append(
                ExtractedBlock(
                    text=" ".join(values),
                    x=max(0.0, min(1.0, x_min / page_width)),
                    y=max(0.0, min(1.0, y_min / page_height)),
                    width=max(0.0, min(1.0, (x_max - x_min) / page_width)),
                    height=max(0.0, min(1.0, (y_max - y_min) / page_height)),
                )
            )
        pages[page_number] = PopplerPage(tuple(_merge_aligned_blocks(blocks)), tuple(page_words))
    return pages


def _extract_pymupdf_line_blocks(page: object, page_rect: object) -> list[ExtractedBlock]:
    """собрать строки по координатам слов, если poppler недоступен."""
    words = page.get_text("words", sort=True)
    grouped: dict[tuple[int, int], list[tuple]] = {}
    for word in words:
        if len(word) < 8 or not str(word[4]).strip():
            continue
        grouped.setdefault((int(word[5]), int(word[6])), []).append(word)
    if grouped:
        lines = []
        for line_words in grouped.values():
            line_words.sort(key=lambda item: item[7])
            x_min = min(item[0] for item in line_words)
            y_min = min(item[1] for item in line_words)
            x_max = max(item[2] for item in line_words)
            y_max = max(item[3] for item in line_words)
            lines.append(
                ExtractedBlock(
                    text=" ".join(str(item[4]) for item in line_words),
                    x=max(0.0, min(1.0, x_min / page_rect.width)),
                    y=max(0.0, min(1.0, y_min / page_rect.height)),
                    width=max(0.0, min(1.0, (x_max - x_min) / page_rect.width)),
                    height=max(0.0, min(1.0, (y_max - y_min) / page_rect.height)),
                )
            )
        return lines
    blocks = []
    for block in page.get_text("blocks"):
        block_text = str(block[4]).strip()
        if not block_text:
            continue
        blocks.append(
            ExtractedBlock(
                text=block_text,
                x=max(0.0, min(1.0, block[0] / page_rect.width)),
                y=max(0.0, min(1.0, block[1] / page_rect.height)),
                width=max(0.0, min(1.0, (block[2] - block[0]) / page_rect.width)),
                height=max(0.0, min(1.0, (block[3] - block[1]) / page_rect.height)),
            )
        )
    return blocks


def _merge_aligned_blocks(blocks: list[ExtractedBlock]) -> list[ExtractedBlock]:
    """объединить соседние столбцы, которые poppler вернул отдельно."""
    groups: list[list[ExtractedBlock]] = []
    for block in sorted(blocks, key=lambda item: (item.y, item.x)):
        group = next(
            (
                candidate
                for candidate in groups
                if abs(candidate[0].y - block.y) <= 0.006
                and block.x - max(item.x + item.width for item in candidate) <= 0.3
            ),
            None,
        )
        if group is None:
            groups.append([block])
        else:
            group.append(block)
    merged: list[ExtractedBlock] = []
    for group in groups:
        ordered = sorted(group, key=lambda item: item.x)
        x_min = min(item.x for item in ordered)
        y_min = min(item.y for item in ordered)
        x_max = max(item.x + item.width for item in ordered)
        y_max = max(item.y + item.height for item in ordered)
        merged.append(
            ExtractedBlock(
                text=" ".join(item.text.replace("\n", " ").strip() for item in ordered if item.text.strip()),
                x=x_min,
                y=y_min,
                width=max(0.0, x_max - x_min),
                height=max(0.0, y_max - y_min),
            )
        )
    return merged


def _match(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, flags=re.IGNORECASE)
    return match.group(0) if match else None


def extract_sheet_metadata(
    blocks: tuple[ExtractedBlock, ...]
) -> tuple[str | None, str | None, str | None]:
    """осторожно извлечь данные листа из штампа внизу справа.

    поиск по всему листу может принять толщину, номер ТУ или ссылку за шифр.
    здесь принимаются только известные шифры из области штампа. марка листа
    возвращается только при явной подписи «марка». обозначение позиции, например
    «кж-1», маркой листа не считается.
    """
    title_blocks = tuple(
        block for block in blocks if block.x >= 0.5 and block.y >= 0.75 and block.text.strip()
    )
    title_block_text = "\n".join(block.text for block in title_blocks)
    anchors = [
        block
        for block in title_blocks
        if re.search(r"\b(?:стадия|лист(?:ов)?)\b", block.text, flags=re.IGNORECASE)
    ]
    code_candidates = [
        (block, match.group("code"))
        for block in title_blocks
        for match in _SHEET_CODE_RE.finditer(block.text)
    ]
    #внизу страницы может встретиться ссылка на другой шифр.
    # искать шифр рядом с подписями «лист» и «стадия», а не по порядку текста.
    ranked_codes = [
        (min(abs(block.y - anchor.y) for anchor in anchors), -block.y, -block.x, value)
        for block, value in code_candidates
        if anchors
    ]
    ranked_codes = [candidate for candidate in ranked_codes if candidate[0] <= 0.15]
    ranked_codes.sort()
    code = ranked_codes[0][3] if ranked_codes else None

    section_match = re.search(r"-(КР|КЖ|КМ|ОВ|СП)\d*(?:\.|$)", code, flags=re.IGNORECASE) if code else None
    section = section_match.group(1).upper() if section_match else None
    if section is None:
        labelled_section = _SECTION_LABEL_RE.search(title_block_text)
        section = labelled_section.group(1).upper() if labelled_section else None

    mark_match = _MARK_LABEL_RE.search(title_block_text)
    mark = mark_match.group(1).strip(".,;:") if mark_match else None
    return code, section, mark
