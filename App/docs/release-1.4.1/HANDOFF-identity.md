# 常驻身份卡补充交接

1.4.1 的生成器将原有 wiki HTML 信息框与逐项核过的补充输入合并，卡片 schema 仍为 1。knowledge_version 为 `snow-identity-2026-12-01.1`。与 625df63f 的生成卡按人物比较，22 份卡只有下列 9 个业务字段变化。芙提雅保留 `158cm（自称160cm）`。

|人物|补充项|角色卡本地化键|档案 Id|
|---|---|---|---|
|伊切尔|155cm|girl161|1161|
|妮塔|180cm|girl031、girl032|1031、1032|
|琴诺|165cm|girl071、girl072|1071、1072|
|卜卜|小天师|girl201|1191|
|妮塔|悸响|girl032|1032|
|恩雅|姐姐大人|girl111|1111|
|肴|养生专家|girl101|1101|
|辰星|观测者|girl141|1141|
|里芙|星期三|girl021|1021|

依据为客户端 3.6.0.215。补充输入的每条证据写有 pak、完整包内路径、业务键和物理行。身高取自语言档案的身高字段，档案的 `Extension2` 和 `Condition` 连到角色卡。六个装甲标题逐项用卡道具的四元键 GPDL、本地化所有者、档案和标题键交叉核过。六张卡均有独立四元键，类型为 `girl_card`，展示开启、关闭字段为空、可强化，并配有默认武器、成长和外观配置。这个核对确认是玩家角色卡；当前卡池是否能抽到另需同期运营数据。

早期清单中的 9 项均缺于 1.4.0 生成卡。wiki 页面发现清单本身已有卜卜·小天师、妮塔·悸响的 wikitext，后者也载有妮塔身高。旧生成器只取 HTML。另四个装甲未在该期装甲 Manifest 按同一人物和装甲名命中。wiki 出处、行号、网址见本机回执。

## 复核

在本 worktree 的 `App` 目录，使用已有 Python 环境。

```powershell
$data = 'C:/Users/25685/Desktop/Myprojects/Project_Snow/Data'
$reserve = 'C:/Users/25685/Desktop/Myprojects/Reserve_Snow'
python runtime/release-1.4.1/identity/verify_inputs.py --reserve $reserve --data $data
python pipelines/build_character_identity.py --data-root $data --check
python -m pytest -q tests/test_character_identity_supplement.py tests/test_character_identity.py
```

补充输入为 `config/public_knowledge/character_identity_supplement.v1.json`，SHA-256 为 `41f5546def92897ed5a7ce076d97d57bfb16c55016f1ab311eab0c037b5a1c95`。生成结果 `config/public_knowledge/character_identity.v1.json` 的 SHA-256 为 `d454f1f47a922137d0bb8fc20c3d84eb00e3993b049af62edbc8a9b9f76abdce`。核对原始成员、已审来源输入和配置行的本机回执位于 `runtime/release-1.4.1/identity/private_evidence.json`。普通身份卡构建只需要只读 wiki 快照和版本库内的规范事实补充表。重新生成卡用 `--write`，独立核验用 `--check`。

真实 Data 的构建和独立检查均通过。常规测试隔离 APP_RUNTIME、将 SNOW_DATA_ROOT 指向无源数据目录，14 项通过，63 个子测试通过，1 项依赖真实 Data 的测试跳过。该跳过项核验的生成卡已通过上述独立 `--check`。
