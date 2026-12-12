"""Snipping-style interactive screen region selector for Switch game windows."""

from __future__ import annotations

from typing import Optional, Tuple

from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QWidget


class RegionSelectorOverlay(QWidget):
    """Fullscreen translucent crosshair overlay allowing drag-to-select a physical pixel rect."""

    region_selected = pyqtSignal(int, int, int, int)  # physical (x, y, w, h)
    cancelled = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        # Cover full virtual desktop in Qt logical coordinates
        screens = QGuiApplication.screens()
        vrect = QRect()
        for s in screens:
            vrect = vrect.united(s.geometry())
        self._virtual_logical = vrect
        self.setGeometry(vrect)

        self._dragging = False
        self._start_pos: Optional[QPoint] = None
        self._current_pos: Optional[QPoint] = None

    def _selection_local_rect(self) -> Optional[QRect]:
        if self._start_pos is None or self._current_pos is None:
            return None
        return QRect(self._start_pos, self._current_pos).normalized()

    def _to_physical_rect(self, local_rect: QRect) -> Tuple[int, int, int, int]:
        global_tl = self.mapToGlobal(local_rect.topLeft())
        global_br = self.mapToGlobal(local_rect.bottomRight())
        screen = QGuiApplication.screenAt(global_tl) or QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen else 1.0
        sg = screen.geometry() if screen else QRect(0, 0, 1920, 1080)
        # Map relative to screen origin using screen's DPR
        # Note: Windows primary screen starts at (0,0); for multi-monitor, Qt's screen.geometry().topLeft()
        # in Windows 10/11 PerMonitorV2 matches the screen's logical origin.
        px = int(round(sg.x() * dpr + (global_tl.x() - sg.x()) * dpr))
        py = int(round(sg.y() * dpr + (global_tl.y() - sg.y()) * dpr))
        pw = int(round((global_br.x() - global_tl.x()) * dpr))
        ph = int(round((global_br.y() - global_tl.y()) * dpr))
        return (px, py, max(1, pw), max(1, ph))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Dim entire desktop
        painter.fillRect(self.rect(), QColor(8, 12, 22, 130))

        # Top helper banner
        banner_text = "按住鼠标左键框选 Switch 游戏画面区域  |  按 ESC 或右键取消"
        font = QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(banner_text) + 36
        th = 42
        bx = (self.width() - tw) // 2
        by = 28
        painter.setBrush(QColor(15, 23, 42, 230))
        painter.setPen(QPen(QColor(56, 189, 248, 220), 2))
        painter.drawRoundedRect(bx, by, tw, th, 10, 10)
        painter.setPen(QColor(248, 250, 252))
        painter.drawText(QRect(bx, by, tw, th), Qt.AlignmentFlag.AlignCenter, banner_text)

        sel = self._selection_local_rect()
        if sel and sel.width() > 4 and sel.height() > 4:
            # Cut out selection area clearly
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(sel, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

            # Bright cyan border
            painter.setPen(QPen(QColor(56, 189, 248), 2.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sel)

            # Physical dimensions pill
            px, py, pw, ph = self._to_physical_rect(sel)
            dim_text = f"{pw} × {ph} px"
            painter.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
            dfm = painter.fontMetrics()
            dw = dfm.horizontalAdvance(dim_text) + 18
            dh = 26
            dx = sel.left()
            dy = sel.top() - dh - 6 if sel.top() > dh + 10 else sel.bottom() + 6
            painter.setBrush(QColor(15, 23, 42, 235))
            painter.setPen(QPen(QColor(56, 189, 248), 1.5))
            painter.drawRoundedRect(dx, dy, dw, dh, 6, 6)
            painter.setPen(QColor(248, 250, 252))
            painter.drawText(QRect(dx, dy, dw, dh), Qt.AlignmentFlag.AlignCenter, dim_text)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            self.close()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._start_pos = event.position().toPoint()
            self._current_pos = self._start_pos
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._current_pos = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._current_pos = event.position().toPoint()
            sel = self._selection_local_rect()
            self.close()
            if sel and sel.width() >= 24 and sel.height() >= 24:
                px, py, pw, ph = self._to_physical_rect(sel)
                self.region_selected.emit(px, py, pw, ph)
            else:
                self.cancelled.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()
