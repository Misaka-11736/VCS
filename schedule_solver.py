# -*- coding: utf-8 -*-
"""VCS v1.1.5 exact training-vector, cell-hunger & multi-day schedule optimizer."""
from __future__ import annotations
import itertools, re, threading, time
from typing import Any
from store import (
    TALENT_KEYS, compute_active_modifiers, evaluate_protocol_at,
    get_stream_max_people, is_valid_member_name, merge_stream_entry,
    resolve_char_alias, short_char_name,
)
_SCH_LOCK, _SCH_CACHE = threading.Lock(), {}
def clear_schedule_cache():
    with _SCH_LOCK: _SCH_CACHE.clear()
_TK, _TS, _SI = ("体能训练", "策略训练", "表演训练"), ("体", "策", "表"), {"意志": 0, "逻辑": 1, "感知": 2}
_RF, _RG = re.compile(r"粉丝(?:数)?[^\d]{0,6}(\d+(?:\.\d+)?)\s*(万|k|K)?"), re.compile(r"(\d+)?\s*名?.*?(意志|逻辑|感知).*?达到\s*([A-Fa-f][+\-−－]?)")
_RS, _RT = re.compile(r"(?:芯盒)?总?星数[^\d]{0,4}(\d+)\s*星?"), re.compile(r"激活\s*(\d+)\s*条?.*?特性")
_RMIR = re.compile(r"\+\s*(\d+)\s*PT(?:\s*/\s*\+\s*(\d+)\s*粉)?", re.I)
def _d(v): return v if isinstance(v, dict) else {}
def _l(v): return v if isinstance(v, list) else []
def _s(v): return v.strip() if isinstance(v, str) else ""
def _v3(r): return (_i(r[0]), _i(r[1]), _i(r[2])) if isinstance(r, (list, tuple)) and len(r) >= 3 else (0, 0, 0)
def _i(v: Any, d: int = 0) -> int:
    if isinstance(v, bool) or v is None: return d
    return round(v) if isinstance(v, (int, float)) else (int(m.group(0)) if (m := re.search(r"-?\d+", str(v).replace(",", ""))) else d)
_REQ_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "歌": ("歌", "sing"),
    "舞": ("舞", "dance"),
    "游": ("游", "game"),
    "杂": ("杂", "talk"),
}
def _lookup_req(raw_reqs: dict[str, Any], tk: str) -> Any:
    for alias in _REQ_KEY_ALIASES.get(tk, (tk,)):
        if alias in raw_reqs and raw_reqs[alias] is not None:
            return raw_reqs[alias]
    return None
def _req_need(val: Any) -> int:
    if isinstance(val, (list, tuple)) and val:
        return max(0, _i(val[-1]))
    if isinstance(val, str):
        return max(0, _i(val.split("/")[-1]))
    return max(0, _i(val))
def _cells_at(s: int, sl: list[tuple[int, int]]) -> int:
    return next((sl[i - 1][0] for i, (_, th) in enumerate(sl) if s < th and i > 0), max(4, sl[0][0] - 1) if (sl and s < sl[0][1]) else (sl[-1][0] if sl else 4))
def _ret(sc, ti, ls, pt, t0):
    return {"scene": sc, "title": ti, "lines": ls, "grid_lines": [], "core_box_meta": {}, "run_patch": pt,
            "state_patch": {}, "skip": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
def _eval_tr(tm, lm, anc, n, stats, cores, carry, rates_by_idx, com, ext, s0, slots, c0, wc, ws, sb, go, no_s, cc):
    ld = [tuple(com[j] + (ext[j] if i == anc else 0) for j in range(3)) if lm & (1 << i) else (0, 0, 0) for i in range(n)]
    bs, trs = s0 + sum(x[2] for x in ld), [i for i in range(n) if tm & (1 << i)]
    w_i = lambda i: wc if i in cores else ws
    c_of = lambda s: 0 if no_s else max(0, cc.setdefault(s, _cells_at(s, slots)) - c0)
    stream_u = sum((1.18 if i == carry else 1.0) * sum(ld[i][j] * w_i(i)[j] for j in range(3)) for i in range(n))
    if not trs:
        gh0 = sum(sum(stats[i][si] + ld[i][si] >= gv for i in range(n)) >= gc for si, gv, gc in go) if go else 0
        sg0 = c_of(bs)
        return [-1] * n, bs, sg0, gh0, stream_u + sg0 * sb, 0.0
    uwl = bool(go) and any(si in (0, 1) and sum(stats[i][si] + ld[i][si] >= gv for i in range(n)) < gc for si, gv, gc in go)
    ch, tset, nt = [(0, 1, 2) if (i in cores or uwl) else (2,) for i in trs], set(trs), len(trs)
    tu_delta = [
        tuple((1.18 if i == carry else 1.0) * sum(rates_by_idx[i][k][j] * w_i(i)[j] for j in range(3)) for k in range(3))
        for i in trs
    ]
    rds_by_t = [tuple(rates_by_idx[i][k][2] for k in range(3)) for i in trs]
    best = None
    bg = [sum(stats[i][si] + ld[i][si] >= gv for i in range(n) if i not in tset) for si, gv, _ in go]
    vecs = [tuple(max(c, key=lambda k: tu_delta[t][k]) for t, c in enumerate(ch))] if (not go and (no_s or sb < 50)) else itertools.product(*ch)
    for vec in vecs:
        ps = bs + sum(rds_by_t[t][vec[t]] for t in range(nt))
        tr_u = sum(tu_delta[t][vec[t]] for t in range(nt))
        sg = c_of(ps)
        gh = sum(
            bg[o] + sum(stats[trs[t]][si] + ld[trs[t]][si] + rates_by_idx[trs[t]][vec[t]][si] >= gv for t in range(nt)) >= gc
            for o, (si, gv, gc) in enumerate(go)
        ) if go else 0
        tot_u = stream_u + sg * sb + tr_u
        key = (gh, int(sg > 0 and sb >= 50.0), round(tot_u, 3), ps)
        if best is None or key > best[0]:
            best = (key, vec, ps, sg, stream_u + sg * sb, tr_u)
    kd = [best[1][trs.index(i)] if i in tset else -1 for i in range(n)]
    return kd, best[2], best[3], best[0][0], best[4], best[5]
def _norm_sts(c_sts, db):
    rst, cat = db.get("streams"), {}
    for e in (rst if isinstance(rst, list) else [x for v in _d(rst).values() for x in (v if isinstance(v, list) else [v])]):
        if isinstance(e, dict) and _s(e.get("title")):
            cat.setdefault(_s(e["title"]), []).append(e)
    out = []
    for raw in c_sts:
        st = _d(raw)
        tt = _s(st.get("title")) or "未知直播"
        raw_reqs = _d(st.get("reqs"))
        rv = [_req_need(_lookup_req(raw_reqs, k)) for k in TALENT_KEYS]
        cd = cat.get(tt, [])
        mt = next((c for c in cd if any(rv) and len(_l(c.get("req"))) == 4 and [_i(x) for x in c["req"]] == rv), cd[0] if cd else {})
        fb_fields = []
        req_known = any(rv)
        if req_known:
            req = rv
        elif len(_l(mt.get("req"))) == 4:
            req = [max(0, _i(x)) for x in mt["req"]]
            fb_fields.append("reqs")
        else:
            req = [0, 0, 0, 0]
            fb_fields.append("reqs")
        ocr_fans = _i(st.get("fans"))
        ocr_pts = _i(st.get("pt") if st.get("pt") is not None else st.get("pts"))
        fans_from_ocr = ocr_fans > 0
        pts_from_ocr = ocr_pts > 0
        if not fans_from_ocr and _i(mt.get("fans")) > 0:
            fb_fields.append("fans")
        if not pts_from_ocr and _i(mt.get("pts")) > 0:
            fb_fields.append("pts")
        com = _v3(st.get("common_bonus"))
        ext = _v3(st.get("host_bonus"))
        if not any(com) and any(_v3(mt.get("common"))):
            com = _v3(mt.get("common"))
            fb_fields.append("common")
        if not any(ext) and any(_v3(mt.get("extra"))):
            ext = _v3(mt.get("extra"))
            fb_fields.append("extra")
        card = _s(st.get("card"))
        if not card and _s(mt.get("drop_card")):
            card = _s(mt.get("drop_card"))
            fb_fields.append("card")
        rw = bool(st.get("reward_warning"))
        unmet_cnt = max(0, _i(st.get("unmet_count")))
        if rw and unmet_cnt == 0:
            unmet_cnt = 1
        out.append({
            "title": tt,
            "req": req,
            "req_known": req_known,
            "fans": ocr_fans if fans_from_ocr else _i(mt.get("fans")),
            "fans_from_ocr": fans_from_ocr,
            "pts": ocr_pts if pts_from_ocr else _i(mt.get("pts")),
            "pts_from_ocr": pts_from_ocr,
            "drop_card": card,
            "common": com,
            "extra": ext,
            "is_hot": bool(st.get("is_hot")),
            "from_ocr": bool(st.get("from_ocr")),
            "unmet_count": unmet_cnt,
            "reward_warning": rw,
            "preview_count": max(0, _i(st.get("preview_count"))),
            "used_fallback_fields": fb_fields,
        })
    return out
def _get_miracle_cup_reward(run: dict[str, Any], db: dict[str, Any]) -> tuple[int, int]:
    det = _d(_d(run.get("protocol_details")).get("奇迹杯"))
    ev = evaluate_protocol_at("奇迹杯", level=_i(det.get("level")), stars=_i(det.get("stars")), db=db)
    if not ev.get("found"):
        return 0, 0
    act = _d(ev.get("active_modifiers"))
    pt = _i(act.get("miracle_pt"))
    fans = _i(act.get("miracle_fans"))
    if pt > 0 or fans > 0:
        return pt, fans
    m = _RMIR.search(_s(ev.get("main_text")))
    if m:
        return _i(m.group(1)), _i(m.group(2))
    return 0, 0
def _find_done_obj(objs) -> str:
    for od in (_d(o) for o in objs):
        if od.get("done"):
            return _s(od.get("text")) or "已达成目标"
    return ""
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
    _sh = lambda nm: short_char_name(nm, db)
    rates_base = [(round(r[0] * (m := max(.2, 1 + float(tpm.get(_TK[i]) or 0) + tall)) * gw), round(r[1] * m * gl), round(r[2] * m * gs)) for i, r in enumerate(br)]
    sf_m, sp_m = max(.2, 1 + float(mods.get("stream_fans_pct") or 0)), max(.2, 1 + float(mods.get("stream_pt_pct") or 0))
    p_gr, p_hb = min(.85, max(0, .1 + float(mods.get("train_great_prob") or 0))), min(.85, max(0, .1 + float(mods.get("stream_hot_prob") or 0)))
    st_d, tr_dlt, rs_d, blow = max(0, sr["stream"]), max(5, sr["train"] + int(mods.get("train_stress_delta") or 0)), abs(sr["rest"]), sr["blowout"]
    tk_d, nt_d = abs(sr["emotion_talk"]) + int(mods.get("emotion_talk_bonus") or 0), abs(sr["night_chat_all"])
    lucky_extra = max(0, int(mods.get("night_chat_lucky_extra") or 10))
    date_heal = max(0, int(mods.get("date_stress_heal") or 15))
    mir_pt, mir_fans = _get_miracle_cup_reward(run, db)
    cn = rc if is_valid_member_name(rc := resolve_char_alias(_s(sch.get("character")), db), db) else ""
    is_p, cp_r = bool(sch.get("is_preview")), sch.get("current_plans") or sch.get("current_plan")
    cplan = " + ".join(_s(x) for x in cp_r if _s(x)) if isinstance(cp_r, list) else _s(cp_r)
    sc_cur = max(0, _i(sch["stress_cur"]) if sch.get("stress_cur") is not None else _i(sch.get("stress_bar_est")))
    sc_nxt, dl = _i(sch.get("stress_next"), sc_cur), _i(top.get("days_left")) or _i(run.get("days_left")) or 2
    top_date = _s(top.get("date"))
    is_md, fr, cap = (bool(top.get("is_match_day")) or sc_nm == "MATCH_DAY_BASE"), dl == 1, (blow - 1 if dl == 1 else 88)
    max_p, has_nc = get_stream_max_people(run, db, ui_cap=_i(sch.get("stream_cap_ui"))), bool(mods.get("has_night_chat")) or any(
        "宏观调整" in str(p) and _i(_d(_d(run.get("protocol_details")).get(str(p))).get("level"), 0) >= 10 for p in _l(run.get("run_protocols")))
    mems = list(dict.fromkeys(([cn] if cn else []) + [
        rm for m in _l(run.get("members")) if (rm := resolve_char_alias(_s(m), db)) and is_valid_member_name(rm, db)]))[:4]
    n, aidx, m_st, m_tl = len(mems), (mems.index(cn) if cn in mems else -1), _d(run.get("member_stats")), _d(run.get("member_talents"))
    cdb, avt, stresses, stats, talents, unsc_stats = _d(db.get("characters")), _l(sch.get("avatar_talents")), [], [], [], []
    for ix, nm in enumerate(mems):
        ms, bs, sdm = _d(m_st.get(nm)), _d(_d(cdb.get(nm)).get("base_stats")), (_d(sch.get("stat_deltas")) if ix == aidx else {})
        stresses.append(max(0, min(blow, sc_cur if (ix == aidx and sch.get("stress_cur") is not None) else _i(ms.get("stress")))))
        row_s = []
        used_fb = False
        for k in ("will", "logic", "sense"):
            sv_raw = sch.get(k) if ix == aidx else None
            sv = _i(sv_raw) if sv_raw is not None else 0
            mv = _i(ms.get(k))
            dv = _i(sdm.get(k))
            if ix == aidx and not is_p and sv > 0:
                row_s.append(sv)
            elif mv > 0:
                row_s.append(mv)
            elif ix == aidx and sv > dv > 0:
                row_s.append(sv - dv)
            elif ix == aidx and sv > 0:
                row_s.append(sv)
            else:
                row_s.append(_i(bs.get(k)) or 50)
                used_fb = True
        if used_fb:
            unsc_stats.append(nm)
        stats.append(row_s)
        mt = _d(m_tl.get(nm)) or _d(_d(cdb.get(nm)).get("talents"))
        if len(mt) < 4 and n >= 2 and len(avt) == n and isinstance(avt[ix], dict): mt = {**avt[ix], **mt}
        talents.append([_i(mt.get(k)) for k in TALENT_KEYS])
    patch: dict[str, Any] = {}
    if cn and (any(sch.get(k) is not None for k in ("will", "logic", "sense")) or sch.get("stress_cur") is not None):
        mp = {} if is_p else {k: _i(sch[k]) for k in ("will", "logic", "sense") if sch.get(k) is not None and _i(sch[k]) > 0}
        if sch.get("stress_cur") is not None: mp["stress"] = sc_cur
        if mp: patch["member_stats"] = {cn: mp}
    sc_tr_cur = _d(sch.get("train_rates"))
    if sc_tr_cur and cn:
        patch["member_train_rates"] = {cn: sc_tr_cur}
    mtr_all = _d(run.get("member_train_rates"))
    rates_by_idx = []
    for ix, nm in enumerate(mems):
        m_tr = sc_tr_cur if (ix == aidx and sc_tr_cur) else _d(mtr_all.get(nm))
        rates_by_idx.append(tuple(_v3(m_tr[tk]) if len(_l(m_tr.get(tk))) >= 3 else rates_base[ki] for ki, tk in enumerate(_TK)))
    if _i((cut := _d(top.get("card_upgrades"))).get("max")) > 0: patch["card_upgrades"] = {"used": _i(cut.get("used")), "max": _i(cut.get("max"))}
    if _i(top.get("days_left")) > 0: patch["days_left"] = _i(top.get("days_left"))
    if _l(ss.get("objectives")): patch["objectives"] = _l(ss["objectives"])
    if 2 <= len(avt) <= 4: patch["avatar_talents"] = avt
    if is_md:
        cu, fn = (_d(patch.get("card_upgrades")) or _d(run.get("card_upgrades"))), int(mods.get("free_high_cards") or 0)
        uu, um, ft = _i(cu.get("used")), _i(cu.get("max")), (f"（★{_sh(resolve_char_alias(_s(run.get('captain')), db))}先领{fn}张0PT免费卡！）" if fn else "")
        ul = f"【② 升心得】尚余{um - uu}/{um}次(60~200PT·上限=商店等级)" if 0 <= uu < um else "【② 升心得】优先升主力相邻核心卡"
        return _ret(sc_nm, "比赛日 · 四步整备指引", [f"【① 逛商店】点【购买心得】{ft}，仅回收废卡(+30PT)", ul, "【③ 摆芯盒】↻重置开格，按图摆角色与卡", "【④ 进比赛】看敌首发选克制"], patch, t0)
    if sc_nm == "BASE_DAILY":
        if _d(ss.get("base_daily")).get("ready_depart"): return _ret(sc_nm, "养成日 · 准备出发", ["【日程已排完】点【准备出发】", "【同行】补才艺缺口"], patch, t0)
        return _ret(sc_nm, "养成日 · 进入排班", ["【第1步】点【选择日程】", "【同步】点【直播】看全场次，再扫4头像", f"【已同步】{'/'.join(_sh(m) for m in mems) or '待建档'}|同播{max_p}人"], patch, t0)
    if not n: return _ret(sc_nm, "日程规划", ["【排班】尚未建档队员，请先打开【团队看板】建档"], patch, t0)
    dc = _d(run.get("day_plan_cache"))
    old_date = _s(dc.get("date"))
    same_date = (not old_date or not top_date or old_date == top_date)
    same = (_i(dc.get("days_left")) in (0, dl)) and same_date
    c_sts = [dict(x) for x in _l(dc.get("streams")) if isinstance(x, dict) and _s(x.get("title"))] if same else []
    s_mems = [m for m in _l(dc.get("scanned_members")) if isinstance(m, str) and m.strip()] if same else []
    if cn and (sch.get("stress_cur") is not None or _i(sch.get("will")) > 0) and cn not in s_mems: s_mems.append(cn)
    for sd in (_d(r) for r in _l(sch.get("streams"))):
        if not (tt := _s(sd.get("title"))): continue
        ix = next((i for i, x in enumerate(c_sts) if _s(x.get("title")) == tt), None)
        merged_st = merge_stream_entry(c_sts[ix] if ix is not None else None, {**sd, "from_ocr": True})
        if ix is None:
            c_sts.append(merged_st)
        else:
            c_sts[ix] = merged_st
    if len(c_sts) > 3: c_sts = sorted(c_sts, key=lambda x: sum(bool(x.get(k)) for k in ("fans", "pt", "reqs", "card")), reverse=True)[:3]
    patch["day_plan_cache"] = {
        "days_left": dl,
        "date": (top_date or old_date) if same else top_date,
        "streams": c_sts,
        "scanned_members": s_mems,
    }
    unsc = [m for m in mems if m not in s_mems]
    if not c_sts:
        g1 = f"【已记】{_sh(cn)}压{sc_cur}/100|扫{sum(m in s_mems for m in mems)}/{n}人" if cn else f"【同步】已扫{sum(m in s_mems for m in mems)}/{n}人"
        return _ret(sc_nm, "日程规划 · 等看今日直播", [g1, "【👉点右侧：直播】看全部直播与火爆加成！", f"【👉扫压力】{'/'.join(_sh(x) for x in unsc)}" if unsc else "【✓ 齐】点开直播排班"], patch, t0)
    ubk = _i(run.get("unlocked_budget_k"))
    card_all = _l(run.get("relay_cards")) + _l(run.get("owned_cards"))
    own = {_s(_d(c).get("name")) for c in card_all}
    objs = _l(ss.get("objectives")) or _l(run.get("objectives"))
    fans_k_r = round(float(top.get("fans_k") or 0), 1)
    st_ck = tuple(
        (
            _s(x.get("title")), _i(x.get("fans")), _i(x.get("pt") if x.get("pt") is not None else x.get("pts")),
            bool(x.get("is_hot")), _s(x.get("card")),
            tuple((k, _req_need(_lookup_req(_d(x.get("reqs")), k))) for k in TALENT_KEYS),
            _v3(x.get("common_bonus")), _v3(x.get("host_bonus")),
            max(0, _i(x.get("unmet_count"))), bool(x.get("reward_warning")), max(0, _i(x.get("preview_count"))),
        )
        for x in c_sts
    )
    mods_ck = (
        has_nc, bool(mods.get("has_miracle_cup")), bool(mods.get("has_date")),
        lucky_extra, date_heal, mir_pt, mir_fans,
        round(p_gr, 4), round(p_hb, 4), tk_d, nt_d, tr_dlt, st_d, round(sf_m, 4), round(sp_m, 4),
    )
    sch_ck = (
        sc_nm, dl, top_date, cn, sc_cur, sc_nxt, is_p, cplan, max_p, cb_n, fans_k_r, ubk,
        tuple(mems), tuple(stresses), tuple(map(tuple, stats)), tuple(map(tuple, talents)),
        tuple(rates_by_idx), mods_ck, tuple(unsc), tuple(unsc_stats), tuple(sorted(own)), st_ck,
        tuple((_s(_d(o).get("text")), bool(_d(o).get("done"))) for o in objs),
    )
    with _SCH_LOCK:
        if (hit := _SCH_CACHE.get(sch_ck)) is not None: return _ret(sc_nm, hit[0], list(hit[1]), patch, t0)
    streams, c_sl = _norm_sts(c_sts, db), (1 if "聚光灯" in cb_n else 2 if "区域骑士" in cb_n else 3)
    rnk = sorted(range(n), key=lambda i: (stats[i][0] + stats[i][1], -i), reverse=True)
    carry, cores, s0 = rnk[0], set(rnk[:(1 if n <= 1 else min(c_sl, max(1, n - 1)))]), sum(s[2] for s in stats)
    c0 = _cells_at(s0, slots)
    cc = max(c0, (max(4, slots[0][0] - 1) if slots else 4) + ubk) if ubk > 0 else c0
    hl = max(16, min(20, 4 * c_sl + max(5, sum(bool(_s(_d(c).get("name"))) for c in card_all))))
    nxt = next(((lb, th) for lb, th in slots if th > s0), None)
    h_dn, ft, stt, trt, go = _parse_objs(objs, grades)
    done_txt = _find_done_obj(objs) if h_dn else ""
    cf, bss = round(float(top.get("fans_k") or 0) * 1000), max((x["common"][2] * min(n, max_p) + x["extra"][2] for x in streams), default=0)
    max_sense_r = max((max(r[2] for r in rb) for rb in rates_by_idx), default=1)
    unr = bool(nxt and nxt[1] > s0 + (max(1, max_sense_r) * max(1, n) + bss) * max(1, min(dl, 4)) and dl <= 3 and cc >= 14)
    phase, wc, ws, sb = _phase(cb_n, cc, s0, hl, (not h_dn) and (stt > 0 or trt > 0) and cc < hl, unr, fr)
    fm = (1 << n) - 1
    safe_l_nz = [m for m in range(1, fm + 1) if m.bit_count() <= max_p and all(stresses[i] + st_d <= cap for i in range(n) if m & (1 << i))]
    all_high_stress = not safe_l_nz
    safe_l = safe_l_nz or [0]
    combos = []
    for lm, tm in itertools.product(safe_l, range(fm + 1)):
        dp = [stresses[i] + st_d * bool(lm & (1 << i)) + tr_dlt * bool(tm & (1 << i))
              if (lm | tm) & (1 << i) else max(0, stresses[i] - rs_d) for i in range(n)]
        if any(v >= blow or v > cap for v in dp): continue
        th = max(range(n), key=lambda i: (dp[i], i == carry))
        if has_nc:
            ep = [max(0, x - nt_d - (lucky_extra if i == th else 0)) for i, x in enumerate(dp)]
        else:
            ep = [max(0, x - (tk_d if i == th else 0)) for i, x in enumerate(dp)]
        combos.append((lm, tm, dp, ep, th, 0 if fr else min(max_p, sum(x < 80 for x in ep)),
                       0 if fr else int(ep[carry] < 70), 0 if fr else sum(x < 70 for x in ep),
                       sum(ep), max(ep), sum(x * x for x in ep)))
    combos.sort(key=lambda x: (x[5], x[6], x[1].bit_count(), x[7]), reverse=True)
    ltc = {m: tuple(sum(talents[i][j] for i in range(n) if m & (1 << i)) for j in range(4)) for m in safe_l}
    pa = _l(_d(_d(db.get("core_boxes")).get(cb_n)).get("preferred_attrs"))
    cdb, best, bsc, cell_c = _d(db.get("cards")), None, None, {}
    no_live_combos = [c for c in combos if c[0] == 0]
    best_unmet_info = None
    best_unmet_key = None
    for st in streams:
        hm, dcn = (1.3 if st["is_hot"] else 1.0), _s(st.get("drop_card"))
        sf_val = st["fans"] if st["fans_from_ocr"] else st["fans"] * sf_m
        sp_val = st["pts"] if st["pts_from_ocr"] else st["pts"] * sp_m
        fh = int(not h_dn and ft > 0 and cf + round(sf_val * hm) >= ft)
        dcb = (60 if dcn in own else 45 if _s(_d(cdb.get(dcn)).get("attr")) in pa else 20) if dcn else 0
        fps = round(sf_val * hm) + round(sp_val) + dcb * 10
        forced_unmet = (st["unmet_count"] > 0 or st["reward_warning"])
        if not all_high_stress:
            for lm in safe_l_nz:
                gap = [max(0, st["req"][j] - ltc[lm][j]) for j in range(4)]
                gsv = sum(gap)
                can_run = (lm > 0 and gsv == 0 and not forced_unmet)
                if not can_run:
                    ukey = (-gsv, -int(forced_unmet), fps)
                    if best_unmet_key is None or ukey > best_unmet_key:
                        best_unmet_key = ukey
                        best_unmet_info = (st, lm, gap)
        for lm, tm, dp, ep, th, nc, crf, src, sep, mep, sqep in combos:
            if lm > 0:
                gap = [max(0, st["req"][j] - ltc[lm][j]) for j in range(4)]
                gsv = sum(gap)
                met = int(gsv == 0 and not forced_unmet)
                if not met:
                    continue
            else:
                gap = [max(0, st["req"][j]) for j in range(4)]
                gsv = sum(gap)
                met = 0
            if bsc is not None and (met, -gsv) < bsc[:2]: continue
            hosts = [i for i in range(n) if lm & (1 << i)] if (lm and any(st["extra"])) else ([next(i for i in range(n) if lm & (1 << i))] if lm else [-1])
            tc, ai = tm.bit_count() + ((lm & tm).bit_count() if fr else 0), int(aidx >= 0 and bool((lm | tm) & (1 << aidx)))
            if bsc is not None and not go and (unr or cc >= hl) and (met, -gsv, fh, 0, nc, crf, tc, src) < bsc[:8]: continue
            for anc in hosts:
                kd, ps, sg, gh, base_u, tr_u = _eval_tr(tm, lm, anc, n, stats, cores, carry, rates_by_idx, st["common"], st["extra"], s0, slots, c0, wc, ws, sb, go, unr, cell_c)
                hu = (-sum(stats[anc]) * 0.001) if (anc >= 0 and any(st["extra"])) else 0.0
                util = round(base_u + tr_u * (1.0 + 0.5 * p_gr) + hu, 2)
                sc = (met, -gsv, fh + gh, sg if (not unr and cc < hl) else 0, nc, crf, tc, src, util, fps, -sep, -mep, -sqep, ai)
                if bsc is None or sc > bsc:
                    bsc, best = sc, (st, lm, tm, anc, gap, met, kd, ps, dp, ep, th, nc, sg)
    if best is None:
        if not no_live_combos:
            for tm in range(fm + 1):
                dp = [stresses[i] + tr_dlt if (tm & (1 << i)) else max(0, stresses[i] - rs_d) for i in range(n)]
                if any(v >= blow or v > cap for v in dp):
                    continue
                th = max(range(n), key=lambda i: (dp[i], i == carry))
                if has_nc:
                    ep = [max(0, x - nt_d - (lucky_extra if i == th else 0)) for i, x in enumerate(dp)]
                else:
                    ep = [max(0, x - (tk_d if i == th else 0)) for i, x in enumerate(dp)]
                no_live_combos.append((
                    0, tm, dp, ep, th,
                    0 if fr else min(max_p, sum(x < 80 for x in ep)),
                    0 if fr else int(ep[carry] < 70),
                    0 if fr else sum(x < 70 for x in ep),
                    sum(ep), max(ep), sum(x * x for x in ep),
                ))
        if not no_live_combos:
            return _ret(sc_nm, "日程规划", ["【排班】全员晨压过高，请全部【休息】避免爆压停训"], patch, t0)
        st0 = best_unmet_info[0] if best_unmet_info else streams[0]
        gap0 = best_unmet_info[2] if best_unmet_info else list(st0["req"])
        for lm, tm, dp, ep, th, nc, crf, src, sep, mep, sqep in no_live_combos:
            kd, ps, sg, gh, base_u, tr_u = _eval_tr(tm, 0, -1, n, stats, cores, carry, rates_by_idx, (0, 0, 0), (0, 0, 0), s0, slots, c0, wc, ws, sb, go, unr, cell_c)
            util = round(base_u + tr_u * (1.0 + 0.5 * p_gr), 2)
            sc = (0, 0, gh, sg if (not unr and cc < hl) else 0, nc, crf, tm.bit_count(), src, util, 0, -sep, -mep, -sqep, 0)
            if bsc is None or sc > bsc:
                bsc, best = sc, (st0, 0, tm, -1, gap0, 0, kd, ps, dp, ep, th, nc, sg)
    st, lm, tm, anc, gap, met, kd, ps, dp, ep, th, nc, sg = best
    unmet_lm = best_unmet_info[1] if (not met and best_unmet_info is not None) else 0
    if not met and best_unmet_info is not None:
        st, unmet_lm, gap = best_unmet_info
    lvn = [_sh(mems[i]) for i in range(n) if lm & (1 << i)]
    hm = 1.3 if st["is_hot"] else 1.0
    af = round((st["fans"] if st["fans_from_ocr"] else st["fans"] * sf_m) * hm)
    ap = st["pts"] if st["pts_from_ocr"] else round(st["pts"] * sp_m)
    ht = "[火爆+30%粉]" if st["is_hot"] else ""
    dt = f" +送【{st['drop_card']}】" if st["drop_card"] else ""
    prev_tag = f"(按{st['preview_count']}人预览)" if st.get("preview_count", 0) > 0 else ""
    req_tag = " [要求待识别]" if (st.get("from_ocr") and "reqs" in st.get("used_fallback_fields", ()) and not st.get("req_known")) else ""
    if met:
        if anc >= 0 and any(st["extra"]):
            co = [_sh(mems[i]) for i in range(n) if (lm & (1 << i)) and i != anc]
            cast_s = f"主持:{_sh(mems[anc])} + 协播:{'、'.join(co)} (共{len(co) + 1}/{max_p}人)" if co else f"主持:{_sh(mems[anc])} (单人)"
        else:
            cast_s = f"参播:{'、'.join(lvn)} (共{len(lvn)}/{max_p}人)"
        l1 = f"【直播人选】(已扫{len(c_sts)}场) 开【{st['title']}】{ht}{req_tag} {cast_s} (粉+{af}/PT+{ap}/压+{st_d}){prev_tag}{dt}"
    elif all_high_stress:
        l1 = f"【直播人选】全员压力过高(≥{max(0, cap - st_d + 1)})，今日禁播避免爆压"
    else:
        unmet_names = [_sh(mems[i]) for i in range(n) if unmet_lm & (1 << i)]
        miss = "、".join(f"{TALENT_KEYS[j]}{gap[j]}" for j in range(4) if gap[j])
        if st.get("reward_warning") and not miss:
            gap_tip = "游戏提示无法获得奖励"
        elif miss:
            gap_tip = f"若补齐{miss}可开"
        else:
            gap_tip = "当前条件未满足"
        l1 = f"【直播人选】(已扫{len(c_sts)}场) 【{st['title']}】{ht}{req_tag} 暂不可开 | {gap_tip}（最接近:{'+'.join(unmet_names) or '无'}）{dt}"
    parts = []
    for i in range(n):
        act_lbl = (
            f"播+训({_TS[kd[i]]})" if (lm & (1 << i) and tm & (1 << i))
            else "播" if lm & (1 << i)
            else f"训({_TS[kd[i]]})" if tm & (1 << i)
            else "休"
        )
        if mems[i] in unsc:
            s_lbl = f"?按0估→{dp[i]}*" if stresses[i] == 0 else f"{stresses[i]}*→{dp[i]}"
        else:
            s_lbl = f"{stresses[i]}→{dp[i]}"
        parts.append(f"{_sh(mems[i])}({s_lbl}){act_lbl}")
    l2 = f"【训练与排班】({'决战前夕·' if fr else ''}{phase}·余{dl}天){f' [已排:{cplan} {sc_cur}→{sc_nxt}]' if (is_p and cplan) else ''} " + " / ".join(parts)
    eve = f"晚间:夜聊全员-{nt_d}(1人-{nt_d + lucky_extra})" if has_nc else f"晚间:情绪管理→{_sh(mems[th])}-{tk_d}({dp[th]}→{ep[th]})"
    if mods.get("has_miracle_cup") and not fr:
        if mir_pt > 0 and mir_fans > 0:
            eve += f" (或战【奇迹杯】+{mir_pt}PT/+{mir_fans}粉/全员-10)"
        elif mir_pt > 0:
            eve += f" (或战【奇迹杯】+{mir_pt}PT/全员-10)"
        else:
            eve += " (或战【奇迹杯】/全员-10)"
    if mods.get("has_date") and max(dp) >= 55:
        eve += f" (若有【约会】可先-{date_heal})"
    op = [f"斐然{round(p_gr * 100)}%/火爆{round(p_hb * 100)}%"] if (p_gr > .1 or p_hb > .1) else []
    if done_txt:
        op.append(f"已完成【{done_txt}】目标，其余可不做")
    op += [f"开格{c0}→{_cells_at(ps, slots)}(+{sg}格)"] if sg > 0 else ([f"余{dl}天难达{nxt[0]}格{nxt[1]}" if unr else f"距{nxt[0]}格{nxt[1]}差{nxt[1] - s0}"] if nxt else [])
    op += [x for ok, x in ((ft, f"粉丝目标{ft}"), (go, f"{('意', '逻', '感')[go[0][0]]}≥{go[0][1]}" if go else ""), (stt, f"星数目标{stt}★"), (trt, f"特性目标{trt}"), (not fr, f"明日可播{nc}人")) if ok]
    lines = [l1, l2, f"【晚间/目标】{eve} | " + (" · ".join(op) if op else f"峰值{max(dp)}≤{cap}")]
    if 0 < n < max_p and not _d(run.get("onboarding")).get("team"):
        lines.append(f"【建档提示】当前仅识{n}名队员（画面同播上限{max_p}人），点左上【☰→团队看板】1秒扫齐4人阵容！")
    if unsc:
        lines.append(f"【同步提示】待点左下头像确认压力: {'/'.join(_sh(x) for x in unsc)}")
    if unsc_stats:
        lines.append(f"【同步提示】待扫面板(当前按基础值估): {'/'.join(_sh(x) for x in unsc_stats)}")
    ti = "比赛日整备" if is_md else "日程规划"
    with _SCH_LOCK:
        if len(_SCH_CACHE) >= 64: _SCH_CACHE.clear()
        _SCH_CACHE[sch_ck] = (ti, tuple(lines))
    return _ret(sc_nm, ti, lines, patch, t0)
