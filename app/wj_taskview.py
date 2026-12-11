#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wj_taskview.py —— 「课程任务」页
==================================
照 UnipusAI-Helper 的形态做的多课程任务视图：

    登录后扫描 → 全部课程 → 每门课的章节/视频 → 汇总成一张可勾选的任务表
    用户自己决定刷哪几节，再点「开始处理」

只依赖标准库（tkinter / ttk）。所有网络动作都通过 wj_core.ApiClient，
因此登录失效自动重登、日志留痕、异常分类全部复用核心层。
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor, as_completed
from tkinter import ttk

import wj_core as core

MUTED = "#6b7280"
OK_FG = "#15803d"
BAD_FG = "#b91c1c"
CARD = "#ffffff"

BOX_OFF = "\u2610"      # ☐
BOX_ON = "\u2611"       # ☑


def hms(sec):
    sec = max(0, int(sec or 0))
    return "%d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)

def fresh_studytime(client, cid, avid, cache=None):
    """问服务端这一节现在算到多少秒（失败返回 None）。

    cache: {course_id: {avid: studytime}} —— 同一门课只拉一次，
    否则「每节查一次 course_tasks」会让快速补齐从 1 秒变成 1 秒/节。
    """
    if cache is not None and cid in cache:
        return cache[cid].get(avid)
    m = {}
    try:
        d = client.course_tasks(cid) or {}
        for x in d.get("tasks") or []:
            try:
                m[x.get("avid")] = int(x.get("studytime") or 0)
            except (TypeError, ValueError):
                m[x.get("avid")] = 0
    except Exception:                                               # noqa: BLE001
        m = {}
    if cache is not None:
        cache[cid] = m
    return m.get(avid)


def vnote(t, cur):
    """日志尾注：第几讲 + 已学/总时长 + 百分比。"""
    def _n(v):
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0
    L = _n(t.get("lengths"))
    cur = _n(cur)
    pct = int(round(cur * 100.0 / L)) if L > 0 else 0
    return "%s · %s/%s（%d%%）" % ((t.get("title") or "")[:20], hms(cur), hms(L), pct)


class TaskPage(ttk.Frame):
    """多课程任务页。父容器里铺满即可。"""

    def __init__(self, parent, app):
        super().__init__(parent, padding=(12, 10, 12, 8))
        self.app = app                      # 借 App 的 logger/store/client/q/stop_evt
        self.client = app.client
        self.logger = app.logger

        self.courses = []                   # [{course_id,title,tasks:[...]}]
        self.rows = {}                      # iid -> (kind, payload)
        self.checked = set()                # (course_id, avid)
        self.scanning = False
        self.running = False

        self._build()

    # ---------------- 布局 ----------------
    def _build(self):
        # 顶部：统计 + 扫描
        top = ttk.Frame(self)
        top.pack(fill="x")

        self._stat_total = 0
        self.stat_total = self._stat(top, "总任务", "0")
        self.stat_done = self._stat(top, "已完成", "0", OK_FG)
        self.stat_todo = self._stat(top, "未完成", "0", BAD_FG)
        prog = ttk.Frame(top)
        prog.pack(side="left", padx=(18, 0))
        ttk.Label(prog, text="完成进度", foreground=MUTED).pack(anchor="w")
        self.pb = ttk.Progressbar(prog, length=200, maximum=100)
        self.pb.pack(anchor="w", pady=(4, 0))
        self.l_pct = ttk.Label(prog, text="0%", foreground=MUTED)
        self.l_pct.pack(anchor="w")

        btns = ttk.Frame(top)
        btns.pack(side="right")
        self.b_scan = ttk.Button(btns, text="扫描全部课程", command=self.scan)
        self.b_scan.pack(side="left")
        self.b_expand = ttk.Button(btns, text="展开/收起", command=self._toggle_all)
        self.b_expand.pack(side="left", padx=6)

        # 主体：左目录 + 右任务
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=(10, 0))
        body.columnconfigure(0, weight=0, minsize=286)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # 左：课程目录
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        ttk.Label(left, text="课程目录", foreground=MUTED).pack(anchor="w")
        self.tree_course = ttk.Treeview(left, columns=("num",), show="tree headings",
                                        height=18)
        self.tree_course.heading("#0", text="课程")
        self.tree_course.heading("num", text="节数")
        self.tree_course.column("#0", width=204)
        self.tree_course.column("num", width=56, anchor="center")
        self.tree_course.pack(fill="both", expand=True, pady=(4, 0))
        self.tree_course.bind("<<TreeviewSelect>>", self._on_course_select)

        # 右：任务表
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        bar = ttk.Frame(right)
        bar.pack(fill="x")
        ttk.Label(bar, text="任务列表", foreground=MUTED).pack(side="left")
        ttk.Button(bar, text="全选", command=self.check_all).pack(side="right")
        ttk.Button(bar, text="全选未完成",
                   command=self.check_all_todo).pack(side="right", padx=6)
        ttk.Button(bar, text="清空选择", command=self.check_none).pack(side="right")

        wrap = ttk.Frame(right)
        wrap.pack(fill="both", expand=True, pady=(4, 0))
        self.tree = ttk.Treeview(wrap, columns=("name", "req", "stat"),
                                 show="headings", height=16)
        self.tree.heading("name", text="任务名称")
        self.tree.heading("req", text="要求")
        self.tree.heading("stat", text="状态")
        self.tree.column("name", width=430, anchor="w")
        self.tree.column("req", width=80, anchor="center")
        self.tree.column("stat", width=110, anchor="center")
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("course", font=("Microsoft YaHei UI", 9, "bold"))
        self.tree.tag_configure("done", foreground=OK_FG)
        self.tree.tag_configure("off", foreground="#9ca3af")
        self.tree.bind("<Button-1>", self._on_click)

        # 底部：选择状态 + 执行
        foot = ttk.Frame(self)
        foot.pack(fill="x", pady=(8, 0))
        self.l_sel = ttk.Label(foot, text="已选 0 项", foreground=MUTED)
        self.l_sel.pack(side="left")

        self.b_stop = ttk.Button(foot, text="停止", command=self.stop, state="disabled")
        self.b_stop.pack(side="right")
        self.b_go = ttk.Button(foot, text="开始处理", style="Go.TButton",
                               command=self.start)
        self.b_go.pack(side="right", padx=8)
        self.b_save = ttk.Button(foot, text="保存任务计划", command=self.save_plan)
        self.b_save.pack(side="right", padx=(0, 8))
        self.b_redo = ttk.Button(foot, text="重刷勾选", command=self.redo_checked)
        self.b_redo.pack(side="right", padx=(0, 8))

        par = ttk.Frame(foot)
        par.pack(side="right", padx=(0, 16))
        ttk.Label(par, text="并发", foreground=MUTED).pack(side="left")
        self.workers = tk.IntVar(value=1)
        self.sp_workers = ttk.Spinbox(par, from_=1, to=5, width=3,
                                      textvariable=self.workers, state="readonly")
        self.sp_workers.pack(side="left", padx=(6, 0))
        ttk.Label(par, text="路", foreground=MUTED).pack(side="left", padx=(2, 0))

        mode = ttk.Frame(foot)
        mode.pack(side="right", padx=(0, 16))
        ttk.Label(mode, text="方式", foreground=MUTED).pack(side="left")
        # 与账号与刷课页共用同一个 StringVar，任一处改都同时生效
        self.mode = getattr(getattr(self, "app", None), "mode", None) \
            or tk.StringVar(value="fast")
        for text, val in (("快速补齐", "fast"), ("模拟进度", "sim"),
                          ("模拟真人", "real"), ("真播(浏览器)", "live")):
            ttk.Radiobutton(mode, text=text, value=val,
                            variable=self.mode).pack(side="left", padx=(6, 0))

        self.l_tip = ttk.Label(self, text="点「扫描全部课程」开始。",
                               foreground=MUTED)
        self.l_tip.pack(fill="x", pady=(6, 0))

    def _stat(self, parent, title, value, fg=None):
        box = ttk.Frame(parent)
        box.pack(side="left", padx=(0, 22))
        ttk.Label(box, text=title, foreground=MUTED).pack(anchor="w")
        lab = ttk.Label(box, text=value, font=("Microsoft YaHei UI", 16, "bold"),
                        foreground=fg or "#111827")
        lab.pack(anchor="w")
        return lab

    # ---------------- 扫描 ----------------
    def scan(self):
        if self.scanning or self.running:
            return
        acc = self.app.store.current_id()
        if not acc:
            self.tip("先添加并选中一个账号。")
            return
        self.scanning = True
        self.b_scan.configure(state="disabled")
        self.tip("正在读取课程列表 …")
        self._scan_ticks = 0
        threading.Thread(target=self._scan_worker, daemon=True).start()
        self.root.after(1000, self._scan_watch)

    def _scan_watch(self):
        """扫描看门狗：接口卡死时也要把按钮还回来，别让界面永远停在「正在读取」。"""
        if not self.scanning:
            return
        self._scan_ticks = getattr(self, "_scan_ticks", 0) + 1
        if self._scan_ticks >= 45:
            self._scan_ticks = 0
            self.load([], "扫描超时（接口 45 秒没响应），已恢复按钮；等 1 分钟再点。")
            return
        self.root.after(1000, self._scan_watch)

    def _scan_worker(self):
        q = self.app.q
        try:
            # 切号后新账号的学校上下文（Pid / partnercode）往往还没补齐，
            # 先用 /school/user/info 问一次；否则会拿上一个账号的机构码去查课程 → 空列表
            cur_id = self.app.store.current_id()
            try:
                ctx = self.client.school_ctx(cur_id)
            except (core.ApiError, core.NetworkError) as e:
                q.put(("msg", "WARN", "读取学校信息失败：%s" % str(e)[:60], None))
                ctx = {"partnercode": "", "school_id": "", "source": ""}

            partner = (ctx.get("partnercode") or "").strip()
            if ctx.get("source") == "config" and partner:
                q.put(("msg", "WARN",
                       "账号档案里没有机构码，暂用配置里的 %s" % partner, None))

            res = self.client.course_list(partnercode=partner, limit=200) or {}
            # call() 已经剥掉外层 code/message，这里拿到的是 data 本身
            items = res.get("data") or res.get("list") or []
            if isinstance(items, dict):
                items = items.get("data") or items.get("list") or []
            if not items:
                q.put(("tasks", [], None,
                       "课程列表为空（机构码 partnercode=%s）" % (partner or "没取到")))
                return
            courses = []
            for it in items:
                cid = it.get("course_id") or it.get("id")
                title = (it.get("course_title") or it.get("title")
                         or it.get("course_name") or "课程 %s" % cid)
                q.put(("tip", "读取 %s …" % title, None, None))
                try:
                    tree = self.client.course_tasks(cid)
                except (core.ApiError, core.NetworkError) as e:
                    q.put(("msg", "WARN", "跳过 %s：%s" % (title, str(e)[:60]), None))
                    continue
                courses.append({"course_id": cid, "title": title,
                                "can_study": tree.get("can_study"),
                                "tips": tree.get("study_tips"),
                                "tasks": tree.get("tasks") or []})
                time.sleep(0.15)
            q.put(("tasks", courses, None, None))
        except core.AuthExpired as e:
            q.put(("tasks", [], None, "登录失效：%s" % str(e)[:80]))
        except (core.ApiError, core.NetworkError) as e:
            q.put(("tasks", [], None, "读取失败：%s" % str(e)[:100]))
        except Exception as e:                                  # noqa: BLE001
            q.put(("tasks", [], None, "异常：%r" % (e,)))

    def reset(self, note=None):
        """切号后用：把上一个账号留下的课程/任务清干净。"""
        try:
            self.stop_evt.set()
        except Exception:
            pass
        self.running = False
        self.load([], note or "已切换账号，点「扫描全部课程」重新读取。")

    def load(self, courses, note=None):
        self.scanning = False
        self.b_scan.configure(state="normal")
        if note:
            self.tip(note)
        # 先清空：否则上一个账号的课程/任务会留在界面上，看着像“读取到了”其实是旧的
        self.courses = courses or []
        self.checked.clear()
        self.tree.delete(*self.tree.get_children())
        self.tree_course.delete(*self.tree_course.get_children())
        self.rows.clear()
        if not courses:
            self._refresh_stats()
            return

        total = done = 0
        for c in courses:
            cid = c["course_id"]
            tasks = c["tasks"]
            ndone = sum(1 for t in tasks if t["lengths"] and
                        t["studytime"] >= t["lengths"])
            total += len(tasks)
            done += ndone
            cnode = self.tree.insert(
                "", "end", text=c["title"], open=True, tags=("course",),
                values=(c["title"], "", ""))
            self.rows[cnode] = ("course", c)
            self.tree_course.insert("", "end", iid="c%s" % cid, text=c["title"],
                                    values=("%d/%d" % (ndone, len(tasks)),))
            self.tree_course.insert("c%s" % cid, "end",
                                    text="  %d 节 · 已完成 %d" % (len(tasks), ndone),
                                    values=("",))

            last_ch = None
            ch_node = None
            for t in tasks:
                if t["chapter"] != last_ch:
                    last_ch = t["chapter"]
                    ch_node = self.tree.insert(cnode, "end", open=True,
                                               text=last_ch or "(无章节)",
                                               values=(last_ch or "(无章节)", "", ""))
                    self.rows[ch_node] = ("chapter", t)
                ok = bool(t["lengths"]) and t["studytime"] >= t["lengths"]
                iid = "t%s_%s" % (cid, t["avid"])
                if ok:
                    stat = "已完成"
                elif t["lengths"]:
                    stat = "%d%%" % int(t["studytime"] * 100 / t["lengths"])
                else:
                    stat = "-"
                label = "%s %s" % (BOX_OFF, t["title"])
                self.tree.insert(ch_node, "end", iid=iid, text=label,
                                 values=(label, "必修", stat),
                                 tags=("done",) if ok else ())
                self.rows[iid] = ("task", dict(t, course_title=c["title"],
                                               _stat=stat))

        self._refresh_stats()
        self.tip("共 %d 门课程 / %d 节。勾选要刷的任务，或直接「开始处理」补齐全部未完成。"
                 % (len(courses), self._stat_total))
        self._sync_sel()

    def _refresh_stats(self):
        """按当前 rows 里的小节重算统计；刷完一节就调一次。"""
        total = done = 0
        for kind, payload in self.rows.values():
            if kind != "task":
                continue
            total += 1
            if payload["lengths"] and payload["studytime"] >= payload["lengths"]:
                done += 1
        self._stat_total = total
        self.stat_total.configure(text=str(total))
        self.stat_done.configure(text=str(done))
        self.stat_todo.configure(text=str(total - done))
        pct = (done * 100.0 / total) if total else 0
        self.pb.configure(value=pct)
        self.l_pct.configure(text="%.1f%%" % pct)

    def mark_done(self, course_id, avid):
        """某节上报成功后就地标绿，不必重扫整门课。"""
        iid = "t%s_%s" % (course_id, avid)
        item = self.rows.get(iid)
        if not item:
            return
        kind, payload = item
        if kind != "task":
            return
        payload["studytime"] = payload["lengths"]
        payload["_stat"] = "已完成"
        label = "%s %s" % (BOX_ON, payload["title"])
        self.tree.item(iid, text=label, values=(label, "必修", "已完成"),
                       tags=("done",))
        self._refresh_stats()

    # ---------------- 勾选 ----------------
    def _on_click(self, ev):
        iid = self.tree.identify_row(ev.y)
        col = self.tree.identify_column(ev.x)
        if not iid or col != "#1":
            return
        kind, payload = self.rows.get(iid, (None, None))
        if kind != "task":
            return
        key = (payload["course_id"], payload["avid"])
        if key in self.checked:
            self.checked.discard(key)
            mark = BOX_OFF
        else:
            self.checked.add(key)
            mark = BOX_ON
        label = "%s %s" % (mark, payload["title"])
        self.tree.item(iid, text=label,
                       values=(label, "必修", payload.get("_stat", "")))
        self._sync_sel()

    def _all_tasks(self):
        for c in self.courses:
            for t in c["tasks"]:
                yield c, t

    def check_all(self):
        """全选：连已完成的节一起勾上（配合「重刷勾选」用）。"""
        self.checked.clear()
        for c, t in self._all_tasks():
            self.checked.add((c["course_id"], t["avid"]))
        self._repaint_checks()
        self._sync_sel()

    def check_all_todo(self):
        self.checked.clear()
        for c, t in self._all_tasks():
            if t["lengths"] and t["studytime"] >= t["lengths"]:
                continue
            self.checked.add((c["course_id"], t["avid"]))
        self._repaint_checks()
        self._sync_sel()

    def check_none(self):
        self.checked.clear()
        self._repaint_checks()
        self._sync_sel()

    def _repaint_checks(self):
        for iid, (kind, payload) in self.rows.items():
            if kind != "task":
                continue
            key = (payload["course_id"], payload["avid"])
            mark = BOX_ON if key in self.checked else BOX_OFF
            label = "%s %s" % (mark, payload["title"])
            self.tree.item(iid, text=label,
                           values=(label, "必修", payload.get("_stat", "")))

    def _sync_sel(self):
        n = len(self.checked)
        self.l_sel.configure(text="已选 %d 项" % n)
        self.b_go.configure(state="normal" if not self.running else "disabled")

    def _on_course_select(self, _ev=None):
        sel = self.tree_course.selection()
        if not sel:
            return
        cid = str(sel[0])[1:]
        for iid, (kind, payload) in self.rows.items():
            if kind == "course" and str(payload["course_id"]) == cid:
                self.tree.see(iid)
                self.tree.selection_set(iid)
                break

    def _toggle_all(self):
        kids = self.tree.get_children()
        any_closed = any(not self.tree.item(k, "open") for k in kids)
        for k in kids:
            self.tree.item(k, open=any_closed)

    def tip(self, text):
        self.l_tip.configure(text=text)

    # ---------------- 计划保存 / 复跑 ----------------
    def redo_checked(self):
        """只重刷勾选里“已完成”的节：刷新学习时间，不改完成度。"""
        if getattr(self.app, "running", False):
            self.tip("正在跑，先点「停止」。")
            return
        if not self.checked:
            self.tip("先勾选要重刷的节（点任务名前的小方框）。")
            return
        picked = [dict(t, course_title=c["title"])
                  for c, t in self._all_tasks()
                  if (c["course_id"], t["avid"]) in self.checked]
        done = [t for t in picked
                if t.get("lengths") and int(t.get("studytime") or 0) >= int(t.get("lengths"))]
        if not picked:
            self.tip("勾选的节不在当前列表里，重新扫描试试。")
            return
        if not done:
            self.tip("勾选的 %d 节都还没完成；重刷只处理已完成的节。" % len(picked))
            return
        self.app.redo_items(done, "勾选 %d 节" % len(done), self.mode.get())

    def save_plan(self):
        """把当前勾选（或全部未完成）存成该账号的任务计划。"""
        acc = self.app.store.current_id()
        if not acc:
            self.tip("先添加并选中一个账号。")
            return
        if not self.courses:
            self.tip("先扫描课程。")
            return
        if self.checked:
            tasks = [dict(t, course_title=c["title"])
                     for c, t in self._all_tasks()
                     if (c["course_id"], t["avid"]) in self.checked]
        else:
            tasks = [dict(t, course_title=c["title"])
                     for c, t in self._all_tasks()
                     if t["lengths"] and t["studytime"] < t["lengths"]]
        if not tasks:
            self.tip("没有可保存的未完成任务。")
            return
        plan = {"mode": self.mode.get(), "tasks": tasks,
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.app.store.set_plan(acc, plan)
        self.tip("已保存 %d 项任务（%s）。下次点「开始处理」直接按此计划执行。"
                 % (len(tasks), acc))

    # ---------------- 执行 ----------------
    def start(self):
        if self.running or self.scanning:
            return
        acc = self.app.store.current_id()
        if not acc:
            self.tip("先添加并选中一个账号。")
            return
        # 勾选优先：显式勾了任务就按勾选跑，方式永远听界面上的单选项
        # （此前这里用 plan["mode"]，保存计划时选了"模拟真人"，
        #   之后不管怎么切到"快速补齐"都会按真人跑，看着像"不是超快了"）
        if self.checked:
            picked = [dict(t, course_title=c["title"]) for c, t in self._all_tasks()
                      if (c["course_id"], t["avid"]) in self.checked
                      and t["lengths"] and t["studytime"] < t["lengths"]]
            if picked:
                self._kick(picked, self.mode.get(), note="按勾选执行")
                return
            self.tip("勾选的任务都已完成，换几节或直接点「全选未完成」。")
            return
        # 没有勾选：该账号存过计划就按计划的任务列表跑，但方式仍取界面选择
        plan = self.app.store.get_plan(acc)
        if plan and plan.get("tasks"):
            self._kick(plan["tasks"], self.mode.get(), note="按已保存计划执行")
            return
        if not self.courses:
            self.tip("先扫描课程，或给该账号保存一个计划。")
            return
        todo = []
        for c, t in self._all_tasks():
            if not t["lengths"] or t["studytime"] >= t["lengths"]:
                continue
            if self.checked and (c["course_id"], t["avid"]) not in self.checked:
                continue
            todo.append(dict(t, course_title=c["title"]))
        if not todo:
            self.tip("没有要处理的未完成任务。")
            return
        self._kick(todo, self.mode.get())

    def _kick(self, todo, mode, note=None):
        self.running = True
        self.app.stop_evt.clear()
        self.b_go.configure(state="disabled")
        self.b_stop.configure(state="normal")
        try:
            workers = int(self.workers.get())
        except Exception:                                       # noqa: BLE001
            workers = 1
        workers = max(1, min(5, workers))
        suffix = "（%d 路并发）" % workers if workers > 1 else ""
        if mode == "live":
            workers = 1
            suffix = "（真播：打开浏览器按顺序播放，耗时≈课程总时长）"
        if mode == "real":
            left = sum(max(0, t["lengths"] - t["studytime"]) for t in todo)
            hint = "真人模式：按 1 倍速播放，共需约 %d 分钟%s" % (
                max(1, (left + 59) // 60),
                "；⚠ 真人看不了几路，建议并发调回 1" if workers > 1 else "")
            suffix = ("（%d 路并发）" % workers if workers > 1 else "") + " · " + hint
        if note:
            self.tip("%s；开始 %d 节%s …" % (note, len(todo), suffix))
        else:
            self.tip("开始处理 %d 节%s …" % (len(todo), suffix))
        threading.Thread(target=self._run_worker,
                         args=(todo, mode, workers),
                         daemon=True).start()

    _note = staticmethod(lambda t, cur: vnote(t, cur))

    def _one_task(self, t, mode):
        """跑一节：fast 直接记满，sim 按 20 秒步进，real 按真人节奏，live 真播。

        服务端是「最后一次上报覆盖」而不是取最大值（实测：20 → 发 5 → 变回 5），
        所以这里必须用「服务端当前值」做基线，并且上报值只增不减，
        否则一节课已学的进度会被更小的值抹掉、状态回退成未完成。
        """
        cid, avid = t["course_id"], t["avid"]
        cache = getattr(self, "_fresh_cache", None)
        fresh = fresh_studytime(getattr(self, "client", None), cid, avid, cache)
        base = max(int(t.get("studytime") or 0), int(fresh or 0))
        t = dict(t)
        t["studytime"] = base
        if base > 0:
            pct = int(100.0 * base / max(1, int(t.get("lengths") or 0)))
            try:
                self.app.q.put(("tip", "%s：从 %s 续播（已学 %d%%）"
                                % ((t.get("title") or "")[:16], hms(base), pct),
                                None, None))
            except Exception:                                       # noqa: BLE001
                pass
        if mode == "live":
            pl = getattr(self, "_player", None)
            if pl is None:
                raise core.ApiError("真播模式的浏览器没起来")
            if base > 0:
                raise core.ApiError(
                    "这一节已有 %d 秒进度，真播会从头播放并把进度覆盖成更小的值，"
                    "已跳过；请改用「快速补齐 / 模拟进度 / 模拟真人」" % base)
            title = t["title"][:16]

            def _tick(cur, dur):
                total = dur or t["lengths"] or 0
                self.app.q.put(("tip", "真播中：%s · %d/%d 秒（%d%%）"
                                % (title, int(cur), int(total),
                                   int(100.0 * cur / total) if total else 0),
                                None, None))

            st = pl.play_section(cid, avid, t.get("studytime") or 0,
                                 stop=self.app.stop_evt, on_tick=_tick, poll=2.0)
            if st != "done":
                raise core.ApiError("真播被停止")
            return
        if mode == "real":
            def _rec(cur):
                self.client.video_record(cid, avid, cur, note=vnote(t, cur))

            def _step(cur, left):
                self.app.q.put(("tip", "真人播放中：%s · 本节 %d%%（还剩 %d 分钟）"
                                % (t["title"][:16],
                                   int(100.0 * cur / max(1, t["lengths"])),
                                   (left + 59) // 60), None, None))

            core.pace_real(_rec, t["lengths"], base,
                           stop=self.app.stop_evt, on_step=_step)
        elif mode == "sim":
            cur = base
            while cur < t["lengths"] and not self.app.stop_evt.is_set():
                cur = min(cur + 20, t["lengths"])
                self.client.video_record(cid, avid, cur, note=vnote(t, cur))
                time.sleep(1.0)
        else:
            self.client.video_record(cid, avid, t["lengths"], note=vnote(t, t["lengths"]))
        if cache is not None:
            cache.setdefault(cid, {})[avid] = int(t.get("lengths") or 0)

    def _run_worker(self, todo, mode, workers=1):
        q = self.app.q
        # 先跑「已经学过但没学完」的（按进度降序），再跑没开始的 —— 点开始是接着上次，而不是从第一课重来
        self._fresh_cache = {}
        todo = sorted(todo, key=lambda t: -int(t.get("studytime") or 0))
        total = len(todo)
        ok = 0
        if mode == "live":
            workers = 1                    # 一个浏览器只能播一节课
        try:
            if mode == "live":
                self._run_live(todo, total)
                return
            if workers <= 1:
                for i, t in enumerate(todo, 1):
                    if self.app.stop_evt.is_set():
                        break
                    q.put(("tip", "[%d/%d] %s %s" % (i, total,
                                                     t["course_title"][:12],
                                                     t["title"][:20]), None, None))
                    try:
                        self._one_task(t, mode)
                        ok += 1
                        q.put(("task_ok", t["course_id"], t["avid"], None))
                    except (core.ApiError, core.NetworkError) as e:
                        q.put(("msg", "ERROR", "第 %d 节失败：%s" % (i, str(e)[:80]), None))
                    q.put(("task_progress", i, total, None))
                q.put(("task_done", ok, total, mode))
                return

            # ---- 并发：worker 池按节同时上报 ----
            done = 0
            guard = threading.Lock()
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(self._one_task, t, mode): t for t in todo}
                for fut in as_completed(futs):
                    t = futs[fut]
                    with guard:
                        done += 1
                        n = done
                    try:
                        fut.result()
                        with guard:
                            ok += 1
                        q.put(("task_ok", t["course_id"], t["avid"], None))
                    except core.AuthExpired as e:
                        q.put(("msg", "ERROR", "登录失效，已停止：%s" % str(e)[:60], None))
                        self.app.stop_evt.set()
                    except (core.ApiError, core.NetworkError) as e:
                        q.put(("msg", "ERROR", "%s · %s 失败：%s"
                               % (t["course_title"][:10], t["title"][:14],
                                  str(e)[:60]), None))
                    q.put(("task_progress", n, total, None))
                    q.put(("tip", "[完成 %d/%d · %d 路] %s %s"
                           % (n, total, workers, t["course_title"][:10],
                              t["title"][:18]), None, None))
            q.put(("task_done", ok, total, "%d 路并发" % workers))
        except core.AuthExpired as e:
            q.put(("task_done", ok, total, "登录失效：%s" % str(e)[:60]))
        except Exception as e:                                  # noqa: BLE001
            q.put(("task_done", ok, total, "异常：%r" % (e,)))

    def _run_live(self, todo, total):
        """真播模式：开一个浏览器，按顺序把每节真播完（进度由页面自己上报）。"""
        q = self.app.q
        ok = 0
        try:
            import wj_player

            _rec, cookie, _token = self.client.store.get(with_secret=True)
            q.put(("tip", "正在启动浏览器（Edge/Chrome）…", None, None))
            self._player = wj_player.Player()
            self._player.start(cookie)
            q.put(("tip", "浏览器已就绪（%s）。真播期间请不要关掉它。"
                   % self._player.browser, None, None))
            for i, t in enumerate(todo, 1):
                if self.app.stop_evt.is_set():
                    break
                q.put(("tip", "[%d/%d] 真播 %s %s"
                       % (i, total, t["course_title"][:12], t["title"][:20]),
                       None, None))
                self._one_task(t, "live")
                ok += 1
                q.put(("task_ok", t["course_id"], t["avid"], None))
                q.put(("task_progress", i, total, None))
        except Exception as e:                                  # noqa: BLE001
            msg = str(e)[:400]
            q.put(("msg", "ERROR", "真播中断：%s" % str(e)[:120], None))
            if ok == 0:
                q.put(("live_fail", msg, None, None))
        finally:
            try:
                if getattr(self, "_player", None):
                    self._player.close()
            except Exception:                                   # noqa: BLE001
                pass
            self._player = None
            q.put(("task_done", ok, total, "真播"))

    def stop(self):
        self.app.stop_evt.set()
        self.tip("正在停止 …")

    def on_done(self, ok, total, note):
        self.running = False
        self.b_stop.configure(state="disabled")
        self.b_go.configure(state="normal")
        self.tip("结束：成功 %d / %d 节%s" % (ok, total, ("（%s）" % note) if note else ""))
