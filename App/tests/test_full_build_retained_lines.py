"""Exercise future full public Wiki builds, independently of the 1.4.1 chunk layout."""
import json

import pytest

from scripts import build_data_release as builder
from tests.test_data_release import AMPLE_DISK, _build_fixture


@pytest.mark.parametrize("fault", ("none", "replacement", "shortened", "missing_file", "dropped_page"))
def test_future_build_checks_physical_wiki_rows_before_packaging(tmp_path, monkeypatch, fault):
    _build_fixture(tmp_path)
    data = tmp_path / "corpus-fixture/Data"
    source = data / "Source/a.wikitext"
    locks = tmp_path / "fixture-retained.json"
    runtime = tmp_path / "runtime"
    version = "2034.07.27.1"
    output = tmp_path / "future"
    physical = data
    if fault == "replacement":
        source.write_text("synthetic replacement line", encoding="utf-8")
    if fault == "shortened":
        source.write_text("", encoding="utf-8")
    if fault == "missing_file":
        physical = tmp_path / "empty-new-wiki/Data"

    documents = runtime / "lakehouse/documents.jsonl"
    refreshed = [json.loads(line) for line in documents.read_text(encoding="utf-8").splitlines()]
    # A new chunker can legitimately produce different IDs. The fixtures are not
    # required to contain the original package's annotation table or positions.
    refreshed[0]["document_id"] = "new_id_1"
    if fault == "dropped_page":
        refreshed[0]["local_path"] = "Data/Source/other.wikitext"
    documents.write_text("".join(json.dumps(row)+"\n" for row in refreshed), encoding="utf-8")
    vectors = runtime / "vectors/local_vectors.jsonl"
    updated = [json.loads(line) for line in vectors.read_text(encoding="utf-8").splitlines()]
    updated[0]["document_id"] = "new_id_1"
    vectors.write_text("".join(json.dumps(row)+"\n" for row in updated),encoding="utf-8")

    monkeypatch.setattr(builder, "RETAINED_WIKI_LINES", locks)
    monkeypatch.setattr(builder.shutil, "disk_usage", lambda _: AMPLE_DISK)
    monkeypatch.setenv("DATA_ROOT", str(physical))
    argv = ["build_data_release.py", version, "--runtime-root", str(runtime), "--output-root", str(output)]
    if fault == "missing_file":
        # An explicit refresh root must take precedence over a healthy old copy.
        monkeypatch.setenv("DATA_ROOT", str(data))
        argv.extend(("--data-root", str(physical)))
    monkeypatch.setattr(builder.sys, "argv", argv)
    if fault == "none":
        assert builder.main() == 0
        assert (output / version / "manifest.json").is_file()
        return
    with pytest.raises(SystemExit, match=r"Data/Source/a\.wikitext:1 "):
        builder.main()
    assert not (output/version).exists()
