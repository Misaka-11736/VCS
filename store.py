# -*- coding: utf-8 -*-
"""VCS v1.1.4 local game knowledge base & current-run persistence (pure stdlib)."""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
from typing import Any


def resource_path(rel: str) -> str:
    """Resolve bundled read-only resource path (PyInstaller _MEIPASS compatible)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def app_dir() -> str:
    """Return writable directory alongside the executable (or script in dev)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_VERSION = "1.1.4"


def bump_version_base10(ver: str) -> str:
    """Increment the last segment by 1, rolling over after 9 (1.0.9 -> 1.1.0, 1.9.9 -> 2.0.0)."""
    parts = [int(p) for p in re.findall(r"\d+", str(ver or "1.0.0"))[:3]]
    while len(parts) < 3:
        parts.append(0)
    a, b, c = parts
    c += 1
    if c > 9:
        c = 0
        b += 1
    if b > 9:
        b = 0
        a += 1
    return f"{a}.{b}.{c}"


GAMEDATA_PATH = os.path.join(app_dir(), "gamedata.json")
CURRENT_RUN_PATH = os.path.join(app_dir(), "current_run.json")

RUN_STATE_KEYS = ("leader_skills", "roster_talent", "core_gap", "intel_note")
ONBOARDING_KEYS = ("team", "record", "relay", "protocol")
RUN_STATE_META = [
    ("leader_skills", "队长/协议"),
    ("roster_talent", "阵容/才艺"),
    ("core_gap", "芯盒/星数"),
    ("intel_note", "赛程/敌情"),
]

TALENT_KEYS = ("歌", "舞", "游", "杂")
_STAT_KEYS = ("will", "logic", "sense", "stress")
_INVALID_MEMBER_SUBSTRINGS = (
    "等级", ".png", ".exe", "..", "．．", "_cg", "限流", "高能时刻",
    "训练", "直播", "休息", "心得", "商店", "参赛", "中继", "协议",
    "挑战", "刷新", "回收", "确认", "选择", "队伍", "看板", "情报",
    "teamboar", "team", "board", "coach", "virtual", "circle", "pack", "relay",
    "演奏回", "歌会", "专场", "判官", "棉花糖", "练琴", "演出",
    "粉丝", "积分", "意志", "逻辑", "感知", "上次安排", "总览", "技能", "芯盒", "心盒",
    "来财", "福来财", "详情", "印象", "确定选择", "完成选择", "查看详情", "天赋型选手", "确认选择",
)
_INVALID_CARD_NAMES = {
    "none", "null", "pack unit", "association", "virtual circle",
    "team board", "coach", "中继空间", "参赛队伍", "参赛记录", "协议",
}
_DICT_SECTIONS = (
    ("characters", "角色"),
    ("protocols", "协议"),
    ("cards", "心得卡"),
    ("core_boxes", "芯盒"),
)

_OFFICIAL_PROTOCOLS: frozenset[str] = frozenset({
    "天师Master", "大发明家", "讨口子王", "特饮配方", "神之一手",
    "反方向的钟", "白手起家", "你不准说话", "黑幕", "妙手回春",
    "好好吃饭", "“约会”邀请", "悟道", "雇佣兵", "管不到我",
    "睡过头了对不起", "露出狍形", "命运转盘", "宏观调整", "拜把子",
    "奇迹杯", "准点下班", "一次买够", "平地摔", "小保底",
    "黑暗决斗", "难忘假日", "史低促销", "专注模式", "懒人懒福",
    "摸鱼技巧", "合宿集训", "轮值队长模式", "感情漩涡", "小众服饰店",
    "当场逮捕", "处处D", "星想事成", "耻辱下播", "状态绝佳",
    "灵感爆发",
})


def _sanitize_protocol_list(items: Any) -> list[str]:
    """Filter protocol name list to official 41-protocol whitelist, preserving order & deduplicating."""
    if not isinstance(items, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        s = _clean_str(it)
        if s and s in _OFFICIAL_PROTOCOLS and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _sanitize_gamedata_protocols(db: dict[str, Any]) -> bool:
    """Strip non-official keys from db['protocols'] and db['equipped_protocol_skills']; return True if modified."""
    changed = False
    protos = db.get("protocols")
    if isinstance(protos, dict):
        clean_protos = {
            k: v for k, v in protos.items()
            if isinstance(k, str) and k in _OFFICIAL_PROTOCOLS
        }
        if len(clean_protos) != len(protos) or list(clean_protos.keys()) != list(protos.keys()):
            db["protocols"] = clean_protos
            changed = True
    eq_raw = db.get("equipped_protocol_skills")
    if isinstance(eq_raw, list):
        clean_eq = _sanitize_protocol_list(eq_raw)
        if clean_eq != eq_raw:
            db["equipped_protocol_skills"] = clean_eq
            changed = True
    return changed

_DEFAULT_CHAR_ALIASES = {
    "永维塔菲": "永雏塔菲",
    "塔菲": "永雏塔菲",
    "雫": "雫るる",
    "雫lulu": "雫るる",
    "Lulu": "雫るる",
    "lulu": "雫るる",
    "露露": "折原露露",
    "折原露露": "折原露露",
    "恬豆": "恬豆发芽了",
    "东爱璃": "东爱璃Lovely",
    "白神遥": "白神遥Haruka",
    "七海": "七海Nana7mi",
    "雪糕": "雪糕cheese",
    "宣小纸": "宣小纸不怕火",
    "早稻": "早稻叽",
    "伊万": "伊万酱哒油",
    "扇宝": "扇宝",
}

DEFAULT_GAMEDATA: dict[str, Any] = {
    "version": APP_VERSION,
    "equipped_protocol_skills": [],
    "char_aliases": dict(_DEFAULT_CHAR_ALIASES),
    "cultivation_rules": {},
    "streams": [],
    "characters": {},
    "protocols": {},
    "cards": {},
    "card_icons": {},
    "card_shapes": {},
    "battle_styles": {},
    "core_boxes": {},
    "trophies": {"match_records": {}, "glory_proofs": {}, "relay_rules": {"same_name_star_up": 1}},
    "match_day_rules": {"default_card_upgrades": 2},
}


def _atomic_write_json(path: str, data: Any) -> None:
    target_dir = os.path.dirname(os.path.abspath(path))
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _clean_str(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    s = val.strip()
    return "" if (not s or s.lower() in ("null", "none")) else s


def _is_empty(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return not val.strip()
    if isinstance(val, (list, dict, tuple, set)):
        return len(val) == 0
    return False


def _dedupe_strs(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        s = _clean_str(it)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def resolve_char_alias(name: str, db: dict[str, Any] | None = None) -> str:
    """Resolve known OCR/short-name aliases to canonical character name."""
    s = _clean_str(name)
    if not s:
        return ""
    aliases = dict(_DEFAULT_CHAR_ALIASES)
    if isinstance(db, dict) and isinstance(db.get("char_aliases"), dict):
        for k, v in db["char_aliases"].items():
            ks, vs = _clean_str(k), _clean_str(v)
            if ks and vs:
                aliases[ks] = vs
    if s in aliases:
        return aliases[s]
    if s.startswith("雫") and len(s) <= 4:
        return "雫るる"
    return s


def _is_valid_member_name(s: str, db: dict[str, Any] | None = None) -> bool:
    name = _clean_str(s)
    if not (2 <= len(name) <= 14):
        return False
    if "+" in name or "＋" in name or "/" in name:
        return False
    low = name.lower()
    if any(bad in low for bad in _INVALID_MEMBER_SUBSTRINGS):
        return False
    # Reject pure-ASCII OCR watermarks (known aliases like Lulu are already resolved before calling)
    if re.fullmatch(r"[A-Za-z0-9_.\-\s]+", name):
        return False
    if sum(1 for ch in name if ch.isdigit()) >= 3:
        return False
    if isinstance(db, dict) and isinstance(db.get("characters"), dict) and db["characters"]:
        chars = db["characters"]
        if name not in chars and not re.fullmatch(r"队员[1-4]", name):
            return False
    return True


def evaluate_protocol_at(
    name: str,
    level: int = 0,
    stars: int = 0,
    db: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a protocol's EXACT unlocked main skill & sub-slots at (level, stars)."""
    pname = _clean_str(name)
    protos = db.get("protocols") if (isinstance(db, dict) and isinstance(db.get("protocols"), dict)) else {}
    entry = protos.get(pname) if isinstance(protos.get(pname), dict) else None
    if not entry:
        return {
            "found": False, "name": pname, "rarity": "", "level": int(level or 0),
            "stars": int(stars or 1), "cost": 5, "main_unlock_level": 10,
            "main_unlocked": False, "main_text": "", "unlocked_subs": [],
            "locked_subs": [], "active_modifiers": {},
        }
    lv = int(level or entry.get("user_level") or entry.get("level") or 0)
    if lv <= 0:
        lv = 1
    lv = max(1, min(int(entry.get("max_level") or 30), lv))
    st = int(stars or entry.get("user_stars") or entry.get("stars") or 1)
    st = max(1, min(5, st))
    cost_by_star = entry.get("cost_by_star")
    if isinstance(cost_by_star, list) and len(cost_by_star) >= st:
        cost = int(cost_by_star[st - 1])
    else:
        cost = int(entry.get("cost") or 5)

    main_unlock_lv = int(entry.get("main_unlock_level") or 10)
    main_unlocked = lv >= main_unlock_lv
    main_text = ""
    active_mods: dict[str, Any] = {}
    if main_unlocked:
        mbl = entry.get("main_by_level")
        if isinstance(mbl, dict) and mbl:
            # Pick highest breakpoint key <= lv
            keys = sorted(int(k) for k in mbl if str(k).isdigit() and int(k) <= lv)
            if keys:
                chosen = mbl[str(keys[-1])]
                if isinstance(chosen, dict):
                    main_text = _clean_str(chosen.get("text"))
                    if isinstance(chosen.get("modifiers"), dict):
                        _merge_modifiers(active_mods, chosen["modifiers"])
        if not main_text:
            main_text = _clean_str(entry.get("main_skill") or entry.get("official_desc"))
        if not active_mods and isinstance(entry.get("main_modifiers"), dict):
            _merge_modifiers(active_mods, entry["main_modifiers"])
    else:
        main_text = f"🔒LV.{main_unlock_lv}解锁: {_clean_str(entry.get('official_desc') or entry.get('main_skill'))}"

    unlocked_subs: list[str] = []
    locked_subs: list[str] = []
    slots = entry.get("sub_slots")
    if isinstance(slots, list) and slots:
        for sl in slots:
            if not isinstance(sl, dict):
                continue
            ust = int(sl.get("unlock_star") or 1)
            vals = sl.get("values")
            val = int(vals[lv - 1]) if (isinstance(vals, list) and len(vals) >= lv) else 0
            tpl = _clean_str(sl.get("label_tpl")) or "{v}"
            label = tpl.replace("{v}", str(val))
            kind = _clean_str(sl.get("kind"))
            if st >= ust:
                unlocked_subs.append(label)
                if kind == "train_will_pct":
                    _merge_modifiers(active_mods, {"train_pct": {"体能训练": round(val / 100.0, 4)}})
                elif kind == "train_logic_pct":
                    _merge_modifiers(active_mods, {"train_pct": {"策略训练": round(val / 100.0, 4)}})
                elif kind == "train_sense_pct":
                    _merge_modifiers(active_mods, {"train_pct": {"表演训练": round(val / 100.0, 4)}})
                elif kind == "stream_pct":
                    _merge_modifiers(active_mods, {"stream_fans_pct": round(val / 100.0, 4), "stream_pt_pct": round(val / 100.0, 4)})
                elif kind == "emotion_talk_bonus":
                    _merge_modifiers(active_mods, {"emotion_talk_bonus": val})
                elif kind == "train_great_prob":
                    _merge_modifiers(active_mods, {"train_great_prob": round(val / 100.0, 4)})
                elif kind == "stream_hot_prob":
                    _merge_modifiers(active_mods, {"stream_hot_prob": round(val / 100.0, 4)})
                elif kind in ("init_will", "init_logic", "init_sense", "init_pt", "init_fans"):
                    _merge_modifiers(active_mods, {kind: val})
            else:
                locked_subs.append(f"🔒{ust}星:{label}")
    elif isinstance(entry.get("sub_skills"), list):
        # Legacy fallback (slots 1..3 @1*, 4 @2*, 5 @4*)
        unlock_list = entry.get("sub_skill_unlock_stars") or [1, 1, 1, 2, 4]
        for idx, txt in enumerate(entry["sub_skills"]):
            ust = int(unlock_list[idx]) if idx < len(unlock_list) else 1
            stxt = _clean_str(txt)
            if not stxt:
                continue
            if st >= ust:
                unlocked_subs.append(stxt)
                _merge_modifiers(active_mods, extract_modifiers_from_text(stxt))
            else:
                locked_subs.append(f"🔒{ust}星:{stxt}")

    return {
        "found": True,
        "name": pname,
        "rarity": _clean_str(entry.get("rarity")),
        "level": lv,
        "stars": st,
        "cost": cost,
        "main_unlock_level": main_unlock_lv,
        "main_unlocked": main_unlocked,
        "main_text": main_text,
        "unlocked_subs": unlocked_subs,
        "locked_subs": locked_subs,
        "active_modifiers": active_mods,
    }


def extract_modifiers_from_text(text: str) -> dict[str, Any]:
    """Parse structured numeric & action modifiers from Chinese protocol/captain text."""
    s = _clean_str(text)
    if not s:
        return {}
    mods: dict[str, Any] = {}
    train_pct: dict[str, float] = {}
    for m in re.finditer(r"(体能|策略|表演)训练收益\s*([+＋\-－])\s*(\d+(?:\.\d+)?)\s*%", s):
        sign = -1.0 if m.group(2) in ("-", "－") else 1.0
        train_pct[f"{m.group(1)}训练"] = round(sign * float(m.group(3)) / 100.0, 4)
    if train_pct:
        mods["train_pct"] = train_pct

    m_sp = re.search(r"直播(?:粉丝)?收益\s*([+＋\-－])\s*(\d+(?:\.\d+)?)\s*%", s)
    if m_sp:
        sign = -1.0 if m_sp.group(1) in ("-", "－") else 1.0
        val = round(sign * float(m_sp.group(2)) / 100.0, 4)
        mods["stream_fans_pct"] = val
        if "粉丝" not in m_sp.group(0):
            mods["stream_pt_pct"] = val

    m_fdown = re.search(r"粉丝收益(?:降低|减少)\s*(\d+(?:\.\d+)?)\s*%", s)
    if m_fdown:
        mods["stream_fans_pct"] = round(-float(m_fdown.group(1)) / 100.0, 4)

    for attr_zh, key in (("意志", "will_growth_pct"), ("逻辑", "logic_growth_pct"), ("感知", "sense_growth_pct"), ("粉丝", "fans_growth_pct"), ("积分", "pt_growth_pct")):
        m_dn = re.search(rf"{attr_zh}成长\s*(?:降低|减少|[-－])\s*(\d+(?:\.\d+)?)\s*%", s)
        if m_dn:
            mods[key] = round(-float(m_dn.group(1)) / 100.0, 4)
        m_up = re.search(rf"{attr_zh}成长\s*(?:提升|增加|[+＋])\s*(\d+(?:\.\d+)?)\s*%", s)
        if m_up:
            mods[key] = round(float(m_up.group(1)) / 100.0, 4)

    m_ipt = re.search(r"初始积分[^\d+\-＋－]{0,6}([+\-＋－]?)\s*(\d+)", s) or re.search(r"([+\-＋－]?)(\d+)\s*(?:点)?\s*初始积分", s)
    if m_ipt:
        sgn = -1 if m_ipt.group(1) in ("-", "－") else 1
        mods["init_pt"] = sgn * int(m_ipt.group(2))
    m_ifans = re.search(r"初始粉丝[^\d+\-＋－]{0,6}([+\-＋－]?)\s*(\d+)", s)
    if m_ifans:
        sgn = -1 if m_ifans.group(1) in ("-", "－") else 1
        mods["init_fans"] = sgn * int(m_ifans.group(2))
    for attr_zh, key in (("意志", "init_will"), ("逻辑", "init_logic"), ("感知", "init_sense")):
        m_ia = re.search(rf"初始{attr_zh}\s*([+\-＋－]?)\s*(\d+)", s)
        if m_ia:
            sgn = -1 if m_ia.group(1) in ("-", "－") else 1
            mods[key] = sgn * int(m_ia.group(2))
        else:
            m_ib = re.search(rf"全员{attr_zh}(?:增加|提升|[+＋])\s*(\d+)", s)
            if m_ib:
                mods[key] = int(m_ib.group(1))
    m_em = re.search(r"情绪管理[^\d]{0,10}(\d+)", s)
    if m_em:
        mods["emotion_talk_bonus"] = int(m_em.group(1))
    m_cap = re.search(r"同时参与直播人数上限\s*[+＋]\s*(\d+)", s)
    if m_cap:
        mods["stream_cap_bonus"] = int(m_cap.group(1))
    m_fc = re.search(r"额外出现\s*(\d+)\s*张免费", s)
    if m_fc:
        mods["free_high_cards"] = int(m_fc.group(1))
    m_heal = re.search(r"(?:恢复|降低)[^\d]{0,8}(\d+)\s*压力", s)
    if m_heal:
        mods["daily_stress_heal"] = int(m_heal.group(1))
    m_great = re.search(r"(?:训练(?:效果)?斐然|斐然)概率\s*[+＋]\s*(\d+(?:\.\d+)?)\s*%", s)
    if m_great:
        mods["train_great_prob"] = round(float(m_great.group(1)) / 100.0, 4)
    m_hot = re.search(r"(?:直播(?:火热|火爆)|火热|火爆)概率\s*[+＋]\s*(\d+(?:\.\d+)?)\s*%", s)
    if m_hot:
        mods["stream_hot_prob"] = round(float(m_hot.group(1)) / 100.0, 4)
    if "雇佣兵" in s or "助战" in s:
        mods["has_mercenary"] = True
    if "约会" in s:
        mods["has_date"] = True
    if "夜聊" in s or "宏观调整" in s:
        mods["has_night_chat"] = True
    if "额外1条情报" in s or "额外一条情报" in s:
        mods["extra_intel_prob"] = True
    if "轮换队长" in s or "轮值队长" in s:
        mods["can_swap_captain"] = True
    return mods


def _merge_modifiers(acc: dict[str, Any], incoming: dict[str, Any]) -> None:
    if not isinstance(incoming, dict):
        return
    tp_in = incoming.get("train_pct")
    if isinstance(tp_in, dict):
        tp = acc.setdefault("train_pct", {})
        for tk, tv in tp_in.items():
            if isinstance(tv, (int, float)) and not isinstance(tv, bool):
                tp[tk] = round(float(tp.get(tk, 0.0)) + float(tv), 4)
    for fk in (
        "stream_fans_pct", "stream_pt_pct", "will_growth_pct", "logic_growth_pct",
        "sense_growth_pct", "fans_growth_pct", "pt_growth_pct",
        "train_all_pct", "train_great_prob", "stream_hot_prob",
    ):
        v = incoming.get(fk)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            acc[fk] = round(float(acc.get(fk, 0.0)) + float(v), 4)
    for ik in (
        "stream_cap_bonus", "daily_stress_heal", "init_pt", "init_fans",
        "init_will", "init_logic", "init_sense", "night_chat_lucky_extra",
        "free_high_cards", "train_stress_delta", "emotion_talk_bonus",
        "card_upgrade_cap_bonus", "date_stress_heal",
    ):
        v = incoming.get(ik)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            acc[ik] = int(acc.get(ik, 0)) + int(v)
    for bk in ("has_mercenary", "has_date", "has_night_chat", "extra_intel_prob", "can_swap_captain", "has_miracle_cup", "cart_bulk_discount"):
        if incoming.get(bk):
            acc[bk] = True


def compute_active_modifiers(current_run: dict[str, Any], gamedata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Aggregate exact modifiers from active protocols (level-matched) and active captain buff."""
    acc: dict[str, Any] = {
        "train_pct": {"体能训练": 0.0, "策略训练": 0.0, "表演训练": 0.0},
        "train_all_pct": 0.0,
        "train_stress_delta": 0,
        "emotion_talk_bonus": 0,
        "date_stress_heal": 0,
        "card_upgrade_cap_bonus": 0,
        "stream_fans_pct": 0.0,
        "stream_pt_pct": 0.0,
        "train_great_prob": 0.0,
        "stream_hot_prob": 0.0,
        "will_growth_pct": 0.0,
        "logic_growth_pct": 0.0,
        "sense_growth_pct": 0.0,
        "fans_growth_pct": 0.0,
        "pt_growth_pct": 0.0,
        "stream_cap_bonus": 0,
        "daily_stress_heal": 0,
        "night_chat_lucky_extra": 0,
        "init_pt": 0,
        "init_fans": 0,
        "init_will": 0,
        "init_logic": 0,
        "init_sense": 0,
        "free_high_cards": 0,
        "has_mercenary": False,
        "has_date": False,
        "has_night_chat": False,
        "has_miracle_cup": False,
        "cart_bulk_discount": False,
        "extra_intel_prob": False,
        "can_swap_captain": False,
    }
    db = gamedata if isinstance(gamedata, dict) else {}
    run = current_run if isinstance(current_run, dict) else {}
    protos_db = db.get("protocols") if isinstance(db.get("protocols"), dict) else {}
    chars_db = db.get("characters") if isinstance(db.get("characters"), dict) else {}

    pdet = run.get("protocol_details") if isinstance(run.get("protocol_details"), dict) else {}
    rprotos = run.get("run_protocols") if isinstance(run.get("run_protocols"), list) else []
    default_protos = db.get("equipped_protocol_skills") if isinstance(db.get("equipped_protocol_skills"), list) else []
    # Dual-track: BOTH hall default-equipped protocols AND run-selected extra protocols apply simultaneously!
    active_pnames = _dedupe_strs(list(default_protos) + list(rprotos))

    for pn in active_pnames:
        det = pdet.get(pn) if isinstance(pdet.get(pn), dict) else {}
        lv = det.get("level") if isinstance(det.get("level"), int) and det.get("level") > 0 else 0
        st = det.get("stars") if isinstance(det.get("stars"), int) and det.get("stars") > 0 else 0
        ev = evaluate_protocol_at(pn, level=lv, stars=st, db=db)
        if ev["found"]:
            _merge_modifiers(acc, ev["active_modifiers"])
        elif det.get("effect"):
            _merge_modifiers(acc, extract_modifiers_from_text(str(det["effect"])))

    if isinstance(run.get("record_modifiers"), dict) and run["record_modifiers"]:
        _merge_modifiers(acc, run["record_modifiers"])

    cap = resolve_char_alias(_clean_str(run.get("captain")), db)
    cb_run = run.get("captain_buff") if isinstance(run.get("captain_buff"), dict) else {}
    cb_name = _clean_str(cb_run.get("name"))
    cb_eff = _clean_str(cb_run.get("effect"))
    m_lv = re.search(r"Lv\.?\s*(\d+)", cb_name, re.I)
    cap_lv = m_lv.group(1) if m_lv else ""

    ch_entry = chars_db.get(cap) if (cap and isinstance(chars_db.get(cap), dict)) else {}
    cb_levels = ch_entry.get("captain_buff_levels") if isinstance(ch_entry.get("captain_buff_levels"), dict) else {}
    cb_db = ch_entry.get("captain_buff") if isinstance(ch_entry.get("captain_buff"), dict) else {}
    if cap_lv and isinstance(cb_levels.get(cap_lv), dict) and isinstance(cb_levels[cap_lv].get("modifiers"), dict):
        _merge_modifiers(acc, cb_levels[cap_lv]["modifiers"])
    elif cb_eff:
        parsed_cb = extract_modifiers_from_text(cb_eff)
        if parsed_cb:
            _merge_modifiers(acc, parsed_cb)
        elif isinstance(cb_db.get("modifiers"), dict):
            _merge_modifiers(acc, cb_db["modifiers"])
    elif isinstance(cb_db.get("modifiers"), dict):
        _merge_modifiers(acc, cb_db["modifiers"])
    return acc


def _clean_train_rates(raw: Any) -> dict[str, list[int]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[int]] = {}
    for k in ("体能训练", "策略训练", "表演训练"):
        vec = raw.get(k)
        if isinstance(vec, (list, tuple)) and len(vec) >= 3:
            vals = [int(round(x)) for x in vec[:3] if isinstance(x, (int, float)) and not isinstance(x, bool) and 1 <= x <= 500]
            if len(vals) == 3:
                out[k] = vals
    return out


def _clean_members(items: Any, db: dict[str, Any] | None = None) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        s = resolve_char_alias(_clean_str(it), db)
        if not s:
            continue
        if (re.fullmatch(r"队员[1-4]", s) or _is_valid_member_name(s, db)) and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _clean_talent_dict(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for k in TALENT_KEYS:
        v = raw.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 30:
            out[k] = v
    return out


def _clean_member_talents(raw: Any, db: dict[str, Any] | None = None) -> dict[str, dict[str, int]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, int]] = {}
    for raw_name, raw_t in raw.items():
        name = resolve_char_alias(_clean_str(raw_name), db)
        if not name or not (re.fullmatch(r"队员[1-4]", name) or _is_valid_member_name(name, db)):
            continue
        cleaned = _clean_talent_dict(raw_t)
        if cleaned:
            out[name] = cleaned
    return out


def _clean_member_stats(raw: Any, db: dict[str, Any] | None = None) -> dict[str, dict[str, int]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, int]] = {}
    for raw_name, raw_s in raw.items():
        name = resolve_char_alias(_clean_str(raw_name), db)
        if not name or not (re.fullmatch(r"队员[1-4]", name) or _is_valid_member_name(name, db)):
            continue
        if not isinstance(raw_s, dict):
            continue
        cleaned: dict[str, int] = {}
        for k in _STAT_KEYS:
            v = raw_s.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                cleaned[k] = int(round(v))
        if cleaned:
            out[name] = cleaned
    return out


def _is_valid_captain_buff_name(name: str) -> bool:
    s = _clean_str(name)
    if not s or len(s) > 18:
        return False
    if any(tok in s for tok in ("【", "】", "/", "➔", "→", "选了谁", "参赛队伍", "AUTO", "F8", "F9", "F10", "F11", "预计", "在盘")):
        return False
    if re.fullmatch(r"[\d\s\W_]+", s):
        return False
    return True


def _clean_relay_cards(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for it in raw:
        if isinstance(it, dict):
            name = _clean_str(it.get("name"))
            lvl = it.get("level")
            level = int(lvl) if isinstance(lvl, (int, float)) and not isinstance(lvl, bool) else 0
            cost_raw = it.get("cost")
            cost_v = int(cost_raw) if isinstance(cost_raw, (int, float)) and not isinstance(cost_raw, bool) and int(cost_raw) > 0 else 0
        elif isinstance(it, str):
            name, level, cost_v = _clean_str(it), 0, 0
        else:
            continue
        if not name or name.lower() in _INVALID_CARD_NAMES:
            continue
        if re.fullmatch(r"等级\s*\d+", name) or re.fullmatch(r"[\d\W_]+", name):
            continue
        key = (name, level)
        if key not in seen:
            seen.add(key)
            entry: dict[str, Any] = {"name": name}
            if level > 0:
                entry["level"] = level
            if cost_v > 0:
                entry["cost"] = cost_v
            out.append(entry)
    return out


def _parse_protocol_effects(
    protocol_details: dict[str, dict[str, Any]],
    base_effects: dict[str, Any] | None = None,
    protocol_names: list[str] | None = None,
) -> dict[str, Any]:
    eff = {
        "stream_cap_bonus": 0,
        "daily_stress_heal": 0,
        "has_mercenary": False,
        "has_date": False,
        "has_night_chat": False,
    }
    if isinstance(base_effects, dict):
        if isinstance(base_effects.get("stream_cap_bonus"), int):
            eff["stream_cap_bonus"] = max(0, base_effects["stream_cap_bonus"])
        if isinstance(base_effects.get("daily_stress_heal"), int):
            eff["daily_stress_heal"] = max(0, base_effects["daily_stress_heal"])
        eff["has_mercenary"] = bool(base_effects.get("has_mercenary"))
        eff["has_date"] = bool(base_effects.get("has_date"))
        eff["has_night_chat"] = bool(base_effects.get("has_night_chat"))

    entries: list[tuple[str, str]] = [
        (pname, _clean_str(info.get("effect")) if isinstance(info, dict) else "")
        for pname, info in protocol_details.items()
    ]
    if isinstance(protocol_names, list):
        for pname in protocol_names:
            ps = _clean_str(pname)
            if ps and ps not in protocol_details:
                entries.append((ps, ""))

    for pname, effect_txt in entries:
        text = f"{pname} {effect_txt}"
        m_cap = re.search(r"同时参与直播人数上限\s*\+\s*(\d+)", text)
        if m_cap:
            eff["stream_cap_bonus"] = max(eff["stream_cap_bonus"], int(m_cap.group(1)))
        elif "天师Master" in pname and eff["stream_cap_bonus"] == 0:
            eff["stream_cap_bonus"] = 1
        m_heal = re.search(r"(?:恢复|降低)[^\d]{0,8}(\d+)\s*压力", text)
        if m_heal:
            eff["daily_stress_heal"] = max(eff["daily_stress_heal"], int(m_heal.group(1)))
        elif "好好吃饭" in pname:
            eff["daily_stress_heal"] = max(eff["daily_stress_heal"], 10)
        if "雇佣兵" in text or "助战" in text:
            eff["has_mercenary"] = True
        if "约会" in text:
            eff["has_date"] = True
        if "宏观调整" in pname or "夜聊" in text:
            eff["has_night_chat"] = True
    return eff


def _clean_objectives(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for it in raw:
        if not isinstance(it, dict):
            continue
        txt = _clean_str(it.get("text"))
        if not txt or txt in seen:
            continue
        seen.add(txt)
        out.append({"text": txt, "done": bool(it.get("done"))})
    return out


def _empty_run() -> dict[str, Any]:
    return {
        "captain": "",
        "captain_buff": {"name": "", "effect": ""},
        "members": [],
        "member_stats": {},
        "member_train_rates": {},
        "member_talents": {},
        "member_styles": {},
        "team_talents": {},
        "lineup_slots": {},
        "run_protocols": [],
        "protocol_details": {},
        "protocol_effects": {
            "stream_cap_bonus": 0,
            "daily_stress_heal": 0,
            "has_mercenary": False,
            "has_date": False,
            "has_night_chat": False,
        },
        "record_modifiers": {},
        "days_left": 0,
        "card_upgrades": {"used": 0, "max": 0},
        "objectives": [],
        "relay_cards": [],
        "owned_cards": [],
        "record_score": 0,
        "challenge_level": 0,
        "core_box_name": "",
        "stars": 0,
        "unlocked_budget_k": 0,
        "day_plan_cache": {"days_left": 0, "streams": [], "scanned_members": []},
        "onboarding": {k: False for k in ONBOARDING_KEYS},
        "run_state": {k: "" for k in RUN_STATE_KEYS},
        "resources": {},
        "enemy_intel": {},
    }


def _normalize_run(raw: Any, db: dict[str, Any] | None = None) -> dict[str, Any]:
    run = _empty_run()
    if not isinstance(raw, dict):
        return run

    cap = resolve_char_alias(_clean_str(raw.get("captain")), db)
    run["captain"] = cap if _is_valid_member_name(cap) else ""
    cb = raw.get("captain_buff")
    if isinstance(cb, dict):
        bn = _clean_str(cb.get("name"))
        be = _clean_str(cb.get("effect"))
        if bn and not _is_valid_captain_buff_name(bn):
            bn, be = "", ""
        if be and any(tok in be for tok in ("【选了谁】", "【参赛队伍】", "AUTO:ON", "F8 自动", "F9 快照")):
            be = ""
        run["captain_buff"] = {"name": bn, "effect": be}
    known_protos = _OFFICIAL_PROTOCOLS & set(db["protocols"].keys()) if (isinstance(db, dict) and isinstance(db.get("protocols"), dict) and db["protocols"]) else _OFFICIAL_PROTOCOLS
    known_cards = set((db or {}).get("cards", {}).keys()) if isinstance(db, dict) and isinstance((db or {}).get("cards"), dict) else set()
    run["members"] = _clean_members(raw.get("members"), db)
    run["member_stats"] = _clean_member_stats(raw.get("member_stats"), db)
    mtr = raw.get("member_train_rates")
    if isinstance(mtr, dict):
        cleaned_mtr: dict[str, dict[str, list[int]]] = {}
        for rk, rv in mtr.items():
            rn = resolve_char_alias(_clean_str(rk), db)
            ct = _clean_train_rates(rv)
            if rn and ct and _is_valid_member_name(rn):
                cleaned_mtr[rn] = ct
        run["member_train_rates"] = cleaned_mtr
    run["member_talents"] = _clean_member_talents(raw.get("member_talents"), db)
    ms_raw = raw.get("member_styles")
    if isinstance(ms_raw, dict):
        bs_names = set(((db or {}).get("battle_styles") or {}).get("all_style_names") or []) if isinstance(db, dict) else set()
        valid_styles = {
            "破招", "格挡", "会心", "闪避",
            "七杀", "破军", "心之渊", "鲨之海", "铁壁", "霸摔", "战豆", "奶豆",
            "砥牙", "武牙", "圣恩", "王道", "不灭之塔", "至高之塔", "大馋麂子",
            "好大哥", "运筹帷幄", "以身入局", "怠惰之罪", "贪婪之罪", "傻子前辈",
            "幸运豹豹", "不灭之纸", "冲锋之骑", "街斗士", "铃音", "电音", "雏之翼", "菲之剑",
        } | bs_names
        cleaned_ms: dict[str, str] = {}
        for rk, rv in ms_raw.items():
            rn = resolve_char_alias(_clean_str(rk), db)
            sv = _clean_str(rv)
            if rn and sv in valid_styles and _is_valid_member_name(rn):
                cleaned_ms[rn] = sv
        run["member_styles"] = cleaned_ms
    run["team_talents"] = _clean_talent_dict(raw.get("team_talents"))
    slots = raw.get("lineup_slots")
    if isinstance(slots, dict):
        run["lineup_slots"] = {
            str(k).strip(): resolve_char_alias(_clean_str(v), db)
            for k, v in slots.items()
            if str(k).strip() and _clean_str(v)
        }
    raw_rps = _dedupe_strs(raw.get("run_protocols"))
    run["run_protocols"] = [pn for pn in raw_rps if pn in known_protos]
    pdet = raw.get("protocol_details")
    if isinstance(pdet, dict):
        cleaned_pdet: dict[str, dict[str, Any]] = {}
        for pk, pv in pdet.items():
            pn = _clean_str(pk)
            if not pn or not isinstance(pv, dict):
                continue
            if pn not in known_protos:
                continue
            lvl = pv.get("level")
            cleaned_pdet[pn] = {
                "level": int(lvl) if isinstance(lvl, (int, float)) and not isinstance(lvl, bool) else 0,
                "stars": int(pv["stars"]) if isinstance(pv.get("stars"), (int, float)) and not isinstance(pv.get("stars"), bool) and int(pv["stars"]) > 0 else 0,
                "rarity": _clean_str(pv.get("rarity")),
                "effect": _clean_str(pv.get("effect")),
            }
        run["protocol_details"] = cleaned_pdet
    if isinstance(raw.get("record_modifiers"), dict):
        run["record_modifiers"] = copy.deepcopy(raw["record_modifiers"])
    if run["run_protocols"]:
        active_pdet = {pn: run["protocol_details"][pn] for pn in run["run_protocols"] if pn in run["protocol_details"]}
        run["protocol_effects"] = _parse_protocol_effects(active_pdet, None, run["run_protocols"])
    else:
        run["protocol_effects"] = _parse_protocol_effects(
            run["protocol_details"], raw.get("protocol_effects"), run["run_protocols"]
        )
    dl = raw.get("days_left")
    run["days_left"] = int(dl) if isinstance(dl, (int, float)) and not isinstance(dl, bool) and dl >= 0 else 0
    cu = raw.get("card_upgrades")
    if isinstance(cu, dict):
        used_v = cu.get("used")
        max_v = cu.get("max")
        run["card_upgrades"] = {
            "used": int(used_v) if isinstance(used_v, (int, float)) and not isinstance(used_v, bool) and used_v >= 0 else 0,
            "max": int(max_v) if isinstance(max_v, (int, float)) and not isinstance(max_v, bool) and max_v >= 0 else 0,
        }
    run["objectives"] = _clean_objectives(raw.get("objectives"))
    rc_clean = _clean_relay_cards(raw.get("relay_cards"))
    run["relay_cards"] = [c for c in rc_clean if (not known_cards or c.get("name") in known_cards)]
    if isinstance(raw.get("owned_cards"), list):
        oc_out: list[dict[str, Any]] = []
        for c in raw["owned_cards"]:
            if not isinstance(c, dict):
                continue
            cn = _clean_str(c.get("name"))
            if not cn or (known_cards and cn not in known_cards):
                continue
            oc_out.append(copy.deepcopy(c))
        run["owned_cards"] = oc_out
    for ik in ("record_score", "challenge_level", "stars", "unlocked_budget_k"):
        iv = raw.get(ik)
        run[ik] = int(iv) if isinstance(iv, (int, float)) and not isinstance(iv, bool) and iv >= 0 else 0
    dpc = raw.get("day_plan_cache")
    if isinstance(dpc, dict):
        dl_c = dpc.get("days_left")
        st_c = dpc.get("streams") if isinstance(dpc.get("streams"), list) else []
        sm_c = dpc.get("scanned_members") if isinstance(dpc.get("scanned_members"), list) else []
        run["day_plan_cache"] = {
            "days_left": int(dl_c) if isinstance(dl_c, (int, float)) and not isinstance(dl_c, bool) and dl_c >= 0 else 0,
            "streams": [copy.deepcopy(x) for x in st_c if isinstance(x, dict) and _clean_str(x.get("title"))],
            "scanned_members": _dedupe_strs(sm_c),
        }
    # Accept legacy core_box key seamlessly
    run["core_box_name"] = _clean_str(raw.get("core_box_name") or raw.get("core_box"))
    ob = raw.get("onboarding")
    if isinstance(ob, dict):
        for k in ONBOARDING_KEYS:
            run["onboarding"][k] = bool(ob.get(k) is True)
    # Accept legacy pills key seamlessly
    rs = raw.get("run_state") if isinstance(raw.get("run_state"), dict) else raw.get("pills")
    if isinstance(rs, dict):
        for k in RUN_STATE_KEYS:
            run["run_state"][k] = _clean_str(rs.get(k))
    if isinstance(raw.get("resources"), dict):
        run["resources"] = copy.deepcopy(raw["resources"])
    if isinstance(raw.get("enemy_intel"), dict):
        run["enemy_intel"] = copy.deepcopy(raw["enemy_intel"])
    return run


def _deep_merge_dict(target: dict[str, Any], patch: dict[str, Any]) -> None:
    for k, v in patch.items():
        if _is_empty(v):
            continue
        if isinstance(v, dict):
            ex = target.get(k)
            if isinstance(ex, dict):
                _deep_merge_dict(ex, v)
            else:
                cleaned: dict[str, Any] = {}
                _deep_merge_dict(cleaned, v)
                if cleaned:
                    target[k] = cleaned
        elif isinstance(v, list):
            ex = target.get(k)
            merged = list(ex) if isinstance(ex, list) else []
            for item in v:
                if not _is_empty(item) and item not in merged:
                    merged.append(copy.deepcopy(item))
            if merged:
                target[k] = merged
        else:
            target[k] = _clean_str(v) if isinstance(v, str) else copy.deepcopy(v)


def parse_card_tooltip_to_dsl(
    raw_lines: list[str],
    level: int = 1,
    fallback_name: str = "",
    fallback_attr: str = "",
) -> tuple[str, dict[str, Any]]:
    """Compile raw Chinese card tooltip lines into normalized declarative DSL."""
    clean_lines = [re.sub(r"\s+", "", str(x or "")) for x in raw_lines if str(x or "").strip()]
    joined = "\n".join(clean_lines)
    full = "".join(clean_lines)
    if not full or ("摆放效果" not in full and "相邻角色获得" not in full):
        return "", {}

    lvl = max(1, min(9, int(level or 1)))
    m_lv = re.search(r"等级\s*(\d)", full)
    if m_lv:
        lvl = max(1, min(9, int(m_lv.group(1))))

    attr = _clean_str(fallback_attr)
    m_attr = re.search(r"(破招|格挡|会心|闪避)类心得卡", full)
    if m_attr:
        attr = m_attr.group(1)

    name = _clean_str(fallback_name)
    if not name:
        for ln in clean_lines[:4]:
            if any(k in ln for k in ("DETAILED", "类心得卡", "等级", "相邻角色", "摆放效果")):
                continue
            cand = ln.strip("[]【】()（）·•-—+＋:： ")
            if 2 <= len(cand) <= 8 and not re.search(r"\d", cand):
                name = cand
                break
    m_trait = re.search(r"特性([^\d，,。:：+\-·\s（）()]{2,8})", full)
    if not name and m_trait:
        name = m_trait.group(1)
    if not name:
        return "", {}

    has_trait = bool(m_trait)
    # Infer quality & tier defaults from observed stats/name
    atk_l1 = 0.0
    atk_step = 0.0
    def_l1 = 0.0
    def_step = 0.0
    extra_l1 = 0.0
    extra_step = 0.0
    m_atk = re.search(r"攻击[+＋](\d+(?:\.\d+)?)%", full)
    if m_atk:
        obs_atk = float(m_atk.group(1))
        atk_step = 1.425
        atk_l1 = round(max(0.5, obs_atk - atk_step * (lvl - 1)), 2)
    m_def = re.search(r"抗压[+＋](\d+(?:\.\d+)?)%", full)
    if m_def:
        obs_def = float(m_def.group(1))
        def_step = 1.9 if atk_l1 == 0.0 else 1.425
        def_l1 = round(max(0.5, obs_def - def_step * (lvl - 1)), 2)
    m_ex = re.search(r"(?:抗压穿透|驻场加成|连携加成)[+＋](\d+(?:\.\d+)?)%", full)
    if m_ex:
        obs_ex = float(m_ex.group(1))
        extra_l1 = round(obs_ex / (0.5 + 0.5 * lvl), 2)
        extra_step = round(extra_l1 * 0.5, 2)

    if extra_l1 > 0:
        quality, price_pt, star_cap = "紫", 240, 25
    elif atk_l1 > 0 and has_trait:
        quality, price_pt, star_cap = "蓝", 120, 20
    else:
        quality, price_pt, star_cap = "绿", 60, 15

    # Parse 摆放效果 segment only (avoid reading combat trait text below)
    place_txt = joined
    if "摆放效果" in joined:
        place_txt = joined.split("摆放效果", 1)[1]
    for stop_kw in ("特性", "战斗开始后", "战斗开始时", "对抗胜利后"):
        if stop_kw in place_txt:
            place_txt = place_txt.split(stop_kw, 1)[0]

    # Collapse wrapped Chinese lines into sentences split on star-trigger boundaries
    p_flat = re.sub(r"[·•√✓✔▸\-\s]+", "", place_txt)
    rules: list[dict[str, Any]] = []
    base_const = 0
    per_level = 1

    m_bc = re.search(r"本卡[★☆][+＋](\d+)[，,]?每相邻1张([^★☆]{0,6})心得卡再[★☆][+＋](\d+)", p_flat)
    if m_bc:
        base_const = int(m_bc.group(1))
        filt_raw = m_bc.group(2)
        filt_attr = next((a for a in ("破招", "格挡", "会心", "闪避") if a in filt_raw), "*")
        rules.append({"op": "adj4_cards", "attr": filt_attr, "mode": "per_card", "target": "self", "stars": int(m_bc.group(3))})
        p_flat = p_flat[:m_bc.start()] + p_flat[m_bc.end():]

    rules.insert(0, {"op": "base_level", "base_const": base_const, "per_level": per_level, "target": "self"})

    def _parse_target(rhs: str, default_target: str = "self") -> str:
        if "周围8格" in rhs:
            is_only = "其他" in rhs
            hit_attrs = [a for a in ("破招", "格挡", "会心", "闪避") if a in rhs]
            if hit_attrs:
                return f"{'nbr8_only_attr' if is_only else 'self_and_nbr8_attr'}:{','.join(hit_attrs)}"
            return "nbr8_only" if is_only else "self_and_nbr8"
        if "全盘" in rhs:
            for a in ("破招", "格挡", "会心", "闪避"):
                if f"{a}卡" in rhs:
                    return f"board_attr:{a}"
            return "board_all"
        if "同行" in rhs:
            is_only = "其他" in rhs
            for a in ("破招", "格挡", "会心", "闪避"):
                if f"{a}卡" in rhs:
                    return f"{'row_only_attr' if is_only else 'self_and_row_attr'}:{a}"
            return "row_only" if is_only else "self_and_row"
        if "同列" in rhs:
            is_only = "其他" in rhs
            for a in ("破招", "格挡", "会心", "闪避"):
                if f"{a}卡" in rhs:
                    return f"{'col_only_attr' if is_only else 'self_and_col_attr'}:{a}"
            return "col_only" if is_only else "self_and_col"
        if "相邻" in rhs:
            is_only = "其他" in rhs
            for a in ("破招", "格挡", "会心", "闪避"):
                if f"{a}卡" in rhs:
                    return f"{'adj4_only' if is_only else 'self_and_adj4_attr'}:{a}" if not is_only else "adj4_only"
            return "adj4_only" if is_only else "self_and_adj4"
        return default_target

    # Exact-count & isolated (0-neighbor / no-attr) & pure-attribute column rules
    for op_name, kw in (("same_col_other", "同列"), ("same_row_other", "同行")):
        for m in re.finditer(rf"{kw}无(?:其他)?(破招|格挡|会心|闪避)?(?:心得)?卡[:：]([^★☆]{{0,18}})[★☆][+＋](\d+)", p_flat):
            rules.append({"op": op_name, "attr": m.group(1) or "*", "mode": "exact", "count": 0, "target": _parse_target(m.group(2)), "stars": int(m.group(3))})
        for m in re.finditer(rf"{kw}恰好(\d+)张(?:破招|格挡|会心|闪避)?(?:心得)?卡[:：]([^★☆]{{0,18}})[★☆][+＋](\d+)", p_flat):
            cnt_other = max(0, int(m.group(1)) - 1)
            t_def = "self_and_col" if op_name == "same_col_other" else "self_and_row"
            rules.append({"op": op_name, "attr": "*", "mode": "exact", "count": cnt_other, "target": _parse_target(m.group(2), t_def), "stars": int(m.group(3))})
        for m in re.finditer(rf"{kw}(?:其他)?(?:心得)?卡均为(破招|格挡|会心|闪避)卡[:：]([^★☆]{{0,18}})[★☆][+＋](\d+)", p_flat):
            t_def = f"{'self_and_col_attr' if op_name == 'same_col_other' else 'self_and_row_attr'}:{m.group(1)}"
            rules.append({"op": op_name, "attr": m.group(1), "mode": "all_attr", "target": _parse_target(m.group(2), t_def), "stars": int(m.group(3))})
    for m in re.finditer(r"相邻无(破招|格挡|会心|闪避)?(?:心得)?卡[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({"op": "adj4_cards", "attr": m.group(1) or "*", "mode": "exact", "count": 0, "target": _parse_target(m.group(2)), "stars": int(m.group(3))})
    for m in re.finditer(r"相邻恰好(\d+)张(破招|格挡|会心|闪避)?(?:心得)?卡[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        t_rhs = m.group(3)
        t_def = "self_and_adj4" if ("和该卡" in t_rhs or "及该卡" in t_rhs) else "self"
        rules.append({"op": "adj4_cards", "attr": m.group(2) or "*", "mode": "exact", "count": int(m.group(1)), "target": _parse_target(t_rhs, t_def), "stars": int(m.group(4))})

    # Same-col / same-row rules
    for op_name, kw in (("same_col_other", "同列"), ("same_row_other", "同行")):
        for m in re.finditer(rf"{kw}有?(其他)?(每张)?(破招|格挡|会心|闪避)?[^:：]{{0,6}}卡(?:每张)?[:：]([^★☆]{{0,18}})[★☆][+＋](\d+)", p_flat):
            mode = "per_card" if (m.group(2) or "每张" in m.group(0)) else "exists"
            a_f = m.group(3) or "*"
            rules.append({"op": op_name, "attr": a_f, "mode": mode, "target": _parse_target(m.group(4)), "stars": int(m.group(5))})

    # Neighbor-8 / Neighbor-4 card rules
    for m in re.finditer(r"周围8格有(破招|格挡|会心|闪避)?卡[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({"op": "nbr8_cards", "attr": m.group(1) or "*", "mode": "exists", "target": _parse_target(m.group(2)), "stars": int(m.group(3))})
    for m in re.finditer(r"(?<!每)相邻有(破招|格挡|会心|闪避)卡[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({"op": "adj4_cards", "attr": m.group(1), "mode": "exists", "target": _parse_target(m.group(2)), "stars": int(m.group(3))})

    # Special cell
    m_sp = re.search(r"特殊格[^:：]{0,8}[:：]([^★☆]{0,16})[★☆][+＋](\d+)", p_flat)
    if m_sp:
        rules.append({"op": "special_cell", "target": _parse_target(m_sp.group(1)), "stars": int(m_sp.group(2))})

    # Adjacent fighter any / count
    m_ac = re.search(r"每名相邻角色[:：]([^★☆]{0,16})[★☆][+＋](\d+)", p_flat)
    if m_ac:
        rules.append({"op": "adj_fighter_count", "target": _parse_target(m_ac.group(1)), "stars": int(m_ac.group(2))})
    for m in re.finditer(r"相邻有角色[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({"op": "adj_fighter_any", "min_fighters": 1, "target": _parse_target(m.group(1)), "stars": int(m.group(2))})
    for m in re.finditer(r"邻接至少(\d+)名角色[^:：]{0,6}[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({"op": "adj_fighter_any", "min_fighters": int(m.group(1)), "target": _parse_target(m.group(2)), "stars": int(m.group(3))})

    # Adjacent fighter stat >= threshold
    stat_map = {"意志": "will", "逻辑": "logic", "感知": "sense"}
    for m in re.finditer(r"相邻角色(?:最高)?(意志|逻辑|感知)不低于(\d+)(?:[（(][^）)]*[）)])?[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({
            "op": "adj_fighter_stat_gte", "stat": stat_map[m.group(1)],
            "threshold": int(m.group(2)), "target": _parse_target(m.group(3)), "stars": int(m.group(4)),
        })

    # Adjacent fighter stat per step
    for m in re.finditer(r"相邻角色(?:最高)?(意志|逻辑|感知)每满(\d+)(?:[（(][^）)]*[）)])?[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({
            "op": "adj_fighter_stat_per", "stat": stat_map[m.group(1)],
            "step": int(m.group(2)), "target": _parse_target(m.group(3)), "stars": int(m.group(4)),
        })

    # Team sense threshold / team sense per step / box logic per step
    for m in re.finditer(r"全队(?:总)?感知达到(\d+)[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({
            "op": "team_stat_gte", "stat": "sense", "threshold": int(m.group(1)),
            "target": _parse_target(m.group(2)), "stars": int(m.group(3)),
        })
    for m in re.finditer(r"全队(?:总)?感知每满(\d+)(?:再)?[:：]?([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({
            "op": "team_stat_per", "stat": "sense", "step": int(m.group(1)),
            "target": _parse_target(m.group(2)), "stars": int(m.group(3)),
        })
    for m in re.finditer(r"芯盒逻辑每(?:满|提升)(\d+)[:：]([^★☆]{0,18})[★☆][+＋](\d+)", p_flat):
        rules.append({
            "op": "box_stat_per", "stat": "logic", "step": int(m.group(1)),
            "target": _parse_target(m.group(2)), "stars": int(m.group(3)),
        })

    dsl_entry: dict[str, Any] = {
        "attr": attr,
        "quality": quality,
        "price_pt": price_pt,
        "star_cap": star_cap,
        "formula_known": len(rules) >= 2 or "摆放到芯盒中" in p_flat,
        "has_trait": has_trait,
        "adj_fighter_stats": {
            "atk_l1": atk_l1, "atk_step": atk_step,
            "def_l1": def_l1, "def_step": def_step,
            "extra_l1": extra_l1, "extra_step": extra_step,
        },
        "placement_rules": rules,
    }
    return name, dsl_entry


def format_card_dsl_summary(name: str, entry: dict[str, Any]) -> str:
    """Return compact human-readable one-line summary of a card's DSL."""
    if not isinstance(entry, dict):
        return name
    attr = _clean_str(entry.get("attr")) or "?"
    qual = _clean_str(entry.get("quality")) or "?"
    cap = int(entry.get("star_cap") or 20)
    known = "✓" if entry.get("formula_known") else "?"
    parts: list[str] = []
    for r in (entry.get("placement_rules") or []):
        op = r.get("op")
        st = int(r.get("stars") or 0)
        tgt = str(r.get("target") or "self")
        tgt_zh = (
            "周围8格" if tgt in ("self_and_nbr8", "nbr8_only")
            else (f"8格{tgt.split(':')[1]}" if tgt.startswith(("self_and_nbr8_attr:", "nbr8_only_attr:"))
                  else ("同行" if tgt in ("self_and_row", "row_only")
                        else (f"同行{tgt.split(':')[1]}" if tgt.startswith(("self_and_row_attr:", "row_only_attr:"))
                              else ("同列" if tgt in ("self_and_col", "col_only")
                                    else (f"同列{tgt.split(':')[1]}" if tgt.startswith(("self_and_col_attr:", "col_only_attr:"))
                                          else ("相邻4格" if tgt in ("self_and_adj4", "adj4_only")
                                                else ("全盘" if tgt == "board_all"
                                                      else (f"全盘{tgt.split(':')[1]}" if tgt.startswith("board_attr:")
                                                            else (f"邻{tgt.split(':')[1]}" if tgt.startswith("self_and_adj4_attr:") else "本卡")))))))))
        )
        mode_s = str(r.get("mode") or "exists")
        if op == "base_level":
            bc = int(r.get("base_const") or 0)
            parts.append(f"L+{bc}★" if bc else "L★")
        elif op == "always":
            parts.append(f"常驻{tgt_zh}+{st}★")
        elif op == "special_cell":
            parts.append(f"特殊格+{st}★")
        elif op == "adj_fighter_any":
            parts.append(f"邻≥{r.get('min_fighters',1)}人→{tgt_zh}+{st}★")
        elif op == "adj_fighter_exact":
            parts.append(f"邻恰好{r.get('count',1)}人→{tgt_zh}+{st}★")
        elif op == "adj_fighter_count":
            parts.append(f"每邻人+{st}★")
        elif op in ("same_col_other", "same_row_other", "nbr8_cards", "adj4_cards"):
            lbl = {"same_col_other": "同列", "same_row_other": "同行", "nbr8_cards": "8格", "adj4_cards": "邻"}[op]
            a = "" if r.get("attr") in ("", "*") else r.get("attr")
            if mode_s == "exact":
                cnt_v = int(r.get("count", 0))
                cond = f"{lbl}无{a}卡" if cnt_v == 0 else f"{lbl}恰好{cnt_v}{a}"
            elif mode_s == "all_attr":
                cond = f"{lbl}纯{a}"
            elif mode_s == "per_card":
                cond = f"每{lbl}{a}"
            else:
                cond = f"{lbl}{a}"
            parts.append(f"{cond}→{tgt_zh}+{st}★")
        elif op == "adj_fighter_stat_gte":
            sn = {"will": "意志", "logic": "逻辑", "sense": "感知"}.get(str(r.get("stat")), "属性")
            parts.append(f"邻{sn}≥{r.get('threshold')}→{tgt_zh}+{st}★")
        elif op == "adj_fighter_stat_per":
            sn = {"will": "意志", "logic": "逻辑", "sense": "感知"}.get(str(r.get("stat")), "属性")
            parts.append(f"邻{sn}/{r.get('step')}→{tgt_zh}+{st}★")
        elif op == "team_stat_gte":
            parts.append(f"队感≥{r.get('threshold')}→{tgt_zh}+{st}★")
        elif op == "team_stat_per":
            parts.append(f"队感/{r.get('step')}→{tgt_zh}+{st}★")
        elif op == "box_stat_per":
            parts.append(f"盒逻/{r.get('step')}→{tgt_zh}+{st}★")
    return f"【{name}】({attr}·{qual}·上限{cap}★·{known}): " + (" / ".join(parts) if parts else "待采词条")


def load_gamedata() -> dict[str, Any]:
    """Load gamedata.json, seeding/upgrading from bundled copy when absent or older version."""
    bundled = resource_path("gamedata.json")
    bundled_data: dict[str, Any] | None = None
    if os.path.abspath(bundled) != os.path.abspath(GAMEDATA_PATH) and os.path.exists(bundled):
        try:
            with open(bundled, "r", encoding="utf-8") as f:
                raw_b = json.load(f)
            if isinstance(raw_b, dict):
                bundled_data = raw_b
        except (OSError, json.JSONDecodeError):
            bundled_data = None

    if not os.path.exists(GAMEDATA_PATH):
        if bundled_data is not None:
            save_gamedata(bundled_data)
        else:
            save_gamedata(copy.deepcopy(DEFAULT_GAMEDATA))
    try:
        with open(GAMEDATA_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = copy.deepcopy(DEFAULT_GAMEDATA)
    except (OSError, json.JSONDecodeError):
        data = copy.deepcopy(DEFAULT_GAMEDATA)

    upgraded = False
    if bundled_data is not None and (
        _clean_str(data.get("version")) != _clean_str(bundled_data.get("version"))
        or (len(data.get("card_shapes") or {}) < len(bundled_data.get("card_shapes") or {}))
    ):
        merged = copy.deepcopy(bundled_data)
        # Preserve user-harvested entries & protocol progress over bundled defaults
        for sec in ("characters", "core_boxes"):
            if isinstance(data.get(sec), dict):
                for k, v in data[sec].items():
                    if k not in merged.setdefault(sec, {}):
                        merged[sec][k] = copy.deepcopy(v)
        if isinstance(data.get("protocols"), dict):
            mp = merged.setdefault("protocols", {})
            for pn, pv in data["protocols"].items():
                if not isinstance(pv, dict) or pn not in _OFFICIAL_PROTOCOLS or pn not in mp:
                    continue
                if pv.get("owned"):
                    mp[pn]["owned"] = True
                ulv_explicit = int(pv.get("user_level") or 0)
                lv_raw = int(pv.get("level") or 0)
                bundled_lv = int(mp[pn].get("level") or 0)
                if ulv_explicit > 0:
                    mp[pn]["user_level"] = ulv_explicit
                    mp[pn]["level"] = ulv_explicit
                elif lv_raw > 0 and lv_raw != bundled_lv:
                    mp[pn]["user_level"] = lv_raw
                    mp[pn]["level"] = lv_raw
                ust_explicit = int(pv.get("user_stars") or 0)
                st_raw = int(pv.get("stars") or 0)
                bundled_st = int(mp[pn].get("stars") or 1)
                ust = ust_explicit if 1 <= ust_explicit <= 5 else (st_raw if 1 <= st_raw <= 5 and st_raw != bundled_st else 0)
                if 1 <= ust <= 5:
                    mp[pn]["user_stars"] = ust
                    mp[pn]["stars"] = ust
                    cbs = mp[pn].get("cost_by_star")
                    if isinstance(cbs, list) and len(cbs) >= ust:
                        mp[pn]["cost"] = int(cbs[ust - 1])
        # Preserve valid official equipped_protocol_skills across version upgrades
        prev_eq = _sanitize_protocol_list(data.get("equipped_protocol_skills"))
        if prev_eq:
            merged["equipped_protocol_skills"] = prev_eq
        if isinstance(data.get("cards"), dict):
            mc = merged.setdefault("cards", {})
            for cn, cv in data["cards"].items():
                if not isinstance(cv, dict):
                    continue
                if cn not in mc:
                    mc[cn] = copy.deepcopy(cv)
                else:
                    # Keep official v1.1.1 card_id/levels_table/formula_known; only fill missing custom fields
                    if cv.get("formula_known") and not mc[cn].get("formula_known"):
                        mc[cn] = copy.deepcopy(cv)
                    elif mc[cn].get("card_id") and not cv.get("card_id"):
                        pass
        # Preserve & merge card artwork fingerprints (bundled + user-learned)
        merged_icons: dict[str, str] = {}
        valid_card_keys = set((merged.get("cards") or {}).keys())
        for src_icons in (bundled_data.get("card_icons"), data.get("card_icons")):
            if isinstance(src_icons, dict):
                for cn, hx in src_icons.items():
                    if cn in valid_card_keys and isinstance(hx, str) and len(hx) >= 60 and re.fullmatch(r"[0-9a-fA-F]+", hx):
                        merged_icons[cn] = hx.lower()
        merged["card_icons"] = merged_icons
        if isinstance(bundled_data.get("card_shapes"), dict) and bundled_data["card_shapes"]:
            merged["card_shapes"] = copy.deepcopy(bundled_data["card_shapes"])
        elif isinstance(data.get("card_shapes"), dict):
            merged["card_shapes"] = copy.deepcopy(data["card_shapes"])
        if isinstance(bundled_data.get("battle_styles"), dict) and bundled_data["battle_styles"]:
            merged["battle_styles"] = copy.deepcopy(bundled_data["battle_styles"])
        elif isinstance(data.get("battle_styles"), dict):
            merged["battle_styles"] = copy.deepcopy(data["battle_styles"])
        merged["version"] = APP_VERSION
        data = merged
        upgraded = True

    for key, default_val in DEFAULT_GAMEDATA.items():
        if key not in data or not isinstance(data[key], type(default_val)):
            data[key] = copy.deepcopy(default_val)
            upgraded = True
    # Always self-heal official 41-protocol whitelist on EVERY load (even when version matches)
    if _sanitize_gamedata_protocols(data):
        upgraded = True
    if upgraded:
        save_gamedata(data)
    return data


def save_gamedata(db: dict[str, Any]) -> None:
    """Atomically write gamedata.json after enforcing official 41-protocol whitelist."""
    if isinstance(db, dict):
        _sanitize_gamedata_protocols(db)
    _atomic_write_json(GAMEDATA_PATH, db)


def upsert_gamedata(patch: dict[str, Any]) -> list[str]:
    """Deep-merge new factual entries into gamedata.json; return changed labels."""
    if not isinstance(patch, dict):
        return []
    db = load_gamedata()
    labels: list[str] = []
    for section_key, section_label in _DICT_SECTIONS:
        incoming = patch.get(section_key)
        if not isinstance(incoming, dict):
            continue
        target = db.setdefault(section_key, {})
        for raw_name, raw_entry in incoming.items():
            name = resolve_char_alias(raw_name, db) if section_key == "characters" else _clean_str(raw_name)
            if not name or not isinstance(raw_entry, dict) or _is_empty(raw_entry):
                continue
            if section_key == "protocols" and name not in _OFFICIAL_PROTOCOLS:
                continue
            had = name in target and isinstance(target[name], dict)
            entry = copy.deepcopy(target[name]) if had else {}
            before = copy.deepcopy(entry)
            _deep_merge_dict(entry, raw_entry)
            if not had or entry != before:
                target[name] = entry
                labels.append(f"{section_label}:{name}")
    # Merge learned card artwork fingerprints
    ci_in = patch.get("card_icons")
    if isinstance(ci_in, dict):
        cards_map = db.get("cards") if isinstance(db.get("cards"), dict) else {}
        ci_target = db.setdefault("card_icons", {})
        for raw_cn, raw_hx in ci_in.items():
            cn = _clean_str(raw_cn)
            if not cn or (cards_map and cn not in cards_map):
                continue
            if not isinstance(raw_hx, str) or len(raw_hx) < 60 or not re.fullmatch(r"[0-9a-fA-F]+", raw_hx):
                continue
            hx = raw_hx.lower()
            if ci_target.get(cn) != hx:
                ci_target[cn] = hx
                labels.append(f"卡图:{cn}")
    # Accept dual-track hall default-equipped protocols & explicit unequipped removals
    raw_old_eq = db.get("equipped_protocol_skills") if isinstance(db.get("equipped_protocol_skills"), list) else []
    old_eq = _sanitize_protocol_list(raw_old_eq)
    new_eq = list(old_eq)
    eq_in = patch.get("equipped_protocol_skills")
    if isinstance(eq_in, list):
        cleaned_eq = _sanitize_protocol_list(eq_in)
        if cleaned_eq:
            new_eq = cleaned_eq if patch.get("equipped_protocol_replace") else _sanitize_protocol_list(old_eq + cleaned_eq)
    uneq_in = patch.get("unequipped_protocol_skills")
    removed_uneq: list[str] = []
    if isinstance(uneq_in, list):
        uneq_set = set(_sanitize_protocol_list(uneq_in))
        if uneq_set:
            removed_uneq = [p for p in new_eq if p in uneq_set]
            new_eq = [p for p in new_eq if p not in uneq_set]
    if new_eq != raw_old_eq:
        db["equipped_protocol_skills"] = new_eq
        if removed_uneq:
            labels.append("卸下协议:" + "/".join(removed_uneq))
        if new_eq != old_eq and (not removed_uneq or any(p not in old_eq for p in new_eq) or patch.get("equipped_protocol_replace")):
            labels.append("默认协议:" + ("/".join(new_eq) if new_eq else "空"))
        elif not labels:
            labels.append("默认协议清理")
    if labels:
        save_gamedata(db)
    return labels


def load_current_run() -> dict[str, Any]:
    """Load current_run.json (normalized empty default if missing/invalid)."""
    if not os.path.exists(CURRENT_RUN_PATH):
        return _empty_run()
    try:
        with open(CURRENT_RUN_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError):
        return _empty_run()
    return _normalize_run(raw)


def save_current_run(run: dict[str, Any]) -> None:
    """Atomically write current_run.json."""
    _atomic_write_json(CURRENT_RUN_PATH, _normalize_run(run))


def reset_current_run() -> dict[str, Any]:
    """Reset ONLY current_run.json; never touch gamedata.json."""
    fresh = _empty_run()
    save_current_run(fresh)
    return fresh


def compute_team_talents(
    members: list[str],
    db: dict[str, Any],
    member_talents: dict[str, dict[str, int]] | None = None,
    direct_team_talents: dict[str, int] | None = None,
) -> str:
    """Format 歌X舞Y游Z杂W summary, preferring direct team_talents or live member_talents."""
    direct = _clean_talent_dict(direct_team_talents)
    if direct and len(direct) == 4:
        summary = "".join(f"{k}{direct[k]}" for k in TALENT_KEYS)
        gaps = [k for k in TALENT_KEYS if direct[k] == 0]
        return f"{summary} 缺{'/'.join(gaps)}" if gaps else summary
    if not isinstance(members, list) or not members:
        return ""
    chars = db.get("characters", {}) if isinstance(db, dict) else {}
    live_map = _clean_member_talents(member_talents, db)
    totals = {k: 0 for k in TALENT_KEYS}
    has_any = False
    for m in _clean_members(members, db):
        t = live_map.get(m) or (chars.get(m, {}).get("talents") if isinstance(chars.get(m), dict) else None)
        if not isinstance(t, dict) or not t:
            continue
        for k in TALENT_KEYS:
            v = t.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                totals[k] += v
                has_any = True
    if not has_any:
        return ""
    summary = "".join(f"{k}{totals[k]}" for k in TALENT_KEYS)
    gaps = [k for k in TALENT_KEYS if totals[k] == 0]
    return f"{summary} 缺{'/'.join(gaps)}" if gaps else summary


def get_stream_max_people(current_run: dict[str, Any], gamedata: dict[str, Any] | None = None) -> int:
    """Return legal max simultaneous stream participants (base 1 + protocol stream_cap_bonus, capped at 4)."""
    mods = compute_active_modifiers(current_run, gamedata)
    bonus = int(mods.get("stream_cap_bonus") or 0)
    if bonus == 0 and (not isinstance(gamedata, dict) or not gamedata.get("protocols")) and isinstance(current_run, dict):
        eff = current_run.get("protocol_effects")
        if isinstance(eff, dict) and isinstance(eff.get("stream_cap_bonus"), int):
            bonus = max(bonus, eff["stream_cap_bonus"])
    return min(4, 1 + max(0, bonus))


def get_display_pills(run: dict[str, Any], db: dict[str, Any]) -> dict[str, str]:
    """Return 4 concise display strings for HUD 2x2 run_state drawer."""
    norm = _normalize_run(run, db)
    pills = dict(norm["run_state"])
    cap = norm["captain"]
    if not pills["leader_skills"]:
        bn = norm["captain_buff"].get("name", "")
        if not bn and cap and isinstance(db.get("characters", {}).get(cap), dict):
            cb = db["characters"][cap].get("captain_buff")
            if isinstance(cb, dict):
                bn = _clean_str(cb.get("name"))
        max_p = get_stream_max_people(norm, db)
        proto_tag = f"同播{max_p}人" if max_p > 1 else ""
        if cap:
            bits = [f"★{cap}"] + ([bn] if bn else []) + ([proto_tag] if proto_tag else [])
            pills["leader_skills"] = " | ".join(bits)
        elif norm["run_protocols"]:
            pills["leader_skills"] = "·".join(norm["run_protocols"][:3])
    if not pills["roster_talent"] and norm["members"]:
        t_str = compute_team_talents(norm["members"], db, norm["member_talents"], norm["team_talents"])
        pills["roster_talent"] = t_str if t_str else "·".join(norm["members"][:4])
    if not pills["core_gap"] and norm["core_box_name"]:
        s = norm["core_box_name"]
        if norm["stars"] > 0:
            s += f" ★{norm['stars']}"
        pills["core_gap"] = s
    if not pills["intel_note"] and norm["record_score"] > 0:
        pills["intel_note"] = f"记录分{norm['record_score']}"
    return pills


def apply_run_patch(
    run: dict[str, Any],
    run_patch: dict[str, Any] | None,
    state_patch: dict[str, Any] | None,
    db: dict[str, Any],
) -> bool:
    """Merge run_patch & state_patch into run (handles team_board & subtabs cleanly); persist if changed."""
    before = copy.deepcopy(_normalize_run(run, db))
    norm = _normalize_run(run, db)
    known_protos = _OFFICIAL_PROTOCOLS & set(db["protocols"].keys()) if (isinstance(db, dict) and isinstance(db.get("protocols"), dict) and db["protocols"]) else _OFFICIAL_PROTOCOLS
    known_cards = set(db.get("cards", {}).keys()) if isinstance(db, dict) and isinstance(db.get("cards"), dict) else set()

    if isinstance(run_patch, dict):
        # 1. team_board direct update
        tb = run_patch.get("team_board") if isinstance(run_patch.get("team_board"), dict) else None
        if tb is not None:
            norm["onboarding"]["team"] = True
            cap = resolve_char_alias(_clean_str(tb.get("captain")), db)
            if cap and _is_valid_member_name(cap, db):
                norm["captain"] = cap
            cb = tb.get("captain_buff")
            if isinstance(cb, dict):
                bn, be = _clean_str(cb.get("name")), _clean_str(cb.get("effect"))
                if bn and _is_valid_captain_buff_name(bn):
                    norm["captain_buff"]["name"] = bn
                if be and not any(tok in be for tok in ("【选了谁】", "【参赛队伍】", "AUTO:ON", "F8 自动", "F9 快照")):
                    norm["captain_buff"]["effect"] = be
            members_in = tb.get("members")
            if isinstance(members_in, list) and members_in:
                names: list[str] = []
                for idx, m in enumerate(members_in):
                    if isinstance(m, dict):
                        nm = resolve_char_alias(_clean_str(m.get("name")), db) or f"队员{idx + 1}"
                        names.append(nm)
                        st = {k: int(round(m[k])) for k in _STAT_KEYS if isinstance(m.get(k), (int, float)) and not isinstance(m.get(k), bool)}
                        if st:
                            norm["member_stats"].setdefault(nm, {}).update(st)
                        tal = _clean_talent_dict(m.get("talents"))
                        if tal:
                            norm["member_talents"].setdefault(nm, {}).update(tal)
                        if m.get("is_captain") and _is_valid_member_name(nm):
                            norm["captain"] = nm
                    elif isinstance(m, str) and _clean_str(m):
                        names.append(resolve_char_alias(_clean_str(m), db))
                cleaned_m = _clean_members(names, db)
                if cleaned_m:
                    norm["members"] = cleaned_m
            tt = _clean_talent_dict(tb.get("team_talents"))
            if tt:
                norm["team_talents"] = tt
            # Passively record score/level WITHOUT flipping onboarding["record"]
            prs = tb.get("passive_record_score")
            if isinstance(prs, (int, float)) and not isinstance(prs, bool) and prs > 0:
                norm["record_score"] = int(prs)
            pcl = tb.get("passive_challenge_level")
            if isinstance(pcl, (int, float)) and not isinstance(pcl, bool) and pcl > 0:
                norm["challenge_level"] = int(pcl)

        # 2. team_board_subtab strict per-tab handling
        st_sub = run_patch.get("team_board_subtab") if isinstance(run_patch.get("team_board_subtab"), dict) else None
        if st_sub is not None:
            tab = _clean_str(st_sub.get("tab")).lower()
            if tab == "protocol":
                norm["onboarding"]["protocol"] = True
                protos = st_sub.get("protocols")
                if isinstance(protos, list):
                    pnames: list[str] = []
                    for p in protos:
                        if not isinstance(p, dict):
                            continue
                        pn = _clean_str(p.get("name"))
                        if not pn or pn.lower() in _INVALID_CARD_NAMES:
                            continue
                        if known_protos and pn not in known_protos:
                            continue
                        pnames.append(pn)
                        lvl = p.get("level")
                        st_v = p.get("stars")
                        norm["protocol_details"][pn] = {
                            "level": int(lvl) if isinstance(lvl, (int, float)) and not isinstance(lvl, bool) else 0,
                            "stars": int(st_v) if isinstance(st_v, (int, float)) and not isinstance(st_v, bool) and int(st_v) > 0 else 0,
                            "rarity": _clean_str(p.get("rarity")),
                            "effect": _clean_str(p.get("effect")),
                        }
                    if pnames:
                        norm["run_protocols"] = _dedupe_strs(pnames)
                        active_pdet = {
                            pn: norm["protocol_details"][pn]
                            for pn in norm["run_protocols"]
                            if pn in norm["protocol_details"]
                        }
                        norm["protocol_effects"] = _parse_protocol_effects(
                            active_pdet, None, norm["run_protocols"]
                        )
                    else:
                        norm["protocol_effects"] = _parse_protocol_effects(
                            norm["protocol_details"], norm["protocol_effects"], norm["run_protocols"]
                        )
            elif tab == "relay":
                norm["onboarding"]["relay"] = True
                rc = _clean_relay_cards(st_sub.get("cards"))
                if known_cards:
                    rc = [c for c in rc if c.get("name") in known_cards]
                if rc:
                    norm["relay_cards"] = rc
            elif tab == "record":
                norm["onboarding"]["record"] = True
                rs = st_sub.get("record_score")
                if isinstance(rs, (int, float)) and not isinstance(rs, bool) and rs > 0:
                    norm["record_score"] = int(rs)
                rm = st_sub.get("record_modifiers")
                if isinstance(rm, dict) and rm:
                    norm["record_modifiers"] = copy.deepcopy(rm)
            elif tab == "level":
                cl = st_sub.get("challenge_level")
                if isinstance(cl, (int, float)) and not isinstance(cl, bool) and cl > 0:
                    norm["challenge_level"] = int(cl)
            # Passively capture bottom-bar record_score & challenge_level from ANY subtab
            prs = st_sub.get("passive_record_score")
            if isinstance(prs, (int, float)) and not isinstance(prs, bool) and prs > 0:
                norm["record_score"] = int(prs)
            pcl = st_sub.get("passive_challenge_level")
            if isinstance(pcl, (int, float)) and not isinstance(pcl, bool) and pcl > 0:
                norm["challenge_level"] = int(pcl)

        # 3. Direct flat keys (used by quick-edit & other scenes)
        cap = resolve_char_alias(_clean_str(run_patch.get("captain")), db)
        if cap and _is_valid_member_name(cap):
            norm["captain"] = cap
        cbn = _clean_str(run_patch.get("core_box_name") or run_patch.get("core_box"))
        if cbn:
            norm["core_box_name"] = cbn
        if isinstance(run_patch.get("stars"), (int, float)) and not isinstance(run_patch.get("stars"), bool) and run_patch["stars"] > 0:
            norm["stars"] = int(run_patch["stars"])
        if isinstance(run_patch.get("members"), list) and run_patch["members"]:
            cm = _clean_members(run_patch["members"], db)
            if cm:
                norm["members"] = cm[:5] if run_patch.get("replace_members") else _clean_members(norm["members"] + cm, db)
        if isinstance(run_patch.get("run_protocols"), list) and run_patch["run_protocols"]:
            rp_in = [pn for pn in _dedupe_strs(run_patch["run_protocols"]) if pn in known_protos]
            if rp_in:
                if run_patch.get("replace_run_protocols"):
                    norm["run_protocols"] = rp_in
                    active_pdet = {
                        pn: norm["protocol_details"][pn]
                        for pn in norm["run_protocols"]
                        if pn in norm["protocol_details"]
                    }
                    norm["protocol_effects"] = _parse_protocol_effects(
                        active_pdet, None, norm["run_protocols"]
                    )
                else:
                    norm["run_protocols"] = _dedupe_strs(norm["run_protocols"] + rp_in)
                    norm["protocol_effects"] = _parse_protocol_effects(
                        norm["protocol_details"], norm["protocol_effects"], norm["run_protocols"]
                    )
        ubk = run_patch.get("unlocked_budget_k")
        if isinstance(ubk, (int, float)) and not isinstance(ubk, bool) and ubk > 0:
            if run_patch.get("replace_budget"):
                norm["unlocked_budget_k"] = int(ubk)
            else:
                norm["unlocked_budget_k"] = max(int(norm.get("unlocked_budget_k") or 0), int(ubk))
        if isinstance(run_patch.get("member_stats"), dict):
            for nm, sv in _clean_member_stats(run_patch["member_stats"], db).items():
                norm["member_stats"].setdefault(nm, {}).update(sv)
        if isinstance(run_patch.get("member_train_rates"), dict):
            for rk, rv in run_patch["member_train_rates"].items():
                rn = resolve_char_alias(_clean_str(rk), db)
                ct = _clean_train_rates(rv)
                if rn and ct and _is_valid_member_name(rn):
                    norm["member_train_rates"].setdefault(rn, {}).update(ct)
        cu_in = run_patch.get("card_upgrades")
        if isinstance(cu_in, dict) and isinstance(cu_in.get("max"), (int, float)) and cu_in["max"] > 0:
            norm["card_upgrades"] = {
                "used": int(cu_in.get("used") or 0),
                "max": int(cu_in["max"]),
            }
        if isinstance(run_patch.get("member_talents"), dict):
            for nm, tv in _clean_member_talents(run_patch["member_talents"], db).items():
                norm["member_talents"].setdefault(nm, {}).update(tv)
        # Backfill missing member talents from 4-entry avatar_talents WITHOUT overwriting verified TEAM_BOARD talents
        av_t = run_patch.get("avatar_talents")
        if isinstance(av_t, list) and len(av_t) == 4 and len(norm["members"]) == 4:
            for nm, raw_t in zip(norm["members"], av_t):
                cleaned_t = _clean_talent_dict(raw_t)
                if not cleaned_t:
                    continue
                existing = norm["member_talents"].setdefault(nm, {})
                for tk, tv in cleaned_t.items():
                    if tk not in existing:
                        existing[tk] = tv
        # Persist days_left (direct or from top_bar) & objectives
        dl_raw = run_patch.get("days_left")
        if not isinstance(dl_raw, (int, float)) or isinstance(dl_raw, bool) or dl_raw <= 0:
            tb_in = run_patch.get("top_bar")
            if isinstance(tb_in, dict):
                dl_raw = tb_in.get("days_left")
        if isinstance(dl_raw, (int, float)) and not isinstance(dl_raw, bool) and dl_raw > 0:
            new_dl = int(dl_raw)
            norm["days_left"] = new_dl
            if "day_plan_cache" not in run_patch:
                cur_c = norm.get("day_plan_cache") or {}
                if int(cur_c.get("days_left") or 0) not in (0, new_dl):
                    norm["day_plan_cache"] = {"days_left": new_dl, "streams": [], "scanned_members": []}
        if isinstance(run_patch.get("day_plan_cache"), dict):
            dpc_in = run_patch["day_plan_cache"]
            norm["day_plan_cache"] = {
                "days_left": int(dpc_in.get("days_left") or 0),
                "streams": [copy.deepcopy(x) for x in (dpc_in.get("streams") or []) if isinstance(x, dict) and _clean_str(x.get("title"))],
                "scanned_members": _dedupe_strs(dpc_in.get("scanned_members") or []),
            }
        if "objectives" in run_patch:
            cleaned_objs = _clean_objectives(run_patch.get("objectives"))
            if cleaned_objs:
                norm["objectives"] = cleaned_objs
        if isinstance(run_patch.get("member_styles"), dict):
            bs_names = set(((db or {}).get("battle_styles") or {}).get("all_style_names") or []) if isinstance(db, dict) else set()
            valid_styles = {
                "破招", "格挡", "会心", "闪避",
                "七杀", "破军", "心之渊", "鲨之海", "铁壁", "霸摔", "战豆", "奶豆",
                "砥牙", "武牙", "圣恩", "王道", "不灭之塔", "至高之塔", "大馋麂子",
                "好大哥", "运筹帷幄", "以身入局", "怠惰之罪", "贪婪之罪", "傻子前辈",
                "幸运豹豹", "不灭之纸", "冲锋之骑", "街斗士", "铃音", "电音", "雏之翼", "菲之剑",
            } | bs_names
            for rk, rv in run_patch["member_styles"].items():
                rn = resolve_char_alias(_clean_str(rk), db)
                sv = _clean_str(rv)
                if rn and sv in valid_styles and _is_valid_member_name(rn):
                    norm["member_styles"][rn] = sv
        if isinstance(run_patch.get("owned_cards"), list):
            incoming_oc: list[dict[str, Any]] = []
            for c in run_patch["owned_cards"]:
                if not isinstance(c, dict):
                    continue
                cn = _clean_str(c.get("name"))
                if not cn or (known_cards and cn not in known_cards):
                    continue
                incoming_oc.append(copy.deepcopy(c))
            if run_patch.get("owned_cards_replace"):
                if incoming_oc:
                    norm["owned_cards"] = incoming_oc
            elif incoming_oc:
                # Multi-copy merge: preserve duplicate physical copies of the same card name!
                old_by_name: dict[str, list[dict[str, Any]]] = {}
                for c in (norm.get("owned_cards") or []):
                    cn = _clean_str(c.get("name"))
                    if cn:
                        old_by_name.setdefault(cn, []).append(copy.deepcopy(c))
                new_by_name: dict[str, list[dict[str, Any]]] = {}
                for c in incoming_oc:
                    cn = _clean_str(c.get("name"))
                    if cn:
                        new_by_name.setdefault(cn, []).append(c)
                ordered_names = list(dict.fromkeys(list(old_by_name.keys()) + list(new_by_name.keys())))
                merged_list: list[dict[str, Any]] = []
                for cn in ordered_names:
                    olds = sorted(old_by_name.get(cn, []), key=lambda x: int(x.get("level") or 0), reverse=True)
                    news = sorted(new_by_name.get(cn, []), key=lambda x: int(x.get("level") or 0), reverse=True)
                    k_copies = max(len(olds), len(news))
                    for ci_idx in range(k_copies):
                        has_o = ci_idx < len(olds)
                        has_n = ci_idx < len(news)
                        if has_o and has_n:
                            plv = int(olds[ci_idx].get("level") or 0)
                            nlv = int(news[ci_idx].get("level") or 0)
                            merged_list.append({**olds[ci_idx], **news[ci_idx], "level": max(plv, nlv)})
                        elif has_n:
                            merged_list.append(news[ci_idx])
                        else:
                            merged_list.append(olds[ci_idx])
                norm["owned_cards"] = merged_list
        if isinstance(run_patch.get("resources"), dict):
            norm["resources"].update(copy.deepcopy(run_patch["resources"]))
        if isinstance(run_patch.get("enemy_intel"), dict):
            _deep_merge_dict(norm["enemy_intel"], run_patch["enemy_intel"])
        if isinstance(run_patch.get("onboarding"), dict):
            for k in ONBOARDING_KEYS:
                if run_patch["onboarding"].get(k) is True:
                    norm["onboarding"][k] = True

    if isinstance(state_patch, dict):
        for k in RUN_STATE_KEYS:
            val = _clean_str(state_patch.get(k))
            if val:
                norm["run_state"][k] = val

    changed = norm != before
    run.clear()
    run.update(norm)
    if changed:
        save_current_run(norm)
    return changed
