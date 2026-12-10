"""Import, storage and API boundary tests for the four-status contract."""

import time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook as ExcelWorkbook

from src import main, reports
from src.workbooks import WorkbookError, imported_rules, read_workbook, select_requirements


def excel_bytes(sheets):
    book = ExcelWorkbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


@pytest.fixture
def data():
    return excel_bytes(
        {
            "Rules": [["Rule ID", "Description", "Weight"], ["R1", "Use active voice.", 10]],
            "Requirements": [
                ["Cover title"],
                ["Requirement ID", "Content", "Type"],
                ["REQ-1", "The screen shall display the current time.", "Requirement"],
                ["REQ-1", "The screen shall display an alarm.", "Requirement"],
                ["HEAD-1", "User interface", "Heading"],
                [None, "The screen shall refresh every 5 seconds.", "Requirement"],
                ["EMPTY", None, "Requirement"],
            ],
        }
    )


def test_import_preserves_blank_content_blank_ids_and_duplicates(data):
    workbook = read_workbook(data, "C:\\fakepath\\requirements.xlsx")
    description = workbook.describe("test")
    assert description["filename"] == "requirements.xlsx"
    assert description["suggested_sheet"] == "Requirements"
    requirements = select_requirements(workbook, "Requirements", "B", "A", "C")
    assert [r["row"] for r in requirements] == [3, 4, 6, 7]
    assert [r["id"] for r in requirements] == ["REQ-1", "REQ-1", "", "EMPTY"]
    assert requirements[-1]["text"] == ""
    assert any(i["code"] == "BLANK_CONTENT" for i in requirements[-1]["issues"])
    assert any(i["code"] == "DUPLICATE_ID" for i in requirements[0]["issues"])


def test_import_does_not_strip_source_values():
    data = excel_bytes({"Requirements": [["Requirement ID", "Content"], [" REQ-1 ", "  Original text.  "]]})
    rows = select_requirements(read_workbook(data, "a.xlsx"), "Requirements", "B", "A")
    assert rows[0]["id"] == " REQ-1 "
    assert rows[0]["text"] == "  Original text.  "


def test_reference_fixture_and_malformed_id_are_retained():
    path = main.ROOT / "inputs" / "requirements_rules.xlsx"
    workbook = read_workbook(path.read_bytes(), path.name)
    rules = imported_rules(workbook)
    requirements = select_requirements(workbook, "Requirements", "B", "A")
    assert (len(requirements), len(rules), sum(r["weight"] for r in rules)) == (32, 48, 311)
    odd = next(r for r in requirements if r["id"] == "M23_PRE_REQ_000280")
    assert any(i["code"] == "INCONSISTENT_ID_FORMAT" for i in odd["issues"])


def test_unreadable_upload_and_invalid_column_fail_explicitly(data):
    with pytest.raises(WorkbookError, match=".xlsx"):
        read_workbook(data, "wrong.xls")
    with pytest.raises(WorkbookError, match="could not be read"):
        read_workbook(b"not an Excel archive", "wrong.xlsx")
    with pytest.raises(WorkbookError, match="valid columns"):
        select_requirements(read_workbook(data, "a.xlsx"), "Requirements", "Z")


@pytest.mark.parametrize(
    "row",
    [["bad id", "Description", 1], ["R1", "Description", -1], ["R1", "Description", "8"], ["R1", "", 8]],
)
def test_invalid_rules_are_reported_without_repair(row):
    data = excel_bytes(
        {"Rules": [["Rule ID", "Description", "Weight"], row], "Requirements": [["Content"], ["test"]]}
    )
    try:
        workbook = read_workbook(data, "a.xlsx")
    except WorkbookError:
        return
    with pytest.raises(WorkbookError):
        imported_rules(workbook)


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("SCORING_PROVIDER", "jev")
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setattr(main, "store", main.Store())
    monkeypatch.setattr(main, "REPORTS_DIR", tmp_path / "reports")
    with TestClient(main.app) as client:
        yield client


def upload(api, data):
    response = api.post("/api/workbooks", files={"file": ("requirements.xlsx", data)})
    assert response.status_code == 200, response.text
    return {
        "workbook_id": response.json()["workbook_id"],
        "sheet_name": "Requirements",
        "text_column": "B",
        "id_column": "A",
        "type_column": "C",
    }


def wait_for_review(api, review_id, predicate=None):
    predicate = predicate or (lambda job: job["status"] not in {"queued", "running"})
    for _ in range(300):
        job = api.get(f"/api/reviews/{review_id}").json()
        if predicate(job):
            return job
        time.sleep(0.01)
    pytest.fail("The review did not reach its expected state.")


def test_upload_does_not_require_cloud_key_but_jev_run_does(api, data):
    selection = upload(api, data)
    assert api.get("/api/config").json()["configured"] is False
    response = api.post("/api/reviews", json=selection)
    assert response.status_code == 503
    assert "TYPESAFE_API_KEY" in response.json()["detail"]


def test_large_upload_rejected_before_multipart_parsing(api):
    response = api.post(
        "/api/workbooks",
        content=b"small",
        headers={"Content-Length": "20000000", "Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 413


def test_config_exposes_no_api_key_and_local_provider_needs_no_key(api):
    response = api.get("/api/config?provider=ollama")
    assert response.status_code == 200
    assert response.json()["configured"] is True
    assert "api_key" not in response.text
    assert response.json()["uncertainty_defaults"]["validation_status"] == "unvalidated"
    assert api.get("/api/config?provider=unsupported").status_code == 422


def test_server_override_rejects_credentials_and_jev_endpoint_override(api):
    response = api.post(
        "/api/providers/test", json={"provider": "ollama", "base_url": "http://name:secret@localhost:11434"}
    )
    assert response.status_code == 400
    response = api.post("/api/providers/test", json={"provider": "jev", "base_url": "http://example.test"})
    assert response.status_code == 400


def test_csv_formula_protection():
    assert reports.safe_csv(' =HYPERLINK("example")').startswith("'")
    assert reports.safe_csv("@SUM(A1)").startswith("'")
    assert reports.safe_csv("normal text") == "normal text"


def test_expired_workbook_is_explicit_not_a_new_job(api):
    response = api.post(
        "/api/previews", json={"workbook_id": "missing", "sheet_name": "Requirements", "text_column": "B"}
    )
    assert response.status_code == 404
