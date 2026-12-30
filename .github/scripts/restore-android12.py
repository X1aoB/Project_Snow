"""Restore the public desktop baseline from the one reviewed 2.0.0 APK.

Run from the checked out target's repository root on a disposable hosted Mac.
Only the public inventory and the exact inventory members leave the ZIP reader.
"""

import hashlib
import http.client
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

APP = Path.cwd() / "App"
sys.path.insert(0, str(APP))
from mobile.personal import release  # noqa: E402

HOST = "snow.xiaob.dev"
RESOURCE = "/downloads/android/Xiaoji-2.0.0-12.apk"
APK_BYTES = 300_158_911
APK_HASH = "8a3ff9cf3d15fa7171c3f1f3b09b8f6fccc8425c103474f4f1257d7e7bb58630"
SIGNER = "503d1b127919245b48662d0a325fb4db5f5905fb2e5fb15f905112795d4ad5ce"
INVENTORY_HASH = "ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5"
ITEM_COUNT = 3911
ITEM_BYTES = 503_034_447
MAX_FILE = 16 * 1024 * 1024


class BaselineFailure(ValueError):
    """Fixed local error text safe to print in a public CI log."""


def require(ok, message):
    if not ok:
        raise BaselineFailure(message)


def check_source():
    tests = (APP / "mobile/tests/run_channel_tests.py").read_text(encoding="utf-8")
    require(re.findall(r'^TWELVE_SHA = "([0-9a-f]{64})"$', tests, re.M) == [APK_HASH], "APK pin drift")
    require(release.CERTIFICATE == SIGNER and release.PACK_SHA256 == INVENTORY_HASH, "Android pin drift")
    selector = json.loads((APP / "config/public_frontend_release.json").read_bytes())
    require(selector["edition"] == "current" and selector["current_version"] == "2.1.0", "Wrong release")
    client = json.loads((APP / "client/package.json").read_bytes())
    require(client["version"] == "2.1.0", "Wrong client version")


def download(apk):
    # One direct HTTPS request. No redirects, cookies, proxy or ambient credentials.
    connection = http.client.HTTPSConnection(HOST, timeout=60)
    try:
        connection.request("GET", RESOURCE, headers={
            "User-Agent": "Project-Snow/2.1.0 (macOS build; public Android resource check)",
            "Accept": "application/vnd.android.package-archive, application/octet-stream, */*",
            "Accept-Encoding": "identity",
        })
        with connection.getresponse() as response, apk.open("xb") as target:
            require(response.status == 200, f"APK HTTP status {response.status}")
            require(response.getheader("Content-Encoding", "identity") == "identity", "Unexpected encoding")
            require(response.getheader("Content-Length") in (None, str(APK_BYTES)), "APK length header")
            while chunk := response.read(1024 * 1024):
                require(target.tell() + len(chunk) <= APK_BYTES, "Oversize APK")
                target.write(chunk)
    finally:
        connection.close()


def verify(apk, java, jar):
    require(apk.is_file() and not apk.is_symlink() and apk.stat().st_size == APK_BYTES, "APK size")
    with apk.open("rb") as source:
        require(hashlib.file_digest(source, "sha256").hexdigest() == APK_HASH, "APK hash")
    # The default SDK range exercises v3. Use the Android release check's API 24–27 range for v2.
    command = [
        java,
        "-Duser.language=en",
        "-Duser.country=US",
        "-jar",
        jar,
        "verify",
        "--verbose",
        "--print-certs",
    ]
    for scheme, flags in ((3, []), (2, ["--min-sdk-version", "24", "--max-sdk-version", "27"])):
        check = subprocess.run(
            [*command, *flags, apk], capture_output=True, timeout=120, check=True, encoding="utf-8"
        )
        require(release.check_scheme(check.stdout, scheme) == SIGNER, "Unexpected APK signer")


def read_item(archive, name, expected):
    info = archive.getinfo(name)
    require(
        info.orig_filename == name
        and stat.S_ISREG(info.external_attr >> 16)
        and not info.flag_bits
        and info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        and 0 < info.file_size <= MAX_FILE,
        "Invalid ZIP member",
    )
    raw = archive.read(info)
    require(len(raw) == info.file_size and hashlib.sha256(raw).hexdigest() == expected, "Invalid member hash")
    return raw


def resources(apk):
    with zipfile.ZipFile(apk) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), "Duplicate ZIP member")
        raw = read_item(archive, "assets/pack.json", INVENTORY_HASH)
        files = json.loads(raw)["files"]
        require(
            len(files) == ITEM_COUNT and len({k.casefold() for k in files}) == ITEM_COUNT, "Invalid inventory"
        )
        actual = {name for name in names if name.startswith("assets/resident/")}
        require(actual == {"assets/resident" + key for key in files}, "Unexpected resident files")
        yield "pack.json", raw
        total = 0
        for key, digest in files.items():
            require(
                len(key) <= 400 and ".." not in key and re.fullmatch(r"(?:/[\w-][\w.-]*)+", key, re.ASCII),
                "Invalid relative resource name",
            )
            data = read_item(archive, "assets/resident" + key, digest)
            total += len(data)
            require(total <= ITEM_BYTES, "Oversize baseline")
            yield "resident" + key, data
        require(total == ITEM_BYTES, "Incomplete baseline")


def restore():
    check_source()
    work = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True) / "mac-smoke-210"
    java = Path(os.environ["JAVA_HOME"]) / "bin/java"
    jar = Path(os.environ["ANDROID_HOME"]) / "build-tools/35.0.0/lib/apksigner.jar"
    require(java.is_file() and jar.is_file(), "Expected hosted image tools missing")
    require(work.is_dir() and not work.is_symlink(), "Missing work directory")
    base = work / "base"
    base.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=work) as scratch:
        apk = Path(scratch) / "public.apk"
        download(apk)
        verify(apk, java, jar)
        for name, data in resources(apk):
            file = base / name
            file.parent.mkdir(parents=True, exist_ok=True)
            require(file.parent.resolve().is_relative_to(base), "Unsafe output path")
            with file.open("xb") as stream:
                stream.write(data)


if __name__ == "__main__":
    try:
        restore()
    except BaselineFailure as exc:
        sys.exit("Public Android baseline verification failed (" + str(exc) + ")")
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        http.client.HTTPException,
    ) as exc:
        # Do not print HTTP bodies, paths, subprocess output or certificate metadata to public logs.
        sys.exit("Public Android baseline verification failed (" + type(exc).__name__ + ")")
