import sys
from unittest.mock import Mock, patch

import pytest

with patch.object(sys, "argv", ["herdr_nap.py"]):
    import herdr_nap as nap


@pytest.mark.parametrize("case", ["stuck", "prompt", "other session", "busy"])
def test_release_only_known_claude_exit(monkeypatch, case):
    uid = "12345678-1234-1234-1234-123456789abc"
    banner = "Resume this session with:\nclaude --resume " + uid
    if case == "prompt":
        banner += "\nPS C:\\repo>"
    elif case == "other session":
        banner = banner.replace(uid, "unrelated")
    run = Mock(side_effect=[banner, "", "PS C:\\repo>"])
    monkeypatch.setattr(nap, "run", run)
    monkeypatch.setattr(nap, "process", lambda _: dict(shell_pid=1, foreground_processes=[
        dict(pid=2 if case == "busy" else 1, name="powershell.exe")]))
    nap.release_claude_exit("p", dict(kind="claude", uid=uid))
    assert any(c.args == ("pane", "send-keys", "p", "ctrl+c") for c in run.call_args_list) == (case == "stuck")


@pytest.fixture
def recovery(monkeypatch):
    uid = "12345678-1234-1234-1234-123456789abc"
    pane = dict(pane_id="w1:p1", tab_id="w1:t1", workspace_id="w1", terminal_id="new",
                cwd="C:/repo", agent=None)
    row = dict(workspace="w1", tab="w1:t1", terminal="old", cwd="C:/repo", kind="codex",
               uid=uid, confirmed=True, server="before", restore_server="now",
               restore_attempts=0, restore_after=0)
    rows, snap = {"w1:p1": row}, {"panes": [pane]}
    process = Mock(return_value=dict(shell_pid=1, foreground_processes=[dict(pid=1)]))
    launch = Mock()
    for name, fn in dict(process=process, save=Mock(), update_marker=Mock(), launch_saved=launch,
                         snapshot=lambda: snap).items():
        monkeypatch.setattr(nap, name, fn)
    return rows, snap, process, launch


@pytest.mark.parametrize("legacy", [False, True])
def test_restarts_once_and_waits_for_confirmation(recovery, legacy):
    rows, snap, process, launch = recovery
    row = rows["w1:p1"]
    if legacy:
        del row["server"], row["tab"]
    nap.recover_restarted(rows, snap, "now")
    nap.recover_restarted(rows, snap, "now")
    launch.assert_called_once_with("w1:p1", row)
    assert rows
    snap["panes"][0]["agent"] = "codex"
    process.return_value["foreground_processes"] = [dict(pid=2, name="codex.exe", argv=["codex", "resume", row["uid"]])]
    nap.recover_restarted(rows, snap, "now")
    assert not rows


@pytest.mark.parametrize("reason", ["same server", "wrong tab", "wrong directory", "busy shell",
                                   "different conversation", "open elsewhere", "no saved id"])
def test_skips_unsafe_restore(recovery, reason):
    rows, snap, process, launch = recovery
    row, pane = rows["w1:p1"], snap["panes"][0]
    if reason == "same server":
        row["server"] = "now"
    elif reason == "wrong tab":
        pane["tab_id"] = "w1:t2"
    elif reason == "wrong directory":
        pane["cwd"] = "C:/other"
    elif reason == "busy shell":
        process.return_value["foreground_processes"] = [dict(pid=2, name="git.exe")]
    elif reason == "different conversation":
        pane["agent_session"] = dict(value="other", agent="codex")
    elif reason == "open elsewhere":
        snap["panes"].append(dict(pane_id="w2:p1", agent="codex", agent_session=dict(value=row["uid"])))
    else:
        row["uid"] = ""
    nap.recover_restarted(rows, snap, "now")
    launch.assert_not_called()
    assert rows
