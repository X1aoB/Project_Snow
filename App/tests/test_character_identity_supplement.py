from copy import deepcopy

from pipelines.build_character_identity import apply_supplement


def card():
    return {"character_id": "fixture", "height": "160cm（自称162cm）", "armors": ["甲"], "evidence": {}}


def fact(field, value):
    return {"character_id": "fixture", "field": field, "value": value, "evidence": ["fixture/table#key"]}


def apply(cards, *facts):
    return apply_supplement(cards, {"schema_version": 1, "facts": list(facts)})


def test_merges_missing_facts_preserving_existing_armor_order_and_refs():
    item = card()
    del item["height"]
    assert apply([item], fact("height", "170cm"), fact("armor", "乙"), fact("armor", "甲")) == []
    expected = deepcopy(item)
    assert item["armors"] == ["甲", "乙"]
    assert item["height"] == "170cm" and item["evidence"]["height"]
    assert item["evidence"]["armor:乙"] == ["fixture/table#key"]
    assert apply([item], fact("height", "170cm"), fact("armor", "乙")) == []
    assert item == expected


def test_conflicting_height_preserves_existing_wording():
    item = card()
    assert apply([item], fact("height", "160cm"))
    assert item == card()


def test_rejects_bad_evidence_unknown_character_fields_and_duplicates():
    row = fact("armor", "乙")
    for patch in ({"character_id": "unknown"}, {"field": "alias"}, {"value": ""}, {"evidence": []}):
        item = card()
        assert apply([item], row | patch)
        assert item == card()
    assert apply([card()], row, row)
