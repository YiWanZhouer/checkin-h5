# 运维 — 签到系统

本文给出通用部署与运维步骤。示例中的 `checkin.example.com`、`/opt/checkin-h5` 都是占位值，请按实际环境替换；仓库不包含任何真实线上地址、主机信息或密钥。

## 运行环境

- Python 3.8+；核心服务只用标准库，可选安装 `qrcode` 以生成二维码（`python3 -m pip install -r requirements.txt`）。
- 建议由 nginx / Caddy 等反向代理终止 HTTPS，应用只监听内网或回环地址（如 `--host 127.0.0.1`），或通过防火墙限制来源。
- 需要持久化 `data/`（SQLite 数据库、管理员 token、日志）；`print/`、`qr/` 等打印物料不需要随应用部署。
- `deploy/*.sh` 面向 Linux / 类 Linux 环境（依赖 `setsid`、`/proc`；群晖 DSM、busybox 亦可运行）。macOS 本地开发可直接 `python3 app.py`，或自行改用 launchd / systemd。

## 首次部署

```bash
# 1) 取代码并自检（不需要真实数据）
bash scripts/check.sh

# 2) 放到部署目录（示例）
sudo mkdir -p /opt/checkin-h5
sudo cp -a . /opt/checkin-h5/ && cd /opt/checkin-h5

# 3) 可选：二维码支持
python3 -m pip install -r requirements.txt

# 4) 启动（PORT / PREFIX / RATE_LIMIT 可通过环境变量覆盖）
PORT=8099 PREFIX=/checkin RATE_LIMIT=600 sh deploy/start.sh

# 5) 查看 token（不要贴到聊天/Issue；只在本机读取）
cat data/admin_token.txt
```

启动后：

- 观众端：`https://checkin.example.com/checkin/`
- 管理端：`https://checkin.example.com/checkin/admin?t=<管理员 token>`
- 健康检查：`GET /checkin/healthz` → `ok`

`data/admin_token.txt` 在首次创建数据库时自动生成（权限 0600，内容等同于后台全部权限）。如果部署在共享主机上，请确认 `data/`、`app.log` 的权限不会被其他用户读取。

## 反向代理

参考 [deploy/nginx.example.conf](../deploy/nginx.example.conf)。要点：

- 应用使用路径前缀 `/checkin` 时，`proxy_pass http://127.0.0.1:8099;` **不要**在末尾加 `/`，否则 nginx 会剥掉 `/checkin`，应用的 301 与链接会错位。
- `/checkin` 路径需同时转发静态页和 API；不要再为 `/admin` 单独写 location。
- 应用按 `X-Forwarded-For` 的第一段做限流。请让反代**覆盖**该头（`proxy_set_header X-Forwarded-For $remote_addr;`），不要用 `$proxy_add_x_forwarded_for` 把客户端自带的头原样转进来；否则攻击者可伪造该头绕过限流。若不经过反代直接暴露，请关闭或另行实现可信的限流。
- 需要 HTTPS 证书时使用你环境中的 ACME 客户端或证书管理工具；不要把私钥提交到仓库。
- 文件上传上限由 `app.py` 的 `MAX_UPLOAD`（8MB）控制；nginx 的 `client_max_body_size` 需留出 multipart 开销（示例为 10m）。

## 进程管理

| 脚本 | 作用 |
|---|---|
| `deploy/start.sh` | 后台启动 `app.py`，写 `run.pid`；输出 pid 与日志路径，不再打印 `app.log` 末尾 |
| `deploy/restart.sh` | 按 `/proc/*/cmdline` 找到 `app.py --port` 旧实例并重启（busybox 下 `ps` 可能看不到完整命令行） |
| `deploy/stop.sh` | 按 `run.pid` 或 `ps` 停止 |
| `deploy/watchdog.sh` | 每 30 秒检查一次，进程不在就拉起（适合没有 systemd / cron 的环境） |

```bash
PORT=8099 PREFIX=/checkin RATE_LIMIT=600 sh deploy/start.sh
sh deploy/restart.sh
sh deploy/stop.sh

# 可选：后台运行看门狗（它自己不会写 run.pid）
setsid sh deploy/watchdog.sh >/dev/null 2>&1 &
```

环境变量：`PORT`（默认 8099）、`PREFIX`（默认 `/checkin`）、`RATE_LIMIT`（默认 600，每 IP 每分钟请求上限；`0` 关闭）。改 `app.py` 后需要重启；只改 `static/` 下的静态页不需要重启（页面 `Cache-Control: no-store`，手机端仍建议强刷）。

**日志注意**：`app.log` 的启动横幅会打印含当前管理员 token 的看板 URL；`data/checkin.log` 含名单操作记录（姓名、手机号）。请把两者当敏感数据保管，不要贴到聊天、Issue、PR 或公开日志服务。`deploy/start.sh` 已改为不回显启动日志。

## 管理员 token 轮换

管理员 token 等同于后台全部权限。**怀疑泄露就立即轮换**；轮换并重启后，旧的看板链接、旧二维码才会失效。网页上的动态二维码会自动跟随新 token。

```bash
cd /opt/checkin-h5

# 1) 先留一份旧 token 备份（仅用于核对旧链接是否 401；核对完请妥善保管或删除）
cp -p data/admin_token.txt "data/admin_token.$(date +%Y%m%d%H%M%S).bak"

# 2) 生成新 token（原子替换，权限 0600）
python3 - <<'PY'
import os, pathlib, secrets
d = pathlib.Path("data")
tmp = d / "admin_token.txt.new"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write(secrets.token_urlsafe(12))
os.replace(tmp, d / "admin_token.txt")
PY

# 3) 重启（app.py 在启动时读取 token；start.sh 不再回显日志）
sh deploy/restart.sh >/dev/null 2>&1

# 4) 本机验证：新 token 应 200，旧 token 应 401
TOKEN="$(cat data/admin_token.txt)"
curl -s -o /dev/null -w 'new=%{http_code}\n' "http://127.0.0.1:8099/checkin/api/admin/list?t=$TOKEN"
curl -s -o /dev/null -w 'old=%{http_code}\n' "http://127.0.0.1:8099/checkin/api/admin/list?t=<旧 token>"
```

- 轮换后重新分发管理端链接；已打印的二维码物料需重新生成（`make_admin_qr.py`，输出在已 gitignore 的 `print/`）。
- 二维码或管理端链接只发给现场负责人，不要发到群聊、截图或公开仓库。

## 上线与回滚

1. 合并前：`bash scripts/check.sh` 全绿；在目标环境先备份要替换的文件（例如 `.bak-<日期>/`）。
2. 上传/替换应用文件；改动 `app.py` 后重启。示例（用 `rsync` / `scp` / 你习惯的工具）：

   ```bash
   rsync -a --exclude data/ --exclude app.log --exclude run.pid ./ user@your-host:/opt/checkin-h5/
   ssh user@your-host 'cd /opt/checkin-h5 && sh deploy/restart.sh >/dev/null 2>&1'
   ```

3. 验证：

   ```bash
   curl -fsS 'https://checkin.example.com/checkin/healthz'
   # 未带 token 的二维码接口应为 401；旧静态二维码路径应为 404
   curl -s -o /dev/null -w 'qr_noauth=%{http_code}\n' 'https://checkin.example.com/checkin/api/admin/qr.svg'
   curl -s -o /dev/null -w 'old_static=%{http_code}\n' 'https://checkin.example.com/checkin/img/admin-qr.png'
   ```

   再用管理端页面检查：列表能正常加载、搜索没有旧结果闪回、动态二维码可显示且扫出的链接能打开看板。
4. 回滚：把备份文件放回 → 改动过 `app.py` 就重启 → 重新验证 `healthz` 与管理端。
5. 首次从旧版本（ADR 0005 之前）升级：除替换代码外，**必须轮换管理员 token** 并确认 `static/img/admin-qr.png` 已删除；只删文件不会让已泄露的 token 失效。

## 备份与恢复

SQLite 使用 WAL。做一致性备份请使用 SQLite 的 `.backup`，不要在服务运行时直接 `cp` 主库文件：

```bash
cd /opt/checkin-h5
# 备份到 data/ 下的日期文件（data/ 已被 gitignore）
sqlite3 data/checkin.db ".backup 'data/checkin-backup-$(date +%Y%m%d).db'"
```

同时应备份管理员 token（或按轮换流程重建）与 `data/scriptlog/`（如使用场记同步）。备份文件含个人信息，请限制访问权限并加密保存。

恢复步骤：

1. 停止服务：`sh deploy/stop.sh`（如开了看门狗，也先停掉看门狗，避免它自动拉起）。
2. 用备份替换 `data/checkin.db`，并**删除**旧库残留的 `data/checkin.db-wal`、`data/checkin.db-shm`。
3. 启动服务：`sh deploy/start.sh`。
4. 验证 `GET /checkin/healthz` 与带 token 的 `GET /checkin/api/stats?t=…`。

## 排障

- **二维码不显示**：确认已安装 `qrcode`，并查看 `data/admin_token.txt` 是否存在、可读；`/api/admin/qr.svg` 未带 token 返回 401 属正常。未安装 `qrcode` 时管理端会提示并保留可复制链接。
- **登录失败 / 旧链接失效**：确认使用的是 `data/admin_token.txt` 当前内容；轮换 token 后重启了吗？反向代理是否正确转发了 `/checkin` 前缀？
- **搜不到名单**：管理端搜索是全表 `LIKE`，支持姓名 / 手机号片段；确认当前库路径 `--db` 是否正确。
- **冒烟失败**：`smoke_test.py` 假设「正好 20 人、0 人已签到」，且要求 `--rate-limit 100` 以触发 429 断言；请直接运行 `bash scripts/check.sh`，不要拿真实数据库跑。
- **`import_roster.py` 已过期**：要求身份证号且 INSERT 带已不存在的 `cat` 列，会报 `没有可用数据`；请改用管理端「批量粘贴」或「导入」。
- **`log_event()` 永远写 `repo/data/checkin.log`**：与 `--db` 无关，自检时也会往该文件追加几行；这是已知设计。不要把它提交进仓库。
- **手机看不到新前端**：静态页响应为 `Cache-Control: no-store`，通常刷新即可；必要时清缓存。

## 场记云同步（可选）

`/api/sl/pull`、`/api/sl/sync` 为配套的场记 PWA 提供云端同步，数据在 `data/scriptlog/state.json`（按天写 `state-YYYYMMDD.json` 备份）。token 在 `data/sl_token.txt`，与管理员 token 独立。不使用场记时无需配置，也不会影响签到功能。字段与合并规则见 [ARCHITECTURE.md](ARCHITECTURE.md)。
