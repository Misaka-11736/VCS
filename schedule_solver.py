# -*- coding: utf-8 -*-
"""VCS v1.1.5 exact training-vector, cell-hunger & multi-day schedule optimizer."""
from __future__ import annotations
import itertools, re, threading, time
from typing import Any
from store import TALENT_KEYS, compute_active_modifiers, get_stream_max_people, is_valid_member_name, resolve_char_alias
_SCH_LOCK, _SCH_CACHE = threading.Lock(), {}
def clear_schedule_cache():
    with _SCH_LOCK: _SCH_CACHE.clear()
_TK, _TS, _SI = ("体能训练", "策略训练", "表演训练"), ("体", "策", "表"), {"意志": 0, "逻辑": 1, "感知": 2}
_SH = {"七海Nana7mi": "七海", "雪糕cheese": "雪糕", "东爱璃Lovely": "东爱璃",
       "宣小纸不怕火": "宣小纸", "白神遥Haruka": "白神遥", "恬豆发芽了": "恬豆", "伊万酱哒油": "伊万"}
_RF, _RG = re.compile(r"粉丝(?:数)?[^\d]{0,6}(\d+(?:\.\d+)?)\s*(万|k|K)?"), re.compile(r"(\d+)?\s*名?.*?(意志|逻辑|感知).*?达到\s*([A-Fa-f][+\-−－]?)")
_RS, _RT = re.compile(r"(?:芯盒)?总?星数[^\d]{0,4}(\d+)\s*星?"), re.compile(r"激活\s*(\d+)\s*条?.*?特性")
def _d(v): return v if isinstance(v, dict) else {}
def _l(v): return v if isinstance(v, list) else []
_s, _sh = (lambda v: v.strip() if isinstance(v, str) else ""), (lambda nm: _SH.get(nm, nm))
def _v3(r): return (_i(r[0]), _i(r[1]), _i(r[2])) if isinstance(r, (list, tuple)) and len(r) >= 3 else (0, 0, 0)
def _i(v: Any, d: int = 0) -> int:
    if isinstance(v, bool) or v is None: return d
    return round(v) if isinstance(v, (int, float)) else (int(m.group(0)) if (m := re.search(r"-?\d+", str(v).replace(",", ""))) else d)
def _cells_at(s: int, sl: list[tuple[int, int]]) -> int:
    return next((sl[i - 1][0] for i, (_, th) in enumerate(sl) if s < th and i > 0), max(4, sl[0][0] - 1) if (sl and s < sl[0][1]) else (sl[-1][0] if sl else 4))
def _ret(sc, ti, ls, pt, t0):
    return {"scene": sc, "title": ti, "lines": ls, "grid_lines": [], "core_box_meta": {}, "run_patch": pt,
            "state_patch": {}, "skip": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
def _eval_tr(tm, lm, anc, n, stats, cores, carry, rates, com, ext, s0, slots, c0, wc, ws, sb, go, no_s, cc):
    ld = [tuple(com[j] + (ext[j] if i == anc else 0) for j in range(3)) if lm & (1 << i) else (0, 0, 0) for i in range(n)]
    bs, trs = s0 + sum(x[2] for x in ld), [i for i in range(n) if tm & (1 << i)]
    w_i, c_of = (lambda i: wc if i in cores else ws), (lambda s: 0 if no_s else max(0, cc.setdefault(s, _cells_at(s, slots)) - c0))
    fu = sum((1.18 if i == carry else 1.0) * sum(ld[i][j] * w_i(i)[j] for j in range(3)) for i in range(n) if i not in trs)
    if not trs: return [-1] * n, bs, c_of(bs), (sum(sum(stats[i][si] + ld[i][si] >= gv for i in range(n)) >= gc for si, gv, gc in go) if go else 0), fu + c_of(bs) * sb
    uwl = bool(go) and any(si in (0, 1) and sum(stats[i][si] + ld[i][si] >= gv for i in range(n)) < gc for si, gv, gc in go)
    ch, tset, nt = [(0, 1, 2) if (i in cores or uwl) else (2,) for i in trs], set(trs), len(trs)
    tu = [tuple((1.18 if i == carry else 1.0) * sum((ld[i][j] + rates[k][j]) * w_i(i)[j] for j in range(3)) for k in range(3)) for i in trs]
    rds, best = (rates[0][2], rates[1][2], rates[2][2]), None
    bg = [sum(stats[i][si] + ld[i][si] >= gv for i in range(n) if i not in tset) for si, gv, _ in go]
    vecs = [tuple(max(c, key=lambda k: tu[t][k]) for t, c in enumerate(ch))] if (not go and (no_s or sb < 50)) else itertools.product(*ch)
    for vec in vecs:
        ps, u = bs + sum(rds[vec[t]] for t in range(nt)), fu + sum(tu[t][vec[t]] for t in range(nt))
        sg, gh = c_of(ps), (sum(bg[o] + sum(stats[trs[t]][si] + ld[trs[t]][si] + rates[vec[t]][si] >= gv for t in range(nt)) >= gc
                                for o, (si, gv, gc) in enumerate(go)) if go else 0)
        key = (gh, int(sg > 0 and sb >= 50.0), round(u + sg * sb, 3), ps)
        if best is None or key > best[0]: best = (key, vec, ps, sg, u + sg * sb)
    kd = [best[1][trs.index(i)] if i in tset else -1 for i in range(n)]
    return kd, best[2], best[3], best[0][0], best[4]
def _norm_sts(c_sts, db):
    rst, cat = db.get("streams"), {}
    for e in (rst if isinstance(rst, list) else [x for v in _d(rst).values() for x in (v if isinstance(v, list) else [v])]):
        if isinstance(e, dict) and _s(e.get("title")): cat.setdefault(_s(e["title"]), []).append(e)
    return [{"title": tt, "req": rv if (any(rv) or len(_l(mt.get("req"))) != 4) else [max(0, _i(x)) for x in mt["req"]],
             "fans": _i(st.get("fans")) or _i(mt.get("fans")), "drop_card": _s(st.get("card")) or _s(mt.get("drop_card")),
             "pts": _i(st.get("pt") if st.get("pt") is not None else st.get("pts")) or _i(mt.get("pts")),
             "common": com if any(com) else _v3(mt.get("common")), "extra": ext if any(ext) else _v3(mt.get("extra")),
             "is_hot": bool(st.get("is_hot")), "from_ocr": bool(st.get("from_ocr"))}
            for st in (_d(r) for r in c_sts)
            for tt, rv, cd in [(_s(st.get("title")) or "未知直播", [max(0, _i(str(_d(st.get("reqs")).get(k)).split("/")[-1])) for k in TALENT_KEYS],
                                cat.get(_s(st.get("title")) or "未知直播", []))]
            for mt in [next((c for c in cd if any(rv) and len(_l(c.get("req"))) == 4 and [_i(x) for x in c["req"]] == rv), cd[0] if cd else {})]
            for com, ext in [(_v3(st.get("common_bonus")), _v3(st.get("host_bonus")))]]
def _phase(cb, cc, s0, hl, nco, unr, fr):
    pk = 1 if "三角进攻" in cb else 0 if ("村好剑" in cb or "聚光灯" in cb) else (2 if cc < hl else 1) if ("区域骑士" in cb or "合锋破阵" in cb) else -1
    if cc < 14 or s0 < 680: return "开格优先", (1.1 if pk == 0 else .85, 1.25 if pk == 1 else .9, 2.4 + .4 * nco), (.7, .75, 2.8 + .4 * nco), 95 + 35 * nco
    if cc < 20 or s0 < 1200: return "补核+开格", (1.45 if pk == 0 else 1, 1.7 if pk == 1 else 1, 1.45 if pk == 2 else 1 + .2 * nco), (.75, .8, 2.2 + .25 * nco), 60 + 20 * nco
    if cc < 22 and s0 < 1800 and not (unr and fr): return "补核属性", (1.5 if pk == 0 else 1.05, 1.75 if pk == 1 else 1.15, .8), (.8, .85, 1.8), 32.0
    return "冲刺主属性", (1.55 if pk == 0 else 1, 1.75 if pk == 1 else 1.25, .65), (.9, .95, .8 if unr else 1.4), 0.0 if unr else 18.0
def _parse_objs(objs, grades):
    ft, st, trt, go = 0, 0, 0, []
    for od in (_d(o) for o in objs):
        if od.get("done"): return True, 0, 0, 0, []
        txt = _s(od.get("text"))
        if mf := _RF.search(txt):
            iv = round(float(mf.group(1)) * (10000 if mf.group(2) == "万" else 1000 if (mf.group(2) or "").lower() == "k" else 1))
            ft = iv if not ft else min(ft, iv)
        if (mg := _RG.search(txt)) and (gv := grades.get(mg.group(3).upper().replace("−", "-").replace("－", "-"), 0)) > 0:
            go.append((_SI.get(mg.group(2), 2), gv, max(1, min(4, int(mg.group(1) or 1)))))
        if ms := _RS.search(txt): st = int(ms.group(1)) if not st else min(st, int(ms.group(1)))
        if mt := _RT.search(txt): trt = int(mt.group(1)) if not trt else min(trt, int(mt.group(1)))
    return False, ft, st, trt, go
def solve_schedule_plan(screen_state, gamedata, current_run, mode="auto"):
    """Exact {体,策,表}^N x stream optimizer with cell-hunger phases and multi-day lookahead."""
    t0, ss, db, run = time.perf_counter(), _d(screen_state), _d(gamedata), _d(current_run)
    sc_nm, sch, top = _s(ss.get("scene")) or "CHAR_SCHEDULE", _d(ss.get("schedule")), _d(ss.get("top_bar"))
    cr, cb_n = _d(db.get("cultivation_rules")), _s(run.get("core_box_name"))
    tr_d, sr_i, but = _d(cr.get("training_rates")), _d(cr.get("stress_rules")), _d(cr.get("board_unlock_tables"))
    br = [_v3(tr_d.get(k)) if len(_l(tr_d.get(k))) >= 3 else (50, 16, 16) for k in _TK]
    sr = {k: _i(sr_i.get(k), dv) for k, dv in (("stream", 20), ("train", 30), ("rest", -30), ("emotion_talk", -50), ("night_chat_all", -10), ("blowout", 100))}
    grades = {str(k).upper().replace("−", "-").replace("－", "-"): _i(v) for k, v in _d(cr.get("grade_tiers")).items()}
    rsl = but.get("cunhaojian_pve" if "村好剑" in cb_n else "standard_pve") or cr.get("sense_slot_thresholds")
    slots = sorted((_i(p[0]), _i(p[1])) for p in _l(rsl) if isinstance(p, (list, tuple)) and len(p) >= 2)
    mods = compute_active_modifiers(run, db)
    gw, gl, gs = (max(.2, 1 + float(mods.get(k) or 0)) for k in ("will_growth_pct", "logic_growth_pct", "sense_growth_pct"))
    tpm, tall = _d(mods.get("train_pct")), float(mods.get("train_all_pct") or 0)
    rates = [(round(r[0] * (m := max(.2, 1 + float(tpm.get(_TK[i]) or 0) + tall)) * gw), round(r[1] * m * gl), round(r[2] * m * gs)) for i, r in enumerate(br)]
    sf_m, sp_m = max(.2, 1 + float(mods.get("stream_fans_pct") or 0)), max(.2, 1 + float(mods.get("stream_pt_pct") or 0))
    p_gr, p_hb = min(.85, max(0, .1 + float(mods.get("train_great_prob") or 0))), min(.85, max(0, .1 + float(mods.get("stream_hot_prob") or 0)))
    st_d, tr_dlt, rs_d, blow = max(0, sr["stream"]), max(5, sr["train"] + int(mods.get("train_stress_delta") or 0)), abs(sr["rest"]), sr["blowout"]
    tk_d, nt_d = abs(sr["emotion_talk"]) + int(mods.get("emotion_talk_bonus") or 0), abs(sr["night_chat_all"])
    cn = rc if is_valid_member_name(rc := resolve_char_alias(_s(sch.get("character")), db), db) else ""
    is_p, cp_r = bool(sch.get("is_preview")), sch.get("current_plans") or sch.get("current_plan")
    cplan = " + ".join(_s(x) for x in cp_r if _s(x)) if isinstance(cp_r, list) else _s(cp_r)
    sc_cur = max(0, _i(sch["stress_cur"]) if sch.get("stress_cur") is not None else _i(sch.get("stress_bar_est")))
    sc_nxt, dl = _i(sch.get("stress_next"), sc_cur), _i(top.get("days_left")) or _i(run.get("days_left")) or 2
    is_md, fr, cap = (bool(top.get("is_match_day")) or sc_nm == "MATCH_DAY_BASE"), dl == 1, (blow - 1 if dl == 1 else 88)
    max_p, has_nc = get_stream_max_people(run, db, ui_cap=_i(sch.get("stream_cap_ui"))), bool(mods.get("has_night_chat")) or any(
        "宏观调整" in str(p) and _i(_d(_d(run.get("protocol_details")).get(str(p))).get("level"), 10) >= 10 for p in _l(run.get("run_protocols")))
    mems = list(dict.fromkeys(([cn] if cn else []) + [
        rm for m in _l(run.get("members")) if (rm := resolve_char_alias(_s(m), db)) and is_valid_member_name(rm, db)]))[:4]
    n, aidx, m_st, m_tl = len(mems), (mems.index(cn) if cn in mems else -1), _d(run.get("member_stats")), _d(run.get("member_talents"))
    cdb, avt, stresses, stats, talents = _d(db.get("characters")), _l(sch.get("avatar_talents")), [], [], []
    for ix, nm in enumerate(mems):
        ms, bs, sdm = _d(m_st.get(nm)), _d(_d(cdb.get(nm)).get("base_stats")), (_d(sch.get("stat_deltas")) if ix == aidx else {})
        stresses.append(max(0, min(blow, sc_cur if (ix == aidx and sch.get("stress_cur") is not None) else _i(ms.get("stress")))))
        stats.append([(_i(sch.get(k)) if (ix == aidx and not is_p and _i(sch.get(k)) > 0) else _i(ms.get(k)) if _i(ms.get(k)) > 0 else
                       (_i(sch.get(k)) - _i(sdm.get(k)) if (ix == aidx and _i(sch.get(k)) > _i(sdm.get(k)) > 0) else
                        (_i(sch.get(k)) if (ix == aidx and _i(sch.get(k)) > 0) else _i(bs.get(k)) or 50))) for k in ("will", "logic", "sense")])
        mt = _d(m_tl.get(nm)) or _d(_d(cdb.get(nm)).get("talents"))
        if len(mt) < 4 and n >= 2 and len(avt) == n and isinstance(avt[ix], dict): mt = {**avt[ix], **mt}
        talents.append([_i(mt.get(k)) for k in TALENT_KEYS])
    patch: dict[str, Any] = {}
    if cn and (sch.get("will") is not None or sch.get("stress_cur") is not None):
        mp = {} if is_p else {k: _i(sch[k]) for k in ("will", "logic", "sense") if _i(sch.get(k)) > 0}
        if sch.get("stress_cur") is not None: mp["stress"] = sc_cur
        if mp: patch["member_stats"] = {cn: mp}
    sc_tr = _d(sch.get("train_rates")) or (_d(_d(run.get("member_train_rates")).get(cn)) if cn else {})
    if _d(sch.get("train_rates")) and cn: patch["member_train_rates"] = {cn: sc_tr}
    if _i((cut := _d(top.get("card_upgrades"))).get("max")) > 0: patch["card_upgrades"] = {"used": _i(cut.get("used")), "max": _i(cut.get("max"))}
    if _i(top.get("days_left")) > 0: patch["days_left"] = _i(top.get("days_left"))
    if _l(ss.get("objectives")): patch["objectives"] = _l(ss["objectives"])
    if 2 <= len(avt) <= 4: patch["avatar_talents"] = avt
    rates = [_v3(sc_tr[tk]) if len(_l(sc_tr.get(tk))) >= 3 else rates[ki] for ki, tk in enumerate(_TK)]
    if is_md:
        cu, fn = (_d(patch.get("card_upgrades")) or _d(run.get("card_upgrades"))), int(mods.get("free_high_cards") or 0)
        uu, um, ft = _i(cu.get("used")), _i(cu.get("max")), (f"（★{_sh(resolve_char_alias(_s(run.get('captain')), db))}先领{fn}张0PT免费卡！）" if fn else "")
        ul = f"【② 升心得】尚余{um - uu}/{um}次(60~200PT·上限=商店等级)" if 0 <= uu < um else "【② 升心得】优先升主力相邻核心卡"
        return _ret(sc_nm, "比赛日 · 四步整备指引", [f"【① 逛商店】点【购买心得】{ft}，仅回收废卡(+30PT)", ul, "【③ 摆芯盒】↻重置开格，按图摆角色与卡", "【④ 进比赛】看敌首发选克制"], patch, t0)
    if sc_nm == "BASE_DAILY":
        if _d(ss.get("base_daily")).get("ready_depart"): return _ret(sc_nm, "养成日 · 准备出发", ["【日程已排完】点【准备出发】", "【同行】补才艺缺口"], patch, t0)
        return _ret(sc_nm, "养成日 · 进入排班", ["【第1步】点【选择日程】", "【同步】点【直播】看全场次，再扫4头像", f"【已同步】{'/'.join(_sh(m) for m in mems) or '待建档'}|同播{max_p}人"], patch, t0)
    if not n: return _ret(sc_nm, "日程规划", ["【排班】尚未建档队员，请先打开【团队看板】建档"], patch, t0)
    dc, same = _d(run.get("day_plan_cache")), _i(_d(run.get("day_plan_cache")).get("days_left")) in (0, dl)
    c_sts = [dict(x) for x in _l(dc.get("streams")) if isinstance(x, dict) and _s(x.get("title"))] if same else []
    s_mems = [m for m in _l(dc.get("scanned_members")) if isinstance(m, str) and m.strip()] if same else []
    if cn and (sch.get("stress_cur") is not None or _i(sch.get("will")) > 0) and cn not in s_mems: s_mems.append(cn)
    for sd in (_d(r) for r in _l(sch.get("streams"))):
        if not (tt := _s(sd.get("title"))): continue
        ix = next((i for i, x in enumerate(c_sts) if _s(x.get("title")) == tt), None)
        upd = {k: v for k, v in sd.items() if v and (ix is None or not c_sts[ix].get(k) or k in ("is_hot", "fans", "pt", "reqs"))}
        c_sts.append({**sd, "from_ocr": True}) if ix is None else c_sts.__setitem__(ix, {**c_sts[ix], **upd, "from_ocr": True})
    if len(c_sts) > 3: c_sts = sorted(c_sts, key=lambda x: sum(bool(x.get(k)) for k in ("fans", "pt", "reqs", "card")), reverse=True)[:3]
    patch["day_plan_cache"], unsc = {"days_left": dl, "streams": c_sts, "scanned_members": s_mems}, [m for m in mems if m not in s_mems]
    if not c_sts:
        g1 = f"【已记】{_sh(cn)}压{sc_cur}/100|扫{sum(m in s_mems for m in mems)}/{n}人" if cn else f"【同步】已扫{sum(m in s_mems for m in mems)}/{n}人"
        return _ret(sc_nm, "日程规划 · 等看今日直播", [g1, "【👉点右侧：直播】看全部直播与火爆加成！", f"【👉扫压力】{'/'.join(_sh(x) for x in unsc)}" if unsc else "【✓ 齐】点开直播排班"], patch, t0)
    sch_ck = (sc_nm, dl, cn, sc_cur, sc_nxt, is_p, cplan, max_p, cb_n, tuple(mems), tuple(stresses), tuple(map(tuple, stats)), tuple(map(tuple, talents)),
              tuple(rates), has_nc, tuple(unsc), tuple((_s(x.get("title")), _i(x.get("fans")), _i(x.get("pt")), bool(x.get("is_hot"))) for x in c_sts),
              tuple((_s(_d(o).get("text")), bool(_d(o).get("done"))) for o in (_l(ss.get("objectives")) or _l(run.get("objectives")))))
    with _SCH_LOCK:
        if (hit := _SCH_CACHE.get(sch_ck)) is not None: return _ret(sc_nm, hit[0], list(hit[1]), patch, t0)
    streams, c_sl = _norm_sts(c_sts, db), (1 if "聚光灯" in cb_n else 2 if "区域骑士" in cb_n else 3)
    rnk = sorted(range(n), key=lambda i: (stats[i][0] + stats[i][1], -i), reverse=True)
    carry, cores, s0 = rnk[0], set(rnk[:(1 if n <= 1 else min(c_sl, max(1, n - 1)))]), sum(s[2] for s in stats)
    c0, ubk, card_all = _cells_at(s0, slots), _i(run.get("unlocked_budget_k")), _l(run.get("relay_cards")) + _l(run.get("owned_cards"))
    cc = max(c0, (max(4, slots[0][0] - 1) if slots else 4) + ubk) if ubk > 0 else c0
    hl = max(16, min(20, 4 * c_sl + max(5, sum(bool(_s(_d(c).get("name"))) for c in card_all))))
    nxt, objs = next(((lb, th) for lb, th in slots if th > s0), None), _l(ss.get("objectives")) or _l(run.get("objectives"))
    h_dn, ft, stt, trt, go = _parse_objs(objs, grades)
    cf, bss = round(float(top.get("fans_k") or 0) * 1000), max((x["common"][2] * min(n, max_p) + x["extra"][2] for x in streams), default=0)
    unr = bool(nxt and nxt[1] > s0 + (max(1, rates[2][2]) * max(1, n) + bss) * max(1, min(dl, 4)) and dl <= 3 and cc >= 14)
    phase, wc, ws, sb = _phase(cb_n, cc, s0, hl, (not h_dn) and (stt > 0 or trt > 0) and cc < hl, unr, fr)
    fm, combos = (1 << n) - 1, []
    safe_l = [m for m in range(1, fm + 1) if m.bit_count() <= max_p and all(stresses[i] + st_d <= cap for i in range(n) if m & (1 << i))] or [0]
    for lm, tm in itertools.product(safe_l, range(fm + 1)):
        dp = [stresses[i] + st_d * bool(lm & (1 << i)) + tr_dlt * bool(tm & (1 << i))
              if (lm | tm) & (1 << i) else max(0, stresses[i] - rs_d) for i in range(n)]
        if any(v >= blow or v > cap for v in dp): continue
        th = -1 if has_nc else max(range(n), key=lambda i: (dp[i], i == carry))
        ep = [max(0, x - (nt_d if has_nc else tk_d if i == th else 0)) for i, x in enumerate(dp)]
        combos.append((lm, tm, dp, ep, th, 0 if fr else min(max_p, sum(x < 80 for x in ep)),
                       0 if fr else int(ep[carry] < 70), 0 if fr else sum(x < 70 for x in ep),
                       sum(ep), max(ep), sum(x * x for x in ep)))
    combos.sort(key=lambda x: (x[5], x[6], x[1].bit_count(), x[7]), reverse=True)
    ltc = {m: tuple(sum(talents[i][j] for i in range(n) if m & (1 << i)) for j in range(4)) for m in safe_l}
    pa = _l(_d(_d(db.get("core_boxes")).get(cb_n)).get("preferred_attrs"))
    own, cdb, best, bsc, cell_c = {_s(_d(c).get("name")) for c in card_all}, _d(db.get("cards")), None, None, {}
    for st in streams:
        hm, dcn = (1.3 if st["is_hot"] else 1.0), _s(st.get("drop_card"))
        fh = int(not h_dn and ft > 0 and cf + round(st["fans"] * hm) >= ft)
        dcb = (60 if dcn in own else 45 if _s(_d(cdb.get(dcn)).get("attr")) in pa else 20) if dcn else 0
        fps = round((st["fans"] if st["from_ocr"] else st["fans"] * sf_m) * hm) + round(st["pts"] if st["from_ocr"] else st["pts"] * sp_m) + dcb * 10
        we, le, se = st["extra"]
        for lm, tm, dp, ep, th, nc, crf, src, sep, mep, sqep in combos:
            gap = [max(0, st["req"][j] - ltc[lm][j]) for j in range(4)]
            gsv, met = sum(gap), int(lm > 0 and not sum(gap))
            if bsc is not None and (met, -gsv) < bsc[:2]: continue
            hosts = [i for i in range(n) if lm & (1 << i)] if (lm and any(st["extra"])) else ([next(i for i in range(n) if lm & (1 << i))] if lm else [-1])
            tc, ai = tm.bit_count() + ((lm & tm).bit_count() if fr else 0), int(aidx >= 0 and bool((lm | tm) & (1 << aidx)))
            if bsc is not None and not go and (unr or cc >= hl) and (met, -gsv, fh, 0, nc, crf, tc, src) < bsc[:8]: continue
            for anc in hosts:
                kd, ps, sg, gh, su = _eval_tr(tm, lm, anc, n, stats, cores, carry, rates, st["common"], st["extra"], s0, slots, c0, wc, ws, sb, go, unr, cell_c)
                ex_h = (we * wc[0] + le * wc[1]) * 1.4 if anc == carry else 0.0
                hu = (ex_h + se * (wc[2] if anc in cores else ws[2]) - sum(stats[anc]) * .001) if (anc >= 0 and any(st["extra"])) else 0.0
                sc = (met, -gsv, fh + gh, sg if (not unr and cc < hl) else 0, nc, crf, tc, src, round(su * (1 + .5 * p_gr) + hu, 2), fps, -sep, -mep, -sqep, ai)
                if bsc is None or sc > bsc: bsc, best = sc, (st, lm, tm, anc, gap, met, kd, ps, dp, ep, th, nc, sg)
    if best is None: return _ret(sc_nm, "日程规划", ["【排班】全员晨压过高，请全部【休息】避免爆压禁训"], patch, t0)
    st, lm, tm, anc, gap, met, kd, ps, dp, ep, th, nc, sg = best
    lvn, hm = [_sh(mems[i]) for i in range(n) if lm & (1 << i)], (1.3 if st["is_hot"] else 1.0)
    ab = bool(st["from_ocr"] or _l(sch.get("streams")))
    af, ap = round(st["fans"] * hm if ab else st["fans"] * sf_m * hm), (st["pts"] if ab else round(st["pts"] * sp_m))
    ht, dt = "[火爆+30%粉]" if st["is_hot"] else "", f" +送【{st['drop_card']}】" if st["drop_card"] else ""
    h_t, miss = (f"主持:{_sh(mems[anc])} " if (anc >= 0 and any(st["extra"])) else ""), "、".join(f"{TALENT_KEYS[j]}{gap[j]}" for j in range(4) if gap[j])
    l1 = (f"【直播人选】(已扫{len(c_sts)}场) 开【{st['title']}】{ht} {h_t}参播:{'+'.join(lvn)} (粉+{af}/PT+{ap}/压+{st_d}){dt}" if met
          else f"【直播人选】(已扫{len(c_sts)}场) 【{st['title']}】{ht} 暂不可开 | 最接近:{'+'.join(lvn) or '无'} 还差{miss}{dt}")
    parts = [f"{_sh(mems[i])}({stresses[i]}→{dp[i]})" + (f"播+训({_TS[kd[i]]})" if (lm & (1 << i) and tm & (1 << i)) else
             "播" if lm & (1 << i) else f"训({_TS[kd[i]]})" if tm & (1 << i) else "休") for i in range(n)]
    l2 = f"【训练与排班】({'终日压榨·' if fr else ''}{phase}·余{dl}天){f' [已排:{cplan} {sc_cur}→{sc_nxt}]' if (is_p and cplan) else ''} " + " / ".join(parts)
    eve = f"晚间:夜聊全员-{nt_d}(1人-{nt_d + 10})" if has_nc else f"晚间:情绪管理→{_sh(mems[th])}-{tk_d}({dp[th]}→{ep[th]})"
    if mods.get("has_miracle_cup") and not fr: eve += " (或战【奇迹杯】+350PT/全员-10)"
    elif mods.get("has_date") and max(dp) >= 55: eve += " (若有【约会】可先-15)"
    op = [f"斐然{round(p_gr * 100)}%/火爆{round(p_hb * 100)}%"] if (p_gr > .1 or p_hb > .1) else []
    op += [f"格{c0}→{_cells_at(ps, slots)}(+{sg}格)"] if sg > 0 else ([f"余{dl}天难达{nxt[0]}格{nxt[1]}" if unr else f"距{nxt[0]}格{nxt[1]}差{nxt[1] - s0}"] if nxt else [])
    op += [x for ok, x in ((ft, f"粉标{ft}"), (go, f"{('意', '逻', '感')[go[0][0]]}≥{go[0][1]}" if go else ""), (stt, f"星{stt}★"), (trt, f"特{trt}"), (not fr, f"明日可播{nc}人")) if ok]
    lines, ti = ([l1, l2, f"【晚间/目标】{eve} | " + (" · ".join(op) if op else f"峰值{max(dp)}≤{cap}")]
                 + ([f"【同步提示】待点左下头像确认压力: {'/'.join(_sh(x) for x in unsc)}"] if unsc else [])), ("比赛日整备" if is_md else "日程规划")
    with _SCH_LOCK:
        if len(_SCH_CACHE) >= 64: _SCH_CACHE.clear()
        _SCH_CACHE[sch_ck] = (ti, tuple(lines))
    return _ret(sc_nm, ti, lines, patch, t0)
