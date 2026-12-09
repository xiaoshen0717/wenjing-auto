// ==UserScript==
// @name         文旌课堂 自动连播 + 进度补齐
// @namespace    https://school.wenjingketang.com/
// @version      1.0.0
// @description  文旌课堂视频页：播完自动下一节、自动播放/静音/倍速，并提供「一键补齐本课程进度」按钮（走站点自身的 videoRecord 接口）。
// @author       -
// @match        https://school.wenjingketang.com/*
// @run-at       document-idle
// @grant        none
// @noframes
// ==/UserScript==

(function () {
  'use strict';

  /* ============================ 配置 ============================ */
  var CFG = {
    autoNext: true,        // 播完自动跳下一节
    autoPlay: true,        // 跳过去后自动播放（浏览器可能拦截，会提示）
    mute: true,            // 自动静音
    speed: 0,              // 期望倍速，0 = 不改；常见 1.25 / 1.5 / 2（站点对未看过的视频会锁 1x）
    countdown: 3,          // 播完后倒计时秒数
    fastStep: 30,          // 补齐时每次前进秒数（配合 200ms 间隔）
    fastInterval: 200      // 补齐请求间隔（毫秒）
  };

  var API = 'https://php.wenjingketang.com';
  var log = function () {
    var a = ['%c[文旌助手]', 'color:#3b82f6;font-weight:bold'];
    console.log.apply(console, a.concat([].slice.call(arguments)));
  };

  /* ======================= 1. 找到 Vue 实例 ======================= */
  // 站点是 Vue2 SPA，播放页组件上挂着 videoList（章节→课时）与 videoHandle（切课）。
  function findVm(root, depth) {
    depth = depth || 0;
    if (!root || depth > 12) return null;
    if (Array.isArray(root.videoList) && typeof root.videoHandle === 'function') return root;
    var kids = root.$children || [];
    for (var i = 0; i < kids.length; i++) {
      var hit = findVm(kids[i], depth + 1);
      if (hit) return hit;
    }
    return null;
  }

  function getVm() {
    var app = document.querySelector('#app');
    if (app && app.__vue__) {
      var vm = findVm(app.__vue__);
      if (vm) return vm;
    }
    // 兜底：从播放器容器往上层找
    var body = document.querySelector('.cloud_video_body, .video_body, [id^="J_prismPlayer"]');
    var el = body;
    while (el) {
      if (el.__vue__) {
        var v = findVm(el.__vue__);
        if (v) return v;
      }
      el = el.parentElement;
    }
    return null;
  }

  function waitVm(cb, tries) {
    tries = tries == null ? 40 : tries;
    var vm = getVm();
    if (vm) return cb(vm);
    if (tries <= 0) return log('没有找到课程组件，可能不在视频页。');
    setTimeout(function () { waitVm(cb, tries - 1); }, 500);
  }

  /* ======================= 2. 目录工具 ======================= */
  // videoList: [{ fullchapter, video_all: [{avid, title, lengths, studytime, isfirst, is_sign}] }]
  function flat(vm) {
    var out = [];
    (vm.videoList || []).forEach(function (ch) {
      (ch.video_all || []).forEach(function (v) {
        out.push({
          avid: v.avid,
          title: v.title || '',
          chapter: ch.fullchapter || ch.chapter_title || '',
          lengths: +v.lengths || 0,
          studytime: +v.studytime || 0,
          isfirst: v.isfirst,
          ref: v
        });
      });
    });
    return out;
  }

  function currentAvid(vm) {
    return vm.videoPlaying && vm.videoPlaying.avid;
  }

  function nextOf(vm) {
    var list = flat(vm);
    var cur = currentAvid(vm);
    for (var i = 0; i < list.length; i++) {
      if (String(list[i].avid) === String(cur)) return list[i + 1] || null;
    }
    // 当前不在目录里（比如刚进页面），交给站点自己挑第一个
    return list[0] || null;
  }

  function gotoVideo(vm, item) {
    if (!item) return false;
    try {
      vm.videoHandle(item.ref || item);
      return true;
    } catch (e) {
      log('videoHandle 调用失败，改用点击目录', e);
      var el = document.querySelector('.last_unfinished p, .video-item p[title="' + item.title + '"]');
      if (el) { el.scrollIntoView({ block: 'center' }); el.click(); return true; }
    }
    return false;
  }

  /* ======================= 3. 播放器控制 ======================= */
  var guard = { endedAt: 0, jumping: false, tip: null };

  function hookPlayer() {
    var vm = getVm();
    if (!vm || !vm.player) return false;
    var p = vm.player;
    if (p.__wjHooked) return true;
    p.__wjHooked = true;

    if (CFG.mute && typeof p.mute === 'function') { try { p.mute(); } catch (e) {} }
    if (CFG.speed && typeof p.setSpeed === 'function') {
      try { p.setSpeed(CFG.speed); } catch (e) {}
    }

    p.on('ended', function () {
      if (!CFG.autoNext) return;
      var now = Date.now();
      if (now - guard.endedAt < 3000) return;   // 去重：ended 可能重复触发
      guard.endedAt = now;
      onEnded(vm);
    });
    log('播放器已接管');
    return true;
  }

  function onEnded(vm) {
    var nxt = nextOf(vm);
    if (!nxt) { toast('已经是本节最后一集了'); return; }
    var left = CFG.countdown;
    showTip('将在 <b>' + left + '</b> 秒后播放：' + esc(nxt.title),
      [{ text: '立即播放', fn: function () { doJump(vm, nxt); } },
       { text: '取消', fn: hideTip }]);
    var timer = setInterval(function () {
      left--;
      if (left <= 0) { clearInterval(timer); doJump(vm, nxt); }
      else showTip('将在 <b>' + left + '</b> 秒后播放：' + esc(nxt.title),
        [{ text: '立即播放', fn: function () { clearInterval(timer); doJump(vm, nxt); } },
         { text: '取消', fn: function () { clearInterval(timer); hideTip(); } }]);
    }, 1000);
  }

  function doJump(vm, nxt) {
    hideTip();
    if (guard.jumping) return;
    guard.jumping = true;
    setTimeout(function () { guard.jumping = false; }, 4000);
    log('跳到下一节：', nxt.title);
    if (gotoVideo(vm, nxt)) {
      setTimeout(function () {
        hookPlayer();
        if (CFG.autoPlay) {
          var v = document.querySelector('video');
          if (v && v.paused) {
            var pr = v.play();
            if (pr && pr.catch) pr.catch(function () { toast('浏览器拦截了自动播放，点一下播放键'); });
          }
        }
      }, 1200);
    }
  }

  // 视频标签兜底（有的场景 inject 的 player 事件没接上）
  document.addEventListener('ended', function (e) {
    if (e.target && e.target.tagName === 'VIDEO' && CFG.autoNext) {
      var now = Date.now();
      if (now - guard.endedAt < 3000) return;
      guard.endedAt = now;
      var vm = getVm();
      if (vm) onEnded(vm);
    }
  }, true);

  /* ======================= 4. 一键补齐进度 ======================= */
  function getToken() {
    var m = document.cookie.match(/(?:^|;\s*)user_token=([^;]+)/);
    if (!m) return null;
    var raw = decodeURIComponent(m[1]);
    if (raw.indexOf('think:') >= 0) raw = raw.split('think:')[1];
    try {
      var obj = JSON.parse(raw);
      var t = obj.token || obj;
      return t.access_token || t.token || null;
    } catch (e) { return null; }
  }

  function api(path, payload, token) {
    return fetch(API + path, {
      method: payload ? 'POST' : 'GET',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json;charset=UTF-8',
        'Accept': 'application/json, text/plain, */*',
        'Authorization': 'Bearer ' + token,
        'Guard': 'user',
        'Client-Type': 'pc'
      },
      body: payload ? JSON.stringify(payload) : undefined
    }).then(function (r) { return r.json(); });
  }

  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  function fillProgress(vm, courseId) {
    var token = getToken();
    if (!token) { toast('没读到登录态，请确认已登录'); return; }
    var list = flat(vm).filter(function (v) {
      return v.lengths > 0 && v.studytime < v.lengths;
    });
    if (!list.length) { toast('本课程已经全部看完'); return; }

    var i = 0, ok = 0;
    setTipText('补齐中 0/' + list.length);
    (function step() {
      if (i >= list.length) {
        setTipText('补齐完成 ' + ok + '/' + list.length + '，正在刷新进度…');
        setTimeout(function () { hideTip(); vm.videoIndex && vm.videoIndex(); }, 1200);
        return;
      }
      var v = list[i];
      var t = v.studytime;
      var chain = Promise.resolve();
      while (t < v.lengths) {
        (function (tv) {
          chain = chain.then(function () {
            return api('/school/resource/videoRecord',
              { course_id: courseId, avid: v.avid, studytime: tv }, token)
              .then(function (res) {
                if (res && res.code !== 0) throw new Error(res.msg || 'code ' + res.code);
              });
          }).then(function () { return sleep(CFG.fastInterval); });
        })(t = Math.min(t + CFG.fastStep, v.lengths));
      }
      chain.then(function () {
        ok++; i++;
        setTipText('补齐中 ' + i + '/' + list.length + ' · ' + v.title.slice(0, 16));
        setTimeout(step, 300);
      }).catch(function (e) {
        setTipText('出错：' + e.message);
        setTimeout(function () { hideTip(); }, 4000);
      });
    })();
  }

  /* ======================= 5. 小 UI ======================= */
  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  var box = null, tipEl = null, btnEl = null;

  function ensureBox() {
    if (box) return box;
    box = document.createElement('div');
    box.id = 'wj-helper';
    box.innerHTML = [
      '<style>',
      '#wj-helper{position:fixed;right:18px;bottom:70px;z-index:2147483000;',
      'font:13px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#111}',
      '#wj-helper .wj-btn{display:block;width:100%;margin:6px 0 0;padding:8px 12px;',
      'border:0;border-radius:8px;background:#2563eb;color:#fff;cursor:pointer;font-size:13px}',
      '#wj-helper .wj-btn:hover{background:#1d4ed8}',
      '#wj-helper .wj-btn.ghost{background:#e5e7eb;color:#111}',
      '#wj-helper .wj-card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;',
      'padding:12px;box-shadow:0 8px 28px rgba(0,0,0,.14);width:216px}',
      '#wj-helper .wj-hd{display:flex;justify-content:space-between;align-items:center;',
      'font-weight:600;margin-bottom:6px}',
      '#wj-helper .wj-hd span:last-child{cursor:pointer;color:#9ca3af;font-weight:400}',
      '#wj-helper .wj-sub{color:#6b7280;font-size:12px;margin-top:2px}',
      '#wj-tip{position:fixed;right:18px;bottom:18px;z-index:2147483001;background:#111827;',
      'color:#fff;padding:10px 14px;border-radius:10px;font:13px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;',
      'box-shadow:0 8px 28px rgba(0,0,0,.28);display:none;max-width:360px}',
      '#wj-tip b{color:#60a5fa}',
      '#wj-tip .wj-act{display:inline-block;margin-left:10px;padding:3px 10px;border-radius:6px;',
      'background:#2563eb;cursor:pointer}',
      '#wj-tip .wj-act.ghost{background:#374151}',
      '</style>',
      '<div class="wj-card">',
      '  <div class="wj-hd"><span>文旌助手</span><span id="wj-min">—</span></div>',
      '  <div class="wj-sub" id="wj-stat">读取中…</div>',
      '  <button class="wj-btn" id="wj-fill">一键补齐本课程</button>',
      '  <button class="wj-btn ghost" id="wj-next">下一节 (Alt+Shift+N)</button>',
      '</div>'
    ].join('');
    document.body.appendChild(box);

    tipEl = document.createElement('div');
    tipEl.id = 'wj-tip';
    document.body.appendChild(tipEl);

    box.querySelector('#wj-min').onclick = function () {
      var card = box.querySelector('.wj-card');
      card.style.display = card.style.display === 'none' ? '' : 'none';
    };

    box.querySelector('#wj-fill').onclick = function () {
      var vm = getVm();
      if (!vm) return toast('还没进到视频页');
      var cid = (vm.$route && vm.$route.query && vm.$route.query.course_id) || 1;
      if (!confirm('将对 course_id=' + cid + ' 的所有未完成视频上报学习进度，确定？')) return;
      fillProgress(vm, cid);
    };

    box.querySelector('#wj-next').onclick = function () {
      var vm = getVm();
      if (!vm) return toast('还没进到视频页');
      doJump(vm, nextOf(vm));
    };

    document.addEventListener('keydown', function (e) {
      if (e.altKey && e.shiftKey && (e.key === 'N' || e.key === 'n')) {
        e.preventDefault();
        var vm = getVm();
        if (vm) doJump(vm, nextOf(vm));
      }
    });
    return box;
  }

  function refreshStat() {
    var vm = getVm();
    if (!vm) { setStat('未识别到课程，可能在首页'); return; }
    var list = flat(vm);
    var done = list.filter(function (v) { return v.lengths && v.studytime >= v.lengths; }).length;
    var cur = currentAvid(vm);
    var c = list.filter(function (v) { return String(v.avid) === String(cur); })[0];
    setStat('共 ' + list.length + ' 集，已完成 ' + done +
      (c ? '｜当前 ' + c.title.slice(0, 14) : '') +
      (c && c.lengths ? ' ' + Math.floor(c.studytime) + '/' + c.lengths + 's' : ''));
  }
  function setStat(t) { var e = box && box.querySelector('#wj-stat'); if (e) e.textContent = t; }

  function showTip(html, actions) {
    ensureBox();
    tipEl.innerHTML = html + (actions || []).map(function (a, i) {
      return '<span class="wj-act' + (i ? ' ghost' : '') + '" data-i="' + i + '">' + a.text + '</span>';
    }).join('');
    tipEl.style.display = 'block';
    tipEl.querySelectorAll('.wj-act').forEach(function (el) {
      el.onclick = function () { actions[+el.dataset.i].fn(); };
    });
  }
  function setTipText(t) { showTip(esc(t), []); }
  function hideTip() { if (tipEl) tipEl.style.display = 'none'; }
  function toast(t) { log(t); showTip(esc(t), [{ text: '知道了', fn: hideTip }]); setTimeout(hideTip, 4000); }

  /* ======================= 6. 主循环 ======================= */
  function boot() {
    if (!/\/video(\?|$)/.test(location.pathname + location.search) &&
        !/\/learningDetail/.test(location.pathname)) {
      // 不在视频页也留个按钮，方便从目录页进来
    }
    ensureBox();
    setInterval(function () {
      hookPlayer();
      refreshStat();
    }, 2000);
    setInterval(function () {
      // 保险：跨章节切课时，player 会被 dispose 重建，需要重新接管
      var vm = getVm();
      if (vm && vm.player && !vm.player.__wjHooked) hookPlayer();
    }, 1500);
    log('已加载');
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
