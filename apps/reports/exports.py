"""Excel (OpenPyXL) and PDF (ReportLab) exports with tenant branding."""
import io

from django.http import HttpResponse
from django.utils import timezone
from django.utils.text import slugify


def _safe_cell(value):
    # Neutralise spreadsheet formula injection from user-entered text.
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def xlsx_response(title, headers, rows, tenant, subtitle=""):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook(write_only=False)
    ws = wb.active
    ws.title = title[:31]
    ws.append([tenant.name])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([title + (f" – {subtitle}" if subtitle else "")])
    ws.append([f"Generated {timezone.localtime():%Y-%m-%d %H:%M}"])
    ws.append([])
    ws.append(headers)
    fill = PatternFill("solid", fgColor=tenant.primary_color.lstrip("#"))
    for cell in ws[5]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
    for row in rows:
        ws.append([_safe_cell(v) for v in row])
    for idx, header in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(row=5, column=idx).column_letter].width = max(12, min(40, len(str(header)) + 6))
    buffer = io.BytesIO()
    wb.save(buffer)
    response = HttpResponse(buffer.getvalue(),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{slugify(title)}-{timezone.localdate()}.xlsx"'
    return response


def pdf_response(title, headers, rows, tenant, subtitle=""):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=14 * mm, title=title)
    styles = getSampleStyleSheet()
    primary = colors.HexColor(tenant.primary_color)
    story = []
    if tenant.logo:
        try:
            story.append(Image(tenant.logo.path, width=30 * mm, height=12 * mm, kind="proportional"))
        except Exception:  # missing/unsupported file must not break the report
            pass
    story.append(Paragraph(f"<b>{tenant.name}</b>", styles["Title"]))
    story.append(Paragraph(title + (f" – {subtitle}" if subtitle else ""), styles["Heading2"]))
    story.append(Paragraph(f"Generated {timezone.localtime():%Y-%m-%d %H:%M}", styles["Normal"]))
    story.append(Spacer(1, 6 * mm))
    cell_style = styles["BodyText"]
    cell_style.fontSize = 8
    cell_style.leading = 10
    data = [headers] + [[Paragraph(str("" if v is None else v), cell_style) for v in row] for row in rows]
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), primary),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6f8")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(table)

    footer = tenant.report_footer or ", ".join(filter(None, [tenant.address.replace("\n", " "), tenant.contact_number, tenant.website]))

    def on_page(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.drawString(12 * mm, 7 * mm, footer[:180])
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 7 * mm, f"Page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{slugify(title)}-{timezone.localdate()}.pdf"'
    return response
