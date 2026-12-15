"""Local Windows console. Hand off the gate and pairing code through a private stdin pipe only."""
from __future__ import annotations

from getpass import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from .open_owner_console import LOCAL, unlock
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from open_owner_console import LOCAL, unlock


def main() -> int:
    if os.name != "nt" or not sys.flags.isolated or not sys.stdin.isatty() or len(sys.argv) != 1:
        return 2
    node = Path(os.environ["ProgramFiles"]) / "nodejs" / "node.exe"
    bridge = Path(__file__).resolve().with_name("owner_connector.mjs")
    if not node.is_file() or not bridge.is_file() or bridge.is_symlink():
        print("请检查 Node.js 22 和专属订阅连接器是否安装完整。")
        return 2
    print("在专属窗口打开设置，进入 Codex 订阅，生成一次配对码。连接期间请保留本窗口。")
    code = getpass("粘贴配对码后按回车，输入不会显示  ").strip()
    if not re.fullmatch("[A-Za-z0-9_-]{32,64}", code):
        print("配对码格式不正确。")
        return 2
    packet = json.dumps({"gate": unlock(LOCAL / "owner.dpapi"), "code": code}).encode()
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith(
        ("NODE_", "OPENAI_", "DEBUG", "SSLKEYLOGFILE", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"))}
    return subprocess.run([str(node), str(bridge)], input=packet, cwd=bridge.parent,
                          env=env, shell=False, close_fds=True, check=False).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        print("已停止连接。")
        raise SystemExit(130)
    except Exception:
        print("请使用设置专属入口的 Windows 账号，检查本机入口文件。")
        raise SystemExit(1)
