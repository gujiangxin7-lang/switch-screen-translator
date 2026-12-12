"""FastAPI backend powering the Web Real-Time Switch Screen Translator."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Dict

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.config import (
    GLASS_THEMES,
    LANGUAGE_ORDER,
    LANGUAGE_PROFILES,
    PLACEMENT_MODES,
    TRANSLATOR_ENGINES,
    load_glossary,
    load_settings,
    save_glossary,
    save_settings,
)
from core.pipeline import TranslationPipeline

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="Switch Screen Real-Time Translator", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_settings = load_settings()
_pipeline = TranslationPipeline(_settings)
_infer_lock = asyncio.Lock()


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/meta")
async def get_meta():
    return {
        "languages": [
            {
                "code": code,
                "label": LANGUAGE_PROFILES[code].label,
                "short_label": LANGUAGE_PROFILES[code].short_label,
                "description": LANGUAGE_PROFILES[code].description,
            }
            for code in LANGUAGE_ORDER
        ],
        "placements": [{"code": k, "label": v} for k, v in PLACEMENT_MODES.items()],
        "engines": [{"code": k, "label": v} for k, v in TRANSLATOR_ENGINES.items()],
        "glass_themes": [{"code": k, "label": v} for k, v in GLASS_THEMES.items()],
        "settings": _settings.to_dict(),
    }


@app.post("/api/translate-frame")
async def translate_frame(
    file: UploadFile = File(...),
    source_lang: str = Form("auto_ja_en"),
    placement_mode: str = Form("smart"),
    translator_engine: str = Form("auto"),
    font_scale: float = Form(1.0),
    merge_paragraphs: bool = Form(True),
    filter_furigana: bool = Form(True),
):
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty frame payload")

    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(status_code=400, detail="Invalid image format")

    async with _infer_lock:
        _settings.source_lang = source_lang
        _settings.placement_mode = placement_mode
        _settings.translator_engine = translator_engine
        _settings.font_scale = max(0.6, min(1.8, float(font_scale)))
        _settings.merge_paragraphs = bool(merge_paragraphs)
        _settings.filter_furigana = bool(filter_furigana)
        _pipeline.update_settings(_settings)

        res = await asyncio.to_thread(
            _pipeline.process_image,
            img,
            0,
            0,
            source_lang,
            placement_mode,
        )

    return JSONResponse(
        {
            "canvas_w": res.canvas_w,
            "canvas_h": res.canvas_h,
            "ocr_ms": round(res.ocr_ms, 1),
            "translate_ms": round(res.translate_ms, 1),
            "total_ms": round(res.total_ms, 1),
            "engine_used": res.engine_used or "缓存",
            "error": res.error,
            "items": [it.to_dict() for it in res.items],
        }
    )


@app.get("/api/glossary")
async def get_glossary():
    return {"glossary": load_glossary()}


@app.post("/api/glossary")
async def update_glossary(payload: Dict[str, Dict[str, str]]):
    glossary = payload.get("glossary")
    if not isinstance(glossary, dict):
        raise HTTPException(status_code=400, detail="Invalid glossary payload")
    save_glossary(glossary)
    _pipeline.translator.reload_glossary()
    return {"ok": True, "count": len(load_glossary())}


@app.post("/api/settings")
async def update_settings_api(payload: dict):
    global _settings
    merged = _settings.to_dict()
    merged.update(payload)
    _settings = _settings.from_dict(merged)
    save_settings(_settings)
    _pipeline.update_settings(_settings)
    return {"ok": True, "settings": _settings.to_dict()}
