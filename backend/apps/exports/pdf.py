"""A report as a PDF: the title and period, the totals, a bar chart and the table of rows.

Drawn with fpdf2 and the DejaVu Sans font kept in ``fonts/`` (it has ₦, ₵ and accents, which
the PDF built-in fonts don't), in the colours of spec section 14.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fpdf import FPDF
from fpdf.fonts import FontFace

FONTS = Path(__file__).resolve().parent / "fonts"

NAVY = (29, 58, 107)  # Primary
SOFT = (233, 238, 246)  # Primary soft
GOLD = (184, 145, 58)
INK = (15, 27, 45)
SECONDARY = (82, 96, 119)
MUTED = (102, 113, 134)
STRIPE = (247, 248, 251)

MAX_BARS = 15
NUMERIC = {"money", "count", "integer", "decimal"}


def _number(value: Any) -> float | None:
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return None


def nice_date(value: str | None) -> str:
    if not value:
        return ""
    d = date.fromisoformat(value)
    return f"{d.day} {d.strftime('%b %Y')}"


def period_line(period: dict[str, Any] | None) -> str:
    if not period or not period.get("start"):
        return "All time"
    return f"{nice_date(period['start'])} to {nice_date(period['end'])}"


class _Page(FPDF):
    footer_text = ""

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("DejaVu", size=8)
        self.set_text_color(*MUTED)
        self.cell(0, 6, self.footer_text, align="L")
        self.set_x(self.l_margin)
        self.cell(0, 6, f"Page {self.page_no()} of {{nb}}", align="R")


def report_pdf(
    *,
    workspace_name: str,
    title: str,
    description: str,
    period: dict[str, Any] | None,
    made_on: date,
    columns: list[dict[str, Any]],
    rows: list[list[str]],
    raw_rows: list[dict[str, Any]],
    totals: list[tuple[str, str]],
    chart: str,
    truncated: bool,
) -> bytes:
    """``rows`` are the cells as shown; ``raw_rows`` the result rows, for the chart's sizes."""
    wide = len(columns) > 5
    pdf = _Page(orientation="L" if wide else "P", unit="mm", format="A4")
    pdf.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
    pdf.set_title(title)
    pdf.set_creator("Syntropy")
    pdf.footer_text = f"{workspace_name} · made with Syntropy on {nice_date(made_on.isoformat())}"
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(14, 14, 14)
    pdf.add_page()
    width = pdf.epw

    pdf.set_font("DejaVu", size=9)
    pdf.set_text_color(*SECONDARY)
    pdf.cell(width, 5, workspace_name, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", "B", 18)
    pdf.set_text_color(*INK)
    pdf.multi_cell(width, 9, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", size=10)
    pdf.set_text_color(*SECONDARY)
    pdf.cell(width, 6, period_line(period), new_x="LMARGIN", new_y="NEXT")
    if description:
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(width, 5, description, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_draw_color(*GOLD)
    pdf.set_line_width(0.6)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + 30, pdf.get_y())
    pdf.ln(5)

    if totals:
        _totals(pdf, totals)
    if not rows:
        pdf.set_font("DejaVu", size=10)
        pdf.set_text_color(*SECONDARY)
        pdf.cell(width, 8, "No records in this period.", new_x="LMARGIN", new_y="NEXT")
        return bytes(pdf.output())
    if chart not in ("table", "number", "pivot"):
        _bars(pdf, columns, rows, raw_rows)
    _table(pdf, columns, rows)
    if truncated:
        pdf.ln(2)
        pdf.set_font("DejaVu", size=8)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(
            width,
            5,
            f"Only the first {len(rows):,} rows are shown. "
            "Choose a shorter period to see the rest.",
        )
    return bytes(pdf.output())


def _totals(pdf: FPDF, totals: list[tuple[str, str]]) -> None:
    per_row = min(len(totals), 3)
    gap = 4
    box = (pdf.epw - gap * (per_row - 1)) / per_row
    for start in range(0, len(totals), per_row):
        y = pdf.get_y()
        for i, (label, value) in enumerate(totals[start : start + per_row]):
            x = pdf.l_margin + i * (box + gap)
            pdf.set_fill_color(*SOFT)
            pdf.rect(x, y, box, 18, style="F")
            pdf.set_xy(x + 3, y + 2.5)
            pdf.set_font("DejaVu", size=8)
            pdf.set_text_color(*SECONDARY)
            pdf.cell(box - 6, 4, _fit(pdf, label, box - 6))
            pdf.set_xy(x + 3, y + 8)
            pdf.set_font("DejaVu", "B", 13)
            pdf.set_text_color(*INK)
            pdf.cell(box - 6, 7, _fit(pdf, value, box - 6))
        pdf.set_xy(pdf.l_margin, y + 18 + gap)
    pdf.ln(2)


def _fit(pdf: FPDF, text: str, width: float) -> str:
    if pdf.get_string_width(text) <= width:
        return text
    while text and pdf.get_string_width(text + "…") > width:
        text = text[:-1]
    return text + "…"


def _bars(
    pdf: FPDF, columns: list[dict[str, Any]], rows: list[list[str]], raw: list[dict[str, Any]]
) -> None:
    """Horizontal bars of the first number column against the first label column."""
    label_at = next((i for i, c in enumerate(columns) if c.get("role") == "dimension"), None)
    value_at = next(
        (
            i
            for i, c in enumerate(columns)
            if i != label_at and c.get("type") in NUMERIC and c.get("role") != "dimension"
        ),
        None,
    )
    if label_at is None or value_at is None or len(rows) < 2:
        return
    key = columns[value_at]["key"]
    points = [
        (rows[i][label_at] or "(none)", rows[i][value_at], _number(raw[i].get(key)))
        for i in range(min(len(rows), MAX_BARS))
    ]
    points = [p for p in points if p[2] is not None]
    biggest = max((abs(p[2]) for p in points), default=0)
    if not points or biggest == 0:
        return
    height = 6
    if pdf.get_y() + height * len(points) + 12 > pdf.h - pdf.b_margin:
        pdf.add_page()
    pdf.set_font("DejaVu", "B", 9)
    pdf.set_text_color(*INK)
    pdf.cell(pdf.epw, 6, columns[value_at]["label"], new_x="LMARGIN", new_y="NEXT")
    label_w = pdf.epw * 0.28
    value_w = 30
    bar_w = pdf.epw - label_w - value_w - 4
    pdf.set_font("DejaVu", size=8)
    for name, shown, number in points:
        y = pdf.get_y()
        pdf.set_text_color(*SECONDARY)
        pdf.set_x(pdf.l_margin)
        pdf.cell(label_w, height, _fit(pdf, name, label_w - 2))
        length = max(bar_w * abs(number) / biggest, 0.4)
        pdf.set_fill_color(*NAVY)
        pdf.rect(pdf.l_margin + label_w, y + 1.2, length, height - 2.4, style="F")
        pdf.set_xy(pdf.l_margin + label_w + length + 1.5, y)
        pdf.set_text_color(*INK)
        pdf.cell(value_w, height, shown)
        pdf.set_xy(pdf.l_margin, y + height)
    if len(rows) > MAX_BARS:
        pdf.set_text_color(*MUTED)
        pdf.cell(pdf.epw, 5, f"The first {MAX_BARS} of {len(rows):,} rows are drawn.")
        pdf.ln(5)
    pdf.ln(4)


def _table(pdf: FPDF, columns: list[dict[str, Any]], rows: list[list[str]]) -> None:
    aligns = tuple("RIGHT" if c.get("type") in NUMERIC else "LEFT" for c in columns)
    pdf.set_font("DejaVu", size=8)
    pdf.set_text_color(*INK)
    pdf.set_draw_color(*SOFT)
    pdf.set_fill_color(*STRIPE)  # the bars leave navy behind
    pdf.set_line_width(0.2)
    heading = FontFace(emphasis="BOLD", color=INK, fill_color=SOFT)
    with pdf.table(
        text_align=aligns,
        headings_style=heading,
        cell_fill_color=STRIPE,
        cell_fill_mode="ROWS",
        line_height=5.5,
        padding=1.2,
        borders_layout="HORIZONTAL_LINES",
        repeat_headings=1,
    ) as table:
        head = table.row()
        for c in columns:
            head.cell(c["label"])
        for values in rows:
            row = table.row()
            for value in values:
                row.cell(value)
