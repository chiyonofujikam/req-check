"""Mocked web integration: shared engine, native choices, partial runs and exports."""

import asyncio
import time
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from src import main, reports, scoring
from src.decisions import MODEL_STATUSES
from src.providers import ProviderError
from src.tests.rule_fixtures import CANONICAL
from src.tests.test_backend import excel_bytes, wait_for_review


def answer(status="PASS"):
    return {
        "type": "choice",
        "choice": status,
        "confidence": 1,
        "probabilities": {key: int(key == status) for key in MODEL_STATUSES},
    }


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("SCORING_PROVIDER", "jev")
    monkeypatch.setenv("TYPESAFE_API_KEY", "TEST-SERVER-SECRET")
    monkeypatch.setattr(main, "store", main.Store())
    monkeypatch.setattr(main, "REPORTS_DIR", tmp_path / "reports")

    async def checkpoint(job):
        (tmp_path / f"{job['id']}.json").write_bytes(reports.export_json(job))

    monkeypatch.setattr(main, "save_checkpoint", checkpoint)
    rule_ids = ["R1", "R12", "R13", "R14", "R44"]
    data = excel_bytes(
        {
            "Requirements": [
                ["Requirement ID", "Content"],
                ["REQ-1", "The screen shall display the time."],
                ["REQ-2", "The screen shall display the date."],
            ],
            "Rules": [
                ["Rule ID", "Description", "Weight"],
                *[[key, CANONICAL[key]["description"], CANONICAL[key]["weight"]] for key in rule_ids],
            ],
        }
    )
    calls = []
    mode = {"value": "PASS"}

    class MockProvider:
        def __init__(self, settings):
            self.settings = settings
            self.id, self.name, self.model = settings.id, settings.name, settings.model

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def check_connection(self):
            if mode["value"] == "comparison_connection_error" and self.id == "ollama":
                raise ProviderError("Ollama decision endpoint is unavailable after connection testing.")
            return {"provider": self.id, "model": self.model, "status": "ok", "smoke_test": "mock"}

        async def assess(self, *, state, questions):
            calls.append({"provider": self.id, "state": state, "questions": questions})
            if mode["value"] == "slow" and state["target"]["id"] == "REQ-2":
                await asyncio.sleep(3600)
            if mode["value"] == "bad":
                return {"model": "mock-actual", "answers": {}}
            choice = (
                "FAIL"
                if mode["value"] == "compare" and self.id == "ollama"
                else mode["value"]
                if mode["value"] in MODEL_STATUSES
                else "PASS"
            )
            return {"model": "mock-actual", "answers": {key: answer(choice) for key in questions}}

    monkeypatch.setattr(main, "create_provider", lambda settings: MockProvider(settings))
    with TestClient(main.app) as client:
        uploaded = client.post("/api/workbooks", files={"file": ("requirements.xlsx", data)})
        assert uploaded.status_code == 200
        selection = {
            "workbook_id": uploaded.json()["workbook_id"],
            "sheet_name": "Requirements",
            "text_column": "B",
            "id_column": "A",
            "provider": "jev",
        }
        yield client, selection, calls, mode, tmp_path


def test_preview_uses_imported_rules_and_shared_choice_questions_without_calling_model(setup):
    client, selection, calls, _, _ = setup
    response = client.post(
        "/api/previews",
        json={
            **selection,
            "requirement_index": 1,
            "policy": {"grammar": "consolidated", "grammar_group_weight": 9, "templates": "alternatives"},
        },
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["requirement"]["id"] == "REQ-2"
    assert not calls
    assert preview["rules_source"] == "uploaded workbook Rules sheet"
    assert preview["metadata"]["policy"]["grammar_group_weight"] == 9
    questions = {
        key: question for request in preview["requests"] for key, question in request["questions"].items()
    }
    assert "R1" in questions and "R12" in questions
    assert "R13" not in questions and "R14" not in questions
    assert all(
        q["type"] == "choice" and set(q["criteria"]) == {"PASS", "FAIL", "NOT_APPLICABLE"}
        for q in questions.values()
    )
    assert all(set(q) == {"type", "criteria"} for q in questions.values())


def test_web_uses_shared_evaluator_and_all_exports_retain_statuses_policy_and_actual_model(setup):
    client, selection, calls, mode, directory = setup
    mode["value"] = "FAIL"
    response = client.post("/api/reviews", json=selection)
    assert response.status_code == 202, response.text
    job = wait_for_review(client, response.json()["id"])
    assert job["status"] == "completed"
    assert job["completed"] == job["total"] == 2
    assert all(len(result["rules"]) == 5 for result in job["results"])
    assert all(result["confirmed_penalty"] > 0 for result in job["results"])
    assert all(result["cache_identity"] for result in job["results"])
    assert any(record["model"] == "mock-actual" for result in job["results"] for record in result["rules"])
    assert all(
        record["status"] in scoring.STATUSES for result in job["results"] for record in result["rules"]
    )
    assert job["report_ready"] is True
    raw = client.get(f"/api/reviews/{job['id']}/export.json")
    assert raw.status_code == 200
    saved = raw.json()
    assert saved["metadata"]["policy"]["templates"] == "strict"
    assert "TEST-SERVER-SECRET" not in raw.text and "api_key" not in raw.text
    csv = client.get(f"/api/reviews/{job['id']}/export")
    assert csv.status_code == 200 and "applied_penalty" in csv.text and "raw_model_status" in csv.text
    xlsx = client.get(f"/api/reviews/{job['id']}/export.xlsx")
    assert xlsx.status_code == 200
    book = load_workbook(BytesIO(xlsx.content))
    assert {"Summary", "Checks", "Rules", "Run"} <= set(book.sheetnames)
    assert book.sheetnames[0] == "Requirement matrix"
    matrix = book["Requirement matrix"]
    headers = [cell.value for cell in matrix[1]]
    assert headers == [
        "Requirement ID",
        "Requirement text",
        "Source sheet",
        "Source row",
        *[rule["id"] for rule in job["rules"]],
    ]
    assert matrix.max_row == job["total"] + 1
    for row, result in enumerate(job["results"], 2):
        assert [matrix.cell(row, column).value for column in range(1, 5)] == [
            result["id"],
            result["text"],
            result["sheet"],
            result["row"],
        ]
        for record in result["rules"]:
            cell = matrix.cell(row, headers.index(record["rule_id"]) + 1)
            assert f"Result: {record['status']}" in cell.value.split("\n")
            applied = next(line for line in cell.value.split("\n") if line.startswith("Applied weight: "))
            assert float(applied.removeprefix("Applied weight: ")) == record["applied_penalty"]
            assert cell.alignment.wrap_text is True
    assert book["Checks"].max_row == 11
    assert all(cell.data_type != "f" for sheet in book for row in sheet for cell in row)
    book.close()
    assert (directory / f"{job['id']}.json").exists()


def test_failed_native_responses_are_unresolved_and_retry_preserves_completed_checks(setup):
    client, selection, calls, mode, _ = setup
    mode["value"] = "bad"
    created = client.post("/api/reviews", json=selection).json()
    job = wait_for_review(client, created["id"])
    assert job["status"] == "completed"
    assert all(result["unresolved_count"] > 0 for result in job["results"])
    assert all(
        record["applied_penalty"] is None
        for result in job["results"]
        for record in result["rules"]
        if record["status"] == "UNKNOWN"
    )
    mode["value"] = "PASS"
    response = client.post(f"/api/reviews/{job['id']}/retry", json={})
    assert response.status_code == 202
    retried = wait_for_review(client, job["id"])
    assert all(result["unresolved_count"] == 0 for result in retried["results"])
    count = len(calls)
    client.post(f"/api/reviews/{job['id']}/retry", json={})
    wait_for_review(client, job["id"])
    assert len(calls) == count


def test_cancellation_keeps_exact_rule_coverage_and_can_resume_pending_rows(setup):
    client, selection, calls, mode, _ = setup
    mode["value"] = "slow"
    created = client.post("/api/reviews", json=selection).json()
    wait_for_review(client, created["id"], lambda job: job["completed"] >= 1)
    cancelled = client.post(f"/api/reviews/{created['id']}/cancel", json={}).json()
    assert cancelled["status"] == "cancelled"
    assert len(cancelled["results"]) == 2
    assert all(len(result["rules"]) == 5 for result in cancelled["results"])
    assert any(result["evaluation_incomplete"] for result in cancelled["results"])
    assert cancelled["report_ready"] is True
    book = load_workbook(BytesIO(client.get(f"/api/reviews/{created['id']}/export.xlsx").content))
    matrix = book["Requirement matrix"]
    assert matrix.max_row == 3 and matrix.max_column == 9
    assert [matrix.cell(row, 1).value for row in (2, 3)] == ["REQ-1", "REQ-2"]
    assert any("Result: UNKNOWN" in str(cell.value) for cell in matrix[3][4:])
    book.close()
    mode["value"] = "PASS"
    client.post(f"/api/reviews/{created['id']}/retry", json={})
    retried = wait_for_review(client, created["id"])
    assert all(result["unresolved_count"] == 0 for result in retried["results"])


def test_provider_comparison_uses_same_data_and_reports_disagreements(setup):
    client, selection, calls, mode, _ = setup
    mode["value"] = "compare"
    created = client.post("/api/reviews", json={**selection, "compare": True}).json()
    job = wait_for_review(client, created["id"])
    assert len(job["comparison_results"]) == 2
    assert len(job["comparison"]) == 2
    assert any(row["disagreements"] for row in job["comparison"])
    left = next(call for call in calls if call["provider"] == "jev")
    right = next(call for call in calls if call["provider"] == "ollama")
    assert left["state"] == right["state"]
    assert left["questions"] == right["questions"]
    assert all(row["right_penalty"] > row["left_penalty"] for row in job["comparison"])


def test_comparison_connection_failure_records_errors_and_exports_unresolved_decisions(setup):
    client, selection, calls, mode, _ = setup
    mode["value"] = "comparison_connection_error"
    created = client.post("/api/reviews", json={**selection, "compare": True}).json()
    job = wait_for_review(client, created["id"])
    assert job["status"] == "completed"
    assert "decision endpoint is unavailable" in job["comparison_error"]
    assert job["comparison_completed"] == 2
    assert len(job["comparison_results"]) == 2
    assert len(job["comparison"]) == 2
    for result in job["comparison_results"]:
        assert len(result["rules"]) == 5
        model_records = [record for record in result["rules"] if record["evaluation_source"] == "model"]
        assert model_records
        assert all(
            record["status"] == "UNKNOWN" and record["applied_penalty"] is None for record in model_records
        )
        assert all(
            "decision endpoint is unavailable" in record["technical_error"] for record in model_records
        )
        assert (
            next(record for record in result["rules"] if record["rule_id"] == "R44")["status"]
            == "NOT_APPLICABLE"
        )
    assert all(row["right_unresolved"] > row["left_unresolved"] for row in job["comparison"])
    assert all(
        any(item["right_status"] == "UNKNOWN" for item in row["disagreements"]) for row in job["comparison"]
    )
    assert not any(call["provider"] == "ollama" for call in calls)
    exported = client.get(f"/api/reviews/{job['id']}/export.json").json()
    assert exported["comparison_error"] == job["comparison_error"]
    assert exported["comparison_results"][0]["rules"][0]["technical_error"]
    csv = client.get(f"/api/reviews/{job['id']}/export").text
    assert "decision endpoint is unavailable" in csv
    book = load_workbook(BytesIO(client.get(f"/api/reviews/{job['id']}/export.xlsx").content))
    sheet = book["Comparison checks"]
    headers = [cell.value for cell in sheet[1]]
    error_column = headers.index("technical_error") + 1
    assert any(
        "decision endpoint is unavailable" in str(sheet.cell(row, error_column).value)
        for row in range(2, sheet.max_row + 1)
    )
    book.close()


def test_connection_test_and_active_retry_rejection(setup):
    client, selection, _, mode, _ = setup
    assert client.post("/api/providers/test", json={"provider": "jev"}).json()["smoke_test"] == "mock"
    mode["value"] = "slow"
    created = client.post("/api/reviews", json=selection).json()
    wait_for_review(client, created["id"], lambda job: job["status"] == "running")
    assert client.post(f"/api/reviews/{created['id']}/retry", json={}).status_code == 409
    client.post(f"/api/reviews/{created['id']}/cancel", json={})


def test_report_failure_does_not_remove_results_or_expose_storage_secrets(setup, monkeypatch):
    client, selection, _, _, _ = setup

    def fail(*args):
        raise OSError("SECRET storage path")

    monkeypatch.setattr(reports, "save_report", fail)
    created = client.post("/api/reviews", json=selection).json()
    job = wait_for_review(client, created["id"])
    assert job["status"] == "completed"
    assert job["report_ready"] is False
    assert job["results"] and job["export_error"] and "SECRET" not in job["export_error"]
    assert client.get(f"/api/reviews/{job['id']}/export.json").status_code == 200


def test_review_capacity_is_bounded_before_launch(setup):
    client, selection, _, _, _ = setup
    for i in range(main.MAX_ACTIVE_REVIEWS):
        main.store.reviews[f"busy{i}"] = (time.monotonic(), {"status": "running"})
    assert client.post("/api/reviews", json=selection).status_code == 429
