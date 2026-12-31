# -*- coding: utf-8 -*-
"""Schema, consistency, and backward-compatibility tests for gamedata.json."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GD_PATH = ROOT / "gamedata.json"


def _load_old_store_module() -> types.ModuleType:
    try:
        src = subprocess.check_output(
            ["git", "show", "3d11a2c:store.py"],
            cwd=str(ROOT),
            text=True,
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, OSError) as exc:
        raise unittest.SkipTest(f"历史提交不可用: {exc}") from exc
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td) / "old_store_v115.py"
        tmp_path.write_text(src, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("old_store_v115", tmp_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


class TestGamedataSchemaAndInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_bytes = GD_PATH.read_bytes()
        cls.raw_text = cls.raw_bytes.decode("utf-8")
        cls.db = json.loads(cls.raw_text)

    def test_compact_single_line_lf(self) -> None:
        self.assertNotIn(b"\r", self.raw_bytes)
        lines = self.raw_text.splitlines()
        self.assertEqual(len(lines), 1)
        re_encoded = json.dumps(self.db, ensure_ascii=False, separators=(",", ":"))
        self.assertEqual(lines[0], re_encoded)

    def test_top_level_shapes_and_clean_release(self) -> None:
        self.assertIsInstance(self.db.get("version"), str)
        self.assertEqual(self.db.get("equipped_protocol_skills"), [])
        self.assertEqual(len(self.db.get("protocols", {})), 41)
        self.assertIsInstance(self.db.get("card_icons"), dict)
        self.assertGreaterEqual(len(self.db["card_icons"]), 1)
        for pn, pv in self.db["protocols"].items():
            self.assertEqual(int(pv.get("user_level") or 0), 0, f"{pn} leaked user_level")
            self.assertEqual(int(pv.get("level") or 0), 0, f"{pn} leaked level")

    def test_old_v115_merge_user_gamedata_compat(self) -> None:
        old_store = _load_old_store_module()
        fake_user = {
            "version": "1.1.4",
            "equipped_protocol_skills": ["奇迹杯", "天师Master", "5 LV.2"],
            "protocols": {
                "奇迹杯": {"user_level": 25, "level": 25, "user_stars": 3, "stars": 3},
                "天师Master": {"user_level": 24, "level": 24, "user_stars": 2, "stars": 2},
                "非白名单假协议": {"user_level": 99},
            },
            "card_icons": {"custom_card": "a1b2" * 20},
            "auto_check_update": False,
        }
        merged = old_store.merge_user_gamedata(self.db, fake_user)
        self.assertEqual(merged["equipped_protocol_skills"], ["奇迹杯", "天师Master"])
        self.assertEqual(merged["protocols"]["奇迹杯"]["user_level"], 25)
        self.assertEqual(merged["protocols"]["奇迹杯"]["user_stars"], 3)
        self.assertEqual(merged["protocols"]["天师Master"]["user_level"], 24)
        self.assertNotIn("非白名单假协议", merged["protocols"])
        self.assertIn("custom_card", merged["card_icons"])
        self.assertIs(merged["auto_check_update"], False)
        self.assertEqual(merged["aliases"]["char_short_names"]["菜菜子Nanako"], "菜菜子")

    def test_c05_core_boxes_and_battle_styles(self) -> None:
        cb = self.db["core_boxes"]
        pr = self.db["core_box_presets"]["presets"]
        rules = self.db["core_box_presets"]["box_rules"]
        for name in cb:
            self.assertIn(name, pr)
            for key in ("max_slots", "preferred_attrs", "pve_rows", "pvp_rows"):
                self.assertEqual(cb[name][key], pr[name][key], f"{name}.{key} mismatch")

        for rk in ("pve_rows", "pvp_rows"):
            tokens = cb["合锋破阵"][rk][0].split()
            self.assertIn("*", tokens[2], f"合锋破阵.{rk} (0,2) should be special")
            self.assertIn("*", tokens[3], f"合锋破阵.{rk} (0,3) should be special")
            sp_count = sum(tok.count("*") for row in cb["合锋破阵"][rk] for tok in row.split())
            self.assertEqual(sp_count, 12, f"合锋破阵.{rk} should have 12 special cells")
        self.assertIn("已核验", cb["合锋破阵"].get("rule_status", ""))
        self.assertEqual(cb["合锋破阵"]["preferred_attrs"], ["破招", "会心"])
        self.assertEqual(rules["合锋破阵"]["corner_bonus"], {"min_fighters": 3, "stars": 5})

        self.assertEqual(cb["区域骑士"]["traits"][2]["req"], "芯盒中恰好有2名角色")
        self.assertEqual(
            rules["村好剑"].get("team_dmg_reduce_pct"),
            {"min_fighters": 2, "value": 10.0},
        )

        style_meta = self.db["battle_styles"]["style_meta"]
        for cn, cv in self.db["characters"].items():
            for sn, attr in (cv.get("styles") or {}).items():
                self.assertIn(sn, style_meta, f"{cn} unknown style {sn}")
                self.assertEqual(attr, style_meta[sn]["attr"], f"{cn}.{sn} attr mismatch")
            for item in cv.get("style_list") or []:
                self.assertIn(item["name"], style_meta)
                self.assertEqual(item["attr"], style_meta[item["name"]]["attr"])
        self.assertEqual(self.db["characters"]["星瞳"]["styles"], {"七杀": "会心/闪避", "破军": "破招"})
        self.assertEqual(self.db["characters"]["永雏塔菲"]["styles"], {"不灭之塔": "格挡", "至高之塔": "任意"})

    def test_c12_cards_and_inherit_costs(self) -> None:
        cards = self.db["cards"]
        self.assertEqual(len(cards), 58)
        self.assertEqual(len(self.db["card_shapes"]), 58)
        self.assertEqual(len(self.db["card_star_rules"]), 58)
        self.assertEqual(cards["高能时刻"]["inherit_cost"], 25000)
        self.assertEqual(cards["绝对专注"]["inherit_cost"], 25000)
        self.assertEqual(cards["无法选中"]["inherit_cost"], 10000)
        self.assertEqual(cards["意志轰炸"]["inherit_cost"], 4000)

    def test_s04_streams_verified_entries(self) -> None:
        by_title: dict[str, list[dict]] = {}
        for s in self.db["streams"]:
            by_title.setdefault(s["title"], []).append(s)

        self.assertEqual(len(by_title["弹唱歌会"]), 1)
        self.assertEqual(
            by_title["弹唱歌会"][0],
            {"title": "弹唱歌会", "req": [1, 1, 0, 1], "fans": 8064, "pts": 182, "common": [0, 27, 0], "extra": [0, 40, 0], "drop_card": "意志轰炸"},
        )
        self.assertEqual(len(by_title["主题歌会"]), 1)
        self.assertEqual(
            by_title["主题歌会"][0],
            {"title": "主题歌会", "req": [1, 1, 1, 0], "fans": 8064, "pts": 182, "common": [32, 0, 0], "extra": [48, 0, 0], "drop_card": "会心一击"},
        )
        self.assertEqual(len(by_title["练琴回"]), 1)
        self.assertEqual(
            by_title["练琴回"][0],
            {"title": "练琴回", "req": [1, 0, 0, 0], "fans": 4032, "pts": 81, "common": [0, 0, 30], "extra": [0, 0, 0], "drop_card": "意志轰炸"},
        )
        self.assertEqual(
            by_title["热门网游"][0],
            {"title": "热门网游", "req": [0, 0, 2, 1], "fans": 5187, "pts": 132, "common": [19, 0, 0], "extra": [32, 0, 0], "drop_card": "自在极意"},
        )
        self.assertTrue(
            any(s["req"] == [2, 0, 2, 2] and s["pts"] == 148 and s["drop_card"] == "中门对狙" for s in by_title["Boss挑战"])
        )

    def test_s05_miracle_cup_modifiers(self) -> None:
        expected = {
            "10": (94, 5402),
            "15": (107, 5402),
            "20": (209, 11516),
            "25": (240, 11516),
            "30": (240, 13200),
        }
        mbl = self.db["protocols"]["奇迹杯"]["main_by_level"]
        for lv_k, (pt, fans) in expected.items():
            mods = mbl[lv_k]["modifiers"]
            self.assertTrue(mods["has_miracle_cup"])
            self.assertEqual(mods["miracle_pt"], pt)
            self.assertEqual(mods["miracle_fans"], fans)

    def test_s06_store_meta_covers_all_protocol_modifier_keys(self) -> None:
        sm = self.db["store_meta"]
        allowed = set()
        for k in ("mod_num_keys", "mod_int_keys", "mod_bool_keys", "mod_str_keys", "mod_dict_keys"):
            allowed.update(sm.get(k) or [])
        missing = []
        for pn, pv in self.db["protocols"].items():
            for mk in (pv.get("main_modifiers") or {}).keys():
                if mk not in allowed:
                    missing.append((pn, "main_modifiers", mk))
            for lv_k, entry in (pv.get("main_by_level") or {}).items():
                for mk in (entry.get("modifiers") or {}).keys():
                    if mk not in allowed:
                        missing.append((pn, f"main_by_level.{lv_k}", mk))
        self.assertEqual(missing, [], f"Missing modifier keys in store_meta: {missing}")

    def test_s13_characters_no_dirty_stats_or_fake_zeros(self) -> None:
        chars = self.db["characters"]
        self.assertEqual(len(chars), 24)
        for cn, cv in chars.items():
            self.assertEqual(cv.get("base_stats"), {}, f"{cn} should have empty base_stats")
            tl = cv.get("talents") or {}
            if tl:
                self.assertTrue(any(tl.values()), f"{cn} has all-zero talents")
            cb = cv.get("captain_buff")
            if isinstance(cb, dict):
                self.assertTrue(cb.get("name") or cb.get("effect"), f"{cn} has empty captain_buff dict")
        self.assertEqual(chars["星瞳"]["talents"], {"歌": 1, "舞": 3, "游": 0, "杂": 1})
        self.assertEqual(chars["七海Nana7mi"]["talents"], {"歌": 1, "舞": 1, "游": 2, "杂": 1})
        self.assertEqual(chars["宣小纸不怕火"]["talents"], {"歌": 1, "舞": 1, "游": 0, "杂": 2})
        self.assertEqual(chars["雪糕cheese"]["talents"], {"歌": 0, "舞": 0, "游": 2, "杂": 1})

    def test_s21_bad_member_tokens_reject_placeholders(self) -> None:
        old_store = _load_old_store_module()
        for bad in ("主力1", "主力2", "队员1", "角色3"):
            self.assertFalse(old_store.is_valid_member_name(bad, self.db), f"{bad} should be rejected")
        for cn in self.db["characters"]:
            self.assertTrue(old_store.is_valid_member_name(cn, self.db), f"{cn} should be valid")

    def test_s23_trimmed_protocol_levels_and_no_stream_catalog(self) -> None:
        self.assertNotIn("catalog", self.db["stream_templates"])
        for pn, pv in self.db["protocols"].items():
            ml = int(pv["max_level"])
            for k in (pv.get("main_by_level") or {}).keys():
                if str(k).isdigit():
                    self.assertLessEqual(int(k), ml, f"{pn} main_by_level key {k} > max_level {ml}")
            for i, sl in enumerate(pv.get("sub_slots") or []):
                self.assertLessEqual(len(sl.get("values") or []), ml, f"{pn} sub_slots[{i}] exceeds {ml}")

    def test_u07_u12_u19_ui_config(self) -> None:
        ui = self.db["ui_config"]
        tut = ui["tutorial_html"]
        sb_title, sb_lines = ui["startup_banner"]
        rb_title, rb_lines = ui["reset_banner"]
        self.assertIn("6 项底牌", tut)
        self.assertNotIn("7 项底牌", tut)
        self.assertNotIn("7 项底牌", rb_title)
        self.assertIn("6项底牌", rb_title)
        for token in ("⇄", "录屏展示模式", "打开运行目录", "↺（新开一局）", "→"):
            self.assertIn(token, tut)
        for bad in ("➔", "7 项", "直识", "窥屏", "联合求解"):
            self.assertNotIn(bad, tut + sb_title + " ".join(sb_lines) + rb_title + " ".join(rb_lines))
        self.assertFalse(sb_title.startswith("【"))
        self.assertFalse(rb_title.startswith("【"))

    def test_u20_char_short_names(self) -> None:
        sn = self.db["aliases"]["char_short_names"]
        self.assertEqual(sn["菜菜子Nanako"], "菜菜子")
        for cn in self.db["characters"]:
            self.assertIn(cn, sn)
            self.assertTrue(sn[cn])
            self.assertIsNone(re.search(r"[\u4e00-\u9fff][A-Za-z]$", sn[cn]), f"truncated short name: {cn}->{sn[cn]}")


if __name__ == "__main__":
    unittest.main()
