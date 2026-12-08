import asyncio
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import time

from fastapi.testclient import TestClient
from openpyxl import Workbook as ExcelWorkbook, load_workbook
import pytest

from src import main, reports, scoring
from src.workbooks import WorkbookError, load_rules, read_workbook, select_requirements


def excel_bytes(sheets):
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


@pytest.fixture
def data():
    return excel_bytes({
        "Rules": [["Rule ID", "Description", "Weight"], ["R1", "Use active voice.", 10]],
        "Requirements": [["Cover title"], ["Requirement ID", "Content", "Type"],
                         ["REQ-1", "The screen shall display the current time.", "Requirement"],
                         ["REQ-1", "The screen shall display an alarm.", "Requirement"],
                         ["HEAD-1", "User interface", "Heading"],
                         [None, "The screen shall refresh every 5 seconds.", "Requirement"],
                         ["EMPTY", None, "Requirement"]],
    })


def test_detects_requirement_sheet_and_preserves_duplicate_ids_by_row(data):
    workbook = read_workbook(data, "C:\\fakepath\\requirements.xlsx")
    description = workbook.describe("test")
    assert description["filename"] == "requirements.xlsx"
    assert description["suggested_sheet"] == "Requirements"
    sheet = description["sheets"][1]
    assert sheet["suggested_text_column"] == "B"
    assert sheet["suggested_id_column"] == "A"
    assert sheet["suggested_type_column"] == "C"
    selected = select_requirements(workbook, "Requirements", "B", "A", "C")
    assert [item["row"] for item in selected] == [3, 4, 6]
    assert [item["id"] for item in selected] == ["REQ-1", "REQ-1", "Row 6"]
    assert len(select_requirements(workbook, "Requirements", "B", "A")) == 4


def test_real_rules_and_sample_can_be_read():
    rules = load_rules(main.ROOT / "misc" / "rules.xlsx")
    assert rules and all(rule["weight"] >= 0 for rule in rules)
    assert sum(rule["weight"] for rule in rules) > 0
    assert len({rule["id"] for rule in rules}) == len(rules)
    path = main.sample_path()
    if path is not None:
        workbook = read_workbook(path.read_bytes(), path.name)
        sheet = next(s for s in workbook.sheets if s.name == workbook.describe("sample")["suggested_sheet"])
        selected = select_requirements(workbook, sheet.name, sheet.text_column, sheet.id_column, sheet.type_column)
        assert selected
        assert all(item["text"] and item["id"] for item in selected)


def test_rejects_unreadable_or_unsupported_uploads(data):
    with pytest.raises(WorkbookError, match=".xlsx"):
        read_workbook(data, "wrong.xls")
    with pytest.raises(WorkbookError, match="could not be read"):
        read_workbook(b"not an Excel archive", "wrong.xlsx")
    with pytest.raises(WorkbookError, match="valid columns"):
        select_requirements(read_workbook(data, "a.xlsx"), "Requirements", "Z")


def rule_file(rows):
    class InMemoryRuleFile:
        name = "rules.xlsx"
        def read_bytes(self):
            return excel_bytes({"Rules": [["Rule ID", "Description", "Weight"], *rows]})
    return InMemoryRuleFile()


def test_invalid_rule_weights_fail_without_silent_defaults():
    with pytest.raises(WorkbookError, match="nonnegative weight"):
        load_rules(rule_file([["R1", "Active voice", -1]]))


def test_zero_weight_rules_are_retained_but_need_a_positive_total():
    rules = load_rules(rule_file([["R1", "Active voice", 0], ["R2", "Units", 10]]))
    assert rules[0]["weight"] == 0
    assert len(rules) == 2
    assert scoring.weighted_score([{"score": 1, "weight": 0}, {"score": 9, "weight": 10}]) == 9
    with pytest.raises(WorkbookError, match="At least one rule"):
        load_rules(rule_file([["R1", "Active voice", 0]]))


def test_scoring_maps_zero_based_levels_and_uses_weights():
    class Client:
        async def assess(self, **request):
            assert request["state"]["requirement"] == "Test statement"
            assert set(request["questions"]) == {"R1", "R2"}
            return {"R1": {"score": 0, "confidence": .8}, "R2": {"score": 9, "confidence": .9}}

    rules = [{"id": "R1", "description": "Rule one", "weight": 1}, {"id": "R2", "description": "Rule two", "weight": 3}]
    result = asyncio.run(scoring.score_requirement(Client(), {"id": "REQ", "text": "Test statement", "row": 1, "sheet": "S"}, rules))
    assert [r["score"] for r in result["rules"]] == [1, 10]
    assert result["score"] == 7.75


def test_scoring_shares_task_in_state_and_preserves_all_ten_criteria():
    class Client:
        async def assess(self, **request):
            assert "Assess the requirement against each supplied rule" in request["state"]["review_policy"]
            assert request["questions"]["R1"]["instructions"] == "Use active voice."
            assert request["questions"]["R2"]["instructions"] == "Use units."
            for question in request["questions"].values():
                assert question["criteria"] == scoring.CRITERIA
                assert len(question["criteria"]) == 10
            return {key: {"score": 7, "confidence": .9} for key in request["questions"]}
    rules = [{"id": "R1", "description": "Use active voice.", "weight": 1},
             {"id": "R2", "description": "Use units.", "weight": 1}]
    result = asyncio.run(scoring.score_requirement(Client(), {"text": "Test"}, rules))
    assert result["score"] == 8


def test_missing_rule_result_is_not_accepted():
    class Client:
        async def assess(self, **request):
            return {}
    with pytest.raises(scoring.ScoringError, match="coverage"):
        asyncio.run(scoring.score_requirement(Client(), {"text": "Test"}, [{"id": "R1", "description": "Rule", "weight": 1}]))


@pytest.fixture
def report_directory(monkeypatch):
    test_root = main.ROOT / ".runtime" / "test-reports"
    test_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=test_root) as directory:
        path = Path(directory)
        monkeypatch.setattr(main, "REPORTS_DIR", path)
        yield path


@pytest.fixture
def api(monkeypatch, report_directory):
    monkeypatch.setenv("SCORING_PROVIDER", "jev")
    monkeypatch.setattr(main, "store", main.Store())
    monkeypatch.setattr(main, "get_rules", lambda: [{"id": "R1", "description": "Use active voice.", "weight": 10}])
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    with TestClient(main.app) as client:
        yield client


def upload(api, data):
    response = api.post("/api/workbooks", files={"file": ("requirements.xlsx", data)})
    assert response.status_code == 200
    return {"workbook_id": response.json()["workbook_id"], "sheet_name": "Requirements", "text_column": "B", "id_column": "A", "type_column": "C"}


def test_import_works_without_key_but_scoring_is_explicitly_unavailable(api, data):
    selection = upload(api, data)
    assert api.get("/api/config").json()["configured"] is False
    response = api.post("/api/reviews", json=selection)
    assert response.status_code == 503
    assert "TYPESAFE_API_KEY" in response.json()["detail"]


def test_large_upload_is_rejected_before_multipart_parsing(api):
    response = api.post("/api/workbooks", content=b"small body", headers={"Content-Length": "20000000", "Content-Type": "application/octet-stream"})
    assert response.status_code == 413
    assert "10 MB" in response.json()["detail"]


def test_review_returns_each_source_row_and_safe_export(api, data, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-key")

    class Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def assess(self, **request):
            await asyncio.sleep(.005)
            return {"R1": {"score": 7, "confidence": .9}}

    monkeypatch.setattr(scoring, "make_client", lambda model: Client())
    created = api.post("/api/reviews", json=upload(api, data))
    assert created.status_code == 202
    review_id = created.json()["id"]
    for _ in range(100):
        review = api.get(f"/api/reviews/{review_id}").json()
        if review["status"] not in {"queued", "running"}:
            break
        time.sleep(.01)
    assert review["status"] == "completed"
    assert review["completed"] == review["total"] == 3
    assert [r["row"] for r in review["results"]] == [3, 4, 6]
    assert all(r["score"] == 8 for r in review["results"])
    assert review["report_ready"] is True
    assert review["export_error"] is None
    excel_response = api.get(f"/api/reviews/{review_id}/export.xlsx")
    assert excel_response.status_code == 200
    assert excel_response.headers["content-type"] == reports.XLSX_MEDIA_TYPE
    assert excel_response.headers["content-disposition"].endswith(f'filename="{review["report_filename"]}"')
    saved = load_workbook(BytesIO(excel_response.content))
    assert saved.sheetnames == ["Results", "Rules"]
    assert saved["Results"]["B7"].value == "REQ-1"
    assert saved["Results"]["E7"].value == 3
    assert saved["Results"]["F7"].value == 8
    assert saved["Results"]["I7"].value == 8
    assert saved["Rules"]["D7"].value == 10
    assert saved["Results"].freeze_panes == "D7"
    saved.close()
    response = api.get(f"/api/reviews/{review_id}/export")
    assert response.status_code == 200
    assert "Quality score (1-10)" in response.text
    assert "REQ-1" in response.text
    assert main.safe_csv(" =HYPERLINK(\"example\")").startswith("'")
    assert main.safe_csv("@SUM(A1)").startswith("'")
    assert main.safe_csv("normal text") == "normal text"


def test_cancellation_retains_results_and_stops_processing(api, data, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-key")

    class Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def assess(self, **request):
            await asyncio.sleep(3600)

    monkeypatch.setattr(scoring, "make_client", lambda model: Client())
    review_id = api.post("/api/reviews", json=upload(api, data)).json()["id"]
    response = api.post(f"/api/reviews/{review_id}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert api.get(f"/api/reviews/{review_id}").json()["completed"] == 0
    assert response.json()["report_ready"] is False
    assert api.get(f"/api/reviews/{review_id}/export.xlsx").status_code == 404
    assert review_id not in main.store.tasks


def test_partial_provider_failure_keeps_successes_and_does_not_invent_a_score(api, data, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-key")

    class Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def assess(self, **request):
            if "alarm" in request["state"]["requirement"]:
                raise RuntimeError("Provider error with sensitive request detail")
            return {"R1": {"score": 6.5, "confidence": .9}}

    monkeypatch.setattr(scoring, "make_client", lambda model: Client())
    review_id = api.post("/api/reviews", json=upload(api, data)).json()["id"]
    for _ in range(100):
        review = api.get(f"/api/reviews/{review_id}").json()
        if review["status"] not in {"queued", "running"}:
            break
        time.sleep(.01)
    assert review["status"] == "completed"
    assert review["completed"] == 3
    assert review["results"][1]["status"] == "failed"
    assert review["results"][1]["score"] is None
    assert "sensitive" not in review["results"][1]["error"]
    assert review["results"][0]["score"] == 7.5
    assert review["report_ready"] is True


def test_provider_errors_never_expose_raw_error_text():
    error = RuntimeError("Authorization: Bearer SECRET-TOKEN")
    assert "SECRET" not in scoring.safe_provider_error(error)


def test_provider_configuration_can_select_local_without_a_cloud_key(api, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", " kev:4b-q4_K_M ")
    response = api.get("/api/config?provider=ollama")
    assert response.status_code == 200
    metadata = response.json()
    assert metadata["provider_id"] == "ollama"
    assert metadata["provider"] == "Ollama"
    assert metadata["model"] == "kev:4b-q4_K_M"
    assert metadata["configured"] is True
    assert metadata["setup_message"] is None
    assert {provider["id"] for provider in metadata["providers"]} == {"jev", "ollama"}
    assert "api_key" not in response.text
    assert api.get("/api/config?provider=unsupported").status_code == 422


def test_local_review_uses_an_immutable_provider_and_model_snapshot(api, data, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "kev:4b-q4_K_M")
    captured = []

    class Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def assess(self, **request):
            await asyncio.sleep(.005)
            return {"R1": {"type": "score", "score": 8, "confidence": .9}}

    def factory(settings):
        captured.append(settings)
        return Client()

    monkeypatch.setattr(scoring, "make_client", factory)
    selection = {**upload(api, data), "provider": "ollama"}
    response = api.post("/api/reviews", json=selection)
    assert response.status_code == 202
    monkeypatch.setenv("OLLAMA_MODEL", "changed-after-the-review-started")
    review = wait_for_review(api, response.json()["id"])
    assert review["status"] == "completed"
    assert review["provider_id"] == captured[0].id == "ollama"
    assert review["provider"] == "Ollama"
    assert review["model"] == captured[0].model == "kev:4b-q4_K_M"
    assert captured[0].api_key == ""
    assert all(result["score"] == 9 for result in review["results"])
    saved = load_workbook(BytesIO(api.get(f"/api/reviews/{review['id']}/export.xlsx").content))
    assert "Provider: Ollama" in saved["Rules"]["B4"].value
    assert "Model: kev:4b-q4_K_M" in saved["Rules"]["B4"].value
    saved.close()


def install_provider(monkeypatch, answer):
    class Client:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def assess(self, **request):
            return await answer(request["state"]["requirement"])
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-key")
    monkeypatch.setattr(scoring, "make_client", lambda model: Client())


def wait_for_review(api, review_id, predicate=None):
    predicate = predicate or (lambda review: review["status"] not in {"queued", "running"})
    for _ in range(200):
        review = api.get(f"/api/reviews/{review_id}").json()
        if predicate(review):
            return review
        time.sleep(.01)
    pytest.fail("The review did not reach its expected state.")


def snapshot_job():
    return {
        "id": "a" * 32, "filename": "requirements.xlsx", "model": "test-model", "created_at": "2026-12-04T12:00:00Z",
        "rules": [{"id": "=R1", "description": "=Literal rule description", "weight": 0},
                  {"id": "R2", "description": "Use active voice.", "weight": 10}],
        "results": [{"id": "=Literal ID", "text": '=HYPERLINK("example")\nSecond line', "sheet": "=Sheet", "row": 2,
                     "score": 8.25, "status": "completed", "error": None,
                     "rules": [{"rule_id": "=R1", "score": 2, "weight": 0}, {"rule_id": "R2", "score": 8.25, "weight": 10}]},
                    {"id": "REQ-2", "text": "The screen shall show the time.", "sheet": "Requirements", "row": 3,
                     "score": None, "status": "failed", "error": "Provider unavailable.", "rules": []}],
    }


def test_excel_snapshot_preserves_numbers_zero_weights_failures_and_literal_text(report_directory):
    job = snapshot_job()
    path = reports.save_report(job, report_directory, "completed")
    saved = load_workbook(path)
    results = saved["Results"]
    assert results["B7"].value == "=Literal ID"
    assert results["C7"].value == job["results"][0]["text"]
    assert results["D7"].value == "=Sheet"
    assert results["I6"].value == "=R1"
    assert results["F7"].value == 8.25
    assert results["I7"].value == 2
    assert results["J7"].value == 8.25
    assert results["F8"].value is None
    assert results["I8"].value is None
    assert results["J8"].value is None
    assert results["G8"].value == "failed"
    assert results["H8"].value == "Provider unavailable."
    assert saved["Rules"]["D7"].value == 0
    assert saved["Rules"]["D8"].value == 10
    assert all(cell.data_type != "f" for sheet in saved for row in sheet for cell in row)
    assert saved.calculation.calcMode == "autoNoTable"
    saved.close()
    assert list(report_directory.glob(".*.xlsx")) == []


def test_excel_download_survives_review_expiry_and_rejects_invalid_ids(api, report_directory):
    job = snapshot_job()
    reports.save_report(job, report_directory, "completed")
    main.store.reviews.clear()
    response = api.get(f"/api/reviews/{job['id']}/export.xlsx")
    assert response.status_code == 200
    assert response.content[:2] == b"PK"
    assert api.get("/api/reviews/not-a-review-id/export.xlsx").status_code == 404
    assert api.get(f"/api/reviews/{'b' * 32}/export.xlsx").status_code == 404
    with pytest.raises(ValueError):
        reports.report_path(report_directory, "../outside")


def test_report_is_saved_before_review_becomes_completed(api, data, monkeypatch, report_directory):
    async def answer(text):
        return {"R1": {"score": 7, "confidence": .9}}
    install_provider(monkeypatch, answer)
    entered = threading.Event()
    release = threading.Event()
    original_save = reports.save_report

    def paused_save(job, directory, status):
        entered.set()
        if not release.wait(2):
            raise RuntimeError("Test save was not released.")
        return original_save(job, directory, status)

    monkeypatch.setattr(reports, "save_report", paused_save)
    review_id = api.post("/api/reviews", json=upload(api, data)).json()["id"]
    try:
        assert entered.wait(1)
        review = api.get(f"/api/reviews/{review_id}").json()
        assert review["status"] == "running"
        assert review["report_saving"] is True
        assert review["report_ready"] is False
        assert not reports.report_path(report_directory, review_id).exists()
    finally:
        release.set()
    review = wait_for_review(api, review_id)
    assert review["status"] == "completed"
    assert review["report_ready"] is True
    assert reports.report_path(report_directory, review_id).is_file()


def test_report_save_failure_preserves_successful_scores(api, data, monkeypatch):
    async def answer(text):
        return {"R1": {"score": 7, "confidence": .9}}
    install_provider(monkeypatch, answer)

    def fail_save(*args):
        raise OSError("Sensitive storage detail SECRET")
    monkeypatch.setattr(reports, "save_report", fail_save)
    review_id = api.post("/api/reviews", json=upload(api, data)).json()["id"]
    review = wait_for_review(api, review_id)
    assert review["status"] == "completed"
    assert all(result["score"] == 8 for result in review["results"])
    assert review["report_ready"] is False
    assert review["export_error"] and "SECRET" not in review["export_error"]
    assert api.get(f"/api/reviews/{review_id}/export.xlsx").status_code == 404


def test_cancelled_review_saves_completed_rows(api, data, monkeypatch):
    async def answer(text):
        if "current time" in text:
            return {"R1": {"score": 7, "confidence": .9}}
        await asyncio.sleep(3600)
    install_provider(monkeypatch, answer)
    review_id = api.post("/api/reviews", json=upload(api, data)).json()["id"]
    wait_for_review(api, review_id, lambda review: review["completed"] == 1)
    review = api.post(f"/api/reviews/{review_id}/cancel").json()
    assert review["status"] == "cancelled"
    assert review["report_ready"] is True
    saved = load_workbook(BytesIO(api.get(f"/api/reviews/{review_id}/export.xlsx").content))
    assert saved["Results"].max_row == 7
    assert saved["Results"]["F7"].value == 8
    saved.close()


def test_all_failed_requirements_still_receive_an_excel_report(api, data, monkeypatch):
    async def answer(text):
        raise RuntimeError("Provider failed.")
    install_provider(monkeypatch, answer)
    review_id = api.post("/api/reviews", json=upload(api, data)).json()["id"]
    review = wait_for_review(api, review_id)
    assert review["status"] == "failed"
    assert review["report_ready"] is True
    saved = load_workbook(BytesIO(api.get(f"/api/reviews/{review_id}/export.xlsx").content))
    assert saved["Results"].max_row == 9
    assert all(saved["Results"].cell(row, 6).value is None for row in (7, 8, 9))
    assert all(saved["Results"].cell(row, 7).value == "failed" for row in (7, 8, 9))
    saved.close()
