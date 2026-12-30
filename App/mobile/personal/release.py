"""Package one public Android release using the established offline identity.

No website session, production operation or upload. Keep the original signing
identity outside both the worktree and the delivery. An incomplete key set is
an error, not an invitation to rotate the app identity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mobile.personal import pack, release_pack
from mobile.personal.release_pack import CODE, VERSION
from mobile.personal.windows import _protect, write_new
from scripts import prepare_public_frontend as ui
from scripts.build_output import finish_directory

REPO = Path(__file__).resolve().parents[3]
ANDROID = REPO / "App/mobile/android/app"
APPID = "com.projectsnow.mobile"
PACK_SHA256 = pack.BASE_DIGEST  # Historical 2.0 inventory only.
CERTIFICATE = "503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce"
BRIDGE = (
    "letter.js",
    "phone.css",
    "phone.js",
    "site-events.js",
    "site-142.js",
    "site-141.js",
    "site-sync.js",
    "web-files.js",
)
APK = f"Xiaoji-{VERSION}-{CODE}.apk"
ALIAS = "xiaojimobile"
UNSIGNED = ANDROID / "build/outputs/apk/release/app-release-unsigned.apk"
MAX_APK = 768 * 1024 * 1024
FEED_FIELDS = ("version", "package", "code", "sha256", "signer_sha256", "debuggable", "apk_bytes")


def command(args, *, stdin=b"", extra=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"SYSTEMROOT", "PATH", "TEMP", "TMP", "COMSPEC", "USERPROFILE", "LOCALAPPDATA"}
    }
    env.update(extra or {})
    completed = subprocess.run(args, env=env, input=stdin, capture_output=True, timeout=120)
    if completed.returncode:
        raise RuntimeError(f"{Path(args[0]).name} step failed ({completed.returncode})")
    return completed.stdout.decode("utf-8", errors="replace")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def signing_home() -> Path:
    if os.name != "nt":
        raise RuntimeError("Windows required")
    base = Path(os.environ["LOCALAPPDATA"])
    if not base.is_absolute():
        raise ValueError("missing user directory")
    directory = base / "ProjectSnow/AndroidSigning" / APPID
    if directory.resolve() != directory or directory.is_relative_to(REPO):
        raise ValueError("unexpected key location")
    return directory


def signing_identity(directory: Path):
    store = directory / "release.p12"
    sealed = directory / "release.dpapi"
    fingerprint = directory / "identity.sha256"
    for entry in (store, sealed, fingerprint):
        if entry.is_symlink() or not entry.is_file():
            raise ValueError("restore the original release identity")
    if digest(store) != fingerprint.read_text("ascii"):
        raise ValueError("signing identity changed")
    password = _protect(sealed.read_bytes(), opening=True)
    if not re.fullmatch(b"[a-f0-9]{64}", password):
        raise ValueError("invalid key")
    return store, password


def verify_pack(archive: zipfile.ZipFile, *, development_digest: str | None = None,
                resident: dict | None = None) -> dict:
    if resident is not None and development_digest is not None:
        raise ValueError("do not mix release and development inputs")
    expected_index = resident["index"] if resident is not None else development_digest or PACK_SHA256
    index = archive.read("assets/pack.json")
    if pack.sha(index) != expected_index:
        raise ValueError("unapproved resident pack")
    receipt = ui._json(index)
    if development_digest is not None and "release" in receipt:
        raise ValueError("do not mix release and development inputs")
    if resident is not None and (
        "candidate" in receipt or receipt.get("release") != resident["release"]
        or receipt["source"] != resident["source"] or receipt["entry"] != resident["entry"]
        or receipt["public200"]["index"] != pack.BASE_DIGEST
    ):
        raise ValueError("unexpected release provenance")
    paths = {"assets/resident" + url: fingerprint for url, fingerprint in receipt["files"].items()}
    required = {"assets/" + name for name in BRIDGE} | {"assets/pack.json"} | paths.keys()
    allowed = required | {"assets/dexopt/baseline.prof", "assets/dexopt/baseline.profm"}
    actual = [name for name in archive.namelist() if name.startswith("assets/")]
    if len(actual) != len(set(actual)) or not required <= set(actual) <= allowed:
        raise ValueError("missing, duplicate or unexpected APK asset")
    for name in BRIDGE:
        if archive.read("assets/" + name) != (ANDROID / "src/release/assets" / name).read_bytes():
            raise ValueError("outdated application bridge")
    for name, expected in paths.items():
        with archive.open(name) as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError("altered resident asset")
    return receipt


def _check_apk_file(apk: Path):
    if apk.is_symlink() or not apk.is_file() or not 0 < apk.stat().st_size <= MAX_APK:
        raise ValueError("expected a regular APK within the update size limit")


def verify_apk(apk: Path, tools: Path, *, development_digest: str | None = None,
               resident: dict | None = None) -> str:
    _check_apk_file(apk)
    if resident is None and not development_digest:
        raise ValueError("an exact 2.1.0 release or development pack is required")
    info = command([tools / "aapt.exe", "dump", "badging", apk])
    manifest = command([tools / "aapt.exe", "dump", "xmltree", apk, "AndroidManifest.xml"])
    test_flag = r"android:(?:testOnly|debuggable)[^=\n]*=(?:\(type [^)]+\))?(?:true|0xffffffff)"
    packages = re.findall(r"^package: (.*)$", info, re.MULTILINE)
    if (
        len(packages) != 1
        or not packages[0].startswith(f"name='{APPID}' ")
        or f"versionName='{VERSION}'" not in packages[0]
        or f"versionCode='{CODE}'" not in packages[0]
        or "application-debuggable" in info
        or "application-testOnly" in info
        or re.search(test_flag, manifest)
        or "sdkVersion:'29'" not in info
        or "targetSdkVersion:'36'" not in info
    ):
        raise ValueError("unexpected Android release")
    permissions = set(re.findall(r"uses-permission(?:-sdk-\d+)?: name='([^']+)'", info))
    if permissions != {
        "android.permission.INTERNET",
        "android.permission.POST_NOTIFICATIONS",
        "android.permission.ACCESS_NETWORK_STATE",
        "android.permission.RECEIVE_BOOT_COMPLETED",
        "android.permission.FOREGROUND_SERVICE",
        "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
        "android.permission.REQUEST_INSTALL_PACKAGES",
        APPID + ".DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION",
    }:
        raise ValueError("unexpected Android permissions")
    with zipfile.ZipFile(apk) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("duplicate APK entry")
        verify_pack(archive, development_digest=development_digest, resident=resident)
        if resident is not None:
            # The release-only Gradle field binds the native build to this
            # exact asset index. Swapping assets into a stale APK must fail.
            if not any(resident["index"].encode() in archive.read(name)
                       for name in archive.namelist() if re.fullmatch(r"classes\d*\.dex", name)):
                raise ValueError("native build does not match the release pack")
        for entry in archive.namelist():
            if entry.lower().endswith((".p12", ".pem", ".dpapi", ".der", ".jks", ".key", ".xjpair", ".env")):
                raise ValueError("unexpected enrollment or key file")
    command([tools / "zipalign.exe", "-c", "-P", "16", "4", apk])
    return info


def _sign(source: Path, out: Path, jdk: Path, tools: Path):
    store, password = signing_identity(signing_home())
    tool = [jdk / "bin/java.exe", "-jar", tools / "lib/apksigner.jar"]
    command(
        [
            *tool,
            "sign",
            "--ks",
            store,
            "--ks-key-alias",
            ALIAS,
            "--ks-pass",
            "stdin",
            "--key-pass",
            "stdin",
            "--v1-signing-enabled",
            "false",
            "--v2-signing-enabled",
            "true",
            "--v3-signing-enabled",
            "true",
            "--v4-signing-enabled",
            "false",
            "--out",
            out,
            source,
        ],
        stdin=(password + b"\n") * 2,
    )


def verify_signature(out: Path, jdk: Path, tools: Path):
    tool = [jdk / "bin/java.exe", "-jar", tools / "lib/apksigner.jar"]
    # The manifest requires API 29. apksigner skips reporting v2 if all
    # versions considered understand v3, so inspect the v2 block separately.
    verify = [*tool, "verify", "--verbose", "--print-certs"]
    primary = check_scheme(command([*verify, out]), 3)
    older = command([*verify, "--min-sdk-version", "24", "--max-sdk-version", "27", out])
    if check_scheme(older, 2) != primary or primary != CERTIFICATE:
        raise RuntimeError("signing identities differ")
    return primary


def check_scheme(check: str, scheme: int) -> str:
    lines = check.splitlines()
    certs = [line for line in lines if re.match(r"Signer #\d+ certificate SHA-256 digest:", line)]
    pattern = r"Signer #1 certificate SHA-256 digest:\s*([0-9a-f]{64})"
    cert = re.fullmatch(pattern, certs[0]) if len(certs) == 1 else None
    if (
        not cert
        or [line for line in lines if line.startswith("Number of signers:")] != ["Number of signers: 1"]
        or "Android Debug" in check
        or not re.search(rf"Verified using v{scheme} scheme [^\n]*: true", check)
    ):
        raise RuntimeError("release signature verification")
    return cert[1]


def _payload(apk: Path, *, unsigned: bool) -> str:
    """v2/v3 add a signing block, while every uncompressed ZIP member must stay identical."""
    entries = {}
    with zipfile.ZipFile(apk) as archive, apk.open("rb") as stream:
        if unsigned:
            stream.seek(archive.start_dir - 16)
            if stream.read(16) == b"APK Sig Block 42":
                raise ValueError("expected an unsigned APK")
        for name in archive.namelist():
            if re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC|SF)", name, re.IGNORECASE):
                raise ValueError("unexpected v1 signature")
            with archive.open(name) as source:
                entries[name] = hashlib.file_digest(source, "sha256").hexdigest()
    return pack.sha(ui._canonical(entries))


def _audit_record(resident: dict, sha256: str, size: int, payload: str) -> dict:
    return {
        "schema_version": "project-snow-android-pre-sign-1",
        "version": VERSION,
        "code": CODE,
        "package": APPID,
        "expected_signer_sha256": CERTIFICATE,
        "resident": resident,
        "unsigned_sha256": sha256,
        "unsigned_bytes": size,
        "payload_sha256": payload,
    }


def _inspect_unsigned(apk: Path, tools: Path, resident: dict) -> dict:
    _check_apk_file(apk)
    before = digest(apk)
    verify_apk(apk, tools, resident=resident)
    payload = _payload(apk, unsigned=True)
    if digest(apk) != before:
        raise ValueError("APK changed during inspection")
    release_pack.check_source(resident["source"])
    return _audit_record(resident, before, apk.stat().st_size, payload)


def audit(receipt: Path, *, base: Path, revision: str, index: str, tools: Path) -> dict:
    release_pack.new_output(receipt, base)
    resident = release_pack.rebuild(base, revision)
    if resident["index"] != index:
        raise ValueError("reviewed pack index differs from the release rebuild")
    record = _inspect_unsigned(UNSIGNED, tools, resident)
    raw = ui._canonical(record) + b"\n"
    write_new(receipt, raw)
    return dict(record, receipt_sha256=pack.sha(raw))


def _review(receipt: Path, receipt_sha256: str, base: Path, revision: str) -> dict:
    if receipt.is_symlink() or not receipt.is_file() or receipt.stat().st_size > 16384:
        raise ValueError("expected a regular audit receipt")
    raw = receipt.read_bytes()
    if pack.sha(raw) != receipt_sha256:
        raise ValueError("audit receipt pin mismatch")
    record = ui._json(raw)
    size = record.get("unsigned_bytes")
    hashes = [record.get(k) for k in ("unsigned_sha256", "payload_sha256")]
    if (type(size) is not int or not 0 < size <= MAX_APK
            or not all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in hashes)):
        raise ValueError("invalid unsigned APK receipt")
    resident = release_pack.rebuild(base, revision)
    expected = _audit_record(resident, record["unsigned_sha256"], size, record["payload_sha256"])
    if raw != ui._canonical(expected) + b"\n":
        raise ValueError("audit receipt differs from the release rebuild")
    return expected


def _signed_info(apk: Path, jdk: Path, tools: Path, record: dict, receipt_sha256: str,
                 apk_sha256: str | None = None) -> dict:
    _check_apk_file(apk)
    before = digest(apk)
    if apk_sha256 is not None and before != apk_sha256:
        raise ValueError("signed APK pin mismatch")
    cert = verify_signature(apk, jdk, tools)
    resident = record["resident"]
    verify_apk(apk, tools, resident=resident)
    if _payload(apk, unsigned=False) != record["payload_sha256"] or digest(apk) != before:
        raise ValueError("signed payload differs from the unsigned audit")
    release_pack.check_source(resident["source"])
    return {
        "version": VERSION,
        "package": APPID,
        "code": CODE,
        "head": resident["source"],
        "sha256": before,
        "signer_sha256": cert,
        "signed_schemes": [2, 3],
        "debuggable": False,
        "apk_bytes": apk.stat().st_size,
        "pack_sha256": resident["index"],
        "audit_sha256": receipt_sha256,
        "unsigned_sha256": record["unsigned_sha256"],
        "frontend": resident["release"],
    }


def _metadata(info: dict, with_feed: bool) -> dict[str, bytes]:
    files = {"release.json": json.dumps(info, indent=2).encode()}
    if with_feed:
        feed = {field: info[field] for field in FEED_FIELDS}
        files["current.json"] = json.dumps(feed, indent=2).encode()
    sums = {name: pack.sha(raw) for name, raw in files.items()}
    sums[APK] = info["sha256"]
    files["SHA256SUMS.txt"] = "".join(f"{sums[n]}  {n}\n" for n in sorted(sums, key=str.casefold)).encode()
    return files


def _check_metadata(directory: Path, metadata: dict[str, bytes]) -> dict[str, str]:
    if ({p.name for p in directory.iterdir()} != {APK, *metadata}
            or any(p.is_symlink() or not p.is_file() for p in directory.iterdir())
            or any((directory / name).read_bytes() != raw for name, raw in metadata.items())):
        raise ValueError("unexpected release metadata or files")
    return {name: pack.sha(raw) for name, raw in metadata.items()}


def _deliver(stage: Path, destination: Path, info: dict, *, with_feed: bool) -> dict:
    metadata = _metadata(info, with_feed)
    for name, raw in metadata.items():
        write_new(stage / name, raw)
    checksums = _check_metadata(stage, metadata)
    if digest(stage / APK) != info["sha256"]:
        raise ValueError("signed APK changed before delivery")
    finish_directory(stage, destination)
    return dict(info, metadata_sha256=checksums)


def sign(destination: Path, *, base: Path, revision: str, receipt: Path, receipt_sha256: str,
         jdk: Path, tools: Path) -> dict:
    release_pack.new_output(destination, base)
    record = _review(receipt, receipt_sha256, base, revision)
    if UNSIGNED.is_symlink() or not UNSIGNED.is_file() or UNSIGNED.stat().st_size != record["unsigned_bytes"]:
        raise ValueError("unexpected unsigned APK")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        source = Path(scratch) / "audited.apk"
        shutil.copyfile(UNSIGNED, source)
        if _inspect_unsigned(source, tools, record["resident"]) != record:
            raise ValueError("unsigned APK differs from the pinned audit")
        stage = Path(scratch) / "candidate"
        stage.mkdir()
        # This is the only path to the Windows identity. All inputs, including
        # the exact copy consumed by apksigner, have been revalidated above.
        _sign(source, stage / APK, jdk, tools)
        info = _signed_info(stage / APK, jdk, tools, record, receipt_sha256)
        return _deliver(stage, destination, info, with_feed=False)


def verify(directory: Path, *, base: Path, revision: str, receipt: Path, receipt_sha256: str,
           apk_sha256: str, jdk: Path, tools: Path, with_feed: bool = False) -> dict:
    if not apk_sha256 or not re.fullmatch("[0-9a-f]{64}", apk_sha256):
        raise ValueError("a signed APK pin is required")
    if directory.is_symlink() or getattr(directory, "is_junction", lambda: False)() or not directory.is_dir():
        raise ValueError("expected a regular release directory")
    record = _review(receipt, receipt_sha256, base, revision)
    info = _signed_info(directory / APK, jdk, tools, record, receipt_sha256, apk_sha256)
    return dict(info, metadata_sha256=_check_metadata(directory, _metadata(info, with_feed)))


def feed(destination: Path, *, candidate: Path, base: Path, **pins) -> dict:
    """Create the local feed from the reviewed signed bytes, without re-signing or publishing."""
    release_pack.new_output(destination, base, candidate)
    info = verify(candidate, base=base, **pins)
    del info["metadata_sha256"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        stage = Path(scratch) / "delivery"
        stage.mkdir()
        shutil.copyfile(candidate / APK, stage / APK)
        return _deliver(stage, destination, info, with_feed=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for operation in (release_pack.rebuild, audit, sign, verify, feed):
        name = "pack" if operation is release_pack.rebuild else operation.__name__
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.set_defaults(operation=operation)
        sub.add_argument({"audit": "receipt", "verify": "directory"}.get(name, "destination"), type=Path)
        sub.add_argument("--revision", required=True)
        sub.add_argument("--base", type=Path, required=True)
        if name == "pack":
            sub.add_argument("--reference", type=Path)
            continue
        sub.add_argument("--tools", type=Path, required=True)
        if name == "audit":
            sub.add_argument("--index", required=True)
            continue
        sub.add_argument("--receipt", type=Path, required=True)
        sub.add_argument("--receipt-sha256", required=True)
        sub.add_argument("--jdk", type=Path, required=True)
        if name in {"verify", "feed"}:
            sub.add_argument("--apk-sha256", required=True)
        if name == "verify":
            sub.add_argument("--with-feed", action="store_true")
        if name == "feed":
            sub.add_argument("--candidate", type=Path, required=True)
    args = vars(parser.parse_args())
    operation = args.pop("operation")
    print(json.dumps(operation(**args)))


if __name__ == "__main__":
    main()
