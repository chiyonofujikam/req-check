"""Shared lossless JSON, row-oriented CSV and auditable XLSX exports."""

import csv
import json
import re
from io import BytesIO, StringIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .catalogue import build_catalogue

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PUBLIC_FIELDS = (
    "id",
    "status",
    "filename",
    "total",
    "completed",
    "created_at",
    "provider_id",
    "provider",
    "model",
    "metadata",
    "rules",
    "rules_source",
    "issues",
    "results",
    "error",
    "connection",
    "compare",
    "comparison_provider",
    "comparison_model",
    "comparison_results",
    "comparison",
    "comparison_error",
    "comparison_connection",
    "comparison_completed",
)


def contract(job):
    # Runtime clients/settings (and their credentials) are never part of exports.
    return {key: job[key] for key in PUBLIC_FIELDS if key in job}


def export_json(job):
    return json.dumps(contract(job), ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def safe_csv(value):
    value = str(value if value is not None else "")
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else value


def display(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return value


def check_rows(job, results=None):
    metadata = job.get("metadata", {})
    for requirement in results if results is not None else job.get("results", []):
        for record in requirement.get("rules", []):
            yield {
                "run_id": metadata.get("run_id", job.get("id")),
                "requirement_id": requirement.get("id"),
                "requirement_text": requirement.get("text"),
                "sheet": requirement.get("sheet"),
                "row": requirement.get("row"),
                **record,
                "policy": metadata.get("policy"),
                "uncertainty": metadata.get("uncertainty"),
                "input_identity": metadata.get("input_identity"),
                "context_identity": metadata.get("context_identity"),
                "rules_identity": metadata.get("rules_identity"),
                "cache_identity": requirement.get("cache_identity"),
            }


def export_csv(job):
    rows = list(check_rows(job))
    rows.extend(
        {**row, "comparison_provider_result": True}
        for row in check_rows(job, job.get("comparison_results", []))
    )
    headers = list(dict.fromkeys(key for row in rows for key in row))
    if not headers:
        headers = ["requirement_id", "rule_id", "status", "applied_penalty"]
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([safe_csv(display(row.get(key))) for key in headers])
    return "\ufeff" + stream.getvalue()


def report_path(directory, review_id):
    if re.fullmatch(r"[0-9a-f]{32}", review_id) is None:
        raise ValueError("Invalid review ID.")
    return Path(directory) / f"{review_id}.xlsx"


def report_filename(review_id):
    return f"requirement-review-{review_id[:8]}.xlsx"


def matrix_cell(record):
    """Keep the applied penalty and decision together, including unresolved checks."""
    penalty = record.get("applied_penalty")
    status = record.get("status", "UNKNOWN")
    lines = [
        f"Applied weight: {penalty if penalty is not None else 'Unresolved'}",
        f"Result: {status}",
    ]
    if record.get("raw_model_status") and record["raw_model_status"] != status:
        lines.append(f"Model result: {record['raw_model_status']}")
    for key, label in (("reason_code", "Reason"), ("review_reason", "Review"), ("technical_error", "Error")):
        if record.get(key):
            lines.append(f"{label}: {record[key]}")
    return "\n".join(lines)


def export_xlsx(job):
    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.properties.creator = "Reqcheck"
    workbook.properties.title = "Requirement quality review"
    overflow = []

    def table(name, rows, headers=None, *, matrix=False):
        rows = list(rows)
        headers = headers or list(dict.fromkeys(key for row in rows for key in row)) or ["No records"]
        sheet = workbook.create_sheet(name)
        sheet.sheet_view.showGridLines = False
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="254A40")
        for row_index, row in enumerate(rows, 2):
            for column, key in enumerate(headers, 1):
                value = display(row.get(key))
                if isinstance(value, str) and len(value) > 32767:
                    ref = f"{name}!{get_column_letter(column)}{row_index}"
                    for offset in range(0, len(value), 30000):
                        overflow.append(
                            {
                                "source_cell": ref,
                                "part": offset // 30000 + 1,
                                "text": value[offset : offset + 30000],
                            }
                        )
                    value = f"Complete value in Long text, source_cell={ref}; concatenate parts in order."
                cell = sheet.cell(row_index, column, value)
                if isinstance(value, str):
                    cell.data_type = "s"
                cell.font = Font(name="Calibri", size=10, color="253B34")
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if row_index % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="F0F5F2")
            sheet.row_dimensions[row_index].height = min(
                409 if matrix else 120,
                max(
                    15,
                    15
                    * max(
                        (
                            sum(
                                len(line) // (78 if "text" in k or "description" in k else 26) + 1
                                for line in str(row.get(k) or "").split("\n")
                            )
                            for k in headers
                        ),
                        default=1,
                    ),
                ),
            )
        for column, header in enumerate(headers, 1):
            sheet.column_dimensions[get_column_letter(column)].width = (
                80
                if header
                in {
                    "Requirement text",
                    "requirement_text",
                    "text",
                    "description",
                    "value",
                    "pass_criteria",
                    "fail_criteria",
                }
                else 28
            )
        sheet.freeze_panes = "E2" if matrix else "C2"
        sheet.auto_filter.ref = sheet.dimensions
        sheet.row_dimensions[1].height = 30
        sheet.print_title_rows = "1:1"
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        return sheet

    rule_ids = [rule["id"] for rule in job.get("rules", [])]
    matrix_headers = ["Requirement ID", "Requirement text", "Source sheet", "Source row", *rule_ids]

    def requirement_matrix(name, results):
        rows = []
        for requirement in results:
            records = {record["rule_id"]: record for record in requirement.get("rules", [])}
            rows.append(
                {
                    "Requirement ID": requirement.get("id"),
                    "Requirement text": requirement.get("text"),
                    "Source sheet": requirement.get("sheet"),
                    "Source row": requirement.get("row"),
                    **{
                        rule_id: matrix_cell(records.get(rule_id, {"reason_code": "NOT_EVALUATED"}))
                        for rule_id in rule_ids
                    },
                }
            )
        return table(name, rows, matrix_headers, matrix=True)

    requirement_matrix("Requirement matrix", job.get("results", []))
    summary_fields = (
        "id",
        "text",
        "sheet",
        "row",
        "confirmed_penalty",
        "unresolved_count",
        "failed_checks",
        "zero_weight_failures",
        "applicable_checks",
        "not_applicable_checks",
        "evaluation_coverage",
        "zero_confirmed_penalty",
        "all_applicable_satisfied",
        "evaluation_incomplete",
        "runtime_seconds",
        "status",
        "error",
    )
    table(
        "Summary",
        ({k: result.get(k) for k in summary_fields} for result in job.get("results", [])),
        list(summary_fields),
    )
    table("Checks", check_rows(job))
    table("Rules", build_catalogue(job.get("rules", []), job.get("metadata", {}).get("policy")))
    metadata = {
        **job.get("metadata", {}),
        "status": job.get("status"),
        "provider": job.get("provider"),
        "requested_model": job.get("model"),
        "filename": job.get("filename"),
        "issues": job.get("issues", []),
    }
    table("Run", ({"setting": key, "value": value} for key, value in metadata.items()))
    if job.get("comparison_results"):
        requirement_matrix("Comparison matrix", job["comparison_results"])
        table("Comparison checks", check_rows(job, job["comparison_results"]))
        table("Disagreements", job.get("comparison", []))
    if overflow:
        table("Long text", overflow)
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def save_report(job, directory, status):
    destination = report_path(directory, job["id"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".tmp")
    temporary.write_bytes(export_xlsx({**job, "status": status}))
    temporary.replace(destination)
    return destination
