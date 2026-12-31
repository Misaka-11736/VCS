# -*- coding: utf-8 -*-
"""VCS v1.1.7 bootstrap entry point with RSA-2048 verified hotpatch loader."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import importlib.abc
import importlib.util
import json
import os
import re
import shutil
import sys
from typing import Any

BUNDLED_EXE_VERSION = "1.1.7"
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
_KEEP_IN_HOTPATCH = _ALLOWED_SET | {"update_manifest.json", ".boot_guard"}
_BOOT_GUARD_LIMIT = 2

# Single-instance mutex name (Windows)
SINGLE_INSTANCE_MUTEX_NAME = r"Local\VCS_VirtualCueSystem_SingleInstance"
_MUTEX_HANDLE: int = 0
_ERROR_ALREADY_EXISTS = 183

# RSA-2048 public key for offline OTA manifest signature verification (matches updater.py)
OTA_PUBLIC_KEY_E = 65537
OTA_PUBLIC_KEY_N = int(
    "d495c236fc1ffbcfb35ee74bb137f40f1e70d65c9271a42aa63c74a4b473f4d4"
    "50042e1a9e5dbff2c90aae7c4241b9b1aa2e238cdef1aa597f6d7075f57b8a7f"
    "d233df93922c01b6a8defa9f2a0875fcfe52743c9f87c27e20ac7d38b744332e"
    "0541b0d62e85dd2cda29e5e39c91da61a115083fa6421bc59f04683bd3b5c02e"
    "4fd157af42f49bed1e3f4c23b47f47e77f39ae7a45b23ae5f3dede9da93c223b"
    "cc2e2d58b271948f5d65e9c0c1c3ba2b267cbb69d31ccc35f1e726363ae84c36"
    "e17de630e424f4fdaa5d213f2ecf2b25ac69a9d2bea969ff834cc0a5f964ee4a"
    "58f02a4b3b80588640e73a26681f4494cb44015f89dff84a897ae3e948c296a3",
    16,
)
# DER-encoded DigestInfo prefix for SHA-256 (RFC 8017 Section 9.2)
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _canonical_manifest_bytes(manifest: dict[str, Any]) -> bytes:
    payload = {
        k: v
        for k, v in manifest.items()
        if k != "signature" and not str(k).startswith("_")
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def verify_manifest_signature(
    manifest: Any,
    pub_n: int = OTA_PUBLIC_KEY_N,
    pub_e: int = OTA_PUBLIC_KEY_E,
) -> bool:
    """Verify RSA-2048 PKCS#1 v1.5 SHA-256 manifest signature using pure stdlib."""
    if not isinstance(manifest, dict):
        return False
    sig_b64 = manifest.get("signature")
    if not isinstance(sig_b64, str) or not sig_b64.strip():
        return False
    try:
        sig = base64.b64decode(sig_b64.strip(), validate=True)
    except (ValueError, TypeError):
        return False
    key_bytes = (pub_n.bit_length() + 7) // 8
    if len(sig) != key_bytes or key_bytes < 3 + 8 + len(_SHA256_DIGEST_INFO) + 32:
        return False
    sig_int = int.from_bytes(sig, "big")
    if sig_int <= 0 or sig_int >= pub_n:
        return False
    em = pow(sig_int, pub_e, pub_n).to_bytes(key_bytes, "big")
    digest = hashlib.sha256(_canonical_manifest_bytes(manifest)).digest()
    digest_info = _SHA256_DIGEST_INFO + digest
    ps_len = key_bytes - len(digest_info) - 3
    expected = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + digest_info
    return hmac.compare_digest(em, expected)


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
    if pid <= 0 or pid == os.getpid() or os.name != "nt":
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
    except (OSError, AttributeError, ValueError):
        return


def _acquire_single_instance_mutex(name: str = SINGLE_INSTANCE_MUTEX_NAME) -> bool:
    """Acquire a Windows named mutex. Returns False if another instance holds it."""
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.GetLastError.argtypes = []
        kernel32.GetLastError.restype = ctypes.c_uint32
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True
        if kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = int(handle)
        return True
    except (OSError, AttributeError):
        return True


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _remove_dir_quiet(path: str) -> None:
    if os.path.islink(path):
        try:
            os.unlink(path)
        except OSError:
            return
        return
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def _is_within_dir(parent_real: str, child_path: str) -> bool:
    if os.path.islink(child_path):
        return False
    child_real = os.path.realpath(child_path)
    try:
        return os.path.commonpath([parent_real, child_real]) == parent_real
    except ValueError:
        return False


def _cleanup_unknown_entries(hp_dir: str) -> None:
    """Remove any unexpected files/directories/symlinks inside hotpatch/."""
    try:
        entries = os.listdir(hp_dir)
    except OSError:
        return
    for name in entries:
        if name in _KEEP_IN_HOTPATCH:
            continue
        full = os.path.join(hp_dir, name)
        try:
            if os.path.islink(full) or os.path.isfile(full):
                os.unlink(full)
            elif os.path.isdir(full):
                shutil.rmtree(full, ignore_errors=True)
        except OSError:
            continue


class _HotpatchFinder(importlib.abc.MetaPathFinder):
    """Strict allowlist finder loading verified VCS hotpatch modules first."""

    def __init__(self, hp_dir: str) -> None:
        self.hp_dir = os.path.realpath(hp_dir)

    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
        if fullname not in _ALLOWED_MOD_SET:
            return None
        candidate = os.path.join(self.hp_dir, f"{fullname}.py")
        if not os.path.isfile(candidate) or not _is_within_dir(self.hp_dir, candidate):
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
    if os.path.islink(hp_dir):
        _remove_dir_quiet(hp_dir)
        info["reason"] = "symlink_hotpatch_dir"
        info["purged"] = True
        return info
    if not os.path.isdir(hp_dir) or not os.path.isfile(manifest_path):
        return info
    real_hp = os.path.realpath(hp_dir)
    if not _is_within_dir(real_hp, manifest_path):
        _remove_dir_quiet(hp_dir)
        info["reason"] = "symlink_manifest"
        info["purged"] = True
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

    if not verify_manifest_signature(manifest):
        _remove_dir_quiet(hp_dir)
        info["reason"] = "bad_signature"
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
    if os.path.isfile(guard_path) and _is_within_dir(real_hp, guard_path):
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
        if not _is_within_dir(real_hp, target):
            _remove_dir_quiet(hp_dir)
            info["reason"] = f"symlink_or_escape:{rel}"
            info["purged"] = True
            return info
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

    _cleanup_unknown_entries(hp_dir)

    if increment_guard:
        try:
            with open(guard_path, "w", encoding="utf-8") as fp:
                fp.write(str(fails + 1))
        except OSError as exc:
            sys.stderr.write(f"[VCS] failed to update boot guard: {exc}\n")

    os.environ["VCS_HOTPATCH_DIR"] = real_hp
    sys.meta_path.insert(0, _HotpatchFinder(real_hp))
    # Do NOT add hp_dir to sys.path — _HotpatchFinder enforces the strict allowlist.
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
    if not self_test_out and not _acquire_single_instance_mutex():
        # Another VCS instance is already running; exit cleanly without touching .boot_guard.
        return 0

    boot_info = _activate_hotpatch(base_dir, increment_guard=not bool(self_test_out))

    if self_test_out:
        return _run_self_test(self_test_out, base_dir, boot_info)

    import xuhuan_advisor

    xuhuan_advisor.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(bootstrap())
