#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成管理看板二维码（原始码，供 print/admin-qr-card.html 套卡面）。

用法：
    python3 make_admin_qr.py                     # 用本地地址 + data/admin_token.txt
    python3 make_admin_qr.py <URL> <输出文件>     # 指定完整看板地址

看板地址里的 t 参数就是管理员口令，二维码等同于管理员权限，别外发；脚本不会把完整地址打印出来。
看板页面里的二维码由 /api/admin/qr.svg 按当前 token 实时生成，不再使用
static/img/ 下的静态图片；本脚本只用来生成打印物料（print/ 已 gitignore）。
换过 data/admin_token.txt 之后要重新生成打印物料；网页上的二维码会自动跟随新口令。
"""

import os
import sys

import qrcode
from qrcode.constants import ERROR_CORRECT_M

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(BASE_DIR, "data", "admin_token.txt")
DEFAULT_BASE = "http://127.0.0.1:8099/checkin/admin"
OUT = os.path.join(BASE_DIR, "print", "admin-qr-hires.png")


def build(url, path):
    q = qrcode.QRCode(version=None, error_correction=ERROR_CORRECT_M, box_size=60, border=4)
    q.add_data(url)
    q.make(fit=True)
    img = q.make_image(fill_color="#14110f", back_color="#ffffff").convert("RGB")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)
    return q, img


def main():
    if len(sys.argv) > 1:
        url = sys.argv[1]
        out = sys.argv[2] if len(sys.argv) > 2 else OUT
    else:
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            token = f.read().strip()
        if not token:
            sys.exit("data/admin_token.txt 是空的，先启动一次服务让它生成口令")
        url = DEFAULT_BASE + "?t=" + token
        out = OUT

    q, img = build(url, out)
    print("版本 v%d，模块 %dx%d，M 级纠错" % (q.version, q.modules_count, q.modules_count))
    print("输出 %s  %dx%d px" % (out, img.size[0], img.size[1]))
    print("内容：已省略（含管理员 token，请勿把输出贴到公开位置）")


if __name__ == "__main__":
    main()
