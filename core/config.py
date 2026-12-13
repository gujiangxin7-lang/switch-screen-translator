"""Configuration, language profiles, and persistent settings."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MODELS_DIR = BASE_DIR / "models"
CONFIG_PATH = DATA_DIR / "config.json"
GLOSSARY_PATH = DATA_DIR / "glossary.json"
CACHE_DB_PATH = DATA_DIR / "translation_cache.db"


@dataclass(frozen=True)
class LanguageProfile:
    code: str
    label: str
    short_label: str
    ocr_group: str  # "ja_en", "ja", "latin", "korean", "cyrillic"
    translator_code: str  # "auto", "ja", "en", "es", "ru", "ko", "pt", "fr"
    description: str


LANGUAGE_PROFILES: Dict[str, LanguageProfile] = {
    "auto_ja_en": LanguageProfile(
        code="auto_ja_en",
        label="日英混合 (Switch推荐)",
        short_label="日/英",
        ocr_group="ja_en",
        translator_code="auto",
        description="同时识别日语与英语，最适合日版 Switch 游戏",
    ),
    "ja": LanguageProfile(
        code="ja",
        label="日语 (日本語)",
        short_label="日语",
        ocr_group="ja_en",
        translator_code="ja",
        description="专注日语游戏文本识别与翻译",
    ),
    "en": LanguageProfile(
        code="en",
        label="英语 (English)",
        short_label="英语",
        ocr_group="latin",
        translator_code="en",
        description="识别英语游戏界面与字幕",
    ),
    "es": LanguageProfile(
        code="es",
        label="西班牙语 (Español)",
        short_label="西语",
        ocr_group="latin",
        translator_code="es",
        description="支持西语重音符号及倒问号/感叹号",
    ),
    "ru": LanguageProfile(
        code="ru",
        label="俄语 (Русский)",
        short_label="俄语",
        ocr_group="cyrillic",
        translator_code="ru",
        description="支持西里尔字母俄语识别与翻译",
    ),
    "ko": LanguageProfile(
        code="ko",
        label="韩语 (한국어)",
        short_label="韩语",
        ocr_group="korean",
        translator_code="ko",
        description="支持韩文谚文与英文混合识别",
    ),
    "pt": LanguageProfile(
        code="pt",
        label="葡萄牙语 (Português)",
        short_label="葡语",
        ocr_group="latin",
        translator_code="pt",
        description="支持葡语重音及鼻音符号",
    ),
    "fr": LanguageProfile(
        code="fr",
        label="法语 (Français)",
        short_label="法语",
        ocr_group="latin",
        translator_code="fr",
        description="支持法语变音符号及连字",
    ),
    "latin_multi": LanguageProfile(
        code="latin_multi",
        label="欧美多语自动 (英/西/葡/法)",
        short_label="欧美",
        ocr_group="latin",
        translator_code="auto",
        description="自动识别英语、西班牙语、葡萄牙语、法语",
    ),
}

LANGUAGE_ORDER: List[str] = [
    "auto_ja_en",
    "ja",
    "en",
    "es",
    "ru",
    "ko",
    "pt",
    "fr",
    "latin_multi",
]

PLACEMENT_MODES = {
    "smart": "智能定位 (优先下方/自动避让)",
    "below": "紧贴下方",
    "beside": "紧贴旁边 (右侧)",
    "overlay": "覆盖原文 (汉化模式)",
}

TRANSLATOR_ENGINES = {
    "auto": "极速自动 (有道70ms直连 → 微软Bing → 谷歌)",
    "youdao": "有道极速翻译 (国内直连 · ~70ms)",
    "bing": "微软翻译 (Bing · 国内直连)",
    "google": "谷歌翻译 (Google)",
    "openai": "AI 大模型 (OpenAI / DeepSeek / Ollama)",
}

GLASS_THEMES = {
    "adaptive": "iOS 自适应液态玻璃 (随游戏明暗变色)",
    "light": "iOS 亮透冰晶玻璃 (适合明亮画面)",
    "dark": "iOS 深邃毛玻璃 (适合暗色画面)",
}

SPEED_MODES = {
    "fast": "⚡ 极速游戏模式 (736px · 最低占用/最流畅)",
    "balanced": "⚖ 均衡模式 (960px · 游戏与桌面兼顾)",
    "accurate": "🔍 高清细节模式 (1280px · 适合极小字体)",
}


@dataclass
class AppSettings:
    source_lang: str = "auto_ja_en"
    placement_mode: str = "smart"  # smart, below, beside, overlay
    translator_engine: str = "auto"  # auto, bing, google, youdao, openai
    capture_mode: str = "fullscreen"  # fullscreen, region, window
    capture_region: Optional[List[int]] = None  # [x, y, width, height] in physical pixels
    capture_window_title: str = ""
    monitor_index: int = 1  # mss monitor index (1 = primary)

    # Real-time loop & zero-stutter performance parameters
    speed_mode: str = "balanced"  # fast (736), balanced (960), accurate (1280)
    interval_ms: int = 500
    diff_threshold: float = 2.6  # Mean pixel diff (0-255) to trigger re-OCR
    clear_diff_threshold: float = 11.0  # Major page/scroll diff -> instantly wipe old badges
    force_refresh_sec: float = 15.0  # Gentle periodic check (never spams static screens)
    merge_paragraphs: bool = True
    filter_furigana: bool = True
    min_confidence: float = 0.68

    # Visual overlay parameters (iOS Liquid Glass style)
    glass_theme: str = "adaptive"  # adaptive, light, dark
    glass_blur: int = 22  # backdrop blur radius for web glass mode
    font_family: str = "Microsoft YaHei UI"
    font_scale: float = 1.0  # 0.7 - 1.8
    min_font_size: int = 13
    max_font_size: int = 24
    bg_opacity: float = 0.72  # 0.35 - 0.96 translucent glass feel
    text_color: str = "#FFFDF7"
    bg_color: str = "#111622"
    accent_color: str = "#38BDF8"
    show_source_box: bool = False  # Subtle highlight frame around detected foreign text
    exclude_from_capture: bool = True  # WDA_EXCLUDEFROMCAPTURE

    # Optional OpenAI-compatible LLM settings
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"

    # Web server settings
    web_host: str = "127.0.0.1"
    web_port: int = 8765

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "AppSettings":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


DEFAULT_GLOSSARY: Dict[str, str] = {
    "たぬき開発": "狸克开发",
    "まめきち": "豆狸",
    "つぶきち": "粒狸",
    "たぬきち": "狸克",
    "しずえ": "西施惠",
    "無人島移住パッケージ": "无人岛移居套餐",
    "Deserted Island Getaway Package": "无人岛移居套餐",
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)


def load_settings() -> AppSettings:
    ensure_dirs()
    if CONFIG_PATH.exists():
        try:
            with CONFIG_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return AppSettings.from_dict(data)
        except Exception:
            pass
    settings = AppSettings()
    save_settings(settings)
    return settings


def save_settings(settings: AppSettings) -> None:
    ensure_dirs()
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        json.dump(settings.to_dict(), f, ensure_ascii=False, indent=2)


def load_glossary() -> Dict[str, str]:
    ensure_dirs()
    if GLOSSARY_PATH.exists():
        try:
            with GLOSSARY_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if str(k).strip()}
        except Exception:
            pass
    save_glossary(DEFAULT_GLOSSARY)
    return dict(DEFAULT_GLOSSARY)


def save_glossary(glossary: Dict[str, str]) -> None:
    ensure_dirs()
    cleaned = {str(k).strip(): str(v).strip() for k, v in glossary.items() if str(k).strip() and str(v).strip()}
    with GLOSSARY_PATH.open("w", encoding="utf-8") as f:
        json.dump(cleaned, f, ensure_ascii=False, indent=2)
