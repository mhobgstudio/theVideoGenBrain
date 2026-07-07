import { FFmpeg } from '@ffmpeg/ffmpeg';
import { fetchFile, toBlobURL } from '@ffmpeg/util';

// Helper: fetch with a timeout to prevent indefinite hangs
async function fetchWithTimeout(url, options = {}, timeoutMs = 30000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, { ...options, signal: controller.signal });
    return res;
  } finally {
    clearTimeout(timer);
  }
}

// Helper: normalize any thrown value into a proper Error
function toError(e) {
  if (e instanceof Error) return e;
  if (typeof e === 'string') return new Error(e);
  try { return new Error(JSON.stringify(e)); } catch { return new Error('Unknown error'); }
}

export class VideoGenerator {
  constructor(onProgress) {
    this.onProgress = onProgress || (() => {});
    this.ffmpeg = new FFmpeg();
    this.loaded = false;

    // Capture FFmpeg internal logs for better error messages
    this.lastFFmpegLog = '';
    this.ffmpeg.on('log', ({ message }) => {
      this.lastFFmpegLog = message;
      if (message.includes('Error') || message.includes('error') || message.includes('Invalid')) {
        console.warn('[FFmpeg]', message);
      }
    });
  }

  async init() {
    if (this.loaded) return;
    this.onProgress('⚙️ Loading FFmpeg engine (first time only)...', 0);

    const tryLoad = async (isMultithreaded) => {
      const version = '0.12.6';
      const type = isMultithreaded ? 'umd' : 'esm'; // UMD is often more stable for multithreaded workers in dev
      const baseURL = `https://unpkg.com/@ffmpeg/core@${version}/dist/${isMultithreaded ? 'umd' : 'esm'}`;
      
      this.onProgress(`⚙️ Attempting to load FFmpeg (${isMultithreaded ? 'Multi' : 'Single'}-threaded)...`, isMultithreaded ? 0 : 1);

      try {
        await this.ffmpeg.load({
          coreURL: await toBlobURL(`${baseURL}/ffmpeg-core.js`, 'text/javascript'),
          wasmURL: await toBlobURL(`${baseURL}/ffmpeg-core.wasm`, 'application/wasm'),
          // Only add workerURL if multithreaded UMD is used
          ...(isMultithreaded ? {
            workerURL: await toBlobURL(`${baseURL}/ffmpeg-core.worker.js`, 'text/javascript'),
          } : {})
        });
        return true;
      } catch (err) {
        console.error(`FFmpeg ${isMultithreaded ? 'Multi' : 'Single'}-thread load failed:`, err);
        return false;
      }
    };

    // Attempt 1: Multithreaded (Fastest)
    let success = await tryLoad(true);

    // Attempt 2: Fallback to Single-threaded (More Compatible)
    if (!success) {
      this.onProgress('⚠️ Multithreaded FFmpeg failed. Falling back to compatible mode...', 1);
      success = await tryLoad(false);
    }

    if (success) {
      this.loaded = true;
      this.onProgress('✅ FFmpeg engine ready.', 2);
    } else {
      throw new Error(`FFmpeg failed to load in all modes. Please Ensure you are using Chrome/Edge and have a stable connection.`);
    }
  }

  async generateTTS(text, voice = 'Brian') {
    const url = `https://api.streamelements.com/kappa/v2/speech?voice=${voice}&text=${encodeURIComponent(text.substring(0, 500))}`;
    try {
      const res = await fetchWithTimeout(url, {}, 20000);
      if (!res.ok) {
        const body = await res.text().catch(() => '');
        throw new Error(`TTS API returned ${res.status}: ${body}`);
      }
      return res.blob();
    } catch (e) {
      throw toError(e);
    }
  }

  async generateImage(prompt) {
    const encodedPrompt = encodeURIComponent(prompt.substring(0, 500));
    const url = `https://image.pollinations.ai/prompt/${encodedPrompt}?width=1080&height=1920&nologo=true&seed=${Math.floor(Math.random() * 999999)}`;
    try {
      const res = await fetchWithTimeout(url, {}, 45000);
      if (!res.ok) {
        throw new Error(`Image API returned ${res.status}`);
      }
      const blob = await res.blob();
      if (blob.size < 1000) throw new Error('Image API returned an empty or corrupt image.');
      return blob;
    } catch (e) {
      throw toError(e);
    }
  }

  toUint8Array(data) {
    if (data instanceof Uint8Array) return data;
    if (data?.buffer instanceof ArrayBuffer) return new Uint8Array(data.buffer);
    if (data instanceof ArrayBuffer) return new Uint8Array(data);
    throw new Error(`Unexpected data type from ffmpeg.readFile: ${typeof data}`);
  }

  async ffmpegExec(args, label) {
    try {
      const ret = await this.ffmpeg.exec(args);
      if (ret !== 0) {
        throw new Error(`FFmpeg command "${label}" failed with exit code ${ret}. Last log: ${this.lastFFmpegLog}`);
      }
    } catch (e) {
      throw new Error(`FFmpeg "${label}" error: ${toError(e).message}. Last log: ${this.lastFFmpegLog}`);
    }
  }

  async generateVideo(scenes) {
    if (!scenes || scenes.length === 0) throw new Error('No scenes provided for video generation.');

    await this.init();

    const totalScenes = scenes.length;
    const fileList = [];

    for (let i = 0; i < scenes.length; i++) {
      const scene = scenes[i];
      const progress = Math.round((i / totalScenes) * 88);

      this.onProgress(`📥 Fetching assets for Scene ${i + 1}/${totalScenes}...`, progress);

      let imageBlob, audioBlob;
      try {
        [imageBlob, audioBlob] = await Promise.all([
          this.generateImage(scene.imagePrompt || 'abstract background, sketch style'),
          this.generateTTS(scene.voiceover || 'Narration unavailable.'),
        ]);
      } catch (e) {
        throw new Error(`Scene ${i + 1} asset fetch failed: ${toError(e).message}`);
      }

      const imgName = `scene_${i}.jpg`;
      const audName = `scene_${i}.mp3`;
      const outName = `out_${i}.mp4`;

      try {
        await this.ffmpeg.writeFile(imgName, await fetchFile(imageBlob));
        await this.ffmpeg.writeFile(audName, await fetchFile(audioBlob));
      } catch (e) {
        throw new Error(`Scene ${i + 1} write to WASM FS failed: ${toError(e).message}`);
      }

      this.onProgress(`🎬 Encoding Scene ${i + 1}/${totalScenes}...`, progress + 1);

      // Encode: loop image until audio ends. Use safe scale filter without pad arithmetic issues.
      await this.ffmpegExec([
        '-loop', '1',
        '-i', imgName,
        '-i', audName,
        '-c:v', 'libx264',
        '-tune', 'stillimage',
        '-preset', 'ultrafast',
        '-c:a', 'aac',
        '-b:a', '128k',
        '-pix_fmt', 'yuv420p',
        '-vf', 'scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:-1:-1:color=black',
        '-movflags', '+faststart',
        '-shortest',
        '-y',
        outName,
      ], `encode scene ${i + 1}`);

      fileList.push(outName);

      // Free per-scene source files from WASM memory immediately
      try { await this.ffmpeg.deleteFile(imgName); } catch { /* ignore */ }
      try { await this.ffmpeg.deleteFile(audName); } catch { /* ignore */ }
    }

    this.onProgress(`🔗 Stitching ${totalScenes} scenes together...`, 92);

    // Build concat list — must use real newlines, not \\n
    const listContent = fileList.map(name => `file '${name}'`).join('\n');
    await this.ffmpeg.writeFile('list.txt', new TextEncoder().encode(listContent));

    await this.ffmpegExec([
      '-f', 'concat',
      '-safe', '0',
      '-i', 'list.txt',
      '-c', 'copy',
      '-y',
      'final_output.mp4',
    ], 'concat all scenes');

    this.onProgress('📦 Reading final video...', 97);

    let rawData;
    try {
      rawData = await this.ffmpeg.readFile('final_output.mp4');
    } catch (e) {
      throw new Error(`Failed to read final video from WASM FS: ${toError(e).message}`);
    }

    const videoBytes = this.toUint8Array(rawData);

    // Cleanup WASM filesystem
    for (const name of fileList) {
      try { await this.ffmpeg.deleteFile(name); } catch { /* ignore */ }
    }
    try { await this.ffmpeg.deleteFile('list.txt'); } catch { /* ignore */ }
    try { await this.ffmpeg.deleteFile('final_output.mp4'); } catch { /* ignore */ }

    this.onProgress('✅ Video Generation Complete!', 100);

    return new Blob([videoBytes], { type: 'video/mp4' });
  }
}
