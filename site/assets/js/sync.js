/* 造物图谱 Vibe Atlas — 账号同步层（Cloudflare Pages Functions + D1）
 *
 * 与 cloud.js 的关系：cloud.js 是 WorkBuddy 云服务的适配层（需要平台注入公开配置才启用）。
 * 本文件是「不需要平台开关」的通用账号同步：站点部署到 Cloudflare Pages 后自动生效。
 *
 * 数据流：
 *   未登录 → 行为与纯静态一致（localStorage）；登录 → 收藏 / 我玩过 / 评分 / 短评写进 D1，
 *   并通过同源 /api/me 拉回本账号的全部记录，首次登录把本地独有的记录合并上云。
 *
 * 对外暴露 window.VibeAtlasSync：
 *   configured / user / mine / canSync / openPanel() / closePanel() / signOut() / load()
 *   setFavorite(slug,on) / setPlayed(slug,on) / saveRating(slug,rating) / addComment(slug,author,text,rating)
 *   submitWork(payload) / commentsFor(slug)
 */
(function () {
  'use strict';

  var TOKEN_KEY = 'vibe-atlas:token';
  var ACCOUNT_KEY = 'vibe-atlas:account';
  var API = {
    configured: false,
    ready: false,
    user: null,
    mine: null,
    lastError: ''
  };
  var bootPromise = null;
  var localUpSynced = false;

  function cfg() {
    if (typeof window === 'undefined') return false;
    if (window.__VIBE_ATLAS_SYNC__ === false) return false;
    var c = window.__VIBE_ATLAS_SYNC__;
    if (c && typeof c === 'object' && c.endpoint === false) return false;
    // 默认启用：部署到 Cloudflare Pages 后由 /api/health 探测真实可用性
    return true;
  }

  function token() {
    try { return localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; }
  }
  function setToken(t) {
    try { if (t) localStorage.setItem(TOKEN_KEY, t); else localStorage.removeItem(TOKEN_KEY); } catch (e) {}
  }
  function account() {
    try { return localStorage.getItem(ACCOUNT_KEY) || ''; } catch (e) { return ''; }
  }
  function setAccount(a) {
    try { if (a) localStorage.setItem(ACCOUNT_KEY, a); else localStorage.removeItem(ACCOUNT_KEY); } catch (e) {}
  }

  function fire() {
    renderAuthSlot();
    try { document.dispatchEvent(new CustomEvent('atlas:auth', { detail: API })); } catch (e) {}
  }

  function req(method, path, body) {
    var headers = { 'content-type': 'application/json' };
    var t = token();
    if (t) headers['authorization'] = 'Bearer ' + t;
    return fetch(path, {
      method: method,
      headers: headers,
      body: body ? JSON.stringify(body) : undefined,
      credentials: 'same-origin'
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) { var err = new Error(d.error || ('HTTP ' + r.status)); err.data = d; err.status = r.status; throw err; }
        return d;
      });
    });
  }

  /* ---------- 本地记录（与 app.js 共用同一组 localStorage 键） ---------- */
  function readStore(key, fallback) {
    try { var raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; } catch (e) { return fallback; }
  }
  function writeStore(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {}
  }

  /* ---------- 启动与登录态 ---------- */
  function start() {
    if (bootPromise) return bootPromise;
    if (!cfg()) { bootPromise = Promise.resolve(API); return bootPromise; }
    API.configured = true;
    // 先用 /api/health 探测后端（静态托管/本地 file:// 下返回 404/报错则视为未配置）
    bootPromise = fetch('/api/health', { method: 'GET', credentials: 'same-origin' })
      .then(function (r) {
        if (!r.ok) { API.configured = false; return null; }
        return token() ? req('GET', '/api/me').then(function (d) {
          API.user = d.user || null; applyMine(d); return d;
        }).catch(function (e) {
          if (e && e.status === 401) { API.user = null; setToken(''); }
          else API.lastError = String(e && e.message || e);
          return null;
        }) : null;
      })
      .catch(function (e) {
        API.configured = false;
        API.lastError = String(e && e.message || e);
      })
      .then(function () { API.ready = true; fire(); return API; });
    return bootPromise;
  }

  function applyMine(d) {
    var mine = { favorites: [], played: [], ratings: {}, comments: {}, submissions: [] };
    if (d) {
      mine.favorites = Array.isArray(d.favorites) ? d.favorites : [];
      mine.played = Array.isArray(d.played) ? d.played : [];
      mine.ratings = d.ratings && typeof d.ratings === 'object' ? d.ratings : {};
      mine.comments = d.comments && typeof d.comments === 'object' ? d.comments : {};
      mine.submissions = Array.isArray(d.submissions) ? d.submissions : [];
    }
    API.mine = mine;
    if (API.user) {
      writeStore('vibe-atlas:favs', mine.favorites);
      writeStore('vibe-atlas:played', mine.played);
    }
    return mine;
  }

  function load() {
    if (!token()) return Promise.resolve(API.mine);
    return req('GET', '/api/me').then(function (d) {
      API.user = d.user || API.user;
      applyMine(d);
      fire();
      return API.mine;
    }).catch(function (e) {
      if (e && e.status === 401) { setToken(''); API.user = null; }
      return API.mine;
    });
  }

  /* ---------- 登录：账号名 + 验证码（同设备直接展示验证码） ---------- */
  function requestCode(accountName) {
    return req('POST', '/api/auth/code', { account: accountName });
  }
  function verifyCode(accountName, code) {
    return req('POST', '/api/auth/verify', { account: accountName, code: code }).then(function (d) {
      setToken(d.token); setAccount(d.user.account); API.user = d.user; renderAuthSlot();
      return load().then(function () { return syncLocalUp(); }).then(function () { fire(); return d; });
    });
  }
  function signOut() {
    var p = token() ? req('POST', '/api/auth/logout').catch(function () {}) : Promise.resolve();
    return p.then(function () {
      setToken(''); setAccount(''); API.user = null; API.mine = null; localUpSynced = false;
      try { localStorage.removeItem('vibe-atlas:favs'); localStorage.removeItem('vibe-atlas:played'); } catch (e) {}
      fire();
      renderAuthSlot();
    });
  }

  /* ---------- 首次登录：把本地独有的收藏/我玩过/短评合并上云 ---------- */
  function syncLocalUp() {
    if (!API.user || localUpSynced) return Promise.resolve();
    localUpSynced = true;
    var mine = API.mine || applyMine(null);
    var jobs = [];
    var favs = readStore('vibe-atlas:favs', []);
    var played = readStore('vibe-atlas:played', []);
    (Array.isArray(favs) ? favs : []).forEach(function (slug) {
      if (mine.favorites.indexOf(slug) === -1) jobs.push(req('POST', '/api/favorites', { slug: slug, on: true }).catch(function () {}));
    });
    (Array.isArray(played) ? played : []).forEach(function (slug) {
      if (mine.played.indexOf(slug) === -1) jobs.push(req('POST', '/api/played', { slug: slug, on: true }).catch(function () {}));
    });
    // 本地短评：按每个 slug 的 localStorage 记录上云（只补云端没有的）
    try {
      for (var i = 0; i < localStorage.length; i++) {
        var k = localStorage.key(i);
        if (!k || k.indexOf('vibe-atlas:feedback:') !== 0) continue;
        var slug = k.slice('vibe-atlas:feedback:'.length);
        var list = readStore(k, []);
        if (!Array.isArray(list) || !list.length) continue;
        if (mine.favorites.indexOf(slug) === -1) { /* 不自动收藏，仅同步短评 */ }
        list.slice(0, 5).forEach(function (f) {
          var text = String(f && f.text || '').trim();
          if (text.length < 4) return;
          jobs.push(req('POST', '/api/comments', { slug: slug, text: text.slice(0, 300), rating: f.rating || 5 }).catch(function () {}));
        });
      }
    } catch (e) {}
    return Promise.all(jobs).then(function () { return load(); }).then(function () { localUpSynced = true; });
  }

  /* ---------- 云端写入 ---------- */
  function canSync() { return !!(API.configured && API.user && token()); }

  function setFavorite(slug, on) {
    if (!canSync()) return Promise.resolve(false);
    return req('POST', '/api/favorites', { slug: slug, on: !!on }).then(function () { return true; }).catch(function () { return false; });
  }
  function setPlayed(slug, on) {
    if (!canSync()) return Promise.resolve(false);
    return req('POST', '/api/played', { slug: slug, on: !!on }).then(function () { return true; }).catch(function () { return false; });
  }
  function saveRating(slug, rating) {
    if (!canSync()) return Promise.resolve(false);
    return req('POST', '/api/ratings', { slug: slug, rating: rating }).then(function () { return true; }).catch(function () { return false; });
  }
  function addComment(slug, author, text, rating) {
    if (!canSync()) return Promise.resolve(false);
    return req('POST', '/api/comments', { slug: slug, text: text, rating: rating }).then(function () { return true; }).catch(function () { return false; });
  }
  function submitWork(payload) {
    if (!canSync()) return Promise.resolve(false);
    return req('POST', '/api/submissions', { payload: payload }).then(function () { return true; }).catch(function () { return false; });
  }
  function commentsFor(slug) {
    return req('GET', '/api/comments?slug=' + encodeURIComponent(slug)).then(function (d) { return d.comments || []; }).catch(function () { return []; });
  }

  /* ---------- 登录弹层：账号名 → 验证码 → 完成 ---------- */
  var panel = null, panelState = { step: 1, account: '', code: '', busy: false, err: '' };

  function esc(v) {
    return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function paintPanel() {
    if (!panel) return;
    var s = panelState;
    var html = '<div class="modal-backdrop" data-close="1"></div><div class="modal" role="dialog" aria-modal="true" aria-labelledby="sync-title">';
    html += '<button type="button" class="modal-close" data-close="1" aria-label="关闭">×</button>';
    html += '<h2 id="sync-title">账号同步</h2>';
    html += '<p class="modal-sub">用同一个账号名，在任何设备上看到自己的收藏、我玩过和短评。不需要密码。</p>';
    html += '<div class="modal-field"><label for="sync-account">账号名（昵称或邮箱）</label>' +
      '<input id="sync-account" name="account" maxlength="40" autocomplete="username" placeholder="例如 zhangsan 或 you@example.com" value="' + esc(s.account) + '"' + (s.step === 2 ? ' readonly' : '') + '></div>';
    if (s.step === 2) {
      html += '<div class="modal-field"><label for="sync-code">6 位登录码</label>' +
        '<input id="sync-code" name="code" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="000000" value="' + esc(s.code) + '"></div>';
      if (s.devCode) html += '<p class="modal-hint">演示模式：本次登录码 <strong>' + esc(s.devCode) + '</strong>（决定使用请接入邮件服务后不再显示）</p>';
    }
    if (s.err) html += '<p class="modal-err" role="alert">' + esc(s.err) + '</p>';
    html += '<div class="modal-actions">';
    if (s.step === 1) html += '<button class="btn btn-primary" type="button" data-sync="send"' + (s.busy ? ' disabled' : '') + '>' + (s.busy ? '正在生成…' : '获取登录码') + '</button>';
    if (s.step === 2) html += '<button class="btn" type="button" data-sync="back"' + (s.busy ? ' disabled' : '') + '>返回</button>' +
      '<button class="btn btn-primary" type="button" data-sync="verify"' + (s.busy ? ' disabled' : '') + '>' + (s.busy ? '验证中…' : '登录并同步') + '</button>';
    html += '</div></div>';
    panel.innerHTML = html;
    var input = panel.querySelector('input:not([readonly])');
    if (input) input.focus();
  }

  function openPanel() {
    if (panel) { panel.hidden = false; panelState.step = 1; panelState.err = ''; panelState.code = ''; paintPanel(); return; }
    panel = document.createElement('div');
    panel.className = 'modal-root';
    panel.id = 'sync-panel';
    document.body.appendChild(panel);
    paintPanel();
    panel.addEventListener('click', function (e) {
      var close = e.target.closest('[data-close]');
      if (close) { closePanel(); return; }
      var btn = e.target.closest('[data-sync]');
      if (!btn) return;
      var act = btn.getAttribute('data-sync');
      if (act === 'send') {
        var acc = (panel.querySelector('#sync-account').value || '').trim();
        if (!acc) { panelState.err = '请先填写账号名'; paintPanel(); return; }
        panelState.busy = true; panelState.err = ''; paintPanel();
        requestCode(acc).then(function (d) {
          panelState.account = acc; panelState.step = 2; panelState.busy = false;
          panelState.devCode = d.dev_code || '';
          paintPanel();
        }).catch(function (e) {
          panelState.busy = false; panelState.err = (e.data && e.data.hint) || '获取失败，请稍后再试'; paintPanel();
        });
      } else if (act === 'back') {
        panelState.step = 1; panelState.code = ''; panelState.err = ''; panelState.devCode = ''; paintPanel();
      } else if (act === 'verify') {
        var code = (panel.querySelector('#sync-code').value || '').trim();
        if (!/^\d{6}$/.test(code)) { panelState.err = '请输入 6 位数字登录码'; panelState.code = code; paintPanel(); return; }
        panelState.busy = true; panelState.err = ''; panelState.code = code; paintPanel();
        verifyCode(panelState.account, code).then(function () {
          panelState.busy = false; closePanel();
        }).catch(function (e) {
          panelState.busy = false; panelState.err = (e.data && e.data.hint) || '验证码不正确或已过期'; paintPanel();
        });
      }
    });
  }
  function closePanel() {
    if (!panel) return;
    panel.hidden = true;
  }

  /* ---------- 导航栏登录位 ---------- */
  function renderAuthSlot() {
    var slot = document.getElementById('auth-slot');
    if (!slot) return;
    if (!API.configured) { slot.hidden = true; slot.innerHTML = ''; return; }
    slot.hidden = false;
    if (API.user) {
      var name = API.user.account || '账号';
      var initial = String(name).trim().charAt(0).toUpperCase() || 'V';
      slot.innerHTML = '<span class="auth-user" title="已登录：' + esc(name) + '"><span class="auth-avatar" aria-hidden="true">' + esc(initial) + '</span>' +
        '<span class="auth-name">' + esc(name) + '</span></span>' +
        '<button class="btn btn-sm auth-btn" type="button" data-auth="signout">退出</button>';
    } else {
      slot.innerHTML = '<button class="btn btn-sm btn-primary auth-btn" type="button" data-auth="signin">登录同步</button>';
    }
  }

  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('[data-auth]') : null;
    if (!b) return;
    e.preventDefault();
    if (b.getAttribute('data-auth') === 'signin') openPanel();
    else if (b.getAttribute('data-auth') === 'signout') signOut();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && panel && !panel.hidden) closePanel();
  });
  document.addEventListener('atlas:auth', renderAuthSlot);

  function kick() {
    start().then(function () { renderAuthSlot(); });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', kick);
  else kick();

  window.VibeAtlasSync = {
    get configured() { return API.configured; },
    get user() { return API.user; },
    get mine() { return API.mine; },
    get lastError() { return API.lastError; },
    get canSync() { return canSync(); },
    ready: function () { return bootPromise || Promise.resolve(API); },
    load: load,
    signOut: signOut,
    openPanel: openPanel,
    closePanel: closePanel,
    setFavorite: setFavorite,
    setPlayed: setPlayed,
    saveRating: saveRating,
    addComment: addComment,
    submitWork: submitWork,
    commentsFor: commentsFor
  };
})();
