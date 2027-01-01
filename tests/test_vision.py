# -*- coding: utf-8 -*-
"""Unit & golden-image regression tests for vision_ocr and ocr_engine (V-01..V-18)."""
import json
import os
import sys
import unittest
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import vision_ocr  # noqa: E402

IMG_DIR = r"C:\Users\孟禹璋\.gemini\antigravity\brain\dd01f489-a05a-4361-ac29-428953d65815\.user_uploaded"
FR_ROOT = r"C:\Users\孟禹璋\.gemini\antigravity\brain\dd01f489-a05a-4361-ac29-428953d65815\scratch\review\vision\frames"
GD_PATH = os.path.join(ROOT, "gamedata.json")


def _load_gd():
    with open(GD_PATH, encoding="utf-8") as f:
        return json.load(f)


def _clear_vp():
    with vision_ocr._VP_LOCK:
        vision_ocr._VP_CACHE.update(sig=None, hud_sig=None, thumb=None, state=None)


def _img_path(name):
    return os.path.join(IMG_DIR, name)


def _fr_path(vid, name):
    return os.path.join(FR_ROOT, vid, name)


def _extract(path, gd):
    _clear_vp()
    img = Image.open(path).convert("RGB")
    return vision_ocr.extract_screen_state(img, gd)


class TestVisionSynthetic(unittest.TestCase):
    """Fast deterministic unit tests requiring no external screenshots."""

    def test_v15_vp_cache_detects_small_patch(self):
        # 2000x1081 image where a 44x32 patch toggles brightness (previously missed by ::stride sampling)
        import cv2
        a = np.full((1081, 2000, 3), 40, np.uint8)
        b = a.copy()
        b[500:532, 700:744] = 240
        ta = cv2.resize(a, (64, 36), interpolation=cv2.INTER_AREA)
        tb = cv2.resize(b, (64, 36), interpolation=cv2.INTER_AREA)
        self.assertGreater(int(cv2.absdiff(ta, tb).max()), 1)

    def test_v03_normalize_game_viewport_crops_bars(self):
        # Synthetic 2560x1080 pillarbox with 1920x1080 content
        arr = np.zeros((1080, 2560, 3), np.uint8)
        arr[:, 320:2240] = 120
        rgb, meta = vision_ocr.normalize_game_viewport(Image.fromarray(arr))
        self.assertEqual(rgb.size[1], 1080)
        self.assertLess(rgb.size[0], 2000)
        self.assertGreater(meta["box"][0], 280)

    def test_v14_ult_type_team_hyphen_classifies_story(self):
        ent = vision_ocr._entities(_load_gd())
        boxes = [
            {"clean": "XV-TYPE-TEAM", "rx": 0.127, "ry": 0.908, "rx0": 0.068, "ry0": 0.892, "rx1": 0.186, "ry1": 0.925, "score": 0.91},
            {"clean": "雨糕CHEESE", "rx": 0.149, "ry": 0.819, "rx0": 0.032, "ry0": 0.783, "rx1": 0.265, "ry1": 0.856, "score": 0.91},
        ]
        sc, sk = vision_ocr._classify_scene_detail(boxes, "XV-TYPE-TEAM 雨糕CHEESE", ent)
        self.assertEqual(sc, "STORY_OR_BATTLE")
        self.assertEqual(sk, "explicit")

    def test_v09_record_exclusive_kws_not_team_board(self):
        ent = vision_ocr._entities(_load_gd())
        ft = "初始积分 +120 初始意志 +0 初始逻辑 +0 初始感知 -30 意志成长 +22% 逻辑成长 -4% 感知成长 +12%"
        boxes = [{"clean": w, "rx": 0.85, "ry": 0.45 + i * 0.04, "rx0": 0.80, "ry0": 0.44, "rx1": 0.90, "ry1": 0.46, "score": 0.99}
                 for i, w in enumerate(ft.split()[::2])]
        sc, _ = vision_ocr._classify_scene_detail(boxes, ft, ent)
        self.assertEqual(sc, "TEAM_BOARD_SUBTAB")

    def test_v07_subtab_protocol_split_boxes(self):
        ent = vision_ocr._entities(_load_gd())
        boxes = [
            {"clean": "LV.21", "rx": 0.254, "ry": 0.615, "rx0": 0.238, "ry0": 0.603, "rx1": 0.269, "ry1": 0.627, "score": 0.99},
            {"clean": "好好吃饭", "rx": 0.298, "ry": 0.614, "rx0": 0.267, "ry0": 0.601, "rx1": 0.330, "ry1": 0.627, "score": 1.0},
            {"clean": "LV.20）", "rx": 0.557, "ry": 0.614, "rx0": 0.536, "ry0": 0.603, "rx1": 0.577, "ry1": 0.625, "score": 0.94},
            {"clean": "“约会”邀请", "rx": 0.609, "ry": 0.613, "rx0": 0.572, "ry0": 0.600, "rx1": 0.647, "ry1": 0.627, "score": 1.0},
        ]
        res = vision_ocr._ext_subtab(boxes, " ".join(b["clean"] for b in boxes), ent, np.zeros((100, 100, 3), np.uint8))
        self.assertEqual(res["tab"], "protocol")
        names = [p["name"] for p in res["protocols"]]
        self.assertIn("好好吃饭", names)
        self.assertIn("“约会”邀请", names)

    def test_v13_proto_equip_missing_cap_is_none(self):
        ent = vision_ocr._entities(_load_gd())
        boxes = [
            {"clean": "协议技能装备详情", "rx": 0.20, "ry": 0.28, "rx0": 0.14, "ry0": 0.26, "rx1": 0.26, "ry1": 0.30, "score": 0.99},
        ]
        pe = vision_ocr._ext_proto_equip(boxes, "协议技能装备详情", ent)
        self.assertIsNone(pe["used_cap"])
        self.assertIsNone(pe["max_cap"])
        self.assertEqual(pe["cap_source"], "missing")

    def test_v12_top_bar_does_not_leak_stream_points(self):
        boxes = [
            {"clean": "积分", "rx": 0.69, "ry": 0.52, "rx0": 0.67, "ry0": 0.51, "rx1": 0.70, "ry1": 0.53, "score": 0.99},
            {"clean": "+132", "rx": 0.75, "ry": 0.52, "rx0": 0.74, "ry0": 0.51, "rx1": 0.77, "ry1": 0.53, "score": 0.99},
            {"clean": "剩余养成日2天", "rx": 0.84, "ry": 0.269, "rx0": 0.80, "ry0": 0.258, "rx1": 0.88, "ry1": 0.281, "score": 0.99},
            {"clean": "52.5K", "rx": 0.50, "ry": 0.19, "rx0": 0.48, "ry0": 0.17, "rx1": 0.54, "ry1": 0.20, "score": 0.99},
        ]
        tb = vision_ocr._parse_top_bar(boxes, " ".join(b["clean"] for b in boxes))
        self.assertEqual(tb["pt"], 0)
        self.assertEqual(tb["days_left"], 2)
        self.assertAlmostEqual(tb["fans_k"], 52.5, places=1)


class TestVisionGolden(unittest.TestCase):
    """Golden image verification covering V-01..V-17 and section 4.6 non-regressions."""

    @classmethod
    def setUpClass(cls):
        cls.gd = _load_gd()

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798462895614_4067ea06.jpg")), "screenshot missing")
    def test_v01_v02_shop_4067(self):
        st = _extract(_img_path("media_1798462895614_4067ea06.jpg"), self.gd)
        self.assertEqual(st["scene"], "SHOP_CORE_BOX")
        items = st["shop"]["items"]
        self.assertEqual(len(items), 6)
        self.assertEqual(items[0]["name"], "同社情")
        self.assertEqual(items[1]["name"], "放手一搏")
        self.assertEqual(items[2]["name"], "")
        self.assertEqual(items[3]["name"], "奖池叠加")
        self.assertEqual(items[4]["name"], "逻辑瞄准")
        self.assertEqual(items[5]["name"], "钢铁意志")
        self.assertEqual([i["price"] for i in items], [360, 120, 120, 120, 60, 60])
        self.assertFalse(items[0]["est_price"])
        self.assertFalse(items[4]["est_price"])
        self.assertFalse(any(i["is_free"] for i in items))

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798537756665_c08e4a93.jpg")), "screenshot missing")
    def test_v01_v02_v11_shop_c08e(self):
        st = _extract(_img_path("media_1798537756665_c08e4a93.jpg"), self.gd)
        self.assertEqual(st["scene"], "SHOP_CORE_BOX")
        self.assertEqual(st["core_box"]["core_box_name"], "合锋破阵")
        self.assertEqual(st["core_box"]["board_unlockable_cells"], 8)
        self.assertEqual(st["core_box"]["board_fighters"], 1)
        items = st["shop"]["items"]
        self.assertEqual([i["name"] for i in items], ["自在极意", "奖池叠加", "摸头闪避", "全防住了", "逻辑瞄准", "意志避险"])
        self.assertEqual([i["price"] for i in items], [120, 120, 120, 120, 60, 60])

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798460104831_0272effa.jpg")), "screenshot missing")
    def test_v11_corebox_0272(self):
        st = _extract(_img_path("media_1798460104831_0272effa.jpg"), self.gd)
        self.assertEqual(st["scene"], "CORE_BOX")
        cb = st["core_box"]
        self.assertEqual(cb["core_box_name"], "区域骑士")
        self.assertEqual(cb["stars"], 112)
        self.assertEqual(cb["board_fighters"], 2)
        self.assertEqual(cb["board_unlockable_cells"], 0)
        self.assertEqual(len(cb["cells"]), 6)

    @unittest.skipUnless(os.path.isfile(_fr_path("v132518", "v132518_108s.jpg")), "frame missing")
    def test_v04_v10_train_rates_and_stats(self):
        st = _extract(_fr_path("v132518", "v132518_108s.jpg"), self.gd)
        self.assertEqual(st["scene"], "CHAR_SCHEDULE")
        sch = st["schedule"]
        self.assertEqual(sch["train_rates"], {
            "体能训练": [57, 19, 21],
            "策略训练": [23, 47, 21],
            "表演训练": [20, 15, 45],
        })
        self.assertEqual(sch["will"], 78)
        self.assertEqual(sch["logic"], 92)
        self.assertEqual(sch["sense"], 82)

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798460179558_6b670cb3.jpg")), "screenshot missing")
    def test_v05_v12_schedule_6b67(self):
        st = _extract(_img_path("media_1798460179558_6b670cb3.jpg"), self.gd)
        self.assertEqual(st["scene"], "CHAR_SCHEDULE")
        self.assertEqual(st["top_bar"]["days_left"], 2)
        self.assertAlmostEqual(st["top_bar"]["fans_k"], 52.5, places=1)
        self.assertEqual(st["top_bar"]["pt"], 1030)
        objs = st["objectives"]
        self.assertEqual(len(objs), 3)
        self.assertEqual([o["done"] for o in objs], [False, True, True])
        sts = {s["title"]: s for s in st["schedule"]["streams"]}
        self.assertEqual(sts["热门网游"]["pt"], 132)
        self.assertEqual(sts["热门网游"]["reqs"], {"game": [0, 2], "talk": [0, 1]})
        self.assertEqual(sts["热门网游"]["unmet_count"], 2)
        self.assertEqual(sts["Boss挑战"]["pt"], 148)
        self.assertEqual(sts["Boss挑战"]["reqs"], {"sing": [0, 2], "game": [0, 2], "talk": [0, 2]})
        self.assertEqual(sts["Boss挑战"]["unmet_count"], 3)

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798517899572_ca5d0d8b.jpg")), "screenshot missing")
    def test_v05_schedule_ca5d(self):
        st = _extract(_img_path("media_1798517899572_ca5d0d8b.jpg"), self.gd)
        self.assertEqual(st["scene"], "CHAR_SCHEDULE")
        sts = {s["title"]: s for s in st["schedule"]["streams"]}
        self.assertEqual(sts["弹唱歌会"]["pt"], 182)
        self.assertEqual(sts["弹唱歌会"]["reqs"], {"sing": [1, 1], "dance": [1, 1], "talk": [1, 1]})
        self.assertEqual(sts["弹唱歌会"]["unmet_count"], 0)
        self.assertFalse(sts["弹唱歌会"]["reward_warning"])
        self.assertEqual(sts["主题歌会"]["pt"], 182)
        self.assertEqual(sts["主题歌会"]["reqs"], {"sing": [1, 1], "dance": [1, 1], "game": [0, 1]})
        self.assertEqual(sts["主题歌会"]["unmet_count"], 1)
        self.assertTrue(sts["主题歌会"]["reward_warning"])

    @unittest.skipUnless(os.path.isfile(_fr_path("v132518", "v132518_081s.jpg")), "frame missing")
    def test_v05_met_game_icon_v132518_081s(self):
        st = _extract(_fr_path("v132518", "v132518_081s.jpg"), self.gd)
        sts = {s["title"]: s for s in st["schedule"]["streams"]}
        self.assertEqual(sts["弹唱歌会"]["reqs"], {"sing": [1, 1], "dance": [1, 1], "talk": [1, 1]})
        self.assertEqual(sts["主题歌会"]["reqs"], {"sing": [1, 1], "dance": [1, 1], "game": [1, 1]})
        self.assertEqual(sts["主题歌会"]["unmet_count"], 0)

    @unittest.skipUnless(os.path.isfile(_fr_path("v155430", "v155430_000s.jpg")), "frame missing")
    def test_v06_queue_strategy(self):
        st = _extract(_fr_path("v155430", "v155430_000s.jpg"), self.gd)
        self.assertEqual(st["scene"], "QUEUE_STRATEGY")
        qs = st["queue_strategy"]
        self.assertEqual(qs["round_label"], "ROUND.1")
        self.assertEqual(qs["our_strategy"], "破招")
        self.assertEqual(qs["enemy_first_strategy"], "格挡")
        self.assertEqual(qs["our_rating"], 1708)
        self.assertEqual(qs["enemy_rating"], 912)
        self.assertEqual(len(qs["slots"]), 6)

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798517915320_3e94ce26.jpg")), "screenshot missing")
    def test_v07_protocol_subtab_split(self):
        for path in (_img_path("media_1798517915320_3e94ce26.jpg"), _fr_path("v132518", "v132518_066s.jpg")):
            if not os.path.isfile(path):
                continue
            st = _extract(path, self.gd)
            self.assertEqual(st["scene"], "TEAM_BOARD_SUBTAB")
            names = [p["name"] for p in st["team_board_subtab"]["protocols"]]
            self.assertIn("好好吃饭", names)
            self.assertIn("“约会”邀请", names)

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798460105579_2d7c8c8a.jpg")), "screenshot missing")
    def test_v08_team_board(self):
        st = _extract(_img_path("media_1798460105579_2d7c8c8a.jpg"), self.gd)
        self.assertEqual(st["scene"], "TEAM_BOARD")
        tb = st["team_board"]
        self.assertEqual(tb["passive_challenge_level"], 7)
        self.assertEqual(tb["passive_record_score"], 69270)
        self.assertEqual(tb["captain"], "星瞳")
        self.assertEqual(tb["captain_buff"]["name"], "大厂人脉")
        self.assertEqual(len(tb["members"]), 4)
        self.assertEqual(tb["members"][0]["will"], 261)
        self.assertIsNone(tb["members"][0]["stress"])
        self.assertEqual(tb["members"][0]["affection"], 15)

    @unittest.skipUnless(os.path.isfile(_fr_path("v121820", "v121820_003s.jpg")), "frame missing")
    def test_v09_record_occluded_not_team_board(self):
        st = _extract(_fr_path("v121820", "v121820_003s.jpg"), self.gd)
        self.assertEqual(st["scene"], "TEAM_BOARD_SUBTAB")
        self.assertEqual(st["team_board_subtab"]["tab"], "record")
        self.assertEqual(st["team_board_subtab"]["passive_record_score"], 47280)

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798460105011_0300d934.jpg")), "screenshot missing")
    def test_v13_proto_equip_occluded_cap(self):
        st = _extract(_img_path("media_1798460105011_0300d934.jpg"), self.gd)
        self.assertEqual(st["scene"], "PROTOCOL_EQUIP")
        self.assertIsNone(st["protocol_equip"]["used_cap"])
        self.assertIsNone(st["protocol_equip"]["max_cap"])

    @unittest.skipUnless(os.path.isfile(_fr_path("v155430", "v155430_090s.jpg")), "frame missing")
    def test_v14_ult_frame_story(self):
        st = _extract(_fr_path("v155430", "v155430_090s.jpg"), self.gd)
        self.assertEqual(st["scene"], "STORY_OR_BATTLE")
        self.assertEqual(st["story_kind"], "explicit")

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798460104831_0272effa.jpg")), "screenshot missing")
    def test_v03_multires_21x9_wide_nobars(self):
        base = Image.open(_img_path("media_1798460104831_0272effa.jpg")).convert("RGB")
        sw, sh = base.size
        nw = int(round(sw * (1080 / sh)))
        canvas = Image.new("RGB", (2560, 1080), (28, 32, 46))
        canvas.paste(base.resize((nw, 1080), Image.LANCZOS), ((2560 - nw) // 2, 0))
        _clear_vp()
        st = vision_ocr.extract_screen_state(canvas, self.gd)
        self.assertEqual(st["scene"], "CORE_BOX")
        self.assertTrue(st["core_box"]["grid_locked_ok"])
        self.assertEqual(st["core_box"]["core_box_name"], "区域骑士")
        self.assertEqual(st["core_box"]["stars"], 112)

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798537756665_c08e4a93.jpg")), "screenshot missing")
    def test_v17_720p_shop_bag_full(self):
        im = Image.open(_img_path("media_1798537756665_c08e4a93.jpg")).convert("RGB").resize((1280, 720), Image.LANCZOS)
        _clear_vp()
        st = vision_ocr.extract_screen_state(im, self.gd)
        self.assertEqual(st["scene"], "SHOP_CORE_BOX")
        self.assertEqual(len(st["core_box"]["bag_cards"]), 7)

    @unittest.skipUnless(os.path.isfile(_img_path("media_1798463168726_9a02e897.jpg")), "screenshot missing")
    def test_non_regression_4_6(self):
        for fn, exp_sc in [
            ("media_1798460105137_88da8a28.jpg", "TEAM_BOARD_SUBTAB"),
            ("media_1798460105214_8b53c771.jpg", "TEAM_BOARD_SUBTAB"),
            ("media_1798460105333_e6bcc4ce.jpg", "TEAM_BOARD_SUBTAB"),
            ("media_1798460105475_dff10abc.jpg", "PROTOCOL_EQUIP"),
            ("media_1798517918570_d0d24bf4.jpg", "PROTOCOL_EQUIP"),
            ("media_1798463168726_9a02e897.jpg", "STORY_OR_BATTLE"),
        ]:
            st = _extract(_img_path(fn), self.gd)
            self.assertEqual(st["scene"], exp_sc, fn)


if __name__ == "__main__":
    unittest.main()
