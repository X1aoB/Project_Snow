# 保留 wiki 原句与构建检查

1.4.1 固定 144 个不同的 wiki 物理行位置。已逐一确认这些原句仍出现在父包 2026.11.23.1 的已署名文档中。保留表仅含页面相对路径、从 1 开始的物理行号及该行 UTF-8 字节的 SHA-256，换行符不参与计算。原句与两侧历史证据仅保存在本机忽略目录。固定表用于构建，模型提示的生成路径不读取它。

|来源|审查数|加入固定清单的行|复核结果|
|---|---:|---:|---|
|D10|28|28|各行均与补丁前同一 Key 的文本相合。17 行涉及亲密叙述或其场景上下文，11 行为称呼、地点、措辞等其他改动。全部保留。|
|D2|176|98|115 行在两侧游戏锚点之间仅见于 wiki，其中 98 行属于亲密叙述段及其衔接内容，另有 17 行其他内容。61 条编者注释另列。98 行中有 6 行有同表、相同旧文、Key 位于两锚点之间且补丁删除该 Key 的历史见证。其余 92 行只能证实当前快照的差别。|
|D3|468|20|14 行存在暗示或语气强度差异，另保留 6 行关系称谓差异。其余包括 114 条表面差异、9 条拆合与 325 条其他候选。三条 D3 有相同 Key 的历史改写；其中两条已计入 D10，另一条为 D10 已保护的普通称呼修订。|
|wiki 与补丁现文一致|2|0|两个 Key 都能读到旧值。这两处是补丁写入的新措辞，记录的是已有关联 Key 的替换。|

D2、D3 的保留判断按两侧文字和紧邻上下文作出。没有旧版本见证的行，不据此判断改写发生的时间或动机。页内行移动、原句被替换或删去都会使校验非零退出，同时输出涉及的页面和原行号。保留行所在片段的原始文档 ID、文本和引用继续由父包提供。

## 本机证据

- `runtime/release-1.4.1/story-review/source-review.jsonl` 有 674 条逐项处理记录，按 D10、D2、D3、现文对照顺序排列，提供 wiki 的页面、物理行、URL，游戏侧的包、表与 Key，另列能回查的历史变化。SHA-256 为 `3f92dfc68e66f9245bd83c599a0e6bb61bcbecd9ccd3cdf45bc7324189189eb4`。
- `runtime/release-1.4.1/story-review/review-summary.json` 记录分项计数和父包署名交集。SHA-256 为 `36c850f817396fe5638aa7a12774a4dd9efc6f2bbfa7d9ab9747c82b69e8efd1`。
- 输入差异文件的全文摘要锁定在 `pipelines/prepare_story_evidence.py` 的 REVIEW_INPUTS。文件内容或记录顺序变化时，准备工具要求重新审阅。
- 父包 manifest SHA-256 为 `a081b62590be8dabaa7db0e0e5c0bdfe24c24398799a8b26088299fdd7db58d7`，文档文件 SHA-256 为 `d3f48f6ad2c79401d73c899b7e87087af1b5928384724e0a9b0c0877845e36ae`。在 Git 中登记的固定表 `config/story_evidence/retained_lines.v1.json` 的 SHA-256 为 `40c890d43b7e2c5698f958c487bef9a716429a4422dfd713bb59f72f43a8f25a`。

## 从零生成与校验

在新 worktree 的 App 目录执行。以下变量均为本机源材料，可替换为其他机器的相应绝对路径。

```powershell
$gameEvidence = 'C:/Users/25685/Desktop/Myprojects/Reserve_Snow/derived/game-text'
$wikiData = 'C:/Users/25685/Desktop/Myprojects/Project_Snow/Data'
$parentPack = 'C:/Users/25685/.codex/worktrees/snow-1.4.0/App/runtime/releases/2026.11.23.1'
python -X utf8 -m pipelines.prepare_story_evidence --root $gameEvidence --data $wikiData --parent $parentPack --target config/story_evidence --audit runtime/release-1.4.1/story-review --identity config/public_knowledge/character_identity.v1.json
python -X utf8 -m pipelines.check_story_evidence --tables config/story_evidence --data $wikiData --documents "$parentPack/lakehouse/documents.jsonl"
python -X utf8 -m pytest -q tests/test_story_annotations.py
```

四个纯合成测试通过，覆盖源行替换、块内位置偏移、过时文档、额外原文字段、开关及真实模型提示组装。每包前已读意见箱 1.4.1 与未关闭条目，本包开工时没有未关闭的 R141 编号。签名与候选验收由发布交接跟进。

## 重新抓取后的常规全量构建

运行 `scripts/build_data_release.py <版本> --data-root <本次抓取的Data目录>` 时，公开构建从该目录重读固定位置，并核对每个固定页面在当次 lakehouse 文档中仍存在。没有指定参数时读取 `DATA_ROOT`，再回落到 checkout 的 Data 目录。该校验在创建输出目录之前执行，且适用于今后的数据包版本。旧包可以继续直接读取；从当前代码构建历史合成样本时，测试使用自己的源文件和固定摘要。

全量构建复用 `pipelines.check_story_evidence.verify_retained_lines`。旧父包文档 ID 和块内偏移只用于单独的 1.4.1 元数据扩展。未来数据包可以重切块，更换文档 ID。五个合成 CLI 场景覆盖未来版本成功重切、新抓取内容替换、短页导致缺行、源文件缺失、以及源文件尚在但页面已从文档中剔除。四个测试文件合计通过 25 项及 3 个子测试；5 项需要外部服务或定向环境的测试跳过。

```powershell
python -X utf8 -m pytest -q tests/test_full_build_retained_lines.py tests/test_story_annotations.py tests/test_story_data_release.py tests/test_data_release.py
```
