# VCS v1.1.9 (Virtual Cue System)

《虚环》「满月回」PC 无边框窗口下的纯视觉只读悬浮窗导播台：**纯本地 CPU 离线推理（零 API Key / 零内存读取 / 零注入 / 零模拟点击）、RSA-2048 离线签名校验的国内多源 OTA 自动热更新、`gamedata.json` 单一数据源、后台帧差自动同步（`F8 自动` / `F9 快照`）、6×6 芯盒求解器与日程/协议辅助决策**。

> 版本号规范：自 `v1.0.1` 起每次更新末位 `+1`，满 9 进 1（如 `1.0.9 → 1.1.0 → ... → 1.1.6 → 1.1.7`）。  
> 历史版本更新记录已拆至 [CHANGELOG.md](CHANGELOG.md)。

---

## 下载与安装（玩家指引）

- **下载地址**：前往 [GitHub Releases](https://github.com/Misaka-11736/VCS/releases/latest) 下载最新的 `VCS_v*_win64.zip`。
- **系统要求**：**Windows 10 / 11（64 位）**；Python 3.14 运行时不支持 Windows 7 / 8 / 8.1。
- **安装位置**：解压到非系统盘或桌面普通文件夹，**请勿放入 `Program Files` 等只读目录**，避免热更新与本地档案写入受阻。
- **游戏设置**：请将《虚环》设为 **无边框窗口 / 无边框全屏**。
- **首次启动提示（SmartScreen / UAC）**：
  - 本工具目前未购买商业代码签名证书；首次启动若弹出 **“Windows 已保护你的电脑”**，请点击 **更多信息 → 仍要运行**。
  - 为确保与提权游戏进程的热键兼容性，安装包保留 `uac_admin=True`，启动时会弹出管理员确认（UAC）。
- **单实例保护**：重复双击 `VCS.exe` 时，第二个进程会自动干净退出，不会双倍注册热键或误触发热更新回滚。

---

## 自动更新与安全机制

- **启动静默检查**：启动后在后台并发竞速查询官方更新节点（`raw.githubusercontent.com`、GitHub API + `cdn.jsdelivr.net@{commit_sha}`、`gh-proxy.com` 镜像兜底），避免单一代理陈旧缓存漏报新版；**绝不自动弹窗抢焦点**。可随时在系统托盘取消勾选 **「启动时自动检查更新」**。
- **RSA-2048 离线数字签名 + 严格白名单**：
  - `update_manifest.json` 必须通过内联在 `vcs_boot.py` 与 `updater.py` 中的 **RSA-2048 PKCS#1 v1.5 / SHA-256** 公钥验签，杜绝同源伪造与未授权篡改。
  - 禁用 manifest 内任意 `meta.url`，下载 URL 强制限制为官方仓库域名与路径前缀白名单；`vcs_boot.py` 仅通过严格白名单 `_HotpatchFinder` 加载允许的 8 个运行时模块，不再将 `hotpatch/` 注入 `sys.path`。
- **整包流式下载与防变砖**：重大版本整包采用 64KB 分块流式下载至 `.part` 并实时校验 SHA-256；PowerShell 覆盖脚本全量使用 `-LiteralPath` 与失败重试，全部成功后才清理 `hotpatch/` 与安装包，异常写入 `update_error.log`。
- **本地进度保留**：升级 `gamedata.json` 时自动合并保留本地已装备协议、等级/星级与设置开关；换盘成功后再同步根目录 `gamedata.json`。
- **隐私声明**：联网请求仅用于只读 HTTPS GET 获取公开清单与更新文件，**不上传任何截图、本地配置或玩家数据**。

---

## 快捷键与界面操作

| 热键 | 功能 | 说明 |
| :--- | :--- | :--- |
| `F8` | **自动** | 一键开关后台帧差自动同步（`AUTO:ON/OFF`，默认开启） |
| `F9` | **快照** | 手动拍一张快照立即分析当前游戏画面 |
| `F10` | **隐身** | 隐藏 / 显示悬浮窗（隐藏期间暂停帧差检测，可从托盘恢复） |
| `F11` | **折叠** | 在展开面板与迷你胶囊间切换（也支持 `[收起]` 按钮与双击窗口） |
| `Ctrl+F12` | **退出** | 注销热键、停止线程与定时器并干净退出 |

- **顶栏控件**：`教程`、`AUTO`、`底牌`（速填/接盘表单）、`⇄`（贴左/贴右停靠）、`↺`（新开一局重置底牌）、`收起`、`×`（退出）。
- **系统托盘菜单**：`显示/隐藏悬浮窗`、`傻瓜版使用教程`、`检查更新 / 立即更新`、`启动时自动检查更新`、`新开一局(清空底牌)`、`打开运行目录`、`录屏展示模式(允许OBS捕获)`、`退出`。

---

## 绿色合规与安全声明

- **纯视觉只读辅助**：仅通过截屏 + 本地 `onnxruntime` PP-OCRv5 与确定性算法输出文字/图表建议。
- **零内存读取 / 零进程注入 / 零封包修改 / 零模拟键鼠点击**。
- **防抢焦点**：启用 `WS_EX_NOACTIVATE` 与 `WindowDoesNotAcceptFocus`。
- **防截屏递归**：默认启用 `WDA_EXCLUDEFROMCAPTURE`（`0x11`），录屏展示时可在托盘切换为允许 OBS 捕获。

---

## 源码运行与项目结构

环境要求：Windows 10 / 11（64 位），Python 3.10+。

```bash
pip install -r requirements.txt
python vcs_boot.py
```

也可双击 `start_advisor.vbs` 启动（若存在 `dist\VCS\VCS.exe` 会优先启动打包版本，否则回退至 `vcs_boot.py`）。

- `vcs_boot.py`：启动入口（单实例互斥体 + RSA-2048 验签白名单热更新加载器）。
- `updater.py`：多源竞速检查、流式下载、签名校验与原子热更新应用器。
- `store.py` / `ocr_engine.py` / `vision_ocr.py` / `corebox_solver.py` / `schedule_solver.py` / `solver.py` / `xuhuan_advisor.py`：核心运行时模块。
- `gamedata.json`：紧凑单行游戏规则与实体库（~262 KB，随热更新持续校准）。
- `tools/check_hotpatch_compat.py`：基于 `tools/v115_packed_modules.json` 的热更新 import 兼容性校验工具。
- `publish_update.py` / `一键发布更新.bat`：作者离线签名（`--keygen` / `--sign`）、预检回滚与一键发版工具。
- 注：本项目采用 `unittest`（stdlib）与 GitHub Actions `windows-latest` CI（`.github/workflows/ci.yml`）验证语法、热更新兼容性与核心回归；历史大段文档已迁移至 [CHANGELOG.md](CHANGELOG.md)。

---

## 开源协议与致谢

本项目基于 [MIT License](LICENSE) 开源（`Copyright (c) 2026 Misaka-11736`）。

参考并致谢以下 MIT 开源社区项目：
- [`zhangchole/virtualCircle-Helper`](https://github.com/zhangchole/virtualCircle-Helper)
- [`UtsumiEr1c3/VCircle_optimizer`](https://github.com/UtsumiEr1c3/VCircle_optimizer)
- [`Tomiko111/xuhuan-planner`](https://github.com/Tomiko111/xuhuan-planner)
- `BV1P7SgzLEnS`（`Kira-Queen7/VCircle_CoreBox_Helper`）
- `BV1bNSJzLE3j`（`Tomiko111/xuhuan-planner`）

*免责声明：本项目为玩家社区独立开发的非官方开源辅助工具，与《虚环》及其官方团队无任何隶属或授权关系。所有本地分析仅供参考，请以游戏实际画面与机制为准。*
