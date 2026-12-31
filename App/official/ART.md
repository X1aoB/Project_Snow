# 小吉终端 2.0.0 官网画面记录

本目录用于专属预览。只把 `site/` 中列入挂载清单的文件交给受限网页服务。下列主视觉与产品界面截图分开管理。

| 成品 | 尺寸 | 来源与用途 |
| --- | --- | --- |
| `media/xiaoji.png` | 192 × 192 | 原样复制仓库 [小吉终端头像](../frontend/shared/brand/xiaoji-icon-192.png)。[来源说明](../frontend/shared/brand/README.md)记录了用户提供的视觉参考、生成及修补过程。 |
| `media/mia.webp` | 620 × 1024 | [米娅微笑静帧](../public_frontend/assets/expressions/mia/gentle_smile.stage.ba1b5f87cb0d2fe7.webp)的逐字节副本。[素材清单](../public_frontend/assets/expressions/mia/manifest.json)记录了项目使用许可的范围和未独立验权的状态。只作静态展示。 |
| `media/summit.webp` | 1672 × 941 | 本次用内置图像生成工具创作的晴日雪山、湖畔科研站和缆车站插画，无人物、文字或商标。原始 PNG 保留在本地创作记录，导出为 WebP，质量 87，未裁切。是官网主视觉，不作为实机画面。 |

两项仓库素材均取自 `d0be15b983b42a941668013e3222357a52b9e050`。小吉终端为同人项目。当前许可范围和本地测试记录不构成对原作权利的独立确认或对外发布许可。

浏览器增强版在静帧上方加载三位角色的原有 Spine 骨骼、表情和动作。舞台就绪后隐藏静帧，失败时恢复。动态层不变形或重绘这张静帧。八项私有资源的来源、原许可和封存摘要见[舞台复建说明](stage/README.md)。

## 文件校验

以下为 SHA-256 摘要。截图另见 `capture/` 的复现记录。

```text
ea68067c7e1e2c0ffb619c168478ba7020830b0a098cb44cb72ce152dcd17262  media/xiaoji.png
ba1b5f87cb0d2fe78645b2b653a5785e780fe9852ac09e3380274af9689c80ce  media/mia.webp
ad54ebd54912dd777cbf613b089792d135af7b6f5a21814fb2da18e25d5e1f8e  media/summit.webp
4aecb5d7e54d523d5ab160a03ddaa034267f43ffdea11960526a8b15f615cf2c  晴日雪山原始插画.png
```
