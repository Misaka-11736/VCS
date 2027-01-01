# -*- coding: utf-8 -*-
"""One-click publisher for VCS OTA hot updates, manifest signing, and release notes."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from store import bump_version_base10  # noqa: E402
from updater import ALLOWED_HOTPATCH_FILES, RELEASE_PAGE_URL  # noqa: E402

DEFAULT_SIGN_DIR = os.path.join(os.path.expanduser("~"), ".vcs_sign")
DEFAULT_PRIVATE_KEY_PATH = os.path.join(DEFAULT_SIGN_DIR, "vcs_ota_private.pem")
DEFAULT_PUBLIC_KEY_PATH = os.path.join(DEFAULT_SIGN_DIR, "vcs_ota_public.pem")

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9\-\._~\+\/]{20,}"),
)
_USER_PATH_RE = re.compile(r"(?i)(?:[a-z]:\\users\\|/users/)[^\s\"'<>]{2,}")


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


def generate_signing_keypair(private_key_path: str = DEFAULT_PRIVATE_KEY_PATH) -> tuple[str, int, int]:
    """Generate an RSA-2048 keypair for offline OTA manifest signing.

    Refuses to overwrite an existing private key file.
    Returns (private_key_path, public_n, public_e).
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    priv_path = os.path.abspath(os.path.expanduser(private_key_path))
    if os.path.exists(priv_path):
        raise FileExistsError(
            f"Refusing to overwrite existing signing key: {priv_path}"
        )
    key_dir = os.path.dirname(priv_path)
    os.makedirs(key_dir, exist_ok=True)
    pub_path = os.path.join(key_dir, "vcs_ota_public.pem")

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_key = private_key.public_key()
    pub_pem = pub_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    pub_nums = pub_key.public_numbers()

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(priv_path, flags, 0o600)
    with os.fdopen(fd, "wb") as fp:
        fp.write(priv_pem)
    with open(pub_path, "wb") as fp:
        fp.write(pub_pem)
    return priv_path, pub_nums.n, pub_nums.e


def sign_manifest_dict(manifest: dict[str, Any], private_key_path: str = DEFAULT_PRIVATE_KEY_PATH) -> dict[str, Any]:
    """Sign a manifest dict using RSA-2048 PKCS#1 v1.5 SHA-256 and attach base64 signature."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    priv_path = os.path.abspath(os.path.expanduser(private_key_path))
    if not os.path.isfile(priv_path):
        raise FileNotFoundError(
            f"OTA private key not found: {priv_path} (run: python publish_update.py --keygen)"
        )
    with open(priv_path, "rb") as fp:
        private_key = serialization.load_pem_private_key(fp.read(), password=None)
    raw = _canonical_manifest_bytes(manifest)
    sig_bytes = private_key.sign(raw, padding.PKCS1v15(), hashes.SHA256())
    signed = {k: v for k, v in manifest.items() if not str(k).startswith("_")}
    signed["signature"] = base64.b64encode(sig_bytes).decode("ascii")
    return signed


def sign_manifest_file(
    manifest_path: str,
    private_key_path: str = DEFAULT_PRIVATE_KEY_PATH,
) -> dict[str, Any]:
    with open(manifest_path, "r", encoding="utf-8") as fp:
        manifest = json.load(fp)
    if not isinstance(manifest, dict):
        raise ValueError("update_manifest.json root must be a JSON object")
    signed = sign_manifest_dict(manifest, private_key_path=private_key_path)
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(signed, fp, ensure_ascii=False, indent=2)
    return signed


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
            ui["startup_banner"][0] = re.sub(
                r"VCS v\d+\.\d+\.\d+",
                f"VCS v{new_ver}",
                str(ui["startup_banner"][0]),
            )
        if isinstance(ui.get("tutorial_html"), str):
            ui["tutorial_html"] = re.sub(
                r"VCS v\d+\.\d+\.\d+",
                f"VCS v{new_ver}",
                ui["tutorial_html"],
            )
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
    s_txt = re.sub(
        r'^APP_VERSION\s*=\s*"\d+\.\d+\.\d+"',
        f'APP_VERSION = "{new_ver}"',
        s_txt,
        count=1,
        flags=re.MULTILINE,
    )
    s_txt = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", s_txt, count=1)
    _write_text(store_p, s_txt)

    adv_p = os.path.join(ROOT, "xuhuan_advisor.py")
    a_txt = _read_text(adv_p)
    a_txt = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", a_txt, count=1)
    a_txt = re.sub(
        r"vring\.vcs\.advisor\.\d+",
        f'vring.vcs.advisor.{new_ver.replace(".", "")}',
        a_txt,
        count=1,
    )
    _write_text(adv_p, a_txt)

    upd_p = os.path.join(ROOT, "updater.py")
    u_txt = _read_text(upd_p)
    u_txt = re.sub(r"VCS v\d+\.\d+\.\d+", f"VCS v{new_ver}", u_txt, count=1)
    _write_text(upd_p, u_txt)

    readme_p = os.path.join(ROOT, "README.md")
    if os.path.isfile(readme_p):
        r_txt = _read_text(readme_p)
        r_txt = re.sub(r"^# VCS v\d+\.\d+\.\d+", f"# VCS v{new_ver}", r_txt, count=1, flags=re.MULTILINE)
        _write_text(readme_p, r_txt)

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

        vinfo_p = os.path.join(ROOT, "version_info.txt")
        if os.path.isfile(vinfo_p):
            major, minor, patch = (int(x) for x in new_ver.split("."))
            v_txt = _read_text(vinfo_p)
            v_txt = re.sub(
                r"filevers=\(\d+,\s*\d+,\s*\d+,\s*\d+\)",
                f"filevers=({major}, {minor}, {patch}, 0)",
                v_txt,
                count=1,
            )
            v_txt = re.sub(
                r"prodvers=\(\d+,\s*\d+,\s*\d+,\s*\d+\)",
                f"prodvers=({major}, {minor}, {patch}, 0)",
                v_txt,
                count=1,
            )
            v_txt = re.sub(
                r"(StringStruct\(u'FileVersion',\s*u')\d+\.\d+\.\d+\.\d+('\))",
                rf"\g<1>{new_ver}.0\g<2>",
                v_txt,
                count=1,
            )
            v_txt = re.sub(
                r"(StringStruct\(u'ProductVersion',\s*u')\d+\.\d+\.\d+('\))",
                rf"\g<1>{new_ver}\g<2>",
                v_txt,
                count=1,
            )
            _write_text(vinfo_p, v_txt)

    meta_p = os.path.join(ROOT, "data", "collections", "00_meta.json")
    ssot_compiler = os.path.join(ROOT, "data", "compile_db.py")
    if os.path.isfile(meta_p):
        with open(meta_p, "r", encoding="utf-8") as fp:
            meta = json.load(fp)
        meta["version"] = new_ver
        ui = meta.setdefault("ui_config", {})
        if isinstance(ui.get("startup_banner"), list) and len(ui["startup_banner"]) == 2:
            ui["startup_banner"][0] = re.sub(
                r"VCS v\d+\.\d+\.\d+",
                f"VCS v{new_ver}",
                str(ui["startup_banner"][0]),
            )
        if isinstance(ui.get("tutorial_html"), str):
            ui["tutorial_html"] = re.sub(
                r"VCS v\d+\.\d+\.\d+",
                f"VCS v{new_ver}",
                ui["tutorial_html"],
            )
        _write_text(meta_p, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    if os.path.isfile(ssot_compiler):
        res = subprocess.run(
            [sys.executable, ssot_compiler, "--build"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            raise RuntimeError(f"SSOT build failed during version sync:\n{res.stdout}\n{res.stderr}")

    _sanitize_factory_gamedata(new_ver=new_ver)


def _scan_text_for_secrets(rel: str, text: str) -> None:
    for pat in _SECRET_PATTERNS:
        if pat.search(text):
            raise RuntimeError(f"Secret-like pattern detected in {rel}; aborting publish!")
    if _USER_PATH_RE.search(text):
        raise RuntimeError(f"Personal user home path detected in {rel}; aborting publish!")


def _verify_privacy_and_syntax() -> None:
    for rel in ALLOWED_HOTPATCH_FILES:
        full = os.path.join(ROOT, rel)
        if not os.path.isfile(full):
            raise FileNotFoundError(f"Missing hotpatch file: {rel}")
        _normalize_lf_file(full)
        if rel.endswith(".py"):
            py_compile.compile(full, doraise=True)
        _scan_text_for_secrets(rel, _read_text(full))
    boot_p = os.path.join(ROOT, "vcs_boot.py")
    _normalize_lf_file(boot_p)
    py_compile.compile(boot_p, doraise=True)
    _scan_text_for_secrets("vcs_boot.py", _read_text(boot_p))

    gd_p = os.path.join(ROOT, "gamedata.json")
    with open(gd_p, "r", encoding="utf-8") as fp:
        gd = json.load(fp)
    if gd.get("equipped_protocol_skills"):
        raise RuntimeError("Factory gamedata.json must have empty equipped_protocol_skills before publish!")
    if gd.get("owned_cards") is not None:
        raise RuntimeError("Factory gamedata.json must not contain owned_cards before publish!")
    if gd.get("auto_check_update") is not None:
        raise RuntimeError("Factory gamedata.json must not contain auto_check_update before publish!")
    for pname, pv in (gd.get("protocols") or {}).items():
        if not isinstance(pv, dict):
            continue
        if int(pv.get("level") or 0) > 0 or int(pv.get("user_level") or 0) > 0:
            raise RuntimeError(f"Factory gamedata.json contains non-zero user level for protocol: {pname}")
        if int(pv.get("stars") or 1) > 1 or int(pv.get("user_stars") or 1) > 1:
            raise RuntimeError(f"Factory gamedata.json contains non-default stars for protocol: {pname}")


def _check_hotpatch_compat() -> None:
    checker = Path(ROOT) / "tools" / "check_hotpatch_compat.py"
    if not checker.is_file():
        raise FileNotFoundError(f"Missing hotpatch compat checker: {checker}")
    res = subprocess.run(
        [sys.executable, str(checker)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"Hotpatch compatibility check failed:\n{res.stdout}\n{res.stderr}")
    print(res.stdout.strip())


def _check_exe_bump_needed(bump_exe: bool) -> None:
    if bump_exe:
        return
    try:
        last_tag = _run_git(["describe", "--tags", "--abbrev=0", "--match", "v*"])
    except RuntimeError:
        return
    if not last_tag:
        return
    changed = set(_run_git(["diff", "--name-only", f"{last_tag}..HEAD"]).splitlines())
    changed.update(_run_git(["diff", "--name-only"]).splitlines())
    exe_only_files = {"vcs_boot.py", "VCS.spec", "version_info.txt"}
    touched = sorted(exe_only_files & changed)
    if touched:
        raise RuntimeError(
            f"检测到整包相关文件已变更 {touched}，热更新无法覆盖这些文件；"
            "请重打 exe 并加上 --bump-exe 参数发布！"
        )


def _write_release_notes(
    ver: str,
    notes: str,
    min_exe: str,
    zip_sha256: str = "",
) -> str:
    out_p = os.path.join(ROOT, f"RELEASE_NOTES_v{ver}.md")
    lines = [
        f"# VCS v{ver}",
        "",
        "## 本次更新内容",
        "",
        notes.strip() or f"- VCS v{ver} 规则与体验优化",
        "",
        "## 安装与系统要求",
        "",
        "- **系统要求**：Windows 10 / 11（64 位）；不支持 Win7 / Win8。",
        "- **首次安装**：下载 `VCS_v" + ver + "_win64.zip` 解压到非系统盘或桌面普通文件夹（**勿放入 `Program Files`**），双击 `VCS.exe` 启动。",
        "- **游戏设置**：请将《虚环》设为 **无边框窗口 / 无边框全屏**。",
        "- **SmartScreen 提示**：本工具暂无代码签名证书；若首次启动提示“Windows 已保护你的电脑”，请点击 **更多信息 → 仍要运行**。",
        f"- **最低 exe 版本要求**：`v{min_exe}`（已安装同级或更高版本的老用户启动后会自动检查热更新）。",
        "- **隐私与安全**：纯本地视觉只读，零内存读取、零注入、零模拟点击；热更新清单采用 RSA-2048 离线签名校验。",
    ]
    if zip_sha256:
        lines.extend(["", f"- **整包 SHA-256**：`{zip_sha256.lower()}`"])
    lines.append("")
    _write_text(out_p, "\n".join(lines))
    return out_p


def generate_manifest(
    notes: str,
    min_exe: str | None = None,
    zip_url: str = "",
    zip_sha256: str = "",
    sign: bool = False,
    private_key_path: str = DEFAULT_PRIVATE_KEY_PATH,
) -> dict[str, Any]:
    _sanitize_factory_gamedata()
    ssot_col_dir = Path(ROOT) / "data" / "collections"
    ssot_compiler = Path(ROOT) / "data" / "compile_db.py"
    if ssot_col_dir.is_dir() and ssot_compiler.is_file():
        res = subprocess.run(
            [sys.executable, str(ssot_compiler), "--verify"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            raise RuntimeError(f"SSOT validation/compile failed:\n{res.stdout}\n{res.stderr}")
    _verify_privacy_and_syntax()
    _check_hotpatch_compat()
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

    if sign:
        manifest = sign_manifest_dict(manifest, private_key_path=private_key_path)

    out_p = os.path.join(ROOT, "update_manifest.json")
    with open(out_p, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(manifest, fp, ensure_ascii=False, indent=2)
    signed_tag = " [SIGNED]" if "signature" in manifest else " [UNSIGNED]"
    print(
        f"[OK] Generated update_manifest.json for v{ver} "
        f"(min_exe={exe_ver}, {len(files_meta)} files){signed_tag}"
    )
    return manifest


def _run_git(args: list[str]) -> str:
    res = subprocess.run(
        ["git"] + args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed:\n{res.stderr or res.stdout}")
    return (res.stdout or "").strip()


def _assert_no_private_staged() -> None:
    forbidden = (
        "config.json",
        "account_profile.json",
        "current_run.json",
        "ui_prefs.json",
        "last_scan_debug.json",
        "hotpatch/",
        "dist/",
        "build/",
        "release/",
        ".vcs_sign/",
    )
    staged = _run_git(["diff", "--cached", "--name-only"]).splitlines()
    for path in staged:
        norm = path.replace("\\", "/")
        if norm.endswith(".pem") or any(norm == bad or norm.startswith(bad) for bad in forbidden):
            raise RuntimeError(f"Refusing to commit private/build file: {path}")


def _snapshot_files(paths: list[str]) -> dict[str, bytes | None]:
    snap: dict[str, bytes | None] = {}
    for rel in paths:
        fp = os.path.join(ROOT, rel)
        if os.path.isdir(fp):
            continue
        if os.path.isfile(fp):
            with open(fp, "rb") as f:
                snap[rel] = f.read()
        else:
            snap[rel] = None
    return snap


def _restore_files(snap: dict[str, bytes | None]) -> None:
    for rel, content in snap.items():
        fp = os.path.join(ROOT, rel)
        if os.path.isdir(fp):
            continue
        if content is None:
            if os.path.exists(fp):
                os.unlink(fp)
        else:
            with open(fp, "wb") as f:
                f.write(content)


def _try_gh_release(ver: str, notes_path: str, zip_path: str = "") -> None:
    gh_bin = shutil.which("gh")
    if not gh_bin:
        print(f"[INFO] 未检测到 gh CLI，请手动将 {os.path.basename(notes_path)} 内容填入 GitHub Release v{ver}。")
        return
    tag = f"v{ver}"
    view = subprocess.run([gh_bin, "release", "view", tag], cwd=ROOT, capture_output=True)
    if view.returncode == 0:
        cmd = [gh_bin, "release", "edit", tag, "--title", f"VCS {tag}", "--notes-file", notes_path]
    else:
        cmd = [gh_bin, "release", "create", tag, "--title", f"VCS {tag}", "--notes-file", notes_path]
        if zip_path and os.path.isfile(zip_path):
            cmd.append(zip_path)
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode == 0:
        print(f"[OK] GitHub Release {tag} 已同步更新说明。")
    else:
        print(f"[WARN] gh release 更新失败（不影响 git push）: {(res.stderr or res.stdout).strip()}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish VCS OTA hot update to GitHub + CDN")
    parser.add_argument("--keygen", action="store_true", help="Generate RSA-2048 signing keypair in ~/.vcs_sign/ (never overwrites)")
    parser.add_argument("--sign", action="store_true", help="Sign update_manifest.json with RSA-2048 private key")
    parser.add_argument("--key-path", default=DEFAULT_PRIVATE_KEY_PATH, help="Private key PEM path (default: ~/.vcs_sign/vcs_ota_private.pem)")
    parser.add_argument("--gen-only", action="store_true", help="Only validate and write update_manifest.json")
    parser.add_argument("--version", default="", help="Explicit version X.Y.Z (overrides auto-bump)")
    parser.add_argument("--no-bump", action="store_true", help="Keep current APP_VERSION")
    parser.add_argument("--bump-exe", action="store_true", help="Also bump BUNDLED_EXE_VERSION/min_exe_version")
    parser.add_argument("--min-exe", default="", help="Override min_exe_version in manifest")
    parser.add_argument("--notes", default="", help="Short Chinese release notes shown to players")
    parser.add_argument("--zip-url", default="", help="Optional full zip URL for major updates")
    parser.add_argument("--zip-sha256", default="", help="Optional full zip SHA-256")
    parser.add_argument("--release-zip", default="", help="Optional local zip path to compute SHA-256 and attach to gh release")
    parser.add_argument("--allow-dirty", action="store_true", help="Allow running with uncommitted working tree changes")
    parser.add_argument("--skip-remote-check", action="store_true", help="Skip git ls-remote preflight check")
    parser.add_argument("--no-gh-release", action="store_true", help="Skip calling gh release create/edit")
    parser.add_argument("--interactive", action="store_true", help="Prompt interactively for release notes")
    args = parser.parse_args()

    if args.keygen:
        priv_path, pub_n, pub_e = generate_signing_keypair(args.key_path)
        print(f"[OK] Generated RSA-2048 signing keypair.")
        print(f"Private key path (BACKUP OFFLINE, NEVER COMMIT): {priv_path}")
        print(f"Public key exponent (e): {pub_e}")
        print(f"Public key modulus (n hex, {pub_n.bit_length()} bits):")
        print(f"0x{pub_n:x}")
        return 0

    if args.sign and not args.gen_only and not args.interactive and not args.version and not args.notes and not args.zip_url and not args.bump_exe and args.no_bump:
        signed = sign_manifest_file(os.path.join(ROOT, "update_manifest.json"), private_key_path=args.key_path)
        print(f"[OK] Signed update_manifest.json (v{signed.get('version', '')})")
        return 0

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

    zip_sha = args.zip_sha256.strip().lower()
    if args.release_zip and os.path.isfile(args.release_zip) and not zip_sha:
        zip_sha, _ = _sha256_and_size(args.release_zip)

    if args.gen_only:
        generate_manifest(
            notes=args.notes or "VCS 常规更新",
            min_exe=args.min_exe or None,
            zip_url=args.zip_url,
            zip_sha256=zip_sha,
            sign=args.sign,
            private_key_path=args.key_path,
        )
        return 0

    # Preflight checks before mutating any file
    if not args.allow_dirty:
        dirty = _run_git(["status", "--porcelain"])
        if dirty:
            raise RuntimeError(
                "工作区存在未提交改动，已中止发版（如确认继续请加 --allow-dirty）：\n" + dirty
            )
    if not args.skip_remote_check:
        _run_git(["ls-remote", "origin", "HEAD"])
    _check_exe_bump_needed(bump_exe=args.bump_exe)

    tracked = list(ALLOWED_HOTPATCH_FILES) + [
        "data",
        "vcs_boot.py",
        "publish_update.py",
        "update_manifest.json",
        "VCS.spec",
        "version_info.txt",
        "README.md",
        "CHANGELOG.md",
        "requirements.txt",
        "LICENSE",
        "app.ico",
        "build_icon.py",
        ".gitignore",
        ".gitattributes",
        "start_advisor.vbs",
        "一键发布更新.bat",
    ]

    cur_ver = _get_current_version()
    target_ver = args.version.strip() or (cur_ver if args.no_bump else bump_version_base10(cur_ver))
    if not re.fullmatch(r"\d+\.\d+\.\d+", target_ver):
        raise SystemExit(f"Invalid version format: {target_ver}")

    notes_text = args.notes or f"VCS v{target_ver} 规则与体验优化"
    snap_paths = list(dict.fromkeys(tracked + [f"RELEASE_NOTES_v{target_ver}.md"]))
    snapshot = _snapshot_files(snap_paths)
    prev_head = _run_git(["rev-parse", "HEAD"])
    committed = False
    tagged = False

    try:
        print(f"[1/4] Syncing version: {cur_ver} -> {target_ver}")
        _sync_versions(target_ver, bump_exe=args.bump_exe)

        print("[2/4] Verifying syntax/privacy/hotpatch compat and generating update_manifest.json...")
        min_exe = args.min_exe or (target_ver if args.bump_exe else _get_bundled_exe_version())
        generate_manifest(
            notes=notes_text,
            min_exe=min_exe,
            zip_url=args.zip_url,
            zip_sha256=zip_sha,
            sign=True,
            private_key_path=args.key_path,
        )
        notes_path = _write_release_notes(target_ver, notes_text, min_exe, zip_sha256=zip_sha)

        print("[3/4] Committing tracked release files...")
        existing = [p for p in tracked if os.path.exists(os.path.join(ROOT, p))]
        _run_git(["add"] + existing)
        _assert_no_private_staged()
        diff_check = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT)
        if diff_check.returncode != 0:
            _run_git(["commit", "-m", f"chore: release VCS v{target_ver} OTA update"])
            committed = True
        _run_git(["tag", "-f", "-a", f"v{target_ver}", "-m", f"VCS v{target_ver}"])
        tagged = True

        print(f"[4/4] Pushing main and tag v{target_ver} to origin...")
        _run_git(["push", "origin", "main"])
        _run_git(["push", "-f", "origin", f"refs/tags/v{target_ver}"])
        if not args.no_gh_release:
            _try_gh_release(target_ver, notes_path, zip_path=args.release_zip)
        print(f"[DONE] VCS v{target_ver} published! Release notes: {os.path.basename(notes_path)}")
        return 0
    except Exception:
        print("[ROLLBACK] 发版中途失败，正在恢复本地版本与文件状态...", file=sys.stderr)
        if tagged:
            subprocess.run(["git", "tag", "-d", f"v{target_ver}"], cwd=ROOT, capture_output=True)
        if committed:
            subprocess.run(["git", "reset", "--hard", prev_head], cwd=ROOT, capture_output=True)
        _restore_files(snapshot)
        raise


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"\n[ERROR] 发布失败: {exc}", file=sys.stderr)
        raise SystemExit(1)
