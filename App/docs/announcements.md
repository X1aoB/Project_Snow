# 公告与角色生日

首页右侧提示还没看过的最新公告。点开后，「隐私与关于」的「更新了什么」单独展开最新一条。「过往更新」最多显示前 7 条，默认收起。手机可从「我的」进入，电脑可从「设置」进入。当天过生日的角色也出现在首页，按北京时间（UTC+8）算。两者都不弹窗。

## 发布公告

编辑 `App/public_frontend/announcements.json` 的 `updates` 数组，正常提交、通过 CI 并部署即可发布。读取公告不需要接通线路；读不到时聊天照常。

公告填充与检查是每次正式上线前的必做事项，必须在准备具体候选验收回执前完成；代码已部署后再补公告属于遗漏修复，不能作为以后跳过公告的理由。

- 每条公告使用唯一且稳定的 `id`。
- `version` 填本次发布的三段数字版本号。标题以相同版本号和「 · 」开头。正式首发与之前的同版记录使用不同的 `id`。后续修订版本也新增独立公告。不要在公告中展示移动端内部构建序号或提交标识。
- 2.0.0 之前已退役的 1.x 应用公告只在 Git 历史保留。即使读到旧格式的缓存，页面也会排除这些公告。保留已发布的 2.0.0 及以后版本的记录和生日，不用删除记录来调整展示顺序。
- 可选字段 `requires` 指定功能前提。使用 `"voice_draw"` 时，只有服务器提供可用的角色声音列表，首页和更新记录才展示本条。其他公告、已读标记和生日照常保留。
- `published_at` 使用带时区的 ISO 时间，例如 `2026-09-05T13:00:00+08:00`。到达发布时间后才显示，列表按发布时间倒序排列。
- `title`、`summary` 和 `items` 都是纯文本，不支持 HTML。
- 修订已经发布的内容并需要重新提示时，更新 `updated_at`；新公告使用新的 `id`。最新公告在更新页显示，过往公告仍可回看。
- 公告 JSON 禁止缓存，页面每次打开读一次。

已读记录保存在当前浏览器或应用的本地空间，沿用原有存储键。以公告标识和修订时间（没有修订时间时取发布时间）区分新旧。仅在更新页已显示本次公告时写入。在加载过程中离开，不会误标已读。卸载应用、清除本地存储或换设备后可能再次提示。

### 上线前必做检查

1. 补充本次公告，说明实际交付的功能、修复和用户需要知道的限制。保留全部历史公告与生日资料。未实测的性能目标、未开启的功能或未批准的素材不能写成已经完成。
2. 将公告与本次改动一同提交。使用唯一 `id` 和带时区的发布时间；有效修订须保留原 `id` 与 `published_at`，并推进 `updated_at`，使已读用户能再次看到更新提示。只修改时间、空白或排版不能代替补充本次内容。
3. 按当前线上与候选的完整 SHA 运行下方预检。它读取两个已提交的公告文件，未提交的工作区修改不能使检查通过；只有已到发布时间的新增公告，或内容变化且有效推进修订时间的公告可以通过。把报告及其哈希加入候选验收证据。
4. 用没有接通线路的临时浏览器会话打开候选页面，核对首页的提示、「设置 · 隐私与关于」里的本次和过往公告，以及资料卡上的生日。核对候选真实 `/announcements.json` 与提交文件的内容一致，响应保持 `no-store`。这些检查不需要调用模型。
5. 随具体候选回执完成原有人工审核与上线流程。上线后重新读取公网公告，核对本次 `id`、内容与缓存策略；原始验收报告和失败记录都要保留。不要直接覆写已批准版本的只读前端目录。

在仓库根目录执行，将占位符替换为真实完整 SHA：

```powershell
python App/scripts/check_release_announcement.py --base-sha CURRENT_FULL_SHA --candidate-sha CANDIDATE_FULL_SHA --output .tmp/release-announcement-check.json
```

本清单针对正常向前发布。预检不替代内容审核，也不更改已签发回执、公共接口或应急回退行为。

## 生日资料

`birthdays` 包含当前角色注册表中的全部 22 位角色。`character_id` 对应角色注册表，`month` 和 `day` 为真实月日；`source_url` 指向已有许可审查记录中固定版本的 Wiki 资料。数据核对范围包括角色资料页和装甲资料页的「生日」字段，没有从生日邮件的发送日期推测生日。

补充角色时，同步补充生日资料并核对来源，再运行 `pipelines/build_character_identity.py --write` 更新 `config/public_knowledge/character_identity.v1.json`（角色始终知道的自身事实，测试要求它与这里的生日一致）。日期未知时应先确认资料，不能编造日期。每位角色的资料卡写着生日，7 天以内还会写还有几天。

当天过生日的角色在首页有「去说一声生日快乐」：点一下切到这位角色，并在输入框写好祝福。入口只填草稿，不发送、不调用模型；用户已经写了内容时不覆盖。

## 验证

在 `App` 下执行：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_public_announcements.py tests/test_release_announcement.py -q
.venv/Scripts/python.exe -m pytest tests/browser/test_formal_notices.py tests/browser/test_voice_draw.py::test_draw_notice_follows_the_live_catalogue_and_keeps_its_read_receipt tests/browser/test_phone_lifecycle.py::test_phone_reads_the_release_once_and_only_displays_the_semantic_version -q
```

便携测试验证生日全量覆盖、来源许可记录、有效日期和公告结构；本地存在原始资料时还逐项对照生日原文。
