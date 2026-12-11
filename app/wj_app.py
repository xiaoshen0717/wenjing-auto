#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wj_app.py —— 文旌课堂工具的命令行入口
=====================================
凡是"多个账号 + 需要留痕"的场景，都从这个入口进。

    python wj_app.py account add --alias 张三 --cookie "..."
    python wj_app.py account list
    python wj_app.py account use 2
    python wj_app.py account check --all
    python wj_app.py course list --course 1
    python wj_app.py fill --course 1 --mode fast
    python wj_app.py log tail -n 30 --level WARN
    python wj_app.py log stats
    python wj_app.py web --port 8899
    python wj_app.py doctor

零第三方依赖，Python 3.7+。
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wj_core as core
from wj_core import (ApiError, AuthExpired, CookieFormatError, NetworkError,
                     WJError, mask)

BANNER = "文旌课堂 账号与日志工具"


# ==========================================================================
# 输出小工具
# ==========================================================================
def hr(ch="-", n=78):
    print(ch * n)


def table(rows, headers, widths=None):
    """极简等宽表格；中文按 2 字符宽计算，避免错位。"""
    def w(s):
        s = str(s)
        return sum(2 if ord(c) > 127 else 1 for c in s)

    def pad(s, width):
        s = str(s)
        return s + " " * max(0, width - w(s))

    widths = widths or [max(w(h), max([w(r[i]) for r in rows] + [0]))
                        for i, h in enumerate(headers)]
    print("  ".join(pad(h, widths[i]) for i, h in enumerate(headers)))
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for r in rows:
        print("  ".join(pad(c, widths[i]) for i, c in enumerate(r)))


def fmt_status(s):
    return {"ok": "有效", "invalid": "已失效", "unknown": "未校验"}.get(s, s or "-")


# ==========================================================================
# account
# ==========================================================================
def cmd_account_add(args, logger, store, client):
    user = (getattr(args, "user", "") or "").strip()
    pwd = getattr(args, "pwd", "") or ""
    acc_id = None

    if user and pwd:
        # 账号密码登录：POST /school/login → 换 token → 存 cookie
        print("正在登录（%s）…" % user)
        try:
            acc_id, data = client.login(user, pwd, alias=args.alias,
                                        use=not args.no_use)
        except AuthExpired as e:
            raise
        except (ApiError, NetworkError) as e:
            logger.error("账号密码登录失败", reason=core.short_reason(e))
            hr("!")
            print("登录失败：%s" % e)
            print("账号未保存。确认手机号/密码无误，或改用 --cookie 粘贴 Cookie。")
            hr("!")
            return 2
        tok = (data or {}).get("token") or {}
        print("登录成功，已保存账号 %s（%s）%s" % (
            acc_id, args.alias or user,
            "，并设为当前账号" if not args.no_use else ""))
        print("  token 有效期约 %s 秒，过期后脚本会用这组账号密码自动重登。"
              % (tok.get("expires_in") or "?"))
    else:
        cookie = args.cookie
        if getattr(args, "cookie_file", None):
            try:
                with open(args.cookie_file, "r", encoding="utf-8", errors="replace") as fh:
                    cookie = fh.read()
            except OSError as e:
                raise WJError("读不到 Cookie 文件：%s" % e)
        if not cookie:
            raise WJError("缺少登录信息。二选一：\n"
                          "  ① 账号密码：--user 手机号 --pwd 密码\n"
                          "  ② 粘贴 Cookie：--cookie \"...\" 或 --cookie-file 路径\n"
                          + core.COOKIE_HINT)
        try:
            acc_id = store.add(args.alias, cookie, use=not args.no_use)
        except CookieFormatError as e:
            logger.error("账号添加被拒绝", reason=core.short_reason(e))
            hr("!")
            print("Cookie 格式非法，已拒绝保存。")
            print("原因：" + str(e))
            hr("!")
            return 2
        print("已保存账号 %s（%s）%s" % (
            acc_id, args.alias or "未命名", "，并设为当前账号" if not args.no_use else ""))

    if args.no_verify:
        return 0
    print("正在校验有效性 …")
    try:
        res = client.verify(acc_id)
    except (AuthExpired, NetworkError, ApiError) as e:
        print("校验未能完成：%s" % e)
        print("账号已保存，状态记为未校验；稍后用 account check 再试。")
        return 0
    if res["ok"]:
        print("校验通过：%s" % res["msg"])
        return 0
    print("校验失败：%s" % res["msg"])
    return 3


def cmd_account_list(args, logger, store, client):
    rows = store.all()
    if not rows:
        print("还没有任何账号。先执行（二选一）：")
        print('  python wj_app.py account add --alias 张三 --user 手机号 --pwd 密码')
        print('  python wj_app.py account add --alias 张三 --cookie "..."')
        return 0
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    table([[("*" if r["current"] else ""), r["index"], r["id"], r["alias"],
            r.get("login_kind", ""), r.get("username", ""),
            fmt_status(r["status"]), r["token"]]
           for r in rows],
          ["", "#", "ID", "别名", "登录方式", "账号", "状态", "token"])
    print()
    print("当前账号：%s" % (store.current_id() or "未选择"))
    print("（token / cookie 一律打码显示，原文只存在于本地账号文件里）")
    return 0


def cmd_account_use(args, logger, store, client):
    rid = store.use(args.ref)
    rec, _, _ = store.get(rid)
    print("已切换到 %s（%s）" % (rid, rec.get("alias")))
    return 0


def cmd_account_rm(args, logger, store, client):
    rec, _, _ = store.get(args.ref)
    if not args.yes:
        ans = input("确认删除账号 %s（%s）？[y/N] " % (
            rec["id"], rec.get("alias")))
        if ans.strip().lower() not in ("y", "yes"):
            print("已取消。")
            return 0
    store.remove(args.ref)
    print("已删除。剩余 %d 个账号。" % len(store.all()))
    return 0


def cmd_account_show(args, logger, store, client):
    rows = store.all()
    rec = store.get(args.ref)[0]
    row = next(r for r in rows if r["id"] == rec["id"])
    if args.json:
        print(json.dumps(row, ensure_ascii=False, indent=2))
        return 0
    for k, label in [("id", "ID"), ("alias", "别名"), ("index", "序号"),
                     ("status", "状态"), ("cookie", "Cookie"),
                     ("token", "Token"), ("created_at", "创建时间"),
                     ("updated_at", "更新时间"), ("last_check", "最近校验"),
                     ("last_code", "最近 code")]:
        v = row.get(k)
        if k == "status":
            v = fmt_status(v)
        print("%-8s %s" % (label, v if v is not None else "-"))
    return 0


def cmd_account_check(args, logger, store, client):
    targets = ([r["id"] for r in store.all()] if args.all
               else [store.get(args.ref)[0]["id"]])
    if not targets:
        print("还没有任何账号。")
        return 0
    bad = 0
    for acc_id in targets:
        rec, _, _ = store.get(acc_id)
        print("校验 %s（%s）…" % (acc_id, rec.get("alias")), end=" ", flush=True)
        try:
            res = client.verify(acc_id)
        except NetworkError as e:
            print("网络不通：%s" % e)
            bad += 1
            continue
        if res["ok"]:
            print("有效（code=%s）" % res["code"])
        else:
            print("失效 —— 请重新获取 Cookie")
            bad += 1
    print()
    print("共 %d 个，异常 %d 个。" % (len(targets), bad))
    return 0 if bad == 0 else 3


# ==========================================================================
# course / fill
# ==========================================================================
def flatten(index_data):
    out = []
    for ch in (index_data or {}).get("list") or []:
        name = ch.get("fullchapter") or ch.get("chapter_title") or ""
        for v in ch.get("video_all") or []:
            out.append({
                "avid": v.get("avid"),
                "title": (v.get("title") or "").strip(),
                "chapter": name,
                "lengths": _int(v.get("lengths")),
                "studytime": _int(v.get("studytime")),
            })
    return out


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def hms(sec):
    sec = max(0, int(sec))
    return "%d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


def cmd_course_list(args, logger, store, client):
    idx = client.video_index(args.course) or {}
    vids = flatten(idx)
    print("课程 #%s  视频 %d 个  进度 video_schedule=%s"
          % (args.course, len(vids), idx.get("video_schedule")))
    if idx.get("can_study") in (0, False):
        print("!! can_study=%s  %s" % (idx.get("can_study"), idx.get("study_tips")))
    hr()
    cur = None
    for v in vids:
        if v["chapter"] != cur:
            cur = v["chapter"]
            print("\n[%s]" % cur)
        pct = (v["studytime"] / v["lengths"] * 100) if v["lengths"] else 0
        print("  %-9s %-30s %5.1f%%  %s/%s" % (
            v["avid"], v["title"][:30], pct, hms(v["studytime"]), hms(v["lengths"])))
    return 0


def cmd_fill(args, logger, store, client):
    idx = client.video_index(args.course) or {}
    if idx.get("can_study") in (0, False):
        print("课程当前不可学：can_study=%s  %s"
              % (idx.get("can_study"), idx.get("study_tips")))
        return 3
    todo = [v for v in flatten(idx) if v["lengths"] > 0
            and v["studytime"] < v["lengths"]]
    if args.limit:
        todo = todo[:args.limit]
    print("待补 %d 个视频，模式=%s" % (len(todo), args.mode))
    ok = 0
    for i, v in enumerate(todo, 1):
        print("[%d/%d] %s %s  %s -> %s" % (i, len(todo), v["avid"],
                                           v["title"][:24],
                                           hms(v["studytime"]), hms(v["lengths"])))
        try:
            if args.mode == "fast":
                client.video_record(args.course, v["avid"], v["lengths"])
            elif args.mode == "real":
                # 模拟真人：按真实时间走（一节课 ≈ 时长×1.1），带抖动与偶发停顿
                from wj_core import pace_real
                final, n = pace_real(
                    lambda cur: client.video_record(args.course, v["avid"], cur),
                    v["lengths"], studytime=v["studytime"],
                    on_step=lambda cur, left: print("    %s / %s（剩 %s）"
                                                    % (hms(cur), hms(v["lengths"]),
                                                       hms(left))))
                print("    真人节奏完成：%s，上报 %d 次" % (hms(final), n))
            else:
                t = v["studytime"]
                while t < v["lengths"]:
                    t = min(t + args.step, v["lengths"])
                    client.video_record(args.course, v["avid"], t)
                    import time
                    time.sleep(args.interval)
            ok += 1
        except AuthExpired as e:
            print("!! " + str(e))
            return 3
        except (ApiError, NetworkError) as e:
            print("!! 失败：%s" % e)
    print("完成 %d/%d。可用 course list 复核进度。" % (ok, len(todo)))
    return 0


def cmd_redo(args, logger, store, client):
    """只重刷已完成的节：刷新“最后学习时间”，不改完成度。"""
    avids = set(x.strip() for x in (args.avid or "").split(",") if x.strip())
    done = []
    cl = client.course_list(limit=200) or {}
    for c in cl.get("data") or []:
        cid = int(c.get("course_id") or 0)
        if not cid:
            continue
        if args.course and cid != args.course:
            continue
        d = client.course_tasks(cid) or {}
        for v in d.get("tasks") or []:
            ln = int(v.get("lengths") or 0)
            st = int(v.get("studytime") or 0)
            if ln <= 0 or st < ln:
                continue
            if avids and str(v.get("avid")) not in avids:
                continue
            done.append(v)
    if not done:
        print("没有符合条件的已完成视频（--course/--avid 过滤后为空）。")
        return 0
    total_s = sum(int(v.get("lengths") or 0) for v in done)
    print("重刷 %d 节已完成视频，模式=%s，合计视频时长 %.1f 小时"
          % (len(done), args.mode, total_s / 3600.0))
    if args.dry_run:
        for v in done:
            print("  course=%s avid=%s %s"
                  % (v.get("course_id"), v.get("avid"), (v.get("title") or "")[:30]))
        print("（--dry-run：未发送任何请求）")
        return 0
    ok = 0
    for i, v in enumerate(done, 1):
        cid = int(v.get("course_id"))
        avid = str(v.get("avid"))
        ln = int(v.get("lengths") or 0)
        print("[%d/%d] %s %s  已完成 %s"
              % (i, len(done), avid, (v.get("title") or "")[:24], hms(ln)))
        try:
            if args.mode == "real":
                import time
                waited = 0
                step = float(core.REAL_STEP or 10)
                while waited < ln:
                    client.video_record(cid, avid, ln)
                    print("    保持 100%%（剩 %s）" % hms(ln - waited))
                    pause = min(step, ln - waited)
                    time.sleep(pause)
                    waited += pause
            else:
                client.video_record(cid, avid, ln)
            ok += 1
        except AuthExpired as e:
            print("!! " + str(e))
            return 3
        except (ApiError, NetworkError) as e:
            print("!! 失败：%s" % e)
    print("重刷完成 %d/%d。可用 course list 复核最后学习时间。" % (ok, len(done)))
    return 0


# ==========================================================================
# log
# ==========================================================================
def cmd_log_tail(args, logger, store, client):
    recs = logger.read_recent(limit=args.n, level=args.level,
                              account=args.account)
    if not recs:
        print("暂无日志。日志目录：%s" % logger.log_dir)
        return 0
    for r in reversed(recs):
        extra = []
        for k in ("method", "path", "code", "elapsed_ms", "attempt", "note",
                  "alias", "reason"):
            if r.get(k) is not None:
                extra.append("%s=%s" % (k, r[k]))
        if r.get("params"):
            extra.append("params=%s" % json.dumps(r["params"], ensure_ascii=False))
        print("%s %-5s %-20s %-10s %s" % (r.get("ts"), r.get("level"),
                                          r.get("event"), r.get("account"),
                                          " ".join(extra)))
    return 0


def cmd_log_stats(args, logger, store, client):
    recs = logger.read_recent(limit=100000)
    if not recs:
        print("暂无日志。")
        return 0
    by_level, by_event, by_code = {}, {}, {}
    for r in recs:
        by_level[r.get("level")] = by_level.get(r.get("level"), 0) + 1
        by_event[r.get("event")] = by_event.get(r.get("event"), 0) + 1
        if r.get("code") is not None:
            by_code[str(r["code"])] = by_code.get(str(r["code"]), 0) + 1
    print("日志目录：%s" % logger.log_dir)
    print("总条数：%d" % len(recs))
    print("\n按级别：")
    for k, v in sorted(by_level.items(), key=lambda x: -x[1]):
        print("  %-6s %d" % (k, v))
    print("\n按事件：")
    for k, v in sorted(by_event.items(), key=lambda x: -x[1]):
        print("  %-20s %d" % (k, v))
    print("\n按返回 code：")
    for k, v in sorted(by_code.items(), key=lambda x: -x[1]):
        print("  %-8s %d" % (k, v))
    return 0


# ==========================================================================
# doctor
# ==========================================================================
def cmd_doctor(args, logger, store, client):
    print(BANNER + " 体检")
    hr()
    print("Python      : %s" % sys.version.split()[0])
    print("数据目录    : %s" % logger.home)
    print("账号文件    : %s" % store.path)
    print("日志目录    : %s" % logger.log_dir)
    print("加密方式    : %s" % store.sealer.mode)
    print("接口 Base   : %s" % client.api_base)
    ok = True

    def chk(name, fn):
        nonlocal ok
        try:
            fn()
            print("  [OK] %s" % name)
        except Exception as e:
            ok = False
            print("  [!!] %s -> %s" % (name, e))

    chk("账号文件可读", lambda: store.all())
    chk("日志文件可写", lambda: logger.info("体检探针", note="doctor"))
    print("账号数量    : %d" % len(store.all()))
    print()
    print("结论：%s" % ("正常" if ok else "有项目需要处理，见上面的 [!!]"))
    return 0 if ok else 3


# ==========================================================================
# main
# ==========================================================================
def build_parser():
    p = argparse.ArgumentParser(
        prog="wj_app.py",
        description="%s —— 多账号管理 + 全量接口日志" % BANNER,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例：
  python wj_app.py account add --alias 张三 --cookie "..."
  python wj_app.py account list
  python wj_app.py account use 2
  python wj_app.py course list --course 1
  python wj_app.py log tail -n 20 --level WARN
  python wj_app.py web --port 8899
""")
    p.add_argument("--home", default=None, help="数据目录，默认 ~/.wenjing-auto")
    p.add_argument("--level", default="INFO",
                   choices=["DEBUG", "INFO", "WARN", "ERROR"], help="终端日志级别")
    p.add_argument("--encrypt", default=None, choices=["plain", "dpapi"],
                   help="账号文件加密方式：plain（默认）/ dpapi（仅 Windows）")
    p.add_argument("--api-base", default=None, help="覆盖接口域名（自测时可指向假服务器）")
    p.add_argument("--quiet", action="store_true", help="不打印日志到终端")
    p.add_argument("--json", action="store_true", help="以 JSON 输出（list/show）")

    sub = p.add_subparsers(dest="group", required=True)

    # account
    acc = sub.add_parser("account", help="账号管理")
    acc_sub = acc.add_subparsers(dest="action", required=True)

    a_add = acc_sub.add_parser("add", help="添加账号（账号密码登录，或粘贴 Cookie）")
    a_add.add_argument("--alias", default="", help="别名，便于区分")
    a_add.add_argument("--user", default="", help="登录手机号/用户名（配合 --pwd）")
    a_add.add_argument("--pwd", default="", help="登录密码（配合 --user，成功后可用于自动重登）")
    a_add.add_argument("--cookie", default="", help="整条 Cookie 字符串（备选方式）")
    a_add.add_argument("--cookie-file", default="", help="从文件读取 Cookie")
    a_add.add_argument("--no-verify", action="store_true", help="只保存不校验")
    a_add.add_argument("--no-use", action="store_true", help="不设为当前账号")

    acc_sub.add_parser("list", help="列出全部账号")
    a_use = acc_sub.add_parser("use", help="切换当前账号")
    a_use.add_argument("ref", help="ID / 别名 / 序号")
    a_rm = acc_sub.add_parser("rm", help="删除账号")
    a_rm.add_argument("ref", help="ID / 别名 / 序号")
    a_rm.add_argument("-y", "--yes", action="store_true", help="跳过确认")
    a_show = acc_sub.add_parser("show", help="查看单个账号（打码）")
    a_show.add_argument("ref", nargs="?", default=None, help="ID / 别名 / 序号，默认当前")
    a_chk = acc_sub.add_parser("check", help="校验账号有效性")
    a_chk.add_argument("ref", nargs="?", default=None)
    a_chk.add_argument("--all", action="store_true", help="校验全部")

    # course
    course = sub.add_parser("course", help="课程相关")
    c_sub = course.add_subparsers(dest="action", required=True)
    c_list = c_sub.add_parser("list", help="列出课程目录与进度")
    c_list.add_argument("--course", type=int, default=1)

    # fill
    f = sub.add_parser("fill", help="补齐指定课程的学习进度")
    f.add_argument("--course", type=int, default=1)
    f.add_argument("--mode", choices=["fast", "sim", "real"], default="fast",
                        help="fast=一次补齐 / sim=按固定步长 / real=模拟真人节奏")
    f.add_argument("--step", type=int, default=20, help="sim 模式步长（秒）")
    f.add_argument("--interval", type=float, default=1.0, help="sim 模式间隔（秒）")
    f.add_argument("--limit", type=int, default=0, help="只处理前 N 个（试跑用）")

    # redo
    r = sub.add_parser("redo", help="重刷已完成的视频（只刷新学习时间，不改完成度）")
    r.add_argument("--course", type=int, default=0,
                   help="只处理这门课程（0=全部课程）")
    r.add_argument("--avid", default="",
                   help="只处理这些 avid（逗号分隔，可先用 --dry-run 看）")
    r.add_argument("--mode", choices=["fast", "sim", "real"], default="fast",
                   help="fast=每节只报一次（快）/ real=按节时长铺开（很慢）")
    r.add_argument("--dry-run", action="store_true",
                   help="只列出要重刷的节，不发请求")

    # log
    logp = sub.add_parser("log", help="日志")
    l_sub = logp.add_subparsers(dest="action", required=True)
    l_tail = l_sub.add_parser("tail", help="看最近日志")
    l_tail.add_argument("-n", type=int, default=30)
    l_tail.add_argument("--level", default=None,
                        choices=["DEBUG", "INFO", "WARN", "ERROR"])
    l_tail.add_argument("--account", default=None)
    l_sub.add_parser("stats", help="日志统计")

    # web
    w = sub.add_parser("web", help="启动本地 Web 面板（--api-base 等全局参数写在 web 之前）")
    w.add_argument("--port", type=int, default=8899)
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--open", dest="open_browser", action="store_true",
                   help="启动后自动打开浏览器")

    sub.add_parser("doctor", help="环境体检")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)

    if args.api_base:
        core.API_BASE = args.api_base
        os.environ["WJ_API_BASE"] = args.api_base

    logger, store, client = core.build(
        home=args.home, level=args.level, encrypt=args.encrypt,
        quiet=args.quiet)

    table_ = {
        ("account", "add"): cmd_account_add,
        ("account", "list"): cmd_account_list,
        ("account", "use"): cmd_account_use,
        ("account", "rm"): cmd_account_rm,
        ("account", "show"): cmd_account_show,
        ("account", "check"): cmd_account_check,
        ("course", "list"): cmd_course_list,
        ("fill", None): cmd_fill,
        ("redo", None): cmd_redo,
        ("log", "tail"): cmd_log_tail,
        ("log", "stats"): cmd_log_stats,
        ("doctor", None): cmd_doctor,
    }

    if args.group == "web":
        import wj_web
        return wj_web.serve(host=args.host, port=args.port, home=logger.home,
                            level=args.level, encrypt=args.encrypt,
                            api_base=args.api_base,
                            origin=os.environ.get("WJ_ORIGIN"),
                            open_browser=getattr(args, "open_browser", False))

    fn = table_.get((args.group, getattr(args, "action", None)))
    if fn is None:
        build_parser().print_help()
        return 1

    try:
        return fn(args, logger, store, client) or 0
    except AuthExpired as e:
        # ApiClient 里已经记过"登录失效"，这里不再重复记账，只做终端提示
        hr("!")
        print(str(e))
        print("处理：重新登录文旌课堂 → F12 复制新 Cookie → account add --alias ... --cookie ...")
        hr("!")
        return 3
    except CookieFormatError as e:
        print("Cookie 格式非法：%s" % e)
        return 2
    except NetworkError as e:
        logger.error("网络失败", note=str(e)[:200])
        print("网络失败：%s" % e)
        print("提示：检查网络/代理后重跑即可，已记录的状态不受影响。")
        return 4
    except ApiError as e:
        print("接口错误：%s" % e)
        return 5
    except WJError as e:
        print("%s" % e)
        return 1
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
