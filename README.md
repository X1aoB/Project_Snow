<p align="center">
  <img src="docs/xiaoji-banner.svg" width="100%" alt="小吉终端 · Project Snow　欢迎回家，分析员。">
</p>

<h1 align="center">小吉终端 · 2.0.0</h1>

<p align="center">
  <a href="https://snow.xiaob.dev/official/"><strong>官网</strong></a> ·
  <a href="https://snow.xiaob.dev/"><strong>网页版</strong></a> ·
  <a href="https://snow.xiaob.dev/official/#home"><strong>安卓下载</strong></a> ·
  <a href="https://www.bilibili.com/video/BV1zSUxzyEER/"><strong>宣传片</strong></a>
</p>

小吉终端是以《尘白禁区》为背景的非官方同人应用。你可以在通讯器里收到她的来信，循着基地地图去找她，再把没聊完的话题带到面对面。想热闹一点，就叫上几位朋友来场小聚。

**角色 22 · 装束 69 · 地点 18 · 时段 6**

> 角色回复由 AI 生成，可能与原作有出入。聊天使用你自己的模型线路或个人订阅，可能产生费用。打开官网、查看地图和阅读公告无需调用模型。

## 第一次来基地

1. **选一个入口。** 在电脑或手机浏览器打开[网页版](https://snow.xiaob.dev/)，也可以在[官网首页](https://snow.xiaob.dev/official/#home)点「Android App 下载」。已有安卓应用可在「我的 → 手机通知与应用更新」检查更新。
2. **接通线路。** 按页面提示登录，在手机「我的」或电脑「设置」找到「通讯线路」。选择供应商，填入自己的 API Key，再选模型。使用个人 Codex 订阅时，请按[连接指南](App/docs/codex-subscription-connector.md)在自己的电脑上完成配对。
3. **从一封消息开始。** 打开「消息」找到想聊天的角色，或在基地地图上选她去见面。需要重新熟悉界面时，在「隐私与关于」回看小吉教程。
4. **决定怎样留住记录。** 想在手机和电脑上继续同一段对话，可登录同一账号，在「账号与记录」检查记录同步和上次成功时间。换设备或清理浏览器数据前，先确认同步结果或导出备份。

## 2.0.0 正式版

| 去哪里 | 可以做什么 |
| --- | --- |
| **首页与地图** | 点小吉打个招呼，看看今天谁过生日。白天去资料室，傍晚再到休息区，看光线随时间变化。 |
| **通讯器与面对面** | 用文字和贴纸聊天，切到面对面看动态立绘、表情和动作。长台词可以翻页，阅读速度和色调由你调整。 |
| **群聊与小聚** | 邀请几位角色，点名和某个人说话，发起匿名投票，或一起玩真心话、默契问答和故事接龙。 |
| **衣橱与手账** | 换一身装束，回顾一起参加过的活动。遇到想留下的话，可以收藏台词，或在本机生成图片卡。 |
| **角色声音** | 年满 18 周岁的用户可接入自己的阿里云百炼北京地域 Key。抽取音色会向百炼提交一段参考录音，待审核通过后再试听和选择。试听和朗读会消耗百炼额度。文字聊天无需开启语音。 |
| **来信与通知** | 按需开启主动来信。安卓后台来信还需要有效的线路许可和系统设置，可能受省电策略影响。通知权限不会自动授予付费调用许可。 |

### 以后如何更新

网页和安卓应用都按 **主版本.次版本.修订号** 展示版本。新公告会出现在首页，打开后可以在「隐私与关于」回看，旧记录默认收起。网页按提示刷新，安卓可在应用内检查新包。

[查看站内公告](App/public_frontend/announcements.json) · [GitHub 发行记录](https://github.com/X1aoB/Project_Snow/releases) · [隐私与素材说明](https://snow.xiaob.dev/privacy/)

## 角色如何接上前情

小吉终端从剧情、角色资料、邮件和台词中检索相关内容，结合角色之间的关系和你们交流过的经历组织回答。原作资料与个人记忆分开保存。聊天不会改写公共知识，也不会把某个人的私聊当成群聊里的共同经历。

<details>
<summary>查看角色名单、检索和请求恢复方案</summary>

### 角色、证据与共同经历

- **22 名统一注册角色**：里芙、芬妮、凯茜娅、猫汐尔、芙提雅、伊切尔、克罗瑞娜、卜卜、
  奈莉德、妮塔、安卡希雅、恩雅、晴、琴诺、瑟瑞斯、米娅、肴、胧嫣、苔丝、茉莉安、薇蒂雅、辰星。
  名字与全名归一，NPC 和世界观实体不会自动进入角色选择器。
- **证据约束的混合检索**：SQLite FTS5 词法召回、本地中文向量与 RRF 融合，结合经审核的关系图谱。
  人格资料保留来源与层级，未审核关系不会自动成为正式设定。
- **原作设定与用户经历分离**：主线、个人故事、语音、邮件、时装等公开资料构成人格依据；
  本机共同经历与原作事实分开使用，聊天不会改写公共知识。
- **可管理的记忆档案**：查看她记住的话、共同经历与承诺，按类别筛选、确认删除，并在关闭档案前撤销。
  资料不足时保守表达，不借用其他角色的私人关系或口癖。

### 模型连接与请求恢复

- **API Key** 可按接入页提供的选项选择本次使用、限时保存或账号托管。授权、有效期和撤销入口以当前线路的说明为准。
- **个人 Codex 订阅** 通过自己的电脑运行连接器。登录凭据留在本机，对话经过本站转交给连接器，使用个人订阅额度。
- **请求恢复** 结合请求编号、输入快照和终态记录处理断线。付费请求结果不确定时先核对原请求，避免重复生成。

</details>

## 数据与隐私

- 聊天、草稿、收藏和共同经历可以保存在当前浏览器或应用的本机存储里。使用账号同步后，相应记录也会存入云端。导出备份不包含模型凭据。
- 当前输入、有限历史、相关经历和检索资料会经本站发给你选择的服务。账号托管使用加密存储，服务处理请求时需要使用凭据。请勿把密钥、配对码或私人记录发到公开讨论区。
- 主动消息、多人聊天、语音和自动整理前情都可能增加调用量。使用前请查看页面提示，实际费用以服务商的账单为准。
- 访问统计默认关闭，可随时撤销。基础服务质量统计另行处理。具体范围和保留时间见[隐私说明](https://snow.xiaob.dev/privacy/)。
- 角色动态立绘使用 Spine，资源按清单校验并保留静态后备。原始资料、媒体与运行时知识包独立管理，不随此仓库分发。

## 开发者入口

代码仓库、服务接口和存储标识继续使用 Project Snow。公开应用与本地工作台的用途不同，若只想体验角色互动，请直接使用[网页](https://snow.xiaob.dev/)或[安卓版](https://snow.xiaob.dev/official/#home)。

<details>
<summary>架构、技术栈和目录说明</summary>

## 总体架构

```mermaid
flowchart LR
    Data["Data/ 只读 Wiki 语料"] --> Pipelines["采集后处理与审核管线"]
    Pipelines --> Knowledge["版本化知识产物\nFTS5 / 向量 / 人格 / 经审核图谱"]
    Knowledge --> Core["角色约束检索与对话核心"]
    Core --> Public["公开 FastAPI\npublic_main"]
    Core --> Local["内部 FastAPI\nmain"]
    Browser["网页与安卓应用\n通讯器 / 面对面 / 群聊 / 小聚"] <--> Public
    Browser <--> IDB["浏览器 IndexedDB v4\n历史 / 草稿 / 记忆 / 收藏"]
    Public <--> PG["PostgreSQL\n账号与同步 / 请求终态 / 反馈 / 限流"]
    Public --> Provider["用户选择的服务商"]
    Public <--> Connector["个人订阅连接器\n用户本机 Codex"]
    Local <--> Workspace["本地沉浸式客户端\n证据 / 审核 / 反馈工作台"]
    Local <--> Runtime["本地隔离运行时\n会话 / 用户事实 / 反馈"]
    Workspace --> Desktop["Electron Windows 预览壳"]
    Knowledge --> Export["脱敏人格包导出\n供独立外部集成使用"]
```

公开应用与内部工作台使用独立入口。`backend.snow_app.public_main` 只挂载公开服务，不暴露内部
`/api/v1` 工作台；`backend.snow_app.main` 用于本地产品和开发调试。
公开浏览器保留完整历史，每轮仅发送请求所需的有限历史、相关经历与检索上下文。

生成链路按当前角色、媒介和场景约束证据与内容块，进行输出校验、有限重写和确定性兜底。
向量或图谱故障可受控降级；数据库和请求终态处理失败时保守拒绝，避免不明确的重复付费调用。

### 技术栈

| 层级 | 主要技术 |
|---|---|
| 后端与管线 | Python 3.11+、FastAPI、Pydantic、Uvicorn、HTTPX |
| 公开网页 | 原生 HTML/CSS/JavaScript；TypeScript 边界模块，esbuild 构建；Node.js 22+ 开发工具 |
| 本机与知识存储 | IndexedDB v4、SQLite FTS5、JSON/JSONL、DuckDB |
| 公共服务持久化 | PostgreSQL、SQLAlchemy、Alembic 迁移 |
| 语义与图谱 | Sentence Transformers；可选 Qdrant、Neo4j 服务投影 |
| 桌面预览 | Electron、electron-builder，Windows portable 测试壳 |
| 交付与验证 | pytest、Node test、Playwright/Chromium、GitHub Actions、不可变镜像与签名发布产物 |
| 部署与实验环境 | Docker Compose、Caddy、Cloudflare Tunnel；独立 data-lab 实验配置 |

## 项目结构

```text
Project_Snow/
├── .github/workflows/           CI、夜间健康/安全检查、镜像与发布证明
├── App/
│   ├── backend/snow_app/        角色/RAG 核心、公开与内部 API、请求恢复、反馈
│   │   ├── public_main.py       独立公开服务入口
│   │   ├── main.py              本地应用与内部工作台入口
│   │   ├── admin_main.py        私有反馈管理入口
│   │   └── persona_export.py    脱敏人格包导出器
│   ├── public_frontend/         公开客户端、雪境界面、功能模块、公告与隐私页面
│   │   └── downloads/          用户本机运行的个人订阅连接器
│   ├── public_frontend_src/     TypeScript 边界模块及 Node 测试、构建工具
│   ├── frontend/               本地客户端、工作台与共享设计/沉浸式资源
│   ├── compat/                 固定 0.9.6 基线及补丁的兼容前端构建输入
│   ├── client/                 Electron Windows 本地预览壳
│   ├── config/                 公共知识、前端选择、数据/媒体版本及发布契约
│   ├── pipelines/              湖仓、索引、人格、图谱候选与审核管线
│   ├── migrations/             PostgreSQL / Alembic 迁移
│   ├── infra/                  容器、代理、数据库与 embedding 服务配置
│   ├── ops/                    候选验收、蓝绿发布、备份与回滚控制
│   ├── scripts/                本地开发、资源构建与验证脚本
│   ├── data_lab/               Kafka / Spark / Hive / MinIO 实验配置
│   ├── tests/                  Python、Node、浏览器与兼容性回归
│   ├── docs/                   架构、契约、发布记录、验收与功能说明
│   ├── runtime/                本地派生数据与私密状态（Git 忽略）
│   ├── compose.yml             本地 dev / test / data-lab 配置
│   ├── compose.prod.yml        独立公开服务的生产部署配置
│   └── .env.example            无密钥的本地配置模板
├── Data/                       本机 Wiki 原始资料（不随仓库分发）
├── docs/                       跨模块说明，如统计契约
├── AGENTS.md                   工程与交付约束
├── README.md                   GitHub 项目总览
└── LICENSE                     GPL-3.0
```

`public_frontend_src/` 构建出的 `public_frontend/modules/runtime.js` 与源码一同提交；网页仍使用原生 DOM。
生产镜像从已提交内容准备并指纹化前端，不需要 Node 运行时。`compat/` 保留可重建的兼容产物来源，
每个镜像只选择一套前端，选择由 [发布配置](App/config/public_frontend_release.json) 固定。

外部人格集成已拆到独立仓库 [Snow Role Assistant](https://github.com/X1aoB/Snow_Role_Assistant)。
本项目只保留公开人格包导出契约；旧 AgentRuntime 仅作内部工作台的 legacy 调试基线。

</details>

<details>
<summary>本地开发、知识构建和验证命令</summary>

## 本地开发

### 准备环境

- Python **3.11+**，Node.js **22+**；Windows 桌面预览主要在 Windows 10/11 验证。
- 源码不含 Wiki 语料和完整运行时知识包。完整角色检索需要另行准备的本地 `Data/` 或已验证数据包。
- 模型回复需要用户自己的 API Key，或已启用的个人订阅连接。无凭证可检查页面与部分工作台功能。
- Docker Desktop/Compose 为可选项，用于服务化开发与隔离集成测试。

以下命令从仓库根目录进入 `App/`，首次配置时执行：

```powershell
cd App
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install --require-hashes -r requirements-test.txt
npm ci --prefix public_frontend_src
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

只在本机 `.env` 填写模型配置。最小本地聊天配置为：

```dotenv
MVP_CHAT_ENABLED=true
MVP_CHAT_PROVIDER=openai-compatible
MVP_CHAT_BASE_URL=https://your-provider.example/v1
MVP_CHAT_API_KEY=replace-with-your-local-key
MVP_CHAT_MODEL=your-model-name
```

这些变量用于本地应用；公开服务有独立的供应商白名单、密钥边界、数据库与部署配置，
不要直接把开发服务器作为公网服务。详细配置见 [应用开发说明](App/README.md) 与
[公开部署说明](App/docs/public_deployment.md)。

### 构建本地知识与启动

已有 `Data/` 时，在 `App/` 中构建派生资料：

```powershell
python -m pipelines.run_stage --stage b --skip-vector
python -m pipelines.run_stage --stage c
python -m pipelines.build_dialogue_profiles
python -m pipelines.build_mvp_views
# 可选：构建本地语义向量索引
python -m pipelines.build_vector_index
```

管线以只读语料为输入，派生产物写入 `runtime/`；重建须保留审核决定与来源记录。
在已激活虚拟环境的两个终端中分别运行：

```powershell
# 终端一，工作目录 App/
python -m backend.snow_app.main

# 终端二，工作目录 App/
python scripts/dev_server.py
```

打开 [本地入口](http://127.0.0.1:8080/)、[沉浸式客户端](http://127.0.0.1:8080/immersive/)
或 [内部工作台](http://127.0.0.1:8080/workspace/)。本地入口与公开站点是独立产品面，
公开服务的 PostgreSQL、前端产物和部署步骤见部署文档。

本地 API 与 Web 启动后，可在 `App/client/` 执行 `npm ci`、`npm start` 运行 Electron 预览；
`npm run package:win` 生成 portable 程序。桌面壳不打包 Python、语料和模型凭据，仍依赖本地服务。

## 验证与发布

统一验证从 `App/` 执行，使用 pytest 作为 Python 测试入口：

```powershell
.\scripts\validate_all.ps1
# 可选：安装浏览器后运行隔离浏览器回归
python -m playwright install chromium
.\scripts\validate_all.ps1 -Browser
```

默认验证包含可移植 Python 测试、TypeScript 检查、Node 测试及构建一致性；Docker 可用时检查 Compose 配置。
`-Desktop` 增加已安装 Electron 的品牌 smoke，`-RuntimeData` 显式验证已安装的私有运行时知识包。
真实 PostgreSQL 测试要求隔离的 `TEST_POSTGRES_URL`，不得使用生产数据库或真实用户历史。
普通 CI 不进行付费模型调用。修改前端边界模块后，应提交对应构建产物，并保持以下命令无差异：

```powershell
npm run check --prefix public_frontend_src
npm test --prefix public_frontend_src
npm run build --prefix public_frontend_src
git diff --exit-code -- public_frontend/modules
git diff --check
```

GitHub Actions 负责契约、浏览器、真实 PostgreSQL 兼容性、桌面 smoke 及镜像安全等检查，
具体任务依事件与变更范围选择；主线推送仍会运行完整发布验证。
**代码合并、自动构建和自动 QA 不等于人工验收或生产晋级。** 发布须绑定确切提交、镜像、数据/媒体、
前端产物与候选回执，并保留可重建回滚锚点。
历史 **0.9.6 基线 `502ec99412bef843c37e4b31a53df8fa9faeb33c`** 继续保留。

请勿提交凭据、私人资料、数据库、运行日志、测试截图或本地构建产物。人格包仅导出公开资料与经审核的关系，相关说明见[数据契约](App/docs/data_contract.md)。

</details>

## 文档索引

| 文档 | 内容 |
|---|---|
| [应用开发说明](App/README.md) | 本地服务、工作台、模型配置与桌面预览 |
| [架构与故障边界](App/docs/architecture.md) | 检索、媒介、幂等恢复、降级与运行时边界 |
| [数据契约](App/docs/data_contract.md) | 只读数据、派生资料与证据关联 |
| [公开部署](App/docs/public_deployment.md) | PostgreSQL、模型供应商、数据安装、备份和公开服务配置 |
| [候选验收](App/docs/candidate_acceptance.md) | 候选身份、人工回执、晋级与回滚门禁 |
| [版本公告](App/docs/announcements.md) | 版本、更新提示、生日与已读规则 |
| [个人订阅连接教程](App/docs/codex-subscription-connector.md) | 本机连接器、配对、模型选择与故障处理 |
| [公开前端模块](App/public_frontend_src/README.md) / [兼容前端](App/compat/README.md) | 构建、指纹资源、浏览器可靠性与旧→新→旧验证 |
| [角色媒体发布](App/docs/character_runtime_release.md) | 批准清单、分层资源、WebP 交付及回退规则 |
| [关系审核](App/docs/relation_review_guide.md) / [实体审核](App/docs/entity_node_review_guide.md) | 候选证据与公共知识审核 |
| [历史重构记录](App/docs/overhaul_progress.md) | 早期重构与当时的验收证据；当前状态以最新配置和发布记录为准 |

项目从 Wiki 采集、人格优先检索和关系审核，逐步扩展到 22 角色、本地聊天产品、独立公开服务及雪境体验。
后续改进继续围绕资料覆盖、角色自然度、连续性、可恢复性和真实反馈展开。

## 许可证

本仓库源代码与文档采用 [GNU General Public License v3.0](LICENSE)。第三方 Wiki、游戏文本、图片、
音频与字体有各自的权利和许可边界，不能因应用使用 GPL-3.0 就推定可自由再分发；具体来源与处理见
[隐私与素材说明](https://snow.xiaob.dev/privacy/)。本项目与游戏官方无隶属或背书关系。
