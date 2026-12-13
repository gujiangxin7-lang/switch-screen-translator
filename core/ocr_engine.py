"""Multi-language RapidOCR engine with furigana filtering and game-aware paragraph grouping."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from rapidocr import EngineType, LangDet, LangRec, ModelType, OCRVersion, RapidOCR

from core.config import LANGUAGE_PROFILES
from core.layout import Rect
from core.translator import detect_script_lang, should_skip_translation


@dataclass
class RawOCRLine:
    text: str
    rect: Rect
    score: float
    script_lang: str
    bg_color: Tuple[float, float, float]


@dataclass
class OCRBlock:
    text: str
    rect: Rect
    line_height: float
    confidence: float
    detected_lang: str
    bg_rgb: Tuple[int, int, int] = (240, 240, 240)
    bg_luminance: float = 240.0


# Strip stray icon artifacts (like green leaf logo misread as 'ø'/'ð'/'α') before CJK/Kana
_RE_LEADING_ICON_ARTIFACT = re.compile(
    r"^[øðαβ©®°•●○■□◆◇★☆▲△▶▷▼▽◀◁♪♫†‡§¶¤£¥€¢]+\s*(?=[\u3040-\u30FF\u4E00-\u9FFF])"
)


def _clean_ocr_text(text: str) -> str:
    t = str(text).strip()
    t = _RE_LEADING_ICON_ARTIFACT.sub("", t)
    return t.strip()


def _sample_border_bg_color(image_bgr: np.ndarray, rect: Rect) -> Tuple[float, float, float]:
    """Sample median RGB color along the thin outer rim of a text box to distinguish nameplates vs dialogue."""
    h, w = image_bgr.shape[:2]
    x1 = max(0, int(rect.left) - 4)
    y1 = max(0, int(rect.top) - 4)
    x2 = min(w, int(rect.right) + 4)
    y2 = min(h, int(rect.bottom) + 4)
    if x2 - x1 < 4 or y2 - y1 < 4:
        return (128.0, 128.0, 128.0)

    patch = image_bgr[y1:y2, x1:x2]
    top_strip = patch[:2, :, :].reshape(-1, 3)
    bot_strip = patch[-2:, :, :].reshape(-1, 3)
    left_strip = patch[:, :2, :].reshape(-1, 3)
    right_strip = patch[:, -2:, :].reshape(-1, 3)
    rim = np.concatenate([top_strip, bot_strip, left_strip, right_strip], axis=0)
    med = np.median(rim, axis=0)
    return (float(med[0]), float(med[1]), float(med[2]))


def _color_dist(c1: Tuple[float, float, float], c2: Tuple[float, float, float]) -> float:
    return ((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2) ** 0.5


def _filter_furigana(lines: List[RawOCRLine]) -> List[RawOCRLine]:
    """Drop tiny ruby/furigana boxes sitting right above a larger Japanese text line."""
    if len(lines) <= 1:
        return lines

    keep: List[RawOCRLine] = []
    for i, item in enumerate(lines):
        is_furigana = False
        if len(item.text.strip()) <= 5:
            for j, other in enumerate(lines):
                if i == j:
                    continue
                if item.rect.h < other.rect.h * 0.48:
                    # Horizontally inside or strongly overlapping the larger line
                    ov_x = min(item.rect.right, other.rect.right) - max(item.rect.left, other.rect.left)
                    if ov_x > item.rect.w * 0.5:
                        gap_above = other.rect.top - item.rect.bottom
                        if -item.rect.h * 0.5 <= gap_above <= other.rect.h * 0.65:
                            is_furigana = True
                            break
        if not is_furigana:
            keep.append(item)
    return keep


def _group_lines_into_blocks(
    lines: List[RawOCRLine],
    merge_paragraphs: bool = True,
) -> List[OCRBlock]:
    """Merge multi-line dialogue sentences while keeping distinct badges/headers separate."""
    if not lines:
        return []

    ordered = sorted(lines, key=lambda ln: (ln.rect.top, ln.rect.left))

    if not merge_paragraphs:
        out_single: List[OCRBlock] = []
        for ln in ordered:
            b, g, r = ln.bg_color
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            out_single.append(
                OCRBlock(
                    text=ln.text,
                    rect=ln.rect,
                    line_height=ln.rect.h,
                    confidence=ln.score,
                    detected_lang=ln.script_lang,
                    bg_rgb=(int(r), int(g), int(b)),
                    bg_luminance=float(lum),
                )
            )
        return out_single

    # Step 1: Cluster boxes into horizontal rows first, then sort strictly left-to-right!
    # This fixes multi-word Latin/Cyrillic/Korean lines where words have slightly different y-top
    # or lowercase words ("to", "de", "la", "на") have smaller bounding box heights than capitals.
    rows: List[List[RawOCRLine]] = []
    for ln in sorted(ordered, key=lambda x: x.rect.cy):
        placed = False
        for row in rows:
            # Compare against the vertical span of the current row
            row_top = min(r.rect.top for r in row)
            row_bot = max(r.rect.bottom for r in row)
            row_h = max(r.rect.h for r in row)
            row_cy = (row_top + row_bot) * 0.5
            ov_y = min(row_bot, ln.rect.bottom) - max(row_top, ln.rect.top)
            min_h = min(row_h, ln.rect.h)
            if ov_y >= min_h * 0.45 or abs(ln.rect.cy - row_cy) <= max(row_h, ln.rect.h) * 0.45:
                row.append(ln)
                placed = True
                break
        if not placed:
            rows.append([ln])

    merged_lines: List[RawOCRLine] = []
    for row in rows:
        row.sort(key=lambda x: x.rect.left)
        h_groups: List[List[RawOCRLine]] = []
        for ln in row:
            if not h_groups:
                h_groups.append([ln])
                continue
            grp = h_groups[-1]
            last = grp[-1]
            ref_h = max(x.rect.h for x in grp)
            min_h = min(ref_h, ln.rect.h)
            max_h = max(ref_h, ln.rect.h)

            # Latin/Cyrillic/Korean lowercase words ("to", "a", "de", "на") can be ~0.45x height of capitals
            is_spaced_script = ln.script_lang in ("en", "es", "pt", "fr", "ru", "ko", "auto")
            max_ratio = 2.35 if is_spaced_script else 1.40

            gap_x = ln.rect.left - last.rect.right
            # Same-line word gap threshold (keeps distant columns / Tommy echo separate)
            same_size = max_h <= min_h * 1.25
            if is_spaced_script:
                max_gap = ref_h * 1.45
            else:
                max_gap = min_h * (1.15 if same_size else 0.55)

            can_merge = (
                max_h <= min_h * max_ratio
                and -ref_h * 0.8 <= gap_x <= max_gap
                and last.script_lang == ln.script_lang
                and _color_dist(last.bg_color, ln.bg_color) < 55.0
            )
            if can_merge:
                grp.append(ln)
            else:
                h_groups.append([ln])

        for grp in h_groups:
            sep = "" if grp[0].script_lang == "ja" else " "
            text = sep.join(x.text.strip() for x in grp)
            x1 = min(x.rect.left for x in grp)
            y1 = min(x.rect.top for x in grp)
            x2 = max(x.rect.right for x in grp)
            y2 = max(x.rect.bottom for x in grp)
            avg_score = sum(x.score for x in grp) / len(grp)
            merged_lines.append(
                RawOCRLine(
                    text=text,
                    rect=Rect(x1, y1, x2 - x1, y2 - y1),
                    score=avg_score,
                    script_lang=grp[0].script_lang,
                    bg_color=grp[0].bg_color,
                )
            )

    # Step 2: Merge stacked vertical dialogue lines belonging to the same box/paragraph
    merged_lines.sort(key=lambda x: (x.rect.top, x.rect.left))
    v_groups: List[List[RawOCRLine]] = []

    for ln in merged_lines:
        attached = False
        for grp in v_groups:
            prev = grp[-1]
            if prev.script_lang != ln.script_lang:
                continue
            min_h = min(prev.rect.h, ln.rect.h)
            max_h = max(prev.rect.h, ln.rect.h)
            if max_h > min_h * 1.45:
                continue
            gap_y = ln.rect.top - prev.rect.bottom
            if not (-min_h * 0.2 <= gap_y <= max_h * 0.65):
                continue

            # Must share horizontal alignment (left-aligned or centered or overlapping)
            left_diff = abs(ln.rect.left - prev.rect.left)
            center_diff = abs(ln.rect.cx - prev.rect.cx)
            ov_x = min(prev.rect.right, ln.rect.right) - max(prev.rect.left, ln.rect.left)
            min_w = min(prev.rect.w, ln.rect.w)
            aligned = (
                left_diff <= max_h * 1.6
                or center_diff <= max_h * 2.0
                or ov_x >= min_w * 0.5
            )
            if not aligned:
                continue

            # Same visual container check (separates speaker pill from speech bubble)
            if _color_dist(prev.bg_color, ln.bg_color) > 48.0:
                continue

            grp.append(ln)
            attached = True
            break

        if not attached:
            v_groups.append([ln])

    blocks: List[OCRBlock] = []
    for grp in v_groups:
        joiner = "" if grp[0].script_lang == "ja" else " "
        # Preserve sentence spacing cleanly
        parts = [g.text.strip() for g in grp]
        full_text = joiner.join(parts) if grp[0].script_lang == "ja" else " ".join(parts)
        x1 = min(g.rect.left for g in grp)
        y1 = min(g.rect.top for g in grp)
        x2 = max(g.rect.right for g in grp)
        y2 = max(g.rect.bottom for g in grp)
        avg_lh = sum(g.rect.h for g in grp) / len(grp)
        avg_conf = sum(g.score for g in grp) / len(grp)
        b_avg = sum(g.bg_color[0] for g in grp) / len(grp)
        g_avg = sum(g.bg_color[1] for g in grp) / len(grp)
        r_avg = sum(g.bg_color[2] for g in grp) / len(grp)
        lum = 0.299 * r_avg + 0.587 * g_avg + 0.114 * b_avg
        blocks.append(
            OCRBlock(
                text=full_text,
                rect=Rect(x1, y1, x2 - x1, y2 - y1),
                line_height=avg_lh,
                confidence=avg_conf,
                detected_lang=grp[0].script_lang,
                bg_rgb=(int(round(r_avg)), int(round(g_avg)), int(round(b_avg))),
                bg_luminance=float(lum),
            )
        )

    return blocks


class MultiLangOCREngine:
    """Lazy-cached RapidOCR manager with CPU-throttled ONNX sessions and Two-Stage CN-safe Hybrid OCR."""

    SPEED_LIMITS = {
        "fast": (736, 1024),       # (Det.limit_side_len, max_input_dim) — Switch games / large dialogue
        "balanced": (960, 1280),   # Default — Switch + Desktop small text, fast & crisp
        "accurate": (1280, 1600),  # Tiny fonts / dense 4K UI
    }

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._engines: Dict[Tuple[str, str], RapidOCR] = {}
        self._jp_rec_only: Optional[RapidOCR] = None
        # Cap ONNX CPU threads so at least half of CPU cores stay 100% free for Switch game / OBS!
        cpu = os.cpu_count() or 4
        self._ort_threads = max(2, min(4, cpu // 2))

    def _build_params(self, ocr_group: str, speed_mode: str = "balanced") -> dict:
        det_limit, _ = self.SPEED_LIMITS.get(speed_mode, (960, 1280))
        base = {
            "Global.use_cls": False,
            "EngineConfig.onnxruntime.intra_op_num_threads": self._ort_threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.MOBILE,
            "Det.lang_type": LangDet.CH,
            "Det.limit_side_len": det_limit,
            "Det.limit_type": "max",
            "Det.box_thresh": 0.50,
            "Det.unclip_ratio": 1.55,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.model_type": ModelType.MOBILE,
        }
        if ocr_group == "ja_en":
            base["Rec.ocr_version"] = OCRVersion.PPOCRV5
            base["Rec.lang_type"] = LangRec.CH
        elif ocr_group == "ja_only":
            base["Rec.ocr_version"] = OCRVersion.PPOCRV4
            base["Rec.lang_type"] = LangRec.JAPAN
        elif ocr_group == "latin":
            base["Rec.ocr_version"] = OCRVersion.PPOCRV5
            base["Rec.lang_type"] = LangRec.LATIN
        elif ocr_group == "korean":
            base["Rec.ocr_version"] = OCRVersion.PPOCRV5
            base["Rec.lang_type"] = LangRec.KOREAN
        elif ocr_group == "cyrillic":
            base["Rec.ocr_version"] = OCRVersion.PPOCRV5
            base["Rec.lang_type"] = LangRec.ESLAV
        else:
            base["Rec.ocr_version"] = OCRVersion.PPOCRV5
            base["Rec.lang_type"] = LangRec.CH
        return base

    def get_engine(self, profile_code: str, speed_mode: str = "balanced") -> RapidOCR:
        profile = LANGUAGE_PROFILES.get(profile_code, LANGUAGE_PROFILES["auto_ja_en"])
        key = (profile.ocr_group, speed_mode)
        with self._lock:
            if key not in self._engines:
                # Keep at most 2 cached sessions in RAM to stay lightweight
                if len(self._engines) >= 2:
                    oldest_key = next(iter(self._engines))
                    self._engines.pop(oldest_key, None)
                self._engines[key] = RapidOCR(params=self._build_params(profile.ocr_group, speed_mode))
            return self._engines[key]

    def _get_jp_refiner(self) -> RapidOCR:
        """Recognition-only Japanese PP-OCRv4 model used selectively on Katakana / low-conf JA crops."""
        with self._lock:
            if self._jp_rec_only is None:
                self._jp_rec_only = RapidOCR(
                    params={
                        "Global.use_det": False,
                        "Global.use_cls": False,
                        "Global.use_rec": True,
                        "EngineConfig.onnxruntime.intra_op_num_threads": self._ort_threads,
                        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                        "Rec.engine_type": EngineType.ONNXRUNTIME,
                        "Rec.ocr_version": OCRVersion.PPOCRV4,
                        "Rec.model_type": ModelType.MOBILE,
                        "Rec.lang_type": LangRec.JAPAN,
                    }
                )
            return self._jp_rec_only

    def _refine_japanese_crop(self, image_bgr: np.ndarray, rect: Rect, orig_text: str, orig_score: float) -> Tuple[str, float]:
        """Re-read only uncertain/Katakana Japanese crops with specialist japan_PP-OCRv4 (~5ms/box)."""
        h, w = image_bgr.shape[:2]
        x1 = max(0, int(rect.left) - 2)
        y1 = max(0, int(rect.top) - 2)
        x2 = min(w, int(rect.right) + 2)
        y2 = min(h, int(rect.bottom) + 2)
        if x2 - x1 < 8 or y2 - y1 < 8:
            return orig_text, orig_score
        crop = image_bgr[y1:y2, x1:x2]
        try:
            refiner = self._get_jp_refiner()
            r = refiner(crop)
            if r and r.txts and r.scores:
                cand = _clean_ocr_text(r.txts[0])
                sc = float(r.scores[0])
                if cand and sc >= max(0.70, orig_score - 0.12):
                    return cand, sc
        except Exception:
            pass
        return orig_text, orig_score

    def recognize(
        self,
        image_bgr: np.ndarray,
        profile_code: str = "auto_ja_en",
        min_confidence: float = 0.68,
        filter_furigana: bool = True,
        merge_paragraphs: bool = True,
        speed_mode: str = "balanced",
    ) -> List[OCRBlock]:
        """Run OCR on a BGR numpy image and return cleaned, grouped foreign text blocks."""
        if image_bgr is None or image_bgr.size == 0:
            return []

        h, w = image_bgr.shape[:2]
        _, max_input_dim = self.SPEED_LIMITS.get(speed_mode, (960, 1280))
        scale = 1.0
        proc_img = image_bgr
        max_dim = max(h, w)
        if max_dim > max_input_dim:
            scale = max_input_dim / max_dim
            proc_img = cv2.resize(
                image_bgr,
                (int(round(w * scale)), int(round(h * scale))),
                interpolation=cv2.INTER_AREA,
            )

        engine = self.get_engine(profile_code, speed_mode=speed_mode)
        res = engine(proc_img)
        if res is None or not res.txts:
            return []

        inv_scale = 1.0 / scale
        re_kana = re.compile(r"[\u3040-\u309F\u30A0-\u30FF\uFF65-\uFF9F]")
        re_katakana = re.compile(r"[\u30A0-\u30FF\uFF65-\uFF9Fー]")
        re_cjk = re.compile(r"[\u4E00-\u9FFF]")
        re_latin = re.compile(r"[A-Za-z]")

        prelim = []
        screen_has_kana = False
        for box, txt, score in zip(res.boxes, res.txts, res.scores):
            score_f = float(score)
            if score_f < min_confidence:
                continue
            cleaned = _clean_ocr_text(txt)
            if not cleaned:
                continue

            xs = [float(p[0]) * inv_scale for p in box]
            ys = [float(p[1]) * inv_scale for p in box]
            rx, ry = min(xs), min(ys)
            rw, rh = max(xs) - rx, max(ys) - ry
            if rw < 6 or rh < 8:
                continue

            has_kana = bool(re_kana.search(cleaned))
            if has_kana and score_f >= 0.72:
                screen_has_kana = True
            prelim.append((Rect(rx, ry, rw, rh), cleaned, score_f, has_kana))

        raw_lines: List[RawOCRLine] = []
        is_hybrid_ja_en = profile_code in ("auto_ja_en", "ja")

        for rect, cleaned, score_f, has_kana in prelim:
            if is_hybrid_ja_en and re_cjk.search(cleaned) and not has_kana:
                lat_cnt = len(re_latin.findall(cleaned))
                cjk_cnt = len(re_cjk.findall(cleaned))
                if not screen_has_kana and profile_code == "auto_ja_en":
                    if lat_cnt < cjk_cnt * 2:
                        continue
                elif profile_code == "auto_ja_en" and cjk_cnt >= 6 and lat_cnt < 6:
                    continue

            # Selective Stage 2 refinement: ONLY re-read uncertain (<0.94) or Katakana boxes
            # Skips already-perfect 0.97-1.00 Kana lines to save ~40-60ms per frame!
            if is_hybrid_ja_en and has_kana and (score_f < 0.94 or bool(re_katakana.search(cleaned))):
                cleaned, score_f = self._refine_japanese_crop(image_bgr, rect, cleaned, score_f)

            eff_lang = detect_script_lang(cleaned, profile_code)
            bg_col = _sample_border_bg_color(image_bgr, rect)
            raw_lines.append(
                RawOCRLine(
                    text=cleaned,
                    rect=rect,
                    score=score_f,
                    script_lang=eff_lang,
                    bg_color=bg_col,
                )
            )

        if filter_furigana and is_hybrid_ja_en:
            raw_lines = _filter_furigana(raw_lines)

        grouped = _group_lines_into_blocks(raw_lines, merge_paragraphs=merge_paragraphs)
        return [blk for blk in grouped if not should_skip_translation(blk.text, profile_code)]
