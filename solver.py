# -*- coding: utf-8 -*-
"""VCS v1.1.5 local offline tactical solver (thread-safe, zero ghost prompts)."""
from __future__ import annotations

import copy, re, threading, time
from typing import Any

from corebox_solver import (
    _match_preset, clear_corebox_cache, evaluate_cards_on_masks, resolve_card_spec, solve_core_box,
)
from schedule_solver import clear_schedule_cache, solve_schedule_plan
from store import (
    _dedupe_strs, apply_run_patch, compute_team_talents, evaluate_protocol_at,
    extract_modifiers_from_text, get_stream_max_people, parse_card_tooltip_to_dsl, resolve_char_alias,
)

WILL_TH = (0, 30, 60, 90, 150, 210, 240, 270, 390, 450, 540, 630, 720, 900, 1100, 1300, 1550, 1800, 2400, 3000)
COUNTER_BEATS = {"破招": "格挡", "格挡": "会心", "会心": "闪避", "闪避": "破招"}
COUNTERED_BY = {v: k for k, v in COUNTER_BEATS.items()}
_SH = {"七海Nana7mi": "七海", "雪糕cheese": "雪糕", "东爱璃Lovely": "东爱璃",
       "宣小纸不怕火": "宣小纸", "白神遥Haruka": "白神遥", "恬豆发芽了": "恬豆", "伊万酱哒油": "伊万"}
_QUAL_COST = {"绿": 2000, "蓝": 6000, "紫": 12000, "金": 25000, "SSR": 25000}
_MOD_INT = (("stream_cap_bonus", "同播+{}"), ("daily_stress_heal", "每日降压{}"), ("init_pt", "初始{:+d}PT"),
            ("init_fans", "初始粉{:+d}"), ("init_will", "初始意志{:+d}"), ("init_logic", "初始逻辑{:+d}"),
            ("init_sense", "初始感知{:+d}"), ("emotion_talk_bonus", "情管+{}"), ("has_night_chat", "夜聊降压"), ("has_miracle_cup", "晚间奇迹杯"))
_MOD_PCT = (("fans_growth_pct", "粉丝"), ("pt_growth_pct", "积分"), ("will_growth_pct", "意志"), ("logic_growth_pct", "逻辑"),
            ("sense_growth_pct", "感知"), ("stream_fans_pct", "直播"), ("train_great_prob", "斐然"), ("stream_hot_prob", "火热"))
_LOCKED_CACHE_LOCK, _SHOP_CACHE, _LOCKED_COREBOX_CACHE = threading.Lock(), {}, {"key": None, "result": None}
def clear_solver_cache() -> None:
    with _LOCKED_CACHE_LOCK:
        _LOCKED_COREBOX_CACHE.update(key=None, result=None)
        _SHOP_CACHE.clear()
    clear_corebox_cache()
    clear_schedule_cache()
_STATIC = {"PRE_RUN_ROSTER": ("赛前筹备 · 选人", ["【赛前选人】优先兼顾队长机制与歌/舞/游/杂覆盖"]),
           "PRE_RUN_RELAY": ("中继空间 · 留卡估值", ["【中继带卡】开局格子紧缺，优先带低格依赖核心卡"]),
           "TODAY_ITINERARY": ("今日行程", ["【已同步】点击空白处进入下一天"]), "COMPANION_PICK": ("同行事件", ["【同行提醒】优先补才艺缺口或主力高好感"]),
           "RELAY_SPACE": ("中继空间", ["确认已携带核心初始卡后再开始比赛；按 F8 开启自动窥屏"])}
def _d(v: Any) -> dict[str, Any]: return v if isinstance(v, dict) else {}
def _l(v: Any) -> list[Any]: return v if isinstance(v, list) else []
def _s(v: Any) -> str: return v.strip() if isinstance(v, str) else ""
def _sh(nm: str) -> str: return _SH.get(_s(nm), _s(nm))
def _norm_attr(raw: Any) -> str: return next((a for a in ("破招", "格挡", "会心", "闪避") if a in _s(raw)), "")
def _fmt_pct(v: Any) -> str:
    p = round(float(v) * 100.0, 1)
    return f"{int(p):+d}%" if p.is_integer() else f"{p:+.1f}%"
def _i(v: Any, default: int = 0) -> int:
    if isinstance(v, bool) or v is None: return default
    if isinstance(v, (int, float)): return int(round(v))
    return int(m.group(0)) if (m := re.search(r"-?\d+", str(v).replace(",", ""))) else default
def _pref_attrs(box_name: str, db: dict[str, Any]) -> list[str]:
    return next(([str(a) for a in _l(_d(e).get("preferred_attrs")) if a]
                 for k, e in _d(db.get("core_boxes")).items() if k and (k in box_name or box_name in k)), [])
def _fmt_mods(mods: dict[str, Any]) -> str:
    tags = [tpl.format(mods[k]) for k, tpl in _MOD_INT if mods.get(k)]
    tags += [f"{z}{_fmt_pct(mods[k])}" for k, z in _MOD_PCT if mods.get(k)]
    return " / ".join(tags + [f"{tk[:2]}{_fmt_pct(tv)}" for tk, tv in _d(mods.get("train_pct")).items() if tv])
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
def _relay_knapsack(cards: list[dict[str, Any]], budget: int, db: dict[str, Any]) -> list[tuple[str, int, int]]:
    cdb = _d(db.get("cards"))
    items = [(_s(c.get("name")), _relay_cost(c, db), _i(_d(cdb.get(_s(c.get("name")))).get("rarity"), 1) * 100
              + max(1, _i(c.get("level"), 1)) * 12 + 25 * bool(_d(cdb.get(_s(c.get("name")))).get("has_trait")))
             for c in cards if _s(c.get("name")) and _s(c.get("name")).upper() != "NONE"]
    if budget <= 0 or not items: return items
    best, bval, n = [], -1, min(len(items), 12)
    for mask in range(1, 1 << n):
        sub_ = [items[i] for i in range(n) if mask & (1 << i)]
        if sum(x[1] for x in sub_) <= budget and (sv := sum(x[2] for x in sub_)) > bval: best, bval = sub_, sv
    return best
def _parse_tgt(ss: dict[str, Any], run: dict[str, Any], pat: str) -> int:
    return next((int(m.group(1)) for ob in _l(ss.get("objectives")) + _l(run.get("objectives"))
                 if not _d(ob).get("done") and (m := re.search(pat, _s(_d(ob).get("text"))))), 0)
def _est_k(run: dict[str, Any], db: dict[str, Any], box_name: str) -> int:
    mems, ms, cdb = _l(run.get("members")), _d(run.get("member_stats")), _d(db.get("characters"))
    ts = sum(_i(_d(ms.get(m)).get("sense")) or _i(_d(_d(cdb.get(m)).get("base_stats")).get("sense"), 50) for m in mems)
    tbl = _d(_d(db.get("cultivation_rules")).get("board_unlock_tables")).get("cunhaojian_pve" if "村好剑" in box_name else "standard_pve") or ()
    cur = max([max(4, _i(tbl[0][0]) - 1) if tbl else 4] + [_i(cnt) for cnt, th in tbl if ts >= _i(th)])
    return max(_i(run.get("unlocked_budget_k")), max(0, cur - 4))
def _preview(run: dict[str, Any], rp: dict[str, Any], db: dict[str, Any]) -> dict[str, Any]:
    eff = copy.deepcopy(run)
    apply_run_patch(eff, rp, {}, db)
    return eff
def _dossier(eff: dict[str, Any], db: dict[str, Any]) -> list[str]:
    mems, cap, ob = _l(eff.get("members")), resolve_char_alias(_s(eff.get("captain")), db), _d(eff.get("onboarding"))
    cbn = _s(_d(eff.get("captain_buff")).get("name"))
    if mems:
        ts = compute_team_talents(eff, db)
        ct = f"★{_sh(cap)}" + (f"·{cbn}" if cbn else "") if cap else "队长待定"
        l1 = f"【参赛队伍】{len(mems)}人({ct}) {'/'.join(_sh(m) for m in mems[:4])}" + (f" | {ts}" if ts else "")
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
    dtags = [f"{dn}" + (f"({br})" if (br := _fmt_mods(ev["active_modifiers"])) else "")
             for dn in eqp[:4] if (ev := evaluate_protocol_at(dn, db=db))["found"]]
    l6 = f"【默认协议】{'；'.join(dtags)} ➔ 总同播上限 {mp} 人" if dtags else f"【默认协议】未录入 | 同播上限 {mp} 人"
    return [l1, l2, l3, l4, l5, l6]

def auto_harvest_gamedata(ss: dict[str, Any], gd: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(ss, dict): return {}
    patch, scene, pdb = {}, _s(ss.get("scene")), _d(gd.get("protocols"))
    if scene == "TEAM_BOARD":
        tb = _d(ss.get("team_board"))
        cap, cb = resolve_char_alias(_s(tb.get("captain")), gd), _d(tb.get("captain_buff"))
        if cap and cb.get("name") and cap in _d(gd.get("characters")):
            if (mlv := re.search(r"Lv\.?\s*(\d+)", _s(cb.get("name")), re.I)) and _s(cb.get("effect")):
                mods = extract_modifiers_from_text(_s(cb["effect"]))
                obj = {"effect": _s(cb["effect"]), **({"modifiers": mods} if mods else {})}
                patch.setdefault("characters", {}).setdefault(cap, {}).setdefault("captain_buff_levels", {})[mlv.group(1)] = obj
    elif scene == "PROTOCOL_EQUIP":
        pe = _d(ss.get("protocol_equip"))
        cards = [c for c in _l(pe.get("cards")) if isinstance(c, dict) and _s(c.get("name")) in pdb]
        eq = [_s(c["name"]) for c in cards if c.get("equipped")]
        uneq = [_s(c["name"]) for c in cards if not c.get("equipped")]
        eq_sum, used_cap = sum(_i(c.get("cost")) for c in cards if c.get("equipped")), _i(pe.get("used_cap"))
        dp = _d(pe.get("detail_protocol"))
        if (dpn := _s(dp.get("name"))) in pdb:
            ent = {k2: _i(dp[k1]) for k1, k2 in (("level", "user_level"), ("cost", "cost")) if _i(dp.get(k1)) > 0}
            if ent: patch.setdefault("protocols", {})[dpn] = ent
            if dp.get("equipped") is True and dpn not in eq:
                eq.append(dpn)
                eq_sum += _i(dp.get("cost"))
                uneq = [x for x in uneq if x != dpn]
            elif dp.get("equipped") is False:
                uneq.append(dpn)
                eq = [x for x in eq if x != dpn]
        if eq:
            patch["equipped_protocol_skills"] = _dedupe_strs(eq)
            patch["equipped_protocol_replace"] = bool(used_cap > 0 and eq_sum == used_cap)
        if uneq:
            patch["unequipped_protocol_skills"] = _dedupe_strs(uneq)
    elif scene == "PROTOCOL_WAREHOUSE":
        for p in _l(_d(ss.get("protocol_warehouse")).get("protocols")):
            pd = _d(p)
            if (pn := _s(pd.get("name"))) in pdb:
                ent = {"owned": True}
                if _i(pd.get("level")) > 0: ent["user_level"] = ent["level"] = _i(pd["level"])
                if 1 <= _i(pd.get("stars")) <= 5: ent["user_stars"] = ent["stars"] = _i(pd["stars"])
                patch.setdefault("protocols", {})[pn] = ent
    if (tt := _d(ss.get("hovered_tooltip"))).get("lines") and _s(tt.get("name")):
        txt = "；".join(str(x).strip() for x in _l(tt["lines"]) if str(x).strip())
        patch.setdefault("cards", {})[_s(tt["name"])] = parse_card_tooltip_to_dsl(_s(tt["name"]), txt, _s(tt.get("attr")))
    return patch

def _collect_inv(cb: dict[str, Any], run: dict[str, Any], db: dict[str, Any], is_shop: bool = False) -> dict[str, Any]:
    bn = _s(cb.get("core_box_name") or run.get("core_box_name")) or "三角进攻"
    _, init_u, _, _, max_s = _match_preset(bn, db, "pve")
    bu_c = _i(cb.get("board_unlocked_cells"))
    spent = max(0, bu_c - init_u.bit_count()) if bu_c > 0 else 0
    total_k = max(_est_k(run, db, bn), _i(cb.get("unlockable_k")) + spent, _i(run.get("unlocked_budget_k")))
    cdb = _d(db.get("cards"))
    def _grp(src):
        g: dict[str, list[tuple[str, int]]] = {}
        for rc in _l(src):
            cn = _s(_d(rc).get("name"))
            if cn and (not cdb or cn in cdb) and not _d(rc).get("in_cart"):
                attr = _s(_d(rc).get("attr")) or _s(_d(cdb.get(cn)).get("attr"))
                g.setdefault(cn, []).append((attr, max(1, _i(_d(rc).get("level"), 1))))
        return g
    vb, vbd = _grp(cb.get("bag_cards")), _grp(cb.get("board_matched_cards"))
    vetc, mown, mrel = ({} if is_shop else _grp(cb.get("equipped_trait_cards"))), _grp(run.get("owned_cards")), _grp(run.get("relay_cards"))
    merged, unplaced = [], sum(len(v) for v in vb.values())
    for cn in dict.fromkeys((*vb, *vbd, *vetc, *mown, *mrel)):
        onb = vbd.get(cn, []) if len(vbd.get(cn, [])) >= len(vetc.get(cn, [])) else vetc.get(cn, [])
        mem = mown[cn] if cn in mown else mrel.get(cn, [])
        cnt = max(len(vb.get(cn, [])) + len(onb), len(mem))
        lvs = sorted([lv for _, lv in (mem + vb.get(cn, []) + onb) if lv > 1], reverse=True)
        attr = next((a for a, _ in (vb.get(cn, []) + onb + mem) if a), _s(_d(cdb.get(cn)).get("attr")))
        merged.extend({"name": cn, "attr": attr, "level": lvs[i] if i < len(lvs) else 1, "cid": f"{cn}#{i + 1}"} for i in range(cnt))
    bt, bu = _i(cb.get("board_total_cards")), _i(cb.get("board_unknown_count"))
    miss = max(0, (unplaced + bt) - len(merged)) if (bt > 0 and len(merged) < unplaced + bt) else (0 if (bt > 0 and not bu) else max(0, bu))
    eff = run if (_l(run.get("members")) or _i(cb.get("board_fighters")) <= 0) else {
        **run, "members": [f"主力{i + 1}" for i in range(max(max_s, _i(cb.get("board_fighters"))))]}
    return {"box_name": bn, "total_k": total_k, "merged_bag": merged, "missing_cards": miss, "eff_run": eff}

def _solve_cb(ss, db, run, mode, t0):
    cb = _d(ss.get("core_box"))
    inv = _collect_inv(cb, run, db, False)
    bn, kv, bag, miss, er = inv["box_name"], inv["total_k"], inv["merged_bag"], inv["missing_cards"], inv["eff_run"]
    rp = {"core_box_name": bn, **({"owned_cards": bag} if bag else {}), **({"unlocked_budget_k": kv} if kv > 0 else {})}
    if miss > 0:
        return _out("CORE_BOX", f"芯盒 · {bn} (待认卡 {len(bag)}/{len(bag) + miss})",
                    [f"【① 先统计心得卡：已识 {len(bag)}/{len(bag) + miss} 张】",
                     "【👉 一键认全】点免费【↻ 重置】或【心得升级】露名"], t0, run_patch=rp)
    st_t, tr_t = _parse_tgt(ss, run, r"总?星数[^\d]{0,4}(\d+)"), _parse_tgt(ss, run, r"激活\s*(\d+)\s*条?.*?特性")
    ck = (bn, kv, tuple(sorted((c["name"], c["level"], c["cid"]) for c in bag)), tuple(_l(er.get("members"))), st_t, tr_t)
    with _LOCKED_CACHE_LOCK:
        if _LOCKED_COREBOX_CACHE["key"] == ck and _LOCKED_COREBOX_CACHE["result"] is not None:
            res = copy.deepcopy(_LOCKED_COREBOX_CACHE["result"])
        else:
            res = solve_core_box({"core_box_name": bn, "unlockable_k": kv, "bag_cards": bag}, er, db,
                                 mode=mode, star_target=st_t, trait_target=tr_t)
            _LOCKED_COREBOX_CACHE["key"], _LOCKED_COREBOX_CACHE["result"] = ck, copy.deepcopy(res)
    ord_, fps, cps, ps = res["unlock_order"], res["fighter_placements"], res["card_placements"], res["pred_stars"]
    lines = [f"【开格 {len(ord_)}/{res['unlock_k_target']}】" + (" → ".join(f"({r},{c})" for r, c in ord_) or "无需开格")]
    if fps:
        fp_s = "  ".join(f"0{f['slot']}:{_sh(f['name'])}→({f['r']},{f['c']})" for f in fps)
        lines.append(f"【摆人 {res['fighters_fit']}/{res['fighters_target']}】{fp_s}")
    if cps:
        lines.append("【放卡】" + "  ".join(f"{c['name']}→({c['r']},{c['c']})[{c['stars']}★]" for c in cps[:4]) + f" (预计☆{ps})")
    return _out("CORE_BOX", f"芯盒 · {bn} (共{len(bag)}张卡·开{kv}格·预计☆{ps})", lines, t0, board_layout=res["board_layout"],
                core_box_meta={"core_box_name": bn, "pred_stars": ps, "score": res["score"], "solver_ms": res["elapsed_ms"]},
                run_patch=rp, state_patch={"core_gap": f"{bn} {res['fighters_fit']}/{res['fighters_target']}人 ☆{ps}"})

def _solve_shop(ss, db, run, t0):
    sh, cdb = _d(ss.get("shop")), _d(db.get("cards"))
    inv = _collect_inv(sh, run, db, True)
    bn, kv, bag, miss, er = inv["box_name"], inv["total_k"], inv["merged_bag"], inv["missing_cards"], inv["eff_run"]
    pref, st_t = _pref_attrs(bn, db), _parse_tgt(ss, run, r"总?星数[^\d]{0,4}(\d+)")
    pt = _i(sh.get("total_pt")) or _i(_d(ss.get("top_bar")).get("pt")) or _i(_d(run.get("resources")).get("pt"))
    items = [_d(x) for x in _l(sh.get("items")) if isinstance(x, dict) and _s(x.get("name"))]
    s_ck = (bn, kv, pt, st_t, miss, tuple(sorted((c["name"], c["level"], c["cid"]) for c in bag)),
            tuple((_s(it["name"]), _i(it.get("price")), bool(it.get("owned")), bool(it.get("is_free"))) for it in items),
            tuple(_l(er.get("members"))), tuple(sorted(_d(er.get("member_styles")).items())),
            tuple((m, _i(_d(_d(er.get("member_stats")).get(m)).get("sense"), 50)) for m in _l(er.get("members"))))
    rp = {"core_box_name": bn, **({"owned_cards": bag} if bag else {}), **({"unlocked_budget_k": kv} if kv > 0 else {})}
    with _LOCKED_CACHE_LOCK:
        if (hit := _SHOP_CACHE.get(s_ck)) is not None:
            return _out("SHOP_CORE_BOX", hit[0], list(hit[1]), t0, board_layout=copy.deepcopy(hit[2]), run_patch=rp)
    base_sp = [resolve_card_spec(c, cdb) for c in bag]
    cb_r = solve_core_box({"core_box_name": bn, "unlockable_k": max(kv, 12), "bag_cards": bag}, er, db, star_target=st_t)
    masks, v0, s0 = cb_r.get("cached_top_states") or [], float(cb_r["combat_power"]), int(cb_r["pred_stars"])
    ts = sum(_i(_d(_d(er.get("member_stats")).get(m)).get("sense"), 50) for m in _l(er.get("members")))
    free, paid = [it for it in items if it.get("is_free") or _i(it.get("price")) == 0], []
    for idx, it in enumerate(items):
        if it in free: continue
        sp = resolve_card_spec({"name": _s(it["name"]), "attr": _s(it.get("attr")), "level": 1,
                                "cid": f"shop_{_s(it['name'])}#{idx}", "price": _i(it.get("price"))}, cdb)
        ev = evaluate_cards_on_masks(bn, pref, masks, base_sp + [sp], ts, star_target=st_t, time_budget_ms=1.6)["ev"] if masks else None
        dv = round(ev["combat_power"] - v0, 2) if ev else (20.0 if sp["attr"] in pref else 0.0)
        if dv > 0.5: paid.append((dv, (ev["total_stars"] - s0) if ev else 0, it))
    paid.sort(key=lambda x: x[0] / max(30, _i(x[2].get("price"), 60)), reverse=True)
    picks = [f"0PT白嫖【{_s(fi['name'])}】" for fi in free] + [
        f"{'再买1张' if it.get('owned') else '买'}【{_s(it['name'])}】({_i(it.get('price'))}PT,+{int(round(dv))}战力)"
        for dv, _, it in paid[:2] if (pt == 0 or _i(it.get("price")) <= pt)]
    lines = [f"【买】{'、'.join(picks)}" if picks else "【买】当前商品均不涨战力，不买省PT（可刷新或去升级核心卡）"]
    placed_cids = {str(cp.get("cid")) for cp in cb_r.get("card_placements") or ()}
    sells = [sp["name"] for sp in base_sp if sp["cid"] not in placed_cids]
    lines.append(f"【卖】零损回收 {'、'.join(f'【{x}】' for x in sells[:2])} (+30PT/张)" if (not miss and sells) else "【卖】暂不卖卡（无用卡可回收+30PT）")
    bl_out = None if miss else cb_r.get("board_layout")
    with _LOCKED_CACHE_LOCK:
        if len(_SHOP_CACHE) >= 64: _SHOP_CACHE.clear()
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
            if picks: lines.append(f"【留卡背包 {sum(p[1] for p in picks)}/{_i(run.get('record_score'))}】推荐: " + "、".join(p[0] for p in picks))
        elif tab == "record" and _i(sub.get("record_score")) > 0: sp["intel_note"] = f"记录分{_i(sub['record_score'])}"
        elif tab == "protocol" and (cap := _s(eff.get("captain"))): sp["leader_skills"] = f"★{_sh(cap)} | 同播{get_stream_max_people(eff, db)}人"
        return _out("TEAM_BOARD_SUBTAB", f"团队看板 · {tab or '子页'}", lines, t0, run_patch=rp, state_patch=sp)
    if scene == "PROTOCOL_EQUIP":
        pe, pdb = _d(ss.get("protocol_equip")), _d(db.get("protocols"))
        mc, uc, dp = _i(pe.get("max_cap"), 16), _i(pe.get("used_cap")), _d(pe.get("detail_protocol"))
        lines = [f"【协议配装】容量 {uc}/{mc}P | 已收录 {len(pdb)} 条官方协议"]
        if (dpn := _s(dp.get("name"))) in pdb and (dpl := _i(dp.get("level"))) > 0:
            ev = evaluate_protocol_at(dpn, level=dpl, db=db)
            lines.append(f"【当前选中 ✓ 已同步等级】{dpn} LV.{dpl} ({'已装备' if dp.get('equipped') else '未装备'}) | {_fmt_mods(ev['active_modifiers'])}")
        items = [(_s(c["name"]), _i(c.get("cost")) or 5,
                  float(evaluate_protocol_at(_s(c["name"]), db=db)["active_modifiers"].get("stream_cap_bonus", 0)) * 90.0 + 10.0)
                 for c in (_d(x) for x in _l(pe.get("cards"))) if _s(c.get("name")) in pdb]
        best_p, best_v, ni = [], -1.0, min(len(items), 12)
        for mk in range(1, 1 << ni):
            sub_ = [items[i] for i in range(ni) if mk & (1 << i)]
            if (sc := sum(x[1] for x in sub_)) <= mc and (sv := sum(x[2] for x in sub_)) > best_v: best_p, best_v = sub_, sv
        if best_p: lines.append(f"【最优组合 {sum(x[1] for x in best_p)}/{mc}P】" + " + ".join(f"【{x[0]}】({x[1]}P)" for x in best_p))
        return _out("PROTOCOL_EQUIP", f"协议装配 · 容量{mc}P背包", lines, t0)
    if scene == "PROTOCOL_WAREHOUSE":
        ps = [_d(p) for p in _l(_d(ss.get("protocol_warehouse")).get("protocols")) if _s(_d(p).get("name"))]
        return _out("PROTOCOL_WAREHOUSE", f"协议仓库 · 已识别{len(ps)}张", [f"【{p['name']}】LV.{_i(p.get('level'))}" for p in ps[:3]] or ["未检出协议"], t0)
    if scene == "QUEUE_STRATEGY":
        qs = _d(ss.get("queue_strategy"))
        ef, of = _norm_attr(qs.get("enemy_first_strategy")), _norm_attr(qs.get("our_strategy"))
        need, bn = COUNTERED_BY.get(ef, ""), _s(run.get("core_box_name")) or "三角进攻"
        bag_s = _l(run.get("owned_cards")) or _l(run.get("relay_cards"))
        qcb = solve_core_box({"core_box_name": bn, "unlockable_k": _est_k(run, db, bn), "bag_cards": bag_s}, run, db, counter_attr=need or of)
        l2 = f"【首发克制】敌【{ef}】➔ 我切【{need}】" if need else "【首发克制】未识敌首发"
        return _out("QUEUE_STRATEGY", "队列策略 · 克制与芯盒", [l2, f"【临战芯盒】《{bn}》预计☆{qcb['pred_stars']}"], t0, board_layout=qcb["board_layout"])
    if scene == "COMBAT_STYLE":
        cs = _d(ss.get("combat_style"))
        nm, will = resolve_char_alias(_s(cs.get("character")), db), _i(cs.get("will"))
        nxt = next((th for th in WILL_TH if th > will), None)
        lines = [f"【流派】{_sh(nm) or '角色'} | 意志{will}" + (f"(距下档{nxt}差{nxt - will})" if nxt else "(满档)")]
        if nm == "永雏塔菲": lines.append("【专属注意】永雏塔菲闪避强制为0，芯盒邻格请勿摆闪避卡！")
        return _out("COMBAT_STYLE", "流派切换", lines, t0)
    if scene == "CARD_UPGRADE":
        cu = _d(ss.get("card_upgrade"))
        cards = [_d(c) for c in _l(cu.get("cards")) if _s(_d(c).get("name"))]
        lim = _i(cu.get("limit_level") or cu.get("shop_level"))
        return _out("CARD_UPGRADE", f"心得升级 (上限{lim or '商店等级'})",
                    [f"【升级限制】余{_i(cu.get('pt'))}PT | 优先升主力相邻核心卡", f"【已扫卡】{len(cards)}张"], t0,
                    run_patch={"owned_cards": cards} if cards else {})
    if scene in _STATIC: return _out(scene, _STATIC[scene][0], list(_STATIC[scene][1]), t0)
    if scene == "PRE_RUN_OVERVIEW": return _out("PRE_RUN_OVERVIEW", "赛前总览", _dossier(run, db), t0)
    if scene == "SETTLEMENT":
        return _out("SETTLEMENT", "对局结算", [f"【结算】星数 {_i(_d(ss.get('top_bar')).get('stars') or run.get('stars'))} | 赛后点顶栏【↺】清空底牌"], t0)
    return _out(scene, "非策略画面", ["切入【团队看板/日程/商店/芯盒/队列策略】后自动推演"], t0, run_patch=dp, skip=True)
