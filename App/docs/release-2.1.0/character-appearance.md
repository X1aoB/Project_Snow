# 角色自述与外观审核

22 人原有的全名、身高、生日、装甲和逐条来源保留在 `config/public_knowledge/character_identity.v1.json`。第一人称的身高句由原字段派生，芙提雅的档案数字和自称都保留。公开单聊、群聊、来信共用同一份角色自述。旧版卡仍可读取。终端的公共接口字段保持不变。

## 观察稿

`pipelines/review/character_appearance.v1.json` 保存 22 份第一人称观察稿。每份含发色和发型、图上姿势、这套衣着以及所属角色、图像相对路径和 SHA-256。依据是 `2026.09.09.character.1` 公开角色包的 U4 中性立绘，逐人对照本地已发布衍生图。图像的公开使用记录和描述的人工审核是两次独立决定。立绘能证明图中可见的细节，不能据此推断天生发色、身体尺寸、长期体型、当前衣着、今日动作或原作设定。

## 离线核对

在 App 目录运行 `python -I -B scripts/review_content_210.py --media "$media" --out runtime/reading-copy.html`。指定原版媒体的版本目录和一个新文件名。脚本逐人校验身份、立绘路径和图像摘要，核对角色与主题组合、历法来源，然后把原有 WebP 文件与草稿嵌入本地页面。文件包含全套立绘和待审文本，请仅在评审组内使用。

页面可逐人核对 22 套外观、242 条节日或生日短剧，查阅各年节日与节气。浏览器按整份内容的版本保存本地笔记。导出和导入只交换意见、备注和对应条目的内容指纹。便携浏览器可能不保留本地存储，请导出备份。内容变动时旧版笔记不能直接导入新版。导出文件不含立绘，不回写素材、角色卡或发布决定。即使所有项目都标为认可，生产构建仍需下面的独立审核回执。

## 发布条件

观察稿默认保留为 `draft`，`decision` 为空。未审、退回的描述不会进入生成卡或模型。复核时展示该角色的原图、三句描述和来源。记录真实决议后，把该条 `review_status` 设为 `approved` 或 `rejected`，`decision.receipt` 指向可公开引用的审核回执，`decision.sha256` 使用 `backend.snow_app.character_appearance.fingerprint(row)`。决定、角色、文本或来源变更都需重新核对。指纹只用于防止旧回执误用，不证明已有人审核。

在 App 目录，令 `$data` 为只读 Data 根目录，`$media` 为只读的版本目录 `2026.09.09.character.1`。核验和构建可用以下命令。

```powershell
python pipelines/build_character_identity.py --data-root $data --review-media-root $media --check
python -m pytest -q tests/test_character_identity.py tests/test_character_identity_supplement.py tests/test_character_appearance.py
```

审核决定有变化时用 `--write` 重新生成卡，再运行 `--check`。构建器不改观察稿和图像。仅有草稿时允许在缺少图像的便携环境核验原有身高等资料，发布任何已批外观句时必须有对应 U4 清单与图片。默认形象仅作立绘描述，具体或不明装扮的单聊不载入该描述。
