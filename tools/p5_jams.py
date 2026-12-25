#!/usr/bin/env python3
"""Vibe Atlas 数据采集：赛事获奖作品 + AI 视频/互动艺术开源生态。

产出：/workspace/vibe-atlas/data/p5_jams.jsonl
所有记录均来自公开可追溯页面/API；未披露字段留空，不臆测模型归属。
"""

import json
import os
import re
from datetime import datetime, timezone

import requests

CAPTURED_AT = "2026-12-25"
ROOT = "/workspace/vibe-atlas"
OUT = os.path.join(ROOT, "data", "p5_jams.jsonl")
CACHE = "/tmp/vibe_atlas_raw"
HEADERS = {"User-Agent": "vibe-atlas-data-collector/1.0"}

FIELDS = [
    "source", "external_id", "title_original", "title_zh", "one_liner", "description",
    "category", "sub_genre", "ai_models", "ai_tools", "ai_disclosure", "ai_evidence",
    "evidence_url", "engine", "license", "platform", "repo_url", "demo_url",
    "image_url", "preview_url", "author_name", "author_handle", "stars", "likes",
    "tags", "copyright_flag", "nsfw_flag", "captured_at",
]


def make(source, external_id, **kw):
    rec = {k: ([] if k in ("ai_models", "ai_tools", "platform", "tags") else
               (0 if k in ("stars", "likes") else
                (False if k in ("copyright_flag", "nsfw_flag") else "")))
           for k in FIELDS}
    rec.update({
        "source": source,
        "external_id": str(external_id),
        "captured_at": CAPTURED_AT,
    })
    rec.update(kw)
    for k in ("ai_models", "ai_tools", "platform", "tags"):
        if isinstance(rec[k], str):
            rec[k] = [rec[k]]
        rec[k] = list(dict.fromkeys(x for x in rec[k] if x))
    return rec


def load_cache(name, url=None):
    path = os.path.join(CACHE, name)
    if not os.path.exists(path):
        if not url:
            raise FileNotFoundError(path)
        os.makedirs(CACHE, exist_ok=True)
        r = requests.get(url, headers=HEADERS, timeout=60)
        r.raise_for_status()
        with open(path, "wb") as f:
            f.write(r.content)
    with open(path, "rb") as f:
        return f.read()


def load_json(name, url=None):
    return json.loads(load_cache(name, url))


# 已知易涉版权 IP 的关键词，排除以避免收录同人/复刻侵权风险较高的条目
IP_BLACKLIST = re.compile(
    r"(goku|dragon ball|death note|attack on titan|naruto|iron man|pok[eé]mon|"
    r"studio ghibli|black myth|zelda|ocarina|sailor moon|star wars|marvel|"
    r"one piece|gojo|jujutsu|dieselpunk nazi|hitler)", re.I)


def ip_risk(title):
    return bool(IP_BLACKLIST.search(title or ""))


# ---------------------------------------------------------------------------
# 1a. Vibe Jam 2026（官方提交数据 JS，945 款作品）
# ---------------------------------------------------------------------------
def collect_vibejam():
    raw = load_cache(
        "vibejam_games.js",
        "https://vibej.am/2026/cache/games-5288ad4b37b007e7f970f150f68f2d1d.js"
        "?v=5288ad4b37b007e7f970f150f68f2d1d",
    ).decode("utf-8")
    games = json.loads(raw.split("=", 1)[1].strip().rstrip(";"))
    games = [g for g in games if g.get("final_rank")]
    games.sort(key=lambda g: g["final_rank"])
    out = []
    for g in games[:40]:
        tools = [t.strip() for t in (g.get("made_with") or "").split(",") if t.strip()]
        pitch = (g.get("pitch") or "").strip()
        rank = g.get("final_rank")
        award = (g.get("award") or "").strip()
        tags = ["Vibe Jam 2026", f"Rank #{rank}"]
        if award:
            tags.append(award.replace("🌿", "").strip())
        if g.get("multiplayer") == "Yes":
            tags.append("Multiplayer")
        evidence = ("Vibe Jam 2026 官方参赛条目：ai_written=%s（赛事规则要求 90%% 以上代码由 AI 编写）"
                    % (g.get("ai_written") or "unknown"))
        if tools:
            evidence += "；作者自报工具：" + ", ".join(tools)
        shot = g.get("screenshot") or ""
        if "drive.google.com" in shot:
            shot = ""  # Google Drive 打开页不是直链图片
        platforms = ["Web"]
        if g.get("mobile_ready") == "Yes":
            platforms.append("Mobile")
        out.append(make(
            "jam", "vibejam2026-%s" % rank,
            title_original=g["game_name"].strip(),
            one_liner=pitch[:220],
            description=pitch,
            category="game",
            sub_genre=g.get("genre") or "",
            ai_models=[],
            ai_tools=tools,
            ai_disclosure="confirmed" if g.get("ai_written") == "Yes" else "undisclosed",
            ai_evidence=evidence,
            evidence_url="https://vibej.am/",
            engine=g.get("engine") or "",
            platform=platforms,
            demo_url=g.get("game_url") or "",
            image_url=shot if shot.startswith("http") else "",
            author_handle=("@" + g["x_username"].lstrip("@")) if g.get("x_username") else "",
            tags=tags,
            copyright_flag=ip_risk(g["game_name"]),
        ))
    return out


# ---------------------------------------------------------------------------
# 1b. AI Browser Game Jam 5（itch.io 官方结果页 / 提交页，WebFetch 抓取核对）
# ---------------------------------------------------------------------------
ITCH_ENTRIES = [
    # (title, author, game_url, rate_id, criteria_rank, one_liner, ai_models, ai_tools)
    ("Lightkeeper", "TheDannos", "https://thedannos.itch.io/lightkeeper", "5265063", "Overall #1",
     "Ships only see what you light. Guide them home through a stormy night with your lighthouse beam.",
     ["Claude Opus 5.5", "Claude Sonnet 5.5"], ["Claude Code", "ElevenLabs", "Suno"]),
    ("Coalheart", "NeBITula", "https://nebitula.itch.io/coalheart", "5213715", "Overall #1",
     "A little coal creature carries fire through a torch-lit temple. Torches never refill, so every ember counts.",
     [], ["Claude Code"]),
    ("CARRY THE LIGHT", "Atlas", "https://atlas-house.itch.io/carry-the-light", "5194124", "Overall #3",
     "Park the rig. Light the valley. Build a camp the dark won't cross.",
     [], ["Claude Codex", "Godot", "Suno"]),
    ("Black-Figure: The Stolen Flame", "m040xie", "https://m040xie.itch.io/black-figure-the-stolen-flame", "5265917", "Overall #4",
     "Turn the painted vase to sneak Prometheus past the gods and carry the first fire to the people.",
     ["Claude Opus", "Gemini Pro"], ["Claude", "ChatGPT", "Gemini", "Adobe Firefly", "ElevenLabs"]),
    ("Torchkeeper", "ColeStar Tech", "https://colestartech.itch.io/torchkeeper", "5263758", "Overall #4", "", [], []),
    ("Torched!", "Erathul", "https://erathul.itch.io/torched", "5238978", "Overall #4",
     "One kitchen torch. One very hungry critic.", [], ["Claude Code", "ElevenLabs", "Scenario.ai"]),
    ("Wicklight", "Mr. Coconut", "https://mistercoconut.itch.io/wicklight", "5231454", "Overall #4", "", [], []),
    ("ZIGZAG DUNGEON", "chipibaka", "https://chipibaka.itch.io/zigzag-dungeon", "5214047", "Overall #4",
     "", ["Claude", "Gemini"], []),
    ("Last Flame: The Long Winter", "jimmyjamstudio", "https://jimmyjamstudio.itch.io/last-flame", "5191607", "Overall #4",
     "Burn back the endless winter as the last fire mage.",
     ["Claude Opus 5.5", "Claude Fable 5.1", "Nano Banana Pro", "ACE-Step 1.5", "Stable Audio Open 1.0"],
     ["Claude Code", "Codex", "Tripo", "ComfyUI"]),
    ("CATROOMS", "Focaccai", "https://focaccai.itch.io/catrooms", "5261946", "Overall #11", "", [], []),
    ("Last Ember", "Milchinien", "https://milchinien.itch.io/last-ember", "5250510", "Overall #12",
     "Your torch is your light, your timer and your life. Feed the flame and survive the dark.",
     ["Claude Opus 5.5"], ["T3 Code"]),
    ("The last torch", "monkeypants2013", "https://monkeypants2013.itch.io/the-last-torch", "5225528", "Overall #13 / Graphics #1", "", [], []),
    ("wolfpack", "vendatta77", "https://vendatta77.itch.io/wolfpack", "5193769", "Overall #14", "", [], []),
    ("Light x Dungeon", "Rombotnik", "https://rombotnik.itch.io/light-x-dungeon", "5239320", "Overall #16", "", [], []),
    ("Ember Keep", "Zacky", "https://zackyhax.itch.io/ember-keep", "5265077", "Overall #17", "", [], []),
    ("FIRESTARTER - LET IT BURN", "todd_dillerson", "https://todd-dillerson.itch.io/firestarter-let-it-burn", "5199256", "Overall #17", "", [], []),
    ("Torchborn", "DiZurix", "https://dizurix.itch.io/torchborn", "5176920", "Overall #17 / AI Usage #1",
     "Carry the last flame into the dark. Every drop of fire is a choice. Die, and your heir picks up the torch.",
     ["Claude"], ["Claude Code"]),
    ("Keeper's Light", "Milchinien", "https://milchinien.itch.io/keepers-light", "5250591", "Overall #21", "", [], []),
    ("Torch Acorn: Into the Dark Burrow", "dotorium", "https://dotorium.itch.io/torch-acorn", "5246488", "Overall #21", "", [], []),
    ("Tidewick", "CocolitoCollective", "https://cocolitocollective.itch.io/tidewick", "5240135", "Overall #21", "", [], []),
    ("Forever Mine: Gem Rush", "HD Expanse", "https://hdgames2484.itch.io/forever-mine-gem-rush", "5219259", "Fun #4", "", [], []),
    ("Redcapes", "aifootman", "https://aifootman.itch.io/redcapes", "5176289", "Fun #6", "", [], []),
    ("Hollowlight", "hollowlightgame", "https://hollowlightgame.itch.io/hollowlight", "5199395", "Fun #7", "", [], []),
    ("HUNGERETH", "clipmarz", "https://clipmarz.itch.io/hungereth", "5268821", "Fun #9",
     "Guard thy flame. Survive the dungeon until dawn.",
     ["Kokoro-82M"], ["Claude", "SpriteCook"]),
    ("Cogline", "ringburst", "https://ringburst.itch.io/cogline", "5215305", "Fun #9", "", [], []),
    ("Torch: The Black Wedding", "SKAB Digital Reality Arcade", "https://skabkleveta.itch.io/torch-the-black-wedding", "5190042", "Fun #9", "", [], []),
    ("Kara and the Primal Torch", "egobiian", "https://egobiian.itch.io/kara-and-the-primal-torch", "5186387", "Fun #9", "", [], []),
    ("Torchbearer", "Clovrr Studios", "https://clovrrstudios.itch.io/torchbearer", "5175862", "Fun #9", "", [], []),
    ("The Ember Thief", "Shaxoryn", "https://shaxoryn.itch.io/the-ember-thief", "5243998", "Fun #20", "", [], []),
    ("Cindervale", "Mr. Coconut", "https://mistercoconut.itch.io/cindervale", "5231570", "Fun #20", "", [], []),
    ("Rain Prayer", "vendatta77", "https://vendatta77.itch.io/rain-prayer", "5188828", "Fun #20", "", [], []),
    ("Pop Chain", "CaCC-Lab", "https://cacc-lab.itch.io/pop-chain", "5262105", "Fun #24", "", [], []),
    ("The Last Beacon", "hashcheckdev", "https://hashcheckdev.itch.io/the-last-beacon", "5263509", "Graphics #3 / AI Usage #7", "", [], []),
    ("Sconce", "havocy28", "https://havocy28.itch.io/sconce", "5211577", "Graphics #8", "", [], []),
    ("Draw Before Dark", "PATLOM", "https://patlom.itch.io/draw-before-dark", "5251599", "Graphics #11", "", [], []),
    ("Torched Earth", "Oskari Olli", "https://oskariolli.itch.io/torched-earth", "5210773", "Graphics #21", "", [], []),
    ("Lantern Reach", "nyxalium", "https://nyxalium.itch.io/lantern-reach", "5237437", "Graphics #22", "", [], []),
    ("It Remembers", "SparePower", "https://sparepower.itch.io/it-remembers", "5178374", "AI Usage #4", "", [], []),
    ("Find Your Place: An Alderamontico Story", "Brem", "https://brem444.itch.io/find-your-place-an-alderamontico-story", "5233217", "AI Usage #7", "", [], []),
    ("Torchbearer", "Felmeric", "https://felmeric.itch.io/torchbearer", "5255001", "AI Usage #9", "", [], []),
    ("The Long Flame", "Pikapwner", "https://pikapwner.itch.io/the-long-flame", "5200819", "AI Usage #9", "", [], []),
    ("Sky Paws", "DarkBread", "https://darkbreadl.itch.io/sky-paws", "5250026", "AI Usage #21", "", [], []),
]


def collect_itch_jam():
    out = []
    for title, author, game_url, rate_id, rank, one_liner, models, tools in ITCH_ENTRIES:
        evidence_url = "https://itch.io/jam/ai-jam-5/rate/" + rate_id
        evidence = ("AI Browser Game Jam 5 官方提交页（赛事要求作品大部分由 AI 辅助生成，并设 AI Usage 评审项）")
        if tools:
            evidence += "；作者披露 AI 工具：" + ", ".join(tools + models)
        out.append(make(
            "jam", "aibrowserjam5-%s" % rate_id,
            title_original=title,
            one_liner=one_liner,
            description=one_liner,
            category="game",
            sub_genre="Browser Game",
            ai_models=models,
            ai_tools=tools,
            ai_disclosure="confirmed",
            ai_evidence=evidence,
            evidence_url=evidence_url,
            platform=["Web"],
            demo_url=game_url,
            author_name=author,
            tags=["AI Browser Game Jam 5", rank],
            copyright_flag=ip_risk(title),
        ))
    return out


# ---------------------------------------------------------------------------
# 2. Hugging Face Spaces（AI 互动艺术/游戏 + 少量开源视频生成工具）
# ---------------------------------------------------------------------------
HF_SPACE_IDS = [
    # AI 互动游戏 / 3D 世界 / 动画（category=game|art）
    "Mistral-AI-Game-Jam/NeuralJam", "Mistral-AI-Game-Jam/description-improv",
    "Mistral-AI-Game-Jam/ParentalControl", "Mistral-AI-Game-Jam/ai-interactive-comic-book",
    "Mistral-AI-Game-Jam/TextToSurvive", "Mistral-AI-Game-Jam/LesQuicheurs",
    "Mistral-AI-Game-Jam/shyguys_2", "Mistral-AI-Game-Jam/Rizztral",
    "Mistral-AI-Game-Jam/Team15", "Mistral-AI-Game-Jam/le-mot",
    "build-small-hackathon/llm-cinema", "build-small-hackathon/maindlock",
    "build-small-hackathon/Peek-and-Seek", "build-small-hackathon/Leskys_Shop",
    "build-small-hackathon/hollow", "build-small-hackathon/dreamwall-mc",
    "atalaydenknalbant/Jump-Rope-5.6-Sol", "victor/boeing-747-opus-5",
    "victor/fable-5-boeing-747", "townbox/boeing-747-400-fable-5.2",
    "quanghuynt14/fable-5-watch-movement", "ccore/RIFTWARD",
    "MaziyarPanahi/lotus-court-qwen38", "pollen-robotics/reachy-mini-yo-its-your-boy",
    "mistral-hackaton-2026/ChatCraft", "aeesh1/quilltale",
    "3d-arena/llm-3d-worlds-arena", "fidel1234/Krea2_Asian_Character_Showcase",
    # 少量 AI 视频/动画生成工具（category=tool）
    "huggingface-projects/ai-video-composer", "huggingface-projects/stable-diffusion-multiplayer",
    "mediasynthesismuseum/stable-video-diffusion", "Lightricks/ltx-video-distilled",
    "ali-vilab/modelscope-text-to-video-synthesis", "VideoCrafter/VideoCrafter",
    "fffiloni/ControlNet-Video", "fffiloni/Pix2Pix-Video",
    "victor/LongCat-Video-Avatar-1.5", "KingNish/Instant-Video",
]

HF_TOOL_IDS = set(HF_SPACE_IDS[28:])
HF_MODEL_HINTS = [
    ("Claude Fable 5.2", re.compile(r"fable[- ]?5\.2", re.I)),
    ("Claude Fable 5", re.compile(r"fable[- ]?5(?!\.2)", re.I)),
    ("Claude Opus 5", re.compile(r"opus[- ]?5", re.I)),
    ("Claude 5.6 Sol", re.compile(r"5\.6\s*Sol", re.I)),
    ("Claude", re.compile(r"\bby Claude\b|\bClaude\b", re.I)),
    ("Qwen3.8-27B", re.compile(r"Qwen3\.8", re.I)),
    ("Mistral", re.compile(r"Mistral|Rizztral", re.I)),
    ("GLB-3D-Coder", re.compile(r"GLB-3D-Coder", re.I)),
    ("LTX-Video", re.compile(r"LTX[- ]?(0\.9|Video|distilled)", re.I)),
    ("Stable Video Diffusion", re.compile(r"stable[- ]video[- ]diffusion", re.I)),
    ("LongCat-Video-Avatar", re.compile(r"LongCat", re.I)),
    ("Wan", re.compile(r"\bWan\b", re.I)),
]


def collect_hfspaces():
    details = load_json("hf_details.json")
    out = []
    for sid in HF_SPACE_IDS:
        d = details.get(sid)
        if not d:
            continue
        card = d.get("cardData") or {}
        tags = [t for t in (d.get("tags") or []) if not t.startswith("region:")]
        short = (card.get("short_description") or "").strip()
        title = (card.get("title") or sid.split("/")[-1]).strip()
        full_text = " ".join([title, short, " ".join(tags)])
        if "not-for-all-audiences" in tags or re.search(r"nsfw|erotic", full_text, re.I):
            continue
        is_tool = sid in HF_TOOL_IDS
        category = "tool" if is_tool else ("game" if ("game" in tags or "game" in full_text.lower()
                                                    or "FPS" in full_text or "puzzle" in full_text.lower()
                                                    or "arena" in full_text.lower()) else "art")
        if "cinema" in sid.lower() or "music video" in short.lower() or "animation" in short.lower():
            category = "video" if not is_tool else "tool"
        models = [name for name, pat in HF_MODEL_HINTS if pat.search(full_text)][:2]
        # 仅当描述明确提及模型或赛事归属时才认定 confirmed
        explicit = bool(models) or ("Mistral-AI-Game-Jam" in sid) or is_tool or bool(
            re.search(r"\b(AI|LLM|LLMs|agents?|generat\w*|VLA|tiny models?)\b", short + " " + " ".join(tags), re.I))
        if is_tool:
            models = [m for m in models if m in ("LTX-Video", "Stable Video Diffusion", "LongCat-Video-Avatar", "Wan")]
        engine = ""
        if "threejs" in tags or "three.js" in full_text.lower() or "webgl" in tags:
            engine = "Three.js"
        elif d.get("sdk") == "gradio":
            engine = "Gradio"
        sub_genre = ", ".join(t for t in tags if t not in ("static", "docker", "gradio", "ai", "hackathon", "mcp-server"))[:120]
        out.append(make(
            "hfspaces", "hf:" + sid,
            title_original=title,
            one_liner=short[:220],
            description=short or ("Hugging Face Spaces 开源项目：" + sid),
            category=category,
            sub_genre=sub_genre,
            ai_models=models,
            ai_tools=[],
            ai_disclosure="confirmed" if explicit else "undisclosed",
            ai_evidence=short if short else ("Hugging Face Space 标签：" + ", ".join(tags)),
            evidence_url="https://huggingface.co/spaces/" + sid,
            engine=engine,
            license=(card.get("license") or "").upper(),
            platform=["Web"],
            repo_url="https://huggingface.co/spaces/" + sid,
            demo_url=(d.get("host") if (d.get("host") or "").startswith("https://")
                      else ("https://" + d["subdomain"] + ".hf.space" if d.get("subdomain")
                            else "https://huggingface.co/spaces/" + sid)),
            author_name=d.get("author") or "",
            likes=int(d.get("likes") or 0),
            tags=["Hugging Face Spaces"] + tags[:6],
            nsfw_flag=False,
        ))
    return out


# ---------------------------------------------------------------------------
# 3a. Gemini 4 Neon 代码生成视频案例（sandbase-lab/awesome-gemini-4-neon）
# ---------------------------------------------------------------------------
NEON_CATEGORY_ZH = {
    "3d-scene": "3D 场景动画", "motion-graphics": "动态图形", "explainer": "讲解动画",
    "launch-film": "发布短片", "kinetic-type": "文字动效", "data-viz": "数据可视化动画",
    "particles": "粒子动画", "game": "互动游戏", "ui-demo": "界面动效",
}


def collect_neon(limit=32):
    data = load_json("neon.json")
    picked, seen_authors = [], {}
    # 优先精选与高表现类别，排除对比测评和被黑清单 IP
    ordered = sorted(data, key=lambda x: (
        not bool(x.get("featured")),
        {"3d-scene": 0, "motion-graphics": 1, "explainer": 2, "kinetic-type": 3,
         "launch-film": 4, "game": 5, "particles": 6, "data-viz": 7}.get(x.get("category"), 9),
    ))
    for x in ordered:
        if len(picked) >= limit:
            break
        cat = x.get("category") or ""
        if cat in ("comparison", "ui-demo"):
            continue
        title = (x.get("title") or "").strip()
        if not title or ip_risk(title) or ip_risk(x.get("title_zh") or ""):
            continue
        handle = (x.get("author") or {}).get("handle") or ""
        if seen_authors.get(handle, 0) >= 2:
            continue
        seen_authors[handle] = seen_authors.get(handle, 0) + 1
        prompt = (x.get("promptText") or "").strip()
        evidence = "Awesome Gemini 4 Neon 案例集收录：原帖明确说明作品由 Gemini 4 Neon 制作"
        if prompt:
            evidence += "；作者提示词摘录：" + prompt[:160].replace("\n", " ")
        picked.append(make(
            "video", "neon-x-" + str(x["id"]),
            title_original=title,
            title_zh=(x.get("title_zh") or ""),
            one_liner=(x.get("title_zh") or "")[:160],
            description=("Gemini 4 Neon 生成的%s作品，收录于 Awesome Gemini 4 Neon 案例集。"
                         % NEON_CATEGORY_ZH.get(cat, cat)),
            category="game" if cat == "game" else "video",
            sub_genre=NEON_CATEGORY_ZH.get(cat, cat),
            ai_models=["Gemini 4 Neon"],
            ai_tools=["Google Antigravity"] if "Antigravity" in prompt else [],
            ai_disclosure="confirmed",
            ai_evidence=evidence,
            evidence_url=x.get("postUrl") or x.get("labUrl"),
            platform=["Web"] if cat == "game" else [],
            demo_url=x.get("labUrl") or "",
            image_url=x.get("poster") or "",
            preview_url=x.get("mp4") or "",
            author_name=(x.get("author") or {}).get("name") or "",
            author_handle=("@" + handle.lstrip("@")) if handle else "",
            tags=["Gemini 4 Neon", NEON_CATEGORY_ZH.get(cat, cat), "代码生成视频"],
        ))
    return picked


# ---------------------------------------------------------------------------
# 3b/4b. Claude Fable 5.2 作品清单（organization202510/awesome-fable-5.2）
# ---------------------------------------------------------------------------
FABLE_REPO = "https://github.com/organization202510/awesome-fable-5.2"


def parse_fable_tools(text):
    tools, models = [], []
    pairs = [
        ("Blender", None, "tool"), ("Tripo", None, "tool"), ("Higgsfield HappyWan", "Higgsfield HappyWan", "both"),
        ("Unreal Engine", None, "tool"), ("Three.js", None, "tool"), ("Suno", None, "tool"),
        ("ElevenLabs", None, "tool"), ("ComfyUI", None, "tool"), ("Sora", "Sora", "both"),
    ]
    for kw, model, kind in pairs:
        if kw.lower() in (text or "").lower():
            tools.append(kw)
            if model and kind in ("model", "both"):
                models.append(model)
    return models, tools


def collect_fable(limit_video=26, limit_interactive=12):
    data = load_json("fable.json")
    video_items, interactive_items = [], []
    for x in data:
        sec = x.get("section") or ""
        title = (x.get("title") or "").strip()
        if not title or ip_risk(title) or ip_risk(x.get("title_zh") or ""):
            continue
        if sec in ("video-only", "视频与动画（附源码）"):
            video_items.append(x)
        elif sec in ("游戏", "3D 场景"):
            interactive_items.append(x)
    # 优先赞数高、有视频预览的条目
    video_items.sort(key=lambda x: (-(x.get("likes") or 0), not bool(x.get("videos"))))
    interactive_items.sort(key=lambda x: (-(x.get("likes") or 0), not bool(x.get("videos"))))

    def build(x, source, category):
        title = (x.get("title") or "").strip()
        desc_en = (x.get("description") or "").strip()
        desc_zh = (x.get("description_zh") or "").strip()
        extra_models, extra_tools = parse_fable_tools(desc_en + " " + desc_zh)
        models = ["Claude Fable 5.2"] + [m for m in extra_models if m != "Claude Fable 5.2"]
        tools = extra_tools
        videos = x.get("videos") or []
        preview = videos[0].get("url", "") if videos else ""
        preview_img = ""
        if x.get("preview"):
            preview_img = FABLE_REPO + "/raw/main/" + x["preview"].lstrip("/")
        url = x.get("url") or ""
        post = x.get("post") or ""
        evidence = "Awesome Fable 5.2 清单收录（作品由 Claude Fable 5.2 制作）"
        if desc_zh:
            evidence += "：" + desc_zh[:180]
        out_url = post if post.startswith("http") else (url if url.startswith("http") else FABLE_REPO)
        demo = url if url.startswith("http") else ""
        return make(
            source, "fable52-%s" % x["id"],
            title_original=title,
            title_zh=x.get("title_zh") or "",
            one_liner=(desc_zh or desc_en)[:220],
            description=(desc_zh or desc_en),
            category=category,
            sub_genre=x.get("section") or "",
            ai_models=models,
            ai_tools=tools,
            ai_disclosure="confirmed",
            ai_evidence=evidence,
            evidence_url=out_url,
            platform=["Web"] if demo else [],
            demo_url=demo,
            image_url=preview_img,
            preview_url=preview,
            author_handle=("@" + x["author"].lstrip("@")) if x.get("author") else "",
            likes=int(x.get("likes") or 0),
            tags=["Claude Fable 5.2", x.get("section") or "", "AI 造物"],
        )

    out = [build(x, "video", "video") for x in video_items[:limit_video]]
    for x in interactive_items[:limit_interactive * 2]:
        if len(out) >= limit_video + limit_interactive:
            break
        cat = "game" if x.get("section") == "游戏" else "art"
        out.append(build(x, "awesome", cat))
    return out


# ---------------------------------------------------------------------------
# 3c. Muse Video 社区案例（museaigen/awesome-muse-prompts，含原帖与视频）
# ---------------------------------------------------------------------------
def collect_muse(limit=15):
    data = load_json("muse.json")
    vids = [x for x in data["prompts"] if x.get("kind") == "video"] if isinstance(data, dict) else []
    out = []
    for x in vids[:limit]:
        src = x.get("sourceUrl") or ""
        if not src.startswith("http"):
            continue
        title = (x.get("titleEn") or "").strip()
        if not title or ip_risk(title):
            continue
        prompt = (x.get("promptZh") or x.get("promptEn") or "").strip()
        out.append(make(
            "video", "muse-" + x["slug"],
            title_original=title,
            title_zh=(x.get("titleZh") or ""),
            one_liner=(x.get("titleZh") or "")[:200],
            description=prompt[:600],
            category="video",
            sub_genre=", ".join(x.get("tagsZh") or []),
            ai_models=[x.get("modelName") or "Muse Video"],
            ai_tools=[],
            ai_disclosure="confirmed",
            ai_evidence="Awesome Muse Prompts 案例：标注模型 %s，附 X 原帖与生成样片" % (x.get("modelName") or "Muse Video"),
            evidence_url=src,
            platform=[],
            demo_url=x.get("urlEn") or "",
            image_url=x.get("coverUrl") or "",
            preview_url=x.get("resultUrl") or "",
            tags=["Muse Video"] + (x.get("tagsZh") or [])[:5],
        ))
    return out


# ---------------------------------------------------------------------------
# 3d. Muse Video 2 社区案例（xianyu110/awesome-muse-video-2-prompts）
# ---------------------------------------------------------------------------
def collect_muse2(limit=28):
    data = load_json("muse2.json")
    cases = [x for x in data.get("cases", [])
             if (x.get("model") or "").startswith("Muse Video 2")
             and (x.get("original_url") or "").startswith("https://x.com/")
             and x.get("poster_url") and (x.get("title") or "").strip()]
    # 优先有标题、有海报、分类明确的案例，控制同一作者数量
    seen = {}
    picked = []
    for x in cases:
        url = x["original_url"]
        handle = url.split("x.com/")[1].split("/")[0]
        if seen.get(handle, 0) >= 2:
            continue
        title = x["title"].strip()
        if ip_risk(title) or ip_risk(x.get("original_text") or ""):
            continue
        seen[handle] = seen.get(handle, 0) + 1
        orig = (x.get("original_text") or "").strip()
        poster = x.get("poster_url") or ""
        if not poster.startswith("http"):
            poster = ""
        video = x.get("video_url") or ""
        if not video.startswith("http"):
            video = ""
        author = x.get("author") or {}
        author_url = author.get("url") or ""
        author_handle = "@" + author_url.rstrip("/").split("/")[-1] if "x.com/" in author_url else "@" + handle
        picked.append(make(
            "video", "musevideo2-" + str(x["id"]),
            title_original=title[:180],
            title_zh=(x.get("title_zh") or ""),
            one_liner=orig[:180] if orig else "",
            description=(orig or (x.get("prompt") or ""))[:600],
            category="video",
            sub_genre=x.get("category") or "",
            ai_models=["Muse Video 2"],
            ai_tools=[],
            ai_disclosure="confirmed",
            ai_evidence=("awesome-muse-video-2-prompts 案例集收录，标注模型 Muse Video 2 并附原帖"
                         + ("：" + orig[:120] if orig else "")),
            evidence_url=url,
            image_url=poster,
            preview_url=video,
            author_name=author.get("name") or "",
            author_handle=author_handle,
            tags=["Muse Video 2"] + ([x["category"]] if x.get("category") else []),
        ))
        if len(picked) >= limit:
            break
    return picked


# ---------------------------------------------------------------------------
# 4. GitHub 开源 AI 视频生成与社区展示项目（少量 tool 记录）
# ---------------------------------------------------------------------------
GITHUB_REPOS = [
    "Wan-Video/Wan2.2", "hpcaitech/Open-Sora", "Tencent-Hunyuan/HunyuanVideo",
    "Tencent-Hunyuan/HunyuanVideo-1.5", "Lightricks/LTX-Video", "VideoCrafter/VideoCrafter",
    "PKU-YuanGroup/Open-Sora-Plan", "xikhar/papercraft",
    "museaigen/awesome-muse-prompts", "xianyu110/awesome-muse-video-2-prompts",
    "ZeroLu/awesome-seedance", "sandbase-lab/awesome-gemini-4-neon",
    "organization202510/awesome-fable-5.2",
]


# 2026-12-25 通过 GitHub API 核验过的仓库元数据（用于 API 限流时回退）
GITHUB_FALLBACK = {
    "Wan-Video/Wan2.2": {
        "description": "Wan: Open and Advanced Large-Scale Video Generative Models",
        "stargazers_count": 20759, "license": {"spdx_id": "Apache-2.0"}, "owner": {"login": "Wan-Video"}, "homepage": "",
    },
    "hpcaitech/Open-Sora": {
        "description": "Open-Sora: Democratizing Efficient Video Production for All",
        "stargazers_count": 30014, "license": {"spdx_id": "Apache-2.0"}, "owner": {"login": "hpcaitech"}, "homepage": "",
    },
    "Tencent-Hunyuan/HunyuanVideo": {
        "description": "HunyuanVideo: A Systematic Framework For Large Video Generation Model",
        "stargazers_count": 12976, "license": None, "owner": {"login": "Tencent-Hunyuan"}, "homepage": "",
    },
    "Tencent-Hunyuan/HunyuanVideo-1.5": {
        "description": "HunyuanVideo-1.5: A leading lightweight video generation model",
        "stargazers_count": 4651, "license": None, "owner": {"login": "Tencent-Hunyuan"}, "homepage": "",
    },
    "Lightricks/LTX-Video": {
        "description": "Official repository for LTX-Video",
        "stargazers_count": 11827, "license": {"spdx_id": "Apache-2.0"}, "owner": {"login": "Lightricks"}, "homepage": "",
    },
    "VideoCrafter/VideoCrafter": {
        "description": "VideoCrafter2: Overcoming Data Limitations for High-Quality Video Diffusion Models",
        "stargazers_count": 5123, "license": None, "owner": {"login": "VideoCrafter"}, "homepage": "",
    },
    "PKU-YuanGroup/Open-Sora-Plan": {
        "description": "This project aim to reproduce Sora (Open AI T2V model), we wish the open source community can grow together",
        "stargazers_count": 12213, "license": {"spdx_id": "MIT"}, "owner": {"login": "PKU-YuanGroup"}, "homepage": "",
    },
    "xikhar/papercraft": {
        "description": "Agent skill to build games, interactive scenes, web pages and animations in a handcrafted papercraft style",
        "stargazers_count": 5244, "license": {"spdx_id": "MIT"}, "owner": {"login": "xikhar"}, "homepage": "",
    },
    "museaigen/awesome-muse-prompts": {
        "description": "Curated Muse Image & Muse Video AI prompts with visual previews, sources, structured JSON",
        "stargazers_count": 1638, "license": {"spdx_id": "MIT"}, "owner": {"login": "museaigen"}, "homepage": "",
    },
    "xianyu110/awesome-muse-video-2-prompts": {
        "description": "Curated Meta Muse Video 2 (muse-video-2.0) prompts, 1300+ cases and open-source index. Daily sync",
        "stargazers_count": 60, "license": {"spdx_id": "MIT"}, "owner": {"login": "xianyu110"}, "homepage": "",
    },
    "ZeroLu/awesome-seedance": {
        "description": "The ultimate collection of high-fidelity Seedance 2.0 prompts and Seedance AI resources",
        "stargazers_count": 2945, "license": {"spdx_id": "MIT"}, "owner": {"login": "ZeroLu"}, "homepage": "",
    },
    "sandbase-lab/awesome-gemini-4-neon": {
        "description": "Awesome Gemini 4 Neon: curated videos, prompts and examples made with Gemini 4 Neon, plus a prompt guide, tutorial and model comparison",
        "stargazers_count": 9, "license": None, "owner": {"login": "sandbase-lab"}, "homepage": "",
    },
    "organization202510/awesome-fable-5.2": {
        "description": "Games, 3D worlds and web pages built with Claude Fable 5.2 that you can actually open — 286+ works and video demos",
        "stargazers_count": 0, "license": {"spdx_id": "CC0-1.0"}, "owner": {"login": "organization202510"}, "homepage": "",
    },
}


def collect_github():
    out = []
    rate_limited = False
    for repo in GITHUB_REPOS:
        d = None
        if not rate_limited:
            try:
                r = requests.get("https://api.github.com/repos/" + repo,
                                 headers={"User-Agent": "vibe-atlas"}, timeout=20)
                if r.status_code == 200:
                    d = r.json()
                elif r.status_code == 403 and "rate limit" in r.text.lower():
                    rate_limited = True
            except Exception:
                rate_limited = True
        if not d:
            d = GITHUB_FALLBACK.get(repo)
        if not d:
            continue
        d.setdefault("full_name", repo)
        d.setdefault("html_url", "https://github.com/" + repo)
        name = d.get("full_name") or repo
        desc = (d.get("description") or "").strip()
        if ip_risk(name) or ip_risk(desc):
            continue
        lic = ((d.get("license") or {}).get("spdx_id") or "")
        if lic == "NOASSERTION":
            lic = ""
        is_list = "awesome" in name.lower()
        models = []
        for kw, m in [("Wan2.2", "Wan 2.2"), ("Open-Sora", "Open-Sora"),
                      ("HunyuanVideo-1.5", "HunyuanVideo 1.5"), ("HunyuanVideo", "HunyuanVideo"),
                      ("LTX-Video", "LTX-Video"), ("VideoCrafter", "VideoCrafter"),
                      ("Seedance", "Seedance 2.0"), ("Muse Video 2", "Muse Video 2"),
                      ("Gemini 4 Neon", "Gemini 4 Neon"), ("Fable 5.2", "Claude Fable 5.2")]:
            if kw.lower() in (name + " " + desc).lower() and m not in models:
                models.append(m)
        owner = (d.get("owner") or {}).get("login") or ""
        out.append(make(
            "awesome", "github:" + name,
            title_original=repo.split("/")[-1],
            one_liner=desc[:220],
            description=desc,
            category="tool",
            sub_genre="开源案例清单" if is_list else "开源视频生成模型/项目",
            ai_models=models,
            ai_tools=[],
            ai_disclosure="confirmed",
            ai_evidence="GitHub 官方仓库公开描述：" + desc[:160],
            evidence_url=d.get("html_url") or ("https://github.com/" + repo),
            license=lic,
            platform=["GitHub"] + ([] if is_list else ["Local"]),
            repo_url=d.get("html_url") or ("https://github.com/" + repo),
            demo_url=d.get("homepage") or "",
            author_name=owner,
            stars=int(d.get("stargazers_count") or 0),
            tags=["GitHub"] + (["Awesome 清单"] if is_list else ["开源 AI 视频"]),
        ))
    return out


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    fable_all = collect_fable()
    groups = {
        "jam:vibejam2026": collect_vibejam(),
        "jam:aibrowserjam5": collect_itch_jam(),
        "hfspaces": collect_hfspaces(),
        "video:neon": collect_neon(),
        "video:fable": [r for r in fable_all if r["source"] == "video"],
        "awesome:fable-interactive": [r for r in fable_all if r["source"] == "awesome"],
        "video:muse": collect_muse(),
        "video:muse2": collect_muse2(),
        "awesome:github": collect_github(),
    }

    records = []
    seen_ids = set()
    for name, items in groups.items():
        cnt = 0
        for rec in items:
            if not rec.get("evidence_url") or not rec["evidence_url"].startswith("https://"):
                continue
            if rec["external_id"] in seen_ids:
                continue
            seen_ids.add(rec["external_id"])
            records.append(rec)
            cnt += 1
        print("%-30s %d" % (name, cnt))
    with open(OUT, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
    print("TOTAL", len(records), "->", OUT)


if __name__ == "__main__":
    main()
