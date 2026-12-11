"""Round-trip Excel matrices preserve rule decisions and applied penalties."""

import asyncio
from io import BytesIO

from openpyxl import load_workbook

from src import reports, scoring
from src.tests.test_engine import MockProvider, requirement, rules


def test_matrix_keeps_all_rules_requirements_and_multiline_decisions():
    source_rules = rules("R5", "R2", "R3", "R4", "R1")
    records = [
        {"rule_id": "R1", "status": "FAIL", "applied_penalty": 10},
        {"rule_id": "R2", "status": "PASS", "applied_penalty": 0},
        {"rule_id": "R3", "status": "NOT_APPLICABLE", "applied_penalty": 0},
        {
            "rule_id": "R4",
            "status": "UNKNOWN",
            "raw_model_status": "FAIL",
            "applied_penalty": None,
            "reason_code": "UNCERTAINTY_REVIEW",
            "review_reason": "Low confidence.\nCheck the source.",
            "technical_error": "Request could not be completed.",
        },
        {"rule_id": "R5", "status": "FAIL", "applied_penalty": 0},
    ]
    first = {**requirement("=Original requirement text"), "rules": records}
    # Duplicate IDs refer to separate source rows and must remain separate.
    pending = {**requirement("Pending requirement"), "row": 8, "rules": []}
    job = {"rules": source_rules, "results": [first, pending]}
    book = load_workbook(BytesIO(reports.export_xlsx(job)))
    try:
        assert book.sheetnames[0] == "Requirement matrix"
        matrix = book.active
        assert [cell.value for cell in matrix[1]] == [
            "Requirement ID",
            "Requirement text",
            "Source sheet",
            "Source row",
            "R5",
            "R2",
            "R3",
            "R4",
            "R1",
        ]
        assert matrix.max_row == 3
        assert matrix["A2"].value == matrix["A3"].value == first["id"]
        assert matrix["B2"].value == first["text"]
        assert (matrix["C2"].value, matrix["D2"].value, matrix["D3"].value) == ("Requirements", 2, 8)
        for index, rule in enumerate(source_rules, 5):
            record = next(record for record in records if record["rule_id"] == rule["id"])
            cell = matrix.cell(2, index)
            applied = record["applied_penalty"]
            assert cell.value.startswith(
                f"Applied weight: {applied if applied is not None else 'Unresolved'}\n"
                f"Result: {record['status']}"
            )
            assert "\\n" not in cell.value
            assert cell.alignment.wrap_text is True
            assert matrix.cell(3, index).value == (
                "Applied weight: Unresolved\nResult: UNKNOWN\nReason: NOT_EVALUATED"
            )
        assert matrix["H2"].value.endswith(
            "Model result: FAIL\nReason: UNCERTAINTY_REVIEW\n"
            "Review: Low confidence.\nCheck the source.\nError: Request could not be completed."
        )
        assert matrix.freeze_panes == "E2"
        assert matrix.auto_filter.ref == "A1:I3"
        assert matrix.row_dimensions[2].height >= 30
        assert all(cell.data_type != "f" for sheet in book for row in sheet for cell in row)
    finally:
        book.close()


def test_matrix_uses_actual_group_penalties_and_separate_comparison_results():
    req = requirement()
    source_rules = rules("R12", "R13", "R14")
    engine = scoring.EvaluationEngine(
        [req], source_rules, policy={"grammar": "consolidated", "grammar_group_weight": 7.5}
    )
    result = asyncio.run(engine.evaluate(MockProvider("FAIL"), req))
    comparison = asyncio.run(engine.evaluate(MockProvider("PASS"), req))
    job = {
        "rules": source_rules,
        "results": [result],
        "comparison_results": [comparison],
        "metadata": engine.metadata,
    }
    book = load_workbook(BytesIO(reports.export_xlsx(job)))
    try:
        matrix = book["Requirement matrix"]
        assert matrix["E2"].value.startswith("Applied weight: 7.5\nResult: FAIL")
        assert all(matrix.cell(2, col).value.startswith("Applied weight: 0\nResult: FAIL") for col in (6, 7))
        comparison_matrix = book["Comparison matrix"]
        assert [cell.value for cell in comparison_matrix[1]] == [cell.value for cell in matrix[1]]
        assert all(
            comparison_matrix.cell(2, col).value.startswith("Applied weight: 0\nResult: PASS")
            for col in (5, 6, 7)
        )
        assert {"Summary", "Checks", "Rules", "Run", "Comparison checks", "Disagreements"} <= set(
            book.sheetnames
        )
    finally:
        book.close()


def test_matrix_preserves_long_results_in_existing_overflow_sheet():
    record = {
        "rule_id": "R1",
        "status": "UNKNOWN",
        "applied_penalty": None,
        "technical_error": "Long request error\n" * 2000,
    }
    job = {"rules": rules("R1"), "results": [{**requirement(), "rules": [record]}]}
    book = load_workbook(BytesIO(reports.export_xlsx(job)))
    try:
        assert "Complete value in Long text" in book["Requirement matrix"]["E2"].value
        parts = [
            (part, text)
            for source, part, text in book["Long text"].iter_rows(min_row=2, values_only=True)
            if source == "Requirement matrix!E2"
        ]
        reconstructed = "".join(text for _, text in sorted(parts))
        assert reconstructed == (
            "Applied weight: Unresolved\nResult: UNKNOWN\nError: " + record["technical_error"]
        )
    finally:
        book.close()


def test_matrix_keeps_rule_headers_when_no_requirement_has_results():
    book = load_workbook(BytesIO(reports.export_xlsx({"rules": rules("R2", "R1"), "results": []})))
    try:
        assert book.active.title == "Requirement matrix"
        assert book.active.max_row == 1
        assert [cell.value for cell in book.active[1]][4:] == ["R2", "R1"]
    finally:
        book.close()
