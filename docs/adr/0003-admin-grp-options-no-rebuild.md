# ADR 0003 — 管理端分类筛选下拉不再每秒重建选项

- 状态：已采纳（2026-12-19，尚未上线）
- 日期：2026-12-19
- 关联：用户反馈「拖动分类，下滑的时候，每过一秒就会自动重置到最上方，无法保存」

## 背景

`static/admin.html` 每秒 `refresh(false)` 拉 `/api/stats`，`renderStats` 每次都把统计区整块 `innerHTML` 重写，并且 `fillGrpOptions` 无条件重建 `#grp`（分类筛选下拉）的全部 `<option>`、`#grplist`（datalist）的候选，以及 `#groups`（分类进度）和 `#recent`（最近签到）的整块 HTML。

管理端名单有 30+ 个分类，`#grp` 下拉有 30+ 个选项，手机上选分类必须滑动列表。原生下拉（iOS 滚轮 / 安卓列表）在 option 节点被替换后，滚动位置 / 高亮会被重置回顶部，用户滑到一半（约一秒）就被弹回去，选不中。

本地用 Playwright（Chromium，390×844）对比：修复前每 1.3 秒 `<option>`、`#groups` 行、`#recent`、datalist 的节点全部被替换（`isConnected=false`）；用 `focus()` 模拟下拉展开后 `document.activeElement` 仍是 `#grp`，节点照样每秒换新。真机原生 picker 打开时 activeElement 是否仍为 `#grp` 未实测（若否，仍可能每轮原地改计数 `textContent`，但不再重建 option 节点）。同类问题之前在「清空分类」下拉 `#clrgrp` 上已修过（`data-sig` 守卫），但 `#grp`、datalist 和统计区没修。

## 决定

- `renderStats`：`#groups`、`#recent` 用 HTML 字符串指纹（`sigGroups` / `sigRecent`）比较，内容没变就不写 `innerHTML`（顺手去掉重复的 groups 重绘块）。
- `#grp`：只有分类名字集合变化才重建 `<option>`（`data-sig = 名字 join + 当前值兜底`）；名字没变时**不重建**，只在非聚焦时原地改计数 `textContent`。`document.activeElement === #grp`（聚焦期间，一般也是下拉展开时）不动 DOM，失焦后下一轮轮询再补。
- `#grplist`：用 `sigGrplist` 指纹，只在分类集合变化时重建。
- 不动 `listGen / listSeq / statsSeq` 那套请求守卫，不改后端接口。

## 后果

- 轮询期间 `#grp` 的 option 节点保持不变，滑动不再被弹回；选中分类后 `activeGrp` 正常筛选，每秒轮询不再重置选择。
- 分类计数仍会更新（原地改文字），但聚焦期间会跳过——Chromium 选完 option 后焦点仍留在 `#grp`，要点别处（失焦）后下一轮才补上。分类集合变化在聚焦中会延迟到失焦后才反映到 `#grp` 上（`#groups` 不受影响）。
- 之后改 `admin.html` 轮询渲染：别再对 `#grp` / `#grplist` / `#groups` / `#recent` 做无条件 `innerHTML` 重建。
