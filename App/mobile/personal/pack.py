"""Build the phone's pack from the active web revision, its rollback and verified derivatives.

Unversioned documents, account data, configuration, API responses, originals and
private inputs are never copied. The online document chooses the revision by URL.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mobile.personal.media import MEDIA_VERSIONS, media, pinned

REPO = Path(__file__).resolve().parents[3]
BASE_DIGEST = "ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5"
FRONTEND = "00b14ed336e6a7449b142e719e3bcb8c6cd5fe2c"
PUBLIC_146 = "ca04105c28056e68367481be02f99f7afd0e835c"
PUBLIC_146_ENTRY = "/app.877248a1b7e045cb.js"
PRIOR = "848a569983fad62826f34901a39f476341fd55ce"
PRIOR_ENTRY = "/app.6d125ef8d8ea621e.js"
DEPLOYED = "e83f8ad8350af0826c048e501a92914b8de15da4"
DEPLOYED_ENTRY = "/app.42718b24e5de1fbb.js"
ROLLBACK = "d0be15b983b42a941668013e3222357a52b9e050"
LEGACY = "fe8a6342ed09dfe6566e69eb39ea38d0ee83bede"
FRONT_ENTRY = "/app.d5b4db52fe7918f4.js"
ROLLBACK_ENTRY = "/app.178ff6c66ed461f7.js"
LEGACY_ENTRY = "/app.5de4ad2374527506.js"
WARDROBE_VERSION = "2026.12.13.3"
WARDROBE_HASH = "1e7611ed05ea73089bf5716c7f02f16a2dc80a9472f9baad96099fc947152ecf"
SKINS = 613
SPINE_PIN = "79ce36928492ac4694adb3084f15f318026c015a15b598fce09aeed2db6fc3c6"
HASHED = re.compile(r"/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.([0-9a-f]{16})\.(?:js|mjs|css|png|webp|svg|ico)")
PART = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
OBJECT = re.compile(r"([a-f0-9]{64})\.(webp|json|atlas|png)")
ENTRY = re.compile(r"/app\.[a-f0-9]{16}\.js")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_asset(root: Path | None, files: dict, url: str, data: bytes, expected: str | None = None):
    if (not url.startswith("/") or not all(map(PART.fullmatch, url[1:].split("/")))
            or ".." in url or not 0 < len(data) <= 16 * 1024 * 1024):
        raise ValueError("unexpected asset")
    digest = sha(data)
    if expected is not None and digest != expected or url in files and files[url] != digest:
        raise ValueError("altered or conflicting asset")
    if url in files:
        return False
    if root is not None:
        target = root / "resident" / url[1:]
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(data)
    files[url] = digest
    return True


def overlay(base: Path, index: dict, revision: str, additions, root: Path | None = None) -> dict:
    """Extend the pinned 2.0 inventory. A read-only rebuild checks bytes without copying the pack."""
    files, entries = {}, []
    baseline = base.resolve()
    for url, expected in index["files"].items():
        source = base / "resident" / url[1:]
        if source.is_symlink() or not source.resolve().is_relative_to(baseline):
            raise ValueError("unexpected baseline path")
        write_asset(root, files, url, source.read_bytes(), expected)
    added = {"count": 0, "bytes": 0}
    for url, data in additions:
        if ENTRY.fullmatch(url):
            entries.append(url)
        if write_asset(root, files, url, data):
            added["count"] += 1
            added["bytes"] += len(data)
    if len(entries) != 1 or entries[0] in index["files"]:
        raise ValueError("expected one new web entry")
    return {
        **index,
        "public200": {"source": index["source"], "entry": index["entry"], "index": BASE_DIGEST},
        "sets": {**index["sets"], "public200": index["sets"]["ui"], "ui": added},
        "source": revision,
        "entry": entries[0],
        "files": files,
    }


def export_site(work: Path, *, revision=FRONTEND, reference=False) -> dict:
    """Run the deployed release's fingerprint pass, isolated from the mobile checkout."""
    source = subprocess.run(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "archive",
            "--format=tar",
            revision + ":App",
            "public_frontend",
            "frontend/shared",
            "frontend/assets/immersive",
            "scripts/fingerprint_public_frontend.py",
            # The optional, external lab reference runs the matching HTTP API
            # against temporary fixtures. Only ui_files() enters the APK.
            *(["backend", "config", "migrations"] if reference else []),
        ],
        cwd=REPO,
        capture_output=True,
        check=True,
        timeout=75,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(source)) as package:
        for f in package:
            if f.isdir():
                continue
            if not f.isfile() or not (work / f.name).resolve().is_relative_to(work.resolve()):
                raise ValueError("non-regular source file")
            file = work / f.name
            file.parent.mkdir(exist_ok=True, parents=True)
            with file.open("xb") as out:
                out.write(package.extractfile(f).read())
    result = subprocess.run(
        [sys.executable, "-B", "-I", work / "scripts/fingerprint_public_frontend.py", "--app-root", work],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout)


def ui_files(work: Path, manifest: dict):
    for prefix, root in (
        ("/shared/", "frontend/shared"),
        ("/assets/immersive/", "frontend/assets/immersive"),
        ("/", "public_frontend"),
    ):
        for url in (*manifest["assets"].values(), *manifest["scene_assets"].values()):
            if not url.startswith(prefix):
                continue
            if prefix == "/" and url.startswith(("/shared/", "/assets/immersive/")):
                continue
            match = HASHED.fullmatch(url)
            if not match:
                raise ValueError("unexpected frontend URL")
            data = (work / root / url[len(prefix) :]).read_bytes()
            if sha(data)[:16] != match[1]:
                raise ValueError("frontend fingerprint mismatch")
            yield "ui", url, data


def wardrobe_files(folder: Path):
    entries = sorted(file.name for file in (folder / "objects").iterdir())
    inventory = "".join(f"objects/{name}\n" for name in entries).encode()
    if sha(inventory) != WARDROBE_HASH or len(entries) != SKINS:
        raise ValueError("unexpected wardrobe inventory")
    for name in entries:
        match = OBJECT.fullmatch(name)
        if not match:
            raise ValueError("unexpected wardrobe object")
        yield (
            "wardrobe",
            f"/wardrobe/{WARDROBE_VERSION}/objects/{name}",
            pinned(folder, "objects/" + name, match[1]),
        )


def artwork(folder: Path):
    versions = {v: k for k, v in MEDIA_VERSIONS.items()}
    for path, data in media(folder, SPINE_PIN):
        version, name = path.split("/", 1)
        kind = versions[version]
        if name == "SHA256SUMS":
            continue
        if kind == "spine":
            name = name.removeprefix("public/")
            if name in {"SPINE-RUNTIMES-LICENSE-3.8.95.txt", "spine-webgl-3.8.95.mjs"} or name.startswith(
                ("objects/", "controllers/", "geometry/", "reactions/")
            ):
                yield kind, "/spine-stage/" + name, data
        elif kind == "scenes" and name.endswith(".webp"):
            yield kind, "/assets/scene-art/" + path, data
        elif kind == "stickers" and name.startswith(("display/", "thumbnails/")) and name.endswith(".webp"):
            yield kind, "/media/" + path, data
        elif kind == "portraits" and (
            name.startswith(("avatars/", "analyst/"))
            or name.endswith("/manifest.json")
            or "/faces/" in name
            or "/stage/neutral." in name
        ):
            yield kind, "/media/" + path, data


def frontends(current: Path, public146: Path, prior: Path, deployed: Path, previous: Path, legacy: Path,
              *, reference: bool):
    """All signed entries share only byte-identical immutable dependencies."""
    files = {}
    for kind, folder, revision, entry in (
        ("ui", current, FRONTEND, FRONT_ENTRY),
        ("public146", public146, PUBLIC_146, PUBLIC_146_ENTRY),
        ("prior", prior, PRIOR, PRIOR_ENTRY),
        ("deployed", deployed, DEPLOYED, DEPLOYED_ENTRY),
        ("rollback", previous, ROLLBACK, ROLLBACK_ENTRY),
        ("legacy", legacy, LEGACY, LEGACY_ENTRY),
    ):
        manifest = export_site(folder, revision=revision, reference=reference)
        entries = []
        for _, url, data in ui_files(folder, manifest):
            if ENTRY.fullmatch(url):
                entries.append(url)
            digest = sha(data)
            if url in files:
                if kind == "ui" or files[url] != digest or ENTRY.fullmatch(url):
                    raise ValueError("conflicting versioned resources")
                continue
            files[url] = digest
            yield kind, url, data
        if entries != [entry] or f'src="{entry}"' not in (folder / "public_frontend/index.html").read_text(
            "utf8"
        ):
            raise ValueError("unexpected Android entry")


def build(destination: Path, art: Path, wardrobe: Path, site: Path | None = None):
    public_site = site.with_name(site.name + "-public146") if site else None
    prior_site = site.with_name(site.name + "-prior") if site else None
    deployed_site = site.with_name(site.name + "-deployed") if site else None
    previous_site = site.with_name(site.name + "-rollback") if site else None
    legacy_site = site.with_name(site.name + "-legacy") if site else None
    outputs = (destination, site, public_site, prior_site, deployed_site, previous_site, legacy_site)
    if any(path is not None and path.exists() for path in outputs):
        raise FileExistsError("choose a fresh pack and reference output")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        root = Path(scratch)
        work = site or root / "site"
        webpages = frontends(
            work,
            public_site or root / "public146",
            prior_site or root / "prior",
            deployed_site or root / "deployed",
            previous_site or root / "rollback",
            legacy_site or root / "legacy",
            reference=site is not None,
        )
        index, stats = {}, {}
        for files in (webpages, wardrobe_files(wardrobe), artwork(art)):
            for kind, url, data in files:
                if (
                    url in index
                    or not url.startswith("/")
                    or not all(map(PART.fullmatch, url[1:].split("/")))
                    or not 0 < len(data) <= 16 * 1024 * 1024
                ):
                    raise ValueError("invalid asset entry")
                target = root / "assets/resident" / url[1:]
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as out:
                    out.write(data)
                stats.setdefault(kind, {"count": 0, "bytes": 0})
                stats[kind]["count"] += 1
                stats[kind]["bytes"] += len(data)
                index[url] = sha(data)
        receipt = {
            "source": FRONTEND,
            "entry": FRONT_ENTRY,
            "sets": stats,
            "files": index,
            "public146": {"source": PUBLIC_146, "entry": PUBLIC_146_ENTRY},
            "prior": {"source": PRIOR, "entry": PRIOR_ENTRY},
            "deployed": {"source": DEPLOYED, "entry": DEPLOYED_ENTRY},
            "rollback": {"source": ROLLBACK, "entry": ROLLBACK_ENTRY},
            "legacy": {"source": LEGACY, "entry": LEGACY_ENTRY},
        }
        (root / "assets/pack.json").write_text(
            json.dumps(receipt, sort_keys=True, separators=(",", ":")), "utf8"
        )
        # A Windows scanner may still hold a newly written asset. Keep the
        # atomic publication and never replace an existing output.
        for attempt in range(8):
            try:
                (root / "assets").rename(destination)
                break
            except PermissionError:
                if os.name != "nt" or destination.exists() or attempt == 7:
                    raise
                time.sleep(0.25 * (attempt + 1))
    return {
        "entry": FRONT_ENTRY,
        "sets": stats,
        "files": len(index),
        "index": sha((destination / "pack.json").read_bytes()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--wardrobe", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.destination, args.media, args.wardrobe, args.reference)))
