# -*- coding: utf-8 -*-
"""SSOT Data Registry validator, gamedata.json compiler, and portal bundle emitter.

Pure Python standard library (optionally uses ``jsonschema.validate`` when installed).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(__file__).resolve().parent
COLLECTIONS_DIR = DATA_DIR / "collections"
SCHEMA_PATH = DATA_DIR / "schema" / "vcs_db.schema.json"
GAMEDATA_PATH = ROOT / "gamedata.json"

TOP_LEVEL_ORDER: tuple[str, ...] = (
    "version",
    "equipped_protocol_skills",
    "protocols",
    "protocol_slot_kinds",
    "cards",
    "card_shapes",
    "card_icons",
    "card_star_rules",
    "characters",
    "battle_styles",
    "core_boxes",
    "core_box_presets",
    "char_aliases",
    "aliases",
    "streams",
    "stream_templates",
    "cultivation_rules",
    "trophies",
    "match_day_rules",
    "ui_config",
    "store_meta",
)

COLLECTION_FILES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("00_meta.json", ("version", "equipped_protocol_skills", "store_meta", "ui_config")),
    ("01_cards.json", ("cards", "card_star_rules")),
    ("02_vision_fingerprints.json", ("card_shapes", "card_icons", "char_aliases", "aliases")),
    ("03_characters.json", ("characters", "battle_styles")),
    ("04_protocols.json", ("protocols", "protocol_slot_kinds")),
    ("05_core_boxes.json", ("core_boxes", "core_box_presets")),
    ("06_streams_and_rules.json", ("streams", "stream_templates", "cultivation_rules", "trophies", "match_day_rules")),
)
EXTENSIONS_FILE = "07_portal_extensions.json"

_VALID_BITBOARD_TOKENS = frozenset(("#", "#*", "0", "0*"))
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9\-\._~\+\/]{20,}"),
)
_USER_PATH_RE = re.compile(r"(?i)(?:[a-z]:\\+users\\+|/users/)[^\s\"'<>]{1,}")


class ValidationError(ValueError):
    """Raised when schema, invariant, or privacy checks fail."""


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def scan_privacy(label: str, text: str) -> None:
    """Reject personal home directory paths or secret-like tokens."""
    for pat in _SECRET_PATTERNS:
        if pat.search(text):
            raise ValidationError(f"Secret-like token detected in {label}")
    if _USER_PATH_RE.search(text):
        raise ValidationError(f"Personal user home path detected in {label}")


def _validate_bitboard_rows(label: str, rows: Any) -> None:
    if not isinstance(rows, list) or len(rows) != 6:
        raise ValidationError(f"{label}: expected 6 bitboard rows, got {type(rows).__name__} len={len(rows) if isinstance(rows, list) else '-'}")
    for r_idx, row in enumerate(rows):
        if not isinstance(row, str):
            raise ValidationError(f"{label}[{r_idx}]: row must be a string")
        tokens = row.split()
        if len(tokens) != 6:
            raise ValidationError(f"{label}[{r_idx}]: expected 6 tokens, got {len(tokens)} ({row!r})")
        for c_idx, tok in enumerate(tokens):
            if tok not in _VALID_BITBOARD_TOKENS:
                raise ValidationError(
                    f"{label}[{r_idx}][{c_idx}]: invalid token {tok!r} (expected one of {sorted(_VALID_BITBOARD_TOKENS)})"
                )


def _validate_with_jsonschema(db: dict[str, Any], schema: dict[str, Any]) -> None:
    try:
        import jsonschema  # type: ignore
    except ImportError:
        return
    validator_cls = getattr(jsonschema, "Draft202012Validator", None)
    if validator_cls is not None:
        validator = validator_cls(schema)
        errors = sorted(validator.iter_errors(db), key=lambda e: list(e.absolute_path))
        if errors:
            first = errors[0]
            loc = ".".join(str(p) for p in first.absolute_path) or "<root>"
            raise ValidationError(f"JSON Schema violation at {loc}: {first.message}")
    else:
        jsonschema.validate(instance=db, schema=schema)


def _validate_extensions(ext: dict[str, Any]) -> None:
    req = ("epoch", "epochs", "character_progression", "match_record_catalog", "combat_and_challenge")
    for key in req:
        if key not in ext:
            raise ValidationError(f"07_portal_extensions.json missing required key: {key}")
    epoch = ext["epoch"]
    for ek in ("id", "name", "date_range", "status"):
        if not isinstance(epoch.get(ek), str) or not epoch[ek]:
            raise ValidationError(f"07_portal_extensions.json epoch.{ek} must be non-empty string")
    if not isinstance(ext["epochs"], list) or not ext["epochs"]:
        raise ValidationError("07_portal_extensions.json epochs must be non-empty list")
    mod_pool = ext["match_record_catalog"].get("modifier_pool")
    if not isinstance(mod_pool, list) or len(mod_pool) != 10:
        raise ValidationError(f"match_record_catalog.modifier_pool expected 10 items, got {len(mod_pool) if isinstance(mod_pool, list) else '-'}")


def validate_db(
    db: dict[str, Any],
    *,
    schema: dict[str, Any] | None = None,
    extensions: dict[str, Any] | None = None,
    raw_texts: dict[str, str] | None = None,
) -> None:
    """Validate schema, cross-table invariants, clean factory state, and privacy."""
    if not isinstance(db, dict):
        raise ValidationError("Compiled DB root must be a JSON object")

    for k in TOP_LEVEL_ORDER:
        if k not in db:
            raise ValidationError(f"Missing top-level key: {k}")

    # Privacy scan on provided raw texts and compiled JSON
    if raw_texts:
        for label, txt in raw_texts.items():
            scan_privacy(label, txt)
    else:
        scan_privacy("compiled_db", json.dumps(db, ensure_ascii=False))
        if extensions is not None:
            scan_privacy(EXTENSIONS_FILE, json.dumps(extensions, ensure_ascii=False))

    # Optional jsonschema Draft 2020-12 validation
    if schema is not None:
        _validate_with_jsonschema(db, schema)

    # Factory clean state checks
    if db.get("equipped_protocol_skills") != []:
        raise ValidationError("equipped_protocol_skills must be empty list in SSOT factory release")
    if "owned_cards" in db or "auto_check_update" in db:
        raise ValidationError("Factory SSOT must not include personal runtime keys (owned_cards / auto_check_update)")

    # Cards invariants: 58 == 58 == 58
    cards = db["cards"]
    card_shapes = db["card_shapes"]
    card_star_rules = db["card_star_rules"]
    if not (len(cards) == 58 and len(card_shapes) == 58 and len(card_star_rules) == 58):
        raise ValidationError(
            f"Card table size invariant failed: cards={len(cards)}, shapes={len(card_shapes)}, star_rules={len(card_star_rules)} (expected 58/58/58)"
        )
    if set(cards.keys()) != set(card_shapes.keys()):
        diff = sorted(set(cards.keys()) ^ set(card_shapes.keys()))
        raise ValidationError(f"cards vs card_shapes name mismatch: {diff[:5]}")
    card_ids = {str(cv["id"]) for cv in cards.values()}
    if card_ids != set(card_star_rules.keys()):
        diff = sorted(card_ids ^ set(card_star_rules.keys()))
        raise ValidationError(f"cards IDs vs card_star_rules keys mismatch: {diff[:5]}")
    for cname, shape in card_shapes.items():
        b64 = shape.get("b64", "")
        try:
            raw_mask = base64.b64decode(b64, validate=True)
        except Exception as exc:
            raise ValidationError(f"card_shapes[{cname}].b64 invalid base64: {exc}") from exc
        if len(raw_mask) != 576:
            raise ValidationError(f"card_shapes[{cname}].b64 decoded length {len(raw_mask)} != 576 (24x24)")

    # Protocols invariants: 41, clean user_level/level/stars, modifier keys, sub_slots <= max_level
    protocols = db["protocols"]
    slot_kinds = db["protocol_slot_kinds"]
    sm = db["store_meta"]
    allowed_mod_keys = (
        set(sm.get("mod_num_keys") or [])
        | set(sm.get("mod_int_keys") or [])
        | set(sm.get("mod_bool_keys") or [])
        | set(sm.get("mod_str_keys") or [])
        | set(sm.get("mod_dict_keys") or [])
    )
    if len(protocols) != 41:
        raise ValidationError(f"protocols count {len(protocols)} != 41")
    for pname, pv in protocols.items():
        if int(pv.get("user_level") or 0) != 0:
            raise ValidationError(f"protocols[{pname}].user_level must be 0, got {pv.get('user_level')!r}")
        if int(pv.get("level") or 0) != 0:
            raise ValidationError(f"protocols[{pname}].level must be 0, got {pv.get('level')!r}")
        if int(pv.get("user_stars") or 1) != 1 or int(pv.get("stars") or 1) != 1:
            raise ValidationError(f"protocols[{pname}] stars/user_stars must be 1")
        for mk in (pv.get("main_modifiers") or {}):
            if mk not in allowed_mod_keys:
                raise ValidationError(f"protocols[{pname}].main_modifiers contains unknown modifier key: {mk!r}")
        max_lv = int(pv.get("max_level") or 0)
        for idx, slot in enumerate(pv.get("sub_slots") or []):
            kind = slot.get("kind")
            if kind not in slot_kinds:
                raise ValidationError(f"protocols[{pname}].sub_slots[{idx}].kind unknown: {kind!r}")
            vals = slot.get("values") or []
            if len(vals) > max_lv:
                raise ValidationError(
                    f"protocols[{pname}].sub_slots[{idx}].values len={len(vals)} exceeds max_level={max_lv}"
                )

    # Characters invariants: 24, char_short_names, battle_styles.style_meta refs
    chars = db["characters"]
    short_names = db["aliases"]["char_short_names"]
    style_meta = db["battle_styles"]["style_meta"]
    if len(chars) != 24:
        raise ValidationError(f"characters count {len(chars)} != 24")
    if set(chars.keys()) != set(short_names.keys()):
        diff = sorted(set(chars.keys()) ^ set(short_names.keys()))
        raise ValidationError(f"characters vs aliases.char_short_names mismatch: {diff[:5]}")
    for cname, cv in chars.items():
        if not isinstance(short_names[cname], str) or not short_names[cname]:
            raise ValidationError(f"aliases.char_short_names[{cname}] must be non-empty string")
        for sname, sattr in (cv.get("styles") or {}).items():
            if sname not in style_meta:
                raise ValidationError(f"characters[{cname}].styles references unknown style_meta: {sname!r}")
            if sattr != style_meta[sname]["attr"]:
                raise ValidationError(
                    f"characters[{cname}].styles[{sname}] attr {sattr!r} != style_meta attr {style_meta[sname]['attr']!r}"
                )
        for item in (cv.get("style_list") or []):
            sname = item.get("name")
            if sname not in style_meta:
                raise ValidationError(f"characters[{cname}].style_list references unknown style_meta: {sname!r}")
            if item.get("attr") != style_meta[sname]["attr"]:
                raise ValidationError(
                    f"characters[{cname}].style_list[{sname}] attr mismatch"
                )

    # Core boxes invariants: 5 matching core_box_presets.presets + valid 6x6 rows
    core_boxes = db["core_boxes"]
    presets = db["core_box_presets"]["presets"]
    if len(core_boxes) != 5:
        raise ValidationError(f"core_boxes count {len(core_boxes)} != 5")
    if set(core_boxes.keys()) != set(presets.keys()):
        diff = sorted(set(core_boxes.keys()) ^ set(presets.keys()))
        raise ValidationError(f"core_boxes vs core_box_presets.presets mismatch: {diff}")
    for bname, bv in core_boxes.items():
        pv = presets[bname]
        for key in ("max_slots", "preferred_attrs", "pve_rows", "pvp_rows"):
            if bv.get(key) != pv.get(key):
                raise ValidationError(f"core_boxes[{bname}].{key} != core_box_presets.presets[{bname}].{key}")
        _validate_bitboard_rows(f"core_boxes[{bname}].pve_rows", bv.get("pve_rows"))
        _validate_bitboard_rows(f"core_boxes[{bname}].pvp_rows", bv.get("pvp_rows"))
        _validate_bitboard_rows(f"core_box_presets.presets[{bname}].pve_rows", pv.get("pve_rows"))
        _validate_bitboard_rows(f"core_box_presets.presets[{bname}].pvp_rows", pv.get("pvp_rows"))

    if extensions is not None:
        _validate_extensions(extensions)


def load_collections(
    collections_dir: Path = COLLECTIONS_DIR,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    """Load collections 00..06 into canonical ordered DB dict + load 07 extensions."""
    merged: dict[str, Any] = {}
    raw_texts: dict[str, str] = {}

    for fname, expected_keys in COLLECTION_FILES:
        fp = collections_dir / fname
        if not fp.is_file():
            raise FileNotFoundError(f"Missing collection file: {fp}")
        text = fp.read_text(encoding="utf-8")
        raw_texts[fname] = text
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValidationError(f"{fname} root must be JSON object")
        for ek in expected_keys:
            if ek not in data:
                raise ValidationError(f"{fname} missing expected key: {ek}")
        merged.update(data)

    db = {k: merged[k] for k in TOP_LEVEL_ORDER}

    ext_path = collections_dir / EXTENSIONS_FILE
    if not ext_path.is_file():
        raise FileNotFoundError(f"Missing portal extensions file: {ext_path}")
    ext_text = ext_path.read_text(encoding="utf-8")
    raw_texts[EXTENSIONS_FILE] = ext_text
    extensions = json.loads(ext_text)
    return db, extensions, raw_texts


def compile_compact_bytes(db: dict[str, Any]) -> bytes:
    """Compile DB dict to canonical compact UTF-8 JSON bytes (no trailing newline)."""
    ordered = {k: db[k] for k in TOP_LEVEL_ORDER}
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def compute_coverage(db: dict[str, Any], extensions: dict[str, Any]) -> dict[str, Any]:
    """Dynamically compute coverage summary, 10 domain metrics, and prioritized bounties."""
    cards = db["cards"]
    card_shapes = db["card_shapes"]
    card_icons = db["card_icons"]
    card_star_rules = db["card_star_rules"]
    characters = db["characters"]
    bs_chars = db["battle_styles"]["characters"]
    protocols = db["protocols"]
    core_boxes = db["core_boxes"]
    streams = db["streams"]

    # Dynamic gaps
    missing_cb = [k for k, v in characters.items() if not v.get("captain_buff")]
    missing_phash = [k for k in cards if k not in card_icons]
    missing_bs = [k for k in characters if k not in bs_chars]
    missing_base = [k for k, v in characters.items() if not v.get("base_stats")]
    unverified_boxes = [
        k for k, v in core_boxes.items()
        if "待实机确认" in str(v.get("rule_status") or "")
    ]
    rating_tiers = extensions["match_record_catalog"].get("rating_tiers") or []
    unverified_ratings = [r["tier"] for r in rating_tiers if r.get("rank") != "verified"]
    verified_char_prog = extensions["character_progression"].get("verified_notes") or {}
    missing_char_prog = [
        k for k in characters
        if verified_char_prog.get(k, {}).get("rank") != "verified"
    ]
    challenge_tiers = extensions["combat_and_challenge"]["challenge_levels"].get("tiers") or []
    verified_chal = sum(1 for t in challenge_tiers if t.get("rank") == "verified")
    samples = extensions["match_record_catalog"].get("verified_samples") or []
    verified_samples = sum(1 for s in samples if s.get("rank") == "verified")

    metrics = [
        {
            "id": "cards_formula",
            "label": "心得卡公式与星级规则",
            "done": sum(1 for cv in cards.values() if cv.get("formula_known")) if cards else 0,
            "total": len(cards),
            "rank": "verified" if len(card_star_rules) == len(cards) and all(cv.get("formula_known") for cv in cards.values()) else "partial",
        },
        {
            "id": "card_shapes",
            "label": "心得卡 24×24 轮廓掩码",
            "done": len(card_shapes),
            "total": len(cards),
            "rank": "verified" if len(card_shapes) == len(cards) else "partial",
        },
        {
            "id": "card_phash",
            "label": "心得卡视觉指纹 (pHash)",
            "done": len(cards) - len(missing_phash),
            "total": len(cards),
            "rank": "verified" if not missing_phash else "partial",
        },
        {
            "id": "protocols",
            "label": "协议技能库 (1★–5★/满级表)",
            "done": len(protocols),
            "total": len(protocols),
            "rank": "verified",
        },
        {
            "id": "core_boxes",
            "label": "芯盒拓扑与特性规则",
            "done": len(core_boxes) - len(unverified_boxes),
            "total": len(core_boxes),
            "rank": "verified" if not unverified_boxes else "partial",
        },
        {
            "id": "captain_buffs",
            "label": "选手队长天赋 (Lv.1–Lv.3)",
            "done": len(characters) - len(missing_cb),
            "total": len(characters),
            "rank": "verified" if not missing_cb else "partial",
        },
        {
            "id": "battle_styles",
            "label": "选手双战斗流派元数据",
            "done": len(characters) - len(missing_bs),
            "total": len(characters),
            "rank": "verified" if not missing_bs else "partial",
        },
        {
            "id": "base_stats",
            "label": "选手初始洁净面板 (base_stats)",
            "done": len(characters) - len(missing_base),
            "total": len(characters),
            "rank": "verified" if not missing_base else "unverified",
        },
        {
            "id": "streams",
            "label": "日常直播收益与掉落表",
            "done": len(streams),
            "total": len(streams),
            "rank": "verified",
        },
        {
            "id": "match_records_and_rating",
            "label": "参赛记录样本与评级阈值",
            "done": verified_samples + (len(rating_tiers) - len(unverified_ratings)),
            "total": len(samples) + len(rating_tiers),
            "rank": "partial" if (verified_samples > 0 or verified_chal > 0) else "unverified",
        },
    ]

    bounties: list[dict[str, Any]] = []
    if unverified_boxes:
        for bname in unverified_boxes:
            bounties.append({
                "id": f"corebox-verify-{bname}",
                "category": "芯盒规则",
                "priority": "P0",
                "title": f"《{bname}》特性面板与对抗属性待实机核验",
                "missing_count": 1,
                "missing_items": [bname],
                "how_to_capture": f"在二测芯盒界面打开《{bname}》并截取完整特性说明面板及 PvP 初始盘面，核对 traits 描述与 box_rules 是否一致。",
                "patch_template": {
                    "target_collection": "05_core_boxes.json",
                    "core_boxes": {
                        bname: {
                            "rule_status": "已实机确认",
                            "traits": core_boxes[bname].get("traits", []),
                        }
                    },
                },
            })

    if missing_cb:
        bounties.append({
            "id": "missing-captain-buffs",
            "category": "队长天赋",
            "priority": "P0",
            "title": f"补充 {len(missing_cb)} 名选手的队长天赋（Lv.1–Lv.3）",
            "missing_count": len(missing_cb),
            "missing_items": missing_cb,
            "how_to_capture": "在建队/选队长界面截取对应选手的队长天赋卡面（包含名称、触发时机、完整效果文字及 Lv.1–Lv.3 成长值）。",
            "patch_template": {
                "target_collection": "03_characters.json",
                "characters": {
                    missing_cb[0]: {
                        "captain_buff": {
                            "name": "<天赋名Lv.1>",
                            "trigger": "<触发时机>",
                            "effect": "<完整效果描述>",
                            "arbitrage": "",
                            "modifiers": {},
                        },
                        "captain_buff_levels": {
                            "1": {"effect": "", "modifiers": {}},
                            "2": {"effect": "", "modifiers": {}},
                            "3": {"effect": "", "modifiers": {}},
                        },
                    }
                },
            },
        })

    if missing_phash:
        bounties.append({
            "id": "missing-card-phash",
            "category": "视觉指纹",
            "priority": "P1",
            "title": f"采集 {len(missing_phash)} 张心得卡的图标 pHash 指纹",
            "missing_count": len(missing_phash),
            "missing_items": missing_phash,
            "how_to_capture": "在商店或中继空间遇到缺指纹心得卡时运行 VCS 抓帧，自动提取 38B/76hex 图标感知哈希并回填至 02_vision_fingerprints.json。",
            "patch_template": {
                "target_collection": "02_vision_fingerprints.json",
                "card_icons": {
                    missing_phash[0]: "<76位十六进制pHash字符串>"
                },
            },
        })

    if missing_bs:
        bounties.append({
            "id": "missing-battle-styles",
            "category": "战斗流派",
            "priority": "P1",
            "title": f"补齐 {len(missing_bs)} 名选手的双战斗流派元数据",
            "missing_count": len(missing_bs),
            "missing_items": missing_bs,
            "how_to_capture": "在选手详情页截取两位流派的名称、定位（role）、推荐站位（slot）、主对抗属性（attr）及推荐特性列表。",
            "patch_template": {
                "target_collection": "03_characters.json",
                "battle_styles": {
                    "characters": {
                        missing_bs[0]: {
                            "short_name": db["aliases"]["char_short_names"].get(missing_bs[0], missing_bs[0]),
                            "styles": [
                                {"id": 1, "name": "<流派1>", "role": "", "slot": "", "attr": "", "preferred_traits": []},
                                {"id": 2, "name": "<流派2>", "role": "", "slot": "", "attr": "", "preferred_traits": []},
                            ],
                            "no_dodge": False,
                            "roster_init": [],
                        }
                    }
                },
            },
        })

    if missing_base:
        bounties.append({
            "id": "missing-base-stats",
            "category": "洁净面板",
            "priority": "P1",
            "title": f"采集 {len(missing_base)} 名选手无加成初始面板 (base_stats)",
            "missing_count": len(missing_base),
            "missing_items": missing_base,
            "how_to_capture": "卸下所有协议技能与参赛记录加成（或新建白板存档）后，截取选手 Lv.1 原始意志/逻辑/感知与四维属性。",
            "patch_template": {
                "target_collection": "03_characters.json",
                "characters": {
                    missing_base[0]: {
                        "base_stats": {"will": 0, "logic": 0, "sense": 0},
                        "base_stats_source": "二测白板实机截图",
                    }
                },
            },
        })

    if unverified_ratings:
        bounties.append({
            "id": "match-record-rating-breakpoints",
            "category": "参赛评级",
            "priority": "P2",
            "title": f"标定参赛记录评级分档阈值 ({'/'.join(unverified_ratings)})",
            "missing_count": len(unverified_ratings),
            "missing_items": unverified_ratings,
            "how_to_capture": "收集不同分数段（特别是 C/B/B+/A/S/SS 临界点前后）的参赛记录结算截图，以缩小每档 min_score / max_score 区间。",
            "patch_template": {
                "target_collection": "07_portal_extensions.json",
                "match_record_catalog": {
                    "rating_tiers": [
                        {"tier": t, "min_score": None, "max_score": None, "rank": "partial"}
                        for t in unverified_ratings
                    ]
                },
            },
        })

    if missing_char_prog:
        bounties.append({
            "id": "character-star-affection-breakpoints",
            "category": "突破与好感",
            "priority": "P2",
            "title": f"完善 {len(missing_char_prog)} 名选手的星级命运突破与好感节点",
            "missing_count": len(missing_char_prog),
            "missing_items": missing_char_prog,
            "how_to_capture": "截取选手 1★–5★ 命运突破数值预览及好感度 Lv.1–Lv.10 解锁奖励，补充至 07_portal_extensions.json 的 verified_notes。",
            "patch_template": {
                "target_collection": "07_portal_extensions.json",
                "character_progression": {
                    "verified_notes": {
                        missing_char_prog[0]: {
                            "rank": "partial",
                            "breakthrough": "<命运突破增量>",
                            "will_thresholds": [],
                            "affection_notes": {},
                        }
                    }
                },
            },
        })

    verified_count = sum(int(m["done"]) for m in metrics)
    total_count = sum(int(m["total"]) for m in metrics)
    bounty_categories = len({b["category"] for b in bounties})

    return {
        "summary": {
            "verified_count": verified_count,
            "total_count": total_count,
            "bounty_categories": bounty_categories,
        },
        "metrics": metrics,
        "bounties": bounties,
    }


def _build_portal_payload(
    db: dict[str, Any],
    extensions: dict[str, Any],
    gd_bytes: bytes,
) -> dict[str, Any]:
    sha256 = hashlib.sha256(gd_bytes).hexdigest().lower()
    now_cn = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    coverage = compute_coverage(db, extensions)
    return {
        "schema_version": SCHEMA_VERSION,
        "vcs_version": str(db["version"]),
        "generated_at": now_cn,
        "gamedata_sha256": sha256,
        "gamedata_bytes": len(gd_bytes),
        "epoch": extensions["epoch"],
        "epochs": extensions["epochs"],
        "gamedata": db,
        "extensions": extensions,
        "coverage": coverage,
    }


def _write_text_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def run_verify(
    *,
    collections_dir: Path = COLLECTIONS_DIR,
    schema_path: Path = SCHEMA_PATH,
    gamedata_path: Path = GAMEDATA_PATH,
) -> tuple[bytes, str, dict[str, Any]]:
    schema = load_json(schema_path)
    db, extensions, raw_texts = load_collections(collections_dir)
    validate_db(db, schema=schema, extensions=extensions, raw_texts=raw_texts)
    compiled = compile_compact_bytes(db)
    sha = hashlib.sha256(compiled).hexdigest().lower()
    actual = gamedata_path.read_bytes()
    if compiled != actual:
        actual_sha = hashlib.sha256(actual).hexdigest().lower()
        raise ValidationError(
            f"Round-trip mismatch: compiled {len(compiled)}B ({sha}) != disk {len(actual)}B ({actual_sha})"
        )
    coverage = compute_coverage(db, extensions)
    return compiled, sha, coverage


def run_build(
    *,
    collections_dir: Path = COLLECTIONS_DIR,
    schema_path: Path = SCHEMA_PATH,
    gamedata_path: Path = GAMEDATA_PATH,
) -> tuple[bool, int, str]:
    schema = load_json(schema_path)
    db, extensions, raw_texts = load_collections(collections_dir)
    validate_db(db, schema=schema, extensions=extensions, raw_texts=raw_texts)
    compiled = compile_compact_bytes(db)
    sha = hashlib.sha256(compiled).hexdigest().lower()
    if gamedata_path.is_file() and gamedata_path.read_bytes() == compiled:
        return False, len(compiled), sha
    gamedata_path.write_bytes(compiled)
    return True, len(compiled), sha


def run_sync_site(
    site_dir: Path,
    *,
    collections_dir: Path = COLLECTIONS_DIR,
    schema_path: Path = SCHEMA_PATH,
) -> list[Path]:
    schema = load_json(schema_path)
    db, extensions, raw_texts = load_collections(collections_dir)
    validate_db(db, schema=schema, extensions=extensions, raw_texts=raw_texts)
    gd_bytes = compile_compact_bytes(db)
    payload = _build_portal_payload(db, extensions, gd_bytes)

    scan_privacy("portal_data.json", json.dumps(payload, ensure_ascii=False))

    data_root = site_dir / "data"
    epoch_id = str(extensions["epoch"]["id"])
    epoch_dir = data_root / epoch_id
    latest_dir = data_root / "latest"

    portal_compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    epochs_text = json.dumps(extensions["epochs"], ensure_ascii=False, indent=2) + "\n"
    bundle_text = "window.VCS_PORTAL_DATA = " + portal_compact + ";\n"

    emitted: list[Path] = []
    p_epochs = data_root / "epochs.json"
    _write_text_lf(p_epochs, epochs_text)
    emitted.append(p_epochs)

    p_ep_gd = epoch_dir / "gamedata.json"
    p_ep_gd.parent.mkdir(parents=True, exist_ok=True)
    p_ep_gd.write_bytes(gd_bytes)
    emitted.append(p_ep_gd)

    p_ep_portal = epoch_dir / "portal_data.json"
    _write_text_lf(p_ep_portal, portal_compact)
    emitted.append(p_ep_portal)

    p_ep_bundle = epoch_dir / "portal_bundle.js"
    _write_text_lf(p_ep_bundle, bundle_text)
    emitted.append(p_ep_bundle)

    p_latest_gd = latest_dir / "gamedata.json"
    p_latest_gd.parent.mkdir(parents=True, exist_ok=True)
    p_latest_gd.write_bytes(gd_bytes)
    emitted.append(p_latest_gd)

    p_latest_portal = latest_dir / "portal_data.json"
    _write_text_lf(p_latest_portal, portal_compact)
    emitted.append(p_latest_portal)

    return emitted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VCS SSOT Data Registry & Schema Compiler")
    parser.add_argument("--verify", action="store_true", help="Validate collections and verify byte-identical gamedata.json")
    parser.add_argument("--build", action="store_true", help="Validate collections and write gamedata.json only if changed")
    parser.add_argument("--sync-site", action="store_true", help="Validate and emit static portal data bundles under --site-dir/data/")
    parser.add_argument("--site-dir", default=r"D:\Design\个人站\vcs", help="Target VCS portal directory for --sync-site")
    args = parser.parse_args(argv)

    if not (args.verify or args.build or args.sync_site):
        parser.error("Specify at least one of --verify, --build, or --sync-site")

    try:
        if args.build:
            changed, size, sha = run_build()
            state = "UPDATED" if changed else "UNCHANGED"
            print(f"[OK] build {state}: gamedata.json {size} bytes sha256={sha}")
        if args.verify:
            compiled, sha, cov = run_verify()
            s = cov["summary"]
            print(
                f"[OK] verify MATCH: {len(compiled)} bytes sha256={sha} "
                f"(coverage={s['verified_count']}/{s['total_count']}, bounty_categories={s['bounty_categories']})"
            )
        if args.sync_site:
            emitted = run_sync_site(Path(args.site_dir))
            print(f"[OK] sync-site emitted {len(emitted)} files under {Path(args.site_dir) / 'data'}:")
            for p in emitted:
                print(f"  - {p} ({p.stat().st_size} bytes)")
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
