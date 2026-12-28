# -*- coding: utf-8 -*-
"""VCS v1.0.4 Core Box 6x6 solver (Fighter-Anchor-First + Spotlight 1-slot + row/adj synergy)."""

from __future__ import annotations

import itertools
import time
from typing import Any

W = 6
H = 6
N = W * H
_FULL_MASK = (1 << N) - 1

# Precompute orthogonal (4-way) and Chebyshev (8-way) neighbor masks for 6x6
_ADJ: list[int] = [0] * N
_NBR8: list[int] = [0] * N
for _r in range(H):
    for _c in range(W):
        _i = _r * W + _c
        _m4 = 0
        _m8 = 0
        for _dr in (-1, 0, 1):
            for _dc in (-1, 0, 1):
                if _dr == 0 and _dc == 0:
                    continue
                _nr, _nc = _r + _dr, _c + _dc
                if 0 <= _nr < H and 0 <= _nc < W:
                    _bit = 1 << (_nr * W + _nc)
                    _m8 |= _bit
                    if abs(_dr) + abs(_dc) == 1:
                        _m4 |= _bit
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
    """Return minimum mask of intermediate cells connecting src_mask to dst_mask."""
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
            # Pick any parent in frontier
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
    """Greedy Steiner-BFS bridge connecting base_mask and all blocks in block_union."""
    combined = base_mask | block_union
    if is_connected(combined):
        return 0
    comps = _components(combined)
    if len(comps) <= 1:
        return 0
    # Anchor on component containing base_mask (or largest component)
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
        # Absorb every component now touching merged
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
            # Defensive fallback (should not happen for connected masks)
            picked = 0
        ci = rem.pop(picked)
        cur |= 1 << ci
        seq.append((ci // W + 1, ci % W + 1))
    return seq


def _score_card_cell(idx: int, blk_adjs: list[int], special_mask: int, box_name: str) -> int:
    bit = 1 << idx
    k = sum(1 for adj in blk_adjs if adj & bit)
    is_sp = bool(special_mask & bit)
    val = 0
    if k >= 1:
        val += 1000
    if k >= 2:
        val += 450 * (k - 1)
    if is_sp:
        val += 350
    if "三角进攻" in box_name and k >= 2:
        val += 1200
    elif "村好剑" in box_name and is_sp and k >= 1:
        val += 900
    elif ("区域骑士" in box_name or "聚光灯" in box_name or "合锋破阵" in box_name) and k >= 2:
        val += 300
    return val


def _eval_solution(
    mask: int,
    blk_indices: tuple[int, ...],
    special_mask: int,
    box_name: str,
) -> tuple[int, int, int, int]:
    """Return (score, touch_count, multi_touch_count, special_count)."""
    block_union = 0
    blk_adjs: list[int] = []
    for bi in blk_indices:
        block_union |= _BLOCKS[bi][2]
        blk_adjs.append(_BLOCKS[bi][3])
    card_mask = mask & ~block_union
    touch = 0
    multi = 0
    sp_cnt = 0
    card_score = 0
    m = card_mask
    while m:
        b = m & -m
        m ^= b
        idx = b.bit_length() - 1
        k = sum(1 for adj in blk_adjs if adj & b)
        if k >= 1:
            touch += 1
        if k >= 2:
            multi += 1
        if special_mask & b:
            sp_cnt += 1
        card_score += _score_card_cell(idx, blk_adjs, special_mask, box_name)
        # Small bonus for compact clustering (helps 3x3 radiation cards like 闪闪发光)
        card_score += 5 * (_NBR8[idx] & card_mask).bit_count()
    total = len(blk_indices) * 10000 + card_score
    return total, touch, multi, sp_cnt


def _grow_and_refine(
    base_mask: int,
    blk_indices: tuple[int, ...],
    required_added_mask: int,
    k_budget: int,
    special_mask: int,
    box_name: str,
) -> tuple[int, list[int], tuple[int, int, int, int]]:
    block_union = 0
    blk_adjs: list[int] = []
    for bi in blk_indices:
        block_union |= _BLOCKS[bi][2]
        blk_adjs.append(_BLOCKS[bi][3])

    fixed_mask = base_mask | required_added_mask
    cur_mask = fixed_mask
    added_extra: list[int] = []
    need_cnt = required_added_mask.bit_count()
    k_rem = min(max(0, k_budget - need_cnt), (_FULL_MASK & ~cur_mask).bit_count())

    # Greedy frontier growth spending ALL remaining unlocks
    for _ in range(k_rem):
        cand_mask = _expand_neighbors(cur_mask) & ~cur_mask
        if not cand_mask:
            break
        best_idx = -1
        best_val = -10**9
        cm = cand_mask
        while cm:
            b = cm & -cm
            cm ^= b
            idx = b.bit_length() - 1
            val = _score_card_cell(idx, blk_adjs, special_mask, box_name)
            val += 8 * (_NBR8[idx] & (cur_mask & ~block_union)).bit_count()
            # Deterministic mild center preference
            r, c = idx // W, idx % W
            val += max(0, 6 - (abs(2 * r - 5) + abs(2 * c - 5)))
            if val > best_val:
                best_val = val
                best_idx = idx
        if best_idx < 0:
            break
        cur_mask |= 1 << best_idx
        added_extra.append(best_idx)

    # 1-swap connectivity-preserving local search on added_extra only
    cur_eval = _eval_solution(cur_mask, blk_indices, special_mask, box_name)
    if added_extra:
        improved = True
        guard = 0
        while improved and guard < 6:
            improved = False
            guard += 1
            for ai in range(len(added_extra)):
                old_idx = added_extra[ai]
                old_bit = 1 << old_idx
                # Only test locked cells adjacent to cur_mask \ {old_idx}
                without = cur_mask & ~old_bit
                cand_mask = _expand_neighbors(without) & ~cur_mask
                cm = cand_mask
                while cm:
                    b = cm & -cm
                    cm ^= b
                    new_idx = b.bit_length() - 1
                    trial = without | b
                    if not is_connected(trial):
                        continue
                    ev = _eval_solution(trial, blk_indices, special_mask, box_name)
                    if ev[0] > cur_eval[0]:
                        cur_mask = trial
                        cur_eval = ev
                        added_extra[ai] = new_idx
                        improved = True
                        break
                if improved:
                    break

    added_all: list[int] = []
    rm = required_added_mask
    while rm:
        b = rm & -rm
        rm ^= b
        added_all.append(b.bit_length() - 1)
    added_all.extend(added_extra)
    return cur_mask, added_all, cur_eval


def _solve_for_b(
    base_mask: int,
    k_budget: int,
    target_b: int,
    special_mask: int,
    box_name: str,
) -> dict[str, Any] | None:
    max_total = base_mask.bit_count() + k_budget
    if max_total < target_b * 4:
        return None

    # Pre-filter individual blocks whose missing cells alone fit budget
    feasible_blocks: list[int] = []
    block_needs: list[int] = []
    for bi, (_, _, bm, _, _) in enumerate(_BLOCKS):
        need = (bm & ~base_mask).bit_count()
        if need <= k_budget:
            feasible_blocks.append(bi)
            block_needs.append(need)
    if len(feasible_blocks) < target_b:
        return None

    candidates: list[tuple[int, tuple[int, ...], int]] = []
    if target_b == 1:
        for bi in feasible_blocks:
            bm = _BLOCKS[bi][2]
            need_m = bm & ~base_mask
            if need_m.bit_count() > k_budget:
                continue
            bridge = _connect_all_bridge(base_mask, bm)
            if bridge < 0:
                continue
            req = need_m | (bridge & ~base_mask)
            if req.bit_count() <= k_budget:
                pot = (_BLOCKS[bi][3] & special_mask).bit_count() * 400 - req.bit_count() * 100
                candidates.append((pot, (bi,), req))
    elif target_b == 2:
        for i_pos, b1 in enumerate(feasible_blocks):
            m1, a1 = _BLOCKS[b1][2], _BLOCKS[b1][3]
            for b2 in feasible_blocks[i_pos + 1:]:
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
                    pot = shared * (1400 if "三角进攻" in box_name else 600) + sp_adj * (900 if "村好剑" in box_name else 350) - req.bit_count() * 120
                    candidates.append((pot, (b1, b2), req))
    else:
        # B == 3: fast bitmask pruning before Steiner bridge check
        n_fb = len(feasible_blocks)
        for i in range(n_fb):
            b1 = feasible_blocks[i]
            m1, a1 = _BLOCKS[b1][2], _BLOCKS[b1][3]
            for j in range(i + 1, n_fb):
                b2 = feasible_blocks[j]
                m2, a2 = _BLOCKS[b2][2], _BLOCKS[b2][3]
                if m1 & m2:
                    continue
                u12 = m1 | m2
                if (u12 & ~base_mask).bit_count() > k_budget:
                    continue
                a12 = a1 | a2
                for k_i in range(j + 1, n_fb):
                    b3 = feasible_blocks[k_i]
                    m3, a3 = _BLOCKS[b3][2], _BLOCKS[b3][3]
                    if u12 & m3:
                        continue
                    union = u12 | m3
                    need_m = union & ~base_mask
                    if need_m.bit_count() > k_budget:
                        continue
                    # Fast lower bound for disconnected triple before BFS
                    shared = ((a1 & a2) | (a1 & a3) | (a2 & a3)) & ~union
                    sp_adj = (a12 | a3) & ~union & special_mask
                    approx = (
                        shared.bit_count() * (1400 if "三角进攻" in box_name else 600)
                        + sp_adj.bit_count() * (900 if "村好剑" in box_name else 350)
                        - need_m.bit_count() * 140
                    )
                    candidates.append((approx, (b1, b2, b3), -1))

        candidates.sort(key=lambda x: x[0], reverse=True)
        verified: list[tuple[int, tuple[int, ...], int]] = []
        for approx, triple, _ in candidates:
            if len(verified) >= 24:
                break
            union = _BLOCKS[triple[0]][2] | _BLOCKS[triple[1]][2] | _BLOCKS[triple[2]][2]
            bridge = _connect_all_bridge(base_mask, union)
            if bridge < 0:
                continue
            req = (union | bridge) & ~base_mask
            if req.bit_count() <= k_budget:
                verified.append((approx - (bridge & ~base_mask).bit_count() * 200, triple, req))
        candidates = verified

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[0], reverse=True)
    top = candidates[:10]
    best_res: dict[str, Any] | None = None
    for _, blk_tuple, req_mask in top:
        mask, added_cells, ev = _grow_and_refine(base_mask, blk_tuple, req_mask, k_budget, special_mask, box_name)
        if best_res is None or ev[0] > best_res["eval"][0]:
            best_res = {
                "mask": mask,
                "blocks": blk_tuple,
                "added": added_cells,
                "eval": ev,
            }
    return best_res


def _solve_from_mask(
    base_mask: int,
    k_budget: int,
    target_b: int,
    special_mask: int,
    box_name: str,
) -> dict[str, Any]:
    k_eff = min(max(0, k_budget), (_FULL_MASK & ~base_mask).bit_count())
    for b in range(target_b, 0, -1):
        res = _solve_for_b(base_mask, k_eff, b, special_mask, box_name)
        if res is not None:
            res["fighters_fit"] = b
            res["k_target"] = k_eff
            return res
    # Ultra-fallback: just grow K connected cells from base_mask
    mask, added, ev = _grow_and_refine(base_mask, (), 0, k_eff, special_mask, box_name)
    return {
        "mask": mask,
        "blocks": (),
        "added": added,
        "eval": ev,
        "fighters_fit": 0,
        "k_target": k_eff,
    }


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


def _match_preset(core_box_name: str, gamedata: dict[str, Any], mode_type: str) -> tuple[str, int, int, list[str]]:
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
        chosen = "三角进攻" if "三角进攻" in boxes else (next(iter(boxes.keys()), "三角进攻"))
    entry = boxes.get(chosen, {}) if isinstance(boxes.get(chosen), dict) else {}
    rows = entry.get("pvp_rows") if (mode_type == "pvp" and entry.get("pvp_rows")) else entry.get("pve_rows")
    if not isinstance(rows, list) or len(rows) != H:
        # Fallback to 三角进攻 default PVE grid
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
    return chosen, unlocked, special, pref


def _assign_fighters_and_cards(
    sol: dict[str, Any],
    special_mask: int,
    preferred_attrs: list[str],
    current_run: dict[str, Any],
    core_box_state: dict[str, Any],
    gamedata: dict[str, Any],
    box_name: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    blocks = sol["blocks"]
    final_mask = sol["mask"]
    block_union = 0
    blk_adjs: list[int] = []
    blk_values: list[tuple[int, int]] = []
    for idx, bi in enumerate(blocks):
        bm, ba = _BLOCKS[bi][2], _BLOCKS[bi][3]
        block_union |= bm
        blk_adjs.append(ba)
        card_adj = ba & final_mask
        val = card_adj.bit_count() * 10 + (card_adj & special_mask).bit_count() * 8
        blk_values.append((val, idx))
    blk_values.sort(reverse=True)

    # Order members by will + logic descending so main carry gets best slot 01
    # Honor 精诚合作 (星瞳 slot-1 lock) when explicitly active in current_run
    members = list(current_run.get("members") or []) if isinstance(current_run, dict) else []
    mstats = current_run.get("member_stats") if isinstance(current_run, dict) and isinstance(current_run.get("member_stats"), dict) else {}
    def _carry_score(name: str) -> int:
        st = mstats.get(name, {}) if isinstance(mstats.get(name), dict) else {}
        return int(st.get("will") or 0) + int(st.get("logic") or 0)
    ranked_members = sorted(members, key=_carry_score, reverse=True)
    lock_xt = bool(current_run.get("slot1_lock_xingtong")) or (
        "精诚合作" in str(current_run.get("intel_note") or "")
        or "精诚合作" in str(current_run.get("story_status") or "")
    )
    if lock_xt and "星瞳" in ranked_members:
        ranked_members.remove("星瞳")
        ranked_members.insert(0, "星瞳")

    fighter_placements: list[dict[str, Any]] = []
    for slot_i, (_, bi_pos) in enumerate(blk_values):
        r, c, _, _, _ = _BLOCKS[blocks[bi_pos]]
        name = ranked_members[slot_i] if slot_i < len(ranked_members) else f"主力{slot_i + 1}"
        fighter_placements.append({
            "slot": slot_i + 1,
            "name": name,
            "r": r + 1,
            "c": c + 1,
        })

    # Enumerate unlocked non-fighter card slots
    card_mask = final_mask & ~block_union
    card_slots: list[tuple[int, int, bool, int]] = []  # (idx, k_adj, is_sp, nbr_cards)
    cm = card_mask
    while cm:
        b = cm & -cm
        cm ^= b
        idx = b.bit_length() - 1
        k_adj = sum(1 for adj in blk_adjs if adj & b)
        is_sp = bool(special_mask & b)
        nbr_c = (_NBR8[idx] & card_mask).bit_count()
        card_slots.append((idx, k_adj, is_sp, nbr_c))

    # Gather available cards (bag_cards from live state, fallback owned_cards)
    raw_cards: list[dict[str, Any]] = []
    for src in (core_box_state.get("bag_cards"), current_run.get("owned_cards") if isinstance(current_run, dict) else None):
        if isinstance(src, list):
            for c in src:
                if isinstance(c, dict) and c.get("name"):
                    raw_cards.append(c)
    seen_cn: set[str] = set()
    avail_cards: list[dict[str, Any]] = []
    cards_db = gamedata.get("cards", {}) if isinstance(gamedata, dict) else {}
    for c in raw_cards:
        cn = str(c["name"]).strip()
        if cn and cn not in seen_cn:
            seen_cn.add(cn)
            db_entry = cards_db.get(cn, {}) if isinstance(cards_db.get(cn), dict) else {}
            attr = str(c.get("attr") or db_entry.get("attr") or "")
            avail_cards.append({"name": cn, "attr": attr})

    # Sort cards: 闪闪发光 first, then 年功序列, then 大发明家/讨口子王, then preferred-attr cards, then others
    def _card_prio(c: dict[str, Any]) -> tuple[int, str]:
        nm, attr = c["name"], c["attr"]
        if nm == "闪闪发光":
            return (0, nm)
        if nm == "年功序列":
            return (1, nm)
        if nm in ("大发明家", "讨口子王"):
            return (2, nm)
        if attr and attr in preferred_attrs:
            return (3, nm)
        return (4, nm)
    avail_cards.sort(key=_card_prio)

    used_cells: set[int] = set()
    placed_by_attr: dict[str, list[int]] = {}
    card_placements: list[dict[str, Any]] = []
    for c in avail_cards:
        free = [s for s in card_slots if s[0] not in used_cells]
        if not free:
            break
        nm, attr = c["name"], c["attr"]
        reason = "贴角色格"
        if nm == "闪闪发光":
            best = max(free, key=lambda s: (s[3], s[1], 1 if s[2] else 0))
            reason = f"3×3覆盖{best[3]}张邻卡"
        elif nm == "大发明家":
            crit_rows = {idx // W for idx in placed_by_attr.get("会心", [])}
            best = max(free, key=lambda s: (s[1] + (1 if (s[0] // W) in crit_rows else 0), s[1], 1 if s[2] else 0, s[3]))
            reason = "同行会心+邻角色" if (best[0] // W) in crit_rows else "邻角色吃+2★"
        elif nm == "讨口子王":
            dodge_mask = 0
            for didx in placed_by_attr.get("闪避", []):
                dodge_mask |= _ADJ[didx]
            best = max(free, key=lambda s: (1 if (dodge_mask & (1 << s[0])) else 0, s[1], 1 if s[2] else 0, s[3]))
            reason = "邻闪避卡+3★" if (dodge_mask & (1 << best[0])) else "贴高感知角色"
        elif nm == "年功序列" or ("三角进攻" in box_name and any(s[1] >= 2 for s in free)):
            best = max(free, key=lambda s: (s[1] >= 2, s[1], 1 if s[2] else 0, s[3]))
            reason = "邻接≥2人吃+10★" if best[1] >= 2 else ("特殊格" if best[2] else "贴角色")
        elif "村好剑" in box_name and any(s[2] and s[1] >= 1 for s in free):
            best = max(free, key=lambda s: (s[2] and s[1] >= 1, s[2], s[1], s[3]))
            reason = "特殊格吃初心共鸣" if best[2] else "贴角色"
        elif attr and attr in preferred_attrs:
            best = max(free, key=lambda s: (s[1] >= 2, s[2], s[1], s[3]))
            reason = f"契合{attr}核心位"
        else:
            best = max(free, key=lambda s: (s[1], 1 if s[2] else 0, s[3]))
        used_cells.add(best[0])
        if attr:
            placed_by_attr.setdefault(attr, []).append(best[0])
        card_placements.append({
            "name": nm,
            "r": best[0] // W + 1,
            "c": best[0] % W + 1,
            "reason": reason,
        })

    return fighter_placements, card_placements


def _render_grid_lines(
    base_mask: int,
    final_mask: int,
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


def solve_core_box(
    core_box_state: dict[str, Any],
    current_run: dict[str, Any],
    gamedata: dict[str, Any],
    mode: str = "steady",
    mode_type: str = "pve",
) -> dict[str, Any]:
    """Solve 6x6 Core Box unlocking & fighter/card placement (< 15 ms)."""
    _ = mode  # reserved for aggressive/steady tiebreaks
    t0 = time.perf_counter()
    cb = core_box_state if isinstance(core_box_state, dict) else {}
    run = current_run if isinstance(current_run, dict) else {}
    db = gamedata if isinstance(gamedata, dict) else {}

    req_name = str(cb.get("core_box_name") or run.get("core_box_name") or "").strip()
    box_name, init_unlocked, init_special, preferred_attrs = _match_preset(req_name, db, mode_type)
    live_unlocked, live_special, has_live_grid = _extract_live_masks(cb)
    grid_ok = bool(cb.get("grid_locked_ok")) and has_live_grid and live_unlocked != 0

    base_mask = live_unlocked if grid_ok else init_unlocked
    special_mask = (live_special | init_special) if grid_ok else init_special
    k_val = int(cb.get("unlockable_k") or 0)
    members = run.get("members") if isinstance(run.get("members"), list) else []
    cb_entry = ((db.get("core_boxes") or {}).get(box_name) or {}) if isinstance(db.get("core_boxes"), dict) else {}
    max_slots = int(cb_entry.get("max_slots") or (1 if "聚光灯" in box_name else 3))
    target_b = min(max_slots, max(1, len(members) if members else max_slots))

    live_sol = _solve_from_mask(base_mask, k_val, target_b, special_mask, box_name)
    chosen_sol = live_sol
    suggest_reset = False
    chosen_base = base_mask

    # Compare against free reset (↻ 重置) when live board differs from preset initial
    if grid_ok and live_unlocked != init_unlocked:
        spent_already = max(0, live_unlocked.bit_count() - init_unlocked.bit_count())
        k_reset = k_val + spent_already
        reset_sol = _solve_from_mask(init_unlocked, k_reset, target_b, special_mask, box_name)
        live_ev = live_sol["eval"]
        res_ev = reset_sol["eval"]
        if (
            reset_sol["fighters_fit"] > live_sol["fighters_fit"]
            or (res_ev[0] - live_ev[0] >= 1500)
            or ("三角进攻" in box_name and res_ev[2] >= live_ev[2] + 1 and reset_sol["fighters_fit"] >= live_sol["fighters_fit"])
        ):
            suggest_reset = True
            chosen_sol = reset_sol
            chosen_base = init_unlocked

    order = order_of(chosen_base, chosen_sol["added"])
    fighters, cards = _assign_fighters_and_cards(
        chosen_sol, special_mask, preferred_attrs, run, cb, db, box_name
    )
    grid_lines = _render_grid_lines(
        chosen_base, chosen_sol["mask"], chosen_sol["added"], special_mask, fighters
    )
    score, touch_cnt, multi_cnt, sp_cnt = chosen_sol["eval"]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "core_box_name": box_name,
        "suggest_reset": suggest_reset,
        "fighters_fit": chosen_sol["fighters_fit"],
        "fighters_target": target_b,
        "unlock_order": order,
        "unlock_k_target": chosen_sol["k_target"],
        "fighter_placements": fighters,
        "card_placements": cards,
        "grid_lines": grid_lines,
        "score": score,
        "touch_count": touch_cnt,
        "multi_touch_count": multi_cnt,
        "special_count": sp_cnt,
        "connected": is_connected(chosen_sol["mask"]),
        "elapsed_ms": elapsed_ms,
    }
