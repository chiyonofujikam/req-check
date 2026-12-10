"""Shared, versioned requirement evaluation. No interface owns scoring logic."""

import asyncio
import hashlib
import inspect
import json
import time
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .catalogue import CATALOGUE_VERSION, build_catalogue
from .checks import DEFAULT_ALLOWED_SYMBOLS, context_guard, deterministic_check
from .context import prepare_context
from .decisions import STATUSES, ScoringError, normalize_answer, uncertainty_config, valid_number
from .providers import ProviderError

POLICY_VERSION = "1.5.0"
DEFAULT_POLICY = {
    "grammar": "source_preserving",
    "grammar_group_weight": 8.0,
    "templates": "strict",
    "allowed_symbols": DEFAULT_ALLOWED_SYMBOLS,
}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def identity(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def policy_config(policy=None):
    selected = {**DEFAULT_POLICY, **(policy or {})}
    if selected["grammar"] not in {"source_preserving", "consolidated"} or selected["templates"] not in {
        "strict",
        "alternatives",
    }:
        raise ScoringError("Unknown grammar or template policy.")
    if not valid_number(selected["grammar_group_weight"]):
        raise ScoringError("Grammar group weight must be finite and nonnegative.")
    if not isinstance(selected["allowed_symbols"], str):
        raise ScoringError("Allowed symbols must be a string of explicitly permitted characters.")
    selected["version"] = POLICY_VERSION
    return selected


def summarize(records):
    unresolved = sum(r["status"] == "UNKNOWN" for r in records)
    applicable = sum(r["status"] in {"PASS", "FAIL"} for r in records)
    failures = sum(r["status"] == "FAIL" for r in records)
    penalty = sum(r["applied_penalty"] for r in records if r["applied_penalty"] is not None)
    return {
        "confirmed_penalty": penalty,
        "unresolved_count": unresolved,
        "applicable_checks": applicable,
        "not_applicable_checks": sum(r["status"] == "NOT_APPLICABLE" for r in records),
        "failed_checks": failures,
        "zero_weight_failures": sum(r["status"] == "FAIL" and r["effective_weight"] == 0 for r in records),
        "evaluation_coverage": (len(records) - unresolved) / len(records) if records else 0,
        "zero_confirmed_penalty": penalty == 0,
        "all_applicable_satisfied": bool(records) and applicable > 0 and not failures and not unresolved,
        "evaluation_incomplete": bool(unresolved),
    }


def build_questions(specs):
    """Send one short sentence per criterion, without additional guidance."""
    questions = {}
    for spec in specs:
        criteria = {
            "PASS": spec["pass_criteria"],
            "FAIL": spec["fail_criteria"],
            "NOT_APPLICABLE": "The rule does not apply to the target requirement.",
            "UNKNOWN": "The target alone provides insufficient evidence for a reliable decision.",
        }
        questions[spec["id"]] = {
            "type": "choice",
            "criteria": {status: " ".join(description.split()) for status, description in criteria.items()},
        }
    return questions


def split_requests(model, state, questions, settings=None):
    max_questions = getattr(settings, "max_questions", 64)
    byte_limit = min(
        getattr(settings, "max_request_bytes", 65536), getattr(settings, "max_context_bytes", 28000)
    )
    if max_questions < 1 or byte_limit < 1:
        raise ScoringError("Provider request limits must be positive.")
    batch, requests = {}, []
    for key, question in questions.items():
        candidate = {**batch, key: question}
        wire = {"model": model, "state": state, "questions": candidate}
        if len(candidate) > max_questions or len(canonical(wire).encode("utf-8")) > byte_limit:
            if batch:
                requests.append({"model": model, "state": state, "questions": batch})
            batch = {key: question}
            if (
                len(canonical({"model": model, "state": state, "questions": batch}).encode("utf-8"))
                > byte_limit
            ):
                raise ScoringError(
                    "State plus one question exceeds the configured payload/context budget. Supply a smaller relevant context or configure a verified larger model budget. No source content was truncated."
                )
        else:
            batch = candidate
    if batch:
        requests.append({"model": model, "state": state, "questions": batch})
    return requests


class EvaluationEngine:
    def __init__(
        self, requirements, rules, context=None, policy=None, uncertainty=None, run_id=None, metadata=None
    ):
        self.requirements, self.rules = deepcopy(requirements), deepcopy(rules)
        self.context = prepare_context(context or {})
        self.policy, self.uncertainty = policy_config(policy), uncertainty_config(uncertainty)
        self.catalogue = build_catalogue(self.rules, self.policy)
        self.grammar_members = [
            s["id"] for s in self.catalogue if s["id"] in {"R12", "R13", "R14"} and s.get("supported")
        ]
        self.grammar_owner = (
            min(self.grammar_members, key=lambda x: int(x[1:])) if self.grammar_members else None
        )
        self.run_id = run_id or uuid4().hex
        self.metadata = {
            **(metadata or {}),
            "run_id": self.run_id,
            "catalogue_version": CATALOGUE_VERSION,
            "policy_version": POLICY_VERSION,
            "policy": self.policy,
            "uncertainty": self.uncertainty,
            "input_identity": identity(self.requirements),
            "context_identity": identity(self.context),
            "rules_identity": identity(self.catalogue),
            "created_at": datetime.now(UTC).isoformat(),
            "context": self.context,
            "source_total_weight": sum(r["weight"] for r in self.rules),
            "effective_scoring": [self.scoring_info(spec) for spec in self.catalogue],
        }

    def scoring_info(self, spec):
        consolidated = self.policy["grammar"] == "consolidated" and spec["id"] in self.grammar_members
        # A group is allocated to one owner row, so exports cannot count it three times.
        return {
            "rule_id": spec["id"],
            "original_weight": spec["weight"],
            "effective_weight": (
                self.policy["grammar_group_weight"] if spec["id"] == self.grammar_owner else 0
            )
            if consolidated
            else spec["weight"],
            "scoring_group": "grammar" if consolidated else spec["id"],
            "group_weight": self.policy["grammar_group_weight"] if consolidated else spec["weight"],
            "group_penalty_owner": self.grammar_owner if consolidated else spec["id"],
        }

    def provider_identity(self, provider):
        settings = getattr(provider, "settings", None)
        return {
            "provider": provider.id,
            "requested_model": provider.model,
            "resolved_model": getattr(provider, "resolved_model", None),
            "model_digest": getattr(provider, "model_digest", None),
            "base_url": getattr(settings, "base_url", ""),
            "max_questions": getattr(settings, "max_questions", 64),
            "max_request_bytes": getattr(settings, "max_request_bytes", 65536),
            "max_context_bytes": getattr(settings, "max_context_bytes", 28000),
        }

    def cache_identity(self, provider):
        return identity(
            {
                **self.provider_identity(provider),
                **{
                    key: self.metadata[key]
                    for key in (
                        "input_identity",
                        "context_identity",
                        "rules_identity",
                        "policy",
                        "uncertainty",
                        "catalogue_version",
                    )
                },
            }
        )

    def state(self, requirement):
        return {"target": {"id": requirement["id"], "text": requirement["text"], "source": "requirement"}}

    def _decisions(self, requirement):
        decisions, pending = {}, []
        for spec in self.catalogue:
            if spec["id"] in self.grammar_members and spec["id"] != self.grammar_owner:
                continue
            if not requirement.get("text", "").strip():
                decision = {
                    "status": "UNKNOWN",
                    "reason_code": "BLANK_CONTENT",
                    "review_reason": "Requirement content is blank.",
                }
            else:
                decision = deterministic_check(requirement, spec, self.context, self.policy)
            if decision is None:
                pending.append(spec)
            else:
                decisions[spec["id"]] = decision
        return decisions, pending

    def preview(self, requirement, provider):
        _, pending = self._decisions(requirement)
        return split_requests(
            provider.model,
            self.state(requirement),
            build_questions(pending),
            getattr(provider, "settings", None),
        )

    def _evidence(self, entries, requirement):
        sources = {"requirement": requirement["text"]}
        for key, value in self.context.items():
            content = value.get("content", "") if isinstance(value, dict) else value
            sources[f"context:{key}"] = content if isinstance(content, str) else canonical(content)
        valid = []
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            source, snippet = entry.get("source"), entry.get("snippet")
            if isinstance(snippet, str) and snippet and source in sources and snippet in sources[source]:
                valid.append({"source": source, "snippet": snippet})
        return valid

    def _record(self, requirement, spec, decision, provider=None):
        decision = deepcopy(decision)
        status = decision.get("status", "UNKNOWN")
        if status not in STATUSES:
            status = "UNKNOWN"
        scoring = self.scoring_info(spec)
        result = {
            "requirement_id": requirement["id"],
            "rule_id": spec["id"],
            "status": status,
            "raw_model_status": None,
            **scoring,
            "applied_penalty": None
            if status == "UNKNOWN"
            else scoring["effective_weight"]
            if status == "FAIL"
            else 0,
            "evaluation_source": "model"
            if provider
            or decision.get("reason_code") == "NOT_EVALUATED"
            and spec.get("method") != "deterministic"
            else "deterministic",
            "evaluation_attempted": decision.get("reason_code") != "NOT_EVALUATED",
            "provider": provider.id if provider else None,
            "requested_model": provider.model if provider else None,
            "model": None,
            "probabilities": None,
            "confidence": None,
            "evidence": [],
            "missing_context": [],
            "review_reason": None,
            "technical_error": None,
            "reason_code": "UNRESOLVED",
            "catalogue_version": CATALOGUE_VERSION,
            "policy_version": POLICY_VERSION,
            "run_id": self.run_id,
            "affected_requirement_ids": [requirement["id"]],
        }
        for key in (
            "raw_model_status",
            "model",
            "probabilities",
            "confidence",
            "missing_context",
            "review_reason",
            "technical_error",
            "reason_code",
        ):
            if key in decision:
                result[key] = decision[key]
        result["evidence"] = self._evidence(decision.get("evidence"), requirement)
        if result["evaluation_source"] == "model" and provider is None:
            configured = self.metadata.get("provider_identity", {}) if hasattr(self, "metadata") else {}
            result.update(
                provider=configured.get("provider"),
                requested_model=configured.get("requested_model"),
                model=configured.get("resolved_model"),
            )
        if decision.get("evidence") and not result["evidence"]:
            result.update(
                status="UNKNOWN",
                applied_penalty=None,
                reason_code="INVALID_EVIDENCE",
                review_reason="Supporting snippets did not match supplied sources.",
            )
        return result

    def _result(self, requirement, records, **extra):
        summary = summarize(records)
        return {
            **requirement,
            "rules": records,
            **summary,
            "status": "incomplete" if summary["evaluation_incomplete"] else "completed",
            "error": next((r["technical_error"] for r in records if r["technical_error"]), None),
            "run_id": self.run_id,
            **extra,
        }

    def unresolved(self, requirement, reason):
        decisions, _ = self._decisions(requirement)
        return self._result(
            requirement,
            [
                self._record(
                    requirement,
                    spec,
                    decisions.get(
                        spec["id"],
                        {"status": "UNKNOWN", "reason_code": "NOT_EVALUATED", "review_reason": reason},
                    ),
                )
                for spec in self.catalogue
            ],
            runtime_seconds=0,
        )

    async def evaluate(self, provider, requirement, previous=None):
        started = time.monotonic()
        cache_key = self.cache_identity(provider)
        self.metadata.setdefault("providers", {})[cache_key] = self.provider_identity(provider)
        decisions, pending = self._decisions(requirement)
        records = {
            spec["id"]: self._record(requirement, spec, decision)
            for spec in self.catalogue
            if (decision := decisions.get(spec["id"])) is not None
        }
        if previous and previous.get("cache_identity"):
            if previous.get("cache_identity") != cache_key:
                if any(
                    r.get("evaluation_source") == "model" and r.get("status") != "UNKNOWN"
                    for r in previous.get("rules", [])
                ):
                    raise ScoringError(
                        "Previous results have different provider, model, input, context or policy identities."
                    )
                previous = {}
            for record in previous.get("rules", []):
                if record.get("status") != "UNKNOWN" and record["rule_id"] in {s["id"] for s in pending}:
                    records[record["rule_id"]] = {**record, "run_id": self.run_id}
            pending = [s for s in pending if s["id"] not in records]
        if pending:
            try:
                requests = split_requests(
                    provider.model,
                    self.state(requirement),
                    build_questions(pending),
                    getattr(provider, "settings", None),
                )
            except ScoringError as exc:
                requests = []
                for spec in pending:
                    records[spec["id"]] = self._record(
                        requirement,
                        spec,
                        {"status": "UNKNOWN", "reason_code": "CONTEXT_LIMIT", "technical_error": str(exc)},
                        provider,
                    )
            for request in requests:
                try:
                    body = await provider.assess(state=request["state"], questions=request["questions"])
                    if (
                        not isinstance(body, dict)
                        or not isinstance(body.get("answers"), dict)
                        or not isinstance(body.get("model"), str)
                        or not body["model"].strip()
                    ):
                        raise ProviderError(
                            "Native response omitted the answers object or actual model identifier."
                        )
                    unexpected = set(body["answers"]) - set(request["questions"])
                    for spec in pending:
                        if spec["id"] not in request["questions"]:
                            continue
                        decision = normalize_answer(
                            None if unexpected else body["answers"].get(spec["id"]), self.uncertainty
                        )
                        # Semantic decisions have only the target, even when the
                        # backend holds references for its local checks.
                        decision = context_guard(requirement, spec, {}, decision)
                        decision["model"] = body["model"]
                        records[spec["id"]] = self._record(requirement, spec, decision, provider)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    message = safe_provider_error(exc, provider.name)
                    for spec in pending:
                        if spec["id"] in request["questions"]:
                            records[spec["id"]] = self._record(
                                requirement,
                                spec,
                                {
                                    "status": "UNKNOWN",
                                    "reason_code": "PROVIDER_ERROR",
                                    "technical_error": message,
                                },
                                provider,
                            )
        # Identical grammar definitions share one decision, while scoring policy owns penalties.
        owner = next((s for s in self.catalogue if s["id"] == self.grammar_owner), None)
        for spec in self.catalogue:
            if owner and spec["id"] in self.grammar_members and spec["id"] != self.grammar_owner:
                source = records.get(self.grammar_owner)
                if source:
                    copied = {
                        key: deepcopy(source[key])
                        for key in (
                            "status",
                            "raw_model_status",
                            "model",
                            "probabilities",
                            "confidence",
                            "missing_context",
                            "review_reason",
                            "technical_error",
                            "reason_code",
                            "evidence",
                        )
                    }
                    records[spec["id"]] = self._record(
                        requirement,
                        spec,
                        copied,
                        provider if source["evaluation_source"] == "model" else None,
                    )
                    records[spec["id"]]["evaluation_reused_from"] = self.grammar_owner
        final = [
            records.get(spec["id"])
            or self._record(requirement, spec, {"status": "UNKNOWN", "reason_code": "NOT_EVALUATED"})
            for spec in self.catalogue
        ]
        return self._result(
            requirement,
            final,
            runtime_seconds=round(time.monotonic() - started, 4),
            cache_identity=cache_key,
            provider_identity=self.provider_identity(provider),
        )

    async def run(self, provider, progress=None, checkpoint_path=None, previous=None):
        cache_key = self.cache_identity(provider)
        path = Path(checkpoint_path) if checkpoint_path else None
        completed = list(previous or [])
        if path and path.exists() and not previous:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("cache_identity") != cache_key:
                raise ScoringError("Checkpoint identities differ. Use another checkpoint path for this run.")
            self.run_id = saved["metadata"]["run_id"]
            self.metadata["run_id"] = self.run_id
            completed = saved["results"]
        prior = {(r.get("sheet"), r.get("row")): r for r in completed}
        if any(r.get("cache_identity") and r["cache_identity"] != cache_key for r in completed):
            raise ScoringError("Previous results have different run identities.")
        results = [
            prior.get((req.get("sheet"), req.get("row"))) or self.unresolved(req, "Not evaluated yet.")
            for req in self.requirements
        ]
        slots = asyncio.Semaphore(
            max(1, min(getattr(getattr(provider, "settings", None), "concurrency", 1), 8))
        )
        lock, count = asyncio.Lock(), 0

        async def evaluate_one(index, req):
            nonlocal count
            async with slots:
                result = await self.evaluate(
                    provider, req, previous=prior.get((req.get("sheet"), req.get("row")))
                )
            async with lock:
                results[index] = result
                count += 1
                if path:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = path.with_suffix(path.suffix + ".tmp")
                    temporary.write_text(
                        canonical(
                            {
                                "cache_identity": cache_key,
                                "metadata": self.metadata,
                                "results": [r for r in results if r.get("cache_identity")],
                            }
                        ),
                        encoding="utf-8",
                    )
                    temporary.replace(path)
                if progress:
                    response = progress(count, len(results), result)
                    if inspect.isawaitable(response):
                        await response

        await asyncio.gather(*(evaluate_one(i, req) for i, req in enumerate(self.requirements)))
        return results


def comparison(left_results, right_results):
    right = {(r.get("sheet"), r.get("row")): r for r in right_results}
    rows = []
    for left in left_results:
        other = right.get((left.get("sheet"), left.get("row")))
        if not other:
            continue
        other_rules = {r["rule_id"]: r for r in other["rules"]}
        differences = [
            {
                "rule_id": r["rule_id"],
                "left_status": r["status"],
                "right_status": other_rules[r["rule_id"]]["status"],
            }
            for r in left["rules"]
            if r["rule_id"] in other_rules and r["status"] != other_rules[r["rule_id"]]["status"]
        ]
        rows.append(
            {
                "requirement_id": left["id"],
                "row": left.get("row"),
                "disagreements": differences,
                "left_penalty": left["confirmed_penalty"],
                "right_penalty": other["confirmed_penalty"],
                "penalty_difference": other["confirmed_penalty"] - left["confirmed_penalty"],
                "left_unresolved": left["unresolved_count"],
                "right_unresolved": other["unresolved_count"],
                "left_runtime": left.get("runtime_seconds"),
                "right_runtime": other.get("runtime_seconds"),
            }
        )
    return rows


def safe_provider_error(exc, provider="Decision provider"):
    if isinstance(exc, ProviderError):
        return exc.safe_message
    if isinstance(exc, ScoringError):
        return str(exc)
    return f"{provider}: {type(exc).__name__}; the evaluation remains unresolved."
