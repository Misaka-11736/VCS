# VCS (Virtual Cue System) v1.0.0

《虚环》「满月回」近未来虚拟演出导播台 · 机能风半自动视觉战术 HUD。

按下热键后自动截取当前画面，交由多模态视觉大模型分析，在屏幕悬浮窗上以极简高亮文本输出可执行的排程、排布与复盘建议。

---

## 绿色合规与安全声明

> **本项目为纯视觉辅助工具，仅通过只读截屏 + 多模态大模型返回文字建议，绝不触碰游戏本体。**
>
> - **零内存读取**：不扫描、不读取游戏进程内存
> - **零进程注入**：不注入 DLL、不挂钩任何游戏函数
> - **零封包修改**：不拦截、不篡改任何网络通信
> - **零模拟键鼠点击**：所有游戏内操作均由玩家手动完成
> - **防抢焦点**：窗口启用 `WS_EX_NOACTIVATE`，悬浮展示与切换时不打断游戏输入焦点
> - **防截屏递归**：窗口启用 `WDA_EXCLUDEFROMCAPTURE`，自身 HUD 不会被截进发给大模型的截图（也便于录屏/直播隐藏面板）

---

## 运行环境与游戏设置提醒

- **操作系统**：Windows 10 / 11（64 位）
- **游戏显示模式**：请先将《虚环》设置为 **无边框窗口 / 无边框全屏**（独占全屏下悬浮窗可能无法置顶显示）
- **管理员权限（UAC）**：`VCS.exe` 启动时会请求管理员权限提权，确保游戏以高权限运行时全局热键（`F8` / `F9` / `F10` / `Ctrl+F12`）仍可可靠响应
- **绿色解压使用**：从 Release 下载压缩包后，请将整个 `VCS` 文件夹完整解压再双击 `VCS.exe`，不要单独移走 `VCS.exe`

---

## 快速上手：3 步获取免费智谱 API Key

默认对接智谱开放平台免费多模态模型 `glm-4.6v-flash`，无需自备显卡，零成本即可上手：

1. **注册并登录**：浏览器打开智谱开放平台 [`https://open.bigmodel.cn`](https://open.bigmodel.cn) → 点击页面右上角 **「注册 / 登录」**，用手机号验证码一键登录。
2. **新建并复制 API Key**：登录后点击右上角 **「控制台」** → 进入顶栏/侧栏的 **「API 密钥」** 页面 → 点击 **「添加新的 API Key」** → 点击新密钥右侧的 **「复制」** 按钮。
3. **首次启动粘贴接入**：双击运行 `VCS.exe`（弹出 Windows UAC 提示点 **「是」**）→ 在自动弹出的深空青色 `◈ VCS // ACCESS KEY CONFIG` 窗口输入框中按 `Ctrl+V` 粘贴密钥 → 点击 **「确认接入」**。密钥会自动写入 **`VCS.exe` 同级目录的 `config.json`**，以后启动直接进入 HUD，无需再填。

---

## 快捷键与界面操作

### 全局热键

| 热键 | 功能 | 说明 |
| :--- | :--- | :--- |
| `F8` | **稳健排程 `STEADY`** | 偏向防爆压、保【队伍同接】、留出【才艺勋章】排程余量的稳健最优解 |
| `F9` | **极限压榨 `OVERDRIVE`** | 激进贴近爆压红线、尝试双排与边界收益的高风险极限策略 |
| `F10` | **隐身切换** | 一键隐藏 / 显示悬浮窗（后台常驻，热键随时可用） |
| `Ctrl+F12` | **彻底退出** | 安全注销热键并完全关闭程序 |

### 悬浮窗与系统托盘

- **标题栏折叠 `[—]`**：收起/展开建议正文区，仅保留精简顶栏
- **标题栏关闭 `[×]`**：直接彻底退出程序
- **拖拽移动**：按住顶栏空白区域可自由拖动悬浮窗位置
- **系统托盘右键菜单**（任务栏右下角 VCS 图标）：
  - **显示/隐藏悬浮窗**
  - **修改 API Key**
  - **打开配置目录**（快速定位 `config.json` 所在文件夹）
  - **退出**

---

## 战术覆盖范围（「满月回」二测规则）

- **底层胜负判定**：优先守住全队共享【队伍同接】血条不归零，撑满 3 回合后比拼【爆点】数量
- **日程排程**：赛前目标取舍、全队【感知】开格评估、单人【逻辑】/【意志】收益判断、单日双排【训练+直播】防爆压控制
- **芯盒矩阵**：主力【战斗机体】相邻增益核对、【特殊格】条件检查、【闪闪发光】覆盖最大化排布建议
- **赛后结算 / 中继空间**：败局原因定位（同接归零 vs 爆发不足）及留卡优先级推荐

---

## 进阶配置：切换任意 OpenAI Vision 兼容模型

1. 右键点击系统托盘图标，选择 **「打开配置目录」**。
2. 用记事本或代码编辑器打开与 `VCS.exe` 同目录的 `config.json`（格式可参考 `config.example.json`）：

```json
{
  "api_key": "你的API密钥",
  "base_url": "https://open.bigmodel.cn/api/paas/v4/",
  "model": "glm-4.6v-flash"
}
```

3. 将 `base_url`、`model`、`api_key` 替换为任意兼容 OpenAI Chat Completions 视觉接口的服务即可（例如通义千问 **Qwen2.5-VL**、**GPT-4o**、**Gemini** 的 OpenAI 兼容端点等）。保存后重启 `VCS.exe` 生效。

> **安全提示**：`config.json` 包含你的私人 API Key，请勿上传至公开仓库或随截图/压缩包分享给他人。

---

## 源码运行与自行打包

### 1. 安装依赖

需要 Python 3.10+（推荐 64 位 Windows 环境）：

```bash
pip install mss pillow keyboard PySide6 openai
```

### 2. 从源码运行

```bash
python xuhuan_advisor.py
```

首次启动同样会弹出 API Key 配置窗口，或提前将 `config.example.json` 复制为 `config.json` 并填入密钥。也可以双击仓库中的 `start_advisor.vbs` 以管理员权限无黑框启动。

### 3. 使用 PyInstaller 打包

```bash
pip install pyinstaller
python -m PyInstaller --noconfirm --onedir --noconsole --uac-admin --name VCS --icon=app.ico --add-data "app.ico;." ^
  --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.QtWebEngineQuick --exclude-module PySide6.QtQml ^
  --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQuickWidgets ^
  --exclude-module PySide6.QtPdf --exclude-module PySide6.QtPdfWidgets ^
  --exclude-module PySide6.Qt3DCore --exclude-module PySide6.Qt3DRender ^
  --exclude-module PySide6.Qt3DInput --exclude-module PySide6.Qt3DLogic ^
  --exclude-module PySide6.Qt3DExtras --exclude-module PySide6.Qt3DAnimation ^
  --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtMultimediaWidgets ^
  --exclude-module PySide6.QtCharts --exclude-module PySide6.QtDataVisualization ^
  --exclude-module PySide6.QtDesigner --exclude-module PySide6.QtHelp ^
  --exclude-module PySide6.QtSql --exclude-module PySide6.QtSvgWidgets ^
  --exclude-module PySide6.QtTest --exclude-module PySide6.QtXml ^
  --exclude-module tkinter --exclude-module unittest --exclude-module pydoc ^
  --exclude-module torch --exclude-module cv2 --exclude-module numpy ^
  --exclude-module matplotlib --exclude-module scipy --exclude-module pandas ^
  xuhuan_advisor.py
```

打包完成后可在 `dist/VCS/` 中找到 `VCS.exe`，建议将 `README.md` 与 `config.example.json` 一并拷贝入发布目录（切勿打包个人的 `config.json`）。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。

`Copyright (c) 2026 Misaka-11736`

---

*免责声明：本项目为玩家社区独立开发的非官方开源辅助工具，与《虚环》及其官方团队无任何隶属或授权关系。大模型分析结果仅供参考，请以游戏实际机制与画面为准。*
