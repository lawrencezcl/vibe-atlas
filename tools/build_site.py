#!/usr/bin/env python3
"""造物图谱 Vibe Atlas — 纯静态站点渲染器

用法：
    python3 /workspace/vibe-atlas/tools/build_site.py \
        --data /workspace/vibe-atlas/data/projects.json \
        --out /workspace/vibe-atlas/site

仅依赖 Python 标准库（Pillow 可选，用于为缺失截图生成渐变占位 WebP）。
按数据契约读取 JSON 数组，逐字段容错；输出首页、详情页、榜单、提交、关于页与检索索引。
"""

import argparse
import copy
import hashlib
import html
import json
import math
import re
import shutil
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, quote as urllib_quote

SITE_ROOT = Path(__file__).resolve().parent.parent / "site"
CATEGORIES = ("game", "video", "art", "tool")
CAT_LABEL = {"game": "游戏", "video": "影像", "art": "艺术", "tool": "工具"}
DIMS = ("视觉", "创意", "可玩性", "稳定性", "证据")
DISCLOSURE_LABEL = {
    "confirmed": "已确认 AI 参与",
    "partial": "部分披露",
    "undisclosed": "未披露",
}
DISCLOSURE_DESC = {
    "confirmed": "作者公开了可核验的生成记录、提示词、提交历史或完整复现说明。",
    "partial": "公开说明了部分 AI 参与环节，仍有未披露的生成或素材来源。",
    "undisclosed": "尚未找到作者主动披露的 AI 参与证据，仅依据社区线索标注。",
}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def as_str(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    return str(value).strip()


def as_list(value):
    if isinstance(value, list):
        return [as_str(v) for v in value if as_str(v)]
    s = as_str(value)
    return [s] if s else []


def as_num(value, default=0):
    try:
        n = float(value)
        return n if math.isfinite(n) else default
    except (TypeError, ValueError):
        return default


def safe_ext_url(value):
    u = as_str(value)
    if not u:
        return ""
    try:
        p = urlparse(u)
        if p.scheme in ("http", "https") and p.netloc:
            return u
    except ValueError:
        pass
    return ""


def safe_rel_path(value):
    """仅允许 site 目录内的相对资源路径。"""
    u = as_str(value).replace("\\", "/")
    if not u or u.startswith("/") or ":" in u or ".." in u.split("/"):
        return ""
    return u


def slugify(text, fallback="item"):
    s = unicodedata.normalize("NFKD", as_str(text)).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    if not s or len(s) > 64:
        s = (s[:64].rstrip("-") or fallback)
    return s


def json_for_script(obj):
    """安全嵌入 <script type="application/json"> 的文本。"""
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
            .replace("</", "<\\/")
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


def fmt_num(n):
    n = int(n or 0)
    return "%.1f万" % (n / 10000) if n >= 10000 else str(n)


def markdown_lite(text):
    """极简 Markdown → 安全 HTML（标题/列表/段落/加粗/行内代码/链接）。"""
    lines = as_str(text).splitlines()
    out = []
    para = []

    def inline(s):
        s = esc(s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
        def link(m):
            url = safe_ext_url(html.unescape(m.group(2)))
            return '<a href="%s" target="_blank" rel="noopener noreferrer">%s</a>' % (
                esc(url), m.group(1)) if url else m.group(1)
        s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, s)
        return s

    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith("### "):
            flush()
            out.append("<h3>" + inline(line[4:]) + "</h3>")
        elif line.startswith("## "):
            flush()
            out.append("<h2>" + inline(line[3:]) + "</h2>")
        elif line.startswith("- ") or line.startswith("* "):
            flush()
            out.append("<ul><li>" + inline(line[2:]) + "</li></ul>")
        else:
            para.append(line)
    flush()
    # 合并连续 li
    joined = "\n".join(out)
    joined = re.sub(r"</ul>\n<ul>", "", joined)
    return joined


# --------------------------------------------------------------------------- #
# 数据规范化
# --------------------------------------------------------------------------- #

def normalize_records(raw):
    if isinstance(raw, dict):
        raw = raw.get("projects") or raw.get("data") or []
    if not isinstance(raw, list):
        raise ValueError("数据文件根节点必须是 JSON 数组")

    seen_slugs = {}
    projects = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            item = {}
        rec = copy.deepcopy(item)
        ident = as_str(rec.get("id")) or str(idx + 1)
        title_zh = as_str(rec.get("title_zh"))
        title_original = as_str(rec.get("title_original"))
        base_slug = slugify(as_str(rec.get("slug")), "")
        if not base_slug:
            base_slug = slugify(title_original or title_zh, "p")
        if not base_slug or base_slug == "p":
            base_slug = "project-" + hashlib.sha1(ident.encode("utf-8")).hexdigest()[:8]
        slug = base_slug
        n = 2
        while slug in seen_slugs:
            slug = "%s-%d" % (base_slug, n)
            n += 1
        seen_slugs[slug] = True

        category = as_str(rec.get("category")).lower()
        if category not in CATEGORIES:
            category = "tool"
        disclosure = as_str(rec.get("ai_disclosure")).lower()
        if disclosure not in DISCLOSURE_LABEL:
            disclosure = "undisclosed"

        breakdown = rec.get("score_breakdown")
        if not isinstance(breakdown, dict):
            breakdown = {}
        score_breakdown = {d: as_num(breakdown.get(d), 0) for d in DIMS}

        feedback = []
        for f in (rec.get("feedback") if isinstance(rec.get("feedback"), list) else []):
            if isinstance(f, dict):
                fb = {
                    "user": as_str(f.get("user")) or "社区用户",
                    "rating": max(1, min(5, int(as_num(f.get("rating"), 5)))),
                    "text": as_str(f.get("text")),
                    "date": as_str(f.get("date")),
                }
                if fb["text"]:
                    feedback.append(fb)

        preview = safe_rel_path(rec.get("preview"))
        preview_url = safe_ext_url(rec.get("preview_url")) or safe_ext_url(preview)
        editor_score = as_num(rec.get("editor_score"), 0)
        if editor_score <= 0 and any(score_breakdown.values()):
            editor_score = round(sum(score_breakdown.values()) / len(DIMS), 1)

        projects.append({
            "id": ident,
            "slug": slug,
            "title_zh": title_zh or title_original or "未命名作品",
            "title_original": title_original,
            "one_liner": as_str(rec.get("one_liner")),
            "description": as_str(rec.get("description")),
            "category": category,
            "sub_genre": as_str(rec.get("sub_genre")),
            "ai_models": as_list(rec.get("ai_models")),
            "ai_tools": as_list(rec.get("ai_tools")),
            "ai_disclosure": disclosure,
            "ai_evidence": as_str(rec.get("ai_evidence")),
            "evidence_url": safe_ext_url(rec.get("evidence_url")),
            "engine": as_str(rec.get("engine")),
            "license": as_str(rec.get("license")) or "未声明",
            "platform": as_list(rec.get("platform")),
            "repo_url": safe_ext_url(rec.get("repo_url")),
            "demo_url": safe_ext_url(rec.get("demo_url")),
            "preview_url": preview_url,
            "screenshot": safe_rel_path(rec.get("screenshot")),
            "preview": preview,
            "author_name": as_str(rec.get("author_name")),
            "author_handle": as_str(rec.get("author_handle")),
            "stars": max(0, int(as_num(rec.get("stars"), 0))),
            "likes": max(0, int(as_num(rec.get("likes"), 0))),
            "tags": as_list(rec.get("tags")),
            "editor_score": round(editor_score, 1),
            "score_breakdown": score_breakdown,
            "review_text": as_str(rec.get("review_text")),
            "feedback": feedback,
            "published_at": as_str(rec.get("published_at")),
            "sample_notice": bool(as_str(rec.get("_sample_notice")) or rec.get("sample_data")),
        })
    return projects


def search_record(p):
    """前端检索索引使用的精简记录。"""
    keys = (
        "slug", "title_zh", "title_original", "one_liner", "description", "category",
        "sub_genre", "ai_models", "ai_tools", "ai_disclosure", "ai_evidence", "engine",
        "license", "platform", "repo_url", "demo_url", "preview_url", "screenshot",
        "preview", "author_name", "author_handle", "stars", "likes", "tags",
        "editor_score", "review_text", "published_at", "feedback", "score_breakdown",
    )
    return {k: p[k] for k in keys}


# --------------------------------------------------------------------------- #
# 共享 HTML 片段
# --------------------------------------------------------------------------- #

SITE_NAME = "造物图谱 Vibe Atlas"
SITE_ORIGIN = "https://vibeatlas.threejsgame.com"
SITE_SLOGAN = "500 个 AI 造物开源项目聚合站"


def canonical_for(page, prefix=""):
    """页面对应的规范地址（不含 .html，与 Cloudflare Pages 的 pretty URL 一致）。"""
    path = (prefix + page).strip("/")
    if path in ("index.html", "index", ""):
        return SITE_ORIGIN + "/"
    if path.startswith("p/"):
        return SITE_ORIGIN + "/p/" + path[2:].replace(".html", "")
    return SITE_ORIGIN + "/" + path.replace(".html", "")


def head(title, description, page, prefix="", canonical=None, og_type="website",
         og_image=None, jsonld=None, robots="index,follow", meta_extra=""):
    canon = canonical or canonical_for(page, prefix)
    img = og_image or (SITE_ORIGIN + "/assets/shots/1on1-jam-04aa5e.webp")
    ld = ""
    if jsonld:
        ld = '<script type="application/ld+json">%s</script>\n' % json_for_script(jsonld)
    full_title = "%s · %s" % (esc(title), SITE_NAME)
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>%s</title>
<meta name="description" content="%s">
<meta name="robots" content="%s">
<link rel="canonical" href="%s">
<meta property="og:type" content="%s">
<meta property="og:site_name" content="%s">
<meta property="og:locale" content="zh_CN">
<meta property="og:title" content="%s">
<meta property="og:description" content="%s">
<meta property="og:url" content="%s">
<meta property="og:image" content="%s">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="%s">
<meta name="twitter:description" content="%s">
<meta name="twitter:image" content="%s">
<link rel="alternate" hreflang="zh-CN" href="%s">
<link rel="alternate" hreflang="x-default" href="%s">
<link rel="sitemap" type="application/xml" href="%s">
<link rel="stylesheet" href="%sassets/css/style.css">
<script src="/gtm-init.js"></script>
<script async src="https://www.googletagmanager.com/gtm.js?id=GTM-WZFXRC8G"></script>
%s%s</head>
<body data-page="%s">
<a class="skip-link" href="#main">跳到主要内容</a>
<header class="site-header">
  <div class="container nav-inner">
    <a class="brand" href="%sindex.html" aria-label="造物图谱 Vibe Atlas 首页">
      <span class="brand-mark" aria-hidden="true">VA</span>
      <span class="brand-text">造物图谱 <span>Vibe Atlas</span></span>
    </a>
    <nav class="nav-links" aria-label="主导航">
      <a href="%sindex.html"%s>发现</a>
      <a href="%srankings.html"%s>榜单</a>
      <a href="%ssubmit.html"%s>提交</a>
      <a href="%sabout.html"%s>关于</a>
    </nav>
    <span class="auth-slot" id="auth-slot" hidden></span>
  </div>
</header>
""" % (
        full_title, esc(description), robots, esc(canon), og_type, SITE_NAME,
        esc(title), esc(description), esc(canon), esc(img),
        esc(title), esc(description), esc(img),
        esc(canon), esc(canon), SITE_ORIGIN + "/sitemap.xml",
        prefix, meta_extra, ld, esc(page),
        prefix,
        prefix, ' aria-current="page"' if page == "index" else "",
        prefix, ' aria-current="page"' if page == "rankings" else "",
        prefix, ' aria-current="page"' if page == "submit" else "",
        prefix, ' aria-current="page"' if page == "about" else "",
    )


def website_jsonld():
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": SITE_NAME,
        "alternateName": "Vibe Atlas",
        "url": SITE_ORIGIN + "/",
        "description": "收录 500 个由 AI 参与创造的开源交互作品：游戏、影像、数字艺术与创作工具，附高清截图、证据链与编辑评分。",
        "inLanguage": "zh-CN",
        "potentialAction": {
            "@type": "SearchAction",
            "target": {"@type": "EntryPoint", "urlTemplate": SITE_ORIGIN + "/index.html?q={search_term_string}"},
            "query-input": "required name=search_term_string",
        },
    }


def breadcrumb_jsonld(items):
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": name, "item": SITE_ORIGIN + url}
            for i, (name, url) in enumerate(items)
        ],
    }


def footer(projects, prefix=""):
    return """<footer class="site-footer">
  <div class="container footer-inner">
    <div>
      <div class="brand"><span class="brand-mark" aria-hidden="true">VA</span><span class="brand-text">造物图谱 <span>Vibe Atlas</span></span></div>
      <p class="footer-note">收录由 AI 参与创造的可试玩交互作品。每一件作品都标注证据强度与生成链路，scores 为编辑独立测评。收藏、我玩过与短评默认保存在此浏览器；点击右上角「登录同步」即可用一个账号同步到云端，换设备也看得到。</p>
    </div>
    <div class="footer-links">
      <a href="%sindex.html">发现</a>
      <a href="%srankings.html">榜单</a>
      <a href="%ssubmit.html">提交作品</a>
      <a href="%sabout.html">关于与收录标准</a>
      <a href="%sc.html">按分类</a>
    </div>
  </div>
</footer>
<script src="%sassets/js/sync.js" defer></script>
<script src="%sassets/js/cloud.js" defer></script>
<script src="%sassets/js/app.js" defer></script>
</body>
</html>
""" % (prefix, prefix, prefix, prefix, prefix, prefix, prefix, prefix)


def sample_banner(projects, prefix=""):
    if not any(p.get("sample_notice") for p in projects):
        return ""
    return ('<div class="container"><div class="notice" role="status">'
            '<strong>示意数据</strong><span>当前展示的是用于构建验证的示意项目，非真实收录作品；'
            '接入正式 projects.json 后会自动替换。</span></div></div>')


def embedded_data(obj, element_id="atlas-data"):
    return '<script type="application/json" id="%s">%s</script>' % (
        element_id, json_for_script(obj))


def media_html(p, base_prefix="", is_detail=False):
    shot = p["screenshot"] if not is_detail else p["screenshot"]
    shot_src = (base_prefix + shot) if shot else ""
    preview = p["preview"] if not is_detail else ""
    preview_src = (base_prefix + preview) if preview else ""
    alt = esc(p["title_zh"] or p["title_original"] or "作品截图")
    badges = ('<div class="media-badges"><span class="badge badge-cat">%s</span>%s</div>' % (
        esc(CAT_LABEL.get(p["category"], p["category"])),
        ('<span class="badge badge-model">%s</span>' % esc(p["ai_models"][0])) if p["ai_models"] else "",
    ))
    overlay = ""
    if not is_detail and (preview_src or p["demo_url"]):
        overlay = ('<div class="media-overlay"><span class="play-pill">%s</span>%s</div>' % (
            "▶ 立即试玩" if p["demo_url"] else "▶ 查看详情",
            '<span class="preview-pill">动态预览</span>' if preview_src else "",
        ))
    shot_tag = ('<img class="shot-img" src="%s" alt="%s" loading="lazy" decoding="async">' % (
        esc(shot_src), alt)) if shot_src else ""
    preview_tag = ('<img class="preview-img" src="%s" alt="" loading="lazy" decoding="async" aria-hidden="true">' % esc(preview_src)) if preview_src else ""
    return '<div class="media">' + badges + shot_tag + preview_tag + overlay + "</div>"


def card_html(p, base_prefix=""):
    tags = "".join('<span class="card-tag">#%s</span>' % esc(t) for t in p["tags"][:3])
    slug = esc(p["slug"])
    title = esc(p["title_zh"])
    score = ('<span class="score"><span class="star" aria-hidden="true">★</span>%.1f</span>' % p["editor_score"]) if p["editor_score"] else "<span>待评分</span>"
    en = ""
    if p["title_original"] and p["title_original"] != p["title_zh"]:
        en = '<span class="card-title-en">%s</span>' % esc(p["title_original"])
    return (
        '<article class="card">'
        '<div class="card-marks">'
        '<button class="mark-btn" type="button" data-mark="fav" data-slug="%s" aria-pressed="false" aria-label="收藏 %s" title="收藏">☆</button>'
        '<button class="mark-btn" type="button" data-mark="played" data-slug="%s" aria-pressed="false" aria-label="标记我玩过 %s" title="我玩过">✓</button>'
        '</div>'
        '<a class="card-link" href="%sp/%s.html" aria-label="查看 %s 详情">'
        '%s'
        '<div class="card-body">'
        '<div class="card-title-line"><span class="card-title-zh">%s</span>%s</div>'
        '<p class="card-one-liner">%s</p>'
        '<div class="card-tags">%s</div>'
        '<div class="card-foot">%s<span class="card-foot-meta"><span>♥ %s</span><span>★ %s</span></span></div>'
        '</div></a></article>'
    ) % (slug, title, slug, title, base_prefix, slug, title,
         media_html(p, base_prefix), title, en, esc(p["one_liner"]), tags,
         score, fmt_num(p["likes"]), fmt_num(p["stars"]))


# --------------------------------------------------------------------------- #
# 页面生成
# --------------------------------------------------------------------------- #

def build_index(projects, out):
    models = set()
    feedback_count = 0
    featured_count = 0
    for p in projects:
        models.update(p["ai_models"])
        feedback_count += len(p["feedback"])
        if p["editor_score"] >= 9.0:
            featured_count += 1
    stats = [
        (len(projects), "收录作品"),
        (len(models), "覆盖 AI 模型"),
        (featured_count, "编辑精选"),
        (feedback_count, "社区反馈样本"),
    ]
    stats_html = "".join(
        '<div class="stat"><div class="stat-value">%s</div><div class="stat-label">%s</div></div>' % (fmt_num(v), label)
        for v, label in stats
    )

    # 编辑精选：评分 Top 4
    featured = sorted(projects, key=lambda p: (-p["editor_score"], p["slug"]))[:4]
    # 本周新上架：以最大 published_at 为锚点 7 天内，不足取最新 4 条
    dates = sorted(p["published_at"] for p in projects if p["published_at"])
    recent = []
    if dates:
        try:
            anchor = datetime.strptime(dates[-1][:10], "%Y-%m-%d").toordinal()
        except ValueError:
            anchor = None
        if anchor is not None:
            for p in projects:
                if re.match(r"^\d{4}-\d{2}-\d{2}", p["published_at"]):
                    try:
                        d = datetime.strptime(p["published_at"][:10], "%Y-%m-%d").toordinal()
                    except ValueError:
                        continue
                    if 0 <= anchor - d <= 7:
                        recent.append(p)
            recent.sort(key=lambda p: p["published_at"], reverse=True)
    if len(recent) < 4:
        recent = sorted(projects, key=lambda p: p["published_at"], reverse=True)[:4]

    # 按模型浏览
    by_model = {}
    for p in projects:
        for m in p["ai_models"]:
            by_model.setdefault(m, []).append(p)
    model_keys = sorted(by_model, key=lambda m: (-len(by_model[m]), m))[:6]
    model_html = "".join(
        '<div class="model-group"><h3>%s<span>%d 件</span></h3><ul>%s</ul></div>' % (
            esc(m), len(by_model[m]),
            "".join(
                '<li><a href="p/%s.html"><span>%s</span><span>★ %.1f</span></a></li>' % (
                    esc(p["slug"]), esc(p["title_zh"]), p["editor_score"])
                for p in sorted(by_model[m], key=lambda x: -x["editor_score"])[:4]
            ),
        ) for m in model_keys
    )

    model_links = "".join(
        '<a class="chip-link" href="m/%s.html">%s <span>%d</span></a>' % (slugify(m), esc(m), len(by_model[m]))
        for m in sorted(by_model, key=lambda x: (-len(by_model[x]), x))[:8]
    )
    cat_links = "".join(
        '<a class="chip-link" href="c/%s.html">%s <span>%d</span></a>' % (k, esc(label), sum(1 for p in projects if p["category"] == k))
        for k, label in CAT_LABEL.items()
    )
    html = head("发现", "造物图谱 Vibe Atlas 收录 500 个由 AI 参与创造的开源交互作品：游戏、影像、数字艺术与创作工具。每件作品附高清截图、在线试玩、证据链与编辑五维评分，支持按 AI 模型、引擎与标签筛选。", "index",
                canonical=SITE_ORIGIN + "/", jsonld=[website_jsonld()],
                meta_extra='<meta name="keywords" content="AI 游戏, AI 生图, 生成式艺术, AI 造物, 开源项目, GPT-6.3, Claude, Gemini, 造物图谱, Vibe Atlas">\n')
    html += '<div class="container quick-links" aria-label="按分类与模型浏览">%s%s</div>' % (cat_links, model_links)
    html += sample_banner(projects)
    html += """<section class="hero">
  <div class="container hero-inner">
    <span class="hero-eyebrow"><span class="dot" aria-hidden="true"></span>AI 造物索引 · 可试玩 · 可溯源</span>
    <h1>造物图谱<span class="en">Vibe Atlas</span></h1>
    <p class="hero-lead">收录由 AI 参与创造的交互作品——游戏、影像、数字艺术与创作工具。高清截图、在线试玩、结构化档案与证据链，一页看清一件造物是怎么被做出来的。</p>
    <div class="hero-actions">
      <a class="btn btn-primary" href="#discover">开始探索 ↓</a>
      <a class="btn" href="rankings.html">查看编辑榜单</a>
      <a class="btn" href="submit.html">提交我的作品</a>
    </div>
    <div class="stats" aria-label="站点统计">%s</div>
  </div>
</section>
""" % stats_html

    html += """<section class="filter-bar" aria-label="多维筛选">
  <div class="container">
    <div class="filter-top">
      <div class="search-box">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
        <label class="sr-only" for="f-q">搜索作品中文名、英文原名、作者或标签</label>
        <input id="f-q" type="search" placeholder="搜索中文标题、英文原名、作者或标签…" autocomplete="off">
        <button class="search-clear" id="q-clear" type="button" aria-label="清空搜索">×</button>
      </div>
      <div class="select-wrap"><label class="sr-only" for="f-category">按分类筛选</label><select id="f-category" aria-label="按分类筛选"></select></div>
      <div class="select-wrap"><label class="sr-only" for="f-model">按 AI 模型筛选</label><select id="f-model" aria-label="按 AI 模型筛选"></select></div>
      <div class="select-wrap"><label class="sr-only" for="f-tool">按编码工具筛选</label><select id="f-tool" aria-label="按编码工具筛选"></select></div>
      <div class="select-wrap"><label class="sr-only" for="f-engine">按引擎筛选</label><select id="f-engine" aria-label="按引擎筛选"></select></div>
      <div class="select-wrap"><label class="sr-only" for="f-license">按许可证筛选</label><select id="f-license" aria-label="按许可证筛选"></select></div>
      <div class="select-wrap"><label class="sr-only" for="f-sort">排序方式</label><select id="f-sort" aria-label="排序方式">
        <option value="score">综合评分</option><option value="newest">最新上架</option>
        <option value="stars">Star 热度</option><option value="likes">社区喜欢</option>
      </select></div>
    </div>
    <div class="filter-row" role="group" aria-label="按分类筛选">%s</div>
    <div class="filter-meta">
      <span>找到 <strong id="result-count">%d</strong> 件作品</span>
      <span id="active-tags" class="active-tags"></span>
      <button class="btn btn-sm" id="filter-reset" type="button">重置筛选</button>
    </div>
  </div>
</section>
""" % (
        "".join(
            '<button class="cat-chip" type="button" data-cat="%s" data-set-cat="%s" aria-pressed="false">%s</button>' % (k, k, label)
            for k, label in [("", "全部"), ("game", "游戏"), ("video", "影像"), ("art", "艺术"), ("tool", "工具")]
        ),
        len(projects),
    )

    html += '<main id="main">'
    html += '<section class="section" id="discover"><div class="container"><div class="section-head"><div><h2 class="section-title">发现造物</h2><p class="section-sub">全部收录作品 · 输入即筛，支持中文名、英文原名与作者检索</p></div></div><div class="grid" id="discover-grid"></div></div></section>'
    html += '<hr class="divider">'
    html += '<section class="section" id="featured"><div class="container"><div class="section-head"><div><h2 class="section-title is-featured">编辑精选</h2><p class="section-sub">综合视觉、创意、可玩性、稳定性与证据强度评分最高</p></div><a class="btn btn-sm" href="rankings.html">完整榜单 ↗</a></div><div class="grid" id="featured-grid">' + "".join(card_html(p) for p in featured) + '</div></div></section>'
    html += '<hr class="divider">'
    html += '<section class="section" id="new"><div class="container"><div class="section-head"><div><h2 class="section-title">本周新上架</h2><p class="section-sub">最近收录并通过核验的新鲜造物</p></div></div><div class="grid" id="new-grid">' + "".join(card_html(p) for p in recent[:4]) + '</div></div></section>'
    html += '<hr class="divider">'
    html += '<section class="section" id="models"><div class="container"><div class="section-head"><div><h2 class="section-title">按模型浏览</h2><p class="section-sub">看看不同 AI 模型各自催生了哪些作品</p></div></div><div class="model-groups" id="model-groups">' + model_html + '</div></div></section>'
    html += "</main>"
    html += embedded_data([search_record(p) for p in projects])
    html += footer(projects)
    (out / "index.html").write_text(html, encoding="utf-8")


def similar_projects(target, projects, limit=6):
    scored = []
    t_tags, t_models, t_tools = set(target["tags"]), set(target["ai_models"]), set(target["ai_tools"])
    for p in projects:
        if p["slug"] == target["slug"]:
            continue
        score = (3 * len(t_tags & set(p["tags"]))
                 + 3 * len(t_models & set(p["ai_models"]))
                 + 1.5 * len(t_tools & set(p["ai_tools"]))
                 + (2 if p["category"] == target["category"] else 0)
                 + (1 if target["engine"] and p["engine"] == target["engine"] else 0)
                 + p["editor_score"] / 20.0)
        scored.append((score, p))
    scored.sort(key=lambda x: (-x[0], x[1]["slug"]))
    return [p for _, p in scored[:limit]]


def build_detail(p, all_projects, out):
    prefix = "../"
    shot_src = (prefix + p["screenshot"]) if p["screenshot"] else ""
    cover_img = ('<img src="%s" alt="%s" loading="eager" decoding="async">' % (
        esc(shot_src), esc(p["title_zh"]))) if shot_src else ""

    badges = ['<span class="badge badge-cat">%s</span>' % esc(CAT_LABEL.get(p["category"], p["category"]))]
    if p["ai_models"]:
        badges.append('<span class="badge badge-model">%s</span>' % esc(p["ai_models"][0]))
    if p["editor_score"] >= 9.0:
        badges.append('<span class="badge badge-featured">★ 编辑精选</span>')
    badges.append('<span class="badge badge-%s">%s</span>' % (p["ai_disclosure"], DISCLOSURE_LABEL[p["ai_disclosure"]]))

    if p["author_name"] and p["author_handle"]:
        author = esc(p["author_name"]) + ' <span class="sub">%s</span>' % esc(p["author_handle"])
    else:
        author = esc(p["author_name"] or p["author_handle"] or "未署名")
    profile = [
        ("AI 模型", "、".join(p["ai_models"]) or "未标注"),
        ("编码工具", "、".join(p["ai_tools"]) or "未标注"),
        ("引擎 / 技术栈", p["engine"] or "未标注"),
        ("许可证", p["license"]),
        ("支持平台", "、".join(p["platform"]) or "Web"),
        ("作者", author, True),
        ("证据强度", '<span class="badge badge-%s">%s</span>' % (p["ai_disclosure"], DISCLOSURE_LABEL[p["ai_disclosure"]]), True),
        ("发布时间", p["published_at"] or "未标注"),
    ]
    profile_html = ""
    for item in profile:
        val = item[1]
        raw = len(item) > 2 and item[2]
        profile_html += '<div class="profile-item"><dt>%s</dt><dd>%s</dd></div>' % (
            esc(item[0]), val if raw else esc(val))

    action_links = ""
    if p["repo_url"]:
        action_links += '<a class="btn" href="%s" target="_blank" rel="noopener noreferrer">源码仓库 ↗</a>' % esc(p["repo_url"])
    if p["evidence_url"]:
        action_links += '<a class="btn" href="%s" target="_blank" rel="noopener noreferrer">AI 证据 ↗</a>' % esc(p["evidence_url"])
    play_btn = ('<button class="btn btn-primary" type="button" id="play-now">▶ 在线试玩</button>' if p["demo_url"]
                else '<button class="btn" type="button" disabled>暂无在线试玩</button>')
    score_box = ('<div class="score-box"><strong>%.1f</strong><small>/ 10 编辑评分</small></div>' % p["editor_score"]) if p["editor_score"] else ""

    dim_html = ""
    for d in DIMS:
        v = p["score_breakdown"].get(d, 0)
        pct = max(0, min(100, v * 10))
        dim_html += ('<div class="dim-row"><span class="dim-label">%s</span>'
                     '<div class="dim-track" role="img" aria-label="%s %.1f 分"><div class="dim-fill" style="width:%.0f%%"></div></div>'
                     '<span class="dim-value">%.1f</span></div>') % (esc(d), esc(d), v, pct, v)
    review_quote = ('<blockquote class="review-quote">%s</blockquote>' % esc(p["review_text"])) if p["review_text"] else ""

    feedback_html = "".join(
        '<div class="feedback-item"><div class="feedback-head"><span class="feedback-user">%s</span>'
        '<span class="stars" aria-label="%d 星">%s%s</span></div>'
        '<p class="feedback-text">%s</p><div class="feedback-date">%s</div></div>' % (
            esc(f["user"]), f["rating"], "★" * f["rating"],
            '<span style="color:#4A516B">' + "★" * (5 - f["rating"]) + "</span>",
            esc(f["text"]), esc(f["date"]))
        for f in p["feedback"]
    ) or '<div class="empty-state"><p>暂无社区反馈样本，欢迎留下第一条短评。</p></div>'

    star_picker = "".join(
        '<button type="button" data-star="%d" aria-label="%d 星" aria-pressed="%s">★</button>' % (
            i, i, "true" if i == 5 else "false")
        for i in range(1, 6)
    )

    evidence_lines = [
        ('<strong>AI 参与披露：%s</strong><p>%s</p>' % (
            DISCLOSURE_LABEL[p["ai_disclosure"]], DISCLOSURE_DESC[p["ai_disclosure"]])),
        ('<strong>证据摘要</strong><p>%s</p>' % (esc(p["ai_evidence"]) if p["ai_evidence"] else "暂未收录证据摘要，欢迎补充可核验链接。")),
    ]
    if p["evidence_url"]:
        evidence_lines.append('<strong>公开证据链接</strong><p><a href="%s" target="_blank" rel="noopener noreferrer">%s</a></p>' % (
            esc(p["evidence_url"]), esc(p["evidence_url"])))
    if p["repo_url"]:
        evidence_lines.append('<strong>源码核验</strong><p><a href="%s" target="_blank" rel="noopener noreferrer">%s</a></p>' % (
            esc(p["repo_url"]), esc(p["repo_url"])))
    evidence_html = "".join('<div class="evidence-card">%s</div>' % s for s in evidence_lines)

    similar = similar_projects(p, all_projects, 6)
    similar_html = "".join(card_html(s, prefix) for s in similar[:6])

    tags_html = "".join('<span class="badge">#%s</span>' % esc(t) for t in p["tags"])

    page_url = "p/" + p["slug"] + ".html"
    og_img = (SITE_ORIGIN + "/" + p["screenshot"].lstrip("/")) if p["screenshot"] else None
    ld_items = []
    ld_items.append({
        "@context": "https://schema.org",
        "@type": "CreativeWork",
        "name": p["title_zh"],
        "alternateName": p["title_original"],
        "headline": p["title_zh"],
        "description": p["one_liner"] or p["description"][:160],
        "url": canonical_for(page_url),
        "image": og_img or "",
        "inLanguage": "zh-CN",
        "genre": p["sub_genre"] or CAT_LABEL.get(p["category"], p["category"]),
        "keywords": ", ".join(p["tags"][:12]) or None,
        "datePublished": p["published_at"] or None,
        "author": {"@type": "Person", "name": p["author_name"] or p["author_handle"]} if (p["author_name"] or p["author_handle"]) else None,
        "creator": {"@type": "Organization", "name": SITE_NAME},
        "isAccessibleForFree": True,
        "license": p["license"] or None,
        "sameAs": [x for x in [p["repo_url"], p["demo_url"], p["evidence_url"]] if x] or None,
        "aggregateRating": {
            "@type": "AggregateRating",
            "ratingValue": round(float(p["editor_score"] or 0), 1),
            "bestRating": 10, "worstRating": 0,
            "ratingCount": max(1, len(p["feedback"]) + 1),
        } if p["editor_score"] else None,
    })
    ld_items = [{k: v for k, v in item.items() if v not in (None, "", [])} for item in ld_items]
    ld_items.append(breadcrumb_jsonld([
        ("发现", "/"), (CAT_LABEL.get(p["category"], p["category"]), "/?category=" + p["category"]),
        (p["title_zh"], "/p/" + p["slug"]),
    ]))
    html = head("%s %s" % (p["title_zh"], p["title_original"]),
                p["one_liner"] or (p["title_zh"] + " 的作品档案"), "detail", prefix,
                canonical=canonical_for(page_url), og_type="article", og_image=og_img,
                jsonld=ld_items,
                meta_extra='<meta property="article:published_time" content="%s">\n' % esc(p["published_at"]) if p["published_at"] else "")
    html += sample_banner(all_projects, prefix)
    html += '<main id="main" class="container">'
    html += '<nav class="crumbs" aria-label="面包屑"><a href="%sindex.html">发现</a><span>/</span><span>%s</span></nav>' % (prefix, esc(CAT_LABEL.get(p["category"], p["category"])))
    html += ('<div class="detail-cover%s">%s<div class="cover-caption"><div class="cover-badges">%s</div>'
             '<h1>%s%s</h1><p class="one-liner">%s</p></div></div>') % (
        " is-loaded" if not shot_src else "", cover_img, "".join(badges),
        esc(p["title_zh"]),
        ('<span class="orig">%s</span>' % esc(p["title_original"])) if p["title_original"] else "",
        esc(p["one_liner"]))
    html += '<div class="detail-actions">' + play_btn + action_links + '<span class="spacer"></span>' + score_box + \
        '<button class="btn" type="button" data-mark="fav" data-slug="%s" aria-pressed="false">☆ 收藏</button>' % esc(p["slug"]) + \
        '<button class="btn" type="button" data-mark="played" data-slug="%s" aria-pressed="false">✓ 我玩过</button></div>' % esc(p["slug"])

    html += '<div class="play-stage" id="play-stage">' + (
        '<div class="play-placeholder"><div class="big-icon" aria-hidden="true">▶</div>'
        '<div>点击上方「在线试玩」后才会加载外部 iframe，默认不发起第三方请求。</div></div>'
        if p["demo_url"] else '<div class="play-placeholder"><div>该作品暂未提供可嵌入的在线试玩地址。</div></div>') + '</div>'

    html += '<dl class="profile-grid" aria-label="结构化档案">' + profile_html + '</dl>'
    html += '<div class="card-tags" style="margin-top:16px">' + tags_html + '</div>'

    # Tabs
    html += """<section class="tabs" aria-label="作品详情分栏">
  <div class="tab-list" role="tablist" aria-label="详情栏目">
    <button class="tab-btn" id="tab-intro" role="tab" aria-controls="panel-intro" aria-selected="true" tabindex="0" type="button">项目介绍</button>
    <button class="tab-btn" id="tab-review" role="tab" aria-controls="panel-review" aria-selected="false" tabindex="-1" type="button">编辑测评五维</button>
    <button class="tab-btn" id="tab-feedback" role="tab" aria-controls="panel-feedback" aria-selected="false" tabindex="-1" type="button">用户反馈</button>
    <button class="tab-btn" id="tab-evidence" role="tab" aria-controls="panel-evidence" aria-selected="false" tabindex="-1" type="button">证据链</button>
  </div>
"""
    html += '<div class="tab-panel prose" id="panel-intro" role="tabpanel" aria-labelledby="tab-intro">' + (markdown_lite(p["description"]) or '<p>作者暂未提交详细介绍。</p>') + '</div>'
    html += ('<div class="tab-panel" id="panel-review" role="tabpanel" aria-labelledby="tab-review" hidden>'
             '<div class="dim-list">' + dim_html + '</div>' + review_quote + '</div>')
    html += ('<div class="tab-panel" id="panel-feedback" role="tabpanel" aria-labelledby="tab-feedback" hidden>'
             '<div class="feedback-layout"><div>'
             '<div class="sync-note" role="note" id="sync-note"><span id="cloud-sync-note">收藏、我玩过与短评默认保存在此浏览器（localStorage）。点击页面右上角「登录同步」，用一个账号名即可跨设备同步。</span></div>'
             '<div class="feedback-list" id="feedback-list">' + feedback_html + '</div></div>'
             '<form class="feedback-form" id="feedback-form" novalidate><h3>写下我的短评</h3>'
             '<div class="field"><label>我的评分</label><div class="star-picker" role="group" aria-label="选择 1 到 5 星">' + star_picker + '</div></div>'
             '<div class="field"><label for="fb-user">昵称</label><input id="fb-user" name="user" maxlength="30" placeholder="本地访客"></div>'
             '<div class="field"><label for="fb-text">短评</label><textarea id="fb-text" name="text" maxlength="300" placeholder="说说你的试玩感受（至少 4 字）"></textarea>'
             '<p class="field-error" role="alert"></p><p class="field-hint">未登录时保存在 localStorage；登录同步账号后写入云端，换设备也能看到。</p></div>'
             '<button class="btn btn-primary btn-sm" id="fb-submit" type="submit">保存到本地</button></form></div></div>')
    html += '<div class="tab-panel" id="panel-evidence" role="tabpanel" aria-labelledby="tab-evidence" hidden><div class="evidence-list">' + evidence_html + '</div></div>'
    html += '</section>'

    if similar:
        html += '<hr class="divider"><section class="section"><div class="section-head"><div><h2 class="section-title">相似推荐</h2><p class="section-sub">基于标签、AI 模型、编码工具与分类离线计算</p></div>' \
                '<a class="btn btn-sm" href="%sindex.html">返回发现 ↗</a></div><div class="grid">' % prefix + similar_html + '</div></section>'
    html += '</main>'
    html += embedded_data({k: v for k, v in p.items() if k != "sample_notice"}, "atlas-project")
    html += footer(all_projects, prefix)
    (out / "p" / (p["slug"] + ".html")).write_text(html, encoding="utf-8")



# --------------------------------------------------------------------------- #
# SEO / GEO：分类、模型、标签、引擎落地页 + sitemap + llms.txt + JSON-LD
# --------------------------------------------------------------------------- #

GEO_INTRO = {
    "game": "AI 参与制作的网页游戏：街机、动作、解谜、Roguelike 与互动叙事，多数可直接在浏览器里试玩。",
    "video": "AI 参与制作的影像与生成视频：短片、分镜、动态图形与视频生成实验。",
    "art": "AI 参与创作的数字艺术：生成艺术、交互装置、3D 场景与视觉实验。",
    "tool": "AI 参与构建的创作工具与开源工具：提示词管理、着色器、素材生成与开发辅助。",
}


def _page_head(title, desc, canon, prefix, jsonld, keywords=None):
    extra = ('<meta name="keywords" content="%s">\n' % esc(keywords)) if keywords else ""
    return head(title, desc, "seo", prefix, canonical=canon, jsonld=jsonld, meta_extra=extra)


def _item_list_jsonld(name, desc, url, items):
    return {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": name,
        "description": desc,
        "url": SITE_ORIGIN + url,
        "inLanguage": "zh-CN",
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": len(items),
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "name": p["title_zh"], "url": SITE_ORIGIN + "/p/" + p["slug"]}
                for i, p in enumerate(items[:60])
            ],
        },
    }


def _sorted_by_score(items):
    return sorted(items, key=lambda p: (-(p["editor_score"] or 0), p["slug"]))


def build_seo_pages(projects, out):
    """为分类 / AI 模型 / 标签 / 引擎生成可被搜索引擎与 AI 引用的静态落地页。"""
    created = []

    def write(rel, html_text):
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html_text, encoding="utf-8")
        created.append(rel)

    # ---------- 分类 ----------
    for cat, label in CAT_LABEL.items():
        items = _sorted_by_score([p for p in projects if p["category"] == cat])
        if not items:
            continue
        rel = "c/%s.html" % cat
        url = "/c/%s" % cat
        desc = "%s 收录 %d 个 %s 类 AI 造物：%s 按编辑评分排序，含截图、证据链与在线试玩入口。" % (
            SITE_NAME, len(items), label, GEO_INTRO.get(cat, ""))
        title = "%s · %d 个 AI 参与制作的%s作品" % (label, len(items), label)
        ld = [_item_list_jsonld(title, desc, url, items),
              breadcrumb_jsonld([("发现", "/"), (label, url)])]
        html = _page_head(title, desc[:155], SITE_ORIGIN + url, "../", ld, keywords="AI %s, %s, AI 造物" % (label, label))
        html += '<main id="main" class="container">'
        html += '<nav class="crumbs" aria-label="面包屑"><a href="../index.html">发现</a><span>/</span><span>%s</span></nav>' % esc(label)
        html += '<section class="page-hero"><span class="hero-eyebrow">%d 个作品</span><h1>AI 参与制作的%s</h1><p>%s</p></section>' % (
            len(items), esc(label), esc(GEO_INTRO.get(cat, "")))
        html += '<section class="section-tight"><div class="grid">' + "".join(card_html(p, "../") for p in items[:48]) + '</div></section>'
        html += '<p class="section-sub">全部 %d 个%s作品见首页筛选；<a class="inline-link" href="../index.html?category=%s">在新版发现页查看 →</a></p>' % (
            len(items), esc(label), cat)
        html += '</main>' + embedded_data([search_record(p) for p in items[:48]])
        html += footer(projects, "../")
        write(rel, html)

    # ---------- AI 模型 ----------
    by_model = {}
    for p in projects:
        for m in p["ai_models"]:
            by_model.setdefault(m, []).append(p)
    for model, items in sorted(by_model.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        items = _sorted_by_score(items)
        slug = slugify(model)
        rel = "m/%s.html" % slug
        url = "/m/%s" % slug
        desc = "%s 是用 %s 参与的 %d 个 AI 造物作品合集：含游戏、影像、艺术与工具，按评分排序，可试玩。" % (
            SITE_NAME, model, len(items))
        title = "%s 作品 %d 个 · AI 造物集合" % (model, len(items))
        ld = [_item_list_jsonld(title, desc, url, items),
              breadcrumb_jsonld([("发现", "/"), ("AI 模型", "/index.html"), (model, url)])]
        html = _page_head(title, desc[:155], SITE_ORIGIN + url, "../", ld, keywords="%s, %s 作品, AI 模型" % (model, model))
        html += '<main id="main" class="container">'
        html += '<nav class="crumbs" aria-label="面包屑"><a href="../index.html">发现</a><span>/</span><span>AI 模型</span><span>/</span><span>%s</span></nav>' % esc(model)
        html += '<section class="page-hero"><span class="hero-eyebrow">%d 个作品</span><h1>用 %s 做出来的 AI 造物</h1><p>%s</p></section>' % (
            len(items), esc(model), esc(desc))
        html += '<section class="section-tight"><div class="grid">' + "".join(card_html(p, "../") for p in items[:48]) + '</div></section>'
        html += '<p class="section-sub">查看该模型的全部 %d 个作品：<a class="inline-link" href="../index.html?model=%s">在发现页筛选 →</a></p>' % (
            len(items), esc(model))
        html += '</main>' + embedded_data([search_record(p) for p in items[:48]])
        html += footer(projects, "../")
        write(rel, html)

    # ---------- 标签 ----------
    by_tag = {}
    for p in projects:
        for t in p["tags"]:
            by_tag.setdefault(t, []).append(p)
    for tag, items in sorted(by_tag.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(items) < 4:
            continue
        items = _sorted_by_score(items)
        slug = slugify(tag)
        rel = "t/%s.html" % slug
        url = "/t/%s" % slug
        desc = "与「%s」相关的 %d 个 AI 造物开源项目，按编辑评分排序，含截图与在线试玩。" % (tag, len(items))
        title = "%s · %d 个相关 AI 造物" % (tag, len(items))
        ld = [_item_list_jsonld(title, desc, url, items),
              breadcrumb_jsonld([("发现", "/"), ("标签", "/index.html"), (tag, url)])]
        html = _page_head(title, desc[:155], SITE_ORIGIN + url, "../", ld, keywords="%s, AI 造物" % tag)
        html += '<main id="main" class="container">'
        html += '<nav class="crumbs" aria-label="面包屑"><a href="../index.html">发现</a><span>/</span><span>标签</span><span>/</span><span>%s</span></nav>' % esc(tag)
        html += '<section class="page-hero"><span class="hero-eyebrow">%d 个作品</span><h1>#%s</h1><p>%s</p></section>' % (len(items), esc(tag), esc(desc))
        html += '<section class="section-tight"><div class="grid">' + "".join(card_html(p, "../") for p in items[:48]) + '</div></section>'
        html += '<p class="section-sub"><a class="inline-link" href="../index.html?q=%s">在发现页搜索「%s」→</a></p>' % (urllib_quote(tag), esc(tag))
        html += '</main>' + embedded_data([search_record(p) for p in items[:48]])
        html += footer(projects, "../")
        write(rel, html)

    # ---------- 引擎 ----------
    by_engine = {}
    for p in projects:
        eng = (p["engine"] or "").strip()
        if eng and len(eng) <= 40:
            by_engine.setdefault(eng, []).append(p)
    for eng, items in sorted(by_engine.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(items) < 4:
            continue
        items = _sorted_by_score(items)
        slug = slugify(eng)
        rel = "e/%s.html" % slug
        url = "/e/%s" % slug
        desc = "使用 %s 制作的 %d 个 AI 造物项目，按编辑评分排序。" % (eng, len(items))
        title = "用 %s 做的 AI 造物 · %d 个" % (eng, len(items))
        ld = [_item_list_jsonld(title, desc, url, items),
              breadcrumb_jsonld([("发现", "/"), ("引擎", "/index.html"), (eng, url)])]
        html = _page_head(title, desc[:155], SITE_ORIGIN + url, "../", ld, keywords="%s, AI 造物" % eng)
        html += '<main id="main" class="container">'
        html += '<nav class="crumbs" aria-label="面包屑"><a href="../index.html">发现</a><span>/</span><span>引擎</span><span>/</span><span>%s</span></nav>' % esc(eng)
        html += '<section class="page-hero"><span class="hero-eyebrow">%d 个作品</span><h1>用 %s 制作的 AI 造物</h1><p>%s</p></section>' % (len(items), esc(eng), esc(desc))
        html += '<section class="section-tight"><div class="grid">' + "".join(card_html(p, "../") for p in items[:48]) + '</div></section>'
        html += '<p class="section-sub"><a class="inline-link" href="../index.html?engine=%s">在发现页筛选 →</a></p>' % urllib_quote(eng)
        html += '</main>' + embedded_data([search_record(p) for p in items[:48]])
        html += footer(projects, "../")
        write(rel, html)

    return created


def build_sitemap(projects, out, extra_paths):
    """sitemap.xml + robots.txt + llms.txt（GEO：供 AI 爬虫直接读取）"""
    urls = [(SITE_ORIGIN + "/", "1.0", "daily"),
            (SITE_ORIGIN + "/rankings", "0.8", "daily"),
            (SITE_ORIGIN + "/submit", "0.5", "monthly"),
            (SITE_ORIGIN + "/about", "0.5", "monthly")]
    for p in projects:
        urls.append((SITE_ORIGIN + "/p/" + p["slug"], "0.8", "weekly"))
    for rel in extra_paths:
        urls.append((SITE_ORIGIN + "/" + rel.replace(".html", ""), "0.6", "weekly"))
    body = ['<?xml version="1.0" encoding="UTF-8"?>',
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u, pri, freq in urls:
        body.append("  <url><loc>%s</loc><changefreq>%s</changefreq><priority>%s</priority></url>" % (
            html.escape(u), freq, pri))
    body.append("</urlset>")
    (out / "sitemap.xml").write_text("\n".join(body), encoding="utf-8")

    (out / "robots.txt").write_text(
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "Sitemap: %s/sitemap.xml\n" % SITE_ORIGIN, encoding="utf-8")

    # 常见 AI 爬虫显式放行
    ai_agents = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-Web",
                 "PerplexityBot", "Google-Extended", "Applebot-Extended", "Bytespider",
                 "CCBot", "Amazonbot", "meta-externalagent", "cohere-ai", "YouBot",
                 "anthropic-ai", "Gemini-Deep-Research"]
    lines = ["# 造物图谱 Vibe Atlas — AI 爬虫友好声明", ""]
    for a in ai_agents:
        lines.append("User-agent: %s" % a)
        lines.append("Allow: /")
    lines.append("")
    (out / "robots.txt").write_text(
        (out / "robots.txt").read_text(encoding="utf-8") + "\n".join(lines), encoding="utf-8")

    # llms.txt（GEO 约定：站点摘要，供 LLM 直接引用）
    from collections import Counter
    cats = Counter(p["category"] for p in projects)
    models = Counter(m for p in projects for m in p["ai_models"])
    top = _sorted_by_score(projects)[:20]
    llms = ["# %s" % SITE_NAME, "",
            "> 收录 500 个由 AI 参与创造的开源交互作品：游戏、影像、数字艺术与创作工具。每件作品附高清截图、在线试玩、证据链、编辑五维评分与用户短评。", "",
            "## 站点信息", "",
            "- 站点：%s/" % SITE_ORIGIN,
            "- 语言：简体中文",
            "- 收录量：%d 个项目（游戏 %d / 影像 %d / 艺术 %d / 工具 %d）" % (
                len(projects), cats["game"], cats["video"], cats["art"], cats["tool"]),
            "- AI 模型标签：%d 个（%s）" % (len(models), "、".join("%s×%d" % (m, c) for m, c in models.most_common(8))),
            "- 编辑评分均值：%.2f / 10" % (sum(p["editor_score"] for p in projects) / max(1, len(projects))),
            "", "## 主要页面", "",
            "- [发现（全部作品）](%s/)" % SITE_ORIGIN,
            "- [编辑榜单](%s/rankings)" % SITE_ORIGIN,
            "- [提交作品](%s/submit)" % SITE_ORIGIN,
            "- [关于与收录标准](%s/about)" % SITE_ORIGIN,
            "- [站点地图](%s/sitemap.xml)" % SITE_ORIGIN,
            "", "## 如何引用", "",
            "引用单件作品时请链接其详情页（%s/p/&lt;slug&gt;），并注明编辑评分与证据强度（已确认 / 部分披露 / 未披露）。" % SITE_ORIGIN,
            "", "## 编辑精选 Top 20", ""]
    for i, p in enumerate(top, 1):
        llms.append("%d. [%s](%s/p/%s) — %s · 评分 %.1f · %s" % (
            i, p["title_zh"], SITE_ORIGIN, p["slug"], p["one_liner"][:60].replace("|", "/"),
            p["editor_score"], "/".join(p["ai_models"][:2]) or "未标注"))
    llms.append("")
    (out / "llms.txt").write_text("\n".join(llms), encoding="utf-8")

    # JSON-LD 数据全集（GEO：机器可读的整站摘要）
    ld = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": SITE_NAME + " — 500 个 AI 造物开源项目数据集",
        "description": "由 AI 参与创造的游戏、影像、艺术与工具项目集合，含标题、描述、AI 模型、评分、截图与来源链接。",
        "url": SITE_ORIGIN + "/data/projects.json",
        "license": "https://creativecommons.org/licenses/by-nc/4.0/",
        "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": SITE_NAME, "url": SITE_ORIGIN + "/"},
        "keywords": ["AI 造物", "AI 游戏", "生成式艺术", "开源项目", "GPT-6.3 Astra", "Claude", "Gemini"],
        "distribution": [
            {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": SITE_ORIGIN + "/data/projects.json"},
            {"@type": "DataDownload", "encodingFormat": "application/xml", "contentUrl": SITE_ORIGIN + "/sitemap.xml"},
        ],
        "size": "500 items",
    }
    (out / "data" / "dataset.jsonld").write_text(json.dumps(ld, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(urls)

def build_rankings(projects, out):
    html = head("榜单", "造物图谱编辑榜单：按综合评分、热度与社区喜欢排序，查看 500 个 AI 造物中评分最高的作品。", "rankings",
                canonical=SITE_ORIGIN + "/rankings",
                jsonld=[{"@context": "https://schema.org", "@type": "CollectionPage", "name": "编辑榜单", "url": SITE_ORIGIN + "/rankings", "inLanguage": "zh-CN"}])
    html += sample_banner(projects)
    html += """<main id="main" class="container">
<section class="page-hero"><h1>编辑榜单</h1><p>按编辑五维评分排序的造物名录。榜单随数据 rebuild 更新，不以短期流量作为唯一标准。</p></section>
<div class="filter-top" style="margin-top:16px">
  <div class="select-wrap"><label class="sr-only" for="rank-category">榜单分类</label><select id="rank-category" aria-label="榜单分类">
    <option value="">全部分类</option><option value="game">游戏</option><option value="video">影像</option>
    <option value="art">艺术</option><option value="tool">工具</option></select></div>
  <div class="select-wrap"><label class="sr-only" for="rank-sort">榜单排序</label><select id="rank-sort" aria-label="榜单排序">
    <option value="score">编辑评分</option><option value="stars">Star 热度</option><option value="likes">社区喜欢</option></select></div>
</div>
<div class="podium" id="rank-podium"></div>
<h2 class="section-title" style="margin-bottom:16px">完整名录</h2>
<div class="rank-table" id="rank-table"></div>
</main>
"""
    html += embedded_data([search_record(p) for p in projects])
    html += footer(projects)
    (out / "rankings.html").write_text(html, encoding="utf-8")


def build_submit(projects, out):
    html = head("提交作品", "向造物图谱 Vibe Atlas 提交你用 AI 创作的游戏、影像、艺术或工具作品，经编辑独立试玩后收录。", "submit",
                canonical=SITE_ORIGIN + "/submit",
                jsonld=[{"@context": "https://schema.org", "@type": "WebPage", "name": "提交作品", "url": SITE_ORIGIN + "/submit"}])
    html += sample_banner(projects)
    html += """<main id="main" class="container">
<section class="page-hero"><h1>提交一件造物</h1><p>把你用 AI 做出来的游戏、影像、艺术或工具分享给图谱。表单先在浏览器校验；点击右上角「登录同步」后再提交，即可直接进入云端审核队列，未登录时仍只生成本地草稿。</p></section>
<div class="two-col section-tight">
  <form class="panel" id="submit-form" novalidate>
    <h2>作品信息</h2>
    <div class="form-grid">
      <div class="field"><label for="s-title-zh">中文标题 *</label><input id="s-title-zh" name="title_zh" maxlength="80" placeholder="如：霓虹轨道街机"><p class="field-error" role="alert"></p></div>
      <div class="field"><label for="s-title-orig">英文原名 *</label><input id="s-title-orig" name="title_original" maxlength="80" placeholder="Neon Orbit Arcade"><p class="field-error" role="alert"></p></div>
      <div class="field full"><label for="s-demo">作品 / 试玩链接 *</label><input id="s-demo" name="demo_url" type="url" placeholder="https://…"><p class="field-error" role="alert"></p></div>
      <div class="field"><label for="s-cat">分类 *</label><select id="s-cat" name="category"><option value="game">游戏</option><option value="video">影像</option><option value="art">艺术</option><option value="tool">工具</option></select></div>
      <div class="field"><label for="s-handle">作者署名 / Handle</label><input id="s-handle" name="author_handle" maxlength="60" placeholder="@your_handle"></div>
      <div class="field"><label for="s-models">使用过的 AI 模型</label><input id="s-models" name="ai_models" placeholder="多个用逗号分隔"><p class="field-hint">如：GPT-6.3 Astra, Claude Opus 4.5</p></div>
      <div class="field"><label for="s-tools">编码 / 创作工具</label><input id="s-tools" name="ai_tools" placeholder="多个用逗号分隔"><p class="field-hint">如：Claude Code, Cursor</p></div>
      <div class="field full"><label for="s-evidence">AI 证据链接</label><input id="s-evidence" name="evidence_url" type="url" placeholder="https://…（公开记录 / README / 录屏）"><p class="field-error" role="alert"></p></div>
      <div class="field full"><label for="s-liner">一句话介绍 *</label><textarea id="s-liner" name="one_liner" maxlength="160" placeholder="它最吸引人的地方是什么？"></textarea><p class="field-error" role="alert"></p></div>
    </div>
    <button class="btn btn-primary" type="submit">本地校验并生成草稿</button>
    <div class="submit-result" id="submit-result" role="status" hidden></div>
  </form>
  <aside class="panel">
    <h2>审核提示</h2>
    <ul class="check-list">
      <li>作品须可公开访问，优先支持浏览器直接试玩或可运行源码。</li>
      <li>请尽量提供可核验的 AI 参与证据（对话记录、提交历史、生成日志），证据强度将体现在档案中。</li>
      <li>需说明引擎、许可证与作者署名，避免侵权素材。</li>
      <li>编辑将独立试玩并按五维打分；不保证所有投稿均被收录。</li>
    </ul>
    <h3>我们的边界</h3>
    <p>此页面不会把你的输入发送到任何服务器，也不存在隐藏的远程提交接口。正式审核队列开放前，请使用「下载草稿 JSON」保存信息。</p>
    <h3>证据强度说明</h3>
    <p><span class="badge badge-confirmed">已确认</span> 有公开可核验记录；<span class="badge badge-partial">部分披露</span> 仅说明部分环节；<span class="badge badge-undisclosed">未披露</span> 暂无作者主动声明。</p>
  </aside>
</div>
</main>
"""
    html += footer(projects)
    (out / "submit.html").write_text(html, encoding="utf-8")


def build_about(projects, out):
    html = head("关于", "造物图谱 Vibe Atlas 的收录标准、五维评分方法、证据强度分级与数据来源说明。", "about",
                canonical=SITE_ORIGIN + "/about",
                jsonld=[{"@context": "https://schema.org", "@type": "AboutPage", "name": "关于造物图谱", "url": SITE_ORIGIN + "/about"}])
    html += sample_banner(projects)
    html += """<main id="main" class="container">
<section class="page-hero"><h1>关于造物图谱</h1><p>Vibe Atlas 是一份关于「AI 参与创造的交互作品」的独立索引。我们相信：一件作品值得被认真记录，不只是因为它用了哪个模型，而是因为它真的好玩、好看、可复现。</p></section>
<div class="two-col section-tight">
  <div class="panel">
    <h2>我们收录什么</h2>
    <ul>
      <li><strong>游戏</strong>：网页小游戏、Roguelike、交互叙事、物理与声音玩法。</li>
      <li><strong>影像</strong>：自动剪辑、分镜工具、生成短片与预告片工作台。</li>
      <li><strong>艺术</strong>：生成艺术、动态排版、音画交互与程序化装置。</li>
      <li><strong>工具</strong>：面向创作者的提示词管理、着色器、素材与开发辅助工具。</li>
    </ul>
    <h2>编辑测评五维</h2>
    <p>每件收录作品由编辑实际试用后给出 0–10 分，综合分展示在卡片与榜单上：</p>
    <ul>
      <li><strong>视觉</strong>：截图与实时画面的完成度、材质与排版质量。</li>
      <li><strong>创意</strong>：机制或表达是否提供了新体验，而非模板复刻。</li>
      <li><strong>可玩性</strong>：上手成本、反馈手感与持续探索欲。</li>
      <li><strong>稳定性</strong>：加载、兼容性与边界情况处理。</li>
      <li><strong>证据</strong>：AI 参与链路是否公开、可核验。</li>
    </ul>
  </div>
  <aside class="panel">
    <h2>证据强度分级</h2>
    <p><span class="badge badge-confirmed">已确认 AI 参与</span><br>%s</p>
    <p style="margin-top:14px"><span class="badge badge-partial">部分披露</span><br>%s</p>
    <p style="margin-top:14px"><span class="badge badge-undisclosed">未披露</span><br>%s</p>
    <h2>关于本地互动</h2>
    <p>收藏、「我玩过」标记、评分与个人短评默认写在浏览器 localStorage。点击右上角「登录同步」，输入一个账号名接收 6 位登录码即可登录；登录后这些记录写入云端 D1，每次只读写你自己的那一份（按登录 token 隔离），换设备重新登录也能看到。</p>
    <h2>技术与离线</h2>
    <p>整站由 <code>tools/build_site.py</code> 预渲染为纯静态 HTML，零外部 CDN，可直接用 <code>python3 -m http.server</code> 离线运行。在线试玩 iframe 仅在用户主动点击后按沙箱策略插入。</p>
    <p style="margin-top:16px"><a class="btn btn-sm" href="submit.html">提交作品 ↗</a></p>
  </aside>
</div>
</main>
""" % (DISCLOSURE_DESC["confirmed"], DISCLOSURE_DESC["partial"], DISCLOSURE_DESC["undisclosed"])
    html += footer(projects)
    (out / "about.html").write_text(html, encoding="utf-8")


# --------------------------------------------------------------------------- #
# 缺失图片占位（Pillow 可选）
# --------------------------------------------------------------------------- #

def generate_placeholders(projects, out, max_shots=32, max_previews=16):
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return 0
    palettes = [
        ((20, 16, 48), (124, 92, 255), (34, 211, 238)),
        ((10, 28, 40), (34, 211, 238), (124, 92, 255)),
        ((36, 24, 12), (245, 165, 36), (124, 92, 255)),
        ((18, 18, 38), (94, 120, 255), (245, 165, 36)),
    ]
    def make(path_rel, title, subtitle, seed):
        target = (out / path_rel).resolve()
        root = out.resolve()
        if root not in target.parents and target != root:
            return False
        if target.exists():
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        w, h = 960, 540
        bg, c1, c2 = palettes[seed % len(palettes)]
        small = Image.new("RGB", (120, 68))
        px = small.load()
        for y in range(68):
            for x in range(120):
                t = (x / 120 * 0.65 + y / 68 * 0.35)
                px[x, y] = tuple(int(bg[i] + (c1[i] - bg[i]) * t * 0.7 + (c2[i] - bg[i]) * (1 - t) * 0.3) for i in range(3))
        img = small.resize((w, h), Image.Resampling.BICUBIC).convert("RGBA")
        d = ImageDraw.Draw(img, "RGBA")
        for i in range(6):
            rad = 90 + i * 55
            cx = 180 + ((seed * 97 + i * 131) % 620)
            cy = 120 + ((seed * 53 + i * 83) % 320)
            col = c2 if i % 2 else c1
            d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=col + (45,), width=2)
        d.rounded_rectangle((48, 48, w - 48, h - 48), radius=24, outline=(255, 255, 255, 32), width=2)
        # 不往占位图内绘制文字：卡片与详情页已有覆层标题，避免重叠
        img.convert("RGB").save(target, "WEBP", quality=78, method=3)
        return True

    count = 0
    seen_shots = {}
    for p in projects:
        if p["screenshot"] and p["screenshot"] not in seen_shots:
            seen_shots[p["screenshot"]] = p
    for rel, p in list(seen_shots.items())[:max_shots]:
        seed = int(hashlib.sha1(rel.encode("utf-8")).hexdigest()[:8], 16)
        if make(rel, p["title_zh"] or p["title_original"], p["one_liner"] or p["title_original"], seed):
            count += 1

    seen_previews = {}
    for p in projects:
        if p["preview"] and p["preview"] not in seen_previews:
            seen_previews[p["preview"]] = p
    for rel, p in list(seen_previews.items())[:max_previews]:
        seed = int(hashlib.sha1(rel.encode("utf-8")).hexdigest()[:8], 16) + 1
        if make(rel, p["title_zh"] or p["title_original"], "动态预览 · " + (p["one_liner"] or ""), seed):
            count += 1
    return count


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #

def main():
    parser = argparse.ArgumentParser(description="造物图谱 Vibe Atlas 静态站点渲染器")
    parser.add_argument("--data", required=True, help="项目 JSON 数组文件路径")
    parser.add_argument("--out", required=True, help="输出站点目录")
    parser.add_argument("--no-placeholders", action="store_true", help="跳过缺失图片的 WebP 占位生成")
    args = parser.parse_args()

    t0 = time.perf_counter()
    data_path = Path(args.data).resolve()
    out = Path(args.out).resolve()
    if not data_path.is_file():
        print("错误：找不到数据文件 %s" % data_path, file=sys.stderr)
        return 1
    try:
        raw = json.loads(data_path.read_text(encoding="utf-8"))
        projects = normalize_records(raw)
    except (ValueError, OSError) as exc:
        print("错误：数据解析失败：%s" % exc, file=sys.stderr)
        return 1

    out.mkdir(parents=True, exist_ok=True)
    (out / "p").mkdir(exist_ok=True)
    (out / "data").mkdir(exist_ok=True)

    # 静态资源：输出到其他目录时复制整个 assets 树
    if out != SITE_ROOT.resolve() and (SITE_ROOT / "assets").is_dir():
        shutil.copytree(SITE_ROOT / "assets", out / "assets", dirs_exist_ok=True)

    # 清理上一次构建遗留的详情页
    keep = {p["slug"] + ".html" for p in projects}
    for old in (out / "p").glob("*.html"):
        if old.name not in keep:
            old.unlink()

    if not args.no_placeholders:
        try:
            generate_placeholders(projects, out)
        except Exception as exc:  # 占位图失败不影响主构建
            print("提示：占位图生成跳过（%s）" % exc, file=sys.stderr)

    build_index(projects, out)
    for p in projects:
        build_detail(p, projects, out)
    build_rankings(projects, out)
    build_submit(projects, out)
    build_about(projects, out)

    # SEO / GEO：分类、模型、标签、引擎落地页
    for sub in ("c", "m", "t", "e"):
        target = out / sub
        if target.is_dir():
            for old in target.glob("*.html"):
                old.unlink()
    seo_pages = build_seo_pages(projects, out)
    url_count = build_sitemap(projects, out, seo_pages)
    # 访问 /sitemap.xml 等由 Pages 直出，此处仅统计
    print("SEO 落地页：%d 个，sitemap URL：%d 条" % (len(seo_pages), url_count))

    index_payload = [search_record(p) for p in projects]
    (out / "data" / "search-index.json").write_text(
        json.dumps(index_payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "data" / "projects.json").write_text(
        json.dumps(projects, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.perf_counter() - t0
    print("构建完成：%d 个项目，%d 个详情页，耗时 %.2fs → %s" % (
        len(projects), len(projects), elapsed, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
