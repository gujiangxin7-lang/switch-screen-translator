# Switch Screen Translator · iOS 液态玻璃全屏实时翻译器

> 开源协议：MIT | [💻 下载 Windows 免安装全屏原位穿透版 (Releases)](https://github.com/gujiangxin7-lang/switch-screen-translator/releases/latest) | [🌐 在线网页体验版 (GitHub Pages)](https://gujiangxin7-lang.github.io/switch-screen-translator/)

支持 **任意 Windows 页面与 Switch 游戏画面直接原位悬浮翻译**（不仅限于游戏，也支持在聊天软件、英文思考过程、浏览器、PDF、代码编辑器等任意界面上，直接在外文下方或旁边显示 iOS 液态玻璃简体中文翻译，自动忽略页面中的已有中文）。

## 推荐方式一：Windows 桌面全屏原位穿透版（直接浮在当前游戏/软件画面上）

由于浏览器安全沙箱禁止网页直接画在其它桌面程序上方，**要实现“玩游戏或看任意软件时，直接在当前画面外文旁边浮出中文且鼠标完全穿透”，请使用桌面版**：

1. 前往 **[Releases 最新版本](https://github.com/gujiangxin7-lang/switch-screen-translator/releases/latest)** 下载 `SwitchScreenTranslator_Win64_Portable.zip`（免安装 Python、免翻墙，已内置全部 7 语种本地 OCR 模型）。
2. 解压后双击 `SwitchScreenTranslator.exe` 即自动开启全屏任意页面实时翻译。
3. 支持点击顶部玻璃条 **「● 悬浮球」** 折叠为右下角 58×58 **iOS 液态玻璃悬浮球**（左键展开、右键快捷菜单、拖拽自动贴边），全局快捷键：
   - `F8`：暂停 / 继续实时翻译
   - `F9`：临时隐藏 / 显示桌面译文
   - `F10`：框选指定区域（如只翻译 Switch 采集卡窗口）
   - `F11`：立即识别翻译一次

## 方式二：在线网页版（无需下载，浏览器内共享屏幕 / 独立画中画悬浮窗）

打开：**https://gujiangxin7-lang.github.io/switch-screen-translator/**

## 核心特性

- **全页面通用 · 智能忽略中文**：自动过滤界面中的已有简体中文消息、菜单与小图标杂点，只针对英文/日文等外文弹出译文；适用于 Switch 采集卡画面、AI 对话英文思考过程、英文网页、软件界面等所有场景。
- **7 大主流语言完整支持**：日英混合（默认推荐）、日语、英语、西班牙语、俄语、韩语、葡萄牙语、法语、欧美多语自动。
- **iOS 液态玻璃自适应美学**：逐条检测译文背景明暗——浅色背景自动呈现冰透白毛玻璃 + 深炭黑字，暗色背景自动切换深邃毛玻璃 + 纯白字，并支持点击穿透与 Windows `WDA_EXCLUDEFROMCAPTURE` 零闪烁抓屏隔离。
- **国内免翻墙多引擎翻译**：桌面版默认 **微软 Bing（国内直连） → Google → 有道** 自动切换，内置本地缓存与游戏专有名词词库，也可接入 DeepSeek / 智谱 GLM / 通义千问 / OpenAI / 本地 Ollama。
