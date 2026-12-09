#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wj_tui.py —— 文旌课堂工具的中文菜单程序（双击即用）
====================================================
不用记命令，双击「文旌课堂.cmd」就进菜单：
    1 添加账号   2 账号列表   3 切换账号   4 校验全部   5 删除账号
    6 补课程进度  7 看日志     8 打开面板   0 退出

底层还是 wj_core：跟命令行版共用同一份 accounts.json 和日志，混用没问题。
零第三方依赖。
"""

import os
import sys
import threading
import time
import urllib.parse
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wj_core as core
from wj_core import (ApiError, AuthExpired, CookieFormatError, NetworkError,
                     WJError, mask)

VERSION = "1.0"
DEFAULT_PORT = 8899


# ==========================================================================
# 界面小工具
# ==========================================================================
W = 74


def clear():
    # 重定向到管道/文件时不要发 cls，否则会留下一个换页符
    if not sys.stdout.isatty():
        return
    os.system("cls" if os.name == "nt" else "clear")


def dw(s):
    """显示宽度：中文按 2 格算（否则框线对不齐）。"""
    return sum(2 if ord(c) > 127 else 1 for c in str(s))


def pad(s, width):
    s = str(s)
    return s + " " * max(0, width - dw(s))


def hr(ch="─"):
    print(ch * W)


def title(text):
    print()
    hr("═")
    print("  " + text)
    hr("═")


def ask(prompt, default=""):
    try:
        s = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(0)
    return s or default


def ask_pwd(prompt):
    """读密码不回显；管道/非 tty 环境下退化成普通读取（getpass 在 Windows
    上会直接去开控制台，重定向 stdin 时会一直卡住，所以必须先判 isatty）。"""
    if not sys.stdin.isatty():
        return ask(prompt)
    try:
        import getpass
        return getpass.getpass(prompt)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(0)
    except Exception:
        return ask(prompt)


def pause(text="按回车返回菜单 "):
    try:
        input(text)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(0)


def ask_yes(prompt, default=False):
    s = ask("%s [%s] " % (prompt, "Y/n" if default else "y/N")).lower()
    if not s:
        return default
    return s in ("y", "yes", "是", "1")


def hms(sec):
    sec = max(0, int(sec))
    return "%d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


def status_cn(s):
    return {"ok": "有效", "invalid": "已失效", "unknown": "未校验",
            "error": "异常"}.get(s, s or "-")


# ==========================================================================
# 程序主体
# ==========================================================================
class App:
    def __init__(self, home=None, level="INFO", encrypt=None):
        self.logger, self.store, self.client = core.build(
            home=home, level=level, encrypt=encrypt, quiet=True)
        self.home = self.logger.home
        self.panel_url = None
        self._panel = None

    # ---- 头顶状态条 ----
    def header(self):
        clear()
        rows = self.store.all()
        cur = next((r for r in rows if r["current"]), None)
        inner = W - 2
        print("╔" + "═" * inner + "╗")
        print("║" + pad("  文旌课堂 · 账号与进度工具  v%s" % VERSION, inner) + "║")
        print("╠" + "═" * inner + "╣")
        line1 = "  账号 %d 个" % len(rows) + (
            "   当前：%s（%s）" % (cur["alias"] or cur["id"],
                                status_cn(cur["status"])) if cur else "   当前：无")
        print("║" + pad(line1, inner) + "║")
        print("║" + pad("  数据目录：" + self.home, inner) + "║")
        if self.panel_url:
            print("║" + pad("  面板运行中：" + self.panel_url, inner) + "║")
        print("╚" + "═" * inner + "╝")

    def menu(self):
        self.header()
        print("""
   [1] 添加账号          [2] 账号列表
   [3] 切换账号          [4] 校验全部账号
   [5] 删除账号          [6] 补课程进度
   [7] 看日志            [8] 打开本地面板
   [9] 环境体检          [0] 退出
""")

    # ---- 1 添加账号 ----
    def add(self):
        title("添加账号")
        print("  [1] 账号密码  —— 手机号 + 密码，token 过期会自动重登（推荐）")
        print("  [2] 粘贴 Cookie —— 微信扫码 / 验证码登录的走这条")
        print()
        mode = (ask("  选择（1/2，回车=1）：") or "1").strip()
        alias = ask("  别名（便于区分，回车跳过）：").strip()

        if mode.startswith("2"):
            print("  取 Cookie：登录后按 F12 → Network → 点任一 php.wenjingketang.com 请求")
            print("           → Request Headers → 复制整条 Cookie（含 user_token=think:...）")
            print("  粘贴 Cookie（整条，回车结束）：")
            cookie = ask("  > ")
            if not cookie:
                print("\n  !! 没输入 Cookie，已取消。")
                return pause()
            try:
                acc_id = self.store.add(alias, cookie, use=True)
            except CookieFormatError as e:
                self.logger.error("账号添加被拒绝", reason=core.short_reason(e))
                print("\n  !! Cookie 格式不对，未保存：")
                print("     " + str(e))
                return pause()
            print("\n  √ 已保存 %s（%s），并设为当前账号" % (acc_id, alias or "未命名"))
        else:
            user = ask("  手机号 / 账号：").strip()
            if not user:
                print("\n  !! 没输入账号，已取消。")
                return pause()
            pwd = ask_pwd("  密码（不回显）：")
            if not pwd:
                print("\n  !! 没输入密码，已取消。")
                return pause()
            print("\n  正在登录 %s …" % core.mask_user(user))
            try:
                acc_id, data = self.client.login(user, pwd.strip(),
                                                 alias=alias or None, use=True)
            except (NetworkError, ApiError) as e:
                self.logger.error("账号密码登录失败", account=mask(user),
                                  reason=core.short_reason(e))
                print("\n  !! 登录失败：%s" % e)
                print("     确认手机号/密码无误；也可以改用 [2] 粘贴 Cookie。")
                return pause()
            exp = (data.get("token") or {}).get("expires_in")
            print("  √ 登录成功，已保存 %s（%s），并设为当前账号"
                  % (acc_id, alias or "未命名"))
            print("    token 约 %s 秒后过期，届时会用这组账号密码自动重登。" % exp)

        print("\n  正在校验 …")
        try:
            res = self.client.verify(acc_id)
        except (NetworkError, ApiError) as e:
            print("  校验没做完：%s" % e)
            print("  账号已存下，网络恢复后用 [4] 再校验。")
            return pause()
        if res["ok"]:
            print("  √ 校验通过：%s" % res["msg"])
        else:
            print("  × 校验失败：%s" % res["msg"])
        pause()

    # ---- 2 列表 ----
    def list(self):
        title("账号列表")
        rows = self.store.all()
        if not rows:
            print("  还没有账号，先用 [1] 添加。")
            return pause()
        cells = [("", 1), ("#", 2), ("ID", 10), ("别名", 10),
                 ("状态", 7), ("创建时间", 19), ("token", 14)]
        print("".join(pad(c, w) + " " for c, w in cells))
        hr()
        for r in rows:
            row = [("*" if r["current"] else " ", 1), (r["index"], 2),
                   (r["id"], 10), ((r["alias"] or "-")[:10], 10),
                   (status_cn(r["status"]), 7), (r["created_at"], 19),
                   (r["token"], 14)]
            print("".join(pad(c, w) + " " for c, w in row))
        hr()
        print("  * = 当前账号     token / cookie 一律打码，原文只在本地账号文件里")
        return pause()

    # ---- 3 切换 ----
    def use(self):
        title("切换账号")
        rows = self.store.all()
        if not rows:
            print("  还没有账号。")
            return pause()
        for r in rows:
            print("   [%d] %s  %s  %s" % (r["index"], r["alias"] or "(未命名)",
                                          r["id"], status_cn(r["status"])))
        ref = ask("\n  输入序号 / ID / 别名：")
        if not ref:
            return
        try:
            rid = self.store.use(ref)
        except WJError as e:
            print("\n  !! %s" % e)
            return pause()
        rec, _, _ = self.store.get(rid)
        print("\n  √ 已切换到 %s（%s）" % (rid, rec.get("alias")))
        pause()

    # ---- 4 校验全部 ----
    def check(self):
        title("校验全部账号")
        rows = self.store.all()
        if not rows:
            print("  还没有账号。")
            return pause()
        bad = 0
        for r in rows:
            print("   %-10s %-10s " % (r["id"], (r["alias"] or "-")[:10]), end="",
                  flush=True)
            try:
                res = self.client.verify(r["id"])
            except NetworkError as e:
                print("网络不通：%s" % e)
                bad += 1
                continue
            if res["ok"]:
                print("√ 有效（code=%s）" % res["code"])
            else:
                print("× 失效 —— 账号密码登录的会自动重登；Cookie 登录的请用 [1] 重新添加")
                bad += 1
        print()
        print("  共 %d 个，异常 %d 个。" % (len(rows), bad))
        pause()

    # ---- 5 删除 ----
    def rm(self):
        title("删除账号")
        rows = self.store.all()
        if not rows:
            print("  还没有账号。")
            return pause()
        for r in rows:
            print("   [%d] %s  %s" % (r["index"], r["alias"] or "(未命名)", r["id"]))
        ref = ask("\n  要删除哪个（序号/ID/别名）：")
        if not ref:
            return
        try:
            rec, _, _ = self.store.get(ref)
        except WJError as e:
            print("\n  !! %s" % e)
            return pause()
        if not ask_yes("\n  确认删除 %s（%s）？" % (rec["id"], rec.get("alias"))):
            print("  已取消。")
            return pause()
        self.store.remove(ref)
        print("\n  √ 已删除，剩余 %d 个账号。" % len(self.store.all()))
        pause()

    # ---- 6 补进度 ----
    def fill(self):
        title("补课程进度")
        if not self.store.all():
            print("  还没有账号，先用 [1] 添加。")
            return pause()
        cid = ask("  课程 ID（URL 里 course_id=，回车用 1）：", "1")
        try:
            cid = int(cid)
        except ValueError:
            print("\n  !! 课程 ID 必须是数字。")
            return pause()

        print("\n  正在拉取课程目录 …")
        try:
            idx = self.client.video_index(cid) or {}
        except AuthExpired as e:
            print("\n  !! %s" % e)
            return pause()
        except (ApiError, NetworkError) as e:
            print("\n  !! 拉取失败：%s" % e)
            return pause()

        if idx.get("can_study") in (0, False):
            print("\n  !! 课程当前不可学：can_study=%s  %s"
                  % (idx.get("can_study"), idx.get("study_tips")))
            return pause()

        vids = []
        for ch in idx.get("list") or []:
            for v in ch.get("video_all") or []:
                vids.append({
                    "avid": v.get("avid"),
                    "title": (v.get("title") or "").strip(),
                    "chapter": ch.get("fullchapter") or "",
                    "lengths": _int(v.get("lengths")),
                    "studytime": _int(v.get("studytime")),
                })
        todo = [v for v in vids if v["lengths"] > 0 and v["studytime"] < v["lengths"]]

        print("  课程 #%d  共 %d 节，待补 %d 节，总进度 %s%%"
              % (cid, len(vids), len(todo), idx.get("video_schedule")))
        if not todo:
            print("\n  √ 已经全部看完了，不用补。")
            return pause()

        print("\n  选择方式：")
        print("   [1] 试跑（只补前 1 节）")
        print("   [2] 快速补齐（几秒一节）")
        print("   [3] 模拟观看（每 20 秒上报一次，间隔 1 秒）")
        mode = ask("  选（回车=1）：", "1")

        if mode == "1":
            todo = todo[:1]
            step, interval, sim = 0, 0, False
        elif mode == "3":
            step, interval, sim = 20, 1.0, True
        else:
            step, interval, sim = 0, 0, False

        print()
        ok = 0
        try:
            for i, v in enumerate(todo, 1):
                print("  [%d/%d] %-8s %-22s %s → %s"
                      % (i, len(todo), v["avid"], v["title"][:22],
                         hms(v["studytime"]), hms(v["lengths"])), end="", flush=True)
                if sim:
                    t = v["studytime"]
                    while t < v["lengths"]:
                        t = min(t + step, v["lengths"])
                        self.client.video_record(cid, v["avid"], t)
                        time.sleep(interval)
                else:
                    self.client.video_record(cid, v["avid"], v["lengths"])
                print("  √")
                ok += 1
        except AuthExpired as e:
            print("\n\n  !! %s" % e)
            return pause()
        except (ApiError, NetworkError) as e:
            print("\n\n  !! 中断：%s" % e)
            return pause()
        except KeyboardInterrupt:
            print("\n\n  已中断，已完成的 %d 节保持有效。" % ok)
            return pause()

        print("\n  √ 完成 %d/%d 节。可以到课程页面刷新看进度。" % (ok, len(todo)))
        pause()

    # ---- 7 日志 ----
    def logs(self):
        title("日志")
        recs = self.logger.read_recent(limit=40)
        if not recs:
            print("  暂无日志。")
            return pause()
        print("  %-19s %-5s %-14s %-10s %s" % ("时间", "级别", "事件", "账号", "详情"))
        hr()
        for r in reversed(recs):
            extra = []
            for k in ("path", "code", "elapsed_ms", "attempt", "note", "reason"):
                if r.get(k) is not None:
                    extra.append("%s=%s" % (k, r[k]))
            print("  %-19s %-5s %-14s %-10s %s"
                  % (r.get("ts", "")[11:], r.get("level"), r.get("event"),
                     r.get("account"), " ".join(extra)[:52]))
        hr()
        print("  完整日志：%s" % self.logger.log_dir)
        pause()

    # ---- 8 面板 ----
    def panel(self):
        title("本地 Web 面板")
        if self.panel_url:
            print("  已经在运行：%s" % self.panel_url)
            if ask_yes("  重新打开浏览器？", True):
                webbrowser.open(self.panel_url)
            return pause()

        import wj_web
        from http.server import ThreadingHTTPServer
        port = DEFAULT_PORT
        httpd = None
        for p in range(DEFAULT_PORT, DEFAULT_PORT + 6):
            try:
                wj_web.STATE.update({"logger": self.logger, "store": self.store,
                                     "client": self.client, "home": self.home})
                httpd = ThreadingHTTPServer(("127.0.0.1", p), wj_web.Handler)
                port = p
                break
            except OSError:
                continue
        if httpd is None:
            print("  !! %d-%d 端口都被占用，面板起不来。"
                  % (DEFAULT_PORT, DEFAULT_PORT + 5))
            return pause()

        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self._panel = httpd
        self.panel_url = "http://127.0.0.1:%d" % port
        self.logger.info("面板启动", note=self.panel_url)
        print("  √ 面板已启动：%s" % self.panel_url)
        print("    浏览器会自动打开；关掉这个窗口面板就停了。")
        webbrowser.open(self.panel_url)
        pause()

    # ---- 9 体检 ----
    def doctor(self):
        title("环境体检")
        print("  Python      : %s" % sys.version.split()[0])
        print("  数据目录    : %s" % self.home)
        print("  账号文件    : %s" % self.store.path)
        print("  日志目录    : %s" % self.logger.log_dir)
        print("  加密方式    : %s" % self.store.sealer.mode)
        print("  接口 Base   : %s" % self.client.api_base)
        print("  账号数量    : %d" % len(self.store.all()))
        ok = True
        try:
            self.logger.info("体检探针", note="tui")
            print("  日志写入    : √")
        except Exception as e:
            ok = False
            print("  日志写入    : × %s" % e)
        try:
            n = len(os.listdir(self.logger.log_dir))
            print("  日志文件数  : %d" % n)
        except OSError as e:
            ok = False
            print("  日志文件数  : × %s" % e)
        print()
        print("  结论：%s" % ("正常" if ok else "有项目需要处理"))
        pause()

    # ---- 主循环 ----
    def run(self):
        actions = {"1": self.add, "2": self.list, "3": self.use, "4": self.check,
                   "5": self.rm, "6": self.fill, "7": self.logs, "8": self.panel,
                   "9": self.doctor}
        while True:
            self.menu()
            try:
                cmd = input("  请选择 > ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if cmd in ("0", "q", "Q", "exit"):
                break
            fn = actions.get(cmd)
            if not fn:
                continue
            try:
                fn()
            except AuthExpired as e:
                print("\n  !! %s" % e)
                pause()
            except NetworkError as e:
                print("\n  !! 网络失败：%s" % e)
                pause()
            except ApiError as e:
                print("\n  !! 接口错误：%s" % e)
                pause()
            except WJError as e:
                print("\n  !! %s" % e)
                pause()
            except KeyboardInterrupt:
                print("\n  已中断。")
                pause()
        clear()
        print("\n  再见。数据在 %s\n" % self.home)


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def main():
    home = os.environ.get("WJ_HOME") or None
    encrypt = os.environ.get("WJ_ENCRYPT") or "plain"
    app = App(home=home, level="INFO", encrypt=encrypt)
    try:
        app.run()
    except SystemExit:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

