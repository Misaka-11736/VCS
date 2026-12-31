# -*- coding: utf-8 -*-
"""Tests for SSOT data registry, schema compiler, invariants, bounties, and portal bundle export."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
if str(DATA_DIR) not in sys.path:
    sys.path.insert(0, str(DATA_DIR))

import compile_db  # noqa: E402

EXPECTED_BYTES = 340840
EXPECTED_SHA256 = "94e86ace3d2d36ec519245dd6b62fb70900932cbed06ae6b59fd277d497320fb"
EXPECTED_PORTAL_KEYS = (
    "schema_version",
    "vcs_version",
    "generated_at",
    "gamedata_sha256",
    "gamedata_bytes",
    "epoch",
    "epochs",
    "gamedata",
    "extensions",
    "coverage",
)


class TestSSOTPortalPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = compile_db.load_json(compile_db.SCHEMA_PATH)
        cls.db, cls.extensions, cls.raw_texts = compile_db.load_collections()

    def test_byte_identical_round_trip(self) -> None:
        compiled, sha, cov = compile_db.run_verify()
        disk_bytes = (ROOT / "gamedata.json").read_bytes()
        self.assertEqual(compiled, disk_bytes)
        self.assertEqual(sha, hashlib.sha256(disk_bytes).hexdigest())
        self.assertGreaterEqual(len(compiled), 340000)
        self.assertFalse(compiled.endswith(b"\n"))
        self.assertNotIn(b"\r", compiled)
        self.assertEqual(len(cov["metrics"]), 10)
        self.assertEqual(
            cov["summary"]["verified_count"],
            sum(m["done"] for m in cov["metrics"]),
        )
        self.assertEqual(
            cov["summary"]["total_count"],
            sum(m["total"] for m in cov["metrics"]),
        )

    def test_collections_are_utf8_lf_and_valid_json(self) -> None:
        for fname, _ in compile_db.COLLECTION_FILES:
            raw = (compile_db.COLLECTIONS_DIR / fname).read_bytes()
            self.assertNotIn(b"\r", raw, f"{fname} contains CRLF")
            self.assertTrue(raw.endswith(b"\n"), f"{fname} missing trailing LF")
            json.loads(raw.decode("utf-8"))
        ext_raw = (compile_db.COLLECTIONS_DIR / compile_db.EXTENSIONS_FILE).read_bytes()
        self.assertNotIn(b"\r", ext_raw)
        json.loads(ext_raw.decode("utf-8"))

    def test_reject_bad_modifier_key(self) -> None:
        bad = copy.deepcopy(self.db)
        bad["protocols"]["天师Master"]["main_modifiers"]["nonexistent_mod_xyz"] = 99
        with self.assertRaises(compile_db.ValidationError) as ctx:
            compile_db.validate_db(bad, schema=self.schema, extensions=self.extensions)
        self.assertIn("nonexistent_mod_xyz", str(ctx.exception))

    def test_reject_leaked_user_level(self) -> None:
        bad = copy.deepcopy(self.db)
        bad["protocols"]["奇迹杯"]["user_level"] = 25
        with self.assertRaises(compile_db.ValidationError) as ctx:
            compile_db.validate_db(bad, schema=self.schema, extensions=self.extensions)
        self.assertIn("user_level", str(ctx.exception))

    def test_reject_malformed_6x6_row(self) -> None:
        bad = copy.deepcopy(self.db)
        bad["core_boxes"]["村好剑"]["pve_rows"][0] = "# # # # #"
        bad["core_box_presets"]["presets"]["村好剑"]["pve_rows"][0] = "# # # # #"
        with self.assertRaises(compile_db.ValidationError):
            compile_db.validate_db(bad, schema=self.schema, extensions=self.extensions)

    def test_reject_leaked_user_path(self) -> None:
        bad_raw = dict(self.raw_texts)
        bad_raw["00_meta.json"] = bad_raw["00_meta.json"].replace(
            '"1.1.7"', '"1.1.7 C:\\\\Users\\\\alice\\\\secret.txt"', 1
        )
        with self.assertRaises(compile_db.ValidationError) as ctx:
            compile_db.validate_db(
                self.db, schema=self.schema, extensions=self.extensions, raw_texts=bad_raw
            )
        self.assertIn("Personal user home path", str(ctx.exception))

    def test_reject_leaked_secret_token(self) -> None:
        bad_raw = dict(self.raw_texts)
        bad_raw["07_portal_extensions.json"] = bad_raw["07_portal_extensions.json"] + " ghp_" + "a" * 30
        with self.assertRaises(compile_db.ValidationError) as ctx:
            compile_db.validate_db(
                self.db, schema=self.schema, extensions=self.extensions, raw_texts=bad_raw
            )
        self.assertIn("Secret-like token", str(ctx.exception))

    def test_reject_bad_style_meta_ref(self) -> None:
        bad = copy.deepcopy(self.db)
        bad["characters"]["星瞳"]["styles"]["不存在流派"] = "破招"
        with self.assertRaises(compile_db.ValidationError):
            compile_db.validate_db(bad, schema=self.schema, extensions=self.extensions)

    def test_dynamic_bounty_counts(self) -> None:
        cov = compile_db.compute_coverage(self.db, self.extensions)
        by_id = {b["id"]: b for b in cov["bounties"]}
        # Completed CB2 categories must have 0 missing items and omit their bounties
        for closed in ("missing-captain-buffs", "missing-card-phash", "missing-battle-styles", "missing-base-stats", "corebox-verify-合锋破阵"):
            self.assertNotIn(closed, by_id, f"Completed bounty should be omitted: {closed}")
        self.assertEqual(by_id["missing-captain-buffs-lv23"]["missing_count"], 11)
        self.assertEqual(by_id["match-record-rating-breakpoints"]["missing_count"], 14)
        self.assertEqual(by_id["character-star-affection-breakpoints"]["missing_count"], 11)

        # Removing one playable captain_buff dynamically resurrects the bounty with count 1
        patched = copy.deepcopy(self.db)
        patched["characters"]["雫るる"]["captain_buff"] = None
        cov2 = compile_db.compute_coverage(patched, self.extensions)
        by_id2 = {b["id"]: b for b in cov2["bounties"]}
        self.assertEqual(by_id2["missing-captain-buffs"]["missing_count"], 1)
        self.assertEqual(by_id2["missing-captain-buffs"]["missing_items"], ["雫るる"])

    def test_sync_site_emits_expected_bundle_and_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            site_dir = Path(td)
            rc = compile_db.main(["--sync-site", "--site-dir", str(site_dir)])
            self.assertEqual(rc, 0)

            expected_rel = (
                "data/epochs.json",
                "data/manyuehui-cb2/gamedata.json",
                "data/manyuehui-cb2/portal_data.json",
                "data/manyuehui-cb2/portal_bundle.js",
                "data/latest/gamedata.json",
                "data/latest/portal_data.json",
            )
            for rel in expected_rel:
                self.assertTrue((site_dir / rel).is_file(), f"Missing emitted file: {rel}")

            gd_bytes = (site_dir / "data/manyuehui-cb2/gamedata.json").read_bytes()
            self.assertEqual(len(gd_bytes), EXPECTED_BYTES)
            self.assertEqual(hashlib.sha256(gd_bytes).hexdigest(), EXPECTED_SHA256)
            self.assertEqual(gd_bytes, (site_dir / "data/latest/gamedata.json").read_bytes())

            portal_text = (site_dir / "data/manyuehui-cb2/portal_data.json").read_text(encoding="utf-8")
            portal = json.loads(portal_text)
            self.assertEqual(tuple(portal.keys()), EXPECTED_PORTAL_KEYS)
            self.assertEqual(portal["schema_version"], "1.0.0")
            self.assertEqual(portal["vcs_version"], "1.1.7")
            self.assertTrue(portal["generated_at"].endswith("+08:00"))
            self.assertEqual(portal["gamedata_sha256"], EXPECTED_SHA256)
            self.assertEqual(portal["gamedata_bytes"], EXPECTED_BYTES)
            self.assertEqual(len(portal["coverage"]["metrics"]), 10)
            self.assertEqual(portal_text, (site_dir / "data/latest/portal_data.json").read_text(encoding="utf-8"))

            bundle_text = (site_dir / "data/manyuehui-cb2/portal_bundle.js").read_text(encoding="utf-8")
            self.assertTrue(bundle_text.startswith("window.VCS_PORTAL_DATA = "))
            self.assertTrue(bundle_text.rstrip().endswith(";"))
            inner = bundle_text[len("window.VCS_PORTAL_DATA = "):].rstrip()[:-1]
            self.assertEqual(json.loads(inner), portal)


if __name__ == "__main__":
    unittest.main()
