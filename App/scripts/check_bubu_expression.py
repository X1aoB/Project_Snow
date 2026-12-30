"""Replay the sealed 2.0.0 and checkout face tracks on the same read-only pack in isolated Chromium."""
from __future__ import annotations

import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from backend.snow_app.wardrobe_release import BASE, CATALOG  # noqa: E402

PACK = "ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5"
ORIGIN = "http://localhost"
CID = "6455a5dcff6a"


def checked(file, digest):
    raw = file.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Unpinned comparison input")
    return raw


def check(stage, pack, output, channel, versions):
    # The installed pack deliberately omits only the release index. Never substitute a local draft.
    pin = (APP / "ops/candidate-flags/2.0.0-spine.sha256").read_text("ascii").strip()
    sums = checked(stage / "SHA256SUMS", pin).decode().splitlines()
    index_digest, = [s.split("  ")[0] for s in sums if s.endswith("  index.json")]
    index = checked(stage / "public/index.json", index_digest)
    bundle = json.loads(checked(pack / "pack.json", PACK))
    inventory = bundle["files"]
    resident = pack / "resident"
    # The APK also carries rollback files. Follow the active entry's content-addressed imports.
    pending, active = {bundle["entry"]}, set()
    while pending:
        path = pending.pop()
        active.add(path)
        module = checked(resident / path[1:], inventory[path]).decode()
        pending.update(set(re.findall(r"/modules/character-stage/[a-z-]+\.[0-9a-f]+\.mjs", module)) - active)
    if not output.resolve().is_relative_to((APP / "runtime").resolve()):
        raise ValueError("Keep comparison frames in runtime")
    output.mkdir(exist_ok=False, parents=True)
    catalog = BASE + "objects/" + CATALOG + ".json"
    outfits = json.loads(checked(resident / catalog[1:], CATALOG))["characters"][CID]
    probe = Path(__file__).with_suffix(".mjs").read_text("utf8")
    local = APP / "public_frontend"

    def fulfill(route):
        url = urlsplit(route.request.url)
        path = url.path
        if url.scheme != "http" or url.netloc != "localhost" or route.request.method != "GET":
            return route.abort()
        if path == "/":
            return route.fulfill(content_type="text/html", body="<!doctype html><body></body>")
        if path == "/spine-stage/index.json":
            return route.fulfill(content_type="application/json", body=index)
        if path in inventory and path.startswith(("/spine-stage/", BASE, "/modules/")):
            data = checked(resident / path[1:], inventory[path])
        elif re.fullmatch(r"/modules/(?:character-stage/)?[a-z0-9-]+\.mjs", path):
            data = (local / path[1:]).read_bytes()
        else:
            return route.abort()
        kind = "application/javascript" if path.endswith(".mjs") else "application/octet-stream"
        route.fulfill(body=data, content_type=kind)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=channel, args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        for version in versions:
            context = browser.new_context(device_scale_factor=1, service_workers="block")
            context.route("**/*", fulfill)
            page = context.new_page()
            page.goto(ORIGIN)
            modules = {}
            for name in ("webgl", "approved-source", "wardrobe-source", "model"):
                prefix = "/modules/character-stage/" + name + "."
                if version == "installed":
                    path, = [path for path in active if path.startswith(prefix)]
                else:
                    path = prefix + "mjs"
                modules[name] = path
            result = {"pack": PACK, "stage": pin, "reviewedByHuman": False, "version": version,
                      "assets": {"wardrobe": CATALOG, "base": json.loads(index)["characters"][CID]["sha256"]},
                      "looks": []}
            for outfit in [None, *outfits]:
                row = page.evaluate(probe, {"modules": modules, "base": BASE, "outfit": outfit, "cid": CID})
                (output / (version + "-" + row["look"] + ".png")).write_bytes(base64.b64decode(row.pop("sheet")))
                result["looks"].append(row)
                (output / (version + ".json")).write_text(json.dumps(result, indent=1), encoding="utf8")
                print(version, row["look"], len(row["rows"]), "cells",
                      sum(r["peak"] > 20 for r in row["rows"]), "changed",
                      max(r["held"] for r in row["rows"]), "max residual", flush=True)
                if version == "checkout":
                    live = row["live"]
                    if not 0 < live["motionTime"] < .15 or not all(live.values()):
                        raise RuntimeError("Live event handoff or history regression")
                    if len(row["rows"]) != 144 or any(r["held"] or r["peak"] <= 20 for r in row["rows"]):
                        raise RuntimeError("Incomplete motion or failure to restore")
                    for r in row["rows"]:
                        for layer in (r["active"], r["restored"]):
                            if (not layer["eye"] or not layer["brow"] or bool(layer["talk"]) != r["speaking"]
                                    or bool(layer["rest"]) == r["speaking"]):
                                raise RuntimeError("Eye, brow or mouth layer conflict")
            context.close()
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("pack", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--versions", nargs="+", choices=["installed", "checkout"], default=["installed", "checkout"])
    args = parser.parse_args()
    check(args.stage, args.pack, args.output, args.channel, args.versions)
