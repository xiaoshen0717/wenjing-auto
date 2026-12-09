# -*- coding: utf-8 -*-
"""真播模式：在真实浏览器里打开文旌的播放页，让它自己播完。

和前面三种模式的区别：
- 前三种是我们直接调 `videoRecord` 上报进度；
- 这一种是**真播放器在真页面里播**，进度心跳（videoRecord）由页面自己发，
  客户端该有的 timeupdate / seeking / 倍速 / 掉线重连全都真实发生。

实现方式：CDP（Edge/Chrome 的 --remote-debugging-port），不依赖 selenium。
"""

import json
import time

BASE_URL = "https://school.wenjingketang.com"
VIDEO_PATH = "/video"
COOKIE_NAME = "user_token"
COOKIE_DOMAIN = ".wenjingketang.com"

# 页面里找 <video>（Aliplayer 内部就是一个 <video>）并读状态
_JS_TICK = r"""
(function(){
  var v = document.querySelector('video');
  if (!v) { return {found:false}; }
  var d = v.duration;
  if (!isFinite(d)) { d = 0; }
  return {found:true, t:v.currentTime, d:d, ended:v.ended,
          paused:v.paused, rs:v.readyState, rs_err:v.error ? 1 : 0,
          rate:v.playbackRate};
})()
"""

_JS_START = r"""
(function(){
  var v = document.querySelector('video');
  if (!v) { return {ok:false, why:'no-video'}; }
  try { v.muted = false; } catch(e) {}
  try { v.playbackRate = 1; } catch(e) {}
  if (SEEK > 0 && Math.abs(v.currentTime - SEEK) > 3) {
    try { v.currentTime = SEEK; } catch(e) {}
  }
  var p = v.play();
  if (p && p.catch) { p.catch(function(){}); }
  return {ok:true, paused:v.paused, t:v.currentTime};
})()
"""

_JS_RESUME = r"""
(function(){
  var v = document.querySelector('video');
  if (!v) { return {ok:false}; }
  try { v.playbackRate = 1; } catch(e) {}
  var p = v.play();
  if (p && p.catch) { p.catch(function(){}); }
  return {ok:true, paused:v.paused};
})()
"""


class PlayerError(Exception):
    """真播模式失败（浏览器起不来 / 页面没登录 / 拿不到 video）。"""


def video_url(course_id, avid=None):
    """拼播放页地址；avid 会被前端用来选中那一节。"""
    url = "%s%s?course_id=%s" % (BASE_URL, VIDEO_PATH, course_id)
    if avid not in (None, "", 0):
        url += "&avid=%s" % avid
    return url


def parse_tick(raw):
    """把页面返回的 dict 归一化，返回 (found, current, duration, ended, paused)。"""
    if not isinstance(raw, dict):
        return False, 0.0, 0.0, False, True
    if not raw.get("found"):
        return False, 0.0, 0.0, False, True
    cur = float(raw.get("t") or 0.0)
    dur = float(raw.get("d") or 0.0)
    if dur < 0:
        dur = 0.0
    return True, cur, dur, bool(raw.get("ended")), bool(raw.get("paused"))


def percent(cur, dur):
    if not dur:
        return 0
    return max(0, min(100, int(100.0 * cur / dur)))


class Player(object):
    """一个浏览器会话，按节顺序真播。"""

    def __init__(self, port=None, profile=None, headless=False, prefer="edge"):
        self.port = port
        self.profile = profile
        self.headless = headless
        self.prefer = prefer
        self.proc = None
        self.session = None
        self.browser = ""
        self._cookie_set = False

    # ---------- 生命周期 ----------
    def start(self, cookie=None):
        import wj_cdp

        self.proc, _exe, self.browser, self.port = wj_cdp.launch(
            self.port, profile=self.profile, headless=self.headless,
            prefer=self.prefer)
        self.session = wj_cdp.Session(self.port, timeout=25.0).open()
        if cookie:
            self.set_cookie(cookie)
        return self

    def set_cookie(self, cookie):
        """cookie 是 'user_token=think%3A...; PHPSESSID=...' 这种整串。"""
        token = None
        for part in (cookie or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k.strip() == COOKIE_NAME:
                token = v.strip()
                break
        if not token:
            raise PlayerError("cookie 里没有 %s，无法真播" % COOKIE_NAME)
        self.session.set_cookie(COOKIE_NAME, token, domain=COOKIE_DOMAIN)
        self._cookie_set = True

    def close(self):
        try:
            if self.session:
                self.session.close()
        except Exception:                                   # noqa: BLE001
            pass
        self.session = None
        try:
            if self.proc:
                self.proc.terminate()
        except Exception:                                   # noqa: BLE001
            pass
        self.proc = None

    # ---------- 播一节 ----------
    def play_section(self, course_id, avid, studytime=0, stop=None,
                     on_tick=None, wait_video=30.0, idle_limit=120.0,
                     poll=2.0, url=None):
        """播完一节，返回 'done' / 'stopped'。

        on_tick(cur, dur) 每次轮询回调一次，用来更新界面。
        url 只在测试时用（默认按 course_id/avid 拼真站地址）。
        """
        if not self.session:
            raise PlayerError("浏览器会话没起来")

        url = url or video_url(course_id, avid)
        self.session.goto(url, wait=True, timeout=30.0)

        # 等 <video> 出现（页面是 SPA，视频是异步挂上去的）
        deadline = time.time() + wait_video
        while time.time() < deadline:
            r = self.session.eval(_JS_TICK)
            if r["ok"] and isinstance(r["value"], dict) and r["value"].get("found"):
                break
            if stop is not None and stop.is_set():
                return "stopped"
            time.sleep(0.6)
        else:
            raise PlayerError("页面里没找到 <video>（可能是没登录，或这节课没配视频）")

        js = _JS_START.replace("SEEK", str(int(studytime or 0)))
        r = self.session.eval(js)
        if not r["ok"] or not (r["value"] or {}).get("ok"):
            raise PlayerError("play() 没成功：%s" % (r.get("err") or r.get("value")))

        last_cur = -1.0
        last_move = time.time()
        while True:
            if stop is not None and stop.is_set():
                return "stopped"
            time.sleep(poll)
            r = self.session.eval(_JS_TICK)
            found, cur, dur, ended, paused = parse_tick(r.get("value"))
            if not found:
                if time.time() - last_move > idle_limit:
                    raise PlayerError("视频元素消失了")
                continue
            if on_tick:
                try:
                    on_tick(cur, dur)
                except Exception:                           # noqa: BLE001
                    pass
            if ended or (dur and cur >= dur - 0.5):
                # 多等几秒：页面自己的 videoRecord 心跳在结尾还要再发一次，
                # 太早关浏览器会让最后一小段进度没记上。
                if stop is None:
                    time.sleep(3.0)
                else:
                    stop.wait(3.0)
                return "done"
            if cur > last_cur + 0.2:
                last_cur = cur
                last_move = time.time()
            elif time.time() - last_move > idle_limit:
                raise PlayerError("播放卡住了（%d 秒没动）" % int(idle_limit))
            if paused:
                self.session.eval(_JS_RESUME)


def play_many(tasks, cookie, stop=None, on_tick=None, on_task=None,
              port=None, profile=None, headless=False):
    """顺序真播多节；每节开始/结束回调 on_task(task, status)。"""
    player = Player(port=port, profile=profile, headless=headless)
    out = []
    try:
        player.start(cookie)
        for t in tasks:
            if stop is not None and stop.is_set():
                break
            status = "error"
            try:
                status = player.play_section(
                    t["course_id"], t["avid"], t.get("studytime") or 0,
                    stop=stop, on_tick=on_tick)
            except PlayerError:
                raise
            finally:
                if on_task:
                    on_task(t, status)
            out.append((t.get("avid"), status))
        return out
    finally:
        player.close()


if __name__ == "__main__":
    print(json.dumps({
        "url": video_url(1, 1001),
        "url2": video_url(1),
        "pct": percent(30, 120),
        "tick": parse_tick({"found": True, "t": 12.5, "d": 300, "ended": False,
                            "paused": False}),
    }, ensure_ascii=False))
