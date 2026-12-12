# Switch Screen Translator · iOS 液态玻璃实时屏幕翻译器

> 开源协议：MIT | 在线免安装网页版：**[https://gujiangxin7-lang.github.io/switch-screen-translator/](https://gujiangxin7-lang.github.io/switch-screen-translator/)**

专为将 Switch 画面投屏/采集到电脑上游玩的玩家打造！支持 **浏览器点开即用（纯前端零后端）** 与 **Windows 桌面透明穿透版** 两种形态，实时识别屏幕上的主流外文，并以 **iOS 自适应透明液态玻璃** 紧贴在外文下方或旁边显示简体中文翻译。

## 在线网页版（推荐，无需安装任何软件）

直接打开：**https://gujiangxin7-lang.github.io/switch-screen-translator/**

1. 点击 **「📺 授权读取屏幕并实时翻译」**，选择你的 Switch 采集卡软件 / OBS / PotPlayer 窗口（或整个屏幕）。
2. 浏览器本地 WASM 引擎（PP-OCRv5/v4）直接在本机完成文字识别，**游戏画面不会上传到任何服务器**。
3. 右下角提供 **可拖拽 iOS 液态玻璃悬浮球**（点击展开透明玻璃悬浮窗，或切换顶部灵动胶囊），还支持一键点击 **「🪟 弹出桌面置顶悬浮窗」**（Chrome / Edge 画中画置顶），让中文译文浮在游戏窗口之上。

## 核心特性

- **7 大主流语言完整支持**：日英混合（Switch 推荐默认）、日语、英语、西班牙语、俄语、韩语、葡萄牙语、法语、欧美多语自动。
- **iOS 液态玻璃自适应美学**：逐条检测译文背景明暗——亮底游戏（如《动物森友会》）呈现冰透白毛玻璃 + 深炭黑字，暗底场景自动切换深邃毛玻璃 + 纯白字，无割裂感。
- **智能定位防遮挡**：优先紧贴外文下方显示；若下方有其他外文或贴近屏幕边缘，自动避让到右侧/左侧/上方，支持「智能避让 / 紧贴下方 / 紧贴右侧 / 覆盖原文」自由切换。
- **国内免翻墙友好**：
  - 网页版内置 PP-OCRv5/v4 ONNX 模型与 WASM 运行时（无外部 CDN 依赖），翻译自动按 **浏览器内置离线翻译 → MyMemory 直连 → Google → 自填国内 AI（DeepSeek / 智谱 GLM / 通义千问）** 切换。
  - 桌面版默认 **微软 Bing（国内直连） → Google → 有道** 自动切换。

## 本地运行桌面透明穿透版（可选）

如果希望译文直接鼠标穿透覆盖在全屏桌面游戏上（支持 Windows `WDA_EXCLUDEFROMCAPTURE` 零闪烁抓屏隔离与 `F8/F9/F10/F11` 全局快捷键）：

```bash
pip install -r requirements.txt
python desktop_app.py
```

或运行本地高速网页服务：

```bash
python web_app.py
```
