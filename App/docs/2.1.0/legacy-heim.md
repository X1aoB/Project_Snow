# 海姆圈旧动态的七天收藏期

**先公告，再开放收藏，最后由数据库所有者启动七天倒计时。** 迁移、试运行、入口关闭、后台清理、用户首次阅读和重启均不会启动倒计时。所有账号共用一个起点。本文为将来获准发布时的操作说明，本轮没有接入线上数据库或发布公告。

## 给玩家的公告草稿

> 以前海姆圈没有收藏按钮。升级后，我们会为少女们在旧版发布的动态额外保留 7 天。请到首页「新鲜事」→「海姆圈」→「旧动态」查看，发布已满 30 天的旧动态也在这里。想留下哪条，就点它下方的星标「收藏」。收藏期开始后，页面会显示统一的截止时间。到期时，未收藏的旧动态会连同回复和点赞一起删除，点赞或评论不会延长保留期。
>
> 少女们新发布的动态保留 7 天。收藏后可长期在「我的收藏」中查看，发布满 30 天后会移出普通时间线。原帖发布已满 7 天时，确认取消收藏会立即删除整条动态。自己发的动态和世界圈帖子保留 30 天，可点赞、评论，不能收藏。

## 迁移前

1. 按现有发布流程核对候选版本、公告、备份与恢复演练、密钥环和磁盘余量。先在隔离副本验证账号可解密。只核对计数与时间，不导出正文或账号标识。已被旧清理任务删除的动态无法通过这次迁移恢复。
2. 确认没有运行只支持 `20261228_0027` 到期规则的候选 API、维护进程或海姆后台。这类进程即使入口关闭，仍可能在首次读取或维护时按原七天规则清理。旧版 `0024` 可以在数据库扩展期间运行。按候选完整迁移链直接升级，不能在 `0027` 停留并启动上述候选。迁移头以后续候选验收为准。
3. [迁移 0028](../../migrations/versions/20261229_0028_heim_grace.py) 只新增两张表。它从仍存在的未收藏根帖中排除已知玩家帖，将候选编号写入 `acct_heim_legacy_post`。不复制正文，不改原始发布时间和收藏状态。缺少作者标记的历史帖在账号锁内按密文识别。维护时缺少密钥，暂缓处理未分类帖。存在密钥但解密失败时回滚本次事务，核对密钥后再处理。
4. 新版写入根帖时会在同一事务标明玩家、邀请或自动来源，不加入旧帖保护。迁移后仍由旧版写入的无标记角色帖可在首次读取或维护时补标，仍受同一个截止时间约束。已识别的玩家帖、世界圈帖子始终按原始发布时间保留 30 天。旧角色帖在等待期和七天收藏期内均免于到期清理及自动容量淘汰。主动删除、确认取消已满 7 天的收藏、注销清除仍生效。

## 启动前只读核对

使用已获授权的数据库会话，先核对当前数据库、schema、候选迁移头、应用与数据库时钟。下列查询只读取聚合值和起点。起点表为空时，旧帖处于保护状态。表中有记录时先核对现有期限，不能把重启或回退当成新一期。

```sql
SELECT current_schema(), version_num FROM alembic_version;
SELECT COUNT(*) AS starts, MIN(started_ms) AS started_ms FROM acct_heim_grace;
SELECT COUNT(*) AS marked_roots,
       COUNT(*) FILTER (WHERE f.post_id IS NULL AND m.player IS NULL
                         AND p.post_id IS NULL) AS unclassified,
       COUNT(*) FILTER (WHERE f.post_id IS NULL AND (m.player=0 OR p.post_id IS NOT NULL))
           AS confirmed_unsaved_characters
FROM acct_heim_legacy_post l
LEFT JOIN acct_heim_player_post m USING (account_id,post_id)
LEFT JOIN acct_heim_auto_post p USING (account_id,post_id)
LEFT JOIN acct_heim_favorite f USING (account_id,post_id);
```

未分类候选可能含玩家帖。上述计数也不含尚未补标的旧版并行写入，不能当成最终删除量。

1. 先确认新版公告可见，账号和海姆圈入口均已向目标用户开放。确认所有 API 和后台实例均已支持 `0028`，没有仍在接收公开写入的旧实例。处于灰度、关闭入口、公告未到位或收藏不可用时，保留空起点表。
2. 在获准的验收环境用合成账号检查「旧动态」能显示超过 30 天的旧角色帖。普通时间线看不到这些帖。点击收藏后可在「我的收藏」和另一台设备上找到。取消已满 7 天的收藏时先出现不可撤销提示。确认试运行期间的维护不会删除受保护帖子。玩家帖不可收藏。

## 正式开放后一次性启动

数据库所有者在已确认的应用 schema 中单独执行以下 PostgreSQL 语句并立即提交。若客户端关闭了自动提交，执行后立即 `COMMIT`。API 角色 `project_snow_api` 对 `acct_heim_grace` 只有读取权限，对 `acct_heim_legacy_post` 只有读取和补标插入权限。没有公开激活接口。

```sql
INSERT INTO acct_heim_grace (singleton,started_ms)
VALUES (1, CEIL(EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::BIGINT)
ON CONFLICT (singleton) DO NOTHING
RETURNING started_ms;
```

既有起点不会被重复执行或并发操作覆盖。未返回记录或提交结果不明时，先在新事务中读回。记录同一时刻的 UTC 时间和毫秒值，按时区准确展示截止时间，保留发布验收凭据。

```sql
SELECT started_ms,
       started_ms + 604800000 AS legacy_until_ms,
       to_timestamp(started_ms / 1000.0) AT TIME ZONE 'UTC' AS start_utc,
       to_timestamp((started_ms + 604800000) / 1000.0) AT TIME ZONE 'UTC' AS end_utc
FROM acct_heim_grace WHERE singleton=1;
```

- 正常应有一行。核对受保护账号 `/feed` 的 `legacy_until_ms`，在两台设备和多实例上应一致。旧角色帖的到期时刻取原帖满 7 天和上述截止时刻中较晚者。收藏后无到期时间。详见[海姆圈接口](heim-circle.md)。
- 截止前仍可收藏。到期时读取和互动均复核，后台按批清除未收藏且到期的根帖、评论、点赞、通知和待办。费用回执与去重记录单独保留。收藏过的旧帖继续出现在「我的收藏」。即使没有旧帖，也应在公开开放时记录一次启动，明确结束本轮过渡。
- 启动后，入口开关和应用回退**不会暂停倒计时**。若开放期间入口中断，尽快恢复收藏能力。若不能保证完整七天，应在到期前暂停可能清理旧帖的新版实例和后台，保留备份及原起点，由发布负责人评估补足可用时间及公告方案。不要自动重置或删除起点。回退应用时保留两张扩展表、密钥环和回执，避开只支持 `0027` 的中间候选。已清理的内容不会随回退复活。

## 本地验证依据

- [旧新旧迁移测试](../../tests/test_heim_migration_postgres.py) 从 `8e9ebe8b` 的真实旧应用写入合成密文，验证新旧读取、迁移重放、同一时钟、旧版并行写入、账号清除和原始密文不变。
- [存储测试](../../tests/test_heim_store.py)及[独立 PostgreSQL 测试](../../tests/test_heim_store_postgres.py)验证 120 天待启动保护、无密钥处理、玩家边界、空列表、并发启动、受限 API 角色、收藏与维护互斥、截止前后 1 毫秒及到期级联。
- [接口测试](../../tests/test_heim_routes.py)、[前端契约](../../public_frontend_src/tests/circles.test.mjs)和[本机无头浏览器测试](../../tests/browser/test_circle_features.py)覆盖历史入口、切换列表、恢复页面时取得截止时间、取消确认、重复请求与账单。均为合成数据，不能代替人工验收。
