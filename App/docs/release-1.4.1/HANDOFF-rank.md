# 1.4.1 剧情回忆排序

## 验收结果

关闭开关时，102/102 道开发题与基础版本的完整响应逐字节一致。开启后，旧留出剧情 recall@5 从 0.067 升到 0.667，新留出从 0.280 升到 0.700。新留出 25 道口语剧情题从 0.120 升到 0.740。开启时三套数据共 84/84 道保护类题的完整响应仍与基础版本相同。

| 集合 | 剧情题 | 剧情 recall@5 原版 → 1.4.1 | 剧情 MRR 原版 → 1.4.1 | 时装 recall@5 | 语音 recall@5 | 全部探针超 3 秒 原版 → 1.4.1 |
|---|---:|---:|---:|---:|---:|---:|
| 开发 | 64 | 0.172 → 0.734 | 0.128 → 0.701 | 1.000 → 1.000 | 0.667 → 0.667 | 4/102 → 4/102 |
| 旧留出 | 15 | 0.067 → 0.667 | 0.067 → 0.667 | 1.000 → 1.000 | 1.000 → 1.000 | 16/35 → 9/35 |
| 新留出 | 50 | 0.280 → 0.700 | 0.235 → 0.700 | 1.000 → 1.000 | 1.000 → 1.000 | 24/76 → 18/76 |

| 剧情检索延迟，毫秒 | 原版重排 P50/P95 | 1.4.1 重排 P50/P95 | 原版全程 P50/P95 | 1.4.1 全程 P50/P95 |
|---|---:|---:|---:|---:|
| 开发 | 568/883 | 60/813 | 761/2967 | 275/2419 |
| 旧留出 | 2082/3561 | 226/3990 | 3054/4979 | 1033/7831 |
| 新留出 | 1855/2777 | 108/2692 | 2349/3485 | 683/3608 |

旧留出只有 15 道剧情题，P95 取最大值。1.4.1 最慢两道均为事件题，`q_07c9440dc29c511c` 重排从 2055 升至 3990 毫秒，`q_2a17bcf509f71b19` 从 1652 升至 3486 毫秒。这两题的原有意图都含 relationship 与 current_state，守卫关闭了引文前置，返回 ID 顺序也相同。原版自己的最慢题从 3561 降至 2015 毫秒。上述数据保留了两个版本的真实慢请求，无法凭不同时间运行的单样本将差异归于机器负载。全程超过 3 秒的题数见表。

528 条正式版本—问题记录中，混合检索均在 3 秒内，最慢为原版旧留出的 1517 毫秒，单题最多返回 8 条。所有依赖故障题均以关闭向量后的词法检索完成。生成供应商调用为零。

针对时段负载变化，再用冻结开发集的 19 道代表题（12 道剧情、7 道保护类），对每题捕捉同一份可见候选，开关各跑两次，按 ABBA/BAAB 交错。全组纯重排墙钟 P50/P95 从 1105/3074 降至 451/2684 毫秒，线程 CPU 从 1055/2172 降至 430/1727 毫秒。剧情的同题耗时倍数中位数为 0.077，剧情墙钟 P95 从 3074 降至 2684 毫秒。保护类同题墙钟倍数中位数为 1.049、CPU 为 0.981，墙钟 P95 从 2177 升至 2441 毫秒。该分层复放支持剧情重排在相同候选下没有明显变慢；保护类墙钟尾部只有七题，线上长尾仍需在候选环境观察。

留出测试后，新增 `story_recall.py` 仅调整格式与标准库导入顺序。两版导入集及其余所有语法树节点完全一致，语法摘要和格式化前后源码哈希存于 `rank-equivalence.json`。排序参数保持锁定。

## 变更与开关

`PUBLIC_STORY_RECALL_RANK_V1` 默认关闭，发布配置取 `on`。明确询问原作台词、归属、场景、事件先后、在场人物或日期，而且带可核对的文本片段时，服务在现有角色视图内寻找剧情证据。命中整句且匹配指定篇名优先，其次为整句命中；有指定篇名的长引文还可凭局部标记中断前后的有序两端匹配。最多前置两个符合条件的片段，按原顺序补足普通结果。每次返回最多八条。

对口语引文，只有引号外各子句原先都按闲聊处理、且没有否定、动作、将来或假设时，才把这一问识别为过去的剧情回忆。时装、最新状态、关系、后勤和同伴社交沿用原有守卫；共享聊天经历和引文中的动作不触发补召回授权。角色范围和来源归属须分别通过现有检查。开关关闭时走原有意图和排序。未变更混合检索期限、生成、会话历史或请求大小的设置。

排序模块使用包内 wiki 正文和角色视图；语料、向量、索引、文档 ID 和模型都使用 1.4.0 原版。评测代码及合成测试可进 Git，真实题目和逐题结果保存在本机忽略目录 `App/runtime/release-1.4.1/eval/`。

复核 `625df63f` 的 `MVPService._rerank_hits`，角色直接资料加 42 分。非直接主线仅在意图不含 experience 时减 18 分。首轮多样化通常每种来源至多 3 条、每个故事至多 1 条；最新状态的来源上限为 4，关系的故事上限为 2。初核中的 54 个是角色范围内未返回的证据，具体落选环节须观察入口、原始分数、首轮配额、后续规则和最终结果。

以独立追踪重新运行原 70 题、76 个证据单元，70/70 道最终 ID 顺序与正式原版一致。18 个单元最终返回，4 个处于角色范围外。其余 54 个可见未返回的单元均曾进入混合/回退候选与角色直接资料的并集。其中 48 个单元最高原始名次低于前八，首轮均未入选（其中 1 个被首轮配额明确暂缓）；3 个排进原始前八，因首轮来源或故事配额移出；3 个通过首轮配额，后来被替换或意图规则移出。全部单元中有 9 个在重排入口还缺席，由直接资料补入。本实验未改来源桶数，无法量化旧实验新增游戏来源名额的独立贡献。

## 评测方法

- 先冻结开发集 102 题（原 70 题和同证据口语改写 32 题）、原留出 35 题和新留出 76 题（其中 25 题为口语改写）。新题来自原 RAG-4 生成器，以固定盐排序并排除任何旧开发或旧留出已用的 wiki 页、wiki 行和游戏行。新留出覆盖 49 个来源页。生成器及三份金标指纹见 `gold/freeze.json`。口语和原问共享证据，题数没有独立页面数那么多。
- 使用同一台 Windows 11、AMD Ryzen 9 7940HS 机器和同一套离线方法顺序测量。公共仓库读取生产包、原始 FTS5 和 8,799 份既有向量。使用本地固定 BGE 快照、CPU 四线程、512 维精确余弦；HTTP 调用以进程内传输响应，并按题模拟 embedding 故障。未测线上 Qdrant、Neo4j 网络或回答生成。检索通过生产 `parse_turn_frame`、`PublicRuntimeRepository`、`MVPService.retrieve` 正常路径。每题重置依赖健康状态，避免注入的故障串入下一题。模型、文档、视图及角色资料已预热。机器上有其他任务，因此以同机分位数与逐题超限记录解释耗时。
- 每题按出处、片段内容、需要时的说话人邻近范围或配套上下文判断。剧情总召回按题等权，涵盖原台词、场景、事件、在场人物、日期事件及依赖故障。时装、语音单列。闲聊、人设、关系、当前状态、跨角色单列为守卫。两份留出各做一次原版与锁定版对照。新留出没有可分配的独立日期和闲聊页面，语音仅一题。保留结果后未用留出调参。
- 为复核关开关，原版与新版串行对同一开发集运行。响应里原本可变的耗时字段由同一确定性时钟生成，其他字段照常序列化，保留字段顺序、完整正文、元数据、ID、打分、帧、诊断等所有字段。逐题比较 UTF-8 完整响应的长度、SHA256 和各字段摘要。对外总耗时、混合检索和重排分别用真实时钟测量。整次调用还包括检索前准备、关系/图谱上下文和意图筛选，可能超过内部三秒混合检索期限。
- 本机 `排序评测.md` 包含三组分项、守卫对照、名额诊断。各版本目录下的 `queries.jsonl` 是逐题结果，`metrics.json` 含命中率和召回率 @1/3/5/8、MRR、延迟、噪声、重复度及超限计数。从已封存的返回顺序查回原包正文，528/528 条版本—问题记录的全部内容评分复算一致，见 `score-reconstruction.json`。`rank-lock.json` 留存首次留出测量前的源码哈希，`SHA256SUMS` 覆盖正式评测产物。

## 从零复核

在 1.4.1 工作树的 `App` 目录执行。选择新的空目标目录，保留正式封存结果。

```powershell
$env:PYTHONHASHSEED = '0'
$py = 'C:/Users/25685/Desktop/Myprojects/Project_Snow/App/.venv/Scripts/python.exe'
$release = 'C:/Users/25685/.codex/worktrees/snow-1.4.0/App/runtime/releases/2026.11.23.1'
$model = 'C:/Users/25685/workspace/scope-pref-artifacts/b2_resources/models/bge-small-zh-v1.5/7999e1d3359715c523056ef9478215996d62a620'
$derived = 'C:/Users/25685/Desktop/Myprojects/Reserve_Snow/derived/game-text'
$rag4 = 'C:/Users/25685/.codex/worktrees/snow-text-rag/App/pipelines/text_rag'
$out = Join-Path (Get-Location) 'runtime/release-1.4.1/eval-recheck'
New-Item -ItemType Directory -ErrorAction Stop $out | Out-Null
git -C .. archive --format=zip --output="$out/baseline.zip" 625df63f App/backend App/config App/pipelines
Expand-Archive "$out/baseline.zip" "$out/baseline-code"
& $py -X utf8 -m pipelines.freeze_story_recall --rag4 $rag4 --derived $derived --release $release --out "$out/gold"
Get-FileHash backend/snow_app/story_recall.py,backend/snow_app/dialogue_turn.py,backend/snow_app/mvp_service.py | Select-Object Hash,Path | ConvertTo-Json | Set-Content "$out/rank-lock.json" -Encoding utf8

function Measure-SnowRank($engine, $split, $version, $flag) {
    & $py -X utf8 -m pipelines.evaluate_story_recall --engine $engine --release $release --model $model --gold "$out/gold/$split.jsonl" --out "$out/$version" --flag $flag
    if ($LASTEXITCODE -ne 0) { throw "Rank measurement failed: $version" }
}
Measure-SnowRank "$out/baseline-code/App" development '1.4.0-dev' off
Measure-SnowRank . development '1.4.1-off-dev' off
Measure-SnowRank . development '1.4.1-on-dev' on
foreach ($split in @('old-holdout', 'new-holdout')) {
    Measure-SnowRank "$out/baseline-code/App" $split "1.4.0-$split" off
    Measure-SnowRank . $split "1.4.1-$split" on
}
& $py -X utf8 -m pipelines.evaluate_story_recall --engine "$out/baseline-code/App" --release $release --model $model --gold "$derived/eval/gold/dev.jsonl" --out "$out/1.4.0-quota-diagnosis" --flag off --diagnose-stages
& $py -X utf8 -m pipelines.profile_story_rerank --release $release --model $model --gold "$out/gold/development.jsonl" --out "$out/paired-rerank"
& $py -X utf8 -m pipelines.report_story_recall --eval-root $out --verify-release $release
& $py -X utf8 -m pytest -q tests/test_story_recall_rank.py tests/test_dialogue_domains.py
```
