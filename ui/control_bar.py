"""iOS Liquid Glass floating dock & collapsible compact floating glass capsule with Refresh button."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.config import (
    GLASS_THEMES,
    LANGUAGE_ORDER,
    LANGUAGE_PROFILES,
    PLACEMENT_MODES,
    AppSettings,
)
from ui.win32_utils import list_visible_windows, set_exclude_from_capture

_IOS_GLASS_BAR_QSS = """
QWidget#DockFrame {
    background-color: rgba(20, 26, 42, 212);
    border: 1.2px solid rgba(255, 255, 255, 76);
    border-radius: 20px;
    font-family: "Microsoft YaHei UI";
}
QLabel {
    color: rgba(248, 250, 252, 235);
    font-size: 12px;
}
QLabel#Title {
    color: #FFFFFF;
    font-weight: 700;
    font-size: 13px;
}
QLabel#Status {
    color: rgba(226, 232, 240, 195);
    font-size: 11px;
}
QComboBox {
    background-color: rgba(255, 255, 255, 24);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 48);
    border-radius: 10px;
    padding: 4px 9px;
    font-size: 12px;
    min-height: 22px;
}
QComboBox:hover {
    background-color: rgba(255, 255, 255, 38);
    border-color: rgba(255, 255, 255, 115);
}
QComboBox QAbstractItemView {
    background-color: rgba(15, 23, 42, 245);
    color: #F8FAFC;
    selection-background-color: #0284C7;
    border: 1px solid rgba(255, 255, 255, 45);
}
QPushButton {
    background-color: rgba(255, 255, 255, 24);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 48);
    border-radius: 11px;
    padding: 5px 11px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: rgba(255, 255, 255, 44);
    border-color: rgba(255, 255, 255, 120);
}
QPushButton#StartBtn {
    background-color: rgba(14, 165, 233, 222);
    border-color: rgba(186, 230, 253, 145);
    color: #FFFFFF;
}
QPushButton#StartBtn:hover {
    background-color: rgba(56, 189, 248, 238);
}
QPushButton#PauseBtn {
    background-color: rgba(245, 158, 11, 218);
    border-color: rgba(253, 230, 138, 150);
    color: #FFFFFF;
}
QPushButton#PauseBtn:hover {
    background-color: rgba(217, 119, 6, 238);
}
QPushButton#RefreshBtn {
    background-color: rgba(14, 165, 233, 195);
    border-color: rgba(186, 230, 253, 165);
    color: #FFFFFF;
}
QPushButton#RefreshBtn:hover {
    background-color: rgba(56, 189, 248, 228);
}
QPushButton#RefreshBusyBtn {
    background-color: rgba(99, 102, 241, 215);
    border-color: rgba(224, 231, 255, 195);
    color: #FFFFFF;
}
QPushButton#CloseBtn {
    background-color: transparent;
    border: none;
    color: rgba(226, 232, 240, 185);
    padding: 2px 6px;
    font-size: 14px;
}
QPushButton#CloseBtn:hover {
    color: #F87171;
}
"""


class FloatingGlassOrb(QWidget):
    """Draggable iOS Liquid Glass floating capsule (118x50): [译 + status] | [↻ 刷新].

    - Left half: click to expand full glass bar; shows live status dot & translated count.
    - Right half: 1-click Refresh button with animated spinning indicator while recognizing!
    - Drag anywhere to move with magnetic screen-edge snap; right-click for quick menu.
    """

    clicked = pyqtSignal()
    refresh_clicked = pyqtSignal()
    context_menu_requested = pyqtSignal(QPoint)

    def __init__(self, exclude_from_capture: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._exclude = exclude_from_capture
        self._running = False
        self._busy = False
        self._item_count = 0
        self._spin_angle = 0
        self._hover_zone = ""  # "expand" | "refresh" | ""
        self._drag_origin: Optional[QPoint] = None
        self._press_global: Optional[QPoint] = None
        self._press_local_x: float = 0.0
        self._moved = False

        self.setFixedSize(176, 52)
        self.setMouseTracking(True)
        self.setWindowTitle("全屏翻译悬浮窗")
        self.setToolTip("左侧「译」展开控制条 · 右侧「↻ 重新翻译」立即刷新 · 拖拽贴边 · 右键菜单")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(45)
        self._spin_timer.timeout.connect(self._tick_spin)

    def _tick_spin(self) -> None:
        self._spin_angle = (self._spin_angle + 22) % 360
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._exclude:
            set_exclude_from_capture(int(self.winId()), True)

    def update_capture_exclusion(self, exclude: bool) -> None:
        self._exclude = exclude
        set_exclude_from_capture(int(self.winId()), exclude)

    def set_running(self, running: bool) -> None:
        self._running = running
        self._update_tooltip()
        self.update()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            if not self._spin_timer.isActive():
                self._spin_timer.start()
        else:
            self._spin_timer.stop()
        self._update_tooltip()
        self.update()

    def set_item_count(self, count: int) -> None:
        self._item_count = max(0, int(count))
        self._update_tooltip()
        self.update()

    def _update_tooltip(self) -> None:
        state_str = "正在重新识别翻译…" if self._busy else (f"实时监控中 · 当前 {self._item_count} 处译文" if self._running else "已暂停")
        self.setToolTip(f"{state_str}\n左侧「译」展开控制条 · 右侧「↻ 重新翻译」立即刷新 · 右键快捷菜单")

    def _is_refresh_zone(self, local_x: float) -> bool:
        return local_x >= 54.0

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        r = QRectF(3, 3, self.width() - 6, self.height() - 6)
        rad = r.height() * 0.5

        # Soft outer shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 88))
        p.drawRoundedRect(r.translated(0, 2), rad, rad)

        # Frosted liquid-glass capsule body
        grad = QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0.0, QColor(34, 46, 70, 228))
        grad.setColorAt(1.0, QColor(14, 21, 36, 236))
        p.setBrush(grad)
        p.setPen(QPen(QColor(255, 255, 255, 148), 1.4))
        p.drawRoundedRect(r, rad, rad)

        # Top specular glass sheen
        sheen = QRectF(r.left() + 8, r.top() + 1.5, r.width() - 16, r.height() * 0.34)
        sg = QLinearGradient(sheen.topLeft(), sheen.bottomLeft())
        sg.setColorAt(0.0, QColor(255, 255, 255, 68))
        sg.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sg)
        p.drawRoundedRect(sheen, sheen.height() * 0.5, sheen.height() * 0.5)

        # Left zone: '译' expand button + live status dot
        left_btn = QRectF(r.left() + 6, r.top() + 5, 36, 36)
        p.setBrush(QColor(255, 255, 255, 58 if self._hover_zone == "expand" else 28))
        p.setPen(QPen(QColor(255, 255, 255, 105), 1.0))
        p.drawEllipse(left_btn)

        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(16)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 252))
        p.drawText(left_btn, Qt.AlignmentFlag.AlignCenter, "译")

        if self._busy:
            dot_col = QColor("#38BDF8")
        elif self._running:
            dot_col = QColor("#34D399")
        else:
            dot_col = QColor("#FBBF24")
        p.setBrush(dot_col)
        p.setPen(QPen(QColor(255, 255, 255, 235), 1.5))
        p.drawEllipse(QRectF(left_btn.right() - 9, left_btn.top() - 1, 10, 10))

        # Right zone: Prominent sky-blue '↻ 重新翻译' pill button!
        right_btn = QRectF(left_btn.right() + 8, r.top() + 5, r.right() - left_btn.right() - 14, 36)
        if self._busy:
            p.setBrush(QColor(99, 102, 241, 215))
            p.setPen(QPen(QColor(224, 231, 255, 215), 1.2))
        elif self._hover_zone == "refresh":
            p.setBrush(QColor(56, 189, 248, 228))
            p.setPen(QPen(QColor(224, 242, 254, 220), 1.2))
        else:
            p.setBrush(QColor(14, 165, 233, 198))
            p.setPen(QPen(QColor(186, 230, 253, 175), 1.1))
        p.drawRoundedRect(right_btn, 18, 18)

        # Animated spinning refresh icon on left side of right pill
        icon_cx = right_btn.left() + 18
        icon_cy = right_btn.center().y()
        p.save()
        p.translate(icon_cx, icon_cy)
        if self._busy:
            p.rotate(self._spin_angle)
        arc_pen = QPen(QColor(255, 255, 255, 250), 2.0)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(-6.5, -6.5, 13.0, 13.0), 40 * 16, 285 * 16)
        p.drawLine(4, -5, 7, -2)
        p.drawLine(4, -5, 1, -2)
        p.restore()

        # Clear readable label '重新翻译' / '识别中…'
        tf = QFont("Microsoft YaHei UI")
        tf.setPixelSize(12)
        tf.setWeight(QFont.Weight.Bold)
        p.setFont(tf)
        p.setPen(QColor(255, 255, 255, 255))
        text_rect = QRectF(right_btn.left() + 28, right_btn.top(), right_btn.width() - 34, right_btn.height())
        p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "识别中…" if self._busy else "重新翻译")

    def mouseMoveEvent(self, event) -> None:
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            cur = event.globalPosition().toPoint()
            if self._press_global and (cur - self._press_global).manhattanLength() > 5:
                self._moved = True
            self.move(cur - self._drag_origin)
            event.accept()
            return
        zone = "refresh" if self._is_refresh_zone(event.position().x()) else "expand"
        if zone != self._hover_zone:
            self._hover_zone = zone
            self.update()

    def leaveEvent(self, _event) -> None:
        if self._hover_zone:
            self._hover_zone = ""
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._press_local_x = event.position().x()
            self._drag_origin = self._press_global - self.frameGeometry().topLeft()
            self._moved = False
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            was_moved = self._moved
            local_x = self._press_local_x
            self._drag_origin = None
            self._press_global = None
            if not was_moved:
                if self._is_refresh_zone(local_x):
                    self.refresh_clicked.emit()
                else:
                    self.clicked.emit()
            else:
                from PyQt6.QtGui import QGuiApplication

                scr = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
                if scr:
                    avail = scr.availableGeometry()
                    cx = self.geometry().center().x()
                    snap_x = avail.left() + 14 if cx < avail.center().x() else avail.right() - self.width() - 14
                    snap_y = max(avail.top() + 12, min(avail.bottom() - self.height() - 16, self.y()))
                    self.move(snap_x, snap_y)
            event.accept()


class FloatingControlBar(QWidget):
    """Floating iOS Liquid Glass dock with clear Refresh button, live status, language & orb folding."""

    toggle_running = pyqtSignal()
    toggle_overlay_visible = pyqtSignal()
    force_translate_now = pyqtSignal()
    select_region_requested = pyqtSignal()
    select_fullscreen_requested = pyqtSignal()
    select_subtitle_zone_requested = pyqtSignal()
    select_window_requested = pyqtSignal(int, str)
    speed_mode_changed = pyqtSignal(str)
    language_changed = pyqtSignal(str)
    placement_changed = pyqtSignal(str)
    glass_theme_changed = pyqtSignal(str)
    open_settings_requested = pyqtSignal()
    collapse_to_orb_requested = pyqtSignal()
    minimize_to_tray_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, settings: AppSettings, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._drag_offset: Optional[QPoint] = None
        self._is_running = False
        self._overlay_visible = True

        self.setWindowTitle("全屏实时屏幕翻译器 · iOS 液态玻璃版")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(_IOS_GLASS_BAR_QSS)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        frame = QWidget()
        frame.setObjectName("DockFrame")
        outer.addWidget(frame)

        main_lay = QVBoxLayout(frame)
        main_lay.setContentsMargins(14, 9, 14, 9)
        main_lay.setSpacing(6)

        row1 = QHBoxLayout()
        row1.setSpacing(7)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #FBBF24; font-size: 12px;")
        title = QLabel("液态玻璃翻译")
        title.setObjectName("Title")
        row1.addWidget(self.status_dot)
        row1.addWidget(title)

        self.run_btn = QPushButton("▶ 开始 (F8)")
        self.run_btn.setObjectName("StartBtn")
        self.run_btn.clicked.connect(self.toggle_running.emit)
        row1.addWidget(self.run_btn)

        self.once_btn = QPushButton("↻ 重新翻译 (F11)")
        self.once_btn.setObjectName("RefreshBtn")
        self.once_btn.setToolTip("立即清除旧译文并重新识别当前画面 (F11)")
        self.once_btn.clicked.connect(self.force_translate_now.emit)
        row1.addWidget(self.once_btn)

        self.lang_combo = QComboBox()
        for code in LANGUAGE_ORDER:
            prof = LANGUAGE_PROFILES[code]
            self.lang_combo.addItem(prof.label, code)
        lidx = self.lang_combo.findData(settings.source_lang)
        if lidx >= 0:
            self.lang_combo.setCurrentIndex(lidx)
        self.lang_combo.currentIndexChanged.connect(
            lambda: self.language_changed.emit(self.lang_combo.currentData())
        )
        row1.addWidget(self.lang_combo)

        self.place_combo = QComboBox()
        for code, label in PLACEMENT_MODES.items():
            self.place_combo.addItem(label, code)
        pidx = self.place_combo.findData(settings.placement_mode)
        if pidx >= 0:
            self.place_combo.setCurrentIndex(pidx)
        self.place_combo.currentIndexChanged.connect(
            lambda: self.placement_changed.emit(self.place_combo.currentData())
        )
        row1.addWidget(self.place_combo)

        self.glass_combo = QComboBox()
        self.glass_combo.setToolTip("切换 iOS 透明玻璃风格")
        for code, label in GLASS_THEMES.items():
            short = {"adaptive": "🫧 自适应", "light": "❄ 亮玻璃", "dark": "🌙 暗玻璃"}.get(code, label)
            self.glass_combo.addItem(short, code)
        gidx = self.glass_combo.findData(settings.glass_theme)
        if gidx >= 0:
            self.glass_combo.setCurrentIndex(gidx)
        self.glass_combo.currentIndexChanged.connect(
            lambda: self.glass_theme_changed.emit(self.glass_combo.currentData())
        )
        row1.addWidget(self.glass_combo)

        self.target_btn = QPushButton("🖥 全屏 ▾")
        self.target_btn.clicked.connect(self._open_target_menu)
        row1.addWidget(self.target_btn)

        self.vis_btn = QPushButton("👁")
        self.vis_btn.setToolTip("临时隐藏或恢复译文悬浮层 (F9)")
        self.vis_btn.clicked.connect(self.toggle_overlay_visible.emit)
        row1.addWidget(self.vis_btn)

        self.orb_btn = QPushButton("● 悬浮窗")
        self.orb_btn.setToolTip("收起为极简玻璃悬浮挂件（自带独立刷新按钮）")
        self.orb_btn.clicked.connect(self.collapse_to_orb_requested.emit)
        row1.addWidget(self.orb_btn)

        self.cfg_btn = QPushButton("⚙")
        self.cfg_btn.setToolTip("打开设置、术语表与截图测试")
        self.cfg_btn.clicked.connect(self.open_settings_requested.emit)
        row1.addWidget(self.cfg_btn)

        min_btn = QPushButton("—")
        min_btn.setObjectName("CloseBtn")
        min_btn.setToolTip("最小化到托盘")
        min_btn.clicked.connect(self.minimize_to_tray_requested.emit)
        row1.addWidget(min_btn)

        quit_btn = QPushButton("✕")
        quit_btn.setObjectName("CloseBtn")
        quit_btn.setToolTip("退出程序")
        quit_btn.clicked.connect(self.quit_requested.emit)
        row1.addWidget(quit_btn)

        main_lay.addLayout(row1)

        row2 = QHBoxLayout()
        self.status_lbl = QLabel("就绪 · 切换新页面自动清除旧译文 · 点「↻ 刷新」或按 F11 可随时手动刷新")
        self.status_lbl.setObjectName("Status")
        row2.addWidget(self.status_lbl, 1)
        main_lay.addLayout(row2)

        self.adjustSize()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.settings.exclude_from_capture:
            set_exclude_from_capture(int(self.winId()), True)

    def update_capture_exclusion(self, exclude: bool) -> None:
        set_exclude_from_capture(int(self.winId()), exclude)

    def sync_glass_theme(self, theme: str) -> None:
        idx = self.glass_combo.findData(theme)
        if idx >= 0 and self.glass_combo.currentIndex() != idx:
            self.glass_combo.blockSignals(True)
            self.glass_combo.setCurrentIndex(idx)
            self.glass_combo.blockSignals(False)

    def set_running_state(self, running: bool) -> None:
        self._is_running = running
        if running:
            self.run_btn.setText("⏸ 暂停 (F8)")
            self.run_btn.setObjectName("PauseBtn")
            self.status_dot.setStyleSheet("color: #34D399; font-size: 12px;")
        else:
            self.run_btn.setText("▶ 开始 (F8)")
            self.run_btn.setObjectName("StartBtn")
            self.status_dot.setStyleSheet("color: #FBBF24; font-size: 12px;")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)

    def set_busy_state(self, busy: bool) -> None:
        if busy:
            self.once_btn.setText("⏳ 识别中…")
            self.once_btn.setObjectName("RefreshBusyBtn")
            self.status_dot.setStyleSheet("color: #38BDF8; font-size: 12px;")
        else:
            self.once_btn.setText("↻ 重新翻译 (F11)")
            self.once_btn.setObjectName("RefreshBtn")
            dot_col = "#34D399" if self._is_running else "#FBBF24"
            self.status_dot.setStyleSheet(f"color: {dot_col}; font-size: 12px;")
        self.once_btn.style().unpolish(self.once_btn)
        self.once_btn.style().polish(self.once_btn)

    def set_overlay_visible_state(self, visible: bool) -> None:
        self._overlay_visible = visible
        self.vis_btn.setText("👁" if visible else "🙈")

    def set_target_label(self, label: str) -> None:
        short = label if len(label) <= 12 else label[:11] + "…"
        self.target_btn.setText(f"{short} ▾")

    def set_status_text(self, text: str) -> None:
        self.status_lbl.setText(text)

    def _open_target_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: rgba(15, 23, 42, 242);
                color: #F8FAFC;
                border: 1px solid rgba(255, 255, 255, 58);
                border-radius: 10px;
                padding: 5px;
                font-family: "Microsoft YaHei UI";
            }
            QMenu::item { padding: 6px 14px; border-radius: 6px; }
            QMenu::item:selected { background-color: rgba(14, 165, 233, 210); }
            """
        )

        act_full = QAction("🖥 全屏任意页面识别", self)
        act_full.triggered.connect(self.select_fullscreen_requested.emit)
        menu.addAction(act_full)

        act_sub = QAction("🎮 极速字幕模式 (仅识别屏幕下半区 · 不卡顿/速度×3)", self)
        act_sub.triggered.connect(self.select_subtitle_zone_requested.emit)
        menu.addAction(act_sub)

        act_region = QAction("✂ 手动框选游戏/对话框区域 (F10)", self)
        act_region.triggered.connect(self.select_region_requested.emit)
        menu.addAction(act_region)

        menu.addSeparator()
        spd_sub = menu.addMenu("⚡ 性能与流畅度档位")
        for scode, slabel in [
            ("fast", "⚡ 极速游戏模式 (736px · 最流畅零卡顿)"),
            ("balanced", "⚖ 均衡标准模式 (960px · 推荐默认)"),
            ("accurate", "🔍 高清细节模式 (1280px · 适合极小字体)"),
        ]:
            prefix = "✓ " if self.settings.speed_mode == scode else "   "
            sact = QAction(prefix + slabel, self)
            sact.triggered.connect(lambda _c=False, c=scode: self.speed_mode_changed.emit(c))
            spd_sub.addAction(sact)

        menu.addSeparator()
        win_sub = menu.addMenu("🪟 锁定并跟踪指定窗口 (OBS / PotPlayer / 采集卡)")
        windows = list_visible_windows()
        if not windows:
            empty = QAction("(未检测到可用窗口)", self)
            empty.setEnabled(False)
            win_sub.addAction(empty)
        else:
            for winfo in windows[:25]:
                label = winfo.title if len(winfo.title) <= 42 else winfo.title[:40] + "…"
                act = QAction(f"{label}  ({winfo.rect[2]}×{winfo.rect[3]})", self)
                act.triggered.connect(
                    lambda _checked=False, h=winfo.hwnd, t=winfo.title: self.select_window_requested.emit(h, t)
                )
                win_sub.addAction(act)

        menu.exec(self.target_btn.mapToGlobal(QPoint(0, self.target_btn.height() + 4)))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        event.accept()
