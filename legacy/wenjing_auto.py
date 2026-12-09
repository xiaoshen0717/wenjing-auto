#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文旌课堂 (school.wenjingketang.com) 学习进度自动补齐脚本
=========================================================

原理（逆向自站点前端打包文件，2026-12 版本）：
    播放页每 10 秒调用一次
        POST https://php.wenjingketang.com/school/resource/videoRecord
        {"course_id":1, "avid":<视频ID>, "studytime":<当前播放秒数>}
    服务端以 studytime 作为该视频的学习进度（客户端数值直接可信，无签名/无 nonce），
    课程进度 = Σ studytime / Σ lengths。
    因此只要按顺序把每个视频的 studytime 报到 lengths，即视为"看完"。

用法：
    # 1) 先看课程目录与当前进度（不会写任何数据）
    python wenjing_auto.py --cookie "把浏览器里整条 Cookie 复制到这里" list

    # 2) 拟真模式补齐（默认，每步 20 秒真实间隔 ~1 秒，最接近真人节奏）
    python wenjing_auto.py --cookie "..." run

    # 3) 极速模式（每个视频 1~2 次请求直接补满，速度快但请求特征明显）
    python wenjing_auto.py --cookie "..." run --mode fast

    # 多门课
    python wenjing_auto.py --cookie "..." run --course 1 --course 2

只依赖 Python 3.7+ 标准库，无需 pip install。
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Windows 控制台默认 GBK，中文会变成乱码，这里切到 UTF-8
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

API = "https://php.wenjingketang.com"
ORIGIN = "https://school.wenjingketang.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class ApiError(RuntimeError):
    def __init__(self, code, msg):
        super().__init__("API 返回 code=%s msg=%s" % (code, msg))
        self.code = code
        self.msg = msg


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def api_call(path, payload=None, token=None, timeout=25, retries=3, quiet=False):
    """调用 php.wenjingketang.com 的接口，返回 data 字段。"""
    url = API + path
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": ORIGIN,
        "Referer": ORIGIN + "/",
        "User-Agent": UA,
        "Guard": "user",
        "Client-Type": "pc",
    }
    if token:
        headers["Authorization"] = "Bearer " + token

    last_err = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(
            url, data=body, headers=headers,
            method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            last_err = "HTTP %s" % e.code
            raw = e.read().decode("utf-8", "replace") if e.fp else ""
        except Exception as e:                      # 网络抖动
            last_err = repr(e)
            if attempt < retries:
                time.sleep(1.5 * attempt)
                continue
            raise RuntimeError("请求失败：%s  (%s)" % (path, last_err))

        try:
            obj = json.loads(raw)
        except ValueError:
            if attempt < retries:
                time.sleep(1.5 * attempt)
                continue
            raise RuntimeError("返回不是 JSON：%s ... %s" % (path, raw[:200]))

        code = obj.get("code")
        if code == 0:
            return obj.get("data")
        if code == 401:
            raise ApiError(code, obj.get("msg") or obj.get("message") or "登录失效")
        if attempt < retries and code in (206, 500, 502, 503):
            time.sleep(1.5 * attempt)
            continue
        raise ApiError(code, obj.get("msg") or obj.get("message") or "")


# --------------------------------------------------------------------------
# 凭证
# --------------------------------------------------------------------------
def token_from_cookie(cookie_text):
    """
    站点把登录态存在 Cookie user_token 里，形如：
        think:{"token":{"access_token":"xxx","refresh_token":"yyy",...}}
    前端 axios 拦截器就是 split('think:')[1] 后取 token.access_token。
    """
    if not cookie_text:
        return None
    m = re.search(r"(?:^|[;\s])user_token=([^;]+)", cookie_text)
    if not m:
        return None
    raw = urllib.parse.unquote(m.group(1).strip())
    if "think:" in raw:
        raw = raw.split("think:", 1)[1]
    try:
        obj = json.loads(raw)
    except ValueError:
        # 有些环境里 user_token 直接就是裸 JWT
        if raw.count(".") == 2 and len(raw) > 40:
            return raw
        return None
    tok = obj.get("token") if isinstance(obj, dict) else None
    if isinstance(tok, dict):
        return tok.get("access_token") or tok.get("token")
    if isinstance(tok, str):
        return tok
    if isinstance(obj, dict) and obj.get("access_token"):
        return obj["access_token"]
    return None


def resolve_token(args):
    if args.token:
        return args.token.strip()
    cookie = args.cookie or os.environ.get("WJ_COOKIE", "")
    if not cookie and os.path.exists("cookie.txt"):
        with open("cookie.txt", "r", encoding="utf-8", errors="replace") as fh:
            cookie = fh.read()
    tok = token_from_cookie(cookie)
    if not tok:
        sys.exit("没拿到 access_token。请用 --cookie 传入完整 Cookie（含 user_token=...），"
                 "或用 --token 直接传 Bearer 后面的串。")
    return tok


# --------------------------------------------------------------------------
# 业务
# --------------------------------------------------------------------------
def course_info(course_id, token):
    q = urllib.parse.urlencode({"course_id": course_id})
    return api_call("/school/userCourse/info?" + q, token=token)


def video_index(course_id, token):
    return api_call("/school/resource/videoIndex", {"course_id": course_id}, token=token)


def flatten(index_data):
    """把 [{chapter_id, fullchapter, video_all:[...]}] 拉平成一维有序列表。"""
    out = []
    for ch in (index_data or {}).get("list") or []:
        cname = ch.get("fullchapter") or ch.get("chapter_title") or ch.get("chapter") or ""
        for v in ch.get("video_all") or []:
            out.append({
                "avid": v.get("avid"),
                "title": (v.get("title") or "").strip(),
                "chapter": cname,
                "hours": v.get("hours") or "",
                "lengths": _to_int(v.get("lengths")),
                "studytime": _to_int(v.get("studytime")),
                "isfirst": v.get("isfirst"),
            })
    return out


def _to_int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def hms(sec):
    sec = max(0, int(sec))
    return "%d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


def bar(ratio, width=24):
    ratio = min(1.0, max(0.0, ratio))
    full = int(round(ratio * width))
    return "[" + "#" * full + "." * (width - full) + "] %5.1f%%" % (ratio * 100)


def record_video(course_id, avid, studytime, token):
    return api_call("/school/resource/videoRecord",
                    {"course_id": course_id, "avid": avid, "studytime": int(studytime)},
                    token=token)


# --------------------------------------------------------------------------
# 命令：list
# --------------------------------------------------------------------------
def cmd_list(args):
    token = resolve_token(args)
    for course_id in args.course:
        info = course_info(course_id, token) or {}
        idx = video_index(course_id, token) or {}
        vids = flatten(idx)

        print("=" * 78)
        print("课程 #%s  %s" % (course_id, info.get("course_name") or info.get("name") or ""))
        print("总体进度：%s   视频数：%s" % (
            idx.get("video_schedule", info.get("video_schedule", "?")),
            idx.get("video_num", len(vids))))
        if idx.get("can_study") in (0, False):
            print("!! can_study=%s  学习提示：%s" % (idx.get("can_study"), idx.get("study_tips")))
        print("=" * 78)

        total = sum(v["lengths"] for v in vids) or 1
        done = sum(min(v["studytime"], v["lengths"]) for v in vids)
        print("总时长 %s ，已记录 %s ，%s" % (hms(total), hms(done), bar(done / total)))
        print("-" * 78)

        cur_ch = None
        for v in vids:
            if v["chapter"] != cur_ch:
                cur_ch = v["chapter"]
                print("\n[%s]" % cur_ch)
            ratio = (v["studytime"] / v["lengths"]) if v["lengths"] else 0
            flag = "OK " if v["lengths"] and v["studytime"] >= v["lengths"] else "   "
            print("  %s avid=%-8s %-34s %s %s/%s" % (
                flag, v["avid"], v["title"][:34], bar(ratio, 12),
                hms(v["studytime"]), hms(v["lengths"])))
        print()


# --------------------------------------------------------------------------
# 命令：run
# --------------------------------------------------------------------------
def cmd_run(args):
    token = resolve_token(args)
    grand = {"videos": 0, "requests": 0, "failed": 0, "skipped": 0}

    for course_id in args.course:
        info = course_info(course_id, token) or {}
        idx = video_index(course_id, token) or {}

        if idx.get("can_study") in (0, False):
            print("跳过课程 #%s：can_study=%s  提示：%s" % (
                course_id, idx.get("can_study"), idx.get("study_tips")))
            continue

        vids = flatten(idx)
        print("=" * 78)
        print("课程 #%s  %s   共 %d 个视频" % (
            course_id, info.get("course_name") or info.get("name") or "", len(vids)))
        print("=" * 78)

        todo = [v for v in vids
                if v["lengths"] > 0 and v["studytime"] < v["lengths"]]
        skipped = len(vids) - len(todo)
        grand["skipped"] += skipped
        print("已完成 %d 个，待补 %d 个，模式=%s 步长=%ds 间隔=%.1fs\n" % (
            skipped, len(todo), args.mode, args.step, args.interval))

        for i, v in enumerate(todo, 1):
            target = v["lengths"]
            start = v["studytime"]
            tag = "[%d/%d] avid=%s %s" % (i, len(todo), v["avid"], v["title"][:30])
            print("%s  %s -> %s" % (tag, hms(start), hms(target)))

            if args.dry_run:
                print("    (dry-run，未发请求)")
                continue

            try:
                if args.mode == "fast":
                    # 极速：先报一个中间值，再报满，尽量贴合"有播放行为"的形状
                    mid = max(start + args.step, target // 2)
                    if mid < target:
                        record_video(course_id, v["avid"], mid, token)
                        grand["requests"] += 1
                        time.sleep(args.interval)
                    record_video(course_id, v["avid"], target, token)
                    grand["requests"] += 1
                else:
                    # 拟真：从当前进度按固定步长递增上报
                    t = start
                    while t < target:
                        t = min(t + args.step, target)
                        record_video(course_id, v["avid"], t, token)
                        grand["requests"] += 1
                        if args.quiet:
                            sys.stdout.write("\r    %s / %s" % (hms(t), hms(target)))
                            sys.stdout.flush()
                        time.sleep(args.interval)
                    if not args.quiet:
                        print("    已上报至 %s" % hms(target))
                    else:
                        print("")
                grand["videos"] += 1
            except ApiError as e:
                grand["failed"] += 1
                print("    !! 失败：%s" % e)
                if e.code == 401:
                    sys.exit("登录态失效，请重新复制 Cookie / token。")
            except RuntimeError as e:
                grand["failed"] += 1
                print("    !! 网络失败：%s" % e)

        # 复核
        try:
            idx2 = video_index(course_id, token) or {}
            print("\n复核：课程进度 video_schedule=%s" % idx2.get("video_schedule"))
        except Exception as e:
            print("\n复核失败：%r" % (e,))
        print()

    print("=" * 78)
    print("完成：处理视频 %d 个，请求 %d 次，跳过 %d 个，失败 %d 个" % (
        grand["videos"], grand["requests"], grand["skipped"], grand["failed"]))
    if grand["failed"]:
        print("有失败项，稍后重跑同一条命令即可只补剩下的（已完成的会自动跳过）。")
    print("=" * 78)


# --------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(
        description="文旌课堂学习进度自动补齐（本地学习辅助脚本）")
    p.add_argument("action", choices=["list", "run"], help="list=只看目录与进度；run=执行补齐")
    p.add_argument("--cookie", default="", help="浏览器里复制的完整 Cookie 字符串（含 user_token）")
    p.add_argument("--token", default="", help="直接给 Authorization: Bearer 后面的 access_token")
    p.add_argument("--course", type=int, action="append",
                   help="course_id，可重复；默认 1")
    p.add_argument("--mode", choices=["sim", "fast"], default="sim",
                   help="sim=拟真步进（默认）；fast=极速补满")
    p.add_argument("--step", type=int, default=20, help="拟真模式每次前进的秒数，默认 20")
    p.add_argument("--interval", type=float, default=1.0, help="每次请求间隔秒，默认 1.0")
    p.add_argument("--dry-run", action="store_true", help="只打印计划，不发写请求")
    p.add_argument("--quiet", action="store_true", help="进度条内联刷新，少刷屏")
    args = p.parse_args()

    if not args.course:
        args.course = [1]

    if args.action == "list":
        cmd_list(args)
    else:
        cmd_run(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n已中断。已上报的进度都已落库，重跑会从断点继续。")
    except ApiError as e:
        sys.exit("接口错误：%s" % e)
