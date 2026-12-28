# -*- coding: utf-8 -*-
"""VCS v1.0.8 Declarative DSL Core Box 6x6 solver (Canonical Regions + Anytime QAP + 5-Box Exact Rules)."""

from __future__ import annotations

import itertools
import time
from typing import Any

W = 6
H = 6
N = W * H
_FULL_MASK = (1 << N) - 1

_COMBAT_ATTRS = ("破招", "格挡", "会心", "闪避")
_SLOT_WEIGHTS_3 = (1.35, 1.05, 0.90)
_SLOT_WEIGHTS_1 = (1.65,)
_DEFAULT_RULES: tuple[dict[str, Any], ...] = (
    {"op": "base_level", "base_const": 0, "per_level": 1, "target": "self"},
    {"op": "adj_fighter_any", "min_fighters": 1, "target": "self", "stars": 2},
)
_QUALITY_DEFAULTS: dict[str, tuple[int, int, dict[str, float], bool]] = {
    "绿": (60, 15, {"atk_l1": 0.0, "atk_step": 0.0, "def_l1": 3.8, "def_step": 1.9, "extra_l1": 0.0, "extra_step": 0.0}, False),
    "蓝": (120, 20, {"atk_l1": 2.8, "atk_step": 1.425, "def_l1": 2.9, "def_step": 1.425, "extra_l1": 0.0, "extra_step": 0.0}, True),
    "紫": (240, 25, {"atk_l1": 2.8, "atk_step": 1.425, "def_l1": 2.9, "def_step": 1.425, "extra_l1": 1.0, "extra_step": 0.5}, True),
    "金": (360, 30, {"atk_l1": 2.8, "atk_step": 1.425, "def_l1": 2.9, "def_step": 1.425, "extra_l1": 2.0, "extra_step": 1.0}, True),
    "SSR": (360, 30, {"atk_l1": 0.0, "atk_step": 0.0, "def_l1": 0.0, "def_step": 0.0, "extra_l1": 0.0, "extra_step": 0.0}, False),
}

# Precompute orthogonal (4-way), Chebyshev (8-way), row, and col masks for 6x6
_ADJ: list[int] = [0] * N
_NBR8: list[int] = [0] * N
_ROW_MASK: list[int] = [0] * H
_COL_MASK: list[int] = [0] * W
for _r in range(H):
    for _c in range(W):
        _i = _r * W + _c
        _bit_i = 1 << _i
        _ROW_MASK[_r] |= _bit_i
        _COL_MASK[_c] |= _bit_i
        _m4 = 0
        _m8 = 0
        for _dr in (-1, 0, 1):
            for _dc in (-1, 0, 1):
                if _dr == 0 and _dc == 0:
                    continue
                _nr, _nc = _r + _dr, _c + _dc
                if 0 <= _nr < H and 0 <= _nc < W:
                    _b = 1 << (_nr * W + _nc)
                    _m8 |= _b
                    if abs(_dr) + abs(_dc) == 1:
                        _m4 |= _b
        _ADJ[_i] = _m4
        _NBR8[_i] = _m8

# Precompute all 25 2x2 fighter block placements: (r, c, mask, adj_mask, cells)
_BLOCKS: list[tuple[int, int, int, int, tuple[int, int, int, int]]] = []
for _r in range(H - 1):
    for _c in range(W - 1):
        _cells = (_r * W + _c, _r * W + _c + 1, (_r + 1) * W + _c, (_r + 1) * W + _c + 1)
        _m = 0
        _adj = 0
        for _ci in _cells:
            _m |= 1 << _ci
            _adj |= _ADJ[_ci]
        _adj &= ~_m
        _BLOCKS.append((_r, _c, _m, _adj, _cells))


# ---------------------------------------------------------------------------
# Grid & connectivity primitives (frozen public helpers)
# ---------------------------------------------------------------------------

def parse_preset_rows(rows: list[str]) -> tuple[int, int]:
    """Parse 6x6 preset rows ('0', '0*', '#', '#*') into (unlocked_mask, special_mask)."""
    unlocked = 0
    special = 0
    for r, line in enumerate(rows[:H]):
        tokens = str(line).strip().split()
        for c, tok in enumerate(tokens[:W]):
            bit = 1 << (r * W + c)
            if tok == "0":
                unlocked |= bit
            elif tok == "0*":
                unlocked |= bit
                special |= bit
            elif tok == "#*":
                special |= bit
    return unlocked, special


def is_connected(mask: int) -> bool:
    """Return True iff all set bits in the 36-bit mask form one 4-connected component."""
    if mask == 0:
        return True
    lsb = mask & -mask
    seen = lsb
    frontier = lsb
    while frontier:
        nxt = 0
        f = frontier
        while f:
            b = f & -f
            f ^= b
            nxt |= _ADJ[b.bit_length() - 1]
        frontier = (nxt & mask) & ~seen
        seen |= frontier
    return seen == mask


def _expand_neighbors(mask: int) -> int:
    out = 0
    m = mask
    while m:
        b = m & -m
        m ^= b
        out |= _ADJ[b.bit_length() - 1]
    return out


def _components(mask: int) -> list[int]:
    comps: list[int] = []
    rem = mask
    while rem:
        lsb = rem & -rem
        comp = lsb
        frontier = lsb
        while frontier:
            frontier = (_expand_neighbors(frontier) & rem) & ~comp
            comp |= frontier
        comps.append(comp)
        rem &= ~comp
    return comps


def _shortest_bridge_mask(src_mask: int, dst_mask: int) -> int:
    if (src_mask & dst_mask) or (_expand_neighbors(src_mask) & dst_mask):
        return 0
    parent: dict[int, int] = {}
    visited = src_mask
    frontier = src_mask
    hit = -1
    while frontier and hit == -1:
        nxt = _expand_neighbors(frontier) & ~visited
        if not nxt:
            break
        nf = nxt
        while nf:
            b = nf & -nf
            nf ^= b
            idx = b.bit_length() - 1
            p_bits = _ADJ[idx] & frontier
            parent[idx] = (p_bits & -p_bits).bit_length() - 1
            if dst_mask & b:
                hit = idx
                break
        visited |= nxt
        frontier = nxt
    if hit == -1:
        return -1
    bridge = 0
    cur = parent.get(hit, -1)
    while cur != -1 and not (src_mask & (1 << cur)):
        bridge |= 1 << cur
        cur = parent.get(cur, -1)
    return bridge


def _connect_all_bridge(base_mask: int, block_union: int) -> int:
    combined = base_mask | block_union
    if is_connected(combined):
        return 0
    comps = _components(combined)
    if len(comps) <= 1:
        return 0
    anchor_idx = 0
    if base_mask:
        for i, cm in enumerate(comps):
            if cm & base_mask:
                anchor_idx = i
                break
    merged = comps.pop(anchor_idx)
    bridge = 0
    while comps:
        target_all = 0
        for cm in comps:
            target_all |= cm
        step = _shortest_bridge_mask(merged, target_all)
        if step < 0:
            return -1
        bridge |= step
        merged |= step
        keep: list[int] = []
        adj_merged = _expand_neighbors(merged) | merged
        for cm in comps:
            if cm & adj_merged:
                merged |= cm
            else:
                keep.append(cm)
        comps = keep
    return bridge


def order_of(base_mask: int, added_cells: list[int]) -> list[tuple[int, int]]:
    """Return legal 4-connected click sequence as 1-based (r, c) coordinates."""
    rem = list(dict.fromkeys(added_cells))
    cur = base_mask
    seq: list[tuple[int, int]] = []
    if not rem:
        return seq
    if cur == 0:
        first = rem.pop(0)
        cur |= 1 << first
        seq.append((first // W + 1, first % W + 1))
    while rem:
        frontier = _expand_neighbors(cur)
        picked = -1
        for i, ci in enumerate(rem):
            if frontier & (1 << ci):
                picked = i
                break
        if picked == -1:
            picked = 0
        ci = rem.pop(picked)
        cur |= 1 << ci
        seq.append((ci // W + 1, ci % W + 1))
    return seq


# ---------------------------------------------------------------------------
# Declarative Card DSL Normalization & Hand Profiling
# ---------------------------------------------------------------------------

def resolve_card_spec(card: dict[str, Any], cards_db: dict[str, Any]) -> dict[str, Any]:
    """Normalize a card instance against gamedata['cards'] DSL schema."""
    nm = str(card.get("name") or "").strip()
    db_entry = cards_db.get(nm, {}) if isinstance(cards_db.get(nm), dict) else {}
    qual = str(card.get("quality") or db_entry.get("quality") or "绿").strip()
    if qual not in _QUALITY_DEFAULTS:
        qual = "绿"
    q_price, q_cap, q_stats, q_trait = _QUALITY_DEFAULTS[qual]
    attr = str(card.get("attr") or db_entry.get("attr") or "").strip()
    lvl_raw = card.get("level")
    level = int(lvl_raw) if isinstance(lvl_raw, (int, float)) and not isinstance(lvl_raw, bool) and lvl_raw >= 1 else 1
    level = min(9, level)
    star_cap = int(db_entry.get("star_cap") or q_cap)
    price_pt = int(card.get("price") or db_entry.get("price_pt") or q_price)
    inherit_cost = int(db_entry.get("inherit_cost") or 2000)
    formula_known = bool(db_entry.get("formula_known"))
    has_trait = bool(db_entry.get("has_trait", q_trait))
    adj_stats = db_entry.get("adj_fighter_stats")
    if not isinstance(adj_stats, dict):
        adj_stats = q_stats
    raw_rules = db_entry.get("placement_rules")
    rules = [r for r in raw_rules if isinstance(r, dict)] if isinstance(raw_rules, list) and raw_rules else list(_DEFAULT_RULES)
    # Exact per-level modifier dict from official LevelList when available
    lv_mods_all = db_entry.get("level_mods") if isinstance(db_entry.get("level_mods"), dict) else {}
    lv_mods = lv_mods_all.get(str(level)) if isinstance(lv_mods_all.get(str(level)), dict) else {}
    if lv_mods:
        atk_pct = float(lv_mods.get("攻击%") or 0.0)
        def_pct = float(lv_mods.get("抗压%") or 0.0)
        ex_pct = float(lv_mods.get("抗压穿透%") or lv_mods.get("驻场加成%") or lv_mods.get("连携加成%") or 0.0)
    else:
        atk_pct = max(0.0, float(adj_stats.get("atk_l1") or 0.0) + float(adj_stats.get("atk_step") or 0.0) * (level - 1))
        def_pct = max(0.0, float(adj_stats.get("def_l1") or 0.0) + float(adj_stats.get("def_step") or 0.0) * (level - 1))
        ex_pct = max(0.0, float(adj_stats.get("extra_l1") or 0.0) + float(adj_stats.get("extra_step") or 0.0) * (level - 1))
    return {
        "name": nm,
        "attr": attr,
        "quality": qual,
        "level": level,
        "star_cap": star_cap,
        "price_pt": price_pt,
        "inherit_cost": inherit_cost,
        "formula_known": formula_known,
        "has_trait": has_trait,
        "stat_pct_sum": atk_pct + def_pct + 1.6 * ex_pct,
        "level_mods": lv_mods,
        "rules": rules,
        "cid": card.get("cid", nm),
    }


def _hand_profile(specs: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize spatial DSL demands of current hand to guide Steiner tree growth."""
    has_nbr8 = has_adj4 = has_col = has_row = has_sp = has_iso = has_col_pure = False
    for sp in specs:
        for r in sp["rules"]:
            op = r.get("op")
            mode_s = str(r.get("mode") or "")
            tgt = str(r.get("target") or "")
            if op in ("always", "nbr8_cards") or "nbr8" in tgt:
                has_nbr8 = True
            if op == "adj4_cards" or "adj4" in tgt:
                has_adj4 = True
            if op == "same_col_other" or "col" in tgt:
                has_col = True
            if op == "same_row_other" or "row" in tgt:
                has_row = True
            if op == "special_cell":
                has_sp = True
            if mode_s == "exact" and int(r.get("count", 0)) in (0, 1):
                has_iso = True
            if mode_s == "all_attr":
                has_col_pure = True
    return {
        "has_nbr8": has_nbr8,
        "has_adj4": has_adj4,
        "has_col": has_col,
        "has_row": has_row,
        "has_sp": has_sp,
        "has_iso": has_iso,
        "has_col_pure": has_col_pure,
    }


# ---------------------------------------------------------------------------
# Pure Declarative Board Evaluator
# ---------------------------------------------------------------------------

def _apply_target_stars(
    raw_stars: list[int],
    src_pos: int,
    src_cell: int,
    target: str,
    delta: int,
    placed_cells: list[int],
    placed_attrs: list[str],
) -> None:
    if delta == 0 or target == "self":
        if delta != 0:
            raw_stars[src_pos] += delta
        return
    if target == "board_all":
        for j in range(len(raw_stars)):
            raw_stars[j] += delta
        return
    if target.startswith("board_attr:"):
        wants = set(target.split(":", 1)[1].split(","))
        for j, a in enumerate(placed_attrs):
            if a in wants:
                raw_stars[j] += delta
        return

    src_bit = 1 << src_cell
    if target in ("self_and_nbr8", "nbr8_only", "self_and_nbr8_attr", "nbr8_only_attr") or target.startswith(("self_and_nbr8_attr:", "nbr8_only_attr:")):
        inc_self = target.startswith("self_and_")
        m = (_NBR8[src_cell] | src_bit) if inc_self else _NBR8[src_cell]
        wants = set(target.split(":", 1)[1].split(",")) if ":" in target else None
    elif target in ("self_and_row", "row_only") or target.startswith(("self_and_row_attr:", "row_only_attr:")):
        inc_self = target.startswith("self_and_")
        rm = _ROW_MASK[src_cell // W]
        m = rm if inc_self else (rm & ~src_bit)
        wants = set(target.split(":", 1)[1].split(",")) if ":" in target else None
    elif target in ("self_and_col", "col_only") or target.startswith(("self_and_col_attr:", "col_only_attr:")):
        inc_self = target.startswith("self_and_")
        cm = _COL_MASK[src_cell % W]
        m = cm if inc_self else (cm & ~src_bit)
        wants = set(target.split(":", 1)[1].split(",")) if ":" in target else None
    elif target in ("self_and_adj4", "adj4_only") or target.startswith(("self_and_adj4_attr:", "adj4_only_attr:")):
        inc_self = target.startswith("self_and_")
        m = (_ADJ[src_cell] | src_bit) if inc_self else _ADJ[src_cell]
        wants = set(target.split(":", 1)[1].split(",")) if ":" in target else None
    else:
        raw_stars[src_pos] += delta
        return

    for j, ci in enumerate(placed_cells):
        if (m & (1 << ci)) and (wants is None or placed_attrs[j] in wants):
            raw_stars[j] += delta


def evaluate_board(
    box_name: str,
    preferred_attrs: list[str],
    special_mask: int,
    fighter_blocks: list[tuple[str, int, int, int, int]],
    placed_cards: list[tuple[int, dict[str, Any]]],
    team_sense: int,
    *,
    star_target: int = 0,
    counter_attr: str = "",
    trait_target: int = 0,
) -> dict[str, Any]:
    """Evaluate exact capped stars and fighter combat power using card DSL & 5-box official rules."""
    n_f = len(fighter_blocks)
    base_fighter_stars = 3 * n_f
    blk_adjs = [_BLOCKS[fb[1]][3] for fb in fighter_blocks]
    blk_covers_sp = [bool(_BLOCKS[fb[1]][2] & special_mask) for fb in fighter_blocks]
    box_logic = sum(fb[3] for fb in fighter_blocks)

    m = len(placed_cards)
    if m == 0:
        total_stars = base_fighter_stars
        gate_met = (star_target <= 0) or (total_stars >= star_target)
        trait_met = trait_target <= 0
        sp_f_bonus = sum(18.0 for cov in blk_covers_sp if cov) if ("区域骑士" in box_name or "合锋破阵" in box_name) else 0.0
        return {
            "key": (n_f, 1 if (gate_met and trait_met) else 0, min(star_target, total_stars) if star_target > 0 else 0, round(sp_f_bonus, 2), total_stars),
            "combat_power": round(sp_f_bonus, 2),
            "total_stars": total_stars,
            "star_gate_met": gate_met,
            "trait_gate_met": trait_met,
            "feat_on_special": 0,
            "card_stars": [],
            "card_k_adj": [],
        }

    placed_cells = [pc[0] for pc in placed_cards]
    placed_specs = [pc[1] for pc in placed_cards]
    placed_attrs = [sp["attr"] for sp in placed_specs]
    placed_mask = 0
    for ci in placed_cells:
        placed_mask |= 1 << ci

    raw_stars = [0] * m
    card_k_adj = [0] * m
    card_adj_f_indices: list[list[int]] = []

    for i in range(m):
        ci = placed_cells[i]
        bit = 1 << ci
        sp = placed_specs[i]
        adj_f = [fi for fi in range(n_f) if blk_adjs[fi] & bit]
        k_adj = len(adj_f)
        card_k_adj[i] = k_adj
        card_adj_f_indices.append(adj_f)

        max_will = max((fighter_blocks[fi][2] for fi in adj_f), default=0)
        max_logic = max((fighter_blocks[fi][3] for fi in adj_f), default=0)
        max_sense = max((fighter_blocks[fi][4] for fi in adj_f), default=0)
        stat_max = {"will": max_will, "logic": max_logic, "sense": max_sense}
        row_other_mask = _ROW_MASK[ci // W] & placed_mask & ~bit
        col_other_mask = _COL_MASK[ci % W] & placed_mask & ~bit
        adj4_other_mask = _ADJ[ci] & placed_mask
        nbr8_other_mask = _NBR8[ci] & placed_mask

        for rule in sp["rules"]:
            op = rule.get("op")
            tgt = str(rule.get("target") or "self")
            st_val = int(rule.get("stars") or 0)

            if op == "base_level":
                delta = int(rule.get("base_const") or 0) + int(rule.get("per_level") or 1) * sp["level"]
                raw_stars[i] += delta
            elif op == "always":
                _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
            elif op == "special_cell":
                if special_mask & bit:
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
            elif op == "adj_fighter_any":
                if k_adj >= int(rule.get("min_fighters") or 1):
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
            elif op == "adj_fighter_exact":
                if k_adj == int(rule.get("count", 1)):
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
            elif op == "adj_fighter_count":
                if k_adj > 0:
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val * k_adj, placed_cells, placed_attrs)
            elif op in ("same_row_other", "same_col_other", "adj4_cards", "nbr8_cards"):
                mask_q = (
                    row_other_mask if op == "same_row_other"
                    else (col_other_mask if op == "same_col_other"
                          else (adj4_other_mask if op == "adj4_cards" else nbr8_other_mask))
                )
                want_a = str(rule.get("attr") or "*")
                mode_s = str(rule.get("mode") or "exists")
                if mode_s == "all_attr":
                    all_ok = True
                    for j, cj in enumerate(placed_cells):
                        if (mask_q & (1 << cj)) and placed_attrs[j] != want_a:
                            all_ok = False
                            break
                    if all_ok:
                        _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
                    continue
                if want_a in ("", "*"):
                    cnt = mask_q.bit_count()
                else:
                    cnt = 0
                    for j, cj in enumerate(placed_cells):
                        if (mask_q & (1 << cj)) and placed_attrs[j] == want_a:
                            cnt += 1
                if mode_s == "exact":
                    if cnt == int(rule.get("count", 0)):
                        _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
                elif mode_s == "per_card":
                    cap_c = int(rule.get("cap") or 99)
                    if cnt > 0:
                        _apply_target_stars(raw_stars, i, ci, tgt, st_val * min(cnt, cap_c), placed_cells, placed_attrs)
                else:
                    if cnt >= int(rule.get("min_count") or 1):
                        _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
            elif op == "adj_fighter_stat_gte":
                if k_adj > 0 and stat_max.get(str(rule.get("stat") or "will"), 0) >= int(rule.get("threshold") or 0):
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
            elif op == "adj_fighter_stat_per":
                step = max(1, int(rule.get("step") or 1))
                if k_adj > 0:
                    k_mult = stat_max.get(str(rule.get("stat") or "logic"), 0) // step
                    if k_mult > 0:
                        _apply_target_stars(raw_stars, i, ci, tgt, st_val * k_mult, placed_cells, placed_attrs)
            elif op == "team_stat_gte":
                if team_sense >= int(rule.get("threshold") or 0):
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val, placed_cells, placed_attrs)
            elif op == "team_stat_per":
                step = max(1, int(rule.get("step") or 1))
                k_mult = team_sense // step
                if k_mult > 0:
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val * k_mult, placed_cells, placed_attrs)
            elif op == "box_stat_per":
                step = max(1, int(rule.get("step") or 1))
                k_mult = box_logic // step
                if k_mult > 0:
                    _apply_target_stars(raw_stars, i, ci, tgt, st_val * k_mult, placed_cells, placed_attrs)

        # Official 5 Core Box per-card star bonuses (plus二测 三角进攻 +10★)
        if "三角进攻" in box_name:
            if placed_attrs[i] in ("会心", "闪避"):
                tri_bonus = box_logic // 240
                if tri_bonus > 0:
                    raw_stars[i] += tri_bonus
            if n_f >= 3 and k_adj >= 2:
                raw_stars[i] += 10
        elif "村好剑" in box_name or "聚光灯" in box_name:
            if k_adj >= 1:
                w_bonus = max_will // 200
                if w_bonus > 0:
                    raw_stars[i] += w_bonus
        elif "区域骑士" in box_name:
            if placed_attrs[i] in ("破招", "格挡"):
                qk_bonus = min(5, team_sense // 300)
                if qk_bonus > 0:
                    raw_stars[i] += qk_bonus
            if n_f >= 2 and (special_mask & bit):
                raw_stars[i] += 4
        elif "合锋破阵" in box_name:
            if placed_attrs[i] in ("破招", "格挡"):
                hf_bonus = team_sense // 300
                if hf_bonus > 0:
                    raw_stars[i] += hf_bonus

    # Clamp each card strictly to its quality star cap; add 3★ per deployed fighter
    card_stars = [min(placed_specs[i]["star_cap"], max(0, raw_stars[i])) for i in range(m)]
    total_stars = base_fighter_stars + sum(card_stars)

    # Track trait cards placed on special cells (for 激活X条心得卡特性 objectives)
    feat_on_special = sum(
        1 for i in range(m)
        if (special_mask & (1 << placed_cells[i])) and placed_specs[i]["has_trait"]
    )

    # Calibrated real fighter combat power (aligned with Formula.综合能力 diminishing-returns curve)
    slot_weights = _SLOT_WEIGHTS_1 if "聚光灯" in box_name else _SLOT_WEIGHTS_3
    per_star_scale = 2 if ("聚光灯" in box_name and n_f == 1) else 1
    star_atk_base = per_star_scale * total_stars
    star_hp_base = 15 * per_star_scale * total_stars
    team_hp_extra = (30 * min(50, total_stars) + 60 * max(0, total_stars - 50)) if "区域骑士" in box_name else 0

    combat_power = team_hp_extra * 0.015
    active_traits: set[str] = set()
    adj_attr_counts: dict[str, int] = {}

    for fi in range(n_f):
        fw = slot_weights[fi] if fi < len(slot_weights) else 0.85
        atk_pct = 0.0
        hp_pct = 0.0
        onfield_pct = 0.0
        assist_pct = 0.0
        pen_pct = 0.0
        pos_pct = 0.0
        syn_pct = 0.0
        heal_pct = 0.0
        c_stats = {"破招": 0.0, "格挡": 0.0, "会心": 0.0, "闪避": 0.0}

        if blk_covers_sp[fi]:
            if "区域骑士" in box_name:
                onfield_pct += 20.0
            elif "合锋破阵" in box_name:
                assist_pct += 20.0
        if "三角进攻" in box_name and n_f >= 3:
            assist_pct += 20.0
        if "聚光灯" in box_name and n_f == 1:
            onfield_pct += total_stars * 0.1

        for i in range(m):
            if fi not in card_adj_f_indices[i]:
                continue
            sp = placed_specs[i]
            a = sp["attr"]
            if a in _COMBAT_ATTRS:
                adj_attr_counts[a] = adj_attr_counts.get(a, 0) + 1
                add_c = float(total_stars)
                if "村好剑" in box_name and n_f >= 3 and counter_attr and a == counter_attr:
                    add_c *= 1.25
                c_stats[a] += add_c
            lm = sp.get("level_mods") or {}
            if lm:
                atk_pct += float(lm.get("攻击%") or 0.0)
                hp_pct += float(lm.get("抗压%") or 0.0)
                onfield_pct += float(lm.get("驻场加成%") or 0.0)
                assist_pct += float(lm.get("连携加成%") or 0.0)
                pen_pct += float(lm.get("抗压穿透%") or 0.0)
                pos_pct += float(lm.get("积极%") or 0.0)
                syn_pct += float(lm.get("协同%") or 0.0)
                heal_pct += float(lm.get("治疗效果%") or 0.0)
            else:
                atk_pct += float(sp["stat_pct_sum"]) * 0.35
                hp_pct += float(sp["stat_pct_sum"]) * 0.35
            if sp["has_trait"] and sp["name"]:
                active_traits.add(sp["name"])

        atk_eff = (60.0 + star_atk_base) * (1.0 + atk_pct / 100.0)
        hp_eff = (480.0 + star_hp_base) * (1.0 + hp_pct / 100.0)
        chances = sum(
            (1.28 if (counter_attr and k == counter_attr) else (1.08 if (k in preferred_attrs) else 1.0))
            * (xv / (xv + 2400.0))
            for k, xv in c_stats.items()
        )
        raw_u = (
            3.0 * hp_eff
            + 30.0 * atk_eff
            + 17500.0 * chances
            + 170.0 * (onfield_pct / 100.0)
            + 110.0 * (assist_pct / 100.0)
            + 95.0 * (pen_pct / 100.0)
            + 85.0 * (syn_pct / 100.0)
            + 65.0 * (pos_pct / 100.0)
            + 60.0 * (heal_pct / 100.0)
        )
        combat_power += fw * (raw_u / 10.0)

    # Small tiebreak reward for active traits and trait cards on special cells
    combat_power += len(active_traits) * (16.0 * (1.0 + box_logic / 800.0)) + feat_on_special * 14.0

    # BO3 non-replacement strategy depth bonus (at least 2 distinct attrs covered)
    sorted_ac = sorted(adj_attr_counts.values(), reverse=True)
    if len(sorted_ac) >= 2 and sorted_ac[0] >= 2 and sorted_ac[1] >= 1:
        combat_power += 25.0

    star_gate_met = (star_target <= 0) or (total_stars >= star_target)
    trait_gate_met = (trait_target <= 0) or (feat_on_special >= trait_target)
    gates_ok = 1 if (star_gate_met and trait_gate_met) else 0
    star_gate_prog = star_target if star_gate_met else total_stars
    key = (n_f, gates_ok, star_gate_prog, round(combat_power, 2), total_stars)
    return {
        "key": key,
        "combat_power": round(combat_power, 2),
        "total_stars": total_stars,
        "star_gate_met": star_gate_met,
        "trait_gate_met": trait_gate_met,
        "feat_on_special": feat_on_special,
        "card_stars": card_stars,
        "card_k_adj": card_k_adj,
    }


# ---------------------------------------------------------------------------
# Hand-driven Steiner Tree & Anytime QAP Local Search
# ---------------------------------------------------------------------------

def _extract_live_masks(core_box_state: dict[str, Any]) -> tuple[int, int, bool]:
    cells = core_box_state.get("cells")
    if not isinstance(cells, list) or len(cells) != H:
        return 0, 0, False
    unlocked = 0
    special = 0
    for r in range(H):
        row = cells[r]
        if not isinstance(row, list) or len(row) != W:
            return 0, 0, False
        for c in range(W):
            cell = row[c]
            if not isinstance(cell, dict):
                continue
            bit = 1 << (r * W + c)
            st = str(cell.get("state") or "").lower()
            is_un = bool(cell.get("unlocked")) or st in ("unlocked", "empty", "card", "mecha", "special_unlocked")
            is_sp = bool(cell.get("special") or cell.get("is_special")) or "special" in st
            if is_un:
                unlocked |= bit
            if is_sp:
                special |= bit
    return unlocked, special, True


def _match_preset(core_box_name: str, gamedata: dict[str, Any], mode_type: str) -> tuple[str, int, int, list[str], int]:
    boxes = gamedata.get("core_boxes") if isinstance(gamedata, dict) else {}
    if not isinstance(boxes, dict):
        boxes = {}
    chosen = ""
    raw_name = (core_box_name or "").strip().strip("《》")
    for k in boxes:
        if k and (k in raw_name or raw_name in k):
            chosen = k
            break
    if not chosen:
        chosen = "三角进攻" if "三角进攻" in boxes else next(iter(boxes.keys()), "三角进攻")
    entry = boxes.get(chosen, {}) if isinstance(boxes.get(chosen), dict) else {}
    rows = entry.get("pvp_rows") if (mode_type == "pvp" and entry.get("pvp_rows")) else entry.get("pve_rows")
    if not isinstance(rows, list) or len(rows) != H:
        rows = [
            "#  #* #  #  #* #",
            "#  #  #* #* #  #",
            "#  #* 0  0  #* #",
            "#  #* 0  0  #* #",
            "#* #  #  #  #  #*",
            "#  #* #  #  #* #",
        ]
    unlocked, special = parse_preset_rows(rows)
    pref = [str(a) for a in (entry.get("preferred_attrs") or []) if a]
    max_slots = int(entry.get("max_slots") or (1 if "聚光灯" in chosen else 3))
    return chosen, unlocked, special, pref, max_slots


def _grow_mask_variant(
    base_mask: int,
    blk_indices: tuple[int, ...],
    required_added_mask: int,
    k_budget: int,
    special_mask: int,
    box_name: str,
    variant: int,
    prof: dict[str, Any],
) -> tuple[int, list[int]]:
    block_union = 0
    blk_adjs: list[int] = []
    for bi in blk_indices:
        block_union |= _BLOCKS[bi][2]
        blk_adjs.append(_BLOCKS[bi][3])

    cur_mask = base_mask | required_added_mask
    added_extra: list[int] = []
    need_cnt = required_added_mask.bit_count()
    k_rem = min(max(0, k_budget - need_cnt), (_FULL_MASK & ~cur_mask).bit_count())

    for _ in range(k_rem):
        cand_mask = _expand_neighbors(cur_mask) & ~cur_mask
        if not cand_mask:
            break
        card_cur = cur_mask & ~block_union
        best_idx = -1
        best_val = -10**9
        cm = cand_mask
        while cm:
            b = cm & -cm
            cm ^= b
            idx = b.bit_length() - 1
            k_adj = sum(1 for adj in blk_adjs if adj & b)
            is_sp = bool(special_mask & b)
            r, c = idx // W, idx % W

            val = (1000 if k_adj >= 1 else 0) + max(0, k_adj - 1) * 480 + (340 if is_sp else 0)
            if "三角进攻" in box_name and k_adj >= 2:
                val += 1150
            elif ("区域骑士" in box_name or "合锋破阵" in box_name) and is_sp:
                val += 760
            elif prof["has_sp"] and is_sp:
                val += 320

            nbr8_c = (_NBR8[idx] & card_cur).bit_count()
            adj4_c = (_ADJ[idx] & card_cur).bit_count()
            row_c = (_ROW_MASK[r] & card_cur).bit_count()
            col_c = (_COL_MASK[c] & card_cur).bit_count()

            if variant == 1 and (prof["has_col"] or prof["has_row"]):
                val += (120 if prof["has_col"] else 40) * col_c + (120 if prof["has_row"] else 40) * row_c
            elif variant == 2 or (prof["has_nbr8"] and not prof["has_iso"]):
                val += 95 * nbr8_c + 65 * adj4_c
            elif variant == 3 or prof["has_iso"]:
                # Spread out slightly when hand holds isolation / exact-1 cards
                val += (120 if adj4_c == 0 else -45 * adj4_c) + 15 * row_c + 15 * col_c
            else:
                val += 35 * nbr8_c + 25 * adj4_c + 20 * (row_c + col_c)

            val += max(0, 6 - (abs(2 * r - 5) + abs(2 * c - 5)))
            if val > best_val:
                best_val = val
                best_idx = idx
        if best_idx < 0:
            break
        cur_mask |= 1 << best_idx
        added_extra.append(best_idx)

    added_all: list[int] = []
    rm = required_added_mask
    while rm:
        b = rm & -rm
        rm ^= b
        added_all.append(b.bit_length() - 1)
    added_all.extend(added_extra)
    return cur_mask, added_all


def _enumerate_connected_regions(start_mask: int, req_mask: int, target_size: int, limit: int = 48) -> list[int]:
    """Generate unique 4-connected region masks containing (start_mask | req_mask) via BFS frontier + sibling blocking."""
    seed = start_mask | req_mask
    seed_cnt = seed.bit_count()
    need_left = target_size - seed_cnt
    if need_left < 0:
        return []
    if need_left == 0:
        return [seed] if is_connected(seed) else []
    results: list[int] = []
    seen_out: set[int] = set()

    def _visit(cur_req: int, blocked: int, left: int) -> None:
        if len(results) >= limit:
            return
        # BFS from start_mask (or seed LSB when start_mask empty) through unblocked cells
        root = start_mask if start_mask else (cur_req & -cur_req)
        reached = root
        queue_mask = root
        front_mask = 0
        while queue_mask:
            nxt = _expand_neighbors(queue_mask) & ~reached & ~blocked
            if not nxt:
                break
            take_req = nxt & cur_req
            front_mask |= nxt & ~cur_req
            reached |= take_req
            queue_mask = take_req
        if left == 0:
            if reached == cur_req and cur_req.bit_count() == target_size and cur_req not in seen_out:
                seen_out.add(cur_req)
                results.append(cur_req)
            return
        # Build front list sorted slightly toward center for stronger early candidates
        fm = front_mask
        if fm == 0:
            return
        front: list[int] = []
        while fm:
            b = fm & -fm
            fm ^= b
            front.append(b.bit_length() - 1)
        avail = (_FULL_MASK & ~cur_req & ~blocked).bit_count()
        if avail < left:
            return
        cur_blocked = blocked
        for idx in front:
            if len(results) >= limit or avail < left:
                break
            bit = 1 << idx
            _visit(cur_req | bit, cur_blocked, left - 1)
            cur_blocked |= bit
            avail -= 1

    _visit(seed, 0, need_left)
    return results


def _build_fighter_blocks(
    blk_indices: tuple[int, ...],
    final_mask: int,
    special_mask: int,
    ranked_members: list[tuple[str, int, int, int]],
    box_name: str = "",
) -> list[tuple[str, int, int, int, int]]:
    sp_fighter_box = ("区域骑士" in box_name) or ("合锋破阵" in box_name)
    scored: list[tuple[int, int, int]] = []
    for bi in blk_indices:
        bm, ba = _BLOCKS[bi][2], _BLOCKS[bi][3] & final_mask
        cov_sp = 1 if (sp_fighter_box and (bm & special_mask)) else 0
        val = ba.bit_count() * 10 + (ba & special_mask).bit_count() * 8 + cov_sp * 26
        scored.append((val, bi, -_BLOCKS[bi][0] * 10 - _BLOCKS[bi][1]))
    scored.sort(reverse=True)
    out: list[tuple[str, int, int, int, int]] = []
    for pos, (_, bi, _) in enumerate(scored):
        if pos < len(ranked_members):
            nm, w, l, s = ranked_members[pos]
        else:
            nm, w, l, s = (f"主力{pos + 1}", 250, 200, 150)
        out.append((nm, bi, w, l, s))
    return out


def _qap_place_cards(
    box_name: str,
    preferred_attrs: list[str],
    special_mask: int,
    fighter_blocks: list[tuple[str, int, int, int, int]],
    card_cells: list[int],
    specs: list[dict[str, Any]],
    team_sense: int,
    *,
    star_target: int = 0,
    counter_attr: str = "",
    trait_target: int = 0,
    deadline: float = 0.0,
) -> tuple[list[tuple[int, dict[str, Any]]], dict[str, Any]]:
    """Constructive QAP + 2-opt swap + bench replacement + card-omission local search."""
    if not card_cells or not specs:
        ev = evaluate_board(
            box_name, preferred_attrs, special_mask, fighter_blocks, [], team_sense,
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
        )
        return [], ev

    # Sort specs so high-leverage/radiation/multi-rule cards enter first
    ordered_specs = sorted(
        specs,
        key=lambda sp: (
            sum(2 if r.get("op") in ("always", "nbr8_cards", "same_col_other", "same_row_other", "adj4_cards") else 1 for r in sp["rules"]),
            sp["star_cap"],
            sp["level"],
            sp["stat_pct_sum"],
        ),
        reverse=True,
    )
    cap_slots = len(card_cells)
    n_s = len(ordered_specs)

    # Order cells by fighter-adjacency + special + 8-neighbor density
    blk_adjs = [_BLOCKS[fb[1]][3] for fb in fighter_blocks]
    card_mask = 0
    for ci in card_cells:
        card_mask |= 1 << ci
    ordered_cells = sorted(
        card_cells,
        key=lambda ci: (
            sum(1 for a in blk_adjs if a & (1 << ci)),
            1 if (special_mask & (1 << ci)) else 0,
            (_NBR8[ci] & card_mask).bit_count(),
        ),
        reverse=True,
    )

    placed: list[tuple[int, dict[str, Any]]] = []
    used_cell_set: set[int] = set()
    used_spec_indices: set[int] = set()

    # Constructive QAP: pick best free cell (or skip when omission already improves score)
    limit_k = min(cap_slots, n_s)
    for si in range(limit_k):
        sp = ordered_specs[si]
        free_cells = [ci for ci in ordered_cells if ci not in used_cell_set]
        if not free_cells:
            break
        if len(free_cells) == 1:
            best_cell = free_cells[0]
        else:
            best_cell = free_cells[0]
            best_key = None
            for ci in free_cells:
                trial = placed + [(ci, sp)]
                ev = evaluate_board(
                    box_name, preferred_attrs, special_mask, fighter_blocks, trial, team_sense,
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
                )
                if best_key is None or ev["key"] > best_key:
                    best_key = ev["key"]
                    best_cell = ci
        placed.append((best_cell, sp))
        used_cell_set.add(best_cell)
        used_spec_indices.add(si)

    cur_ev = evaluate_board(
        box_name, preferred_attrs, special_mask, fighter_blocks, placed, team_sense,
        star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
    )

    # Anytime 2-opt swap + empty-cell move + equivalence-deduped bench swap + card omission
    now_ok = lambda: (deadline <= 0.0 or time.perf_counter() < deadline)
    empty_cells = [ci for ci in ordered_cells if ci not in used_cell_set]
    unplaced_idx = [si for si in range(n_s) if si not in used_spec_indices]

    improved = True
    passes = 0
    while improved and passes < 4 and now_ok():
        improved = False
        passes += 1
        # 1) Pairwise swaps between distinct (name, level) placed cards
        lp = len(placed)
        for i in range(lp):
            if not now_ok():
                break
            ci, si = placed[i]
            sig_i = (si["name"], si["level"])
            for j in range(i + 1, lp):
                cj, sj = placed[j]
                if sig_i == (sj["name"], sj["level"]):
                    continue
                placed[i] = (ci, sj)
                placed[j] = (cj, si)
                ev = evaluate_board(
                    box_name, preferred_attrs, special_mask, fighter_blocks, placed, team_sense,
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
                )
                if ev["key"] > cur_ev["key"]:
                    cur_ev = ev
                    improved = True
                    ci, si = placed[i]
                    sig_i = (si["name"], si["level"])
                else:
                    placed[i] = (ci, si)
                    placed[j] = (cj, sj)
        # 2) Move placed card to empty unlocked cell (if more cells than cards)
        if empty_cells and now_ok():
            for i in range(len(placed)):
                if not now_ok():
                    break
                ci, si = placed[i]
                for ei in range(len(empty_cells)):
                    ec = empty_cells[ei]
                    placed[i] = (ec, si)
                    ev = evaluate_board(
                        box_name, preferred_attrs, special_mask, fighter_blocks, placed, team_sense,
                        star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
                    )
                    if ev["key"] > cur_ev["key"]:
                        cur_ev = ev
                        empty_cells[ei] = ci
                        ci = ec
                        improved = True
                    else:
                        placed[i] = (ci, si)
        # 3) Swap placed card with bench unplaced card (deduped by (name, level) equivalence bucket)
        if unplaced_idx and now_ok():
            for i in range(len(placed)):
                if not now_ok():
                    break
                ci, si = placed[i]
                seen_bench_sig: set[tuple[str, int]] = {(si["name"], si["level"])}
                for ui_pos in range(len(unplaced_idx)):
                    usi = unplaced_idx[ui_pos]
                    cand_sp = ordered_specs[usi]
                    bsig = (cand_sp["name"], cand_sp["level"])
                    if bsig in seen_bench_sig:
                        continue
                    seen_bench_sig.add(bsig)
                    placed[i] = (ci, cand_sp)
                    ev = evaluate_board(
                        box_name, preferred_attrs, special_mask, fighter_blocks, placed, team_sense,
                        star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
                    )
                    if ev["key"] > cur_ev["key"]:
                        cur_ev = ev
                        old_idx = next((idx for idx, sp0 in enumerate(ordered_specs) if sp0 is si), -1)
                        si = cand_sp
                        if old_idx >= 0:
                            unplaced_idx[ui_pos] = old_idx
                        improved = True
                    else:
                        placed[i] = (ci, si)
        # 4) Card Omission Pass: deliberately leave cells blank if isolation/pure-col yields higher key
        if len(placed) >= 2 and now_ok():
            idx_o = len(placed) - 1
            while idx_o >= 0 and len(placed) >= 1 and now_ok():
                removed_c, removed_s = placed.pop(idx_o)
                ev_o = evaluate_board(
                    box_name, preferred_attrs, special_mask, fighter_blocks, placed, team_sense,
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
                )
                if ev_o["key"] > cur_ev["key"]:
                    cur_ev = ev_o
                    empty_cells.append(removed_c)
                    old_idx = next((idx for idx, sp0 in enumerate(ordered_specs) if sp0 is removed_s), -1)
                    if old_idx >= 0:
                        unplaced_idx.append(old_idx)
                    improved = True
                else:
                    placed.insert(idx_o, (removed_c, removed_s))
                idx_o -= 1

    return placed, cur_ev


def _candidate_blk_combos(base_mask: int, k_budget: int, target_b: int, special_mask: int, box_name: str) -> list[tuple[int, tuple[int, ...], int]]:
    if base_mask.bit_count() + k_budget < target_b * 4:
        return []
    feasible: list[int] = [bi for bi, (_, _, bm, _, _) in enumerate(_BLOCKS) if (bm & ~base_mask).bit_count() <= k_budget]
    if len(feasible) < target_b:
        return []
    sp_fighter_box = ("区域骑士" in box_name) or ("合锋破阵" in box_name)

    cands: list[tuple[int, tuple[int, ...], int]] = []
    if target_b == 1:
        for bi in feasible:
            bm = _BLOCKS[bi][2]
            need_m = bm & ~base_mask
            if need_m.bit_count() > k_budget:
                continue
            bridge = _connect_all_bridge(base_mask, bm)
            if bridge < 0:
                continue
            req = need_m | (bridge & ~base_mask)
            if req.bit_count() <= k_budget:
                cov = 1200 if (sp_fighter_box and (bm & special_mask)) else 0
                pot = cov + (_BLOCKS[bi][3] & special_mask).bit_count() * 400 - req.bit_count() * 100
                cands.append((pot, (bi,), req))
    elif target_b == 2:
        for ip, b1 in enumerate(feasible):
            m1, a1 = _BLOCKS[b1][2], _BLOCKS[b1][3]
            for b2 in feasible[ip + 1:]:
                m2, a2 = _BLOCKS[b2][2], _BLOCKS[b2][3]
                if m1 & m2:
                    continue
                union = m1 | m2
                need_m = union & ~base_mask
                if need_m.bit_count() > k_budget:
                    continue
                bridge = _connect_all_bridge(base_mask, union)
                if bridge < 0:
                    continue
                req = need_m | (bridge & ~base_mask)
                if req.bit_count() <= k_budget:
                    shared = (a1 & a2 & ~union).bit_count()
                    sp_adj = ((a1 | a2) & ~union & special_mask).bit_count()
                    cov = ((1100 if (m1 & special_mask) else 0) + (1100 if (m2 & special_mask) else 0)) if sp_fighter_box else 0
                    pot = cov + shared * (1400 if "三角进攻" in box_name else 600) + sp_adj * (900 if "区域骑士" in box_name else 350) - req.bit_count() * 120
                    cands.append((pot, (b1, b2), req))
    else:
        n_fb = len(feasible)
        for i in range(n_fb):
            b1 = feasible[i]
            m1, a1 = _BLOCKS[b1][2], _BLOCKS[b1][3]
            for j in range(i + 1, n_fb):
                b2 = feasible[j]
                m2, a2 = _BLOCKS[b2][2], _BLOCKS[b2][3]
                if m1 & m2:
                    continue
                u12 = m1 | m2
                if (u12 & ~base_mask).bit_count() > k_budget:
                    continue
                for k in range(j + 1, n_fb):
                    b3 = feasible[k]
                    m3, a3 = _BLOCKS[b3][2], _BLOCKS[b3][3]
                    if u12 & m3:
                        continue
                    union = u12 | m3
                    need_m = union & ~base_mask
                    if need_m.bit_count() > k_budget:
                        continue
                    bridge = _connect_all_bridge(base_mask, union)
                    if bridge < 0:
                        continue
                    req = need_m | (bridge & ~base_mask)
                    if req.bit_count() <= k_budget:
                        shared = ((a1 & a2) | (a1 & a3) | (a2 & a3)) & ~union
                        sp_adj = ((a1 | a2 | a3) & ~union & special_mask).bit_count()
                        cov = ((1000 if (m1 & special_mask) else 0) + (1000 if (m2 & special_mask) else 0) + (1000 if (m3 & special_mask) else 0)) if sp_fighter_box else 0
                        pot = cov + shared.bit_count() * (1600 if "三角进攻" in box_name else 650) + sp_adj * (950 if "区域骑士" in box_name else 350) - req.bit_count() * 100
                        cands.append((pot, (b1, b2, b3), req))

    cands.sort(key=lambda x: x[0], reverse=True)
    return cands[:8]


def _extract_ranked_members_and_sense(current_run: dict[str, Any], gamedata: dict[str, Any]) -> tuple[list[tuple[str, int, int, int]], int]:
    members = list(current_run.get("members") or []) if isinstance(current_run, dict) else []
    mstats = current_run.get("member_stats") if isinstance(current_run, dict) and isinstance(current_run.get("member_stats"), dict) else {}
    chars_db = gamedata.get("characters") if isinstance(gamedata, dict) and isinstance(gamedata.get("characters"), dict) else {}

    rows: list[tuple[str, int, int, int]] = []
    for nm in members:
        st = mstats.get(nm, {}) if isinstance(mstats.get(nm), dict) else {}
        ch = chars_db.get(nm, {}) if isinstance(chars_db.get(nm), dict) else {}
        base_s = ch.get("base_stats") if isinstance(ch.get("base_stats"), dict) else {}
        w = int(st.get("will") or base_s.get("will") or 220)
        l = int(st.get("logic") or base_s.get("logic") or 180)
        s = int(st.get("sense") or base_s.get("sense") or 150)
        rows.append((nm, w, l, s))

    rows.sort(key=lambda t: (t[1] + t[2]), reverse=True)
    lock_xt = bool(current_run.get("slot1_lock_xingtong")) or (
        "精诚合作" in str(current_run.get("intel_note") or "")
        or "精诚合作" in str(current_run.get("story_status") or "")
    )
    if lock_xt:
        xt_idx = next((i for i, t in enumerate(rows) if t[0] == "星瞳"), -1)
        if xt_idx > 0:
            rows.insert(0, rows.pop(xt_idx))

    team_sense = sum(t[3] for t in rows) if rows else 0
    return rows, team_sense


def extract_board_and_bag_specs(
    core_box_state: dict[str, Any],
    current_run: dict[str, Any],
    gamedata: dict[str, Any],
    *,
    exclude_in_cart: bool = False,
) -> list[dict[str, Any]]:
    """Collect bench bag_cards plus board-resident equipped cards from 6x6 cells."""
    cards_db = gamedata.get("cards") if isinstance(gamedata, dict) and isinstance(gamedata.get("cards"), dict) else {}
    specs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    used_names_count: dict[str, int] = {}

    bag_raw = core_box_state.get("bag_cards") if isinstance(core_box_state, dict) else None
    if isinstance(bag_raw, list):
        for idx, c in enumerate(bag_raw):
            if not isinstance(c, dict) or not str(c.get("name") or "").strip():
                continue
            if exclude_in_cart and c.get("in_cart"):
                continue
            nm = str(c["name"]).strip()
            cid = str(c.get("cid") or f"{nm}#{idx}")
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            used_names_count[nm] = used_names_count.get(nm, 0) + 1
            specs.append(resolve_card_spec({**c, "cid": cid}, cards_db))

    # Build pool of unused known cards from current_run (owned_cards / relay_cards) to match board tiles
    pool: list[dict[str, Any]] = []
    if isinstance(current_run, dict):
        for src_k in ("owned_cards", "relay_cards"):
            src_list = current_run.get(src_k)
            if isinstance(src_list, list):
                for c in src_list:
                    if isinstance(c, dict) and str(c.get("name") or "").strip():
                        nm = str(c["name"]).strip()
                        if used_names_count.get(nm, 0) > 0:
                            used_names_count[nm] -= 1
                            continue
                        pool.append(c)

    # Scan 6x6 cells for equipped board-resident cards (state == "card")
    cells = core_box_state.get("cells") if isinstance(core_box_state, dict) else None
    if isinstance(cells, list) and len(cells) == H:
        for r in range(H):
            row = cells[r]
            if not isinstance(row, list) or len(row) != W:
                continue
            for c_idx in range(W):
                cell = row[c_idx]
                if not isinstance(cell, dict):
                    continue
                if str(cell.get("state") or "").lower() != "card":
                    continue
                c_name = str(cell.get("card") or "").strip()
                c_attr = str(cell.get("attr") or "").strip()
                cid = f"board_{r}_{c_idx}"
                if c_name:
                    specs.append(resolve_card_spec({"name": c_name, "attr": c_attr, "cid": cid}, cards_db))
                    continue
                # Match an unused owned/relay card by attr if available
                match_pos = -1
                if c_attr:
                    match_pos = next(
                        (pi for pi, pc in enumerate(pool) if str(pc.get("attr") or (cards_db.get(str(pc.get("name") or "").strip(), {}) or {}).get("attr") or "") == c_attr),
                        -1,
                    )
                if match_pos == -1 and pool and not c_attr:
                    match_pos = 0
                if match_pos >= 0:
                    matched_c = pool.pop(match_pos)
                    specs.append(resolve_card_spec({**matched_c, "cid": cid}, cards_db))
                else:
                    synth = resolve_card_spec(
                        {"name": f"在盘{c_attr or '心得'}卡", "attr": c_attr, "quality": "蓝", "level": 2, "cid": cid},
                        cards_db,
                    )
                    synth["formula_known"] = True
                    specs.append(synth)

    # Fallback: if neither bag_cards nor board cells yielded any card, fall back to owned_cards
    if not specs and isinstance(current_run, dict) and isinstance(current_run.get("owned_cards"), list):
        for idx, c in enumerate(current_run["owned_cards"]):
            if isinstance(c, dict) and str(c.get("name") or "").strip():
                nm = str(c["name"]).strip()
                cid = str(c.get("cid") or f"{nm}#{idx}")
                if cid not in seen_ids:
                    seen_ids.add(cid)
                    specs.append(resolve_card_spec({**c, "cid": cid}, cards_db))
    return specs


def _collect_card_specs(core_box_state: dict[str, Any], current_run: dict[str, Any], gamedata: dict[str, Any]) -> list[dict[str, Any]]:
    return extract_board_and_bag_specs(core_box_state, current_run, gamedata, exclude_in_cart=False)


def _solve_from_mask_joint(
    base_mask: int,
    k_budget: int,
    target_b: int,
    special_mask: int,
    box_name: str,
    preferred_attrs: list[str],
    ranked_members: list[tuple[str, int, int, int]],
    specs: list[dict[str, Any]],
    team_sense: int,
    *,
    star_target: int = 0,
    counter_attr: str = "",
    trait_target: int = 0,
    time_budget_ms: float = 34.0,
) -> dict[str, Any]:
    deadline = time.perf_counter() + (time_budget_ms / 1000.0)
    prof = _hand_profile(specs)
    target_size = min(N, base_mask.bit_count() + max(0, k_budget))

    best_bundle: dict[str, Any] | None = None
    cached_states: list[tuple[int, list[int], list[tuple[str, int, int, int, int]], int]] = []

    for b in range(target_b, 0, -1):
        cands = _candidate_blk_combos(base_mask, k_budget, b, special_mask, box_name)
        if not cands:
            continue
        variants = (0, 1, 2, 3) if (k_budget > 0 and (prof["has_col"] or prof["has_row"] or prof["has_nbr8"] or prof["has_iso"])) else (0,)
        seen_masks: set[tuple[tuple[int, ...], int]] = set()
        for ci_pos, (_, blk_tuple, req_m) in enumerate(cands[:6]):
            if time.perf_counter() >= deadline and best_bundle is not None:
                break
            region_pairs: list[tuple[int, list[int]]] = []
            for var in variants:
                fm, added_all = _grow_mask_variant(base_mask, blk_tuple, req_m, k_budget, special_mask, box_name, var, prof)
                region_pairs.append((fm, added_all))
            # Add canonical BFS connected regions for small remaining unlock budgets
            rem_left = k_budget - req_m.bit_count()
            if ci_pos < 2 and 0 < rem_left <= 5 and time.perf_counter() < deadline:
                for fm_can in _enumerate_connected_regions(base_mask, req_m, target_size, limit=18):
                    add_m = fm_can & ~base_mask
                    added_can: list[int] = []
                    am = add_m
                    while am:
                        bit_a = am & -am
                        am ^= bit_a
                        added_can.append(bit_a.bit_length() - 1)
                    region_pairs.append((fm_can, added_can))

            blk_union = 0
            for bi in blk_tuple:
                blk_union |= _BLOCKS[bi][2]
            for final_m, added_all in region_pairs:
                if time.perf_counter() >= deadline and best_bundle is not None:
                    break
                sig = (blk_tuple, final_m)
                if sig in seen_masks:
                    continue
                seen_masks.add(sig)
                cm = final_m & ~blk_union
                card_cells: list[int] = []
                while cm:
                    bit = cm & -cm
                    cm ^= bit
                    card_cells.append(bit.bit_length() - 1)
                f_blocks = _build_fighter_blocks(blk_tuple, final_m, special_mask, ranked_members, box_name)
                placed, ev = _qap_place_cards(
                    box_name, preferred_attrs, special_mask, f_blocks, card_cells, specs, team_sense,
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, deadline=deadline,
                )
                cached_states.append((final_m, card_cells, f_blocks, special_mask))
                if best_bundle is None or ev["key"] > best_bundle["ev"]["key"]:
                    best_bundle = {
                        "mask": final_m,
                        "added": added_all,
                        "blocks": blk_tuple,
                        "fighter_blocks": f_blocks,
                        "placed": placed,
                        "ev": ev,
                        "fighters_fit": b,
                        "k_target": min(k_budget, (_FULL_MASK & ~base_mask).bit_count()),
                    }
        if best_bundle is not None:
            break

    if best_bundle is None:
        return {
            "mask": base_mask,
            "added": [],
            "blocks": (),
            "fighter_blocks": [],
            "placed": [],
            "ev": evaluate_board(
                box_name, preferred_attrs, special_mask, [], [], team_sense,
                star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
            ),
            "fighters_fit": 0,
            "k_target": k_budget,
            "cached_states": cached_states[:4],
        }
    best_bundle["cached_states"] = cached_states[:4]
    return best_bundle


def evaluate_cards_on_masks(
    box_name: str,
    preferred_attrs: list[str],
    cached_states: list[tuple[int, list[int], list[tuple[str, int, int, int, int]], int]],
    specs: list[dict[str, Any]],
    team_sense: int,
    *,
    star_target: int = 0,
    counter_attr: str = "",
    trait_target: int = 0,
    time_budget_ms: float = 5.0,
) -> dict[str, Any]:
    """Fast counterfactual board evaluation on cached Steiner masks (for Shop/Upgrade knapsack)."""
    deadline = time.perf_counter() + (time_budget_ms / 1000.0)
    best_ev: dict[str, Any] | None = None
    best_placed: list[tuple[int, dict[str, Any]]] = []
    best_state: tuple[int, list[int], list[tuple[str, int, int, int, int]], int] | None = None
    for st_tup in cached_states:
        final_m, card_cells, f_blocks, sp_mask = st_tup
        placed, ev = _qap_place_cards(
            box_name, preferred_attrs, sp_mask, f_blocks, card_cells, specs, team_sense,
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, deadline=deadline,
        )
        if best_ev is None or ev["key"] > best_ev["key"]:
            best_ev = ev
            best_placed = placed
            best_state = st_tup
        if time.perf_counter() >= deadline:
            break
    if best_ev is None:
        best_ev = evaluate_board(
            box_name, preferred_attrs, 0, [], [], team_sense,
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
        )
    return {"ev": best_ev, "placed": best_placed, "winning_state": best_state}


def _render_grid_lines(
    base_mask: int,
    added_cells: list[int],
    special_mask: int,
    fighter_placements: list[dict[str, Any]],
) -> list[str]:
    cell_tag: dict[int, str] = {}
    for fp in fighter_placements:
        r0, c0 = fp["r"] - 1, fp["c"] - 1
        tag = f"0{fp['slot']}"
        for dr in (0, 1):
            for dc in (0, 1):
                cell_tag[(r0 + dr) * W + (c0 + dc)] = tag
    added_set = set(added_cells)
    lines = ["   1  2  3  4  5  6"]
    for r in range(H):
        toks: list[str] = []
        for c in range(W):
            idx = r * W + c
            bit = 1 << idx
            if idx in cell_tag:
                toks.append(cell_tag[idx])
            elif idx in added_set:
                toks.append("星" if (special_mask & bit) else "开")
            elif base_mask & bit:
                toks.append("星" if (special_mask & bit) else "空")
            elif special_mask & bit:
                toks.append("特")
            else:
                toks.append("..")
        lines.append(f"{r + 1} " + " ".join(toks))
    lines.append("图例: 01-03=角色 开=解锁 星=解锁特 空=已开 特=未开特 ..=未开")
    return lines


def build_board_layout_payload(
    box_name: str,
    pred_stars: int,
    suggest_reset: bool,
    unlock_count: int,
    unlock_k_target: int,
    fighter_placements: list[dict[str, Any]],
    card_placements: list[dict[str, Any]],
    base_mask: int,
    added_cells: list[int],
    special_mask: int,
) -> dict[str, Any]:
    """Build structured 6x6 board layout payload for native QPainter CoreBoxBoardWidget."""
    return {
        "box_name": str(box_name or ""),
        "pred_stars": int(pred_stars or 0),
        "suggest_reset": bool(suggest_reset),
        "unlock_count": int(unlock_count or 0),
        "unlock_k_target": int(unlock_k_target or 0),
        "fighters": [
            {"slot": int(f["slot"]), "name": str(f["name"]), "r": int(f["r"]), "c": int(f["c"])}
            for f in fighter_placements
        ],
        "cards": [
            {
                "name": str(cp["name"]),
                "attr": str(cp.get("attr") or ""),
                "level": int(cp.get("level") or 1),
                "r": int(cp["r"]),
                "c": int(cp["c"]),
                "stars": int(cp.get("stars") or 0),
            }
            for cp in card_placements
        ],
        "base_mask": int(base_mask),
        "added_cells": [int(x) for x in added_cells],
        "special_mask": int(special_mask),
    }


def _format_bundle_output(
    chosen_sol: dict[str, Any],
    chosen_base: int,
    special_mask: int,
    box_name: str,
    target_b: int,
    suggest_reset: bool,
    star_target: int,
    alt_box_tip: dict[str, Any] | None,
    t0: float,
    spent_plus_k: int = 0,
) -> dict[str, Any]:
    ev = chosen_sol["ev"]
    order = order_of(chosen_base, chosen_sol["added"])

    fighter_placements: list[dict[str, Any]] = []
    blk_adjs: list[int] = []
    for slot_i, (nm, bi, w, l, s) in enumerate(chosen_sol["fighter_blocks"]):
        r, c, _, ba, _ = _BLOCKS[bi]
        blk_adjs.append(ba)
        fighter_placements.append({"slot": slot_i + 1, "name": nm, "r": r + 1, "c": c + 1})

    card_placements: list[dict[str, Any]] = []
    touch_cnt = 0
    multi_cnt = 0
    sp_cnt = 0
    for pos, (ci, sp) in enumerate(chosen_sol["placed"]):
        bit = 1 << ci
        k_adj = ev["card_k_adj"][pos] if pos < len(ev["card_k_adj"]) else sum(1 for a in blk_adjs if a & bit)
        if k_adj >= 1:
            touch_cnt += 1
        if k_adj >= 2:
            multi_cnt += 1
        if special_mask & bit:
            sp_cnt += 1
        st_v = ev["card_stars"][pos] if pos < len(ev["card_stars"]) else sp["level"]
        reason = "贴多角色" if k_adj >= 2 else ("特殊格" if (special_mask & bit) else ("贴角色" if k_adj >= 1 else "联动辐射位"))
        card_placements.append({
            "name": sp["name"],
            "cid": sp["cid"],
            "attr": sp["attr"],
            "level": sp["level"],
            "formula_known": sp["formula_known"],
            "r": ci // W + 1,
            "c": ci % W + 1,
            "stars": st_v,
            "star_cap": sp["star_cap"],
            "adj_fighters": k_adj,
            "reason": reason,
        })

    grid_lines = _render_grid_lines(chosen_base, chosen_sol["added"], special_mask, fighter_placements)
    board_layout = build_board_layout_payload(
        box_name=box_name,
        pred_stars=ev["total_stars"],
        suggest_reset=suggest_reset,
        unlock_count=len(order),
        unlock_k_target=chosen_sol["k_target"],
        fighter_placements=fighter_placements,
        card_placements=card_placements,
        base_mask=chosen_base,
        added_cells=chosen_sol["added"],
        special_mask=special_mask,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "core_box_name": box_name,
        "suggest_reset": suggest_reset,
        "fighters_fit": chosen_sol["fighters_fit"],
        "fighters_target": target_b,
        "unlock_order": order,
        "unlock_k_target": chosen_sol["k_target"],
        "spent_plus_k": int(spent_plus_k),
        "fighter_placements": fighter_placements,
        "card_placements": card_placements,
        "grid_lines": grid_lines,
        "board_layout": board_layout,
        "score": round(ev["combat_power"], 2),
        "combat_power": ev["combat_power"],
        "pred_stars": ev["total_stars"],
        "star_target": star_target,
        "star_gate_met": ev["star_gate_met"],
        "feat_on_special": ev.get("feat_on_special", 0),
        "trait_gate_met": ev.get("trait_gate_met", True),
        "alt_box_tip": alt_box_tip,
        "cached_top_states": chosen_sol.get("cached_states", []),
        "touch_count": touch_cnt,
        "multi_touch_count": multi_cnt,
        "special_count": sp_cnt,
        "connected": is_connected(chosen_sol["mask"]),
        "elapsed_ms": elapsed_ms,
    }


def solve_core_box(
    core_box_state: dict[str, Any],
    current_run: dict[str, Any],
    gamedata: dict[str, Any],
    mode: str = "steady",
    mode_type: str = "pve",
    star_target: int = 0,
    counter_attr: str = "",
    trait_target: int = 0,
) -> dict[str, Any]:
    """Solve 6x6 Core Box jointly (Canonical Regions + 2x2 fighters + DSL QAP cards + Omission)."""
    _ = mode
    t0 = time.perf_counter()
    cb = core_box_state if isinstance(core_box_state, dict) else {}
    run = current_run if isinstance(current_run, dict) else {}
    db = gamedata if isinstance(gamedata, dict) else {}

    req_name = str(cb.get("core_box_name") or run.get("core_box_name") or "").strip()
    box_name, init_unlocked, init_special, preferred_attrs, max_slots = _match_preset(req_name, db, mode_type)
    live_unlocked, live_special, has_live_grid = _extract_live_masks(cb)
    grid_ok = bool(cb.get("grid_locked_ok")) and has_live_grid and live_unlocked != 0
    k_val = int(cb.get("unlockable_k") or 0)

    # Auto-detect 时空杯 PVP 10-cell preset when live board matches pvp_rows exactly
    if mode_type == "pve" and grid_ok and k_val == 0:
        _, pvp_init, pvp_sp, _, _ = _match_preset(box_name, db, "pvp")
        if pvp_init != init_unlocked and live_unlocked == pvp_init:
            mode_type = "pvp"
            init_unlocked, init_special = pvp_init, pvp_sp

    base_mask = live_unlocked if grid_ok else init_unlocked
    special_mask = (live_special | init_special) if grid_ok else init_special

    ranked_members, team_sense = _extract_ranked_members_and_sense(run, db)
    target_b = min(max_slots, max(1, len(ranked_members) if ranked_members else max_slots))
    specs = _collect_card_specs(cb, run, db)

    live_sol = _solve_from_mask_joint(
        base_mask, k_val, target_b, special_mask, box_name, preferred_attrs,
        ranked_members, specs, team_sense,
        star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, time_budget_ms=22.0,
    )
    chosen_sol = live_sol
    suggest_reset = False
    chosen_base = base_mask

    spent_already = max(0, live_unlocked.bit_count() - init_unlocked.bit_count()) if grid_ok else 0
    k_total = k_val + spent_already

    # Compare against free reset (↻ 重置)
    if grid_ok and live_unlocked != init_unlocked:
        reset_sol = _solve_from_mask_joint(
            init_unlocked, k_total, target_b, special_mask, box_name, preferred_attrs,
            ranked_members, specs, team_sense,
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, time_budget_ms=12.0,
        )
        live_cp = live_sol["ev"]["combat_power"]
        res_cp = reset_sol["ev"]["combat_power"]
        if (
            reset_sol["fighters_fit"] > live_sol["fighters_fit"]
            or (reset_sol["ev"]["star_gate_met"] and not live_sol["ev"]["star_gate_met"])
            or (reset_sol["ev"]["trait_gate_met"] and not live_sol["ev"]["trait_gate_met"])
            or (live_cp > 0 and (res_cp - live_cp) / live_cp >= 0.06)
            or (live_cp == 0 and res_cp > 0)
        ):
            suggest_reset = True
            chosen_sol = reset_sol
            chosen_base = init_unlocked

    # Cross-topology Core Box check (switch box if another box beats current by >= 12%)
    alt_box_tip: dict[str, Any] | None = None
    boxes_db = db.get("core_boxes") if isinstance(db.get("core_boxes"), dict) else {}
    cur_cp = chosen_sol["ev"]["combat_power"]
    if cur_cp > 0 and len(boxes_db) > 1 and (time.perf_counter() - t0) < 0.040:
        best_alt: dict[str, Any] | None = None
        for other_name in boxes_db:
            if other_name == box_name:
                continue
            _, o_init, o_sp, o_pref, o_max = _match_preset(other_name, db, mode_type)
            o_tb = min(o_max, max(1, len(ranked_members) if ranked_members else o_max))
            o_sol = _solve_from_mask_joint(
                o_init, k_total, o_tb, o_sp, other_name, o_pref,
                ranked_members, specs, team_sense,
                star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, time_budget_ms=4.0,
            )
            o_cp = o_sol["ev"]["combat_power"]
            if o_cp >= cur_cp * 1.12 and (best_alt is None or o_cp > best_alt["combat_power"]):
                best_alt = {
                    "box_name": other_name,
                    "gain_pct": int(round((o_cp - cur_cp) / cur_cp * 100.0)),
                    "pred_stars": o_sol["ev"]["total_stars"],
                    "combat_power": o_cp,
                }
        alt_box_tip = best_alt

    return _format_bundle_output(
        chosen_sol, chosen_base, special_mask, box_name, target_b, suggest_reset, star_target, alt_box_tip, t0,
        spent_plus_k=k_total,
    )
