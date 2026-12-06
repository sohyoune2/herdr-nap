from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import tkinter as tk
from tkinter import ttk
from session_restore import same_saved_pane


def show(snapshot, records, park, wake_all, restore_last):
    root = tk.Tk()
    root.title("워크트리 재우기")
    root.geometry("460x380")
    root.minsize(340, 240)
    style = ttk.Style(root)
    style.configure("TLabel", font=("맑은 고딕", 10))
    style.configure("TButton", font=("맑은 고딕", 10), padding=(8, 5))
    outer = ttk.Frame(root, padding=12)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    outer.grid(row=0, column=0, sticky="nsew")
    canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
    scroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    scroll.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    canvas.configure(yscrollcommand=scroll.set)
    rows = ttk.Frame(canvas)
    rows.columnconfigure(0, weight=1)
    item = canvas.create_window(0, 0, anchor="nw", window=rows)
    canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
    rows.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
    root.bind("<MouseWheel>", lambda event: canvas.yview_scroll(-int(event.delta / 120), "units"))
    status = tk.StringVar(value="워크트리 목록을 불러오는 중…")
    message = ttk.Label(root, textvariable=status, wraplength=310)
    message.grid(row=2, column=0, sticky="ew", padx=16, pady=(5, 12))
    message.bind("<Configure>", lambda e: message.configure(wraplength=max(240, e.width)))
    pool = ThreadPoolExecutor(max_workers=1)
    reader = ThreadPoolExecutor(max_workers=1)
    jobs = {}
    buttons = {}
    last_view = None
    snap = {}
    saved = {}
    reading = None

    def perform(workspace, selected):
        issues = {}
        def report(reason, key, identity):
            issues.setdefault(reason, {})[key] = identity
        count = park(workspace, True, selected, report)
        return count, issues

    def submit(workspace, label, selected):
        if workspace in jobs:
            return
        available = {key: identity for key, identity, _, reason in session_options(workspace) if not reason}
        selected = {key: value for key, value in selected.items() if available.get(key) == value}
        if not selected:
            status.set(f"{label} · 선택한 세션의 상태가 바뀌었어요.")
            return
        jobs[workspace] = (pool.submit(perform, workspace, selected), label, selected)
        update_buttons()
        if len(jobs) == 1:
            root.after(100, finish)

    def restore(workspace, label, choices=None):
        if workspace not in jobs and "recovery" not in jobs:
            jobs[workspace] = (pool.submit(wake_all, workspace, choices), label, None)
            update_buttons()
            if len(jobs) == 1:
                root.after(100, finish)

    def session_options(workspace, waking=False):
        tabs = {t["tab_id"]: t for t in snap["tabs"]}
        agents = {p["pane_id"]: p for p in snap["agents"]}
        options = []
        for p in snap["panes"]:
            if p["workspace_id"] != workspace:
                continue
            p = {**p, **agents.get(p["pane_id"], {})}
            tab = tabs[p["tab_id"]]
            name = tab.get("label") or str(tab["number"])
            kind = p.get("agent")
            uid = (p.get("agent_session") or {}).get("value")
            caption = f"{name} · {p.get('name') or kind or '터미널'}"
            if tab["pane_count"] > 1:
                caption += f" ({p['pane_id'].split(':')[-1]})"
            key = p["pane_id"]
            record = saved.get(key, {})
            if ((record.get("terminal") == p["terminal_id"] or (not kind and same_saved_pane(record, p)))
                    and record.get("confirmed")
                    and (record.get("phase") == "sleeping" or
                         (record.get("phase") == "복귀 결과 확인 필요" and not kind))):
                reason = "이미 재움"
                if waking:
                    caption = f"{name} · {record.get('name') or record['kind']}"
                    if tab["pane_count"] > 1:
                        caption += f" ({key.split(':')[-1]})"
                    options.append((key, (record["terminal"], record["kind"], record.get("uid")), caption, ""))
                    continue
            elif kind not in ("codex", "claude"):
                reason = "일반 터미널"
            elif p.get("agent_status") not in ("idle", "done"):
                reason = {"working": "작업 중", "blocked": "사용자 응답 대기"}.get(
                    p.get("agent_status"), "에이전트 상태 미확인")
            else:
                reason = ""
            if not waking:
                options.append((key, (p["terminal_id"], kind, uid), caption, reason))
        return options

    def choose(workspace, label, customize):
        options = session_options(workspace)
        if customize:
            select_sessions(root, label, options, lambda chosen: submit(workspace, label, chosen))
        else:
            chosen = {key: identity for key, identity, _, reason in options if not reason}
            if chosen:
                submit(workspace, label, chosen)
            else:
                counts = Counter(reason for _, _, _, reason in options)
                detail = ", ".join(f"{reason} {n}개" for reason, n in counts.items())
                status.set(f"{label} · {detail or '열린 세션 없음'}")

    def update_buttons():
        recover_button.state(["disabled" if jobs else "!disabled"])
        for wid, (button, select, wake_button, pick_wake, disabled_reason) in buttons.items():
            if "recovery" in jobs:
                for widget in (select, button, wake_button, pick_wake):
                    if widget:
                        widget.state(["disabled"])
                continue
            select.state(["disabled" if disabled_reason or wid in jobs else "!disabled"])
            if wake_button:
                wake_button.state(["disabled" if wid in jobs else "!disabled"])
                pick_wake.state(["disabled" if wid in jobs else "!disabled"])
            if wid in jobs:
                future = jobs[wid][0]
                activity = "깨우는 중" if jobs[wid][2] is None else "재우는 중"
                button.configure(text=activity if future.running() or future.done() else "대기 중")
                button.state(["disabled"])
            else:
                button.configure(text=disabled_reason or "전체 재우기")
                button.state(["disabled" if disabled_reason else "!disabled"])

    def finish():
        completed = False
        for workspace, (future, label, selected) in list(jobs.items()):
            if not future.done():
                continue
            del jobs[workspace]
            completed = True
            try:
                count, issues = future.result()
                if workspace == "recovery":
                    spaces = {w["workspace_id"]: w.get("label") for w in snap.get("workspaces", [])}
                    tabs = {t["tab_id"]: t.get("label") for t in snap.get("tabs", [])}
                    names = {p["pane_id"]: f"{spaces.get(p['workspace_id'])} / {tabs.get(p['tab_id'])}"
                             for p in snap.get("panes", [])}
                    detail = " · 확인 필요 " + ", ".join(names.get(k, k) for k in issues) if issues else ""
                    status.set(f"마지막 세션 복원 · {count}개 복원{detail}")
                    issues = {}
                elif selected is None:
                    status.set(f"{label} · {count}개 세션 복원")
                else:
                    status.set(f"{label} · {count}개 세션 재움" if count else f"{label} · 새로 재운 세션이 없어요.")
            except Exception as err:
                status.set(f"{label} · {err}")
                issues = {} if selected is None else {"error": selected}
            for reason, affected in issues.items():
                descriptions = {
                    "timeout": "종료를 확인하지 못했어요. 상태를 다시 확인하고 재울까요?",
                    "unsupported": "실행 옵션이나 복원 정보를 확인할 수 없어 켜 두었어요. 다시 확인할까요?",
                    "error": status.get() + "\n다시 시도할까요?",
                }
                ask_later(workspace, label, affected, descriptions[reason])
        update_buttons()
        if jobs:
            root.after(100, finish)
        if completed:
            request_refresh()

    def ask_later(workspace, label, affected, prompt):
        dialog = tk.Toplevel(root)
        dialog.title(f"{label} · 확인 필요")
        tabs = {t["tab_id"]: t.get("label") or t["tab_id"] for t in snap["tabs"]}
        names = {p["pane_id"]: tabs.get(p["tab_id"], p["pane_id"]) for p in snap["panes"]}
        ttk.Label(dialog, text=f"{label} · " + ", ".join(names.get(k, k) for k in affected)
                  + "\n\n" + prompt, wraplength=290).pack(padx=16, pady=14)
        controls = ttk.Frame(dialog)
        controls.pack(anchor="e", padx=12, pady=(0, 12))
        ttk.Button(controls, text="건너뛰기", command=dialog.destroy).pack(side="left", padx=4)
        def accept():
            button.state(["disabled"])
            if workspace in jobs:
                dialog.after(150, accept)
                return
            dialog.destroy()
            submit(workspace, label, affected)
        button = ttk.Button(controls, text="다시 시도")
        button.configure(command=accept)
        button.pack(side="left")

    def render():
        nonlocal last_view
        view = []
        for w in snap["workspaces"]:
            wid = w["workspace_id"]
            reasons = [reason for _, _, _, reason in session_options(wid)]
            count = reasons.count("이미 재움")
            disabled_reason = ""
            if not any(not reason for reason in reasons):
                if count and all(reason in ("이미 재움", "일반 터미널") for reason in reasons):
                    disabled_reason = "이미 재움"
                elif any(reason in ("작업 중", "사용자 응답 대기") for reason in reasons):
                    disabled_reason = "사용 중"
                else:
                    disabled_reason = "대상 없음"
            view.append((wid, w.get("label") or wid, disabled_reason, count))
        if last_view == view:
            return
        last_view = view
        buttons.clear()
        for widget in rows.winfo_children():
            widget.destroy()
        for i, (wid, label, disabled_reason, count) in enumerate(view):
            text = f"● {label} ({count}개 재움)" if count else label
            title = ttk.Label(rows, text=text, foreground="#155fba" if count else None)
            title.grid(row=2*i, column=0, sticky="ew", padx=(5, 8), pady=5)
            title.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(80, e.width)))
            select = ttk.Button(rows, text="세션 선택", width=10,
                                command=lambda w=wid, name=label: choose(w, name, True))
            select.grid(row=2*i, column=1, padx=2)
            button = ttk.Button(rows, width=12, command=lambda w=wid, name=label: choose(w, name, False))
            button.grid(row=2*i, column=2, sticky="e", padx=2, pady=4)
            wake_button = pick_wake = None
            if count:
                pick_wake = ttk.Button(rows, text="선택 깨우기", width=10,
                                       command=lambda w=wid, name=label: select_sessions(
                                           root, name, session_options(w, waking=True),
                                           lambda choices: restore(w, name, choices), waking=True))
                pick_wake.grid(row=2*i+1, column=1, padx=2, pady=(0, 4))
                wake_button = ttk.Button(rows, text="모두 깨우기", width=12,
                                         command=lambda w=wid, name=label: restore(w, name))
                wake_button.grid(row=2*i+1, column=2, sticky="e", padx=2, pady=(0, 4))
            buttons[wid] = button, select, wake_button, pick_wake, disabled_reason
        update_buttons()

    def request_refresh():
        nonlocal reading
        if reading is None:
            reading = reader.submit(lambda: (snapshot(), records()))
            root.after(50, collect)

    def collect():
        nonlocal reading, snap, saved
        if not reading.done():
            root.after(50, collect)
            return
        try:
            first = not snap
            snap, saved = reading.result()
            render()
            if first:
                status.set("일부만 재웠다면 다시 쓸 탭을 선택하세요.")
        except Exception as err:
            status.set(str(err))
        reading = None

    def refresh():
        request_refresh()
        root.after(2500, refresh)

    def recover():
        if jobs:
            return
        status.set("빈 탭에서 마지막 대화를 복원하는 중…")
        jobs["recovery"] = (pool.submit(restore_last), "마지막 세션 복원", None)
        update_buttons()
        root.after(100, finish)

    recover_button = ttk.Button(root, text="마지막 세션 복원", command=recover)
    recover_button.grid(row=1, column=0, sticky="ew", padx=12)
    root.bind("<Escape>", lambda _: root.destroy())
    root.after_idle(refresh)
    root.mainloop()
    reader.shutdown(wait=False, cancel_futures=True)
    pool.shutdown(wait=True)


def select_sessions(parent, label, options, confirm, *, waking=False):
    dialog = tk.Toplevel(parent)
    dialog.title(f"{label} · " + ("깨울 세션 선택" if waking else "재울 세션 선택"))
    dialog.transient(parent)
    dialog.geometry("420x360")
    dialog.minsize(320, 230)
    dialog.columnconfigure(0, weight=1)
    dialog.rowconfigure(1, weight=1)
    all_selected = tk.IntVar(dialog, value=1)
    choices = {}

    def update():
        count = sum(var.get() for var, _ in choices.values())
        all_selected.set(1 if count and count == len(choices) else -1 if count else 0)
        select_all.state(["alternate"] if all_selected.get() == -1 else ["!alternate"])
        apply.configure(text=f"{count}개 " + ("깨우기" if waking else "재우기"))
        apply.state(["!disabled"] if count else ["disabled"])

    def toggle_all():
        value = not all(var.get() for var, _ in choices.values())
        for var, _ in choices.values():
            var.set(value)
        update()

    def accept():
        selected = {key: identity for key, (var, identity) in choices.items() if var.get()}
        if selected:
            dialog.destroy()
            confirm(selected)

    select_all = ttk.Checkbutton(dialog, text="전체 선택", variable=all_selected, command=toggle_all)
    select_all.grid(row=0, column=0, sticky="w", padx=14, pady=8)
    canvas = tk.Canvas(dialog, highlightthickness=0)
    canvas.grid(row=1, column=0, sticky="nsew", padx=(12, 0))
    scroll = ttk.Scrollbar(dialog, orient="vertical", command=canvas.yview)
    scroll.grid(row=1, column=1, sticky="ns")
    canvas.configure(yscrollcommand=scroll.set)
    body = ttk.Frame(canvas)
    body.columnconfigure(0, weight=1)
    item = canvas.create_window(0, 0, window=body, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(item, width=e.width))
    body.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
    dialog.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta / 120), "units"))
    for i, (key, identity, caption, reason) in enumerate(options):
        var = tk.BooleanVar(dialog, value=not reason and not waking)
        text = f"{caption} · {reason}" if reason else caption
        row = tk.Checkbutton(body, text=text, variable=var, command=update, anchor="w",
                             justify="left", font=("맑은 고딕", 10), padx=3, pady=5)
        row.grid(row=i, column=0, sticky="ew")
        row.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(80, e.width - 38)))
        if reason:
            row.configure(state="disabled")
        else:
            choices[key] = (var, identity)
    footer = ttk.Frame(dialog)
    footer.grid(row=2, column=0, columnspan=2, sticky="e", padx=12, pady=10)
    ttk.Button(footer, text="취소", command=dialog.destroy).pack(side="left", padx=6)
    apply = ttk.Button(footer, command=accept)
    apply.pack(side="left")
    if not choices:
        select_all.state(["disabled"])
    update()
    dialog.bind("<Escape>", lambda _: dialog.destroy())
    dialog.grab_set()
    select_all.focus_set()
