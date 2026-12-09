#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest_tui.py —— 菜单程序（wj_tui.py）的自动走查
==================================================
用管道喂按键，把菜单项 1/4/6/7/9 全走一遍，检查输出与副作用。
和 selftest.py 一样自带 mock，不碰真站。

    python selftest_tui.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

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

PORT = 18997
BASE = "http://127.0.0.1:%d" % PORT
PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print("  [%s] %s %s" % ("PASS" if cond else "FAIL", name, extra))
    return cond


def cookie(token):
    blob = json.dumps({"token": {"access_token": token}}, separators=(",", ":"))
    return "user_token=" + urllib.parse.quote("think:" + blob, safe="") + "; x=1"


def main():
    home = tempfile.mkdtemp(prefix="wj-tui-")
    httpd = mock_server.start(PORT)
    time.sleep(0.4)

    script = "\n".join([
        "2",            # 空列表
        "",             # pause
        "1", "2", "测试号", cookie("mock-valid-token-0001"), "",   # add: 选 2=Cookie + 校验 + pause
        "4", "",        # 校验全部
        "6", "", "1", "",   # 补进度：课程1 → 试跑1节 → pause
        "7", "",        # 看日志
        "9", "",        # 体检
        "0",            # 退出
    ]) + "\n"

    env = dict(os.environ)
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "WJ_HOME": home, "WJ_API_BASE": BASE,
                "WJ_ORIGIN": "https://school.wenjingketang.com"})
    p = subprocess.run([sys.executable, os.path.join(HERE, "wj_tui.py")],
                       input=script, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=120)
    out = p.stdout + p.stderr

    print("=" * 74)
    print("菜单程序自动走查")
    print("=" * 74)

    check("程序正常退出", p.returncode == 0, "exit=%s" % p.returncode)
    check("抬头显示工具名", "文旌课堂 · 账号与进度工具" in out)
    check("空账号时列表给提示", "还没有账号" in out)
    check("添加账号走通", "已保存 acc_" in out, )
    check("保存时校验通过", "校验通过" in out)
    check("校验全部 1/1 有效", "共 1 个，异常 0 个" in out)
    check("补进度：拉到目录并试跑", "课程 #1" in out and "完成 1/1 节" in out)
    check("日志页有接口调用记录", "接口调用" in out)
    check("体检通过", "结论：正常" in out)
    check("退出提示数据目录", "再见。数据在" in out)
    check("全程无 traceback", "Traceback" not in out)

    acc_path = os.path.join(home, "accounts.json")
    check("账号已落盘", os.path.exists(acc_path))
    if os.path.exists(acc_path):
        accs = json.load(open(acc_path, encoding="utf-8"))
        check("落盘 1 个账号", len(accs["accounts"]) == 1)
        check("别名正确", accs["accounts"][0]["alias"] == "测试号")
        check("状态记为 ok", accs["accounts"][0]["status"] == "ok")

    logs = []
    d = os.path.join(home, "logs")
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.endswith(".jsonl"):
                for line in open(os.path.join(d, f), encoding="utf-8"):
                    line = line.strip()
                    if line:
                        logs.append(json.loads(line))
    check("日志有 接口调用 事件",
          any(r.get("event") == "接口调用" for r in logs), "共 %d 条" % len(logs))
    check("日志无明文 token",
          not any("mock-valid-token" in json.dumps(r, ensure_ascii=False)
                  for r in logs))

    httpd.shutdown()
    shutil.rmtree(home, ignore_errors=True)

    print("\n通过 %d 项，失败 %d 项" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：" + ", ".join(FAIL))
        print("\n--- 程序输出（尾部）---")
        print("\n".join(out.splitlines()[-30:]))
    else:
        print("全部通过。")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
