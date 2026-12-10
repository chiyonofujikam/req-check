"""Attach versioned evaluation behavior to the rules actually imported from Excel."""

from hashlib import sha256

from .rule_specs import CATALOGUE_VERSION, RULE_SPECS

CONTEXTUAL = {"R4", "R23", "R25", "R29", "R31", "R39"}
SET_LEVEL = {"R30", "R36", "R37", "R40", "R41"}


def build_catalogue(rules, policy=None):
    """Attach interpretations only when the imported source meaning matches.

    Changed weights remain valid source weights. Changed descriptions/new IDs
    require a new reviewed interpretation and remain UNKNOWN in this version.
    """
    policy = policy or {}
    result = []
    for rule in rules:
        specification = RULE_SPECS.get(rule["id"])
        supported = bool(
            specification
            and specification["description_sha256"] == sha256(rule["description"].encode("utf-8")).hexdigest()
        )
        semantics = specification if supported else None
        if semantics:
            applicability, passed, failed, exceptions, references, method = (
                semantics[key]
                for key in (
                    "applicability",
                    "pass_criteria",
                    "fail_criteria",
                    "exceptions",
                    "required_context",
                    "method",
                )
            )
        else:
            applicability, passed, failed, exceptions, references, method = (
                "Not yet specified for this source definition.",
                "Requires a reviewed evaluation specification.",
                "Requires a reviewed evaluation specification.",
                "Never infer a different rule's meaning from its ID.",
                [],
                "unsupported",
            )
        interpretation = "Source-preserving interpretation."
        if rule["id"] in {"R12", "R13", "R14"}:
            interpretation = (
                f"Shared grammar decision; scoring policy: {policy.get('grammar', 'source_preserving')}."
            )
        if rule["id"] == "R43":
            interpretation = f"Template policy: {policy.get('templates', 'strict')}."
        result.append(
            {
                **rule,
                "scope": "contextual"
                if rule["id"] in CONTEXTUAL
                else "requirement_set"
                if rule["id"] in SET_LEVEL
                else "individual",
                "applicability": applicability,
                "pass_criteria": passed,
                "fail_criteria": failed,
                "exceptions": exceptions,
                "required_context": references,
                "method": method,
                "version": CATALOGUE_VERSION,
                "interpretation": interpretation,
                "supported": supported,
            }
        )
    return result
