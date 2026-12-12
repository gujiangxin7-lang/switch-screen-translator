/**
 * Pure-browser multi-engine Simplified Chinese translator (works in mainland China without VPN!).
 * Priority chain in 'auto' mode:
 *   1. Chrome / Edge Built-in On-Device Translator API (100% offline, 0ms, zero VPN!)
 *   2. MyMemory Free Direct HTTPS API (CORS *, direct China access, no API key)
 *   3. Google Translate gtx endpoint (CORS *, fast fallback if accessible)
 *   4. Optional Domestic China / OpenAI-compatible LLM (DeepSeek / 智谱 GLM / 通义千问 / Ollama)
 */

const CACHE_STORAGE_KEY = "switch_translator_cache_v1";
const GLOSSARY_STORAGE_KEY = "switch_translator_glossary_v1";

export const DEFAULT_GLOSSARY = {
  "たぬき開発": "狸克开发",
  "まめきち": "豆狸",
  "つぶきち": "粒狸",
  "たぬきち": "狸克",
  "しずえ": "西施惠",
  "無人島移住パッケージ": "无人岛移居套餐",
  "Deserted Island Getaway Package": "无人岛移居套餐",
};

const RE_HIRAGANA = /[\u3040-\u309F]/;
const RE_KATAKANA = /[\u30A0-\u30FF\uFF65-\uFF9F]/;
const RE_CJK = /[\u4E00-\u9FFF]/;
const RE_HANGUL = /[\uAC00-\uD7AF\u1100-\u11FF]/;
const RE_CYRILLIC = /[\u0400-\u04FF]/;
const RE_LATIN = /[A-Za-zÀ-ÖØ-öø-ÿ]/;

export function detectScriptLang(text, requestedLang) {
  if (RE_HIRAGANA.test(text) || RE_KATAKANA.test(text)) return "ja";
  if (RE_HANGUL.test(text)) return "ko";
  if (RE_CYRILLIC.test(text)) return "ru";
  const hasCjk = RE_CJK.test(text);
  const hasLatin = RE_LATIN.test(text);

  if (requestedLang === "ja" || requestedLang === "auto_ja_en") {
    if (hasCjk) return "ja";
    if (hasLatin) return "en";
    return "ja";
  }
  if (["en", "es", "ru", "ko", "pt", "fr"].includes(requestedLang)) {
    if ((requestedLang === "ko" || requestedLang === "ru") && hasLatin) return "en";
    return requestedLang;
  }
  return "en";
}

export class BrowserTranslator {
  constructor() {
    this.cache = this._loadCache();
    this.glossary = this._loadGlossary();
    this.chromeTranslators = new Map();
    this.lastEngineUsed = "";
    this.lastError = "";
    this.chromeBuiltinAvailable = typeof self !== "undefined" && "Translator" in self;
  }

  _loadCache() {
    try {
      const raw = localStorage.getItem(CACHE_STORAGE_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  _saveCache() {
    try {
      const keys = Object.keys(this.cache);
      if (keys.length > 2500) {
        for (const k of keys.slice(0, 500)) delete this.cache[k];
      }
      localStorage.setItem(CACHE_STORAGE_KEY, JSON.stringify(this.cache));
    } catch {}
  }

  clearCache() {
    this.cache = {};
    try { localStorage.removeItem(CACHE_STORAGE_KEY); } catch {}
  }

  _loadGlossary() {
    try {
      const raw = localStorage.getItem(GLOSSARY_STORAGE_KEY);
      if (raw) return JSON.parse(raw);
    } catch {}
    return { ...DEFAULT_GLOSSARY };
  }

  saveGlossary(obj) {
    this.glossary = { ...obj };
    try { localStorage.setItem(GLOSSARY_STORAGE_KEY, JSON.stringify(this.glossary)); } catch {}
  }

  async _translateChromeBuiltin(text, srcLang) {
    if (!("Translator" in self)) throw new Error("Browser Translator API unavailable");
    const lang = srcLang === "auto" ? "ja" : srcLang;
    const key = `${lang}->zh`;
    let tr = this.chromeTranslators.get(key);
    if (!tr) {
      if (typeof self.Translator.availability === "function") {
        const status = await self.Translator.availability({ sourceLanguage: lang, targetLanguage: "zh" });
        if (status === "unavailable") throw new Error("Language pair unavailable in browser");
      }
      tr = await self.Translator.create({ sourceLanguage: lang, targetLanguage: "zh" });
      this.chromeTranslators.set(key, tr);
    }
    const out = await tr.translate(text);
    return String(out || "").trim();
  }

  async _translateMyMemory(text, srcLang) {
    const sl = srcLang === "auto" ? "ja" : srcLang;
    const url = `https://api.mymemory.translated.net/get?q=${encodeURIComponent(text)}&langpair=${encodeURIComponent(sl)}|zh-CN&de=switch.glass.translator@outlook.com`;
    const resp = await fetch(url, { signal: AbortSignal.timeout(7000) });
    if (!resp.ok) throw new Error(`MyMemory HTTP ${resp.status}`);
    const data = await resp.json();
    if (data?.responseStatus === 429 || data?.quotaFinished) {
      throw new Error("MyMemory rate limited");
    }
    const out = data?.responseData?.translatedText;
    if (!out || /MYMEMORY WARNING/i.test(out)) throw new Error("MyMemory quota warning");
    return String(out).trim();
  }

  async _translateGoogle(text, srcLang) {
    const sl = srcLang || "auto";
    const url = `https://translate.googleapis.com/translate_a/single?client=gtx&sl=${encodeURIComponent(sl)}&tl=zh-CN&dt=t&q=${encodeURIComponent(text)}`;
    const resp = await fetch(url, { signal: AbortSignal.timeout(6000) });
    if (!resp.ok) throw new Error(`Google HTTP ${resp.status}`);
    const data = await resp.json();
    if (Array.isArray(data) && Array.isArray(data[0])) {
      return data[0].map((seg) => (Array.isArray(seg) ? seg[0] || "" : "")).join("").trim();
    }
    throw new Error("Unexpected Google response");
  }

  async _translateOpenAIBatch(texts, llmConfig) {
    const baseUrl = (llmConfig.baseUrl || "https://api.deepseek.com/v1").replace(/\/+$/, "");
    const headers = { "Content-Type": "application/json" };
    if (llmConfig.apiKey?.trim()) {
      headers.Authorization = `Bearer ${llmConfig.apiKey.trim()}`;
    }
    const matchedTerms = Object.entries(this.glossary)
      .filter(([k]) => texts.some((t) => t.includes(k)))
      .slice(0, 20)
      .map(([k, v]) => `${k} => ${v}`)
      .join("\n");

    const sysPrompt =
      "你是专业任天堂 Switch 游戏汉化翻译器。将输入的 JSON 字符串数组逐条翻译为自然、简洁、地道的简体中文。" +
      "严格仅返回与输入等长的 JSON 字符串数组，不要包含任何多余文字或 Markdown 代码块。" +
      (matchedTerms ? `\n术语表：\n${matchedTerms}` : "");

    const resp = await fetch(`${baseUrl}/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        model: llmConfig.model || "deepseek-chat",
        temperature: 0.2,
        messages: [
          { role: "system", content: sysPrompt },
          { role: "user", content: JSON.stringify(texts) },
        ],
      }),
      signal: AbortSignal.timeout(18000),
    });
    if (!resp.ok) throw new Error(`LLM HTTP ${resp.status}`);
    const data = await resp.json();
    let content = (data?.choices?.[0]?.message?.content || "").trim();
    content = content.replace(/^```(?:json)?\s*|\s*```$/g, "").trim();
    const arr = JSON.parse(content);
    if (!Array.isArray(arr) || arr.length !== texts.length) {
      throw new Error("LLM array length mismatch");
    }
    return arr.map((x) => String(x).trim());
  }

  _engineOrder(enginePref, llmConfig) {
    const hasLlm = Boolean(llmConfig?.apiKey?.trim() || /localhost|127\.0\.0\.1/.test(llmConfig?.baseUrl || ""));
    if (enginePref === "openai" && hasLlm) return ["openai", "chrome", "mymemory", "google"];
    if (enginePref === "chrome") return ["chrome", "mymemory", "google"];
    if (enginePref === "mymemory") return ["mymemory", "chrome", "google"];
    if (enginePref === "google") return ["google", "chrome", "mymemory"];
    // Auto: prefer zero-latency Chrome/Edge on-device offline translator, then MyMemory (China direct), then Google
    return ["chrome", "mymemory", "google"];
  }

  async _translateOneWithEngine(engine, text, srcLang) {
    if (engine === "chrome") return await this._translateChromeBuiltin(text, srcLang);
    if (engine === "mymemory") return await this._translateMyMemory(text, srcLang);
    if (engine === "google") return await this._translateGoogle(text, srcLang);
    throw new Error(`Unknown engine: ${engine}`);
  }

  async translateBatch(texts, requestedLang, options = {}) {
    const { enginePref = "auto", llmConfig = {} } = options;
    if (!texts.length) return [];

    const results = new Array(texts.length).fill(null);
    const pendingByLang = new Map();
    const cacheTag = enginePref === "openai" ? "llm" : "std";

    for (let i = 0; i < texts.length; i++) {
      const cleaned = texts[i].trim();
      if (!cleaned) {
        results[i] = "";
        continue;
      }
      if (this.glossary[cleaned]) {
        results[i] = this.glossary[cleaned];
        continue;
      }
      const effLang = detectScriptLang(cleaned, requestedLang);
      const cacheKey = `${cacheTag}|${effLang}|${cleaned}`;
      if (this.cache[cacheKey]) {
        results[i] = this.cache[cacheKey];
        continue;
      }
      if (!pendingByLang.has(effLang)) pendingByLang.set(effLang, []);
      pendingByLang.get(effLang).push({ idx: i, text: cleaned, cacheKey });
    }

    if (pendingByLang.size === 0) {
      this.lastEngineUsed = "本地缓存";
      return results.map((r) => r || "");
    }

    const engines = this._engineOrder(enginePref, llmConfig);
    let dirty = false;
    this.lastError = "";

    for (const [effLang, entries] of pendingByLang.entries()) {
      const subTexts = entries.map((e) => e.text);
      let translated = null;

      for (const eng of engines) {
        try {
          if (eng === "openai") {
            translated = await this._translateOpenAIBatch(subTexts, llmConfig);
          } else if (eng === "google" && subTexts.length > 1 && subTexts.join("\n").length <= 1500) {
            const joinedOut = await this._translateGoogle(subTexts.join("\n"), effLang);
            const lines = joinedOut.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
            if (lines.length === subTexts.length) {
              translated = lines;
            } else {
              translated = await Promise.all(subTexts.map((t) => this._translateOneWithEngine(eng, t, effLang)));
            }
          } else {
            translated = await Promise.all(subTexts.map((t) => this._translateOneWithEngine(eng, t, effLang)));
          }
          const labels = {
            chrome: "浏览器离线翻译",
            mymemory: "MyMemory直连",
            google: "Google翻译",
            openai: "AI大模型",
          };
          this.lastEngineUsed = labels[eng] || eng;
          break;
        } catch (err) {
          this.lastError = `${eng}: ${err.message}`;
        }
      }

      if (!translated) {
        translated = subTexts;
      }

      for (let k = 0; k < entries.length; k++) {
        const zh = translated[k] || entries[k].text;
        results[entries[k].idx] = zh;
        if (zh && zh !== entries[k].text) {
          this.cache[entries[k].cacheKey] = zh;
          dirty = true;
        }
      }
    }

    if (dirty) this._saveCache();
    return results.map((r) => r || "");
  }
}
