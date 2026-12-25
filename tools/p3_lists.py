#!/usr/bin/env python3
"""Collect Vibe Atlas P3 lists: aibuiltgames browser games, awesome READMEs, GitHub repos."""
import concurrent.futures
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ROOT = "/workspace/vibe-atlas"
OUT = os.path.join(ROOT, "data", "p3_lists.jsonl")
CAPTURED_AT = "2026-12-25"
AIBG = "https://aibuiltgames.com"

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}

MODELS = [
    ("Claude Fable 5.2", r"claude\s+fable\s*5\.2"),
    ("Claude Opus 4.6", r"claude\s+opus\s*4\.6"),
    ("Claude Sonnet 4.5", r"claude\s+sonnet\s*4\.5"),
    ("Claude Sonnet 4", r"claude\s+sonnet\s*4(?!\.5)"),
    ("Claude Sonnet 3.7", r"sonnet\s*3\.7|claude\s+3\.7"),
    ("Claude Sonnet 3.5", r"sonnet\s*3\.5|claude\s+3\.5"),
    ("Claude Opus", r"claude\s+opus"),
    ("Claude", r"\bclaude\b"),
    ("GPT-5.2", r"gpt[\s-]*5\.2"),
    ("GPT-5", r"gpt[\s-]*5(?!\.\d)"),
    ("GPT-4o", r"gpt[\s-]*4o"),
    ("GPT-4", r"gpt[\s-]*4(?!o|\.\d)"),
    ("GPT-6", r"gpt[\s-]*6"),
    ("ChatGPT", r"\bchatgpt\b"),
    ("OpenAI Codex", r"\bcodex\b"),
    ("Grok 4", r"grok\s*4"),
    ("Grok 3", r"grok\s*3"),
    ("Grok", r"\bgrok\b"),
    ("Gemini 3", r"gemini\s*3"),
    ("Gemini 2.5", r"gemini\s*2\.5"),
    ("Gemini", r"\bgemini\b"),
    ("DeepSeek", r"\bdeepseek\b"),
    ("Llama", r"\bllama\b"),
    ("o3", r"\bo3\b"),
    ("o4-mini", r"\bo4[\s-]*mini\b"),
    ("Kimi", r"\bkimi\b"),
    ("Qwen", r"\bqwen\b"),
]

TOOLS = [
    ("Claude Code", r"claude\s*code"),
    ("Cursor", r"\bcursor\b"),
    ("OpenAI Codex", r"\bcodex\b"),
    ("ChatGPT", r"\bchatgpt\b"),
    ("Lovable", r"\blovable\b"),
    ("v0", r"\bv0\b"),
    ("Bolt.new", r"bolt\.new|\bbolt\b"),
    ("Windsurf", r"\bwindsurf\b"),
    ("Cline", r"\bcline\b"),
    ("Replit Agent", r"replit\s*agent|\breplit\b"),
    ("GitHub Copilot", r"copilot"),
    ("gptme", r"\bgptme\b"),
    ("Antigravity", r"\bantigravity\b"),
    ("Vibes DIY", r"vibes\.diy"),
    ("Google AI Studio", r"ai\s*studio"),
    ("Aider", r"\baider\b"),
    ("Roo Code", r"roo\s*code"),
    ("Augment", r"\baugment\b"),
    ("CodeBuddy", r"codebuddy"),
    ("Fable", r"\bfable\b"),
    ("Gemini CLI", r"gemini\s*cli"),
    ("Perplexity", r"perplexity"),
    ("Midjourney", r"midjourney"),
    ("ElevenLabs", r"elevenlabs"),
    ("Suno", r"\bsuno\b"),
]

ENGINES = [
    ("Three.js", r"three\.js|threejs|\bthree\b"),
    ("HTML5 Canvas", r"html5\s*canvas|canvas\s*2d|\bcanvas\b"),
    ("Godot", r"\bgodot\b"),
    ("Unity", r"\bunity\b"),
    ("Phaser", r"\bphaser\b"),
    ("PixiJS", r"pixijs|pixi\.js|\bpixi\b"),
    ("WebGPU", r"webgpu"),
    ("Babylon.js", r"babylon"),
    ("React Three Fiber", r"react\s*three\s*fiber|@react-three/fiber|\br3f\b"),
    ("Unreal Engine", r"unreal\s*engine|\bunreal\b"),
    ("Rapier", r"\brapier\b"),
    ("cannon-es", r"cannon-es|\bcannon\b"),
    ("ThreeNative", r"threenative"),
    ("PlayCanvas", r"playcanvas"),
    ("Phaser 3", r"phaser\s*3"),
    ("GDevelop", r"gdevelop"),
    ("Defold", r"defold"),
    ("Love2D", r"love2d"),
    ("Construct", r"construct\s*3"),
    ("Matter.js", r"matter\.js"),
    ("WebGL", r"webgl"),
]

GENRE_MAP = {
    "action": "action", "adventure": "adventure", "arcade": "arcade",
    "driving": "driving", "educational": "educational", "exploration": "exploration",
    "fighting": "fighting", "other": "other", "platform": "platform",
    "puzzle": "puzzle", "racing": "racing", "shooter": "shooter",
    "simulation": "simulation", "sports": "sports", "strategy": "strategy",
    "survival": "survival",
}


def find_all(patterns, text):
    if not text:
        return []
    return [name for name, pat in patterns if re.search(pat, text, re.I)]


def clean_url(url):
    if not url:
        return ""
    url = url.strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return urljoin(AIBG, url)
    return url


def base_record(source, external_id):
    return {
        "source": source,
        "external_id": str(external_id),
        "title_original": "",
        "title_zh": "",
        "one_liner": "",
        "description": "",
        "category": "game",
        "sub_genre": "",
        "ai_models": [],
        "ai_tools": [],
        "ai_disclosure": "undisclosed",
        "ai_evidence": "",
        "evidence_url": "",
        "engine": "",
        "license": "",
        "platform": [],
        "repo_url": "",
        "demo_url": "",
        "image_url": "",
        "preview_url": "",
        "author_name": "",
        "author_handle": "",
        "stars": 0,
        "likes": 0,
        "tags": [],
        "copyright_flag": False,
        "nsfw_flag": False,
        "captured_at": CAPTURED_AT,
    }


def http_get(url, retries=3, timeout=35):
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            return r
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return None


# ---------------- Source 1: aibuiltgames.com ----------------

def parse_aibg_card(card, category):
    gid = card.get("data-game-id", "")
    if not gid:
        return None
    img = card.select_one("img.game-screenshot")
    title_a = card.select_one("h2 a")
    title = title_a.get_text(" ", strip=True) if title_a else ""
    detail_href = title_a.get("href", "") if title_a else ""
    cat_a = card.select_one("a.game-category")
    sub_genre = cat_a.get_text(" ", strip=True) if cat_a else category
    author_a = card.select_one("p.author a")
    handle = author_a.get_text(" ", strip=True) if author_a else ""
    # Paragraph description: p that isn't .author
    desc = ""
    for p in card.select(".game-info > p"):
        if "author" not in (p.get("class") or []):
            desc = p.get_text(" ", strip=True)
            break
    btn = card.select_one("button.load-game-btn")
    demo = btn.get("data-game-url", "") if btn else ""
    if not demo:
        ext = card.select_one("a.fancy-button[href^='http']")
        demo = ext.get("href", "") if ext else ""
    vote_span = card.select_one("span.vote-count")
    likes = int(vote_span.get_text(strip=True)) if vote_span and vote_span.get_text(strip=True).isdigit() else 0
    rec = base_record("aibuiltgames", "aibg-" + gid)
    rec.update({
        "title_original": title,
        "one_liner": desc,
        "description": desc,
        "category": "game",
        "sub_genre": sub_genre,
        "demo_url": clean_url(demo),
        "image_url": clean_url(img.get("src", "")) if img else "",
        "preview_url": clean_url(detail_href),
        "author_handle": handle,
        "author_name": handle.lstrip("@") if handle else "",
        "likes": likes,
        "platform": ["browser"],
        "tags": [sub_genre] if sub_genre else [],
        "evidence_url": clean_url(detail_href),
    })
    return rec


def fetch_aibg_detail(slug):
    r = http_get(f"{AIBG}/game/{slug}", retries=2, timeout=25)
    if r is None or r.status_code != 200:
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    art = soup.select_one("article.game-detail") or soup.select_one("main.game-main")
    votes = 0
    if art:
        vs = art.select_one("span.vote-count")
        if vs and vs.get_text(strip=True).isdigit():
            votes = int(vs.get_text(strip=True))
    desc_el = art.select_one(".game-description p") if art else None
    desc = desc_el.get_text(" ", strip=True) if desc_el else ""
    added = art.select_one("span.added-date") if art else None
    return {"votes": votes, "description": desc, "added": added.get_text(" ", strip=True) if added else ""}


def collect_aibuiltgames():
    r = http_get(AIBG + "/")
    if r is None:
        print("aibuiltgames homepage failed", file=sys.stderr)
        return []
    soup = BeautifulSoup(r.text, "html.parser")
    cats = []
    for a in soup.select("a.category-card[href*='/game-category/']"):
        href = a.get("href", "")
        slug = href.rstrip("/").split("/")[-1]
        if slug:
            cats.append((slug, href))
    print(f"aibuiltgames categories: {len(cats)}", flush=True)

    records = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(http_get, urljoin(AIBG, href)): slug for slug, href in cats}
        for fut in concurrent.futures.as_completed(futs):
            slug = futs[fut]
            resp = fut.result()
            if resp is None or resp.status_code != 200:
                continue
            csoup = BeautifulSoup(resp.text, "html.parser")
            for card in csoup.select("div.game-card[data-game-id]"):
                rec = parse_aibg_card(card, slug)
                if rec and rec["title_original"]:
                    records[rec["external_id"]] = rec
    print(f"aibuiltgames cards parsed: {len(records)}", flush=True)

    # Enrich with detail pages (real upvote counts, longer descriptions)
    slugs = sorted({r["preview_url"].rstrip("/").split("/")[-1] for r in records.values() if r["preview_url"]})
    detail_map = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(fetch_aibg_detail, s): s for s in slugs}
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            s = futs[fut]
            d = fut.result()
            done += 1
            if d:
                detail_map[s] = d
            if done % 50 == 0:
                print(f"  aibuiltgames details {done}/{len(slugs)}", flush=True)
    for rec in records.values():
        s = rec["preview_url"].rstrip("/").split("/")[-1]
        d = detail_map.get(s)
        if d:
            rec["likes"] = d["votes"]
            if len(d["description"]) > len(rec["description"]):
                rec["description"] = d["description"]
        # AI disclosure: the whole directory only lists AI-built games; description often names tools
        text = " ".join([rec["title_original"], rec["description"], rec["one_liner"]])
        models = find_all(MODELS, text)
        tools = find_all(TOOLS, text)
        engines = find_all(ENGINES, text)
        rec["ai_models"] = models
        rec["ai_tools"] = tools
        rec["engine"] = engines[0] if engines else ""
        rec["tags"] = list(dict.fromkeys(rec["tags"] + tools + engines))
        if models or tools or re.search(r"\bai\b|vibe[\s-]*cod|gpt|claude|grok|gemini|sonnet|llm", text, re.I):
            rec["ai_disclosure"] = "confirmed"
            rec["ai_evidence"] = rec["description"] or rec["one_liner"]
        else:
            rec["ai_disclosure"] = "partial"
            rec["ai_evidence"] = "Listed on aibuiltgames.com, a curated directory of AI-built browser games."
        platform = ["browser"]
        if re.search(r"\b(mobile|phone|android|ios)\b", text, re.I):
            platform.append("mobile")
        rec["platform"] = platform
    return list(records.values())


# ---------------- Source 2: awesome READMEs ----------------

AWESOME_SOURCES = [
    ("awesome", "lappemic-awesome-ai-built-games",
     "https://raw.githubusercontent.com/lappemic/awesome-ai-built-games/main/README.md"),
    ("awesome", "maxi-w-awesome-ai-generated-games",
     "https://raw.githubusercontent.com/maxi-w/awesome-ai-generated-games/main/README.md"),
]


def parse_awesome_md(source_key, list_id, url):
    r = http_get(url)
    if r is None or r.status_code != 200:
        print(f"awesome fetch failed: {url}", file=sys.stderr)
        return []
    lines = r.text.splitlines()
    section = ""
    sub_genre = ""
    records = []
    for line in lines:
        if line.startswith("## "):
            section = line[3:].strip()
            sub_genre = ""
        elif line.startswith("### "):
            sub_genre = line[4:].strip()
        m = re.match(r"^\s*[-*]\s+\[([^\]]+)\]\((https?://[^)]+)\)\s*(?:-\s*(.*))?$", line)
        if not m:
            continue
        title, link, desc = m.group(1).strip(), m.group(2).strip(), (m.group(3) or "").strip()
        if section in ("Directories", "Related Lists", "Contributing", "Contents"):
            continue
        if section == "Tools & Frameworks":
            category = "tool"
        else:
            category = "game"
        ei = f"{list_id}-{len(records)+1}"
        rec = base_record(source_key, ei)
        # Strip trailing "Built with ..." from description for cleaner one_liner
        built = re.search(r"Built with\s+(.+?)\.\s*$", desc)
        built_text = built.group(1) if built else ""
        clean_desc = desc[:built.start()].strip() if built else desc
        rec.update({
            "title_original": title,
            "one_liner": clean_desc,
            "description": desc,
            "category": category,
            "sub_genre": sub_genre,
            "demo_url": link if category == "game" else "",
            "repo_url": link if "github.com/" in link and category == "tool" else "",
            "platform": ["browser"] if category == "game" else [],
            "tags": [sub_genre] if sub_genre else [],
        })
        if "github.com/" in link:
            rec["repo_url"] = link
        # AI evidence from README criteria + built-with phrase
        text = desc + " " + title
        models = find_all(MODELS, text)
        tools = find_all(TOOLS, text)
        engines = find_all(ENGINES, text)
        rec["ai_models"] = models
        rec["ai_tools"] = tools
        rec["engine"] = engines[0] if engines else ""
        rec["tags"] = list(dict.fromkeys(rec["tags"] + tools + engines))
        if built_text or models or tools:
            rec["ai_disclosure"] = "confirmed"
            rec["ai_evidence"] = ("Built with " + built_text) if built_text else desc
        else:
            rec["ai_disclosure"] = "confirmed"
            rec["ai_evidence"] = "Listed in an AI-built/AI-generated games curated list whose criteria require substantially AI-written code."
        rec["evidence_url"] = url
        records.append(rec)
    return records


def collect_awesome():
    out = []
    for source_key, list_id, url in AWESOME_SOURCES:
        recs = parse_awesome_md(source_key, list_id, url)
        print(f"awesome {list_id}: {len(recs)}", flush=True)
        out.extend(recs)
    return out


# ---------------- Source 3: GitHub Search API ----------------

GH_QUERIES = [
    "topic:vibe-coding",
    "topic:ai-games",
    "topic:vibe-coding-game",
    "topic:ai-generated-games",
    "topic:vibejam",
    "vibe coded game in:name,description",
    "claude code game in:name,description",
    "'ai generated game' in:name,description",
    "topic:ai-game-generator",
    "gpt-6 game in:name,description",
    "topic:browser-game ai in:name,description,readme",
    "topic:threejs game vibe in:name,description,readme",
]

GAME_WORDS = re.compile(
    r"\b(game|games|gaming|arcade|shooter|racing|puzzle|platformer|roguelike|"
    r"rpg|fps|sandbox|simulator|jam|vibejam|playable|interactive|minigame|"
    r"visual novel|card game|chess|tetris|doom|quake|minecraft|pokemon|"
    r"browser game|webgame|3d world)\b", re.I)
AI_WORDS = re.compile(
    r"\b(ai|llm|vibe|claude|gpt|chatgpt|codex|grok|gemini|cursor|agent|"
    r"generated|generative|prompt|copilot|sonnet|deepseek|opencode|lovable)\b", re.I)
EXCLUDE_WORDS = re.compile(
    r"\b(awesome list|collection of links|curated list|job board|interview|"
    r"benchmark|dataset|paper|tutorial|course|bootcamp|resume|portfolio|"
    r"crypto|nft|trading bot|casino|slots|gambling)\b", re.I)


# Manual QA curation: repos that matched search keywords but are generic tooling,
# classic AI-algorithm games, asset generators, mods, docs, or non-game apps.
GH_EXCLUDE = set("""
4ian/GDevelop
Ahmed-Ibrahim-30/AI-Project-Chineese-checker
AleksandrHovhannisyan/Steering-Behaviors
Anonymous390/NeuroFlap
Benninator11/Ai-Playgund
CUHPVN/vibe-webgame-template
Caliel666/NRLive
CombinEC-R/Pixel-Perfect-Aligner
DevAvi404/AI-Games
DevyDhanish/Atena
Drakonian/planescape-torment-ai-voices
Erkenbend/star-battle-solver
Evonxai/evonx-mcp
FedoraV3/GrannyTAS-MelonLoader-VibeCoded
GAlbanese09/spritebrew
GOODDAYDAY/FrameRonin-MCP
GamineAI/About-GamineAI-
GamineAI/FAQ-GamineAI-
GamineAI/GamineAI
GamineAI/GamineAI-Blog
GamineAI/GamineAI-Guide
GamineAI/GamineAI-Help-Center-
GamineAI/Resources-GamineAI-
Grokitach/Cradle-Of-Nightmare-Flowers-to-You-Android-Launcher
HWG90/DiversBestFriend
IanOliverU/web-3d-game
InboraStudio/Blaze-AI-Enemy-Behavour-Unity-3D
ItsBen321/GodexCLI
Jannik99/ClevoControl
JerrySu5379/Starferry
JoshuaBragg/LastMouseLost
KaranJagtiani/Tic-Tac-Toe-AI-Web-App
KeyArgo/hermes-game-center
KnowifyLab/Understand-Anything
Leonhard-BI1XLN/figure17-subtraction-game
Liyang1145/Nacre
LlamaGenAI/llamagen
LlamaGenAI/llamagenai-openapi
Ludo-AI/ludo-cli
Ludo-AI/ludo-mcp
MarkMoHR/GetAwayFromPatrols
MokyAI/moky-create-ai-games
Nicozwy/AIGTD-Survey
PHUMWIWAT/3d-inflate
PiTrolKun/LOPATA
QSOLKCB/QSOL-NEXUS
RIMYA/AI-SnakeGame
RPG-coder/TicTacToe-Game
RoleWeaver/roleweaver
SakuyaCN/GodotX
SpicyMarinara/rpg-companion-sillytavern
StarKnightt/world-taste
SuperReshui/LeonidaInteractiveMap
Tonyha7/FemboyChanger
Tonyha7/FutaZone
TripoGrowthLab/vibe-3d-router
TripoGrowthLab/vibe-gaming-interactive-playbook
Untitled-Master/2D-Game
UpstandPlatform/OpenRive
Void8Bit/Pixel-Perfect-AI-Art-Converter
Voxelers/AIGodotVoxels
YuValeryc/Rapid-Roll-Nokia-AI
aOttf/SteeringSystem
aashrafh/UnbeatableTicTacToe
albubux/Albubux-Power
andrepucas/arrow-escape-2026
andymwat/Mancala
aniruddhadave/Udacity-AI-Nanodegree
anurag-aryan-tech/Mafia-Mediator-Dashboard
aviraldg/bgcollection
bcsamrudh/LearnQuest
bth0mp/VibeShift
buttercannfly/awesome-games
c0m4r/arkanoo
cagrikacmaz/gpt-6-astra-vs-gemini-3-8-flash
chipguyhere/CYD28-ComputerClub
chunfeng-cyber/ai-game-idea-alchemy
codershiyar/boardgame
conptetrol-commits/Cap-Historica
cth9191/sonnet-opus-astra-prompts
dada-x/pixelda
danicat/gcuk26
danthurston/BeatMyChessAI
dennyschwender/sport-video-AI-analysis
dogebi/gpt63-game
dtq1997/SteamShelf
dungduong23102009-del/Game-test-tank
ed-slopper/astra-game-dev
eiainano/AgentPlayerAchievements
ekonwang/gpt6-astra-game-dev-skills
eliautobot/my-virtual-world
ervareza/agent-skill-pixel-art
euan-forrester/ai-wisdom-2-sample
euan-forrester/ai-wisdom-3-sample
evanmarkou/light_riders_bot
fenixnix/Godot-Skills
furaul/VibeCodingGame
gary149/h3-game-sprites
genspark-ai/awesome-gpt-6.3-astra-prompts
gofastercloud/worldbuilder
gonzaroman/acornix
gunug/comfyui-h3-game-sprites
gurkanakdeniz/tic-tac-toe-alpha-beta-pruning
gymnae/docker-steam-headless-wayland
haydenschmitty/floorplan
ivala2081/vibe-game
jaibhasin/jev-flappy-bird
jayvalaki1706/gpt-6-astra-testing
jkbytesjr/Ping-Pong-game
justjoshtings/ms.pacman.ai
ling-kong-ran/AssetStudio
listar/gpt-6.3-3d-game
liyinnbw/AIGames
maxim-saplin/goal-sloc
mdennis281/osrs-cv-bot
meshy-dev/game-asset-pipeline
momakoding/momakoding-gamejam-starter-web
mordachai/art-for-daggerheart
mudasiryounas/tic-tac-toe-game-reinforcement-learning
multisynq/vibe-coding-multisynq-threejs
mykytahordia/teammates-suck
needle-mirror/com.unity.ai.planner
opengameapp/opengame-dsh
oran-h/branch-and-conquer
petrles444-source/blender-godot-game-skill
phucledien/vibe-pad
playdrop-ai/playdrop-plugin
roger-creus/astra-games
sekai-app/sekai-plugin
shamiul94/Chain-Reaction-Game-AI-Bot
siggame/Cerveau
sixjjsns/lol-chat-translator
sojongki/-Ultimate-AI-Resources-Prompts-Collection
ssumukh/Extreme-Tic-Tic-Toe-Bot
suklaasukkulayt/ai-slop-game-generator
superagent-ai/vibekit
swaggyliu/FlatWorld
teleplayai/teleplay
vibe-stack/ggez
vlvovch/scopa-ai
wangchaozhi/game-asset-style-agent
wfica/AI_for_games
winstonjay/instaserfs.eu
wz1119/Codex-Minecraft-Gameplay
xybrid-ai/xybrid
yangzhou-chaofan/awesome-gpt6-astra-game-prompts
yjg-djb/gamepay
zsturg/vibe2gml
""".split())

# AI game directories, generators, game studios and engines (not single playable games)
GH_TOOL = set("""
nexu-io/opengame
fengyiqicoder/awesome-fable-5.2
ZSeven-W/dsh-game-studio
op7418/guizang-game-skill
MartinDelophy/awesome-gpt-6-astra
tettethu/VibeGame
momozi1996/awesome-gpt-6.3-astra-games
dweam-team/world-arcade
bowen-aigame/awesome-ai-game
mixel-games/mixel-desktop
fengyiqicoder/awesome-gpt-6.3-astra
AlterLab-IEU/AlterLab_GameForge
theolundqvist/frontier-games
JackChen-me/awesome-gpt-6.3-astra-games
aigameshq/awesome-astra-games
ygx2378/awesome-fable-5-2-games
dweam-team/awesome-world-model-games
akhilm2223/unity-codex-astra-games
yldm-ai/awesome-vibe-games
chloemflowers/awesome-gpt-6.3-astra-game
Clad3815/adventure-game-ai
aaron-ywl/multi-agent-game-factory
ummydev/awesome-ai-games
AI-Terrarium/terrarium
rudra496/worldsim-ai
fengyiqicoder/awesome-opus-5.5
LeanEntropy/make-it-a-game
gamingnews5/awesome-opus-5.5-games
GoEnhanceAI/awesome-gpt-6.3-astra-videos
miharbi/game-studio-ai
AbdulHannan031/gamesmith-ai-game-generator
saturadev/satura-space
delightc123/Vibe-Coded-Games
rarelygoeshere/awesome-ai-game-platforms
hongyuanc/codex-game-studios
BeatAPI/awesome-ai-games
abagames/vibe-game-coding-testbed
JackChen-me/awesome-claude-opus-5.6-games
mcontre4/ai-games-open-source
npmiaman/game-forge
gamesbyai/catalog
dgyy/ArcadeBloom-
tanghui315/fable5-game-all
anikifoss/vibe-games-oss
HBC-Tech-coder/awesome-ai-games
yashdew3/AI-Game-Generator
ummydev/awesome-gpt-astra-6.3-games
Liedety/kids-game-generator
hyp3rclaw/awesome-ai-games-and-demos
creategames027/dilab-game-forge
Ahnaf-nub/Scrawl
MokyAI/moky-novel-to-game
MokyAI/moky-video-to-game
danieljbinns/gamesmith
jkrr188/Game-Creation-Hub
lironcoomo1979/playbench
MokyAI/moky-image-to-game
a3011336204-cmyk/roblox-ai-game-maker
gpt63games/gpt63games
vaibhav-k/gpt6-astra-gameforge
pctutu/gpt6.3-astra-game
""".split())


def github_relevant(item):
    name = item.get("name", "")
    desc = item.get("description") or ""
    topics = " ".join(item.get("topics") or [])
    text = " ".join([name, desc, topics])
    # Exclude generic tool libraries / non-game AI tooling
    if EXCLUDE_WORDS.search(text):
        return False
    if not GAME_WORDS.search(text):
        return False
    if not AI_WORDS.search(text):
        return False
    # Require explicit game creation context, not just AI + game engine/tooling
    strong = re.search(
        r"(vibe[\s-]*cod|ai[\s-]*(generated?|made|built|written|powered|game|arcade|jam)|"
        r"claude|gpt|chatgpt|codex|grok|gemini|cursor|llm|prompt|agent|"
        r"game\s+generat|generat\w+\s+game|playable|browser\s+game)", text, re.I)
    if not strong:
        return False
    # Exclude generic engines / frameworks / MCP servers that are not games
    if re.search(r"\b(mcp server|game engine|framework|starter kit|template|cli tool|sdk)\b", text, re.I) and not re.search(
            r"(vibe[\s-]*cod|generated?\s+game|made\s+with\s+ai|built\s+with\s+ai|playable|vibejam)", text, re.I):
        return False
    return True


def collect_github():
    session = requests.Session()
    session.headers.update(HEADERS)
    items = {}
    rate_notes = []
    for qi, q in enumerate(GH_QUERIES):
        url = "https://api.github.com/search/repositories"
        params = {"q": q, "sort": "stars", "order": "desc", "per_page": 100, "page": 1}
        try:
            r = session.get(url, params=params, timeout=35)
        except Exception as e:
            rate_notes.append(f"query {qi+1} error: {e}")
            continue
        rem = r.headers.get("X-RateLimit-Remaining", "?")
        limit = r.headers.get("X-RateLimit-Limit", "?")
        rate_notes.append(f"q{qi+1} limit={limit} rem={rem} status={r.status_code}")
        print(f"GitHub q{qi+1} [{q}] -> {r.status_code} rem={rem}", flush=True)
        if r.status_code == 403 or r.status_code == 429:
            reset = r.headers.get("X-RateLimit-Reset")
            now = int(time.time())
            wait = int(reset) - now + 2 if reset else 60
            if wait > 0 and wait <= 90 and qi < len(GH_QUERIES) - 1:
                print(f"  waiting {wait}s for search rate limit reset", flush=True)
                time.sleep(wait)
                continue
            break
        if r.status_code != 200:
            continue
        data = r.json()
        for it in data.get("items", []):
            if github_relevant(it):
                items[it["full_name"]] = it
        time.sleep(1.2)
    print(f"GitHub relevant unique repos: {len(items)}", flush=True)
    print("GitHub rate notes: " + "; ".join(rate_notes), flush=True)

    records = []
    for full_name, it in items.items():
        if full_name in GH_EXCLUDE:
            continue
        rec = base_record("github", f"gh-{it['id']}")
        desc = it.get("description") or ""
        topics = it.get("topics") or []
        text = " ".join([full_name, desc, " ".join(topics)])
        models = find_all(MODELS, text)
        tools = find_all(TOOLS, text)
        engines = find_all(ENGINES, text)
        homepage = (it.get("homepage") or "").strip()
        rec.update({
            "title_original": it.get("name", ""),
            "one_liner": desc,
            "description": desc,
            "category": "game",
            "sub_genre": "",
            "ai_models": models,
            "ai_tools": tools,
            "ai_disclosure": "confirmed" if (models or tools or re.search(r"vibe|ai[\s-]|gpt|claude|llm|agent|prompt", text, re.I)) else "partial",
            "ai_evidence": desc,
            "evidence_url": it.get("html_url", ""),
            "engine": engines[0] if engines else "",
            "license": (it.get("license") or {}).get("spdx_id", "") or "",
            "platform": ["browser"] if re.search(r"browser|web|html5|three\.js|webgl", text, re.I) else [],
            "repo_url": it.get("html_url", ""),
            "demo_url": homepage if homepage.startswith("http") else "",
            "author_name": (it.get("owner") or {}).get("login", ""),
            "author_handle": (it.get("owner") or {}).get("login", ""),
            "stars": it.get("stargazers_count", 0) or 0,
            "tags": list(dict.fromkeys(topics[:12] + tools + engines)),
        })
        records.append(rec)
    records.sort(key=lambda x: x["stars"], reverse=True)
    return records


COPYRIGHT_TERMS = re.compile(
    r"\b(pok[eé]mon|mario|zelda|doom|quake|gta|grand theft auto|minecraft|"
    r"tetris|duke nukem|sonic|street fighter|carmen sandiego|burnout|"
    r"final fantasy|mordor|bomberman|breakout|flappy bird|connect four|"
    r"age of empires|carmen|pac-?man|galaxian|space invaders)\b", re.I)
NSFW_TERMS = re.compile(r"\b(nsfw|porn|hentai|explicit adult|erotic)\b", re.I)


def refine_records(records):
    """Apply QA curation and correct evidence/category/flag fields."""
    out = []
    for rec in records:
        full_name = (rec["author_name"] + "/" + rec["title_original"]) if rec["source"] == "github" else ""
        if full_name in GH_EXCLUDE:
            continue
        if full_name in GH_TOOL:
            rec["category"] = "video" if "videos" in rec["title_original"].lower() else "tool"
            rec["sub_genre"] = "AI 游戏合集/目录" if rec["title_original"].lower().startswith("awesome") else rec["sub_genre"]
        if rec["source"] == "awesome":
            # Engine-only "Built with ..." is not AI evidence; the curated list criteria are.
            if rec["ai_evidence"].startswith("Built with ") and not (
                    rec["ai_models"] or rec["ai_tools"] or re.search(r"claude|gpt|grok|gemini|codex|cursor|ai\b", rec["ai_evidence"], re.I)):
                rec["ai_evidence"] = "Listed in an AI-built/AI-generated games curated list whose criteria require substantially AI-written code."
        text = rec["title_original"] + " " + rec["one_liner"]
        rec["copyright_flag"] = bool(COPYRIGHT_TERMS.search(text))
        rec["nsfw_flag"] = bool(NSFW_TERMS.search(text))
        out.append(rec)
    return out


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    all_records = []
    if mode == "refine":
        with open(OUT, encoding="utf-8") as f:
            all_records = [json.loads(l) for l in f if l.strip()]
    else:
        if mode in ("all", "aibg"):
            all_records += collect_aibuiltgames()
        if mode in ("all", "awesome"):
            all_records += collect_awesome()
        if mode in ("all", "github"):
            all_records += collect_github()
    all_records = refine_records(all_records)
    # Write only when running full collection or refine
    if mode in ("all", "refine"):
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            for rec in all_records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"WROTE {len(all_records)} records to {OUT}", flush=True)
    else:
        print(f"MODE {mode}: {len(all_records)} records (not written)", flush=True)


if __name__ == "__main__":
    main()
