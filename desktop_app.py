"""Windows Desktop Real-Time Transparent Click-Through Switch Screen Translator."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Optional, Tuple

from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, QThread, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from core.capture import ScreenCapturer
from core.config import AppSettings, load_settings, save_settings
from core.pipeline import FrameResult, TranslationPipeline
from ui.control_bar import FloatingControlBar, FloatingGlassOrb
from ui.overlay_window import TranslationOverlayWindow
from ui.region_selector import RegionSelectorOverlay
from ui.settings_dialog import SettingsDialog
from ui.win32_utils import (
    VK_F8,
    VK_F9,
    VK_F10,
    VK_F11,
    WM_HOTKEY,
    enable_per_monitor_dpi_awareness,
    get_foreground_hwnd,
    get_window_rect,
    register_global_hotkey,
    unregister_global_hotkey,
)


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Intercept Win32 WM_HOTKEY messages for F8/F9/F10/F11 global shortcuts."""

    def __init__(self, callbacks: dict) -> None:
        super().__init__()
        self._callbacks = callbacks

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = _MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    cb = self._callbacks.get(int(msg.wParam))
                    if cb:
                        cb()
                        return True, 0
            except Exception:
                pass
        return False, 0


class RealtimeCaptureWorker(QThread):
    """Background capture -> instant page-change clear -> OCR -> translate -> stale-frame guard loop."""

    frame_ready = pyqtSignal(object)  # FrameResult
    status_changed = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    count_changed = pyqtSignal(int)
    cleared = pyqtSignal()

    def __init__(self, pipeline: TranslationPipeline, settings: AppSettings) -> None:
        super().__init__()
        self.pipeline = pipeline
        self._lock = threading.Lock()
        self._settings = settings
        self._running = False
        self._stop_requested = False
        self._force_event = threading.Event()
        self._single_shot = False
        self._target_hwnd: int = 0
        self._own_hwnds: set[int] = set()
        self._last_ocr_ts: float = 0.0
        self._last_fg_hwnd: int = 0

    def set_own_hwnds(self, hwnds: set[int]) -> None:
        with self._lock:
            self._own_hwnds = set(hwnds)

    def update_settings(self, settings: AppSettings) -> None:
        with self._lock:
            self._settings = settings
        self.pipeline.update_settings(settings)
        self._force_event.set()

    def set_running(self, running: bool) -> None:
        with self._lock:
            self._running = running
        if running:
            self._force_event.set()

    def set_target_window(self, hwnd: int) -> None:
        with self._lock:
            self._target_hwnd = hwnd
        self._force_event.set()

    def trigger_once(self) -> None:
        with self._lock:
            self._single_shot = True
        self._force_event.set()

    def request_force_refresh(self) -> None:
        self._force_event.set()

    def stop(self) -> None:
        self._stop_requested = True
        self._force_event.set()

    def _resolve_capture_rect(self, capturer: ScreenCapturer, settings: AppSettings, hwnd: int) -> Optional[Tuple[int, int, int, int]]:
        if settings.capture_mode == "window" and hwnd:
            return get_window_rect(hwnd)
        if settings.capture_mode == "region" and settings.capture_region and len(settings.capture_region) == 4:
            x, y, w, h = settings.capture_region
            if w >= 24 and h >= 24:
                return (int(x), int(y), int(w), int(h))
        monitors = capturer.list_monitors()
        idx = settings.monitor_index if 0 < settings.monitor_index < len(monitors) else 1
        m = monitors[idx] if idx < len(monitors) else monitors[0]
        return (m["left"], m["top"], m["width"], m["height"])

    def run(self) -> None:
        # Lower worker thread priority so Switch capture card / OBS / game ALWAYS stay buttery 60fps!
        try:
            ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), -1)
        except Exception:
            pass

        capturer = ScreenCapturer()
        last_motion_ocr_ts = 0.0
        try:
            while not self._stop_requested:
                with self._lock:
                    running = self._running
                    single_shot = self._single_shot
                    settings = self._settings
                    hwnd = self._target_hwnd
                    own_hwnds = self._own_hwnds
                    if single_shot:
                        self._single_shot = False

                if not running and not single_shot:
                    self._force_event.wait(timeout=0.18)
                    self._force_event.clear()
                    continue

                forced = self._force_event.is_set() or single_shot
                self._force_event.clear()

                rect = self._resolve_capture_rect(capturer, settings, hwnd)
                if rect is None:
                    self.cleared.emit()
                    self.count_changed.emit(0)
                    self.status_changed.emit("目标窗口已最小化或关闭，等待窗口恢复...")
                    time.sleep(0.4)
                    continue

                # 1. Instant foreground window change check (0ms Win32 call, no DWM capture stall)
                fg_hwnd = get_foreground_hwnd()
                window_switched = False
                if fg_hwnd and fg_hwnd not in own_hwnds:
                    if self._last_fg_hwnd and fg_hwnd != self._last_fg_hwnd:
                        window_switched = True
                    self._last_fg_hwnd = fg_hwnd

                if window_switched or single_shot:
                    self.cleared.emit()
                    self.count_changed.emit(0)

                # Single lightweight grab per tick (eliminates double DWM stall!)
                frame = capturer.grab_rect(rect)
                if frame is None:
                    time.sleep(0.25)
                    continue

                diff = capturer.compute_frame_diff(frame)
                major_page_change = window_switched or diff >= settings.clear_diff_threshold
                now = time.monotonic()
                periodic_due = (now - self._last_ocr_ts) >= max(8.0, settings.force_refresh_sec)

                if major_page_change and not single_shot:
                    self.cleared.emit()
                    self.count_changed.emit(0)

                # 2. Motion-Settle Debounce for 60fps Switch gameplay!
                # If the camera/scene is moving heavily (e.g. walking in 3D game), wait 220ms for motion
                # to settle instead of spamming 100% CPU OCR on blurry mid-motion frames!
                if not forced and not window_switched and diff >= settings.clear_diff_threshold:
                    if self._force_event.wait(timeout=0.24):
                        continue
                    settle_frame = capturer.grab_rect(rect)
                    if settle_frame is not None:
                        settle_diff = capturer.compute_frame_diff(settle_frame)
                        frame = settle_frame
                        if settle_diff >= 6.0 and (time.monotonic() - last_motion_ocr_ts) < 1.1:
                            # Still in continuous fast 3D action -> yield CPU smoothly to the game!
                            self._force_event.wait(timeout=0.35)
                            continue

                if not forced and not major_page_change and diff < settings.diff_threshold and not periodic_due:
                    self._force_event.wait(timeout=max(0.22, settings.interval_ms / 1000.0))
                    continue

                self.busy_changed.emit(True)
                self.status_changed.emit("⏳ 正在识别并翻译当前页面...")
                try:
                    result = self.pipeline.process_image(
                        frame.image_bgr,
                        origin_x=frame.origin_x,
                        origin_y=frame.origin_y,
                    )
                    self._last_ocr_ts = time.monotonic()
                    last_motion_ocr_ts = self._last_ocr_ts

                    # Fast non-capturing foreground window guard (0ms, zero DWM stall!)
                    if not single_shot:
                        new_fg = get_foreground_hwnd()
                        if (
                            new_fg
                            and new_fg not in own_hwnds
                            and self._last_fg_hwnd
                            and new_fg != self._last_fg_hwnd
                        ):
                            self.cleared.emit()
                            self.count_changed.emit(0)
                            self.status_changed.emit("检测到窗口已切换，正在识别新页面...")
                            capturer.reset_diff()
                            self._last_fg_hwnd = new_fg
                            continue

                    self.frame_ready.emit(result)
                    self.count_changed.emit(len(result.items))

                    eng = result.engine_used or "本地缓存"
                    if result.items:
                        self.status_changed.emit(
                            f"✓ 已刷新 {len(result.items)} 处  ·  OCR {result.ocr_ms:.0f}ms + 译 {result.translate_ms:.0f}ms  ·  {eng}"
                        )
                    else:
                        self.status_changed.emit(
                            f"✓ 当前页面无待译外文（已自动忽略中文 · {result.ocr_ms:.0f}ms）"
                        )
                except Exception as exc:
                    self.status_changed.emit(f"识别出错: {exc}")
                finally:
                    self.busy_changed.emit(False)

                if not self._stop_requested:
                    self._force_event.wait(timeout=max(0.22, settings.interval_ms / 1000.0))
        finally:
            capturer.close()


def _create_app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#0284C7"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setPen(QColor("#FFFFFF"))
    f = p.font()
    f.setFamily("Microsoft YaHei UI")
    f.setPixelSize(30)
    f.setBold(True)
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "译")
    p.end()
    return QIcon(pix)


class SwitchTranslatorApp(QObject):
    """Top-level desktop application controller."""

    def __init__(self, app: QApplication, auto_start: bool = True) -> None:
        super().__init__()
        self.app = app
        self.settings = load_settings()
        self.pipeline = TranslationPipeline(self.settings)

        self.overlay = TranslationOverlayWindow(self.settings)
        self.bar = FloatingControlBar(self.settings)
        self.orb = FloatingGlassOrb(exclude_from_capture=self.settings.exclude_from_capture)
        self.worker = RealtimeCaptureWorker(self.pipeline, self.settings)
        self.region_selector: Optional[RegionSelectorOverlay] = None

        self._running = False
        self._overlay_visible = True
        self._orb_positioned = False

        self._setup_tray()
        self._connect_signals()
        self._position_bar_top_center()

        self.overlay.show()
        self.bar.show()
        self.worker.set_own_hwnds({int(self.overlay.winId()), int(self.bar.winId()), int(self.orb.winId())})
        self._register_hotkeys()
        self.pipeline.translator.warmup_async()
        self.worker.start(QThread.Priority.LowPriority)

        # Default to fullscreen universal mode so EVERY app/game translates immediately
        if self.settings.capture_mode == "region" and self.settings.capture_region:
            _, _, rw, rh = self.settings.capture_region
            self.bar.set_target_label(f"✂ 区域 {rw}×{rh}")
            self.overlay.set_show_region_border(True)
        else:
            self.settings.capture_mode = "fullscreen"
            self.bar.set_target_label("🖥 全屏任意页面")

        if auto_start:
            self.toggle_running()

    def _setup_tray(self) -> None:
        icon = _create_app_icon()
        self.app.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Switch 实时屏幕翻译器")

        menu = QMenu()
        act_show = QAction("显示控制栏", self)
        act_show.triggered.connect(self._restore_bar)
        act_toggle = QAction("开始 / 暂停翻译 (F8)", self)
        act_toggle.triggered.connect(self.toggle_running)
        act_vis = QAction("隐藏 / 显示译文 (F9)", self)
        act_vis.triggered.connect(self.toggle_overlay_visible)
        act_region = QAction("框选游戏区域 (F10)", self)
        act_region.triggered.connect(self.open_region_selector)
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self.quit_app)

        menu.addAction(act_show)
        menu.addAction(act_toggle)
        menu.addAction(act_vis)
        menu.addAction(act_region)
        menu.addSeparator()
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._restore_bar()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        self.tray.show()

    def _connect_signals(self) -> None:
        self.bar.toggle_running.connect(self.toggle_running)
        self.bar.toggle_overlay_visible.connect(self.toggle_overlay_visible)
        self.bar.force_translate_now.connect(self.force_translate_once)
        self.bar.select_fullscreen_requested.connect(self.select_fullscreen)
        self.bar.select_subtitle_zone_requested.connect(self.select_subtitle_zone)
        self.bar.select_region_requested.connect(self.open_region_selector)
        self.bar.select_window_requested.connect(self.select_window)
        self.bar.speed_mode_changed.connect(self.on_speed_mode_changed)
        self.bar.language_changed.connect(self.on_language_changed)
        self.bar.placement_changed.connect(self.on_placement_changed)
        self.bar.glass_theme_changed.connect(self.on_glass_theme_changed)
        self.bar.open_settings_requested.connect(self.open_settings)
        self.bar.collapse_to_orb_requested.connect(self._collapse_to_orb)
        self.bar.minimize_to_tray_requested.connect(self._minimize_to_tray)
        self.bar.quit_requested.connect(self.quit_app)
        self.orb.clicked.connect(self._expand_from_orb)
        self.orb.refresh_clicked.connect(self.force_translate_once)
        self.orb.context_menu_requested.connect(self._show_orb_menu)

        self.worker.frame_ready.connect(self.overlay.set_frame_result)
        self.worker.status_changed.connect(self.bar.set_status_text)
        self.worker.busy_changed.connect(self.bar.set_busy_state)
        self.worker.busy_changed.connect(self.orb.set_busy)
        self.worker.count_changed.connect(self.orb.set_item_count)
        self.worker.cleared.connect(self.overlay.clear_translations)

    def _position_bar_top_center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        x = avail.x() + (avail.width() - self.bar.width()) // 2
        y = avail.y() + 14
        self.bar.move(x, y)

    def _register_hotkeys(self) -> None:
        hwnd = int(self.bar.winId())
        register_global_hotkey(hwnd, 101, VK_F8)
        register_global_hotkey(hwnd, 102, VK_F9)
        register_global_hotkey(hwnd, 103, VK_F10)
        register_global_hotkey(hwnd, 104, VK_F11)
        self._hotkey_filter = GlobalHotkeyFilter(
            {
                101: self.toggle_running,
                102: self.toggle_overlay_visible,
                103: self.open_region_selector,
                104: self.force_translate_once,
            }
        )
        self.app.installNativeEventFilter(self._hotkey_filter)

    def _unregister_hotkeys(self) -> None:
        hwnd = int(self.bar.winId())
        for hid in (101, 102, 103, 104):
            unregister_global_hotkey(hwnd, hid)

    def toggle_running(self) -> None:
        self._running = not self._running
        self.bar.set_running_state(self._running)
        self.orb.set_running(self._running)
        self.worker.set_running(self._running)
        if not self._running:
            self.bar.set_status_text("已暂停实时翻译（按 F8 恢复，当前译文已保留，按 F9 可隐藏）")
        else:
            self.bar.set_status_text("正在启动实时屏幕识别与翻译...")

    def toggle_overlay_visible(self) -> None:
        self._overlay_visible = not self._overlay_visible
        self.overlay.set_overlay_visible(self._overlay_visible)
        self.bar.set_overlay_visible_state(self._overlay_visible)

    def force_translate_once(self) -> None:
        self.overlay.clear_translations()
        self.bar.set_status_text("⏳ 正在手动刷新并重新识别当前画面...")
        if not self._overlay_visible:
            self.toggle_overlay_visible()
        self.worker.trigger_once()

    def select_fullscreen(self) -> None:
        self.overlay.clear_translations()
        self.settings.capture_mode = "fullscreen"
        self.settings.capture_region = None
        save_settings(self.settings)
        self.worker.set_target_window(0)
        self.worker.update_settings(self.settings)
        self.overlay.set_show_region_border(False)
        self.bar.set_target_label("🖥 全屏")
        self.bar.set_status_text("已切换为全屏任意页面实时识别")

    def select_subtitle_zone(self) -> None:
        """One-click ultra-fast Switch dialogue zone (lower 48% of primary monitor, 3x faster & zero stutter)."""
        self.overlay.clear_translations()
        cap = ScreenCapturer()
        try:
            mons = cap.list_monitors()
            m = mons[1] if len(mons) > 1 else mons[0]
            px = int(m["left"] + m["width"] * 0.06)
            py = int(m["top"] + m["height"] * 0.50)
            pw = int(m["width"] * 0.88)
            ph = int(m["height"] * 0.46)
        finally:
            cap.close()
        self.settings.capture_mode = "region"
        self.settings.capture_region = [px, py, pw, ph]
        save_settings(self.settings)
        self.worker.set_target_window(0)
        self.worker.update_settings(self.settings)
        self.overlay.sync_geometry_physical((px, py, pw, ph))
        self.overlay.set_show_region_border(True)
        self.bar.set_target_label("🎮 极速字幕区")
        self.bar.set_status_text("已开启极速游戏字幕模式（仅扫描下半屏 · 零卡顿/速度提升约3倍）")
        if not self._running:
            self.toggle_running()

    def on_speed_mode_changed(self, speed_mode: str) -> None:
        self.settings.speed_mode = speed_mode
        if speed_mode == "fast":
            self.settings.interval_ms = 550
        elif speed_mode == "balanced":
            self.settings.interval_ms = 500
        else:
            self.settings.interval_ms = 600
        save_settings(self.settings)
        self.bar.settings = self.settings
        self.worker.update_settings(self.settings)
        names = {"fast": "⚡ 极速游戏模式 (736px)", "balanced": "⚖ 均衡模式 (960px)", "accurate": "🔍 高清细节模式 (1280px)"}
        self.bar.set_status_text(f"已切换性能档位：{names.get(speed_mode, speed_mode)}")

    def open_region_selector(self) -> None:
        was_running = self._running
        if was_running:
            self.worker.set_running(False)
        self.overlay.clear_translations()

        self.region_selector = RegionSelectorOverlay()

        def _on_selected(px: int, py: int, pw: int, ph: int) -> None:
            self.settings.capture_mode = "region"
            self.settings.capture_region = [px, py, pw, ph]
            save_settings(self.settings)
            self.worker.set_target_window(0)
            self.worker.update_settings(self.settings)
            self.overlay.sync_geometry_physical((px, py, pw, ph))
            self.overlay.set_show_region_border(True)
            self.bar.set_target_label(f"✂ {pw}×{ph}")
            self.bar.set_status_text(f"已锁定游戏区域 ({pw}×{ph})，开始翻译...")
            if was_running:
                self.worker.set_running(True)
            else:
                self.toggle_running()

        def _on_cancelled() -> None:
            if was_running:
                self.worker.set_running(True)

        self.region_selector.region_selected.connect(_on_selected)
        self.region_selector.cancelled.connect(_on_cancelled)
        self.region_selector.show()
        self.region_selector.raise_()
        self.region_selector.activateWindow()

    def select_window(self, hwnd: int, title: str) -> None:
        self.settings.capture_mode = "window"
        self.settings.capture_window_title = title
        save_settings(self.settings)
        self.worker.set_target_window(hwnd)
        self.worker.update_settings(self.settings)
        self.overlay.set_show_region_border(True)
        self.bar.set_target_label(f"🪟 {title}")
        self.bar.set_status_text(f"已锁定窗口：{title}")
        if not self._running:
            self.toggle_running()

    def on_language_changed(self, lang_code: str) -> None:
        self.overlay.clear_translations()
        self.settings.source_lang = lang_code
        save_settings(self.settings)
        self.worker.update_settings(self.settings)
        self.bar.set_status_text("已切换识别语言，正在重新识别当前画面...")

    def on_placement_changed(self, placement_code: str) -> None:
        self.overlay.clear_translations()
        self.settings.placement_mode = placement_code
        save_settings(self.settings)
        self.worker.update_settings(self.settings)

    def on_glass_theme_changed(self, glass_theme: str) -> None:
        self.settings.glass_theme = glass_theme
        save_settings(self.settings)
        self.overlay.update_settings(self.settings)

    def _collapse_to_orb(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen and not self._orb_positioned:
            avail = screen.availableGeometry()
            # Dock neatly to right edge, safely above bottom dock/taskbar
            self.orb.move(avail.right() - self.orb.width() - 18, avail.bottom() - self.orb.height() - 110)
            self._orb_positioned = True
        self.bar.hide()
        self.orb.show()
        self.orb.raise_()

    def _show_orb_menu(self, global_pos) -> None:
        menu = QMenu()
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
        act_expand = QAction("展开玻璃控制条", self)
        act_expand.triggered.connect(self._expand_from_orb)
        act_run = QAction("⏸ 暂停实时翻译 (F8)" if self._running else "▶ 开始实时翻译 (F8)", self)
        act_run.triggered.connect(self.toggle_running)
        act_vis = QAction("🙈 临时隐藏译文 (F9)" if self._overlay_visible else "👁 恢复显示译文 (F9)", self)
        act_vis.triggered.connect(self.toggle_overlay_visible)
        act_full = QAction("🖥 全屏任意页面翻译", self)
        act_full.triggered.connect(self.select_fullscreen)
        act_reg = QAction("✂ 框选指定区域 (F10)", self)
        act_reg.triggered.connect(self.open_region_selector)
        act_now = QAction("⚡ 立即翻译一次 (F11)", self)
        act_now.triggered.connect(self.force_translate_once)
        act_quit = QAction("✕ 退出程序", self)
        act_quit.triggered.connect(self.quit_app)
        for a in (act_expand, act_run, act_vis, act_full, act_reg, act_now):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_quit)
        menu.exec(global_pos)

    def _expand_from_orb(self) -> None:
        self.orb.hide()
        self.bar.show()
        self.bar.raise_()
        self.bar.activateWindow()

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self.pipeline, self.bar)
        dlg.settings_applied.connect(self._apply_new_settings)
        dlg.glossary_updated.connect(self.pipeline.translator.reload_glossary)
        dlg.cache_clear_requested.connect(self.pipeline.translator.cache.clear)
        dlg.exec()

    def _apply_new_settings(self, new_settings: AppSettings) -> None:
        self.settings = new_settings
        save_settings(self.settings)
        self.overlay.update_settings(self.settings)
        self.bar.sync_glass_theme(self.settings.glass_theme)
        self.bar.update_capture_exclusion(self.settings.exclude_from_capture)
        self.orb.update_capture_exclusion(self.settings.exclude_from_capture)
        self.worker.update_settings(self.settings)

    def _minimize_to_tray(self) -> None:
        self.bar.hide()
        self.tray.showMessage(
            "Switch 实时屏幕翻译器",
            "已最小化到系统托盘，实时翻译与快捷键 (F8/F9/F10/F11) 仍正常工作。",
            QSystemTrayIcon.MessageIcon.Information,
            2500,
        )

    def _restore_bar(self) -> None:
        self.orb.hide()
        self.bar.show()
        self.bar.raise_()
        self.bar.activateWindow()

    def quit_app(self) -> None:
        self._unregister_hotkeys()
        self.worker.stop()
        self.worker.wait(1500)
        self.overlay.close()
        self.bar.close()
        self.orb.close()
        self.tray.hide()
        self.app.quit()


def main() -> int:
    enable_per_monitor_dpi_awareness()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    controller = SwitchTranslatorApp(app)
    _ = controller
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
