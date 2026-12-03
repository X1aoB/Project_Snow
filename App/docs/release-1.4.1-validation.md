# 小吉终端 1.4.1 发布验证

2026-12-03 17:35:53 香港时间，蓝色 1.4.1 完成生产晋级，线上提交为 `a75b14340637808919795238b31ea90030521929`，数据版本为 `2026.12.01.1`。绿色 1.4.0 保留为回退版本。构建制品、候选及生产观测均对应这次实际晋级的提交。[主线 CI](https://github.com/X1aoB/Project_Snow/actions/runs/47028203323) · [签名发布制品](https://github.com/X1aoB/Project_Snow/releases/tag/candidate-a75b14340637808919795238b31ea90030521929)

## 检索、语料与身份

排序保留现有角色可见范围、时装与后勤约束。出现明确原作回忆线索时，在符合条件的剧情段落里比对引用，最多预留两个匹配位置。语义守卫、三秒检索依赖期限、八条结果上限、十二轮历史与两次供应商调用上限沿用 1.4.0。逐类结果、计时方法和对照见 [排序交接](release-1.4.1/HANDOFF-rank.md)。

| 剧情类查询 | 查询数 | recall@5（1.4.0 → 1.4.1） | 重排 P95（毫秒，1.4.0 → 1.4.1） |
|---|---:|---:|---:|
| 开发 | 64 | 17.19% → 73.44% | 883 → 813 |
| 旧留出 | 15 | 6.67% → 66.67% | 3,561 → 3,990 |
| 新留出 | 50 | 28.00% → 70.00% | 2,777 → 2,692 |

两组留出的时装、语音 recall@5 各为 100%，与旧版相同。新留出中 25 道口语剧情题从 12% 升到 74%。三套数据里，84 道保护类题在排序开启后完整返回逐字节一致。旧留出的剧情 P95 是该组最大值。新留出的剧情全程 P95 从 3,485 升到 3,608 毫秒。两份留出集的全部探针中，全程超过三秒的题数分别从 16/35 降到 9/35、从 24/76 降到 18/76。

另对 19 道开发代表题冻结每题输入，交替开关重放排序。纯重排墙钟 P50/P95 从 1,105/3,074 降至 451/2,684 毫秒。7 道保护类题的墙钟 P95 从 2,177 升至 2,441 毫秒。具体候选需继续观察整次请求的长尾。

本机已构建的正式数据版本为 `2026.12.01.1`，父包为 `2026.11.23.1`，父 manifest 的 SHA-256 为 `a081b62590be8dabaa7db0e0e5c0bdfe24c24398799a8b26088299fdd7db58d7`。保留 8,799 个既有文档 ID 与正文，沿用同一套向量、FTS 索引、人物、图谱与风格审核记录。新文件为位置标注与原句指纹表。变换说明写入每个涉及页面的 ATTRIBUTION 记录和 LICENSES。1.4.1 校验器核对父清单、继承文件库存及统计、附表摘要与署名。客户端原句及游戏来源文档未列入公共包。

144 个 wiki 物理行位置受指纹检查。649 项标注覆盖 90 组互斥选项、其分支、85 处台词类型差异及 3 处角色归属纠正；标注只在组装模型证据时套用。身份卡版本为 `snow-identity-2026-12-01.1`，补了 3 项身高和 6 套已核实的可玩装甲。详见 [原句](release-1.4.1/HANDOFF-retained-lines.md)、[剧情标注](release-1.4.1/HANDOFF-story-annotations.md) 和 [身份卡](release-1.4.1/HANDOFF-identity.md)。

## 候选配置

每个签名候选 SHA 均据 [1.4.1 开关模板](../ops/candidate-flags/1.4.1.env) 单独写入 `/etc/project-snow/candidate-flags/<完整 SHA>.env`，root:root、0600、LF，不能改写另一 SHA 的文件。旧值以 1.4.0 生产核验材料 `production-625df63f40d3/copy-flags.json` 为据。原有 21 项与该记录逐键核对。其余主机设置继续由 deploy.sh 读取原生产配置。

| 开关 | 1.4.0 | 1.4.1 发布值 |
|---|---|---|
| PUBLIC_STORY_RECALL_RANK_V1 | 未设置，等效 false | true |
| PUBLIC_STORY_ANNOTATIONS_V1 | 未设置，等效 false | true |
| PUBLIC_DIALOGUE_DOMAINS_V2、PUBLIC_SCENE_ACTIONS_V2、PUBLIC_SESSION_MEMORY_V2 | true | true |
| PUBLIC_UI_SNOW_ADV、PUBLIC_PROACTIVE_MESSAGES_ENABLED、PUBLIC_BYOK_RETENTION_ENABLED、PUBLIC_VOICE_SURVEY_V1 | true | true |
| PUBLIC_OPENAI_PARAMETER_ADAPTER | on | on |
| PROJECT_SNOW_STYLE_EXAMPLES、COPY、FALLBACK | static / measure / legacy | 同旧值 |
| PROJECT_SNOW_STYLE_SIGNATURE_GUARD、SIGNATURE_PROMPT | bubu_legacy | 同旧值 |
| PROJECT_SNOW_STYLE_REGISTER_GUARD、REGISTER_PROMPT | fenny_legacy | 同旧值 |
| PROJECT_SNOW_STYLE_SHARED_FACTS、SITUATIONAL_CUES | futiya_legacy | 同旧值 |
| PROJECT_SNOW_STYLE_WINDOW、COEFFICIENT、EXAMPLE_COUNT、KEEP_REPEATED_LINES | 6 / 1.0 / 4 / true | 同旧值 |

表中的缩写沿用同一行首项的 PROJECT_SNOW_STYLE_ 前缀。两个新开关在应用默认关闭，在发布模板中开启。环境完整摘要随具体回执封存，改值需要重新取得候选回执。

## 数据包与回退验证

本次旧引擎放在 `runtime/release-1.4.1/eval/baseline-code/App`。重跑时可向新的临时目录解出 `git archive --format=zip --output=<新文件> 625df63f App/backend`，并令 `$oldApp` 指向解出的 App。设置 `SNOW_141_LEGACY_APP=$oldApp` 后，test_story_data_release.py 也会调用该版本的真实读取代码来测试合成包兼容性。

2026-12-02，小B授权本机打包 `2026.12.01.1` 时使用 `--allow-high-used-ratio`。默认使用率须低于 70%，该参数仅放开这一项。可用空间须至少 12 GiB，已有包重试绑定时同样检查。正式构建开始前（16:00:52 UTC，美东 11:00:52），C 盘使用率为 **90.5382%**，可用 **94,105,403,392 字节（87.6425 GiB）**。Windows 作业对象把整个构建限制在 8 个逻辑处理器、8 GiB 提交内存内，实测峰值为 81,235,968 字节。原始记录位于 `runtime/release-1.4.1/package/local-build-1202.json`。

下列命令在该 worktree 的 App 目录运行。`$base` 指向只读父包，`$data` 指向原项目 Data，`$out` 为此 worktree 的 `runtime/releases`，`$oldApp` 是从 625df63f 提取的 App 源码，`$py` 是本机项目 Python。构建命令使用同一次授权的本机资源限制启动器，启动器实测输出卷、核实 Windows 作业限制，再调用专用构建器并传入 `--allow-high-used-ratio --pin`。复现全新构建时使用另一个空输出目录与新的容量回执文件名。

```powershell
& $py -X utf8 scripts/build_story_data_release.py --base $base --data $data --check-inputs
& $py -B -X utf8 runtime/release-1.4.1/package/run_limited_build.py --base $base --data $data --output $out --receipt runtime/release-1.4.1/package/local-build-recheck.json
& $py -B -X utf8 scripts/verify_data_release.py "$out/2026.12.01.1" --expected-version 2026.12.01.1
& $py -X utf8 scripts/check_story_release_compat.py --old-app $oldApp --parent $base --child "$out/2026.12.01.1" --out runtime/release-1.4.1/package/reader-old-new-old.json
```

新包共 297,948,662 字节，manifest 的 SHA-256 为 `fc29b289e717ce767745d2496d3d7a8dbef726c01a132b74b23fd34e11ba460d`。两个发行指针已核实。21 个清单文件中，17 个继承文件与父包摘要一致（含正文、向量、词法索引与人工风格审核资料），两份署名许可文件更新，另增加两张附表。对真实文档应用新包标注，命中 189 个文档的 778 个位置。详见 `runtime/release-1.4.1/package/payload-1202.json`。

1.4.0 与 1.4.1 的校验器都通过父、新两包。两个版本的实际读取器各按“父包 → 新包 → 父包”回读三次，8,799 个文档 ID 和 FTS 探针结果一致，回退后恢复原读取结果。服务索引版本依次为 `2026.08.19.1 → 2026.12.01.1 → 2026.08.19.1`。逐次回执在 `runtime/release-1.4.1/package/reader-old-new-old.json`。正式候选须验证新包自己的 Qdrant 集合与 Neo4j 数据集，并保留旧包、旧服务索引、镜像和 colour 环境快照供回退。

### 本机构建后的回归证据

与 CI data 作业相同的 11 个测试模块使用合成输入运行，64 项及 3 个子测通过，4 项因本机缺少隔离 Neo4j 跳过。专用与通用构建器的测试覆盖默认 70% 边界、启用例外且可用恰好 12 GiB、低于下限一字节，以及从构建到绑定期间空间跌破下限。详见 `runtime/release-1.4.1/package/ci-data-1202.xml` 与 `capacity-guard-final.xml`。

绑定正式包后，服务与部署回归按与首轮相同的受影响用例重跑，使用合成数据、Git Bash、独立临时目录和冻结的 1.4.0 读取器。合计 409 项及 757 个子测通过，9 项因本机环境条件跳过，0 个失败。JUnit 与环境清单位于 `runtime/release-1.4.1/package/post-pin-integration-20261202/`。另在正式新包上关闭排序、标注，用同一冻结开发集重放检索，对照 1.4.0 父包响应的字节长度、整体摘要和逐字段摘要。102/102 道开发题完整响应逐字节一致，供应商调用为零。逐题比较记录位于 `runtime/release-1.4.1/package/child-off-byte-check.json`。本轮重放只使用开发集。

## Windows 桌面夜测

12 月 1 日的夜测在 `npm audit --audit-level=high` 检出 cross-spawn 的严重级别问题。12 月 2 日同一步又检出 tar 的高危问题。两次运行均使用 1.4.0 主线。桌面依赖已更新至 cross-spawn 7.1.2 和 tar 8.0.5，node-gyp 的适配层保留了流式解包接口。[12 月 1 日夜测](https://github.com/X1aoB/Project_Snow/actions/runs/46609268877) · [12 月 2 日夜测](https://github.com/X1aoB/Project_Snow/actions/runs/46912446162)

Windows 本机用 Node 22.23.5 和 npm 10.9.9 从锁文件安装，审计结果为 0 个严重、0 个高危、6 个中危。普通文件归档、流式头文件安装、错误传递和 Electron 品牌窗口均通过测试。修复提交 `0753363e` 通过 Windows 桌面作业、完整夜测和 PR 检查。#127 的合并提交为 `328adcde`，Git 树与通过检查的提交一致。[完整夜测](https://github.com/X1aoB/Project_Snow/actions/runs/46926644720) · [PR 检查](https://github.com/X1aoB/Project_Snow/actions/runs/46929690884) · [PR #127](https://github.com/X1aoB/Project_Snow/pull/127)

## 共享嵌入镜像

发布前的 Trivy 扫描检出旧共享镜像中的 libzstd1 安全问题。修补镜像通过扫描，正式 CI 与服务器隔离探针均验证了 9 个模型文件逐字节一致，以及 22 组 512 维向量的最大逐值差为 0。晋级后，在运行中的共享容器实读到 `libzstd1 1.5.7+dfsg-1+deb13u1`，9 个模型文件的清单摘要为 `70080da8c1539990d1ba9abad4d7a26ada4f5397f3eab914555398e81532a108`。单次共享授权已消费，GitHub 的批准镜像变量已按线上摘要更新并回读。[镜像验证作业](https://github.com/X1aoB/Project_Snow/actions/runs/47028203323/job/143992670440) · [共享服务交接](release-1.4.1/HANDOFF-embedding-security.md)

## 候选验收与生产晋级

小B批准回执 `2c06c7cef4d1b7fd4e1eb7aea06531b60c7dbcf942f2d2dfe8abbd5ed11b4a55`。验收工具绑定绿色提交 `625df63f40d3622864f43323cd0fa9e6f72aff9a` 与蓝色提交 `a75b14340637808919795238b31ea90030521929`，从服务器取回的 13 份候选报告已逐份核对摘要。应用与修补镜像均通过该提交的主线检查与发布证明。[主线 CI](https://github.com/X1aoB/Project_Snow/actions/runs/47028203323) · [发布证明](https://github.com/X1aoB/Project_Snow/actions/runs/47030556160)

| 发布指纹 | SHA-256 |
|---|---|
| 已签名组合清单 | `5273258eed7a5129400cd4844b1bf4b1a3779a35050c3555e903842fa5cc5ef8` |
| 发布证明 | `076ae5289ba9c325cddd79efe79d392c4a66cf7ea0b23b562bc155df8d5c8124` |
| 前端资源包 | `24991190ba8cde0c14569a2198c9853f9447d68d06a2589a552a7edb5ccfeb15` |
| 候选证据索引 | `3c0abec0cf26908cd6026fdcac31a15a1bfcea17d897e476a2d28b03c06695e3` |

12 月 3 日香港时间 12:06:09 完成候选暂存，17:34:42 登记批准，17:35:53 完成生产切换。晋级命令耗时 47.48 秒，退出码 0，期间重建了共享嵌入服务和反馈邮件容器。Caddy 报告三次源站证书缺少 OCSP 签发者 URL 的警告，切换后已通过公网 HTTPS 复验。三次服务器容量检查均使用原门槛。

| 检查时点 | 实际可用字节 | 要求可用字节 |
|---|---:|---:|
| 上传前 | 22,560,178,176 | 11,333,337,078 |
| 暂存前 | 22,262,165,504 | 11,035,366,902 |
| 晋级前 | 21,953,765,376 | 10,737,418,240 |

公网 `/public/v1/build-info` 返回批准的提交、应用 1.4.1 和数据 `2026.12.01.1`，`/public/v1/health/live` 返回 200。角色目录返回 22 人。公告预检发现一条新增公告 `2026-12-01-snow-1-4-1`，候选浏览器在 1440×1000 和 390×844 两个视口核验了未读、确认与刷新后的已读状态，两端均为零页面错误、零服务端写请求。上线后公告和版本信息均返回 `no-store`，实际公告摘要为 `bbe14c0d6160362d206f5f91ae03164e2fdca780087f73cc6d76934199cacbcc`。公网角色 WebP 分段请求返回 206，一年不可变缓存；角色目录缓存 300 秒，可在接下来的 60 秒内重新验证。

蓝色应用镜像摘要为 `sha256:9bdfe13121b9525becb7eeef4d5d5374d7de0f93669e05b88194c3512a21337b`，共享嵌入镜像为 `sha256:74b53c43c062386b6b83e534499a8f4a0adab664579d7179844803bfae90a3ca`。蓝色实际使用的 Qdrant 集合 `project_snow_documents__2026-12-01-1-749ff9d4` 含 8,799 个 512 维向量。Neo4j 使用数据集 `2026.12.01.1`，含 5,919 个节点、7,698 条边。

### 生产检索与回退

在运行中的蓝色应用容器内，以临时会话和真实检索依赖重放三道开发集问题。生产排序与标注开关均为 `true`。三题均返回角色可见的 8 条证据，供应商调用总计 0 次。

| 问法 | 目标证据排名 | 混合检索（毫秒） | 完整检索调用（毫秒） |
|---|---:|---:|---:|
| 原台词 | 1 | 1,653 | 2,742 |
| 场景 | 1 | 417 | 605 |
| 口语在场人物 | 1 | 1,108 | 1,670 |

在同一容器的隔离探针进程中关闭两个开关，原台词题的前八条及次序、带标注位置的提示证据均与冻结的 1.4.0 代码一致。恢复两个开关后，两项摘要均回到线上值。生产流量全程由蓝色承接。三题计时是单次冒烟结果，留出集的延迟分布见本文开头。

| 锚点 | 标识 |
|---|---|
| 绿色 1.4.0 回退锚点 | `625df63f40d3622864f43323cd0fa9e6f72aff9a-f841ebf777454032ee50bb0cc9cd33f70528c35bdb86a5da40bc406dbd0cedac` |
| 蓝色 1.4.1 晋级后归档 | `a75b14340637808919795238b31ea90030521929-9ea0f06ed4bbb5a7b28ae0a085991acec046ef657911f4ab1314fb1ee0f51e6c` |

晋级后重新核对绿色的 14 份配置、应用与嵌入镜像、父数据包的 19 个文件、1,514 个头像文件和 1,090 个贴图文件。暂存前已回读固定备份 `e3d34c3c657be96627fb47d3a43be3eec704038565d186b599eab2b761db2792`，该次备份里的旧蓝色为 `0fda9412`。表中的新蓝色锚点在晋级后另行生成。正式检索开关保持开启。恢复操作按[共享服务与回退规程](../ops/RECOVERY.md)执行。

### 上线后十分钟

香港时间 17:35:53 至 17:45:53，systemd 记录 9 次巡检成功完成，失败记录为 0。保留的早、晚两份状态快照均为正常；日志只保留每次任务完成状态。窗口末次巡检的数据库、检索、队列、磁盘、备份、排空和公网检查均正常，队列活动数及排队数均为 0。另有 8 次间隔路由采样通过，最后一次在窗口结束后约 4 秒。Caddy 与源站边缘容器的错误日志均未见 HTTP 5xx；因未启用全量访问日志，无法据此计算全站错误率。窗口内新增反馈和出箱记录均为 0，期末无待发、发送中或重试记录，本次没有实际反馈投递样本。

生产证据保存在本机 `App/runtime/release-1.4.1/release-ops/a75b14340637/`。查验批准与切换可读 `production-approval.json`、`production-promote.json`；公网、索引、开关回退与锚点分别见 `production-public.json`、`production-state.json`、`production-story-smoke.json`、`production-anchors.json`。观察窗口汇总见 `production-observation-final.json` 和 `production-monitor-window.json`。
