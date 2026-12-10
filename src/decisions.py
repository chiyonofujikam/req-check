"""Decision validation shared by scoring and providers, without circular imports."""

import math

STATUSES = ("PASS", "FAIL", "NOT_APPLICABLE", "UNKNOWN")
DEFAULT_UNCERTAINTY = {"min_confidence": 0.6, "min_probability": 0.65, "validation_status": "unvalidated"}


class ScoringError(ValueError):
    pass


def valid_number(value, minimum=0, maximum=float("inf")):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and minimum <= value <= maximum
    )


def uncertainty_config(value=None):
    selected = {**DEFAULT_UNCERTAINTY, **(value or {})}
    if any(not valid_number(selected[key], 0, 1) for key in ("min_confidence", "min_probability")):
        raise ScoringError("Uncertainty thresholds must be between 0 and 1.")
    selected["validation_status"] = "unvalidated"
    return selected


def normalize_answer(answer, uncertainty=None):
    """Raw provider decision and application review routing remain separate."""
    settings = uncertainty_config(uncertainty)
    result = {
        "status": "UNKNOWN",
        "raw_model_status": None,
        "probabilities": None,
        "confidence": None,
        "evidence": [],
        "missing_context": [],
        "review_reason": None,
        "technical_error": None,
        "reason_code": "INVALID_PROVIDER_RESPONSE",
    }
    if isinstance(answer, dict):
        raw = answer.get("choice")
        result["raw_model_status"] = raw if isinstance(raw, str) else None
        probabilities, confidence = answer.get("probabilities"), answer.get("confidence")
        if (
            isinstance(probabilities, dict)
            and set(probabilities) == set(STATUSES)
            and all(valid_number(p, 0, 1) for p in probabilities.values())
        ):
            result["probabilities"] = dict(probabilities)
        if valid_number(confidence, 0, 1):
            result["confidence"] = confidence
        valid = (
            answer.get("type") == "choice"
            and raw in STATUSES
            and result["probabilities"] is not None
            and result["confidence"] is not None
            and abs(sum(probabilities.values()) - 1) <= 0.02
            and probabilities[raw] + 1e-6 >= max(probabilities.values())
        )
        if valid:
            if confidence < settings["min_confidence"] or probabilities[raw] < settings["min_probability"]:
                result.update(
                    reason_code="UNCERTAINTY_REVIEW",
                    review_reason="Provider confidence or selected probability is below an unvalidated review threshold.",
                )
            else:
                result.update(
                    status=raw,
                    reason_code="MODEL_CHOICE",
                    review_reason="Insufficient evidence or context according to the decision model."
                    if raw == "UNKNOWN"
                    else None,
                )
            return result
    result["technical_error"] = "Malformed, missing or inconsistent native choice answer."
    result["review_reason"] = "Retry this unresolved evaluation after checking the provider response."
    return result
