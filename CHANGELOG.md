# 变更记录

格式参考 [Keep a Changelog](https://keepachangelog.com/)；版本用日期 tag（如 `v2026.12.18`）。最新在上。

## [未发布]

### Added

- 开源发布：补齐 MIT License、贡献指南、安全策略、行为准则与通用部署 / 反向代理示例；公开仓库只包含脱敏后的代码、文档和合成测试数据，不含活动品牌素材、线上地址、真实名单或密钥。

### Security

- **安全修复**：管理端「手机打开看板」二维码不再作为公开静态图片提供（旧版本的原 `static/img/admin-qr.png` 内含管理员 token，任何能打开管理端页面的人都可下载）。现在二维码改为鉴权后的 `/api/admin/qr.svg` 按当前 token 动态生成；无 token 打开页面时隐藏该区域。**从旧版本升级的部署必须立即轮换管理员 token**，旧链接和旧二维码才会失效。见 [ADR 0005](docs/adr/0005-admin-qr-authenticated.md)。

### Changed

- 管理端「分类进度」改为一排三列：分类名和签到人数在上，进度条移到文字下方并缩短，分类多时更紧凑（手机上也保持三列）。

### Fixed

- 管理端「批量粘贴」：粘贴带「邮箱：xxx@qq.com」的行时，邮箱标签被识别成分类，还会把手填的「这批人的分类」盖掉。现在邮箱地址归入备注（「邮箱地址」「电子邮件」等标签、带句号/括号或多个邮箱的写法也都认；表头只有「邮箱」列、没有「备注」列时也一样），手填的分类优先、不再被识别结果覆盖。见 [ADR 0004](docs/adr/0004-bulk-paste-email-not-group.md)。
- 管理端「分类」筛选下拉：滑动选择时，每秒轮询会重建全部选项，导致下拉滚回顶部、选不中（过一秒就重置）。现在只在分类有增减时重建选项，平时只原地更新计数；`分类进度`、`最近签到` 和输入框的分类候选也改成数据没变就不重画。见 [ADR 0003](docs/adr/0003-admin-grp-options-no-rebuild.md)。

## 2026-12-18

### Fixed

- 管理端「查人 / 补签」手机号搜索：历史结果反复闪烁。旧查询 / 轮询的晚到响应会覆盖新查询的结果并重新渲染（最长可闪一秒一次）；给列表与统计请求加了序号守卫（`listGen` / `listSeq` / `statsSeq`），过期响应直接丢弃。见 [ADR 0002](docs/adr/0002-admin-search-race.md)。

### Added

- 仓库约定：`AGENTS.md`、`README.md`、`CHANGELOG.md`、`docs/`（架构 / 运维 / ADR）、`scripts/check.sh`、`.github/` 模板。
- `scripts/check.sh`：Python/JS 语法检查 + 用临时 20 人库跑 `smoke_test.py` 的 100+ 项冒烟。
- 冒烟测试夹具 `test-roster.csv`（20 人）。

## 2026-12-12

### Added

- 管理端：回收站 / 撤回（软删除）、批量粘贴解析（`/api/admin/parse`、`/api/admin/bulk_add`）、单个新增 / 删除、按分类清空（`/api/admin/clear`）、撤销（`/api/admin/undo`）。
- 场记云同步接口 `/api/sl/pull`、`/api/sl/sync`（从场记后端并到这里）。

### Changed

- `app.py` / `static/admin.html` 一次大改（约 900 行）。

## 2026-11-08 前后

- 名单导入（`import_roster.py`）、身份证号补录、二维码 / 打印物料等。

## 2026-11-05

- 初版：观众扫码签到 H5 + 管理后台（查人 / 补签 / 统计 / 导出）、`smoke_test.py`。

---

> 2026-12-18 之前没有系统化记录；以上较早日期来自项目记录，细节已不可考。此后每次上线请在 `[未发布]` 先记一条。
