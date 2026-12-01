# 业务接口与发布契约

`POST /answer` 接收对象。`text` 为查询内容，`context` 包含业务参数，`limit` 限制返回条数。
`session` 与正整数 `turn` 必须一起出现。只有运营角色可以显式回放 `at`。时间为 UTC Unix 秒，区间左闭右开。
请求中的角色字段不参与授权。HTTP 角色由凭证分配，CLI 的 `--role` 由已获本地数据库访问权限的操作员传入。

`GET /healthz` 返回健康状态和当前发布游标。`GET /routes` 列出所有路由。
`POST /answer/batch` 接收最多 30 个无会话请求，返回逐条结果与汇总。
`POST /answer/inspect` 返回查询归一、来源、许可过滤、召回和排序的统计，需要运营角色。

## 整场预约

当请求 `context.reservation` 提供半开窗口 `[start, until)`（UTC Unix 秒）时，`POST /answer`
进入整场预约判定，而不是单点查询。系统按发布时间线把窗口在每个生效发布时刻切成若干段，
每段只引用治理该段的那个版本（回执中的 `cursor`/`generation`/`edition_digest` 随段标注），
整场答复不混用发版前后的档案。

- 开场登记对应第一段，其结论在段内锁定、不可改办；第一段找不到可引用条文时整场直接待复核，
  原因码为 `opening-registration-cannot-be-reissued`。
- 其余任一段找不到有权且在有效期内的条文，整场为 `manual-review`，原因码
  `reservation-segment-without-citable-paragraph`，并在 `reservation.uncovered_segments` 列出缺口段。
- 每段的引用 `edition` 必须等于该段版本的 `generation`，跨发布边界的引用直接拒绝。
- 非运营角色只能评估 `until` 不晚于当前时钟的预约；运营角色可显式回放历史或未来视图。
- 整场预约不接受 `session`/`turn`。规程未变时，同一预约重试返回同一 `receipt`，
  账本只保留一条 deliverable；发布或回滚改变时间线后重试会重算并产生新回执。
- 回执的 `reservation` 块给出分段、每段结论、缺口段、开场状态与来源出处（`source_provenance`）。

## 发布与回滚

`POST /publications` 需要 `expected_cursor`、`effective` 和 `patch`。
`records` 用于全量档案，`changes` 接收包含 `action`、`id`、`at` 的记录级事件。`upsert` 另带 `record`。
档案记录需要 `id`、`label`，可带 `begin`、`until`、`updated`、`text`、`tags`、`roles` 与 `meta`。
发布游标单调递增。SQLite 事务并发比较当前游标。冲突返回 409，运营员可查看 `GET /versions` 后重提。
回滚请求提供 `expected_cursor`、`generation`、`effective`。回滚产生新游标，保留中间发布历史。
回执包含游标、来源摘要、原因码、匹配证据和实际业务行动。需要转人工时 `status` 为 `manual-review`。

## 身份与部署

`OPERATOR_KEY` 提供运营密钥。`READER_KEYS` 为 JSON 对象，键是读取密钥，值形如 `{"id":"reader-01","roles":["membership"]}`。
`--sample` 会加载演示角色和固定时钟，供本机操作。服务接收最大 512 KB 的请求体。持久化文件启用 SQLite WAL。
具体的档案字段、查询、变更与业务状态可以查看本工程自带的数据文件。
