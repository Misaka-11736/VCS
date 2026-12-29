# -*- coding: utf-8 -*-
"""One-click publisher for VCS OTA hot updates and update_manifest.json."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import py_compile
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from store import bump_version_base10  # noqa: E402
from updater import ALLOWED_HOTPATCH_FILES, RELEASE_PAGE_URL  # noqa: E402


def _sha256_and_size(path: str) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest().lower(), total


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fp:
        return fp.read()


def _write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        fp.write(text)


def _get_current_version() -> str:
    src = _read_text(os.path.join(ROOT, "store.py"))
    m = re.search(r'^APP_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', src, re.MULTILINE)
    if not m:
        raise RuntimeError("Could not locate APP_VERSION in store.py")
    return m.group(1)


def _get_bundled_exe_version() -> str:
    src = _read_text(os.path.join(ROOT, "vcs_boot.py"))
    m = re.search(r'^BUNDLED_EXE_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', src, re.MULTILINE)
    if not m:
        raise RuntimeError("Could not locate BUNDLED_EXE_VERSION in vcs_boot.py")
    return m.group(1)


def _normalize_lf_file(path: str) -> None:
    with open(path, "rb") as fp:
        raw = fp.read()
    if b"\r\n" in raw:
        with open(path, "wb") as fp:
            fp.write(raw.replace(b"\r\n", b"\n"))


def _sanitize_factory_gamedata(new_ver: str | None = None) -> None:
    gd_p = os.path.join(ROOT, "gamedata.json")
    with open(gd_p, "r", encoding="utf-8") as fp:
        gd = json.load(fp)
    if new_ver:
        gd["version"] = new_ver
        ui = gd.setdefault("ui_config", {})
        if isinstance(ui.get("startup_banner"), list) and len(ui["startup_banner"]) == 2:
            ui["startup_banner"][0] = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", str(ui["startup_banner"][0]))
        if isinstance(ui.get("tutorial_html"), str):
            ui["tutorial_html"] = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", ui["tutorial_html"])
    gd["equipped_protocol_skills"] = []
    gd.pop("owned_cards", None)
    gd.pop("auto_check_update", None)
    for pv in (gd.get("protocols") or {}).values():
        if isinstance(pv, dict):
            pv["level"] = 0
            pv["user_level"] = 0
            pv["stars"] = 1
            pv["user_stars"] = 1
    with open(gd_p, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(gd, fp, ensure_ascii=False, separators=(",", ":"))


def _sync_versions(new_ver: str, bump_exe: bool = False) -> None:
    store_p = os.path.join(ROOT, "store.py")
    s_txt = _read_text(store_p)
    s_txt = re.sub(r'^APP_VERSION\s*=\s*"\d+\.\d+\.\d+"', f'APP_VERSION = "{new_ver}"', s_txt, count=1, flags=re.MULTILINE)
    s_txt = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", s_txt, count=1)
    _write_text(store_p, s_txt)

    adv_p = os.path.join(ROOT, "xuhuan_advisor.py")
    a_txt = _read_text(adv_p)
    a_txt = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", a_txt, count=1)
    a_txt = re.sub(r'vring\.vcs\.advisor\.\d+', f'vring.vcs.advisor.{new_ver.replace(".", "")}', a_txt, count=1)
    _write_text(adv_p, a_txt)

    upd_p = os.path.join(ROOT, "updater.py")
    u_txt = _read_text(upd_p)
    u_txt = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", u_txt, count=1)
    _write_text(upd_p, u_txt)

    if bump_exe:
        boot_p = os.path.join(ROOT, "vcs_boot.py")
        b_txt = _read_text(boot_p)
        b_txt = re.sub(
            r'^BUNDLED_EXE_VERSION\s*=\s*"\d+\.\d+\.\d+"',
            f'BUNDLED_EXE_VERSION = "{new_ver}"',
            b_txt,
            count=1,
            flags=re.MULTILINE,
        )
        b_txt = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", b_txt, count=1)
        _write_text(boot_p, b_txt)

    _sanitize_factory_gamedata(new_ver=new_ver)


def _verify_privacy_and_syntax() -> None:
    for rel in ALLOWED_HOTPATCH_FILES:
        full = os.path.join(ROOT, rel)
        if not os.path.isfile(full):
            raise FileNotFoundError(f"Missing hotpatch file: {rel}")
        _normalize_lf_file(full)
        if rel.endswith(".py"):
            py_compile.compile(full, doraise=True)
    boot_p = os.path.join(ROOT, "vcs_boot.py")
    _normalize_lf_file(boot_p)
    py_compile.compile(boot_p, doraise=True)

    gd_p = os.path.join(ROOT, "gamedata.json")
    with open(gd_p, "r", encoding="utf-8") as fp:
        gd = json.load(fp)
    if gd.get("equipped_protocol_skills"):
        raise RuntimeError("Factory gamedata.json must have empty equipped_protocol_skills before publish!")
    for pname, pv in (gd.get("protocols") or {}).items():
        if isinstance(pv, dict) and int(pv.get("level") or 0) > 0:
            raise RuntimeError(f"Factory gamedata.json contains non-zero user level for protocol: {pname}")


def generate_manifest(notes: str, min_exe: str | None = None, zip_url: str = "", zip_sha256: str = "") -> dict[str, Any]:
    _sanitize_factory_gamedata()
    _verify_privacy_and_syntax()
    ver = _get_current_version()
    exe_ver = min_exe or _get_bundled_exe_version()
    files_meta: dict[str, dict[str, Any]] = {}
    for rel in ALLOWED_HOTPATCH_FILES:
        sha, sz = _sha256_and_size(os.path.join(ROOT, rel))
        files_meta[rel] = {"sha256": sha, "size": sz}

    now_cn = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    manifest: dict[str, Any] = {
        "version": ver,
        "min_exe_version": exe_ver,
        "released_at": now_cn,
        "notes": notes.strip() or f"VCS v{ver} 常规更新",
        "release_url": RELEASE_PAGE_URL,
        "files": files_meta,
    }
    if zip_url and zip_sha256:
        manifest["zip_url"] = zip_url.strip()
        manifest["zip_sha256"] = zip_sha256.strip().lower()

    out_p = os.path.join(ROOT, "update_manifest.json")
    with open(out_p, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(manifest, fp, ensure_ascii=False, indent=2)
    print(f"[OK] Generated update_manifest.json for v{ver} (min_exe={exe_ver}, {len(files_meta)} files)")
    return manifest


def _run_git(args: list[str]) -> str:
    res = subprocess.run(["git"] + args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{res.stderr or res.stdout}")
    return (res.stdout or "").strip()


def _assert_no_private_staged() -> None:
    forbidden = ("config.json", "current_run.json", "last_scan_debug.json", "hotpatch/", "dist/", "build/", "release/")
    staged = _run_git(["diff", "--cached", "--name-only"]).splitlines()
    for path in staged:
        norm = path.replace("\\", "/")
        if any(norm == bad or norm.startswith(bad) for bad in forbidden):
            raise RuntimeError(f"Refusing to commit private/build file: {path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish VCS OTA hot update to GitHub + CDN")
    parser.add_argument("--gen-only", action="store_true", help="Only validate and write update_manifest.json")
    parser.add_argument("--version", default="", help="Explicit version X.Y.Z (overrides auto-bump)")
    parser.add_argument("--no-bump", action="store_true", help="Keep current APP_VERSION")
    parser.add_argument("--bump-exe", action="store_true", help="Also bump BUNDLED_EXE_VERSION/min_exe_version")
    parser.add_argument("--min-exe", default="", help="Override min_exe_version in manifest")
    parser.add_argument("--notes", default="", help="Short Chinese release notes shown to players")
    parser.add_argument("--zip-url", default="", help="Optional full zip URL for major updates")
    parser.add_argument("--zip-sha256", default="", help="Optional full zip SHA-256")
    parser.add_argument("--interactive", action="store_true", help="Prompt interactively for release notes")
    args = parser.parse_args()

    if args.interactive:
        print("=" * 44)
        print("  VCS 一键发布热更新 (自动递增版本号并推送)")
        print("=" * 44)
        try:
            entered = input("请输入本次更新说明 (直接回车使用默认文案): ").strip()
        except EOFError:
            entered = ""
        if entered and not args.notes:
            args.notes = entered

    if args.gen_only:
        generate_manifest(
            notes=args.notes or "修复跨平台换行符 SHA-256 热更校验与一键发版脚本兼容性",
            min_exe=args.min_exe or None,
            zip_url=args.zip_url,
            zip_sha256=args.zip_sha256,
        )
        return 0

    cur_ver = _get_current_version()
    target_ver = args.version.strip() or (cur_ver if args.no_bump else bump_version_base10(cur_ver))
    if not re.fullmatch(r"\d+\.\d+\.\d+", target_ver):
        raise SystemExit(f"Invalid version format: {target_ver}")

    print(f"[1/4] Syncing version: {cur_ver} -> {target_ver}")
    _sync_versions(target_ver, bump_exe=args.bump_exe)

    print("[2/4] Verifying syntax/privacy and generating update_manifest.json...")
    min_exe = args.min_exe or (target_ver if args.bump_exe else _get_bundled_exe_version())
    generate_manifest(
        notes=args.notes or f"VCS v{target_ver} 规则与体验优化",
        min_exe=min_exe,
        zip_url=args.zip_url,
        zip_sha256=args.zip_sha256,
    )

    print("[3/4] Committing tracked release files...")
    tracked = list(ALLOWED_HOTPATCH_FILES) + [
        "vcs_boot.py",
        "publish_update.py",
        "update_manifest.json",
        "VCS.spec",
        "README.md",
        ".gitignore",
        ".gitattributes",
        "start_advisor.vbs",
        "一键发布更新.bat",
    ]
    existing = [p for p in tracked if os.path.exists(os.path.join(ROOT, p))]
    _run_git(["add"] + existing)
    _assert_no_private_staged()
    diff_check = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT)
    if diff_check.returncode != 0:
        _run_git(["commit", "-m", f"chore: release VCS v{target_ver} OTA update"])
    _run_git(["tag", "-f", "-a", f"v{target_ver}", "-m", f"VCS v{target_ver}"])

    print(f"[4/4] Pushing main and tag v{target_ver} to origin...")
    _run_git(["push", "origin", "main"])
    _run_git(["push", "-f", "origin", f"refs/tags/v{target_ver}"])
    print(f"[DONE] VCS v{target_ver} published! Players will receive the update automatically.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"\n[ERROR] 发布失败: {exc}", file=sys.stderr)
        raise SystemExit(1)
