# -*- coding: utf-8 -*-
"""VCS v1.1.3 exact training-vector, cell-hunger & multi-day schedule optimizer (pure stdlib, < 5 ms)."""

from __future__ import annotations

import itertools
import re
import time
from typing import Any

from store import TALENT_KEYS, _is_valid_member_name, compute_active_modifiers, get_stream_max_people, resolve_char_alias

_TRAIN_KINDS = ("体能训练", "策略训练", "表演训练")
_TRAIN_SHORT = ("体", "策", "表")
_DEF_RATES: tuple[tuple[int, int, int], ...] = ((50, 16, 16), (20, 39, 16), (20, 16, 40))
_DEF_STRESS = {"stream": 20, "train": 30, "rest": -30, "emotion_talk": -50, "night_chat_all": -10, "blowout": 100}
_DEF_GRADES = {
    "F": 0, "F+": 30, "E-": 60, "E": 90, "E+": 150,
    "D-": 210, "D": 240, "D+": 270, "C-": 390, "C": 450,
    "C+": 540, "B-": 630, "B": 720, "B+": 900, "A-": 1100,
    "A": 1300, "A+": 1550, "S": 1800, "S+": 2400, "SS": 3000,
}
_DEF_SLOTS: tuple[tuple[int, int], ...] = (
    (5, 20), (6, 60), (7, 120), (8, 200), (9, 270), (10, 340), (11, 410), (12, 480),
    (13, 560), (14, 680), (15, 760), (16, 840), (17, 920), (18, 1000), (19, 1080), (20, 1160),
    (21, 1280), (22, 1400), (23, 1520), (24, 1640), (25, 1800), (26, 1960),
)
_CARD_SENSE_GATES: tuple[int, ...] = (600, 1500)
_SHORT_MAP = {
    "七海Nana7mi": "七海", "雪糕cheese": "雪糕", "东爱璃Lovely": "东爱璃",
    "宣小纸不怕火": "宣小纸", "白神遥Haruka": "白神遥", "恬豆发芽了": "恬豆", "伊万酱哒油": "伊万",
}
_STAT_IDX_MAP = {"意志": 0, "逻辑": 1, "感知": 2}
_RE_FAN = re.compile(r"粉丝(?:数)?[^\d]{0,6}(\d+(?:\.\d+)?)\s*(万|k|K)?")
_RE_GRADE = re.compile(r"(\d+)?\s*名?.*?(意志|逻辑|感知).*?达到\s*([A-Fa-f][+\-−－]?)")
_RE_STAR = re.compile(r"(?:芯盒)?总?星数[^\d]{0,4}(\d+)\s*星?")
_RE_TRAIT = re.compile(r"激活\s*(\d+)\s*条?.*?特性")


def _d(v: Any) -> dict[str, Any]: return v if isinstance(v, dict) else {}
def _l(v: Any) -> list[Any]: return v if isinstance(v, list) else []
def _s(v: Any) -> str: return v.strip() if isinstance(v, str) else ""
def _short(nm: str) -> str: return _SHORT_MAP.get(nm, nm)


def _i(v: Any, default: int = 0) -> int:
    if isinstance(v, bool) or v is None:
        return default
    if isinstance(v, (int, float)):
        return int(round(v))
    if isinstance(v, str):
        m = re.search(r"-?\d+", v.replace(",", ""))
        if m:
            return int(m.group(0))
    return default


def _parse_req_need(v: Any) -> int:
    return max(0, _i(v.split("/")[-1])) if isinstance(v, str) and "/" in v else max(0, _i(v))


def _vec3(raw: Any) -> tuple[int, int, int]:
    return (_i(raw[0]), _i(raw[1]), _i(raw[2])) if isinstance(raw, (list, tuple)) and len(raw) >= 3 else (0, 0, 0)


def _load_rules(db: dict[str, Any], box_name: str = "") -> tuple[list[tuple[int, int, int]], dict[str, int], dict[str, int], list[tuple[int, int]]]:
    cr = _d(db.get("cultivation_rules"))
    tr = _d(cr.get("training_rates"))
    rates = [
        _vec3(tr[k]) if isinstance(tr.get(k), (list, tuple)) and len(tr[k]) >= 3 else _DEF_RATES[idx]
        for idx, k in enumerate(_TRAIN_KINDS)
    ]
    st = dict(_DEF_STRESS)
    for k, v in _d(cr.get("stress_rules")).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            st[k] = int(round(v))
    grades = dict(_DEF_GRADES)
    for k, v in _d(cr.get("grade_tiers")).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            grades[str(k).strip().upper().replace("−", "-").replace("－", "-")] = int(round(v))
    but = _d(cr.get("board_unlock_tables"))
    tbl_key = "cunhaojian_pve" if "村好剑" in (box_name or "") else "standard_pve"
    raw_slots = but.get(tbl_key) if isinstance(but.get(tbl_key), list) and but.get(tbl_key) else cr.get("sense_slot_thresholds")
    slots = [(_i(p[0]), _i(p[1])) for p in _l(raw_slots) if isinstance(p, (list, tuple)) and len(p) >= 2]
    slots = sorted(slots) if slots else list(_DEF_SLOTS)
    return rates, st, grades, slots


def _catalog_by_title(db: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    raw = db.get("streams")
    if isinstance(raw, list):
        for e in raw:
            if isinstance(e, dict) and _s(e.get("title")):
                out.setdefault(_s(e["title"]), []).append(e)
    elif isinstance(raw, dict):
        for t, items in raw.items():
            for e in (items if isinstance(items, list) else [items]):
                if isinstance(e, dict):
                    out.setdefault(_s(t), []).append(e)
    return out


def _normalize_streams(sch_streams: list[Any], catalog: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    norm: list[dict[str, Any]] = []
    for raw in sch_streams:
        st = _d(raw)
        title = _s(st.get("title")) or "未知直播"
        raw_reqs = _d(st.get("reqs"))
        req_vec = [_parse_req_need(raw_reqs.get(k)) for k in TALENT_KEYS]
        cands = catalog.get(title, [])
        matched = cands[0] if cands else {}
        if any(req_vec) and cands:
            for c in cands:
                creq = c.get("req")
                if isinstance(creq, list) and len(creq) == 4 and [_i(x) for x in creq] == req_vec:
                    matched = c
                    break
        if not any(req_vec) and isinstance(matched.get("req"), list) and len(matched["req"]) == 4:
            req_vec = [max(0, _i(x)) for x in matched["req"]]
        common = _vec3(st.get("common_bonus"))
        if not any(common) and matched:
            common = _vec3(matched.get("common"))
        extra = _vec3(st.get("host_bonus"))
        if not any(extra) and matched:
            extra = _vec3(matched.get("extra"))
        fans = _i(st.get("fans")) or (_i(matched.get("fans")) if matched else 0)
        pts = _i(st.get("pt") if st.get("pt") is not None else st.get("pts")) or (_i(matched.get("pts")) if matched else 0)
        drop_card = _s(st.get("card")) or (_s(matched.get("drop_card")) if matched else "")
        norm.append({
            "title": title, "req": req_vec, "fans": fans, "pts": pts,
            "common": common, "extra": extra, "drop_card": drop_card,
            "is_hot": bool(st.get("is_hot")),
            "from_ocr": bool(st.get("from_ocr")),
        })
    return norm


def _cells_at_sense(sense: int, slots: list[tuple[int, int]]) -> int:
    if not slots:
        return 4
    cur = max(4, slots[0][0] - 1)
    for cnt, th in slots:
        if sense >= th:
            cur = cnt
        else:
            break
    return cur


def _parse_objectives(objectives: list[Any], grades: dict[str, int]) -> tuple[bool, int, list[tuple[int, int, int]], int, int]:
    """Return (has_done, fan_tgt, grade_objs[(stat_idx, val, cnt)], star_tgt, trait_tgt)."""
    has_done = False
    fan_tgt = star_tgt = trait_tgt = 0
    grade_objs: list[tuple[int, int, int]] = []
    for item in objectives:
        od = _d(item)
        if od.get("done"):
            has_done = True
            continue
        txt = _s(od.get("text"))
        if not txt:
            continue
        mf = _RE_FAN.search(txt)
        if mf:
            val = float(mf.group(1)) * (10000 if mf.group(2) == "万" else (1000 if (mf.group(2) or "").lower() == "k" else 1))
            iv = int(round(val))
            fan_tgt = iv if fan_tgt == 0 else min(fan_tgt, iv)
        mg = _RE_GRADE.search(txt)
        if mg:
            si = _STAT_IDX_MAP.get(mg.group(2), 2)
            gv = grades.get(mg.group(3).upper().replace("−", "-").replace("－", "-"), 0)
            if gv > 0:
                grade_objs.append((si, gv, max(1, min(4, int(mg.group(1) or 1)))))
        ms = _RE_STAR.search(txt)
        if ms:
            iv = int(ms.group(1))
            star_tgt = iv if star_tgt == 0 else min(star_tgt, iv)
        mt = _RE_TRAIT.search(txt)
        if mt:
            iv = int(mt.group(1))
            trait_tgt = iv if trait_tgt == 0 else min(trait_tgt, iv)
    if has_done:
        return True, 0, [], 0, 0
    return False, fan_tgt, grade_objs, star_tgt, trait_tgt


def _eval_training(
    t_mask: int, l_mask: int, anchor: int, n: int, stats: list[list[int]],
    core_indices: set[int], carry_idx: int,
    rates: list[tuple[int, int, int]], common: tuple[int, int, int], extra: tuple[int, int, int],
    team_sense0: int, slots: list[tuple[int, int]], base_cells0: int,
    w_core: tuple[float, float, float], w_sup: tuple[float, float, float], slot_bonus: float,
    grade_objs: list[tuple[int, int, int]], has_done: bool, sense_unreachable: bool,
) -> tuple[list[int], int, int, int, float]:
    """Exact per-member training vector choice (supports default to 训(表), cores explore {体,策,表}).

    Returns (kind_idxs[-1/0/1/2], post_sense, slots_gained, grade_hits, weighted_stat_u).
    """
    cw, cl, cs = common
    ew, el, es = extra
    live_d: list[tuple[int, int, int]] = []
    base_s = team_sense0
    for i in range(n):
        if l_mask & (1 << i):
            dw, dl, ds = cw + (ew if i == anchor else 0), cl + (el if i == anchor else 0), cs + (es if i == anchor else 0)
            live_d.append((dw, dl, ds))
            base_s += ds
        else:
            live_d.append((0, 0, 0))

    trainers = [i for i in range(n) if t_mask & (1 << i)]
    if not trainers:
        post_c = _cells_at_sense(base_s, slots)
        slots_gained = 0 if sense_unreachable else max(0, post_c - base_cells0)
        g_hits = 0
        if not has_done and grade_objs:
            for si, gv, gc in grade_objs:
                if sum(1 for i in range(n) if stats[i][si] + live_d[i][si] >= gv) >= gc:
                    g_hits += 1
        u = 0.0
        for i in range(n):
            wc = w_core if i in core_indices else w_sup
            cm = 1.18 if i == carry_idx else 1.0
            dw, dl, ds = live_d[i]
            u += cm * (dw * wc[0] + dl * wc[1] + ds * wc[2])
        u += slots_gained * slot_bonus
        return [-1] * n, base_s, slots_gained, g_hits, u

    # Expand support choices beyond {表} only when an unmet personal 意志/逻辑 objective exists
    unmet_wl_obj = False
    if not has_done and grade_objs:
        for si, gv, gc in grade_objs:
            if si in (0, 1) and sum(1 for i in range(n) if stats[i][si] + live_d[i][si] >= gv) < gc:
                unmet_wl_obj = True
                break

    # Precompute additive contribution of each trainer under each kind k in {0,1,2}
    # And fixed live contribution of non-trainers
    fixed_u = 0.0
    for i in range(n):
        if i not in trainers:
            wc = w_core if i in core_indices else w_sup
            cm = 1.18 if i == carry_idx else 1.0
            dw, dl, ds = live_d[i]
            fixed_u += cm * (dw * wc[0] + dl * wc[1] + ds * wc[2])

    choice_lists: list[tuple[int, ...]] = []
    tr_u: list[tuple[float, float, float]] = []
    tr_ds: tuple[int, int, int] = (rates[0][2], rates[1][2], rates[2][2])
    for i in trainers:
        is_core = i in core_indices
        choice_lists.append((0, 1, 2) if (is_core or unmet_wl_obj) else (2,))
        wc = w_core if is_core else w_sup
        cm = 1.18 if i == carry_idx else 1.0
        dw0, dl0, ds0 = live_d[i]
        tr_u.append((
            cm * ((dw0 + rates[0][0]) * wc[0] + (dl0 + rates[0][1]) * wc[1] + (ds0 + rates[0][2]) * wc[2]),
            cm * ((dw0 + rates[1][0]) * wc[0] + (dl0 + rates[1][1]) * wc[1] + (ds0 + rates[1][2]) * wc[2]),
            cm * ((dw0 + rates[2][0]) * wc[0] + (dl0 + rates[2][1]) * wc[1] + (ds0 + rates[2][2]) * wc[2]),
        ))

    best_key: tuple[int, int, float, int] | None = None
    best_vec: tuple[int, ...] = ()
    best_ps = base_s
    best_sg = 0
    best_gh = 0
    best_u = fixed_u
    active_g = grade_objs if (not has_done and grade_objs) else ()
    tr_set = set(trainers)
    # Precompute non-trainer grade counts per objective
    base_g_cnt = [
        sum(1 for i in range(n) if i not in tr_set and stats[i][si] + live_d[i][si] >= gv)
        for si, gv, _ in active_g
    ]
    n_tr = len(trainers)
    # Cache cells_at_sense by sense value across this small 3^k loop
    cell_cache: dict[int, int] = {}

    for vec in itertools.product(*choice_lists):
        ps = base_s
        u = fixed_u
        for ti in range(n_tr):
            k = vec[ti]
            ps += tr_ds[k]
            u += tr_u[ti][k]
        if sense_unreachable:
            sg = 0
        else:
            pc = cell_cache.get(ps)
            if pc is None:
                pc = _cells_at_sense(ps, slots)
                cell_cache[ps] = pc
            sg = pc - base_cells0 if pc > base_cells0 else 0
        gh = 0
        if active_g:
            for oi, (si, gv, gc) in enumerate(active_g):
                cnt = base_g_cnt[oi]
                for ti in range(n_tr):
                    i = trainers[ti]
                    if stats[i][si] + live_d[i][si] + rates[vec[ti]][si] >= gv:
                        cnt += 1
                if cnt >= gc:
                    gh += 1
        tot_u = u + sg * slot_bonus
        # Prefer hitting objectives, then cell unlock in hungry phases, then weighted utility (which includes sg * slot_bonus)
        key = (gh, 1 if (sg > 0 and slot_bonus >= 50.0) else 0, round(tot_u, 3), ps)
        if best_key is None or key > best_key:
            best_key = key
            best_vec = vec
            best_ps = ps
            best_sg = sg
            best_gh = gh
            best_u = tot_u

    kinds = [-1] * n
    for ti in range(n_tr):
        kinds[trainers[ti]] = best_vec[ti]
    return kinds, best_ps, best_sg, best_gh, best_u


def solve_schedule_plan(
    screen_state: dict[str, Any], gamedata: dict[str, Any], current_run: dict[str, Any], mode: str = "auto",
) -> dict[str, Any]:
    """4-bit bitmask (L, T, anchor, h) + Day-2 lookahead cultivation planner."""
    t0 = time.perf_counter()
    ss, db, run = _d(screen_state), _d(gamedata), _d(current_run)
    scene = _s(ss.get("scene")) or "CHAR_SCHEDULE"
    sch, top_bar = _d(ss.get("schedule")), _d(ss.get("top_bar"))
    rates, sr, grades, slots = _load_rules(db, _s(run.get("core_box_name")))
    mods = compute_active_modifiers(run, db)
    # Apply active protocol/captain percentage modifiers to base training rates (when not overridden by on-screen final panel values)
    gw = max(0.2, 1.0 + float(mods.get("will_growth_pct") or 0.0))
    gl = max(0.2, 1.0 + float(mods.get("logic_growth_pct") or 0.0))
    gs = max(0.2, 1.0 + float(mods.get("sense_growth_pct") or 0.0))
    tp_map = _d(mods.get("train_pct"))
    train_all_pct = float(mods.get("train_all_pct") or 0.0)
    eff_rates: list[tuple[int, int, int]] = []
    for ki, rk in enumerate(rates):
        mult = max(0.2, 1.0 + float(tp_map.get(_TRAIN_KINDS[ki]) or 0.0) + train_all_pct)
        eff_rates.append((int(round(rk[0] * mult * gw)), int(round(rk[1] * mult * gl)), int(round(rk[2] * mult * gs))))
    rates = eff_rates
    stream_fans_mult = max(0.2, 1.0 + float(mods.get("stream_fans_pct") or 0.0))
    stream_pt_mult = max(0.2, 1.0 + float(mods.get("stream_pt_pct") or 0.0))
    # Stochastic crit probabilities from protocol/captain modifiers
    p_great = min(0.85, max(0.0, 0.10 + float(mods.get("train_great_prob") or 0.0)))
    p_hot_base = min(0.85, max(0.0, 0.10 + float(mods.get("stream_hot_prob") or 0.0)))
    great_up_mult = 1.0 + 0.50 * p_great
    stream_d = max(0, sr["stream"])
    train_d = max(5, sr["train"] + int(mods.get("train_stress_delta") or 0))
    rest_d = abs(sr["rest"])
    blowout = sr["blowout"]
    talk_d = abs(sr["emotion_talk"]) + int(mods.get("emotion_talk_bonus") or 0)
    night_d = abs(sr["night_chat_all"])

    raw_char = resolve_char_alias(_s(sch.get("character")), db)
    char_name = raw_char if _is_valid_member_name(raw_char) else ""
    is_preview = bool(sch.get("is_preview"))
    _cp_raw = sch.get("current_plans") or sch.get("current_plan")
    current_plan = " + ".join(_s(x) for x in _cp_raw if _s(x)) if isinstance(_cp_raw, list) else _s(_cp_raw)
    raw_sc = sch.get("stress_cur")
    if is_preview and raw_sc is not None:
        stress_cur = max(0, _i(raw_sc))
    elif raw_sc is None:
        stress_cur = max(0, _i(sch.get("stress_bar_est"), 0))
    else:
        stress_cur = max(0, _i(raw_sc))
    stress_next = _i(sch.get("stress_next"), stress_cur)

    days_left = _i(top_bar.get("days_left")) or _i(run.get("days_left")) or 2
    is_match_day = bool(top_bar.get("is_match_day")) or scene == "MATCH_DAY_BASE"
    final_round = days_left == 1
    overdrive = False
    day_cap = (blowout - 1) if final_round else 88

    ui_cap = _i(sch.get("stream_cap_ui"))
    calc_cap = get_stream_max_people(run, db)
    max_p = ui_cap if 1 <= ui_cap <= 4 else calc_cap
    has_night_chat = bool(mods.get("has_night_chat")) or any(
        "宏观调整" in str(p) and _i(_d(_d(run.get("protocol_details")).get(str(p))).get("level"), 10) >= 10
        for p in _l(run.get("run_protocols"))
    )

    members: list[str] = []
    for m in _l(run.get("members")):
        rm = resolve_char_alias(_s(m), db)
        if rm and _is_valid_member_name(rm) and rm not in members:
            members.append(rm)
    if char_name and char_name not in members:
        members.insert(0, char_name)
    members = members[:4]
    n = len(members)
    active_idx = members.index(char_name) if char_name in members else -1

    m_stats, m_tals, chars_db, av_tals = _d(run.get("member_stats")), _d(run.get("member_talents")), _d(db.get("characters")), _l(sch.get("avatar_talents"))
    stresses: list[int] = []
    stats: list[list[int]] = []
    talents: list[list[int]] = []
    for idx, nm in enumerate(members):
        ms = _d(m_stats.get(nm))
        bs = _d(_d(chars_db.get(nm)).get("base_stats"))
        sv = stress_cur if (idx == active_idx and sch.get("stress_cur") is not None) else _i(ms.get("stress"))
        stresses.append(max(0, min(blowout, sv)))
        # In preview state (X/100 > Y/100), panel will/logic/sense include green +Δ preview gain!
        # Prefer stored baseline from TEAM_BOARD / non-preview screen; else subtract stat_deltas if OCR provided them.
        use_panel = (idx == active_idx) and (not is_preview)
        sd_map = _d(sch.get("stat_deltas")) if idx == active_idx else {}
        def _base_stat(key: str) -> int:
            pv = _i(sch.get(key)) if idx == active_idx else 0
            if use_panel and pv > 0:
                return pv
            stored = _i(ms.get(key))
            if stored > 0:
                return stored
            dv = _i(sd_map.get(key))
            if pv > 0 and dv > 0 and pv > dv:
                return pv - dv
            return pv if pv > 0 else (_i(bs.get(key)) or 50)
        stats.append([_base_stat("will"), _base_stat("logic"), _base_stat("sense")])
        mt = _d(m_tals.get(nm)) or _d(_d(chars_db.get(nm)).get("talents"))
        if len(mt) < 4 and n >= 2 and len(av_tals) == n and isinstance(av_tals[idx], dict):
            mt = {**av_tals[idx], **mt}
        talents.append([_i(mt.get(k)) for k in TALENT_KEYS])

    run_patch: dict[str, Any] = {}
    if char_name and (sch.get("will") is not None or sch.get("stress_cur") is not None):
        mp: dict[str, int] = {}
        if not is_preview:
            mp = {k: _i(sch[k]) for k in ("will", "logic", "sense") if sch.get(k) is not None and _i(sch[k]) > 0}
        if sch.get("stress_cur") is not None:
            mp["stress"] = stress_cur
        if mp:
            run_patch["member_stats"] = {char_name: mp}
    # Panel final-value override: store scanned on-screen 3x3 training matrix
    scanned_tr = _d(sch.get("train_rates"))
    if scanned_tr:
        if char_name:
            run_patch["member_train_rates"] = {char_name: scanned_tr}
        # Also apply immediately for this evaluation
        for ki, tk in enumerate(_TRAIN_KINDS):
            vec = scanned_tr.get(tk)
            if isinstance(vec, (list, tuple)) and len(vec) >= 3:
                rates[ki] = (_i(vec[0]), _i(vec[1]), _i(vec[2]))
    else:
        mtr_all = _d(run.get("member_train_rates"))
        if char_name and isinstance(mtr_all.get(char_name), dict):
            for ki, tk in enumerate(_TRAIN_KINDS):
                vec = mtr_all[char_name].get(tk)
                if isinstance(vec, (list, tuple)) and len(vec) >= 3:
                    rates[ki] = (_i(vec[0]), _i(vec[1]), _i(vec[2]))
    cu_top = top_bar.get("card_upgrades")
    if isinstance(cu_top, dict) and _i(cu_top.get("max")) > 0:
        run_patch["card_upgrades"] = {"used": _i(cu_top.get("used")), "max": _i(cu_top.get("max"))}
    if _i(top_bar.get("days_left")) > 0:
        run_patch["days_left"] = _i(top_bar.get("days_left"))
    if _l(ss.get("objectives")):
        run_patch["objectives"] = _l(ss.get("objectives"))
    if 2 <= len(av_tals) <= 4:
        run_patch["avatar_talents"] = av_tals

    title_hdr = "比赛日整备" if is_match_day else "日程规划"
    # Dedicated Match-Day 4-step workflow guide
    if is_match_day:
        cu_eff = _d(run_patch.get("card_upgrades")) or _d(run.get("card_upgrades"))
        u_used, u_max = _i(cu_eff.get("used")), _i(cu_eff.get("max"))
        cap_nm = resolve_char_alias(_s(run.get("captain")), db)
        free_n = int(mods.get("free_high_cards") or 0)
        free_tip = f"（★{_short(cap_nm)}先领{free_n}张0PT免费高品卡！）" if free_n > 0 else ""
        upg_line = (
            f"【② 升心得】尚余 {u_max - u_used}/{u_max} 次额度（耗60~200PT·上限=商店等级），优先升主力相邻核心卡"
            if (u_max > 0 and u_used < u_max)
            else "【② 升心得】有剩余升级次数先点【心得升级】，优先升主力相邻核心卡"
        )
        md_lines = [
            f"【① 逛商店】点右侧【购买心得】{free_tip}，按推荐买能涨战力的卡，仅回收无用废卡(+30PT)",
            upg_line,
            "【③ 摆芯盒】点【芯盒】查看 6×6 彩色布局图：点顶栏 ↻ 免费重置开格，直接按图放角色和心得卡",
            "【④ 进比赛】点【前往比赛】进队列/策略页，看敌方亮牌选克制策略（进战斗前仍可继续改芯盒！）",
        ]
        return {"scene": scene, "title": "比赛日 · 四步整备指引", "lines": md_lines, "grid_lines": [],
                "core_box_meta": {}, "run_patch": run_patch, "state_patch": {}, "skip": False,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

    # Dedicated Base-Daily guide (unstarted vs ready to depart)
    if scene == "BASE_DAILY":
        bd = _d(ss.get("base_daily"))
        if bd.get("ready_depart"):
            lines_bd = [
                "【日程已排完】请点击右下角【准备出发】进入选人同行 / 晚间事件",
                "【同行提醒】优先补才艺缺口或主力高好感；带【雇佣兵】协议遇接头必拿助战位",
            ]
            return {"scene": scene, "title": "养成日 · 准备出发", "lines": lines_bd, "grid_lines": [],
                    "core_box_meta": {}, "run_patch": run_patch, "state_patch": {}, "skip": False,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
        roster_tip = (
            f"【已同步】{'/'.join(_short(m) for m in members)} | 同播上限 {max_p} 人"
            if members else "【未同步】可先点左上【团队看板】把底栏挨个点一遍建档"
        )
        lines_bd = [
            "【养成日第1步】请点击右下角【选择日程】（或点任意队员）进入排班面板",
            "【同步流程】进去后先点右侧【直播】（可下拉看全今日场次），再点左下4个头像扫一遍各自压力，VCS 自动给出直播人选与训练安排！",
            roster_tip,
        ]
        return {"scene": scene, "title": "养成日 · 进入排班", "lines": lines_bd, "grid_lines": [],
                "core_box_meta": {}, "run_patch": run_patch, "state_patch": {}, "skip": False,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

    if n == 0:
        return {"scene": scene, "title": title_hdr, "lines": ["【排班】尚未建档队员，请先打开左上【团队看板】扫一遍底栏建档"],
                "grid_lines": [], "core_box_meta": {}, "run_patch": run_patch, "state_patch": {}, "skip": False,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

    # Same-day stream & member pressure accumulation cache (day_plan_cache)
    dcache = _d(run.get("day_plan_cache"))
    c_dl = _i(dcache.get("days_left"))
    if c_dl not in (0, days_left):
        cached_streams: list[dict[str, Any]] = []
        scanned_mems: list[str] = []
    else:
        cached_streams = [dict(x) for x in _l(dcache.get("streams")) if isinstance(x, dict) and _s(x.get("title"))]
        scanned_mems = [m for m in _l(dcache.get("scanned_members")) if isinstance(m, str) and m.strip()]

    if char_name and (sch.get("stress_cur") is not None or _i(sch.get("will")) > 0) and char_name not in scanned_mems:
        scanned_mems.append(char_name)

    sch_streams = _l(sch.get("streams"))
    for raw_st in sch_streams:
        st_d = _d(raw_st)
        tt = _s(st_d.get("title"))
        if not tt:
            continue
        idx_ex = next((i for i, x in enumerate(cached_streams) if _s(x.get("title")) == tt), None)
        if idx_ex is None:
            new_st = dict(st_d)
            new_st["from_ocr"] = True
            cached_streams.append(new_st)
        else:
            merged_st = dict(cached_streams[idx_ex])
            for mk, mv in st_d.items():
                if mv and (mk not in merged_st or not merged_st[mk] or mk in ("is_hot", "fans", "pt", "reqs")):
                    merged_st[mk] = mv
            merged_st["from_ocr"] = True
            cached_streams[idx_ex] = merged_st

    # Hard cap daily cached streams to at most 3 entries (a day only ever offers 3 streams)
    if len(cached_streams) > 3:
        def _st_comp(pair: tuple[int, dict[str, Any]]) -> tuple[int, int]:
            idx_i, x = pair
            comp = int(bool(x.get("fans"))) + int(bool(x.get("pt"))) + int(bool(x.get("reqs"))) + int(bool(x.get("card")))
            return (comp, idx_i)
        keep_idxs = {i for i, _ in sorted(enumerate(cached_streams), key=_st_comp, reverse=True)[:3]}
        cached_streams = [x for i, x in enumerate(cached_streams) if i in keep_idxs]

    run_patch["day_plan_cache"] = {
        "days_left": days_left,
        "streams": cached_streams,
        "scanned_members": scanned_mems,
    }
    unscanned = [m for m in members if m not in scanned_mems]

    # CRITICAL GUARD: when today's streams have NOT been viewed yet, guide user to click 【直播】!
    if not cached_streams:
        guide_lines: list[str] = []
        if char_name:
            guide_lines.append(
                f"【已记面板】{_short(char_name)} 压力{stress_cur}/100 (意{stats[active_idx][0]}/逻{stats[active_idx][1]}/感{stats[active_idx][2]}) | 压力已扫 {len([m for m in members if m in scanned_mems])}/{n}人"
            )
        else:
            guide_lines.append(f"【压力同步】已扫 {len([m for m in members if m in scanned_mems])}/{n}人")
        guide_lines.append("【👉请点右侧：直播】先点开【直播】（若列表可下拉请滚到底），让我看完今天提供的全部直播与火爆加成！")
        if unscanned:
            guide_lines.append(f"【👉顺手扫压力】点击左下角头像切一遍待扫队员（{'/'.join(_short(x) for x in unscanned)}），齐了立即给出最优直播人选与训练安排")
        else:
            guide_lines.append("【✓ 压力已齐】点开右侧【直播】即可立即给出完整排班方案！")
        return {"scene": scene, "title": "日程规划 · 等看今日直播", "lines": guide_lines, "grid_lines": [],
                "core_box_meta": {}, "run_patch": run_patch, "state_patch": {}, "skip": False,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

    cb_name = _s(run.get("core_box_name"))
    core_slots = 1 if "聚光灯" in cb_name else (2 if "区域骑士" in cb_name else 3)
    n_core = 1 if n <= 1 else min(core_slots, max(1, n - 1))
    ranked = sorted(range(n), key=lambda i: (stats[i][0] + stats[i][1], -i), reverse=True)
    carry_idx = ranked[0]
    core_indices = set(ranked[:n_core])

    has_sense = True
    team_sense0 = sum(s[2] for s in stats)
    base_cells0 = _cells_at_sense(team_sense0, slots)
    init_cells = max(4, slots[0][0] - 1) if slots else 4
    ubk = _i(run.get("unlocked_budget_k"))
    cur_cells = max(base_cells0, init_cells + ubk) if ubk > 0 else base_cells0
    card_cnt = len([c for c in _l(run.get("relay_cards")) + _l(run.get("owned_cards")) if isinstance(c, dict) and _s(c.get("name"))])
    healthy_target = max(16, min(20, 4 * core_slots + max(5, card_cnt)))

    next_slot_pair = next(((lbl, th) for lbl, th in slots if th > team_sense0), None)
    all_gates = sorted([th for _, th in slots] + list(_CARD_SENSE_GATES))
    has_done, fan_tgt, grade_objs, star_tgt, trait_tgt = _parse_objectives(
        _l(ss.get("objectives")) or _l(run.get("objectives")), grades
    )
    cur_fans = int(round(float(top_bar.get("fans_k") or 0) * 1000))

    streams = _normalize_streams(cached_streams, _catalog_by_title(db))
    best_stream_s = max(
        (st_c["common"][2] * min(n, max_p) + st_c["extra"][2] for st_c in streams),
        default=0,
    ) if streams else 0
    max_sense_gain_per_day = max(1, rates[2][2]) * max(1, n) + best_stream_s
    horizon_days = max(1, min(days_left, 4))
    reachable_sense_max = team_sense0 + max_sense_gain_per_day * horizon_days
    sense_unreachable = bool(
        next_slot_pair and next_slot_pair[1] > reachable_sense_max and days_left <= 3 and cur_cells >= 14
    )
    need_cell_obj = (not has_done) and (star_tgt > 0 or trait_tgt > 0) and cur_cells < healthy_target

    # CoreBox preferred combat training stat: 0=体能(意志), 1=策略(逻辑), 2=表演(感知)
    if "三角进攻" in cb_name:
        core_pref_ki = 1
    elif "村好剑" in cb_name or "聚光灯" in cb_name:
        core_pref_ki = 0
    elif "区域骑士" in cb_name or "合锋破阵" in cb_name:
        core_pref_ki = 2 if cur_cells < healthy_target else 1
    else:
        core_pref_ki = -1

    # Cell-hunger weighted valuation (early opens cells fast even over +27% 体能 protocols!)
    if cur_cells < 14 or team_sense0 < 680:
        phase_lbl = "开格优先"
        w_core = (
            1.10 if core_pref_ki == 0 else 0.85,
            1.25 if core_pref_ki == 1 else 0.90,
            2.40 + (0.40 if need_cell_obj else 0.0),
        )
        w_sup = (0.70, 0.75, 2.80 + (0.40 if need_cell_obj else 0.0))
        slot_bonus = 95.0 + (35.0 if need_cell_obj else 0.0)
    elif cur_cells < 20 or team_sense0 < 1200:
        phase_lbl = "补核+开格"
        w_core = (
            1.45 if core_pref_ki == 0 else 1.00,
            1.70 if core_pref_ki == 1 else 1.00,
            1.45 if core_pref_ki == 2 else (1.00 + (0.20 if need_cell_obj else 0.0)),
        )
        w_sup = (0.75, 0.80, 2.20 + (0.25 if need_cell_obj else 0.0))
        slot_bonus = 60.0 + (20.0 if need_cell_obj else 0.0)
    elif cur_cells < 22 and team_sense0 < 1800 and not (sense_unreachable and final_round):
        phase_lbl = "补核属性"
        w_core = (
            1.50 if core_pref_ki == 0 else 1.05,
            1.75 if core_pref_ki == 1 else 1.15,
            0.80,
        )
        w_sup = (0.80, 0.85, 1.80)
        slot_bonus = 32.0
    else:
        phase_lbl = "冲刺主属性"
        w_core = (
            1.55 if core_pref_ki == 0 else 1.00,
            1.75 if core_pref_ki == 1 else 1.25,
            0.65,
        )
        w_sup = (0.90, 0.95, 1.40 if not sense_unreachable else 0.80)
        slot_bonus = 0.0 if sense_unreachable else 18.0
    full_mask = (1 << n) - 1
    safe_l = [m for m in range(1, full_mask + 1) if m.bit_count() <= max_p and all(stresses[i] + stream_d <= day_cap for i in range(n) if m & (1 << i))]
    if not safe_l:
        safe_l = [0]
    best: dict[str, Any] | None = None
    best_score: tuple[Any, ...] | None = None

    # Precompute legal (l_mask, t_mask, dp, ep, th, next_cnt, carry_rdy, sup_room, sum_ep, max_ep, sq_ep) once
    combos: list[tuple[int, int, list[int], list[int], int, int, int, int, int, int, int]] = []
    for l_mask in safe_l:
        for t_mask in range(full_mask + 1):
            dp = [0] * n
            ok = True
            for i in range(n):
                bit = 1 << i
                v = (stresses[i] + (stream_d if l_mask & bit else 0) + (train_d if t_mask & bit else 0)) if ((l_mask | t_mask) & bit) else max(0, stresses[i] - rest_d)
                if v >= blowout or v > day_cap:
                    ok = False
                    break
                dp[i] = v
            if not ok:
                continue
            if has_night_chat:
                th = -1
                ep = [x - night_d if x > night_d else 0 for x in dp]
            else:
                th = 0
                for i in range(1, n):
                    if dp[i] > dp[th] or (dp[i] == dp[th] and i == carry_idx):
                        th = i
                ep = dp[:]
                ep[th] = ep[th] - talk_d if ep[th] > talk_d else 0
            if final_round:
                nc = cr = sr_cnt = 0
            else:
                c80 = c70 = 0
                for x in ep:
                    if x < 80: c80 += 1
                    if x < 70: c70 += 1
                nc, cr, sr_cnt = (max_p if c80 > max_p else c80), (1 if ep[carry_idx] < 70 else 0), c70
            combos.append((l_mask, t_mask, dp, ep, th, nc, cr, sr_cnt, sum(ep), max(ep), sum(x * x for x in ep)))

    l_tal_cache: dict[int, tuple[int, int, int, int]] = {}
    for m in safe_l:
        l_tal_cache[m] = tuple(sum(talents[i][j] for i in range(n) if m & (1 << i)) for j in range(4))  # type: ignore[assignment]

    # Stream drop_card synergy bonus (matches CoreBox preferred attrs or upgrades relay/owned card)
    cb_name = _s(run.get("core_box_name"))
    pref_attrs = _l(_d(_d(db.get("core_boxes")).get(cb_name)).get("preferred_attrs")) if cb_name else []
    owned_names = {_s(_d(c).get("name")) for c in _l(run.get("relay_cards")) + _l(run.get("owned_cards"))}
    cards_db = _d(db.get("cards"))

    for st in streams:
        req = st["req"]
        has_extra = any(st["extra"])
        is_hot_now = bool(st.get("is_hot"))
        p_hot = 1.0 if is_hot_now else p_hot_base
        # Real game 火爆 verified in f_1084.jpg: +30% extra fans (+2898 on 9660)
        hot_floor_mult = 1.30 if is_hot_now else 1.0
        hot_exp_mult = 1.30 if is_hot_now else (1.0 + 0.30 * p_hot)
        fan_floor = int(round(st["fans"] * hot_floor_mult))
        fan_exp = int(round(st["fans"] * (hot_exp_mult if overdrive else hot_floor_mult)))
        fan_hit = 1 if (not has_done and fan_tgt > 0 and cur_fans + fan_exp >= fan_tgt) else 0
        dc = _s(st.get("drop_card"))
        dc_bonus = 0
        if dc:
            dc_attr = _s(_d(cards_db.get(dc)).get("attr"))
            if dc in owned_names:
                dc_bonus += 60
            elif dc_attr and dc_attr in pref_attrs:
                dc_bonus += 45
            else:
                dc_bonus += 20
        fp_fans = st["fans"] * hot_exp_mult if st.get("from_ocr") else st["fans"] * stream_fans_mult * hot_exp_mult
        fp_pts = st["pts"] if st.get("from_ocr") else st["pts"] * stream_pt_mult
        fp_sum = int(round(fp_fans)) + int(round(fp_pts)) + dc_bonus * 10
        w_ex, l_ex, s_ex = st["extra"]
        for l_mask, t_mask, dp, ep, th, nc, cr, sr_cnt, sum_ep, max_ep, sq_ep in combos:
            tt = l_tal_cache[l_mask]
            gap = [req[j] - tt[j] if req[j] > tt[j] else 0 for j in range(4)]
            gap_sum = gap[0] + gap[1] + gap[2] + gap[3]
            met_ok = 1 if (l_mask > 0 and gap_sum == 0) else 0
            hosts = [i for i in range(n) if l_mask & (1 << i)] if (l_mask and has_extra) else (
                [next(i for i in range(n) if l_mask & (1 << i))] if l_mask else [-1]
            )
            t_cnt = t_mask.bit_count() + ((l_mask & t_mask).bit_count() if final_round else 0)
            act_inc = 1 if (active_idx >= 0 and ((l_mask | t_mask) & (1 << active_idx))) else 0
            for anchor in hosts:
                # F8 steady: hard qualification gates use deterministic floor; F9 overdrive uses crit-optimistic rates
                eval_rates = (
                    [(int(round(r[0] * (1.0 + 0.50 * (0.55 + 0.45 * p_great)))),
                      int(round(r[1] * (1.0 + 0.50 * (0.55 + 0.45 * p_great)))),
                      int(round(r[2] * (1.0 + 0.50 * (0.55 + 0.45 * p_great))))) for r in rates]
                    if overdrive else rates
                )
                kinds, post_s, slots_gained, grade_hits, stat_u = _eval_training(
                    t_mask, l_mask, anchor, n, stats, core_indices, carry_idx, eval_rates, st["common"], st["extra"],
                    team_sense0, slots, base_cells0, w_core, w_sup, slot_bonus, grade_objs, has_done, sense_unreachable,
                )
                # Expected utility rewards 斐然 probability & guaranteed 火爆 bonus
                stat_eu = stat_u * (great_up_mult if not overdrive else 1.0)
                s_w_h = w_core[2] if (anchor >= 0 and anchor in core_indices) else w_sup[2]
                hu = ((w_ex * w_core[0] + l_ex * w_core[1]) * 1.4 if anchor == carry_idx else 0.0) + s_ex * s_w_h - sum(stats[anchor]) * 0.001 if (anchor >= 0 and has_extra) else 0.0
                hungry_slots = slots_gained if (not sense_unreachable and cur_cells < healthy_target) else 0
                sc = (met_ok, -gap_sum, fan_hit + grade_hits, hungry_slots, nc, cr, t_cnt, sr_cnt, round(stat_eu + hu, 2), fp_sum, -sum_ep, -max_ep, -sq_ep, act_inc)
                if best_score is None or sc > best_score:
                    best_score = sc
                    best = {
                        "st": st, "l": l_mask, "t": t_mask, "a": anchor, "gap": gap, "met": met_ok,
                        "kinds": kinds, "post_s": post_s, "dp": dp, "ep": ep, "th": th, "nc": nc,
                        "hot_now": is_hot_now, "fan_floor": fan_floor, "slots_gained": slots_gained,
                    }

    if best is None:
        return {"scene": scene, "title": title_hdr, "lines": ["【排班】全员晨压过高，请全部【休息】避免爆压禁训"],
                "grid_lines": [], "core_box_meta": {}, "run_patch": run_patch, "state_patch": {}, "skip": False,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

    st, l_m, t_m, anch = best["st"], best["l"], best["t"], best["a"]
    live_names = [_short(members[i]) for i in range(n) if l_m & (1 << i)]
    lines: list[str] = []
    if st["title"]:
        host_txt = f"主持:{_short(members[anch])} " if (anch >= 0 and any(st["extra"])) else ""
        drop_txt = f" +送【{st['drop_card']}】" if st.get("drop_card") else ""
        hot_tag = "[火爆+30%粉]" if best.get("hot_now") else ""
        hot_mult = 1.30 if best.get("hot_now") else 1.0
        already_buffed = bool(st.get("from_ocr")) or bool(_l(sch_streams))
        adj_fans = int(round(st["fans"] * hot_mult)) if already_buffed else int(round(st["fans"] * stream_fans_mult * hot_mult))
        adj_pts = st["pts"] if already_buffed else int(round(st["pts"] * stream_pt_mult))
        if best["met"]:
            lines.append(f"【直播人选】(已扫{len(cached_streams)}场) 开【{st['title']}】{hot_tag} {host_txt}参播:{'+'.join(live_names)} (粉+{adj_fans}/PT+{adj_pts}/压+{stream_d}){drop_txt}")
        else:
            miss = "、".join(f"{TALENT_KEYS[j]}{best['gap'][j]}" for j in range(4) if best["gap"][j] > 0)
            lines.append(f"【直播人选】(已扫{len(cached_streams)}场) 【{st['title']}】{hot_tag} 暂不可开 | 最接近: {'+'.join(live_names) or '无安全人选'}，还差 {miss}{drop_txt}")
    else:
        lines.append(f"【直播】同播上限{max_p}人 | 推荐参播: {'+'.join(live_names) if live_names else '全休控压'}")

    parts = []
    for i in range(n):
        il, it = bool(l_m & (1 << i)), bool(t_m & (1 << i))
        ts = _TRAIN_SHORT[best["kinds"][i]] if best["kinds"][i] >= 0 else "训"
        act_lbl = '播+训(' + ts + ')' if (il and it) else ('播' if il else ('训(' + ts + ')' if it else '休'))
        parts.append(f"{_short(members[i])}({stresses[i]}→{best['dp'][i]}){act_lbl}")
    prev_tag = f" [已排:{current_plan} {stress_cur}→{stress_next}]" if (is_preview and current_plan) else ""
    mode_tag = f"终日压榨·{phase_lbl}" if final_round else phase_lbl
    lines.append(f"【训练与排班】({mode_tag}·余{days_left}天){prev_tag} " + " / ".join(parts))

    eve_txt = f"晚间:夜聊全员-{night_d}(1人-{night_d + 10})" if has_night_chat else f"晚间:情绪管理→{_short(members[best['th']])}-{talk_d}({best['dp'][best['th']]}→{best['ep'][best['th']]})"
    if mods.get("has_miracle_cup") and not final_round:
        eve_txt += " (或战【奇迹杯】赢+350PT/+10.5k粉/全员-10压)"
    elif mods.get("has_date") and max(best["dp"]) >= 55:
        eve_txt += " (若有【约会】可先白嫖-15压)"
    op: list[str] = []
    if p_great > 0.10 or p_hot_base > 0.10:
        op.append(f"斐然{int(round(p_great*100))}%/火爆{int(round(p_hot_base*100))}%")
    post_cells = _cells_at_sense(best["post_s"], slots)
    if best.get("slots_gained", 0) > 0:
        op.append(f"格{base_cells0}→{post_cells}(+{best['slots_gained']}格)")
    elif has_sense and next_slot_pair:
        sl_lbl, sl_th = next_slot_pair
        if sense_unreachable:
            op.append(f"余{days_left}天难达{sl_lbl}格{sl_th}→改堆逻辑/意志")
        else:
            op.append(f"距{sl_lbl}格{sl_th}差{sl_th - team_sense0}")
    if not has_done and fan_tgt > 0:
        op.append(f"粉标{fan_tgt}")
    if not has_done and grade_objs:
        for si, gv, gc in grade_objs[:1]:
            op.append(f"{('意','逻','感')[si]}标≥{gv}")
    if not has_done and star_tgt > 0:
        op.append(f"星标{star_tgt}★")
    if not has_done and trait_tgt > 0:
        op.append(f"特性{trait_tgt}条")
    if not final_round:
        op.append(f"明日可播{best['nc']}人")
    lines.append(f"【晚间/目标】{eve_txt} | " + (" · ".join(op) if op else f"峰值{max(best['dp'])}≤{day_cap}"))
    if unscanned:
        lines.append(f"【同步提示】待点左下头像确认压力: {'/'.join(_short(x) for x in unscanned)}（直播列表未滑到底也可继续下拉）")
    if is_match_day:
        cu_eff = _d(run_patch.get("card_upgrades")) or _d(run.get("card_upgrades"))
        u_used, u_max = _i(cu_eff.get("used")), _i(cu_eff.get("max"))
        if u_max > 0 and u_used < u_max:
            lines.append(f"【心得升级】尚余 {u_max - u_used}/{u_max} 次额度(耗60~200PT·上限=商店等级)，优先升主力相邻核心卡")
        cap_nm = resolve_char_alias(_s(run.get("captain")), db)
        cap_arb = _s(_d(_d(_d(db.get("characters")).get(cap_nm)).get("captain_buff")).get("arbitrage"))
        if cap_arb and int(mods.get("free_high_cards") or 0) > 0:
            lines.append(f"【队长机制】{_short(cap_nm)}：{cap_arb}")
        else:
            lines.append("【比赛日】先清商店与升级额度，再确认芯盒与队列克制首发")

    return {"scene": scene, "title": title_hdr, "lines": lines, "grid_lines": [], "core_box_meta": {},
            "run_patch": run_patch, "state_patch": {}, "skip": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
