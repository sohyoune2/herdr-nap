import json

from session_restore import public_number, saved_sessions


def test_uses_latest_matching_conversation_after_empty_snapshot(tmp_path):
    directory = tmp_path / "session-snapshots"
    directory.mkdir()
    uid = "12345678-1234-1234-1234-123456789abc"
    pane = {"cwd": "C:/project"}
    tab = {"panes": {"4": pane}}
    document = {"workspaces": [{"id": "w1", "public_tab_numbers": [10],
                                "public_pane_numbers": {"4": 33}, "tabs": [tab]}]}
    (tmp_path / "session.json").write_text(json.dumps(document))
    pane["agent_session"] = dict(kind="id", value=uid, agent="codex")
    (directory / "01.json").write_text(json.dumps(document))
    pane["cwd"] = "C:/other"
    (directory / "02.json").write_text(json.dumps(document))
    live = dict(workspace_id="w1", tab_id="w1:tA", pane_id="w1:p11", cwd="C:/project")
    snap = dict(tabs=[dict(workspace_id="w1", number=10, tab_id="w1:tA")], panes=[live])
    assert saved_sessions(tmp_path, snap)[live["pane_id"]]["uid"] == uid
    live["cwd"] = "C:/unrelated"
    assert not saved_sessions(tmp_path, snap)


def test_herdr_public_numbers():
    assert [public_number(s) for s in ("9", "A", "J", "0", "11", "I")] == [9, 10, 18, 32, 33, None]
