"""Synthetic Git, pack, APK and command fixtures. Never open a user profile or use a real signer."""

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mobile.personal import pack, release, release_pack
from scripts import prepare_public_frontend as ui

HEAD = "c" * 40
BADGING = """package: name='com.projectsnow.mobile' versionCode='13' versionName='2.1.0'
sdkVersion:'29'
targetSdkVersion:'36'
uses-permission: name='android.permission.INTERNET'
uses-permission: name='android.permission.POST_NOTIFICATIONS'
uses-permission: name='android.permission.ACCESS_NETWORK_STATE'
uses-permission: name='android.permission.RECEIVE_BOOT_COMPLETED'
uses-permission: name='android.permission.FOREGROUND_SERVICE'
uses-permission: name='android.permission.FOREGROUND_SERVICE_DATA_SYNC'
uses-permission: name='android.permission.REQUEST_INSTALL_PACKAGES'
uses-permission: name='com.projectsnow.mobile.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION'
"""


@pytest.fixture
def base(tmp_path, monkeypatch):
    folder = tmp_path / "base"
    old = b"synthetic old entry"
    entry = "/app." + pack.sha(old)[:16] + ".js"
    files = {}
    pack.write_asset(folder, files, entry, old)
    raw = ui._canonical({"entry": entry, "source": "a" * 40, "sets": {"ui": {"count": 1}}, "files": files})
    (folder / "pack.json").write_bytes(raw)
    monkeypatch.setattr(pack, "BASE_DIGEST", pack.sha(raw))
    return folder


def test_release_rebuild_uses_the_committed_selector_and_exact_git_assets(tmp_path, base, monkeypatch):
    repo = tmp_path / "repo"
    app = repo / "App"
    monkeypatch.setattr(release_pack, "REPO", repo)
    monkeypatch.setattr(pack, "REPO", repo)

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "-c", "commit.gpgSign=false", "-c", "core.autocrlf=false", *args], cwd=repo,
        ).decode().strip()

    for name, text in (
        ("public_frontend/index.html", '<script src="/app.js"></script><link href="/app.css">'),
        ("public_frontend/privacy/index.html", '<script src="/privacy/privacy.js"></script>'
                                               '<link href="/shared/immersive.css">'),
        ("public_frontend/app.js", "console.log('fixture');"),
        ("public_frontend/app.css", "body { color: red; }"),
        ("public_frontend/privacy/privacy.js", "void 0;"),
        ("frontend/shared/immersive.css", "body { margin: auto; }"),
        ("frontend/assets/immersive/scenes/generic.svg", "<svg/>"),
        ("backend/snow_app/__init__.py", "# fixture"),
        ("migrations/fixture.py", "# fixture"),
        ("config/fixture.txt", "fixture"),
    ):
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    (app / "scripts").mkdir()
    shutil.copyfile(Path(ui.__file__).with_name("fingerprint_public_frontend.py"), app / ui.FINGERPRINT)
    git("init", "-q")

    def commit(version):
        selector = {"schema_version": "project-snow-public-frontend-release-1", "edition": "current",
                    "compat_version": "compat-096-r1", "current_version": version}
        (app / ui.SELECTOR).write_bytes(ui._canonical(selector))
        git("add", ".")
        git("commit", "-qm", "synthetic release selector")
        return git("rev-parse", "HEAD")

    old = commit("2.0.0")
    with pytest.raises(ValueError, match="selector"):
        release_pack.rebuild(base, old)
    revision = commit("2.1.0")
    with pytest.raises(ValueError, match="checked-out"):
        release_pack.rebuild(base, old)
    output = tmp_path / "pack"
    report = release_pack.rebuild(base, revision, output, tmp_path / "reference")
    assert release_pack.rebuild(base, revision) == report
    assert report["index"] == release.digest(output / "pack.json")
    assert report["files"] == 6 and report["release"]["asset_count"] == 5
    index = json.loads((output / "pack.json").read_bytes())
    assert index["release"]["selector_sha256"] == release.digest(app / ui.SELECTOR)
    assert "candidate" not in index and index["public200"]["index"] == pack.BASE_DIGEST
    assert not (output / "resident/index.html").exists()
    with pytest.raises(FileExistsError):
        release_pack.rebuild(base, revision, output)
    with pytest.raises(ValueError, match="read-only"):
        release_pack.rebuild(base, revision, base / "output")
    (app / "public_frontend/app.js").write_text("uncommitted", "utf-8")
    with pytest.raises(ValueError, match="commit the mobile"):
        release_pack.rebuild(base, revision)


def signer_report(scheme, cert=release.CERTIFICATE):
    return (
        f"Verified using v{scheme} scheme (APK Signature Scheme v{scheme}): true\r\n"
        f"Number of signers: 1\r\nSigner #1 certificate SHA-256 digest: {cert}\r\n"
    )


@pytest.fixture
def lab(tmp_path, base, monkeypatch):
    unsigned = tmp_path / "unsigned.apk"
    monkeypatch.setattr(release, "UNSIGNED", unsigned)
    monkeypatch.setattr(release, "signing_home", lambda: pytest.fail("never read a profile"))
    monkeypatch.setattr(release_pack, "check_source", lambda revision: None)
    script = b"fixture"
    entry = "/app." + pack.sha(script)[:16] + ".js"
    proof = dict(app_version="2.1.0", source_commit=HEAD, entry=entry, asset_count=1,
                 bundle_sha256="a" * 64, ui_assets_sha256="b" * 64, selector_sha256="c" * 64)
    monkeypatch.setattr(release_pack, "public_ui", lambda work, revision: (proof, {entry: script}))
    folder = tmp_path / "pack"
    report = release_pack.rebuild(base, HEAD, folder)
    index = (folder / "pack.json").read_bytes()

    def make(*, raw=index, dex=report["index"].encode(), extra=None):
        with zipfile.ZipFile(unsigned, "w") as apk:
            apk.writestr("assets/pack.json", raw)
            apk.writestr("classes.dex", dex)
            for name in release.BRIDGE:
                apk.writestr("assets/" + name, (release.ANDROID / "src/release/assets" / name).read_bytes())
            for path in (folder / "resident").glob("*.js"):
                apk.writestr("assets/resident/" + path.name, path.read_bytes())
            if extra is not None:
                apk.writestr(extra, b"unexpected")

    make()

    def command(args):
        if args[0].name == "aapt.exe":
            return BADGING
        if args[0].name == "zipalign.exe":
            assert args[1:-1] == ["-c", "-P", "16", "4"]
            return ""
        assert "verify" in args and "--print-certs" in args
        return signer_report(2 if "--min-sdk-version" in args else 3)

    def fake_sign(source, out, jdk, tools):
        shutil.copyfile(source, out)
        with zipfile.ZipFile(out, "a") as apk:
            apk.comment = b"synthetic signed archive"

    signer = Mock(side_effect=fake_sign)
    monkeypatch.setattr(release, "_sign", signer)
    monkeypatch.setattr(release, "command", command)
    receipt = tmp_path / "audit.json"
    inputs = dict(base=base, revision=HEAD, tools=tmp_path)
    audit = dict(inputs, index=report["index"], receipt=receipt)
    candidate, delivery = tmp_path / "candidate", tmp_path / "delivery"

    def review():
        result = release.audit(**audit)
        assert result["receipt_sha256"] == release.digest(receipt)
        return dict(inputs, receipt=receipt, receipt_sha256=result["receipt_sha256"], jdk=tmp_path)

    return SimpleNamespace(
        tmp_path=tmp_path, unsigned=unsigned, base=base, report=report, index=index, make=make,
        signer=signer, audit=audit, candidate=candidate, delivery=delivery, receipt=receipt, review=review,
    )


def test_local_delivery_reuses_only_the_exact_signed_candidate_and_legacy_feed(lab):
    pins = lab.review()
    with pytest.raises(FileExistsError):
        lab.review()
    signed = release.sign(lab.candidate, **pins)
    pins["apk_sha256"] = signed["sha256"]
    assert signed["sha256"] != signed["unsigned_sha256"]
    assert signed["pack_sha256"] == lab.report["index"] and signed["head"] == HEAD
    assert not (lab.candidate / "current.json").exists()
    assert release.verify(lab.candidate, **pins) == signed
    with pytest.raises(ValueError, match="pin mismatch"):
        release.feed(lab.delivery, candidate=lab.candidate, **{**pins, "apk_sha256": "0" * 64})
    assert not lab.delivery.exists()
    delivery = release.feed(lab.delivery, candidate=lab.candidate, **pins)
    assert release.verify(lab.delivery, with_feed=True, **pins) == delivery
    lab.signer.assert_called_once()
    assert release.APK == "Xiaoji-2.1.0-13.apk"
    assert release.digest(lab.delivery / release.APK) == release.digest(lab.candidate / release.APK)
    feed = lab.delivery / "current.json"
    assert delivery["metadata_sha256"]["current.json"] == release.digest(feed)
    assert json.loads(feed.read_bytes()) == {
        "version": "2.1.0", "code": 13, "package": "com.projectsnow.mobile", "debuggable": False,
        "apk_bytes": (lab.delivery / release.APK).stat().st_size, "sha256": pins["apk_sha256"],
        "signer_sha256": "503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce",
    }
    assert feed.stat().st_size <= 16384
    with pytest.raises(FileExistsError):
        release.feed(lab.delivery, candidate=lab.candidate, **pins)
    feed.write_bytes(b"{}")
    with pytest.raises(ValueError, match="metadata"):
        release.verify(lab.delivery, with_feed=True, **pins)
    (lab.candidate / "extra").write_bytes(b"unapproved")
    with pytest.raises(ValueError, match="metadata"):
        release.verify(lab.candidate, **pins)


@pytest.mark.parametrize("fault", [
    "baseline", "asset", "receipt", "pin", "forged", "apk", "same-size", "revision",
])
def test_failure_before_identity_access(lab, fault):
    pins = lab.review()
    if fault == "baseline":
        (lab.base / "pack.json").write_bytes(b"{}")
    elif fault == "asset":
        next((lab.base / "resident").glob("*.js")).write_bytes(b"changed")
    elif fault == "receipt":
        lab.receipt.write_bytes(b"{}")
    elif fault == "pin":
        pins["receipt_sha256"] = "0" * 64
    elif fault == "forged":
        data = json.loads(lab.receipt.read_bytes())
        data["resident"]["index"] = "0" * 64
        lab.receipt.write_bytes(ui._canonical(data) + b"\n")
        pins["receipt_sha256"] = release.digest(lab.receipt)
    elif fault == "apk":
        lab.unsigned.write_bytes(lab.unsigned.read_bytes() + b"\n")
    elif fault == "same-size":
        raw = bytearray(lab.unsigned.read_bytes())
        raw[10] ^= 1  # Local ZIP timestamp only. The uncompressed payload is unchanged.
        lab.unsigned.write_bytes(raw)
    elif fault == "revision":
        pins["revision"] = "1" * 40
    with pytest.raises(ValueError):
        release.sign(lab.candidate, **pins)
    lab.signer.assert_not_called()
    assert not lab.candidate.exists()


def test_audit_rejects_nonrelease_or_stale_native_inputs(lab):
    with pytest.raises(ValueError, match="reviewed pack"):
        release.audit(**{**lab.audit, "index": "0" * 64})
    index = json.loads(lab.index)
    proof = index.pop("release")
    for data in (index, dict(index, candidate=proof), dict(index, candidate=proof, release=proof)):
        lab.make(raw=ui._canonical(data))
        with pytest.raises(ValueError, match="unapproved resident"):
            lab.review()
    lab.make(dex=b"development dex")
    with pytest.raises(ValueError, match="native build"):
        lab.review()
    for extra in ("notes.p12", "META-INF/CERT.RSA", "assets/unknown"):
        lab.make(extra=extra)
        with pytest.raises(ValueError):
            lab.review()
    assert not lab.receipt.exists()
    lab.signer.assert_not_called()


@pytest.mark.parametrize("change", [
    BADGING.replace("versionCode='13'", "versionCode='12'"),
    BADGING.replace("versionName='2.1.0'", "versionName='2.0.0'"),
    BADGING.replace("com.projectsnow.mobile", "com.projectsnow.mobile.internal"),
    BADGING + "uses-permission-sdk-23: name='android.permission.CAMERA'\n",
    BADGING + "application-debuggable\n",
    BADGING + "A: android:testOnly(0x01010272)=(type 0x12)0xffffffff\n",
])
def test_audit_rejects_bad_android_manifest(lab, change, monkeypatch):
    monkeypatch.setattr(release, "command", lambda args: change)
    with pytest.raises(ValueError, match="unexpected Android"):
        lab.review()
    assert not lab.receipt.exists()


def test_signed_dex_must_match_the_audited_payload(lab):
    pins = lab.review()

    def different(source, out, jdk, tools):
        lab.make(dex=lab.report["index"].encode() + b"change")
        shutil.copyfile(lab.unsigned, out)

    lab.signer.side_effect = different
    with pytest.raises(ValueError, match="signed payload"):
        release.sign(lab.candidate, **pins)
    assert not lab.candidate.exists()


def test_unexpected_signer_sidecar_never_reaches_the_candidate(lab):
    pins = lab.review()

    def extra(source, out, jdk, tools):
        shutil.copyfile(source, out)
        out.with_suffix(".idsig").write_bytes(b"unexpected sidecar")

    lab.signer.side_effect = extra
    with pytest.raises(ValueError, match="metadata"):
        release.sign(lab.candidate, **pins)
    assert not lab.candidate.exists()


def test_different_signer_or_multiple_signers_never_pass(lab, monkeypatch):
    for v2, v3 in (("1" * 64, release.CERTIFICATE), ("1" * 64, "1" * 64)):
        reports = iter([signer_report(3, v3), signer_report(2, v2)])
        monkeypatch.setattr(release, "command", lambda args: next(reports))
        with pytest.raises(RuntimeError, match="identities"):
            release.verify_signature(lab.unsigned, lab.tmp_path, lab.tmp_path)
    with pytest.raises(RuntimeError):
        release.check_scheme(signer_report(3).replace("signers: 1", "signers: 10"), 3)


@pytest.mark.parametrize(("operation", "missing"), [
    ("sign", "--receipt"),
    ("sign", "--receipt-sha256"),
    ("verify", "--apk-sha256"),
    ("feed", "--apk-sha256"),
])
def test_cli_requires_independent_review_inputs(operation, missing, monkeypatch, capsys):
    flags = {"--base": "base", "--revision": HEAD, "--jdk": "jdk", "--tools": "tools",
             "--receipt": "audit.json", "--receipt-sha256": "a" * 64}
    if operation in {"verify", "feed"}:
        flags["--apk-sha256"] = "b" * 64
    if operation == "feed":
        flags["--candidate"] = "candidate"
    del flags[missing]
    args = [value for pair in flags.items() for value in pair]
    monkeypatch.setattr(sys, "argv", ["release.py", operation, "out", *args])
    monkeypatch.setattr(release, "signing_home", lambda: pytest.fail("never read a profile"))
    with pytest.raises(SystemExit) as failure:
        release.main()
    assert failure.value.code == 2 and missing in capsys.readouterr().err
