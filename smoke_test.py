#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""冒烟测试：跑一遍签到主链路。用法 python3 smoke_test.py [base_url] [token]"""
import json
import sys
import urllib.request
from urllib.parse import quote

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
TOKEN = sys.argv[2] if len(sys.argv) > 2 else open("data/admin_token.txt").read().strip()
ok = 0
fail = 0


def call(path, data=None, method=None):
    url = BASE + path
    if data is None:
        req = urllib.request.Request(url, method=method or "GET")
    else:
        req = urllib.request.Request(
            url,
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method=method or "POST",
        )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            body = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "application/json" in ctype:
                return r.status, json.loads(body.decode("utf-8"))
            return r.status, body.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body.decode("utf-8"))
        except Exception:
            return e.code, body.decode("utf-8", "replace")


def raw(path, headers=None):
    req = urllib.request.Request(BASE + path, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("  PASS  " + name)
    else:
        fail += 1
        print("  FAIL  " + name + "  " + str(detail)[:200])


def person(d):
    return d.get("person", {})


print("== 页面 ==")
s, b = call("/")
check("首页 200", s == 200)
check("首页含标题", "观众签到" in b)
check("首页有确认按钮文案", "确认签到" in b)
s, b = call("/admin?t=" + TOKEN)
check("看板 200", s == 200)
check("看板含脚本", "api/stats" in b)
check("看板有改回未签到按钮", "改回未签到" in b)
check("名单维护收在折叠区", '<details class="fold" id="maint">' in b)
check("查人排在名单维护之前", b.index("<h2>查人 / 补签</h2>") < b.index('<details class="fold"'))
check("看板不再引用静态管理二维码", "img/admin-qr.png" not in b and "adminqr" in b)
check("看板静态 HTML 不含当前 token", TOKEN not in b)

print("== 管理端二维码鉴权 ==")
s, h, b = raw("/api/admin/qr.svg")
check("二维码无 token 返回 401", s == 401, s)
s, h, b = raw("/api/admin/qr.svg?t=wrong-token")
check("二维码错 token 返回 401", s == 401, s)
s, h, b = raw("/api/admin/qr.svg?t=" + quote(TOKEN) + "&o=http%3A%2F%2F127.0.0.1%3A18099")
if s == 503:
    print("  SKIP  qrcode 未安装（可选依赖），跳过二维码生成断言")
else:
    check("二维码合法 token 返回 SVG", s == 200 and h.get("Content-Type", "").startswith("image/svg+xml")
          and b.lstrip().startswith(b"<?xml") and b"<svg" in b, (s, h.get("Content-Type")))
    check("二维码响应禁止缓存", "no-store" in h.get("Cache-Control", ""), h.get("Cache-Control"))
s, h, b = raw("/img/admin-qr.png")
check("静态管理二维码路径已不可访问", s == 404, s)

print("== 重名 ==")
s, d = call("/api/search", {"q": "张伟"})
check("重名返回 many", d.get("status") == "many", d)
check("重名两个候选", len(d.get("candidates", [])) == 2, d)
check("候选姓名打码", d.get("candidates", [{}])[0].get("name") == "张*", d)

print("== 查询不再自动签到 ==")
s, d = call("/api/search", {"q": "13800138001"})
check("手机号返回 found", d.get("status") == "found", d)
check("返回真名", person(d).get("name") == "张伟", d)
check("返回组别", person(d).get("grp") == "第1组", d)
check("返回尾号", person(d).get("phone", "").endswith("8001"), d)
check("初始状态未签到", person(d).get("checked") is False, d)
s, d = call("/api/stats?t=" + TOKEN)
check("只查询未产生签到", d.get("checked") == 0, d.get("checked"))

print("== 确认后签到 ==")
s, d = call("/api/search", {"q": "13800138001"})
pid = person(d).get("id")
s, d2 = call("/api/checkin", {"id": pid, "q": "13800138001"})
check("确认签到成功", d2.get("status") == "ok", d2)
check("返回序号 1", d2.get("order") == 1, d2)
s, d3 = call("/api/checkin", {"id": pid, "q": "13800138001"})
check("重复确认返回 already", d3.get("status") == "already", d3)
s, d = call("/api/search", {"q": "13800138001"})
check("再查显示已签到", person(d).get("checked") is True, d)

print("== 后四位 ==")
s, d = call("/api/search", {"q": "8002"})
check("后四位唯一返回 found", d.get("status") == "found", d)
check("后四位命中王芳", person(d).get("name") == "王芳", d)
s, d2 = call("/api/checkin", {"id": person(d).get("id"), "q": "8002"})
check("后四位确认签到", d2.get("status") == "ok", d2)

print("== 姓名+后四位 ==")
s, d = call("/api/search", {"q": "张伟8001"})
check("姓名+后四位 已签到", person(d).get("checked") is True, d)

print("== 无手机号 ==")
s, d = call("/api/search", {"q": "韩梅梅"})
check("仅姓名可查到", d.get("status") == "found", d)
check("姓名正确", person(d).get("name") == "韩梅梅", d)
check("无手机号则无尾号", person(d).get("phone") == "", d)
s, d2 = call("/api/checkin", {"id": person(d).get("id"), "q": "韩梅梅"})
check("无手机号也能签到", d2.get("status") == "ok", d2)

print("== 查不到 ==")
s, d = call("/api/search", {"q": "完全不存在的名字"})
check("返回 none", d.get("status") == "none", d)

print("== 候选点选 → 确认资料 ==")
s, d = call("/api/search", {"q": "王芳"})
cands = d.get("candidates", [])
check("王芳两个候选", len(cands) == 2, d)
target = cands[1]["id"] if len(cands) == 2 else 0
s, dp = call("/api/person", {"id": target, "q": "王芳"})
check("按 id 取资料", dp.get("status") == "found", dp)
check("取到完整姓名", person(dp).get("name") == "王芳", dp)
s, dp2 = call("/api/person", {"id": target, "q": "张伟"})
check("换个查询词取不到（防枚举）", s == 404, s)

print("== 确认后不可返回 ==")
s, b = call("/")
check("首页无「返回重填」按钮", "不是我，返回重填" not in b)
check("首页无自述性提示", "最终凭证" not in b and "不能再返回" not in b)
s, d = call("/api/undo", {"id": 1})
check("观众端撤销接口已下线", s == 404, s)

print("== 看板数据 ==")
s, d = call("/api/stats?t=" + TOKEN)
check("stats 200", s == 200)
check("total=20", d.get("total") == 20, d.get("total"))
check("checked=3", d.get("checked") == 3, d.get("checked"))
check("分组 5 组", len(d.get("groups", [])) == 5, d.get("groups"))
check("recent 非空", len(d.get("recent", [])) >= 1, d.get("recent"))

print("== 权限 ==")
s, d = call("/api/stats?t=wrong")
check("错误 token 401", s == 401, s)
s, d = call("/api/stats")
check("无 token 401", s == 401, s)
s, d = call("/api/admin/uncheck?t=wrong", {"id": 1})
check("撤销接口错误 token 401", s == 401, s)

print("== 人工补签 ==")
s, d = call("/api/admin/list?t=%s&q=%s&status=out" % (TOKEN, quote("李娜")))
rows = d.get("rows", [])
check("查到未签到的人", len(rows) == 1, d)
lid = rows[0]["id"] if rows else 0
if rows:
    s, d2 = call("/api/admin/checkin?t=" + TOKEN, {"id": lid})
    check("补签成功", d2.get("status") == "ok", d2)

print("== 后台改回未签到 ==")
s, d = call("/api/admin/uncheck?t=" + TOKEN, {"id": lid})
check("改回未签到成功", d.get("status") == "ok", d)
s, d = call("/api/stats?t=" + TOKEN)
check("计数回到 3", d.get("checked") == 3, d.get("checked"))
s, d2 = call("/api/admin/uncheck?t=" + TOKEN, {"id": lid})
check("重复操作不报错", d2.get("status") == "ok" and d2.get("already") is True, d2)
s, d3 = call("/api/admin/uncheck?t=" + TOKEN, {"id": 999999})
check("不存在的 id 返回 404", s == 404, s)

print("== 新增名单 ==")
s, d = call("/api/admin/add?t=" + TOKEN, {"name": "冒烟新增", "phone": "13900002222", "grp": "第6组"})
check("新增成功", d.get("status") == "ok", d)
new_id = d.get("id")
check("人数 +1", d.get("total") == 21, d.get("total"))
s, d = call("/api/admin/list?t=%s&q=%s" % (TOKEN, quote("冒烟新增")))
check("新名单能查到", len(d.get("rows", [])) == 1, d)
s, d = call("/api/admin/add?t=" + TOKEN, {"name": "冒烟新增", "phone": "13900002222"})
check("重复新增返回 dup", d.get("status") == "dup", d)
s, d = call("/api/admin/add?t=" + TOKEN, {"name": "冒烟新增", "phone": "13900002222", "force": True})
check("确认后可强制新增", d.get("status") == "ok", d)
force_id = d.get("id")
s, d = call("/api/admin/add?t=" + TOKEN, {"name": "手机号错", "phone": "123"})
check("手机号非法 400", s == 400, s)
s, d = call("/api/admin/add?t=" + TOKEN, {"name": "身份证错", "idno": "111111111111111111"})
check("身份证校验不过 400", s == 400, s)
s, d = call("/api/admin/add?t=wrong", {"name": "x"})
check("新增错误 token 401", s == 401, s)

print("== 删除名单 ==")
s, d = call("/api/admin/delete?t=" + TOKEN, {"id": new_id})
check("删除成功", d.get("status") == "ok", d)
check("删除后人数回落", d.get("total") == 21, d.get("total"))
s, d = call("/api/admin/list?t=%s&q=%s" % (TOKEN, quote("冒烟新增")))
check("删除后只剩一条", len(d.get("rows", [])) == 1, d)
s, d = call("/api/admin/delete?t=" + TOKEN, {"id": force_id})
check("删掉第二条", d.get("status") == "ok", d)
s, d = call("/api/admin/list?t=%s&q=%s" % (TOKEN, quote("冒烟新增")))
check("已全部删掉", len(d.get("rows", [])) == 0, d)
s, d = call("/api/admin/delete?t=" + TOKEN, {"id": new_id})
check("重复删除 404", s == 404, s)
s, d = call("/api/admin/delete?t=wrong", {"id": 1})
check("删除错误 token 401", s == 401, s)
s, d = call("/api/stats?t=" + TOKEN)
check("统计回到 20 人", d.get("total") == 20, d.get("total"))

print("== 清空分类 ==")
# 只清自己刚建的分类；「清空全部名单」故意不在冒烟里测，防止误对生产库跑
call("/api/admin/add?t=" + TOKEN, {"name": "冒烟清空甲", "phone": "13900003333", "grp": "冒烟清空"})
call("/api/admin/add?t=" + TOKEN, {"name": "冒烟清空乙", "phone": "13900004444", "grp": "冒烟清空"})
s, d = call("/api/admin/clear?t=" + TOKEN, {"grp": "冒烟清空"})
check("按分类清空成功", d.get("status") == "ok" and d.get("cleared") == 2, d)
check("清空后人数回到 20", d.get("total") == 20, d.get("total"))
s, d = call("/api/admin/list?t=%s&q=%s" % (TOKEN, quote("冒烟清空")))
check("该分类已清空", len(d.get("rows", [])) == 0, d)
s, d = call("/api/admin/clear?t=" + TOKEN, {})
check("缺分类返回 400", s == 400, s)
s, d = call("/api/admin/clear?t=wrong", {"all": True})
check("清空错误 token 401", s == 401, s)

print("== 撤回 ==")
s, d = call("/api/admin/list?t=%s&status=in" % TOKEN)
pid = d["rows"][0]["id"]
s, d = call("/api/admin/delete?t=" + TOKEN, {"id": pid})
batch = d.get("batch")
check("删除返回批次号", bool(batch), d)
s, d = call("/api/admin/undo?t=" + TOKEN, {"batch": batch})
check("撤回删除成功", d.get("status") == "ok" and d.get("restored") == 1, d)
s, d = call("/api/stats?t=" + TOKEN)
check("撤回后人数与签到数复原", d.get("total") == 20 and d.get("checked") == 3, d)
s, d = call("/api/admin/undo?t=" + TOKEN, {"batch": batch})
check("同一批不能重复恢复", d.get("status") == "restored", d)
s, d = call("/api/admin/trash?t=" + TOKEN)
check("最近删除有记录且标记已恢复", len(d.get("rows", [])) >= 1 and d["rows"][0]["restored"] is True, d)
s, d = call("/api/admin/clear?t=" + TOKEN, {"grp": "第5组"})
b2 = d.get("batch")
s, d = call("/api/admin/undo?t=" + TOKEN, {"batch": b2})
check("清空的分类可整批撤回", d.get("restored") == 4, d)
s, d = call("/api/admin/undo?t=wrong", {"batch": batch})
check("撤回错误 token 401", s == 401, s)

print("== 批量粘贴 ==")
bulk_text = "冒烟批量甲 13900006661 冒烟批量\n冒烟批量乙,13900006662,冒烟批量\n张伟 13800138001"
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": bulk_text})
check("解析出 3 行", d.get("counts", {}).get("total") == 3, d.get("counts"))
check("重复行被标出", d.get("counts", {}).get("dup") == 1, d.get("counts"))
bulk_rows = [
    {"name": r["name"], "phone": r["phone"], "idno": r["idno"], "grp": r["grp"], "note": r["note"]}
    for r in d.get("rows", []) if r.get("ok")
]
s, d = call("/api/admin/bulk_add?t=" + TOKEN, {"rows": bulk_rows})
check("批量入库 2 人", d.get("added") == 2 and d.get("total") == 22, d)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟批量甲 13900006661 冒烟批量"})
check("已入库的人解析为重复", d.get("counts", {}).get("dup") == 1, d.get("counts"))
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "坏证 13900006663 111111111111111111"})
check("坏身份证被标有问题", d.get("counts", {}).get("bad") == 1, d.get("counts"))
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "同行甲 13900006771 同行乙 13900006772"})
check("同一行两个人拆成两条", [r["name"] for r in d.get("rows", [])] == ["同行甲", "同行乙"], d.get("rows"))
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "同行丙13900006773"})
r0 = (d.get("rows") or [{}])[0]
check("姓名和手机号黏在一起也能拆", r0.get("name") == "同行丙" and r0.get("phone") == "13900006773", r0)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "同行丁18900006881同行戊18900006882"})
rows = d.get("rows", [])
check("两个人连写也能拆", [r["name"] for r in rows] == ["同行丁", "同行戊"]
      and [r["phone"] for r in rows] == ["18900006881", "18900006882"], rows)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "王二麻子18628103020"})
r0 = (d.get("rows") or [{}])[0]
check("长名字连写号码", r0.get("name") == "王二麻子" and r0.get("phone") == "18628103020", r0)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "第1组\n冒烟分组甲 13900006991\n冒烟分组乙 13900006992"})
rows = d.get("rows", [])
check("单独一行的分类能被后来的人继承", [r["grp"] for r in rows] == ["第1组", "第1组"], rows)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "第2组：冒烟分组丙 13900006993、冒烟分组丁 13900006994"})
rows = d.get("rows", [])
check("行内分类套给整行", [r["grp"] for r in rows] == ["第2组", "第2组"], rows)
call("/api/admin/add?t=" + TOKEN, {"name": "占位分类人", "phone": "13900006981", "grp": "自由分类测试"})
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "自由分类测试\n冒烟自由甲 13900006982"})
rows = d.get("rows", [])
check("已有分类名整行也能当标题", bool(rows) and rows[0].get("grp") == "自由分类测试", rows)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "超长自由分类标题\n冒烟长标题甲 13900006983"})
rows = d.get("rows", [])
check("长标题行自动当分类", bool(rows) and rows[0].get("grp") == "超长自由分类标题", rows)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟证甲 13900007001\n110101199003071233"})
rows = d.get("rows", [])
check("身份证号单独一行挂到上一个人", bool(rows) and rows[0].get("name") == "冒烟证甲"
      and rows[0].get("idno") == "110101199003071233" and rows[0].get("ok"), rows)
call("/api/admin/clear?t=" + TOKEN, {"grp": "自由分类测试"})
s, d = call("/api/admin/parse?t=wrong", {"text": "x"})
check("解析错误 token 401", s == 401, s)
s, d = call("/api/admin/clear?t=" + TOKEN, {"grp": "冒烟批量"})
check("清掉批量测试组", d.get("cleared") == 2, d)
s, d = call("/api/stats?t=" + TOKEN)
check("批量测试后人数回到 20", d.get("total") == 20, d.get("total"))

print("== 批量粘贴：邮箱标签（2026-12-20 反馈） ==")
email_text = (
    "冒烟邮箱甲 110101199003071241 手机号：13900007201 邮箱：jia@example.com\n"
    "冒烟邮箱乙 11010119900307125X 手机号：13900007202 邮箱：yi@example.com"
)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": email_text})
rows = d.get("rows", [])
check("邮箱标签不再被当成分类", [r["grp"] for r in rows] == ["", ""], rows)
check("邮箱地址进备注而不是分类", [r["note"] for r in rows] == ["jia@example.com", "yi@example.com"], rows)
check("带邮箱的粘贴行仍认出姓名/手机/身份证",
      bool(rows) and rows[0]["name"] == "冒烟邮箱甲" and rows[0]["phone"] == "13900007201"
      and rows[0]["idno"] == "110101199003071241" and rows[0]["ok"], rows[:1])
email_rows = [
    {"name": r["name"], "phone": r["phone"], "idno": r["idno"], "grp": "节目组同事", "note": r["note"]}
    for r in rows if r.get("ok")
]
s, d = call("/api/admin/bulk_add?t=" + TOKEN, {"rows": email_rows})
check("邮箱行按所选分类批量入库", d.get("added") == 2, d)
s, d = call("/api/admin/list?t=%s&q=%s" % (TOKEN, quote("冒烟邮箱")))
rows = d.get("rows", [])
check("入库后分类是 节目组同事 不是 邮箱",
      len(rows) == 2 and all(r.get("grp") == "节目组同事" for r in rows), rows)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "姓名,手机号,邮箱\n冒烟表头,13900007203,bt@example.com"})
rows = d.get("rows", [])
check("表头只有「邮箱」列时落入备注",
      bool(rows) and rows[0].get("grp") == "" and rows[0].get("note") == "bt@example.com", rows)

# 邮箱标签/邮箱值的各种写法，以及不能误伤的正常文本（只解析，不入库）
email_edges = [
    ("邮箱地址：", "冒烟邮箱丙 110101199003071268 手机号：13900007204 邮箱地址：bing@example.com", "bing@example.com"),
    ("电子邮件：", "冒烟邮箱丁 110101199003071276 手机号：13900007205 电子邮件：ding@example.com", "ding@example.com"),
    ("尾句号", "冒烟邮箱戊 110101199003071284 手机号：13900007206 邮箱：wu@example.com。", "wu@example.com"),
    ("括号", "冒烟邮箱己 110101199003071292 手机号：13900007207 邮箱：（ji@example.com）", "ji@example.com"),
    ("多个邮箱", "冒烟邮箱庚 110101199003071305 手机号：13900007208 邮箱：g1@example.com g2@example.com",
     "g1@example.com g2@example.com"),
    ("无点域名", "冒烟邮箱辛 110101199003071313 手机号：13900007209 邮箱：xin@localhost", "xin@localhost"),
    ("手机号样邮箱", "冒烟邮箱壬 110101199003071321 手机号：13900007210 邮箱：13912345678@qq.com", "13912345678@qq.com"),
]
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "\n".join(t for _, t, _ in email_edges)})
rows = d.get("rows", [])
check("邮箱地址/电子邮件等标签也不被当成分类",
      [r.get("grp") for r in rows] == [""] * len(email_edges), [(r.get("name"), r.get("grp")) for r in rows])
check("邮箱带标点/括号/多个/无点域名/手机号样也能进备注",
      [r.get("note") for r in rows] == [e for _, _, e in email_edges], [r.get("note") for r in rows])
check("这些邮箱写法都识别为可添加", len(rows) == len(email_edges) and all(r.get("ok") for r in rows),
      [(r.get("name"), r.get("reason")) for r in rows])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟全角 11010119900307133X 手机号：１３９００００７５０１ 邮箱：fw@example.com"})
rows = d.get("rows", [])
check("全角手机号也归一成半角", bool(rows) and rows[0].get("phone") == "13900007501"
      and rows[0].get("grp") == "" and rows[0].get("note") == "fw@example.com", rows[:1])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟备注,13900007211,第1组,家长 电话"})
rows = d.get("rows", [])
check("备注里的「家长 电话」不被误当字段名剥掉",
      bool(rows) and rows[0].get("grp") == "第1组" and rows[0].get("note") == "家长 电话", rows[:1])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟粘标签 110101199003071348 手机号：13900007212 节目组同事 邮箱：zhan@example.com"})
rows = d.get("rows", [])
check("分类后粘着「邮箱」两个字也能分开",
      bool(rows) and rows[0].get("grp") == "节目组同事" and rows[0].get("note") == "zhan@example.com", rows[:1])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "姓名,手机号,邮箱地址\n冒烟表头2,13900007213,bt2@example.com"})
rows = d.get("rows", [])
check("表头写「邮箱地址」时也落入备注",
      bool(rows) and rows[0].get("grp") == "" and rows[0].get("note") == "bt2@example.com", rows)
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "邮件 13900007214\n邮件,13900007215,第1组"})
rows = d.get("rows", [])
check("「邮件」「邮箱」作姓名时不被当字段名剥掉",
      [r.get("name") for r in rows] == ["邮件", "邮件"] and all(r.get("ok") for r in rows)
      and [r.get("grp") for r in rows] == ["", "第1组"], [(r.get("name"), r.get("grp"), r.get("reason")) for r in rows])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟带at 110101199003071348 手机号：13900007216 节目组@2026"})
rows = d.get("rows", [])
check("带 @ 的中文分类名仍算分类（不是邮箱）",
      bool(rows) and rows[0].get("grp") == "节目组@2026" and rows[0].get("note") == "", rows[:1])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟全角邮 11010119900307133X 手机号：13900007501 邮箱：ａｂｃ＠ｅｘａｍｐｌｅ．ｃｏｍ"})
rows = d.get("rows", [])
check("全角邮箱归一成半角后进备注",
      bool(rows) and rows[0].get("grp") == "" and rows[0].get("note") == "abc@example.com" and rows[0].get("ok"), rows[:1])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟at邮箱 110101199003071348 手机号：13900007217 邮箱：a@13912345678.com"})
rows = d.get("rows", [])
check("@ 后面的手机号样域名不被拆成手机号",
      bool(rows) and rows[0].get("phone") == "13900007217" and rows[0].get("grp") == ""
      and rows[0].get("note") == "a@13912345678.com" and rows[0].get("ok"), rows[:1])
s, d = call("/api/admin/parse?t=" + TOKEN, {"text": "冒烟Tab\t110101199003071348\t手机号：13900007218\t邮箱：tab@example.com\n"
                                                    "冒烟括号 11010119900307133X 手机号：13900007219 邮箱：a@b.com（常用）\n"
                                                    "冒烟坏邮箱 13900007220 邮箱：abc@\n"
                                                    "冒烟多邮箱\t13900007221\t邮箱：a@b.com，c@d.com"})
rows = d.get("rows", [])
check("Tab 里「邮箱：值」粘成一格也不当分类",
      len(rows) == 4 and rows[0].get("name") == "冒烟Tab" and rows[0].get("phone") == "13900007218"
      and rows[0].get("grp") == "" and rows[0].get("note") == "tab@example.com", rows[:1])
check("邮箱值带括号说明/写坏的邮箱也进备注",
      len(rows) == 4 and rows[1].get("grp") == "" and rows[1].get("note") == "a@b.com"
      and rows[2].get("grp") == "" and rows[2].get("note") == "abc@", rows[1:])
check("Tab 粘格里逗号分隔的多个邮箱也不当分类",
      len(rows) == 4 and rows[3].get("grp") == "" and rows[3].get("note") == "a@b.com,c@d.com"
      and rows[3].get("phone") == "13900007221", rows[3:])
call("/api/admin/clear?t=" + TOKEN, {"grp": "节目组同事"})
s, d = call("/api/stats?t=" + TOKEN)
check("邮箱测试后人数回到 20", d.get("total") == 20, d.get("total"))

print("== 导出 ==")
s, b = call("/api/export?t=" + TOKEN)
check("导出 200", s == 200)
check("导出含表头", "姓名" in b and "签到状态" in b)
check("导出行数 20+1", len(b.strip().split("\n")) == 21, len(b.strip().split("\n")))

print("== 限流 ==")
codes = [call("/api/search", {"q": "abc"})[0] for _ in range(95)]
if "127.0.0.1" in BASE or "localhost" in BASE:
    check("触发 429", 429 in codes, codes[-5:])
else:
    print("  SKIP  线上实例上限为 600 次/分，95 次突发不足以触发（限流逻辑在本地已验证）")

print("")
print("通过 %d，失败 %d" % (ok, fail))
sys.exit(1 if fail else 0)
