"""PDF generation (payslips and reports) with fpdf2. Uses a Unicode TTF font (DejaVu) so names such as
'Şahin Güneş' render correctly; falls back to the built-in Helvetica (Latin-1 only) if the font is missing."""
import os
from datetime import datetime
from decimal import Decimal

from fpdf import FPDF

from .config import settings


def money(v) -> str:
    if v is None:
        return ""
    return f"{Decimal(v):,.2f}"


class Doc(FPDF):
    def __init__(self, title: str, subtitle: str = "", landscape: bool = False):
        super().__init__(orientation="L" if landscape else "P", unit="mm", format="A4")
        self.title_text, self.subtitle = title, subtitle
        regular = os.path.join(settings.pdf_font_dir, "DejaVuSans.ttf")
        bold = os.path.join(settings.pdf_font_dir, "DejaVuSans-Bold.ttf")
        if os.path.exists(regular) and os.path.exists(bold):
            self.add_font("Body", "", regular)
            self.add_font("Body", "B", bold)
            self.font_name, self.unicode = "Body", True
        else:  # pragma: no cover - depends on the host
            self.font_name, self.unicode = "Helvetica", False
        self.set_auto_page_break(True, margin=18)
        self.set_title(title)
        self.set_creator(settings.university_name)
        self.add_page()

    def txt(self, s) -> str:
        s = "" if s is None else str(s)
        return s if self.unicode else s.encode("latin-1", "replace").decode("latin-1")

    def header(self):
        self.set_font(self.font_name, "B", 13)
        self.cell(0, 7, self.txt(settings.university_name), new_x="LMARGIN", new_y="NEXT")
        self.set_font(self.font_name, "", 10)
        self.set_text_color(90, 90, 90)
        self.cell(0, 5, self.txt(self.title_text + (f"  ·  {self.subtitle}" if self.subtitle else "")),
                  new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.set_draw_color(31, 95, 191)
        self.set_line_width(0.6)
        self.line(self.l_margin, self.get_y() + 2, self.w - self.r_margin, self.get_y() + 2)
        self.ln(6)

    def footer(self):
        self.set_y(-13)
        self.set_font(self.font_name, "", 7)
        self.set_text_color(120, 120, 120)
        self.cell(0, 5, self.txt(f"Generated {datetime.utcnow():%Y-%m-%d %H:%M} UTC · Confidential · page {self.page_no()}/{{nb}}"),
                  align="C")

    def kv(self, rows, col=45):
        for k, v in rows:
            self.set_font(self.font_name, "B", 9)
            self.cell(col, 5.5, self.txt(k))
            self.set_font(self.font_name, "", 9)
            self.cell(0, 5.5, self.txt(v), new_x="LMARGIN", new_y="NEXT")
        self.ln(2)

    def section(self, title):
        self.ln(1)
        self.set_font(self.font_name, "B", 10.5)
        self.cell(0, 7, self.txt(title), new_x="LMARGIN", new_y="NEXT")

    def table(self, headers, rows, widths=None, numeric=(), total_row=None):
        """numeric = indexes of right-aligned columns."""
        avail = self.w - self.l_margin - self.r_margin
        widths = widths or [avail / len(headers)] * len(headers)
        self.set_font(self.font_name, "B", 8.5)
        self.set_fill_color(235, 240, 248)
        for i, h in enumerate(headers):
            self.cell(widths[i], 6.5, self.txt(h), border="B", fill=True, align="R" if i in numeric else "L")
        self.ln()
        self.set_font(self.font_name, "", 8.5)
        for r in rows + ([total_row] if total_row else []):
            if r is total_row:
                self.set_font(self.font_name, "B", 8.5)
            for i, v in enumerate(r):
                self.cell(widths[i], 6, self.txt(v), border="B" if r is not total_row else "T",
                          align="R" if i in numeric else "L")
            self.ln()
        self.ln(2)

    def bytes(self) -> bytes:
        self.alias_nb_pages()
        return bytes(self.output())


def payslip_pdf(p: dict) -> bytes:
    """p = the payslip dict built by routers/payslips.build_payslip."""
    d = Doc("Payslip", f"Period {p['period_label']}")
    if p["run_status"] not in ("APPROVED", "PROCESSED"):
        d.set_text_color(200, 30, 30)
        d.set_font(d.font_name, "B", 11)
        d.cell(0, 7, d.txt(f"DRAFT - run status {p['run_status']} - not a final payslip"), new_x="LMARGIN", new_y="NEXT")
        d.set_text_color(0, 0, 0)
    e = p["employee"]
    d.kv([("Employee", f"{e['employee_number']}  {e['first_name']} {e['last_name']}"),
          ("Department", e["department"] or ""), ("Category", e["category"]),
          ("Position", e["position"] or "-"), ("Bank account", e["bank_account_masked"] or "-"),
          ("Pay period", f"{p['start_date']} to {p['end_date']}"),
          ("Payment", p["payment_status"] + (f" · ref {p['payment_reference']}" if p.get("payment_reference") else "")),
          ("Payslip no.", p["payslip_number"])])
    cur = p["currency"]
    earn = [["Basic salary", "", money(p["basic"])]]
    for it in p["items"]:
        if it["kind"] != "DEDUCTION":
            detail = f"{it['hours']} h × {money(it['hourly_rate'])}" if it["kind"] == "OVERTIME" else it["kind"].title()
            earn.append([it["name"], detail, money(it["amount"])])
    d.section("Earnings")
    d.table(["Item", "Detail", f"Amount ({cur})"], earn, widths=[80, 60, 46], numeric=(2,),
            total_row=["Gross pay", "", money(p["gross"])])
    ded = [[it["name"], "", money(it["amount"])] for it in p["items"] if it["kind"] == "DEDUCTION"]
    d.section("Deductions")
    d.table(["Item", "", f"Amount ({cur})"], ded or [["(none)", "", money(0)]], widths=[80, 60, 46], numeric=(2,),
            total_row=["Total deductions", "", money(p["deductions"])])
    d.set_font(d.font_name, "B", 12)
    d.set_fill_color(31, 95, 191)
    d.set_text_color(255, 255, 255)
    d.cell(140, 10, d.txt("  NET PAY"), fill=True)
    d.cell(46, 10, d.txt(f"{money(p['net'])} {cur}  "), fill=True, align="R", new_x="LMARGIN", new_y="NEXT")
    d.set_text_color(0, 0, 0)
    d.ln(4)
    d.set_font(d.font_name, "", 7.5)
    d.multi_cell(0, 4, d.txt("Net pay = gross pay (basic + allowances + bonuses + overtime) - deductions. "
                             "No tax or statutory deduction is calculated automatically; any such amount appears "
                             "above as a deduction line. Generated from the encrypted payroll record; this "
                             "document is confidential."))
    return d.bytes()
