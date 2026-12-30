# 北京节序与玩家当地时间

## 日期来源

`config/public_knowledge/calendar.beijing.v1.json` 保存每年公农历日期对照表的网址和原始文件 SHA-256。香港天文台公布的[二十四节气时间](https://www.hko.gov.hk/sc/gts/astronomy/Solar_Term.htm)采用 UTC+8，和北京的日界一致。逐年使用官方英文文本 [2026](https://www.hko.gov.hk/en/gts/time/calendar/text/files/T2026e.txt)、[2027](https://www.hko.gov.hk/en/gts/time/calendar/text/files/T2027e.txt)、[2028](https://www.hko.gov.hk/en/gts/time/calendar/text/files/T2028e.txt)、[2029](https://www.hko.gov.hk/en/gts/time/calendar/text/files/T2029e.txt)、[2030](https://www.hko.gov.hk/en/gts/time/calendar/text/files/T2030e.txt)。

春节取正月初一，除夕取前一日，元宵节取正月十五，端午节取五月初五，七夕取七月初七，中秋节取八月十五，重阳节取九月初九。闰月不触发第二次。清明节跟随清明节气。产品固定将 1 月 1 日称为元旦，将 12 月 25 日称为星祈节。此表不代表放假安排。超出核实范围只保留固定日期和已有生日，询问未知年度的农历或节气日期时标记待核。

| 年份 | 立春 | 除夕 | 春节 | 元宵节 | 清明节 | 端午节 | 七夕 | 中秋节 | 重阳节 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026 | 2 月 4 日 | 2 月 16 日 | 2 月 17 日 | 3 月 3 日 | 4 月 5 日 | 6 月 19 日 | 8 月 19 日 | 9 月 25 日 | 10 月 18 日 |
| 2027 | 2 月 4 日 | 2 月 5 日 | 2 月 6 日 | 2 月 20 日 | 4 月 5 日 | 6 月 9 日 | 8 月 8 日 | 9 月 15 日 | 10 月 8 日 |

将五个原始文本文件放在 App 下的 `runtime/2.1.0/hko` 后运行 `python pipelines/build_beijing_calendar.py --source-dir runtime/2.1.0/hko --check`。加年份时补齐官方年表并显式指定 `--last-year`，用 `--write` 更新派生文件，复核来源摘要、日期和测试。生成器检查整年逐日连续性、星期、节气顺序、农历初一和选定日期。应用运行时只读已提交的派生文件。

## 触发边界

单聊和群聊按玩家所在地回答日期、星期和昼夜。角色生日、节日和节气按北京时间判断，跨日时同时提供北京日期。问候、当天节日话题或首封已授权来信可以引出一个小情节。生日优先于节日，节日优先于节气。普通时点提问无需主动来信授权。群聊仅附发言者自己的日期背景，不带个人短剧情。预约提醒专注原约定。

主动来信沿用当地静默、授权、申请和费用上限。在原有申请锁内查询同一主体、角色和北京日是否已有来信，未知或失败的发送也消耗当天机会。前后台共用此查询，排队跨日时不沿用过期资格。没有新定时器、表或模型调用。用户发起的普通聊天使用随请求提交的同角色最近记录抑制重演，不会为跨设备去重保存额外聊天内容。清空记录或设备不提供历史会失去这部分线索。已有幂等请求重放沿用原快照。

自动核对覆盖跨北京零点、纽约静默边界、生日撞节气、七夕撞立秋、重阳撞寒露、闰五月、未知年份和来信重放。运行 `python -m pytest -q tests/test_beijing_calendar.py tests/test_proactive_message.py tests/test_speech_time.py`。

## 节日与生日创作稿

`pipelines/review/occasion_stories.v1.json` 按人物和主题保存 22 × 11 组原创短剧情与台词。每人各有十个节日和本人的生日。节气单独作为日历信息和自然问候主题。台词不作原作引文或既有经历。创作稿与人工决定保存在同一条目，构建时只读取原稿，不覆盖审核状态。

初始所有条目均为 `draft`，不进入应用。复核时检查角色身份、称呼、语气、节日和关系边界。获真实人工决议后，在该条填写 `review_status` 为 `approved` 或 `rejected`，将公开审核凭据编号放入 `decision.receipt`，将 `backend.snow_app.occasion_stories.review_digest(row)` 的结果放入 `decision.sha256`。该摘要仅防止来源或文字变化后复用旧决定。运行 `python pipelines/build_occasion_stories.py --write` 生成只含已批稿的运行时文件，再以 `--check` 核对。应用按人物 ID、显示名和主题精确匹配。没有已批台词时，原有对话只拿到节日主题，按角色语气自然回应。
