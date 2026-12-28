"""VCS v1.0.7 — Pure Local Offline Cyber-HUD for Virtual Circle (虚环).

Read-only F8 Auto-Pilot / Manual Rescan + PP-OCRv5 mobile ONNX (bucketed) + 41-Protocol & 58-Card DB.
Zero network calls, zero memory reads, zero input simulation.
"""
from __future__ import annotations

import copy, ctypes, html, json, math, os, re, sys, threading, time
from ctypes import wintypes

import keyboard, mss
import numpy as np
from PIL import Image
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from ocr_engine import is_ocr_ready, warmup_ocr_async
from solver import auto_harvest_gamedata, solve_tactics
from store import (
    APP_VERSION, RUN_STATE_META, app_dir, apply_run_patch, format_card_dsl_summary,
    get_display_pills, load_current_run, load_gamedata, reset_current_run,
    resource_path, save_current_run, upsert_gamedata,
)
from vision_ocr import extract_screen_state

HUD_WIDTH, MINI_WIDTH, MINI_HEIGHT = 386, 196, 32
CONTENT_WIDTH = HUD_WIDTH - 22
LEFT_DOCK_OFFSET_X, TOP_DOCK_OFFSET_Y, RIGHT_DOCK_MARGIN_X, CLAMP_MARGIN = 145, 10, 14, 4
HUD_CHAMFER = 10.0

STARTUP_BANNER = (
    f"【VCS v{APP_VERSION} · 自动窥屏已开启】内置 41 协议 / 58 心得卡库",
    ["切界面自动识别出建议 | F8 开关自动 · F9 重扫 · F10 隐身 · F11 折叠"],
)
RESET_BANNER = (
    "【新局重置完成】随时从选人/协议/中继/日程/芯盒任意页开始",
    ["F8 自动窥屏实时跟踪增量建档 | F9 强制立即重扫当前页"],
)
THEME = {
    "auto": {"accent": "#00F0FF", "sub": "#7B61FF", "hl": "#00F0FF", "badge": "AUTO:ON",
             "badge_bg": "rgba(0,240,255,34)", "sep": (123, 97, 255, 70)},
    "paused": {"accent": "#64748B", "sub": "#475569", "hl": "#38BDF8", "badge": "AUTO:OFF",
               "badge_bg": "rgba(100,116,139,28)", "sep": (100, 116, 139, 65)},
}
THEME["steady"] = THEME["auto"]
HIGHLIGHT_RE = re.compile(r"(【[^】]+】|\(\s*\d+\s*,\s*\d+\s*\)|\(\s*\d+\s*行\s*,\s*\d+\s*列\s*\)|\[[^\]]+\]|⚡\s*\d+ms)")
GRID_TOKEN_RE = re.compile(r"((?<![0-9A-Za-z])0[123](?![0-9A-Za-z])|⚠|开|剑|特|★|空|锁|▪)")
GRID_TOKEN_STYLES = {
    "01": ("#4ADE80", True), "02": ("#4ADE80", True), "03": ("#4ADE80", True),
    "⚠": ("#FF4D6D", True), "开": ("#00F0FF", True), "剑": ("#C084FC", True),
    "特": ("#C084FC", True), "★": ("#FACC15", False), "空": ("#E2E8F0", False),
    "锁": ("#475569", False), "▪": ("#475569", False),
}
_EXCLUDED_TITLES = (
    "twincontrol", "chrome", "microsoft edge", "firefox", "brave", "opera",
    "visual studio", "vscode", "antigravity", "cursor", "pycharm", "sublime",
    "notepad", "文件资源管理器", "explorer",
)
_EXCLUDED_CLASSES = {
    "chrome_widgetwin_1", "chrome_widgetwin_0", "mozillawindowclass", "applicationframewindow",
    "cabinetwclass", "explorewclass", "progman", "workerw", "shell_traywnd", "txguifoundation",
    "qt5qwindowicon", "qt6qwindowicon", "qt5152qwindowicon", "notepad", "consolewindowclass",
    "cascadia_hosting_window_class",
}
_BTN_ICON_QSS = (
    "QPushButton { background:rgba(100,116,139,32); color:#CBD5E1;"
    " border:1px solid rgba(100,116,139,95); border-radius:2px;"
    " font-family:'Segoe UI Symbol','Consolas','Microsoft YaHei UI'; font-size:11px; font-weight:bold; padding:0px; }"
    "QPushButton:hover { background:rgba(0,240,255,45); color:#00F0FF; border-color:#00F0FF; }"
)

state_lock = threading.Lock()
state_epoch = 0
gamedata: dict = {}
current_run: dict = {}
busy = False
auto_enabled = True
_last_capture_viewport: dict = {}
_last_render_sig: tuple | None = None
_stop_event = threading.Event()
_force_auto_rescan = threading.Event()


def build_chamfer_path(x0: float, y0: float, x1: float, y1: float, c: float) -> QPainterPath:
    p = QPainterPath()
    p.moveTo(x0 + c, y0)
    for pt in ((x1, y0), (x1, y1 - c), (x1 - c, y1), (x0, y1), (x0, y0 + c)):
        p.lineTo(*pt)
    p.closeSubpath()
    return p


def _clamp_pos(x: int, y: int, w: int, h: int, avail=None) -> tuple[int, int]:
    avail = avail or QApplication.primaryScreen().availableGeometry()
    return (
        max(avail.left() + CLAMP_MARGIN, min(int(x), avail.right() - int(w) - CLAMP_MARGIN)),
        max(avail.top() + CLAMP_MARGIN, min(int(y), avail.bottom() - int(h) - CLAMP_MARGIN)),
    )


def _format_grid_html(grid_lines: list[str], accent: str) -> str:
    raw = "\n".join(str(x).rstrip("\r\n") for x in grid_lines if str(x).strip())
    if not raw:
        return ""

    def _repl(m: re.Match) -> str:
        tok = m.group(0)
        color, bold = GRID_TOKEN_STYLES.get(tok, ("#E2E8F0", False))
        w = " font-weight:bold;" if bold else ""
        if tok == "⚠":
            return f'<span style="font-family:\'Segoe UI Symbol\'; color:{color};{w}">⚠\uFE0E</span>'
        return f'<span style="color:{color};{w}">{tok}</span>'

    colored = GRID_TOKEN_RE.sub(_repl, html.escape(raw))
    return (
        f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:3px 0;"><tr>'
        f'<td width="2" bgcolor="{accent}"></td>'
        f'<td bgcolor="#050914" style="padding:4px 6px; border-left:2px solid {accent};">'
        "<pre style=\"font-family:'Consolas','Microsoft YaHei UI',monospace;"
        f' font-size:11px; line-height:126%; color:#E2E8F0; margin:0;">{colored}</pre></td></tr></table>'
    )


def format_result_html(scene: str, lines: list[str], grid_lines: list[str], elapsed_ms: float | None, mode: str) -> str:
    t = THEME.get(mode, THEME["auto"])
    parts: list[str] = []
    title = (scene or "").strip()
    if title:
        title = title if (title.startswith("【") and title.endswith("】")) else f"【{title}】"
        badge = ""
        if elapsed_ms is not None and elapsed_ms >= 0:
            badge = (
                f' <span style="background:rgba(15,23,42,200); color:{t["accent"]};'
                f' border:1px solid {t["accent"]}; font-family:Consolas; font-size:10px;'
                f' font-weight:bold;">&nbsp;⚡{int(round(elapsed_ms))}ms&nbsp;</span>'
            )
        parts.append(f'<p style="line-height:135%; margin:0 0 2px 0; color:{t["hl"]}; font-weight:bold;">{html.escape(title)}{badge}</p>')
    if grid_lines:
        parts.append(_format_grid_html(grid_lines, t["accent"]))
    rendered = []
    for raw in lines:
        s = str(raw or "").strip()
        if not s:
            continue
        esc = html.escape(s if s.startswith("▸") else f"▸ {s}")
        esc = HIGHLIGHT_RE.sub(lambda m: f'<span style="color:{t["hl"]}; font-weight:600;">{m.group(0)}</span>', esc)
        rendered.append(esc.replace("⚠", '<span style="font-family:\'Segoe UI Symbol\'; color:#FF4D6D; font-weight:bold;">⚠\uFE0E</span>'))
    if rendered:
        parts.append(f'<p style="line-height:138%; margin:0; color:#F1F5F9;">{"<br>".join(rendered)}</p>')
    return "".join(parts) or '<p style="margin:0; color:#F1F5F9;"></p>'


def make_fallback_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#121418"))
    p.drawRoundedRect(QRectF(2.0, 2.0, 60.0, 60.0), 14.0, 14.0)
    ring = QPen(QColor("#FFFFFF"), 4.2)
    p.setPen(ring)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(15.0, 15.0, 34.0, 34.0))
    tri = QPainterPath()
    tri.moveTo(27.0, 23.0)
    tri.lineTo(42.0, 32.0)
    tri.lineTo(27.0, 41.0)
    tri.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#FFFFFF"))
    p.drawPath(tri)
    p.setBrush(QColor("#00F0FF"))
    p.drawEllipse(QRectF(36.0, 19.0, 8.0, 8.0))
    p.end()
    return QIcon(pix)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _user32():
    u = ctypes.windll.user32
    u.IsWindowVisible.argtypes, u.IsWindowVisible.restype = [wintypes.HWND], wintypes.BOOL
    u.IsIconic.argtypes, u.IsIconic.restype = [wintypes.HWND], wintypes.BOOL
    u.GetClientRect.argtypes, u.GetClientRect.restype = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL
    u.ClientToScreen.argtypes, u.ClientToScreen.restype = [wintypes.HWND, ctypes.POINTER(_POINT)], wintypes.BOOL
    u.GetClassNameW.argtypes, u.GetClassNameW.restype = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int
    u.GetWindowTextW.argtypes, u.GetWindowTextW.restype = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int
    u.GetForegroundWindow.argtypes, u.GetForegroundWindow.restype = [], wintypes.HWND
    return u


def get_game_client_rect(hwnd: int) -> dict | None:
    if not hwnd:
        return None
    try:
        u, h = _user32(), wintypes.HWND(int(hwnd))
        if not u.IsWindowVisible(h) or u.IsIconic(h):
            return None
        rc, pt = wintypes.RECT(), _POINT(0, 0)
        if not u.GetClientRect(h, ctypes.byref(rc)) or not u.ClientToScreen(h, ctypes.byref(pt)):
            return None
        w, h_px = int(rc.right - rc.left), int(rc.bottom - rc.top)
        return {"left": int(pt.x), "top": int(pt.y), "width": w, "height": h_px} if w > 0 and h_px > 0 else None
    except Exception:
        return None


def find_game_hwnd() -> int:
    try:
        u = _user32()
        exact_unity, other_unity, exact_title = [], [], []
        cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes, u.EnumWindows.restype = [cb_type, wintypes.LPARAM], wintypes.BOOL
        cbuf, tbuf = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(512)

        def _cb(hwnd, _lp):
            try:
                if not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
                    return True
                cls = cbuf.value[: max(0, u.GetClassNameW(hwnd, cbuf, 256))].strip()
                title = tbuf.value[: max(0, u.GetWindowTextW(hwnd, tbuf, 512))].strip()
                if cls.lower() in _EXCLUDED_CLASSES or any(t in title.lower() for t in _EXCLUDED_TITLES):
                    return True
                hi = int(hwnd)
                if cls == "UnityWndClass":
                    (exact_unity if "虚环" in title else other_unity).append(hi)
                elif title == "虚环":
                    exact_title.append(hi)
            except Exception:
                pass
            return True

        cb = cb_type(_cb)
        u.EnumWindows(cb, 0)
        for bucket in (exact_unity, exact_title, other_unity):
            for hi in bucket:
                rc = get_game_client_rect(hi)
                if rc and rc["width"] >= 640 and rc["height"] >= 360:
                    return hi
    except Exception:
        pass
    return 0


def is_game_foreground(overlay_hwnd: int) -> bool:
    try:
        gh = find_game_hwnd()
        fg = int(_user32().GetForegroundWindow() or 0)
        return bool(gh and fg and (fg == gh or (overlay_hwnd and fg == int(overlay_hwnd))))
    except Exception:
        return False


def crop_black_bars(img: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """Trim pure-black letterbox/pillarbox bars (e.g. 2560x1182 21:9 inside 2560x1600)."""
    w, h = img.size
    if w < 160 or h < 120:
        return img, (0, 0, w, h)
    sw, sh = 160, 100
    px = img.convert("L").resize((sw, sh), Image.Resampling.BILINEAR).tobytes()
    row_ok = lambda y: (r := px[y * sw : (y + 1) * sw]) and sum(v > 18 for v in r) >= sw * 0.08 and sum(r) / sw > 8.0
    col_ok = lambda x: (c := px[x::sw]) and sum(v > 18 for v in c) >= sh * 0.08 and sum(c) / sh > 8.0
    y0 = next((y for y in range(sh) if row_ok(y)), 0)
    y1 = next((y for y in range(sh - 1, -1, -1) if row_ok(y)), sh - 1) + 1
    x0 = next((x for x in range(sw) if col_ok(x)), 0)
    x1 = next((x for x in range(sw - 1, -1, -1) if col_ok(x)), sw - 1) + 1
    if (y0 >= 4 or y1 <= sh - 4 or x0 >= 4 or x1 <= sw - 4) and (x1 - x0) >= sw * 0.4 and (y1 - y0) >= sh * 0.4:
        box = (int(x0 * w / sw), int(y0 * h / sh), int(min(w, math.ceil(x1 * w / sw))), int(min(h, math.ceil(y1 * h / sh))))
        return img.crop(box), box
    return img, (0, 0, w, h)


def grab_game_image() -> Image.Image:
    global _last_capture_viewport
    gh = find_game_hwnd()
    rect = get_game_client_rect(gh) if gh else None
    with mss.mss() as sct:
        if rect and rect["width"] >= 640 and rect["height"] >= 360:
            shot, src, base = sct.grab(rect), "game_client", rect
        else:
            mon = sct.monitors[1]
            shot, src = sct.grab(mon), "primary_monitor"
            base = {"left": int(mon.get("left", 0)), "top": int(mon.get("top", 0)),
                    "width": int(mon.get("width", shot.size[0])), "height": int(mon.get("height", shot.size[1]))}
    cropped, box = crop_black_bars(Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX"))
    _last_capture_viewport = {**base, "source": src, "crop_box": list(box), "cropped_size": list(cropped.size)}
    return cropped


def apply_win32(hwnd: int, exclude_from_capture: bool = True) -> None:
    try:
        u = ctypes.windll.user32
        u.GetWindowLongPtrW.argtypes, u.GetWindowLongPtrW.restype = [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes, u.SetWindowLongPtrW.restype = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
        # WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        u.SetWindowLongPtrW(hwnd, -20, u.GetWindowLongPtrW(hwnd, -20) | 0x00000008 | 0x00000080 | 0x08000000)
        # WDA_EXCLUDEFROMCAPTURE = 0x11, WDA_NONE = 0x00
        u.SetWindowDisplayAffinity(wintypes.HWND(hwnd), wintypes.DWORD(0x11 if exclude_from_capture else 0x00))
    except Exception:
        pass


class Bridge(QObject):
    trigger = Signal(str, bool)
    toggle_auto = Signal()
    toggle = Signal()
    collapse_sig = Signal()
    result_sig = Signal(dict)
    banner_sig = Signal(str, list)
    state_changed = Signal(dict)
    done = Signal()
    quit_sig = Signal()


class QuickStateDialog(QDialog):
    def __init__(self, key: str, title: str, run_snap: dict, db_snap: dict) -> None:
        super().__init__()
        self._drag_offset = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(360)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        hdr = QLabel(f'<span style="color:#00F0FF;">◈</span> VCS <span style="color:#7B61FF;">//</span> {html.escape(title)}')
        hdr.setTextFormat(Qt.TextFormat.RichText)
        hdr.setStyleSheet("color:#E2E8F0; font-family:'Consolas','Microsoft YaHei UI'; font-size:12px; font-weight:bold;")
        lay.addWidget(hdr)

        self.combo = QComboBox()
        self.combo.setStyleSheet(
            "QComboBox { background:#131826; color:#EEF2FF; border:1px solid rgba(0,240,255,120);"
            " border-radius:3px; padding:4px 8px; font-family:'Microsoft YaHei UI'; font-size:12px; }"
            "QComboBox QAbstractItemView { background:#0D101A; color:#EEF2FF; border:1px solid #00F0FF; }"
        )
        if key == "leader_skills":
            opts = list((db_snap.get("protocols") or {}).keys()) + list((db_snap.get("characters") or {}).keys())
            cur = str(run_snap.get("captain") or "")
        elif key == "roster_talent":
            opts = list((db_snap.get("characters") or {}).keys())
            cur = str((run_snap.get("members") or [""])[0])
        elif key == "core_gap":
            opts = list((db_snap.get("core_boxes") or {}).keys())
            cur = str(run_snap.get("core_box_name") or "")
        else:
            opts, cur = ["敌1回合:破招", "敌1回合:格挡", "敌1回合:会心", "敌1回合:闪避"], ""

        self.combo.addItem("（快速选择）", "")
        for name in dict.fromkeys(str(x).strip() for x in opts if str(x).strip()):
            self.combo.addItem(name, name)
        if cur and (idx := self.combo.findData(cur)) >= 0:
            self.combo.setCurrentIndex(idx)
        lay.addWidget(self.combo)

        self.edit = QLineEdit(str((run_snap.get("run_state") or {}).get(key, "") or ""))
        self.edit.setPlaceholderText("自由备注（留空自动生成或保留下拉选择）")
        self.edit.setStyleSheet(
            "QLineEdit { background:#131826; color:#EEF2FF; border:1px solid rgba(0,240,255,120);"
            " border-radius:3px; padding:5px 8px; font-family:'Microsoft YaHei UI'; font-size:12px; }"
            "QLineEdit:focus { border:1px solid #00F0FF; }"
        )
        self.edit.returnPressed.connect(self.accept)
        lay.addWidget(self.edit)

        row = QHBoxLayout()
        row.addStretch()
        bc = QPushButton("取消")
        bc.setStyleSheet("QPushButton { background:rgba(100,116,139,35); color:#94A3B8; border:1px solid rgba(100,116,139,110); border-radius:3px; padding:4px 14px; font-family:'Microsoft YaHei UI'; font-size:11px; }")
        bc.clicked.connect(self.reject)
        bo = QPushButton("保存")
        bo.setDefault(True)
        bo.setStyleSheet("QPushButton { background:rgba(0,240,255,34); color:#00F0FF; border:1px solid #00F0FF; border-radius:3px; padding:4px 16px; font-family:'Microsoft YaHei UI'; font-size:11px; font-weight:bold; }")
        bo.clicked.connect(self.accept)
        row.addWidget(bc); row.addSpacing(6); row.addWidget(bo)
        lay.addLayout(row)

        self.adjustSize()
        geo = QApplication.primaryScreen().availableGeometry()
        self.move(*_clamp_pos(geo.center().x() - self.width() // 2, geo.center().y() - self.height() // 2, self.width(), self.height(), geo))
        self.edit.setFocus()

    def get_value(self) -> tuple[str, str]:
        return str(self.combo.currentData() or ""), self.edit.text().strip()

    def paintEvent(self, _e) -> None:
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = build_chamfer_path(1.5, 1.5, self.width() - 1.5, self.height() - 1.5, 10.0)
        p.fillPath(path, QColor(13, 16, 26, 245))
        p.setPen(QPen(QColor(0, 240, 255, 190), 1.5)); p.drawPath(path)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = e.globalPosition().toPoint() - self.frameGeometry().topLeft(); e.accept()

    def mouseMoveEvent(self, e) -> None:
        if self._drag_offset is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            pos = e.globalPosition().toPoint() - self._drag_offset
            self.move(*_clamp_pos(pos.x(), pos.y(), self.width(), self.height())); e.accept()

    def mouseReleaseEvent(self, e) -> None:
        self._drag_offset = None; super().mouseReleaseEvent(e)


class _StatePill(QFrame):
    def __init__(self, key: str, title: str, on_edit, on_clear) -> None:
        super().__init__()
        self._key, self._title, self._on_edit, self._on_clear = key, title, on_edit, on_clear
        self.setFixedWidth((CONTENT_WIDTH - 6) // 2)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("左键编辑 | 右键清空")
        self.setStyleSheet(
            "QFrame { background:rgba(30,41,59,155); border:1px solid rgba(100,116,139,75); border-radius:4px; }"
            "QFrame:hover { background:rgba(30,41,59,215); border:1px solid rgba(0,240,255,160); }"
        )
        self._lbl = QLabel()
        self._lbl.setWordWrap(True); self._lbl.setTextFormat(Qt.TextFormat.RichText)
        self._lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._lbl.setStyleSheet("background:transparent; border:none; font-family:'Microsoft YaHei UI'; font-size:11px;")
        lay = QVBoxLayout(self); lay.setContentsMargins(6, 4, 6, 4); lay.addWidget(self._lbl)
        self.set_value("")

    def set_value(self, value: str) -> None:
        val = (value or "").strip()
        body = f'<span style="color:#38BDF8; font-weight:bold;">{html.escape(val)}</span>' if val else '<span style="color:#94A3B8;">待扫</span>'
        self._lbl.setText(f'<span style="color:#CBD5E1;">{self._title}：</span>{body}')
        self._lbl.adjustSize(); self.adjustSize()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._on_edit(self._key); e.accept()
        elif e.button() == Qt.MouseButton.RightButton:
            self._on_clear(self._key); e.accept()
        else:
            super().mousePressEvent(e)


class _StatusDot(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self._color, self._glow = QColor("#00F0FF"), 0.7
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_state(self, color_hex: str, glow: float) -> None:
        self._color, self._glow = QColor(color_hex), glow
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2.0, self.height() / 2.0)
        p.setPen(Qt.PenStyle.NoPen)
        for rad, alpha in ((5.0, int(45 + 115 * self._glow)), (2.7, int(175 + 80 * self._glow))):
            col = QColor(self._color); col.setAlpha(alpha)
            p.setBrush(col); p.drawEllipse(c, rad, rad)


def _make_keycap(key: str, desc: str) -> QWidget:
    w = QWidget(); w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    r = QHBoxLayout(w); r.setContentsMargins(0, 0, 0, 0); r.setSpacing(2)
    cap = QLabel(key)
    cap.setStyleSheet("background:rgba(100,116,139,38); color:#E2E8F0; border:1px solid rgba(148,163,184,110); border-radius:2px; padding:0px 3px; font-family:Consolas; font-size:10px; font-weight:bold;")
    txt = QLabel(desc)
    txt.setStyleSheet("color:#94A3B8; font-family:'Microsoft YaHei UI'; font-size:10.5px;")
    r.addWidget(cap); r.addWidget(txt)
    return w


class Overlay(QWidget):
    def __init__(self, on_close, on_reset_all, on_edit_single, on_clear_single, on_toggle_auto) -> None:
        super().__init__()
        self._drag_offset = None
        self.mode, self.dock_side = "auto", "left"
        self.is_loading = self.collapsed = self.pills_expanded = False
        self._phase = 0.0

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self.header = QWidget()
        hr = QHBoxLayout(self.header); hr.setContentsMargins(0, 0, 0, 0); hr.setSpacing(3)
        self.status_dot = _StatusDot(self.header)
        self.title_lbl = QLabel(); self.title_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.title_lbl.setStyleSheet("color:#E2E8F0; font-family:'Consolas','Microsoft YaHei UI'; font-size:11px; font-weight:bold;")
        self.auto_btn = self._mk_btn("AUTO:ON", 54, "开关自动窥屏 (F8)", on_toggle_auto)

        self.pills_btn = self._mk_btn("底牌", 32, "展开/收起 2×2 底牌抽屉", self.toggle_pills)
        self.dock_btn = self._mk_btn("⇄", 20, "切换贴左/贴右停靠", self.toggle_dock, _BTN_ICON_QSS)
        self.reset_btn = self._mk_btn("↺", 18, "新开一局（清空底牌）", on_reset_all, _BTN_ICON_QSS)
        self.collapse_btn = self._mk_btn(
            "收起", 36, "折叠/展开迷你胶囊 (F11 / 双击)", self.toggle_collapse,
            "QPushButton { background:rgba(0,240,255,22); color:#00F0FF; border:1px solid rgba(0,240,255,145); border-radius:2px; font-family:'Microsoft YaHei UI'; font-size:10px; font-weight:bold; padding:0px; }"
            "QPushButton:hover { background:rgba(0,240,255,62); color:#FFFFFF; }",
        )
        self.close_btn = self._mk_btn(
            "×", 18, "彻底退出 (Ctrl+F12)", on_close,
            "QPushButton { background:rgba(100,116,139,32); color:#94A3B8; border:1px solid rgba(100,116,139,90); border-radius:2px; font-family:Consolas; font-size:12px; font-weight:bold; padding-bottom:1px; }"
            "QPushButton:hover { background:#FF2A6D; color:#FFFFFF; border-color:#FF2A6D; }",
        )
        hr.addWidget(self.status_dot); hr.addWidget(self.title_lbl); hr.addStretch()
        for w in (self.auto_btn, self.pills_btn, self.dock_btn, self.reset_btn, self.collapse_btn, self.close_btn):
            hr.addWidget(w)

        self.body = QWidget()
        bl = QVBoxLayout(self.body); bl.setContentsMargins(0, 4, 0, 0); bl.setSpacing(5)
        self.drawer = QWidget()
        dg = QGridLayout(self.drawer); dg.setContentsMargins(0, 0, 0, 0); dg.setHorizontalSpacing(6); dg.setVerticalSpacing(4)
        self.pills = {k: _StatePill(k, title, on_edit_single, on_clear_single) for k, title in RUN_STATE_META}
        for i, (k, _) in enumerate(RUN_STATE_META):
            dg.addWidget(self.pills[k], i // 2, i % 2)
        self.drawer.setVisible(False)

        self.label = QLabel()
        self.label.setWordWrap(True); self.label.setFixedWidth(CONTENT_WIDTH)
        self.label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.label.setStyleSheet("color:#F1F5F9; font-family:'Microsoft YaHei UI'; font-size:12px;")

        footer = QWidget(); footer.setObjectName("hudFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        footer.setStyleSheet("QWidget#hudFooter { border-top:1px solid rgba(100,116,139,65); }")
        fr = QHBoxLayout(footer); fr.setContentsMargins(0, 5, 0, 0); fr.setSpacing(6)
        for k, d in (("F8", "自动窥屏"), ("F9", "立即重扫"), ("F10", "隐身"), ("F11", "折叠")):
            fr.addWidget(_make_keycap(k, d))
        fr.addStretch()

        bl.addWidget(self.drawer); bl.addWidget(self.label); bl.addWidget(footer)
        root = QVBoxLayout(self); root.setContentsMargins(12, 7, 10, 8); root.setSpacing(3)
        root.addWidget(self.header); root.addWidget(self.body)

        self._timer = QTimer(self); self._timer.timeout.connect(self._on_tick)
        self._apply_pills_style(); self._apply_theme()
        avail = QApplication.primaryScreen().availableGeometry()
        self.move(*_clamp_pos(avail.left() + LEFT_DOCK_OFFSET_X, avail.top() + TOP_DOCK_OFFSET_Y, HUD_WIDTH, 112, avail))
        self.set_banner(*STARTUP_BANNER)

    @staticmethod
    def _mk_btn(text: str, w: int, tip: str, slot, qss: str | None = None) -> QPushButton:
        b = QPushButton(text); b.setFixedHeight(18)
        if w > 0:
            b.setFixedWidth(w)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus); b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        if qss:
            b.setStyleSheet(qss)
        b.clicked.connect(slot)
        return b

    def _apply_pills_style(self) -> None:
        self.pills_btn.setStyleSheet(
            "QPushButton { background:rgba(0,240,255,38); color:#00F0FF; border:1px solid #00F0FF; border-radius:2px; font-family:'Microsoft YaHei UI'; font-size:10px; font-weight:bold; }"
            if self.pills_expanded else
            "QPushButton { background:rgba(100,116,139,28); color:#94A3B8; border:1px solid rgba(100,116,139,90); border-radius:2px; font-family:'Microsoft YaHei UI'; font-size:10px; font-weight:bold; }"
        )

    def _update_title(self) -> None:
        t = THEME[self.mode]
        if self.collapsed:
            self.title_lbl.setText(f'<span style="color:{t["accent"]};">◈</span> VCS')
        else:
            self.title_lbl.setText(f'<span style="color:{t["accent"]};">◈</span> VCS <span style="color:{t["sub"]};">//</span> HUD')

    def _apply_theme(self) -> None:
        t = THEME.get(self.mode, THEME["auto"])
        self._update_title()
        self.auto_btn.setText(t["badge"])
        self.auto_btn.setStyleSheet(
            f"QPushButton {{ background:{t['badge_bg']}; color:{t['accent']}; border:1px solid {t['accent']};"
            " border-radius:2px; padding:0px 3px; font-family:Consolas; font-size:9px; font-weight:bold; }}"
            f"QPushButton:hover {{ background:rgba(0,240,255,55); color:#FFFFFF; }}"
        )
        self.status_dot.set_state(t["accent"], 0.5 * (1.0 + math.sin(self._phase)))
        self.update()

    def _sync_height(self) -> None:
        avail = QApplication.primaryScreen().availableGeometry()
        lx, rx, ty = self.x(), self.x() + self.width(), self.y()
        for w in (self.body, self.auto_btn, self.dock_btn, self.reset_btn, self.pills_btn):
            w.setVisible(not self.collapsed)
        if self.collapsed:
            self.collapse_btn.setText("展开")
            self.layout().setContentsMargins(10, 0, 8, 0)
            self._update_title()
            tx = lx if self.dock_side == "left" else rx - MINI_WIDTH
            self.setFixedSize(MINI_WIDTH, MINI_HEIGHT)
            self.move(*_clamp_pos(tx, ty, MINI_WIDTH, MINI_HEIGHT, avail))
            self.update(); return

        self.drawer.setVisible(self.pills_expanded)
        self.collapse_btn.setText("收起")
        self.layout().setContentsMargins(12, 7, 10, 8)
        self._update_title(); self._apply_pills_style()
        self.label.setMinimumHeight(0); self.label.setMaximumHeight(16777215); self.label.adjustSize()
        hl = self.label.heightForWidth(CONTENT_WIDTH)
        self.label.setMinimumHeight(max(28, (hl if hl >= 0 else self.label.sizeHint().height()) + 2))
        if self.pills_expanded:
            self.drawer.layout().activate()
        self.body.layout().activate(); self.layout().activate()
        th = max(150 if self.pills_expanded else 92, min(self.layout().sizeHint().height() + 4, max(240, avail.height() - 40)))
        tx = lx if self.dock_side == "left" else rx - HUD_WIDTH
        self.setFixedSize(HUD_WIDTH, th)
        self.move(*_clamp_pos(tx, ty, HUD_WIDTH, th, avail))
        self.update()

    def toggle_pills(self) -> None:
        if self.collapsed:
            self.collapsed = False
        self.pills_expanded = not self.pills_expanded
        self.drawer.setVisible(self.pills_expanded); self._sync_height()

    def toggle_dock(self) -> None:
        avail = QApplication.primaryScreen().availableGeometry()
        self.dock_side = "right" if self.dock_side == "left" else "left"
        tx = avail.right() - self.width() - RIGHT_DOCK_MARGIN_X if self.dock_side == "right" else avail.left() + LEFT_DOCK_OFFSET_X
        self.move(*_clamp_pos(tx, self.y(), self.width(), self.height(), avail))

    def toggle_collapse(self) -> None:
        self.collapsed = not self.collapsed; self._sync_height()

    def set_mode(self, mode: str) -> None:
        if mode in THEME and mode != self.mode:
            self.mode = mode; self._apply_theme()

    def set_loading(self, loading: bool) -> None:
        self.is_loading = loading
        if self.isVisible():
            self._timer.start(45 if loading else 120)
        self.update()

    def set_banner(self, scene: str, lines: list[str]) -> None:
        self.label.setText(format_result_html(scene, lines, [], None, self.mode))
        self._sync_height()

    def set_result(self, res: dict) -> None:
        rendered = format_result_html(
            str(res.get("title") or res.get("scene") or "战术建议"),
            [str(x) for x in (res.get("lines") or []) if str(x).strip()],
            [str(x) for x in (res.get("grid_lines") or []) if str(x).strip()],
            res.get("elapsed_ms"), self.mode,
        )
        self.label.setText(rendered); self._sync_height()

    def update_state_view(self, snapshot: dict) -> None:
        for k, pill in self.pills.items():
            pill.set_value(str((snapshot or {}).get(k, "") or ""))
        if not self.collapsed and self.pills_expanded:
            self._sync_height()

    def stop_timers(self) -> None:
        self._timer.stop()

    def _on_tick(self) -> None:
        self._phase += 0.18 if self.is_loading else 0.10
        self.status_dot.set_state(THEME[self.mode]["accent"], 0.5 * (1.0 + math.sin(self._phase)))
        if self.is_loading:
            self.update()

    def showEvent(self, e) -> None:
        super().showEvent(e); self._timer.start(45 if self.is_loading else 120)

    def hideEvent(self, e) -> None:
        self._timer.stop(); super().hideEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = THEME[self.mode]
        accent, sub = QColor(t["accent"]), QColor(t["sub"])
        x0, y0, x1, y1 = 2.0, 2.0, float(self.width()) - 2.0, float(self.height()) - 2.0
        c = min(HUD_CHAMFER, (y1 - y0) * 0.38)
        path = build_chamfer_path(x0, y0, x1, y1, c)
        p.fillPath(path, QColor(13, 16, 26, 226))
        bc = QColor(accent); bc.setAlpha(185)
        p.setPen(QPen(bc, 1.5)); p.drawPath(path)
        if not self.collapsed and (y1 - 8.0) > (y0 + c + 10.0):
            grad = QLinearGradient(x0 + 5.0, y0 + c + 6.0, x0 + 5.0, y1 - 8.0)
            grad.setColorAt(0.0, accent); grad.setColorAt(1.0, sub)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(grad)
            p.drawRoundedRect(QRectF(x0 + 4.5, y0 + c + 6.0, 2.5, y1 - y0 - c - 14.0), 1.0, 1.0)
        tick = QPen(accent, 2.0); tick.setCapStyle(Qt.PenCapStyle.SquareCap); p.setPen(tick)
        for p1, p2 in (
            ((x1 - 12, y0), (x1, y0)), ((x1, y0), (x1, y0 + 12)),
            ((x0, y1 - 12), (x0, y1)), ((x0, y1), (x0 + 12, y1)),
            ((x0, y0 + c + 6), (x0, y0 + c)), ((x0, y0 + c), (x0 + c, y0)),
            ((x1, y1 - c - 6), (x1, y1 - c)), ((x1, y1 - c), (x1 - c, y1)),
        ):
            p.drawLine(QPointF(*p1), QPointF(*p2))
        if not self.collapsed:
            sy = float(self.header.geometry().bottom() + 4)
            p.setPen(QPen(QColor(*t["sep"]), 1.0)); p.drawLine(QPointF(x0 + 14.0, sy), QPointF(x1 - 12.0, sy))
            if self.is_loading:
                pulse, span = 0.5 * (1.0 + math.sin(self._phase)), (x1 - 12.0) - (x0 + 14.0)
                cx = x0 + 14.0 + span * pulse
                g = QLinearGradient(cx - span * 0.22, sy, cx + span * 0.22, sy)
                z, pk = QColor(accent), QColor(accent); z.setAlpha(0); pk.setAlpha(int(150 + 105 * pulse))
                g.setColorAt(0.0, z); g.setColorAt(0.5, pk); g.setColorAt(1.0, z)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawRect(QRectF(x0 + 14.0, sy - 1.0, span, 2.0))

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = e.globalPosition().toPoint() - self.frameGeometry().topLeft(); e.accept()

    def mouseMoveEvent(self, e) -> None:
        if self._drag_offset is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            pos = e.globalPosition().toPoint() - self._drag_offset
            self.move(*_clamp_pos(pos.x(), pos.y(), self.width(), self.height())); e.accept()

    def mouseReleaseEvent(self, e) -> None:
        self._drag_offset = None; super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.toggle_collapse(); e.accept(); return
        super().mouseDoubleClickEvent(e)


def _write_scan_debug(scene: str, viewport: dict, elapsed_ms: float, lines: list, grid_lines: list, top_bar, harvested: list) -> None:
    try:
        with open(os.path.join(app_dir(), "last_scan_debug.json"), "w", encoding="utf-8") as f:
            json.dump({"scene": scene, "viewport": viewport, "elapsed_ms": round(elapsed_ms, 1),
                       "lines": lines, "grid_lines": grid_lines, "top_bar": top_bar, "harvested": harvested},
                      f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _frame_tile_grid(img: Image.Image) -> np.ndarray:
    """Downsample frame to 96x54 gray and reshape into 12x6 tile means (float32)."""
    g = np.asarray(img.convert("L").resize((96, 54), Image.Resampling.BILINEAR), dtype=np.float32)
    return g.reshape(6, 9, 12, 8).mean(axis=(1, 3))


def _auto_tile_diff(a: np.ndarray, b: np.ndarray) -> tuple[float, int]:
    """Return (trimmed_mean_diff, changed_tiles) ignoring top 15% center sway outliers."""
    diff = np.abs(a - b)
    # Exclude central 3D sway tiles only when checking small ambient motion
    flat = np.sort(diff.ravel())
    trimmed = float(flat[: int(len(flat) * 0.85)].mean())
    changed = int((diff > 6.5).sum())
    return trimmed, changed


def solve_local(mode: str, bridge: Bridge, is_auto: bool = False) -> None:
    global busy, _last_render_sig
    try:
        if not is_ocr_ready():
            if not is_auto:
                bridge.banner_sig.emit("本地OCR未就绪", ["请检查 models/ 下 PP-OCRv5 ONNX 模型文件是否完整。"])
            return
        t0 = time.perf_counter()
        img = grab_game_image()
        viewport = dict(_last_capture_viewport)
        with state_lock:
            req_epoch, run_snap, db_snap = state_epoch, copy.deepcopy(current_run), copy.deepcopy(gamedata)
        screen_state = extract_screen_state(img, db_snap)
        harvested: list[str] = []
        db_patch: dict = {}
        try:
            db_patch = auto_harvest_gamedata(screen_state, db_snap)
            if isinstance(db_patch, dict) and db_patch and (added := upsert_gamedata(db_patch)):
                harvested = list(added)
                with state_lock:
                    gamedata.clear(); gamedata.update(load_gamedata())
                    db_snap = copy.deepcopy(gamedata)
                    pills_snap = get_display_pills(current_run, gamedata)
                bridge.state_changed.emit(pills_snap)
        except Exception:
            pass

        res = solve_tactics(screen_state, db_snap, run_snap, mode="auto")
        total_ms = (time.perf_counter() - t0) * 1000.0
        if not isinstance(res, dict):
            if not is_auto:
                bridge.banner_sig.emit("本地求解异常", ["求解器返回格式无效。"])
            return

        scene = str(res.get("scene") or "").strip()
        title = str(res.get("title") or scene or "战术建议").strip()
        lines = [str(x).strip() for x in (res.get("lines") or []) if str(x).strip()]
        grid_lines = [str(x).rstrip("\r\n") for x in (res.get("grid_lines") or []) if str(x).strip()]
        if harvested and any(h.startswith("心得卡:") for h in harvested):
            lines.append("【自动入库】" + "、".join(h.split(":", 1)[1] for h in harvested if h.startswith("心得卡:")))
        _write_scan_debug(scene, viewport, total_ms, lines, grid_lines, screen_state.get("top_bar"), harvested)

        run_patch, state_patch = res.get("run_patch") or {}, res.get("state_patch") or {}
        if run_patch or state_patch:
            with state_lock:
                if req_epoch == state_epoch and apply_run_patch(current_run, run_patch, state_patch, gamedata):
                    bridge.state_changed.emit(get_display_pills(current_run, gamedata))

        if res.get("skip") or (not lines and not grid_lines):
            if is_auto:
                return
            bridge.result_sig.emit(
                {"scene": scene, "title": title,
                 "lines": lines or ["当前画面无策略操作点，切入【选人/中继/日程/商店/芯盒】自动推演。"],
                 "grid_lines": [], "elapsed_ms": total_ms})
            return

        render_sig = (scene, title, tuple(lines), tuple(grid_lines))
        if is_auto and render_sig == _last_render_sig:
            return
        _last_render_sig = render_sig
        bridge.result_sig.emit({"scene": scene, "title": title, "lines": lines, "grid_lines": grid_lines, "elapsed_ms": total_ms})
    except Exception as exc:
        if not is_auto:
            bridge.banner_sig.emit("本地求解出错", [str(exc)])
    finally:
        busy = False; bridge.done.emit()


def auto_watch_loop(bridge: Bridge, overlay_ref) -> None:
    """Smart F8 auto-pilot watcher (foreground-only, click-boosted settle, zero-flicker)."""
    prev_grid: np.ndarray | None = None
    last_analyzed_grid: np.ndarray | None = None
    last_scan_ts = 0.0
    last_click_ts = 0.0
    stable_ticks = 0
    while not _stop_event.is_set():
        time.sleep(0.20)
        if not auto_enabled or not overlay_ref.isVisible() or busy:
            stable_ticks = 0
            continue
        try:
            ov_hwnd = int(overlay_ref.winId())
        except Exception:
            ov_hwnd = 0
        if not is_game_foreground(ov_hwnd):
            stable_ticks = 0
            continue
        now = time.monotonic()
        # Passive read-only left mouse button check (click-boosted settle, zero simulation)
        try:
            if ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000:
                last_click_ts = now
        except Exception:
            pass
        if _force_auto_rescan.is_set():
            _force_auto_rescan.clear()
            last_analyzed_grid = None
        try:
            cur_grid = _frame_tile_grid(grab_game_image())
        except Exception:
            continue
        if prev_grid is None:
            prev_grid = cur_grid
            stable_ticks = 1
            continue
        step_diff, step_changed = _auto_tile_diff(cur_grid, prev_grid)
        prev_grid = cur_grid
        if step_diff < 1.8 and step_changed <= 2:
            stable_ticks += 1
        else:
            stable_ticks = 0
            continue
        need_ticks = 2 if (now - last_click_ts) <= 1.2 else 3
        if stable_ticks < need_ticks or (now - last_scan_ts) < 0.55:
            continue
        if last_analyzed_grid is not None:
            ana_diff, ana_changed = _auto_tile_diff(cur_grid, last_analyzed_grid)
            if ana_diff < 4.0 and ana_changed < 4:
                continue
        last_analyzed_grid = cur_grid
        last_scan_ts = now
        stable_ticks = 0
        bridge.trigger.emit("auto", True)


def main() -> None:
    global busy, auto_enabled
    sys.stdout = sys.stdout or open(os.devnull, "w", encoding="utf-8")
    sys.stderr = sys.stderr or open(os.devnull, "w", encoding="utf-8")
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("vring.vcs.advisor.107")
    except Exception:
        pass

    app = QApplication(sys.argv); app.setQuitOnLastWindowClosed(False)
    ico_path = resource_path("app.ico")
    icon = QIcon(ico_path) if os.path.exists(ico_path) else make_fallback_icon()
    icon = make_fallback_icon() if icon.isNull() else icon
    app.setWindowIcon(icon)

    with state_lock:
        gamedata.clear(); gamedata.update(load_gamedata())
        current_run.clear(); current_run.update(load_current_run())
        init_pills = get_display_pills(current_run, gamedata)
    warmup_ocr_async()

    tray = QSystemTrayIcon(icon, app); tray.setToolTip(f"VCS v{APP_VERSION} (Pure Local Offline)")

    def quit_app() -> None:
        _stop_event.set()
        for fn in (overlay.stop_timers, overlay.hide, tray.hide, keyboard.unhook_all):
            try:
                fn()
            except Exception:
                pass
        app.quit(); os._exit(0)

    def _mutate_pill(key: str, clear: bool = False) -> None:
        global state_epoch
        selected = remark = ""
        if not clear:
            title = dict(RUN_STATE_META).get(key, key)
            with state_lock:
                run_snap, db_snap = copy.deepcopy(current_run), copy.deepcopy(gamedata)
            prev_hwnd = 0
            try:
                prev_hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            except Exception:
                pass
            dlg = QuickStateDialog(key, title, run_snap, db_snap)
            try:
                accepted = dlg.exec() == QDialog.DialogCode.Accepted
            finally:
                try:
                    if prev_hwnd and prev_hwnd not in (int(overlay.winId()), int(dlg.winId())):
                        ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(prev_hwnd))
                except Exception:
                    pass
            if not accepted:
                return
            selected, remark = dlg.get_value()

        with state_lock:
            state_epoch += 1
            rs = current_run.setdefault("run_state", {})
            rs[key] = "" if clear else remark
            if key == "leader_skills":
                if clear:
                    current_run["captain"] = ""; current_run["run_protocols"] = []
                elif selected in (gamedata.get("protocols") or {}):
                    rps = list(current_run.get("run_protocols") or [])
                    if selected not in rps:
                        rps.append(selected)
                    current_run["run_protocols"] = rps
                elif selected:
                    current_run["captain"] = selected
            elif key == "roster_talent":
                if clear:
                    current_run["members"] = []
                elif selected:
                    mems = list(current_run.get("members") or [])
                    if selected not in mems and len(mems) < 4:
                        mems.append(selected)
                    current_run["members"] = mems
            elif key == "core_gap":
                current_run["core_box_name"] = "" if clear else (selected or current_run.get("core_box_name", ""))
            save_current_run(current_run)
            snap = get_display_pills(current_run, gamedata)
        overlay.update_state_view(snap)

    def on_reset_all() -> None:
        global state_epoch, _last_render_sig
        with state_lock:
            state_epoch += 1
            _last_render_sig = None
            fresh = reset_current_run()
            current_run.clear(); current_run.update(fresh)
            snap = get_display_pills(current_run, gamedata)
        _force_auto_rescan.set()
        overlay.update_state_view(snap); overlay.set_banner(*RESET_BANNER)

    obs_capture_mode = False

    def on_toggle_auto() -> None:
        global auto_enabled
        auto_enabled = not auto_enabled
        overlay.set_mode("auto" if auto_enabled else "paused")
        if auto_enabled:
            _force_auto_rescan.set()
            on_trigger("auto", False)

    overlay = Overlay(
        quit_app, on_reset_all,
        lambda k: _mutate_pill(k, False), lambda k: _mutate_pill(k, True),
        on_toggle_auto,
    )
    overlay.setWindowIcon(icon); overlay.update_state_view(init_pills)
    overlay.show(); apply_win32(int(overlay.winId()), exclude_from_capture=not obs_capture_mode)

    bridge = Bridge()
    bridge.result_sig.connect(overlay.set_result)
    bridge.banner_sig.connect(overlay.set_banner)
    bridge.state_changed.connect(overlay.update_state_view)
    bridge.done.connect(lambda: overlay.set_loading(False))

    def on_trigger(mode: str, is_auto: bool = False) -> None:
        global busy
        if busy:
            return
        busy = True
        if not is_auto:
            if overlay.collapsed:
                overlay.toggle_collapse()
            overlay.set_mode("auto" if auto_enabled else "paused")
            overlay.set_banner("推演中", ["本地推演中 // 正在识别当前界面并联合求解..."])
            overlay.set_loading(True)
        threading.Thread(target=solve_local, args=(mode, bridge, is_auto), daemon=True).start()

    def on_toggle() -> None:
        overlay.setVisible(not overlay.isVisible())
        if overlay.isVisible():
            apply_win32(int(overlay.winId()), exclude_from_capture=not obs_capture_mode)

    def on_obs_capture_toggled(checked: bool) -> None:
        nonlocal obs_capture_mode
        obs_capture_mode = bool(checked)
        apply_win32(int(overlay.winId()), exclude_from_capture=not obs_capture_mode)

    menu = QMenu()
    menu.setStyleSheet(
        "QMenu { background:#0D101A; color:#EEF2FF; border:1px solid #00F0FF; padding:4px; font-family:'Microsoft YaHei UI'; font-size:12px; }"
        "QMenu::item { padding:5px 18px; border-radius:2px; }"
        "QMenu::item:selected { background:rgba(0,240,255,45); color:#00F0FF; }"
        "QMenu::separator { height:1px; background:rgba(100,116,139,70); margin:3px 6px; }"
    )
    for label, slot in (
        ("显示/隐藏悬浮窗", on_toggle),
        ("新开一局(清空底牌)", on_reset_all),
        ("打开运行目录", lambda: os.startfile(app_dir())),
    ):
        act = QAction(label, menu); act.triggered.connect(slot); menu.addAction(act)
    act_obs = QAction("录屏展示模式(允许OBS捕获)", menu)
    act_obs.setCheckable(True)
    act_obs.setChecked(False)
    act_obs.toggled.connect(on_obs_capture_toggled)
    menu.addAction(act_obs)
    menu.addSeparator()
    act_q = QAction("退出", menu); act_q.triggered.connect(quit_app); menu.addAction(act_q)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: on_toggle() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()

    bridge.trigger.connect(on_trigger)
    bridge.toggle_auto.connect(on_toggle_auto)
    bridge.toggle.connect(on_toggle)
    bridge.collapse_sig.connect(overlay.toggle_collapse)
    bridge.quit_sig.connect(quit_app)

    keyboard.add_hotkey("f8", lambda: bridge.toggle_auto.emit())
    keyboard.add_hotkey("f9", lambda: bridge.trigger.emit("auto", False))
    keyboard.add_hotkey("f10", lambda: bridge.toggle.emit())
    keyboard.add_hotkey("f11", lambda: bridge.collapse_sig.emit())
    keyboard.add_hotkey("ctrl+f12", lambda: bridge.quit_sig.emit())

    threading.Thread(target=auto_watch_loop, args=(bridge, overlay), daemon=True, name="vcs-auto-watch").start()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
