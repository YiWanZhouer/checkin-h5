# 架构 — 签到系统

## 总览

单进程、标准库服务：`app.py`（核心功能无第三方依赖；二维码可选 `qrcode`）+ SQLite（WAL）+ 两个单文件前端。同一进程提供：

- 观众端 / 管理端静态页（每次直接读 `static/` 下的文件，`Cache-Control: no-store`）
- 签到 API
- 场记云同步 API（`/api/sl/*`）

```
手机浏览器 ──HTTPS──▶ nginx（HTTPS 反代，/checkin 前缀原样转发）
                         │
                         ▼
            app.py · ThreadingHTTPServer :8099
              ├─ Handler.do_GET / do_POST  路由
              ├─ _auth(t) / sl_auth(k)     鉴权
              ├─ _rate_ok()               每 IP 限流
              ├─ SQLite: data/checkin.db
              └─ JSON: data/scriptlog/state.json（场记）
```

- `--prefix /checkin`：请求路径先剥前缀再路由；`/checkin` → 301 `/checkin/`。本机调试可 `--prefix ""`。
- `Server(ThreadingHTTPServer)`：`daemon_threads=True`、`allow_reuse_address=True`、`request_queue_size=256`。

## 数据

`data/checkin.db`（SQLite，WAL，`synchronous=NORMAL`，`busy_timeout=5000`；`connect()` 每个请求开新连接，`timeout=10`）

### people — 名单

| 列 | 说明 |
|---|---|
| `id` | INTEGER PK AUTOINCREMENT |
| `name` | 姓名 |
| `phone` | 手机号（文本） |
| `grp` | 分类 / 组别（可空） |
| `no` | 序号 |
| `checked_at` | 签到时间戳（REAL；**0 = 未签到**） |
| `method` | `self` 观众自己签 / `staff` 后台补签 |
| `note` | 备注 |
| `idno` | 身份证号（旧库可能没有；`init_db` 会 ALTER 补列） |

### events — 操作流水

`id, ts, kind, detail`。`log_event()` 写 events 表，同时**追加** `data/checkin.log`。注意 `LOG_FILE` 是写死的仓库 data 路径，与 `--db` 无关。

### trash — 回收站

`id, ts, kind, label, n, checked_n, payload(JSON 整行数组), restored_at`。删人 / 清空前 `record_trash()` 记录整行，`/api/admin/undo` 用 `trash_restore()` 还原（批次可指定，默认最近一批）。

索引：`idx_people_phone`、`idx_people_name`。`init_db()` 建表并补列（`idno`、`note`）。

## 搜索匹配（`parse_query`）

| 输入 | 解释 |
|---|---|
| 11 位数字 | 手机号**精确**匹配 |
| 4 位数字 | 手机号**后 4 位** |
| 5–10 位数字 | 手机号片段 |
| 姓名 + 4 位数字 | 姓名 + 手机尾号 |
| 其他 | 姓名精确；找不到再姓名模糊（≥2 字） |

`search_people()` 最多返回 `MAX_CANDIDATES = 6` 个候选；`person_public()` 在非 full 模式打码（`张*`、`138****0001`）。

**管理端**的 `admin_list(q, status, grp)` 是另一套匹配：

- `grp` 等值过滤；`status=in` → `checked_at>0`，`out` → `checked_at=0`
- `q`：`re.search(r"(\d{4,})$", qn)` 拆出尾号 → `phone LIKE '%<digits>%'`；剩余部分 → `name LIKE %base% OR grp LIKE %base%`；没有数字时 `name LIKE %qn%`
- `ORDER BY checked_at DESC, id … LIMIT 600`

> 因为 `phone LIKE '%…%'` 用不上索引，管理端搜索是**全表扫描**。百人级规模无感；上千人后建议加 FTS / 尾号列索引。

## 批量粘贴解析（`parse_people_text`）

- 自由文本 → 行 → 格：`split_cells` 按 Tab / 逗号类 / 空白切，`_expand_cell` 拆开连写的姓名与号码（手机号后紧跟 `@` 的 `13912345678@qq.com` 不拆，按邮箱算）。`_drop_field_labels()` 去掉 `FIELD_LABELS` 里的字段名（含「手机号」「邮箱」「邮箱地址」「电子邮箱」「电子邮件」等）；格尾粘着的邮箱标签（如「节目组同事 邮箱」）也剥掉，其它词（如备注「家长 电话」）不动。
- `_cell_kind(cell)`：11 位手机号 → `phone`；18 位身份证 → `idno`；像邮箱的（`_is_emailish`：去掉首尾标点/括号后匹配 `EMAIL_RE`，或带 `@` 的零散写法）→ `email`；其余 → `text`。全角数字先 NFKC 归一（`norm_text`）。
- `_segment_line()` 按手机号（没有就身份证）锚点切一行多人：锚点前的 `text` 是姓名；锚点后第一个 `text` 是分类、第二个是备注；`email` 只进备注（没有备注时），**不会当分类**；`text` 格带 `@` 时也按邮箱进备注。手机号/身份证存入前 `norm_text`（全角→半角）。
- 没有可切锚点时：`text[0]` 姓名、`text[1]` 分类、`text[2]`（或邮箱）备注。
- 表头：`_map_header` 用 `HEADER_ALIASES`；表头只有「邮箱」没有「备注」时，邮箱列（含「邮箱地址」「电子邮件」等写法）映射到 `note`。
- 分类继承：整行只有一个分类词（`_group_of` / `_match_known`）时套给全行；单独一行的分类标题给后面的人继承。见 [ADR 0004](adr/0004-bulk-paste-email-not-group.md)。

## HTTP 接口

鉴权：管理接口 `?t=<admin token>` 或 `X-Token` 头（`data/admin_token.txt`）；场记用 `?k=`（`data/sl_token.txt`）。`do_POST` 先读完 body 再鉴权（不把未读 body 留在 keep-alive 连接里）。
限流：`_rate_ok()` 每 IP 60 秒窗口（IP 取 `X-Forwarded-For` 第一段），默认 600；部署时可用 `--rate-limit` 调整；`0` = 关闭；超限 429。

### GET

`/` `/index.html` `/admin` `/healthz` `/favicon.ico` `/img/<name>` `/api/stats?t=` `/api/admin/list?t=&q=&status=&grp=` `/api/admin/trash?t=` `/api/export?t=&grp=&status=` `/api/sl/pull?k=`

### POST（JSON；import 是 multipart）

`/api/search` · `/api/person` · `/api/checkin` · `/api/admin/checkin` · `/api/admin/uncheck` · `/api/admin/import` · `/api/admin/update` · `/api/admin/parse` · `/api/admin/bulk_add` · `/api/admin/add` · `/api/admin/delete` · `/api/admin/clear`（`all:true` 或 `grp`；清「未分类」兼容 `''` 与 `'未分类'`） · `/api/admin/undo` · `/api/sl/sync`（body ≤4MB）

`stats()` 返回：`total`、`checked`、`server_time`、`groups[{grp,total,checked}]`、`recent[{name,grp,ts,method}]`。
`do_checkin(conn, pid, method)` 返回 `ok` / `already` / `missing`：在 `_write_lock` + `BEGIN IMMEDIATE` 里检查 `checked_at` 后再写，防并发重复签到。

## 并发与一致性

- 单进程 `ThreadingHTTPServer`（每条请求一个线程）
- 写路径（签到、导入、删除、清空…）用全局 `threading.Lock`（`_write_lock`）+ `BEGIN IMMEDIATE`；读走 WAL 快照
- `record_trash` 在调用方事务里写入，撤回靠 `trash_restore`
- 事务用 `with conn:` / 显式 `BEGIN IMMEDIATE` + `commit` / `rollback`

## 前端：管理端 `static/admin.html`

单文件、无框架。关键状态：`activeQ / activeSt / activeGrp`（当前生效的查询）、`sigList`（上次渲染的数据指纹）、`sigGroups / sigRecent / sigGrplist`（统计区 / 最近签到 / 分类候选的渲染指纹）、`listGen / listSeq / lastListSeq`（请求世代 / 序号守卫）、`statsSeq / lastStatsSeq`。

- 每 1 秒 `refresh(false)` → `loadStats()` + `loadList(false)`；`loadList` 在数据指纹没变时不重绘
- 搜索框回车 / 「查询」按钮 / 筛选项变化 → `doSearch()`：把输入写进 `activeQ` 等，`listGen++`，立即发一次列表请求
- **竞态修复（2026-12-18）**：`doSearch` 递增 `listGen`；`loadList` 发请求时记下 `gen = listGen` 和 `seq = ++listSeq`，响应回来若 `gen !== listGen` 或 `seq < lastListSeq` 就直接丢弃。这样旧查询的晚到响应不会盖掉新结果（之前会出现历史结果反复闪烁）。`loadStats` 用同样的 `statsSeq` 守卫。见 [ADR 0002](adr/0002-admin-search-race.md)
- 写操作成功（补签 / 改回 / 删除 / 撤回 / 导入…）后调用 `doSearch()` 或 `refresh(true)` 立即重画
- `renderResults` 整块替换列表区 innerHTML；`renderStats` 的内容（`#groups` / `#recent`）用指纹比较，数据没变就不重画
- 分类进度 `#groups` 是一排三列的网格（`repeat(3, minmax(0, 1fr))`）：每项分类名 + 签到人数在上，进度条在文字下方；窄屏缩小字号 / 间距，但仍保持三列。整块仍由 `sigGroups` 指纹控制是否重绘
- **分类筛选下拉（2026-12-19 修）**：`#grp` 的 `<option>` 只在分类集合变化时重建（`data-sig`）；名字没变时只原地更新每项计数文字；`#grp` 聚焦时（下拉展开）不动 DOM，失焦后下一轮再补。`#grplist`（datalist）同样只在分类集合变化时重建。原因：每秒重建 option 会让手机原生下拉（iOS 滚轮 / 安卓列表）跳回顶部、选不中。见 [ADR 0003](adr/0003-admin-grp-options-no-rebuild.md)
- **批量粘贴分类（2026-12-20 修）**：`bulkGrpByUser` 记住用户是否手填过 `#bulkgrp`；手填后 `prefillBulkGrp()` 不回填、不覆盖。没手填时仍按识别出的统一分类回填，没有统一分类则清掉上次自动回填值。提交用 `bulkGrp || r.grp`。见 [ADR 0004](adr/0004-bulk-paste-email-not-group.md)

## 前端：观众端 `static/index.html`

输入手机号 / 姓名 → `/api/search` → 单人直接确认 / 多人候选 → `/api/checkin` → 成功页。没有轮询。

## 场记云同步（`/api/sl/*`）

- 存储：`data/scriptlog/state.json`，结构 `{rev, updatedAt, projects:{id: {...}}, deleted:{id: ts}}`
- `sl_write(doc)` 原子替换（`.tmp` → `os.replace`），并按天写一次 `state-YYYYMMDD.json` 备份
- `sl_merge(doc, projects, deleted)`：按项目 `updatedAt` **大者赢**；删除用墓碑 `deleted[id]=at`，之后 `updatedAt <= at` 的项目不再复活；墓碑超过 `SL_MAX_AGE_MS`（120 天）或超过 500 条时清理
- `sl_payload(doc)` 给前端：`projects`（剔除墓碑）、`deleted`、`rev`、`updatedAt`、`serverTime`
- 配套的场记 PWA（不在本仓库）本地使用 IndexedDB，联网时 pull / push 合并

## 已知坑 / 待办

- （已修，2026-12-19）`renderStats` 曾每秒整块重绘并重建 `#grp` 下拉 → 现用 `sigGroups / sigRecent / sigGrplist` 指纹 + `#grp` 的 `data-sig`，勿改回无条件 `innerHTML` 重建
- `admin_list` 手机号 `LIKE '%…%'` 不走索引（当前规模可接受）
- `import_roster.py` 已过期（schema 变了、还要求身份证号）
- `smoke_test.py` 依赖「正好 20 人、0 已签」的干净库（`scripts/check.sh` 已处理）
