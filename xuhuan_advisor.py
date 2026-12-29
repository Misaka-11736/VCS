"""VCS v1.1.7 — Pure Local Offline Cyber-HUD for Virtual Circle (虚环) with OTA hot-update."""
from __future__ import annotations
import copy, ctypes, html, json, math, os, re, sys, threading, time
from ctypes import wintypes as W
import cv2, keyboard, mss, numpy as np
from PIL import Image, ImageDraw
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QPushButton, QScrollArea, QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget)
from ocr_engine import is_ocr_ready, warmup_ocr_async
import solver as _solver
from solver import auto_harvest_gamedata, solve_tactics
from store import (APP_VERSION, RUN_STATE_META, app_dir, apply_run_patch, get_display_pills,
    load_current_run, load_gamedata, reset_current_run, resource_path, save_current_run, save_gamedata, upsert_gamedata)
from updater import apply_full_zip_or_open, apply_hotpatch, bundled_exe_version, check_for_update, clear_boot_guard, spawn_relaunch
from vision_ocr import extract_screen_state
HUD_W, MINI_W, MINI_H, CW, LEFT_X, TOP_Y, RIGHT_M, CLAMP_M, CHAMFER = 398, 196, 32, 376, 145, 10, 14, 4, 10.0
AL, WA, WF, MB, AA = Qt.AlignmentFlag, Qt.WidgetAttribute, Qt.WindowType, Qt.MouseButton, QPainter.RenderHint.Antialiasing
THEME = {"auto": ("#00F0FF", "#7B61FF", "#00F0FF", "AUTO:ON", "rgba(0,240,255,34)", (123, 97, 255, 70)),
         "paused": ("#64748B", "#475569", "#38BDF8", "AUTO:OFF", "rgba(100,116,139,28)", (100, 116, 139, 65))}
THEME["steady"] = THEME["auto"]
_HL = re.compile(r"(【[^】]+】|\(\s*\d+\s*,\s*\d+\s*\)|\(\s*\d+\s*行\s*,\s*\d+\s*列\s*\)|\[[^\]]+\]|⚡\s*\d+(?:\.\d+)?ms)")
_GT = re.compile(r"((?<![0-9A-Za-z])0[123](?![0-9A-Za-z])|⚠|开|剑|特|★|空|锁|▪)")
_GC = {"01": "#4ADE80", "02": "#4ADE80", "03": "#4ADE80", "⚠": "#FF4D6D", "开": "#00F0FF", "剑": "#C084FC", "特": "#C084FC", "★": "#FACC15"}
_AC = {"破招": ("#451A03", "#F59E0B"), "格挡": ("#2E1065", "#8B5CF6"), "会心": ("#4C0519", "#F43F5E"), "闪避": ("#083344", "#06B6D4")}
_SN = {"七海Nana7mi": "七海", "雪糕cheese": "雪糕", "东爱璃Lovely": "东爱璃", "宣小纸不怕火": "宣小纸", "白神遥Haruka": "白神遥", "恬豆发芽了": "恬豆", "伊万酱哒油": "伊万"}
_ET = ("chrome", "edge", "firefox", "brave", "opera", "vscode", "visual studio", "cursor", "antigravity", "pycharm", "notepad", "explorer", "资源管理器")
_EC = {"chrome_widgetwin_1", "chrome_widgetwin_0", "mozillawindowclass", "cabinetwclass", "explorewclass", "progman", "workerw",
       "shell_traywnd", "txguifoundation", "qt5qwindowicon", "qt6qwindowicon", "notepad", "consolewindowclass", "applicationframewindow"}
_BQ = "QPushButton{background:%s;color:%s;border:1px solid %s;border-radius:2px;font:bold 10px 'Microsoft YaHei UI';padding:0;}"
_HV = "QPushButton:hover{background:rgba(0,240,255,55);color:#FFF;border-color:#00F0FF;}"
_CY, _GR = _BQ % ("rgba(0,240,255,34)", "#00F0FF", "#00F0FF") + _HV, _BQ % ("rgba(100,116,139,32)", "#CBD5E1", "rgba(100,116,139,95)") + _HV
_PU = _BQ % ("rgba(123,97,255,36)", "#C4B5FD", "rgba(167,139,250,150)") + _HV
_UP = _BQ % ("rgba(16,185,129,48)", "#4ADE80", "#4ADE80") + "QPushButton:hover{background:rgba(74,222,128,85);color:#FFF;}"
_UPA = _BQ % ("rgba(250,204,21,42)", "#FDE047", "#FACC15") + "QPushButton:hover{background:rgba(250,204,21,85);color:#FFF;}"
_RD = _BQ % ("rgba(100,116,139,32)", "#CBD5E1", "rgba(100,116,139,90)") + "QPushButton:hover{background:#FF2A6D;color:#FFF;}"
_APP_QSS = ("QComboBox,QLineEdit{background:#131826;color:#EEF2FF;border:1px solid rgba(0,240,255,120);border-radius:3px;padding:4px 8px;font-size:12px;}"
            "QComboBox QAbstractItemView,QMenu{background:#0D101A;color:#EEF2FF;}QScrollArea{background:#0B101D;border:1px solid rgba(0,240,255,65);}"
            "QMenu{border:1px solid #00F0FF;padding:4px;font-size:12px;}QMenu::item{padding:5px 18px;}QMenu::item:selected{background:rgba(0,240,255,45);}")
state_lock, state_epoch, gamedata, current_run = threading.Lock(), 0, {}, {}
busy, auto_enabled, modal_open, obs_capture_mode = False, True, False, False
_overlay_screen_rect: tuple[int, int, int, int] | None = None
_last_capture_viewport, _last_render_sig, _U32 = {}, None, None
_auto_collapsed_active, _story_manual_override, _sparse_story_streak = False, False, 0
_stop_event, _force_auto_rescan = threading.Event(), threading.Event()
def _av(): return QApplication.primaryScreen().availableGeometry()
def _clamp(x: int, y: int, w: int, h: int, av=None) -> tuple[int, int]:
    g = av or _av()
    return max(g.left() + CLAMP_M, min(int(x), g.right() - int(w) - CLAMP_M)), max(g.top() + CLAMP_M, min(int(y), g.bottom() - int(h) - CLAMP_M))
def _banner(k: str) -> tuple[str, list[str]]:
    if isinstance(v := (gamedata.get("ui_config") or {}).get(k), (list, tuple)) and len(v) == 2: return str(v[0]), [str(x) for x in (v[1] or [])]
    return ("【新局重置完成】打开【团队看板】同步底牌", ["F8 自动 · F9 快照"]) if k == "reset_banner" else (f"【VCS v{APP_VERSION}】自动同步开启", ["点【教程】 | F8-F11"])
def _cfg(w, **kw):
    for k, v in kw.items():
        getattr(w, k)(*v) if isinstance(v, tuple) else getattr(w, k)(v)
    return w
def _lay(cls, p=None, m=(0, 0, 0, 0), sp=0, items=()):
    l = _cfg(cls(p), setContentsMargins=m, setSpacing=sp)
    for it in items: l.addStretch() if it == "S" else l.addWidget(it) if isinstance(it, QWidget) else l.addLayout(it)
    return l
def _lbl(t: str = "", css: str = "", wrap: bool = False, ghost: bool = True, margin: int = 0) -> QLabel:
    w = _cfg(QLabel(t), setWordWrap=wrap, setTextFormat=Qt.TextFormat.RichText, setStyleSheet=css, setMargin=margin)
    if ghost: w.setAttribute(WA.WA_TransparentForMouseEvents, True)
    return w
def _btn(t: str, cb, css: str, sz=None, tip: str = "", df: bool = False) -> QPushButton:
    b = _cfg(QPushButton(t), setStyleSheet=css, setDefault=df, setToolTip=tip, setCursor=Qt.CursorShape.PointingHandCursor)
    if sz: _cfg(b, setFixedSize=sz, setFocusPolicy=Qt.FocusPolicy.NoFocus)
    b.clicked.connect(cb)
    return b
def _drect(p: QPainter, rc: QRectF, fill, bd: str, bw: float = 1.0, dash: bool = False) -> None:
    p.fillRect(rc, fill)
    p.setPen(QPen(QColor(bd), bw, Qt.PenStyle.DashLine if dash else Qt.PenStyle.SolidLine))
    p.drawRect(rc)
def _dtxt(p: QPainter, rc: QRectF, s: str, col: str, sz: int, fm: str = "Microsoft YaHei UI", b: bool = True, al=AL.AlignCenter) -> None:
    p.setFont(QFont(fm, sz, QFont.Weight.Bold if b else QFont.Weight.Normal))
    p.setPen(QColor(col))
    p.drawText(rc, al, s)
def build_chamfer_path(x0: float, y0: float, x1: float, y1: float, c: float) -> QPainterPath:
    p = QPainterPath()
    p.moveTo(x0 + c, y0)
    for pt in ((x1, y0), (x1, y1 - c), (x1 - c, y1), (x0, y1), (x0, y0 + c)): p.lineTo(*pt)
    p.closeSubpath()
    return p
def format_result_html(scene: str, lines: list[str], grid_lines: list[str], elapsed_ms: float | None, mode: str) -> str:
    ac, _, hl, *_ = THEME.get(mode, THEME["auto"])
    parts: list[str] = []
    if t := (scene or "").strip():
        t = t if t.startswith("【") and t.endswith("】") else f"【{t}】"
        ms = "" if elapsed_ms is None or elapsed_ms < 0 else (f"{elapsed_ms:.1f}" if elapsed_ms < 1.0 else str(int(round(elapsed_ms))))
        b = f' <span style="background:#0F172A;color:{ac};border:1px solid {ac};font:bold 10px Consolas;">&nbsp;⚡{ms}ms&nbsp;</span>' if ms else ""
        parts.append(f'<p style="line-height:135%;margin:0 0 2px;color:{hl};font-weight:bold;">{html.escape(t)}{b}</p>')
    if raw := "\n".join(str(x).rstrip("\r\n") for x in grid_lines if str(x).strip()):
        tok = lambda m: f'<span style="color:{_GC.get(m[0], "#E2E8F0")};font-weight:bold;">{"⚠\uFE0E" if m[0] == "⚠" else m[0]}</span>'
        parts.append(f'<pre style="background:#050914;border-left:2px solid {ac};padding:4px 6px;margin:3px 0;'
                     f'font:11px Consolas;color:#E2E8F0;">{_GT.sub(tok, html.escape(raw))}</pre>')
    rows = [_HL.sub(lambda m: f'<span style="color:{hl};font-weight:600;">{m[0]}</span>',
                    html.escape(s if s.startswith("▸") else f"▸ {s}")).replace("⚠", '<span style="color:#FF4D6D;">⚠\uFE0E</span>')
            for x in lines if (s := str(x or "").strip())]
    if rows: parts.append(f'<p style="line-height:138%;margin:0;color:#F1F5F9;">{"<br>".join(rows)}</p>')
    return "".join(parts) or '<p style="margin:0;"></p>'
def make_fallback_icon() -> QIcon:
    pix, tri = QPixmap(64, 64), QPainterPath()
    pix.fill(Qt.GlobalColor.transparent)
    tri.moveTo(27, 23)
    for pt in ((42, 32), (27, 41)): tri.lineTo(*pt)
    tri.closeSubpath()
    with QPainter(pix) as p:
        p.setRenderHint(AA)
        for pen, br, m, arg in ((Qt.PenStyle.NoPen, "#121418", "drawRoundedRect", (QRectF(2, 2, 60, 60), 14, 14)),
                                (QPen(QColor("#FFF"), 4.2), Qt.BrushStyle.NoBrush, "drawEllipse", (QRectF(15, 15, 34, 34),)),
                                (Qt.PenStyle.NoPen, "#FFF", "drawPath", (tri,)), (Qt.PenStyle.NoPen, "#00F0FF", "drawEllipse", (QRectF(36, 19, 8, 8),))):
            _cfg(p, setPen=pen, setBrush=QColor(br) if isinstance(br, str) else br)
            getattr(p, m)(*arg)
    return QIcon(pix)
class _PT(ctypes.Structure): _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
def _u32():
    global _U32
    if _U32 is None:
        u = ctypes.windll.user32
        for n, a, r in (("IsWindowVisible", [W.HWND], W.BOOL), ("IsIconic", [W.HWND], W.BOOL),
                        ("GetClientRect", [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL), ("ClientToScreen", [W.HWND, ctypes.POINTER(_PT)], W.BOOL),
                        ("GetClassNameW", [W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int), ("GetWindowTextW", [W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int),
                        ("GetForegroundWindow", [], W.HWND), ("GetWindowLongPtrW", [W.HWND, ctypes.c_int], ctypes.c_ssize_t),
                        ("SetWindowLongPtrW", [W.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t)):
            fn = getattr(u, n)
            fn.argtypes, fn.restype = a, r
        _U32 = u
    return _U32
def get_game_client_rect(hwnd: int) -> dict | None:
    try:
        u, h, rc, pt = _u32(), W.HWND(int(hwnd)), W.RECT(), _PT(0, 0)
        if hwnd and u.IsWindowVisible(h) and not u.IsIconic(h) and u.GetClientRect(h, ctypes.byref(rc)) and u.ClientToScreen(h, ctypes.byref(pt)):
            w, hp = int(rc.right - rc.left), int(rc.bottom - rc.top)
            return {"left": int(pt.x), "top": int(pt.y), "width": w, "height": hp} if w > 0 and hp > 0 else None
    except Exception: pass
    return None
def find_game_hwnd() -> int:
    try:
        u, bkt, cbt = _u32(), ([], [], []), ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        u.EnumWindows.argtypes, u.EnumWindows.restype = [cbt, W.LPARAM], W.BOOL
        cb, tb = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(512)
        def _cb(h, _):
            if u.IsWindowVisible(h) and not u.IsIconic(h):
                c, t = cb.value[:max(0, u.GetClassNameW(h, cb, 256))].strip().lower(), tb.value[:max(0, u.GetWindowTextW(h, tb, 512))].strip().lower()
                if c not in _EC and not any(x in t for x in _ET):
                    hit = "虚环" in t or "virtual circle" in t or "virtualcircle" in t
                    if c in ("unitywndclass", "unrealwindow"): bkt[0 if hit else 2].append(int(h))
                    elif hit: bkt[1].append(int(h))
            return True
        fn = cbt(_cb)
        u.EnumWindows(fn, 0)
        return next((hi for b in bkt for hi in b if (rc := get_game_client_rect(hi)) and rc["width"] >= 640 and rc["height"] >= 360), 0)
    except Exception: return 0
def is_game_foreground(overlay_hwnd: int) -> bool:
    try: return bool((gh := find_game_hwnd()) and (fg := int(_u32().GetForegroundWindow() or 0)) and fg in (gh, int(overlay_hwnd or 0)))
    except Exception: return False
def crop_black_bars(img: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]]:
    w, h = img.size
    if w < 160 or h < 120: return img, (0, 0, w, h)
    g = cv2.resize(cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY), (160, 100), interpolation=cv2.INTER_AREA)
    rm, cm = np.flatnonzero(((g > 18).mean(1) >= 0.08) & (g.mean(1) > 8)), np.flatnonzero(((g > 18).mean(0) >= 0.08) & (g.mean(0) > 8))
    (y0, y1), (x0, x1) = ((int(rm[0]), int(rm[-1]) + 1) if len(rm) else (0, 100)), ((int(cm[0]), int(cm[-1]) + 1) if len(cm) else (0, 160))
    if (y0 >= 4 or y1 <= 96 or x0 >= 4 or x1 <= 156) and x1 - x0 >= 64 and y1 - y0 >= 40:
        box = (int(x0 * w / 160), int(y0 * h / 100), min(w, math.ceil(x1 * w / 160)), min(h, math.ceil(y1 * h / 100)))
        return img.crop(box), box
    return img, (0, 0, w, h)
def grab_game_image() -> Image.Image:
    global _last_capture_viewport
    rect = get_game_client_rect(find_game_hwnd())
    with mss.mss() as sct:
        if rect and rect["width"] >= 640 and rect["height"] >= 360: shot, src, base = sct.grab(rect), "game_client", rect
        else:
            m = sct.monitors[1]
            shot, src = sct.grab(m), "primary_monitor"
            base = {k: int(m.get(k, d)) for k, d in (("left", 0), ("top", 0), ("width", shot.size[0]), ("height", shot.size[1]))}
    raw = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    if obs_capture_mode and (ov := _overlay_screen_rect):
        ix0, iy0 = max(0, ov[0] - base["left"]), max(0, ov[1] - base["top"])
        ix1, iy1 = min(base["width"], ov[2] - base["left"]), min(base["height"], ov[3] - base["top"])
        if ix1 > ix0 and iy1 > iy0: ImageDraw.Draw(raw).rectangle([ix0, iy0, ix1, iy1], fill=(18, 22, 32))
    cropped, box = crop_black_bars(raw)
    _last_capture_viewport = {**base, "source": src, "crop_box": list(box), "cropped_size": list(cropped.size)}
    return cropped
def apply_win32(hwnd: int, exclude_from_capture: bool = True) -> None:
    try:
        u = _u32()
        u.SetWindowLongPtrW(hwnd, -20, u.GetWindowLongPtrW(hwnd, -20) | 0x08000088)
        u.SetWindowDisplayAffinity(W.HWND(hwnd), W.DWORD(0x11 if exclude_from_capture else 0x00))
    except Exception: pass
class Bridge(QObject):
    trigger, toggle_auto, toggle, collapse_sig = Signal(str, bool), Signal(), Signal(), Signal()
    auto_collapse_sig, result_sig, banner_sig = Signal(bool), Signal(dict), Signal(str, list)
    state_changed, done, quit_sig = Signal(dict), Signal(), Signal()
    update_found_sig = Signal(dict)
    update_done_sig = Signal(bool, str, str)
class _DragMixin:
    def mousePressEvent(self, e):
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft() if e.button() == MB.LeftButton else None
    def mouseMoveEvent(self, e):
        if self._drag and (e.buttons() & MB.LeftButton):
            pt = e.globalPosition().toPoint() - self._drag
            self.move(*_clamp(pt.x(), pt.y(), self.width(), self.height()))
    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)
class _ChamferDialog(_DragMixin, QDialog):
    def __init__(self, width: int, c: float = 10.0, bg=(13, 16, 26, 245)) -> None:
        super().__init__()
        self._drag, self._c, self._bg = None, c, QColor(*bg)
        _cfg(self, setWindowFlags=WF.FramelessWindowHint | WF.Dialog | WF.WindowStaysOnTopHint, setFixedWidth=width)
        self.setAttribute(WA.WA_TranslucentBackground, True)
    def _center(self) -> None:
        self.adjustSize()
        g = _av()
        self.move(*_clamp(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2, self.width(), self.height(), g))
    def paintEvent(self, _e) -> None:
        path = build_chamfer_path(1.5, 1.5, self.width() - 1.5, self.height() - 1.5, self._c)
        with QPainter(self) as p:
            _cfg(p, setRenderHint=AA, fillPath=(path, self._bg), setPen=QPen(QColor(0, 240, 255, 195), 1.5), drawPath=path)
class QuickStateDialog(_ChamferDialog):
    def __init__(self, key: str, title: str, run_s: dict, db_s: dict) -> None:
        super().__init__(360)
        om = {"leader_skills": (list(db_s.get("protocols") or {}) + list(db_s.get("characters") or {}), str(run_s.get("captain") or "")),
              "roster_talent": (list(db_s.get("characters") or {}), str((run_s.get("members") or [""])[0])),
              "core_gap": (list(db_s.get("core_boxes") or {}), str(run_s.get("core_box_name") or ""))}
        opts, cur = om.get(key, (["敌1回合:破招", "敌1回合:格挡", "敌1回合:会心", "敌1回合:闪避"], ""))
        self.combo, self.edit = QComboBox(), QLineEdit(str((run_s.get("run_state") or {}).get(key, "") or ""))
        self.combo.addItem("（快速选择）", "")
        for nm in dict.fromkeys(str(x).strip() for x in opts if str(x).strip()): self.combo.addItem(nm, nm)
        if cur and (i := self.combo.findData(cur)) >= 0: self.combo.setCurrentIndex(i)
        self.edit.setPlaceholderText("自由备注（留空自动生成或保留下拉）")
        self.edit.returnPressed.connect(self.accept)
        row = _lay(QHBoxLayout, items=("S", _btn("取消", self.reject, _GR), _btn("保存", self.accept, _CY, df=True)))
        hdr = _lbl(f'<span style="color:#00F0FF;">◈</span> VCS // {html.escape(title)}', "color:#E2E8F0;font:bold 12px Consolas;")
        _lay(QVBoxLayout, self, (16, 14, 16, 14), 8, (hdr, self.combo, self.edit, row))
        self._center()
        self.edit.setFocus()
    def get_value(self) -> tuple[str, str]: return str(self.combo.currentData() or ""), self.edit.text().strip()
class TutorialDialog(_ChamferDialog):
    def __init__(self, html_body: str = "") -> None:
        super().__init__(480, 12.0, (11, 16, 29, 248))
        hdr = _lbl('<span style="color:#00F0FF;">◈</span> VCS // 傻瓜版使用教程（人话版）', "color:#E2E8F0;font:bold 13px Consolas;")
        hr = _lay(QHBoxLayout, items=(hdr, "S", _btn("×", self.accept, _RD, (22, 22))))
        sc = _cfg(QScrollArea(), setWidgetResizable=True, setFrameShape=QFrame.Shape.NoFrame, setMinimumHeight=400, setMaximumHeight=500)
        body = html_body or (gamedata.get("ui_config") or {}).get("tutorial_html") or "<p>F8-F11 / Ctrl+F12</p>"
        sc.setWidget(_lbl(body, "background:#0B101D;color:#E2E8F0;", True, False, 12))
        _lay(QVBoxLayout, self, (16, 12, 16, 14), 8, (hr, sc, _btn("看懂了，开始使用", self.accept, _CY)))
        self._center()
class _StatePill(QFrame):
    def __init__(self, key: str, title: str, oe, oc) -> None:
        super().__init__()
        self._k, self._t, self._oe, self._oc = key, title, oe, oc
        _cfg(self, setFixedWidth=(CW - 6) // 2, setFocusPolicy=Qt.FocusPolicy.NoFocus, setCursor=Qt.CursorShape.PointingHandCursor,
             setToolTip="左键编辑 | 右键清空", setStyleSheet="QFrame{background:rgba(30,41,59,155);border:1px solid rgba(100,116,139,75);border-radius:4px;}")
        self._l = _lbl("", "background:transparent;border:none;font:11px 'Microsoft YaHei UI';", True)
        _lay(QVBoxLayout, self, (6, 4, 6, 4), items=(self._l,))
        self.set_value("")
    def set_value(self, v: str) -> None:
        b = f'<span style="color:#38BDF8;font-weight:bold;">{html.escape(s)}</span>' if (s := (v or "").strip()) else '<span style="color:#94A3B8;">待扫</span>'
        self._l.setText(f'<span style="color:#CBD5E1;">{self._t}：</span>{b}')
        self._l.adjustSize()
        self.adjustSize()
    def mousePressEvent(self, e): self._oe(self._k) if e.button() == MB.LeftButton else self._oc(self._k) if e.button() == MB.RightButton else None
class _StatusDot(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self._c, self._g = QColor("#00F0FF"), 0.7
        self.setAttribute(WA.WA_TransparentForMouseEvents, True)
    def set_state(self, hx: str, g: float) -> None:
        self._c, self._g = QColor(hx), g
        self.update()
    def paintEvent(self, _e) -> None:
        with QPainter(self) as p:
            _cfg(p, setRenderHint=AA, setPen=Qt.PenStyle.NoPen)
            for r, a in ((5.0, int(45 + 115 * self._g)), (2.7, int(175 + 80 * self._g))):
                c = QColor(self._c)
                c.setAlpha(a)
                _cfg(p, setBrush=c, drawEllipse=(QPointF(5, 5), r, r))
class CoreBoxBoardWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._layout: dict | None = None
        self.setFixedSize(CW, 236)
        self.setAttribute(WA.WA_TransparentForMouseEvents, True)
        self.setVisible(False)
    def set_layout_data(self, data: dict | None) -> bool:
        ok = isinstance(data, dict) and bool(data.get("fighters") or data.get("cards") or data.get("base_mask"))
        self._layout = dict(data) if ok else None
        self.setVisible(ok)
        self.update()
        return ok
    def paintEvent(self, _e) -> None:
        if not (d := self._layout): return
        bg, w, h, ox, oy, gp = QPainterPath(), float(self.width()), float(self.height()), 18.0, 34.0, 2.0
        cw, ch = (w - ox - 16) / 6, (h - oy - 15) / 6
        bg.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 4, 4)
        with QPainter(self) as p:
            _cfg(p, setRenderHint=AA, fillPath=(bg, QColor(5, 9, 20, 235)), setPen=QPen(QColor(0, 240, 255, 110), 1), drawPath=bg)
            _dtxt(p, QRectF(8, 3, w - 135, 16), f"❖ 《{d.get('box_name') or '芯盒'}》 预计★{int(d.get('pred_stars') or 0)}", "#00F0FF", 8, al=AL.AlignVCenter)
            _dtxt(p, QRectF(w - 134, 3, 126, 16), "青框=点开 ◆=特殊格", "#94A3B8", 7, b=False, al=AL.AlignVCenter | AL.AlignRight)
            for i in range(6):
                _dtxt(p, QRectF(ox + i * (cw + gp), 19, cw, 13), str(i + 1), "#64748B", 8, "Consolas")
                _dtxt(p, QRectF(2, oy + i * (ch + gp), 14, ch), str(i + 1), "#64748B", 8, "Consolas")
            bm, sp, add = int(d.get("base_mask") or 0), int(d.get("special_mask") or 0), {int(x) for x in (d.get("added_cells") or [])}
            fc = {(int(f["r"]) - 1 + dr) * 6 + int(f["c"]) - 1 + dc for f in (d.get("fighters") or []) for dr in (0, 1) for dc in (0, 1)}
            cm = {(int(c["r"]) - 1) * 6 + int(c["c"]) - 1: c for c in (d.get("cards") or [])}
            for idx in range(36):
                if idx in fc: continue
                r, c = divmod(idx, 6)
                rc, a, s, o = QRectF(ox + c * (cw + gp), oy + r * (ch + gp), cw, ch), idx in add, bool(sp & (1 << idx)), bool(bm & (1 << idx)) or idx in add
                if cp := cm.get(idx):
                    at, (bgc, bdc) = str(cp.get("attr") or ""), _AC.get(str(cp.get("attr") or ""), ("#1E293B", "#38BDF8"))
                    _drect(p, rc, QColor(bgc), "#00F0FF" if a else bdc, 1.8 if a else 1.2)
                    _dtxt(p, QRectF(rc.x(), rc.y() + 2, cw, ch * 0.52), str(cp.get("name") or "")[:5], "#FFF", 7)
                    _dtxt(p, QRectF(rc.x(), rc.y() + ch * 0.5, cw, ch * 0.45), f"★{int(cp.get('stars') or 0)}{at[:1]}", "#FDE047", 7, "Consolas")
                elif a:
                    _drect(p, rc, QColor(0, 240, 255, 28), "#00F0FF", 1.3, True)
                    _dtxt(p, rc, "◆点开" if s else "点开", "#00F0FF", 7)
                else:
                    _drect(p, rc, QColor("#1E293B" if o else "#090D16"), "#FACC15" if o and s else "#475569" if o else "#854D0E" if s else "#334155", 0.9)
                    if o or s: _dtxt(p, rc, ("◆空" if s else "空") if o else "◆特", "#FDE047" if o and s else "#64748B" if o else "#CA8A04", 7, b=False)
            for fp in (d.get("fighters") or []):
                rc = QRectF(ox + (int(fp["c"]) - 1) * (cw + gp), oy + (int(fp["r"]) - 1) * (ch + gp), cw * 2 + gp, ch * 2 + gp)
                g = QLinearGradient(rc.topLeft(), rc.bottomRight())
                _cfg(g, setColorAt=(0, QColor(6, 78, 59, 235)))
                g.setColorAt(1, QColor(14, 116, 144, 225))
                _drect(p, rc.adjusted(0.5, 0.5, -0.5, -0.5), g, "#4ADE80", 2.0)
                _dtxt(p, QRectF(rc.x(), rc.y() + 10, rc.width(), rc.height() * 0.36), f"0{int(fp['slot'])}", "#86EFAC", 9, "Consolas")
                nm = _SN.get(str(fp.get("name") or ""), str(fp.get("name") or ""))[:4]
                _dtxt(p, QRectF(rc.x(), rc.y() + rc.height() * 0.42, rc.width(), rc.height() * 0.42), nm, "#FFF", 10)
class Overlay(_DragMixin, QWidget):
    def __init__(self, on_close, on_reset, on_edit, on_clear, on_auto, on_tut, on_update=None) -> None:
        super().__init__()
        self._drag, self.mode, self.dock_side, self._ph = None, "auto", "left", 0.0
        self.is_loading = self.collapsed = self.pills_expanded = self._auto_collapsed = False
        self.has_update = False
        self.update_info: dict = {}
        _cfg(self, setWindowFlags=WF.FramelessWindowHint | WF.WindowStaysOnTopHint | WF.Tool | WF.WindowDoesNotAcceptFocus)
        for attr in (WA.WA_TranslucentBackground, WA.WA_ShowWithoutActivating): self.setAttribute(attr, True)
        self.header, self.body, self.drawer = QWidget(), QWidget(), QWidget()
        self.status_dot, self.title_lbl = _StatusDot(self.header), _lbl("", "color:#E2E8F0;font:bold 11px Consolas;")
        hr_it = [self.status_dot, self.title_lbl, "S"]
        self.update_btn = _btn("⬆更新", on_update or (lambda: None), _UP, (42, 18), "发现新版本，点击一键热更新")
        self.update_btn.setVisible(False)
        hr_it.append(self.update_btn)
        for at, tx, w, tp, cb, q in (("tutorial_btn", "教程", 34, "傻瓜版教程", on_tut, _PU), ("auto_btn", "AUTO:ON", 54, "自动同步(F8)", on_auto, _CY),
                                     ("pills_btn", "底牌", 32, "展开/收起底牌", self.toggle_pills, _GR), ("dock_btn", "⇄", 20, "贴左/贴右", self.toggle_dock, _GR),
                                     ("reset_btn", "↺", 18, "新开一局", on_reset, _GR), ("collapse_btn", "收起", 36, "折叠(F11)", self.toggle_collapse, _CY),
                                     ("close_btn", "×", 18, "退出(Ctrl+F12)", on_close, _RD)):
            setattr(self, at, _btn(tx, cb, q, (w, 18), tp))
            hr_it.append(getattr(self, at))
        _lay(QHBoxLayout, self.header, sp=3, items=hr_it)
        dg = _cfg(_lay(QGridLayout, self.drawer), setHorizontalSpacing=6, setVerticalSpacing=4)
        self.pills = {k: _StatePill(k, t, on_edit, on_clear) for k, t in RUN_STATE_META}
        for i, (k, _) in enumerate(RUN_STATE_META): dg.addWidget(self.pills[k], i // 2, i % 2)
        self.drawer.setVisible(False)
        self.board_widget = CoreBoxBoardWidget(self.body)
        self.label = _cfg(_lbl("", "color:#F1F5F9;font:12px 'Microsoft YaHei UI';", True), setFixedWidth=CW,
                          setSizePolicy=(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum))
        ft = _lbl('<span style="color:#94A3B8;font:10px Consolas;">[F8]自动 [F9]快照 [F10]隐身 [F11]折叠</span>',
                  "border-top:1px solid rgba(100,116,139,65);padding-top:4px;")
        _lay(QVBoxLayout, self.body, (0, 4, 0, 0), 5, (self.drawer, self.board_widget, self.label, ft))
        _lay(QVBoxLayout, self, (12, 7, 10, 8), 3, (self.header, self.body))
        self._tm = QTimer(self)
        self._tm.timeout.connect(self._tick)
        self._apply()
        g = _av()
        self.move(*_clamp(g.left() + LEFT_X, g.top() + TOP_Y, HUD_W, 112, g))
        self.set_banner(*_banner("startup_banner"))
    def _title(self) -> None:
        tag = ' <span style="color:#94A3B8;font-size:10px;">· 播片收起</span>' if self._auto_collapsed else ""
        full_lbl = " // HUD" if not self.has_update else ""
        self.title_lbl.setText(f'<span style="color:{THEME[self.mode][0]};">◈</span> VCS{tag if self.collapsed else full_lbl}')
    def _apply(self) -> None:
        ac, _, _, bd, bg, _ = THEME[self.mode]
        self._title()
        _cfg(self.auto_btn, setText=bd, setStyleSheet=_BQ % (bg, ac, ac) + _HV)
        self.pills_btn.setStyleSheet(_CY if self.pills_expanded else _GR)
        self.status_dot.set_state(ac, 0.5 * (1 + math.sin(self._ph)))
        self.update()
    def _sync(self) -> None:
        av, lx, rx, ty = _av(), self.x(), self.x() + self.width(), self.y()
        for w in (self.body, self.tutorial_btn, self.auto_btn, self.dock_btn, self.reset_btn, self.pills_btn): w.setVisible(not self.collapsed)
        self.update_btn.setVisible((not self.collapsed) and self.has_update)
        if self.collapsed:
            w, h, m, txt = MINI_W, MINI_H, (10, 0, 8, 0), "展开"
        else:
            self.drawer.setVisible(self.pills_expanded)
            self.pills_btn.setStyleSheet(_CY if self.pills_expanded else _GR)
            _cfg(self.label, setMinimumHeight=0)
            self.label.adjustSize()
            hl = self.label.heightForWidth(CW)
            self.label.setMinimumHeight(max(28, (hl if hl >= 0 else self.label.sizeHint().height()) + 2))
            self.body.layout().activate()
            self.layout().activate()
            w, m, txt = HUD_W, (12, 7, 10, 8), "收起"
            h = max(150 if self.pills_expanded else 92, min(self.layout().sizeHint().height() + 4, max(240, av.height() - 40)))
        _cfg(self.collapse_btn, setText=txt)
        _cfg(self.layout(), setContentsMargins=m)
        self._title()
        _cfg(self, setFixedSize=(w, h), move=_clamp(lx if self.dock_side == "left" else rx - w, ty, w, h, av))
        self.update()
    def toggle_pills(self) -> None:
        self.collapsed, self.pills_expanded = False, not self.pills_expanded
        self.drawer.setVisible(self.pills_expanded)
        self._sync()
    def toggle_dock(self) -> None:
        av, self.dock_side = _av(), ("right" if self.dock_side == "left" else "left")
        self.move(*_clamp(av.right() - self.width() - RIGHT_M if self.dock_side == "right" else av.left() + LEFT_X, self.y(), self.width(), self.height(), av))
    def toggle_collapse(self) -> None:
        global _auto_collapsed_active, _story_manual_override, _last_render_sig
        if self.collapsed and self._auto_collapsed:
            _story_manual_override, _last_render_sig = True, None
            _force_auto_rescan.set()
        self._auto_collapsed = _auto_collapsed_active = False
        self.collapsed = not self.collapsed
        self._sync()
    def set_auto_collapsed(self, active: bool) -> None:
        global _auto_collapsed_active
        if active != self._auto_collapsed and (not active or not self.collapsed):
            self._auto_collapsed = _auto_collapsed_active = self.collapsed = active
            self._sync()
    def set_mode(self, mode: str) -> None:
        if mode in THEME and mode != self.mode:
            self.mode = mode
            self._apply()
    def set_loading(self, loading: bool) -> None:
        self.is_loading = loading
        if self.isVisible(): self._tm.start(45 if loading else 120)
        self.update()
    def set_banner(self, scene: str, lines: list[str]) -> None:
        self.board_widget.set_layout_data(None)
        self.label.setText(format_result_html(scene, lines, [], None, self.mode))
        self._sync()
    def set_result(self, res: dict) -> None:
        if res.get("auto_collapse"): return self.set_auto_collapsed(True)
        if self._auto_collapsed: self._auto_collapsed = self.collapsed = False
        gl = [] if self.board_widget.set_layout_data(res.get("board_layout")) else [str(x) for x in (res.get("grid_lines") or []) if str(x).strip()]
        ti, lns = str(res.get("title") or res.get("scene") or "战术建议"), [str(x) for x in (res.get("lines") or []) if str(x).strip()]
        self.label.setText(format_result_html(ti, lns, gl, res.get("elapsed_ms"), self.mode))
        self._sync()
    def update_state_view(self, snap: dict) -> None:
        for k, pl in self.pills.items(): pl.set_value(str((snap or {}).get(k, "") or ""))
        if not self.collapsed and self.pills_expanded: self._sync()
    def set_update_available(self, info: dict) -> None:
        if not isinstance(info, dict) or not info.get("has_update"):
            self.has_update = False
            self.update_info = {}
            self.update_btn.setVisible(False)
            self._title()
            return
        ver = str(info.get("version") or "").strip()
        mode = str(info.get("mode") or "hotpatch")
        notes = str(info.get("notes") or "").strip() or "常规优化与规则更新"
        self.update_info = dict(info)
        self.has_update = True
        is_hot = mode == "hotpatch"
        self.update_btn.setEnabled(True)
        self.update_btn.setText("⬆更新" if is_hot else "⬆整包")
        self.update_btn.setStyleSheet(_UP if is_hot else _UPA)
        kind_txt = "点击一键秒级热更新并自动重启（保留全部本地协议进度）" if is_hot else "需下载新安装包，点击自动更新或打开发布页"
        self.update_btn.setToolTip(f"发现新版本 v{ver}：{notes}\n{kind_txt}")
        self._sync()
    def stop_timers(self) -> None: self._tm.stop()
    def _tick(self) -> None:
        self._ph += 0.18 if self.is_loading else 0.10
        self.status_dot.set_state(THEME[self.mode][0], 0.5 * (1 + math.sin(self._ph)))
        if self.is_loading: self.update()
    def _sync_rect(self) -> None:
        global _overlay_screen_rect
        rc = W.RECT()
        ok = self.isVisible() and ctypes.windll.user32.GetWindowRect(W.HWND(int(self.winId())), ctypes.byref(rc))
        _overlay_screen_rect = (rc.left, rc.top, rc.right, rc.bottom) if ok and rc.right > rc.left and rc.bottom > rc.top else None
    def moveEvent(self, e):
        super().moveEvent(e)
        self._sync_rect()
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_rect()
    def showEvent(self, e):
        super().showEvent(e)
        self._tm.start(45 if self.is_loading else 120)
        self._sync_rect()
    def hideEvent(self, e):
        global _overlay_screen_rect
        _overlay_screen_rect = None
        self._tm.stop()
        super().hideEvent(e)
    def paintEvent(self, _e) -> None:
        ac_s, sb_s, *_, sep = THEME[self.mode]
        ac, sb, x0, y0, x1, y1 = QColor(ac_s), QColor(sb_s), 2.0, 2.0, float(self.width()) - 2, float(self.height()) - 2
        c, bc, tk = min(CHAMFER, (y1 - y0) * 0.38), QColor(ac), QPen(ac, 2.0)
        pt = build_chamfer_path(x0, y0, x1, y1, c)
        bc.setAlpha(185)
        tk.setCapStyle(Qt.PenCapStyle.SquareCap)
        with QPainter(self) as p:
            _cfg(p, setRenderHint=AA, fillPath=(pt, QColor(13, 16, 26, 226)), setPen=QPen(bc, 1.5), drawPath=pt)
            if not self.collapsed and y1 - 8 > y0 + c + 10:
                g = _cfg(QLinearGradient(x0 + 5, y0 + c + 6, x0 + 5, y1 - 8), setColorAt=(0, ac))
                g.setColorAt(1, sb)
                _cfg(p, setPen=Qt.PenStyle.NoPen, setBrush=g, drawRoundedRect=(QRectF(x0 + 4.5, y0 + c + 6, 2.5, y1 - y0 - c - 14), 1, 1))
            p.setPen(tk)
            for p1, p2 in (((x1 - 12, y0), (x1, y0)), ((x1, y0), (x1, y0 + 12)), ((x0, y1 - 12), (x0, y1)), ((x0, y1), (x0 + 12, y1)),
                           ((x0, y0 + c + 6), (x0, y0 + c)), ((x0, y0 + c), (x0 + c, y0)), ((x1, y1 - c - 6), (x1, y1 - c)), ((x1, y1 - c), (x1 - c, y1))):
                p.drawLine(QPointF(*p1), QPointF(*p2))
            if not self.collapsed:
                sy = float(self.header.geometry().bottom() + 4)
                _cfg(p, setPen=QPen(QColor(*sep), 1), drawLine=(QPointF(x0 + 14, sy), QPointF(x1 - 12, sy)))
                if self.is_loading:
                    pulse, span, z, pk = 0.5 * (1.0 + math.sin(self._ph)), (x1 - 12) - (x0 + 14), QColor(ac), QColor(ac)
                    z.setAlpha(0)
                    pk.setAlpha(int(150 + 105 * pulse))
                    g = _cfg(QLinearGradient(x0 + 14 + span * (pulse - 0.22), sy, x0 + 14 + span * (pulse + 0.22), sy), setColorAt=(0, z))
                    g.setColorAt(0.5, pk)
                    g.setColorAt(1, z)
                    _cfg(p, setPen=Qt.PenStyle.NoPen, setBrush=g, drawRect=QRectF(x0 + 14, sy - 1, span, 2))
    def mouseDoubleClickEvent(self, e): self.toggle_collapse() if e.button() == MB.LeftButton else super().mouseDoubleClickEvent(e)
def _mask_tiles(grid: np.ndarray) -> np.ndarray:
    if not obs_capture_mode or not (vp := _last_capture_viewport) or not (ov := _overlay_screen_rect): return grid
    cs, cb = vp.get("cropped_size") or [vp.get("width") or 0, vp.get("height") or 0], vp.get("crop_box") or [0, 0, 0, 0]
    if cs[0] <= 0 or cs[1] <= 0: return grid
    vl, vt = (vp.get("left") or 0) + cb[0], (vp.get("top") or 0) + cb[1]
    x0, y0 = max(0, int((ov[0] - vl) / cs[0] * 12)), max(0, int((ov[1] - vt) / cs[1] * 6))
    x1, y1 = min(12, math.ceil((ov[2] - vl) / cs[0] * 12)), min(6, math.ceil((ov[3] - vt) / cs[1] * 6))
    if x1 > x0 and y1 > y0:
        out = grid.copy()
        out[y0:y1, x0:x1] = 0.0
        return out
    return grid
def solve_local(mode: str, bridge: Bridge, is_auto: bool = False) -> None:
    global busy, _last_render_sig, _story_manual_override, _sparse_story_streak
    try:
        if not is_ocr_ready(): return None if is_auto else bridge.banner_sig.emit("本地OCR未就绪", ["请检查 models/ 下 PP-OCRv5 ONNX 模型。"])
        t0, img, vp = time.perf_counter(), grab_game_image(), dict(_last_capture_viewport)
        with state_lock: ep, rs, ds = state_epoch, copy.deepcopy(current_run), copy.deepcopy(gamedata)
        st, hv = extract_screen_state(img, dict(ds, skip_avatar_talents=len(rs.get("member_talents") or {}) >= 4)), []
        try:
            if isinstance(pt := auto_harvest_gamedata(st, ds), dict) and pt and (ad := upsert_gamedata(pt)):
                hv = list(ad)
                with state_lock:
                    gamedata.clear()
                    gamedata.update(load_gamedata())
                    ds, pl = copy.deepcopy(gamedata), get_display_pills(current_run, gamedata)
                bridge.state_changed.emit(pl)
        except Exception: pass
        res, ms = solve_tactics(st, ds, rs, mode="auto"), (time.perf_counter() - t0) * 1000.0
        if not isinstance(res, dict): return
        sc, ti = str(res.get("scene") or "").strip(), str(res.get("title") or res.get("scene") or "战术建议").strip()
        lines = [str(x).strip() for x in (res.get("lines") or []) if str(x).strip()]
        gl = [str(x).rstrip("\r\n") for x in (res.get("grid_lines") or []) if str(x).strip()]
        if cs := [h.split(":", 1)[1] for h in hv if h.startswith("心得卡:")]: lines.append("【自动入库】" + "、".join(cs))
        try:
            dbg = {"scene": sc, "viewport": vp, "elapsed_ms": round(ms, 1), "lines": lines, "grid_lines": gl, "top_bar": st.get("top_bar"), "harvested": hv}
            with open(os.path.join(app_dir(), "last_scan_debug.json"), "w", encoding="utf-8") as f: json.dump(dbg, f, ensure_ascii=False, indent=2)
        except OSError: pass
        if (rp := res.get("run_patch") or {}) or (res.get("state_patch") or {}):
            with state_lock:
                if ep == state_epoch and apply_run_patch(current_run, rp, res.get("state_patch") or {}, gamedata):
                    bridge.state_changed.emit(get_display_pills(current_run, gamedata))
        if res.get("auto_collapse"):
            if is_auto:
                if _story_manual_override: return
                if str(res.get("story_kind") or "explicit") == "sparse_3d" and not _auto_collapsed_active:
                    _sparse_story_streak += 1
                    if _sparse_story_streak < 2: return
                _last_render_sig = ("STORY_OR_BATTLE",)
                return bridge.auto_collapse_sig.emit(True)
            msg = ["当前处于剧情/战斗演出画面，回到排班/商店/芯盒后自动展开。"]
            return bridge.result_sig.emit({"scene": sc, "title": ti, "grid_lines": [], "board_layout": None, "lines": msg, "elapsed_ms": ms})
        _sparse_story_streak = 0
        if sc != "UNKNOWN": _story_manual_override = False
        if res.get("skip") or (not lines and not gl):
            if is_auto: return bridge.auto_collapse_sig.emit(False) if (_auto_collapsed_active and sc != "UNKNOWN") else None
            msg = lines or ["当前画面无策略操作点，切入【选人/中继/日程/商店/芯盒】自动推演。"]
            return bridge.result_sig.emit({"scene": sc, "title": ti, "grid_lines": [], "lines": msg, "elapsed_ms": ms})
        sig = (sc, ti, tuple(lines), tuple(gl), json.dumps(res.get("board_layout") or {}, sort_keys=True, ensure_ascii=False))
        if not (is_auto and sig == _last_render_sig):
            _last_render_sig = sig
            bridge.result_sig.emit({"scene": sc, "title": ti, "lines": lines, "grid_lines": gl, "board_layout": res.get("board_layout"), "elapsed_ms": ms})
    except Exception as exc:
        if not is_auto: bridge.banner_sig.emit("本地求解出错", [str(exc)])
    finally:
        busy = False
        bridge.done.emit()
def auto_watch_loop(bridge: Bridge, ov) -> None:
    global _last_render_sig
    prev, last_ana, last_scan, last_clk, st_t, un_t, init = None, None, 0.0, 0.0, 0, 0, False
    _diff = lambda a, b: (float(np.sort((d := np.abs(a - b)).ravel())[:61].mean()), int((d > 6.5).sum()))
    while not _stop_event.is_set():
        time.sleep(0.15)
        if not auto_enabled or not ov.isVisible() or busy or modal_open or not is_ocr_ready():
            st_t = 0
            continue
        if find_game_hwnd() and not is_game_foreground(int(ov.winId())):
            st_t = un_t = 0
            continue
        now = time.monotonic()
        try:
            if ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000: last_clk = now
        except Exception: pass
        if _force_auto_rescan.is_set():
            _force_auto_rescan.clear()
            last_ana, init = None, False
        try:
            g = cv2.cvtColor(np.asarray(grab_game_image()), cv2.COLOR_RGB2GRAY)
            cur = _mask_tiles(cv2.resize(g, (12, 6), interpolation=cv2.INTER_AREA).astype(np.float32))
        except Exception: continue
        if not init:
            init, prev, last_ana, last_scan, st_t, un_t = True, cur, cur, now, 0, 0
            bridge.trigger.emit("auto", True)
            continue
        if prev is None:
            prev, st_t = cur, 1
            continue
        sd, sc = _diff(cur, prev)
        prev = cur
        if sd < 2.2 and sc <= 2:
            un_t, st_t = 0, st_t + 1
            if ov._auto_collapsed: _last_render_sig = None
        else:
            st_t, un_t = 0, un_t + 1
            if un_t >= 10 and not ov._auto_collapsed and now - last_scan >= 1.5:
                un_t, last_ana, last_scan = 0, cur, now
                bridge.trigger.emit("auto", True)
            continue
        if st_t < (1 if now - last_clk <= 1.2 else 2): continue
        if last_ana is not None:
            ad, ac = _diff(cur, last_ana)
            same = ad < 2.8 and ac < 2
            cd = (0.80 if same else 0.30) if ov._auto_collapsed else (0.60 if _sparse_story_streak == 1 else 0.30)
            if now - last_scan < cd or (same and not ov._auto_collapsed and _sparse_story_streak != 1): continue
        elif now - last_scan < 0.30: continue
        last_ana, last_scan, st_t = cur, now, 0
        bridge.trigger.emit("auto", True)
def main() -> None:
    global busy, auto_enabled, modal_open, obs_capture_mode
    sys.stdout = sys.stdout or open(os.devnull, "w", encoding="utf-8")
    sys.stderr = sys.stderr or open(os.devnull, "w", encoding="utf-8")
    try: ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("vring.vcs.advisor.117")
    except Exception: pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(_APP_QSS)
    ip = resource_path("app.ico")
    ic = QIcon(ip) if os.path.exists(ip) else make_fallback_icon()
    ic = make_fallback_icon() if ic.isNull() else ic
    app.setWindowIcon(ic)
    with state_lock:
        gamedata.clear()
        gamedata.update(load_gamedata())
        current_run.clear()
        current_run.update(load_current_run())
        init_p = get_display_pills(current_run, gamedata)
    warmup_ocr_async()
    def quit_app() -> None:
        _stop_event.set()
        for fn in (ov.stop_timers, ov.hide, tray.hide, keyboard.unhook_all):
            try: fn()
            except Exception: pass
        app.quit()
        os._exit(0)
    def _mut(k: str, clr: bool = False) -> None:
        global state_epoch, modal_open
        sel = rem = ""
        if not clr:
            with state_lock: rs, ds = copy.deepcopy(current_run), copy.deepcopy(gamedata)
            ph, dlg = int(ctypes.windll.user32.GetForegroundWindow() or 0), QuickStateDialog(k, dict(RUN_STATE_META).get(k, k), rs, ds)
            modal_open = True
            try: ok = dlg.exec() == QDialog.DialogCode.Accepted
            finally:
                modal_open = False
                if ph and ph not in (int(ov.winId()), int(dlg.winId())): ctypes.windll.user32.SetForegroundWindow(W.HWND(ph))
            if not ok: return
            sel, rem = dlg.get_value()
        with state_lock:
            state_epoch += 1
            current_run.setdefault("run_state", {})[k] = "" if clr else rem
            if k == "leader_skills":
                ps = gamedata.get("protocols") or {}
                if clr: current_run["captain"], current_run["run_protocols"] = "", []
                elif sel in ps and sel not in (rps := list(current_run.get("run_protocols") or [])): current_run["run_protocols"] = rps + [sel]
                elif sel and sel not in ps: current_run["captain"] = sel
            elif k == "roster_talent":
                if clr: current_run["members"] = []
                elif sel and sel not in (m := list(current_run.get("members") or [])) and len(m) < 4: current_run["members"] = m + [sel]
            elif k == "core_gap": current_run["core_box_name"] = "" if clr else (sel or current_run.get("core_box_name", ""))
            save_current_run(current_run)
            sn = get_display_pills(current_run, gamedata)
        ov.update_state_view(sn)
    def on_reset() -> None:
        global state_epoch, _last_render_sig
        with state_lock:
            state_epoch, _last_render_sig = state_epoch + 1, None
            _solver.clear_solver_cache()
            current_run.clear()
            current_run.update(reset_current_run())
            sn = get_display_pills(current_run, gamedata)
        _force_auto_rescan.set()
        ov.update_state_view(sn)
        ov.set_banner(*_banner("reset_banner"))
    def on_auto() -> None:
        global auto_enabled
        auto_enabled = not auto_enabled
        ov.set_mode("auto" if auto_enabled else "paused")
        if auto_enabled:
            _force_auto_rescan.set()
            on_trig("auto", False)
    def on_tut() -> None:
        global modal_open
        modal_open = True
        try: TutorialDialog().exec()
        finally: modal_open = False
    updating_flag = {"active": False}
    def _start_apply_update(info: dict) -> None:
        if updating_flag["active"]:
            return
        updating_flag["active"] = True
        ver = str(info.get("version") or "")
        mode = str(info.get("mode") or "hotpatch")
        ov.update_btn.setEnabled(False)
        ov.update_btn.setText("更新中")
        if mode == "hotpatch":
            br.banner_sig.emit(f"正在热更新 VCS v{ver}", ["多源校验下载中（自动保留本地协议与底牌进度）..."])
            def _dl_hot() -> None:
                ok, msg = apply_hotpatch(info.get("manifest") or {})
                br.update_done_sig.emit(ok, "hotpatch" if ok else "err", msg)
            threading.Thread(target=_dl_hot, daemon=True, name="vcs-ota-apply").start()
        else:
            br.banner_sig.emit(f"正在更新 VCS v{ver}", ["检测到核心组件升级，正在准备安装包..."])
            def _dl_zip() -> None:
                ok, msg = apply_full_zip_or_open(info.get("manifest") or {})
                br.update_done_sig.emit(ok, "zip" if ok else "browser", msg)
            threading.Thread(target=_dl_zip, daemon=True, name="vcs-zip-apply").start()
    def on_update_btn() -> None:
        if ov.has_update and ov.update_info:
            _start_apply_update(ov.update_info)
        else:
            on_check_update(manual=True)
    def on_check_update(manual: bool = False) -> None:
        if updating_flag["active"]:
            return
        if manual and ov.has_update and ov.update_info:
            _start_apply_update(ov.update_info)
            return
        if manual:
            br.banner_sig.emit("正在检查更新", [f"当前版本 v{APP_VERSION}（核心 v{bundled_exe_version()}），正在查询多源节点..."])
        def _worker() -> None:
            info = check_for_update(APP_VERSION, bundled_exe_version(), manual=manual)
            if info.get("has_update"):
                br.update_found_sig.emit(info)
                if manual:
                    ver = str(info.get("version") or "")
                    notes = str(info.get("notes") or "").strip() or "常规优化"
                    br.banner_sig.emit(f"发现新版本 v{ver}", [notes, "点顶栏【⬆更新】一键自动升级并保留本地进度"])
            elif manual:
                if info.get("ok"):
                    br.banner_sig.emit(f"已是最新版 v{APP_VERSION}", ["当前程序与官方仓库同步，无需更新"])
                else:
                    br.banner_sig.emit("暂时无法连接更新源", [str(info.get("error") or "网络繁忙，请稍后再试")])
        threading.Thread(target=_worker, daemon=True, name="vcs-ota-check").start()
    def on_update_done(ok: bool, kind: str, msg: str) -> None:
        updating_flag["active"] = False
        if ok and kind == "hotpatch":
            ov.set_banner(f"更新完成 v{msg}", ["即将自动重启生效，本地协议进度已完整保留..."])
            def _do_relaunch() -> None:
                if spawn_relaunch():
                    quit_app()
                else:
                    ov.set_banner(f"更新已就绪 v{msg}", ["自动拉起受阻，请手动关闭并重开 VCS 即可生效"])
            QTimer.singleShot(450, _do_relaunch)
        elif ok and kind == "zip":
            ov.set_banner("安装包就绪", ["正在自动替换并重启 VCS..."])
            QTimer.singleShot(450, quit_app)
        elif kind == "browser":
            ov.update_btn.setEnabled(True)
            ov.update_btn.setText("⬆整包")
            ov.set_banner("已打开发布页", ["请在浏览器下载最新安装包（覆盖解压保留本地配置）"])
        else:
            ov.update_btn.setEnabled(True)
            ov.update_btn.setText("⬆重试")
            ov.set_banner("更新未完成", [f"原因：{msg}", "旧版本不受影响，可稍后点击重试"])
    def on_toggle_auto_check(checked: bool) -> None:
        with state_lock:
            gamedata["auto_check_update"] = bool(checked)
            save_gamedata(gamedata)
    ov, br = Overlay(quit_app, on_reset, lambda k: _mut(k, False), lambda k: _mut(k, True), on_auto, on_tut, on_update_btn), Bridge()
    ov.setWindowIcon(ic)
    ov.update_state_view(init_p)
    ov.show()
    apply_win32(int(ov.winId()), exclude_from_capture=not obs_capture_mode)
    def on_trig(mode: str, is_auto: bool = False) -> None:
        global busy
        if busy: return
        busy = True
        if not is_auto:
            if ov.collapsed: ov.toggle_collapse()
            ov.set_mode("auto" if auto_enabled else "paused")
            ov.set_banner("推演中", ["本地推演中 // 正在识别当前界面并联合求解..."])
            ov.set_loading(True)
        threading.Thread(target=solve_local, args=(mode, br, is_auto), daemon=True).start()
    def on_tog() -> None:
        ov.setVisible(not ov.isVisible())
        if ov.isVisible(): apply_win32(int(ov.winId()), exclude_from_capture=not obs_capture_mode)
    def on_obs(ch: bool) -> None:
        global obs_capture_mode
        obs_capture_mode = bool(ch)
        apply_win32(int(ov.winId()), exclude_from_capture=not obs_capture_mode)
    for sg, sl in ((br.result_sig, ov.set_result), (br.banner_sig, ov.set_banner), (br.state_changed, ov.update_state_view),
                   (br.auto_collapse_sig, ov.set_auto_collapsed), (br.done, lambda: ov.set_loading(False)), (br.trigger, on_trig),
                   (br.toggle_auto, on_auto), (br.toggle, on_tog), (br.collapse_sig, ov.toggle_collapse), (br.quit_sig, quit_app),
                   (br.update_found_sig, ov.set_update_available), (br.update_done_sig, on_update_done)): sg.connect(sl)
    mn, tray = QMenu(), QSystemTrayIcon(ic, app)
    tray.setToolTip(f"VCS v{APP_VERSION} (Local + OTA)")
    for lb, sl in (("显示/隐藏悬浮窗", on_tog), ("傻瓜版使用教程", on_tut), ("新开一局(清空底牌)", on_reset),
                   ("检查更新 / 立即更新", lambda: on_check_update(True)), ("打开运行目录", lambda: os.startfile(app_dir()))):
        mn.addAction(a := QAction(lb, mn))
        a.triggered.connect(sl)
    mn.addAction(au := _cfg(QAction("启动时自动检查更新", mn), setCheckable=True, setChecked=bool(gamedata.get("auto_check_update", True))))
    au.toggled.connect(on_toggle_auto_check)
    mn.addAction(ao := _cfg(QAction("录屏展示模式(允许OBS捕获)", mn), setCheckable=True))
    ao.toggled.connect(on_obs)
    mn.addSeparator()
    mn.addAction(aq := QAction("退出", mn))
    aq.triggered.connect(quit_app)
    _cfg(tray, setContextMenu=mn).activated.connect(lambda r: on_tog() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()
    QTimer.singleShot(1500, clear_boot_guard)
    if bool(gamedata.get("auto_check_update", True)):
        QTimer.singleShot(1800, lambda: on_check_update(False))
    for hk, fn in (("f8", br.toggle_auto.emit), ("f9", lambda: br.trigger.emit("auto", False)),
                   ("f10", br.toggle.emit), ("f11", br.collapse_sig.emit), ("ctrl+f12", br.quit_sig.emit)): keyboard.add_hotkey(hk, fn)
    threading.Thread(target=auto_watch_loop, args=(br, ov), daemon=True, name="vcs-auto-watch").start()
    sys.exit(app.exec())
if __name__ == "__main__": main()
