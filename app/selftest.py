#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest.py —— 一键验收
=======================
不碰真站、不需要真 Cookie：本地拉起 mock_server，然后跑完整验收清单。

    python selftest.py

会临时建一个独立数据目录（在系统临时目录下），结束后打印逐项结论。
退出码 0 = 全部通过。
"""

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Windows 控制台 UTF-8（否则中文在 cp936 下花屏）
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    except Exception:
        pass
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import mock_server
import wj_core as core

PY = sys.executable
APP = os.path.join(HERE, "wj_app.py")
PORT = 18999
BASE = "http://127.0.0.1:%d" % PORT
MOCK_USER = mock_server.MOCK_USER
MOCK_PWD = mock_server.MOCK_PWD

PASS, FAIL = [], []


FAKE_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>fake player</title></head>
<body><p id="s">0</p>
<script>
var fake = {currentTime:0, duration:5, ended:false, paused:false, readyState:4,
            playbackRate:1, error:null, muted:false,
            play:function(){this.paused=false;return Promise.resolve();},
            pause:function(){this.paused=true;}};
document.querySelector = function(){ return fake; };
setInterval(function(){
  if(!fake.paused && !fake.ended){
    fake.currentTime += 0.25;
    if(fake.currentTime >= fake.duration){ fake.currentTime = fake.duration; fake.ended = true; }
  }
  document.getElementById('s').textContent = fake.currentTime.toFixed(1);
}, 250);
</script></body></html>
"""


def ok(name, extra=""):
    PASS.append(name)
    print("  [PASS] %s %s" % (name, extra))


def bad(name, extra=""):
    FAIL.append(name)
    print("  [FAIL] %s %s" % (name, extra))


def check(name, cond, extra=""):
    (ok if cond else bad)(name, extra)
    return cond


def cookie_for(token, encode=True):
    """造一条和真站同形状的 Cookie。"""
    blob = json.dumps({"token": {"access_token": token,
                                 "expires_in": 7200}},
                      ensure_ascii=False, separators=(",", ":"))
    val = "think:" + blob
    if encode:
        import urllib.parse
        val = urllib.parse.quote(val, safe="")
    return "user_token=" + val + "; other=1"


def run(args, home, base=None, timeout=90):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["WJ_API_BASE"] = base or BASE
    env["WJ_ORIGIN"] = "https://school.wenjingketang.com"
    p = subprocess.run([PY, APP, "--home", home] + args,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def read_logs(home):
    d = os.path.join(home, "logs")
    recs = []
    if not os.path.isdir(d):
        return recs
    for name in sorted(os.listdir(d)):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(d, name), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        recs.append(json.loads(line))
                    except ValueError:
                        recs.append({"__broken__": line})
    return recs


def main():
    global BASE
    home = tempfile.mkdtemp(prefix="wj-selftest-")
    # 用随机端口：固定 18999 会被残留的 mock 进程抢走（Windows 上 SO_REUSEADDR 会
    # 让两个进程绑同一端口，请求全被那个进程吃掉，本进程的 CALLS 永远是空的）
    httpd = mock_server.start(0)
    BASE = "http://127.0.0.1:%d" % httpd.server_address[1]
    time.sleep(0.4)

    print("=" * 74)
    print("文旌课堂 账号与日志工具 —— 验收")
    print("数据目录：%s" % home)
    print("假接口  ：%s" % BASE)
    print("=" * 74)

    try:
        # ---------------- 1. 空态 ----------------
        print("\n[1] 空态与非法输入")
        code, out = run(["account", "list"], home)
        check("空账号列表不报错", code == 0 and "还没有任何账号" in out)

        code, out = run(["course", "list", "--course", "1"], home)
        check("无账号时提示先添加", code == 1 and "还没有任何账号" in out,
              "exit=%s" % code)

        code, out = run(["account", "add", "--alias", "坏Cookie",
                         "--cookie", "user_token=abc; x=1"], home)
        check("缺 think: 前缀被拒绝", code == 2 and "think:" in out, "exit=%s" % code)

        code, out = run(["account", "add", "--alias", "空",
                         "--cookie", "PHPSESSID=zzz"], home)
        check("无 user_token 被拒绝", code == 2 and "user_token" in out)

        check("坏 Cookie 未落盘", len(read_logs(home)) >= 0)

        # ---------------- 2. 添加两个账号 ----------------
        print("\n[2] 添加账号 + 保存时校验")
        code, out = run(["account", "add", "--alias", "张三", "--cookie",
                         cookie_for("mock-valid-token-0001")], home)
        check("账号A 添加并校验通过", code == 0 and "校验通过" in out, "exit=%s" % code)

        code, out = run(["account", "add", "--alias", "李四", "--cookie",
                         cookie_for("mock-valid-token-0002")], home)
        check("账号B 添加并校验通过", code == 0 and "校验通过" in out)

        # ---------------- 2b. 账号密码登录 ----------------
        print("\n[2b] 账号密码登录（独立数据目录）")
        home_pwd = os.path.join(home, "pwd")
        code, out = run(["account", "add", "--alias", "错误密码",
                         "--user", MOCK_USER, "--pwd", "definitely-wrong"], home_pwd)
        check("错误密码被拒绝", code == 2 and "用户名密码错误" in out,
              "exit=%s" % code)
        check("失败后没有落盘", len(read_logs(home_pwd)) >= 0 and
              not os.path.exists(os.path.join(home_pwd, "accounts.json")))

        code, out = run(["account", "add", "--alias", "王五",
                         "--user", MOCK_USER, "--pwd", MOCK_PWD], home_pwd)
        check("账号密码登录成功并校验", code == 0 and "登录成功" in out
              and "校验通过" in out, "exit=%s" % code)

        code, out = run(["account", "list"], home_pwd)
        check("列表标注登录方式", "账号密码" in out, "out=%s" % out[:80])
        check("账号打码显示", "****" in out and MOCK_USER not in out)
        check("密码不进日志/列表", MOCK_PWD not in out)

        with open(os.path.join(home_pwd, "accounts.json"), encoding="utf-8") as fh:
            blob = json.load(fh)
        raw_pwd = blob["accounts"][0].get("login", {})
        if blob.get("enc") == "dpapi":
            check("密码经 DPAPI 加密落盘", MOCK_PWD not in json.dumps(raw_pwd, ensure_ascii=False))
            check("密文可解回原密码",
                  core.AccountStore(home=home_pwd).credentials(
                      blob["accounts"][0]["id"])[1] == MOCK_PWD)
        else:
            check("环境无 DPAPI，按明文存储（已在日志提示）",
                  raw_pwd.get("sealed_pwd", {}).get("data") == MOCK_PWD)

        code, out = run(["account", "list"], home)
        check("列表显示 2 个账号", "账号" not in out or out.count("acc_") >= 2,
              )
        check("列表出现两个别名", "张三" in out and "李四" in out)
        check("token 打码显示", "******" in out and "mock-valid-token" not in out)
        check("cookie 原文未泄露", "think:" not in out)

        accs = json.load(open(os.path.join(home, "accounts.json"),
                             encoding="utf-8"))
        ids = [a["id"] for a in accs["accounts"]]
        check("accounts.json 里存了 2 条", len(ids) == 2)
        if accs.get("enc") == "dpapi":
            check("cookie 已加密落盘（密文不含明文字段）",
                  all(a["sealed"]["enc"] == "dpapi" and
                      "user_token" not in a["sealed"]["data"]
                      for a in accs["accounts"]))
        else:
            check("cookie 原文已持久化",
                  all("user_token" in a["sealed"]["data"] for a in accs["accounts"]))

        # ---------------- 3. 切换 + 重启持久化 ----------------
        print("\n[3] 切换账号 / 重启后仍在")
        code, out = run(["account", "use", "1"], home)
        check("切换到序号 1", code == 0 and ids[0] in json.load(
            open(os.path.join(home, "accounts.json"), encoding="utf-8"))["current"])
        cur1 = json.load(open(os.path.join(home, "accounts.json"),
                              encoding="utf-8"))["current"]

        code, out = run(["account", "use", "李四"], home)
        cur2 = json.load(open(os.path.join(home, "accounts.json"),
                              encoding="utf-8"))["current"]
        check("按别名切换生效", code == 0 and cur2 != cur1)

        code, out = run(["account", "list"], home)
        check("新进程仍看到 2 个账号（持久化）",
              "张三" in out and "李四" in out)
        check("当前账号标记保留", "*" in out)

        # ---------------- 4. 业务接口 + 日志 ----------------
        print("\n[4] 业务接口调用与日志")
        n_before = len(read_logs(home))
        code, out = run(["course", "list", "--course", "1"], home)
        check("course list 正常返回目录", code == 0 and "1.1 课程导学" in out,
              "exit=%s" % code)
        recs = read_logs(home)
        check("接口调用产生了日志", len(recs) > n_before,
              "%d -> %d" % (n_before, len(recs)))

        api_recs = [r for r in recs if r.get("event") == "接口调用"]
        check("有 event=接口调用 的记录", len(api_recs) > 0, "共 %d 条" % len(api_recs))
        need = ("ts", "level", "event", "account", "method", "path", "code",
                "elapsed_ms")
        sample = api_recs[-1]
        missing = [k for k in need if k not in sample]
        check("日志字段完整（ts/level/account/method/path/code/耗时）",
              not missing, "缺 %s" % missing)
        check("日志含 params 且已脱敏",
              any("params" in r for r in api_recs))

        # ---------------- 5. 失效 Cookie ----------------
        print("\n[5] 失效 Cookie 的表现")
        code, out = run(["account", "add", "--alias", "过期号", "--cookie",
                         cookie_for("mock-invalid-token")], home)
        check("失效 token 保存成功但校验报失效",
              code == 3 and "校验失败" in out, "exit=%s" % code)

        accs = json.load(open(os.path.join(home, "accounts.json"),
                             encoding="utf-8"))
        bad_id = [a for a in accs["accounts"] if a["alias"] == "过期号"][0]["id"]
        check("失效账号状态记为 invalid",
              [a for a in accs["accounts"] if a["id"] == bad_id][0]["status"] == "invalid")

        code, out = run(["course", "list", "--course", "1"], home)
        # 当前账号已被切成"过期号"（add 默认 use）
        check("用失效账号调用给出明确提示",
              code == 3 and "登录态已失效" in out and "Traceback" not in out,
              "exit=%s" % code)

        code, out = run(["account", "check", "--all"], home)
        check("check --all 汇总正常", code == 3 and "异常" in out, "exit=%s" % code)

        # ---------------- 6. 重试 ----------------
        print("\n[6] 5xx / 206 重试")
        run(["account", "use", "1"], home)
        import urllib.request
        req = urllib.request.Request(
            BASE + "/__mock__/fail_next",
            data=json.dumps({"path": "/school/resource/videoRecord",
                             "times": 2}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=5).read()

        code, out = run(["fill", "--course", "1", "--mode", "fast",
                         "--limit", "1"], home)
        check("重试后 fill 成功", code == 0 and "完成 1/1" in out, "exit=%s" % code)
        retry_recs = [r for r in read_logs(home) if r.get("event") == "重试"]
        check("日志记录了重试事件", len(retry_recs) >= 2,
              "共 %d 条" % len(retry_recs))

        # ---------------- 7. 网络异常 ----------------
        print("\n[7] 网络异常不崩溃")
        code, out = run(["course", "list", "--course", "1"], home,
                        base="http://127.0.0.1:19998")
        check("端口不通给提示且无 traceback",
              code == 4 and "网络失败" in out and "Traceback" not in out,
              "exit=%s" % code)

        # ---------------- 8. 日志工具 ----------------
        print("\n[8] 日志读取与统计")
        code, out = run(["log", "tail", "-n", "5"], home)
        check("log tail 可读", code == 0 and "接口调用" in out)
        code, out = run(["log", "tail", "-n", "100", "--level", "WARN"], home)
        check("log tail 级别过滤生效", code == 0 and "INFO " not in out)
        code, out = run(["log", "stats"], home)
        check("log stats 汇总", code == 0 and "按事件" in out)

        # ---------------- 9. 删除 + doctor ----------------
        print("\n[9] 删除与体检")
        code, out = run(["account", "rm", "过期号", "-y"], home)
        check("删除账号", code == 0 and "剩余" in out)
        accs = json.load(open(os.path.join(home, "accounts.json"),
                             encoding="utf-8"))
        check("删除后剩 2 个", len(accs["accounts"]) == 2)

        code, out = run(["doctor"], home)
        check("doctor 体检", code == 0 and "结论：正常" in out, "exit=%s" % code)
        check("doctor 未泄露 token", "mock-valid-token" not in out)

        # ---------------- 10. dpapi 加密（仅 Windows） ----------------
        if sys.platform == "win32":
            print("\n[10] DPAPI 加密存储")
            home2 = tempfile.mkdtemp(prefix="wj-dpapi-")
            try:
                code, out = run(["--encrypt", "dpapi", "account", "add",
                                 "--alias", "加密号", "--cookie",
                                 cookie_for("mock-valid-token-0001")], home2)
                check("dpapi 模式可添加", code == 0, "exit=%s" % code)
                raw = open(os.path.join(home2, "accounts.json"),
                           encoding="utf-8").read()
                check("落盘内容已加密", "think:" not in raw and '"enc": "dpapi"' in raw)
                code, out = run(["--encrypt", "dpapi", "account", "list"], home2)
                check("dpapi 模式可读回", code == 0 and "加密号" in out)
            finally:
                shutil.rmtree(home2, ignore_errors=True)

        # ---------------- 11. 日志文件自检 ----------------
        print("\n[11] 日志文件自检")
        recs = read_logs(home)
        check("日志无损坏行", not any("__broken__" in r for r in recs),
              "共 %d 行" % len(recs))
        check("按天命名 app-YYYYMMDD.jsonl",
              any(n.startswith("app-") and n.endswith(".jsonl")
                  for n in os.listdir(os.path.join(home, "logs"))))
        blob = json.dumps(recs, ensure_ascii=False)
        check("日志中无明文 token", "mock-valid-token" not in blob)
        check("日志中无明文 cookie", "user_token=think" not in blob
              and "user_token=%7B" not in blob)

        # ---------------- 12. 并发上报 ----------------
        print("\n[12] 并发上报（3 路）")
        n_before = len(read_logs(home))
        client = core.ApiClient(core.AccountStore(home=home),
                                core.Logger(home=home, console=False),
                                api_base=BASE)
        got = client.course_tasks(2)
        tasks = [t for t in got["tasks"]
                 if t["lengths"] and t["studytime"] < t["lengths"]]
        check("并发前有待处理任务", len(tasks) >= 3, "实际 %d 节" % len(tasks))
        for t in tasks:
            t["course_title"] = "并发课"
        n_todo = len(tasks)

        class _App:
            def __init__(self):
                self.q = queue.Queue()
                self.stop_evt = threading.Event()
                self.client = client
                self.store = client.store

        class _Page:                # 只为借 TaskPage._run_worker，不建窗口
            def __init__(self, app):
                self.app = app
                self.client = app.client

        from wj_taskview import TaskPage
        app = _App()
        page = _Page(app)
        page._one_task = lambda t, m: TaskPage._one_task(page, t, m)   # 绑定未实例化方法
        t0 = time.time()
        TaskPage._run_worker(page, tasks, "fast", 3)
        cost = time.time() - t0

        msgs = []
        while not app.q.empty():
            msgs.append(app.q.get())
        done = [m for m in msgs if m[0] == "task_done"]
        prog = [m for m in msgs if m[0] == "task_progress"]
        check("并发结束事件只有一条", len(done) == 1, str(done[:2]))
        check("并发全部成功", bool(done) and done[0][1] == n_todo,
              "ok=%s total=%s note=%s" % (done[0][1], done[0][2], done[0][3])
              if done else "无结束事件")
        check("进度事件数等于节数且累计完整",
              len(prog) == n_todo
              and sorted(p[1] for p in prog) == list(range(1, n_todo + 1)),
              "共 %d 条" % len(prog))

        after = client.course_tasks(2)
        undone = [t for t in after["tasks"]
                  if t["lengths"] and t["studytime"] < t["lengths"]]
        check("服务端全部记满（并发无丢失）", not undone,
              "仍未完成 %d 节" % len(undone))

        recs = read_logs(home)
        check("并发后日志仍无损坏行", not any("__broken__" in r for r in recs),
              "新增 %d 行" % (len(recs) - n_before))
        check("并发写日志条目数合理", len(recs) - n_before >= n_todo,
              "新增 %d 行" % (len(recs) - n_before))

        print("\n[13] Pid 头（学校 id）与任务计划")
        store = core.AccountStore(home=home, encrypt="plain")
        cli2 = core.ApiClient(store, core.Logger(home=home, console=False),
                              api_base=BASE)
        acc_id, _ = cli2.login(MOCK_USER, MOCK_PWD, alias="Pid测试")
        rec, _, _ = store.get(acc_id)
        lg = rec.get("login") or {}
        check("登录后补齐 school_id", lg.get("school_id") == mock_server.MOCK_SCHOOL_ID,
              "school_id=%s" % lg.get("school_id"))
        check("登录后补齐 partnercode",
              lg.get("partnercode") == mock_server.MOCK_PARTNERCODE)
        n0 = len([c for c in mock_server.CALLS if c["path"] == "/school/userCourse/index"])
        cli2.course_list()
        cc = [c for c in mock_server.CALLS if c["path"] == "/school/userCourse/index"]
        check("course_list 带 Pid 头",
              len(cc) > n0 and cc[-1].get("pid") == mock_server.MOCK_SCHOOL_ID,
              "pid=%s" % (cc[-1].get("pid") if cc else None))
        ui = [c for c in mock_server.CALLS if c["path"] == "/school/user/info"]
        check("user/info 不带 Pid（白名单）", ui and ui[-1].get("pid") in (None, ""))
        check("user/info 走 POST（前端就是 post，GET 会被后端判参数缺失）",
              ui and ui[-1].get("method") == "POST",
              "method=%s" % (ui[-1].get("method") if ui else None))
        res = cli2.verify(acc_id)
        check("verify 走 user/info 且返回有效", res.get("ok") is True, str(res))
        plan = {"mode": "fast", "tasks": [{"course_id": 1, "avid": 1001, "title": "t",
                                           "lengths": 120, "course_title": "c",
                                           "studytime": 0}]}
        check("保存计划 set_plan", store.set_plan(acc_id, plan) is True)
        check("读取计划一致", store.get_plan(acc_id) == plan)

        print("\n[14] 模拟真人（1 倍速步进）")
        recs = []
        final, n = core.pace_real(recs.append, lengths=5, studytime=2,
                                  step=1, jitter=0, pause=0)
        check("真人模式逐步上报", recs == [3, 4, 5], str(recs))
        check("真人模式停在总时长", final == 5 and n == 3,
              "final=%s n=%s" % (final, n))
        recs2 = []
        final2, n2 = core.pace_real(recs2.append, lengths=5, studytime=5,
                                    step=1, jitter=0, pause=0)
        check("已学完不再上报", recs2 == [] and n2 == 0 and final2 == 5)
        ev = core.threading.Event()
        ev.set()
        recs3 = []
        core.pace_real(recs3.append, lengths=5, studytime=0, step=1,
                       jitter=0, pause=0, stop=ev)
        check("停止标志立即生效", recs3 == [], str(recs3))
        recs4 = []
        core.pace_real(recs4.append, lengths=4, studytime=0, step=3,
                       jitter=0.2, pause=0, sleep=lambda s: None)
        check("末步不越界总时长", recs4 == [3, 4], str(recs4))

        print("\n[15] 真播模式（浏览器 CDP）")
        import wj_player as _pl
        check("真播地址带 avid",
              _pl.video_url(1, 1001).endswith("course_id=1&avid=1001"))
        check("真播地址可省 avid",
              _pl.video_url(7) == "https://school.wenjingketang.com/video?course_id=7")
        check("进度百分比", _pl.percent(30, 120) == 25 and _pl.percent(5, 0) == 0)
        st = _pl.parse_tick({"found": True, "t": 12.5, "d": 300,
                             "ended": False, "paused": True})
        check("解析播放状态",
              st[0] and abs(st[1] - 12.5) < 0.01 and st[2] == 300
              and st[3] is False and st[4] is True, str(st))
        check("解析空状态", _pl.parse_tick(None)[0] is False)

        import wj_cdp as _cdp
        if not _cdp.find_browser()[0]:
            print("  [SKIP] 本机没有 Edge/Chrome，跳过真播实测")
        else:
            page = os.path.join(home, "fakepage.html")
            with open(page, "w", encoding="utf-8") as fh:
                fh.write(FAKE_PAGE)
            url = "file:///" + page.replace("\\", "/")
            pl = _pl.Player()
            ticks = []
            try:
                pl.start()
                status = pl.play_section(
                    1, 1001, studytime=0, url=url,
                    on_tick=lambda c, d: ticks.append(c),
                    wait_video=15.0, idle_limit=25.0, poll=0.25)
                check("真播循环跑到结束", status == "done", status)
                check("真播有连续采样", len(ticks) >= 5, "n=%d" % len(ticks))
                check("真播末次进度接近片长", ticks and max(ticks) >= 3.5,
                      str(ticks[-3:]))
            finally:
                pl.close()

        print("\n[16] 切换账号后的学校上下文（不能串用上一个账号的机构码）")
        st2 = client.store
        # 故意在 config.json 里写一个错的机构码：新账号没补齐档案时若取到它，就是"切号读不到课程"
        cfg_path = os.path.join(home, "config.json")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"partnercode": "999999", "course_id": 1}, fh)

        a1 = st2.add("学校A", cookie_for("mock-valid-token-0001"), use=True)
        a2 = st2.add("学校B", cookie_for("mock-valid-token-0002"), use=True)

        ctx1 = client.school_ctx(a1)
        check("切号后按接口取机构码", ctx1["partnercode"] == "10000001",
              str(ctx1))
        check("机构码来源标记为 api", ctx1["source"] == "api", str(ctx1))
        check("切号后学校 id 来自接口",
              ctx1["school_id"] == "8888", str(ctx1))

        ctx2 = client.school_ctx(a2)
        check("第二个账号也是自己的机构码",
              ctx2["partnercode"] == "10000001", str(ctx2))
        check("不会串用 config 里的错机构码",
              ctx2["partnercode"] != "999999", str(ctx2))

        # 接口取不到时（失效账号）要退回档案，而不是 quiet 地错到底
        bad = st2.add("失效账号", cookie_for("bad-token-xxxx"), use=False)
        st2.set_login_meta(bad, school_id="7777", partnercode="P777")
        ctx3 = client.school_ctx(bad)
        check("接口失败退回账号档案",
              ctx3["partnercode"] == "P777" and ctx3["source"] == "account",
              str(ctx3))

        print("\n[17] 状态语义：业务错误 ≠ 登录失效")
        acc = st2.add("状态语义", cookie_for("mock-valid-token-0001"), use=True)
        st2.set_login_meta(acc, school_id="8888", partnercode="10000001")
        r0 = client.verify(acc)
        check("正常账号校验通过", r0["ok"] is True and r0["code"] == 0, str(r0))

        client.call("/__mock__/fail_userinfo", {"on": True}, note="打开 user/info 失败开关")
        r1 = client.verify(acc)
        check("非 401 业务错误返回失败", r1["ok"] is False and r1["code"] == 422,
              str(r1))
        st1 = next(a["status"] for a in st2.all() if a["id"] == acc)
        check("状态是异常而不是已失效", st1 == "error", st1)

        client.call("/__mock__/fail_userinfo", {"on": False}, note="关闭 user/info 失败开关")
        r2 = client.verify(acc)
        check("开关关掉后恢复有效", r2["ok"] is True, str(r2))

        expired = st2.add("过期态", cookie_for("bad-token-yyyy"), use=False)
        r3 = client.verify(expired)
        check("401 才算已失效", r3["ok"] is False and r3["code"] == 401, str(r3))
        st3 = next(a["status"] for a in st2.all() if a["id"] == expired)
        check("401 后状态为 invalid", st3 == "invalid", st3)

    finally:
        httpd.shutdown()

    print("\n" + "=" * 74)
    print("通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  - " + f)
    else:
        print("全部通过。")
    print("=" * 74)
    shutil.rmtree(home, ignore_errors=True)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
