"""Multi-engine batch translator with SQLite/LRU cache, glossary, and auto-fallback."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from typing import Dict, List, Optional, Tuple

import httpx

from core.config import CACHE_DB_PATH, AppSettings, ensure_dirs, load_glossary

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_RE_HIRAGANA = re.compile(r"[\u3040-\u309F]")
_RE_KATAKANA = re.compile(r"[\u30A0-\u30FF\uFF65-\uFF9F]")
_RE_CJK = re.compile(r"[\u4E00-\u9FFF]")
_RE_HANGUL = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]")
_RE_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_RE_LATIN = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]")
_RE_LETTERS = re.compile(
    r"[A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04FF\u3040-\u30FF\uFF65-\uFF9F\u4E00-\u9FFF\uAC00-\uD7AF]"
)

# Short UI tokens that shouldn't waste translation calls or clutter the screen
_IGNORE_TOKENS = {
    "hp", "mp", "sp", "xp", "exp", "lv", "lvl", "fps", "ms", "hz", "kb", "mb", "gb",
    "zl", "zr", "l", "r", "x", "y", "a", "b", "ok", "1p", "2p", "3p", "4p",
    "ctrl", "alt", "shift", "tab", "esc", "del", "ins", "fn", "f8", "f9", "f10", "f11",
}

# High-frequency Simplified Chinese characters rarely appearing in standalone Japanese Kanji labels
_RE_SIMPLIFIED_CN_HINT = re.compile(
    r"[的了是在我你他她它们这那个就都要能会把给让和与没很里过着看想做用"
    r"译翻译屏幕游戏页面悬浮窗开关设置选择显示读取软件网站点击授权直接现在可以"
    r"采集画面集合动物对话思考过程暂停继续全屏区域框选跟踪录制清空缓存引擎自动切换"
    r"新建插件运行空闲文件编辑视图帮助搜索窗口语言风格透明模糊刷新]"
)
# Characters specific to Japanese/Traditional Kanji that ARE worth translating even without Kana
_RE_JP_KANJI_HINT = re.compile(
    r"[開発設定開始装備地図冒険記録終了選択確認戻進撃防衛回復魔法道具所持状態強化売却購入移動編成]"
)


def is_redundant_translation(source_text: str, translated_text: str) -> bool:
    """Return True if translation is identical to source or contains no Chinese characters at all."""
    s = re.sub(r"[\s\W_]+", "", source_text, flags=re.U).lower()
    t = re.sub(r"[\s\W_]+", "", translated_text, flags=re.U).lower()
    if not t or s == t:
        return True
    # Never display an untranslated foreign badge (must contain at least 1 Chinese character)
    if not _RE_CJK.search(translated_text):
        return True
    # If both are predominantly CJK and share >= 78% characters, suppress redundant badge
    if _RE_CJK.search(s) and _RE_CJK.search(t) and not (_RE_HIRAGANA.search(source_text) or _RE_KATAKANA.search(source_text)):
        common = sum(1 for ch in set(s) if ch in t)
        if common / max(1, len(set(s))) >= 0.78:
            return True
    return False


def detect_script_lang(text: str, requested_lang: str) -> str:
    """Resolve the best translator source language code for a single text block."""
    if _RE_HIRAGANA.search(text) or _RE_KATAKANA.search(text):
        return "ja"
    if _RE_HANGUL.search(text):
        return "ko"
    if _RE_CYRILLIC.search(text):
        return "ru"

    has_cjk = bool(_RE_CJK.search(text))
    has_latin = bool(_RE_LATIN.search(text))

    if requested_lang in ("ja", "auto_ja_en"):
        if has_cjk:
            return "ja"
        if has_latin:
            return "en"
        return "ja"

    if requested_lang in ("en", "es", "ru", "ko", "pt", "fr"):
        if requested_lang in ("ko", "ru") and has_latin and not (_RE_HANGUL.search(text) or _RE_CYRILLIC.search(text)):
            return "en"
        return requested_lang

    return "auto"


def should_skip_translation(text: str, profile_code: str) -> bool:
    """Return True if text is pure numbers/symbols, single stray char, or already Chinese."""
    cleaned = text.strip()
    if not cleaned:
        return True
    if not _RE_LETTERS.search(cleaned):
        return True

    low = cleaned.lower()
    if low in _IGNORE_TOKENS:
        return True

    # Single stray ASCII character (e.g. button icon 'A' or OCR noise)
    if len(cleaned) == 1 and ord(cleaned) < 128:
        return True

    # Single tiny hiragana/katakana is almost always stray furigana or sound effect noise
    if len(cleaned) == 1 and (_RE_HIRAGANA.match(cleaned) or _RE_KATAKANA.match(cleaned)):
        return True

    has_kana = bool(_RE_HIRAGANA.search(cleaned) or _RE_KATAKANA.search(cleaned))
    kana_count = len(_RE_HIRAGANA.findall(cleaned)) + len(_RE_KATAKANA.findall(cleaned))
    has_hangul = bool(_RE_HANGUL.search(cleaned))
    has_cyrillic = bool(_RE_CYRILLIC.search(cleaned))
    cjk_count = len(_RE_CJK.findall(cleaned))
    latin_count = len(_RE_LATIN.findall(cleaned))
    total_letters = len(_RE_LETTERS.findall(cleaned))

    # Skip pure handle/username IDs like "MBAPPE7910", "USER_123" (single token with letters+digits)
    if re.fullmatch(r"[A-Za-z0-9_.\-]{2,}", cleaned) and re.search(r"\d", cleaned) and " " not in cleaned:
        return True

    # Skip URLs / domains like "gujiangxin7-lang.github.io"
    if re.search(r"(https?://|\.github\.io|\.com|\.cn|\.org|\.net)", cleaned, re.I):
        return True

    # Skip single-character desktop toolbar icon hallucinations (e.g. '円', '目', '回')
    if len(cleaned) == 1 and cjk_count == 1 and not has_kana:
        return True

    # Skip Chinese UI/chat text on ANY desktop page!
    if cjk_count > 0 and not has_hangul and not has_cyrillic:
        cjk_ratio = cjk_count / max(1, total_letters)
        # Long CJK text (>= 10 chars) with < 12% Kana is Simplified Chinese misread with a stray Kana
        effectively_no_kana = (not has_kana) or (cjk_count >= 10 and (kana_count / max(1, cjk_count + kana_count)) < 0.12)
        if effectively_no_kana:
            if profile_code not in ("ja", "auto_ja_en"):
                if cjk_ratio >= 0.45:
                    return True
            else:
                if cjk_ratio >= 0.55 and _RE_SIMPLIFIED_CN_HINT.search(cleaned):
                    eng_words = re.findall(r"[A-Za-z]{3,}", cleaned)
                    if len(eng_words) < 2:
                        return True
                if cjk_count >= 8 and latin_count < 6 and not _RE_JP_KANJI_HINT.search(cleaned):
                    return True
                # Long CJK text with stray Kana (<12%) is always Chinese desktop text
                if cjk_count >= 12 and latin_count < 8:
                    return True

    # Skip tiny 1-2 char icon/shortcut hallucinations like "Lや", "10:24", "Ctrl+N"
    if total_letters <= 2 and latin_count >= 1 and kana_count <= 1 and cjk_count == 0 and not has_hangul and not has_cyrillic:
        return True
    if total_letters <= 2 and latin_count <= 2 and not has_kana and not has_hangul and not has_cyrillic and cjk_count == 0:
        return True

    return False


def _cache_norm_key(text: str) -> str:
    """Normalize minor OCR punctuation/space jitter so live video frames hit 0ms cache reliably."""
    return re.sub(r"[\s。、，．,.!！?？…~～\-]+", "", text.strip()).lower()


class TranslationCache:
    """Thread-safe in-memory + SQLite translation cache."""

    def __init__(self, db_path=CACHE_DB_PATH, max_mem: int = 4000) -> None:
        ensure_dirs()
        self._db_path = str(db_path)
        self._max_mem = max_mem
        self._mem: Dict[Tuple[str, str, str], str] = {}
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    engine TEXT NOT NULL,
                    src_lang TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (engine, src_lang, source_text)
                )
                """
            )
            conn.commit()

    def get(self, engine: str, src_lang: str, text: str) -> Optional[str]:
        norm = _cache_norm_key(text)
        key = (engine, src_lang, norm or text)
        with self._lock:
            if key in self._mem:
                return self._mem[key]
        try:
            with sqlite3.connect(self._db_path) as conn:
                row = conn.execute(
                    "SELECT translated_text FROM translations WHERE engine=? AND src_lang=? AND source_text=?",
                    key,
                ).fetchone()
                if row:
                    val = row[0]
                    with self._lock:
                        self._put_mem(key, val)
                    return val
        except Exception:
            pass
        return None

    def put(self, engine: str, src_lang: str, text: str, translated: str) -> None:
        norm = _cache_norm_key(text)
        key_txt = norm or text
        key = (engine, src_lang, key_txt)
        with self._lock:
            self._put_mem(key, translated)
        try:
            with sqlite3.connect(self._db_path) as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO translations (engine, src_lang, source_text, translated_text, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (engine, src_lang, key_txt, translated, time.time()),
                )
                conn.commit()
        except Exception:
            pass

    def _put_mem(self, key: Tuple[str, str, str], val: str) -> None:
        if len(self._mem) >= self._max_mem:
            # Drop oldest 20%
            drop = self._max_mem // 5
            for k in list(self._mem.keys())[:drop]:
                self._mem.pop(k, None)
        self._mem[key] = val

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()
        try:
            with sqlite3.connect(self._db_path) as conn:
                conn.execute("DELETE FROM translations")
                conn.commit()
        except Exception:
            pass


class BingWebBackend:
    """Microsoft Bing Translator web backend (works domestically in China without proxy)."""

    LANG_MAP = {
        "auto": "auto-detect",
        "ja": "ja",
        "en": "en",
        "es": "es",
        "ru": "ru",
        "ko": "ko",
        "pt": "pt",
        "fr": "fr",
    }

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._client = httpx.Client(
            headers={"User-Agent": _UA},
            follow_redirects=True,
            timeout=8.0,
        )
        self._session: Optional[dict] = None
        self._counter = 0

    def _refresh_session(self, force: bool = False) -> dict:
        now = time.time()
        if not force and self._session and now < self._session["expires_at"]:
            return self._session

        resp = self._client.get("https://cn.bing.com/translator")
        resp.raise_for_status()
        final_url = str(resp.url)
        html = resp.text
        ig = re.search(r'IG:"([A-Z0-9]+)"', html)
        iid = re.search(r'data-iid="([^"]+)"', html)
        helper = re.search(r'var params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)"', html)
        if not (ig and helper):
            raise RuntimeError("Bing Translator session token not found")

        base = "https://cn.bing.com" if "cn.bing.com" in final_url else "https://www.bing.com"
        self._session = {
            "base": base,
            "referer": final_url,
            "ig": ig.group(1),
            "iid": iid.group(1) if iid else "translator.5028",
            "key": helper.group(1),
            "token": helper.group(2),
            "expires_at": now + 480.0,
        }
        self._counter = 0
        return self._session

    def warmup(self) -> None:
        """Pre-fetch Bing session token in background so the very first translation is ~300ms."""
        try:
            with self._lock:
                self._refresh_session()
        except Exception:
            pass

    def translate_text(self, text: str, src_lang: str) -> str:
        with self._lock:
            sess = self._refresh_session()
            self._counter += 1
            count = self._counter

        from_lang = self.LANG_MAP.get(src_lang, "auto-detect")
        for attempt in range(2):
            try:
                url = f"{sess['base']}/ttranslatev3?isVertical=1&&IG={sess['ig']}&IID={sess['iid']}.{count}"
                resp = self._client.post(
                    url,
                    data={
                        "fromLang": from_lang,
                        "to": "zh-Hans",
                        "text": text,
                        "token": sess["token"],
                        "key": sess["key"],
                        "tryFetchingGenderDebiasedTranslations": "true",
                    },
                    headers={"Referer": sess["referer"]},
                )
                resp.raise_for_status()
                payload = resp.json()
                if isinstance(payload, list) and payload and "translations" in payload[0]:
                    return payload[0]["translations"][0]["text"].strip()
                raise RuntimeError(f"Unexpected Bing response: {str(payload)[:120]}")
            except Exception:
                if attempt == 0:
                    with self._lock:
                        sess = self._refresh_session(force=True)
                        self._counter += 1
                        count = self._counter
                else:
                    raise
        raise RuntimeError("Bing translation failed")


class GoogleBackend:
    """Google Translate gtx endpoint (fast, supports all 7 languages)."""

    LANG_MAP = {
        "auto": "auto",
        "ja": "ja",
        "en": "en",
        "es": "es",
        "ru": "ru",
        "ko": "ko",
        "pt": "pt",
        "fr": "fr",
    }

    def __init__(self) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": _UA},
            follow_redirects=True,
            timeout=6.0,
        )

    def translate_text(self, text: str, src_lang: str) -> str:
        sl = self.LANG_MAP.get(src_lang, "auto")
        resp = self._client.get(
            "https://translate.googleapis.com/translate_a/single",
            params={
                "client": "gtx",
                "sl": sl,
                "tl": "zh-CN",
                "dt": "t",
                "q": text,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and data and isinstance(data[0], list):
            parts = [seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]]
            return "".join(parts).strip()
        raise RuntimeError("Unexpected Google Translate response")


class YoudaoBackend:
    """Youdao mobile web translation backend (domestic China direct fallback)."""

    TYPE_MAP = {
        "auto": "AUTO",
        "ja": "JA2ZH_CN",
        "en": "EN2ZH_CN",
        "ko": "KR2ZH_CN",
        "fr": "FR2ZH_CN",
        "es": "SP2ZH_CN",
        "ru": "RU2ZH_CN",
        "pt": "PT2ZH_CN",
    }

    def __init__(self) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": _UA},
            follow_redirects=True,
            timeout=5.0,
        )

    def warmup(self) -> None:
        """Pre-establish TLS keep-alive connection to m.youdao.com (~70ms subsequent calls)."""
        try:
            self._client.get("https://m.youdao.com/translate")
        except Exception:
            pass

    def translate_text(self, text: str, src_lang: str) -> str:
        t = self.TYPE_MAP.get(src_lang, "AUTO")
        resp = self._client.post(
            "https://m.youdao.com/translate",
            data={"inputtext": text, "type": t},
        )
        resp.raise_for_status()
        m = re.search(r'<ul id="translateResult">\s*<li>(.*?)</li>', resp.text, re.S)
        if m:
            raw = re.sub(r"<br\s*/?>", "\n", m.group(1))
            raw = re.sub(r"<[^>]+>", "", raw)
            return unescape(raw).strip()
        raise RuntimeError("Youdao response parse failed")


class OpenAICompatibleBackend:
    """Optional OpenAI / DeepSeek / Qwen / Ollama LLM translator for RPG-grade quality."""

    def __init__(self) -> None:
        self._client = httpx.Client(timeout=18.0)

    def translate_batch(
        self,
        texts: List[str],
        src_lang: str,
        base_url: str,
        api_key: str,
        model: str,
        glossary: Dict[str, str],
    ) -> List[str]:
        if not texts:
            return []
        url = base_url.rstrip("/") + "/chat/completions"
        glossary_hint = ""
        if glossary:
            matched = [f"{k} => {v}" for k, v in glossary.items() if any(k in t for t in texts)]
            if matched:
                glossary_hint = "\n术语表（务必优先采用）：\n" + "\n".join(matched[:20])

        system_prompt = (
            "你是专业任天堂 Switch 游戏汉化翻译器。"
            "请将输入的 JSON 字符串数组逐条翻译为自然、简洁、地道的简体中文。"
            "严格要求：仅返回一个与输入长度完全相同的 JSON 字符串数组，不要输出任何解释或代码块标记。"
            + glossary_hint
        )
        headers = {"Content-Type": "application/json"}
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        payload = {
            "model": model or "deepseek-chat",
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(texts, ensure_ascii=False)},
            ],
        }
        resp = self._client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        # Strip optional markdown code fences
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
        parsed = json.loads(content)
        if isinstance(parsed, list) and len(parsed) == len(texts):
            return [str(x).strip() for x in parsed]
        raise RuntimeError("LLM returned mismatched JSON array length")


class TranslatorService:
    """Unified translation facade with glossary, batching, caching, and auto-failover."""

    def __init__(self, settings: Optional[AppSettings] = None) -> None:
        self.settings = settings or AppSettings()
        self.cache = TranslationCache()
        self.glossary: Dict[str, str] = load_glossary()
        self._bing = BingWebBackend()
        self._google = GoogleBackend()
        self._youdao = YoudaoBackend()
        self._openai = OpenAICompatibleBackend()
        self._pool = ThreadPoolExecutor(max_workers=6)
        self.last_engine_used: str = ""
        self.last_error: str = ""

    def warmup_async(self) -> None:
        """Warm up Youdao TLS keep-alive + Bing session asynchronously at app launch."""
        threading.Thread(target=self._youdao.warmup, daemon=True).start()
        threading.Thread(target=self._bing.warmup, daemon=True).start()

    def reload_glossary(self) -> None:
        self.glossary = load_glossary()

    def update_settings(self, settings: AppSettings) -> None:
        self.settings = settings

    def _lookup_glossary_exact(self, text: str) -> Optional[str]:
        t = text.strip()
        if t in self.glossary:
            return self.glossary[t]
        return None

    def _apply_glossary_post(self, source: str, translated: str) -> str:
        # If exact match exists, return directly
        exact = self._lookup_glossary_exact(source)
        if exact:
            return exact
        return translated

    def _engine_order(self) -> List[str]:
        eng = self.settings.translator_engine
        if eng == "openai" and (self.settings.llm_api_key.strip() or "localhost" in self.settings.llm_base_url or "127.0.0.1" in self.settings.llm_base_url):
            return ["openai", "youdao", "bing", "google"]
        if eng == "bing":
            return ["bing", "youdao", "google"]
        if eng == "google":
            return ["google", "youdao", "bing"]
        if eng == "youdao":
            return ["youdao", "bing", "google"]
        return ["youdao", "bing", "google"]

    def _translate_single_with_backend(self, backend_name: str, text: str, src_lang: str) -> str:
        if backend_name == "bing":
            return self._bing.translate_text(text, src_lang)
        if backend_name == "google":
            return self._google.translate_text(text, src_lang)
        if backend_name == "youdao":
            return self._youdao.translate_text(text, src_lang)
        if backend_name == "openai":
            res = self._openai.translate_batch(
                [text],
                src_lang,
                self.settings.llm_base_url,
                self.settings.llm_api_key,
                self.settings.llm_model,
                self.glossary,
            )
            return res[0]
        raise ValueError(f"Unknown backend: {backend_name}")

    def _translate_group(self, backend_name: str, items: List[str], src_lang: str) -> List[str]:
        if not items:
            return []

        if backend_name == "openai":
            return self._openai.translate_batch(
                items,
                src_lang,
                self.settings.llm_base_url,
                self.settings.llm_api_key,
                self.settings.llm_model,
                self.glossary,
            )

        # Normalize internal newlines inside each block so '\n' acts as clean batch separator
        normalized = [re.sub(r"\s*\n+\s*", " ", s).strip() for s in items]

        if len(normalized) == 1:
            return [self._translate_single_with_backend(backend_name, normalized[0], src_lang)]

        # Fast single-request batch attempt
        joined = "\n".join(normalized)
        if len(joined) <= 1800:
            batch_out = self._translate_single_with_backend(backend_name, joined, src_lang)
            lines = [ln.strip() for ln in batch_out.splitlines() if ln.strip()]
            if len(lines) == len(normalized):
                return lines

        # Safe parallel fallback if batch line counts diverged
        futures = [
            self._pool.submit(self._translate_single_with_backend, backend_name, txt, src_lang)
            for txt in normalized
        ]
        return [f.result() for f in futures]

    def translate_batch(self, texts: List[str], requested_lang: str) -> List[str]:
        """Translate a list of OCR text blocks into Simplified Chinese with caching & failover."""
        if not texts:
            return []

        results: List[Optional[str]] = [None] * len(texts)
        pending_by_lang: Dict[str, List[Tuple[int, str]]] = {}
        engine_pref = self.settings.translator_engine

        for idx, raw_text in enumerate(texts):
            cleaned = raw_text.strip()
            if not cleaned:
                results[idx] = ""
                continue

            exact = self._lookup_glossary_exact(cleaned)
            if exact is not None:
                results[idx] = exact
                continue

            eff_lang = detect_script_lang(cleaned, requested_lang)
            cache_key_engine = "openai" if engine_pref == "openai" else "standard"
            cached = self.cache.get(cache_key_engine, eff_lang, cleaned)
            if cached is not None:
                results[idx] = cached
                continue

            pending_by_lang.setdefault(eff_lang, []).append((idx, cleaned))

        if not pending_by_lang:
            return [r or "" for r in results]

        engines = self._engine_order()
        cache_key_engine = "openai" if engine_pref == "openai" else "standard"
        self.last_error = ""

        for eff_lang, idx_text_pairs in pending_by_lang.items():
            sub_texts = [t for _, t in idx_text_pairs]
            translated_sub: Optional[List[str]] = None

            for backend_name in engines:
                try:
                    translated_sub = self._translate_group(backend_name, sub_texts, eff_lang)
                    self.last_engine_used = backend_name
                    break
                except Exception as exc:
                    self.last_error = f"{backend_name}: {exc}"
                    continue

            if translated_sub is None:
                # Never crash the real-time loop; keep original text on complete offline failure
                translated_sub = sub_texts

            for (orig_idx, src_txt), zh_txt in zip(idx_text_pairs, translated_sub):
                final_zh = self._apply_glossary_post(src_txt, zh_txt)
                results[orig_idx] = final_zh
                if final_zh and final_zh != src_txt:
                    self.cache.put(cache_key_engine, eff_lang, src_txt, final_zh)

        return [r or "" for r in results]
