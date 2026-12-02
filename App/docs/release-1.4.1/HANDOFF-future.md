# 后续逆向资料交接

交付文件为 `C:/Users/25685/Desktop/Myprojects/Reserve_Snow/prototype/report/后续可用资料-逆向文本.md`，SHA-256 为 `d6573245ef29dd3c7283ef12adc658b53ef4cc153739e4fa6156b4997e00803f`。报告新增在 Reserve_Snow，其余输入均按只读使用。原清单的 16 项全部保留，每项列出来源、样本、重取方式、功能、门槛、优先级和估时。

本机读取 3.6.0.215 的 164 个相关包的成员名，定位 UI、Spine 和剧情蓝图。重新计算 36 个 pak 的 SHA-256，其中包含原来登记的 29 个文本和补丁包。逐一比对原清单的证据文件摘要，并从安装包再次提取 50 条成员引用。报告的 A、B 两组 PowerShell 命令已经在本机执行。

- UI 有同名的 Online 和 BackGround 资源。文中使用原证据对应的 BackGround 成员。三张 UI 样本和一张 Spine 纹理由 PF_DXT5 重新解码，四张图均与现有 PNG 的 RGBA 像素逐字节一致。
- Spine atlas、蓝图启发式 TXT、UE 表 JSON 的示例复取结果分别与原证据的文件哈希相同。表含 857 个具名行。蓝图字符串的顺序不能用来裁决剧情顺序。
- 版本对照表和导出校验表属于本地生成资料，报告为两者标记了文件摘要、可查样本与原资源来源。房间 Lua 文件仅确认模块存在。示例剧情事件的基础层来源标在条目中。

## 本机复跑

在新 worktree 的 `App` 目录运行。脚本与详细回执位于被忽略的 `runtime/release-1.4.1/future`；交付的 Markdown 自含定点提取与转换命令，可独立用已有本机工具复查。

```powershell
$reserve = 'C:/Users/25685/Desktop/Myprojects/Reserve_Snow'
$paks = 'C:/Program Files/Snow/data/game/Game/Content/Paks'
$py = 'C:/Users/25685/Desktop/Myprojects/Project_Snow/App/.venv/Scripts/python.exe'
& $py runtime/release-1.4.1/future/locate_assets.py --reserve $reserve --paks $paks
& $py runtime/release-1.4.1/future/build_guide.py --reserve $reserve --paks $paks
& ./runtime/release-1.4.1/future/verify_guide.ps1
Get-FileHash "$reserve/prototype/report/后续可用资料-逆向文本.md" -Algorithm SHA256
```

`guide_evidence.json` 保存完整成员定位与原包哈希，`reextraction.json` 保存本次 50 项成员取样结果，`pixels.json` 保存 4 张纹理的像素摘要。旧 UModel 在本机有返回成功计数但未生成 PNG 的情况。报告给出了已验证的 Pillow 解码命令，适用于所列内联 DXT5 样本。
