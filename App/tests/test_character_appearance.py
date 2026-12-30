"""Source-bound self-descriptions. All approvals below are synthetic fixtures."""
import hashlib
import json
from copy import deepcopy

import pytest

from backend.snow_app import mvp_service
from backend.snow_app.character_appearance import MEDIA_VERSION, fingerprint
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.public_knowledge import CharacterIdentityCatalog, PublicKnowledgeError
from pipelines.build_character_identity import APPEARANCE_PATH, OUTPUT_PATH, apply_descriptions


def review():
    return json.loads(APPEARANCE_PATH.read_text(encoding="utf-8"))


def test_full_roster_drafts_are_not_in_the_shipped_identity_or_model_input():
    catalog = CharacterIdentityCatalog()
    data = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
    draft = review()
    cards = data["characters"]
    assert len(draft["characters"]) == len(cards) == 22
    before = deepcopy(draft)
    assert apply_descriptions(cards, draft, None) == []
    assert draft == before
    for person in MVP_CHARACTERS:
        card = catalog.card(person.character_id)
        assert card["evidence"]["height"] and card["self_description"].startswith("我")
        assert card["height"].split("（")[0] in card["self_description"]
        if person.display_name == "芙提雅":
            assert "158cm" in card["self_description"] and "160cm" in card["self_description"]
        facts = catalog.facts_text(person.character_id)
        assert card["self_description"].rstrip("。") in facts
        assert facts in mvp_service.MVPService._self_knowledge_rule(person)
        for row in draft["characters"]:
            if row["review_status"] != "approved" or row["character_id"] != person.character_id:
                assert all(row[key] not in facts for key in ("hair", "pose", "outfit"))


def fixture(tmp_path):
    portrait = deepcopy(review()["characters"][0])
    cid, name = portrait["character_id"], portrait["display_name"]
    root = tmp_path / MEDIA_VERSION
    synthetic = b"synthetic neutral illustration"
    digest = hashlib.sha256(synthetic).hexdigest()
    path = f"expressions/{cid}/stage/neutral.stage.{digest[:16]}.webp"
    portrait.update(hair="我留着合成发色。", pose="我向前抬手。", outfit="我穿合成短袖。",
                    stage_asset_path=path, stage_asset_sha256=digest, review_status="approved")
    portrait["decision"] = {"receipt": "synthetic", "sha256": fingerprint(portrait)}
    asset = root / path
    asset.parent.mkdir(parents=True)
    asset.write_bytes(synthetic)
    manifest = {"character_id": cid, "display_name": name, "rights": {"public_use_authorized": True},
                "expressions": {"neutral": {"approved_round": 4, "approved_variant": "U4",
                                "stage_asset_path": path, "stage_asset_sha256": digest}}}
    (asset.parent.parent / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    card = CharacterIdentityCatalog().card(cid)
    observations = {"schema_version": 1, "media_version": MEDIA_VERSION, "characters": [portrait]}
    return card, observations, root


def test_scoped_visuals_require_evidence_and_never_appear_under_another_costume(tmp_path, monkeypatch):
    card, observations, root = fixture(tmp_path)
    assert not apply_descriptions([card], observations, root)
    path = tmp_path / "identity.json"
    path.write_text(json.dumps({"schema_version": 1, "knowledge_version": "fixture", "characters": [card]}),
                    encoding="utf-8")
    catalog = CharacterIdentityCatalog(path)
    monkeypatch.setattr(mvp_service, "_CHARACTER_IDENTITY", catalog)
    person = next(p for p in MVP_CHARACTERS if p.character_id == card["character_id"])
    service = object.__new__(mvp_service.MVPService)
    scoped = service._system_prompt(person, None)
    assert "仅限终端默认立绘" in scoped and "合成发色" in scoped
    assert "合成发色" not in service._system_prompt(person, "手写装扮")
    assert "合成发色" not in service._system_prompt(person, None, style_context={"status": "ambiguous"})
    assert "合成发色" not in catalog.facts_text("other")
    copy = catalog.card(person.character_id)
    copy["portrait"]["hair"] = "我尝试改写。"
    assert "尝试改写" not in catalog.facts_text(person.character_id)
    assert "stage_asset_sha256" not in scoped and "synthetic" not in scoped


@pytest.mark.parametrize("damage", ["wrong_person", "not_approved", "no_receipt", "swapped_art",
                                    "no_manifest", "no_source", "changed_text", "duplicate"])
def test_reject_invalid_or_stale_review(tmp_path, damage):
    card, observations, root = fixture(tmp_path)
    row = observations["characters"][0]
    if damage == "wrong_person":
        row["character_id"] = "someone-else"
    elif damage == "not_approved":
        row["review_status"] = "rejected"
    elif damage == "no_receipt":
        row["decision"] = None
    elif damage == "changed_text":
        row["hair"] = "我留着另一种发色。"
    elif damage == "swapped_art":
        (root / row["stage_asset_path"]).write_bytes(b"changed")
    elif damage == "no_manifest":
        (root / row["stage_asset_path"]).parent.parent.joinpath("manifest.json").unlink()
    elif damage == "duplicate":
        observations["characters"].append(deepcopy(row))
    assert apply_descriptions([card], observations, None if damage == "no_source" else root)


@pytest.mark.parametrize("field", ["portrait", "self_description"])
def test_runtime_rejects_hidden_drafts_or_new_body_claims(tmp_path, field):
    card, observations, _ = fixture(tmp_path)
    row = observations["characters"][0]
    if field == "portrait":
        card[field] = {**row, "review_status": "draft", "decision": None}
    else:
        card[field] = "我有未经证实的体态。"
    path = tmp_path / "identity.json"
    path.write_text(json.dumps({"schema_version": 1, "knowledge_version": "t", "characters": [card]}),
                    encoding="utf-8")
    with pytest.raises(PublicKnowledgeError):
        CharacterIdentityCatalog(path)
