# -*- coding: utf-8 -*-
"""VCS fast vision pipeline: viewport cache, multi-res core-box/shop, targeted ROI OCR."""
from __future__ import annotations
import base64
import copy
import difflib
import json
import os
import re
import threading
import time
import cv2
import numpy as np
from PIL import Image
from ocr_engine import ocr_detect_and_read, ocr_rec_batch, ocr_rec_line, resource_path, strip_cjk_spaces

_PUNCT = re.compile(r"[\s·•.,，。:：;；!！?？\"'“”‘’()（）\[\]【】<>《》/\\|_\-~`]+")
_HUD_S = re.compile(
    r"(?:VCS\s*[/I\\|]*\s*HUD|OVCS|STEADY|教程\s*AUTO|AUTO\s*[:：]\s*(?:ON|OFF)|A:ON.*底牌|底牌.{0,2}收起)",
    re.I,
)
_HUD_E = re.compile(r"(?:F11\s*折|F10\s*隐.*F11|F[89].*F1[01]|F8\s*自动|^AUTO\)$)", re.I)
_HUD_T = re.compile(
    r"(?:VCS\s*[/I\\|]*\s*HUD|OVCS|STEADY|F[89]\s*(?:自动|快照|分析)|F1[01]\s*(?:隐身|折叠|收起)"
    r"|AUTO\s*[:：]\s*(?:ON|OFF)|播片收起|联合\s*[Δ∆]\s*V|预计★|【(?:商店|芯盒|日程|团队|战前|协议|队列|结算))",
    re.I,
)
_TR_NAMES = ("体能训练", "策略训练", "表演训练")
_ST_ALL = ("破招", "格挡", "会心", "闪避")
_RELAY_NOISE = {
    "NONE", "PACKUNIT", "PACKBNIT", "PACK", "ASSOCIATION",
    "VIRTUALCIRCLE", "TEAMBOARD", "COACH", "RELAYSPACE", "中继空间",
}
_RARITY_RGB = np.array(
    [[97, 211, 112], [89, 178, 254], [176, 115, 254], [254, 215, 61], [235, 165, 235]],
    np.float32,
)
_TAG_RGB = np.array(
    [[184, 166, 254], [111, 193, 250], [254, 78, 138], [252, 254, 49]],
    np.float32,
)
_TAG_ATTR = ("", "格挡", "闪避", "会心", "破招")
_SHOP_X = ((0.059, 0.128), (0.136, 0.205), (0.212, 0.282))
_SHOP_Y = ((0.357, 0.486), (0.588, 0.717))
_RARITY_PRICE = {3: 360, 2: 120, 1: 60, "SSR": 360, "SR": 120, "R": 60}
_STAT_IDX = {"意志": 0, "逻辑": 1, "感知": 2}
_OBJ_KWS = ("达到", "激活", "粉丝数", "总星数", "特性", "心得卡", "拥有", "逻辑", "意志", "感知", "安排")
_REC_EXCLUSIVE_KWS = (
    "初始粉丝", "初始积分", "初始意志", "初始逻辑", "初始感知",
    "粉丝成长", "积分成长", "意志成长", "逻辑成长", "感知成长",
)
_ULT_TYPE_RE = re.compile(r"[VT]B?[\-\.\s]*TYPE[\-\.\s]*TEAM", re.I)
_ROUND_RE = re.compile(r"R[0O][0UIH1lN]{1,3}D\s*[\.\-\s]*([123])", re.I)

_VP_LOCK = threading.Lock()
_SH_LOCK = threading.Lock()
_VP_CACHE = {"sig": None, "thumb": None, "hud_sig": None, "state": None}
_SH_CACHE = {"key": None, "mat": None, "sum": None, "rk": None, "tg": None, "nm": ()}
_GD_FB: dict = {}
_HDR_CACHE: dict = {}
_DET_CACHE: dict = {}

_TAC_KWS = (
    "战斗风格", "切换风格", "今日行程", "协议技能装备详情", "可装备协议技能", "组建队伍",
    "命运链接", "招募规则", "突破预览", "选择选手", "上阵选手", "中继空间", "协议详情",
    "主要技能", "补充技能", "提升星级", "完成安排", "今日安排", "直播要求", "体能训练",
    "策略训练", "表演训练", "升级效果预览", "心得卡升级限制", "进入比赛", "前往比赛",
    "购买心得", "心得升级", "准备出发", "选择日程", "安排日程", "开始日程", "选择同行",
    "同行伙伴", "结伴同行", "获得心得", "战斗评分", "敌方阵容", "上场策略", "对手情报",
)
_REC_KM = {
    "初始粉丝": ("init_fans", 1.0), "初始积分": ("init_pt", 1.0),
    "初始意志": ("init_will", 1.0), "初始逻辑": ("init_logic", 1.0),
    "初始感知": ("init_sense", 1.0), "粉丝成长": ("fans_growth_pct", 0.01),
    "积分成长": ("pt_growth_pct", 0.01), "意志成长": ("will_growth_pct", 0.01),
    "逻辑成长": ("logic_growth_pct", 0.01), "感知成长": ("sense_growth_pct", 0.01),
}


def _load_gd():
    if not _GD_FB:
        cands = (
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "gamedata.json"),
            resource_path("gamedata.json"),
        )
        for p in cands:
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    _GD_FB.update(json.load(f))
                break
    return _GD_FB


def _norm(s):
    return _PUNCT.sub("", str(s or "")).strip()


def _clean(s):
    return strip_cjk_spaces(str(s or ""))


def _norm_rec(v):
    s = str(v)
    if v > 250000 and s[-1] in ("1", "7"):
        return int(s[:-1])
    if 100000 <= v < 200000 and s[0] == "1":
        return int(s[1:])
    return v


def _resolve(raw, known, aliases=None, ratio=0.72):
    cl, nm = _clean(raw), _norm(raw)
    if not cl or not nm:
        return ""
    for c in known:
        if _norm(c) == nm:
            return c
    if aliases:
        for a, t in aliases.items():
            if _norm(a) == nm and (not known or t in known):
                return t
    bc, bs = "", ratio
    for c in known:
        cn = _norm(c)
        if len(cn) >= 2 and len(nm) >= 2 and abs(len(nm) - len(cn)) <= max(1, int(len(cn) * 0.38)):
            sc = difflib.SequenceMatcher(None, nm, cn).ratio()
            if sc >= bs:
                bc, bs = c, sc
    return bc


def _fuzzy(txt, known, aliases=None, ratio=0.60):
    cl = _clean(txt)
    for c in known:
        if c and c in cl:
            return c
    if aliases:
        for a, t in aliases.items():
            if a and a in cl and (not known or t in known):
                return t
    return _resolve(cl, known, aliases, ratio)


def _entities(ke):
    gd = _load_gd()
    src = ke if isinstance(ke, dict) else gd
    al = {**(gd.get("aliases") or {}), **(src.get("aliases") or {})}
    st = src.get("stream_templates") or gd.get("stream_templates") or {}
    bs = src.get("battle_styles") or gd.get("battle_styles") or {}
    ks = lambda k: list((src.get(k) or gd.get(k) or {}).keys())
    cbp_src = (src.get("core_box_presets") or gd.get("core_box_presets") or {}).get("presets") or {}
    core_boxes = list(cbp_src.keys()) or ks("core_boxes")
    raw_streams = src.get("streams") if src.get("streams") is not None else gd.get("streams")
    stream_names = []
    if isinstance(raw_streams, list):
        for item in raw_streams:
            if isinstance(item, dict) and item.get("title"):
                stream_names.append(str(item["title"]))
    elif isinstance(raw_streams, dict):
        stream_names = list(raw_streams.keys())
    for nm in st.get("names") or ():
        if nm not in stream_names:
            stream_names.append(str(nm))
    char_al = {**(gd.get("char_aliases") or {}), **(al.get("characters") or {})}
    return {
        "characters": ks("characters"),
        "cards": ks("cards"),
        "protocols": ks("protocols"),
        "core_boxes": core_boxes,
        "char_al": char_al,
        "card_al": al.get("cards") or {},
        "cb_al": al.get("core_boxes") or {},
        "st_al": al.get("streams") or {},
        "tr_al": al.get("trainings") or {},
        "streams": stream_names,
        "styles": list(bs.get("all_style_names") or ()),
        "card_shapes": src.get("card_shapes") or gd.get("card_shapes") or {},
        "card_icons": src.get("card_icons") or gd.get("card_icons") or {},
        "cards_db": src.get("cards") or gd.get("cards") or {},
        "chars_db": src.get("characters") or gd.get("characters") or {},
        "skip_av": bool(src.get("skip_avatar_talents")),
    }


def normalize_game_viewport(img):
    """Strip solid black letterbox/pillarbox borders (single source of truth)."""
    rgb_img = img.convert("RGB") if hasattr(img, "convert") and img.mode != "RGB" else img
    arr = np.asarray(rgb_img)
    if arr.size == 0:
        return rgb_img, {"box": (0, 0, 0, 0)}
    h, w = arr.shape[:2]
    lit = arr[::8, ::8].max(axis=2) > 22
    ys = np.flatnonzero(lit.mean(axis=1) > 0.01)
    xs = np.flatnonzero(lit.mean(axis=0) > 0.01)
    if ys.size >= lit.shape[0] * 0.5 and xs.size >= lit.shape[1] * 0.5:
        y0 = int(ys[0] * 8)
        y1 = min(h, int((ys[-1] + 1) * 8))
        x0 = int(xs[0] * 8)
        x1 = min(w, int((xs[-1] + 1) * 8))
        if (y1 - y0) < h * 0.96 or (x1 - x0) < w * 0.96:
            return Image.fromarray(arr[y0:y1, x0:x1]), {"box": (x0, y0, x1, y1)}
    return (rgb_img if hasattr(rgb_img, "convert") else Image.fromarray(arr)), {"box": (0, 0, w, h)}


def compute_card_art_code(crop_arr):
    if crop_arr is None or crop_arr.size == 0:
        return ""
    g = cv2.cvtColor(crop_arr, cv2.COLOR_RGB2GRAY) if crop_arr.ndim == 3 else crop_arr
    sm = cv2.resize(g, (12, 12), interpolation=cv2.INTER_AREA)
    return "".join("1" if v else "0" for v in (sm.ravel() > float(np.median(sm))))


def card_art_diff(a, b):
    if not a or not b or len(a) != len(b):
        return 1.0
    return sum(x != y for x, y in zip(a, b)) / float(len(a))


def _filter_hud_boxes(boxes):
    if not boxes:
        return [], []
    sts = [b for b in boxes if _HUD_S.search(b["clean"])]
    eds = [b for b in boxes if _HUD_E.search(b["clean"])]
    rects = []
    for sb in sts:
        cd = [
            eb for eb in eds
            if 0.04 < eb["ry0"] - sb["ry0"] < 0.88
            and eb["rx1"] > sb["rx0"] - 0.14
            and eb["rx0"] < sb["rx1"] + 0.30
        ]
        if cd:
            eb = min(cd, key=lambda x: x["ry0"] - sb["ry0"])
            x0 = min(sb["rx0"], eb["rx0"]) - 0.012
            y0 = sb["ry0"] - 0.018
            x1 = max(sb["rx1"], eb["rx1"], sb["rx0"] + 0.22) + 0.010
            y1 = eb["ry1"] + 0.012
            for b in boxes:
                if y0 <= b["ry"] <= y1 and _HUD_T.search(b["clean"]) and b["rx0"] < min(x0 + 0.36, x1 + 0.12):
                    x1 = max(x1, b["rx1"] + 0.006)
            rects.append((x0, y0, x1, y1))
    kept = [
        b for b in boxes
        if not _HUD_T.search(b["clean"])
        and not any(x0 <= b["rx"] <= x1 and y0 <= b["ry"] <= y1 for x0, y0, x1, y1 in rects)
    ]
    return kept, rects


def _hud_rects_px(arr):
    """Detect VCS HUD overlay rectangles (cyan border + dark panel interior)."""
    if arr.size == 0:
        return []
    s = arr[::4, ::4]
    sh, sw = s.shape[:2]
    b = s[:, :, 2].astype(np.int16)
    g = s[:, :, 1].astype(np.int16)
    r = s[:, :, 0].astype(np.int16)
    cy = ((b > 145) & (g > 140) & (r < 110) & (b - r > 65)).astype(np.uint8)
    _, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(cy, np.ones((5, 5), np.uint8)), 8)
    out = []
    for bx, by, bw, bh, ar in st[1:]:
        if sw * 0.14 <= bw <= sw * 0.48 and sh * 0.12 <= bh <= sh * 0.62 and ar < bw * bh * 0.42:
            interior = s[by:by + bh, bx:bx + bw]
            if interior.size and float(interior.mean()) < 95.0:
                out.append((bx / sw - 0.005, by / sh - 0.005, (bx + bw) / sw + 0.005, (by + bh) / sh + 0.005))
    return out


def _sat_stats(arr):
    if arr.size == 0:
        return 0.0, 0.0
    s = cv2.cvtColor(cv2.resize(arr, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2HSV)[:, :, 1].astype(np.float32) / 255.0
    return float(s.mean()), float((s >= 0.35).mean())


def _classify_scene_detail(boxes, full_text, entities, mean_lum=0.0, sat_mean=0.0, high_sat_frac=0.0):
    if "搜索应用" in full_text or ("已固定" in full_text and "最近使用" in full_text):
        return "UNKNOWN", ""
    ft = full_text.upper()
    hdr = "".join(b["clean"] for b in boxes if b["ry"] < 0.22)
    is_tbh = "团队看板" in hdr or "TEAMBOARD" in hdr
    is_tb = "参赛队伍" in full_text or "养成状态加成" in full_text or is_tbh
    rec_hits = sum(1 for k in _REC_EXCLUSIVE_KWS if k in full_text)
    has_growth_panel = "养成状态加成" in full_text
    is_rec = (
        "团队信念加成" in full_text
        or (not has_growth_panel and rec_hits >= 2)
        or (not has_growth_panel and "印象" in full_text and ("参赛记录" in full_text or rec_hits >= 1 or "传奇的序幕" in full_text))
        or ("印象" in full_text and any("参赛记录" in b["clean"] and "评分更高" not in b["clean"] for b in boxes))
    )
    has_sh = any(k in full_text for k in ("心得商店", "剩余刷新", "确认交易", "待购买", "重置购买"))
    has_cb = any(k in full_text for k in (
        "可解锁格子数", "装备心得", "更换机体", "保存并退出", "芯盒特性",
        "切换芯盒", "骑士直觉", "区域联动", "三段论", "三位一体", "初心共鸣",
    ))
    has_bn = any(cb in full_text for cb in entities["core_boxes"])
    ld = any(b["rx"] < 0.12 and b["ry"] < 0.15 and "详情" in b["clean"] for b in boxes)
    rd = any(b["rx"] > 0.88 and b["ry"] < 0.15 and "详情" in b["clean"] for b in boxes)
    tlb = any(b["rx"] < 0.16 and b["ry"] < 0.10 and "返回" in b["clean"] for b in boxes)
    bo3 = bool(re.search(r"[0-2□口]\s*[:：]\s*[0-2]", "".join(b["clean"] for b in boxes if 0.42 <= b["rx"] <= 0.58 and b["ry"] < 0.13)))
    has_tac = (
        has_sh or has_cb or has_bn or is_tb or is_rec
        or ("比赛日" in full_text and not is_tbh)
        or ("出发" in full_text and "修改" in full_text and any(k in full_text for k in ("参赛记录", "挑战等级")))
        or any(k in ft for k in ("RELAYSPACE", "ROLERECRUIT", "MATCHDAY"))
        or any(k in full_text for k in _TAC_KWS)
    )
    if any(k in full_text for k in ("战斗风格", "切换风格")):
        return "COMBAT_STYLE", ""
    if any(b["ry"] < 0.20 and "今日行程" in b["clean"] for b in boxes):
        return "TODAY_ITINERARY", ""
    if "协议技能装备详情" in full_text or "可装备协议技能" in full_text:
        return "PROTOCOL_EQUIP", ""
    if not is_tb and "技能容量占用" in full_text and ("已装备" in full_text or "稀有度" in full_text):
        return "PROTOCOL_EQUIP", ""
    if not is_tb and "等级提升" in full_text and any(k in full_text for k in ("升级材料", "协议经验模块", "确认升级")):
        return "PROTOCOL_WAREHOUSE", ""
    if "出发" in full_text and "修改" in full_text and any(k in full_text for k in ("中继空间", "参赛记录", "挑战等级")):
        return "PRE_RUN_OVERVIEW", ""
    if is_tb and has_growth_panel:
        return "TEAM_BOARD", ""
    if ("团队看板" in full_text or "确定选择" in full_text) and any(k in full_text for k in ("协议技能", "+协议", "参赛记录", "中继空间")) and not has_sh:
        return "TEAM_BOARD_SUBTAB", ""
    if "参赛记录总评分" in full_text and "确认选择" in full_text and "中继空间" not in full_text:
        return "TEAM_BOARD_SUBTAB", ""
    if is_rec:
        return "TEAM_BOARD_SUBTAB", ""
    if any(k in full_text for k in ("组建队伍", "名选手")) or ("完成选择" in full_text and "查看详情" in full_text):
        return "PRE_RUN_ROSTER", ""
    if not is_tb and (("命运链接" in full_text and "有所变化" not in full_text) or any(k in full_text for k in ("招募规则", "突破预览", "ROLERECRUIT", "选择选手", "上阵选手"))):
        return "PRE_RUN_ROSTER", ""
    if not is_tb and any(k in full_text for k in ("中继空间", "RELAYSPACE")) and not has_cb:
        return "PRE_RUN_RELAY", ""
    if not is_tb and any(k in full_text for k in ("协议详情", "主要技能", "补充技能", "提升星级")):
        return "PROTOCOL_WAREHOUSE", ""
    if any(k in full_text for k in ("完成安排", "今日安排", "直播要求", "烤棉花糖", "演奏回", "清唱专场")):
        return "CHAR_SCHEDULE", ""
    if any(k in full_text for k in _TR_NAMES) and not is_tb:
        return "CHAR_SCHEDULE", ""
    if has_sh:
        return "SHOP_CORE_BOX", ""
    live_kw = ("BATTLESYSTEM", "READYTOFIGHT", "YTOFIGHTREAD", "IN-ACTION", "IH-ACTION", "TB-TYPE", "ROUNDI")
    is_live = (
        (ld and rd)
        or (bo3 and not tlb)
        or bool(_ULT_TYPE_RE.search(ft))
        or any(k in ft for k in live_kw)
        or ("COMBAT" in ft and "READY" in ft)
        or ("BATTLE" in ft and "MODULE" in ft)
        or ("READY" in ft and len(boxes) <= 4)
        or ("PERFE" in ft and ("VICTORY" in ft or "VIGTORY" in ft))
        or any(k in full_text for k in ("正在连接赛场服务器", "正在加载战术指导系统", "连接成功"))
        or (len(boxes) <= 6 and any(b["rx"] > 0.65 and ("启动！" in b["clean"] or "破防时" in b["clean"]) for b in boxes))
    )
    if not has_tac and is_live:
        return "STORY_OR_BATTLE", "explicit"
    if has_cb or has_bn:
        return ("SHOP_CORE_BOX" if any(k in full_text for k in ("待购买", "买入", "回收")) else "CORE_BOX"), ""
    q_kw = ("爆点", "POSITION", "POSTON", "POSTIN", "POSMON", "RATING", "破招", "格挡", "会心", "闪避", "对抗判定")
    q_hit = re.search(r"R[0O][UIH1lN]{1,3}D\s*[\.\-]?\s*[123]", ft)
    if (q_hit and any(k in ft for k in q_kw)) or ("爆点" in full_text and "对抗判定" in full_text):
        return "QUEUE_STRATEGY", ""
    if any(k in full_text for k in ("队列", "敌方阵容", "上场策略", "对手情报")) and "保存并退出" not in full_text:
        return "QUEUE_STRATEGY", ""
    if any(k in full_text for k in ("比赛结算", "挑战成功", "挑战失败", "战斗评分")) or "本场MVP" in ft:
        return "SETTLEMENT", ""
    if "MVP" in ft and any(k in full_text for k in ("总伤害", "触发技能", "对抗信息", "本场")):
        return "SETTLEMENT", ""
    if any(k in full_text for k in ("选择同行", "同行伙伴", "结伴同行")):
        return "COMPANION_PICK", ""
    if not is_tb and any(b["ry"] < 0.16 and "协议" in b["clean"] for b in boxes):
        return "PROTOCOL_WAREHOUSE", ""
    if any(k in full_text for k in ("升级效果预览", "心得卡升级限制")):
        return "CARD_UPGRADE", ""
    if any(k in full_text for k in ("进入比赛", "前往比赛", "购买心得", "心得升级", "MATCHDAY")) or ("比赛日" in full_text and not is_tbh):
        return "MATCH_DAY_BASE", ""
    if any(k in full_text for k in ("准备出发", "选择日程", "安排日程", "开始日程")) and not is_tb:
        return "BASE_DAILY", ""
    if is_tb:
        stat_boxes = sum(
            1 for b in boxes
            if any(k in b["clean"] for k in ("意志", "逻辑", "感知"))
            and not any(ex in b["clean"] for ex in _REC_EXCLUSIVE_KWS)
        )
        return ("TEAM_BOARD" if stat_boxes >= 4 and rec_hits == 0 else "TEAM_BOARD_SUBTAB"), ""
    if any(k in full_text for k in ("日程安排", "基地")):
        return "BASE_DAILY", ""
    if any(k in full_text for k in ("登录", "开始游戏", "设置", "主菜单")):
        return "OUTER_NON_TACTICAL", ""
    if not has_tac:
        avg = sum(1 for k in ("跳过", "自动", "回顾", "隐藏") if any(b["rx"] > 0.72 and b["ry"] < 0.16 and b["clean"] == k for b in boxes))
        s_kw = ("跳过剧情", "自动播放", "隐藏UI", "已经历剧情跳过", "虚环超级联赛控制终端")
        if avg >= 2 or ("回顾" in full_text and "隐藏" in full_text) or any(k in ft for k in s_kw):
            return "STORY_OR_BATTLE", "explicit"
        if "CONNECTION" in ft and "CHRONOS" in ft:
            return "STORY_OR_BATTLE", "explicit"
        if len(boxes) <= 3 and sat_mean >= 0.22 and high_sat_frac >= 0.25 and 20.0 <= mean_lum <= 210.0:
            return "STORY_OR_BATTLE", "sparse_3d"
    return "UNKNOWN", ""


def _classify_scene(boxes, ft, ent, mean_lum=0.0, sat_mean=0.0, high_sat_frac=0.0):
    return _classify_scene_detail(boxes, ft, ent, mean_lum, sat_mean, high_sat_frac)[0]


def _get_shape_mats(cs_db):
    if not cs_db:
        return None
    key = (len(cs_db), next(iter(cs_db)))
    with _SH_LOCK:
        if _SH_CACHE["key"] == key:
            return _SH_CACHE
        vs, rks, tgs, nms = [], [], [], []
        for nm, sp in cs_db.items():
            try:
                raw = np.frombuffer(base64.b64decode(sp.get("b64", "")), np.uint8)
                if raw.size == 576:
                    vs.append(raw.astype(np.float32) / 255.0)
                    rks.append(int(sp.get("rank") or 0))
                    tgs.append(int(sp.get("tag") or 0))
                    nms.append(str(nm))
            except (ValueError, TypeError):
                continue
        if vs:
            mat = np.vstack(vs)
            _SH_CACHE.update(key=key, mat=mat, sum=mat.sum(1), rk=np.array(rks), tg=np.array(tgs), nm=tuple(nms))
        return _SH_CACHE if _SH_CACHE["mat"] is not None else None


def _scan_shape_24(mask):
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    a = np.zeros(576, np.float32)
    if ys.size:
        idx = np.clip(((ys + 0.5) * 24 / h).astype(np.int32), 0, 23) * 24 + np.clip(((xs + 0.5) * 24 / w).astype(np.int32), 0, 23)
        np.add.at(a, idx, 576.0 / (w * h))
    return np.minimum(1.0, a)


def _tile_vec(cell, allow_margin=True):
    if cell.ndim != 3 or min(cell.shape[:2]) < 32:
        return None
    if float(cell[::8, ::8].mean()) < 72.0:
        return None
    ch, cw = cell.shape[:2]
    art_s = cell[int(ch * 0.14):int(ch * 0.72):4, int(cw * 0.14):int(cw * 0.86):4]
    if art_s.size == 0:
        return None
    wfrac = float(((art_s[:, :, 0] > 185) & (art_s[:, :, 1] > 185) & (art_s[:, :, 2] > 185)).mean())
    imean = float(art_s.mean())
    if wfrac < 0.24 or imean < 116.0:
        return None
    b = max(3, ch // 12)
    ring = np.concatenate([cell[:b, ::2].reshape(-1, 3), cell[-b:, ::2].reshape(-1, 3)]).astype(np.int16)
    if float(((ring[:, 0] > ring[:, 1] + 40) & (ring[:, 2] > ring[:, 1] + 30)).mean()) > 0.15 and imean < 135.0:
        return None
    ix0, ix1 = (int(cw * 0.08), int(cw * 0.92)) if allow_margin else (0, cw)
    by0, by1 = int(ch * 0.70), int(ch * (0.96 if allow_margin else 1.0))
    step = 2 if min(ch, cw) < 90 else 3
    bar = cell[by0:by1:step, ix0:ix1:step].astype(np.float32)
    if bar.size == 0:
        return None
    mx = bar.max(2)
    dists = ((bar[:, :, None, :] - _RARITY_RGB[None, None]) ** 2).sum(3)
    cls = np.where((mx >= 150) & (mx - bar.min(2) >= 36) & (dists.min(2) < 5200), dists.argmin(2) + 1, 0)
    rh = np.flatnonzero((cls > 0).sum(1) >= bar.shape[1] * 0.34)
    if rh.size == 0:
        return None
    y_bar = by0 + int(rh[0] * step)
    nz = cls[rh[0]:min(cls.shape[0], rh[0] + 4)]
    rk = int(np.bincount(nz[nz > 0], minlength=6).argmax()) if (nz > 0).any() else 0
    side, lx = (int(round(cw * 0.835)), int(round((cw - int(round(cw * 0.835))) * 0.5))) if allow_margin else (cw, 0)
    bp = cell[max(0, y_bar - int(side * 0.76)):max(0, y_bar - int(side * 0.43)):step, min(cw, lx + int(side * 0.66)):min(cw, lx + side):step]
    if bp.size == 0:
        return None
    td = ((bp.astype(np.float32).reshape(-1, 3)[:, None, :] - _TAG_RGB[None]) ** 2).sum(2)
    th = td.min(1) < 5800
    if int(th.sum()) < max(2, int(side * side * 0.00012)):
        return None
    tag = int(np.bincount(td[th].argmin(1), minlength=4).argmax()) + 1
    py0, py1 = max(0, y_bar - int(side * 0.795)), max(1, y_bar - max(1, int(side * 0.008)))
    px0, px1 = max(0, lx + int(np.ceil(side * 0.055))), min(cw, lx + int(side * 0.945))
    pa = cell[py0:py1:2, px0:px1:2]
    if pa.size == 0:
        return None
    jj = np.arange(py0 - y_bar, py1 - y_bar, 2)[:, None]
    ii = np.arange(px0 - lx, px1 - lx, 2)[None, :]
    dk = (pa[:, :, 0] < 133) & (pa[:, :, 1] < 133) & (pa[:, :, 2] < 133)
    dk &= ~((ii > side * 0.625) & (jj < -0.39 * side)) & ~((ii < side * 0.29) & (jj < -0.515 * side))
    ys, xs = np.nonzero(dk)
    if ys.size < 4:
        return None
    v = _scan_shape_24(dk[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    return v, float(v.sum()), rk, tag


def _match_tiles_blas(tiles, sm, strict=False):
    qs = [_tile_vec(c, am) for c, am in tiles]
    ok = [i for i, q in enumerate(qs) if q is not None]
    out = [("", "", 0.0)] * len(tiles)
    if not ok or sm is None:
        return out
    dots = np.vstack([qs[i][0] for i in ok]) @ sm["mat"].T
    for ri, oi in enumerate(ok):
        _, qsum, rk, tag = qs[oi]
        idxs = np.flatnonzero((sm["tg"] == tag) & (True if rk in (0, 5) else (sm["rk"] == rk)))
        if idxs.size == 0:
            out[oi] = ("", _TAG_ATTR[tag], 0.0)
            continue
        sc = 2.0 * dots[ri, idxs] / np.maximum(1e-6, qsum + sm["sum"][idxs])
        order = np.argsort(sc)[::-1]
        bs = float(sc[order[0]])
        gap = bs - (float(sc[order[1]]) if order.size > 1 else 0.0)
        if strict:
            hit = bs >= 0.55 or (bs >= 0.42 and gap >= 0.05)
        else:
            hit = bs >= 0.40 or (bs >= 0.31 and gap >= 0.045)
        out[oi] = (sm["nm"][idxs[order[0]]], _TAG_ATTR[tag], bs) if hit else ("", _TAG_ATTR[tag], bs)
    return out


def _white_tiles(arr, x0, y0, x1, y1, mn, mx, hud_r=()):
    sub = arr[y0:y1:2, x0:x1:2]
    if sub.size == 0:
        return []
    thr = 195 if (x1 - x0) < 380 else 205
    mask = ((sub[:, :, 0] > thr) & (sub[:, :, 1] > thr) & (sub[:, :, 2] > thr)).astype(np.uint8)
    _, _, st, _ = cv2.connectedComponentsWithStats(mask, 8)
    h, w = arr.shape[:2]
    mn2, mx2 = max(12, mn // 2), max(20, mx // 2)
    out = []
    for bx, by, bw, bh, ar in st[1:]:
        if mn2 <= bw <= mx2 and mn2 <= bh <= mx2 and 0.68 <= bw / float(bh) <= 1.42 and ar >= bw * bh * 0.38:
            rx, ry = (x0 + bx * 2 + bw) / w, (y0 + by * 2 + bh) / h
            if not any(a <= rx <= c and b <= ry <= d for a, b, c, d in hud_r):
                out.append((x0 + bx * 2, y0 + by * 2, x0 + (bx + bw) * 2, y0 + (by + bh) * 2))
    return sorted(out, key=lambda t: (int(t[1] / max(1, mn * 0.9)), t[0]))


def _map_rect(rect, anc):
    ox, oy, rw, rh = anc["ox"], anc["oy"], anc["rw"], anc["rh"]
    return (
        int(round(ox + rect[0] * rw)),
        int(round(oy + rect[1] * rh)),
        int(round(ox + rect[2] * rw)),
        int(round(oy + rect[3] * rh)),
    )


def _check_grid_lines(arr, px0, py0, pp):
    h, w = arr.shape[:2]
    cols = [int(round(px0 + k * pp)) for k in range(7) if 0 <= int(round(px0 + k * pp)) < w]
    rows = [int(round(py0 + k * pp)) for k in range(7) if 0 <= int(round(py0 + k * pp)) < h]
    if len(cols) < 6 or len(rows) < 6:
        return None
    ry0, ry1 = max(0, int(py0 + pp * 1.2)), min(h, int(py0 + pp * 5.6))
    rx0, rx1 = max(0, int(px0 + pp * 0.3)), min(w, int(px0 + pp * 5.6))
    if ry1 <= ry0 or rx1 <= rx0:
        return None
    cd = float(np.median(arr[ry0:ry1:4, cols, :]).mean())
    rd = float(np.median(arr[rows, rx0:rx1:4, :]).mean())
    return (cd, rd) if (cd < 135 and rd < 135) else None


def _grid_anchor_fast(arr):
    """Find 6x6 core-box grid anchor supporting 16:9, 21:9 wide, and 16:10 frames."""
    h, w = arr.shape[:2]
    ar = w / float(max(1, h))
    cands = []
    if ar > 1.88:
        rw = h * (16.0 / 9.0)
        cands.append(((w - rw) * 0.5, 0.0, rw, float(h)))
        cands.append((0.0, 0.0, float(w), float(h)))
    elif ar < 1.65:
        rh = w * (9.0 / 16.0)
        cands.append((0.0, (h - rh) * 0.5, float(w), rh))
        cands.append((0.0, 0.0, float(w), float(h)))
    else:
        cands.append((0.0, 0.0, float(w), float(h)))

    def _has_green_btn(ox, oy, rw, rh):
        bx0 = max(0, int(round(ox + 0.84 * rw)))
        by0 = max(0, int(round(oy + 0.90 * rh)))
        bx1 = min(w, int(round(ox + 0.96 * rw)))
        by1 = min(h, int(round(oy + 0.98 * rh)))
        if bx1 <= bx0 or by1 <= by0:
            return False
        btn = arr[by0:by1:2, bx0:bx1:2].astype(np.int16)
        return float(((btn[:, :, 1] > 170) & (btn[:, :, 1] - btn[:, :, 2] > 65) & (btn[:, :, 0] > 110) & (btn[:, :, 1] > btn[:, :, 0] + 10)).mean()) >= 0.16

    # Detect pure client capture (no top desktop black bar) vs framed capture with top bar
    top_bar_mean = float(arr[:max(1, int(0.08 * h)), :max(1, int(0.60 * w))].mean())
    if top_bar_mean > 65.0:
        oy_p, rh_p = -0.170 * h, 1.170 * h
        py0_p, pp_p = oy_p + 0.286 * rh_p, 0.109 * rh_p
        if ar <= 1.88:
            px0_p = 0.346 * w
            if _check_grid_lines(arr, px0_p, py0_p, pp_p) is not None and _has_green_btn(0.0, oy_p, float(w), rh_p):
                return {"x0": px0_p, "y0": py0_p, "pitch": pp_p, "ox": 0.0, "oy": oy_p, "rw": float(w), "rh": rh_p}
        elif _has_green_btn(0.0, oy_p, float(w), rh_p):
            grid_rw = rh_p * (16.0 / 9.0)
            cands_x = [0.346 * w] + [(w - grid_rw) * 0.5 + 0.346 * grid_rw + dx for dx in range(-48, 49, 8)]
            best_p = None
            for px0_p in cands_x:
                if (res := _check_grid_lines(arr, px0_p, py0_p, pp_p)) is not None:
                    sc = res[0] + res[1]
                    if best_p is None or sc < best_p[0]:
                        best_p = (sc, px0_p)
            if best_p is not None:
                return {"x0": best_p[1], "y0": py0_p, "pitch": pp_p, "ox": 0.0, "oy": oy_p, "rw": float(w), "rh": rh_p}

    for ox, oy, rw, rh in cands:
        px0 = ox + 0.346 * rw
        py0 = oy + 0.286 * rh
        pp = 0.109 * rh
        if _check_grid_lines(arr, px0, py0, pp) is not None and _has_green_btn(ox, oy, rw, rh):
            return {"x0": px0, "y0": py0, "pitch": pp, "ox": ox, "oy": oy, "rw": rw, "rh": rh}
    # Slightly wider tolerance: shift center horizontally if grid sits near middle of a wider frame
    if ar > 1.88:
        rw = h * (16.0 / 9.0)
        pp = 0.109 * h
        py0 = 0.286 * h
        best = None
        for dx in range(-40, 41, 8):
            px0 = (w - rw) * 0.5 + 0.346 * rw + dx
            ox = px0 - 0.346 * rw
            if (res := _check_grid_lines(arr, px0, py0, pp)) is not None and _has_green_btn(ox, 0.0, rw, float(h)):
                sc = res[0] + res[1]
                if best is None or sc < best[0]:
                    best = (sc, px0, ox)
        if best is not None:
            return {"x0": best[1], "y0": py0, "pitch": pp, "ox": best[2], "oy": 0.0, "rw": rw, "rh": float(h)}
    # Pure client-rect fallback (0% top black bar, e.g. 2558x1182 or clean 16:9 capture)
    oy_p, rh_p = -0.170 * h, 1.170 * h
    py0_p, pp_p = oy_p + 0.286 * rh_p, 0.109 * rh_p
    if ar <= 1.88:
        px0_p = 0.346 * w
        if _check_grid_lines(arr, px0_p, py0_p, pp_p) is not None and _has_green_btn(0.0, oy_p, float(w), rh_p):
            return {"x0": px0_p, "y0": py0_p, "pitch": pp_p, "ox": 0.0, "oy": oy_p, "rw": float(w), "rh": rh_p}
    else:
        grid_rw = rh_p * (16.0 / 9.0)
        if _has_green_btn(0.0, oy_p, float(w), rh_p):
            cands_x = [0.346 * w] + [(w - grid_rw) * 0.5 + 0.346 * grid_rw + dx for dx in range(-48, 49, 8)]
            best_p = None
            for px0_p in cands_x:
                if (res := _check_grid_lines(arr, px0_p, py0_p, pp_p)) is not None:
                    sc = res[0] + res[1]
                    if best_p is None or sc < best_p[0]:
                        best_p = (sc, px0_p)
            if best_p is not None:
                return {"x0": best_p[1], "y0": py0_p, "pitch": pp_p, "ox": 0.0, "oy": oy_p, "rw": float(w), "rh": rh_p}
    return None


def _detect_mechas_and_cells(arr, anc, hud_r, board_res, b_meta_map):
    """Classify each cell of the 6x6 grid and detect 2x2 mecha blocks."""
    h, w = arr.shape[:2]
    x0, y0, p = anc["x0"], anc["y0"], anc["pitch"]
    mecha_set = set()
    mecha_cands = []
    # Find 2x2 blocks with continuous green border around outer perimeter
    def _green_frac(patch):
        if patch.size == 0:
            return 0.0
        s = patch.astype(np.int16)
        return float(((s[:, :, 1] > 160) & (s[:, :, 1] - s[:, :, 0] > 18) & (s[:, :, 1] - s[:, :, 2] > 28)).mean())

    pad = max(3, int(round(p * 0.05)))
    for r in range(5):
        for c in range(5):
            if any((r + dr, c + dc) in mecha_set for dr in (0, 1) for dc in (0, 1)):
                continue
            gx0 = max(0, int(round(x0 + c * p)))
            gy0 = max(0, int(round(y0 + r * p)))
            gx1 = min(w, int(round(x0 + (c + 2) * p)))
            gy1 = min(h, int(round(y0 + (r + 2) * p)))
            if gx1 - gx0 < 40 or gy1 - gy0 < 40:
                continue
            top = _green_frac(arr[max(0, gy0 - pad):min(h, gy0 + pad + 2), gx0:gx1:2])
            bot = _green_frac(arr[max(0, gy1 - pad - 2):min(h, gy1 + pad), gx0:gx1:2])
            lft = _green_frac(arr[gy0:gy1:2, max(0, gx0 - pad):min(w, gx0 + pad + 2)])
            rgt = _green_frac(arr[gy0:gy1:2, max(0, gx1 - pad - 2):min(w, gx1 + pad)])
            gmin = min(top, bot, lft, rgt)
            gavg = (top + bot + lft + rgt) * 0.25
            if gmin < 0.12 or gavg < 0.20:
                continue
            quad_cards = sum(1 for dr in (0, 1) for dc in (0, 1) if board_res.get((r + dr, c + dc), ("", "", 0.0))[0])
            if quad_cards >= 2:
                continue
            mecha_cands.append((gavg, r, c, gx0, gy0, gx1, gy1))
    mecha_cands.sort(key=lambda x: -x[0])
    chosen = []
    for _, r, c, gx0, gy0, gx1, gy1 in mecha_cands:
        coords = [(r + dr, c + dc) for dr in (0, 1) for dc in (0, 1)]
        if any(pt in mecha_set for pt in coords):
            continue
        mecha_set.update(coords)
        chosen.append((r, c, gx0, gy0, gx1, gy1))

    mechas = []
    if chosen:
        crops = []
        for _, _, gx0, gy0, gx1, gy1 in chosen:
            sc_crop = arr[gy0 + int(p * 0.03):gy0 + int(p * 0.30), gx0 + int(p * 0.03):gx0 + int(p * 0.36)]
            pw_crop = arr[gy1 - int(p * 0.29):gy1 - int(p * 0.03), gx1 - int(p * 0.50):gx1 - int(p * 0.03)]
            crops.append(sc_crop)
            crops.append(pw_crop)
        ocr_out = ocr_rec_batch(crops)
        for idx, (r, c, *_) in enumerate(sorted(chosen, key=lambda t: (t[0], t[1]))):
            # match original order in chosen
            orig_i = next(j for j, t in enumerate(chosen) if t[0] == r and t[1] == c)
            st_txt = ocr_out[orig_i * 2][0]
            pw_txt = ocr_out[orig_i * 2 + 1][0]
            m_slot = re.search(r"([1-3])", st_txt)
            m_pow = re.search(r"(\d{2,4})", pw_txt)
            mechas.append({
                "slot": int(m_slot.group(1)) if m_slot else idx + 1,
                "r": r,
                "c": c,
                "power": int(m_pow.group(1)) if m_pow else 0,
            })
        mechas.sort(key=lambda m: (m["slot"], m["r"], m["c"]))

    cells = []
    unlocked_cnt = 0
    unlockable_cnt = 0
    for r in range(6):
        row = []
        for c in range(6):
            cx0 = max(0, int(round(x0 + c * p)))
            cy0 = max(0, int(round(y0 + r * p)))
            cx1 = min(w, int(round(x0 + (c + 1) * p)))
            cy1 = min(h, int(round(y0 + (r + 1) * p)))
            rx = (cx0 + cx1) * 0.5 / w
            ry = (cy0 + cy1) * 0.5 / h
            info = b_meta_map.get((r, c))
            if (r, c) in mecha_set:
                unlocked_cnt += 1
                row.append({"state": "mecha", "card": "", "attr": "", "stars": 0, "special": False})
                continue
            if any(a <= rx <= cc and b <= ry <= d for a, b, cc, d in hud_r) or info is None:
                row.append({"state": "occluded", "card": "", "attr": "", "stars": 0, "special": False})
                continue
            mid_mean, mid_std, pink_f, white_f = info
            nm, at, _ = board_res.get((r, c), ("", "", 0.0))
            if mid_mean < 78.0:
                row.append({"state": "occluded", "card": "", "attr": "", "stars": 0, "special": False})
            elif nm or white_f >= 0.30:
                unlocked_cnt += 1
                row.append({"state": "card", "card": nm, "attr": at, "stars": 0, "special": False})
            elif pink_f >= 0.10:
                unlockable_cnt += 1
                row.append({"state": "unlockable", "card": "", "attr": "", "stars": 0, "special": False})
            elif mid_mean >= 140.0 and mid_std >= 8.5:
                unlocked_cnt += 1
                row.append({"state": "special", "card": "", "attr": "", "stars": 0, "special": True})
            elif mid_mean >= 140.0:
                unlocked_cnt += 1
                row.append({"state": "unlocked", "card": "", "attr": "", "stars": 0, "special": False})
            else:
                row.append({"state": "locked", "card": "", "attr": "", "stars": 0, "special": False})
        cells.append(row)
    return cells, mechas, unlocked_cnt, unlockable_cnt


def _try_stage1_corebox(arr, ent, t0, ext_hud_rects=None):
    anc = _grid_anchor_fast(arr)
    if anc is None:
        return None
    h, w = arr.shape[:2]
    bx0, by0, bx1, by1 = _map_rect((0.84, 0.90, 0.96, 0.98), anc)
    btn = arr[max(0, by0):min(h, by1):2, max(0, bx0):min(w, bx1):2].astype(np.int16)
    if btn.size == 0:
        return None
    green_ok = float(((btn[:, :, 1] > 170) & (btn[:, :, 1] - btn[:, :, 2] > 65) & (btn[:, :, 0] > 110) & (btn[:, :, 1] > btn[:, :, 0] + 10)).mean())
    if green_ok < 0.16:
        return None
    lx0, ly0, lx1, ly1 = _map_rect((0.03, 0.32, 0.28, 0.86), anc)
    lp_arr = arr[max(0, ly0):min(h, ly1):4, max(0, lx0):min(w, lx1):4]
    lp_mean = float(lp_arr.mean()) if lp_arr.size else 200.0
    # Eliminate [180, 195) dead zone: also check dark/purple shop tab strip above slots
    is_shop = lp_mean < 185.0
    if 175.0 <= lp_mean < 198.0:
        tx0, ty0, tx1, ty1 = _map_rect((0.04, 0.15, 0.28, 0.23), anc)
        hdr_lp = arr[max(0, ty0):min(h, ty1):2, max(0, tx0):min(w, tx1):2].astype(np.int16)
        purple_tab = float(((hdr_lp[:, :, 2] > 130) & (hdr_lp[:, :, 2] - hdr_lp[:, :, 1] > 20)).mean()) if hdr_lp.size else 0.0
        is_shop = purple_tab > 0.15 or lp_mean < 188.0

    hud_r = list(ext_hud_rects or ()) + _hud_rects_px(arr)
    x0, y0, p = anc["x0"], anc["y0"], anc["pitch"]
    sm = _get_shape_mats(ent["card_shapes"])

    b_tiles, b_meta, b_meta_map, occ = [], [], {}, 0
    for r in range(6):
        for c in range(6):
            cx0, cy0 = max(0, int(round(x0 + c * p))), max(0, int(round(y0 + r * p)))
            cx1, cy1 = min(w, int(round(x0 + (c + 1) * p))), min(h, int(round(y0 + (r + 1) * p)))
            rx, ry = (cx0 + cx1) * 0.5 / w, (cy0 + cy1) * 0.5 / h
            if any(a <= rx <= cc and b <= ry <= d for a, b, cc, d in hud_r):
                occ += 1
                continue
            cell = arr[cy0:cy1, cx0:cx1]
            if not cell.size:
                continue
            ch, cw = cell.shape[:2]
            rb = max(3, ch // 10)
            ring = np.concatenate([
                cell[:rb, :].reshape(-1, 3), cell[-rb:, :].reshape(-1, 3),
                cell[:, :rb].reshape(-1, 3), cell[:, -rb:].reshape(-1, 3),
            ]).astype(np.int16)
            pink_f = float(((ring[:, 0] > 175) & (ring[:, 2] > 160) & (ring[:, 0] - ring[:, 1] > 32) & (ring[:, 2] - ring[:, 1] > 22)).mean())
            mid = cell[int(ch * 0.2):int(ch * 0.8), int(cw * 0.2):int(cw * 0.8)]
            mid_mean = float(mid.mean()) if mid.size else 0.0
            mid_std = float(mid.std()) if mid.size else 0.0
            white_f = float(((mid[:, :, 0] > 185) & (mid[:, :, 1] > 185) & (mid[:, :, 2] > 185)).mean()) if mid.size else 0.0
            b_meta_map[(r, c)] = (mid_mean, mid_std, pink_f, white_f)
            b_tiles.append((cell, True))
            b_meta.append((r, c, mid_mean))

    gx0, gy0, gx1, gy1 = _map_rect((0.72, 0.29, 0.97, 0.89), anc)
    rw_int = int(round(anc["rw"]))
    bag_mn = int(rw_int * (0.028 if rw_int < 1600 else 0.032))
    bag_mx = int(rw_int * 0.095)
    bag_rect = _white_tiles(arr, max(0, gx0), max(0, gy0), min(w, gx1), min(h, gy1), bag_mn, bag_mx, hud_r)
    bag_tiles = [(arr[ty0:ty1, tx0:tx1], False) for tx0, ty0, tx1, ty1 in bag_rect]

    shop_rect = [_map_rect((xa, ya, xb, yb), anc) for ya, yb in _SHOP_Y for xa, xb in _SHOP_X] if is_shop else []
    shop_tiles = [(arr[max(0, ty0):min(h, ty1), max(0, tx0):min(w, tx1)], False) for tx0, ty0, tx1, ty1 in shop_rect]

    all_res = _match_tiles_blas(b_tiles + bag_tiles + shop_tiles, sm, strict=False)
    nb, ng = len(b_tiles), len(bag_tiles)
    board_res = {(b_meta[i][0], b_meta[i][1]): all_res[i] for i in range(nb)}
    board_cards = [
        {"name": nm, "attr": at, "stars": 0, "r": b_meta[i][0], "c": b_meta[i][1]}
        for i, (nm, at, _) in enumerate(all_res[:nb]) if nm
    ]
    bag_cards = [{"name": nm, "attr": at, "stars": 1} for nm, at, _ in all_res[nb:nb + ng] if nm]

    cells, mechas, unlocked_cnt, unlockable_cnt = _detect_mechas_and_cells(arr, anc, hud_r, board_res, b_meta_map)
    occ = sum(1 for row in cells for cell in row if cell["state"] == "occluded")

    # V-16: OCR each header ROI independently via ocr_rec_batch (no cross-field concatenation)
    hrois = [(0.364, 0.196, 0.408, 0.244), (0.422, 0.198, 0.534, 0.240), (0.646, 0.198, 0.702, 0.242)]
    if is_shop:
        hrois += [(0.162, 0.168, 0.212, 0.202), (0.174, 0.888, 0.246, 0.922), (0.205, 0.308, 0.223, 0.340)]
    h_crops = []
    for hr in hrois:
        rx0, ry0, rx1, ry1 = _map_rect(hr, anc)
        c_img = arr[max(0, ry0):min(h, ry1), max(0, rx0):min(w, rx1)]
        h_crops.append(c_img if c_img.size else np.zeros((16, 16, 3), np.uint8))

    hk_thumb = np.hstack([cv2.resize(c, (24, 16)) for c in h_crops])
    hk = (is_shop, (cv2.resize(cv2.cvtColor(hk_thumb, cv2.COLOR_RGB2GRAY), (48, 8), interpolation=cv2.INTER_AREA) >> 2).tobytes())
    if hk in _HDR_CACHE:
        h_texts = _HDR_CACHE[hk]
    else:
        h_texts = [strip_cjk_spaces(t) for t, _ in ocr_rec_batch(h_crops)]
        if len(_HDR_CACHE) > 256:
            _HDR_CACHE.clear()
        _HDR_CACHE[hk] = h_texts

    st_txt, bn_txt, uk_txt = h_texts[0], h_texts[1], h_texts[2]
    ms = re.search(r"(\d{1,3})", st_txt)
    stars = int(ms.group(1)) if ms else 0
    if stars > 360 and str(stars).startswith("7"):
        stars = int(str(stars)[1:])
    bn = _fuzzy(bn_txt, ent["core_boxes"], ent["cb_al"], 0.60)
    mk = re.search(r"/\s*(\d{1,2})", uk_txt) or re.search(r"(\d{1,2})", uk_txt)
    uk = int(mk.group(1)) if mk else 0
    if uk > 36:
        uk = 0

    shop_lv = ref_left = cart_cost = total_pt = 0
    items = []
    if is_shop:
        lv_t, pt_t, rf_t = h_texts[3], h_texts[4], h_texts[5]
        ml = re.search(r"(\d)", lv_t)
        shop_lv = int(ml.group(1)) if ml else 0
        mp = re.search(r"(\d+)\s*/\s*(\d{2,5})", pt_t)
        if mp:
            cart_cost, total_pt = int(mp.group(1)), int(mp.group(2))
        mr = re.search(r"(\d)", rf_t)
        ref_left = int(mr.group(1)) if mr else 0

        # V-01 & V-02: Batch OCR bottom card name strip & price strip for every shop slot
        np_crops = []
        for tx0, ty0, tx1, ty1 in shop_rect:
            th = ty1 - ty0
            nc = arr[max(0, ty0 + int(th * 0.72)):min(h, ty1), max(0, tx0):min(w, tx1)]
            pc = arr[max(0, ty1):min(h, ty1 + int(0.032 * anc["rh"])), max(0, tx0):min(w, tx1)]
            np_crops.append(nc if nc.size else np.zeros((12, 12, 3), np.uint8))
            np_crops.append(pc if pc.size else np.zeros((12, 12, 3), np.uint8))
        np_res = ocr_rec_batch(np_crops) if np_crops else []
        strict_shop = _match_tiles_blas(shop_tiles, sm, strict=True) if shop_tiles else []

        for idx, ((tx0, ty0, tx1, ty1), (snm, sat, _)) in enumerate(zip(shop_rect, strict_shop)):
            nt_raw, nsc = np_res[idx * 2]
            pt_raw, _ = np_res[idx * 2 + 1]
            nt_clean = re.sub(r"(?:已有|有|已)+$", "", strip_cjk_spaces(nt_raw))
            nm = _fuzzy(nt_clean, ent["cards"], ent["card_al"], 0.65) if (nt_clean and nsc >= 0.45) else ""
            if not nm and snm:
                nm = snm
            th = ty1 - ty0
            own = arr[max(0, ty0 + int(th * 0.56)):max(1, ty0 + int(th * 0.78)), max(0, tx1 - int((tx1 - tx0) * 0.40)):min(w, tx1)].astype(np.int16)
            gm = (own[:, :, 1] > 140) & (own[:, :, 1] - own[:, :, 0] > 30) & (own[:, :, 1] - own[:, :, 2] > 30)
            is_owned = bool(own.size and float(gm.mean()) > 0.14)
            pt_clean = strip_cjk_spaces(pt_raw).upper()
            is_free = False
            est_price = False
            if "免费" in pt_clean or re.fullmatch(r"0\s*PT", pt_clean):
                pr, is_free = 0, True
            elif (mp_it := re.search(r"(\d{2,4})\s*PT", pt_clean)):
                pr = int(mp_it.group(1))
            else:
                rk = (ent["cards_db"].get(nm) or {}).get("rarity")
                pr = _RARITY_PRICE.get(rk, 120)
                est_price = True
            items.append({
                "name": nm,
                "attr": sat,
                "price": pr,
                "owned": is_owned,
                "est_price": est_price,
                "is_free": is_free,
            })

    has_bn = bool(bn)
    has_uk_hdr = ("可解锁" in uk_txt or "格子" in uk_txt)
    named_shop_items = sum(1 for it in items if it.get("name"))
    has_shop_signal = is_shop and (shop_lv > 0 or total_pt > 0 or named_shop_items >= 2)
    has_board_entities = (len(mechas) > 0 or len(board_cards) >= 2 or len(bag_cards) >= 2)
    if not (has_bn or has_uk_hdr or has_shop_signal or has_board_entities):
        return None

    cb = {
        "core_box_name": bn,
        "stars": stars,
        "unlockable_k": uk,
        "grid_locked_ok": True,
        "cells": cells,
        "mechas": mechas,
        "bag_cards": bag_cards,
        "board_unlocked_cells": unlocked_cnt,
        "board_unlockable_cells": unlockable_cnt,
        "board_fighters": len(mechas),
        "board_total_cards": len(board_cards),
        "board_matched_cards": board_cards,
        "board_unknown_count": 0,
        "hud_occluded_cells": occ,
    }
    sp = {
        "shop_level": shop_lv,
        "refreshes_left": ref_left,
        "cart_cost": cart_cost,
        "total_pt": total_pt,
        "items": items,
        "bag_cards": bag_cards,
        "core_box_name": bn,
        "unlockable_k": uk,
        "stars": stars,
    }
    return {
        "scene": "SHOP_CORE_BOX" if is_shop else "CORE_BOX",
        "story_kind": "",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "top_bar": {"pt": total_pt, "stars": stars, "shop_level": shop_lv, "is_match_day": is_shop},
        "objectives": [],
        "dropped_cards": [],
        "core_box": cb,
        "shop": sp,
        "hovered_tooltip": {},
    }


def _empty_state(scene, sk, tb, obj, dc):
    return {
        "scene": scene, "story_kind": sk, "elapsed_ms": 0.0, "top_bar": tb, "objectives": obj, "dropped_cards": dc,
        "team_board": {
            "captain": "", "members": [], "team_talents": {},
            "captain_buff": {"name": "", "level": 0, "effect": ""},
            "passive_record_score": 0, "passive_challenge_level": 0,
        },
        "team_board_subtab": {"tab": "", "record_score": 0, "challenge_level": 0, "cards": [], "protocols": []},
        "schedule": {
            "character": "", "stress_cur": 0, "stress_next": 0, "stress_bar_est": None, "is_preview": False,
            "will": None, "logic": None, "sense": None, "current_plan": "", "current_plans": [],
            "stream_cap_ui": 0, "scheduled_slots": [], "avatar_talents": [], "sub_mode": "overview",
            "streams": [], "trainings": [], "train_rates": {}, "train_stress": {}, "has_mercenary_opt": False,
        },
        "shop": {
            "shop_level": 0, "refreshes_left": 0, "cart_cost": 0, "total_pt": 0,
            "items": [], "bag_cards": [], "core_box_name": "", "unlockable_k": 0, "stars": 0,
        },
        "card_upgrade": {"shop_level": 0, "limit_level": 0, "pt": 0, "cards": []},
        "core_box": {
            "core_box_name": "", "stars": 0, "unlockable_k": 0, "grid_locked_ok": False,
            "cells": [], "mechas": [], "bag_cards": [], "board_unlocked_cells": 0,
            "board_unlockable_cells": 0, "board_fighters": 0,
        },
        "combat_style": {"character": "", "will": 0, "styles": [], "board_card_attrs": {}},
        "queue_strategy": {
            "round_label": "", "burst_rule": "", "our_strategy": "", "enemy_first_strategy": "",
            "our_rating": 0, "enemy_rating": 0, "used_strategies": [], "slots": [],
            "enemy_members": [], "intel_lines": [],
        },
        "protocol_warehouse": {"is_detail": False, "protocols": []},
        "hovered_tooltip": {},
        "today_itinerary": {"members": []},
        "pre_run_overview": {"record_score": 0, "challenge_level": 0, "protocols": []},
        "protocol_equip": {"used_cap": None, "max_cap": None, "cap_source": "missing", "cards": [], "detail_protocol": {}},
        "pre_run_roster": {"candidates": [], "is_breakthrough": False},
        "pre_run_relay": {"cards": []},
        "base_daily": {"ready_depart": False},
    }


def _parse_top_bar(boxes, ft):
    """V-12: Strictly scope top bar and right status panel fields (with pure-client support)."""
    top_boxes = sorted(
        [b for b in boxes if b["ry"] < 0.22 and not b["clean"].lstrip().startswith(("+", "＋"))],
        key=lambda b: b["rx"],
    )
    top_text = " ".join(b["clean"] for b in top_boxes)
    right_panel = " ".join(b["clean"] for b in sorted([b for b in boxes if b["rx"] >= 0.72 and 0.06 <= b["ry"] <= 0.31], key=lambda b: (round(b["ry"], 2), b["rx"])))

    # PT: only from top bar (never match stream "积分")
    pt = 0
    mp = re.search(r"(\d{2,5})\s*PT", top_text, re.I) or re.search(r"PT\D{0,3}(\d{2,5})", top_text, re.I)
    if mp:
        pt = int(mp.group(1))

    # Fans K: top bar around middle (0.42 <= rx <= 0.58)
    fans_k = 0.0
    mf = re.search(r"(\d+(?:\.\d+)?)\s*[kK万]", top_text)
    if mf:
        fans_k = float(mf.group(1))
    else:
        fb = next((b for b in top_boxes if 0.42 <= b["rx"] <= 0.56 and re.fullmatch(r"\d{1,3}\.\d", b["clean"])), None)
        if fb:
            fans_k = float(fb["clean"])

    # Stars: top bar left-mid (0.34 <= rx <= 0.44)
    stars = 0
    ms = re.search(r"[☆星]\s*(\d{1,3})", top_text)
    if ms:
        stars = int(ms.group(1))
    else:
        sb = next((b for b in top_boxes if 0.34 <= b["rx"] <= 0.42 and re.fullmatch(r"\d{1,3}", b["clean"])), None)
        if sb:
            stars = int(sb["clean"])

    mw = re.search(r"胜点\D{0,3}(\d)\s*/\s*(\d)", right_panel)
    md = re.search(r"剩余养成日\s*(\d{1,2})\s*天", right_panel) or re.search(r"剩\D{0,5}(\d{1,2})\s*天", right_panel)
    mi = re.search(r"情报\D{0,3}(\d{1,2})", right_panel)
    ml = re.search(r"等级\s*(\d)", top_text)
    mu = re.search(r"升级\D{0,3}(\d)\s*/\s*(\d)", right_panel or top_text)
    return {
        "stars": stars,
        "fans_k": fans_k,
        "pt": pt,
        "date": "",
        "stage": "",
        "win_pts": int(mw.group(1)) if mw else 0,
        "win_target": int(mw.group(2)) if mw else 0,
        "days_left": int(md.group(1)) if md else 0,
        "intel": int(mi.group(1)) if mi else 0,
        "is_match_day": "比赛日" in ft,
        "shop_level": int(ml.group(1)) if ml else 0,
        "card_upgrades": {"used": int(mu.group(1)), "max": int(mu.group(2))} if mu else None,
    }


def _parse_objs(arr, boxes, top_bar=None):
    """V-12: Aggregate objective rows in right panel with exact checkmark ROI & numeric cross-check."""
    h, w = arr.shape[:2]
    cand = sorted(
        [b for b in boxes if b["rx"] >= 0.72 and 0.17 <= b["ry"] <= 0.43 and len(b["clean"]) >= 2],
        key=lambda x: (x["ry"], x["rx0"]),
    )
    rows: list[list[dict]] = []
    for b in cand:
        if rows and abs(b["ry"] - rows[-1][0]["ry"]) <= 0.018:
            rows[-1].append(b)
        else:
            rows.append([b])

    out = []
    tb = top_bar or {}
    fans_k = float(tb.get("fans_k") or 0.0)
    stars = int(tb.get("stars") or 0)
    for row in rows:
        row.sort(key=lambda x: x["rx0"])
        txt = _clean("".join(x["clean"] for x in row))
        if len(txt) < 4 or not any(k in txt for k in _OBJ_KWS):
            continue
        # Detect yellow checkmark strictly in the small icon box just left of row[0]
        first = row[0]
        clean_txt = re.sub(r"^[√✓✔■□◼◻•·\-\s]+", "", txt)
        has_glyph = txt.startswith(("√", "✓", "✔"))
        ry0 = max(0, int(h * (first["ry"] - 0.013)))
        ry1 = min(h, int(h * (first["ry"] + 0.013)))
        rx_edge = first["rx0"] + 0.012
        rx0 = max(0, int(w * (first["rx0"] - 0.025)))
        rx1 = min(w, int(w * rx_edge))
        done = has_glyph
        if rx1 > rx0 and ry1 > ry0:
            roi = arr[ry0:ry1, rx0:rx1].astype(np.int16)
            if roi.size:
                ym = (roi[:, :, 0] > 180) & (roi[:, :, 1] > 165) & (roi[:, :, 2] < 110) & (roi[:, :, 1] - roi[:, :, 2] >= 70)
                if int(ym.sum()) >= 8:
                    done = True
        # Numeric cross-check to reject false checkmarks
        mf = re.search(r"(\d+(?:\.\d+)?)\s*[kK]", clean_txt)
        if done and mf and fans_k > 0 and fans_k + 0.05 < float(mf.group(1)):
            done = False
        ms = re.search(r"(\d{1,3})\s*星", clean_txt)
        if done and ms and stars > 0 and stars < int(ms.group(1)):
            done = False
        out.append({"text": clean_txt, "done": done})
    return out


def _ext_subtab(boxes, ft, ent, arr):
    mid = " ".join(b["clean"] for b in boxes if 0.16 <= b["ry"] <= 0.85)
    lv_box = next(
        (b for b in boxes if 0.35 <= b["rx"] <= 0.65 and 0.35 <= b["ry"] <= 0.58 and re.fullmatch(r"L[VWUY]\.?\s*\d{1,2}", b["clean"], re.I)),
        None,
    )
    if "团队信念加成" in ft or "初始粉丝" in mid or sum(1 for k in _REC_EXCLUSIVE_KWS if k in mid) >= 2:
        tab = "record"
    elif "参赛记录总评分" in mid or ("中继空间" in mid and "等级" in mid):
        tab = "relay"
    elif lv_box is not None:
        tab = "level"
    elif (
        "默认协议" in mid
        or "当前携带协议" in mid
        or any(re.search(r"L[VWUY]\.?\s*\d{1,2}", b["clean"], re.I) for b in boxes if 0.45 <= b["ry"] < 0.85)
    ):
        tab = "protocol"
    else:
        tab = "record"
    bt = " ".join(b["clean"] for b in boxes if b["ry"] >= 0.84)
    ms = re.search(r"评分\s*[|｜Il!！]?\s*(\d{3,6})", bt or ft)
    ml = re.search(r"L[VWUY]\.?\s*(\d{1,2})", bt, re.I)
    ps = _norm_rec(int(ms.group(1))) if ms else 0
    pl = int(ml.group(1)) if ml else 0
    res = {
        "tab": tab, "record_score": 0, "challenge_level": 0, "cards": [],
        "protocols": [], "passive_record_score": ps, "passive_challenge_level": pl,
    }
    if tab == "protocol":
        seen = set()
        # V-07: Support both single-box ("LV.21好好吃饭") and split-box ("LV.20" + "“约会”邀请")
        for b in boxes:
            if b["ry"] >= 0.85:
                continue
            m = re.search(r"L[VWUY]\.?\s*(\d{1,3})\s*([^\d\s）)】].*)", b["clean"], re.I)
            if m and (nm := _resolve(m.group(2), ent["protocols"], ratio=0.68)) and nm not in seen:
                seen.add(nm)
                res["protocols"].append({"name": nm, "level": int(m.group(1)), "rarity": "", "effect": ""})
        for lb in boxes:
            if lb["ry"] >= 0.85:
                continue
            mlv = re.fullmatch(r"L[VWUY]\.?\s*(\d{1,3})[）)】]?", lb["clean"], re.I)
            if not mlv:
                continue
            cands = sorted(
                [ob for ob in boxes if ob is not lb and abs(ob["ry"] - lb["ry"]) <= 0.03 and 0.0 < ob["rx"] - lb["rx"] <= 0.22],
                key=lambda x: x["rx"] - lb["rx"],
            )
            for rb in cands:
                nm = _resolve(rb["clean"], ent["protocols"], ratio=0.68)
                if nm and nm not in seen:
                    seen.add(nm)
                    res["protocols"].append({"name": nm, "level": int(mlv.group(1)), "rarity": "", "effect": ""})
                    break
        cap_txt = " ".join(b["clean"] for b in boxes if b["rx"] >= 0.78 and b["ry"] >= 0.85)
        mc = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", cap_txt)
        res["protocol_used_cap"] = int(mc.group(1)) if mc else None
        res["protocol_max_cap"] = int(mc.group(2)) if mc else None
    elif tab == "relay":
        lvs = [b for b in boxes if re.fullmatch(r"等级\s*(\d+)", b["clean"])]
        cbs = [b for b in boxes if 0.18 <= b["rx"] <= 0.82 and 0.62 <= b["ry"] <= 0.76 and re.fullmatch(r"\d{3,6}", b["clean"])]
        seen = set()
        for b in sorted(boxes, key=lambda x: (round(x["ry"], 1), x["rx"])):
            if (
                not (0.18 <= b["rx"] <= 0.82 and 0.35 <= b["ry"] <= 0.78)
                or _norm(b["clean"]).upper() in _RELAY_NOISE
                or re.fullmatch(r"(?:等级\s*\d+|\d+)", b["clean"])
            ):
                continue
            nm = _resolve(b["clean"], ent["cards"], ent["card_al"], 0.72)
            if nm and nm not in seen:
                seen.add(nm)
                nl = min([lb for lb in lvs if abs(lb["rx"] - b["rx"]) < 0.06 and 0.005 <= b["ry"] - lb["ry"] <= 0.08],
                         key=lambda x: b["ry"] - x["ry"], default=None)
                nc = min([cb for cb in cbs if abs(cb["rx"] - b["rx"]) < 0.06 and 0.008 <= cb["ry"] - b["ry"] <= 0.075],
                         key=lambda x: x["ry"] - b["ry"], default=None)
                res["cards"].append({
                    "name": nm,
                    "level": int(re.search(r"(\d+)", nl["clean"]).group(1)) if nl else 0,
                    "cost": int(nc["clean"]) if nc else 0,
                })
        mr = re.search(r"参赛记录总评分\D{0,4}(\d{3,6})\s*/\s*(\d{4,6})", ft)
        rb = _norm_rec(int(mr.group(2))) if mr else ps
        if ps > 0 and mr and mr.group(2).startswith(str(ps)) and len(mr.group(2)) == len(str(ps)) + 1:
            rb = ps
        res.update(relay_used_score=int(mr.group(1)) if mr else 0, relay_budget=rb, passive_record_score=rb)
    elif tab == "record":
        rbs = sorted([b for b in boxes if b["rx"] >= 0.72 and 0.32 <= b["ry"] <= 0.96], key=lambda x: x["ry"])
        mods, rows = {}, 0
        for lb in rbs:
            mk = next((k for k in _REC_KM if k in lb["clean"]), None)
            if not mk:
                continue
            rows += 1
            key, mult = _REC_KM[mk]
            mi = re.search(r"([+\-＋－]?\s*\d+(?:\.\d+)?)\s*%?", lb["clean"].replace(mk, ""))
            vs, vb = (mi.group(1).replace(" ", ""), lb) if mi else ("", None)
            if not vs:
                ns = sorted(
                    [ob for ob in rbs if ob is not lb and abs(ob["ry"] - lb["ry"]) <= 0.025 and ob["rx"] > lb["rx"]
                     and re.search(r"[+\-＋－]?\s*\d+(?:\.\d+)?", ob["clean"])],
                    key=lambda x: x["rx"],
                )
                if ns and (mv := re.search(r"([+\-＋－]?\s*\d+(?:\.\d+)?)", ns[0]["clean"])):
                    vs, vb = mv.group(1).replace(" ", ""), ns[0]
            if vs:
                vs = vs.translate(str.maketrans("＋－", "+-"))
                nv = float(vs)
                if nv > 0 and not vs.startswith(("+", "-")) and vb is not None:
                    ah, aw = arr.shape[:2]
                    sub = arr[
                        max(0, int(ah * (vb["ry0"] - 0.004))):min(ah, int(ah * (vb["ry1"] + 0.004))),
                        max(0, int(aw * (vb["rx0"] - 0.012))):min(aw, int(aw * (vb["rx1"] + 0.006))),
                    ].astype(np.int16)
                    if sub.size and int(((sub[:, :, 0] - sub[:, :, 1]) > 25).sum()) >= max(20, int(((sub[:, :, 1] - sub[:, :, 0]) > 15).sum()) * 2):
                        nv = -nv
                mods[key] = round(nv * mult, 5) if mult != 1.0 else (int(nv) if nv.is_integer() else nv)
        res.update(record_score=ps, record_modifiers=mods, record_mod_rows_found=rows)
    else:
        clv = int(re.search(r"(\d+)", lv_box["clean"]).group(1)) if lv_box else pl
        mc = re.search(r"当前参赛记录评分\D{0,4}(\d{4,6})", ft)
        res.update(challenge_level=clv or pl, passive_record_score=_norm_rec(int(mc.group(1))) if mc else ps)
    return res


def _ext_proto_equip(boxes, ft, ent, arr=None):
    def _cap(txt):
        for m in re.finditer(r"(\d{1,3})\s*/\s*(\d{1,3})(?!\d)", txt):
            g1, mx = m.group(1), int(m.group(2))
            if 1 <= mx <= 199:
                if 0 <= int(g1) <= mx:
                    return int(g1), mx
                if len(g1) >= 2 and 0 <= int(g1[1:]) <= mx:
                    return int(g1[1:]), mx
        return None

    bottom_boxes = sorted([x for x in boxes if x["rx"] > 0.44 and x["ry"] > 0.78], key=lambda x: -x["ry"])
    cp = next((c for b in bottom_boxes if (c := _cap(b["clean"]))), None) or _cap(ft)

    lbs = sorted([b for b in boxes if b["rx"] < 0.45 and b["ry"] >= 0.26], key=lambda x: x["ry"])
    eqb = [b for b in lbs if "已装备" in b["clean"] and b["rx"] < 0.30]
    cns = [b for b in lbs if 0.33 <= b["rx"] < 0.45 and re.fullmatch(r"\d{1,2}", b["clean"])]
    star_boxes = [b for b in lbs if b["rx"] < 0.30 and ("★" in b["clean"] or "☆" in b["clean"])]
    cards, seen = [], set()
    for b in lbs:
        if b["rx"] < 0.32 and not any(k in b["clean"] for k in ("已装备", "容量", "查看所有", "稀有度")) and ("★" not in b["clean"] and "☆" not in b["clean"]):
            nm = _resolve(b["clean"], ent["protocols"], ratio=0.68)
            if nm and nm not in seen:
                seen.add(nm)
                cn = min([o for o in cns if abs(o["ry"] - b["ry"]) <= 0.035], key=lambda o: abs(o["ry"] - b["ry"]), default=None)
                s_near = [sb for sb in star_boxes if 0.0 <= sb["ry"] - b["ry"] <= 0.068]
                s_cnt = sum(sb["clean"].count("★") + sb["clean"].count("☆") for sb in s_near)
                cards.append({
                    "name": nm,
                    "cost": int(cn["clean"]) if cn else 0,
                    "stars": min(5, s_cnt) if 1 <= s_cnt <= 5 else 0,
                    "equipped": any(0.0 < b["ry"] - eb["ry"] < 0.08 for eb in eqb),
                })

    rbs = [b for b in boxes if b["rx"] > 0.44]
    rt = " ".join(b["clean"] for b in rbs)
    bb = [b for b in rbs if b["rx"] > 0.65 and 0.68 <= b["ry"] <= 0.90]
    has_eq_btn = any(any(k in b["clean"] for k in ("已装备", "卸下", "解除")) for b in bb)
    has_uneq_btn = (not has_eq_btn) and any("装备" in b["clean"] for b in bb)
    dp: dict = {}
    for pool in (rbs, boxes):
        if dp:
            break
        for b in pool:
            if (m := re.search(r"L[VWUY]\.?\s*(\d{1,2})\s*(.+)", b["clean"], re.I)) and (nm := _resolve(m.group(2), ent["protocols"], ratio=0.62)):
                dp = {"name": nm, "level": int(m.group(1)), "cost": 0, "stars": 0, "equipped": None}
                break
        if not dp:
            for lb in [x for x in pool if re.fullmatch(r"L[VWUY]\.?\s*(\d{1,2})", x["clean"], re.I)]:
                for rb in sorted([x for x in pool if abs(x["ry"] - lb["ry"]) <= 0.05 and x["rx"] > lb["rx"]], key=lambda x: x["rx"] - lb["rx"]):
                    if (nm := _resolve(rb["clean"], ent["protocols"], ratio=0.62)):
                        dp = {"name": nm, "level": int(re.search(r"(\d+)", lb["clean"]).group(1)), "cost": 0, "stars": 0, "equipped": None}
                        break
                if dp:
                    break
    if dp:
        md = re.search(r"技能容量占用\D{0,4}(\d{1,2})", rt) or re.search(r"技能容量占用\D{0,4}(\d{1,2})", ft)
        card_hit = next((c for c in cards if c["name"] == dp["name"]), None)
        dp["cost"] = int(md.group(1)) if md else (card_hit["cost"] if card_hit else 0)
        if has_eq_btn:
            dp["equipped"] = True
        elif has_uneq_btn:
            dp["equipped"] = False
        elif card_hit is not None:
            dp["equipped"] = bool(card_hit["equipped"])
        dp["stars"] = (card_hit["stars"] if (card_hit and card_hit.get("stars")) else 0)
        if dp["stars"] == 0 and arr is not None and arr.size:
            ah, aw = arr.shape[:2]
            roi = arr[int(ah * 0.15):int(ah * 0.56), int(aw * 0.81):int(aw * 0.89)]
            if roi.size:
                hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
                sm = ((hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 48) & (hsv[:, :, 1] >= 45) & (hsv[:, :, 2] >= 190)).astype(np.uint8)
                n_cc, _, st_cc, _ = cv2.connectedComponentsWithStats(sm, 8)
                cnt = sum(1 for i in range(1, n_cc) if 25 <= st_cc[i, 4] <= 2400 and 0.6 <= st_cc[i, 2] / float(max(1, st_cc[i, 3])) <= 1.6)
                if 1 <= cnt <= 5:
                    dp["stars"] = cnt

    # V-13: NEVER forge 0/16 when cap OCR fails!
    used_cap, max_cap, cap_source = None, None, "missing"
    if cp is not None:
        used_cap, max_cap, cap_source = cp[0], cp[1], "ocr"
    else:
        eq_sum = sum(c["cost"] for c in cards if c["equipped"])
        for b in bottom_boxes:
            mf = re.fullmatch(r"\d?(\d{1,2})\s*/\s*1", b["clean"])
            if mf:
                val = int(mf.group(1))
                if eq_sum > 0 and val == eq_sum:
                    used_cap, max_cap, cap_source = val, None, "ocr_fuzzy"
                break
    return {
        "used_cap": used_cap,
        "max_cap": max_cap,
        "cap_source": cap_source,
        "cards": cards,
        "detail_protocol": dp,
    }


def _classify_req_icon(ic_rgb):
    """Polarity-invariant geometric classifier for stream requirement icons."""
    if ic_rgb.size == 0 or min(ic_rgb.shape[:2]) < 8:
        return ""
    hsv = cv2.cvtColor(ic_rgb, cv2.COLOR_RGB2HSV)
    hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    area = ic_rgb.shape[0] * ic_rgb.shape[1]
    # Met circle is strictly white (low S, high V) or yellow-green (H 22..50, high V) - never purple card bg!
    met_bg = ((sat < 45) & (val > 195)) | ((hue >= 22) & (hue <= 52) & (sat >= 90) & (val > 165))
    if float(met_bg.mean()) > 0.22 and int((val < 115).sum()) > max(18, int(area * 0.04)):
        fg = val < 115
        # Fill the met circle contour (keeps dark interior icons while excluding outer drop-shadow rim)
        cnts, _ = cv2.findContours(met_bg.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cnts:
            inner = np.zeros(met_bg.shape, np.uint8)
            cv2.drawContours(inner, [max(cnts, key=cv2.contourArea)], -1, 1, thickness=-1)
            inner = cv2.erode(inner, np.ones((3, 3), np.uint8)) > 0
            fg = fg & inner
    else:
        fg = (val > 195) & (sat < 55)
    # Remove isolated 1px noise rows/cols before bounding box
    if int(fg.sum()) < max(15, int(area * 0.03)):
        return ""
    row_ok = np.flatnonzero(fg.sum(axis=1) >= 2)
    col_ok = np.flatnonzero(fg.sum(axis=0) >= 2)
    if row_ok.size < 4 or col_ok.size < 4:
        return ""
    crop = fg[row_ok[0]:row_ok[-1] + 1, col_ok[0]:col_ok[-1] + 1]
    bh, bw = crop.shape
    if bh < 4 or bw < 4:
        return ""
    ar = bh / float(bw)
    v_top = float(crop[:max(1, bh // 3)].mean())
    v_bot = float(crop[2 * bh // 3:].mean())
    h_lft = float(crop[:, :max(1, bw // 3)].mean())
    h_ctr = float(crop[:, max(1, bw // 3):max(2, 2 * bw // 3)].mean())
    h_rgt = float(crop[:, 2 * bw // 3:].mean())
    if ar <= 0.72:
        return "game"
    if ar >= 1.32:
        return "sing"
    if h_ctr < min(h_lft, h_rgt) - 0.12 and v_top > v_bot + 0.12:
        return "talk"
    if h_ctr >= max(h_lft, h_rgt) - 0.02:
        return "dance"
    return ""


def _parse_stream_reqs(arr, rb, band):
    """V-05: Per-slot icon classification + per-slot OCR + red-digit check for stream requirements."""
    h, w = arr.shape[:2]
    reqs: dict[str, list[int]] = {}
    unmet_count = 0
    sy0 = max(0, int(h * (rb["ry0"] - 0.005)))
    sy1 = min(h, int(h * (rb["ry1"] + 0.005)))
    if sy1 - sy0 < 8:
        return reqs, unmet_count

    # Fixed 16:9-relative stride for the up to 4 requirement slots after "直播要求："
    base_x = max(0.620, rb["rx0"] + 0.049) * w + 0.004 * w
    stride = 0.036 * w
    ic_w = 0.017 * w
    tx_w = 0.020 * w
    slot_crops = []
    slot_meta = []
    for idx in range(4):
        sx0 = int(round(base_x + idx * stride))
        sx1 = int(round(sx0 + ic_w))
        tx1 = min(w, int(round(sx1 + tx_w)))
        if sx1 >= w or tx1 - sx1 < 8 or sx1 > int(0.785 * w):
            break
        ic = arr[sy0:sy1, sx0:sx1]
        tx = arr[sy0:sy1, sx1:tx1]
        key = _classify_req_icon(ic)
        ta = tx.astype(np.int16)
        red_px = int(((ta[:, :, 0] > 175) & (ta[:, :, 0] - ta[:, :, 1] > 55) & (ta[:, :, 0] - ta[:, :, 2] > 55)).sum())
        if not key and red_px < 10:
            continue
        up = cv2.resize(tx, (tx.shape[1] * 2, tx.shape[0] * 2), interpolation=cv2.INTER_CUBIC)
        slot_crops.append(up)
        slot_meta.append((key, red_px))

    if slot_crops:
        ocr_res = ocr_rec_batch(slot_crops)
        for (key, red_px), (raw_t, _sc) in zip(slot_meta, ocr_res):
            m_pair = re.search(r"(\d)\s*/\s*(\d)", strip_cjk_spaces(raw_t))
            is_red = red_px >= 10
            if m_pair:
                cv_val, tv_val = int(m_pair.group(1)), int(m_pair.group(2))
                if cv_val < tv_val or is_red:
                    unmet_count += 1
                if key:
                    reqs[key] = [cv_val, tv_val]
            elif is_red:
                unmet_count += 1

    # Full-row fallback for red-pixel unmet check if stride missed
    if unmet_count == 0:
        x0 = max(0, int(w * max(0.620, rb["rx0"] + 0.049)))
        x1 = min(w, int(w * min(0.785, rb["rx0"] + 0.205)))
        if x1 > x0:
            r_arr = arr[sy0:sy1, x0:x1].astype(np.int16)
            red_total = int(((r_arr[:, :, 0] > 180) & (r_arr[:, :, 0] - r_arr[:, :, 1] > 60) & (r_arr[:, :, 0] - r_arr[:, :, 2] > 60)).sum())
            if red_total >= 12:
                unmet_count = max(1, red_total // 35)
    return reqs, unmet_count


def _parse_stream_bonuses(band):
    """Parse 参与者/主持人 属性加成 from stream card boxes."""
    common = [0, 0, 0]
    host = [0, 0, 0]
    for idx, b in enumerate(band):
        cl = b["clean"]
        m_both = re.search(r"(参与者|主持(?:人)?)(意志|逻辑|感知)\s*[+＋]?\s*(\d{1,3})", cl)
        if m_both:
            target = common if m_both.group(1) == "参与者" else host
            target[_STAT_IDX[m_both.group(2)]] += int(m_both.group(3))
            continue
        m_lbl = re.search(r"(参与者|主持(?:人)?)(意志|逻辑|感知)", cl)
        if m_lbl:
            target = common if m_lbl.group(1) == "参与者" else host
            si = _STAT_IDX[m_lbl.group(2)]
            nxt = sorted(
                [ob for ob in band if ob is not b and abs(ob["ry"] - b["ry"]) <= 0.02 and 0.0 < ob["rx"] - b["rx"] <= 0.08],
                key=lambda x: x["rx"] - b["rx"],
            )
            for nb in nxt:
                mv = re.fullmatch(r"[+＋]?\s*(\d{1,3})", nb["clean"])
                if mv:
                    target[si] += int(mv.group(1))
                    break
    return common, host


def _ext_schedule(boxes, ft, ent, arr):
    h, w = arr.shape[:2]
    sb = next((b for b in boxes if b["rx"] < 0.35 and 0.16 <= b["ry"] <= 0.38 and re.search(r"\d{1,3}\s*/\s*100", b["clean"])), None)
    row_t = " ".join(b["clean"] for b in sorted([x for x in boxes if x["rx"] < 0.35 and sb and abs(x["ry"] - sb["ry"]) <= 0.025], key=lambda x: x["rx"]))
    sm = [int(m.group(1)) for m in re.finditer(r"(\d{1,3})\s*/\s*100", row_t or ft) if 0 <= int(m.group(1)) <= 100]
    if len(sm) >= 2:
        sc, sn = sm[0], sm[1]
    elif sm and re.search(r"[>》〉→›»]\s*\d{1,3}\s*/\s*100", row_t):
        sc, sn = 0, sm[0]
    elif sm:
        sc, sn = sm[0], sm[0]
    else:
        sc, sn = 0, 0
    is_pv = (sn != sc) or bool(re.search(r"[>》〉→›»]", row_t))
    cnm = ""
    nc = [
        (n, b) for b in boxes
        if b["rx"] < 0.35 and 0.08 <= b["ry"] <= 0.32 and "/100" not in b["clean"]
        and (n := _fuzzy(b["clean"], ent["characters"], ent["char_al"], 0.62))
    ]
    if nc:
        cnm = min(nc, key=lambda x: abs(sb["ry"] - x[1]["ry"]) if sb else x[1]["ry"])[0]
    elif sb is not None:
        crop = arr[max(0, int(h * (sb["ry0"] - 0.072))):max(2, int(h * (sb["ry0"] - 0.002))), max(0, int(w * 0.008)):min(w, int(w * 0.22))]
        if min(crop.shape[:2]) > 8:
            ck = ("sch_nm", (cv2.resize(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), (24, 12)) >> 3).tobytes())
            if ck not in _HDR_CACHE:
                t_nm = _fuzzy(ocr_rec_line(crop)[0], ent["characters"], ent["char_al"], 0.58)
                if not t_nm and crop.mean() > 165:
                    g = np.clip((cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32) - 210.0) * 5.0 + 128.0, 0, 255).astype(np.uint8)
                    t_nm = _fuzzy(ocr_rec_line(cv2.cvtColor(g, cv2.COLOR_GRAY2RGB))[0], ent["characters"], ent["char_al"], 0.55)
                if len(_HDR_CACHE) > 256:
                    _HDR_CACHE.clear()
                _HDR_CACHE[ck] = t_nm
            cnm = _HDR_CACHE[ck]

    # V-10: Confidence gate + tight ROI reread excluding green "+XX" bonus badge below
    def _lstat(lbl):
        lb = next((b for b in boxes if b["rx"] < 0.30 and 0.45 <= b["ry"] <= 0.66 and lbl in b["clean"]), None)
        if not lb:
            return None
        ns = sorted(
            [b for b in boxes if abs(b["rx"] - lb["rx"]) < 0.04 and 0.005 < b["ry"] - lb["ry"] < 0.055 and re.fullmatch(r"\d{1,4}", b["clean"])],
            key=lambda b: b["ry"],
        )
        if ns:
            cand = ns[0]
            val = int(cand["clean"])
            box_h = cand["ry1"] - cand["ry0"]
            if cand["score"] >= 0.85 and 1 <= val <= 999 and box_h <= 0.040:
                return val
        # Dedicated tight crop right below label, excluding the green +XX row
        ry0 = max(0, int(h * (lb["ry1"] - 0.002)))
        ry1 = min(h, int(h * (lb["ry1"] + 0.025)))
        rx0 = max(0, int(w * (lb["rx"] - 0.026)))
        rx1 = min(w, int(w * (lb["rx"] + 0.026)))
        if ry1 - ry0 >= 6 and rx1 - rx0 >= 12:
            crop = arr[ry0:ry1, rx0:rx1]
            t_re, sc_re = ocr_rec_line(cv2.resize(crop, (crop.shape[1] * 2, crop.shape[0] * 2), interpolation=cv2.INTER_CUBIC))
            m_re = re.fullmatch(r"(\d{1,3})", t_re)
            if m_re and sc_re >= 0.58:
                val = int(m_re.group(1))
                if 1 <= val <= 999:
                    return val
        return None

    cap_re = r"直播[^\d≤<＜≦=]{0,4}\d?\s*[≤<＜≦=]\s*([1-4])"
    mc = re.search(cap_re, " ".join(b["clean"] for b in boxes if b["rx"] > 0.72 and 0.45 <= b["ry"] <= 0.72)) or re.search(cap_re, ft)
    plans = []
    ph = next((b for b in boxes if b["rx"] < 0.25 and 0.55 <= b["ry"] <= 0.80 and "今日安排" in b["clean"]), None)
    if ph:
        for pc in sorted([b for b in boxes if b["rx"] < 0.26 and 0.015 < b["ry"] - ph["ry"] < 0.095], key=lambda x: x["rx"]):
            hp = "休息" if "休息" in pc["clean"] else (
                _resolve(pc["clean"], _TR_NAMES, ent["tr_al"], 0.72) or _resolve(pc["clean"], ent["streams"], ent["st_al"], 0.68)
            )
            if hp and hp not in plans:
                plans.append(hp)

    # V-04: Allow leading '+' on training rate increments & extract stress delta from header
    tr_rates, tr_stress = {}, {}
    hdrs = sorted([(b["ry"], t, b) for t in _TR_NAMES if (b := next((x for x in boxes if 0.45 <= x["rx"] <= 0.85 and t in x["clean"]), None))])
    for i, (hy, tn, hb) in enumerate(hdrs):
        ms_tr = re.search(r"[+＋]\s*(\d{1,2})", hb["clean"])
        if ms_tr:
            tr_stress[tn] = int(ms_tr.group(1))
        ye = hdrs[i + 1][0] - 0.01 if i + 1 < len(hdrs) else 0.99
        row_nums = []
        for x in boxes:
            if 0.52 <= x["rx"] <= 0.80 and hy + 0.025 < x["ry"] < ye:
                m_num = re.fullmatch(r"[+＋]?\s*(\d{1,3})", x["clean"])
                if m_num:
                    row_nums.append((x["ry"], x["rx"], int(m_num.group(1))))
        if len(row_nums) >= 3:
            # Take the first row of 3 values strictly ordered left->right (意志/逻辑/感知)
            row_nums.sort(key=lambda t: t[0])
            base_y = row_nums[0][0]
            same_row = sorted([t for t in row_nums if abs(t[0] - base_y) <= 0.035], key=lambda t: t[1])
            if len(same_row) >= 3:
                tr_rates[tn] = [t[2] for t in same_row[:3]]

    # V-05: Full stream card parsing (pt < 200, stress, card, reqs, unmet_count, warning, bonuses, hot/feiran)
    global_warn = any("无法获得奖励" in b["clean"] for b in boxes if b["rx"] > 0.72)
    streams = []
    for rb in sorted([b for b in boxes if 0.50 <= b["rx"] <= 0.80 and "直播要求" in b["clean"]], key=lambda x: x["ry"]):
        tc = sorted(
            [b for b in boxes if rb["rx0"] - 0.02 <= b["rx"] <= rb["rx0"] + 0.24 and 0.015 < rb["ry"] - b["ry"] < 0.085],
            key=lambda x: rb["ry"] - x["ry"],
        )
        if not tc:
            continue
        raw_title = tc[0]["clean"]
        ms_st = re.search(r"[+＋]\s*(\d{1,2})\s*$", raw_title)
        s_stress = int(ms_st.group(1)) if ms_st else 0
        title_clean = re.sub(r"(?:[+＋]\s*\d+|[+＋★☆✨🔥])", "", raw_title)
        title = _resolve(title_clean, ent["streams"], ent["st_al"], 0.60)
        if not title:
            continue
        band = [b for b in boxes if rb["rx0"] - 0.02 <= b["rx"] <= min(0.84, rb["rx0"] + 0.26) and rb["ry"] <= b["ry"] <= rb["ry"] + 0.16]
        fans = pt = 0
        # Pair explicit "粉丝"/"积分" labels first
        for b in band:
            if "粉丝" in b["clean"]:
                nxt = sorted([ob for ob in band if ob is not b and abs(ob["ry"] - b["ry"]) <= 0.02 and 0 < ob["rx"] - b["rx"] <= 0.10], key=lambda x: x["rx"])
                for nb in nxt:
                    ds = re.sub(r"\D", "", nb["clean"])
                    if ds and int(ds) >= 100:
                        fans = int(ds)
                        break
            if "积分" in b["clean"]:
                nxt = sorted([ob for ob in band if ob is not b and abs(ob["ry"] - b["ry"]) <= 0.02 and 0 < ob["rx"] - b["rx"] <= 0.10], key=lambda x: x["rx"])
                for nb in nxt:
                    ds = re.sub(r"\D", "", nb["clean"])
                    if ds and 10 <= int(ds) < 1500:
                        pt = int(ds)
                        break
        # Fallback for unlabeled +N
        if not fans or not pt:
            for cb in band:
                if cb["clean"].startswith(("+", "＋")) and (ds := re.sub(r"\D", "", cb["clean"])):
                    v = int(ds)
                    if v >= 1000 and not fans:
                        fans = v
                    elif 50 <= v < 1000 and not pt:
                        pt = v
        # Dropped card name inside card band
        card = ""
        for cb in band:
            if any(skip_w in cb["clean"] for skip_w in ("粉丝", "积分", "参与", "主持", "直播要求", "无法获得", "火爆", "斐然")):
                continue
            cand_c = _fuzzy(cb["clean"], ent["cards"], ent["card_al"], 0.68)
            if cand_c:
                card = cand_c
                break
        common_b, host_b = _parse_stream_bonuses(band)
        reqs, unmet_cnt = _parse_stream_reqs(arr, rb, band)
        reward_warn = any("无法获得奖励" in b["clean"] for b in band) or (global_warn and unmet_cnt > 0)
        streams.append({
            "title": title,
            "stress": s_stress,
            "fans": fans,
            "pt": pt,
            "card": card,
            "reqs": reqs,
            "unmet_count": unmet_cnt,
            "reward_warning": reward_warn,
            "common_bonus": common_b,
            "host_bonus": host_b,
            "is_hot": any("火爆" in b["clean"] for b in band),
            "is_feiran": any("斐然" in b["clean"] for b in band),
        })

    return {
        "character": cnm,
        "stress_cur": sc,
        "stress_next": sn,
        "stress_bar_est": None,
        "is_preview": is_pv,
        "will": _lstat("意志"),
        "logic": _lstat("逻辑"),
        "sense": _lstat("感知"),
        "current_plan": plans[0] if plans else "",
        "current_plans": plans,
        "stream_cap_ui": int(mc.group(1)) if mc else 0,
        "scheduled_slots": [],
        "avatar_talents": [],
        "sub_mode": "train" if tr_rates else ("stream" if streams else "overview"),
        "streams": streams,
        "trainings": list(tr_rates.keys()),
        "train_rates": tr_rates,
        "train_stress": tr_stress,
        "has_mercenary_opt": False,
    }


def _read_card_talents_4d(strip_rgb):
    """Read 4 talent badge digits (歌/舞/游/杂) from yellow-green circles strip."""
    if strip_rgb is None or strip_rgb.size == 0 or min(strip_rgb.shape[:2]) < 16:
        return {}
    sh, sw = strip_rgb.shape[:2]
    thsv = cv2.cvtColor(strip_rgb, cv2.COLOR_RGB2HSV)
    cmask = ((thsv[:, :, 0] >= 24) & (thsv[:, :, 0] <= 48) & (thsv[:, :, 1] >= 120) & (thsv[:, :, 2] >= 165)).astype(np.uint8)
    cmask_c = cv2.morphologyEx(cmask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    nc, _, st, _ = cv2.connectedComponentsWithStats(cmask_c, 8)
    circs = sorted(
        [(int(st[i, 0]), int(st[i, 1]), int(st[i, 2]), int(st[i, 3])) for i in range(1, nc) if st[i, 2] >= sh * 0.25 and st[i, 3] >= sh * 0.25],
        key=lambda t: t[0],
    )
    if len(circs) < 4:
        return {}
    circs = circs[:4]
    patches = []
    for bx, by, bw, bh in circs:
        y0, y1 = max(0, int(by + bh * 0.36)), min(sh, int(by + bh * 1.15))
        x0, x1 = max(0, int(bx + bw * 0.66)), min(sw, int(bx + bw * 1.28))
        if y1 <= y0 + 4 or x1 <= x0 + 4:
            return {}
        glyph = (thsv[y0:y1, x0:x1, 2] < 120).astype(np.uint8)
        ng, lbl, gst, _ = cv2.connectedComponentsWithStats(glyph, 8)
        clean = np.zeros_like(glyph)
        gw, gh = glyph.shape[1], glyph.shape[0]
        for gi in range(1, ng):
            gx, gy, gbw, gbh, ga = gst[gi]
            if ga >= 4 and (gx + gbw) >= gw * 0.42 and gbh >= gh * 0.32:
                clean[lbl == gi] = 255
        canv = np.full((gh + 12, gw + 14, 3), 255, np.uint8)
        canv[6:6 + gh, 7:7 + gw][clean > 0] = (0, 0, 0)
        patches.append(cv2.resize(canv, (36, 44), interpolation=cv2.INTER_CUBIC))
    joined = np.hstack(patches)
    txt, sc = ocr_rec_line(joined)
    digs = re.sub(r"\D", "", txt or "")
    if len(digs) != 4 or sc < 0.50:
        res_each = ocr_rec_batch(patches)
        digs = "".join(re.sub(r"\D", "", t or "")[:1] for t, _ in res_each)
    if len(digs) != 4:
        return {}
    vals = [int(ch) for ch in digs]
    if all(0 <= v <= 4 for v in vals) and 2 <= sum(vals) <= 7:
        return {"歌": vals[0], "舞": vals[1], "游": vals[2], "杂": vals[3]}
    return {}


def _infer_stars_from_stats(nm, will, logic, sense, talents, ent):
    if will is not None and logic is not None and sense is not None:
        sis = ((ent.get("chars_db") or {}).get(nm) or {}).get("star_initial_stats") or {}
        for sk, sv in sis.items():
            if isinstance(sv, dict) and sv.get("will") == will and sv.get("logic") == logic and sv.get("sense") == sense:
                if str(sk).isdigit() and 1 <= int(sk) <= 5:
                    return int(sk)
    if talents and all(k in talents for k in ("歌", "舞", "游", "杂")):
        tot = sum(int(talents[k]) for k in ("歌", "舞", "游", "杂"))
        if 2 <= tot <= 6:
            return tot - 1
    return 0


def _ext_team_board(boxes, ent, arr=None):
    """V-08 + v1.1.9: Bottom-bar passive LV/score + 4-column member stats/affection/4D talents/stars."""
    bt = " ".join(b["clean"] for b in boxes if b["ry"] >= 0.84)
    ms = re.search(r"评分\s*[|｜Il!！]?\s*(\d{3,6})", bt)
    ml = re.search(r"L[VWUY]\.?\s*(\d{1,2})", bt, re.I)

    name_boxes = []
    seen_m = set()
    for b in sorted([x for x in boxes if x["rx"] < 0.78 and 0.55 <= x["ry"] <= 0.72], key=lambda x: x["rx"]):
        if "队长" in b["clean"]:
            continue
        nm = _fuzzy(b["clean"], ent["characters"], ent["char_al"], 0.68)
        if nm and nm not in seen_m:
            seen_m.add(nm)
            name_boxes.append((nm, b))
    name_boxes = name_boxes[:4]

    cap_badges = [b for b in boxes if b["rx"] < 0.78 and 0.52 <= b["ry"] <= 0.66 and "队长" in b["clean"]]
    aff_boxes = []
    for b in boxes:
        if b["rx"] < 0.78 and 0.10 <= b["ry"] <= 0.36 and len(b["clean"]) <= 5:
            m_st = re.search(r"(\d{1,3})$", b["clean"])
            if m_st and 0 <= int(m_st.group(1)) <= 100:
                aff_boxes.append((b, int(m_st.group(1))))
    stat_lbls = [b for b in boxes if b["rx"] < 0.78 and 0.66 <= b["ry"] <= 0.85 and any(k in b["clean"] for k in _STAT_IDX)]
    stat_nums = [b for b in boxes if b["rx"] < 0.78 and 0.66 <= b["ry"] <= 0.85 and re.fullmatch(r"\d{1,4}", b["clean"])]

    mems = []
    team_t = {"歌": 0, "舞": 0, "游": 0, "杂": 0}
    has_all_t = True
    for idx, (nm, nb) in enumerate(name_boxes):
        x_lo = (name_boxes[idx - 1][1]["rx"] + nb["rx"]) * 0.5 if idx > 0 else 0.0
        x_hi = (nb["rx"] + name_boxes[idx + 1][1]["rx"]) * 0.5 if idx + 1 < len(name_boxes) else 0.76
        if idx > 0:
            x_lo = min(x_lo, nb["rx0"] - 0.02)
        if idx + 1 < len(name_boxes):
            x_hi = max(x_hi, nb["rx1"] + 0.04)
        col_stats = {"will": None, "logic": None, "sense": None}
        kmap = {"意志": "will", "逻辑": "logic", "感知": "sense"}
        for lb in stat_lbls:
            if not (x_lo <= lb["rx"] <= x_hi):
                continue
            sk = next((kmap[k] for k in _STAT_IDX if k in lb["clean"]), None)
            if not sk:
                continue
            cands = sorted(
                [o for o in stat_nums if abs(o["ry"] - lb["ry"]) <= 0.018 and 0.02 < o["rx"] - lb["rx"] <= 0.14],
                key=lambda o: o["rx"] - lb["rx"],
            )
            if cands:
                col_stats[sk] = int(cands[0]["clean"])
        # Top-left pink heart icon is Affection (好感度), NOT Stress!
        af_cands = sorted(
            [pair for pair in aff_boxes if x_lo <= pair[0]["rx"] <= x_hi],
            key=lambda pair: abs(pair[0]["rx"] - nb["rx"]),
        )
        aff_val = af_cands[0][1] if af_cands else None
        is_cap = any(x_lo <= cb["rx"] <= x_hi for cb in cap_badges)
        tl = {}
        if arr is not None and arr.size:
            ah, aw = arr.shape[:2]
            tx0 = max(0, int(aw * max(x_lo, nb["rx0"] - 0.01)))
            tx1 = min(aw, int(aw * min(x_hi, nb["rx0"] + 0.165)))
            ty0 = max(0, int(ah * (nb["ry1"] + 0.002)))
            ty1 = min(ah, int(ah * (nb["ry1"] + 0.062)))
            tl = _read_card_talents_4d(arr[ty0:ty1, tx0:tx1])
        if tl:
            for k in ("歌", "舞", "游", "杂"):
                team_t[k] += tl[k]
        else:
            has_all_t = False
        stars_val = _infer_stars_from_stats(nm, None, None, None, tl, ent)
        mems.append({
            "name": nm,
            "will": col_stats["will"],
            "logic": col_stats["logic"],
            "sense": col_stats["sense"],
            "stress": None,
            "affection": aff_val,
            "stars": stars_val,
            "is_captain": is_cap,
            "talents": tl,
        })

    if mems and not any(m["is_captain"] for m in mems):
        mems[0]["is_captain"] = True
    captain = next((m["name"] for m in mems if m["is_captain"]), mems[0]["name"] if mems else "")

    r_boxes = sorted([b for b in boxes if b["rx"] >= 0.78 and 0.40 <= b["ry"] <= 0.72], key=lambda x: x["ry"])
    cb_name, cb_lv, cb_eff = "", 0, []
    for rb in r_boxes:
        mlv = re.search(r"(.+?)\s*L[VWUY]\.?\s*(\d{1,2})", rb["clean"], re.I)
        if mlv and not cb_name:
            cb_name = re.sub(r"队长$", "", mlv.group(1)).strip()
            cb_lv = int(mlv.group(2))
        elif cb_name and not any(k in rb["clean"] for k in ("养成状态加成",)):
            cb_eff.append(rb["clean"])

    return {
        "captain": captain,
        "members": mems,
        "team_talents": team_t if (mems and has_all_t) else {},
        "captain_buff": {"name": cb_name, "level": cb_lv, "effect": "".join(cb_eff)},
        "passive_record_score": _norm_rec(int(ms.group(1))) if ms else 0,
        "passive_challenge_level": int(ml.group(1)) if ml else 0,
    }


def _ext_pre_run_roster(boxes, ft, ent, arr):
    """Extract characters, lock state, selection, affection, 4D talents, initial stats & stars."""
    h, w = arr.shape[:2] if arr is not None and arr.size else (0, 0)
    raw_names = []
    seen = set()
    for b in sorted([x for x in boxes if 0.48 <= x["ry"] <= 0.64 and x["ry"] < 0.80], key=lambda x: x["rx"]):
        cl = b["clean"].strip()
        if any(k in cl for k in ("待解锁", "查看详情", "意志", "逻辑", "感知", "选手")):
            continue
        nm = next((c for c in ent["characters"] if len(cl) >= 3 and c.startswith(cl[:4]) and c not in seen), "")
        if not nm:
            nm = _fuzzy(cl, ent["characters"], ent["char_al"], 0.62)
        if nm and nm not in seen:
            seen.add(nm)
            raw_names.append((nm, b))
    aff_boxes = [b for b in boxes if 0.12 <= b["ry"] <= 0.22 and re.fullmatch(r"\d{1,2}", b["clean"])]
    lock_boxes = [b for b in boxes if "待解锁" in b["clean"] and b["ry"] < 0.56]
    stat_lbls = [b for b in boxes if 0.64 <= b["ry"] <= 0.77 and any(k in b["clean"] for k in _STAT_IDX)]
    stat_nums = [b for b in boxes if 0.64 <= b["ry"] <= 0.77 and re.fullmatch(r"\d{1,4}", b["clean"])]

    cands, selected = [], []
    kmap = {"意志": "will", "逻辑": "logic", "感知": "sense"}
    for idx, (nm, nb) in enumerate(raw_names):
        x_lo = (raw_names[idx - 1][1]["rx"] + nb["rx"]) * 0.5 if idx > 0 else 0.0
        x_hi = (nb["rx"] + raw_names[idx + 1][1]["rx"]) * 0.5 if idx + 1 < len(raw_names) else 1.0
        if idx > 0:
            x_lo = max(x_lo, nb["rx0"] - 0.025)
        if idx + 1 < len(raw_names):
            x_hi = min(x_hi, nb["rx0"] + 0.155)
        is_locked = any(x_lo <= lb["rx"] <= x_hi for lb in lock_boxes)
        is_sel = False
        if not is_locked and h and w:
            sx0, sx1 = max(0, int(w * (x_lo + 0.015))), min(w, int(w * (x_hi - 0.015)))
            sy0, sy1 = max(0, int(h * 0.112)), min(h, int(h * 0.136))
            if sx1 > sx0 + 10 and sy1 > sy0 + 4:
                st_arr = arr[sy0:sy1, sx0:sx1].astype(np.int16)
                yg = float(((st_arr[:, :, 0] > 185) & (st_arr[:, :, 1] > 215) & (st_arr[:, :, 2] < 135)).mean())
                is_sel = yg >= 0.25
        af_hit = min([ab for ab in aff_boxes if x_lo <= ab["rx"] <= x_hi], key=lambda ab: abs(ab["rx"] - nb["rx"]), default=None)
        aff = int(af_hit["clean"]) if af_hit else None
        col_stats = {"will": None, "logic": None, "sense": None}
        for lb in stat_lbls:
            if not (x_lo <= lb["rx"] <= x_hi):
                continue
            sk = next((kmap[k] for k in _STAT_IDX if k in lb["clean"]), None)
            if not sk:
                continue
            nc = sorted([o for o in stat_nums if abs(o["ry"] - lb["ry"]) <= 0.018 and 0.015 < o["rx"] - lb["rx"] <= 0.135], key=lambda o: o["rx"] - lb["rx"])
            if nc:
                col_stats[sk] = int(nc[0]["clean"])
        tl = {}
        if not is_locked and h and w:
            tx0 = max(0, int(w * max(x_lo, nb["rx0"] - 0.01)))
            tx1 = min(w, int(w * min(x_hi, nb["rx0"] + 0.15)))
            ty0 = max(0, int(h * (nb["ry1"] + 0.004)))
            ty1 = min(h, int(h * (nb["ry1"] + 0.062)))
            tl = _read_card_talents_4d(arr[ty0:ty1, tx0:tx1])
        stars_v = _infer_stars_from_stats(nm, col_stats["will"], col_stats["logic"], col_stats["sense"], tl, ent)
        entry = {
            "name": nm,
            "locked": is_locked,
            "selected": is_sel,
            "affection": aff,
            "stars": stars_v,
            "talents": tl,
            "will": col_stats["will"],
            "logic": col_stats["logic"],
            "sense": col_stats["sense"],
        }
        cands.append(entry)
        if is_sel:
            selected.append(nm)
    return {
        "candidates": [c["name"] for c in cands],
        "candidate_details": cands,
        "selected_members": selected[:4],
        "captain": selected[0] if selected else "",
        "is_breakthrough": "突破预览" in ft,
    }


def _ext_pre_run_relay(boxes, ft, ent, arr):
    """Extract active relay pack cards (levels, costs, selection) and budget/slot cap."""
    h, w = arr.shape[:2] if arr is not None and arr.size else (0, 0)
    lvs = [b for b in boxes if 0.22 <= b["rx"] <= 0.78 and 0.44 <= b["ry"] <= 0.56 and re.fullmatch(r"等级\s*(\d+)", b["clean"])]
    cbs = [b for b in boxes if 0.22 <= b["rx"] <= 0.78 and 0.52 <= b["ry"] <= 0.66 and re.fullmatch(r"\d{3,6}", b["clean"])]
    cards, seen = [], set()
    for b in sorted(boxes, key=lambda x: x["rx"]):
        if not (0.22 <= b["rx"] <= 0.78 and 0.48 <= b["ry"] <= 0.58):
            continue
        if re.fullmatch(r"(?:等级\s*\d+|\d+)", b["clean"]) or _norm(b["clean"]).upper() in _RELAY_NOISE:
            continue
        nm = _resolve(b["clean"], ent["cards"], ent["card_al"], 0.70)
        if not nm or nm in seen:
            continue
        seen.add(nm)
        nl = min([lb for lb in lvs if abs(lb["rx"] - b["rx"]) < 0.055], key=lambda x: abs(x["rx"] - b["rx"]), default=None)
        nc = min([cb for cb in cbs if abs(cb["rx"] - b["rx"]) < 0.055], key=lambda x: abs(x["rx"] - b["rx"]), default=None)
        is_sel = False
        if h and w:
            sx0, sx1 = max(0, int(w * (b["rx"] - 0.044))), min(w, int(w * (b["rx"] + 0.044)))
            sy0, sy1 = max(0, int(h * 0.315)), min(h, int(h * 0.375))
            if sx1 > sx0 + 10 and sy1 > sy0 + 4:
                roi = arr[sy0:sy1, sx0:sx1].astype(np.int16)
                yg = float(((roi[:, :, 0] > 185) & (roi[:, :, 1] > 215) & (roi[:, :, 2] < 135)).mean())
                is_sel = yg >= 0.08
        cards.append({
            "name": nm,
            "level": int(re.search(r"(\d+)", nl["clean"]).group(1)) if nl else 1,
            "cost": int(nc["clean"]) if nc else 0,
            "selected": is_sel,
        })
    mr = re.search(r"参赛记录总评分\D{0,4}(\d{3,6})\s*/\s*(\d{4,6})", ft)
    ms = re.search(r"可记录心得卡数\D{0,4}\d+\s*/\s*(\d+)", ft)
    return {
        "cards": cards,
        "relay_used_score": int(mr.group(1)) if mr else 0,
        "relay_budget": _norm_rec(int(mr.group(2))) if mr else 0,
        "slot_cap": int(ms.group(1)) if ms else 5,
    }


def _ext_pre_run_overview(boxes, ft, ent):
    ms = re.search(r"评分\s*[|｜Il!！]?\s*(\d{3,6})", ft)
    clv = 0
    for b in boxes:
        if b["rx"] >= 0.65 and 0.16 <= b["ry"] <= 0.28:
            t = b["clean"].upper().replace("LVB", "LV8").replace("LVG", "LV9").replace("LVO", "LV0")
            if (ml := re.search(r"L[VWUY]\.?\s*(\d{1,2})", t)):
                clv = int(ml.group(1))
                break
    if not clv:
        t_all = ft.upper().replace("LVB", "LV8")
        if (ml := re.search(r"L[VWUY]\.?\s*(\d{1,2})", t_all)):
            clv = int(ml.group(1))
    protos, seen = [], set()
    for b in boxes:
        if b["rx"] >= 0.65 and 0.36 <= b["ry"] <= 0.62:
            if (m := re.search(r"L[VWUY]\.?\s*(\d{1,2})\s*(.+)", b["clean"], re.I)):
                raw_n = re.sub(r"(?:SSR|SR|R)+$", "", m.group(2), flags=re.I).strip()
                if (nm := _resolve(raw_n, ent["protocols"], ratio=0.65)) and nm not in seen:
                    seen.add(nm)
                    protos.append({"name": nm, "level": int(m.group(1))})
    return {
        "record_score": _norm_rec(int(ms.group(1))) if ms else 0,
        "challenge_level": clv,
        "protocols": protos,
    }


def _ext_queue_strategy(boxes):
    """V-06: Restrict strategy matches to middle buttons; extract round, burst, ratings, and slots."""
    round_label = ""
    for b in boxes:
        if 0.02 <= b["ry"] <= 0.12 and (mr := _ROUND_RE.search(b["clean"])):
            round_label = f"ROUND.{mr.group(1)}"
            break

    burst_parts = [
        b["clean"] for b in sorted(
            [x for x in boxes if 0.38 <= x["rx"] <= 0.62 and 0.11 <= x["ry"] <= 0.28],
            key=lambda x: (round(x["ry"], 2), x["rx"]),
        )
        if "SEAT" not in b["clean"].upper()
    ]
    burst_rule = " ".join(burst_parts)

    our_rating = enemy_rating = 0
    for b in boxes:
        if 0.26 <= b["ry"] <= 0.38 and re.fullmatch(r"\d{2,5}", b["clean"]):
            if 0.38 <= b["rx"] < 0.50 and not our_rating:
                our_rating = int(b["clean"])
            elif 0.50 <= b["rx"] <= 0.62 and not enemy_rating:
                enemy_rating = int(b["clean"])

    our_st = enemy_st = ""
    for b in boxes:
        if not (0.40 <= b["ry"] <= 0.65):
            continue
        cl = _norm(b["clean"])
        if cl in _ST_ALL:
            if 0.38 <= b["rx"] < 0.50 and not our_st:
                our_st = cl
            elif 0.50 <= b["rx"] <= 0.62 and not enemy_st:
                enemy_st = cl

    # Parse 6 position slots' 4 stats (会心/闪避/破招/格挡) in bottom panels
    slots = []
    attr_map = {"会心": "crit", "闪避": "dodge", "破招": "counter", "格挡": "block"}
    stat_rows = [b for b in boxes if 0.60 <= b["ry"] <= 0.91 and (b["rx"] < 0.38 or b["rx"] > 0.62)]
    lbls = [b for b in stat_rows if any(k in b["clean"] for k in attr_map)]
    nums = [b for b in stat_rows if re.fullmatch(r"\d{1,5}", b["clean"])]
    for side, col_ranges in (
        ("our", ((0.06, 0.18), (0.17, 0.27), (0.26, 0.38))),
        ("enemy", ((0.62, 0.74), (0.73, 0.83), (0.82, 0.94))),
    ):
        for s_idx, (xa, xb) in enumerate(col_ranges):
            s_obj = {"side": side, "slot": 3 - s_idx if side == "our" else s_idx + 1, "crit": 0, "dodge": 0, "counter": 0, "block": 0}
            found_any = False
            for lb in lbls:
                if not (xa <= lb["rx"] <= xb):
                    continue
                ak = next((attr_map[k] for k in attr_map if k in lb["clean"]), None)
                if not ak:
                    continue
                cands = sorted(
                    [o for o in nums if abs(o["ry"] - lb["ry"]) <= 0.015 and 0.01 < o["rx"] - lb["rx"] <= 0.08],
                    key=lambda o: o["rx"] - lb["rx"],
                )
                if cands:
                    s_obj[ak] = int(cands[0]["clean"])
                    found_any = True
            if found_any:
                slots.append(s_obj)

    return {
        "round_label": round_label,
        "burst_rule": burst_rule,
        "our_strategy": our_st,
        "enemy_first_strategy": enemy_st,
        "our_rating": our_rating,
        "enemy_rating": enemy_rating,
        "used_strategies": [],
        "slots": slots,
        "enemy_members": [],
        "intel_lines": [b["clean"] for b in boxes if len(b["clean"]) >= 6][:6],
    }


def _ext_corebox_stage2_fallback(boxes, ft, ent, is_shop):
    """V-03: Stage 2 fallback when Stage 1 misses core-box/shop grid."""
    bn = _fuzzy(ft, ent["core_boxes"], ent["cb_al"], 0.62)
    ms = re.search(r"[☆星]\s*(\d{1,3})", ft)
    mk = re.search(r"可解锁格子数\D{0,4}(\d{1,2})", ft)
    ml = re.search(r"等级\s*(\d)", ft)
    mr = re.search(r"剩余刷新\D{0,4}(\d)", ft)
    mp = re.search(r"(\d+)\s*/\s*(\d{2,5})\s*PT", ft, re.I)
    cart_cost = int(mp.group(1)) if mp else 0
    total_pt = int(mp.group(2)) if mp else 0
    items = []
    if is_shop:
        sboxes = sorted([b for b in boxes if b["rx"] < 0.32 and 0.30 <= b["ry"] <= 0.85], key=lambda x: (round(x["ry"], 1), x["rx"]))
        for b in sboxes:
            nm = _fuzzy(b["clean"], ent["cards"], ent["card_al"], 0.68)
            if not nm:
                continue
            p_cands = [o for o in sboxes if abs(o["rx"] - b["rx"]) <= 0.05 and 0.01 < o["ry"] - b["ry"] <= 0.06]
            pr, is_free, est_price = 0, False, True
            for pc in p_cands:
                pcl = pc["clean"].upper()
                if "免费" in pcl or re.fullmatch(r"0\s*PT", pcl):
                    pr, is_free, est_price = 0, True, False
                    break
                if (m_it := re.search(r"(\d{2,4})\s*PT", pcl)):
                    pr, est_price = int(m_it.group(1)), False
                    break
            if est_price:
                rk = (ent["cards_db"].get(nm) or {}).get("rarity")
                pr = _RARITY_PRICE.get(rk, 120)
            items.append({"name": nm, "attr": "", "price": pr, "owned": False, "est_price": est_price, "is_free": is_free})
    cb = {
        "core_box_name": bn,
        "stars": int(ms.group(1)) if ms else 0,
        "unlockable_k": int(mk.group(1)) if mk else 0,
        "grid_locked_ok": False,
        "cells": [],
        "mechas": [],
        "bag_cards": [],
        "board_unlocked_cells": 0,
        "board_unlockable_cells": 0,
        "board_fighters": 0,
        "board_total_cards": 0,
        "board_matched_cards": [],
        "board_unknown_count": 0,
        "hud_occluded_cells": 0,
    }
    sp = {
        "shop_level": int(ml.group(1)) if ml else 0,
        "refreshes_left": int(mr.group(1)) if mr else 0,
        "cart_cost": cart_cost,
        "total_pt": total_pt,
        "items": items,
        "bag_cards": [],
        "core_box_name": bn,
        "unlockable_k": cb["unlockable_k"],
        "stars": cb["stars"],
    }
    return cb, sp


def _ext_proto_warehouse(boxes, ft, ent):
    is_upgrade_preview = ("等级提升" in ft and any(k in ft for k in ("升级材料", "协议经验模块", "确认升级")))
    is_detail = (not is_upgrade_preview) and any(k in ft for k in ("主要技能", "协议详情", "提升等级", "提升星级"))
    lv_boxes = []
    for b in boxes:
        for m in re.finditer(r"L[VWUY]\.?\s*(\d{1,2})", b["clean"], re.I):
            lv = int(m.group(1))
            if 1 <= lv <= 30:
                lv_boxes.append((b, lv))
    mc = re.search(r"技能容量占用\D{0,4}(\d{1,2})", ft)
    det_cost = int(mc.group(1)) if (mc and 1 <= int(mc.group(1)) <= 16) else 0
    protos, seen = [], set()
    for b in boxes:
        if len(protos) >= 8:
            break
        cl = b["clean"]
        nm = next((n for n in ent["protocols"] if n in cl and n not in seen), "")
        if not nm:
            cand = _resolve(re.sub(r"L[VWUY]\.?\s*\d{1,2}", "", cl, flags=re.I), ent["protocols"], ratio=0.72)
            if cand and cand not in seen:
                nm = cand
        if not nm:
            continue
        seen.add(nm)
        lv = 0
        m_same = re.search(r"L[VWUY]\.?\s*(\d{1,2})", cl, re.I)
        if m_same and 1 <= int(m_same.group(1)) <= 30:
            lv = int(m_same.group(1))
        else:
            near = [
                (abs(lb["ry"] - b["ry"]) + abs(b["rx"] - lb["rx"]) * 0.25, lv_v)
                for lb, lv_v in lv_boxes
                if abs(lb["ry"] - b["ry"]) <= 0.055 and -0.18 <= b["rx"] - lb["rx"] <= 0.22
            ]
            if near:
                lv = min(near, key=lambda x: x[0])[1]
        protos.append({"name": nm, "level": lv})
    if not protos:
        for n in ent["protocols"]:
            if n in ft and n not in seen:
                seen.add(n)
                protos.append({"name": n, "level": 0})
                if len(protos) >= 8:
                    break
    if is_detail and len(protos) == 1 and det_cost > 0:
        protos[0]["cost"] = det_cost
    return {"is_detail": is_detail, "is_upgrade_preview": is_upgrade_preview, "protocols": protos}


def extract_screen_state(img, known_entities=None, hud_rects=None):
    t0 = time.perf_counter()
    ent = _entities(known_entities)
    # V-03 & V-18: Crop black bars ONCE before Stage 1 and cache lookup
    rgb, _ = normalize_game_viewport(img)
    raw = np.asarray(rgb)
    # V-15: Area-averaged 64x36 thumbnail instead of stride-sampled 18x32
    thumb = cv2.resize(raw, (64, 36), interpolation=cv2.INTER_AREA) if raw.size else np.zeros((36, 64, 3), np.uint8)
    esig = (
        len(ent["card_shapes"]), len(ent["card_icons"]), len(ent["characters"]),
        len(ent["protocols"]), len(ent["core_boxes"]), ent["skip_av"],
    )
    hsig = tuple(tuple(round(float(v), 3) for v in r) for r in (hud_rects or ()))
    with _VP_LOCK:
        vt = _VP_CACHE.get("thumb")
        if (
            _VP_CACHE.get("sig") == esig
            and _VP_CACHE.get("hud_sig") == hsig
            and vt is not None
            and vt.shape == thumb.shape
            and int(cv2.absdiff(thumb, vt).max()) <= 1
        ):
            st = copy.deepcopy(_VP_CACHE["state"])
            st["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            return st

    s1 = _try_stage1_corebox(raw, ent, t0, ext_hud_rects=hud_rects)
    if s1 is not None:
        st = {**_empty_state(s1["scene"], "", s1["top_bar"], [], []), **s1}
        with _VP_LOCK:
            _VP_CACHE.update(sig=esig, hud_sig=hsig, thumb=thumb, state=copy.deepcopy(st))
        return st

    # V-18: Stronger 64x36 7-bit grayscale cache key for _DET_CACHE
    det_g = cv2.resize(cv2.cvtColor(raw, cv2.COLOR_RGB2GRAY), (64, 36), interpolation=cv2.INTER_AREA) >> 1 if raw.size else np.zeros((36, 64), np.uint8)
    dk = (rgb.size, det_g.tobytes())
    with _VP_LOCK:
        raw_bs = _DET_CACHE.get(dk)
    if raw_bs is None:
        raw_bs = ocr_detect_and_read(rgb, max_side=960, box_thresh=0.45, min_score=0.45)
        with _VP_LOCK:
            if len(_DET_CACHE) > 64:
                _DET_CACHE.clear()
            _DET_CACHE[dk] = raw_bs

    boxes, _ = _filter_hud_boxes(raw_bs)
    if hud_rects:
        boxes = [
            b for b in boxes
            if not any(x0 <= b["rx"] <= x1 and y0 <= b["ry"] <= y1 for x0, y0, x1, y1 in hud_rects)
        ]
    ft = " ".join(b["clean"] for b in boxes)
    sat_m, sat_f = _sat_stats(raw)
    scene, sk = _classify_scene_detail(boxes, ft, ent, float(raw[::8, ::8].mean()) if raw.size else 0.0, sat_m, sat_f)
    tb = _parse_top_bar(boxes, ft)
    st = _empty_state(scene, sk, tb, _parse_objs(raw, boxes, tb), [])

    if scene == "TEAM_BOARD_SUBTAB":
        st["team_board_subtab"] = _ext_subtab(boxes, ft, ent, raw)
    elif scene == "PROTOCOL_EQUIP":
        st["protocol_equip"] = _ext_proto_equip(boxes, ft, ent, arr=raw)
    elif scene == "CHAR_SCHEDULE":
        # V-12: Targeted top-bar fans_k/pt fallback when split across boxes or occluded digit
        if tb["fans_k"] == 0.0 or tb["pt"] < 100:
            rh, rw = raw.shape[:2]
            t_crops = [
                raw[int(0.172 * rh):int(0.208 * rh), int(0.470 * rw):int(0.555 * rw)],
                raw[int(0.172 * rh):int(0.208 * rh), int(0.595 * rw):int(0.675 * rw)],
            ]
            t_res = ocr_rec_batch(t_crops)
            if tb["fans_k"] == 0.0 and (mf2 := re.search(r"(\d+(?:\.\d+)?)\s*[kK万]", strip_cjk_spaces(t_res[0][0]))):
                tb["fans_k"] = float(mf2.group(1))
            if tb["pt"] < 100 and (mp2 := re.search(r"(\d{2,5})\s*[\-\s]*PT", strip_cjk_spaces(t_res[1][0]), re.I)):
                tb["pt"] = int(mp2.group(1))
            st["top_bar"] = tb
            st["objectives"] = _parse_objs(raw, boxes, tb)
        st["schedule"] = _ext_schedule(boxes, ft, ent, raw)
    elif scene == "BASE_DAILY":
        st["base_daily"] = {"ready_depart": "准备出发" in ft}
    elif scene == "TEAM_BOARD":
        st["team_board"] = _ext_team_board(boxes, ent, arr=raw)
    elif scene == "COMBAT_STYLE":
        mw = re.search(r"意志\D{0,3}(\d{2,4})", ft)
        st_list = []
        for s in ent["styles"]:
            if s in ft:
                sb = next((b for b in boxes if s in b["clean"]), None)
                locked = False
                if sb is not None:
                    locked = any(
                        abs(ob["ry"] - sb["ry"]) <= 0.08 and abs(ob["rx"] - sb["rx"]) <= 0.16
                        and any(k in ob["clean"] for k in ("解锁", "好感", "未获得"))
                        for ob in boxes
                    )
                st_list.append({"name": s, "active": False, "attr": "", "locked": locked})
        st["combat_style"] = {
            "character": "",
            "will": int(mw.group(1)) if mw else 0,
            "board_card_attrs": {},
            "styles": st_list,
        }
    elif scene == "QUEUE_STRATEGY":
        st["queue_strategy"] = _ext_queue_strategy(boxes)
    elif scene in ("CORE_BOX", "SHOP_CORE_BOX"):
        cb, sp = _ext_corebox_stage2_fallback(boxes, ft, ent, is_shop=(scene == "SHOP_CORE_BOX"))
        st["core_box"] = cb
        st["shop"] = sp
    elif scene == "PRE_RUN_OVERVIEW":
        st["pre_run_overview"] = _ext_pre_run_overview(boxes, ft, ent)
    elif scene == "PRE_RUN_ROSTER":
        st["pre_run_roster"] = _ext_pre_run_roster(boxes, ft, ent, raw)
    elif scene == "PRE_RUN_RELAY":
        st["pre_run_relay"] = _ext_pre_run_relay(boxes, ft, ent, raw)
    elif scene == "PROTOCOL_WAREHOUSE":
        st["protocol_warehouse"] = _ext_proto_warehouse(boxes, ft, ent)
    elif scene == "CARD_UPGRADE":
        st["card_upgrade"] = {
            "shop_level": tb["shop_level"],
            "limit_level": tb["shop_level"],
            "pt": tb["pt"],
            "cards": [{"name": n, "level": 1, "icon_code": ""} for n in ent["cards"] if n in ft][:12],
        }

    st["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    with _VP_LOCK:
        _VP_CACHE.update(sig=esig, hud_sig=hsig, thumb=thumb, state=copy.deepcopy(st))
    return st
