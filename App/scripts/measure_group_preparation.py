"""Measure each real character's group rule preparation with an offline repository."""
import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter
from types import SimpleNamespace

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))


async def measure(service):
    from backend.snow_app.group_generation import GroupService
    group = GroupService(service)
    data = {"communication_channel": "text", "content_blocks": [{"type": "message", "text": "今天想和大家聊一聊。"}],
            "recent_history": []}
    rows = []
    for cid, card in group.sources.registry().items():
        start = perf_counter()
        task = asyncio.create_task(asyncio.to_thread(group._speaker_profile, cid, data))
        ticks, intervals, last = 0, [], start
        while not task.done():
            await asyncio.wait({task}, timeout=.01)
            now = perf_counter()
            intervals.append(now - last)
            last = now
            if not task.done():
                ticks += 1
        persona, guard = task.result()
        assert persona["character_id"] == guard["character"].character_id == cid
        rows.append({"id": cid, "name": card["name"], "wall_ms": round((last - start) * 1000, 2),
                     "heartbeat_ticks_10ms": ticks, "max_observed_interval_ms": round(max(intervals) * 1000, 2)})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.data_root.resolve(strict=True)
    digest = sha256((root / "manifest.json").read_bytes()).hexdigest()
    if digest != "fc29b289e717ce767745d2496d3d7a8dbef726c01a132b74b23fd34e11ba460d":
        parser.error("expected the approved 2026.12.01.1 data release")
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    for line in (APP / "ops/candidate-flags/2.0.0.env").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            os.environ[key] = value
    from backend.snow_app.config import Settings
    from backend.snow_app.mvp_service import MVPService
    from backend.snow_app.public_service import StatelessConversationStore
    from backend.snow_app.repository import RuntimeRepository
    settings = Settings(root, root, False, "", [])
    repo = RuntimeRepository(settings)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as work:
        mvp = MVPService(settings, repo, conversation_database_path=Path(work) / "local.sqlite3",
                         conversation_store=StatelessConversationStore())
        try:
            rows = asyncio.run(measure(SimpleNamespace(mvp=mvp, repository=repo)))
        finally:
            mvp._model_http_client.close()
    assert len(rows) == 22
    report = {"data_version": "2026.12.01.1", "manifest_sha256": digest, "provider_calls": 0,
              "method": "One process, 22 sequential first visits. Each worker includes full card, style and relationship rules. Local source files; no retrieval services or model calls.", "characters": rows}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
