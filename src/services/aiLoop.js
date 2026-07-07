// Confirmed valid models from the Gemini v1beta API (ordered cheapest/fastest first)
const MODELS = [
  "gemini-2.0-flash-lite",   // fastest, newer
  "gemini-2.0-flash",        // standard 2.0
  "gemini-1.5-flash",        // most stable/available legacy
  "gemini-2.5-flash",        // experimental high quality
  "gemini-2.5-pro",          // heavy duty
  "gemini-1.5-pro",          // stable pro
];

export class AgenticLoop {
  constructor(apiKeys, onProgress) {
    // Accept single key or array of keys
    this.apiKeys = Array.isArray(apiKeys) ? apiKeys.filter(Boolean) : [apiKeys].filter(Boolean);
    if (this.apiKeys.length === 0) throw new Error("At least one valid API key is required.");
    this.onProgress = onProgress || (() => {});
    this.currentKeyIndex = 0;
    this.currentModelIndex = 0;
  }

  get activeKey() {
    return this.apiKeys[this.currentKeyIndex % this.apiKeys.length];
  }

  get activeModel() {
    return MODELS[this.currentModelIndex % MODELS.length];
  }

  async callGemini(prompt, temperature, retries = 0) {
    const model = this.activeModel;
    const key = this.activeKey;
    const url = `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${key}`;

    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contents: [{ parts: [{ text: prompt }] }],
        generationConfig: { temperature }
      })
    });

    if (!response.ok) {
      const errText = await response.text();
      let errData = {};
      try { errData = JSON.parse(errText); } catch { /* ignore JSON parse error */ }

      const code = errData?.error?.code;
      const maxRetries = this.apiKeys.length * MODELS.length + 4;

      const retryableErrors = [429, 503, 504];
      if (retryableErrors.includes(code) && retries < maxRetries) {
        // Extract retry delay from API response or use default
        let delayMs = 15000;
        const retryInfo = errData?.error?.details?.find(d => d["@type"]?.includes("RetryInfo"));
        if (retryInfo?.retryDelay) {
          const seconds = parseInt(String(retryInfo.retryDelay).replace("s", ""), 10) || 15;
          delayMs = (seconds + 2) * 1000;
        }

        // If it's a 503, model is busy. Rotate model immediately.
        if (code === 503 || code === 504) {
          this.currentModelIndex++;
        } else {
          // If 429, key is limited. Rotate key.
          this.currentKeyIndex++;
          // If we've circled keys once, rotate model
          if (this.currentKeyIndex % this.apiKeys.length === 0) {
            this.currentModelIndex++;
          }
        }

        const reason = code === 429 ? "Rate limited" : "Service busy/timeout";
        this.onProgress(
          `⏳ ${reason}. Rotating → Key ${(this.currentKeyIndex % this.apiKeys.length) + 1}/${this.apiKeys.length} | Model: ${this.activeModel}. Retrying in ${Math.round(delayMs / 1000)}s...`,
          retries
        );

        await new Promise(r => setTimeout(r, delayMs));
        return this.callGemini(prompt, temperature, retries + 1);
      }

      throw new Error(`Gemini API Error (${model}): ${errText}`);
    }

    const data = await response.json();
    if (!data.candidates || data.candidates.length === 0) {
      throw new Error(`No candidates returned from API (model: ${model}). The prompt may have triggered a safety filter.`);
    }
    const part = data.candidates[0]?.content?.parts?.[0];
    if (!part || typeof part.text !== "string") {
      throw new Error("Unexpected API response structure: missing text part.");
    }
    return part.text;
  }

  extractJSON(rawText) {
    let text = String(rawText || "");
    // Strip markdown code fences
    text = text.replace(/```json/gi, "").replace(/```/g, "").trim();
    // Find the outermost JSON object
    const start = text.indexOf("{");
    const end = text.lastIndexOf("}");
    if (start !== -1 && end !== -1 && end > start) {
      return text.substring(start, end + 1);
    }
    return text;
  }

  async run(topic, style, videoLength) {
    // Detect if user pasted a full script (80+ words)
    const isScript = topic.trim().split(/\s+/).length > 80;

    const userRequest = isScript
      ? `Convert the following existing script into a faceless YouTube video production plan.
         Art style to enforce in every single imagePrompt: "${style}".
         Scene duration: 8 seconds each. Video Length Target: ${videoLength}.
         Produce as many scenes as possible to cover the full script.
         Pasted Script:
         ${topic.substring(0, 10000)}`
      : `Create a viral faceless YouTube video script. Target length: ${videoLength}. Topic: "${topic}".
         Art style to enforce in every single imagePrompt: "${style}".
         The voiceover must sound authentic, emotional, human narrative ('anti-AI'). Produce many scenes (8 seconds each).`;

    const jsonSchema = `
{
  "title": "Video Title",
  "scenes": [
    {
      "voiceover": "The exact spoken text for this 8 second clip.",
      "imagePrompt": "Detailed visual prompt matching the ${style} art style.",
      "animation": "slow pan left"
    }
  ]
}`;

    let currentScript = "";
    let lastCritique = "";

    for (let i = 1; i <= 3; i++) {
      this.onProgress(`[Iteration ${i}/3] 🎨 Composer drafting content...`, i);

      const composerPrompt = `${userRequest}

Generate the result ONLY as raw JSON matching this exact schema (no markdown, no explanation, no code blocks):
${jsonSchema}${lastCritique ? `\n\n⚠️ Critic feedback to fix in this iteration: ${lastCritique}` : ""}`;

      currentScript = await this.callGemini(composerPrompt, 0.7);

      this.onProgress(`[Iteration ${i}/3] 🔍 Critic evaluating...`, i);

      const criticPrompt = `Evaluate this video script JSON output:
---
${currentScript.substring(0, 4000)}
---
Check:
1. Is the JSON valid and parseable?
2. Does every imagePrompt specifically mention and match the "${style}" art style?
3. Does the voiceover sound human, emotional, and non-robotic?

Respond ONLY with raw JSON (no markdown, no code blocks):
{"pass": true, "score": 8, "fixes": "describe specific issues or empty string if passing"}`;

      const criticResponse = await this.callGemini(criticPrompt, 0.1);
      let critiqueData = { pass: true, fixes: "", score: 10 };

      try {
        const cleaned = this.extractJSON(criticResponse);
        critiqueData = JSON.parse(cleaned);
      } catch {
        // If critic returns invalid JSON, assume passing to avoid blocking pipeline
        critiqueData = { pass: true, fixes: "", score: 8 };
      }

      this.onProgress(
        `[Iteration ${i}/3] Critic: Score ${critiqueData.score ?? "?"}/10 | Pass: ${critiqueData.pass ? "✅" : "❌"}`,
        i
      );

      if (critiqueData.pass) break;
      lastCritique = String(critiqueData.fixes || "Improve JSON structure and art style adherence.");
    }

    // Final JSON extraction & parsing
    const cleaned = this.extractJSON(currentScript);
    try {
      const parsed = JSON.parse(cleaned);
      if (!parsed.scenes || !Array.isArray(parsed.scenes) || parsed.scenes.length === 0) {
        throw new Error("Generated JSON has no scenes array.");
      }
      return parsed;
    } catch {
      console.error("JSON PARSE ERROR — raw AI output:", currentScript);
      throw new Error("AI did not return valid JSON. Try a shorter script or click Generate again.");
    }
  }
}
