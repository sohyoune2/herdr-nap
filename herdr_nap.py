import argparse
import contextlib
import hashlib
import io
import json
import msvcrt
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from native_session import UUID, claude_session, codex_exit_ids, new_id
from sidebar import line_changes
from session_restore import saved_sessions, same_folder, same_saved_pane

parser = argparse.ArgumentParser(description="Herdr 워크트리 메모리 절약")
parser.add_argument("--session", help="Herdr 세션 이름")
parser.add_argument("action", nargs="?", default="menu", choices=["menu", "open-menu", "list", "sleep", "wake", "watch", "view-watch", "sidebar-start", "sidebar-watch", "reconcile"])
parser.add_argument("workspace", nargs="?")
parser.add_argument("--allow-fresh-codex", action="store_true", help="대화 ID 없는 Codex를 새 대화로 복귀")
args = parser.parse_args()
exe = shutil.which("herdr") or os.environ.get("HERDR_BIN_PATH")
if not exe:
    raise SystemExit("Herdr 실행 파일을 찾을 수 없습니다.")
session = ["--session", args.session] if args.session else []
hidden = subprocess.CREATE_NO_WINDOW


def run(*parts):
    cmd = subprocess.run([exe, *session, *parts], capture_output=True, encoding="utf-8",
                         errors="replace", timeout=40, creationflags=hidden)
    if cmd.returncode:
        detail = cmd.stderr.strip() or cmd.stdout.strip()
        raise RuntimeError(f"Herdr {parts[0]} {parts[1]} 실패: {detail[:250]}")
    return cmd.stdout


def api(*parts):
    return json.loads(run(*parts))["result"]


def snapshot():
    return api("api", "snapshot")["snapshot"]


def process(pane):
    return api("pane", "process-info", "--pane", pane)["process_info"]


def shell_ready(info):
    fg = info["foreground_processes"]
    return len(fg) == 1 and fg[0]["pid"] == info["shell_pid"]


def candidate(pane, info, fresh):
    kind = pane.get("agent")
    if kind not in ("claude", "codex") or pane.get("agent_status") not in ("idle", "done"):
        return
    fg = info["foreground_processes"]
    if len(fg) != 1 or shell_ready(info):
        return
    argv = fg[0].get("argv") or []
    if not argv:
        return
    name = fg[0]["name"].lower()
    flags = argv[1:]
    if name == "node.exe" and flags and Path(flags[0]).name.lower() == kind + ".js":
        flags = flags[1:]
    elif name != kind + ".exe":
        return
    ref = pane.get("agent_session") or {}
    uid = ref.get("value", "")
    if ref.get("agent") != kind or ref.get("kind") != "id" or not re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", uid or ""
    ):
        uid = ""
    resume = "--resume" if kind == "claude" else "resume"
    if not uid and len(flags) == 2 and (flags[0] == resume or
                                        (kind == "claude" and flags[0] == "--session-id")) and re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", flags[1]
    ):
        uid = flags[1]
    if flags and not (kind == "claude" and flags in (["-c"], ["--continue"], ["--resume", uid], ["--session-id", uid])) and not (
        kind == "codex" and flags == ["resume", uid]):
        return
    if not uid and kind == "claude":
        uid = claude_session(fg[0]["pid"])
    if not uid and not fresh:
        return
    return dict(workspace=pane["workspace_id"], pane=pane["pane_id"], terminal=pane["terminal_id"],
                tab=pane["tab_id"], server=Path(socket_path).read_bytes().hex(),
                kind=kind, uid=uid, shell=info["shell_pid"], pid=fg[0]["pid"],
                name=pane.get("name"),
                cwd=pane.get("cwd"), phase="sleeping")


@contextlib.contextmanager
def lock(name, wait_seconds=0):
    with (folder / name).open("a+b") as f:
        deadline = time.monotonic() + wait_seconds
        while True:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.15)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def records():
    return json.loads(state.read_text("utf-8")) if state.exists() else {}


def save(rows):
    tmp = state.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(state)


def start_watch():
    for action in ("watch", "view-watch"):
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *session, action],
                         creationflags=hidden | subprocess.CREATE_NEW_PROCESS_GROUP,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def socket_request(method, params):
    request = {"id": "herdr-nap", "method": method, "params": params}
    with open("\\\\.\\pipe\\" + socket_path, "r+b", buffering=0) as pipe:
        pipe.write(json.dumps(request).encode() + b"\n")
        with io.BufferedReader(pipe) as reader:
            response = json.loads(reader.readline())
    if "error" in response:
        raise RuntimeError(str(response["error"]))
    return response["result"]


def update_agent_list(hidden_panes):
    params = {"source": "plugin:local.herdr-nap"}
    method = "agent.view.clear"
    if hidden_panes:
        groups = [{"op": "in", "field": "pane_id", "values": hidden_panes[i:i+32]}
                  for i in range(0, len(hidden_panes), 32)]
        method = "agent.view.set"
        params.update(label="filtered", filter={"op": "not", "filter": {"op": "any", "filters": groups}})
    return socket_request(method, params)


def compact_sidebar():
    config = Path(os.environ.get("HERDR_CONFIG_PATH") or
                  Path(os.environ.get("XDG_CONFIG_HOME") or os.environ["APPDATA"]) / "herdr/config.toml")
    return config.exists() and "$nap_line_sleep" in config.read_text(encoding="utf-8-sig")


def publish_sidebar():
    for w in socket_request("workspace.list", {})["workspaces"]:
        changes = line_changes(w)
        if changes:
            socket_request("workspace.report_metadata", {"workspace_id": w["workspace_id"],
                           "source": "user:herdr-nap", "tokens": changes})


def sidebar_watch():
    with lock("sidebar-cells.lock"):
        marker = Path(socket_path)
        server = marker.read_bytes()
        while marker.exists() and marker.read_bytes() == server and compact_sidebar():
            try:
                publish_sidebar()
            except (OSError, RuntimeError, ValueError):
                pass
            time.sleep(1)


def watch_agent_list():
    with lock("view.lock"):
        marker = Path(socket_path)
        server = marker.read_bytes()
        previous = None
        while marker.exists() and marker.read_bytes() == server:
            try:
                rows = records()
                requested = {(key, row["terminal"]) for key, row in rows.items()
                             if row["phase"] == "sleeping"}
                if requested != previous:
                    active = {p["pane_id"]: p["terminal_id"] for p in snapshot()["panes"]} if requested else {}
                    update_agent_list(sorted(key for key, term in requested if active.get(key) == term))
                    previous = requested
                if not requested:
                    with lock("state.lock"):
                        if not any(r["phase"] == "sleeping" for r in records().values()):
                            return
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                pass
            time.sleep(.6)


def update_marker(workspace, rows):
    parked = [r for r in rows.values() if r["workspace"] == workspace and r.get("confirmed")]
    command = ["workspace", "report-metadata", workspace, "--source", "user:herdr-nap"]
    if parked:
        snap = snapshot()
        panes = {p["terminal_id"]: p for p in snap["panes"] if p["workspace_id"] == workspace}
        sleeping = set()
        for row in parked:
            if row["terminal"] not in panes:
                continue
            if row["phase"] != "sleeping":
                info = process(row["pane"])
                if info["shell_pid"] != row["shell"] or not shell_ready(info):
                    continue
            sleeping.add(row["terminal"])
        if sleeping:
            partial = any(p.get("agent") and term not in sleeping for term, p in panes.items())
            run(*command, "--token", "herdr_nap=" + ("◐" if partial else "●"))
            return
    run(*command, "--clear-token", "herdr_nap")


def confirm_asleep(key, row, rows):
    row["confirmed"] = True
    row["phase"] = "sleeping"
    row.pop("wake_attempts", None)
    row.pop("wake_retry_at", None)
    save(rows)
    update_marker(row["workspace"], rows)
    if not row.get("uid"):
        if row["kind"] == "codex" and "previous_exit_ids" in row:
            ids = codex_exit_ids(run("pane", "read", "--lines", "12", key))
            new = [uid for uid in ids if uid not in row["previous_exit_ids"]]
            if len(set(new)) == 1:
                row["uid"] = new[0]
        if not row.get("uid"):
            row["uid"] = new_id(row)
        row.pop("previous_exit_ids", None)
        save(rows)


def reconcile(rows, snap):
    panes = {p["terminal_id"]: p for p in snap["panes"]}
    for key, row in rows.items():
        p = panes.get(row["terminal"])
        if not p or p["pane_id"] != key or row["workspace"] == snap["focused_workspace_id"]:
            continue
        if row.get("confirmed") and row.get("uid") and row["phase"] == "sleeping":
            continue
        info = process(key)
        if info["shell_pid"] == row["shell"] and shell_ready(info):
            confirm_asleep(key, row, rows)


def park(workspace, fresh, selected=None, report=None):
    confirmed = 0
    with lock("state.lock"):
        snap = snapshot()
        started_here = snap["focused_workspace_id"] == workspace
        rows = records()
        start_watch()
        for p in snap["panes"]:
            if p["workspace_id"] != workspace:
                continue
            key = p["pane_id"]
            if selected is not None and key not in selected:
                continue
            prior = rows.get(key)
            if (prior and prior["terminal"] == p["terminal_id"]
                    and prior.get("confirmed") and prior.get("phase") == "sleeping"):
                continue
            latest = snapshot()
            if latest["focused_workspace_id"] == workspace and not started_here:
                break
            current = next((v for v in latest["panes"] if v["pane_id"] == key), {})
            if current.get("terminal_id") != p["terminal_id"]:
                continue
            agent = next((a for a in latest["agents"] if a["pane_id"] == key), {})
            current = {**current, **agent}
            info = process(key)
            if prior and prior["terminal"] == current["terminal_id"] and prior["shell"] == info["shell_pid"]:
                if shell_ready(info):
                    if prior.get("confirmed") and prior.get("uid"):
                        continue
                    prior["await_workspace_exit"] = latest["focused_workspace_id"] == workspace
                    confirm_asleep(key, prior, rows)
                    confirmed += 1
                    continue
            if current.get("agent_status") not in ("idle", "done"):
                continue
            identity = (current["terminal_id"], current.get("agent"),
                        (current.get("agent_session") or {}).get("value"))
            if selected is not None:
                if selected[key] != identity:
                    continue
            row = candidate(current, info, fresh)
            if not row:
                if report and not fresh and current.get("agent") == "codex" and candidate(current, info, True):
                    report("fresh", key, identity)
                elif report:
                    report("unsupported", key, identity)
                print(key, "건너뜀 (작업 상태, 실행 옵션 또는 대화 ID 확인 필요)")
                continue
            if row["kind"] == "codex" and not row["uid"]:
                row["previous_exit_ids"] = codex_exit_ids(run("pane", "read", "--lines", "12", key))
            live = snapshot()
            target = next((p for p in live["panes"] if p["terminal_id"] == row["terminal"]), {})
            if target.get("agent_status") not in ("idle", "done"):
                continue
            row["await_workspace_exit"] = live["focused_workspace_id"] == workspace
            if row["await_workspace_exit"]:
                row["parked_focus"] = live["focused_pane_id"]
            if row["await_workspace_exit"] and not started_here:
                break
            rows[key] = row
            save(rows)
            exit_key = "ctrl+c" if row["kind"] == "claude" else "ctrl+d"
            run("pane", "send-keys", key, exit_key)
            deadline = time.monotonic() + 6
            confirm_exit = row["kind"] == "claude"
            while time.monotonic() < deadline:
                time.sleep(.25)
                info = process(key)
                if shell_ready(info):
                    confirm_asleep(key, row, rows)
                    confirmed += 1
                    print(key, row["kind"], "종료 확인")
                    break
                if confirm_exit and any(f["pid"] == row["pid"] for f in info["foreground_processes"]):
                    prompt = run("pane", "read", "--source", "visible", "--lines", "5", key)
                    if "press ctrl-c again to exit" in prompt.lower():
                        live = snapshot()
                        target = next((p for p in live["panes"] if p["terminal_id"] == row["terminal"]), {})
                        if ((not started_here and live["focused_workspace_id"] == workspace)
                                or target.get("agent_status") not in ("idle", "done")):
                            break
                        run("pane", "send-keys", key, "ctrl+c")
                        confirm_exit = False
            else:
                if report:
                    report("timeout", key, identity)
                print(key, "종료 미확인. 자동 복귀 시 실제 프로세스를 다시 확인합니다.")
    return confirmed


def wake_due(row):
    if row["phase"] == "sleeping":
        return True
    return (row["phase"] == "복귀 결과 확인 필요" and row.get("wake_attempts", 0) < 3
            and time.time() >= row.get("wake_retry_at", 0))


def automatic_targets(snap, rows):
    workspace = snap["focused_workspace_id"]
    focus = snap["focused_pane_id"]
    panes = [p for p in snap["panes"] if p["workspace_id"] == workspace]
    parked = {p["pane_id"] for p in panes if (r := rows.get(p["pane_id"]))
              and r["terminal"] == p["terminal_id"] and r.get("confirmed")
              and r["phase"] in ("sleeping", "복귀 결과 확인 필요")}
    mixed = any(p.get("agent") and p["pane_id"] not in parked for p in panes)
    targets = set()
    if focus in parked and any(p["pane_id"] == focus and p.get("agent") for p in panes):
        if not shell_ready(process(focus)):
            return targets
    for key in parked:
        row = rows[key]
        if mixed and key != focus:
            continue
        if row.get("await_workspace_exit") and not (
                key == focus and row.get("parked_focus") and row["parked_focus"] != focus):
            continue
        if wake_due(row):
            targets.add(key)
    return targets


def release_claude_exit(key, row):
    if row["kind"] != "claude" or not re.fullmatch(UUID, row.get("uid") or ""):
        return
    screen = run("pane", "read", "--source", "visible", "--lines", "6", key)
    banner = r"Resume this session with:\s*claude --resume\s+" + re.escape(row["uid"]) + r"\s*\Z"
    if not re.search(banner, screen, re.I):
        return
    info = process(key)
    if not shell_ready(info) or info["foreground_processes"][0]["name"].lower() not in ("powershell.exe", "pwsh.exe"):
        return
    run("pane", "send-keys", key, "ctrl+c")
    for _ in range(15):
        line = run("pane", "read", "--source", "visible", "--lines", "1", key).strip()
        if line.endswith(">") and shell_ready(process(key)):
            return
        time.sleep(.15)
    raise RuntimeError("Claude 종료 후 셸 프롬프트가 아직 돌아오지 않았어요.")


def launch_saved(key, row):
    release_claude_exit(key, row)
    option = "--resume" if row["kind"] == "claude" else "resume"
    if row.get("new_claude_session"):
        option = "--session-id"
    suffix = hashlib.sha256(row["terminal"].encode()).hexdigest()[:16]
    name = row["name"] or f"nap-{suffix}"
    api("agent", "start", name, "--kind", row["kind"], "--pane", key, "--", option, row["uid"])
    if not row["name"]:
        run("agent", "rename", key, "--clear")


def launch_verified(key, row):
    try:
        launch_saved(key, row)
    except (RuntimeError, subprocess.TimeoutExpired):
        if shell_ready(process(key)):
            raise
    for _ in range(25):
        info = process(key)
        if not shell_ready(info):
            actual = next((p for p in snapshot()["panes"] if p["pane_id"] == key), {})
            if (actual.get("agent") == row["kind"] and actual.get("terminal_id") == row["terminal"]
                    and ((actual.get("agent_session") or {}).get("value") == row["uid"]
                         or any(row["uid"] in (f.get("argv") or []) for f in info["foreground_processes"]))):
                return
        time.sleep(.4)
    raise RuntimeError("원래 대화가 실행됐는지 확인하지 못했어요.")


def recover_restarted(rows, snap, server):
    """Reattach saved conversations to their persistent pane after a server restart."""
    panes = {p["pane_id"]: p for p in snap["panes"]}
    for key, row in list(rows.items()):
        p = panes.get(key)
        if (not p or not row.get("confirmed") or row.get("kind") not in ("codex", "claude")
                or not re.fullmatch(UUID, row.get("uid") or "")
                or p["workspace_id"] != row["workspace"] or row.get("tab", p["tab_id"]) != p["tab_id"]
                or not p.get("cwd") or os.path.normcase(os.path.normpath(p["cwd"])) !=
                os.path.normcase(os.path.normpath(row.get("cwd") or ""))):
            continue
        if row.get("server") == server or (not row.get("server") and p["terminal_id"] == row["terminal"]):
            continue
        uid = row["uid"]
        ref = p.get("agent_session") or {}
        if ref and (ref.get("value") != uid or ref.get("agent") != row["kind"]):
            continue
        info = process(key)
        if not shell_ready(info):
            kind = row["kind"]
            def matching_process(f):
                argv = f.get("argv") or []
                binary = f["name"].lower()
                agent_cli = binary == kind + ".exe" or (
                    binary == "node.exe" and len(argv) > 1 and Path(argv[1]).name.lower() == kind + ".js")
                return agent_cli and (ref.get("value") == uid or uid in argv)

            if p.get("agent") == kind and any(matching_process(f) for f in info["foreground_processes"]):
                del rows[key]
                save(rows)
                update_marker(row["workspace"], rows)
            continue
        if any(k != key and r.get("uid") == uid for k, r in rows.items()):
            continue
        if row.get("restore_server") != server:
            row.update(restore_server=server, restore_attempts=0, restore_after=time.time() + 5)
            save(rows)
        if time.time() < row["restore_after"] or row["restore_attempts"] >= 3:
            continue
        latest = snapshot()["panes"]
        if any(v["pane_id"] != key and v.get("agent") and
               (v.get("agent_session") or {}).get("value") == uid for v in latest):
            continue
        fresh = next((v for v in latest if v["pane_id"] == key), {})
        if (any(fresh.get(field) != p.get(field) for field in
                ("terminal_id", "tab_id", "cwd", "agent_session", "agent"))
                or not shell_ready(process(key))):
            continue
        row.update(restore_attempts=row["restore_attempts"] + 1, restore_after=time.time() + 30)
        save(rows)
        try:
            launch_saved(key, row)
        except (RuntimeError, subprocess.TimeoutExpired) as err:
            print(key, str(err))


def wake(workspace, rows, targets=None, *, automatic=False):
    snap = snapshot()
    if automatic:
        targets = targets & automatic_targets(snap, rows)
    panes = {p["pane_id"]: p for p in snap["panes"]}
    for key, row in list(rows.items()):
        if row["workspace"] != workspace or (targets is not None and key not in targets):
            continue
        if automatic:
            current = snapshot()
            if (current["focused_workspace_id"], current["focused_pane_id"]) != (
                    workspace, snap["focused_pane_id"]):
                break
        p = panes.get(key)
        if (not automatic and p and same_saved_pane(row, p) and row.get("server")
                and row["server"] != Path(socket_path).read_bytes().hex() and not p.get("agent")):
            info = process(key)
            ref = p.get("agent_session") or {}
            if (shell_ready(info) and (not ref or ref.get("value") == row.get("uid"))
                    and not any(v.get("agent") and (v.get("agent_session") or {}).get("value") == row.get("uid")
                                for v in panes.values() if v["pane_id"] != key and row.get("uid"))):
                row.update(terminal=p["terminal_id"], shell=info["shell_pid"], server=Path(socket_path).read_bytes().hex())
                save(rows)
        if not p or p["terminal_id"] != row["terminal"]:
            row["phase"] = "터미널이 교체되어 복귀 보류"
            save(rows)
            continue
        info = process(key)
        if info["shell_pid"] != row["shell"]:
            row["phase"] = "셸이 교체되어 복귀 보류"
        elif not shell_ready(info):
            row["phase"] = "다른 프로세스 실행 중 또는 종료되지 않음"
            if p.get("agent") == row["kind"] and (
                    any(f["pid"] == row["pid"] for f in info["foreground_processes"])
                    or (p.get("agent_session") or {}).get("value") == row.get("uid") and row.get("uid")):
                del rows[key]
        elif row["cwd"] and os.path.normcase(os.path.normpath(row["cwd"])) != os.path.normcase(os.path.normpath(p.get("cwd") or "")):
            row["phase"] = "작업 폴더가 변경되어 복귀 보류"
        else:
            row["phase"] = "복귀 결과 확인 필요"
            row["wake_attempts"] = row.get("wake_attempts", 0) + 1
            row["wake_retry_at"] = time.time() + 5 * row["wake_attempts"]
            save(rows)
            try:
                if not row.get("uid"):
                    previous = saved_sessions(Path(socket_path).parent, snap).get(key, {})
                    row["uid"] = previous.get("uid") if previous.get("kind") == row["kind"] else new_id(row)
                    save(rows)
                launch_verified(key, row)
                del rows[key]
                print(key, "복귀 완료")
            except (RuntimeError, subprocess.TimeoutExpired) as err:
                print(key, str(err))
        save(rows)
    if workspace in {w["workspace_id"] for w in snap["workspaces"]}:
        update_marker(workspace, rows)


def wake_all(workspace, choices=None):
    with lock("state.lock", wait_seconds=90):
        rows = records()
        selected = {k for k, r in rows.items() if r["workspace"] == workspace and r.get("confirmed")}
        if choices is not None:
            selected = {k for k in selected if k in choices and rows[k]["phase"] in ("sleeping", "복귀 결과 확인 필요")
                        and (rows[k]["terminal"], rows[k]["kind"], rows[k].get("uid")) == choices[k]}
            if selected != set(choices):
                raise RuntimeError("선택한 세션의 상태가 바뀌었어요. 다시 선택해 주세요.")
            snap = snapshot()
            if snap["focused_workspace_id"] == workspace:
                for key, row in rows.items():
                    if row["workspace"] == workspace and key not in selected and row["phase"] == "sleeping":
                        row.update(await_workspace_exit=True, parked_focus=snap["focused_pane_id"])
                save(rows)
        wake(workspace, rows, selected)
        if selected & rows.keys():
            raise RuntimeError("일부 세션의 복원을 확인하지 못했어요.")
        return len(selected), {}


def restore_last():
    snap = snapshot()
    historical = saved_sessions(Path(socket_path).parent, snap)
    restored = 0
    missing = []
    for pane in snap["panes"]:
        key = pane["pane_id"]
        if pane.get("agent"):
            continue
        with lock("state.lock", wait_seconds=90):
            rows = records()
            parked = rows.get(key, {})
            old = historical.get(key)
            if (parked.get("confirmed") and parked.get("workspace") == pane["workspace_id"]
                    and parked.get("tab", pane["tab_id"]) == pane["tab_id"]
                    and same_folder(parked.get("cwd"), pane.get("cwd"))
                    and re.fullmatch(UUID, parked.get("uid") or "")
                    and parked.get("kind") in ("claude", "codex")):
                old = parked
            latest = snapshot()["panes"]
            current = next((p for p in latest if p["pane_id"] == key), {})
            if (current.get("terminal_id") != pane["terminal_id"] or current.get("agent")
                    or not same_folder(current.get("cwd"), pane.get("cwd")) or not shell_ready(process(key))):
                continue
            ref = current.get("agent_session") or {}
            if ref.get("agent") in ("claude", "codex") and re.fullmatch(UUID, ref.get("value") or ""):
                old = dict(kind=ref["agent"], uid=ref["value"], name=current.get("name"))
            if not old or any(p.get("agent") and (p.get("agent_session") or {}).get("value") == old["uid"]
                              for p in latest if p["pane_id"] != key):
                missing.append(key)
                continue
            try:
                launch_verified(key, {**old, "terminal": current["terminal_id"]})
            except (RuntimeError, subprocess.TimeoutExpired):
                missing.append(key)
                continue
            restored += 1
            if parked.get("uid") == old["uid"]:
                del rows[key]
                save(rows)
                update_marker(pane["workspace_id"], rows)
    return restored, missing


def monitor():
    next_check = 0
    marker = Path(socket_path)
    server = marker.read_bytes()
    try:
        with lock("watch.lock"):
            while marker.exists() and marker.read_bytes() == server:
                time.sleep(1.2)
                try:
                    with lock("state.lock"):
                        rows = records()
                        if not rows:
                            return
                        snap = snapshot()
                        if time.monotonic() >= next_check:
                            recover_restarted(rows, snap, server.hex())
                            reconcile(rows, snap)
                            next_check = time.monotonic() + 10
                        focused = snap["focused_workspace_id"]
                        left = [r for r in rows.values() if r.get("await_workspace_exit") and r["workspace"] != focused]
                        if left:
                            for row in left:
                                row.pop("await_workspace_exit")
                            save(rows)
                        targets = automatic_targets(snap, rows)
                        if targets:
                            wake(focused, rows, targets, automatic=True)
                except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError):
                    time.sleep(2)
    except OSError:
        return


def main():
    if args.action == "sidebar-start":
        if records():
            start_watch()
        if compact_sidebar():
            publish_sidebar()
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *session, "sidebar-watch"],
                             creationflags=hidden, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    if args.action == "sidebar-watch":
        sidebar_watch()
        return
    if args.action == "reconcile":
        with lock("state.lock"):
            rows, snap = records(), snapshot()
            reconcile(rows, snap)
            for wid in {r["workspace"] for r in rows.values()} & {w["workspace_id"] for w in snap["workspaces"]}:
                update_marker(wid, rows)
        return
    if args.action == "view-watch":
        watch_agent_list()
        return
    if args.action == "open-menu":
        from nap_window import show
        show(snapshot, records, park, wake_all, restore_last)
        return
    if args.action == "watch":
        monitor()
        return
    workspaces = snapshot()["workspaces"]
    rows = records()
    for w in workspaces:
        wid = w["workspace_id"]
        parked = [r for r in rows.values() if r["workspace"] == wid]
        print(f"{wid:8} {w.get('label') or wid}  ({w['tab_count']}탭)" +
              ("  [현재]" if w["focused"] else "") +
              ("  " + ", ".join(r["phase"] for r in parked) if parked else ""))
    if rows:
        start_watch()
    if args.action == "list":
        return
    wid = args.workspace
    fresh = True
    if args.action == "menu":
        wid = input("\n재울 워크트리 ID (취소는 Enter): ").strip()
        if not wid:
            return
    if wid not in {w["workspace_id"] for w in workspaces}:
        raise ValueError("워크트리 ID를 확인해 주세요.")
    if args.action == "wake":
        with lock("state.lock"):
            wake(wid, records())
    else:
        park(wid, fresh)


if __name__ == "__main__":
    try:
        endpoint = re.search(r"(?m)^socket: (.+)$", run("status", "server"))
        if not endpoint:
            raise ValueError("Herdr 서버 연결을 확인해 주세요.")
        socket_path = endpoint[1].strip()
        scope = hashlib.sha256(socket_path.casefold().encode()).hexdigest()[:24]
        folder = Path(os.environ["LOCALAPPDATA"]) / "HerdrNap" / scope
        folder.mkdir(parents=True, exist_ok=True)
        state = folder / "panes.json"
        main()
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
