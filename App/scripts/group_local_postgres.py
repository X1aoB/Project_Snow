"""Start/stop the explicitly approved, isolated PostgreSQL test installation.

No downloads, production configuration discovery or shared database operations.
"""
import argparse
import json
from pathlib import Path
import subprocess
import socket

APP = Path(__file__).resolve().parents[1]
ROOT = APP / "runtime" / "group-chat-tools"


def run(tool_root, name, *args):
    return subprocess.run([str(tool_root / "bin" / (name + ".exe")), *map(str, args)],
                          check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "stop", "status"))
    parser.add_argument("--tool-root", type=Path, default=ROOT / "pgsql",
                        help="Read-only, previously approved PostgreSQL installation")
    parser.add_argument("--data-root", type=Path, default=ROOT,
                        help="Private data/log directory within this worktree's App/runtime")
    parser.add_argument("--port", type=int, default=55439)
    args = parser.parse_args()
    root = args.data_root.resolve()
    tools = args.tool_root.resolve()
    runtime = (APP / "runtime").resolve()
    if root == runtime or not root.is_relative_to(runtime):
        raise RuntimeError("data root must be a private directory in this worktree's App/runtime")
    data = (root / "cluster").resolve()
    if not data.is_relative_to(root) or not 1024 <= args.port <= 65535:
        raise RuntimeError("invalid isolated cluster path or port")
    marker = root / "cluster-owner.json"
    expected = {"app": str(APP.resolve()), "data": str(data), "port": args.port,
                "tool_root": str(tools), "host": "127.0.0.1"}
    if marker.exists():
        if json.loads(marker.read_text(encoding="utf-8")) != expected:
            raise RuntimeError("cluster ownership/options mismatch; refusing to control another instance")
    elif data.exists() or args.action != "start":
        raise RuntimeError("unowned cluster; refusing to control an existing instance")
    if args.action == "start":
        with socket.socket() as check:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                check.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            check.bind(("127.0.0.1", args.port))
        if not data.exists():
            root.mkdir(parents=True, exist_ok=True)
            run(tools, "initdb", "-D", data, "-U", "snow_group_test", "--auth=trust", "--encoding=UTF8", "--locale=C")
            (data / "pg_hba.conf").write_text("host all all 127.0.0.1/32 trust\n", encoding="ascii")
            with (data / "postgresql.conf").open("a", encoding="ascii") as f:
                f.write(f"\nlisten_addresses = '127.0.0.1'\nport = {args.port}\nmax_connections = 30\nshared_buffers = '32MB'\n")
                # Test data only: nothing here has to survive a power cut. Stopping or killing the server is still safe.
                f.write("fsync = off\nfull_page_writes = off\n")
            marker.write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
        run(tools, "pg_ctl", "-D", data, "-l", root / "postgres.log", "-w", "start")
        print(f"TEST_POSTGRES_URL=postgresql+psycopg://snow_group_test@127.0.0.1:{args.port}/postgres")
    elif args.action == "stop":
        run(tools, "pg_ctl", "-D", data, "-w", "-m", "fast", "stop")
    else:
        run(tools, "pg_ctl", "-D", data, "status")


if __name__ == "__main__":
    main()
