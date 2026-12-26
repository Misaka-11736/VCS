"""VCS (Virtual Cue System) — 《虚环》极简截图战术导播悬浮窗（只读截屏 + 多模态大模型指导）。

安全声明：本工具仅截取屏幕画面并发送给大模型获取文字建议，
严禁且不包含任何模拟键鼠点击、进程注入或内存读取代码。

安装依赖：
    pip install mss pillow keyboard PySide6 openai

配置说明（自动读写运行目录 config.json）：
    默认 base_url: https://open.bigmodel.cn/api/paas/v4/
    默认 model:    glm-4.6v-flash
    首次启动或 api_key 为空时会自动弹出输入框，粘贴确认后写入 config.json。

全局热键：
    F8       稳健最优解
    F9       激进/极限测 Bug 模式
    F10      隐藏/显示悬浮窗
    Ctrl+F12 彻底退出程序

界面操作：
    右上角醒目 × 按钮可直接彻底退出；系统托盘右键支持「显示/隐藏悬浮窗」「修改 API Key」「打开配置目录」「退出」。
    源码模式下可通过 start_advisor.vbs 提权静默运行 pythonw.exe（全程无黑框）。

注意事项：
    如果《虚环》以管理员权限运行，请以管理员权限启动本工具，否则 keyboard 可能收不到热键。
"""

import base64
import ctypes
from ctypes import wintypes
import html
import io
import json
import math
import os
import re
import sys
import threading

import keyboard
import mss
from openai import OpenAI
from PIL import Image
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from prompt import MODE_AGGRESSIVE, MODE_STEADY, SYSTEM_PROMPT

def resource_path(rel: str) -> str:
    """返回只读打包资源路径（兼容 PyInstaller _MEIPASS 与源码运行）。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def app_dir() -> str:
    """返回可写应用目录（frozen 时为 exe 所在目录，否则为脚本目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_PATH = os.path.join(app_dir(), "config.json")
DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4/"
DEFAULT_MODEL = "glm-4.6v-flash"

config = {"api_key": "", "base_url": DEFAULT_BASE_URL, "model": DEFAULT_MODEL}
MODES = {
    "steady": ("稳健", MODE_STEADY),
    "aggressive": ("激进", MODE_AGGRESSIVE),
}

_client = None
busy = False


def load_config() -> dict:
    """读取同目录 config.json；缺失或损坏时回退默认值。"""
    if not os.path.exists(CONFIG_PATH):
        return {"api_key": "", "base_url": DEFAULT_BASE_URL, "model": DEFAULT_MODEL}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("invalid config")
        return {
            "api_key": str(data.get("api_key", "")).strip(),
            "base_url": str(data.get("base_url", "")).strip() or DEFAULT_BASE_URL,
            "model": str(data.get("model", "")).strip() or DEFAULT_MODEL,
        }
    except Exception:
        return {"api_key": "", "base_url": DEFAULT_BASE_URL, "model": DEFAULT_MODEL}


def save_config(cfg: dict) -> None:
    """将配置持久化写入 config.json。"""
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


HUD_WIDTH = 396
HUD_CHAMFER = 14.0
THEME = {
    "steady": {
        "accent": "#00F0FF",
        "sub": "#7B61FF",
        "hl": "#00F0FF",
        "badge": "STEADY",
        "badge_bg": "rgba(0, 240, 255, 32)",
        "sep": (123, 97, 255, 70),
    },
    "aggressive": {
        "accent": "#FF2A6D",
        "sub": "#FF8FA3",
        "hl": "#FF8FA3",
        "badge": "OVERDRIVE",
        "badge_bg": "rgba(255, 42, 109, 42)",
        "sep": (255, 42, 109, 80),
    },
}
HIGHLIGHT_RE = re.compile(
    r"(【[^】]+】"
    r"|\[[^\]]+\]"
    r"|第\s*\d+\s*行(?:\s*第\s*\d+\s*列)?"
    r"|第\s*\d+\s*[列格层回合天周张]"
    r"|[+-]?\d+(?:\.\d+)?(?:\s*[%星格级万分])?)"
)


def format_hud_html(raw_text: str, mode: str) -> str:
    """转义后用单次正则高亮标签与坐标数字，避免二次匹配颜色码。"""
    hl = THEME.get(mode, THEME["steady"])["hl"]
    escaped = html.escape(raw_text)
    highlighted = HIGHLIGHT_RE.sub(
        lambda m: f'<span style="color:{hl}; font-weight:600;">{m.group(0)}</span>',
        escaped,
    ).replace("\n", "<br>")
    return f'<p style="line-height:145%; margin:0; color:#EEF2FF;">{highlighted}</p>'


def build_chamfer_path(x0: float, y0: float, x1: float, y1: float, c: float) -> QPainterPath:
    """构建左上与右下斜切角的六边形机能面板路径。"""
    path = QPainterPath()
    path.moveTo(x0 + c, y0)
    path.lineTo(x1, y0)
    path.lineTo(x1, y1 - c)
    path.lineTo(x1 - c, y1)
    path.lineTo(x0, y1)
    path.lineTo(x0, y0 + c)
    path.closeSubpath()
    return path


class ApiKeyDialog(QDialog):
    """与 HUD 同风格的深空暗色切角 API Key 输入弹窗。"""

    def __init__(self, current_key: str) -> None:
        super().__init__()
        self._drag_offset = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowIcon(QApplication.windowIcon())
        self.setFixedSize(420, 168)

        title = QLabel(
            '<span style="color:#00F0FF;">◈</span> VCS '
            '<span style="color:#7B61FF;">//</span> ACCESS KEY CONFIG'
        )
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setStyleSheet(
            "font-family: 'Consolas', 'Segoe UI', 'Microsoft YaHei UI';"
            " font-size: 12px; font-weight: bold; color: #E2E8F0; background: transparent;"
        )
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        desc = QLabel("粘贴 API Key（确认后自动持久化至 config.json）：")
        desc.setStyleSheet(
            "font-family: 'Microsoft YaHei UI', 'Segoe UI';"
            " font-size: 12px; color: #94A3B8; background: transparent;"
        )
        desc.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.edit = QLineEdit(current_key)
        self.edit.setPlaceholderText("sk-... / 智谱 API Key")
        self.edit.setStyleSheet(
            "QLineEdit { background: #131826; color: #EEF2FF;"
            " border: 1px solid rgba(0, 240, 255, 120); border-radius: 3px;"
            " padding: 7px 10px; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 13px;"
            " selection-background-color: #00F0FF; selection-color: #0D101A; }"
            "QLineEdit:focus { border: 1px solid #00F0FF; }"
        )
        self.edit.returnPressed.connect(self.accept)

        btn_cancel = QPushButton("取消")
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.setStyleSheet(
            "QPushButton { background: rgba(100, 116, 139, 32); color: #94A3B8;"
            " border: 1px solid rgba(100, 116, 139, 110); border-radius: 3px;"
            " padding: 5px 16px; font-family: 'Microsoft YaHei UI'; font-size: 12px; }"
            "QPushButton:hover { background: rgba(100, 116, 139, 64); color: #EEF2FF; }"
        )
        btn_cancel.clicked.connect(self.reject)

        btn_ok = QPushButton("确认接入")
        btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ok.setDefault(True)
        btn_ok.setStyleSheet(
            "QPushButton { background: rgba(0, 240, 255, 32); color: #00F0FF;"
            " border: 1px solid #00F0FF; border-radius: 3px;"
            " padding: 5px 18px; font-family: 'Microsoft YaHei UI'; font-size: 12px; font-weight: bold; }"
            "QPushButton:hover { background: rgba(0, 240, 255, 72); color: #FFFFFF; }"
        )
        btn_ok.clicked.connect(self.accept)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(btn_cancel)
        btn_row.addSpacing(8)
        btn_row.addWidget(btn_ok)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(desc)
        layout.addWidget(self.edit)
        layout.addStretch()
        layout.addLayout(btn_row)

        geo = QApplication.primaryScreen().availableGeometry()
        self.move(geo.center().x() - self.width() // 2, geo.center().y() - self.height() // 2)
        self.edit.setFocus()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x0, y0, x1, y1 = 2.0, 2.0, self.width() - 2.0, self.height() - 2.0
        c = 12.0
        path = build_chamfer_path(x0, y0, x1, y1, c)
        painter.fillPath(path, QColor(13, 16, 26, 245))
        painter.setPen(QPen(QColor(0, 240, 255, 195), 1.5))
        painter.drawPath(path)

        tick = QPen(QColor("#00F0FF"), 2.0)
        tick.setCapStyle(Qt.PenCapStyle.SquareCap)
        painter.setPen(tick)
        painter.drawLine(QPointF(x1 - 12, y0), QPointF(x1, y0))
        painter.drawLine(QPointF(x1, y0), QPointF(x1, y0 + 12))
        painter.drawLine(QPointF(x0, y1 - 12), QPointF(x0, y1))
        painter.drawLine(QPointF(x0, y1), QPointF(x0 + 12, y1))
        painter.drawLine(QPointF(x0, y0 + c + 6), QPointF(x0, y0 + c))
        painter.drawLine(QPointF(x0, y0 + c), QPointF(x0 + c, y0))
        painter.drawLine(QPointF(x0 + c, y0), QPointF(x0 + c + 8, y0))
        painter.drawLine(QPointF(x1, y1 - c - 6), QPointF(x1, y1 - c))
        painter.drawLine(QPointF(x1, y1 - c), QPointF(x1 - c, y1))
        painter.drawLine(QPointF(x1 - c, y1), QPointF(x1 - c - 8, y1))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)


def prompt_api_key(current_key: str) -> tuple[str, bool]:
    """弹出机能风深空暗色置顶输入框供粘贴 API Key。"""
    dlg = ApiKeyDialog(current_key)
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return dlg.edit.text().strip(), True
    return "", False


def make_icon() -> QIcon:
    """纯代码生成 64x64 机能风深空切角托盘/窗口图标。"""
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = build_chamfer_path(3.0, 3.0, 61.0, 61.0, 12.0)
    painter.fillPath(path, QColor(13, 16, 26, 248))
    painter.setPen(QPen(QColor("#00F0FF"), 3.0))
    painter.drawPath(path)
    painter.setPen(QColor("#00F0FF"))
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(33)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "虚")
    painter.end()
    return QIcon(pix)


def grab_screen_b64() -> str:
    """截取主屏并压缩为 1080p 以内的 JPEG base64 字符串。"""
    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[1])
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    img.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def apply_win32(hwnd: int) -> None:
    """设置不抢焦点、置顶工具窗，并从截图中排除自身（失败则忽略）。"""
    try:
        user32 = ctypes.windll.user32
        gwl_exstyle = -20
        ws_ex_topmost = 0x00000008
        ws_ex_toolwindow = 0x00000080
        ws_ex_noactivate = 0x08000000
        wda_exclude_from_capture = 0x00000011

        get_long = user32.GetWindowLongPtrW
        set_long = user32.SetWindowLongPtrW
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long.restype = ctypes.c_ssize_t

        style = get_long(hwnd, gwl_exstyle)
        set_long(hwnd, gwl_exstyle, style | ws_ex_noactivate | ws_ex_toolwindow | ws_ex_topmost)
        user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), wintypes.DWORD(wda_exclude_from_capture))
    except Exception:
        pass


class Bridge(QObject):
    trigger = Signal(str)
    toggle = Signal()
    text = Signal(str)
    done = Signal()
    quit_sig = Signal()


class _StatusDot(QWidget):
    """左上角状态呼吸灯圆点。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(12, 12)
        self._color = QColor("#00F0FF")
        self._glow = 0.7
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_state(self, color_hex: str, glow: float) -> None:
        self._color = QColor(color_hex)
        self._glow = glow
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        halo = QColor(self._color)
        halo.setAlpha(int(45 + 115 * self._glow))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, 5.5, 5.5)
        core = QColor(self._color)
        core.setAlpha(int(175 + 80 * self._glow))
        painter.setBrush(core)
        painter.drawEllipse(center, 3.0, 3.0)


def _make_keycap(key: str, desc: str) -> QWidget:
    wrap = QWidget()
    wrap.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    row = QHBoxLayout(wrap)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)

    cap = QLabel(key)
    cap.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    cap.setStyleSheet(
        "background: rgba(100, 116, 139, 26); color: #94A3B8;"
        " border: 1px solid rgba(100, 116, 139, 85);"
        " border-bottom: 2px solid rgba(100, 116, 139, 135);"
        " border-radius: 3px; padding: 0px 4px;"
        " font-family: 'Consolas', 'Segoe UI'; font-size: 10px; font-weight: bold;"
    )

    text = QLabel(desc)
    text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    text.setStyleSheet(
        "background: transparent; color: #64748B;"
        " font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 11px;"
    )

    row.addWidget(cap)
    row.addWidget(text)
    return wrap


class Overlay(QWidget):
    def __init__(self, model_name: str, on_close) -> None:
        super().__init__()
        self._drag_offset = None
        self.mode = "steady"
        self.is_loading = False
        self.collapsed = False
        self._phase = 0.0
        self._raw_text = ""

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedWidth(HUD_WIDTH)

        # 顶部导播栏（整栏可拖拽，右侧按钮除外）
        self.header_widget = QWidget()
        self.header_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        header_row = QHBoxLayout(self.header_widget)
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)

        self.status_dot = _StatusDot(self.header_widget)
        self.title_label = QLabel()
        self.title_label.setTextFormat(Qt.TextFormat.RichText)
        self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.title_label.setStyleSheet(
            "background: transparent; color: #E2E8F0;"
            " font-family: 'Consolas', 'Segoe UI', 'Microsoft YaHei UI';"
            " font-size: 12px; font-weight: bold;"
        )

        self.mode_badge = QLabel()
        self.mode_badge.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.mode_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.mode_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.collapse_btn = QPushButton("—")
        self.collapse_btn.setFixedSize(22, 18)
        self.collapse_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collapse_btn.setToolTip("折叠/展开面板")
        self.collapse_btn.setStyleSheet(
            "QPushButton { background: rgba(100, 116, 139, 32); color: #94A3B8;"
            " border: 1px solid rgba(100, 116, 139, 90); border-radius: 2px;"
            " font-family: 'Consolas', 'Segoe UI'; font-size: 11px; font-weight: bold; padding-bottom: 1px; }"
            "QPushButton:hover { background: rgba(0, 240, 255, 45); color: #00F0FF;"
            " border-color: #00F0FF; }"
        )
        self.collapse_btn.clicked.connect(self.toggle_collapse)

        self.close_btn = QPushButton("×")
        self.close_btn.setFixedSize(22, 18)
        self.close_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("彻底退出 (Ctrl+F12)")
        self.close_btn.setStyleSheet(
            "QPushButton { background: rgba(100, 116, 139, 32); color: #94A3B8;"
            " border: 1px solid rgba(100, 116, 139, 90); border-radius: 2px;"
            " font-family: 'Consolas', 'Segoe UI'; font-size: 13px; font-weight: bold; padding-bottom: 2px; }"
            "QPushButton:hover { background: #FF2A6D; color: #FFFFFF; border-color: #FF2A6D; }"
        )
        self.close_btn.clicked.connect(on_close)

        header_row.addWidget(self.status_dot)
        header_row.addWidget(self.title_label)
        header_row.addStretch()
        header_row.addWidget(self.mode_badge)
        header_row.addWidget(self.collapse_btn)
        header_row.addWidget(self.close_btn)

        # 中部策略指令区 + 底部键位徽章栏（折叠时整体隐藏）
        self.body_container = QWidget()
        self.body_container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        body_layout = QVBoxLayout(self.body_container)
        body_layout.setContentsMargins(0, 6, 0, 0)
        body_layout.setSpacing(8)

        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setFixedWidth(364)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.label.setStyleSheet(
            "background: transparent; color: #EEF2FF;"
            " font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 13px;"
        )

        self.footer_widget = QWidget()
        self.footer_widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.footer_widget.setStyleSheet(
            "border-top: 1px solid rgba(100, 116, 139, 45);"
        )
        footer_row = QHBoxLayout(self.footer_widget)
        footer_row.setContentsMargins(0, 7, 0, 0)
        footer_row.setSpacing(10)
        footer_row.addWidget(_make_keycap("F8", "稳健排程"))
        footer_row.addWidget(_make_keycap("F9", "极限压榨"))
        footer_row.addWidget(_make_keycap("F10", "隐身"))
        footer_row.addStretch()

        body_layout.addWidget(self.label)
        body_layout.addWidget(self.footer_widget)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 10, 14, 11)
        root.setSpacing(4)
        root.addWidget(self.header_widget)
        root.addWidget(self.body_container)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)

        self._apply_theme()
        self.set_text(
            f"待机就绪 // 切入【日程 / 芯盒 / 中继】画面后按键推演\n当前引擎：{model_name}"
        )
        geo = QApplication.primaryScreen().availableGeometry()
        self.move(geo.right() - self.width() - 20, geo.top() + 20)

    def _apply_theme(self) -> None:
        t = THEME[self.mode]
        slash_color = t["sub"]
        self.title_label.setText(
            f'<span style="color:{t["accent"]};">◈</span> VCS '
            f'<span style="color:{slash_color};">//</span> VIRTUAL CUE SYSTEM'
        )
        self.mode_badge.setText(t["badge"])
        self.mode_badge.setStyleSheet(
            f"background: {t['badge_bg']}; color: {t['accent']};"
            f" border: 1px solid {t['accent']}; border-radius: 3px;"
            " padding: 1px 6px; font-family: 'Consolas', 'Segoe UI';"
            " font-size: 10px; font-weight: bold;"
        )
        glow = 0.5 * (1.0 + math.sin(self._phase))
        self.status_dot.set_state(t["accent"], glow)
        if self._raw_text:
            self.label.setText(format_hud_html(self._raw_text, self.mode))
        self.update()

    def _sync_height(self) -> None:
        self.layout().activate()
        self.resize(HUD_WIDTH, self.layout().sizeHint().height())
        self.update()

    def set_mode(self, mode: str) -> None:
        if mode in THEME and mode != self.mode:
            self.mode = mode
            self._apply_theme()

    def set_loading(self, loading: bool) -> None:
        self.is_loading = loading
        if self.isVisible():
            self._timer.start(45 if loading else 120)
        self.update()

    def toggle_collapse(self) -> None:
        self.collapsed = not self.collapsed
        self.body_container.setVisible(not self.collapsed)
        self.collapse_btn.setText("▾" if self.collapsed else "—")
        self._sync_height()

    def set_text(self, value: str) -> None:
        self._raw_text = value
        self.label.setText(format_hud_html(value, self.mode))
        self.label.adjustSize()
        self._sync_height()

    def _on_tick(self) -> None:
        self._phase += 0.18 if self.is_loading else 0.10
        glow = 0.5 * (1.0 + math.sin(self._phase))
        self.status_dot.set_state(THEME[self.mode]["accent"], glow)
        if self.is_loading:
            self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start(45 if self.is_loading else 120)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = THEME[self.mode]
        accent = QColor(t["accent"])
        sub = QColor(t["sub"])

        w, h = float(self.width()), float(self.height())
        x0, y0, x1, y1 = 2.0, 2.0, w - 2.0, h - 2.0
        c = min(HUD_CHAMFER, (y1 - y0) * 0.38)
        path = build_chamfer_path(x0, y0, x1, y1, c)

        # 深空蓝紫半透明底
        painter.fillPath(path, QColor(13, 16, 26, 225))

        # 1.5px 主色细描边
        border_col = QColor(accent)
        border_col.setAlpha(185)
        painter.setPen(QPen(border_col, 1.5))
        painter.drawPath(path)

        # 左侧竖向能量条（展开态）
        if not self.collapsed and (y1 - 8.0) > (y0 + c + 10.0):
            bar_top = y0 + c + 6.0
            bar_bot = y1 - 8.0
            grad = QLinearGradient(x0 + 5.0, bar_top, x0 + 5.0, bar_bot)
            grad.setColorAt(0.0, accent)
            grad.setColorAt(1.0, sub)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawRoundedRect(QRectF(x0 + 4.5, bar_top, 2.5, bar_bot - bar_top), 1.0, 1.0)

        # 角落 2px 高亮 L 型机能刻度线
        tick = QPen(accent, 2.0)
        tick.setCapStyle(Qt.PenCapStyle.SquareCap)
        painter.setPen(tick)
        # 右上直角 L
        painter.drawLine(QPointF(x1 - 12.0, y0), QPointF(x1, y0))
        painter.drawLine(QPointF(x1, y0), QPointF(x1, y0 + 12.0))
        # 左下直角 L
        painter.drawLine(QPointF(x0, y1 - 12.0), QPointF(x0, y1))
        painter.drawLine(QPointF(x0, y1), QPointF(x0 + 12.0, y1))
        # 左上斜切高光折线
        painter.drawLine(QPointF(x0, y0 + c + 6.0), QPointF(x0, y0 + c))
        painter.drawLine(QPointF(x0, y0 + c), QPointF(x0 + c, y0))
        painter.drawLine(QPointF(x0 + c, y0), QPointF(x0 + c + 8.0, y0))
        # 右下斜切高光折线
        painter.drawLine(QPointF(x1, y1 - c - 6.0), QPointF(x1, y1 - c))
        painter.drawLine(QPointF(x1, y1 - c), QPointF(x1 - c, y1))
        painter.drawLine(QPointF(x1 - c, y1), QPointF(x1 - c - 8.0, y1))

        # 副色电光紫/粉机能小刻度点缀
        sub_tick = QPen(sub, 2.0)
        sub_tick.setCapStyle(Qt.PenCapStyle.SquareCap)
        painter.setPen(sub_tick)
        painter.drawLine(QPointF(x1 - 28.0, y0), QPointF(x1 - 18.0, y0))
        painter.drawLine(QPointF(x0 + c + 12.0, y0), QPointF(x0 + c + 20.0, y0))

        # 顶栏分隔线
        sep_y = float(self.header_widget.geometry().bottom() + 4) if not self.collapsed else y1 - 3.0
        if not self.collapsed:
            r, g, b, a = t["sep"]
            painter.setPen(QPen(QColor(r, g, b, a), 1.0))
            painter.drawLine(QPointF(x0 + 14.0, sep_y), QPointF(x1 - 12.0, sep_y))

        # 思考态极细呼吸脉冲进度条
        if self.is_loading:
            pulse = 0.5 * (1.0 + math.sin(self._phase))
            px0 = x0 + 14.0
            px1 = x1 - 12.0
            span = px1 - px0
            if span > 10.0:
                beam_half = span * 0.24
                center_x = px0 + span * pulse
                g = QLinearGradient(center_x - beam_half, sep_y, center_x + beam_half, sep_y)
                c_zero = QColor(accent)
                c_zero.setAlpha(0)
                c_peak = QColor(accent)
                c_peak.setAlpha(int(150 + 105 * pulse))
                g.setColorAt(0.0, c_zero)
                g.setColorAt(0.5, c_peak)
                g.setColorAt(1.0, c_zero)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(g)
                painter.drawRect(QRectF(px0, sep_y - 1.0, span, 2.0))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)


def ask(mode: str, bridge: Bridge) -> None:
    global _client, busy
    label, mode_prompt = MODES[mode]
    try:
        if _client is None:
            _client = OpenAI(api_key=config["api_key"], base_url=config["base_url"])
        b64_img = grab_screen_b64()
        stream = _client.chat.completions.create(
            model=config["model"],
            stream=True,
            max_tokens=400,
            temperature=0.3,
            messages=[
                {"role": "system", "content": f"{SYSTEM_PROMPT}\n{mode_prompt}"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "分析这张截图并给出操作指令"},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                    ],
                },
            ],
        )
        chunks = []
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                chunks.append(chunk.choices[0].delta.content)
                bridge.text.emit("".join(chunks))
        if not chunks:
            bridge.text.emit("模型未返回内容")
    except Exception as exc:
        bridge.text.emit(f"出错：{exc}")
    finally:
        busy = False
        bridge.done.emit()


def main() -> None:
    global busy, _client
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("vring.vcs.advisor.1")
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    ico_path = resource_path("app.ico")
    icon = QIcon(ico_path) if os.path.exists(ico_path) else make_icon()
    if icon.isNull():
        icon = make_icon()
    app.setWindowIcon(icon)

    file_existed = os.path.exists(CONFIG_PATH)
    config.update(load_config())
    if not file_existed or not config["api_key"]:
        key, ok = prompt_api_key(config["api_key"])
        if not ok or not key:
            return
        config["api_key"] = key
        save_config(config)

    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("VCS (Virtual Cue System)")

    def quit_app() -> None:
        try:
            tray.hide()
        except Exception:
            pass
        try:
            overlay.hide()
        except Exception:
            pass
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        app.quit()
        os._exit(0)

    overlay = Overlay(config["model"], quit_app)
    overlay.setWindowIcon(icon)
    overlay.show()
    apply_win32(int(overlay.winId()))

    bridge = Bridge()
    bridge.text.connect(overlay.set_text)
    bridge.done.connect(lambda: overlay.set_loading(False))

    def on_trigger(mode: str) -> None:
        global busy
        if busy:
            return
        busy = True
        if overlay.collapsed:
            overlay.toggle_collapse()
        overlay.set_mode(mode)
        overlay.set_loading(True)
        if mode == "aggressive":
            overlay.set_text("过载推演中 // 正在压榨【极限日程与边界组合】...")
        else:
            overlay.set_text("正在扫描画面并推演【稳健最优解】...")
        threading.Thread(target=ask, args=(mode, bridge), daemon=True).start()

    def on_toggle() -> None:
        overlay.setVisible(not overlay.isVisible())
        if overlay.isVisible():
            apply_win32(int(overlay.winId()))

    def on_edit_key() -> None:
        global _client
        key, ok = prompt_api_key(config["api_key"])
        if ok and key:
            config["api_key"] = key
            save_config(config)
            _client = None
            overlay.set_text(f"API Key 已更新并保存\n当前模式：稳健 | 模型：{config['model']}")

    menu = QMenu()
    menu.setStyleSheet(
        "QMenu { background: #0D101A; color: #EEF2FF; border: 1px solid #00F0FF;"
        " padding: 4px; font-family: 'Microsoft YaHei UI'; font-size: 12px; }"
        "QMenu::item { padding: 5px 18px; border-radius: 2px; }"
        "QMenu::item:selected { background: rgba(0, 240, 255, 45); color: #00F0FF; }"
        "QMenu::separator { height: 1px; background: rgba(100, 116, 139, 70); margin: 3px 6px; }"
    )
    act_toggle = QAction("显示/隐藏悬浮窗", menu)
    act_toggle.triggered.connect(on_toggle)
    act_key = QAction("修改 API Key", menu)
    act_key.triggered.connect(on_edit_key)
    act_dir = QAction("打开配置目录", menu)
    act_dir.triggered.connect(lambda: os.startfile(app_dir()))
    act_quit = QAction("退出", menu)
    act_quit.triggered.connect(quit_app)
    menu.addAction(act_toggle)
    menu.addAction(act_key)
    menu.addAction(act_dir)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: on_toggle()
        if reason == QSystemTrayIcon.ActivationReason.Trigger
        else None
    )
    tray.show()

    bridge.trigger.connect(on_trigger)
    bridge.toggle.connect(on_toggle)
    bridge.quit_sig.connect(quit_app)

    keyboard.add_hotkey("f8", lambda: bridge.trigger.emit("steady"))
    keyboard.add_hotkey("f9", lambda: bridge.trigger.emit("aggressive"))
    keyboard.add_hotkey("f10", lambda: bridge.toggle.emit())
    keyboard.add_hotkey("ctrl+f12", lambda: bridge.quit_sig.emit())

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
