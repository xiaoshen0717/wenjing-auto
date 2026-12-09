# -*- coding: utf-8 -*-
"""极简 CDP（Chrome DevTools Protocol）客户端 + Edge 启动器。

只用标准库：socket / http.client / json / base64 / os / struct。
够用的范围：连一个页面 target，发 `Runtime.evaluate`、`Page.navigate`、
`Network.setCookie` 这类命令，拿回结果；不订阅事件（除了顺手丢掉）。
"""

import base64
import json
import os
import random
import socket
import struct
import subprocess
import sys
import time
import urllib.request

EDGE_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
)
CHROME_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
)


class CDPError(Exception):
    """CDP 层错误（连不上、命令报错、超时）。"""


def find_browser(prefer="edge"):
    """返回 (可执行文件路径, 名字)；找不到返回 (None, "")。"""
    order = (EDGE_PATHS, CHROME_PATHS) if prefer == "edge" else (CHROME_PATHS, EDGE_PATHS)
    names = ("Edge", "Chrome") if prefer == "edge" else ("Chrome", "Edge")
    for paths, name in zip(order, names):
        for p in paths:
            if p and os.path.isfile(p):
                return p, name
    return None, ""


def _http_json(url, timeout=3.0):
    req = urllib.request.Request(url, headers={"Host": "127.0.0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def wait_port(port, timeout=25.0, interval=0.4):
    """等调试端口起来，返回版本信息 dict；超时抛 CDPError。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            return _http_json("http://127.0.0.1:%d/json/version" % port)
        except Exception as exc:                            # noqa: BLE001
            last = exc
            time.sleep(interval)
    raise CDPError("调试端口 %d 没起来：%s" % (port, last))


def _profile_root():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "WenjingAuto")


def _try_launch(exe, port, profile, headless, extra_args):
    """按一套参数起一次，返回 Popen（成功）或抛 CDPError。"""
    try:
        os.makedirs(profile, exist_ok=True)
    except Exception:                                       # noqa: BLE001
        pass
    args = [
        exe,
        "--remote-debugging-port=%d" % port,
        "--remote-debugging-address=127.0.0.1",
        "--remote-allow-origins=*",
        "--user-data-dir=%s" % profile,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        # 关键：没有这行，脚本调 video.play() 会被自动播放策略拦掉
        "--autoplay-policy=no-user-gesture-required",
        "--disable-popup-blocking",
    ]
    if headless:
        args.append("--headless=new")
        args.append("--mute-audio")
    args.append("about:blank")
    args.extend([str(a) for a in extra_args])

    creation = 0x00000008 if os.name == "nt" else 0
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            creationflags=creation)
    try:
        wait_port(port, timeout=10.0, interval=0.3)
        return proc
    except CDPError:
        try:
            proc.terminate()
        except Exception:                                   # noqa: BLE001
            pass
        raise


def launch(port=None, profile=None, headless=False, extra_args=(), prefer="edge"):
    """启动一个带调试端口的浏览器；返回 (Popen 或 None, 路径, 名字, 端口)。

    会依次尝试几套参数，直到有一套管用（用户机器上「Edge 正以管理员权限运行」
    会让第一次启动静默失败，必须能自己退到别的方案）：

      1) 指定/默认 profile + 有窗口
      2) 本次运行专属 profile（不会和别人抢锁）+ 有窗口
      3) 专属 profile + 无头（headless 基本不受现有实例影响）
      4) 换成 Chrome 再来一遍

    如果端口上已经有带调试端口的实例（上次没关干净），直接复用它。
    """
    exe, name = find_browser(prefer)
    if not exe:
        raise CDPError("没找到 Edge/Chrome。真播模式需要本机装有 Edge 或 Chrome。")

    port = port or default_port()
    try:
        info = _http_json("http://127.0.0.1:%d/json/version" % port, timeout=1.0)
        if info.get("Browser"):
            return None, exe, name, port
    except Exception:                                       # noqa: BLE001
        pass

    root = _profile_root()
    tag = "%d" % int(time.time() % 100000)
    attempts = []
    base_profile = profile or os.path.join(root, "edge-profile")
    attempts.append((base_profile, bool(headless), exe, name))
    attempts.append((os.path.join(root, "edge-profile-%s" % tag), False, exe, name))
    attempts.append((os.path.join(root, "edge-profile-%s" % tag), True, exe, name))
    other_exe, other_name = find_browser("chrome" if prefer == "edge" else "edge")
    if other_exe:
        attempts.append((os.path.join(root, "browser-profile-%s" % tag), False,
                         other_exe, other_name))

    errors = []
    for prof, head, exe_i, name_i in attempts:
        p = default_port()
        try:
            proc = _try_launch(exe_i, p, prof, head, extra_args)
            return proc, exe_i, name_i, p
        except Exception as exc:                            # noqa: BLE001
            errors.append("%s%s@%d: %s" % (name_i, "(无头)" if head else "", p,
                                           str(exc)[:90]))
            continue

    raise CDPError(
        "浏览器没能带调试端口起来，真播用不了。\n"
        "常见原因：你已经开着一个**以管理员权限运行**的 Edge/Chrome，"
        "它会拦掉脚本拉起的实例。\n"
        "处理办法（任选）：1) 全部关掉 Edge/Chrome 再点开始；"
        "2) 先用「模拟真人」；3) 装个 Chrome，脚本会自动切过去。\n"
        "详细：%s" % " | ".join(errors[-3:]))


class WS(object):
    """够用就好的 WebSocket 客户端（RFC6455，文本帧 + ping/pong）。"""

    def __init__(self, url, timeout=10.0):
        self.url = url
        self.sock = None
        self.buf = b""
        self.timeout = timeout
        self._connect()

    # ---------- 握手 ----------
    def _connect(self):
        if not self.url.startswith("ws://"):
            raise CDPError("只支持 ws:// 地址：%s" % self.url)
        rest = self.url[len("ws://"):]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        if host in ("localhost", "", "[::1]"):
            host = "127.0.0.1"          # Edge 只监听 IPv4，localhost 可能先解析到 ::1
        port = int(port or 80)
        key = base64.b64encode(bytes(bytearray(random.getrandbits(8)
                                              for _ in range(16)))).decode()
        req = (
            "GET /%s HTTP/1.1\r\n"
            "Host: %s:%d\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ) % (path, host, port, key)
        sock = socket.create_connection((host, port), timeout=self.timeout)
        sock.sendall(req.encode())
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                raise CDPError("握手时连接被关闭")
            data += chunk
        head, _, tail = data.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise CDPError("握手失败：%s" % head.split(b"\r\n")[0].decode("latin-1"))
        self.sock = sock
        self.buf = tail
        sock.settimeout(self.timeout)

    # ---------- 收发 ----------
    def _send_frame(self, payload, opcode=0x1):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        mask = bytes(bytearray(random.getrandbits(8) for _ in range(4)))
        n = len(payload)
        head = bytearray([0x80 | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        head += mask
        masked = bytes(bytearray(b ^ mask[i % 4] for i, b in enumerate(payload)))
        self.sock.sendall(bytes(head) + masked)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise CDPError("连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_frame(self):
        b1, b2 = bytearray(self._read(2))
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._read(8))[0]
        mask = self._read(4) if masked else None
        payload = self._read(n) if n else b""
        if mask:
            payload = bytes(bytearray(b ^ mask[i % 4] for i, b in enumerate(payload)))
        return fin, opcode, payload

    def recv_text(self):
        """收一条完整文本消息；期间处理 ping/pong/close 与分片。"""
        chunks = []
        while True:
            fin, opcode, payload = self.recv_frame()
            if opcode == 0x9:                               # ping
                self._send_frame(payload, 0xA)
                continue
            if opcode == 0xA:                               # pong
                continue
            if opcode == 0x8:                               # close
                raise CDPError("浏览器关闭了调试连接")
            if opcode in (0x1, 0x2):
                chunks.append(payload)
            elif opcode == 0x0:
                chunks.append(payload)
            if fin:
                return b"".join(chunks).decode("utf-8", "replace")

    def send_json(self, obj):
        self._send_frame(json.dumps(obj, separators=(",", ":")))

    def close(self):
        try:
            if self.sock:
                self._send_frame(b"", 0x8)
        except Exception:                                   # noqa: BLE001
            pass
        try:
            if self.sock:
                self.sock.close()
        except Exception:                                   # noqa: BLE001
            pass


class Session(object):
    """一个页面 target 的 CDP 会话。"""

    def __init__(self, port=9222, url=None, timeout=25.0):
        self.port = port
        self._id = 0
        self.ws = None
        self.target = self._pick_target(url, timeout)

    def _pick_target(self, url, timeout):
        deadline = time.time() + timeout
        while True:
            try:
                targets = _http_json("http://127.0.0.1:%d/json/list" % self.port)
            except Exception as exc:                        # noqa: BLE001
                raise CDPError("拉不到 target 列表：%s" % exc)
            pages = [t for t in targets
                     if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if pages:
                return pages[0]
            if time.time() > deadline:
                raise CDPError("没有可用的页面 target")
            time.sleep(0.5)

    def open(self):
        # Edge 有时把 webSocketDebuggerUrl 里的端口吃掉（ws://127.0.0.1/devtools/...），
        # 这里统一按已知端口重写，避免连到 80。
        url = self.target.get("webSocketDebuggerUrl") or ""
        if url.startswith("ws://"):
            rest = url[len("ws://"):]
            _, _, path = rest.partition("/")
            url = "ws://127.0.0.1:%d/%s" % (self.port, path)
        self.ws = WS(url)
        return self

    def close(self):
        if self.ws:
            self.ws.close()
            self.ws = None

    def call(self, method, params=None, timeout=30.0):
        if not self.ws:
            raise CDPError("会话未打开")
        self._id += 1
        mid = self._id
        self.ws.send_json({"id": mid, "method": method, "params": params or {}})
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self.ws.recv_text())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CDPError("%s 失败：%s" % (method, msg["error"]))
                return msg.get("result", {})
        raise CDPError("%s 超时" % method)

    def eval(self, expr, timeout=30.0):
        """执行一段 JS，返回 {ok, value, err}。"""
        res = self.call("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": False,
        }, timeout=timeout)
        if res.get("exceptionDetails"):
            det = res["exceptionDetails"]
            return {"ok": False, "value": None,
                    "err": (det.get("exception") or {}).get("description")
                    or det.get("text") or "JS 异常"}
        return {"ok": True, "value": (res.get("result") or {}).get("value"),
                "err": ""}

    def goto(self, url, wait=True, timeout=30.0):
        self.call("Page.navigate", {"url": url}, timeout=timeout)
        if wait:
            self.wait_load(timeout)

    def wait_load(self, timeout=30.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            r = self.eval("document.readyState")
            if r["ok"] and r["value"] == "complete":
                return True
            time.sleep(0.3)
        return False

    def set_cookie(self, name, value, domain=".wenjingketang.com",
                   url=None, timeout=10.0):
        params = {"name": name, "value": value, "domain": domain}
        if url:
            params = {"name": name, "value": value, "url": url}
        try:
            return self.call("Network.setCookie", params, timeout=timeout)
        except CDPError:
            # 有些版本要先把 Network 域打开
            self.call("Network.enable", {}, timeout=timeout)
            return self.call("Network.setCookie", params, timeout=timeout)


def default_port():
    """挑一个没被占的调试端口（从 9222 往上试）。"""
    for port in range(9222, 9260):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    return 9222


def _main(argv):
    exe, name = find_browser()
    print("浏览器：", name, exe or "(没找到)")
    if not exe:
        return 2
    port = default_port()
    print("端口：", port)
    proc, _, _, real_port = launch(port)
    s = Session(real_port).open()
    s.goto("https://example.com")
    print("标题：", s.eval("document.title")["value"])
    print("UA：", s.eval("navigator.userAgent")["value"][:60])
    s.close()
    if proc:
        proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
