# -*- coding: utf-8 -*-
"""VCS v1.1.5 bootstrap entry point with SHA-256 verified hotpatch loader."""
from __future__ import annotations

import ctypes
import hashlib
import importlib.abc
import importlib.util
import json
import os
import re
import shutil
import sys
from typing import Any

BUNDLED_EXE_VERSION = "1.1.5"
ALLOWED_HOTPATCH_MODULES = (
    "store",
    "ocr_engine",
    "vision_ocr",
    "corebox_solver",
    "schedule_solver",
    "solver",
    "xuhuan_advisor",
    "updater",
)
ALLOWED_HOTPATCH_FILES = tuple(f"{m}.py" for m in ALLOWED_HOTPATCH_MODULES) + ("gamedata.json",)
_ALLOWED_SET = set(ALLOWED_HOTPATCH_FILES)
_ALLOWED_MOD_SET = set(ALLOWED_HOTPATCH_MODULES)
_BOOT_GUARD_LIMIT = 2


def _ver_tuple(ver: Any) -> tuple[int, int, int]:
    parts = [int(p) for p in re.findall(r"\d+", str(ver or "0.0.0"))[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def _get_base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _wait_for_pid(pid: int, timeout_ms: int = 4000) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    if os.name != "nt":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        synch = 0x00100000
        handle = kernel32.OpenProcess(synch, False, int(pid))
        if handle:
            try:
                kernel32.WaitForSingleObject(handle, int(timeout_ms))
            finally:
                kernel32.CloseHandle(handle)
    except Exception:
        pass


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _remove_dir_quiet(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


class _HotpatchFinder(importlib.abc.MetaPathFinder):
    """Strict allowlist finder loading verified VCS hotpatch modules first."""

    def __init__(self, hp_dir: str) -> None:
        self.hp_dir = hp_dir

    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
        if fullname not in _ALLOWED_MOD_SET:
            return None
        candidate = os.path.join(self.hp_dir, f"{fullname}.py")
        if not os.path.isfile(candidate):
            return None
        return importlib.util.spec_from_file_location(fullname, candidate)


def _activate_hotpatch(base_dir: str, increment_guard: bool = True) -> dict[str, Any]:
    hp_dir = os.path.join(base_dir, "hotpatch")
    manifest_path = os.path.join(hp_dir, "update_manifest.json")
    guard_path = os.path.join(hp_dir, ".boot_guard")
    info: dict[str, Any] = {
        "active": False,
        "reason": "no_hotpatch",
        "hotpatch_version": "",
        "purged": False,
    }
    if not os.path.isfile(manifest_path):
        return info
    try:
        with open(manifest_path, "r", encoding="utf-8") as fp:
            manifest = json.load(fp)
    except (OSError, json.JSONDecodeError):
        _remove_dir_quiet(hp_dir)
        info["reason"] = "bad_manifest_json"
        info["purged"] = True
        return info

    if not isinstance(manifest, dict):
        _remove_dir_quiet(hp_dir)
        info["reason"] = "invalid_manifest"
        info["purged"] = True
        return info

    hp_ver = str(manifest.get("version") or "").strip()
    min_exe = str(manifest.get("min_exe_version") or BUNDLED_EXE_VERSION).strip()
    if _ver_tuple(hp_ver) <= _ver_tuple(BUNDLED_EXE_VERSION):
        _remove_dir_quiet(hp_dir)
        info["reason"] = "stale_hotpatch"
        info["purged"] = True
        return info

    if _ver_tuple(min_exe) > _ver_tuple(BUNDLED_EXE_VERSION):
        _remove_dir_quiet(hp_dir)
        info["reason"] = "min_exe_mismatch"
        info["purged"] = True
        return info

    fails = 0
    if os.path.isfile(guard_path):
        try:
            with open(guard_path, "r", encoding="utf-8") as fp:
                fails = int((fp.read() or "0").strip())
        except (OSError, ValueError):
            fails = 0
    if fails >= _BOOT_GUARD_LIMIT:
        _remove_dir_quiet(hp_dir)
        info["reason"] = "crash_guard_rollback"
        info["purged"] = True
        return info

    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        _remove_dir_quiet(hp_dir)
        info["reason"] = "empty_files"
        info["purged"] = True
        return info

    for rel, meta in files.items():
        if not isinstance(rel, str) or not isinstance(meta, dict):
            _remove_dir_quiet(hp_dir)
            info["reason"] = "bad_file_entry"
            info["purged"] = True
            return info
        if rel not in _ALLOWED_SET or "/" in rel or "\\" in rel or ".." in rel:
            _remove_dir_quiet(hp_dir)
            info["reason"] = f"disallowed_file:{rel}"
            info["purged"] = True
            return info
        expected_sha = str(meta.get("sha256") or "").strip().lower()
        target = os.path.join(hp_dir, rel)
        if len(expected_sha) != 64 or not os.path.isfile(target):
            _remove_dir_quiet(hp_dir)
            info["reason"] = f"missing_or_bad_sha:{rel}"
            info["purged"] = True
            return info
        try:
            actual_sha = _sha256_file(target)
        except OSError:
            _remove_dir_quiet(hp_dir)
            info["reason"] = f"read_error:{rel}"
            info["purged"] = True
            return info
        if actual_sha != expected_sha:
            _remove_dir_quiet(hp_dir)
            info["reason"] = f"sha_mismatch:{rel}"
            info["purged"] = True
            return info

    if increment_guard:
        try:
            with open(guard_path, "w", encoding="utf-8") as fp:
                fp.write(str(fails + 1))
        except OSError:
            pass

    os.environ["VCS_HOTPATCH_DIR"] = hp_dir
    sys.meta_path.insert(0, _HotpatchFinder(hp_dir))
    if hp_dir in sys.path:
        sys.path.remove(hp_dir)
    sys.path.insert(0, hp_dir)
    info["active"] = True
    info["reason"] = "ok"
    info["hotpatch_version"] = hp_ver
    return info


def _parse_arg(args: list[str], flag: str) -> str:
    try:
        idx = args.index(flag)
    except ValueError:
        return ""
    if idx + 1 < len(args):
        return args[idx + 1]
    return ""


def _run_self_test(out_path: str, base_dir: str, boot_info: dict[str, Any]) -> int:
    import ocr_engine
    import store
    import updater
    import xuhuan_advisor

    db = store.load_gamedata()
    report = {
        "ok": True,
        "frozen": bool(getattr(sys, "frozen", False)),
        "bundled_exe_version": BUNDLED_EXE_VERSION,
        "app_version": store.APP_VERSION,
        "gamedata_version": db.get("version", ""),
        "hotpatch_dir": os.environ.get("VCS_HOTPATCH_DIR", ""),
        "boot_info": boot_info,
        "store_file": getattr(store, "__file__", ""),
        "updater_file": getattr(updater, "__file__", ""),
        "ocr_engine_file": getattr(ocr_engine, "__file__", ""),
        "advisor_file": getattr(xuhuan_advisor, "__file__", ""),
        "app_dir": store.app_dir(),
        "gamedata_path": store.GAMEDATA_PATH,
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
    return 0


def bootstrap() -> int:
    args = sys.argv[1:]
    base_dir = _get_base_dir()
    os.environ["VCS_BUNDLED_VER"] = BUNDLED_EXE_VERSION
    os.environ["VCS_APP_DIR"] = base_dir
    os.environ.pop("VCS_HOTPATCH_DIR", None)

    wait_pid_raw = _parse_arg(args, "--wait-pid")
    if wait_pid_raw.isdigit():
        _wait_for_pid(int(wait_pid_raw))

    self_test_out = _parse_arg(args, "--boot-self-test")
    boot_info = _activate_hotpatch(base_dir, increment_guard=not bool(self_test_out))

    if self_test_out:
        return _run_self_test(self_test_out, base_dir, boot_info)

    import xuhuan_advisor

    xuhuan_advisor.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(bootstrap())
