# -*- coding: utf-8 -*-
"""建一个干净的测试数据目录：一个账号 + 一个假接口地址。"""
import os
import shutil
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)

home = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "..", "testhome")
home = os.path.abspath(home)
if os.path.exists(home):
    shutil.rmtree(home, ignore_errors=True)
os.environ["WJ_HOME"] = home

import json
import urllib.parse

import wj_core as c

lg, st, cl = c.build(quiet=True, console=False)


def make_cookie(token):
    """文旌的 user_token 形如 think:%7B"access_token":"…"%7D —— 按真实格式拼一份。"""
    payload = json.dumps({"token": {"access_token": token, "expires_in": 9999999999},
                          "exp": 9999999999}, separators=(",", ":"))
    return "user_token=think:" + urllib.parse.quote(payload, safe="") + "; PHPSESSID=mock"


rec = st.add("测试账号-张三", make_cookie("mock-valid-token-0001"), use=True)
print("home      :", lg.home)
print("accounts  :", [(r["id"], r["alias"], r["status"]) for r in st.all()])
print("log path  :", lg.log_path())
