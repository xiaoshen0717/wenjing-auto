# -*- coding: utf-8 -*-
"""
wj_gui.py —— 文旌课堂助手（图形界面，打包成 exe 用）
====================================================
形态参考「学习通助手」这类工具：一个窗口管全部，点开始就在后台跑，
不弹任何黑窗口（exe 用 --windowed 打包，进程里根本没有控制台）。

界面结构：
    左栏  账号：列表 / 添加 / 切换 / 删除
    右栏  刷课：课程 ID / 模式 / 开始 / 停止 / 进度条 / 日志
    底部  状态栏

所有网络调用都在后台线程，界面不卡；日志既写文件也进窗口。
"""

import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _exe_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _safe_write(name, text):
    """
    找一个真能写的目录落盘：%TEMP% → exe 同级 → 数据目录。
    受限账户 / 安全软件 / 域策略下 %TEMP% 可能写不进去，不能只认一个地方。
    """
    import tempfile
    cands = []
    try:
        cands.append(os.path.join(tempfile.gettempdir(), name))
    except Exception:
        pass
    cands.append(os.path.join(_exe_dir(), name))
    home = os.environ.get("WJ_HOME")
    if home:
        cands.append(os.path.join(home, name))
    for path in cands:
        try:
            d = os.path.dirname(path)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
            return path
        except OSError:
            continue
    return ""


# 打包后排错用：设 WJ_DEBUG_PROBE=1（或 WJ_SELFTEST=1）就记录一次启动现场
if os.environ.get("WJ_DEBUG_PROBE") or os.environ.get("WJ_SELFTEST"):
    _safe_write("wj_gui_probe.txt",
                "argv=%r\nfrozen=%r\nexe=%r\ncwd=%r\ntemp=%r\n"
                % (sys.argv, getattr(sys, "frozen", False),
                   getattr(sys, "executable", ""), os.getcwd(),
                   __import__("tempfile").gettempdir()))

import wj_core as core

APP_NAME = "文旌课堂助手"
VERSION = "1.0"

# 方式 → 中文说明（日志、提示共用）
_MODE_CN = {
    "trial": "试跑 1 节",
    "fast": "快速补齐",
    "sim": "模拟进度",
    "real": "模拟真人",
    "live": "真播（浏览器）",
}

BG = "#f5f6f8"
CARD = "#ffffff"
INK = "#1f2328"
MUTED = "#6b7280"
ACCENT = "#2563eb"
GREEN = "#16a34a"
RED = "#dc2626"


# ==========================================================================
class App:
    def __init__(self, root):
        self.root = root
        self.logger, self.store, self.client = core.build(
            level="INFO", quiet=True, console=False)
        self.q = queue.Queue()          # 后台线程 → 界面
        self.logs = {}                  # 账号 id → 日志行（按账号分开存）
        self.alias_of = {}              # 账号 id → 别名（日志前缀用）
        self.logger.sink = self._on_log  # 每条日志实时进界面
        self.worker = None
        self.stop_evt = threading.Event()
        self.running = False
        self.done = 0
        self.total = 0

        # 「方式」全应用共用一份：课程任务页与账号与刷课页看到的是同一个选择，
        # 否则在任务页选好"模拟真人"，切到账号页点"全部账号同时刷"仍会跑默认值。
        self.mode = tk.StringVar(value="fast")
        self._init_style()
        self._build()
        self._load_accounts()
        self._append("数据目录：%s" % os.path.abspath(self.logger.home))
        self._append("已载入账号 %d 个" % len(self.store.all()))
        self.root.after(120, self._drain)
        if os.environ.get("WJ_AUTOSCAN") == "1" and getattr(self, "task_page", None):
            self.root.after(900, self.task_page.scan)

    # ---------------- 外观 ----------------
    def _init_style(self):
        s = getattr(self.root, "wj_scale", 1.0)
        self.root.title("%s v%s" % (APP_NAME, VERSION))
        self.root.geometry("%dx%d" % (int(1060 * s), int(762 * s)))
        self.root.minsize(int(1000 * s), int(660 * s))
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(default=_icon_path())
        except Exception:
            pass
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=BG, foreground=INK, font=("Microsoft YaHei UI", 9))
        st.configure("Card.TFrame", background=CARD)
        st.configure("Card.TLabel", background=CARD, foreground=INK)
        st.configure("Hint.TLabel", background=CARD, foreground=MUTED)
        st.configure("Status.TLabel", background=BG, foreground=MUTED)
        st.configure("Title.TLabel", background=BG, foreground=INK,
                     font=("Microsoft YaHei UI", 13, "bold"))
        st.configure("TButton", padding=(10, 5))
        st.configure("Go.TButton", padding=(14, 7),
                     font=("Microsoft YaHei UI", 9, "bold"))
        st.configure("Treeview", background=CARD, fieldbackground=CARD,
                     rowheight=26, borderwidth=0)
        st.configure("Treeview.Heading", font=("Microsoft YaHei UI", 9, "bold"))

    def _card(self, parent, title):
        outer = ttk.Frame(parent, style="Card.TFrame", padding=14)
        ttk.Label(outer, text=title, style="Card.TLabel",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        body = ttk.Frame(outer, style="Card.TFrame")
        body.pack(fill="both", expand=True, pady=(10, 0))
        return outer, body

    def _build(self):
        # ---- 顶部标题 ----
        head = ttk.Frame(self.root, padding=(16, 12, 16, 4))
        head.pack(fill="x")
        ttk.Label(head, text=APP_NAME, style="Title.TLabel").pack(side="left")
        ttk.Label(head, text="  账号管理 · 进度补齐 · 全程留痕",
                  style="Status.TLabel").pack(side="left", pady=(6, 0))
        ttk.Button(head, text="内置浏览器", command=self._open_embedded).pack(side="right", padx=6)
        ttk.Button(head, text="浏览器登录", command=self._browser_login).pack(side="right", padx=6)
        ttk.Button(head, text="打开课程页", command=self._open_home).pack(side="right")
        ttk.Button(head, text="打开网页面板", command=self._open_panel).pack(side="right", padx=6)

        # ---- 主体：两个页签 ----
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.nb = nb
        page_tasks = ttk.Frame(nb)
        nb.add(page_tasks, text="    课程任务    ")
        page_old = ttk.Frame(nb)
        nb.add(page_old, text="    账号与刷课    ")

        try:
            import wj_taskview
            self.task_page = wj_taskview.TaskPage(page_tasks, self)
            self.task_page.pack(fill="both", expand=True)
        except Exception as e:                              # noqa: BLE001
            self.task_page = None
            ttk.Label(page_tasks, text="课程任务页加载失败：%r" % (e,)).pack(pady=20)

        main = ttk.Frame(page_old, padding=(8, 8, 8, 8))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=0, minsize=352)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        # 左：账号
        left, lbody = self._card(main, "账号")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        self.tree = ttk.Treeview(lbody, columns=("name", "login", "id", "status"),
                                 show="headings", height=9)
        self.tree.heading("name", text="账号")
        self.tree.heading("login", text="登录")
        self.tree.heading("id", text="ID")
        self.tree.heading("status", text="状态")
        self.tree.column("name", width=132, minwidth=100)
        self.tree.column("login", width=96, minwidth=84, anchor="center")
        self.tree.column("id", width=82, minwidth=76, anchor="center")
        self.tree.column("status", width=58, minwidth=54, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._sync_buttons())
        self.tree.bind("<Double-1>", lambda e: self._use_selected())

        btns = ttk.Frame(lbody, style="Card.TFrame")
        btns.pack(fill="x", pady=(10, 0))
        self.b_add = ttk.Button(btns, text="添加账号", command=self._add_dialog)
        self.b_add.pack(side="left")
        self.b_use = ttk.Button(btns, text="设为当前", command=self._use_selected)
        self.b_use.pack(side="left", padx=6)
        self.b_chk = ttk.Button(btns, text="校验", command=self._check_selected)
        self.b_chk.pack(side="left")
        self.b_del = ttk.Button(btns, text="删除", command=self._del_selected)
        self.b_del.pack(side="right")

        ttk.Label(lbody, style="Hint.TLabel", wraplength=320, justify="left",
                  text="Cookie 只保存在本机 accounts.json 里，界面上永远只显示打码值。"
                       "多账号可随时切换，互不影响。").pack(anchor="w", pady=(10, 0))

        # 右：刷课
        right, rbody = self._card(main, "刷课")
        right.grid(row=0, column=1, sticky="nsew")

        row1 = ttk.Frame(rbody, style="Card.TFrame")
        row1.pack(fill="x")
        ttk.Label(row1, text="课程 ID", style="Card.TLabel").pack(side="left")
        self.e_course = ttk.Entry(row1, width=8)
        self.e_course.insert(0, "1")
        self.e_course.pack(side="left", padx=(8, 18))
        ttk.Label(row1, style="Hint.TLabel",
                  text="取自网址 course_id= 后面的数字").pack(side="left")

        row2 = ttk.Frame(rbody, style="Card.TFrame")
        row2.pack(fill="x", pady=(12, 0))
        ttk.Label(row2, text="方式", style="Card.TLabel").pack(side="left")
        # 与课程任务页共用 self.mode（在 __init__ 里创建），不在这里再 new 一个
        for val, txt in (("trial", "试跑 1 节"), ("fast", "快速补齐"),
                         ("sim", "模拟 20s/次"), ("real", "模拟真人"),
                         ("live", "真播(浏览器)")):
            ttk.Radiobutton(row2, text=txt, value=val, variable=self.mode,
                            style="Card.TLabel").pack(side="left", padx=(10, 0))

        row3 = ttk.Frame(rbody, style="Card.TFrame")
        row3.pack(fill="x", pady=(14, 0))
        self.b_start = ttk.Button(row3, text="开始", style="Go.TButton",
                                  command=self._start)
        self.b_start.pack(side="left")
        self.b_stop = ttk.Button(row3, text="停止", command=self._stop,
                                 state="disabled")
        self.b_stop.pack(side="left", padx=8)
        self.b_all = ttk.Button(row3, text="全部账号同时刷",
                                command=self._start_all)
        self.b_all.pack(side="left", padx=(0, 8))
        self.b_redo = ttk.Button(row3, text="重刷已完成",
                                 command=self._redo_done)
        self.b_redo.pack(side="left", padx=(0, 8))
        self.v_silent = tk.BooleanVar(value=True)
        ttk.Checkbutton(row3, text="开始后最小化到后台（静默）",
                        variable=self.v_silent,
                        style="Card.TLabel").pack(side="left", padx=(14, 0))

        self.pb = ttk.Progressbar(rbody, mode="determinate", maximum=100)
        self.pb.pack(fill="x", pady=(14, 6))
        self.l_prog = ttk.Label(rbody, text="就绪", style="Hint.TLabel")
        self.l_prog.pack(anchor="w")

        logbar = ttk.Frame(rbody)
        logbar.pack(fill="x", pady=(8, 0))
        ttk.Label(logbar, text="日志", style="Hint.TLabel").pack(side="left")
        self.l_logacc = ttk.Label(logbar, text="（当前账号）", style="Hint.TLabel")
        self.l_logacc.pack(side="left", padx=(6, 0))
        self.v_logall = tk.BooleanVar(value=False)
        ttk.Checkbutton(logbar, text="看全部账号", variable=self.v_logall,
                        command=self._render_log, style="Card.TLabel").pack(side="right")

        self.txt = scrolledtext.ScrolledText(
            rbody, height=14, bg="#0f172a", fg="#e2e8f0", insertbackground="#e2e8f0",
            font=("Consolas", 9), relief="flat", padx=10, pady=8, wrap="word")
        self.txt.pack(fill="both", expand=True, pady=(10, 0))
        self.txt.configure(state="disabled")

        # ---- 状态栏 ----
        self.l_status = ttk.Label(self.root, text="", style="Status.TLabel",
                                  padding=(18, 6))
        self.l_status.pack(fill="x", side="bottom")
        ttk.Label(self.root, text="数据目录：%s" % os.path.abspath(self.logger.home),
                  style="Status.TLabel", padding=(18, 0, 18, 2)).pack(fill="x", side="bottom")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------- 账号 ----------------
    def _load_accounts(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        rows = self.store.all()
        self.alias_of = {r["id"]: (r["alias"] or r["id"]) for r in rows}
        for r in rows:
            self.tree.insert("", "end", iid=r["id"],
                             values=(("● " if r["current"] else "   ")
                                     + (r["alias"] or "(未命名)"),
                                     r.get("login_kind") or "Cookie",
                                     r["id"], _status_cn(r["status"])))
        cur = next((r for r in rows if r["current"]), None)
        if cur:
            self.tree.selection_set(cur["id"])
            self._set_status("当前账号：%s（%s）" % (cur["alias"], _status_cn(cur["status"])))
        else:
            self._set_status("还没有账号 —— 先点「添加账号」")
        self._sync_buttons()
        if getattr(self, "v_logall", None) is not None:
            self._render_log()          # 切号后日志框跟着换成该账号的
        self._sync_mode_from_plan()

    def _sync_mode_from_plan(self):
        """把「方式」对齐到当前账号已保存计划里的方式。

        这样你上次保存计划时选的「模拟真人」，重启后仍然是它，
        不会被默认值悄悄改回「快速补齐」；手动点过单选框后以你的选择为准。
        """
        try:
            acc = self.store.current_id()
            plan = (self.store.get_plan(acc) if acc else None) or {}
            m = plan.get("mode")
            if m in ("trial", "fast", "sim", "real", "live"):
                if self.mode.get() != m:
                    self.mode.set(m)
        except Exception:                                           # noqa: BLE001
            pass

    def _sync_buttons(self):
        has = bool(self.tree.selection())
        busy = self.running
        for b in (self.b_use, self.b_chk, self.b_del):
            b.configure(state="normal" if (has and not busy) else "disabled")
        self.b_add.configure(state="disabled" if busy else "normal")
        self.b_start.configure(state="disabled" if (busy or not self.store.all()) else "normal")
        self.b_stop.configure(state="normal" if busy else "disabled")
        b_all = getattr(self, "b_all", None)
        if b_all is not None:
            # 失效账号也能试（刷新状态用），但一个账号都没有时置灰
            b_all.configure(state="disabled" if (busy or not self.store.all()) else "normal")
        b_redo = getattr(self, "b_redo", None)
        if b_redo is not None:
            b_redo.configure(state="disabled" if (busy or not self.store.all()) else "normal")

    def _selected(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _add_dialog(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("添加账号")
        dlg.configure(bg=BG)
        dlg.geometry("%dx%d" % (int(640 * getattr(self.root, "wj_scale", 1.0)),
                                int(540 * getattr(self.root, "wj_scale", 1.0))))
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.update_idletasks()
        try:
            x = self.root.winfo_rootx() + (self.root.winfo_width() - dlg.winfo_width()) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - dlg.winfo_height()) // 3
            dlg.geometry("+%d+%d" % (max(0, x), max(0, y)))
        except Exception:
            pass

        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="别名（便于区分，可留空）").pack(anchor="w")
        e_alias = ttk.Entry(frm)
        e_alias.pack(fill="x", pady=(4, 10))

        nb = ttk.Notebook(frm)
        nb.pack(fill="both", expand=True)

        # ---- tab 1：账号密码 ----
        p1 = ttk.Frame(nb, padding=14)
        nb.add(p1, text="   账号密码   ")
        ttk.Label(p1, text="手机号 / 账号").pack(anchor="w")
        e_user = ttk.Entry(p1)
        e_user.pack(fill="x", pady=(4, 10))
        ttk.Label(p1, text="密码").pack(anchor="w")
        e_pwd = ttk.Entry(p1, show="*")
        e_pwd.pack(fill="x", pady=(4, 8))

        def _paste_pwd(_ev=None):
            try:
                e_pwd.insert("insert", dlg.clipboard_get())
            except Exception:
                pass
            return "break"

        # 有些系统策略会拦密码框的 Ctrl+V（WM_PASTE），这里自己接管一次
        _m = tk.Menu(p1, tearoff=0)
        _m.add_command(label="粘贴到密码框", command=_paste_pwd)
        e_pwd.bind("<Control-v>", _paste_pwd)
        e_pwd.bind("<Button-3>", lambda ev: _m.tk_popup(ev.x_root, ev.y_root))
        ttk.Label(p1, style="Hint.TLabel", wraplength=560, justify="left",
                  text="走网页登录同一个接口（/school/login，HTTPS）。密码只存在本机账号"
                       "文件里（按机器指纹加密），界面永远只显示打码后的账号。"
                       "token 过期后脚本会用这组账号密码自动重登。"
                  ).pack(anchor="w")

        # ---- tab 2：Cookie ----
        p2 = ttk.Frame(nb, padding=14)
        nb.add(p2, text="   粘贴 Cookie   ")
        ttk.Label(p2, style="Hint.TLabel", wraplength=560, justify="left",
                  text="微信扫码 / 短信验证码登录的同学走这条：登录后 F12 → Network → "
                       "点任一发往 php.wenjingketang.com 的请求 → Request Headers → "
                       "复制整条 Cookie（须含 user_token=think:…）"
                  ).pack(anchor="w", pady=(0, 6))
        t_cookie = tk.Text(p2, height=8, wrap="char", relief="solid", borderwidth=1,
                           font=("Consolas", 9), padx=8, pady=6)
        t_cookie.pack(fill="both", expand=True)

        v_auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, variable=v_auto,
                        text="添加成功后用浏览器打开课程页并注入登录态（可选，需 selenium）"
                        ).pack(anchor="w", pady=(8, 0))

        l_msg = ttk.Label(frm, text="", style="Hint.TLabel")
        l_msg.pack(anchor="w", pady=(8, 0))

        bar = ttk.Frame(frm)
        bar.pack(fill="x", pady=(10, 0))
        b_ok = ttk.Button(bar, text="保存并校验")
        b_ok.pack(side="right")
        ttk.Button(bar, text="取消", command=dlg.destroy).pack(side="right", padx=8)
        dlg.b_ok, dlg.l_msg = b_ok, l_msg

        def fail(txt):
            l_msg.configure(text=txt, foreground=RED)

        def verify_async(acc_id):
            if v_auto.get():
                self._browser_login_async(acc_id)

            def work():
                try:
                    res = self.client.verify(acc_id)
                except Exception as e:
                    res = {"ok": False, "code": "-", "msg": str(e)[:120]}
                self.q.put(("verified", acc_id, res, dlg))

            threading.Thread(target=work, daemon=True).start()

        def save_pwd():
            user = e_user.get().strip()
            pwd = e_pwd.get()
            if not user or not pwd:
                fail("请填写账号和密码")
                return
            b_ok.configure(state="disabled", text="登录中…")
            l_msg.configure(text="正在登录 %s …" % core.mask_user(user),
                            foreground=MUTED)

            def work():
                try:
                    acc_id, data = self.client.login(
                        user, pwd.strip(),
                        alias=e_alias.get().strip() or None, use=True)
                except Exception as e:
                    self.q.put(("login_failed", "%s" % e, dlg, None))
                    return
                exp = (data.get("token") or {}).get("expires_in")
                self.q.put(("msg", "INFO",
                            "登录成功 %s（token 约 %s 秒），正在校验 …" % (acc_id, exp),
                            None))
                try:
                    res = self.client.verify(acc_id)
                except Exception as e:
                    res = {"ok": False, "code": "-", "msg": str(e)[:120]}
                self.q.put(("verified", acc_id, res, dlg))

            threading.Thread(target=work, daemon=True).start()

        def save_cookie():
            cookie = t_cookie.get("1.0", "end").strip()
            if not cookie:
                fail("请先粘贴 Cookie")
                return
            try:
                acc_id = self.store.add(e_alias.get().strip(), cookie, use=True)
            except core.CookieFormatError as e:
                fail("Cookie 格式不对，未保存。%s" % str(e)[:120])
                return
            except core.WJError as e:
                fail("保存失败：%s" % e)
                return
            b_ok.configure(state="disabled", text="校验中…")
            self.q.put(("msg", "INFO", "已保存 %s，正在校验 …" % acc_id, None))
            verify_async(acc_id)

        def save():
            if nb.index(nb.select()) == 0:
                save_pwd()
            else:
                save_cookie()

        b_ok.configure(command=save)
        e_alias.focus_set()

    def _use_selected(self):
        rid = self._selected()
        if not rid:
            return
        try:
            self.store.use(rid)
        except core.WJError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        self._load_accounts()
        alias = rid
        try:
            alias = self.store.get(rid)[0].get("alias") or rid
        except core.WJError:
            pass
        self._append("切换当前账号 → %s" % alias)
        page = getattr(self, "task_page", None)
        if page is not None:
            page.reset("当前账号已切换 → %s，点「扫描全部课程」重新读取。" % alias)

    def _check_selected(self):
        rid = self._selected()
        if not rid:
            return
        self.b_chk.configure(state="disabled", text="校验中…")

        def _watchdog():
            # 防卡死：接口慢（超时 15s × 重试）时先说明情况，别让人以为死了
            try:
                if str(self.b_chk.cget("text")) == "校验中…":
                    self.b_chk.configure(state="normal", text="校验")
                    self._append("校验较慢（接口 25 秒没回），已恢复按钮；结果回来仍会写日志")
            except Exception:
                pass
        self.root.after(25000, _watchdog)

        def work():
            try:
                self.q.put(("checked", rid, self.client.verify(rid)))
            except Exception as e:
                self.q.put(("checked", rid, {"ok": False, "code": "-", "msg": str(e)[:120]}))

        threading.Thread(target=work, daemon=True).start()

    def _del_selected(self):
        rid = self._selected()
        if not rid:
            return
        rec, _, _ = self.store.get(rid)
        if not messagebox.askyesno(APP_NAME, "确认删除账号「%s」？" % (rec.get("alias") or rid)):
            return
        self.store.remove(rid)
        self._load_accounts()
        self._append("已删除账号 %s" % rid)

    # ---------------- 刷课 ----------------
    def _start(self):
        if self.running:
            return
        try:
            cid = int(self.e_course.get().strip() or 1)
        except ValueError:
            messagebox.showerror(APP_NAME, "课程 ID 必须是数字")
            return
        if not self.store.all():
            messagebox.showinfo(APP_NAME, "还没有账号，先添加一个。")
            return

        self.stop_evt.clear()
        self.running = True
        self.done = 0
        self.total = 0
        self.pb.configure(value=0)
        self._sync_buttons()
        self._append("开始：课程 #%d，方式=%s" % (cid, self.mode.get()))

        if self.v_silent.get():
            # 静默：缩到任务栏，界面上不留任何前景窗口
            self.root.iconify()

        self.worker = threading.Thread(target=self._run_fill, args=(cid, self.mode.get()),
                                      daemon=True)
        self.worker.start()

    def _start_all(self):
        # 多账号同时跑：日志默认切到"全部账号"，否则只看当前账号，看起来像只有一个号在跑
        try:
            if not self.v_logall.get():
                self.v_logall.set(True)
                self._render_log()
        except Exception:                                           # noqa: BLE001
            pass
        """多账号同时刷：每个账号一个线程，各自的课程/进度互不影响。"""
        if self.running:
            return
        accs = [a for a in self.store.all() if a["status"] != "invalid"]
        if not accs:
            messagebox.showinfo(APP_NAME, "没有可用账号（失效的先用「校验」重新登录）。")
            return
        mode = self.mode.get()
        self.stop_evt.clear()
        self.running = True
        self.acct_busy = {a["id"]: True for a in accs}
        self._all_left = len(accs)
        self._all_ok = 0
        self.pb.configure(value=0, maximum=len(accs))
        self._sync_buttons()
        self._append("开始：%d 个账号同时刷（方式=%s）" % (len(accs), mode))
        if self.v_silent.get():
            self.root.iconify()
        for a in accs:
            t = threading.Thread(target=self._run_account,
                                 args=(a["id"], a["alias"] or a["id"], mode),
                                 daemon=True)
            t.start()

    # ---------------- 重刷已完成 ----------------
    def _redo_done(self):
        """把当前账号里已完成的视频再上报一遍：只用来到刷新「最后学习时间」。"""
        acc = self._selected() or self.store.current_id()
        if not acc:
            messagebox.showinfo(APP_NAME, "先选一个账号。")
            return
        if self.running:
            messagebox.showinfo(APP_NAME, "正在跑，先点「停止」。")
            return
        rec = self.store.get(acc)
        alias = (rec[0].get("alias") if rec else "") or acc
        mode = self.mode.get()
        how = _MODE_CN.get(mode, mode)
        tip = ("模拟真人会按每节时长走一遍，43 节要好几个小时；"
               "换成「快速补齐」则每节只报一次，几分钟就完事。")
        if not messagebox.askyesno(
                "重刷已完成",
                "把「%s」里已完成的视频按「%s」重新上报一遍？\n\n"
                "· 完成度不会变，一直是 100%%\n"
                "· 只刷新“最后学习时间”，让记录看起来是分散学的\n"
                "· %s\n\n确定开始吗？" % (alias, how, tip)):
            return
        self.stop_evt.clear()
        self.running = True
        self._sync_buttons()
        self._append("开始重刷已完成：%s（方式=%s）" % (alias, how))
        if self.v_silent.get():
            self.root.iconify()
        threading.Thread(target=self._redo_worker, args=(acc, alias, mode),
                         daemon=True).start()

    def _redo_worker(self, acc_id, alias, mode):
        q = self.q
        ok = 0
        try:
            q.put(("acct_status", acc_id, "读取…", None))
            cl = self.client.course_list(account_ref=acc_id, limit=200) or {}
            done = []
            for c in cl.get("data") or []:
                cid = _int(c.get("course_id"))
                if not cid:
                    continue
                d = self.client.course_tasks(cid, account_ref=acc_id) or {}
                for t in d.get("tasks") or []:
                    ln = _int(t.get("lengths"))
                    st = _int(t.get("studytime"))
                    if ln > 0 and st >= ln:
                        done.append(t)
            if not done:
                q.put(("msg", "INFO", "[%s] 没有已完成的视频可重刷" % alias, acc_id))
                q.put(("acct_done", acc_id, 0, "无可重刷"))
                return
            q.put(("msg", "INFO", "[%s] 重刷 %d 节已完成视频（方式=%s）"
                   % (alias, len(done), _MODE_CN.get(mode, mode)), acc_id))
            self._redo_items_worker(done, acc_id, alias, mode)
        except core.AuthExpired as e:
            q.put(("acct_done", acc_id, ok, "登录失效：%s" % str(e)[:40]))
        except core.WJError as e:
            q.put(("acct_done", acc_id, ok, "失败：%s: %s"
                   % (type(e).__name__, str(e)[:36])))
        except Exception as e:                                      # noqa: BLE001
            q.put(("acct_done", acc_id, ok, "失败：%s: %s"
                   % (type(e).__name__, str(e)[:36])))

    def redo_items(self, items, label, mode):
        """对指定的一批节重刷（任务页「重刷勾选」用）。返回是否真的开始了。"""
        if self.running:
            messagebox.showinfo(APP_NAME, "正在跑，先点「停止」。")
            return False
        acc = self.store.current_id()
        if not acc:
            messagebox.showinfo(APP_NAME, "先添加并选中一个账号。")
            return False
        if not items:
            messagebox.showinfo(APP_NAME, "没有可重刷的节。")
            return False
        how = _MODE_CN.get(mode, mode)
        secs = sum(int(t.get("lengths") or 0) for t in items)
        est = ("模拟真人会按每节时长走一遍，合计约 %.1f 小时；"
               "换「快速补齐」则每节只报一次。" % (secs / 3600.0)) if secs else ""
        if not messagebox.askyesno(
                "重刷 %s" % label,
                "把 %s 重新上报一遍？\n\n"
                "· 完成度不变，一直是 100%%\n"
                "· 只刷新“最后学习时间”\n"
                "· 方式=%s\n"
                "· %s\n\n确定开始吗？" % (label, how, est)):
            return False
        self.stop_evt.clear()
        self.running = True
        self._sync_buttons()
        self._append("开始重刷：%s（方式=%s）" % (label, how))
        if self.v_silent.get():
            self.root.iconify()
        threading.Thread(target=self._redo_items_worker,
                         args=(items, acc, label, mode), daemon=True).start()
        return True

    def _redo_items_worker(self, items, acc_id, label, mode):
        q = self.q
        ok = 0
        try:
            for i, t in enumerate(items, 1):
                if self.stop_evt.is_set():
                    break
                q.put(("acct_status", acc_id, "重刷 %d/%d·%s"
                       % (i, len(items), (t.get("title") or "")[:10]), None))
                self._redrive_one(t, mode, acc_id)
                ok += 1
            q.put(("acct_done", acc_id, ok,
                   "重刷完成" if not self.stop_evt.is_set() else "已停止"))
        except core.AuthExpired as e:
            q.put(("acct_done", acc_id, ok, "登录失效：%s" % str(e)[:40]))
        except core.WJError as e:
            q.put(("acct_done", acc_id, ok, "失败：%s: %s"
                   % (type(e).__name__, str(e)[:36])))
        except Exception as e:                                      # noqa: BLE001
            q.put(("acct_done", acc_id, ok, "失败：%s: %s"
                   % (type(e).__name__, str(e)[:36])))

    def _redrive_one(self, t, mode, acc_id):
        """重刷一节：始终上报“已完成”的时长。模拟真人按时长铺开多次上报，
        其它方式只报一次；服务端保存的是较大值，完成度不会掉。"""
        cid = _int(t.get("course_id"))
        avid = str(t.get("avid") or "")
        total = _int(t.get("lengths")) or 0
        title = (t.get("title") or "")[:12]
        if total <= 0 or not avid:
            return
        if mode != "real":
            self.client.video_record(cid, avid, total, account_ref=acc_id)
            return
        step = float(getattr(core, "REAL_STEP", 10) or 10)
        waited = 0.0
        while waited < total and not self.stop_evt.is_set():
            self.client.video_record(cid, avid, total, account_ref=acc_id)
            self.q.put(("tip", "重刷中：%s · 保持 100%%（还剩 %d 分钟）"
                        % (title, int((total - waited) / 60)), acc_id))
            pause = min(step, total - waited)
            if self.stop_evt.wait(pause):
                break
            waited += pause

    def _row_set(self, acc_id, col, text):
        """改账号表某一列（主线程调用）。"""
        try:
            vals = list(self.tree.item(acc_id, "values"))
            if len(vals) >= 4:
                vals[3] = text
                self.tree.item(acc_id, values=vals)
            self.tree.set(acc_id, col, text) if col in ("status",) else None
        except Exception:                                           # noqa: BLE001
            pass


    @staticmethod
    def _vnote(title, cur, total):
        """日志尾注：第几讲 + 进度（分:秒/总） + 百分比。"""
        try:
            cur = int(cur or 0)
            total = int(total or 0)
        except (TypeError, ValueError):
            cur = total = 0
        pct = int(round(cur * 100.0 / total)) if total > 0 else 0
        return "%s · %d:%02d/%d:%02d（%d%%）" % ((title or "")[:20],
                                                 cur // 60, cur % 60,
                                                 total // 60, total % 60, pct)

    def _fill_one(self, t, mode, acc_id):
        """刷一节（t 来自 course_tasks 的任务字典）。"""
        cid = _int(t.get("course_id"))
        avid = t.get("avid")
        lengths = _int(t.get("lengths"))
        cur0 = _int(t.get("studytime"))
        title = t.get("title") or ""
        rec = lambda sec: self.client.video_record(
            cid, avid, sec, account_ref=acc_id,
            note=self._vnote(title, sec, lengths))
        if mode == "fast":
            rec(lengths)
        elif mode == "sim":
            cur = cur0
            while cur < lengths and not self.stop_evt.is_set():
                cur = min(cur + 20, lengths)
                rec(cur)
                if self.stop_evt.wait(1.0):
                    break
        else:
            # real：真人节奏（多账号同时跑时各自独立计时）
            core.pace_real(rec, lengths, cur0, stop=self.stop_evt)

    def _run_account(self, acc_id, alias, mode):
        q = self.q
        ok = 0
        try:
            q.put(("acct_status", acc_id, "读课程…", None))
            cl = self.client.course_list(account_ref=acc_id, limit=200) or {}
            courses = cl.get("data") or []
            if not courses:
                q.put(("msg", "WARN", "[%s] 没有课程" % alias, acc_id))
                q.put(("acct_done", acc_id, 0, "无课程"))
                return
            todo = []
            for c in courses:
                cid = _int(c.get("course_id"))
                if not cid:
                    continue
                d = self.client.course_tasks(cid, account_ref=acc_id) or {}
                for t in d.get("tasks") or []:
                    if _int(t.get("lengths")) > 0 and _int(t.get("studytime")) < _int(t.get("lengths")):
                        todo.append(t)
            plan = {}
            try:
                plan = self.store.get_plan(acc_id) or {}
            except Exception:                                       # noqa: BLE001
                plan = {}
            planned = plan.get("tasks") or []

            # ── 每个账号独立决定「方式」──
            # 有已保存的配置（计划）→ 按配置里保存的方式跑；
            # 没有配置 → 默认按「模拟真人」跑（最不容易被看出是脚本）。
            # 例外：界面上明确选了「试跑 1 节」时，仍按试跑只取 1 节，方便先验证账号。
            plan_mode = plan.get("mode")
            if planned and plan_mode in _MODE_CN:
                use_mode = plan_mode
            elif not planned:
                use_mode = "trial" if mode == "trial" else "real"
            else:
                use_mode = "real"

            q.put(("msg", "INFO", "[%s] %d 门课，未完成 %d 节，%s"
                   % (alias, len(courses), len(todo),
                      ("已保存计划 %d 项（方式=%s）" % (len(planned), _MODE_CN[use_mode]))
                      if planned else "没有保存的配置 → 按「%s」执行" % _MODE_CN[use_mode]),
                   acc_id))

            if use_mode == "trial":
                # 试跑：每账号只挑 1 节，用来验证登录/接口/节奏
                todo = todo[:1]
                if todo:
                    q.put(("msg", "INFO",
                           "[%s] 试跑模式：只刷 1 节（要按计划刷，请在任务页保存计划后"
                           "再点「全部账号同时刷」）" % alias, acc_id))
            elif planned:
                # 有保存的计划：只跑计划内的条目，且只跑还没完成的
                def _key(x):
                    """(course_id, avid) 归一成字符串对。

                    真实站点的 avid 是 32 位十六进制串（如 50d95339d0e571f0b…），
                    不是数字，所以这里只能当字符串比，不能 int()。
                    """
                    cid = x.get("course_id")
                    avid = x.get("avid")
                    if cid in (None, "") or avid in (None, ""):
                        return None
                    return (str(cid).strip(), str(avid).strip())

                want = set()
                for t in planned:
                    k = _key(t)
                    if k:
                        want.add(k)
                hit = [t for t in todo if _key(t) in want]
                if not hit:
                    q.put(("msg", "INFO", "[%s] 已保存的计划（%d 项）全部完成，没有要补的"
                           % (alias, len(planned)), acc_id))
                    q.put(("acct_done", acc_id, 0, "计划已完成"))
                    return
                q.put(("msg", "INFO", "[%s] 按已保存计划执行：%d 项（其中 %d 项未完成）"
                       % (alias, len(planned), len(hit)), acc_id))
                todo = hit

            if not todo:
                q.put(("acct_done", acc_id, 0, "已全部完成"))
                return
            for i, t in enumerate(todo, 1):
                if self.stop_evt.is_set():
                    break
                q.put(("acct_status", acc_id, "刷课 %d/%d·%s" % (i, len(todo),
                       (t.get("title") or "")[:10]), None))
                self._fill_one(t, use_mode, acc_id)
                ok += 1
            q.put(("acct_done", acc_id, ok, "完成" if not self.stop_evt.is_set() else "已停止"))
        except core.AuthExpired as e:
            q.put(("acct_done", acc_id, ok, "登录失效：%s" % str(e)[:40]))
        except Exception as e:                                      # noqa: BLE001
            q.put(("acct_done", acc_id, ok, "失败：%s: %s"
                   % (type(e).__name__, str(e)[:36])))

    def _stop(self):
        if self.running:
            self.stop_evt.set()
            self.running = False
            self._append("已请求停止，等当前这一节收尾 …")
            self.b_stop.configure(state="disabled")

    def _run_fill(self, cid, mode):
        # 注意：tkinter 的 StringVar/控件只能在主线程碰，所以 mode 由 _start 读好传进来
        q = self.q
        try:
            q.put(("msg", "INFO", "拉取课程目录 …", None))
            idx = self.client.video_index(cid) or {}
            if idx.get("can_study") in (0, False):
                q.put(("msg", "WARN", "课程当前不可学：can_study=%s %s"
                       % (idx.get("can_study"), idx.get("study_tips")), None))
                q.put(("done", 0, 0, "不可学"))
                return
            vids = []
            for ch in idx.get("list") or []:
                for v in ch.get("video_all") or []:
                    vids.append({
                        "avid": v.get("avid"),
                        "title": (v.get("title") or "").strip(),
                        "lengths": _int(v.get("lengths")),
                        "studytime": _int(v.get("studytime")),
                    })
            todo = [v for v in vids if v["lengths"] > 0 and v["studytime"] < v["lengths"]]
            if mode == "trial":
                todo = todo[:1]
            q.put(("msg", "INFO", "共 %d 节，待补 %d 节" % (len(vids), len(todo)), None))
            q.put(("total", len(todo), None, None))
            if not todo:
                q.put(("done", 0, 0, "已全部完成"))
                return

            ok = 0
            for i, v in enumerate(todo, 1):
                if self.stop_evt.is_set():
                    break
                q.put(("msg", "INFO", "[%d/%d] %s %s"
                       % (i, len(todo), v["avid"], v["title"][:26]), None))
                try:
                    if mode == "sim":
                        t = v["studytime"]
                        while t < v["lengths"] and not self.stop_evt.is_set():
                            t = min(t + 20, v["lengths"])
                            self.client.video_record(cid, v["avid"], t, note=self._vnote(v["title"], t, v["lengths"]))
                            time.sleep(1.0)
                    else:
                        self.client.video_record(cid, v["avid"], v["lengths"], note=self._vnote(v["title"], v["lengths"], v["lengths"]))
                    ok += 1
                except core.AuthExpired as e:
                    q.put(("msg", "ERROR", "登录失效：%s" % str(e)[:80], None))
                    q.put(("done", ok, len(todo), "登录失效"))
                    return
                except (core.ApiError, core.NetworkError) as e:
                    q.put(("msg", "ERROR", "第 %d 节失败：%s" % (i, str(e)[:80]), None))
                q.put(("progress", i, len(todo), None))
                self.q.put(("refresh", None, None, None))
            q.put(("done", ok, len(todo),
                   "已停止" if self.stop_evt.is_set() else "完成"))
        except Exception as e:
            q.put(("msg", "ERROR", "异常：%r" % (e,), None))
            q.put(("done", 0, 0, "出错"))

    # ---------------- 面板 ----------------
    def _open_panel(self):
        import webbrowser
        import os
        if getattr(self, "_panel_url", None):
            url = self._panel_url
        else:
            try:
                import wj_web
                from http.server import ThreadingHTTPServer

                wj_web.STATE.update({"logger": self.logger, "store": self.store,
                                     "client": self.client, "home": self.logger.home})
                httpd = None
                port = 8899
                for p in range(8899, 8910):
                    try:
                        httpd = ThreadingHTTPServer(("127.0.0.1", p), wj_web.Handler)
                        port = p
                        break
                    except OSError:
                        continue
                if httpd is None:
                    messagebox.showerror(APP_NAME, "8899-8909 端口都被占用")
                    return
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                self._panel_url = "http://127.0.0.1:%d" % port
                self.logger.info("面板启动", note=self._panel_url)
                url = self._panel_url
            except Exception as e:
                messagebox.showerror(APP_NAME, "面板启动失败：%r" % (e,))
                return
        # 无论成功与否都给出可见反馈，避免“点了没反应”
        self._append("网页面板：%s" % url)
        opened = webbrowser.open(url)
        if not opened:
            try:
                os.startfile(url)
            except Exception:
                pass
            messagebox.showinfo(APP_NAME,
                                "已在本地启动网页面板：\n%s\n\n若浏览器未自动打开，请手动复制此地址。" % url)

    # ---------------- 浏览器 ----------------
    def _open_embedded(self):
        """进程内 WebView2 内置浏览器：不依赖外部 Edge、不弹 UAC、不用驱动。"""
        rid = self._selected() or self.store.current_id()
        if not rid:
            messagebox.showinfo(APP_NAME, "先添加并选中一个账号。")
            return
        try:
            rec, cookie, _ = self.store.get(rid, with_secret=True)
        except core.WJError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        try:
            import wj_webview
        except Exception as e:                                  # noqa: BLE001
            messagebox.showerror(APP_NAME, "内置浏览器模块不可用：%r" % (e,))
            return
        ok, why = wj_webview.available()
        if not ok:
            if messagebox.askyesno(
                    APP_NAME, "内置浏览器不可用：\n%s\n\n改用系统浏览器打开课程页？" % why):
                self._open_home()
            return
        try:
            proc = self._spawn_webview(cookie, wj_webview.SCHOOL_HOME)
            self._append("已打开内置浏览器（WebView2），登录态已注入。")
            # 打包版可能因为 pythonnet 初始化失败而秒退：6 秒后没窗口就自动换路
            self.root.after(6000, lambda: self._webview_watch(proc, rid))
        except Exception as e:                                  # noqa: BLE001
            self._append("内置浏览器启动失败：%s，改用系统浏览器。" % str(e)[:140])
            self._open_home()

    def _webview_watch(self, proc, rid):
        """内置浏览器窗口没起来时的兜底：改用真实浏览器注入登录态，实在不行开系统浏览器。"""
        code = proc.poll()
        if code is None:
            return                                              # 还在跑，说明窗口正常
        reason = ""
        try:
            import wj_webview
            reason = wj_webview.last_error()
        except Exception:                                       # noqa: BLE001
            pass
        self._append("内置浏览器没能起来（退出码 %s）%s，改用真实浏览器。"
                     % (code, ("：" + reason[:160]) if reason else ""))
        try:
            import wj_browser
            ok, _why = wj_browser.available()
        except Exception:                                       # noqa: BLE001
            ok = False
        if ok:
            self._browser_login_async(rid)
        else:
            self._open_home()

    def _spawn_webview(self, cookie, url):
        """派生一个子进程跑 WebView2 窗口（Tk 主循环占着主线程，pywebview 要独占主线程）。"""
        import subprocess
        env = dict(os.environ)
        env["WJ_WEBVIEW"] = "1"
        env["WJ_WEBVIEW_COOKIE"] = cookie or ""
        env["WJ_WEBVIEW_URL"] = url
        if getattr(sys, "frozen", False):
            cmd = [sys.executable]
        else:
            cmd = [sys.executable, os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "wj_webview.py")]
        return subprocess.Popen(cmd, env=env, close_fds=True)

    def _open_home(self):
        """用系统默认浏览器打开课程页（零依赖兜底）。"""
        try:
            import wj_browser
            wj_browser.open_home()
            self._append("已尝试打开课程页：%s" % wj_browser.SCHOOL_HOME)
        except Exception as e:
            messagebox.showerror(APP_NAME, "打开课程页失败：%r" % (e,))

    def _browser_login_async(self, acc_id):
        """后台把指定账号的登录态注入真实浏览器；失败则改用系统浏览器打开。"""
        try:
            rec, cookie, _ = self.store.get(acc_id, with_secret=True)
        except core.WJError as e:
            self.q.put(("msg", "WARN", "浏览器登录跳过：%s" % str(e)[:120], None))
            return
        self.q.put(("msg", "INFO", "正在打开浏览器并注入登录态 …", None))

        def work():
            try:
                import wj_browser
                wj_browser.browser_login(cookie)
                self.q.put(("msg", "INFO", "浏览器已打开并保持登录态。", None))
                return
            except Exception as e:                              # noqa: BLE001
                err = str(e)[:160]
            hint = ""
            try:
                import wj_browser
                if wj_browser.open_home():
                    hint = "；已改用系统浏览器打开课程页，请手动登录"
            except Exception:                                   # noqa: BLE001
                pass
            self.q.put(("msg", "WARN", "浏览器登录未完成：%s%s" % (err, hint), None))

        threading.Thread(target=work, daemon=True).start()

    def _browser_login(self):
        """把当前账号的登录态注入到真实浏览器（可选，依赖 selenium）。"""
        rid = self._selected() or self.store.current_id()
        if not rid:
            messagebox.showinfo(APP_NAME, "先添加并选中一个账号。")
            return
        self._browser_login_async(rid)

    # ---------------- 队列泵 ----------------
    def _drain(self):
        try:
            while True:
                try:
                    item = self.q.get_nowait()
                except queue.Empty:
                    break
                # 消息元组长度不一（("checked", rid, res) 只有 3 个元素），
                # 硬解包 4 个会抛 ValueError，整个泵就此停摆 —— 界面才会永远「校验中…」
                item = tuple(item) + (None,) * (4 - len(item))
                kind, a, b, d = item[:4]
                try:
                    self._handle(kind, a, b, d)
                except Exception as exc:                     # noqa: BLE001
                    # 单条消息处理失败不能把整个泵打死，否则界面会停在「校验中…」
                    try:
                        self._append("[界面] 处理 %s 消息出错：%r" % (kind, exc))
                    except Exception:
                        pass
        finally:
            self.root.after(120, self._drain)

    def _handle(self, kind, a, b, d):
        if True:
                if kind == "msg":
                    self._append("[%s] %s" % (a, b))
                elif kind == "total":
                    self.total = a
                    self.pb.configure(maximum=max(1, a), value=0)
                elif kind == "progress":
                    self.pb.configure(value=a)
                    self._set_prog("已完成 %d/%d" % (a, b))
                elif kind == "done":
                    self.running = False
                    self._sync_buttons()
                    self._set_prog("%s：成功 %d 节" % (d, a))
                    self._append("结束：%s（成功 %d 节）" % (d, a))
                    self.root.deiconify()
                elif kind == "login_failed":
                    txt, dlg = a, b
                    self._append("登录失败：%s" % txt)
                    try:
                        if dlg.winfo_exists():
                            dlg.b_ok.configure(state="normal", text="保存并校验")
                            dlg.l_msg.configure(text="登录失败：%s" % txt,
                                                foreground=RED)
                    except Exception:
                        pass
                elif kind == "verified":
                    acc_id, res, dlg = a, b, d
                    try:
                        if dlg.winfo_exists():
                            dlg.destroy()
                    except Exception:
                        pass
                    if res.get("ok"):
                        self._append("校验通过 %s（code=%s）" % (acc_id, res.get("code")))
                    else:
                        self._append("校验失败 %s：%s" % (acc_id, res.get("msg")))
                    self._load_accounts()
                elif kind == "checked":
                    rid, res = a, b
                    self.b_chk.configure(state="normal", text="校验")
                    self._append("校验 %s：%s" % (rid, res.get("msg")))
                    self._load_accounts()
                elif kind == "refresh":
                    self._load_accounts()
                elif kind == "tip":
                    if self.task_page:
                        self.task_page.tip(a)
                elif kind == "tasks":
                    if self.task_page:
                        self.task_page.load(a, d)
                elif kind == "task_progress":
                    if self.task_page:
                        self.task_page.tip("已完成 %d/%d 节" % (a, b))
                elif kind == "task_ok":
                    if self.task_page:
                        self.task_page.mark_done(a, b)
                elif kind == "task_done":
                    if self.task_page:
                        self.task_page.on_done(a, b, d)
                    self._append("课程任务结束：成功 %d/%d 节 %s" % (a, b, d or ""))
                elif kind == "acct_status":
                    self._row_set(a, "status", str(b))
                elif kind == "acct_done":
                    self._row_set(a, "status", ("完成 %d 节" % _int(b)) if d == "完成" else str(d))
                    self._append("账号 %s：%s（%d 节）" % (a, d, _int(b)), a)
                    self._acct_result = getattr(self, "_acct_result", {})
                    self._acct_result[a] = ("完成 %d 节" % _int(b)) if d == "完成" else str(d)
                    self._all_left = max(0, getattr(self, "_all_left", 1) - 1)
                    self._all_ok = getattr(self, "_all_ok", 0) + _int(b)
                    self.pb.configure(value=float(self.pb["maximum"] or 0) - float(self._all_left))
                    if self._all_left <= 0:
                        self.running = False
                        self._sync_buttons()
                        self._append("全部账号跑完：共补 %d 节" % self._all_ok)
                        self._load_accounts()
                        for aid, txt in getattr(self, "_acct_result", {}).items():
                            self._row_set(aid, "status", txt)
                elif kind == "log":
                    # _on_log 塞的是 ("log", 行, 账号 id, None)
                    self._store_log(b or "-", a or "")
                    if self._log_visible(b or "-"):
                        self.txt.configure(state="normal")
                        self.txt.insert("end", (a or "") + "\n")
                        self.txt.see("end")
                        self.txt.configure(state="disabled")
                elif kind == "live_fail":
                    self._append("[ERROR] %s" % a)
                    try:
                        from tkinter import messagebox
                        messagebox.showwarning("真播模式没能启动", a)
                    except Exception:                       # noqa: BLE001
                        pass

    # ---------------- 小工具 ----------------
    def partnercode(self):
        """网址上的 partnercode（校/机构码），可在 config.json 里改。"""
        try:
            with open(os.path.join(self.logger.home, "config.json"),
                      "r", encoding="utf-8") as fh:
                return str(json.load(fh).get("partnercode") or "")
        except Exception:
            return ""

    def _append(self, text, acc=None):
        line = "%s  %s" % (time.strftime("%H:%M:%S"), text)
        key = acc or self.store.current_id() or "-"
        self._store_log(key, line)
        if self._log_visible(key):
            self.txt.configure(state="normal")
            self.txt.insert("end", line + "\n")
            self.txt.see("end")
            self.txt.configure(state="disabled")

    # ---------------- 按账号分开的日志 ----------------
    def _log_visible(self, key):
        if self.v_logall.get():
            return True
        return key in ("-", self.store.current_id())

    def _store_log(self, key, line):
        buf = self.logs.setdefault(key, [])
        buf.append(line)
        if len(buf) > 800:                 # 每个账号最多留 800 行，避免吃内存
            del buf[:len(buf) - 800]

    def _render_log(self):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        if self.v_logall.get():
            merged = []
            for key, buf in self.logs.items():
                merged.extend(buf)
            merged.sort()
            for line in merged:
                self.txt.insert("end", line + "\n")
            self.l_logacc.configure(text="（全部账号）")
        else:
            key = self.store.current_id() or "-"
            for line in self.logs.get(key, []):
                self.txt.insert("end", line + "\n")
            rec = {}
            try:
                rec, _, _ = self.store.get(key) if key != "-" else ({}, None, None)
            except Exception:
                rec = {}
            self.l_logacc.configure(
                text=("（只看 %s · 勾右边「看全部账号」看全部）"
                      % (rec.get("alias") or "当前账号")) if key != "-" else "（通用）")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _on_log(self, rec):
        """Logger.sink：后台线程里被调用，只能往队列里塞。"""
        ts = (rec.get("ts") or "")[11:]
        parts = [ts, "[%s]" % rec.get("level", "INFO"), rec.get("event", "")]
        if rec.get("path"):
            parts.append(rec["path"])
        if rec.get("code") is not None:
            parts.append("code=%s" % rec["code"])
        if rec.get("elapsed_ms") is not None:
            parts.append("%sms" % rec["elapsed_ms"])
        if rec.get("note"):
            parts.append(str(rec["note"])[:160])
        acc = rec.get("account") or "-"
        line = "  ".join(p for p in parts if p)
        tag = self.alias_of.get(acc) if acc != "-" else None
        if tag:
            line = "[%s] %s" % (tag, line)
        self.q.put(("log", line, acc, None))

    def _set_prog(self, text):
        self.l_prog.configure(text=text)

    def _set_status(self, text):
        self.l_status.configure(text=text)

    def _on_close(self):
        if self.running:
            if not messagebox.askyesno(APP_NAME, "正在刷课，确定退出？"):
                return
            self.stop_evt.set()
        self.root.destroy()


def _status_cn(s):
    return {"ok": "有效", "invalid": "已失效", "unknown": "未校验",
            "error": "异常"}.get(s, s or "-")


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _icon_path():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    for name in ("app.ico", os.path.join("assets", "app.ico")):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p
    return ""


def _report(lines, tag="selftest"):
    """windowed exe 里 stdout 是 None，自测/崩溃信息一律写文件（多路兜底）。"""
    return _safe_write("wj_gui_%s.log" % tag, "\n".join(str(x) for x in lines))


def selftest():
    """
    无界面自测：走和「开始」按钮完全相同的代码路径，验证
        1. 账号读得到
        2. 点开始后窗口进入 iconic（静默，不在前窗）
        3. 刷课线程真的跑完、进度有更新、日志有内容
    结果写到 %TEMP%\\wj_gui_selftest.log
    """
    out = []
    try:
        root = tk.Tk()
        app = App(root)
        root.update()
        if not app.store.all():
            # 自测环境里没有账号就自己塞一个假的，免得打包后的自检永远红
            try:
                import json as _json
                import urllib.parse as _up
                payload = _json.dumps(
                    {"token": {"access_token": "mock-valid-token-0001",
                               "expires_in": 999999999}}, separators=(",", ":"))
                app.store.add("自测账号",
                              "user_token=think:" + _up.quote(payload, safe=""),
                              use=True)
                app._load_accounts()
                root.update()
                out.append("(已自动塞入一个自测账号)")
            except Exception as e:
                out.append("自测账号建不出来: %s" % e)
        out.append("账号: %s" % [r["alias"] for r in app.store.all()])
        out.append("窗口标题: %s" % root.title())
        app.mode.set(os.environ.get("WJ_SELFTEST_MODE", "trial"))
        app.v_silent.set(True)
        app._start()
        root.update()
        out.append("点开始后 window.state() = %s" % root.state())
        deadline = time.time() + 90
        while app.running and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        out.append("结束: running=%s 进度='%s'" % (app.running, app.l_prog.cget("text")))
        txt = app.txt.get("1.0", "end").strip().splitlines()
        out.append("界面日志 %d 行，尾部：" % len(txt))
        for line in txt[-6:]:
            out.append("  " + line)
        out.append("日志文件: %s" % app.logger.log_path())
        try:
            import wj_cdp
            import wj_player
            _exe, _name = wj_cdp.find_browser()
            out.append("真播模块: ok（浏览器=%s，端口占用探测=ok）"
                       % (_name or "没找到"))
            out.append("真播地址样例: %s" % wj_player.video_url(1, 1001))
            _pl_ok = True
        except BaseException as exc:                        # noqa: BLE001
            out.append("真播模块: 异常 %r" % (exc,))
            _pl_ok = False
        root.destroy()
        ok = (not app.running) and len(txt) >= 3 and _pl_ok
        out.append("RESULT: %s" % ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    except BaseException:
        import traceback
        out.append(traceback.format_exc())
        out.append("RESULT: FAIL")
        return 1
    finally:
        out.append("report: %s" % (_report(out, "selftest") or "(写不进去)"))
        try:
            print("\n".join(out))
        except Exception:
            pass


def main():
    # 子进程模式：内置浏览器（WebView2）。必须在建 Tk 之前分流，
    # 因为 pywebview 要独占主线程跑自己的消息循环。
    if os.environ.get("WJ_WEBVIEW") == "1":
        boot = os.path.join(os.environ.get("TEMP") or ".", "wj_wv_boot.txt")

        def _boot(msg):
            try:
                with open(boot, "a", encoding="utf-8") as f:
                    f.write("%s\n" % (msg,))
            except Exception:
                pass

        _boot("branch hit, argv=%r" % (sys.argv,))
        try:
            import wj_webview
            _boot("wj_webview imported")
        except Exception as e:                                  # noqa: BLE001
            _boot("import failed: %r" % (e,))
            return 1
        return wj_webview.run_from_env()

    scale = 1.0
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
        except Exception:
            dpi = 96
        if dpi > 0:
            scale = dpi / 96.0
    except Exception:
        pass
    # 注意：PyInstaller 的 bootloader 会吞掉以 -- 开头的自定义参数，
    # 所以自测除了命令行开关，更可靠的是环境变量 WJ_SELFTEST=1。
    if "--selftest" in sys.argv or os.environ.get("WJ_SELFTEST"):
        return selftest()
    try:
        root = tk.Tk()
        root.wj_scale = scale
        try:
            root.tk.call("tk", "scaling", (96.0 * scale) / 72.0)
        except Exception:
            pass
        App(root)
        root.mainloop()
        return 0
    except Exception:
        import traceback
        tb = traceback.format_exc()
        _report([tb], "crash")
        try:
            messagebox.showerror(
                APP_NAME,
                "启动失败，详细信息已写入\n%s\n\n%s"
                % (_report([tb], "crash"), tb.splitlines()[-1]))
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
