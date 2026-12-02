"""Verify old/new readers and index routing without modifying either package or connecting to services."""

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def probe(app, package):
    sys.path.insert(0, str(app.resolve()))
    from backend.snow_app.config import Settings
    from backend.snow_app.public_repository import PublicRuntimeRepository

    package = package.resolve()
    raw = (package / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    version = manifest["data_version"]
    public = SimpleNamespace(data_version=version, qdrant_collection="compat")
    settings = Settings(package, package, False, "", [])
    with patch.dict(os.environ, {"PUBLIC_DATA_ROOT": str(package)}), patch.object(
        socket.socket, "connect", side_effect=AssertionError("unexpected socket")
    ):
        repo = PublicRuntimeRepository(settings, public)
        try:
            docs = repo.documents()
            if len(docs) != len({d["document_id"] for d in docs}):
                raise ValueError("duplicate public document ID")
            ids = hashlib.sha256("\n".join(sorted(d["document_id"] for d in docs)).encode()).hexdigest()
            result = repo.lexical_search("资料", limit=8)
            if not result:
                raise ValueError("the FTS probe returned no documents")
            return {
                "version": version,
                "manifest_sha256": hashlib.sha256(raw).hexdigest(),
                "parent_manifest_sha256": manifest.get("parent_manifest_sha256"),
                "ids_sha256": ids,
                "documents": len(docs),
                "serving_index": repo.index_version,
                "collection": repo.qdrant_collection,
                "lexical_results": result,
            }
        finally:
            repo.close()


def check(old_app, new_app, parent, child=None):
    script = Path(__file__).resolve()
    versions = [parent, child, parent] if child is not None else [parent]
    results = {}
    for name, app in (("1.4.0", old_app), ("1.4.1", new_app)):
        observations = []
        for package in versions:
            raw = subprocess.check_output(
                [sys.executable, "-I", "-B", "-X", "utf8", str(script), "--probe", str(app), str(package)]
            )
            observations.append(json.loads(raw))
        if observations[0] != observations[-1]:
            raise ValueError("rollback did not restore the initial reader state")
        results[name] = observations
    if results["1.4.0"] != results["1.4.1"]:
        raise ValueError("serving identities or FTS results disagree between readers")
    first = results["1.4.0"][0]
    if child is not None:
        second = results["1.4.0"][1]
        if second["version"] == first["version"] or second["parent_manifest_sha256"] != first["manifest_sha256"]:
            raise ValueError("child data version or parent binding is incorrect")
        if first["version"] == "2026.11.23.1" and second["version"] != "2026.12.01.1":
            raise ValueError("expected the 1.4.1 data package")
        if first["ids_sha256"] != second["ids_sha256"] or first["lexical_results"] != second["lexical_results"]:
            raise ValueError("parent document identities or lexical results changed")
    return {"tested_child_and_rollback": child is not None, "readers": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", nargs=2, type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--old-app", type=Path)
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--child", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.probe:
        print(json.dumps(probe(*args.probe)))
    else:
        if not all((args.old_app, args.parent, args.out)):
            parser.error("--old-app, --parent and --out are required")
        record = check(args.old_app, Path(__file__).resolve().parents[1], args.parent, args.child)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf8")
        print(json.dumps({"readers": list(record["readers"]), "tested_child_and_rollback": args.child is not None}))
