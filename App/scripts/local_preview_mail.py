"""Optional code delivery for the connected Windows preview. No server credentials are inherited."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass
from email.headerregistry import Address
from pathlib import Path

MAIL_FILE = Path(__file__).resolve().parents[1] / "runtime" / "local-mail" / "sender.dpapi"


@dataclass(frozen=True, repr=False)
class Mailbox:
    host: str
    port: int
    user: str
    password: str
    sender: str

    def __post_init__(self):
        if not (1 <= self.port <= 65535 and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", self.host)
                and self.user and self.password and all(0 < len(field) <= 2048 and not re.search(r"[\x00-\x1f\x7f]", field)
                                                       for field in (self.user, self.password, self.sender))
                and Address(addr_spec=self.sender).domain):
            raise ValueError("invalid mailbox settings")


def save_mailbox(path: Path, mailbox: Mailbox) -> None:
    import win32crypt

    value = json.dumps(asdict(mailbox), ensure_ascii=False).encode("utf-8")
    protected = win32crypt.CryptProtectData(value, "Project Snow local mail", None, None, None, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as item:
        item.write(protected)
    os.replace(item.name, path)


def read_mailbox(path: Path) -> Mailbox:
    import win32crypt

    _, data = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)
    return Mailbox(**json.loads(data))


class PreviewMail:
    """Open a dedicated SQLite connection only when the user requests delivery to a real address."""

    def __init__(self, accounts, path: Path = MAIL_FILE):
        self.path, self.accounts = path, accounts
        self._lock, self._stopped = threading.Lock(), threading.Event()
        self._thread = None
        self._stamp = None
        self._problem = False

    def status(self) -> str:
        if not self.path.is_file():
            return "test"
        try:
            read_mailbox(self.path)
            return "problem" if self._problem and self.path.stat().st_mtime_ns == self._stamp else "ready"
        except Exception:
            return "locked"

    def delivery(self, email: str) -> str:
        if email.endswith("@example.test"):
            return "test"
        if email.endswith(".test") or self.status() in {"test", "locked"}:
            return "unavailable"
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="local-mail", daemon=True)
                self._thread.start()
        return "smtp"

    def _run(self):
        from sqlalchemy import create_engine

        from backend.snow_app.accounts.mailer import CodeMailer, smtp_sender
        from backend.snow_app.accounts.store import AccountStore

        engine = create_engine(self.accounts.engine.url, connect_args={"timeout": 5})
        accounts = AccountStore(engine, self.accounts.keys)

        def dispatch(message):
            try:
                smtp_sender(box.host, box.port, box.user, box.password)(message)
                self._problem = False
            except Exception:
                self._problem = True
                raise OSError("local delivery failed") from None

        try:
            while not self._stopped.is_set():
                try:
                    self._stamp = self.path.stat().st_mtime_ns
                    box = read_mailbox(self.path)
                    if CodeMailer(accounts, box.sender, dispatch).run_once():
                        continue
                except Exception:
                    self._problem = True
                self._stopped.wait(1)
        finally:
            engine.dispose()

    def stop(self):
        self._stopped.set()
        if self._thread:
            self._thread.join(timeout=2)


def configure() -> None:
    """The passphrase stays in a native dialog, outside the browser, command line and environment."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("小吉终端 · 本机发信邮箱")
    root.resizable(False, False)
    form = ttk.Frame(root, padding=22)
    form.grid()
    ttk.Label(form, text="配置验证码发件箱", font=("Microsoft YaHei UI", 15, "bold")).grid(columnspan=2, sticky="w")
    ttk.Label(form, text="使用支持 SSL 的 SMTP 发件箱。只在这台电脑上生效。\n"
                        "保存后刷新小吉终端，再向自己的邮箱获取验证码。", justify="left").grid(columnspan=2, pady=(6, 16), sticky="w")
    fields = []
    for index, (label, default) in enumerate((("SMTP 主机", ""), ("SSL 端口", "465"), ("登录名", ""), ("授权码或应用密码", ""),
                                              ("发件邮箱", "")), 2):
        ttk.Label(form, text=label).grid(row=index, column=0, sticky="w", padx=(0, 12))
        field = ttk.Entry(form, width=38, show="•" if index == 5 else "")
        field.grid(row=index, column=1, sticky="ew", pady=6)
        field.insert(0, default)
        fields.append(field)
    ttk.Label(form, text="凭据由当前 Windows 用户加密保存。保存时不会发送邮件。").grid(columnspan=2, pady=(12, 14), sticky="w")

    def save():
        try:
            host, port, user, password, sender = [field.get().strip() for field in fields]
            save_mailbox(MAIL_FILE, Mailbox(host, int(port), user, password, sender))
        except Exception:
            messagebox.showerror("未能保存", "请检查发件邮箱、主机、端口和登录信息，并确认当前 Windows 用户有写入权限。")
            return
        fields[3].delete(0, "end")
        messagebox.showinfo("设置已保存", "刷新小吉终端后即可收取邮件。发信结果以实际收件为准。")
        root.destroy()

    ttk.Button(form, text="取消", command=root.destroy).grid(row=8, column=0, sticky="w")
    ttk.Button(form, text="加密保存", command=save).grid(row=8, column=1, sticky="e")
    fields[0].focus_set()
    root.mainloop()


if __name__ == "__main__":
    configure()
