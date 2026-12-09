# -*- coding: utf-8 -*-
"""
wj_browser.py —— 可选：把登录态注入到本机浏览器。

说明：
  核心登录走的是 /school/login API（见 wj_core.py），登录成功后拿到
  user_token cookie。这个模块做的事是「把这张 cookie 写进真实浏览器」，
  让浏览器打开 https://www.wenjingketang.com/newSchoolv1 时也处于已登录状态。

  依赖（仅此功能需要，主程序不依赖）：
      pip install -i https://pypi.org/simple selenium
  Selenium 4.x 会自动通过 Selenium Manager 下载匹配本机 Edge/Chrome 的驱动，
  首次使用需要联网。
"""
import os
import re
import tempfile
import time
import urllib.parse

SCHOOL_HOME = "https://www.wenjingketang.com/newSchoolv1"
# 站点实际把 SPA 跑在 school 子域，cookie 需要能跨这两个子域
COOKIE_DOMAIN = ".wenjingketang.com"


class BrowserLoginError(RuntimeError):
    pass


def _extract_user_token(cookie_str):
    """从完整 Cookie 串里取出 user_token=... 的原始值。"""
    m = re.search(r"(?:^|[;\s])user_token=([^;]*)", cookie_str or "")
    if not m:
        raise BrowserLoginError("Cookie 里没有 user_token，无法注入浏览器。")
    return urllib.parse.unquote(m.group(1).strip())


def browser_login(cookie_str, url=SCHOOL_HOME, browser=None,
                  keep_open=True, timeout=30):
    """
    打开浏览器 → 注入 user_token → 刷新为已登录态。
    返回 driver（keep_open=True 时保持打开，由调用方决定是否 quit）。
    """
    try:
        from selenium import webdriver
    except ImportError:
        raise BrowserLoginError(
            "本机未安装 selenium。可选：pip install -i https://pypi.org/simple selenium\n"
            "（不影响账号管理/刷课功能，仅影响“浏览器也自动登录”这一步。）")

    token_value = _extract_user_token(cookie_str)

    driver = None
    last = None
    candidates = []
    if browser == "chrome":
        candidates = ["chrome"]
    elif browser == "edge":
        candidates = ["edge"]
    else:
        candidates = ["edge", "chrome"]

    def _mk_driver(name):
        # 关键：用独立的临时 user-data-dir，避免和用户已打开（可能提权的）浏览器
        # 抢同一个 profile —— 否则 Edge 会弹「现有实例正在以提升的权限运行…」。
        prof = os.path.join(tempfile.gettempdir(), "wj_browser_%s" % name)
        try:
            os.makedirs(prof, exist_ok=True)
        except Exception:                                       # noqa: BLE001
            prof = ""
        if name == "chrome":
            opts = webdriver.ChromeOptions()
        else:
            opts = webdriver.EdgeOptions()
        if prof:
            opts.add_argument("--user-data-dir=%s" % prof)
        opts.add_argument("--no-first-run")
        opts.add_argument("--no-default-browser-check")
        opts.add_argument("--disable-sync")
        return (webdriver.Chrome(options=opts) if name == "chrome"
                else webdriver.Edge(options=opts))

    for name in candidates:
        try:
            driver = _mk_driver(name)
            break
        except Exception as e:                                   # noqa: BLE001
            last = e
            driver = None
    if driver is None:
        raise BrowserLoginError(
            "没找到可用的浏览器驱动（Edge/Chrome）。首次运行需联网让 Selenium 下载驱动。\n"
            "若弹窗提示「现有实例正在以提升的权限运行」，请用普通权限（非管理员）"
            "启动本程序，或先关闭已打开的同名浏览器。\n%s" % (last,))

    try:
        driver.set_page_load_timeout(timeout)
        # 先访问一次，让浏览器建立目标域名会话
        driver.get(url)
        time.sleep(1.0)
        driver.add_cookie({
            "name": "user_token",
            "value": token_value,
            "domain": COOKIE_DOMAIN,
            "path": "/",
        })
        # 再访问一次，让站点读到 cookie 并进入登录态
        driver.get(url)
    except Exception:
        if driver:
            try:
                driver.quit()
            except Exception:                                   # noqa: BLE001
                pass
        raise BrowserLoginError("浏览器注入登录态失败。")

    if not keep_open:
        driver.quit()
        return None
    return driver


def available():
    """selenium 在不在、能不能用浏览器：返回 (bool, 说明)。"""
    try:
        import selenium                                        # noqa: F401
    except Exception:                                          # noqa: BLE001
        return False, "未安装 selenium（可选：pip install -i https://pypi.org/simple selenium）"
    return True, "selenium %s" % getattr(selenium, "__version__", "已安装")


def open_home():
    """不依赖 Selenium 的兜底：用系统默认浏览器打开课程页。"""
    import webbrowser
    import os
    ok = webbrowser.open(SCHOOL_HOME)
    if not ok:
        try:
            os.startfile(SCHOOL_HOME)
        except Exception:                                       # noqa: BLE001
            return False
    return True


if __name__ == "__main__":
    import sys
    # 测试入口：python wj_browser.py "user_token=think%3A%7B...%7D"
    if len(sys.argv) < 2:
        print("用法：python wj_browser.py \"user_token=think%3A...\"")
        sys.exit(2)
    driver = browser_login(sys.argv[1])
    print("已打开浏览器并注入登录态，保持打开。")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        try:
            driver.quit()
        except Exception:                                       # noqa: BLE001
            pass
