# -*- coding: utf-8 -*-
"""VCS v1.1.4 pure-local offline vision extractor (PP-OCRv5 ONNX + NumPy/PIL).

Pure-local offline vision extractor built solely on onnxruntime, NumPy, and Pillow.
Designed for both clean screenshots and real laptop photos (16:9, 16:10, 21:9,
cropped/zoomed) of Virtual Circle (虚环).
"""

from __future__ import annotations

import base64
import difflib
import re
import time
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from ocr_engine import (
    np_border_clear,
    np_connected_components,
    np_morph_close,
    np_morph_erode,
    ocr_detect_and_read,
    ocr_rec_batch,
    ocr_rec_line,
    strip_cjk_spaces,
)

# ---------------------------------------------------------------------------
# Entity defaults & OCR typo normalization
# ---------------------------------------------------------------------------

DEFAULT_CHARACTERS: tuple[str, ...] = (
    "星瞳", "七海Nana7mi", "雪糕cheese", "东爱璃Lovely", "早稻叽", "雫るる",
    "宣小纸不怕火", "恬豆", "恬豆发芽了", "折原露露", "扇宝", "珈乐", "贝拉", "嘉然", "乃琳", "向晚",
    "阿梓", "小可学妹", "露早GOGO", "柚恩不加糖", "莞儿睡不醒", "米诺",
    "虞莫", "永雏塔菲", "东雪莲", "明前奶绿", "步玎Pudding", "希维Sybil", "千幽Chiyuu",
    "白神遥Haruka", "伊万酱哒油",
)
DEFAULT_CARDS: tuple[str, ...] = (
    # All 58 official cards (91101..94402) + protocol/legacy alias 大厂人脉
    "钢铁意志", "逻辑防卫", "感知防线", "意志避险", "逻辑走位", "直觉闪身",
    "意志武器", "逻辑瞄准", "洞察要害", "大发明家", "意志轰炸", "锋利逻辑", "洞察破绽",
    "精准格挡", "全防住了", "狮子防守", "全面戒备", "灵活走位", "摸头闪避", "无法选中", "自在极意",
    "心眼", "意念合一", "会心一击", "奖池叠加", "痛击弱点", "记仇", "磨刀石", "放手一搏",
    "抱头蹲防", "心之壁", "同社情", "钓鱼", "提前待机", "逃跑路线", "掌控节奏", "连吃带拿",
    "小巧思", "贴贴", "讨口子王", "绝对专注", "高能时刻", "正面压制", "联动", "先手必胜",
    "暴言", "中门对狙", "鲸落", "限流", "年功序列",
    "不内耗", "受击反馈", "闪闪发光", "加厚钢板", "热血组合技", "上嘴脸", "情绪雪崩", "战歌起",
    "大厂人脉",
)
DEFAULT_CORE_BOXES: tuple[str, ...] = ("三角进攻", "村好剑", "合锋破阵", "区域骑士", "聚光灯")
DEFAULT_STYLES: tuple[str, ...] = (
    "心之渊", "鲨之海", "七杀", "破军", "铃音", "电音", "雏之翼", "菲之剑", "砥牙", "武牙",
    "铁壁", "霸摔", "战豆", "奶豆", "圣恩", "王道", "不灭之塔", "至高之塔",
    "大馋麂子", "好大哥", "运筹帷幄", "以身入局", "怠惰之罪", "贪婪之罪",
    "傻子前辈", "幸运豹豹", "不灭之纸", "冲锋之骑", "街斗士",
)
DEFAULT_STREAMS: tuple[str, ...] = (
    "弹唱歌会", "外卖判官", "Boss挑战", "练琴回", "主题歌会", "特别演出",
    "演奏回", "烤棉花糖", "清唱专场", "DD歌会", "游戏直播", "杂谈回", "歌回", "舞蹈回",
    "天台歌会", "女团团综", "速通挑战", "比赛解说", "灯光秀", "热门网游",
)
DEFAULT_TRAININGS: tuple[str, ...] = ("体能训练", "策略训练", "表演训练")
DEFAULT_PROTOCOLS: tuple[str, ...] = (
    "好好吃饭", "奇迹杯", "宏观调整", "天师Master", "“约会”邀请", "雇佣兵",
    "特饮配方", "轮值队长模式", "拜把子", "感情漩涡", "难忘假日", "星想事成", "灵感爆发",
    "大发明家", "讨口子王", "妙手回春", "悟道", "管不到我", "睡过头了对不起", "露出狍形",
    "命运转盘", "小保底", "黑暗决斗", "专注模式", "摸鱼技巧", "当场逮捕", "神之一手",
    "反方向的钟", "白手起家", "你不准说话", "一次买够", "平地摔", "史低促销", "合宿集训",
    "状态绝佳", "黑幕", "准点下班", "懒人懒福", "小众服饰店", "处处D", "耻辱下播",
)

CHAR_ALIASES: dict[str, str] = {
    "雪糕": "雪糕cheese", "雪糕ch": "雪糕cheese", "cheese": "雪糕cheese",
    "七海": "七海Nana7mi", "nana7mi": "七海Nana7mi",
    "东爱璃": "东爱璃Lovely", "lovely": "东爱璃Lovely",
    "早稻": "早稻叽", "早稻矶": "早稻叽", "早稻机": "早稻叽",
    "宣小纸": "宣小纸不怕火", "永维塔菲": "永雏塔菲", "永雏塔非": "永雏塔菲",
    "零るる": "雫るる", "雫": "雫るる", "露露": "折原露露",
    "恬豆": "恬豆发芽了", "白神遥": "白神遥Haruka", "伊万": "伊万酱哒油",
}
CARD_ALIASES: dict[str, str] = {
    "禰击弱点": "痛击弱点", "痛雷弱点": "痛击弱点", "逄利逻辑": "锋利逻辑",
    "无氵去选中": "无法选中", "志轰炸": "意志轰炸", "意志麦炸": "意志轰炸",
    "意志秀炸": "意志轰炸", "音主车炸": "意志轰炸", "纲铁意志": "钢铁意志",
    "高能时划": "高能时刻", "意志游险": "意志避险", "意志冠险": "意志避险",
    "意志避队": "意志避险", "意志避": "意志避险", "口厂人脉": "大厂人脉",
    "心限": "心眼", "具言": "暴言", "民言": "暴言", "高能时死": "高能时刻",
    "上嘴验": "上嘴脸", "中门对祖": "中门对狙", "战歌超": "战歌起",
    "加厚钢扳": "加厚钢板", "绝对专主": "绝对专注", "同社清": "同社情", "记忧": "记仇",
}
CORE_BOX_ALIASES: dict[str, str] = {"村好钊": "村好剑", "村好釗": "村好剑", "村好刻": "村好剑"}
STREAM_ALIASES: dict[str, str] = {
    "ddü会": "DD歌会", "dd歌": "DD歌会", "清唱": "清唱专场", "演奏": "演奏回",
    "演奥回": "演奏回", "演赛回": "演奏回", "烤棉": "烤棉花糖", "棉花糖": "烤棉花糖",
    "弹唱": "弹唱歌会", "外卖": "外卖判官", "boss": "Boss挑战", "boss战": "Boss挑战",
    "练琴": "练琴回", "主题歌": "主题歌会", "特别演": "特别演出",
    "热门网": "热门网游", "网游": "热门网游",
}
_STREAM_CANON_REQS: dict[str, tuple[str, ...]] = {
    "演奏回": ("舞",),
    "烤棉花糖": ("杂",),
    "清唱专场": ("歌",),
    "练琴回": ("歌",),
    "弹唱歌会": ("歌",),
}
TRAINING_ALIASES: dict[str, str] = {"体能": "体能训练", "策略": "策略训练", "略训练": "策略训练", "表演": "表演训练", "演训练": "表演训练"}

_PUNCT_RE = re.compile(r"[\s·•.,，。:：;；!！?？\"'“”‘’()（）\[\]【】<>《》/\\|_\-~`]+")
_HUD_TOKEN_RE = re.compile(
    r"(?:VCS\s*[/I\\|]*\s*HUD|OVCS|ST[AE]NDY|STEADY|OVERDRIVE|TEAM[_\s]*BOARD[_\s]*SUBTAB"
    r"|\[?(?:TEAM[_\s]*BOARD|SHOP[_\s]*CORE[_\s]*BOX|CORE[_\s]*BOX|CHAR[_\s]*SCHEDULE)\]?"
    r"|建[档碗]|\d/\d.*(?:参赛队伍|中继空间|协议)|下一步点底栏|请依次补点|已记录"
    r"|【选了谁】|【参赛队伍】|【参赛记录】|【中继心得】|【挑战等级】|【本局协议】|【默认协议】"
    r"|【协议库|【芯盒[·•]|【先点顶栏|【开格|【摆人?3/3|【放卡】|【直播[人选]|【训练与排班】|【晚间"
    r"|【团队(?:看板|石板)|团队石板|已在数据库|青框=点开|预计[★☆]\d+|在盘格挡卡|总同播上限"
    r"|免费退格|重新规划可提战力|全局最优[·•]余|已扫\d+场|距\d+格\d+差|明可播|晚间[:：]情绪"
    r"|教程\s*AUTO|AUTO\s*[:：]\s*(?:ON|OFF)|底牌.{0,2}收起|^\s*教程\s*$"
    r"|F6\s*录|录库.*云端|F8\s*自动|F9\s*快照|F10\s*隐|F11\s*折|API\s*Key|云端深[问间]|本地毫秒"
    r"|队[长]?/协议|阵容/才艺|芯盒/星[数效]|有程/敌情|首推【|缺1要求|目标[已日]达标|可双排"
    r"|少上2名主力|2[×x]2空位|白嫖免费|回收卖卡|三段论[：:]|左上[（(]1?行"
    r"|^\d{3,4}m[s5]$|^底牌收起$|^收起$|^底牌$|^稳健$|^激进$|^隐身$|^折叠$|^A:ON$|^AUTO\)"
    r"|^\d\s*[锁创员剑页].*[锁创员剑页]$|^123456$|解锁[（(]\d+/\d+|优选[（(]|^买\[已有\])",
    re.I,
)
_HUD_START_RE = re.compile(r"(?:VCS\s*[/I\\|]*\s*HUD|OVCS|STEADY|教程\s*AUTO|AUTO\s*[:：]\s*(?:ON|OFF)|A:ON.*底牌|底牌.{0,2}收起)", re.I)
_HUD_END_RE = re.compile(r"(?:F11\s*折|F10\s*隐.*F11|F[89].*F1[01]|F8\s*自动|^AUTO\)$)", re.I)
_UI_REJECT_WORDS = ("等级", "限流", "高能时刻", "训练", "直播", "休息", "心得", "商店", "参赛", "中继", "协议", "挑战", "刷新", "回收", "确认", "选择", "队伍", "看板", "情报", "NONE", "COACH", "PACK")
_RELAY_NOISE_SET = {"NONE", "PACKUNIT", "PACKBNIT", "PACK", "ASSOCIATION", "VIRTUALCIRCLE", "TEAMBOARD", "COACH", "RELAYSPACE", "中继空间"}


def _norm_cmp(s: str) -> str:
    return _PUNCT_RE.sub("", s or "").lower()


def _clean_text(raw: str) -> str:
    return strip_cjk_spaces(raw or "").strip("[]【】()（）·•.,，。:：;；!！?？\"'“”‘’|/\\-_~` ")


def _norm_digits(s: str) -> str:
    return (s or "").translate(str.maketrans("Oo〇DIl|!", "00001111"))


def _is_hud_text(s: str) -> bool:
    return bool(_HUD_TOKEN_RE.search(s or ""))


def _filter_hud_boxes(boxes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[tuple[float, float, float, float]]]:
    """Drop OCR boxes belonging to a captured VCS HUD overlay window.

    Returns (filtered_boxes, hud_rects) with tight margins so adjacent right-panel
    UI tabs (e.g. 装备心得 / 意志避险 on ee1b0986) are never swallowed.
    """
    if not boxes:
        return [], []
    starts = [b for b in boxes if _HUD_START_RE.search(b["clean"])]
    ends = [b for b in boxes if _HUD_END_RE.search(b["clean"])]
    hud_rects: list[tuple[float, float, float, float]] = []
    if starts and ends:
        for sb in starts:
            cands = [
                eb for eb in ends
                if eb["ry0"] > sb["ry0"] + 0.04 and eb["ry0"] - sb["ry0"] < 0.88
                and eb["rx1"] > sb["rx0"] - 0.14 and eb["rx0"] < sb["rx1"] + 0.30
            ]
            if cands:
                eb = min(cands, key=lambda x: x["ry0"] - sb["ry0"])
                x0 = min(sb["rx0"], eb["rx0"]) - 0.012
                y0 = sb["ry0"] - 0.018
                x1 = max(sb["rx1"], eb["rx1"], x0 + 0.22) + 0.010
                y1 = eb["ry1"] + 0.012
                # Expand right edge ONLY for explicit HUD-text lines inside this vertical band
                for b in boxes:
                    if y0 <= b["ry"] <= y1 and _is_hud_text(b["clean"]) and b["rx0"] < min(x0 + 0.36, x1 + 0.12):
                        x1 = max(x1, b["rx1"] + 0.006)
                hud_rects.append((x0, y0, x1, y1))

    out: list[dict[str, Any]] = []
    for b in boxes:
        if _is_hud_text(b["clean"]):
            continue
        if any(x0 <= b["rx"] <= x1 and y0 <= b["ry"] <= y1 for x0, y0, x1, y1 in hud_rects):
            continue
        out.append(b)
    return out, hud_rects


def _resolve_known(raw: str, known: list[str] | tuple[str, ...], aliases: dict[str, str] | None = None, min_ratio: float = 0.72) -> str:
    """Resolve raw OCR strictly to a known entity name; return '' on miss."""
    cleaned = _clean_text(raw)
    if not cleaned:
        return ""
    norm = _norm_cmp(cleaned)
    if not norm:
        return ""
    for cand in known:
        if _norm_cmp(cand) == norm:
            return cand
    if aliases:
        for al, target in aliases.items():
            if _norm_cmp(al) == norm:
                return target
    best_c, best_s = "", min_ratio
    for cand in known:
        cn = _norm_cmp(cand)
        if len(cn) < 2 or len(norm) < 2:
            continue
        if abs(len(norm) - len(cn)) > max(1, int(len(cn) * 0.35)):
            continue
        sc = difflib.SequenceMatcher(None, norm, cn).ratio()
        if sc >= best_s:
            best_s, best_c = sc, cand
    return best_c


def _resolve_text(raw: str, known: list[str] | tuple[str, ...], aliases: dict[str, str] | None = None, min_ratio: float = 0.72) -> str:
    cleaned = _clean_text(raw)
    if not cleaned:
        return ""
    hit = _resolve_known(cleaned, known, aliases=aliases, min_ratio=min_ratio)
    return hit or cleaned


def _fuzzy_find(text: str, candidates: list[str] | tuple[str, ...], aliases: dict[str, str] | None = None, min_ratio: float = 0.56) -> str:
    norm = _norm_cmp(text)
    if not norm:
        return ""
    for cand in candidates:
        cn = _norm_cmp(cand)
        if cn and cn == norm:
            return cand
    if aliases:
        for al in sorted(aliases, key=len, reverse=True):
            an = _norm_cmp(al)
            if an and an in norm:
                return aliases[al]
    for cand in candidates:
        cn = _norm_cmp(cand)
        if len(cn) >= 2 and (cn in norm or (len(norm) >= 2 and norm in cn)):
            return cand
    best_c, best_s = "", min_ratio
    for cand in candidates:
        cn = _norm_cmp(cand)
        if cn:
            sc = difflib.SequenceMatcher(None, norm, cn).ratio()
            if sc > best_s:
                best_s, best_c = sc, cand
    return best_c


def _known_entities(gamedata: dict[str, Any] | None) -> dict[str, list[str]]:
    db = gamedata if isinstance(gamedata, dict) else {}
    def _merge(base: tuple[str, ...], key: str) -> list[str]:
        out = list(base)
        for k in (db.get(key) or {}):
            if k and k not in out:
                out.append(k)
        return out
    return {
        "characters": _merge(DEFAULT_CHARACTERS, "characters"),
        "cards": _merge(DEFAULT_CARDS, "cards"),
        "core_boxes": _merge(DEFAULT_CORE_BOXES, "core_boxes"),
        "protocols": _merge(DEFAULT_PROTOCOLS, "protocols"),
    }


def _match_character_name(raw: str, chars: list[str]) -> str:
    cleaned = _clean_text(raw)
    if not cleaned:
        return ""
    if "雫" in cleaned or cleaned.startswith("零る"):
        return "雫るる"
    if "永维" in cleaned or "永雏" in cleaned:
        return "永雏塔菲"
    if cleaned in CHAR_ALIASES:
        return CHAR_ALIASES[cleaned]
    low = cleaned.lower()
    if any(w in low for w in ("teamboar", "teamboard", "coach", "virtual", "circle", "packunit", "relay")):
        return ""
    if any(k in cleaned for k in ("演奏回", "歌会", "专场", "判官", "棉花糖", "练琴", "演出", "训练", "直播", "休息", "粉丝", "积分", "意志", "逻辑", "感知", "上次安排", "总览", "技能", "芯盒", "心盒")):
        return ""
    if "+" in cleaned or "＋" in cleaned or "/" in cleaned:
        return ""
    # Reject pure-ASCII OCR watermarks (known aliases already matched above)
    if re.fullmatch(r"[A-Za-z0-9_.\-\s]+", cleaned):
        return ""
    m = _fuzzy_find(cleaned, chars, CHAR_ALIASES, min_ratio=0.60)
    if m:
        return m
    return ""


# ---------------------------------------------------------------------------
# Pure-NumPy binary bitmap templates (16x16 talent icons, 12x16 digits)
# ---------------------------------------------------------------------------

def _hex_bm(rows: tuple[str, ...], width: int) -> np.ndarray:
    arr = np.zeros((len(rows), width), dtype=np.uint8)
    for r, hstr in enumerate(rows):
        val = int(hstr, 16)
        for c in range(width):
            if (val >> (width - 1 - c)) & 1:
                arr[r, c] = 1
    return arr


_TALENT_ORDER: tuple[str, ...] = ("歌", "舞", "游", "杂")
_TALENT_TMPLS: dict[str, np.ndarray] = {
    k: _hex_bm(v, 16) for k, v in {
        "歌": ("1ff0","1ff0","07e0","07e0","1ff0","1ff0","9ff0","dff3","dff3","dff3","cfe3","fffe","03c0","03c0","07e0","1ff0"),
        "舞": ("00c0","03e0","03f0","c3f6","f1c6","7e87","1fff","07fe","0ff0","0ff8","1ff8","3ff8","3ffc","3ffc","3ff8","00f0"),
        "游": ("3ffc","7ffe","7ffe","7fff","ffff","fff7","ffe3","c7e3","c7e3","ffe3","fff3","ffff","7fff","7c3e","7c1e","381c"),
        "杂": ("ffff","fe7f","fc3f","fc3f","fc3f","f81f","f81f","f81f","f00f","f3cf","f3cf","ffff","7ffe","1c00","1800","1000"),
    }.items()
}
_DIGIT_TMPLS: dict[int, np.ndarray] = {
    k: _hex_bm(v, 12) for k, v in {
        0: ("1f8","7fc","7fc","7fe","f0f","f0f","f0f","f0f","f0f","f0f","f0f","f0f","79e","7fe","7fe","3fc"),
        1: ("01f","03f","0ff","1ff","fff","fff","07f","07f","03f","03f","03f","03f","03f","03f","03f","07f"),
        2: ("1f8","3fe","3fe","7fe","f0e","f0e","e0e","01e","03e","0fc","3f0","7e0","7fe","fff","fff","fff"),
        3: ("1f8","3fc","7fe","79e","70e","f1e","07e","0fc","0fe","61f","e0f","f0f","f9f","7fe","3fc","0f0"),
        4: ("018","01c","07e","0fe","0fe","1fe","7fe","79e","73e","f7e","fff","fff","03e","01e","01c","018"),
        5: ("7fe","fff","fff","fc8","f80","ffc","ffe","fff","e1f","00f","00f","c1f","f1f","fff","fff","7fe"),
        6: ("0f8","3fc","7fc","71c","e00","c00","dfc","ffe","f1f","e07","e07","f07","70e","7fe","3fc","1f8"),
        7: ("fff","fff","fff","00f","00e","01e","03c","038","078","070","0f0","0e0","1e0","1c0","1c0","1c0"),
        8: ("060","3fc","79e","60e","e06","706","78c","3fe","31f","307","707","706","786","7ce","3fc","0e0"),
        9: ("1f8","3fc","7fe","70e","e07","e07","f0f","7ff","3ff","007","006","00e","31c","7fc","3f8","1f0"),
    }.items()
}


def _resize_mask(mask: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    im = Image.fromarray((mask.astype(np.uint8) * 255), mode="L").resize(size, Image.Resampling.BILINEAR)
    return (np.asarray(im) >= 120).astype(np.uint8)


def _classify_talent_glyph(mask_tight: np.ndarray) -> tuple[str, float]:
    if mask_tight.size == 0 or int(mask_tight.sum()) < 8:
        return "", 0.0
    th, tw = mask_tight.shape
    ar = tw / float(max(1, th))
    t16 = _resize_mask(mask_tight, (16, 16))
    fill = float(t16.mean())
    hn, _, hs, _ = np_connected_components(1 - t16, connectivity=4)
    holes = sum(
        1 for hi in range(1, hn)
        if hs[hi][0] > 0 and hs[hi][1] > 0
        and hs[hi][0] + hs[hi][2] < 16 and hs[hi][1] + hs[hi][3] < 16
        and hs[hi][4] >= 2
    )
    center_hole = 1.0 - float(t16[3:10, 5:11].mean())
    bot_right_empty = float(t16[13:16, 8:16].mean()) < 0.20

    t_flat = t16.astype(np.float32).ravel()
    t_norm = float(np.linalg.norm(t_flat)) + 1e-6
    scores: dict[str, float] = {}
    for label, tmpl in _TALENT_TMPLS.items():
        inter = float((t16 & tmpl).sum())
        union = float((t16 | tmpl).sum())
        iou = inter / union if union > 0 else 0.0
        m_flat = tmpl.astype(np.float32).ravel()
        cos = float(np.dot(t_flat, m_flat) / (t_norm * (float(np.linalg.norm(m_flat)) + 1e-6)))
        sc = iou * 0.55 + cos * 0.45
        if label == "游":
            sc += (0.22 if ar >= 1.25 else (-0.18 if ar <= 1.05 else 0.0)) + (0.08 if fill >= 0.68 else 0.0) + (0.08 if holes >= 2 else 0.0)
        elif label == "杂":
            sc += (0.12 if 0.86 <= ar <= 1.25 else (-0.18 if ar < 0.78 or ar > 1.40 else 0.0)) + (0.18 if center_hole >= 0.55 else 0.0) + (0.08 if bot_right_empty else 0.0) + (0.06 if holes >= 1 else 0.0)
        elif label == "歌":
            sc += (0.18 if ar <= 0.77 else (-0.18 if ar >= 0.92 else 0.0)) + (0.08 if float(t16[10:13, :].mean()) >= 0.62 and float(t16[12:16, :4].mean()) <= 0.18 else 0.0)
        elif label == "舞":
            sc += (0.12 if 0.76 <= ar <= 1.06 else (-0.20 if ar >= 1.30 else 0.0)) + (0.10 if float(t16[0:3, 5:11].mean()) >= 0.35 and float(t16[10:15, 2:14].mean()) >= 0.65 else 0.0) + (-0.15 if center_hole >= 0.55 else 0.0)
        scores[label] = sc
    best = max(_TALENT_ORDER, key=lambda k: scores[k])
    return best, float(scores[best])


def _match_talent_digit(gt: np.ndarray) -> tuple[int | None, float]:
    if gt.size == 0 or int(gt.sum()) < 5:
        return None, 0.0
    ar = gt.shape[1] / float(max(1, gt.shape[0]))
    t = _resize_mask(gt, (12, 16))
    hn, _, hs, hc = np_connected_components(1 - t, connectivity=4)
    hole_info = [
        (float(hc[hi][1]) / 16.0, int(hs[hi][4]))
        for hi in range(1, hn)
        if hs[hi][0] > 0 and hs[hi][1] > 0
        and hs[hi][0] + hs[hi][2] < 12 and hs[hi][1] + hs[hi][3] < 16
        and hs[hi][4] >= 2
    ]
    holes = len(hole_info)
    if holes >= 2:
        tm8 = _DIGIT_TMPLS[8]
        return 8, max(0.75, float((t & tm8).sum()) / max(1.0, float((t | tm8).sum())) + 0.25)

    hole_cy = hole_info[0][0] if holes == 1 else None
    hole_area = hole_info[0][1] if holes == 1 else 0
    best_d, best_sc = None, -1.0
    for d, tmpl in _DIGIT_TMPLS.items():
        union = float((t | tmpl).sum())
        sc = float((t & tmpl).sum()) / union if union > 0 else 0.0
        if d == 1:
            sc += 0.12 if ar <= 0.62 else (-0.15 if ar >= 0.78 else 0.0)
        if d == 8 and holes < 2:
            sc -= 0.12
        if holes == 1 and hole_cy is not None:
            if d == 6:
                sc += 0.16 if hole_cy > 0.52 else (-0.18 if hole_cy < 0.46 else 0.0)
            elif d == 9:
                sc += 0.16 if hole_cy < 0.48 else (-0.18 if hole_cy > 0.54 else 0.0)
            elif d == 0 and 0.42 <= hole_cy <= 0.58 and hole_area >= 18:
                sc += 0.18
            elif d == 4 and 0.30 <= hole_cy <= 0.68:
                sc += 0.12
            elif d == 5 and float(t[4:12, 3:9].mean()) < 0.25:
                sc -= 0.22
        elif holes == 0:
            if d == 0 and float(t[5:11, 4:8].mean()) > 0.6:
                sc -= 0.15
            if d == 7 and float(t[0:3, 1:11].mean()) >= 0.68 and float(t[5:11, 0:4].mean()) <= 0.25:
                sc += 0.18
            if d == 5 and float(t[0:3, 2:10].mean()) >= 0.72 and float(t[5:10, 0:4].mean()) >= 0.45 and float(t[4:7, 8:12].mean()) < 0.30:
                sc += 0.10
        if sc > best_sc:
            best_sc, best_d = sc, d
    return (best_d, best_sc) if best_sc >= 0.35 else (None, best_sc)


def _extract_yellow_talent_digits(
    img: Image.Image,
    roi: tuple[float, float, float, float],
    max_digits: int = 4,
    allow_ocr_verify: bool = False,
) -> list[int | None]:
    """Detect yellow circular talent badges in ROI and decode their bottom-right values (0..19)."""
    w, h = img.size
    x0, y0 = max(0, int(w * roi[0])), max(0, int(h * roi[1]))
    x1, y1 = min(w, int(w * roi[2])), min(h, int(h * roi[3]))
    if x1 <= x0 + 20 or y1 <= y0 + 12:
        return []
    crop = np.asarray(img.crop((x0, y0, x1, y1)))
    ch, cw, _ = crop.shape
    R, G, B = crop[:, :, 0].astype(np.int16), crop[:, :, 1].astype(np.int16), crop[:, :, 2].astype(np.int16)
    ym = (R > 125) & (G > 125) & ((R + G - 2 * B) > 70) & ((R - B) > 25)
    k_sz = max(5, min(11, int(round(ch * 0.14)) | 1))
    cl_m = np_morph_close(ym, k_sz)
    n, _, st, _ = np_connected_components(cl_m, connectivity=8)

    min_sz = max(10, int(ch * 0.10))
    badges = [
        (int(bx), int(by), int(bw), int(bh))
        for bx, by, bw, bh, area in st[1:]
        if bw >= min_sz and bh >= min_sz and area >= max(90, min_sz * min_sz * 0.36) and bw <= bh * 1.65
    ]
    badges.sort(key=lambda t: t[0])
    if len(badges) < 3:
        return []

    lum = crop.mean(axis=2)
    digits: list[int | None] = []
    rec_queue: list[tuple[int, Image.Image, float]] = []
    for bi, (bx, by, bw, bh) in enumerate(badges[:max_digits]):
        sy0, sy1 = max(0, by + int(bh * 0.36)), min(ch, by + int(bh * 1.18))
        sx0, sx1 = max(0, bx + int(bw * 0.65)), min(cw, bx + int(bw * 1.48))
        if sx1 <= sx0 + 4 or sy1 <= sy0 + 4:
            digits.append(None)
            continue
        ff = np_border_clear(lum[sy0:sy1, sx0:sx1] < 120)
        dn, dl, ds, dc = np_connected_components(ff, connectivity=8)
        ws, hs = ff.shape[1], ff.shape[0]
        min_area = max(4, int(bh * bh * 0.015))
        valid: list[tuple[float, float, int, int]] = []
        for di in range(1, dn):
            area = int(ds[di][4])
            if area < min_area:
                continue
            cx_r, cy_r = dc[di][0] / float(max(1, ws)), dc[di][1] / float(max(1, hs))
            if cx_r >= 0.16:
                valid.append((area * 0.02 + cx_r * 1.2 + cy_r * 0.8, float(dc[di][0]), area, di))
        if not valid:
            # Interior fallback when digit touches top edge of badge
            bm_in = np_morph_erode(ym[by:by + bh, bx:bx + bw], 3)
            if bm_in.sum() >= 8:
                sub_l = lum[by:by + bh, bx:bx + bw]
                p80 = float(np.percentile(sub_l[bm_in], 80))
                dark2 = bm_in & (sub_l < min(125.0, p80 - 50.0))
                dark2[:int(bh * 0.30), :] = False
                dark2[:, :int(bw * 0.52)] = False
                d2n, d2l, d2s, _ = np_connected_components(dark2, connectivity=8)
                if d2n > 1:
                    b2 = 1 + int(np.argmax([s[4] for s in d2s[1:]]))
                    ys2, xs2 = np.nonzero(d2l == b2)
                    if xs2.size >= 5:
                        d, _ = _match_talent_digit((d2l[ys2.min():ys2.max() + 1, xs2.min():xs2.max() + 1] == b2).astype(np.uint8))
                        digits.append(d)
                        continue
            digits.append(None)
            continue

        valid.sort(key=lambda t: t[0], reverse=True)
        decoded: int | None = None
        if len(valid) >= 2:
            c1, c2 = sorted(valid[:2], key=lambda t: t[1])
            bb1, bb2 = ds[c1[3]], ds[c2[3]]
            y_ov = min(bb1[1] + bb1[3], bb2[1] + bb2[3]) - max(bb1[1], bb2[1])
            x_gap = bb2[0] - (bb1[0] + bb1[2])
            if min(c1[2], c2[2]) >= max(4, int(min_area * 1.1)) and y_ov >= min(bb1[3], bb2[3]) * 0.55 and -2 <= x_gap <= max(6, int(bh * 0.25)):
                ys1, xs1 = np.nonzero(dl == c1[3])
                ys2, xs2 = np.nonzero(dl == c2[3])
                d1, s1 = _match_talent_digit((dl[ys1.min():ys1.max() + 1, xs1.min():xs1.max() + 1] == c1[3]).astype(np.uint8))
                d2, s2 = _match_talent_digit((dl[ys2.min():ys2.max() + 1, xs2.min():xs2.max() + 1] == c2[3]).astype(np.uint8))
                if d1 == 1 and d2 is not None and s1 >= 0.38 and s2 >= 0.38:
                    decoded = 10 + d2

        best_i = valid[0][3]
        ys, xs = np.nonzero(dl == best_i)
        gt = (dl[ys.min():ys.max() + 1, xs.min():xs.max() + 1] == best_i).astype(np.uint8)
        d_tmpl, d_sc = (decoded, 0.9) if decoded is not None else _match_talent_digit(gt)
        digits.append(d_tmpl)

        if allow_ocr_verify and decoded is None and d_tmpl is None:
            dcrop = img.crop((
                max(0, x0 + sx0 + int(xs.min()) - 2),
                max(0, y0 + sy0 + int(ys.min()) - 2),
                min(w, x0 + sx0 + int(xs.max()) + 3),
                min(h, y0 + sy0 + int(ys.max()) + 3),
            ))
            if dcrop.width >= 4 and dcrop.height >= 6:
                up = ImageOps.autocontrast(dcrop.convert("L"), cutoff=1)
                sc_d = max(2, min(4, int(round(48.0 / max(1, up.height)))))
                up = up.resize((up.width * sc_d, up.height * sc_d), Image.Resampling.BICUBIC)
                pad_d = Image.new("RGB", (up.width + 20, up.height + 20), (255, 255, 255))
                pad_d.paste(up.convert("RGB"), (10, 10))
                rec_queue.append((bi, pad_d, d_sc))

    if rec_queue:
        recs = ocr_rec_batch([it[1] for it in rec_queue])
        for (bi, _, d_sc), (rtxt, rsc) in zip(rec_queue, recs):
            rnorm = _norm_digits(_clean_text(rtxt))
            if re.fullmatch(r"\d{1,2}", rnorm):
                rv = int(rnorm)
                if 0 <= rv <= 19 and (digits[bi] is None or (d_sc < 0.70 and rsc >= 0.35)):
                    digits[bi] = rv
    return digits


def _classify_icon_color(
    arr: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    step: int = 2,
    dimmed: bool = False,
    allow_tint_fallback: bool = False,
) -> str:
    h, w, _ = arr.shape
    roi = arr[max(0, y0):min(h, y1):step, max(0, x0):min(w, x1):step]
    if roi.size == 0:
        return ""
    R, G, B = roi[:, :, 0].astype(np.int16), roi[:, :, 1].astype(np.int16), roi[:, :, 2].astype(np.int16)
    y_r, y_g, y_b_max, y_diff = (100, 90, 62, 40) if dimmed else (165, 148, 100, 70)
    r_r, r_rg, r_rb = (105, 36, 14) if dimmed else (165, 55, 20)
    c_b, c_g, c_br = (95, 78, 28) if dimmed else (140, 110, 42)
    p_b, p_r, p_bg = (82, 62, 16) if dimmed else (125, 92, 24)
    cy = int(((R > y_r) & (G > y_g) & (B < y_b_max) & (np.abs(R - G) < 55) & ((R - B) > y_diff)).sum())
    cr = int(((R > r_r) & ((R - G) > r_rg) & ((R - B) > r_rb)).sum())
    cc = int(((B > c_b) & (G > c_g) & ((B - R) > c_br) & ((B - G) < 75)).sum())
    cp = int(((B > p_b) & (R > p_r) & ((B - G) > p_bg) & (np.abs(R - B) < 85)).sum())
    best_cnt, best_attr = max([(cy, "破招"), (cp, "格挡"), (cc, "闪避"), (cr, "会心")], key=lambda t: t[0])
    if best_cnt >= (5 if dimmed else 8):
        return best_attr
    if allow_tint_fallback:
        nw = (R + G + B) < 550
        if int(nw.sum()) >= 30:
            ar, ag, ab = float(R[nw].mean()), float(G[nw].mean()), float(B[nw].mean())
            if ar - ab >= 6 and ag - ab >= 6:
                return "破招"
            if ag - ar >= 5 and ab - ar >= 10:
                return "闪避"
            if ab - ag >= 4 and ab - ar >= 4:
                return "格挡"
            if ar - ag >= 8 and ar - ab >= 5:
                return "会心"
    return ""


# ---------------------------------------------------------------------------
# Viewport normalization (black-bar removal)
# ---------------------------------------------------------------------------

def normalize_game_viewport(img: Image.Image) -> tuple[Image.Image, dict[str, Any]]:
    rgb = img.convert("RGB")
    w, h = rgb.size
    if w < 120 or h < 80:
        return rgb, {"cropped": False, "orig_size": (w, h), "crop_box": (0, 0, w, h)}
    arr = np.asarray(rgb, dtype=np.uint8)
    # Subsample stride 4 -> <2ms instead of ~130ms on 2000x900 frames
    sub = arr[::4, ::4].mean(axis=2)
    ys = np.nonzero(np.percentile(sub, 95, axis=1) > 16.0)[0] * 4
    xs = np.nonzero(np.percentile(sub, 95, axis=0) > 16.0)[0] * 4
    if ys.size < 20 or xs.size < 30:
        return rgb, {"cropped": False, "orig_size": (w, h), "crop_box": (0, 0, w, h)}
    y0, y1 = int(ys[0]), min(h, int(ys[-1]) + 4)
    x0, x1 = int(xs[0]), min(w, int(xs[-1]) + 4)
    if (y0 > 8 or h - y1 > 8 or x0 > 8 or w - x1 > 8) and (x1 - x0) >= w * 0.5 and (y1 - y0) >= h * 0.5:
        return rgb.crop((x0, y0, x1, y1)), {"cropped": True, "orig_size": (w, h), "crop_box": (x0, y0, x1, y1)}
    return rgb, {"cropped": False, "orig_size": (w, h), "crop_box": (0, 0, w, h)}


# ---------------------------------------------------------------------------
# Scene classification (content-first, HUD-free)
# ---------------------------------------------------------------------------

def _detect_subtab_kind(boxes: list[dict[str, Any]], full_text: str, entities: dict[str, list[str]]) -> str:
    # 0) Challenge level FIRST (must beat "参赛记录评分更高" substring!)
    if (
        "CHALLENGERATING" in full_text.upper()
        or "挑战所需评分" in full_text
        or "更严苛的参赛条件" in full_text
        or "参赛记录评分更高" in full_text
        or any("挑战等级" in b["clean"] and b["ry"] < 0.80 for b in boxes)
    ):
        return "level"
    # 1) Record markers (ignore bottom tab bar ry>=0.85 and "参赛记录评分更高")
    if (
        any(k in full_text for k in ("团队信念加成", "作战记录", "继承"))
        or "印象" in full_text
        or any("参赛记录" in b["clean"] and "评分更高" not in b["clean"] and b["ry"] < 0.75 for b in boxes)
    ):
        return "record"
    # 2) Relay space markers
    if (
        "参赛记录总评分" in full_text
        or "ASSOCIATION" in full_text.upper()
        or any("中继空间" in b["clean"] and b["ry"] < 0.80 for b in boxes)
        or re.search(r"PACK\s*[UB]?NIT|RELAY\s*SPACE", full_text, re.I)
        or any(re.fullmatch(r"等级\s*\d+", b["clean"]) for b in boxes)
    ):
        return "relay"
    # 3) Protocol markers (NEVER let LV.30 on "LV.30 天师Master" hijack into level!)
    has_proto = (
        "详情" in full_text
        or "协议技能" in full_text
        or any(re.fullmatch(r"(?:SSR|SR|R)", b["clean"], re.I) for b in boxes)
        or any(re.search(r"L[VWUY]\.?\s*\d+\s*[^\d\s]{2,}", b["clean"], re.I) for b in boxes)
        or any(k in full_text for k in ("直播人数上限", "夜聊", "初始积分", "雇佣兵助战", "额外日程", "指定队员", "约会"))
        or any(p in full_text for p in entities["protocols"] if len(p) >= 3)
    )
    if has_proto:
        return "protocol"
    if "挑战等级" in full_text:
        return "level"
    return "relay" if "NONE" in full_text else "record"


def compute_card_art_code(crop_arr: np.ndarray) -> str:
    """Compute 86-hex-char grayscale artwork fingerprint (excluding corners & attr badge)."""
    if crop_arr is None or crop_arr.size == 0 or crop_arr.shape[0] < 12 or crop_arr.shape[1] < 12:
        return ""
    im = Image.fromarray(crop_arr).convert("L").resize((48, 48), Image.Resampling.BILINEAR)
    g = np.asarray(im, dtype=np.float32).reshape(12, 4, 12, 4).mean(axis=(1, 3))
    out: list[str] = []
    for r in range(9):
        for c in range(12):
            if (r < 4 and c < 4 - r) or (r < 5 and c >= 8):
                continue
            v = int(round(float(np.clip((235.0 - g[r, c]) / 165.0, 0.0, 1.0)) * 15.0))
            out.append(f"{v:x}")
    return "".join(out)


def card_art_diff(a: str, b: str) -> float:
    """Normalized L1 distance between two card artwork hex codes (0.0 = identical)."""
    if not a or not b or len(a) != len(b):
        return 1.0
    return sum(abs(int(x, 16) - int(y, 16)) for x, y in zip(a, b)) / float(len(a) * 15)


def _find_white_square_tiles(
    arr: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    min_w: int,
    max_w: int,
    ratio_lo: float = 0.84,
    ratio_hi: float = 1.18,
    min_fill: float = 0.30,
) -> list[tuple[int, int, int, int]]:
    """Detect square white card artwork boxes inside [x0:x1, y0:y1]."""
    roi = arr[max(0, y0):min(arr.shape[0], y1), max(0, x0):min(arr.shape[1], x1)]
    if roi.size == 0:
        return []
    wm = (roi[:, :, 0] > 205) & (roi[:, :, 1] > 205) & (roi[:, :, 2] > 205)
    cl = np_morph_close(wm, 5)
    _, _, st, _ = np_connected_components(cl, connectivity=8)
    out: list[tuple[int, int, int, int]] = []
    for bx, by, bw, bh, area in st[1:]:
        if min_w <= bw <= max_w and ratio_lo <= (bw / float(max(1, bh))) <= ratio_hi and area >= bw * bh * min_fill:
            out.append((max(0, x0) + int(bx), max(0, y0) + int(by), max(0, x0) + int(bx + bw), max(0, y0) + int(by + bh)))
    return out


def _compute_color_saturation(arr: np.ndarray) -> tuple[float, float]:
    """Compute (mean HSV saturation, fraction with sat > 0.35) on a 4x subsampled RGB array."""
    if arr.size == 0 or arr.ndim != 3 or arr.shape[2] < 3:
        return 0.0, 0.0
    sub = arr[::4, ::4, :3].astype(np.float32)
    mx = sub.max(axis=2)
    mn = sub.min(axis=2)
    sat = np.where(mx > 1e-3, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    return float(sat.mean()), float((sat > 0.35).mean())


def _classify_scene(
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
    mean_lum: float = 0.0,
    sat_mean: float = 0.0,
    high_sat_frac: float = 0.0,
) -> str:
    scene, _ = _classify_scene_detail(
        boxes, full_text, entities,
        mean_lum=mean_lum, sat_mean=sat_mean, high_sat_frac=high_sat_frac,
    )
    return scene


def _classify_scene_detail(
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
    mean_lum: float = 0.0,
    sat_mean: float = 0.0,
    high_sat_frac: float = 0.0,
) -> tuple[str, str]:
    # Reject OS overlays (e.g. Windows Start Menu) covering the game window
    if ("搜索应用" in full_text) or ("已固定" in full_text and "最近使用" in full_text):
        return "UNKNOWN", ""
    ft_up = full_text.upper()
    has_shop = any(k in full_text for k in ("心得商店", "剩余刷新", "确认交易", "待购买", "重置购买"))
    has_core_ui = any(k in full_text for k in ("可解锁格子数", "装备心得", "更换机体", "保存并退出", "芯盒特性", "切换芯盒", "骑士直觉", "区域联动", "三段论", "三位一体", "初心共鸣"))
    has_box_name = any(cb in full_text for cb in entities["core_boxes"])
    header_text = "".join(b["clean"] for b in boxes if b["ry"] < 0.22)
    is_tb_header = ("团队看板" in header_text or "TEAMBOARD" in header_text)
    is_tb = ("参赛队伍" in full_text or "养成状态加成" in full_text or is_tb_header)
    is_record_subtab = ("团队信念加成" in full_text) or ("印象" in full_text and any("参赛记录" in b["clean"] and "评分更高" not in b["clean"] for b in boxes))
    has_tactical_ui = (
        has_shop
        or has_core_ui
        or has_box_name
        or is_tb
        or is_record_subtab
        or any(
            k in full_text
            for k in (
                "战斗风格", "切换风格", "今日行程", "协议技能装备详情", "可装备协议技能",
                "组建队伍", "命运链接", "招募规则", "突破预览", "选择选手", "上阵选手",
                "中继空间", "协议详情", "主要技能", "补充技能", "提升星级",
                "完成安排", "今日安排", "直播要求", "体能训练", "策略训练", "表演训练",
                "升级效果预览", "心得卡升级限制", "进入比赛", "前往比赛", "购买心得", "心得升级",
                "准备出发", "选择日程", "安排日程", "开始日程", "选择同行", "同行伙伴", "结伴同行",
                "获得心得", "战斗评分", "敌方阵容", "上场策略", "对手情报", "对抗判定",
            )
        )
        or any(k in ft_up for k in ("RELAYSPACE", "ROLERECRUIT", "MATCHDAY"))
        or ("比赛日" in full_text and not is_tb_header)
        or ("出发" in full_text and "修改" in full_text and any(k in full_text for k in ("参赛记录", "挑战等级")))
    )

    if any(k in full_text for k in ("战斗风格", "切换风格")):
        return "COMBAT_STYLE", ""
    if any(b["ry"] < 0.20 and "今日行程" in b["clean"] for b in boxes):
        return "TODAY_ITINERARY", ""
    if ("协议技能装备详情" in full_text) or ("可装备协议技能" in full_text) or (not is_tb and "技能容量占用" in full_text and ("已装备" in full_text or "稀有度" in full_text)):
        return "PROTOCOL_EQUIP", ""
    if is_tb and "养成状态加成" in full_text:
        return "TEAM_BOARD", ""
    if is_record_subtab:
        return "TEAM_BOARD_SUBTAB", ""
    if ("出发" in full_text and "修改" in full_text) and any(k in full_text for k in ("中继空间", "参赛记录", "挑战等级")):
        return "PRE_RUN_OVERVIEW", ""
    if any(k in full_text for k in ("组建队伍", "名选手")) or ("完成选择" in full_text and "查看详情" in full_text):
        return "PRE_RUN_ROSTER", ""
    if not is_tb and any(k in full_text for k in ("命运链接", "招募规则", "突破预览", "ROLERECRUIT", "选择选手", "上阵选手")):
        return "PRE_RUN_ROSTER", ""
    if not is_tb and any(k in full_text for k in ("中继空间", "RELAYSPACE")) and not has_core_ui:
        return "PRE_RUN_RELAY", ""
    if not is_tb and any(k in full_text for k in ("协议详情", "主要技能", "补充技能", "提升星级")):
        return "PROTOCOL_WAREHOUSE", ""
    if any(k in full_text for k in ("完成安排", "今日安排", "直播要求", "烤棉花糖", "演奏回", "清唱专场")):
        return "CHAR_SCHEDULE", ""
    if any(k in full_text for k in ("体能训练", "策略训练", "表演训练")) and not is_tb:
        return "CHAR_SCHEDULE", ""
    if has_shop:
        return "SHOP_CORE_BOX", ""

    # Explicit live 3D combat / battle-loading / ultimate cut-in (strictly gated off tactical UIs)
    if not has_tactical_ui:
        has_left_detail = any(b["rx"] < 0.12 and b["ry"] < 0.15 and "详情" in b["clean"] for b in boxes)
        has_right_detail = any(b["rx"] > 0.88 and b["ry"] < 0.15 and "详情" in b["clean"] for b in boxes)
        has_top_left_back = any(b["rx"] < 0.16 and b["ry"] < 0.10 and "返回" in b["clean"] for b in boxes)
        top_center_text = "".join(b["clean"] for b in boxes if 0.42 <= b["rx"] <= 0.58 and b["ry"] < 0.13)
        has_bo3_score = bool(re.search(r"[0-2□口]\s*[:：]\s*[0-2]", top_center_text))
        is_live_combat = (
            (has_left_detail and has_right_detail)
            or (has_bo3_score and not has_top_left_back)
            or any(
                k in ft_up
                for k in (
                    "BATTLESYSTEM", "READYTOFIGHT", "YTOFIGHTREAD",
                    "IN-ACTION", "IH-ACTION", "V-TYPE.TEAM",
                )
            )
            or ("COMBAT" in ft_up and "READY" in ft_up)
            or ("BATTLE" in ft_up and "MODULE" in ft_up)
            or ("PERFE" in ft_up and ("VICTORY" in ft_up or "VIGTORY" in ft_up))
            or any(k in full_text for k in ("正在连接赛场服务器", "正在加载战术指导系统"))
            or (
                len(boxes) <= 6
                and any(b["rx"] > 0.65 and ("启动！" in b["clean"] or "破防时" in b["clean"]) for b in boxes)
            )
        )
        if is_live_combat:
            return "STORY_OR_BATTLE", "explicit"

    if has_core_ui or has_box_name:
        if any(k in full_text for k in ("待购买", "买入", "回收")):
            return "SHOP_CORE_BOX", ""
        return "CORE_BOX", ""
    if (
        (
            re.search(r"R[0O][UIH1lN]{1,3}D\s*[\.\-]?\s*[123]", full_text, re.I)
            and any(k in ft_up for k in ("爆点", "POSITION", "POSTON", "POSTIN", "POSMON", "RATING", "破招", "格挡", "会心", "闪避", "对抗判定"))
        )
        or ("爆点" in full_text and "对抗判定" in full_text)
    ):
        return "QUEUE_STRATEGY", ""
    if any(k in full_text for k in ("队列", "敌方阵容", "上场策略", "对手情报")) and "保存并退出" not in full_text:
        return "QUEUE_STRATEGY", ""
    if (
        any(k in full_text for k in ("比赛结算", "挑战成功", "挑战失败", "战斗评分"))
        or "本场MVP" in ft_up
        or ("MVP" in ft_up and any(k in full_text for k in ("总伤害", "触发技能", "对抗信息", "本场")))
    ):
        return "SETTLEMENT", ""
    if any(k in full_text for k in ("选择同行", "同行伙伴", "结伴同行")):
        return "COMPANION_PICK", ""
    if not is_tb and any(b["ry"] < 0.16 and "协议" in b["clean"] for b in boxes):
        return "PROTOCOL_WAREHOUSE", ""
    if any(k in full_text for k in ("升级效果预览", "心得卡升级限制")):
        return "CARD_UPGRADE", ""
    if any(k in full_text for k in ("进入比赛", "前往比赛", "购买心得", "心得升级", "MATCHDAY")) or ("比赛日" in full_text and not is_tb_header):
        return "MATCH_DAY_BASE", ""
    if any(k in full_text for k in ("准备出发", "选择日程", "安排日程", "开始日程")) and not is_tb:
        return "BASE_DAILY", ""

    # TEAM_BOARD vs TEAM_BOARD_SUBTAB
    if is_tb:
        stat_hits = sum(1 for b in boxes if any(k in b["clean"] for k in ("意志", "逻辑", "感知")))
        if stat_hits >= 4 or "养成状态加成" in full_text:
            return "TEAM_BOARD", ""
        return "TEAM_BOARD_SUBTAB", ""

    if any(k in full_text for k in ("日程安排", "基地")):
        return "BASE_DAILY", ""
    if any(k in full_text for k in ("登录", "开始游戏", "设置", "主菜单")):
        return "OUTER_NON_TACTICAL", ""

    if not has_tactical_ui:
        avg_controls = sum(
            1 for k in ("跳过", "自动", "回顾", "隐藏")
            if any(b["rx"] > 0.72 and b["ry"] < 0.16 and b["clean"] == k for b in boxes)
        )
        if (
            any(k in ft_up for k in ("跳过剧情", "自动播放", "隐藏UI", "已经历剧情跳过", "虚环超级联赛控制终端"))
            or ("回顾" in full_text and "隐藏" in full_text)
            or avg_controls >= 2
            or ("CONNECTION" in ft_up and "CHRONOS" in ft_up)
        ):
            return "STORY_OR_BATTLE", "explicit"
        if (
            len(boxes) <= 3
            and ("获得心得" not in full_text)
            and (20.0 <= mean_lum <= 210.0)
            and sat_mean >= 0.22
            and high_sat_frac >= 0.25
        ):
            return "STORY_OR_BATTLE", "sparse_3d"
    return "UNKNOWN", ""


# ---------------------------------------------------------------------------
# Shared top bar & objectives
# ---------------------------------------------------------------------------

def _parse_star_badge(boxes: list[dict[str, Any]], full_text: str) -> int:
    """Parse CoreBox total star badge, normalizing OCR tail glitches like ☆14日 -> 140."""
    hdr = sorted(
        [b for b in boxes if b["ry"] < 0.20 and 0.20 <= b["rx"] <= 0.55],
        key=lambda b: (b["ry"], b["rx"]),
    )
    for b in hdr:
        m = re.search(r"[★☆食]\s*([0-9][0-9日口Oo]{0,2})", b["clean"])
        if m:
            norm = m.group(1).translate(str.maketrans("日口Oo", "0000"))
            if norm.isdigit():
                val = int(norm)
                if 1 <= val <= 999:
                    return val
    m2 = re.search(r"[★☆]\s*([0-9][0-9日口Oo]{0,2})", full_text)
    if m2:
        norm = m2.group(1).translate(str.maketrans("日口Oo", "0000"))
        if norm.isdigit():
            return int(norm)
    return 0


def _parse_top_bar(boxes: list[dict[str, Any]], full_text: str) -> dict[str, Any]:
    top = [b for b in boxes if b["ry"] <= 0.28]
    top_text = " ".join(b["clean"] for b in top)
    stars_val = _parse_star_badge(boxes, full_text)
    if stars_val == 0:
        # On BASE_DAILY / CHAR_SCHEDULE the yellow star icon next to the count is often dropped by OCR,
        # leaving a standalone digit box at rx 0.34..0.42, ry 0.14..0.22 (separate from fans K).
        star_num_b = next(
            (
                b for b in boxes
                if 0.34 <= b["rx"] <= 0.42 and 0.14 <= b["ry"] <= 0.22
                and re.fullmatch(r"\d{1,3}", b["clean"])
            ),
            None,
        )
        if star_num_b is not None:
            sv = int(star_num_b["clean"])
            if 0 < sv <= 999:
                stars_val = sv
    m_fans = re.search(r"(\d+(?:\.\d+)?)\s*[Kk]", top_text)
    m_pt = re.search(r"(?:UN|U)?(\d{2,5})\s*PT", top_text, re.I) or re.search(r"\d+\s*/\s*(\d{2,5})\s*PT", full_text, re.I)
    m_days = re.search(r"(?:剩余养成日|养成日|成日|距[^\d]{0,6})\s*(\d+)\s*天", full_text)
    m_upg = re.search(r"已升级次数\D{0,4}(\d+)\s*/\s*(\d+)", full_text)
    m_shlv = re.search(r"商店等级\D{0,3}(\d+)", full_text)
    m_date = re.search(
        r"(?<!\d)(0[1-9]|1[0-2])\s*/\s*(0[1-9]|[12]\d|3[01])",
        " ".join(b["clean"] for b in boxes if b["rx"] >= 0.85 and b["ry"] <= 0.22),
    )
    date_str = f"{m_date.group(1)}/{m_date.group(2)}" if m_date else ""
    m_win = re.search(r"当前胜点\D{0,3}(\d+)\s*/\s*(\d+)", top_text) or re.search(r"胜点\D{0,3}(\d+)\s*/\s*(\d+)", full_text)
    m_intel = re.search(r"情报\D{0,3}(\d+)\s*/\s*\d+", top_text) or re.search(r"情报\D{0,3}(\d+)\s*/\s*\d+", full_text)
    # Only flag match day from UI headers/buttons — NEVER from protocol buff descriptions like "比赛日商店中额外出现..."
    is_match_day = ("前往比赛" in full_text) or any(
        "比赛日" in b["clean"] and "比赛日商店" not in b["clean"] and (b["ry"] <= 0.28 or b["ry"] >= 0.85)
        for b in boxes
    )
    return {
        "stars": stars_val,
        "fans_k": float(m_fans.group(1)) if m_fans else 0.0,
        "pt": int(m_pt.group(1)) if m_pt else 0,
        "date": date_str,
        "stage": "",
        "win_pts": int(m_win.group(1)) if m_win else 0,
        "win_target": int(m_win.group(2)) if m_win else 0,
        "days_left": int(m_days.group(1)) if m_days else 0,
        "intel": int(m_intel.group(1)) if m_intel else 0,
        "is_match_day": is_match_day,
        "card_upgrades": {"used": int(m_upg.group(1)), "max": int(m_upg.group(2))} if m_upg else None,
        "shop_level": int(m_shlv.group(1)) if m_shlv else 0,
    }


def _parse_objectives(arr: np.ndarray, boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    h, w, _ = arr.shape
    objs: list[dict[str, Any]] = []
    for b in boxes:
        if b["rx"] >= 0.72 and 0.24 <= b["ry"] <= 0.46:
            if any(k in b["clean"] for k in ("达到", "激活", "粉丝数", "总星数", "特性")) and len(b["clean"]) >= 5:
                x0, x1 = max(0, int(w * (b["rx0"] - 0.03))), min(w, int(w * (b["rx0"] + 0.015)))
                y0, y1 = max(0, int(h * (b["ry"] - 0.015))), min(h, int(h * (b["ry"] + 0.015)))
                roi = arr[y0:y1:2, x0:x1:2].astype(np.int16)
                done = False
                if roi.size > 0:
                    ym = (roi[:, :, 0] > 155) & (roi[:, :, 1] > 150) & (roi[:, :, 2] < 135) & ((roi[:, :, 1] - roi[:, :, 2]) >= 45)
                    done = int(ym.sum()) >= 5
                objs.append({"text": _clean_text(b["clean"]), "done": done})
    return objs


# ---------------------------------------------------------------------------
# TEAM_BOARD & TEAM_BOARD_SUBTAB extractors
# ---------------------------------------------------------------------------

def _locate_lime_badge_card_rows(arr: np.ndarray) -> list[tuple[float, float, float]]:
    """Locate 4-lime-badge rows (186 * s span) on TEAM_BOARD using 2x strided NumPy scan.

    Returns sorted (rx0, ry0, scale_s) tuples in full-resolution scale units.
    """
    h, w, _ = arr.shape
    sub = arr[int(h * 0.20):int(h * 0.96):2, :int(w * 0.79):2]
    if sub.size == 0:
        return []
    y_off = int(h * 0.20)
    R = sub[:, :, 0].astype(np.int16)
    G = sub[:, :, 1].astype(np.int16)
    B = sub[:, :, 2].astype(np.int16)
    mask = (G > 160) & ((G - B) > 42) & ((R - B) > 28) & ((G - R) > 4)
    _, _, st, _ = np_connected_components(mask, connectivity=4)
    parts: list[tuple[float, float, float, float]] = []
    for bx, by, bw, bh, area in st[1:]:
        if bh >= 6 and 0.65 * bh <= bw <= 1.65 * bh and area >= bw * bh * 0.20:
            parts.append((float(bx * 2), float(by * 2 + y_off), float(bw * 2), float(bh * 2)))
    if len(parts) < 4:
        return []
    parts.sort(key=lambda t: t[0])
    out: list[tuple[float, float, float]] = []
    for i, pa in enumerate(parts):
        step = pa[3] * (62.0 / 41.0)
        row = [pa]
        for pb in parts[i + 1:]:
            if len(row) >= 4:
                break
            gap = pb[0] - pa[0]
            if gap > step * 1.28 * len(row):
                break
            if abs(pb[1] - pa[1]) > pa[3] * 0.22 or abs(pb[3] - pa[3]) > pa[3] * 0.28:
                continue
            if len(row) == 1:
                if abs(gap - step) < step * 0.26:
                    row.append(pb)
            elif abs(gap - (row[1][0] - pa[0]) * len(row)) < step * 0.20:
                row.append(pb)
        if len(row) != 4:
            continue
        s = (row[3][0] - row[0][0]) / 186.0
        if s < 0.25 or s > 3.0:
            continue
        rx0 = pa[0] / float(w)
        ry0 = float(np.median([p[1] for p in row])) / float(h)
        if not any(abs(rx0 - ox) < 0.08 and abs(ry0 - oy) < 0.05 for ox, oy, _ in out):
            out.append((rx0, ry0, s))
    out.sort(key=lambda t: t[0])
    return out


def _extrapolate_4_card_starts(anchors_x: list[float], step: float, x_max: float = 0.78) -> list[float]:
    """Place 4 card start positions on a uniform grid given 1..3 anchor x-coordinates."""
    xs = sorted(anchors_x)
    if not xs or step <= 0.05:
        return [0.05 + i * 0.17 for i in range(4)]
    if len(xs) >= 4:
        return xs[:4]
    # Snap existing anchors to integer slot indices [0..3] minimizing total residual
    best: tuple[float, list[float]] | None = None
    for idx0 in range(4):
        origin = xs[0] - idx0 * step
        if origin < -0.02 or origin + 3.0 * step > x_max + 0.08:
            continue
        slots = [origin + k * step for k in range(4)]
        err = sum(min(abs(x - sx) for sx in slots) for x in xs)
        # Prefer slots lying strictly inside the card panel (typically <= 0.74)
        oob = sum(max(0.0, 0.01 - sx) + max(0.0, sx - (x_max - 0.07)) for sx in slots)
        sc = err + oob * 2.0 + abs(origin - 0.08) * 0.05
        if best is None or sc < best[0]:
            best = (sc, slots)
    if best is None:
        origin = max(0.01, xs[0])
        return [origin + k * step for k in range(4)]
    return [max(0.01, sx) for sx in best[1]]


def _locate_card_columns(
    boxes: list[dict[str, Any]],
    known_chars: list[str],
    arr: np.ndarray | None = None,
) -> list[tuple[float, float, str, float]]:
    """Return 4 (x0, x1, name_hint, name_ry) spans unconditionally for TEAM_BOARD."""
    # Search ry in [0.18, 0.995] — NO hardcoded 0.56..0.88!
    cands = [
        b for b in boxes
        if 0.01 <= b["rx"] <= 0.78 and 0.18 <= b["ry"] <= 0.995
        and not any(k in b["clean"].upper() for k in ("COACH", "TEAMBOARD", "TEAMBOAR", "BOARD", "VIRTUAL", "CIRCLE"))
        and not any(k in b["clean"] for k in ("队长", "意志", "逻辑", "感知", "参赛", "中继", "挑战", "协议", "评分"))
    ]
    matched: list[dict[str, Any]] = []
    for b in cands:
        nm = _match_character_name(b["clean"], known_chars)
        if nm:
            matched.append({**b, "_nm": nm})
    # Prefer known characters first when more than 4 hits exist
    if len(matched) > 4:
        known_hits = [b for b in matched if b["_nm"] in known_chars]
        if len(known_hits) >= 4:
            matched = known_hits
    # Deduplicate close hits in x (prefer known exact matches)
    matched.sort(key=lambda b: (b["rx"], 0 if b["_nm"] in known_chars else 1))
    cols: list[dict[str, Any]] = []
    for b in matched:
        if cols and abs(b["rx"] - cols[-1]["rx"]) < 0.08:
            if b["_nm"] in known_chars and cols[-1]["_nm"] not in known_chars:
                cols[-1] = b
            continue
        cols.append(b)
    if len(cols) > 4:
        med_ry = float(np.median([c["ry"] for c in cols if c["_nm"] in known_chars] or [c["ry"] for c in cols]))
        cols = sorted(
            sorted(cols, key=lambda c: (0 if c["_nm"] in known_chars else 1, abs(c["ry"] - med_ry)))[:4],
            key=lambda c: c["rx"],
        )

    if len(cols) >= 4:
        cols = cols[:4]
        # Card names are LEFT-aligned inside each physical card column!
        lefts = [max(0.01, c["rx0"] - 0.018) for c in cols]
        step = (lefts[3] - lefts[0]) / 3.0
        return [
            (lefts[i], lefts[i + 1] if i < 3 else min(0.79, lefts[i] + step), cols[i]["_nm"], cols[i]["ry"])
            for i in range(4)
        ]

    # Anchor fallback from "意志" rows if a name was occluded
    will_bs = sorted(
        [b for b in boxes if b["rx"] <= 0.78 and 0.18 <= b["ry"] <= 0.995 and "意志" in b["clean"]],
        key=lambda b: b["rx"],
    )
    if len(will_bs) >= 4:
        will_bs = will_bs[:4]
        step = (will_bs[3]["rx"] - will_bs[0]["rx"]) / 3.0
        return [
            (max(0.01, wb["rx0"] - step * 0.12), min(0.79, wb["rx0"] + step * 0.92), "", wb["ry"] - 0.10)
            for wb in will_bs
        ]

    # 372 * s uniform card-pitch reinforcement (via 4-lime-badge row or 2-3 clean OCR hits)
    badge_rows = _locate_lime_badge_card_rows(arr) if arr is not None else []
    w_img = float(arr.shape[1]) if arr is not None else 1920.0
    if badge_rows:
        s_med = float(np.median([r[2] for r in badge_rows]))
        step = (372.0 * s_med) / w_img
        if 0.11 <= step <= 0.24:
            left_anchors = [max(0.01, r[0] - (22.0 * s_med) / w_img) for r in badge_rows]
            starts = _extrapolate_4_card_starts(left_anchors, step, x_max=0.79)
            base_ry = float(np.median([c["ry"] for c in cols])) if cols else max(0.20, float(np.median([r[1] for r in badge_rows])) - 0.045)
            out_cols: list[tuple[float, float, str, float]] = []
            for i in range(4):
                x0 = starts[i]
                x1 = starts[i + 1] if i < 3 else min(0.79, x0 + step)
                nm_hit = next((c["_nm"] for c in cols if x0 - 0.02 <= c["rx"] <= x1 + 0.02), "")
                out_cols.append((x0, x1, nm_hit, base_ry))
            return out_cols

    if len(cols) >= 2:
        # Dynamic 2-3 member roster check: only extrapolate to 4 columns if a 4-card pitch spans the board or 3+ badge anchors exist
        lefts = [max(0.01, c["rx0"] - 0.018) for c in cols]
        raw_diffs = [b - a for a, b in zip(lefts, lefts[1:]) if 0.11 <= b - a <= 0.26]
        if raw_diffs:
            step = float(np.median(raw_diffs))
            starts = _extrapolate_4_card_starts(lefts, step, x_max=0.79)
            base_ry = float(np.median([c["ry"] for c in cols]))
            # Keep exact count if fewer than 4 physical "意志" stat blocks exist
            will_cnt = len([b for b in boxes if b["rx"] <= 0.78 and 0.18 <= b["ry"] <= 0.995 and "意志" in b["clean"]])
            if len(cols) in (2, 3) and will_cnt == len(cols):
                return [
                    (lefts[i], lefts[i + 1] if i + 1 < len(cols) else min(0.79, lefts[i] + step), cols[i]["_nm"], cols[i]["ry"])
                    for i in range(len(cols))
                ]
            out_cols = []
            for i in range(4):
                x0 = starts[i]
                x1 = starts[i + 1] if i < 3 else min(0.79, x0 + step)
                nm_hit = next((c["_nm"] for c in cols if abs((c["rx0"] - 0.018) - x0) < step * 0.35), "")
                out_cols.append((x0, x1, nm_hit, base_ry))
            return out_cols

    # Geometric 4-column fallback so we NEVER drop a physical card slot
    return [(0.05 + i * 0.17, 0.22 + i * 0.17, cols[i]["_nm"] if i < len(cols) else "", cols[0]["ry"] if cols else 0.72) for i in range(4)]


def _extract_stat_in_col(
    col_boxes: list[dict[str, Any]],
    label: str,
    rgb: Image.Image | None = None,
    cx1: float = 0.0,
) -> int:
    lbl_bs = [b for b in col_boxes if label in b["clean"]]
    if not lbl_bs:
        return 0
    lb = lbl_bs[0]
    m_same = re.search(rf"{label}\D{{0,4}}(\d{{1,4}})", lb["clean"])
    if m_same:
        return int(m_same.group(1))
    # Nearest pure-number box to the right on the SAME row (tight ry <= 0.014!)
    nums = [
        b for b in col_boxes
        if abs(b["ry"] - lb["ry"]) <= 0.014 and b["rx"] > lb["rx"] + 0.02 and re.fullmatch(r"\d{1,4}", b["clean"])
    ]
    if nums:
        nums.sort(key=lambda b: (abs(b["ry"] - lb["ry"]), b["rx"]))
        return int(nums[0]["clean"])
    # Slightly looser fallback picking strictly the closest row in y
    nums2 = [
        b for b in col_boxes
        if abs(b["ry"] - lb["ry"]) <= 0.024 and b["rx"] > lb["rx"] + 0.02 and re.fullmatch(r"\d{1,4}", b["clean"])
    ]
    if nums2:
        nums2.sort(key=lambda b: (abs(b["ry"] - lb["ry"]), b["rx"]))
        return int(nums2[0]["clean"])
    # Targeted crop fallback for single-digit stats missed by full-frame detection (e.g. '4' on 七海)
    if rgb is not None and cx1 > lb["rx1"]:
        w, h = rgb.size
        x0 = max(0, int(w * (cx1 - 0.048)))
        x1 = min(w, int(w * (cx1 + 0.004)))
        y0 = max(0, int(h * (lb["ry0"] - 0.004)))
        y1 = min(h, int(h * (lb["ry1"] + 0.004)))
        if x1 > x0 + 8 and y1 > y0 + 8:
            rec_txt, _ = ocr_rec_line(rgb.crop((x0, y0, x1, y1)))
            m_rec = re.search(r"(\d{1,4})", rec_txt or "")
            if m_rec:
                return int(m_rec.group(1))
    return 0


def _norm_record_score(val: int) -> int:
    """Fix PP-OCRv5 reading the thin '|' separator in '评分|40650' as leading digit '1'."""
    if 110000 <= val <= 199999:
        return val - 100000
    return val


def _extract_bottom_bar_meta(boxes: list[dict[str, Any]], full_text: str) -> tuple[int, int]:
    """Extract (record_score, challenge_level) accurately from 团队看板 bottom bar or PRE_RUN_OVERVIEW."""
    m_score = re.search(r"评分\s*[|｜Il]?\s*(\d{3,6})", full_text)
    rec_score = _norm_record_score(int(m_score.group(1))) if m_score else 0
    if not rec_score:
        rec_tab = next((b for b in boxes if "参赛记录" in b["clean"] and b["ry"] >= 0.72), None)
        if rec_tab is not None:
            for b in boxes:
                if abs(b["rx"] - rec_tab["rx"]) <= 0.12 and 0.0 < abs(rec_tab["ry"] - b["ry"]) <= 0.10:
                    mn = re.search(r"[|｜Il]?\s*(\d{4,6})", b["clean"])
                    if mn:
                        rec_score = _norm_record_score(int(mn.group(1)))
                        break

    clv = 0
    lvl_tab = next((b for b in boxes if "挑战等级" in b["clean"] and b["ry"] >= 0.72), None)
    if lvl_tab is not None:
        for b in boxes:
            if b is lvl_tab:
                continue
            if abs(b["rx"] - lvl_tab["rx"]) <= 0.10 and 0.0 < abs(lvl_tab["ry"] - b["ry"]) <= 0.10:
                ml = re.search(r"L[VWUY]\.?\s*(\d{1,2})", b["clean"], re.I)
                if ml:
                    clv = int(ml.group(1))
                    break
    if not clv:
        for b in boxes:
            if b["ry"] >= 0.80:
                ml = re.fullmatch(r"L[VWUY]\.?\s*(\d{1,2})", b["clean"], re.I)
                if ml:
                    clv = int(ml.group(1))
                    break
    return rec_score, clv


def _extract_team_board(
    rgb: Image.Image,
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
    arr: np.ndarray | None = None,
) -> dict[str, Any]:
    known_chars = entities["characters"]
    cols = _locate_card_columns(boxes, known_chars, arr=arr)
    name_ry = float(np.median([c[3] for c in cols]))

    captain_boxes = [b for b in boxes if b["clean"] == "队长" and b["rx"] < 0.78]
    members: list[dict[str, Any]] = []
    captain_name = ""

    for ci, (cx0, cx1, nm_hint, c_ry) in enumerate(cols):
        col_bs = [b for b in boxes if cx0 <= b["rx"] <= cx1 and 0.18 <= b["ry"] <= 0.995]
        nm = nm_hint
        if not nm:
            for b in sorted(col_bs, key=lambda x: abs(x["ry"] - name_ry)):
                if any(k in b["clean"] for k in ("意志", "逻辑", "感知", "队长", "参赛")):
                    continue
                cand = _match_character_name(b["clean"], known_chars)
                if cand:
                    nm = cand
                    break
        if not nm:
            nm = f"队员{ci + 1}"

        will = _extract_stat_in_col(col_bs, "意志", rgb=rgb, cx1=cx1)
        logic = _extract_stat_in_col(col_bs, "逻辑", rgb=rgb, cx1=cx1)
        sense = _extract_stat_in_col(col_bs, "感知", rgb=rgb, cx1=cx1)
        stress_bs = sorted(
            [
                b for b in col_bs
                if 0.25 <= b["ry"] <= 0.38 and b["rx"] < cx0 + 0.08
                and re.fullmatch(r"\d{1,3}", b["clean"])
                and 0 <= int(b["clean"]) <= 100
            ],
            key=lambda b: b["rx"],
        )
        m_stress = int(stress_bs[0]["clean"]) if stress_bs else 0
        is_cap = any(cx0 <= cb["rx"] <= cx1 and abs(cb["ry"] - c_ry) <= 0.12 for cb in captain_boxes)
        if is_cap:
            captain_name = nm

        # Locate yellow talent badges strictly between name row and 意志 row in this card column
        will_bs = [b for b in col_bs if "意志" in b["clean"]]
        ty0 = max(0.18, c_ry + 0.015)
        ty1 = min(0.99, (will_bs[0]["ry0"] - 0.002) if will_bs else (c_ry + 0.085))
        t_digits = _extract_yellow_talent_digits(rgb, (cx0, ty0, cx1, max(ty0 + 0.04, ty1)), 4, False)
        talents = {k: (t_digits[i] if i < len(t_digits) and t_digits[i] is not None else -1) for i, k in enumerate(_TALENT_ORDER)}
        members.append({
            "name": nm,
            "will": will,
            "logic": logic,
            "sense": sense,
            "stress": m_stress,
            "is_captain": is_cap,
            "talents": talents,
        })

    if not captain_name and members:
        captain_name = members[0]["name"]
        members[0]["is_captain"] = True

    # Right panel team talents sum
    right_bs = [b for b in boxes if b["rx"] >= 0.78]
    team_name_bs = [b for b in right_bs if 0.30 <= b["ry"] <= 0.56 and len(b["clean"]) >= 2 and "?" not in b["clean"] and "加成" not in b["clean"]]
    tt_y0 = (team_name_bs[0]["ry1"] - 0.005) if team_name_bs else 0.42
    tt_y1 = min(0.62, tt_y0 + 0.085)
    t_team = _extract_yellow_talent_digits(rgb, (0.78, tt_y0, 0.99, tt_y1), 4, allow_ocr_verify=False)
    team_talents: dict[str, int] = {}
    if len(t_team) == 4:
        for i, k in enumerate(_TALENT_ORDER):
            if t_team[i] is not None:
                team_talents[k] = int(t_team[i])  # type: ignore[arg-type]

    # Reconcile single missing talent digit per attribute using team_talents sum!
    # Also fill missing team_talents entries from summed member digits (handles glare).
    for k in _TALENT_ORDER:
        if k not in team_talents:
            known_vals = [m["talents"][k] for m in members if m["talents"].get(k, -1) >= 0]
            if len(known_vals) == len(members) and members:
                team_talents[k] = sum(known_vals)
            continue
        missing = [m for m in members if m["talents"].get(k, -1) < 0]
        known_sum = sum(m["talents"][k] for m in members if m["talents"].get(k, -1) >= 0)
        if len(missing) == 1:
            diff = team_talents[k] - known_sum
            if 0 <= diff <= 9:
                missing[0]["talents"][k] = diff
        for m in members:
            if m["talents"].get(k, -1) < 0:
                m["talents"][k] = 0
    for m in members:
        for k in _TALENT_ORDER:
            if m["talents"].get(k, -1) < 0:
                m["talents"][k] = 0

    # Captain buff in right panel (join multi-line effect below skill title!)
    buff_name, buff_eff_parts = "", []
    title_ry = 0.0
    for b in sorted(right_bs, key=lambda x: x["ry"]):
        cl = b["clean"]
        if not buff_name and re.search(r"Lv\.?\s*\d", cl, re.I) and ("加成" not in cl):
            buff_name = re.sub(r"队[长]?$", "", cl).strip()
            title_ry = b["ry"]
        elif buff_name and title_ry + 0.015 < b["ry"] < 0.85 and cl != "队长" and not any(k in cl.upper() for k in ("TEAMBOARD", "TEAMBOAR", "COACH")) and "养成状态" not in cl:
            buff_eff_parts.append(cl)

    p_score, p_clv = _extract_bottom_bar_meta(boxes, full_text)
    buff_effect = re.sub(r"([，。、：；])\d{1,2}(?=[^\d%％])", r"\1", "".join(buff_eff_parts))
    return {
        "captain": captain_name,
        "members": members,
        "team_talents": team_talents,
        "captain_buff": {"name": buff_name, "effect": buff_effect},
        "passive_record_score": p_score,
        "passive_challenge_level": p_clv,
    }


def _extract_team_board_subtab(
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
    arr: np.ndarray | None = None,
) -> dict[str, Any]:
    tab = _detect_subtab_kind(boxes, full_text, entities)
    cards: list[dict[str, Any]] = []
    protocols: list[dict[str, Any]] = []
    record_score = 0
    challenge_level = 0

    if tab == "protocol":
        seen_p: set[str] = set()
        for b in boxes:
            m = re.search(r"L[VWUY]\.?\s*(\d{1,3})\s*([^\d\s].*)", b["clean"], re.I)
            nm = ""
            lv = 0
            if m:
                lv = int(m.group(1))
                raw_nm = _clean_text(m.group(2))
                if not raw_nm or raw_nm.upper() == "NONE":
                    continue
                nm = _resolve_known(raw_nm, entities["protocols"], min_ratio=0.70)
            else:
                ms = re.fullmatch(r"L[VWUY]\.?\s*(\d{1,3})", b["clean"], re.I)
                if not ms:
                    continue
                lv = int(ms.group(1))
                row_cands = [
                    ob for ob in boxes
                    if ob is not b and abs(ob["ry"] - b["ry"]) <= 0.03 and 0.0 < (ob["rx"] - b["rx"]) <= 0.16
                ]
                row_cands.sort(key=lambda ob: ob["rx"] - b["rx"])
                for ob in row_cands:
                    cand = _resolve_known(ob["clean"], entities["protocols"], min_ratio=0.70)
                    if cand:
                        nm = cand
                        break
            if not nm or nm in seen_p:
                continue
            seen_p.add(nm)
            # Find rarity badge near right edge of the same card
            rarity = ""
            for ob in boxes:
                if re.fullmatch(r"(?:SSR|SR|R)", ob["clean"], re.I) and abs(ob["ry"] - b["ry"]) < 0.08 and 0.05 < ob["rx"] - b["rx"] < 0.30:
                    rarity = ob["clean"].upper()
                    break
            # Find effect line directly below the card title (skip 1-3 char icon noise like '间')
            eff_bs = [
                ob for ob in boxes
                if abs(ob["rx"] - b["rx"]) < 0.16 and 0.04 < ob["ry"] - b["ry"] < 0.24
                and len(ob["clean"]) >= 4
                and not re.fullmatch(r"(?:详情|NONE|SSR|SR|R|COACH|TEAMM?BOARD)", ob["clean"], re.I)
                and not re.search(r"L[VWUY]\.?\s*\d+", ob["clean"], re.I)
            ]
            eff_bs.sort(key=lambda x: x["ry"])
            eff = eff_bs[0]["clean"] if eff_bs else ""
            protocols.append({"name": nm, "level": lv, "rarity": rarity, "effect": eff})
        p_score, p_clv = _extract_bottom_bar_meta(boxes, full_text)
        cap_used = cap_max = 0
        br_text = " ".join(b["clean"] for b in boxes if b["rx"] >= 0.78 and b["ry"] >= 0.85)
        m_pcap = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", br_text)
        if m_pcap:
            cu, cm = int(m_pcap.group(1)), int(m_pcap.group(2))
            if 0 <= cu <= cm <= 32:
                cap_used, cap_max = cu, cm
        return {
            "tab": tab,
            "record_score": 0,
            "challenge_level": 0,
            "cards": cards,
            "protocols": protocols,
            "protocol_used_cap": cap_used,
            "protocol_max_cap": cap_max,
            "passive_record_score": p_score,
            "passive_challenge_level": p_clv,
        }

    elif tab == "relay":
        lvl_boxes = [b for b in boxes if re.fullmatch(r"等级\s*(\d+)", b["clean"])]
        cost_boxes = [b for b in boxes if 0.18 <= b["rx"] <= 0.82 and 0.62 <= b["ry"] <= 0.76 and re.fullmatch(r"\d{3,6}", b["clean"])]
        used_names: set[str] = set()
        for b in sorted(boxes, key=lambda x: (round(x["ry"], 1), x["rx"])):
            if not (0.18 <= b["rx"] <= 0.82 and 0.35 <= b["ry"] <= 0.78):
                continue
            if _norm_cmp(b["clean"]).upper() in _RELAY_NOISE_SET or re.fullmatch(r"(?:等级\s*\d+|\d+)", b["clean"]):
                continue
            nm = _resolve_known(b["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.72)
            if not nm or nm in used_names:
                continue
            used_names.add(nm)
            lv = 0
            near_lvs = [lb for lb in lvl_boxes if abs(lb["rx"] - b["rx"]) < 0.06 and 0.005 <= (b["ry"] - lb["ry"]) <= 0.08]
            if near_lvs:
                near_lvs.sort(key=lambda lb: b["ry"] - lb["ry"])
                lv = int(re.search(r"(\d+)", near_lvs[0]["clean"]).group(1))  # type: ignore[union-attr]
            c_val = 0
            near_costs = [cb for cb in cost_boxes if abs(cb["rx"] - b["rx"]) < 0.06 and 0.008 <= (cb["ry"] - b["ry"]) <= 0.075]
            if near_costs:
                near_costs.sort(key=lambda cb: cb["ry"] - b["ry"])
                c_val = int(near_costs[0]["clean"])
            cards.append({"name": nm, "level": lv, "cost": c_val})
        p_score, p_clv = _extract_bottom_bar_meta(boxes, full_text)
        relay_used_cost = 0
        m_rtot = re.search(r"参赛记录总评分\D{0,4}(\d{3,6})\s*/\s*(\d{4,6})", full_text)
        if m_rtot:
            relay_used_cost = int(m_rtot.group(1))
            raw_b = m_rtot.group(2)
            rtot_val = _norm_record_score(int(raw_b))
            # Guard against right bracket '】' misread as trailing digit '1' (e.g. '472801' vs bottom-bar '47280')
            if p_score > 0:
                if raw_b.startswith(str(p_score)) and len(raw_b) == len(str(p_score)) + 1:
                    pass  # keep clean bottom-bar p_score
                elif rtot_val <= 250000 and abs(rtot_val - p_score) <= p_score * 0.15:
                    p_score = rtot_val
            elif rtot_val > 250000 and len(raw_b) == 6 and raw_b[-1] in ("1", "7"):
                p_score = int(raw_b[:5])
            else:
                p_score = rtot_val
        return {
            "tab": tab,
            "record_score": 0,
            "challenge_level": 0,
            "cards": cards,
            "protocols": protocols,
            "relay_used_score": relay_used_cost,
            "relay_budget": p_score,
            "passive_record_score": p_score,
            "passive_challenge_level": p_clv,
        }

    elif tab == "record":
        m = re.search(r"评分\s*[|｜Il]?\s*(\d{3,6})", full_text)
        record_score = _norm_record_score(int(m.group(1))) if m else 0
        # Parse right-panel 团队信念加成 key/value pairs (supports decimals e.g. +9.5%, +7.5%)
        rec_mods: dict[str, Any] = {}
        record_mod_rows_found = 0
        right_bs = sorted([b for b in boxes if b["rx"] >= 0.72 and 0.32 <= b["ry"] <= 0.96], key=lambda x: x["ry"])
        key_map = {
            "初始粉丝": ("init_fans", 1.0),
            "初始积分": ("init_pt", 1.0),
            "初始意志": ("init_will", 1.0),
            "初始逻辑": ("init_logic", 1.0),
            "初始感知": ("init_sense", 1.0),
            "粉丝成长": ("fans_growth_pct", 0.01),
            "积分成长": ("pt_growth_pct", 0.01),
            "意志成长": ("will_growth_pct", 0.01),
            "逻辑成长": ("logic_growth_pct", 0.01),
            "感知成长": ("sense_growth_pct", 0.01),
        }
        for lb in right_bs:
            matched_key = next((k for k in key_map if k in lb["clean"]), None)
            if not matched_key:
                continue
            record_mod_rows_found += 1
            mod_k, mult = key_map[matched_key]
            m_inline = re.search(r"([+\-＋－]?\s*\d+(?:\.\d+)?)\s*%?", lb["clean"].replace(matched_key, ""))
            val_str = m_inline.group(1).replace(" ", "") if m_inline else ""
            val_box: dict[str, Any] | None = lb if val_str else None
            if not val_str:
                nums = [
                    ob for ob in right_bs
                    if ob is not lb and abs(ob["ry"] - lb["ry"]) <= 0.025 and ob["rx"] > lb["rx"]
                    and re.search(r"[+\-＋－]?\s*\d+(?:\.\d+)?", ob["clean"])
                ]
                if nums:
                    nums.sort(key=lambda ob: ob["rx"])
                    m_nv = re.search(r"([+\-＋－]?\s*\d+(?:\.\d+)?)", nums[0]["clean"])
                    val_str = m_nv.group(1).replace(" ", "") if m_nv else ""
                    val_box = nums[0] if val_str else None
            if val_str:
                val_str = val_str.translate(str.maketrans("＋－", "+-"))
                num_v = float(val_str)
                # Recover dropped red minus sign (e.g. '-4%' read as '4%' on frame_054) via text color
                if num_v > 0 and not val_str.startswith(("+", "-")) and arr is not None and val_box is not None:
                    ah, aw, _ = arr.shape
                    x0c = max(0, int(aw * (val_box["rx0"] - 0.012)))
                    x1c = min(aw, int(aw * (val_box["rx1"] + 0.006)))
                    y0c = max(0, int(ah * (val_box["ry0"] - 0.004)))
                    y1c = min(ah, int(ah * (val_box["ry1"] + 0.004)))
                    if x1c > x0c + 4 and y1c > y0c + 4:
                        sub_v = arr[y0c:y1c, x0c:x1c].astype(np.int16)
                        r_px = int(((sub_v[:, :, 0] - sub_v[:, :, 1]) > 25).sum())
                        g_px = int(((sub_v[:, :, 1] - sub_v[:, :, 0]) > 15).sum())
                        if r_px >= 20 and r_px > g_px * 2:
                            num_v = -num_v
                rec_mods[mod_k] = round(num_v * mult, 5) if mult != 1.0 else (int(num_v) if num_v.is_integer() else num_v)
        p_score, p_clv = _extract_bottom_bar_meta(boxes, full_text)
        if not record_score and not p_score:
            left_scores = [int(b["clean"]) for b in boxes if 0.25 <= b["rx"] <= 0.42 and re.fullmatch(r"\d{4,6}", b["clean"])]
            if left_scores:
                record_score = sum(left_scores)
        return {
            "tab": tab,
            "record_score": record_score or p_score,
            "challenge_level": 0,
            "cards": cards,
            "protocols": protocols,
            "record_modifiers": rec_mods,
            "record_mod_rows_found": record_mod_rows_found,
            "passive_record_score": p_score,
            "passive_challenge_level": p_clv,
        }
    elif tab == "level":
        # Prefer center big LVx badge (NEVER threshold numbers like [27000]/[45000]!)
        for b in boxes:
            if 0.35 <= b["rx"] <= 0.65 and 0.35 <= b["ry"] <= 0.58:
                ml = re.fullmatch(r"L[VWUY]\.?\s*(\d{1,2})", b["clean"], re.I)
                if ml:
                    challenge_level = int(ml.group(1))
                    break
        if not challenge_level:
            m = re.search(r"(?:挑战等级|L[VWUY]\.?)\s*(\d{1,2})", full_text, re.I)
            challenge_level = int(m.group(1)) if m else 0
        p_score, p_clv = _extract_bottom_bar_meta(boxes, full_text)
        m_cur = re.search(r"当前参赛记录评分\D{0,4}(\d{4,6})", full_text)
        if m_cur:
            p_score = _norm_record_score(int(m_cur.group(1)))
        return {
            "tab": tab,
            "record_score": 0,
            "challenge_level": challenge_level or p_clv,
            "cards": cards,
            "protocols": protocols,
            "passive_record_score": p_score,
            "passive_challenge_level": challenge_level or p_clv,
        }
    p_score, p_clv = _extract_bottom_bar_meta(boxes, full_text)
    if tab == "level" and challenge_level == 0:
        challenge_level = p_clv

    return {
        "tab": tab,
        "record_score": record_score,
        "challenge_level": challenge_level,
        "cards": cards,
        "protocols": protocols,
        "passive_record_score": p_score,
        "passive_challenge_level": p_clv,
    }


# ---------------------------------------------------------------------------
# CHAR_SCHEDULE extractor
# ---------------------------------------------------------------------------

def _detect_icon_talent_left_of(rgb: Image.Image, rx0: float, ry0: float, ry1: float) -> tuple[str, float]:
    w, h = rgb.size
    box_h = max(14, int((ry1 - ry0) * h * 1.15))
    x1 = max(2, int(rx0 * w) - 1)
    x0 = max(0, x1 - int(box_h * 1.25))
    y0 = max(0, int(((ry0 + ry1) * 0.5) * h - box_h * 0.55))
    y1 = min(h, y0 + box_h)
    if x1 <= x0 + 6 or y1 <= y0 + 6:
        return "", 0.0
    crop = np.asarray(rgb.crop((x0, y0, x1, y1)))
    R = crop[:, :, 0].astype(np.int16)
    G = crop[:, :, 1].astype(np.int16)
    B = crop[:, :, 2].astype(np.int16)
    # Isolate white glyph strictly inside the purple/blue circular badge (avoiding adjacent punctuation/digits)
    badge = (B > R + 12) & (B > G + 4) & (B > 95)
    white = (R > 195) & (G > 195) & (B > 195)
    if int(badge.sum()) >= 20:
        b_cl = np_morph_close(badge, 5)
        bn, bl, bst, _ = np_connected_components(b_cl, connectivity=8)
        if bn > 1:
            # Prefer largest badge-like blob near right/center of the crop
            best_b = max(range(1, bn), key=lambda i: int(bst[i][4]))
            if int(bst[best_b][4]) >= 25:
                in_white = white & (bl == best_b)
                if int(in_white.sum()) >= 8:
                    white = in_white
    if int(white.sum()) < 8:
        return "", 0.0
    ys, xs = np.nonzero(white)
    tight = white[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.uint8)
    return _classify_talent_glyph(tight)


def _find_paired_green_tab_anchors(arr: np.ndarray) -> list[tuple[float, float, float]]:
    """Detect stream card reward-row anchors via paired vertical green tabs (Δx = 254 * s).

    Runs strict clean-screenshot thresholds first, then relaxed photo-tolerance
    thresholds and left-edge extraction for solid mint pills (handling laptop
    white-balance shift on reward tabs).
    Returns deduplicated (x_px, y_px, scale_s) tuples sorted top-to-bottom.
    """
    h, w, _ = arr.shape
    x_lo, x_hi = int(w * 0.48), min(w, int(w * 0.80))
    y_lo, y_hi = int(h * 0.20), min(h, int(h * 0.96))
    roi = arr[y_lo:y_hi, x_lo:x_hi]
    if roi.size == 0:
        return []
    R = roi[:, :, 0].astype(np.int16)
    G = roi[:, :, 1].astype(np.int16)
    B = roi[:, :, 2].astype(np.int16)
    out: list[tuple[float, float, float]] = []

    def _pair_parts(parts: list[tuple[float, float, float, float]]) -> None:
        if len(parts) < 2:
            return
        parts.sort(key=lambda t: t[1])
        for i, p in enumerate(parts):
            for q in parts[i + 1:]:
                if q[1] > p[1] + p[2] * 0.14:
                    break
                if abs(q[1] - p[1]) > p[2] * 0.14 or abs(q[2] - p[2]) > p[2] * 0.31:
                    continue
                s = abs(q[0] - p[0]) / 254.0
                if s <= 0.0 or s > p[2] / 20.0 or s < p[2] / 52.0:
                    continue
                left_x = min(p[0], q[0])
                x = left_x - 3.5 * s
                y = (p[1] + q[1]) * 0.5
                if x + 440.0 * s > w + 2.0 or y - 48.0 * s < 0.0:
                    continue
                if not any(np.hypot(kx - x, ky - y) < s * 16.0 for kx, ky, _ in out):
                    out.append((x, y, s))

    for gr_thr, gb_thr in ((44, 31), (28, 20), (28, -8)):
        mask = (G > 146) & ((G - R) > gr_thr) & ((G - B) > gb_thr)
        _, _, st, _ = np_connected_components(mask, connectivity=4)
        parts: list[tuple[float, float, float, float]] = []
        for bx, by, bw, bh, area in st[1:]:
            if bh >= 11 and bw >= 1 and 0.04 < (bw / float(bh)) < 0.37 and area >= bh * bw * 0.40:
                parts.append((float(bx + x_lo) + bw * 0.5, float(by + y_lo) + bh * 0.5, float(bh), float(bw)))
        _pair_parts(parts)
        # Solid pale-green/mint reward pills (W > 0.37*H): extract their left vertical edge stripe
        if gr_thr == 28 and gb_thr == -8:
            edge_m = np.zeros_like(mask, dtype=bool)
            for bx, by, bw, bh, area in st[1:]:
                if 14 <= bh <= 52 and bw >= int(bh * 1.8) and area >= bh * bw * 0.35:
                    edge_m[by:by + bh, bx:min(mask.shape[1], bx + 3)] = mask[by:by + bh, bx:min(mask.shape[1], bx + 3)]
            if edge_m.any():
                _, _, est, _ = np_connected_components(edge_m, connectivity=4)
                eparts: list[tuple[float, float, float, float]] = []
                for bx, by, bw, bh, area in est[1:]:
                    if bh >= 12 and bw >= 1 and area >= bh * 0.5:
                        eparts.append((float(bx + x_lo) + bw * 0.5, float(by + y_lo) + bh * 0.5, float(bh), float(bw)))
                _pair_parts(eparts)
    out.sort(key=lambda t: (round(t[1] / max(1.0, t[2] * 20.0)), t[0]))
    return out


def _estimate_stress_bar(
    arr: np.ndarray,
    stress_box: dict[str, Any] | None,
) -> int | None:
    """Measure fill ratio (0..100) of the left-panel stress bar track as a sanity cross-check."""
    h, w, _ = arr.shape
    if stress_box is not None:
        y0 = max(0, int(h * (stress_box["ry0"] - 0.004)))
        y1 = min(h, int(h * (stress_box["ry1"] + 0.004)))
        x0 = max(0, int(w * (stress_box["rx0"] - 0.025)))
        x1 = min(w, int(w * min(0.32, stress_box["rx0"] + 0.24)))
    else:
        y0, y1 = int(h * 0.245), int(h * 0.295)
        x0, x1 = int(w * 0.042), int(w * 0.295)
    if y1 <= y0 + 6 or x1 <= x0 + 40:
        return None
    sb = arr[y0:y1, x0:x1]
    R = sb[:, :, 0].astype(np.int16)
    G = sb[:, :, 1].astype(np.int16)
    B = sb[:, :, 2].astype(np.int16)
    # Warm amber/yellow, green, or red fill inside the stress track pill
    fill_m = (
        ((R > 160) & (G > 110) & ((R - B) > 55) & ((G - B) > 35))
        | ((G > 140) & ((G - R) > 35) & ((G - B) > 25))
        | ((R > 165) & ((R - G) > 45) & ((R - B) > 45))
    )
    col_fill = fill_m.mean(axis=0)
    cols = np.nonzero(col_fill > 0.28)[0]
    if cols.size < 8:
        return None
    fill_l = int(cols[0])
    fill_r = int(cols[-1])
    # Measure contiguous fill span starting from left (allow tiny dark glyph gaps)
    gap = 0
    end_c = fill_l
    for c in range(fill_l, sb.shape[1]):
        if col_fill[c] > 0.22:
            end_c = c
            gap = 0
        else:
            gap += 1
            if gap >= max(22, int(w * 0.015)):
                break
    fill_w = max(0, end_c - fill_l + 1)
    if fill_w < 6:
        return None
    # Locate dark pill right border edge if crisp; else fall back to standard left-panel bar width
    sb_lum = sb.mean(axis=2)
    mid_slice = sb_lum[sb.shape[0] // 3:max(sb.shape[0] // 3 + 1, (2 * sb.shape[0]) // 3), :]
    track_w = 0.0
    search_start = max(fill_l + int(w * 0.185), fill_r + 10)
    search_end = min(sb.shape[1] - 2, fill_l + int(w * 0.225))
    if search_end > search_start:
        dark_col = (mid_slice[:, search_start:search_end] < 115).mean(axis=0)
        hits = np.nonzero(dark_col > 0.65)[0]
        if hits.size:
            track_w = float((search_start + hits[-1]) - fill_l)
    if track_w < w * 0.185 or track_w > w * 0.225:
        # Proportional fallback matching the standard 虚环 left-panel stress pill width (~0.197 * w)
        track_w = w * 0.197
    est = int(round(max(0.0, min(1.0, fill_w / track_w)) * 100.0))
    return est if 5 <= est <= 100 else None


def _decode_avatar_badge_digit(
    arr: np.ndarray,
    cx: float,
    cy: float,
    d_step: float,
) -> int:
    """Decode bottom-right dark digit of a single yellow avatar talent badge (returns 0..19 or -1)."""
    h, w, _ = arr.shape
    half = max(8.0, d_step * 0.34)
    sy0 = max(0, int(round(cy - half * 0.15)))
    sy1 = min(h, int(round(cy + half * 1.45)))
    sx0 = max(0, int(round(cx + half * 0.12)))
    sx1 = min(w, int(round(cx + half * 1.90)))
    if sx1 <= sx0 + 5 or sy1 <= sy0 + 6:
        return -1
    lum = arr[sy0:sy1, sx0:sx1].mean(axis=2)
    ws, hs = lum.shape[1], lum.shape[0]
    best_d: int | None = None
    best_sc = -1.0
    for use_clear in (True, False):
        for thr in (100, 115, 130, 145):
            raw_m = lum < thr
            ff = np_border_clear(raw_m) if use_clear else raw_m
            dn, dl, ds, dc = np_connected_components(ff, connectivity=8)
            min_area = max(4, int(hs * ws * 0.035))
            cands: list[tuple[float, float, int]] = []
            for di in range(1, dn):
                bx, by, bw, bh = int(ds[di][0]), int(ds[di][1]), int(ds[di][2]), int(ds[di][3])
                area = int(ds[di][4])
                if area < min_area or bh < max(6, int(hs * 0.32)) or bw > bh * 1.25:
                    continue
                # When border_clear is skipped, reject huge pill-frame strokes touching 2+ outer borders
                if not use_clear and (bw >= ws * 0.80 or bh >= hs * 0.88):
                    continue
                if not use_clear and bx == 0 and by == 0:
                    continue
                cx_r = dc[di][0] / float(max(1, ws))
                cy_r = dc[di][1] / float(max(1, hs))
                if cx_r >= 0.12 and cy_r >= 0.18:
                    cands.append((area * 0.02 + cx_r * 1.0 + cy_r * 0.6, float(dc[di][0]), di))
            if not cands:
                continue
            cands.sort(reverse=True)
            # Check two-digit 10..19 pair first
            if len(cands) >= 2:
                c1, c2 = sorted(cands[:2], key=lambda t: t[1])
                bb1, bb2 = ds[c1[2]], ds[c2[2]]
                y_ov = min(bb1[1] + bb1[3], bb2[1] + bb2[3]) - max(bb1[1], bb2[1])
                x_gap = bb2[0] - (bb1[0] + bb1[2])
                if y_ov >= min(bb1[3], bb2[3]) * 0.55 and -2 <= x_gap <= max(5, int(ws * 0.25)):
                    ys1, xs1 = np.nonzero(dl == c1[2])
                    ys2, xs2 = np.nonzero(dl == c2[2])
                    d1, s1 = _match_talent_digit((dl[ys1.min():ys1.max() + 1, xs1.min():xs1.max() + 1] == c1[2]).astype(np.uint8))
                    d2, s2 = _match_talent_digit((dl[ys2.min():ys2.max() + 1, xs2.min():xs2.max() + 1] == c2[2]).astype(np.uint8))
                    if d1 == 1 and d2 is not None and s1 >= 0.65 and s2 >= 0.65:
                        if 0.45 <= (bb2[2] / float(max(1, bb1[2]))) <= 2.2 and 0.65 <= (bb2[3] / float(max(1, bb1[3]))) <= 1.5:
                            return 10 + d2
            bi = cands[0][2]
            ys, xs = np.nonzero(dl == bi)
            gt = (dl[ys.min():ys.max() + 1, xs.min():xs.max() + 1] == bi).astype(np.uint8)
            d, sc = _match_talent_digit(gt)
            if d is not None and sc > best_sc:
                best_sc, best_d = sc, d
        if best_d is not None and best_sc >= 0.55:
            break
    # Fast upscaled OCR fallback when pixel template matching fails (e.g. '2'/'3' halo touching rim)
    if best_d is None or best_sc < 0.52:
        try:
            ox0 = max(0, int(round(cx + half * 0.05)))
            ox1 = min(w, int(round(cx + half * 1.95)))
            oy0 = max(0, int(round(cy - half * 0.05)))
            oy1 = min(h, int(round(cy + half * 1.50)))
            if ox1 > ox0 + 6 and oy1 > oy0 + 6:
                sub = arr[oy0:oy1, ox0:ox1]
                # Keep dark digit pixels crisp on white background
                slum = sub.mean(axis=2)
                bw_im = Image.fromarray(np.where(slum < 115, 0, 255).astype(np.uint8), mode="L")
                up = bw_im.resize((bw_im.width * 3, bw_im.height * 3), Image.Resampling.NEAREST).convert("RGB")
                # Pad with white border for PP-OCRv5 line rec
                pad = ImageOps.expand(up, border=10, fill=(255, 255, 255))
                rec_txt, rec_sc = ocr_rec_line(pad)
                m_rd = re.search(r"([0-9])", rec_txt or "")
                if m_rd and rec_sc >= 0.55:
                    return int(m_rd.group(1))
        except Exception:
            pass
    return best_d if (best_d is not None and best_sc >= 0.42) else -1


def _extract_schedule_avatar_talents(arr: np.ndarray) -> list[dict[str, int]]:
    """Extract bottom-left 4 avatar talent rows ({歌,舞,游,杂}) when visible in CHAR_SCHEDULE."""
    h, w, _ = arr.shape
    # Start at x0=0.005 so Avatar 1 (星瞳)'s leftmost 歌 badge (~rx=0.026) is never clipped!
    x0, y0 = int(w * 0.005), int(h * 0.80)
    x1, y1 = int(w * 0.43), int(h * 0.90)
    if x1 <= x0 + 60 or y1 <= y0 + 20:
        return []
    crop = arr[y0:y1, x0:x1]
    R = crop[:, :, 0].astype(np.int16)
    G = crop[:, :, 1].astype(np.int16)
    B = crop[:, :, 2].astype(np.int16)
    ym = (R > 125) & (G > 125) & ((R + G - 2 * B) > 65) & ((R - B) > 25)
    cl = np_morph_close(ym, 7)
    _, _, st, _ = np_connected_components(cl, connectivity=8)
    min_sz = max(10, int(h * 0.013))
    badges: list[tuple[float, float]] = []
    for bx, by, bw, bh, area in st[1:]:
        if bw >= min_sz and bh >= min_sz and area >= max(90, min_sz * min_sz * 0.55) and bw <= bh * 1.65:
            badges.append((float(x0 + bx + bw * 0.5), float(y0 + by + bh * 0.5)))
    if len(badges) < 4:
        return []
    badges.sort(key=lambda t: t[0])
    cxs = np.array([b[0] for b in badges], dtype=np.float64)
    cys = np.array([b[1] for b in badges], dtype=np.float64)
    diffs = np.diff(cxs)
    small = diffs[(diffs >= w * 0.012) & (diffs <= w * 0.028)]
    if small.size == 0:
        return []
    d = float(np.median(small))
    best_fit: tuple[float, float, float, float, list[tuple[int, int, int, float]]] | None = None
    for P_mul in np.linspace(4.15, 4.75, 25):
        P = P_mul * d
        for bi in range(min(4, len(cxs))):
            for slot0 in range(4):
                cand_x0 = cxs[bi] - slot0 * d
                matched: list[tuple[int, int, int, float]] = []
                used: set[tuple[int, int]] = set()
                for b_idx, cx in enumerate(cxs):
                    best_dist, best_as = 1e9, None
                    for av in range(4):
                        for sl in range(4):
                            if (av, sl) in used:
                                continue
                            dist = abs(cx - (cand_x0 + av * P + sl * d))
                            if dist < best_dist:
                                best_dist, best_as = dist, (av, sl)
                    if best_as is not None and best_dist <= 0.28 * d:
                        matched.append((b_idx, best_as[0], best_as[1], best_dist))
                        used.add(best_as)
                if len(matched) < 4:
                    continue
                min_av = min(m[1] for m in matched)
                score = len(matched) * 100.0 - sum(m[3] for m in matched) - min_av * 20.0
                if best_fit is None or score > best_fit[0]:
                    best_fit = (score, cand_x0, P, d, matched)
    if best_fit is None:
        return []
    _, fx0, fP, fd, matched = best_fit
    # Reject accidental clusters that span less than 2 avatars
    if len({m[1] for m in matched}) < 2:
        return []
    # Fit mild tilt line y(x) = slope * x + intercept on matched yellow badge centers
    mx = np.array([cxs[m[0]] for m in matched], dtype=np.float64)
    my = np.array([cys[m[0]] for m in matched], dtype=np.float64)
    if mx.size >= 3 and (mx.max() - mx.min()) > 10.0:
        slope, intercept = np.polyfit(mx, my, 1)
        if abs(slope) > 0.08:
            slope, intercept = 0.0, float(np.median(my))
    else:
        slope, intercept = 0.0, float(np.median(my))

    grid = [[0, 0, 0, 0] for _ in range(4)]
    for _, av, sl, _ in matched:
        gx = fx0 + av * fP + sl * fd
        gy = slope * gx + intercept
        val = _decode_avatar_badge_digit(arr, gx, gy, fd)
        grid[av][sl] = val if val >= 0 else 1
    return [dict(zip(_TALENT_ORDER, row)) for row in grid]


def _scan_req_row_badges(arr: np.ndarray, x0_px: int, x1_px: int, y0_px: int, y1_px: int) -> list[tuple[float, str, float, str, bool]]:
    """Detect circular talent badges (yellow/white disc + dark glyph, or purple disc + white glyph)
    along a 直播要求 row left-to-right.

    Returns list of (rx_center, label, score, mode['Y'|'W'|'P'], has_red_zero).
    """
    h, w, _ = arr.shape
    x0, x1 = max(0, x0_px), min(w, x1_px)
    y0, y1 = max(0, y0_px), min(h, y1_px)
    if x1 <= x0 + 8 or y1 <= y0 + 8:
        return []
    crop = arr[y0:y1, x0:x1]
    R = crop[:, :, 0].astype(np.int16)
    G = crop[:, :, 1].astype(np.int16)
    B = crop[:, :, 2].astype(np.int16)
    mx = np.maximum(np.maximum(R, G), B)
    mn = np.minimum(np.minimum(R, G), B)
    lum = (R + G + B) / 3.0
    bh_row = y1 - y0
    yel = (R > 165) & (G > 165) & (B < 140) & ((R + G - 2 * B) > 85)
    wht = (R > 200) & (G > 200) & (B > 200) & ((mx - mn) < 38)
    pur = (B > R + 16) & (B > G + 14) & (B > 115) & (R < 185)
    badges: list[tuple[float, str, float, str, bool]] = []
    for mode, msk, is_dark_fg, close_k in (("Y", yel, True, 3), ("W", wht, True, 3), ("P", pur, False, 5)):
        dm = np_morph_close(msk, close_k)
        dn, dl, ds, _ = np_connected_components(dm, connectivity=8)
        for i in range(1, dn):
            bx, by, bw, bh_c, area = ds[i]
            if not (int(bh_row * 0.42) <= bw <= int(bh_row * 1.25) and int(bh_row * 0.42) <= bh_c <= int(bh_row * 1.25)):
                continue
            if area < int(bh_row * bh_row * 0.20):
                continue
            if abs(bw - bh_c) > max(6, int(bh_row * 0.30)):
                continue
            sub_disc = dl[by:by + bh_c, bx:bx + bw] == i
            # Fill interior dark glyph holes inside the disc mask (np_morph_close alone leaves thick dark glyphs hollow!)
            sub_filled = sub_disc | np_border_clear(~sub_disc)
            if is_dark_fg:
                fg = sub_filled & (lum[by:by + bh_c, bx:bx + bw] < 132)
            else:
                fg = sub_filled & (R[by:by + bh_c, bx:bx + bw] > 180) & (G[by:by + bh_c, bx:bx + bw] > 180) & (B[by:by + bh_c, bx:bx + bw] > 180)
            if int(fg.sum()) < 8:
                continue
            ys, xs = np.nonzero(fg)
            tight = fg[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.uint8)
            lbl, sc = _classify_talent_glyph(tight)
            if not lbl:
                continue
            rx_c = (x0 + bx + bw * 0.5) / float(w)
            rx_end = x0 + bx + bw
            red_roi = arr[y0:y1, rx_end:min(w, rx_end + int(bh_row * 0.62))].astype(np.int16)
            has_red_zero = False
            if red_roi.size:
                rc = int(((red_roi[:, :, 0] > 145) & ((red_roi[:, :, 0] - red_roi[:, :, 1]) > 50) & ((red_roi[:, :, 0] - red_roi[:, :, 2]) > 50)).sum())
                has_red_zero = rc >= 5
            if badges and abs(rx_c - badges[-1][0]) < 0.022:
                if sc > badges[-1][2]:
                    badges[-1] = (rx_c, lbl, sc, mode, has_red_zero)
            else:
                badges.append((rx_c, lbl, sc, mode, has_red_zero))
    badges.sort(key=lambda t: t[0])
    # Deduplicate overlapping detections from different color masks
    dedup: list[tuple[float, str, float, str, bool]] = []
    for bd in badges:
        if dedup and (bd[0] - dedup[-1][0]) < 0.022:
            if bd[2] > dedup[-1][2]:
                dedup[-1] = bd
        else:
            dedup.append(bd)
    return dedup


def _scan_req_row_icons(arr: np.ndarray, x0_px: int, x1_px: int, y0_px: int, y1_px: int) -> list[tuple[float, str, float]]:
    """Detect talent glyph icons (歌/舞/游/杂) along a 直播要求 row left-to-right."""
    return [(rx, lbl, sc) for rx, lbl, sc, _, _ in _scan_req_row_badges(arr, x0_px, x1_px, y0_px, y1_px)]


def _extract_char_schedule(
    rgb: Image.Image,
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
    arr: np.ndarray | None = None,
    skip_avatar_talents: bool = False,
) -> dict[str, Any]:
    if arr is None:
        arr = np.asarray(rgb)
    h, w, _ = arr.shape
    known_chars = entities["characters"]
    stress_box = next((b for b in boxes if b["rx"] < 0.35 and 0.16 <= b["ry"] <= 0.38 and re.search(r"\d{1,3}\s*/\s*100", b["clean"])), None)
    char_name = ""
    name_cands = [b for b in boxes if b["rx"] < 0.35 and 0.08 <= b["ry"] <= 0.32 and not re.search(r"\d{1,3}\s*/\s*100", b["clean"])]
    known_hits = []
    for b in name_cands:
        kn = _fuzzy_find(b["clean"], known_chars, CHAR_ALIASES, min_ratio=0.62)
        if kn and not any(k in kn for k in ("总览", "技能", "芯盒", "心盒")):
            known_hits.append((b, kn))
    if known_hits:
        if stress_box is not None:
            known_hits.sort(key=lambda pair: abs(stress_box["ry"] - pair[0]["ry"]))
        else:
            known_hits.sort(key=lambda pair: pair[0]["ry"])
        char_name = known_hits[0][1]
    elif stress_box is not None:
        # Never invent garbage unknown names like "啤里" from bright backgrounds;
        # first try high-contrast direct line OCR crop directly above stress_box.
        cy1 = max(2, int(h * (stress_box["ry0"] - 0.002)))
        cy0 = max(0, int(h * (stress_box["ry0"] - 0.072)))
        cx0 = max(0, int(w * 0.008))
        cx1 = min(w, int(w * 0.22))
        if cy1 > cy0 + 8 and cx1 > cx0 + 16:
            crop_nm = rgb.crop((cx0, cy0, cx1, cy1))
            rec_nm, rec_sc = ocr_rec_line(crop_nm)
            kn_crop = _fuzzy_find(rec_nm, known_chars, CHAR_ALIASES, min_ratio=0.58)
            if kn_crop and not any(k in kn_crop for k in ("总览", "技能", "芯盒", "心盒")):
                char_name = kn_crop
            elif rec_sc >= 0.85:
                # Try dark-enhanced copy (boost subtle white text on bright window blinds)
                g_arr = np.asarray(crop_nm.convert("L"), dtype=np.float32)
                if g_arr.mean() > 165:
                    inv = Image.fromarray(np.clip((g_arr - 210.0) * 5.0 + 128.0, 0, 255).astype(np.uint8)).convert("RGB")
                    rec2, _ = ocr_rec_line(inv)
                    kn2 = _fuzzy_find(rec2, known_chars, CHAR_ALIASES, min_ratio=0.55)
                    if kn2 and not any(k in kn2 for k in ("总览", "技能", "芯盒", "心盒")):
                        char_name = kn2
        if not char_name:
            for b in sorted(name_cands, key=lambda x: abs(stress_box["ry"] - x["ry"])):
                dy = stress_box["ry"] - b["ry"]
                if 0.012 <= dy <= 0.095 and b["rx0"] < 0.12:
                    kn = _fuzzy_find(b["clean"], known_chars, CHAR_ALIASES, min_ratio=0.62)
                    if kn and not any(k in kn for k in ("总览", "技能", "芯盒", "心盒")):
                        char_name = kn
                        break
    # Stress & preview parsing: inspect the stress_box row first so split boxes
    # like '0/100' + '20/100' (with '>', '》', '7', '→', or dropped arrow) parse reliably.
    stress_explicit = False
    stress_cur = 0
    stress_next = 0
    has_arrow_preview = False
    stress_row_text = ""
    if stress_box is not None:
        stress_row_bs = sorted(
            [b for b in boxes if b["rx"] < 0.35 and abs(b["ry"] - stress_box["ry"]) <= 0.025],
            key=lambda b: b["rx"],
        )
        stress_row_text = " ".join(b["clean"] for b in stress_row_bs)
        s_matches = [
            int(m.group(1))
            for m in re.finditer(r"(\d{1,3})\s*/\s*100", stress_row_text)
            if 0 <= int(m.group(1)) <= 100
        ]
        if s_matches:
            stress_explicit = True
            if len(s_matches) >= 2:
                stress_cur = s_matches[0]
                stress_next = s_matches[1]
            elif re.search(r"[>》〉→›»]\s*\d{1,3}\s*/\s*100", stress_row_text):
                # Left side of arrow was clipped/misread (e.g. '00' + '>20/100' on frame_080)
                stress_next = s_matches[0]
                stress_cur = 0
                left_num = next(
                    (b for b in stress_row_bs if b["rx"] < stress_box["rx"] and re.fullmatch(r"\d{1,3}", b["clean"])),
                    None,
                )
                if left_num is not None:
                    lv = int(left_num["clean"])
                    stress_cur = 0 if left_num["clean"] in ("0", "00") else (lv if lv <= stress_next else 0)
                try:
                    sc_x0 = max(0, int(w * 0.015))
                    sc_x1 = min(w, int(w * 0.145))
                    sc_y0 = max(0, int(h * (stress_box["ry0"] - 0.005)))
                    sc_y1 = min(h, int(h * (stress_box["ry1"] + 0.005)))
                    if sc_x1 > sc_x0 + 16 and sc_y1 > sc_y0 + 8:
                        sr_txt, _ = ocr_rec_line(rgb.crop((sc_x0, sc_y0, sc_x1, sc_y1)))
                        sr_ms = [int(m.group(1)) for m in re.finditer(r"(\d{1,3})\s*/\s*100", sr_txt or "") if 0 <= int(m.group(1)) <= 100]
                        if len(sr_ms) >= 2:
                            stress_cur, stress_next = sr_ms[0], sr_ms[1]
                except Exception:
                    pass
            else:
                stress_cur = s_matches[0]
                # Also handle merged separator form where second /100 might follow > / 》 / 7 / →
                m_pair = re.search(
                    r"(\d{1,3})\s*/\s*100\s*(?:[>》〉→›»一\-]+|7)\s*(\d{1,3})\s*/\s*100",
                    stress_row_text,
                )
                stress_next = int(m_pair.group(2)) if (m_pair and 0 <= int(m_pair.group(2)) <= 100) else stress_cur
            has_arrow_preview = (stress_next != stress_cur) or bool(
                re.search(r"[>》〉→›»]", stress_row_text)
            )
    if not stress_explicit:
        m_stress = re.search(
            r"(\d{1,3})\s*/\s*100(?:\s*(?:[>》〉→›»一\-]+|7|\s)?\s*(\d{1,3})\s*/\s*100)?",
            full_text,
        )
        if m_stress and 0 <= int(m_stress.group(1)) <= 100:
            stress_explicit = True
            stress_cur = int(m_stress.group(1))
            if m_stress.group(2) and 0 <= int(m_stress.group(2)) <= 100:
                stress_next = int(m_stress.group(2))
            else:
                stress_next = stress_cur
            has_arrow_preview = (stress_next != stress_cur) or bool(
                stress_box and re.search(r"[>》〉→›»]", stress_box["clean"])
            )
    stress_bar_est = _estimate_stress_bar(arr, stress_box)
    # NEVER let pixel bar estimate overwrite an explicit /100 numeric read (especially 0/100)
    if not stress_explicit and stress_bar_est is not None:
        stress_cur = stress_bar_est
        stress_next = stress_bar_est

    def _left_stat(label: str) -> tuple[int, int, dict[str, Any] | None]:
        lbs = [b for b in boxes if b["rx"] < 0.30 and 0.45 <= b["ry"] <= 0.66 and label in b["clean"]]
        if not lbs:
            return 0, 0, None
        lb = lbs[0]
        raw_nums = [
            b for b in boxes
            if abs(b["rx"] - lb["rx"]) < 0.04 and 0.005 < b["ry"] - lb["ry"] < 0.055
            and (re.fullmatch(r"\d{1,4}", b["clean"]) or re.fullmatch(r"[Aa]\d{1,2}", b["clean"]))
        ]
        raw_nums.sort(key=lambda b: b["ry"])
        val = 0
        nb: dict[str, Any] | None = lb
        if raw_nums:
            nb = raw_nums[0]
            s_val = nb["clean"]
            if s_val[0] in ("A", "a"):
                s_val = "4" + s_val[1:]
            val = int(s_val)
        else:
            cx0 = max(0, int(w * (lb["rx0"] - 0.012)))
            cx1 = min(w, int(w * (lb["rx1"] + 0.012)))
            cy0 = max(0, int(h * (lb["ry1"] + 0.002)))
            cy1 = min(h, int(h * (lb["ry1"] + 0.042)))
            if cx1 > cx0 + 8 and cy1 > cy0 + 8:
                rec_s, _ = ocr_rec_line(rgb.crop((cx0, cy0, cx1, cy1)))
                m_rs = re.search(r"(\d{1,4})", (rec_s or "").replace("A", "4"))
                if m_rs:
                    val = int(m_rs.group(1))
        # Extract green preview +Δ delta directly below the stat number
        delta_v = 0
        d_bs = [
            b for b in boxes
            if abs(b["rx"] - lb["rx"]) < 0.04 and 0.025 < b["ry"] - lb["ry"] < 0.075
            and re.fullmatch(r"[+＋]\s*(\d{1,3})", b["clean"])
        ]
        if d_bs:
            d_bs.sort(key=lambda b: b["ry"])
            delta_v = int(re.sub(r"\D", "", d_bs[0]["clean"]) or 0)
        return val, delta_v, nb

    will, will_d, will_b = _left_stat("意志")
    logic, logic_d, logic_b = _left_stat("逻辑")
    sense, sense_d, sense_b = _left_stat("感知")
    stat_deltas = {"will": will_d, "logic": logic_d, "sense": sense_d}

    # Training-preview detection: X/100 > Y/100 arrow OR green +Δ pixels under left-panel stat numbers
    stat_bs = [b for b in (will_b, logic_b, sense_b) if b is not None]
    if stat_bs:
        dy0 = max(0, int(h * (max(b["ry1"] for b in stat_bs) - 0.006)))
        dy1 = min(h, int(h * (max(b["ry1"] for b in stat_bs) + 0.036)))
        dx0 = max(0, int(w * (min(b["rx0"] for b in stat_bs) - 0.02)))
        dx1 = min(w, int(w * (max(b["rx1"] for b in stat_bs) + 0.02)))
    else:
        dy0, dy1, dx0, dx1 = int(h * 0.60), int(h * 0.66), int(w * 0.04), int(w * 0.28)
    d_roi = arr[dy0:dy1, dx0:dx1]
    green_preview = False
    if d_roi.size > 0:
        Rd = d_roi[:, :, 0].astype(np.int16)
        Gd = d_roi[:, :, 1].astype(np.int16)
        Bd = d_roi[:, :, 2].astype(np.int16)
        strict_g = int(((Gd > 135) & ((Gd - Bd) > 75) & ((Gd - Rd) > 45)).sum())
        relaxed_g = int(((Gd > 120) & ((Gd - Bd) > 38) & ((Gd - Rd) > 25)).sum())
        green_preview = (strict_g > 20) or (relaxed_g > 45)
    is_preview = bool(has_arrow_preview or green_preview)

    # Person icon before ≤ is often misread by OCR as a digit (e.g. 直播2≤3 / 直播2<3).
    _cap_re = re.compile(r"直播[^\d≤<＜≦=]{0,4}\d?\s*[≤<＜≦=]\s*([1-4])")
    right_cap_text = " ".join(b["clean"] for b in boxes if b["rx"] > 0.72 and 0.45 <= b["ry"] <= 0.72)
    m_cap = _cap_re.search(right_cap_text) or _cap_re.search(full_text)
    stream_cap_ui = int(m_cap.group(1)) if m_cap else 0

    # Locate stream cards using BOTH "直播要求" OCR boxes AND paired green-tab anchors (Δx = 254 * s)
    req_labels = [b for b in boxes if 0.50 <= b["rx"] <= 0.80 and "直播要求" in b["clean"]]
    green_anchors = _find_paired_green_tab_anchors(arr)
    card_anchors: list[dict[str, Any]] = []
    for rb in sorted(req_labels, key=lambda x: x["ry"]):
        # Default scale inferred from OCR height (~24 * s)
        s_est = max(0.35, min(2.0, ((rb["ry1"] - rb["ry0"]) * h) / 24.0))
        card_anchors.append({
            "req_ry": rb["ry"],
            "req_x0": rb["rx0"],
            "req_x1": min(0.82, rb["rx0"] + 0.24),
            "s": s_est,
            "rb": rb,
            "from_green": False,
        })
    for gx, gy, gs in green_anchors:
        # In scan.js coordinates: 直播要求 row sits at y - 64.7 * s, left edge at x - 13 * s
        req_ry = (gy - 64.7 * gs) / float(h)
        req_x0 = max(0.45, (gx - 13.0 * gs) / float(w))
        req_x1 = min(0.84, (gx + 512.0 * gs) / float(w))
        dedup_tol = (16.0 * gs) / float(h)
        matched_a = next((ca for ca in card_anchors if abs(ca["req_ry"] - req_ry) < max(0.025, dedup_tol)), None)
        if matched_a is not None:
            matched_a["s"] = gs
            matched_a["from_green"] = True
            matched_a["req_x0"] = min(matched_a["req_x0"], req_x0)
            matched_a["req_x1"] = max(matched_a["req_x1"], req_x1)
        elif 0.15 <= req_ry <= 0.92:
            card_anchors.append({
                "req_ry": req_ry,
                "req_x0": req_x0,
                "req_x1": req_x1,
                "s": gs,
                "rb": None,
                "from_green": True,
            })
    card_anchors.sort(key=lambda a: a["req_ry"])
    # Drop spurious green-tab anchors (e.g. a card's green reward pill like 意志轰炸)
    # that lack a 直播要求 OCR box and sit inside the previous card body (< 0.13 below).
    filtered_anchors: list[dict[str, Any]] = []
    for ca in card_anchors:
        if ca.get("from_green") and ca.get("rb") is None and filtered_anchors:
            if (ca["req_ry"] - filtered_anchors[-1]["req_ry"]) < 0.13:
                continue
        filtered_anchors.append(ca)
    card_anchors = filtered_anchors

    # Parse visible stream cards
    streams: list[dict[str, Any]] = []
    _ATTR_IDX = {"意志": 0, "逻辑": 1, "感知": 2}
    for ci, ca in enumerate(card_anchors):
        req_ry = ca["req_ry"]
        cx0 = max(0.48, ca["req_x0"] - 0.02)
        cx1 = min(0.775, max(ca["req_x1"], cx0 + 0.19))
        s = ca["s"]
        rb = ca["rb"]
        next_ry = card_anchors[ci + 1]["req_ry"] - 0.08 if (ci + 1 < len(card_anchors)) else (req_ry + 0.18)
        card_bot = min(req_ry + 0.18, max(req_ry + 0.10, next_ry))

        # Title is directly above 直播要求
        t_cands = [
            b for b in boxes
            if cx0 <= b["rx"] <= cx1 and 0.015 < (req_ry - b["ry"]) < 0.085
            and not any(k in b["clean"] for k in ("粉丝", "积分", "参与者", "主持人"))
        ]
        if not t_cands:
            continue
        t_cands.sort(key=lambda b: req_ry - b["ry"])
        raw_t = t_cands[0]["clean"]
        m_st = re.search(r"[+＋]\s*(\d{1,2})", raw_t)
        st_cost = int(m_st.group(1)) if m_st else 0
        title_clean = re.sub(r"(?:[+＋]\s*\d+|[+＋★☆✨🔥])", "", raw_t)
        title = _resolve_known(title_clean, DEFAULT_STREAMS, STREAM_ALIASES, min_ratio=0.60)
        if not title:
            continue
        canon_priors = _STREAM_CANON_REQS.get(title, ())

        # Multi-requirement (1..4 badges) scan along the 直播要求 row
        ry_tol = max(0.025, (22.0 * s) / float(h))
        row_bs = sorted(
            [
                b for b in boxes
                if abs(b["ry"] - req_ry) <= ry_tol and cx0 <= b["rx"] <= cx1
                and (b is rb or rb is None or b["rx"] > rb["rx0"] + 0.01)
            ],
            key=lambda b: b["rx"],
        )
        req_tokens: list[tuple[int, int, float, float, float, bool]] = []
        for rvb in row_bs:
            rc = rvb["clean"]
            matches = list(re.finditer(r"(\d)\s*/\s*(\d)", rc))
            if matches:
                n_chars = max(1, len(rc))
                span_x = rvb["rx1"] - rvb["rx0"]
                for m_f in matches:
                    tok_rx0 = rvb["rx0"] + span_x * (m_f.start() / float(n_chars))
                    req_tokens.append((int(m_f.group(1)), int(m_f.group(2)), tok_rx0, rvb["ry0"], rvb["ry1"], rvb is not rb))
            elif rvb is not rb:
                m_f2 = re.search(r"([0-4])\s*([1-9])$", _norm_digits(rc))
                if m_f2:
                    req_tokens.append((int(m_f2.group(1)), int(m_f2.group(2)), rvb["rx0"], rvb["ry0"], rvb["ry1"], True))

        reqs: dict[str, str] = {}
        unmet = 0
        req_pitch_fallback = (92.0 * s) / float(w)
        scan_x0 = int(((rb["rx1"] - 0.004) if rb is not None else (ca["req_x0"] + 0.048)) * w)
        scan_bh = max(16, int(((rb["ry1"] - rb["ry0"]) * h * 1.15) if rb is not None else (28 * s)))
        row_badges = _scan_req_row_badges(
            arr,
            scan_x0,
            int(cx1 * w),
            int(req_ry * h - scan_bh * 0.55),
            int(req_ry * h + scan_bh * 0.55),
        )
        # Prefer colored-disc badge detection when it catches >= as many badges as OCR tokens
        # (handles merged OCR strings like '1/11/1A1/1' and '11' + '1/100/1' reliably!).
        if row_badges and len(row_badges) >= max(len(req_tokens), 1):
            for bi_idx, (bd_rx, icon_lbl, icon_sc, bd_mode, has_red_zero) in enumerate(row_badges[:4]):
                # Use known-stream canon prior ONLY when a single icon is low-confidence
                if len(row_badges) == 1 and len(canon_priors) == 1 and icon_sc < 0.85:
                    icon_lbl = canon_priors[0]
                if not icon_lbl or icon_lbl in reqs:
                    continue
                # Match fraction token immediately right of this badge if available
                tok_m = None
                for cur_n, tot_n, tok_rx0, _, _, _ in req_tokens:
                    if -0.004 <= (tok_rx0 - bd_rx) <= 0.030:
                        tok_m = (cur_n, tot_n)
                        break
                if has_red_zero:
                    cur_v, tot_v = (0, tok_m[1]) if (tok_m and tok_m[1] >= 1) else (0, 1)
                elif bd_mode in ("W", "Y"):
                    # White/yellow discs are only rendered for MET requirements; guard against merged OCR '0/1' bleeding left
                    cur_v, tot_v = (tok_m[0], tok_m[1]) if (tok_m and tok_m[0] >= tok_m[1]) else (1, 1)
                elif tok_m is not None:
                    cur_v, tot_v = tok_m
                else:
                    cur_v, tot_v = 0, 1
                reqs[icon_lbl] = f"{cur_v}/{tot_v}"
                if cur_v < tot_v:
                    unmet += 1
        else:
            for ti, (cur_n, tot_n, tok_rx0, tok_ry0, tok_ry1, can_probe_icon) in enumerate(req_tokens[:4]):
                icon_lbl, icon_sc = ("", 0.0)
                if row_badges and ti < len(row_badges):
                    icon_lbl, icon_sc = row_badges[ti][1], row_badges[ti][2]
                elif can_probe_icon:
                    icon_lbl, icon_sc = _detect_icon_talent_left_of(rgb, tok_rx0, tok_ry0, tok_ry1)
                    if icon_sc < 0.52 and ti > 0:
                        prev_rx0 = req_tokens[0][2]
                        if abs((tok_rx0 - prev_rx0) - ti * req_pitch_fallback) < req_pitch_fallback * 0.45:
                            p_lbl, p_sc = _detect_icon_talent_left_of(rgb, prev_rx0 + ti * req_pitch_fallback, tok_ry0, tok_ry1)
                            if p_sc > icon_sc:
                                icon_lbl, icon_sc = p_lbl, p_sc
                if len(req_tokens) == 1 and len(canon_priors) == 1 and (not icon_lbl or icon_sc < 0.85):
                    icon_lbl = canon_priors[0]
                if icon_lbl and icon_lbl not in reqs:
                    reqs[icon_lbl] = f"{cur_n}/{tot_n}"
                    if cur_n < tot_n:
                        unmet += 1

        # Reward rows below 直播要求: 粉丝 / 积分 / 参与者(common_bonus) / 主持人(host_bonus) / 心得卡
        card_band = [b for b in boxes if cx0 <= b["rx"] <= cx1 and req_ry + 0.01 < b["ry"] < card_bot]
        fans = pt = 0
        card_name = ""
        common_bonus = [0, 0, 0]
        host_bonus = [0, 0, 0]
        # Pass 1: explicitly anchor fans to '粉丝' row and pt to '积分' row so pt >= 200 (e.g. +203/+223) never overwrites fans!
        fs_b = next((cb for cb in card_band if cb["clean"] == "粉丝"), None)
        if fs_b is not None:
            for ob in sorted([b for b in card_band if abs(b["ry"] - fs_b["ry"]) < 0.022 and b["rx"] > fs_b["rx"]], key=lambda x: x["rx"]):
                ds = re.sub(r"\D", "", ob["clean"])
                if ds and int(ds) >= 500:
                    fans = int(ds)
                    break
        jf_b = next((cb for cb in card_band if cb["clean"] == "积分"), None)
        if jf_b is not None:
            for ob in sorted([b for b in card_band if abs(b["ry"] - jf_b["ry"]) < 0.022 and b["rx"] > jf_b["rx"]], key=lambda x: x["rx"]):
                ds = re.sub(r"\D", "", ob["clean"])
                if ds and 20 <= int(ds) <= 999:
                    pt = int(ds)
                    break
        for cb in card_band:
            txt = cb["clean"]
            # Check host / participant bonus rows first
            m_role = re.search(r"(主持[人入]?|参与[者老省]?)\s*(意志|逻辑|感知)(?:\s*[+＋]\s*(\d{1,3}))?", txt)
            if m_role:
                role_s, attr_s, val_s = m_role.group(1), m_role.group(2), m_role.group(3)
                val_n = int(val_s) if val_s else 0
                if not val_n:
                    # Look for nearest +N box strictly to the RIGHT on the same row
                    plus_cands = [
                        ob for ob in card_band
                        if abs(ob["ry"] - cb["ry"]) < 0.022 and 0.002 < (ob["rx"] - cb["rx1"]) < 0.10
                        and re.search(r"[+＋]\s*\d{1,3}", ob["clean"])
                    ]
                    if plus_cands:
                        plus_cands.sort(key=lambda ob: ob["rx"] - cb["rx1"])
                        m_p = re.search(r"[+＋]\s*(\d{1,3})", plus_cands[0]["clean"])
                        val_n = int(m_p.group(1)) if m_p else 0
                if val_n > 0:
                    dest = host_bonus if role_s.startswith("主持") else common_bonus
                    dest[_ATTR_IDX[attr_s]] += val_n
                continue
            if txt.startswith("+"):
                v = int(re.sub(r"\D", "", txt) or 0)
                if v >= 1000 and fans == 0:
                    fans = v
                elif 20 <= v < 1000 and pt == 0:
                    # Exclude small stat-bonus +N values that belong to a 参与者/主持人 label on the same row
                    has_role_left = any(
                        abs(ob["ry"] - cb["ry"]) < 0.022 and 0.0 < (cb["rx"] - ob["rx"]) < 0.12
                        and re.search(r"(?:主持[人入]?|参与[者老省]?)", ob["clean"])
                        for ob in card_band
                    )
                    if not has_role_left:
                        pt = v
            elif (
                re.fullmatch(r"[\u4e00-\u9fff]{2,6}", txt)
                and txt not in ("粉丝", "积分", "意志", "逻辑", "感知", "日程", "直播", "训练", "休息")
                and not any(k in txt for k in ("参与者", "主持人", "直播要求"))
            ):
                resolved_c = _resolve_known(txt, entities["cards"], CARD_ALIASES, min_ratio=0.72)
                if resolved_c:
                    card_name = resolved_c

        is_hot = any(
            any(hk in cb["clean"] for hk in ("火爆", "火热", "加成"))
            for cb in boxes
            if cx0 <= cb["rx"] <= cx1 and (req_ry - 0.14) <= cb["ry"] <= card_bot
        )
        streams.append({
            "title": title, "stress": st_cost, "fans": fans, "pt": pt,
            "card": card_name, "reqs": reqs, "unmet_count": unmet,
            "common_bonus": common_bonus, "host_bonus": host_bonus,
            "is_hot": is_hot,
        })

    # Scheduled yellow checkmark squares at top-right corner of each bottom-left avatar (ry 0.86..0.90)
    scheduled_slots: list[int] = []
    chk_roi = arr[int(h * 0.86):int(h * 0.90), int(w * 0.02):int(w * 0.30)].astype(np.int16)
    if chk_roi.size:
        ym_chk = (chk_roi[:, :, 0] > 200) & (chk_roi[:, :, 1] > 195) & (chk_roi[:, :, 2] < 135) & ((chk_roi[:, :, 0] - chk_roi[:, :, 2]) > 75)
        for i, cx in enumerate((0.055, 0.118, 0.181, 0.244)):
            bx0 = max(0, int((cx - 0.032) * w))
            bx1 = min(ym_chk.shape[1], int((cx - 0.008) * w))
            if bx1 > bx0 and int(ym_chk[:, bx0:bx1].sum()) >= 120:
                scheduled_slots.append(i + 1)

    avatar_talents = [] if skip_avatar_talents else _extract_schedule_avatar_talents(arr)

    plans: list[str] = []
    plan_hdr = next(
        (b for b in boxes if b["rx"] < 0.25 and 0.55 <= b["ry"] <= 0.80 and "今日安排" in b["clean"]),
        None,
    )
    if plan_hdr is not None:
        p_cands = sorted(
            [
                b for b in boxes
                if b["rx"] < 0.26 and 0.015 < (b["ry"] - plan_hdr["ry"]) < 0.095
                and b["clean"] not in ("粉丝", "积分", "意志", "逻辑", "感知", "日程")
                and not any(tag in b["clean"] for tag in ("粉丝积分", "意志逻辑", "未安排", "待安排", "暂无"))
            ],
            key=lambda b: b["rx"],
        )
        for pc in p_cands:
            txt_p = pc["clean"]
            hit = ""
            if "休息" in txt_p:
                hit = "休息"
            else:
                hit = _resolve_known(txt_p, DEFAULT_TRAININGS, TRAINING_ALIASES, min_ratio=0.72) or _resolve_known(txt_p, DEFAULT_STREAMS, STREAM_ALIASES, min_ratio=0.68)
            if hit and hit not in plans:
                plans.append(hit)
    if not plans:
        left_plan_text = " ".join(b["clean"] for b in boxes if b["rx"] < 0.24 and 0.62 <= b["ry"] <= 0.82)
        for tr in DEFAULT_TRAININGS:
            if tr in left_plan_text:
                plans.append(tr)
                break
    plan = plans[0] if plans else ""

    # Extract on-screen 3x3 final training rates from RIGHT panel only (never match LEFT 今日安排!)
    train_rates: dict[str, list[int]] = {}
    tr_hdrs = []
    for tr in DEFAULT_TRAININGS:
        hb = next((b for b in boxes if 0.45 <= b["rx"] <= 0.85 and tr in b["clean"]), None)
        if hb is not None:
            tr_hdrs.append((hb["ry"], tr, hb))
    tr_hdrs.sort(key=lambda x: x[0])
    for idx_h, (hy, tr_name, hb) in enumerate(tr_hdrs):
        y_end = tr_hdrs[idx_h + 1][0] - 0.01 if idx_h + 1 < len(tr_hdrs) else 0.99
        body_cands = []
        for b in boxes:
            if not (hy + 0.03 < b["ry"] < y_end):
                continue
            if not (0.52 <= b["rx"] <= 0.80):
                continue
            m_g = re.fullmatch(r"[+＋]\s*(\d{1,3})", b["clean"].strip())
            if m_g and 5 <= int(m_g.group(1)) <= 300:
                body_cands.append((b["rx"], int(m_g.group(1))))
        body_cands.sort(key=lambda x: x[0])
        if len(body_cands) == 3:
            train_rates[tr_name] = [g[1] for g in body_cands]

    return {
        "character": char_name,
        "stress_cur": stress_cur,
        "stress_next": stress_next,
        "stress_bar_est": stress_bar_est,
        "is_preview": is_preview,
        "will": will,
        "logic": logic,
        "sense": sense,
        "stat_deltas": stat_deltas,
        "current_plan": plan,
        "current_plans": plans,
        "stream_cap_ui": stream_cap_ui,
        "scheduled_slots": scheduled_slots,
        "avatar_talents": avatar_talents,
        "sub_mode": "stream" if streams else ("train" if train_rates or any(b["rx"] >= 0.45 and any(t in b["clean"] for t in DEFAULT_TRAININGS) for b in boxes) else "overview"),
        "streams": streams,
        "trainings": [],
        "train_rates": train_rates,
        "has_mercenary_opt": "雇佣兵" in full_text,
    }


# ---------------------------------------------------------------------------
# SHOP_CORE_BOX & CORE_BOX extractors (strict 6x6 grid check + [待购买] split)
# ---------------------------------------------------------------------------

def _local_seam(med: np.ndarray, pad: int = 8) -> np.ndarray:
    p = np.pad(med, pad, mode="edge")
    cs = np.concatenate([[0.0], np.cumsum(p)])
    w = pad * 2 + 1
    seam = np.clip((cs[w:] - cs[:-w]) / float(w) - med, 0.0, 35.0)
    return np.convolve(seam, [0.5, 1.0, 0.5], mode="same") / 2.0


def _find_grid_anchor(arr: np.ndarray) -> dict[str, float] | None:
    """Detect yellow star box & lock genuine full 6x6 board via 1D dark-seam optimization."""
    h, w, _ = arr.shape
    y_lo, y_hi = int(h * 0.02), int(h * 0.34)
    x_lo, x_hi = int(w * 0.22), int(w * 0.50)
    sub = arr[y_lo:y_hi, x_lo:x_hi].astype(np.int16)
    if sub.size == 0:
        return None
    ym = (sub[:, :, 0] > 175) & (sub[:, :, 1] > 170) & ((sub[:, :, 0] + sub[:, :, 1] - 2 * sub[:, :, 2]) > 80) & (np.abs(sub[:, :, 0] - sub[:, :, 1]) < 40)
    cl = np_morph_close(ym, 5)
    cn, _, cst, _ = np_connected_components(cl, connectivity=8)
    best_cc = None
    for cbx, cby, cbw, cbh, area in cst[1:]:
        if cbw >= max(40, int(w * 0.035)) and cbh >= max(15, int(h * 0.02)) and 1.4 <= cbw / float(max(1, cbh)) <= 5.5:
            if best_cc is None or area > best_cc[4]:
                best_cc = (cbx, cby, cbw, cbh, area)
    if best_cc is None:
        # Fallback: yellow star box occluded by HUD -> lock 6x6 directly via 1D dark seams
        lum = arr.mean(axis=2).astype(np.float32)
        sr = _local_seam(np.median(lum[:, int(w * 0.35):int(w * 0.72)], axis=1))
        sc_p = _local_seam(np.median(lum[int(h * 0.45):int(h * 0.92), :], axis=0))
        ks = np.arange(7)
        best_fb: tuple[float, float, float, float] | None = None
        for pitch in np.linspace(0.095 * h, 0.135 * h, 41):
            y_hi_c = min(int(h * 0.36), h - int(round(5.8 * pitch)))
            x_hi_c = min(int(w * 0.38), w - int(round(5.8 * pitch)))
            if y_hi_c <= int(h * 0.18) or x_hi_c <= int(w * 0.32):
                continue
            y_cands = np.arange(int(h * 0.18), y_hi_c + 1, 2)
            x_cands = np.arange(int(w * 0.32), x_hi_c + 1, 2)
            yi_arr = np.clip(np.round(y_cands[:, None] + ks[None, :] * pitch).astype(int), 0, h - 1)
            xi_arr = np.clip(np.round(x_cands[:, None] + ks[None, :] * pitch).astype(int), 0, w - 1)
            y_sc = sr[yi_arr].mean(axis=1)
            x_sc = sc_p[xi_arr].mean(axis=1)
            yi, xi = int(np.argmax(y_sc)), int(np.argmax(x_sc))
            tot = float(y_sc[yi] + x_sc[xi])
            if best_fb is None or tot > best_fb[0]:
                best_fb = (tot, float(x_cands[xi]), float(y_cands[yi]), float(pitch))
        if best_fb is None or best_fb[0] < 24.0:
            return None
        return {"x0": best_fb[1], "y0": best_fb[2], "pitch": best_fb[3], "seam_score": round(best_fb[0], 2)}
    cbx, cby, cbw, cbh, _ = best_cc
    sx0, sy0 = x_lo + cbx, y_lo + cby
    sx1, sy1 = sx0 + cbw, sy0 + cbh
    sw, sh = float(cbw), float(cbh)
    fb_p = 0.792 * sw
    # Partial zoomed photos cannot contain a full 6-row grid below the star box
    if sy1 + 5.1 * fb_p > h + 15:
        return None

    lum = arr.mean(axis=2).astype(np.float32)
    xa0, xb0 = max(0, int(sx0 + 0.15 * sw)), min(w, int(sx0 + 0.15 * sw + 6.0 * fb_p))
    y_min = max(sy1 + int(0.5 * sh), sy1 + 10)
    if xb0 <= xa0 + 20 or y_min >= h - 40:
        return None

    sr = _local_seam(np.median(lum[:, xa0:xb0], axis=1))
    sc_p = _local_seam(np.median(lum[y_min:min(h, y_min + int(6.0 * fb_p)), :], axis=0))
    ks = np.arange(7)
    best: tuple[float, float, float, float] | None = None
    for pitch in np.linspace(0.73 * sw, 0.90 * sw, 50):
        gs = 6.0 * pitch
        if sy1 + 4.9 * pitch > h + 15:
            continue
        ymx = min(h - int(round(5.0 * pitch)), sy1 + int(2.0 * sh))
        if ymx <= y_min:
            continue
        y_cands = np.arange(y_min, ymx + 1, 1)
        y_raw = y_cands[:, None] + ks[None, :] * pitch
        vy = (y_raw >= 0) & (y_raw <= h - 4)
        yi_arr = np.clip(np.round(y_raw).astype(int), 0, h - 1)
        y_sc = np.where(vy.sum(axis=1) >= 6, (sr[yi_arr] * vy).sum(axis=1) / np.maximum(1.0, vy.sum(axis=1)), -1e6)
        xmn, xmx = max(0, int(sx0 - 0.08 * sw)), min(w - int(round(gs)), int(sx0 + 0.45 * sw))
        if xmx <= xmn:
            continue
        x_cands = np.arange(xmn, xmx + 1, 1)
        xi_arr = np.clip(np.round(x_cands[:, None] + ks[None, :] * pitch).astype(int), 0, w - 1)
        x_sc = sc_p[xi_arr].mean(axis=1)
        yi, xi = int(np.argmax(y_sc)), int(np.argmax(x_sc))
        if y_sc[yi] < 0:
            continue
        tot = float(y_sc[yi] + x_sc[xi]) - abs(float(pitch) / sw - 0.792) * 8.0
        if best is None or tot > best[0]:
            best = (tot, float(x_cands[xi]), float(y_cands[yi]), float(pitch))
    if best is None or best[0] < 6.0:
        return None
    return {"x0": best[1], "y0": best[2], "pitch": best[3], "seam_score": round(best[0], 2)}


def _scan_6x6_cells(
    arr: np.ndarray,
    anchor: dict[str, float],
    boxes: list[dict[str, Any]],
    entities: dict[str, list[str]],
    unlockable_limit: int | None,
    hud_rects: list[tuple[float, float, float, float]] | None = None,
) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]]]:
    h, w, _ = arr.shape
    x0, y0, pitch = anchor["x0"], anchor["y0"], anchor["pitch"]
    feats: dict[tuple[int, int], dict[str, Any]] = {}
    for r in range(1, 7):
        for c in range(1, 7):
            cx0, cy0 = int(round(x0 + (c - 1) * pitch)), int(round(y0 + (r - 1) * pitch))
            cx1, cy1 = int(round(x0 + c * pitch)), int(round(y0 + r * pitch))
            ccx, ccy = (cx0 + cx1) * 0.5 / float(w), (cy0 + cy1) * 0.5 / float(h)
            in_hud = bool(hud_rects) and any(hx0 <= ccx <= hx1 and hy0 <= ccy <= hy1 for hx0, hy0, hx1, hy1 in hud_rects)
            band = max(4, int(pitch * 0.08))
            inner = arr[max(0, cy0 + band):min(h, cy1 - band):3, max(0, cx0 + band):min(w, cx1 - band):3]
            if inner.size == 0:
                feats[(r, c)] = {"rect": (cx0, cy0, cx1, cy1), "lum": 0.0, "bright": 0.0, "sat": 0.0, "pb": 0.0, "gb": 0.0, "gi": 0.0, "txt": "", "std": 0.0, "in_hud": in_hud}
                continue
            lum = inner.mean(axis=2)
            sat = (inner.max(axis=2).astype(np.int16) - inner.min(axis=2).astype(np.int16)) > 30
            gi = (inner[:, :, 1] > 150) & (inner[:, :, 1].astype(np.int16) - inner[:, :, 2].astype(np.int16) > 55)
            ring = arr[max(0, cy0 + 2):min(h, cy1 - 2):3, max(0, cx0 + 2):min(w, cx1 - 2):3]
            pb = float(((ring[:, :, 0] > 165) & (ring[:, :, 2] > 150) & (ring[:, :, 0].astype(np.int16) - ring[:, :, 1].astype(np.int16) > 40)).mean()) if ring.size else 0.0
            gb = float(((ring[:, :, 1] > 155) & (ring[:, :, 1].astype(np.int16) - ring[:, :, 2].astype(np.int16) > 55)).mean()) if ring.size else 0.0
            txt = "".join(b["clean"] for b in boxes if cx0 / w <= b["rx"] <= cx1 / w and cy0 / h <= b["ry"] <= cy1 / h)
            feats[(r, c)] = {
                "rect": (cx0, cy0, cx1, cy1), "lum": float(lum.mean()), "bright": float((lum > 168).mean()),
                "sat": float(sat.mean()), "gi": float(gi.mean()), "pb": pb, "gb": gb, "txt": txt,
                "med": float(np.median(lum)), "std": float(lum.std()), "in_hud": in_hud,
            }

    # Detect 2x2 mecha slots (ignore HUD-occluded cells)
    cands: list[tuple[float, int, int, int | None, int | None]] = []
    for r in range(1, 6):
        for c in range(1, 6):
            qs = [feats[(r + dr, c + dc)] for dr in (0, 1) for dc in (0, 1)]
            if any(q["in_hud"] for q in qs):
                continue
            ab, mb, asat = sum(q["bright"] for q in qs) / 4.0, min(q["bright"] for q in qs), sum(q["sat"] for q in qs) / 4.0
            qt = "".join(q["txt"] for q in qs)
            tl = feats[(r, c)]["txt"]
            has_anc = bool(re.search(r"SLOT|0[123]|综合战力|战力", qt, re.I))
            if ab > 0.35 and mb > 0.20 and (has_anc or (sum(q["gb"] for q in qs) > 0.25 and sum(q["gi"] for q in qs) > 0.30)):
                sm = re.search(r"0([123])", tl) or re.search(r"0([123])", qt)
                pm = re.search(r"(?:综合战力|战力)\D{0,2}(\d{2,4})", qt) or re.search(r"\b(\d{2,3})\b", feats[(r + 1, c + 1)]["txt"])
                sc = ab * 2.0 + asat + (3.0 if has_anc else 0.0) + (2.0 if re.search(r"SLOT|0[123]", tl, re.I) else 0.0)
                cands.append((sc, r, c, int(sm.group(1)) if sm else None, int(pm.group(1)) if pm else None))
    cands.sort(reverse=True)
    mechas: list[dict[str, Any]] = []
    occ: set[tuple[int, int]] = set()
    used_ids: set[int] = set()
    for _, r, c, sid, pwr in cands:
        fp = {(r + dr, c + dc) for dr in (0, 1) for dc in (0, 1)}
        if fp & occ or len(mechas) >= 3:
            continue
        occ.update(fp)
        if sid is None or sid in used_ids:
            sid = next((k for k in (1, 2, 3) if k not in used_ids), len(mechas) + 1)
        used_ids.add(sid)
        mechas.append({"slot_id": sid, "r": r, "c": c, "power": pwr or 0, "character": ""})
    mechas.sort(key=lambda m: m["slot_id"])

    # Compute glare-invariant locked-cell luminance baseline from uniform low-sat cells
    plain_lums = [
        f["lum"] for rc, f in feats.items()
        if rc not in occ and not f["in_hud"] and f["sat"] < 0.08 and f["std"] < 34.0 and f["pb"] < 0.08
    ]
    locked_med = float(np.median(plain_lums)) if plain_lums else 112.0

    allow_unl = (unlockable_limit is None) or (unlockable_limit > 0)
    cells: list[list[dict[str, Any]]] = []
    for r in range(1, 7):
        row: list[dict[str, Any]] = []
        for c in range(1, 7):
            f = feats[(r, c)]
            cx0, cy0, cx1, cy1 = f["rect"]
            cell: dict[str, Any] = {"r": r, "c": c, "state": "locked", "type": "locked", "attr": "", "stars": 0, "name": "", "special": False}
            if (r, c) in occ:
                ms = next((m for m in mechas if m["r"] <= r <= m["r"] + 1 and m["c"] <= c <= m["c"] + 1), None)
                cell.update(state="mecha", type="mecha", slot_id=ms["slot_id"] if ms else 0)
            elif f["in_hud"]:
                pass  # HUD-occluded cell stays conservatively locked
            elif allow_unl and (f["pb"] >= 0.08 or "可解锁" in f["txt"]):
                cell.update(state="unlockable", type="unlockable")
            elif f["sat"] >= 0.16 and f["std"] >= 36.0:
                attr = _classify_icon_color(arr, int(cx0 + pitch * 0.62), int(cy0 + pitch * 0.06), int(cx0 + pitch * 0.96), int(cy0 + pitch * 0.38))
                sm = re.search(r"[★☆*]\s*(\d{1,2})", f["txt"])
                nm = _resolve_text(re.sub(r"[★☆*]\s*\d+", "", f["txt"]), entities["cards"], CARD_ALIASES, min_ratio=0.72)
                cell.update(state="card", type="card", attr=attr, stars=int(sm.group(1)) if sm else 0, name=nm)
            elif f["lum"] > locked_med + 22.0 and f["std"] < 34.0 and f["sat"] < 0.08:
                cell.update(state="empty", type="empty")
            row.append(cell)
        cells.append(row)
    return cells, mechas


def _extract_right_panel_cards(
    arr: np.ndarray,
    boxes: list[dict[str, Any]],
    entities: dict[str, list[str]],
    is_shop: bool,
    shape_templates: list[tuple[str, int, int, np.ndarray, float]] | None = None,
) -> list[dict[str, Any]]:
    """Extract right-panel 装备心得 cards anchored below the tab header (multi-copy aware!)."""
    h, w, _ = arr.shape
    tab_bs = [b for b in boxes if any(k in b["clean"] for k in ("装备心得", "更换机体"))]
    has_full_eq_tab = any("装备心得" in b["clean"] for b in tab_bs)
    if tab_bs and has_full_eq_tab:
        rx0_f = max(0.70, min(b["rx0"] for b in tab_bs) - 0.04)
    elif tab_bs:
        rx0_f = min(0.74, max(0.70, min(b["rx0"] for b in tab_bs) - 0.06))
    else:
        rx0_f = 0.73
    ry0_f = (max(b["ry1"] for b in tab_bs) + 0.01) if tab_bs else 0.22
    rx0, ry0, rx1, ry1 = int(w * rx0_f), int(h * ry0_f), w, h

    # Detect white square card tiles dynamically
    tiles: list[tuple[int, int, int, int]] = []
    roi = arr[ry0:ry1, rx0:rx1]
    if roi.size > 0:
        white = (roi[:, :, 0] > 200) & (roi[:, :, 1] > 200) & (roi[:, :, 2] > 200)
        cl = np_morph_close(white, 5)
        _, _, st, _ = np_connected_components(cl, connectivity=8)
        for bx, by, bw, bh, area in st[1:]:
            if bw >= w * 0.032 and bh >= w * 0.025 and 0.55 <= bw / float(max(1, bh)) <= 1.65 and area >= bw * bh * 0.30:
                tiles.append((rx0 + bx, ry0 + by, rx0 + bx + bw, ry0 + by + bh))

    bag: list[dict[str, Any]] = []
    seen_names_ocr_only: set[str] = set()
    used_ocr_ids: set[int] = set()
    skip_words = (
        "装备心得", "更换机体", "保存并退出", "队列", "待购买", "可解锁",
        "通过", "或者", "前往", "获得", "拖动", "即可", "上场", "心得商店", "刷新", "列表",
    )
    exact_skip = {"购买", "回收", "买入", "刷新"}

    if tiles:
        tiles.sort(key=lambda t: (round(t[1] / max(1.0, h * 0.08)), t[0]))
        for ax0, ay0, ax1, ay1 in tiles:
            tw = max(1, ax1 - ax0)
            th = max(1, ay1 - ay0)
            ny0 = min(h - 2, ay0 + int(tw * (0.68 if th >= tw * 0.85 else 0.65)))
            ny1 = min(h, max(ay1 + int(tw * 0.35), ay0 + int(tw * 1.15)))
            n_bs = [
                b for b in boxes
                if b["rx1"] > (ax0 - 8) / w and b["rx0"] < (ax1 + 8) / w
                and (ax0 - 16) / w <= b["rx"] <= (ax1 + 16) / w
                and (ny0 - 8) / h <= b["ry"] <= (ny1 + 12) / h
                and not any(s in b["clean"] for s in skip_words)
                and b["clean"] not in exact_skip
            ]
            nm = ""
            if n_bs:
                n_bs.sort(key=lambda b: b["rx"])
                raw = _clean_text("".join(b["clean"] for b in n_bs))
                if 2 <= len(raw) <= 7 and not re.fullmatch(r"[\d\s]+", raw) and not any(s in raw for s in skip_words):
                    nm = _resolve_known(raw, entities["cards"], CARD_ALIASES, min_ratio=0.72)
                    if nm:
                        for bb in n_bs:
                            used_ocr_ids.add(id(bb))
            attr = _classify_icon_color(arr, int(ax0 + 0.56 * tw), int(ay0 + 0.01 * tw), ax1, int(ay0 + 0.44 * tw), allow_tint_fallback=True)
            if not nm and shape_templates:
                t_crop = arr[max(0, ay0 - 2):min(h, ay1 + 4), max(0, ax0 - 2):min(w, ax1 + 2)]
                sh_nm, sh_attr, _sc, _gp = _match_card_tile_shape(t_crop, shape_templates, allow_outer_margin=False)
                if sh_nm:
                    nm = sh_nm
                    attr = attr or sh_attr
            if not nm:
                continue
            seen_names_ocr_only.add(nm)
            in_cart = False
            if is_shop:
                in_cart = any(
                    "待购买" in ob["clean"]
                    and (ax0 - 18) / w <= ob["rx"] <= (ax1 + 18) / w
                    and (ay0 + int(tw * 0.35)) / h <= ob["ry"] <= (ny1 + 16) / h
                    for ob in boxes
                )
            icon_code = compute_card_art_code(arr[ay0:ay1, ax0:ax1]) if (0.82 <= (tw / float(th)) <= 1.20) else ""
            # Keep every distinct physical tile even if same card name appears twice!
            bag.append({"name": nm, "attr": attr, "stars": 1, "in_cart": in_cart, "icon_code": icon_code})

    # Union with OCR-only known cards in right panel NOT already covered by a white tile
    for b in sorted(boxes, key=lambda x: (round(x["ry"], 1), x["rx"])):
        if id(b) in used_ocr_ids:
            continue
        if b["rx"] < rx0_f or b["ry"] < ry0_f or any(s in b["clean"] for s in skip_words):
            continue
        if not (2 <= len(b["clean"]) <= 7) or re.fullmatch(r"[\d\sA-Za-z]+", b["clean"]):
            continue
        nm = _resolve_known(b["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.76)
        if not nm or nm in seen_names_ocr_only:
            continue
        seen_names_ocr_only.add(nm)
        in_cart = is_shop and any(
            "待购买" in ob["clean"] and abs(ob["rx"] - b["rx"]) < 0.06 and 0.0 <= (b["ry"] - ob["ry"]) <= 0.08
            for ob in boxes
        )
        bag.append({"name": nm, "attr": "", "stars": 1, "in_cart": in_cart})
    return bag


def _extract_shop_items(arr: np.ndarray, boxes: list[dict[str, Any]], entities: dict[str, list[str]]) -> list[dict[str, Any]]:
    h, w, _ = arr.shape
    pt_bs = sorted(
        [
            b for b in boxes
            if b["rx"] < 0.34 and 0.25 <= b["ry"] <= 0.90
            and ("免费" in b["clean"] or bool(re.fullmatch(r"\d+\s*PT", b["clean"], re.I)))
        ],
        key=lambda b: (round(b["ry"] * 5), b["rx"]),
    )
    items: list[dict[str, Any]] = []
    for idx, pb in enumerate(pt_bs, 1):
        is_free = "免费" in pb["clean"]
        price = 0 if is_free else int(re.sub(r"\D", "", pb["clean"]) or 0)
        # Skip the recycle-bin "拖动到此处出售 / 30PT" overlay label (shop prices are 60/120/360 or 0 free)
        if not is_free and price == 30:
            continue
        ncands = [
            b for b in boxes
            if abs(b["rx"] - pb["rx"]) < 0.055 and 0.008 < pb["ry"] - b["ry"] < 0.07
            and not any(k in b["clean"] for k in ("已有", "PT", "刷新", "免费", "大厂人脉", "拖动", "出售", "回收"))
        ]
        if not ncands:
            continue
        ncands.sort(key=lambda b: pb["ry"] - b["ry"])
        nm = _resolve_text(ncands[0]["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.72)
        if not nm or nm not in entities["cards"] and any(k in nm for k in ("拖动", "出售", "回收", "此处")):
            continue
        owned = any("已有" in ob["clean"] and abs(ob["rx"] - pb["rx"]) < 0.05 and 0.01 < pb["ry"] - ob["ry"] < 0.09 for ob in boxes)
        attr = _classify_icon_color(arr, int(w * (pb["rx"] + 0.005)), int(h * max(0.0, pb["ry"] - 0.15)), int(w * min(0.35, pb["rx"] + 0.055)), int(h * max(0.0, pb["ry"] - 0.06)))
        stiles = _find_white_square_tiles(
            arr,
            int(w * max(0.0, pb["rx"] - 0.055)),
            int(h * max(0.0, pb["ry"] - 0.21)),
            int(w * min(0.35, pb["rx"] + 0.055)),
            int(h * max(0.0, pb["ry"] - 0.03)),
            min_w=max(36, int(w * 0.032)),
            max_w=int(w * 0.095),
        )
        icon_code = ""
        if stiles:
            sx0, sy0, sx1, sy1 = max(stiles, key=lambda t: (t[2] - t[0]) * (t[3] - t[1]))
            icon_code = compute_card_art_code(arr[sy0:sy1, sx0:sx1])
        items.append({"slot": idx, "name": nm, "price": price, "is_free": is_free, "owned": owned, "attr": attr, "icon_code": icon_code})
    return items


def _extract_protocol_warehouse(
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
    arr: np.ndarray | None = None,
) -> dict[str, Any]:
    """Extract protocol cards/detail view (level, stars via lock-icon luminance, rarity, cost, main & sub skills)."""
    items: list[dict[str, Any]] = []
    # Detail page (single protocol with 协议详情 / 主要技能 / 补充技能)
    if "协议详情" in full_text or "主要技能" in full_text or "补充技能" in full_text:
        name = ""
        level = 0
        for b in boxes:
            m_lv = re.search(r"L[VWUY]\.?\s*(\d{1,2})\s*(.+)", b["clean"], re.I)
            if m_lv and b["rx"] < 0.55:
                level = int(m_lv.group(1))
                name = _resolve_text(m_lv.group(2).strip(), entities["protocols"], min_ratio=0.55)
                break
        if not level:
            for b in boxes:
                if b["rx"] < 0.55:
                    m_solo = re.fullmatch(r"L[VWUY]\.?\s*(\d{1,2})", b["clean"], re.I)
                    if m_solo:
                        level = int(m_solo.group(1))
                        break
        if not name:
            name = _fuzzy_find(full_text, entities["protocols"], min_ratio=0.6)
        # Filter lightning icon OCR glitch like "25P" -> "5" (valid costs are 1..15)
        cost = 0
        m_cost = re.search(r"(?<!\d)(\d{1,2})\s*P\b", full_text)
        if m_cost:
            cv = int(m_cost.group(1))
            if 1 <= cv <= 15:
                cost = cv
            elif cv >= 20 and (cv % 10) in range(1, 10):
                cost = cv % 10
        rar = "SSR" if "SSR" in full_text.upper() else ("SR" if "SR" in full_text.upper() else ("R" if re.search(r"\bR\b", full_text) else ""))
        main_skill = ""
        sub_skills: list[str] = []
        locked_stars: list[int] = []
        unlocked_lock_tiers: list[int] = []
        in_sub = ("补充技能" in full_text and "主要技能" not in full_text)
        h_img, w_img = (arr.shape[0], arr.shape[1]) if arr is not None else (0, 0)
        pending_lock_star: int | None = None
        for b in sorted([x for x in boxes if x["rx"] >= 0.48 and 0.25 <= x["ry"] <= 0.88], key=lambda x: x["ry"]):
            cl = b["clean"]
            if "补充技能" in cl:
                in_sub = True
                continue
            m_lk = re.search(r"([2345])星解锁", cl)
            if m_lk:
                st_req = int(m_lk.group(1))
                pending_lock_star = st_req
                # Sample left-side square icon for the row right below this badge (rx=0.545..0.582, ry=b.ry+0.03)
                is_locked = True
                if arr is not None and h_img > 0:
                    ry_row = min(0.95, b["ry"] + 0.032)
                    y0, y1 = max(0, int(h_img * (ry_row - 0.025))), min(h_img, int(h_img * (ry_row + 0.025)))
                    x0, x1 = max(0, int(w_img * 0.545)), min(w_img, int(w_img * 0.582))
                    patch = arr[y0:y1, x0:x1]
                    if patch.size > 0:
                        p25 = float(np.percentile(patch.mean(axis=2), 25))
                        is_locked = p25 >= 105.0
                if is_locked:
                    locked_stars.append(st_req)
                else:
                    unlocked_lock_tiers.append(st_req)
                continue
            if "协议详情" in cl or "主要技能" in cl or "提升" in cl or "EXP" in cl.upper() or "PROTOCOL" in cl.upper():
                continue
            if len(cl) >= 4:
                if not in_sub and not main_skill:
                    main_skill = re.sub(r"已掌握$", "", cl).strip()
                elif in_sub:
                    # Drop OCR row text belonging to a locked star badge right above it
                    if pending_lock_star in locked_stars:
                        pending_lock_star = None
                        continue
                    sub_skills.append(cl)
                    pending_lock_star = None
        # Infer exact stars from locked/unlocked tier badges (default 1 when 2* badge is locked!)
        if locked_stars:
            min_locked = min(locked_stars)
            if min_locked <= 2:
                inferred_stars = 1
            elif min_locked == 3:
                inferred_stars = 2
            elif min_locked == 4:
                inferred_stars = 2
            else:
                inferred_stars = 4
        elif unlocked_lock_tiers:
            inferred_stars = max(unlocked_lock_tiers)
        else:
            inferred_stars = 0  # unknown (top-of-page scroll before 2*/4* badges visible)
        if name:
            items.append({
                "name": name,
                "level": level,
                "stars": inferred_stars,
                "rarity": rar,
                "cost": cost,
                "main_skill": main_skill,
                "sub_skills": sub_skills,
                "locked_stars": sorted(set(locked_stars)),
            })
        return {"is_detail": True, "protocols": items}

    # Grid warehouse view (LV.XX Name cards)
    seen_names: set[str] = set()
    for b in sorted(boxes, key=lambda x: (round(x["ry"], 1), x["rx"])):
        m_lv = re.search(r"LV\.?\s*(\d{1,2})\s*([^\s]{2,14})", b["clean"], re.I)
        if not m_lv:
            continue
        lv = int(m_lv.group(1))
        raw_nm = m_lv.group(2).strip()
        nm = _resolve_text(raw_nm, entities["protocols"], min_ratio=0.55)
        if not nm or nm in seen_names:
            continue
        seen_names.add(nm)
        desc_cands = [
            x for x in boxes
            if (b["rx0"] - 0.03) <= x["rx0"] <= (b["rx0"] + 0.16)
            and 0.04 < (x["ry"] - b["ry"]) < 0.18
            and len(x["clean"]) >= 5 and "详情" not in x["clean"] and "LV." not in x["clean"].upper()
        ]
        # Group same-row segments (e.g. "晚上可组织夜聊大会，" + "全员恢复10压…")
        if desc_cands:
            desc_cands.sort(key=lambda x: (x["ry"], x["rx0"]))
            row_y = desc_cands[0]["ry"]
            same_row = [x for x in desc_cands if abs(x["ry"] - row_y) <= 0.025]
            same_row.sort(key=lambda x: x["rx0"])
            eff = "".join(x["clean"] for x in same_row)
        else:
            eff = ""
        items.append({"name": nm, "level": lv, "rarity": "SSR" if "SSR" in full_text.upper() else "", "cost": 0, "main_skill": eff, "sub_skills": []})
    return {"is_detail": False, "protocols": items}


# ---------------------------------------------------------------------------
# Official 58-card 24x24 shape + rarity + tag matcher (MIT virtualCircle-Helper)
# ---------------------------------------------------------------------------

_SHAPE_RARITY_RGB = np.array(
    [[97, 211, 112], [89, 178, 254], [176, 115, 254], [254, 215, 61], [235, 165, 235]],
    dtype=np.float32,
)
_SHAPE_TAG_RGB = np.array(
    [[184, 166, 254], [111, 193, 250], [254, 78, 138], [252, 254, 49]],
    dtype=np.float32,
)
_SHAPE_TAG_ATTRS = ("", "格挡", "闪避", "会心", "破招")
_SHAPE_CACHE: dict[str, Any] = {"len": -1, "templates": []}


def _get_card_shape_templates(card_shapes_db: dict[str, Any] | None) -> list[tuple[str, int, int, np.ndarray, float]]:
    if not isinstance(card_shapes_db, dict) or not card_shapes_db:
        return []
    n_cur = len(card_shapes_db)
    if _SHAPE_CACHE["len"] == n_cur and _SHAPE_CACHE["templates"]:
        return _SHAPE_CACHE["templates"]
    out: list[tuple[str, int, int, np.ndarray, float]] = []
    for cname, spec in card_shapes_db.items():
        if not isinstance(spec, dict):
            continue
        b64 = spec.get("b64")
        if not isinstance(b64, str) or len(b64) < 200:
            continue
        try:
            raw = np.frombuffer(base64.b64decode(b64), dtype=np.uint8)
            if raw.size != 576:
                continue
            vec = raw.astype(np.float32) / 255.0
            out.append((str(cname), int(spec.get("rank") or 0), int(spec.get("tag") or 0), vec, float(vec.sum())))
        except Exception:
            continue
    _SHAPE_CACHE["len"] = n_cur
    _SHAPE_CACHE["templates"] = out
    return out


def _scan_shape_24(mask: np.ndarray, size: int = 24) -> tuple[np.ndarray, float]:
    h, w = mask.shape
    ys, xs = np.nonzero(mask)
    a = np.zeros(size * size, dtype=np.float32)
    if len(ys) == 0:
        return a, 0.0
    bi = np.clip(((ys + 0.5) * size / h).astype(np.int32), 0, size - 1)
    bj = np.clip(((xs + 0.5) * size / w).astype(np.int32), 0, size - 1)
    np.add.at(a, bi * size + bj, float(size * size) / float(w * h))
    a = np.minimum(1.0, a)
    return a, float(a.sum())


def _match_card_tile_shape(
    cell: np.ndarray,
    templates: list[tuple[str, int, int, np.ndarray, float]],
    *,
    allow_outer_margin: bool = True,
) -> tuple[str, str, float, float]:
    """Match a single card tile (6x6 board cell or bag white square) against 58 official shapes."""
    if not templates or cell.size == 0 or cell.ndim != 3:
        return "", "", 0.0, 0.0
    ch, cw, _ = cell.shape
    if ch < 36 or cw < 36:
        return "", "", 0.0, 0.0

    # Check white upper art background (reliably excludes empty/locked cells & 2x2 character portraits)
    art = cell[int(ch * 0.14):int(ch * 0.72), int(cw * 0.14):int(cw * 0.86)]
    if art.size == 0 or float(((art[:, :, 0] > 185) & (art[:, :, 1] > 185) & (art[:, :, 2] > 185)).mean()) < 0.25:
        return "", "", 0.0, 0.0

    cf = cell.astype(np.float32)
    # Inner horizontal margin excludes outer neon-green selected cell border!
    ix0, ix1 = (int(cw * 0.08), int(cw * 0.92)) if allow_outer_margin else (0, cw)
    bar_y0 = int(ch * 0.70)
    bar_y1 = int(ch * (0.96 if allow_outer_margin else 1.0))
    bar = cf[bar_y0:bar_y1, ix0:ix1]
    if bar.size == 0:
        return "", "", 0.0, 0.0
    mx = bar.max(axis=2)
    vivid = (mx >= 155) & ((mx - bar.min(axis=2)) >= 38)
    dists = ((bar[:, :, None, :] - _SHAPE_RARITY_RGB[None, None, :, :]) ** 2).sum(axis=3)
    cls = np.where(vivid & (dists.min(axis=2) < 70 ** 2), np.argmin(dists, axis=2) + 1, 0)
    row_hits = np.where((cls > 0).sum(axis=1) >= (ix1 - ix0) * 0.36)[0]
    if len(row_hits) == 0:
        return "", "", 0.0, 0.0

    y_bar = bar_y0 + int(row_hits[0])
    strip_slice = cls[row_hits[0]:min(cls.shape[0], row_hits[0] + 10)]
    nz = strip_slice[strip_slice > 0]
    rk = int(np.argmax(np.bincount(nz, minlength=6))) if nz.size else 0

    if allow_outer_margin:
        side = int(round(cw * 0.835))
        l_x = int(round((cw - side) * 0.5))
    else:
        side = cw
        l_x = 0

    # Top-right attribute tag badge vote
    by0, by1 = max(0, y_bar - int(round(side * 0.76))), max(0, y_bar - int(side * 0.43))
    bx0, bx1 = min(cw, l_x + int(side * 0.66)), min(cw, l_x + side)
    if by1 <= by0 or bx1 <= bx0:
        return "", "", 0.0, 0.0
    bpatch = cf[by0:by1, bx0:bx1].reshape(-1, 3)
    td = ((bpatch[:, None, :] - _SHAPE_TAG_RGB[None, :, :]) ** 2).sum(axis=2)
    thits = td.min(axis=1) < 75 ** 2
    if int(thits.sum()) < max(6, int(side * side * 0.0012)):
        return "", "", 0.0, 0.0
    tag = int(np.argmax(np.bincount(np.argmin(td[thits], axis=1), minlength=4))) + 1

    # Dark silhouette inside inner white art box
    j0, j1 = -int(side * 0.795), -max(1, int(side * 0.008))
    i0, i1 = int(np.ceil(side * 0.055)), int(side * 0.945)
    py0, py1 = max(0, y_bar + j0), max(1, y_bar + j1)
    px0, px1 = max(0, l_x + i0), min(cw, l_x + i1)
    patch = cell[py0:py1, px0:px1]
    if patch.size == 0:
        return "", "", 0.0, 0.0
    jj = np.arange(py0 - y_bar, py1 - y_bar)[:, None]
    ii = np.arange(px0 - l_x, px1 - l_x)[None, :]
    dark = (patch[:, :, 0] < 133) & (patch[:, :, 1] < 133) & (patch[:, :, 2] < 133)
    dark &= ~((ii > side * 0.625) & (jj < -0.39 * side))
    dark &= ~((ii < side * 0.29) & (jj < -0.515 * side))
    ys, xs = np.nonzero(dark)
    if len(ys) < 15:
        return "", "", 0.0, 0.0
    q_sh, q_tot = _scan_shape_24(dark[ys.min():ys.max() + 1, xs.min():xs.max() + 1])

    # Rainbow 20★+ bar (class 5) or ambiguous rank (0) searches all 4 ranks for that tag
    allowed_ranks = (1, 2, 3, 4) if rk in (0, 5) else (rk,)
    scored: list[tuple[float, str]] = []
    for cname, crk, ctg, t_sh, t_tot in templates:
        if ctg != tag or crk not in allowed_ranks:
            continue
        denom = q_tot + t_tot
        ov = float(2.0 * np.minimum(q_sh, t_sh).sum() / denom) if denom > 0 else 0.0
        scored.append((ov, cname))
    if not scored:
        return "", _SHAPE_TAG_ATTRS[tag], 0.0, 0.0
    scored.sort(reverse=True)
    best_sc, best_nm = scored[0]
    gap = best_sc - (scored[1][0] if len(scored) >= 2 else 0.0)
    if best_sc >= 0.42 or (best_sc >= 0.36 and gap >= 0.075):
        return best_nm, _SHAPE_TAG_ATTRS[tag], best_sc, gap
    return "", _SHAPE_TAG_ATTRS[tag], best_sc, gap


def _inventory_6x6_board(
    arr: np.ndarray,
    boxes: list[dict[str, Any]],
    entities: dict[str, list[str]],
    unlockable_limit: int | None,
    hud_rects: list[tuple[float, float, float, float]] | None,
    card_icons_db: dict[str, str],
    cards_meta_db: dict[str, Any],
    unplaced_names: set[str],
    card_shapes_db: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only 6x6 inventory pass: counts unlocked cells, fighters & matches ALL 58 card shapes.

    Multi-copy aware: matches every card cell independently (duplicate same-name cards are preserved!)
    and NEVER passes cell placements into the solver.
    """
    _ = unplaced_names
    empty_inv = {
        "board_unlocked_cells": 0,
        "board_fighters": 0,
        "board_total_cards": 0,
        "board_matched_cards": [],
        "board_unknown_count": 0,
        "hud_occluded_cells": 0,
    }
    anchor = _find_grid_anchor(arr)
    if anchor is None:
        return empty_inv
    cells, mechas = _scan_6x6_cells(arr, anchor, boxes, entities, unlockable_limit, hud_rects=hud_rects)
    h, w, _ = arr.shape
    pitch = anchor["pitch"]
    x0, y0 = anchor["x0"], anchor["y0"]
    shape_templates = _get_card_shape_templates(card_shapes_db)

    unlocked_cells = 0
    occ_cells = 0
    matched: list[dict[str, Any]] = []
    fallback_tiles: list[tuple[str, str, int]] = []
    total_cards = 0

    for row in cells:
        for cell in row:
            ccx = x0 + (cell["c"] - 0.5) * pitch
            ccy = y0 + (cell["r"] - 0.5) * pitch
            in_hud = bool(hud_rects and any(hx0 <= ccx / w <= hx1 and hy0 <= ccy / h <= hy1 for hx0, hy0, hx1, hy1 in hud_rects))
            if in_hud:
                occ_cells += 1
            st_s = cell.get("state")
            if st_s in ("mecha", "card", "empty"):
                unlocked_cells += 1
            if st_s == "mecha" or in_hud:
                continue

            cx0 = max(0, int(round(x0 + (cell["c"] - 1) * pitch)))
            cy0 = max(0, int(round(y0 + (cell["r"] - 1) * pitch)))
            cx1 = min(w, int(round(cx0 + pitch)))
            cy1 = min(h, int(round(cy0 + pitch)))
            tile_crop = arr[cy0:cy1, cx0:cx1]

            sh_nm, sh_attr, _sh_sc, _sh_gap = ("", "", 0.0, 0.0)
            if shape_templates:
                sh_nm, sh_attr, _sh_sc, _sh_gap = _match_card_tile_shape(tile_crop, shape_templates, allow_outer_margin=True)

            if sh_nm:
                total_cards += 1
                if st_s not in ("mecha", "card", "empty"):
                    unlocked_cells += 1
                matched.append({"name": sh_nm, "attr": sh_attr or str(cell.get("attr") or ""), "stars": int(cell.get("stars") or 0)})
            elif st_s == "card":
                total_cards += 1
                crop_fb = arr[
                    max(0, int(cy0 + 0.05 * pitch)):min(h, int(cy0 + 0.91 * pitch)),
                    max(0, int(cx0 + 0.07 * pitch)):min(w, int(cx0 + 0.93 * pitch)),
                ]
                fallback_tiles.append((compute_card_art_code(crop_fb), sh_attr or str(cell.get("attr") or ""), int(cell.get("stars") or 0)))

    # Fallback fingerprint match only for rare tiles missed by 58-card shape matcher
    if fallback_tiles and card_icons_db:
        valid_pool = {k: v for k, v in card_icons_db.items() if isinstance(v, str) and len(v) >= 60}
        for cd, cattr, cstars in fallback_tiles:
            if not cd:
                continue
            scored: list[tuple[float, str]] = []
            for cname, ref_cd in valid_pool.items():
                meta_attr = str((cards_meta_db.get(cname) or {}).get("attr") or "")
                if cattr in ("破招", "格挡", "会心", "闪避") and meta_attr and meta_attr != cattr:
                    continue
                scored.append((card_art_diff(cd, ref_cd), cname))
            if not scored:
                continue
            scored.sort(key=lambda x: x[0])
            best_d, best_nm = scored[0]
            second_d = scored[1][0] if len(scored) >= 2 else 1.0
            gap = second_d - best_d
            if (best_d <= 0.075 and gap >= 0.026) or (best_d <= 0.095 and gap >= 0.065):
                matched.append({"name": best_nm, "attr": cattr, "stars": cstars})

    return {
        "board_unlocked_cells": unlocked_cells,
        "board_fighters": len(mechas),
        "board_total_cards": total_cards,
        "board_matched_cards": matched,
        "board_unknown_count": max(0, total_cards - len(matched)),
        "hud_occluded_cells": occ_cells,
    }


def _extract_core_and_shop(
    arr: np.ndarray,
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
    is_shop: bool,
    hud_rects: list[tuple[float, float, float, float]] | None = None,
    card_icons_db: dict[str, str] | None = None,
    cards_meta_db: dict[str, Any] | None = None,
    card_shapes_db: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    # 1) Identify box_name strictly from center header OR left-panel trait fingerprints (NEVER from HUD or middle board!)
    hdr_txt = " ".join(b["clean"] for b in boxes if b["ry"] < 0.28 and 0.25 <= b["rx"] <= 0.65)
    left_txt = " ".join(b["clean"] for b in boxes if b["rx"] < 0.30)
    box_name = next((cb for cb in entities["core_boxes"] if cb in hdr_txt), "")
    if not box_name:
        _TRAIT_FINGERPRINTS = (
            ("区域骑士", ("骑士直觉", "区域联动", "区域骑士", "恰好有2名角色")),
            ("三角进攻", ("三段论", "三位一体", "三角进攻")),
            ("聚光灯", ("独奏", "聚光之下", "聚光灯")),
            ("合锋破阵", ("合锋", "破阵", "合锋破阵")),
            ("村好剑", ("初心共鸣", "村好剑")),
        )
        for cand_bn, kws in _TRAIT_FINGERPRINTS:
            if any(kw in left_txt for kw in kws):
                box_name = cand_bn
                break
    if not box_name:
        box_name = _fuzzy_find(hdr_txt or left_txt, entities["core_boxes"], CORE_BOX_ALIASES, min_ratio=0.72)

    # 2) Extract unlockable_k (handles '可解锁格子数/0' and '可解锁格子数 9')
    m_unl = re.search(r"可解锁格子数\D{0,4}(\d{1,2})", full_text)
    unlockable_k = int(m_unl.group(1)) if m_unl else 0
    unlockable_k_seen = m_unl is not None
    stars = _parse_star_badge(boxes, full_text)

    # 3) Right-panel hand cards + left-panel equipped trait cards (NEVER scan left shelf on SHOP!) + bench chars
    shape_templates = _get_card_shape_templates(card_shapes_db)
    bag_raw = _extract_right_panel_cards(arr, boxes, entities, is_shop=is_shop, shape_templates=shape_templates)
    equipped_trait_cards: list[dict[str, Any]] = []
    if not is_shop:
        seen_etc = {b["name"] for b in bag_raw}
        for b in sorted(boxes, key=lambda x: x["ry"]):
            if b["rx"] < 0.25 and b["ry"] >= 0.66 and 2 <= len(b["clean"]) <= 7:
                nm = _resolve_known(b["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.78)
                if nm and nm not in seen_etc:
                    seen_etc.add(nm)
                    equipped_trait_cards.append({"name": nm, "attr": "", "stars": 1})
    bench_members: list[str] = []
    if "更换机体" in full_text:
        for b in boxes:
            if b["rx"] >= 0.72 and b["ry"] >= 0.22:
                cm = _resolve_known(b["clean"], entities["characters"], CHAR_ALIASES, min_ratio=0.74)
                if cm and cm not in bench_members:
                    bench_members.append(cm)

    # 4) Read-only 6x6 inventory pass (counts unlocked cells & matches card artwork; keeps cells=[]!)
    unplaced_names = {b["name"] for b in bag_raw if not b["in_cart"]}
    inv = _inventory_6x6_board(
        arr, boxes, entities,
        unlockable_k if unlockable_k_seen else None,
        hud_rects=hud_rects,
        card_icons_db=card_icons_db or {},
        cards_meta_db=cards_meta_db or {},
        unplaced_names=unplaced_names,
        card_shapes_db=card_shapes_db or {},
    )
    cells: list[list[dict[str, Any]]] = []
    mechas: list[dict[str, Any]] = []

    shop_items = _extract_shop_items(arr, boxes, entities) if is_shop else []

    m_lv = re.search(r"心得商店\D{0,4}等级\s*(\d)", full_text)
    m_ref = re.search(r"刷新次数\D{0,3}(\d)", full_text)
    m_pt = re.search(r"(\d+)\s*/\s*(\d+)\s*PT", full_text, re.I)

    all_bag = [
        {"name": b["name"], "attr": b["attr"], "stars": b["stars"], "icon_code": b.get("icon_code", "")}
        for b in bag_raw if not b["in_cart"]
    ]
    for ec in equipped_trait_cards:
        all_bag.append(ec)

    core_box = {
        "core_box_name": box_name,
        "stars": stars,
        "unlockable_k": unlockable_k,
        "unlockable_k_seen": unlockable_k_seen,
        "grid_locked_ok": False,
        "cells": cells,
        "mechas": mechas,
        "bag_cards": all_bag,
        "equipped_trait_cards": equipped_trait_cards,
        "bench_members": bench_members,
        **inv,
    }
    shop = {
        "shop_level": int(m_lv.group(1)) if m_lv else 0,
        "refreshes_left": int(m_ref.group(1)) if m_ref else 0,
        "cart_cost": int(m_pt.group(1)) if m_pt else 0,
        "total_pt": int(m_pt.group(2)) if m_pt else 0,
        "items": shop_items,
        "bag_cards": [
            {"name": b["name"], "attr": b["attr"], "in_cart": b["in_cart"], "icon_code": b.get("icon_code", "")}
            for b in bag_raw
        ],
        "equipped_trait_cards": equipped_trait_cards,
        "core_box_name": box_name,
        "unlockable_k": unlockable_k,
        "unlockable_k_seen": unlockable_k_seen,
        "stars": stars,
        **inv,
    }
    return core_box, shop


def _extract_card_tooltip(
    boxes: list[dict[str, Any]],
    full_text: str,
    entities: dict[str, list[str]],
) -> dict[str, Any]:
    """Extract hovered card tooltip (DETAILED INFO / 摆放效果) or right upgrade preview."""
    has_marker = any(k in full_text for k in ("摆放效果", "相邻角色获得"))
    if not has_marker:
        return {}

    # For CARD_UPGRADE (升级效果预览), prefer the RIGHT preview column (rx > 0.36)
    if "升级效果预览" in full_text:
        anchors = [b for b in boxes if b["rx"] >= 0.34 and any(k in b["clean"] for k in ("摆放效果", "相邻角色获得"))]
        if not anchors:
            anchors = [b for b in boxes if any(k in b["clean"] for k in ("摆放效果", "相邻角色获得"))]
        col_x0 = (min(a["rx0"] for a in anchors) - 0.04) if anchors else 0.35
        col_x1 = (max(a["rx1"] for a in anchors) + 0.16) if anchors else 0.62
        top_y = max(0.08, (min(a["ry0"] for a in anchors) - 0.25) if anchors else 0.20)
        bot_y = min(0.96, (max(a["ry1"] for a in anchors) + 0.22) if anchors else 0.90)
    else:
        anchors = [b for b in boxes if any(k in b["clean"] for k in ("摆放效果", "相邻角色获得"))]
        cx0 = min(a["rx0"] for a in anchors)
        cx1 = max(a["rx1"] for a in anchors)
        col_x0 = max(0.0, cx0 - 0.04)
        col_x1 = min(1.0, max(cx1 + 0.17, cx0 + 0.24))
        top_y = max(0.08, min(a["ry0"] for a in anchors) - 0.20)
        bot_y = min(0.96, max(a["ry1"] for a in anchors) + 0.26)

    # Filter out overlapping background noise like 拖动到此处出售 / 30PT / 综合战力
    skip_words = ("拖动到此处", "30PT", "60PT", "120PT", "360PT", "综合战力", "刷新", "已升级次数", "商店等级")
    col_bs = [
        b for b in boxes
        if col_x0 <= b["rx"] <= col_x1 and top_y <= b["ry"] <= bot_y
        and not any(sw in b["clean"] for sw in skip_words)
    ]
    col_bs.sort(key=lambda b: (round(b["ry"] * 60), b["rx0"]))
    lines = [b["clean"] for b in col_bs if b["clean"]]
    if not lines:
        return {}

    name = ""
    level = 1
    attr = ""
    for ln in lines:
        m_lv = re.search(r"等级\s*(\d)", ln)
        if m_lv:
            level = int(m_lv.group(1))
        m_at = re.search(r"(破招|格挡|会心|闪避)类心得卡", ln)
        if m_at:
            attr = m_at.group(1)
        if not name:
            if any(k in ln for k in ("DETAILED", "DETALLED", "OETRILED", "类心得卡", "等级", "相邻角色", "摆放效果", "升级效果")):
                continue
            cand = _resolve_text(ln, entities["cards"], CARD_ALIASES, min_ratio=0.76)
            if cand in entities["cards"]:
                name = cand
    # Fallback: pick card name right above 特性XXX or near top of tooltip
    if not name:
        col_joined = "".join(lines)
        mt = re.search(r"特性([^\d，,。:：+\-·\s（）()]{2,8})", col_joined)
        if mt:
            cand = _resolve_text(mt.group(1), entities["cards"], CARD_ALIASES, min_ratio=0.72)
            name = cand if cand in entities["cards"] else mt.group(1)
    # Handle CARD_UPGRADE where header name sits above left icon
    if not name and "升级效果预览" in full_text:
        for b in sorted(boxes, key=lambda x: x["ry"]):
            if 0.18 <= b["ry"] <= 0.42 and 0.18 <= b["rx"] <= 0.56:
                cand = _resolve_text(b["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.78)
                if cand in entities["cards"]:
                    name = cand
                    break

    return {"name": name, "level": level, "attr": attr, "lines": lines}


def _extract_today_itinerary(boxes: list[dict[str, Any]], entities: dict[str, list[str]]) -> dict[str, Any]:
    """Extract 4-column 今日行程 daily settlement (names, stats, stress, 火爆/斐然/心态崩了)."""
    col_bounds = ((0.06, 0.29), (0.29, 0.51), (0.51, 0.72), (0.72, 0.94))
    members: list[dict[str, Any]] = []
    for x0, x1 in col_bounds:
        cb = [b for b in boxes if x0 <= b["rx"] <= x1 and b["ry"] >= 0.16]
        if not cb:
            continue
        name = ""
        for b in sorted(cb, key=lambda x: x["ry"]):
            if b["ry"] > 0.34:
                break
            cand = _resolve_text(b["clean"], entities["characters"], CHAR_ALIASES, min_ratio=0.66)
            if cand in entities["characters"]:
                name = cand
                break
        if not name:
            continue
        ctext = " ".join(b["clean"] for b in cb)
        # Stress: "50/100 >70/100" -> take final number after ">" if present
        m_st_after = re.search(r"[>＞→]\s*(\d{1,3})\s*/\s*100", ctext)
        m_st_all = re.findall(r"(\d{1,3})\s*/\s*100", ctext)
        stress = int(m_st_after.group(1)) if m_st_after else (int(m_st_all[-1]) if m_st_all else 0)
        stats: dict[str, int] = {}
        for attr_zh, attr_en in (("意志", "will"), ("逻辑", "logic"), ("感知", "sense")):
            lbls = [b for b in cb if attr_zh in b["clean"] and 0.40 <= b["ry"] <= 0.62]
            if lbls:
                lb = lbls[0]
                nums = [
                    b for b in cb
                    if abs(b["rx"] - lb["rx"]) < 0.045 and 0.015 < (b["ry"] - lb["ry"]) < 0.11
                    and re.fullmatch(r"\d{2,4}", b["clean"])
                ]
                if nums:
                    nums.sort(key=lambda b: b["ry"])
                    stats[attr_en] = int(nums[0]["clean"])
        tags: list[str] = []
        if "火爆" in ctext or "火热" in ctext:
            tags.append("火爆")
        if "斐然" in ctext:
            tags.append("斐然")
        if "心态崩了" in ctext or "爆压" in ctext:
            tags.append("爆压")
        members.append({"name": name, "stress": stress, "stats": stats, "tags": tags})
    return {"members": members}


def _extract_pre_run_overview(boxes: list[dict[str, Any]], full_text: str, entities: dict[str, list[str]]) -> dict[str, Any]:
    m_score = re.search(r"评分\s*[|｜Il]?\s*(\d{3,6})", full_text)
    m_clv = re.search(r"LV\.?\s*(\d{1,2})", full_text, re.I)
    protos: list[dict[str, Any]] = []
    seen_p: set[str] = set()
    for b in boxes:
        m = re.search(r"L[VWUY]\.?\s*(\d{1,2})\s*([^\s]{2,14})", b["clean"], re.I)
        if not m:
            continue
        lv = int(m.group(1))
        raw_nm = re.sub(r"(?:SSR|SR|R)$", "", m.group(2).strip(), flags=re.I)
        nm = _resolve_text(raw_nm, entities["protocols"], min_ratio=0.60)
        if nm in entities["protocols"] and nm not in seen_p:
            seen_p.add(nm)
            protos.append({"name": nm, "level": lv})
    return {
        "record_score": _norm_record_score(int(m_score.group(1))) if m_score else 0,
        "challenge_level": int(m_clv.group(1)) if m_clv else 0,
        "protocols": protos,
    }


def _extract_protocol_equip(boxes: list[dict[str, Any]], full_text: str, entities: dict[str, list[str]]) -> dict[str, Any]:
    def _parse_cap_pair(text: str) -> tuple[int, int] | None:
        for m in re.finditer(r"(\d{1,3})\s*/\s*(\d{1,2})(?!\d)", text):
            g1, g2 = m.group(1), m.group(2)
            u, mx = int(g1), int(g2)
            if not (8 <= mx <= 32):
                continue
            if u > mx and len(g1) >= 2:
                # Lightning icon before used_cap is often misread as a leading digit (e.g. '415/16' or '215/16').
                u_trim = int(g1[1:])
                if 0 <= u_trim <= mx:
                    return u_trim, mx
                if len(g1) == 3 and 0 <= int(g1[2:]) <= mx:
                    return int(g1[2:]), mx
                continue
            if 0 <= u <= mx:
                return u, mx
        return None

    # Bottom-right capacity bar (rx > 0.44, ry > 0.82)
    cap_bs = sorted([b for b in boxes if b["rx"] > 0.44 and b["ry"] > 0.82], key=lambda x: -x["ry"])
    cap_pair: tuple[int, int] | None = None
    for b in cap_bs:
        cap_pair = _parse_cap_pair(b["clean"])
        if cap_pair is not None:
            break
    if cap_pair is None:
        cap_pair = _parse_cap_pair(full_text)
    used_cap, max_cap = cap_pair if cap_pair is not None else (0, 16)

    # Left-side scrollable card list (rx < 0.45)
    left_bs = sorted([b for b in boxes if b["rx"] < 0.45 and b["ry"] >= 0.36], key=lambda x: x["ry"])
    eq_badges = [b for b in left_bs if "已装备" in b["clean"] and b["rx"] < 0.30]
    cap_nums = [
        b for b in left_bs
        if 0.33 <= b["rx"] < 0.45 and re.fullmatch(r"\d{1,2}", b["clean"])
    ]
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for b in left_bs:
        if b["rx"] >= 0.32:
            continue
        if any(skip in b["clean"] for skip in ("已装备", "容量")):
            continue
        nm = _resolve_known(b["clean"], entities["protocols"], min_ratio=0.68)
        if not nm or nm in seen:
            continue
        seen.add(nm)
        cost = 0
        cnums = sorted(
            [ob for ob in cap_nums if abs(ob["ry"] - b["ry"]) <= 0.035],
            key=lambda ob: abs(ob["ry"] - b["ry"]),
        )
        if cnums:
            cost = int(cnums[0]["clean"])
        equipped = any(0.0 < (b["ry"] - eb["ry"]) < 0.08 for eb in eq_badges)
        cards.append({"name": nm, "cost": cost, "equipped": bool(equipped)})

    # Right-side large detail card (rx > 0.44), with fallback for modal layout
    right_bs = [b for b in boxes if b["rx"] > 0.44]
    right_text = " ".join(b["clean"] for b in right_bs)

    def _detect_detail_equipped() -> bool:
        btn_bs = [b for b in right_bs if b["rx"] > 0.65 and 0.68 <= b["ry"] <= 0.90]
        for bb in btn_bs:
            if "已装备" in bb["clean"] or "卸下" in bb["clean"]:
                return True
        for bb in btn_bs:
            if "装备" in bb["clean"]:
                return False
        if any("已装备" in b["clean"] for b in right_bs):
            return True
        return False

    detail_protocol: dict[str, Any] = {}
    search_pools = (right_bs, boxes)
    for pool in search_pools:
        if detail_protocol:
            break
        # Merged form: "LV.24 天师Master"
        for b in pool:
            m_lv = re.search(r"L[VWUY]\.?\s*(\d{1,2})\s*(.+)", b["clean"], re.I)
            if m_lv:
                nm = _resolve_known(m_lv.group(2).strip(), entities["protocols"], min_ratio=0.62)
                if nm:
                    detail_protocol = {
                        "name": nm,
                        "level": int(m_lv.group(1)),
                        "cost": 0,
                        "equipped": _detect_detail_equipped(),
                    }
                    break
        if detail_protocol:
            break
        # Split form: "LV.24" + "天师Master" on the same row
        lv_bs = [b for b in pool if re.fullmatch(r"L[VWUY]\.?\s*(\d{1,2})", b["clean"], re.I)]
        for lv_b in lv_bs:
            lv_val = int(re.search(r"(\d{1,2})", lv_b["clean"]).group(1))  # type: ignore[union-attr]
            row_names = sorted(
                [b for b in pool if abs(b["ry"] - lv_b["ry"]) <= 0.05 and b["rx"] > lv_b["rx"]],
                key=lambda b: b["rx"] - lv_b["rx"],
            )
            for rb in row_names:
                nm = _resolve_known(rb["clean"], entities["protocols"], min_ratio=0.62)
                if nm:
                    detail_protocol = {
                        "name": nm,
                        "level": lv_val,
                        "cost": 0,
                        "equipped": _detect_detail_equipped(),
                    }
                    break
            if detail_protocol:
                break
    if detail_protocol:
        m_dc = re.search(r"技能容量占用\D{0,4}(\d{1,2})", right_text) or re.search(r"技能容量占用\D{0,4}(\d{1,2})", full_text)
        if m_dc:
            detail_protocol["cost"] = int(m_dc.group(1))
        else:
            lbl_b = next((b for b in right_bs if "技能容量占用" in b["clean"]), None)
            if lbl_b is not None:
                c_row = sorted(
                    [
                        b for b in right_bs
                        if abs(b["ry"] - lbl_b["ry"]) <= 0.03 and b["rx"] > lbl_b["rx"]
                        and re.fullmatch(r"\d{1,2}", b["clean"])
                    ],
                    key=lambda b: b["rx"],
                )
                if c_row:
                    detail_protocol["cost"] = int(c_row[0]["clean"])
        # Cross-fill cost from matching left-list card if still 0
        if detail_protocol["cost"] == 0:
            mc = next((c for c in cards if c["name"] == detail_protocol["name"] and c["cost"] > 0), None)
            if mc is not None:
                detail_protocol["cost"] = mc["cost"]
    return {"used_cap": used_cap, "max_cap": max_cap, "cards": cards, "detail_protocol": detail_protocol}


def _extract_pre_run_roster(boxes: list[dict[str, Any]], full_text: str, entities: dict[str, list[str]]) -> dict[str, Any]:
    cands: list[str] = []
    seen: set[str] = set()
    for b in boxes:
        if len(b["clean"]) < 2 or len(b["clean"]) > 14:
            continue
        nm = _resolve_text(b["clean"], entities["characters"], CHAR_ALIASES, min_ratio=0.72)
        if nm in entities["characters"] and nm not in seen:
            seen.add(nm)
            cands.append(nm)
    return {"candidates": cands, "is_breakthrough": "突破预览" in full_text}


def _extract_pre_run_relay(boxes: list[dict[str, Any]], full_text: str, entities: dict[str, list[str]]) -> dict[str, Any]:
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for b in boxes:
        nm = _resolve_text(b["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.76)
        if nm in entities["cards"] and nm not in seen:
            seen.add(nm)
            cards.append({"name": nm, "level": 1})
    return {"cards": cards}


# ---------------------------------------------------------------------------
# Public entrypoint (frozen contract)
# ---------------------------------------------------------------------------

def extract_screen_state(img: Image.Image, known_entities: dict[str, Any] | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    entities = _known_entities(known_entities)
    rgb, _ = normalize_game_viewport(img)
    arr = np.asarray(rgb)

    # Single fast PP-OCRv5 pass (max_side=960 keeps SSR badge & small labels crisp)
    raw_boxes = ocr_detect_and_read(rgb, max_side=960, box_thresh=0.45, min_score=0.45)
    boxes, hud_rects = _filter_hud_boxes(raw_boxes)
    full_text = " ".join(b["clean"] for b in boxes)

    mean_lum = float(arr.mean()) if arr.size else 0.0
    sat_mean, high_sat_frac = _compute_color_saturation(arr)
    scene, story_kind = _classify_scene_detail(
        boxes, full_text, entities,
        mean_lum=mean_lum, sat_mean=sat_mean, high_sat_frac=high_sat_frac,
    )
    top_bar = _parse_top_bar(boxes, full_text)
    objectives = _parse_objectives(arr, boxes)
    dropped_cards: list[dict[str, Any]] = []
    if "获得心得" in full_text:
        seen_dc: set[str] = set()
        for b in boxes:
            if 0.30 <= b["rx"] <= 0.70 and 0.30 <= b["ry"] <= 0.75:
                dc = _resolve_known(b["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.76)
                if dc and dc not in seen_dc:
                    seen_dc.add(dc)
                    dropped_cards.append({"name": dc, "level": 1})

    state: dict[str, Any] = {
        "scene": scene,
        "story_kind": story_kind,
        "elapsed_ms": 0.0,
        "top_bar": top_bar,
        "objectives": objectives,
        "dropped_cards": dropped_cards,
        "team_board": {"captain": "", "members": [], "team_talents": {}, "captain_buff": {"name": "", "effect": ""}, "passive_record_score": 0, "passive_challenge_level": 0},
        "team_board_subtab": {"tab": "", "record_score": 0, "challenge_level": 0, "cards": [], "protocols": []},
        "schedule": {"character": "", "stress_cur": 0, "stress_next": 0, "stress_bar_est": None, "is_preview": False, "will": 0, "logic": 0, "sense": 0, "current_plan": "", "stream_cap_ui": 0, "scheduled_slots": [], "avatar_talents": [], "sub_mode": "overview", "streams": [], "trainings": [], "has_mercenary_opt": False},
        "shop": {"shop_level": 0, "refreshes_left": 0, "cart_cost": 0, "total_pt": 0, "items": [], "bag_cards": [], "core_box_name": "", "unlockable_k": 0, "stars": 0},
        "card_upgrade": {"shop_level": 0, "limit_level": 0, "pt": 0, "cards": []},
        "core_box": {"core_box_name": "", "stars": 0, "unlockable_k": 0, "grid_locked_ok": False, "cells": [], "mechas": [], "bag_cards": []},
        "combat_style": {"character": "", "will": 0, "styles": [], "board_card_attrs": {}},
        "queue_strategy": {"slots": [], "enemy_members": [], "enemy_first_strategy": "", "intel_lines": []},
        "protocol_warehouse": {"is_detail": False, "protocols": []},
        "hovered_tooltip": {},
        "today_itinerary": {"members": []},
        "pre_run_overview": {"record_score": 0, "challenge_level": 0, "protocols": []},
        "protocol_equip": {"used_cap": 0, "max_cap": 16, "cards": [], "detail_protocol": {}},
        "pre_run_roster": {"candidates": [], "is_breakthrough": False},
        "pre_run_relay": {"cards": []},
        "base_daily": {"ready_depart": False},
    }

    if scene == "TEAM_BOARD":
        state["team_board"] = _extract_team_board(rgb, boxes, full_text, entities, arr=arr)
    elif scene == "BASE_DAILY":
        state["base_daily"] = {"ready_depart": "准备出发" in full_text}
    elif scene == "TEAM_BOARD_SUBTAB":
        state["team_board_subtab"] = _extract_team_board_subtab(boxes, full_text, entities, arr=arr)
    elif scene == "PROTOCOL_WAREHOUSE":
        state["protocol_warehouse"] = _extract_protocol_warehouse(boxes, full_text, entities, arr=arr)
    elif scene == "PROTOCOL_EQUIP":
        state["protocol_equip"] = _extract_protocol_equip(boxes, full_text, entities)
    elif scene == "PRE_RUN_OVERVIEW":
        state["pre_run_overview"] = _extract_pre_run_overview(boxes, full_text, entities)
    elif scene == "TODAY_ITINERARY":
        state["today_itinerary"] = _extract_today_itinerary(boxes, entities)
    elif scene == "PRE_RUN_ROSTER":
        state["pre_run_roster"] = _extract_pre_run_roster(boxes, full_text, entities)
    elif scene == "PRE_RUN_RELAY":
        state["pre_run_relay"] = _extract_pre_run_relay(boxes, full_text, entities)
    elif scene == "CHAR_SCHEDULE":
        state["schedule"] = _extract_char_schedule(
            rgb, boxes, full_text, entities, arr=arr,
            skip_avatar_talents=bool((known_entities or {}).get("skip_avatar_talents")),
        )
    elif scene in ("SHOP_CORE_BOX", "CORE_BOX"):
        ci_db = (known_entities or {}).get("card_icons") if isinstance(known_entities, dict) else {}
        cm_db = (known_entities or {}).get("cards") if isinstance(known_entities, dict) else {}
        cs_db = (known_entities or {}).get("card_shapes") if isinstance(known_entities, dict) else {}
        cb, sp = _extract_core_and_shop(
            arr, boxes, full_text, entities,
            is_shop=(scene == "SHOP_CORE_BOX"),
            hud_rects=hud_rects,
            card_icons_db=ci_db if isinstance(ci_db, dict) else {},
            cards_meta_db=cm_db if isinstance(cm_db, dict) else {},
            card_shapes_db=cs_db if isinstance(cs_db, dict) else {},
        )
        state["core_box"] = cb
        state["shop"] = sp
        state["hovered_tooltip"] = _extract_card_tooltip(boxes, full_text, entities)
    elif scene == "CARD_UPGRADE":
        m_sl = re.search(r"商店等级\D{0,3}(\d)", full_text)
        m_lim = re.search(r"升级限制\D{0,3}(\d)", full_text)
        lv_bs = [b for b in boxes if re.search(r"(?:等级|级)\s*(\d)", b["clean"])]
        up_wtiles = _find_white_square_tiles(
            arr, 0, int(arr.shape[0] * 0.14), arr.shape[1], int(arr.shape[0] * 0.92),
            min_w=max(36, int(arr.shape[1] * 0.032)), max_w=int(arr.shape[1] * 0.095),
        )
        h_u, w_u = arr.shape[0], arr.shape[1]
        up_cards: list[dict[str, Any]] = []
        seen_uc: set[str] = set()
        for b in sorted(boxes, key=lambda x: (round(x["ry"], 1), x["rx"])):
            if not (2 <= len(b["clean"]) <= 7) or any(w in b["clean"] for w in ("升级", "商店", "预览", "限制", "心得", "等级", "相邻", "攻击", "抗压")):
                continue
            nm = _resolve_known(b["clean"], entities["cards"], CARD_ALIASES, min_ratio=0.76)
            if not nm or nm in seen_uc:
                continue
            seen_uc.add(nm)
            lv_val = 0
            near_lvs = [lb for lb in lv_bs if abs(lb["rx"] - b["rx"]) < 0.08 and 0.0 < (b["ry"] - lb["ry"]) < 0.14]
            if near_lvs:
                near_lvs.sort(key=lambda lb: b["ry"] - lb["ry"])
                ml = re.search(r"(?:等级|级)\s*(\d)", near_lvs[0]["clean"])
                lv_val = int(ml.group(1)) if ml else 0
            icon_code = ""
            near_tiles = [
                t for t in up_wtiles
                if abs(((t[0] + t[2]) * 0.5) / w_u - b["rx"]) < 0.055 and 0.01 <= (b["ry"] - (t[3] / float(h_u))) <= 0.12
            ]
            if near_tiles:
                tx0, ty0, tx1, ty1 = min(near_tiles, key=lambda t: abs(b["ry"] - (t[3] / float(h_u))))
                icon_code = compute_card_art_code(arr[ty0:ty1, tx0:tx1])
            up_cards.append({"name": nm, "level": lv_val, "icon_code": icon_code})
        state["card_upgrade"] = {
            "shop_level": int(m_sl.group(1)) if m_sl else top_bar.get("shop_level", 0),
            "limit_level": int(m_lim.group(1)) if m_lim else (int(m_sl.group(1)) if m_sl else 0),
            "pt": top_bar.get("pt", 0),
            "cards": up_cards,
        }
        state["hovered_tooltip"] = _extract_card_tooltip(boxes, full_text, entities)
    elif scene == "COMBAT_STYLE":
        left_bs = [b for b in boxes if b["rx"] < 0.34]
        left_txt = " ".join(b["clean"] for b in left_bs)
        styles = [{"name": s, "active": False, "attr": ""} for s in DEFAULT_STYLES if s in left_txt or s in full_text]
        m_will = re.search(r"意志\D{0,3}(\d{2,4})", left_txt or full_text)
        will_val = int(m_will.group(1)) if m_will else 0
        state["combat_style"] = {"character": "", "will": will_val, "styles": styles, "board_card_attrs": {}}
    elif scene == "QUEUE_STRATEGY":
        m_rnd = re.search(r"R[0O]UND\s*\.?\s*([123])", full_text, re.I)
        round_label = f"ROUND.{m_rnd.group(1)}" if m_rnd else ""
        m_burst = re.search(r"爆点\s*[:：]?\s*(振奋|强攻|质疑)", full_text)
        burst_rule = m_burst.group(1) if m_burst else ""
        left_strats = [b["clean"] for b in boxes if 0.32 <= b["rx"] < 0.50 and 0.38 <= b["ry"] <= 0.65 and b["clean"] in ("破招", "格挡", "会心", "闪避")]
        right_strats = [b["clean"] for b in boxes if 0.50 < b["rx"] <= 0.68 and 0.38 <= b["ry"] <= 0.65 and b["clean"] in ("破招", "格挡", "会心", "闪避")]
        if not left_strats:
            left_strats = [b["clean"] for b in boxes if b["rx"] < 0.48 and b["clean"] in ("破招", "格挡", "会心", "闪避")]
        if not right_strats:
            right_strats = [b["clean"] for b in boxes if b["rx"] > 0.52 and b["clean"] in ("破招", "格挡", "会心", "闪避")]
        our_nums = [int(m.group(0)) for b in boxes if 0.32 <= b["rx"] < 0.50 and 0.24 <= b["ry"] <= 0.45 for m in re.finditer(r"\b\d{2,4}\b", b["clean"])]
        en_nums = [int(m.group(0)) for b in boxes if 0.50 < b["rx"] <= 0.68 and 0.24 <= b["ry"] <= 0.45 for m in re.finditer(r"\b\d{2,4}\b", b["clean"])]
        state["queue_strategy"] = {
            "round_label": round_label,
            "burst_rule": burst_rule,
            "our_strategy": left_strats[0] if left_strats else "",
            "enemy_first_strategy": right_strats[0] if right_strats else "",
            "our_rating": max(our_nums) if our_nums else 0,
            "enemy_rating": max(en_nums) if en_nums else 0,
            "slots": [],
            "enemy_members": [],
            "intel_lines": [b["clean"] for b in boxes if len(b["clean"]) >= 6][:6],
        }

    state["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    return state
