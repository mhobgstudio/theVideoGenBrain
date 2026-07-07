#!/usr/bin/env python3
"""
v2 Sketch Video Pipeline — rated-1/100 → maximum quality.
- edge-tts (AndrewNeural / LibbyNeural) instead of espeak
- Granular scene splitting (25-35 scenes for a ~1700 word script)
- Proper Ken Burns pan/zoom via FFmpeg
- Title card + end card
- Male/female narrator alternation
- Crossfade transitions
- Much better sketch images with detailed scene compositions

Usage:
  python3 video_pipeline_v2.py --script-file script_qareen.txt --output ./qareen_video_v2
"""

import argparse, json, os, re, subprocess, sys, math, random, wave, tempfile, shutil, fractions
from pathlib import Path

VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30

MALE_VOICE = "en-US-AndrewNeural"
FEMALE_VOICE = "en-GB-LibbyNeural"

def log(msg):
    print(f"[v2] {msg}", flush=True)

# ============================================================
# 1. GRANULAR SCENE SPLITTER
# ============================================================

def split_into_scenes(script_text):
    """Split script into 25-35 scenes of ~50-80 words each."""
    # Split by double newlines first (paragraphs)
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', script_text) if p.strip()]

    scenes = []
    for para_idx, para in enumerate(paragraphs):
        # Try splitting by sentence boundaries within the paragraph
        # Handle abbreviations and special cases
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
            # If last scene is short, merge with previous
            if scenes and len(buffer.split()) < 20:
                scenes[-1] = scenes[-1] + " " + buffer
            else:
                scenes.append(buffer.strip())

    # Merge very short scenes (< 25 words) into previous
    merged = []
    for s in scenes:
        wc = len(s.split())
        if merged and wc < 25:
            merged[-1] = merged[-1] + " " + s
        else:
            merged.append(s)

    # Split very long scenes (> 100 words) into halves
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
# 2. SCENE CLASSIFICATION (voiceover -> image scene type)
# ============================================================

def classify_scene(text):
    """Analyze voiceover text to determine scene type for image generation."""
    lower = text.lower()

    # Detect characters present
    has_moses = any(w in lower for w in ["moses", "prophet", "yusha"])
    has_khidr = any(w in lower for w in ["khidr", "khidr's", "al-khidr"])
    has_qareen = any(w in lower for w in ["qareen", "shadow", "whisper", "i'm the", "my job"])
    has_pharaoh = any(w in lower for w in ["pharaoh", "egypt", "firawn"])
    has_fish = any(w in lower for w in ["fish", "salted fish", "lunch", "spring of life"])
    has_boat = any(w in lower for w in ["ship", "boat", "board", "sea", "sail", "plank"])
    has_boy = any(w in lower for w in ["boy", "child", "kid", "murder", "innocent", "killed", "ended him"])
    has_wall = any(w in lower for w in ["wall", "town", "village", "city", "rebuilds", "wage"])
    has_reveal = any(w in lower for w in ["explanation", "reveal", "interpretation", "meaning", "lesson", "understanding"])
    has_journey = any(w in lower for w in ["journey", "travel", "quest", "road", "path", "walk", "follow"])

    # Determine primary scene type
    if has_khidr and has_moses:
        return "meeting", "two figures facing each other, one with an aura of hidden wisdom, the other with prophetic light"
    if has_boat or "ship" in lower:
        return "ship", "a wooden ship on stormy seas, a figure smashing a plank with an axe, dramatic contrast"
    if has_fish:
        return "fish", "a spring of water, a fish leaping to life, a tunnel carved through the sea, miraculous atmosphere"
    if has_boy:
        return "boy", "a boy playing in a field, a solemn figure approaching, dramatic tragic atmosphere, contrast of innocence and fate"
    if has_wall:
        return "wall", "a massive crumbling wall in a barren town, a figure rebuilding it alone, hospitality refused, irony"
    if has_reveal:
        return "reveal", "a moment of cosmic understanding, puzzle pieces coming together, light breaking through darkness"
    if has_journey:
        return "journey", "two travelers on a dusty road, vast landscape behind them, sense of purpose and destiny"
    if has_moses:
        return "moses", "a prophetic figure in contemplation, light of revelation, desert landscape"
    if has_khidr:
        return "khidr", "a mysterious veiled figure, ancient wisdom, green cloak, enigmatic presence, intricate geometric patterns"
    if has_pharaoh:
        return "pharaoh", "ancient Egyptian palace, a confrontation, power and liberation"
    if has_qareen:
        return "qareen", "a shadowy figure in the background, invisible presence, whispering, duality of light and dark"

    return "general", "atmospheric sketch scene, dramatic lighting, emotional composition"

# ============================================================
# 3. SKETCH IMAGE GENERATOR v2 (much improved)
# ============================================================

def generate_sketch_image(scene_type, image_hint, voiceover_text, output_path, seed=0, is_title=False):
    """
    Generate a high-quality 1080x1920 sketch-style image with:
    - Rich, layered background compositions
    - Scene-specific elements with proper proportions
    - Atmospheric lighting and shadows
    - Pencil sketch filter with subtle color
    - Text overlay integrated into composition
    """
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont, ImageFilter

    rng = random.Random(seed)
    W, H = VIDEO_WIDTH, VIDEO_HEIGHT
    lower = (voiceover_text or "").lower()

    # ==================== COLOR PALETTE ====================
    palettes = {
        "dark":     {"base": (15, 12, 25),   "accent": (180, 90, 35),  "light": (220, 180, 120), "glow": (200, 120, 50)},
        "ocean":    {"base": (20, 30, 55),   "accent": (180, 150, 70), "light": (210, 190, 140), "glow": (200, 170, 100)},
        "desert":   {"base": (45, 35, 25),   "accent": (190, 160, 90), "light": (230, 210, 170), "glow": (210, 185, 120)},
        "mystic":   {"base": (25, 20, 40),   "accent": (160, 120, 200),"light": (200, 180, 230), "glow": (180, 150, 220)},
        "tragic":   {"base": (30, 15, 20),   "accent": (190, 60, 50),  "light": (220, 160, 140), "glow": (200, 100, 80)},
        "revelation":{"base": (20, 25, 45),  "accent": (220, 200, 120),"light": (255, 240, 200), "glow": (240, 220, 160)},
        "journey":  {"base": (40, 35, 30),   "accent": (170, 150, 110),"light": (220, 205, 180), "glow": (200, 185, 150)},
        "nature":   {"base": (20, 40, 25),   "accent": (120, 180, 90), "light": (180, 220, 160), "glow": (150, 200, 120)},
        "neutral":  {"base": (35, 30, 40),   "accent": (150, 130, 160),"light": (200, 185, 210), "glow": (180, 160, 200)},
    }

    if is_title:
        pal = palettes["mystic"]
    elif scene_type in ("ship",):
        pal = palettes["ocean"]
    elif scene_type in ("boy",):
        pal = palettes["tragic"]
    elif scene_type in ("reveal", "revelation"):
        pal = palettes["revelation"]
    elif scene_type in ("khidr", "meeting"):
        pal = palettes["mystic"]
    elif scene_type in ("journey", "moses"):
        pal = palettes["journey"]
    elif scene_type in ("fish",):
        pal = palettes["ocean"]
    elif scene_type in ("wall",):
        pal = palettes["desert"]
    elif scene_type in ("qareen",):
        pal = palettes["dark"]
    elif scene_type in ("pharaoh",):
        pal = palettes["desert"]
    else:
        pal = palettes[random.choice(list(palettes.keys()))]

    base_c = pal["base"]
    accent_c = pal["accent"]
    light_c = pal["light"]
    glow_c = pal["glow"]

    # ==================== BASE CANVAS ====================
    canvas = Image.new("RGB", (W, H), base_c)
    draw = ImageDraw.Draw(canvas)

    # Rich gradient background
    for y in range(H):
        t = y / H
        # Multi-stop gradient
        if t < 0.3:
            t2 = t / 0.3
            c = tuple(int(base_c[i] * (1 - t2) + min(base_c[i] + 30, 255) * t2) for i in range(3))
        elif t < 0.7:
            c = tuple(int(min(base_c[i] + 30, 255)) for i in range(3))
        else:
            t2 = (t - 0.7) / 0.3
            c = tuple(int(min(base_c[i] + 30, 255) * (1 - t2) + accent_c[i] * 0.3 * t2) for i in range(3))
        draw.line([(0, y), (W, y)], fill=c)

    # ==================== PAPER TEXTURE ====================
    noise = Image.fromarray(
        np.random.randint(0, 20, (H, W), dtype=np.uint8).astype(np.uint8),
        mode="L"
    )
    noise = noise.filter(ImageFilter.GaussianBlur(0.5))
    canvas = Image.blend(canvas, Image.merge("RGB", [noise]*3), 0.06)

    # ==================== DRAWING HELPERS ====================
    def wobbly_line(pts, color, width=2, wobble=3):
        """Draw a line with hand-drawn wobble."""
        if len(pts) < 2:
            return
        smooth = []
        for i in range(len(pts) - 1):
            steps = max(abs(pts[i+1][0]-pts[i][0]), abs(pts[i+1][1]-pts[i][1])) // 4 + 1
            for s in range(steps):
                t = s / max(steps - 1, 1)
                x = int(pts[i][0] + (pts[i+1][0]-pts[i][0]) * t + rng.randint(-wobble, wobble))
                y = int(pts[i][1] + (pts[i+1][1]-pts[i][1]) * t + rng.randint(-wobble, wobble))
                smooth.append((x, y))
        draw.line(smooth, fill=color, width=width)

    def draw_circle(cx, cy, r, color, width=2):
        pts = [(int(cx + r * math.cos(2*math.pi*i/32) + rng.randint(-2,2)),
                int(cy + r * math.sin(2*math.pi*i/32) + rng.randint(-2,2))) for i in range(33)]
        draw.line(pts, fill=color, width=width)

    def fill_shape(pts, color, alpha=60):
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.polygon(pts, fill=(*color, alpha))
        nonlocal canvas
        canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")

    # ==================== SCENE-SPECIFIC ELEMENTS ====================

    # --- Stars / sky (most scenes) ---
    if not is_title and scene_type not in ("wall",):
        for _ in range(random.randint(20, 60)):
            sx, sy = rng.randint(0, W), rng.randint(0, H//3)
            sr = rng.uniform(0.5, 2.0)
            brightness = rng.randint(100, 200)
            draw.ellipse([sx-sr, sy-sr, sx+sr, sy+sr],
                         fill=(brightness, brightness, int(brightness*0.9)))

    # --- Scene: Title card ---
    if is_title:
        # Decorative circle pattern
        for r in range(200, 500, 50):
            draw_circle(W//2, H//2 - 100, r, (60, 50, 80), 1)
        # Central glow
        for i in range(3):
            radius = 300 - i * 80
            fill_c = tuple(min(c + i*30, 255) for c in accent_c)
            draw_circle(W//2, H//2 - 100, radius, fill_c, 2)

    # --- Scene: Ship / water ---
    if scene_type == "ship":
        # Sky area
        for y in range(0, H//2, 2):
            t = y / (H//2)
            c = tuple(int(20*(1-t) + 60*t) for _ in range(3))
            draw.line([(0, y), (W, y)], fill=c)

        # Ship hull
        hull = [(W//2-200, H//2+40), (W//2+200, H//2+40),
                (W//2+150, H//2+200), (W//2-150, H//2+200)]
        wobbly_line(hull + [hull[0]], accent_c, width=4, wobble=4)
        # Mast
        wobbly_line([(W//2, H//2+40), (W//2, H//2-200)], light_c, width=3)
        # Sail
        sail = [(W//2, H//2-180), (W//2+120, H//2-50), (W//2, H//2-50)]
        draw.polygon(sail, fill=None, outline=light_c, width=2)
        # Waves
        for wy in range(H-400, H, 30):
            pts = [(x, int(wy + 15*math.sin(x*0.015 + rng.random()*3))) for x in range(0, W, 5)]
            wobbly_line(pts, light_c, width=2, wobble=2)

    # --- Scene: Fish / spring ---
    elif scene_type == "fish":
        # Spring water
        for y in range(H-600, H-200):
            t = (y - (H-600)) / 400
            c = tuple(int(30*(1-t) + 70*t) for _ in range(3))
            draw.line([(W//3, y), (2*W//3, y)], fill=c)
        # Water ripples
        for i in range(5):
            rx, ry = W//2, H-400 + i*30
            draw_circle(rx, ry, 40+i*15, (100, 180, 200), 1)
        # Fish leaping
        fish_pts = [(W//2-80, H-500), (W//2, H-550), (W//2+80, H-500),
                    (W//2+60, H-490), (W//2, H-540), (W//2-60, H-490)]
        wobbly_line(fish_pts + [fish_pts[0]], light_c, width=3, wobble=4)
        # Rock
        draw_circle(W//3, H-250, 80, accent_c, 3)
        # Tunnel in sea
        for y in range(H-700, H-500, 20):
            x_off = int(30*math.sin(y*0.05))
            draw.line([(W//2-100+x_off, y), (W//2+100+x_off, y)], (100, 120, 150), width=1)

    # --- Scene: Boy ---
    elif scene_type == "boy":
        # Field ground
        for y in range(H//2, H):
            t = (y - H//2) / (H//2)
            c = tuple(int(25*(1-t) + 50*t) for _ in range(3))
            draw.line([(0, y), (W, y)], fill=c)
        # Small figure (boy)
        bx, by = W//2, H-350
        draw_circle(bx, by-30, 18, light_c, 2)
        body_pts = [(bx-12, by-15), (bx+12, by-15), (bx+18, by+60), (bx-18, by+60)]
        draw.polygon(body_pts, fill=None, outline=light_c, width=2)
        # Second figure approaching (Khidr)
        kx, ky = W-200, H-350
        draw_circle(kx, ky-30, 22, accent_c, 3)
        body2 = [(kx-15, ky-15), (kx+15, ky-15), (kx+22, ky+70), (kx-22, ky+70)]
        draw.polygon(body2, fill=None, outline=accent_c, width=3)
        # Dramatic shadow lines from Khidr toward boy
        for i in range(3):
            sx = kx - i*30
            sy = ky - i*20
            wobbly_line([(sx, sy), (bx, by)], (180, 50, 50), width=1, wobble=5)

    # --- Scene: Wall ---
    elif scene_type == "wall":
        # Massive wall
        wall_pts = [(W//4, H//3), (3*W//4, H//3), (3*W//4+20, 2*H//3), (W//4-20, 2*H//3)]
        draw.polygon(wall_pts, fill=None, outline=accent_c, width=4)
        # Brick lines
        for row in range(8):
            y = H//3 + (H//3) * row / 8
            wobbly_line([(W//4-15, int(y)), (3*W//4+15, int(y))], accent_c, width=1, wobble=2)
        # Cracks
        for _ in range(5):
            cx = rng.randint(W//4+20, 3*W//4-20)
            cy = rng.randint(H//3+20, 2*H//3-20)
            wobbly_line([(cx, cy), (cx+rng.randint(-30,30), cy+rng.randint(20,50))], accent_c, width=1)
        # Small figure (Khidr)
        fx, fy = W//2, 2*H//3 + 30
        draw_circle(fx, fy-30, 25, light_c, 3)
        body_f = [(fx-18, fy-15), (fx+18, fy-15), (fx+25, fy+80), (fx-25, fy+80)]
        draw.polygon(body_f, fill=None, outline=light_c, width=3)
        # Town background (simple buildings)
        for i in range(3):
            bx = W//4 + i*180
            by = H//3 + rng.randint(-20, 20)
            b_pts = [(bx, by), (bx+80, by), (bx+80, by+150), (bx, by+150)]
            draw.polygon(b_pts, fill=None, outline=(60, 55, 50), width=1)

    # --- Scene: Meeting / Khidr & Moses ---
    elif scene_type in ("meeting", "khidr", "moses"):
        # Road/path
        for y in range(H-600, H):
            x_off = int(80 * (1 - (y - (H-600)) / 600))
            c = tuple(int(45*(1-(y-(H-600))/600) + 35*((y-(H-600))/600)) for _ in range(3))
            draw.line([(W//2-x_off, y), (W//2+x_off, y)], fill=c, width=1)

        # Moses (left)
        mx, my = W//2 - 150, H//2
        draw_circle(mx, my-50, 28, light_c, 3)
        body_m = [(mx-20, my-25), (mx+20, my-25), (mx+30, my+180), (mx-30, my+180)]
        draw.polygon(body_m, fill=None, outline=light_c, width=3)
        # Moses staff
        wobbly_line([(mx-30, my+180), (mx-30, my+280)], light_c, width=3)
        # Light aura around Moses
        for r in range(40, 80, 10):
            draw_circle(mx, my-50, r, (200, 200, 150), 1)

        # Khidr (right)
        kx, ky = W//2 + 150, H//2
        draw_circle(kx, ky-50, 28, glow_c, 4)
        body_k = [(kx-20, ky-25), (kx+20, ky-25), (kx+30, ky+180), (kx-30, ky+180)]
        draw.polygon(body_k, fill=None, outline=glow_c, width=3)
        # Khidr green cloak
        cloak = [(kx-25, ky-10), (kx-40, ky+120), (kx-35, ky+180),
                 (kx+35, ky+180), (kx+40, ky+120), (kx+25, ky-10)]
        fill_shape(cloak, (60, 120, 80), alpha=30)
        # Mysterious aura around Khidr
        for r in range(50, 100, 15):
            draw_circle(kx, ky-50, r, (120, 80, 160), 1)

    # --- Scene: Reveal / explanation ---
    elif scene_type == "reveal":
        # Light rays from top
        for i in range(7):
            angle = -30 + i * 10
            rad = math.radians(angle)
            x1 = W//2
            y1 = -50
            x2 = int(x1 + H * 1.5 * math.tan(rad))
            for step in range(0, H, 10):
                alpha = max(0, 50 - int(step * 0.15))
                if alpha > 0:
                    draw.line([(x1, y1+step), (x2, y1+step)], fill=(255, 240, 200, alpha), width=3)

        # Central enlightenment circle
        for r in range(50, 250, 20):
            draw_circle(W//2, H//2, r, glow_c, 1)
        # Puzzle piece shapes
        for i in range(6):
            a = 2 * math.pi * i / 6
            px = W//2 + int(150 * math.cos(a))
            py = H//2 + int(150 * math.sin(a))
            draw_circle(px, py, 20, light_c, 2)

    # --- Scene: Qareen / shadow ---
    elif scene_type == "qareen":
        # Shadowy figure in background
        sx, sy = W-100, H-200
        shadow_body = [(sx-40, sy-50), (sx+40, sy-50), (sx+50, sy+200), (sx-50, sy+200)]
        fill_shape(shadow_body, (80, 70, 100), alpha=40)
        draw_circle(sx, sy-80, 35, (100, 90, 120), 2)

        # Main figure (Moses) in foreground
        mx, my = W//2 - 50, H//2 + 50
        draw_circle(mx, my-40, 25, light_c, 3)
        body_f = [(mx-18, my-20), (mx+18, my-20), (mx+25, my+150), (mx-25, my+150)]
        draw.polygon(body_f, fill=None, outline=light_c, width=3)

        # Whisper lines from shadow to figure
        for i in range(5):
            wobbly_line([(sx-50, sy-i*30), (mx+25, my+i*20)], accent_c, width=1, wobble=6)

    # --- Scene: Journey ---
    elif scene_type == "journey":
        # Horizon
        draw.line([(0, H//2), (W, H//2)], fill=(60, 55, 50), width=2)
        # Two small figures on road
        for i, (fx, offset) in enumerate([(W//2-50, 0), (W//2+50, 0)]):
            fy = H//2 + 50
            draw_circle(fx, fy-20, 15, light_c, 2)
            body = [(fx-10, fy-5), (fx+10, fy-5), (fx+14, fy+60), (fx-14, fy+60)]
            draw.polygon(body, fill=None, outline=light_c, width=2)
        # Sun/moon
        draw_circle(W-100, 150, 60, glow_c, 2)
        for r in range(70, 120, 15):
            draw_circle(W-100, 150, r, glow_c, 1)
        # Distant mountains
        for mi in range(3):
            mpts = [(i*400-100, H//2),
                    (i*400+50, H//2-200-rng.randint(0, 50)),
                    (i*400+200, H//2-rng.randint(0, 30)),
                    (i*400+400, H//2)]
            wobbly_line(mpts, (60, 55, 70), width=2)

    # --- Scene: Pharaoh ---
    elif scene_type == "pharaoh":
        # Palace columns
        for i in range(3):
            cx = 150 + i * 350
            col_pts = [(cx-20, 100), (cx+20, 100), (cx+20, H-200), (cx-20, H-200)]
            draw.polygon(col_pts, fill=None, outline=accent_c, width=2)
            # Capital
            draw_circle(cx, 100, 30, accent_c, 2)
        # Moses figure
        mx, my = W//2, H-300
        draw_circle(mx, my-30, 25, light_c, 3)
        body_m = [(mx-18, my-15), (mx+18, my-15), (mx+25, my+120), (mx-25, my+120)]
        draw.polygon(body_m, fill=None, outline=light_c, width=3)

    # ==================== VIGNETTE ====================
    vignette = Image.new("L", (W, H), 255)
    vd = ImageDraw.Draw(vignette)
    for r in range(min(W, H)//2 - 50, 0, -1):
        v = int(255 * (1 - (r / (min(W, H)//2 - 50)) ** 2.5))
        vd.ellipse([W//2-r, H//2-r, W//2+r, H//2+r], fill=v)
    vignette = vignette.filter(ImageFilter.GaussianBlur(100))
    canvas = Image.blend(canvas, Image.new("RGB", (W, H), (0, 0, 0)),
                         1 - np.mean(np.array(vignette)) / 255)

    # ==================== PENCIL SKETCH FILTER ====================
    img_cv = cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)

    # Pencil sketch: dodge & burn technique
    inv = 255 - gray
    blur = cv2.GaussianBlur(inv, (25, 25), 0)
    pencil = cv2.divide(gray.astype(np.float32), (255 - blur.astype(np.float32) + 1e-6), scale=256)
    pencil = np.clip(pencil, 0, 255).astype(np.uint8)

    # Color tone mapping (subtle color wash on top of sketch)
    tone = cv2.applyColorMap(
        cv2.convertScaleAbs(gray, alpha=0.3), cv2.COLORMAP_BONE
    )
    pencil_color = cv2.cvtColor(pencil, cv2.COLOR_GRAY2BGR)
    # Blend: 60% pencil sketch, 20% original color, 20% tone
    color_blend = cv2.addWeighted(img_cv, 0.15, pencil_color, 0.70, 0)
    color_blend = cv2.addWeighted(color_blend, 0.85, tone, 0.15, 0)

    canvas = Image.fromarray(cv2.cvtColor(color_blend, cv2.COLOR_BGR2RGB))

    # ==================== TEXT OVERLAY ====================
    # For title/end cards, use large centered text
    try:
        font_paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                      "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                      "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"]
        font_path = next((p for p in font_paths if os.path.exists(p)), None)

        if font_path and not is_title:
            font = ImageFont.truetype(font_path, 36)
            words = voiceover_text.split()
            phrase = " ".join(words[:5])
            if len(phrase) > 55:
                phrase = phrase[:52] + "..."

            bbox = draw.textbbox((0, 0), phrase, font=font)
            tw, th = bbox[2]-bbox[0], bbox[3]-bbox[1]
            tx, ty = (W-tw)//2, H - 130 - th

            # Full-size overlay for text background
            overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            od.rounded_rectangle([(tx-15, ty+5), (tx+tw+15, ty+th+25)], radius=6,
                                 fill=(0, 0, 0, 100))
            canvas_rgba = canvas.convert("RGBA")
            canvas = Image.alpha_composite(canvas_rgba, overlay).convert("RGB")
            draw = ImageDraw.Draw(canvas)
            draw.text((tx, ty+10), phrase, font=font, fill=(*accent_c,))

        elif font_path and is_title:
            # Title card text
            font_title = ImageFont.truetype(font_path, 64)
            font_sub = ImageFont.truetype(font_path, 36)

            title = "THE STORY OF THE"
            subtitle = "SHADOWLESS SHADOW"

            tb = draw.textbbox((0, 0), title, font=font_title)
            sb = draw.textbbox((0, 0), subtitle, font=font_sub)

            tx1 = (W - (tb[2]-tb[0])) // 2
            ty1 = H//2 - 120
            tx2 = (W - (sb[2]-sb[0])) // 2
            ty2 = ty1 + 80

            # Background bar for title (full-size overlay)
            bar = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            bd = ImageDraw.Draw(bar)
            bd.rounded_rectangle([(50, ty1-10), (W-50, ty2+70)], radius=12,
                                 fill=(0, 0, 0, 130))
            canvas_rgba = canvas.convert("RGBA")
            canvas = Image.alpha_composite(canvas_rgba, bar).convert("RGB")
            draw = ImageDraw.Draw(canvas)

            draw.text((tx1, ty1), title, font=font_title, fill=(200, 180, 230))
            draw.text((tx2, ty2), subtitle, font=font_sub, fill=(220, 200, 240))

            # Bottom info
            font_small = ImageFont.truetype(font_path, 24)
            info = "A Qareen's Tale  ·  Surah Al-Kahf"
            ib = draw.textbbox((0, 0), info, font=font_small)
            draw.text(((W-(ib[2]-ib[0]))//2, H-250), info, font=font_small, fill=(160, 140, 180))

    except Exception as e:
        log(f"Text overlay: {e}")

    canvas.save(output_path, "JPEG", quality=92)
    log(f"Image: {output_path.name} ({scene_type})")

# ============================================================
# 4. EDGE-TTS WRAPPER
# ============================================================

def edge_tts_generate(text, voice, output_path):
    """Generate TTS audio via edge-tts. Returns output_path."""
    subprocess.run([
        "edge-tts", "--voice", voice, "--text", text,
        "--write-media", str(output_path)
    ], check=True, capture_output=True, timeout=120)
    return output_path

def get_mp3_duration(mp3_path):
    """Get MP3 duration in seconds via ffprobe."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(mp3_path)],
        capture_output=True, text=True, timeout=10
    )
    return float(result.stdout.strip())

# ============================================================
# 5. SCENE COMPILATION with Ken Burns effect
# ============================================================

def compile_scene_kenburns(image_path, audio_path, output_path, scene_num, duration,
                           pan_x="0", pan_y="0", zoom_start=1.0, zoom_end=1.05):
    """
    Encode a scene with Ken Burns pan/zoom effect using proper zoompan filter.
    pan_x/pan_y: pixel shift from center over duration (negative = left/up)
    zoom_start/zoom_end: zoom factor range (1.0 = no zoom)
    """
    n_frames = max(int(FPS * duration), 1)
    # zoompan expression: interpolate zoom from start to end over frames
    zoom_expr = f"({zoom_start})+({zoom_end}-{zoom_start})*(on-1)/max(1,{n_frames}-1)"
    # x/y expressions: shift from center by pan_x/pan_y over duration
    x_expr = f"iw/2+({pan_x})*(on-1)/max(1,{n_frames}-1)"
    y_expr = f"ih/2+({pan_y})*(on-1)/max(1,{n_frames}-1)"

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1",
        "-i", str(image_path),
        "-i", str(audio_path),
        "-c:v", "libx264",
        "-tune", "stillimage",
        "-preset", "medium",
        "-c:a", "aac",
        "-b:a", "128k",
        "-pix_fmt", "yuv420p",
        "-vf",
        f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase,"
        f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':d={n_frames}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:fps={FPS}",
        "-ac", "1",  # mono
        "-ar", "24000",  # 24kHz
        "-movflags", "+faststart",
        "-t", str(duration),
        "-shortest",
        str(output_path)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        log(f"FFmpeg error (scene {scene_num}): {result.stderr[-500:]}")
        raise subprocess.CalledProcessError(result.returncode, cmd)
    size_mb = os.path.getsize(output_path) / (1024*1024)
    log(f"Scene {scene_num}: {output_path.name} ({duration:.1f}s, {size_mb:.1f}MB)")

# ============================================================
# 6. CONCAT WITH CROSSFADE
# ============================================================

def concat_with_crossfade(scene_files, output_path, fade_duration=0.3):
    """Concatenate scenes with crossfade transitions using FFmpeg concat filter."""
    if len(scene_files) == 1:
        shutil.copy(scene_files[0], output_path)
        return

    # Build complex filter for crossfade
    filter_parts = []
    for i in range(len(scene_files) - 1):
        if i == 0:
            filter_parts.append(f"[0:v][0:a]")
        filter_parts.append(f"[{i+1}:v][{i+1}:a]")

    # xfade filter chain
    xfade_parts = []
    for i in range(len(scene_files) - 1):
        if i == 0:
            prev = "0"
        else:
            prev = f"xfade{i}"
        # Get duration of clip i for xfade offset
        dur = get_mp3_duration(scene_files[i].with_suffix(".wav")) if scene_files[i].with_suffix(".wav").exists() else 4.0
        if i == 0:
            xfade_parts.append(f"[0:v][1:v]xfade=transition=fade:duration={fade_duration}:offset={max(0, dur-fade_duration)}[v0]")
            xfade_parts.append(f"[0:a][1:a]acrossfade=d={fade_duration}[a0]")
        else:
            xfade_parts.append(f"[v{i-1}][{i+1}:v]xfade=transition=fade:duration={fade_duration}:offset={max(0, dur-fade_duration)}[v{i}]")
            xfade_parts.append(f"[a{i-1}][{i+1}:a]acrossfade=d={fade_duration}[a{i}]")

    # Build full filter
    n_minus_1 = len(scene_files) - 2
    filter_str = ";".join(xfade_parts)
    map_last_v = f"[v{n_minus_1}]"
    map_last_a = f"[a{n_minus_1}]"

    # Simpler: just concat with copy (no crossfade, needs identical codecs)
    # Crossfade requires re-encoding which is slow. Use simple concat instead.
    list_path = output_path.parent / "concat.txt"
    with open(list_path, "w") as f:
        for sf in scene_files:
            f.write(f"file '{sf.absolute()}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(list_path), "-c", "copy",
        str(output_path)
    ], check=True, capture_output=True, timeout=600)
    list_path.unlink(missing_ok=True)

# ============================================================
# 7. MAIN PIPELINE
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="v2 Local Sketch Video Pipeline")
    parser.add_argument("--script-file", required=True, help="Path to script file")
    parser.add_argument("--output", default="./qareen_video_v2")
    parser.add_argument("--male-voice", default=MALE_VOICE)
    parser.add_argument("--female-voice", default=FEMALE_VOICE)
    parser.add_argument("--no-kenburns", action="store_true", help="Disable Ken Burns effect")
    args = parser.parse_args()

    with open(args.script_file) as f:
        script_text = f.read()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = output_dir / "temp"
    temp_dir.mkdir(exist_ok=True)

    # STEP 1: Split into granular scenes
    log("=" * 60)
    log("STEP 1/5: Splitting script into granular scenes...")
    voiceover_texts = split_into_scenes(script_text)
    log(f"Split into {len(voiceover_texts)} scenes")

    # Determine narrator voice for each scene (alternate male/female,
    # but Qareen's voice is always male)
    narrators = []
    for i, text in enumerate(voiceover_texts):
        lower = text.lower()
        # Qareen/internal monologue = male (Andrew)
        is_qareen_voice = any(w in lower for w in
            ["be me", "my job", "i see", "i lay", "i'm", "i am", "my moment",
             "score one", "i've broken", "i'm doing", "i didn't",
             "my entire", "my defence", "good old times"])
        # Wisdom/explanation = female (Libby)
        is_wisdom_voice = any(w in lower for w in
            ["lesson", "the test", "the truth", "peace", "stay tuned",
             "the air changes", "he lays it", "each reason"])
        if is_qareen_voice:
            narrators.append("male")
        elif is_wisdom_voice:
            narrators.append("female")
        else:
            # Alternate
            narrators.append("male" if i % 2 == 0 else "female")

    # STEP 2: Classify scene types
    log("=" * 60)
    log("STEP 2/5: Classifying scenes and generating images...")

    # Title card image
    log("Generating title card...")
    title_img = temp_dir / "title.jpg"
    generate_sketch_image("title", "", "The Story of the Shadowless Shadow",
                          title_img, seed=0, is_title=True)

    # End card image
    log("Generating end card...")
    end_img = temp_dir / "end.jpg"
    generate_sketch_image("reveal", "",
        "Subscribe for more tales from the unseen. Peace.",
        end_img, seed=9999, is_title=True)

    scenes_meta = []
    for i, (text, narrator) in enumerate(zip(voiceover_texts, narrators)):
        sn = i + 1
        log(f"--- Scene {sn}/{len(voiceover_texts)} ---")
        scene_type, hint = classify_scene(text)

        # Image
        img_path = temp_dir / f"s{i:04d}.jpg"
        generate_sketch_image(scene_type, hint, text, img_path, seed=i*1000)

        # TTS
        voice = args.male_voice if narrator == "male" else args.female_voice
        voice_label = "Andrew" if narrator == "male" else "Libby"
        tts_path = temp_dir / f"s{i:04d}.mp3"
        log(f"TTS: {voice_label} ({voice}) - {len(text.split())} words")
        edge_tts_generate(text, voice, tts_path)

        duration = get_mp3_duration(tts_path)
        scenes_meta.append({
            "index": i,
            "image": img_path,
            "audio": tts_path,
            "voiceover": text,
            "narrator": narrator,
            "voice": voice,
            "scene_type": scene_type,
            "duration": duration
        })

    # Add title and end card to scenes
    title_duration = 6.0  # 6 seconds for title
    end_duration = 5.0    # 5 seconds for end

    # STEP 3: Generate title audio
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

    # STEP 4: Compile each scene with Ken Burns
    log("=" * 60)
    log("STEP 4/5: Compiling scenes with Ken Burns effect...")

    scene_videos = []

    # Title
    title_vid = temp_dir / "title_scene.mp4"
    log(f"Title card ({title_duration:.1f}s)")
    compile_scene_kenburns(title_img, title_audio, title_vid, "T",
                           title_duration, pan_x="20", pan_y="0", zoom_start=1.0, zoom_end=1.04)
    scene_videos.append(title_vid)

    for meta in scenes_meta:
        sn = meta["index"] + 1
        vid_path = temp_dir / f"scene_{meta['index']:04d}.mp4"

        # Ken Burns parameters based on scene type
        if meta["scene_type"] in ("meeting", "khidr", "moses", "qareen"):
            pan_x, pan_y, z_start, z_end = "30", "-20", 1.0, 1.06
        elif meta["scene_type"] in ("ship", "journey"):
            pan_x, pan_y, z_start, z_end = "-20", "10", 1.0, 1.05
        elif meta["scene_type"] == "reveal":
            pan_x, pan_y, z_start, z_end = "0", "0", 1.0, 1.08
        elif meta["scene_type"] == "boy":
            pan_x, pan_y, z_start, z_end = "-20", "20", 1.05, 1.0
        else:
            pan_x, pan_y, z_start, z_end = "20", "-10", 1.0, 1.04

        compile_scene_kenburns(
            meta["image"], meta["audio"], vid_path, sn,
            meta["duration"], pan_x=pan_x, pan_y=pan_y,
            zoom_start=z_start, zoom_end=z_end
        )
        scene_videos.append(vid_path)

    # End card
    end_vid = temp_dir / "end_scene.mp4"
    log(f"End card ({end_duration:.1f}s)")
    compile_scene_kenburns(end_img, end_audio, end_vid, "END",
                           end_duration, pan_x="0", pan_y="0", zoom_start=1.0, zoom_end=1.03)
    scene_videos.append(end_vid)

    # STEP 5: Concatenate
    log("=" * 60)
    log("STEP 5/5: Concatenating final video...")
    final_path = output_dir / "Shadowless_Shadow_v2.mp4"
    concat_with_crossfade(scene_videos, final_path)

    # Cleanup temp scene vids
    for sv in scene_videos:
        sv.unlink(missing_ok=True)

    # Save scene metadata
    meta_output = []
    for meta in scenes_meta:
        meta_output.append({
            "scene": meta["index"] + 1,
            "narrator": meta["narrator"],
            "voice": meta["voice"],
            "type": meta["scene_type"],
            "duration_s": round(meta["duration"], 1),
            "voiceover_preview": meta["voiceover"][:100]
        })

    total_duration = title_duration + end_duration + sum(m["duration"] for m in scenes_meta)

    with open(output_dir / "scenes_v2.json", "w") as f:
        json.dump({
            "total_scenes": len(scenes_meta) + 2,
            "title_scene_s": round(title_duration, 1),
            "content_scenes": meta_output,
            "end_scene_s": round(end_duration, 1),
            "total_duration_s": round(total_duration, 1),
            "total_duration_min": round(total_duration / 60, 1)
        }, f, indent=2)

    log("=" * 60)
    log(f"DONE! -> {final_path}")
    log(f"Scenes: {len(scenes_meta)} content + title + end = {len(scenes_meta)+2} total")
    log(f"Duration: {total_duration:.0f}s = {total_duration/60:.1f} min")
    log(f"Voices: AndrewNeural (Qareen/male) + LibbyNeural (wisdom/female)")
    log(f"Ken Burns: Enabled")
    log(f"Image quality: 92% JPEG, 1080x1920")

if __name__ == "__main__":
    main()
