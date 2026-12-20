# 签到系统 · 协作者须知

给在 DSH / 编辑器里参与本项目的 AI 与人类协作者。动手前先读本文件，再读 `README.md` 和 `docs/ARCHITECTURE.md`。

## 一句话

开放麦 / 小型演出的观众扫码签到 H5 + 管理后台（查人 / 补签 / 名单维护）。单进程 Python 标准库服务 + SQLite（WAL），不依赖外部服务。

## 硬规则

1. **任何改动走分支**：从 `main` 拉 `feat/<简短名>` 或 `fix/<简短名>`，做完开 PR 再合并（小改动也别直接 push `main`）。
2. **提交信息用 Conventional Commits**：`feat: …` / `fix: …` / `docs: …` / `chore: …`，一句话说清。
3. **合并前必须跑** `bash scripts/check.sh`（Python/JS 语法 + 100+ 项接口冒烟）；并在 PR 的「怎么验证的」里写清手动验证过的页面 / 接口。
4. **改了就记**：`CHANGELOG.md` 的 `[未发布]` 段加一条（用用户看得懂的话）；发版时改版本号 / 打日期 tag。
5. **大决定写 ADR**：`docs/adr/NNNN-简短标题.md`（背景 / 决定 / 后果）。
6. **数据与密钥绝不入库**：`data/`（含 `checkin.db`、`admin_token.txt`、`sl_token.txt`、`checkin.log`）、`print/`、`qr/`、`shots/`、`.bak-*`、`.nas-sync/` 都在 `.gitignore`。不要打印 token，不要把 token / 真实手机号或身份证号贴进 issue、PR、测试夹具或文档示例。
7. **不要触碰真实部署**：部署是运维者的手动动作，先备份 → 上线 → 验证 → 失败回滚，流程见 `docs/OPERATIONS.md`。参与代码贡献时不要连接、扫描或改动任何线上实例。
8. **不要用真实名单跑 `smoke_test.py`**：冒烟用临时库与 `test-roster.csv` 的合成名单——`scripts/check.sh` 已经做好了。

## 目录速查

- `app.py` — 后端全部（HTTP 路由、匹配、签到、导入导出、场记云同步、二维码）
- `static/index.html` — 观众端；`static/admin.html` — 管理端（单文件内联 JS/CSS）
- `smoke_test.py` — 100+ 项接口冒烟；`test-roster.csv` — 20 人合成测试名单（**正好 20 人、0 已签到**）
- `deploy/` — start / restart / stop / watchdog 脚本与 `nginx.example.conf` 参考
- `docs/ARCHITECTURE.md` — 数据表、接口、匹配、竞态与锁
- `docs/OPERATIONS.md` — 通用部署 / 回滚 / 备份 / token 轮换
- 其他脚本（`loadtest.py`、`conc_test.py`、`make_qr.py`、`make_admin_qr.py` …）为辅助 / 运维工具

## 常用命令

```bash
bash scripts/check.sh                                                # 语法 + 100+ 项冒烟（临时库，约 10 秒）
python3 app.py --port 8099 --prefix /checkin                         # 本地起服务；首次会创建 data/ 与随机 token
python3 app.py --port 8099 --db /tmp/t.db --rate-limit 0 --prefix "" # 换库 / 关限流 / 根路径
```

## 这个项目踩过的坑

- 管理端每秒轮询 `/api/admin/list`。搜索 / 统计已使用 `listGen` / `listSeq` / `statsSeq` 守卫丢弃过期响应（见 ADR 0002）。**别把这段守卫改回去**，否则手机号搜索会反复闪回旧结果。
- 管理端二维码**绝不能**再放回 `static/`：包含管理员 token 的图片只能经鉴权的 `GET /api/admin/qr.svg` 动态返回（见 ADR 0005）。旧的 `static/img/admin-qr.png` 已删除并加入 `.gitignore`。
- 分类下拉 `#grp` 的 `<option>` 只在分类集合变化时重建，不能每秒整块重建，否则手机上原生下拉会跳回顶部、选不中（见 ADR 0003）。
- 批量粘贴时邮箱归备注，用户手填的「这批人的分类」优先（`bulkGrpByUser`，见 ADR 0004）。
- `smoke_test.py` 假设「正好 20 人、0 人已签到」，状态被改过就会大量失败；`--rate-limit` 得是 100 才会触发 429 的断言（0 或 600 会少一项）。
- `log_event()` 永远追加写本仓库的 `data/checkin.log`（与 `--db` 无关）；冒烟也会写几行，正常。
- `import_roster.py` **已过期**：它要求「身份证号」、INSERT 带现已不存在的 `cat` 列，会直接 `没有可用数据`。别用；名单走管理端「导入」或「批量粘贴」。
- 管理员 token 在启动时读取；改过 `data/admin_token.txt` 后要重启生效；`app.log` 启动横幅含 token，别把日志外传。
- 本地默认 `--host 0.0.0.0`、`--rate-limit 600`；调试可以加 `--host 127.0.0.1 --rate-limit 0`。生产请通过 HTTPS 反代访问，并让反代覆盖 `X-Forwarded-For`。
- `deploy/` 下的脚本面向 Linux / DSM（依赖 `/proc` 与 `setsid`）；macOS 本地直接 `python3 app.py` 即可。
