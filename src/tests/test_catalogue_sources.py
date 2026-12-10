"""The Excel workbook supplies rules; internal specifications supply evaluation behavior."""

import importlib
from pathlib import Path

from src import catalogue
from src.checks import deterministic_check
from src.tests.rule_fixtures import CANONICAL
from src.tests.test_catalogue_checks import workbook_bytes
from src.workbooks import imported_rules, read_workbook


def test_catalogue_import_and_build_require_no_json_rule_file(monkeypatch):
    original = Path.read_text

    def forbid_json(path, *args, **kwargs):
        if path.suffix.lower() == ".json":
            raise AssertionError("A JSON rule file must not be required to load Excel rules.")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", forbid_json)
    loaded = importlib.reload(catalogue)
    source = {key: CANONICAL["R1"][key] for key in ("id", "description", "weight")}
    generated = loaded.build_catalogue([source])
    assert generated[0]["description"] == source["description"]
    assert generated[0]["supported"] is True


def test_catalogue_uses_only_imported_excel_rows_and_their_current_weights():
    original = CANONICAL["R1"]
    data = workbook_bytes(
        {
            "Rules": [
                ["Rule ID", "Description", "Weight"],
                ["R1", original["description"], 321],
                ["R999", "Project rule supplied only in this workbook.", 0],
            ]
        }
    )
    source = imported_rules(read_workbook(data, "project.xlsx"))
    generated = catalogue.build_catalogue(source)
    assert [item["id"] for item in generated] == ["R1", "R999"]
    assert generated[0]["weight"] == 321 and generated[0]["supported"] is True
    assert generated[1]["description"] == "Project rule supplied only in this workbook."
    assert generated[1]["weight"] == 0 and generated[1]["method"] == "unsupported"
    assert (
        deterministic_check({"id": "REQ_1", "text": "The system shall work."}, generated[1])["status"]
        == "UNKNOWN"
    )


def test_changed_excel_meaning_retains_source_text_without_reusing_stale_specification():
    changed = " " + CANONICAL["R43"]["description"] + " Additional project condition. "
    data = workbook_bytes({"Rules": [["Rule ID", "Description", "Weight"], ["R43", changed, 17]]})
    source = imported_rules(read_workbook(data, "changed.xlsx"))
    generated = catalogue.build_catalogue(source)[0]
    assert generated["description"] == changed
    assert generated["weight"] == 17
    assert generated["supported"] is False and generated["method"] == "unsupported"
    assert (
        deterministic_check({"id": "REQ_1", "text": "The system shall work."}, generated)["status"]
        == "UNKNOWN"
    )
