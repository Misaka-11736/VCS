# -*- coding: utf-8 -*-
"""VCS v1.1.5 data-driven 6x6 Core Box solver (uint64 masks + LRU(256))."""
from __future__ import annotations

import itertools, json, threading, time
from collections import OrderedDict
from functools import reduce
from pathlib import Path
from typing import Any
W, H, N, _FULL, _ATTRS = 6, 6, 36, (1 << 36) - 1, ("破招", "格挡", "会心", "闪避")
_QDEF = {"绿": (60, 15, False), "蓝": (120, 20, True), "紫": (240, 25, True), "金": (360, 30, True), "SSR": (360, 30, True)}
_MKEYS = ("攻击%", "抗压%", "驻场加成%", "连携加成%", "抗压穿透%", "同接减伤%", "积极%", "协同%", "治疗效果%")
_ADJ = [sum(1 << (r * 6 + c + d) for d, ok in ((-6, r > 0), (6, r < 5), (-1, c > 0), (1, c < 5)) if ok) for r in range(6) for c in range(6)]
_NBR8 = [sum(1 << ((r + dr) * 6 + c + dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if (dr or dc) and 0 <= r + dr < 6 and 0 <= c + dc < 6)
         for r in range(6) for c in range(6)]
_ROW, _COL = [sum(1 << (r * 6 + c) for c in range(6)) for r in range(6)], [sum(1 << (r * 6 + c) for r in range(6)) for c in range(6)]
_BLOCKS = [(r, c, sum(1 << x for x in cs), sum(_ADJ[x] for x in cs) & ~sum(1 << x for x in cs), cs)
           for r in range(5) for c in range(5) for cs in ((r * 6 + c, r * 6 + c + 1, r * 6 + c + 6, r * 6 + c + 7),)]
_GD = json.loads(Path(__file__).resolve().with_name("gamedata.json").read_text("utf-8"))
_CBP, _BS = _GD["core_box_presets"], _GD["battle_styles"]
_PRESETS, _RULES, _CORNERS = _CBP["presets"], _CBP["box_rules"], set(_CBP["corner_top_left_cells"])
_TAG, _SW3, _SW1 = _CBP["tag_by_attr"], tuple(_CBP["slot_weights_3"]), tuple(_CBP["slot_weights_1"])
_STAR_RULES, _SMETA, _NO_DG = {int(k): v for k, v in _GD["card_star_rules"].items()}, _BS["style_meta"], set(_BS["no_dodge_chars"])
_NEED_BK, _NEED_DG, _LOCK, _CACHE = set(_BS["needs_backup_ids"]), set(_BS["needs_dodge_ids"]), threading.Lock(), OrderedDict()
def clear_corebox_cache() -> None:
    with _LOCK: _CACHE.clear()
def _bits(m: int) -> list[int]: return [i for i in range(36) if m & (1 << i)]
def _expand(m: int) -> int: return reduce(lambda a, i: a | _ADJ[i], _bits(m), 0)
def _comps(m: int) -> list[int]:
    out = []
    while m:
        c = f = m & -m
        m ^= c
        while f:
            f = _expand(f) & m
            c, m = c | f, m ^ f
        out.append(c)
    return out
def _bridge(base: int, u: int) -> int:
    cur = base | u
    cs = _comps(cur)
    if len(cs) <= 1: return 0
    mc = max(cs, key=int.bit_count)
    for cm in (x for x in cs if x != mc):
        vis, par, q, hit = mc, {}, _bits(mc), -1
        for u0 in q:
            if cm & (1 << u0):
                hit = u0
                break
            for v in _bits(_ADJ[u0] & ~vis):
                vis, par[v] = vis | (1 << v), u0
                q.append(v)
        if hit < 0: return -1
        while hit in par: cur, hit = cur | (1 << hit), par[hit]
        mc |= cm
    return cur & ~(base | u)
def _match_preset(name: str, db: dict[str, Any] | None, mode_type: str = "pve"):
    boxes, raw = (db or {}).get("core_boxes") or _PRESETS, (name or "").strip().strip("《》")
    ch = next((k for k in boxes if k and (k in raw or raw in k)), "三角进攻")
    pe = _PRESETS.get(ch) or boxes.get(ch) or {}
    rows = pe.get("pvp_rows") if (mode_type == "pvp" and pe.get("pvp_rows")) else pe.get("pve_rows")
    g = [(1 << (r * 6 + c), t) for r, rw in enumerate(rows[:6]) for c, t in enumerate(str(rw).split()[:6])]
    pref = [str(a) for a in pe.get("preferred_attrs") or () if a]
    return ch, sum(b for b, t in g if "0" in t), sum(b for b, t in g if "*" in t), pref, int(pe.get("max_slots") or 3)
def resolve_card_spec(card: dict[str, Any], cards_db: dict[str, Any]) -> dict[str, Any]:
    e = cards_db.get(str(card.get("name") or "").strip()) if isinstance(cards_db.get(str(card.get("name") or "").strip()), dict) else {}
    q, nm = str(card.get("quality") or e.get("quality") or "绿").strip(), str(card.get("name") or "").strip()
    qp, qc, qt = _QDEF.get(q, _QDEF["绿"])
    lv = min(9, max(1, int(card.get("level") or 1)))
    lm = ((e.get("levels_table") or {}).get(str(lv)) or (e.get("level_mods") or {}).get(str(lv)) or {}) if isinstance(e, dict) else {}
    ex = float(lm.get("抗压穿透%") or lm.get("驻场加成%") or lm.get("连携加成%") or 0)
    return {"name": nm, "card_id": int(card.get("card_id") or e.get("card_id") or 0), "attr": str(card.get("attr") or e.get("attr") or "").strip(),
            "quality": q, "level": lv, "star_cap": int(e.get("star_cap") or qc), "price_pt": int(card.get("price") or e.get("price_pt") or qp),
            "inherit_cost": int(e.get("inherit_cost") or 2000), "formula_known": True, "has_trait": bool(e.get("has_trait", qt)),
            "level_mods": lm, "cid": card.get("cid", nm), "stat_pct_sum": float(lm.get("攻击%") or 0) + float(lm.get("抗压%") or 0) + 1.6 * ex}
def _eval_star_rules(rules, i, t, raw_s, cells, tags, k_adj, stats, mks):
    def _cnt(mk, tg=0):
        if not mk or tg == 0: return mk.bit_count() if mk else 0
        w = t if tg == "t" else int(tg)
        return sum(1 for j, cj in enumerate(cells) if (mk & (1 << cj)) and (tags[j] == w or (w == 34 and tags[j] >= 3)))
    for r in rules:
        w = r.get("when")
        if (w == "adj_f" and not k_adj) or (w == "adj_f2" and k_adj < 2): continue
        if isinstance(w, dict):
            if "stat" in w and stats[w["stat"]] < int(w["ge"]): continue
            if "eq_same_tag" in w and _cnt(mks[w["eq_same_tag"]]) != _cnt(mks[w["eq_same_tag"]], t): continue
            if "cnt" in w:
                cv = _cnt(mks[w["cnt"]], w.get("tag", 0))
                if ("gt" in w and cv <= w["gt"]) or ("eq" in w and cv != w["eq"]) or ("ge" in w and cv < w["ge"]): continue
        val = (int(r["v"]) if "v" in r else k_adj * int(r["v_adj_f"]) if "v_adj_f" in r
               else _cnt(mks[r["v_cnt"][0]], r["v_cnt"][1]) * int(r.get("mult", 1)) if "v_cnt" in r
               else min(int(r.get("cap", 10**9)), stats[r["stat"]] // max(1, int(r["step"])))) * int(r.get("smult", 1))
        if val and r.get("inc_self", True): raw_s[i] += val
        if val and (to := r.get("to")):
            mk, want = mks[to], (t if r.get("tag", 0) == "t" else int(r.get("tag", 0)))
            for j, cj in enumerate(cells):
                if (mk & (1 << cj)) and (not want or tags[j] == want or (want == 34 and tags[j] >= 3)): raw_s[j] += val
def evaluate_board(box_name, preferred_attrs, special_mask, fighter_blocks, placed_cards, team_sense=0,
                   *, star_target=0, counter_attr="", trait_target=0, member_styles=None):
    nf, m, pc, ps = len(fighter_blocks), len(placed_cards), [c for c, _ in placed_cards], [s for _, s in placed_cards]
    pa, pt, pm = [s["attr"] for s in ps], [_TAG.get(s["attr"], 0) for s in ps], sum(1 << c for c in pc)
    b_adj, b_log = [_BLOCKS[bi][3] for _, bi, *_ in fighter_blocks], sum(f[3] for f in fighter_blocks)
    m_will, raw_s, k_adjs, adj_fs = max((f[2] for f in fighter_blocks), default=0), [s["level"] for s in ps], [0] * m, [[] for _ in range(m)]
    br = _RULES.get(box_name) or next((v for k, v in _RULES.items() if k in box_name), {})
    sb = {"blog": b_log, "ts": team_sense, "max_will": m_will, "box_logic": b_log, "team_sense": team_sense}
    for i, (ci, sp) in enumerate(placed_cards):
        bit, ot = 1 << ci, pm & ~(1 << ci)
        afs = adj_fs[i] = [fi for fi in range(nf) if b_adj[fi] & bit]
        k_adjs[i] = len(afs)
        fs = {**sb, **{k: max((fighter_blocks[f][x] for f in afs), default=0) for k, x in (("w", 2), ("l", 3), ("p", 4))}}
        mks = {"adj4": _ADJ[ci] & ot, "nbr8": _NBR8[ci] & ot, "row": _ROW[ci // 6] & ot, "col": _COL[ci % 6] & ot, "other": ot}
        if rl := _STAR_RULES.get(int(sp.get("card_id") or 0)): _eval_star_rules(rl, i, pt[i], raw_s, pc, pt, len(afs), fs, mks)
        elif afs: raw_s[i] += 2
        ab, tb, wb, spb, cb = br.get("attr_bonus"), br.get("team_bonus"), br.get("adj_will_bonus"), br.get("special_bonus"), br.get("corner_bonus")
        raw_s[i] += (min(ab["cap"], fs[ab["stat"]] // ab["step"]) if ab and pa[i] in ab["attrs"] else 0) + (
            tb["stars"] if tb and nf >= tb["min_fighters"] and len(afs) >= tb["min_adj_f"] else 0) + (
            m_will // wb["step"] if wb and len(afs) >= wb["min_adj_f"] else 0) + (
            spb["stars"] if spb and nf == spb["exact_fighters"] and (special_mask & bit) else 0) + (
            cb["stars"] if cb and nf == cb["exact_fighters"] and any(fighter_blocks[f][1] in _CORNERS for f in afs) else 0)
    c_stars = [min(ps[i]["star_cap"], max(0, raw_s[i])) for i in range(m)]
    tot_s = nf * 3 + sum(c_stars)
    tids = {ps[i]["card_id"] for i in range(m) if (special_mask & (1 << pc[i])) and ps[i]["has_trait"] and (k_adjs[i] or ps[i]["card_id"] == 93303)}
    sw, ps_sc = (_SW1 if "聚光灯" in box_name else _SW3), (int(br.get("solo_per_star_scale", 1)) if nf == 1 else 1)
    hf_bt, cm, ms_m = ("breakthrough_stars" in br and tot_s >= br["breakthrough_stars"]), br.get("counter_mult"), member_styles or {}
    cp, adj_ac, f_pr, any_dg = (30 * min(50, tot_s) + 60 * max(0, tot_s - 50)) * 0.015, {}, [], False
    for fi, (fn, bi, *_) in enumerate(fighter_blocks):
        mt = _SMETA.get(str(ms_m.get(fn) or ""), {})
        role, slot, pstr, nd, spf = mt.get("role", ""), mt.get("slot", ""), mt.get("attr", ""), fn in _NO_DG, bool(_BLOCKS[bi][2] & special_mask)
        any_dg |= not nd
        f_pr.append(set(mt.get("preferred_trait_ids") or ()))
        tk, dm, hl = "承伤" in role, any(k in role for k in ("输出", "伤害", "斩杀")), "恢复" in role
        fr = 1.0 if (nf == 1 or slot == "1号位") else (0.15 if (slot and "1" not in slot) else 0.6)
        mv, cs, fa = [0.0] * 9, {a: 0.0 for a in _ATTRS}, br.get("fighter_assist_pct")
        mv[2] = br.get("special_fighter_onfield_pct", 0.0) * spf + (
            br.get("solo_onfield_pct_per_star", 0.0) * (nf == 1) + br.get("breakthrough_onfield_pct_per_star", 0.0) * hf_bt) * tot_s
        mv[3] = br.get("special_fighter_assist_pct", 0.0) * spf + (fa["value"] if fa and nf >= fa["min_fighters"] else 0.0)
        for i in (x for x in range(m) if fi in adj_fs[x]):
            sp, a, lm = ps[i], pa[i], ps[i]["level_mods"]
            if a in cs:
                adj_ac[a], cs[a] = adj_ac.get(a, 0) + 1, cs[a] + tot_s * (cm["value"] if cm and nf >= cm["min_fighters"] and a == counter_attr else 1.0)
            for ki, mk in enumerate(_MKEYS if lm else ()): mv[ki] += float(lm.get(mk) or lm.get(mk.rstrip("%")) or 0)
            if not lm: mv[0], mv[1] = mv[0] + sp["stat_pct_sum"] * 0.35, mv[1] + sp["stat_pct_sum"] * 0.35
        ae = (60.0 + ps_sc * tot_s) * (1.0 + mv[0] / 100.0) * (1.25 if dm else 0.85 if tk else 1.0)
        he = (480.0 + (15 * ps_sc + br.get("breakthrough_hp_per_star", 0.0) * hf_bt) * tot_s) * (1.0 + mv[1] / 100.0) * (1.25 if tk else 0.85 if dm else 1.0)
        ch = sum((1.28 if counter_attr and k == counter_attr else 1.35 if k in pstr else 1.08 if k in preferred_attrs
                  else 0.75 if any(x in pstr for x in _ATTRS) else 1.0) * v / (v + 2400.0) for k, v in cs.items() if not (nd and k == "闪避"))
        u = (3 * he + 30 * ae + 17500 * ch + 1.7 * fr * mv[2] + 1.1 * (0 if nf == 1 else 1 - fr * 0.85) * mv[3]
             + 0.95 * (1 if dm else 0.65) * mv[4] + 1.3 * fr * mv[5] + 0.65 * mv[6] + 0.85 * (0.5 if nf > 1 else 0) * mv[7]
             + 0.6 * (1 if hl else 0.15) * mv[8])
        cp += (sw[fi] if fi < len(sw) else 0.85) * u / 10.0
    cp += sum((26.0 + 14.0 * sum(t in fp for fp in f_pr)) * (1.0 + min(b_log, 1200) / 6000.0)
              for t in tids if (nf >= 2 or t not in _NEED_BK) and (any_dg or t not in _NEED_DG))
    acs = sorted(adj_ac.values(), reverse=True)
    cp += 25.0 * (len(acs) >= 2 and acs[0] >= 2 and acs[1] >= 1)
    s_ok, t_ok = (star_target <= 0 or tot_s >= star_target), (trait_target <= 0 or len(tids) >= trait_target)
    return {"key": (0 if "区域骑士" in box_name else nf, int(s_ok and t_ok), star_target if s_ok else tot_s, round(cp, 2), tot_s),
            "combat_power": round(cp, 2), "total_stars": tot_s, "star_gate_met": s_ok, "trait_gate_met": t_ok,
            "feat_on_special": len(tids), "card_stars": c_stars, "card_k_adj": k_adjs}
def _qap(box, pref, sp_m, f_blks, c_cells, specs, ts, dl=0.0, **kw):
    k, cm = min(len(c_cells), len(specs)), sum(1 << x for x in c_cells)
    if not k: return [], evaluate_board(box, pref, sp_m, f_blks, [], ts, **kw)
    oc = sorted(c_cells, key=lambda c: sum(bool(_BLOCKS[bi][3] & (1 << c)) for _, bi, *_ in f_blks) * 10
                + 4 * bool(sp_m & (1 << c)) + (_NBR8[c] & cm).bit_count(), reverse=True)
    os_ = sorted(specs, key=lambda s: (int(s["has_trait"]), s["attr"] in pref, s["level"], s["star_cap"]), reverse=True)
    pl, bn, fc = [(oc[i], os_[i]) for i in range(k)], os_[k:], oc[k:]
    bev = evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw)
    for _ in range(2):
        imp = False
        for i in range(k):
            if dl and time.perf_counter() >= dl: return pl, bev
            for j in range(i + 1, k):
                oi, oj = pl[i], pl[j]
                pl[i], pl[j] = (oi[0], oj[1]), (oj[0], oi[1])
                if (ev := evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw))["key"] > bev["key"]: bev, imp = ev, True
                else: pl[i], pl[j] = oi, oj
            for lst, is_c in ((bn, False), (fc, True)):
                for ix, val in enumerate(lst):
                    old, pl[i] = pl[i], (val, pl[i][1]) if is_c else (pl[i][0], val)
                    if (ev := evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw))["key"] > bev["key"]:
                        lst[ix], bev, imp = old[0 if is_c else 1], ev, True
                    else: pl[i] = old
        if not imp: break
    return pl, bev
def extract_board_and_bag_specs(cb, run, gd, *, exclude_in_cart=False):
    cdb, specs, seen = gd.get("cards") if isinstance(gd.get("cards"), dict) else {}, [], set()
    for i, c in enumerate(cb.get("bag_cards") or ()):
        if isinstance(c, dict) and str(c.get("name") or "").strip() and not (exclude_in_cart and c.get("in_cart")):
            if (cid := str(c.get("cid") or f"{str(c['name']).strip()}#{i}")) not in seen:
                seen.add(cid)
                specs.append(resolve_card_spec({**c, "cid": cid}, cdb))
    for r, row in enumerate(cb.get("cells") or ()):
        for ci, cell in enumerate(row if isinstance(row, list) else ()):
            if isinstance(cell, dict) and str(cell.get("state") or "").lower() == "card":
                specs.append(resolve_card_spec({"name": str(cell.get("card") or "").strip() or "在盘心得卡",
                                                "attr": cell.get("attr", ""), "cid": f"board_{r}_{ci}"}, cdb))
    return specs or [resolve_card_spec({**c, "cid": str(c.get("cid") or f"{c['name']}#{i}")}, cdb)
                     for i, c in enumerate(run.get("owned_cards") or ()) if isinstance(c, dict) and str(c.get("name") or "").strip()]
def evaluate_cards_on_masks(bn, pref, states, specs, ts, *, time_budget_ms=5.0, **kw):
    dl, bev, bpl, bst = time.perf_counter() + time_budget_ms / 1000.0, None, [], None
    for st in states:
        pl, ev = _qap(bn, pref, st[3], st[2], st[1], specs, ts, dl, **kw)
        if bev is None or ev["key"] > bev["key"]: bev, bpl, bst = ev, pl, st
        if time.perf_counter() >= dl: break
    return {"ev": bev or evaluate_board(bn, pref, 0, [], [], ts, **kw), "placed": bpl, "winning_state": bst}
def build_board_layout_payload(box_name, pred_stars, suggest_reset, unlock_count, unlock_k_target,
                               fps, cps, base_mask, added_cells, special_mask):
    return {"box_name": str(box_name or ""), "pred_stars": int(pred_stars or 0), "suggest_reset": bool(suggest_reset),
            "unlock_count": int(unlock_count or 0), "unlock_k_target": int(unlock_k_target or 0),
            "fighters": [{"slot": int(f["slot"]), "name": str(f["name"]), "r": int(f["r"]), "c": int(f["c"])} for f in fps],
            "cards": [{"name": str(c["name"]), "attr": str(c.get("attr") or ""), "level": int(c.get("level") or 1),
                       "r": int(c["r"]), "c": int(c["c"]), "stars": int(c.get("stars") or 0)} for c in cps],
            "base_mask": int(base_mask), "added_cells": [int(x) for x in added_cells], "special_mask": int(special_mask)}
def solve_core_box(cb, run, gd, mode="steady", mode_type="pve", star_target=0, counter_attr="", trait_target=0):
    t0, cb, run, db = time.perf_counter(), cb or {}, run or {}, gd or {}
    bn, bm, sp_m, pref, max_s = _match_preset(str(cb.get("core_box_name") or run.get("core_box_name") or ""), db, mode_type)
    kv, ms, chs = int(cb.get("unlockable_k") or 0), run.get("member_stats") or {}, db.get("characters") or {}
    mems = tuple(str(x).strip() for x in run.get("members") or () if str(x).strip())
    mstyles = run.get("member_styles") if isinstance(run.get("member_styles"), dict) else None
    bag_sig = tuple((str(c.get("name") or ""), int(c.get("level") or 1), str(c.get("attr") or ""))
                    for c in cb.get("bag_cards") or () if isinstance(c, dict))
    own_sig = () if bag_sig else tuple((str(c.get("name") or ""), int(c.get("level") or 1))
                                       for c in run.get("owned_cards") or () if isinstance(c, dict))
    ck = (bn, mode_type, kv, mems, tuple((m, (ms.get(m) or {}).get("will"), (ms.get(m) or {}).get("logic"),
          (ms.get(m) or {}).get("sense")) for m in mems), bag_sig or own_sig, bool(cb.get("cells")),
          star_target, counter_attr, trait_target, tuple(sorted((mstyles or {}).items())))
    with _LOCK:
        if ck in _CACHE:
            _CACHE.move_to_end(ck)
            return {**_CACHE[ck], "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3)}
    ranked = sorted(((m, *(int((ms.get(m) or {}).get(k) or ((chs.get(m) or {}).get("base_stats") or {}).get(k) or 50)
                           for k in ("will", "logic", "sense"))) for m in mems), key=lambda x: x[1] + x[2], reverse=True)
    ts, specs = sum(x[3] for x in ranked), extract_board_and_bag_specs(cb, run, db)
    kw = {"star_target": star_target, "counter_attr": counter_attr, "trait_target": trait_target, "member_styles": mstyles}
    tb, dl, sp_f = min(max_s, max(1, len(ranked) or max_s)), t0 + 0.005, ("区域骑士" in bn or "合锋破阵" in bn)
    bvals = ([2] + [x for x in range(tb, 0, -1) if x != 2]) if ("区域骑士" in bn and tb >= 2) else list(range(tb, 0, -1))
    best, cached = None, []
    for b in bvals:
        feas = sorted((bi for bi, (_, _, m_, _, _) in enumerate(_BLOCKS) if (m_ & ~bm).bit_count() <= kv),
                      key=lambda bi: ((_BLOCKS[bi][2] & bm).bit_count(), (_BLOCKS[bi][2] & sp_m).bit_count()), reverse=True)[:14]
        cands = []
        for comb in itertools.combinations(feas, b):
            if any(_BLOCKS[comb[i]][2] & _BLOCKS[comb[j]][2] for i in range(b) for j in range(i + 1, b)): continue
            u = sum(_BLOCKS[bi][2] for bi in comb)
            if (u & ~bm).bit_count() > kv or (brg := _bridge(bm, u)) < 0 or (req := (u | brg) & ~bm).bit_count() > kv: continue
            adjs = [_BLOCKS[bi][3] for bi in comb]
            sh = sum((adjs[i] & adjs[j] & ~u).bit_count() for i in range(b) for j in range(i + 1, b))
            cands.append((sum(1000 for bi in comb if sp_f and (_BLOCKS[bi][2] & sp_m)) + sh * (1500 if "三角进攻" in bn else 600)
                          + sum(bool(a & ~u & sp_m) for a in adjs) * 450 - req.bit_count() * 100, comb, req, u, adjs))
        for _, comb, req, u, adjs in sorted(cands, reverse=True)[:3]:
            if time.perf_counter() >= dl and best: break
            cur, added = bm | req, _bits(req)
            for _ in range(min(max(0, kv - len(added)), (_FULL & ~cur).bit_count())):
                if not (cm := _expand(cur) & ~cur): break
                bx = max(_bits(cm), key=lambda i: (1000 if (ka := sum(bool(a & (1 << i)) for a in adjs)) else 0)
                         + max(0, ka - 1) * (1150 if "三角进攻" in bn else 480)
                         + (760 if sp_f and (sp_m & (1 << i)) else 340 if sp_m & (1 << i) else 0))
                cur, added = cur | (1 << bx), added + [bx]
            cc, fb = _bits(cur & ~u), [(ranked[s][0], bi, *ranked[s][1:]) if s < len(ranked) else (f"主力{s + 1}", bi, 50, 50, 50)
                                       for s, bi in enumerate(comb)]
            pl, ev = _qap(bn, pref, sp_m, fb, cc, specs, ts, dl, **kw)
            cached.append((cur, cc, fb, sp_m))
            if best is None or ev["key"] > best["ev"]["key"]:
                best = {"mask": cur, "added": added, "fb": fb, "pl": pl, "ev": ev, "fit": b, "kt": min(kv, (_FULL & ~bm).bit_count())}
        if best and not ("区域骑士" in bn and b == 2 and tb >= 3): break
    best = best or {"mask": bm, "added": [], "fb": [], "pl": [], "fit": 0, "kt": kv, "ev": evaluate_board(bn, pref, sp_m, [], [], ts, **kw)}
    ev, added = best["ev"], best["added"]
    fps = [{"slot": i + 1, "name": nm, "r": _BLOCKS[bi][0] + 1, "c": _BLOCKS[bi][1] + 1,
            **({"style_attr": str(mstyles[nm])} if mstyles and mstyles.get(nm) else {})} for i, (nm, bi, *_) in enumerate(best["fb"])]
    cps = [{"name": s["name"], "cid": s["cid"], "attr": s["attr"], "level": s["level"], "formula_known": True,
            "r": ci // 6 + 1, "c": ci % 6 + 1, "stars": ev["card_stars"][i], "star_cap": s["star_cap"], "adj_fighters": ev["card_k_adj"][i],
            "reason": "贴多角色" if ev["card_k_adj"][i] >= 2 else ("特殊格" if sp_m & (1 << ci) else "贴角色")}
           for i, (ci, s) in enumerate(best["pl"])]
    res = {"core_box_name": bn, "suggest_reset": False, "fighters_fit": best["fit"], "fighters_target": tb,
           "unlock_order": [(c // 6 + 1, c % 6 + 1) for c in added], "unlock_k_target": best["kt"], "spent_plus_k": kv,
           "fighter_placements": fps, "card_placements": cps, "grid_lines": [], "score": ev["combat_power"],
           "board_layout": build_board_layout_payload(bn, ev["total_stars"], False, len(added), best["kt"], fps, cps, bm, added, sp_m),
           "combat_power": ev["combat_power"], "pred_stars": ev["total_stars"], "star_target": star_target,
           "star_gate_met": ev["star_gate_met"], "feat_on_special": ev["feat_on_special"], "trait_gate_met": ev["trait_gate_met"],
           "alt_box_tip": None, "cached_top_states": cached[:4], "touch_count": sum(k >= 1 for k in ev["card_k_adj"]),
           "multi_touch_count": sum(k >= 2 for k in ev["card_k_adj"]), "special_count": sum(bool(sp_m & (1 << ci)) for ci, _ in best["pl"]),
           "connected": len(_comps(best["mask"])) <= 1, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
    with _LOCK:
        _CACHE[ck] = dict(res)
        if len(_CACHE) > 256: _CACHE.popitem(last=False)
    return res
