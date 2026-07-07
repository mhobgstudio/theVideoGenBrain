#!/usr/bin/env python3
"""
Fully offline sketch video generator — efficient chunked pipeline.
Splits long scripts into small chunks → fast Ollama calls → images → TTS → FFmpeg.

Usage:
  python3 local_video_pipeline.py --script-file script.txt --style sketch
  python3 local_video_pipeline.py --script "Short text..." --fast  (uses 1.3B model)
"""

import argparse, json, os, re, subprocess, sys, math, random, wave, textwrap
from pathlib import Path

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920

def log(msg):
    print(f"[pipeline] {msg}", flush=True)

def call_ollama(prompt, model="llama3.2:1b", temperature=0.3, max_tokens=2048):
    """Fast Ollama call with small context."""
    payload = {
        "model": model, "prompt": prompt, "stream": False,
        "options": {"temperature": temperature, "num_predict": max_tokens}
    }
    resp = subprocess.run(
        ["curl", "-s", "--max-time", "300", f"{OLLAMA_HOST}/api/generate",
         "-d", json.dumps(payload)],
        capture_output=True, text=True, timeout=300
    )
    if resp.returncode != 0:
        raise RuntimeError(f"curl failed: {resp.stderr}")
    data = json.loads(resp.stdout)
    if "error" in data:
        raise RuntimeError(f"Ollama: {data['error']}")
    return data.get("response", "")

def extract_json(text):
    text = re.sub(r'```(?:json)?\s*', '', text, flags=re.IGNORECASE)
    start, end = text.find('{'), text.rfind('}')
    return text[start:end+1] if start != -1 and end != -1 and end > start else text

# ============================================================
# 1. SCRIPT SPLITTER — divide long script into chunks
# ============================================================

def split_script(text, max_chunk_words=200):
    """Split script into chunks of ~max_chunk_words, respecting paragraph breaks."""
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', text) if p.strip()]
    chunks = []
    current = []
    current_len = 0
    for para in paragraphs:
        wc = len(para.split())
        if current_len + wc > max_chunk_words and current:
            chunks.append(" ".join(current))
            current = [para]
            current_len = wc
        else:
            current.append(para)
            current_len += wc
    if current:
        chunks.append(" ".join(current))
    return chunks

# ============================================================
# 2. SCENE GENERATION — one Ollama call per chunk
# ============================================================

def chunk_to_scenes(chunk_text, chunk_idx, total_chunks, style="sketch", model="llama3.2:1b"):
    """Convert one script chunk into scene JSON via Ollama."""
    prompt = f"""Convert this script excerpt into {2 if total_chunks > 1 else 3} video scenes (8 seconds each).
Output ONLY raw JSON array (no markdown).
Each scene: {{"voiceover": "narration (1-2 sentences, natural, emotional)", "imagePrompt": "visual description matching '{style}' style", "animation": "slow pan"}}

Script excerpt (part {chunk_idx+1}/{total_chunks}):
{chunk_text}"""

    raw = call_ollama(prompt, model=model, temperature=0.4, max_tokens=2048)
    cleaned = extract_json(raw)

    # Try parsing as array first, then as {scenes: [...]}
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict) and "scenes" in parsed:
            return parsed["scenes"]
    except json.JSONDecodeError:
        pass

    # Retry with simpler prompt
    log(f"Chunk {chunk_idx+1} JSON parse failed, retrying...")
    retry = call_ollama(
        f"Output exactly 2 scenes as a JSON array. Each scene has voiceover and imagePrompt. Script: {chunk_text[:300]}",
        model=model, temperature=0.2, max_tokens=1500
    )
    cleaned2 = extract_json(retry)
    try:
        parsed = json.loads(cleaned2)
        if isinstance(parsed, list):
            return parsed
    except:
        pass

    # Ultimate fallback: manual split
    log(f"Chunk {chunk_idx+1}: using fallback split")
    sentences = re.split(r'(?<=[.!?])\s+', chunk_text)
    mid = max(1, len(sentences) // 2)
    return [
        {"voiceover": " ".join(sentences[:mid]),
         "imagePrompt": f"Sketch-style scene from the Qareen narrative, {style} art style, dramatic composition",
         "animation": "slow pan left"},
        {"voiceover": " ".join(sentences[mid:]),
         "imagePrompt": f"Sketch-style scene from the Qareen and Moses story, {style} art style, atmospheric",
         "animation": "slow pan right"}
    ]

# ============================================================
# 3. IMAGE GENERATOR
# ============================================================

def create_sketch_image(scene_desc, output_path, seed=0):
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont, ImageFilter

    rng = random.Random(seed)
    W, H = VIDEO_WIDTH, VIDEO_HEIGHT
    desc_lower = (scene_desc or "").lower()

    # Color palette
    if any(w in desc_lower for w in ["dark","night","shadow","storm","fear","anger","fire","hell"]):
        base, accent = (20, 18, 30), (180, 100, 40)
    elif any(w in desc_lower for w in ["water","sea","ocean","river","sky","desert","golden"]):
        base, accent = (30, 45, 70), (200, 160, 80)
    elif any(w in desc_lower for w in ["forest","green","tree","nature","garden"]):
        base, accent = (25, 50, 30), (100, 160, 80)
    elif any(w in desc_lower for w in ["city","village","building","mountain"]):
        base, accent = (45, 40, 35), (160, 140, 100)
    else:
        base, accent = (35, 30, 40), (150, 130, 160)

    canvas = Image.new("RGB", (W, H), base)
    draw = ImageDraw.Draw(canvas)

    # Noise paper texture
    noise = Image.fromarray(np.random.randint(0, 30, (H, W), dtype=np.uint8), mode="L")
    noise = noise.filter(ImageFilter.GaussianBlur(1))
    canvas = Image.blend(canvas, Image.merge("RGB", [noise]*3), 0.08)

    # Gradient
    grad = Image.new("RGB", (W, H), base)
    gd = ImageDraw.Draw(grad)
    for y in range(H):
        t = y / H
        gd.line([(0, y), (W, y)], fill=tuple(int(c * (1 - t) + a * t * 0.3) for c, a in zip(base, accent)))
    canvas = Image.blend(canvas, grad, 0.3)

    light = tuple(min(c + 100, 255) for c in accent)

    # Helper: sketchy line (wobbly)
    def sline(x1, y1, x2, y2, color, w=2):
        steps = max(abs(x2-x1), abs(y2-y1)) // 3
        pts = [(int(x1 + (x2-x1)*(s/max(steps,1)) + rng.randint(-3,3)),
                int(y1 + (y2-y1)*(s/max(steps,1)) + rng.randint(-3,3))) for s in range(steps+1)]
        draw.line(pts, fill=color, width=w)

    # Scene-specific elements
    if "ship" in desc_lower or "boat" in desc_lower or "water" in desc_lower or "sea" in desc_lower:
        for wy in range(H - 200, H, 35):
            pts = [(x, int(wy + 12 * math.sin(x * 0.02 + rng.random()*2))) for x in range(0, W, 6)]
            draw.line(pts, fill=light, width=2)

    if "mountain" in desc_lower or "hill" in desc_lower or "desert" in desc_lower:
        pts = [(x, int(H//2 + 150*math.sin(x*0.005) + 100*math.sin(x*0.012) + 80*math.sin(x*0.025))) for x in range(0, W+20, 20)]
        pts += [(W, H), (0, H)]
        overlay = Image.new("RGBA", (W, H), (0,0,0,0))
        od = ImageDraw.Draw(overlay)
        od.polygon(pts, fill=(*accent, 40))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(canvas)

    if "figure" in desc_lower or "person" in desc_lower or "man" in desc_lower or "moses" in desc_lower.lower() or "khidr" in desc_lower.lower():
        cx, cy = W // 2 + rng.randint(-80, 80), H // 2 - 30
        circle_pts = [(int(cx + 30*math.cos(2*math.pi*i/36) + rng.randint(-2,2)),
                       int(cy - 60 + 30*math.sin(2*math.pi*i/36) + rng.randint(-2,2))) for i in range(37)]
        draw.line(circle_pts, fill=light, width=3)
        body = [(cx-25, cy-30), (cx+25, cy-30), (cx+40, cy+200), (cx-40, cy+200)]
        draw.polygon(body, fill=None, outline=light, width=2)
        sline(cx-25, cy-10, cx-80, cy+50, light, 2)
        sline(cx+25, cy-10, cx+80, cy+50, light, 2)
        if "khidr" in desc_lower.lower():
            # Extra aura lines around Khidr
            for r in range(40, 70, 10):
                circle_pts = [(int(cx + (r+rng.randint(-5,5))*math.cos(2*math.pi*i/24) + rng.randint(-2,2)),
                              int(cy + (r+rng.randint(-5,5))*math.sin(2*math.pi*i/24) + rng.randint(-2,2))) for i in range(25)]
                draw.line(circle_pts, fill=accent, width=1)

    if "wall" in desc_lower or "building" in desc_lower or "structure" in desc_lower:
        x1, y1 = W//3, H//3
        x2, y2 = 2*W//3, 2*H//3
        sline(x1, y1, x1, y2, light, 3)
        sline(x2, y1, x2, y2, light, 3)
        sline(x1, y1, x2, y1, light, 3)
        for i in range(6):
            sline(x1, int(y1+(y2-y1)*i/6), x2, int(y1+(y2-y1)*i/6), accent, 1)

    if "boy" in desc_lower or "child" in desc_lower or "kid" in desc_lower:
        cx, cy = W//2 + rng.randint(-100, 100), H - 400
        circle_pts = [(int(cx + 20*math.cos(2*math.pi*i/36) + rng.randint(-2,2)),
                       int(cy + 20*math.sin(2*math.pi*i/36) + rng.randint(-2,2))) for i in range(37)]
        draw.line(circle_pts, fill=light, width=2)
        body = [(cx-15, cy+20), (cx+15, cy+20), (cx+20, cy+80), (cx-20, cy+80)]
        draw.polygon(body, fill=None, outline=light, width=2)

    # Vignette
    vignette = Image.new("L", (W, H), 255)
    vd = ImageDraw.Draw(vignette)
    for r in range(min(W, H)//2, 0, -1):
        vd.ellipse([W//2-r, H//2-r, W//2+r, H//2+r], fill=int(255*(1-(r/(min(W,H)//2))**3)))
    vignette = vignette.filter(ImageFilter.GaussianBlur(80))
    canvas = Image.blend(canvas, Image.new("RGB", (W, H), (0,0,0)), 1 - np.mean(vignette)/255)

    # Pencil sketch filter
    img_cv = cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)
    inv = 255 - gray
    blur = cv2.GaussianBlur(inv, (21, 21), 0)
    pencil = cv2.divide(gray, 255 - blur, scale=256)
    pencil_color = cv2.cvtColor(pencil, cv2.COLOR_GRAY2BGR)
    blended = cv2.addWeighted(img_cv, 0.3, pencil_color, 0.7, 0)
    canvas = Image.fromarray(cv2.cvtColor(blended, cv2.COLOR_BGR2RGB))

    # Text overlay
    try:
        font_paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                      "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                      "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"]
        fp = next((p for p in font_paths if os.path.exists(p)), None)
        if fp:
            font = ImageFont.truetype(fp, 42)
            words = scene_desc.split()
            phrase = " ".join(words[:6])
            if len(phrase) > 60:
                phrase = phrase[:57] + "..."
            bbox = draw.textbbox((0, 0), phrase, font=font)
            tw, th = bbox[2]-bbox[0], bbox[3]-bbox[1]
            tx, ty = (W-tw)//2, H - 180 - th
            overlay = Image.new("RGBA", (W, th+40), (0,0,0,0))
            od = ImageDraw.Draw(overlay)
            od.rounded_rectangle([(tx-20, 0), (tx+tw+20, th+40)], radius=8, fill=(0,0,0,120))
            canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
            draw = ImageDraw.Draw(canvas)
            draw.text((tx, ty+20), phrase, font=font, fill=(*accent,))
    except Exception as e:
        log(f"Text skip: {e}")

    canvas.save(output_path, "JPEG", quality=85)

# ============================================================
# 4. TTS + VIDEO
# ============================================================

def generate_tts(text, output_path, speed=155):
    subprocess.run(["espeak-ng", "-v", "en", "-s", str(speed), "-p", "50",
                    "-w", str(output_path), "--", text],
                   capture_output=True, timeout=60, check=True)

def compile_scene(image_path, audio_path, output_path, scene_num):
    subprocess.run([
        "ffmpeg", "-y", "-loop", "1", "-i", str(image_path), "-i", str(audio_path),
        "-c:v", "libx264", "-tune", "stillimage", "-preset", "ultrafast",
        "-c:a", "aac", "-b:a", "128k", "-pix_fmt", "yuv420p",
        "-vf", f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=decrease,pad={VIDEO_WIDTH}:{VIDEO_HEIGHT}:-1:-1:color=black",
        "-movflags", "+faststart", "-shortest", str(output_path)
    ], check=True, capture_output=True, timeout=120)
    log(f"Scene {scene_num} done")

def concat_videos(scene_files, output_path):
    list_path = output_path.parent / "concat.txt"
    with open(list_path, "w") as f:
        for sf in scene_files:
            f.write(f"file '{sf.absolute()}'\n")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0",
                    "-i", str(list_path), "-c", "copy", str(output_path)],
                   check=True, capture_output=True, timeout=300)
    list_path.unlink(missing_ok=True)

# ============================================================
# MAIN PIPELINE
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="Local Sketch Video Generator")
    parser.add_argument("--script-file", help="Path to script file")
    parser.add_argument("--script", help="Script text directly")
    parser.add_argument("--style", default="sketch")
    parser.add_argument("--model", default="llama3.2:1b",
                        help="Ollama model (1.3B fast, 4.7B slower but better)")
    parser.add_argument("--output", default="./qareen_video")
    parser.add_argument("--fast", action="store_true", help="Skip LLM, split by paragraphs only")
    args = parser.parse_args()

    script_text = args.script
    if args.script_file:
        with open(args.script_file) as f:
            script_text = f.read()
    if not script_text:
        print("Error: provide --script or --script-file"); sys.exit(1)

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = output_dir / "temp"
    temp_dir.mkdir(exist_ok=True)

    # STEP 1: Generate scenes
    log("=" * 60)
    log("STEP 1/4: Generating scenes...")

    if args.fast:
        # Just split paragraphs directly as scenes (no LLM)
        scenes = []
        paragraphs = [p.strip() for p in re.split(r'\n\s*\n', script_text) if p.strip()]
        for i, para in enumerate(paragraphs):
            scenes.append({
                "voiceover": para,
                "imagePrompt": f"Sketch-style illustration. Scene from the Qareen narrative. Dramatic mood.",
                "animation": "slow pan left"
            })
        title = "The Story of the Shadowless Shadow"
    else:
        # Split script into chunks, process each with Ollama
        chunks = split_script(script_text, max_chunk_words=200)
        log(f"Split script into {len(chunks)} chunks")

        # Pre-warm model
        log("Warming model...")
        call_ollama("hello", model=args.model, max_tokens=5)

        all_scenes = []
        for ci, chunk in enumerate(chunks):
            log(f"Processing chunk {ci+1}/{len(chunks)} ({len(chunk.split())} words)...")
            try:
                chunk_scenes = chunk_to_scenes(chunk, ci, len(chunks), style=args.style, model=args.model)
                all_scenes.extend(chunk_scenes)
                log(f"  -> got {len(chunk_scenes)} scenes")
            except Exception as e:
                log(f"  -> chunk {ci+1} failed: {e}, using fallback")
                all_scenes.append({
                    "voiceover": chunk[:500],
                    "imagePrompt": f"Sketch-style scene, {args.style} art, dramatic atmosphere",
                    "animation": "slow pan"
                })

        # Remove duplicate / near-empty voiceovers
        seen = set()
        deduped = []
        for s in all_scenes:
            v = s.get("voiceover", "").strip()
            if len(v) > 20 and v[:40] not in seen:
                seen.add(v[:40])
                deduped.append(s)
        scenes = deduped
        title = "The Story of the Shadowless Shadow"

    if not scenes:
        log("ERROR: No scenes generated!"); sys.exit(1)
    log(f"Generated {len(scenes)} scenes")

    # Save scenes.json
    scenes_data = {"title": title, "scenes": scenes}
    with open(output_dir / "scenes.json", "w") as f:
        json.dump(scenes_data, f, indent=2)
    log(f"Saved scenes.json ({len(scenes)} scenes)")

    # STEP 2+3: Images + TTS + Compile per scene
    log("=" * 60)
    log(f"STEP 2-4/4: Generating {len(scenes)} images, TTS, and scenes...")

    scene_files = []
    for i, scene in enumerate(scenes):
        sn = i + 1
        log(f"--- Scene {sn}/{len(scenes)} ---")

        img_path = temp_dir / f"s{i:04d}.jpg"
        tts_path = temp_dir / f"s{i:04d}.wav"
        vid_path = temp_dir / f"s{i:04d}.mp4"

        create_sketch_image(scene.get("imagePrompt", ""), img_path, seed=i*999)
        vo = scene.get("voiceover", "")[:500]
        generate_tts(vo, tts_path, speed=160)
        compile_scene(img_path, tts_path, vid_path, sn)

        img_path.unlink(missing_ok=True)
        tts_path.unlink(missing_ok=True)
        scene_files.append(vid_path)

    # STEP 4: Concatenate
    log("=" * 60)
    log("STEP 4/4: Concatenating final video...")
    final_path = output_dir / "The_Story_of_the_Shadowless_Shadow.mp4"
    concat_videos(scene_files, final_path)

    for sf in scene_files:
        sf.unlink(missing_ok=True)

    log("=" * 60)
    log(f"DONE! Video: {final_path}")
    log(f"Scenes: {len(scenes)}, Duration: ~{len(scenes)*8}s = {len(scenes)*8//60}m{len(scenes)*8%60}s")

if __name__ == "__main__":
    main()
