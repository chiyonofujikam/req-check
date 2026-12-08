"""Persist immutable review snapshots as Excel workbooks."""

import math
import os
from pathlib import Path
import re
import tempfile

from openpyxl import Workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def report_path(directory: Path, review_id: str) -> Path:
    if re.fullmatch(r"[0-9a-f]{32}", review_id) is None:
        raise ValueError("Invalid review ID.")
    return directory / f"{review_id}.xlsx"


def report_filename(review_id: str) -> str:
    return f"requirement-review-{review_id[:8]}.xlsx"


def set_value(sheet, row, column, value):
    cell = sheet.cell(row, column, value)
    # Workbook-provided text must remain text, including strings beginning '='.
    if isinstance(value, str):
        cell.data_type = "s"
    cell.font = Font(name="Helvetica Neue", size=10, color="34413A")
    cell.alignment = Alignment(vertical="center", wrap_text=True)
    return cell


def wrapped_lines(value, characters_per_line):
    return sum(max(1, math.ceil(len(line) / characters_per_line)) for line in str(value or "").split("\n"))


def prepare_sheet(sheet, title, headers):
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width = 2
    title_cell = set_value(sheet, 2, 2, title)
    title_cell.font = Font(name="Helvetica Neue", size=14, bold=True, color="26372C")
    sheet.row_dimensions[2].height = 23
    set_value(sheet, 3, 2, sheet.title)
    sheet.row_dimensions[3].height = 14
    for column in range(2, len(headers) + 2):
        sheet.cell(2, column).border = Border(bottom=Side(style="thin", color="DAE1DC"))
    for column, header in enumerate(headers, 2):
        cell = set_value(sheet, 6, column, header)
        cell.font = Font(name="Helvetica Neue", size=10, bold=True, color="34413A")
        cell.fill = PatternFill("solid", fgColor="E8ECE8")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[6].height = 30
    sheet.freeze_panes = "C7"
    sheet.print_options.horizontalCentered = False
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = "1:6"


def save_report(job: dict, directory: Path, status: str) -> Path:
    """Write to a private temporary file, then publish the complete workbook."""
    destination = report_path(directory, job["id"])
    directory.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    workbook.properties.creator = "Reqcheck"
    workbook.properties.title = "Requirement quality review"
    workbook.properties.subject = job["filename"]
    workbook.calculation.calcMode = "autoNoTable"
    workbook.calculation.iterate = True
    workbook.calculation.iterateCount = 100
    workbook.calculation.iterateDelta = 0.001

    results = workbook.active
    results.title = "Results"
    rule_ids = [rule["id"] for rule in job["rules"]]
    score_max = job.get("score_max", 10)
    headers = ["Requirement ID", "Requirement", "Source sheet", "Source row", f"Quality score (1-{score_max})", "Status", "Error", *rule_ids]
    prepare_sheet(results, "Requirement quality review", headers)
    results.freeze_panes = "D7"
    results.merge_cells("B4:H4")
    set_value(results, 4, 2, job["filename"])
    results.row_dimensions[4].height = 28
    results.column_dimensions["B"].width = 27
    results.column_dimensions["C"].width = 80
    results.column_dimensions["D"].width = 20
    results.column_dimensions["E"].width = 13
    results.column_dimensions["F"].width = 19
    results.column_dimensions["G"].width = 15
    results.column_dimensions["H"].width = 48
    for index in range(9, len(headers) + 2):
        results.column_dimensions[get_column_letter(index)].width = 13
    for row_index, result in enumerate(job["results"], 7):
        scores = {rule["rule_id"]: rule["score"] for rule in result["rules"]}
        values = [result["id"], result["text"], result["sheet"], result["row"], result["score"],
                  result["status"], result["error"], *[scores.get(rule_id) for rule_id in rule_ids]]
        for column, value in enumerate(values, 2):
            cell = set_value(results, row_index, column, value)
            if column == 6 or column >= 9:
                cell.number_format = "0.00"
                cell.alignment = Alignment(vertical="center", horizontal="right")
            if row_index % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F4F6F4")
        lines = max(wrapped_lines(result["text"], 85), wrapped_lines(result["error"], 48), 1)
        results.row_dimensions[row_index].height = min(409, max(28, lines * 15))
    last_row = max(6, 6 + len(job["results"]))
    last_column = get_column_letter(len(headers) + 1)
    results.auto_filter.ref = f"B6:{last_column}{last_row}"
    # Print a readable summary; individual rule columns remain available in Excel.
    results.print_area = f"B2:H{last_row}"
    if last_row >= 7:
        ranges = [f"F7:F{last_row}"]
        if rule_ids:
            ranges.append(f"I7:{last_column}{last_row}")
        for score_range in ranges:
            results.conditional_formatting.add(score_range, ColorScaleRule(
                start_type="num", start_value=1, start_color="F1D4CC",
                mid_type="num", mid_value=(1 + score_max) / 2, mid_color="F5ECD6",
                end_type="num", end_value=score_max, end_color="DAEACF",
            ))

    rules = workbook.create_sheet("Rules")
    prepare_sheet(rules, "Review rules", ["Rule ID", "Description", "Weight"])
    rules.merge_cells("B4:D4")
    set_value(rules, 4, 2, f"Review status: {status}. Provider: {job.get('provider', 'TypeSafe Jev')}. Model: {job['model']}. Created: {job['created_at']}.")
    rules.row_dimensions[4].height = 28
    rules.column_dimensions["B"].width = 16
    rules.column_dimensions["C"].width = 100
    rules.column_dimensions["D"].width = 14
    for row_index, rule in enumerate(job["rules"], 7):
        for column, value in enumerate([rule["id"], rule["description"], rule["weight"]], 2):
            set_value(rules, row_index, column, value)
        rules.cell(row_index, 4).number_format = "0.##"
        rules.row_dimensions[row_index].height = min(409, max(28, wrapped_lines(rule["description"], 110) * 15))
    rules.auto_filter.ref = f"B6:D{max(6, 6 + len(job['rules']))}"
    rules.print_area = f"B2:D{max(6, 6 + len(job['rules']))}"

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix=f".{job['id']}-", suffix=".xlsx", dir=directory, delete=False) as temporary:
            temporary_path = Path(temporary.name)
        workbook.save(temporary_path)
        os.replace(temporary_path, destination)
    finally:
        workbook.close()
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return destination
