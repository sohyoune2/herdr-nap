import json
import os
import re
from pathlib import Path

from native_session import UUID


def same_folder(left, right):
    return bool(left and right and os.path.normcase(os.path.normpath(left)) ==
                os.path.normcase(os.path.normpath(right)))


def same_saved_pane(row, pane):
    return (row.get("confirmed") and row.get("pane") == pane.get("pane_id")
            and row.get("workspace") == pane.get("workspace_id") and row.get("tab") == pane.get("tab_id")
            and same_folder(row.get("cwd"), pane.get("cwd")))


def public_number(suffix):
    alphabet = "123456789ABCDEFGHJKMNPQRSTVWXYZ0"
    number = 0
    for char in suffix:
        if char not in alphabet:
            return None
        number = number * len(alphabet) + alphabet.index(char) + 1
    return number


def saved_sessions(directory, snap):
    """Look up the latest known conversation by persistent workspace, tab and pane."""
    found = {}
    tabs = {(t["workspace_id"], t["number"]): t for t in snap["tabs"]}
    by_tab = {}
    for pane in snap["panes"]:
        by_tab.setdefault(pane["tab_id"], []).append(pane)
    history = directory / "session-snapshots"
    for path in [directory / "session.json", *sorted(history.glob("*.json"), reverse=True)]:
        try:
            workspaces = json.loads(path.read_bytes())["workspaces"]
        except (OSError, ValueError, KeyError):
            continue
        for w in workspaces:
            for number, tab in zip(w.get("public_tab_numbers", []), w["tabs"]):
                live = tabs.get((w["id"], number))
                if not live:
                    continue
                for raw, old in tab["panes"].items():
                    n = w["public_pane_numbers"].get(raw)
                    for p in by_tab.get(live["tab_id"], []):
                        key = p["pane_id"]
                        suffix = key.rsplit(":p", 1)[-1]
                        if key in found or public_number(suffix) != n or not same_folder(p.get("cwd"), old.get("cwd")):
                            continue
                        ref = old.get("agent_session") or {}
                        if (ref.get("kind") == "id" and ref.get("agent") in ("codex", "claude")
                                and re.fullmatch(UUID, ref.get("value") or "")):
                            found[key] = dict(uid=ref["value"], kind=ref["agent"], name=old.get("agent_name"))
    return found
