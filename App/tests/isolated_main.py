"""Load the local ASGI app once per test process, with no shared chat or agent files.

The local entry point constructs both stores during import. A class fixture
or per-test monkeypatch would run after xdist workers have already seeded them.
"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

_runtime = TemporaryDirectory(prefix="snow-local-api-test-")
root = Path(_runtime.name)
with patch.dict(os.environ, {
    "APP_RUNTIME": str(root),
    "DATA_ROOT": str(root / "Data"),
    "MVP_CHAT_DATABASE_PATH": str(root / "chat" / "conversations.sqlite3"),
    "LOCAL_LEGACY_ENABLED": "false",
}):
    from backend.snow_app import main as snow_main
