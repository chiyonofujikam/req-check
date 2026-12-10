"""Source fixture and conservative objective-check regression cases."""

from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import Workbook as ExcelWorkbook

from src.catalogue import build_catalogue
from src.checks import (
    acronym_candidates,
    context_guard,
    deterministic_check,
    sentence_count,
    template_candidates,
)
from src.context import prepare_context
from src.tests.rule_fixtures import CANONICAL
from src.workbooks import WorkbookError, imported_rules, read_workbook, select_requirements

ROOT = Path(__file__).resolve().parents[2]


def requirement(value, row=1, id="REQ_1"):
    return {"id": id, "text": value, "sheet": "Requirements", "row": row}


def check(rule_id, value, *, context=None, policy=None):
    spec = build_catalogue([CANONICAL[rule_id]], policy)[0]
    target = value if isinstance(value, dict) else requirement(value)
    return deterministic_check(target, spec, context, policy)


def workbook_bytes(sheets):
    workbook = ExcelWorkbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def test_actual_fixture_and_catalogue_coverage():
    path = ROOT / "inputs" / "requirements_rules.xlsx"
    workbook = read_workbook(path.read_bytes(), path.name)
    rules = imported_rules(workbook)
    items = select_requirements(workbook, "Requirements", "B", "A")
    assert len(items) == 32
    assert len(rules) == 48
    assert sum(item["weight"] for item in rules) == 311
    specs = build_catalogue(rules)
    assert all(spec["supported"] for spec in specs)
    for spec in specs:
        assert all(
            key in spec
            for key in (
                "scope",
                "applicability",
                "pass_criteria",
                "fail_criteria",
                "exceptions",
                "required_context",
                "method",
                "version",
                "interpretation",
            )
        )
    bad = next(item for item in items if item["id"] == "M23_PRE_REQ_000280")
    assert "INCONSISTENT_ID_FORMAT" in {issue["code"] for issue in bad["issues"]}
    first = next(item for item in items if item["id"] == "M23_PRE_REQ_00010")
    assert check("R10", first)["status"] == "FAIL"
    assert check("R43", first)["status"] == "FAIL"
    final = next(item for item in items if item["id"] == "M23_PRE_REQ_00320")
    assert check("R18", final)["status"] == "FAIL"
    assert check("R48", final)["status"] == "PASS"


def test_source_ids_text_blanks_and_duplicates_are_retained():
    data = workbook_bytes(
        {
            "Requirements": [
                ["Requirement ID", "Content"],
                [" REQ_1 ", " text "],
                ["REQ_2", None],
                ["REQ_2", "second"],
            ]
        }
    )
    items = select_requirements(read_workbook(data, "a.xlsx"), "Requirements", "B", "A")
    assert items[0]["id"] == " REQ_1 " and items[0]["text"] == " text "
    assert items[1]["text"] == ""
    assert {issue["code"] for issue in items[1]["issues"]} >= {"BLANK_CONTENT", "DUPLICATE_ID"}
    assert "MALFORMED_ID" in {issue["code"] for issue in items[0]["issues"]}


def test_uncached_formula_text_is_preserved_as_data_and_formula_weights_are_invalid():
    data = workbook_bytes(
        {
            "Requirements": [
                ["Requirement ID", "Content"],
                ["REQ_1", '=CONCAT("The sensor", " shall display temperature.")'],
            ]
        }
    )
    items = select_requirements(read_workbook(data, "a.xlsx"), "Requirements", "B", "A")
    assert items[0]["text"] == '=CONCAT("The sensor", " shall display temperature.")'
    data = workbook_bytes({"Rules": [["Rule ID", "Description", "Weight"], ["R1", "Source meaning", "=8"]]})
    with pytest.raises(WorkbookError, match="invalid weight"):
        imported_rules(read_workbook(data, "a.xlsx"))


def test_mathematical_inequalities_are_not_placeholder_tags():
    for value in (
        "The controller shall maintain x < 5 and y > 2.",
        "The controller shall maintain x<y and y>2.",
    ):
        assert check("R43", value)["status"] == "PASS"
        assert check("R42", value)["status"] == "PASS"
    assert (
        check("R43", "The <system_name> shall provide the response.")["reason_code"]
        == "UNRESOLVED_PLACEHOLDER"
    )


def test_tied_id_formats_are_not_invented_as_a_predominant_convention():
    data = workbook_bytes(
        {"Requirements": [["Requirement ID", "Content"], ["REQ_1", "one"], ["REQ_01", "two"]]}
    )
    items = select_requirements(read_workbook(data, "a.xlsx"), "Requirements", "B", "A")
    assert not any(issue["code"] == "INCONSISTENT_ID_FORMAT" for item in items for issue in item["issues"])


@pytest.mark.parametrize("rule,weight", [("R1", -1), ("R1", True), ("R1", "8"), ("R0", 1), (" R1", 1)])
def test_invalid_source_rules_block_without_repair(rule, weight):
    data = workbook_bytes({"Rules": [["Rule ID", "Description", "Weight"], [rule, "exact source", weight]]})
    with pytest.raises(WorkbookError):
        imported_rules(read_workbook(data, "a.xlsx"))


def test_changed_rule_description_is_not_evaluated_using_old_meaning():
    rule = {**CANONICAL["R43"], "description": "A new project meaning"}
    spec = build_catalogue([rule])[0]
    assert spec["method"] == "unsupported"
    assert deterministic_check(requirement("The system shall work."), spec)["status"] == "UNKNOWN"


def test_sentence_abbreviations_decimals_and_reference_conflict():
    assert sentence_count("The room shall be 3.5 m high, e.g. at the entrance.") == 1
    value = "The room shall update. The software shall track production."
    assert check("R18", value)["status"] == "FAIL"
    assert check("R48", value)["status"] == "PASS"
    assert check("R48", value + " Logs shall be retained.")["status"] == "FAIL"


def test_valid_technical_units_and_special_character_evidence():
    value = "The floor shall support 250 kg/m² at 25°C and 80%."
    assert check("R17", value)["status"] == "PASS"
    assert check("R42", value)["status"] == "PASS"
    assert check("R17", "The system shall open and/or close.")["status"] == "FAIL"
    assert check("R42", "The system shall work 🚀.")["status"] == "FAIL"
    assert check("R42", "The system shall work 🚀.", policy={"allowed_symbols": ".🚀"})["status"] == "PASS"


def test_templates_strict_alternatives_and_zero_weight_conditional_checks():
    value = "When the alarm starts, the controller shall close the door."
    assert template_candidates(value)["when"]
    assert check("R43", value)["status"] == "FAIL"
    assert check("R43", value, policy={"templates": "alternatives"})["status"] == "PASS"
    assert check("R44", value)["status"] == "PASS"
    assert check("R45", value)["status"] == "NOT_APPLICABLE"
    assert check("R44", "When alarm, shall .")["status"] == "FAIL"
    assert check("R43", "The <system name> shall work.")["reason_code"] == "UNRESOLVED_PLACEHOLDER"


def test_missing_vs_complete_empty_references():
    assert not prepare_context()["classifications"]["supplied"]
    complete = {"classifications": {"complete": True, "content": {}}}
    assert prepare_context(complete)["classifications"]["supplied"]
    assert check("R29", "The system shall work.")["status"] == "UNKNOWN"
    assert check("R29", "The system shall work.", context=complete)["status"] == "FAIL"
    assert check("R39", "The system shall work.")["status"] == "UNKNOWN"
    assert check("R25", "The system shall work.") is None
    assert (
        check("R25", "The system shall work.", context={"headings": {"complete": True, "content": []}})[
            "status"
        ]
        == "NOT_APPLICABLE"
    )


@pytest.mark.parametrize(
    "value",
    [
        {"glossary": {"content": "x", "complete": "true"}},
        {"glossary": {"content": "x", "supplied": "false"}},
        {"glossary": {"content": None, "complete": True, "supplied": False}},
        {"acronyms": "one", "acronym_definitions": "two"},
        {"unrecognized_reference": "content"},
    ],
)
def test_context_metadata_does_not_silently_repair_or_drop_inputs(value):
    with pytest.raises(ValueError):
        prepare_context(value)


def test_units_are_not_acronyms_requiring_an_approval_reference():
    target = requirement("The controller shall store 1 GB per 20 MS interval.")
    assert acronym_candidates(target["text"]) == []
    assert check("R37", target)["status"] == "NOT_APPLICABLE"
    spec = build_catalogue([CANONICAL["R38"]])[0]
    assert context_guard(target, spec, {}, {"status": "PASS"})["status"] == "PASS"


def test_qualitative_targets_and_unnamed_standards_need_semantic_assessment():
    target = requirement(
        "The Preview room ventilation shall be silent with uniform air distribution in accordance with standards.",
        id="M23_PRE_REQ_00200",
    )
    assert check("R7", target) is None  # Source examples are not an exhaustive list.
    assert check("R34", target) is None
    assert "invented acceptance threshold" in CANONICAL["R34"]["exceptions"]


@pytest.mark.parametrize("rule_id", ["R23", "R25", "R31", "R15"])
def test_context_guard_retains_applicability_but_routes_unsupported_conclusions(rule_id):
    spec = build_catalogue([CANONICAL[rule_id]])[0]
    target = requirement("The controller shall handle a state transition.")
    for status in ("PASS", "FAIL"):
        guarded = context_guard(target, spec, {}, {"status": status})
        assert guarded["status"] == "UNKNOWN"
        assert guarded["missing_context"]
    assert context_guard(target, spec, {}, {"status": "NOT_APPLICABLE"})["status"] == "NOT_APPLICABLE"


def test_design_rationale_absence_is_distinct_from_a_complete_empty_inventory():
    target = requirement("The controller shall use a dedicated FPGA for isolation.")
    spec = build_catalogue([CANONICAL["R31"]])[0]
    assert (
        context_guard(target, spec, {}, {"status": "FAIL", "raw_model_status": "FAIL"})["status"] == "UNKNOWN"
    )
    complete = {"design_rationale": {"complete": True, "content": {}}}
    assert context_guard(target, spec, complete, {"status": "FAIL"})["status"] == "FAIL"
    assert (
        context_guard(target, spec, complete, {"status": "PASS", "raw_model_status": "PASS"})["status"]
        == "UNKNOWN"
    )
    assert context_guard(target, spec, {}, {"status": "NOT_APPLICABLE"})["status"] == "NOT_APPLICABLE"


@pytest.mark.parametrize("rule_id", ["R30", "R36", "R37", "R40", "R41"])
def test_comparison_rules_are_unresolved_in_isolated_assessment(rule_id):
    target = requirement("The CPU shall display the temperature.")
    context = {key: {"content": "Complete project reference.", "complete": True} for key in prepare_context()}
    result = check(rule_id, target, context=context)
    assert result["status"] == "UNKNOWN"
    assert result["reason_code"] == "REQUIREMENT_ISOLATION"
    assert result["evidence"] == []
