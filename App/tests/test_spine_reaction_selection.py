import json

import pytest

from scripts.prepare_spine_reaction_selection import digest, validate


@pytest.fixture
def review(tmp_path):
    root = tmp_path / "public"
    root.mkdir()
    actor = b'{"characterId":"one"}'
    (root / "one.json").write_bytes(actor)
    ref = {"path": "one.json", "bytes": len(actor), "sha256": digest(actor)}
    index = {"schema": "snow.spine.reactions/1", "candidate": "mo.test",
             "characters": {"one": ref}, "expressions": ["neutral", "happy"],
             "motions": ["startle"], "rules": {"startle": {
                 "neutral": {"standard": "surprised", "soft": None},
                 "happy": {"standard": "surprised"}}}}
    raw = json.dumps(index).encode()
    (root / "index.json").write_bytes(raw)
    row = {"characterId": "one", "expressionState": "neutral", "stageMotion": "startle",
           "variant": "standard", "characterSha256": digest(actor),
           "donorExpression": "surprised", "decision": "approved"}
    receipt = {"schema": "snow.spine.reaction-review/1", "candidate": "mo.test",
               "packageSha256": digest(raw), "decisions": [row]}
    return tmp_path, receipt


def test_only_explicit_variant_enters_selection(review):
    root, receipt = review
    result = validate(root, receipt)
    assert result["fallbackCount"] == 1
    assert result["approved"] == [{"characterId": "one", "expressionState": "neutral",
                                   "stageMotion": "startle", "variant": "standard"}]
    for value in ("needs_revision", "draft"):
        receipt["decisions"][0]["decision"] = value
        assert validate(root, receipt)["fallbackCount"] == 2


@pytest.mark.parametrize("change", ["actor", "index", "duplicate", "two_approved", "donor"])
def test_rejects_wrong_bytes_or_ambiguous_choices(review, change):
    root, receipt = review
    row = receipt["decisions"][0]
    if change == "actor":
        (root / "public/one.json").write_bytes(b"other")
    if change == "index":
        receipt["packageSha256"] = "0" * 64
    if change == "duplicate":
        receipt["decisions"].append(dict(row))
    if change == "two_approved":
        receipt["decisions"].append(dict(row, variant="soft", donorExpression=None))
    if change == "donor":
        row["donorExpression"] = "happy"
    with pytest.raises(ValueError):
        validate(root, receipt)
