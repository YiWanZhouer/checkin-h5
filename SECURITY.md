# 安全策略

## 支持范围

安全修复只保证应用于最新的 `main` 分支。请升级到最新提交，并关注 [CHANGELOG.md](CHANGELOG.md) 与 [ADR 0005](docs/adr/0005-admin-qr-authenticated.md) 中的升级说明。

## 报告漏洞

**请不要在公开 Issue 中报告安全漏洞，也不要贴出真实的管理员 token、密码、手机号、身份证号或名单数据。**

请通过 GitHub 的私密漏洞报告渠道提交：

1. 打开仓库的 **Security** 标签页；
2. 点击 **Report a vulnerability**（即 `https://github.com/<owner>/<repo>/security/advisories/new`）；
3. 说明受影响的版本 / 提交、复现步骤、影响范围，以及（如果愿意）建议的修复方式。

可复现的测试环境请使用合成数据；如漏洞涉及真实部署，请只描述现象，不要附上真实 token 或个人信息。

## 响应

这是一个个人维护的开源项目，维护者会尽力在合理时间内确认并处理报告。修复发布前，请给维护者一段合理的私密披露时间，不要提前公开利用细节。

## 部署者须知

- 管理员 token 等同于后台全部权限；一旦怀疑泄露，立即按 [docs/OPERATIONS.md](docs/OPERATIONS.md) 的「管理员 token 轮换」处理。
- **从 ADR 0005 之前的版本升级**：早期版本把含管理员 token 的二维码作为 `static/img/admin-qr.png` 公开托管。仅删除文件不会让已泄露的 token 失效；请删除旧文件、轮换 token，并确认 `/checkin/img/admin-qr.png` 返回 404。
- 不要把 `data/`、`app.log`、`data/checkin.log`、备份或真实名单提交、上传或粘贴到公开位置。`app.log` 的启动横幅含当前管理员 token；`data/checkin.log` 含姓名与手机号等个人信息。
- 对外只暴露 HTTPS 反向代理；反代应覆盖 `X-Forwarded-For`（见 `deploy/nginx.example.conf`），并限制对应用监听端口的直接访问。
- 如使用本项目的某次 fork 或二次分发，请同样检查历史提交与静态资源中是否含 token，并在公开前清理历史。
