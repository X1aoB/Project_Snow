"""Run only in a local synthetic lab, in separate disposable Gradle test JVMs.

Use unmodified commits for both source sets. This never starts adb, touches a
device, installs an application or creates a listener. Release files are inputs.
"""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parents[1]
ROOT = APP.parent
NINE = "01427867fe0d0a1d14c65de66d5bf90c678fca64"
NINE_SHA = "ae4f25f1e25ed348d810f0db6390a65f311d2fae99421a0c8b5e3a014b501deb"
PREVIOUS = "432c82ae2b14181ce3885224439840c0f6f7eaeb"
PREVIOUS_SHA = "a462c055083597d5295f7df7d4f5a1cc875d2e73860b6a5f26c892e2b397edb9"
ELEVEN = "ff5ec51fef8c5a8e36ba9a0b90b34923bd39ef5f"
ELEVEN_SHA = "b47432c3ea394669c51780fccaab9f67719b5ba02e0c415c1645bd74494f28e0"
TWELVE = "ac15c4f74025b36bcf5a1b7b72a1ad258acf3b83"
TWELVE_SHA = "8a3ff9cf3d15fa7171c3f1f3b09b8f6fccc8425c103474f4f1257d7e7bb58630"
sys.path.insert(0, str(APP))
from mobile.personal import release  # noqa: E402


def check_save(destination, data):
    with destination.open("x", encoding="utf8") as result:
        json.dump(data, result, ensure_ascii=False, indent=2)


def verify(args):
    assert release.digest(args.previous) == PREVIOUS_SHA
    assert release.digest(args.nine) == NINE_SHA
    assert release.digest(args.eleven) == ELEVEN_SHA
    assert release.digest(args.twelve) == args.twelve_sha256 == TWELVE_SHA
    assert args.candidate.name == release.APK and release.CODE == 13
    assert args.feed == args.candidate.parent / "current.json"
    release.verify(
        args.candidate.parent, base=args.base, revision=git("rev-parse", args.source).decode().strip(),
        receipt=args.receipt, receipt_sha256=args.receipt_sha256, apk_sha256=args.apk_sha256,
        jdk=args.jdk, tools=args.tools, with_feed=True,
    )
    verify_args = [args.jdk / "bin/java.exe", "-jar", args.tools / "lib/apksigner.jar", "verify"]
    certificates = []
    for apk, number in ((args.nine, 9), (args.previous, 10), (args.eleven, 11), (args.twelve, 12),
                        (args.candidate, release.CODE)):
        badging = release.command([args.tools / "aapt.exe", "dump", "badging", apk])
        assert f"package: name='{release.APPID}'" in badging
        version = release.VERSION if number == release.CODE else "2.0.0"
        assert f"versionCode='{number}'" in badging and f"versionName='{version}'" in badging
        assert "application-debuggable" not in badging
        for scheme, extra in ((2, ["--min-sdk-version", "24", "--max-sdk-version", "27"]), (3, [])):
            report = release.command([*verify_args, "--verbose", "--print-certs", *extra, apk])
            assert release.check_scheme(report, scheme) == release.CERTIFICATE
        public = release.command([*verify_args, "--print-certs-pem", apk])
        value = re.search(
            r"(?s)-----BEGIN CERTIFICATE-----\s*([A-Za-z0-9=/+\s]+?)-----END CERTIFICATE-----", public
        )
        certificates.append(base64.b64decode(value[1]))
    assert len(set(certificates)) == 1
    assert hashlib.sha256(certificates[0]).hexdigest() == release.CERTIFICATE
    feed = json.loads(args.feed.read_text("utf8"))
    assert feed == dict(
        package=release.APPID,
        version=release.VERSION,
        code=release.CODE,
        apk_bytes=args.candidate.stat().st_size,
        sha256=release.digest(args.candidate),
        signer_sha256=release.CERTIFICATE,
        debuggable=False,
    )
    assert len(args.feed.read_bytes()) <= 16384
    return certificates[0], feed


def git(*args):
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], cwd=ROOT)


def run(args):
    if not __debug__:
        raise ValueError("Assertions must be enabled")
    args.output.mkdir(exist_ok=False, parents=True)
    certificate, feed = verify(args)
    head = git("rev-parse", args.source).decode().strip()
    report = dict(
        source=head,
        previous_source=PREVIOUS,
        nine_source=NINE,
        nine_sha256=NINE_SHA,
        from_sha256=PREVIOUS_SHA,
        eleven_source=ELEVEN,
        eleven_sha256=ELEVEN_SHA,
        twelve_source=TWELVE,
        twelve_sha256=args.twelve_sha256,
        to_sha256=feed["sha256"],
        both_v2_v3=True,
        signer_sha256=release.CERTIFICATE,
        feed_sha256=release.digest(args.feed),
        tests={},
    )
    lab = HERE / "androidChannel"
    for revision, number in ((NINE, 9), (PREVIOUS, 10), (ELEVEN, 11), (TWELVE, 12), (head, release.CODE)):
        cases = []
        if number < 11:
            cases.append(("LegacyPublicTest", f"legacy-{number}.json", "matrix"))
        if number == release.CODE:
            cases.extend([("BackgroundChannelTest", "background.json", "public"),
                          ("ChannelNineTest", "confirmation.json", "synthetic-patch")])
        else:
            cases.extend(("ChannelNineTest", "confirmation.json", mode) for mode in ("clean", "stale"))
        with tempfile.TemporaryDirectory(dir=args.output, ignore_cleanup_errors=True) as temp:
            work = Path(temp)
            artifact = git("archive", "--format=zip", revision + ":App", "mobile")
            with zipfile.ZipFile(io.BytesIO(artifact)) as snapshot:
                snapshot.extractall(work)
            android = work / "mobile/android"
            target = android / "app/src/entryScreens/java/com/projectsnow/mobile"
            for filename in {"LocalHttps.kt", *(name + ".kt" for name, _, _ in cases)}:
                shutil.copyfile(lab / filename, target / filename)
            if number >= 11:
                shutil.copyfile(lab / "PublicChannelState.kt", target / "PublicChannelState.kt")
            (work / "certificate.der").write_bytes(certificate)
            if number == release.CODE:
                # Exercise the next semantic patch using the shadow PackageManager only.
                payload = b"synthetic version display fixture"
                target_feed = dict(feed, version="2.1.1", code=14, apk_bytes=len(payload),
                                   sha256=hashlib.sha256(payload).hexdigest())
                (work / "Xiaoji-2.1.1-14.apk").write_bytes(payload)
                check_save(work / "current.json", target_feed)
            else:
                target_feed = feed
                for item in (args.feed, args.candidate):
                    shutil.copyfile(item, work / item.name)
            env = os.environ.copy()
            env.update(JAVA_HOME=str(args.jdk), SNOW_CHANNEL_LAB=str(work), SNOW_LOCAL_SITE=str(args.site))
            command = [
                str(android / "gradlew.bat"),
                "--offline",
                "--no-daemon",
                "--max-workers=1",
                "-Dorg.gradle.jvmargs=-Xmx1536m -XX:ActiveProcessorCount=1 -Dfile.encoding=UTF-8",
                "-Pkotlin.compiler.execution.strategy=in-process",
                "-PpersonalRelease=true",
                "-PentryScreens=true",
                f"-PandroidJars={args.frameworks}",
            ]
            if args.init:
                command.extend(["--init-script", str(args.init)])
            for case, result, mode in cases:
                env["SNOW_OLD_GATE"] = mode
                label = f"{number}-{mode}"
                test = command + [":app:testReleaseUnitTest", "--tests", f"*{case}*"]
                # The previous test result must never mask a change of the synthetic gate state.
                if mode == "stale":
                    test += ["--rerun"]
                with (args.output / (label + ".log")).open("xb") as log:
                    subprocess.run(
                        test,
                        env=env,
                        cwd=android,
                        check=True,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=900,
                    )
                evidence = json.loads((work / result).read_text("utf8"))
                if case == "ChannelNineTest":
                    assert evidence["from"] == number and evidence["to"] == target_feed["code"]
                    assert evidence["legacy_gate"] == (mode == "stale")
                    assert evidence["sha256"] == target_feed["sha256"]
                    assert not evidence["installation_executed"]
                    assert evidence["synthetic_target"] == (number == release.CODE)
                check_save(args.output / (label + ".json"), evidence)
                report["tests"][label] = evidence
                print(label, "passed", flush=True)
    check_save(args.output / "channel-evidence.json", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--twelve-sha256", required=True, help="SHA-256 from the accepted code 12 release receipt")
    p.add_argument("--receipt-sha256", required=True, help="Independent pre-sign audit pin")
    p.add_argument("--apk-sha256", required=True, help="Reviewed signed candidate pin")
    for name in ("nine", "previous", "eleven", "twelve", "candidate", "feed", "jdk", "tools",
                 "frameworks", "init", "site", "output", "base", "receipt"):
        p.add_argument("--" + name, type=lambda s: Path(s).resolve(), required=name != "init")
    p.add_argument("--source", default="HEAD")
    run(p.parse_args())
