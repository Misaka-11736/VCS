# -*- coding: utf-8 -*-
"""VCS v1.1.8 data-driven local store backed by gamedata.json (pure stdlib)."""
from __future__ import annotations
import copy, json, os, re, sys, tempfile, threading, time
from typing import Any

APP_VERSION = "1.1.8"
FILE_LOCK = threading.RLock()
_FILE_LOCK = FILE_LOCK
RUN_STATE_KEYS = ("leader_skills", "roster_talent", "core_gap", "intel_note")
ONBOARDING_KEYS = ("team", "record", "relay", "protocol")
RUN_STATE_META = [("leader_skills", "队长/协议"), ("roster_talent", "阵容/才艺"), ("core_gap", "芯盒/星数"), ("intel_note", "赛程/敌情")]
TALENT_KEYS, _STAT_KEYS = ("歌", "舞", "游", "杂"), ("will", "logic", "sense", "stress")
_DEFAULT_SHORT_NAMES = {
    "七海Nana7mi": "七海",
    "雪糕cheese": "雪糕",
    "东爱璃Lovely": "东爱璃",
    "宣小纸不怕火": "宣小纸",
    "白神遥Haruka": "白神遥",
    "恬豆发芽了": "恬豆",
    "伊万酱哒油": "伊万",
    "菜菜子Nanako": "菜菜子",
}
_PLACEHOLDER_MEMBER_RE = re.compile(r"(主力|队员|角色)\d+")
_NEG_WINDOW_RE = re.compile(r"(?:无法|取消|移除|禁止|不会|不能|不|禁|无)")
_DEFAULT_MOD_NUM_KEYS = (
    "stream_fans_pct", "stream_pt_pct", "will_growth_pct", "logic_growth_pct",
    "sense_growth_pct", "fans_growth_pct", "pt_growth_pct", "train_all_pct",
    "train_great_prob", "stream_hot_prob",
)
_DEFAULT_MOD_INT_KEYS = (
    "stream_cap_bonus", "daily_stress_heal", "init_pt", "init_fans",
    "init_will", "init_logic", "init_sense", "night_chat_lucky_extra",
    "free_high_cards", "train_stress_delta", "emotion_talk_bonus",
    "card_upgrade_cap_bonus", "date_stress_heal",
    "shop_refresh_bonus", "diff_last_train_stress_delta",
    "same_last_train_stress_delta", "init_shop_level_bonus",
    "miracle_pt", "miracle_fans",
)
_DEFAULT_MOD_BOOL_KEYS = (
    "has_mercenary", "has_date", "has_night_chat", "extra_intel_prob",
    "can_swap_captain", "has_miracle_cup", "cart_bulk_discount",
    "card_upgrade_discount", "has_pressure_event",
)
_DEFAULT_MOD_STR_KEYS = ("grant_card", "grant_core_box")
_DEFAULT_MOD_DICT_KEYS = ("cart_discount_tiers",)
_cp, _META_CACHE = copy.deepcopy, None
def resource_path(rel: str) -> str:
    hp = os.environ.get("VCS_HOTPATCH_DIR", "")
    if hp:
        cand = os.path.join(hp, rel)
        if os.path.exists(cand):
            return cand
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def app_dir() -> str:
    env_dir = os.environ.get("VCS_APP_DIR", "").strip()
    if env_dir:
        return os.path.abspath(env_dir)
    target = sys.executable if getattr(sys, "frozen", False) else __file__
    return os.path.dirname(os.path.abspath(target))


def ver_tuple(ver: Any) -> tuple[int, int, int]:
    parts = [int(p) for p in re.findall(r"\d+", str(ver or "0.0.0"))[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def merge_user_gamedata(factory_db: dict[str, Any], user_db: dict[str, Any]) -> dict[str, Any]:
    merged = _cp(factory_db if isinstance(factory_db, dict) else {})
    udb = _d(user_db)
    wl = _official(merged)
    user_eq = _sanitize_protos(udb.get("equipped_protocol_skills"), merged)
    if user_eq:
        merged["equipped_protocol_skills"] = user_eq
    merged_protos = merged.setdefault("protocols", {})
    for pname, uval in _d(udb.get("protocols")).items():
        if not isinstance(uval, dict):
            continue
        if wl and pname not in wl:
            continue
        target = merged_protos.get(pname)
        if not isinstance(target, dict):
            continue
        for lv_key in ("level", "user_level"):
            val = uval.get(lv_key)
            if _n(val) and int(val) > 0:
                target[lv_key] = int(val)
        for st_key in ("stars", "user_stars"):
            val = uval.get(st_key)
            base_st = int(target.get(st_key) or 1)
            if _n(val) and int(val) > base_st:
                target[st_key] = int(val)
    merged_icons = merged.setdefault("card_icons", {})
    for ikey, ival in _d(udb.get("card_icons")).items():
        if (
            ikey not in merged_icons
            and isinstance(ival, str)
            and len(ival) >= 60
            and re.fullmatch(r"[0-9a-fA-F]+", ival)
        ):
            merged_icons[ikey] = ival.lower()
    if isinstance(udb.get("auto_check_update"), bool):
        merged["auto_check_update"] = udb["auto_check_update"]
    return _clean_db(merged)
GAMEDATA_PATH, CURRENT_RUN_PATH = os.path.join(app_dir(), "gamedata.json"), os.path.join(app_dir(), "current_run.json")
ACCOUNT_PROFILE_PATH = os.path.join(app_dir(), "account_profile.json")
def _s(v: Any) -> str: return re.sub(r"\s+", " ", v).strip() if isinstance(v, str) else ""
def _d(v: Any) -> dict[str, Any]: return v if isinstance(v, dict) else {}
def _l(v: Any) -> list[Any]: return v if isinstance(v, list) else []
def _n(v: Any) -> bool: return isinstance(v, (int, float)) and not isinstance(v, bool)
def _dedupe_strs(seq: Any) -> list[str]: return list(dict.fromkeys(x for item in (seq or ()) if (x := _s(item))))
def _jload(path: str, default: Any) -> Any:
    if not os.path.exists(path): return default
    with open(path, "r", encoding="utf-8") as f: return json.load(f)
def _meta(db: dict[str, Any] | None = None) -> dict[str, Any]:
    global _META_CACHE
    if isinstance(db, dict) and isinstance(db.get("store_meta"), dict): return db["store_meta"]
    if _META_CACHE is None:
        src = GAMEDATA_PATH if os.path.exists(GAMEDATA_PATH) else resource_path("gamedata.json")
        try: _META_CACHE = _jload(src, {}).get("store_meta") or {}
        except (OSError, json.JSONDecodeError): _META_CACHE = {}
    return _META_CACHE
def bump_version_base10(ver: str) -> str:
    a, b, c = ([int(p) for p in re.findall(r"\d+", str(ver or "1.0.0"))[:3]] + [0, 0, 0])[:3]
    b, c = (b + 1, 0) if c >= 9 else (b, c + 1)
    return f"{a + 1}.0.{c}" if b > 9 else f"{a}.{b}.{c}"
def _atomic_write_json(path: str, obj: Any) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        for attempt in range(4):
            try: return os.replace(tmp, path)
            except (PermissionError, OSError):
                if attempt == 3: raise
                time.sleep(0.03)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                _ = None
def _official(db: dict[str, Any] | None = None) -> set[str]:
    return set(_meta(db).get("official_protocols") or _d(_d(db).get("protocols")))
def _sanitize_protos(items: Any, db: dict[str, Any] | None = None) -> list[str]:
    return [p for p in _dedupe_strs(items) if not (wl := _official(db)) or p in wl]
def resolve_char_alias(name: str, db: dict[str, Any] | None = None) -> str:
    s, amap = _s(name), _d(_d(db).get("aliases")).get("characters") or _d(_d(db).get("char_aliases"))
    return (amap.get(s) or amap.get(s.lower()) or s) if s else ""
def short_char_name(name: str, db: dict[str, Any] | None = None) -> str:
    s = _s(name)
    if not s:
        return ""
    resolved = resolve_char_alias(s, db) or s
    short_map = _d(_d(_d(db).get("aliases")).get("char_short_names"))
    for key in (resolved, s):
        if key in short_map and _s(short_map[key]):
            return _s(short_map[key])
    for key in (resolved, s):
        if key in _DEFAULT_SHORT_NAMES:
            return _DEFAULT_SHORT_NAMES[key]
    return resolved
def is_valid_member_name(name: str, db: dict[str, Any] | None = None) -> bool:
    s, bad = resolve_char_alias(name, db), _meta(db).get("bad_member_tokens") or ()
    if not s or not (2 <= len(s) <= 16) or re.fullmatch(r"[\d\W_]+", s):
        return False
    if _PLACEHOLDER_MEMBER_RE.fullmatch(s):
        return False
    if any(t in s.lower() for t in bad):
        return False
    return (not (chars := _d(_d(db).get("characters")))) or (s in chars) or any("\u4e00" <= c <= "\u9fff" for c in s)
_is_valid_member_name = is_valid_member_name
def _valid_member(name: Any, db: dict[str, Any] | None = None) -> str:
    return c if is_valid_member_name(c := resolve_char_alias(name, db), db) else ""

def _mod_key_lists(meta: dict[str, Any]) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    def _comb(field: str, defaults: tuple[str, ...]) -> list[str]:
        return _dedupe_strs(list(meta.get(field) or ()) + list(defaults))
    return (
        _comb("mod_num_keys", _DEFAULT_MOD_NUM_KEYS),
        _comb("mod_int_keys", _DEFAULT_MOD_INT_KEYS),
        _comb("mod_bool_keys", _DEFAULT_MOD_BOOL_KEYS),
        _comb("mod_str_keys", _DEFAULT_MOD_STR_KEYS),
        _comb("mod_dict_keys", _DEFAULT_MOD_DICT_KEYS),
    )

def _merge_mods(acc: dict[str, Any], inc: Any, db: dict[str, Any] | None = None) -> None:
    meta, src = _meta(db), _d(inc)
    num_keys, int_keys, bool_keys, str_keys, dict_keys = _mod_key_lists(meta)
    for k, v in _d(src.get("train_pct")).items():
        if _n(v):
            acc.setdefault("train_pct", {})[k] = round(float(acc.get("train_pct", {}).get(k, 0)) + float(v), 4)
    for k in num_keys:
        if _n(src.get(k)):
            acc[k] = round(float(acc.get(k, 0)) + float(src[k]), 4)
    for k in int_keys:
        if _n(src.get(k)):
            if k in ("miracle_pt", "miracle_fans"):
                acc[k] = max(int(acc.get(k, 0)), int(src[k]))
            else:
                acc[k] = int(acc.get(k, 0)) + int(src[k])
    for k in bool_keys:
        if src.get(k):
            acc[k] = True
    for k in str_keys:
        sv = _s(src.get(k))
        if sv:
            cur = _s(acc.get(k))
            if not cur:
                acc[k] = sv
            elif sv not in cur.split("/"):
                acc[k] = f"{cur}/{sv}"
    for k in dict_keys:
        dv = src.get(k)
        if isinstance(dv, dict) and dv:
            target = acc.setdefault(k, {})
            if isinstance(target, dict):
                target.update(_cp(dv))

def _has_non_negated_kw(s: str, pat: str) -> bool:
    if not pat:
        return False
    start = 0
    while True:
        idx = s.find(pat, start)
        if idx < 0:
            return False
        prefix = s[max(0, idx - 4):idx]
        if not _NEG_WINDOW_RE.search(prefix):
            return True
        start = idx + len(pat)

def extract_modifiers_from_text(text: str, db: dict[str, Any] | None = None) -> dict[str, Any]:
    s, mods = _s(text), {}
    if not s:
        return mods
    tr_re = r"(体能|策略|表演)训练收益\s*([+＋\-－])\s*(\d+(?:\.\d+)?)\s*%"
    if tp := {f"{m[1]}训练": round((-1 if m[2] in "-－" else 1) * float(m[3]) / 100, 4) for m in re.finditer(tr_re, s)}:
        mods["train_pct"] = tp
    for zh, key in (("意志", "will"), ("逻辑", "logic"), ("感知", "sense"), ("粉丝", "fans"), ("积分", "pt")):
        if m := re.search(rf"{zh}成长\s*(?:(降低|减少|[-－])|提升|增加|[+＋])\s*(\d+(?:\.\d+)?)\s*%", s):
            mods[f"{key}_growth_pct"] = round((-1 if m[1] else 1) * float(m[2]) / 100, 4)
    for kind, pat, key in _meta(db).get("text_mod_rules") or ():
        if kind == "kw":
            if _has_non_negated_kw(s, pat):
                mods[key] = True
        elif m := re.search(pat, s):
            if kind == "re_pct":
                val = round((-1 if m[1] in "-－" else 1) * float(m[2]) / 100, 4)
                mods["stream_fans_pct"] = val
                if "粉丝" not in m[0]:
                    mods["stream_pt_pct"] = val
            else:
                mods[key] = int(m[1]) if kind == "re_int" else round((-1 if kind == "re_neg" else 1) * float(m[1]) / 100, 4)
    return mods

def evaluate_protocol_at(name: str, level: int = 0, stars: int = 0, db: dict[str, Any] | None = None) -> dict[str, Any]:
    pname = _s(name)
    entry = _d(_d(db).get("protocols")).get(pname)
    if not isinstance(entry, dict):
        return {"found": False, "name": pname, "level": int(level or 0), "stars": int(stars or 1),
                "cost": 5, "main_unlocked": False, "active_modifiers": {}}
    lv = max(1, min(int(entry.get("max_level") or 30), int(level or entry.get("user_level") or entry.get("level") or 1)))
    st = max(1, min(5, int(stars or entry.get("user_stars") or entry.get("stars") or 1)))
    cbs, mulv, act = _l(entry.get("cost_by_star")), int(entry.get("main_unlock_level") or 10), {}
    if lv >= mulv:
        mbl = _d(entry.get("main_by_level"))
        keys = sorted(int(k) for k in mbl if str(k).isdigit() and int(k) <= lv)
        chosen = _d(mbl.get(str(keys[-1]))) if keys else {}
        mtxt = _s(chosen.get("text")) or _s(entry.get("main_skill") or entry.get("official_desc"))
        _merge_mods(act, chosen.get("modifiers") or entry.get("main_modifiers"), db)
    else:
        mtxt = f"🔒LV.{mulv}解锁: {_s(entry.get('official_desc') or entry.get('main_skill'))}"
    kmap, un_subs, lk_subs = _d(_d(db).get("protocol_slot_kinds")), [], []
    for sl in entry.get("sub_slots") or ():
        ust, vals = int(sl.get("unlock_star") or 1), _l(sl.get("values"))
        val = int(vals[lv - 1]) if len(vals) >= lv else 0
        lbl = (_s(sl.get("label_tpl")) or "{v}").replace("{v}", str(val))
        if st < ust:
            lk_subs.append(f"🔒{ust}星:{lbl}")
            continue
        un_subs.append(lbl)
        if spec := kmap.get(_s(sl.get("kind"))):
            sv = round(val * spec["scale"], 4) if spec["scale"] != 1 else val
            inc = ({spec["mod"]: {spec["sub"]: sv}} if "sub" in spec else
                   {mk: sv for mk in spec["mods"]} if "mods" in spec else {spec["mod"]: sv})
            _merge_mods(act, inc, db)
    cost = int(cbs[st - 1]) if len(cbs) >= st else int(entry.get("cost") or 5)
    return {"found": True, "name": pname, "rarity": _s(entry.get("rarity")), "level": lv, "stars": st, "cost": cost,
            "main_unlock_level": mulv, "main_unlocked": lv >= mulv, "main_text": mtxt,
            "unlocked_subs": un_subs, "locked_subs": lk_subs, "active_modifiers": act}

def compute_active_modifiers(run: dict[str, Any], db: dict[str, Any] | None = None) -> dict[str, Any]:
    meta, r, d = _meta(db), _d(run), _d(db)
    num_keys, int_keys, bool_keys, str_keys, dict_keys = _mod_key_lists(meta)
    acc: dict[str, Any] = {
        "train_pct": {"体能训练": 0.0, "策略训练": 0.0, "表演训练": 0.0},
        **{k: 0.0 for k in num_keys},
        **{k: 0 for k in int_keys},
        **{k: False for k in bool_keys},
        **{k: "" for k in str_keys},
        **{k: {} for k in dict_keys},
    }
    for pn in _sanitize_protos(_l(d.get("equipped_protocol_skills")) + _l(r.get("run_protocols")), d):
        det = _d(_d(r.get("protocol_details")).get(pn))
        ev = evaluate_protocol_at(pn, int(det.get("level") or 0), int(det.get("stars") or 0), db=d)
        _merge_mods(acc, ev["active_modifiers"] if ev["found"] else extract_modifiers_from_text(det.get("effect"), d), d)
    _merge_mods(acc, r.get("record_modifiers"), d)
    cb = _d(r.get("captain_buff"))
    cb_name, cb_eff = _s(cb.get("name")), _s(cb.get("effect"))
    ch = _d(_d(d.get("characters")).get(resolve_char_alias(r.get("captain"), d)))
    db_mods: dict[str, Any] = {}
    lv_ent: dict[str, Any] = {}
    if mlv := re.search(r"Lv\.?\s*(\d+)", cb_name, re.I):
        lv_ent = _d(_d(ch.get("captain_buff_levels")).get(mlv.group(1)))
        if isinstance(lv_ent.get("modifiers"), dict) and lv_ent["modifiers"]:
            db_mods = dict(lv_ent["modifiers"])
        elif _s(lv_ent.get("effect")):
            db_mods = extract_modifiers_from_text(_s(lv_ent["effect"]), d)
    if not db_mods:
        db_mods = dict(_d(_d(ch.get("captain_buff")).get("modifiers")))
    if cb_eff:
        eff_mods = extract_modifiers_from_text(cb_eff, d)
        cb_mods = {**db_mods, **eff_mods}
    else:
        cb_mods = db_mods
    _merge_mods(acc, cb_mods, d)
    return acc
def parse_card_tooltip_to_dsl(name: str, text: str, attr: str = "") -> dict[str, Any]:
    pat = r"(攻击|抗压|驻场加成|连携加成|治疗效果|同接减伤)\s*([+＋\-－])\s*(\d+(?:\.\d+)?)\s*%"
    mods = {f"{m[1]}%": round((-1 if m[2] in "-－" else 1) * float(m[3]), 2) for m in re.finditer(pat, _s(text))}
    return {"name": _s(name), "attr": _s(attr), "effect": _s(text), "level_mods": {"1": mods} if mods else {}, "formula_known": True}
def format_card_dsl_summary(card_entry: dict[str, Any]) -> str:
    c = _d(card_entry)
    hdr = f"【{_s(c.get('name')) or '心得'}】({c.get('attr', '')}·{c.get('quality', '')}·上限{c.get('star_cap', 15)}★)"
    return f"{hdr}: {_s(c.get('placement_desc') or c.get('effect')) or '公式已内置'}"

def _empty_run(db: dict[str, Any] | None = None) -> dict[str, Any]:
    return _cp(_meta(db).get("empty_run") or {"members": [], "run_protocols": [], "onboarding": {}, "run_state": {}})
def _normalize_run(raw: Any, db: dict[str, Any] | None = None) -> dict[str, Any]:
    run, r, wl = _empty_run(db), _d(raw), _official(db)
    if not r: return run
    run["captain"] = _valid_member(r.get("captain"), db)
    run["captain_buff"] = {k: _s(_d(r.get("captain_buff")).get(k)) for k in ("name", "effect")}
    run["members"] = _dedupe_strs(m for x in _l(r.get("members")) if (m := _valid_member(x, db)))[:5]
    for dk in ("member_stats", "member_train_rates", "member_talents", "member_styles",
               "lineup_slots", "record_modifiers", "resources", "enemy_intel"):
        if isinstance(r.get(dk), dict): run[dk] = _cp(r[dk])
    run["team_talents"] = {k: int(v) for k, v in _d(r.get("team_talents")).items() if k in TALENT_KEYS and _n(v)}
    run["run_protocols"] = _sanitize_protos(r.get("run_protocols"), db)
    run["protocol_details"] = {k: _cp(v) for k, v in _d(r.get("protocol_details")).items() if (not wl or k in wl) and isinstance(v, dict)}
    for ik in ("days_left", "record_score", "challenge_level", "stars", "unlocked_budget_k"):
        if _n(r.get(ik)) and r[ik] >= 0: run[ik] = int(r[ik])
    run["card_upgrades"] = {k: max(0, int(_d(r.get("card_upgrades")).get(k) or 0)) for k in ("used", "max")}
    for lk in ("objectives", "relay_cards", "owned_cards"): run[lk] = [_cp(x) for x in _l(r.get(lk)) if isinstance(x, dict)]
    dc, ob, rs = _d(r.get("day_plan_cache")), _d(r.get("onboarding")), _d(r.get("run_state") or r.get("pills"))
    st = [_cp(x) for x in _l(dc.get("streams")) if isinstance(x, dict) and _s(x.get("title"))]
    run["day_plan_cache"] = {
        "days_left": int(dc.get("days_left") or 0),
        "date": _s(dc.get("date")),
        "scanned_members": _dedupe_strs(dc.get("scanned_members")),
        "streams": st,
    }
    run["core_box_name"] = _s(r.get("core_box_name") or r.get("core_box"))
    run["onboarding"] = {k: ob.get(k) is True for k in ONBOARDING_KEYS}
    run["run_state"] = {k: _s(rs.get(k)) for k in RUN_STATE_KEYS}
    return run

def merge_stream_entry(old: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any]:
    """Field-level merge for stream entries so sparse frames never wipe rich cached fields."""
    base = _cp(old) if isinstance(old, dict) else {}
    inc = _d(new)
    has_inc_reqs = bool(_d(inc.get("reqs")))
    has_inc_metrics = (_n(inc.get("fans")) and inc["fans"] > 0) or (_n(inc.get("pt")) and inc["pt"] > 0)
    for k, v in inc.items():
        if k in ("is_hot", "from_ocr"):
            base[k] = bool(base.get(k) or v)
        elif k == "unmet_count":
            if has_inc_reqs and _n(v):
                base[k] = max(0, int(v))
            elif _n(v) and int(v) > 0:
                base[k] = int(v)
            elif k not in base:
                base[k] = max(0, int(v)) if _n(v) else 0
        elif k == "preview_count":
            if _n(v) and int(v) > 0 and (has_inc_metrics or not base.get(k)):
                base[k] = int(v)
        elif isinstance(v, (list, tuple)):
            if any(v):
                base[k] = list(v)
            elif k not in base:
                base[k] = list(v)
        elif isinstance(v, dict):
            if v:
                base[k] = _cp(v)
            elif k not in base:
                base[k] = {}
        elif isinstance(v, str):
            sv = _s(v)
            if sv:
                base[k] = sv
            elif k not in base:
                base[k] = ""
        elif isinstance(v, bool):
            base[k] = bool(base.get(k) or v)
        elif _n(v):
            if v > 0 or k not in base:
                base[k] = v
        elif v is not None and k not in base:
            base[k] = _cp(v)
    return base
def _merge_card_copies(old: list[dict[str, Any]], inc: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ob, nb, out = {}, {}, []
    for tgt, src in ((ob, old), (nb, inc)):
        for c in src:
            if cn := _s(_d(c).get("name")): tgt.setdefault(cn, []).append(_cp(c))
    for cn in dict.fromkeys([*ob, *nb]):
        ol, nl = sorted(ob.get(cn, []), key=lambda x: -int(x.get("level") or 0)), sorted(nb.get(cn, []), key=lambda x: -int(x.get("level") or 0))
        for i in range(max(len(ol), len(nl))):
            if i < min(len(ol), len(nl)): out.append({**ol[i], **nl[i], "level": max(int(ol[i].get("level") or 0), int(nl[i].get("level") or 0))})
            else: out.append(nl[i] if i < len(nl) else ol[i])
    return out
def _sync_proto_eq(db: dict[str, Any], eq_in: Any, uneq_in: Any, replace: bool = False) -> list[str]:
    old, rem = _sanitize_protos(db.get("equipped_protocol_skills"), db), set(_sanitize_protos(uneq_in, db))
    base = eq_in if (replace and isinstance(eq_in, list) and eq_in) else old + _l(eq_in)
    cur = [p for p in _sanitize_protos(base, db) if p not in rem]
    if cur == old: return []
    db["equipped_protocol_skills"], gone = cur, [p for p in old if p in rem]
    return (["卸下协议:" + "/".join(gone)] if gone else []) + ["默认协议:" + ("/".join(cur) or "空")]
def _clean_db(db: dict[str, Any]) -> dict[str, Any]:
    if (wl := _official(db)) and isinstance(db.get("protocols"), dict):
        db["protocols"] = {k: v for k, v in db["protocols"].items() if k in wl and isinstance(v, dict)}
    db["equipped_protocol_skills"] = _sanitize_protos(db.get("equipped_protocol_skills"), db)
    return db
def load_gamedata() -> dict[str, Any]:
    global _META_CACHE
    with FILE_LOCK:
        fb = {"version": APP_VERSION, "equipped_protocol_skills": [], "protocols": {}, "cards": {}, "characters": {}}
        res_path = resource_path("gamedata.json")
        try:
            factory_db = _jload(res_path, fb)
        except (OSError, json.JSONDecodeError):
            factory_db = fb
        if not isinstance(factory_db, dict):
            factory_db = fb
        has_user = os.path.exists(GAMEDATA_PATH)
        same_file = os.path.abspath(GAMEDATA_PATH) == os.path.abspath(res_path)
        if has_user and not same_file:
            try:
                user_db = _jload(GAMEDATA_PATH, None)
            except (OSError, json.JSONDecodeError):
                user_db = None
            if isinstance(user_db, dict):
                if ver_tuple(factory_db.get("version")) > ver_tuple(user_db.get("version")):
                    merged = merge_user_gamedata(factory_db, user_db)
                    _META_CACHE = None
                    try:
                        _atomic_write_json(GAMEDATA_PATH, merged)
                    except (OSError, PermissionError):
                        _ = None
                    return merged
                return _clean_db(user_db)
        return _clean_db(factory_db)
def save_gamedata(data: dict[str, Any]) -> None:
    with FILE_LOCK:
        _atomic_write_json(GAMEDATA_PATH, _clean_db(data) if isinstance(data, dict) else data)
def upsert_gamedata(patch: dict[str, Any]) -> list[str]:
    if not isinstance(patch, dict):
        return []
    with FILE_LOCK:
        db, labels, wl = load_gamedata(), [], _official()
        for sec, lbl in (("characters", "角色"), ("protocols", "协议"), ("cards", "心得卡"), ("core_boxes", "芯盒")):
            for rk, rv in _d(patch.get(sec)).items():
                nm = resolve_char_alias(rk, db) if sec == "characters" else _s(rk)
                ok = nm and isinstance(rv, dict) and (sec != "protocols" or not wl or nm in wl)
                if not ok:
                    continue
                old_ent = _d(_d(db.get(sec)).get(nm))
                if any(old_ent.get(pk) != pv for pk, pv in rv.items()):
                    db.setdefault(sec, {}).setdefault(nm, {}).update(_cp(rv))
                    labels.append(f"{lbl}:{nm}")
        for k, v in _d(patch.get("card_icons")).items():
            if isinstance(v, str) and len(v) >= 60 and re.fullmatch(r"[0-9a-fA-F]+", v) and _d(db.get("card_icons")).get(k) != v.lower():
                db.setdefault("card_icons", {})[k] = v.lower()
                labels.append(f"卡图:{k}")
        if isinstance(patch.get("owned_cards"), list):
            old_owned = db.get("owned_cards") or []
            merged_owned = _merge_card_copies(old_owned, patch["owned_cards"])
            if merged_owned != old_owned:
                db["owned_cards"] = merged_owned
                labels.append("卡库同步")
        labels += _sync_proto_eq(db, patch.get("equipped_protocol_skills"), patch.get("unequipped_protocol_skills"),
                                 bool(patch.get("equipped_protocol_replace")))
        if labels:
            save_gamedata(db)
        return labels
def load_current_run(db: dict[str, Any] | None = None) -> dict[str, Any]:
    with FILE_LOCK:
        try:
            return _normalize_run(_jload(CURRENT_RUN_PATH, {}), db)
        except (OSError, json.JSONDecodeError):
            return _empty_run(db)
def save_current_run(run: dict[str, Any]) -> None:
    with FILE_LOCK:
        _atomic_write_json(CURRENT_RUN_PATH, _normalize_run(run))
def reset_current_run() -> dict[str, Any]:
    with FILE_LOCK:
        fresh = _empty_run()
        save_current_run(fresh)
        return fresh

def empty_account_profile() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "wizard_completed": False,
        "max_protocol_cap": 0,
        "used_protocol_cap": 0,
        "equipped_protocols": [],
        "protocols": {},
        "characters": {},
    }

def _normalize_account_profile(raw: Any, db: dict[str, Any] | None = None) -> dict[str, Any]:
    prof, src, wl = empty_account_profile(), _d(raw), _official(db)
    if not src:
        return prof
    prof["schema_version"] = 1
    prof["wizard_completed"] = bool(src.get("wizard_completed"))
    if _n(src.get("max_protocol_cap")) and int(src["max_protocol_cap"]) >= 0:
        prof["max_protocol_cap"] = int(src["max_protocol_cap"])
    if _n(src.get("used_protocol_cap")) and int(src["used_protocol_cap"]) >= 0:
        prof["used_protocol_cap"] = int(src["used_protocol_cap"])
    prof["equipped_protocols"] = _sanitize_protos(src.get("equipped_protocols"), db)
    p_out: dict[str, dict[str, int]] = {}
    for pk, pv in _d(src.get("protocols")).items():
        pn = _s(pk)
        if not pn or not isinstance(pv, dict) or (wl and pn not in wl):
            continue
        ent: dict[str, int] = {}
        if _n(pv.get("level")) and int(pv["level"]) > 0:
            ent["level"] = max(1, min(99, int(pv["level"])))
        if _n(pv.get("stars")) and 1 <= int(pv["stars"]) <= 5:
            ent["stars"] = int(pv["stars"])
        if _n(pv.get("cost")) and int(pv["cost"]) > 0:
            ent["cost"] = int(pv["cost"])
        if ent:
            p_out[pn] = ent
    prof["protocols"] = p_out
    c_out: dict[str, dict[str, Any]] = {}
    for ck, cv in _d(src.get("characters")).items():
        cn = resolve_char_alias(_s(ck), db)
        if not cn or not isinstance(cv, dict):
            continue
        cent: dict[str, Any] = {}
        if _n(cv.get("stars")) and 1 <= int(cv["stars"]) <= 5:
            cent["stars"] = int(cv["stars"])
        if _n(cv.get("affection")) and int(cv["affection"]) >= 0:
            cent["affection"] = int(cv["affection"])
        if _n(cv.get("captain_buff_level")) and int(cv["captain_buff_level"]) >= 1:
            cent["captain_buff_level"] = int(cv["captain_buff_level"])
        tl = {k: int(v) for k, v in _d(cv.get("talents")).items() if k in TALENT_KEYS and _n(v) and 0 <= int(v) <= 6}
        if tl:
            cent["talents"] = tl
        ist = {k: int(round(v)) for k, v in _d(cv.get("initial_stats")).items() if k in ("will", "logic", "sense") and _n(v) and int(v) > 0}
        if ist:
            cent["initial_stats"] = ist
        for sk in ("unlocked_styles", "locked_styles"):
            vals = _dedupe_strs(cv.get(sk))
            if vals:
                cent[sk] = vals
        if cent:
            c_out[cn] = cent
    prof["characters"] = c_out
    return prof

def check_protocol_equip_sync(prof: dict[str, Any]) -> dict[str, Any]:
    p = _d(prof)
    eq = _dedupe_strs(p.get("equipped_protocols"))
    p_map = _d(p.get("protocols"))
    used = max(0, int(p.get("used_protocol_cap") or 0))
    mx = max(0, int(p.get("max_protocol_cap") or 0))
    sum_cost = sum(int(_d(p_map.get(name)).get("cost") or 0) for name in eq)
    missing_lv = [name for name in eq if int(_d(p_map.get(name)).get("level") or 0) <= 0]
    need_scroll = (used > 0 and sum_cost < used)
    complete = (mx > 0 and used == 0) or (bool(eq) and not missing_lv and not need_scroll)
    return {
        "complete": complete,
        "equipped": eq,
        "missing_levels": missing_lv,
        "need_scroll": need_scroll,
        "sum_cost": sum_cost,
        "used_cap": used,
        "max_cap": mx,
    }

def load_account_profile(db: dict[str, Any] | None = None) -> dict[str, Any]:
    with FILE_LOCK:
        if os.path.exists(ACCOUNT_PROFILE_PATH):
            try:
                return _normalize_account_profile(_jload(ACCOUNT_PROFILE_PATH, {}), db)
            except (OSError, json.JSONDecodeError):
                return empty_account_profile()
        # First-time seamless migration from legacy user gamedata.json (if present)
        prof = empty_account_profile()
        src_db = _d(db)
        if not src_db:
            return prof
        eq = _sanitize_protos(src_db.get("equipped_protocol_skills"), src_db)
        p_migr: dict[str, dict[str, int]] = {}
        for pn, pv in _d(src_db.get("protocols")).items():
            if not isinstance(pv, dict):
                continue
            lv = int(pv.get("user_level") or pv.get("level") or 0)
            st = int(pv.get("user_stars") or pv.get("stars") or 0)
            cs = int(pv.get("cost") or 0)
            if lv > 0 or st > 1:
                ent: dict[str, int] = {}
                if lv > 0:
                    ent["level"] = lv
                if 1 <= st <= 5:
                    ent["stars"] = st
                if cs > 0 and pn in eq:
                    cbs = _l(pv.get("cost_by_star"))
                    ent["cost"] = int(cbs[st - 1]) if (1 <= st <= len(cbs)) else cs
                if ent:
                    p_migr[pn] = ent
        if eq or p_migr:
            prof["equipped_protocols"] = eq
            prof["protocols"] = p_migr
            if eq:
                prof["used_protocol_cap"] = sum(int(_d(p_migr.get(n)).get("cost") or _d(_d(src_db.get("protocols")).get(n)).get("cost") or 0) for n in eq)
            prof["wizard_completed"] = bool(eq) and all(int(_d(p_migr.get(n)).get("level") or 0) > 0 for n in eq)
        return _normalize_account_profile(prof, src_db)

def save_account_profile(prof: dict[str, Any], db: dict[str, Any] | None = None) -> None:
    with FILE_LOCK:
        _atomic_write_json(ACCOUNT_PROFILE_PATH, _normalize_account_profile(prof, db))

def apply_profile_to_gamedata(db: dict[str, Any], prof: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(db, dict):
        return db
    p = _normalize_account_profile(prof, db)
    if p["equipped_protocols"] or (p["wizard_completed"] and p["max_protocol_cap"] > 0 and p["used_protocol_cap"] == 0):
        db["equipped_protocol_skills"] = list(p["equipped_protocols"])
    db["max_protocol_cap"] = int(p["max_protocol_cap"])
    db["used_protocol_cap"] = int(p["used_protocol_cap"])
    pdb = db.setdefault("protocols", {})
    for pn, pv in p["protocols"].items():
        target = pdb.get(pn)
        if not isinstance(target, dict):
            continue
        if pv.get("level", 0) > 0:
            target["user_level"] = target["level"] = int(pv["level"])
        if 1 <= pv.get("stars", 0) <= 5:
            target["user_stars"] = target["stars"] = int(pv["stars"])
        if pv.get("cost", 0) > 0:
            target["cost"] = int(pv["cost"])
    db["account_characters"] = _cp(p["characters"])
    cdb = db.get("characters")
    if isinstance(cdb, dict):
        for cn, cv in p["characters"].items():
            tl = _d(cv.get("talents"))
            if cn in cdb and isinstance(cdb[cn], dict) and all(k in tl for k in TALENT_KEYS) and sum(int(tl[k]) for k in TALENT_KEYS) >= 2:
                cdb[cn]["talents"] = {k: int(tl[k]) for k in TALENT_KEYS}
    return db

def upsert_account_profile(
    patch: dict[str, Any],
    db: dict[str, Any] | None = None,
    calibration_reset_eq: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(patch, dict) or not patch:
        return load_account_profile(db), []
    with FILE_LOCK:
        prof = load_account_profile(db)
        before = _cp(prof)
        labels: list[str] = []
        wl = _official(db)
        if _n(patch.get("max_protocol_cap")) and int(patch["max_protocol_cap"]) > 0:
            nm = int(patch["max_protocol_cap"])
            if prof["max_protocol_cap"] != nm:
                prof["max_protocol_cap"] = nm
                labels.append(f"协议上限:{nm}P")
        if _n(patch.get("used_protocol_cap")) and int(patch["used_protocol_cap"]) >= 0:
            nu = int(patch["used_protocol_cap"])
            if prof["used_protocol_cap"] != nu:
                prof["used_protocol_cap"] = nu
        rem = set(_sanitize_protos(patch.get("unequipped_protocols"), db))
        if isinstance(patch.get("equipped_protocols"), list):
            inc_eq = _sanitize_protos(patch.get("equipped_protocols"), db)
            replace = bool(patch.get("equipped_protocol_replace")) or calibration_reset_eq
            if replace and (inc_eq or int(patch.get("used_protocol_cap") or -1) == 0):
                cur_eq = [x for x in inc_eq if x not in rem]
            else:
                cur_eq = [x for x in _dedupe_strs(prof["equipped_protocols"] + inc_eq) if x not in rem]
            if cur_eq != prof["equipped_protocols"]:
                prof["equipped_protocols"] = cur_eq
                labels.append("默认协议:" + ("/".join(cur_eq) or "空"))
        elif rem:
            cur_eq = [x for x in prof["equipped_protocols"] if x not in rem]
            if cur_eq != prof["equipped_protocols"]:
                prof["equipped_protocols"] = cur_eq
                labels.append("卸下协议:" + "/".join(sorted(rem)))
        for pk, pv in _d(patch.get("protocols")).items():
            pn = _s(pk)
            if not pn or not isinstance(pv, dict) or (wl and pn not in wl):
                continue
            cur = dict(_d(prof["protocols"].get(pn)))
            chg = False
            if _n(pv.get("level")) and int(pv["level"]) > 0:
                new_lv = max(1, min(99, int(pv["level"])))
                old_lv = int(cur.get("level") or 0)
                if (calibration_reset_eq and new_lv != old_lv) or (new_lv > old_lv):
                    cur["level"] = new_lv
                    chg = True
            if _n(pv.get("stars")) and 1 <= int(pv["stars"]) <= 5:
                new_st = int(pv["stars"])
                old_st = int(cur.get("stars") or 0)
                if new_st > old_st:
                    cur["stars"] = new_st
                    chg = True
            if _n(pv.get("cost")) and int(pv["cost"]) > 0:
                new_c = int(pv["cost"])
                if cur.get("cost") != new_c:
                    cur["cost"] = new_c
                    chg = True
            if chg:
                prof["protocols"][pn] = cur
                labels.append(f"协议:{pn}" + (f"LV.{cur['level']}" if cur.get("level") else ""))
        for ck, cv in _d(patch.get("characters")).items():
            cn = resolve_char_alias(_s(ck), db)
            if not cn or not isinstance(cv, dict):
                continue
            cur = _cp(_d(prof["characters"].get(cn)))
            chg = False
            if _n(cv.get("stars")) and 1 <= int(cv["stars"]) <= 5:
                new_st = int(cv["stars"])
                if new_st > int(cur.get("stars") or 0):
                    cur["stars"] = new_st
                    chg = True
            if _n(cv.get("affection")) and int(cv["affection"]) >= 0:
                new_af = int(cv["affection"])
                if new_af > int(cur.get("affection") or -1):
                    cur["affection"] = new_af
                    chg = True
            if _n(cv.get("captain_buff_level")) and int(cv["captain_buff_level"]) >= 1:
                new_cbl = int(cv["captain_buff_level"])
                if new_cbl > int(cur.get("captain_buff_level") or 0):
                    cur["captain_buff_level"] = new_cbl
                    chg = True
            tl = {k: int(v) for k, v in _d(cv.get("talents")).items() if k in TALENT_KEYS and _n(v) and 0 <= int(v) <= 6}
            if all(k in tl for k in TALENT_KEYS) and sum(tl.values()) >= 2:
                old_tl = _d(cur.get("talents"))
                if tl != old_tl and sum(tl.values()) >= sum(int(old_tl.get(k) or 0) for k in TALENT_KEYS):
                    cur["talents"] = tl
                    chg = True
            ist = {k: int(round(v)) for k, v in _d(cv.get("initial_stats")).items() if k in ("will", "logic", "sense") and _n(v) and int(v) > 0}
            if ist and ist != _d(cur.get("initial_stats")):
                cur["initial_stats"] = ist
                chg = True
            if cv.get("unlocked_styles") or cv.get("locked_styles"):
                un_s = _dedupe_strs(list(cur.get("unlocked_styles") or ()) + _l(cv.get("unlocked_styles")))
                lk_s = [x for x in _dedupe_strs(list(cur.get("locked_styles") or ()) + _l(cv.get("locked_styles"))) if x not in un_s]
                if un_s != (cur.get("unlocked_styles") or []) or lk_s != (cur.get("locked_styles") or []):
                    if un_s:
                        cur["unlocked_styles"] = un_s
                    cur["locked_styles"] = lk_s
                    chg = True
            if chg:
                prof["characters"][cn] = cur
                labels.append(f"选手:{cn}")
        if patch.get("wizard_completed") is True and not prof["wizard_completed"]:
            prof["wizard_completed"] = True
        elif not prof["wizard_completed"] and check_protocol_equip_sync(prof)["complete"]:
            prof["wizard_completed"] = True
            labels.append("建档完成")
        if prof != before:
            save_account_profile(prof, db)
        return prof, labels

def compute_team_talents(run: Any, db: dict[str, Any], member_talents: Any = None, direct_team_talents: Any = None) -> str:
    r = run if isinstance(run, dict) else {"members": _l(run)}
    t = direct_team_talents if isinstance(direct_team_talents, dict) else _d(r.get("team_talents"))
    if not all(k in t for k in TALENT_KEYS):
        mt = member_talents if isinstance(member_talents, dict) else _d(r.get("member_talents"))
        chars, t, has = _d(_d(db).get("characters")), {k: 0 for k in TALENT_KEYS}, False
        for m in _l(r.get("members")):
            src = _d(mt.get(m)) or _d(_d(chars.get(m)).get("talents"))
            for k in TALENT_KEYS:
                if _n(src.get(k)): t[k], has = t[k] + int(src[k]), True
        if not has: return ""
    gaps = [k for k in TALENT_KEYS if not t[k]]
    return "".join(f"{k}{t[k]}" for k in TALENT_KEYS) + (f" 缺{'/'.join(gaps)}" if gaps else "")
def get_stream_max_people(run: dict[str, Any], db: dict[str, Any] | None = None, ui_cap: int = 0) -> int:
    if _n(ui_cap) and 1 <= int(ui_cap) <= 4: return int(ui_cap)
    return min(4, 1 + max(0, int(compute_active_modifiers(run, db).get("stream_cap_bonus") or 0)))
def get_display_pills(run: dict[str, Any], db: dict[str, Any]) -> dict[str, str]:
    n = _normalize_run(run, db)
    p = dict(n["run_state"])
    if not p["leader_skills"]:
        cb = _d(_d(_d(db.get("characters")).get(n["captain"])).get("captain_buff"))
        mp, bn = get_stream_max_people(n, db), n["captain_buff"]["name"] or _s(cb.get("name"))
        bits = ([f"★{n['captain']}"] if n["captain"] else []) + ([bn] if bn else []) + ([f"同播{mp}人"] if mp > 1 else [])
        p["leader_skills"] = " | ".join(bits) or "·".join(n["run_protocols"][:3])
    if not p["roster_talent"] and n["members"]: p["roster_talent"] = compute_team_talents(n, db) or "·".join(n["members"][:4])
    if not p["core_gap"] and n["core_box_name"]: p["core_gap"] = n["core_box_name"] + (f" ★{n['stars']}" if n["stars"] > 0 else "")
    if not p["intel_note"] and n["record_score"] > 0: p["intel_note"] = f"记录分{n['record_score']}"
    return p
def _put_member_info(n: dict[str, Any], nm: str, src: dict[str, Any]) -> None:
    if st := {k: int(round(src[k])) for k in _STAT_KEYS if _n(src.get(k))}: n["member_stats"].setdefault(nm, {}).update(st)
    if tl := {k: int(v) for k, v in _d(src.get("talents")).items() if k in TALENT_KEYS and _n(v)}: n["member_talents"].setdefault(nm, {}).update(tl)
def _apply_passive_board_fields(n: dict[str, Any], src: dict[str, Any]) -> None:
    prs = src.get("passive_record_score")
    if not n["record_score"] and _n(prs) and int(prs) > 0:
        n["record_score"] = int(prs)
    pcl = src.get("passive_challenge_level")
    if not n["challenge_level"] and _n(pcl) and 1 <= int(pcl) <= 30:
        n["challenge_level"] = int(pcl)

def _apply_subtab(n: dict[str, Any], sb: dict[str, Any], db: dict[str, Any], wl: set[str]) -> None:
    if (tab := _s(sb.get("tab")).lower()) in ONBOARDING_KEYS:
        n["onboarding"][tab] = True
    _apply_passive_board_fields(n, sb)
    if tab == "protocol":
        pns = []
        for p in _l(sb.get("protocols")):
            if isinstance(p, dict) and (pn := _s(p.get("name"))) and (not wl or pn in wl):
                pns.append(pn)
                prev = _d(n["protocol_details"].get(pn))
                n["protocol_details"][pn] = {
                    "level": int(p.get("level") or 0) or int(prev.get("level") or 0),
                    "stars": int(p.get("stars") or 0) or int(prev.get("stars") or 0),
                    "rarity": _s(p.get("rarity")) or _s(prev.get("rarity")),
                    "effect": _s(p.get("effect")) or _s(prev.get("effect")),
                }
        if pns:
            base = pns if sb.get("replace_run_protocols") else n["run_protocols"] + pns
            n["run_protocols"] = _sanitize_protos(base, db)
    elif tab == "relay":
        if cs := [_cp(c) for c in _l(sb.get("cards")) if isinstance(c, dict) and _s(c.get("name"))]:
            n["relay_cards"] = cs
    elif tab == "record":
        if _n(sb.get("record_score")) and sb["record_score"] > 0:
            n["record_score"] = int(sb["record_score"])
        if isinstance(sb.get("record_modifiers"), dict):
            n["record_modifiers"] = _cp(sb["record_modifiers"])
    elif tab == "level" and _n(sb.get("challenge_level")) and sb["challenge_level"] > 0:
        n["challenge_level"] = int(sb["challenge_level"])
def apply_run_patch(run: dict[str, Any], run_patch: dict[str, Any] | None, state_patch: dict[str, Any] | None, db: dict[str, Any]) -> bool:
    before, n, rp, wl = _normalize_run(run, db), _normalize_run(run, db), _d(run_patch), _official(db)
    if tb := _d(rp.get("team_board")):
        n["onboarding"]["team"] = True
        _apply_passive_board_fields(n, tb)
        if c := _valid_member(tb.get("captain"), db): n["captain"] = c
        cb_raw = _d(tb.get("captain_buff"))
        cb_name = _s(cb_raw.get("name"))
        cb_lv = cb_raw.get("level")
        if cb_name and _n(cb_lv) and int(cb_lv) > 0 and not re.search(r"Lv\.?\s*\d+", cb_name, re.I):
            cb_name = f"{cb_name}Lv.{int(cb_lv)}"
        if cb_name:
            n["captain_buff"]["name"] = cb_name
        if cb_eff := _s(cb_raw.get("effect")):
            n["captain_buff"]["effect"] = cb_eff
        n["team_talents"].update({k: int(v) for k, v in _d(tb.get("team_talents")).items() if k in TALENT_KEYS and _n(v)})
        ms = []
        for m in _l(tb.get("members")):
            if nm := _valid_member(m.get("name") if isinstance(m, dict) else m, db):
                ms.append(nm)
                if isinstance(m, dict):
                    _put_member_info(n, nm, m)
                    if m.get("is_captain"): n["captain"] = nm
        if ms: n["members"] = _dedupe_strs(ms)[:5]
    if sb := _d(rp.get("team_board_subtab")): _apply_subtab(n, sb, db, wl)
    if c := _valid_member(rp.get("captain"), db): n["captain"] = c
    if cbn := _s(rp.get("core_box_name") or rp.get("core_box")): n["core_box_name"] = cbn
    for ik in ("stars", "record_score", "challenge_level", "days_left"):
        if _n(rp.get(ik)) and rp[ik] > 0: n[ik] = int(rp[ik])
    if _n(ub := rp.get("unlocked_budget_k")) and ub > 0:
        n["unlocked_budget_k"] = int(ub) if rp.get("replace_budget") else max(n["unlocked_budget_k"], int(ub))
    if cm := [m for x in _l(rp.get("members")) if (m := _valid_member(x, db))]:
        n["members"] = _dedupe_strs(cm if rp.get("replace_members") else n["members"] + cm)[:5]
    if isinstance(rp.get("run_protocols"), list):
        rps = _sanitize_protos(rp["run_protocols"], db)
        if rps or rp.get("replace_run_protocols"):
            n["run_protocols"] = rps if rp.get("replace_run_protocols") else _sanitize_protos(n["run_protocols"] + rps, db)
    if isinstance(rp.get("protocol_details"), dict):
        for pk, pv in rp["protocol_details"].items():
            if (not wl or pk in wl) and isinstance(pv, dict):
                prev_pd = _d(n["protocol_details"].get(pk))
                n["protocol_details"][pk] = {
                    "level": int(pv.get("level") or 0) or int(prev_pd.get("level") or 0),
                    "stars": int(pv.get("stars") or 0) or int(prev_pd.get("stars") or 0),
                    "rarity": _s(pv.get("rarity")) or _s(prev_pd.get("rarity")),
                    "effect": _s(pv.get("effect")) or _s(prev_pd.get("effect")),
                }
    if isinstance(rp.get("relay_cards"), list):
        if rcs := [_cp(c) for c in rp["relay_cards"] if isinstance(c, dict) and _s(c.get("name"))]:
            n["relay_cards"] = rcs
    if not rp.get("is_preview"):
        for rk, rv in _d(rp.get("member_stats")).items():
            if (nm := _valid_member(rk, db)) and isinstance(rv, dict) and not rv.get("is_preview"): _put_member_info(n, nm, rv)
    for dk in ("member_train_rates", "member_talents", "member_styles", "resources", "enemy_intel"):
        for k, v in _d(rp.get(dk)).items():
            if isinstance(v, dict): n[dk].setdefault(k, {}).update(_cp(v))
            else: n[dk][k] = _cp(v)
    if isinstance(rp.get("record_modifiers"), dict): n["record_modifiers"] = _cp(rp["record_modifiers"])
    if oc := _l(rp.get("owned_cards")):
        n["owned_cards"] = _cp(oc) if rp.get("owned_cards_replace") else _merge_card_copies(n["owned_cards"], oc)
    if dpc := _d(rp.get("day_plan_cache")):
        cur = n["day_plan_cache"]
        dl = int(dpc.get("days_left") or n["days_left"] or 0)
        old_dt, new_dt = _s(cur.get("date")), _s(dpc.get("date"))
        same_date = (not old_dt or not new_dt or old_dt == new_dt)
        same = (cur["days_left"] in (0, dl)) and same_date
        by_t: dict[str, dict[str, Any]] = {}
        for src_list in ([cur["streams"]] if same else []) + [_l(dpc.get("streams"))]:
            for x in src_list:
                if isinstance(x, dict) and (tt := _s(x.get("title"))):
                    by_t[tt] = merge_stream_entry(by_t.get(tt), x)
        sm = _dedupe_strs((cur["scanned_members"] if same else []) + _l(dpc.get("scanned_members")))
        n["day_plan_cache"] = {
            "days_left": dl,
            "date": (new_dt or old_dt) if same else new_dt,
            "streams": list(by_t.values())[:3],
            "scanned_members": sm,
        }
    for k in ONBOARDING_KEYS: n["onboarding"][k] = n["onboarding"][k] or (_d(rp.get("onboarding")).get(k) is True)
    for k in RUN_STATE_KEYS:
        if _s(_d(state_patch).get(k)): n["run_state"][k] = _s(state_patch[k])
    changed = n != before
    run.clear()
    run.update(n)
    if changed: save_current_run(n)
    return changed
