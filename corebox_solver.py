# -*- coding: utf-8 -*-
"""VCS data-driven 6x6 Core Box solver (uint64 masks + deterministic multi-start QAP)."""
from __future__ import annotations

import itertools
import json
import random
import threading
import time
from collections import OrderedDict
from functools import reduce
from pathlib import Path
from typing import Any

W, H, N, _FULL = 6, 6, 36, (1 << 36) - 1
_ATTRS = ("破招", "格挡", "会心", "闪避")
_QDEF = {
    "绿": (60, 15, False),
    "蓝": (120, 20, True),
    "紫": (240, 25, True),
    "金": (360, 30, True),
    "SSR": (360, 30, True),
}
_MKEYS = (
    "攻击%", "抗压%", "驻场加成%", "连携加成%", "抗压穿透%",
    "同接减伤%", "积极%", "协同%", "治疗效果%",
)
_ADJ = [
    sum(
        1 << (r * 6 + c + d)
        for d, ok in ((-6, r > 0), (6, r < 5), (-1, c > 0), (1, c < 5))
        if ok
    )
    for r in range(6)
    for c in range(6)
]
_NBR8 = [
    sum(
        1 << ((r + dr) * 6 + c + dc)
        for dr in (-1, 0, 1)
        for dc in (-1, 0, 1)
        if (dr or dc) and 0 <= r + dr < 6 and 0 <= c + dc < 6
    )
    for r in range(6)
    for c in range(6)
]
_ROW = [sum(1 << (r * 6 + c) for c in range(6)) for r in range(6)]
_COL = [sum(1 << (r * 6 + c) for r in range(6)) for c in range(6)]
_BLOCKS = [
    (
        r,
        c,
        sum(1 << x for x in cs),
        reduce(int.__or__, (_ADJ[x] for x in cs), 0) & ~sum(1 << x for x in cs),
        cs,
    )
    for r in range(5)
    for c in range(5)
    for cs in ((r * 6 + c, r * 6 + c + 1, r * 6 + c + 6, r * 6 + c + 7),)
]

_ROW_AURA_IDS = {93201, 93303, 94302}
_COL_AURA_IDS = {93301, 93403, 93103}
_NBR_AURA_IDS = {93302, 94301, 94401}
_LONER_IDS = {92201, 92202, 92203, 93204, 93104}

_LOCK = threading.Lock()
_CACHE: OrderedDict[Any, dict[str, Any]] = OrderedDict()
_GD_REV = 0

_GD: dict[str, Any] = {}
_CBP: dict[str, Any] = {}
_BS: dict[str, Any] = {}
_PRESETS: dict[str, Any] = {}
_RULES: dict[str, Any] = {}
_CORNERS: set[int] = set()
_TAG: dict[str, int] = {}
_SW3: tuple[float, ...] = (1.0, 0.95, 0.85)
_SW1: tuple[float, ...] = (1.0,)
_STAR_RULES: dict[int, list[dict[str, Any]]] = {}
_SMETA: dict[str, dict[str, Any]] = {}
_BS_CHARS: dict[str, dict[str, Any]] = {}
_NO_DG: set[str] = set()
_NEED_BK: set[int] = set()
_NEED_DG: set[int] = set()


def _apply_gamedata_unlocked(gd: dict[str, Any]) -> None:
    global _GD, _CBP, _BS, _PRESETS, _RULES, _CORNERS
    global _TAG, _SW3, _SW1, _STAR_RULES, _SMETA, _BS_CHARS
    global _NO_DG, _NEED_BK, _NEED_DG, _GD_REV
    _GD = gd if isinstance(gd, dict) else {}
    _CBP = _GD.get("core_box_presets") if isinstance(_GD.get("core_box_presets"), dict) else {}
    _BS = _GD.get("battle_styles") if isinstance(_GD.get("battle_styles"), dict) else {}
    _PRESETS = _CBP.get("presets") if isinstance(_CBP.get("presets"), dict) else {}
    _RULES = _CBP.get("box_rules") if isinstance(_CBP.get("box_rules"), dict) else {}
    _CORNERS = {
        (int(c) // 6) * 5 + (int(c) % 6)
        for c in (_CBP.get("corner_top_left_cells") or ())
        if 0 <= int(c) // 6 < 5 and 0 <= int(c) % 6 < 5
    }
    _TAG = dict(_CBP.get("tag_by_attr") or {})
    _SW3 = tuple(_CBP.get("slot_weights_3") or (1.0, 0.95, 0.85))
    _SW1 = tuple(_CBP.get("slot_weights_1") or (1.0,))
    raw_sr = _GD.get("card_star_rules") if isinstance(_GD.get("card_star_rules"), dict) else {}
    _STAR_RULES = {int(k): v for k, v in raw_sr.items() if str(k).isdigit()}
    _SMETA = dict(_BS.get("style_meta") or {})
    _BS_CHARS = dict(_BS.get("characters") or {})
    _NO_DG = set(_BS.get("no_dodge_chars") or ())
    _NEED_BK = set(_BS.get("needs_backup_ids") or ())
    _NEED_DG = set(_BS.get("needs_dodge_ids") or ())
    _GD_REV += 1
    _CACHE.clear()


def reload_corebox_gamedata(gd: dict[str, Any] | None = None) -> None:
    """Reload module-level core box rules from a dict or gamedata.json on disk."""
    if gd is None:
        gd_path = Path(__file__).resolve().with_name("gamedata.json")
        gd = json.loads(gd_path.read_text("utf-8"))
    with _LOCK:
        _apply_gamedata_unlocked(gd)


def clear_corebox_cache() -> None:
    with _LOCK:
        _CACHE.clear()


reload_corebox_gamedata()


def _bits(m: int) -> list[int]:
    return [i for i in range(36) if m & (1 << i)]


def _expand(m: int) -> int:
    return reduce(lambda a, i: a | _ADJ[i], _bits(m), 0)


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
    if len(cs) <= 1:
        return 0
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
        if hit < 0:
            return -1
        while hit in par:
            cur, hit = cur | (1 << hit), par[hit]
        mc |= cm
    return cur & ~(base | u)


def _get_presets_dict(db: dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(db, dict):
        cbp = db.get("core_box_presets")
        if isinstance(cbp, dict) and isinstance(cbp.get("presets"), dict) and cbp["presets"]:
            return cbp["presets"]
        if isinstance(db.get("core_boxes"), dict) and db["core_boxes"]:
            return db["core_boxes"]
    return _PRESETS


def _match_preset(name: str, db: dict[str, Any] | None = None, mode_type: str = "pve"):
    """Match core box preset strictly; return None when name is empty or unknown."""
    raw = (name or "").strip().strip("《》").strip()
    if not raw:
        return None
    presets = _get_presets_dict(db)
    fallback_boxes = (db or {}).get("core_boxes") if isinstance(db, dict) else None
    keys = list(dict.fromkeys((*presets.keys(), *((fallback_boxes or {}).keys()))))
    ch = next((k for k in keys if k and k == raw), None)
    if ch is None and len(raw) >= 2:
        ch = next((k for k in keys if k and (k in raw or raw in k)), None)
    if ch is None:
        return None
    pe = presets.get(ch) or (fallback_boxes or {}).get(ch) or _PRESETS.get(ch) or {}
    rows = pe.get("pvp_rows") if (mode_type == "pvp" and pe.get("pvp_rows")) else pe.get("pve_rows")
    if not rows:
        return None
    g = [
        (1 << (r * 6 + c), t)
        for r, rw in enumerate(rows[:6])
        for c, t in enumerate(str(rw).split()[:6])
    ]
    pref = [str(a) for a in pe.get("preferred_attrs") or () if a]
    return (
        ch,
        sum(b for b, t in g if "0" in t),
        sum(b for b, t in g if "*" in t),
        pref,
        int(pe.get("max_slots") or 3),
    )


def get_box_init_unlocked(box_name: str, db: dict[str, Any] | None = None, mode_type: str = "pve") -> int:
    matched = _match_preset(box_name, db, mode_type)
    if matched is None:
        return 4
    return matched[1].bit_count()


def resolve_style_attr(char_name: str, style_name: str = "", db: dict[str, Any] | None = None) -> str:
    """Resolve primary combat attribute ('破招'/'格挡'/'会心'/'闪避') for a style."""
    bs = (db or {}).get("battle_styles") if isinstance(db, dict) else None
    smeta = (bs or {}).get("style_meta") if isinstance(bs, dict) and bs.get("style_meta") else _SMETA
    chars = (bs or {}).get("characters") if isinstance(bs, dict) and bs.get("characters") else _BS_CHARS
    raw_attr = ""
    if style_name:
        meta = smeta.get(str(style_name).strip())
        if isinstance(meta, dict):
            raw_attr = str(meta.get("attr") or "")
        if not raw_attr and style_name in _ATTRS:
            return style_name
    if not raw_attr and char_name:
        ce = chars.get(str(char_name).strip())
        if isinstance(ce, dict):
            styles = ce.get("styles") or []
            if isinstance(styles, list) and styles:
                first = styles[0] if isinstance(styles[0], dict) else {}
                raw_attr = str(first.get("attr") or "")
    for a in _ATTRS:
        if a in raw_attr:
            return a
    return ""


def _stat_int(stat_map: dict[str, Any], key: str, fallback: int = 50) -> int:
    val = stat_map.get(key)
    if val is None:
        return fallback
    try:
        return int(val)
    except (TypeError, ValueError):
        return fallback


def cells_fingerprint(cells: Any) -> tuple[Any, ...]:
    if not isinstance(cells, list):
        return ()
    sig = []
    for r, row in enumerate(cells):
        if not isinstance(row, list):
            continue
        for c, cell in enumerate(row):
            if isinstance(cell, dict):
                st = str(cell.get("state") or "")
                cn = str(cell.get("card") or "")
                at = str(cell.get("attr") or "")
                lv = int(cell.get("level") or 0) if st.lower() == "card" else 0
                if st or cn:
                    sig.append((r, c, st, cn, at, lv))
    return tuple(sig)


def make_corebox_cache_key(
    bn: str,
    mode_type: str,
    kv: int,
    bag: list[dict[str, Any]] | None,
    run: dict[str, Any],
    *,
    cells: Any = None,
    star_target: int = 0,
    counter_attr: str = "",
    trait_target: int = 0,
    current_unlocked_mask: int | None = None,
    reset_allowed: bool = True,
) -> tuple[Any, ...]:
    ms = run.get("member_stats") if isinstance(run.get("member_stats"), dict) else {}
    mems = tuple(str(x).strip() for x in (run.get("members") or ()) if str(x).strip())
    mstyles = run.get("member_styles") if isinstance(run.get("member_styles"), dict) else {}
    stats_sig = tuple(
        (
            m,
            (ms.get(m) or {}).get("will"),
            (ms.get(m) or {}).get("logic"),
            (ms.get(m) or {}).get("sense"),
        )
        for m in mems
    )
    if bag:
        bag_sig = tuple(
            sorted(
                (
                    str(c.get("name") or ""),
                    str(c.get("attr") or ""),
                    int(c.get("level") or 1),
                    str(c.get("cid") or ""),
                    str(c.get("quality") or ""),
                )
                for c in bag
                if isinstance(c, dict)
            )
        )
        own_sig: tuple[Any, ...] = ()
    else:
        bag_sig = ()
        own_sig = tuple(
            sorted(
                (
                    str(c.get("name") or ""),
                    str(c.get("attr") or ""),
                    int(c.get("level") or 1),
                    str(c.get("cid") or ""),
                )
                for c in (run.get("owned_cards") or ())
                if isinstance(c, dict)
            )
        )
    return (
        _GD_REV,
        bn,
        mode_type,
        int(kv),
        mems,
        stats_sig,
        bag_sig or own_sig,
        cells_fingerprint(cells),
        int(current_unlocked_mask) if current_unlocked_mask is not None else None,
        bool(reset_allowed),
        int(star_target),
        str(counter_attr or ""),
        int(trait_target),
        tuple(sorted((str(k), str(v)) for k, v in mstyles.items())),
    )


def resolve_card_spec(card: dict[str, Any], cards_db: dict[str, Any]) -> dict[str, Any]:
    nm = str(card.get("name") or "").strip()
    raw_e = cards_db.get(nm)
    e = raw_e if isinstance(raw_e, dict) else {}
    q = str(card.get("quality") or e.get("quality") or "绿").strip()
    qp, qc, qt = _QDEF.get(q, _QDEF["绿"])
    lv = min(9, max(1, int(card.get("level") or 1)))
    lm = ((e.get("levels_table") or {}).get(str(lv)) or (e.get("level_mods") or {}).get(str(lv)) or {})
    ex = float(lm.get("抗压穿透%") or lm.get("驻场加成%") or lm.get("连携加成%") or 0)
    lm_vec = (
        tuple(float(lm.get(mk) or lm.get(mk.rstrip("%")) or 0) for mk in _MKEYS)
        if lm
        else None
    )
    stat_pct_sum = float(lm.get("攻击%") or 0) + float(lm.get("抗压%") or 0) + 1.6 * ex
    attr = str(card.get("attr") or e.get("attr") or "").strip()
    return {
        "name": nm,
        "card_id": int(card.get("card_id") or e.get("card_id") or 0),
        "attr": attr,
        "tag": _TAG.get(attr, 0),
        "quality": q,
        "level": lv,
        "star_cap": int(e.get("star_cap") or qc),
        "price_pt": int(card.get("price") or e.get("price_pt") or qp),
        "inherit_cost": int(e.get("inherit_cost") or 2000),
        "formula_known": True,
        "has_trait": bool(e.get("has_trait", qt)),
        "level_mods": lm,
        "lm_vec": lm_vec,
        "cid": card.get("cid", nm),
        "stat_pct_sum": stat_pct_sum,
    }


def _cnt_tag(mk: int, tg: Any, t: int, cells: list[int], tags: list[int]) -> int:
    if not mk:
        return 0
    if tg == 0:
        return mk.bit_count()
    w = t if tg == "t" else int(tg)
    cnt = 0
    if w == 34:
        for j, cj in enumerate(cells):
            if (mk & (1 << cj)) and tags[j] >= 3:
                cnt += 1
    else:
        for j, cj in enumerate(cells):
            if (mk & (1 << cj)) and tags[j] == w:
                cnt += 1
    return cnt


def _eval_star_rules(rules, i, t, raw_s, cells, tags, k_adj, stats, mks):
    for r in rules:
        w = r.get("when")
        if (w == "adj_f" and not k_adj) or (w == "adj_f2" and k_adj < 2):
            continue
        if isinstance(w, dict):
            if "stat" in w and stats[w["stat"]] < int(w["ge"]):
                continue
            if "eq_same_tag" in w:
                mk_w = mks[w["eq_same_tag"]]
                if mk_w.bit_count() != _cnt_tag(mk_w, t, t, cells, tags):
                    continue
            if "cnt" in w:
                cv = _cnt_tag(mks[w["cnt"]], w.get("tag", 0), t, cells, tags)
                if ("gt" in w and cv <= w["gt"]) or ("eq" in w and cv != w["eq"]) or ("ge" in w and cv < w["ge"]):
                    continue
        if "v" in r:
            val = int(r["v"])
        elif "v_adj_f" in r:
            val = k_adj * int(r["v_adj_f"])
        elif "v_cnt" in r:
            val = _cnt_tag(mks[r["v_cnt"][0]], r["v_cnt"][1], t, cells, tags) * int(r.get("mult", 1))
        else:
            val = min(int(r.get("cap", 10**9)), stats[r["stat"]] // max(1, int(r["step"])))
        smult = r.get("smult", 1)
        if smult != 1:
            val *= int(smult)
        if val and r.get("inc_self", True):
            raw_s[i] += val
        to = r.get("to")
        if val and to:
            mk = mks[to]
            tg_r = r.get("tag", 0)
            want = t if tg_r == "t" else int(tg_r)
            if not want:
                for j, cj in enumerate(cells):
                    if mk & (1 << cj):
                        raw_s[j] += val
            elif want == 34:
                for j, cj in enumerate(cells):
                    if (mk & (1 << cj)) and tags[j] >= 3:
                        raw_s[j] += val
            else:
                for j, cj in enumerate(cells):
                    if (mk & (1 << cj)) and tags[j] == want:
                        raw_s[j] += val


def evaluate_board(
    box_name,
    preferred_attrs,
    special_mask,
    fighter_blocks,
    placed_cards,
    team_sense=0,
    *,
    star_target=0,
    counter_attr="",
    trait_target=0,
    member_styles=None,
):
    nf = len(fighter_blocks)
    m = len(placed_cards)
    pc = [c for c, _ in placed_cards]
    ps = [s for _, s in placed_cards]
    pa = [s["attr"] for s in ps]
    pt = [s["tag"] if "tag" in s else _TAG.get(s["attr"], 0) for s in ps]
    pm = 0
    for c in pc:
        pm |= 1 << c
    b_adj = [_BLOCKS[bi][3] for _, bi, *_ in fighter_blocks]
    b_log = 0
    m_will = 0
    for f in fighter_blocks:
        if f[2] > m_will:
            m_will = f[2]
        b_log += f[3]
    raw_s = [s["level"] for s in ps]
    k_adjs = [0] * m
    adj_fs_mask = [0] * m
    br = _RULES.get(box_name) or next((v for k, v in _RULES.items() if k in box_name), {})
    ab = br.get("attr_bonus")
    tb = br.get("team_bonus")
    wb = br.get("adj_will_bonus")
    spb = br.get("special_bonus")
    cb = br.get("corner_bonus")
    ab_stat_base = b_log if (ab and ab["stat"] in ("blog", "box_logic")) else (team_sense if (ab and ab["stat"] in ("ts", "team_sense")) else m_will)
    ab_attrs = set(ab["attrs"]) if ab else None

    for i, (ci, sp) in enumerate(placed_cards):
        bit = 1 << ci
        ot = pm & ~bit
        fmask = 0
        ka = 0
        fw = fl = fp = 0
        for fi in range(nf):
            if b_adj[fi] & bit:
                fmask |= 1 << fi
                ka += 1
                fb_i = fighter_blocks[fi]
                if fb_i[2] > fw:
                    fw = fb_i[2]
                if fb_i[3] > fl:
                    fl = fb_i[3]
                if fb_i[4] > fp:
                    fp = fb_i[4]
        adj_fs_mask[i] = fmask
        k_adjs[i] = ka
        rl = _STAR_RULES.get(sp["card_id"])
        if rl:
            fs = {"blog": b_log, "ts": team_sense, "max_will": m_will, "box_logic": b_log, "team_sense": team_sense, "w": fw, "l": fl, "p": fp}
            mks = {"adj4": _ADJ[ci] & ot, "nbr8": _NBR8[ci] & ot, "row": _ROW[ci // 6] & ot, "col": _COL[ci % 6] & ot, "other": ot}
            _eval_star_rules(rl, i, pt[i], raw_s, pc, pt, ka, fs, mks)
        elif ka:
            raw_s[i] += 2
        if ab_attrs and pa[i] in ab_attrs:
            raw_s[i] += min(ab["cap"], ab_stat_base // ab["step"])
        if tb and nf >= tb["min_fighters"] and ka >= tb["min_adj_f"]:
            raw_s[i] += tb["stars"]
        if wb and ka >= wb["min_adj_f"]:
            raw_s[i] += m_will // wb["step"]
        if spb and nf == spb["exact_fighters"] and (special_mask & bit):
            raw_s[i] += spb["stars"]
        if cb and (("min_fighters" in cb and nf >= cb["min_fighters"]) or ("exact_fighters" in cb and nf == cb["exact_fighters"])) and fmask:
            for fi in range(nf):
                if (fmask & (1 << fi)) and fighter_blocks[fi][1] in _CORNERS:
                    raw_s[i] += cb["stars"]
                    break

    c_stars = [min(ps[i]["star_cap"], max(0, raw_s[i])) for i in range(m)]
    tot_s = nf * 3 + sum(c_stars)
    tids = {
        ps[i]["card_id"]
        for i in range(m)
        if (special_mask & (1 << pc[i])) and ps[i]["has_trait"] and (k_adjs[i] or ps[i]["card_id"] == 93303)
    }
    sw = _SW1 if "聚光灯" in box_name else _SW3
    ps_sc = int(br.get("solo_per_star_scale", 1)) if nf == 1 else 1
    hf_bt = "breakthrough_stars" in br and tot_s >= br["breakthrough_stars"]
    cm = br.get("counter_mult")
    dr = br.get("team_dmg_reduce_pct")
    fa = br.get("fighter_assist_pct")
    ms_m = member_styles or {}

    cp = (30 * min(50, tot_s) + 60 * max(0, tot_s - 50)) * 0.015
    adj_ac: dict[str, int] = {}
    f_pr: list[set[int]] = []
    any_dg = False
    for fi, (fn, bi, *_) in enumerate(fighter_blocks):
        mt = _SMETA.get(str(ms_m.get(fn) or ""), {})
        role = mt.get("role", "")
        slot = mt.get("slot", "")
        pstr = mt.get("attr", "")
        nd = fn in _NO_DG
        spf = bool(_BLOCKS[bi][2] & special_mask)
        any_dg |= not nd
        f_pr.append(set(mt.get("preferred_trait_ids") or ()))
        tk = "承伤" in role
        dm = any(k in role for k in ("输出", "伤害", "斩杀"))
        hl = "恢复" in role
        fr = 1.0 if (nf == 1 or slot == "1号位") else (0.15 if (slot and "1" not in slot) else 0.6)
        mv = [0.0] * 9
        cs = {a: 0.0 for a in _ATTRS}
        mv[2] = br.get("special_fighter_onfield_pct", 0.0) * spf + (
            br.get("solo_onfield_pct_per_star", 0.0) * (nf == 1)
            + br.get("breakthrough_onfield_pct_per_star", 0.0) * hf_bt
        ) * tot_s
        mv[3] = br.get("special_fighter_assist_pct", 0.0) * spf + (
            fa["value"] if fa and nf >= fa["min_fighters"] else 0.0
        )
        if dr and nf >= int(dr.get("min_fighters", 2)):
            mv[5] += float(dr.get("value", 0.0))
        fbit = 1 << fi
        for i in range(m):
            if not (adj_fs_mask[i] & fbit):
                continue
            sp = ps[i]
            a = pa[i]
            if a in cs:
                adj_ac[a] = adj_ac.get(a, 0) + 1
                cs[a] += tot_s * (cm["value"] if cm and nf >= cm["min_fighters"] and a == counter_attr else 1.0)
            lm_vec = sp.get("lm_vec")
            if lm_vec is not None:
                for ki in range(9):
                    mv[ki] += lm_vec[ki]
            else:
                lm = sp["level_mods"]
                if lm:
                    for ki, mk in enumerate(_MKEYS):
                        mv[ki] += float(lm.get(mk) or lm.get(mk.rstrip("%")) or 0)
                else:
                    mv[0] += sp["stat_pct_sum"] * 0.35
                    mv[1] += sp["stat_pct_sum"] * 0.35
        ae = (60.0 + ps_sc * tot_s) * (1.0 + mv[0] / 100.0) * (1.25 if dm else 0.85 if tk else 1.0)
        he = (
            (480.0 + (15 * ps_sc + br.get("breakthrough_hp_per_star", 0.0) * hf_bt) * tot_s)
            * (1.0 + mv[1] / 100.0)
            * (1.25 if tk else 0.85 if dm else 1.0)
        )
        has_pstr_attr = any(x in pstr for x in _ATTRS)
        ch = 0.0
        for k_attr, v_attr in cs.items():
            if nd and k_attr == "闪避":
                continue
            wt = (
                1.28 if counter_attr and k_attr == counter_attr
                else 1.35 if k_attr in pstr
                else 1.08 if k_attr in preferred_attrs
                else 0.75 if has_pstr_attr
                else 1.0
            )
            ch += wt * v_attr / (v_attr + 2400.0)
        u = (
            3 * he
            + 30 * ae
            + 17500 * ch
            + 1.7 * fr * mv[2]
            + 1.1 * (0 if nf == 1 else 1 - fr * 0.85) * mv[3]
            + 0.95 * (1 if dm else 0.65) * mv[4]
            + 1.3 * fr * mv[5]
            + 0.65 * mv[6]
            + 0.85 * (0.5 if nf > 1 else 0) * mv[7]
            + 0.6 * (1 if hl else 0.15) * mv[8]
        )
        cp += (sw[fi] if fi < len(sw) else 0.85) * u / 10.0

    cp += sum(
        (26.0 + 14.0 * sum(t in fp for fp in f_pr)) * (1.0 + min(b_log, 1200) / 6000.0)
        for t in tids
        if (nf >= 2 or t not in _NEED_BK) and (any_dg or t not in _NEED_DG)
    )
    acs = sorted(adj_ac.values(), reverse=True)
    if len(acs) >= 2 and acs[0] >= 2 and acs[1] >= 1:
        cp += 25.0
    s_ok = star_target <= 0 or tot_s >= star_target
    t_ok = trait_target <= 0 or len(tids) >= trait_target
    cp_r = round(cp, 2)
    return {
        "key": (
            0 if "区域骑士" in box_name else nf,
            int(s_ok and t_ok),
            star_target if s_ok else tot_s,
            cp_r,
            tot_s,
        ),
        "combat_power": cp_r,
        "total_stars": tot_s,
        "star_gate_met": s_ok,
        "trait_gate_met": t_ok,
        "feat_on_special": len(tids),
        "card_stars": c_stars,
        "card_k_adj": k_adjs,
    }


def _local_search(box, pref, sp_m, f_blks, pl, bn, fc, ts, kw, max_passes=3, do_line_swap=False):
    k = len(pl)
    bev = evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw)
    for _ in range(max_passes):
        imp = False
        for i in range(k):
            for j in range(i + 1, k):
                oi, oj = pl[i], pl[j]
                pl[i], pl[j] = (oi[0], oj[1]), (oj[0], oi[1])
                ev = evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw)
                if ev["key"] > bev["key"]:
                    bev, imp = ev, True
                else:
                    pl[i], pl[j] = oi, oj
            for ix, val in enumerate(bn):
                old = pl[i]
                pl[i] = (old[0], val)
                ev = evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw)
                if ev["key"] > bev["key"]:
                    bn[ix], bev, imp = old[1], ev, True
                else:
                    pl[i] = old
            for ix, val in enumerate(fc):
                old = pl[i]
                pl[i] = (val, old[1])
                ev = evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw)
                if ev["key"] > bev["key"]:
                    fc[ix], bev, imp = old[0], ev, True
                else:
                    pl[i] = old
        if do_line_swap and not imp and k >= 4:
            # Try swapping occupied cards between two rows or two columns as a block move.
            for axis in (0, 1):
                groups: dict[int, list[int]] = {}
                for i in range(k):
                    idx_c = pl[i][0]
                    key_ax = (idx_c // 6) if axis == 0 else (idx_c % 6)
                    groups.setdefault(key_ax, []).append(i)
                gkeys = sorted(groups.keys())
                for a_i in range(len(gkeys)):
                    for b_i in range(a_i + 1, len(gkeys)):
                        g1, g2 = groups[gkeys[a_i]], groups[gkeys[b_i]]
                        if len(g1) != len(g2) or len(g1) < 2:
                            continue
                        g1_s = sorted(g1, key=lambda idx: pl[idx][0])
                        g2_s = sorted(g2, key=lambda idx: pl[idx][0])
                        backup = [(idx, pl[idx]) for idx in g1_s + g2_s]
                        for i1, i2 in zip(g1_s, g2_s):
                            c1, s1 = pl[i1]
                            c2, s2 = pl[i2]
                            pl[i1], pl[i2] = (c1, s2), (c2, s1)
                        ev = evaluate_board(box, pref, sp_m, f_blks, pl, ts, **kw)
                        if ev["key"] > bev["key"]:
                            bev, imp = ev, True
                            break
                        for idx, val in backup:
                            pl[idx] = val
                    if imp:
                        break
                if imp:
                    break
        if not imp:
            break
    return pl, bev


def _build_starts(pref, sp_m, f_blks, c_cells, specs, multi=True):
    k = min(len(c_cells), len(specs))
    cm = sum(1 << x for x in c_cells)
    adj_score = {
        c: sum(bool(_BLOCKS[bi][3] & (1 << c)) for _, bi, *_ in f_blks)
        for c in c_cells
    }
    nbr_cnt = {c: (_NBR8[c] & cm).bit_count() for c in c_cells}
    sp_bit = {c: int(bool(sp_m & (1 << c))) for c in c_cells}

    # Start 1: Trait + special cell + fighter adjacency priority
    oc1 = sorted(
        c_cells,
        key=lambda c: (adj_score[c] * 10 + 6 * sp_bit[c] + nbr_cnt[c], -c),
        reverse=True,
    )
    os1 = sorted(
        specs,
        key=lambda s: (int(s["has_trait"]), s["attr"] in pref, s["level"], s["star_cap"], int(s["card_id"])),
        reverse=True,
    )
    starts = [(oc1, os1)]
    if not multi or k <= 2:
        return starts

    # Start 2: Same-attribute row clustering (helps 上嘴脸/正面压制/逃跑路线)
    oc_row = sorted(
        c_cells,
        key=lambda c: (c // 6, -sp_bit[c], -adj_score[c], c % 6),
    )
    os_row = sorted(
        specs,
        key=lambda s: (
            int(int(s["card_id"]) in _ROW_AURA_IDS),
            s["attr"],
            -s["level"],
            -s["star_cap"],
            int(s["card_id"]),
        ),
        reverse=True,
    )
    starts.append((oc_row, os_row))

    # Start 3: Same-attribute col clustering (helps 绝对专注/同社情/战歌起)
    oc_col = sorted(
        c_cells,
        key=lambda c: (c % 6, -sp_bit[c], -adj_score[c], c // 6),
    )
    os_col = sorted(
        specs,
        key=lambda s: (
            int(int(s["card_id"]) in _COL_AURA_IDS),
            s["attr"],
            -s["level"],
            -s["star_cap"],
            int(s["card_id"]),
        ),
        reverse=True,
    )
    starts.append((oc_col, os_col))

    # Start 4: Center neighbor-dense for nbr8 auras, edge isolation for loners
    oc_cen = sorted(c_cells, key=lambda c: (nbr_cnt[c] * 4 + sp_bit[c] * 3 + adj_score[c], -c), reverse=True)
    os_cen = sorted(
        specs,
        key=lambda s: (
            1 if int(s["card_id"]) in _NBR_AURA_IDS else (-1 if int(s["card_id"]) in _LONER_IDS else 0),
            int(s["has_trait"]),
            s["attr"] in pref,
            s["level"],
        ),
        reverse=True,
    )
    starts.append((oc_cen, os_cen))

    # Start 5: Special cells first regardless of fighter adjacency (critical for 区域骑士)
    oc_sp = sorted(
        c_cells,
        key=lambda c: (sp_bit[c] * 12 + adj_score[c] * 5 + nbr_cnt[c], -c),
        reverse=True,
    )
    os_sp = sorted(
        specs,
        key=lambda s: (
            s["attr"] in pref,
            int(s["has_trait"]),
            s["star_cap"],
            s["level"],
            int(s["card_id"]),
        ),
        reverse=True,
    )
    starts.append((oc_sp, os_sp))

    # Start 6: Fixed-seed deterministic shuffle for escaping local optima
    rng = random.Random(20261230)
    oc_r = list(oc1)
    os_r = list(os1)
    rng.shuffle(oc_r)
    rng.shuffle(os_r)
    starts.append((oc_r, os_r))
    return starts


def _qap(box, pref, sp_m, f_blks, c_cells, specs, ts, *, multi=True, max_passes=3, **kw):
    k = min(len(c_cells), len(specs))
    if not k:
        return [], evaluate_board(box, pref, sp_m, f_blks, [], ts, **kw)
    starts = _build_starts(pref, sp_m, f_blks, c_cells, specs, multi=multi)
    best_pl: list[tuple[int, dict[str, Any]]] = []
    best_ev = None
    for oc, os_ in starts:
        pl = [(oc[i], os_[i]) for i in range(k)]
        bn = list(os_[k:])
        fc = list(oc[k:])
        pl, ev = _local_search(
            box, pref, sp_m, f_blks, pl, bn, fc, ts, kw,
            max_passes=max_passes,
            do_line_swap=multi,
        )
        if best_ev is None or ev["key"] > best_ev["key"]:
            best_pl, best_ev = list(pl), ev
    return best_pl, best_ev


def extract_board_and_bag_specs(cb, run, gd, *, exclude_in_cart=False):
    cdb = gd.get("cards") if isinstance(gd.get("cards"), dict) else {}
    specs = []
    seen = set()
    for i, c in enumerate(cb.get("bag_cards") or ()):
        if not isinstance(c, dict):
            continue
        cn = str(c.get("name") or "").strip()
        if cn and not (exclude_in_cart and c.get("in_cart")):
            cid = str(c.get("cid") or f"{cn}#{i}")
            if cid not in seen:
                seen.add(cid)
                specs.append(resolve_card_spec({**c, "cid": cid}, cdb))
    for r, row in enumerate(cb.get("cells") or ()):
        if not isinstance(row, list):
            continue
        for ci, cell in enumerate(row):
            if isinstance(cell, dict) and str(cell.get("state") or "").lower() == "card":
                specs.append(
                    resolve_card_spec(
                        {
                            "name": str(cell.get("card") or "").strip() or "在盘心得卡",
                            "attr": cell.get("attr", ""),
                            "level": cell.get("level", 1),
                            "cid": f"board_{r}_{ci}",
                        },
                        cdb,
                    )
                )
    if specs:
        return specs
    return [
        resolve_card_spec({**c, "cid": str(c.get("cid") or f"{c['name']}#{i}")}, cdb)
        for i, c in enumerate(run.get("owned_cards") or ())
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    ]


def evaluate_cards_on_masks(bn, pref, states, specs, ts, *, time_budget_ms=0.0, multi=False, **kw):
    """Evaluate card specs deterministically on candidate masks (no wall-clock cutoff)."""
    _ = time_budget_ms  # kept for backwards compatibility; search is deterministic
    bev = None
    bpl: list[tuple[int, dict[str, Any]]] = []
    bst = None
    for st in states:
        pl, ev = _qap(bn, pref, st[3], st[2], st[1], specs, ts, multi=multi, max_passes=2 if not multi else 3, **kw)
        if bev is None or ev["key"] > bev["key"]:
            bev, bpl, bst = ev, pl, st
    return {"ev": bev or evaluate_board(bn, pref, 0, [], [], ts, **kw), "placed": bpl, "winning_state": bst}


def build_board_layout_payload(
    box_name,
    pred_stars,
    suggest_reset,
    unlock_count,
    unlock_k_target,
    fps,
    cps,
    base_mask,
    added_cells,
    special_mask,
):
    sp_m = int(special_mask)
    return {
        "box_name": str(box_name or ""),
        "pred_stars": int(pred_stars or 0),
        "suggest_reset": bool(suggest_reset),
        "unlock_count": int(unlock_count or 0),
        "unlock_k_target": int(unlock_k_target or 0),
        "fighters": [
            {
                "slot": int(f["slot"]),
                "name": str(f["name"]),
                "r": int(f["r"]),
                "c": int(f["c"]),
                "style_attr": str(f.get("style_attr") or ""),
                **({"style_name": str(f["style_name"])} if f.get("style_name") else {}),
            }
            for f in fps
        ],
        "cards": [
            {
                "name": str(c["name"]),
                "attr": str(c.get("attr") or ""),
                "level": int(c.get("level") or 1),
                "r": int(c["r"]),
                "c": int(c["c"]),
                "stars": int(c.get("stars") or 0),
                "cid": str(c.get("cid") or c["name"]),
                "special": bool(sp_m & (1 << ((int(c["r"]) - 1) * 6 + (int(c["c"]) - 1)))),
            }
            for c in cps
        ],
        "base_mask": int(base_mask),
        "added_cells": [int(x) for x in added_cells],
        "special_mask": sp_m,
    }


def _expand_mask(bm: int, req: int, u: int, adjs: list[int], sp_m: int, kv: int, bn: str, strategy: str) -> tuple[int, list[int]]:
    cur = bm | req
    added = _bits(req)
    steps = min(max(0, kv - len(added)), (_FULL & ~cur).bit_count())
    sp_f = "区域骑士" in bn or "合锋破阵" in bn
    tri = "三角进攻" in bn
    for _ in range(steps):
        cm = _expand(cur) & ~cur
        if not cm:
            break
        frontier = _bits(cm)
        rem_sp = sp_m & ~cur & ~u
        if strategy == "special":
            def _key(i: int) -> tuple[int, int]:
                bit = 1 << i
                ka = sum(1 for a in adjs if a & bit)
                near_sp = (_ADJ[i] & rem_sp).bit_count()
                sc = (1400 if (sp_m & bit) else 0) + (650 if ka else 0) + max(0, ka - 1) * (900 if tri else 350) + near_sp * (240 if sp_f else 100)
                return (sc, -i)
        elif strategy == "compact":
            open_cards = cur & ~u
            def _key(i: int) -> tuple[int, int]:
                bit = 1 << i
                ka = sum(1 for a in adjs if a & bit)
                rc_same = (_ROW[i // 6] & open_cards).bit_count() + (_COL[i % 6] & open_cards).bit_count()
                sc = (950 if ka else 0) + (550 if (sp_m & bit) else 0) + rc_same * 180 + max(0, ka - 1) * (1000 if tri else 400)
                return (sc, -i)
        else:  # shared / neighbor-dense
            def _key(i: int) -> tuple[int, int]:
                bit = 1 << i
                ka = sum(1 for a in adjs if a & bit)
                nbr = (_NBR8[i] & (cur & ~u)).bit_count()
                sc = (1000 if ka else 0) + max(0, ka - 1) * (1200 if tri else 520) + (720 if sp_f and (sp_m & bit) else 340 if (sp_m & bit) else 0) + nbr * 140
                return (sc, -i)
        bx = max(frontier, key=_key)
        cur |= 1 << bx
        added.append(bx)
    return cur, added


def _select_fighter_combos(bn: str, bm: int, sp_m: int, kv: int, b: int) -> list[tuple[tuple[int, ...], int, int, list[int]]]:
    feas = [bi for bi, (_, _, m_, _, _) in enumerate(_BLOCKS) if (m_ & ~bm).bit_count() <= kv]
    if len(feas) < b:
        return []
    sp_f = "区域骑士" in bn or "合锋破阵" in bn
    tri = "三角进攻" in bn
    if b == 3:
        # Rank single blocks by proximity to base mask and special-cell friendliness to cap 3-combo work.
        feas = sorted(
            feas,
            key=lambda bi: (
                (_BLOCKS[bi][2] & bm).bit_count() * 4
                - ((_BLOCKS[bi][2] & sp_m).bit_count() * 3 if sp_f else 0)
                + (_BLOCKS[bi][3] & sp_m).bit_count(),
                -bi,
            ),
            reverse=True,
        )[:16]
    cands: list[tuple[int, int, int, tuple[int, ...], int, int, list[int]]] = []
    for comb in itertools.combinations(feas, b):
        if any(_BLOCKS[comb[i]][2] & _BLOCKS[comb[j]][2] for i in range(b) for j in range(i + 1, b)):
            continue
        u = 0
        for bi in comb:
            u |= _BLOCKS[bi][2]
        if (u & ~bm).bit_count() > kv:
            continue
        brg = _bridge(bm, u)
        if brg < 0:
            continue
        req = (u | brg) & ~bm
        if req.bit_count() > kv:
            continue
        adjs = [_BLOCKS[bi][3] for bi in comb]
        sh = sum((adjs[i] & adjs[j] & ~u).bit_count() for i in range(b) for j in range(i + 1, b))
        sp_cov = (u & sp_m).bit_count()
        sp_hit_f = sum(1 for bi in comb if _BLOCKS[bi][2] & sp_m)
        sp_adj_f = sum(1 for a in adjs if a & ~u & sp_m)
        if sp_f:
            sc = sp_hit_f * 300 - sp_cov * 800 + sp_adj_f * 450 + sh * 350 + (sp_m & ~u).bit_count() * 250 - req.bit_count() * 80
        else:
            sc = sh * (1500 if tri else 600) + sp_adj_f * 450 - req.bit_count() * 100
        cands.append((sc, -sp_cov, sh, comb, req, u, adjs))

    if not cands:
        return []
    cands.sort(key=lambda x: (x[0], x[1], x[2], tuple(-i for i in x[3])), reverse=True)
    chosen: list[tuple[tuple[int, ...], int, int, list[int]]] = []
    seen_comb: set[tuple[int, ...]] = set()

    def _take(item):
        comb = item[3]
        if comb not in seen_comb:
            seen_comb.add(comb)
            chosen.append((comb, item[4], item[5], item[6]))

    # Keep diverse representatives: combined top, least special-covered, highest shared-adj.
    for item in cands[:4]:
        _take(item)
    if sp_f:
        by_sp = sorted(cands, key=lambda x: (x[1], x[0], x[2]), reverse=True)
        for item in by_sp[:2]:
            _take(item)
    by_sh = sorted(cands, key=lambda x: (x[2], x[0]), reverse=True)
    for item in by_sh[:2]:
        _take(item)
    return chosen[:6]


def solve_core_box(
    cb,
    run,
    gd,
    mode_type="pve",
    star_target=0,
    counter_attr="",
    trait_target=0,
    current_unlocked_mask: int | None = None,
    reset_allowed: bool = True,
):
    t0 = time.perf_counter()
    cb = cb or {}
    run = run or {}
    db = gd or {}
    raw_bn = str(cb.get("core_box_name") or run.get("core_box_name") or "")
    matched = _match_preset(raw_bn, db, mode_type)
    if matched is None:
        return {
            "core_box_name": raw_bn.strip(),
            "preset_found": False,
            "suggest_reset": False,
            "fighters_fit": 0,
            "fighters_target": 0,
            "unlock_order": [],
            "unlock_k_target": 0,
            "spent_plus_k": int(cb.get("unlockable_k") or 0),
            "fighter_placements": [],
            "card_placements": [],
            "grid_lines": [],
            "score": 0.0,
            "board_layout": None,
            "combat_power": 0.0,
            "pred_stars": 0,
            "star_target": star_target,
            "star_gate_met": star_target <= 0,
            "feat_on_special": 0,
            "trait_gate_met": trait_target <= 0,
            "alt_box_tip": None,
            "cached_top_states": [],
            "touch_count": 0,
            "multi_touch_count": 0,
            "special_count": 0,
            "connected": False,
            "members_synced": bool(run.get("members")),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    bn, init_bm, sp_m, pref, max_s = matched
    cur_u_raw = current_unlocked_mask if current_unlocked_mask is not None else cb.get("current_unlocked_mask")
    cur_u = (int(cur_u_raw) & _FULL) if cur_u_raw is not None else None
    bm = (init_bm | cur_u) if (not reset_allowed and cur_u) else init_bm
    kv = int(cb.get("unlockable_k") or 0)
    ms = run.get("member_stats") if isinstance(run.get("member_stats"), dict) else {}
    chs = db.get("characters") if isinstance(db.get("characters"), dict) else {}
    mems = tuple(str(x).strip() for x in (run.get("members") or ()) if str(x).strip())
    mstyles = run.get("member_styles") if isinstance(run.get("member_styles"), dict) else None
    bag = cb.get("bag_cards") if isinstance(cb.get("bag_cards"), list) else None

    ck = make_corebox_cache_key(
        bn, mode_type, kv, bag, run,
        cells=cb.get("cells"),
        star_target=star_target,
        counter_attr=counter_attr,
        trait_target=trait_target,
        current_unlocked_mask=cur_u,
        reset_allowed=reset_allowed,
    )
    with _LOCK:
        if ck in _CACHE:
            _CACHE.move_to_end(ck)
            return {**_CACHE[ck], "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3)}

    ranked = sorted(
        (
            (
                m,
                _stat_int(ms.get(m) or {}, "will", _stat_int((chs.get(m) or {}).get("base_stats") or {}, "will", 50)),
                _stat_int(ms.get(m) or {}, "logic", _stat_int((chs.get(m) or {}).get("base_stats") or {}, "logic", 50)),
                _stat_int(ms.get(m) or {}, "sense", _stat_int((chs.get(m) or {}).get("base_stats") or {}, "sense", 50)),
            )
            for m in mems
        ),
        key=lambda x: (x[1] + x[2], x[0]),
        reverse=True,
    )
    ts = sum(x[3] for x in ranked)
    specs = extract_board_and_bag_specs(cb, run, db)
    kw = {
        "star_target": star_target,
        "counter_attr": counter_attr,
        "trait_target": trait_target,
        "member_styles": mstyles,
    }
    tb = min(max_s, max(1, len(ranked) or max_s))
    is_qishi = "区域骑士" in bn
    bvals = ([2, 3] if (is_qishi and tb >= 3) else ([2] if (is_qishi and tb >= 2) else list(range(tb, 0, -1))))
    strategies = ("special", "compact") if "三角进攻" not in bn else ("shared", "compact")

    # Phase 1: enumerate diverse fighter combos & expansion masks, screen deterministically
    screened: list[tuple[dict[str, Any], int, list[int], list[Any], list[int], list[tuple[int, dict[str, Any]]], int, tuple[int, ...]]] = []
    seen_state: set[tuple[tuple[int, ...], int]] = set()
    kt_target = min(kv, (_FULL & ~bm).bit_count())
    for b in bvals:
        combos = _select_fighter_combos(bn, bm, sp_m, kv, b)
        for comb, req, u, adjs in combos:
            for strat in strategies:
                cur, added = _expand_mask(bm, req, u, adjs, sp_m, kv, bn, strat)
                sig = (comb, cur)
                if sig in seen_state:
                    continue
                seen_state.add(sig)
                cc = _bits(cur & ~u)
                fb = [
                    (ranked[s][0], bi, *ranked[s][1:])
                    if s < len(ranked)
                    else (f"待扫{s + 1}", bi, 50, 50, 50)
                    for s, bi in enumerate(comb)
                ]
                pl, ev = _qap(bn, pref, sp_m, fb, cc, specs, ts, multi=False, max_passes=1, **kw)
                screened.append((ev, cur, added, fb, cc, pl, b, comb))
        if screened and not is_qishi:
            break

    # Phase 2: deep multi-start QAP on top diverse states (deterministic, no wall clock)
    best = None
    cached: list[tuple[int, list[int], list[Any], int]] = []
    if screened:
        screened.sort(key=lambda x: x[0]["key"], reverse=True)
        # Ensure both 2f and 3f get deep refinement on 区域骑士 if present.
        top_states = list(screened[:2])
        if is_qishi and len(top_states) == 2 and top_states[0][6] == top_states[1][6]:
            other_b = 3 if top_states[0][6] == 2 else 2
            other_first = next((s for s in screened if s[6] == other_b), None)
            if other_first:
                top_states[1] = other_first
        for ev1, cur, added, fb, cc, pl1, b, _ in top_states:
            pl, ev = _qap(bn, pref, sp_m, fb, cc, specs, ts, multi=True, max_passes=3, **kw)
            if ev1["key"] > ev["key"]:
                pl, ev = pl1, ev1
            cached.append((cur, cc, fb, sp_m))
            if best is None or ev["key"] > best["ev"]["key"]:
                best = {"mask": cur, "added": added, "fb": fb, "pl": pl, "ev": ev, "fit": b, "kt": kt_target}

    if best is None:
        best = {
            "mask": bm,
            "added": [],
            "fb": [],
            "pl": [],
            "fit": 0,
            "kt": kt_target,
            "ev": evaluate_board(bn, pref, sp_m, [], [], ts, **kw),
        }

    ev = best["ev"]
    added = best["added"]
    suggest_reset = bool(
        reset_allowed and cur_u is not None and bool((cur_u & ~init_bm) & ~best["mask"])
    )
    fps = []
    for i, (nm, bi, *_) in enumerate(best["fb"]):
        st_name = str(mstyles[nm]) if (mstyles and mstyles.get(nm)) else ""
        st_attr = resolve_style_attr(nm, st_name, db) if st_name else ""
        fp_item: dict[str, Any] = {
            "slot": i + 1,
            "name": nm,
            "r": _BLOCKS[bi][0] + 1,
            "c": _BLOCKS[bi][1] + 1,
            "style_attr": st_attr,
        }
        if st_name:
            fp_item["style_name"] = st_name
        fps.append(fp_item)
    cps = [
        {
            "name": s["name"],
            "cid": s["cid"],
            "attr": s["attr"],
            "level": s["level"],
            "formula_known": True,
            "r": ci // 6 + 1,
            "c": ci % 6 + 1,
            "stars": ev["card_stars"][i],
            "star_cap": s["star_cap"],
            "adj_fighters": ev["card_k_adj"][i],
            "special": bool(sp_m & (1 << ci)),
            "reason": "贴多角色" if ev["card_k_adj"][i] >= 2 else ("特殊格" if (sp_m & (1 << ci)) else "贴角色"),
        }
        for i, (ci, s) in enumerate(best["pl"])
    ]
    res = {
        "core_box_name": bn,
        "preset_found": True,
        "suggest_reset": suggest_reset,
        "fighters_fit": best["fit"],
        "fighters_target": tb,
        "unlock_order": [(c // 6 + 1, c % 6 + 1) for c in added],
        "unlock_k_target": best["kt"],
        "spent_plus_k": kv,
        "fighter_placements": fps,
        "card_placements": cps,
        "grid_lines": [],
        "score": ev["combat_power"],
        "board_layout": build_board_layout_payload(
            bn, ev["total_stars"], suggest_reset, len(added), best["kt"], fps, cps, bm, added, sp_m
        ),
        "combat_power": ev["combat_power"],
        "pred_stars": ev["total_stars"],
        "star_target": star_target,
        "star_gate_met": ev["star_gate_met"],
        "feat_on_special": ev["feat_on_special"],
        "trait_gate_met": ev["trait_gate_met"],
        "alt_box_tip": None,
        "cached_top_states": cached[:4],
        "touch_count": sum(k >= 1 for k in ev["card_k_adj"]),
        "multi_touch_count": sum(k >= 2 for k in ev["card_k_adj"]),
        "special_count": sum(bool(sp_m & (1 << ci)) for ci, _ in best["pl"]),
        "connected": len(_comps(best["mask"])) <= 1,
        "members_synced": bool(ranked),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
    with _LOCK:
        _CACHE[ck] = dict(res)
        if len(_CACHE) > 256:
            _CACHE.popitem(last=False)
    return res
