# -*- coding: utf-8 -*-
"""Unit tests for corebox_solver.py and corebox/shop/strategy paths in solver.py."""
from __future__ import annotations

import copy
import inspect
import json
import time
import unittest
from pathlib import Path

import corebox_solver as cs
import solver as sv

ROOT = Path(__file__).resolve().parent.parent
BASE_GD = json.loads((ROOT / "gamedata.json").read_text("utf-8"))

BAG_10 = [
    {"name": "逻辑瞄准", "attr": "会心", "level": 1, "cid": "逻辑瞄准#1"},
    {"name": "小巧思", "attr": "闪避", "level": 1, "cid": "小巧思#1"},
    {"name": "全面戒备", "attr": "格挡", "level": 1, "cid": "全面戒备#1"},
    {"name": "意志轰炸", "attr": "破招", "level": 1, "cid": "意志轰炸#1"},
    {"name": "心之壁", "attr": "格挡", "level": 1, "cid": "心之壁#1"},
    {"name": "高能时刻", "attr": "会心", "level": 1, "cid": "高能时刻#1"},
    {"name": "奖池叠加", "attr": "会心", "level": 1, "cid": "奖池叠加#1"},
    {"name": "无法选中", "attr": "闪避", "level": 1, "cid": "无法选中#1"},
    {"name": "绝对专注", "attr": "会心", "level": 1, "cid": "绝对专注#1"},
    {"name": "掌控节奏", "attr": "闪避", "level": 1, "cid": "掌控节奏#1"},
]

RUN_FULL = {
    "members": ["星瞳", "七海Nana7mi", "宣小纸不怕火", "雪糕cheese"],
    "member_stats": {
        "星瞳": {"will": 200, "logic": 196, "sense": 300},
        "七海Nana7mi": {"will": 200, "logic": 196, "sense": 300},
        "宣小纸不怕火": {"will": 150, "logic": 150, "sense": 150},
        "雪糕cheese": {"will": 150, "logic": 150, "sense": 150},
    },
    "core_box_name": "区域骑士",
}


class TestCoreBoxSolver(unittest.TestCase):
    def setUp(self) -> None:
        cs.reload_corebox_gamedata(copy.deepcopy(BASE_GD))
        sv.clear_solver_cache()

    def tearDown(self) -> None:
        cs.reload_corebox_gamedata(copy.deepcopy(BASE_GD))
        sv.clear_solver_cache()

    # --- C-01 & C-06 ---
    def test_qishi_beats_player_baseline_and_is_deterministic(self) -> None:
        runs = []
        for _ in range(10):
            cs.clear_corebox_cache()
            r = cs.solve_core_box(
                {"core_box_name": "区域骑士", "unlockable_k": 14, "bag_cards": BAG_10},
                RUN_FULL,
                BASE_GD,
            )
            sig = (
                r["pred_stars"],
                r["combat_power"],
                r["feat_on_special"],
                tuple(r["unlock_order"]),
                tuple((c["name"], c["r"], c["c"], c["stars"]) for c in r["card_placements"]),
            )
            runs.append(sig)
        self.assertEqual(len(set(runs)), 1, "10 cold runs must be bit-for-bit identical")
        stars, cp, feat, order, _ = runs[0]
        self.assertGreaterEqual(stars, 101)
        self.assertGreaterEqual(cp, 3745.81)
        self.assertGreaterEqual(feat, 4)
        self.assertEqual(len(order), 14)

        t0 = time.perf_counter()
        hot = cs.solve_core_box(
            {"core_box_name": "区域骑士", "unlockable_k": 14, "bag_cards": BAG_10},
            RUN_FULL,
            BASE_GD,
        )
        hot_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLessEqual(hot_ms, 120.0)
        self.assertEqual(hot["pred_stars"], stars)

    def test_qishi_2_fighters_also_beats_player(self) -> None:
        run_2f = {**RUN_FULL, "members": ["七海Nana7mi", "星瞳"]}
        r = cs.solve_core_box(
            {"core_box_name": "区域骑士", "unlockable_k": 14, "bag_cards": BAG_10},
            run_2f,
            BASE_GD,
        )
        self.assertGreaterEqual(r["pred_stars"], 101)
        self.assertGreaterEqual(r["combat_power"], 3745.81)
        self.assertGreaterEqual(r["feat_on_special"], 4)

    def test_all_boxes_use_full_unlock_budget_at_k4(self) -> None:
        for bn in ("村好剑", "三角进攻", "区域骑士", "聚光灯", "合锋破阵"):
            cs.clear_corebox_cache()
            r = cs.solve_core_box(
                {"core_box_name": bn, "unlockable_k": 4, "bag_cards": BAG_10[:6]},
                RUN_FULL,
                BASE_GD,
            )
            self.assertEqual(len(r["unlock_order"]), 4, bn)
            self.assertTrue(r["connected"], bn)

    # --- C-02 ---
    def test_unknown_box_and_empty_members_no_placeholders(self) -> None:
        self.assertIsNone(cs._match_preset("", BASE_GD))
        self.assertIsNone(cs._match_preset("   ", BASE_GD))
        self.assertIsNone(cs._match_preset("未知芯盒", BASE_GD))
        self.assertEqual(cs._match_preset("《区域骑士》", BASE_GD)[0], "区域骑士")

        for scene, key in (("CORE_BOX", "core_box"), ("SHOP_CORE_BOX", "shop")):
            out = sv.solve_tactics(
                {"scene": scene, key: {"core_box_name": "", "unlockable_k": 4, "bag_cards": BAG_10[:3]}},
                BASE_GD,
                {},
            )
            self.assertIsNone(out["board_layout"])
            self.assertNotIn("三角进攻", out["title"])
            self.assertNotIn("村好剑", out["title"])

        out_nomem = sv.solve_tactics(
            {"scene": "CORE_BOX", "core_box": {"core_box_name": "区域骑士", "unlockable_k": 4, "bag_cards": BAG_10[:3], "board_fighters": 2}},
            BASE_GD,
            {},
        )
        joined = "\n".join(out_nomem["lines"])
        self.assertNotIn("主力1", joined)
        self.assertNotIn("主力2", joined)
        self.assertIn("未扫队伍", joined)

    # --- C-03 & C-13 ---
    def test_shop_real_k_budget_and_missing_card_gate(self) -> None:
        shop_low = {
            "scene": "SHOP_CORE_BOX",
            "shop": {
                "core_box_name": "区域骑士",
                "total_pt": 50,
                "items": [
                    {"name": "情绪雪崩", "price": 360, "attr": "破招", "owned": False, "is_free": False},
                    {"name": "钢铁意志", "price": 60, "attr": "格挡", "owned": False, "is_free": False},
                ],
                "bag_cards": BAG_10 + [{"name": "战歌起", "attr": "破招", "level": 1}],
            },
        }
        r_low = sv.solve_tactics(shop_low, BASE_GD, {**RUN_FULL, "unlocked_budget_k": 4})
        self.assertEqual(r_low["board_layout"]["unlock_k_target"], 4)
        sell_line = r_low["lines"][-1]
        self.assertNotIn("逻辑瞄准", sell_line)
        self.assertNotIn("意志轰炸", sell_line)

        shop_pt60 = {
            "scene": "SHOP_CORE_BOX",
            "shop": {
                "core_box_name": "区域骑士",
                "total_pt": 60,
                "unlockable_k": 4,
                "items": [
                    {"name": "钢铁意志", "price": 60, "attr": "格挡", "owned": False, "is_free": False},
                    {"name": "不内耗", "price": 60, "attr": "格挡", "owned": False, "is_free": False},
                ],
                "bag_cards": BAG_10[:5],
            },
        }
        sv.clear_solver_cache()
        r_60 = sv.solve_tactics(shop_pt60, BASE_GD, {**RUN_FULL, "unlocked_budget_k": 4})
        buy_line = r_60["lines"][0]
        # Only one 60PT card can be recommended within a 60PT budget.
        self.assertLessEqual(buy_line.count("60PT"), 1)
        if "买【" in buy_line:
            self.assertIn("→(", buy_line)

        shop_miss = {
            "scene": "SHOP_CORE_BOX",
            "shop": {
                "core_box_name": "区域骑士",
                "total_pt": 1769,
                "bag_cards": [{"name": "意志轰炸"}],
                "board_total_cards": 10,
                "board_unknown_count": 2,
                "items": [{"name": "不内耗", "price": 360, "attr": "格挡", "owned": False, "is_free": False}],
            },
        }
        sv.clear_solver_cache()
        r_miss = sv.solve_tactics(shop_miss, BASE_GD, RUN_FULL)
        self.assertIsNone(r_miss["board_layout"])
        self.assertNotIn("买【不内耗】", "\n".join(r_miss["lines"]))

        shop_zero_not_free = {
            "scene": "SHOP_CORE_BOX",
            "shop": {
                "core_box_name": "区域骑士",
                "total_pt": None,
                "items": [
                    {"name": "钢铁意志", "price": 0, "attr": "格挡", "owned": False, "is_free": False},
                    {"name": "放手一搏", "price": None, "attr": "破招", "owned": False, "is_free": False},
                ],
                "bag_cards": BAG_10,
            },
        }
        sv.clear_solver_cache()
        r_p0 = sv.solve_tactics(shop_zero_not_free, BASE_GD, {**RUN_FULL, "unlocked_budget_k": 14})
        txt_p0 = "\n".join(r_p0["lines"])
        self.assertNotIn("白嫖", txt_p0)
        self.assertIn("PT待确认", txt_p0)
        self.assertIn("价格待识别", txt_p0)

    # --- C-04 ---
    def test_queue_strategy_filters_used_and_shows_ring_and_burst(self) -> None:
        r_qs = sv.solve_tactics(
            {
                "scene": "QUEUE_STRATEGY",
                "queue_strategy": {
                    "enemy_first_strategy": "会心",
                    "our_strategy": "闪避",
                    "used_strategies": ["格挡"],
                    "round": 2,
                    "burst_rule": "共鸣（对抗胜利+30，触发破招+35）",
                    "slots": [{"side": "our", "crit": 1426, "dodge": 160, "counter": 854, "block": 860}],
                },
            },
            BASE_GD,
            RUN_FULL,
        )
        txt = "\n".join(r_qs["lines"])
        self.assertIn("ROUND.2", txt)
        self.assertNotIn("我选【格挡】", txt)
        self.assertIn("我选【破招】", txt)
        self.assertIn("破招>格挡>会心>闪避>破招", txt)
        self.assertIn("爆点", txt)
        self.assertIsNone(r_qs["board_layout"])

    # --- C-05 (code side) ---
    def test_blocks_adj_uses_bitwise_or_not_sum(self) -> None:
        # Regression test: overlapping orthogonal neighbors of a 2x2 block must not carry-add
        for r, c, bmask, badj, cells in cs._BLOCKS:
            expected_adj = 0
            for x in cells:
                expected_adj |= cs._ADJ[x]
            expected_adj &= ~bmask
            self.assertEqual(badj, expected_adj, f"_BLOCKS ({r},{c}) badj mismatch")
            self.assertEqual(badj & bmask, 0, f"_BLOCKS ({r},{c}) badj overlaps self")

    def test_hefeng_corner_bonus_min_fighters_and_special_cell(self) -> None:
        _, _, sp_m, pref, _ = cs._match_preset("合锋破阵", BASE_GD, "pve")
        self.assertTrue(bool(sp_m & (1 << 2)), "(0,2) must be special cell")
        self.assertEqual(pref, ["破招", "会心"])
        self.assertEqual(cs._CORNERS, {0, 4, 20, 24})
        sp = cs.resolve_card_spec({"name": "意志轰炸", "level": 1}, BASE_GD["cards"])
        # Verify ALL 4 corner 2x2 blocks (bi=0,4,20,24) grant +5 corner bonus with 3 fighters
        corner_cases = [
            (0, (2, 12, 14), 2),     # bi=0 (0,0), adj card (0,2)=2
            (4, (0, 12, 14), 3),     # bi=4 (0,4), adj card (0,3)=3
            (20, (0, 4, 14), 18),    # bi=20 (4,0), adj card (3,0)=18
            (24, (0, 4, 12), 27),    # bi=24 (4,4), adj card (4,3)=27
        ]
        for c_bi, others, adj_cell in corner_cases:
            fb3 = [
                ("星瞳", c_bi, 100, 100, 100),
                ("七海Nana7mi", others[0], 100, 100, 100),
                ("永雏塔菲", others[1], 100, 100, 100),
            ]
            ev3 = cs.evaluate_board("合锋破阵", pref, sp_m, fb3, [(adj_cell, sp)], 300)
            # Base Lv.1 + adjacent fighter (+2) + corner_bonus (+5) = 8 minimum
            self.assertGreaterEqual(ev3["card_stars"][0], 8, f"corner bi={c_bi} cell={adj_cell} missed +5★!")

    def test_team_dmg_reduce_pct_rule_applied(self) -> None:
        gd_mod = copy.deepcopy(BASE_GD)
        gd_mod["core_box_presets"]["box_rules"]["村好剑"]["team_dmg_reduce_pct"] = {
            "min_fighters": 2,
            "value": 10.0,
        }
        cs.reload_corebox_gamedata(gd_mod)
        _, _, sp_m, pref, _ = cs._match_preset("村好剑", gd_mod, "pve")
        fb2 = [("星瞳", 6, 200, 200, 200), ("七海Nana7mi", 18, 200, 200, 200)]
        ev_with = cs.evaluate_board("村好剑", pref, sp_m, fb2, [], 400)

        gd_no = copy.deepcopy(BASE_GD)
        gd_no["core_box_presets"]["box_rules"]["村好剑"].pop("team_dmg_reduce_pct", None)
        cs.reload_corebox_gamedata(gd_no)
        ev_without = cs.evaluate_board("村好剑", pref, sp_m, fb2, [], 400)
        self.assertGreater(ev_with["combat_power"], ev_without["combat_power"])

    # --- C-07 ---
    def test_cache_key_tracks_stats_styles_and_cells(self) -> None:
        r_low = {**RUN_FULL, "member_stats": {m: {"will": 50, "logic": 50, "sense": 50} for m in RUN_FULL["members"]}}
        r_high = {**RUN_FULL, "member_stats": {m: {"will": 600, "logic": 600, "sense": 600} for m in RUN_FULL["members"]}}
        cb_in = {"scene": "CORE_BOX", "core_box": {"core_box_name": "区域骑士", "unlockable_k": 14, "bag_cards": BAG_10}}
        o1 = sv.solve_tactics(cb_in, BASE_GD, r_low)
        o2 = sv.solve_tactics(cb_in, BASE_GD, r_high)
        self.assertNotEqual(o1["core_box_meta"]["score"], o2["core_box_meta"]["score"])

        cs.clear_corebox_cache()
        ca = cs.solve_core_box(
            {"core_box_name": "区域骑士", "unlockable_k": 8, "cells": [[{"state": "card", "card": "钢铁意志", "attr": "格挡"}]]},
            RUN_FULL,
            BASE_GD,
        )
        cb = cs.solve_core_box(
            {"core_box_name": "区域骑士", "unlockable_k": 8, "cells": [[{"state": "card", "card": "不内耗", "attr": "格挡"}]]},
            RUN_FULL,
            BASE_GD,
        )
        self.assertNotEqual(
            [c["name"] for c in ca["card_placements"]],
            [c["name"] for c in cb["card_placements"]],
        )
        k_a = cs.make_corebox_cache_key("区域骑士", "pve", 8, None, RUN_FULL, cells=[[{"state": "card", "card": "钢铁意志"}]])
        k_b = cs.make_corebox_cache_key("区域骑士", "pve", 8, None, RUN_FULL, cells=[[{"state": "card", "card": "不内耗"}]])
        self.assertNotEqual(k_a, k_b)

    # --- C-08 ---
    def test_est_k_init_unlocked_and_zero_sense(self) -> None:
        def _k(bn: str, sense: int) -> int:
            return sv._est_k({"members": ["星瞳"], "member_stats": {"星瞳": {"sense": sense}}}, BASE_GD, bn)

        self.assertEqual(_k("村好剑", 0), 0)
        self.assertEqual(_k("村好剑", 20), 1)
        self.assertEqual(_k("区域骑士", 0), 0)
        self.assertEqual(_k("区域骑士", 20), 1)

    # --- C-09 ---
    def test_lines_not_truncated_coord_hint_suggest_reset_and_style_attr(self) -> None:
        run_st = {**RUN_FULL, "member_styles": {"星瞳": "破军", "七海Nana7mi": "心之渊"}}
        res = sv.solve_tactics(
            {
                "scene": "CORE_BOX",
                "core_box": {
                    "core_box_name": "区域骑士",
                    "unlockable_k": 14,
                    "bag_cards": BAG_10,
                    "current_unlocked_mask": 1 << 0,
                },
            },
            BASE_GD,
            run_st,
        )
        txt = "\n".join(res["lines"])
        self.assertIn("坐标=(行,列)", txt)
        self.assertIn("先重置", txt)
        self.assertTrue(res["board_layout"]["suggest_reset"])
        for c in BAG_10:
            self.assertIn(c["name"], txt)
        fighters = res["board_layout"]["fighters"]
        style_attrs = {f["name"]: f["style_attr"] for f in fighters}
        self.assertEqual(style_attrs.get("星瞳"), "破招")
        self.assertEqual(style_attrs.get("七海Nana7mi"), "格挡")
        for c in res["board_layout"]["cards"]:
            self.assertIn("special", c)
            self.assertIn("cid", c)

    # --- C-10 ---
    def test_collect_inv_shop_keeps_equipped_trait_cards(self) -> None:
        inv = sv._collect_inv(
            {
                "core_box_name": "区域骑士",
                "equipped_trait_cards": [{"name": "心之壁"}, {"name": "掌控节奏"}],
                "bag_cards": [{"name": "意志轰炸"}],
                "board_total_cards": 10,
                "board_unknown_count": 0,
            },
            {},
            BASE_GD,
            is_shop=True,
        )
        self.assertEqual([c["name"] for c in inv["merged_bag"]], ["意志轰炸", "心之壁", "掌控节奏"])
        self.assertEqual(inv["missing_cards"], 8)

    # --- C-11 ---
    def test_card_upgrade_and_combat_style_recommendations(self) -> None:
        r_cu = sv.solve_tactics(
            {
                "scene": "CARD_UPGRADE",
                "card_upgrade": {
                    "pt": 350,
                    "shop_level": 2,
                    "cards": [
                        {"name": "高能时刻", "level": 1},
                        {"name": "意志轰炸", "level": 2},
                        {"name": "小巧思", "level": 1},
                    ],
                },
            },
            BASE_GD,
            RUN_FULL,
        )
        cu_txt = "\n".join(r_cu["lines"])
        self.assertIn("推荐升级", cu_txt)
        self.assertIn("100PT", cu_txt)
        self.assertIn("1张满级跳过", cu_txt)
        self.assertNotIn("【意志轰炸】LV2→", cu_txt)

        r_cs = sv.solve_tactics(
            {"scene": "COMBAT_STYLE", "combat_style": {"character": "星瞳", "will": 140}},
            BASE_GD,
            RUN_FULL,
        )
        self.assertIn("推荐切", "\n".join(r_cs["lines"]))

        r_taffy = sv.solve_tactics(
            {"scene": "COMBAT_STYLE", "combat_style": {"character": "永雏塔菲", "will": 140}},
            BASE_GD,
            RUN_FULL,
        )
        self.assertIn("闪避强制为0", "\n".join(r_taffy["lines"]))

    # --- C-12 ---
    def test_relay_knapsack_handles_more_than_12_cards(self) -> None:
        # 14 low-rarity cards + 1 high-rarity card at index 14 (cost 25000)
        cards = [{"name": "逻辑瞄准", "level": 1, "cost": 20000}] * 14
        cards.append({"name": "高能时刻", "level": 5, "cost": 25000})
        cards.extend([{"name": "钢铁意志", "level": 1, "cost": 20000}] * 3)
        picks = sv._relay_knapsack(cards, 25000, BASE_GD)
        self.assertEqual([p[0] for p in picks], ["高能时刻"])
        self.assertLessEqual(sum(p[1] for p in picks), 25000)

    # --- C-14 ---
    def test_reload_gamedata_and_no_dead_mode_param(self) -> None:
        self.assertNotIn("mode", inspect.signature(cs.solve_core_box).parameters)
        gd_mod = copy.deepcopy(BASE_GD)
        cid_yz = str(gd_mod["cards"]["意志轰炸"]["card_id"])
        gd_mod["card_star_rules"][cid_yz] = [{"v": 5}]  # 意志轰炸 -> +5 flat
        cs.reload_corebox_gamedata(gd_mod)
        _, _, sp_m, pref, _ = cs._match_preset("三角进攻", gd_mod, "pve")
        sp = cs.resolve_card_spec({"name": "意志轰炸", "level": 1}, gd_mod["cards"])
        ev = cs.evaluate_board("三角进攻", pref, sp_m, [], [(0, sp)], 0)
        self.assertEqual(ev["card_stars"], [6])

        r = cs.solve_core_box(
            {"core_box_name": "区域骑士", "unlockable_k": 4, "bag_cards": BAG_10[:3]},
            RUN_FULL,
            gd_mod,
        )
        self.assertIsNone(r["alt_box_tip"])


if __name__ == "__main__":
    unittest.main()
