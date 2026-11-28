"""Turn a report (title + columns + rows) into an Excel workbook or a PDF table."""
import io
from decimal import Decimal

from fastapi import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .pdf import Doc, money


def _num(v):
    try:
        return Decimal(str(v)) if v not in (None, "") else None
    except Exception:
        return None


def xlsx(title, columns, rows, totals=None) -> bytes:
    """columns = [(key, label, kind)] with kind 'text' | 'money' | 'int'."""
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31].replace("/", "-")
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append([c[1] for c in columns])
    for i in range(1, len(columns) + 1):
        cell = ws.cell(row=3, column=i)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="E3EBF8")
    for r in rows + ([totals] if totals else []):
        values = []
        for key, _label, kind in columns:
            v = r.get(key)
            values.append(float(_num(v)) if kind == "money" and _num(v) is not None else v)
        ws.append(values)
        if r is totals:
            for i in range(1, len(columns) + 1):
                ws.cell(row=ws.max_row, column=i).font = Font(bold=True)
    for i, (_k, label, kind) in enumerate(columns, start=1):
        letter = get_column_letter(i)
        ws.column_dimensions[letter].width = max(12, len(label) + 4)
        if kind == "money":
            for row in ws.iter_rows(min_row=4, min_col=i, max_col=i):
                row[0].number_format = "#,##0.00"
                row[0].alignment = Alignment(horizontal="right")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def pdf(title, subtitle, columns, rows, totals=None) -> bytes:
    landscape = len(columns) > 6
    d = Doc(title, subtitle, landscape=landscape)
    numeric = tuple(i for i, c in enumerate(columns) if c[2] in ("money", "int"))
    fmt = lambda r: [money(r.get(k)) if kind == "money" else ("" if r.get(k) is None else str(r.get(k)))
                     for k, _l, kind in columns]
    avail = d.w - d.l_margin - d.r_margin
    first = min(60, avail * 0.28)
    widths = [first] + [(avail - first) / (len(columns) - 1)] * (len(columns) - 1)
    d.table([c[1] for c in columns], [fmt(r) for r in rows] or [["(no data)"] + [""] * (len(columns) - 1)],
            widths=widths, numeric=numeric, total_row=fmt(totals) if totals else None)
    return d.bytes()


def respond(fmt, filename, title, subtitle, columns, rows, totals=None):
    if fmt == "xlsx":
        return Response(xlsx(title, columns, rows, totals),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'})
    return Response(pdf(title, subtitle, columns, rows, totals), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'})
