#!/usr/bin/env python3
"""
v4 Sketch Video Pipeline -- AI-enhanced backgrounds + procedural foreground.
- Full-text SRT subtitles burned after zoompan
- AI-generated backgrounds via Pollinations.ai (free API, Flux model)
- Procedural sketch figures/foreground composited on AI backdrops
- Cached backgrounds (skip AI gen on re-run)
- Graceful procedural fallback if AI unavailable

Usage:
  python3 video_pipeline_v4.py --script-file script_qareen.txt --output ./qareen_video_v4 --use-ai
"""

import argparse, json, os, re, shutil, subprocess, sys, math, random, textwrap, time
from pathlib import Path

VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30

MALE_VOICE = "en-US-AndrewNeural"
FEMALE_VOICE = "en-GB-LibbyNeural"

FONT_CHOICES = [
    ("/usr/share/fonts/opentype/inter/Inter-Bold.otf",       "Inter Bold",       "/usr/share/fonts/opentype/inter"),
    ("/usr/share/fonts/truetype/lato/Lato-Bold.ttf",          "Lato Bold",        "/usr/share/fonts/truetype/lato"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",      "Noto Sans Bold",   "/usr/share/fonts/truetype/noto"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",  "DejaVu Sans Bold", "/usr/share/fonts/truetype/dejavu"),
]

def get_best_font():
    for path, ass_name, fontsdir in FONT_CHOICES:
        if os.path.exists(path):
            return (path, ass_name, fontsdir)
    return None

def log(msg):
    print(f"[v4] {msg}", flush=True)

# ============================================================
# 0. AI BACKGROUND GENERATOR
# ============================================================

AI_PROMPTS = {
    "title":    "mystical cosmic night sky, swirling nebula, deep indigo and violet, glowing center, celestial atmosphere, fantasy art",
    "ship":     "stormy sea, dark waves crashing, ancient wooden sailing ship, lightning in dark clouds, dramatic seascape, dark dramatic painting",
    "fish":     "rocky mountain spring, clear cool water pooling among grey stones, small stream, misty valley, serene nature landscape",
    "boy":      "dark forest clearing at twilight, ominous atmosphere, tall dark trees, misty ground, moonlight filtering through branches, moody landscape",
    "wall":     "ancient desert village, crumbling stone walls, narrow dusty streets, sunbaked clay buildings, golden hour light, rustic middle eastern architecture",
    "reveal":   "cosmic enlightenment, radiant golden light emanating from center, celestial rings, stars and galaxies swirling, divine illumination, spiritual art",
    "meeting":  "mountain valley at dawn, two figures walking on a winding path, mist rising from valleys, distant snow-capped peaks, quiet majestic landscape",
    "khidr":    "mystical mountain landscape, ancient wisdom, ethereal green light, misty peaks, mysterious glowing atmosphere, spiritual fantasy art",
    "moses":    "sinai wilderness, rugged desert mountains, golden sand, dramatic sky, ancient path through rocky terrain, epic biblical landscape",
    "journey":  "winding road through golden hills, setting sun casting long shadows, distant mountains, warm amber light, travel landscape painting",
    "qareen":   "shadowy cavern with dark corners, deep purple and black atmosphere, faint glowing wisps of smoke, mysterious underground chamber, dark fantasy",
    "pharaoh":  "ancient egyptian palace, massive stone columns with hieroglyphics, golden throne room, torch-lit interior, ornate architecture, epic historical",
    "general":  "mystical landscape, atmospheric lighting, gentle hills fading into mist, twilight colors, quiet contemplative scene, storybook illustration",
}

NEG_PROMPT = "blurry, low quality, distorted, deformed, ugly, bad anatomy, text, watermark, signature"

AI_WIDTH = 768
AI_HEIGHT = 768
AI_STEPS = 4
AI_METHOD = "lcm"
AI_CFG = 2.0

class AIBackgroundGenerator:
    """Generates and caches AI backgrounds via Pollinations.ai free API.
    Completely free, no API key, no signup. Uses Flux model.
    Caches PNGs to avoid repeat API calls. Falls back to procedural.
    """

    def __init__(self, cache_dir, resolution=(384, 384), steps=4):
        self.cache_root = Path(cache_dir) / "ai_backgrounds"
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self.gen_width, self.gen_height = resolution
        self._stats_cached = 0

    def _cache_path(self, scene_index, seed):
        return self.cache_root / f"bg_{scene_index:04d}_s{seed}.png"

    def is_cached(self, scene_index, seed):
        return self._cache_path(scene_index, seed).exists()

    def get_prompt(self, scene_type, voiceover_text):
        base = AI_PROMPTS.get(scene_type, AI_PROMPTS["general"])
        return f"{base}, storybook illustration style, detailed, atmospheric, cinematic"

    def _fetch_pollinations(self, prompt, seed):
        """Fetch image from Pollinations.ai free API. Returns bytes or None."""
        import urllib.request, urllib.parse

        encoded = urllib.parse.quote(prompt[:500])
        params = urllib.parse.urlencode({
            "width": self.gen_width,
            "height": self.gen_height,
            "seed": seed,
            "model": "flux",
        })
        url = f"https://image.pollinations.ai/prompt/{encoded}?{params}"

        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": "Mozilla/5.0 (compatible; VideoPipeline/4.0)"
                })
                with urllib.request.urlopen(req, timeout=90) as resp:
                    data = resp.read()
                if len(data) < 1024:
                    log(f"Pollinations response too small ({len(data)} bytes), retrying...")
                    continue
                return data
            except Exception as e:
                log(f"Pollinations attempt {attempt+1}/3: {e}")
                if attempt < 2:
                    time.sleep(1.5 ** (attempt + 1))
        return None

    def generate(self, scene_type, voiceover_text, scene_index=None, seed=None):
        """Generate or retrieve cached AI background. Returns Path or None.
        scene_index used for cache filename; auto-assigned if None.
        seed for reproducibility; auto-generated if None.
        """
        if scene_index is None:
            scene_index = hash(scene_type + voiceover_text[:50]) % 100000
        if seed is None:
            seed = scene_index * 1000
        cache_path = self._cache_path(scene_index, seed)
        if cache_path.exists():
            self._stats_cached += 1
            return cache_path

        prompt = self.get_prompt(scene_type, voiceover_text)
        try:
            log(f"AI gen #{scene_index} ({scene_type}) via Pollinations.ai...")
            t0 = time.time()
            img_data = self._fetch_pollinations(prompt, seed)
            if img_data is None:
                return None

            from io import BytesIO
            from PIL import Image
            img = Image.open(BytesIO(img_data)).convert("RGB")

            # Upscale to 1080x1920 via Lanczos
            import cv2, numpy as np
            img_cv = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
            target_aspect = VIDEO_WIDTH / VIDEO_HEIGHT
            src_h, src_w = img_cv.shape[:2]
            src_aspect = src_w / src_h

            if src_aspect > target_aspect:
                new_w = int(src_h * target_aspect)
                x_off = (src_w - new_w) // 2
                cropped = img_cv[:, x_off:x_off+new_w]
            else:
                new_h = int(src_w / target_aspect)
                y_off = (src_h - new_h) // 2
                cropped = img_cv[y_off:y_off+new_h, :]

            upscaled = cv2.resize(cropped, (VIDEO_WIDTH, VIDEO_HEIGHT),
                                  interpolation=cv2.INTER_LANCZOS4)
            cv2.imwrite(str(cache_path), upscaled, [cv2.IMWRITE_PNG_COMPRESSION, 3])
            log(f"AI done: {cache_path.name} ({time.time()-t0:.0f}s)")
            return cache_path
        except Exception as e:
            log(f"AI gen error: {e}")
            return None

    def close(self):
        """No-op for API-based generator. Kept for interface compat."""
        pass

    def get_stats(self):
        cached = len(list(self.cache_root.glob("*.png")))
        return {"cached": cached, "ai_available": True}

# ============================================================
# 1. SCENE SPLITTER
# ============================================================

def split_into_scenes(script_text):
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', script_text) if p.strip()]
    scenes = []
    for para in paragraphs:
        sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z"\'(])', para)
        buffer = ""
        for sent in sentences:
            wc = len((buffer + " " + sent).split()) if buffer else len(sent.split())
            if wc > 80 and buffer:
                scenes.append(buffer.strip())
                buffer = sent
            else:
                buffer = (buffer + " " + sent).strip() if buffer else sent
        if buffer:
            if scenes and len(buffer.split()) < 20:
                scenes[-1] = scenes[-1] + " " + buffer
            else:
                scenes.append(buffer.strip())
    merged = []
    for s in scenes:
        wc = len(s.split())
        if merged and wc < 25:
            merged[-1] = merged[-1] + " " + s
        else:
            merged.append(s)
    final = []
    for s in merged:
        wc = len(s.split())
        if wc > 100:
            sentences = re.split(r'(?<=[.!?])\s+(?=[A-Z"\'\(])', s)
            mid = len(sentences) // 2
            final.append(" ".join(sentences[:mid]).strip())
            final.append(" ".join(sentences[mid:]).strip())
        else:
            final.append(s)
    return final

# ============================================================
# 2. SCENE CLASSIFIER
# ============================================================

def classify_scene(text):
    lower = text.lower()
    has_moses = any(w in lower for w in ["moses", "prophet", "yusha"])
    has_khidr = any(w in lower for w in ["khidr", "khidr", "al-khidr"])
    has_qareen = any(w in lower for w in ["qareen", "shadow", "whisper", "i'm the", "my job"])
    has_pharaoh = any(w in lower for w in ["pharaoh", "egypt", "firawn"])
    has_fish = any(w in lower for w in ["fish", "salted fish", "lunch", "spring of life"])
    has_boat = any(w in lower for w in ["ship", "boat", "board", "sea", "sail", "plank"])
    has_boy = any(w in lower for w in ["boy", "child", "kid", "murder", "innocent", "killed", "ended him"])
    has_wall = any(w in lower for w in ["wall", "town", "village", "city", "rebuilds", "wage"])
    has_reveal = any(w in lower for w in ["explanation", "reveal", "interpretation", "meaning", "lesson", "understanding"])
    has_journey = any(w in lower for w in ["journey", "travel", "quest", "road", "path", "walk", "follow"])

    if has_khidr and has_moses:
        return "meeting"
    if has_boat or "ship" in lower:
        return "ship"
    if has_fish:
        return "fish"
    if has_boy:
        return "boy"
    if has_wall:
        return "wall"
    if has_reveal:
        return "reveal"
    if has_journey:
        return "journey"
    if has_moses:
        return "moses"
    if has_khidr:
        return "khidr"
    if has_pharaoh:
        return "pharaoh"
    if has_qareen:
        return "qareen"
    return "general"

# ============================================================
# 3. SKETCH IMAGE GENERATOR (v3 enhanced with AI bg support)
# ============================================================

def generate_sketch_image(scene_type, voiceover_text, output_path, seed=0,
                          is_title=False, ai_bg_path=None):
    """Generate a sketch-style scene image.
    If ai_bg_path is provided, use AI backdrop + lighter sketch filter.
    """
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont, ImageFilter

    rng = random.Random(seed)
    W, H = VIDEO_WIDTH, VIDEO_HEIGHT
    CX, CY = W//2, H//2

    # ==================== COLOR PALETTE ====================
    palettes = {
        "dark":       {"bg": (10, 8, 20),  "fg": (70, 55, 85),  "lt": (200, 170, 130), "gl": (180, 100, 40)},
        "ocean":      {"bg": (15, 25, 50),  "fg": (50, 80, 110), "lt": (200, 180, 130), "gl": (200, 170, 100)},
        "desert":     {"bg": (40, 30, 20),  "fg": (100, 80, 55), "lt": (230, 210, 170), "gl": (210, 185, 120)},
        "mystic":     {"bg": (20, 15, 35),  "fg": (80, 60, 120), "lt": (200, 180, 230), "gl": (170, 140, 210)},
        "tragic":     {"bg": (25, 10, 15),  "fg": (80, 30, 35),  "lt": (220, 150, 130), "gl": (200, 90, 70)},
        "revelation": {"bg": (15, 20, 40),  "fg": (60, 70, 120), "lt": (255, 240, 200), "gl": (240, 220, 160)},
        "journey":    {"bg": (35, 30, 25),  "fg": (85, 75, 55),  "lt": (220, 205, 180), "gl": (200, 185, 150)},
        "gold":       {"bg": (30, 25, 10),  "fg": (80, 70, 30),  "lt": (240, 215, 140), "gl": (220, 190, 100)},
        "neutral":    {"bg": (25, 22, 30),  "fg": (70, 60, 75),  "lt": (210, 190, 170), "gl": (190, 170, 150)},
    }

    pal = palettes["mystic"] if is_title else {
        "ship": palettes["ocean"], "fish": palettes["ocean"],
        "boy": palettes["tragic"], "wall": palettes["desert"],
        "reveal": palettes["revelation"],
        "khidr": palettes["mystic"], "meeting": palettes["mystic"],
        "moses": palettes["journey"], "journey": palettes["journey"],
        "qareen": palettes["dark"], "pharaoh": palettes["gold"],
        "general": palettes["neutral"],
    }.get(scene_type, palettes["neutral"])

    bg_c, fg_c, lt_c, gl_c = pal["bg"], pal["fg"], pal["lt"], pal["gl"]

    # ==================== CANVAS ====================
    if ai_bg_path and os.path.exists(ai_bg_path):
        canvas = Image.open(ai_bg_path).convert("RGB")
        # Soft procedural gradient blend for atmosphere
        gradient = Image.new("RGB", (W, H), bg_c)
        gd = ImageDraw.Draw(gradient)
        for y in range(H):
            t = y / H
            if t < 0.25:
                t2 = t / 0.25
                c = tuple(int(bg_c[i] * (1 - t2) + min(bg_c[i] + 35, 255) * t2) for i in range(3))
            elif t < 0.6:
                c = tuple(int(min(bg_c[i] + 35, 255)) for i in range(3))
            else:
                t2 = (t - 0.6) / 0.4
                c = tuple(int(min(bg_c[i] + 35, 255) * (1 - t2) + fg_c[i] * 0.4 * t2) for i in range(3))
            gd.line([(0, y), (W, y)], fill=c)
        canvas = Image.blend(canvas, gradient, 0.15)
    else:
        canvas = Image.new("RGB", (W, H), bg_c)
        for y in range(H):
            t = y / H
            if t < 0.25:
                t2 = t / 0.25
                c = tuple(int(bg_c[i] * (1 - t2) + min(bg_c[i] + 35, 255) * t2) for i in range(3))
            elif t < 0.6:
                c = tuple(int(min(bg_c[i] + 35, 255)) for i in range(3))
            else:
                t2 = (t - 0.6) / 0.4
                c = tuple(int(min(bg_c[i] + 35, 255) * (1 - t2) + fg_c[i] * 0.4 * t2) for i in range(3))
            draw.line([(0, y), (W, y)], fill=c)

    draw = ImageDraw.Draw(canvas)

    # ---- Paper texture ----
    noise_intensity = 8 if ai_bg_path else 25
    noise = Image.fromarray(
        np.random.randint(0, noise_intensity, (H, W), dtype=np.uint8).astype(np.uint8), mode="L"
    )
    noise = noise.filter(ImageFilter.GaussianBlur(1.0))
    canvas = Image.blend(canvas, Image.merge("RGB", [noise]*3), 0.08 if ai_bg_path else 0.04)

    # ==================== DRAW HELPERS ====================
    def wobbly(pts, color, width=2, wobble=3, alpha=255):
        if len(pts) < 2:
            return
        smooth = []
        for i in range(len(pts) - 1):
            steps = max(abs(pts[i+1][0]-pts[i][0]), abs(pts[i+1][1]-pts[i][1])) // 3 + 1
            for s in range(steps):
                t = s / max(steps - 1, 1)
                x = int(pts[i][0] + (pts[i+1][0]-pts[i][0]) * t + rng.randint(-wobble, wobble))
                y = int(pts[i][1] + (pts[i+1][1]-pts[i][1]) * t + rng.randint(-wobble, wobble))
                smooth.append((x, y))
        if alpha < 255:
            overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            od.line(smooth, fill=(*color, alpha), width=width)
            nonlocal canvas
            canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
        else:
            draw.line(smooth, fill=color, width=width)

    def circle(cx, cy, r, color, width=2, wobble_amt=2, alpha=255):
        pts = [(int(cx + r * math.cos(2*math.pi*i/36) + rng.randint(-wobble_amt, wobble_amt)),
                int(cy + r * math.sin(2*math.pi*i/36) + rng.randint(-wobble_amt, wobble_amt))) for i in range(37)]
        if alpha < 255:
            overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            od.line(pts, fill=(*color, alpha), width=width)
            nonlocal canvas
            canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
        else:
            draw.line(pts, fill=color, width=width)

    def fill_poly(pts, color, alpha=60):
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.polygon(pts, fill=(*color, alpha))
        nonlocal canvas
        canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")

    def draw_figure(cx, cy, scale=1.0, color=(200, 180, 150), head_color=None, width=3):
        s = scale
        hc = head_color or color
        head_r = int(18 * s)
        head_y = cy - int(160 * s)
        circle(cx, head_y, head_r, hc, max(2, int(width * s)))
        wobbly([(cx, head_y + head_r), (cx, cy - int(130 * s))], color, width=max(1, int(width*s)))
        t_top = cy - int(130 * s)
        t_bot = cy - int(40 * s)
        tw_top = int(20 * s)
        tw_bot = int(35 * s)
        torso = [(cx - tw_top, t_top), (cx + tw_top, t_top),
                 (cx + tw_bot, t_bot), (cx - tw_bot, t_bot)]
        wobbly(torso + [torso[0]], color, width=max(1, int(width*s-1)))
        shoulder_y = cy - int(120 * s)
        wobbly([(cx - tw_top - 5, shoulder_y), (cx - int(50 * s), cy - int(80 * s)),
                (cx - int(40 * s), cy - int(20 * s))], color, width=max(1, int(width*s)))
        wobbly([(cx + tw_top + 5, shoulder_y), (cx + int(50 * s), cy - int(80 * s)),
                (cx + int(40 * s), cy - int(20 * s))], color, width=max(1, int(width*s)))
        wobbly([(cx - tw_bot//2, t_bot), (cx - int(25 * s), cy)], color, width=max(1, int(width*s)))
        wobbly([(cx + tw_bot//2, t_bot), (cx + int(25 * s), cy)], color, width=max(1, int(width*s)))
        return cx, head_y

    def draw_robed_figure(cx, cy, scale=1.0, color=(200, 180, 150), robe_color=None, aura_color=None):
        s = scale
        head_r = int(22 * s)
        head_y = cy - int(180 * s)
        circle(cx, head_y, head_r, color, max(2, int(3*s)))
        beard_pts = [(cx - head_r, head_y + 5),
                     (cx - head_r - 5, head_y + head_r + int(10*s)),
                     (cx, head_y + head_r + int(15*s)),
                     (cx + head_r + 5, head_y + head_r + int(10*s)),
                     (cx + head_r, head_y + 5)]
        wobbly(beard_pts, color, width=max(1, int(2*s)))
        rc = robe_color or (180, 160, 120)
        rob_top = cy - int(130 * s)
        rob_bot = cy
        rw_top = int(30 * s)
        rw_bot = int(65 * s)
        robe = [(cx - rw_top, rob_top), (cx + rw_top, rob_top),
                (cx + rw_bot, rob_bot), (cx - rw_bot, rob_bot)]
        wobbly(robe + [robe[0]], rc, width=max(1, int(3*s)))
        fill_poly(robe, rc, alpha=25)
        wobbly([(cx - rw_top, rob_top + int(10*s)), (cx - rw_bot//2, rob_bot - int(30*s))],
               rc, width=max(1, int(2*s)))
        wobbly([(cx + rw_top, rob_top + int(10*s)), (cx + rw_bot//2, rob_bot - int(30*s))],
               rc, width=max(1, int(2*s)))
        staff_color = (160, 140, 100)
        wobbly([(cx - rw_bot//2 + int(5*s), rob_bot), (cx - rw_bot//2 - int(20*s), rob_bot - int(250*s))],
               staff_color, width=max(2, int(4*s)))
        if aura_color:
            for r in range(int(40*s), int(100*s), int(15*s)):
                circle(cx, head_y, r, aura_color, width=1, wobble_amt=3)
        return cx, head_y

    def draw_clouds(y_base, count=5, color=(60, 55, 70)):
        for _ in range(count):
            r = rng.randint(40, 120)
            x = rng.randint(0, W)
            y = y_base + rng.randint(-30, 30)
            circle(x, y, r, color, width=1, wobble_amt=5)
            circle(x + rng.randint(20, 60), y + rng.randint(-20, 20), rng.randint(30, 80), color, width=1, wobble_amt=4)
            circle(x - rng.randint(20, 50), y + rng.randint(-10, 10), rng.randint(25, 60), color, width=1, wobble_amt=3)

    def draw_mountains(base_y, count=5, color=(50, 45, 55)):
        for i in range(count):
            mx = i * (W // count) - rng.randint(0, 50)
            mh = rng.randint(150, 350)
            mw = rng.randint(120, 250)
            pts = [(mx - mw, base_y), (mx + rng.randint(-30, 30), base_y - mh), (mx + mw, base_y)]
            wobbly(pts, color, width=1, wobble=4)
            snow_y = base_y - mh + int(mh * 0.15)
            snow_pts = [(mx - int(mw*0.2), snow_y), (mx, base_y - mh - int(mh*0.05)),
                        (mx + int(mw*0.2), snow_y)]
            wobbly(snow_pts, (180, 185, 190), width=1, wobble=3)

    def draw_light_rays(from_x, from_y, count=9, color=(255, 240, 200), spread=60, max_alpha=40):
        for i in range(count):
            angle = -spread/2 + spread * i / (count - 1)
            rad = math.radians(angle)
            for step in range(0, H, 15):
                x = int(from_x + step * math.sin(rad))
                y = from_y + step
                if 0 <= x < W and 0 <= y < H:
                    alpha = max(0, max_alpha - int(step * 0.12))
                    if alpha > 5:
                        draw.line([(x, y), (x, y+3)], fill=(*color, alpha), width=rng.randint(2, 5))

    def draw_stars(count=80):
        for _ in range(count):
            sx, sy = rng.randint(0, W), rng.randint(0, H//2)
            sr = rng.uniform(0.3, 2.5)
            b = rng.randint(80, 220)
            draw.ellipse([sx-sr, sy-sr, sx+sr, sy+sr], fill=(b, b, int(b*0.9)))

    def draw_ground(from_y, to_y, color=(30, 28, 25)):
        for y in range(from_y, to_y):
            t = (y - from_y) / (to_y - from_y)
            c = tuple(int(color[i] * (1 - t*0.3)) for i in range(3))
            draw.line([(0, y), (W, y)], fill=c)

    # ==================== STARS ====================
    if not is_title:
        draw_stars(40 if scene_type in ("wall", "boy", "ship") else 70)

    # ==================== TITLE CARD ====================
    if is_title:
        for r in range(100, 550, 30):
            circle(CX, CY - 50, r, (55, 45, 75), width=1, wobble_amt=0)
        for r in range(100, 550, 60):
            circle(CX, CY - 50, r, (75, 60, 95), width=2, wobble_amt=3)
        for i in range(4):
            radius = 250 - i * 50
            circle(CX, CY - 50, radius, tuple(min(gl_c[j] + i*20, 255) for j in range(3)), width=3, wobble_amt=4)

    # ==================== SCENE: SHIP ====================
    if scene_type == "ship":
        draw_clouds(H//4, count=8, color=(40, 35, 45))
        for _ in range(2):
            lx = rng.randint(100, W-100)
            pts = [(lx, 0)]
            for _ in range(rng.randint(4, 8)):
                pts.append((lx + rng.randint(-30, 30), pts[-1][1] + rng.randint(20, 60)))
            wobbly(pts, (200, 200, 220), width=2, wobble=1, alpha=180)
        for wy in range(H-200, H, 8):
            pts = [(x, int(wy + 20 * math.sin(x * 0.02 + rng.random() * 5))) for x in range(0, W, 4)]
            wobbly(pts, (60, 70, 90), width=1, wobble=2)
        hull_y = H - 320
        hull = [(CX - 250, hull_y), (CX + 250, hull_y),
                (CX + 200, hull_y + 180), (CX - 200, hull_y + 180)]
        wobbly(hull + [hull[0]], lt_c, width=4, wobble=4)
        for row in range(4):
            y = hull_y + 45 * row
            wobbly([(CX - 230 + row*10, y), (CX + 230 - row*10, y)], (170, 155, 110), width=1, wobble=2)
        for mast_x, mast_h in [(CX - 80, 320), (CX + 60, 280)]:
            wobbly([(mast_x, hull_y), (mast_x, hull_y - mast_h)], lt_c, width=3, wobble=2)
            sail_w = 90
            sail = [(mast_x, hull_y - mast_h + 20), (mast_x + sail_w, hull_y - mast_h//2), (mast_x, hull_y - mast_h//2 + 20)]
            wobbly(sail + [sail[0]], lt_c, width=2, wobble=3)
            sail2 = [(mast_x, hull_y - mast_h//2 + 10), (mast_x + sail_w - 20, hull_y - 40), (mast_x, hull_y - 30)]
            wobbly(sail2 + [sail2[0]], lt_c, width=2, wobble=3)
        for rx in [CX - 80, CX + 60]:
            wobbly([(rx, hull_y - 20), (CX, hull_y - 150)], (100, 90, 70), width=1, wobble=2)
        fx, fy = CX - 120, hull_y - 20
        circle(fx, fy - 25, 14, lt_c, 2)
        wobbly([(fx - 8, fy - 10), (fx + 8, fy - 10), (fx + 12, fy + 40), (fx - 12, fy + 40)], lt_c, width=2, wobble=3)
        wobbly([(fx + 12, fy - 5), (fx + 40, fy - 50)], lt_c, width=3, wobble=2)
        wobbly([(fx + 35, fy - 55), (fx + 45, fy - 45), (fx + 30, fy - 40), (fx + 35, fy - 55)], gl_c, width=2, wobble=2)
        for _ in range(10):
            sx = rng.randint(0, W)
            sy = H - rng.randint(50, 200)
            wobbly([(sx, sy), (sx + rng.randint(-15, 15), sy - rng.randint(5, 20))], (150, 170, 190), width=1, wobble=1)

    # ==================== SCENE: FISH / SPRING ====================
    elif scene_type == "fish":
        draw_mountains(H//2, count=7, color=(35, 35, 40))
        draw_ground(H-500, H, color=(25, 30, 25))
        for y in range(H-450, H-200):
            t = (y - (H-450)) / 250
            c = tuple(int(20*(1-t) + 60*t) for _ in range(3))
            draw.line([(CX - 150, y), (CX + 150, y)], fill=c)
        for i in range(6):
            rx, ry = CX, H - 350 + i * 25
            circle(rx, ry, 35 + i * 12, (80, 150, 180), width=1, wobble_amt=3)
        fish_pts = [(CX - 90, H - 450), (CX - 30, H - 520), (CX + 30, H - 490),
                    (CX + 90, H - 430), (CX + 70, H - 420), (CX + 20, H - 470),
                    (CX - 20, H - 500), (CX - 80, H - 440)]
        wobbly(fish_pts + [fish_pts[0]], lt_c, width=3, wobble=5)
        wobbly([(CX - 90, H - 450), (CX - 130, H - 470), (CX - 100, H - 435)], lt_c, width=2, wobble=4)
        circle(CX - 180, H - 250, 70, fg_c, width=3, wobble_amt=5)
        circle(CX - 150, H - 280, 40, fg_c, width=2, wobble_amt=3)
        for y in range(H - 550, H - 350, 8):
            x_off = int(40 * math.sin(y * 0.04))
            wobbly([(CX - 120 + x_off, y), (CX + 120 + x_off, y)], (70, 90, 120), width=1, wobble=1)
        fx1, fy1 = CX - 100, H - 300
        wobbly([(fx1 - 15, fy1 - 5), (fx1, fy1 - 15), (fx1 + 15, fy1 - 5),
                (fx1 + 20, fy1 + 10), (fx1 - 20, fy1 + 10)], lt_c, width=2, wobble=4)
        fx2, fy2 = CX + 80, H - 290
        wobbly([(fx2 - 15, fy2 - 5), (fx2, fy2 - 12), (fx2 + 15, fy2 - 5),
                (fx2 + 20, fy2 + 10), (fx2 - 20, fy2 + 10)], lt_c, width=2, wobble=4)

    # ==================== SCENE: BOY ====================
    elif scene_type == "boy":
        if not ai_bg_path:
            for y in range(H):
                t = y / H
                c = (int(25*(1-t) + 10*t), int(15*(1-t) + 8*t), int(20*(1-t) + 12*t))
                draw.line([(0, y), (W, y)], fill=c)
        for y in range(H//2, H):
            t = (y - H//2) / (H//2)
            c = tuple(int(25*(1-t) + 45*t) for _ in range(3))
            draw.line([(0, y), (W, y)], fill=c)
        for _ in range(30):
            gx = rng.randint(0, W)
            gy = H//2 + rng.randint(20, H//2-20)
            wobbly([(gx, gy), (gx + rng.randint(-5, 5), gy - rng.randint(10, 25))], (40, 55, 35), width=1, wobble=2)
        bx, by = CX - 50, H - 300
        circle(bx, by - 30, 16, lt_c, 2)
        body = [(bx - 10, by - 15), (bx + 10, by - 15), (bx + 15, by + 55), (bx - 15, by + 55)]
        wobbly(body + [body[0]], lt_c, width=2, wobble=3)
        wobbly([(bx - 10, by), (bx - 30, by - 20)], lt_c, width=2, wobble=3)
        wobbly([(bx + 10, by), (bx + 30, by - 15)], lt_c, width=2, wobble=3)
        kx, ky = W - 150, H - 300
        circle(kx, ky - 35, 22, gl_c, 3, wobble_amt=2)
        body_k = [(kx - 16, ky - 18), (kx + 16, ky - 18), (kx + 24, ky + 70), (kx - 24, ky + 70)]
        wobbly(body_k + [body_k[0]], gl_c, width=3, wobble=3)
        cloak_pts = [(kx - 20, ky - 10), (kx - 35, ky + 50), (kx - 30, ky + 70),
                     (kx + 30, ky + 70), (kx + 35, ky + 50), (kx + 20, ky - 10)]
        fill_poly(cloak_pts, (60, 100, 70), alpha=25)
        for i in range(5):
            sx = kx - i * 25
            sy = ky - i * 15
            wobbly([(sx, sy), (bx, by)], (180, 50, 50), width=1, wobble=6, alpha=100 - i*15)
        for _ in range(3):
            dx = rng.randint(50, W-50)
            wobbly([(dx, H-50), (dx + rng.randint(-20, 20), H-50 - rng.randint(10, 30))], (80, 25, 30), width=2, wobble=3)

    # ==================== SCENE: WALL ====================
    elif scene_type == "wall":
        for i in range(5):
            bx = i * 220 - 50
            by = H//3 + rng.randint(-10, 30)
            bw, bh = rng.randint(60, 100), rng.randint(80, 150)
            b_pts = [(bx, by), (bx + bw, by), (bx + bw, by + bh), (bx, by + bh)]
            wobbly(b_pts + [b_pts[0]], (55, 45, 40), width=1, wobble=2)
        wall_l, wall_r = W//4, 3*W//4
        wall_pts = [(wall_l, H//3), (wall_r, H//3), (wall_r + 25, 2*H//3 + 30), (wall_l - 25, 2*H//3 + 30)]
        wobbly(wall_pts + [wall_pts[0]], pal["lt"], width=4, wobble=5)
        brick_h = (2*H//3 - H//3) // 10
        for row in range(10):
            y = H//3 + brick_h * row
            x_off = (row % 2) * 30
            wobbly([(wall_l - 20 + x_off, y), (wall_r + 20 + x_off, y)], (140, 120, 80), width=1, wobble=2)
            for col in range(6):
                bx = wall_l + col * 90 + x_off * (row % 2)
                by = y
                wobbly([(bx, y), (bx, min(y + brick_h, 2*H//3 + 30))], (140, 120, 80), width=1, wobble=1)
        for _ in range(6):
            cx = rng.randint(wall_l + 30, wall_r - 30)
            cy = rng.randint(H//3 + 30, 2*H//3)
            wobbly([(cx, cy), (cx + rng.randint(-40, 40), cy + rng.randint(30, 70))], (200, 180, 140), width=1, wobble=4)
        fx, fy = CX, 2*H//3 + 40
        circle(fx, fy - 35, 24, lt_c, 3)
        body_k = [(fx - 18, fy - 18), (fx + 18, fy - 18), (fx + 26, fy + 75), (fx - 26, fy + 75)]
        wobbly(body_k + [body_k[0]], lt_c, width=3, wobble=3)
        wobbly([(fx + 18, fy - 5), (fx + 60, fy - 30)], lt_c, width=3, wobble=3)
        mx, my = CX - 200, 2*H//3 + 40
        circle(mx, my - 30, 20, lt_c, 2)
        body_m = [(mx - 14, my - 15), (mx + 14, my - 15), (mx + 20, my + 65), (mx - 20, my + 65)]
        wobbly(body_m + [body_m[0]], lt_c, width=2, wobble=3)

    # ==================== SCENE: MEETING / KHIDR & MOSES ====================
    elif scene_type in ("meeting", "khidr", "moses"):
        draw_mountains(H//2 + 50, count=5, color=(45, 40, 50))
        for y in range(H//2 + 100, H):
            x_off = int(100 * (1 - (y - (H//2 + 100)) / (H - H//2 - 100)))
            c = tuple(int(40 * (1 - (y-(H//2+100))/(H-H//2-100)) + 30 * ((y-(H//2+100))/(H-H//2-100))) for _ in range(3))
            draw.line([(CX - x_off, y), (CX + x_off, y)], fill=c, width=1)
        mx, my = CX - 180, H - 200
        draw_robed_figure(mx, my, scale=1.0, color=lt_c, robe_color=(180, 170, 140), aura_color=(200, 200, 150))
        kx, ky = CX + 180, H - 200
        draw_robed_figure(kx, ky, scale=1.0, color=gl_c, robe_color=(60, 110, 75), aura_color=(120, 80, 160))
        wobbly([(CX - 300, H - 180), (CX + 300, H - 180)], (55, 50, 45), width=2, wobble=4)

    # ==================== SCENE: REVEAL ====================
    elif scene_type == "reveal":
        draw_stars(120)
        draw_light_rays(CX, -50, count=13, color=(255, 240, 200), spread=80, max_alpha=50)
        for r in range(30, 300, 20):
            circle(CX, CY, r, gl_c, width=1, wobble_amt=4)
        for r in range(50, 280, 40):
            circle(CX, CY, r, (255, 255, 200), width=2, wobble_amt=2)
        for i in range(8):
            a = 2 * math.pi * i / 8
            px = CX + int(170 * math.cos(a))
            py = CY + int(170 * math.sin(a))
            tri = [(px, py - 15), (px - 12, py + 8), (px + 12, py + 8)]
            wobbly(tri + [tri[0]], lt_c, width=2, wobble=3)
        circle(CX, CY, 40, (255, 250, 230), width=3, wobble_amt=1)

    # ==================== SCENE: QAREEN / SHADOW ====================
    elif scene_type == "qareen":
        if not ai_bg_path:
            for y in range(H):
                t = y / H
                r = int(10 * (1 - t) + 15 * t)
                g = int(8 * (1 - t) + 10 * t)
                b = int(20 * (1 - t) + 30 * t)
                draw.line([(0, y), (W, y)], fill=(r, g, b))
        draw_stars(30)
        sx, sy = W - 120, H - 150
        shadow_pts = [(sx - 50, sy - 80), (sx + 50, sy - 80), (sx + 60, sy + 200), (sx - 60, sy + 200)]
        fill_poly(shadow_pts, (60, 50, 80), alpha=30)
        circle(sx, sy - 110, 40, (70, 60, 90), width=2, wobble_amt=4)
        circle(sx - 12, sy - 115, 5, gl_c, width=1)
        circle(sx + 12, sy - 115, 5, gl_c, width=1)
        fx, fy = CX - 50, H - 100
        draw_robed_figure(fx, fy, scale=0.9, color=lt_c, robe_color=(170, 160, 130), aura_color=None)
        for i in range(7):
            sx2 = sx - 50 + i * 10
            sy2 = sy - i * 25
            wobbly([(sx2, sy2), (fx, fy - 50 - i * 10)], gl_c, width=1, wobble=7, alpha=120 - i*12)
        circle(CX + 100, H - 50, 60, (80, 20, 20), width=1, wobble_amt=5, alpha=60)

    # ==================== SCENE: JOURNEY ====================
    elif scene_type == "journey":
        if not ai_bg_path:
            for y in range(H//2):
                t = y / (H//2)
                c = tuple(int(35*(1-t) + 60*t) for _ in range(3))
                draw.line([(0, y), (W, y)], fill=c)
        draw_mountains(H//2, count=6, color=(55, 50, 60))
        draw_ground(H//2 + 50, H, color=(45, 40, 35))
        for y in range(H//2 + 100, H):
            x_off = int(150 * (1 - (y - (H//2 + 100)) / (H - H//2 - 100)))
            draw.line([(CX - x_off, y), (CX + x_off, y)], fill=(55, 48, 40), width=3)
        sun_x, sun_y = W - 120, 120
        circle(sun_x, sun_y, 55, gl_c, width=3, wobble_amt=2)
        for r in range(60, 130, 15):
            circle(sun_x, sun_y, r, gl_c, width=1, wobble_amt=3, alpha=150)
        for fx, _ in [(CX - 60, 0), (CX + 60, 0)]:
            draw_figure(fx, H - 220, scale=0.8, color=lt_c, head_color=lt_c, width=2)
        for _ in range(5):
            bx = rng.randint(100, W-100)
            by = rng.randint(100, H//3)
            wobbly([(bx, by), (bx + 15, by - 8), (bx + 30, by)], (100, 95, 90), width=1, wobble=1)
            wobbly([(bx + 30, by), (bx + 40, by - 5), (bx + 55, by)], (100, 95, 90), width=1, wobble=1)

    # ==================== SCENE: PHARAOH ====================
    elif scene_type == "pharaoh":
        if not ai_bg_path:
            for y in range(H):
                t = y / H
                c = tuple(int(35*(1-t) + 45*t) for _ in range(3))
                draw.line([(0, y), (W, y)], fill=c)
        for i in range(4):
            cx2 = 100 + i * 300
            col_pts = [(cx2 - 25, 80), (cx2 + 25, 80), (cx2 + 25, H - 100), (cx2 - 25, H - 100)]
            wobbly(col_pts + [col_pts[0]], gl_c, width=3, wobble=3)
            circle(cx2, 80, 35, gl_c, width=2)
            for _ in range(3):
                hx = cx2 + rng.randint(-15, 15)
                hy = rng.randint(200, H-200)
                wobbly([(hx, hy), (hx + 5, hy - 8), (hx + 12, hy)], (150, 130, 80), width=1, wobble=1)
        throne = [(CX - 80, H - 350), (CX + 80, H - 350), (CX + 100, H - 200), (CX - 100, H - 200)]
        wobbly(throne + [throne[0]], gl_c, width=3, wobble=4)
        wobbly([(CX - 80, H - 350), (CX - 80, H - 450), (CX + 80, H - 450), (CX + 80, H - 350)], gl_c, width=2, wobble=3)
        mx, my = CX - 200, H - 120
        draw_robed_figure(mx, my, scale=0.9, color=lt_c, robe_color=(180, 170, 140))
        px, py = CX + 200, H - 100
        draw_robed_figure(px, py, scale=1.1, color=gl_c, robe_color=(200, 180, 100), aura_color=(200, 180, 80))
        circle(px, py - 220, 25, gl_c, width=3)
        wobbly([(px - 18, py - 200), (px, py - 240), (px + 18, py - 200)], gl_c, width=2, wobble=2)

    # ==================== VIGNETTE ====================
    # Proper per-pixel radial vignette (darken edges, keep center bright)
    vignette = Image.new("L", (W, H), 0)
    vd = ImageDraw.Draw(vignette)
    max_r = min(W, H) // 2
    for r in range(max_r, 0, -1):
        v = int(100 * (1 - (r / max_r) ** 2.5))
        vd.ellipse([CX - r, CY - r, CX + r, CY + r], fill=v)
    vignette = vignette.filter(ImageFilter.GaussianBlur(max_r // 5))
    dark = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dark.putalpha(vignette)
    canvas = Image.alpha_composite(canvas.convert("RGBA"), dark).convert("RGB")

    # ==================== SKETCH FILTER ====================
    img_cv = cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)
    inv = 255 - gray
    blur = cv2.GaussianBlur(inv, (21, 21), 0)
    pencil = cv2.divide(gray.astype(np.float32), (255 - blur.astype(np.float32) + 1e-6), scale=256)
    pencil = np.clip(pencil, 0, 255).astype(np.uint8)
    hatch = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 31, 5)
    hatch = cv2.bitwise_not(hatch)
    hatch = cv2.GaussianBlur(hatch, (3, 3), 0)
    hatch_color = cv2.cvtColor(hatch, cv2.COLOR_GRAY2BGR)
    tone = cv2.applyColorMap(cv2.convertScaleAbs(gray, alpha=0.25), cv2.COLORMAP_BONE)
    pencil_color = cv2.cvtColor(pencil, cv2.COLOR_GRAY2BGR)
    if ai_bg_path:
        # Preserve more AI background; lighter sketch overlay
        blend = cv2.addWeighted(img_cv, 0.75, pencil_color, 0.18, 0)
        blend = cv2.addWeighted(blend, 0.92, hatch_color, 0.07, 0)
        blend = cv2.addWeighted(blend, 0.92, tone, 0.07, 0)
    else:
        # Procedural-only: stronger sketch effect
        blend = cv2.addWeighted(img_cv, 0.10, pencil_color, 0.60, 0)
        blend = cv2.addWeighted(blend, 0.85, hatch_color, 0.15, 0)
        blend = cv2.addWeighted(blend, 0.85, tone, 0.15, 0)
    canvas = Image.fromarray(cv2.cvtColor(blend, cv2.COLOR_BGR2RGB))

    # ==================== TEXT OVERLAY ====================
    if is_title:
        try:
            font_info = get_best_font()
            if font_info:
                font_path = font_info[0]
                font_title = ImageFont.truetype(font_path, 72)
                font_sub = ImageFont.truetype(font_path, 48)
                font_small = ImageFont.truetype(font_path, 28)
                bar = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                bd = ImageDraw.Draw(bar)
                bd.rounded_rectangle([(40, CY - 150), (W - 40, CY + 90)], radius=16, fill=(0, 0, 0, 160))
                canvas = Image.alpha_composite(canvas.convert("RGBA"), bar).convert("RGB")
                draw2 = ImageDraw.Draw(canvas)
                tb = draw2.textbbox((0, 0), "THE STORY OF THE", font=font_title)
                tx = (W - (tb[2]-tb[0]))//2
                draw2.text((tx + 2, CY - 128), "THE STORY OF THE", font=font_title, fill=(30, 20, 60))
                draw2.text((tx, CY - 130), "THE STORY OF THE", font=font_title, fill=(220, 210, 250))
                sb = draw2.textbbox((0, 0), "SHADOWLESS SHADOW", font=font_sub)
                sx = (W - (sb[2]-sb[0]))//2
                draw2.text((sx + 2, CY - 18), "SHADOWLESS SHADOW", font=font_sub, fill=(30, 20, 60))
                draw2.text((sx, CY - 20), "SHADOWLESS SHADOW", font=font_sub, fill=(250, 240, 255))
                ib = draw2.textbbox((0, 0), "A Qareen's Tale  .  Surah Al-Kahf", font=font_small)
                draw2.text(((W-(ib[2]-ib[0]))//2, H-250), "A Qareen's Tale  .  Surah Al-Kahf",
                          font=font_small, fill=(160, 140, 180))
        except Exception as e:
            log(f"Title text: {e}")

    canvas.save(output_path, "JPEG", quality=92)
    log(f"Image: {output_path.name} ({scene_type}){' [AI bg]' if ai_bg_path else ''}")


# ============================================================
# 5. TTS + AUDIO
# ============================================================

def edge_tts_generate(text, voice, output_path):
    """Generate TTS audio using edge-tts."""
    import edge_tts
    import asyncio
    try:
        asyncio.run(edge_tts.Communicate(text, voice).save(str(output_path)))
    except Exception as e:
        log(f"TTS error: {e}")
        raise

def get_mp3_duration(path):
    """Get MP3 duration via ffprobe."""
    result = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], capture_output=True, text=True, timeout=30)
    return float(result.stdout.strip() or 1.0)

# ============================================================
# 6. SUBTITLE SRT GENERATION
# ============================================================

def fmt_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"

def create_subtitle_srt(text, total_sec, output_path, max_chars=35):
    """Create SRT with full text wrapped to max_chars.
    Splits into two alternating blocks when text exceeds 4 lines.
    """
    lines = text.strip().split("\n")
    wrapped = []
    for line in lines:
        wrapped.extend(textwrap.wrap(line, width=max_chars) or [""])
    srt_lines = []
    if len(wrapped) <= 4:
        srt_lines.append("1")
        srt_lines.append(f"{fmt_time(0)} --> {fmt_time(total_sec)}")
        srt_lines.append("\n".join(wrapped))
    else:
        mid = len(wrapped) // 2
        half_time = total_sec / 2
        srt_lines.append("1")
        srt_lines.append(f"{fmt_time(0)} --> {fmt_time(half_time)}")
        srt_lines.append("\n".join(wrapped[:mid]))
        srt_lines.append("")
        srt_lines.append("2")
        srt_lines.append(f"{fmt_time(half_time)} --> {fmt_time(total_sec)}")
        srt_lines.append("\n".join(wrapped[mid:]))
    srt_lines.append("")
    with open(output_path, "w") as f:
        f.write("\n".join(srt_lines))

# ============================================================
# 7. SCENE COMPILATION with Ken Burns + subtitles
# ============================================================

def compile_scene_kenburns(image_path, audio_path, srt_path, output_path,
                           scene_num, duration, subtitle_font=None,
                           pan_x="0", pan_y="0", zoom_start=1.0, zoom_end=1.05):
    """Encode a scene with Ken Burns pan/zoom + subtitle overlay."""
    n_frames = max(int(FPS * duration), 1)
    zoom_expr = f"({zoom_start})+({zoom_end}-{zoom_start})*(on-1)/max(1,{n_frames}-1)"
    x_expr = f"iw/2+({pan_x})*(on-1)/max(1,{n_frames}-1)"
    y_expr = f"ih/2+({pan_y})*(on-1)/max(1,{n_frames}-1)"

    if subtitle_font:
        real_sub = os.path.realpath(subtitle_font)
        match_font = next((f for f in FONT_CHOICES if os.path.realpath(f[0]) == real_sub), None)
    else:
        match_font = None
    if not match_font:
        match_font = get_best_font()

    if match_font:
        ass_font_name, fonts_dir = match_font[1], match_font[2]
    else:
        ass_font_name, fonts_dir = "Sans", "/usr/share/fonts/truetype/dejavu"

    subtitle_style = (
        f"Alignment=2,FontSize=28,FontName={ass_font_name},"
        f"MarginV=80,"
        f"PrimaryCol=&H00FFFFFF,"
        f"SecondaryCol=&H00000000,"
        f"OutlineCol=&H00000000,"
        f"BorderStyle=1,Outline=2,Shadow=1,"
        f"BackColour=&H80000000"
    )

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1",
        "-i", str(image_path),
        "-i", str(audio_path),
        "-c:v", "libx264",
        "-tune", "stillimage",
        "-preset", "slow",
        "-crf", "18",
        "-c:a", "aac",
        "-b:a", "192k",
        "-pix_fmt", "yuv420p",
        "-vf",
        f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase:sws_flags=lanczos,"
        f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':d={n_frames}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:fps={FPS},"
        f"subtitles={srt_path}:fontsdir={fonts_dir}:force_style='{subtitle_style}'",
        "-ac", "1",
        "-ar", "24000",
        "-movflags", "+faststart",
        "-t", str(duration),
        "-shortest",
        str(output_path)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        log(f"FFmpeg error (scene {scene_num}): {result.stderr[-500:]}")
        raise subprocess.CalledProcessError(result.returncode, cmd)
    size_mb = os.path.getsize(output_path) / (1024*1024)
    log(f"Scene {scene_num}: {output_path.name} ({duration:.1f}s, {size_mb:.1f}MB)")

# ============================================================
# 8. CONCAT
# ============================================================

def xfade_pair(a_path, b_path, da, b_path2, db, output_path, fade_dur):
    """Merge two clips with xfade crossfade. Returns output duration."""
    offset = da - fade_dur
    cmd = [
        "ffmpeg", "-y",
        "-i", str(a_path), "-i", str(b_path2),
        "-filter_complex",
        f"[0:v][1:v]xfade=transition=fade:duration={fade_dur}:offset={offset}[vout];"
        f"[0:a][1:a]acrossfade=d={fade_dur}:c1=tri:c2=tri[aout]",
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-crf", "18", "-preset", "medium",
        "-c:a", "aac", "-b:a", "192k",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(output_path)
    ]
    log(f"    xfade {a_path.name} ({da:.1f}s) + {b_path2.name} ({db:.1f}s) @ {offset:.1f}s")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    if result.returncode != 0:
        log(f"    xfade error: {result.stderr[-500:]}")
        raise subprocess.CalledProcessError(result.returncode, cmd)
    return da + db - fade_dur


def concat_scenes(scene_files, durations, output_path, fade_dur=0.4):
    """Concatenate scenes with crossfade via binary-tree merge.
    Worst-case re-encode depth = ceil(log2(n)) instead of n-1.
    """
    n = len(scene_files)
    if n == 0:
        return
    if n == 1:
        shutil.copy(scene_files[0], output_path)
        return

    temp_dir = output_path.parent
    active = list(scene_files)
    active_dur = list(durations)
    merge_id = 0

    while len(active) > 1:
        next_round = []
        next_dur = []
        for i in range(0, len(active), 2):
            if i + 1 < len(active):
                merge_id += 1
                merged = temp_dir / f"_bmerge_{merge_id:04d}.mp4"
                new_dur = xfade_pair(active[i], active[i+1],
                                     active_dur[i], active[i+1],
                                     active_dur[i+1],
                                     merged, fade_dur)
                next_round.append(merged)
                next_dur.append(new_dur)
                # Clean up temp intermediates (not originals)
                if active[i] not in scene_files:
                    active[i].unlink(missing_ok=True)
                if active[i+1] not in scene_files:
                    active[i+1].unlink(missing_ok=True)
            else:
                next_round.append(active[i])
                next_dur.append(active_dur[i])
        active = next_round
        active_dur = next_dur
        log(f"  Round {merge_id}: {len(active)} segments remaining")

    shutil.move(str(active[0]), str(output_path))
    total_dur = sum(durations) - (n - 1) * fade_dur
    final_mb = os.path.getsize(output_path) / (1024 * 1024)
    log(f"Final video: {output_path.name} ({total_dur:.0f}s, {final_mb:.0f}MB)")

# ============================================================
# 9. MAIN PIPELINE
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="v4 AI-Enhanced Sketch Video Pipeline")
    parser.add_argument("--script-file", required=True, help="Path to script file")
    parser.add_argument("--output", default="./qareen_video_v4")
    parser.add_argument("--male-voice", default=MALE_VOICE)
    parser.add_argument("--female-voice", default=FEMALE_VOICE)
    parser.add_argument("--use-ai", action="store_true", help="Enable AI background generation via Pollinations.ai (free API, no key needed)")
    parser.add_argument("--ai-steps", type=int, default=4, help="AI diffusion steps (4=LCM fast, 8=higher quality)")
    parser.add_argument("--ai-resolution", type=str, default="768", help="AI generation resolution (e.g. 384, 512, 768, 1024, or 768x1024). Higher = better quality but slower API. Default 768.")
    args = parser.parse_args()

    with open(args.script_file) as f:
        script_text = f.read()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = output_dir / "temp"
    temp_dir.mkdir(exist_ok=True)

    # Find subtitle font
    font_info = get_best_font()
    subtitle_font = font_info[0] if font_info else None

    # Initialize AI background generator if requested
    ai_gen = None
    if args.use_ai:
        try:
            ai_res = tuple(int(x) for x in args.ai_resolution.split("x"))
            if len(ai_res) != 2:
                ai_res = (int(args.ai_resolution), int(args.ai_resolution))
        except ValueError:
            ai_res = (384, 384)
        ai_gen = AIBackgroundGenerator(
            cache_dir=output_dir / "ai_bg_cache",
            resolution=ai_res,
            steps=args.ai_steps
        )

    # STEP 1: Split
    log("=" * 60)
    log("STEP 1/5: Splitting script into granular scenes...")
    voiceover_texts = split_into_scenes(script_text)
    log(f"Split into {len(voiceover_texts)} scenes")

    # Determine narrators
    narrators = []
    for i, text in enumerate(voiceover_texts):
        lower = text.lower()
        is_qareen_voice = any(w in lower for w in
            ["be me", "my job", "i see", "i lay", "i'm", "i am", "my moment",
             "score one", "i've broken", "i'm doing", "i didn't",
             "my entire", "my defence", "good old times"])
        is_wisdom_voice = any(w in lower for w in
            ["lesson", "the test", "the truth", "peace", "stay tuned",
             "the air changes", "he lays it", "each reason"])
        if is_qareen_voice:
            narrators.append("male")
        elif is_wisdom_voice:
            narrators.append("female")
        else:
            narrators.append("male" if i % 2 == 0 else "female")

    # STEP 2: Generate images + TTS + subtitles
    log("=" * 60)
    log("STEP 2/5: Generating images, TTS, and subtitles...")

    # Title card
    log("Generating title card...")
    title_img = temp_dir / "title.jpg"
    generate_sketch_image("title", "The Story of the Shadowless Shadow",
                          title_img, seed=0, is_title=True,
                          ai_bg_path=ai_gen.generate("title", "A mystical cosmic scene with a glowing shadowless figure surrounded by ancient geometric patterns and celestial light") if ai_gen else None)

    # End card
    log("Generating end card...")
    end_img = temp_dir / "end.jpg"
    generate_sketch_image("reveal", "Subscribe for more tales from the unseen.",
                          end_img, seed=9999, is_title=True,
                          ai_bg_path=ai_gen.generate("end", "A peaceful glowing horizon with soft light breaking through clouds, ancient calligraphy fading into the sky") if ai_gen else None)

    scenes_meta = []
    for i, (text, narrator) in enumerate(zip(voiceover_texts, narrators)):
        sn = i + 1
        log(f"--- Scene {sn}/{len(voiceover_texts)} ---")
        scene_type = classify_scene(text)

        # AI background
        ai_bg = None
        if ai_gen:
            ai_bg = ai_gen.generate(scene_type, text)

        # Image
        img_path = temp_dir / f"s{i:04d}.jpg"
        generate_sketch_image(scene_type, text, img_path, seed=i*1000,
                              is_title=False, ai_bg_path=ai_bg)

        # TTS
        voice = args.male_voice if narrator == "male" else args.female_voice
        voice_label = "Andrew" if narrator == "male" else "Libby"
        tts_path = temp_dir / f"s{i:04d}.mp3"
        log(f"TTS: {voice_label} ({voice}) - {len(text.split())} words")
        edge_tts_generate(text, voice, tts_path)

        duration = get_mp3_duration(tts_path)

        # SRT subtitle
        srt_path = temp_dir / f"s{i:04d}.srt"
        create_subtitle_srt(text, duration, srt_path)

        scenes_meta.append({
            "index": i,
            "image": img_path,
            "audio": tts_path,
            "srt": srt_path,
            "voiceover": text,
            "narrator": narrator,
            "voice": voice,
            "scene_type": scene_type,
            "duration": duration
        })

    # STEP 3: Title/end audio
    log("=" * 60)
    log("STEP 3/5: Generating title/end card audio...")
    title_audio = temp_dir / "title.mp3"
    edge_tts_generate(
        "The Story of the Shadowless Shadow. A Qareen's Tale. Based on Surah Al Kahf.",
        args.male_voice, title_audio)
    title_duration = get_mp3_duration(title_audio)

    end_audio = temp_dir / "end.mp3"
    edge_tts_generate(
        "Peace. Every shadow has a purpose. Subscribe for more tales from the unseen.",
        args.female_voice, end_audio)
    end_duration = get_mp3_duration(end_audio)

    # STEP 4: Compile with Ken Burns + subtitles
    log("=" * 60)
    log("STEP 4/5: Compiling scenes (Ken Burns + subtitles)...")
    scene_videos = []
    scene_durations = []

    # Title
    title_srt = temp_dir / "title.srt"
    create_subtitle_srt("The Story of the Shadowless Shadow\nA Qareen\'s Tale \u2022 Surah Al-Kahf",
                        title_duration, title_srt)
    title_vid = temp_dir / "title_scene.mp4"
    log(f"Title card ({title_duration:.1f}s)")
    compile_scene_kenburns(title_img, title_audio, title_srt, title_vid, "T",
                           title_duration, subtitle_font=subtitle_font,
                           pan_x="20", pan_y="0", zoom_start=1.0, zoom_end=1.04)
    scene_videos.append(title_vid)
    scene_durations.append(title_duration)

    for meta in scenes_meta:
        sn = meta["index"] + 1
        vid_path = temp_dir / f"scene_{meta['index']:04d}.mp4"

        st = meta["scene_type"]
        if st in ("meeting", "khidr", "moses", "qareen"):
            px, py, zs, ze = "30", "-20", 1.0, 1.06
        elif st in ("ship", "journey"):
            px, py, zs, ze = "-20", "10", 1.0, 1.05
        elif st == "reveal":
            px, py, zs, ze = "0", "0", 1.0, 1.08
        elif st == "boy":
            px, py, zs, ze = "-20", "20", 1.05, 1.0
        else:
            px, py, zs, ze = "20", "-10", 1.0, 1.04

        compile_scene_kenburns(
            meta["image"], meta["audio"], meta["srt"], vid_path, sn,
            meta["duration"], subtitle_font=subtitle_font,
            pan_x=px, pan_y=py, zoom_start=zs, zoom_end=ze
        )
        scene_videos.append(vid_path)
        scene_durations.append(meta["duration"])

    # End card
    end_srt = temp_dir / "end.srt"
    create_subtitle_srt("Peace.\nEvery shadow has a purpose.\n\nSubscribe for more tales from the unseen.",
                        end_duration, end_srt)
    end_vid = temp_dir / "end_scene.mp4"
    log(f"End card ({end_duration:.1f}s)")
    compile_scene_kenburns(end_img, end_audio, end_srt, end_vid, "END",
                           end_duration, subtitle_font=subtitle_font,
                           pan_x="0", pan_y="0", zoom_start=1.0, zoom_end=1.03)
    scene_videos.append(end_vid)
    scene_durations.append(end_duration)

    # STEP 5: Concat
    log("=" * 60)
    log("STEP 5/5: Concatenating final video...")
    final_path = output_dir / "Shadowless_Shadow_v4.mp4"
    concat_scenes(scene_videos, scene_durations, final_path)

    # Cleanup temp scene videos
    for sv in scene_videos:
        sv.unlink(missing_ok=True)

    # Save metadata
    total_duration = title_duration + end_duration + sum(m["duration"] for m in scenes_meta)
    meta_output = [{
        "scene": m["index"]+1, "narrator": m["narrator"], "type": m["scene_type"],
        "duration_s": round(m["duration"], 1),
        "voiceover_preview": m["voiceover"][:80]
    } for m in scenes_meta]

    with open(output_dir / "scenes_v4.json", "w") as f:
        json.dump({
            "total_scenes": len(scenes_meta) + 2,
            "ai_backgrounds": bool(ai_gen),
            "title_s": round(title_duration, 1),
            "content_scenes": meta_output,
            "end_s": round(end_duration, 1),
            "total_s": round(total_duration, 1),
            "total_min": round(total_duration / 60, 1)
        }, f, indent=2)

    if ai_gen:
        ai_gen.close()

    log("=" * 60)
    log(f"DONE! -> {final_path}")
    log(f"Scenes: {len(scenes_meta)} content + title + end = {len(scenes_meta)+2} total")
    log(f"Duration: {total_duration:.0f}s = {total_duration/60:.1f} min")
    if ai_gen:
        stats = ai_gen.get_stats()
        log(f"AI backgrounds: ENABLED ({stats['cached']} cached)")
    else:
        log(f"AI backgrounds: disabled (procedural fallback)")
    log(f"Subtitles: SRT burned in (full text, synced to audio)")

if __name__ == "__main__":
    main()
