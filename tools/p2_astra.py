#!/usr/bin/env python3
"""Parse awesome-gpt-6.3-astra README + all/ sublists into p2_astra.jsonl."""

import html
import json
import os
import re
import urllib.request
from pathlib import Path

REPO = "fengyiqicoder/awesome-gpt-6.3-astra"
RAW = f"https://raw.githubusercontent.com/{REPO}/main"
EVIDENCE_URL = f"https://github.com/{REPO}"
CACHEDIR = Path("/tmp/vibe_atlas_astra_cache")
OUT = Path("/workspace/vibe-atlas/data/p2_astra.jsonl")
CAPTURED_AT = "2026-12-25"

SECTIONS = [
    ("games", "Games", "游戏", "game", "works"),
    ("3d-worlds", "3D Worlds & Scenes", "3D 世界与场景", "art", "works"),
    ("web-and-tools", "Web Pages & Tools", "网页与工具", "tool", "works"),
    ("animation", "Animation & Film (with source)", "动画与短片（附源码）", "video", "works"),
    ("video-motion-graphics", "Motion Graphics & Promos", "动效与宣传片", "video", "video"),
    ("video-explainers", "Explainers & Education", "讲解与科普", "video", "video"),
    ("video-3d", "3D & Simulations", "3D 与模拟", "video", "video"),
    ("video-gameplay", "Gameplay Videos", "游戏实机", "video", "video"),
    ("video-music-and-film", "Music, MVs & Short Films", "音乐、MV 与短片", "video", "video"),
]

TAG_TERMS = [
    "Three.js", "WebGPU", "WebGL", "Blender", "Unity", "Unreal Engine", "Godot",
    "GLSL", "C++", "Python", "Rust", "WASM", "Rapier", "Babylon.js", "Phaser",
    "NES", "MMC5", "Canvas", "Shader", "point cloud", "raytracing", "physics",
]

AI_TOOLS = [
    "Nano Banana 3", "Nano Banana", "Tripo", "Midjourney", "Runway", "Sora",
    "Claude", "Gemini", "ElevenLabs", "Suno", "ComfyUI", "Stable Diffusion", "Flux",
]

ENGINE_TERMS = [
    "Three.js", "WebGPU", "WebGL", "Unity", "Unreal Engine", "Godot",
    "Blender", "C++", "GLSL", "Rapier", "Babylon.js", "Phaser", "WASM",
]


def fetch(rel_path):
    CACHEDIR.mkdir(parents=True, exist_ok=True)
    cache = CACHEDIR / rel_path.replace("/", "__")
    if cache.exists() and cache.stat().st_size > 0:
        return cache.read_text(encoding="utf-8")
    url = f"{RAW}/{rel_path}"
    req = urllib.request.Request(url, headers={"User-Agent": "vibe-atlas-data-pipeline/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read().decode("utf-8")
    cache.write_text(data, encoding="utf-8")
    return data


def clean(s):
    return html.unescape(re.sub(r"\s+", " ", s or "")).strip()


def parse_likes(s):
    m = re.search(r"♥\s*([\d.]+)([km]?)", s, re.I)
    if not m:
        return 0
    val = float(m.group(1))
    if m.group(2).lower() == "k":
        val *= 1000
    elif m.group(2).lower() == "m":
        val *= 1000000
    return int(round(val))


def parse_cards(text):
    """Return list of card dicts keyed by gif asset number."""
    cards = []
    for block in re.findall(r'<td width="33%" valign="top">(.*?)</td>', text, re.S):
        m_img = re.search(r'<img src="([^"]+)"[^>]*alt="([^"]*)"', block)
        m_title = re.search(r"<b><a href=\"([^\"]*)\">([^<]*)</a></b>", block)
        if not (m_img and m_title):
            continue
        src = clean(m_img.group(1))
        gif = re.search(r"(\d+)\.gif", src)
        subs = [clean(x) for x in re.findall(r"<sub>(.*?)</sub>", block, re.S)]
        if not gif or not subs:
            continue
        meta = subs[0]
        handle = re.search(r'href="https://x\.com/([^"/#?]+)"', meta)
        x_post = re.search(r'href="(https://x\.com/[^"]+/status/\d+)"', meta)
        extra_links = [
            (clean(lab), url)
            for url, lab in re.findall(r'<a href="([^"]+)">([^<]+)</a>', block)
        ]
        cards.append({
            "gif": gif.group(1),
            "img_src": src,
            "alt": clean(m_img.group(2)),
            "main_url": clean(m_title.group(1)),
            "title": clean(m_title.group(2)),
            "meta": meta,
            "subs": subs,
            "handle": handle.group(1) if handle else "",
            "x_post": x_post.group(1) if x_post else "",
            "has_video_label": "▶ Video" in meta or "▶ 视频" in meta,
            "likes": parse_likes(meta),
            "extra_links": extra_links,
        })
    return cards


def abs_gif_url(src):
    if src.startswith("http://") or src.startswith("https://"):
        return src
    # ../assets/gifs/683.gif (in all/) or assets/gifs/683.gif (README)
    rel = re.sub(r"^\.\./", "", src).lstrip("/")
    return f"{RAW}/{rel}"


def is_github_repo(url):
    m = re.match(r"^https?://(?:www\.)?github\.com/([^/]+)/([^/?#]+)", url or "")
    if not m:
        return False
    return m.group(2).lower() not in {"orgs", "topics", "features", "sponsors", "about"}


def first_sentence(s, limit=150):
    s = clean(s)
    m = re.search(r"[。！？!?]", s)
    out = s[: m.end()] if m and m.end() <= limit else s
    if len(out) > limit:
        cut = out[:limit]
        out = cut.rsplit(" ", 1)[0] + "…"
    return out


def build_record(card, zh_card, sec):
    slug, sec_en, sec_zh, category, record_type = sec
    gif_url = abs_gif_url(card["img_src"])
    title = card["title"]
    zh_title = clean(zh_card["title"]) if zh_card else ""
    if zh_title.lower() == title.lower():
        zh_title = ""

    desc = ""
    for sub in card["subs"][1:]:
        if sub.startswith("<a href="):
            continue
        desc = sub
        break
    zh_desc = ""
    if zh_card:
        for sub in zh_card["subs"][1:]:
            if sub.startswith("<a href="):
                continue
            zh_desc = sub
            break

    extra_links = card["extra_links"]
    repo_url = ""
    demo_url = ""
    if record_type == "works":
        main_url = card["main_url"]
        demo_url = main_url
        if is_github_repo(main_url):
            repo_url = main_url
        for label, url in extra_links:
            if is_github_repo(url) and not repo_url:
                repo_url = url
                break
            if label.lower() in {"homepage", "watch online", "demo", "play"} and not demo_url:
                demo_url = url
    else:
        demo_url = card["x_post"] or card["main_url"]

    # Platform: only assert Web when clearly browser-based.
    platform = []
    blob = (desc + " " + card["main_url"]).lower()
    if record_type == "works" and (
        "browser" in blob or "web" in blob or ".chatgpt.site" in blob
        or ".github.io" in blob or ".pages.dev" in blob or ".vercel.app" in blob
        or "webgpu" in blob or "webgl" in blob or "three.js" in blob
    ):
        platform.append("Web")
    if "NES" in desc and "hardware" in desc.lower():
        platform.append("NES")

    engine_hits = [t for t in ENGINE_TERMS if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", desc, re.I)]
    engine = " + ".join(dict.fromkeys(engine_hits))[:200]

    ai_tools = [t for t in AI_TOOLS if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", desc, re.I)]

    tags = [sec_zh]
    for t in TAG_TERMS:
        if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", desc, re.I):
            tags.append(t)
    if repo_url:
        tags.append("开源")

    if record_type == "works":
        evidence = (
            f"清单归属说明：README 声明「473 live works and 233 video demos built with GPT-6.3 Astra, "
            f"every link checked 2026-12-19」；本条收录于 {sec_en} 章节，附作者 X 账号与动图预览"
            + ("及源码链接。" if repo_url else "。")
        )
    else:
        evidence = (
            f"清单归属说明：README 声明「473 live works and 233 video demos built with GPT-6.3 Astra, "
            f"every link checked 2026-12-19」；本条收录于 Video Demos / {sec_en} 视频展示章节，"
            f"作者仅发布视频、无公开可打开链接，附原始 X 帖与动图预览。"
        )

    return {
        "source": "astra",
        "external_id": f"assets/gifs/{card['gif']}.gif",
        "title_original": title,
        "title_zh": zh_title,
        "one_liner": first_sentence(zh_desc) if zh_desc else "",
        "description": desc,
        "category": category,
        "sub_genre": sec_zh,
        "ai_models": ["GPT-6.3 Astra"],
        "ai_tools": ai_tools,
        "ai_disclosure": "confirmed",
        "ai_evidence": evidence,
        "evidence_url": EVIDENCE_URL,
        "engine": engine,
        "license": "",
        "platform": platform,
        "repo_url": repo_url,
        "demo_url": demo_url,
        "image_url": gif_url,
        "preview_url": gif_url,
        "author_name": "",
        "author_handle": ("@" + card["handle"]) if card["handle"] else "",
        "stars": 0,
        "likes": card["likes"],
        "tags": list(dict.fromkeys(tags)),
        "copyright_flag": False,
        "nsfw_flag": False,
        "captured_at": CAPTURED_AT,
        "_record_type": record_type,
    }


def norm_title(t):
    return re.sub(r"[^a-z0-9]+", "", t.lower())


def main():
    fetch("README.md")
    fetch("README.zh-CN.md")
    zh_by_gif = {}
    for slug, *_ in SECTIONS:
        for card in parse_cards(fetch(f"all/{slug}.zh-CN.md")):
            zh_by_gif[card["gif"]] = card

    records = []
    video_index = {}
    for sec in SECTIONS:
        slug = sec[0]
        for card in parse_cards(fetch(f"all/{slug}.md")):
            rec = build_record(card, zh_by_gif.get(card["gif"]), sec)
            if sec[4] == "video":
                video_index.setdefault(norm_title(rec["title_original"]), []).append(rec)
            records.append(rec)

    # Merge any project appearing in both works and video demos: keep the work record,
    # carry over the video-demo preview/post link, drop the duplicate video record.
    drop_ids = set()
    for rec in records:
        if rec["_record_type"] != "works":
            continue
        key = norm_title(rec["title_original"])
        for v in video_index.get(key, []):
            if (rec["author_handle"] and rec["author_handle"] == v["author_handle"]) or \
               (rec["demo_url"] and rec["demo_url"] == v["demo_url"]) or \
               (rec["repo_url"] and rec["repo_url"] == v["repo_url"]):
                rec["preview_url"] = v["image_url"]
                if not rec["demo_url"]:
                    rec["demo_url"] = v["demo_url"]
                drop_ids.add(v["external_id"])

    records = [r for r in records if r["external_id"] not in drop_ids]
    for r in records:
        r.pop("_record_type", None)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    from collections import Counter
    with_img = sum(1 for r in records if r["image_url"])
    print(f"wrote {len(records)} records to {OUT}; merged {len(drop_ids)}; with image_url {with_img}")
    print("by category:", dict(Counter(r["category"] for r in records)))
    print("by sub_genre:", dict(Counter(r["sub_genre"] for r in records)))


if __name__ == "__main__":
    main()
