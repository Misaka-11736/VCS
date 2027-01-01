# -*- coding: utf-8 -*-
"""Unit & offscreen Qt tests for xuhuan_advisor.py (HUD/UX fixes)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea

import store
import xuhuan_advisor as xa


def _noop(*_args, **_kwargs) -> None:
    return None


class HudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(xa._APP_QSS)
        cls.db = store.load_gamedata()
        xa.gamedata.clear()
        xa.gamedata.update(cls.db)

    def test_u01_intel_note_saves_dropdown_and_preserves_old(self) -> None:
        run = {
            "enemy_intel": {},
            "run_state": {"intel_note": "旧敌情", "core_gap": "保持不变"},
        }
        dlg = xa.QuickStateDialog("intel_note", "赛程/敌情", run, self.db)
        idx = dlg.combo.findData("敌1回合:破招")
        self.assertGreaterEqual(idx, 0)
        dlg.combo.setCurrentIndex(idx)
        dlg.edit.setText("")
        payload = dlg.get_payload()
        self.assertEqual(dlg.get_value(), ("敌1回合:破招", ""))
        self.assertEqual(payload["enemy_first_strategy"], "破招")
        xa.apply_quick_state_edit(run, self.db, "intel_note", payload)
        self.assertEqual(run["run_state"]["intel_note"], "敌1回合:破招")
        self.assertEqual(run["enemy_intel"]["enemy_first_strategy"], "破招")
        self.assertEqual(run["run_state"]["core_gap"], "保持不变")

    def test_u01_intel_note_score_level_and_clear_modes(self) -> None:
        run = {"enemy_intel": {}, "run_state": {}}
        dlg = xa.QuickStateDialog("intel_note", "赛程/敌情", run, self.db)
        dlg.combo.setCurrentIndex(dlg.combo.findData("敌1回合:会心"))
        dlg._score_spin.setValue(47280)
        dlg._lv_spin.setValue(7)
        dlg.edit.setText("自定义备注")
        xa.apply_quick_state_edit(run, self.db, "intel_note", dlg.get_payload())
        self.assertEqual(run["run_state"]["intel_note"], "自定义备注")
        self.assertEqual(run["enemy_intel"]["enemy_first_strategy"], "会心")
        self.assertEqual(run["record_score"], 47280)
        self.assertEqual(run["challenge_level"], 7)

        # Clear note only keeps structured fields.
        xa.apply_quick_state_edit(run, self.db, "intel_note", clear_mode="note")
        self.assertEqual(run["run_state"]["intel_note"], "")
        self.assertEqual(run["enemy_intel"]["enemy_first_strategy"], "会心")
        self.assertEqual(run["record_score"], 47280)
        self.assertEqual(run["challenge_level"], 7)

        # Clear all wipes structured fields too.
        xa.apply_quick_state_edit(run, self.db, "intel_note", clear_mode="all")
        self.assertNotIn("enemy_first_strategy", run.get("enemy_intel") or {})
        self.assertNotIn("record_score", run)
        self.assertNotIn("challenge_level", run)

    def test_u01_leader_roster_core_gap_forms(self) -> None:
        chars = list((self.db.get("characters") or {}).keys())
        protos = list((self.db.get("protocols") or {}).keys())
        boxes = list((self.db.get("core_boxes") or {}).keys())
        self.assertGreaterEqual(len(chars), 5)
        self.assertGreaterEqual(len(protos), 2)
        self.assertGreaterEqual(len(boxes), 1)

        # leader_skills: separate captain and protocols add/remove
        run = {"captain": "", "run_protocols": [protos[0]], "run_state": {}}
        dl = xa.QuickStateDialog("leader_skills", "队长/协议", run, self.db)
        dl._cap_combo.setCurrentIndex(dl._cap_combo.findData(chars[0]))
        dl._add_combo.setCurrentIndex(dl._add_combo.findData(protos[1]))
        dl._add_selected_to_list()
        dl._list_widget.setCurrentRow(0)
        dl._remove_selected_item()
        xa.apply_quick_state_edit(run, self.db, "leader_skills", dl.get_payload())
        self.assertEqual(run["captain"], chars[0])
        self.assertEqual(run["run_protocols"], [protos[1]])

        # roster_talent: up to 5 members
        run_m = {"members": chars[:4], "run_state": {}}
        dm = xa.QuickStateDialog("roster_talent", "阵容/才艺", run_m, self.db)
        dm._add_combo.setCurrentIndex(dm._add_combo.findData(chars[4]))
        dm._add_selected_to_list()
        if len(chars) >= 6:
            dm._add_combo.setCurrentIndex(dm._add_combo.findData(chars[5]))
            dm._add_selected_to_list()
        xa.apply_quick_state_edit(run_m, self.db, "roster_talent", dm.get_payload())
        self.assertEqual(len(run_m["members"]), 5)
        self.assertEqual(run_m["members"], chars[:5])

        # core_gap: box + unlocked_budget_k
        run_c = {"core_box_name": "", "run_state": {}}
        dc = xa.QuickStateDialog("core_gap", "芯盒/星数", run_c, self.db)
        dc._box_combo.setCurrentIndex(dc._box_combo.findData(boxes[0]))
        dc._uk_spin.setValue(12)
        xa.apply_quick_state_edit(run_c, self.db, "core_gap", dc.get_payload())
        self.assertEqual(run_c["core_box_name"], boxes[0])
        self.assertEqual(run_c["unlocked_budget_k"], 12)

    def test_u02_wait_file_lock(self) -> None:
        fake_lock = threading.RLock()
        elapsed_holder: list[float] = []

        def _hold() -> None:
            with fake_lock:
                time.sleep(0.18)

        with mock.patch.object(store, "FILE_LOCK", fake_lock, create=True):
            t = threading.Thread(target=_hold)
            t.start()
            time.sleep(0.03)
            t0 = time.monotonic()
            xa._try_wait_file_lock(timeout=0.8)
            elapsed_holder.append(time.monotonic() - t0)
            t.join()

        self.assertGreaterEqual(elapsed_holder[0], 0.10)
        self.assertLess(elapsed_holder[0], 0.80)

    def test_u05_u16_ui_prefs_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(xa, "app_dir", return_value=td):
                ok = xa.save_ui_prefs({"x": 320, "y": 80, "dock_side": "right", "obs_capture_mode": True})
                self.assertTrue(ok)
                loaded = xa.load_ui_prefs()
                self.assertEqual(loaded, {"x": 320, "y": 80, "dock_side": "right", "obs_capture_mode": True})

                # Corrupted JSON falls back cleanly.
                with open(os.path.join(td, "ui_prefs.json"), "w", encoding="utf-8") as f:
                    f.write("{broken")
                fb = xa.load_ui_prefs()
                self.assertEqual(fb["dock_side"], "left")
                self.assertFalse(fb["obs_capture_mode"])

    def test_u06_scroll_area_for_long_content(self) -> None:
        from PySide6.QtCore import QRect
        ov = xa.Overlay(_noop, _noop, _noop, _noop, _noop, _noop, _noop)
        ov.pills_expanded = True
        long_lines = [f"【建议{i}】这是一条比较长的战术建议文本，用来测试短屏下滚动条是否正常出现且不裁切内容。" for i in range(1, 22)]
        with mock.patch.object(xa, "_screen_geom_for", return_value=QRect(0, 0, 800, 800)):
            ov.set_result({"scene": "CHAR_SCHEDULE", "title": "日程规划", "lines": long_lines, "elapsed_ms": 12.0})
            ov.show()
            self.app.processEvents()
            self.assertIsInstance(ov.scroll_area, QScrollArea)
            self.assertFalse(ov.scroll_area.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
            self.assertTrue(ov.label.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
            self.assertLessEqual(ov.height(), 760)
            self.assertFalse(
                ov.scroll_area.geometry().intersects(ov.footer.geometry()),
                f"scroll_area {ov.scroll_area.geometry()} overlaps footer {ov.footer.geometry()}",
            )
            self.assertLess(ov.scroll_area.geometry().bottom(), ov.footer.geometry().top())
            self.assertEqual(ov.scroll_area.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
            self.assertGreater(ov.scroll_area.verticalScrollBar().maximum(), 0)
            ov.hide()

    def test_v14_set_result_clears_global_auto_collapsed(self) -> None:
        ov = xa.Overlay(_noop, _noop, _noop, _noop, _noop, _noop, _noop)
        ov.set_auto_collapsed(True)
        self.assertTrue(xa._auto_collapsed_active)
        self.assertTrue(ov._auto_collapsed)
        ov.set_result({"scene": "CORE_BOX", "title": "芯盒", "lines": ["ok"]})
        self.assertFalse(ov._auto_collapsed)
        self.assertFalse(ov.collapsed)
        self.assertFalse(xa._auto_collapsed_active)

    def test_u09_no_double_brackets_in_banner(self) -> None:
        h1 = xa.format_result_html("【VCS v1.1.5 · 自动同步已开启】41 协议", ["正文"], [], None, "auto")
        h2 = xa.format_result_html("【新局重置完成】打开【团队看板】", ["正文"], [], None, "auto")
        h3 = xa.format_result_html("无括号标题", ["正文"], [], None, "auto")
        self.assertNotIn("【【", h1)
        self.assertNotIn("【【", h2)
        self.assertIn("【无括号标题】", h3)

    def test_u10_dialog_button_sizes(self) -> None:
        for key, title in xa.RUN_STATE_META:
            dlg = xa.QuickStateDialog(key, title, {}, self.db)
            dlg.show()
            self.app.processEvents()
            btns = {b.text(): b for b in dlg.findChildren(QPushButton)}
            self.assertIn("取消", btns)
            self.assertIn("保存", btns)
            for label in ("取消", "保存"):
                b = btns[label]
                self.assertGreaterEqual(b.width(), 56, f"{key}:{label} width too small: {b.width()}")
                self.assertGreaterEqual(b.height(), 24, f"{key}:{label} height too small: {b.height()}")
            dlg.hide()

    def test_u15_grid_fallback_uses_table(self) -> None:
        h = xa.format_result_html(
            "商店 · 三角进攻",
            ["【卖】当前卡都有用，暂不卖"],
            ["1 2 3 4 5 6", "1 [空][01][01][特][空][锁]", "2 [开][01][01][剑][空][锁]"],
            0.8,
            "auto",
        )
        self.assertNotIn("<pre", h)
        self.assertIn("<table", h)
        self.assertIn('width="3"', h)
        self.assertIn(">特<", h)

    def test_u16_dynamic_mini_width(self) -> None:
        ov = xa.Overlay(_noop, _noop, _noop, _noop, _noop, _noop, _noop)
        ov.set_auto_collapsed(True)
        ov.show()
        self.app.processEvents()
        self.assertGreaterEqual(ov.width(), xa.MINI_W)
        self.assertGreaterEqual(ov.width(), ov.header.sizeHint().width() + 16)
        ov.hide()

    def test_u19_tutorial_font_and_symbols(self) -> None:
        dlg = xa.TutorialDialog("<p>切换 ➔ 查看，点 ↺ 重开</p>")
        lbl = dlg.findChildren(xa.QLabel)[-1]
        text = lbl.text()
        self.assertIn("Microsoft YaHei UI", text)
        self.assertNotIn("➔", text)
        self.assertIn("→", text)
        self.assertIn("新开一局", text)

    def test_u20_short_char_name_nanako(self) -> None:
        nm = xa._short_char_name("菜菜子Nanako", self.db)
        self.assertEqual(nm, "菜菜子")
        self.assertNotIn("N", nm)

    def test_c09_corebox_6x6_render(self) -> None:
        ov = xa.Overlay(_noop, _noop, _noop, _noop, _noop, _noop, _noop)
        board = {
            "box_name": "三角进攻",
            "pred_stars": 112,
            "suggest_reset": True,
            "fighters": [
                {"slot": 1, "name": "七海Nana7mi", "r": 2, "c": 2, "style_attr": "破招"},
                {"slot": 2, "name": "菜菜子Nanako", "r": 2, "c": 5, "style_attr": "闪避"},
            ],
            "cards": [
                {"name": "破釜沉舟", "attr": "破招", "r": 1, "c": 2, "stars": 12, "special": True},
                {"name": "稳扎稳打", "attr": "格挡", "r": 1, "c": 3, "stars": 10, "special": False},
            ],
            "base_mask": sum(1 << i for i in [1, 2, 3, 6, 7, 8, 9, 10, 12, 13, 14, 15, 16, 17]),
            "added_cells": [19, 25],
            "special_mask": sum(1 << i for i in [1, 19, 25]),
        }
        ov.set_result({
            "scene": "CORE_BOX",
            "title": "芯盒 · 三角进攻",
            "lines": ["【开格 2/2 (从左上数)】(4行,2列) → (5行,2列)"],
            "board_layout": board,
            "elapsed_ms": 4.2,
        })
        ov.show()
        self.app.processEvents()
        self.assertTrue(ov.board_widget.isVisible())
        pm = ov.grab()
        self.assertFalse(pm.isNull())
        self.assertGreater(pm.width(), 300)
        self.assertGreater(pm.height(), 200)
        # Regression: golden diamond brush must not leak into fighter block fill.
        bp = ov.board_widget.grab().toImage()
        col = bp.pixelColor(int(bp.width() * 0.24), int(bp.height() * 0.36))
        self.assertLess(col.red(), 120, f"fighter fill leaked yellow brush: {col.name()}")
        self.assertGreater(col.green(), 60, f"fighter fill should stay dark teal/emerald: {col.name()}")
        ov.hide()

    def test_v15_frame_diff_detects_local_patch(self) -> None:
        base = np.full((1080, 1920), 40, dtype=np.uint8)
        g1 = cv2.resize(base, (xa._FRAME_GRID_W, xa._FRAME_GRID_H), interpolation=cv2.INTER_AREA).astype(np.float32)

        # Case 1: 110x110px single cell unlocked change
        patched1 = base.copy()
        patched1[300:410, 600:710] = 220
        g2 = cv2.resize(patched1, (xa._FRAME_GRID_W, xa._FRAME_GRID_H), interpolation=cv2.INTER_AREA).astype(np.float32)
        sd1, sc1, max1 = xa.compute_frame_diff(g2, g1)
        self.assertGreater(max1, 18.0)
        self.assertTrue(xa._is_frame_changed(sd1, sc1, max1, after_click=False))

        # Case 2: 144x37px PT bar change
        patched2 = base.copy()
        patched2[120:157, 1500:1644] = 210
        g3 = cv2.resize(patched2, (xa._FRAME_GRID_W, xa._FRAME_GRID_H), interpolation=cv2.INTER_AREA).astype(np.float32)
        sd2, sc2, max2 = xa.compute_frame_diff(g3, g1)
        self.assertGreater(max2, 18.0)
        self.assertTrue(xa._is_frame_changed(sd2, sc2, max2, after_click=False))

        # Case 3: subtle change relaxed right after left click
        self.assertFalse(xa._is_frame_changed(0.5, 1, 14.0, after_click=False))
        self.assertTrue(xa._is_frame_changed(0.5, 1, 14.0, after_click=True))

    def test_v18_debug_write_gate(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VCS_DEBUG", None)
            self.assertFalse(xa.should_write_scan_debug(is_auto=True))
            self.assertTrue(xa.should_write_scan_debug(is_auto=False))
        with mock.patch.dict(os.environ, {"VCS_DEBUG": "1"}, clear=False):
            self.assertTrue(xa.should_write_scan_debug(is_auto=True))

    def test_u14_apply_win32_handles_failure(self) -> None:
        fake_u32 = mock.Mock()
        fake_u32.GetWindowLongPtrW.return_value = 0
        fake_u32.SetWindowLongPtrW.return_value = 0
        fake_u32.SetWindowDisplayAffinity.return_value = 0
        with mock.patch.object(xa, "_u32", return_value=fake_u32):
            ok = xa.apply_win32(12345, exclude_from_capture=True)
        self.assertFalse(ok)
        fake_u32.SetWindowDisplayAffinity.assert_called_once()

    def test_u12_advisor_no_legacy_jargon(self) -> None:
        with open(os.path.join(ROOT, "xuhuan_advisor.py"), encoding="utf-8") as f:
            src = f.read()
        for bad in ("自动入库", "Local + OTA", "联合求解", "⬆整包", "窥屏", "【【"):
            self.assertNotIn(bad, src, f"unexpected legacy wording in xuhuan_advisor.py: {bad}")

    def test_v119_prompt_bar_and_profile_summary(self) -> None:
        gd = store.load_gamedata()
        lines = xa._format_profile_summary_lines(
            {
                "max_protocol_cap": 19,
                "used_protocol_cap": 18,
                "equipped_protocols": ["奇迹杯", "天师Master"],
                "protocols": {"奇迹杯": {"level": 30, "stars": 1}, "天师Master": {"level": 24, "stars": 2}},
                "characters": {"星瞳": {"stars": 4, "affection": 15}},
            },
            gd,
        )
        self.assertEqual(len(lines), 3)
        self.assertIn("18/19P", lines[0])
        self.assertIn("奇迹杯 LV.30·★1", lines[0])
        self.assertIn("星瞳4★·好感15", lines[1])

        ov = xa.Overlay(_noop, _noop, _noop, _noop, _noop, _noop)
        try:
            ov.set_prompt_bar(True, "有更新", "无变化", _noop, _noop)
            self.assertFalse(ov.prompt_bar.isHidden())
            self.assertLessEqual(ov.prompt_bar.geometry().bottom(), ov.footer.geometry().top() + 2)
            ov.set_prompt_bar(False)
            self.assertTrue(ov.prompt_bar.isHidden())
        finally:
            ov.stop_timers()
            ov.close()


if __name__ == "__main__":
    unittest.main()
