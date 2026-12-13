"""End-to-end OCR -> Translation -> Positioned Layout pipeline."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from core.config import LANGUAGE_PROFILES, AppSettings
from core.layout import PlacedTranslation, TextBlock, compute_layout
from core.ocr_engine import MultiLangOCREngine
from core.translator import TranslatorService, is_redundant_translation


@dataclass
class FrameResult:
    items: List[PlacedTranslation] = field(default_factory=list)
    origin_x: int = 0
    origin_y: int = 0
    canvas_w: int = 0
    canvas_h: int = 0
    ocr_ms: float = 0.0
    translate_ms: float = 0.0
    total_ms: float = 0.0
    engine_used: str = ""
    error: str = ""


class TranslationPipeline:
    """Shared synchronous processing pipeline used by both Desktop Overlay and Web Server."""

    def __init__(self, settings: Optional[AppSettings] = None) -> None:
        self.settings = settings or AppSettings()
        self.ocr = MultiLangOCREngine()
        self.translator = TranslatorService(self.settings)

    def update_settings(self, settings: AppSettings) -> None:
        self.settings = settings
        self.translator.update_settings(settings)

    def process_image(
        self,
        image_bgr: np.ndarray,
        origin_x: int = 0,
        origin_y: int = 0,
        source_lang: Optional[str] = None,
        placement_mode: Optional[str] = None,
    ) -> FrameResult:
        t0 = time.perf_counter()
        h, w = image_bgr.shape[:2]
        lang = source_lang or self.settings.source_lang
        place = placement_mode or self.settings.placement_mode

        t_ocr0 = time.perf_counter()
        ocr_blocks = self.ocr.recognize(
            image_bgr,
            profile_code=lang,
            min_confidence=self.settings.min_confidence,
            filter_furigana=self.settings.filter_furigana,
            merge_paragraphs=self.settings.merge_paragraphs,
            speed_mode=self.settings.speed_mode,
        )
        ocr_ms = (time.perf_counter() - t_ocr0) * 1000.0

        if not ocr_blocks:
            return FrameResult(
                items=[],
                origin_x=origin_x,
                origin_y=origin_y,
                canvas_w=w,
                canvas_h=h,
                ocr_ms=ocr_ms,
                translate_ms=0.0,
                total_ms=(time.perf_counter() - t0) * 1000.0,
                engine_used=self.translator.last_engine_used,
                error=self.translator.last_error,
            )

        t_tr0 = time.perf_counter()
        profile = LANGUAGE_PROFILES.get(lang, LANGUAGE_PROFILES["auto_ja_en"])
        src_texts = [blk.text for blk in ocr_blocks]
        translated_texts = self.translator.translate_batch(src_texts, profile.code)
        translate_ms = (time.perf_counter() - t_tr0) * 1000.0

        text_blocks: List[TextBlock] = []
        for blk, zh in zip(ocr_blocks, translated_texts):
            if not zh.strip():
                continue
            if is_redundant_translation(blk.text, zh):
                continue
            text_blocks.append(
                TextBlock(
                    source_text=blk.text,
                    translated_text=zh,
                    rect=blk.rect,
                    line_height=blk.line_height,
                    confidence=blk.confidence,
                    detected_lang=blk.detected_lang,
                    bg_rgb=blk.bg_rgb,
                    bg_luminance=blk.bg_luminance,
                )
            )

        placed = compute_layout(
            text_blocks,
            canvas_w=w,
            canvas_h=h,
            placement_mode=place,
            font_scale=self.settings.font_scale,
            min_font_size=self.settings.min_font_size,
            max_font_size=self.settings.max_font_size,
        )

        # Sample exact luminance directly underneath each placed badge for adaptive iOS Liquid Glass
        for item in placed:
            bx, by, bw, bh = item.badge_rect.to_int_tuple()
            x1, y1 = max(0, bx), max(0, by)
            x2, y2 = min(w, bx + bw), min(h, by + bh)
            if x2 > x1 and y2 > y1:
                patch = image_bgr[y1:y2, x1:x2]
                b_m, g_m, r_m = np.mean(patch, axis=(0, 1))
                item.bg_rgb = (int(r_m), int(g_m), int(b_m))
                item.bg_luminance = float(0.299 * r_m + 0.587 * g_m + 0.114 * b_m)

        return FrameResult(
            items=placed,
            origin_x=origin_x,
            origin_y=origin_y,
            canvas_w=w,
            canvas_h=h,
            ocr_ms=ocr_ms,
            translate_ms=translate_ms,
            total_ms=(time.perf_counter() - t0) * 1000.0,
            engine_used=self.translator.last_engine_used,
            error=self.translator.last_error,
        )


def _load_cn_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def render_annotated_preview(
    image_bgr: np.ndarray,
    result: FrameResult,
    show_source_box: bool = False,
    bg_opacity: float = 0.72,
    glass_theme: str = "adaptive",
) -> np.ndarray:
    """Render iOS Liquid Glass positioned Simplified Chinese badges onto a copy of image_bgr."""
    rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    base = Image.fromarray(rgb).convert("RGBA")
    blurred = base.filter(ImageFilter.GaussianBlur(radius=14))
    w_img, h_img = base.size

    out = base.copy()
    alpha = int(max(95, min(235, round(bg_opacity * 255))))

    for item in result.items:
        sx, sy, sw, sh = item.source_rect.to_int_tuple()
        bx, by, bw, bh = item.badge_rect.to_int_tuple()
        radius = max(10, min(16, bh // 3))

        # Sample actual background luminance under the badge for harmonious iOS adaptive glass
        x1, y1 = max(0, bx), max(0, by)
        x2, y2 = min(w_img, bx + bw), min(h_img, by + bh)
        if x2 > x1 and y2 > y1:
            patch = rgb[y1:y2, x1:x2]
            badge_lum = float(np.mean(0.299 * patch[:, :, 0] + 0.587 * patch[:, :, 1] + 0.114 * patch[:, :, 2]))
        else:
            badge_lum = item.bg_luminance

        use_light_glass = (glass_theme == "light") or (glass_theme == "adaptive" and badge_lum >= 145.0)

        # 1. Soft ambient drop shadow
        shadow_layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow_layer)
        sd.rounded_rectangle(
            [bx, by + 3, bx + bw, by + bh + 4],
            radius=radius,
            fill=(15, 23, 42, 42 if use_light_glass else 95),
        )
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=5))
        out = Image.alpha_composite(out, shadow_layer)

        # 2. Frosted blurred backdrop clipped to pill mask
        mask = Image.new("L", base.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([bx, by, bx + bw, by + bh], radius=radius, fill=255)
        out = Image.composite(blurred, out, mask)

        # 3. Translucent liquid glass tint + specular hairline border + crisp text
        glass = Image.new("RGBA", base.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glass)

        if show_source_box and item.anchor != "overlay":
            gd.rounded_rectangle(
                [sx - 2, sy - 2, sx + sw + 2, sy + sh + 2],
                radius=6,
                outline=(255, 255, 255, 165) if not use_light_glass else (59, 130, 246, 115),
                width=2,
            )

        if use_light_glass:
            fill_col = (255, 255, 255, int(min(220, alpha * 0.88)))
            border_col = (255, 255, 255, 225)
            sheen_col = (255, 255, 255, 95)
            text_col = (29, 29, 31, 255)  # Apple SF dark charcoal
        else:
            fill_col = (20, 24, 34, int(min(205, alpha * 0.84)))
            border_col = (255, 255, 255, 88)
            sheen_col = (255, 255, 255, 36)
            text_col = (255, 255, 255, 252)

        gd.rounded_rectangle([bx, by, bx + bw, by + bh], radius=radius, fill=fill_col, outline=border_col, width=1)
        # Subtle top specular liquid-glass highlight sheen
        sheen_h = max(4, bh // 3)
        gd.rounded_rectangle([bx + 2, by + 1, bx + bw - 2, by + sheen_h], radius=max(4, radius - 2), fill=sheen_col)

        font = _load_cn_font(item.font_size)
        line_h = int(round(item.font_size * 1.28))
        total_text_h = len(item.wrapped_lines) * line_h
        ty = by + max(2, (bh - total_text_h) // 2)
        for line in item.wrapped_lines:
            bbox = gd.textbbox((0, 0), line, font=font)
            lw = bbox[2] - bbox[0]
            tx = bx + max(4, (bw - lw) // 2)
            if not use_light_glass:
                gd.text((tx, ty + 1), line, font=font, fill=(0, 0, 0, 120))
            gd.text((tx, ty), line, font=font, fill=text_col)
            ty += line_h

        out = Image.alpha_composite(out, glass)

    return cv2.cvtColor(np.array(out.convert("RGB")), cv2.COLOR_RGB2BGR)
