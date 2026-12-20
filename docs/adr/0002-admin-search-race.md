# ADR 0002 — 管理端搜索 / 轮询的请求序号守卫（listGen / listSeq / statsSeq）

- 状态：已采纳（2026-12-18 上线）
- 日期：2026-12-18
- 关联：用户反馈「在查人 / 补签的地方通过手机号搜索，1 反应慢，2 会出现历史结果的反复闪烁」

## 背景

`static/admin.html` 每秒 `refresh(false)` 拉 `/api/admin/list` 和 `/api/stats`；搜索时 `doSearch()` 也会发一次 list 请求。之前每次响应回来都直接 `sigList = …; renderResults(d)`、`renderStats(d)`，没有任何「这是哪次查询的响应」的标记。

当浏览器 / 网络较慢时，前一个查询（甚至更早的轮询）的响应会晚到，把新查询的结果盖掉；1 秒后的轮询又把它盖回来 → 屏幕上在历史结果与当前结果之间反复闪。本地用 Playwright 给请求注入随机 0.8–4 秒延迟可 100% 复现（B → 旧 A → B）；给固定长延迟时只慢不闪。

## 决定

- 每次 `doSearch()` 递增 `listGen`（查询世代）；`loadList` 发请求时记下 `gen = listGen` 和 `seq = ++listSeq`；响应回来时若 `gen !== listGen` 或 `seq < lastListSeq` 就丢弃。通过后才更新 `lastListSeq` 并渲染。
- `loadStats` 用同样的 `statsSeq` / `lastStatsSeq` 守卫。
- 不加防抖、不取消请求、不动服务端（服务端本身不慢：curl 0.16–0.3 秒）。

## 后果

- 旧响应被丢弃，不再覆盖新结果；jitter 复现实验中闪烁消失。
- 保序规则是「丢弃比上次已渲染序号更小的响应」：若后发请求先回，先回的作数，晚到的旧请求丢弃。轮询间隔 1 秒 < 响应延迟时可能少刷一轮，但不会显示旧内容。
- 之后若改 `admin.html` 的列表 / 统计请求，必须保留这套守卫（`AGENTS.md` 也写了）。
