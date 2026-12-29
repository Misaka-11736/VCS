# -*- coding: utf-8 -*-
"""VCS v1.1.5 3-stage fast vision pipeline: viewport cache, BLAS core-box/shop, memoized OCR."""
from __future__ import annotations
import base64, copy, difflib, json, os, re, threading, time
import cv2, numpy as np
from PIL import Image
from ocr_engine import ocr_detect_and_read, ocr_rec_line, resource_path, strip_cjk_spaces
_PUNCT = re.compile(r"[\s·•.,，。:：;；!！?？\"'“”‘’()（）\[\]【】<>《》/\\|_\-~`]+")
_HUD_S = re.compile(r"(?:VCS\s*[/I\\|]*\s*HUD|OVCS|STEADY|教程\s*AUTO|AUTO\s*[:：]\s*(?:ON|OFF)|A:ON.*底牌|底牌.{0,2}收起)", re.I)
_HUD_E = re.compile(r"(?:F11\s*折|F10\s*隐.*F11|F[89].*F1[01]|F8\s*自动|^AUTO\)$)", re.I)
_HUD_T = re.compile(
    r"(?:VCS\s*[/I\\|]*\s*HUD|OVCS|STEADY|F[89]\s*(?:自动|快照|分析)|F1[01]\s*(?:隐身|折叠|收起)"
    r"|AUTO\s*[:：]\s*(?:ON|OFF)|播片收起|联合\s*[Δ∆]\s*V|预计★|【(?:商店|芯盒|日程|团队|战前|协议|队列|结算))", re.I)
_TR_NAMES, _ST_ALL = ("体能训练", "策略训练", "表演训练"), ("破招", "格挡", "会心", "闪避")
_RELAY_NOISE = {"NONE", "PACKUNIT", "PACKBNIT", "PACK", "ASSOCIATION", "VIRTUALCIRCLE", "TEAMBOARD", "COACH", "RELAYSPACE", "中继空间"}
_RARITY_RGB = np.array([[97, 211, 112], [89, 178, 254], [176, 115, 254], [254, 215, 61], [235, 165, 235]], np.float32)
_TAG_RGB = np.array([[184, 166, 254], [111, 193, 250], [254, 78, 138], [252, 254, 49]], np.float32)
_TAG_ATTR = ("", "格挡", "闪避", "会心", "破招")
_SHOP_X, _SHOP_Y = ((0.059, 0.128), (0.136, 0.205), (0.212, 0.282)), ((0.357, 0.486), (0.588, 0.717))
_SEP_DARK = np.full((38, 20, 3), 24, np.uint8)
_VP_LOCK, _SH_LOCK = threading.Lock(), threading.Lock()
_VP_CACHE = {"sig": None, "thumb": None, "state": None}
_SH_CACHE = {"key": None, "mat": None, "sum": None, "rk": None, "tg": None, "nm": ()}
_GD_FB, _HDR_CACHE, _DET_CACHE = {}, {}, {}
_TAC_KWS = (
    "战斗风格", "切换风格", "今日行程", "协议技能装备详情", "可装备协议技能", "组建队伍", "命运链接", "招募规则", "突破预览",
    "选择选手", "上阵选手", "中继空间", "协议详情", "主要技能", "补充技能", "提升星级", "完成安排", "今日安排", "直播要求",
    "体能训练", "策略训练", "表演训练", "升级效果预览", "心得卡升级限制", "进入比赛", "前往比赛", "购买心得", "心得升级",
    "准备出发", "选择日程", "安排日程", "开始日程", "选择同行", "同行伙伴", "结伴同行", "获得心得", "战斗评分", "敌方阵容", "上场策略", "对手情报")
_REC_KM = {
    "初始粉丝": ("init_fans", 1.0), "初始积分": ("init_pt", 1.0), "初始意志": ("init_will", 1.0), "初始逻辑": ("init_logic", 1.0),
    "初始感知": ("init_sense", 1.0), "粉丝成长": ("fans_growth_pct", 0.01), "积分成长": ("pt_growth_pct", 0.01),
    "意志成长": ("will_growth_pct", 0.01), "逻辑成长": ("logic_growth_pct", 0.01), "感知成长": ("sense_growth_pct", 0.01)}
def _load_gd():
    if not _GD_FB:
        for p in (os.path.join(os.path.dirname(os.path.abspath(__file__)), "gamedata.json"), resource_path("gamedata.json")):
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f: _GD_FB.update(json.load(f))
                break
    return _GD_FB
def _norm(s): return _PUNCT.sub("", str(s or "")).strip()
def _clean(s): return strip_cjk_spaces(str(s or ""))
def _norm_rec(v):
    s = str(v)
    return int(s[:-1]) if v > 250000 and s[-1] in ("1", "7") else (int(s[1:]) if 100000 <= v < 200000 and s[0] == "1" else v)
def _resolve(raw, known, aliases=None, ratio=0.72):
    cl, nm = _clean(raw), _norm(raw)
    if not cl or not nm: return ""
    for c in known:
        if _norm(c) == nm: return c
    if aliases:
        for a, t in aliases.items():
            if _norm(a) == nm and (not known or t in known): return t
    bc, bs = "", ratio
    for c in known:
        cn = _norm(c)
        if len(cn) >= 2 and len(nm) >= 2 and abs(len(nm) - len(cn)) <= max(1, int(len(cn) * 0.38)):
            sc = difflib.SequenceMatcher(None, nm, cn).ratio()
            if sc >= bs: bc, bs = c, sc
    return bc
def _fuzzy(txt, known, aliases=None, ratio=0.60):
    cl = _clean(txt)
    for c in known:
        if c and c in cl: return c
    if aliases:
        for a, t in aliases.items():
            if a and a in cl and (not known or t in known): return t
    return _resolve(cl, known, aliases, ratio)
def _entities(ke):
    gd = _load_gd()
    src = ke if isinstance(ke, dict) else gd
    al = {**(gd.get("aliases") or {}), **(src.get("aliases") or {})}
    st, bs = src.get("stream_templates") or gd.get("stream_templates") or {}, src.get("battle_styles") or gd.get("battle_styles") or {}
    ks = lambda k: list((src.get(k) or gd.get(k) or {}).keys())
    return {
        "characters": ks("characters"), "cards": ks("cards"), "protocols": ks("protocols"), "core_boxes": ks("core_boxes"),
        "char_al": {**(gd.get("char_aliases") or {}), **(al.get("characters") or {})}, "card_al": al.get("cards") or {},
        "cb_al": al.get("core_boxes") or {}, "st_al": al.get("streams") or {}, "tr_al": al.get("trainings") or {},
        "streams": list(st.get("names") or ()), "styles": list(bs.get("all_style_names") or ()),
        "card_shapes": src.get("card_shapes") or gd.get("card_shapes") or {}, "card_icons": src.get("card_icons") or gd.get("card_icons") or {},
        "cards_db": src.get("cards") or gd.get("cards") or {}, "skip_av": bool(src.get("skip_avatar_talents")),
    }
def normalize_game_viewport(img):
    rgb_img = img.convert("RGB") if hasattr(img, "convert") and img.mode != "RGB" else img
    arr = np.asarray(rgb_img)
    h, w, lit = *arr.shape[:2], arr[::8, ::8].max(axis=2) > 22
    ys, xs = np.flatnonzero(lit.mean(axis=1) > 0.01), np.flatnonzero(lit.mean(axis=0) > 0.01)
    if ys.size >= lit.shape[0] * 0.5 and xs.size >= lit.shape[1] * 0.5:
        y0, y1, x0, x1 = int(ys[0] * 8), min(h, int((ys[-1] + 1) * 8)), int(xs[0] * 8), min(w, int((xs[-1] + 1) * 8))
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
    return 1.0 if (not a or not b or len(a) != len(b)) else sum(x != y for x, y in zip(a, b)) / float(len(a))
def _filter_hud_boxes(boxes):
    if not boxes: return [], []
    sts, eds, rects = [b for b in boxes if _HUD_S.search(b["clean"])], [b for b in boxes if _HUD_E.search(b["clean"])], []
    for sb in sts:
        cd = [eb for eb in eds if 0.04 < eb["ry0"] - sb["ry0"] < 0.88 and eb["rx1"] > sb["rx0"] - 0.14 and eb["rx0"] < sb["rx1"] + 0.30]
        if cd:
            eb = min(cd, key=lambda x: x["ry0"] - sb["ry0"])
            x0, y0 = min(sb["rx0"], eb["rx0"]) - 0.012, sb["ry0"] - 0.018
            x1, y1 = max(sb["rx1"], eb["rx1"], sb["rx0"] + 0.22) + 0.010, eb["ry1"] + 0.012
            for b in boxes:
                if y0 <= b["ry"] <= y1 and _HUD_T.search(b["clean"]) and b["rx0"] < min(x0 + 0.36, x1 + 0.12): x1 = max(x1, b["rx1"] + 0.006)
            rects.append((x0, y0, x1, y1))
    return [b for b in boxes if not _HUD_T.search(b["clean"]) and not any(x0 <= b["rx"] <= x1 and y0 <= b["ry"] <= y1 for x0, y0, x1, y1 in rects)], rects
def _hud_rects_px(arr):
    s = arr[::8, ::8]
    b, g, r = s[:, :, 2].astype(np.int16), s[:, :, 1].astype(np.int16), s[:, :, 0].astype(np.int16)
    cy = ((b > 170) & (g > 165) & (r < 95) & (b - r > 90)).astype(np.uint8)
    _, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(cy, np.ones((3, 3), np.uint8)), 8)
    sh, sw = s.shape[:2]
    return [(bx / sw - 0.005, by / sh - 0.005, (bx + bw) / sw + 0.005, (by + bh) / sh + 0.005)
            for bx, by, bw, bh, ar in st[1:] if sw * 0.16 <= bw <= sw * 0.45 and sh * 0.14 <= bh <= sh * 0.55 and ar < bw * bh * 0.35]
def _sat_stats(arr):
    s = cv2.cvtColor(cv2.resize(arr, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2HSV)[:, :, 1].astype(np.float32) / 255.0
    return float(s.mean()), float((s >= 0.35).mean())
def _classify_scene_detail(boxes, full_text, entities, mean_lum=0.0, sat_mean=0.0, high_sat_frac=0.0):
    if "搜索应用" in full_text or ("已固定" in full_text and "最近使用" in full_text): return "UNKNOWN", ""
    ft, hdr = full_text.upper(), "".join(b["clean"] for b in boxes if b["ry"] < 0.22)
    is_tbh = "团队看板" in hdr or "TEAMBOARD" in hdr
    is_tb = "参赛队伍" in full_text or "养成状态加成" in full_text or is_tbh
    is_rec = "团队信念加成" in full_text or ("印象" in full_text and any("参赛记录" in b["clean"] and "评分更高" not in b["clean"] for b in boxes))
    has_sh = any(k in full_text for k in ("心得商店", "剩余刷新", "确认交易", "待购买", "重置购买"))
    has_cb = any(k in full_text for k in ("可解锁格子数", "装备心得", "更换机体", "保存并退出", "芯盒特性", "切换芯盒", "骑士直觉", "区域联动", "三段论", "三位一体", "初心共鸣"))
    has_bn = any(cb in full_text for cb in entities["core_boxes"])
    ld = any(b["rx"] < 0.12 and b["ry"] < 0.15 and "详情" in b["clean"] for b in boxes)
    rd = any(b["rx"] > 0.88 and b["ry"] < 0.15 and "详情" in b["clean"] for b in boxes)
    tlb = any(b["rx"] < 0.16 and b["ry"] < 0.10 and "返回" in b["clean"] for b in boxes)
    bo3 = bool(re.search(r"[0-2□口]\s*[:：]\s*[0-2]", "".join(b["clean"] for b in boxes if 0.42 <= b["rx"] <= 0.58 and b["ry"] < 0.13)))
    has_tac = (has_sh or has_cb or has_bn or is_tb or is_rec or ("比赛日" in full_text and not is_tbh)
               or ("出发" in full_text and "修改" in full_text and any(k in full_text for k in ("参赛记录", "挑战等级")))
               or any(k in ft for k in ("RELAYSPACE", "ROLERECRUIT", "MATCHDAY")) or any(k in full_text for k in _TAC_KWS))
    if any(k in full_text for k in ("战斗风格", "切换风格")): return "COMBAT_STYLE", ""
    if any(b["ry"] < 0.20 and "今日行程" in b["clean"] for b in boxes): return "TODAY_ITINERARY", ""
    if "协议技能装备详情" in full_text or "可装备协议技能" in full_text: return "PROTOCOL_EQUIP", ""
    if not is_tb and "技能容量占用" in full_text and ("已装备" in full_text or "稀有度" in full_text): return "PROTOCOL_EQUIP", ""
    if is_tb and "养成状态加成" in full_text: return "TEAM_BOARD", ""
    if is_rec: return "TEAM_BOARD_SUBTAB", ""
    if "出发" in full_text and "修改" in full_text and any(k in full_text for k in ("中继空间", "参赛记录", "挑战等级")): return "PRE_RUN_OVERVIEW", ""
    if any(k in full_text for k in ("组建队伍", "名选手")) or ("完成选择" in full_text and "查看详情" in full_text): return "PRE_RUN_ROSTER", ""
    if not is_tb and any(k in full_text for k in ("命运链接", "招募规则", "突破预览", "ROLERECRUIT", "选择选手", "上阵选手")): return "PRE_RUN_ROSTER", ""
    if not is_tb and any(k in full_text for k in ("中继空间", "RELAYSPACE")) and not has_cb: return "PRE_RUN_RELAY", ""
    if not is_tb and any(k in full_text for k in ("协议详情", "主要技能", "补充技能", "提升星级")): return "PROTOCOL_WAREHOUSE", ""
    if any(k in full_text for k in ("完成安排", "今日安排", "直播要求", "烤棉花糖", "演奏回", "清唱专场")): return "CHAR_SCHEDULE", ""
    if any(k in full_text for k in _TR_NAMES) and not is_tb: return "CHAR_SCHEDULE", ""
    if has_sh: return "SHOP_CORE_BOX", ""
    live_kw = ("BATTLESYSTEM", "READYTOFIGHT", "YTOFIGHTREAD", "IN-ACTION", "IH-ACTION", "V-TYPE.TEAM", "TB-TYPE", "ROUNDI")
    is_live = (
        (ld and rd) or (bo3 and not tlb) or any(k in ft for k in live_kw) or ("COMBAT" in ft and "READY" in ft)
        or ("BATTLE" in ft and "MODULE" in ft) or ("READY" in ft and len(boxes) <= 4) or ("PERFE" in ft and ("VICTORY" in ft or "VIGTORY" in ft))
        or any(k in full_text for k in ("正在连接赛场服务器", "正在加载战术指导系统", "连接成功"))
        or (len(boxes) <= 6 and any(b["rx"] > 0.65 and ("启动！" in b["clean"] or "破防时" in b["clean"]) for b in boxes))
    )
    if not has_tac and is_live: return "STORY_OR_BATTLE", "explicit"
    if has_cb or has_bn: return ("SHOP_CORE_BOX" if any(k in full_text for k in ("待购买", "买入", "回收")) else "CORE_BOX"), ""
    q_kw = ("爆点", "POSITION", "POSTON", "POSTIN", "POSMON", "RATING", "破招", "格挡", "会心", "闪避", "对抗判定")
    q_hit = re.search(r"R[0O][UIH1lN]{1,3}D\s*[\.\-]?\s*[123]", ft)
    if (q_hit and any(k in ft for k in q_kw)) or ("爆点" in full_text and "对抗判定" in full_text): return "QUEUE_STRATEGY", ""
    if any(k in full_text for k in ("队列", "敌方阵容", "上场策略", "对手情报")) and "保存并退出" not in full_text: return "QUEUE_STRATEGY", ""
    if any(k in full_text for k in ("比赛结算", "挑战成功", "挑战失败", "战斗评分")) or "本场MVP" in ft: return "SETTLEMENT", ""
    if "MVP" in ft and any(k in full_text for k in ("总伤害", "触发技能", "对抗信息", "本场")): return "SETTLEMENT", ""
    if any(k in full_text for k in ("选择同行", "同行伙伴", "结伴同行")): return "COMPANION_PICK", ""
    if not is_tb and any(b["ry"] < 0.16 and "协议" in b["clean"] for b in boxes): return "PROTOCOL_WAREHOUSE", ""
    if any(k in full_text for k in ("升级效果预览", "心得卡升级限制")): return "CARD_UPGRADE", ""
    if any(k in full_text for k in ("进入比赛", "前往比赛", "购买心得", "心得升级", "MATCHDAY")) or ("比赛日" in full_text and not is_tbh): return "MATCH_DAY_BASE", ""
    if any(k in full_text for k in ("准备出发", "选择日程", "安排日程", "开始日程")) and not is_tb: return "BASE_DAILY", ""
    if is_tb: return ("TEAM_BOARD" if sum(1 for b in boxes if any(k in b["clean"] for k in ("意志", "逻辑", "感知"))) >= 4 else "TEAM_BOARD_SUBTAB"), ""
    if any(k in full_text for k in ("日程安排", "基地")): return "BASE_DAILY", ""
    if any(k in full_text for k in ("登录", "开始游戏", "设置", "主菜单")): return "OUTER_NON_TACTICAL", ""
    if not has_tac:
        avg = sum(1 for k in ("跳过", "自动", "回顾", "隐藏") if any(b["rx"] > 0.72 and b["ry"] < 0.16 and b["clean"] == k for b in boxes))
        s_kw = ("跳过剧情", "自动播放", "隐藏UI", "已经历剧情跳过", "虚环超级联赛控制终端")
        if avg >= 2 or ("回顾" in full_text and "隐藏" in full_text) or any(k in ft for k in s_kw): return "STORY_OR_BATTLE", "explicit"
        if "CONNECTION" in ft and "CHRONOS" in ft: return "STORY_OR_BATTLE", "explicit"
        if len(boxes) <= 3 and sat_mean >= 0.22 and high_sat_frac >= 0.25 and 20.0 <= mean_lum <= 210.0: return "STORY_OR_BATTLE", "sparse_3d"
    return "UNKNOWN", ""
def _classify_scene(boxes, ft, ent, mean_lum=0.0, sat_mean=0.0, high_sat_frac=0.0):
    return _classify_scene_detail(boxes, ft, ent, mean_lum, sat_mean, high_sat_frac)[0]
def _get_shape_mats(cs_db):
    if not cs_db: return None
    key = (len(cs_db), next(iter(cs_db)))
    with _SH_LOCK:
        if _SH_CACHE["key"] == key: return _SH_CACHE
        vs, rks, tgs, nms = [], [], [], []
        for nm, sp in cs_db.items():
            try:
                raw = np.frombuffer(base64.b64decode(sp.get("b64", "")), np.uint8)
                if raw.size == 576:
                    vs.append(raw.astype(np.float32) / 255.0)
                    rks.append(int(sp.get("rank") or 0))
                    tgs.append(int(sp.get("tag") or 0))
                    nms.append(str(nm))
            except Exception: pass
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
    if cell.ndim != 3 or min(cell.shape[:2]) < 36:
        return None
    if float(cell[::8, ::8].mean()) < 72.0:
        return None
    ch, cw = cell.shape[:2]
    art_s = cell[int(ch * 0.14):int(ch * 0.72):4, int(cw * 0.14):int(cw * 0.86):4]
    if art_s.size == 0: return None
    wfrac = float(((art_s[:, :, 0] > 185) & (art_s[:, :, 1] > 185) & (art_s[:, :, 2] > 185)).mean())
    imean = float(art_s.mean())
    if wfrac < 0.25 or imean < 118.0: return None
    b = max(3, ch // 12)
    ring = np.concatenate([cell[:b, ::2].reshape(-1, 3), cell[-b:, ::2].reshape(-1, 3)]).astype(np.int16)
    if float(((ring[:, 0] > ring[:, 1] + 40) & (ring[:, 2] > ring[:, 1] + 30)).mean()) > 0.15 and imean < 135.0:
        return None
    ix0, ix1 = (int(cw * 0.08), int(cw * 0.92)) if allow_margin else (0, cw)
    by0, by1 = int(ch * 0.70), int(ch * (0.96 if allow_margin else 1.0))
    bar = cell[by0:by1:3, ix0:ix1:3].astype(np.float32)
    if bar.size == 0:
        return None
    mx, dists = bar.max(2), ((bar[:, :, None, :] - _RARITY_RGB[None, None]) ** 2).sum(3)
    cls = np.where((mx >= 155) & (mx - bar.min(2) >= 38) & (dists.min(2) < 4900), dists.argmin(2) + 1, 0)
    rh = np.flatnonzero((cls > 0).sum(1) >= bar.shape[1] * 0.36)
    if rh.size == 0:
        return None
    y_bar, nz = by0 + int(rh[0] * 3), cls[rh[0]:min(cls.shape[0], rh[0] + 4)]
    rk = int(np.bincount(nz[nz > 0], minlength=6).argmax()) if (nz > 0).any() else 0
    side, lx = (int(round(cw * 0.835)), int(round((cw - int(round(cw * 0.835))) * 0.5))) if allow_margin else (cw, 0)
    bp = cell[max(0, y_bar - int(side * 0.76)):max(0, y_bar - int(side * 0.43)):3, min(cw, lx + int(side * 0.66)):min(cw, lx + side):3]
    if bp.size == 0:
        return None
    td = ((bp.astype(np.float32).reshape(-1, 3)[:, None, :] - _TAG_RGB[None]) ** 2).sum(2)
    th = td.min(1) < 5625
    if int(th.sum()) < max(2, int(side * side * 0.00015)):
        return None
    tag = int(np.bincount(td[th].argmin(1), minlength=4).argmax()) + 1
    py0, py1 = max(0, y_bar - int(side * 0.795)), max(1, y_bar - max(1, int(side * 0.008)))
    px0, px1 = max(0, lx + int(np.ceil(side * 0.055))), min(cw, lx + int(side * 0.945))
    pa = cell[py0:py1:2, px0:px1:2]
    if pa.size == 0:
        return None
    jj, ii = np.arange(py0 - y_bar, py1 - y_bar, 2)[:, None], np.arange(px0 - lx, px1 - lx, 2)[None, :]
    dk = (pa[:, :, 0] < 133) & (pa[:, :, 1] < 133) & (pa[:, :, 2] < 133)
    dk &= ~((ii > side * 0.625) & (jj < -0.39 * side)) & ~((ii < side * 0.29) & (jj < -0.515 * side))
    ys, xs = np.nonzero(dk)
    if ys.size < 4: return None
    v = _scan_shape_24(dk[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    return v, float(v.sum()), rk, tag
def _match_tiles_blas(tiles, sm):
    qs = [_tile_vec(c, am) for c, am in tiles]
    ok, out = [i for i, q in enumerate(qs) if q is not None], [("", "", 0.0)] * len(tiles)
    if not ok or sm is None: return out
    dots = np.vstack([qs[i][0] for i in ok]) @ sm["mat"].T
    for ri, oi in enumerate(ok):
        _, qsum, rk, tag = qs[oi]
        idxs = np.flatnonzero((sm["tg"] == tag) & (True if rk in (0, 5) else (sm["rk"] == rk)))
        if idxs.size == 0:
            out[oi] = ("", _TAG_ATTR[tag], 0.0)
            continue
        sc = 2.0 * dots[ri, idxs] / np.maximum(1e-6, qsum + sm["sum"][idxs])
        order = np.argsort(sc)[::-1]
        bs, gap = float(sc[order[0]]), float(sc[order[0]]) - (float(sc[order[1]]) if order.size > 1 else 0.0)
        hit = bs >= 0.34 or (bs >= 0.29 and gap >= 0.055)
        out[oi] = (sm["nm"][idxs[order[0]]], _TAG_ATTR[tag], bs) if hit else ("", _TAG_ATTR[tag], bs)
    return out
def _white_tiles(arr, x0, y0, x1, y1, mn, mx, hud_r=()):
    sub = arr[y0:y1:2, x0:x1:2]
    _, _, st, _ = cv2.connectedComponentsWithStats(((sub[:, :, 0] > 205) & (sub[:, :, 1] > 205) & (sub[:, :, 2] > 205)).astype(np.uint8), 8)
    h, w, out, mn2, mx2 = arr.shape[0], arr.shape[1], [], mn // 2, mx // 2
    for bx, by, bw, bh, ar in st[1:]:
        if mn2 <= bw <= mx2 and mn2 <= bh <= mx2 and 0.72 <= bw / float(bh) <= 1.38 and ar >= bw * bh * 0.40:
            rx, ry = (x0 + bx * 2 + bw) / w, (y0 + by * 2 + bh) / h
            if not any(a <= rx <= c and b <= ry <= d for a, b, c, d in hud_r):
                out.append((x0 + bx * 2, y0 + by * 2, x0 + (bx + bw) * 2, y0 + (by + bh) * 2))
    return sorted(out, key=lambda t: (int(t[1] / max(1, mn * 0.9)), t[0]))
def _grid_anchor_fast(arr):
    h, w, px0, py0, pp = *arr.shape[:2], 0.346 * arr.shape[1], 0.286 * arr.shape[0], 0.109 * arr.shape[0]
    cols = [int(round(px0 + k * pp)) for k in range(7) if 0 <= int(round(px0 + k * pp)) < w]
    rows = [int(round(py0 + k * pp)) for k in range(7) if 0 <= int(round(py0 + k * pp)) < h]
    if len(cols) >= 6 and len(rows) >= 6:
        cd = float(np.median(arr[int(h * 0.42):int(h * 0.88):4, cols, :]).mean())
        rd = float(np.median(arr[rows, int(w * 0.38):int(w * 0.68):4, :]).mean())
        if cd < 135 and rd < 135:
            return {"x0": px0, "y0": py0, "pitch": pp}
    return None
def _try_stage1_corebox(arr, ent, t0):
    h, w = arr.shape[:2]
    btn = arr[int(h * 0.90):int(h * 0.98):2, int(w * 0.84):int(w * 0.96):2].astype(np.int16)
    if float(((btn[:, :, 1] > 170) & (btn[:, :, 1] - btn[:, :, 2] > 65) & (btn[:, :, 0] > 110) & (btn[:, :, 1] > btn[:, :, 0] + 10)).mean()) < 0.16:
        return None
    lp_mean = float(arr[int(h * 0.32):int(h * 0.86):4, int(w * 0.03):int(w * 0.28):4].mean())
    is_shop = lp_mean < 180.0
    if (not is_shop and lp_mean < 195.0) or (anc := _grid_anchor_fast(arr)) is None:
        return None
    hud_r, (x0, y0, p), sm = _hud_rects_px(arr), (anc["x0"], anc["y0"], anc["pitch"]), _get_shape_mats(ent["card_shapes"])
    b_tiles, b_meta, occ = [], [], 0
    for r in range(6):
        for c in range(6):
            cx0, cy0 = max(0, int(round(x0 + c * p))), max(0, int(round(y0 + r * p)))
            cx1, cy1 = min(w, int(round(x0 + (c + 1) * p))), min(h, int(round(y0 + (r + 1) * p)))
            rx, ry = (cx0 + cx1) * 0.5 / w, (cy0 + cy1) * 0.5 / h
            if any(a <= rx <= cc and b <= ry <= d for a, b, cc, d in hud_r):
                occ += 1
                continue
            if (cell := arr[cy0:cy1, cx0:cx1]).size:
                b_tiles.append((cell, True))
                b_meta.append((r, c, float(cell[::8, ::8].mean())))
    bag_rect = _white_tiles(arr, int(w * 0.72), int(h * 0.29), int(w * 0.97), int(h * 0.89), int(w * 0.032), int(w * 0.095), hud_r)
    bag_tiles = [(arr[ty0:ty1, tx0:tx1], False) for tx0, ty0, tx1, ty1 in bag_rect]
    shop_rect = [(int(xa * w), int(ya * h), int(xb * w), int(yb * h)) for ya, yb in _SHOP_Y for xa, xb in _SHOP_X] if is_shop else []
    all_res = _match_tiles_blas(b_tiles + bag_tiles + [(arr[ty0:ty1, tx0:tx1], False) for tx0, ty0, tx1, ty1 in shop_rect], sm)
    nb, ng = len(b_tiles), len(bag_tiles)
    board_cards = [{"name": nm, "attr": at, "stars": 0} for nm, at, _ in all_res[:nb] if nm]
    bag_cards = [{"name": nm, "attr": at, "stars": 1} for nm, at, _ in all_res[nb:nb + ng] if nm]
    hrois = [(0.340, 0.196, 0.408, 0.246), (0.422, 0.198, 0.534, 0.240), (0.654, 0.200, 0.695, 0.238)]
    if is_shop:
        hrois += [(0.162, 0.168, 0.212, 0.202), (0.174, 0.888, 0.246, 0.922), (0.205, 0.308, 0.223, 0.340)]
    parts = [x for r in hrois for c in (arr[int(r[1] * h):int(r[3] * h), int(r[0] * w):int(r[2] * w)],)
             for x in (cv2.resize(c, (max(18, int(38 * c.shape[1] / max(1, c.shape[0]))), 38)), _SEP_DARK)]
    packed = np.hstack(parts[:-1])
    hk = (is_shop, (cv2.resize(cv2.cvtColor(packed, cv2.COLOR_RGB2GRAY), (48, 8)) >> 3).tobytes())
    if hk in _HDR_CACHE:
        htxt = _HDR_CACHE[hk]
    else:
        htxt, _ = ocr_rec_line(packed)
        if len(_HDR_CACHE) > 256:
            _HDR_CACHE.clear()
        _HDR_CACHE[hk] = htxt
    bn = _fuzzy(htxt, ent["core_boxes"], ent["cb_al"], 0.62)
    ms = re.search(r"[☆星]\s*(\d{1,3})", htxt) or re.match(r"^\s*(\d{1,3})(?=[^\d/])", htxt)
    mk = re.search(r"/\s*(\d{1,2})\D{0,2}(?=等级|$)", htxt) or re.search(r"格[子]?数\D{0,4}(\d{1,2})", htxt)
    ml = re.search(r"等级\s*(\d)", htxt)
    tail = htxt[ml.end():] if ml else htxt
    mp = re.search(r"(\d+)\s*/\s*(\d{2,5})\s*P?T", tail, re.I)
    mr = re.search(r"PT\D*(\d)", tail, re.I) if mp else None
    items = []
    if is_shop:
        for idx, ((tx0, ty0, tx1, ty1), (nm, at, _)) in enumerate(zip(shop_rect, all_res[nb + ng:])):
            th = ty1 - ty0
            own = arr[max(0, ty0 + int(th * 0.56)):max(1, ty0 + int(th * 0.78)), max(0, tx1 - int((tx1 - tx0) * 0.40)):tx1].astype(np.int16)
            gm = (own[:, :, 1] > 140) & (own[:, :, 1] - own[:, :, 0] > 30) & (own[:, :, 1] - own[:, :, 2] > 30)
            rk = (ent["cards_db"].get(nm) or {}).get("rarity", "")
            pr = {"SSR": 360, "SR": 120, "R": 60}.get(rk, 120)
            items.append({"name": nm or f"商品{idx + 1}", "attr": at, "price": pr, "owned": bool(own.size and float(gm.mean()) > 0.14)})
    stars, uk = (int(ms.group(1)) if ms else 0), (int(mk.group(1)) if mk else 0)
    cb = {
        "core_box_name": bn, "stars": stars, "unlockable_k": uk, "grid_locked_ok": True, "cells": [], "mechas": [], "bag_cards": bag_cards,
        "board_unlocked_cells": sum(1 for _, _, lm in b_meta if lm > 70), "board_fighters": 0, "board_total_cards": len(board_cards),
        "board_matched_cards": board_cards, "board_unknown_count": 0, "hud_occluded_cells": occ,
    }
    sp = {
        "shop_level": int(ml.group(1)) if ml else 0, "refreshes_left": int(mr.group(1)) if mr else 0,
        "cart_cost": int(mp.group(1)) if mp else 0, "total_pt": int(mp.group(2)) if mp else 0,
        "items": items, "bag_cards": bag_cards, "core_box_name": bn, "unlockable_k": uk, "stars": stars,
    }
    return {
        "scene": "SHOP_CORE_BOX" if is_shop else "CORE_BOX", "story_kind": "", "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "top_bar": {"pt": sp["total_pt"], "stars": stars, "shop_level": sp["shop_level"], "is_match_day": is_shop},
        "objectives": [], "dropped_cards": [], "core_box": cb, "shop": sp, "hovered_tooltip": {},
    }
def _empty_state(scene, sk, tb, obj, dc):
    return {
        "scene": scene, "story_kind": sk, "elapsed_ms": 0.0, "top_bar": tb, "objectives": obj, "dropped_cards": dc,
        "team_board": {"captain": "", "members": [], "team_talents": {}, "captain_buff": {"name": "", "effect": ""},
                       "passive_record_score": 0, "passive_challenge_level": 0},
        "team_board_subtab": {"tab": "", "record_score": 0, "challenge_level": 0, "cards": [], "protocols": []},
        "schedule": {"character": "", "stress_cur": 0, "stress_next": 0, "stress_bar_est": None, "is_preview": False, "will": 0, "logic": 0, "sense": 0,
                     "current_plan": "", "current_plans": [], "stream_cap_ui": 0, "scheduled_slots": [], "avatar_talents": [],
                     "sub_mode": "overview", "streams": [], "trainings": [], "train_rates": {}, "has_mercenary_opt": False},
        "shop": {"shop_level": 0, "refreshes_left": 0, "cart_cost": 0, "total_pt": 0,
                 "items": [], "bag_cards": [], "core_box_name": "", "unlockable_k": 0, "stars": 0},
        "card_upgrade": {"shop_level": 0, "limit_level": 0, "pt": 0, "cards": []},
        "core_box": {"core_box_name": "", "stars": 0, "unlockable_k": 0, "grid_locked_ok": False, "cells": [], "mechas": [], "bag_cards": []},
        "combat_style": {"character": "", "will": 0, "styles": [], "board_card_attrs": {}},
        "queue_strategy": {"slots": [], "enemy_members": [], "enemy_first_strategy": "", "intel_lines": []},
        "protocol_warehouse": {"is_detail": False, "protocols": []}, "hovered_tooltip": {}, "today_itinerary": {"members": []},
        "pre_run_overview": {"record_score": 0, "challenge_level": 0, "protocols": []},
        "protocol_equip": {"used_cap": 0, "max_cap": 16, "cards": [], "detail_protocol": {}},
        "pre_run_roster": {"candidates": [], "is_breakthrough": False}, "pre_run_relay": {"cards": []}, "base_daily": {"ready_depart": False},
    }
def _parse_top_bar(boxes, ft):
    mp, mf = re.search(r"(?:PT|积分)\D{0,3}(\d{2,5})", ft, re.I), re.search(r"(\d+(?:\.\d+)?)\s*[kK万]", ft)
    mw, md = re.search(r"胜点\D{0,3}(\d)\s*/\s*(\d)", ft), re.search(r"剩\D{0,2}(\d{1,2})\s*天", ft)
    mi, ms = re.search(r"情报\D{0,3}(\d{1,2})", ft), re.search(r"[☆星]\s*(\d{1,3})", ft)
    ml, mu = re.search(r"等级\s*(\d)", ft), re.search(r"升级\D{0,3}(\d)\s*/\s*(\d)", ft)
    return {
        "stars": int(ms.group(1)) if ms else 0, "fans_k": float(mf.group(1)) if mf else 0.0, "pt": int(mp.group(1)) if mp else 0,
        "date": "", "stage": "", "win_pts": int(mw.group(1)) if mw else 0, "win_target": int(mw.group(2)) if mw else 0,
        "days_left": int(md.group(1)) if md else 0, "intel": int(mi.group(1)) if mi else 0, "is_match_day": "比赛日" in ft,
        "shop_level": int(ml.group(1)) if ml else 0, "card_upgrades": {"used": int(mu.group(1)), "max": int(mu.group(2))} if mu else None,
    }
def _parse_objs(arr, boxes):
    h, w, out = arr.shape[0], arr.shape[1], []
    for b in boxes:
        if b["rx"] >= 0.72 and 0.24 <= b["ry"] <= 0.46 and len(b["clean"]) >= 5 and any(k in b["clean"] for k in ("达到", "激活", "粉丝数", "总星数", "特性")):
            ry0, ry1 = max(0, int(h * (b["ry"] - 0.015))), min(h, int(h * (b["ry"] + 0.015)))
            roi = arr[ry0:ry1:2, max(0, int(w * (b["rx0"] - 0.03))):min(w, int(w * (b["rx0"] + 0.015))):2].astype(np.int16)
            ym = (roi[:, :, 0] > 155) & (roi[:, :, 1] > 150) & (roi[:, :, 2] < 135) & (roi[:, :, 1] - roi[:, :, 2] >= 45)
            out.append({"text": _clean(b["clean"]), "done": int(ym.sum()) >= 5 if roi.size else False})
    return out
def _ext_subtab(boxes, ft, ent, arr):
    mid = " ".join(b["clean"] for b in boxes if 0.16 <= b["ry"] <= 0.85)
    lv_box = next((b for b in boxes if 0.35 <= b["rx"] <= 0.65 and 0.35 <= b["ry"] <= 0.58 and re.fullmatch(r"L[VWUY]\.?\s*\d{1,2}", b["clean"], re.I)), None)
    if "团队信念加成" in ft or "初始粉丝" in mid: tab = "record"
    elif "参赛记录总评分" in mid or ("中继空间" in mid and "等级" in mid): tab = "relay"
    elif lv_box is not None: tab = "level"
    elif ("默认协议" in mid or "当前携带协议" in mid
          or any(re.search(r"L[VWUY]\.?\s*\d{1,2}\s*[^\d\s]", b["clean"], re.I) for b in boxes if b["ry"] < 0.85)): tab = "protocol"
    else: tab = "record"
    bt = " ".join(b["clean"] for b in boxes if b["ry"] >= 0.84)
    ms, ml = re.search(r"评分\s*[|｜Il]?\s*(\d{3,6})", bt or ft), re.search(r"L[VWUY]\.?\s*(\d{1,2})", bt, re.I)
    ps, pl = (_norm_rec(int(ms.group(1))) if ms else 0), (int(ml.group(1)) if ml else 0)
    res = {"tab": tab, "record_score": 0, "challenge_level": 0, "cards": [], "protocols": [], "passive_record_score": ps, "passive_challenge_level": pl}
    if tab == "protocol":
        seen = set()
        for b in boxes:
            m = re.search(r"L[VWUY]\.?\s*(\d{1,3})\s*([^\d\s].*)", b["clean"], re.I)
            if (nm := (_resolve(m.group(2), ent["protocols"], ratio=0.68) if m else "")) and nm not in seen:
                seen.add(nm)
                res["protocols"].append({"name": nm, "level": int(m.group(1)), "rarity": "", "effect": ""})
        mc = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", " ".join(b["clean"] for b in boxes if b["rx"] >= 0.78 and b["ry"] >= 0.85))
        res.update(protocol_used_cap=int(mc.group(1)) if mc else 0, protocol_max_cap=int(mc.group(2)) if mc else 0)
    elif tab == "relay":
        lvs = [b for b in boxes if re.fullmatch(r"等级\s*(\d+)", b["clean"])]
        cbs = [b for b in boxes if 0.18 <= b["rx"] <= 0.82 and 0.62 <= b["ry"] <= 0.76 and re.fullmatch(r"\d{3,6}", b["clean"])]
        seen = set()
        for b in sorted(boxes, key=lambda x: (round(x["ry"], 1), x["rx"])):
            if (not (0.18 <= b["rx"] <= 0.82 and 0.35 <= b["ry"] <= 0.78)
                    or _norm(b["clean"]).upper() in _RELAY_NOISE or re.fullmatch(r"(?:等级\s*\d+|\d+)", b["clean"])):
                continue
            if (nm := _resolve(b["clean"], ent["cards"], ent["card_al"], 0.72)) and nm not in seen:
                seen.add(nm)
                nl = min([lb for lb in lvs if abs(lb["rx"] - b["rx"]) < 0.06 and 0.005 <= b["ry"] - lb["ry"] <= 0.08],
                         key=lambda x: b["ry"] - x["ry"], default=None)
                nc = min([cb for cb in cbs if abs(cb["rx"] - b["rx"]) < 0.06 and 0.008 <= cb["ry"] - b["ry"] <= 0.075],
                         key=lambda x: x["ry"] - b["ry"], default=None)
                res["cards"].append({"name": nm, "level": int(re.search(r"(\d+)", nl["clean"]).group(1)) if nl else 0, "cost": int(nc["clean"]) if nc else 0})
        mr = re.search(r"参赛记录总评分\D{0,4}(\d{3,6})\s*/\s*(\d{4,6})", ft)
        rb = _norm_rec(int(mr.group(2))) if mr else ps
        if ps > 0 and mr and mr.group(2).startswith(str(ps)) and len(mr.group(2)) == len(str(ps)) + 1: rb = ps
        res.update(relay_used_score=int(mr.group(1)) if mr else 0, relay_budget=rb, passive_record_score=rb)
    elif tab == "record":
        rbs, mods, rows = sorted([b for b in boxes if b["rx"] >= 0.72 and 0.32 <= b["ry"] <= 0.96], key=lambda x: x["ry"]), {}, 0
        for lb in rbs:
            if not (mk := next((k for k in _REC_KM if k in lb["clean"]), None)): continue
            rows += 1
            key, mult = _REC_KM[mk]
            mi = re.search(r"([+\-＋－]?\s*\d+(?:\.\d+)?)\s*%?", lb["clean"].replace(mk, ""))
            vs, vb = (mi.group(1).replace(" ", ""), lb) if mi else ("", None)
            if not vs:
                ns = sorted([ob for ob in rbs if ob is not lb and abs(ob["ry"] - lb["ry"]) <= 0.025 and ob["rx"] > lb["rx"]
                             and re.search(r"[+\-＋－]?\s*\d+(?:\.\d+)?", ob["clean"])], key=lambda x: x["rx"])
                if ns and (mv := re.search(r"([+\-＋－]?\s*\d+(?:\.\d+)?)", ns[0]["clean"])): vs, vb = mv.group(1).replace(" ", ""), ns[0]
            if vs:
                vs = vs.translate(str.maketrans("＋－", "+-"))
                nv = float(vs)
                if nv > 0 and not vs.startswith(("+", "-")) and vb is not None:
                    ah, aw = arr.shape[:2]
                    sub = arr[max(0, int(ah * (vb["ry0"] - 0.004))):min(ah, int(ah * (vb["ry1"] + 0.004))),
                              max(0, int(aw * (vb["rx0"] - 0.012))):min(aw, int(aw * (vb["rx1"] + 0.006)))].astype(np.int16)
                    if sub.size and int(((sub[:, :, 0] - sub[:, :, 1]) > 25).sum()) >= max(20, int(((sub[:, :, 1] - sub[:, :, 0]) > 15).sum()) * 2): nv = -nv
                mods[key] = round(nv * mult, 5) if mult != 1.0 else (int(nv) if nv.is_integer() else nv)
        res.update(record_score=ps, record_modifiers=mods, record_mod_rows_found=rows)
    else:
        clv = int(re.search(r"(\d+)", lv_box["clean"]).group(1)) if lv_box else pl
        mc = re.search(r"当前参赛记录评分\D{0,4}(\d{4,6})", ft)
        res.update(challenge_level=clv or pl, passive_record_score=_norm_rec(int(mc.group(1))) if mc else ps)
    return res
def _ext_proto_equip(boxes, ft, ent):
    def _cap(txt):
        for m in re.finditer(r"(\d{1,3})\s*/\s*(\d{1,2})(?!\d)", txt):
            g1, mx = m.group(1), int(m.group(2))
            if 8 <= mx <= 32:
                if 0 <= int(g1) <= mx: return int(g1), mx
                if len(g1) >= 2 and 0 <= int(g1[1:]) <= mx: return int(g1[1:]), mx
        return None
    cp = next((c for b in sorted([x for x in boxes if x["rx"] > 0.44 and x["ry"] > 0.82], key=lambda x: -x["ry"]) if (c := _cap(b["clean"]))), None) or _cap(ft)
    lbs = sorted([b for b in boxes if b["rx"] < 0.45 and b["ry"] >= 0.36], key=lambda x: x["ry"])
    eqb, cns = [b for b in lbs if "已装备" in b["clean"] and b["rx"] < 0.30], [b for b in lbs if 0.33 <= b["rx"] < 0.45 and re.fullmatch(r"\d{1,2}", b["clean"])]
    cards, seen = [], set()
    for b in lbs:
        if b["rx"] < 0.32 and not any(k in b["clean"] for k in ("已装备", "容量")) and (nm := _resolve(b["clean"], ent["protocols"], ratio=0.68)) and nm not in seen:
            seen.add(nm)
            cn = min([o for o in cns if abs(o["ry"] - b["ry"]) <= 0.035], key=lambda o: abs(o["ry"] - b["ry"]), default=None)
            cards.append({"name": nm, "cost": int(cn["clean"]) if cn else 0, "equipped": any(0.0 < b["ry"] - eb["ry"] < 0.08 for eb in eqb)})
    rbs, rt = [b for b in boxes if b["rx"] > 0.44], " ".join(b["clean"] for b in boxes if b["rx"] > 0.44)
    bb = [b for b in rbs if b["rx"] > 0.65 and 0.68 <= b["ry"] <= 0.90]
    det_eq = any("已装备" in b["clean"] or "卸下" in b["clean"] for b in bb) or (not any("装备" in b["clean"] for b in bb) and any("已装备" in b["clean"] for b in rbs))
    dp = {}
    for pool in (rbs, boxes):
        if dp: break
        for b in pool:
            if (m := re.search(r"L[VWUY]\.?\s*(\d{1,2})\s*(.+)", b["clean"], re.I)) and (nm := _resolve(m.group(2), ent["protocols"], ratio=0.62)):
                dp = {"name": nm, "level": int(m.group(1)), "cost": 0, "equipped": det_eq}
                break
        if not dp:
            for lb in [x for x in pool if re.fullmatch(r"L[VWUY]\.?\s*(\d{1,2})", x["clean"], re.I)]:
                for rb in sorted([x for x in pool if abs(x["ry"] - lb["ry"]) <= 0.05 and x["rx"] > lb["rx"]], key=lambda x: x["rx"] - lb["rx"]):
                    if (nm := _resolve(rb["clean"], ent["protocols"], ratio=0.62)):
                        dp = {"name": nm, "level": int(re.search(r"(\d+)", lb["clean"]).group(1)), "cost": 0, "equipped": det_eq}
                        break
                if dp: break
    if dp:
        md = re.search(r"技能容量占用\D{0,4}(\d{1,2})", rt) or re.search(r"技能容量占用\D{0,4}(\d{1,2})", ft)
        dp["cost"] = int(md.group(1)) if md else next((c["cost"] for c in cards if c["name"] == dp["name"] and c["cost"] > 0), 0)
    return {"used_cap": cp[0] if cp else 0, "max_cap": cp[1] if cp else 16, "cards": cards, "detail_protocol": dp}
def _ext_schedule(boxes, ft, ent, arr):
    sb = next((b for b in boxes if b["rx"] < 0.35 and 0.16 <= b["ry"] <= 0.38 and re.search(r"\d{1,3}\s*/\s*100", b["clean"])), None)
    row_t = " ".join(b["clean"] for b in sorted([x for x in boxes if x["rx"] < 0.35 and sb and abs(x["ry"] - sb["ry"]) <= 0.025], key=lambda x: x["rx"]))
    sm = [int(m.group(1)) for m in re.finditer(r"(\d{1,3})\s*/\s*100", row_t or ft) if 0 <= int(m.group(1)) <= 100]
    sc, sn = (sm[0], sm[1]) if len(sm) >= 2 else (
        (0, sm[0]) if (sm and re.search(r"[>》〉→›»]\s*\d{1,3}\s*/\s*100", row_t)) else ((sm[0], sm[0]) if sm else (0, 0)))
    is_pv, cnm = (sn != sc) or bool(re.search(r"[>》〉→›»]", row_t)), ""
    nc = [(n, b) for b in boxes if b["rx"] < 0.35 and 0.08 <= b["ry"] <= 0.32 and "/100" not in b["clean"]
          and (n := _fuzzy(b["clean"], ent["characters"], ent["char_al"], 0.62))]
    if nc: cnm = min(nc, key=lambda x: abs(sb["ry"] - x[1]["ry"]) if sb else x[1]["ry"])[0]
    elif sb is not None:
        h, w = arr.shape[:2]
        crop = arr[max(0, int(h * (sb["ry0"] - 0.072))):max(2, int(h * (sb["ry0"] - 0.002))), max(0, int(w * 0.008)):min(w, int(w * 0.22))]
        if min(crop.shape[:2]) > 8:
            ck = ("sch_nm", (cv2.resize(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), (24, 12)) >> 3).tobytes())
            if ck not in _HDR_CACHE:
                t_nm = _fuzzy(ocr_rec_line(crop)[0], ent["characters"], ent["char_al"], 0.58)
                if not t_nm and crop.mean() > 165:
                    g = np.clip((cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32) - 210.0) * 5.0 + 128.0, 0, 255).astype(np.uint8)
                    t_nm = _fuzzy(ocr_rec_line(cv2.cvtColor(g, cv2.COLOR_GRAY2RGB))[0], ent["characters"], ent["char_al"], 0.55)
                if len(_HDR_CACHE) > 256: _HDR_CACHE.clear()
                _HDR_CACHE[ck] = t_nm
            cnm = _HDR_CACHE[ck]
    def _lstat(lbl):
        lb = next((b for b in boxes if b["rx"] < 0.30 and 0.45 <= b["ry"] <= 0.66 and lbl in b["clean"]), None)
        ns = sorted([b for b in boxes if lb and abs(b["rx"] - lb["rx"]) < 0.04
                     and 0.005 < b["ry"] - lb["ry"] < 0.055 and re.fullmatch(r"\d{1,4}", b["clean"])], key=lambda b: b["ry"])
        return int(ns[0]["clean"]) if ns else 0
    cap_re = r"直播[^\d≤<＜≦=]{0,4}\d?\s*[≤<＜≦=]\s*([1-4])"
    mc = re.search(cap_re, " ".join(b["clean"] for b in boxes if b["rx"] > 0.72 and 0.45 <= b["ry"] <= 0.72)) or re.search(cap_re, ft)
    plans, ph = [], next((b for b in boxes if b["rx"] < 0.25 and 0.55 <= b["ry"] <= 0.80 and "今日安排" in b["clean"]), None)
    if ph:
        for pc in sorted([b for b in boxes if b["rx"] < 0.26 and 0.015 < b["ry"] - ph["ry"] < 0.095], key=lambda x: x["rx"]):
            hp = "休息" if "休息" in pc["clean"] else (
                _resolve(pc["clean"], _TR_NAMES, ent["tr_al"], 0.72) or _resolve(pc["clean"], ent["streams"], ent["st_al"], 0.68))
            if hp and hp not in plans: plans.append(hp)
    tr_rates, hdrs = {}, sorted([(b["ry"], t) for t in _TR_NAMES if (b := next((x for x in boxes if 0.45 <= x["rx"] <= 0.85 and t in x["clean"]), None))])
    for i, (hy, tn) in enumerate(hdrs):
        ye = hdrs[i + 1][0] - 0.01 if i + 1 < len(hdrs) else 0.99
        vs = [int(b["clean"]) for b in sorted([x for x in boxes if 0.52 <= x["rx"] <= 0.80 and hy + 0.03 < x["ry"] < ye
              and re.fullmatch(r"\d{1,3}", x["clean"])], key=lambda x: (round(x["ry"], 2), x["rx"]))]
        if len(vs) >= 3: tr_rates[tn] = vs[:3]
    streams = []
    for rb in sorted([b for b in boxes if 0.50 <= b["rx"] <= 0.80 and "直播要求" in b["clean"]], key=lambda x: x["ry"]):
        tc = sorted([b for b in boxes if rb["rx0"] - 0.02 <= b["rx"] <= rb["rx0"] + 0.24
                     and 0.015 < rb["ry"] - b["ry"] < 0.085], key=lambda x: rb["ry"] - x["ry"])
        if not tc or not (title := _resolve(re.sub(r"(?:[+＋]\s*\d+|[+＋★☆✨🔥])", "", tc[0]["clean"]), ent["streams"], ent["st_al"], 0.60)): continue
        band = [b for b in boxes if rb["rx0"] - 0.02 <= b["rx"] <= min(0.84, rb["rx0"] + 0.26) and rb["ry"] <= b["ry"] <= rb["ry"] + 0.16]
        fans = pt = 0
        for cb in band:
            if cb["clean"].startswith("+") and (ds := re.sub(r"\D", "", cb["clean"])):
                v = int(ds)
                if v >= 1000 and not fans: fans = v
                elif 200 <= v < 1000 and not pt: pt = v
        streams.append({"title": title, "stress": 0, "fans": fans, "pt": pt, "card": "", "reqs": {}, "unmet_count": 0,
                        "common_bonus": [0, 0, 0], "host_bonus": [0, 0, 0], "is_hot": any("火爆" in b["clean"] for b in band)})
    return {
        "character": cnm, "stress_cur": sc, "stress_next": sn, "stress_bar_est": None, "is_preview": is_pv,
        "will": _lstat("意志"), "logic": _lstat("逻辑"), "sense": _lstat("感知"), "current_plan": plans[0] if plans else "",
        "current_plans": plans, "stream_cap_ui": int(mc.group(1)) if mc else 0, "scheduled_slots": [], "avatar_talents": [],
        "sub_mode": "train" if tr_rates else ("stream" if streams else "overview"), "streams": streams,
        "trainings": list(tr_rates.keys()), "train_rates": tr_rates, "has_mercenary_opt": False,
    }
def extract_screen_state(img, known_entities=None):
    t0, ent = time.perf_counter(), _entities(known_entities)
    raw = np.asarray(img.convert("RGB") if hasattr(img, "convert") and img.mode != "RGB" else img)
    thumb = np.ascontiguousarray(raw[::max(1, raw.shape[0] // 18), ::max(1, raw.shape[1] // 32)][:18, :32])
    esig = (len(ent["card_shapes"]), len(ent["card_icons"]), len(ent["characters"]), len(ent["protocols"]), len(ent["core_boxes"]), ent["skip_av"])
    with _VP_LOCK:
        vt = _VP_CACHE.get("thumb")
        if _VP_CACHE.get("sig") == esig and vt is not None and int(cv2.absdiff(thumb, vt).max()) <= 1:
            st = copy.deepcopy(_VP_CACHE["state"])
            st["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            return st
    if (s1 := _try_stage1_corebox(raw, ent, t0)) is not None:
        st = {**_empty_state(s1["scene"], "", s1["top_bar"], [], []), **s1}
        with _VP_LOCK: _VP_CACHE.update(sig=esig, thumb=thumb, state=copy.deepcopy(st))
        return st
    rgb, _ = normalize_game_viewport(img)
    arr = raw if (rgb.size == (raw.shape[1], raw.shape[0])) else np.asarray(rgb)
    dk = (rgb.size, (cv2.resize(arr[::8, ::8], (32, 18)) >> 2).tobytes())
    with _VP_LOCK: raw_bs = _DET_CACHE.get(dk)
    if raw_bs is None:
        raw_bs = ocr_detect_and_read(rgb, max_side=960, box_thresh=0.45, min_score=0.45)
        with _VP_LOCK:
            if len(_DET_CACHE) > 64: _DET_CACHE.clear()
            _DET_CACHE[dk] = raw_bs
    boxes, _ = _filter_hud_boxes(raw_bs)
    ft, (sat_m, sat_f) = " ".join(b["clean"] for b in boxes), _sat_stats(arr)
    scene, sk = _classify_scene_detail(boxes, ft, ent, float(arr[::8, ::8].mean()) if arr.size else 0.0, sat_m, sat_f)
    st = _empty_state(scene, sk, (tb := _parse_top_bar(boxes, ft)), _parse_objs(arr, boxes), [])
    if scene == "TEAM_BOARD_SUBTAB": st["team_board_subtab"] = _ext_subtab(boxes, ft, ent, arr)
    elif scene == "PROTOCOL_EQUIP": st["protocol_equip"] = _ext_proto_equip(boxes, ft, ent)
    elif scene == "CHAR_SCHEDULE": st["schedule"] = _ext_schedule(boxes, ft, ent, arr)
    elif scene == "BASE_DAILY": st["base_daily"] = {"ready_depart": "准备出发" in ft}
    elif scene == "TEAM_BOARD":
        ms, ml = re.search(r"评分\s*[|｜Il]?\s*(\d{3,6})", ft), re.search(r"L[VWUY]\.?\s*(\d{1,2})", ft, re.I)
        seen_m, mems = set(), []
        for b in sorted(boxes, key=lambda x: x["rx"]):
            if b["rx"] < 0.78 and (nm := _fuzzy(b["clean"], ent["characters"], ent["char_al"], 0.68)) and nm not in seen_m:
                seen_m.add(nm)
                mems.append({"name": nm, "will": 0, "logic": 0, "sense": 0, "stress": 0, "is_captain": len(mems) == 0, "talents": {}})
        st["team_board"] = {"captain": mems[0]["name"] if mems else "", "members": mems[:4], "team_talents": {}, "captain_buff": {"name": "", "effect": ""},
                            "passive_record_score": _norm_rec(int(ms.group(1))) if ms else 0, "passive_challenge_level": int(ml.group(1)) if ml else 0}
    elif scene == "COMBAT_STYLE":
        mw = re.search(r"意志\D{0,3}(\d{2,4})", ft)
        st["combat_style"] = {"character": "", "will": int(mw.group(1)) if mw else 0, "board_card_attrs": {},
                              "styles": [{"name": s, "active": False, "attr": ""} for s in ent["styles"] if s in ft]}
    elif scene == "QUEUE_STRATEGY":
        ls = [s for b in boxes if b["rx"] < 0.50 for s in _ST_ALL if s in b["clean"]]
        rs = [s for b in boxes if b["rx"] >= 0.50 for s in _ST_ALL if s in b["clean"]]
        st["queue_strategy"] = {"round_label": "", "burst_rule": "", "our_strategy": ls[0] if ls else "",
                                "enemy_first_strategy": rs[0] if rs else "", "our_rating": 0, "enemy_rating": 0,
                                "slots": [], "enemy_members": [], "intel_lines": [b["clean"] for b in boxes if len(b["clean"]) >= 6][:6]}
    elif scene == "PRE_RUN_OVERVIEW":
        ms, ml = re.search(r"评分\s*[|｜Il]?\s*(\d{3,6})", ft), re.search(r"L[VWUY]\.?\s*(\d{1,2})", ft, re.I)
        st["pre_run_overview"] = {"record_score": _norm_rec(int(ms.group(1))) if ms else 0, "challenge_level": int(ml.group(1)) if ml else 0, "protocols": []}
    elif scene == "PRE_RUN_ROSTER": st["pre_run_roster"] = {"candidates": [n for n in ent["characters"] if n in ft], "is_breakthrough": "突破预览" in ft}
    elif scene == "PRE_RUN_RELAY": st["pre_run_relay"] = {"cards": [{"name": n, "level": 1} for n in ent["cards"] if n in ft][:12]}
    elif scene == "PROTOCOL_WAREHOUSE":
        st["protocol_warehouse"] = {"is_detail": "主要技能" in ft, "protocols": [{"name": n, "level": 1} for n in ent["protocols"] if n in ft][:8]}
    elif scene == "CARD_UPGRADE":
        st["card_upgrade"] = {"shop_level": tb["shop_level"], "limit_level": tb["shop_level"], "pt": tb["pt"],
                              "cards": [{"name": n, "level": 1, "icon_code": ""} for n in ent["cards"] if n in ft][:12]}
    st["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    with _VP_LOCK: _VP_CACHE.update(sig=esig, thumb=thumb, state=copy.deepcopy(st))
    return st
