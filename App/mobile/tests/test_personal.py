"""No Windows profile, real credential, device, endpoint or private data in these checks."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from mobile.personal import enrollment, pair, release

CODE = "ABCDEFGHJKLMNPQRSTUB"
SAMPLE = bytes(range(32))
FIXTURE = (
    "584a504149523031000000006553f100000102030405060708090a0b0c0d0e0f"
    "000102030405060708090a0beafa5cd00898ec23f0fbd57a4973b9e90e84f9a10a50ba3f"
    "4123209e8cde6d6d90a315977218860bd2ea7ae9b08f4760"
)


def test_android_enrollment_fixture(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(enrollment, "time", SimpleNamespace(time=lambda: 1700000000))
    monkeypatch.setattr(enrollment, "os", SimpleNamespace(urandom=lambda n: bytes(range(n))))
    assert enrollment.seal("abcde-fghjk lmnpq rstub", SAMPLE.hex()).hex() == FIXTURE


@pytest.mark.parametrize("bad", ["", "I" * 20, "1" * 20, CODE + "\n", CODE[:-1] + "A", CODE + "中文"])
def test_mistyped_codes_never_open_windows_configuration(tmp_path, bad):
    reader = Mock()
    with pytest.raises(ValueError):
        enrollment.issue(bad, tmp_path / "source", tmp_path, reader)
    reader.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_encrypted_files_get_distinct_names_and_never_print_private_material(tmp_path, capsys):
    source = tmp_path / "source"
    reader = Mock(return_value=SAMPLE.hex())
    paths = {enrollment.issue(CODE, source, tmp_path, reader) for _ in range(2)}
    assert len(paths) == 2 and len({path.read_bytes() for path in paths}) == 2
    for path in paths:
        data = path.read_bytes()
        assert len(data) == 92 and path.suffix == ".xjpair"
        assert CODE.encode() not in data and SAMPLE not in data and SAMPLE.hex().encode() not in data
    assert capsys.readouterr() == ("", "")


def test_wrong_configuration_leaves_no_output(tmp_path):
    with pytest.raises(ValueError):
        enrollment.issue(CODE, tmp_path / "source", tmp_path, lambda _: SAMPLE.hex() + "; Domain=test")
    assert not list(tmp_path.iterdir())


def test_configured_authority_is_not_a_browser_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert pair.configured_entry().is_relative_to(tmp_path)
    assert pair.configured_entry().parts[-3:] == ("runtime", "owner-200", "owner.dpapi")
    assert pair.ORIGIN == "https://snow.xiaob.dev/"
    text = Path(pair.__file__).read_text("utf-8")
    assert "getpass" not in text and "clipboard" not in text and "get_cookies" not in text


def test_damaged_signing_profile_never_rotates_or_overwrites_keys(tmp_path, monkeypatch):
    missing = tmp_path / "missing"
    with pytest.raises(ValueError):
        release.signing_identity(missing)
    assert not missing.exists()
    old = tmp_path / "release.p12"
    old.write_bytes(b"prior identity")
    keytool = Mock()
    monkeypatch.setattr(release, "command", keytool)
    with pytest.raises(ValueError):
        release.signing_identity(tmp_path)
    keytool.assert_not_called()
    assert old.read_bytes() == b"prior identity"


def test_scheme_checks_fail_on_debug_certs_or_an_unverified_block():
    for scheme in (2, 3):
        report = (
            f"Verified using v{scheme} scheme (APK Signature Scheme v{scheme}): true\n"
            "Number of signers: 1\nSigner #1 certificate SHA-256 digest: " + "ab" * 32
        )
        assert release.check_scheme(report, scheme) == "ab" * 32
        with pytest.raises(RuntimeError):
            release.check_scheme(report, 5 - scheme)
        with pytest.raises(RuntimeError):
            release.check_scheme(report + "\nAndroid Debug", scheme)
        with pytest.raises(RuntimeError):
            release.check_scheme(report.replace("true", "false"), scheme)


def test_gui_only_issues_when_user_chooses_destination(tmp_path, monkeypatch):
    import os

    if os.name != "nt":
        pytest.skip("Windows GUI")
    import tkinter as tk
    from tkinter import filedialog, messagebox

    source = tmp_path / "synthetic.owner"
    source.write_bytes(b"fake")
    read = Mock(return_value=SAMPLE.hex())
    directory = Mock(side_effect=["", str(tmp_path)])
    monkeypatch.setattr(filedialog, "askdirectory", directory)
    monkeypatch.setattr(messagebox, "showinfo", Mock())
    window = tk.Tk()
    window.withdraw()
    fields, confirm, error = pair.open_window(window, tmp_path, source, read)
    confirm.invoke()
    assert error.get() and not read.called and not directory.called
    for i, box in enumerate(fields):
        box.insert(0, CODE[5 * i : 5 * i + 5].lower())
    confirm.invoke()
    read.assert_not_called()
    confirm.invoke()
    read.assert_called_once_with(source)
    files = list(tmp_path.glob("*.xjpair"))
    assert len(files) == 1 and files[0].stat().st_size == enrollment.SIZE
