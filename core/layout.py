"""Smart collision-aware translation badge placement engine."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Sequence, Tuple


@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def left(self) -> float:
        return self.x

    @property
    def top(self) -> float:
        return self.y

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w * 0.5

    @property
    def cy(self) -> float:
        return self.y + self.h * 0.5

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)

    def intersection_area(self, other: "Rect") -> float:
        ix1 = max(self.left, other.left)
        iy1 = max(self.top, other.top)
        ix2 = min(self.right, other.right)
        iy2 = min(self.bottom, other.bottom)
        if ix2 <= ix1 or iy2 <= iy1:
            return 0.0
        return (ix2 - ix1) * (iy2 - iy1)

    def expanded(self, pad: float) -> "Rect":
        return Rect(self.x - pad, self.y - pad, self.w + 2 * pad, self.h + 2 * pad)

    def to_int_tuple(self) -> Tuple[int, int, int, int]:
        return (int(round(self.x)), int(round(self.y)), int(round(self.w)), int(round(self.h)))


@dataclass
class TextBlock:
    """Detected & grouped source text block with its Simplified Chinese translation."""

    source_text: str
    translated_text: str
    rect: Rect
    line_height: float
    confidence: float = 1.0
    detected_lang: str = "auto"
    bg_rgb: Tuple[int, int, int] = (240, 240, 240)
    bg_luminance: float = 240.0


@dataclass
class PlacedTranslation:
    """Positioned translation badge ready for Desktop Overlay or Web Canvas rendering."""

    source_text: str
    translated_text: str
    source_rect: Rect
    badge_rect: Rect
    font_size: int
    wrapped_lines: List[str]
    anchor: str  # "below", "right", "left", "above", "overlay"
    detected_lang: str = "auto"
    bg_rgb: Tuple[int, int, int] = (240, 240, 240)
    bg_luminance: float = 240.0

    def to_dict(self) -> dict:
        sx, sy, sw, sh = self.source_rect.to_int_tuple()
        bx, by, bw, bh = self.badge_rect.to_int_tuple()
        return {
            "source_text": self.source_text,
            "translated_text": self.translated_text,
            "source_rect": {"x": sx, "y": sy, "w": sw, "h": sh},
            "badge_rect": {"x": bx, "y": by, "w": bw, "h": bh},
            "font_size": self.font_size,
            "wrapped_lines": self.wrapped_lines,
            "anchor": self.anchor,
            "detected_lang": self.detected_lang,
            "bg_rgb": list(self.bg_rgb),
            "bg_luminance": round(self.bg_luminance, 1),
        }


def _char_width_units(ch: str) -> float:
    code = ord(ch)
    if code < 128:
        if ch in "ilI1.,:;'|! ":
            return 0.36
        if ch in "mwMW@#%&":
            return 0.78
        return 0.56
    # Full-width CJK / punctuation
    return 1.02


def _measure_text_px(text: str, font_size: int) -> float:
    return sum(_char_width_units(ch) for ch in text) * font_size


def wrap_chinese_text(text: str, font_size: int, max_width_px: float) -> Tuple[List[str], float]:
    """Wrap Simplified Chinese / mixed text cleanly within max_width_px."""
    max_width_px = max(max_width_px, font_size * 4.0)
    lines: List[str] = []
    max_used = 0.0

    for raw_para in text.splitlines() or [text]:
        para = raw_para.strip()
        if not para:
            continue
        cur = ""
        cur_w = 0.0
        for ch in para:
            cw = _char_width_units(ch) * font_size
            # Avoid starting a new line with a lone trailing punctuation mark
            is_trailing_punct = ch in "。，！？；：、.!?,;:）)]】》」"
            if cur and (cur_w + cw > max_width_px) and not is_trailing_punct:
                lines.append(cur.rstrip())
                max_used = max(max_used, cur_w)
                cur = ch.lstrip()
                cur_w = _measure_text_px(cur, font_size)
            else:
                cur += ch
                cur_w += cw
        if cur:
            lines.append(cur.rstrip())
            max_used = max(max_used, cur_w)

    if not lines:
        lines = [text]
        max_used = _measure_text_px(text, font_size)

    return lines, max_used


def _clamp_rect(r: Rect, canvas_w: float, canvas_h: float, margin: float = 6.0) -> Rect:
    w = min(r.w, max(40.0, canvas_w - 2 * margin))
    h = min(r.h, max(24.0, canvas_h - 2 * margin))
    x = min(max(r.x, margin), max(margin, canvas_w - margin - w))
    y = min(max(r.y, margin), max(margin, canvas_h - margin - h))
    return Rect(x, y, w, h)


def compute_layout(
    blocks: Sequence[TextBlock],
    canvas_w: int,
    canvas_h: int,
    placement_mode: str = "smart",
    font_scale: float = 1.0,
    min_font_size: int = 13,
    max_font_size: int = 28,
) -> List[PlacedTranslation]:
    """Compute crisp, non-overlapping positions for every translated text block."""
    if not blocks:
        return []

    # Sort top-to-bottom, then left-to-right for deterministic placement
    ordered = sorted(blocks, key=lambda b: (round(b.rect.top / 20.0), b.rect.left))
    all_source_rects = [b.rect for b in ordered]
    placed_badges: List[Rect] = []
    results: List[PlacedTranslation] = []

    margin = 6.0
    gap = 6.0

    for idx, blk in enumerate(ordered):
        src = blk.rect
        raw_fs = blk.line_height * 0.66 * font_scale
        font_size = int(round(max(min_font_size, min(max_font_size, raw_fs))))

        pad_x = max(8.0, font_size * 0.48)
        pad_y = max(4.0, font_size * 0.22)
        line_h = font_size * 1.28

        # Choose sensible wrapping width based on source block width and canvas size
        if placement_mode == "beside":
            avail_right = canvas_w - src.right - gap - margin
            avail_left = src.left - gap - margin
            max_text_w = max(140.0, min(canvas_w * 0.42, max(avail_right, avail_left, src.w * 1.15) - 2 * pad_x))
        elif placement_mode == "overlay":
            max_text_w = max(src.w, font_size * 6.0)
        else:
            # Prefer wrapping roughly within the source text block width (plus comfortable breathing room)
            max_text_w = max(src.w * 1.15, font_size * 10.0)
            max_text_w = min(max_text_w, canvas_w * 0.62)

        wrapped_lines, text_w = wrap_chinese_text(blk.translated_text, font_size, max_text_w)
        bw = min(canvas_w - 2 * margin, text_w + 2 * pad_x)
        bh = len(wrapped_lines) * line_h + 2 * pad_y

        if placement_mode == "overlay":
            cand = Rect(src.cx - bw * 0.5, src.cy - bh * 0.5, bw, bh)
            chosen_rect = _clamp_rect(cand, canvas_w, canvas_h, margin)
            placed_badges.append(chosen_rect)
            results.append(
                PlacedTranslation(
                    source_text=blk.source_text,
                    translated_text=blk.translated_text,
                    source_rect=src,
                    badge_rect=chosen_rect,
                    font_size=font_size,
                    wrapped_lines=wrapped_lines,
                    anchor="overlay",
                    detected_lang=blk.detected_lang,
                    bg_rgb=blk.bg_rgb,
                    bg_luminance=blk.bg_luminance,
                )
            )
            continue

        # Candidate anchor rectangles
        cand_below = Rect(src.left, src.bottom + gap, bw, bh)
        cand_below_center = Rect(src.cx - bw * 0.5, src.bottom + gap, bw, bh)
        cand_right = Rect(src.right + gap, src.cy - bh * 0.5, bw, bh)
        cand_left = Rect(src.left - bw - gap, src.cy - bh * 0.5, bw, bh)
        cand_above = Rect(src.left, src.top - bh - gap, bw, bh)

        if placement_mode == "below":
            candidates = [
                ("below", cand_below, 0.0),
                ("below", cand_below_center, 0.4),
                ("above", cand_above, 4.0),
                ("right", cand_right, 5.0),
                ("left", cand_left, 6.0),
            ]
        elif placement_mode == "beside":
            candidates = [
                ("right", cand_right, 0.0),
                ("left", cand_left, 1.2),
                ("below", cand_below, 3.0),
                ("above", cand_above, 4.5),
            ]
        else:
            # "smart": tightly below by default, gracefully moves beside/above if below blocks other text
            candidates = [
                ("below", cand_below, 0.0),
                ("right", cand_right, 0.6),
                ("left", cand_left, 1.4),
                ("above", cand_above, 1.8),
                ("below", cand_below_center, 2.2),
            ]

        best_score = float("inf")
        best_rect = _clamp_rect(cand_below, canvas_w, canvas_h, margin)
        best_anchor = "below"

        for anchor_name, raw_cand, base_bias in candidates:
            # Measure how much the raw candidate would stick outside the screen before clamping
            out_x = max(0.0, margin - raw_cand.left) + max(0.0, raw_cand.right - (canvas_w - margin))
            out_y = max(0.0, margin - raw_cand.top) + max(0.0, raw_cand.bottom - (canvas_h - margin))
            oob_penalty = (out_x + out_y) * 0.08

            cand = _clamp_rect(raw_cand, canvas_w, canvas_h, margin)
            cand_area = max(1.0, cand.area)

            # Heavy penalty for covering its own source text (especially after clamping)
            self_overlap = cand.intersection_area(src) / cand_area
            self_penalty = self_overlap * 40.0

            # Penalty for covering other foreign text blocks
            other_src_overlap = 0.0
            for j, other_src in enumerate(all_source_rects):
                if j == idx:
                    continue
                other_src_overlap += cand.intersection_area(other_src) / cand_area
            other_src_penalty = other_src_overlap * 18.0 if placement_mode == "smart" else other_src_overlap * 4.0

            # Heavy penalty for overlapping already-placed Chinese badges
            badge_overlap = 0.0
            for prev in placed_badges:
                badge_overlap += cand.intersection_area(prev.expanded(2.0)) / cand_area
            badge_penalty = badge_overlap * 60.0

            # Distance penalty to keep badge tightly coupled to its foreign text
            dx = max(0.0, max(src.left - cand.right, cand.left - src.right))
            dy = max(0.0, max(src.top - cand.bottom, cand.top - src.bottom))
            dist_penalty = math.hypot(dx, dy) * 0.015

            total_score = base_bias + oob_penalty + self_penalty + other_src_penalty + badge_penalty + dist_penalty
            if total_score < best_score:
                best_score = total_score
                best_rect = cand
                best_anchor = anchor_name

        # Final deterministic de-overlap nudge against existing badges if needed
        for _ in range(5):
            collided = None
            for prev in placed_badges:
                if best_rect.intersection_area(prev.expanded(2.0)) > 4.0:
                    collided = prev
                    break
            if collided is None:
                break
            # Try nudging down just below the colliding badge
            nudged_down = _clamp_rect(
                Rect(best_rect.x, collided.bottom + 4.0, best_rect.w, best_rect.h),
                canvas_w,
                canvas_h,
                margin,
            )
            if nudged_down.intersection_area(collided.expanded(1.0)) < best_rect.intersection_area(collided.expanded(1.0)):
                best_rect = nudged_down
            else:
                # Try nudging right
                nudged_right = _clamp_rect(
                    Rect(collided.right + 6.0, best_rect.y, best_rect.w, best_rect.h),
                    canvas_w,
                    canvas_h,
                    margin,
                )
                if nudged_right.intersection_area(collided.expanded(1.0)) < best_rect.intersection_area(collided.expanded(1.0)):
                    best_rect = nudged_right
                else:
                    break

        placed_badges.append(best_rect)
        results.append(
            PlacedTranslation(
                source_text=blk.source_text,
                translated_text=blk.translated_text,
                source_rect=src,
                badge_rect=best_rect,
                font_size=font_size,
                wrapped_lines=wrapped_lines,
                anchor=best_anchor,
                detected_lang=blk.detected_lang,
                bg_rgb=blk.bg_rgb,
                bg_luminance=blk.bg_luminance,
            )
        )

    return results
