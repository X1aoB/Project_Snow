"""Real link resolution against a disposable backup tree, with no external commands."""
import os
import stat

import pytest

from .test_ops_recovery import backup_environment, maintenance, recovery_backup  # noqa: F401
from .test_release_state import portable_metadata_checks, state, write  # noqa: F401


def test_backup_refuses_redirected_records_before_dump_or_archiving(backup_environment, tmp_path):
    paths = backup_environment
    records, outside = paths.root / "cloud-records", tmp_path / "other-fixture"
    write(paths.secrets / "accounts/public_account_keys", "fixture")
    records.mkdir()
    assert records in recovery_backup.outside_database(paths)
    records.rmdir()
    outside.mkdir()
    sentinel = outside / "unchanged"
    sentinel.write_bytes(b"synthetic")
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside), str(records))
        assert records.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    else:
        records.symlink_to(outside, target_is_directory=True)
        assert records.is_symlink()

    def forbidden(*args):
        pytest.fail("redirected records reached a backup operation")

    try:
        assert records.is_dir() and records.resolve() == outside.resolve() != records
        with pytest.raises(maintenance.MaintenanceError, match="Cloud records must be a real directory"):
            recovery_backup.backup(paths, execute=forbidden, dump_writer=forbidden, dump_consumer=forbidden)
        assert not (paths.root / "backups/staging").exists()
    finally:
        # Unlink the temporary junction itself only. Never traverse the target.
        if os.name == "nt":
            records.rmdir()
        else:
            records.unlink()
    assert sentinel.read_bytes() == b"synthetic"
