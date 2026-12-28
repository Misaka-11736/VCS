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
_TAG_BY_ATTR = {"格挡": 1, "闪避": 2, "会心": 3, "破招": 4}
_CORNER_TOP_LEFT_CELLS = {0, 4, 24, 28}
_NEEDS_BACKUP_IDS = {92104, 92204, 93205, 93206, 93302, 94301, 94302}
_NEEDS_DODGE_IDS = {92201, 92202, 92203, 92204, 92302, 93201, 93203, 93206}
_NO_DODGE_CHARS = {"永雏塔菲"}
_DEFAULT_PREFERRED_TRAITS: dict[str, set[int]] = {
    "七杀": {92301, 92201, 94301}, "破军": {92404, 92402, 93405},
    "心之渊": {92101, 93105, 93103}, "鲨之海": {92404, 92403, 93405},
    "铁壁": {92201, 93203, 92104}, "霸摔": {93205, 94301, 93302},
    "战豆": {93205, 94301, 92301}, "奶豆": {92201, 93203, 93103},
    "砥牙": {93103, 94301, 92101}, "武牙": {92201, 92302, 92303},
    "圣恩": {93104, 92101, 93101}, "王道": {92104, 93302, 94301},
    "不灭之塔": {93104, 92101, 93105}, "至高之塔": {93205, 94301, 93302},
    "大馋麂子": {92301, 93304, 92303}, "好大哥": {93205, 92404, 93405},
    "运筹帷幄": {92301, 92404, 94301}, "以身入局": {93202, 93101, 93205},
    "怠惰之罪": {93205, 93302, 94402}, "贪婪之罪": {92404, 92402, 92301},
    "傻子前辈": {93101, 93203, 93104}, "幸运豹豹": {92301, 92404, 94301},
    "不灭之纸": {93104, 93101, 93103}, "冲锋之骑": {92301, 93301, 93205},
    "街斗士": {92101, 92104, 93101},
}
_STYLE_META_LOOKUP: dict[str, tuple[str, str, str]] = {
    # style_name -> (role, slot, attr)
    "七杀": ("输出/爆发", "1/3号位", "会心/闪避"), "破军": ("输出/连携", "2/3号位", "破招"),
    "心之渊": ("承伤/恢复", "1号位", "格挡"), "鲨之海": ("输出/连携", "2号位", "破招"),
    "铁壁": ("承伤/增益", "1号位", "格挡/闪避"), "霸摔": ("控制/位移", "2/3号位", "任意"),
    "战豆": ("伤害/增益", "2号位", "会心/破招"), "奶豆": ("承伤/位移", "1/2号位", "闪避"),
    "砥牙": ("承伤/恢复", "3号位", "任意"), "武牙": ("输出/增益", "1号位", "闪避/会心"),
    "圣恩": ("承伤/输出", "1号位", "格挡"), "王道": ("辅助/位移", "2/3号位", "任意"),
    "不灭之塔": ("承伤/输出", "1号位", "格挡"), "至高之塔": ("输出/爆发", "2号位", "任意"),
    "大馋麂子": ("承伤/控制", "1号位", "会心"), "好大哥": ("输出/恢复", "2号位", "破招"),
    "运筹帷幄": ("伤害/增益", "2/3号位", "破招/会心"), "以身入局": ("承伤/增益", "1号位", "闪避/格挡"),
    "怠惰之罪": ("减益/斩杀", "2/3号位", "无"), "贪婪之罪": ("承伤/恢复", "1号位", "会心/破招"),
    "傻子前辈": ("承伤/增益", "1号位", "任意"), "幸运豹豹": ("输出/连携", "2/3号位", "会心/破招"),
    "不灭之纸": ("承伤/恢复", "1号位", "格挡"), "冲锋之骑": ("输出/斩杀", "2号位", "会心"),
    "街斗士": ("承伤/连携", "1号位", "格挡"),
}
_EXACT_CARD_IDS: set[int] = {
    91101, 91102, 91103, 91201, 91202, 91203, 91301, 91302, 91303, 91304, 91401, 91402, 91403,
    92101, 92102, 92103, 92104, 92201, 92202, 92203, 92204, 92301, 92302, 92303, 92304, 92401, 92402, 92403, 92404,
    93101, 93102, 93103, 93104, 93105, 93201, 93202, 93203, 93204, 93205, 93206, 93301, 93302, 93303, 93304, 93305,
    93401, 93402, 93403, 93404, 93405, 94101, 94102, 94201, 94202, 94301, 94302, 94401, 94402,
}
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
    # Exact per-level modifier dict from official levels_table (v1.1.1) or legacy level_mods
    lv_tbl_all = db_entry.get("levels_table") if isinstance(db_entry.get("levels_table"), dict) else {}
    lv_mods_all = db_entry.get("level_mods") if isinstance(db_entry.get("level_mods"), dict) else {}
    lv_mods = lv_tbl_all.get(str(level)) if isinstance(lv_tbl_all.get(str(level)), dict) else (
        lv_mods_all.get(str(level)) if isinstance(lv_mods_all.get(str(level)), dict) else {}
    )
    if lv_mods:
        atk_pct = float(lv_mods.get("攻击%") or 0.0)
        def_pct = float(lv_mods.get("抗压%") or 0.0)
        ex_pct = float(lv_mods.get("抗压穿透%") or lv_mods.get("驻场加成%") or lv_mods.get("连携加成%") or 0.0)
    else:
        atk_pct = max(0.0, float(adj_stats.get("atk_l1") or 0.0) + float(adj_stats.get("atk_step") or 0.0) * (level - 1))
        def_pct = max(0.0, float(adj_stats.get("def_l1") or 0.0) + float(adj_stats.get("def_step") or 0.0) * (level - 1))
        ex_pct = max(0.0, float(adj_stats.get("extra_l1") or 0.0) + float(adj_stats.get("extra_step") or 0.0) * (level - 1))
    card_id_raw = card.get("card_id") or db_entry.get("card_id") or 0
    card_id = int(card_id_raw) if isinstance(card_id_raw, (int, float)) and not isinstance(card_id_raw, bool) else 0
    return {
        "name": nm,
        "card_id": card_id,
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


def _eval_exact_card_id_stars(
    cid: int,
    i: int,
    ci: int,
    t: int,
    raw_stars: list[int],
    placed_cells: list[int],
    placed_tags: list[int],
    k_adj: int,
    l: int,
    p: int,
    w: int,
    box_logic: int,
    team_sense: int,
    row_other_mask: int,
    col_other_mask: int,
    adj4_other_mask: int,
    nbr8_other_mask: int,
) -> None:
    """Exact 58-card placement star table ported from MIT zhangchole/virtualCircle-Helper engine.js."""
    def _cnt(mask_q: int, tg: int = 0) -> int:
        if mask_q == 0:
            return 0
        if tg == 0:
            return mask_q.bit_count()
        n_c = 0
        for j, cj in enumerate(placed_cells):
            if (mask_q & (1 << cj)) and placed_tags[j] == tg:
                n_c += 1
        return n_c

    def _give(v: int, mask_q: int = 0, tg: int = 0, inc_self: bool = True) -> None:
        if v == 0:
            return
        if inc_self:
            raw_stars[i] += v
        if mask_q:
            for j, cj in enumerate(placed_cells):
                if (mask_q & (1 << cj)) and (tg == 0 or placed_tags[j] == tg or (tg == 34 and placed_tags[j] >= 3)):
                    raw_stars[j] += v

    if cid in (91101, 91202, 91303, 91401):
        if k_adj: _give(2)
    elif cid in (91102, 91203, 91301, 91402):
        _give(1, adj4_other_mask, t)
    elif cid in (91103, 91201, 91302, 91403):
        if _cnt(row_other_mask, t): _give(3)
    elif cid == 91304:
        _give((k_adj + _cnt(row_other_mask, t)) * 2 + min(30, box_logic // 450))
    elif cid in (92101, 92103):
        if _cnt(adj4_other_mask, t): _give(1, adj4_other_mask, 1)
        if l >= (100 if cid == 92101 else 300): _give(2 if cid == 92101 else 4)
    elif cid == 92102:
        if _cnt(row_other_mask, t): _give(4)
        if l >= 200: _give(2)
    elif cid == 92104:
        if k_adj: _give(3)
        if l >= 300: _give(3)
    elif cid == 92201:
        if not _cnt(col_other_mask): _give(4)
        if p >= 200: _give(2)
    elif cid == 92202:
        if k_adj: _give(3)
        if p >= 120: _give(2)
    elif cid == 92203:
        if k_adj: _give(2)
        if not _cnt(adj4_other_mask): _give(4)
    elif cid == 92204:
        if k_adj: _give(3)
        if p >= 300: _give(3)
    elif cid == 92301:
        if _cnt(col_other_mask, t): _give(4)
        if w >= 100: _give(2)
    elif cid == 92302:
        if k_adj: _give(2)
        if k_adj >= 2: _give(3)
    elif cid == 92303:
        if k_adj: _give(3)
        if w >= 300: _give(3)
    elif cid == 92304:
        _give(_cnt(adj4_other_mask, t) * 2)
    elif cid == 92401:
        if _cnt(adj4_other_mask, t): _give(4)
        if w >= 300: _give(2)
    elif cid == 92402:
        if _cnt(row_other_mask, t): _give(5)
    elif cid == 92403:
        if _cnt(adj4_other_mask, t): _give(1, adj4_other_mask, t)
        if w >= 100: _give(2)
    elif cid == 92404:
        if not _cnt(adj4_other_mask, 1): _give(3)
        if w >= 300: _give(3)
    elif cid == 93101:
        _give(2 + (3 if l >= 400 else 0), adj4_other_mask, t)
    elif cid == 93102:
        _give(2, row_other_mask)
        if w >= 480: _give(3, row_other_mask, t)
    elif cid == 93103:
        _give(3 + min(30, box_logic // 650), col_other_mask, t)
    elif cid == 93104:
        _give((0 if _cnt(adj4_other_mask, t) else 4) + (w // 350))
    elif cid == 93105:
        _give((4 if k_adj else 0) + (l // 300))
    elif cid == 93201:
        if _cnt(row_other_mask) == 1: _give(3, row_other_mask)
        if l >= 200: _give(2, row_other_mask, t)
    elif cid == 93202:
        if k_adj: _give(2, row_other_mask)
        _give(min(30, team_sense // 800) * 2, row_other_mask, t)
    elif cid == 93203:
        if _cnt(nbr8_other_mask, t): _give(2, nbr8_other_mask)
        _give(2 + min(30, team_sense // 700))
    elif cid == 93204:
        if _cnt(adj4_other_mask) == 1: _give(3, adj4_other_mask)
        _give(min(30, box_logic // 650))
    elif cid == 93205:
        _give((8 if k_adj >= 2 else (3 if k_adj else 0)) + (p // 400))
    elif cid == 93206:
        _give((6 if _cnt(adj4_other_mask, t) else 3) + (p // 250))
    elif cid == 93301:
        if _cnt(col_other_mask) == _cnt(col_other_mask, t): _give(4, col_other_mask, t)
        _give(min(30, box_logic // 600))
    elif cid == 93302:
        if k_adj: _give(2, nbr8_other_mask)
        if w >= 480: _give(1, adj4_other_mask)
    elif cid == 93303:
        _give(3, row_other_mask, t)
        if _cnt(row_other_mask, t):
            all_other = placed_cells_mask_exclude(placed_cells, ci)
            _give(1, all_other, t)
    elif cid == 93304:
        if _cnt(nbr8_other_mask, t): _give(3, nbr8_other_mask)
        if k_adj: _give(2)
    elif cid == 93305:
        _give(3 + (l // 400) * 2)
        _give(2, row_other_mask, t, inc_self=False)
    elif cid == 93401:
        _give(2 + _cnt(adj4_other_mask) * 2)
        _give(l // 350, adj4_other_mask, t)
    elif cid == 93402:
        _give(2, col_other_mask)
        _give(min(30, team_sense // 800), row_other_mask, t)
    elif cid == 93403:
        _give(2, nbr8_other_mask)
        _give(p // 500, nbr8_other_mask, t)
    elif cid == 93404:
        if _cnt(col_other_mask) == 1: _give(3, col_other_mask)
        _give(min(30, team_sense // 400))
    elif cid == 93405:
        if k_adj: _give(1, placed_cells_mask_exclude(placed_cells, ci), t)
        _give(int(team_sense >= 600) + int(team_sense >= 1500), placed_cells_mask_exclude(placed_cells, ci))
    elif cid == 94101:
        if k_adj: _give(9)
        _give(w // 300, row_other_mask)
    elif cid == 94102:
        _give(5 + (l // 300), nbr8_other_mask, t)
    elif cid == 94201:
        _give(4 + (p // 150), nbr8_other_mask)
    elif cid == 94202:
        ac = _cnt(adj4_other_mask)
        _give(12 if ac == 0 else (10 if ac == 1 else 0))
        _give((l // 150) * 2)
        _give(l // 150, nbr8_other_mask, 0, inc_self=False)
    elif cid == 94301:
        if _cnt(nbr8_other_mask, 4): _give(5, nbr8_other_mask, 34)
        _give((w // 200) * 2)
        _give(w // 200, nbr8_other_mask, 34, inc_self=False)
    elif cid == 94302:
        if _cnt(row_other_mask, t) >= 2: _give(6, row_other_mask)
        _give((l // 200) * 2, row_other_mask)
    elif cid == 94401:
        _give((5 if k_adj else 0) + (l // 300), row_other_mask)
    elif cid == 94402:
        _give(5 + (p // 150) * 2, col_other_mask)


def placed_cells_mask_exclude(placed_cells: list[int], exc_cell: int) -> int:
    m = 0
    for cj in placed_cells:
        if cj != exc_cell:
            m |= 1 << cj
    return m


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
    member_styles: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate exact capped stars and fighter combat power using 58-card exact engine & 5-box official rules."""
    n_f = len(fighter_blocks)
    base_fighter_stars = 3 * n_f
    blk_adjs = [_BLOCKS[fb[1]][3] for fb in fighter_blocks]
    blk_covers_sp = [bool(_BLOCKS[fb[1]][2] & special_mask) for fb in fighter_blocks]
    blk_at_corner = [(_BLOCKS[fb[1]][0] * W + _BLOCKS[fb[1]][1]) in _CORNER_TOP_LEFT_CELLS for fb in fighter_blocks]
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
    placed_tags = [_TAG_BY_ATTR.get(a, 0) for a in placed_attrs]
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

        cid_int = int(sp.get("card_id") or 0)
        if cid_int in _EXACT_CARD_IDS:
            raw_stars[i] += int(sp["level"])
            _eval_exact_card_id_stars(
                cid_int, i, ci, placed_tags[i], raw_stars, placed_cells, placed_tags,
                k_adj, max_logic, max_sense, max_will, box_logic, team_sense,
                row_other_mask, col_other_mask, adj4_other_mask, nbr8_other_mask,
            )
        else:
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

        # Official 5 Core Box per-card star bonuses (exact rules from MIT virtualCircle-Helper & VCircle_optimizer)
        if "三角进攻" in box_name:
            if placed_attrs[i] in ("会心", "闪避"):
                tri_bonus = min(5, box_logic // 240)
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
            if n_f == 2 and (special_mask & bit):
                raw_stars[i] += 4
        elif "合锋破阵" in box_name:
            if placed_attrs[i] in ("破招", "会心"):
                hf_bonus = min(5, team_sense // 300)
                if hf_bonus > 0:
                    raw_stars[i] += hf_bonus
            if n_f == 3 and any(blk_at_corner[fi] for fi in adj_f):
                raw_stars[i] += 5

    # Clamp each card strictly to its quality star cap; add 3★ per deployed fighter
    card_stars = [min(placed_specs[i]["star_cap"], max(0, raw_stars[i])) for i in range(m)]
    total_stars = base_fighter_stars + sum(card_stars)

    # Exact special-cell combat trait rule: active only on special cell & (adj fighter >= 1 or 93303 正面压制)
    active_trait_ids: set[int] = set()
    active_trait_names: set[str] = set()
    for i in range(m):
        sp = placed_specs[i]
        cid_i = int(sp.get("card_id") or 0)
        if (special_mask & (1 << placed_cells[i])) and sp["has_trait"] and (card_k_adj[i] >= 1 or cid_i == 93303 or sp["name"] == "正面压制"):
            if cid_i:
                active_trait_ids.add(cid_i)
            if sp["name"]:
                active_trait_names.add(sp["name"])
    feat_on_special = len(active_trait_names)

    # Calibrated real fighter combat power + 25-style role/slot/noDodge profiles (MIT virtualCircle-Helper fit.js)
    slot_weights = _SLOT_WEIGHTS_1 if "聚光灯" in box_name else _SLOT_WEIGHTS_3
    per_star_scale = 2 if ("聚光灯" in box_name and n_f == 1) else 1
    star_atk_base = per_star_scale * total_stars
    star_hp_base = 15 * per_star_scale * total_stars
    hf_breakthrough = ("合锋破阵" in box_name and total_stars >= 100)
    hf_extra_hp = (3.0 * total_stars) if hf_breakthrough else 0.0
    # Global audience/live fans bonus applies to ALL 5 Core Boxes!
    team_hp_extra = 30 * min(50, total_stars) + 60 * max(0, total_stars - 50)
    ms_map = member_styles if isinstance(member_styles, dict) else {}

    combat_power = team_hp_extra * 0.015
    adj_attr_counts: dict[str, int] = {}
    f_profiles: list[tuple[bool, str, set[int]]] = []
    any_can_dodge = False

    for fi in range(n_f):
        fname = fighter_blocks[fi][0]
        sname = str(ms_map.get(fname) or "")
        role_s, slot_s, pref_s = _STYLE_META_LOOKUP.get(sname, ("", "", ""))
        no_dodge = fname in _NO_DODGE_CHARS
        if not no_dodge:
            any_can_dodge = True
        f_profiles.append((no_dodge, pref_s, _DEFAULT_PREFERRED_TRAITS.get(sname, set())))
        is_tank = "承伤" in role_s
        is_dmg = any(kw in role_s for kw in ("输出", "伤害", "斩杀"))
        is_heal = "恢复" in role_s
        front = 1.0 if (n_f == 1 or slot_s == "1号位") else (0.15 if (slot_s and "1" not in slot_s) else 0.6)
        atk_w = 1.25 if is_dmg else (0.85 if is_tank else 1.0)
        hp_w = 1.25 if is_tank else (0.85 if is_dmg else 1.0)
        pref_list = [a for a in _COMBAT_ATTRS if pref_s and a in pref_s]

        fw = slot_weights[fi] if fi < len(slot_weights) else 0.85
        atk_pct = 0.0
        hp_pct = 0.0
        onfield_pct = 0.0
        assist_pct = 0.0
        pen_pct = 0.0
        pos_pct = 0.0
        syn_pct = 0.0
        heal_pct = 0.0
        dr_pct = 0.0
        c_stats = {"破招": 0.0, "格挡": 0.0, "会心": 0.0, "闪避": 0.0}

        if blk_covers_sp[fi]:
            if "区域骑士" in box_name:
                onfield_pct += 20.0
            elif "合锋破阵" in box_name:
                assist_pct += 20.0
        if "三角进攻" in box_name and n_f >= 3:
            assist_pct += 20.0
        if ("聚光灯" in box_name and n_f == 1) or hf_breakthrough:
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
                dr_pct += float(lm.get("同接减伤%") or 0.0)
                pos_pct += float(lm.get("积极%") or lm.get("积极") or 0.0)
                syn_pct += float(lm.get("协同%") or lm.get("协同") or 0.0)
                heal_pct += float(lm.get("治疗效果%") or 0.0)
            else:
                atk_pct += float(sp["stat_pct_sum"]) * 0.35
                hp_pct += float(sp["stat_pct_sum"]) * 0.35

        atk_eff = (60.0 + star_atk_base) * (1.0 + atk_pct / 100.0) * atk_w
        hp_eff = (480.0 + star_hp_base + hf_extra_hp) * (1.0 + hp_pct / 100.0) * hp_w
        chances = 0.0
        for k, xv in c_stats.items():
            if no_dodge and k == "闪避":
                continue  # 永雏塔菲 forced 0 dodge: dodge cards adjacent to her give ZERO benefit!
            mw = 1.28 if (counter_attr and k == counter_attr) else (1.35 if (k in pref_list) else (1.08 if (k in preferred_attrs) else (0.75 if pref_list else 1.0)))
            chances += mw * (xv / (xv + 2400.0))
        raw_u = (
            3.0 * hp_eff
            + 30.0 * atk_eff
            + 17500.0 * chances
            + (170.0 * front) * (onfield_pct / 100.0)
            + (110.0 * (0.0 if n_f == 1 else (1.0 - front * 0.85))) * (assist_pct / 100.0)
            + (95.0 * (1.0 if is_dmg else 0.65)) * (pen_pct / 100.0)
            + (130.0 * front) * (dr_pct / 100.0)
            + (85.0 * (0.5 if n_f > 1 else 0.0)) * (syn_pct / 100.0)
            + 65.0 * (pos_pct / 100.0)
            + (60.0 * (1.0 if is_heal else 0.15)) * (heal_pct / 100.0)
        )
        combat_power += fw * (raw_u / 10.0)

    # Active combat traits reward (only special-cell activated, deduped, weighted by preferredTraits/needs)
    trait_score = 0.0
    for tid in active_trait_ids:
        if n_f < 2 and tid in _NEEDS_BACKUP_IDS:
            continue
        if (not any_can_dodge) and tid in _NEEDS_DODGE_IDS:
            continue
        partners = sum(1 for _nd, _ps, pts in f_profiles if tid in pts)
        trait_score += (26.0 + partners * 14.0) * (1.0 + min(box_logic, 1200) / 6000.0)
    if not active_trait_ids and active_trait_names:
        trait_score = len(active_trait_names) * (24.0 * (1.0 + min(box_logic, 1200) / 6000.0))
    combat_power += trait_score

    # BO3 non-replacement strategy depth bonus (at least 2 distinct attrs covered)
    sorted_ac = sorted(adj_attr_counts.values(), reverse=True)
    if len(sorted_ac) >= 2 and sorted_ac[0] >= 2 and sorted_ac[1] >= 1:
        combat_power += 25.0

    star_gate_met = (star_target <= 0) or (total_stars >= star_target)
    trait_gate_met = (trait_target <= 0) or (feat_on_special >= trait_target)
    gates_ok = 1 if (star_gate_met and trait_gate_met) else 0
    star_gate_prog = star_target if star_gate_met else total_stars
    key_nf = 0 if "区域骑士" in box_name else n_f
    key = (key_nf, gates_ok, star_gate_prog, round(combat_power, 2), total_stars)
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
    member_styles: dict[str, str] | None = None,
    deadline: float = 0.0,
) -> tuple[list[tuple[int, dict[str, Any]]], dict[str, Any]]:
    """Constructive QAP + 2-opt swap + bench replacement + card-omission local search."""
    if not card_cells or not specs:
        ev = evaluate_board(
            box_name, preferred_attrs, special_mask, fighter_blocks, [], team_sense,
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, member_styles=member_styles,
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
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, member_styles=member_styles,
                )
                if best_key is None or ev["key"] > best_key:
                    best_key = ev["key"]
                    best_cell = ci
        placed.append((best_cell, sp))
        used_cell_set.add(best_cell)
        used_spec_indices.add(si)

    cur_ev = evaluate_board(
        box_name, preferred_attrs, special_mask, fighter_blocks, placed, team_sense,
        star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, member_styles=member_styles,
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
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, member_styles=member_styles,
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
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, member_styles=member_styles,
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
    member_styles: dict[str, str] | None = None,
    time_budget_ms: float = 34.0,
) -> dict[str, Any]:
    deadline = time.perf_counter() + (time_budget_ms / 1000.0)
    prof = _hand_profile(specs)
    target_size = min(N, base_mask.bit_count() + max(0, k_budget))

    best_bundle: dict[str, Any] | None = None
    cached_states: list[tuple[int, list[int], list[tuple[str, int, int, int, int]], int]] = []

    b_values = list(range(target_b, 0, -1))
    # For 区域骑士, evaluate 2-fighter boards FIRST or guarantee time budget so b=3 never starves b=2!
    if "区域骑士" in box_name and 2 in b_values:
        b_values = [2] + [bv for bv in b_values if bv != 2]
    per_b_sec = (time_budget_ms / 1000.0) / (2.0 if ("区域骑士" in box_name and len(b_values) >= 2) else 1.0)
    for b_idx, b in enumerate(b_values):
        b_deadline = time.perf_counter() + per_b_sec if (b_idx == 0 and "区域骑士" in box_name and len(b_values) >= 2) else deadline
        cands = _candidate_blk_combos(base_mask, k_budget, b, special_mask, box_name)
        if not cands:
            continue
        variants = (0, 1, 2, 3) if (k_budget > 0 and (prof["has_col"] or prof["has_row"] or prof["has_nbr8"] or prof["has_iso"])) else (0,)
        seen_masks: set[tuple[tuple[int, ...], int]] = set()
        for ci_pos, (_, blk_tuple, req_m) in enumerate(cands[:6]):
            if time.perf_counter() >= b_deadline and best_bundle is not None:
                break
            region_pairs: list[tuple[int, list[int]]] = []
            for var in variants:
                fm, added_all = _grow_mask_variant(base_mask, blk_tuple, req_m, k_budget, special_mask, box_name, var, prof)
                region_pairs.append((fm, added_all))
            # Add canonical BFS connected regions for small remaining unlock budgets
            rem_left = k_budget - req_m.bit_count()
            if ci_pos < 2 and 0 < rem_left <= 5 and time.perf_counter() < b_deadline:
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
                if time.perf_counter() >= b_deadline and best_bundle is not None:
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
                    star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
                    member_styles=member_styles, deadline=b_deadline,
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
        if best_bundle is not None and not ("区域骑士" in box_name and b_idx == 0 and target_b >= 3):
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
    member_styles: dict[str, str] | None = None,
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
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
            member_styles=member_styles, deadline=deadline,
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
            star_target=star_target, counter_attr=counter_attr, trait_target=trait_target, member_styles=member_styles,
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
    member_styles: dict[str, str] | None = None,
) -> dict[str, Any]:
    ev = chosen_sol["ev"]
    order = order_of(chosen_base, chosen_sol["added"])
    ms = member_styles if isinstance(member_styles, dict) else {}

    fighter_placements: list[dict[str, Any]] = []
    blk_adjs: list[int] = []
    for slot_i, (nm, bi, w, l, s) in enumerate(chosen_sol["fighter_blocks"]):
        r, c, _, ba, _ = _BLOCKS[bi]
        blk_adjs.append(ba)
        fp: dict[str, Any] = {"slot": slot_i + 1, "name": nm, "r": r + 1, "c": c + 1}
        sa = str(ms.get(nm) or "")
        if sa:
            fp["style_attr"] = sa
        fighter_placements.append(fp)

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
    k_val = int(cb.get("unlockable_k") or 0)
    k_total = k_val

    # Always solve from the clean preset using ONLY the 4 stable inputs:
    # (box_name, total unlock budget k, available cards, ranked fighters/styles)
    base_mask = init_unlocked
    special_mask = init_special

    ranked_members, team_sense = _extract_ranked_members_and_sense(run, db)
    target_b = min(max_slots, max(1, len(ranked_members) if ranked_members else max_slots))
    specs = _collect_card_specs(cb, run, db)
    ms_map = run.get("member_styles") if isinstance(run.get("member_styles"), dict) else None

    chosen_sol = _solve_from_mask_joint(
        base_mask, k_total, target_b, special_mask, box_name, preferred_attrs,
        ranked_members, specs, team_sense,
        star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
        member_styles=ms_map, time_budget_ms=26.0,
    )
    suggest_reset = False
    chosen_base = base_mask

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
                star_target=star_target, counter_attr=counter_attr, trait_target=trait_target,
                member_styles=ms_map, time_budget_ms=4.0,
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
        member_styles=run.get("member_styles") if isinstance(run.get("member_styles"), dict) else None,
    )
