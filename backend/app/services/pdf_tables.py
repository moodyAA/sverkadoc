from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pymupdf import Page


_NAME_HEADERS = {"наименование"}
_QUANTITY_HEADERS = {"кол", "колво", "количество", "кон"}
_MARK_HEADERS = {"поз", "позиция", "марка"}
_DESIGNATION_HEADERS = {"обозначение"}
_UNIT_HEADERS = {"едизм", "единица", "единицаизмерения", "ед"}
_TABLE_TITLE = re.compile(r"спе[цш]ифика[цш]и[яи]", re.IGNORECASE)
_SCOPE_CODE = re.compile(r"\b([А-ЯA-Z]{1,5}[- ]?\d+(?:[.-]\d+)*)\b", re.IGNORECASE)
_SCOPE_POSITION = re.compile(r"\bпозици[яи]\s+(\d+)", re.IGNORECASE)
_NUMBER_AND_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)(?:\s*([^\d].*))?")


@dataclass(frozen=True)
class Word:
    text: str
    bounds: tuple[float, float, float, float]

    @property
    def x(self) -> float:
        return (self.bounds[0] + self.bounds[2]) / 2

    @property
    def y(self) -> float:
        return (self.bounds[1] + self.bounds[3]) / 2

    def scale(self, width: float, height: float) -> Word:
        x0, y0, x1, y1 = self.bounds
        return Word(self.text, (x0 * width, y0 * height, x1 * width, y1 * height))


@dataclass(frozen=True)
class TableRow:
    mark: str
    name: str
    designation: str
    quantity: float
    unit: str | None
    source_text: str
    bounds: tuple[float, float, float, float]


@dataclass(frozen=True)
class Rule:
    coordinate: float
    start: float
    end: float


def _header(text: str) -> str:
    return re.sub(r"[^а-яa-z0-9]+", "", text.casefold())


def _rules(page: Page) -> tuple[list[Rule], list[Rule]]:
    horizontal: list[Rule] = []
    vertical: list[Rule] = []
    for path in page.get_cdrawings():
        x0, y0, x1, y1 = path["rect"]
        width, height = x1 - x0, y1 - y0
        if height <= 1 and width >= 18:
            horizontal.append(Rule((y0 + y1) / 2, x0, x1))
        if width <= 1 and height >= 12:
            vertical.append(Rule((x0 + x1) / 2, y0, y1))
        if width > 1 and height > 1:
            # иногда границы нескольких ячеек лежат в одном пути.
            for kind, *items in path["items"]:
                if kind == "l":
                    (a, b), (c, d) = items
                    if abs(d - b) <= 1 and abs(c - a) >= 18:
                        horizontal.append(Rule((b + d) / 2, min(a, c), max(a, c)))
                    if abs(c - a) <= 1 and abs(d - b) >= 12:
                        vertical.append(Rule((a + c) / 2, min(b, d), max(b, d)))
                elif kind == "re":
                    a, b, c, d = items[0]
                    if c - a >= 18 and d - b >= 12:
                        horizontal.extend((Rule(b, a, c), Rule(d, a, c)))
                        vertical.extend((Rule(a, b, d), Rule(c, b, d)))
    return horizontal, vertical


def _cell_text(words: list[Word]) -> str:
    if not words:
        return ""
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda item: (item.y, item.x)):
        if lines and word.y - lines[-1][0].y <= 5:
            lines[-1].append(word)
        else:
            lines.append([word])
    return " ".join(word.text for line in lines for word in sorted(line, key=lambda item: item.x))


def _scope(words: list[Word], left: float, top: float, right: float) -> str:
    titles = [
        word
        for word in words
        if left <= word.x <= right and 0 < top - word.y <= 55 and _TABLE_TITLE.search(word.text)
    ]
    if not titles:
        return ""
    title = max(titles, key=lambda word: word.y)
    text = _cell_text(
        [word for word in words if left <= word.x <= right and abs(word.y - title.y) <= 5]
    )
    number = _SCOPE_POSITION.search(text)
    if number:
        return f"позиция {number.group(1)}"
    code = _SCOPE_CODE.search(text)
    if code:
        return code.group(1).upper()
    heading = _TABLE_TITLE.search(text)
    return text[heading.end() :].strip()[:50] if heading else ""


def _unit(text: str) -> str | None:
    key = re.sub(r"[.\s]+", "", text.casefold())
    return {
        "мкуб": "м³",
        "м3": "м³",
        "м³": "м³",
        "мкв": "м²",
        "м2": "м²",
        "м²": "м²",
        "м": "м",
        "кг": "кг",
        "т": "т",
        "л": "л",
        "шт": "шт",
        "штук": "шт",
        "компл": "компл.",
        "комплект": "компл.",
    }.get(key)


def _row(cells: list[list[Word]], columns: dict[str, int], scope: str) -> TableRow | None:
    values = [_cell_text(cell) for cell in cells]
    quantity_cell = values[columns["quantity"]]
    match = _NUMBER_AND_UNIT.fullmatch(quantity_cell)
    if not match:
        return None
    quantity = float(match[1].replace(",", "."))
    unit = _unit(match[2]) if match[2] else None
    if match[2] and not unit:
        return None
    unit = unit or next(
        (
            parsed
            for field in ("unit", "remark")
            if field in columns and (parsed := _unit(values[columns[field]]))
        ),
        None,
    )
    name = values[columns["name"]].strip(",;")
    if not name or not any(character.isalpha() for character in name):
        return None
    designation = values[columns["designation"]] if "designation" in columns else ""
    mark = values[columns["mark"]].strip() if "mark" in columns else ""
    if mark and not re.fullmatch(r"[\w./-]+(?:\s+[\w./-]+)?", mark):
        return None
    if not mark:
        if not scope or not (unit or designation):
            return None
        mark = (
            "бетон" if re.search(r"\b(?:БСГ|бетон)\b", name, re.IGNORECASE) else designation or name
        )
    elif unit is None and quantity.is_integer():
        unit = "шт"
    if scope:
        mark = f"{scope} / {mark}"
    words = [word for cell in cells for word in cell]
    bounds = (
        min(word.bounds[0] for word in words),
        min(word.bounds[1] for word in words),
        max(word.bounds[2] for word in words),
        max(word.bounds[3] for word in words),
    )
    return TableRow(mark[:120], name, designation, quantity, unit, " | ".join(values), bounds)


def _table_rows(
    words: list[Word],
    names: Word,
    quantity: Word,
    horizontal: list[Rule],
    vertical: list[Rule],
) -> list[TableRow]:
    spanning = [rule for rule in horizontal if rule.start < names.x < quantity.x < rule.end]
    above = min(
        (rule for rule in spanning if 0 < quantity.y - rule.coordinate <= 55),
        key=lambda rule: quantity.y - rule.coordinate,
        default=None,
    )
    below = min(
        (rule for rule in spanning if 0 < rule.coordinate - quantity.y <= 55),
        key=lambda rule: rule.coordinate - quantity.y,
        default=None,
    )
    if (
        above is None
        or below is None
        or abs(above.start - below.start) > 3
        or abs(above.end - below.end) > 3
    ):
        return []
    top, header_end = above.coordinate, below.coordinate
    left, right = above.start, above.end
    boundaries = [
        rule
        for rule in vertical
        if left - 2 <= rule.coordinate <= right + 2
        and rule.start <= top + 2
        and rule.end >= header_end - 2
    ]
    xs = sorted(
        {round(rule.coordinate, 1) for rule in boundaries} | {round(left, 1), round(right, 1)}
    )
    xs = [x for i, x in enumerate(xs) if i == 0 or x - xs[i - 1] > 1]
    quantity_left = max((x for x in xs if x < quantity.x), default=left)
    quantity_right = min((x for x in xs if x > quantity.x), default=right)
    ends = [
        rule.end
        for rule in boundaries
        if min(abs(rule.coordinate - quantity_left), abs(rule.coordinate - quantity_right)) <= 1
        and rule.end > header_end + 3
    ]
    if not ends:
        return []
    bottom = min(ends)
    ys = sorted(
        {
            round(rule.coordinate, 1)
            for rule in spanning
            if header_end - 1 <= rule.coordinate <= bottom + 2
            and abs(rule.start - left) <= 3
            and abs(rule.end - right) <= 3
        }
    )
    ys = [y for i, y in enumerate(ys) if i == 0 or y - ys[i - 1] > 2]
    if len(xs) < 4 or len(ys) < 2:
        return []
    table = [word for word in words if left < word.x < right and top < word.y <= ys[-1]]
    headers = [word for word in table if word.y < header_end]
    columns = {}
    ranges = list(pairwise(xs))
    for index, (x0, x1) in enumerate(ranges):
        label = _header(_cell_text([word for word in headers if x0 < word.x < x1]))
        if x0 < names.x < x1:
            columns["name"] = index
        if x0 < quantity.x < x1:
            columns["quantity"] = index
        if label in _MARK_HEADERS:
            columns["mark"] = index
        if label in _DESIGNATION_HEADERS:
            columns["designation"] = index
        if label in _UNIT_HEADERS:
            columns["unit"] = index
        if label.startswith("приме"):
            columns["remark"] = index

    if columns.get("name", -1) < 0 or columns.get("quantity", -1) <= columns["name"]:
        return []
    scope = _scope(words, left, top, right)
    rows = []
    for y0, y1 in pairwise(ys):
        words_in_row = [word for word in table if y0 <= word.y < y1]
        cells = [[word for word in words_in_row if x0 <= word.x < x1] for x0, x1 in ranges]
        row = _row(cells, columns, scope)
        if row:
            rows.append(row)
    return rows


def extract_table_rows(page: Page, words: list[Word] | None = None) -> list[TableRow]:
    """читать количество только внутри ячейки с заголовком количества."""
    if page.rotation:
        return []
    if words is None:
        words = [
            Word(str(word[4]), tuple(word[:4]))
            for word in page.get_text("words")
            if word[4].strip()
        ]
    names = [word for word in words if _header(word.text) in _NAME_HEADERS]
    quantities = [word for word in words if _header(word.text) in _QUANTITY_HEADERS]
    if not names or not quantities:
        return []
    horizontal, vertical = _rules(page)
    rows: list[TableRow] = []
    for quantity in quantities:
        name = max(
            (word for word in names if word.x < quantity.x and abs(word.y - quantity.y) <= 10),
            key=lambda word: word.x,
            default=None,
        )
        if name:
            rows.extend(_table_rows(words, name, quantity, horizontal, vertical))
    return list(dict.fromkeys(rows))
