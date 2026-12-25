#!/usr/bin/env python3
"""Vibe Atlas media cache builder and site exporter.

Default mode: collect image_url from the four source JSONL files, download with
bounded concurrency, transcode to 1280x720 WebP (with animated WebP previews),
and write data/media_cache/{url_map.json,failed.json}.

Export mode (--export): read data/projects.json and materialise
site/assets/shots/<slug>.webp and site/assets/previews/<slug>.webp, generating
a branded gradient placeholder for any missing shot.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "media_cache"
SHOTS = CACHE / "shots"
PREVIEWS = CACHE / "previews"
RAW = CACHE / "_raw"

# Highest image-yield sources first.
INPUT_FILES = [
    ("p2_astra.jsonl", 0),
    ("p1_vibegamedb.jsonl", 1),
    ("p3_lists.jsonl", 2),
    ("p5_jams.jsonl", 3),
]

UA = "VibeAtlasMediaBot/1.0 (+https://vibe-atlas.local; screenshot cache; polite single-pass)"
SHOT_SIZE = (1280, 720)
SHOT_MAX_BYTES = 150 * 1024
PREVIEW_MAX_RAW_BYTES = 1_500_000
MAX_DOWNLOAD_BYTES = 12 * 1024 * 1024
CACHE_MAX_BYTES = 250 * 1024 * 1024
TIMEOUT = (10, 10)
CJK_FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
LATIN_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

_thread_local = threading.local()


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def collect_urls(data_dir: Path = DATA) -> list[dict]:
    """Return unique image URLs ordered by source priority."""
    seen: set[str] = set()
    items: list[dict] = []
    for filename, priority in INPUT_FILES:
        path = data_dir / filename
        if not path.exists():
            print(f"[warn] missing input {path}", flush=True)
            continue
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                url = (rec.get("image_url") or "").strip()
                if not url.startswith(("http://", "https://")) or url in seen:
                    continue
                seen.add(url)
                items.append({"url": url, "priority": priority, "source": filename})
    return items


def url_hash(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# Politeness: robots.txt + per-host pacing + circuit breaker
# --------------------------------------------------------------------------- #

class DomainGate:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._robots: dict[str, RobotFileParser | None] = {}
        self._delays: dict[str, float] = {}
        self._last: dict[str, float] = {}
        self._sems: dict[str, threading.Semaphore] = {}
        self._blocked: dict[str, str] = {}
        self._consecutive_429: Counter[str] = Counter()

    def _sem(self, host: str) -> threading.Semaphore:
        with self._lock:
            if host not in self._sems:
                limit = 10 if host == "raw.githubusercontent.com" else 6
                self._sems[host] = threading.Semaphore(limit)
            return self._sems[host]

    def _robots_for(self, host: str, scheme: str) -> RobotFileParser | None:
        with self._lock:
            if host in self._robots:
                return self._robots[host]
        rp = RobotFileParser()
        try:
            resp = requests.get(
                f"{scheme}://{host}/robots.txt",
                headers={"User-Agent": UA},
                timeout=(5, 5),
            )
            if resp.status_code == 200 and len(resp.content) < 500_000:
                rp.parse(resp.text.splitlines())
                delay = rp.crawl_delay(UA)
                if delay is None:
                    m = re.search(r"(?im)^crawl-delay:\s*([0-9.]+)", resp.text)
                    delay = float(m.group(1)) if m else 0.0
                self._delays[host] = min(max(float(delay), 0.0), 1.0)
                self._robots[host] = rp
            elif resp.status_code == 429:
                self._blocked[host] = "429_challenge"
                self._robots[host] = None
            else:
                # 404 / unavailable robots.txt => allow (RFC 9309)
                self._robots[host] = None
                self._delays[host] = 0.0
        except requests.RequestException:
            self._robots[host] = None
            self._delays[host] = 0.0
        return self._robots[host]

    def check(self, url: str) -> str | None:
        """Return a reason string if this URL must not be fetched."""
        p = urlparse(url)
        host = p.netloc
        with self._lock:
            if host in self._blocked:
                return self._blocked[host]
        rp = self._robots_for(host, p.scheme or "https")
        with self._lock:
            if host in self._blocked:
                return self._blocked[host]
        if rp is not None and not rp.can_fetch(UA, url):
            return "robots_disallow"
        return None

    def wait(self, url: str) -> None:
        host = urlparse(url).netloc
        sem = self._sem(host)
        sem.acquire()
        try:
            with self._lock:
                delay = self._delays.get(host, 0.05)
                if delay < 0.05:
                    delay = 0.05
                last = self._last.get(host, 0.0)
                wait_for = last + delay - time.monotonic()
                if wait_for > 0:
                    time.sleep(wait_for)
                self._last[host] = time.monotonic()
        except BaseException:
            sem.release()
            raise

    def release(self, url: str) -> None:
        self._sem(urlparse(url).netloc).release()

    def record_429(self, url: str, challenge: bool = False) -> None:
        host = urlparse(url).netloc
        with self._lock:
            n = self._consecutive_429[host] + 1
            self._consecutive_429[host] = n
            if challenge or n >= 3:
                self._blocked[host] = "429_challenge"

    def record_success(self, url: str) -> None:
        with self._lock:
            self._consecutive_429[urlparse(url).netloc] = 0


def get_session() -> requests.Session:
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(
            {
                "User-Agent": UA,
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        _thread_local.session = sess
    return sess


# --------------------------------------------------------------------------- #
# Image processing
# --------------------------------------------------------------------------- #

def _save_webp(im: Image.Image, target: Path, max_bytes: int) -> bool:
    """Save RGB image as WebP under max_bytes; return True on success."""
    for quality in (78, 72, 64, 56, 48, 40):
        buf = io.BytesIO()
        im.save(buf, format="WEBP", quality=quality, method=4)
        if buf.tell() <= max_bytes:
            _atomic_write(target, buf.getvalue())
            return True
    # Fallback: smaller canvas, still >= 960x540
    small = im.resize((960, 540), Image.Resampling.LANCZOS)
    for quality in (68, 58, 48, 38):
        buf = io.BytesIO()
        small.save(buf, format="WEBP", quality=quality, method=4)
        if buf.tell() <= max_bytes:
            _atomic_write(target, buf.getvalue())
            return True
    return False


def _atomic_write(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".tmp{os.getpid()}")
    try:
        with tmp.open("wb") as fh:
            fh.write(payload)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


def to_rgb(im: Image.Image) -> Image.Image:
    """Flatten transparency onto the dark theme background."""
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (13, 11, 26, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return im.convert("RGB")


def make_shot(im: Image.Image) -> Image.Image:
    """Aspect-preserving cover-crop to 1280x720; gentle letterbox for tiny images."""
    w, h = im.size
    scale = max(SHOT_SIZE[0] / w, SHOT_SIZE[1] / h)
    if scale <= 2.2:
        nw, nh = max(SHOT_SIZE[0], round(w * scale)), max(SHOT_SIZE[1], round(h * scale))
        resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
        left = (nw - SHOT_SIZE[0]) // 2
        top = (nh - SHOT_SIZE[1]) // 2
        return resized.crop((left, top, left + SHOT_SIZE[0], top + SHOT_SIZE[1]))
    # Small source: upscale up to 2.2x max and center on dark 16:9 canvas.
    fit = min(960 / w, 540 / h, 2.2)
    nw, nh = max(1, round(w * fit)), max(1, round(h * fit))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", SHOT_SIZE, (13, 11, 26))
    canvas.paste(resized, ((SHOT_SIZE[0] - nw) // 2, (SHOT_SIZE[1] - nh) // 2))
    return canvas


def make_animated_preview(im: Image.Image, duration_ms: int) -> bytes | None:
    """Encode an animated WebP preview (lossy, capped frames) or None."""
    n = getattr(im, "n_frames", 1)
    if n < 2:
        return None
    max_frames = 40
    indices = [round(i * (n - 1) / (max_frames - 1)) for i in range(max_frames)]
    indices = sorted(set(indices))
    size = (512, 288)
    frames: list[Image.Image] = []
    durations: list[int] = []
    for idx in indices:
        im.seek(idx)
        frame = make_shot(to_rgb(im)).resize(size, Image.Resampling.LANCZOS)
        frames.append(frame)
        dur = im.info.get("duration", duration_ms)
        durations.append(max(40, min(200, int(dur or duration_ms))))
    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        lossy=True,
        quality=50,
        method=4,
        minimize_size=True,
    )
    if buf.tell() > 400 * 1024:
        frames, durations = frames[::2], durations[::2]
        buf = io.BytesIO()
        frames[0].save(
            buf,
            format="WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
            lossy=True,
            quality=42,
            method=4,
            minimize_size=True,
        )
    return buf.getvalue() if buf.tell() <= 600 * 1024 else None


def process_image(url: str, payload: bytes, shot_path: Path, preview_path: Path) -> tuple[int, int, bool]:
    """Write shot and optional animated preview; return (width, height, has_preview)."""
    with Image.open(io.BytesIO(payload)) as im:
        im.load()
        is_animated = getattr(im, "is_animated", False) and getattr(im, "n_frames", 1) > 1
        im.seek(0)
        duration = int(im.info.get("duration", 100) or 100)
        first = to_rgb(im)
        shot = make_shot(first)
        if not _save_webp(shot, shot_path, SHOT_MAX_BYTES):
            raise ValueError("webp_too_large")
        has_preview = False
        if is_animated and len(payload) <= PREVIEW_MAX_RAW_BYTES:
            anim = make_animated_preview(im, duration)
            if anim:
                _atomic_write(preview_path, anim)
                has_preview = True
        return shot.width, shot.height, has_preview


# --------------------------------------------------------------------------- #
# Download worker
# --------------------------------------------------------------------------- #

def fetch_one(item: dict, gate: DomainGate) -> tuple[str, dict | None, str | None]:
    url = item["url"]
    reason = gate.check(url)
    if reason:
        return url, None, reason

    host = urlparse(url).netloc
    # aibuiltgames.com measured 10-12s cold; allow slightly longer read timeout there.
    timeout = (10, 20) if host == "aibuiltgames.com" else TIMEOUT
    last_err = "unknown"
    for attempt in range(2):  # 1 retry
        gate.wait(url)
        try:
            resp = get_session().get(url, timeout=timeout, stream=True, allow_redirects=True)
            if resp.status_code != 200:
                reason = f"http_{resp.status_code}"
                if resp.status_code == 429:
                    challenge = "Vercel" in resp.text[:4000] or "challenge" in resp.headers.get("X-Vercel-Mitigated", "").lower()
                    gate.record_429(url, challenge=challenge)
                resp.close()
                last_err = reason
                if resp.status_code in (403, 404, 410, 429) or gate.check(url):
                    break
                continue
            ctype = resp.headers.get("Content-Type", "").lower()
            if ctype and not (ctype.startswith("image/") or ctype in ("application/octet-stream", "binary/octet-stream")):
                resp.close()
                last_err = "non_image_content"
                break
            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=32768):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    resp.close()
                    last_err = "too_large"
                    break
                chunks.append(chunk)
            resp.close()
            if last_err == "too_large":
                break
            payload = b"".join(chunks)
            if len(payload) < 64:
                last_err = "empty"
                break
            digest = url_hash(url)
            shot_path = SHOTS / f"{digest}.webp"
            preview_path = PREVIEWS / f"{digest}.webp"
            if shot_path.exists() and shot_path.stat().st_size > 0:
                gate.record_success(url)
                with Image.open(shot_path) as existing:
                    w, h = existing.size
                has_prev = preview_path.exists()
                return url, {
                    "shot": f"shots/{digest}.webp",
                    "preview": f"previews/{digest}.webp" if has_prev else "",
                    "width": w,
                    "height": h,
                }, None
            w, h, has_prev = process_image(url, payload, shot_path, preview_path)
            gate.record_success(url)
            return url, {
                "shot": f"shots/{digest}.webp",
                "preview": f"previews/{digest}.webp" if has_prev else "",
                "width": w,
                "height": h,
            }, None
        except (requests.RequestException, OSError, ValueError, Image.UnidentifiedImageError) as exc:
            last_err = type(exc).__name__
            if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code == 429:
                gate.record_429(url, challenge=True)
        finally:
            gate.release(url)
    return url, None, last_err


# --------------------------------------------------------------------------- #
# Cache size guard
# --------------------------------------------------------------------------- #

def enforce_cache_limit(url_map: dict, priorities: dict[str, int]) -> None:
    total = sum(p.stat().st_size for p in (*SHOTS.glob("*.webp"), *PREVIEWS.glob("*.webp")))
    if total <= CACHE_MAX_BYTES:
        return
    print(f"[warn] cache {total / 1e6:.1f}MB exceeds limit, pruning low-priority entries", flush=True)
    ordered = sorted(url_map.items(), key=lambda kv: (-priorities.get(kv[0], 9), kv[0]))
    for url, entry in ordered:
        if total <= CACHE_MAX_BYTES * 0.95:
            break
        for key in ("shot", "preview"):
            rel = entry.get(key)
            if rel:
                p = CACHE / rel
                if p.exists():
                    total -= p.stat().st_size
                    p.unlink()
                entry[key] = ""
        if not entry["shot"]:
            del url_map[url]


# --------------------------------------------------------------------------- #
# Main download mode
# --------------------------------------------------------------------------- #

def run_download(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir)
    cache = Path(args.cache_dir)
    shots, previews = cache / "shots", cache / "previews"
    global SHOTS, PREVIEWS, CACHE
    SHOTS, PREVIEWS, CACHE = shots, previews, cache
    shots.mkdir(parents=True, exist_ok=True)
    previews.mkdir(parents=True, exist_ok=True)
    (cache / "_raw").mkdir(parents=True, exist_ok=True)

    map_path = cache / "url_map.json"
    failed_path = cache / "failed.json"
    url_map: dict[str, dict] = json.loads(map_path.read_text(encoding="utf-8")) if map_path.exists() else {}
    failed: dict[str, str] = json.loads(failed_path.read_text(encoding="utf-8")).get("failed", {}) if failed_path.exists() else {}

    items = collect_urls(data_dir)
    if args.limit:
        items = items[: args.limit]
    priorities = {it["url"]: it["priority"] for it in items}
    print(f"[collect] {len(items)} unique image URLs; {len(url_map)} already cached", flush=True)

    gate = DomainGate()
    todo = [it for it in items if it["url"] not in url_map and it["url"] not in failed]

    workers = args.workers
    done = 0
    anim_count = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(fetch_one, it, gate) for it in todo]
        for fut in as_completed(futures):
            url, entry, reason = fut.result()
            done += 1
            if entry:
                url_map[url] = entry
                failed.pop(url, None)
                if entry["preview"]:
                    anim_count += 1
            else:
                failed[url] = reason
            if done % 100 == 0 or done == len(todo):
                print(
                    f"[progress] {done}/{len(todo)} ok={len(url_map)} failed={len(failed)} anim={anim_count}",
                    flush=True,
                )
            if done % 200 == 0:
                map_path.write_text(json.dumps(url_map, ensure_ascii=False, indent=0), encoding="utf-8")
                failed_path.write_text(
                    json.dumps(
                        {
                            "total": len(failed),
                            "by_reason": dict(Counter(failed.values())),
                            "failed": failed,
                        },
                        ensure_ascii=False,
                        indent=0,
                    ),
                    encoding="utf-8",
                )

    enforce_cache_limit(url_map, priorities)
    map_path.write_text(json.dumps(url_map, ensure_ascii=False, indent=0), encoding="utf-8")
    failed_path.write_text(
        json.dumps(
            {
                "total": len(failed),
                "by_reason": dict(Counter(failed.values())),
                "failed": failed,
            },
            ensure_ascii=False,
            indent=0,
        ),
        encoding="utf-8",
    )
    try:
        (cache / "_raw").rmdir()
    except OSError:
        pass  # leave user-created files alone

    size = sum(p.stat().st_size for p in (*shots.glob("*.webp"), *previews.glob("*.webp")))
    print(
        f"[done] shots={len(url_map)} previews={anim_count} failed={len(failed)} "
        f"cache={size / 1e6:.1f}MB reasons={dict(Counter(failed.values()))}",
        flush=True,
    )


# --------------------------------------------------------------------------- #
# Export mode
# --------------------------------------------------------------------------- #

def _font(size: int, cjk: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in ([CJK_FONT, LATIN_FONT] if cjk else [LATIN_FONT, CJK_FONT]):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap_text(text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for ch in text:
        trial = cur + ch
        if cur and font.getlength(trial) > max_width:
            lines.append(cur)
            cur = ch
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def make_placeholder(title: str, target: Path) -> None:
    """Dark purple-cyan gradient placeholder with project title."""
    w, h = SHOT_SIZE
    # Build a smooth diagonal gradient at low resolution, then upscale.
    low = Image.new("RGB", (64, 36))
    px = low.load()
    for y in range(36):
        for x in range(64):
            t = (x / 63) * 0.65 + (y / 35) * 0.35
            r = int(18 + 42 * (1 - t) + 10 * t)
            g = int(14 + 16 * (1 - t) + 58 * t)
            b = int(38 + 78 * (1 - t) + 74 * t)
            px[x, y] = (r, g, b)
    canvas = low.resize((w, h), Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(canvas, "RGBA")
    # Soft ambient glows
    for cx, cy, radius, color in [
        (220, 160, 340, (150, 70, 255, 48)),
        (1080, 590, 360, (40, 220, 240, 44)),
    ]:
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(overlay).ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius), fill=color
        )
        canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay.filter(ImageFilter.GaussianBlur(90))).convert("RGB")
        draw = ImageDraw.Draw(canvas, "RGBA")
    # Subtle grid
    for x in range(0, w, 80):
        draw.line((x, 0, x, h), fill=(255, 255, 255, 10), width=1)
    for y in range(0, h, 80):
        draw.line((0, y, w, y), fill=(255, 255, 255, 10), width=1)
    draw.rounded_rectangle((64, 60, 236, 104), radius=22, fill=(160, 100, 255, 45), outline=(170, 120, 255, 120), width=2)
    draw.text((92, 70), "VIBE ATLAS", font=_font(20), fill=(215, 205, 255, 230))

    title = (title or "Untitled Project").strip()
    font = _font(54, cjk=True)
    lines = _wrap_text(title, font, w - 160)[:3]
    if not lines:
        lines = ["Untitled Project"]
    line_h = 72
    total_h = len(lines) * line_h
    y = (h - total_h) // 2 - 10
    for line in lines:
        draw.text((80, y), line, font=font, fill=(242, 240, 255, 245))
        y += line_h
    draw.text((80, h - 90), "Preview unavailable · Vibe Atlas", font=_font(20), fill=(180, 210, 235, 180))
    _save_webp(canvas, target, SHOT_MAX_BYTES)


def _slugify(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return value[:120] or "project"


def run_export(args: argparse.Namespace) -> None:
    cache = Path(args.cache_dir)
    map_path = cache / "url_map.json"
    if not map_path.exists():
        raise SystemExit(f"missing {map_path}; run download mode first")
    url_map = json.loads(map_path.read_text(encoding="utf-8"))
    projects_path = Path(args.projects)
    if not projects_path.exists():
        raise SystemExit(f"missing {projects_path}")
    raw = json.loads(projects_path.read_text(encoding="utf-8"))
    projects = raw["projects"] if isinstance(raw, dict) and isinstance(raw.get("projects"), list) else raw
    if not isinstance(projects, list):
        raise SystemExit("projects.json must be a list or an object with a 'projects' list")

    site = Path(args.site_dir)
    shots_out = site / "assets" / "shots"
    previews_out = site / "assets" / "previews"
    shots_out.mkdir(parents=True, exist_ok=True)
    previews_out.mkdir(parents=True, exist_ok=True)

    def materialise(src: str, dst: Path) -> None:
        if dst.exists():
            return
        try:
            os.link(src, dst)
        except OSError:
            shutil.copyfile(src, dst)

    stats = Counter()
    for idx, rec in enumerate(projects):
        if args.limit and idx >= args.limit:
            break
        slug = _slugify(
            str(rec.get("slug") or rec.get("id") or rec.get("title_original") or rec.get("title") or f"project-{idx}")
        )
        shot_url = (rec.get("source_image_url") or "").strip()
        preview_url = (rec.get("source_preview_url") or "").strip()
        shot_entry = url_map.get(shot_url) or url_map.get(preview_url)
        shot_dst = shots_out / f"{slug}.webp"
        if shot_entry and shot_entry.get("shot"):
            src = cache / shot_entry["shot"]
            if src.exists():
                materialise(src, shot_dst)
                stats["shot_hits"] += 1
            else:
                make_placeholder(_project_title(rec), shot_dst)
                stats["placeholders"] += 1
        else:
            make_placeholder(_project_title(rec), shot_dst)
            stats["placeholders"] += 1

        prev_rel = ""
        if preview_url in url_map:
            prev_rel = url_map[preview_url].get("preview") or ""
        if not prev_rel and shot_entry:
            prev_rel = shot_entry.get("preview") or ""
        if prev_rel:
            src = cache / prev_rel
            if src.exists():
                materialise(src, previews_out / f"{slug}.webp")
                stats["preview_hits"] += 1

        stats["total"] += 1
    print(
        f"[export] total={stats['total']} shot_hits={stats['shot_hits']} "
        f"preview_hits={stats['preview_hits']} placeholders={stats['placeholders']} -> {site}",
        flush=True,
    )


def _project_title(rec: dict) -> str:
    for key in ("title_zh", "title", "title_original", "name", "slug", "id"):
        val = rec.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return "Untitled Project"


def main() -> None:
    ap = argparse.ArgumentParser(description="Vibe Atlas media cache builder / exporter")
    ap.add_argument("--export", action="store_true", help="export materialised assets for projects.json")
    ap.add_argument("--projects", default=str(DATA / "projects.json"), help="path to projects.json")
    ap.add_argument("--site-dir", default=str(ROOT / "site"), help="site root for --export")
    ap.add_argument("--data-dir", default=str(DATA), help="directory with source JSONL files")
    ap.add_argument("--cache-dir", default=str(CACHE), help="media cache directory")
    ap.add_argument("--workers", type=int, default=14, help="concurrent downloads (12-16)")
    ap.add_argument("--limit", type=int, default=0, help="optional cap for testing")
    args = ap.parse_args()
    if args.export:
        run_export(args)
    else:
        run_download(args)


if __name__ == "__main__":
    main()
