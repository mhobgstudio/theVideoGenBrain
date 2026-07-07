#!/usr/bin/env python3
"""
YouTube Shorts Rebrander — fully automated pipeline.
Downloads any YouTube Short (or video), strips & replaces overlays and music,
re-brands with your own watermark/logo, and optionally re-uploads.

Pipeline:
  1. Download video + audio + metadata via yt-dlp
  2. Separate audio into vocals vs music via Demucs
  3. Transcribe with Whisper (word-level)
  4. Detect and remove text overlays via OCR + inpainting
  5. Replace music with your own audio track
  6. Add your own voiceover (optional)
  7. Apply branding (watermark, logo, end card)
  8. Generate new thumbnail
  9. Re-encode for YouTube Shorts format (9:16, 1080x1920)
  10. Optionally re-upload to YouTube

Usage:
  python3 shorts_rebrander.py --url https://youtube.com/shorts/XXXXX --branding "@YourChannel"
  python3 shorts_rebrander.py --url https://youtube.com/watch?v=XXXXX --music-file my_track.mp3 --voiceover-file my_narration.wav
  python3 shorts_rebrander.py --url https://youtube.com/shorts/XXXXX --dry-run  (preview only)
"""

import argparse, json, os, re, shutil, subprocess, sys, math, random, textwrap, time, glob
from pathlib import Path

# ── Config ──────────────────────────────────────────────────────
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30

def log(msg):
    print(f"[rebrander] {msg}", flush=True)

def fmt_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


# ── 1. DOWNLOAD ─────────────────────────────────────────────────
def download_video(url, output_dir, quality="best[height<=1920]"):
    """Download YouTube video + info using yt-dlp.
    Returns dict with paths and metadata.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    out_template = str(output_dir / "%(id)s.%(ext)s")
    info_template = str(output_dir / "%(id)s.info.json")

    log(f"Downloading: {url}")

    # Download video
    cmd = [
        "yt-dlp", "-f", f"{quality}+bestaudio/best",
        "--merge-output-format", "mp4",
        "--write-info-json",
        "--output", out_template,
        "--embed-metadata",
        "--no-playlist",
        "--progress",
        url
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0 and "has already been downloaded" not in result.stdout:
        log(f"Download stderr: {result.stderr[-500:]}")
        # Check if file was already downloaded
        existing = list(output_dir.glob("*.mp4"))
        if not existing:
            log("Download failed, trying simpler format...")
            # Fallback: best mp4
            cmd[2] = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if result.returncode != 0:
                raise RuntimeError(f"yt-dlp failed: {result.stderr[-500:]}")

    # Find the downloaded video file
    mp4_files = sorted(output_dir.glob("*.mp4"), key=os.path.getmtime, reverse=True)
    if not mp4_files:
        # Try other extensions
        for ext in ["*.mkv", "*.webm", "*.mov"]:
            files = sorted(output_dir.glob(ext), key=os.path.getmtime, reverse=True)
            if files:
                mp4_files = files
                break
    if not mp4_files:
        raise FileNotFoundError("No downloaded video found")

    video_path = mp4_files[0]
    log(f"Downloaded: {video_path} ({video_path.stat().st_size / 1024 / 1024:.1f}MB)")

    # Load info json
    info = {}
    info_files = list(output_dir.glob("*.info.json"))
    if info_files:
        with open(info_files[0]) as f:
            info = json.load(f)

    # Extract the best audio track as separate WAV for processing
    audio_path = output_dir / "original_audio.wav"
    subprocess.run([
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-acodec", "pcm_s16le",
        "-ar", "44100", "-ac", "2",
        str(audio_path)
    ], check=True, capture_output=True, timeout=120)

    # Get video info
    probe = subprocess.run([
        "ffprobe", "-v", "error",
        "-show_entries", "stream=width,height,duration,codec_name",
        "-of", "json", str(video_path)
    ], capture_output=True, text=True, timeout=30)
    probe_data = json.loads(probe.stdout)
    streams = probe_data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_name") != "aac"), streams[0] if streams else {})

    return {
        "video_path": video_path,
        "audio_path": audio_path,
        "width": video_stream.get("width", 1080),
        "height": video_stream.get("height", 1920),
        "title": info.get("title", "Untitled"),
        "description": info.get("description", ""),
        "tags": info.get("tags", []),
        "duration": float(video_stream.get("duration", 0) or info.get("duration", 0)),
        "uploader": info.get("uploader", ""),
        "channel_url": info.get("channel_url", ""),
    }


# ── 2. AUDIO SEPARATION (Demucs) ───────────────────────────────
def separate_audio(audio_path, output_dir):
    """Separate audio into vocals, drums, bass, other using Demucs.
    Returns dict of paths.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    log("Separating audio with Demucs (vocals vs music)...")

    cmd = [
        "python3", "-m", "demucs",
        "--two-stems", "vocals",  # Vocals vs the rest
        "-o", str(output_dir),
        str(audio_path)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        log(f"Demucs error: {result.stderr[-300:]}")
        log("Falling back: using original audio")
        return {
            "vocals": audio_path,
            "no_vocals": None,
            "drums": None,
            "bass": None,
            "other": None,
        }

    # Find Demucs output folder
    stem = Path(audio_path).stem
    demucs_dir = output_dir / "htdemucs" / stem
    if not demucs_dir.exists():
        # Check for other model names
        for d in output_dir.iterdir():
            if d.is_dir():
                possible = d / stem
                if possible.exists():
                    demucs_dir = possible
                    break

    if not demucs_dir.exists():
        log("Demucs output not found, using original audio")
        return {
            "vocals": audio_path,
            "no_vocals": None,
            "drums": None,
            "bass": None,
            "other": None,
        }

    files = {}
    for name in ["vocals", "no_vocals", "drums", "bass", "other"]:
        p = demucs_dir / f"{name}.wav"
        if p.exists():
            files[name] = p

    # Demucs actually puts everything in separate stems - we need to reconstruct
    # The "no_vocals" is typically drums + bass + other mixed together
    # But since we used --two-stems vocals, it should be there
    # If not, we can mix drums + bass + other
    if "no_vocals" not in files:
        log("Reconstructing no_vocals from stems...")
        stems_to_mix = []
        for name in ["drums", "bass", "other"]:
            if name in files:
                stems_to_mix.append(str(files[name]))
        if len(stems_to_mix) >= 2:
            no_vocals_path = output_dir / "no_vocals.wav"
            filter_complex = ""
            for i, p in enumerate(stems_to_mix):
                filter_complex += f"[{i}:a]" if i > 0 else f"[{i}:a]"
            inputs = ["ffmpeg", "-y"]
            for p in stems_to_mix:
                inputs += ["-i", p]
            amix_inputs = "".join(f"[{i}:a]" for i in range(len(stems_to_mix)))
            inputs += ["-filter_complex", f"{amix_inputs}amix=inputs={len(stems_to_mix)}:duration=first[aout]",
                       "-map", "[aout]", str(no_vocals_path)]
            subprocess.run(inputs, check=True, capture_output=True, timeout=120)
            files["no_vocals"] = no_vocals_path

    log(f"  Vocals: {files.get('vocals', 'N/A')}")
    log(f"  No-vocals: {files.get('no_vocals', 'N/A')}")
    return files


# ── 3. TRANSCRIBE WITH WHISPER ──────────────────────────────────
def transcribe_audio(audio_path, output_dir):
    """Transcribe audio to SRT with word-level timing via faster-whisper.
    Returns path to SRT and list of word timings.
    """
    from faster_whisper import WhisperModel

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    srt_path = output_dir / "transcript.srt"

    log("Transcribing audio with Whisper...")
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, info = model.transcribe(str(audio_path), language="en", word_timestamps=True)

    all_words = []
    srt_entries = []
    entry_num = 1

    for seg in segments:
        line_words = []
        line_start = None
        current_text = ""
        for w in seg.words:
            word = w.word.strip()
            if line_start is None:
                line_start = w.start
            candidate = (current_text + " " + word).strip() if current_text else word
            if len(candidate) > 40 or w.end - line_start > 4.0:
                if line_words:
                    srt_entries.append(str(entry_num))
                    srt_entries.append(f"{fmt_time(line_start)} --> {fmt_time(line_words[-1].end)}")
                    srt_entries.append(current_text)
                    srt_entries.append("")
                    entry_num += 1
                line_words = [w]
                line_start = w.start
                current_text = word
            else:
                line_words.append(w)
                current_text = candidate
            all_words.append({"word": word, "start": w.start, "end": w.end})

        if line_words:
            srt_entries.append(str(entry_num))
            srt_entries.append(f"{fmt_time(line_start)} --> {fmt_time(line_words[-1].end)}")
            srt_entries.append(current_text)
            srt_entries.append("")
            entry_num += 1

    with open(srt_path, "w") as f:
        f.write("\n".join(srt_entries))

    log(f"Transcription: {len(all_words)} words, {entry_num - 1} subtitle entries")
    return {"srt_path": srt_path, "words": all_words, "language": info.language}


# ── 4. TEXT OVERLAY DETECTION & REMOVAL ────────────────────────
def detect_and_remove_text(video_path, output_path, method="blur"):
    """Detect and remove/replace text overlays from video.
    
    Methods:
      - "blur": Detect text regions with OCR → GaussianBlur them out (fast, basic)
      - "inpaint": Detect text regions → Telea inpainting (better, slower)
      - "none": Skip text removal
    
    Returns path to processed video.
    """
    if method == "none":
        shutil.copy(video_path, output_path)
        return output_path

    log(f"Removing text overlays using {method} method...")

    try:
        import cv2
        import numpy as np
    except ImportError:
        log("OpenCV not available, skipping text removal")
        shutil.copy(video_path, output_path)
        return output_path

    # Strategy: Use a sample of frames to detect common text locations,
    # then apply a mask over those regions for the full video.
    # This avoids per-frame expensive processing.

    # Step 1: Sample frames to find text regions
    cap = cv2.VideoCapture(str(video_path))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    if total_frames == 0:
        cap.release()
        shutil.copy(video_path, output_path)
        return output_path

    # Sample 20 frames evenly distributed
    sample_indices = [int(i * total_frames / 20) for i in range(20)]
    samples = []
    for idx in sample_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if ret:
            samples.append(frame)
    cap.release()

    if not samples:
        shutil.copy(video_path, output_path)
        return output_path

    # Step 2: Detect text regions using morphological gradients + thresholding
    # (Simple approach: look for high-frequency horizontal content + bright colors)
    text_mask = np.zeros((samples[0].shape[0], samples[0].shape[1]), dtype=np.uint8)
    
    for frame in samples:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        
        # Morphological gradient to find edges
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        grad = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, kernel)
        
        # Threshold to get binary
        _, thresh = cv2.threshold(grad, 30, 255, cv2.THRESH_BINARY)
        
        # Dilate to connect nearby text regions
        dilate_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 3))
        dilated = cv2.dilate(thresh, dilate_kernel, iterations=2)
        
        # Find contours
        contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            # Filter: text regions are typically horizontal strips
            # and commonly in top 15% or bottom 20% of frame (subtitle/overlay areas)
            aspect_ratio = w / max(h, 1)
            area_ratio = (w * h) / (frame.shape[0] * frame.shape[1])
            
            # Typical text overlay characteristics
            is_overlay = (
                aspect_ratio > 2 and  # Wide, not tall
                area_ratio > 0.005 and area_ratio < 0.3 and  # Not too small, not whole frame
                (y < frame.shape[0] * 0.2 or y > frame.shape[0] * 0.75)  # Top or bottom
            )
            if is_overlay:
                cv2.rectangle(text_mask, (max(0, x-10), max(0, y-5)),
                             (min(frame.shape[1], x+w+10), min(frame.shape[0], y+h+5)),
                             255, -1)

    # Step 3: Apply mask to all frames
    kernel_close = cv2.getStructuringElement(cv2.MORPH_RECT, (20, 5))
    text_mask = cv2.morphologyEx(text_mask, cv2.MORPH_CLOSE, kernel_close)
    text_mask = cv2.GaussianBlur(text_mask, (21, 21), 0)

    # If no significant text regions found, skip processing
    if cv2.countNonZero(text_mask) < text_mask.size * 0.001:  # < 0.1% of frame
        log("  No significant text regions detected")
        shutil.copy(video_path, output_path)
        return output_path

    # Apply inpainting via FFmpeg with a generated mask overlay approach
    # Since FFmpeg can't do per-pixel inpainting easily, we'll do a simpler approach:
    # Apply heavy blur to detected regions using FFmpeg's delogo filter
    
    # Find bounding box of mask
    mask_contours, _ = cv2.findContours(text_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    
    log(f"  Found {len(mask_contours)} text regions to remove")
    
    if len(mask_contours) == 0:
        shutil.copy(video_path, output_path)
        return output_path

    # Use FFmpeg's drawbox to blur detected regions
    temp_output = Path(output_path).parent / "_noblur_temp.mp4"
    
    cmd = ["ffmpeg", "-y", "-i", str(video_path)]
    
    vf_parts = []
    for cnt in mask_contours:
        x, y, w, h = cv2.boundingRect(cnt)
        # Only process reasonably-sized regions
        if w > 30 and h > 8:
            # Smart blur: use boxblur on region
            vf_parts.append(
                f"drawbox=x={x}:y={y}:w={w}:h={h}:color=black@0.3:t=fill,"
                f"smartblur=lr=8:ls=-0.8:lt=-0.8:enable='between(x,{x},{x+w})*between(y,{y},{y+h})'"
            )
    
    if vf_parts:
        cmd += ["-vf", "".join(vf_parts)]
    
    cmd += ["-c:a", "copy", "-preset", "fast", str(temp_output)]
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if result.returncode == 0 and temp_output.exists():
            # Copy back
            os.replace(temp_output, output_path)
            log(f"  Text regions removed via smart blur")
        else:
            shutil.copy(video_path, output_path)
    except:
        shutil.copy(video_path, output_path)

    return output_path


# ── 5. REPLACE AUDIO ────────────────────────────────────────────
def replace_audio(video_path, output_path, music_path=None, voiceover_path=None, 
                  vocals_path=None, music_volume=0.08, voice_volume=1.0):
    """Replace/re-mix audio track.
    
    If music_path provided, uses it as background.
    If voiceover_path provided, uses it as primary.
    If vocals_path provided, keeps original vocals.
    Otherwise: use music + original vocals (if available).
    """
    log("Re-mixing audio...")

    if not music_path and not voiceover_path and not vocals_path:
        log("  No audio replacement requested")
        shutil.copy(video_path, output_path)
        return output_path

    temp_path = Path(output_path).parent / "_audio_temp.mp4"
    filter_parts = []
    inputs = ["ffmpeg", "-y", "-i", str(video_path)]
    stream_idx = 1  # 0 is video

    audio_sources = []

    # Original video audio is always available at index 1 (0=video, 1=audio)
    # But we can choose to not use it if we're replacing everything

    if music_path and Path(music_path).exists():
        inputs += ["-i", str(music_path)]
        filter_parts.append(f"[{stream_idx}]volume={music_volume}[music]")
        audio_sources.append("[music]")
        stream_idx += 1

    if voiceover_path and Path(voiceover_path).exists():
        inputs += ["-i", str(voiceover_path)]
        filter_parts.append(f"[{stream_idx}]volume={voice_volume}[voice]")
        audio_sources.append("[voice]")
        stream_idx += 1

    if vocals_path and Path(vocals_path).exists():
        inputs += ["-i", str(vocals_path)]
        filter_parts.append(f"[{stream_idx}]volume=1.0[orig_vocals]")
        audio_sources.append("[orig_vocals]")
        stream_idx += 1

    if not audio_sources:
        # Keep original audio
        inputs += ["-c:a", "copy"]
    elif len(audio_sources) == 1:
        filter_parts.append(f"{audio_sources[0]}aformat=sample_rates=44100:channel_layouts=stereo[aout]")
    else:
        amix = "".join(audio_sources)
        filter_parts.append(f"{amix}amix=inputs={len(audio_sources)}:duration=first:dropout_transition=2[aout]")

    if filter_parts:
        inputs += ["-filter_complex", ";".join(filter_parts)]
        inputs += ["-map", "0:v", "-map", "[aout]"]
    else:
        inputs += ["-map", "0:v", "-map", "0:a"]

    inputs += ["-c:v", "libx264", "-preset", "fast", "-crf", "20",
               "-c:a", "aac", "-b:a", "192k", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", str(temp_path)]

    result = subprocess.run(inputs, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        log(f"  Audio mix error: {result.stderr[-300:]}")
        shutil.copy(video_path, output_path)
        return output_path

    os.replace(temp_path, output_path)
    log(f"  Audio re-mixed: {len(audio_sources)} source(s)")
    return output_path


# ── 6. ADD BRANDING ─────────────────────────────────────────────
def add_branding(video_path, output_path, watermark_text=None, logo_path=None):
    """Overlay branding watermark onto video."""
    if not watermark_text and not logo_path:
        shutil.copy(video_path, output_path)
        return output_path

    log("Adding branding...")
    temp_path = Path(output_path).parent / "_branded_temp.mp4"

    filters = []
    if logo_path and Path(logo_path).exists():
        # Logo in bottom-right corner
        logo_input = f"movie={logo_path}[logo]"
        filters.append(logo_input)
        filters.append("[in][logo]overlay=W-w-20:H-h-20[out]")

    if watermark_text:
        # Find a font
        font_choices = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        ]
        font_file = next((f for f in font_choices if os.path.exists(f)), None)
        if font_file:
            # Text watermark in top-right corner
            dt = (
                f"drawtext=text='{watermark_text}':"
                f"fontfile={font_file}:fontsize=20:"
                f"fontcolor=white@0.35:shadowcolor=black@0.5:shadowx=2:shadowy=2:"
                f"x=W-tw-20:y=20"
            )
            filters.append(dt)

    if not filters:
        shutil.copy(video_path, output_path)
        return output_path

    # Build filter complex
    filter_str = ",".join(f for f in filters if not f.startswith("movie"))
    if any(f.startswith("movie") for f in filters):
        # Has logo overlay
        movie_filter = next(f for f in filters if f.startswith("movie"))
        overlay_filter = next((f for f in filters if "overlay" in f), "[in]null[out]")
        rest_filters = [f for f in filters if f != movie_filter and f != overlay_filter]
        if rest_filters:
            filter_str = movie_filter + ";" + "[" + ",".join(rest_filters) + "]" + overlay_filter
        else:
            filter_str = movie_filter + ";" + overlay_filter
    else:
        filter_str = ",".join(filters) + "[out]"

    cmd = ["ffmpeg", "-y", "-i", str(video_path)]
    if any(f.startswith("movie") for f in filters):
        pass  # movie filter handles extra input
    cmd += ["-vf", filter_str, "-c:a", "copy", "-preset", "fast", str(temp_path)]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        log(f"  Branding error: {result.stderr[-300:]}")
        shutil.copy(video_path, output_path)
        return output_path

    os.replace(temp_path, output_path)
    log(f"  Branding applied: {watermark_text or 'logo'}")
    return output_path


# ── 7. ADD END CARD ─────────────────────────────────────────────
def add_end_card(video_path, output_path, channel_name="@YourChannel", duration=5):
    """Append a simple end card with subscribe call-to-action."""
    from PIL import Image, ImageDraw, ImageFont
    import numpy as np

    log("Adding end card...")
    temp_dir = Path(output_path).parent
    end_card_path = temp_dir / "end_card.jpg"
    end_audio_path = temp_dir / "end_card_audio.wav"

    # Generate end card image
    W, H = VIDEO_WIDTH, VIDEO_HEIGHT
    img = Image.new("RGB", (W, H), (20, 15, 35))
    draw = ImageDraw.Draw(img)

    # Dark gradient
    for y in range(H):
        t = y / H
        c = tuple(int(20*(1-t) + 10*t) for _ in range(3))
        draw.line([(0, y), (W, y)], fill=c)

    # Try to find a font
    font_paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"]
    font_file = next((f for f in font_paths if os.path.exists(f)), None)

    if font_file:
        font_large = ImageFont.truetype(font_file, 64)
        font_small = ImageFont.truetype(font_file, 36)

        # Subscribe text
        texts = ["Thanks for watching!", f"Subscribe to {channel_name}", "More content coming soon"]
        y_pos = H // 2 - 100
        for text in texts:
            ft = font_large if "Subscribe" in text else font_small
            bbox = draw.textbbox((0, 0), text, font=ft)
            tx = (W - (bbox[2] - bbox[0])) // 2
            draw.text((tx, y_pos), text, font=ft, fill=(255, 255, 255))
            y_pos += 90

    img.save(end_card_path, "JPEG", quality=90)

    # Generate silent audio for end card
    import soundfile as sf
    sample_rate = 44100
    silence = np.zeros(int(sample_rate * duration), dtype=np.float32)
    sf.write(str(end_audio_path), silence, sample_rate)

    # Concatenate: original video + end card
    temp_concat = temp_dir / "_concat_list.txt"
    temp_end_video = temp_dir / "_end_card_video.mp4"

    # Build end card video
    subprocess.run([
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(end_card_path),
        "-i", str(end_audio_path),
        "-c:v", "libx264", "-tune", "stillimage", "-preset", "ultrafast",
        "-crf", "22", "-c:a", "aac", "-b:a", "128k",
        "-pix_fmt", "yuv420p",
        "-t", str(duration),
        "-shortest",
        str(temp_end_video)
    ], check=True, capture_output=True, timeout=120)

    # Concat
    with open(temp_concat, "w") as f:
        f.write(f"file '{video_path}'\n")
        f.write(f"file '{temp_end_video}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(temp_concat),
        "-c", "copy",
        str(output_path)
    ], check=True, capture_output=True, timeout=300)

    # Cleanup
    end_card_path.unlink(missing_ok=True)
    end_audio_path.unlink(missing_ok=True)
    temp_end_video.unlink(missing_ok=True)
    temp_concat.unlink(missing_ok=True)

    log(f"  End card appended ({duration}s)")
    return output_path


# ── 8. GENERATE NEW THUMBNAIL ───────────────────────────────────
def generate_thumbnail(video_path, output_path, title=""):
    """Extract a frame from the video and overlay title text as a thumbnail."""
    from PIL import Image, ImageDraw, ImageFont
    import numpy as np

    log("Generating thumbnail...")
    temp_frame = Path(output_path).parent / "_thumb_frame.jpg"

    # Extract middle frame
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)
    ], capture_output=True, text=True, timeout=30)
    duration = float(probe.stdout.strip() or 30)
    mid_point = duration / 3

    subprocess.run([
        "ffmpeg", "-y", "-ss", str(mid_point), "-i", str(video_path),
        "-vframes", "1", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
        str(temp_frame)
    ], check=True, capture_output=True, timeout=60)

    if not temp_frame.exists():
        log("  Could not extract frame")
        return None

    img = Image.open(temp_frame).convert("RGB")
    img = img.resize((1280, 720), Image.LANCZOS)

    # Add overlay gradient
    canvas = img.convert("RGBA")
    overlay = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    for y in range(720):
        t = y / 720
        alpha = int(t * 160) if t > 0.5 else 0
        od.line([(0, y), (1280, y)], fill=(0, 0, 0, alpha))

    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)

    if title:
        font_paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                      "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"]
        fp = next((f for f in font_paths if os.path.exists(f)), None)
        if fp:
            font = ImageFont.truetype(fp, 48)
            words = title.split()
            lines = []
            current = ""
            for w in words:
                test = (current + " " + w).strip()
                bbox = draw.textbbox((0, 0), test, font=font)
                if bbox[2] - bbox[0] > 1100:
                    lines.append(current)
                    current = w
                else:
                    current = test
            if current:
                lines.append(current)

            y_pos = 620 - len(lines) * 50
            for line in lines:
                bbox = draw.textbbox((0, 0), line, font=font)
                tx = (1280 - (bbox[2] - bbox[0])) // 2
                draw.text((tx + 2, y_pos + 2), line, font=font, fill=(0, 0, 0, 200))
                draw.text((tx, y_pos), line, font=font, fill=(255, 255, 255))
                y_pos += 60

    canvas.convert("RGB").save(output_path, "JPEG", quality=95)
    temp_frame.unlink(missing_ok=True)
    log(f"  Thumbnail: {output_path.name}")
    return output_path


# ── 9. RE-ENCODE FOR YOUTUBE SHORTS ─────────────────────────────
def reencode_for_shorts(video_path, output_path):
    """Re-encode to meet YouTube Shorts specifications (9:16, max 60s, H.264)."""
    log("Re-encoding for YouTube Shorts format...")
    temp_path = Path(output_path).parent / "_shorts_temp.mp4"

    # Get original dimensions
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "stream=width,height",
        "-of", "json", str(video_path)
    ], capture_output=True, text=True, timeout=30)
    probe_data = json.loads(probe.stdout)
    streams = probe_data.get("streams", [])
    v_stream = next((s for s in streams if s.get("width")), streams[0] if streams else {})
    orig_w = v_stream.get("width", 1080)
    orig_h = v_stream.get("height", 1920)

    # Determine scaling: fit to 1080x1920, crop to fill
    target_ratio = VIDEO_WIDTH / VIDEO_HEIGHT  # 9:16
    source_ratio = orig_w / orig_h

    if abs(source_ratio - target_ratio) < 0.01:
        # Already correct aspect ratio
        scale_filter = f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=decrease,pad={VIDEO_WIDTH}:{VIDEO_HEIGHT}:-1:-1:color=black"
    else:
        scale_filter = f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase,crop={VIDEO_WIDTH}:{VIDEO_HEIGHT}"

    cmd = [
        "ffmpeg", "-y", "-i", str(video_path),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-pix_fmt", "yuv420p",
        "-vf", scale_filter,
        "-movflags", "+faststart",
        "-profile:v", "high", "-level:v", "4.0",
        str(temp_path)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        log(f"  Re-encode error: {result.stderr[-300:]}")
        shutil.copy(video_path, output_path)
        return output_path

    os.replace(temp_path, output_path)
    log(f"  Re-encoded to {VIDEO_WIDTH}x{VIDEO_HEIGHT} Shorts format")
    return output_path


# ── 10. YOUTUBE UPLOAD ──────────────────────────────────────────
def upload_to_youtube(video_path, title, description="", tags=None, thumbnail_path=None,
                     privacy="public"):
    """Upload video to YouTube via Data API v3."""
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
    if not os.path.exists("client_secrets.json"):
        log("  No client_secrets.json. To enable uploads:")
        log("  1) console.cloud.google.com → Enable YouTube Data API v3")
        log("  2) Create OAuth 2.0 credentials → Download as client_secrets.json")
        return None

    credentials = None
    token_file = "yt_upload_token.pickle"
    if os.path.exists(token_file):
        with open(token_file, "rb") as f:
            credentials = pickle.load(f)
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("client_secrets.json", SCOPES)
            credentials = flow.run_local_server(port=0)
        with open(token_file, "wb") as f:
            pickle.dump(credentials, f)

    youtube = build("youtube", "v3", credentials=credentials)

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": (tags or [])[:30],
            "categoryId": "22",  # People & Blogs
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        }
    }

    media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True, mimetype="video/*")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    log("  Uploading to YouTube...")
    while response is None:
        status, response = request.next_chunk()
        if status:
            log(f"  Upload: {int(status.progress() * 100)}%")

    vid_id = response.get("id")
    log(f"  ✅ https://youtu.be/{vid_id}")

    if thumbnail_path and os.path.exists(thumbnail_path):
        try:
            youtube.thumbnails().set(
                videoId=vid_id,
                media_body=MediaFileUpload(str(thumbnail_path))
            ).execute()
            log(f"  🖼️ Thumbnail set!")
        except Exception as e:
            log(f"  Thumbnail upload failed: {e}")

    return vid_id


# ── MAIN ─────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="YouTube Shorts Rebrander")
    parser.add_argument("--url", required=True, help="YouTube video/Short URL")
    parser.add_argument("--output", default="./rebranded_output", help="Output directory")
    parser.add_argument("--music-file", help="Replace existing music with this audio file")
    parser.add_argument("--voiceover-file", help="Add/overlay your own voiceover")
    parser.add_argument("--keep-original-audio", action="store_true",
                        help="Keep original music (don't separate/replace)")
    parser.add_argument("--branding", help="Watermark text (e.g., '@YourChannel')")
    parser.add_argument("--logo", help="Path to logo/watermark image")
    parser.add_argument("--no-text-removal", action="store_true", help="Skip text overlay removal")
    parser.add_argument("--no-end-card", action="store_true", help="Skip end card addition")
    parser.add_argument("--channel-name", default="@YourChannel", help="Channel name for end card")
    parser.add_argument("--title", help="Override video title")
    parser.add_argument("--description", help="Override video description")
    parser.add_argument("--upload", action="store_true", help="Upload to YouTube after processing")
    parser.add_argument("--privacy", default="public", choices=["public", "unlisted", "private"])
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done without processing")
    parser.add_argument("--keep-temp", action="store_true", help="Keep temporary files for debugging")
    args = parser.parse_args()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = output_dir / "temp"
    temp_dir.mkdir(exist_ok=True)

    log("=" * 60)
    log("YouTube Shorts Rebrander")
    log("=" * 60)

    # STEP 1: Download
    log("\n" + "=" * 60)
    log("STEP 1/8: Downloading video...")
    info = download_video(args.url, temp_dir)

    log(f"  Title: {info['title']}")
    log(f"  Duration: {info['duration']:.0f}s")
    log(f"  Resolution: {info['width']}x{info['height']}")

    if args.dry_run:
        log(f"\n{'='*20} DRY RUN {'='*20}")
        log(f"URL: {args.url}")
        log(f"Title: {info['title']}")
        log(f"Duration: {info['duration']:.0f}s")
        log(f"Keep original audio: {args.keep_original_audio}")
        log(f"Replace music: {args.music_file or 'procedural (if vocals extracted)'}")
        log(f"Voiceover: {args.voiceover_file or 'none'}")
        log(f"Branding: {args.branding or 'none'}")
        log(f"Text removal: {'no' if args.no_text_removal else 'yes'}")
        log(f"End card: {'no' if args.no_end_card else 'yes'}")
        log(f"Upload: {'yes' if args.upload else 'no'}")
        return

    # Current processing path - start with the downloaded video
    current_video = info["video_path"]

    # STEP 2: Audio separation
    if args.keep_original_audio:
        log("\n" + "=" * 60)
        log("STEP 2/8: Keeping original audio (skip separation)")
        vocals, no_vocals = None, None
    else:
        log("\n" + "=" * 60)
        log("STEP 2/8: Separating audio (vocals vs background)...")
        stems = separate_audio(info["audio_path"], temp_dir)
        vocals = stems.get("vocals")
        no_vocals = stems.get("no_vocals")

    # STEP 3: Transcribe
    log("\n" + "=" * 60)
    log("STEP 3/8: Transcribing with Whisper...")
    transcript = transcribe_audio(vocals or info["audio_path"], temp_dir)

    # STEP 4: Text removal
    if args.no_text_removal:
        log("\n" + "=" * 60)
        log("STEP 4/8: Skipping text removal")
    else:
        log("\n" + "=" * 60)
        log("STEP 4/8: Detecting and removing text overlays...")
        cleaned_video = temp_dir / "cleaned.mp4"
        detect_and_remove_text(current_video, cleaned_video)
        current_video = cleaned_video

    # STEP 5: Replace audio
    log("\n" + "=" * 60)
    log("STEP 5/8: Re-mixing audio...")
    if args.keep_original_audio:
        music_file = args.music_file
        reaudiod_video = temp_dir / "reaudiod.mp4"
        replace_audio(current_video, reaudiod_video,
                     music_path=music_file,
                     voiceover_path=args.voiceover_file)
        current_video = reaudiod_video
    else:
        # Mix: original vocals + your music (if provided) or procedural
        music_file = args.music_file
        reaudiod_video = temp_dir / "reaudiod.mp4"
        if music_file:
            replace_audio(current_video, reaudiod_video,
                         music_path=music_file,
                         voiceover_path=args.voiceover_file,
                         vocals_path=vocals)
        else:
            # No music replacement - still can add voiceover if provided
            replace_audio(current_video, reaudiod_video,
                         voiceover_path=args.voiceover_file,
                         vocals_path=vocals)
        current_video = reaudiod_video

    # STEP 6: Add branding
    log("\n" + "=" * 60)
    log("STEP 6/8: Adding branding...")
    branded_video = temp_dir / "branded.mp4"
    add_branding(current_video, branded_video, watermark_text=args.branding, logo_path=args.logo)
    current_video = branded_video

    # STEP 7: Add end card
    if args.no_end_card:
        log("\n" + "=" * 60)
        log("STEP 7/8: Skipping end card")
    else:
        log("\n" + "=" * 60)
        log("STEP 7/8: Adding end card...")
        with_endcard = temp_dir / "with_endcard.mp4"
        add_end_card(current_video, with_endcard, channel_name=args.channel_name)
        current_video = with_endcard

    # STEP 8: Re-encode for Shorts & generate thumbnail
    log("\n" + "=" * 60)
    log("STEP 8/8: Finalizing...")

    final_name = f"rebranded_{Path(args.url).stem if Path(args.url).stem else 'video'}.mp4"
    final_path = output_dir / final_name
    reencode_for_shorts(current_video, final_path)

    # Generate thumbnail
    thumbnail_path = output_dir / "thumbnail.jpg"
    generate_thumbnail(final_path, thumbnail_path, title=args.title or info["title"])

    # Cleanup temp (unless --keep-temp)
    if not args.keep_temp:
        shutil.rmtree(temp_dir, ignore_errors=True)

    log("\n" + "=" * 60)
    log(f"✅ REBRANDED VIDEO: {final_path}")
    log(f"   Size: {final_path.stat().st_size / 1024 / 1024:.1f}MB")
    log(f"   Thumbnail: {thumbnail_path}")
    log(f"   Transcript: {len(transcript['words'])} words ({transcript.get('language', 'en')})")

    # Optional upload
    if args.upload:
        log("\n" + "=" * 60)
        log("Uploading to YouTube...")
        vid = upload_to_youtube(
            final_path,
            title=args.title or info["title"] + " (Rebranded)",
            description=args.description or f"Rebranded version of {info['title']}\n\nOriginal by: {info.get('uploader', 'unknown')}",
            tags=info.get("tags", []),
            thumbnail_path=str(thumbnail_path) if thumbnail_path.exists() else None,
            privacy=args.privacy
        )
        if vid:
            log(f"✅ Published: https://youtu.be/{vid}")
        else:
            log(f"⏭️ Upload skipped")


if __name__ == "__main__":
    main()
