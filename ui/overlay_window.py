"""Transparent click-through Windows overlay rendering iOS Liquid Glass Simplified Chinese badges."""

from __future__ import annotations

from typing import Optional, Tuple

from PyQt6.QtCore import QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from core.config import AppSettings
from core.pipeline import FrameResult
from ui.win32_utils import configure_overlay_hwnd, set_exclude_from_capture


def physical_rect_to_logical(px: int, py: int, pw: int, ph: int) -> QRect:
    """Convert a physical screen rectangle (mss/Win32 pixels) into Qt logical QRect."""
    screens = QGuiApplication.screens()
    chosen = QGuiApplication.primaryScreen()
    cx = px + pw * 0.5
    cy = py + ph * 0.5
    for s in screens:
        dpr = s.devicePixelRatio()
        sg = s.geometry()
        s_px = sg.x() * dpr
        s_py = sg.y() * dpr
        s_pw = sg.width() * dpr
        s_ph = sg.height() * dpr
        if s_px <= cx <= s_px + s_pw and s_py <= cy <= s_py + s_ph:
            chosen = s
            break
    dpr = chosen.devicePixelRatio() if chosen else 1.0
    lx = int(round(px / dpr))
    ly = int(round(py / dpr))
    lw = max(1, int(round(pw / dpr)))
    lh = max(1, int(round(ph / dpr)))
    return QRect(lx, ly, lw, lh)


class TranslationOverlayWindow(QWidget):
    """Click-through transparent iOS Liquid Glass overlay placed directly over the Switch game screen."""

    def __init__(self, settings: AppSettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._result: Optional[FrameResult] = None
        self._overlay_visible = True
        self._show_region_border = False
        self._hwnd_configured = False

        self.setWindowTitle("SwitchScreenTranslatorOverlay")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        primary = QGuiApplication.primaryScreen()
        if primary:
            self.setGeometry(primary.geometry())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_win32_styles()

    def _apply_win32_styles(self) -> None:
        hwnd = int(self.winId())
        if hwnd:
            configure_overlay_hwnd(hwnd, exclude_from_capture=self.settings.exclude_from_capture)
            self._hwnd_configured = True

    def update_settings(self, settings: AppSettings) -> None:
        prev_exclude = self.settings.exclude_from_capture
        self.settings = settings
        if self._hwnd_configured and prev_exclude != settings.exclude_from_capture:
            set_exclude_from_capture(int(self.winId()), settings.exclude_from_capture)
        self.update()

    def set_overlay_visible(self, visible: bool) -> None:
        self._overlay_visible = visible
        self.update()

    def set_show_region_border(self, show: bool) -> None:
        self._show_region_border = show
        self.update()

    def clear_translations(self) -> None:
        self._result = None
        self.update()

    def sync_geometry_physical(self, rect: Tuple[int, int, int, int]) -> None:
        logical = physical_rect_to_logical(*rect)
        if self.geometry() != logical:
            self.setGeometry(logical)

    def set_frame_result(self, result: FrameResult) -> None:
        if result.canvas_w > 0 and result.canvas_h > 0:
            self.sync_geometry_physical((result.origin_x, result.origin_y, result.canvas_w, result.canvas_h))
        self._result = result
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        # Explicit alpha clear prevents any Windows layered-window ghosting / badge stacking!
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if self._show_region_border:
            border_pen = QPen(QColor(255, 255, 255, 115), 1.5, Qt.PenStyle.DashLine)
            painter.setPen(border_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 10, 10)

        if not self._overlay_visible or self._result is None or not self._result.items:
            return

        cw = max(1, self._result.canvas_w)
        ch = max(1, self._result.canvas_h)
        sx_scale = self.width() / float(cw)
        sy_scale = self.height() / float(ch)
        font_scale_ratio = (sx_scale + sy_scale) * 0.5

        base_alpha = max(0.38, min(0.95, float(self.settings.bg_opacity)))
        theme = self.settings.glass_theme or "adaptive"

        for item in self._result.items:
            use_light = (theme == "light") or (theme == "adaptive" and item.bg_luminance >= 145.0)

            # Optional subtle source rect highlight
            if self.settings.show_source_box and item.anchor != "overlay":
                sr = QRectF(
                    item.source_rect.x * sx_scale - 2,
                    item.source_rect.y * sy_scale - 2,
                    item.source_rect.w * sx_scale + 4,
                    item.source_rect.h * sy_scale + 4,
                )
                src_col = QColor(14, 165, 233, 125) if use_light else QColor(255, 255, 255, 135)
                painter.setPen(QPen(src_col, 1.4))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(sr, 6, 6)

            br = QRectF(
                item.badge_rect.x * sx_scale,
                item.badge_rect.y * sy_scale,
                item.badge_rect.w * sx_scale,
                item.badge_rect.h * sy_scale,
            )
            radius = max(9.0, min(14.0, br.height() * 0.34))

            # 1. Soft ambient liquid-glass shadow
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(15, 23, 42, 34 if use_light else 88))
            painter.drawRoundedRect(br.translated(0.0, 2.5), radius, radius)

            # 2. Translucent frosted glass gradient body
            grad = QLinearGradient(br.topLeft(), br.bottomLeft())
            if use_light:
                a_top = int(min(238, round(255 * base_alpha * 1.05)))
                a_bot = int(min(220, round(255 * base_alpha * 0.88)))
                grad.setColorAt(0.0, QColor(255, 255, 255, a_top))
                grad.setColorAt(1.0, QColor(244, 247, 252, a_bot))
                rim_col = QColor(255, 255, 255, 235)
                sheen_top = QColor(255, 255, 255, 110)
                text_col = QColor(29, 29, 31, 255)
            else:
                a_top = int(min(220, round(255 * base_alpha * 0.96)))
                a_bot = int(min(198, round(255 * base_alpha * 0.82)))
                grad.setColorAt(0.0, QColor(34, 42, 60, a_top))
                grad.setColorAt(1.0, QColor(16, 20, 32, a_bot))
                rim_col = QColor(255, 255, 255, 86)
                sheen_top = QColor(255, 255, 255, 42)
                text_col = QColor(255, 255, 255, 252)

            painter.setBrush(grad)
            painter.setPen(QPen(rim_col, 1.15))
            painter.drawRoundedRect(br, radius, radius)

            # 3. Delicate top specular glass reflection sheen
            sheen_h = max(4.0, br.height() * 0.36)
            sheen_rect = QRectF(br.left() + 1.5, br.top() + 1.0, br.width() - 3.0, sheen_h)
            sheen_grad = QLinearGradient(sheen_rect.topLeft(), sheen_rect.bottomLeft())
            sheen_grad.setColorAt(0.0, sheen_top)
            sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(sheen_grad)
            painter.drawRoundedRect(sheen_rect, max(4.0, radius - 2.0), max(4.0, radius - 2.0))

            # 4. Crisp Simplified Chinese typography
            px_size = max(10, int(round(item.font_size * font_scale_ratio)))
            font = QFont(self.settings.font_family)
            font.setPixelSize(px_size)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)

            pad_x = max(6.0, px_size * 0.36)
            inner = br.adjusted(pad_x, 1.5, -pad_x, -1.5)
            display_text = "\n".join(item.wrapped_lines)

            if not use_light:
                painter.setPen(QColor(0, 0, 0, 125))
                painter.drawText(
                    inner.translated(0.0, 1.0),
                    Qt.AlignmentFlag.AlignCenter,
                    display_text,
                )
            painter.setPen(text_col)
            painter.drawText(
                inner,
                Qt.AlignmentFlag.AlignCenter,
                display_text,
            )
