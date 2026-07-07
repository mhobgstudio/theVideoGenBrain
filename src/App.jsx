import React, { useState } from 'react';
import { AgenticLoop } from './services/aiLoop';
import { VideoGenerator } from './services/videoGenerator';
import { Play, Sparkles, Download, Loader2, Save, FileVideo, FileText, CheckCircle2, Plus, Trash2, Key } from 'lucide-react';

function App() {
  const storedKeys = JSON.parse(localStorage.getItem('gemini_api_keys') || '[""]');
  const [apiKeys, setApiKeys] = useState(storedKeys.length > 0 ? storedKeys : ['']);
  const [topic, setTopic] = useState('');
  const [style, setStyle] = useState('sketch');
  const [length, setLength] = useState('longest possible');
  
  const [status, setStatus] = useState('');
  const [progress, setProgress] = useState(0);
  const [isGenerating, setIsGenerating] = useState(false);
  const [isCompiling, setIsCompiling] = useState(false);
  const [generatedScenes, setGeneratedScenes] = useState(null);
  const [videoUrl, setVideoUrl] = useState(null);

  const handleSaveKeys = () => {
    const validKeys = apiKeys.filter(k => k.trim().length > 0);
    localStorage.setItem('gemini_api_keys', JSON.stringify(validKeys));
    setStatus(`✅ ${validKeys.length} API Key(s) saved locally!`);
    setTimeout(() => setStatus(''), 3000);
  };

  const handleAddKey = () => setApiKeys(prev => [...prev, '']);
  const handleRemoveKey = (i) => setApiKeys(prev => prev.filter((_, idx) => idx !== i));
  const handleKeyChange = (i, val) => setApiKeys(prev => prev.map((k, idx) => idx === i ? val : k));

  const handleGenerateScript = async () => {
    const validKeys = apiKeys.filter(k => k.trim().length > 0);
    if (validKeys.length === 0 || !topic) {
      setStatus("⚠️ Please enter at least one API Key and a topic/script.");
      return;
    }
    
    setIsGenerating(true);
    setGeneratedScenes(null);
    setVideoUrl(null);
    
    try {
      const loop = new AgenticLoop(validKeys, (message) => {
        setStatus(message);
      });

      const scriptJSON = await loop.run(topic, style, length);
      if (!scriptJSON.scenes || scriptJSON.scenes.length === 0) {
        throw new Error("No scenes were generated. Try a different topic.");
      }
      setGeneratedScenes(scriptJSON.scenes);
      setStatus(`✅ Script generated! ${scriptJSON.scenes.length} scenes ready to compile.`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : (typeof e === 'string' ? e : JSON.stringify(e));
      setStatus(`❌ Error: ${msg || 'Unknown error — check browser console for details.'}`);
      console.error('[Script Generation Error]', e);
    } finally {
      setIsGenerating(false);
    }
  };

  const handleCompileVideo = async () => {
    if (!generatedScenes || generatedScenes.length === 0) return;
    
    setIsCompiling(true);
    setVideoUrl(null);
    setStatus("Initializing Video Engine...");
    
    try {
      const videoEngine = new VideoGenerator((msg, prog) => {
        setStatus(msg);
        setProgress(prog);
      });

      const videoBlob = await videoEngine.generateVideo(generatedScenes);
      const url = URL.createObjectURL(videoBlob);
      setVideoUrl(url);
      setStatus("✅ Video rendering complete!");
      setProgress(100);
    } catch (e) {
      const msg = e instanceof Error ? e.message : (typeof e === 'string' ? e : JSON.stringify(e));
      setStatus(`❌ Video Compilation Error: ${msg || 'Unknown error — check browser console for details.'}`);
      console.error('[Video Compilation Error]', e);
    } finally {
      setIsCompiling(false);
    }
  };

  const isScript = topic.split(/\s+/).length > 80;

  return (
    <div className="container">
      <div className="flex-center" style={{ marginBottom: '2rem', flexDirection: 'column' }}>
        <h1 className="text-gradient" style={{ fontSize: '3rem', marginBottom: '0.5rem', display: 'flex', alignItems: 'center', gap: '1rem' }}>
          <Sparkles size={40} style={{ filter: 'drop-shadow(0 0 12px #8b5cf6)' }} color="#8b5cf6" />
          VideoGen AI
        </h1>
        <p className="text-secondary">Unlimited Free Faceless YouTube Videos</p>
      </div>

      <div className="grid-2">
        {/* Left: Config */}
        <div className="glass-panel" style={{ padding: '2rem' }}>
          <h2 style={{ marginBottom: '1.5rem', display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <FileText size={24} /> Configuration
          </h2>

          {/* API Keys Section */}
          <div style={{ marginBottom: '1.5rem' }}>
            <div className="flex-between" style={{ marginBottom: '0.5rem' }}>
              <label className="text-secondary" style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                <Key size={14} /> Gemini API Keys (all keys rotate on rate limit)
              </label>
              <button onClick={handleAddKey} style={{ background: 'none', border: '1px solid var(--glass-border)', color: 'var(--accent-color)', borderRadius: '6px', padding: '2px 8px', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '4px', fontSize: '0.8rem' }}>
                <Plus size={14} /> Add Key
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
              {apiKeys.map((key, i) => (
                <div key={i} style={{ display: 'flex', gap: '0.5rem' }}>
                  <input
                    type="password"
                    className="glass-input"
                    value={key}
                    onChange={e => handleKeyChange(i, e.target.value)}
                    placeholder={`API Key ${i + 1} — AIzaSy...`}
                  />
                  {apiKeys.length > 1 && (
                    <button onClick={() => handleRemoveKey(i)} style={{ background: 'rgba(239,68,68,0.15)', border: '1px solid rgba(239,68,68,0.3)', color: '#ef4444', borderRadius: '6px', padding: '0 10px', cursor: 'pointer' }}>
                      <Trash2 size={16} />
                    </button>
                  )}
                </div>
              ))}
            </div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: '0.5rem' }}>
              <small className="text-secondary" style={{ fontSize: '0.8rem' }}>Keys stay locally in your browser. Add multiple to avoid rate limits.</small>
              <button className="glass-button" onClick={handleSaveKeys} style={{ padding: '0.4rem 0.8rem', fontSize: '0.8rem', gap: '4px' }}>
                <Save size={14} /> Save
              </button>
            </div>
          </div>

          {/* Topic / Script */}
          <div style={{ marginBottom: '1.5rem' }}>
            <label className="text-secondary" style={{ display: 'block', marginBottom: '0.5rem' }}>
              Video Topic or Full Script
              {isScript && <span style={{ marginLeft: '8px', color: 'var(--accent-color)', fontSize: '0.8rem' }}>✨ Pasted script detected</span>}
            </label>
            <textarea
              className="glass-input"
              value={topic}
              onChange={e => setTopic(e.target.value)}
              placeholder="Enter a topic — e.g. 'The Story of the Qareen in Islam' — or paste your full script here..."
              rows={6}
              style={{ resize: 'vertical' }}
            />
          </div>

          {/* Style + Length */}
          <div style={{ display: 'flex', gap: '1rem', marginBottom: '2rem' }}>
            <div style={{ flex: 1 }}>
              <label className="text-secondary" style={{ display: 'block', marginBottom: '0.5rem' }}>Art Style</label>
              <select className="glass-input" value={style} onChange={e => setStyle(e.target.value)}>
                <option value="sketch">Sketch</option>
                <option value="narrator whiteboard">Narrator Whiteboard</option>
                <option value="faceless">Faceless</option>
                <option value="hyperrealistic faceless">Hyperrealistic Faceless</option>
                <option value="jibli studio ghibli">Jibli / Studio Ghibli</option>
                <option value="3d cgi animated">3D CGI</option>
                <option value="2d anime">2D Anime</option>
                <option value="pictogram">Pictogram</option>
                <option value="stick figure">Stick Figure</option>
                <option value="disney cartoon">Disney Cartoon</option>
              </select>
            </div>
            <div style={{ flex: 1 }}>
              <label className="text-secondary" style={{ display: 'block', marginBottom: '0.5rem' }}>Video Length</label>
              <select className="glass-input" value={length} onChange={e => setLength(e.target.value)}>
                <option value="short (1-2 mins, ~15 scenes)">Short (1–2 mins)</option>
                <option value="medium (5-8 mins, ~45 scenes)">Medium (5–8 mins)</option>
                <option value="long (10-15 mins, ~90 scenes)">Long (10–15 mins)</option>
                <option value="longest possible (20+ mins, 150+ scenes)">Longest Possible (20+ mins)</option>
              </select>
            </div>
          </div>

          <button
            className="glass-button"
            style={{ width: '100%', padding: '1rem', fontSize: '1.1rem' }}
            onClick={handleGenerateScript}
            disabled={isGenerating || isCompiling}
          >
            {isGenerating ? <Loader2 size={24} style={{ animation: 'spin 2s linear infinite' }} /> : <Sparkles size={24} />}
            {isGenerating ? 'Composer & Critic Running...' : '1. Generate Script Network'}
          </button>
        </div>

        {/* Right: Console & Preview */}
        <div className="glass-panel" style={{ padding: '2rem', display: 'flex', flexDirection: 'column' }}>
          <h2 style={{ marginBottom: '1.5rem', display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <FileVideo size={24} /> Console & Preview
          </h2>

          <div className="glass-panel" style={{ background: 'rgba(0,0,0,0.5)', padding: '1rem', borderRadius: '8px', minHeight: '100px', marginBottom: '1.5rem', fontFamily: 'monospace', color: 'var(--success)', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
            {status || 'Awaiting task...'}
            {(isGenerating || isCompiling) && (
              <div style={{ width: '100%', height: '4px', background: 'var(--glass-border)', marginTop: '1rem', borderRadius: '4px', overflow: 'hidden' }}>
                <div style={{ width: isGenerating ? '100%' : `${progress}%`, height: '100%', background: 'var(--accent-gradient)', transition: 'width 0.3s ease', animation: isGenerating ? 'shimmer 1.5s infinite' : 'none' }}></div>
              </div>
            )}
          </div>

          {generatedScenes && !videoUrl && (
            <div style={{ flex: 1, overflowY: 'auto', marginBottom: '1.5rem', maxHeight: '350px' }}>
              <h3 className="text-secondary" style={{ marginBottom: '1rem' }}>Generated Scenes ({generatedScenes.length})</h3>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
                {generatedScenes.map((scene, idx) => (
                  <div key={idx} style={{ padding: '0.75rem 1rem', border: '1px solid var(--glass-border)', borderRadius: '8px', background: 'rgba(0,0,0,0.2)' }}>
                    <div style={{ display: 'flex', alignItems: 'flex-start', gap: '0.75rem' }}>
                      <div style={{ background: 'var(--accent-gradient)', width: '26px', height: '26px', borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, fontSize: '0.8rem', fontWeight: 'bold' }}>
                        {idx + 1}
                      </div>
                      <div>
                        <p style={{ marginBottom: '0.4rem', fontSize: '0.9rem' }}><strong>Voice:</strong> {scene.voiceover}</p>
                        <p className="text-secondary" style={{ fontSize: '0.8rem' }}><strong>Prompt:</strong> {scene.imagePrompt}</p>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {generatedScenes && (
            <button
              onClick={handleCompileVideo}
              disabled={isGenerating || isCompiling}
              className="glass-button"
              style={{ width: '100%', padding: '1rem', fontSize: '1.1rem' }}
            >
              {isCompiling ? <Loader2 size={24} style={{ animation: 'spin 2s linear infinite' }} /> : <Play size={24} />}
              {isCompiling ? 'Rendering Full MP4...' : '2. Compile Full Video'}
            </button>
          )}

          {videoUrl && (
            <div style={{ marginTop: '2rem', textAlign: 'center' }}>
              <h3 className="text-secondary" style={{ marginBottom: '1rem', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.5rem' }}>
                <CheckCircle2 color="var(--success)" /> Render Complete
              </h3>
              <video src={videoUrl} controls style={{ width: '100%', borderRadius: '8px', border: '1px solid var(--glass-border)', boxShadow: 'var(--glass-glow)', marginBottom: '1rem' }} />
              <a href={videoUrl} download="generated_faceless_video.mp4" style={{ textDecoration: 'none' }}>
                <button className="glass-button" style={{ width: '100%' }}>
                  <Download size={20} /> Download Final MP4
                </button>
              </a>
            </div>
          )}
        </div>
      </div>

      <style dangerouslySetInnerHTML={{ __html: `
        @keyframes spin { 100% { transform: rotate(360deg); } }
        @keyframes shimmer { 0% { opacity: 0.6; } 50% { opacity: 1; } 100% { opacity: 0.6; } }
      ` }} />
    </div>
  );
}

export default App;
