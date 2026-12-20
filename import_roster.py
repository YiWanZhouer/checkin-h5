#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把名单（CSV / XLSX）导入签到库。

用法：
    python3 import_roster.py 名单.csv --reset
    python3 import_roster.py 名单.xlsx --group-count 5
    python3 import_roster.py 名单.csv --dry-run

列名自动识别（不区分大小写，含常见别名）：
    姓名：姓名 / 名字 / 观众姓名 / name
    手机：手机 / 手机号 / 电话 / 联系电话 / phone / mobile
    组别：组别 / 分组 / 组 / group
    序号：序号 / 编号 / no

没有组别列时用 --group-count 自动按顺序均分（默认 5 组）。
"""

import argparse
import csv
import os
import re
import sqlite3
import sys
import unicodedata

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "checkin.db")

NAME_KEYS = ["姓名", "名字", "观众姓名", "报名姓名", "name", "观众", "昵称"]
PHONE_KEYS = ["手机号", "手机", "电话", "联系电话", "联系方式", "手机号码", "phone", "mobile", "tel"]
GROUP_KEYS = ["组别", "分组", "组", "group"]
ID_KEYS = ["身份证号", "身份证号码", "身份证", "证件号", "idcard", "id_no"]
CAT_KEYS = ["类别", "分类", "观众类别", "category"]
NO_KEYS = ["序号", "编号", "no", "id"]


def derive_cat(grp):
    g = grp or ""
    if "粉丝团" in g:
        return "粉丝团"
    if "赞花" in g:
        return "赞花团"
    return "普通观众"


# 同一人出现在多份名单时取高优先级：粉丝团 > 赞花团 > 普通观众
PRIORITY = {"粉丝团": 3, "赞花团": 2, "普通观众": 1}


def norm_text(s):
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    return re.sub(r"\s+", "", s).strip()


def clean_phone(v):
    p = re.sub(r"\D", "", str(v or ""))
    if p.startswith("86") and len(p) == 13:
        p = p[2:]
    return p


def pick_col(headers, keys):
    norm = [norm_text(h).lower() for h in headers]
    for k in keys:
        kl = k.lower()
        for i, h in enumerate(norm):
            if h == kl:
                return i
    for k in keys:
        kl = k.lower()
        for i, h in enumerate(norm):
            if kl in h:
                return i
    return -1


def read_rows(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError:
            sys.exit(
                "需要 openpyxl。请先安装 openpyxl（pip install openpyxl），\n"
                "或用带 openpyxl 的 Python 解释器运行本脚本；也可以先另存为 CSV 再导入。\n"
                "本次路径：%s" % path
            )
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows = [[c for c in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                return [r for r in csv.reader(f)]
        except UnicodeDecodeError:
            continue
    sys.exit("无法识别文件编码，请另存为 UTF-8 CSV")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--reset", action="store_true", help="导入前清空名单")
    ap.add_argument("--group-count", type=int, default=5, help="无组别列时自动分组数，0 表示不分")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cat", default="", help="类别：普通观众 / 粉丝团 / 赞花团，表格里没有类别列时用")
    args = ap.parse_args()
    args_cat = args.cat.strip()

    rows = read_rows(args.file)
    if not rows:
        sys.exit("文件是空的")

    # 找表头行：前 5 行里第一行能同时识别出姓名和手机
    header_idx, ci_name, ci_phone, ci_grp, ci_no, ci_id, ci_cat = None, -1, -1, -1, -1, -1, -1
    for i in range(min(5, len(rows))):
        h = rows[i]
        n = pick_col(h, NAME_KEYS)
        p = pick_col(h, PHONE_KEYS)
        if n >= 0 and p >= 0:
            header_idx, ci_name, ci_phone = i, n, p
            ci_grp = pick_col(h, GROUP_KEYS)
            ci_no = pick_col(h, NO_KEYS)
            ci_id = pick_col(h, ID_KEYS)
            ci_cat = pick_col(h, CAT_KEYS)
            break
    if header_idx is None:
        sys.exit("没找到表头（需要同时有「姓名」和「手机号」两列），请检查文件")

    people, seen, skipped, warned = [], {}, [], []
    for line_no, r in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if not r or all(str(c or "").strip() == "" for c in r):
            continue
        name = norm_text(r[ci_name] if ci_name < len(r) else "")
        phone = clean_phone(r[ci_phone] if ci_phone < len(r) else "")
        grp = norm_text(r[ci_grp] if 0 <= ci_grp < len(r) else "")
        no = norm_text(r[ci_no] if 0 <= ci_no < len(r) else "")
        idno = norm_text(r[ci_id] if 0 <= ci_id < len(r) else "").upper()
        cat = norm_text(r[ci_cat] if 0 <= ci_cat < len(r) else "") or args_cat
        if not name:
            skipped.append((line_no, "姓名为空", r))
            continue
        if not idno:
            skipped.append((line_no, "无身份证号", r))
            continue
        if not re.fullmatch(r"\d{15}|\d{17}[\dX]", idno):
            skipped.append((line_no, "身份证号位数不对：" + idno, r))
            continue
        if phone and not re.fullmatch(r"1[3-9]\d{9}", phone):
            warned.append((line_no, "手机号不合法：" + phone, r))
            phone = ""
        key = phone or ("name:" + name)
        if key in seen:
            skipped.append((line_no, "重复：" + (phone or name), r))
            continue
        seen[key] = True
        people.append({"name": name, "phone": phone, "grp": grp, "no": no, "idno": idno, "cat": cat})

    if not people:
        sys.exit("没有可用数据")

    if not any(p["grp"] for p in people) and args.group_count > 0:
        n = args.group_count
        for i, p in enumerate(people):
            p["grp"] = "第%d组" % (i % n + 1)

    print("解析完成：可用 %d 人，跳过 %d 行" % (len(people), len(skipped)))
    groups = {}
    for p in people:
        groups[p["grp"] or "未分组"] = groups.get(p["grp"] or "未分组", 0) + 1
    for g, c in groups.items():
        print("  %-8s %d 人" % (g, c))
    no_phone = sum(1 for p in people if not p["phone"])
    if no_phone:
        print("  注意：%d 人没有手机号，只能按姓名匹配" % no_phone)
    for line_no, why, r in warned[:10]:
        print("  警告第 %d 行：%s（该行保留，手机号置空）" % (line_no, why))
    for line_no, why, r in skipped[:10]:
        print("  跳过第 %d 行：%s" % (line_no, why))
    if len(skipped) > 10:
        print("  ... 另有 %d 行" % (len(skipped) - 10))

    if args.dry_run:
        print("dry-run，未写库")
        return

    os.makedirs(os.path.dirname(args.db), exist_ok=True)
    c = sqlite3.connect(args.db)
    c.execute(
        "CREATE TABLE IF NOT EXISTS people(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,"
        "phone TEXT DEFAULT '',grp TEXT DEFAULT '',no INTEGER DEFAULT 0,checked_at REAL DEFAULT 0,"
        "method TEXT DEFAULT '',note TEXT DEFAULT '',idno TEXT DEFAULT '',"
        "cat TEXT DEFAULT '')"
    )
    if args.reset:
        c.execute("DELETE FROM people")
        c.execute("DELETE FROM sqlite_sequence WHERE name='people'")
        print("已清空原名单")
    upgraded, kept = [], []
    for idx, p in enumerate(people, 1):
        cat = p.get("cat", "") or derive_cat(p["grp"])
        idno = p.get("idno", "")
        hit = None
        if p["phone"]:
            hit = c.execute("SELECT id,cat,grp FROM people WHERE phone=?", (p["phone"],)).fetchone()
        if hit is None and idno:
            hit = c.execute("SELECT id,cat,grp FROM people WHERE idno=?", (idno,)).fetchone()
        if hit:
            pid, cur_cat, cur_grp = hit
            if PRIORITY.get(cat, 0) > PRIORITY.get(cur_cat, 0):
                c.execute("UPDATE people SET cat=?, grp=? WHERE id=?", (cat, p["grp"], pid))
                upgraded.append((p["name"], cur_grp, p["grp"]))
            else:
                kept.append((p["name"], cur_grp, p["grp"]))
            continue
        c.execute(
            "INSERT INTO people(name,phone,grp,no,idno,cat) VALUES(?,?,?,?,?,?)",
            (
                p["name"],
                p["phone"],
                p["grp"],
                int(p["no"]) if p["no"].isdigit() else idx,
                idno,
                cat,
            ),
        )
    c.commit()
    total = c.execute("SELECT COUNT(*) FROM people").fetchone()[0]
    c.close()
    if upgraded:
        print("按优先级升级 %d 人（粉丝团 > 赞花团 > 普通观众）：" % len(upgraded))
        for nm, old, new in upgraded[:20]:
            print("   %s：%s -> %s" % (nm, old, new))
    if kept:
        print("已存在且优先级不低于本次，跳过 %d 人" % len(kept))
    print("导入完成，库内共 %d 人 -> %s" % (total, args.db))


if __name__ == "__main__":
    main()
