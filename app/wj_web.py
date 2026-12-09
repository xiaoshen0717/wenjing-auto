#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wj_web.py —— 本地 Web 面板（零第三方依赖）
==========================================
只用标准库 http.server。启动：
    python wj_app.py web --port 8899
然后浏览器打开 http://127.0.0.1:8899

面板能做的事：
    - 添加账号（粘贴整条 Cookie，保存即校验）
    - 列出/切换/删除/校验账号
    - 实时看日志（按级别过滤，2 秒轮询）
    - 一键体检（doctor）

安全边界：默认只绑 127.0.0.1；token 与 cookie 在接口里一律打码，
原文不经 HTTP 返回给浏览器。
"""

import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wj_core as core
from wj_core import ApiError, AuthExpired, CookieFormatError, NetworkError, WJError

STATE = {}


# ==========================================================================
# 页面
# ==========================================================================
PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>文旌课堂 · 账号与日志</title>
<style>
  :root{--bg:#0f1216;--card:#171c23;--line:#232b35;--ink:#e6edf3;--dim:#8b98a5;
        --acc:#3b82f6;--ok:#22c55e;--warn:#f59e0b;--err:#ef4444}
  *{box-sizing:border-box}
  body{margin:0;font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
       background:var(--bg);color:var(--ink)}
  header{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;
         align-items:center;gap:14px}
  header h1{font-size:16px;margin:0;font-weight:600;letter-spacing:.5px}
  header .sub{color:var(--dim);font-size:12px}
  main{padding:20px 24px;display:grid;grid-template-columns:minmax(380px,1fr) 1.4fr;
       gap:18px;align-items:start}
  @media(max-width:1000px){main{grid-template-columns:1fr}}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;
        padding:16px}
  .card h2{font-size:13px;margin:0 0 12px;color:var(--dim);font-weight:600;
           text-transform:uppercase;letter-spacing:1px}
  label{display:block;font-size:12px;color:var(--dim);margin:10px 0 4px}
  input,textarea,select{width:100%;background:#0c1014;border:1px solid var(--line);
    color:var(--ink);border-radius:7px;padding:8px 10px;font:inherit;outline:none}
  input:focus,textarea:focus,select:focus{border-color:var(--acc)}
  textarea{min-height:84px;resize:vertical;font-family:ui-monospace,Consolas,monospace;
           font-size:12px}
  button{background:var(--acc);color:#fff;border:0;border-radius:7px;padding:8px 14px;
    font:inherit;cursor:pointer;font-weight:500}
  button:hover{filter:brightness(1.12)}
  button.ghost{background:#222933;color:var(--ink)}
  button.danger{background:#3a1d21;color:#ff9a9a;border:1px solid #5b2a30}
  button.mini{padding:3px 9px;font-size:12px;border-radius:6px}
  .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
  .acc{border:1px solid var(--line);border-radius:9px;padding:11px 13px;margin-bottom:9px;
       background:#12171d;transition:.15s}
  .acc.cur{border-color:var(--acc);box-shadow:0 0 0 1px rgba(59,130,246,.35) inset}
  .acc .top{display:flex;justify-content:space-between;align-items:center;gap:8px}
  .acc .name{font-weight:600}
  .acc .meta{color:var(--dim);font-size:11.5px;font-family:ui-monospace,Consolas,monospace;
             margin-top:4px;word-break:break-all}
  .tag{font-size:11px;padding:1px 7px;border-radius:20px;border:1px solid}
  .tag.ok{color:var(--ok);border-color:#1c4a2c;background:#0f2016}
  .tag.invalid{color:var(--err);border-color:#4d2226;background:#1e1214}
  .tag.unknown{color:var(--dim);border-color:var(--line)}
  .tag.error{color:#e0a800;border-color:#5a4813;background:#241f10}
  #log{max-height:64vh;overflow:auto;font-family:ui-monospace,Consolas,monospace;
       font-size:11.5px;line-height:1.7}
  #log .ln{display:grid;grid-template-columns:62px 44px 1fr;gap:8px;
           border-bottom:1px solid #1b2128;padding:3px 0}
  #log .t{color:var(--dim)}
  .lv-DEBUG{color:#6b7784}.lv-INFO{color:#63b3ed}.lv-WARN{color:var(--warn)}
  .lv-ERROR{color:var(--err)}
  .ev{color:var(--ink)}
  .kv{color:var(--dim)}
  #msg{margin-top:10px;font-size:12.5px;min-height:18px}
  .toast{position:fixed;right:20px;bottom:20px;background:#1c2530;border:1px solid var(--line);
    border-left:3px solid var(--acc);padding:10px 16px;border-radius:8px;font-size:13px;
    opacity:0;transform:translateY(8px);transition:.2s;max-width:380px}
  .toast.on{opacity:1;transform:none}
  .toast.ok{border-left-color:var(--ok)}
  .toast.err{border-left-color:var(--err)}
  .hint{color:var(--dim);font-size:11.5px;margin-top:6px}
</style>
</head>
<body>
<header>
  <h1>文旌课堂 · 账号与日志</h1>
  <span class="sub" id="hdr">本地面板 · 只绑 127.0.0.1</span>
</header>
<main>
  <div>
    <div class="card">
      <h2>添加账号</h2>
      <label>别名（便于区分，可留空）</label>
      <input id="alias" placeholder="例如 张三-10000001">
      <label>整条 Cookie</label>
      <textarea id="cookie" placeholder="F12 → Network → 任一 php.wenjingketang.com 请求 → Request Headers → 复制整条 Cookie"></textarea>
      <div class="hint">必须包含 user_token=think:%7B...%7D；保存时会解析 access_token 并调用接口校验，Cookie 原文只存在本机账号文件里。</div>
      <div class="row" style="margin-top:12px">
        <button onclick="addAcc()">保存并校验</button>
        <button class="ghost" onclick="addAcc(true)">只保存</button>
      </div>
      <div id="msg"></div>
    </div>

    <div class="card" style="margin-top:18px">
      <h2>账号（<span id="cnt">0</span>）</h2>
      <div id="accs"></div>
      <div class="row" style="margin-top:6px">
        <button class="ghost" onclick="checkAll()">校验全部</button>
        <button class="ghost" onclick="loadAccs()">刷新</button>
      </div>
    </div>
  </div>

  <div class="card">
    <h2>日志</h2>
    <div class="row" style="margin-bottom:10px">
      <select id="fLevel" onchange="loadLogs()" style="width:auto">
        <option value="">全部级别</option>
        <option>INFO</option><option>WARN</option><option>ERROR</option>
      </select>
      <select id="fAccount" onchange="loadLogs()" style="width:auto"></select>
      <select id="fN" onchange="loadLogs()" style="width:auto">
        <option value="100">最近 100 条</option>
        <option value="300" selected>最近 300 条</option>
        <option value="1000">最近 1000 条</option>
      </select>
      <span class="hint" id="logpath"></span>
    </div>
    <div id="log"></div>
  </div>
</main>
<div class="toast" id="toast"></div>

<script>
const $ = s => document.querySelector(s);

function toast(text, kind){
  const t = $('#toast');
  t.textContent = text;
  t.className = 'toast on ' + (kind || '');
  clearTimeout(t._h);
  t._h = setTimeout(() => t.className = 'toast ' + (kind || ''), 3200);
}

async function api(path, opts){
  const r = await fetch(path, Object.assign({headers:{'Content-Type':'application/json'}}, opts));
  const j = await r.json().catch(() => ({ok:false, error:'响应不是 JSON'}));
  return j;
}

/* ---------- 账号 ---------- */
async function loadAccs(){
  const j = await api('/api/accounts');
  const list = j.accounts || [];
  $('#cnt').textContent = list.length;
  const box = $('#accs');
  if(!list.length){
    box.innerHTML = '<div class="hint">还没有账号。用上面的表单添加第一个。</div>';
  } else {
    box.innerHTML = list.map(a => `
      <div class="acc ${a.current?'cur':''}">
        <div class="top">
          <span class="name">${esc(a.alias||'(未命名)')}
            ${a.current?'<span class="tag ok" style="margin-left:6px">当前</span>':''}</span>
          <span class="tag ${a.status}">${({ok:'有效',invalid:'已失效',unknown:'未校验',error:'异常'})[a.status]||a.status}</span>
        </div>
        <div class="meta">#${a.index} · ${a.id} · 创建 ${a.created_at||'-'}<br>
          cookie ${esc(a.cookie)} · token ${esc(a.token)}${a.last_check?'<br>最近校验 '+a.last_check+' (code='+a.last_code+')':''}</div>
        <div class="row" style="margin-top:8px">
          ${a.current?'':'<button class="mini" onclick="useAcc(\''+a.id+'\')">切换</button>'}
          <button class="mini ghost" onclick="checkAcc(\''+a.id+'\')">校验</button>
          <button class="mini danger" onclick="rmAcc('${a.id}','${esc(a.alias||'')}')">删除</button>
        </div>
      </div>`).join('');
  }
  const sel = $('#fAccount');
  const keep = sel.value;
  sel.innerHTML = '<option value="">全部账号</option>' +
    list.map(a => `<option value="${a.id}">${esc(a.alias||a.id)}</option>`).join('');
  sel.value = keep;
  loadLogs();
}

function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

async function addAcc(skipVerify){
  const alias = $('#alias').value.trim();
  const cookie = $('#cookie').value.trim();
  const m = $('#msg');
  if(!cookie){ m.style.color='var(--warn)'; m.textContent='请粘贴整条 Cookie'; return; }
  m.style.color='var(--dim)'; m.textContent='保存中 …';
  const j = await api('/api/accounts', {method:'POST',
    body: JSON.stringify({alias, cookie, verify: !skipVerify})});
  if(!j.ok){
    m.style.color='var(--err)';
    m.textContent = '保存失败：' + (j.error || '未知错误');
    toast(j.error || '保存失败', 'err');
    return;
  }
  m.style.color='var(--ok)';
  m.textContent = '已保存 ' + j.id + (j.verify ? '，校验：' + j.verify : '');
  $('#cookie').value='';
  $('#alias').value='';
  toast('账号已保存', 'ok');
  loadAccs();
}

async function useAcc(id){
  const j = await api('/api/accounts/use', {method:'POST', body: JSON.stringify({ref:id})});
  toast(j.ok ? '已切换' : ('切换失败：'+j.error), j.ok?'ok':'err');
  loadAccs();
}

async function rmAcc(id, alias){
  if(!confirm('确认删除账号 ' + (alias||id) + ' ？')) return;
  const j = await api('/api/accounts/delete', {method:'POST', body: JSON.stringify({ref:id})});
  toast(j.ok ? '已删除' : ('删除失败：'+j.error), j.ok?'ok':'err');
  loadAccs();
}

async function checkAcc(id){
  toast('校验中 …');
  const j = await api('/api/accounts/check', {method:'POST', body: JSON.stringify({ref:id})});
  toast(j.ok ? ('有效：' + (j.result||'')) : ('失效：' + (j.error||'')), j.ok?'ok':'err');
  loadAccs();
}

async function checkAll(){
  toast('校验全部账号 …');
  const j = await api('/api/accounts/check', {method:'POST', body: JSON.stringify({all:true})});
  toast(j.ok ? ('完成：' + (j.summary||'')) : ('失败：'+j.error), j.ok?'ok':'err');
  loadAccs();
}

/* ---------- 日志 ---------- */
async function loadLogs(){
  const q = new URLSearchParams({
    n: $('#fN').value,
    level: $('#fLevel').value,
    account: $('#fAccount').value
  });
  const j = await api('/api/logs?' + q);
  $('#logpath').textContent = j.dir || '';
  const box = $('#log');
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  if(!(j.logs||[]).length){ box.innerHTML = '<div class="hint">暂无日志</div>'; return; }
  box.innerHTML = j.logs.map(r => {
    const kv = Object.entries(r)
      .filter(([k]) => !['ts','level','event','account'].includes(k))
      .map(([k,v]) => `<span class="kv">${esc(k)}=</span>${esc(typeof v==='object'?JSON.stringify(v):v)}`)
      .join(' ');
    return `<div class="ln"><span class="t">${esc((r.ts||'').slice(11))}</span>
      <span class="lv-${esc(r.level)}">${esc(r.level)}</span>
      <span><span class="ev">${esc(r.event)}</span>
      <span class="kv">@${esc(r.account)}</span> ${kv}</span></div>`;
  }).join('');
  if(atBottom) box.scrollTop = box.scrollHeight;
}

loadAccs();
setInterval(() => { loadLogs(); }, 2500);
</script>
</body>
</html>
"""


# ==========================================================================
# 请求处理
# ==========================================================================
class Handler(BaseHTTPRequestHandler):
    server_version = "WJPanel/1.0"

    # ---- 基础 ----
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, obj)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            return {}

    def log_message(self, fmt, *a):
        # 静音标准库的访问日志，避免污染终端
        pass

    # ---- 路由 ----
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, PAGE, "text/html; charset=utf-8")
            if u.path == "/api/accounts":
                return self._json({"ok": True,
                                   "accounts": STATE["store"].all(),
                                   "current": STATE["store"].current_id()})
            if u.path == "/api/logs":
                n = int((q.get("n") or ["300"])[0])
                lv = (q.get("level") or [""])[0] or None
                acc = (q.get("account") or [""])[0] or None
                logs = STATE["logger"].read_recent(limit=min(n, 2000),
                                                  level=lv, account=acc)
                return self._json({"ok": True, "logs": logs,
                                   "dir": STATE["logger"].log_dir})
            if u.path == "/api/state":
                return self._json({"ok": True, "home": STATE["home"],
                                   "enc": STATE["store"].sealer.mode,
                                   "api_base": STATE["client"].api_base})
            return self._json({"ok": False, "error": "not found"}, 404)
        except WJError as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:
            STATE["logger"].error("面板错误", note=repr(e)[:160])
            return self._json({"ok": False, "error": repr(e)}, 500)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        body = self._body()
        store, client, logger = STATE["store"], STATE["client"], STATE["logger"]
        try:
            if u.path == "/api/accounts":
                cookie = (body.get("cookie") or "").strip()
                alias = (body.get("alias") or "").strip()
                try:
                    acc_id = store.add(alias, cookie, use=True)
                except CookieFormatError as e:
                    logger.error("账号添加被拒绝", reason=core.short_reason(e))
                    return self._json({"ok": False, "error": str(e)}, 400)
                verify_txt = ""
                if body.get("verify"):
                    try:
                        res = client.verify(acc_id)
                        verify_txt = res["msg"] if res["ok"] else ("失效：" + res["msg"])
                    except (NetworkError, ApiError) as e:
                        verify_txt = "校验未完成：" + str(e)
                return self._json({"ok": True, "id": acc_id, "verify": verify_txt})

            if u.path == "/api/accounts/use":
                rid = store.use(body.get("ref"))
                return self._json({"ok": True, "id": rid})

            if u.path == "/api/accounts/delete":
                rid = store.remove(body.get("ref"))
                return self._json({"ok": True, "id": rid,
                                   "left": len(store.all())})

            if u.path == "/api/accounts/check":
                if body.get("all"):
                    rows = store.all()
                    ok_n = 0
                    for r in rows:
                        try:
                            if client.verify(r["id"])["ok"]:
                                ok_n += 1
                        except (NetworkError, ApiError):
                            pass
                    return self._json({"ok": True,
                                       "summary": "%d/%d 有效" % (ok_n, len(rows))})
                res = client.verify(body.get("ref"))
                if res["ok"]:
                    return self._json({"ok": True, "result": res["msg"]})
                return self._json({"ok": False, "error": res["msg"]}, 400)

            if u.path == "/api/doctor":
                return self._json({"ok": True, "home": STATE["home"],
                                   "accounts": len(store.all()),
                                   "enc": store.sealer.mode,
                                   "api_base": client.api_base,
                                   "log_dir": logger.log_dir})

            return self._json({"ok": False, "error": "not found"}, 404)

        except AuthExpired as e:
            return self._json({"ok": False, "error": str(e)}, 401)
        except WJError as e:
            return self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:
            logger.error("面板错误", note=repr(e)[:160])
            return self._json({"ok": False, "error": repr(e)}, 500)


def serve(host="127.0.0.1", port=8899, home=None, level="INFO",
          encrypt=None, api_base=None, origin=None, open_browser=False,
          **kw):
    logger, store, client = core.build(home=home, level=level,
                                       encrypt=encrypt, quiet=False,
                                       api_base=api_base, origin=origin)
    STATE.update({"logger": logger, "store": store, "client": client,
                  "home": logger.home})

    # 端口被占就往后顺延，最多试 6 个，别让"双击启动"直接失败
    httpd = None
    for p in range(port, port + 6):
        try:
            httpd = ThreadingHTTPServer((host, p), Handler)
            port = p
            break
        except OSError:
            continue
    if httpd is None:
        print("!! %d-%d 端口都被占用，面板起不来。" % (port, port + 5))
        return 3

    url = "http://%s:%d" % (host, port)
    print("文旌课堂 面板已启动：%s" % url)
    print("数据目录：%s" % logger.home)
    print("接口 Base：%s" % client.api_base)
    print("按 Ctrl+C 停止。")
    logger.info("面板启动", note=url)
    if open_browser:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
        logger.info("面板停止")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="文旌课堂 本地面板")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8899)
    p.add_argument("--home", default=None)
    p.add_argument("--level", default="INFO")
    p.add_argument("--encrypt", default=None, choices=["plain", "dpapi"])
    p.add_argument("--api-base", default=None)
    p.add_argument("--origin", default=None)
    p.add_argument("--open", dest="open_browser", action="store_true",
                   help="启动后自动打开浏览器")
    a = p.parse_args()
    sys.exit(serve(a.host, a.port, a.home, a.level, a.encrypt,
                   api_base=a.api_base, origin=a.origin,
                   open_browser=a.open_browser))
