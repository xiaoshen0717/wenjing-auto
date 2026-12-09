#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mock_server.py —— 文旌课堂接口的假服务器（自测专用）
=====================================================
不连真站，本地起一个同形状的接口，用来验收：
    - 账号添加/切换/删除/重启后仍在
    - 每次接口调用都有日志（字段完整）
    - 401 明确提示且不崩溃
    - 500 / 206 触发重试

用法（一般由 selftest.py 自动拉起，也可手动）：
    python mock_server.py --port 18999

形态与真站一致：
    请求头 Authorization: Bearer <token>、Guard: user、Client-Type: pc
    响应 {code, message, msg, data}，code=0 成功，401 登录失效
"""

import json
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VALID_TOKENS = {"mock-valid-token-0001", "mock-valid-token-0002"}
FAIL_ONCE_PATHS = {}          # path -> 剩余失败次数（用来测重试）
CALLS = []                    # 收到的请求流水，自测里可查

# 账号密码登录用（自测里 client.login 走这套）
MOCK_USER = "13800000000"
MOCK_PWD = "mock-pass-123"
MOCK_LOGIN_TOKEN = "mock-login-token-0001"
VALID_TOKENS.add(MOCK_LOGIN_TOKEN)

# 登录后 /school/user/info 返回的学校上下文（真实接口里 partner.id 就是 Pid 头）
MOCK_SCHOOL_ID = "8888"
MOCK_PARTNERCODE = "10000001"
USERINFO_FAIL = [False]      # /__mock__/fail_userinfo 开关：让 user/info 返回非 0 业务码

# 这些业务接口后端会校验 Pid 头（=学校 id），缺了就 422
_REQUIRE_PID = {"/school/userCourse/index", "/school/userCourse/info",
                "/school/resource/videoIndex", "/school/resource/videoRecord",
                "/school/resource/videoClick", "/school/resource/getPlayAuth",
                "/school/resource/signVideo"}


COURSES = [
    {"course_id": 1, "course_title": "模拟课程 A · 马克思主义基本原理",
     "partnercode": "10000001", "video_num": 4, "study_progress": 25},
    {"course_id": 2, "course_title": "模拟课程 B · 大学英语",
     "partnercode": "10000001", "video_num": 6, "study_progress": 0},
    {"course_id": 3, "course_title": "模拟课程 C · 数据库原理",
     "partnercode": "10000001", "video_num": 3, "study_progress": 0},
]

_CHAPTERS = {
    1: [("第一章 总论", [(1001, "1.1 课程导学", 120, 0), (1002, "1.2 基本概念", 300, 120)]),
        ("第二章 进阶", [(1003, "2.1 案例分析", 600, 0), (1004, "2.2 小结", 90, 0)])],
    2: [("Unit 1", [(2001, "1.1 Listening", 240, 240), (2002, "1.2 Reading", 480, 0),
                    (2003, "1.3 Writing", 300, 0)]),
        ("Unit 2", [(2004, "2.1 Grammar", 360, 0), (2005, "2.2 Translation", 420, 0),
                    (2006, "2.3 Review", 150, 0)])],
    3: [("第 1 章 关系模型", [(3001, "1.1 关系代数", 300, 300),
                             (3002, "1.2 SQL 基础", 540, 0),
                             (3003, "1.3 索引与优化", 360, 0)])],
}


RECORDS = []                 # 所有 videoRecord 上报（含并发），测试用
_REC_LOCK = threading.Lock()


def _record(course_id, avid, studytime):
    with _REC_LOCK:
        RECORDS.append({"course_id": int(course_id or 1),
                        "avid": int(avid or 0),
                        "studytime": int(studytime or 0),
                        "ts": time.time()})


def _best_study(course_id, avid, default):
    """服务端记忆：取该节收到过的最大 studytime（模拟真实平台的进度累积）。"""
    with _REC_LOCK:
        vals = [r["studytime"] for r in RECORDS
                if r["avid"] == int(avid) and r["course_id"] == int(course_id or 1)]
    return max([int(default or 0)] + vals)


def _video_index(course_id):
    cid = int(course_id or 1)
    plan = _CHAPTERS.get(cid) or _CHAPTERS[1]
    chapters = []
    for i, (name, vids) in enumerate(plan, 1):
        chapters.append({
            "chapter_id": i, "fullchapter": name,
            "video_all": [{"avid": a, "title": t, "lengths": ln,
                           "studytime": _best_study(cid, a, st), "is_sign": 0}
                          for (a, t, ln, st) in vids],
        })
    return {
        "code": 0, "message": "ok", "msg": "ok",
        "data": {
            "course_id": cid,
            "video_schedule": 100,
            "video_num": sum(len(v) for _, v in plan),
            "can_study": 1,
            "study_tips": "",
            "list": chapters,
        },
    }


def _token_ok(handler):
    auth = handler.headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        return None
    tok = auth[7:].strip()
    return tok if tok in VALID_TOKENS else None


class Handler(BaseHTTPRequestHandler):
    server_version = "MockWJ/1.0"

    def log_message(self, *a):
        pass

    def _send(self, code, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle(self, method):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        q = urllib.parse.parse_qs(u.query)
        body = {}
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                body = {}

        CALLS.append({"method": method, "path": path, "query": q, "body": body,
                      "guard": self.headers.get("Guard"),
                      "client_type": self.headers.get("Client-Type"),
                      "origin": self.headers.get("Origin"),
                      "pid": self.headers.get("Pid")})

        # 账号密码登录（不需要 token，走和真实接口一样的契约）
        if path == "/school/login":
            u_ = str(body.get("username") or "")
            p_ = str(body.get("pwd") or "")
            if u_ != MOCK_USER or p_ != MOCK_PWD:
                return self._send(200, {"code": 1, "msg": "用户名密码错误！",
                                        "data": ""})
            if str(body.get("client_type") or "") != "pc":
                return self._send(200, {"code": 1, "msg": "client_type 必须是 pc",
                                        "data": ""})
            return self._send(200, {"code": 0, "msg": "ok", "data": {
                "token": {"access_token": MOCK_LOGIN_TOKEN,
                          "expires_in": 7200,
                          "refresh_token": "mock-refresh-token-0001",
                          "refresh_expires_in": 604800}}})
        if path == "/__mock__/fail_next":
            p = body.get("path")
            FAIL_ONCE_PATHS[p] = int(body.get("times", 1))
            return self._send(200, {"code": 0, "msg": "ok",
                                    "data": FAIL_ONCE_PATHS})
        if path == "/__mock__/fail_userinfo":
            # 让 user/info 返回非 401 的业务错误，用来验证"业务错误 != 登录失效"
            USERINFO_FAIL[0] = bool(body.get("on", True))
            return self._send(200, {"code": 0, "msg": "ok",
                                    "data": USERINFO_FAIL[0]})
        if path == "/__mock__/calls":
            return self._send(200, {"code": 0, "msg": "ok", "data": CALLS})

        # 人为失败（测重试）
        left = FAIL_ONCE_PATHS.get(path, 0)
        if left > 0:
            FAIL_ONCE_PATHS[path] = left - 1
            if left % 2 == 1:
                return self._send(500, {"code": 500, "msg": "mock 500"},
                                  status=500)
            return self._send(206, {"code": 206, "msg": "mock 206"})

        tok = _token_ok(self)
        if not tok:
            return self._send(401, {"code": 401,
                                    "message": "登录状态已失效，请登录后操作",
                                    "msg": "登录状态已失效，请登录后操作",
                                    "data": None})

        # 与真实后端一致：业务接口校验 Pid 头（学校 id），缺了返回 422
        if path in _REQUIRE_PID and not (self.headers.get("Pid") or "").strip():
            return self._send(200, {"code": 422, "msg": "学校id不能为空",
                                    "data": None})

        # 当前登录人档案（白名单，不加 Pid 也通；返回 partnerUser 学校上下文）
        if path == "/school/user/info":
            if USERINFO_FAIL[0]:
                return self._send(200, {"code": 422, "msg": "学校id不能为空"})
            return self._send(200, {"code": 0, "msg": "ok", "data": {
                "user": {"user_id": 1001, "partner_id": int(MOCK_SCHOOL_ID),
                         "username": MOCK_USER},
                "partnerUser": {
                    "partner": {"id": int(MOCK_SCHOOL_ID),
                                "name": "模拟学校"},
                    "student": {"partnercode": MOCK_PARTNERCODE,
                                "name": "模拟学员"},
                },
            }})

        if path == "/school/userCourse/index":
            # 与真实接口同构：{code:0, data:{data:[...], total:N}}
            items = list(COURSES)
            kw = str(body.get("keyword") or "").strip()
            if kw:
                items = [c for c in items if kw in c["course_title"]]
            limit = int(body.get("limit") or 10)
            page = int(body.get("page") or 1)
            start = max(0, (page - 1) * limit)
            return self._send(200, {"code": 0, "msg": "ok", "data": {
                "data": items[start:start + limit], "total": len(items)}})

        if path == "/school/userCourse/info":
            cid = int((q.get("course_id") or ["1"])[0])
            if cid != 1:
                return self._send(200, {"code": 4001, "msg": "课程不存在",
                                        "data": None})
            return self._send(200, {"code": 0, "msg": "ok",
                                    "data": {"course_id": 1,
                                             "course_title": "模拟课程",
                                             "video_schedule": 100}})

        if path == "/school/resource/videoIndex":
            return self._send(200, _video_index(int(body.get("course_id") or 1)))

        if path == "/school/resource/videoRecord":
            _record(body.get("course_id"), body.get("avid"), body.get("studytime"))
            return self._send(200, {"code": 0, "msg": "ok",
                                    "data": {"course_id": body.get("course_id"),
                                             "avid": body.get("avid"),
                                             "studytime": body.get("studytime")}})

        if path == "/mock/records":
            with _REC_LOCK:
                data = list(RECORDS)
            return self._send(200, {"code": 0, "msg": "ok", "data": data})

        if path == "/school/resource/videoClick":
            return self._send(200, {"code": 0, "msg": "ok", "data": 1})

        if path == "/school/resource/getPlayAuth":
            return self._send(200, {"code": 0, "msg": "ok",
                                    "data": {"playauth": "mock-playauth",
                                             "vid": "mock-vid"}})

        if path == "/school/resource/signVideo":
            return self._send(200, {"code": 0, "msg": "ok", "data": 1})

        return self._send(404, {"code": 404, "msg": "no such path", "data": None})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


def start(port=18999, host="127.0.0.1"):
    httpd = ThreadingHTTPServer((host, port), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="文旌课堂假接口服务器")
    p.add_argument("--port", type=int, default=18999)
    p.add_argument("--host", default="127.0.0.1")
    a = p.parse_args()
    h = start(a.port, a.host)
    print("mock 已启动 http://%s:%d  有效 token: %s"
          % (a.host, a.port, ", ".join(sorted(VALID_TOKENS))))
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        h.shutdown()
        print("已停止。")
