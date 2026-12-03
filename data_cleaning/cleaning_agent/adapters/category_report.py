"""CategoryReportPort adapter: the bronze business_category Excel (KEEP / DISCARD).

User, 2026-12-03: "en la etapa de bronze genera ese excel", the custom_bcat file the team
builds by hand (custom_bcat Femsa Venezuela.xlsx; prospecting guide, "BCAT Tagging"):
two tables side by side, KEEP (status Included) and DISCARD (status Excluded), each with
business_category and point count. It is the starting point for the Front's custom
business category file.

- KEEP: categories of the points that stay in bronze, counted in the bronze file.
- DISCARD: categories removed because they do not sell beverages.
- Sheet "Canal moderno": points removed as modern trade (a category can be in KEEP too:
  an independent pharmacy stays, a chain pharmacy leaves).
Only category names and counts: no Dataplor or client rows.
"""

from pathlib import Path

import polars as pl
from openpyxl import Workbook

from cleaning_agent.adapters.brand import KinBrand
from cleaning_agent.adapters.xlsx_brand import XlsxStyle, band, section, table

CATEGORY_COLUMN = "business_category"
NO_CATEGORY = "(sin categoría)"
HEADERS = ["business_category", "count", "status"]
# KEEP starts in column B, DISCARD in F (as in the team's file: one blank column between)
KEEP_COL, DISCARD_COL = 2, 6


def kept_categories(bronze_file: str) -> dict[str, int]:
    """business_category -> points in the bronze file, most first."""
    counts = (
        pl.scan_parquet(bronze_file)
        .select(pl.col(CATEGORY_COLUMN).fill_null(NO_CATEGORY))
        .group_by(CATEGORY_COLUMN)
        .len()
        .sort(["len", CATEGORY_COLUMN], descending=[True, False])
        .collect()
    )
    return {str(c): int(n) for c, n in counts.iter_rows()}


def _rows(values: dict[str, int], status: str) -> list[list[object]]:
    ranked = sorted(values.items(), key=lambda kv: (-kv[1], kv[0]))
    return [[category, count, status] for category, count in ranked]


class FileCategoryReport:
    def __init__(self, brand: KinBrand) -> None:
        self.style = XlsxStyle(brand)

    def write(
        self,
        bronze_file: str,
        discarded: dict[str, int],
        modern: dict[str, int],
        target: Path,
        title: str,
    ) -> str:
        style = self.style
        keep = kept_categories(bronze_file)
        wb = Workbook()
        ws = wb.active
        if ws is None:  # a new Workbook always has one sheet; keeps mypy strict happy
            ws = wb.create_sheet()
        ws.title = "custom_bcat"
        row = band(ws, style, "Bronze · categorías de negocio", title, 8)
        ws.cell(row, KEEP_COL, "KEEP").font = style.section
        ws.cell(row, DISCARD_COL, "DISCARD").font = style.section
        row += 1
        table(ws, style, row, HEADERS, _rows(keep, "Included"), KEEP_COL)
        table(ws, style, row, HEADERS, _rows(discarded, "Excluded"), DISCARD_COL)
        ws.freeze_panes = ws.cell(row + 1, 1)
        for letter, width in {"A": 3, "B": 30, "C": 11, "D": 11, "E": 3}.items():
            ws.column_dimensions[letter].width = width
        for letter, width in {"F": 30, "G": 11, "H": 11}.items():
            ws.column_dimensions[letter].width = width

        sheet = wb.create_sheet("Canal moderno")
        row = band(sheet, style, "Bronze · canal moderno", title, 4)
        row = section(sheet, style, row, "Puntos quitados por cadena o formato moderno")
        rows = _rows(modern, "Excluded") or [["Ninguno", 0, ""]]
        table(sheet, style, row, HEADERS, rows)
        for letter, width in {"A": 3, "B": 30, "C": 11, "D": 11}.items():
            sheet.column_dimensions[letter].width = width

        target.parent.mkdir(parents=True, exist_ok=True)
        wb.save(target)
        return str(target)
