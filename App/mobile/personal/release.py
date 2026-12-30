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
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mobile.personal.windows import _protect, write_new

REPO = Path(__file__).resolve().parents[3]
ANDROID = REPO / "App/mobile/android/app"
APPID = "com.projectsnow.mobile"
VERSION = "2.1.0"
CODE = 13
PACK_SHA256 = "ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5"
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


def verify_pack(archive: zipfile.ZipFile, *, development_digest: str | None = None) -> dict:
    index = archive.read("assets/pack.json")
    if hashlib.sha256(index).hexdigest() != (development_digest or PACK_SHA256):
        raise ValueError("unapproved resident pack")
    receipt = json.loads(index)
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


def verify_apk(apk: Path, tools: Path, *, development_digest: str | None = None) -> str:
    info = command([tools / "aapt.exe", "dump", "badging", apk])
    if (
        f"package: name='{APPID}'" not in info
        or f"versionName='{VERSION}'" not in info
        or f"versionCode='{CODE}'" not in info
        or "application-debuggable" in info
        or "sdkVersion:'29'" not in info
        or "targetSdkVersion:'36'" not in info
    ):
        raise ValueError("unexpected Android release")
    permissions = set(re.findall(r"uses-permission: name='([^']+)'", info))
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
        verify_pack(archive, development_digest=development_digest)
        for entry in archive.namelist():
            if entry.lower().endswith((".p12", ".pem", ".dpapi", ".der", ".jks", ".key", ".xjpair", ".env")):
                raise ValueError("unexpected enrollment or key file")
    command([tools / "zipalign.exe", "-c", "-P", "16", "4", apk])
    return info


def sign(source: Path, out: Path, jdk: Path, tools: Path):
    verify_apk(source, tools)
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
    # The manifest requires API 29. apksigner skips reporting v2 if all
    # versions considered understand v3, so inspect the v2 block separately.
    verify = [*tool, "verify", "--verbose", "--print-certs"]
    primary = check_scheme(command([*verify, out]), 3)
    older = command([*verify, "--min-sdk-version", "24", "--max-sdk-version", "27", out])
    if check_scheme(older, 2) != primary or primary != CERTIFICATE:
        raise RuntimeError("signing identities differ")
    verify_apk(out, tools)
    return primary


def check_scheme(check: str, scheme: int) -> str:
    cert = re.search(r"Signer #1 certificate SHA-256 digest:\s*([0-9a-f]{64})", check)
    if (
        not cert
        or "Number of signers: 1" not in check
        or "Android Debug" in check
        or not re.search(rf"Verified using v{scheme} scheme [^\n]*: true", check)
    ):
        raise RuntimeError("release signature verification")
    return cert[1]


def build(destination: Path, jdk: Path, tools: Path, *, candidate=False):
    if destination.exists():
        raise FileExistsError("choose a fresh destination")
    head = command(["git", "-C", REPO, "rev-parse", "HEAD"]).strip()
    if command(
        ["git", "-C", REPO, "status", "--porcelain", "--", "App/mobile"]
    ):
        raise RuntimeError("commit the candidate before packaging")
    unsigned = ANDROID / "build/outputs/apk/release/app-release-unsigned.apk"
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        temp = Path(scratch) / APK
        cert = sign(unsigned, temp, jdk, tools)
        destination.mkdir()
        temp.replace(destination / APK)
    info = {
        "version": VERSION,
        "package": APPID,
        "code": CODE,
        "head": head,
        "sha256": digest(destination / APK),
        "signer_sha256": cert,
        "signed_schemes": [2, 3],
        "debuggable": False,
        "apk_bytes": (destination / APK).stat().st_size,
        "pack_sha256": PACK_SHA256,
    }
    write_new(destination / "release.json", json.dumps(info, indent=2).encode("utf-8"))
    if not candidate:
        feed = {k: v for k, v in info.items() if k not in {"head", "pack_sha256", "signed_schemes"}}
        write_new(destination / "current.json", json.dumps(feed, indent=2).encode("utf-8"))
    lines = [
        f"{digest(path)}  {path.relative_to(destination).as_posix()}\n"
        for path in sorted(destination.rglob("*"))
        if path.is_file()
    ]
    write_new(destination / "SHA256SUMS.txt", "".join(lines).encode("utf-8"))
    print(json.dumps(info))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--jdk", type=Path, required=True)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--candidate", action="store_true", help="Omit the update feed for local testing")
    args = parser.parse_args()
    build(args.destination.resolve(), args.jdk.resolve(), args.tools.resolve(), candidate=args.candidate)
