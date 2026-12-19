"""Reasoning effort belongs to the active model, independent of the conversation."""

EFFORTS = ("default", "none", "minimal", "low", "medium", "high", "xhigh", "max")


def available_efforts(cfg):
    options = cfg.get("providers", {}).get(cfg.get("provider"), {})
    if "efforts" not in options:
        return EFFORTS
    levels = options["efforts"]
    if not isinstance(levels, list) or any(v not in EFFORTS for v in levels):
        raise ValueError("Invalid provider efforts")
    return tuple(v for v in EFFORTS if v == "default" or v in levels)


def effort_value(cfg, inherited=None):
    levels = available_efforts(cfg)
    value = cfg.get("model_reasoning_effort", inherited)
    if value is not None and value not in levels:
        raise ValueError("思考强度可选 " + ", ".join(levels))
    return None if value == "default" else value


def set_effort(session, value):
    """Commit only after validation. A default setting omits the field on the wire."""
    level = effort_value({**session.cfg, "model_reasoning_effort": value})
    session.model.effort = level
    session.cfg["model_reasoning_effort"] = value
