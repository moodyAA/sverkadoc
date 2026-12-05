from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    CondPageBreak,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

PositionDetails = dict[str, object] | None


@dataclass(frozen=True)
class SourceFile:
    kind: str
    name: str
    page_count: int
    position_count: int


@dataclass(frozen=True)
class PositionSource:
    file_name: str
    page_number: int


@dataclass(frozen=True)
class ProtocolContext:
    project_name: str
    run_id: str | None
    run_at: datetime | None
    generated_at: datetime
    source_files: tuple[SourceFile, ...]


_TYPE = {
    "parameter_mismatch": "Различие параметров",
    "missing": "Есть только в ПД",
    "extra": "Есть только в РД",
    "ambiguous_match": "Неоднозначная пара",
}
_FIELD = {
    "name": "наименование", "mark": "марка", "material": "материал",
    "size": "размер", "quantity": "количество", "unit": "единица измерения",
}
_STATUS = {"pending": "На проверке", "confirmed": "Подтверждено", "rejected": "Отклонено"}
_IMPORTANCE = {"critical": "Высокая", "non_critical": "Обычная", "warning": "Средняя", "info": "Низкая"}
_MOSCOW = timezone(timedelta(hours=3))


def build_xlsx(
    discrepancies: Iterable[object],
    locations: dict[str | None, tuple[str, str]],
    position_details: dict[str, tuple[PositionDetails, PositionDetails]] | None = None,
    context: ProtocolContext | None = None,
    position_sources: dict[str, tuple[PositionSource | None, PositionSource | None]] | None = None,
) -> bytes:
    items = list(discrepancies)
    context = context or _empty_context()
    details = position_details or {}
    sources = position_sources or {}
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Сводка"
    register = workbook.create_sheet("Расхождения")
    source_sheet = workbook.create_sheet("Источники")

    summary.sheet_view.showGridLines = False
    summary.merge_cells("A1:F1")
    _cell(summary, 1, 1, "ЧЕРНОВОЙ ПРОТОКОЛ АВТОМАТИЗИРОВАННОЙ СВЕРКИ", bold=True, size=15, color="FFFFFF", fill="173947")
    summary.row_dimensions[1].height = 38
    summary.merge_cells("A2:F2")
    _cell(summary, 2, 1, "ПД / КР → РД / КЖ", bold=True, size=12, fill="EAF1F3")
    for row, (label, value) in enumerate((
        ("Объект / проект", context.project_name),
        ("Номер запуска", context.run_id or "не указан"),
        ("Дата сверки", _date(context.run_at) if context.run_at else "не указана"),
        ("Дата формирования", _date(context.generated_at)),
    ), start=4):
        _cell(summary, row, 1, label, bold=True, color="526D76")
        summary.merge_cells(start_row=row, start_column=2, end_row=row, end_column=6)
        _cell(summary, row, 2, value, wrap=True)
        summary.row_dimensions[row].height = 27
    counts = Counter(getattr(item, "status", "pending") for item in items)
    for col, (label, value) in enumerate((
        ("Всего результатов", len(items)), ("На проверке", counts["pending"]),
        ("Подтверждено", counts["confirmed"]), ("Отклонено", counts["rejected"]),
    ), start=1):
        _cell(summary, 9, col, label, bold=True, color="FFFFFF", fill="155B76", wrap=True)
        _cell(summary, 10, col, value, bold=True, size=16, fill="EAF1F3")
    summary.row_dimensions[9].height = 30
    summary.row_dimensions[10].height = 35
    summary.merge_cells("A13:F15")
    _cell(summary, 13, 1, "Ограничение: вывод основан на автоматически извлечённых позициях векторных PDF. Полнота извлечения и соответствие нормативам этим протоколом не подтверждаются. Решение принимает инспектор.", wrap=True, fill="FFF5E8", color="754C24")
    summary.merge_cells("A18:F18")
    _cell(summary, 18, 1, "Инспектор: ____________________     Дата: ______________     Подпись: ____________________", color="526D76")
    for col in range(1, 7):
        summary.column_dimensions[get_column_letter(col)].width = 23
    summary.freeze_panes = "A4"
    _print_settings(summary, "A1:F18", landscape=False)

    register.sheet_view.showGridLines = False
    register.merge_cells("A1:K1")
    _cell(register, 1, 1, "РЕЕСТР РЕЗУЛЬТАТОВ СВЕРКИ", bold=True, size=14, color="FFFFFF", fill="173947")
    register.row_dimensions[1].height = 34
    register.merge_cells("A2:K2")
    _cell(register, 2, 1, "Источники ПД и РД указаны отдельно. Неподтверждённое отличие остаётся на проверке инспектора.", wrap=True, color="526D76")
    register.row_dimensions[2].height = 30
    headers = ["№", "Тип", "Критичность", "Позиция", "Источник ПД", "Данные ПД", "Источник РД", "Данные РД", "Выявлено", "Решение", "Комментарий инспектора"]
    for col, label in enumerate(headers, start=1):
        _cell(register, 4, col, label, bold=True, color="FFFFFF", fill="155B76", wrap=True)
    register.row_dimensions[4].height = 32
    for col, width in enumerate((6, 24, 14, 36, 34, 28, 34, 28, 42, 18, 45), start=1):
        register.column_dimensions[get_column_letter(col)].width = width
    for index, item in enumerate(items, start=1):
        left, right = details.get(item.id, (None, None))
        left_source, right_source = sources.get(item.id, (None, None))
        values = (
            index, _TYPE.get(item.type, item.type), _IMPORTANCE.get(item.criticality, item.criticality),
            _position_label(left or right), _source_label(left_source), _side_value(item, left, "left"),
            _source_label(right_source), _side_value(item, right, "right"),
            _description(item, left, right), _STATUS.get(item.status, item.status), item.comment or "",
        )
        row = index + 4
        for col, value in enumerate(values, start=1):
            _cell(register, row, col, value, wrap=True, fill="FFFFFF" if index % 2 else "F4F8F9")
        register.cell(row, 10).fill = PatternFill("solid", fgColor={"pending": "FFF1D6", "confirmed": "E3F3EB", "rejected": "F7E7E5"}.get(item.status, "FFFFFF"))
        register.row_dimensions[row].height = min(115, 48 + len(str(item.comment or "")) // 50 * 12)
    if not items:
        register.merge_cells("A5:K5")
        _cell(register, 5, 1, "Нет расхождений в выбранном запуске.", wrap=True)
    register.auto_filter.ref = f"A4:K{max(5, register.max_row)}"
    register.freeze_panes = "E5"
    register.print_title_rows = "4:4"
    _print_settings(register, f"A1:K{max(5, register.max_row)}", landscape=True, a3=True)

    source_sheet.sheet_view.showGridLines = False
    source_sheet.merge_cells("A1:D1")
    _cell(source_sheet, 1, 1, "ИСХОДНЫЕ ДОКУМЕНТЫ", bold=True, size=14, color="FFFFFF", fill="173947")
    source_sheet.row_dimensions[1].height = 34
    for col, label in enumerate(("Комплект", "Имя PDF", "Страниц", "Позиций в извлечении"), start=1):
        _cell(source_sheet, 3, col, label, bold=True, color="FFFFFF", fill="155B76")
    for row, source in enumerate(context.source_files, start=4):
        for col, value in enumerate((source.kind, source.name, source.page_count, source.position_count), start=1):
            _cell(source_sheet, row, col, value, wrap=True, fill="FFFFFF" if row % 2 else "F4F8F9")
        source_sheet.row_dimensions[row].height = 30
    for col, width in enumerate((21, 75, 16, 29), start=1):
        source_sheet.column_dimensions[get_column_letter(col)].width = width
    source_sheet.auto_filter.ref = f"A3:D{max(4, source_sheet.max_row)}"
    source_sheet.freeze_panes = "B4"
    source_sheet.print_title_rows = "3:3"
    _print_settings(source_sheet, f"A1:D{max(4, source_sheet.max_row)}", landscape=True)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_pdf(
    discrepancies: Iterable[object],
    locations: dict[str | None, tuple[str, str]],
    position_details: dict[str, tuple[PositionDetails, PositionDetails]] | None = None,
    context: ProtocolContext | None = None,
    position_sources: dict[str, tuple[PositionSource | None, PositionSource | None]] | None = None,
) -> bytes:
    items = list(discrepancies)
    context = context or _empty_context()
    details = position_details or {}
    sources = position_sources or {}
    regular, bold = _fonts()
    styles = _styles(regular, bold)
    output = BytesIO()
    width = A4[0] - 34 * mm
    document = SimpleDocTemplate(
        output, pagesize=A4, leftMargin=17 * mm, rightMargin=17 * mm,
        topMargin=23 * mm, bottomMargin=19 * mm,
        title="Черновой протокол автоматизированной сверки", author="СверкаДок",
    )
    story = [
        Paragraph("ЧЕРНОВИК", styles["eyebrow"]),
        Paragraph("Протокол автоматизированной сверки<br/>ПД / КР и РД / КЖ", styles["title"]),
        Spacer(1, 5 * mm),
    ]
    meta = [
        ("Объект / проект", context.project_name),
        ("Номер запуска", context.run_id or "не указан"),
        ("Дата сверки", _date(context.run_at) if context.run_at else "не указана"),
        ("Дата формирования", _date(context.generated_at)),
    ]
    story.append(_table(
        [[Paragraph(escape(label), styles["small"]), Paragraph(escape(value), styles["body"])] for label, value in meta],
        [35 * mm, width - 35 * mm], header=False,
    ))
    story += [Spacer(1, 6 * mm), Paragraph("1. Сводка", styles["section"])]
    counts = Counter(getattr(item, "status", "pending") for item in items)
    story.append(_table([
        [Paragraph(label, styles["small"]) for label in ("Всего", "На проверке", "Подтверждено", "Отклонено")],
        [Paragraph(str(number), styles["cardtitle"]) for number in (len(items), counts["pending"], counts["confirmed"], counts["rejected"])],
    ], [width / 4] * 4, header=False))
    story += [
        Spacer(1, 4 * mm),
        Paragraph("Вывод основан на извлечённых позициях векторных PDF. Полнота извлечения и соответствие нормативам этим протоколом не подтверждаются. Окончательное решение принимает инспектор.", styles["notice"]),
        Spacer(1, 6 * mm), Paragraph("2. Исходные документы", styles["section"]),
    ]
    source_rows = [[Paragraph(value, styles["tablehead"]) for value in ("Комплект", "Исходный PDF", "Стр.", "Поз.")]]
    source_rows.extend([
        Paragraph(escape(source.kind), styles["small"]),
        Paragraph(escape(source.name), styles["small"]),
        Paragraph(str(source.page_count), styles["small"]),
        Paragraph(str(source.position_count), styles["small"]),
    ] for source in context.source_files)
    if len(source_rows) == 1:
        source_rows.append([Paragraph("-", styles["small"]), Paragraph("Нет сохранённых файлов", styles["small"]), "", ""])
    story.append(_table(source_rows, [31 * mm, width - 57 * mm, 13 * mm, 13 * mm], header=True))
    story += [Spacer(1, 6 * mm), Paragraph("3. Краткий реестр результатов", styles["section"])]
    if items:
        rows = [[Paragraph(value, styles["tablehead"]) for value in ("№", "Позиция", "Выявлено", "Решение")]]
        for index, item in enumerate(items, start=1):
            left, right = details.get(item.id, (None, None))
            rows.append([
                Paragraph(str(index), styles["small"]),
                Paragraph(escape(_position_label(left or right)), styles["small"]),
                Paragraph(escape(_description(item, left, right)), styles["small"]),
                Paragraph(escape(_STATUS.get(item.status, item.status)), styles["small"]),
            ])
        story.append(_table(rows, [9 * mm, 51 * mm, width - 88 * mm, 28 * mm], header=True))
    else:
        story.append(Paragraph("Нет расхождений в выбранном запуске.", styles["body"]))
    story += [Spacer(1, 6 * mm), CondPageBreak(50 * mm), Paragraph("4. Подробные записи", styles["section"])]
    if not items:
        story.append(Paragraph("Нет расхождений для рассмотрения.", styles["body"]))
    last_type = None
    for index, item in enumerate(items, start=1):
        left, right = details.get(item.id, (None, None))
        left_source, right_source = sources.get(item.id, (None, None))
        if item.type != last_type:
            story.extend([CondPageBreak(55 * mm), Paragraph(escape(_TYPE.get(item.type, item.type)), styles["section"])])
            last_type = item.type
        source_table = _table([[
            Paragraph(_side_html("ПД / КР", left, left_source), styles["small"]),
            Paragraph(_side_html("РД / КЖ", right, right_source), styles["small"]),
        ]], [width / 2, width / 2], header=False)
        story.extend([
            CondPageBreak(48 * mm),
            KeepTogether([
                Paragraph(escape(f"№ {index}. {_TYPE.get(item.type, item.type)}  |  {_STATUS.get(item.status, item.status)}"), styles["cardtitle"]),
                source_table,
            ]),
            Spacer(1, 2 * mm),
            Paragraph(f"<b>Выявлено:</b> {escape(_description(item, left, right))}", styles["body"]),
            Paragraph(f"<b>Критичность:</b> {escape(_IMPORTANCE.get(item.criticality, item.criticality))}", styles["body"]),
            Paragraph(f"<b>Решение инспектора:</b> {escape(_STATUS.get(item.status, item.status))}", styles["body"]),
            Paragraph("Комментарий инспектора:", styles["small"]),
            Paragraph(escape(item.comment or "не указан"), styles["body"]),
            Spacer(1, 4 * mm),
        ])
    story += [
        Spacer(1, 6 * mm),
        Paragraph("Проверил инспектор: ____________________    Дата: ______________", styles["body"]),
        Spacer(1, 2 * mm), Paragraph("Подпись: ____________________", styles["body"]),
    ]

    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#CCD9DE"))
        canvas.line(17 * mm, A4[1] - 15 * mm, A4[0] - 17 * mm, A4[1] - 15 * mm)
        canvas.line(17 * mm, 13 * mm, A4[0] - 17 * mm, 13 * mm)
        canvas.setFont(regular, 8)
        canvas.setFillColor(colors.HexColor("#526D76"))
        canvas.drawString(17 * mm, A4[1] - 12 * mm, "СверкаДок  |  Черновой протокол")
        canvas.drawString(17 * mm, 9 * mm, _short(context.project_name, 60))
        canvas.drawRightString(A4[0] - 17 * mm, 9 * mm, f"Стр. {doc.page}")
        canvas.restoreState()

    document.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()


def _table(rows, widths, *, header: bool):
    table = Table(rows, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#DCE6E8")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]
    if header:
        style.extend([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#155B76")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F8F9")]),
        ])
    else:
        style.append(("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.HexColor("#EDF4F6"), colors.HexColor("#F5F7F7")]))
    table.setStyle(TableStyle(style))
    return table


def _side_html(label: str, detail: PositionDetails, source: PositionSource | None) -> str:
    if not detail:
        return f"<b>{escape(label)}</b><br/>Позиция не найдена в извлечённых данных."
    lines = [f"<b>{escape(label)}</b>", escape(_source_label(source)), escape(_position_label(detail))]
    if attributes := _attributes(detail):
        lines.append(escape(attributes))
    return "<br/>".join(lines)


def _attributes(detail: PositionDetails) -> str:
    if not detail:
        return ""
    values = []
    for label, key in (("Материал", "material"), ("Размер", "size")):
        if detail.get(key):
            values.append(f"{label}: {detail[key]}")
    if detail.get("quantity") is not None:
        values.append(f"Количество: {_number(detail['quantity'])} {detail.get('unit') or ''}".strip())
    return "; ".join(values)


def _description(item, left: PositionDetails, right: PositionDetails) -> str:
    if item.type == "missing":
        return "Позиция есть в ПД и не найдена среди извлечённых позиций РД"
    if item.type == "extra":
        return "Позиция есть в РД и не найдена среди извлечённых позиций ПД"
    if item.type == "ambiguous_match":
        return "Несколько возможных пар; требуется выбор инспектора"
    field = _FIELD.get(item.field or "", item.field or "параметр")
    return f"{field.capitalize()}: {_field_value(item.expected, item.field, left)} → {_field_value(item.actual, item.field, right)}"


def _field_value(value, field: str | None, detail: PositionDetails) -> str:
    if value is None:
        return "не указано"
    if field == "quantity":
        unit = (detail or {}).get("unit") or ""
        return f"{_number(value)} {unit}".strip()
    return str(value)


def _side_value(item, detail: PositionDetails, side: str) -> str:
    if not detail:
        return "Нет позиции"
    if item.field:
        return _field_value(item.expected if side == "left" else item.actual, item.field, detail)
    return _attributes(detail) or _position_label(detail)


def _position_label(detail: PositionDetails) -> str:
    if not detail:
        return "Позиция не указана"
    return f"{detail.get('mark') or 'без марки'} · {detail.get('name') or 'без наименования'}"


def _source_label(source: PositionSource | None) -> str:
    return f"{source.file_name}, стр. PDF {source.page_number}" if source else "Источник не определён"


def _number(value: object) -> str:
    try:
        number = Decimal(str(value).replace(",", "."))
    except InvalidOperation:
        return str(value)
    if not number.is_finite():
        return str(value)
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _date(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(_MOSCOW).strftime("%d.%m.%Y %H:%M МСК")


def _short(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _empty_context() -> ProtocolContext:
    return ProtocolContext("Проект не указан", None, None, datetime.now(UTC), ())


def _cell(sheet, row: int, col: int, value, *, bold=False, size=10, color="173947", fill=None, wrap=False) -> None:
    cell = sheet.cell(row, col, value)
    if isinstance(value, str):
        cell.data_type = "s"
    cell.font = Font(name="Aptos", size=size, bold=bold, color=color)
    cell.alignment = Alignment(vertical="center", wrap_text=wrap)
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)


def _print_settings(sheet, area: str, *, landscape: bool, a3=False) -> None:
    sheet.page_setup.orientation = "landscape" if landscape else "portrait"
    if a3:
        sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_area = area


def _styles(regular: str, bold: str) -> dict[str, ParagraphStyle]:
    return {
        "eyebrow": ParagraphStyle("eyebrow", fontName=bold, fontSize=8, leading=11, textColor=colors.HexColor("#155B76"), spaceAfter=5),
        "title": ParagraphStyle("title", fontName=bold, fontSize=16, leading=21, textColor=colors.HexColor("#173947")),
        "section": ParagraphStyle("section", fontName=bold, fontSize=11, leading=15, textColor=colors.HexColor("#173947"), spaceAfter=7),
        "body": ParagraphStyle("body", fontName=regular, fontSize=8.5, leading=12.5, textColor=colors.HexColor("#203A45"), splitLongWords=1),
        "small": ParagraphStyle("small", fontName=regular, fontSize=7.6, leading=11, textColor=colors.HexColor("#365461"), splitLongWords=1),
        "tablehead": ParagraphStyle("tablehead", fontName=bold, fontSize=7.3, leading=10, textColor=colors.white),
        "notice": ParagraphStyle("notice", fontName=regular, fontSize=8, leading=12, textColor=colors.HexColor("#62443B"), backColor=colors.HexColor("#FFF5E8"), borderPadding=8),
        "cardtitle": ParagraphStyle("cardtitle", fontName=bold, fontSize=9.5, leading=13, textColor=colors.HexColor("#173947"), spaceBefore=8, spaceAfter=5),
    }


def _fonts() -> tuple[str, str]:
    if "DocRegular" in pdfmetrics.getRegisteredFontNames():
        return "DocRegular", "DocBold"
    candidates = (
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/Library/Fonts/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"),
    )
    for regular, bold in candidates:
        if Path(regular).is_file() and Path(bold).is_file():
            pdfmetrics.registerFont(TTFont("DocRegular", regular))
            pdfmetrics.registerFont(TTFont("DocBold", bold))
            pdfmetrics.registerFontFamily("DocRegular", normal="DocRegular", bold="DocBold")
            return "DocRegular", "DocBold"
    raise RuntimeError("Не найден шрифт с поддержкой кириллицы для PDF-протокола")
