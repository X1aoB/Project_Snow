"""Desktop authorization for the user's own phone. Never opens a server or reads a browser."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mobile.personal.enrollment import issue, normalize
from scripts.open_owner_console import ORIGIN, unlock


def configured_entry() -> Path:
    # Authorized by the same Windows user as the existing dedicated web launcher.
    return (
        Path(os.environ["USERPROFILE"])
        / ".codex/worktrees/snow-200-preview/Project_Snow/App/runtime/owner-200/owner.dpapi"
    )


def open_window(window, folder: Path, source: Path, reader=unlock):
    import tkinter as tk
    from tkinter import filedialog, messagebox

    window.title("小吉终端 · 绑定我的手机")
    window.configure(background="#edf5fc")
    window.resizable(False, False)
    panel = tk.Frame(window, bg="white", padx=30, pady=20)
    panel.pack(padx=20, pady=20)

    def label(text, size=11, color="#334d67", weight="normal", **kw):
        tk.Label(
            panel,
            text=text,
            font=("Microsoft YaHei UI", size, weight),
            anchor="w",
            justify="left",
            bg="white",
            fg=color,
            **kw,
        ).pack(fill="x", pady=4)

    label("小吉终端    /    ANDROID    2.0.0", 10, "#1067a9", "bold")
    label("绑定我的手机", 20, "#122e4a", "bold")
    label("在自己的手机上打开「小吉终端 → 专属入口」。\n依次输入手机显示的四组配对码。大小写均可。")
    line = tk.Frame(panel, bg="white")
    line.pack(pady=(16, 7))
    boxes = []

    def advance(index, event):
        if event.keysym == "BackSpace" and index and not boxes[index].get():
            boxes[index - 1].focus_set()
            boxes[index - 1].icursor("end")
        if len(boxes[index].get()) == 5 and index < 3 and len(event.char) == 1 and event.char.isalnum():
            boxes[index + 1].focus_set()
            boxes[index + 1].selection_range(0, "end")

    validate = (
        window.register(
            lambda value: len(value) <= 5 and (not value or (value.isascii() and value.isalnum()))
        ),
        "%P",
    )
    for i in range(4):
        box = tk.Entry(
            line,
            width=6,
            font=("Consolas", 18, "bold"),
            justify="center",
            relief="flat",
            bg="#edf5ff",
            fg="#10365b",
            highlightthickness=2,
            highlightbackground="#cedff0",
            highlightcolor="#1471be",
            validate="key",
            validatecommand=validate,
            exportselection=False,
        )
        box.pack(side="left", padx=4, ipady=6)
        box.bind("<KeyRelease>", lambda ev, index=i: advance(index, ev))
        boxes.append(box)
    warning = tk.StringVar()
    label("", 10, "#963519", textvariable=warning)
    label(
        "绑定后，这台手机可独立进入未公开的官网。\n"
        "不包含网页账号、密码、API Key 或聊天记录。请勿代他人绑定。",
        10,
    )

    def write():
        try:
            code = normalize("".join(box.get() for box in boxes))
        except ValueError:
            warning.set("请核对 20 位配对码，按手机上从左到右、从上到下的顺序输入。")
            return
        if not source.is_file():
            warning.set("找不到原电脑的专属入口。请使用已配置入口的 Windows 账号。")
            return
        try:
            dest = filedialog.askdirectory(
                parent=window, initialdir=str(folder), title="选择保存授权文件的文件夹", mustexist=True
            )
            if not dest:
                return
            path = issue(code, source, Path(dest), reader)
        except Exception:
            warning.set("无法生成文件。请确认使用原 Windows 账号，并选择可写的本地文件夹。")
            return
        for box in boxes:
            box.delete(0, "end")
        messagebox.showinfo(
            "已生成加密授权文件",
            f"请把这个文件传到刚才那部手机\n\n{path}\n\n在手机「专属入口」内点「导入授权文件」。"
            "配对码从手机生成起 20 分钟内有效。导入成功后，删除电脑和手机上的授权文件。"
            "\n\n以后可直接联网使用，无需保持电脑开机。",
            parent=window,
        )
        window.destroy()

    confirm = tk.Button(
        panel,
        text="授权我的手机并选择保存位置",
        command=write,
        font=("Microsoft YaHei UI", 12, "bold"),
        bg="#146bbb",
        fg="white",
        activebackground="#0c5596",
        activeforeground="white",
        relief="flat",
        cursor="hand2",
        padx=16,
        pady=9,
    )
    confirm.pack(fill="x", pady=(14, 6))
    label("同一配对码只在手机上导入一次。请勿一起分享配对码和文件。", 10)
    window.after_idle(boxes[0].focus_set)
    return boxes, confirm, warning


def main():
    if os.name != "nt" or ORIGIN != "https://snow.xiaob.dev/":
        return 2
    try:
        for name in ("TCL_LIBRARY", "TK_LIBRARY", "TK_SILENCE_DEPRECATION", "SSLKEYLOGFILE"):
            os.environ.pop(name, None)
        import tkinter as tk

        ctypes.WinDLL("user32").SetProcessDPIAware()
        window = tk.Tk()
        # <delivery>/PhoneBinding/App/mobile/personal/pair.py
        open_window(window, Path(__file__).resolve().parents[4], configured_entry())
        window.mainloop()
        return 0
    except Exception:
        ctypes.WinDLL("user32").MessageBoxW(
            None, "请在配置了专属入口的原 Windows 电脑上打开。", "小吉终端", 0x30
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
