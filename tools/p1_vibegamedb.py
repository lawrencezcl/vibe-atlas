#!/usr/bin/env python3
"""Collect structured game records from VibeGameDB.

Run under xvfb so headful Chrome can solve Vercel Security Checkpoint:
    xvfb-run -a python3 tools/p1_vibegamedb.py
"""

import gzip
import html as html_mod
import json
import os
import re
import sys
import time
from pathlib import Path

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

BASE = "https://vibegamedb.com"
ROOT = Path("/workspace/vibe-atlas")
DATA = ROOT / "data"
CACHE = DATA / "_p1_raw_details"
LIST_CACHE = DATA / "_p1_raw_list.json"
OUT = DATA / "p1_vibegamedb.jsonl"
CAPTURED_AT = "2026-12-25"

TOOL_NAMES = {
    "claude-code": "Claude Code",
    "claude": "Claude",
    "codex": "Codex",
    "cursor": "Cursor",
    "chatgpt": "ChatGPT",
    "gemini": "Gemini",
    "gemini-cli": "Gemini CLI",
    "github-copilot": "GitHub Copilot",
    "taptap-maker": "TapTap Maker",
    "windsurf": "Windsurf",
    "antigravity": "Google Antigravity",
    "undisclosed": "",
}

PLATFORM_NAMES = {
    "web": "Browser (official site)",
    "itch-io": "itch.io",
    "steam": "Steam",
    "github": "GitHub",
    "taptap": "TapTap",
    "app-store": "App Store (iOS)",
    "freem": "Freem!",
    "wechat": "WeChat mini games",
    "meta-quest": "Meta Quest (Horizon Store)",
}


def ensure_challenge(page):
    for attempt in range(4):
        try:
            page.goto(BASE + "/en/games/battle-drones", wait_until="load", timeout=45000)
        except Exception as exc:
            print("  nav error:", str(exc)[:120], flush=True)
            continue
        try:
            page.wait_for_function(
                "!document.title.includes('Checkpoint') && document.title.includes('VibeGameDB')",
                timeout=12000,
            )
            print("  checkpoint solved, cookies:", [c["name"] for c in page.context.cookies()], flush=True)
            return True
        except Exception:
            print("  checkpoint still active, retry", attempt + 1, flush=True)
            page.wait_for_timeout(500)
            try:
                page.reload(wait_until="load", timeout=30000)
                page.wait_for_function("!document.title.includes('Checkpoint')", timeout=8000)
                return True
            except Exception:
                pass
    return False


def fetch_html(page, path, tries=12):
    """Fetch a path from inside the authenticated Chrome context, retrying 429 challenges."""
    script = """async ({path, tries}) => {
      for (let a = 0; a < tries; a++) {
        try {
          const r = await fetch(path, {credentials: 'same-origin'});
          if (r.status === 200) {
            return {status: 200, text: await r.text(), attempts: a + 1};
          }
          if (r.status === 404) return {status: 404, text: '', attempts: a + 1};
        } catch (e) {}
        await new Promise(z => setTimeout(z, 90 + a * 25));
      }
      return {status: 429, text: '', attempts: tries};
    }"""
    return page.evaluate(script, {"path": path, "tries": tries})


def extract_next_rsc(html_text):
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', html_text, re.S)
    out = []
    for c in chunks:
        try:
            out.append(json.loads('"' + c + '"'))
        except Exception:
            pass
    return out


def extract_games_array(rsc):
    for chunk in rsc:
        idx = chunk.find('"games":[')
        if idx < 0:
            continue
        start = chunk.find("[", idx)
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(chunk)):
            c = chunk[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c == "[":
                    depth += 1
                elif c == "]":
                    depth -= 1
                    if depth == 0:
                        return json.loads(chunk[start : i + 1])
    return []


def collect():
    DATA.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            executable_path="/usr/bin/google-chrome",
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        )
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 800},
            locale="en-US",
            user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        )
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        page = ctx.new_page()
        if not ensure_challenge(page):
            print("FAILED to solve checkpoint", flush=True)
            browser.close()
            return False

        if LIST_CACHE.exists():
            games = json.loads(LIST_CACHE.read_text(encoding="utf-8"))
            print("list loaded from cache:", len(games), flush=True)
        else:
            res = fetch_html(page, "/en/games", tries=15)
            print("/en/games", res["status"], len(res["text"]), "attempts", res["attempts"], flush=True)
            if res["status"] != 200:
                browser.close()
                return False
            games = extract_games_array(extract_next_rsc(res["text"]))
            print("games parsed:", len(games), flush=True)
            LIST_CACHE.write_text(json.dumps(games, ensure_ascii=False), encoding="utf-8")

        slugs = [g["slug"] for g in games]
        cached = {f.stem for f in CACHE.glob("*.html.gz")}
        pending = [s for s in slugs if s not in cached]
        print("detail cache:", len(cached), "pending:", len(pending), flush=True)

        batch_size = 20
        total_ok = 0
        t0 = time.time()
        for bi in range(0, len(pending), batch_size):
            batch = pending[bi : bi + batch_size]
            # refresh challenge if fetch fails wholesale
            r = page.evaluate(
                """async ({slugs, tries}) => {
                  const out = {};
                  const q = [...slugs];
                  await Promise.all(Array.from({length: 3}, async () => {
                    while (q.length) {
                      const s = q.shift();
                      for (let a = 0; a < tries; a++) {
                        try {
                          const resp = await fetch('/en/games/' + encodeURIComponent(s), {credentials: 'same-origin'});
                          if (resp.status === 200) { out[s] = await resp.text(); break; }
                          if (resp.status === 404) { out[s] = ''; break; }
                        } catch (e) {}
                        await new Promise(z => setTimeout(z, 80 + a * 20));
                      }
                    }
                  }));
                  return out;
                }""",
                {"slugs": batch, "tries": 10},
            )
            got = 0
            for s, text in r.items():
                if text and "VibeGameDB" in text[:5000] or (text and "__next_f" in text):
                    (CACHE / (s + ".html.gz")).write_bytes(gzip.compress(text.encode("utf-8"), 6))
                    got += 1
                    total_ok += 1
            if got < len(batch) // 2:
                print("  low yield, refreshing challenge", flush=True)
                ensure_challenge(page)
            if (bi // batch_size) % 5 == 0 or bi + batch_size >= len(pending):
                print(
                    f"  batch {bi // batch_size + 1}/{(len(pending)+batch_size-1)//batch_size} "
                    f"+{got}/{len(batch)} total_cached={len(list(CACHE.glob('*.html.gz')))} "
                    f"elapsed={time.time()-t0:.0f}s",
                    flush=True,
                )
        browser.close()
        print("collection done, cached details:", len(list(CACHE.glob("*.html.gz"))), flush=True)
    return True


def jsonld_game(soup):
    for sc in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = sc.string or sc.get_text()
        try:
            d = json.loads(raw)
        except Exception:
            continue
        t = d.get("@type")
        if isinstance(t, list) and "VideoGame" in t:
            return d
        if t == "VideoGame":
            return d
    return {}


def parse_detail(html_text):
    soup = BeautifulSoup(html_text, "lxml")
    ld = jsonld_game(soup)
    info = {
        "description": ld.get("description", ""),
        "image": ld.get("image", ""),
        "author": (ld.get("author") or {}).get("name", "") if isinstance(ld.get("author"), dict) else "",
        "models": [],
        "tools": [],
        "evidence": "",
        "repo_url": "",
        "license": "",
        "stars": 0,
        "likes": 0,
        "developer_handle": "",
        "verification_notes": "",
        "preview_url": "",
        "sources": [],
        "ip_notice": False,
    }
    # likes from header
    m = re.search(r"(\d+)\s+likes", soup.get_text(" ", strip=True))
    if m:
        info["likes"] = int(m.group(1))
    # GitHub stars in performance section
    perf = soup.find("section", id="performance")
    if perf:
        txt = perf.get_text(" ", strip=True)
        m = re.search(r"([\d,]+)\s+GitHub stars", txt)
        if m:
            info["stars"] = int(m.group(1).replace(",", ""))
    # how it was built
    built = soup.find("section", id="how-it-was-built")
    if built:
        for card in built.select("div.card.divide-y > div"):
            a = card.find("a", href=re.compile(r"/en/tools/"))
            if a:
                tn = a.get_text(" ", strip=True)
                if tn and tn not in info["tools"]:
                    info["tools"].append(tn)
            models_row = card.find("div", class_=lambda c: c and "mb-1.5" in c)
            if models_row:
                for span in models_row.find_all("span", recursive=False):
                    txt = span.get_text(" ", strip=True)
                    if txt and len(txt) < 60 and txt not in info["models"]:
                        info["models"].append(txt)
            ptag = card.find("p", class_=lambda c: c and "text-[14px]" in c)
            if ptag and not info["evidence"]:
                t = ptag.get_text(" ", strip=True)
                if len(t) > 25:
                    info["evidence"] = t
        txt = built.get_text(" ", strip=True)
        m = re.search(r"Verification notes:\s*(.{10,400})", txt)
        if m:
            info["verification_notes"] = m.group(1).strip()
    # explicit license statement only
    for dt in soup.find_all("dt"):
        if dt.get_text(" ", strip=True).lower() in ("license", "licence"):
            dd = dt.find_next_sibling("dd")
            if dd:
                lt = dd.get_text(" ", strip=True)
                if lt and "not disclosed" not in lt.lower():
                    info["license"] = lt[:120]
                break
    if not info["license"]:
        about = soup.find("section", id="about")
        for scope in (built, about):
            if not scope:
                continue
            lm = re.search(
                r"(?:licensed under|licen[cs]e\s*:\s*)(MIT|Apache[-\s]?2\.0|GPL[-\s]?v?[23]|BSD[-\s]?[23]?-?Clause|CC0|CC BY[^.;,]{0,40}|Unlicense|public domain)",
                scope.get_text(" ", strip=True),
                re.I,
            )
            if lm:
                info["license"] = lm.group(1).strip()
                break
    # author handle from facts section or header link
    for a in soup.find_all("a", href=re.compile(r'/en/developers/[^"]+')):
        slug = a["href"].split("/en/developers/")[-1].split("?")[0]
        if slug:
            info["developer_handle"] = slug
            break
    # where to play / offers for repo url
    for offer in ld.get("offers", []) or []:
        u = offer.get("url", "") if isinstance(offer, dict) else ""
        if "github.com/" in u and not u.rstrip("/").endswith(".github.io"):
            info["repo_url"] = u.split("?")[0]
            break
    where = soup.find("section", id="where-to-play")
    if not info["repo_url"] and where:
        for a in where.find_all("a", href=True):
            u = a["href"]
            if "github.com/" in u and not u.rstrip("/").endswith(".github.io"):
                info["repo_url"] = u.split("?")[0]
                break
    # sources table
    src = soup.find("section", id="sources")
    if src:
        for tr in src.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            links = [a["href"] for a in tr.find_all("a", href=True)]
            if tds:
                info["sources"].append({"cells": tds, "links": links})
                if not info["repo_url"]:
                    for l in links:
                        if "github.com/" in l and not l.rstrip("/").endswith(".github.io"):
                            info["repo_url"] = l.split("?")[0]
    facts = soup.find("section", attrs={"aria-labelledby": "h-facts"})
    if facts and any(k in facts.get_text(" ", strip=True).lower() for k in ["third-party ip", "ip notice", "copyright notice"]):
        info["ip_notice"] = True
    for m in re.finditer(r'https?://[^\s"\'<>]+\.(?:mp4|webm|gif)', html_text):
        info["preview_url"] = html_mod.unescape(m.group(0))
        break
    return info


def abs_url(u):
    if not u:
        return ""
    if u.startswith("http://") or u.startswith("https://"):
        return u
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("/"):
        return BASE + u
    return BASE + "/" + u


def humanize_tag(s):
    return TOOL_NAMES.get(s, s.replace("-", " ").replace("_", " ").title())


def parse_all():
    games = json.loads(LIST_CACHE.read_text(encoding="utf-8"))
    results = []
    detail_count = 0
    for g in games:
        slug = g["slug"]
        cache_file = CACHE / (slug + ".html.gz")
        d = None
        if cache_file.exists():
            try:
                d = parse_detail(gzip.decompress(cache_file.read_bytes()).decode("utf-8"))
                detail_count += 1
            except Exception as exc:
                print("parse error", slug, str(exc)[:100], flush=True)

        tools = [TOOL_NAMES[t] for t in g.get("tools", []) if TOOL_NAMES.get(t)]
        if d:
            for t in d["tools"]:
                if t and t not in tools:
                    tools.append(t)

        ai_use = g.get("aiUse", "unconfirmed")
        disclosure = "confirmed" if ai_use == "confirmed" else ("partial" if ai_use == "developer_general" else "undisclosed")

        evidence_parts = []
        if d and d["evidence"]:
            evidence_parts.append(d["evidence"])
        if d and d["verification_notes"]:
            evidence_parts.append("Verification notes: " + d["verification_notes"])
        if not evidence_parts:
            pt = TOOL_NAMES.get(g.get("primaryTool", ""), "")
            evidence_parts.append(
                f"VibeGameDB AI use: {ai_use}; primary AI tool: {pt or 'not disclosed'}; verification: {g.get('verification', 'unverified')}."
            )
        src_links = [l for s in (d["sources"] if d else []) for l in s["links"] if l.startswith("http")]
        if src_links and not d["evidence"]:
            evidence_parts.append("Sources: " + ", ".join(src_links[:3]))

        cover = g.get("cover") or {}
        image_url = abs_url(cover.get("src", "")) or abs_url(d["image"] if d else "")

        engine = g.get("engine", "") or ""
        if engine.lower().startswith("not disclosed"):
            engine = ""

        platforms = [PLATFORM_NAMES[p] for p in g.get("platforms", []) if PLATFORM_NAMES.get(p)]

        tags = []
        for t in list(g.get("genres", [])) + list(g.get("mechanics", [])) + list(g.get("devMethods", [])) + list(g.get("pricings", [])):
            ht = humanize_tag(t)
            if ht and ht not in tags:
                tags.append(ht)

        mature = g.get("mature") or {}
        nsfw = False
        if isinstance(mature, dict):
            rating = mature.get("rating") or ""
            nsfw = bool(mature.get("gate")) or bool(re.search(r"1[678]\+|adult|nsfw", str(rating), re.I))

        rec = {
            "source": "vibegamedb",
            "external_id": slug,
            "title_original": g.get("title", ""),
            "title_zh": "",
            "one_liner": g.get("tagline", ""),
            "description": (d["description"] if d and d["description"] else "") or g.get("tagline", ""),
            "category": "game",
            "sub_genre": ", ".join(g.get("genres", [])),
            "ai_models": (d["models"] if d else []),
            "ai_tools": tools,
            "ai_disclosure": disclosure,
            "ai_evidence": " ".join(evidence_parts).strip(),
            "evidence_url": BASE + "/en/games/" + slug,
            "engine": engine,
            "license": d["license"] if d else "",
            "platform": platforms,
            "repo_url": d["repo_url"] if d else "",
            "demo_url": g.get("playFreeUrl") or "",
            "image_url": image_url,
            "preview_url": d["preview_url"] if d else "",
            "author_name": (d["author"] if d and d["author"] else "") or g.get("developer", ""),
            "author_handle": d["developer_handle"] if d else "",
            "stars": d["stars"] if d else 0,
            "likes": d["likes"] if d else 0,
            "tags": tags,
            "copyright_flag": bool(g.get("ipNotice")) or bool(d and d["ip_notice"]),
            "nsfw_flag": nsfw,
            "captured_at": CAPTURED_AT,
        }
        results.append(rec)

    with OUT.open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"WROTE {len(results)} records to {OUT}; details parsed: {detail_count}", flush=True)
    img = sum(1 for r in results if r["image_url"])
    print(f"image_url: {img}/{len(results)} ({img/len(results)*100:.1f}%)", flush=True)


if __name__ == "__main__":
    if "--parse-only" not in sys.argv:
        ok = collect()
        if not ok:
            sys.exit(1)
    parse_all()
