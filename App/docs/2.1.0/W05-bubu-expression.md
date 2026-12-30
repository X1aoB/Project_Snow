# 卜卜动作表情对照

## 结论与范围

2.0.0 的三套装扮都有完整的 18 个状态。默认装扮的 72 个动作组合中，48 个指定短暂切换表情，24 个指定保留当前表情。小天师和灵鉴各有 72 个保留当前表情的组合。这些空值是有效选择。原图、映射、批准记录和各动作的替换选择均保持原样。

自动检查复现了两种现象。

* 角色切换骨架时，短动作已经在旧表情上计时。人为推迟一次加载后，旧版在新表情就绪时已走到 0.83 秒，超过受惊动作的 0.53 秒。新版到 0.08 秒，仍在动作内。新台词、暂停和离场能取消旧动作。
* 保留原脸时，卜卜自己的眉眼运动通常在约 0.87 秒才开始，晚于四种短动作。新版从当前表情的原有眼眉曲线取样。眉毛为静止零偏移时，使用同一骨架待机时已有的抬眉动作。轻靠时眼神稍收，受惊和后退时短促眨眼、睁眼后保持眉部动作。没有匹配轨道则保留原脸，不另选表情。

表情提示仍要求按语境独立判断动作后的持续神态，心情延续可保持。首个事件只播放一次，下条台词即便表情相同也可重新触发。换装模型从自己的播放轨道读取说话状态。额外表情只在静音时改动嘴部，保留原脸的动作只改眼眉。

## 18 个状态的实际来源

默认列给出已批准控制器中的脸部片段。后两列为本套循环片段的尾名，小天师用 `sp_girl020_stand`，灵鉴用 `sp_girl020a_stand`，下表的“待机”不加后缀。除待机外，两套各有独立的 `xj_costume_<状态>` 保持片段，同尾名不代表同一张脸。

| 状态 | 默认 | 小天师 | 灵鉴 |
|---|---|---|---|
| neutral | sp_girl020_stand | 待机 | 待机 |
| gentle_smile | xj_face_i4_gentle_smile | kaixin | kaixin |
| happy | xj_face_happy | kaixin | kaixin |
| amused | xj_face_i8_amused | kaixin | kaixin |
| teasing | xj_face_teasing | deyi | deyi |
| relieved | xj_face_i4_relieved | kaixin | kaixin |
| serious | xj_face_serious | yansu | yansu |
| focused | xj_face_i4_focused | yansu | yansu |
| thinking | xj_face_thinking | sikao | sikao |
| confused | xj_face_confused | yihuo | yihuo |
| skeptical | xj_face_i4_skeptical | yihuo | yihuo |
| concerned | xj_face_concerned | buan | buan |
| surprised | xj_face_surprised | jingya | jingya |
| embarrassed | xj_face_i4_embarrassed | beishang | beishang |
| sad | xj_face_sad | beishang | beishang |
| disappointed | xj_face_i8_disappointed | beishang | beishang |
| annoyed | xj_face_i8_annoyed | shengqi | shengqi |
| angry | xj_face_angry | shengqi | shengqi |

按同一取样时刻的眼眉嘴像素差排序，默认装扮最接近的是 neutral 与 embarrassed，差 991 像素，其次是 focused 与 skeptical，差 1,108 像素。小天师和灵鉴最接近的都是 happy 与 amused，分别差 990 和 1,028 像素。小天师的 confused、skeptical 仍沿用该装扮已有的 thinking 口型，眼眉保持本状态。这些相近状态应列入人工盲看。

## 自动证据

使用已固定的 2.0.0 包内模块和工作树模块，分别在隔离的 Chromium WebGL 中加载同一套资源。屏蔽所有外部请求。以头骨为基准固定相机，在 256 × 256 画面中单独绘制眼眉嘴，冻结原表情时钟，取动作前、最大权重区间中点和释放后 0.1 秒。每像素 RGBA 绝对差合计大于 36 计一次变化，峰值超过 20 像素算可测。每套按 18 个状态、4 个动作、静音与合成 PCM 两种输入，共 144 项。

| 装扮 | 旧版峰值可测 | 新版峰值可测 | 新版最小差异像素 | 新版最大残留像素 |
|---|---:|---:|---:|---:|
| 默认 | 96 / 144 | 144 / 144 | 392 | 0 |
| 小天师 | 0 / 144 | 144 / 144 | 939 | 0 |
| 灵鉴 | 0 / 144 | 144 / 144 | 953 | 0 |

取样点均有可见的眼睛和眉毛。静音只显示原嘴型，有声只显示说话嘴型。另用正常播放时钟验证延迟加载、同一事件去重、同状态新事件重启、连续动作打断、过期语音事件、暂停恢复和历史重入。模拟音频只驱动现有的说话状态，没有合成请求。以上结果仅说明软件渲染器中轨道和帧差可测，不能代替手机真机体验、角色神态是否自然的盲看或人工批准。

## 核对方法

从 `App` 目录执行 `python scripts/check_bubu_expression.py <舞台发布目录> <含pack.json的资源包目录> runtime/bubu-check`。输出目录须为新建的本地运行目录，含两版逐项 JSON 和每套装扮的定机位对照图。工具从包的当前入口追踪模块，忽略同包回退模块。仅补读经批准的舞台索引，余下资源逐项核验包内文件摘要。

* 资源包清单 SHA-256 为 `ba78f4b717f1f3ede1652c13370d3abc8d6cdbc288916be3eaf0d3fdaf995ed5`。它标识资源清单，未验证 APK 的签名身份。
* 舞台 `SHA256SUMS` 与 `ops/candidate-flags/2.0.0-spine.sha256` 一致，值为 `79ce36928492ac4694adb3084f15f318026c015a15b598fce09aeed2db6fc3c6`。换装目录使用 `backend/snow_app/wardrobe_release.py` 已固定的 2026.12.13.3 清单。
* 本轮两份自动结果摘要分别为 `88f64c1a52559a4e134f6eaf80d6e8c409149eb4f75e6d44b873c440cb3e64e4`（旧版）和 `ea94767c97e0b180c3638e5695de449102b089ca2dccf714f2c02b145d43ff2f`（新版）。不同图形驱动的逐像素计数可能略有差异。
* 无需外部素材的回归测试见 `public_frontend_src/tests/spine-bubu-expression.test.mjs` 与 `tests/test_expression_cues.py`。两个舞台变异检查合计捕获 15 个故障，包括漏眉和换装串用。
