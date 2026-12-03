from collections.abc import Iterable
from io import BytesIO
from textwrap import wrap

from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

PositionDetails = dict[str, object] | None


def build_xlsx(
    discrepancies: Iterable[object],
    locations: dict[str | None, tuple[str, str]],
    position_details: dict[str, tuple[PositionDetails, PositionDetails]] | None = None,
) -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Расхождения"
    headers = [
        "Тип", "Критичность", "Статус", "Поле", "Ожидалось", "Фактически",
        "ПД марка", "ПД позиция", "РД марка", "РД позиция", "Лист", "Зона", "Комментарий",
    ]
    worksheet.append(headers)
    for cell in worksheet[1]:
        cell.font = Font(bold=True)
    for item in discrepancies:
        source_sheet, zone = locations.get(getattr(item, "sheet_id", None), ("не определено", "не определено"))
        left, right = (position_details or {}).get(getattr(item, "id", ""), (None, None))
        worksheet.append(
            [
                item.type,
                item.criticality,
                item.status,
                item.field,
                item.expected,
                item.actual,
                _summary_value(left, "mark"),
                _summary_value(left, "name"),
                _summary_value(right, "mark"),
                _summary_value(right, "name"),
                source_sheet,
                zone,
                item.comment,
            ]
        )
    widths = [18, 16, 14, 16, 16, 16, 14, 34, 14, 34, 24, 44, 32]
    for index, width in enumerate(widths, start=1):
        worksheet.column_dimensions[worksheet.cell(row=1, column=index).column_letter].width = width
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_pdf(
    discrepancies: Iterable[object],
    locations: dict[str | None, tuple[str, str]],
    position_details: dict[str, tuple[PositionDetails, PositionDetails]] | None = None,
) -> bytes:
    output = BytesIO()
    canvas = Canvas(output, pagesize=A4)
    canvas.setTitle("Черновой протокол СверкаДок")
    _register_cyrillic_font()
    font = "DejaVuSans" if "DejaVuSans" in pdfmetrics.getRegisteredFontNames() else "Helvetica"
    canvas.setFont(font, 12)
    canvas.drawString(48, 800, "Черновой протокол расхождений")
    y = 775
    canvas.setFont(font, 9)
    for index, item in enumerate(discrepancies, start=1):
        source_sheet, zone = locations.get(getattr(item, "sheet_id", None), ("не определено", "не определено"))
        left, right = (position_details or {}).get(getattr(item, "id", ""), (None, None))
        line = (
            f"{index}. {item.type}; {item.criticality}; {item.field or 'без поля'}; "
            f"ПД: {_summary_label(left)}; РД: {_summary_label(right)}; {source_sheet}; {zone}"
        )
        for wrapped_line in wrap(line, width=112, break_long_words=False, break_on_hyphens=False) or [""]:
            if y < 64:
                canvas.showPage()
                canvas.setFont(font, 9)
                y = 800
            canvas.drawString(48, y, wrapped_line)
            y -= 13
        if y < 48:
            canvas.showPage()
            canvas.setFont(font, 9)
            y = 800
    canvas.save()
    return output.getvalue()


def _summary_value(summary: PositionDetails, key: str) -> object:
    return summary.get(key) if summary else None


def _summary_label(summary: PositionDetails) -> str:
    if not summary:
        return "нет позиции"
    mark = str(summary.get("mark") or "без марки")
    name = str(summary.get("name") or "без наименования")
    return f"{mark} · {name}"


def _register_cyrillic_font() -> None:
    if "DejaVuSans" in pdfmetrics.getRegisteredFontNames():
        return
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/Library/Fonts/Arial Unicode.ttf"):
        try:
            pdfmetrics.registerFont(TTFont("DejaVuSans", path))
            return
        except OSError:
            continue
