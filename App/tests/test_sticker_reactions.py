"""Synthetic catalogues only. Real pictures stay in the release media package."""
from backend.snow_app.public_service import PublicChatService
from backend.snow_app.sticker_reactions import labelled, visual_labels


def test_visual_names_follow_source_bytes_not_filenames():
    rows = visual_labels()
    assert len(rows) == 363 and sum("动图" in label.split() for label in rows.values()) == 29
    assert all(len(bytes.fromhex(digest)) == 32 and len(row.split()) >= 3 for digest, row in rows.items())
    digest = next(key for key, value in rows.items() if "键盘" in value)
    original = {"caption": "测试图1\n甲·星光", "emotion_tags": ["neutral"], "sha256": digest}
    shown = labelled(original)
    assert "键盘" in " ".join([shown["caption"], *shown["emotion_tags"]])
    assert "星光" in shown["emotion_tags"] and "\n" not in shown["caption"]
    assert shown["source_caption"] == original["caption"]
    replacement = dict(original, sha256="f" * 64)
    assert labelled(replacement) == replacement


def test_shared_choices_match_mood_and_follow_negative_requests():
    class Catalog:
        def reactions(self):
            return [
                {"asset_id": "own-image", "character_ids": ["A"], "caption": "早安", "emotion_tags": ["起床"]},
                {"asset_id": "sleep-img", "character_ids": ["B"], "caption": "盖被子", "emotion_tags": ["晚安"]},
            ]

    chat = object.__new__(PublicChatService)
    chat.stickers = Catalog()

    def choices(message, n=0):
        return chat.sticker_candidates(request_id=str(n), character_id="A", message=message)

    assert not choices("不要发表情包，直接回答")
    assert choices("发个晚安的表情包")[0]["asset_id"] == "sleep-img"
    for text, low, high in (("怎么走", 30, 50), ("哈哈", 60, 80), ("太棒了", 76, 95)):
        seen = sum(bool(choices(text, index)) for index in range(200))
        assert low <= seen / 2 <= high
