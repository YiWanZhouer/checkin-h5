# 贡献指南

感谢愿意改进这个项目！这是一个用于开放麦 / 小型演出的签到系统，范围保持小而实用。

## 开发环境

- Python 3.8+、Node.js（仅用于 `scripts/check.sh` 里的前端语法检查）
- 可选：`python3 -m pip install -r requirements.txt`（仅管理端二维码需要 `qrcode`）
- 本地启动：`python3 app.py --port 8099 --prefix /checkin`
- 首次启动会生成 `data/admin_token.txt`；不要把它提交或贴出来

## 提交改动

1. 从 `main` 拉分支：`feat/<简短名>` 或 `fix/<简短名>`；不要直接 push `main`。
2. 改完后运行 `bash scripts/check.sh`，确保语法检查与全部冒烟项通过。
3. 涉及页面交互的改动，请手动验证观众端 / 管理端（手机宽度优先），并在 PR 的「怎么验证的」里写清验证过的页面、接口与设备。
4. 在 `CHANGELOG.md` 的 `[未发布]` 增加一条用户能看懂的记录；较大的设计决定写一份 ADR 到 `docs/adr/`。
5. 提交信息使用 Conventional Commits（`feat:`、`fix:`、`docs:`、`chore:` 等），一句话说清改动。

## 不得提交的内容

`.gitignore` 已忽略但仍请留意：`data/`（数据库、管理员 token、场记 token、日志）、`print/`、`qr/`、`shots/`、`.bak-*`、`.nas-sync/`、`app.log`。

同时不要在 Issue、PR、测试夹具或文档示例中使用真实手机号、身份证号、姓名或邮箱；测试请用 `test-roster.csv` 一类的合成数据。

## 安全与行为

- 发现安全漏洞请按 [SECURITY.md](SECURITY.md) 私密报告，不要开公开 Issue。
- 参与本项目即表示同意 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## 问题反馈

提交 Issue 时请附上环境、复现步骤与期望结果；日志请先去掉 token 与个人信息。
