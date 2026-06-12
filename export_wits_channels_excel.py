"""
Build a styled Excel reference from wits_file_template.json.
Run: python export_wits_channels_excel.py
"""
from __future__ import annotations

import json
import os

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError as exc:
    raise SystemExit("Install openpyxl: pip install openpyxl") from exc

HERE = os.path.dirname(os.path.abspath(__file__))
JSON_PATH = os.path.join(HERE, "wits_file_template.json")
XLSX_PATH = os.path.join(HERE, "wits_channels_reference.xlsx")

HEADERS = [
    "Channel",
    "WITS ID",
    "Record ID",
    "Name",
    "Unit",
    "Category",
    "Sim Source",
    "WITSML UOM",
]

UNIT_TO_WITSML = {
    "s": "s",
    "ft": "ft",
    "deg": "dega",
    "degF": "degF",
    "API": "API",
    "ft/hr": "ft/h",
    "spm": "spm",
    "psi": "psi",
    "gpm": "galUS/min",
    "klbs": "klbf",
    "rpm": "rpm",
    "ppg": "ppg",
    "bbl": "bbl",
    "nT": "nT",
    "microT": "microT",
    "": "unitless",
}

CATEGORY_FILLS = {
    "Continuous": "E8F4FF",
    "Survey": "E8FFF4",
    "Drilling": "FFF4E6",
    "Hydraulics": "F0E8FF",
    "Directional": "FFE8F0",
    "Depth": "E8EEF4",
    "MWD": "E8FFFF",
    "LWD": "F4FFE8",
    "Mud": "F5F0E8",
    "6-Axis": "EEE8FF",
    "Rig": "F0F0F0",
    "Time": "F8F8F8",
}

HEADER_FILL = PatternFill("solid", fgColor="0A4D5C")
HEADER_FONT = Font(name="Segoe UI", bold=True, color="FFFFFF", size=11)
BODY_FONT = Font(name="Segoe UI", size=10)
THIN = Side(style="thin", color="B8C8D4")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def load_channels() -> list[dict]:
    with open(JSON_PATH, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    return list(data.get("channels") or [])


def row_values(ch: dict) -> list:
    unit = str(ch.get("unit") or "")
    return [
        ch.get("channel"),
        ch.get("witsId"),
        ch.get("recordId") or "",
        ch.get("name") or "",
        unit,
        ch.get("category") or "",
        ch.get("simSource") or "",
        UNIT_TO_WITSML.get(unit, unit or "unitless"),
    ]


def build_workbook(channels: list[dict]) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "WITS Channels"

    meta = []
    try:
        with open(JSON_PATH, encoding="utf-8") as f:
            root = json.load(f)
        if isinstance(root, dict):
            if root.get("version"):
                meta.append(f"Version: {root['version']}")
            if root.get("description"):
                meta.append(str(root["description"]))
    except OSError:
        pass
    if meta:
        ws.merge_cells("A1:H1")
        c = ws["A1"]
        c.value = " · ".join(meta)
        c.font = Font(name="Segoe UI", italic=True, size=10, color="4A6078")
        c.alignment = Alignment(horizontal="left", vertical="center")
        start_row = 3
    else:
        start_row = 1

    for col, title in enumerate(HEADERS, 1):
        cell = ws.cell(row=start_row, column=col, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER

    for i, ch in enumerate(channels):
        r = start_row + 1 + i
        vals = row_values(ch)
        cat = str(ch.get("category") or "")
        fill_color = CATEGORY_FILLS.get(cat, "FFFFFF" if i % 2 == 0 else "F7FAFC")
        row_fill = PatternFill("solid", fgColor=fill_color)
        for col, val in enumerate(vals, 1):
            cell = ws.cell(row=r, column=col, value=val)
            cell.font = BODY_FONT
            cell.fill = row_fill
            cell.border = BORDER
            cell.alignment = Alignment(
                horizontal="center" if col <= 2 else "left",
                vertical="center",
                wrap_text=col >= 4,
            )
        if cat == "Continuous":
            for col in range(1, len(HEADERS) + 1):
                ws.cell(row=r, column=col).font = Font(
                    name="Segoe UI", size=10, bold=True, color="0A4D5C"
                )

    ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
    ws.auto_filter.ref = f"A{start_row}:H{start_row + len(channels)}"

    widths = [10, 10, 12, 28, 10, 14, 22, 14]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[start_row].height = 22

    # Summary sheet
    summary = wb.create_sheet("By Category")
    summary.append(["Category", "Count"])
    summary["A1"].font = HEADER_FONT
    summary["A1"].fill = HEADER_FILL
    summary["B1"].font = HEADER_FONT
    summary["B1"].fill = HEADER_FILL
    counts: dict[str, int] = {}
    for ch in channels:
        cat = str(ch.get("category") or "Other")
        counts[cat] = counts.get(cat, 0) + 1
    for row_i, (cat, n) in enumerate(sorted(counts.items()), 2):
        summary.cell(row=row_i, column=1, value=cat)
        summary.cell(row=row_i, column=2, value=n)
        fill_color = CATEGORY_FILLS.get(cat, "FFFFFF")
        for col in (1, 2):
            c = summary.cell(row=row_i, column=col)
            c.fill = PatternFill("solid", fgColor=fill_color)
            c.font = BODY_FONT
            c.border = BORDER
    summary.column_dimensions["A"].width = 18
    summary.column_dimensions["B"].width = 10

    return wb


def main() -> None:
    channels = load_channels()
    if not channels:
        raise SystemExit(f"No channels in {JSON_PATH}")
    wb = build_workbook(channels)
    wb.save(XLSX_PATH)
    print(f"Wrote {len(channels)} channels -> {XLSX_PATH}")


if __name__ == "__main__":
    main()
