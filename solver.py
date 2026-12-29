# -*- coding: utf-8 -*-
"""VCS v1.1.4 deterministic local tactical solver (pure stdlib, < 45 ms)."""

from __future__ import annotations

import copy
import itertools
import re
import time
from typing import Any

from corebox_solver import (
    _BLOCKS,
    _match_preset,
    build_board_layout_payload,
    evaluate_cards_on_masks,
    extract_board_and_bag_specs,
    resolve_card_spec,
    solve_core_box,
)
from schedule_solver import solve_schedule_plan
from store import (
    ONBOARDING_KEYS,
    TALENT_KEYS,
    _dedupe_strs,
    _normalize_run,
    compute_active_modifiers,
    compute_team_talents,
    evaluate_protocol_at,
    extract_modifiers_from_text,
    get_stream_max_people,
    parse_card_tooltip_to_dsl,
    resolve_char_alias,
)

# 20-tier passive thresholds for 意志 (Will)
WILL_THRESHOLDS: tuple[int, ...] = (
    0, 30, 60, 90, 150, 210, 240, 270, 390, 450,
    540, 630, 720, 900, 1100, 1300, 1550, 1800, 2400, 3000,
)

# Counter cycle: 破招 > 格挡 > 会心 > 闪避 > 破招
COUNTER_BEATS: dict[str, str] = {
    "破招": "格挡",
    "格挡": "会心",
    "会心": "闪避",
    "闪避": "破招",
}
COUNTERED_BY: dict[str, str] = {v: k for k, v in COUNTER_BEATS.items()}

STYLE_TO_ATTR: dict[str, str] = {
    "七杀": "破招",
    "破军": "闪避",
    "心之渊": "格挡",
    "鲨之海": "破招",
    "铃音": "格挡",
    "电音": "闪避",
    "雏之翼": "会心",
    "菲之剑": "破招",
    "砥牙": "承伤",
    "武牙": "破招",
}

_ATTR_WORDS = ("破招", "格挡", "会心", "闪避", "辐射")
_ONBOARDING_LABELS = (
    ("team", "参赛队伍"),
    ("record", "参赛记录"),
    ("relay", "中继空间"),
    ("protocol", "协议"),
)

# Locked 4-input CoreBox plan cache: prevents mid-drag relayout jitter
_LOCKED_COREBOX_CACHE: dict[str, Any] = {"key": None, "result": None}


def _d(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _l(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _s(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _i(v: Any, default: int = 0) -> int:
    if isinstance(v, bool) or v is None:
        return default
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(round(v))
    if isinstance(v, str):
        m = re.search(r"-?\d+", v.replace(",", ""))
        if m:
            return int(m.group(0))
    return default


def _short(name: str) -> str:
    for full, short in (
        ("七海Nana7mi", "七海"),
        ("雪糕cheese", "雪糕"),
        ("东爱璃Lovely", "东爱璃"),
        ("宣小纸不怕火", "宣小纸"),
        ("白神遥Haruka", "白神遥"),
        ("恬豆发芽了", "恬豆"),
        ("伊万酱哒油", "伊万"),
    ):
        if name == full:
            return short
    return name


def _norm_attr(raw: Any) -> str:
    txt = _s(raw)
    for kw in _ATTR_WORDS:
        if kw in txt:
            return kw
    return ""


def _card_attr(name: str, explicit_attr: Any, gamedata: dict[str, Any]) -> str:
    a = _norm_attr(explicit_attr)
    if a:
        return a
    entry = _d(_d(gamedata.get("cards")).get(name))
    return _norm_attr(entry.get("attr"))


def _preferred_attrs(box_name: str, gamedata: dict[str, Any]) -> list[str]:
    boxes = _d(gamedata.get("core_boxes"))
    clean = box_name.strip().strip("《》")
    for k, v in boxes.items():
        if k and (k in clean or clean in k):
            prefs = _l(_d(v).get("preferred_attrs"))
            return [str(p) for p in prefs if p]
    if "三角进攻" in clean:
        return ["会心", "闪避"]
    if "村好剑" in clean:
        return ["破招"]
    return []


def _parse_star_target(ss: dict[str, Any], run: dict[str, Any]) -> int:
    for src in (_l(ss.get("objectives")), _l(run.get("objectives"))):
        for it in src:
            od = _d(it)
            if od.get("done"):
                continue
            m = re.search(r"总星数达到\s*(\d+)", _s(od.get("text")))
            if m:
                return int(m.group(1))
    return 0


def _parse_trait_target(ss: dict[str, Any], run: dict[str, Any]) -> int:
    for src in (_l(ss.get("objectives")), _l(run.get("objectives"))):
        for it in src:
            od = _d(it)
            if od.get("done"):
                continue
            m = re.search(r"激活\s*(\d+)\s*条心得卡特性", _s(od.get("text")))
            if m:
                return int(m.group(1))
    return 0


def _relay_inherit_cost(card_name: str, db: dict[str, Any]) -> int:
    cards_db = _d(db.get("cards"))
    ce = _d(cards_db.get(card_name))
    if _i(ce.get("inherit_cost")) > 0:
        return _i(ce.get("inherit_cost"))
    rr = _d(_d(db.get("trophies")).get("relay_rules"))
    cmap = _d(rr.get("inherit_cost_by_quality"))
    qual = _s(ce.get("quality")) or "绿"
    return _i(cmap.get(qual), {"绿": 2000, "蓝": 6000, "紫": 12000, "金": 25000, "SSR": 25000}.get(qual, 2000))


def _relay_card_cost(card: dict[str, Any], db: dict[str, Any]) -> int:
    printed = _i(card.get("cost") or card.get("inherit_cost"))
    if printed > 0:
        return printed
    return _relay_inherit_cost(_s(card.get("name")), db)


def _relay_knapsack(cards: list[dict[str, Any]], budget: int, db: dict[str, Any]) -> list[tuple[str, int, int]]:
    """Select max-value subset of relay cards fitting within record_score budget."""
    items: list[tuple[str, int, int]] = []  # (name, cost, value)
    cards_db = _d(db.get("cards"))
    for c in cards:
        nm = _s(c.get("name"))
        if not nm or nm.upper() == "NONE":
            continue
        cost = _relay_card_cost(c, db)
        ce = _d(cards_db.get(nm))
        rar = _i(ce.get("rarity"), 1)
        lv = max(1, _i(c.get("level"), 1))
        val = rar * 100 + lv * 12 + (25 if ce.get("has_trait") else 0)
        items.append((nm, cost, val))
    if budget <= 0 or not items:
        return items
    best_val = -1
    best_sub: list[tuple[str, int, int]] = []
    n_it = min(len(items), 12)
    for mask in range(1, 1 << n_it):
        sc = sv = 0
        for i in range(n_it):
            if mask & (1 << i):
                sc += items[i][1]
                sv += items[i][2]
        if sc <= budget and sv > best_val:
            best_val = sv
            best_sub = [items[i] for i in range(n_it) if mask & (1 << i)]
    return best_sub


def _enemy_counter_attr(run: dict[str, Any]) -> str:
    note = _s(run.get("intel_note")) or _s(_d(run.get("run_state")).get("intel_note"))
    m = re.search(r"克制(破招|格挡|会心|闪避)", note)
    if m:
        return m.group(1)
    ef = _s(_d(run.get("enemy_intel")).get("first_strategy"))
    return COUNTERED_BY.get(ef, "")


def _bulk_discount(n_items: int, enabled: bool) -> float:
    if not enabled or n_items < 2:
        return 1.0
    if n_items >= 5:
        return 0.80
    if n_items == 4:
        return 0.85
    if n_items == 3:
        return 0.90
    return 0.95


def _ranked_members_and_sense_for_eval(run: dict[str, Any], db: dict[str, Any]) -> tuple[list[tuple[str, int, int, int]], int]:
    members = [_s(m) for m in _l(run.get("members")) if _s(m)]
    mstats = _d(run.get("member_stats"))
    chars_db = _d(db.get("characters"))
    rows: list[tuple[str, int, int, int]] = []
    for nm in members:
        st = _d(mstats.get(nm))
        bs = _d(_d(chars_db.get(nm)).get("base_stats"))
        rows.append((nm, _i(st.get("will") or bs.get("will") or 220), _i(st.get("logic") or bs.get("logic") or 180), _i(st.get("sense") or bs.get("sense") or 150)))
    rows.sort(key=lambda t: (t[1] + t[2]), reverse=True)
    return rows, sum(t[3] for t in rows)


def _auto_specs_from_state(cb_state: dict[str, Any], run: dict[str, Any], db: dict[str, Any]) -> list[dict[str, Any]]:
    return extract_board_and_bag_specs(cb_state, run, db, exclude_in_cart=True)


def _onboarding_status(current_run: dict[str, Any], just_done: str = "") -> str:
    return ""


def _member_talents(name: str, current_run: dict[str, Any], gamedata: dict[str, Any]) -> dict[str, int]:
    mt = _d(current_run.get("member_talents"))
    if isinstance(mt.get(name), dict) and mt[name]:
        return {k: _i(mt[name].get(k)) for k in TALENT_KEYS}
    ch = _d(_d(gamedata.get("characters")).get(name))
    tal = _d(ch.get("talents"))
    if tal:
        return {k: _i(tal.get(k)) for k in TALENT_KEYS}
    return {}


def _format_talents(t: dict[str, int]) -> str:
    if not t:
        return ""
    return "".join(f"{k}{_i(t.get(k))}" for k in TALENT_KEYS)


def _parse_req_need(v: Any) -> int:
    """Parse stream requirement threshold from int/float or 'cur/need' string."""
    if isinstance(v, str) and "/" in v:
        parts = v.split("/")
        return max(0, _i(parts[-1]))
    return max(0, _i(v))


def _best_stream_combo(
    reqs: dict[str, Any],
    members: list[str],
    max_people: int,
    current_run: dict[str, Any],
    gamedata: dict[str, Any],
    avoid_names: set[str] | None = None,
) -> tuple[list[str], dict[str, int]]:
    pool = [m for m in members if m and (not avoid_names or m not in avoid_names)]
    if not pool:
        pool = list(members)
    if not pool:
        return [], {k: _parse_req_need(v) for k, v in reqs.items() if _parse_req_need(v) > 0}
    cap = max(1, min(max_people, len(pool)))
    clean_reqs = {k: _parse_req_need(v) for k, v in reqs.items() if k in TALENT_KEYS and _parse_req_need(v) > 0}
    if not clean_reqs:
        return pool[:cap], {}

    best_combo: list[str] = pool[:1]
    best_def: dict[str, int] = dict(clean_reqs)
    best_score = (-10**9, 0)
    for size in range(1, cap + 1):
        for combo in itertools.combinations(pool, size):
            totals = {k: 0 for k in TALENT_KEYS}
            for m in combo:
                mt = _member_talents(m, current_run, gamedata)
                for k in TALENT_KEYS:
                    totals[k] += mt.get(k, 0)
            deficit = {k: need - totals[k] for k, need in clean_reqs.items() if totals[k] < need}
            def_sum = sum(deficit.values())
            met_bonus = 1000 if not deficit else 0
            # Prefer meeting reqs with minimal people, then higher total matching talent
            surplus = sum(totals[k] for k in clean_reqs)
            sc = (met_bonus - def_sum * 100 - size * 5, surplus)
            if sc > best_score:
                best_score = sc
                best_combo = list(combo)
                best_def = deficit
    return best_combo, best_def


def _out(
    scene: str,
    title: str,
    lines: list[str],
    t0: float,
    *,
    grid_lines: list[str] | None = None,
    board_layout: dict[str, Any] | None = None,
    core_box_meta: dict[str, Any] | None = None,
    run_patch: dict[str, Any] | None = None,
    state_patch: dict[str, Any] | None = None,
    skip: bool = False,
) -> dict[str, Any]:
    return {
        "scene": scene,
        "title": title,
        "lines": [ln for ln in lines if ln],
        "grid_lines": list(grid_lines or []),
        "board_layout": dict(board_layout) if isinstance(board_layout, dict) and board_layout else None,
        "core_box_meta": dict(core_box_meta or {}),
        "run_patch": dict(run_patch or {}),
        "state_patch": dict(state_patch or {}),
        "skip": skip,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _preview_run(run: dict[str, Any], run_patch: dict[str, Any] | None, db: dict[str, Any]) -> dict[str, Any]:
    """In-memory preview of current_run after applying run_patch (no disk write)."""
    eff = _normalize_run(copy.deepcopy(run), db)
    if not isinstance(run_patch, dict):
        return eff
    tb = run_patch.get("team_board")
    if isinstance(tb, dict):
        eff["onboarding"]["team"] = True
        cap = resolve_char_alias(_s(tb.get("captain")), db)
        if cap:
            eff["captain"] = cap
        cb = _d(tb.get("captain_buff"))
        if _s(cb.get("name")):
            eff["captain_buff"]["name"] = _s(cb.get("name"))
        if _s(cb.get("effect")):
            eff["captain_buff"]["effect"] = _s(cb.get("effect"))
        mems = []
        for m in _l(tb.get("members")):
            if isinstance(m, dict):
                nm = resolve_char_alias(_s(m.get("name")), db)
                if nm:
                    mems.append(nm)
                    if isinstance(m.get("talents"), dict) and m["talents"]:
                        eff["member_talents"].setdefault(nm, {}).update(m["talents"])
                    st = {k: _i(m[k]) for k in ("will", "logic", "sense", "stress") if m.get(k) is not None}
                    if st:
                        eff["member_stats"].setdefault(nm, {}).update(st)
            elif isinstance(m, str) and m.strip():
                mems.append(resolve_char_alias(m, db))
        if mems:
            eff["members"] = mems
        if isinstance(tb.get("team_talents"), dict) and len(tb["team_talents"]) == 4:
            eff["team_talents"] = dict(tb["team_talents"])
        if _i(tb.get("passive_record_score")) > 0:
            eff["record_score"] = _i(tb["passive_record_score"])
        if _i(tb.get("passive_challenge_level")) > 0:
            eff["challenge_level"] = _i(tb["passive_challenge_level"])
    sub = run_patch.get("team_board_subtab")
    if isinstance(sub, dict):
        tab = _s(sub.get("tab")).lower()
        if tab == "protocol":
            eff["onboarding"]["protocol"] = True
            pnames = []
            for p in _l(sub.get("protocols")):
                pd = _d(p)
                pn = _s(pd.get("name"))
                if pn and pn.upper() != "NONE":
                    pnames.append(pn)
                    eff["protocol_details"][pn] = {
                        "level": _i(pd.get("level")), "stars": _i(pd.get("stars")),
                        "rarity": _s(pd.get("rarity")), "effect": _s(pd.get("effect")),
                    }
            if pnames:
                eff["run_protocols"] = _dedupe_strs(pnames)
        elif tab == "relay":
            eff["onboarding"]["relay"] = True
            eff["relay_cards"] = [dict(c) for c in _l(sub.get("cards")) if isinstance(c, dict) and _s(c.get("name"))]
        elif tab == "record":
            eff["onboarding"]["record"] = True
            if _i(sub.get("record_score")) > 0:
                eff["record_score"] = _i(sub["record_score"])
            if isinstance(sub.get("record_modifiers"), dict) and sub["record_modifiers"]:
                eff["record_modifiers"] = copy.deepcopy(sub["record_modifiers"])
        elif tab == "level":
            if _i(sub.get("challenge_level")) > 0:
                eff["challenge_level"] = _i(sub["challenge_level"])
        if _i(sub.get("passive_record_score")) > 0:
            eff["record_score"] = _i(sub["passive_record_score"])
        if _i(sub.get("passive_challenge_level")) > 0:
            eff["challenge_level"] = _i(sub["passive_challenge_level"])
    if _i(run_patch.get("record_score")) > 0:
        eff["record_score"] = _i(run_patch["record_score"])
    if _i(run_patch.get("challenge_level")) > 0:
        eff["challenge_level"] = _i(run_patch["challenge_level"])
    if isinstance(run_patch.get("run_protocols"), list) and run_patch["run_protocols"]:
        eff["run_protocols"] = _dedupe_strs(run_patch["run_protocols"]) if run_patch.get("replace_run_protocols") else _dedupe_strs(list(eff.get("run_protocols") or []) + list(run_patch["run_protocols"]))
    return eff


def _build_run_dossier_lines(eff_run: dict[str, Any], db: dict[str, Any]) -> list[str]:
    """Unified 6-line Run Dossier covering all 7 synchronized items."""
    lines: list[str] = []
    # 1) 参赛队伍
    mems = [_s(m) for m in _l(eff_run.get("members")) if _s(m)]
    cap = resolve_char_alias(_s(eff_run.get("captain")), db)
    cb_name = _s(_d(eff_run.get("captain_buff")).get("name"))
    if mems:
        t_str = compute_team_talents(mems, db, _d(eff_run.get("member_talents")), _d(eff_run.get("team_talents")))
        cap_tag = f"★{_short(cap)}" + (f"·{cb_name}" if cb_name else "") if cap else "队长待定"
        roster_str = "/".join(_short(n) for n in mems[:4])
        lines.append(f"【参赛队伍】{len(mems)}人({cap_tag}) {roster_str}" + (f" | {t_str}" if t_str else ""))
    else:
        lines.append("【参赛队伍】待同步 → 点底栏【参赛队伍】")

    # 2) 参赛记录 & 加成
    ob = _d(eff_run.get("onboarding"))
    rs = _i(eff_run.get("record_score"))
    rm = _d(eff_run.get("record_modifiers"))
    if ob.get("record"):
        mod_txt = _format_mods_brief(rm) if rm else "无额外增减 ✓"
        lines.append(f"【参赛记录】评分 {rs or '?'} | 加成: {mod_txt}")
    else:
        lines.append(f"【参赛记录】评分 {rs or '待扫'} (点底栏【参赛记录】同步信念加成)")

    # 3) 中继空间心得卡
    rc = [c for c in _l(eff_run.get("relay_cards")) if isinstance(c, dict) and _s(c.get("name"))]
    if ob.get("relay"):
        if rc:
            c_tags = [f"{_s(c['name'])}(Lv.{_i(c['level'])})" if _i(c.get("level")) > 0 else _s(c["name"]) for c in rc[:5]]
            lines.append(f"【中继心得】已选{len(rc)}张: " + "、".join(c_tags))
        else:
            lines.append("【中继心得】未带初始心得卡(0张) ✓")
    else:
        lines.append("【中继心得】待同步 → 点底栏【中继空间】")

    # 4) 挑战等级
    clv = _i(eff_run.get("challenge_level"))
    lines.append(f"【挑战等级】LV.{clv}" if clv > 0 else "【挑战等级】待同步 → 点底栏【挑战等级】")

    # 5) 本局协议
    pdet = _d(eff_run.get("protocol_details"))
    rprotos = _dedupe_strs(_l(eff_run.get("run_protocols")))
    if rprotos:
        p_tags = []
        for pn in rprotos[:4]:
            pd = _d(pdet.get(pn))
            ev = evaluate_protocol_at(pn, level=_i(pd.get("level")), stars=_i(pd.get("stars")), db=db)
            if ev["found"]:
                br = _format_mods_brief(ev["active_modifiers"])
                p_tags.append(f"{pn} LV.{ev['level']}" + (f"({br})" if br else ""))
            else:
                p_tags.append(pn)
        lines.append("【本局协议】" + "；".join(p_tags))
    elif ob.get("protocol"):
        lines.append("【本局协议】未选附加协议(0) ✓")
    else:
        lines.append("【本局协议】待同步 → 点底栏【协议】")

    # 6) 默认携带协议
    def_protos = _dedupe_strs(_l(db.get("equipped_protocol_skills")))
    max_p = get_stream_max_people(eff_run, db)
    if def_protos:
        d_tags = []
        for dn in def_protos[:4]:
            ev = evaluate_protocol_at(dn, db=db)
            if ev["found"]:
                br = _format_mods_brief(ev["active_modifiers"])
                lv_s = f" LV.{ev['level']}" if _i(_d(_d(db.get("protocols")).get(dn)).get("user_level")) > 0 else ""
                d_tags.append(f"{dn}{lv_s}" + (f"({br})" if br else ""))
            else:
                d_tags.append(dn)
        lines.append(f"【默认协议】" + "；".join(d_tags) + f" ➔ 总同播上限 {max_p} 人")
    else:
        lines.append(f"【默认协议】未录入(到大厅【可装备协议技能】停半秒自动记) | 同播上限 {max_p} 人")
    return lines


def _estimate_unlock_k_from_run(run: dict[str, Any], db: dict[str, Any], box_name: str) -> int:
    """Return total extra unlockable cells above preset init_unlocked."""
    ubk = _i(run.get("unlocked_budget_k"))
    if ubk > 0:
        return ubk
    _, init_unlocked, _, _, _ = _match_preset(box_name, db, "pve")
    mstats = _d(run.get("member_stats"))
    team_sense = sum(_i(_d(v).get("sense")) for v in mstats.values())
    but = _d(_d(db.get("cultivation_rules")).get("board_unlock_tables"))
    tbl_key = "cunhaojian_pve" if "村好剑" in (box_name or "") else "standard_pve"
    raw_tbl = _l(but.get(tbl_key))
    total_slots = init_unlocked.bit_count()
    for pair in raw_tbl:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2 and team_sense >= _i(pair[1]):
            total_slots = max(total_slots, _i(pair[0]))
    return max(2, total_slots - init_unlocked.bit_count())


# ---------------------------------------------------------------------------
# Auto-harvest new factual info into gamedata.json
# ---------------------------------------------------------------------------

def auto_harvest_gamedata(screen_state: dict[str, Any], gamedata: dict[str, Any]) -> dict[str, Any]:
    """Extract verified new facts (buffs, talents, protocols, cards) to merge into gamedata."""
    if not isinstance(screen_state, dict):
        return {}
    patch: dict[str, Any] = {}
    scene = _s(screen_state.get("scene"))
    chars_db = _d(gamedata.get("characters"))

    if scene == "TEAM_BOARD":
        tb = _d(screen_state.get("team_board"))
        cap = resolve_char_alias(_s(tb.get("captain")), gamedata)
        cb = _d(tb.get("captain_buff"))
        if cap and cb.get("name") and cap in chars_db:
            bn = _s(cb.get("name"))
            be = _s(cb.get("effect"))
            m_lv = re.search(r"Lv\.?\s*(\d+)", bn, re.I)
            if m_lv and be:
                mods = extract_modifiers_from_text(be)
                lvl_obj: dict[str, Any] = {"effect": be}
                if mods:
                    lvl_obj["modifiers"] = mods
                patch.setdefault("characters", {}).setdefault(cap, {}).setdefault(
                    "captain_buff_levels", {}
                )[m_lv.group(1)] = lvl_obj

    elif scene == "PROTOCOL_WAREHOUSE":
        pw = _d(screen_state.get("protocol_warehouse"))
        protos_db = _d(gamedata.get("protocols"))
        for p in _l(pw.get("protocols")):
            pd = _d(p)
            pn = _s(pd.get("name"))
            lv = _i(pd.get("level"))
            st = _i(pd.get("stars"))
            if not pn or pn in ("NONE", "null"):
                continue
            entry: dict[str, Any] = {"owned": True}
            if lv > 0:
                entry["user_level"] = lv
                entry["level"] = lv
            if 1 <= st <= 5:
                entry["user_stars"] = st
                entry["stars"] = st
                cbs = _l(_d(protos_db.get(pn)).get("cost_by_star"))
                if len(cbs) >= st:
                    entry["cost"] = int(cbs[st - 1])
            # Only harvest freeform text if protocol is NOT already in official 41-protocol table
            if pn not in protos_db:
                ms = _s(pd.get("main_skill"))
                subs = [str(x).strip() for x in _l(pd.get("sub_skills")) if str(x).strip()]
                if _s(pd.get("rarity")):
                    entry["rarity"] = _s(pd.get("rarity"))
                if _i(pd.get("cost")) > 0:
                    entry["cost"] = _i(pd.get("cost"))
                if ms:
                    entry["main_skill"] = ms
                if subs:
                    entry["sub_skills"] = subs
            patch.setdefault("protocols", {})[pn] = entry

    elif scene == "PROTOCOL_EQUIP":
        pe = _d(screen_state.get("protocol_equip"))
        protos_db = _d(gamedata.get("protocols"))
        all_cards = [c for c in _l(pe.get("cards")) if isinstance(c, dict) and _s(c.get("name"))]
        eq_cards = [c for c in all_cards if c.get("equipped")]
        eq_names: list[str] = [_s(c["name"]) for c in eq_cards if _s(c["name"]) in protos_db]
        uneq_names: list[str] = [
            _s(c["name"]) for c in all_cards
            if not c.get("equipped") and _s(c["name"]) in protos_db
        ]
        eq_sum = sum(_i(c.get("cost")) for c in eq_cards if _s(c["name"]) in protos_db)
        used_cap = _i(pe.get("used_cap"))
        dp = _d(pe.get("detail_protocol"))
        dp_name = _s(dp.get("name"))
        if dp_name and dp_name in protos_db:
            p_entry: dict[str, Any] = {}
            if _i(dp.get("level")) > 0:
                p_entry["user_level"] = _i(dp["level"])
            if _i(dp.get("cost")) > 0:
                p_entry["cost"] = _i(dp["cost"])
            if p_entry:
                patch.setdefault("protocols", {})[dp_name] = p_entry
            if dp.get("equipped"):
                if dp_name not in eq_names:
                    eq_names.append(dp_name)
                    eq_sum += _i(dp.get("cost"))
                uneq_names = [x for x in uneq_names if x != dp_name]
            elif "equipped" in dp and dp.get("equipped") is False:
                if dp_name not in uneq_names:
                    uneq_names.append(dp_name)
                eq_names = [x for x in eq_names if x != dp_name]
        eq_names = _dedupe_strs(eq_names)
        uneq_names = _dedupe_strs(uneq_names)
        if eq_names:
            patch["equipped_protocol_skills"] = eq_names
            patch["equipped_protocol_replace"] = bool(used_cap > 0 and eq_sum == used_cap and len(eq_cards) > 0)
        if uneq_names:
            patch["unequipped_protocol_skills"] = uneq_names

    elif scene == "TEAM_BOARD_SUBTAB":
        sub = _d(screen_state.get("team_board_subtab"))
        if _s(sub.get("tab")).lower() == "protocol":
            for p in _l(sub.get("protocols")):
                pd = _d(p)
                pn = _s(pd.get("name"))
                eff = _s(pd.get("effect"))
                if pn and pn not in ("NONE", "null") and eff:
                    entry: dict[str, Any] = {"main_skill": eff}
                    if _s(pd.get("rarity")):
                        entry["rarity"] = _s(pd.get("rarity"))
                    patch.setdefault("protocols", {})[pn] = entry

    # Auto-harvest hovered card tooltip (DETAILED INFO / 升级效果预览) into declarative DSL
    tt = _d(screen_state.get("hovered_tooltip"))
    tt_lines = [str(x).strip() for x in _l(tt.get("lines")) if str(x).strip()]
    if tt_lines:
        cname, cdsl = parse_card_tooltip_to_dsl(
            tt_lines,
            level=_i(tt.get("level"), 1),
            fallback_name=_s(tt.get("name")),
            fallback_attr=_s(tt.get("attr")),
        )
        if cname and cdsl:
            patch.setdefault("cards", {})[cname] = cdsl

    # Auto-harvest card artwork fingerprints (from right bag, shop shelf & card upgrade grid)
    known_cards_db = _d(gamedata.get("cards"))
    existing_icons = _d(gamedata.get("card_icons"))
    for src_list in (
        _l(_d(screen_state.get("core_box")).get("bag_cards")),
        _l(_d(screen_state.get("shop")).get("bag_cards")),
        _l(_d(screen_state.get("shop")).get("items")),
        _l(_d(screen_state.get("card_upgrade")).get("cards")),
    ):
        for raw_c in src_list:
            if not isinstance(raw_c, dict):
                continue
            cn = _s(raw_c.get("name"))
            hx = _s(raw_c.get("icon_code")).lower()
            if cn and cn in known_cards_db and len(hx) >= 60 and cn not in existing_icons:
                patch.setdefault("card_icons", {})[cn] = hx

    return patch


def _collect_full_inventory(
    cb_state: dict[str, Any],
    run: dict[str, Any],
    db: dict[str, Any],
    is_shop: bool = False,
) -> dict[str, Any]:
    """Build multi-copy card inventory union, monotonic unlock budget & completeness check."""
    box_name = _s(cb_state.get("core_box_name") or run.get("core_box_name")) or "三角进攻"
    _, init_unlocked, _, _, max_slots = _match_preset(box_name, db, "pve")
    board_unlocked = _i(cb_state.get("board_unlocked_cells"))
    board_spent_k = max(0, board_unlocked - init_unlocked.bit_count()) if board_unlocked > 0 else 0
    ui_k = _i(cb_state.get("unlockable_k"))
    k_sense = _estimate_unlock_k_from_run(run, db, box_name)
    prev_k = _i(run.get("unlocked_budget_k"))
    total_k = max(k_sense, ui_k + board_spent_k, prev_k)

    known_cards_db = _d(db.get("cards"))

    def _valid_cn(raw_c: Any) -> tuple[str, str, int]:
        if not isinstance(raw_c, dict):
            return "", "", 0
        cn = _s(raw_c.get("name"))
        if not cn or (known_cards_db and cn not in known_cards_db):
            return "", "", 0
        lv = max(1, _i(raw_c.get("level") or 1))
        attr = _s(raw_c.get("attr")) or _s(_d(known_cards_db.get(cn)).get("attr"))
        return cn, attr, lv

    # Group visible physical copies: bag (excluding cart) + max(board_matched, left_trait_summary)
    etc_list = _l(cb_state.get("equipped_trait_cards")) if not is_shop else []
    etc_names = {str(c.get("name")) for c in etc_list if isinstance(c, dict) and c.get("name")}
    vis_bag_by: dict[str, list[tuple[str, int]]] = {}
    unplaced_cnt = 0
    for raw_c in _l(cb_state.get("bag_cards")):
        if not isinstance(raw_c, dict) or raw_c.get("in_cart"):
            continue
        cn, attr, lv = _valid_cn(raw_c)
        if not cn or cn in etc_names:
            continue
        vis_bag_by.setdefault(cn, []).append((attr, lv))
        unplaced_cnt += 1

    vis_board_by: dict[str, list[tuple[str, int]]] = {}
    for raw_c in _l(cb_state.get("board_matched_cards")):
        cn, attr, lv = _valid_cn(raw_c)
        if cn:
            vis_board_by.setdefault(cn, []).append((attr, lv))

    vis_etc_by: dict[str, list[tuple[str, int]]] = {}
    for raw_c in etc_list:
        cn, attr, lv = _valid_cn(raw_c)
        if cn:
            vis_etc_by.setdefault(cn, []).append((attr, lv))

    # Group persistent memory copies: owned_cards (plus relay_cards for names absent in owned_cards)
    mem_owned_by: dict[str, list[tuple[str, int]]] = {}
    for raw_c in _l(run.get("owned_cards")):
        cn, attr, lv = _valid_cn(raw_c)
        if cn:
            mem_owned_by.setdefault(cn, []).append((attr, lv))

    mem_relay_by: dict[str, list[tuple[str, int]]] = {}
    for raw_c in _l(run.get("relay_cards")):
        cn, attr, lv = _valid_cn(raw_c)
        if cn and cn not in mem_owned_by:
            mem_relay_by.setdefault(cn, []).append((attr, lv))

    all_names = list(dict.fromkeys(
        list(vis_bag_by.keys()) + list(vis_board_by.keys()) + list(vis_etc_by.keys())
        + list(mem_owned_by.keys()) + list(mem_relay_by.keys())
    ))

    merged_bag: list[dict[str, Any]] = []
    for cn in all_names:
        vb = vis_bag_by.get(cn, [])
        vo_board = vis_board_by.get(cn, [])
        vo_etc = vis_etc_by.get(cn, [])
        vo_onboard = vo_board if len(vo_board) >= len(vo_etc) else vo_etc
        vis_cnt = len(vb) + len(vo_onboard)

        mem_copies = mem_owned_by.get(cn) if cn in mem_owned_by else mem_relay_by.get(cn, [])
        mem_cnt = len(mem_copies)
        final_cnt = max(vis_cnt, mem_cnt)

        # Preserve highest known levels across all copies of this card name
        known_lvs = sorted(
            [lv for _a, lv in (mem_copies + vb + vo_onboard) if lv > 1],
            reverse=True,
        )
        attr = (
            next((a for a, _l_v in (vb + vo_onboard + mem_copies) if a), "")
            or _s(_d(known_cards_db.get(cn)).get("attr"))
        )
        for ci_i in range(final_cnt):
            lv_i = known_lvs[ci_i] if ci_i < len(known_lvs) else 1
            merged_bag.append({
                "name": cn,
                "attr": attr,
                "level": lv_i,
                "cid": f"{cn}#{ci_i + 1}",
            })

    board_total = _i(cb_state.get("board_total_cards"))
    board_unk = _i(cb_state.get("board_unknown_count"))
    if board_total > 0 and board_unk == 0 and len(merged_bag) >= (unplaced_cnt + board_total):
        missing_cards = 0
    elif board_total > 0 and len(merged_bag) < (unplaced_cnt + board_total):
        missing_cards = max(0, (unplaced_cnt + board_total) - len(merged_bag))
    else:
        missing_cards = max(0, board_unk)

    board_fighters = _i(cb_state.get("board_fighters"))
    eff_run = run
    if not _l(run.get("members")) and board_fighters > 0:
        eff_run = dict(run)
        n_f = max(max_slots, board_fighters)
        eff_run["members"] = [f"主力{i + 1}" for i in range(n_f)]

    return {
        "box_name": box_name,
        "total_k": total_k,
        "merged_bag": merged_bag,
        "missing_cards": missing_cards,
        "unplaced_cnt": unplaced_cnt,
        "board_total": board_total,
        "board_fighters": board_fighters,
        "board_unlocked": board_unlocked,
        "board_spent_k": board_spent_k,
        "eff_run": eff_run,
    }


# ---------------------------------------------------------------------------
# Scene handlers
# ---------------------------------------------------------------------------

def _solve_team_board(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    tb = _d(ss.get("team_board"))
    raw_members = _l(tb.get("members"))
    cap = resolve_char_alias(_s(tb.get("captain")), db)
    names: list[str] = []
    stats_map: dict[str, dict[str, int]] = {}
    tal_map: dict[str, dict[str, int]] = {}
    for idx, m in enumerate(raw_members):
        if isinstance(m, dict):
            nm = resolve_char_alias(_s(m.get("name")), db) or f"队员{idx + 1}"
            names.append(nm)
            st = {k: _i(m.get(k)) for k in ("will", "logic", "sense", "stress") if m.get(k) is not None}
            if st:
                stats_map[nm] = st
            mt = {k: _i(m["talents"].get(k)) for k in TALENT_KEYS} if isinstance(m.get("talents"), dict) and m["talents"] else {}
            if mt:
                tal_map[nm] = mt
            if m.get("is_captain") and not cap:
                cap = nm
        elif isinstance(m, str) and m.strip():
            names.append(resolve_char_alias(m, db))

    if not cap and names:
        cap = names[0]
    tt = _d(tb.get("team_talents"))
    tt_clean = {k: _i(tt.get(k)) for k in TALENT_KEYS} if len(tt) == 4 else {}
    t_str = compute_team_talents(names, db, tal_map, tt_clean) or "才艺待识别"
    roster_str = "/".join(_short(n) for n in names[:4]) if names else "未识别"
    cb = _d(tb.get("captain_buff"))
    bn = _s(cb.get("name"))
    be = _s(cb.get("effect"))

    # Weakest team stat check
    gap_line = ""
    if stats_map:
        sums = {k: sum(v.get(k, 0) for v in stats_map.values()) for k in ("will", "logic", "sense")}
        if any(sums.values()):
            lbl = {"will": "意志", "logic": "逻辑", "sense": "感知"}
            weak = min(sums, key=lambda k: sums[k])
            gap_line = f"属性总览: 意志{sums['will']} / 逻辑{sums['logic']} / 感知{sums['sense']} (偏弱:{lbl[weak]})"

    run_patch = {
        "team_board": {
            "captain": cap,
            "captain_buff": {"name": bn, "effect": be},
            "members": raw_members,
            "team_talents": tt_clean,
            "passive_record_score": tb.get("passive_record_score"),
            "passive_challenge_level": tb.get("passive_challenge_level"),
        }
    }
    state_patch = {
        "leader_skills": f"★{_short(cap)} | {bn}" if (cap and bn) else (f"★{_short(cap)}" if cap else ""),
        "roster_talent": t_str if t_str != "才艺待识别" else roster_str,
    }
    eff_run = _preview_run(run, run_patch, db)
    dossier = _build_run_dossier_lines(eff_run, db)
    if gap_line:
        dossier.append(gap_line)
    return _out("TEAM_BOARD", "参赛队伍 · 建档", dossier, t0, run_patch=run_patch, state_patch=state_patch)


def _tooltip_db_confirm_line(ss: dict[str, Any], db: dict[str, Any]) -> str:
    tt = _d(ss.get("hovered_tooltip"))
    nm = _s(tt.get("name"))
    if not nm:
        return ""
    ce = _d(_d(db.get("cards")).get(nm))
    if not ce:
        return ""
    attr = _s(ce.get("attr")) or "?"
    qual = _s(ce.get("quality")) or "?"
    cap = _i(ce.get("star_cap"), 20)
    return f"【图鉴已收录 ✓】{nm} ({attr}·{qual}·上限{cap}★)"


def _fmt_pct(val: Any) -> str:
    pct = round(float(val) * 100.0, 1)
    return f"{int(pct):+d}%" if pct.is_integer() else f"{pct:+.1f}%"


def _format_mods_brief(mods: dict[str, Any]) -> str:
    tags: list[str] = []
    if mods.get("stream_cap_bonus"):
        tags.append(f"同播+{mods['stream_cap_bonus']}")
    if mods.get("daily_stress_heal"):
        tags.append(f"每日降压{mods['daily_stress_heal']}")
    if mods.get("init_pt"):
        tags.append(f"初始{mods['init_pt']:+d}PT")
    if mods.get("init_fans"):
        tags.append(f"初始粉{mods['init_fans']:+d}")
    for ak, az in (("init_will", "意志"), ("init_logic", "逻辑"), ("init_sense", "感知")):
        if mods.get(ak):
            tags.append(f"初始{az}{mods[ak]:+d}")
    for pk, pz in (("fans_growth_pct", "粉丝成长"), ("pt_growth_pct", "积分成长"), ("will_growth_pct", "意志成长"), ("logic_growth_pct", "逻辑成长"), ("sense_growth_pct", "感知成长")):
        if mods.get(pk):
            tags.append(f"{pz}{_fmt_pct(mods[pk])}")
    if mods.get("train_pct"):
        for tk, tv in _d(mods["train_pct"]).items():
            if tv:
                tags.append(f"{tk[:2]}{_fmt_pct(tv)}")
    if mods.get("stream_fans_pct"):
        tags.append(f"直播{_fmt_pct(mods['stream_fans_pct'])}")
    if mods.get("train_great_prob"):
        tags.append(f"斐然{_fmt_pct(mods['train_great_prob'])}")
    if mods.get("stream_hot_prob"):
        tags.append(f"火热{_fmt_pct(mods['stream_hot_prob'])}")
    if mods.get("emotion_talk_bonus"):
        tags.append(f"情管+{mods['emotion_talk_bonus']}")
    if mods.get("has_night_chat"):
        tags.append("夜聊降压")
    if mods.get("has_miracle_cup"):
        tags.append("晚间奇迹杯")
    return " / ".join(tags)


def _solve_subtab(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    sub = _d(ss.get("team_board_subtab"))
    tab = _s(sub.get("tab")).lower()
    run_patch: dict[str, Any] = {"team_board_subtab": sub}
    state_patch: dict[str, Any] = {}
    lines: list[str] = []

    if tab == "relay":
        raw_rc = []
        clean_cards = []
        for c in _l(sub.get("cards")):
            cd = _d(c)
            nm = _s(cd.get("name"))
            if not nm or nm.upper() == "NONE" or re.fullmatch(r"等级\s*\d+", nm):
                continue
            raw_rc.append(cd)
            lvl = _i(cd.get("level"))
            cost = _relay_card_cost(cd, db)
            tag = f"{nm}(Lv.{lvl}/{cost//1000}k)" if lvl > 0 else f"{nm}({cost//1000}k)"
            clean_cards.append(tag)
        if clean_cards:
            lines.append(f"【中继初始卡】({len(clean_cards)}张): " + "、".join(clean_cards))
            budget = _i(run.get("record_score"))
            if budget > 0:
                picks = _relay_knapsack(raw_rc, budget, db)
                if picks:
                    used = _i(sub.get("relay_used_score") or sub.get("used_score")) or sum(p[1] for p in picks)
                    lines.append(f"【留卡背包 {used}/{budget}】推荐: " + "、".join(p[0] for p in picks))
        else:
            lines.append("【中继初始卡】(0张): 暂未携带")
        title = "团队看板 · 中继空间"

    elif tab == "protocol":
        protos = [p for p in _l(sub.get("protocols")) if isinstance(p, dict) and _s(p.get("name"))]
        cap_bonus = 0 if protos else _i(_d(run.get("protocol_effects")).get("stream_cap_bonus"))
        parts: list[str] = []
        any_db = False
        for p in protos:
            pn = _s(p.get("name"))
            lv = _i(p.get("level"))
            rar = _s(p.get("rarity"))
            eff = _s(p.get("effect"))
            ev = evaluate_protocol_at(pn, level=lv, db=db)
            if ev["found"]:
                any_db = True
                cap_bonus = max(cap_bonus, int(ev["active_modifiers"].get("stream_cap_bonus") or 0))
                brief = _format_mods_brief(ev["active_modifiers"])
                tag = f"{pn} LV.{ev['level']} {ev['rarity'] or rar}".strip()
                if brief:
                    tag += f" ({brief})"
                parts.append(tag)
            else:
                m_cap = re.search(r"同时参与直播人数上限\s*\+\s*(\d+)", f"{pn} {eff}")
                if m_cap:
                    cap_bonus = max(cap_bonus, int(m_cap.group(1)))
                elif "天师Master" in pn and cap_bonus == 0:
                    cap_bonus = 1
                tag = f"{pn}" + (f" LV.{lv}" if lv > 0 else "") + (f" {rar}" if rar else "")
                if eff:
                    tag += f" ({eff})"
                parts.append(tag)
        max_p = min(4, 1 + max(0, cap_bonus))
        if parts:
            hdr_lbl = "【已激活协议 ✓ 已在数据库】" if any_db else "【已激活协议】"
            lines.append(hdr_lbl + "；".join(parts))
            if cap_bonus > 0:
                lines.append(f"【同播上限】直播上限+{cap_bonus} ➔ 最多 {max_p} 人同播")
        else:
            lines.append("【已激活协议】暂未识别到已装备协议")
        cap = _s(run.get("captain"))
        if cap:
            state_patch["leader_skills"] = f"★{_short(cap)} | 同播{max_p}人"
        title = "团队看板 · 协议"

    elif tab == "record":
        rs = _i(sub.get("record_score"))
        rm = _d(sub.get("record_modifiers"))
        if rs > 0:
            lines.append(f"【参赛记录】评分 {rs}")
            state_patch["intel_note"] = f"记录分{rs}"
        else:
            lines.append("【参赛记录】已同步当前记录页")
        if rm:
            lines.append(f"【信念加成】{_format_mods_brief(rm)}")
        title = "团队看板 · 参赛记录"

    elif tab == "level":
        cl = _i(sub.get("challenge_level"))
        lines.append(f"【挑战等级】LV.{cl}" if cl > 0 else "【挑战等级】未检出等级数值")
        title = "团队看板 · 挑战等级"
    else:
        lines.append("【团队看板】子页未分类，请切至【参赛记录/中继空间/协议】")
        title = "团队看板"

    eff_run = _preview_run(run, run_patch, db)
    dossier = _build_run_dossier_lines(eff_run, db)
    if tab == "relay" and len(lines) >= 2:
        dossier.append(lines[-1])
    elif tab == "protocol" and any("已在数据库" in ln for ln in lines):
        dossier.insert(0, "【协议库 ✓ 已在数据库】本局协议已同步")
    return _out("TEAM_BOARD_SUBTAB", title, dossier, t0, run_patch=run_patch, state_patch=state_patch)


def _solve_schedule(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], mode: str, t0: float) -> dict[str, Any]:
    res = solve_schedule_plan(ss, db, run, mode=mode)
    if _s(ss.get("scene")) == "MATCH_DAY_BASE":
        bag_seed = _l(run.get("owned_cards")) or _l(run.get("relay_cards"))
        if bag_seed:
            bname = _s(run.get("core_box_name")) or "三角进攻"
            uk = _estimate_unlock_k_from_run(run, db, bname)
            preview_cb = solve_core_box(
                {"core_box_name": bname, "unlockable_k": uk, "bag_cards": bag_seed},
                run, db, mode="auto",
            )
            if preview_cb.get("board_layout"):
                res["board_layout"] = preview_cb["board_layout"]
    res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    return res


def _solve_shop(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    sh = _d(ss.get("shop"))
    cb_state = _d(ss.get("core_box"))
    box_name = _s(sh.get("core_box_name") or run.get("core_box_name"))
    pref = _preferred_attrs(box_name, db)
    star_target = _parse_star_target(ss, run)
    counter_attr = _enemy_counter_attr(run)
    cards_db = _d(db.get("cards"))
    mods = compute_active_modifiers(run, db)
    bulk_disc = bool(mods.get("cart_bulk_discount"))

    total_pt = _i(sh.get("total_pt")) or _i(_d(ss.get("top_bar")).get("pt")) or _i(_d(run.get("resources")).get("pt"))
    cart_cost = _i(sh.get("cart_cost"))
    pt_known = total_pt > 0
    avail_pt = total_pt if pt_known else 0
    shop_lv = _i(sh.get("shop_level")) or 1
    items = [_d(x) for x in _l(sh.get("items")) if isinstance(x, dict) and _s(x.get("name"))]
    inv = _collect_full_inventory(sh, run, db, is_shop=True)
    box_name = inv["box_name"]
    total_k = inv["total_k"]
    merged_bag = inv["merged_bag"]
    missing_cards = inv["missing_cards"]
    eval_run = inv["eff_run"]
    pref = _preferred_attrs(box_name, db)
    base_specs = [
        resolve_card_spec({"name": c["name"], "attr": c["attr"], "level": c["level"], "cid": c.get("cid", c["name"])}, cards_db)
        for c in merged_bag
    ]

    # 1) Single baseline joint solve (~18ms) from clean preset + full inventory
    eval_k = max(total_k, 12 if total_k == 0 else total_k)
    cb_state_clean = {"core_box_name": box_name, "unlockable_k": eval_k, "bag_cards": merged_bag}
    cb_res = solve_core_box(cb_state_clean, eval_run, db, mode="steady", mode_type="pve", star_target=star_target, counter_attr=counter_attr)
    cached_masks = cb_res.get("cached_top_states") or []
    has_eval_slots = any(len(cs[1]) >= 2 for cs in cached_masks)
    ranked_members, team_sense = _ranked_members_and_sense_for_eval(eval_run, db)
    eval_res = cb_res
    if not has_eval_slots:
        k_eval = max(12, 4 * 3 + max(3, len(base_specs)))
        eval_res = solve_core_box(
            {"core_box_name": box_name, "unlockable_k": k_eval, "grid_locked_ok": False, "bag_cards": [
                {"name": s["name"], "attr": s["attr"], "level": s["level"], "cid": s["cid"]} for s in base_specs
            ]},
            eval_run, db, mode="steady", mode_type="pve", star_target=star_target, counter_attr=counter_attr,
        )
        cached_masks = eval_res.get("cached_top_states") or []
    v0 = float(eval_res.get("combat_power") or 0.0)
    s0 = int(eval_res.get("pred_stars") or 0)
    grid_ok = missing_cards == 0 and has_eval_slots
    grid_lines = cb_res["grid_lines"] if grid_ok else []

    # 2) Zero-loss sellable analysis (disabled while card inventory is incomplete!)
    sellable: list[dict[str, Any]] = []
    unknown_hold: list[str] = []
    if missing_cards == 0 and cached_masks and base_specs:
        placed_cids = {str(cp.get("cid")) for cp in (eval_res.get("card_placements") or [])}
        for sp in base_specs:
            if str(sp.get("cid") or "").startswith("board_"):
                continue
            if not sp["formula_known"]:
                if sp["cid"] not in placed_cids and sp["name"] not in unknown_hold:
                    unknown_hold.append(sp["name"])
                continue
            if sp["cid"] in placed_cids:
                continue
            sub_specs = [x for x in base_specs if x["cid"] != sp["cid"]]
            ev_m = evaluate_cards_on_masks(box_name, pref, cached_masks, sub_specs, team_sense, star_target=star_target, counter_attr=counter_attr, time_budget_ms=1.8)["ev"]
            if ev_m["combat_power"] >= v0 - 0.5 and (not star_target or ev_m["star_gate_met"] or ev_m["total_stars"] >= s0):
                sellable.append(sp)

    # 3) Counterfactual marginal gain for each shop item
    free_items: list[dict[str, Any]] = []
    paid_cands: list[tuple[float, float, dict[str, Any], dict[str, Any]]] = []  # (dv, ds, item, spec)
    for idx, it in enumerate(items):
        nm = _s(it.get("name"))
        price = _i(it.get("price"))
        is_free = bool(it.get("is_free")) or price == 0
        if is_free:
            free_items.append(it)
            continue
        # In Virtual Circle shop, buying a [已有] card adds a SECOND Lv.1 copy (only 心得升级 raises level!)
        new_sp = resolve_card_spec({"name": nm, "attr": _s(it.get("attr")), "level": 1, "cid": f"shop_{nm}#{idx}", "price": price}, cards_db)
        trial_specs = base_specs + [new_sp]
        if cached_masks:
            ev_p = evaluate_cards_on_masks(box_name, pref, cached_masks, trial_specs, team_sense, star_target=star_target, counter_attr=counter_attr, time_budget_ms=1.8)["ev"]
            dv = round(ev_p["combat_power"] - v0, 2)
            ds = ev_p["total_stars"] - s0
        else:
            dv = 20.0 if _card_attr(nm, it.get("attr"), db) in pref else 0.0
            ds = 0
        if dv > 0.5:
            paid_cands.append((dv, ds, it, new_sp))

    # 4) Knapsack subset search over top-6 positive-gain items (only when PT budget is known!)
    paid_cands.sort(key=lambda t: (t[0] / max(60 if not pt_known else 30, _i(t[2].get("price"), 60))), reverse=True)
    top_cands = paid_cands[:6]
    max_budget = (avail_pt + 30 * len(sellable)) if pt_known else 0
    best_plan: dict[str, Any] = {"items": [], "cost": 0, "dv": 0.0, "ds": 0, "sells": [], "placed": eval_res.get("card_placements") or []}
    best_util = 0.0

    # Reserve PT hint if upgrade quota remains
    cu_eff = _d(run.get("card_upgrades"))
    has_upg_quota = _i(cu_eff.get("max")) > _i(cu_eff.get("used"))

    # Add free items automatically into trial baseline
    free_specs = [resolve_card_spec({"name": _s(fi["name"]), "attr": _s(fi.get("attr")), "level": 1, "cid": f"free_{_s(fi['name'])}#{i}"}, cards_db) for i, fi in enumerate(free_items)]
    if pt_known and top_cands and cached_masks:
        subsets: list[tuple[float, int, tuple[int, ...]]] = []
        for r in range(1, min(len(top_cands), 4) + 1):
            for comb in itertools.combinations(range(len(top_cands)), r):
                raw_cost = sum(_i(top_cands[ci][2].get("price")) for ci in comb)
                eff_cost = int(round(raw_cost * _bulk_discount(r, bulk_disc)))
                if eff_cost > max_budget:
                    continue
                est_dv = sum(top_cands[ci][0] for ci in comb)
                subsets.append((est_dv, eff_cost, comb))
        subsets.sort(key=lambda x: x[0] - 0.06 * x[1], reverse=True)

        for _, eff_cost, comb in subsets[:5]:
            trial_specs = list(base_specs) + list(free_specs)
            picked_items = []
            for ci in comb:
                _, _, it, new_sp = top_cands[ci]
                picked_items.append(it)
                if any(x["cid"] == new_sp["cid"] for x in trial_specs):
                    trial_specs = [new_sp if x["cid"] == new_sp["cid"] else x for x in trial_specs]
                else:
                    trial_specs.append(new_sp)
            # Determine exact number of zero-loss sells needed for this subset
            shortfall = max(0, eff_cost - avail_pt)
            n_sell = (shortfall + 29) // 30 if shortfall > 0 else 0
            sells_used = sellable[:n_sell]
            sell_cids = {s["cid"] for s in sells_used}
            trial_specs = [x for x in trial_specs if x["cid"] not in sell_cids]
            res_j = evaluate_cards_on_masks(box_name, pref, cached_masks, trial_specs, team_sense, star_target=star_target, counter_attr=counter_attr, time_budget_ms=2.2)
            ev_j = res_j["ev"]
            dv_j = round(ev_j["combat_power"] - v0, 2)
            # Small PT opportunity cost (stronger when upgrades remain)
            pt_penalty = (0.10 if has_upg_quota else 0.05) * eff_cost
            util = dv_j - pt_penalty
            if dv_j > 0.5 and util > best_util:
                best_util = util
                best_plan = {
                    "items": picked_items,
                    "cost": eff_cost,
                    "dv": dv_j,
                    "ds": ev_j["total_stars"] - s0,
                    "sells": sells_used,
                    "placed": [
                        {"name": sp["name"], "attr": sp["attr"], "level": sp["level"], "r": cell // 6 + 1, "c": cell % 6 + 1, "stars": ev_j["card_stars"][pi]}
                        for pi, (cell, sp) in enumerate(res_j["placed"])
                    ],
                    "winning_state": res_j.get("winning_state"),
                }

    # Build crisp output lines
    lines: list[str] = []
    buy_parts = [f"0PT白嫖【{_s(fi['name'])}】" for fi in free_items]
    for it in best_plan["items"]:
        tag = "再买1张" if it.get("owned") else "买"
        buy_parts.append(f"{tag}【{_s(it['name'])}】({_i(it.get('price'))}PT)")
    if not pt_known:
        if paid_cands:
            free_prefix = ("、".join(buy_parts) + "；") if buy_parts else ""
            single_txt = " > ".join(
                f"{'再买1张' if it.get('owned') else '买'}【{_s(it['name'])}】({_i(it.get('price'))}PT,+{int(round(dv))}战力)"
                for dv, _ds, it, _ in paid_cands[:2]
            )
            lines.append(f"【买】{free_prefix}单卡优选: {single_txt} (PT被详情遮挡，移开鼠标按F8算凑单)")
        elif free_items:
            lines.append("【买】" + "、".join(buy_parts))
        elif items:
            lines.append("【买】当前商品均不涨战力，不买省PT")
        else:
            lines.append("【买】未识别到商品卡（确认画面含商店栏）")
    elif cart_cost > total_pt:
        lines.append(f"【买】当前购物车超支 {cart_cost}/{total_pt}PT! 改按最优: " + ("、".join(buy_parts) if buy_parts else "先减购"))
    elif buy_parts:
        delta_txt = f" (预计+{best_plan['ds']}★/战力+{int(round(best_plan['dv']))})" if best_plan["dv"] > 0 else ""
        lines.append("【买】" + "、".join(buy_parts) + delta_txt)
    elif items:
        lines.append("【买】当前商品均不涨战力，不买省PT（可点刷新或去升级核心卡）")
    else:
        lines.append("【买】未识别到商品卡（确认画面含商店栏）")

    if best_plan["sells"]:
        sv_names = "、".join(f"【{s['name']}】" for s in best_plan["sells"])
        lines.append(f"【卖】零损回收 {sv_names} (+{30*len(best_plan['sells'])}PT凑购)，核心卡别卖")
    elif unknown_hold:
        lines.append(f"【卖】暂不盲卖；未录词条【{'/'.join(unknown_hold[:2])}】悬停按F6核验后再定")
    else:
        lines.append("【卖】无需卖卡（免费白嫖无用卡可直接回收+30PT）")

    if grid_ok and best_plan["placed"]:
        ptxt = "  ".join(f"{c['name']}→({c['r']},{c['c']})[{c.get('stars', '?')}★]" for c in best_plan["placed"][:3])
        lines.append(f"【摆】{ptxt} (总预计☆{s0 + max(0, best_plan['ds'])})")
    else:
        lines.append(f"【摆】先回完整6×6芯盒看落格坐标" + (f" ({'/'.join(pref)}优先)" if pref else ""))

    alt = cb_res.get("alt_box_tip")
    if alt:
        lines.append(f"【换盒】切【{alt['box_name']}】预计战力+{alt['gain_pct']}% (☆{alt['pred_stars']})")
    elif cb_res.get("suggest_reset"):
        lines.append("【重置】建议先点顶栏 ↻ 免费重置再按图开格")
    elif pt_known and total_pt - best_plan["cost"] >= 100 and has_upg_quota:
        cap_txt = f"上限={shop_lv}级" if shop_lv > 0 else "上限=商店等级"
        lines.append(f"【提示】余{total_pt - best_plan['cost']}PT可点【心得升级】(耗60~200PT,{cap_txt})")
    tt_ln = _tooltip_db_confirm_line(ss, db)
    if tt_ln:
        lines.append(tt_ln)

    if missing_cards > 0:
        lines.insert(0, f"【① 先统计心得卡：已识 {len(merged_bag)}/{len(merged_bag) + missing_cards} 张】盘面尚有 {missing_cards} 张未学图案卡（点【芯盒→↻重置】或【心得升级】露名后买卖更准）")

    run_patch: dict[str, Any] = {}
    if box_name:
        run_patch["core_box_name"] = box_name
    if _i(sh.get("stars")) > 0:
        run_patch["stars"] = _i(sh.get("stars"))
    if merged_bag:
        run_patch["owned_cards"] = [{"name": s["name"], "attr": s["attr"], "level": s["level"]} for s in merged_bag]
    if total_k > 0:
        run_patch["unlocked_budget_k"] = total_k
    shop_bl = None if missing_cards > 0 else eval_res.get("board_layout")
    ws = best_plan.get("winning_state")
    if missing_cards == 0 and ws is not None and best_plan.get("placed"):
        final_m, _cc, f_blocks, sp_mask = ws
        fp_ws = [
            {"slot": si + 1, "name": fb[0], "r": _BLOCKS[fb[1]][0] + 1, "c": _BLOCKS[fb[1]][1] + 1}
            for si, fb in enumerate(f_blocks)
        ]
        shop_bl = build_board_layout_payload(
            box_name=box_name,
            pred_stars=s0 + max(0, best_plan["ds"]),
            suggest_reset=bool(cb_res.get("suggest_reset")),
            unlock_count=len(cb_res.get("unlock_order") or []),
            unlock_k_target=_i(cb_res.get("unlock_k_target")),
            fighter_placements=fp_ws,
            card_placements=best_plan["placed"],
            base_mask=final_m,
            added_cells=[],
            special_mask=sp_mask,
        )
    return _out("SHOP_CORE_BOX", f"商店 · {box_name or '芯盒'}", lines, t0, grid_lines=grid_lines, board_layout=shop_bl, run_patch=run_patch)


def _solve_core_box_scene(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], mode: str, t0: float) -> dict[str, Any]:
    cb_state = _d(ss.get("core_box"))
    star_target = _parse_star_target(ss, run)
    trait_target = _parse_trait_target(ss, run)
    counter_attr = _enemy_counter_attr(run)

    # Step 1: Build complete card inventory & monotonic unlock budget first!
    inv = _collect_full_inventory(cb_state, run, db, is_shop=False)
    box_name = inv["box_name"]
    total_k = inv["total_k"]
    merged_bag = inv["merged_bag"]
    missing_cards = inv["missing_cards"]
    eval_run = inv["eff_run"]

    if missing_cards > 0:
        inv_patch: dict[str, Any] = {"core_box_name": box_name}
        if merged_bag:
            inv_patch["owned_cards"] = [{"name": s["name"], "attr": s.get("attr", ""), "level": int(s.get("level") or 1)} for s in merged_bag]
        if total_k > 0:
            inv_patch["unlocked_budget_k"] = total_k
        if _i(cb_state.get("stars")) > 0:
            inv_patch["stars"] = _i(cb_state.get("stars"))
        inv_lines = [
            f"【① 先统计心得卡：已识 {len(merged_bag)}/{len(merged_bag) + missing_cards} 张】盘面有 {missing_cards} 张首次出现的无字卡",
            "【👉 一键认全】点一下顶栏免费【↻ 重置】（右侧列表若长滑到底）或去【心得升级】，露一次卡名永久记住后立即生成完整6×6最优图！",
        ]
        return _out(
            "CORE_BOX",
            f"芯盒 · {box_name} (待认卡 {len(merged_bag)}/{len(merged_bag) + missing_cards})",
            inv_lines, t0, board_layout=None, run_patch=inv_patch,
        )

    mstats = _d(eval_run.get("member_stats"))
    mstyles = _d(eval_run.get("member_styles"))
    members = [_s(m) for m in _l(eval_run.get("members")) if _s(m)]
    if not members:
        members = [_s(m) for m in _l(cb_state.get("bench_members")) if _s(m)]
    fighters_sig = tuple(
        (m, _i(_d(mstats.get(m)).get("will")), _i(_d(mstats.get(m)).get("logic")), _i(_d(mstats.get(m)).get("sense")), _s(mstyles.get(m)))
        for m in members
    )
    sorted_cards_sig = tuple(sorted((c["name"], int(c.get("level") or 1), str(c.get("cid") or "")) for c in merged_bag))
    cache_key = (box_name, total_k, sorted_cards_sig, fighters_sig, star_target, trait_target, counter_attr)

    if _LOCKED_COREBOX_CACHE.get("key") == cache_key and _LOCKED_COREBOX_CACHE.get("result") is not None:
        cb_res = copy.deepcopy(_LOCKED_COREBOX_CACHE["result"])
    else:
        locked_input = {"core_box_name": box_name, "unlockable_k": total_k, "bag_cards": merged_bag}
        cb_res = solve_core_box(
            locked_input, eval_run, db, mode=mode, mode_type="pve",
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
        )
        _LOCKED_COREBOX_CACHE["key"] = cache_key
        _LOCKED_COREBOX_CACHE["result"] = copy.deepcopy(cb_res)
    box_name = cb_res["core_box_name"]
    order = cb_res["unlock_order"]
    k_tgt = cb_res["unlock_k_target"]
    fit = cb_res["fighters_fit"]
    ftgt = cb_res["fighters_target"]
    pred_s = int(cb_res.get("pred_stars") or 0)

    lines: list[str] = []
    if cb_res["suggest_reset"]:
        lines.append("【先点顶栏 ↻ 重置】(免费退格，重新规划可提战力/人数)")
    order_str = " → ".join(f"({r},{c})" for r, c in order) if order else "无需开格"
    lines.append(f"【开格 {len(order)}/{k_tgt}】{order_str}")

    fps = cb_res["fighter_placements"]
    if fps:
        fp_str = "  ".join(f"0{f['slot']}:{_short(f['name'])}→({f['r']},{f['c']})" for f in fps)
        lines.append(f"【摆人 {fit}/{ftgt}】{fp_str}")

    cps = cb_res["card_placements"]
    if cps:
        cp_str = "  ".join(
            f"{c['name']}→({c['r']},{c['c']})[{c['stars']}★{'?' if not c.get('formula_known') else ''}]"
            for c in cps[:4]
        )
        lines.append(f"【放卡】{cp_str} (预计☆{pred_s})")

    alt = cb_res.get("alt_box_tip")
    if alt:
        lines.append(f"【换盒建议】切【{alt['box_name']}】预计战力+{alt['gain_pct']}% (☆{alt['pred_stars']})")
    elif star_target > 0 and not cb_res.get("star_gate_met"):
        lines.append(f"【星数警报】当前预计☆{pred_s} < 目标☆{star_target}，需补卡/升星/开格")
    elif trait_target > 0 and not cb_res.get("trait_gate_met"):
        lines.append(f"【特性警报】特殊格特性卡 {cb_res.get('feat_on_special', 0)}/{trait_target}，将蓝/紫/金卡移入特殊格")
    tt_ln = _tooltip_db_confirm_line(ss, db)
    if tt_ln:
        lines.append(tt_ln)

    meta = {
        "core_box_name": box_name,
        "suggest_reset": cb_res["suggest_reset"],
        "fighters_fit": fit,
        "fighters_target": ftgt,
        "unlock_count": len(order),
        "unlock_k_target": k_tgt,
        "pred_stars": pred_s,
        "score": cb_res["score"],
        "solver_ms": cb_res["elapsed_ms"],
    }
    run_patch: dict[str, Any] = {"core_box_name": box_name}
    if _i(cb_state.get("stars")) > 0:
        run_patch["stars"] = _i(cb_state.get("stars"))
    owned_list = merged_bag or extract_board_and_bag_specs(cb_state, run, db, exclude_in_cart=True)
    if owned_list:
        run_patch["owned_cards"] = [{"name": s["name"], "attr": s.get("attr", ""), "level": int(s.get("level") or 1)} for s in owned_list]
    if total_k > 0:
        run_patch["unlocked_budget_k"] = total_k
    state_patch = {"core_gap": f"{box_name} {fit}/{ftgt}人 ☆{pred_s}"}
    return _out(
        "CORE_BOX",
        f"芯盒 · {box_name} (共{len(merged_bag)}张卡·开{total_k}格·预计☆{pred_s})",
        lines,
        t0,
        grid_lines=cb_res["grid_lines"],
        board_layout=cb_res.get("board_layout"),
        core_box_meta=meta,
        run_patch=run_patch,
        state_patch=state_patch,
    )


def _solve_protocol_warehouse(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    pw = _d(ss.get("protocol_warehouse"))
    protos = [p for p in _l(pw.get("protocols")) if isinstance(p, dict) and _s(p.get("name"))]
    lines: list[str] = []
    pdet_in: list[dict[str, Any]] = []
    for p in protos[:3]:
        pn = _s(p.get("name"))
        lv = _i(p.get("level"))
        st = _i(p.get("stars"))
        ev = evaluate_protocol_at(pn, level=lv, stars=st, db=db)
        if ev["found"]:
            st_lbl = f"{ev['stars']}★" if st > 0 else f"默认{ev['stars']}★(滑下看锁)"
            lines.append(f"【协议库 ✓ 已在数据库】{pn} LV.{ev['level']} {st_lbl} ({ev['rarity']}/{ev['cost']}P)")
            eff_parts = ([ev["main_text"]] if ev["main_unlocked"] else []) + list(ev["unlocked_subs"])
            if eff_parts:
                lines.append(f"【已解锁生效】" + " / ".join(eff_parts))
            elif not ev["main_unlocked"]:
                lines.append(f"【主技未解锁】{ev['main_text']}")
            if ev["locked_subs"]:
                lines.append(f"【🔒未解锁(不计入加成)】" + " / ".join(ev["locked_subs"]))
            if pw.get("is_detail"):
                pdet_in.append({
                    "name": pn, "level": ev["level"], "stars": ev["stars"],
                    "rarity": ev["rarity"], "effect": "；".join(eff_parts),
                })
        else:
            ms = _s(p.get("main_skill"))
            subs = [str(x).strip() for x in _l(p.get("sub_skills")) if str(x).strip()]
            lines.append(f"【协议·未收录】{pn} LV.{lv} — {ms[:24]}")
            if pw.get("is_detail"):
                pdet_in.append({"name": pn, "level": lv, "stars": max(1, st), "rarity": _s(p.get("rarity")), "effect": "；".join([ms] + subs)})
    if not lines:
        lines.append("【协议】未检出协议词条，请翻至具体协议卡片或详情页")
    run_patch = {"team_board_subtab": {"tab": "protocol", "protocols": pdet_in}} if pdet_in else {}
    return _out("PROTOCOL_WAREHOUSE", "协议库 · 精确星级核验", lines, t0, run_patch=run_patch)


def _solve_pre_run_overview(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    ov = _d(ss.get("pre_run_overview"))
    rs = _i(ov.get("record_score"))
    clv = _i(ov.get("challenge_level"))
    protos = [_d(p) for p in _l(ov.get("protocols")) if isinstance(p, dict) and _s(p.get("name"))]
    run_patch: dict[str, Any] = {}
    if rs > 0:
        run_patch["record_score"] = rs
    if clv > 0:
        run_patch["challenge_level"] = clv
    if protos:
        run_patch["run_protocols"] = [_s(p["name"]) for p in protos]
        run_patch["replace_run_protocols"] = True
    eff_run = _preview_run(run, run_patch, db)
    lines = _build_run_dossier_lines(eff_run, db)
    lines.append("【下一步】点【修改】调整阵容/协议，确认后点【出发】")
    return _out("PRE_RUN_OVERVIEW", "赛前总览 · 7项底牌", lines, t0, run_patch=run_patch)


def _solve_protocol_equip(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    pe = _d(ss.get("protocol_equip"))
    max_cap = _i(pe.get("max_cap"), 16) or 16
    used_cap = _i(pe.get("used_cap"))
    cards = [_d(c) for c in _l(pe.get("cards")) if isinstance(c, dict) and _s(c.get("name"))]
    # Exact 0-1 knapsack over visible protocols scored by unlocked modifier value
    items: list[tuple[str, int, float, str]] = []
    for c in cards:
        nm = _s(c["name"])
        ev = evaluate_protocol_at(nm, db=db)
        cost = _i(c.get("cost")) or (ev["cost"] if ev["found"] else 5)
        m = ev["active_modifiers"] if ev["found"] else {}
        val = (
            float(m.get("stream_cap_bonus", 0)) * 90.0
            + (45.0 if m.get("has_night_chat") else 0.0)
            + (45.0 if m.get("has_miracle_cup") else 0.0)
            + float(m.get("daily_stress_heal", 0)) * 3.0
            + float(m.get("emotion_talk_bonus", 0)) * 2.0
            + float(m.get("init_pt", 0)) * 0.25
            + float(m.get("init_logic", 0)) * 0.20
            + float(m.get("stream_fans_pct", 0.0)) * 120.0
            + float(m.get("stream_pt_pct", 0.0)) * 100.0
            + float(m.get("train_great_prob", 0.0)) * 100.0
            + sum(float(v) for v in _d(m.get("train_pct")).values()) * 80.0
            + (20.0 if ev.get("main_unlocked") else 5.0)
        )
        items.append((nm, cost, val, ev.get("rarity", "")))
    best_val = -1.0
    best_pick: list[tuple[str, int, float, str]] = []
    n_it = min(len(items), 12)
    for mask in range(1, 1 << n_it):
        sc = 0
        sv = 0.0
        for i in range(n_it):
            if mask & (1 << i):
                sc += items[i][1]
                sv += items[i][2]
        if sc <= max_cap and sv > best_val:
            best_val = sv
            best_pick = [items[i] for i in range(n_it) if mask & (1 << i)]
    lines = [
        f"【协议配装】容量 {used_cap}/{max_cap}P | 已收录 {len(_d(db.get('protocols')))} 条官方协议",
    ]
    dp = _d(pe.get("detail_protocol"))
    dp_name = _s(dp.get("name"))
    dp_lv = _i(dp.get("level"))
    if dp_name and dp_name in _d(db.get("protocols")) and dp_lv > 0:
        ev_dp = evaluate_protocol_at(dp_name, level=dp_lv, db=db)
        eq_tag = "已装备" if dp.get("equipped") else "未装备"
        dp_br = _format_mods_brief(ev_dp["active_modifiers"]) if ev_dp.get("found") else ""
        lines.append(f"【当前选中 ✓ 已同步等级】{dp_name} LV.{dp_lv} ({eq_tag})" + (f" | {dp_br}" if dp_br else ""))
    if best_pick:
        tot_c = sum(x[1] for x in best_pick)
        pstr = " + ".join(f"【{x[0]}】({x[1]}P)" for x in best_pick)
        lines.append(f"【最优组合 {tot_c}/{max_cap}P】{pstr}")
    else:
        lines.append("【最优组合】未检出可装备卡，向下滚动列表后自动重算")
    return _out("PROTOCOL_EQUIP", f"协议装配 · 容量{max_cap}P背包", lines, t0)


def _solve_combat_style(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    cs = _d(ss.get("combat_style"))
    char_name = resolve_char_alias(_s(cs.get("character")), db)
    will = _i(cs.get("will"))
    nxt = next((th for th in WILL_THRESHOLDS if th > will), None)
    will_str = f"意志{will}(距下档{nxt}差{nxt - will})" if nxt is not None else f"意志{will}(已满档)"
    pref = _preferred_attrs(_s(run.get("core_box_name")), db)
    board_attrs = _d(cs.get("board_card_attrs"))
    styles = [_d(s) for s in _l(cs.get("styles")) if isinstance(s, dict) and _s(s.get("name"))]
    bs_chars = _d(_d(db.get("battle_styles")).get("characters"))
    bs_entry = _d(bs_chars.get(char_name))
    bs_meta = {_s(x.get("name")): x for x in _l(bs_entry.get("styles")) if isinstance(x, dict) and _s(x.get("name"))}

    names_set = {_s(s["name"]) for s in styles}
    best_name = ""
    best_style_nm = ""
    best_attr = ""
    best_sc = -1
    if "砥牙" in names_set and "武牙" in names_set:
        best_name = "砥牙(3号位承伤分担1号位50%抗压) 或 武牙(1号位输出·闪避/会心)"
        best_style_nm = "砥牙"
        best_attr = "破招"
    else:
        for st in styles:
            nm = _s(st["name"])
            meta = bs_meta.get(nm) or {}
            attr_raw = _s(meta.get("attr")) or _norm_attr(st.get("attr")) or STYLE_TO_ATTR.get(nm, "")
            attr = _norm_attr(attr_raw)
            role_s = _s(meta.get("role"))
            slot_s = _s(meta.get("slot"))
            sc = _i(board_attrs.get(attr)) * 10 + (20 if (attr and attr in pref) else 0) + (5 if "1号位" in slot_s else 0)
            if sc > best_sc:
                best_sc = sc
                best_attr = attr
                best_style_nm = nm
                detail = " · ".join(x for x in (slot_s, role_s, attr_raw) if x)
                best_name = f"{nm}({detail})" if detail else nm
    lines = [
        f"【流派】{_short(char_name) or '当前角色'} | {will_str}",
        f"【推荐】{best_name or '按芯盒主力属性选对应盾/剑流派'}",
    ]
    if char_name == "永雏塔菲" or bs_entry.get("no_dodge"):
        lines.append("【专属注意】永雏塔菲闪避强制为0，芯盒邻格请勿摆闪避卡！")
    cs_patch: dict[str, Any] = {}
    if char_name and (best_style_nm or best_attr in ("破招", "格挡", "会心", "闪避")):
        cs_patch["member_styles"] = {char_name: best_style_nm or best_attr}
    return _out("COMBAT_STYLE", "流派切换", lines, t0, run_patch=cs_patch)


def _solve_queue_strategy(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    qs = _d(ss.get("queue_strategy"))
    ef = _norm_attr(qs.get("enemy_first_strategy"))
    of = _norm_attr(qs.get("our_strategy"))
    rnd = _s(qs.get("round_label"))
    burst = _s(qs.get("burst_rule"))
    or_v, er_v = _i(qs.get("our_rating")), _i(qs.get("enemy_rating"))
    hdr = f"【{rnd} · 爆点:{burst}】" if (rnd and burst) else (f"【{rnd}】" if rnd else "【克制环】")
    lines = [f"{hdr}破招 > 格挡 > 会心 > 闪避 > 破招（用过的策略后续小局不可再用）"]
    need = COUNTERED_BY.get(ef, "") if ef else ""
    if need:
        rt_txt = f" ({or_v} VS {er_v})" if (or_v > 0 and er_v > 0) else ""
        if of == need:
            lines.append(f"【首发克制】已用【{of}】完克敌方【{ef}】{rt_txt}，直接开战！")
        else:
            lines.append(f"【首发克制】敌方【{ef}】 ➔ 我方切【{need}】克制碾压{rt_txt}（点【编辑芯盒】微调）")
    else:
        lines.append("【首发克制】未识敌方首发，优先保留主力克制策略")
    slots = _l(qs.get("slots"))
    if slots:
        info = []
        for sl in slots[:3]:
            sd = _d(sl)
            nm = _short(_s(sd.get("character"))) or f"{_i(sd.get('slot'))}号位"
            used = "/".join(str(x) for x in _l(sd.get("used_strategies")))
            info.append(f"{nm}(已用:{used})" if used else nm)
        lines.append("【顺位】" + "  ".join(info))
    # Always compute & attach graphical 6x6 pre-battle Core Box layout
    bname = _s(run.get("core_box_name")) or "三角进攻"
    uk = _estimate_unlock_k_from_run(run, db, bname)
    bag_seed = _l(run.get("owned_cards")) or _l(run.get("relay_cards"))
    q_cb = solve_core_box(
        {"core_box_name": bname, "unlockable_k": uk, "bag_cards": bag_seed},
        run, db, mode="auto", counter_attr=(need or of),
    )
    bl = q_cb.get("board_layout")
    lines.append(f"【临战芯盒】《{bname}》预计☆{q_cb.get('pred_stars', 0)} — 若未按此摆，点【编辑芯盒】按上方6×6图开格装填")
    state_patch = {"intel_note": f"敌首发{ef}→克制{need}"} if need else {}
    return _out("QUEUE_STRATEGY", f"{rnd or '队列策略'} · 克制与芯盒", lines, t0, board_layout=bl, state_patch=state_patch)


def _solve_companion(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    members = list(_l(run.get("members")))
    tt = _d(run.get("team_talents"))
    gaps = [k for k in TALENT_KEYS if _i(tt.get(k)) == 0] if len(tt) == 4 else []
    has_merc = bool(_d(run.get("protocol_effects")).get("has_mercenary"))
    lines = [
        f"【同行】优先补缺口才艺（{'/'.join(gaps)}）" if gaps else "【同行】优先选与主力高好感/补逻辑意志角色",
    ]
    if has_merc:
        lines.append("【协议】已带【雇佣兵】，若遇接头选项优先拿助战位")
    return _out("COMPANION_PICK", "同行选择", lines, t0)


def _solve_card_upgrade(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    cu = _d(ss.get("card_upgrade"))
    sh_lv = _i(cu.get("shop_level")) or _i(_d(ss.get("top_bar")).get("shop_level"))
    lim = _i(cu.get("limit_level")) or sh_lv
    pt = _i(cu.get("pt")) or _i(_d(ss.get("top_bar")).get("pt"))
    box_name = _s(run.get("core_box_name"))
    pref = _preferred_attrs(box_name, db)
    cards_db = _d(db.get("cards"))
    cards = [_d(c) for c in _l(cu.get("cards")) if isinstance(c, dict) and _s(c.get("name"))]
    cands = [c for c in cards if (lim == 0 or _i(c.get("level"), 0) == 0 or _i(c.get("level"), 0) < lim)]

    # Counterfactual upgrade gain on realistic topology (guarantee card slots exist for eval)
    cb_proxy = {"core_box_name": box_name, "unlockable_k": max(12, 4 * 3 + len(cards)), "bag_cards": cards}
    base_res = solve_core_box(cb_proxy, run, db, mode="steady", star_target=_parse_star_target(ss, run), counter_attr=_enemy_counter_attr(run))
    cached_masks = base_res.get("cached_top_states") or []
    ranked_members, team_sense = _ranked_members_and_sense_for_eval(run, db)
    base_specs = [resolve_card_spec({**c, "level": max(1, _i(c.get("level"), 1)), "cid": f"u_{_s(c['name'])}#{i}"}, cards_db) for i, c in enumerate(cards)]
    v0 = float(base_res.get("combat_power") or 0.0)
    s0 = int(base_res.get("pred_stars") or 0)

    ranked_up: list[tuple[float, int, str, int, int]] = []
    for i, c in enumerate(cards):
        nm = _s(c["name"])
        lv = max(1, _i(c.get("level"), 1))
        if lim > 0 and lv >= lim:
            continue
        if cached_masks:
            up_sp = resolve_card_spec({**c, "level": lv + 1, "cid": base_specs[i]["cid"]}, cards_db)
            trial = [up_sp if j == i else base_specs[j] for j in range(len(base_specs))]
            ev_u = evaluate_cards_on_masks(box_name, pref, cached_masks, trial, team_sense, star_target=_parse_star_target(ss, run), counter_attr=_enemy_counter_attr(run), time_budget_ms=2.5)["ev"]
            dv = round(ev_u["combat_power"] - v0, 2)
            ds = ev_u["total_stars"] - s0
        else:
            attr = _card_attr(nm, c.get("attr"), db)
            dv = 20.0 if attr in pref else 5.0
            ds = 1
        ranked_up.append((dv, ds, nm, lv, base_specs[i]["star_cap"]))

    ranked_up.sort(key=lambda t: (t[0], t[1], -t[3]), reverse=True)
    cap_str = f"{lim}级" if lim > 0 else "商店等级"
    lines = [f"【升级限制】商店等级 {sh_lv or '?'} ➔ 最高升至 {cap_str} (耗60~200PT/次 · 余{pt}PT)"]
    pos_up = [x for x in ranked_up if x[0] > 0.5]
    if pos_up:
        top_txt = "  ".join(f"【{nm}】Lv.{lv}→{lv+1}(+{ds}★/战力+{int(round(dv))})" for dv, ds, nm, lv, _ in pos_up[:3])
        lines.append(f"【优先升星】{top_txt}")
    elif cands:
        lines.append("【优先升星】当前可见卡升星不涨战力（可能已满星或未上阵），建议回商店买核心卡")
    else:
        lines.append("【优先升星】当前可见卡已达升级上限，先提升商店等级或回商店买核心卡")
    tt_ln = _tooltip_db_confirm_line(ss, db)
    if tt_ln:
        lines.append(tt_ln)
    up_patch: dict[str, Any] = {}
    if cards:
        up_patch["owned_cards"] = [
            {"name": _s(c["name"]), "attr": _card_attr(_s(c["name"]), c.get("attr"), db), "level": max(1, _i(c.get("level"), 1))}
            for c in cards
        ]
    return _out("CARD_UPGRADE", f"心得升级 (上限{cap_str})", lines, t0, run_patch=up_patch)


def _solve_today_itinerary(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    ti = _d(ss.get("today_itinerary"))
    rows = [_d(x) for x in _l(ti.get("members")) if isinstance(x, dict) and _s(x.get("name"))]
    m_stats: dict[str, dict[str, int]] = {}
    summary: list[str] = []
    alerts: list[str] = []
    for r in rows:
        nm = resolve_char_alias(_s(r["name"]), db)
        st_val = _i(r.get("stress"))
        stats = {k: _i(v) for k, v in _d(r.get("stats")).items() if _i(v) > 0}
        if st_val > 0:
            stats["stress"] = st_val
        if stats:
            m_stats[nm] = stats
        tags = [str(t) for t in _l(r.get("tags"))]
        t_str = f"[{'/'.join(tags)}]" if tags else ""
        summary.append(f"{_short(nm)} 压{st_val}{t_str}")
        if "爆压" in tags or st_val >= 95:
            alerts.append(f"{_short(nm)}爆压禁训！")
    lines = [
        f"【今日结算】已同步 {len(m_stats)} 名队员最新面板与压力",
        " | ".join(summary) if summary else "未检出队员列数值",
    ]
    if alerts:
        lines.append("【警报】" + "、".join(alerts) + "（次日优先控压/情绪管理）")
    else:
        lines.append("【下一步】点击空白处进入下一天，自动引导看【直播】排班")
    run_patch: dict[str, Any] = {
        "day_plan_cache": {"days_left": 0, "streams": [], "scanned_members": list(m_stats.keys())},
    }
    if m_stats:
        run_patch["member_stats"] = m_stats
    return _out("TODAY_ITINERARY", "今日行程 · 自动同步", lines, t0, run_patch=run_patch)


def _solve_pre_run_roster(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    pr = _d(ss.get("pre_run_roster"))
    cands = [resolve_char_alias(_s(c), db) for c in _l(pr.get("candidates")) if _s(c)]
    chars_db = _d(db.get("characters"))
    cur_mems = set(_l(run.get("members")))
    cur_tal = {k: 0 for k in TALENT_KEYS}
    for m in cur_mems:
        mt = _d(_d(chars_db.get(m)).get("talents"))
        for k in TALENT_KEYS:
            cur_tal[k] += _i(mt.get(k))
    scored: list[tuple[int, str, str]] = []
    for nm in cands:
        ch = _d(chars_db.get(nm))
        mt = _d(ch.get("talents"))
        gap_fill = sum(2 if (cur_tal[k] == 0 and _i(mt.get(k)) > 0) else 0 for k in TALENT_KEYS)
        tal_sum = sum(_i(mt.get(k)) for k in TALENT_KEYS)
        cb = _d(ch.get("captain_buff"))
        cb_bonus = 6 if cb.get("modifiers") or cb.get("arbitrage") else (3 if cb.get("name") else 0)
        tag = f"队技:{_s(cb.get('name'))}" if cb.get("name") else _format_talents(mt)
        scored.append((gap_fill + tal_sum + cb_bonus, nm, tag))
    scored.sort(reverse=True)
    if pr.get("is_breakthrough"):
        lines = [
            "【命运突破】优先给主力队长（如星瞳升Lv.2免费卡1→2张）或补缺口才艺勋章",
            "【可见角色】" + (" / ".join(_short(x[1]) for x in scored[:4]) if scored else "未识别"),
        ]
    else:
        top_txt = "  ".join(f"【{_short(nm)}】({tag})" for _, nm, tag in scored[:3])
        lines = [
            f"【赛前选人】优先兼顾队长机制与歌/舞/游/杂覆盖",
            f"【推荐】{top_txt}" if top_txt else "【推荐】翻动列表露出角色名后按 F8 评估",
        ]
    return _out("PRE_RUN_ROSTER", "赛前筹备 · 选人与突破", lines, t0)


def _solve_pre_run_relay(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    rel = _d(ss.get("pre_run_relay"))
    cards_db = _d(db.get("cards"))
    cards = [_d(c) for c in _l(rel.get("cards")) if isinstance(c, dict) and _s(c.get("name"))]
    budget = _i(run.get("record_score"))
    # Score each card on a starter 1-fighter 6-cell Day-1 board
    starter_cb = {"core_box_name": _s(run.get("core_box_name")) or "三角进攻", "unlockable_k": 2, "bag_cards": []}
    ranked: list[tuple[float, str, int, bool, int]] = []
    for c in cards:
        nm = _s(c["name"])
        res = solve_core_box({**starter_cb, "bag_cards": [c]}, {"members": ["主力1"]}, db, mode="steady")
        known = bool(_d(cards_db.get(nm)).get("formula_known"))
        cost = _relay_inherit_cost(nm, db)
        ranked.append((float(res.get("combat_power") or 0.0), nm, int(res.get("pred_stars") or 0), known, cost))
    ranked.sort(reverse=True)
    if ranked:
        top_txt = "  ".join(
            f"【{nm}】(开局{st}★/{cost//1000}k{'?' if not kn else ''})"
            for _, nm, st, kn, cost in ranked[:3]
        )
        lines = [
            "【中继带卡】开局格子紧缺，优先带低格依赖核心卡：",
            f"【推荐】{top_txt}",
        ]
        if budget > 0:
            picks = _relay_knapsack(cards, budget, db)
            if picks:
                lines.append(f"【评分背包 {sum(p[1] for p in picks)}/{budget}】可留: " + "、".join(p[0] for p in picks))
    else:
        lines = ["【中继带卡】未检出卡牌名，切到【中继空间】露出卡名后按 F8 评估"]
    return _out("PRE_RUN_RELAY", "中继空间 · 初始/留卡估值", lines, t0)


def _solve_settlement(ss: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    tb = _d(ss.get("top_bar"))
    lines = [
        f"【结算】当前星数 {_i(tb.get('stars') or run.get('stars'))} | 粉丝 {_i(tb.get('fans_k'))}k",
        "下局开始前点顶栏【↺】清空上一局底牌，再到【参赛队伍】重新建档",
    ]
    return _out("SETTLEMENT", "对局结算", lines, t0)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def solve_tactics(
    screen_state: dict[str, Any],
    gamedata: dict[str, Any],
    current_run: dict[str, Any],
    mode: str = "auto",
) -> dict[str, Any]:
    """Dispatch deterministic local tactical solver by detected screen scene."""
    t0 = time.perf_counter()
    ss = _d(screen_state)
    db = _d(gamedata)
    run = _d(current_run)
    scene = _s(ss.get("scene")) or "UNKNOWN"
    dropped = [c for c in _l(ss.get("dropped_cards")) if isinstance(c, dict) and _s(c.get("name"))]
    drop_patch = {"owned_cards": dropped} if dropped else {}

    if scene == "STORY_OR_BATTLE":
        return {
            "scene": "STORY_OR_BATTLE",
            "story_kind": _s(ss.get("story_kind")) or "explicit",
            "title": "剧情/战斗演出中",
            "lines": [],
            "grid_lines": [],
            "board_layout": None,
            "run_patch": drop_patch,
            "state_patch": {},
            "skip": False,
            "auto_collapse": True,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if scene == "TEAM_BOARD":
        return _solve_team_board(ss, db, run, t0)
    if scene == "TEAM_BOARD_SUBTAB":
        return _solve_subtab(ss, db, run, t0)
    if scene == "PRE_RUN_OVERVIEW":
        return _solve_pre_run_overview(ss, db, run, t0)
    if scene == "PROTOCOL_EQUIP":
        return _solve_protocol_equip(ss, db, run, t0)
    if scene == "PROTOCOL_WAREHOUSE":
        return _solve_protocol_warehouse(ss, db, run, t0)
    if scene == "TODAY_ITINERARY":
        return _solve_today_itinerary(ss, db, run, t0)
    if scene == "PRE_RUN_ROSTER":
        return _solve_pre_run_roster(ss, db, run, t0)
    if scene == "PRE_RUN_RELAY":
        return _solve_pre_run_relay(ss, db, run, t0)
    if scene in ("CHAR_SCHEDULE", "BASE_DAILY", "MATCH_DAY_BASE"):
        return _solve_schedule(ss, db, run, mode, t0)
    if scene == "SHOP_CORE_BOX":
        return _solve_shop(ss, db, run, t0)
    if scene == "CARD_UPGRADE":
        return _solve_card_upgrade(ss, db, run, t0)
    if scene == "CORE_BOX":
        return _solve_core_box_scene(ss, db, run, mode, t0)
    if scene == "COMBAT_STYLE":
        return _solve_combat_style(ss, db, run, t0)
    if scene == "QUEUE_STRATEGY":
        return _solve_queue_strategy(ss, db, run, t0)
    if scene == "COMPANION_PICK":
        return _solve_companion(ss, db, run, t0)
    if scene == "SETTLEMENT":
        return _solve_settlement(ss, run, t0)
    if scene == "RELAY_SPACE":
        return _out("RELAY_SPACE", "中继空间", ["确认已携带核心初始卡后再开始比赛；按 F8 开启自动窥屏"], t0)
    return _out(scene, "非策略画面", ["切入【团队看板/日程/商店/芯盒/队列策略】后自动推演"], t0, run_patch=drop_patch, skip=True)
