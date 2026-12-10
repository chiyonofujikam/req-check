"""Project references are evidence, with explicit completeness and provenance."""

CONTEXT_KEYS = (
    "glossary",
    "allowed_entities",
    "acronyms",
    "style_guide",
    "classifications",
    "headings",
    "standards",
    "supporting_models",
    "design_rationale",
)
ALIASES = {
    "acronym_definitions": "acronyms",
    "project_style_guide": "style_guide",
    "referenced_standards": "standards",
    "supporting_diagrams": "supporting_models",
}


def prepare_context(context=None):
    """Omission differs from an explicitly complete, empty reference.

    String/list/dict shorthand supplies content but makes no completeness claim.
    A complete reference must explicitly use {"content": ..., "complete": true}.
    Normalized dictionaries may be passed back without losing supplied flags.
    """
    if context is None:
        context = {}
    if not isinstance(context, dict):
        raise ValueError("Project context must be a JSON object of named references.")
    values = {}
    for key, value in context.items():
        normalized = ALIASES.get(key, key)
        if normalized not in CONTEXT_KEYS:
            raise ValueError(
                f"Unknown context reference {key!r}. Supported references: {', '.join(CONTEXT_KEYS)}."
            )
        if normalized in values:
            raise ValueError(
                f"Context reference {normalized!r} was supplied more than once through an alias."
            )
        values[normalized] = value
    result = {}
    for key in CONTEXT_KEYS:
        if key not in values:
            result[key] = {"supplied": False, "complete": False, "content": None}
            continue
        value = values[key]
        if isinstance(value, dict) and "content" in value:
            if not isinstance(value.get("complete", False), bool):
                raise ValueError(f"Context {key}.complete must be true or false.")
            if not isinstance(value.get("supplied", True), bool):
                raise ValueError(f"Context {key}.supplied must be true or false.")
            if not value.get("supplied", True) and (
                value.get("complete", False) or value["content"] is not None
            ):
                raise ValueError(
                    f"Context {key} cannot be marked not supplied while containing content or claiming completeness."
                )
            result[key] = {
                "supplied": value.get("supplied", True),
                "complete": value.get("complete", False),
                "content": value["content"],
            }
        else:
            result[key] = {"supplied": True, "complete": False, "content": value}
    return result
