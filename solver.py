# -*- coding: utf-8 -*-
"""VCS v1.0.4 deterministic local tactical solver (pure stdlib, < 15 ms)."""

from __future__ import annotations

import itertools
import re
import time
from typing import Any

from corebox_solver import solve_core_box
from schedule_solver import solve_schedule_plan
from store import (
    ONBOARDING_KEYS,
    TALENT_KEYS,
    compute_active_modifiers,
    compute_team_talents,
    extract_modifiers_from_text,
    get_stream_max_people,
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


def _onboarding_status(current_run: dict[str, Any], just_done: str = "") -> str:
    ob = dict(_d(current_run.get("onboarding")))
    if just_done in ONBOARDING_KEYS:
        ob[just_done] = True
    done_cnt = sum(1 for k in ONBOARDING_KEYS if ob.get(k) is True)
    done_labels = [lbl for k, lbl in _ONBOARDING_LABELS if ob.get(k) is True]
    next_lbl = next((lbl for k, lbl in _ONBOARDING_LABELS if ob.get(k) is not True), "")
    checked = "·".join(f"✓{lbl}" for lbl in done_labels) if done_labels else "未建档"
    if next_lbl:
        return f"[建档 {done_cnt}/4 {checked}] 下一步点底栏【{next_lbl}】"
    return "[建档 4/4 已就绪] 可正常推进日程/芯盒"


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
        "core_box_meta": dict(core_box_meta or {}),
        "run_patch": dict(run_patch or {}),
        "state_patch": dict(state_patch or {}),
        "skip": skip,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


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
        for p in _l(pw.get("protocols")):
            pd = _d(p)
            pn = _s(pd.get("name"))
            lv = _i(pd.get("level"))
            ms = _s(pd.get("main_skill"))
            subs = [str(x).strip() for x in _l(pd.get("sub_skills")) if str(x).strip()]
            if not pn or pn in ("NONE", "null"):
                continue
            entry: dict[str, Any] = {}
            if _s(pd.get("rarity")):
                entry["rarity"] = _s(pd.get("rarity"))
            if _i(pd.get("cost")) > 0:
                entry["cost"] = _i(pd.get("cost"))
            if ms:
                entry["main_skill"] = ms
            if subs:
                entry["sub_skills"] = subs
            all_txt = " ".join([ms] + subs)
            mods = extract_modifiers_from_text(all_txt)
            if lv > 0:
                lv_obj: dict[str, Any] = {}
                if ms:
                    lv_obj["main_skill"] = ms
                if subs:
                    lv_obj["sub_skills"] = subs
                if mods:
                    lv_obj["modifiers"] = mods
                if lv_obj:
                    entry.setdefault("levels", {})[str(lv)] = lv_obj
            if mods and not entry.get("modifiers"):
                entry["modifiers"] = mods
            if entry:
                patch.setdefault("protocols", {})[pn] = entry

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

    return patch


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

    lines = [
        f"【阵容】{len(names)}人(队:{_short(cap) or '待定'}): {roster_str} | {t_str}",
        f"【队长技】{bn}" + (f" — {be}" if be else "") if bn else "【队长技】未识别到队长技能描述",
    ]
    if gap_line:
        lines.append(gap_line)
    lines.append(_onboarding_status(run, just_done="team"))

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
    return _out("TEAM_BOARD", "参赛队伍 · 建档", lines, t0, run_patch=run_patch, state_patch=state_patch)


def _solve_subtab(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    sub = _d(ss.get("team_board_subtab"))
    tab = _s(sub.get("tab")).lower()
    run_patch: dict[str, Any] = {"team_board_subtab": sub}
    state_patch: dict[str, Any] = {}
    lines: list[str] = []

    if tab == "relay":
        clean_cards = []
        for c in _l(sub.get("cards")):
            cd = _d(c)
            nm = _s(cd.get("name"))
            if not nm or nm.upper() == "NONE" or re.fullmatch(r"等级\s*\d+", nm):
                continue
            lvl = _i(cd.get("level"))
            clean_cards.append(f"{nm}(等级{lvl})" if lvl > 0 else nm)
        if clean_cards:
            lines.append(f"【中继初始卡】({len(clean_cards)}张): " + "、".join(clean_cards))
        else:
            lines.append("【中继初始卡】(0张): 暂未携带")
        lines.append(_onboarding_status(run, just_done="relay"))
        title = "团队看板 · 中继空间"

    elif tab == "protocol":
        protos = [p for p in _l(sub.get("protocols")) if isinstance(p, dict) and _s(p.get("name"))]
        cap_bonus = _i(_d(run.get("protocol_effects")).get("stream_cap_bonus"))
        parts: list[str] = []
        for p in protos:
            pn = _s(p.get("name"))
            lv = _i(p.get("level"))
            rar = _s(p.get("rarity"))
            eff = _s(p.get("effect"))
            m_cap = re.search(r"同时参与直播人数上限\s*\+\s*(\d+)", f"{pn} {eff}")
            if m_cap:
                cap_bonus = max(cap_bonus, int(m_cap.group(1)))
            elif "天师Master" in pn and cap_bonus == 0:
                cap_bonus = 1
            tag = f"{pn}" + (f" LV.{lv}" if lv > 0 else "") + (f" {rar}" if rar else "")
            if eff:
                tag += f" ({eff})"
            parts.append(tag)
        max_p = 2 + cap_bonus
        if parts:
            lines.append("【已激活协议】" + "；".join(parts))
            if cap_bonus > 0:
                lines.append(f"【同播上限】直播上限+{cap_bonus} ➔ 最多 {max_p} 人同播")
        else:
            lines.append("【已激活协议】暂未识别到已装备协议")
        lines.append(_onboarding_status(run, just_done="protocol"))
        cap = _s(run.get("captain"))
        if cap:
            state_patch["leader_skills"] = f"★{_short(cap)} | 同播{max_p}人"
        title = "团队看板 · 协议"

    elif tab == "record":
        rs = _i(sub.get("record_score"))
        if rs > 0:
            lines.append(f"【参赛记录】评分 {rs}")
            state_patch["intel_note"] = f"记录分{rs}"
        else:
            lines.append("【参赛记录】已记录页面（未检出评分数值）")
        lines.append(_onboarding_status(run, just_done="record"))
        title = "团队看板 · 参赛记录"

    elif tab == "level":
        cl = _i(sub.get("challenge_level"))
        lines.append(f"【挑战等级】LV.{cl}" if cl > 0 else "【挑战等级】未检出等级数值")
        title = "团队看板 · 挑战等级"
    else:
        lines.append("【团队看板】子页未分类，请切至【参赛记录/中继空间/协议】")
        title = "团队看板"

    return _out("TEAM_BOARD_SUBTAB", title, lines, t0, run_patch=run_patch, state_patch=state_patch)


def _solve_schedule(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], mode: str, t0: float) -> dict[str, Any]:
    res = solve_schedule_plan(ss, db, run, mode=mode)
    res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    return res


def _solve_shop(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    sh = _d(ss.get("shop"))
    box_name = _s(sh.get("core_box_name") or run.get("core_box_name"))
    pref = _preferred_attrs(box_name, db)
    total_pt = _i(sh.get("total_pt"))
    cart_cost = _i(sh.get("cart_cost"))
    items = [_d(x) for x in _l(sh.get("items")) if isinstance(x, dict) and _s(x.get("name"))]
    bag = [_d(x) for x in _l(sh.get("bag_cards")) if isinstance(x, dict) and _s(x.get("name"))]

    cart_cards = [c for c in bag if c.get("in_cart")]
    idle_bag = [c for c in bag if not c.get("in_cart")]

    # Score shop items: free > owned star-up > preferred attr > others
    buy_picks: list[str] = []
    free_items = [it for it in items if it.get("is_free") or _i(it.get("price")) == 0]
    for it in free_items:
        buy_picks.append(f"0PT白嫖【{_s(it['name'])}】")
    for it in items:
        if it in free_items:
            continue
        nm = _s(it["name"])
        price = _i(it.get("price"))
        attr = _card_attr(nm, it.get("attr"), db)
        if it.get("owned"):
            buy_picks.append(f"升星【{nm}】({price}PT)")
        elif attr and attr in pref:
            buy_picks.append(f"{attr}核心【{nm}】({price}PT)")

    over_budget = total_pt > 0 and cart_cost > total_pt
    gap_pt = max(0, cart_cost - total_pt)

    # Line 1: 【买】
    if over_budget:
        # Suggest unchecking the lowest-priority cart card
        def _drop_prio(c: dict[str, Any]) -> tuple[int, str]:
            nm = _s(c["name"])
            attr = _card_attr(nm, c.get("attr"), db)
            return (1 if (attr and attr in pref) else 0, nm)
        if cart_cards:
            drop_nm = _s(min(cart_cards, key=_drop_prio)["name"])
            buy_line = f"【买】预算超支 {cart_cost}/{total_pt}PT(差{gap_pt})! 先取消购物车【{drop_nm}】"
            if buy_picks:
                buy_line += "；优先保" + "、".join(buy_picks[:2])
        else:
            buy_line = f"【买】预算超支 {cart_cost}/{total_pt}PT(差{gap_pt})，先取消非核心待购卡"
    elif buy_picks:
        buy_line = "【买】" + "、".join(buy_picks[:3])
    elif items:
        cheapest = min(items, key=lambda x: _i(x.get("price"), 9999))
        buy_line = f"【买】无必拿免费/升星卡；按预算补【{_s(cheapest['name'])}】({_i(cheapest.get('price'))}PT)"
    else:
        buy_line = "【买】未识别到商品卡（检查画面是否含商店栏）"

    # Line 2: 【卖】
    if over_budget and idle_bag:
        def _sell_prio(c: dict[str, Any]) -> tuple[int, str]:
            nm = _s(c["name"])
            attr = _card_attr(nm, c.get("attr"), db)
            if nm in ("闪闪发光", "年功序列", "大发明家", "讨口子王"):
                return (2, nm)
            return (1 if (attr and attr in pref) else 0, nm)
        victim = _s(min(idle_bag, key=_sell_prio)["name"])
        sell_line = f"【卖】差{gap_pt}PT，若不减购可将无用废卡【{victim}】拖左侧回收(+30PT)，核心卡别卖"
    elif over_budget:
        sell_line = f"【卖】差{gap_pt}PT，当前无闲置废卡可回收，必须减购"
    else:
        sell_line = "【卖】有用核心卡别卖（仅无用废卡拖左侧回收+30PT/张）"

    # Line 3: 【放】 — only emit coordinates when full 6x6 grid is verified!
    cb_state = _d(ss.get("core_box"))
    grid_ok = bool(cb_state.get("grid_locked_ok"))
    grid_lines: list[str] = []
    if grid_ok:
        cb_res = solve_core_box(cb_state, run, db, mode="steady", mode_type="pve")
        grid_lines = cb_res["grid_lines"]
        cps = cb_res["card_placements"][:2]
        if cps:
            place_txt = "；".join(f"【{c['name']}】→({c['r']},{c['c']})({c['reason']})" for c in cps)
            place_line = f"【放】{place_txt}"
        else:
            place_line = f"【放】优先解锁 {cb_res['unlock_order'][:3]} 贴角色位"
    else:
        hint = f"({'/'.join(pref)}优先)" if pref else ""
        place_line = f"【放】当前非完整6×6盘面，先退回完整芯盒页再看落格坐标{hint}"

    lines = [buy_line, sell_line, place_line]
    mods = compute_active_modifiers(run, db)
    extra_notes: list[str] = []
    if box_name and pref:
        extra_notes.append(f"{box_name}推荐:{'/'.join(pref)}")
    if mods.get("cart_bulk_discount"):
        extra_notes.append("一次买够:2~5张享95%~80%折")
    rem_pt = total_pt - cart_cost
    if rem_pt >= 100:
        sh_lv = _i(sh.get("shop_level"))
        cap_txt = f"上限={sh_lv}级" if sh_lv > 0 else "上限=商店等级"
        extra_notes.append(f"余{rem_pt}PT可点【心得升级】(耗60~200PT,{cap_txt})")
    if extra_notes:
        lines.append("【提示】" + " | ".join(extra_notes))

    run_patch: dict[str, Any] = {}
    if box_name:
        run_patch["core_box_name"] = box_name
    if _i(sh.get("stars")) > 0:
        run_patch["stars"] = _i(sh.get("stars"))
    return _out("SHOP_CORE_BOX", f"商店 · {box_name or '芯盒'}", lines, t0, grid_lines=grid_lines, run_patch=run_patch)


def _solve_core_box_scene(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], mode: str, t0: float) -> dict[str, Any]:
    cb_state = _d(ss.get("core_box"))
    cb_res = solve_core_box(cb_state, run, db, mode=mode, mode_type="pve")
    box_name = cb_res["core_box_name"]
    order = cb_res["unlock_order"]
    k_tgt = cb_res["unlock_k_target"]
    fit = cb_res["fighters_fit"]
    ftgt = cb_res["fighters_target"]

    lines: list[str] = []
    if cb_res["suggest_reset"]:
        lines.append("【先点顶栏 ↻ 重置】(免费退格，可摆3人/更高分)")
    order_str = " → ".join(f"({r},{c})" for r, c in order) if order else "无需开格"
    lines.append(f"【开格 {len(order)}/{k_tgt}】{order_str}")

    fps = cb_res["fighter_placements"]
    if fps:
        fp_str = "  ".join(f"0{f['slot']}:{_short(f['name'])}→({f['r']},{f['c']})" for f in fps)
        lines.append(f"【摆人 {fit}/{ftgt}】{fp_str}")

    cps = cb_res["card_placements"]
    if cps:
        cp_str = "  ".join(f"{c['name']}→({c['r']},{c['c']})" for c in cps[:4])
        lines.append(f"【放卡】{cp_str}")

    meta = {
        "core_box_name": box_name,
        "suggest_reset": cb_res["suggest_reset"],
        "fighters_fit": fit,
        "fighters_target": ftgt,
        "unlock_count": len(order),
        "unlock_k_target": k_tgt,
        "score": cb_res["score"],
        "solver_ms": cb_res["elapsed_ms"],
    }
    run_patch = {"core_box_name": box_name}
    if _i(cb_state.get("stars")) > 0:
        run_patch["stars"] = _i(cb_state.get("stars"))
    state_patch = {"core_gap": f"{box_name} {fit}/{ftgt}人"}
    return _out(
        "CORE_BOX",
        f"芯盒 · {box_name} ({len(order)}/{k_tgt}格)",
        lines,
        t0,
        grid_lines=cb_res["grid_lines"],
        core_box_meta=meta,
        run_patch=run_patch,
        state_patch=state_patch,
    )


def _solve_protocol_warehouse(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    pw = _d(ss.get("protocol_warehouse"))
    protos = [p for p in _l(pw.get("protocols")) if isinstance(p, dict) and _s(p.get("name"))]
    lines: list[str] = []
    pdet_in: list[dict[str, Any]] = []
    for p in protos[:4]:
        pn = _s(p.get("name"))
        lv = _i(p.get("level"))
        rar = _s(p.get("rarity"))
        ms = _s(p.get("main_skill"))
        subs = [str(x).strip() for x in _l(p.get("sub_skills")) if str(x).strip()]
        hdr = f"{pn}" + (f" LV.{lv}" if lv > 0 else "") + (f" {rar}" if rar else "")
        mods = extract_modifiers_from_text(" ".join([ms] + subs))
        mod_tags = []
        if mods.get("stream_cap_bonus"):
            mod_tags.append(f"同播+{mods['stream_cap_bonus']}")
        if mods.get("init_pt"):
            mod_tags.append(f"初始+{mods['init_pt']}PT")
        if mods.get("train_pct"):
            for tk, tv in mods["train_pct"].items():
                mod_tags.append(f"{tk[:2]}+{int(round(tv*100))}%")
        if mods.get("stream_fans_pct"):
            mod_tags.append(f"直播+{int(round(mods['stream_fans_pct']*100))}%")
        suffix = f" ({' / '.join(mod_tags)})" if mod_tags else (f" — {ms[:24]}" if ms else "")
        lines.append(f"【协议】{hdr}{suffix}")
        if pw.get("is_detail"):
            pdet_in.append({"name": pn, "level": lv, "rarity": rar, "effect": "；".join([ms] + subs)})
    if not lines:
        lines.append("【协议】未检出协议词条，请翻至具体协议卡片或详情页")
    run_patch = {"team_board_subtab": {"tab": "protocol", "protocols": pdet_in}} if pdet_in else {}
    return _out("PROTOCOL_WAREHOUSE", "协议库 · 加成录入", lines, t0, run_patch=run_patch)


def _solve_combat_style(ss: dict[str, Any], db: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    cs = _d(ss.get("combat_style"))
    char_name = resolve_char_alias(_s(cs.get("character")), db)
    will = _i(cs.get("will"))
    nxt = next((th for th in WILL_THRESHOLDS if th > will), None)
    will_str = f"意志{will}(距下档{nxt}差{nxt - will})" if nxt is not None else f"意志{will}(已满档)"
    pref = _preferred_attrs(_s(run.get("core_box_name")), db)
    board_attrs = _d(cs.get("board_card_attrs"))
    styles = [_d(s) for s in _l(cs.get("styles")) if isinstance(s, dict) and _s(s.get("name"))]

    names_set = {_s(s["name"]) for s in styles}
    best_name = ""
    best_sc = -1
    if "砥牙" in names_set and "武牙" in names_set:
        best_name = "砥牙(3号位承伤分担1号位50%抗压) 或 武牙(输出补破招)"
    else:
        for st in styles:
            nm = _s(st["name"])
            attr = _norm_attr(st.get("attr")) or STYLE_TO_ATTR.get(nm, "")
            sc = _i(board_attrs.get(attr)) * 10 + (20 if attr in pref else 0)
            if sc > best_sc:
                best_sc = sc
                best_name = f"{nm}({attr})" if attr else nm
    lines = [
        f"【流派】{_short(char_name) or '当前角色'} | {will_str}",
        f"【推荐】{best_name or '按芯盒主力属性选对应盾/剑流派'}",
    ]
    return _out("COMBAT_STYLE", "流派切换", lines, t0)


def _solve_queue_strategy(ss: dict[str, Any], run: dict[str, Any], t0: float) -> dict[str, Any]:
    qs = _d(ss.get("queue_strategy"))
    ef = _norm_attr(qs.get("enemy_first_strategy"))
    of = _norm_attr(qs.get("our_strategy"))
    rnd = _s(qs.get("round_label"))
    burst = _s(qs.get("burst_rule"))
    or_v, er_v = _i(qs.get("our_rating")), _i(qs.get("enemy_rating"))
    hdr = f"【{rnd} · 爆点:{burst}】" if (rnd and burst) else (f"【{rnd}】" if rnd else "【克制环】")
    lines = [f"{hdr}破招 > 格挡 > 会心 > 闪避 > 破招"]
    if ef and ef in COUNTERED_BY:
        need = COUNTERED_BY[ef]
        rt_txt = f" ({or_v} VS {er_v})" if (or_v > 0 and er_v > 0) else ""
        if of == need:
            lines.append(f"【首发克制】已用【{of}】完克敌方【{ef}】{rt_txt}，直接开战！")
        else:
            lines.append(f"【首发克制】敌方【{ef}】 ➔ 我方切【{need}】克制碾压{rt_txt} (可点左上返回→编辑芯盒)")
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
    state_patch = {"intel_note": f"敌首发{ef}→克制{COUNTERED_BY[ef]}"} if ef in COUNTERED_BY else {}
    return _out("QUEUE_STRATEGY", f"{rnd or '队列策略'} · 克制", lines, t0, state_patch=state_patch)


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
    pref = _preferred_attrs(_s(run.get("core_box_name")), db)
    cards = [_d(c) for c in _l(cu.get("cards")) if isinstance(c, dict) and _s(c.get("name"))]
    cands = [c for c in cards if (lim == 0 or _i(c.get("level"), 0) == 0 or _i(c.get("level"), 0) < lim)]
    univ = {"闪闪发光", "年功序列", "大发明家", "讨口子王", "高能时刻"}
    def _prio(c: dict[str, Any]) -> tuple[int, int, str]:
        nm = _s(c["name"])
        attr = _card_attr(nm, c.get("attr"), db)
        if nm in univ:
            return (0, _i(c.get("level"), 1), nm)
        if attr and attr in pref:
            return (1, _i(c.get("level"), 1), nm)
        return (2, _i(c.get("level"), 1), nm)
    cands.sort(key=_prio)
    cap_str = f"{lim}级" if lim > 0 else "商店等级"
    lines = [f"【升级限制】商店等级 {sh_lv or '?'} ➔ 心得卡最高升至 {cap_str} (耗60~200PT/次 · 余{pt}PT)"]
    if cands:
        top_txt = "、".join(f"【{_s(c['name'])}】" + (f"(Lv.{_i(c['level'])})" if _i(c.get("level")) > 0 else "") for c in cands[:3])
        lines.append(f"【优先升星】{top_txt}（先升主力相邻核心卡）")
    else:
        lines.append("【优先升星】当前可见卡已达升级上限，先提升商店等级或回商店买核心卡")
    return _out("CARD_UPGRADE", f"心得升级 · 上限{cap_str}", lines, t0)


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
    mode: str = "steady",
) -> dict[str, Any]:
    """Dispatch deterministic local tactical solver by detected screen scene."""
    t0 = time.perf_counter()
    ss = _d(screen_state)
    db = _d(gamedata)
    run = _d(current_run)
    scene = _s(ss.get("scene")) or "UNKNOWN"

    if scene == "TEAM_BOARD":
        return _solve_team_board(ss, db, run, t0)
    if scene == "TEAM_BOARD_SUBTAB":
        return _solve_subtab(ss, db, run, t0)
    if scene == "PROTOCOL_WAREHOUSE":
        return _solve_protocol_warehouse(ss, db, run, t0)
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
        return _solve_queue_strategy(ss, run, t0)
    if scene == "COMPANION_PICK":
        return _solve_companion(ss, db, run, t0)
    if scene == "SETTLEMENT":
        return _solve_settlement(ss, run, t0)
    if scene == "RELAY_SPACE":
        return _out("RELAY_SPACE", "中继空间", ["确认已携带核心初始卡后再开始比赛；按 F8 刷新记录"], t0)
    return _out(scene, "非策略画面", ["切入【团队看板/日程/商店/芯盒/队列策略】后按 F8/F9"], t0, skip=True)
