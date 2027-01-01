# -*- coding: utf-8 -*-
"""Comprehensive stdlib unittest suite for schedule_solver.py, store.py, and solver.py (schedule-dev)."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import schedule_solver
import solver
import store

ROOT = Path(__file__).resolve().parent.parent


def _load_gd() -> dict:
    with open(ROOT / "gamedata.json", "r", encoding="utf-8") as f:
        return json.load(f)


class ScheduleAndStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.gd_orig = _load_gd()
        schedule_solver.clear_schedule_cache()
        self._save_run_patcher = mock.patch.object(store, "save_current_run", lambda r: None)
        self._save_gd_patcher = mock.patch.object(store, "save_gamedata", lambda d: None)
        self._save_run_patcher.start()
        self._save_gd_patcher.start()

    def tearDown(self) -> None:
        self._save_run_patcher.stop()
        self._save_gd_patcher.stop()

    def test_s01_protocol_equip_keeps_ssr_miracle_cup(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        ss_a = {
            "scene": "PROTOCOL_EQUIP",
            "protocol_equip": {
                "used_cap": 15,
                "max_cap": 16,
                "cards": [
                    {"name": "宏观调整", "cost": 8, "equipped": False},
                    {"name": "奇迹杯", "cost": 10, "equipped": True},
                    {"name": "天师Master", "cost": 5, "equipped": True},
                    {"name": "特饮配方", "cost": 6, "equipped": False},
                ],
                "detail_protocol": {"name": "天师Master", "level": 24, "stars": 1, "cost": 5, "equipped": True},
            },
        }
        res_a = solver.solve_tactics(ss_a, gd, store._empty_run(gd))
        combo_a = res_a["lines"][-1]
        self.assertIn("【奇迹杯】", combo_a)
        self.assertIn("天师Master(LV.24·★1)", res_a["lines"][0])
        self.assertIn("待点选读等级", combo_a)
        self.assertIn("★1", res_a["lines"][1])
        self.assertIn("主:", res_a["lines"][1])
        self.assertNotIn("背包", res_a["title"])

        ss_b = {
            "scene": "PROTOCOL_EQUIP",
            "protocol_equip": {
                "used_cap": 15,
                "max_cap": 16,
                "cards": [
                    {"name": "奇迹杯", "cost": 10, "equipped": True},
                    {"name": "天师Master", "cost": 5, "equipped": True},
                    {"name": "准点下班", "cost": 5, "equipped": False},
                    {"name": "懒人懒福", "cost": 4, "equipped": False},
                ],
                "detail_protocol": {"name": "奇迹杯", "level": 25, "cost": 10, "equipped": True},
            },
        }
        res_b = solver.solve_tactics(ss_b, gd, store._empty_run(gd))
        self.assertIn("奇迹杯(LV.25", res_b["lines"][0])
        self.assertIn("【天师Master】", res_b["lines"][-1])

    def test_s02_harvest_guard_on_missed_badge_and_none_cap(self) -> None:
        for uc in (15, None):
            gd = copy.deepcopy(self.gd_orig)
            gd["equipped_protocol_skills"] = ["奇迹杯", "天师Master"]
            ss_miss = {
                "scene": "PROTOCOL_EQUIP",
                "protocol_equip": {
                    "used_cap": uc,
                    "max_cap": 16 if uc is not None else None,
                    "cards": [
                        {"name": "奇迹杯", "cost": 10, "equipped": False},
                        {"name": "天师Master", "cost": 5, "equipped": True},
                        {"name": "宏观调整", "cost": 8, "equipped": False},
                        {"name": "特饮配方", "cost": 6, "equipped": False},
                    ],
                    "detail_protocol": {"name": "天师Master", "level": 24, "cost": 5, "equipped": True},
                },
            }
            hp = solver.auto_harvest_gamedata(ss_miss, gd)
            self.assertNotIn("奇迹杯", hp.get("unequipped_protocol_skills") or [])
            self.assertFalse(hp.get("equipped_protocol_replace"))
            store._sync_proto_eq(
                gd,
                hp.get("equipped_protocol_skills"),
                hp.get("unequipped_protocol_skills"),
                bool(hp.get("equipped_protocol_replace")),
            )
            self.assertEqual(gd["equipped_protocol_skills"], ["奇迹杯", "天师Master"])

        # Explicit detail_protocol unequip MUST still work even if used_cap is None
        gd_exp = copy.deepcopy(self.gd_orig)
        gd_exp["equipped_protocol_skills"] = ["奇迹杯", "天师Master"]
        ss_exp = {
            "scene": "PROTOCOL_EQUIP",
            "protocol_equip": {
                "used_cap": None,
                "max_cap": None,
                "cards": [],
                "detail_protocol": {"name": "宏观调整", "level": 20, "cost": 8, "equipped": False},
            },
        }
        hp_exp = solver.auto_harvest_gamedata(ss_exp, gd_exp)
        self.assertEqual(hp_exp.get("unequipped_protocol_skills"), ["宏观调整"])

    def test_s03_unmet_stream_never_schedules_live_or_adds_stress(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "早稻叽"]
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {
                "character": "星瞳",
                "stress_cur": 0,
                "is_preview": False,
                "will": 51,
                "logic": 78,
                "sense": 81,
                "stream_cap_ui": 3,
                "streams": [
                    {
                        "title": "主题歌会",
                        "fans": 8064,
                        "pt": 182,
                        "reqs": {"歌": "1/1", "舞": "1/1", "游": "0/1"},
                        "unmet_count": 1,
                        "common_bonus": [32, 0, 0],
                        "host_bonus": [48, 0, 0],
                    }
                ],
            },
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        self.assertIn("暂不可开", res["lines"][0])
        self.assertIn("游1", res["lines"][0])
        self.assertNotIn("播", res["lines"][1])
        self.assertNotIn("→50", res["lines"][1])

    def test_s04_s14_norm_sts_fallback_flags_list_reqs_and_reward_warning(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        c_sts = [
            {
                "title": "弹唱歌会",
                "fans": 8064,
                "pt": 0,
                "reqs": {"歌": [1, 1], "舞": [1, 1], "杂": [1, 1]},
                "common_bonus": [0, 0, 0],
                "host_bonus": [0, 0, 0],
                "reward_warning": True,
                "preview_count": 3,
                "from_ocr": True,
            }
        ]
        norm = schedule_solver._norm_sts(c_sts, gd)[0]
        self.assertEqual(norm["req"], [1, 1, 0, 1])
        self.assertTrue(norm["req_known"])
        self.assertTrue(norm["fans_from_ocr"])
        self.assertFalse(norm["pts_from_ocr"])
        self.assertIn("pts", norm["used_fallback_fields"])
        self.assertGreaterEqual(norm["unmet_count"], 1)
        self.assertTrue(norm["reward_warning"])
        self.assertEqual(norm["preview_count"], 3)

        # Verify reward_warning blocks scheduling as met=1
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "宣小纸不怕火", "七海Nana7mi", "雪糕cheese"]
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {"character": "星瞳", "stress_cur": 0, "stream_cap_ui": 3, "streams": c_sts},
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        self.assertIn("暂不可开", res["lines"][0])
        self.assertNotIn("播+", res["lines"][1])

    def test_s05_miracle_cup_night_chat_and_date_coexist(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        gd["equipped_protocol_skills"] = ["奇迹杯", "宏观调整", "天师Master", "“约会”邀请"]
        gd["protocols"]["奇迹杯"]["user_level"] = 15
        gd["protocols"]["宏观调整"]["user_level"] = 30
        gd["protocols"]["天师Master"]["user_level"] = 24
        gd["protocols"]["“约会”邀请"]["user_level"] = 20
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "宣小纸不怕火", "七海Nana7mi", "雪糕cheese"]
        run["member_stats"] = {
            "星瞳": {"stress": 20, "will": 51, "logic": 78, "sense": 81},
            "宣小纸不怕火": {"stress": 20, "will": 66, "logic": 103, "sense": 80},
            "七海Nana7mi": {"stress": 20, "will": 112, "logic": 94, "sense": 80},
            "雪糕cheese": {"stress": 20, "will": 58, "logic": 77, "sense": 80},
        }
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {
                "character": "星瞳",
                "stress_cur": 20,
                "is_preview": False,
                "will": 51,
                "logic": 78,
                "sense": 81,
                "stream_cap_ui": 3,
                "streams": [
                    {
                        "title": "弹唱歌会",
                        "fans": 8064,
                        "pt": 182,
                        "reqs": {"歌": "1/1", "舞": "1/1", "杂": "1/1"},
                        "common_bonus": [0, 27, 0],
                        "host_bonus": [0, 40, 0],
                    }
                ],
            },
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        l3 = res["lines"][2]
        self.assertIn("夜聊全员-10(1人-30)", l3)
        self.assertIn("+107PT/+5402粉", l3)
        self.assertNotIn("+350PT", l3)
        self.assertIn("若有【约会】可先-20", l3)

    def test_s06_all_protocol_main_modifiers_preserved(self) -> None:
        gd = self.gd_orig
        for pn, p in gd["protocols"].items():
            raw_mm = p.get("main_modifiers") or {}
            if not raw_mm:
                continue
            ev = store.evaluate_protocol_at(pn, level=p["max_level"], db=gd)
            for k in raw_mm:
                self.assertIn(k, ev["active_modifiers"], msg=f"{pn} dropped {k}")

    def test_s07_fmt_mods_shows_core_effects(self) -> None:
        gd = self.gd_orig
        checks = {
            "专注模式": ("全训+15%", "训压+5"),
            "摸鱼技巧": ("全训-30%", "训压-10"),
            "“约会”邀请": ("约会", "约会-20"),
            "雇佣兵": ("雇佣兵",),
            "难忘假日": ("升卡上限+1",),
            "一次买够": ("一次买够折扣",),
            "轮值队长模式": ("轮值队长",),
            "神之一手": ("额外情报",),
            "大发明家": ("送【大发明家】",),
            "特饮配方": ("赐【聚光灯】",),
            "黑幕": ("刷新+5",),
        }
        for pn, expected_tokens in checks.items():
            ev = store.evaluate_protocol_at(pn, level=gd["protocols"][pn]["max_level"], db=gd)
            txt = solver._fmt_mods(ev["active_modifiers"])
            for tok in expected_tokens:
                self.assertIn(tok, txt, msg=f"{pn}: {txt!r} missing {tok!r}")

        self.assertEqual(
            solver._fmt_mods({"stream_fans_pct": 0.12, "stream_pt_pct": 0.12}),
            "直播+12%",
        )

    def test_s08_host_not_duplicated_in_stream_line(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "宣小纸不怕火", "七海Nana7mi", "雪糕cheese"]
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {
                "character": "星瞳",
                "stress_cur": 0,
                "stream_cap_ui": 3,
                "streams": [
                    {
                        "title": "弹唱歌会",
                        "fans": 8064,
                        "pt": 182,
                        "reqs": {"歌": "1/1", "舞": "1/1", "杂": "1/1"},
                        "common_bonus": [0, 27, 0],
                        "host_bonus": [0, 40, 0],
                    }
                ],
            },
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        l1 = res["lines"][0]
        self.assertIn("主持:", l1)
        self.assertIn("协播:", l1)
        self.assertIn("共3/3人", l1)
        host = l1.split("主持:")[1].split(" ")[0]
        self.assertEqual(l1.count(host), 1, msg=f"host {host!r} duplicated in {l1!r}")

    def test_s09_sparse_stream_merge_never_wipes_rich_fields(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["days_left"] = 2
        store.apply_run_patch(
            run,
            {
                "day_plan_cache": {
                    "days_left": 2,
                    "streams": [
                        {
                            "title": "弹唱歌会",
                            "fans": 8064,
                            "pt": 182,
                            "card": "意志轰炸",
                            "common_bonus": [0, 0, 0],
                            "is_hot": True,
                        }
                    ],
                    "scanned_members": ["星瞳"],
                }
            },
            {},
            gd,
        )
        store.apply_run_patch(
            run,
            {
                "day_plan_cache": {
                    "days_left": 2,
                    "streams": [
                        {
                            "title": "弹唱歌会",
                            "fans": 8064,
                            "pt": 0,
                            "card": "",
                            "common_bonus": [0, 27, 0],
                            "is_hot": False,
                        }
                    ],
                    "scanned_members": ["七海Nana7mi"],
                }
            },
            {},
            gd,
        )
        st = run["day_plan_cache"]["streams"][0]
        self.assertEqual(st["pt"], 182)
        self.assertEqual(st["card"], "意志轰炸")
        self.assertTrue(st["is_hot"])
        self.assertEqual(st["common_bonus"], [0, 27, 0])

    def test_s10_schedule_cache_invalidates_on_stream_reqs_or_card_change(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "宣小纸不怕火"]
        run["days_left"] = 2
        ss1 = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2, "fans_k": 10.0},
            "schedule": {
                "character": "星瞳",
                "stress_cur": 0,
                "stream_cap_ui": 2,
                "streams": [
                    {
                        "title": "弹唱歌会",
                        "fans": 8064,
                        "pt": 182,
                        "card": "意志轰炸",
                        "reqs": {"歌": "1/1", "舞": "1/1", "杂": "1/1"},
                        "common_bonus": [0, 27, 0],
                        "host_bonus": [0, 40, 0],
                    }
                ],
            },
        }
        r1 = schedule_solver.solve_schedule_plan(ss1, gd, run)
        self.assertIn("意志轰炸", r1["lines"][0])
        ss2 = copy.deepcopy(ss1)
        ss2["schedule"]["streams"][0]["card"] = "会心一击"
        ss2["schedule"]["streams"][0]["reqs"] = {"歌": "1/1", "舞": "1/1", "游": "0/3"}
        r2 = schedule_solver.solve_schedule_plan(ss2, gd, run)
        self.assertIn("会心一击", r2["lines"][0])
        self.assertIn("暂不可开", r2["lines"][0])

    def test_s11_subtab_merges_protocols_and_fills_passive_fields(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        store.apply_run_patch(
            run,
            {
                "team_board": {
                    "captain": "星瞳",
                    "members": ["星瞳", "宣小纸不怕火", "七海Nana7mi", "雪糕cheese"],
                    "passive_record_score": 69270,
                    "passive_challenge_level": 7,
                }
            },
            {},
            gd,
        )
        self.assertEqual(run["record_score"], 69270)
        self.assertEqual(run["challenge_level"], 7)
        store.apply_run_patch(
            run,
            {"team_board_subtab": {"tab": "protocol", "protocols": [{"name": "好好吃饭", "level": 21}]}},
            {},
            gd,
        )
        store.apply_run_patch(
            run,
            {"team_board_subtab": {"tab": "protocol", "protocols": [{"name": "“约会”邀请", "level": 20}]}},
            {},
            gd,
        )
        self.assertEqual(run["run_protocols"], ["好好吃饭", "“约会”邀请"])
        self.assertEqual(run["protocol_details"]["好好吃饭"]["level"], 21)
        self.assertEqual(run["protocol_details"]["“约会”邀请"]["level"], 20)

    def test_s12_captain_buff_levels_parsed_from_name_or_level(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["captain"] = "星瞳"
        run["captain_buff"] = {"name": "大厂人脉Lv.2", "effect": ""}
        mods2 = store.compute_active_modifiers(run, gd)
        self.assertEqual(mods2.get("free_high_cards"), 2)
        self.assertAlmostEqual(mods2.get("stream_fans_pct"), -0.05)

        run3 = store._empty_run(gd)
        run3["captain"] = "星瞳"
        run3["captain_buff"] = {"name": "大厂人脉Lv.3", "effect": ""}
        mods3 = store.compute_active_modifiers(run3, gd)
        self.assertEqual(mods3.get("free_high_cards"), 2)
        self.assertAlmostEqual(mods3.get("stream_fans_pct"), 0.0)

        # V-08 dict with separate level field
        run_v8 = store._empty_run(gd)
        store.apply_run_patch(
            run_v8,
            {"team_board": {"captain": "星瞳", "captain_buff": {"name": "大厂人脉", "level": 2, "effect": ""}}},
            {},
            gd,
        )
        self.assertEqual(store.compute_active_modifiers(run_v8, gd).get("free_high_cards"), 2)

    def test_s13_unscanned_stats_hint_and_none_stats(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "七海Nana7mi"]
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {
                "character": "星瞳",
                "stress_cur": 0,
                "will": None,
                "logic": None,
                "sense": None,
                "stream_cap_ui": 2,
                "streams": [{"title": "弹唱歌会", "fans": 8064, "pt": 182}],
            },
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        joined = "\n".join(res["lines"])
        self.assertIn("待扫面板", joined)

    def test_s15_objectives_one_of_three_short_circuits_with_label(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        objs = [
            {"text": "训练逻辑：2名队员逻辑达到E-", "done": True},
            {"text": "芯盒摆放：芯盒总星数达到23星", "done": False},
            {"text": "安排直播：团队粉丝数达到14.5k", "done": False},
        ]
        parsed = schedule_solver._parse_objs(objs, gd["cultivation_rules"]["grade_tiers"])
        self.assertTrue(parsed[0])
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "宣小纸不怕火", "七海Nana7mi", "雪糕cheese"]
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "objectives": objs,
            "schedule": {
                "character": "星瞳",
                "stress_cur": 0,
                "stream_cap_ui": 3,
                "streams": [{"title": "弹唱歌会", "fans": 8064, "pt": 182}],
            },
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        self.assertIn("已完成【训练逻辑：2名队员逻辑达到E-】目标，其余可不做", res["lines"][2])

    def test_s16_upsert_gamedata_no_redundant_save(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        gd["protocols"]["天师Master"]["user_level"] = 24
        gd["protocols"]["天师Master"]["cost"] = 5
        saves = []
        with mock.patch.object(store, "load_gamedata", return_value=gd), mock.patch.object(
            store, "save_gamedata", lambda d: saves.append(d)
        ):
            labels1 = store.upsert_gamedata({"protocols": {"天师Master": {"user_level": 24, "cost": 5}}})
            labels2 = store.upsert_gamedata({"protocols": {"天师Master": {"user_level": 24, "cost": 5}}})
            self.assertEqual(labels1, [])
            self.assertEqual(labels2, [])
            self.assertEqual(len(saves), 0)
            labels3 = store.upsert_gamedata({"protocols": {"天师Master": {"user_level": 25, "cost": 5}}})
            self.assertEqual(labels3, ["协议:天师Master"])
            self.assertEqual(len(saves), 1)

    def test_s17_u07_u11_u12_dossier_subtab_titles_and_warehouse(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        gd["equipped_protocol_skills"] = ["奇迹杯", "天师Master"]
        gd["protocols"]["奇迹杯"]["user_level"] = 25
        gd["protocols"]["天师Master"]["user_level"] = 0
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "七海Nana7mi"]
        lines = solver._dossier(run, gd)
        self.assertEqual(len(lines), 6)
        self.assertIn("奇迹杯 LV.25", lines[5])
        self.assertIn("天师Master(未扫等级)", lines[5])

        for eng, zh in (("record", "参赛记录"), ("relay", "中继心得"), ("level", "挑战等级"), ("protocol", "本局协议")):
            r = solver.solve_tactics({"scene": "TEAM_BOARD_SUBTAB", "team_board_subtab": {"tab": eng}}, gd, run)
            self.assertIn(zh, r["title"])
            self.assertNotIn(eng, r["title"])

        rw = solver.solve_tactics(
            {
                "scene": "PROTOCOL_WAREHOUSE",
                "protocol_warehouse": {
                    "protocols": [
                        {"name": "奇迹杯", "level": 25, "stars": 2},
                        {"name": "天师Master", "level": 24, "stars": 1},
                        {"name": "宏观调整", "level": 20, "stars": 1},
                        {"name": "好好吃饭", "level": 21, "stars": 1},
                        {"name": "特饮配方", "level": 10, "stars": 1},
                        {"name": "大发明家", "level": 5, "stars": 1},
                    ]
                },
            },
            gd,
            run,
        )
        self.assertIn("已同步6张", rw["title"])
        self.assertEqual(len(rw["lines"]), 5)
        self.assertIn("LV.25·★2", rw["lines"][0])

    def test_s18_all_high_stress_and_unscanned_stress_marker(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "七海Nana7mi"]
        run["member_stats"] = {
            "星瞳": {"stress": 90, "will": 50, "logic": 50, "sense": 50},
            "七海Nana7mi": {"stress": 90, "will": 50, "logic": 50, "sense": 50},
        }
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {"character": "星瞳", "stress_cur": 90, "streams": [{"title": "弹唱歌会", "fans": 8064, "pt": 182}]},
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        self.assertIn("全员压力过高", res["lines"][0])
        self.assertNotIn("还差", res["lines"][0])

        # Unscanned stress marker for non-scanned member
        run2 = store._empty_run(gd)
        run2["members"] = ["星瞳", "七海Nana7mi"]
        run2["days_left"] = 2
        ss2 = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {"character": "星瞳", "stress_cur": 0, "streams": [{"title": "弹唱歌会", "fans": 8064, "pt": 182}]},
        }
        res2 = schedule_solver.solve_schedule_plan(ss2, gd, run2)
        self.assertIn("?按0估→", res2["lines"][1])

    def test_s19_per_member_train_rates_isolated(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "七海Nana7mi"]
        run["member_train_rates"] = {"星瞳": {"体能训练": [99, 10, 10], "策略训练": [10, 99, 10], "表演训练": [10, 10, 99]}}
        kd, ps, sg, gh, base_u, tr_u = schedule_solver._eval_tr(
            tm=3,
            lm=0,
            anc=-1,
            n=2,
            stats=[[50, 50, 50], [50, 50, 50]],
            cores={0},
            carry=0,
            rates_by_idx=[
                ((99, 10, 10), (10, 99, 10), (10, 10, 99)),
                ((50, 16, 16), (20, 39, 16), (20, 16, 40)),
            ],
            com=(0, 0, 0),
            ext=(0, 0, 0),
            s0=100,
            slots=[(5, 20), (6, 60), (7, 120), (8, 200), (9, 270)],
            c0=7,
            wc=(1, 1, 2),
            ws=(1, 1, 2),
            sb=80.0,
            go=[],
            no_s=False,
            cc={},
        )
        # Max sense gain is 99 (member 0) + 40 (member 1) = 139, NOT 99+99=198
        self.assertLessEqual(ps - 100, 139)
        self.assertGreater(tr_u, 0)

    def test_s20_negated_keywords_do_not_trigger_mods(self) -> None:
        self.assertEqual(store.extract_modifiers_from_text("不会触发约会"), {})
        self.assertEqual(store.extract_modifiers_from_text("禁止宏观调整"), {})
        self.assertEqual(store.extract_modifiers_from_text("触发约会"), {"has_date": True})

    def test_s21_c02_placeholder_names_rejected(self) -> None:
        for bad in ("主力1", "主力2", "队员1", "角色3"):
            self.assertFalse(store.is_valid_member_name(bad, self.gd_orig), msg=bad)
        self.assertTrue(store.is_valid_member_name("星瞳", self.gd_orig))
        self.assertTrue(store.is_valid_member_name("七海Nana7mi", self.gd_orig))

    def test_s22_date_change_clears_stream_cache(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["days_left"] = 2
        store.apply_run_patch(
            run,
            {"day_plan_cache": {"days_left": 2, "date": "06/23", "streams": [{"title": "弹唱歌会", "fans": 8064}], "scanned_members": ["星瞳"]}},
            {},
            gd,
        )
        self.assertEqual(len(run["day_plan_cache"]["streams"]), 1)
        store.apply_run_patch(
            run,
            {"day_plan_cache": {"days_left": 2, "date": "06/24", "streams": [{"title": "练琴回", "fans": 4032}], "scanned_members": ["七海Nana7mi"]}},
            {},
            gd,
        )
        self.assertEqual([x["title"] for x in run["day_plan_cache"]["streams"]], ["练琴回"])
        self.assertEqual(run["day_plan_cache"]["date"], "06/24")

    def test_s24_clean_signature_and_no_db_mutation(self) -> None:
        ev = store.evaluate_protocol_at("天师Master", 24, 1, db=self.gd_orig)
        self.assertTrue(ev["found"])
        self.assertEqual(ev["level"], 24)
        self.assertEqual(ev["stars"], 1)
        gd = copy.deepcopy(self.gd_orig)
        gd["equipped_protocol_skills"] = ["奇迹杯"]
        run = store._empty_run(gd)
        store.apply_run_patch(run, {"equipped_protocol_skills": ["天师Master"], "equipped_protocol_replace": True}, {}, gd)
        self.assertEqual(gd["equipped_protocol_skills"], ["奇迹杯"])

    def test_s25_missing_macro_level_does_not_enable_night_chat(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        run = store._empty_run(gd)
        run["members"] = ["星瞳", "七海Nana7mi"]
        run["run_protocols"] = ["宏观调整"]
        run["protocol_details"] = {}
        run["days_left"] = 2
        ss = {
            "scene": "CHAR_SCHEDULE",
            "top_bar": {"days_left": 2},
            "schedule": {"character": "星瞳", "stress_cur": 0, "streams": [{"title": "弹唱歌会", "fans": 8064, "pt": 182}]},
        }
        res = schedule_solver.solve_schedule_plan(ss, gd, run)
        self.assertNotIn("夜聊", res["lines"][2])

    def test_u20_short_char_name(self) -> None:
        self.assertEqual(store.short_char_name("七海Nana7mi", self.gd_orig), "七海")
        self.assertEqual(store.short_char_name("菜菜子Nanako", self.gd_orig), "菜菜子")
        custom_db = {"aliases": {"char_short_names": {"测试角色ABC": "测角"}}}
        self.assertEqual(store.short_char_name("测试角色ABC", custom_db), "测角")

    def test_r05_file_lock_and_concurrent_writes(self) -> None:
        self.assertTrue(hasattr(store, "FILE_LOCK"))
        self.assertIsInstance(store.FILE_LOCK, type(threading.RLock()))
        with tempfile.TemporaryDirectory() as tmpdir:
            run_path = os.path.join(tmpdir, "current_run.json")
            errors: list[Exception] = []
            with mock.patch.object(store, "CURRENT_RUN_PATH", run_path), mock.patch.object(
                store, "save_current_run", store.save_current_run
            ):
                # Restore real save_current_run inside this test
                self._save_run_patcher.stop()
                try:
                    def _writer(tid: int) -> None:
                        try:
                            for i in range(40):
                                r = store._empty_run(self.gd_orig)
                                r["days_left"] = (tid * 100 + i) % 9 + 1
                                store.save_current_run(r)
                                loaded = store.load_current_run(self.gd_orig)
                                self.assertIn(loaded["days_left"], range(1, 10))
                        except Exception as exc:  # pragma: no cover
                            errors.append(exc)

                    threads = [threading.Thread(target=_writer, args=(t,)) for t in range(5)]
                    for t in threads:
                        t.start()
                    for t in threads:
                        t.join()
                finally:
                    self._save_run_patcher.start()
            self.assertEqual(errors, [])
            leftovers = [f for f in os.listdir(tmpdir) if f.startswith(".tmp_")]
            self.assertEqual(leftovers, [])

    def test_reg_4_6_stream_cap_and_proto_whitelist_and_dedupe(self) -> None:
        gd = copy.deepcopy(self.gd_orig)
        gd["equipped_protocol_skills"] = ["奇迹杯", "5", "天师Master"]
        gd["protocols"]["天师Master"]["user_level"] = 24
        cleaned = store._clean_db(gd)
        self.assertEqual(cleaned["equipped_protocol_skills"], ["奇迹杯", "天师Master"])
        self.assertEqual(store.get_stream_max_people(store._empty_run(cleaned), cleaned), 3)
        self.assertEqual(store.get_stream_max_people(store._empty_run(cleaned), cleaned, ui_cap=2), 2)
        gd_empty = copy.deepcopy(self.gd_orig)
        gd_empty["equipped_protocol_skills"] = []
        self.assertEqual(store.get_stream_max_people(store._empty_run(gd_empty), gd_empty), 1)

        # Repeated opens stay deduplicated at 3
        run = store._empty_run(cleaned)
        run["members"] = ["星瞳", "宣小纸不怕火", "七海Nana7mi", "雪糕cheese"]
        run["days_left"] = 3
        for _ in range(5):
            ss = {
                "scene": "CHAR_SCHEDULE",
                "top_bar": {"days_left": 3},
                "schedule": {
                    "character": "星瞳",
                    "stress_cur": 0,
                    "streams": [
                        {"title": "弹唱歌会", "fans": 8064, "pt": 182},
                        {"title": "主题歌会", "fans": 8064, "pt": 182},
                        {"title": "外卖判官", "fans": 6076, "pt": 198},
                    ],
                },
            }
            r = schedule_solver.solve_schedule_plan(ss, cleaned, run)
            store.apply_run_patch(run, r["run_patch"], r["state_patch"], cleaned)
        self.assertEqual(len(run["day_plan_cache"]["streams"]), 3)

    def test_v118_replay_regression_guards(self) -> None:
        # 1. Partial TEAM_BOARD captain_buff OCR must NOT wipe verified modifiers
        gd = copy.deepcopy(self.gd_orig)
        gd["characters"].setdefault("星瞳", {}).setdefault("captain_buff_levels", {})["2"] = {
            "effect": "商店内每次刷新额外出现2张免费的高品质心得卡，但队伍直播时粉丝收益降低5%",
            "modifiers": {"free_high_cards": 2, "stream_fans_pct": -0.05},
        }
        ss_tb = {
            "scene": "TEAM_BOARD",
            "team_board": {
                "captain": "星瞳",
                "captain_buff": {
                    "name": "大厂人脉Lv.2",
                    "level": 2,
                    "effect": "2张免费的品质心得卡，但队伍直播时粉丝收益降低5%",
                },
            },
        }
        hp_tb = solver.auto_harvest_gamedata(ss_tb, gd)
        self.assertNotIn("characters", hp_tb)
        run = store._empty_run(gd)
        run["captain"] = "星瞳"
        run["captain_buff"] = {
            "name": "大厂人脉Lv.2",
            "effect": "2张免费的品质心得卡，但队伍直播时粉丝收益降低5%",
        }
        mods = store.compute_active_modifiers(run, gd)
        self.assertEqual(mods.get("free_high_cards"), 2)
        self.assertAlmostEqual(float(mods.get("stream_fans_pct") or 0.0), -0.05, places=4)

        # 2. English OCR req keys (sing/dance/game/talk) resolve cleanly without [要求待识别]
        c_sts = [
            {
                "title": "弹唱歌会",
                "fans": 8064,
                "pt": 182,
                "reqs": {"sing": [1, 1], "dance": [1, 1], "talk": [1, 1]},
                "common_bonus": [0, 27, 0],
                "host_bonus": [0, 40, 0],
                "from_ocr": True,
            }
        ]
        norm = schedule_solver._norm_sts(c_sts, gd)[0]
        self.assertEqual(norm["req"], [1, 1, 0, 1])
        self.assertTrue(norm["req_known"])
        run2 = store._empty_run(gd)
        run2["members"] = ["星瞳", "七海Nana7mi", "宣小纸不怕火", "雪糕cheese"]
        run2["days_left"] = 2
        res_sch = schedule_solver.solve_schedule_plan(
            {
                "scene": "CHAR_SCHEDULE",
                "top_bar": {"days_left": 2},
                "schedule": {"character": "星瞳", "stress_cur": 0, "stream_cap_ui": 3, "streams": c_sts},
            },
            gd,
            run2,
        )
        self.assertNotIn("要求待识别", res_sch["lines"][0])

        # 3. PROTOCOL_WAREHOUSE never downgrades user_level and shows active modifiers on detail view
        gd["protocols"]["天师Master"]["user_level"] = 24
        gd["protocols"]["天师Master"]["level"] = 24
        ss_pw_low = {
            "scene": "PROTOCOL_WAREHOUSE",
            "protocol_warehouse": {"is_detail": False, "protocols": [{"name": "天师Master", "level": 1}]},
        }
        hp_pw_low = solver.auto_harvest_gamedata(ss_pw_low, gd)
        self.assertNotIn("user_level", hp_pw_low.get("protocols", {}).get("天师Master", {}))
        ss_pw_det = {
            "scene": "PROTOCOL_WAREHOUSE",
            "protocol_warehouse": {"is_detail": True, "protocols": [{"name": "天师Master", "level": 24, "stars": 1}]},
        }
        res_pw = solver.solve_tactics(ss_pw_det, gd, run)
        self.assertIn("LV.24", res_pw["lines"][0])
        self.assertNotIn("LV.1", res_pw["lines"][0])

        # 4. Unsynced roster hint on CHAR_SCHEDULE when n < max_p
        run3 = store._empty_run(gd)
        run3["members"] = ["星瞳"]
        res_unsync = schedule_solver.solve_schedule_plan(
            {
                "scene": "CHAR_SCHEDULE",
                "top_bar": {"days_left": 2},
                "schedule": {"character": "星瞳", "stress_cur": 0, "stream_cap_ui": 3, "streams": c_sts},
            },
            gd,
            run3,
        )
        self.assertTrue(any("建档提示" in ln for ln in res_unsync["lines"]))

        # 5. QUEUE_STRATEGY includes 当前评定1708vs912; SETTLEMENT omits 星数 0 and warns against mid-run reset
        res_qs = solver.solve_tactics(
            {
                "scene": "QUEUE_STRATEGY",
                "queue_strategy": {
                    "round_label": "ROUND.1",
                    "enemy_first_strategy": "格挡",
                    "our_strategy": "破招",
                    "our_rating": 1708,
                    "enemy_rating": 912,
                    "slots": [{"side": "our", "slot": 1, "counter": 854, "block": 860, "crit": 1426, "dodge": 160}],
                },
            },
            gd,
            run,
        )
        self.assertIn("当前评定1708vs912", res_qs["lines"][0])
        res_st = solver.solve_tactics({"scene": "SETTLEMENT", "top_bar": {"stars": 0}}, gd, run)
        self.assertNotIn("星数 0", res_st["lines"][0])
        self.assertIn("单场结束请继续赛程", res_st["lines"][0])
        self.assertIn("仅当整局赛事彻底打完", res_st["lines"][0])

    def test_v119_account_profile_and_prerun_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prof_path = os.path.join(td, "account_profile.json")
            with mock.patch.object(store, "ACCOUNT_PROFILE_PATH", prof_path):
                gd_f = copy.deepcopy(self.gd_orig)
                # 1. Clean factory start has wizard_completed=False
                p0 = store.load_account_profile(gd_f)
                self.assertFalse(p0["wizard_completed"])
                self.assertFalse(store.check_protocol_equip_sync(p0)["complete"])

                # 2. Unlimited capacity (25/30P) + scroll/missing_levels -> complete
                p1, _ = store.upsert_account_profile(
                    {
                        "max_protocol_cap": 30,
                        "used_protocol_cap": 25,
                        "equipped_protocols": ["奇迹杯", "天师Master"],
                        "protocols": {
                            "奇迹杯": {"level": 30, "stars": 1, "cost": 10},
                            "天师Master": {"stars": 2, "cost": 5},
                        },
                    },
                    gd_f,
                )
                ck1 = store.check_protocol_equip_sync(p1)
                self.assertFalse(ck1["complete"])
                self.assertTrue(ck1["need_scroll"])
                self.assertEqual(ck1["missing_levels"], ["天师Master"])

                # Finish equipping all 25P with levels
                p2, _ = store.upsert_account_profile(
                    {
                        "equipped_protocols": ["奇迹杯", "天师Master", "宏观调整", "神之一手"],
                        "protocols": {
                            "天师Master": {"level": 24, "stars": 2, "cost": 5},
                            "宏观调整": {"level": 20, "stars": 1, "cost": 7},
                            "神之一手": {"level": 20, "stars": 4, "cost": 3},
                        },
                        "characters": {
                            "雪糕cheese": {"stars": 4, "affection": 15, "talents": {"歌": 0, "舞": 1, "游": 2, "杂": 2}},
                            "早稻叽": {"stars": 4, "affection": 7, "talents": {"歌": 3, "舞": 1, "游": 0, "杂": 1}, "locked_styles": ["不存在锁定流派"]},
                        },
                    },
                    gd_f,
                )
                self.assertTrue(p2["wizard_completed"])
                self.assertTrue(store.check_protocol_equip_sync(p2)["complete"])

                # 3. apply_profile_to_gamedata overrides talents & levels in memory only
                gd_mem = copy.deepcopy(gd_f)
                store.apply_profile_to_gamedata(gd_mem, p2)
                self.assertEqual(gd_mem["characters"]["雪糕cheese"]["talents"], {"歌": 0, "舞": 1, "游": 2, "杂": 2})
                self.assertEqual(gd_mem["protocols"]["神之一手"]["user_stars"], 4)
                self.assertEqual(gd_mem["max_protocol_cap"], 30)
                self.assertNotEqual(gd_f["characters"]["雪糕cheese"]["talents"], {"歌": 0, "舞": 1, "游": 2, "杂": 2})

                # 4. 0/10P empty loadout also counts as complete wizard calibration
                p_zero, _ = store.upsert_account_profile(
                    {"max_protocol_cap": 10, "used_protocol_cap": 0, "equipped_protocols": [], "equipped_protocol_replace": True},
                    gd_f,
                )
                self.assertTrue(store.check_protocol_equip_sync(p_zero)["complete"])

                # 5. Slot-capped _relay_knapsack respects max_slots=2
                cards = [
                    {"name": "意志轰炸", "level": 2, "cost": 4000},
                    {"name": "绝对专注", "level": 6, "cost": 25000},
                    {"name": "联动", "level": 5, "cost": 25000},
                    {"name": "高能时刻", "level": 5, "cost": 25000},
                ]
                picks2 = solver._relay_knapsack(cards, 90000, gd_mem, max_slots=2)
                self.assertLessEqual(len(picks2), 2)

                # 6. Combat style skips locked styles
                gd_mem["account_characters"] = {"七海Nana7mi": {"locked_styles": ["心之渊"]}}
                run = store._empty_run(gd_mem)
                run["core_box_name"] = "区域骑士"
                res_cs = solver.solve_tactics(
                    {"scene": "COMBAT_STYLE", "combat_style": {"character": "七海Nana7mi", "will": 100, "styles": [{"name": "心之渊", "locked": True}, {"name": "鲨之海", "locked": False}]}},
                    gd_mem,
                    run,
                )
                self.assertIn("鲨之海", res_cs["lines"][1])
                self.assertIn("好感未解锁", res_cs["lines"][1])


if __name__ == "__main__":
    unittest.main()
