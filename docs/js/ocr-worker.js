/**
 * Pure-Browser PP-OCRv5 / PP-OCRv4 Multi-Language Web Worker (ONNX Runtime Web WASM).
 * Supports JA/EN, EN, ES, RU, KO, PT, FR completely client-side with zero backend!
 */

/* global ort, importScripts, OffscreenCanvas */
importScripts("../vendor/ort/ort.wasm.min.js");

const ORT_BASE = new URL("../vendor/ort/", self.location.href).href;
const MODEL_BASE = new URL("../models/", self.location.href).href;

ort.env.wasm.wasmPaths = ORT_BASE;
ort.env.wasm.numThreads = 1;
ort.env.wasm.proxy = false;

const MODEL_CACHE_NAME = "switch-glass-ocr-v1";

const OCR_GROUPS = {
  auto_ja_en: { group: "ja_en", model: "japan_PP-OCRv4_rec_mobile.onnx", dict: "dict_japan.txt", label: "日/英识别模型" },
  ja:         { group: "ja_en", model: "japan_PP-OCRv4_rec_mobile.onnx", dict: "dict_japan.txt", label: "日语识别模型" },
  en:         { group: "latin", model: "latin_PP-OCRv5_rec_mobile.onnx", dict: "dict_latin.txt", label: "拉丁/英语识别模型" },
  es:         { group: "latin", model: "latin_PP-OCRv5_rec_mobile.onnx", dict: "dict_latin.txt", label: "拉丁/西语识别模型" },
  pt:         { group: "latin", model: "latin_PP-OCRv5_rec_mobile.onnx", dict: "dict_latin.txt", label: "拉丁/葡语识别模型" },
  fr:         { group: "latin", model: "latin_PP-OCRv5_rec_mobile.onnx", dict: "dict_latin.txt", label: "拉丁/法语识别模型" },
  latin_multi:{ group: "latin", model: "latin_PP-OCRv5_rec_mobile.onnx", dict: "dict_latin.txt", label: "欧美多语识别模型" },
  ru:         { group: "cyrillic", model: "eslav_PP-OCRv5_rec_mobile.onnx", dict: "dict_eslav.txt", label: "俄语识别模型" },
  ko:         { group: "korean", model: "korean_PP-OCRv5_rec_mobile.onnx", dict: "dict_korean.txt", label: "韩语识别模型" },
};

let detSession = null;
const recSessions = new Map(); // group -> { session, dict }

const RE_HIRAGANA = /[\u3040-\u309F]/;
const RE_KATAKANA = /[\u30A0-\u30FF\uFF65-\uFF9F]/;
const RE_CJK = /[\u4E00-\u9FFF]/;
const RE_HANGUL = /[\uAC00-\uD7AF\u1100-\u11FF]/;
const RE_CYRILLIC = /[\u0400-\u04FF]/;
const RE_LATIN = /[A-Za-zÀ-ÖØ-öø-ÿ]/;
const RE_LETTERS = /[A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF\u3040-\u30FF\uFF65-\uFF9F\u4E00-\u9FFF\uAC00-\uD7AF]/;
const IGNORE_TOKENS = new Set([
  "hp", "mp", "sp", "xp", "exp", "lv", "lvl", "fps", "ms", "hz", "kb", "mb", "gb",
  "zl", "zr", "l", "r", "x", "y", "a", "b", "ok", "1p", "2p", "3p", "4p",
]);

function detectScriptLang(text, profileCode) {
  if (RE_HIRAGANA.test(text) || RE_KATAKANA.test(text)) return "ja";
  if (RE_HANGUL.test(text)) return "ko";
  if (RE_CYRILLIC.test(text)) return "ru";
  const hasCjk = RE_CJK.test(text);
  const hasLatin = RE_LATIN.test(text);
  if (profileCode === "ja" || profileCode === "auto_ja_en") {
    if (hasCjk) return "ja";
    if (hasLatin) return "en";
    return "ja";
  }
  if (["en", "es", "ru", "ko", "pt", "fr"].includes(profileCode)) {
    if ((profileCode === "ko" || profileCode === "ru") && hasLatin) return "en";
    return profileCode;
  }
  return "en";
}

function shouldSkipText(text, profileCode) {
  const cleaned = text.trim();
  if (!cleaned || !RE_LETTERS.test(cleaned)) return true;
  if (IGNORE_TOKENS.has(cleaned.toLowerCase())) return true;
  if (cleaned.length === 1 && cleaned.charCodeAt(0) < 128) return true;
  if (cleaned.length === 1 && (RE_HIRAGANA.test(cleaned) || RE_KATAKANA.test(cleaned))) return true;
  if (profileCode !== "ja" && profileCode !== "auto_ja_en") {
    const cjkMatches = cleaned.match(/[\u4E00-\u9FFF]/g) || [];
    if (cjkMatches.length > 0 && !RE_HIRAGANA.test(cleaned) && !RE_KATAKANA.test(cleaned) && !RE_HANGUL.test(cleaned)) {
      const letters = cleaned.match(/[A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]/g) || [];
      if (letters.length > 0 && cjkMatches.length / letters.length >= 0.5) return true;
    }
  }
  return false;
}

async function fetchCachedBuffer(url, label) {
  let cache = null;
  try {
    if (typeof caches !== "undefined") {
      cache = await caches.open(MODEL_CACHE_NAME);
      const hit = await cache.match(url);
      if (hit) return await hit.arrayBuffer();
    }
  } catch {}

  self.postMessage({ type: "progress", text: `首次加载 ${label}（加载后自动离线缓存）…` });
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`Failed to fetch ${url} (${resp.status})`);
  const clone = resp.clone();
  const buf = await resp.arrayBuffer();
  if (cache) {
    try { await cache.put(url, clone); } catch {}
  }
  return buf;
}

async function ensureModels(profileCode) {
  if (!detSession) {
    const detBuf = await fetchCachedBuffer(MODEL_BASE + "ch_PP-OCRv5_det_mobile.onnx", "文本检测模型 (4.8MB)");
    self.postMessage({ type: "progress", text: "正在初始化 WASM 文本检测引擎…" });
    detSession = await ort.InferenceSession.create(new Uint8Array(detBuf), {
      executionProviders: ["wasm"],
      graphOptimizationLevel: "all",
    });
  }

  const spec = OCR_GROUPS[profileCode] || OCR_GROUPS.auto_ja_en;
  if (!recSessions.has(spec.group)) {
    const [recBuf, dictBuf] = await Promise.all([
      fetchCachedBuffer(MODEL_BASE + spec.model, spec.label),
      fetchCachedBuffer(MODEL_BASE + spec.dict, "字符词典"),
    ]);
    self.postMessage({ type: "progress", text: `正在初始化 ${spec.label}…` });
    const session = await ort.InferenceSession.create(new Uint8Array(recBuf), {
      executionProviders: ["wasm"],
      graphOptimizationLevel: "all",
    });
    const dictText = new TextDecoder("utf-8").decode(dictBuf);
    const lines = dictText.split(/\r?\n/);
    // Remove trailing empty newline if file ends with \n
    if (lines.length > 0 && lines[lines.length - 1] === "") lines.pop();
    // Exact RapidOCR CTCLabelDecode layout: ['blank', ...dictLines, ' ']
    const dict = ["blank", ...lines, " "];
    recSessions.set(spec.group, { session, dict });
  }
  return recSessions.get(spec.group);
}

/** Fast BGR normalized tensor from ImageData (mean=0.5, std=0.5) */
function imageDataToBgrTensor(imgData, w, h) {
  const data = imgData.data;
  const plane = w * h;
  const out = new Float32Array(3 * plane);
  const inv127 = 1 / 127.5;
  for (let i = 0; i < plane; i++) {
    const p = i << 2;
    out[i]             = data[p + 2] * inv127 - 1.0; // B
    out[plane + i]     = data[p + 1] * inv127 - 1.0; // G
    out[2 * plane + i] = data[p]     * inv127 - 1.0; // R
  }
  return new ort.Tensor("float32", out, [1, 3, h, w]);
}

/** Pure TypedArray DBNet postprocess: threshold -> 3x3 dilate -> BFS components -> Vatti unclip */
function extractDetBoxes(prob, detW, detH, origW, origH, thresh = 0.30, boxThresh = 0.52, unclipRatio = 1.55) {
  const n = detW * detH;
  const bin = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    if (prob[i] > thresh) bin[i] = 1;
  }

  // 2x2/3x3 dilation matching RapidOCR use_dilation=True
  const dil = new Uint8Array(n);
  for (let y = 0; y < detH; y++) {
    const y0 = y > 0 ? y - 1 : 0;
    const y1 = y + 1 < detH ? y + 1 : detH - 1;
    for (let x = 0; x < detW; x++) {
      if (bin[y * detW + x]) {
        const x0 = x > 0 ? x - 1 : 0;
        const x1 = x + 1 < detW ? x + 1 : detW - 1;
        for (let yy = y0; yy <= y1; yy++) {
          const row = yy * detW;
          for (let xx = x0; xx <= x1; xx++) dil[row + xx] = 1;
        }
      }
    }
  }

  const visited = new Uint8Array(n);
  const queue = new Int32Array(n);
  const boxes = [];
  const scaleX = origW / detW;
  const scaleY = origH / detH;

  for (let i = 0; i < n; i++) {
    if (!dil[i] || visited[i]) continue;
    let head = 0;
    let tail = 0;
    queue[tail++] = i;
    visited[i] = 1;

    let minX = detW, minY = detH, maxX = 0, maxY = 0;
    let count = 0;
    let scoreSum = 0;

    while (head < tail) {
      const cur = queue[head++];
      const cy = (cur / detW) | 0;
      const cx = cur - cy * detW;
      if (cx < minX) minX = cx;
      if (cx > maxX) maxX = cx;
      if (cy < minY) minY = cy;
      if (cy > maxY) maxY = cy;
      count++;
      scoreSum += prob[cur];

      // 4-connected neighbors
      if (cx > 0 && dil[cur - 1] && !visited[cur - 1]) { visited[cur - 1] = 1; queue[tail++] = cur - 1; }
      if (cx + 1 < detW && dil[cur + 1] && !visited[cur + 1]) { visited[cur + 1] = 1; queue[tail++] = cur + 1; }
      if (cy > 0 && dil[cur - detW] && !visited[cur - detW]) { visited[cur - detW] = 1; queue[tail++] = cur - detW; }
      if (cy + 1 < detH && dil[cur + detW] && !visited[cur + detW]) { visited[cur + detW] = 1; queue[tail++] = cur + detW; }
    }

    const bw = maxX - minX + 1;
    const bh = maxY - minY + 1;
    if (bw < 4 || bh < 4 || count < 10) continue;

    // Fast box mean score over bounding rect (matches RapidOCR score_mode='fast')
    let rectSum = 0;
    for (let yy = minY; yy <= maxY; yy++) {
      const row = yy * detW;
      for (let xx = minX; xx <= maxX; xx++) rectSum += prob[row + xx];
    }
    const meanScore = rectSum / (bw * bh);
    if (meanScore < boxThresh && (scoreSum / count) < boxThresh + 0.08) continue;

    // DBNet unclip expansion
    const pad = (bw * bh * unclipRatio) / (2 * (bw + bh));
    const x1 = Math.max(0, (minX - pad) * scaleX);
    const y1 = Math.max(0, (minY - pad) * scaleY);
    const x2 = Math.min(origW, (maxX + 1 + pad) * scaleX);
    const y2 = Math.min(origH, (maxY + 1 + pad) * scaleY);
    const rw = x2 - x1;
    const rh = y2 - y1;
    if (rw >= 6 && rh >= 8) {
      boxes.push({ x: x1, y: y1, w: rw, h: rh });
    }
  }

  return boxes;
}

function sampleBorderBg(fullPixels, imgW, imgH, rect) {
  const x1 = Math.max(0, Math.floor(rect.x) - 4);
  const y1 = Math.max(0, Math.floor(rect.y) - 4);
  const x2 = Math.min(imgW - 1, Math.ceil(rect.x + rect.w) + 4);
  const y2 = Math.min(imgH - 1, Math.ceil(rect.y + rect.h) + 4);
  let rSum = 0, gSum = 0, bSum = 0, cnt = 0;
  const stepX = Math.max(1, Math.floor((x2 - x1) / 24));
  const stepY = Math.max(1, Math.floor((y2 - y1) / 10));

  for (let x = x1; x <= x2; x += stepX) {
    for (const y of [y1, y2]) {
      const p = (y * imgW + x) << 2;
      rSum += fullPixels[p]; gSum += fullPixels[p + 1]; bSum += fullPixels[p + 2]; cnt++;
    }
  }
  for (let y = y1; y <= y2; y += stepY) {
    for (const x of [x1, x2]) {
      const p = (y * imgW + x) << 2;
      rSum += fullPixels[p]; gSum += fullPixels[p + 1]; bSum += fullPixels[p + 2]; cnt++;
    }
  }
  if (!cnt) return [240, 240, 240];
  return [rSum / cnt, gSum / cnt, bSum / cnt];
}

function colorDist(a, b) {
  return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
}

function filterFurigana(lines) {
  if (lines.length <= 1) return lines;
  return lines.filter((item, i) => {
    if (item.text.trim().length > 5) return true;
    for (let j = 0; j < lines.length; j++) {
      if (i === j) continue;
      const other = lines[j];
      if (item.rect.h < other.rect.h * 0.48) {
        const ovX = Math.min(item.rect.x + item.rect.w, other.rect.x + other.rect.w) - Math.max(item.rect.x, other.rect.x);
        if (ovX > item.rect.w * 0.5) {
          const gapAbove = other.rect.y - (item.rect.y + item.rect.h);
          if (gapAbove >= -item.rect.h * 0.5 && gapAbove <= other.rect.h * 0.65) {
            return false;
          }
        }
      }
    }
    return true;
  });
}

function groupLinesIntoBlocks(lines, mergeParagraphs = true) {
  if (!lines.length) return [];
  if (!mergeParagraphs) {
    return lines.map((ln) => ({
      sourceText: ln.text,
      rect: ln.rect,
      lineHeight: ln.rect.h,
      confidence: ln.score,
      detectedLang: ln.scriptLang,
      bgLuminance: 0.299 * ln.bgRgb[0] + 0.587 * ln.bgRgb[1] + 0.114 * ln.bgRgb[2],
    }));
  }

  // Step 1: Row-first clustering by vertical center, then strictly left-to-right merge
  const byCy = [...lines].sort((a, b) => (a.rect.y + a.rect.h / 2) - (b.rect.y + b.rect.h / 2));
  const rows = [];
  for (const ln of byCy) {
    let placed = false;
    const lnCy = ln.rect.y + ln.rect.h / 2;
    for (const row of rows) {
      let rTop = Infinity, rBot = -Infinity, rMaxH = 0;
      for (const r of row) {
        if (r.rect.y < rTop) rTop = r.rect.y;
        if (r.rect.y + r.rect.h > rBot) rBot = r.rect.y + r.rect.h;
        if (r.rect.h > rMaxH) rMaxH = r.rect.h;
      }
      const rCy = (rTop + rBot) / 2;
      const ovY = Math.min(rBot, ln.rect.y + ln.rect.h) - Math.max(rTop, ln.rect.y);
      const minH = Math.min(rMaxH, ln.rect.h);
      if (ovY >= minH * 0.45 || Math.abs(lnCy - rCy) <= Math.max(rMaxH, ln.rect.h) * 0.45) {
        row.push(ln);
        placed = true;
        break;
      }
    }
    if (!placed) rows.push([ln]);
  }

  const mergedLines = [];
  for (const row of rows) {
    row.sort((a, b) => a.rect.x - b.rect.x);
    const hGroups = [];
    for (const ln of row) {
      if (!hGroups.length) { hGroups.push([ln]); continue; }
      const grp = hGroups[hGroups.length - 1];
      const last = grp[grp.length - 1];
      const refH = Math.max(...grp.map((g) => g.rect.h));
      const minH = Math.min(refH, ln.rect.h);
      const maxH = Math.max(refH, ln.rect.h);
      const isSpaced = ["en", "es", "pt", "fr", "ru", "ko", "auto"].includes(ln.scriptLang);
      const maxRatio = isSpaced ? 2.35 : 1.40;
      const gapX = ln.rect.x - (last.rect.x + last.rect.w);
      const sameSize = maxH <= minH * 1.25;
      const maxGap = isSpaced ? refH * 1.45 : minH * (sameSize ? 1.15 : 0.55);

      if (
        maxH <= minH * maxRatio &&
        gapX >= -refH * 0.8 &&
        gapX <= maxGap &&
        last.scriptLang === ln.scriptLang &&
        colorDist(last.bgRgb, ln.bgRgb) < 55
      ) {
        grp.push(ln);
      } else {
        hGroups.push([ln]);
      }
    }

    for (const grp of hGroups) {
      const sep = grp[0].scriptLang === "ja" ? "" : " ";
      const text = grp.map((x) => x.text.trim()).join(sep);
      const x1 = Math.min(...grp.map((x) => x.rect.x));
      const y1 = Math.min(...grp.map((x) => x.rect.y));
      const x2 = Math.max(...grp.map((x) => x.rect.x + x.rect.w));
      const y2 = Math.max(...grp.map((x) => x.rect.y + x.rect.h));
      const avgScore = grp.reduce((s, x) => s + x.score, 0) / grp.length;
      mergedLines.push({
        text,
        rect: { x: x1, y: y1, w: x2 - x1, h: y2 - y1 },
        score: avgScore,
        scriptLang: grp[0].scriptLang,
        bgRgb: grp[0].bgRgb,
      });
    }
  }

  // Step 2: Vertical paragraph grouping inside the same dialogue container
  mergedLines.sort((a, b) => a.rect.y - b.rect.y || a.rect.x - b.rect.x);
  const vGroups = [];
  for (const ln of mergedLines) {
    let attached = false;
    for (const grp of vGroups) {
      const prev = grp[grp.length - 1];
      if (prev.scriptLang !== ln.scriptLang) continue;
      const minH = Math.min(prev.rect.h, ln.rect.h);
      const maxH = Math.max(prev.rect.h, ln.rect.h);
      if (maxH > minH * 1.45) continue;
      const gapY = ln.rect.y - (prev.rect.y + prev.rect.h);
      if (gapY < -minH * 0.2 || gapY > maxH * 0.65) continue;

      const leftDiff = Math.abs(ln.rect.x - prev.rect.x);
      const cxDiff = Math.abs((ln.rect.x + ln.rect.w / 2) - (prev.rect.x + prev.rect.w / 2));
      const ovX = Math.min(prev.rect.x + prev.rect.w, ln.rect.x + ln.rect.w) - Math.max(prev.rect.x, ln.rect.x);
      const aligned = leftDiff <= maxH * 1.6 || cxDiff <= maxH * 2.0 || ovX >= Math.min(prev.rect.w, ln.rect.w) * 0.5;
      if (!aligned) continue;
      if (colorDist(prev.bgRgb, ln.bgRgb) > 48) continue;

      grp.push(ln);
      attached = true;
      break;
    }
    if (!attached) vGroups.push([ln]);
  }

  return vGroups.map((grp) => {
    const joiner = grp[0].scriptLang === "ja" ? "" : " ";
    const text = grp.map((g) => g.text.trim()).join(joiner);
    const x1 = Math.min(...grp.map((g) => g.rect.x));
    const y1 = Math.min(...grp.map((g) => g.rect.y));
    const x2 = Math.max(...grp.map((g) => g.rect.x + g.rect.w));
    const y2 = Math.max(...grp.map((g) => g.rect.y + g.rect.h));
    const avgLh = grp.reduce((s, g) => s + g.rect.h, 0) / grp.length;
    const avgConf = grp.reduce((s, g) => s + g.score, 0) / grp.length;
    const r = grp.reduce((s, g) => s + g.bgRgb[0], 0) / grp.length;
    const g = grp.reduce((s, g) => s + g.bgRgb[1], 0) / grp.length;
    const b = grp.reduce((s, g) => s + g.bgRgb[2], 0) / grp.length;
    return {
      sourceText: text,
      rect: { x: x1, y: y1, w: x2 - x1, h: y2 - y1 },
      lineHeight: avgLh,
      confidence: avgConf,
      detectedLang: grp[0].scriptLang,
      bgLuminance: 0.299 * r + 0.587 * g + 0.114 * b,
    };
  });
}

async function runOCR(bitmap, opts) {
  const t0 = performance.now();
  const {
    profileCode = "auto_ja_en",
    minConfidence = 0.55,
    filterFurigana: doFurigana = true,
    mergeParagraphs = true,
  } = opts;

  const { session: recSession, dict } = await ensureModels(profileCode);

  const origW = bitmap.width;
  const origH = bitmap.height;

  // Full-res source canvas for crisp crops & background color sampling
  const srcCanvas = new OffscreenCanvas(origW, origH);
  const srcCtx = srcCanvas.getContext("2d", { willReadFrequently: true });
  srcCtx.drawImage(bitmap, 0, 0);
  const fullPixels = srcCtx.getImageData(0, 0, origW, origH).data;

  // 1. Det inference (fast 640px limit for smooth ~2x faster WASM OCR on Switch games!)
  const limitSide = opts.detLimit || 640;
  let ratio = 1.0;
  if (Math.max(origW, origH) > limitSide) {
    ratio = limitSide / Math.max(origW, origH);
  }
  const detW = Math.max(32, Math.round((origW * ratio) / 32) * 32);
  const detH = Math.max(32, Math.round((origH * ratio) / 32) * 32);

  const detCanvas = new OffscreenCanvas(detW, detH);
  const detCtx = detCanvas.getContext("2d", { willReadFrequently: true });
  detCtx.drawImage(srcCanvas, 0, 0, detW, detH);
  const detImgData = detCtx.getImageData(0, 0, detW, detH);
  const detTensor = imageDataToBgrTensor(detImgData, detW, detH);

  const detOutMap = await detSession.run({ [detSession.inputNames[0]]: detTensor });
  const detOut = detOutMap[detSession.outputNames[0]].data;
  const boxes = extractDetBoxes(detOut, detW, detH, origW, origH, 0.30, 0.52, 1.55);

  if (!boxes.length) {
    return { blocks: [], ocrMs: performance.now() - t0, width: origW, height: origH };
  }

  // 2. Rec inference per cropped box
  const recInputName = recSession.inputNames[0];
  const recOutputName = recSession.outputNames[0];
  const rawLines = [];

  for (const box of boxes) {
    const recH = 48;
    const recW = Math.max(16, Math.min(960, Math.ceil((box.w * recH) / Math.max(1, box.h))));
    const cropCanvas = new OffscreenCanvas(recW, recH);
    const cropCtx = cropCanvas.getContext("2d", { willReadFrequently: true });
    cropCtx.drawImage(srcCanvas, box.x, box.y, box.w, box.h, 0, 0, recW, recH);
    const cropData = cropCtx.getImageData(0, 0, recW, recH);
    const recTensor = imageDataToBgrTensor(cropData, recW, recH);

    const recOutMap = await recSession.run({ [recInputName]: recTensor });
    const outTensor = recOutMap[recOutputName];
    const dims = outTensor.dims; // [1, T, C]
    const T = dims[1];
    const C = dims[2];
    const logits = outTensor.data;

    let prevIdx = -1;
    let text = "";
    let scoreSum = 0;
    let charCnt = 0;

    for (let t = 0; t < T; t++) {
      const offset = t * C;
      let bestIdx = 0;
      let bestVal = logits[offset];
      for (let c = 1; c < C; c++) {
        const v = logits[offset + c];
        if (v > bestVal) {
          bestVal = v;
          bestIdx = c;
        }
      }
      if (bestIdx !== 0 && bestIdx !== prevIdx) {
        const ch = dict[bestIdx];
        if (ch !== undefined && ch !== "blank") {
          text += ch;
          scoreSum += bestVal;
          charCnt++;
        }
      }
      prevIdx = bestIdx;
    }

    const avgScore = charCnt > 0 ? scoreSum / charCnt : 0;
    const cleaned = text.trim();
    if (!cleaned || avgScore < minConfidence) continue;

    rawLines.push({
      text: cleaned,
      rect: box,
      score: avgScore,
      scriptLang: detectScriptLang(cleaned, profileCode),
      bgRgb: sampleBorderBg(fullPixels, origW, origH, box),
    });
  }

  let processed = rawLines;
  if (doFurigana && (profileCode === "auto_ja_en" || profileCode === "ja")) {
    processed = filterFurigana(processed);
  }

  const grouped = groupLinesIntoBlocks(processed, mergeParagraphs)
    .filter((b) => !shouldSkipText(b.sourceText, profileCode));

  return {
    blocks: grouped,
    ocrMs: performance.now() - t0,
    width: origW,
    height: origH,
  };
}

self.onmessage = async (ev) => {
  const msg = ev.data;
  if (msg.type === "warmup") {
    try {
      await ensureModels(msg.profileCode || "auto_ja_en");
      self.postMessage({ type: "ready", profileCode: msg.profileCode });
    } catch (err) {
      self.postMessage({ type: "error", id: msg.id, message: err.message || String(err) });
    }
    return;
  }

  if (msg.type === "ocr") {
    try {
      const res = await runOCR(msg.bitmap, msg.options || {});
      msg.bitmap.close?.();
      self.postMessage({ type: "result", id: msg.id, ...res });
    } catch (err) {
      msg.bitmap?.close?.();
      self.postMessage({ type: "error", id: msg.id, message: err.message || String(err) });
    }
  }
};
