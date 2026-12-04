"""Bounded, read-only workbook import with explicit Excel column references."""

from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import math
import re

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 80 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 80
MAX_SHEETS = 20
MAX_CELLS = 250000
MAX_REQUIREMENT_LENGTH = 16000
MAX_REQUIREMENTS = 500


class WorkbookError(ValueError):
    pass


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def text(value):
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


TEXT_HEADERS = ("content", "requirementtext", "requirementstatement", "statement", "question", "requirement", "description", "text")
ID_HEADERS = ("requirementid", "reqid", "identifier", "id", "index")
TYPE_HEADERS = ("type", "itemtype", "requirementtype")


@dataclass
class Sheet:
    name: str
    columns: list[dict]
    rows: list[tuple[int, dict]]
    text_column: str | None
    id_column: str | None
    type_column: str | None

    def describe(self):
        return {
            "name": self.name,
            "columns": self.columns,
            "suggested_text_column": self.text_column,
            "suggested_id_column": self.id_column,
            "suggested_type_column": self.type_column,
            "preview": [{"row": row, "values": {k: text(v) for k, v in values.items()}} for row, values in self.rows[:5]],
            "row_count": len(self.rows),
        }


@dataclass
class Workbook:
    filename: str
    sheets: list[Sheet]

    def describe(self, workbook_id):
        # Prefer actual requirement content over a rule-description sheet.
        def rank(sheet):
            labels = {normalize(c["label"]) for c in sheet.columns}
            return (bool(labels & {"content", "requirementtext", "requirementstatement", "statement", "question"}),
                    "requirementid" in labels, bool(sheet.text_column), len(sheet.rows))
        suggested = max(self.sheets, key=rank)
        return {"workbook_id": workbook_id, "filename": self.filename,
                "sheets": [sheet.describe() for sheet in self.sheets], "suggested_sheet": suggested.name}


def read_workbook(data: bytes, filename: str) -> Workbook:
    if not filename.lower().endswith(".xlsx"):
        raise WorkbookError("Choose an Excel .xlsx workbook.")
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise WorkbookError("The workbook must be nonempty and no larger than 10 MB.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
                raise WorkbookError("The expanded workbook is too large. Use a smaller workbook.")
        book = load_workbook(BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except WorkbookError:
        raise
    except Exception as exc:
        raise WorkbookError("This file could not be read as an Excel workbook.") from exc
    sheets = []
    try:
        if len(book.worksheets) > MAX_SHEETS:
            raise WorkbookError(f"Use a workbook with at most {MAX_SHEETS} sheets.")
        known_headers = set(TEXT_HEADERS + ID_HEADERS + TYPE_HEADERS + ("ruleid", "weight"))
        cell_count = 0
        for worksheet in book.worksheets:
            if worksheet.max_row and worksheet.max_row > MAX_ROWS + 30:
                raise WorkbookError(f"Sheet '{worksheet.title}' exceeds the {MAX_ROWS}-row import limit.")
            if worksheet.max_column and worksheet.max_column > MAX_COLUMNS:
                raise WorkbookError(f"Sheet '{worksheet.title}' exceeds the {MAX_COLUMNS}-column import limit.")
            row_limit = min(worksheet.max_row or MAX_ROWS + 31, MAX_ROWS + 31)
            column_limit = min(worksheet.max_column or 1, MAX_COLUMNS)
            cell_count += row_limit * column_limit
            if cell_count > MAX_CELLS:
                raise WorkbookError(f"Use a smaller workbook with at most {MAX_CELLS:,} cells.")
            raw = list(worksheet.iter_rows(max_row=row_limit, max_col=column_limit, values_only=True))
            populated = [(n, row) for n, row in enumerate(raw, 1) if any(v is not None and text(v) for v in row)]
            if not populated:
                continue
            candidates = populated[:30]
            header_row, headers = max(candidates, key=lambda item: sum(normalize(v) in known_headers for v in item[1]))
            if not any(normalize(v) in known_headers for v in headers):
                header_row, headers = populated[0]
            width = max((max((i + 1 for i, value in enumerate(row) if value is not None), default=0) for _, row in populated), default=0)
            columns = [{"key": get_column_letter(i + 1), "label": text(headers[i]) or f"Column {get_column_letter(i + 1)}"} for i in range(width)]
            def suggest(aliases):
                for alias in aliases:
                    for column in columns:
                        if normalize(column["label"]) == alias:
                            return column["key"]
                return None
            rows = [(number, {get_column_letter(i + 1): row[i] for i in range(width)}) for number, row in populated if number > header_row]
            if len(rows) > MAX_ROWS:
                raise WorkbookError(f"Sheet '{worksheet.title}' exceeds the {MAX_ROWS}-row import limit.")
            if rows:
                sheets.append(Sheet(worksheet.title, columns, rows, suggest(TEXT_HEADERS), suggest(ID_HEADERS), suggest(TYPE_HEADERS)))
    except WorkbookError:
        raise
    except Exception as exc:
        raise WorkbookError("Some worksheet data could not be read. Save the workbook as .xlsx and try again.") from exc
    finally:
        book.close()
    if not sheets:
        raise WorkbookError("The workbook has no data rows beneath a header.")
    # A browser-provided filename is only a label; it is never used as a path.
    return Workbook(Path(filename.replace("\\", "/")).name, sheets)


def load_rules(path: Path) -> list[dict]:
    try:
        workbook = read_workbook(path.read_bytes(), path.name)
    except OSError as exc:
        raise WorkbookError("The rules workbook is missing. Add misc/rules.xlsx and restart.") from exc
    for sheet in workbook.sheets:
        labels = {normalize(c["label"]): c["key"] for c in sheet.columns}
        if not {"ruleid", "description", "weight"}.issubset(labels):
            continue
        rules = []
        seen = set()
        for row_number, values in sheet.rows:
            rule_id = text(values[labels["ruleid"]])
            description = text(values[labels["description"]])
            if not rule_id and not description:
                continue
            try:
                weight = float(values[labels["weight"]])
            except (TypeError, ValueError) as exc:
                raise WorkbookError(f"Rule at row {row_number} has an invalid weight.") from exc
            if not rule_id or not description or rule_id in seen or not math.isfinite(weight) or weight < 0:
                raise WorkbookError(f"Rule at row {row_number} needs a unique ID, description and nonnegative weight.")
            seen.add(rule_id)
            rules.append({"id": rule_id, "description": description, "weight": weight})
        if not rules or len(rules) > 100:
            raise WorkbookError("The rules workbook must contain between 1 and 100 rules.")
        if sum(rule["weight"] for rule in rules) <= 0:
            raise WorkbookError("At least one rule must have a positive weight for the overall score.")
        return rules
    raise WorkbookError("The rules workbook needs Rule ID, Description and Weight columns.")


def select_requirements(workbook: Workbook, sheet_name, text_column, id_column=None, type_column=None):
    sheet = next((s for s in workbook.sheets if s.name == sheet_name), None)
    if sheet is None:
        raise WorkbookError("Choose a sheet from the uploaded workbook.")
    valid_keys = {c["key"] for c in sheet.columns}
    if text_column not in valid_keys or any(c is not None and c not in valid_keys for c in (id_column, type_column)):
        raise WorkbookError("Choose valid columns from the selected sheet.")
    requirements = []
    for row, values in sheet.rows:
        if type_column and normalize(values.get(type_column)) not in {"requirement", "requirements", "req"}:
            continue
        statement = text(values.get(text_column))
        if not statement:
            continue
        if len(statement) > MAX_REQUIREMENT_LENGTH:
            raise WorkbookError(f"Requirement at row {row} exceeds {MAX_REQUIREMENT_LENGTH:,} characters.")
        requirement_id = text(values.get(id_column)) if id_column else ""
        requirements.append({"id": requirement_id or f"Row {row}", "text": statement, "row": row, "sheet": sheet.name})
    if not requirements:
        raise WorkbookError("No requirements match this selection. Check the text column and optional type filter.")
    if len(requirements) > MAX_REQUIREMENTS:
        raise WorkbookError(f"Review at most {MAX_REQUIREMENTS} requirements at a time. Use a smaller sheet or a type filter.")
    return requirements
