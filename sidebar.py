"""Single-cell Herdr workspace status indicators."""

PALETTE = {
    "sleep": "#388BFD",
    "working": "#F9E2AF",
    "blocked": "#F38BA8",
    "done": "#A6E3A1",
    "idle": "#A6E3A1",
    "unknown": "#7F849C",
}


def token_name(status):
    return "nap_line_" + status


def line_changes(workspace):
    tokens = workspace.get("tokens") or {}
    marker = tokens.get("herdr_nap")
    if marker in ("●", "◐"):
        status, dot = "sleep", marker
    else:
        status = workspace.get("agent_status")
        if status not in ("working", "blocked", "done", "idle"):
            status = "unknown"
        dot = {"idle": "○", "unknown": "·"}.get(status, "●")
    active = token_name(status)
    value = dot + " " + (workspace.get("label") or workspace["workspace_id"])
    changes = {k: None for k in map(token_name, PALETTE) if k in tokens and k != active}
    if tokens.get(active) != value:
        changes[active] = value
    return changes
