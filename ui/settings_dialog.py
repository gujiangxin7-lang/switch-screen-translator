"""Settings, custom game glossary editor, and screenshot preview test dialog."""

from __future__ import annotations

import cv2
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import (
    GLASS_THEMES,
    LANGUAGE_ORDER,
    LANGUAGE_PROFILES,
    PLACEMENT_MODES,
    SPEED_MODES,
    TRANSLATOR_ENGINES,
    AppSettings,
    load_glossary,
    save_glossary,
)
from core.pipeline import TranslationPipeline, render_annotated_preview

_DARK_DIALOG_QSS = """
QDialog {
    background-color: #0F172A;
    color: #F1F5F9;
    font-family: "Microsoft YaHei UI";
    font-size: 13px;
}
QTabWidget::pane {
    border: 1px solid #334155;
    border-radius: 8px;
    background-color: #1E293B;
    padding: 8px;
}
QTabBar::tab {
    background: #1E293B;
    color: #94A3B8;
    padding: 8px 16px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 4px;
}
QTabBar::tab:selected {
    background: #0284C7;
    color: #FFFFFF;
    font-weight: bold;
}
QLineEdit, QComboBox, QSpinBox, QTableWidget {
    background-color: #0F172A;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 5px 8px;
}
QPushButton {
    background-color: #0284C7;
    color: #FFFFFF;
    border: none;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: bold;
}
QPushButton:hover {
    background-color: #0369A1;
}
QPushButton#secondary {
    background-color: #334155;
}
QPushButton#secondary:hover {
    background-color: #475569;
}
QPushButton#danger {
    background-color: #B91C1C;
}
QCheckBox {
    spacing: 8px;
    color: #E2E8F0;
}
QLabel#hint {
    color: #94A3B8;
    font-size: 12px;
}
"""


class SettingsDialog(QDialog):
    """Tabbed preferences, glossary, and screenshot tester dialog."""

    settings_applied = pyqtSignal(AppSettings)
    glossary_updated = pyqtSignal()
    cache_clear_requested = pyqtSignal()

    def __init__(
        self,
        settings: AppSettings,
        pipeline: TranslationPipeline,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Switch 屏幕实时翻译器 · 设置")
        self.setMinimumSize(640, 520)
        self.setStyleSheet(_DARK_DIALOG_QSS)

        self._settings = AppSettings.from_dict(settings.to_dict())
        self._pipeline = pipeline

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        tabs.addTab(self._build_engine_tab(), "翻译与识别")
        tabs.addTab(self._build_style_tab(), "悬浮样式")
        tabs.addTab(self._build_glossary_tab(), "游戏术语表")
        tabs.addTab(self._build_test_tab(), "截图测试")

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("secondary")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存并生效")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    def _build_engine_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setSpacing(12)

        self.engine_combo = QComboBox()
        for code, label in TRANSLATOR_ENGINES.items():
            self.engine_combo.addItem(label, code)
        idx = self.engine_combo.findData(self._settings.translator_engine)
        if idx >= 0:
            self.engine_combo.setCurrentIndex(idx)
        form.addRow("翻译引擎：", self.engine_combo)

        self.speed_combo = QComboBox()
        for code, label in SPEED_MODES.items():
            self.speed_combo.addItem(label, code)
        sidx = self.speed_combo.findData(self._settings.speed_mode)
        if sidx >= 0:
            self.speed_combo.setCurrentIndex(sidx)
        form.addRow("识别性能档位：", self.speed_combo)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(200, 3000)
        self.interval_spin.setSingleStep(50)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setValue(self._settings.interval_ms)
        form.addRow("屏幕检测间隔：", self.interval_spin)

        self.diff_spin = QSpinBox()
        self.diff_spin.setRange(1, 20)
        self.diff_spin.setValue(max(1, int(round(self._settings.diff_threshold))))
        self.diff_spin.setToolTip("数值越小越灵敏，数值越大越省 CPU（推荐 2~4）")
        form.addRow("画面变化灵敏度：", self.diff_spin)

        self.merge_chk = QCheckBox("智能合并同一对话框内的多行句子（推荐开启）")
        self.merge_chk.setChecked(self._settings.merge_paragraphs)
        form.addRow("", self.merge_chk)

        self.furigana_chk = QCheckBox("自动过滤日语汉字上方振假名（减少干扰）")
        self.furigana_chk.setChecked(self._settings.filter_furigana)
        form.addRow("", self.furigana_chk)

        llm_hint = QLabel("可选：当翻译引擎选择“AI 大模型”时生效（支持 DeepSeek / 通义千问 / OpenAI / 本地 Ollama）")
        llm_hint.setObjectName("hint")
        llm_hint.setWordWrap(True)
        form.addRow(llm_hint)

        self.llm_url_edit = QLineEdit(self._settings.llm_base_url)
        self.llm_url_edit.setPlaceholderText("例如 https://api.deepseek.com/v1 或 http://127.0.0.1:11434/v1")
        form.addRow("LLM API 地址：", self.llm_url_edit)

        self.llm_key_edit = QLineEdit(self._settings.llm_api_key)
        self.llm_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.llm_key_edit.setPlaceholderText("输入 API Key（本地 Ollama 可留空）")
        form.addRow("API Key：", self.llm_key_edit)

        self.llm_model_edit = QLineEdit(self._settings.llm_model)
        self.llm_model_edit.setPlaceholderText("例如 deepseek-chat / qwen-turbo / gpt-4o-mini")
        form.addRow("模型名称：", self.llm_model_edit)

        clear_btn = QPushButton("清空本地翻译缓存")
        clear_btn.setObjectName("secondary")
        clear_btn.clicked.connect(self._on_clear_cache)
        form.addRow("翻译缓存：", clear_btn)

        return w

    def _build_style_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setSpacing(14)

        self.glass_theme_combo = QComboBox()
        for code, label in GLASS_THEMES.items():
            self.glass_theme_combo.addItem(label, code)
        gidx = self.glass_theme_combo.findData(self._settings.glass_theme)
        if gidx >= 0:
            self.glass_theme_combo.setCurrentIndex(gidx)
        form.addRow("iOS 透明玻璃风格：", self.glass_theme_combo)

        self.font_scale_slider = QSlider(Qt.Orientation.Horizontal)
        self.font_scale_slider.setRange(70, 160)
        self.font_scale_slider.setValue(int(round(self._settings.font_scale * 100)))
        self.font_scale_lbl = QLabel(f"{self.font_scale_slider.value()}%")
        self.font_scale_slider.valueChanged.connect(lambda v: self.font_scale_lbl.setText(f"{v}%"))
        fs_row = QHBoxLayout()
        fs_row.addWidget(self.font_scale_slider)
        fs_row.addWidget(self.font_scale_lbl)
        form.addRow("译文字号缩放：", fs_row)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(45, 96)
        self.opacity_slider.setValue(int(round(self._settings.bg_opacity * 100)))
        self.opacity_lbl = QLabel(f"{self.opacity_slider.value()}%")
        self.opacity_slider.valueChanged.connect(lambda v: self.opacity_lbl.setText(f"{v}%"))
        op_row = QHBoxLayout()
        op_row.addWidget(self.opacity_slider)
        op_row.addWidget(self.opacity_lbl)
        form.addRow("译文底框不透明度：", op_row)

        self.show_box_chk = QCheckBox("在识别到的外文周围显示淡蓝色定位框")
        self.show_box_chk.setChecked(self._settings.show_source_box)
        form.addRow("", self.show_box_chk)

        self.exclude_cap_chk = QCheckBox("开启 Windows 抓屏隔离（强烈推荐：防止翻译结果干扰识别，且零闪烁）")
        self.exclude_cap_chk.setChecked(self._settings.exclude_from_capture)
        form.addRow("", self.exclude_cap_chk)

        tip = QLabel(
            "快捷键说明：\n"
            "• F8：暂停 / 继续实时翻译\n"
            "• F9：临时隐藏 / 显示桌面译文\n"
            "• F10：重新框选 Switch 游戏画面区域\n"
            "• F11：立即识别并翻译当前画面"
        )
        tip.setObjectName("hint")
        form.addRow("全局快捷键：", tip)

        return w

    def _build_glossary_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        hint = QLabel("可自定义当前 Switch 游戏的专有名词（角色名、地名、道具名），命中后将 0 延迟精准替换：")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.glossary_table = QTableWidget(0, 2)
        self.glossary_table.setHorizontalHeaderLabels(["外文原文", "简体中文译名"])
        self.glossary_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        glossary = load_glossary()
        for k, v in glossary.items():
            row = self.glossary_table.rowCount()
            self.glossary_table.insertRow(row)
            self.glossary_table.setItem(row, 0, QTableWidgetItem(k))
            self.glossary_table.setItem(row, 1, QTableWidgetItem(v))
        layout.addWidget(self.glossary_table)

        row_btns = QHBoxLayout()
        add_btn = QPushButton("+ 添加词条")
        add_btn.clicked.connect(self._add_glossary_row)
        del_btn = QPushButton("删除选中")
        del_btn.setObjectName("danger")
        del_btn.clicked.connect(self._del_glossary_row)
        row_btns.addWidget(add_btn)
        row_btns.addWidget(del_btn)
        row_btns.addStretch()
        layout.addLayout(row_btns)
        return w

    def _build_test_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        top = QHBoxLayout()
        self.test_lang_combo = QComboBox()
        for code in LANGUAGE_ORDER:
            self.test_lang_combo.addItem(LANGUAGE_PROFILES[code].label, code)
        idx = self.test_lang_combo.findData(self._settings.source_lang)
        if idx >= 0:
            self.test_lang_combo.setCurrentIndex(idx)

        self.test_place_combo = QComboBox()
        for code, label in PLACEMENT_MODES.items():
            self.test_place_combo.addItem(label, code)
        pidx = self.test_place_combo.findData(self._settings.placement_mode)
        if pidx >= 0:
            self.test_place_combo.setCurrentIndex(pidx)

        pick_btn = QPushButton("选择游戏截图测试")
        pick_btn.clicked.connect(self._on_pick_test_image)
        top.addWidget(self.test_lang_combo, 2)
        top.addWidget(self.test_place_combo, 2)
        top.addWidget(pick_btn, 1)
        layout.addLayout(top)

        self.test_status = QLabel("请选择任意 Switch 游戏截图，快速验证多语言识别与定位翻译效果。")
        self.test_status.setObjectName("hint")
        layout.addWidget(self.test_status)

        self.test_preview = QLabel("预览区")
        self.test_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.test_preview.setMinimumHeight(300)
        self.test_preview.setStyleSheet("background-color: #020617; border: 1px solid #334155; border-radius: 8px;")
        layout.addWidget(self.test_preview, 1)
        return w

    def _add_glossary_row(self) -> None:
        row = self.glossary_table.rowCount()
        self.glossary_table.insertRow(row)
        self.glossary_table.setItem(row, 0, QTableWidgetItem(""))
        self.glossary_table.setItem(row, 1, QTableWidgetItem(""))
        self.glossary_table.editItem(self.glossary_table.item(row, 0))

    def _del_glossary_row(self) -> None:
        row = self.glossary_table.currentRow()
        if row >= 0:
            self.glossary_table.removeRow(row)

    def _on_clear_cache(self) -> None:
        self.cache_clear_requested.emit()
        QMessageBox.information(self, "已完成", "本地翻译缓存已清空。")

    def _on_pick_test_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择游戏截图",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.webp)",
        )
        if not path:
            return
        # Handle Unicode paths on Windows safely via np.fromfile + cv2.imdecode
        import numpy as np

        data = np.fromfile(path, dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img is None:
            QMessageBox.warning(self, "读取失败", "无法解码所选图片文件。")
            return

        lang = self.test_lang_combo.currentData()
        place = self.test_place_combo.currentData()
        self.test_status.setText("正在识别并翻译，请稍候...")
        self.repaint()

        res = self._pipeline.process_image(img, source_lang=lang, placement_mode=place)
        annotated = render_annotated_preview(
            img,
            res,
            show_source_box=self._settings.show_source_box,
            bg_opacity=self._settings.bg_opacity,
            glass_theme=self._settings.glass_theme,
        )
        rgb = cv2.cvtColor(annotated, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
        pix = QPixmap.fromImage(qimg).scaled(
            self.test_preview.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.test_preview.setPixmap(pix)
        self.test_status.setText(
            f"识别 {len(res.items)} 处外文 · OCR {res.ocr_ms:.0f}ms · 翻译 {res.translate_ms:.0f}ms · 引擎: {res.engine_used or '缓存'}"
        )

    def _on_save(self) -> None:
        self._settings.translator_engine = self.engine_combo.currentData()
        self._settings.speed_mode = self.speed_combo.currentData()
        self._settings.interval_ms = self.interval_spin.value()
        self._settings.diff_threshold = float(self.diff_spin.value())
        self._settings.merge_paragraphs = self.merge_chk.isChecked()
        self._settings.filter_furigana = self.furigana_chk.isChecked()
        self._settings.llm_base_url = self.llm_url_edit.text().strip()
        self._settings.llm_api_key = self.llm_key_edit.text().strip()
        self._settings.llm_model = self.llm_model_edit.text().strip()

        self._settings.glass_theme = self.glass_theme_combo.currentData()
        self._settings.font_scale = self.font_scale_slider.value() / 100.0
        self._settings.bg_opacity = self.opacity_slider.value() / 100.0
        self._settings.show_source_box = self.show_box_chk.isChecked()
        self._settings.exclude_from_capture = self.exclude_cap_chk.isChecked()

        new_glossary = {}
        for r in range(self.glossary_table.rowCount()):
            k_item = self.glossary_table.item(r, 0)
            v_item = self.glossary_table.item(r, 1)
            k = k_item.text().strip() if k_item else ""
            v = v_item.text().strip() if v_item else ""
            if k and v:
                new_glossary[k] = v
        save_glossary(new_glossary)
        self.glossary_updated.emit()

        self.settings_applied.emit(self._settings)
        self.accept()
