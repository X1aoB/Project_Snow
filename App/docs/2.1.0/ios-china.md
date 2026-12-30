# 小吉终端 2.1.0 · 中国大陆 App Store 首发核验

> 2026-12-29 已暂停 App Store 首发和提交流程。以下是历史核验材料。当前目标为 [Safari 和主屏幕 PWA](ios-pwa-handoff.md)，不执行商店或生产操作。

核对日期 2026-12-26，基准 `fc74895023d46093d51fa695264dbb482815ef33`。[已确认计划](https://chatgpt.com/space/page_8b6816a5ff4881919c49a19cfb003079)要求 iOS 完整覆盖 Android 的功能。iOS 单独验收，审核延迟时网页、Android、Windows 和 macOS 可在各自获批后先发。生产基准保持 2.0.0，发布锁有效。本文记录准备工作，没有操作开发者账号、签名、上传、送审或放行。

## 目前能核实什么

- **已核实** 用于可复现的仓库事实、可见的设备工具或一手条文。**待材料** 表示当前工作区未给出具有相应范围的证明。**待确认** 表示需向平台、权利人或属地主管部门确认适用性。后两类均未通过。凭证、合同原件、用户信息和审核账号仅存入受控渠道，回执只记脱敏证据编号、审核人、日期、范围和到期时间。
- **已核实** 2.0.0 基准核对时使用 Windows，`Get-Command xcodebuild,swiftc` 无结果，Node 24 和 uv 管理的 Python 可用。当时的基准树没有可直接构建的 iOS 工程。没有接触账号、签名或实机，无法由此确定团队是否另有 Mac、iPhone、会籍或授权。**待材料** W08 与 W10 在获准的 Mac 上留存 `sw_vers`、`xcodebuild -version`、`xcodebuild -showsdks`、模拟器可用型号和至少两种屏幕的 iPhone 系统版本，设备编号脱敏。记录 WebGL、内存回收、钥匙串、通行密钥、音频路由和 APNs 实测，再定最低设备。
- **已核实** 主产品是 [首页](../../public_frontend/index.html) 的 `https://snow.xiaob.dev/`，官网为 `/official/`，隐私页为 `/privacy/`。见 [Caddyfile](../../infra/Caddyfile) 和 `ac15c4f7:App/mobile/android/app/src/release/java/com/projectsnow/mobile/InstalledApp.kt`。公共侧 [中间件](../../backend/snow_app/public_main.py)拒绝内部 `/api/`，账号使用 [公共 v2 会话](../../backend/snow_app/accounts/routes.py)。不连接生产环境做本次验收。
- **2026-12-26 增量核对**　以上基准描述保留历史含义。`906ecc12` 已有 [Xcode 工程](../../ios/ProjectSnow.xcodeproj/project.pbxproj)。[构建设置](../../ios/Config/Base.xcconfig)面向 iPhone、最低 iOS 16.0、版本 2.1.0、默认构建号 1，商店数字编号留空。[签名能力模板](../../ios/Config/ProjectSnow.entitlements)含推送和网站凭证关联。尚无本次归档签名、真实商店编号、网站关联结果、真机与人工放行证据。Linux 编译的策略和合成协议测试仅见[验收表](ios-acceptance.md)。
- **版本范围**　[候选参数](../../ops/candidate-flags/2.1.0.env)关闭世界圈和账号后台来信，后者也约束 [iOS 本机来信](../../backend/snow_app/accounts/device_letters.py)。[独立调度和推送模板](../../ops/letter_worker/candidate.toml)均停用。Android 新本机许可已在本地候选 `dd4ffc10`、`3864d583` 实现，三项服务开关独立于账号后台来信，须另验。聊天发图、验证与海姆圈另有开关。逐个核对拟发包、网页、服务端和地区的实际可用路径。隔离环境开启过的项目不能据此申报已向国区用户提供，也不能在审核后未经复核额外开放。

## 国区申报的具体材料

以下官方页面核对于 2026-12-26。由发行主体按实际功能判断适用性并留存依据，待确认项须向平台或主管部门核实。材料中与核验无关的机密信息应脱敏。

| 平台条件 | 提交前查验的材料 | 本项目待补证据 |
| --- | --- | --- |
| [Apple 国区供应信息](https://developer.apple.com/cn/help/app-store-connect/reference/app-information/app-and-compliance-information)和[工信部 App 备案通知](https://www.miit.gov.cn/zwgk/zcwj/wjfb/tz/art/2023/art_920db564162e4312916a01bed6540ad8.html) | 按适用范围核 App 备案编号、主办者、简中元数据与登记一致性，留存应用内公示位置和平台校验结果。若属游戏 App，按 Apple 清单提供游戏 ISBN 核发单或批复、最新营业执照副本，可补运营授权协议 | 核定角色互动及小游戏的实际分类，确认发行主体、主办者和运营授权关系。网站备案和可用域名不能代替上述凭据 |
| [Apple 国区 AI 生成或合成内容声明](https://developer.apple.com/help/app-store-connect/manage-compliance-information/view-china-mainland-compliance-information/) | 国区供应的 App 须按实际情况回答。提供相关服务时填写获批模型或算法的登记名称和备案号。依赖第三方技术时，使用协议或授权文件须同时指明登记名称、备案号、明确获授权的开发者或主体、与网信部门批准记录一致的技术权利方 | 逐项对应聊天、识图后生成文字、角色邀请、账号及本机来信、音色和合成语音。自备 Key、可填写的中转地址或模型列表都不能证明实际技术方已授权。无法识别下游或证明覆盖范围时保留缺口 |
| [Apple 国区安全评估声明](https://developer.apple.com/help/app-store-connect/manage-compliance-information/view-china-mainland-compliance-information/) | 与 AI 服务声明分别作答。若功能属于须评估的范围，提供国家互联网安全管理服务平台审核通过的截图，须含应用名称、服务提供者和通过状态。报告副本须含应用名称、服务提供者和单位公章 | 核查生成内容的分享、导出和公开再发布路径，分别记录世界圈与海姆圈可见范围。账号内容由服务端加解密，不能由“加密保存”推定存在端到端加密即时通信。此项与拟人化互动评估、个人信息保护影响评估分开记录 |

[Apple 的核验状态](https://developer.apple.com/help/app-store-connect/manage-compliance-information/view-china-mainland-compliance-information/)须逐项留证。缺材料、待核验或核验失败均不能按国区已具备供应资格登记。若版本已通过审核但声明未获核验，须按 Apple 说明更正保存，随下一个应用版本提审复核。状态为 `Active` 表明该项材料获接受，应用审核、手动发布和商店实际可下载仍须另验。既有国区 App 的过渡期限不适合作为本项目首发的延期依据。

## 审核说明应能复现的行为

- **官方条件**　[审核指南 2.1、2.5、3.1、4.2、4.7](https://developer.apple.com/app-store/review/guidelines/)涉及审核访问、动态代码、后台能力、数字功能收费、原生体验和非内置软件。对使用在线页面、聊天机器人及小游戏的范围向 Apple 核实 4.7 适用性。若适用，逐项核 4.7.1–4.7.5，包括内容治理、付款、桥接原生能力前取得 Apple 许可、逐次数据或权限共享同意、含通用链接的软件和元数据索引、年龄识别与限制。工程中的 `webcredentials` 用于网站凭证，不能用来证明通用链接已可用。
- **项目要求**　按[实际桥接命令](../../ios/Resources/WebBridge.js)演示本机钥匙串、通知、音频中断、系统选图、分享导出与更新。标明哪些内容在包内、哪些页面或资源联网加载，记录送审时的页面和接口版本。按[设备验收](ios-acceptance.md)分别说明用户自备线路、账号托管、后台生成、识图验证、语音和订阅配对。列出付款对象、应用内解锁条件、试用与外部引导，逐项确认内购适用性。厂商按量收费和用户确认费用本身不能证明符合付款规则。
- **项目要求**　若展示世界圈，按[审核指南 1.2](https://developer.apple.com/app-store/review/guidelines/)演示发布前过滤、举报与及时处理、屏蔽和公开联系入口。核对[年龄分级问卷](https://developer.apple.com/help/app-store-connect/reference/app-information/age-ratings-values-and-definitions/)中的用户生成内容、通信及相关控制。按[世界圈实现](world-circle.md)，登录玩家能看到其他玩家发布的文字，已有规则拦截和案件接口，仍缺实际值班、联系渠道可达性及处置效果的证明。
- **建议附页**　为审核员列出能复现所有对外功能的账号与步骤，包含首次同意、拒绝、撤销、查账及应用内删号。核实审核期间登录验证和受控线路可一直使用，无需审核员自行购买额度或提供私人 Key。若因法律或安全义务无法提供演示账号，按[审核指南 2.1](https://developer.apple.com/app-store/review/guidelines/)事先获准后再用完整演示模式。审核凭据只放专用字段。

## 材料台账

| 内容与结论 | 已有证据 | 缺口、负责人及核实渠道 |
| --- | --- | --- |
| 主体、发行及商标 · 待材料 | [项目说明](../../../README.md)披露非官方同人属性。[品牌来源](../../frontend/shared/brand/README.md)记录图标以游戏截图为参考 | 站主核对会籍主体、主办者、商标、名称、图标、角色形象和游戏相关权利。向权利方取得含地区、平台、期限、改编、随包及商店截图用途的许可。核对 [审核指南 5.2](https://developer.apple.com/app-store/review/guidelines/) |
| 美术与资料 · 待材料 | [剧情资料核对](../../config/public_knowledge/data_license_review.json)和[表情包核对](../../config/public_media/sticker_license_review.json)记载 CC BY-NC-SA 4.0 来源。[隐私页素材段](../../public_frontend/privacy/index.html)明列胧嫣头像、米娅表情的权利核验缺口 | 站主与素材负责人逐项核 22 位角色清单、服饰、背景、Spine 骨骼贴图、衍生美术和截图，核对授权链、署名、修改记录、相同方式共享及商业限制。人工选图与仓库中的来源证明单独登记 |
| 软件与声音 · 待材料 | [GPL-3.0](../../../LICENSE)、[字体 OFL](../../public_frontend/assets/fonts/lxgw-wenkai-screen/OFL.txt)、隐私页列出的 Spine WebGL 3.8.95 与百炼上传流程 | W10 按实际二进制、Web 依赖和资源包核许可、字体声明、Spine Runtime 授权、源代码义务与商店条款兼容性。站主分别核参考录音来源、表演及音色授权、上传第三方、合成、缓存、传播和撤回。向权利方及服务商取证 |
| 主办者与 App 备案 · 待材料 | [工信部通知第 1、5、8 项](https://www.miit.gov.cn/zwgk/zcwj/wjfb/tz/art/2023/art_920db564162e4312916a01bed6540ad8.html)及 [Apple 国区信息](https://developer.apple.com/cn/help/app-store-connect/reference/app-information/app-and-compliance-information) | 站主向接入方和属地通信管理局核 App 记录、域名、主办者及适用前置审批。逐字核简体中文名称、主体和备案号，在应用显著处展示并链接备案查询，记录 Apple 校验结果。已有网站备案不能单独证明 App 项 |
| 分类、年龄与费用 · 待确认 | 聊天、角色扮演、面对面、小聚、小游戏、动态、语音及可能收费的抽取均需如实描述 | 站主与 W08 向 Apple 及主管部门确认主次分类、分级问卷及适用许可。游戏分类核网络游戏出版物号及配套文件。按[审核指南 2.1、3.1、4.2](https://developer.apple.com/app-store/review/guidelines/)逐笔说明自备 Key、付费服务由谁提供、扣费与解锁、订阅、随机物品概率及内购适用性，核实页面实际体验和原生价值 |
| 模型、算法及中转 · 待材料及确认 | [服务层](../../backend/snow_app/public_providers.py)、[账号线路](../../backend/snow_app/accounts/routes.py)、[隐私说明](../../public_frontend/privacy/index.html)可核调用方式，尚无覆盖全部线路的批准文件 | W02、W08 按下表取得模型或算法备案、第三方授权或使用协议。按 [Apple 国区申报](https://developer.apple.com/help/app-store-connect/manage-compliance-information/view-china-mainland-compliance-information)逐项申报聊天、识图与语音。依[网信办公告](https://www.cac.gov.cn/2026-09/14/c_1791136833136332.htm)向属地网信办核直接调用已备案模型的登记及模型名称、备案号或上线编号公示 |
| 拟人化互动 · 待确认 | 持续对话、语音、主动联系、角色动态均需评估。[暂行办法第 2、13–19、22、26 条](https://www.cac.gov.cn/2026-04/10/c_1777558395078289.htm) | 站主和 W10 核适用范围及上线、增设功能的安全评估，向所在地省级网信部门核报告、算法备案及变更。若适用，测试 AI 身份、风险干预、便捷退出、数据复制删除、每连续超过两小时提醒、未成年人识别和申诉、限制虚拟亲密关系、未满十四岁监护同意。使用时长提醒与来信付费许可独立 |
| 生成内容与传播 · 待确认 | [标识办法第 4–6 条](https://www.cac.gov.cn/2025-03/14/c_1743654684782215.htm)及 [Apple 安全评估材料](https://developer.apple.com/help/app-store-connect/manage-compliance-information/view-china-mainland-compliance-information) | W08、W11 分画聊天/语音、账号内海姆圈、真人世界圈、导出分享路径。核界面、下载、导出、传播的显式提示和文件元数据标识。向平台确认传播 AI 内容及其他受监管功能，适用时提供评估完成证明和国家互联网安全管理服务平台报告副本。与前一项分别留证 |
| 真人互动及两圈隔离 · 待确认 | [账号信息规定第 9 条](https://www.cac.gov.cn/2022-06/26/c_1657868775042841.htm)、[跟帖评论规定第 2、4 条](https://www.cac.gov.cn/2022-11/16/c_1670253725725039.htm)、[审核指南 1.2](https://developer.apple.com/app-store/review/guidelines/) | 站主、W11 在任一平台开放前核发帖、回复和点赞对应的后台身份认证、信息保护、过滤、举报处理、屏蔽、联系方式与响应记录。仅公开玩家选定身份，角色不可访问世界圈，其他玩家不可访问海姆圈。双账号及第三人旁观测试见[验收表](ios-acceptance.md) |

### 线路取证单

每一个实际组合单独填行，记录功能、运营方、上游模型和版本、处理地域、数据种类、保存期与删除、费用、备案/登记、公示位置、协议范围、明确同意界面版本、核实渠道、失效日期和脱敏证据号。当前只核到以下产品路径。商业材料、许可和实测仍待补齐。

| 路径 | 向谁核实及验收重点 |
| --- | --- |
| 内置服务商 + 玩家 Key | W02 按候选目录逐服务商、逐多模态模型核真正接收者。文本、图片、上下文、密钥和模型选择分别说明 |
| 自定义兼容地址 + 玩家 Key | W02 核运营方、实际转发方和上游，列出无法从地址、模型列表确认的情况，向 Apple 和主管部门询证。更换收件方重新确认 |
| 本机限时保存、临时配对 | W08 核本机凭证、用途说明、到期与断开。临时配对不能自动跨设备恢复，审核路径无需连接站主电脑 |
| iOS 本机来信与 Android 本机计划 | 分开列出历史范围、登录与线路期限、离线停用和联网撤销、费用不明时的核对结果。iOS 本机使用系统允许的后台刷新，生成时不附聊天历史。Android 本机计划可附最近至多六条已完成消息，生成结果写入本机聊天。按锁定版本真机复验 |
| 账号托管 + 已授权跨端复用 | W02 核授权范围、密钥托管、设备可见信息、撤回与失效。来信需另获有效授权，换机不会产生新许可 |
| 语音、参考录音与识图 | W02 按实际供应商分别记录审核、合成、试听、识图及缓存路径。核收费、撤回、音色删除、审核失败与结果不确定时的对账 |

保留玩家 Key、兼容中转、模型选择、本机保存和已授权托管复用。材料不齐就记录缺口并暂缓 iOS，遇到异议按具体问题补证、整改或复审。提审和公开行为一致。

**个人信息与出境核对**　依据[审核指南 5.1.2](https://developer.apple.com/app-store/review/guidelines/)核实向第三方 AI 分享个人数据之前已清楚告知去向并取得明确许可。逐线路核对接收者、实际处理地域及再转发。若涉及境外提供个人信息，按[个人信息保护法第 38、39、55 条](https://www.cac.gov.cn/2021-08/20/c_1631050028355286.htm)和[促进和规范数据跨境流动规定](https://www.cac.gov.cn/2024-03/22/c_1712776611775634.htm)另核适用条件、告知、单独同意和事前影响评估。只选择中国大陆商店不能证明数据只在境内处理。核验字段见[隐私披露核对稿](privacy-changes.md)。

## 获授权后的上架步骤

1. **账号和设备**　站主核 Apple Developer Program 主体、协议、角色和推送能力，W10 核 Mac、iPhone、显式 App ID、Bundle ID 与签名描述文件。按[应用记录向导](https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app/)建立简中记录，填可用的唯一标识与 SKU。Bundle ID 在上传前锁定。对外版本为 2.1.0，每次上传使用新构建号。私钥、描述文件、证书、APNs 密钥均不入库。
2. **范围与材料**　[供应范围](https://developer.apple.com/help/app-store-connect/manage-your-apps-availability/manage-availability-for-your-app-on-the-app-store/)选择指定地区，仅中国大陆，关闭未来区域自动加入。留脱敏回执。按上表核备案、行业许可、AI/安全评估、隐私标签、出口合规、年龄分级、图标、截图、简中说明、支持网址和隐私网址。商店范围设置仅作用于 iOS。
3. **构建**　按当日 [Apple 要求](https://developer.apple.com/app-store/submitting/)核 SDK，优先预检 Xcode 27。Apple 页面列出的 iOS 27 SDK 及最低目标 iOS 15 规则从 2027 年 4 月起适用。先在模拟器跑无签名测试，再在受控 Mac 上按配置归档，复核 Bundle、entitlements、签名、隐私报告、资源清单摘要和二进制摘要。开发 APNs 与 TestFlight/正式环境分开。
4. **验证**　获准后[上传测试构建](https://developer.apple.com/help/app-store-connect/manage-builds/upload-builds/)，用 [TestFlight](https://developer.apple.com/help/app-store-connect/test-a-beta-version/testflight-overview/) 从内部测试开始，按需处理外部 Beta 审核。用连续两个构建跑[真机清单](ios-acceptance.md)，记录问题、修复 SHA 与复测证据。TestFlight 仅供测试。
5. **提审**　冻结共享 UI、资源、接口版本及 Android 功能并集。准备两套隔离的审核账号与合成内容，在受控审核字段提供访问方式、路径、费用、撤回、隐私与权限说明。再次核仅中国大陆。选定已验收的准确构建，按[提交流程](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-app/)送审，选择[手动发布](https://developer.apple.com/help/app-store-connect/manage-your-apps-availability/select-an-app-store-version-release-option/)。记录送审、补件、通过状态，任何影响审核的变更重新验收。
6. **人工放行**　先核发布锁、授权、CI、候选回执、公告预检、资源和回滚锚点等仓库门槛。审核延期时保留兼容 2.0.0 的服务，四端回执独立。期间接口或资产变更须用送审包在隔离环境复测，必要时换包重审。iOS 放行前再与先发 Android 比较全功能、同步和去重，复查地区。获准后人工放行，单独核国区可见、可下载、全新安装、首聊、通知和崩溃情况，再更新下载链接与公告。
7. **恢复**　暂停扩量，保留旧协议、已批准资源和服务回滚点，按故障范围关闭相关能力并准备修复构建。服务回滚无法降级已安装 App。分别记录受影响版本、资金对账、修复核验及公告处理。
