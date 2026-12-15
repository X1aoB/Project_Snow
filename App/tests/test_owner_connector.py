"""Only synthetic pipe / clipboard data, no system key store, network or signed-in CLI."""
import io
import json
from pathlib import Path
import subprocess
import time

import pytest

from scripts import run_owner_connector as owner


CODE = "z" * 41 + "-_"


def test_code_validation_and_no_secrets_on_command_line(monkeypatch):
    assert owner.pairing_code(" \n" + CODE[:11] + "\r\n" + CODE[11:] + "\t") == CODE
    for text in ("", CODE[:-1], CODE + "x", "https://localhost/" + CODE, "中" + CODE[1:]):
        with pytest.raises(ValueError):
            owner.pairing_code(text)
    sentinel = "a" * 64
    monkeypatch.setenv("NODE_OPTIONS", "forbidden")
    monkeypatch.setenv("OPENAI_API_KEY", "forbidden")
    monkeypatch.setenv("HTTPS_PROXY", "forbidden")
    packet = bytearray()

    class Pipe:
        def write(self, body):
            packet.extend(body)

        def close(self):
            pass

    class Process:
        stdin = Pipe()

    def spawn(args, **kw):
        assert args == ["node", "bridge.mjs"]
        assert kw["shell"] is False and kw["stdin"] == subprocess.PIPE
        assert "forbidden" not in kw["env"].values()
        return Process()

    monkeypatch.setattr(subprocess, "Popen", spawn)
    owner.command(Path("node"), Path("bridge.mjs"), CODE, read_gate=lambda _: sentinel)
    assert json.loads(packet) == {"gate": sentinel, "code": CODE}
    assert owner.status(CODE) is None
    assert CODE not in owner.status("snow-error " + CODE)[1]
    assert owner.status("连接成功 " + CODE)[0] == "ready"
    assert CODE not in owner.status("连接成功 " + CODE)[1]


def test_paste_is_explicit_single_flight_and_retryable(monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("headless host")
    root.withdraw()
    reads, starts = [], []
    monkeypatch.setattr(root, "clipboard_get", lambda: reads.append(1) or CODE)

    class Process:
        def __init__(self):
            self.stdout = io.BytesIO(b"snow-error subscription_pairing_expired\n")

        def wait(self):
            return 1

    def start(_node, _bridge, text):
        starts.append(text)
        return Process()

    try:
        paste, submit, field, info = owner.connect_window(root, None, None, start=start)
        field.insert(0, "short")
        submit.invoke()
        assert not reads and not starts and "43" in info.cget("text")
        paste.invoke()
        paste.invoke()
        assert len(reads) == 1 and starts == [CODE] and field.get() == ""
        end = time.monotonic() + 3
        while paste.cget("state") == "disabled" and time.monotonic() < end:
            root.update()
            time.sleep(0.01)
        assert "过期" in info.cget("text") and CODE not in info.cget("text")
        field.insert(0, CODE)
        submit.invoke()
        assert starts == [CODE, CODE] and len(reads) == 1
    finally:
        root.destroy()
