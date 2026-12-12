"""Comprehensive verification suite: Animal Crossing screenshot, all 7 languages, Desktop UI, Web API."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import List, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.config import AppSettings
from core.pipeline import TranslationPipeline, render_annotated_preview


def _find_font(candidates: List[str], size: int) -> ImageFont.FreeTypeFont:
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _make_game_dialog_image(title: str, lines: List[str], font_candidates: List[str]) -> np.ndarray:
    """Create a realistic Switch-style game dialogue screen for multilingual OCR verification."""
    w, h = 1100, 420
    img = Image.new("RGB", (w, h), (38, 52, 74))
    draw = ImageDraw.Draw(img)

    # Top title banner
    draw.rounded_rectangle([180, 24, 920, 96], radius=12, fill=(248, 250, 252), outline=(148, 163, 184), width=3)
    title_font = _find_font(font_candidates, 36)
    draw.text((215, 38), title, font=title_font, fill=(22, 101, 52))

    # Speech bubble
    draw.rounded_rectangle([120, 150, 980, 340], radius=36, fill=(252, 248, 232), outline=(217, 198, 156), width=4)
    body_font = _find_font(font_candidates, 34)
    y = 188
    for ln in lines:
        draw.text((168, y), ln, font=body_font, fill=(72, 56, 42))
        y += 56

    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def main() -> int:
    out_dir = Path(
        r"C:\Users\23186\.gemini\antigravity\brain\ad8f3dc2-bfc1-431f-8d05-d015e3d67ce1\scratch\verify_outputs"
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = AppSettings()
    pipeline = TranslationPipeline(settings)

    # 1. Test real uploaded Animal Crossing screenshot across smart, below, beside modes
    acnh_path = r"C:/Users/23186/.gemini/antigravity/brain/ad8f3dc2-bfc1-431f-8d05-d015e3d67ce1/.user_uploaded/media_1797085279678_699005b3.jpg"
    acnh_img = cv2.imread(acnh_path)
    assert acnh_img is not None, "Failed to load Animal Crossing test image"

    print("=== [1] Real Switch Screenshot (Animal Crossing) ===")
    for mode in ("smart", "below", "beside"):
        res = pipeline.process_image(acnh_img, source_lang="auto_ja_en", placement_mode=mode)
        print(f"Mode={mode:6s} | items={len(res.items)} | ocr={res.ocr_ms:.0f}ms | tr={res.translate_ms:.0f}ms | engine={res.engine_used}")
        for it in res.items:
            print(f"    [{it.anchor:6s}] {it.source_text}  =>  {it.translated_text}")
        assert len(res.items) >= 5, f"Expected >=5 items in mode={mode}"
        preview = render_annotated_preview(acnh_img, res, show_source_box=(mode == "smart"))
        cv2.imwrite(str(out_dir / f"acnh_{mode}.png"), preview)

    # 2. Test ALL 7 required languages (also pre-downloads all ONNX models to D drive!)
    print("\n=== [2] 7 Mainstream Languages End-to-End Verification ===")
    latin_fonts = [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    jp_fonts = [r"C:\Windows\Fonts\msgothic.ttc", r"C:\Windows\Fonts\msyh.ttc"]
    ko_fonts = [r"C:\Windows\Fonts\malgun.ttf", r"C:\Windows\Fonts\msyh.ttc"]

    lang_cases: List[Tuple[str, str, List[str], List[str]]] = [
        ("ja", "どうぶつの森 案内所", ["ようこそ無人島へ！", "今日はいい天気ですね。"], jp_fonts),
        ("en", "Hero Adventure Menu", ["Press Start to begin your journey.", "Save your progress at any camp."], latin_fonts),
        ("es", "Menú Principal del Juego", ["¡Bienvenido a la isla desierta!", "¿Deseas guardar tu partida ahora?"], latin_fonts),
        ("ru", "Главное меню игры", ["Добро пожаловать на остров!", "Сохранить текущий прогресс?"], latin_fonts),
        ("ko", "무인도 이주 안내소", ["안녕하세요! 무인도에 오신 것을 환영합니다.", "게임을 저장하시겠습니까?"], ko_fonts),
        ("pt", "Menu Principal da Aventura", ["Bem-vindo à ilha deserta!", "Deseja salvar o seu progresso agora?"], latin_fonts),
        ("fr", "Menu Principal du Jeu", ["Bienvenue sur l'île déserte !", "Voulez-vous sauvegarder la partie ?"], latin_fonts),
    ]

    for lang_code, title, lines, fonts in lang_cases:
        synth = _make_game_dialog_image(title, lines, fonts)
        res = pipeline.process_image(synth, source_lang=lang_code, placement_mode="smart")
        print(f"\n[{lang_code.upper()}] items={len(res.items)} | ocr={res.ocr_ms:.0f}ms | tr={res.translate_ms:.0f}ms | engine={res.engine_used}")
        for it in res.items:
            print(f"    [{it.anchor:6s}] {it.source_text}  =>  {it.translated_text}")
        assert len(res.items) >= 2, f"Language {lang_code} failed to detect expected text blocks!"
        # Verify Simplified Chinese characters are actually present in translation output
        combined_zh = "".join(it.translated_text for it in res.items)
        has_cn = any("\u4e00" <= ch <= "\u9fff" for ch in combined_zh)
        assert has_cn, f"Language {lang_code} did not produce Chinese translation: {combined_zh!r}"
        cv2.imwrite(str(out_dir / f"lang_{lang_code}.png"), render_annotated_preview(synth, res, show_source_box=True))

    # 3. Verify Win32 & PyQt6 Overlay instantiation + capture exclusion
    print("\n=== [3] Desktop Overlay & Win32 Verification ===")
    from PyQt6.QtWidgets import QApplication
    from ui.control_bar import FloatingControlBar
    from ui.overlay_window import TranslationOverlayWindow
    from ui.win32_utils import enable_per_monitor_dpi_awareness, list_visible_windows, set_exclude_from_capture

    enable_per_monitor_dpi_awareness()
    qapp = QApplication.instance() or QApplication([])
    overlay = TranslationOverlayWindow(settings)
    bar = FloatingControlBar(settings)
    overlay.show()
    bar.show()
    qapp.processEvents()
    ok_affinity = set_exclude_from_capture(int(overlay.winId()), True)
    wins = list_visible_windows()
    print(f"Overlay HWND={int(overlay.winId())} | WDA_EXCLUDEFROMCAPTURE={ok_affinity} | Visible windows={len(wins)}")
    assert ok_affinity, "SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) returned False"
    overlay.close()
    bar.close()

    # 4. Verify FastAPI Web Server endpoint directly via httpx ASGI transport
    print("\n=== [4] Web API Endpoint Verification ===")
    import asyncio
    import httpx
    from web.server import app as fastapi_app

    async def _check_web():
        transport = httpx.ASGITransport(app=fastapi_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_index = await client.get("/")
            assert r_index.status_code == 200 and "Switch 实时屏幕翻译" in r_index.text
            assert "floatingOrb" in r_index.text and "glassPopover" in r_index.text
            r_meta = await client.get("/api/meta")
            assert r_meta.status_code == 200
            meta = r_meta.json()
            assert len(meta["languages"]) >= 7
            assert len(meta.get("glass_themes", [])) >= 3
            with open(acnh_path, "rb") as f:
                r_tr = await client.post(
                    "/api/translate-frame",
                    files={"file": ("acnh.jpg", f, "image/jpeg")},
                    data={"source_lang": "auto_ja_en", "placement_mode": "smart"},
                )
            assert r_tr.status_code == 200
            payload = r_tr.json()
            print(f"Web /api/translate-frame OK | items={len(payload['items'])} | total_ms={payload['total_ms']}ms")
            assert len(payload["items"]) >= 5
            assert "bg_luminance" in payload["items"][0]

    asyncio.run(_check_web())

    print("\nALL VERIFICATIONS PASSED SUCCESSFULLY!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
