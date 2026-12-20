# 签到系统

开放麦 / 小型演出的观众扫码签到 H5 + 管理后台：观众扫码 → 输入手机号或姓名 → 确认签到；工作人员可实时查看看板、查人、补签、改回未签到、维护名单（批量粘贴、CSV / XLSX 导入、导出）、回收站与撤回。

> 最初为「国风说唱新地带」开放麦开发。开源版本已移除活动专属品牌素材、线上地址与真实名单数据，可直接用于自己的活动。

## 功能

- **观众端**（`static/index.html`）：手机号 11 位精确 / 4 位尾号 / 姓名搜索 → 重名给候选 → 确认签到；已签到会提示。
- **管理端**（`static/admin.html`，单文件内联 JS/CSS）：每秒刷新看板与名单（带请求序号守卫，过期响应丢弃）、查人 / 补签 / 改回未签到、筛选（组别 / 已签 / 未签）、批量粘贴解析、添加 / 删除、CSV / XLSX 导入、导出 CSV、回收站与撤回、按分类清空。
- **管理端二维码**：「手机打开看板」的二维码由鉴权后的 `/api/admin/qr.svg` 按当前 token 动态生成，不托管含 token 的静态图片；生成二维码需要可选依赖 `qrcode`（纯 Python）。未安装时页面只显示可复制的链接，其余功能不受影响。
- **场记云同步（可选）**：`/api/sl/*`（`/api/sl/pull`、`/api/sl/sync`）是配套场记 PWA 的云端同步接口，与签到名单互不相干；状态在 `data/scriptlog/state.json`。不需要时忽略即可。
- 单进程 `ThreadingHTTPServer` + SQLite（WAL）；核心服务仅使用 Python 标准库。

## 快速开始

需要 Python 3.8+。核心功能零第三方依赖；二维码需要可选包 `qrcode`。

```bash
# 可选：启用管理端二维码与二维码脚本
python3 -m pip install -r requirements.txt

# 启动（首次运行会自动创建 data/、空库和管理员 token）
python3 app.py --port 8099 --prefix /checkin

# 观众端 http://127.0.0.1:8099/checkin/
# 管理端 http://127.0.0.1:8099/checkin/admin?t=$(cat data/admin_token.txt)
```

- 管理员 token 首次启动时随机生成并写入 `data/admin_token.txt`（权限 0600）；**等同于后台全部权限**，不要提交或外传。
- 没有名单时，管理端可「批量粘贴」或导入 CSV / XLSX；示例格式见管理端页面提示与 `test-roster.csv`（纯合成数据）。
- 二维码首次安装 `qrcode` 后生效；`pip install qrcode` 即可，不需要 Pillow。

常用参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--port` | `8099` | 监听端口 |
| `--host` | `0.0.0.0` | 监听地址；只允许本机反代访问时可设 `127.0.0.1` |
| `--db` | `data/checkin.db` | SQLite 数据库路径 |
| `--prefix` | `""` | 部署前缀，如 `/checkin`（反向代理用）；`""` 为根路径 |
| `--rate-limit` | `600` | 每 IP 每分钟请求上限；`0` 关闭 |

## 自检

```bash
bash scripts/check.sh   # Python / JS 语法检查 + 100+ 项接口冒烟，约 10 秒
```

自检使用 `test-roster.csv` 的 20 人合成名单创建临时库，不会读写 `data/checkin.db`；`smoke_test.py` 要求「正好 20 人、0 人已签到」且 `--rate-limit 100`（`scripts/check.sh` 已处理）。

## 安全

- 管理端 token 只能通过 `?t=` 或 `X-Token` 提供；不要把它写进静态文件、截图、Issue 或日志片段。
- 对外只暴露 HTTPS 反向代理，应用只监听在反代可访问的地址；反代应**覆盖** `X-Forwarded-For`（见 `deploy/nginx.example.conf`），不要信任客户端自带的该请求头。
- 所有 `data/`（数据库、token、日志）不入库；备份与日志按敏感数据保管。`app.log` 的启动横幅包含管理员 token，`data/checkin.log` 包含名单操作记录。
- 怀疑 token 泄露时立即按 [docs/OPERATIONS.md](docs/OPERATIONS.md) 的「管理员 token 轮换」处理；旧链接、旧二维码只有在轮换后才失效。
- 漏洞报告方式见 [SECURITY.md](SECURITY.md)，请不要在公开 Issue 中贴 token 或真实个人信息。

## 目录

| 路径 | 说明 |
|---|---|
| `app.py` | 后端全部：路由、匹配、签到、导入导出、场记同步、统计、二维码 |
| `static/index.html` · `static/admin.html` | 观众端 · 管理端（均单文件） |
| `deploy/` | 启动 / 重启 / 停止 / 看门狗脚本与 nginx 示例配置 |
| `smoke_test.py` | 100+ 项接口冒烟（需要 20 人 · 0 签到的干净库） |
| `test-roster.csv` | 冒烟用 20 人合成名单 |
| `docs/ARCHITECTURE.md` | 数据表、接口、匹配、竞态与锁 |
| `docs/OPERATIONS.md` | 通用部署、反向代理、备份恢复、token 轮换 |
| `docs/adr/` | 架构决定记录 |
| `scripts/check.sh` | 一键自检 |
| `data/` | 运行数据与密钥（gitignore，不随仓库分发） |
| `print/` `qr/` `shots/` `.bak-*` `.nas-sync/` | 物料 / 截图 / 历史备份（gitignore） |
| 其他脚本 | `loadtest.py`、`conc_test.py`、`seed_lt.py` 压测；`make_qr.py`、`make_admin_qr.py` 二维码；`del_person.py`、`fill_idno.py` 运维工具 |

> ⚠️ `import_roster.py` 是旧工具，和现在的表结构对不上（要求身份证号、INSERT 里有已不存在的列），**不要直接用**；名单走管理端「导入」或「批量粘贴」。

## 文档

- [架构](docs/ARCHITECTURE.md) · [运维](docs/OPERATIONS.md) · [ADR](docs/adr/) · [协作约定 / AGENTS.md](AGENTS.md) · [贡献指南](CONTRIBUTING.md) · [安全策略](SECURITY.md) · [变更记录](CHANGELOG.md)

## 许可

[MIT](LICENSE) © 2026 F_F An (YiWanZhouer)
