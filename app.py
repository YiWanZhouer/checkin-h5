#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫码签到 H5 服务（核心仅标准库，Python 3.8+）。

管理端「手机打开看板」二维码是可选功能，需要额外安装 qrcode
（纯 Python，无需 Pillow）；未安装时看板只显示可复制的链接。

启动：
    python3 app.py --port 8099

路由：
    GET  /                     观众签到页
    GET  /admin?t=TOKEN        工作人员看板
    POST /api/search           {"q": "姓名或手机号"} 查名单
    POST /api/checkin          {"id": 12}  签到
    GET  /api/stats?t=TOKEN    看板数据
    GET  /api/admin/list?t=TOKEN&q=&status=&grp=
    POST /api/admin/checkin    {"id": 12}  人工补签
    POST /api/admin/import     multipart 上传名单（xlsx / csv）
    POST /api/admin/add        {"name","phone","grp","note","idno"}  新增一个人
    POST /api/admin/parse      {"text": "..."}  批量粘贴文本识别成行（不写库）
    POST /api/admin/bulk_add   {"rows": [...]}  批量入库
    POST /api/admin/delete     {"id": 12}  从名单里删除一个人
    POST /api/admin/clear      {"all": true} 或 {"grp": "第6组"}  清空名单
    POST /api/admin/undo       {"batch": 3}  撤回一批删除（不带 batch 撤回最后一批）
    GET  /api/admin/trash?t=TOKEN  最近删除批次
    GET  /api/admin/qr.svg?t=TOKEN 管理看板二维码（需鉴权，动态生成）
    POST /api/admin/update     {"id": 12, "grp": "第6组"}  改分类
    GET  /api/export?t=TOKEN  导出 CSV
    GET  /healthz
"""

import argparse
import csv
import email.parser
import email.policy
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse
from xml.etree import ElementTree as ET

CST = timezone(timedelta(hours=8))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "checkin.db")
TOKEN_FILE = os.path.join(DATA_DIR, "admin_token.txt")
LOG_FILE = os.path.join(DATA_DIR, "checkin.log")

# 场记表云同步（独立命名空间 /api/sl/*，与签到名单互不相干）
SL_DIR = os.path.join(DATA_DIR, "scriptlog")
SL_STATE = os.path.join(SL_DIR, "state.json")
SL_TOKEN_FILE = os.path.join(DATA_DIR, "sl_token.txt")
SL_MAX_AGE_MS = 120 * 86400 * 1000
_sl_lock = threading.Lock()

_write_lock = threading.Lock()
_rate = {}
_rate_lock = threading.Lock()

MAX_CANDIDATES = 6


# ---------------------------------------------------------------- 基础工具

def now_ts():
    return time.time()


def fmt_hms(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, CST).strftime("%H:%M:%S")


def fmt_ymd_hms(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, CST).strftime("%Y-%m-%d %H:%M:%S")


def norm_text(s):
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = s.replace("\u3000", " ").replace("\t", " ")
    return re.sub(r"\s+", "", s).strip()


def mask_name(name):
    n = norm_text(name)
    if len(n) <= 1:
        return n
    if len(n) == 2:
        return n[0] + "*"
    return n[0] + "*" * (len(n) - 2) + n[-1]


def mask_phone(phone):
    p = re.sub(r"\D", "", phone or "")
    if len(p) != 11:
        return ""
    return p[:3] + "****" + p[-4:]


def connect(db_path):
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    # WAL 下 NORMAL 不必每条事务都 fsync，现场并发签到快很多；
    # 断电最多丢最后几条，签到本身可以重扫，这个取舍值得
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def log_event(db_path, kind, detail):
    try:
        with _write_lock:
            c = connect(db_path)
            c.execute("INSERT INTO events(ts, kind, detail) VALUES(?,?,?)", (now_ts(), kind, detail))
            c.commit()
            c.close()
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("%s\t%s\t%s\n" % (fmt_ymd_hms(now_ts()), kind, detail))
    except Exception as exc:  # 日志失败不影响主流程
        sys.stderr.write("log error: %s\n" % exc)


TRASH_KEEP = 50


def record_trash(conn, kind, label, items):
    """把即将删掉的行整行存进回收站，返回批次 id。调用方负责事务。"""
    payload = json.dumps(items, ensure_ascii=False)
    checked_n = sum(1 for it in items if it.get("checked_at"))
    cur = conn.execute(
        "INSERT INTO trash(ts, kind, label, n, checked_n, payload) VALUES(?,?,?,?,?,?)",
        (now_ts(), kind, label, len(items), checked_n, payload),
    )
    conn.execute(
        "DELETE FROM trash WHERE id NOT IN "
        "(SELECT id FROM trash ORDER BY id DESC LIMIT %d)" % TRASH_KEEP
    )
    return cur.lastrowid


def trash_restore(conn, batch=None):
    """恢复一个删除批次。返回 (status, payload)，status: ok / missing / restored。"""
    with _write_lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if batch:
                row = conn.execute("SELECT * FROM trash WHERE id=?", (batch,)).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM trash WHERE restored_at=0 ORDER BY id DESC LIMIT 1"
                ).fetchone()
            if row is None:
                conn.execute("ROLLBACK")
                return "missing", {}
            if row["restored_at"]:
                conn.execute("ROLLBACK")
                return "restored", {"ts": fmt_ymd_hms(row["restored_at"])}
            done = skipped = 0
            for it in json.loads(row["payload"] or "[]"):
                name = it.get("name") or ""
                phone = it.get("phone") or ""
                idno = (it.get("idno") or "").strip()
                dup = None
                if idno:
                    dup = conn.execute(
                        "SELECT id FROM people WHERE idno=? LIMIT 1", (idno,)
                    ).fetchone()
                if dup is None and phone:
                    dup = conn.execute(
                        "SELECT id FROM people WHERE name=? AND phone=? LIMIT 1", (name, phone)
                    ).fetchone()
                if dup is not None:
                    skipped += 1
                    continue
                conn.execute(
                    "INSERT INTO people(name, phone, grp, no, checked_at, method, note, idno) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        name,
                        phone,
                        it.get("grp") or "",
                        it.get("no") or 0,
                        it.get("checked_at") or 0,
                        it.get("method") or "",
                        it.get("note") or "",
                        idno,
                    ),
                )
                done += 1
            conn.execute("UPDATE trash SET restored_at=? WHERE id=?", (now_ts(), row["id"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    total, checked = counters(conn)
    return "ok", {
        "batch": row["id"],
        "kind": row["kind"],
        "label": row["label"],
        "restored": done,
        "skipped": skipped,
        "total": total,
        "checked": checked,
    }


def init_db(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    c = connect(db_path)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS people(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            phone TEXT DEFAULT '',
            grp TEXT DEFAULT '',
            no INTEGER DEFAULT 0,
            checked_at REAL DEFAULT 0,
            method TEXT DEFAULT '',
            note TEXT DEFAULT '',
            idno TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_people_phone ON people(phone);
        CREATE INDEX IF NOT EXISTS idx_people_name ON people(name);
        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL,
            kind TEXT,
            detail TEXT
        );
        CREATE TABLE IF NOT EXISTS trash(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL,
            kind TEXT,
            label TEXT,
            n INTEGER DEFAULT 0,
            checked_n INTEGER DEFAULT 0,
            payload TEXT DEFAULT '[]',
            restored_at REAL DEFAULT 0
        );
        """
    )
    cols = [r[1] for r in c.execute("PRAGMA table_info(people)")]
    if "idno" not in cols:
        c.execute("ALTER TABLE people ADD COLUMN idno TEXT DEFAULT ''")
    if "note" not in cols:
        c.execute("ALTER TABLE people ADD COLUMN note TEXT DEFAULT ''")
    c.commit()
    c.close()


def load_token():
    try:
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            t = f.read().strip()
            if t:
                return t
    except OSError:
        pass
    t = secrets.token_urlsafe(12)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(t)
    return t


def make_admin_qr_svg(url):
    """把管理看板地址生成 SVG 二维码；qrcode 未安装时抛 ImportError。"""
    import qrcode
    from qrcode.image.svg import SvgPathImage

    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(image_factory=SvgPathImage, fill_color="#14110f", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf)
    # SvgPathImage 只输出深色模块，不带背景矩形；补一层白底，避免深色容器把码衬黑。
    svg = buf.getvalue().decode("utf-8")
    svg = re.sub(
        r"(<svg[^>]*>)",
        r'\1<rect width="100%" height="100%" fill="#ffffff"/>',
        svg,
        count=1,
    )
    return svg.encode("utf-8")


# ---------------------------------------------------------------- 匹配逻辑

def parse_query(raw):
    q = norm_text(raw)
    if not q:
        return None
    if re.fullmatch(r"\d{11}", q):
        return ("phone", q)
    if re.fullmatch(r"\d{4}", q):
        return ("suffix", q)
    if re.fullmatch(r"\d{5,10}", q):
        return ("fragment", q)
    m = re.fullmatch(r"([^\d]+)(\d{4})", q)
    if m:
        return ("name_suffix", (m.group(1), m.group(2)))
    return ("name", q)


def person_public(row, full=False):
    d = {
        "id": row["id"],
        "name": row["name"] if full else mask_name(row["name"]),
        "grp": row["grp"] or "",
        "phone": mask_phone(row["phone"]),
    }
    return d


# ---------------------------------------------------------------- 名单文件解析

HEADER_ALIASES = {
    "name": ("姓名", "名字", "真实姓名", "name"),
    "phone": ("手机号", "手机号码", "手机", "电话", "联系电话", "phone", "tel"),
    "idno": ("身份证号", "身份证号码", "身份证", "证件号", "证件号码", "idno"),
    "grp": ("分类", "类别", "组别", "分组", "group", "grp"),
    "note": ("备注", "说明", "note", "remark"),
}
DEFAULT_COLUMNS = {"name": 0, "phone": 1, "idno": 2, "grp": 3, "note": 4}
MAX_IMPORT_ROWS = 5000
MAX_UPLOAD = 8 * 1024 * 1024

ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
ID_CHECK = "10X98765432"

NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def id_ok(s):
    if not re.fullmatch(r"\d{17}[0-9X]", s or ""):
        return False
    total = sum(int(s[i]) * ID_WEIGHTS[i] for i in range(17))
    return ID_CHECK[total % 11] == s[17]


def grp_key(g):
    """第N组按数字排，其余按名称排，未分类垫底。"""
    g = g or "未分类"
    m = re.fullmatch(r"第(\d+)组", g)
    if m:
        return (0, int(m.group(1)), g)
    if g == "未分类":
        return (2, 0, g)
    return (1, 0, g)


def _xlsx_first_sheet(z):
    target = ""
    try:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ET.ParseError):
        return "xl/worksheets/sheet1.xml"
    sheets = wb.find(NS_MAIN + "sheets")
    if sheets is not None:
        for sh in sheets:
            rid = sh.get(NS_REL + "id")
            if rid:
                for rel in rels:
                    if rel.get("Id") == rid:
                        target = rel.get("Target") or ""
                        break
            break
    if not target:
        return "xl/worksheets/sheet1.xml"
    if target.startswith("/"):
        return target[1:]
    if target.startswith("xl/"):
        return target
    return "xl/" + target


def _xlsx_shared(z):
    try:
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
    except (KeyError, ET.ParseError):
        return []
    return ["".join(t.text or "" for t in si.iter(NS_MAIN + "t")) for si in root]


def _col_index(ref):
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _xlsx_rows(data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("这个文件不是有效的 xlsx")
    shared = _xlsx_shared(z)
    try:
        root = ET.fromstring(z.read(_xlsx_first_sheet(z)))
    except KeyError:
        raise ValueError("xlsx 里没有找到工作表")
    rows = []
    for row in root.iter(NS_MAIN + "row"):
        cells = {}
        for c in row.findall(NS_MAIN + "c"):
            idx = _col_index(c.get("r"))
            t = c.get("t")
            if t == "inlineStr":
                node = c.find(NS_MAIN + "is")
                val = "" if node is None else "".join(x.text or "" for x in node.iter(NS_MAIN + "t"))
            else:
                v = c.find(NS_MAIN + "v")
                val = "" if v is None or v.text is None else v.text
                if t == "s":
                    try:
                        val = shared[int(val)]
                    except (ValueError, IndexError):
                        val = ""
            if val != "":
                cells[idx] = val
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return rows


def _decode(data):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _delimited_rows(data):
    text = _decode(data)
    sample = text[:4096]
    delim = ","
    if sample.count("\t") > sample.count(","):
        delim = "\t"
    elif sample.count(";") > sample.count(","):
        delim = ";"
    return list(csv.reader(io.StringIO(text), delimiter=delim))


def parse_table(fname, data):
    name = (fname or "").lower()
    if data[:2] == b"PK" or name.endswith(".xlsx") or name.endswith(".xlsm"):
        return _xlsx_rows(data)
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" or name.endswith(".xls"):
        raise ValueError("不支持旧版 .xls，请另存为 .xlsx 或 .csv")
    return _delimited_rows(data)


def _map_header(cells):
    m = {}
    for i, raw in enumerate(cells):
        h = norm_text(raw).lower()
        if not h:
            continue
        for field, aliases in HEADER_ALIASES.items():
            if field in m:
                continue
            for a in aliases:
                if h == a or a in h:
                    m[field] = i
                    break
    if "note" not in m:
        # 表头里只有「邮箱」没有「备注」时，邮箱列落到备注，别丢
        for i, raw in enumerate(cells):
            if norm_text(raw).lower() in EMAIL_HEADERS:
                m["note"] = i
                break
    return m if "name" in m else {}


def table_to_records(rows):
    rows = [["" if c is None else str(c) for c in r] for r in rows]
    rows = [r for r in rows if any(norm_text(c) for c in r)]
    if not rows:
        raise ValueError("文件里没有数据")
    cols, head = {}, -1
    for i in range(min(3, len(rows))):
        m = _map_header(rows[i])
        if m:
            cols, head = m, i
            break
    if cols:
        mode = "按表头识别列"
    else:
        cols = dict(DEFAULT_COLUMNS)
        mode = "没找到表头，按 姓名、手机号、身份证号、分类、备注 的顺序读取"
    body = rows[head + 1:] if head >= 0 else rows
    offset = head + 2 if head >= 0 else 1
    recs = []
    for i, r in enumerate(body):
        def pick(field):
            idx = cols.get(field)
            if idx is None or idx >= len(r):
                return ""
            return norm_text(r[idx])
        rec = {
            "row": offset + i,
            "name": pick("name")[:40],
            "phone": re.sub(r"\D", "", pick("phone"))[:20],
            "idno": pick("idno").upper(),
            "grp": pick("grp")[:40],
            "note": pick("note")[:80],
        }
        if not rec["name"] and not rec["idno"]:
            continue
        recs.append(rec)
    return recs, mode


def import_records(conn, recs):
    added = updated = skipped = 0
    errors = []
    with _write_lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for r in recs:
                nm, idno = r["name"], r["idno"]
                if not nm:
                    skipped += 1
                    errors.append({"row": r["row"], "name": "", "reason": "姓名为空"})
                    continue
                if not idno:
                    skipped += 1
                    errors.append({"row": r["row"], "name": nm, "reason": "缺身份证号"})
                    continue
                if not id_ok(idno):
                    skipped += 1
                    errors.append({"row": r["row"], "name": nm, "reason": "身份证号位数或校验位不对"})
                    continue
                hit = conn.execute("SELECT id FROM people WHERE idno=?", (idno,)).fetchone()
                if hit is None and r["phone"]:
                    cand = conn.execute(
                        "SELECT id, idno FROM people WHERE phone=? ORDER BY id LIMIT 1", (r["phone"],)
                    ).fetchone()
                    if cand is not None and not (cand["idno"] or "").strip():
                        hit = cand
                if hit is not None:
                    conn.execute(
                        "UPDATE people SET name=?, phone=?, grp=?, note=?, idno=? WHERE id=?",
                        (nm, r["phone"], r["grp"] or "未分类", r["note"], idno, hit["id"]),
                    )
                    updated += 1
                else:
                    conn.execute(
                        "INSERT INTO people(name, phone, grp, note, idno) VALUES(?,?,?,?,?)",
                        (nm, r["phone"], r["grp"] or "未分类", r["note"], idno),
                    )
                    added += 1
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return {"added": added, "updated": updated, "skipped": skipped, "errors": errors[:200]}


def person_detail(row):
    """确认页展示用：完整姓名 + 组别 + 尾号 + 签到状态。"""
    return {
        "id": row["id"],
        "name": row["name"],
        "grp": row["grp"] or "",
        "phone": mask_phone(row["phone"]),
        "checked": bool(row["checked_at"]),
        "ts": fmt_hms(row["checked_at"]),
    }


def search_people(conn, raw, limit=MAX_CANDIDATES):
    parsed = parse_query(raw)
    if not parsed:
        return []
    kind, val = parsed
    if kind == "phone":
        rows = conn.execute("SELECT * FROM people WHERE phone=? LIMIT ?", (val, limit)).fetchall()
    elif kind == "suffix":
        rows = conn.execute(
            "SELECT * FROM people WHERE phone LIKE ? ORDER BY id LIMIT ?", ("%" + val, limit)
        ).fetchall()
    elif kind == "fragment":
        rows = conn.execute(
            "SELECT * FROM people WHERE phone LIKE ? ORDER BY id LIMIT ?", ("%" + val, limit)
        ).fetchall()
    elif kind == "name_suffix":
        name, sfx = val
        rows = conn.execute(
            "SELECT * FROM people WHERE name=? AND phone LIKE ? LIMIT ?",
            (name, "%" + sfx, limit),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM people WHERE name=? LIMIT ?", (val, limit)).fetchall()
        if not rows and len(val) >= 2:
            frag = val.replace("%", "").replace("_", "")
            if frag:
                rows = conn.execute(
                    "SELECT * FROM people WHERE name LIKE ? ORDER BY id LIMIT ?",
                    ("%" + frag + "%", limit),
                ).fetchall()
    return rows


def do_checkin(conn, pid, method):
    """返回 (status, payload)。status: ok / already / missing"""
    with _write_lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
            if row is None:
                conn.execute("ROLLBACK")
                return "missing", {}
            if row["checked_at"]:
                total, checked = counters(conn)
                conn.execute("COMMIT")
                return "already", {
                    "id": row["id"],
                    "name": row["name"],
                    "grp": row["grp"] or "",
                    "idno": row["idno"] or "",
                    "ts": fmt_hms(row["checked_at"]),
                    "order": 0,
                    "total": total,
                    "checked": checked,
                }
            ts = now_ts()
            conn.execute(
                "UPDATE people SET checked_at=?, method=? WHERE id=?", (ts, method, pid)
            )
            total, checked = counters(conn)
            conn.execute(
                "INSERT INTO events(ts,kind,detail) VALUES(?,?,?)",
                (ts, "checkin", "%s|%s|%s" % (row["name"], row["phone"], method)),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return "ok", {
        "id": row["id"],
        "name": row["name"],
        "grp": row["grp"] or "",
        "idno": row["idno"] or "",
        "ts": fmt_hms(ts),
        "order": checked,
        "total": total,
        "checked": checked,
    }


def counters(conn):
    total = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
    checked = conn.execute("SELECT COUNT(*) FROM people WHERE checked_at>0").fetchone()[0]
    return total, checked


# ---------------------------------------------------------------- 批量粘贴

BULK_MAX = 500


def split_cells(line):
    """把一行拆成若干格：优先 Tab，其次逗号类，再退回连续空格/单空格。"""
    t = line.replace("\u3000", " ").strip()
    if "\t" in t:
        parts = t.split("\t")
    elif re.search(r"[,，、;；|:：]", t):
        parts = re.split(r"[,，、;；|:：]", t)
    else:
        parts = re.split(r"\s{2,}", t)
        if len(parts) == 1:
            parts = t.split(" ")
    cells = [re.sub(r"\s+", " ", p).strip() for p in parts if p.strip()]
    out = []
    for c in cells:
        out.extend(_expand_cell(c))
    return out


TEXT_TRIM = " \u3000:：,，、;；/|"


def _expand_cell(cell):
    """把「张三13800138001李四13800138002」这种连写的名字/号码拆成多格。
    号码优先认校验通过的 18 位身份证，其次认 1[3-9] 开头的 11 位手机号。"""
    c = cell.strip()
    if not re.search(r"\d{6,}", c):
        return [c]
    tokens, buf, i, n = [], "", 0, len(c)
    while i < n:
        if not c[i].isdigit():
            buf += c[i]
            i += 1
            continue
        j = i
        while j < n and (c[j].isdigit() or (c[j] in "Xx" and j - i == 17)):
            j += 1
        run = c[i:j]
        if len(run) >= 18 and id_ok(run[:18]):
            if buf.strip(TEXT_TRIM):
                tokens.append(buf.strip(TEXT_TRIM))
            tokens.append(run[:18])
            buf = ""
            i += 18
            continue
        m = re.match(r"1[3-9]\d{9}", run)
        if m and c[j:j + 1] != "@" and c[i - 1:i] != "@":
            # 紧挨 @ 的（13912345678@qq.com、a@13912345678.com）是邮箱，别拆成手机号
            if buf.strip(TEXT_TRIM):
                tokens.append(buf.strip(TEXT_TRIM))
            tokens.append(m.group(0))
            buf = ""
            i += 11
            continue
        buf += c[i]
        i += 1
    if buf.strip(TEXT_TRIM):
        tokens.append(buf.strip(TEXT_TRIM))
    return tokens or [c]


FIELD_LABELS = {
    "姓名", "名字", "真实姓名", "手机", "手机号", "手机号码", "电话", "联系电话",
    "身份证", "身份证号", "身份证号码", "证件号", "证件", "分类", "类别", "组别",
    "分组", "备注", "说明", "邮箱", "邮箱地址", "电子邮箱", "电子邮件", "电子邮件地址",
    "邮件", "邮件地址", "email", "e-mail",
}

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+$")
EMAIL_HEADERS = {
    "邮箱", "邮箱地址", "电子邮箱", "电子邮件", "电子邮件地址",
    "邮件", "邮件地址", "email", "e-mail",
}
EMAIL_TRIM = " \t\u3000。，,；;、：:（）()【】[]<>《》\"'“”‘’"


_EMAIL_COMMENT_RE = re.compile(r"\s*[（(][^（）()]*[）)]\s*$")


def _email_core(c):
    """邮箱格 NFKC 归一，去掉尾随括号说明和首尾标点/括号
    （容忍「a@b.com。」「（a@b.com）」「a@b.com（常用）」、全角邮箱）。"""
    s = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", c or "")).strip()
    s = s.rstrip(" \t。，,；;、").strip()
    m = _EMAIL_COMMENT_RE.search(s)
    if m and s[:m.start()].strip():
        s = s[:m.start()].strip()
    return s.strip(EMAIL_TRIM).strip()


EMAILISH_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*$")
# 本地部分允许中文/符号（张三@qq.com、a/b@b.com），但域名必须带点 → 「节目组@2026」不算
EMAILISH_LOOSE_RE = re.compile(r"^[^@\s]*@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+$")


def _email_token_ok(t):
    if EMAILISH_RE.match(t) or EMAILISH_LOOSE_RE.match(t):
        return True
    return len(t) > 1 and t.endswith("@") and "@" not in t[:-1]  # 写坏的「abc@」也不算分类


_EMAIL_SPLIT_RE = re.compile(r"[\s,;、]+")


def _emailish_token(t):
    """单个 token 是不是邮箱；容忍尾随括号说明，以及「a@b.com/c@d.com」这种 / 连写。"""
    t = _email_core(t)
    if not t:
        return False
    if _email_token_ok(t):
        return True
    if "/" in t and t.count("@") > 1:
        parts = [p for p in t.split("/") if p]
        return len(parts) > 1 and all(_email_token_ok(p) for p in parts)
    return False


def _is_emailish(c):
    """像邮箱的格子：标准邮箱、无点域名（abc@localhost）、多个邮箱（空格/逗号/分号/顿号/斜杠分隔）、
    首个邮箱后跟备注（a@b.com 常用）；带 @ 的中文分类名（节目组@2026、现场@节目组）不算。"""
    core = _email_core(c)
    if not core:
        return False
    toks = [t for t in _EMAIL_SPLIT_RE.split(core) if t]
    if not toks:
        return False
    if all(_emailish_token(t) for t in toks):
        return True
    return _emailish_token(toks[0])  # 第一个是邮箱，后面是备注

GROUP_WORDS = {"观众", "嘉宾", "工作人员", "媒体", "粉丝团", "赞花团", "未分类", "普通观众"}
GROUP_RE = re.compile(r"^(第)?[\d零一二三四五六七八九十百]+[组团队班排]$")
GROUP_SUFFIX_RE = re.compile(r"^.{1,10}[组团队班排]$")


def _looks_group(c):
    c = (c or "").strip()
    return c in GROUP_WORDS or bool(GROUP_RE.match(c)) or bool(GROUP_SUFFIX_RE.match(c))


def _match_known(cell, known):
    """整格命中名单里已有的分类名（自由文本也能认）。"""
    c = (cell or "").strip()
    c = re.sub(r"[（(][^）)]*[）)]\s*$", "", c).strip()
    c = c.strip("【】[]（）()：: ")
    return known.get(norm_text(c), "")


def _group_of(cell):
    """把一个格子当分类名看：去掉括号里的备注、【】和首尾冒号后，像分类就返回分类名。"""
    c = (cell or "").strip()
    c = re.sub(r"[（(][^）)]*[）)]\s*$", "", c).strip()
    c = c.strip("【】[]（）()：: ")
    return c if _looks_group(c) else ""


def _segment_line(cells):
    """一行里有多个人时，按手机号/身份证号切开；切不开返回 None。"""
    kinds = [_cell_kind(c) for c in cells]
    phones = [i for i, k in enumerate(kinds) if k == "phone"]
    anchors = phones or [i for i, k in enumerate(kinds) if k == "idno"]
    if not anchors:
        return None

    name_at, taken = {}, set()
    for a in anchors:
        j = a - 1
        while j >= 0:
            if j in taken or kinds[j] != "text" or _looks_group(cells[j]):
                j -= 1
                continue
            break
        if j >= 0 and kinds[j] == "text" and not _looks_group(cells[j]):
            name_at[a] = j
            taken.add(j)
        else:
            name_at[a] = None

    order = sorted(anchors, key=lambda a: name_at[a] if name_at[a] is not None else a)
    starts = [name_at[a] if name_at[a] is not None else a for a in order]
    recs = []
    for idx, a in enumerate(order):
        start = starts[idx]
        end = starts[idx + 1] if idx + 1 < len(starts) else len(cells)
        rec = {"name": "", "phone": "", "idno": "", "grp": "", "note": ""}
        if name_at[a] is not None:
            rec["name"] = cells[name_at[a]]
        if kinds[a] == "phone":
            rec["phone"] = norm_text(cells[a])
        else:
            rec["idno"] = norm_text(cells[a]).upper()
        skip = {a}
        if name_at[a] is not None:
            skip.add(name_at[a])
        spans = [(start, end)]
        if idx == 0 and start > 0:
            spans.insert(0, (0, start))  # 行首、第一个名字之前（通常是分类）
        for lo, hi in spans:
            for i in range(lo, hi):
                if i in skip:
                    continue
                if kinds[i] == "idno" and not rec["idno"]:
                    rec["idno"] = norm_text(cells[i]).upper()
                elif kinds[i] == "email":
                    # 邮箱地址不是分类；没有备注时放进备注
                    if not rec["note"]:
                        rec["note"] = _email_core(cells[i])[:80]
                elif kinds[i] == "text":
                    if _is_emailish(cells[i]):
                        # 没被识别成 email 的带 @ 写法（尾标点、多个邮箱等）也不能当分类
                        if not rec["note"]:
                            rec["note"] = _email_core(cells[i])[:80]
                    elif not rec["grp"]:
                        rec["grp"] = cells[i]
                    elif not rec["note"]:
                        rec["note"] = cells[i]
        recs.append(rec)
    return recs


def _cell_kind(c):
    c = norm_text(c)
    if re.fullmatch(r"1\d{10}", c):
        return "phone"
    if re.fullmatch(r"\d{17}[\dXx]", c):
        return "idno"
    if _is_emailish(c):
        return "email"
    return "text"


EMAIL_LABEL_PREFIX_RE = re.compile(r"^\s*([^\s:：]{1,10})\s*[:：]\s*(.+?)\s*$")


def _drop_field_labels(cells):
    """去掉「手机号」「邮箱」这类字段名；粘在分类后面的「邮箱」（如「节目组同事 邮箱」）也剥掉。
    Tab 里「邮箱：a@b.com」这种标签和值粘在一格的先拆成标签格+值格；
    「邮件」「邮箱」作姓名（在行首、且下一格是号码或整行没有邮箱）时不当标签剥。
    只在格首/格尾剥邮箱标签，不动「家长 电话」「邮箱 备用说明」这种正常文本。"""
    expanded, label_at = [], set()
    for c in cells:
        m = EMAIL_LABEL_PREFIX_RE.match(c)
        if m and norm_text(m.group(1)).lower() in EMAIL_HEADERS:
            label_at.add(len(expanded))
            expanded.append(norm_text(m.group(1)))
            expanded.append(m.group(2).strip())
        else:
            expanded.append(c)
    has_email = any(_is_emailish(c) for c in expanded)
    keep = []
    for idx, c in enumerate(expanded):
        lc = norm_text(c).lower()
        if lc in FIELD_LABELS:
            keep_name = (lc in EMAIL_HEADERS and idx == 0 and idx not in label_at
                         and (not has_email
                              or (len(expanded) > 1 and _cell_kind(expanded[1]) in ("idno", "phone"))))
            if not keep_name:
                continue
        parts = c.split()
        while len(parts) > 1 and norm_text(parts[-1]).lower() in EMAIL_HEADERS:
            parts.pop()
        if (len(parts) > 1 and norm_text(parts[0]).lower() in EMAIL_HEADERS
                and _is_emailish(" ".join(parts[1:]))):
            parts.pop(0)  # 「邮箱 a@b.com」这种空格写法的标签
        c2 = " ".join(parts).strip()
        if c2:
            keep.append(c2)
    return keep or cells


def parse_people_text(text, known_groups=None):
    """自由文本 → 记录列表。认表头，也认「姓名 手机号 分类 备注」这种裸行；
    一行里挤了多个「姓名+号码」的，按号码锚点自动切成多条。
    known_groups 是名单里已有的分类，用来认「MIXU活动优秀参与者」这种自由文本标题。"""
    known = {}
    for g in known_groups or []:
        g = (g or "").strip()
        if g:
            known[norm_text(g)] = g
    lines = text.splitlines()
    has_phone = [bool(re.search(r"1[3-9]\d{9}", ln)) for ln in lines]
    header, start = None, 0
    for i in range(min(3, len(lines))):
        cells = split_cells(lines[i])
        if len(cells) >= 2:
            m = _map_header(cells)
            if len(m) >= 2:
                header, start = m, i + 1
                break
    recs = []
    current_grp = ""
    for i, raw in enumerate(lines):
        if i < start:
            continue
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cells = split_cells(line)
        if not cells:
            continue
        if len(cells) > 1:
            cells = _drop_field_labels(cells)
        if not header and len(cells) == 1 and recs:
            # 「张三 13800138001」下一行只写身份证号这种，挂到上一个人身上
            kind = _cell_kind(cells[0])
            prev = recs[-1]
            if kind == "phone" and not prev["phone"]:
                prev["phone"] = norm_text(cells[0])[:20]
                continue
            if kind == "idno" and not prev["idno"]:
                prev["idno"] = norm_text(cells[0]).upper()
                continue
        if not header and len(cells) == 1:
            cell = cells[0]
            gh = _group_of(cell) or _match_known(cell, known)
            if not gh and line.rstrip().endswith((":", "：")):
                gh = cell.strip("【】[]（）()：: ")
            if not gh and len(cell) >= 5:
                # 单独一行、超过 5 个字、下一行带手机号的，多半是分类标题
                for j in range(i + 1, len(lines)):
                    if lines[j].strip():
                        if has_phone[j]:
                            gh = cell.strip("【】[]（）()：: ")
                        break
            if gh:  # 单独一行的分类标题，下面的人默认归到这类
                current_grp = gh
                continue
        if header:
            def pick(field):
                idx = header.get(field)
                if idx is None or idx >= len(cells):
                    return ""
                return norm_text(cells[idx])

            pieces = [
                {
                    "name": pick("name")[:40],
                    "phone": re.sub(r"\D", "", pick("phone"))[:20],
                    "idno": pick("idno").upper(),
                    "grp": pick("grp")[:40],
                    "note": pick("note")[:80],
                }
            ]
        else:
            kinds = [_cell_kind(c) for c in cells]
            pieces = _segment_line(cells)
            if pieces is None and "、" in line and len(cells) >= 2 and all(
                k == "text" for k in kinds
            ):
                # 「张三、李四、王五」这种只有名字的列表
                pieces = [
                    {"name": c, "phone": "", "idno": "", "grp": "", "note": ""}
                    for c in cells
                    if not _looks_group(c)
                ]
            if not pieces:
                phone = next((c for c, k in zip(cells, kinds) if k == "phone"), "")
                idno = next((c for c, k in zip(cells, kinds) if k == "idno"), "")
                email = next((c for c, k in zip(cells, kinds) if k == "email"), "")
                texts = [c for c, k in zip(cells, kinds) if k == "text"]
                pieces = [
                    {
                        "name": (texts[0] if texts else "")[:40],
                        "phone": norm_text(phone)[:20],
                        "idno": norm_text(idno).upper(),
                        "grp": (texts[1] if len(texts) > 1 else "")[:40],
                        "note": (texts[2] if len(texts) > 2 else _email_core(email))[:80],
                    }
                ]
            # 一行里只出现一个分类词时，把它套给这一行所有没分类的人
            line_groups = [g for g in ((_group_of(c) or _match_known(c, known)) for c in cells) if g]
            if len(line_groups) == 1:
                for rec in pieces:
                    if not rec["grp"]:
                        rec["grp"] = line_groups[0]
                current_grp = line_groups[0]
            if current_grp:
                for rec in pieces:
                    if not rec["grp"]:
                        rec["grp"] = current_grp
        for rec in pieces:
            rec["line"] = i + 1
            recs.append(rec)
            if len(recs) >= BULK_MAX:
                break
        if len(recs) >= BULK_MAX:
            break
    return recs


def annotate_bulk(conn, recs):
    """标出每条能不能加：缺字段 / 校验不过 / 库里已有 / 本次重复。"""
    seen = set()
    out = []
    for r in recs:
        name, phone, idno = r["name"], r["phone"], r["idno"]
        reason = ""
        if not name:
            reason = "缺姓名"
        elif re.fullmatch(r"\d+", name):
            reason = "姓名不像人名"
        elif phone and not re.fullmatch(r"\d{11}", phone):
            reason = "手机号不是 11 位"
        elif idno and not id_ok(idno):
            reason = "身份证校验不过"
        key = ("idno", idno) if idno else (("phone", name + "|" + phone) if phone else None)
        if not reason:
            dup = None
            if idno:
                dup = conn.execute(
                    "SELECT id FROM people WHERE idno=? LIMIT 1", (idno,)
                ).fetchone()
            if dup is None and phone:
                dup = conn.execute(
                    "SELECT id FROM people WHERE name=? AND phone=? LIMIT 1", (name, phone)
                ).fetchone()
            if dup is not None:
                reason = "名单里已有"
        if not reason and key and key in seen:
            reason = "本次重复"
        if key:
            seen.add(key)
        r["ok"] = not reason
        r["reason"] = reason
        out.append(r)
    return out


def bulk_insert(conn, rows):
    """批量入库，返回 (added, skipped)。重复与不合法的跳过，不中断整批。"""
    added, skipped = 0, []
    seen = set()
    with _write_lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for r in rows:
                name = norm_text(r.get("name", ""))[:40]
                phone = re.sub(r"\D", "", str(r.get("phone") or ""))[:20]
                idno = norm_text(r.get("idno", "")).upper()
                grp = norm_text(r.get("grp", ""))[:40] or "未分类"
                note = norm_text(r.get("note", ""))[:80]
                reason = ""
                if not name:
                    reason = "缺姓名"
                elif re.fullmatch(r"\d+", name):
                    reason = "姓名不像人名"
                elif phone and not re.fullmatch(r"\d{11}", phone):
                    reason = "手机号不是 11 位"
                elif idno and not id_ok(idno):
                    reason = "身份证校验不过"
                key = ("idno", idno) if idno else (
                    ("phone", name + "|" + phone) if phone else None
                )
                if not reason and key and key in seen:
                    reason = "本次重复"
                if not reason:
                    dup = None
                    if idno:
                        dup = conn.execute(
                            "SELECT id FROM people WHERE idno=? LIMIT 1", (idno,)
                        ).fetchone()
                    if dup is None and phone:
                        dup = conn.execute(
                            "SELECT id FROM people WHERE name=? AND phone=? LIMIT 1",
                            (name, phone),
                        ).fetchone()
                    if dup is not None:
                        reason = "名单里已有"
                if reason:
                    skipped.append({"name": name, "reason": reason})
                    continue
                conn.execute(
                    "INSERT INTO people(name, phone, grp, note, idno) VALUES(?,?,?,?,?)",
                    (name, phone, grp, note, idno),
                )
                added += 1
                if key:
                    seen.add(key)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return added, skipped


# ---------------------------------------------------------- 场记云同步

def sl_token():
    """同步码：首次调用时生成并落盘，之后固定不变。"""
    try:
        with open(SL_TOKEN_FILE, "r", encoding="utf-8") as f:
            tok = f.read().strip()
            if tok:
                return tok
    except OSError:
        pass
    os.makedirs(DATA_DIR, exist_ok=True)
    tok = secrets.token_urlsafe(9)
    try:
        fd = os.open(SL_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(tok)
    except FileExistsError:
        with open(SL_TOKEN_FILE, "r", encoding="utf-8") as f:
            tok = f.read().strip()
    return tok


def sl_load():
    try:
        with open(SL_STATE, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    doc["rev"] = int(doc.get("rev") or 0)
    if not isinstance(doc.get("projects"), dict):
        doc["projects"] = {}
    if not isinstance(doc.get("deleted"), dict):
        doc["deleted"] = {}
    doc["updatedAt"] = int(doc.get("updatedAt") or 0)
    return doc


def sl_write(doc):
    os.makedirs(SL_DIR, exist_ok=True)
    day = datetime.now(CST).strftime("%Y%m%d")
    bak = os.path.join(SL_DIR, "state-%s.json" % day)
    if os.path.exists(SL_STATE) and not os.path.exists(bak):
        try:
            shutil.copy2(SL_STATE, bak)
        except OSError:
            pass
    tmp = SL_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, SL_STATE)


def sl_merge(doc, projects, deleted):
    """按项目逐条合并：updatedAt 大的赢；删除用墓碑，墓碑之后不再复活。"""
    now = int(time.time() * 1000)
    projs = doc["projects"]
    dels = doc["deleted"]
    for p in projects or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "")[:64]
        if not pid:
            continue
        ts = int(p.get("updatedAt") or 0)
        cur = projs.get(pid)
        if cur is None or ts >= int((cur or {}).get("updatedAt") or 0):
            projs[pid] = p
    for t in deleted or []:
        if not isinstance(t, dict):
            continue
        pid = str(t.get("id") or "")[:64]
        if not pid:
            continue
        at = int(t.get("at") or 0)
        if at > int(dels.get(pid) or 0):
            dels[pid] = at
        cur = projs.get(pid)
        if cur is None or at >= int((cur or {}).get("updatedAt") or 0):
            projs.pop(pid, None)
    for pid, at in list(dels.items()):
        if now - int(at or 0) > SL_MAX_AGE_MS or len(dels) > 500:
            dels.pop(pid, None)
    doc["rev"] = int(doc.get("rev") or 0) + 1
    doc["updatedAt"] = now
    return doc


def sl_payload(doc):
    projs = [p for pid, p in doc["projects"].items() if pid not in doc["deleted"]]
    projs.sort(key=lambda p: int(p.get("createdAt") or 0))
    dels = [{"id": k, "at": v} for k, v in doc["deleted"].items()]
    return {
        "ok": True,
        "rev": doc["rev"],
        "updatedAt": doc["updatedAt"],
        "projects": projs,
        "deleted": dels,
        "serverTime": int(time.time() * 1000),
    }


def sl_auth(key):
    tok = sl_token()
    return bool(key) and secrets.compare_digest(str(key), tok)


# ---------------------------------------------------------------- HTTP

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256


class Handler(BaseHTTPRequestHandler):
    server_version = "CheckinH5/1.0"
    protocol_version = "HTTP/1.1"
    db_path = DB_PATH
    token = ""
    rate_limit = 600
    prefix = ""

    # -- 输出 --------------------------------------------------------
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _err(self, msg, code=400):
        self._json({"status": "error", "message": msg}, code)

    def _static(self, name, ctype):
        path = os.path.join(STATIC_DIR, name)
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return self._err("not found", 404)
        self._send(200, data, ctype)

    # -- 请求体 ------------------------------------------------------
    def _body(self, max_bytes=None):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        limit = int(max_bytes or 64 * 1024)
        if length <= 0 or length > limit:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _upload(self):
        """解析 multipart 上传，返回 (表单字段, 文件名, 字节, 错误)。"""
        ctype = self.headers.get("Content-Type") or ""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}, "", b"", "没有收到文件"
        if length > MAX_UPLOAD:
            return {}, "", b"", "文件超过 8MB"
        if "multipart/form-data" not in ctype:
            return {}, "", b"", "上传格式不对"
        chunks, remaining = [], length
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        try:
            msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(
                b"Content-Type: " + ctype.encode("utf-8") + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw
            )
        except Exception:
            return {}, "", b"", "上传内容解析失败"
        fields, fname, data = {}, "", b""
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition") or ""
            if not name:
                continue
            if part.get_filename() is not None:
                fname = part.get_filename()
                data = part.get_payload(decode=True) or b""
            else:
                fields[name] = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if not fname:
            return fields, "", b"", "没找到文件"
        return fields, fname, data, ""

    def _client_ip(self):
        fwd = self.headers.get("X-Forwarded-For")
        if fwd:
            return fwd.split(",")[0].strip()
        return self.client_address[0]

    def _rate_ok(self, limit=None, window=60):
        limit = limit or self.rate_limit
        if limit <= 0:
            return True
        ip = self._client_ip()
        t = now_ts()
        with _rate_lock:
            arr = _rate.setdefault(ip, [])
            arr[:] = [x for x in arr if t - x < window]
            if len(arr) >= limit:
                return False
            arr.append(t)
        return True

    def _auth(self, qs):
        t = (qs.get("t") or [""])[0]
        if not t:
            t = self.headers.get("X-Token") or ""
        return bool(t) and secrets.compare_digest(t, self.token)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (fmt % args, self._client_ip()))

    # -- 路由 --------------------------------------------------------
    def _norm_path(self):
        """把可选的部署前缀（如 /checkin）剥掉，未配置前缀时原样返回。"""
        p = urlparse(self.path).path
        pre = (self.prefix or "").rstrip("/")
        if pre and (p == pre or p.startswith(pre + "/")):
            p = p[len(pre):] or "/"
        return p.rstrip("/") or "/"

    def do_GET(self):
        parsed = urlparse(self.path)
        pre = (self.prefix or "").rstrip("/")
        if pre and parsed.path == pre:
            loc = pre + "/" + (("?" + parsed.query) if parsed.query else "")
            return self._send(301, b"", "text/plain; charset=utf-8", {"Location": loc})
        path = self._norm_path()
        qs = parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            return self._static("index.html", "text/html; charset=utf-8")
        if path == "/admin":
            return self._static("admin.html", "text/html; charset=utf-8")
        if path == "/healthz":
            return self._send(200, "ok", "text/plain; charset=utf-8")
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")

        if path.startswith("/img/"):
            name = path[len("/img/"):]
            if "/" in name or ".." in name or name.startswith("."):
                return self._err("not found", 404)
            ctype = {
                "jpg": "image/jpeg",
                "jpeg": "image/jpeg",
                "png": "image/png",
                "webp": "image/webp",
            }.get(name.rsplit(".", 1)[-1].lower())
            if not ctype:
                return self._err("not found", 404)
            return self._static(os.path.join("img", name), ctype)

        if path == "/api/stats":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            return self._json(self.stats())
        if path == "/api/admin/list":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            q = (qs.get("q") or [""])[0]
            status = (qs.get("status") or [""])[0]
            grp = (qs.get("grp") or qs.get("cat") or [""])[0]
            return self._json(self.admin_list(q, status, grp))
        if path == "/api/admin/trash":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            return self._json(self.trash_list())
        if path == "/api/admin/qr.svg":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            # 二维码必须编码当前 token，且只返回给已鉴权的看板页面。
            # 浏览器传入 location.origin（不含 token），服务端再拼上管理端地址与当前 token。
            origin = (qs.get("o") or [""])[0].strip().rstrip("/")
            if not re.match(r"^https?://[A-Za-z0-9.\-:\[\]]+$", origin):
                origin = ""
            if not origin:
                proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
                if proto not in ("http", "https"):
                    proto = "http"
                host = self.headers.get("Host") or ("127.0.0.1:%d" % self.server.server_port)
                origin = proto + "://" + host
            url = origin + (self.prefix or "").rstrip("/") + "/admin?t=" + quote(self.token, safe="")
            try:
                svg = make_admin_qr_svg(url)
            except ImportError:
                return self._json(
                    {"status": "error", "message": "管理端二维码需要可选依赖 qrcode，请先 pip install qrcode"},
                    503,
                )
            except Exception:
                return self._json({"status": "error", "message": "二维码生成失败"}, 500)
            return self._send(200, svg, "image/svg+xml; charset=utf-8")
        if path == "/api/export":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            return self.export_csv(
                (qs.get("grp") or qs.get("cat") or [""])[0], (qs.get("status") or [""])[0]
            )
        if path == "/api/sl/pull":
            if not sl_auth((qs.get("k") or [""])[0]):
                return self._err("unauthorized", 401)
            with _sl_lock:
                doc = sl_load()
            return self._json(sl_payload(doc))

        return self._err("not found", 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = self._norm_path()
        qs = parse_qs(parsed.query)
        # 上传接口的原始字节要留给 _upload() 读，不能被 JSON 解析吃掉
        body = {} if path == "/api/admin/import" else self._body(
            4 * 1024 * 1024 if path == "/api/sl/sync" else None
        )

        if not self._rate_ok():
            return self._err("请求过于频繁，请稍候再试", 429)

        if path == "/api/sl/sync":
            if not sl_auth(body.get("k")):
                return self._err("unauthorized", 401)
            projects = body.get("projects")
            deleted = body.get("deleted")
            if not isinstance(projects, list) or not isinstance(deleted, list):
                return self._err("bad payload", 400)
            with _sl_lock:
                doc = sl_load()
                sl_merge(doc, projects, deleted)
                sl_write(doc)
                payload = sl_payload(doc)
            return self._json(payload)

        if path == "/api/search":
            q = body.get("q", "")
            conn = connect(self.db_path)
            try:
                rows = search_people(conn, q)
                if not rows:
                    return self._json({"status": "none"})
                if len(rows) == 1:
                    return self._json({"status": "found", "person": person_detail(rows[0])})
                return self._json(
                    {"status": "many", "candidates": [person_public(r) for r in rows]}
                )
            finally:
                conn.close()

        if path == "/api/person":
            pid = body.get("id")
            q = body.get("q", "")
            conn = connect(self.db_path)
            try:
                ids = set(r["id"] for r in search_people(conn, q))
                if pid not in ids:
                    return self._err("不在名单内", 404)
                row = conn.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
                if row is None:
                    return self._err("不在名单内", 404)
                return self._json({"status": "found", "person": person_detail(row)})
            finally:
                conn.close()

        if path == "/api/checkin":
            pid = body.get("id")
            q = body.get("q", "")
            conn = connect(self.db_path)
            try:
                allowed = set(r["id"] for r in search_people(conn, q)) if q else set()
                if pid not in allowed:
                    return self._err("请先按姓名或手机号查询再签到", 403)
                st, payload = do_checkin(conn, pid, "self")
                if st == "missing":
                    return self._err("不在名单内", 404)
                payload["status"] = st
                return self._json(payload)
            finally:
                conn.close()

        if path == "/api/admin/checkin":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            pid = body.get("id")
            conn = connect(self.db_path)
            try:
                st, payload = do_checkin(conn, pid, "staff")
                if st == "missing":
                    return self._err("不在名单内", 404)
                payload["status"] = st
                return self._json(payload)
            finally:
                conn.close()

        if path == "/api/admin/uncheck":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            pid = body.get("id")
            with _write_lock:
                conn = connect(self.db_path)
                try:
                    row = conn.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
                    if row is None:
                        return self._err("不在名单内", 404)
                    if not row["checked_at"]:
                        total, checked = counters(conn)
                        return self._json(
                            {"status": "ok", "name": row["name"], "already": True,
                             "total": total, "checked": checked}
                        )
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("UPDATE people SET checked_at=0, method='' WHERE id=?", (pid,))
                    conn.execute(
                        "INSERT INTO events(ts,kind,detail) VALUES(?,?,?)",
                        (now_ts(), "uncheck", "%s|%s" % (row["name"], row["phone"])),
                    )
                    conn.execute("COMMIT")
                    total, checked = counters(conn)
                finally:
                    conn.close()
            return self._json(
                {"status": "ok", "id": pid, "name": row["name"],
                 "total": total, "checked": checked}
            )

        if path == "/api/admin/import":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            fields, fname, data, err = self._upload()
            if err:
                return self._err(err, 400)
            try:
                recs, mode = table_to_records(parse_table(fname, data))
            except ValueError as exc:
                return self._err(str(exc), 400)
            if not recs:
                return self._err("文件里没有可导入的行", 400)
            if len(recs) > MAX_IMPORT_ROWS:
                return self._err("一次最多导入 %d 行" % MAX_IMPORT_ROWS, 400)
            clear = str(fields.get("clear") or "") in ("1", "true", "on")
            cleared = 0
            conn = connect(self.db_path)
            try:
                if clear:
                    with _write_lock:
                        cleared = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute("DELETE FROM people")
                        conn.execute("COMMIT")
                res = import_records(conn, recs)
                total, checked = counters(conn)
            finally:
                conn.close()
            log_event(
                self.db_path,
                "import",
                "%s|added=%d|updated=%d|skipped=%d|cleared=%d"
                % (fname, res["added"], res["updated"], res["skipped"], cleared),
            )
            res.update(
                {
                    "status": "ok",
                    "file": fname,
                    "mode": mode,
                    "cleared": cleared,
                    "total": total,
                    "checked": checked,
                }
            )
            return self._json(res)

        if path == "/api/admin/update":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            try:
                pid = int(body.get("id"))
            except (TypeError, ValueError):
                return self._err("缺少 id", 400)
            grp = norm_text(body.get("grp", ""))[:40] or "未分类"
            conn = connect(self.db_path)
            try:
                row = conn.execute("SELECT name FROM people WHERE id=?", (pid,)).fetchone()
                if row is None:
                    return self._err("不在名单内", 404)
                with _write_lock:
                    conn.execute("UPDATE people SET grp=? WHERE id=?", (grp, pid))
                    conn.execute("COMMIT")
            finally:
                conn.close()
            log_event(self.db_path, "edit", "%s|grp=%s" % (row["name"], grp))
            return self._json({"status": "ok", "id": pid, "name": row["name"], "grp": grp})

        if path == "/api/admin/parse":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            text = body.get("text") or ""
            if not isinstance(text, str):
                return self._err("text 不对", 400)
            conn = connect(self.db_path)
            try:
                known = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT grp FROM people WHERE grp<>'' ORDER BY grp"
                    ).fetchall()
                ]
                recs = parse_people_text(text[:200000], known)
                if not recs:
                    return self._err("没识别到人，检查一下每行的姓名", 400)
                recs = annotate_bulk(conn, recs)
            finally:
                conn.close()
            ok = sum(1 for r in recs if r["ok"])
            dup = sum(1 for r in recs if r["reason"] in ("名单里已有", "本次重复"))
            return self._json(
                {
                    "status": "ok",
                    "rows": recs,
                    "counts": {
                        "total": len(recs),
                        "ok": ok,
                        "dup": dup,
                        "bad": len(recs) - ok - dup,
                    },
                }
            )

        if path == "/api/admin/bulk_add":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            rows = body.get("rows")
            if not isinstance(rows, list) or not rows:
                return self._err("没有要添加的人", 400)
            if len(rows) > BULK_MAX:
                return self._err("一次最多 %d 人" % BULK_MAX, 400)
            conn = connect(self.db_path)
            try:
                added, skipped = bulk_insert(conn, rows)
                total, checked = counters(conn)
            finally:
                conn.close()
            if added:
                log_event(
                    self.db_path, "bulkadd", "added=%d|skipped=%d" % (added, len(skipped))
                )
            return self._json(
                {
                    "status": "ok",
                    "added": added,
                    "skipped": skipped,
                    "total": total,
                    "checked": checked,
                }
            )

        if path == "/api/admin/add":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            name = norm_text(body.get("name", ""))[:40]
            if not name:
                return self._err("姓名不能为空", 400)
            phone = re.sub(r"\D", "", str(body.get("phone") or ""))[:20]
            if phone and not re.fullmatch(r"\d{11}", phone):
                return self._err("手机号要 11 位数字", 400)
            idno = norm_text(body.get("idno", "")).upper()
            if idno and not id_ok(idno):
                return self._err("身份证号位数或校验位不对", 400)
            grp = norm_text(body.get("grp", ""))[:40] or "未分类"
            note = norm_text(body.get("note", ""))[:80]
            force = str(body.get("force") or "").lower() in ("1", "true", "yes", "on")
            conn = connect(self.db_path)
            try:
                # 身份证号，或同名同手机号重复时，先回 dup 让前端做二次确认
                dup = None
                if idno:
                    dup = conn.execute(
                        "SELECT * FROM people WHERE idno=? LIMIT 1", (idno,)
                    ).fetchone()
                if dup is None and phone:
                    dup = conn.execute(
                        "SELECT * FROM people WHERE name=? AND phone=? LIMIT 1", (name, phone)
                    ).fetchone()
                if dup is not None and not force:
                    return self._json(
                        {
                            "status": "dup",
                            "message": "名单里已有「%s」（%s，%s）"
                            % (
                                dup["name"],
                                dup["grp"] or "未分类",
                                mask_phone(dup["phone"]) or "无手机号",
                            ),
                            "existing": {
                                "id": dup["id"],
                                "name": dup["name"],
                                "grp": dup["grp"] or "",
                                "phone": mask_phone(dup["phone"]),
                                "checked": bool(dup["checked_at"]),
                            },
                        }
                    )
                with _write_lock:
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        "INSERT INTO people(name, phone, grp, note, idno) VALUES(?,?,?,?,?)",
                        (name, phone, grp, note, idno),
                    )
                    conn.execute("COMMIT")
                    pid = cur.lastrowid
                total, checked = counters(conn)
            finally:
                conn.close()
            log_event(self.db_path, "add", "%s|%s|%s" % (name, phone, grp))
            return self._json(
                {
                    "status": "ok",
                    "id": pid,
                    "name": name,
                    "grp": grp,
                    "phone": mask_phone(phone),
                    "total": total,
                    "checked": checked,
                }
            )

        if path == "/api/admin/delete":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            try:
                pid = int(body.get("id"))
            except (TypeError, ValueError):
                return self._err("缺少 id", 400)
            conn = connect(self.db_path)
            try:
                row = conn.execute("SELECT * FROM people WHERE id=?", (pid,)).fetchone()
                if row is None:
                    return self._err("不在名单内", 404)
                with _write_lock:
                    conn.execute("BEGIN IMMEDIATE")
                    batch = record_trash(conn, "delete", row["name"], [dict(row)])
                    conn.execute("DELETE FROM people WHERE id=?", (pid,))
                    conn.execute("COMMIT")
                total, checked = counters(conn)
            finally:
                conn.close()
            log_event(
                self.db_path,
                "delete",
                "%s|%s|grp=%s|checked=%d"
                % (row["name"], row["phone"], row["grp"] or "", 1 if row["checked_at"] else 0),
            )
            return self._json(
                {
                    "status": "ok",
                    "id": pid,
                    "name": row["name"],
                    "batch": batch,
                    "total": total,
                    "checked": checked,
                }
            )

        if path == "/api/admin/clear":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            clear_all = body.get("all") is True
            grp = norm_text(body.get("grp", ""))[:40]
            if not clear_all and not grp:
                return self._err("请选择要清空的分类", 400)
            conn = connect(self.db_path)
            try:
                with _write_lock:
                    conn.execute("BEGIN IMMEDIATE")
                    if clear_all:
                        where, args = "1=1", ()
                    elif grp == "未分类":
                        # 未分类在库里可能存成空串，也可能是字面「未分类」，两种都清
                        where, args = "grp IN ('', '未分类')", ()
                    else:
                        where, args = "grp=?", (grp,)
                    rows = conn.execute(
                        "SELECT * FROM people WHERE " + where, args
                    ).fetchall()
                    label = "全部" if clear_all else grp
                    batch = record_trash(conn, "clear", label, [dict(r) for r in rows])
                    conn.execute("DELETE FROM people WHERE " + where, args)
                    conn.execute("COMMIT")
                cleared = len(rows)
                cleared_checked = sum(1 for r in rows if r["checked_at"])
                total, checked = counters(conn)
            finally:
                conn.close()
            log_event(
                self.db_path,
                "clear",
                "%s|cleared=%d|checked=%d" % (label, cleared, cleared_checked),
            )
            return self._json(
                {
                    "status": "ok",
                    "cleared": cleared,
                    "cleared_checked": cleared_checked,
                    "grp": label,
                    "batch": batch,
                    "total": total,
                    "checked": checked,
                }
            )

        if path == "/api/admin/undo":
            if not self._auth(qs):
                return self._err("unauthorized", 401)
            raw = body.get("batch")
            try:
                batch = int(raw) if raw not in (None, "", 0) else None
            except (TypeError, ValueError):
                return self._err("batch 不对", 400)
            conn = connect(self.db_path)
            try:
                st, payload = trash_restore(conn, batch)
            finally:
                conn.close()
            if st == "missing":
                return self._err("没有可撤回的删除记录", 404)
            if st == "restored":
                return self._json(
                    {
                        "status": "restored",
                        "message": "这一批已经恢复过了",
                        "ts": payload.get("ts", ""),
                    }
                )
            payload["status"] = "ok"
            log_event(
                self.db_path,
                "restore",
                "%s|restored=%d|skipped=%d"
                % (payload["label"], payload["restored"], payload["skipped"]),
            )
            return self._json(payload)

        return self._err("not found", 404)

    # -- 数据 --------------------------------------------------------
    def stats(self):
        conn = connect(self.db_path)
        try:
            total, checked = counters(conn)
            groups = conn.execute(
                "SELECT grp, COUNT(*) t, SUM(CASE WHEN checked_at>0 THEN 1 ELSE 0 END) c "
                "FROM people GROUP BY grp"
            ).fetchall()
            groups = sorted(groups, key=lambda r: grp_key(r["grp"]))
            recent = conn.execute(
                "SELECT name,grp,checked_at,method FROM people WHERE checked_at>0 "
                "ORDER BY checked_at DESC LIMIT 12"
            ).fetchall()
            return {
                "total": total,
                "checked": checked,
                "server_time": datetime.now(CST).strftime("%H:%M:%S"),
                "groups": [{"grp": r["grp"] or "未分类", "total": r["t"], "checked": r["c"] or 0} for r in groups],
                "recent": [
                    {
                        "name": r["name"],
                        "grp": r["grp"] or "",
                        "ts": fmt_hms(r["checked_at"]),
                        "method": r["method"],
                    }
                    for r in recent
                ],
            }
        finally:
            conn.close()

    def trash_list(self, limit=20):
        conn = connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT id, ts, kind, label, n, checked_n, restored_at FROM trash "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        return {
            "status": "ok",
            "rows": [
                {
                    "batch": r["id"],
                    "ts": datetime.fromtimestamp(r["ts"] or 0, CST).strftime("%m-%d %H:%M"),
                    "kind": r["kind"] or "",
                    "label": r["label"] or "",
                    "n": r["n"] or 0,
                    "checked_n": r["checked_n"] or 0,
                    "restored": bool(r["restored_at"]),
                }
                for r in rows
            ],
        }

    def admin_list(self, q, status, grp=""):
        conn = connect(self.db_path)
        try:
            sql = "SELECT * FROM people WHERE 1=1"
            args = []
            if grp:
                sql += " AND grp=?"
                args.append(grp)
            if status == "in":
                sql += " AND checked_at>0"
            elif status == "out":
                sql += " AND checked_at=0"
            if q:
                qn = norm_text(q)
                # 末尾 4 位以上数字当手机号后四位；其余部分按姓名或分类匹配
                m = re.search(r"(\d{4,})$", qn)
                base = qn[: m.start()] if m else qn
                conds, qargs = [], []
                if base:
                    conds.append("name LIKE ?")
                    qargs.append("%" + base + "%")
                    conds.append("grp LIKE ?")
                    qargs.append("%" + base + "%")
                if m:
                    conds.append("phone LIKE ?")
                    qargs.append("%" + m.group(1) + "%")
                if not conds:
                    conds.append("name LIKE ?")
                    qargs.append("%" + qn + "%")
                sql += " AND (" + " OR ".join(conds) + ")"
                args.extend(qargs)
            sql += " ORDER BY checked_at DESC, id LIMIT 600"
            rows = conn.execute(sql, args).fetchall()
            return {
                "status": "ok",
                "rows": [
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "phone": r["phone"],
                        "grp": r["grp"] or "",
                        "ts": fmt_hms(r["checked_at"]),
                        "checked": bool(r["checked_at"]),
                        "method": r["method"],
                    }
                    for r in rows
                ],
            }
        finally:
            conn.close()

    def export_csv(self, grp="", status=""):
        conn = connect(self.db_path)
        try:
            sql = "SELECT * FROM people WHERE 1=1"
            args = []
            if grp:
                sql += " AND grp=?"
                args.append(grp)
            if status == "in":
                sql += " AND checked_at>0"
            elif status == "out":
                sql += " AND checked_at=0"
            sql += " ORDER BY grp, id"
            rows = conn.execute(sql, args).fetchall()
        finally:
            conn.close()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["序号", "姓名", "身份证号", "手机号", "分类", "签到状态", "签到时间", "签到方式"])
        for i, r in enumerate(rows, 1):
            w.writerow(
                [
                    i,
                    r["name"],
                    r["idno"] or "",
                    r["phone"],
                    r["grp"] or "",
                    "已签到" if r["checked_at"] else "未签到",
                    fmt_ymd_hms(r["checked_at"]),
                    {"self": "自助扫码", "staff": "工作人员补签"}.get(
                        r["method"], ""
                    ),
                ]
            )
        data = ("\ufeff" + buf.getvalue()).encode("utf-8")
        stamp = datetime.now(CST).strftime("%Y%m%d-%H%M")
        slabel = {"in": "已签到", "out": "未签到"}.get(status, "")
        parts = ["签到情况", grp or "全部分类"]
        if slabel:
            parts.append(slabel)
        fname_cn = "-".join(parts) + "-" + stamp + ".csv"
        fname_ascii = "checkin-%s.csv" % stamp
        fname_utf8 = quote(fname_cn)
        self._send(
            200,
            data,
            "text/csv; charset=utf-8",
            {
                "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s"
                % (fname_ascii, fname_utf8)
            },
        )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--rate-limit", type=int, default=600, help="每 IP 每分钟请求上限，0 为不限")
    ap.add_argument("--prefix", default="", help="部署路径前缀，如 /checkin（反向代理用）")
    args = ap.parse_args()

    init_db(args.db)
    Handler.db_path = args.db
    Handler.token = load_token()
    Handler.rate_limit = args.rate_limit
    Handler.prefix = args.prefix

    srv = Server((args.host, args.port), Handler)
    conn = connect(args.db)
    total, checked = counters(conn)
    conn.close()
    print("=" * 56)
    print("签到服务已启动  http://%s:%d/" % (args.host, args.port))
    print("名单 %d 人，已签到 %d 人" % (total, checked))
    print("看板 http://%s:%d/admin?t=%s" % (args.host, args.port, Handler.token))
    print("=" * 56)
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
