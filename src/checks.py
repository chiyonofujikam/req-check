"""Objective checks and conservative evidence gates, without fabricated rationale."""

import re
import unicodedata

from .context import prepare_context

DEFAULT_ALLOWED_SYMBOLS = ".,;:!?…—–-()[]{}'\"“”‘’/_+=<>≤≥±×÷°%‰µμΩ²³√∑Δπ·^|&\\"
PLACEHOLDERS = re.compile(
    r"\b(?:TBD|TBC|TODO|FIXME|XXX)\b|"
    r"<(?:[A-Za-z_][A-Za-z0-9_]*|(?:name|system|entity|response|condition|trigger|state|value)(?:[ _-][A-Za-z0-9_]+){1,8})>|"
    r"\bname of your system\b",
    re.I,
)
FORBIDDEN = {
    "R7": (
        "some",
        "any",
        "allowable",
        "several",
        "many",
        "a lot of",
        "a few",
        "almost always",
        "very nearly",
        "nearly",
        "about",
        "close to",
        "almost",
        "approximate",
    ),
    "R8": (
        "so far as is possible",
        "as little as possible",
        "where possible",
        "as much as possible",
        "if it should prove necessary",
        "if necessary",
        "to the extent necessary",
        "as appropriate",
        "as required",
        "to the extent practical",
        "if practicable",
    ),
    "R9": ("including but not limited to", "etc.", "and so on"),
    "R10": ("be designed to", "be able to", "be capable of"),
}
UNIT = r"(?:kg|g|mg|t|m|cm|mm|km|s|sec|ms|h|hr|min|day|K|°C|°F|A|V|W|kW|Pa|kPa|MPa|N|J|Hz|ohm|Ω|mol|cd|lux|lm|L|l|bit|bits|byte|bytes|B|kB|MB|GB)(?:[²³]|\^?[234])?"
UNIT_RATIO = re.compile(rf"(?<![\w]){UNIT}\s*/\s*{UNIT}(?![\w])", re.I)
ACRONYM = re.compile(r"\b[A-Z][A-Z0-9]{1,}\b")
UNIT_TOKEN = re.compile(rf"{UNIT}\Z", re.I)


def acronym_candidates(value):
    """SI units and formal logical operators do not require acronym approval."""
    return [
        match[0]
        for match in ACRONYM.finditer(value)
        if not UNIT_TOKEN.fullmatch(match[0])
        and match[0] not in {"AND", "OR", "NOT", "XOR", "TBD", "TBC", "TODO", "FIXME", "XXX"}
    ]


def sentence_count(value):
    """Count sentence terminators while protecting decimals/initials/abbreviations."""
    if not value.strip():
        return 0
    protected = re.sub(r"(?<=\d)\.(?=\d)", "\ue000", value)
    abbreviations = (
        r"\b(?:e\.g\.|i\.e\.|etc\.|Mr\.|Mrs\.|Ms\.|Dr\.|Prof\.|Fig\.|No\.|vs\.|approx\.|Inc\.|Ltd\.)"
    )
    protected = re.sub(abbreviations, lambda m: m[0].replace(".", "\ue000"), protected, flags=re.I)
    protected = re.sub(r"\b(?:[A-Z]\.){2,}", lambda m: m[0].replace(".", "\ue000"), protected)
    return len([part for part in re.split(r"[.!?]+(?:[\"'”’)]*)\s*", protected) if part.strip()])


def template_candidates(value):
    """Recognize candidate syntax only; other rules still assess its meaning."""
    stripped = value.strip()
    basic = re.fullmatch(
        r"(?:The\s+)?(?P<entity>[^,;.!?]+?)\s+shall\s+(?P<response>\S[\s\S]*)", stripped, re.I
    )
    conditional = {}
    for word in ("When", "While", "If", "Where"):
        match = re.fullmatch(
            rf"{word}\s+([^,]+),\s*(?:then\s+)?(?:the\s+)?([^,;.!?]+?)\s+shall\s+(\S[\s\S]*)", stripped, re.I
        )
        conditional[word.lower()] = bool(
            match
            and all(group.strip().strip(".?!") for group in match.groups())
            and not PLACEHOLDERS.search(stripped)
        )
    return {
        "basic": bool(
            basic
            and not re.match(r"^(?:when|while|if|where)\b", stripped, re.I)
            and basic.group("entity").strip()
            and basic.group("response").strip(".?! ")
            and not PLACEHOLDERS.search(stripped)
        ),
        **conditional,
    }


def _result(status, reason, snippet=None, *, missing=None, review=None, evidence=None):
    return {
        "status": status,
        "reason_code": reason,
        "evidence": evidence
        if evidence is not None
        else ([{"source": "requirement", "snippet": snippet}] if snippet else []),
        "missing_context": missing or [],
        "review_reason": review,
    }


def _missing(context, names):
    return [name for name in names if not context[name]["supplied"] or not context[name]["complete"]]


def _empty(entry):
    content = entry.get("content")
    return content is None or content in ({}, []) or isinstance(content, str) and not content.strip()


def context_guard(requirement, spec, context, decision):
    """Prevent a semantic answer from claiming evidence in an absent reference.

    Applicability itself may be decided from the target: a simple behavior or a
    problem-oriented input may legitimately be NOT_APPLICABLE. Otherwise the
    three reference-dependent judgments require their actual references. Other
    rules list context useful to their judgment rather than universally required
    preconditions (for example R3 can often be judged from the text itself).
    """
    if decision.get("status") in {"UNKNOWN", "NOT_APPLICABLE"}:
        return decision
    required = {
        "R23": ["supporting_models"],
        "R25": ["headings"],
        "R31": ["design_rationale"],
        "R15": ["style_guide"],
    }.get(spec["id"], [])
    if spec["id"] == "R38" and acronym_candidates(requirement.get("text", "")):
        required = ["acronyms"]
    missing = _missing(prepare_context(context), required)
    if missing:
        return {
            **decision,
            "status": "UNKNOWN",
            "reason_code": "MISSING_CONTEXT",
            "missing_context": missing,
            "evidence": [],
            "review_reason": "Applicability was assessed, but a complete required reference was not supplied. The raw model decision is retained separately.",
        }
    # A semantic PASS cannot assert justification/definitions in an explicitly
    # complete but empty reference. Retain the raw response and route the
    # inconsistent conclusion to review instead of manufacturing evidence.
    empty_required = [key for key in required if _empty(prepare_context(context)[key])]
    if decision.get("status") == "PASS" and empty_required and spec["id"] in {"R23", "R31", "R38"}:
        return {
            **decision,
            "status": "UNKNOWN",
            "reason_code": "INCONSISTENT_CONTEXT_DECISION",
            "missing_context": [],
            "evidence": [],
            "review_reason": "The model selected PASS for an applicable reference-dependent rule, but the complete supplied reference is empty. Review the applicability or supply supporting evidence.",
        }
    return decision


def deterministic_check(requirement, spec, context=None, policy=None):
    """Assess only the target and project references, never other requirements."""
    value, rule_id = requirement.get("text", ""), spec["id"]
    policy = policy or {}
    context = prepare_context(context)
    if spec.get("method") == "unsupported" or spec.get("supported") is False:
        return _result(
            "UNKNOWN",
            "UNSUPPORTED_RULE_DEFINITION",
            review="This rule needs a reviewed evaluation specification for its exact imported description.",
        )
    if not value.strip():
        return _result(
            "UNKNOWN",
            "BLANK_REQUIREMENT",
            review="The source content is blank; repair the input before evaluating.",
        )
    if spec.get("scope") in {"requirement_set", "requirement set", "set"}:
        if rule_id == "R37" and not acronym_candidates(value):
            return _result("NOT_APPLICABLE", "NO_TARGET_ACRONYM")
        return _result(
            "UNKNOWN",
            "REQUIREMENT_ISOLATION",
            review="This rule requires comparison with other requirements, which are excluded from isolated assessment.",
        )
    if rule_id in FORBIDDEN:
        matches = []
        for phrase in FORBIDDEN[rule_id]:
            match = re.search(r"(?<!\w)" + re.escape(phrase).replace(r"\ ", r"\s+") + r"(?!\w)", value, re.I)
            if match:
                matches.append(match[0])
        if not matches:
            # The workbook says 'such as': examples are not an exhaustive list.
            return None
        if rule_id == "R10":
            return _result("FAIL", "FORBIDDEN_CAPABILITY_PHRASE", matches[0])
        # Other keyword matches need judgment about their grammatical role.
        return None
    if rule_id == "R16":
        match = re.search(r"\bnot\b", value, re.I)
        return _result("FAIL", "FORBIDDEN_NOT", match[0]) if match else _result("PASS", "NO_FORBIDDEN_NOT")
    if rule_id == "R17":
        if "/" not in value:
            return _result("NOT_APPLICABLE", "NO_OBLIQUE")
        spans = [match.span() for match in UNIT_RATIO.finditer(value)]
        bad = [
            i
            for i, char in enumerate(value)
            if char == "/" and not any(start <= i < end for start, end in spans)
        ]
        return _result("FAIL", "NON_UNIT_OBLIQUE", "/") if bad else _result("PASS", "UNIT_OBLIQUE_ALLOWED")
    if rule_id in {"R18", "R48"}:
        count = sentence_count(value)
        if rule_id == "R48":
            return (
                _result("FAIL", "MORE_THAN_TWO_SENTENCES", value)
                if count > 2
                else _result("PASS", "AT_MOST_TWO_SENTENCES")
            )
        if count != 1:
            return _result("FAIL", "NOT_SINGLE_SENTENCE", value)
        return None  # Single thought is semantic, even when the count is one.
    if rule_id == "R42":
        allowed = set(policy.get("allowed_symbols", DEFAULT_ALLOWED_SYMBOLS))
        bad = next(
            (
                char
                for char in value
                if not (
                    char.isspace()
                    and char in " \n\r\t\u00a0"
                    or unicodedata.category(char)[0] in "LNM"
                    or char in allowed
                )
            ),
            None,
        )
        return _result("FAIL", "UNSUPPORTED_CHARACTER", bad) if bad else _result("PASS", "ALLOWED_CHARACTERS")
    if rule_id in {"R43", "R44", "R45", "R46", "R47"}:
        candidate = template_candidates(value)
        if rule_id == "R43":
            passed = (
                candidate["basic"]
                or policy.get("templates", "strict") == "alternatives"
                and any(candidate.values())
            )
            if PLACEHOLDERS.search(value):
                match = PLACEHOLDERS.search(value)
                return _result("FAIL", "UNRESOLVED_PLACEHOLDER", match[0])
            return (
                _result("PASS", "ACCEPTED_TEMPLATE")
                if passed
                else _result("FAIL", "TEMPLATE_MISMATCH", value)
            )
        trigger = {"R44": "when", "R45": "while", "R46": "if", "R47": "where"}[rule_id]
        if not re.match(rf"^\s*{trigger}\b", value, re.I):
            return _result("NOT_APPLICABLE", "CONDITIONAL_TEMPLATE_ABSENT")
        return (
            _result("PASS", "VALID_CONDITIONAL_TEMPLATE")
            if candidate[trigger]
            else _result("FAIL", "INVALID_CONDITIONAL_TEMPLATE", value)
        )
    if rule_id == "R15" and not re.search(r"\b(?:AND|OR|XOR|NOT)\b|\[[^]]+\]", value):
        return _result("NOT_APPLICABLE", "NO_FORMAL_LOGIC")
    if rule_id in {"R4", "R23", "R25", "R29", "R31", "R39"}:
        names = spec.get("required_context", [])
        missing = _missing(context, names)
        # Leave meaning-dependent applicability to the model for complex behavior,
        # design constraints and heading dependence, with explicit missing flags.
        if rule_id in {"R23", "R25", "R31"}:
            if rule_id == "R25" and not missing and _empty(context["headings"]):
                return _result("NOT_APPLICABLE", "COMPLETE_REFERENCE_HAS_NO_HEADINGS")
            return None
        if missing:
            return _result(
                "UNKNOWN",
                "MISSING_CONTEXT",
                missing=missing,
                review="Required reference not supplied as complete; absence is not a rule violation.",
            )
        if rule_id == "R29":
            classification = context["classifications"]
            if _empty(classification):
                return _result("FAIL", "TARGET_NOT_CLASSIFIED", evidence=[])
        if rule_id == "R39" and _empty(context["style_guide"]):
            return _result(
                "UNKNOWN",
                "EMPTY_STYLE_GUIDE",
                missing=["style_guide"],
                review="No defined style rules or set template were supplied.",
            )
        return None
    return None
