# -*- coding: utf-8 -*-
"""
wj_webview.py —— 内置浏览器（WebView2）

为什么用它替代 Selenium：
  Selenium 要外部起一个真实 Edge/Chrome，会和你已开的浏览器抢 profile（弹「现有实例正在以
  提升的权限运行」），还要联网下驱动。WebView2 是 Windows 自带的浏览器内核运行时，本模块
  在当前进程里开一个原生窗口，把课程页渲染在里面，**不依赖外部浏览器、不弹 UAC、不用驱动**。

依赖（仅这一功能需要）：
    pip install -i https://pypi.org/simple pywebview
  还需要系统有 WebView2 运行时（Win11 自带；Win10 装了新版 Edge 一般也有）。

用法（独立进程模式，避免和 Tk 主循环抢主线程）：
    python wj_webview.py "user_token=think%3A..." [url]
或由主程序派生：
    WJ_WEBVIEW=1 WJ_WEBVIEW_COOKIE="user_token=..." WJ_WEBVIEW_URL="https://..."  <exe>
"""
import json
import os
import re
import sys
import urllib.parse

SCHOOL_HOME = "https://www.wenjingketang.com/newSchoolv1"
TITLE = "文旌课堂 · 内置浏览器"


class WebviewUnavailable(RuntimeError):
    pass


def extract_user_token(cookie_str):
    """从整条 Cookie 里取 user_token 的原始值（已反百分号编码）。"""
    m = re.search(r"(?:^|[;\s])user_token=([^;]*)", cookie_str or "")
    if not m:
        raise WebviewUnavailable("Cookie 里没有 user_token。")
    return urllib.parse.unquote(m.group(1).strip())


def _inject_js(token_raw):
    """把 user_token 写回 document.cookie，写法与站点自己的前端一致（值是原始 JSON）。"""
    return ("document.cookie = 'user_token=' + %s + "
            "'; path=/; domain=.wenjingketang.com; SameSite=Lax';"
            % json.dumps(token_raw))


def _log(msg):
    """子进程没有控制台，排障靠这个文件。"""
    try:
        path = os.path.join(os.environ.get("TEMP") or ".",
                            "wj_webview_log.txt")
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s\n" % (msg,))
    except Exception:
        pass


def _ensure_pydll():
    """冻结版里 pythonnet 找不到 CPython 的 DLL 会静默崩溃，这里指好路。"""
    if not getattr(sys, "frozen", False):
        return
    if os.environ.get("PYTHONNET_PYDLL"):
        return
    import glob
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.abspath(sys.executable))
    for pat in ("python3*.dll", os.path.join("_internal", "python3*.dll")):
        hits = glob.glob(os.path.join(base, pat))
        if hits:
            os.environ["PYTHONNET_PYDLL"] = hits[0]
            _log("PYTHONNET_PYDLL=%s" % hits[0])
            return
    _log("警告：没找到 python3*.dll（%s）" % base)


def available():
    """本机能否用内置浏览器（pywebview 在 + WebView2 运行时在）。"""
    try:
        import webview  # noqa: F401
    except Exception as e:                                      # noqa: BLE001
        _log("import webview 失败：%r" % (e,))
        return False, "未安装 pywebview（pip install -i https://pypi.org/simple pywebview）"
    import winreg
    key = (r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"
           r"\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}")
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, key) as k:
                ver = winreg.QueryValueEx(k, "pv")[0]
            if ver:
                return True, "WebView2 %s" % ver
        except Exception:
            continue
    return False, "未检测到 WebView2 运行时（装一个「Microsoft Edge WebView2 Runtime」即可）"


def run(cookie_str=None, url=SCHOOL_HOME, on_ready=None):
    """开一个内置浏览器窗口并注入登录态（阻塞到窗口关闭）。"""
    _ensure_pydll()
    _log("run: url=%s" % url)
    ok, why = available()
    if not ok:
        _log("不可用：%s" % why)
        raise WebviewUnavailable(why)

    import webview
    _log("webview 已导入")

    token = extract_user_token(cookie_str) if cookie_str else None
    win = webview.create_window(TITLE, url, width=1180, height=780,
                                min_size=(900, 600), text_select=True)

    def _boot():
        if not token:
            return
        try:
            win.evaluate_js(_inject_js(token))
            win.load_url(url)
        except Exception:
            pass
        if on_ready:
            try:
                on_ready(win)
            except Exception:
                pass

    webview.start(_boot, gui="edgechromium", private_mode=False,
                  storage_path=os.path.join(
                      os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                      "WenjingAuto", "webview"))
    return win


def last_error():
    """读子进程写下的失败原因（主程序兜底提示用）。"""
    try:
        path = os.path.join(os.environ.get("TEMP") or ".", "wj_webview_error.txt")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return f.read().strip()
    except Exception:
        pass
    return ""


def run_from_env():
    """给主程序派生出来的子进程用：从环境变量读参数。"""
    _log("=== 子进程启动 frozen=%s ===" % getattr(sys, "frozen", False))
    cookie = os.environ.get("WJ_WEBVIEW_COOKIE") or ""
    url = os.environ.get("WJ_WEBVIEW_URL") or SCHOOL_HOME
    try:
        run(cookie, url)
        _log("窗口已关闭，正常退出")
        return 0
    except Exception as e:                                      # noqa: BLE001
        _log("失败：%r" % (e,))
        # 子进程没有控制台，把失败原因写到文件，主程序可读
        try:
            path = os.path.join(os.environ.get("TEMP") or ".", "wj_webview_error.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("%r" % (e,))
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    target = sys.argv[2] if len(sys.argv) > 2 else SCHOOL_HOME
    if not arg:
        ok, why = available()
        print("内置浏览器可用：%s（%s）" % ("是" if ok else "否", why))
        print('用法：python wj_webview.py "user_token=think%3A..." [url]')
        sys.exit(0 if ok else 2)
    run(arg, target)
