"""Synthetic regressions for story retrieval and protected domains."""

from __future__ import annotations

from unittest import TestCase
from unittest.mock import patch

from backend.snow_app.dialogue_turn import parse_turn_frame
from backend.snow_app.mvp_service import MVPService
from backend.snow_app.repository import RuntimeRepository
from backend.snow_app.story_recall import question_clue


def document(identifier, text, kind, owner=None):
    return {
        "document_id": identifier,
        "source_type": kind,
        "title": "合成章节",
        "page_id": identifier,
        "text": text,
        "metadata": {"character_id": owner, "source_priority": 0.6},
    }


class StoryRecallTests(TestCase):
    def test_quoted_recall_adds_visible_corpus_hit_only(self):
        phrase = "铜箱里的纸片染上了蓝色"
        docs = [
            document("visible", phrase, "main_story"),
            document("outside", phrase, "main_story"),
            document("wrong_owner", phrase, "character_story", "other"),
            document("direct", "无关问候", "character_profile", "me"),
        ]
        service = object.__new__(MVPService)
        service.repository = object.__new__(RuntimeRepository)
        service._runtime_documents_by_id = lambda: {d["document_id"]: d for d in docs}
        view = {"retrieval_document_ids": ["visible", "wrong_owner", "direct"]}
        initial = [service._hit_from_document(docs[3])]
        query = f"原作里，谁说过「{phrase}」？"

        def run(value):
            with patch.dict("os.environ", {"PUBLIC_STORY_RECALL_RANK_V1": value}):
                hits, _ = service._rerank_hits(initial, "me", view, {}, query, 8)
                return [h["citation"]["document_id"] for h in hits]

        self.assertEqual(run("off"), ["direct"])
        self.assertEqual(run("on"), ["visible", "direct"])

    def test_matching_requires_a_narrative_source_and_corroborates_interrupted_quotes(self):
        phrase = "蓝色木箱里的收据落在了灰色围巾旁边"
        clue = question_clue(f"《合成章节》里，谁说过“{phrase}”？")
        self.assertIsNotNone(clue)
        intact = document("exact", phrase, "main_story")
        other_title = {**intact, "title": "别的章节"}
        interrupted = document("interrupted", phrase[:9] + "编者注" + phrase[9:], "main_story")
        self.assertGreater(clue.match(intact), clue.match(other_title))
        self.assertGreater(clue.match(other_title), clue.match(interrupted))
        self.assertGreater(clue.match(interrupted), 0)
        self.assertEqual(clue.match({**interrupted, "title": "别的章节"}), 0)
        self.assertEqual(clue.match({**intact, "source_type": "costume"}), 0)

    def test_oral_recall_keeps_quotes_non_actionable(self):
        with patch.dict("os.environ", {"PUBLIC_STORY_RECALL_RANK_V1": "on"}):
            frame = parse_turn_frame("还记得那句“现在去训练场吧”吗，是谁说的来着？")
            self.assertEqual(frame.domain, "canon_recall")
            self.assertFalse(any(c.actionable for c in frame.clauses))
            history = parse_turn_frame("昨天我们聊天时谁说过“现在去训练场吧”？")
            self.assertNotEqual(history.domain, "canon_recall")
            for text in [
                "哪套时装的语音说过「铜箱里的纸片染上了蓝色」？",
                "别说原作里谁说过「铜箱里的纸片染上了蓝色」",
                "你现在和她是什么关系？",
                "还记得那次吃饭吗？",
            ]:
                self.assertIsNone(question_clue(text))
        with patch.dict("os.environ", {"PUBLIC_STORY_RECALL_RANK_V1": "off"}):
            self.assertNotEqual(
                parse_turn_frame("还记得那句“蚂蚁绕过小桶”吗，是谁说的来着？").domain, "canon_recall"
            )
