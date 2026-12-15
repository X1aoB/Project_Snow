"""Windows handoff. Only the user can paste. Pairing material stays in the stdin pipe."""
from __future__ import annotations

from getpass import getpass
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Thread
from time import monotonic

if __package__:
    from .open_owner_console import LOCAL, unlock
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from open_owner_console import LOCAL, unlock


def pairing_code(text: str) -> str:
    # Formatted line breaks are common when copying the old 43-character code on a phone.
    code = re.sub(r"[ \r\n\t]", "", text)
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
        raise ValueError("pairing_code")
    return code


def command(node: Path, bridge: Path, code: str, *, read_gate=unlock) -> subprocess.Popen:
    code = pairing_code(code)
    packet = json.dumps({"gate": read_gate(LOCAL / "owner.dpapi"), "code": code}).encode("ascii")
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith(
        ("NODE_", "OPENAI_", "DEBUG", "SSLKEYLOGFILE", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"))}
    proc = subprocess.Popen([str(node), str(bridge)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, cwd=bridge.parent, env=env, shell=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
    try:
        proc.stdin.write(packet)
        proc.stdin.close()
    except OSError:
        proc.terminate()
        proc.wait(timeout=5)
        raise
    return proc


def status(line: str) -> tuple[str, str] | None:
    # Convert fixed lifecycle markers, never show arbitrary stderr or an upstream response.
    if line.startswith("已确认："):
        return "working", "订阅登录正常，正在和网页配对…"
    if line.startswith("连接成功"):
        return "ready", "已连上。回到刚才的网页，确认型号后点「就用它」。聊天时请保留这个窗口。"
    if line.startswith("连接暂时中断"):
        return "working", "网络短暂中断，正在恢复连接。不会重新生成消息。"
    if line.startswith("已完成一次请求"):
        return "ready", "已连接，刚才的回复已交给网页。"
    if line.startswith("snow-error "):
        name = line.split(" ", 1)[1].strip()
        message = {
            "subscription_pairing_expired": "配对码过期或已使用。请回到原来的网页重新生成，再粘贴一次。",
            "subscription_pairing_invalid": "配对码不完整。请复制网页里的整串配对码。",
            "subscription_login_required": "Codex 还没有登录。请先在 Codex 里用 ChatGPT 订阅账号登录。",
            "codex_unavailable": "未找到 Codex。请安装官方 Codex 或更新桌面版。",
            "codex_start_failed": "本机 Codex 启动失败。请打开官方客户端检查登录和更新。",
            "codex_update_required": "本机 Codex 版本过旧，请先更新客户端。",
            "node_update_required": "请先安装 Node.js 22 或更新版本。",
            "site_waiting": "专属站暂时无法进入。请先从本机专属入口确认网页可以打开。",
            "subscription_disabled": "站点没有启用订阅连接。",
            "subscription_network_error": "连不上站点，请检查网络。已发送的消息请先核对结果。",
            "subscription_isolation_unavailable": "无法建立隔离的 Codex 会话，本次已停止。请检查官方客户端版本。",
            "subscription_result_unknown": "回复结果未确认，可能已消耗额度。请先检查网页，不要重复发送。",
            "subscription_model_unavailable": "该型号或强度不可用。请在网页重新选择本机目录中的型号。",
            "subscription_rate_limited": "订阅用量或频率已到上限，请稍后查看。",
            "rate_limit_exceeded": "操作过于频繁，请稍后再配对。",
            "subscription_not_connected": "网页连接已断开，请生成新的配对码。",
            "credential_invalid": "连接已结束或被撤销。需要时请重新配对。",
        }.get(name, "连接未完成，请核对网页与连接器版本。若已发出消息，请先核对结果。")
        return "error", message
    return None


def console(node: Path, bridge: Path) -> int:
    print("在小吉终端的「Codex 订阅」生成配对码。连接后请保留这个窗口。")
    try:
        code = pairing_code(getpass("粘贴配对码后按回车，输入不会显示  "))
    except ValueError:
        print("请复制完整的 43 位配对码。")
        return 2
    proc = command(node, bridge, code)
    try:
        for raw in proc.stdout:
            info = status(raw.decode("utf8", "replace"))
            if info:
                print(info[1], flush=True)
        return proc.wait()
    finally:
        if proc.poll() is None:
            proc.terminate()


def connect_window(root, node: Path, bridge: Path, *, start=command):
    import tkinter as tk
    from tkinter import messagebox

    face = "Microsoft YaHei UI"
    root.title("小吉终端 · Codex 订阅")
    root.configure(bg="#f0f6fc")
    root.resizable(False, False)
    card = tk.Frame(root, padx=24, pady=20, bg="white")
    card.pack(fill="both", expand=True, padx=14, pady=14)

    def label(text, size=10, weight="normal", color="#3c536d"):
        widget = tk.Label(card, text=text, bg="white", fg=color, font=(face, size, weight),
                          wraplength=410, justify="left", anchor="w")
        widget.pack(fill="x", pady=4)
        return widget

    label("连接你的 Codex 订阅", 16, "bold", "#102c49")
    label("在小吉终端网页打开「通讯线路 → Codex 订阅」，生成配对码并复制。")
    label("只使用你自己在 snow.xiaob.dev 生成的配对码。启动后聊天会消耗你的订阅额度。", 9)
    info = label("等待配对码", 10, "bold", "#145fa4")
    info.configure(height=3)
    field = tk.Entry(card, show="●", width=38, font=(face, 11), exportselection=False, relief="solid", borderwidth=1)
    field.pack(fill="x", pady=5, ipady=7)
    buttons = tk.Frame(card, bg="white")
    buttons.pack(fill="x", pady=8)
    child = None
    messages = Queue()
    last_stage = "idle"
    started_at = 0.0
    accepted = False

    def read(proc):
        try:
            for raw in proc.stdout:
                detail = status(raw.decode("utf8", "replace"))
                if detail:
                    messages.put(detail)
        finally:
            messages.put(("ended", proc.wait()))

    def show(stage, text):
        nonlocal last_stage
        last_stage = stage
        info.configure(text=text, fg={"ready": "#00775d", "error": "#a8342a"}.get(stage, "#145fa4"))

    def tick():
        nonlocal child, accepted
        try:
            while True:
                stage, text = messages.get_nowait()
                if stage == "ended":
                    child = None
                    enable(True)
                    if last_stage != "error":
                        show("error" if text else "idle", "连接已结束。需要继续时，请重新生成配对码。")
                else:
                    accepted |= stage == "ready"
                    show(stage, text)
        except Empty:
            pass
        if child and not accepted and last_stage == "working" and monotonic() - started_at > 12:
            show("slow", "仍未配对成功。请检查本机 Codex 和网络。可点「断开」后从原网页复制新配对码。")
        root.after(180, tick)

    def enable(on):
        cancel.configure(state="disabled" if on else "normal")
        for widget in (paste, submit, field):
            widget.configure(state="normal" if on else "disabled")

    def connect(clipboard=False):
        nonlocal child, started_at, accepted
        if child is not None:
            return
        try:
            value = pairing_code(root.clipboard_get() if clipboard else field.get())
        except (ValueError, tk.TclError):
            show("error", "没有收到完整的 43 位配对码。请重新复制，或粘贴到输入框后点连接。")
            return
        started_at, accepted = monotonic(), False
        field.delete(0, "end")
        enable(False)
        show("working", "正在检查本机 Codex 登录和型号…")
        try:
            child = start(node, bridge, value)
            Thread(target=read, args=(child,), daemon=True).start()
        except (OSError, ValueError, RuntimeError):
            if child is not None:
                child.terminate()
                child = None
            enable(True)
            show("error", "请使用设置专属入口的 Windows 账号，并检查本机文件。")

    def close(*, exit_window=True):
        if child is not None and child.poll() is None:
            if accepted and not messagebox.askokcancel("停止订阅连接", "关闭会断开连接。如有正在生成的消息，可能已占用额度。要停止吗？", parent=root):
                return
            child.terminate()
        if exit_window:
            root.destroy()

    paste = tk.Button(buttons, text="粘贴并连接", command=lambda: connect(True), font=(face, 11, "bold"),
                      bg="#1267b6", fg="white", activebackground="#0a508c", activeforeground="white", relief="flat", padx=20, pady=8)
    paste.pack(side="left")
    submit = tk.Button(buttons, text="连接", command=connect, font=(face, 10), relief="flat", padx=19, pady=8)
    submit.pack(side="left", padx=12)
    cancel = tk.Button(buttons, text="断开", command=lambda: close(exit_window=False), state="disabled",
                       font=(face, 10), relief="flat", padx=16, pady=8)
    cancel.pack(side="right")
    label("只有点击「粘贴并连接」时才会读取一次剪贴板。也可以手动输入。关闭窗口即断开。", 9)
    root.bind("<Return>", lambda event: connect())
    root.protocol("WM_DELETE_WINDOW", close)
    tick()
    return paste, submit, field, info


def main() -> int:
    if os.name != "nt" or not sys.flags.isolated or len(sys.argv) != 1:
        return 2
    node = Path(os.environ["ProgramFiles"]) / "nodejs" / "node.exe"
    bridge = Path(__file__).resolve().with_name("owner_connector.mjs")
    if not node.is_file() or not bridge.is_file() or bridge.is_symlink():
        print("请检查 Node.js 22 和专属订阅连接器是否安装完整。")
        return 2
    try:
        import tkinter as tk
    except ImportError:
        return console(node, bridge) if sys.stdin.isatty() else 2
    try:
        root = tk.Tk()
    except tk.TclError:
        return console(node, bridge) if sys.stdin.isatty() else 2
    connect_window(root, node, bridge)
    root.mainloop()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        raise SystemExit(130)
    except Exception:
        print("请使用设置专属入口的 Windows 账号，检查本机入口文件。")
        raise SystemExit(1)
