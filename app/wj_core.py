#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wj_core.py —— 文旌课堂工具的核心层
==================================
三件事：
    1. 账号存储（Cookie 原文 → access_token，可加密）
    2. 日志（JSONL 按天轮转 + 终端分级输出）
    3. HTTP 客户端（Bearer 认证、重试、401 自动标记失效、每次调用都落日志）

本模块不含任何界面，CLI（wj_app.py）和 Web 面板（wj_web.py）都只调它。
零第三方依赖：仅用标准库。

复用自 D:\\dsh\\wenjing-auto\\wenjing_auto.py 的：
    - token_from_cookie 的解析口径（think:{...} → token.access_token）
    - api_call 的请求头组合（Guard: user / Client-Type: pc / Bearer）
    - retries=3、401 判定、信封 {code, message, msg, data}
"""

import base64
import ctypes
import ctypes.wintypes as wintypes
import hashlib
import json
import os
import random
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

# ==========================================================================
# 0. 运行环境
# ==========================================================================
if sys.platform == "win32":
    try:
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    # 打包成 --windowed 的 exe 后，stdout/stderr 是 None；
    # 不兜住的话任何一次 print / sys.stdout.write 都会把进程带崩。
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# 数据根目录：优先 WJ_HOME，其次按平台习惯挑第一个可写的目录。
# 打包成 exe 后如果 ~\.wenjing-auto 不可写（受限账户 / 安全软件 / 域策略），
# 会自动退到 %LOCALAPPDATA%\WenjingAuto，而不是带着"日志写不进去"继续跑。


def _writable_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".wj_probe")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def resolve_home():
    env = os.environ.get("WJ_HOME")
    if env:
        return os.path.abspath(env)          # 明确指定就照办，不再兜底

    legacy = os.path.join(os.path.expanduser("~"), ".wenjing-auto")
    exe_data = (os.path.join(os.path.dirname(sys.executable), "data")
                if getattr(sys, "frozen", False) else None)
    cands = []
    la = os.environ.get("LOCALAPPDATA")
    if la:
        cands.append(os.path.join(la, "WenjingAuto"))
    cands.append(legacy)
    if exe_data:
        cands.append(exe_data)
    import tempfile
    cands.append(os.path.join(tempfile.gettempdir(), "WenjingAuto"))

    # 旧数据可能在别的候选目录里（换版本、清过 dist、以前装在 exe 旁边）：
    # 挑第一个有 accounts.json 的当来源，搬到新位置，避免"更新一次账号就没了"。
    sources = [p for p in [legacy, exe_data,
                           os.path.join(la, "WenjingAuto") if la else None,
                           os.path.join(tempfile.gettempdir(), "WenjingAuto")]
               if p]

    for c in cands:
        if _writable_dir(c):
            dst = os.path.join(c, "accounts.json")
            _merge_accounts(dst, sources, exclude=os.path.abspath(c))
            return c
    return cands[0]


def _read_accounts(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj, dict) and isinstance(obj.get("accounts"), list):
            return obj
    except Exception:
        pass
    return None


def _merge_accounts(dst_path, sources, exclude=None):
    """把各候选目录里的账号并进 dst —— 只增不减，按 id+别名去重。

    以前是"目标没有文件才复制"，两个目录各有一半账号时会丢一半；现在每次都并。
    """
    base = _read_accounts(dst_path) or {"version": 1, "current": None, "accounts": []}
    have_ids = {a.get("id") for a in base["accounts"]}
    have_alias = {a.get("alias") for a in base["accounts"]}
    changed = False
    for src_dir in sources:
        src_dir = os.path.abspath(src_dir) if src_dir else None
        if not src_dir or (exclude and src_dir == exclude):
            continue
        src = _read_accounts(os.path.join(src_dir, "accounts.json"))
        if not src:
            continue
        for a in src["accounts"]:
            aid, al = a.get("id"), a.get("alias")
            if aid in have_ids or (al and al in have_alias):
                continue
            base["accounts"].append(a)
            have_ids.add(aid)
            if al:
                have_alias.add(al)
            changed = True
        if not base.get("current") and src.get("current"):
            base["current"] = src["current"]
            changed = True
    if changed:
        try:
            tmp = dst_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(base, f, ensure_ascii=False, indent=2)
            os.replace(tmp, dst_path)
        except OSError:
            pass


DEFAULT_HOME = resolve_home()
# 有 DPAPI 就用它（密码/令牌不落明文），否则退回 plain
DEFAULT_ENCRYPT = "dpapi" if sys.platform == "win32" else "plain"

API_BASE = os.environ.get("WJ_API_BASE", "https://php.wenjingketang.com")
# 账号密码登录：POST {client_type:'pc', username, pwd} → data.token
LOGIN_PATH = "/school/login"
LOGIN_COURSE_LIST = "/school/userCourse/index"
USER_INFO_PATH = "/school/user/info"
# 前端 axios 请求拦截器的白名单：这些路径不拼 Pid 头（后端也不校验学校 id）。
# 其余路径（含 videoIndex / videoRecord / userCourse/index）后端要求 Pid=学校id，
# 否则返回 code=422 "学校id不能为空"。
_NO_PID_PATHS = ("/school/login", "/user/info", "/school/user/info",
                 "/school/schools", "/school/user/bindSchool")
ORIGIN = os.environ.get("WJ_ORIGIN", "https://school.wenjingketang.com")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

COOKIE_HINT = (
    "正确取法：登录文旌课堂后按 F12 → Network → 点任一发往 php.wenjingketang.com 的请求 "
    "→ Request Headers → 复制整条 Cookie（其中必须含 user_token=think:%7B...%7D）"
)

LEVELS = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}


# ==========================================================================
# 1. 异常
# ==========================================================================
class WJError(Exception):
    """所有可预期的业务异常基类。"""


class CookieFormatError(WJError):
    """Cookie 格式非法（缺 user_token / 缺 think: 前缀 / JSON 结构不对）。"""


class AuthExpired(WJError):
    """code == 401，该账号登录态已失效。"""


class ApiError(WJError):
    """接口返回非 0 的 code，或重试后仍失败。"""

    def __init__(self, message, code=None, path=None):
        super().__init__(message)
        self.code = code
        self.path = path


class NetworkError(WJError):
    """重试耗尽仍是网络层错误（超时 / DNS / 连接被拒）。"""


# ==========================================================================
# 2. 脱敏工具
# ==========================================================================
def mask(secret, keep_tail=4):
    """
    任何密钥离开内存去终端/日志之前都必须过这里。
    'abcdefghijklmnop' -> '******mnop'
    """
    if not secret:
        return "***"
    s = str(secret)
    if len(s) <= keep_tail:
        return "*" * max(3, len(s))
    return "*" * 6 + s[-keep_tail:]


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def mask_user(u):
    """手机号/学号打码：13800001234 -> 138****1234。"""
    if not u:
        return ""
    u = str(u)
    if len(u) >= 8:
        return u[:3] + "****" + u[-4:]
    if len(u) > 2:
        return u[0] + "***" + u[-1]
    return "*" * len(u)


# 日志里参数名命中这些词的直接打码
SENSITIVE_KEYS = ("token", "cookie", "authorization", "password", "passwd",
                  "secret", "refresh")


def mask_params(params):
    """请求参数脱敏：参数名含敏感词的值一律打码。"""
    if not isinstance(params, dict):
        return params
    out = {}
    for k, v in params.items():
        if any(s in str(k).lower() for s in SENSITIVE_KEYS):
            out[k] = mask(v)
        else:
            out[k] = v
    return out


def short_reason(exc, limit=140):
    """
    把异常压成一行写日志。
    提示语里带着 "user_token=think:..." 这种示例，落盘前要切掉，
    否则日志里会出现 think: 字样，干扰"日志无明文 cookie"的核查。
    """
    s = str(exc)
    for cut in ("正确取法", "F12 → Network"):
        if cut in s:
            s = s.split(cut)[0]
    return s.strip()[:limit]


# ==========================================================================
# 3. 日志
# ==========================================================================
class Logger:
    """
    双通道日志：
        - 文件：<home>/logs/app-YYYYMMDD.jsonl，一行一条 JSON，按天轮转，超期自动清理
        - 终端：<时间> <级别> <事件> <附注>，低于 level 的不打印
    目录不可写时不抛异常，降级为只用终端输出并给出明确错误。
    """

    def __init__(self, home=None, level="INFO", console=True, keep_days=14,
                 quiet=False):
        self.home = home or DEFAULT_HOME
        self.log_dir = os.path.join(self.home, "logs")
        self.level = LEVELS.get(str(level).upper(), 20)
        self.console = console and not quiet
        self.keep_days = keep_days
        self._file_error = None
        self._lock = threading.Lock()      # 多线程并发上报时保护日志文件与终端输出
        self.sink = None                   # 界面上挂的回调：每条日志实时推给 GUI（按账号分组）
        self._ensure_dir()
        self._prune()

    # ---- 目录与轮转 ----
    def _ensure_dir(self):
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            probe = os.path.join(self.log_dir, ".wj_probe")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.remove(probe)
        except OSError as e:
            self._file_error = "日志目录不可写：%s（%s）" % (self.log_dir, e)
            sys.stderr.write("!! " + self._file_error + " —— 仅输出到终端\n")

    def _prune(self):
        if not os.path.isdir(self.log_dir):
            return
        cutoff = datetime.now() - timedelta(days=self.keep_days)
        for name in os.listdir(self.log_dir):
            m = re.match(r"app-(\d{8})\.jsonl$", name)
            if not m:
                continue
            try:
                d = datetime.strptime(m.group(1), "%Y%m%d")
            except ValueError:
                continue
            if d < cutoff:
                try:
                    os.remove(os.path.join(self.log_dir, name))
                except OSError:
                    pass

    def log_path(self, when=None):
        when = when or datetime.now()
        return os.path.join(self.log_dir, "app-%s.jsonl" % when.strftime("%Y%m%d"))

    # ---- 写入 ----
    def log(self, level, event, account=None, **fields):
        level = str(level).upper()
        if LEVELS.get(level, 20) < self.level:
            return
        now = datetime.now()
        rec = {
            "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
            "level": level,
            "event": event,
            "account": account or "-",
        }
        for k, v in fields.items():
            if v is not None:
                rec[k] = v

        if self.console:
            with self._lock:
                self._print(now, level, event, account, fields)
        if self.sink is not None:
            try:
                self.sink(dict(rec))
            except Exception:
                pass
        if self._file_error:
            return

        # 按天写入；跨天时自动换文件。加锁：并发上报时不能让两行交错写坏 JSON
        try:
            with self._lock:
                with open(self.log_path(now), "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as e:
            self._file_error = "日志写入失败：%r" % (e,)
            sys.stderr.write("!! " + self._file_error + "\n")

    def _print(self, now, level, event, account, fields):
        color = {"DEBUG": "\033[90m", "INFO": "\033[36m",
                 "WARN": "\033[33m", "ERROR": "\033[31m"}.get(level, "")
        reset = "\033[0m" if color else ""
        tail = []
        if account and account != "-":
            tail.append("@%s" % account)
        for k in ("method", "path", "code", "elapsed_ms", "attempt", "note",
                  "alias", "reason", "extra"):
            if fields.get(k) is not None:
                tail.append("%s=%s" % (k, fields[k]))
        if fields.get("params"):
            tail.append("params=%s" % json.dumps(fields["params"], ensure_ascii=False))
        line = "%s%s %-5s%s %-22s %s" % (
            color, now.strftime("%H:%M:%S"), level, reset, event, " ".join(tail))
        sys.stdout.write(line.rstrip() + "\n")
        sys.stdout.flush()

    # ---- 便捷方法 ----
    def debug(self, event, **kw):
        self.log("DEBUG", event, **kw)

    def info(self, event, **kw):
        self.log("INFO", event, **kw)

    def warn(self, event, **kw):
        self.log("WARN", event, **kw)

    def error(self, event, **kw):
        self.log("ERROR", event, **kw)

    # ---- 读取（Web 面板 / log tail 用）----
    def read_recent(self, limit=100, level=None, account=None):
        if not os.path.isdir(self.log_dir):
            return []
        files = sorted(
            [f for f in os.listdir(self.log_dir) if re.match(r"app-\d{8}\.jsonl$", f)],
            reverse=True)
        want = LEVELS.get(str(level).upper(), 0) if level else 0
        out = []
        for name in files:
            path = os.path.join(self.log_dir, name)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    lines = fh.readlines()
            except OSError:
                continue
            for line in reversed(lines):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if want and LEVELS.get(rec.get("level"), 0) < want:
                    continue
                if account and account not in ("-", "", None):
                    if rec.get("account") != account:
                        continue
                out.append(rec)
                if len(out) >= limit:
                    return out
        return out


# ==========================================================================
# 4. 账号存储
# ==========================================================================
def parse_cookie(cookie_text):
    """
    从"整条 Cookie 字符串"里解析出 access_token。

    站点前端（axios 请求拦截器）的原始逻辑等价于：
        value = cookie['user_token']
        token = JSON.parse(value.split('think:')[1]).token.access_token

    返回 {"access_token":..., "cookie":..., "expires_hint":...}
    格式不对抛 CookieFormatError，并在消息里带上正确取法。
    """
    if not cookie_text or not str(cookie_text).strip():
        raise CookieFormatError("Cookie 为空。" + COOKIE_HINT)

    text = str(cookie_text).strip().strip('"').strip("'")
    # 允许用户连 "Cookie: " 前缀一起复制
    if text.lower().startswith("cookie:"):
        text = text[7:].strip()

    m = re.search(r"(?:^|[;\s])user_token=([^;]*)", text)
    if not m:
        raise CookieFormatError("未找到 user_token 字段。" + COOKIE_HINT)

    raw = urllib.parse.unquote(m.group(1).strip())
    if "think:" not in raw:
        raise CookieFormatError(
            "user_token 缺少 'think:' 前缀（当前值开头：%s...）。%s"
            % (raw[:12], COOKIE_HINT))
    raw = raw.split("think:", 1)[1]

    try:
        obj = json.loads(raw)
    except ValueError:
        raise CookieFormatError(
            "user_token 里的 JSON 解不开（可能复制时被截断或转义丢失）。" + COOKIE_HINT)

    tok = obj.get("token") if isinstance(obj, dict) else None
    if isinstance(tok, dict):
        at = tok.get("access_token") or tok.get("token")
    elif isinstance(tok, str):
        at = tok
    else:
        at = None
    if not at or len(str(at)) < 10:
        raise CookieFormatError(
            "解析结果里没有 access_token（结构应为 {\"token\":{\"access_token\":\"...\"}}）。"
            + COOKIE_HINT)

    return {
        "access_token": str(at),
        "cookie": text,
        # 只保留过期时间用于展示，不外传
        "expires_in": (tok or {}).get("expires_in") if isinstance(tok, dict) else None,
    }


def cookie_from_login(data):
    """
    把 /school/login 的返回体拼成 user_token cookie。

    前端原逻辑：
        document.cookie = "user_token=" + encodeURIComponent(
            "think:" + JSON.stringify({token: data.token}))
    这里照抄，产出与"手工从浏览器复制"完全一致的字符串，
    后面所有解析/校验路径都不用改。
    """
    tok = (data or {}).get("token")
    if not isinstance(tok, dict) or not tok.get("access_token"):
        raise ApiError("登录响应里没有 access_token，账号密码可能不对")
    raw = "think:" + json.dumps({"token": tok}, ensure_ascii=False,
                                separators=(",", ":"))
    return "user_token=" + urllib.parse.quote(raw, safe="")


class _Sealer:
    """
    可选的本地加密。
        plain —— 原样 JSON（配合 0600 权限）
        dpapi —— Windows DPAPI（CryptProtectData，绑定当前用户，标准库 ctypes 实现）

    说明：Python 标准库没有 AES，所以"加密"只有 DPAPI 这一条真路子；
    非 Windows 平台请用 plain 并自行保证家目录权限。
    """

    def __init__(self, mode="plain"):
        self.mode = (mode or "plain").lower()
        if self.mode == "dpapi" and sys.platform != "win32":
            raise WJError("dpapi 加密仅在 Windows 可用，请改用 --encrypt plain")

    # ---- Windows DPAPI ----
    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _dpapi(self, data, protect):
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        blob_in = self._BLOB(len(data), ctypes.cast(
            ctypes.create_string_buffer(data, len(data)),
            ctypes.POINTER(ctypes.c_char)))
        blob_out = self._BLOB()
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        args = ([ctypes.byref(blob_in), None, None, None, None, 0,
                 ctypes.byref(blob_out)] if protect
                else [ctypes.byref(blob_in), None, None, None, None, 0,
                      ctypes.byref(blob_out)])
        ok = fn(*args)
        if not ok:
            raise WJError("DPAPI 调用失败（错误码 %s）" % ctypes.get_last_error())
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)

    # ---- 对外 ----
    def seal(self, text):
        if self.mode == "dpapi":
            return {"enc": "dpapi",
                    "data": base64.b64encode(
                        self._dpapi(text.encode("utf-8"), True)).decode("ascii")}
        return {"enc": "plain", "data": text}

    def unseal(self, blob):
        if not isinstance(blob, dict):
            raise WJError("账号文件结构异常：sealed 字段不是对象")
        enc = blob.get("enc", "plain")
        if enc == "dpapi":
            if sys.platform != "win32":
                raise WJError("账号文件是 dpapi 加密的，只能在原 Windows 用户下读取")
            return self._dpapi(base64.b64decode(blob["data"]), False).decode("utf-8")
        return blob.get("data", "")


class AccountStore:
    """
    accounts.json 结构：
    {
      "schema": 1,
      "enc": "plain" | "dpapi",
      "current": "acc_1a2b3c",
      "accounts": [
        {"id":"acc_1a2b3c","alias":"张三","created_at":"...","updated_at":"...",
         "status":"ok|invalid|unknown","last_check":"...","last_code":0,
         "note":"","sealed":{"enc":"plain","data":"<cookie 原文>"}}
      ]
    }
    id 由 cookie 的 sha256 前 6 位派生，稳定且不泄露原文。
    """

    SCHEMA = 1

    def __init__(self, home=None, encrypt=None, logger=None):
        self.home = home or DEFAULT_HOME
        self.path = os.path.join(self.home, "accounts.json")
        self.sealer = _Sealer(encrypt or DEFAULT_ENCRYPT)
        self.logger = logger
        self._data = None
        # DPAPI 在个别受限环境（沙箱/服务账号）会失败，先探一次，失败降级并记一笔
        if self.sealer.mode == "dpapi":
            try:
                self.sealer.unseal(self.sealer.seal("probe"))
            except Exception as e:
                if self.logger:
                    self.logger.warn("账号文件改用明文存储（DPAPI 不可用）",
                                     reason=short_reason(e))
                self.sealer = _Sealer("plain")

    # ---- 落盘 ----
    def _load(self):
        if self._data is not None:
            return self._data
        if not os.path.exists(self.path):
            self._data = {"schema": self.SCHEMA, "enc": self.sealer.mode,
                          "current": None, "accounts": []}
            return self._data
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                obj = json.load(fh)
        except (OSError, ValueError) as e:
            raise WJError("账号文件读不出来（%s）：%s\n"
                          "如果确认要重建，把它删掉再执行 add。" % (self.path, e))
        if obj.get("enc") and obj["enc"] != self.sealer.mode:
            # 读的时候按文件自带的加密方式解开，写回时再统一成当前模式
            self.sealer = _Sealer(obj["enc"])
        obj.setdefault("accounts", [])
        obj.setdefault("current", None)
        self._data = obj
        return obj

    def _save(self):
        data = self._load()
        data["enc"] = self.sealer.mode
        tmp = self.path + ".tmp"
        try:
            os.makedirs(self.home, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
            if sys.platform != "win32":
                os.chmod(self.path, 0o600)
        except OSError as e:
            raise WJError("账号文件写入失败（%s）：%s" % (self.path, e))

    # ---- 增删改查 ----
    def _new_id(self, cookie):
        return "acc_" + hashlib.sha256(cookie.encode("utf-8")).hexdigest()[:6]

    def all(self):
        """返回展示用视图（cookie / token 全部打码）。"""
        data = self._load()
        out = []
        for i, a in enumerate(data["accounts"], 1):
            try:
                cookie = self.sealer.unseal(a.get("sealed", {}))
                tok = parse_cookie(cookie)["access_token"]
                cookie_masked = "user_token=think:***(%d 字节)" % len(cookie)
                token_masked = mask(tok)
            except Exception:
                cookie_masked, token_masked = "<无法解密>", "<无法解密>"
            out.append({
                "index": i,
                "id": a.get("id"),
                "alias": a.get("alias") or "",
                "status": a.get("status", "unknown"),
                "created_at": a.get("created_at"),
                "updated_at": a.get("updated_at"),
                "last_check": a.get("last_check"),
                "last_code": a.get("last_code"),
                "current": a.get("id") == data.get("current"),
                "cookie": cookie_masked,
                "token": token_masked,
                "note": a.get("note", ""),
                "login_kind": "账号密码" if (a.get("login") or {}).get("sealed_pwd") else "Cookie",
                "username": mask_user((a.get("login") or {}).get("username")),
                "school_id": (a.get("login") or {}).get("school_id") or "",
                "partnercode": (a.get("login") or {}).get("partnercode") or "",
                "has_plan": bool(a.get("plan")),
            })
        return out

    def get(self, ref=None, with_secret=False):
        """
        ref 支持：id（acc_xxx）/ 别名 / 序号（从 1 开始）/ None（当前账号）。
        返回 (record, cookie, token)；找不到抛 WJError。
        """
        data = self._load()
        if not data["accounts"]:
            raise WJError("还没有任何账号。先执行：python wj_app.py account add --alias 名字 --cookie \"...\"")

        target = None
        if ref in (None, "", "current"):
            if not data.get("current"):
                raise WJError("当前没有选中的账号，用 account use <序号> 选一个（或 add 时用 --use）。")
            target = next((a for a in data["accounts"] if a["id"] == data["current"]), None)
        else:
            ref = str(ref)
            if ref.isdigit():
                idx = int(ref) - 1
                if 0 <= idx < len(data["accounts"]):
                    target = data["accounts"][idx]
            if target is None:
                target = next((a for a in data["accounts"]
                               if a["id"] == ref or a.get("alias") == ref), None)
        if target is None:
            raise WJError("找不到账号：%s（用 account list 看可用序号）" % ref)

        cookie = self.sealer.unseal(target.get("sealed", {}))
        token = parse_cookie(cookie)["access_token"]
        if not with_secret:
            cookie = "user_token=think:***"
        return target, cookie, token

    def add(self, alias, cookie, use=True, username=None, pwd=None):
        par = parse_cookie(cookie)          # 格式不对会在这里抛
        data = self._load()
        acc_id = self._new_id(par["cookie"])
        now = _now()
        login = {}
        if username:
            login["username"] = str(username).strip()
        if pwd:
            login["sealed_pwd"] = self.sealer.seal(str(pwd))
        exist = next((a for a in data["accounts"] if a["id"] == acc_id), None)
        if exist:
            exist["alias"] = alias or exist.get("alias")
            exist["sealed"] = self.sealer.seal(par["cookie"])
            exist["updated_at"] = now
            exist["status"] = "unknown"
            if login:
                exist.setdefault("login", {}).update(login)
            action = "账号更新"
        else:
            if not alias:
                uname = login.get("username")
                alias = mask_user(uname) if uname else ("账号%d" % (len(data["accounts"]) + 1))
            data["accounts"].append({
                "id": acc_id,
                "alias": alias,
                "created_at": now,
                "updated_at": now,
                "status": "unknown",
                "last_check": None,
                "last_code": None,
                "note": "",
                "login": login,
                "sealed": self.sealer.seal(par["cookie"]),
            })
            action = "账号添加"
        if use or not data.get("current"):
            data["current"] = acc_id
        self._save()
        if self.logger:
            self.logger.info(action, account=acc_id, alias=alias,
                             note="%s，cookie %d 字节，token %s"
                                  % ("账号密码登录" if login.get("sealed_pwd") else "Cookie 导入",
                                     len(par["cookie"]), mask(par["access_token"])))
        return acc_id

    def credentials(self, acc_id):
        """返回 (username, pwd)；这条账号不是密码登录时返回 (None, None)。"""
        data = self._load()
        for a in data["accounts"]:
            if a["id"] != acc_id:
                continue
            lg = a.get("login") or {}
            uname = lg.get("username")
            pwd = None
            if lg.get("sealed_pwd"):
                try:
                    pwd = self.sealer.unseal(lg["sealed_pwd"])
                except Exception:
                    pwd = None
            return uname, pwd
        return None, None

    def set_cookie(self, acc_id, cookie):
        """重新登录拿到新 cookie 后写回（保留其余字段）。"""
        par = parse_cookie(cookie)
        data = self._load()
        for a in data["accounts"]:
            if a["id"] == acc_id:
                a["sealed"] = self.sealer.seal(par["cookie"])
                a["status"] = "unknown"
                a["updated_at"] = _now()
                self._save()
                return True
        return False

    def remember_login(self, acc_id, username, pwd):
        """给已有账号补上（或更新）登录用的账号密码。"""
        data = self._load()
        for a in data["accounts"]:
            if a["id"] == acc_id:
                lg = a.setdefault("login", {})
                if username:
                    lg["username"] = str(username).strip()
                if pwd:
                    lg["sealed_pwd"] = self.sealer.seal(str(pwd))
                a["updated_at"] = _now()
                self._save()
                return True
        return False

    def use(self, ref):
        data = self._load()
        rec, _, _ = self.get(ref)
        data["current"] = rec["id"]
        self._save()
        if self.logger:
            self.logger.info("切换账号", account=rec["id"], alias=rec.get("alias"))
        return rec["id"]

    def set_login_meta(self, acc_id, school_id=None, partnercode=None):
        """登录/校验后补齐学校上下文（Pid 头的学校 id + partnercode）。"""
        data = self._load()
        for a in data["accounts"]:
            if a["id"] == acc_id:
                lg = a.setdefault("login", {})
                if school_id not in (None, ""):
                    lg["school_id"] = str(school_id)
                if partnercode not in (None, ""):
                    lg["partnercode"] = str(partnercode)
                a["updated_at"] = _now()
                self._save()
                return True
        return False

    def set_plan(self, acc_id, plan):
        """保存某账号要刷的任务计划（plan 里存的是已勾选任务 id 清单）。"""
        data = self._load()
        for a in data["accounts"]:
            if a["id"] == acc_id:
                a["plan"] = plan
                a["updated_at"] = _now()
                self._save()
                if self.logger:
                    self.logger.info("保存任务计划", account=acc_id,
                                     alias=a.get("alias"),
                                     note="%d 项任务" % (len(plan.get("tasks") or [])))
                return True
        return False

    def get_plan(self, acc_id):
        """取回该账号已保存的计划，无则返回 None。"""
        data = self._load()
        for a in data["accounts"]:
            if a["id"] == acc_id:
                return a.get("plan")
        return None

    def remove(self, ref):
        data = self._load()
        rec, _, _ = self.get(ref)
        data["accounts"] = [a for a in data["accounts"] if a["id"] != rec["id"]]
        if data.get("current") == rec["id"]:
            data["current"] = data["accounts"][0]["id"] if data["accounts"] else None
        self._save()
        if self.logger:
            self.logger.warn("删除账号", account=rec["id"], alias=rec.get("alias"),
                             note="剩余 %d 个" % len(data["accounts"]))
        return rec["id"]

    def mark_status(self, acc_id, status, code=None):
        data = self._load()
        for a in data["accounts"]:
            if a["id"] == acc_id:
                a["status"] = status
                a["last_code"] = code
                a["last_check"] = _now()
                a["updated_at"] = _now()
                self._save()
                return True
        return False

    def current_id(self):
        return self._load().get("current")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ==========================================================================
# 5. HTTP 客户端
# ==========================================================================
def _envf(name, default):
    try:
        return float(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return float(default)


# 模拟真人：每 REAL_STEP 秒视频，等 REAL_STEP 秒真实时间（1 倍速）。
# 这几个环境变量只为自测能秒级跑完，正常使用不要设。
REAL_STEP = _envf("WJ_REAL_STEP", 10.0)
REAL_JITTER = _envf("WJ_REAL_JITTER", 0.15)      # 间隔上下浮动 ±15%，别整 10 秒一刀切
REAL_PAUSE = _envf("WJ_REAL_PAUSE", 0.02)        # 每步 2% 概率“走神”停一会儿


def _norm_courses(resp):
    """
    统一 /school/userCourse/index 的返回形状。

    真站：data = {total, per_page, current_page, last_page, data:[{id, content_id,
          code, course, startdate, enddate, ...}]}（分页器套一层，course_id 是 id，
          标题在 course 字段）
    mock：data = [{course_id, course_title}]
    统一成：{"data": [{"course_id", "course_title", "code", "startdate", "enddate"}],
             "total": N}
    """
    if isinstance(resp, str):
        try:
            resp = json.loads(resp)
        except ValueError:
            return {"data": [], "total": 0}
    if isinstance(resp, list):
        items, total = resp, len(resp)
    elif isinstance(resp, dict):
        inner = resp.get("data")
        if isinstance(inner, dict):                      # 分页器
            items = inner.get("data") or []
            total = inner.get("total") or len(items)
        elif isinstance(inner, list):
            items, total = inner, resp.get("total") or len(inner)
        else:
            items, total = [], 0
    else:
        items, total = [], 0
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        cid = it.get("course_id") or it.get("id")
        title = (it.get("course_title") or it.get("course") or it.get("title")
                 or it.get("name") or "")
        if not cid:
            continue
        out.append({
            "course_id": cid,
            "course_title": str(title).strip(),
            "code": it.get("code") or "",
            "content_id": it.get("content_id"),
            "startdate": it.get("startdate") or "",
            "enddate": it.get("enddate") or "",
        })
    return {"data": out, "total": int(total or len(out))}


def pace_real(record, lengths, studytime=0, step=None, jitter=None, pause=None,
              stop=None, on_step=None, sleep=None, rand=None):
    """
    按真人看视频的节奏上报：每前进 step 秒视频，就等 step 秒真实时间。

    record(studytime)  上报函数（调用方塞 video_record）
    lengths            视频总时长（秒）
    studytime          已学时长（秒），从这儿接着走
    stop               threading.Event，等的时候能被立刻打断
    on_step(cur, 剩余秒)  每报一次回调，界面用来刷提示
    返回 (最终 studytime, 上报次数)
    """
    step = float(step if step is not None else REAL_STEP)
    jitter = float(jitter if jitter is not None else REAL_JITTER)
    pause = float(pause if pause is not None else REAL_PAUSE)
    wait = sleep or time.sleep
    rnd = rand or random
    lengths = int(lengths or 0)
    cur = int(studytime or 0)
    step = max(1.0, step)
    if lengths <= 0 or cur >= lengths:
        return cur, 0
    n = 0
    while cur < lengths:
        if stop is not None and stop.is_set():
            break
        cur = min(lengths, cur + int(step))
        record(cur)
        n += 1
        if callable(on_step):
            try:
                on_step(cur, max(0, lengths - cur))
            except Exception:                                   # noqa: BLE001
                pass
        if cur >= lengths:
            break
        gap = step * (1.0 + rnd.uniform(-jitter, jitter))
        if pause > 0 and rnd.random() < pause:
            gap += rnd.uniform(15, 45)                          # 起来喝口水
        if stop is not None:
            if stop.wait(gap):
                break
        else:
            wait(gap)
    return cur, n


class ApiClient:
    """
    负责：
        - 组装请求头（Bearer + Guard/Client-Type + Origin/Referer）
        - 重试（206 / 5xx / 网络异常，retries=3，指数退避）
        - 401 → 标记账号 invalid + 抛 AuthExpired
        - 每次尝试都写一条日志（method/path/params/code/elapsed_ms/attempt）
    """

    RETRY_CODES = (206, 500, 502, 503, 504)
    NET_RETRIES = 3          # 网络类错误只快速试 3 次，之后进冷却（猛重试会延长封禁）

    def __init__(self, store, logger, api_base=None, origin=None,
                 retries=3, timeout=15, sleep_base=0.8):
        self.store = store
        self.log = logger
        self.api_base = (api_base or API_BASE).rstrip("/")
        self.origin = origin or ORIGIN
        self.retries = retries
        self.timeout = timeout
        self.sleep_base = sleep_base
        self._relogin_lock = threading.Lock()   # 并发上报时串行自动重登
        self._net_fail_at = 0.0                 # 上次网络被重置的时间
        self.net_cooldown = 60.0                # 冷却期内不再发请求（真站按频率重置 TLS）
        self._ctx_cache = {}                    # 账号 -> (ts, ctx)，减少 user/info 次数
        self.ctx_ttl = 600.0

    # ---- 单次请求 ----
    def _once(self, method, url, body, token, pid=None):
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.origin,
            "Referer": self.origin + "/",
            "User-Agent": UA,
            "Guard": "user",
            "Client-Type": "pc",
        }
        if token:
            headers["Authorization"] = "Bearer " + token
        if pid not in (None, "", "0"):
            # 前端拦截器对非白名单接口强制加 Pid=学校id，后端用它过滤课程/进度
            headers["Pid"] = str(pid)
        req = urllib.request.Request(url, data=body, headers=headers,
                                     method=method)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def call(self, path, payload=None, account_ref=None, note=""):
        """
        对外统一入口：401 且这条账号存了账号密码时，自动重新登录再重试一次。
        其余行为完全等同 _call_impl。
        """
        try:
            return self._call_impl(path, payload, account_ref, note)
        except AuthExpired:
            # 并发上报时可能多个线程同时撞 401，串行重登，避免同一账号重复登录
            with self._relogin_lock:
                ok = self.relogin(account_ref)
            if not ok:
                raise
            self.log.info("自动重登", note="cookie 已刷新，重试 %s" % path)
            return self._call_impl(path, payload, account_ref, note)

    def login(self, username, pwd, alias=None, use=True, target_id=None):
        """
        账号密码登录：POST /school/login {client_type:'pc', username, pwd}
        成功后把返回的 token 拼成 user_token cookie 存起来，返回 (acc_id, data)。
        """
        payload = {"client_type": "pc", "username": str(username).strip(),
                   "pwd": str(pwd)}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        url = self.api_base + LOGIN_PATH
        t0 = time.time()
        try:
            obj = self._once("POST", url, body, None)
        except urllib.error.HTTPError as e:
            raise ApiError("登录接口 HTTP %s" % e.code, code=e.code, path=LOGIN_PATH)
        except Exception as e:
            raise NetworkError("登录接口不通：%s" % short_reason(e))
        cost = int((time.time() - t0) * 1000)
        code = obj.get("code")
        self.log.log("INFO" if code == 0 else "WARN", "账号密码登录",
                     path=LOGIN_PATH, code=code, elapsed_ms=cost,
                     params={"username": mask_user(username)},
                     note=(obj.get("msg") or "")[:60] if code != 0 else None)
        if code != 0:
            raise ApiError(obj.get("msg") or ("code=%s" % code),
                           code=code, path=LOGIN_PATH)
        data = obj.get("data") or {}
        cookie = cookie_from_login(data)
        if target_id:
            # 刷新已有账号：只换 cookie，不新建记录
            self.store.set_cookie(target_id, cookie)
            self.store.remember_login(target_id, username, pwd)
            acc_id = target_id
        else:
            acc_id = self.store.add(alias, cookie, use=use,
                                    username=username, pwd=pwd)
        # 顺手补齐学校上下文（school_id/partnercode），后续接口才能带 Pid 头
        try:
            self.resolve_school(acc_id)
        except Exception as e:
            self.log.warn("补齐学校上下文失败", account=acc_id,
                          note=short_reason(e))
        return acc_id, data

    def relogin(self, account_ref=None):
        """用存下来的账号密码换一张新 cookie；没有密码或登录失败返回 False。"""
        try:
            rec, _, _ = self.store.get(account_ref)
        except WJError:
            return False
        uname, pwd = self.store.credentials(rec["id"])
        if not uname or not pwd:
            return False
        try:
            new_id, _ = self.login(uname, pwd, alias=rec.get("alias"), use=False,
                                   target_id=rec["id"])
        except WJError as e:
            self.log.error("自动重登失败", account=rec["id"], note=short_reason(e))
            return False
        return new_id == rec["id"]

    def _call_impl(self, path, payload=None, account_ref=None, note=""):
        """
        path       : '/school/resource/videoIndex' 这种相对路径，可带 query
        payload    : dict → POST JSON；None → GET
        account_ref: None 表示当前账号，也可传 id/别名/序号
        返回 data 字段；失败抛 AuthExpired / ApiError / NetworkError
        """
        gap = self.net_cooldown - (time.time() - self._net_fail_at)
        if gap > 0:
            raise NetworkError(
                "刚才连接被平台重置过（请求太频繁），请等 %d 秒再试" % int(gap + 0.5))
        rec, _, token = self.store.get(account_ref, with_secret=True)
        acc_id, alias = rec["id"], rec.get("alias") or ""
        # Pid 头（学校 id）：白名单接口不加，其余接口从账号档案里取；
        # 档案里还没有（例如 Cookie 导入的账号）就先拉一次 /school/user/info 补齐。
        base_path = path.split("?")[0]
        pid = None
        if base_path not in _NO_PID_PATHS:
            pid = (rec.get("login") or {}).get("school_id") or ""
            checked = False
            if not pid:
                try:
                    info = self.resolve_school(acc_id) or {}
                    pid = info.get("school_id") or ""
                    checked = bool(info.get("checked"))
                except Exception:
                    pid = ""
            if not pid and checked:
                # user/info 明确返回 partner 为空 = 没绑定学校，平台直接 422。
                # 与其让它发 N 次注定失败的请求，不如一次说清楚。
                raise ApiError(
                    "账号「%s」没有绑定学校（接口返回的 partner 为空，Pid 拿不到）。"
                    "文旌的课程/进度接口都要求学校 id，请先在网页里绑定学校或加入班级，"
                    "再回来点「校验」。" % (alias or acc_id), code=422, path=path)
        method = "POST" if payload is not None else "GET"
        body = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
                if payload is not None else None)
        url = self.api_base + path
        safe_params = mask_params(payload) if isinstance(payload, dict) else None

        last_err = None
        for attempt in range(1, self.retries + 1):
            t0 = time.time()
            try:
                obj = self._once(method, url, body, token, pid=pid)
                cost = int((time.time() - t0) * 1000)
                code = obj.get("code")
                level = "INFO" if code == 0 else "WARN"
                self.log.log(level, "接口调用", account=acc_id,
                             method=method, path=path, params=safe_params,
                             code=code, elapsed_ms=cost, attempt=attempt,
                             note=note or None)
                if code == 0:
                    return obj.get("data")
                if code == 401:
                    self.store.mark_status(acc_id, "invalid", 401)
                    self.log.error("登录失效", account=acc_id, alias=alias,
                                   path=path,
                                   note="code=401，请重新获取 Cookie 后 account add")
                    raise AuthExpired(
                        "账号「%s」登录态已失效（code=401）。%s"
                        % (alias or acc_id, "请重新复制 Cookie 再执行 account add。"))
                if code in self.RETRY_CODES and attempt < self.retries:
                    last_err = "code=%s" % code
                    time.sleep(self.sleep_base * attempt)
                    self.log.warn("重试", account=acc_id, path=path,
                                  attempt=attempt, code=code)
                    continue
                raise ApiError("接口返回 code=%s msg=%s"
                               % (code, obj.get("msg") or obj.get("message") or ""),
                               code=code, path=path)

            except AuthExpired:
                raise
            except ApiError:
                raise
            except urllib.error.HTTPError as e:
                cost = int((time.time() - t0) * 1000)
                self.log.warn("接口调用", account=acc_id, method=method, path=path,
                              params=safe_params, code="HTTP%s" % e.code,
                              elapsed_ms=cost, attempt=attempt)
                if 500 <= e.code < 600 and attempt < self.retries:
                    last_err = "HTTP %s" % e.code
                    time.sleep(self.sleep_base * attempt)
                    self.log.warn("重试", account=acc_id, path=path,
                                  attempt=attempt, code="HTTP%s" % e.code)
                    continue
                raise ApiError("HTTP %s" % e.code, code=e.code, path=path)

            except Exception as e:      # 超时 / DNS / 连接重置
                cost = int((time.time() - t0) * 1000)
                last_err = repr(e)
                self.log.warn("接口调用", account=acc_id, method=method, path=path,
                              params=safe_params, code="NETERR",
                              elapsed_ms=cost, attempt=attempt, note=last_err[:120])
                if attempt < max(self.retries, self.NET_RETRIES):
                    # 真站 TLS 偶发 reset（SSL: UNEXPECTED_EOF）：轻退避，别猛敲
                    time.sleep(min(4.0, self.sleep_base * (1.6 ** (attempt - 1))))
                    self.log.warn("重试", account=acc_id, path=path,
                                  attempt=attempt, note=last_err[:80])
                    continue
                self._net_fail_at = time.time()
                raise NetworkError(
                    "接口 %s 网络失败（重试 %d 次仍不通）：%s"
                    % (path, self.retries, last_err))

        raise NetworkError("接口 %s 重试耗尽：%s" % (path, last_err))

    # ---- 业务封装 ----
    def user_info(self, account_ref=None):
        """当前登录人的档案（/school/user/info，白名单接口，返回 data.partnerUser）。

        注意：前端是 ``method:"post"``（body 为空对象），用 GET 会被后端判成
        参数缺失并返回非 0 code —— 真实账号校验失败就是踩在这里。
        """
        return self.call(USER_INFO_PATH, {}, account_ref, note="读取用户档案")

    def resolve_school(self, account_ref=None):
        """
        登录后补齐学校上下文：从 /school/user/info 取出
        school_id（= partnerUser.partner.id，作为 Pid 头）和 partnercode，
        写回账号的 login 元数据。返回 {"school_id","partnercode"} 或 {}。
        """
        try:
            data = self.user_info(account_ref) or {}
        except WJError:
            return {}
        pu = data.get("partnerUser") or {}
        student = (pu.get("student") or {})
        teacher = (pu.get("teacher") or {})
        partner = pu.get("partner") or {}
        school_id = partner.get("id") or data.get("user", {}).get("partner_id") or ""
        partnercode = (student.get("partnercode") or teacher.get("partnercode") or "")
        if account_ref is None:
            account_ref = self.store.current_id()
        if account_ref and (school_id or partnercode):
            try:
                rec, _, _ = self.store.get(account_ref)
                self.store.set_login_meta(rec["id"], school_id=school_id,
                                          partnercode=partnercode)
            except WJError:
                pass
        return {"school_id": str(school_id), "partnercode": str(partnercode),
                "checked": True}

    def verify(self, account_ref=None):
        """
        校验账号有效性：调 /school/user/info（白名单、快、不依赖 course_id）。
        401 → invalid；非 401 的接口 code 一律视为失败（不再误报“有效”）。
        返回 {"ok":bool, "code":int, "msg":str}
        """
        rec, _, _ = self.store.get(account_ref)
        try:
            # 必须走 user_info()：它是 POST {}，用 GET 会被后端判成「用户不存在！」
            info = self.user_info(rec["id"]) or {}
            self.store.mark_status(rec["id"], "ok", 0)
            pu = info.get("partnerUser") or {}
            bound = ((pu.get("partner") or {}).get("id")
                     or (info.get("user") or {}).get("partner_id"))
            if not bound:
                return {"ok": True, "code": 0,
                        "msg": "有效，但该账号没绑定学校（读不到课程、也上报不了进度）"}
            return {"ok": True, "code": 0, "msg": "有效"}
        except AuthExpired as e:
            self.store.mark_status(rec["id"], "invalid", 401)
            msg = "登录态已过期"
            if self.store.credentials(rec["id"])[0]:
                msg += "，自动重登也没成功（密码改过？或该账号需要短信/验证码）"
            else:
                msg += "（这个账号没存密码，只能重新贴 Cookie 或改账号密码登录）"
            return {"ok": False, "code": 401, "msg": msg}
        except ApiError as e:
            # 非 401 的业务错误（参数 / 权限 / 学校 id 之类）**不能**当成"登录失效"：
            # 先强制重登一次刷新 token 再判；仍失败只标"异常"，保留登录态。
            if self.relogin(rec["id"]):
                try:
                    self.call(USER_INFO_PATH, None, account_ref=rec["id"],
                              note="校验账号(重登后)")
                    self.store.mark_status(rec["id"], "ok", 0)
                    return {"ok": True, "code": 0, "msg": "有效"}
                except AuthExpired:
                    self.store.mark_status(rec["id"], "invalid", 401)
                    return {"ok": False, "code": 401,
                            "msg": "重登成功但接口仍拒绝（登录态异常）"}
                except ApiError:
                    pass
                except NetworkError:
                    pass
            code = getattr(e, "code", None)
            raw = (e.args[0] if e.args else "")
            # 真实后端对无效 token 常返回 code=1「用户不存在！」（不是 401）——
            # 这种和 401 等价，属于登录态无效，标失效并说清原因。
            if code == 1 and ("用户不存在" in raw or "登录" in raw or "token" in raw.lower()):
                self.store.mark_status(rec["id"], "invalid", code)
                return {"ok": False, "code": code,
                        "msg": "登录态无效（%s），自动重登也没成功" % raw[:40]}
            self.store.mark_status(rec["id"], "error", code)
            return {"ok": False, "code": code,
                    "msg": "校验未通过（登录态没动）：code=%s msg=%s"
                           % (code, raw[:60])}
        except NetworkError as e:
            return {"ok": False, "code": None, "msg": short_reason(e)}

    def store_course_id(self):
        try:
            with open(os.path.join(self.store.home, "config.json"),
                      "r", encoding="utf-8") as fh:
                return int(json.load(fh).get("course_id", 1))
        except Exception:
            return 1

    def cfg_partnercode(self):
        """config.json 里的机构码（老版本手填用，仅作最后兜底）。"""
        try:
            with open(os.path.join(self.store.home, "config.json"),
                      "r", encoding="utf-8") as fh:
                return str(json.load(fh).get("partnercode") or "").strip()
        except Exception:
            return ""

    def school_ctx(self, account_ref=None):
        """
        当前账号的学校上下文，按可信度取值：
          1) /school/user/info 现取（并回写档案）—— 换账号后靠这一步，避免用上一个账号的机构码
          2) 账号档案里的 login.school_id / login.partnercode
          3) config.json 里的 partnercode（只在 1、2 都拿不到时兜底）
        返回 {"school_id", "partnercode", "source"}，source ∈ api/account/config/""。
        """
        if account_ref is None:
            account_ref = self.store.current_id()
        key = str(account_ref or "")
        hit = self._ctx_cache.get(key)
        if hit and (time.time() - hit[0]) < self.ctx_ttl:
            return dict(hit[1])
        info = {}
        try:
            info = self.resolve_school(account_ref) or {}
        except WJError:
            info = {}
        school_id = str(info.get("school_id") or "")
        partner = str(info.get("partnercode") or "").strip()
        source = "api" if (school_id or partner) else ""

        rec = {}
        if account_ref:
            try:
                rec, _, _ = self.store.get(account_ref)
            except WJError:
                rec = {}
        login = rec.get("login") or {}
        if not school_id:
            school_id = str(login.get("school_id") or "")
        if not partner:
            partner = str(login.get("partnercode") or "").strip()
            if partner:
                source = "account"
        if not partner:
            partner = self.cfg_partnercode()
            if partner:
                source = "config"
        ctx = {"school_id": school_id, "partnercode": partner, "source": source}
        if source in ("api", "account"):
            self._ctx_cache[key] = (time.time(), dict(ctx))
        return ctx

    def course_list(self, partnercode=None, keyword="", status="-1",
                    page=1, limit=200, account_ref=None):
        """全部课程（/school/userCourse/index）。partnercode 自动从账号档案补。"""
        body = {"keyword": keyword or "", "page": page, "status": status,
                "limit": limit}
        if partnercode in (None, ""):
            try:
                rec, _, _ = self.store.get(account_ref)
                partnercode = (rec.get("login") or {}).get("partnercode") or ""
            except WJError:
                partnercode = ""
        if partnercode:
            body["partnercode"] = partnercode
        resp = self.call(LOGIN_COURSE_LIST, body, account_ref)
        return _norm_courses(resp)

    def course_tasks(self, course_id, account_ref=None):
        """一门课的扁平任务表：章节 → 视频。"""
        idx = self.video_index(course_id, account_ref) or {}
        out = []
        for ch in idx.get("list") or []:
            chapter = (ch.get("fullchapter") or ch.get("chapter_title") or "").strip()
            for v in ch.get("video_all") or []:
                out.append({
                    "course_id": course_id,
                    "chapter": chapter,
                    "avid": v.get("avid"),
                    "title": (v.get("title") or "").strip(),
                    "lengths": _int(v.get("lengths")),
                    "studytime": _int(v.get("studytime")),
                })
        return {"course_id": course_id, "can_study": idx.get("can_study"),
                "study_tips": idx.get("study_tips"), "video_schedule": idx.get("video_schedule"),
                "tasks": out}

    def course_info(self, course_id, account_ref=None):
        q = urllib.parse.urlencode({"course_id": course_id})
        return self.call("/school/userCourse/info?" + q, None, account_ref)

    def video_index(self, course_id, account_ref=None):
        return self.call("/school/resource/videoIndex",
                         {"course_id": course_id}, account_ref)

    def video_click(self, course_id, avid, account_ref=None):
        return self.call("/school/resource/videoClick",
                         {"course_id": course_id, "avid": avid}, account_ref)

    def video_record(self, course_id, avid, studytime, account_ref=None, note=None):
        return self.call("/school/resource/videoRecord",
                         {"course_id": course_id, "avid": avid,
                          "studytime": int(studytime)}, account_ref,
                         note=note or "进度上报")

    def play_auth(self, course_id, avid, account_ref=None):
        q = urllib.parse.urlencode({"avid": avid, "course_id": course_id})
        return self.call("/school/resource/getPlayAuth?" + q, None, account_ref)

    def sign_video(self, course_id, avid, is_sign=1, account_ref=None):
        return self.call("/school/resource/signVideo",
                         {"course_id": course_id, "avid": avid,
                          "is_sign": is_sign}, account_ref)


# ==========================================================================
# 6. 装配
# ==========================================================================
def build(home=None, level="INFO", encrypt=None, quiet=False,
          console=True, keep_days=14, api_base=None, origin=None):
    """一次性把 logger + store + client 装好，CLI 与 Web 都走这里。"""
    try:
        import socket
        socket.setdefaulttimeout(15)      # DNS/连接阶段也别无限等
    except Exception:
        pass
    home = home or DEFAULT_HOME
    os.makedirs(home, exist_ok=True)
    logger = Logger(home=home, level=level, console=console, quiet=quiet,
                    keep_days=keep_days)
    store = AccountStore(home=home, encrypt=encrypt, logger=logger)
    client = ApiClient(store, logger, api_base=api_base, origin=origin)
    return logger, store, client
