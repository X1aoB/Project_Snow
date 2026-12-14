"""Full pg_dump -> independent pg_restore -> authenticated reads. Requires local PostgreSQL tools."""
import json
import os
from pathlib import Path

import pytest

from ops import cloud_restore_drill as drill
from tests.test_cloud_restore_drill import sample, snapshot
from tests.test_postgres_integration import migrate


@pytest.mark.skipif(not os.getenv("SNOW_DRILL_PG_BIN"), reason="needs private initdb and pg_restore binaries")
def test_real_postgres_cloud_restore(tmp_path, capsys):
    binaries = Path(os.environ["SNOW_DRILL_PG_BIN"])
    root = tmp_path / "srv/project-snow/cloud-records"
    with drill.scratch_database(binaries) as (engine, env):
        migrate(engine)
        sample(engine, root)
        dump = snapshot(tmp_path, lambda path: drill.run_pg(binaries, "pg_dump", "--format=custom", "--file", path, env=env))
    args = [str(tmp_path), "--pg-bin", str(binaries)]
    assert drill.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["decryption_exercised"]
    assert report["accounts"] == report["spaces"] == 2
    assert report["blocks"] == 4 and report["records"] == 6
    key_file = tmp_path / "etc/project-snow/secrets/accounts/public_account_keys"
    key_file.write_text(key_file.read_text(encoding="ascii").split(",")[0], encoding="ascii")
    assert drill.main(args) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]
    # Reject a damaged dump before restoring or attempting any decryption.
    with dump.open("ab") as output:
        output.write(b"x")
    assert drill.main(args) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "dump_digest"
