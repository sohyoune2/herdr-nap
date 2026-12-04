import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid


UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"


def claude_session(pid):
    directory = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        data = json.loads((directory / "sessions" / f"{pid}.json").read_bytes())
        uid = data.get("sessionId", "")
        if data.get("pid") == pid and re.fullmatch(UUID, uid):
            return uid
    except (OSError, ValueError, TypeError):
        pass
    return ""


def codex_exit_ids(output):
    return re.findall(r"(?i)\bcodex\s+resume\s+(" + UUID + r")\b", output)


def new_id(row):
    if row["kind"] == "claude":
        # Claude accepts this UUID for the first launch with --session-id.
        row["new_claude_session"] = True
        return str(uuid.uuid4())
    binary = shutil.which("codex.exe") or shutil.which("codex.cmd")
    if not binary:
        raise RuntimeError("새 대화 번호를 발급할 Codex를 찾을 수 없습니다.")
    with subprocess.Popen([binary, "app-server", "--listen", "stdio://"], cwd=row["cwd"],
                          creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as server:
        replies = queue.Queue()

        def read():
            try:
                for line in server.stdout:
                    replies.put(line)
            finally:
                replies.put(None)

        threading.Thread(target=read, daemon=True).start()

        def call(number, method, params):
            packet = {"id": number, "method": method, "params": params}
            server.stdin.write(json.dumps(packet).encode() + b"\n")
            server.stdin.flush()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    line = replies.get(timeout=max(.01, deadline - time.monotonic()))
                except queue.Empty:
                    break
                if not line:
                    break
                answer = json.loads(line)
                if answer.get("id") == number:
                    if "error" in answer:
                        raise RuntimeError(f"Codex {method} 실패")
                    return answer["result"]
            raise RuntimeError("Codex 대화 번호 발급 응답을 확인하지 못했습니다.")

        try:
            call(1, "initialize", {"clientInfo": {"name": "herdr_nap", "version": "1"},
                                   "capabilities": {}})
            thread = call(2, "thread/start", {"cwd": row["cwd"], "ephemeral": False})["thread"]
            uid = thread["id"]
            if not re.fullmatch(UUID, uid):
                raise ValueError("Codex가 올바른 대화 번호를 반환하지 않았습니다.")
            # Persist an empty thread as well, without submitting a model turn.
            call(3, "thread/name/set", {"threadId": uid, "name": f"Herdr · {Path(row['cwd']).name} · {uid[-6:]}"})
            return uid
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
