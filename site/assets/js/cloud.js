/* 造物图谱 Vibe Atlas — WorkBuddy 云服务适配层（可选能力，无配置时完全静默）
 *
 * 启用条件：平台开启云服务后，页面能读到公开配置（window.__WB_PUBLIC_CONFIG__
 *   或 <meta name="wb-public-config" content='{"endpoint":"...","publishableKey":"wbpk_...","oauthRelayBaseUrl":"..."}'>）。
 *   这些值都是可公开的前端配置，不是密钥；数据边界由数据库 RLS 策略保证。
 * 未启用时：本文件不发起任何网络请求，app.js 照旧把收藏 / 我玩过 / 短评写到 localStorage。
 * 启用后：
 *   - 导航栏出现「WorkBuddy 登录」/头像菜单；
 *   - 收藏、我玩过、评分、短评、作品提交写入云端表；
 *   - 首次登录自动把本浏览器已有的本地收藏 / 短评合并上云（只补本地独有的）；
 *   - 合并后以云端为准覆盖本地缓存，并且不再把登录态下的新短评写回本地（避免重复显示）。
 */
(function () {
  'use strict';

  var API = {
    configured: false,
    ready: false,
    user: null,
    session: null,
    lastError: '',
    mine: null
  };
  var cloud = null;
  var bootPromise = null;
  var localUpSynced = false;

  function cfgFromWindow() {
    try { if (window.__WB_PUBLIC_CONFIG__) return window.__WB_PUBLIC_CONFIG__; } catch (e) {}
    try {
      var m = document.querySelector('meta[name="wb-public-config"]');
      if (m && m.content) return JSON.parse(m.content);
    } catch (e) {}
    return null;
  }

  function readCfg() {
    var c = cfgFromWindow() || {};
    var endpoint = String(c.endpoint || '').trim().replace(/\/+$/, '');
    var key = String(c.publishableKey || '').trim();
    if (!/^https?:\/\//i.test(endpoint) || !/^wbpk_/.test(key)) return null;
    return {
      endpoint: endpoint,
      publishableKey: key,
      oauthRelayBaseUrl: String(c.oauthRelayBaseUrl || '').trim() || undefined
    };
  }

  function fire() {
    try { document.dispatchEvent(new CustomEvent('atlas:auth', { detail: API })); } catch (e) {}
  }

  function start() {
    if (bootPromise) return bootPromise;
    var cfg = readCfg();
    if (!cfg || !window.WorkBuddyCloud || typeof window.WorkBuddyCloud.createWorkBuddyCloud !== 'function') {
      bootPromise = Promise.resolve(API);
      return bootPromise;
    }
    try {
      cloud = window.WorkBuddyCloud.createWorkBuddyCloud({
        endpoint: cfg.endpoint,
        publishableKey: cfg.publishableKey,
        oauthRelayBaseUrl: cfg.oauthRelayBaseUrl
      });
    } catch (e) {
      API.lastError = String(e && e.message || e);
      bootPromise = Promise.resolve(API);
      return bootPromise;
    }
    API.configured = true;
    bootPromise = Promise.resolve()
      // 必须先处理 OAuth 回调，再走登录守卫
      .then(function () { return cloud.auth.handleWorkBuddyCallback(); })
      .then(function (cb) {
        if (cb && cb.data) {
          try {
            var u = new URL(location.href);
            ['code', 'state', 'provider'].forEach(function (k) { u.searchParams.delete(k); });
            history.replaceState(null, '', u.toString());
          } catch (e) {}
        } else if (cb && cb.error) {
          API.lastError = cb.error.message || String(cb.error);
        }
        return cloud.auth.getSession();
      })
      .then(function (res) {
        if (res && res.data) {
          API.session = res.data;
          API.user = res.data.user || null;
          if (!API.user) {
            return Promise.resolve(cloud.auth.getUser()).then(function (r) {
              if (r && r.data) { API.user = r.data; API.session = res.data; }
            });
          }
        }
        return null;
      })
      .then(function () {
        try {
          cloud.auth.onAuthStateChange(function (evt, session) {
            API.session = session || null;
            API.user = session && session.user ? session.user : null;
            API.mine = null;
            fire();
            if (API.user) loadMine();
          });
        } catch (e) {}
        fire();
        if (API.user) loadMine();
        return API;
      })
      .catch(function (e) {
        API.lastError = String(e && e.message || e);
        fire();
        return API;
      });
    API.ready = true;
    return bootPromise;
  }

  function uid() {
    if (!API.user) return null;
    return API.user.id || API.user.sub || null;
  }

  function canSync() {
    return !!(cloud && API.user && uid());
  }

  function signIn() {
    return start().then(function () {
      if (!cloud) return Promise.resolve({ error: '云服务未开启' });
      var back = new URL(location.href);
      back.pathname = '/';
      back.hash = '';
      ['code', 'state', 'provider'].forEach(function (k) { back.searchParams.delete(k); });
      return cloud.auth.signInWithOAuth({ provider: 'workbuddy', redirectTo: back.toString() });
    }).then(function (r) {
      if (r && r.data && r.data.url) { location.assign(r.data.url); return { redirecting: true }; }
      return { error: (r && r.error && r.error.message) || '无法发起登录' };
    }).catch(function (e) {
      return { error: String(e && e.message || e) };
    });
  }

  function signOut() {
    if (!cloud) return Promise.resolve();
    return Promise.resolve(cloud.auth.signOut()).then(function () {
      API.user = null; API.session = null; API.mine = null; fire();
    }).catch(function () {});
  }

  /* ---------- 云端数据访问（表名以 cloud/schema.sql 为准） ---------- */
  function tbl(name) { return cloud.database.from(name); }

  function loadMine() {
    if (!canSync()) return Promise.resolve(null);
    var me = uid();
    var safe = function (p) { return Promise.resolve(p).catch(function () { return { data: null }; }); };
    return Promise.all([
      safe(tbl('atlas_favorites').select('slug').eq('user_id', me).limit(1000)),
      safe(tbl('atlas_played').select('slug').eq('user_id', me).limit(1000)),
      safe(tbl('atlas_ratings').select('slug, rating').eq('user_id', me).limit(1000)),
      safe(tbl('atlas_comments').select('slug, author, rating, text, created_at').eq('user_id', me).order('created_at', { ascending: false }).limit(500))
    ]).then(function (arr) {
      var mine = { favorites: [], played: [], ratings: {}, comments: [] };
      ((arr[0] && arr[0].data) || []).forEach(function (r) { if (r && r.slug) mine.favorites.push(r.slug); });
      ((arr[1] && arr[1].data) || []).forEach(function (r) { if (r && r.slug) mine.played.push(r.slug); });
      ((arr[2] && arr[2].data) || []).forEach(function (r) { if (r && r.slug) mine.ratings[r.slug] = Number(r.rating) || 0; });
      ((arr[3] && arr[3].data) || []).forEach(function (r) {
        if (r && r.slug) {
          var list = mine.comments[r.slug] = mine.comments[r.slug] || [];
          list.push({ author: r.author || '社区用户', rating: r.rating || 5, text: r.text || '', created_at: r.created_at || '', mine: true });
        }
      });
      API.mine = mine;
      try {
        localStorage.setItem('vibe-atlas:favs', JSON.stringify(mine.favorites));
        localStorage.setItem('vibe-atlas:played', JSON.stringify(mine.played));
      } catch (e) {}
      fire();
      return mine;
    }).catch(function () { return null; });
  }

  function localFeedbackAll() {
    var out = {};
    try {
      for (var i = 0; i < localStorage.length; i++) {
        var k = localStorage.key(i);
        if (k && k.indexOf('vibe-atlas:feedback:') === 0) {
          try { out[k.slice('vibe-atlas:feedback:'.length)] = JSON.parse(localStorage.getItem(k)) || []; } catch (e) {}
        }
      }
    } catch (e) {}
    return out;
  }

  function syncLocalUp() {
    if (!canSync() || localUpSynced) return Promise.resolve(false);
    localUpSynced = true;
    var me = uid();
    var jobs = [];
    var favs = [], played = [];
    try { favs = JSON.parse(localStorage.getItem('vibe-atlas:favs') || '[]') || []; } catch (e) {}
    try { played = JSON.parse(localStorage.getItem('vibe-atlas:played') || '[]') || []; } catch (e) {}
    var haveFav = (API.mine && API.mine.favorites) || [], havePlayed = (API.mine && API.mine.played) || [];
    favs.forEach(function (slug) {
      if (haveFav.indexOf(slug) === -1) jobs.push(safeP(tbl('atlas_favorites').upsert({ user_id: me, slug: slug })));
    });
    played.forEach(function (slug) {
      if (havePlayed.indexOf(slug) === -1) jobs.push(safeP(tbl('atlas_played').upsert({ user_id: me, slug: slug })));
    });
    var fb = localFeedbackAll();
    Object.keys(fb).forEach(function (slug) {
      (fb[slug] || []).forEach(function (f) {
        if (!f || !f.text) return;
        jobs.push(safeP(tbl('atlas_comments').insert({ user_id: me, slug: slug, author: f.user || '社区用户', rating: Number(f.rating) || 5, text: String(f.text).slice(0, 300) })));
      });
    });
    return Promise.all(jobs).then(function () { return true; }).catch(function () { return false; });
  }
  function safeP(p) { return Promise.resolve(p).catch(function () {}); }

  function setFavorite(slug, on) {
    if (!canSync()) return Promise.resolve(false);
    var me = uid();
    return Promise.resolve(on
      ? tbl('atlas_favorites').upsert({ user_id: me, slug: slug })
      : tbl('atlas_favorites').delete().eq('user_id', me).eq('slug', slug)
    ).catch(function () {});
  }
  function setPlayed(slug, on) {
    if (!canSync()) return Promise.resolve(false);
    var me = uid();
    return Promise.resolve(on
      ? tbl('atlas_played').upsert({ user_id: me, slug: slug })
      : tbl('atlas_played').delete().eq('user_id', me).eq('slug', slug)
    ).catch(function () {});
  }
  function saveRating(slug, rating) {
    if (!canSync()) return Promise.resolve(false);
    return Promise.resolve(tbl('atlas_ratings').upsert({ user_id: uid(), slug: slug, rating: rating })).catch(function () {});
  }
  function addComment(slug, author, text, rating) {
    if (!canSync()) return Promise.resolve(false);
    return Promise.resolve(tbl('atlas_comments').insert({ user_id: uid(), slug: slug, author: author, rating: rating, text: text }))
      .then(function (r) { return !(r && r.error); }).catch(function () { return false; });
  }
  function submitWork(payload) {
    if (!canSync()) return Promise.resolve(false);
    return Promise.resolve(tbl('atlas_submissions').insert({ user_id: uid(), payload: payload }))
      .then(function (r) { return !(r && r.error); }).catch(function () { return false; });
  }

  /* ---------- 导航栏登录入口 ---------- */
  function renderAuthSlot() {
    var slot = document.getElementById('auth-slot');
    if (!slot) return;
    if (!API.configured) { slot.hidden = true; slot.innerHTML = ''; return; }
    slot.hidden = false;
    if (API.user) {
      var name = API.user.name || API.user.email || 'WorkBuddy 用户';
      var initial = String(name).trim().charAt(0).toUpperCase() || 'W';
      slot.innerHTML = '<span class="auth-user" title="已登录：' + esc(name) + '"><span class="auth-avatar" aria-hidden="true">' + esc(initial) + '</span>' +
        '<span class="auth-name">' + esc(name) + '</span></span>' +
        '<button class="btn btn-sm auth-btn" type="button" data-auth="signout">退出</button>';
    } else {
      slot.innerHTML = '<button class="btn btn-sm btn-primary auth-btn" type="button" data-auth="signin">WorkBuddy 登录</button>';
    }
  }
  function esc(v) {
    return String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  document.addEventListener('click', function (e) {
    var b = e.target && e.target.closest ? e.target.closest('[data-auth]') : null;
    if (!b) return;
    e.preventDefault();
    if (b.getAttribute('data-auth') === 'signin') signIn();
    else if (b.getAttribute('data-auth') === 'signout') signOut();
  });

  /* 只在 WorkBuddy 云服务真正可用时才接管导航栏登录位；否则交给 sync.js */
  document.addEventListener('atlas:auth', function () { if (API.configured) renderAuthSlot(); });

  /* 启动：DOM 就绪后启动；若平台配置晚到（自定义事件 atlas:cloud-config），再启动一次 */
  function kick() {
    start().then(function () {
      if (API.configured && !(window.VibeAtlasSync && window.VibeAtlasSync.configured)) renderAuthSlot();
      if (API.user) { loadMine().then(function () { return syncLocalUp(); }); }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', kick);
  else kick();

  window.VibeAtlasCloud = {
    get configured() { return API.configured; },
    get user() { return API.user; },
    get session() { return API.session; },
    get mine() { return API.mine; },
    get lastError() { return API.lastError; },
    get canSync() { return canSync(); },
    signIn: signIn,
    signOut: signOut,
    loadMine: loadMine,
    setFavorite: setFavorite,
    setPlayed: setPlayed,
    saveRating: saveRating,
    addComment: addComment,
    submitWork: submitWork,
    ready: function () { return bootPromise || Promise.resolve(API); }
  };
})();
