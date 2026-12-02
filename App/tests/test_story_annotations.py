"""Synthetic release-sidecar, source-drift and model-prompt regressions."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from backend.snow_app import story_annotations
from backend.snow_app.mvp_policy import MVP_CHARACTERS
from backend.snow_app.mvp_service import MVPService
from pipelines.build_story_annotations import project_rows
from pipelines.check_story_evidence import FILES, digest, verify_tables
from pipelines.common import clean_wikitext
from pipelines.prepare_story_evidence import write_json


class StoryAnnotationsTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.page = "Data/Source/synthetic.wikitext"
        self.data = self.root/"Data"
        self.source = self.root/self.page
        self.source.parent.mkdir(parents=True)
        self.lines = [
            "{{剧情格式文本|角色=测试甲|对话=合成的序言提供位置参考。}}",
            "{{剧情旁白文本|对话=选择圆形盒子。}}",
            "{{剧情格式文本|角色=测试乙|对话=显示圆形路径。}}",
            "{{剧情旁白文本|对话=选择方形盒子。}}",
            "{{剧情格式文本|角色=测试甲|对话=光点沿标尺从零移到三。}}",
            "{{剧情格式文本|角色=测试乙|对话=合成的尾声提供位置参考。}}",
        ]
        self.source.write_text("\n".join(self.lines),encoding="utf-8")
        self.doc_id = "doc_1234567890abcdef"
        self.text = clean_wikitext("\n".join(self.lines))
        self.doc = {"document_id":self.doc_id,"local_path":self.page,"text":self.text}
        self.doc_path = self.root/"documents.jsonl"
        self.doc_path.write_text(json.dumps(self.doc,ensure_ascii=False)+"\n",encoding="utf-8")
        self.tables = self.root/"story"
        self.retained = {"local_path":self.page,"line":2,"sha256":digest(self.lines[1])}
        self.write(FILES[0],[self.retained])
        labels = [(2,{"kind":"option","group":"G001","choice":1}),
                  (3,{"kind":"branch","group":"G001","choice":1}),
                  (4,{"kind":"option","group":"G001","choice":2}),
                  (5,{"kind":"narration"}),(6,{"kind":"speaker","speaker":"测试丙"})]
        pairs = [({"local_path":self.page,"line":i,"end_line":i}, tag) for i,tag in labels]
        self.rows = project_rows(pairs,self.data,{self.page:[self.doc]})
        self.write(FILES[1],self.rows)

    def write(self,name,rows):
        write_json(self.tables/name,{"schema_version":1,"rows":rows})

    def test_build_replays_source_and_rejects_refreshed_or_shifted_line(self):
        self.assertEqual(verify_tables(self.tables,self.data,self.doc_path)["annotations"],5)
        self.source.write_text("\n".join(self.lines).replace("选择圆形盒子","改用另一种合成写法"),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"synthetic.wikitext:2 retained line"):
            verify_tables(self.tables,self.data,self.doc_path)

    def test_no_raw_text_or_stale_document_can_enter_sidecar(self):
        self.write(FILES[0],[dict(self.retained,text="人工测试数据")])
        with self.assertRaisesRegex(ValueError,"invalid retained"):
            verify_tables(self.tables,self.data,self.doc_path)
        self.write(FILES[0],[self.retained])
        self.rows[0]["locations"][0]["start"] += 1
        self.write(FILES[1],self.rows)
        with self.assertRaisesRegex(ValueError,"physical wiki"):
            verify_tables(self.tables,self.data,self.doc_path)
        self.doc_path.write_text(json.dumps(dict(self.doc,text="revised")),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"projection changed"):
            verify_tables(self.tables,None,self.doc_path)

    def test_real_prompt_keeps_original_hit_and_ids_and_only_changes_presentation(self):
        instance = object.__new__(MVPService)
        instance.runtime_root = self.root
        instance.repository = Mock()
        instance.repository.documents_by_id.return_value = {self.doc_id:self.doc}
        hits = [{"citation":{"document_id":self.doc_id,"source_type":"main_story","title":"合成样本"},
                 "text":self.text}]
        def prompt(value):
            context = {"hits":hits,"provisional_relations":[],
                       "local_now":datetime(2026,1,1,tzinfo=timezone.utc)}
            with patch.dict("os.environ",{"PUBLIC_STORY_ANNOTATIONS_V1":value}):
                return instance._prompt(MVP_CHARACTERS[0],"回忆合成情节",context)
        snapshot = copy.deepcopy(hits)
        off, on = prompt("off"), prompt("on")
        old, new = json.loads(off), json.loads(on)
        expected = old["evidence"][0]
        evidence = new["evidence"][0]
        self.assertEqual(expected["text"],self.text)
        self.assertEqual(evidence["document_id"],self.doc_id)
        self.assertEqual(hits,snapshot)
        self.assertIn("互斥选项 G001/1",evidence["text"])
        self.assertIn("互斥选项 G001/2",evidence["text"])
        self.assertIn("仅在选择 G001/1 后发生",evidence["text"])
        self.assertIn("（旁白）光点",evidence["text"])
        self.assertIn("【测试丙的台词】合成的尾声",evidence["text"])
        self.assertNotIn("官方",evidence["text"])
        evidence["text"] = expected["text"]
        self.assertEqual(new,old)
        self.assertEqual(prompt("off"),off)
        instance.runtime_root = self.root/"legacy"
        self.assertEqual(prompt("on"),off)

    def test_runtime_skips_changed_content_and_exactly_locates_repeat(self):
        index = story_annotations.release_index(self.root)
        self.assertEqual(story_annotations.render(index,self.doc_id,self.text+"!"),self.text+"!")
        lines = self.lines + [self.lines[1],self.lines[0]]
        self.source.write_text("\n".join(lines),encoding="utf-8")
        doc = {**self.doc,"text":clean_wikitext("\n".join(lines))}
        tag = ({"local_path":self.page,"line":7,"end_line":7},{"kind":"narration"})
        row = project_rows([tag],self.data,{self.page:[doc]})[0]
        span = row["locations"][0]
        self.assertGreater(span["start"],doc["text"].index("选择圆形盒子"))
        self.assertEqual(doc["text"][span["body_start"]:span["end"]],"选择圆形盒子。")
