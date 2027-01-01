"""VCS v1.1.8 — Pure Local Offline Cyber-HUD for Virtual Circle (虚环) with OTA hot-update."""
from __future__ import annotations
import copy, ctypes, html, json, math, os, re, sys, threading, time
from ctypes import wintypes as W
import cv2, keyboard, mss, numpy as np
from PIL import Image, ImageDraw
from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget)
from ocr_engine import is_ocr_ready, warmup_ocr_async
import solver as _solver
from solver import auto_harvest_gamedata, auto_harvest_profile, solve_tactics
import store as _store
from store import (APP_VERSION, RUN_STATE_META, app_dir, apply_profile_to_gamedata, apply_run_patch,
    check_protocol_equip_sync, get_display_pills, load_account_profile, load_current_run, load_gamedata,
    reset_current_run, resource_path, save_current_run, save_gamedata, upsert_account_profile, upsert_gamedata)
from updater import apply_full_zip_or_open, apply_hotpatch, bundled_exe_version, check_for_update, clear_boot_guard, spawn_relaunch
from vision_ocr import extract_screen_state, normalize_game_viewport
HUD_W, MINI_W, MINI_H, CW, LEFT_X, TOP_Y, RIGHT_M, CLAMP_M, CHAMFER = 398, 196, 32, 376, 145, 10, 14, 4, 10.0
AL, WA, WF, MB, AA = Qt.AlignmentFlag, Qt.WidgetAttribute, Qt.WindowType, Qt.MouseButton, QPainter.RenderHint.Antialiasing
THEME = {"auto": ("#00F0FF", "#7B61FF", "#00F0FF", "AUTO:ON", "rgba(0,240,255,34)", (123, 97, 255, 70)),
         "paused": ("#64748B", "#475569", "#38BDF8", "AUTO:OFF", "rgba(100,116,139,28)", (100, 116, 139, 65))}
THEME["steady"] = THEME["auto"]
_HL = re.compile(r"(【[^】]+】|\(\s*\d+\s*,\s*\d+\s*\)|\(\s*\d+\s*行\s*,\s*\d+\s*列\s*\)|\[[^\]]+\]|⚡\s*\d+(?:\.\d+)?ms)")
_GT = re.compile(r"((?<![0-9A-Za-z])0[123](?![0-9A-Za-z])|⚠|开|剑|特|★|空|锁|▪)")
_GC = {"01": "#4ADE80", "02": "#4ADE80", "03": "#4ADE80", "⚠": "#FF4D6D", "开": "#00F0FF", "剑": "#C084FC", "特": "#C084FC", "★": "#FACC15"}
_AC = {"破招": ("#451A03", "#F59E0B"), "格挡": ("#2E1065", "#8B5CF6"), "会心": ("#4C0519", "#F43F5E"), "闪避": ("#083344", "#06B6D4")}
_STYLE_CHAR = {"破招": "破", "格挡": "格", "会心": "会", "闪避": "闪"}
_MAX_MEMBERS = 5
_FRAME_GRID_W, _FRAME_GRID_H = 32, 18
_UI_FONT_STACK = "'Microsoft YaHei UI','Segoe UI','Segoe UI Symbol',sans-serif"
_ET = ("chrome", "edge", "firefox", "brave", "opera", "vscode", "visual studio", "cursor", "antigravity", "pycharm", "notepad", "explorer", "资源管理器")
_EC = {"chrome_widgetwin_1", "chrome_widgetwin_0", "mozillawindowclass", "cabinetwclass", "explorewclass", "progman", "workerw",
       "shell_traywnd", "txguifoundation", "qt5qwindowicon", "qt6qwindowicon", "notepad", "consolewindowclass", "applicationframewindow"}
_BQ = "QPushButton{background:%s;color:%s;border:1px solid %s;border-radius:2px;font:bold 10px 'Microsoft YaHei UI';padding:0;}"
_BQ_DLG = "QPushButton{background:%s;color:%s;border:1px solid %s;border-radius:3px;font:bold 11px 'Microsoft YaHei UI';padding:4px 14px;min-width:56px;min-height:24px;}"
_HV = "QPushButton:hover{background:rgba(0,240,255,55);color:#FFF;border-color:#00F0FF;}"
_CY, _GR = _BQ % ("rgba(0,240,255,34)", "#00F0FF", "#00F0FF") + _HV, _BQ % ("rgba(100,116,139,32)", "#CBD5E1", "rgba(100,116,139,95)") + _HV
_CY_DLG = _BQ_DLG % ("rgba(0,240,255,34)", "#00F0FF", "#00F0FF") + _HV
_GR_DLG = _BQ_DLG % ("rgba(100,116,139,32)", "#CBD5E1", "rgba(100,116,139,95)") + _HV
_PU = _BQ % ("rgba(123,97,255,36)", "#C4B5FD", "rgba(167,139,250,150)") + _HV
_UP = _BQ % ("rgba(16,185,129,48)", "#4ADE80", "#4ADE80") + "QPushButton:hover{background:rgba(74,222,128,85);color:#FFF;}"
_UPA = _BQ % ("rgba(250,204,21,42)", "#FDE047", "#FACC15") + "QPushButton:hover{background:rgba(250,204,21,85);color:#FFF;}"
_RD = _BQ % ("rgba(100,116,139,32)", "#CBD5E1", "rgba(100,116,139,90)") + "QPushButton:hover{background:#FF2A6D;color:#FFF;}"
_SCROLL_QSS = (
    "QScrollArea#hud_scroll{background:transparent;border:none;}"
    "QScrollArea#hud_scroll > QWidget > QWidget{background:transparent;}"
    "QScrollBar:vertical{background:rgba(15,23,42,90);width:5px;margin:0;border-radius:2px;}"
    "QScrollBar::handle:vertical{background:rgba(0,240,255,140);min-height:20px;border-radius:2px;}"
    "QScrollBar::handle:vertical:hover{background:#00F0FF;}"
    "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;border:none;}"
    "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:none;}"
)
_APP_QSS = ("QComboBox,QLineEdit,QSpinBox,QListWidget{background:#131826;color:#EEF2FF;border:1px solid rgba(0,240,255,120);border-radius:3px;padding:4px 8px;font-size:12px;}"
            "QListWidget{padding:2px;}"
            "QComboBox QAbstractItemView,QMenu{background:#0D101A;color:#EEF2FF;}QScrollArea{background:#0B101D;border:1px solid rgba(0,240,255,65);}"
            "QMenu{border:1px solid #00F0FF;padding:4px;font-size:12px;}QMenu::item{padding:5px 18px;}QMenu::item:selected{background:rgba(0,240,255,45);}"
            + _SCROLL_QSS)
state_lock, state_epoch, gamedata, current_run, account_profile = threading.Lock(), 0, {}, {}, {}
_profile_gate = {"mode": "normal"}
busy, auto_enabled, modal_open, obs_capture_mode = False, True, False, False
_overlay_screen_rect: tuple[int, int, int, int] | None = None
_last_capture_viewport, _last_render_sig, _U32 = {}, None, None
_auto_collapsed_active, _story_manual_override, _sparse_story_streak = False, False, 0
_stop_event, _force_auto_rescan = threading.Event(), threading.Event()
_wda_warned = False
_hide_tip_shown = False
_boot_guard_state = {"cleared": False, "ocr_ok": False, "ocr_err": False, "start_ts": 0.0}
_ui_prefs_lock = threading.Lock()


def _short_char_name(name: str, db: dict | None = None) -> str:
    fn = getattr(_store, "short_char_name", None)
    if callable(fn):
        return fn(name, db if db is not None else gamedata)
    s = str(name or "").strip()
    m = re.match(r"^([\u4e00-\u9fff]{2,4})", s)
    return m.group(1) if m else s[:4]


def ui_prefs_path() -> str:
    return os.path.join(app_dir(), "ui_prefs.json")


def load_ui_prefs() -> dict:
    defaults = {"x": None, "y": None, "dock_side": "left", "obs_capture_mode": False}
    path = ui_prefs_path()
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                out = dict(defaults)
                for k in ("x", "y"):
                    v = data.get(k)
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        out[k] = int(v)
                ds = str(data.get("dock_side") or "left")
                out["dock_side"] = ds if ds in ("left", "right") else "left"
                out["obs_capture_mode"] = bool(data.get("obs_capture_mode", False))
                return out
    except (OSError, ValueError, TypeError) as exc:
        print(f"[ui_prefs] load failed: {exc}", file=sys.stderr)
    return defaults


def save_ui_prefs(prefs: dict) -> bool:
    path = ui_prefs_path()
    clean = {
        "x": int(prefs["x"]) if isinstance(prefs.get("x"), (int, float)) and not isinstance(prefs.get("x"), bool) else None,
        "y": int(prefs["y"]) if isinstance(prefs.get("y"), (int, float)) and not isinstance(prefs.get("y"), bool) else None,
        "dock_side": "right" if prefs.get("dock_side") == "right" else "left",
        "obs_capture_mode": bool(prefs.get("obs_capture_mode", False)),
    }
    folder = os.path.dirname(os.path.abspath(path))
    tmp = ""
    with _ui_prefs_lock:
        try:
            os.makedirs(folder, exist_ok=True)
            tmp = os.path.join(folder, f".tmp_ui_prefs_{os.getpid()}_{threading.get_ident()}.json")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(clean, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            return True
        except OSError as exc:
            print(f"[ui_prefs] save failed: {exc}", file=sys.stderr)
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            return False


def _av():
    scr = QApplication.primaryScreen()
    return scr.availableGeometry() if scr is not None else QRectF(0, 0, 1920, 1080).toRect()


def _screen_geom_for(x: int, y: int, w: int, h: int):
    cx, cy = int(x) + int(w) // 2, int(y) + int(h) // 2
    scr = QApplication.screenAt(QPoint(cx, cy))
    if scr is not None:
        return scr.availableGeometry()
    screens = QApplication.screens()
    if screens:
        def _dist(s) -> int:
            c = s.availableGeometry().center()
            return (c.x() - cx) ** 2 + (c.y() - cy) ** 2
        return min(screens, key=_dist).availableGeometry()
    return _av()


def _clamp(x: int, y: int, w: int, h: int, av=None) -> tuple[int, int]:
    g = av if av is not None else _screen_geom_for(x, y, w, h)
    nx = max(g.left() + CLAMP_M, min(int(x), g.right() - int(w) - CLAMP_M))
    ny = max(g.top() + CLAMP_M, min(int(y), g.bottom() - int(h) - CLAMP_M))
    return nx, ny


def _banner(k: str) -> tuple[str, list[str]]:
    if isinstance(v := (gamedata.get("ui_config") or {}).get(k), (list, tuple)) and len(v) == 2: return str(v[0]), [str(x) for x in (v[1] or [])]
    return ("新局重置完成 · 打开【团队看板】同步底牌", ["F8 自动 · F9 快照"]) if k == "reset_banner" else (f"VCS v{APP_VERSION} 自动同步已开启", ["点【教程】查看说明 · F8-F11 快捷键"])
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
    p.setBrush(Qt.BrushStyle.NoBrush)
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
def _format_grid_table_html(grid_lines: list[str], accent: str) -> str:
    cleaned = [str(x).rstrip("\r\n") for x in grid_lines if str(x).strip()]
    if not cleaned:
        return ""
    tok_fn = lambda m: (
        f'<span style="color:{_GC.get(m[0], "#E2E8F0")};font-weight:bold;">'
        f'{"⚠\uFE0E" if m[0] == "⚠" else m[0]}</span>'
    )
    rows_html: list[str] = []
    for line in cleaned:
        stripped = line.strip()
        # Column header line like "1 2 3 4 5 6"
        if re.fullmatch(r"\d+(?:\s+\d+)+", stripped):
            cols = stripped.split()
            cells = ['<td style="padding:1px 3px;color:#64748B;text-align:center;">&nbsp;</td>']
            for col in cols:
                cells.append(f'<td style="padding:1px 4px;color:#64748B;text-align:center;font:bold 10px Consolas;">{html.escape(col)}</td>')
            rows_html.append(f"<tr>{''.join(cells)}</tr>")
            continue
        # Row with bracket tokens like "1 [空][01][01][特][空][锁]"
        m_row = re.match(r"^\s*(\d+)\s*((?:\[[^\]]+\]\s*)+)$", line)
        if m_row:
            rlabel = html.escape(m_row.group(1))
            tokens = re.findall(r"\[[^\]]+\]", m_row.group(2))
            cells = [f'<td style="padding:1px 3px;color:#64748B;text-align:center;font:bold 10px Consolas;">{rlabel}</td>']
            for tk in tokens:
                inner = _GT.sub(tok_fn, html.escape(tk))
                cells.append(f'<td style="padding:1px 3px;color:#E2E8F0;text-align:center;white-space:nowrap;font:11px Consolas;">{inner}</td>')
            rows_html.append(f"<tr>{''.join(cells)}</tr>")
            continue
        rows_html.append(f'<tr><td colspan="7" style="padding:1px 4px;color:#E2E8F0;font:11px Consolas;">{_GT.sub(tok_fn, html.escape(stripped))}</td></tr>')
    inner_table = f'<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;font:11px Consolas;color:#E2E8F0;">{"".join(rows_html)}</table>'
    return (
        f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:3px 0;background:#050914;border-collapse:collapse;">'
        f'<tr><td width="3" style="background:{accent};padding:0;"></td>'
        f'<td style="padding:4px 6px;background:#050914;">{inner_table}</td></tr></table>'
    )


def format_result_html(scene: str, lines: list[str], grid_lines: list[str], elapsed_ms: float | None, mode: str) -> str:
    ac, _, hl, *_ = THEME.get(mode, THEME["auto"])
    parts: list[str] = []
    if t := (scene or "").strip():
        t = t if t.startswith("【") else f"【{t}】"
        ms = "" if elapsed_ms is None or elapsed_ms < 0 else (f"{elapsed_ms:.1f}" if elapsed_ms < 1.0 else str(int(round(elapsed_ms))))
        b = f' <span style="background:#0F172A;color:{ac};border:1px solid {ac};font:bold 10px Consolas;">&nbsp;⚡{ms}ms&nbsp;</span>' if ms else ""
        parts.append(f'<p style="line-height:135%;margin:0 0 2px;color:{hl};font-weight:bold;">{html.escape(t)}{b}</p>')
    if grid_html := _format_grid_table_html(grid_lines, ac):
        parts.append(grid_html)
    rows = [_HL.sub(lambda m: f'<span style="color:{hl};font-weight:600;">{m[0]}</span>',
                    html.escape(s if s.startswith("▸") else f"▸ {s}"))
            .replace("▸", f'<span style="font-family:\'Segoe UI Symbol\',sans-serif;">▸</span>')
            .replace("⚠", '<span style="color:#FF4D6D;">⚠\uFE0E</span>')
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
        sigs = (
            ("IsWindowVisible", [W.HWND], W.BOOL),
            ("IsIconic", [W.HWND], W.BOOL),
            ("GetClientRect", [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL),
            ("GetWindowRect", [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL),
            ("ClientToScreen", [W.HWND, ctypes.POINTER(_PT)], W.BOOL),
            ("GetClassNameW", [W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int),
            ("GetWindowTextW", [W.HWND, W.LPWSTR, ctypes.c_int], ctypes.c_int),
            ("GetForegroundWindow", [], W.HWND),
            ("SetForegroundWindow", [W.HWND], W.BOOL),
            ("GetWindowLongPtrW", [W.HWND, ctypes.c_int], ctypes.c_ssize_t),
            ("SetWindowLongPtrW", [W.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t),
            ("SetWindowDisplayAffinity", [W.HWND, W.DWORD], W.BOOL),
            ("GetAsyncKeyState", [ctypes.c_int], ctypes.c_short),
        )
        for n, a, r in sigs:
            fn = getattr(u, n)
            fn.argtypes, fn.restype = a, r
        _U32 = u
    return _U32


def _safe_set_foreground(hwnd: int) -> bool:
    if not hwnd:
        return False
    try:
        return bool(_u32().SetForegroundWindow(W.HWND(int(hwnd))))
    except (OSError, AttributeError, ValueError):
        return False


def _safe_get_foreground() -> int:
    try:
        return int(_u32().GetForegroundWindow() or 0)
    except (OSError, AttributeError, ValueError):
        return 0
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
def is_game_foreground(overlay_hwnd: int, cached_hwnd: int | None = None) -> bool:
    try:
        gh = cached_hwnd if cached_hwnd is not None else find_game_hwnd()
        fg = int(_u32().GetForegroundWindow() or 0)
        return bool(gh and fg and fg in (gh, int(overlay_hwnd or 0)))
    except (OSError, AttributeError, ValueError):
        return False
def crop_black_bars(img: Image.Image) -> tuple[Image.Image, tuple[int, int, int, int]]:
    w, h = img.size
    if w < 160 or h < 120:
        return img, (0, 0, w, h)
    try:
        res = normalize_game_viewport(img)
        if isinstance(res, tuple) and len(res) == 2:
            norm_img, meta = res
            if isinstance(meta, dict) and isinstance(meta.get("box"), (tuple, list)) and len(meta["box"]) == 4:
                bx = tuple(int(v) for v in meta["box"])
                return norm_img, bx
            if isinstance(meta, (tuple, list)) and len(meta) == 4:
                return norm_img, tuple(int(v) for v in meta)
    except (OSError, ValueError, TypeError):
        pass
    return img, (0, 0, w, h)
def grab_game_image(cached_hwnd: int | None = None) -> Image.Image:
    global _last_capture_viewport
    gh = cached_hwnd if cached_hwnd is not None else find_game_hwnd()
    rect = get_game_client_rect(gh)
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


def apply_win32(hwnd: int, exclude_from_capture: bool = True) -> bool:
    try:
        u = _u32()
        h = W.HWND(int(hwnd))
        u.SetWindowLongPtrW(h, -20, u.GetWindowLongPtrW(h, -20) | 0x08000088)
        ok = bool(u.SetWindowDisplayAffinity(h, W.DWORD(0x11 if exclude_from_capture else 0x00)))
        return ok
    except (OSError, AttributeError, ValueError):
        return False
class Bridge(QObject):
    trigger, toggle_auto, toggle, collapse_sig = Signal(str, bool), Signal(), Signal(), Signal()
    auto_collapse_sig, result_sig, banner_sig = Signal(bool), Signal(dict), Signal(str, list)
    state_changed, done, quit_sig = Signal(dict), Signal(), Signal()
    update_found_sig = Signal(dict)
    update_done_sig = Signal(bool, str, str)
    profile_done_sig = Signal()
class _DragMixin:
    def _on_drag_finished(self) -> None:
        return None
    def mousePressEvent(self, e):
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft() if e.button() == MB.LeftButton else None
    def mouseMoveEvent(self, e):
        if self._drag and (e.buttons() & MB.LeftButton):
            pt = e.globalPosition().toPoint() - self._drag
            self.move(*_clamp(pt.x(), pt.y(), self.width(), self.height()))
    def mouseReleaseEvent(self, e):
        had_drag = self._drag is not None
        self._drag = None
        super().mouseReleaseEvent(e)
        if had_drag:
            self._on_drag_finished()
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


def _format_enemy_strategy_label(strategy: str) -> str:
    s = str(strategy or "").strip()
    if not s:
        return ""
    if s in _AC:
        return f"敌1回合:{s}"
    return s


def _extract_strategy_token(text: str) -> str:
    s = str(text or "").strip()
    for st in ("破招", "格挡", "会心", "闪避"):
        if st in s:
            return st
    return ""


def apply_quick_state_edit(run_dict: dict, db_dict: dict, key: str, payload: dict | None = None, clear_mode: str = "none") -> None:
    """Apply structured QuickStateDialog edits or clears to run_dict in place."""
    p = payload if isinstance(payload, dict) else {}
    rs = run_dict.setdefault("run_state", {})
    if clear_mode == "note":
        rs[key] = ""
        return
    if clear_mode == "all":
        rs[key] = ""
        if key == "leader_skills":
            run_dict["captain"] = ""
            run_dict["run_protocols"] = []
        elif key == "roster_talent":
            run_dict["members"] = []
        elif key == "core_gap":
            run_dict["core_box_name"] = ""
            run_dict.pop("unlocked_budget_k", None)
        elif key == "intel_note":
            ei = run_dict.get("enemy_intel")
            if isinstance(ei, dict):
                ei.pop("enemy_first_strategy", None)
            run_dict.pop("record_score", None)
            run_dict.pop("challenge_level", None)
        return

    rem = str(p.get("note") or "").strip()
    sel = str(p.get("selected") or "").strip()
    if key == "leader_skills":
        ps = db_dict.get("protocols") or {}
        if "captain" in p:
            run_dict["captain"] = str(p.get("captain") or "").strip()
        elif sel and sel not in ps:
            run_dict["captain"] = sel
        if "run_protocols" in p and isinstance(p.get("run_protocols"), list):
            seen: list[str] = []
            for item in p["run_protocols"]:
                nm = str(item or "").strip()
                if nm and nm not in seen:
                    seen.append(nm)
            run_dict["run_protocols"] = seen
        elif sel in ps:
            rps = list(run_dict.get("run_protocols") or [])
            if sel not in rps:
                run_dict["run_protocols"] = rps + [sel]
        rs[key] = rem
    elif key == "roster_talent":
        if "members" in p and isinstance(p.get("members"), list):
            seen_m: list[str] = []
            for item in p["members"]:
                nm = str(item or "").strip()
                if nm and nm not in seen_m and len(seen_m) < _MAX_MEMBERS:
                    seen_m.append(nm)
            run_dict["members"] = seen_m
        elif sel:
            ms = list(run_dict.get("members") or [])
            if sel not in ms and len(ms) < _MAX_MEMBERS:
                run_dict["members"] = ms + [sel]
        rs[key] = rem
    elif key == "core_gap":
        if "core_box_name" in p:
            run_dict["core_box_name"] = str(p.get("core_box_name") or "").strip()
        elif sel:
            run_dict["core_box_name"] = sel
        if "unlocked_budget_k" in p:
            uk = p.get("unlocked_budget_k")
            if isinstance(uk, int) and uk >= 0:
                run_dict["unlocked_budget_k"] = uk
        rs[key] = rem
    elif key == "intel_note":
        strat = str(p.get("enemy_first_strategy") or "").strip()
        strat_label = _format_enemy_strategy_label(strat or sel)
        strat_tok = _extract_strategy_token(strat or sel)
        if strat_tok:
            run_dict.setdefault("enemy_intel", {})["enemy_first_strategy"] = strat_tok
        elif "enemy_first_strategy" in p and not strat:
            ei = run_dict.get("enemy_intel")
            if isinstance(ei, dict):
                ei.pop("enemy_first_strategy", None)
        if "record_score" in p:
            sc = p.get("record_score")
            if isinstance(sc, int) and sc > 0:
                run_dict["record_score"] = sc
        if "challenge_level" in p:
            lv = p.get("challenge_level")
            if isinstance(lv, int) and lv > 0:
                run_dict["challenge_level"] = lv
        rs[key] = rem if rem else strat_label


def _normalize_tutorial_html(body: str) -> str:
    txt = str(body or "")
    txt = txt.replace("➔", "→")
    if "↺" in txt and "新开一局" not in txt:
        txt = txt.replace("↺", "↺（新开一局）")
    txt = txt.replace("↺", '<span style="font-family:\'Segoe UI Symbol\',sans-serif;">↺</span>')
    txt = txt.replace("▸", '<span style="font-family:\'Segoe UI Symbol\',sans-serif;">▸</span>')
    wrap_css = (
        f"background:#0B101D;color:#E2E8F0;font-family:{_UI_FONT_STACK};"
        "font-size:12px;line-height:150%;"
    )
    return f'<div style="{wrap_css}">{txt}</div>'


class QuickStateDialog(_ChamferDialog):
    def __init__(self, key: str, title: str, run_s: dict, db_s: dict) -> None:
        super().__init__(392)
        self._key = key
        self._run_s = run_s if isinstance(run_s, dict) else {}
        self._db_s = db_s if isinstance(db_s, dict) else {}
        self._list_widget: QListWidget | None = None
        self._add_combo: QComboBox | None = None
        self._cap_combo: QComboBox | None = None
        self._box_combo: QComboBox | None = None
        self._uk_spin: QSpinBox | None = None
        self._score_spin: QSpinBox | None = None
        self._lv_spin: QSpinBox | None = None
        self._max_items = 0

        note_val = str((self._run_s.get("run_state") or {}).get(key, "") or "")
        self.combo = QComboBox()
        self.edit = QLineEdit(note_val)
        hdr = _lbl(f'<span style="color:#00F0FF;">◈</span> VCS // {html.escape(title)}', f"color:#E2E8F0;font:bold 12px {_UI_FONT_STACK};")
        items: list = [hdr]
        sub_css = f"color:#94A3B8;font:11px {_UI_FONT_STACK};"

        if key == "leader_skills":
            chars = list(dict.fromkeys(str(x).strip() for x in (self._db_s.get("characters") or {}) if str(x).strip()))
            protos = list(dict.fromkeys(str(x).strip() for x in (self._db_s.get("protocols") or {}) if str(x).strip()))
            self._cap_combo = self.combo
            self._cap_combo.addItem("（未选择队长）", "")
            for nm in chars:
                self._cap_combo.addItem(nm, nm)
            cur_cap = str(self._run_s.get("captain") or "").strip()
            if cur_cap and (idx := self._cap_combo.findData(cur_cap)) >= 0:
                self._cap_combo.setCurrentIndex(idx)
            items.append(_lbl("队长（覆盖当前队长）：", sub_css))
            items.append(self._cap_combo)
            items.append(_lbl("本局协议（可增删）：", sub_css))
            self._add_combo = QComboBox()
            self._add_combo.addItem("（选择要添加的协议）", "")
            for pn in protos:
                self._add_combo.addItem(pn, pn)
            self._list_widget = QListWidget()
            self._list_widget.setMaximumHeight(96)
            for pn in (self._run_s.get("run_protocols") or []):
                self._append_unique_item(str(pn).strip())
            add_btn = _btn("添加", lambda: self._add_selected_to_list(), _CY_DLG, tip="添加选中协议")
            add_btn.setFixedWidth(68)
            rem_btn = _btn("删除", lambda: self._remove_selected_item(), _GR_DLG, tip="删除列表中选中项")
            rem_btn.setFixedWidth(68)
            self._add_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            items.append(_lay(QHBoxLayout, sp=6, items=(self._add_combo, add_btn)))
            items.append(self._list_widget)
            items.append(_lay(QHBoxLayout, sp=6, items=("S", rem_btn)))
            self.edit.setPlaceholderText("可选备注（不影响上面的队长/协议列表）")

        elif key == "roster_talent":
            chars = list(dict.fromkeys(str(x).strip() for x in (self._db_s.get("characters") or {}) if str(x).strip()))
            self._max_items = _MAX_MEMBERS
            self._add_combo = self.combo
            self._add_combo.addItem("（选择要添加的队员）", "")
            for nm in chars:
                self._add_combo.addItem(nm, nm)
            self._list_widget = QListWidget()
            self._list_widget.setMaximumHeight(110)
            for nm in (self._run_s.get("members") or [])[:_MAX_MEMBERS]:
                self._append_unique_item(str(nm).strip())
            add_btn = _btn("添加", lambda: self._add_selected_to_list(), _CY_DLG, tip=f"最多{_MAX_MEMBERS}人")
            add_btn.setFixedWidth(68)
            rem_btn = _btn("删除", lambda: self._remove_selected_item(), _GR_DLG, tip="移除选中队员")
            rem_btn.setFixedWidth(68)
            self._add_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            items.append(_lbl(f"参赛队伍（最多 {_MAX_MEMBERS} 人，可增删）：", sub_css))
            items.append(_lay(QHBoxLayout, sp=6, items=(self._add_combo, add_btn)))
            items.append(self._list_widget)
            items.append(_lay(QHBoxLayout, sp=6, items=("S", rem_btn)))
            self.edit.setPlaceholderText("可选备注（如缺勋章/才艺补充）")

        elif key == "core_gap":
            boxes = list(dict.fromkeys(str(x).strip() for x in (self._db_s.get("core_boxes") or {}) if str(x).strip()))
            self._box_combo = self.combo
            self._box_combo.addItem("（未选择芯盒）", "")
            for bn in boxes:
                self._box_combo.addItem(bn, bn)
            cur_box = str(self._run_s.get("core_box_name") or "").strip()
            if cur_box and (idx := self._box_combo.findData(cur_box)) >= 0:
                self._box_combo.setCurrentIndex(idx)
            self._uk_spin = QSpinBox()
            self._uk_spin.setRange(0, 36)
            self._uk_spin.setSpecialValueText("未填")
            cur_uk = self._run_s.get("unlocked_budget_k")
            if isinstance(cur_uk, int) and cur_uk >= 0:
                self._uk_spin.setValue(min(36, cur_uk))
            items.append(_lbl("当前芯盒：", sub_css))
            items.append(self._box_combo)
            items.append(_lay(QHBoxLayout, sp=8, items=(_lbl("可开格数：", sub_css), self._uk_spin, "S")))
            self.edit.setPlaceholderText("可选备注（如目标星数/缺卡提示）")

        else:
            self.combo.addItem("（快速选择敌方策略）", "")
            for st in ("破招", "格挡", "会心", "闪避"):
                self.combo.addItem(f"敌1回合:{st}", f"敌1回合:{st}")
            cur_strat = str((self._run_s.get("enemy_intel") or {}).get("enemy_first_strategy") or "").strip()
            if cur_strat and (idx := self.combo.findData(_format_enemy_strategy_label(cur_strat))) >= 0:
                self.combo.setCurrentIndex(idx)
            elif (tok := _extract_strategy_token(note_val)) and (idx := self.combo.findData(f"敌1回合:{tok}")) >= 0:
                self.combo.setCurrentIndex(idx)
            self._score_spin = QSpinBox()
            self._score_spin.setRange(0, 9999999)
            self._score_spin.setSpecialValueText("未填")
            cur_sc = self._run_s.get("record_score")
            if isinstance(cur_sc, int) and cur_sc > 0:
                self._score_spin.setValue(min(9999999, cur_sc))
            self._lv_spin = QSpinBox()
            self._lv_spin.setRange(0, 99)
            self._lv_spin.setSpecialValueText("未填")
            cur_lv = self._run_s.get("challenge_level")
            if isinstance(cur_lv, int) and cur_lv > 0:
                self._lv_spin.setValue(min(99, cur_lv))
            items.append(_lbl("敌方首发策略：", sub_css))
            items.append(self.combo)
            items.append(_lay(QHBoxLayout, sp=8, items=(
                _lbl("参赛评分：", sub_css), self._score_spin,
                _lbl("挑战等级：", sub_css), self._lv_spin,
            )))
            self.edit.setPlaceholderText("自由备注（留空则直接保存上面选中的敌方策略）")

        items.append(self.edit)
        self.edit.returnPressed.connect(self.accept)
        cancel_btn = _btn("取消", self.reject, _GR_DLG)
        save_btn = _btn("保存", self.accept, _CY_DLG, df=True)
        row = _lay(QHBoxLayout, sp=8, items=("S", cancel_btn, save_btn))
        items.append(row)
        _lay(QVBoxLayout, self, (16, 14, 16, 14), 8, items)
        self._center()
        self.edit.setFocus()

    def _append_unique_item(self, name: str) -> None:
        if not name or self._list_widget is None:
            return
        existing = [self._list_widget.item(i).text() for i in range(self._list_widget.count())]
        if name in existing:
            return
        if self._max_items > 0 and len(existing) >= self._max_items:
            return
        self._list_widget.addItem(QListWidgetItem(name))

    def _add_selected_to_list(self) -> None:
        if self._add_combo is None:
            return
        nm = str(self._add_combo.currentData() or "").strip()
        if nm:
            self._append_unique_item(nm)
            self._add_combo.setCurrentIndex(0)

    def _remove_selected_item(self) -> None:
        if self._list_widget is None:
            return
        row = self._list_widget.currentRow()
        if row >= 0:
            self._list_widget.takeItem(row)

    def get_value(self) -> tuple[str, str]:
        return str(self.combo.currentData() or ""), self.edit.text().strip()

    def get_payload(self) -> dict:
        sel, rem = self.get_value()
        out: dict = {"selected": sel, "note": rem}
        if self._key == "leader_skills":
            out["captain"] = str(self._cap_combo.currentData() or "") if self._cap_combo else ""
            out["run_protocols"] = (
                [self._list_widget.item(i).text() for i in range(self._list_widget.count())]
                if self._list_widget is not None else []
            )
        elif self._key == "roster_talent":
            out["members"] = (
                [self._list_widget.item(i).text() for i in range(self._list_widget.count())]
                if self._list_widget is not None else []
            )
        elif self._key == "core_gap":
            out["core_box_name"] = str(self._box_combo.currentData() or "") if self._box_combo else ""
            if self._uk_spin is not None and self._uk_spin.value() > 0:
                out["unlocked_budget_k"] = int(self._uk_spin.value())
        elif self._key == "intel_note":
            out["enemy_first_strategy"] = _extract_strategy_token(sel)
            if self._score_spin is not None and self._score_spin.value() > 0:
                out["record_score"] = int(self._score_spin.value())
            if self._lv_spin is not None and self._lv_spin.value() > 0:
                out["challenge_level"] = int(self._lv_spin.value())
        return out


class TutorialDialog(_ChamferDialog):
    def __init__(self, html_body: str = "") -> None:
        super().__init__(480, 12.0, (11, 16, 29, 248))
        hdr = _lbl(f'<span style="color:#00F0FF;">◈</span> VCS // 傻瓜版使用教程（人话版）', f"color:#E2E8F0;font:bold 13px {_UI_FONT_STACK};")
        hr = _lay(QHBoxLayout, items=(hdr, "S", _btn("×", self.accept, _RD, (22, 22))))
        sc = _cfg(QScrollArea(), setWidgetResizable=True, setFrameShape=QFrame.Shape.NoFrame, setMinimumHeight=400, setMaximumHeight=500)
        raw_body = html_body or (gamedata.get("ui_config") or {}).get("tutorial_html") or "<p>F8 自动 · F9 快照 · F10 隐身 · F11 折叠 · Ctrl+F12 退出</p>"
        lbl = _lbl(_normalize_tutorial_html(raw_body), f"background:#0B101D;color:#E2E8F0;font-family:{_UI_FONT_STACK};", True, False, 12)
        sc.setWidget(lbl)
        _lay(QVBoxLayout, self, (16, 12, 16, 14), 8, (hr, sc, _btn("看懂了，开始使用", self.accept, _CY_DLG)))
        self._center()


class _StatePill(QFrame):
    def __init__(self, key: str, title: str, oe, oc) -> None:
        super().__init__()
        self._k, self._t, self._oe, self._oc = key, title, oe, oc
        _cfg(self, setFixedWidth=(CW - 6) // 2, setFocusPolicy=Qt.FocusPolicy.NoFocus, setCursor=Qt.CursorShape.PointingHandCursor,
             setToolTip="左键编辑 | 右键清空（可区分清备注/清全部）",
             setStyleSheet="QFrame{background:rgba(30,41,59,155);border:1px solid rgba(100,116,139,75);border-radius:4px;}")
        self._l = _lbl("", f"background:transparent;border:none;font:11px {_UI_FONT_STACK};", True)
        _lay(QVBoxLayout, self, (6, 4, 6, 4), items=(self._l,))
        self.set_value("")
    def set_value(self, v: str) -> None:
        b = f'<span style="color:#38BDF8;font-weight:bold;">{html.escape(s)}</span>' if (s := (v or "").strip()) else '<span style="color:#94A3B8;">待扫</span>'
        self._l.setText(f'<span style="color:#CBD5E1;">{self._t}：</span>{b}')
        self._l.adjustSize()
        self.adjustSize()
    def mousePressEvent(self, e):
        if e.button() == MB.LeftButton:
            self._oe(self._k)
        elif e.button() == MB.RightButton:
            self._show_clear_menu(e.globalPosition().toPoint())
    def _show_clear_menu(self, gpos: QPoint) -> None:
        menu = QMenu(self)
        act_note = menu.addAction("仅清空备注")
        act_all = menu.addAction("清空该项全部字段")
        menu.addSeparator()
        menu.addAction("取消")
        chosen = menu.exec(gpos)
        if chosen is act_note:
            self._oc(self._k, "note")
        elif chosen is act_all:
            self._oc(self._k, "all")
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
            rst = " · 建议重置" if d.get("suggest_reset") else ""
            _dtxt(p, QRectF(8, 3, w - 178, 16), f"❖ 《{d.get('box_name') or '芯盒'}》 ★{int(d.get('pred_stars') or 0)}{rst}", "#00F0FF", 8, al=AL.AlignVCenter)
            _dtxt(p, QRectF(w - 176, 3, 168, 16), "左上(1,1)·2×2标左上·◆特", "#94A3B8", 7, b=False, al=AL.AlignVCenter | AL.AlignRight)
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
                    is_sp = bool(cp.get("special")) or s
                    _drect(p, rc, QColor(bgc), "#FACC15" if is_sp and not a else ("#00F0FF" if a else bdc), 1.8 if a else 1.2)
                    pad_l = 9.5 if is_sp else 0.0
                    _dtxt(p, QRectF(rc.x() + pad_l, rc.y() + 2, cw - pad_l - (1.0 if is_sp else 0.0), ch * 0.52), str(cp.get("name") or "")[:5], "#FFF", 7)
                    _dtxt(p, QRectF(rc.x(), rc.y() + ch * 0.5, cw, ch * 0.45), f"★{int(cp.get('stars') or 0)}{at[:1]}", "#FDE047", 7, "Consolas")
                    if is_sp:
                        dm = QPainterPath()
                        dx, dy, dr = rc.x() + 5.0, rc.y() + 5.5, 3.0
                        dm.moveTo(dx, dy - dr)
                        dm.lineTo(dx + dr, dy)
                        dm.lineTo(dx, dy + dr)
                        dm.lineTo(dx - dr, dy)
                        dm.closeSubpath()
                        p.save()
                        p.setPen(QPen(QColor("#422006"), 0.8))
                        p.setBrush(QColor("#FACC15"))
                        p.drawPath(dm)
                        p.restore()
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
                _dtxt(p, QRectF(rc.x() + 4, rc.y() + 8, rc.width() - 22, rc.height() * 0.36), f"0{int(fp['slot'])}", "#86EFAC", 9, "Consolas")
                nm = _short_char_name(str(fp.get("name") or ""), gamedata)[:4]
                _dtxt(p, QRectF(rc.x(), rc.y() + rc.height() * 0.42, rc.width(), rc.height() * 0.42), nm, "#FFF", 10)
                st_attr = str(fp.get("style_attr") or "").strip()
                if st_attr:
                    s_bg, s_bd = _AC.get(st_attr, ("#1E293B", "#38BDF8"))
                    badge_rc = QRectF(rc.right() - 21, rc.y() + 4, 17, 15)
                    _drect(p, badge_rc, QColor(s_bg), s_bd, 1.0)
                    _dtxt(p, badge_rc, _STYLE_CHAR.get(st_attr, st_attr[:1]), "#FFF", 8)
def _format_profile_summary_lines(prof: dict, db: dict) -> list[str]:
    eq = list((prof or {}).get("equipped_protocols") or ())
    pm = (prof or {}).get("protocols") or {}
    used = int((prof or {}).get("used_protocol_cap") or 0)
    mx = int((prof or {}).get("max_protocol_cap") or 0)
    cap_s = f"{used}/{mx}P" if mx > 0 else (f"{used}P" if used > 0 else "容量待扫")
    if eq:
        parts = []
        for pn in eq[:4]:
            pd = pm.get(pn) or {}
            lv = int(pd.get("level") or 0)
            st = int(pd.get("stars") or 1)
            parts.append(f"{pn} " + (f"LV.{lv}" if lv > 0 else "待扫") + f"·★{st}")
        l1 = f"▸ 默认协议 ({cap_s})：" + " + ".join(parts)
    else:
        l1 = f"▸ 默认协议 ({cap_s})：暂未录入"
    ch = (prof or {}).get("characters") or {}
    if ch:
        cparts = []
        for cn, cv in list(ch.items())[:4]:
            st = int((cv or {}).get("stars") or 0)
            af = (cv or {}).get("affection")
            tag = f"{_short_char_name(cn, db)}" + (f"{st}★" if st > 0 else "") + (f"·好感{af}" if af is not None else "")
            cparts.append(tag)
        more = f" 等{len(ch)}人" if len(ch) > 4 else ""
        l2 = f"▸ 已录选手 ({len(ch)}人)：{' / '.join(cparts)}{more}"
    else:
        l2 = "▸ 已录选手：暂未录入（选人页/团队看板自动同步）"
    return [l1, l2, "▸ 刚打完关卡协议升级/换装，或角色升星/升好感了吗？"]


class Overlay(_DragMixin, QWidget):
    def __init__(self, on_close, on_reset, on_edit, on_clear, on_auto, on_tut, on_update=None, on_prefs_change=None) -> None:
        super().__init__()
        self._drag, self.mode, self.dock_side, self._ph = None, "auto", "left", 0.0
        self._on_prefs_change = on_prefs_change
        self.is_loading = self.collapsed = self.pills_expanded = self._auto_collapsed = False
        self.has_update = False
        self.update_info: dict = {}
        _cfg(self, setWindowFlags=WF.FramelessWindowHint | WF.WindowStaysOnTopHint | WF.Tool | WF.WindowDoesNotAcceptFocus)
        for attr in (WA.WA_TranslucentBackground, WA.WA_ShowWithoutActivating): self.setAttribute(attr, True)
        self.header, self.body, self.drawer = QWidget(), QWidget(), QWidget()
        self.status_dot, self.title_lbl = _StatusDot(self.header), _lbl("", "color:#E2E8F0;font:bold 11px Consolas;")
        hr_it = [self.status_dot, self.title_lbl, "S"]
        self.update_btn = _btn("⬆更新", on_update or (lambda: None), _UP, (42, 18), "发现新版本，点击一键自动更新")
        self.update_btn.setVisible(False)
        hr_it.append(self.update_btn)
        for at, tx, w, tp, cb, q in (("tutorial_btn", "教程", 34, "傻瓜版教程", on_tut, _PU), ("auto_btn", "AUTO:ON", 54, "自动识别(F8)", on_auto, _CY),
                                     ("pills_btn", "底牌", 32, "展开/收起底牌", self.toggle_pills, _GR), ("dock_btn", "⇄", 20, "贴左/贴右", self.toggle_dock, _GR),
                                     ("reset_btn", "↺", 18, "新开一局", on_reset, _GR), ("collapse_btn", "收起", 36, "折叠(F11)", self.toggle_collapse, _CY),
                                     ("close_btn", "×", 18, "退出(Ctrl+F12)", on_close, _RD)):
            setattr(self, at, _btn(tx, cb, q, (w, 18), tp))
            hr_it.append(getattr(self, at))
        self.reset_btn.setStyleSheet(_BQ.replace("'Microsoft YaHei UI'", "'Segoe UI Symbol','Microsoft YaHei UI'") % ("rgba(100,116,139,32)", "#CBD5E1", "rgba(100,116,139,95)") + _HV)
        _lay(QHBoxLayout, self.header, sp=3, items=hr_it)
        dg = _cfg(_lay(QGridLayout, self.drawer), setHorizontalSpacing=6, setVerticalSpacing=4)
        self.pills = {k: _StatePill(k, t, on_edit, on_clear) for k, t in RUN_STATE_META}
        for i, (k, _) in enumerate(RUN_STATE_META): dg.addWidget(self.pills[k], i // 2, i % 2)
        self.drawer.setVisible(False)
        self.board_widget = CoreBoxBoardWidget(self.body)
        self.label = _cfg(_lbl("", f"color:#F1F5F9;font:12px {_UI_FONT_STACK};", True), setFixedWidth=CW - 8,
                          setSizePolicy=(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum))
        self.scroll_area = QScrollArea(self.body)
        self.scroll_area.setObjectName("hud_scroll")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll_area.setFixedWidth(CW)
        self.scroll_area.viewport().setAutoFillBackground(False)
        self.scroll_area.setWidget(self.label)
        self.prompt_bar = QWidget(self.body)
        self.prompt_cb_primary = None
        self.prompt_cb_secondary = None
        self.prompt_primary_btn = _btn("", lambda: self.prompt_cb_primary() if callable(self.prompt_cb_primary) else None, _CY, (182, 24))
        self.prompt_secondary_btn = _btn("", lambda: self.prompt_cb_secondary() if callable(self.prompt_cb_secondary) else None, _GR, (124, 24))
        for _pb in (self.prompt_primary_btn, self.prompt_secondary_btn):
            _pb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            _pb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        _lay(QHBoxLayout, self.prompt_bar, (0, 2, 0, 2), 6, (self.prompt_primary_btn, self.prompt_secondary_btn))
        self.prompt_bar.setVisible(False)
        self.footer = _lbl('<span style="color:#94A3B8;font:10px Consolas;">[F8]自动 [F9]快照 [F10]隐身 [F11]折叠</span>',
                             "border-top:1px solid rgba(100,116,139,65);padding-top:4px;")
        _lay(QVBoxLayout, self.body, (0, 4, 0, 0), 5, (self.drawer, self.board_widget, self.scroll_area, self.prompt_bar, self.footer))
        _lay(QVBoxLayout, self, (12, 7, 10, 8), 3, (self.header, self.body))
        self._tm = QTimer(self)
        self._tm.timeout.connect(self._tick)
        self._apply()
        g = _av()
        self.move(*_clamp(g.left() + LEFT_X, g.top() + TOP_Y, HUD_W, 112, g))
        self.set_banner(*_banner("startup_banner"))
    def _on_drag_finished(self) -> None:
        if callable(self._on_prefs_change):
            self._on_prefs_change(self.x(), self.y(), self.dock_side)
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
        av = _screen_geom_for(self.x(), self.y(), self.width(), self.height())
        lx, rx, ty = self.x(), self.x() + self.width(), self.y()
        for w in (self.body, self.tutorial_btn, self.auto_btn, self.dock_btn, self.reset_btn, self.pills_btn): w.setVisible(not self.collapsed)
        self.update_btn.setVisible((not self.collapsed) and self.has_update)
        self._title()
        if self.collapsed:
            self.header.layout().activate()
            mini_w = max(MINI_W, self.header.sizeHint().width() + 24)
            w, h, m, txt = mini_w, MINI_H, (10, 0, 8, 0), "展开"
        else:
            self.drawer.setVisible(self.pills_expanded)
            self.pills_btn.setStyleSheet(_CY if self.pills_expanded else _GR)
            _cfg(self.label, setMinimumHeight=0)
            self.label.adjustSize()
            lbl_w = max(200, CW - 8)
            hl = self.label.heightForWidth(lbl_w)
            content_h = max(28, (hl if hl >= 0 else self.label.sizeHint().height()) + 4)
            self.label.setMinimumHeight(content_h)
            # Measure real overhead so scroll_area never overlaps the footer.
            self.header.layout().activate()
            if self.pills_expanded:
                self.drawer.layout().activate()
                self.drawer.adjustSize()
            outer_m = (12, 7, 10, 8)
            outer_sp = 3
            body_sp = 5
            hdr_h = max(self.header.sizeHint().height(), self.header.minimumSizeHint().height(), 20)
            ftr_h = max(self.footer.sizeHint().height(), self.footer.minimumSizeHint().height(), 18)
            vis_body_items = 2  # scroll_area + footer
            extra_h = 0
            if self.pills_expanded:
                vis_body_items += 1
                extra_h += max(self.drawer.sizeHint().height(), self.drawer.height(), 56)
            if self.board_widget.isVisible():
                vis_body_items += 1
                extra_h += self.board_widget.height()
            if self.prompt_bar.isVisible():
                vis_body_items += 1
                self.prompt_bar.layout().activate()
                extra_h += max(self.prompt_bar.sizeHint().height(), 28)
            body_margins_v = 4
            overhead_h = (
                outer_m[1] + outer_m[3] + outer_sp
                + hdr_h + ftr_h + body_margins_v
                + body_sp * (vis_body_items - 1)
                + extra_h + 6
            )
            max_win_h = max(240, av.height() - 40)
            max_scroll_h = max(48, max_win_h - overhead_h)
            scroll_h = min(content_h, max_scroll_h)
            self.scroll_area.setFixedHeight(scroll_h)
            need_sb = content_h > scroll_h
            self.scroll_area.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOn if need_sb else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self.body.layout().activate()
            self.layout().activate()
            total_hint_h = self.layout().sizeHint().height() + 4
            if total_hint_h > max_win_h and scroll_h > 48:
                shrink = total_hint_h - max_win_h
                scroll_h = max(48, scroll_h - shrink)
                self.scroll_area.setFixedHeight(scroll_h)
                need_sb = content_h > scroll_h
                self.scroll_area.setVerticalScrollBarPolicy(
                    Qt.ScrollBarPolicy.ScrollBarAlwaysOn if need_sb else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                )
                self.body.layout().activate()
                self.layout().activate()
                total_hint_h = self.layout().sizeHint().height() + 4
            w, m, txt = HUD_W, outer_m, "收起"
            h = max(150 if self.pills_expanded else 92, min(total_hint_h, max_win_h))
        _cfg(self.collapse_btn, setText=txt)
        _cfg(self.layout(), setContentsMargins=m)
        _cfg(self, setFixedSize=(w, h), move=_clamp(lx if self.dock_side == "left" else rx - w, ty, w, h, av))
        self.update()
    def toggle_pills(self) -> None:
        self.collapsed, self.pills_expanded = False, not self.pills_expanded
        self.drawer.setVisible(self.pills_expanded)
        self._sync()
    def toggle_dock(self) -> None:
        av = _screen_geom_for(self.x(), self.y(), self.width(), self.height())
        self.dock_side = "right" if self.dock_side == "left" else "left"
        nx = av.right() - self.width() - RIGHT_M if self.dock_side == "right" else av.left() + LEFT_X
        self.move(*_clamp(nx, self.y(), self.width(), self.height(), av))
        self._on_drag_finished()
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
    def set_prompt_bar(self, visible: bool, primary_text: str = "", secondary_text: str = "", on_primary=None, on_secondary=None) -> None:
        if not visible:
            self.prompt_cb_primary = None
            self.prompt_cb_secondary = None
            self.prompt_bar.setVisible(False)
            self._sync()
            return
        self.prompt_cb_primary = on_primary
        self.prompt_cb_secondary = on_secondary
        self.prompt_primary_btn.setText(primary_text)
        self.prompt_primary_btn.setVisible(bool(primary_text))
        self.prompt_secondary_btn.setText(secondary_text)
        self.prompt_secondary_btn.setVisible(bool(secondary_text))
        self.prompt_bar.setVisible(True)
        self._sync()
    def set_result(self, res: dict) -> None:
        global _auto_collapsed_active
        if res.get("auto_collapse"): return self.set_auto_collapsed(True)
        if self._auto_collapsed: self._auto_collapsed = _auto_collapsed_active = self.collapsed = False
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
        self.update_btn.setText("⬆更新" if is_hot else "⬆新版")
        self.update_btn.setStyleSheet(_UP if is_hot else _UPA)
        kind_txt = "点击一键自动更新并重启（保留本地协议进度）" if is_hot else "需下载新安装包，点击自动更新或打开发布页"
        self.update_btn.setToolTip(f"发现新版本 v{ver}：{notes}\n{kind_txt}")
        self._sync()
    def stop_timers(self) -> None: self._tm.stop()
    def _tick(self) -> None:
        self._ph += 0.18 if self.is_loading else 0.10
        self.status_dot.set_state(THEME[self.mode][0], 0.5 * (1 + math.sin(self._ph)))
        if self.is_loading: self.update()
    def _sync_rect(self) -> None:
        global _overlay_screen_rect
        try:
            rc = W.RECT()
            ok = self.isVisible() and bool(_u32().GetWindowRect(W.HWND(int(self.winId())), ctypes.byref(rc)))
            _overlay_screen_rect = (rc.left, rc.top, rc.right, rc.bottom) if ok and rc.right > rc.left and rc.bottom > rc.top else None
        except (OSError, AttributeError, ValueError):
            _overlay_screen_rect = None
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
def _overlay_norm_hud_rects(vp: dict) -> list[tuple[float, float, float, float]]:
    if not obs_capture_mode or not vp or not (ov := _overlay_screen_rect):
        return []
    cs = vp.get("cropped_size") or [vp.get("width") or 0, vp.get("height") or 0]
    cb = vp.get("crop_box") or [0, 0, 0, 0]
    if cs[0] <= 0 or cs[1] <= 0:
        return []
    vl, vt = (vp.get("left") or 0) + cb[0], (vp.get("top") or 0) + cb[1]
    x0 = max(0.0, min(1.0, (ov[0] - vl) / cs[0]))
    y0 = max(0.0, min(1.0, (ov[1] - vt) / cs[1]))
    x1 = max(0.0, min(1.0, (ov[2] - vl) / cs[0]))
    y1 = max(0.0, min(1.0, (ov[3] - vt) / cs[1]))
    if x1 > x0 and y1 > y0:
        return [(x0, y0, x1, y1)]
    return []


def compute_frame_diff(a: np.ndarray, b: np.ndarray) -> tuple[float, int, float]:
    """Return (trimmed_mean, changed_tile_count, max_tile_diff) on a 32x18 grid."""
    d = np.abs(a - b)
    flat = np.sort(d.ravel())
    keep = max(1, int(flat.size * 0.85))
    return float(flat[:keep].mean()), int((d > 6.5).sum()), float(d.max()) if flat.size else 0.0


def _mask_tiles(grid: np.ndarray) -> np.ndarray:
    if not obs_capture_mode or not (vp := _last_capture_viewport) or not (ov := _overlay_screen_rect):
        return grid
    cs = vp.get("cropped_size") or [vp.get("width") or 0, vp.get("height") or 0]
    cb = vp.get("crop_box") or [0, 0, 0, 0]
    if cs[0] <= 0 or cs[1] <= 0:
        return grid
    gh, gw = grid.shape[:2]
    vl, vt = (vp.get("left") or 0) + cb[0], (vp.get("top") or 0) + cb[1]
    x0 = max(0, int((ov[0] - vl) / cs[0] * gw))
    y0 = max(0, int((ov[1] - vt) / cs[1] * gh))
    x1 = min(gw, math.ceil((ov[2] - vl) / cs[0] * gw))
    y1 = min(gh, math.ceil((ov[3] - vt) / cs[1] * gh))
    if x1 > x0 and y1 > y0:
        out = grid.copy()
        out[y0:y1, x0:x1] = 0.0
        return out
    return grid


def should_write_scan_debug(is_auto: bool) -> bool:
    return (not is_auto) or (os.environ.get("VCS_DEBUG", "").strip() == "1")


def solve_local(mode: str, bridge: Bridge, is_auto: bool = False) -> None:
    global busy, _last_render_sig, _story_manual_override, _sparse_story_streak
    try:
        if not is_ocr_ready(): return None if is_auto else bridge.banner_sig.emit("本地OCR未就绪", ["请检查 models/ 下 PP-OCRv5 ONNX 模型。"])
        t0, img, vp = time.perf_counter(), grab_game_image(), dict(_last_capture_viewport)
        with state_lock:
            ep, rs, ds, ps_snap = state_epoch, copy.deepcopy(current_run), copy.deepcopy(gamedata), copy.deepcopy(account_profile)
            gmode = _profile_gate["mode"]
        ent = dict(ds, skip_avatar_talents=len(rs.get("member_talents") or {}) >= 4)
        hud_rects = _overlay_norm_hud_rects(vp)
        try:
            st = extract_screen_state(img, ent, hud_rects=hud_rects)
        except TypeError:
            st = extract_screen_state(img, ent)
        hv: list[str] = []
        try:
            if isinstance(pt := auto_harvest_gamedata(st, ds), dict) and pt and (ad := upsert_gamedata(pt)):
                hv = list(ad)
                with state_lock:
                    gamedata.clear()
                    gamedata.update(load_gamedata())
                    apply_profile_to_gamedata(gamedata, account_profile)
                    ds, pl = copy.deepcopy(gamedata), get_display_pills(current_run, gamedata)
                bridge.state_changed.emit(pl)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[harvest] ignored error: {exc}", file=sys.stderr)
        prof_auto_done = False
        try:
            is_cal = (gmode == "calibrate")
            pp = auto_harvest_profile(st, ds, ps_snap, calibration_mode=is_cal)
            if pp:
                new_prof, plabels = upsert_account_profile(pp, ds, calibration_reset_eq=is_cal)
                with state_lock:
                    account_profile.clear()
                    account_profile.update(new_prof)
                    apply_profile_to_gamedata(gamedata, account_profile)
                    ds, pl = copy.deepcopy(gamedata), get_display_pills(current_run, gamedata)
                    if gmode in ("wizard", "calibrate") and st.get("scene") == "PROTOCOL_EQUIP" and check_protocol_equip_sync(account_profile)["complete"]:
                        _profile_gate["mode"] = "normal"
                        prof_auto_done = True
                if plabels:
                    hv.extend(plabels)
                    bridge.state_changed.emit(pl)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[profile] ignored error: {exc}", file=sys.stderr)
        res, ms = solve_tactics(st, ds, rs, mode="auto"), (time.perf_counter() - t0) * 1000.0
        if not isinstance(res, dict): return
        sc, ti = str(res.get("scene") or "").strip(), str(res.get("title") or res.get("scene") or "战术建议").strip()
        lines = [str(x).strip() for x in (res.get("lines") or []) if str(x).strip()]
        gl = [str(x).rstrip("\r\n") for x in (res.get("grid_lines") or []) if str(x).strip()]
        if cs := [h.split(":", 1)[1] for h in hv if h.startswith("心得卡:")]: lines.append("【已记新卡】" + "、".join(cs))
        if prof_auto_done:
            bridge.profile_done_sig.emit()
        if should_write_scan_debug(is_auto):
            try:
                dbg = {"scene": sc, "viewport": vp, "elapsed_ms": round(ms, 1), "lines": lines, "grid_lines": gl, "top_bar": st.get("top_bar"), "harvested": hv}
                with open(os.path.join(app_dir(), "last_scan_debug.json"), "w", encoding="utf-8") as f:
                    json.dump(dbg, f, ensure_ascii=False, indent=2)
            except OSError:
                pass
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
        # V-14 hysteresis: while auto-collapsed, stay collapsed on UNKNOWN/empty non-tactical frames.
        if is_auto and _auto_collapsed_active and (sc == "UNKNOWN" or not sc):
            return
        _sparse_story_streak = 0
        if sc != "UNKNOWN": _story_manual_override = False
        if res.get("skip") or (not lines and not gl):
            if is_auto: return bridge.auto_collapse_sig.emit(False) if (_auto_collapsed_active and sc != "UNKNOWN") else None
            msg = lines or ["当前画面无策略操作点，切入【选人/中继/日程/商店/芯盒】自动显示建议。"]
            return bridge.result_sig.emit({"scene": sc, "title": ti, "grid_lines": [], "lines": msg, "elapsed_ms": ms})
        sig = (sc, ti, tuple(lines), tuple(gl), json.dumps(res.get("board_layout") or {}, sort_keys=True, ensure_ascii=False))
        if not (is_auto and sig == _last_render_sig):
            _last_render_sig = sig
            bridge.result_sig.emit({"scene": sc, "title": ti, "lines": lines, "grid_lines": gl, "board_layout": res.get("board_layout"), "elapsed_ms": ms})
    except Exception as exc:
        if not is_auto: bridge.banner_sig.emit("计算建议出错", [str(exc)])
    finally:
        busy = False
        bridge.done.emit()


def _is_frame_changed(sd: float, sc: int, max_d: float, after_click: bool = False) -> bool:
    if after_click and max_d > 12.0:
        return True
    return not (sd < 2.2 and sc <= 4 and max_d <= 18.0)


def auto_watch_loop(bridge: Bridge, ov) -> None:
    global _last_render_sig
    prev, last_ana, last_scan, last_clk, st_t, un_t, init = None, None, 0.0, 0.0, 0, 0, False
    while not _stop_event.is_set():
        time.sleep(0.15)
        if not auto_enabled or not ov.isVisible() or busy or modal_open or _profile_gate["mode"] == "ask" or not is_ocr_ready():
            st_t = 0
            continue
        gh = find_game_hwnd()
        if gh and not is_game_foreground(int(ov.winId()), cached_hwnd=gh):
            st_t = un_t = 0
            continue
        now = time.monotonic()
        try:
            if _u32().GetAsyncKeyState(0x01) & 0x8000:
                last_clk = now
        except (OSError, AttributeError):
            pass
        if _force_auto_rescan.is_set():
            _force_auto_rescan.clear()
            last_ana, init = None, False
        try:
            g = cv2.cvtColor(np.asarray(grab_game_image(cached_hwnd=gh)), cv2.COLOR_RGB2GRAY)
            cur = _mask_tiles(cv2.resize(g, (_FRAME_GRID_W, _FRAME_GRID_H), interpolation=cv2.INTER_AREA).astype(np.float32))
        except (OSError, ValueError, RuntimeError):
            continue
        if not init:
            init, prev, last_ana, last_scan, st_t, un_t = True, cur, cur, now, 0, 0
            bridge.trigger.emit("auto", True)
            continue
        if prev is None:
            prev, st_t = cur, 1
            continue
        sd, sc, max_d = compute_frame_diff(cur, prev)
        prev = cur
        after_click = (now - last_clk) <= 0.5
        if not _is_frame_changed(sd, sc, max_d, after_click=after_click):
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
            ad, ac, amax = compute_frame_diff(cur, last_ana)
            same = (ad < 2.8 and ac < 4 and amax <= 18.0) and not (after_click and amax > 12.0)
            cd = (0.80 if same else 0.30) if ov._auto_collapsed else (0.60 if _sparse_story_streak == 1 else 0.30)
            if now - last_scan < cd or (same and not ov._auto_collapsed and _sparse_story_streak != 1): continue
        elif now - last_scan < 0.30: continue
        last_ana, last_scan, st_t = cur, now, 0
        bridge.trigger.emit("auto", True)


def _try_wait_file_lock(timeout: float = 0.8) -> None:
    lock = getattr(_store, "FILE_LOCK", None) or getattr(_store, "_FILE_LOCK", None)
    if lock is None:
        return
    acq = False
    try:
        acq = bool(lock.acquire(timeout=timeout))
    except (TypeError, RuntimeError):
        return
    finally:
        if acq:
            try:
                lock.release()
            except RuntimeError:
                pass


def main() -> None:
    global busy, auto_enabled, modal_open, obs_capture_mode, _wda_warned, _hide_tip_shown
    sys.stdout = sys.stdout or open(os.devnull, "w", encoding="utf-8")
    sys.stderr = sys.stderr or open(os.devnull, "w", encoding="utf-8")
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("vring.vcs.advisor.118")
    except (OSError, AttributeError):
        pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(_APP_QSS)
    ip = resource_path("app.ico")
    ic = QIcon(ip) if os.path.exists(ip) else make_fallback_icon()
    ic = make_fallback_icon() if ic.isNull() else ic
    app.setWindowIcon(ic)
    prefs = load_ui_prefs()
    obs_capture_mode = bool(prefs.get("obs_capture_mode", False))
    with state_lock:
        gamedata.clear()
        gamedata.update(load_gamedata())
        account_profile.clear()
        account_profile.update(load_account_profile(gamedata))
        apply_profile_to_gamedata(gamedata, account_profile)
        current_run.clear()
        current_run.update(load_current_run())
        init_p = get_display_pills(current_run, gamedata)
    _boot_guard_state["start_ts"] = time.monotonic()

    def _warmup_with_guard() -> None:
        try:
            warmup_ocr_async()
        except Exception as exc:
            _boot_guard_state["ocr_err"] = True
            print(f"[boot_guard] ocr warmup failed: {exc}", file=sys.stderr)

    _warmup_with_guard()
    updating_flag = {"active": False, "quit_warn_ts": 0.0}

    def _persist_prefs(x: int | None = None, y: int | None = None, dock_side: str | None = None) -> None:
        if x is not None:
            prefs["x"] = int(x)
        if y is not None:
            prefs["y"] = int(y)
        if dock_side in ("left", "right"):
            prefs["dock_side"] = dock_side
        prefs["obs_capture_mode"] = bool(obs_capture_mode)
        save_ui_prefs(prefs)

    def _force_exit_fallback() -> None:
        time.sleep(2.0)
        os._exit(0)

    def quit_app() -> None:
        if updating_flag["active"]:
            now = time.monotonic()
            if now - updating_flag["quit_warn_ts"] > 4.0:
                updating_flag["quit_warn_ts"] = now
                ov.set_banner("正在应用更新", ["请稍候数秒待更新完成，再退出（避免更新中断）。"])
                return
        _persist_prefs(ov.x(), ov.y(), ov.dock_side)
        _stop_event.set()
        _try_wait_file_lock(0.8)
        for fn in (ov.stop_timers, ov.hide, tray.hide, keyboard.unhook_all):
            try:
                fn()
            except Exception as exc:
                print(f"[quit] cleanup warning: {exc}", file=sys.stderr)
        threading.Thread(target=_force_exit_fallback, daemon=True, name="vcs-exit-guard").start()
        app.quit()

    def _mut(k: str, clear_mode: str = "none") -> None:
        global state_epoch, modal_open
        if clear_mode is True:
            clear_mode = "all"
        elif clear_mode is False:
            clear_mode = "none"
        payload: dict = {}
        if clear_mode == "none":
            with state_lock:
                rs, ds = copy.deepcopy(current_run), copy.deepcopy(gamedata)
            ph = _safe_get_foreground()
            dlg = QuickStateDialog(k, dict(RUN_STATE_META).get(k, k), rs, ds)
            modal_open = True
            try:
                ok = dlg.exec() == QDialog.DialogCode.Accepted
            finally:
                modal_open = False
                if ph and ph not in (int(ov.winId()), int(dlg.winId())):
                    _safe_set_foreground(ph)
            if not ok:
                return
            payload = dlg.get_payload()
        with state_lock:
            state_epoch += 1
            apply_quick_state_edit(current_run, gamedata, k, payload, clear_mode=clear_mode)
            save_current_run(current_run)
            sn = get_display_pills(current_run, gamedata)
        ov.update_state_view(sn)

    def _finish_profile_gate(mark_wizard_done: bool = False) -> None:
        global _last_render_sig
        with state_lock:
            _profile_gate["mode"] = "normal"
            if mark_wizard_done and not account_profile.get("wizard_completed"):
                new_p, _ = upsert_account_profile({"wizard_completed": True}, gamedata)
                account_profile.clear()
                account_profile.update(new_p)
            _last_render_sig = None
        ov.set_prompt_bar(False)
        _force_auto_rescan.set()
        ov.set_banner(*_banner("startup_banner"))

    def _enter_profile_calibrate() -> None:
        with state_lock:
            _profile_gate["mode"] = "calibrate"
        ov.set_prompt_bar(
            True,
            "✓ 校准完成，开始开打",
            "暂跳过",
            lambda: _finish_profile_gate(mark_wizard_done=True),
            lambda: _finish_profile_gate(mark_wizard_done=False),
        )
        ov.set_banner(
            "账号档案校准 · 请打开协议装配页",
            [
                "▸ 第1步：打开游戏【成长之路 → 协议 → 可装备协议技能】，把已装备或升级过的协议点一下刷新等级与总容量",
                "▸ 第2步：角色升星/好感无需逐个去大厅翻，进【选人界面】或【团队看板】露面自动热更新！",
            ],
        )

    def _enter_profile_wizard() -> None:
        with state_lock:
            _profile_gate["mode"] = "wizard"
        ov.set_prompt_bar(
            True,
            "✓ 已扫完，进入自动领航",
            "暂跳过",
            lambda: _finish_profile_gate(mark_wizard_done=True),
            lambda: _finish_profile_gate(mark_wizard_done=False),
        )
        ov.set_banner(
            "首次使用 · 30秒建立专属账号档案",
            [
                "▸ 第1步：请打开游戏【协议技能装备详情 / 可装备协议技能】，点选左侧标「已装备」的协议同步等级与总容量",
                "▸ 第2步：开局在【选人界面】（或局内【团队看板】）露面即自动录入角色星级、好感与四维才艺",
            ],
        )

    def _enter_profile_ask() -> None:
        with state_lock:
            _profile_gate["mode"] = "ask"
            psnap = copy.deepcopy(account_profile)
            dsnap = copy.deepcopy(gamedata)
        ov.set_prompt_bar(
            True,
            "⚡ 有更新，去校准",
            "✓ 无变化，直接开打",
            _enter_profile_calibrate,
            lambda: _finish_profile_gate(mark_wizard_done=True),
        )
        ov.set_banner("账号档案核对 · 是否有成长更新？", _format_profile_summary_lines(psnap, dsnap))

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
        if account_profile.get("wizard_completed"):
            _enter_profile_ask()
        else:
            _enter_profile_wizard()

    def on_auto() -> None:
        global auto_enabled
        auto_enabled = not auto_enabled
        ov.set_mode("auto" if auto_enabled else "paused")
        if auto_enabled:
            _force_auto_rescan.set()
            on_trig("auto", False)

    def on_tut() -> None:
        global modal_open
        ph = _safe_get_foreground()
        modal_open = True
        try:
            dlg = TutorialDialog()
            dlg.exec()
        finally:
            modal_open = False
            if ph and ph != int(ov.winId()):
                _safe_set_foreground(ph)

    def _start_apply_update(info: dict) -> None:
        if updating_flag["active"]:
            return
        updating_flag["active"] = True
        ver = str(info.get("version") or "")
        mode = str(info.get("mode") or "hotpatch")
        ov.update_btn.setEnabled(False)
        ov.update_btn.setText("下载中")
        if mode == "hotpatch":
            br.banner_sig.emit(f"正在更新 VCS v{ver}", ["校验下载中（自动保留本地协议与底牌进度）..."])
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
            br.banner_sig.emit("正在检查更新", [f"当前版本 v{APP_VERSION}（核心 v{bundled_exe_version()}），正在查询更新服务器..."])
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
            ov.update_btn.setText("⬆新版")
            ov.set_banner("已打开发布页", ["请在浏览器下载最新安装包（覆盖解压保留本地配置）"])
        else:
            ov.update_btn.setEnabled(True)
            ov.update_btn.setText("⬆重试")
            ov.set_banner("更新未完成", [f"原因：{msg}", "旧版本不受影响，可稍后点击重试"])

    def on_toggle_auto_check(checked: bool) -> None:
        with state_lock:
            gamedata["auto_check_update"] = bool(checked)
            save_gamedata(gamedata)

    ov = Overlay(
        quit_app,
        on_reset,
        lambda k: _mut(k, "none"),
        lambda k, cm="all": _mut(k, cm),
        on_auto,
        on_tut,
        on_update_btn,
        on_prefs_change=_persist_prefs,
    )
    br = Bridge()
    ov.setWindowIcon(ic)
    ov.dock_side = str(prefs.get("dock_side") or "left")
    if prefs.get("x") is not None and prefs.get("y") is not None:
        sx, sy = int(prefs["x"]), int(prefs["y"])
        sg = _screen_geom_for(sx, sy, ov.width(), ov.height())
        ov.move(*_clamp(sx, sy, ov.width(), ov.height(), sg))
    ov.update_state_view(init_p)
    ov.show()

    def _apply_capture_affinity() -> None:
        global _wda_warned
        ok = apply_win32(int(ov.winId()), exclude_from_capture=not obs_capture_mode)
        if not obs_capture_mode and not ok and not _wda_warned:
            _wda_warned = True
            if tray.isVisible():
                tray.showMessage("防截屏提示", "当前系统版本不支持隐藏截图（不影响正常使用）", QSystemTrayIcon.MessageIcon.Information, 4000)

    def on_trig(mode: str, is_auto: bool = False) -> None:
        global busy
        if busy: return
        busy = True
        if not is_auto:
            if ov.collapsed: ov.toggle_collapse()
            ov.set_mode("auto" if auto_enabled else "paused")
            ov.set_banner("识别中", ["正在识别画面并计算建议..."])
            ov.set_loading(True)
        threading.Thread(target=solve_local, args=(mode, br, is_auto), daemon=True).start()

    def on_tog() -> None:
        global _hide_tip_shown
        will_show = not ov.isVisible()
        ov.setVisible(will_show)
        if will_show:
            _apply_capture_affinity()
        elif not _hide_tip_shown:
            _hide_tip_shown = True
            tray.showMessage("VCS 已隐藏", "按 F10 或点击右下角托盘图标恢复显示", QSystemTrayIcon.MessageIcon.Information, 3500)

    def on_obs(ch: bool) -> None:
        global obs_capture_mode
        obs_capture_mode = bool(ch)
        _apply_capture_affinity()
        _persist_prefs(ov.x(), ov.y(), ov.dock_side)
        if obs_capture_mode:
            ov.set_banner("录屏展示模式已开启", ["请将悬浮窗拖至游戏空白区，避免遮挡识别区域。"])

    for sg, sl in ((br.result_sig, ov.set_result), (br.banner_sig, ov.set_banner), (br.state_changed, ov.update_state_view),
                   (br.auto_collapse_sig, ov.set_auto_collapsed), (br.done, lambda: ov.set_loading(False)), (br.trigger, on_trig),
                   (br.toggle_auto, on_auto), (br.toggle, on_tog), (br.collapse_sig, ov.toggle_collapse), (br.quit_sig, quit_app),
                   (br.update_found_sig, ov.set_update_available), (br.update_done_sig, on_update_done),
                   (br.profile_done_sig, lambda: ov.set_prompt_bar(False))):
        sg.connect(sl)

    mn, tray = QMenu(), QSystemTrayIcon(ic, app)
    tray.setToolTip(f"VCS v{APP_VERSION}（本地离线·自动更新）")
    for lb, sl in (("显示/隐藏悬浮窗", on_tog), ("校准账号档案(协议/星级)", _enter_profile_calibrate), ("傻瓜版使用教程", on_tut),
                   ("新开一局(清空底牌)", on_reset), ("检查更新 / 立即更新", lambda: on_check_update(True)),
                   ("打开运行目录", lambda: os.startfile(app_dir()))):
        mn.addAction(a := QAction(lb, mn))
        a.triggered.connect(sl)
    mn.addAction(au := _cfg(QAction("启动时自动检查更新", mn), setCheckable=True, setChecked=bool(gamedata.get("auto_check_update", True))))
    au.toggled.connect(on_toggle_auto_check)
    mn.addAction(ao := _cfg(QAction("录屏展示模式(允许OBS捕获)", mn), setCheckable=True, setChecked=obs_capture_mode))
    ao.toggled.connect(on_obs)
    mn.addSeparator()
    mn.addAction(aq := QAction("退出", mn))
    aq.triggered.connect(quit_app)
    _cfg(tray, setContextMenu=mn).activated.connect(lambda r: on_tog() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
    tray.show()
    _apply_capture_affinity()

    # R-05: delay clearing .boot_guard until window is stable AND OCR warmup succeeded.
    def _maybe_clear_boot_guard() -> None:
        if _boot_guard_state["cleared"] or _boot_guard_state["ocr_err"]:
            return
        if not ov.isVisible():
            QTimer.singleShot(800, _maybe_clear_boot_guard)
            return
        try:
            ready = bool(is_ocr_ready())
        except Exception as exc:
            _boot_guard_state["ocr_err"] = True
            print(f"[boot_guard] ocr readiness check failed: {exc}", file=sys.stderr)
            return
        elapsed = time.monotonic() - _boot_guard_state["start_ts"]
        if ready and elapsed >= 1.5:
            _boot_guard_state["ocr_ok"] = True
            _boot_guard_state["cleared"] = True
            clear_boot_guard()
        else:
            QTimer.singleShot(800, _maybe_clear_boot_guard)

    QTimer.singleShot(1500, _maybe_clear_boot_guard)
    if account_profile.get("wizard_completed"):
        _enter_profile_ask()
    else:
        _enter_profile_wizard()
    if bool(gamedata.get("auto_check_update", True)):
        QTimer.singleShot(1800, lambda: on_check_update(False))
    failed_hotkeys: list[str] = []
    for hk, fn in (("f8", br.toggle_auto.emit), ("f9", lambda: br.trigger.emit("auto", False)),
                   ("f10", br.toggle.emit), ("f11", br.collapse_sig.emit), ("ctrl+f12", br.quit_sig.emit)):
        try:
            keyboard.add_hotkey(hk, fn)
        except Exception as exc:
            failed_hotkeys.append(hk.upper())
            print(f"[hotkey] failed to bind {hk}: {exc}", file=sys.stderr)
    if failed_hotkeys:
        bt, bl = _banner("startup_banner")
        bl = list(bl) + [f"快捷键未生效（可能被占用）：{'/'.join(failed_hotkeys)}，可改用顶栏按钮或右下角托盘菜单。"]
        ov.set_banner(bt, bl)
    threading.Thread(target=auto_watch_loop, args=(br, ov), daemon=True, name="vcs-auto-watch").start()
    sys.exit(app.exec())
if __name__ == "__main__": main()
