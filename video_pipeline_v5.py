#!/usr/bin/env python3
"""
v5 Full YouTube-Ready Video Pipeline - generates MP4s ready for upload.
Builds on v4 with:
  - Background music mixing (procedural ambient / custom file)
  - Word-level subtitle timing via faster-whisper on TTS audio
  - YouTube metadata generation (title, description, tags) via Ollama
  - Automated thumbnail generation (best frame + overlay)
  - Configurable branding/watermark overlay
  - Optional YouTube upload via Data API v3
  - Crossfade transitions (inherited from v4)

Usage:
  python3 video_pipeline_v5.py --script-file script_qareen.txt --output ./qareen_video_v5 --use-ai --upload
  python3 video_pipeline_v5.py --script-file script.txt --no-music --dry-run
"""

import argparse, json, os, re, shutil, subprocess, sys, math, random, textwrap, time
from pathlib import Path

VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30
FADE_DUR = 0.4
MALE_VOICE = "en-US-AndrewNeural"
FEMALE_VOICE = "en-GB-LibbyNeural"
OLLAMA_MODEL = "hermes3:8b-llama3.1-q4_0"

FONT_CHOICES = [
    ("/usr/share/fonts/opentype/inter/Inter-Bold.otf",       "Inter Bold",       "/usr/share/fonts/opentype/inter"),
    ("/usr/share/fonts/truetype/lato/Lato-Bold.ttf",          "Lato Bold",        "/usr/share/fonts/truetype/lato"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",      "Noto Sans Bold",   "/usr/share/fonts/truetype/noto"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",  "DejaVu Sans Bold", "/usr/share/fonts/truetype/dejavu"),
]

def log(msg):
    print(f"[v5] {msg}", flush=True)

def get_best_font():
    for path, ass_name, fontsdir in FONT_CHOICES:
        if os.path.exists(path):
            return (path, ass_name, fontsdir)
    return None

def fmt_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"

# ============================================================
# 0. AI BACKGROUND GENERATOR
# ============================================================
AI_PROMPTS = {
    "title":    "mystical cosmic night sky, swirling nebula, deep indigo and violet, glowing center, celestial atmosphere, fantasy art",
    "ship":     "stormy sea, dark waves crashing, ancient wooden sailing ship, lightning in dark clouds, dramatic seascape",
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

class AIBackgroundGenerator:
    def __init__(self, cache_dir, resolution=(384, 384)):
        self.cache_root = Path(cache_dir) / "ai_backgrounds"
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self.gen_width, self.gen_height = resolution

    def _cache_path(self, scene_index, seed):
        return self.cache_root / f"bg_{scene_index:04d}_s{seed}.png"

    def get_prompt(self, scene_type, voiceover_text):
        base = AI_PROMPTS.get(scene_type, AI_PROMPTS["general"])
        return f"{base}, storybook illustration style, detailed, atmospheric, cinematic"

    def generate(self, scene_type, voiceover_text, scene_index=None, seed=None):
        import urllib.request, urllib.parse
        from io import BytesIO
        from PIL import Image
        import cv2, numpy as np

        if scene_index is None:
            scene_index = hash(scene_type + voiceover_text[:50]) % 100000
        if seed is None:
            seed = scene_index * 1000
        cache_path = self._cache_path(scene_index, seed)
        if cache_path.exists():
            return cache_path

        prompt = self.get_prompt(scene_type, voiceover_text)
        encoded = urllib.parse.quote(prompt[:500])
        params = urllib.parse.urlencode({"width": self.gen_width, "height": self.gen_height, "seed": seed, "model": "flux"})
        url = f"https://image.pollinations.ai/prompt/{encoded}?{params}"

        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; VideoPipeline/5.0)"})
                with urllib.request.urlopen(req, timeout=90) as resp:
                    data = resp.read()
                if len(data) < 1024:
                    continue
                img = Image.open(BytesIO(data)).convert("RGB")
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
                upscaled = cv2.resize(cropped, (VIDEO_WIDTH, VIDEO_HEIGHT), interpolation=cv2.INTER_LANCZOS4)
                cv2.imwrite(str(cache_path), upscaled, [cv2.IMWRITE_PNG_COMPRESSION, 3])
                return cache_path
            except Exception as e:
                log(f"Pollinations attempt {attempt+1}/3: {e}")
                if attempt < 2:
                    time.sleep(1.5 ** (attempt + 1))
        return None

    def get_stats(self):
        return {"cached": len(list(self.cache_root.glob("*.png")))}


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
    has_khidr = "khidr" in lower
    has_moses = any(w in lower for w in ["moses", "prophet", "yusha"])
    has_qareen = any(w in lower for w in ["qareen", "shadow", "whisper", "i'm the", "my job"])
    if (has_khidr and has_moses) or (has_khidr and "moses" in lower):
        return "meeting"
    if any(w in lower for w in ["ship", "boat", "board", "sea", "sail", "plank"]):
        return "ship"
    if any(w in lower for w in ["fish", "salted fish", "lunch", "spring of life"]):
        return "fish"
    if any(w in lower for w in ["boy", "child", "kid", "murder", "innocent", "killed", "ended him"]):
        return "boy"
    if any(w in lower for w in ["wall", "town", "village", "city", "rebuilds", "wage"]):
        return "wall"
    if any(w in lower for w in ["explanation", "reveal", "interpretation", "meaning", "lesson", "understanding"]):
        return "reveal"
    if any(w in lower for w in ["journey", "travel", "quest", "road", "path", "walk", "follow"]):
        return "journey"
    if has_moses:
        return "moses"
    if has_khidr:
        return "khidr"
    if any(w in lower for w in ["pharaoh", "egypt", "firawn"]):
        return "pharaoh"
    if has_qareen:
        return "qareen"
    return "general"


# ============================================================
# 3. SKETCH IMAGE GENERATOR (enhanced)
# ============================================================
def generate_sketch_image(scene_type, voiceover_text, output_path, seed=0, is_title=False, ai_bg_path=None):
    import cv2, numpy as np
    from PIL import Image, ImageDraw, ImageFont, ImageFilter

    rng = random.Random(seed)
    W, H = VIDEO_WIDTH, VIDEO_HEIGHT
    CX, CY = W//2, H//2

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
        "reveal": palettes["revelation"], "khidr": palettes["mystic"],
        "meeting": palettes["mystic"], "moses": palettes["journey"],
        "journey": palettes["journey"], "qareen": palettes["dark"],
        "pharaoh": palettes["gold"], "general": palettes["neutral"],
    }.get(scene_type, palettes["neutral"])
    bg_c, fg_c, lt_c, gl_c = pal["bg"], pal["fg"], pal["lt"], pal["gl"]

    canvas = Image.new("RGB", (W, H), bg_c)
    draw = ImageDraw.Draw(canvas)

    if ai_bg_path and os.path.exists(ai_bg_path):
        canvas = Image.open(ai_bg_path).convert("RGB")

    if not (ai_bg_path and os.path.exists(ai_bg_path)):
        for y in range(H):
            t = y / H
            if t < 0.25:
                t2 = t / 0.25
                c = tuple(int(bg_c[i] * (1-t2) + min(bg_c[i]+35, 255) * t2) for i in range(3))
            elif t < 0.6:
                c = tuple(int(min(bg_c[i]+35, 255)) for i in range(3))
            else:
                t2 = (t-0.6)/0.4
                c = tuple(int(min(bg_c[i]+35, 255)*(1-t2) + fg_c[i]*0.4*t2) for i in range(3))
            draw.line([(0, y), (W, y)], fill=c)

    if ai_bg_path and os.path.exists(ai_bg_path):
        gradient = Image.new("RGB", (W, H), bg_c)
        gd = ImageDraw.Draw(gradient)
        for y in range(H):
            t = y / H
            if t < 0.25:
                t2 = t/0.25
                c = tuple(int(bg_c[i]*(1-t2) + min(bg_c[i]+35, 255)*t2) for i in range(3))
            elif t < 0.6:
                c = tuple(int(min(bg_c[i]+35, 255)) for i in range(3))
            else:
                t2 = (t-0.6)/0.4
                c = tuple(int(min(bg_c[i]+35, 255)*(1-t2) + fg_c[i]*0.4*t2) for i in range(3))
            gd.line([(0, y), (W, y)], fill=c)
        canvas = Image.blend(canvas, gradient, 0.15)
        draw = ImageDraw.Draw(canvas)

    noise_intensity = 8 if (ai_bg_path and os.path.exists(ai_bg_path)) else 25
    noise_arr = np.random.randint(0, noise_intensity, (H, W), dtype=np.uint8).astype(np.uint8)
    noise = Image.fromarray(noise_arr, mode="L").filter(ImageFilter.GaussianBlur(1.0))
    canvas = Image.blend(canvas, Image.merge("RGB", [noise]*3), 0.08 if (ai_bg_path and os.path.exists(ai_bg_path)) else 0.04)
    draw = ImageDraw.Draw(canvas)

    def wobbly(pts, color, width=2, wobble=3, alpha=255):
        if len(pts) < 2: return
        smooth = []
        for i in range(len(pts)-1):
            steps = max(abs(pts[i+1][0]-pts[i][0]), abs(pts[i+1][1]-pts[i][1])) // 3 + 1
            for s in range(steps):
                t = s / max(steps-1, 1)
                x = int(pts[i][0] + (pts[i+1][0]-pts[i][0])*t + rng.randint(-wobble, wobble))
                y = int(pts[i][1] + (pts[i+1][1]-pts[i][1])*t + rng.randint(-wobble, wobble))
                smooth.append((x, y))
        if alpha < 255:
            overlay = Image.new("RGBA", (W, H), (0,0,0,0))
            od = ImageDraw.Draw(overlay)
            od.line(smooth, fill=(*color, alpha), width=width)
            nonlocal canvas; canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
        else:
            draw.line(smooth, fill=color, width=width)

    def circle(cx, cy, r, color, width=2, wobble_amt=2, alpha=255):
        pts = [(int(cx + r*math.cos(2*math.pi*i/36) + rng.randint(-wobble_amt, wobble_amt)),
                int(cy + r*math.sin(2*math.pi*i/36) + rng.randint(-wobble_amt, wobble_amt))) for i in range(37)]
        if alpha < 255:
            overlay = Image.new("RGBA", (W, H), (0,0,0,0))
            od = ImageDraw.Draw(overlay)
            od.line(pts, fill=(*color, alpha), width=width)
            nonlocal canvas; canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
        else:
            draw.line(pts, fill=color, width=width)

    def fill_poly(pts, color, alpha=60):
        overlay = Image.new("RGBA", (W, H), (0,0,0,0))
        od = ImageDraw.Draw(overlay)
        od.polygon(pts, fill=(*color, alpha))
        nonlocal canvas; canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")

    def draw_stars(count=80):
        for _ in range(count):
            sx, sy = rng.randint(0, W), rng.randint(0, H//2)
            sr = rng.uniform(0.3, 2.5)
            b = rng.randint(80, 220)
            draw.ellipse([sx-sr, sy-sr, sx+sr, sy+sr], fill=(b, b, int(b*0.9)))

    if not is_title:
        draw_stars(40 if scene_type in ("wall","boy","ship") else 70)

    if scene_type == "ship":
        for wy in range(H-200, H, 8):
            pts = [(x, int(wy + 20*math.sin(x*0.02 + rng.random()*5))) for x in range(0, W, 4)]
            wobbly(pts, (60,70,90), 1, 2)
        hull_y = H - 320
        hull = [(CX-250, hull_y), (CX+250, hull_y), (CX+200, hull_y+180), (CX-200, hull_y+180)]
        wobbly(hull + [hull[0]], lt_c, 4, 4)
    elif scene_type == "fish":
        fish_pts = [(CX-90, H-450), (CX-30, H-520), (CX+30, H-490),
                    (CX+90, H-430), (CX+70, H-420), (CX+20, H-470),
                    (CX-20, H-500), (CX-80, H-440)]
        wobbly(fish_pts + [fish_pts[0]], lt_c, 3, 5)
    elif scene_type == "boy":
        if not (ai_bg_path and os.path.exists(ai_bg_path)):
            for y in range(H):
                t = y / H
                c = (int(25*(1-t)+10*t), int(15*(1-t)+8*t), int(20*(1-t)+12*t))
                draw.line([(0, y), (W, y)], fill=c)
    elif scene_type == "wall":
        wall_l, wall_r = W//4, 3*W//4
        wall_pts = [(wall_l, H//3), (wall_r, H//3), (wall_r+25, 2*H//3+30), (wall_l-25, 2*H//3+30)]
        wobbly(wall_pts + [wall_pts[0]], lt_c, 4, 5)
    elif scene_type == "reveal":
        draw_stars(120)
        for r in range(30, 300, 20):
            circle(CX, CY, r, gl_c, 1, 4)
    elif scene_type == "qareen":
        if not (ai_bg_path and os.path.exists(ai_bg_path)):
            for y in range(H):
                t = y/H
                c = (int(10*(1-t)+15*t), int(8*(1-t)+10*t), int(20*(1-t)+30*t))
                draw.line([(0, y), (W, y)], fill=c)
        draw_stars(30)
        sx, sy = W-120, H-150
        shadow_pts = [(sx-50, sy-80), (sx+50, sy-80), (sx+60, sy+200), (sx-60, sy+200)]
        fill_poly(shadow_pts, (60,50,80), 30)
    elif scene_type == "pharaoh":
        col_positions = [100, 400, 700, 1000]
        for cx2 in col_positions:
            col_pts = [(cx2-25, 80), (cx2+25, 80), (cx2+25, H-100), (cx2-25, H-100)]
            wobbly(col_pts + [col_pts[0]], gl_c, 3, 3)

    # Vignette
    vignette = Image.new("L", (W, H), 0)
    vd = ImageDraw.Draw(vignette)
    max_r = min(W,H)//2
    for r in range(max_r, 0, -1):
        v = int(100 * (1 - (r/max_r)**2.5))
        vd.ellipse([CX-r, CY-r, CX+r, CY+r], fill=v)
    vignette = vignette.filter(ImageFilter.GaussianBlur(max_r//5))
    dark = Image.new("RGBA", (W, H), (0,0,0,0))
    dark.putalpha(vignette)
    canvas = Image.alpha_composite(canvas.convert("RGBA"), dark).convert("RGB")

    # Sketch filter
    img_cv = cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)
    inv = 255 - gray
    blur = cv2.GaussianBlur(inv, (21, 21), 0)
    pencil = cv2.divide(gray.astype(np.float32), (255-blur.astype(np.float32)+1e-6), scale=256)
    pencil = np.clip(pencil, 0, 255).astype(np.uint8)
    pencil_color = cv2.cvtColor(pencil, cv2.COLOR_GRAY2BGR)
    uses_ai = ai_bg_path and os.path.exists(ai_bg_path)
    if uses_ai:
        blend = cv2.addWeighted(img_cv, 0.75, pencil_color, 0.18, 0)
    else:
        blend = cv2.addWeighted(img_cv, 0.10, pencil_color, 0.60, 0)
    canvas = Image.fromarray(cv2.cvtColor(blend, cv2.COLOR_BGR2RGB))

    if is_title:
        try:
            font_info = get_best_font()
            if font_info:
                fp = font_info[0]
                ft = ImageFont.truetype(fp, 72)
                fs = ImageFont.truetype(fp, 48)
                bar = Image.new("RGBA", (W, H), (0,0,0,0))
                bd = ImageDraw.Draw(bar)
                bd.rounded_rectangle([(40,CY-150),(W-40,CY+90)], radius=16, fill=(0,0,0,160))
                canvas = Image.alpha_composite(canvas.convert("RGBA"), bar).convert("RGB")
                draw2 = ImageDraw.Draw(canvas)
                tw = draw2.textbbox((0,0),"THE STORY OF THE",ft)
                draw2.text(((W-(tw[2]-tw[0]))//2,CY-130),"THE STORY OF THE",font=ft,fill=(220,210,250))
                sw = draw2.textbbox((0,0),"SHADOWLESS SHADOW",fs)
                draw2.text(((W-(sw[2]-sw[0]))//2,CY-20),"SHADOWLESS SHADOW",font=fs,fill=(250,240,255))
        except: pass

    canvas.save(output_path, "JPEG", quality=92)
    log(f"Image: {output_path.name} ({scene_type}){' [AI bg]' if uses_ai else ''}")


# ============================================================
# 4. TTS + AUDIO
# ============================================================
def generate_tts(text, voice, output_path):
    import edge_tts, asyncio
    try:
        asyncio.run(edge_tts.Communicate(text, voice).save(str(output_path)))
    except Exception as e:
        log(f"TTS error: {e}"); raise

def get_audio_duration(path):
    result = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration",
                             "-of","default=noprint_wrappers=1:nokey=1",str(path)],
                            capture_output=True,text=True,timeout=30)
    return float(result.stdout.strip() or 1.0)


# ============================================================
# 5. WHISPER WORD-LEVEL SUBTITLES
# ============================================================
def transcribe_with_whisper(audio_path, language="en"):
    from faster_whisper import WhisperModel
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(audio_path), language=language, word_timestamps=True)
    words = []
    for seg in segments:
        for w in seg.words:
            words.append({"word": w.word.strip(), "start": w.start, "end": w.end})
    return words

def create_srt_from_words(words, max_chars=40):
    if not words:
        return ""
    lines = []
    line_words = []
    line_start = words[0]["start"]
    current_text = ""
    entry_num = 1
    for w in words:
        candidate = (current_text + " " + w["word"]).strip() if current_text else w["word"]
        if len(candidate) > max_chars or w["end"] - line_start > 4.0:
            if line_words:
                end_time = line_words[-1]["end"]
                lines.extend([str(entry_num), f"{fmt_time(line_start)} --> {fmt_time(end_time)}", current_text, ""])
                entry_num += 1
            line_words = [w]; line_start = w["start"]; current_text = w["word"]
        else:
            line_words.append(w); current_text = candidate
    if line_words:
        end_time = line_words[-1]["end"]
        lines.extend([str(entry_num), f"{fmt_time(line_start)} --> {fmt_time(end_time)}", current_text, ""])
    return "\n".join(lines)

def create_subtitle_srt_simple(text, total_sec, output_path, max_chars=35):
    lines = text.strip().split("\n")
    wrapped = []
    for line in lines:
        wrapped.extend(textwrap.wrap(line, width=max_chars) or [""])
    with open(output_path, "w") as f:
        if len(wrapped) <= 4:
            f.write(f"1\n{fmt_time(0)} --> {fmt_time(total_sec)}\n" + "\n".join(wrapped) + "\n")
        else:
            mid = len(wrapped)//2
            half = total_sec/2
            f.write(f"1\n{fmt_time(0)} --> {fmt_time(half)}\n" + "\n".join(wrapped[:mid]) +
                    f"\n\n2\n{fmt_time(half)} --> {fmt_time(total_sec)}\n" + "\n".join(wrapped[mid:]) + "\n")

def generate_precise_subtitles(tts_path, voiceover_text, srt_output, use_whisper=True):
    if use_whisper:
        try:
            words = transcribe_with_whisper(tts_path)
            if words:
                content = create_srt_from_words(words)
                with open(srt_output, "w") as f:
                    f.write(content)
                log(f"  Whisper SRT: {len(words)} words")
                return
        except Exception as e:
            log(f"  Whisper: {e}, fallback")
    dur = get_audio_duration(tts_path)
    create_subtitle_srt_simple(voiceover_text, dur, srt_output)


# ============================================================
# 6. PROCEDURAL BACKGROUND MUSIC
# ============================================================
def generate_procedural_music(output_path, duration_sec, sample_rate=44100):
    import numpy as np
    from scipy.signal import butter, sosfilt
    t = np.linspace(0, duration_sec, int(sample_rate * duration_sec), endpoint=False)
    freqs = [55, 65.41, 73.42, 82.41, 98, 110, 130.81]
    track = np.zeros_like(t)
    for i, f in enumerate(freqs):
        phase = np.random.uniform(0, 2*math.pi)
        amp = 0.015 * (1.0 - i * 0.08)
        track += amp * np.sin(2*math.pi*f*t + phase)
        track += amp*0.3 * np.sin(4*math.pi*f*t + phase)
        track += amp*0.1 * np.sin(8*math.pi*f*t + phase)
    sos = butter(4, 400/(sample_rate/2), btype='low', output='sos')
    track = sosfilt(sos, track)
    fade_len = int(sample_rate * 2)
    track[:fade_len] *= np.linspace(0, 1, fade_len)
    track[-fade_len:] *= np.linspace(1, 0, fade_len)
    peak = np.max(np.abs(track))
    if peak > 0:
        track = track / peak * 0.15
    import soundfile as sf
    sf.write(str(output_path), track.astype(np.float32), sample_rate)
    log(f"  Music: {output_path.name} ({duration_sec:.0f}s procedural)")


# ============================================================
# 7. THUMBNAIL GENERATION
# ============================================================
def generate_thumbnail(image_paths, title_text, output_path):
    from PIL import Image, ImageDraw, ImageFont
    import numpy as np
    fi = get_best_font()
    font_path = fi[0] if fi else None
    best = None; best_score = -1
    for p in image_paths:
        if os.path.exists(p):
            try:
                img = Image.open(p).convert("RGB")
                score = np.array(img).std(axis=(0,1)).mean()
                if score > best_score:
                    best_score, best = score, img.copy()
            except: pass
    if best is None:
        best = Image.new("RGB", (1280, 720), (20,15,30))
    best = best.resize((1280, 720), Image.LANCZOS)
    canvas = best.convert("RGBA")
    overlay = Image.new("RGBA", (1280, 720), (0,0,0,0))
    od = ImageDraw.Draw(overlay)
    for y in range(720):
        od.line([(0,y),(1280,y)], fill=(0,0,0,max(0,100-int(y*0.15))))
    for y in range(400, 720):
        od.line([(0,y),(1280,y)], fill=(0,0,0,int((y-400)/320*180)))
    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)
    font_large = ImageFont.truetype(font_path, 56) if font_path else ImageFont.load_default()
    words = title_text.split()
    lines = []; current = ""
    for w in words:
        test = (current + " " + w).strip()
        bbox = draw.textbbox((0,0), test, font=font_large)
        if bbox[2]-bbox[0] > 1100:
            lines.append(current); current = w
        else:
            current = test
    if current: lines.append(current)
    y_pos = 720 - 60 - len(lines)*70
    for line in lines:
        bbox = draw.textbbox((0,0), line, font=font_large)
        tx = (1280 - (bbox[2]-bbox[0]))//2
        draw.text((tx+3,y_pos+3), line, font=font_large, fill=(0,0,0,200))
        draw.text((tx,y_pos), line, font=font_large, fill=(255,255,255))
        y_pos += 70
    canvas.convert("RGB").save(output_path, "JPEG", quality=95)
    log(f"Thumbnail: {output_path.name}")


# ============================================================
# 8. YOUTUBE METADATA VIA OLLAMA
# ============================================================
def ollama_generate(prompt, model=OLLAMA_MODEL, max_tokens=1024):
    payload = json.dumps({"model": model, "prompt": prompt, "stream": False,
                          "options": {"temperature": 0.7, "num_predict": max_tokens}})
    resp = subprocess.run(["curl","-s","--max-time","120",
                           f"{os.environ.get('OLLAMA_HOST','http://localhost:11434')}/api/generate",
                           "-d",payload], capture_output=True, text=True, timeout=120)
    if resp.returncode != 0:
        raise RuntimeError(f"Ollama: {resp.stderr}")
    data = json.loads(resp.stdout)
    if "error" in data:
        raise RuntimeError(f"Ollama: {data['error']}")
    return data.get("response", "")

def generate_youtube_metadata(scenes, title_hint="", model=OLLAMA_MODEL):
    sample = " ".join(s["voiceover"][:200] for s in scenes[:5])
    prompt = f"""Generate YouTube metadata for a faceless video from this script:

SCRIPT:\n{sample}\n
OUTPUT (raw JSON):
{{"title":"catchy title under 70 chars","description":"200-500 words, keywords, timestamps, CTA, hashtags","tags":["tag1","tag2"]}}"""
    raw = ollama_generate(prompt, model=model)
    raw = re.sub(r'```(?:json)?\s*', '', raw, flags=re.IGNORECASE).strip()
    start = raw.find("{"); end = raw.rfind("}")
    if start != -1 and end != -1:
        raw = raw[start:end+1]
    try:
        return json.loads(raw)
    except:
        return {"title": title_hint or "Faceless Story Video",
                "description": "An engaging story brought to life with AI.\n\n#faceless #storytime #aigenerated",
                "tags": ["faceless","storytime","ai video","youtube shorts"]}


# ============================================================
# 9. YOUTUBE UPLOADER
# ============================================================
def upload_to_youtube(video_path, metadata, client_secrets=None, thumbnail_path=None):
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        from google.auth.transport.requests import Request
        import pickle
    except ImportError:
        log("  Install: pip3 install google-auth-oauthlib")
        return None
    SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
    if not os.path.exists(client_secrets or "client_secrets.json"):
        log("  No client_secrets.json. To enable uploads:")
        log("  1) console.cloud.google.com → Enable YouTube Data API v3")
        log("  2) Create OAuth 2.0 credentials → Download as client_secrets.json")
        return None
    credentials = None; token_file = "yt_upload_token.pickle"
    if os.path.exists(token_file):
        with open(token_file, "rb") as f: credentials = pickle.load(f)
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(client_secrets or "client_secrets.json", SCOPES)
            credentials = flow.run_local_server(port=0)
        with open(token_file, "wb") as f: pickle.dump(credentials, f)
    youtube = build("youtube", "v3", credentials=credentials)
    body = {"snippet": {"title": metadata.get("title","Video"),
                         "description": metadata.get("description",""),
                         "tags": metadata.get("tags",[]),
                         "categoryId": "22"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True, mimetype="video/*")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    log("  Uploading to YouTube...")
    while response is None:
        status, response = request.next_chunk()
        if status:
            log(f"  Upload: {int(status.progress()*100)}%")
    vid = response.get("id")
    log(f"  ✅ https://youtu.be/{vid}")
    if thumbnail_path and os.path.exists(thumbnail_path):
        try:
            youtube.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumbnail_path))).execute()
            log(f"  🖼️ Thumbnail set!")
        except: pass
    return vid


# ============================================================
# 10. BRANDING OVERLAY
# ============================================================
def apply_branding(video_path, output_path, logo_path=None, watermark_text=None):
    if not logo_path and not watermark_text:
        shutil.copy(video_path, output_path); return
    fi = get_best_font()
    ff = fi[0] if fi else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    filter_str = ""
    if logo_path and os.path.exists(logo_path):
        filter_str = f"movie={logo_path}[logo];[in][logo]overlay=W-w-20:H-h-20"
    if watermark_text:
        dt = f",drawtext=text='{watermark_text}':fontfile={ff}:fontsize=18:fontcolor=white@0.3:x=W-tw-20:y=20:shadowcolor=black@0.5:shadowx=2:shadowy=2"
        if filter_str:
            filter_str += dt
        else:
            filter_str = dt[1:]
    if not filter_str:
        shutil.copy(video_path, output_path); return
    cmd = ["ffmpeg","-y","-i",str(video_path),"-vf",filter_str,"-c:a","copy","-preset","fast",str(output_path)]
    subprocess.run(cmd,check=True,capture_output=True,timeout=300)
    log(f"Branding: {output_path.name}")


# ============================================================
# 11. SCENE COMPILATION (Ken Burns + subs)
# ============================================================
def compile_scene(image_path, audio_path, srt_path, output_path, scene_num, duration,
                  subtitle_font=None, pan_x="0", pan_y="0", zoom_start=1.0, zoom_end=1.05):
    n_frames = max(int(FPS*duration),1)
    z = f"({zoom_start})+({zoom_end}-{zoom_start})*(on-1)/max(1,{n_frames}-1)"
    x = f"iw/2+({pan_x})*(on-1)/max(1,{n_frames}-1)"
    y = f"ih/2+({pan_y})*(on-1)/max(1,{n_frames}-1)"
    if subtitle_font:
        rs = os.path.realpath(subtitle_font)
        mf = next((f for f in FONT_CHOICES if os.path.realpath(f[0])==rs), None)
    else:
        mf = None
    if not mf: mf = get_best_font()
    afn, fd = (mf[1], mf[2]) if mf else ("Sans","/usr/share/fonts/truetype/dejavu")
    ss = f"Alignment=2,FontSize=28,FontName={afn},MarginV=80,PrimaryCol=&H00FFFFFF,OutlineCol=&H00000000,BorderStyle=1,Outline=2,Shadow=1"
    cmd = ["ffmpeg","-y","-loop","1","-i",str(image_path),"-i",str(audio_path),
           "-c:v","libx264","-tune","stillimage","-preset","slow","-crf","18",
           "-c:a","aac","-b:a","192k","-pix_fmt","yuv420p",
           "-vf",f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase:sws_flags=lanczos,"
                   f"zoompan=z='{z}':x='{x}':y='{y}':d={n_frames}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:fps={FPS},"
                   f"subtitles={srt_path}:fontsdir={fd}:force_style='{ss}'",
           "-ac","1","-ar","24000","-movflags","+faststart","-t",str(duration),"-shortest",str(output_path)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        log(f"FFmpeg error (scene {scene_num}): {result.stderr[-500:]}")
        raise
    sz = os.path.getsize(output_path)/(1024*1024)
    log(f"Scene {scene_num}: {duration:.1f}s, {sz:.1f}MB")


# ============================================================
# 12. CONCAT (binary-tree xfade)
# ============================================================
def xfade_pair(a_path, b_path, da, b_path2, db, output_path, fade_dur=0.4):
    off = da - fade_dur
    cmd = ["ffmpeg","-y","-i",str(a_path),"-i",str(b_path2),
           "-filter_complex",f"[0:v][1:v]xfade=transition=fade:duration={fade_dur}:offset={off}[vout];"
                             f"[0:a][1:a]acrossfade=d={fade_dur}:c1=tri:c2=tri[aout]",
           "-map","[vout]","-map","[aout]","-c:v","libx264","-crf","18","-preset","medium",
           "-c:a","aac","-b:a","192k","-pix_fmt","yuv420p","-movflags","+faststart",str(output_path)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    if result.returncode != 0:
        log(f"xfade: {result.stderr[-300:]}"); raise
    return da + db - fade_dur

def concat_scenes(scene_files, durations, output_path, fade_dur=0.4):
    n = len(scene_files)
    if n == 0: return
    if n == 1: shutil.copy(scene_files[0], output_path); return
    td = output_path.parent; act = list(scene_files); ad = list(durations); mid = 0
    while len(act) > 1:
        nr, nd = [], []
        for i in range(0, len(act), 2):
            if i+1 < len(act):
                mid += 1
                m = td/f"_m_{mid:04d}.mp4"
                nd2 = xfade_pair(act[i],act[i+1],ad[i],act[i+1],ad[i+1],m,fade_dur)
                nr.append(m); nd.append(nd2)
                if act[i] not in scene_files: act[i].unlink(missing_ok=True)
                if act[i+1] not in scene_files: act[i+1].unlink(missing_ok=True)
            else:
                nr.append(act[i]); nd.append(ad[i])
        act, ad = nr, nd
    shutil.move(act[0], output_path)


# ============================================================
# 13. MIX MUSIC INTO SCENE AUDIO
# ============================================================
def mix_music(audio_path, output_path, music_path, music_offset, scene_dur):
    if not music_path or not os.path.exists(music_path):
        shutil.copy(audio_path, output_path); return music_offset
    cmd = ["ffmpeg","-y","-i",str(audio_path),
           "-ss",str(music_offset),"-t",str(scene_dur+1),"-i",str(music_path),
           "-filter_complex","[1:a]volume=0.08[a_m];[0:a][a_m]amix=inputs=2:duration=first:dropout_transition=2[aout]",
           "-map","[aout]","-ac","1","-ar","24000","-b:a","192k",str(output_path)]
    subprocess.run(cmd,check=True,capture_output=True,timeout=60)
    return music_offset + scene_dur


# ============================================================
# MAIN
# ============================================================
def main():
    parser = argparse.ArgumentParser(description="v5 YouTube-Ready Video Pipeline")
    parser.add_argument("--script-file")
    parser.add_argument("--script")
    parser.add_argument("--output", default="./qareen_video_v5")
    parser.add_argument("--use-ai", action="store_true", help="AI backgrounds via Pollinations.ai")
    parser.add_argument("--no-music", action="store_true")
    parser.add_argument("--music-file", help="Custom background music")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--branding", help="Watermark text, e.g. '@YourChannel'")
    parser.add_argument("--logo", help="Path to logo image")
    parser.add_argument("--no-whisper", action="store_true")
    parser.add_argument("--title", default="", help="Video title hint")
    parser.add_argument("--model", default=OLLAMA_MODEL)
    parser.add_argument("--male-voice", default=MALE_VOICE)
    parser.add_argument("--female-voice", default=FEMALE_VOICE)
    args = parser.parse_args()

    script_text = args.script
    if args.script_file:
        with open(args.script_file) as f: script_text = f.read()
    if not script_text:
        log("ERROR: provide --script or --script-file"); sys.exit(1)

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = output_dir / "temp"
    temp_dir.mkdir(exist_ok=True)

    ai_gen = AIBackgroundGenerator(temp_dir) if args.use_ai else None

    log("="*60); log("STEP 1/6: Splitting script into scenes...")
    voiceover_texts = split_into_scenes(script_text)
    log(f"Split into {len(voiceover_texts)} scenes")

    narrators = []
    for i, text in enumerate(voiceover_texts):
        lower = text.lower()
        is_male = any(w in lower for w in ["be me","my job","i see","i lay","i'm","i am",
            "my moment","score one","i've broken","i'm doing","i didn't","my entire","my defence"])
        is_female = any(w in lower for w in ["lesson","the test","the truth","peace","stay tuned",
            "the air changes","he lays it","each reason"])
        narrators.append("male" if is_male else "female" if is_female else ("male" if i%2==0 else "female"))

    log("="*60); log("STEP 2/6: Generating background images...")
    title_img = temp_dir / "title.jpg"
    generate_sketch_image("title", "The Story of the Shadowless Shadow", title_img, 0, True,
                          ai_gen.generate("title","cosmic scene") if ai_gen else None)
    end_img = temp_dir / "end.jpg"
    generate_sketch_image("reveal", "Subscribe for more tales from the unseen.", end_img, 9999, True,
                          ai_gen.generate("end","peaceful horizon") if ai_gen else None)

    log("STEP 2b/6: Generating TTS + precise subtitles...")
    scenes_meta = []; all_images = [title_img]
    for i, (text, narrator) in enumerate(zip(voiceover_texts, narrators)):
        sn = i+1; log(f"--- Scene {sn}/{len(voiceover_texts)} ---")
        scene_type = classify_scene(text)
        ai_bg = ai_gen.generate(scene_type, text) if ai_gen else None
        img_path = temp_dir/f"s{i:04d}.jpg"
        generate_sketch_image(scene_type, text, img_path, i*1000, False, ai_bg)
        all_images.append(img_path)
        voice = args.male_voice if narrator=="male" else args.female_voice
        vl = "Andrew" if narrator=="male" else "Libby"
        tts_path = temp_dir/f"s{i:04d}.mp3"
        log(f"  TTS: {vl} - {len(text.split())} words")
        generate_tts(text, voice, tts_path)
        dur = get_audio_duration(tts_path)
        srt_path = temp_dir/f"s{i:04d}.srt"
        generate_precise_subtitles(tts_path, text, srt_path, not args.no_whisper)
        scenes_meta.append({"index":i,"image":img_path,"audio":tts_path,"srt":srt_path,
                            "voiceover":text,"narrator":narrator,"voice":voice,
                            "scene_type":scene_type,"duration":dur})
    all_images.append(end_img)

    log("="*60); log("STEP 3/6: Title/end card audio...")
    title_audio = temp_dir/"title.mp3"
    generate_tts("The Story of the Shadowless Shadow. A Qareen's Tale. Based on Surah Al Kahf.", args.male_voice, title_audio)
    td = get_audio_duration(title_audio)
    end_audio = temp_dir/"end.mp3"
    generate_tts("Peace. Every shadow has a purpose. Subscribe for more tales from the unseen.", args.female_voice, end_audio)
    ed = get_audio_duration(end_audio)

    log("="*60); log("STEP 4/6: Background music...")
    total_dur = td + sum(m["duration"] for m in scenes_meta) + ed
    bg_music = None
    if not args.no_music:
        if args.music_file and os.path.exists(args.music_file):
            bg_music = Path(args.music_file)
            log(f"  Custom music: {bg_music}")
        else:
            bg_music = temp_dir/"bg_music.wav"
            generate_procedural_music(bg_music, total_dur+5)

    if args.dry_run:
        log(f"\n{'='*20} DRY RUN {'='*20}")
        log(f"Scenes: {len(scenes_meta)+2} total, Duration: {total_dur:.0f}s ({total_dur/60:.1f}m)")
        log(f"AI: {'YES' if ai_gen else 'no'}, Music: {'YES' if bg_music else 'no'}, Subs: {'Whisper' if not args.no_whisper else 'simple'}")
        for m in scenes_meta:
            log(f"  S{m['index']+1}: {m['scene_type']} ({m['duration']:.1f}s) - {m['voiceover'][:60]}...")
        return

    log("="*60); log("STEP 5/6: Compiling scenes with Ken Burns + subtitles...")
    sf = get_best_font()[0] if get_best_font() else None
    music_off = 1.0
    scene_videos = []; scene_durs = []

    log(f"Title card ({td:.1f}s)")
    ts = temp_dir/"title.srt"
    generate_precise_subtitles(title_audio, "The Story of the Shadowless Shadow. A Qareen's Tale. Based on Surah Al Kahf.", ts, not args.no_whisper)
    tt = temp_dir/"title_tts.mp3"
    if bg_music:
        music_off = mix_music(title_audio, tt, bg_music, music_off, td)
    else: tt = title_audio
    tv = temp_dir/"title_scene.mp4"
    compile_scene(title_img, tt, ts, tv, "T", td, sf, "20","0",1.0,1.04)
    scene_videos.append(tv); scene_durs.append(td)

    for meta in scenes_meta:
        vid = temp_dir/f"scene_{meta['index']:04d}.mp4"
        st = meta["scene_type"]
        kbp = ["20","-10",1.0,1.04]
        if st in ("meeting","khidr","moses","qareen"): kbp = ["30","-20",1.0,1.06]
        elif st in ("ship","journey"): kbp = ["-20","10",1.0,1.05]
        elif st == "reveal": kbp = ["0","0",1.0,1.08]
        elif st == "boy": kbp = ["-20","20",1.05,1.0]
        sts = temp_dir/f"s{meta['index']:04d}_tts.mp3"
        if bg_music:
            music_off = mix_music(meta["audio"], sts, bg_music, music_off, meta["duration"])
        else: sts = meta["audio"]
        compile_scene(meta["image"], sts, meta["srt"], vid, meta["index"]+1, meta["duration"], sf, *kbp)
        scene_videos.append(vid); scene_durs.append(meta["duration"])

    log(f"End card ({ed:.1f}s)")
    es = temp_dir/"end.srt"
    generate_precise_subtitles(end_audio, "Peace. Every shadow has a purpose. Subscribe for more.", es, not args.no_whisper)
    et = temp_dir/"end_tts.mp3"
    if bg_music:
        mix_music(end_audio, et, bg_music, music_off, ed)
    else: et = end_audio
    ev = temp_dir/"end_scene.mp4"
    compile_scene(end_img, et, es, ev, "END", ed, sf, "0","0",1.0,1.03)
    scene_videos.append(ev); scene_durs.append(ed)

    log("="*60); log("STEP 6a/6: Concatenating with crossfades...")
    final_path = output_dir/"final_video.mp4"
    concat_scenes(scene_videos, scene_durs, final_path)
    for sv in scene_videos: sv.unlink(missing_ok=True)
    total_s = sum(scene_durs)

    if args.branding or args.logo:
        log("="*60); log("STEP 6b/6: Applying branding...")
        bp = output_dir/"branded_video.mp4"
        apply_branding(final_path, bp, args.logo, args.branding)
        os.replace(bp, final_path)

    log("="*60); log("STEP 6c/6: Generating thumbnail...")
    thumb = output_dir/"thumbnail.jpg"
    generate_thumbnail(all_images, "The Story of the Shadowless Shadow", thumb)

    log("="*60); log("STEP 6d/6: Generating YouTube metadata...")
    try:
        meta = generate_youtube_metadata(scenes_meta, args.title, model=args.model)
    except Exception as e:
        log(f"  Metadata failed: {e}")
        meta = {"title":args.title or "The Story of the Shadowless Shadow",
                "description":"An AI-generated faceless video.\n\nSubscribe!",
                "tags":["faceless","storytime","aigenerated"]}
    with open(output_dir/"youtube_metadata.json","w") as f:
        json.dump(meta, f, indent=2)
    log(f"  Title: {meta['title']}")

    safe_title = re.sub(r'[^\w\s-]', '', meta.get("title","video")).strip()[:60].replace(" ","_")
    final_named = output_dir/f"{safe_title}.mp4"
    if final_path.exists():
        os.rename(final_path, final_named)

    if ai_gen: log(f"AI backgrounds: ENABLED")
    log("="*60)
    log(f"✅ VIDEO: {final_named}")
    log(f"   Duration: {total_s:.0f}s ({total_s/60:.1f}m)")
    log(f"   Thumbnail: {thumb}")
    log(f"   Music: {'procedural ambient' if bg_music and not args.music_file else 'custom' if args.music_file else 'none'}")

    if args.upload:
        log("="*60); log("Uploading to YouTube...")
        vid = upload_to_youtube(final_named, meta, thumbnail_path=str(thumb))
        if vid: log(f"✅ Published: https://youtu.be/{vid}")
        else: log("⏭️ Upload skipped")

if __name__ == "__main__":
    main()
