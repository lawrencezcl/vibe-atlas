/* 造物图谱 Vibe Atlas — 纯静态交互层
   无外部依赖，无后端请求；收藏 / 我玩过 / 本地短评均存于 localStorage。 */
(function () {
  'use strict';

  var KEY_FAVS = 'vibe-atlas:favs';
  var KEY_PLAYED = 'vibe-atlas:played';
  var CATEGORY_LABEL = { game: '游戏', video: '影像', art: '艺术', tool: '工具' };
  var DISCLOSURE_LABEL = { confirmed: '已确认 AI 参与', partial: '部分披露', undisclosed: '未披露' };

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function safeUrl(u) {
    if (!u || typeof u !== 'string') return '';
    try {
      var p = new URL(u.trim(), window.location.href);
      return (p.protocol === 'http:' || p.protocol === 'https:') ? p.href : '';
    } catch (e) { return ''; }
  }
  /* 仅允许站点内的相对资源路径，拒绝协议、绝对路径与 .. 穿越 */
  function safeAsset(u) {
    if (!u || typeof u !== 'string') return '';
    var s = u.trim().replace(/\\/g, '/');
    if (!s || /^[a-z][a-z0-9+.-]*:/i.test(s) || s.charAt(0) === '/' || s.split('/').indexOf('..') !== -1) return '';
    return s;
  }

  /* ---------- 同步桥：WorkBuddy 云服务（cloud.js）与站点账号同步（sync.js）二选一 ---------- */
  function VC() {
    if (typeof window === 'undefined') return null;
    var s = window.VibeAtlasSync;
    if (s && s.configured) return s;
    var c = window.VibeAtlasCloud;
    return (c && c.configured) ? c : null;
  }
  function cloudOn() { return !!VC(); }
  function cloudCanSync() { var c = VC(); return !!(c && c.canSync); }
  function cloudMine() { var c = VC(); return (c && c.mine) ? c.mine : null; }
  function cloudUser() { var c = VC(); return (c && c.user) ? c.user : null; }
  function cloudUserName() {
    var u = cloudUser();
    if (u && u.account) return String(u.account);
    return (u && (u.name || u.email)) ? String(u.name || u.email).split('@')[0] : '访客';
  }

  function readStore(key, fallback) {
    try {
      var raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (e) { return fallback; }
  }
  function writeStore(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) { /* 隐私模式忽略 */ }
  }
  function markSet(key) {
    var v = readStore(key, []);
    return new Set(Array.isArray(v) ? v : []);
  }
  function toggleMark(key, slug) {
    var s = markSet(key);
    if (s.has(slug)) s.delete(slug); else s.add(slug);
    writeStore(key, Array.from(s));
    var on = s.has(slug);
    try {
      var c = VC();
      if (c && c.canSync) {
        if (key === KEY_FAVS) c.setFavorite(slug, on);
        else if (key === KEY_PLAYED) c.setPlayed(slug, on);
      }
    } catch (e) {}
    return on;
  }
  function syncMarkButtons() {
    var favs = markSet(KEY_FAVS), played = markSet(KEY_PLAYED);
    document.querySelectorAll('[data-mark]').forEach(function (btn) {
      var slug = btn.getAttribute('data-slug');
      if (!slug) return;
      var isFav = btn.getAttribute('data-mark') === 'fav';
      var on = (isFav ? favs : played).has(slug);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (isFav) btn.textContent = on ? '★' : '☆';
    });
  }

  function fmtNum(n) {
    n = Number(n) || 0;
    return n >= 10000 ? (n / 10000).toFixed(1) + '万' : String(n);
  }
  function catLabel(c) { return CATEGORY_LABEL[c] || c || '未分类'; }
  function disclosureLabel(d) { return DISCLOSURE_LABEL[d] || '未披露'; }
  function arr(v) { return Array.isArray(v) ? v : (v ? [v] : []); }
  function projectHref(p) { return 'p/' + encodeURIComponent(String(p && p.slug || '')) + '.html'; }
  function buildSearchText(p) {
    return [
      p.title_zh, p.title_original, p.one_liner, p.description,
      p.author_name, p.author_handle, p.sub_genre, p.category,
      arr(p.ai_models).join(' '), arr(p.ai_tools).join(' '),
      arr(p.engine).join(' '), arr(p.tags).join(' '), arr(p.platform).join(' ')
    ].join(' ').toLowerCase();
  }

  /* 图片加载状态：捕获阶段处理（load/error 不冒泡） */
  document.addEventListener('load', function (e) {
    var t = e.target;
    if (t && t.tagName === 'IMG') {
      var holder = t.closest('.media, .detail-cover');
      if (holder) holder.classList.add('is-loaded');
    }
  }, true);
  document.addEventListener('error', function (e) {
    var t = e.target;
    if (t && t.tagName === 'IMG') {
      t.classList.add('is-missing');
      var holder = t.closest('.media, .detail-cover');
      if (holder) holder.classList.add('is-loaded'); // 停止骨架流光，显示 CSS 渐变占位
    }
  }, true);
  /* 缓存命中时 load 可能已触发 */
  function settleCachedImages() {
    document.querySelectorAll('img').forEach(function (img) {
      if (img.complete) {
        var holder = img.closest('.media, .detail-cover');
        if (holder) holder.classList.add('is-loaded');
        if (img.naturalWidth === 0) img.classList.add('is-missing');
      }
    });
  }

  function mediaHtml(p, isDetail) {
    var shot = safeAsset(p.screenshot);
    var localPreview = safeAsset(p.preview);
    var preview = localPreview || safeUrl(p.preview_url);
    var alt = esc(p.title_zh || p.title_original || '作品截图');
    var isVideo = /\.(mp4|webm)(\?|$)/i.test(preview);
    var previewTag = '';
    if (preview && !isDetail) {
      previewTag = isVideo
        ? '<video class="preview-img" src="' + esc(preview) + '"' +
          (shot ? ' poster="' + esc(shot) + '"' : '') +
          ' muted loop playsinline preload="none" aria-hidden="true"></video>'
        : '<img class="preview-img" src="' + esc(preview) + '" alt="" loading="lazy" decoding="async" aria-hidden="true">';
    }
    var badges = '<div class="media-badges">' +
      '<span class="badge badge-cat">' + esc(catLabel(p.category)) + '</span>' +
      (arr(p.ai_models).length ? '<span class="badge badge-model">' + esc(arr(p.ai_models)[0]) + '</span>' : '') +
      '</div>';
    var overlay = (preview || p.demo_url) && !isDetail
      ? '<div class="media-overlay"><span class="play-pill">' +
          (p.demo_url ? '▶ 立即试玩' : '▶ 查看详情') + '</span>' +
          (preview ? '<span class="preview-pill">动态预览</span>' : '') + '</div>'
      : '';
    return '<div class="media">' + badges +
      (shot ? '<img class="shot-img" src="' + esc(shot) + '" alt="' + alt + '" loading="lazy" decoding="async">' : '') +
      previewTag + overlay + '</div>';
  }

  function cardHtml(p) {
    var marks = '<div class="card-marks">' +
      '<button class="mark-btn" type="button" data-mark="fav" data-slug="' + esc(p.slug) + '" aria-pressed="false" aria-label="收藏 ' + esc(p.title_zh) + '" title="收藏">☆</button>' +
      '<button class="mark-btn" type="button" data-mark="played" data-slug="' + esc(p.slug) + '" aria-pressed="false" aria-label="标记我玩过 ' + esc(p.title_zh) + '" title="我玩过">✓</button>' +
      '</div>';
    var tags = arr(p.tags).slice(0, 3).map(function (t) {
      return '<span class="card-tag">#' + esc(t) + '</span>';
    }).join('');
    var score = Number(p.editor_score);
    var scoreHtml = isFinite(score) && score > 0
      ? '<span class="score"><span class="star" aria-hidden="true">★</span>' + score.toFixed(1) + '</span>'
      : '<span>待评分</span>';
    return '<article class="card">' + marks +
      '<a class="card-link" href="' + esc(projectHref(p)) + '" aria-label="查看 ' + esc(p.title_zh) + ' 详情">' +
      mediaHtml(p, false) +
      '<div class="card-body">' +
        '<div class="card-title-line"><span class="card-title-zh">' + esc(p.title_zh || p.title_original) + '</span>' +
          (p.title_original && p.title_original !== p.title_zh ? '<span class="card-title-en">' + esc(p.title_original) + '</span>' : '') +
        '</div>' +
        '<p class="card-one-liner">' + esc(p.one_liner || '') + '</p>' +
        (tags ? '<div class="card-tags">' + tags + '</div>' : '') +
        '<div class="card-foot">' + scoreHtml +
          '<span class="card-foot-meta"><span>♥ ' + fmtNum(p.likes) + '</span><span>★ ' + fmtNum(p.stars) + '</span></span>' +
        '</div>' +
      '</div></a></article>';
  }

  function renderCards(container, list) {
    if (!container) return;
    if (!list.length) {
      container.innerHTML = '<div class="empty-state" style="grid-column:1/-1"><h3>没有匹配的作品</h3><p>试着放宽筛选条件，或清空关键词重新搜索。</p></div>';
      return;
    }
    container.innerHTML = list.map(cardHtml).join('');
    syncMarkButtons();
    settleCachedImages();
  }

  /* ---------- 首页 ---------- */
  function initIndex(data) {
    var grid = document.getElementById('discover-grid');
    var featuredGrid = document.getElementById('featured-grid');
    var newGrid = document.getElementById('new-grid');
    var modelGroups = document.getElementById('model-groups');
    if (!grid) return;

    var state = {
      q: '', category: '', model: '', tool: '', engine: '', license: '', sort: 'score',
      /* 分词检索：tag=标签 / m=模型 / t=工具 / e=引擎 / c=分类 */
      tag: '', m: '', t: '', e: '', c: ''
    };
    var facetKeys = ['category', 'model', 'tool', 'engine', 'license', 'tag', 'm', 't', 'e', 'c'];
    var el = {
      q: document.getElementById('f-q'),
      category: document.getElementById('f-category'),
      model: document.getElementById('f-model'),
      tool: document.getElementById('f-tool'),
      engine: document.getElementById('f-engine'),
      license: document.getElementById('f-license'),
      sort: document.getElementById('f-sort'),
      count: document.getElementById('result-count'),
      active: document.getElementById('active-tags'),
      reset: document.getElementById('filter-reset'),
      clear: document.getElementById('q-clear')
    };

    function uniqueValues(getter) {
      var seen = Object.create(null), out = [];
      data.forEach(function (p) {
        arr(getter(p)).forEach(function (v) {
          v = String(v || '').trim();
          if (v && !seen[v]) { seen[v] = 1; out.push(v); }
        });
      });
      return out.sort(function (a, b) { return a.localeCompare(b, 'zh-CN'); });
    }
    function fillSelect(sel, values, allLabel) {
      if (!sel) return;
      var html = '<option value="">' + esc(allLabel) + '</option>' +
        values.map(function (v) { return '<option value="' + esc(v) + '">' + esc(v) + '</option>'; }).join('');
      sel.innerHTML = html;
    }
    /* category 选项值为英文枚举，显示中文 */
    if (el.category) {
      el.category.innerHTML = '<option value="">全部分类</option>' +
        ['game', 'video', 'art', 'tool'].map(function (k) {
          return '<option value="' + k + '">' + catLabel(k) + '</option>';
        }).join('');
    }
    fillSelect(el.model, uniqueValues(function (p) { return p.ai_models; }), '全部模型');
    fillSelect(el.tool, uniqueValues(function (p) { return p.ai_tools; }), '全部编码工具');
    fillSelect(el.engine, uniqueValues(function (p) { return p.engine; }), '全部引擎');
    fillSelect(el.license, uniqueValues(function (p) { return p.license; }), '全部许可证');

    var searchIndex = new Map();
    data.forEach(function (p) { searchIndex.set(p.slug, buildSearchText(p)); });

    function apply() {
      var q = state.q.trim().toLowerCase();
      var tokens = q.split(/\s+/).filter(Boolean);
      var list = data.filter(function (p) {
        if (state.category && p.category !== state.category) return false;
        if (state.model && arr(p.ai_models).indexOf(state.model) === -1) return false;
        if (state.tool && arr(p.ai_tools).indexOf(state.tool) === -1) return false;
        if (state.engine && String(p.engine || '') !== state.engine) return false;
        if (state.license && String(p.license || '') !== state.license) return false;
        if (state.tag && arr(p.tags).indexOf(state.tag) === -1) return false;
        if (state.m && arr(p.ai_models).indexOf(state.m) === -1) return false;
        if (state.t && arr(p.ai_tools).indexOf(state.t) === -1) return false;
        if (state.e && String(p.engine || '') !== state.e) return false;
        if (state.c) {
          var cc = state.c === 'game' || state.c === 'video' || state.c === 'art' || state.c === 'tool'
            ? state.c : (catToKey(state.c) || state.c);
          if (p.category !== cc) return false;
        }
        if (tokens.length) {
          var text = searchIndex.get(p.slug) || '';
          for (var i = 0; i < tokens.length; i++) {
            if (text.indexOf(tokens[i]) === -1) return false;
          }
        }
        return true;
      });
      var sort = state.sort;
      list.sort(function (a, b) {
        if (sort === 'newest') return String(b.published_at || '').localeCompare(String(a.published_at || ''));
        if (sort === 'stars') return (Number(b.stars) || 0) - (Number(a.stars) || 0);
        if (sort === 'likes') return (Number(b.likes) || 0) - (Number(a.likes) || 0);
        return (Number(b.editor_score) || 0) - (Number(a.editor_score) || 0);
      });
      renderCards(grid, list);
      if (el.count) el.count.textContent = list.length;
      document.querySelectorAll('[data-set-cat]').forEach(function (chip) {
        chip.setAttribute('aria-pressed', chip.getAttribute('data-set-cat') === state.category ? 'true' : 'false');
      });
      renderActiveTags();
      syncUrl();
    }
    function catToKey(v) {
      var map = { '游戏': 'game', '影像': 'video', '艺术': 'art', '工具': 'tool' };
      return map[v] || v;
    }
    function renderActiveTags() {
      if (!el.active) return;
      var names = { category: '分类', c: '分类', model: '模型', m: '模型', tool: '工具', t: '工具', engine: '引擎', e: '引擎', tag: '标签', license: '许可证', q: '关键词', sort: '排序' };
      var sortNames = { score: '综合评分', newest: '最新上架', stars: 'Star 热度', likes: '社区喜欢' };
      var html = Object.keys(state).filter(function (k) {
        return state[k] && !(k === 'sort' && state[k] === 'score');
      }).map(function (k) {
        var label = k === 'sort' ? (sortNames[state[k]] || state[k]) : state[k];
        if ((k === 'category' || k === 'c') && el.category) {
          label = catLabel(state[k]);
        }
        return '<span class="active-tag">' + esc(names[k] || k) + '：' + esc(label) +
          '<button type="button" data-clear="' + k + '" aria-label="移除' + esc(names[k] || k) + '筛选">×</button></span>';
      }).join('');
      el.active.innerHTML = html;
      if (el.clear) el.clear.classList.toggle('is-visible', !!state.q);
    }
    function syncUrl() {
      var params = new URLSearchParams();
      Object.keys(state).forEach(function (k) {
        if (state[k] && !(k === 'sort' && state[k] === 'score')) params.set(k, state[k]);
      });
      var qs = params.toString();
      try {
        history.replaceState(null, '', qs ? '?' + qs : location.pathname);
      } catch (e) { /* file:// 下忽略 */ }
    }
    function readUrl() {
      var params = new URLSearchParams(location.search);
      var sorts = ['score', 'newest', 'stars', 'likes'];
      Object.keys(state).forEach(function (k) {
        var v = params.get(k) || '';
        var node = el[k];
        if (node && node.tagName === 'SELECT') {
          var valid = Array.prototype.some.call(node.options, function (o) { return o.value === v; });
          if (!valid) v = '';
        }
        if (k === 'sort' && sorts.indexOf(v) === -1) v = 'score';
        state[k] = v;
        if (node) node.value = v;
      });
    }

    Object.keys(el).forEach(function (k) {
      var node = el[k];
      if (!node) return;
      var evt = node.tagName === 'INPUT' ? 'input' : 'change';
      node.addEventListener(evt, function () {
        state[k] = node.value;
        apply();
      });
    });
    if (el.clear) el.clear.addEventListener('click', function () {
      state.q = ''; el.q.value = ''; apply(); el.q.focus();
    });
    if (el.reset) el.reset.addEventListener('click', function () {
      Object.keys(state).forEach(function (k) { state[k] = k === 'sort' ? 'score' : ''; });
      Object.keys(el).forEach(function (k) { if (el[k] && k !== 'sort') el[k].value = ''; if (el[k] && k === 'sort') el[k].value = 'score'; });
      apply();
    });
    document.querySelectorAll('[data-set-cat]').forEach(function (chip) {
      chip.addEventListener('click', function () {
        state.category = chip.getAttribute('data-set-cat');
        if (el.category) el.category.value = state.category;
        apply();
      });
    });
    if (el.active) el.active.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-clear]');
      if (!btn) return;
      var k = btn.getAttribute('data-clear');
      state[k] = k === 'sort' ? 'score' : '';
      if (el[k]) el[k].value = state[k];
      apply();
    });
    window.addEventListener('popstate', function () { readUrl(); apply(); });

    /* 编辑精选：评分最高的 4 条 */
    var featured = data.slice().sort(function (a, b) {
      return (Number(b.editor_score) || 0) - (Number(a.editor_score) || 0);
    }).slice(0, 4);
    renderCards(featuredGrid, featured);

    /* 本周新上架：以数据中最新发布日期为锚点向前 7 天，不足则取最新 4 条 */
    var dates = data.map(function (p) { return p.published_at || ''; }).filter(Boolean).sort();
    var anchor = dates.length ? dates[dates.length - 1] : '';
    var anchorMs = anchor ? Date.parse(anchor + 'T00:00:00Z') : 0;
    var recent = data.filter(function (p) {
      var t = Date.parse((p.published_at || '') + 'T00:00:00Z');
      return isFinite(t) && anchorMs && (anchorMs - t) <= 7 * 86400000 && (anchorMs - t) >= 0;
    }).sort(function (a, b) { return String(b.published_at).localeCompare(String(a.published_at)); });
    if (recent.length < 4) {
      recent = data.slice().sort(function (a, b) { return String(b.published_at || '').localeCompare(String(a.published_at || '')); }).slice(0, 4);
    }
    renderCards(newGrid, recent.slice(0, 4));

    /* 按模型浏览 */
    if (modelGroups) {
      var groups = Object.create(null);
      data.forEach(function (p) {
        arr(p.ai_models).forEach(function (m) {
          if (!m) return;
          if (!groups[m]) groups[m] = [];
          groups[m].push(p);
        });
      });
      var keys = Object.keys(groups).sort(function (a, b) { return groups[b].length - groups[a].length; }).slice(0, 6);
      modelGroups.innerHTML = keys.map(function (m) {
        var top = groups[m].slice().sort(function (a, b) {
          return (Number(b.editor_score) || 0) - (Number(a.editor_score) || 0);
        }).slice(0, 4);
        return '<div class="model-group"><h3>' + esc(m) + '<span>' + groups[m].length + ' 件</span></h3><ul>' +
          top.map(function (p) {
            return '<li><a href="' + esc(projectHref(p)) + '"><span>' + esc(p.title_zh) + '</span><span>★ ' +
              (Number(p.editor_score) || 0).toFixed(1) + '</span></a></li>';
          }).join('') + '</ul></div>';
      }).join('');
    }

    readUrl();
    apply();
    bindMarks();
  }

  /* ---------- 详情页 ---------- */
  function initDetail(p) {
    var tabList = document.querySelector('.tab-list');
    if (tabList) {
      var tabs = Array.prototype.slice.call(tabList.querySelectorAll('[role="tab"]'));
      function select(tab) {
        tabs.forEach(function (t) {
          var on = t === tab;
          t.setAttribute('aria-selected', on ? 'true' : 'false');
          t.tabIndex = on ? 0 : -1;
          var panel = document.getElementById(t.getAttribute('aria-controls'));
          if (panel) panel.hidden = !on;
        });
      }
      tabList.addEventListener('click', function (e) {
        var t = e.target.closest('[role="tab"]');
        if (t) select(t);
      });
      tabList.addEventListener('keydown', function (e) {
        var idx = tabs.indexOf(document.activeElement);
        if (idx < 0) return;
        var next = null;
        if (e.key === 'ArrowRight') next = tabs[(idx + 1) % tabs.length];
        else if (e.key === 'ArrowLeft') next = tabs[(idx - 1 + tabs.length) % tabs.length];
        else if (e.key === 'Home') next = tabs[0];
        else if (e.key === 'End') next = tabs[tabs.length - 1];
        if (next) { e.preventDefault(); next.focus(); select(next); }
      });
    }

    /* 在线试玩：点击后才插入 iframe（sandbox 不含 allow-same-origin） */
    var playBtn = document.getElementById('play-now');
    var stage = document.getElementById('play-stage');
    if (playBtn && stage) {
      playBtn.addEventListener('click', function () {
        var demo = safeUrl(p && p.demo_url);
        if (!demo) return;
        stage.innerHTML = '<div class="play-stage-bar"><span>在线试玩 · 沙箱模式</span>' +
          '<a href="' + esc(demo) + '" target="_blank" rel="noopener noreferrer">在新窗口打开 ↗</a></div>' +
          '<iframe src="' + esc(demo) + '" title="' + esc(p.title_zh || '在线试玩') +
          '" sandbox="allow-scripts allow-pointer-lock" loading="lazy" referrerpolicy="no-referrer" allowfullscreen></iframe>';
        playBtn.textContent = '重新加载试玩';
      });
    }
    bindMarks();
    initFeedback(p);
    refreshDetailFeedback(p);
    settleCachedImages();
  }

  function refreshDetailFeedback(p) {
    if (!p) return;
    var list = document.getElementById('feedback-list');
    if (list && typeof list.__render === 'function') list.__render();
    var hint = document.getElementById('cloud-sync-note');
    if (hint) {
      var c = VC();
      var btn = document.getElementById('fb-submit');
      if (c && c.configured && c.canSync) {
        hint.textContent = '已登录：' + cloudUserName() + '，收藏、我玩过、评分和短评会同步到你的账号，换设备登录也能看到。';
        if (btn) btn.textContent = '发布短评';
      } else if (c && c.configured) {
        hint.textContent = '点击右上角「登录同步」，用一个账号名就能把收藏、我玩过、评分和短评存到云端。';
        if (btn) btn.textContent = '保存到本地';
      }
    }
  }

  function initFeedback(p) {
    var list = document.getElementById('feedback-list');
    var form = document.getElementById('feedback-form');
    if (!list || !form || !p) return;
    var key = 'vibe-atlas:feedback:' + p.slug;
    function stars(n) {
      n = Math.max(0, Math.min(5, Math.round(Number(n) || 0)));
      return '<span class="stars" aria-label="' + n + ' 星">★★★★★'.slice(0, n) +
        '<span style="color:#4A516B">' + '★★★★★'.slice(n) + '</span></span>';
    }
    function localFeedback() {
      var v = readStore(key, []);
      return Array.isArray(v) ? v.filter(function (f) { return f && typeof f === 'object'; }) : [];
    }
    function render() {
      var seeded = arr(p.feedback).filter(function (f) { return f && typeof f === 'object'; }).map(function (f) {
        return { user: f.user || '社区用户', rating: f.rating, text: f.text || '', date: f.date || '', local: false };
      });
      var cloudList = [];
      var mn = cloudMine();
      if (mn && mn.comments && mn.comments[p.slug]) {
        cloudList = mn.comments[p.slug].map(function (f) {
          return { user: f.author || '社区用户', rating: f.rating, text: f.text || '', date: String(f.created_at || '').slice(0, 10), cloud: true };
        });
      }
      var all = cloudList.concat(localFeedback(), seeded);
      list.innerHTML = all.length ? all.map(function (f) {
        return '<div class="feedback-item"><div class="feedback-head">' +
          '<span class="feedback-user">' + esc(f.user) + (f.local ? ' <span class="badge">本地</span>' : '') + (f.cloud ? ' <span class="badge">云端</span>' : '') + '</span>' +
          stars(f.rating) + '</div>' +
          '<p class="feedback-text">' + esc(f.text) + '</p>' +
          '<div class="feedback-date">' + esc(f.date || '') + '</div></div>';
      }).join('') : '<div class="empty-state"><p>还没有用户反馈，来留下第一条短评吧。</p></div>';
    }
    list.__render = render;
    var rating = 5;
    var picker = form.querySelector('.star-picker');
    function paintPicker() {
      if (!picker) return;
      picker.querySelectorAll('button').forEach(function (b, i) {
        b.classList.toggle('is-on', i < rating);
        b.setAttribute('aria-pressed', i < rating ? 'true' : 'false');
      });
    }
    if (picker) {
      picker.addEventListener('click', function (e) {
        var b = e.target.closest('button[data-star]');
        if (!b) return;
        rating = Number(b.getAttribute('data-star')) || 5;
        paintPicker();
      });
      paintPicker();
    }
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var text = form.elements.text.value.trim();
      var user = (form.elements.user.value || '').trim() || '本地访客';
      var err = form.querySelector('.field-error');
      if (text.length < 4) {
        err.textContent = '短评至少需要 4 个字。';
        form.elements.text.focus();
        return;
      }
      err.textContent = '';
      var c = VC();
      if (c && c.canSync) {
        var author = (user === '本地访客') ? cloudUserName() : user;
        c.saveRating(p.slug, rating);
        c.addComment(p.slug, author, text.slice(0, 300), rating).then(function (ok) {
          if (ok && typeof c.load === 'function') c.load();
          else if (ok && typeof c.loadMine === 'function') c.loadMine();
          render();
        });
        form.elements.text.value = '';
        return;
      }
      var local = localFeedback();
      local.unshift({
        user: user, rating: rating, text: text.slice(0, 300),
        date: new Date().toISOString().slice(0, 10), local: true
      });
      writeStore(key, local.slice(0, 50));
      form.elements.text.value = '';
      render();
    });
    render();
  }

  /* ---------- 榜单 ---------- */
  function initRankings(data) {
    var podium = document.getElementById('rank-podium');
    var table = document.getElementById('rank-table');
    var catSel = document.getElementById('rank-category');
    var sortSel = document.getElementById('rank-sort');
    if (!podium || !table) return;

    function render() {
      var cat = catSel ? catSel.value : '';
      var sort = sortSel ? sortSel.value : 'score';
      var list = data.filter(function (p) { return !cat || p.category === cat; });
      list.sort(function (a, b) {
        if (sort === 'stars') return (Number(b.stars) || 0) - (Number(a.stars) || 0);
        if (sort === 'likes') return (Number(b.likes) || 0) - (Number(a.likes) || 0);
        return (Number(b.editor_score) || 0) - (Number(a.editor_score) || 0);
      });
      podium.innerHTML = list.slice(0, 3).map(function (p, i) {
        return '<div class="podium-item"><span class="podium-rank">' + (i + 1) + '</span>' + cardHtml(p) + '</div>';
      }).join('');
      table.innerHTML = list.slice(3).map(function (p, i) {
        var shot = safeAsset(p.screenshot);
        return '<a class="rank-row" href="' + esc(projectHref(p)) + '">' +
          '<span class="rank-num">' + (i + 4) + '</span>' +
          '<span class="rank-thumb">' + (shot ? '<img src="' + esc(shot) + '" alt="" loading="lazy" decoding="async">' : '') + '</span>' +
          '<span class="rank-title">' + esc(p.title_zh) + '<small>' + esc(p.title_original || '') + ' · ' + esc(catLabel(p.category)) + '</small></span>' +
          '<span class="rank-stats"><span class="score">★ ' + (Number(p.editor_score) || 0).toFixed(1) + '</span>' +
          '<span>♥ ' + fmtNum(p.likes) + '</span><span>★ ' + fmtNum(p.stars) + '</span></span></a>';
      }).join('');
      syncMarkButtons();
      settleCachedImages();
      if (catSel || sortSel) {
        var params = new URLSearchParams();
        if (cat) params.set('category', cat);
        if (sort !== 'score') params.set('sort', sort);
        try { history.replaceState(null, '', params.toString() ? '?' + params.toString() : location.pathname); } catch (e) {}
      }
    }
    if (catSel) catSel.addEventListener('change', render);
    if (sortSel) sortSel.addEventListener('change', render);
    var params = new URLSearchParams(location.search);
    function validOption(sel, val) {
      if (!sel) return false;
      return Array.prototype.some.call(sel.options, function (o) { return o.value === val; });
    }
    if (catSel) catSel.value = validOption(catSel, params.get('category') || '') ? params.get('category') : '';
    if (sortSel) sortSel.value = validOption(sortSel, params.get('sort') || '') ? params.get('sort') : 'score';
    render();
    bindMarks();
  }

  /* ---------- 全局标记按钮 ---------- */
  var marksBound = false;
  function bindMarks() {
    if (marksBound) return;
    marksBound = true;
    document.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-mark]');
      if (!btn) return;
      e.preventDefault();
      e.stopPropagation();
      var kind = btn.getAttribute('data-mark');
      var slug = btn.getAttribute('data-slug');
      if (!slug) return;
      var key = kind === 'fav' ? KEY_FAVS : KEY_PLAYED;
      var on = toggleMark(key, slug);
      document.querySelectorAll('[data-mark]').forEach(function (b) {
        if (b.getAttribute('data-mark') !== kind || b.getAttribute('data-slug') !== slug) return;
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
        if (kind === 'fav') b.textContent = on ? '★' : '☆';
      });
    });
  }

  /* ---------- 提交页本地校验 ---------- */
  function initSubmit() {
    var form = document.getElementById('submit-form');
    if (!form) return;
    var out = document.getElementById('submit-result');
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var f = form.elements;
      var errs = [];
      function checkUrl(name, label, required) {
        var raw = (f[name].value || '').trim();
        if (!raw) { if (required) errs.push([name, '请填写' + label]); return ''; }
        var u = safeUrl(raw);
        if (!u) errs.push([name, label + '须为 http(s) 开头的有效链接']);
        return u;
      }
      var demo = checkUrl('demo_url', '作品链接', true);
      var evidence = checkUrl('evidence_url', 'AI 证据链接', false);
      if (!(f.title_zh.value || '').trim()) errs.push(['title_zh', '请填写中文标题']);
      if (!(f.title_original.value || '').trim()) errs.push(['title_original', '请填写英文原名']);
      if (!(f.one_liner.value || '').trim()) errs.push(['one_liner', '请填写一句话介绍']);
      form.querySelectorAll('.field-error').forEach(function (n) { n.textContent = ''; });
      if (errs.length) {
        errs.forEach(function (pair) {
          var node = form.elements[pair[0]];
          var box = node && node.closest('.field');
          if (box) { var e2 = box.querySelector('.field-error'); if (e2) e2.textContent = pair[1]; }
        });
        var first = form.elements[errs[0][0]];
        if (first) first.focus();
        out.hidden = true;
        return;
      }
      var payload = {
        title_zh: f.title_zh.value.trim(),
        title_original: f.title_original.value.trim(),
        demo_url: demo,
        evidence_url: evidence,
        category: f.category.value,
        ai_models: f.ai_models.value.split(/[,，]/).map(function (s) { return s.trim(); }).filter(Boolean),
        ai_tools: f.ai_tools.value.split(/[,，]/).map(function (s) { return s.trim(); }).filter(Boolean),
        one_liner: f.one_liner.value.trim(),
        author_handle: (f.author_handle.value || '').trim(),
        note: '通过静态提交页本地校验生成，尚未投递至服务器'
      };
      var json = JSON.stringify(payload, null, 2);
      out.hidden = false;
      var c = VC();
      if (c && c.canSync) {
        out.innerHTML = '<strong>正在投递到云端审核队列…</strong>';
        c.submitWork(payload).then(function (ok) {
          out.innerHTML = ok
            ? '<strong>投递成功</strong><p style="margin:8px 0 12px">你的作品已进入云端审核队列（状态：待审核），编辑会独立试玩后决定是否收录。</p>' +
              '<button type="button" class="btn btn-sm" id="download-draft">下载一份草稿 JSON</button>'
            : '<strong>云端投递失败</strong><p style="margin:8px 0 12px">可能是网络或权限配置问题，草稿没有丢失。你可以先下载 JSON 保存，稍后重试。</p>' +
              '<button type="button" class="btn btn-sm" id="download-draft">下载草稿 JSON</button>';
          bindDraftDownload(json);
        });
        return;
      }
      out.innerHTML = '<strong>本地校验通过</strong><p style="margin:8px 0 12px">当前未登录同步账号，表单不会上传至服务器。点击右上角「登录同步」后再提交即可进入云端审核队列；你可以先下载这份草稿 JSON 保存。</p>' +
        '<button type="button" class="btn btn-sm" id="download-draft">下载草稿 JSON</button>';
      bindDraftDownload(json);
    });
  }
  function bindDraftDownload(json) {
    var btn = document.getElementById('download-draft');
    if (!btn) return;
    btn.addEventListener('click', function () {
      var blob = new Blob([json], { type: 'application/json;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'vibe-atlas-submission.json';
      a.click();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    });
  }

  function getData() {
    var node = document.getElementById('atlas-data');
    if (!node) return [];
    try { return JSON.parse(node.textContent); } catch (e) { return []; }
  }

  function boot() {
    var page = document.body.getAttribute('data-page');
    var data = getData();
    bindMarks();
    syncMarkButtons();
    if (page === 'index') initIndex(data);
    else if (page === 'detail') {
      var pNode = document.getElementById('atlas-project');
      var project = null;
      try { project = pNode ? JSON.parse(pNode.textContent) : null; } catch (e) { project = null; }
      initDetail(project);
    }
    else if (page === 'rankings') initRankings(data);
    else if (page === 'submit') initSubmit();
    settleCachedImages();
  }
  /* ---------- 云服务回调：登录态变化后刷新标记与反馈 ---------- */
  document.addEventListener('atlas:auth', function () {
    var c = VC();
    var mine = cloudMine();
    var user = cloudUser();
    if (mine && user) {
      try { writeStore(KEY_FAVS, mine.favorites || []); } catch (e) {}
      try { writeStore(KEY_PLAYED, mine.played || []); } catch (e) {}
    } else if (!user) {
      // 退出登录：浏览器恢复成访客态，本地收藏/我玩过不再沿用账号数据
      try { writeStore(KEY_FAVS, []); writeStore(KEY_PLAYED, []); } catch (e) {}
    }
    syncMarkButtons();
    var page = document.body.getAttribute('data-page');
    if (page === 'detail') {
      var pNode = document.getElementById('atlas-project');
      if (pNode) { try { refreshDetailFeedback(JSON.parse(pNode.textContent)); } catch (e) {} }
    }
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
