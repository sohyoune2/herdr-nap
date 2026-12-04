"""Install this unpacked plugin for the current Windows user."""
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("Windows용 Python 3.11 이상이 필요합니다.")
import tomllib
from sidebar import PALETTE, token_name

ROOT = Path(__file__).resolve().parent
ACTION = "herdr plugin action invoke choose --plugin local.herdr-nap"
KEY_BLOCK = f'''
[[keys.command]]
key = "f8"
type = "shell"
description = "워크트리 재우기"
command = "{ACTION}"
'''
OLD_ROWS = 'rows = [["state_icon", { token = "$herdr_nap", fg = "#388BFD" }, "workspace"], ["branch", "git_status"]]'
NAME_FIRST_ROWS = 'rows = [["workspace", "state_icon", { token = "$herdr_nap", fg = "#388BFD" }], ["branch", "git_status"]]'
EMOJI_ROWS = 'rows = [["$herdr_line"], ["branch", "git_status"]]'
STATUS_ROW = ", ".join('{ token = "$%s", fg = "%s" }' % (token_name(status), color)
                       for status, color in PALETTE.items())
ROWS = 'rows = [[' + STATUS_ROW + '], ["branch", "git_status"]]'


def contains_key(value, key):
    if isinstance(value, dict):
        return any(contains_key(v, key) for v in value.values())
    if isinstance(value, list):
        return any(contains_key(v, key) for v in value)
    return isinstance(value, str) and value.casefold() == key


def plan(original):
    doc = tomllib.loads(original.decode("utf-8-sig"))
    keys = doc.get("keys", {})
    existing = any(c.get("command") == ACTION for c in keys.get("command", []))
    additions = []
    notes = []
    if not existing:
        if contains_key(keys, "f8"):
            notes.append("F8을 이미 사용 중입니다. 워크트리 재우기.cmd로 실행하세요.")
        else:
            additions.append(KEY_BLOCK)
    spaces = doc.get("ui", {}).get("sidebar", {}).get("spaces")
    if spaces is None:
        additions.append("\n[ui.sidebar.spaces]\n" + ROWS + "\n")
    else:
        for legacy in (OLD_ROWS, NAME_FIRST_ROWS, EMOJI_ROWS):
            if spaces.get("rows") == tomllib.loads(legacy)["rows"] and legacy.encode() in original:
                original = original.replace(legacy.encode(), ROWS.encode(), 1)
                break
        else:
            if "$nap_line_sleep" not in str(spaces.get("rows", [])):
                notes.append("기존 사이드바 레이아웃을 유지했습니다. 단일 점 표시는 README.md를 참고하세요.")
    result = original + "".join("\n" + block for block in additions).encode("utf-8")
    tomllib.loads(result.decode("utf-8-sig"))
    return result, notes


def install():
    import tkinter
    probe = tkinter.Tk()
    probe.withdraw()
    probe.destroy()
    exe = shutil.which("herdr")
    if not exe:
        sys.exit("herdr 명령을 찾을 수 없습니다. 허더 설치와 PATH를 확인하세요.")
    subprocess.run([exe, "status", "server"], check=True, capture_output=True)
    base = Path(os.environ.get("XDG_CONFIG_HOME") or os.environ["APPDATA"])
    config = Path(os.environ.get("HERDR_CONFIG_PATH") or base / "herdr" / "config.toml")
    original = config.read_bytes() if config.exists() else b""
    result, notes = plan(original)
    if result != original:
        config.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=config.parent, suffix=".toml", delete=False) as f:
            tmp = Path(f.name)
            f.write(result)
        try:
            subprocess.run([exe, "config", "check"], env={**os.environ, "HERDR_CONFIG_PATH": str(tmp)}, check=True)
            if (config.read_bytes() if config.exists() else b"") != original:
                sys.exit("설치 중 허더 설정이 변경됐습니다. 설치를 다시 실행하세요.")
            if config.exists():
                backup = config.with_name("config.before-herdr-nap-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".toml")
                shutil.copy2(config, backup)
                print("기존 설정 백업:", backup)
            subprocess.run([exe, "plugin", "link", str(ROOT), "--enabled"], check=True)
            os.replace(tmp, config)
            subprocess.run([sys.executable, str(ROOT / "herdr_nap.py"), "sidebar-start"], check=True)
            subprocess.run([exe, "server", "reload-config"], check=True)
        finally:
            tmp.unlink(missing_ok=True)
    else:
        subprocess.run([exe, "plugin", "link", str(ROOT), "--enabled"], check=True)
        subprocess.run([sys.executable, str(ROOT / "herdr_nap.py"), "sidebar-start"], check=True)
    for note in notes:
        print(note)
    print("설치 완료. 워크트리 재우기.cmd 또는 허더에 등록된 단축키로 실행하세요.")


if __name__ == "__main__":
    try:
        install()
    except (ImportError, OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(f"설치를 마치지 못했습니다. 허더를 실행하고 Python의 tkinter 설치를 확인하세요.\n{e}")
