# ADR 0005 — 管理端二维码改为鉴权后动态生成

- 状态：已采纳
- 日期：2026-12-20

## 背景

在 ADR 0005 之前的版本里，管理端页面 `static/admin.html` 直接引用 `static/img/admin-qr.png`。这张图片是提前生成的管理看板二维码，内容包含当时的管理员 token；而 `/admin` 页面和 `/img/*` 静态资源都不鉴权，因此任何能打开管理端页面的人都可以下载这张二维码、解出管理员 token 并调用管理接口。图片也被提交进了仓库。

管理员 token 等同于后台全部权限，不能以任何公开静态资源的形式存在。

## 决定

1. 删除 `static/img/admin-qr.png`，不再把带 token 的二维码图片放进 `static/` 或仓库。
2. 新增 `GET /api/admin/qr.svg`：必须先通过 `_auth`（`?t=` 或 `X-Token`）才返回；服务端用当前 `Handler.token`、当前请求的 `location.origin`（浏览器传入 `o` 参数，服务端校验为纯 origin）和 `--prefix` 拼出看板地址，动态生成 SVG 二维码，响应 `Cache-Control: no-store`。
3. 看板页面用 `fetch` + `X-Token` 取二维码 SVG 再显示；无 token 打开页面时隐藏「手机打开看板」区域。取不到二维码时只显示可复制的链接。
4. 二维码生成使用可选依赖 `qrcode`（纯 Python，SVG 工厂不需要 Pillow）；未安装时接口返回 503、页面仍可复制链接，核心服务保持仅标准库。CI 安装 `qrcode` 以覆盖二维码断言。
5. 升级部署时必须轮换管理员 token，让旧二维码中的 token 失效；打印物料（`print/`，已 gitignore）用 `make_admin_qr.py` 重新生成。

## 后果

- 二维码不再能通过公开静态路径获取；未鉴权的 `/api/admin/qr.svg` 返回 401。
- 管理员 token 轮换后，网页上的二维码自动跟随新 token，无需替换静态图。
- 旧的管理端链接与已打印二维码全部作废，需要重新分发。
- 管理端页面的 HTML 不再包含任何 token，也不再随仓库携带密钥物料。
- **仅删除文件不能让已经泄露的 token 失效**：从旧版本升级的部署必须轮换 token；公开仓库只包含修复后的干净历史，不包含旧二维码图片或旧 token。
