"""Offline verification: no model is downloaded and no GPU/network is used."""

from copy import deepcopy
import json
from pathlib import Path
import sys

import httpx
from openpyxl import load_workbook
import pytest

COLLAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(COLLAB))
import reqcheck_colab as engine


RULES = [{"id": "R1", "description": "Use active voice.", "weight": 0},
         {"id": "R2", "description": "Use units.", "weight": 10}]
REQUIREMENTS = [{"id": "REQ", "text": "The screen shall refresh every 5 seconds.", "sheet": "Requirements", "row": 2},
                {"id": "REQ", "text": "The screen shall show time.", "sheet": "Requirements", "row": 3}]


def response(request, score=4.25):
    payload = json.loads(request.content)
    return httpx.Response(200, json={"model": payload["model"], "answers": {
        key: {"type": "score", "score": score, "confidence": .9} for key in payload["questions"]},
        "usage": {"input_tokens": 99}})


def test_run_preserves_weights_native_scores_and_exact_trace(tmp_path):
    sent = []
    def handler(request):
        assert request.url.path == "/v1/systemone"
        sent.append(json.loads(request.content))
        return response(request)
    result = engine.run_review(REQUIREMENTS, RULES, "nimble:9b-q8_0", tmp_path,
                               filename="provided.xlsx", model_digest="sha256:first", transport=httpx.MockTransport(handler))
    assert result["status"] == "completed" and result["completed"] == 2
    assert all(item["score"] == 5.25 for item in result["results"])
    assert all([rule["weight"] for rule in item["rules"]] == [0, 10] for item in result["results"])
    assert [item["row"] for item in result["results"]] == [2, 3]
    events = [json.loads(line) for line in Path(result["calls_path"]).read_text().splitlines()]
    assert events[0]["event"] == "request" and events[0]["json"] == sent[0]
    assert events[1]["event"] == "response" and events[1]["json"]["usage"]["input_tokens"] == 99
    assert events[0]["call_id"] == events[1]["call_id"]
    book = load_workbook(result["report_path"])
    assert book["Results"]["F7"].value == 5.25
    assert book["Results"]["F6"].value == "Quality score (1-6)"
    assert book["Rules"]["D7"].value == 0
    book.close()


def test_resume_skips_complete_rows_and_rejects_changed_model_or_rubric(tmp_path):
    transport = httpx.MockTransport(response)
    first = engine.run_review(REQUIREMENTS, RULES, "nimble:9b-q8_0", tmp_path, model_digest="digest-a", transport=transport)
    def no_request(request):
        pytest.fail("Completed checkpoint rows must not be submitted twice.")
    second = engine.run_review(REQUIREMENTS, RULES, "nimble:9b-q8_0", tmp_path, model_digest="digest-a", transport=httpx.MockTransport(no_request))
    assert first["results"] == second["results"]
    with pytest.raises(ValueError, match="Checkpoint does not match"):
        engine.run_review(REQUIREMENTS, RULES, "nimble:9b-q8_0", tmp_path, model_digest="digest-b", transport=transport)
    changed = deepcopy(RULES)
    changed[0]["description"] = "Changed rule"
    with pytest.raises(ValueError, match="Checkpoint does not match"):
        engine.run_review(REQUIREMENTS, changed, "nimble:9b-q8_0", tmp_path, model_digest="digest-a", transport=transport)


@pytest.mark.parametrize("bad_answer", [
    {"type": "score", "score": True, "confidence": .9},
    {"type": "score", "score": 10, "confidence": .9},
    {"type": "score", "score": 6, "confidence": .9},
    {"type": "score", "score": 7, "confidence": "0.9"},
    {"type": "noul", "score": 7, "confidence": .9},
])
def test_invalid_scores_never_receive_a_substitute(tmp_path, bad_answer):
    def handler(request):
        return httpx.Response(200, json={"answers": {rule["id"]: bad_answer for rule in RULES}})
    result = engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path, transport=httpx.MockTransport(handler))
    assert result["status"] == "completed_with_errors"
    assert result["results"][0]["score"] is None
    assert result["results"][0]["rules"] == []
    assert Path(result["report_path"]).is_file()


def test_permanent_api_error_stops_after_one_row_and_saves_artifacts(tmp_path):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(400, json={"error": "context too small"})
    result = engine.run_review(REQUIREMENTS, RULES, "nimble:9b-q8_0", tmp_path, transport=httpx.MockTransport(handler))
    assert result["status"] == "failed" and result["error"]
    assert len(calls) == 1
    assert len(result["results"]) == 1 and result["results"][0]["score"] is None
    assert Path(result["checkpoint_path"]).is_file() and Path(result["report_path"]).is_file()


def test_failed_rows_are_only_retried_when_requested(tmp_path):
    failed = httpx.MockTransport(lambda request: httpx.Response(200, json={"answers": {}}))
    engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path, transport=failed)
    def no_request(request):
        pytest.fail("Failed row retries require explicit retry_failed=True.")
    retained = engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path, transport=httpx.MockTransport(no_request))
    assert retained["completed"] == 0
    retried = engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path, retry_failed=True, transport=httpx.MockTransport(response))
    assert retried["completed"] == 1


def test_ctrl_c_keeps_completed_rows_and_resumes_only_unfinished_rows(tmp_path):
    counter = 0
    def interrupted(request):
        nonlocal counter
        counter += 1
        if counter == 2:
            raise KeyboardInterrupt
        return response(request)
    partial = engine.run_review(REQUIREMENTS, RULES, "nimble:9b-q8_0", tmp_path, transport=httpx.MockTransport(interrupted))
    assert partial["status"] == "interrupted" and partial["completed"] == 1
    received = []
    def resumed(request):
        received.append(json.loads(request.content)["state"]["requirement"])
        return response(request)
    final = engine.run_review(REQUIREMENTS, RULES, "nimble:9b-q8_0", tmp_path, transport=httpx.MockTransport(resumed))
    assert final["status"] == "completed" and final["completed"] == 2
    assert received == [REQUIREMENTS[1]["text"]]


def test_transient_errors_retry_with_an_explicit_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.time, "sleep", lambda duration: None)
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(503, json={"error": "busy"}) if len(calls) < 3 else response(request)
    result = engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path, max_retries=2, transport=httpx.MockTransport(handler))
    assert len(calls) == 3 and result["completed"] == 1


def test_utf8_bytes_and_question_count_bound_every_batch():
    rules = [{"id": f"R{i}", "description": "é" * 5000, "weight": 1} for i in range(20)]
    batches = list(engine.build_batches(REQUIREMENTS[0], rules, "nimble:9b-q8_0", batch_size=64))
    assert len(batches) > 1
    assert all(len(engine._json_bytes(batch)) <= 65536 for batch in batches)
    assert {key for batch in batches for key in batch["questions"]} == {rule["id"] for rule in rules}
    batches = list(engine.build_batches(REQUIREMENTS[0], RULES, "nimble:9b-q8_0", batch_size=1))
    assert len(batches) == 2


@pytest.mark.parametrize("options", [
    {"model": "nimble:cloud"}, {"model": "kev:9b-mlx-bf16"}, {"base_url": "http://example.com"},
    {"base_url": "https://127.0.0.1:11434"}, {"batch_size": 0}, {"timeout": float("nan")},
])
def test_invalid_runtime_settings_are_rejected_before_any_call(tmp_path, options):
    options = {"model": "nimble:9b-q8_0", **options}
    with pytest.raises(ValueError):
        engine.run_review(REQUIREMENTS, RULES, output_dir=tmp_path, **options)


def test_provided_excel_and_rules_are_usable():
    inputs = list((COLLAB / "data").glob("*.xlsx"))
    if not inputs:
        pytest.skip("Parent has not packaged the input workbooks yet.")
    rule_path = COLLAB / "data" / "rules.xlsx"
    requirement_path = next(path for path in inputs if path != rule_path)
    assert engine.inspect_workbook(requirement_path)["suggested_sheet"]
    assert engine.load_requirements(requirement_path)
    assert len(engine.load_rules(rule_path)) == 48


@pytest.mark.parametrize("native,displayed", [(0, 1), (5, 6)])
def test_six_level_score_endpoints(tmp_path, native, displayed):
    result = engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path,
                               transport=httpx.MockTransport(lambda request: response(request, native)))
    assert result["results"][0]["score"] == displayed


def test_checkpoint_rejects_changed_criteria_and_policy(tmp_path, monkeypatch):
    transport = httpx.MockTransport(response)
    engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path, transport=transport)
    monkeypatch.setattr(engine, "REVIEW_POLICY", "An old policy")
    with pytest.raises(ValueError, match="Checkpoint does not match"):
        engine.run_review(REQUIREMENTS[:1], RULES, "nimble:9b-q8_0", tmp_path, transport=transport)
