# -*- coding: utf-8 -*-
"""VCS v1.1.5 local offline tactical solver (thread-safe, zero ghost prompts)."""
from __future__ import annotations

import copy, re, threading, time
from typing import Any

from corebox_solver import (
    _match_preset, clear_corebox_cache, evaluate_cards_on_masks,
    get_box_init_unlocked, make_corebox_cache_key, resolve_card_spec, solve_core_box,
)
from schedule_solver import clear_schedule_cache, solve_schedule_plan
from store import (
    TALENT_KEYS, _dedupe_strs, apply_run_patch, check_protocol_equip_sync, compute_team_talents,
    evaluate_protocol_at, extract_modifiers_from_text, get_stream_max_people,
    parse_card_tooltip_to_dsl, resolve_char_alias, short_char_name,
)

WILL_TH = (0, 30, 60, 90, 150, 210, 240, 270, 390, 450, 540, 630, 720, 900, 1100, 1300, 1550, 1800, 2400, 3000)
COUNTER_BEATS = {"破招": "格挡", "格挡": "会心", "会心": "闪避", "闪避": "破招"}
COUNTERED_BY = {v: k for k, v in COUNTER_BEATS.items()}
_QUAL_COST = {"绿": 2000, "蓝": 6000, "紫": 12000, "金": 25000, "SSR": 25000}
_TAB_ZH = {"team": "参赛队伍", "record": "参赛记录", "relay": "中继心得", "level": "挑战等级", "protocol": "本局协议"}
_MOD_INT = (
    ("stream_cap_bonus", "同播+{}"),
    ("daily_stress_heal", "每日降压{}"),
    ("init_pt", "初始{:+d}PT"),
    ("init_fans", "初始粉{:+d}"),
    ("init_will", "初始意志{:+d}"),
    ("init_logic", "初始逻辑{:+d}"),
    ("init_sense", "初始感知{:+d}"),
    ("emotion_talk_bonus", "情管+{}"),
    ("train_stress_delta", "训压{:+d}"),
    ("night_chat_lucky_extra", "夜聊单人再-{}"),
    ("free_high_cards", "免费高阶卡+{}"),
    ("date_stress_heal", "约会-{}"),
    ("card_upgrade_cap_bonus", "升卡上限+{}"),
    ("shop_refresh_bonus", "刷新+{}"),
    ("diff_last_train_stress_delta", "换训压{:+d}"),
    ("same_last_train_stress_delta", "连训压{:+d}"),
    ("init_shop_level_bonus", "初始商店+{}"),
    ("has_night_chat", "夜聊降压"),
    ("has_miracle_cup", "晚间奇迹杯"),
    ("has_date", "约会"),
    ("has_mercenary", "雇佣兵"),
    ("can_swap_captain", "轮值队长"),
    ("extra_intel_prob", "额外情报"),
    ("cart_bulk_discount", "一次买够折扣"),
    ("card_upgrade_discount", "升卡打折"),
    ("has_pressure_event", "压力事件"),
)
_MOD_PCT = (
    ("fans_growth_pct", "粉丝"),
    ("pt_growth_pct", "积分"),
    ("will_growth_pct", "意志"),
    ("logic_growth_pct", "逻辑"),
    ("sense_growth_pct", "感知"),
    ("train_all_pct", "全训"),
    ("train_great_prob", "斐然"),
    ("stream_hot_prob", "火热"),
)
_LOCKED_CACHE_LOCK, _SHOP_CACHE, _LOCKED_COREBOX_CACHE = threading.Lock(), {}, {"key": None, "result": None}
def clear_solver_cache() -> None:
    with _LOCKED_CACHE_LOCK:
        _LOCKED_COREBOX_CACHE.update(key=None, result=None)
        _SHOP_CACHE.clear()
    clear_corebox_cache()
    clear_schedule_cache()
_STATIC = {"TODAY_ITINERARY": ("今日行程", ["【已同步】点击空白处进入下一天"]), "COMPANION_PICK": ("同行事件", ["【同行提醒】优先补才艺缺口或主力高好感"]),
           "RELAY_SPACE": ("中继空间", ["确认已携带核心初始卡后再开始比赛；按 F8 开启自动识别"])}
def _d(v: Any) -> dict[str, Any]: return v if isinstance(v, dict) else {}
def _l(v: Any) -> list[Any]: return v if isinstance(v, list) else []
def _s(v: Any) -> str: return v.strip() if isinstance(v, str) else ""
def _sh(nm: str, db: dict[str, Any] | None = None) -> str: return short_char_name(nm, db)
def _norm_attr(raw: Any) -> str: return next((a for a in ("破招", "格挡", "会心", "闪避") if a in _s(raw)), "")
def _fmt_pct(v: Any) -> str:
    p = round(float(v) * 100.0, 1)
    return f"{int(p):+d}%" if p.is_integer() else f"{p:+.1f}%"
def _i(v: Any, default: int = 0) -> int:
    if isinstance(v, bool) or v is None: return default
    if isinstance(v, (int, float)): return int(round(v))
    return int(m.group(0)) if (m := re.search(r"-?\d+", str(v).replace(",", ""))) else default
def _pref_attrs(box_name: str, db: dict[str, Any]) -> list[str]:
    bn = _s(box_name).strip("《》").strip()
    if not bn:
        return []
    presets = _d(_d(db.get("core_box_presets")).get("presets")) or _d(db.get("core_boxes"))
    fallback = _d(db.get("core_boxes"))
    keys = list(dict.fromkeys((*presets.keys(), *fallback.keys())))
    matched = next((k for k in keys if k and k == bn), None)
    if matched is None and len(bn) >= 2:
        matched = next((k for k in keys if k and (k in bn or bn in k)), None)
    if matched is None:
        return []
    entry = _d(presets.get(matched)) or _d(fallback.get(matched))
    return [str(a) for a in _l(entry.get("preferred_attrs")) if a]
def _fmt_mods(mods: dict[str, Any]) -> str:
    tags = [tpl.format(mods[k]) for k, tpl in _MOD_INT if mods.get(k)]
    sfp, spp = float(mods.get("stream_fans_pct") or 0), float(mods.get("stream_pt_pct") or 0)
    if sfp and sfp == spp:
        tags.append(f"直播{_fmt_pct(sfp)}")
    else:
        if sfp:
            tags.append(f"直播粉{_fmt_pct(sfp)}")
        if spp:
            tags.append(f"直播PT{_fmt_pct(spp)}")
    tags += [f"{z}{_fmt_pct(mods[k])}" for k, z in _MOD_PCT if mods.get(k)]
    if gc := _s(mods.get("grant_card")):
        tags.append(f"送【{gc}】")
    if gb := _s(mods.get("grant_core_box")):
        tags.append(f"赐【{gb}】")
    if isinstance(mods.get("cart_discount_tiers"), dict) and mods["cart_discount_tiers"]:
        best_disc = max((float(v) for v in mods["cart_discount_tiers"].values() if isinstance(v, (int, float))), default=0.0)
        if best_disc > 0:
            tags.append(f"满件最高{_fmt_pct(-best_disc)}")
    return " / ".join(tags + [f"{tk[:2]}{_fmt_pct(tv)}" for tk, tv in _d(mods.get("train_pct")).items() if tv])
def _score_protocol(name: str, equipped: bool, db: dict[str, Any]) -> float:
    ev = evaluate_protocol_at(name, db=db)
    if not ev.get("found"):
        return 1.0 + (0.5 if equipped else 0.0)
    rarity_w = {"SSR": 50.0, "SR": 26.0, "R": 12.0}.get(_s(ev.get("rarity")).upper(), 15.0)
    lv = max(1, int(ev.get("level") or 1))
    st = max(1, int(ev.get("stars") or 1))
    act = _d(ev.get("active_modifiers"))
    val = rarity_w + lv * 0.8 + st * 4.0
    val += float(act.get("stream_cap_bonus") or 0) * 45.0
    val += 30.0 if act.get("has_miracle_cup") else 0.0
    val += 24.0 if act.get("has_night_chat") else 0.0
    val += 14.0 if act.get("has_date") else 0.0
    val += 18.0 if act.get("grant_core_box") else 0.0
    val += 10.0 if act.get("grant_card") else 0.0
    val += float(act.get("free_high_cards") or 0) * 20.0
    val += float(act.get("daily_stress_heal") or 0) * 1.4
    val += float(act.get("emotion_talk_bonus") or 0) * 1.5
    val += float(act.get("train_all_pct") or 0) * 120.0
    val += sum(float(v) for v in _d(act.get("train_pct")).values()) * 60.0
    val += float(act.get("stream_fans_pct") or 0) * 100.0
    val += float(act.get("stream_pt_pct") or 0) * 80.0
    val += float(act.get("train_great_prob") or 0) * 80.0
    val += float(act.get("stream_hot_prob") or 0) * 60.0
    val += float(act.get("init_pt") or 0) * 0.06
    val += float(act.get("init_fans") or 0) * 0.002
    val += (float(act.get("init_will") or 0) + float(act.get("init_logic") or 0) + float(act.get("init_sense") or 0)) * 0.25
    val += float(act.get("shop_refresh_bonus") or 0) * 2.0
    val += float(act.get("card_upgrade_cap_bonus") or 0) * 8.0
    val += 8.0 if act.get("card_upgrade_discount") else 0.0
    val += 10.0 if act.get("cart_bulk_discount") else 0.0
    val += float(act.get("init_shop_level_bonus") or 0) * 12.0
    val += 0.25 if equipped else 0.0
    return round(val, 4)
def _out(scene: str, title: str, lines: list[str], t0: float, *, grid_lines=None, board_layout=None,
         core_box_meta=None, run_patch=None, state_patch=None, skip: bool = False, extra: dict[str, Any] | None = None):
    res = {"scene": scene, "title": title, "lines": lines, "grid_lines": grid_lines or [],
           "board_layout": board_layout, "core_box_meta": core_box_meta or {}, "run_patch": run_patch or {},
           "state_patch": state_patch or {}, "skip": skip, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
    if extra: res.update(extra)
    return res

def _relay_cost(c: dict[str, Any], db: dict[str, Any]) -> int:
    if (p := _i(c.get("cost") or c.get("inherit_cost"))) > 0: return p
    ce = _d(_d(db.get("cards")).get(_s(c.get("name"))))
    return _i(ce.get("inherit_cost")) or _QUAL_COST.get(_s(ce.get("quality")) or "绿", 2000)
def _relay_knapsack(cards: list[dict[str, Any]], budget: int, db: dict[str, Any], max_slots: int = 5) -> list[tuple[str, int, int]]:
    cdb = _d(db.get("cards"))
    items: list[tuple[str, int, int]] = []
    for c in cards:
        nm = _s(c.get("name"))
        if not nm or nm.upper() == "NONE":
            continue
        ce = _d(cdb.get(nm))
        cost = _relay_cost(c, db)
        val = (
            _i(ce.get("rarity"), 1) * 100
            + max(1, _i(c.get("level"), 1)) * 12
            + (25 if ce.get("has_trait") else 0)
        )
        items.append((nm, cost, val))
    cap_k = max(1, int(max_slots or 5))
    if budget <= 0 or not items:
        return items[:cap_k]
    # Sparse 0-1 knapsack DP bounded by both budget AND slot count.
    dp: dict[tuple[int, int], tuple[int, tuple[int, ...]]] = {(0, 0): (0, ())}
    for idx, (_, cost, val) in enumerate(items):
        if cost > budget:
            continue
        updates: dict[tuple[int, int], tuple[int, tuple[int, ...]]] = {}
        for (spent, cnt), (cur_val, idxs) in dp.items():
            if cnt >= cap_k:
                continue
            ns = spent + cost
            if ns > budget:
                continue
            nv = cur_val + val
            nk = (ns, cnt + 1)
            prev = updates.get(nk) or dp.get(nk)
            if prev is None or nv > prev[0]:
                updates[nk] = (nv, idxs + (idx,))
        dp.update(updates)
        if len(dp) > 3000:
            unit = max(1, budget // 300)
            bucketed: dict[tuple[int, int], tuple[int, tuple[int, ...]]] = {}
            for (spent, cnt), state in dp.items():
                bk = ((spent // unit) * unit, cnt)
                if bk not in bucketed or state[0] > bucketed[bk][0]:
                    bucketed[bk] = state
            dp = bucketed
    best_idxs: tuple[int, ...] = ()
    best_val = -1
    for (spent, cnt), (cur_val, idxs) in dp.items():
        if cnt <= cap_k and cur_val > best_val and sum(items[i][1] for i in idxs) <= budget:
            best_val = cur_val
            best_idxs = idxs
    return [items[i] for i in best_idxs]
def _parse_tgt(ss: dict[str, Any], run: dict[str, Any], pat: str) -> int:
    return next((int(m.group(1)) for ob in _l(ss.get("objectives")) + _l(run.get("objectives"))
                 if not _d(ob).get("done") and (m := re.search(pat, _s(_d(ob).get("text"))))), 0)
def _est_k(run: dict[str, Any], db: dict[str, Any], box_name: str) -> int:
    mems = _l(run.get("members"))
    ms = _d(run.get("member_stats"))
    cdb = _d(db.get("characters"))
    ts = 0
    for m in mems:
        m_stats = _d(ms.get(m))
        raw_sense = m_stats.get("sense")
        if raw_sense is not None:
            ts += _i(raw_sense)
        else:
            ts += _i(_d(_d(cdb.get(m)).get("base_stats")).get("sense"), 50)
    init_u_cnt = get_box_init_unlocked(box_name, db, "pve")
    tbl = _d(_d(db.get("cultivation_rules")).get("board_unlock_tables")).get(
        "cunhaojian_pve" if "村好剑" in box_name else "standard_pve"
    ) or ()
    cur = init_u_cnt
    for cnt, th in tbl:
        if ts >= _i(th):
            cur = max(cur, _i(cnt))
    return max(_i(run.get("unlocked_budget_k")), max(0, cur - init_u_cnt))
def _preview(run: dict[str, Any], rp: dict[str, Any], db: dict[str, Any]) -> dict[str, Any]:
    eff = copy.deepcopy(run)
    apply_run_patch(eff, rp, {}, db)
    return eff
def _dossier(eff: dict[str, Any], db: dict[str, Any]) -> list[str]:
    mems, cap, ob = _l(eff.get("members")), resolve_char_alias(_s(eff.get("captain")), db), _d(eff.get("onboarding"))
    cbn = _s(_d(eff.get("captain_buff")).get("name"))
    if mems:
        ts = compute_team_talents(eff, db)
        ct = f"★{_sh(cap, db)}" + (f"·{cbn}" if cbn else "") if cap else "队长待定"
        l1 = f"【参赛队伍】{len(mems)}人({ct}) {'/'.join(_sh(m, db) for m in mems[:4])}" + (f" | {ts}" if ts else "")
    else:
        l1 = "【参赛队伍】待同步 → 点底栏【参赛队伍】"
    rs, rm = _i(eff.get("record_score")), _d(eff.get("record_modifiers"))
    l2 = (f"【参赛记录】评分 {rs or '?'} | 加成: {_fmt_mods(rm) or '无额外增减 ✓'}"
          if ob.get("record") else f"【参赛记录】评分 {rs or '待扫'}")
    rc = [c for c in _l(eff.get("relay_cards")) if isinstance(c, dict) and _s(c.get("name"))]
    l3 = ((f"【中继心得】已选{len(rc)}张: " + "、".join(_s(c["name"]) for c in rc[:5]) if rc else "【中继心得】0张 ✓")
          if ob.get("relay") else "【中继心得】待同步")
    l4 = f"【挑战等级】LV.{_i(eff.get('challenge_level'))}" if _i(eff.get("challenge_level")) > 0 else "【挑战等级】待同步"
    pdet, rps = _d(eff.get("protocol_details")), _dedupe_strs(_l(eff.get("run_protocols")))
    ptags = [f"{pn} LV.{ev['level']}" + (f"({br})" if (br := _fmt_mods(ev["active_modifiers"])) else "")
             for pn in rps[:4] if (ev := evaluate_protocol_at(pn, level=_i(_d(pdet.get(pn)).get("level")), db=db))["found"]]
    l5 = "【本局协议】" + ("；".join(ptags) if ptags else ("未选附加协议(0) ✓" if ob.get("protocol") else "待同步"))
    eqp, mp = _dedupe_strs(_l(db.get("equipped_protocol_skills"))), get_stream_max_people(eff, db)
    pdb = _d(db.get("protocols"))
    dtags = []
    for dn in eqp[:4]:
        ent = _d(pdb.get(dn))
        raw_lv = _i(ent.get("user_level")) or _i(ent.get("level"))
        det_lv = _i(_d(pdet.get(dn)).get("level"))
        lv_pick = max(raw_lv, det_lv)
        ev = evaluate_protocol_at(dn, level=lv_pick, db=db)
        if not ev["found"]:
            continue
        lv_s = f" LV.{ev['level']}" if lv_pick > 0 else "(未扫等级)"
        br = _fmt_mods(ev["active_modifiers"])
        dtags.append(f"{dn}{lv_s}" + (f"({br})" if br else ""))
    l6 = f"【默认协议】{'；'.join(dtags)} → 总同播上限 {mp} 人" if dtags else f"【默认协议】未录入 | 同播上限 {mp} 人"
    return [l1, l2, l3, l4, l5, l6]

def auto_harvest_gamedata(ss: dict[str, Any], gd: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(ss, dict): return {}
    patch, scene, pdb = {}, _s(ss.get("scene")), _d(gd.get("protocols"))
    if scene == "TEAM_BOARD":
        tb = _d(ss.get("team_board"))
        cap, cb = resolve_char_alias(_s(tb.get("captain")), gd), _d(tb.get("captain_buff"))
        if cap and cb.get("name") and cap in _d(gd.get("characters")):
            mlv = re.search(r"Lv\.?\s*(\d+)", _s(cb.get("name")), re.I)
            lv_str = mlv.group(1) if mlv else (str(_i(cb.get("level"))) if _i(cb.get("level")) > 0 else "")
            if lv_str and _s(cb.get("effect")):
                existing_lv = _d(_d(_d(_d(gd.get("characters")).get(cap)).get("captain_buff_levels")).get(lv_str))
                if not (_s(existing_lv.get("effect")) and _d(existing_lv.get("modifiers"))):
                    mods = extract_modifiers_from_text(_s(cb["effect"]), gd)
                    merged_mods = {**_d(existing_lv.get("modifiers")), **(mods or {})}
                    obj = {"effect": _s(cb["effect"]), **({"modifiers": merged_mods} if merged_mods else {})}
                    patch.setdefault("characters", {}).setdefault(cap, {}).setdefault("captain_buff_levels", {})[lv_str] = obj
    elif scene == "PROTOCOL_EQUIP":
        pe = _d(ss.get("protocol_equip"))
        cards = [c for c in _l(pe.get("cards")) if isinstance(c, dict) and _s(c.get("name")) in pdb]
        eq = [_s(c["name"]) for c in cards if c.get("equipped")]
        list_uneq = [_s(c["name"]) for c in cards if not c.get("equipped")]
        eq_sum = sum(_i(c.get("cost")) for c in cards if c.get("equipped"))
        raw_uc = pe.get("used_cap")
        used_cap: int | None = None if raw_uc is None else _i(raw_uc)
        explicit_uneq: list[str] = []
        dp = _d(pe.get("detail_protocol"))
        if (dpn := _s(dp.get("name"))) in pdb:
            ent = {k2: _i(dp[k1]) for k1, k2 in (("level", "user_level"), ("cost", "cost")) if _i(dp.get(k1)) > 0}
            if ent:
                patch.setdefault("protocols", {})[dpn] = ent
            if dp.get("equipped") is True and dpn not in eq:
                eq.append(dpn)
                eq_sum += _i(dp.get("cost"))
                list_uneq = [x for x in list_uneq if x != dpn]
            elif dp.get("equipped") is False:
                explicit_uneq.append(dpn)
                eq = [x for x in eq if x != dpn]
        cap_consistent = (used_cap is not None and used_cap > 0 and eq_sum == used_cap)
        if eq:
            patch["equipped_protocol_skills"] = _dedupe_strs(eq)
            patch["equipped_protocol_replace"] = cap_consistent
        # S-02 guard: when used_cap is None or eq_sum < used_cap, NEVER bulk-unequip list cards
        uneq = (list_uneq + explicit_uneq) if cap_consistent else explicit_uneq
        if uneq:
            patch["unequipped_protocol_skills"] = _dedupe_strs(uneq)
    elif scene == "PROTOCOL_WAREHOUSE":
        pw = _d(ss.get("protocol_warehouse"))
        if not pw.get("is_upgrade_preview"):
            is_det = bool(pw.get("is_detail"))
            for p in _l(pw.get("protocols")):
                pd = _d(p)
                if (pn := _s(pd.get("name"))) in pdb:
                    ent = {"owned": True}
                    lv = _i(pd.get("level"))
                    old_ent = _d(pdb.get(pn))
                    old_lv = max(_i(old_ent.get("user_level")), _i(old_ent.get("level")))
                    if lv > old_lv:
                        ent["user_level"] = ent["level"] = lv
                    if 1 <= _i(pd.get("stars")) <= 5:
                        old_st = max(_i(old_ent.get("user_stars")), _i(old_ent.get("stars")))
                        ent["user_stars"] = ent["stars"] = max(old_st, _i(pd["stars"]))
                    if _i(pd.get("cost")) > 0 and is_det:
                        ent["cost"] = _i(pd["cost"])
                    patch.setdefault("protocols", {})[pn] = ent
    if (tt := _d(ss.get("hovered_tooltip"))).get("lines") and _s(tt.get("name")):
        txt = "；".join(str(x).strip() for x in _l(tt["lines"]) if str(x).strip())
        patch.setdefault("cards", {})[_s(tt["name"])] = parse_card_tooltip_to_dsl(_s(tt["name"]), txt, _s(tt.get("attr")))
    return patch


def auto_harvest_profile(
    ss: dict[str, Any],
    gd: dict[str, Any],
    prof: dict[str, Any] | None = None,
    calibration_mode: bool = False,
) -> dict[str, Any]:
    """Harvest player-specific dynamic progression into account_profile.json."""
    if not isinstance(ss, dict):
        return {}
    _ = prof
    patch: dict[str, Any] = {}
    scene, pdb, cdb = _s(ss.get("scene")), _d(gd.get("protocols")), _d(gd.get("characters"))
    if scene == "PROTOCOL_EQUIP":
        pe = _d(ss.get("protocol_equip"))
        if _i(pe.get("max_cap")) > 0:
            patch["max_protocol_cap"] = _i(pe["max_cap"])
        if pe.get("used_cap") is not None and _i(pe.get("used_cap")) >= 0:
            patch["used_protocol_cap"] = _i(pe["used_cap"])
        cards = [c for c in _l(pe.get("cards")) if isinstance(c, dict) and _s(c.get("name")) in pdb]
        eq: list[str] = []
        eq_sum = 0
        uneq_explicit: list[str] = []
        for c in cards:
            cn = _s(c["name"])
            pe_ent: dict[str, int] = {}
            if _i(c.get("cost")) > 0:
                pe_ent["cost"] = _i(c["cost"])
            if 1 <= _i(c.get("stars")) <= 5:
                pe_ent["stars"] = _i(c["stars"])
            if pe_ent:
                patch.setdefault("protocols", {})[cn] = pe_ent
            if c.get("equipped"):
                eq.append(cn)
                eq_sum += _i(c.get("cost"))
        dp = _d(pe.get("detail_protocol"))
        if (dpn := _s(dp.get("name"))) in pdb:
            dent = dict(_d(_d(patch.get("protocols")).get(dpn)))
            if _i(dp.get("level")) > 0:
                dent["level"] = _i(dp["level"])
            if 1 <= _i(dp.get("stars")) <= 5:
                dent["stars"] = _i(dp["stars"])
            if _i(dp.get("cost")) > 0:
                dent["cost"] = _i(dp["cost"])
            if dent:
                patch.setdefault("protocols", {})[dpn] = dent
            if dp.get("equipped") is True and dpn not in eq:
                eq.append(dpn)
                eq_sum += _i(dp.get("cost"))
            elif dp.get("equipped") is False:
                uneq_explicit.append(dpn)
                eq = [x for x in eq if x != dpn]
        raw_uc = pe.get("used_cap")
        used_cap = None if raw_uc is None else _i(raw_uc)
        cap_consistent = (used_cap is not None and used_cap > 0 and eq_sum == used_cap) or (used_cap == 0 and _i(pe.get("max_cap")) > 0)
        if eq or (used_cap == 0 and _i(pe.get("max_cap")) > 0):
            patch["equipped_protocols"] = _dedupe_strs(eq)
            patch["equipped_protocol_replace"] = cap_consistent or (calibration_mode and bool(eq) and used_cap == eq_sum)
        if uneq_explicit:
            patch["unequipped_protocols"] = _dedupe_strs(uneq_explicit)
    elif scene == "PROTOCOL_WAREHOUSE":
        pw = _d(ss.get("protocol_warehouse"))
        if not pw.get("is_upgrade_preview"):
            for p in _l(pw.get("protocols")):
                pd = _d(p)
                if (pn := _s(pd.get("name"))) in pdb:
                    ent: dict[str, int] = {}
                    if _i(pd.get("level")) > 0:
                        ent["level"] = _i(pd["level"])
                    if 1 <= _i(pd.get("stars")) <= 5:
                        ent["stars"] = _i(pd["stars"])
                    if _i(pd.get("cost")) > 0 and pw.get("is_detail"):
                        ent["cost"] = _i(pd["cost"])
                    if ent:
                        patch.setdefault("protocols", {})[pn] = ent
    elif scene == "TEAM_BOARD_SUBTAB":
        sub = _d(ss.get("team_board_subtab"))
        if _s(sub.get("tab")).lower() == "protocol":
            for p in _l(sub.get("protocols")):
                pd = _d(p)
                if (pn := _s(pd.get("name"))) in pdb and _i(pd.get("level")) > 0:
                    ent = {"level": _i(pd["level"])}
                    if 1 <= _i(pd.get("stars")) <= 5:
                        ent["stars"] = _i(pd["stars"])
                    patch.setdefault("protocols", {})[pn] = ent
    elif scene == "PRE_RUN_OVERVIEW":
        ov = _d(ss.get("pre_run_overview"))
        for p in _l(ov.get("protocols")):
            pd = _d(p)
            if (pn := _s(pd.get("name"))) in pdb and _i(pd.get("level")) > 0:
                patch.setdefault("protocols", {})[pn] = {"level": _i(pd["level"])}
    elif scene == "PRE_RUN_ROSTER":
        pr = _d(ss.get("pre_run_roster"))
        for cd in _l(pr.get("candidate_details")):
            if not isinstance(cd, dict) or cd.get("locked"):
                continue
            cn = resolve_char_alias(_s(cd.get("name")), gd)
            if not cn or cn not in cdb:
                continue
            cent: dict[str, Any] = {}
            if 1 <= _i(cd.get("stars")) <= 5:
                cent["stars"] = _i(cd["stars"])
            if cd.get("affection") is not None and _i(cd.get("affection")) >= 0:
                cent["affection"] = _i(cd["affection"])
            tl = _d(cd.get("talents"))
            if all(k in tl for k in TALENT_KEYS) and sum(_i(tl[k]) for k in TALENT_KEYS) >= 2:
                cent["talents"] = {k: _i(tl[k]) for k in TALENT_KEYS}
            ist = {k: _i(cd[k]) for k in ("will", "logic", "sense") if _i(cd.get(k)) > 0}
            if len(ist) == 3:
                cent["initial_stats"] = ist
            if cent:
                patch.setdefault("characters", {})[cn] = cent
    elif scene == "TEAM_BOARD":
        tb = _d(ss.get("team_board"))
        cap = resolve_char_alias(_s(tb.get("captain")), gd)
        cb_name = _s(_d(tb.get("captain_buff")).get("name"))
        cb_lv = _i(_d(tb.get("captain_buff")).get("level"))
        if not cb_lv and (mlv := re.search(r"Lv\.?\s*(\d+)", cb_name, re.I)):
            cb_lv = int(mlv.group(1))
        for m in _l(tb.get("members")):
            md = _d(m)
            cn = resolve_char_alias(_s(md.get("name")), gd)
            if not cn or cn not in cdb:
                continue
            cent = {}
            if 1 <= _i(md.get("stars")) <= 5:
                cent["stars"] = _i(md["stars"])
            if md.get("affection") is not None and _i(md.get("affection")) >= 0:
                cent["affection"] = _i(md["affection"])
            tl = _d(md.get("talents"))
            if all(k in tl for k in TALENT_KEYS) and sum(_i(tl[k]) for k in TALENT_KEYS) >= 2:
                cent["talents"] = {k: _i(tl[k]) for k in TALENT_KEYS}
            if cn == cap and cb_lv >= 1:
                cent["captain_buff_level"] = cb_lv
            if cent:
                patch.setdefault("characters", {})[cn] = cent
    elif scene == "COMBAT_STYLE":
        cs = _d(ss.get("combat_style"))
        cn = resolve_char_alias(_s(cs.get("character")), gd)
        if cn and cn in cdb:
            un_s, lk_s = [], []
            for st_it in _l(cs.get("styles")):
                sd = _d(st_it)
                sn = _s(sd.get("name"))
                if not sn:
                    continue
                (lk_s if sd.get("locked") else un_s).append(sn)
            if un_s or lk_s:
                patch.setdefault("characters", {})[cn] = {"unlocked_styles": un_s, "locked_styles": lk_s}
    return patch

def _collect_inv(cb: dict[str, Any], run: dict[str, Any], db: dict[str, Any], is_shop: bool = False) -> dict[str, Any]:
    _ = is_shop  # Keep parameter for backwards compatibility; trusted trait cards are merged and deduped.
    raw_bn = _s(cb.get("core_box_name") or run.get("core_box_name"))
    matched = _match_preset(raw_bn, db, "pve")
    if matched is None:
        return {
            "box_name": raw_bn,
            "preset_found": False,
            "total_k": 0,
            "merged_bag": [],
            "missing_cards": 0,
            "eff_run": run,
            "members_synced": bool(_l(run.get("members"))),
        }
    bn, init_u, _, _, _ = matched
    bu_c = _i(cb.get("board_unlocked_cells"))
    spent = max(0, bu_c - init_u.bit_count()) if bu_c > 0 else 0
    cb_k = _i(cb.get("unlockable_k"))
    run_k = _i(run.get("unlocked_budget_k"))
    if cb_k > 0:
        total_k = max(cb_k + spent, run_k)
    elif run_k > 0:
        total_k = max(spent, run_k)
    else:
        total_k = max(spent, _est_k(run, db, bn))
    cdb = _d(db.get("cards"))

    def _grp(src):
        g: dict[str, list[tuple[str, int]]] = {}
        for rc in _l(src):
            rcd = _d(rc)
            cn = _s(rcd.get("name"))
            if cn and (not cdb or cn in cdb) and not rcd.get("in_cart"):
                attr = _s(rcd.get("attr")) or _s(_d(cdb.get(cn)).get("attr"))
                g.setdefault(cn, []).append((attr, max(1, _i(rcd.get("level"), 1))))
        return g

    vb = _grp(cb.get("bag_cards"))
    vbd = _grp(cb.get("board_matched_cards"))
    vetc = _grp(cb.get("equipped_trait_cards"))
    mown = _grp(run.get("owned_cards"))
    mrel = _grp(run.get("relay_cards"))
    merged = []
    unplaced = sum(len(v) for v in vb.values())
    for cn in dict.fromkeys((*vb, *vbd, *vetc, *mown, *mrel)):
        onb = vbd.get(cn, []) if len(vbd.get(cn, [])) >= len(vetc.get(cn, [])) else vetc.get(cn, [])
        mem = mown[cn] if cn in mown else mrel.get(cn, [])
        cnt = max(len(vb.get(cn, [])) + len(onb), len(mem))
        lvs = sorted([lv for _, lv in (mem + vb.get(cn, []) + onb) if lv > 1], reverse=True)
        attr = next((a for a, _ in (vb.get(cn, []) + onb + mem) if a), _s(_d(cdb.get(cn)).get("attr")))
        for i in range(cnt):
            merged.append({"name": cn, "attr": attr, "level": lvs[i] if i < len(lvs) else 1, "cid": f"{cn}#{i + 1}"})
    bt = _i(cb.get("board_total_cards"))
    bu = _i(cb.get("board_unknown_count"))
    if bt > 0 and len(merged) < unplaced + bt:
        miss = max(0, (unplaced + bt) - len(merged))
    elif bt > 0 and not bu:
        miss = 0
    else:
        miss = max(0, bu)
    return {
        "box_name": bn,
        "preset_found": True,
        "total_k": total_k,
        "merged_bag": merged,
        "missing_cards": miss,
        "eff_run": run,
        "members_synced": bool(_l(run.get("members"))),
    }


def _extract_unlocked_mask(cb: dict[str, Any]) -> int | None:
    raw = cb.get("current_unlocked_mask")
    if isinstance(raw, int) and raw > 0:
        return raw
    cells = cb.get("cells")
    if not isinstance(cells, list) or len(cells) != 6:
        return None
    mask = 0
    seen = 0
    for r, row in enumerate(cells):
        if not isinstance(row, list) or len(row) != 6:
            return None
        for c, cell in enumerate(row):
            st = _s(_d(cell).get("state")).lower()
            if st == "occluded":
                return None
            seen += 1
            if st in ("unlocked", "special", "mecha", "card"):
                mask |= 1 << (r * 6 + c)
    return mask if (seen == 36 and mask > 0) else None


def _fmt_cards_lines(cps: list[dict[str, Any]], pred_stars: int) -> list[str]:
    if not cps:
        return []
    out = []
    for i in range(0, len(cps), 4):
        chunk = cps[i : i + 4]
        prefix = "【放卡】" if i == 0 else "　　　　"
        text = "  ".join(f"{c['name']}→({c['r']},{c['c']})[{c['stars']}★]" for c in chunk)
        if i + 4 >= len(cps):
            text += f" (预计☆{pred_stars})"
        out.append(prefix + text)
    return out


def _solve_cb(ss, db, run, mode, t0):
    _ = mode  # dead parameter kept only in outer solve_tactics signature
    cb = _d(ss.get("core_box"))
    inv = _collect_inv(cb, run, db, False)
    if not inv["preset_found"]:
        return _out(
            "CORE_BOX",
            "芯盒 · 未识别",
            ["【提示】未识别芯盒名，请确认顶栏芯盒标题未被悬浮窗遮挡，或点【底牌】手动补充"],
            t0,
            board_layout=None,
        )
    bn, kv, bag, miss, er = inv["box_name"], inv["total_k"], inv["merged_bag"], inv["missing_cards"], inv["eff_run"]
    rp = {"core_box_name": bn, **({"owned_cards": bag} if bag else {}), **({"unlocked_budget_k": kv} if kv > 0 else {})}
    if miss > 0:
        return _out(
            "CORE_BOX",
            f"芯盒 · {bn} (待认卡 {len(bag)}/{len(bag) + miss})",
            [
                f"【① 先统计心得卡：已识 {len(bag)}/{len(bag) + miss} 张】",
                "【👉 一键认全】点免费【↻ 重置】或【心得升级】露名",
            ],
            t0,
            board_layout=None,
            run_patch=rp,
        )
    st_t = _parse_tgt(ss, run, r"总?星数[^\d]{0,4}(\d+)")
    tr_t = _parse_tgt(ss, run, r"激活\s*(\d+)\s*条?.*?特性")
    cur_u = _extract_unlocked_mask(cb)
    ck = make_corebox_cache_key(
        bn, "pve", kv, bag, er,
        cells=cb.get("cells"),
        star_target=st_t,
        trait_target=tr_t,
        current_unlocked_mask=cur_u,
        reset_allowed=True,
    )
    with _LOCKED_CACHE_LOCK:
        if _LOCKED_COREBOX_CACHE["key"] == ck and _LOCKED_COREBOX_CACHE["result"] is not None:
            res = copy.deepcopy(_LOCKED_COREBOX_CACHE["result"])
        else:
            res = solve_core_box(
                {"core_box_name": bn, "unlockable_k": kv, "bag_cards": bag, "cells": cb.get("cells")},
                er,
                db,
                star_target=st_t,
                trait_target=tr_t,
                current_unlocked_mask=cur_u,
                reset_allowed=True,
            )
            _LOCKED_COREBOX_CACHE["key"] = ck
            _LOCKED_COREBOX_CACHE["result"] = copy.deepcopy(res)
    ord_, fps, cps, ps = res["unlock_order"], res["fighter_placements"], res["card_placements"], res["pred_stars"]
    lines: list[str] = []
    if res.get("suggest_reset"):
        lines.append("【先重置】当前已开格含废格，请先点免费【↻ 重置】清格再按下方顺序开格")
    if not res.get("members_synced"):
        lines.append("【未扫队伍】请先点底栏【参赛队伍】同步属性（以下待扫01/02仅作格位参考）")
    lines.append("【坐标说明】坐标=(行,列)，从左上角(1,1)数；角色占2×2填左上角")
    lines.append(f"【开格 {len(ord_)}/{res['unlock_k_target']}】" + (" → ".join(f"({r},{c})" for r, c in ord_) or "无需开格"))
    if fps:
        fp_s = "  ".join(f"0{f['slot']}:{_sh(f['name'])}→({f['r']},{f['c']})" for f in fps)
        lines.append(f"【摆人 {res['fighters_fit']}/{res['fighters_target']}】{fp_s}")
    lines.extend(_fmt_cards_lines(cps, ps))
    return _out(
        "CORE_BOX",
        f"芯盒 · {bn} (共{len(bag)}张卡·开{kv}格·预计☆{ps})",
        lines,
        t0,
        board_layout=res["board_layout"],
        core_box_meta={"core_box_name": bn, "pred_stars": ps, "score": res["score"], "solver_ms": res["elapsed_ms"]},
        run_patch=rp,
        state_patch={"core_gap": f"{bn} {res['fighters_fit']}/{res['fighters_target']}人 ☆{ps}"},
    )


def _shop_pt_info(sh: dict[str, Any], ss: dict[str, Any], run: dict[str, Any]) -> tuple[int, bool]:
    for val in (sh.get("total_pt"), _d(ss.get("top_bar")).get("pt"), _d(run.get("resources")).get("pt")):
        if val is not None and _i(val) > 0:
            return _i(val), True
    return 0, False


def _solve_shop(ss, db, run, t0):
    sh = _d(ss.get("shop"))
    cdb = _d(db.get("cards"))
    inv = _collect_inv(sh, run, db, True)
    if not inv["preset_found"]:
        return _out(
            "SHOP_CORE_BOX",
            "商店 · 未识别芯盒",
            ["【提示】未识别芯盒名，请确认顶栏芯盒标题未被遮挡后再看买卡建议"],
            t0,
            board_layout=None,
        )
    bn, kv, bag, miss, er = inv["box_name"], inv["total_k"], inv["merged_bag"], inv["missing_cards"], inv["eff_run"]
    pref = _pref_attrs(bn, db)
    st_t = _parse_tgt(ss, run, r"总?星数[^\d]{0,4}(\d+)")
    tr_t = _parse_tgt(ss, run, r"激活\s*(\d+)\s*条?.*?特性")
    pt, pt_known = _shop_pt_info(sh, ss, run)
    items = [_d(x) for x in _l(sh.get("items")) if isinstance(x, dict) and _s(x.get("name"))]
    base_ck = make_corebox_cache_key(
        bn, "pve", kv, bag, er, cells=sh.get("cells"), star_target=st_t, trait_target=tr_t
    )
    items_sig = tuple(
        (
            _s(it["name"]),
            None if it.get("price") is None else _i(it.get("price")),
            bool(it.get("owned")),
            bool(it.get("is_free") is True),
            bool(it.get("est_price")),
        )
        for it in items
    )
    s_ck = (base_ck, pt, pt_known, miss, items_sig)
    rp = {"core_box_name": bn, **({"owned_cards": bag} if bag else {}), **({"unlocked_budget_k": kv} if kv > 0 else {})}
    with _LOCKED_CACHE_LOCK:
        hit = _SHOP_CACHE.get(s_ck)
        if hit is not None:
            return _out("SHOP_CORE_BOX", hit[0], list(hit[1]), t0, board_layout=copy.deepcopy(hit[2]), run_patch=rp)

    free = [it for it in items if it.get("is_free") is True]
    if miss > 0:
        lines = [f"【提示】芯盒已识 {len(bag)}/{len(bag) + miss} 张，补扫全卡后再给付费买卖定论（点【↻ 重置】或【心得升级】露名）"]
        if free:
            lines.append("【可先领】" + "、".join(f"免费领【{_s(fi['name'])}】" for fi in free))
        return _out("SHOP_CORE_BOX", f"商店 · {bn} (待补扫)", lines, t0, board_layout=None, run_patch=rp)

    base_sp = [resolve_card_spec(c, cdb) for c in bag]
    cb_r = solve_core_box(
        {"core_box_name": bn, "unlockable_k": kv, "bag_cards": bag, "cells": sh.get("cells")},
        er,
        db,
        star_target=st_t,
        trait_target=tr_t,
    )
    masks = cb_r.get("cached_top_states") or []
    mstyles = er.get("member_styles") if isinstance(er.get("member_styles"), dict) else None
    ms_map = _d(er.get("member_stats"))
    cdb_ch = _d(db.get("characters"))
    ts = sum(
        _i(_d(ms_map.get(m)).get("sense"))
        if _d(ms_map.get(m)).get("sense") is not None
        else _i(_d(_d(cdb_ch.get(m)).get("base_stats")).get("sense"), 50)
        for m in _l(er.get("members"))
    )
    ev_kw = {"star_target": st_t, "trait_target": tr_t, "member_styles": mstyles}
    cur_specs = list(base_sp)
    cur_v0 = float(cb_r["combat_power"])
    picks: list[str] = []

    # Step 1: explicitly free items first (never treat price==0 alone as free).
    for idx, fi in enumerate(free):
        fnm = _s(fi["name"])
        sp_f = resolve_card_spec(
            {"name": fnm, "attr": _s(fi.get("attr")), "level": 1, "cid": f"shop_free_{fnm}#{idx}", "price": 0},
            cdb,
        )
        pos_txt = ""
        if masks:
            res_f = evaluate_cards_on_masks(bn, pref, masks, cur_specs + [sp_f], ts, multi=False, **ev_kw)
            hit_p = next((ci for ci, s in res_f["placed"] if s["cid"] == sp_f["cid"]), None)
            if hit_p is not None:
                pos_txt = f"→({hit_p // 6 + 1},{hit_p % 6 + 1})"
                cur_v0 = float(res_f["ev"]["combat_power"])
        cur_specs.append(sp_f)
        picks.append(f"0PT白嫖【{fnm}】{pos_txt}")

    # Step 2: greedy marginal paid picks with strict remaining_pt deduction.
    remaining_pt = pt
    paid_pool = [
        (idx, it)
        for idx, it in enumerate(items)
        if it not in free and it.get("price") is not None and _i(it.get("price")) > 0
    ]
    used_paid: set[int] = set()
    unknown_price_cnt = sum(1 for it in items if it not in free and it.get("price") is None)
    for _ in range(2):
        best_cand = None
        for idx, it in paid_pool:
            if idx in used_paid:
                continue
            price = _i(it.get("price"))
            if pt_known and price > remaining_pt:
                continue
            cnm = _s(it["name"])
            sp = resolve_card_spec(
                {"name": cnm, "attr": _s(it.get("attr")), "level": 1, "cid": f"shop_{cnm}#{idx}", "price": price},
                cdb,
            )
            if masks:
                res_e = evaluate_cards_on_masks(bn, pref, masks, cur_specs + [sp], ts, multi=False, **ev_kw)
                dv = round(float(res_e["ev"]["combat_power"]) - cur_v0, 2)
                hit_p = next((ci for ci, s in res_e["placed"] if s["cid"] == sp["cid"]), None)
            else:
                dv = 20.0 if sp["attr"] in pref else 0.0
                hit_p = None
            if dv <= 0.5:
                continue
            ratio = dv / max(30, price)
            if best_cand is None or ratio > best_cand[0]:
                best_cand = (ratio, idx, it, sp, price, dv, hit_p)
        if best_cand is None:
            break
        _, b_idx, b_it, b_sp, b_price, b_dv, b_pos = best_cand
        used_paid.add(b_idx)
        cur_specs.append(b_sp)
        cur_v0 += b_dv
        if pt_known:
            remaining_pt -= b_price
        tag_price = f"估{b_price}PT" if b_it.get("est_price") else f"{b_price}PT"
        pos_txt = f"→({b_pos // 6 + 1},{b_pos % 6 + 1})" if b_pos is not None else ""
        verb = "再买1张" if b_it.get("owned") else "买"
        picks.append(f"{verb}【{_s(b_it['name'])}】{pos_txt}({tag_price},+{int(round(b_dv))}战力)")

    lines: list[str] = []
    if not cb_r.get("members_synced"):
        lines.append("【未扫队伍】请先点底栏【参赛队伍】同步属性（当前按空位粗估）")
    buy_line = f"【买】{'、'.join(picks)}" if picks else "【买】当前商品均不涨战力或PT不足，不买省PT（可刷新或去升级核心卡）"
    if not pt_known and (paid_pool or unknown_price_cnt > 0 or any(it not in free for it in items)):
        buy_line += "（PT待确认，请核对右上角余额）"
    if unknown_price_cnt > 0:
        buy_line += f"（另有{unknown_price_cnt}张卡价格待识别）"
    lines.append(buy_line)

    # Safe sell advice: only when past early fighter-filling stage (kv>=12), board is truly full,
    # and card is unused even at kv+4, green LV1 no-trait.
    placed_cids = {str(cp.get("cid")) for cp in cb_r.get("card_placements") or ()}
    board_full = (
        kv >= 12
        and len(placed_cids) > 0
        and len(placed_cids) < len(base_sp)
        and cb_r["unlock_k_target"] == len(cb_r["unlock_order"])
    )
    sells: list[str] = []
    if board_full:
        cb_plus = solve_core_box(
            {"core_box_name": bn, "unlockable_k": kv + 4, "bag_cards": bag, "cells": sh.get("cells")},
            er,
            db,
            star_target=st_t,
            trait_target=tr_t,
        )
        plus_cids = {str(cp.get("cid")) for cp in cb_plus.get("card_placements") or ()}
        for sp in base_sp:
            if (
                sp["cid"] not in placed_cids
                and sp["cid"] not in plus_cids
                and sp["quality"] == "绿"
                and sp["level"] <= 1
                and not sp["has_trait"]
            ):
                sells.append(sp["name"])
    if sells:
        lines.append(f"【卖】确认放不下且无特性：可回收 {'、'.join(f'【{x}】' for x in sells[:2])} (+30PT/张)")
    else:
        lines.append("【卖】有用/待开格保留，暂不卖卡")

    bl_out = cb_r.get("board_layout")
    with _LOCKED_CACHE_LOCK:
        if len(_SHOP_CACHE) >= 64:
            _SHOP_CACHE.clear()
        _SHOP_CACHE[s_ck] = (f"商店 · {bn}", tuple(lines), copy.deepcopy(bl_out))
    return _out("SHOP_CORE_BOX", f"商店 · {bn}", lines, t0, board_layout=bl_out, run_patch=rp)

def solve_tactics(screen_state: dict[str, Any], gamedata: dict[str, Any], current_run: dict[str, Any], mode: str = "auto") -> dict[str, Any]:
    t0, ss, db, run = time.perf_counter(), _d(screen_state), _d(gamedata), _d(current_run)
    scene = _s(ss.get("scene")) or "UNKNOWN"
    dropped = [c for c in _l(ss.get("dropped_cards")) if isinstance(c, dict) and _s(c.get("name"))]
    dp = {"owned_cards": dropped} if dropped else {}
    if scene == "STORY_OR_BATTLE":
        return _out("STORY_OR_BATTLE", "剧情/战斗演出中", [], t0, run_patch=dp,
                    extra={"story_kind": _s(ss.get("story_kind")) or "explicit", "auto_collapse": True})
    if scene in ("CHAR_SCHEDULE", "BASE_DAILY", "MATCH_DAY_BASE"): return solve_schedule_plan(ss, db, run, mode=mode)
    if scene == "CORE_BOX": return _solve_cb(ss, db, run, mode, t0)
    if scene == "SHOP_CORE_BOX": return _solve_shop(ss, db, run, t0)
    if scene == "TEAM_BOARD":
        rp = {"team_board": _d(ss.get("team_board"))}
        return _out("TEAM_BOARD", "参赛队伍 · 建档", _dossier(_preview(run, rp, db), db), t0, run_patch=rp)
    if scene == "TEAM_BOARD_SUBTAB":
        sub = _d(ss.get("team_board_subtab"))
        rp, sp = {"team_board_subtab": sub}, {}
        eff = _preview(run, rp, db)
        tab, lines = _s(sub.get("tab")).lower(), _dossier(eff, db)
        if tab == "relay":
            picks = _relay_knapsack([_d(c) for c in _l(sub.get("cards"))], _i(run.get("record_score")), db)
            if picks:
                lines.append(f"【中继选卡 {sum(p[1] for p in picks)}/{_i(run.get('record_score'))}】推荐: " + "、".join(p[0] for p in picks))
        elif tab == "record" and _i(sub.get("record_score")) > 0:
            sp["intel_note"] = f"记录分{_i(sub['record_score'])}"
        elif tab == "protocol" and (cap := _s(eff.get("captain"))):
            sp["leader_skills"] = f"★{_sh(cap, db)} | 同播{get_stream_max_people(eff, db)}人"
        return _out("TEAM_BOARD_SUBTAB", f"团队看板 · {_TAB_ZH.get(tab, '子页')}", lines, t0, run_patch=rp, state_patch=sp)
    if scene == "PROTOCOL_EQUIP":
        pe, pdb = _d(ss.get("protocol_equip")), _d(db.get("protocols"))
        raw_mc = pe.get("max_cap") if (pe.get("max_cap") is not None and _i(pe.get("max_cap")) > 0) else db.get("max_protocol_cap")
        raw_uc = pe.get("used_cap")
        mc = _i(raw_mc) if (raw_mc is not None and _i(raw_mc) > 0) else 0
        uc_s = "待识" if raw_uc is None else f"{_i(raw_uc)}"
        mc_s = "待识" if mc <= 0 else f"{mc}"
        dp = _d(pe.get("detail_protocol"))

        # Build live merged profile snapshot for accurate sync checklist (no blind recommendations!)
        eq_names = _dedupe_strs(
            [_s(c.get("name")) for c in (_d(x) for x in _l(pe.get("cards"))) if c.get("equipped") and _s(c.get("name")) in pdb]
            + ([_s(dp["name"])] if dp.get("equipped") is True and _s(dp.get("name")) in pdb else [])
            + _l(db.get("equipped_protocol_skills"))
        )
        if dp.get("equipped") is False and _s(dp.get("name")) in eq_names:
            eq_names = [x for x in eq_names if x != _s(dp["name"])]
        p_map: dict[str, dict[str, int]] = {}
        for pn in eq_names:
            ep = _d(pdb.get(pn))
            p_map[pn] = {
                "level": _i(ep.get("user_level")) or _i(ep.get("level")),
                "stars": _i(ep.get("user_stars")) or _i(ep.get("stars")) or 1,
                "cost": _i(ep.get("cost")),
            }
        for c in (_d(x) for x in _l(pe.get("cards"))):
            cn = _s(c.get("name"))
            if cn in p_map:
                if _i(c.get("cost")) > 0:
                    p_map[cn]["cost"] = _i(c["cost"])
                if 1 <= _i(c.get("stars")) <= 5:
                    p_map[cn]["stars"] = _i(c["stars"])
        if (dpn := _s(dp.get("name"))) in p_map:
            if _i(dp.get("level")) > 0:
                p_map[dpn]["level"] = _i(dp["level"])
            if 1 <= _i(dp.get("stars")) <= 5:
                p_map[dpn]["stars"] = _i(dp["stars"])
            if _i(dp.get("cost")) > 0:
                p_map[dpn]["cost"] = _i(dp["cost"])

        eff_uc = _i(raw_uc) if raw_uc is not None else _i(db.get("used_protocol_cap"))
        sync = check_protocol_equip_sync({
            "max_protocol_cap": mc,
            "used_protocol_cap": eff_uc,
            "equipped_protocols": eq_names,
            "protocols": p_map,
        })
        if eq_names:
            eq_s = " + ".join(
                f"{n}({f'LV.{p_map[n]['level']}' if p_map[n]['level'] > 0 else '待点'}·★{p_map[n]['stars']})"
                for n in eq_names[:5]
            )
        elif raw_uc == 0:
            eq_s = "暂未装备(0P)"
        else:
            eq_s = "待扫描"
        lines = [f"【协议装配】容量 {uc_s}/{mc_s}P | 已装备: {eq_s}"]
        if (dpn := _s(dp.get("name"))) in pdb and (dpl := _i(dp.get("level"))) > 0:
            ev = evaluate_protocol_at(dpn, level=dpl, stars=_i(dp.get("stars")), db=db)
            mtxt = _s(ev.get("main_text"))
            mt_s = f" | 主:{mtxt[:28]}" if mtxt else ""
            eq_lbl = "已装备" if dp.get("equipped") is True else ("未装备" if dp.get("equipped") is False else "待确认")
            cost_v = _i(dp.get("cost")) or int(ev.get("cost") or 0)
            lines.append(
                f"【当前点选 ✓ 已入档】{dpn} LV.{dpl}·★{ev['stars']} ({cost_v}P·{eq_lbl}) | {_fmt_mods(ev['active_modifiers'])}{mt_s}"
            )
        if sync["need_scroll"]:
            lines.append(f"【👉 列表未露全】已见已装备合计 {sync['sum_cost']}/{sync['used_cap']}P，请滚动左侧列表露出其余已装备协议")
        elif sync["missing_levels"]:
            lines.append(
                f"【👉 待点选读等级】请点击左侧已装备的 {'、'.join(f'【{x}】' for x in sync['missing_levels'])} 同步等级（还差 {len(sync['missing_levels'])} 张）"
            )
        elif sync["complete"]:
            lines.append("【✓ 默认协议建档完成】全部已装备协议等级、星级与容量已入档，可返回开局！")
        return _out("PROTOCOL_EQUIP", f"协议装配 · 容量{uc_s}/{mc_s}P", lines, t0)
    if scene == "PROTOCOL_WAREHOUSE":
        pdb = _d(db.get("protocols"))
        ps = [_d(p) for p in _l(_d(ss.get("protocol_warehouse")).get("protocols")) if _s(_d(p).get("name"))]
        items_s = []
        for p in ps[:5]:
            pn = _s(p.get("name"))
            ent_p = _d(pdb.get(pn))
            lv = _i(p.get("level")) or _i(ent_p.get("user_level")) or _i(ent_p.get("level"))
            raw_st = _i(p.get("stars"))
            st_v = raw_st if 1 <= raw_st <= 5 else (_i(ent_p.get("user_stars")) or _i(ent_p.get("stars")))
            lv_txt = f"LV.{lv}" if lv > 0 else "等级待扫"
            st_txt = f"·★{st_v}" if (1 <= raw_st <= 5 or (len(ps) == 1 and 1 <= st_v <= 5)) else ""
            row = f"【{pn}】{lv_txt}{st_txt}"
            if len(ps) == 1 and lv > 0 and pn in pdb:
                ev = evaluate_protocol_at(pn, level=lv, stars=st_v, db=db)
                mt = _fmt_mods(ev.get("active_modifiers"))
                if mt:
                    row += f" | {mt}"
            items_s.append(row)
        return _out("PROTOCOL_WAREHOUSE", f"协议仓库 · 已同步{len(ps)}张", items_s or ["未检出协议"], t0)
    if scene == "QUEUE_STRATEGY":
        qs = _d(ss.get("queue_strategy"))
        ef = _norm_attr(qs.get("enemy_first_strategy"))
        of = _norm_attr(qs.get("our_strategy"))
        all_st = ("破招", "格挡", "会心", "闪避")
        used = _dedupe_strs([_norm_attr(x) for x in (_l(qs.get("used_strategies")) + _l(qs.get("disabled_strategies"))) if _norm_attr(x)])
        used_set = set(used)
        avail = [a for a in all_st if a not in used_set] or list(all_st)
        round_lbl = _s(qs.get("round_label")) or (f"ROUND.{_i(qs.get('round'))}" if _i(qs.get("round")) > 0 else "")
        burst_rule = _s(qs.get("burst_rule"))
        burst_attr = _norm_attr(burst_rule)
        our_vals: dict[str, int] = {}
        stat_key_map = (("会心", "crit"), ("闪避", "dodge"), ("破招", "counter"), ("格挡", "block"))
        for sl in _l(qs.get("slots")):
            sld = _d(sl)
            if _s(sld.get("side")).lower() in ("our", "self", "ally", ""):
                for aname, sk in stat_key_map:
                    v = _i(sld.get(sk))
                    if v > our_vals.get(aname, 0):
                        our_vals[aname] = v
        scored_picks = []
        for a in avail:
            sc = 0.0
            rel = "平局"
            if ef:
                if COUNTER_BEATS.get(a) == ef:
                    sc += 1000.0
                    rel = "克制敌方"
                elif COUNTER_BEATS.get(ef) == a:
                    sc -= 1000.0
                    rel = "被敌克制"
            if burst_attr and a == burst_attr:
                sc += 180.0
            sv_a = our_vals.get(a, 0)
            if sv_a > 0:
                sc += sv_a * 0.15
            scored_picks.append((sc, a, rel, sv_a))
        scored_picks.sort(key=lambda x: (x[0], -all_st.index(x[1])), reverse=True)
        _, rec_a, rec_rel, rec_sv = scored_picks[0]
        our_r = _i(qs.get("our_rating"))
        ene_r = _i(qs.get("enemy_rating"))
        head_tag = f"[{round_lbl}] " if round_lbl else ""
        if ef:
            parts_n = [rec_rel]
            if rec_sv:
                parts_n.append(f"1号位{rec_a}{rec_sv}")
            if our_r > 0 and ene_r > 0:
                parts_n.append(f"当前评定{our_r}vs{ene_r}")
            if burst_attr == rec_a:
                parts_n.append("契合爆点")
            rec_note = f"({'·'.join(parts_n)})"
            l1 = f"【策略推荐】{head_tag}敌【{ef}】→ 我选【{rec_a}】{rec_note}"
        else:
            l1 = f"【策略推荐】{head_tag}敌首发待识，暂推【{rec_a}】" + (f"({rec_sv})" if rec_sv else "")
        if used:
            l1 += f" | 已禁用:{'/'.join(used)} | 可用:{'/'.join(avail)}"
        lines = [l1, "【克制环】破招>格挡>会心>闪避>破招（用过的策略后续小局不可再用）"]
        if burst_rule:
            lines.append(f"【爆点】{burst_rule}")
        raw_bn = _s(run.get("core_box_name"))
        bag_s = _l(run.get("owned_cards")) or _l(run.get("relay_cards"))
        if _match_preset(raw_bn, db, "pve") is not None and bag_s:
            qcb = solve_core_box({"core_box_name": raw_bn, "unlockable_k": _est_k(run, db, raw_bn), "bag_cards": bag_s}, run, db, counter_attr=rec_a or of)
            lines.append(f"【临战芯盒】《{qcb['core_box_name']}》预计☆{qcb['pred_stars']}（已带{len(bag_s)}张卡）")
            qbl = qcb["board_layout"]
        else:
            lines.append("【临战芯盒】未同步芯盒底牌，请先扫描【芯盒】后再看配装")
            qbl = None
        return _out("QUEUE_STRATEGY", "队列策略 · 克制与芯盒", lines, t0, board_layout=qbl)
    if scene == "COMBAT_STYLE":
        cs = _d(ss.get("combat_style"))
        nm = resolve_char_alias(_s(cs.get("character")), db)
        will = _i(cs.get("will"))
        nxt = next((th for th in WILL_TH if th > will), None)
        lines = [f"【流派】{_sh(nm) or '角色'} | 意志{will}" + (f"(距下档{nxt}差{nxt - will})" if nxt else "(满档)")]
        bs = _d(db.get("battle_styles"))
        bs_meta = _d(bs.get("style_meta"))
        styles = _l(_d(_d(bs.get("characters")).get(nm)).get("styles"))
        if styles:
            pref = _pref_attrs(_s(run.get("core_box_name")), db)
            owned_names = {_s(_d(c).get("name")) for c in (_l(run.get("owned_cards")) + _l(run.get("relay_cards"))) if _s(_d(c).get("name"))}
            team_roles = " ".join(_s(_d(bs_meta.get(v)).get("role")) for k, v in _d(run.get("member_styles")).items() if k != nm)
            has_tank = "承伤" in team_roles
            locked_names = {
                _s(_d(x).get("name")) for x in _l(cs.get("styles")) if _d(x).get("locked")
            } | set(_l(_d(_d(db.get("account_characters")).get(nm)).get("locked_styles")))
            ranked_st = []
            for st in styles:
                sd = _d(st)
                sn = _s(sd.get("name"))
                s_attr = _s(sd.get("attr"))
                s_role = _s(sd.get("role"))
                s_slot = _s(sd.get("slot"))
                ptraits = [_s(x) for x in _l(sd.get("preferred_traits")) if _s(x)]
                sc = 0
                if any(pa in s_attr for pa in pref):
                    sc += 3
                if (not has_tank and "承伤" in s_role) or (has_tank and any(k in s_role for k in ("输出", "伤害", "斩杀"))):
                    sc += 2
                sc += sum(1 for tn in ptraits if tn in owned_names)
                ranked_st.append((sc, sn, s_role, s_slot, s_attr, ptraits, sn in locked_names))
            ranked_st.sort(key=lambda x: x[0], reverse=True)
            unlocked_ranked = [x for x in ranked_st if not x[6]]
            pick = unlocked_ranked[0] if unlocked_ranked else ranked_st[0]
            _, rname, rrole, rslot, rattr, rtraits, _ = pick
            trait_txt = ("、".join(rtraits[:3])) if rtraits else "待扫"
            lock_note = ""
            if ranked_st[0][6] and unlocked_ranked:
                lock_note = f"（【{ranked_st[0][1]}】好感未解锁，暂用本流派）"
            lines.append(f"【推荐切】{rname}（{rslot or '灵活'}·{rrole}·偏好{rattr or '任意'}）| 搭卡:{trait_txt}{lock_note}")
        if nm == "永雏塔菲":
            lines.append("【专属注意】永雏塔菲闪避强制为0，芯盒邻格请勿摆闪避卡！")
        return _out("COMBAT_STYLE", "流派切换", lines, t0)
    if scene == "CARD_UPGRADE":
        cu = _d(ss.get("card_upgrade"))
        cards = [_d(c) for c in _l(cu.get("cards")) if _s(_d(c).get("name"))]
        lim = _i(cu.get("limit_level") or cu.get("shop_level")) or 3
        pt = _i(cu.get("pt"))
        upg_costs = _d(_d(db.get("match_day_rules")).get("upgrade_costs_by_target_level")) or {"2": 100, "3": 200}
        lines: list[str] = []
        raw_bn = _s(run.get("core_box_name"))
        if cards and _match_preset(raw_bn, db, "pve") is not None:
            cdb = _d(db.get("cards"))
            kv = _est_k(run, db, raw_bn)
            cb_base = solve_core_box({"core_box_name": raw_bn, "unlockable_k": kv, "bag_cards": cards}, run, db)
            masks = cb_base.get("cached_top_states") or []
            v0 = float(cb_base["combat_power"])
            s0 = int(cb_base["pred_stars"])
            base_specs = [resolve_card_spec({**c, "cid": f"{_s(c.get('name'))}#{i}"}, cdb) for i, c in enumerate(cards)]
            ms_map = _d(run.get("member_stats"))
            cdb_ch = _d(db.get("characters"))
            ts = sum(
                _i(_d(ms_map.get(m)).get("sense"))
                if _d(ms_map.get(m)).get("sense") is not None
                else _i(_d(_d(cdb_ch.get(m)).get("base_stats")).get("sense"), 50)
                for m in _l(run.get("members"))
            )
            pref = _pref_attrs(raw_bn, db)
            mstyles = run.get("member_styles") if isinstance(run.get("member_styles"), dict) else None
            cands = []
            skipped_cap = 0
            for idx, c in enumerate(cards):
                cn = _s(c.get("name"))
                lv = max(1, _i(c.get("level"), 1))
                if lv >= lim:
                    skipped_cap += 1
                    continue
                cost = _i(upg_costs.get(str(lv + 1)), 100 * lv)
                if pt > 0 and cost > pt:
                    continue
                new_specs = list(base_specs)
                new_specs[idx] = resolve_card_spec({**c, "level": lv + 1, "cid": base_specs[idx]["cid"]}, cdb)
                if masks:
                    ev = evaluate_cards_on_masks(raw_bn, pref, masks, new_specs, ts, multi=False, member_styles=mstyles)["ev"]
                    dcp = round(float(ev["combat_power"]) - v0, 1)
                    ds = int(ev["total_stars"]) - s0
                else:
                    dcp = float(new_specs[idx]["stat_pct_sum"] - base_specs[idx]["stat_pct_sum"])
                    ds = 1
                cands.append((dcp / max(1, cost), cn, lv, cost, dcp, ds))
            cands.sort(key=lambda x: x[0], reverse=True)
            if cands:
                rec_s = "、".join(f"【{cn}】LV{lv}→{lv + 1}({cost}PT,+{int(round(dcp))}战力/+{ds}★)" for _, cn, lv, cost, dcp, ds in cands[:2])
                lines.append(f"【推荐升级】{rec_s}")
            else:
                lines.append(f"【升级建议】当前无可升卡（PT={pt} / 商店上限LV{lim}）")
            lines.append(f"【升级限制】余{pt}PT | 上限LV{lim} | 已扫{len(cards)}张" + (f"（{skipped_cap}张满级跳过）" if skipped_cap else ""))
        else:
            lines.append(f"【升级限制】余{pt}PT | 上限LV{lim} | 优先升主力相邻核心卡")
            lines.append(f"【已扫卡】{len(cards)}张")
        return _out("CARD_UPGRADE", f"心得升级 (上限LV{lim})", lines, t0, run_patch={"owned_cards": cards} if cards else {})
    if scene == "PRE_RUN_ROSTER":
        pr = _d(ss.get("pre_run_roster"))
        cands = [_d(c) for c in _l(pr.get("candidate_details")) if _s(_d(c).get("name"))]
        sel = _dedupe_strs(_l(pr.get("selected_members")))
        cap = resolve_char_alias(_s(pr.get("captain")), db) or (sel[0] if sel else "")
        mt_patch: dict[str, dict[str, int]] = {}
        for cd in cands:
            nm = resolve_char_alias(_s(cd.get("name")), db)
            tl = _d(cd.get("talents"))
            if nm and all(k in tl for k in TALENT_KEYS):
                mt_patch[nm] = {k: _i(tl[k]) for k in TALENT_KEYS}
        rp: dict[str, Any] = {}
        if sel:
            rp["members"] = sel
            rp["replace_members"] = True
            rp["captain"] = cap
            rp["onboarding"] = {"team": True}
        if mt_patch:
            rp["member_talents"] = mt_patch
        # Detect grant_core_box from equipped protocols at LV.10+
        for pn in _l(db.get("equipped_protocol_skills")):
            ev_p = evaluate_protocol_at(_s(pn), db=db)
            gcb = _s(_d(ev_p.get("active_modifiers")).get("grant_core_box"))
            if gcb:
                rp["core_box_name"] = gcb
                break
        lines: list[str] = []
        if sel:
            tot = {k: 0 for k in TALENT_KEYS}
            for nm in sel:
                src = mt_patch.get(nm) or _d(_d(_d(db.get("characters")).get(nm)).get("talents"))
                for k in TALENT_KEYS:
                    tot[k] += _i(src.get(k))
            gaps = [k for k in TALENT_KEYS if tot[k] == 0]
            ts_str = "".join(f"{k}{tot[k]}" for k in TALENT_KEYS) + (f" 缺【{'/'.join(gaps)}】" if gaps else " ✓ 全覆盖")
            lines.append(f"【已选 {len(sel)}/4人】{'/'.join(_sh(m, db) for m in sel)} | {ts_str}")
            if len(sel) < 4 or gaps:
                pool = [cd for cd in cands if not cd.get("locked") and _s(cd.get("name")) not in sel]
                ranked_p = []
                for cd in pool:
                    nm = _s(cd["name"])
                    tl = mt_patch.get(nm) or _d(_d(_d(db.get("characters")).get(nm)).get("talents"))
                    fill = sum(2 for g in gaps if _i(tl.get(g)) > 0)
                    sc = fill * 10 + _i(cd.get("stars")) * 2 + _i(cd.get("affection")) * 0.2
                    ranked_p.append((sc, nm, _i(cd.get("stars")), _i(cd.get("affection"))))
                ranked_p.sort(key=lambda x: x[0], reverse=True)
                if ranked_p:
                    lines.append("【推荐补位】" + " / ".join(f"【{_sh(n, db)}】({st}★·好感{af})" for _, n, st, af in ranked_p[:2]))
        else:
            lines.append(f"【赛前选人】已识别 {len(cands)} 名角色（请点选3~4名队员，VCS 自动记录星级/好感/四维才艺）")
        if cap:
            cbn = _s(_d(_d(_d(db.get("characters")).get(cap)).get("captain_buff")).get("name"))
            lines.append(f"【当前队长】★{_sh(cap, db)}" + (f" · {cbn}" if cbn else ""))
        return _out("PRE_RUN_ROSTER", "赛前筹备 · 选人建档", lines, t0, run_patch=rp)
    if scene == "PRE_RUN_RELAY":
        pr = _d(ss.get("pre_run_relay"))
        cards = [_d(c) for c in _l(pr.get("cards")) if _s(_d(c).get("name"))]
        used_sc = _i(pr.get("relay_used_score"))
        budget = _i(pr.get("relay_budget")) or _i(run.get("record_score"))
        slot_cap = max(1, _i(pr.get("slot_cap"), 5))
        selected = [c for c in cards if c.get("selected")]
        rp = {}
        if selected or cards:
            rp["relay_cards"] = [{"name": _s(c["name"]), "level": max(1, _i(c.get("level"), 1)), "cost": _i(c.get("cost"))} for c in (selected or cards)]
            rp["onboarding"] = {"relay": True}
        if budget > 0:
            rp["record_score"] = budget
        lines = []
        if selected:
            lines.append(f"【当前已选 {len(selected)}/{slot_cap}张 · {used_sc}/{budget}】" + "、".join(f"{c['name']}(LV.{_i(c.get('level'), 1)})" for c in selected[:5]))
        if cards and budget > 0:
            picks = _relay_knapsack(cards, budget, db, max_slots=slot_cap)
            if picks:
                lines.append(f"【最优推荐 {len(picks)}/{slot_cap}张 · {sum(p[1] for p in picks)}/{budget}】" + "、".join(p[0] for p in picks))
        if not lines:
            lines.append("【中继带卡】开局格子紧缺，优先带低格依赖核心卡")
        return _out("PRE_RUN_RELAY", "中继空间 · 带卡推荐", lines, t0, run_patch=rp)
    if scene in _STATIC: return _out(scene, _STATIC[scene][0], list(_STATIC[scene][1]), t0)
    if scene == "PRE_RUN_OVERVIEW":
        ov = _d(ss.get("pre_run_overview"))
        rp = {}
        if _i(ov.get("record_score")) > 0:
            rp["record_score"] = _i(ov["record_score"])
            rp.setdefault("onboarding", {})["record"] = True
        if _i(ov.get("challenge_level")) > 0:
            rp["challenge_level"] = _i(ov["challenge_level"])
        p_list = [_d(p) for p in _l(ov.get("protocols")) if _s(_d(p).get("name"))]
        if p_list:
            rp["run_protocols"] = [_s(p["name"]) for p in p_list]
            rp["replace_run_protocols"] = True
            rp["protocol_details"] = {
                _s(p["name"]): {"level": _i(p.get("level")), "stars": 0, "rarity": "", "effect": ""}
                for p in p_list
            }
            rp.setdefault("onboarding", {})["protocol"] = True
        for pn in list(rp.get("run_protocols") or ()) + list(_l(db.get("equipped_protocol_skills"))):
            det = _d(_d(rp.get("protocol_details")).get(pn))
            ev_p = evaluate_protocol_at(_s(pn), level=_i(det.get("level")), db=db)
            gcb = _s(_d(ev_p.get("active_modifiers")).get("grant_core_box"))
            if gcb:
                rp["core_box_name"] = gcb
                break
        lines = _dossier(_preview(run, rp, db), db)
        lines.append("【✓ 赛前底牌已对齐】点击【出发】进入第1天即可直接排班")
        return _out("PRE_RUN_OVERVIEW", "赛前总览 · 即将出发", lines, t0, run_patch=rp)
    if scene == "SETTLEMENT":
        st_val = _i(_d(ss.get("top_bar")).get("stars") or run.get("stars"))
        star_s = f"星数 {st_val} | " if st_val > 0 else ""
        return _out("SETTLEMENT", "对局结算", [f"【结算】{star_s}单场结束请继续赛程；仅当整局赛事彻底打完、新开下一局前再点顶栏【↺】清空底牌"], t0)
    return _out(scene, "非策略画面", ["切入【团队看板/日程/商店/芯盒/队列策略】后自动推演"], t0, run_patch=dp, skip=True)
