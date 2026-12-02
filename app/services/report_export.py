"""Spreadsheet export helpers for scoped financial reports."""
from __future__ import annotations

from io import BytesIO
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


def _money(value: Any) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _safe_text(value: Any) -> str:
    """Force untrusted labels to literal text, never an Excel formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def build_financial_xlsx(data: dict[str, Any], *, period: str) -> bytes:
    currency = str(data["currency"])
    wb = Workbook()
    overview = wb.active
    overview.title = "Synthese"
    overview.append(["BANKSERVICES", "RAPPORT FINANCIER"])
    overview.append(["Période", "Journalier" if period == "daily" else "Mensuel"])
    overview.append(["Du", data["date_from"], "Au", data["date_to"]])
    overview.append([])
    overview.append(["Synthèse par type", "Nombre d’opérations", f"Montant ({currency})"])
    for kind, values in sorted(data.get("summary", {}).items()):
        overview.append([_safe_text(kind), int(values["count"]), _money(values["amount"])])
    overview.append([])
    overview.append(["Flux de trésorerie", f"Montant ({currency})"])
    for label, key in (("Dépôts", "deposits"), ("Retraits", "withdrawals"), ("Virements", "transfers")):
        overview.append([label, _money(data["cash_flow"][key])])
    overview.append([])
    overview.append(["Composantes financières", f"Montant ({currency})"])
    for label, key in (("Frais collectés", "fees"), ("Intérêts crédités", "interest_expense"), ("Contribution simplifiée", "fee_less_interest")):
        overview.append([label, _money(data["profit_components"][key])])
    overview.append([_safe_text(data.get("profit_note", ""))])

    branches = wb.create_sheet("Agences")
    branches.append(["Agence", "Code", f"Dépôts ({currency})", f"Retraits ({currency})", f"Frais ({currency})", f"Intérêts ({currency})", "Opérations"])
    for row in data.get("by_branch", []):
        branches.append([_safe_text(row.get("name")), _safe_text(row.get("code")), *[_money(row.get(k, 0)) for k in ("deposits", "withdrawals", "fees", "interest")], int(row.get("operations", 0))])

    employees = wb.create_sheet("Employés")
    employees.append(["Employé", f"Dépôts ({currency})", f"Retraits ({currency})", f"Frais ({currency})", f"Intérêts ({currency})", "Opérations"])
    for row in data.get("by_employee", []):
        employees.append([_safe_text(row.get("username")), *[_money(row.get(k, 0)) for k in ("deposits", "withdrawals", "fees", "interest")], int(row.get("operations", 0))])

    header_fill = PatternFill("solid", fgColor="17365D")
    for ws in wb.worksheets:
        ws.freeze_panes = "A2" if ws.max_row else "A1"
        ws.sheet_view.showGridLines = False
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center")
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                if isinstance(cell.value, (int, float)) and cell.column > 1:
                    cell.number_format = '#,##0.00;[Red]-#,##0.00'
        for col in ws.columns:
            letter = get_column_letter(col[0].column)
            width = min(max(max((len(str(c.value or "")) for c in col), default=10) + 2, 12), 52)
            ws.column_dimensions[letter].width = width
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions
    out = BytesIO()
    wb.save(out)
    return out.getvalue()
