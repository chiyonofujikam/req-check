"""Bounded, read-only workbook import with explicit Excel column references."""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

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
    return str(value)


TEXT_HEADERS = (
    "content",
    "requirementtext",
    "requirementstatement",
    "statement",
    "question",
    "requirement",
    "description",
    "text",
)
ID_HEADERS = ("requirementid", "reqid", "identifier", "id", "index")
TYPE_HEADERS = ("type", "itemtype", "requirementtype")


def _suggest_column(columns, aliases):
    for alias in aliases:
        for column in columns:
            if normalize(column["label"]) == alias:
                return column["key"]
    return None


def _add_requirement_issue(requirement, code, message):
    requirement["issues"].append(
        {
            "code": code,
            "message": message,
            "requirement_id": requirement["id"],
            "row": requirement["row"],
            "sheet": requirement["sheet"],
        }
    )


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
            "preview": [
                {"row": row, "values": {k: text(v) for k, v in values.items()}}
                for row, values in self.rows[:5]
            ],
            "row_count": len(self.rows),
        }


@dataclass
class Workbook:
    filename: str
    sheets: list[Sheet]
    issues: list[dict] = field(default_factory=list)

    def describe(self, workbook_id):
        # Prefer actual requirement content over a rule-description sheet.
        def rank(sheet):
            labels = {normalize(c["label"]) for c in sheet.columns}
            return (
                bool(
                    labels & {"content", "requirementtext", "requirementstatement", "statement", "question"}
                ),
                "requirementid" in labels,
                bool(sheet.text_column),
                len(sheet.rows),
            )

        suggested = max(self.sheets, key=rank)
        issues = list(self.issues)
        for sheet in self.sheets:
            if sheet.text_column and sheet.id_column:
                issues.extend(
                    issue
                    for requirement in select_requirements(
                        self, sheet.name, sheet.text_column, sheet.id_column, enforce_limit=False
                    )
                    for issue in requirement["issues"]
                )
        try:
            rules = imported_rules(self)
        except WorkbookError as exc:
            rules = []
            issues.append({"code": "INVALID_RULES", "message": str(exc)})
        return {
            "workbook_id": workbook_id,
            "filename": self.filename,
            "sheets": [sheet.describe() for sheet in self.sheets],
            "suggested_sheet": suggested.name,
            "issues": issues,
            "rules": rules,
            "rule_count": len(rules),
            "total_rule_weight": sum(rule["weight"] for rule in rules),
        }


def read_workbook(data: bytes, filename: str) -> Workbook:
    if not filename.lower().endswith(".xlsx"):
        raise WorkbookError("Choose an Excel .xlsx workbook.")
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise WorkbookError("The workbook must be nonempty and no larger than 10 MB.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
                raise WorkbookError("The expanded workbook is too large. Use a smaller workbook.")
        # Formula-looking source values are data too. Never replace an uncached
        # formula with None, or execute it while assessing uploaded content.
        book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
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
                raise WorkbookError(
                    f"Sheet '{worksheet.title}' exceeds the {MAX_COLUMNS}-column import limit."
                )
            row_limit = min(worksheet.max_row or MAX_ROWS + 31, MAX_ROWS + 31)
            column_limit = min(worksheet.max_column or 1, MAX_COLUMNS)
            cell_count += row_limit * column_limit
            if cell_count > MAX_CELLS:
                raise WorkbookError(f"Use a smaller workbook with at most {MAX_CELLS:,} cells.")
            raw = list(worksheet.iter_rows(max_row=row_limit, max_col=column_limit, values_only=True))
            populated = [
                (n, row) for n, row in enumerate(raw, 1) if any(v is not None and text(v) for v in row)
            ]
            if not populated:
                continue
            candidates = populated[:30]
            header_row, headers = max(
                candidates, key=lambda item: sum(normalize(v) in known_headers for v in item[1])
            )
            if not any(normalize(v) in known_headers for v in headers):
                header_row, headers = populated[0]
            width = max(
                (
                    max((i + 1 for i, value in enumerate(row) if value is not None), default=0)
                    for _, row in populated
                ),
                default=0,
            )
            columns = [
                {
                    "key": get_column_letter(i + 1),
                    "label": text(headers[i]) or f"Column {get_column_letter(i + 1)}",
                }
                for i in range(width)
            ]
            last_data_row = populated[-1][0]
            rows = [
                (number, {get_column_letter(i + 1): row[i] for i in range(width)})
                for number, row in enumerate(raw, 1)
                if header_row < number <= last_data_row
            ]
            if len(rows) > MAX_ROWS:
                raise WorkbookError(f"Sheet '{worksheet.title}' exceeds the {MAX_ROWS}-row import limit.")
            if rows:
                sheets.append(
                    Sheet(
                        worksheet.title,
                        columns,
                        rows,
                        _suggest_column(columns, TEXT_HEADERS),
                        _suggest_column(columns, ID_HEADERS),
                        _suggest_column(columns, TYPE_HEADERS),
                    )
                )
    except WorkbookError:
        raise
    except Exception as exc:
        raise WorkbookError(
            "Some worksheet data could not be read. Save the workbook as .xlsx and try again."
        ) from exc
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
    rules = imported_rules(workbook)
    if not rules:
        raise WorkbookError("The rules workbook needs Rule ID, Description and Weight columns.")
    return rules


def imported_rules(workbook: Workbook) -> list[dict]:
    """Read the uploaded source rule sheet; invalid data blocks scoring unchanged."""
    for sheet in workbook.sheets:
        labels = {normalize(c["label"]): c["key"] for c in sheet.columns}
        if not {"ruleid", "description", "weight"}.issubset(labels):
            continue
        rules = []
        seen = set()
        for row_number, values in sheet.rows:
            rule_id = text(values[labels["ruleid"]])
            description = text(values[labels["description"]])
            raw_weight = values.get(labels["weight"])
            try:
                weight = float(raw_weight)
            except (TypeError, ValueError) as exc:
                raise WorkbookError(f"Rule at row {row_number} has an invalid weight.") from exc
            errors = []
            if re.fullmatch(r"R[1-9][0-9]*", rule_id) is None:
                errors.append(f"malformed Rule ID {rule_id!r}; expected R followed by a positive integer")
            if not description.strip():
                errors.append("blank description")
            if rule_id in seen:
                errors.append(f"duplicate Rule ID {rule_id!r}")
            if (
                not isinstance(raw_weight, (int, float))
                or isinstance(raw_weight, bool)
                or not math.isfinite(weight)
                or weight < 0
            ):
                errors.append(f"invalid weight {raw_weight!r}; expected a finite nonnegative number")
            if errors:
                raise WorkbookError(
                    f"Rules row {row_number}: " + "; ".join(errors) + ". Source values were retained."
                )
            seen.add(rule_id)
            rules.append(
                {
                    "id": rule_id,
                    "description": description,
                    "weight": raw_weight,
                    "row": row_number,
                    "sheet": sheet.name,
                }
            )
        if not rules:
            raise WorkbookError("The Rules sheet has no rule definitions.")
        return rules
    return []


def select_requirements(
    workbook: Workbook, sheet_name, text_column, id_column=None, type_column=None, *, enforce_limit=True
):
    sheet = next((s for s in workbook.sheets if s.name == sheet_name), None)
    if sheet is None:
        raise WorkbookError("Choose a sheet from the uploaded workbook.")
    valid_keys = {c["key"] for c in sheet.columns}
    if text_column not in valid_keys or any(
        c is not None and c not in valid_keys for c in (id_column, type_column)
    ):
        raise WorkbookError("Choose valid columns from the selected sheet.")
    requirements = []
    for row, values in sheet.rows:
        if type_column and normalize(values.get(type_column)) not in {"requirement", "requirements", "req"}:
            continue
        statement = text(values.get(text_column))
        if len(statement) > MAX_REQUIREMENT_LENGTH:
            raise WorkbookError(f"Requirement at row {row} exceeds {MAX_REQUIREMENT_LENGTH:,} characters.")
        requirement_id = text(values.get(id_column)) if id_column else ""
        requirements.append(
            {
                "id": requirement_id,
                "text": statement,
                "row": row,
                "sheet": sheet.name,
                "source_id": values.get(id_column) if id_column else None,
                "issues": [],
            }
        )
    if not requirements:
        raise WorkbookError(
            "No requirements match this selection. Check the text column and optional type filter."
        )
    if enforce_limit and len(requirements) > MAX_REQUIREMENTS:
        raise WorkbookError(
            f"Review at most {MAX_REQUIREMENTS} requirements at a time. Use a smaller sheet or a type filter."
        )
    counts = Counter(item["id"] for item in requirements if item["id"])
    shapes = Counter(
        (match.group(1), len(match.group(2)))
        for item in requirements
        if (match := re.fullmatch(r"([A-Za-z][A-Za-z0-9_.-]*?)([0-9]+)", item["id"]))
    )
    dominant = shapes.most_common(1)[0] if shapes else None
    # A tied or mixed ID convention has no predominant format to enforce.
    predominant = (
        dominant[0] if dominant and dominant[1] > sum(bool(item["id"]) for item in requirements) / 2 else None
    )
    for item in requirements:
        if not item["text"].strip():
            _add_requirement_issue(
                item, "BLANK_CONTENT", "Requirement content is blank; source row retained."
            )
        if id_column:
            if not item["id"] or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]*", item["id"]) is None:
                _add_requirement_issue(
                    item, "MALFORMED_ID", f"Malformed requirement ID {item['id']!r}; original value retained."
                )
            elif predominant:
                match = re.fullmatch(r"([A-Za-z][A-Za-z0-9_.-]*?)([0-9]+)", item["id"])
                if not match or (match.group(1), len(match.group(2))) != predominant:
                    _add_requirement_issue(
                        item,
                        "INCONSISTENT_ID_FORMAT",
                        f"ID {item['id']!r} differs from the predominant format {predominant[0]} + {predominant[1]} digits; original value retained.",
                    )
            if counts[item["id"]] > 1:
                _add_requirement_issue(
                    item,
                    "DUPLICATE_ID",
                    f"Duplicate requirement ID {item['id']!r}; source rows remain distinct.",
                )
    return requirements
