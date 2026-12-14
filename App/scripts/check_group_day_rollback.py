"""Read the signed rc.05 code and replay old/new/old group snapshots in temporary storage."""
import argparse
import asyncio
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

BASE = "44be9765a8dd747ce2714bb3da6c182162c6824d"
APP = Path(__file__).resolve().parents[1]
IDS = ["000000000001", "000000000002"]


async def worker(source, temp, phase):
    sys.path.insert(0,str(source))
    from backend.snow_app.public_store import PublicStore
    from tests.group_fixtures import Harness, envelope, events, utterance
    store = PublicStore("sqlite+pysqlite:///" + (temp / "fixture.sqlite").as_posix())
    if phase == "old":
        store.create_schema()
    h = Harness([json.dumps(utterance())], store=store)
    h.settings.group_features = ("mentions",)
    h.settings.session_memory_v2 = False
    h.settings.openai_parameter_adapter = "off"
    h.settings.subscription_enabled = False
    original = envelope()
    original["protocol"] = "public-group-chat-v2"
    original["chat"].update(members=IDS,mention=IDS[0])
    try:
        if phase == "old":
            assert "state" in dict(events(await h.post(original)))
            assert 1 <= len(h.provider.calls) <= 4
        elif phase == "new":
            assert dict(events(await h.post(original,recovery=True)))["state"]["idempotent_replay"]
            from datetime import datetime
            from unittest.mock import patch
            from zoneinfo import ZoneInfo
            modern = original["chat"]
            modern.update(request_id="279d7421-a847-875b-a595-719c107a3d31",
                continuity_nonce="2c541699-f02d-4918-95b3-a4ea966f8688",continuity_decision="start_today",
                expected_site_day="2026-12-06")
            with patch("backend.snow_app.group_routes.site_now",
                       return_value=datetime(2026,12,6,tzinfo=ZoneInfo("Asia/Hong_Kong"))):
                state = dict(events(await h.post(original)))["state"]
            assert state["site_day"] == "2026-12-06" and 1 <= len(h.provider.calls) <= 4
        else:
            original["chat"]["request_id"] = "279d7421-a847-875b-a595-719c107a3d31"
            original["chat"].pop("credential",None)
            state = dict(events(await h.post(original,recovery=True)))["state"]
            assert state["idempotent_replay"] and len(state["utterances"]) == 1
            assert len(h.provider.calls) == 0
    finally:
        await h.close()
        store.engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=["old","new","rollback"])
    parser.add_argument("--source", type=Path)
    parser.add_argument("--fixture", type=Path)
    args = parser.parse_args()
    if args.phase:
        asyncio.run(worker(args.source,args.fixture,args.phase))
        return
    subprocess.run(["git","verify-commit",BASE],cwd=APP,check=True,capture_output=True)
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        archive = subprocess.check_output(["git","archive","--format=zip",BASE,"App/backend","App/config",
            "App/docs/group-chat-v1/examples.json","App/tests/__init__.py","App/tests/group_fixtures.py"],cwd=APP.parent)
        with zipfile.ZipFile(io.BytesIO(archive)) as files:
            files.extractall(temp / "rc05")
        for phase in ("old","new","rollback"):
            source = APP if phase == "new" else temp / "rc05" / "App"
            subprocess.run([sys.executable,"-B",__file__,"--phase",phase,"--source",str(source),
                            "--fixture",str(temp)],cwd=source,check=True)
            print(phase + ": passed")


if __name__ == "__main__":
    main()
