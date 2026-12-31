# -*- coding: utf-8 -*-
"""VCS v1.1.8 multi-source China-friendly OTA updater (pure stdlib, RSA-2048 verified)."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Callable

import store as _store
from store import (
    APP_VERSION,
    app_dir,
    merge_user_gamedata,
    resource_path,
    save_gamedata,
    ver_tuple,
)

REPO_OWNER = "Misaka-11736"
REPO_NAME = "VCS"
REPO_SLUG = f"{REPO_OWNER}/{REPO_NAME}"
RELEASE_PAGE_URL = f"https://github.com/{REPO_SLUG}/releases/latest"
ALLOWED_HOTPATCH_FILES = (
    "store.py",
    "ocr_engine.py",
    "vision_ocr.py",
    "corebox_solver.py",
    "schedule_solver.py",
    "solver.py",
    "xuhuan_advisor.py",
    "updater.py",
    "gamedata.json",
)
_ALLOWED_SET = set(ALLOWED_HOTPATCH_FILES)
ALLOWED_HOSTS = frozenset({
    "raw.githubusercontent.com",
    "cdn.jsdelivr.net",
    "github.com",
    "gh-proxy.com",
})
_TAG_RE = re.compile(r"^v?(\d+\.\d+\.\d+)$")
_UA = f"VCS-Updater/{APP_VERSION}"
_STREAM_CHUNK = 65536
_LOCAL_FILE_LOCK = threading.RLock()

# RSA-2048 public key for offline OTA manifest signature verification (matches vcs_boot.py)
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


def _get_file_lock() -> threading.RLock:
    return getattr(_store, "FILE_LOCK", None) or getattr(_store, "_FILE_LOCK", None) or _LOCAL_FILE_LOCK


def _dev_override_allowed() -> bool:
    if not getattr(sys, "frozen", False):
        return True
    return os.environ.get("VCS_ALLOW_DEV_OVERRIDE", "").strip() == "1"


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


def bundled_exe_version() -> str:
    return os.environ.get("VCS_BUNDLED_VER", "").strip() or APP_VERSION


def clear_boot_guard(base_dir: str | None = None) -> None:
    root = base_dir or app_dir()
    guard = os.path.join(root, "hotpatch", ".boot_guard")
    if os.path.exists(guard):
        try:
            os.unlink(guard)
        except OSError:
            return


def _ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def _http_get_bytes(url: str, timeout: float = 3.5) -> bytes:
    if not _allowed_url(url):
        raise ValueError(f"Blocked disallowed update URL: {url}")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _UA,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    ctx = _ssl_context() if url.lower().startswith("https://") else None
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read()


def _http_get_json(url: str, timeout: float = 3.5) -> Any:
    raw = _http_get_bytes(url, timeout=timeout)
    return json.loads(raw.decode("utf-8"))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(_STREAM_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _download_file_stream(
    url: str,
    dst_path: str,
    expected_sha: str = "",
    progress_cb: Callable[[int, int], None] | None = None,
    timeout: float = 15.0,
) -> tuple[bool, str]:
    """Stream download into dst_path.part in 64KB chunks while computing SHA-256."""
    if not _allowed_url(url):
        return False, "disallowed_url"
    part_path = dst_path + ".part"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _UA,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    ctx = _ssl_context() if url.lower().startswith("https://") else None
    digest = hashlib.sha256()
    downloaded = 0
    try:
        os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            total_hdr = resp.headers.get("Content-Length") or "0"
            try:
                total = int(total_hdr)
            except ValueError:
                total = 0
            with open(part_path, "wb") as fp:
                while True:
                    chunk = resp.read(_STREAM_CHUNK)
                    if not chunk:
                        break
                    fp.write(chunk)
                    digest.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)
        actual_sha = digest.hexdigest().lower()
        if expected_sha and actual_sha != expected_sha.strip().lower():
            if os.path.exists(part_path):
                os.unlink(part_path)
            return False, f"sha_mismatch:{actual_sha}"
        _replace_with_retry(part_path, dst_path)
        return True, actual_sha
    except Exception as exc:
        if os.path.exists(part_path):
            try:
                os.unlink(part_path)
            except OSError as unlink_exc:
                return False, f"{exc} (cleanup failed: {unlink_exc})"
        return False, str(exc)


def _is_valid_manifest(obj: Any, verify_sig: bool = True) -> bool:
    if not isinstance(obj, dict):
        return False
    ver = str(obj.get("version") or "").strip()
    if not _TAG_RE.match(ver):
        return False
    files = obj.get("files")
    if not isinstance(files, dict) or not files:
        return False
    for rel, meta in files.items():
        if rel not in _ALLOWED_SET or not isinstance(meta, dict):
            return False
        sha = str(meta.get("sha256") or "").strip().lower()
        if len(sha) != 64 or not re.fullmatch(r"[0-9a-f]{64}", sha):
            return False
    if verify_sig and not verify_manifest_signature(obj):
        return False
    return True


def _resolve_github_api_manifest(timeout: float) -> tuple[dict[str, Any] | None, str]:
    last_err = ""
    # Source A: Exact main commit SHA -> immutable jsDelivr commit URL (zero tag cache lag)
    try:
        commit_info = _http_get_json(f"https://api.github.com/repos/{REPO_SLUG}/commits/main", timeout=timeout)
        commit_sha = str((commit_info or {}).get("sha") or "").strip().lower() if isinstance(commit_info, dict) else ""
        if len(commit_sha) == 40 and re.fullmatch(r"[0-9a-f]{40}", commit_sha):
            cand = _http_get_json(
                f"https://cdn.jsdelivr.net/gh/{REPO_SLUG}@{commit_sha}/update_manifest.json",
                timeout=timeout,
            )
            if _is_valid_manifest(cand):
                cand["_commit_sha"] = commit_sha
                return cand, ""
    except Exception as exc:
        last_err = str(exc)

    # Source B: GitHub REST contents API (0s cache lag, base64 decoded)
    try:
        item = _http_get_json(
            f"https://api.github.com/repos/{REPO_SLUG}/contents/update_manifest.json?ref=main",
            timeout=timeout,
        )
        b64_body = str(item.get("content") or "") if isinstance(item, dict) else ""
        if b64_body:
            cand = json.loads(base64.b64decode(b64_body).decode("utf-8"))
            if _is_valid_manifest(cand):
                return cand, ""
    except Exception as exc:
        last_err = str(exc)

    # Source C: jsDelivr main branch fallback
    try:
        cand = _http_get_json(
            f"https://cdn.jsdelivr.net/gh/{REPO_SLUG}@main/update_manifest.json",
            timeout=timeout,
        )
        if _is_valid_manifest(cand):
            return cand, ""
    except Exception as exc:
        last_err = str(exc)

    return None, last_err


def _build_check_result(
    manifest: dict[str, Any] | None,
    cur_ver: str,
    exe_ver: str,
    error: str = "",
) -> dict[str, Any]:
    if not manifest:
        return {
            "ok": False,
            "has_update": False,
            "mode": "none",
            "version": "",
            "min_exe_version": "",
            "notes": "",
            "release_url": RELEASE_PAGE_URL,
            "manifest": {},
            "error": error or "所有更新源均暂时不可达",
        }
    rem_ver = str(manifest.get("version") or "").strip()
    min_exe = str(manifest.get("min_exe_version") or "1.1.5").strip()
    has_update = ver_tuple(rem_ver) > ver_tuple(cur_ver)
    mode = "hotpatch" if ver_tuple(min_exe) <= ver_tuple(exe_ver) else "full_zip"
    rel_url = str(manifest.get("release_url") or RELEASE_PAGE_URL).strip()
    if not _allowed_url(rel_url):
        rel_url = RELEASE_PAGE_URL
    return {
        "ok": True,
        "has_update": has_update,
        "mode": mode if has_update else "none",
        "version": rem_ver,
        "min_exe_version": min_exe,
        "notes": str(manifest.get("notes") or "").strip(),
        "release_url": rel_url,
        "manifest": manifest,
        "error": "",
    }


def _pick_higher_manifest(best: dict[str, Any] | None, cand: dict[str, Any] | None) -> dict[str, Any] | None:
    if cand is None:
        return best
    if best is None:
        return cand
    if ver_tuple(cand["version"]) > ver_tuple(best["version"]):
        return cand
    if ver_tuple(cand["version"]) == ver_tuple(best["version"]):
        if cand.get("_commit_sha") and not best.get("_commit_sha"):
            best = dict(best)
            best["_commit_sha"] = cand["_commit_sha"]
    return best


def check_for_update(
    cur_ver: str | None = None,
    exe_ver: str | None = None,
    manual: bool = False,
    timeout: float = 3.5,
) -> dict[str, Any]:
    cur = cur_ver or APP_VERSION
    exe = exe_ver or bundled_exe_version()
    env_urls = os.environ.get("VCS_UPDATE_MANIFEST_URLS", "").strip() if _dev_override_allowed() else ""
    best: dict[str, Any] | None = None
    last_err = ""

    if env_urls:
        urls = [u.strip() for u in env_urls.split("|") if u.strip()]
        for url in urls:
            try:
                cand = _http_get_json(url, timeout=timeout)
                if _is_valid_manifest(cand):
                    best = _pick_higher_manifest(best, cand)
                    if ver_tuple(best["version"]) > ver_tuple(cur) or not manual:
                        break
            except Exception as exc:
                last_err = str(exc)
        return _build_check_result(best, cur, exe, last_err)

    # Race direct sources and GitHub API/jsDelivr in parallel threads so a stale proxy cache
    # never short-circuits or hides a newer release (R-03). Uses threading (always packed).
    ts = int(time.time())
    lock = threading.Lock()
    results: list[dict[str, Any]] = []
    errors: list[str] = []

    def _fetch_direct(url: str) -> None:
        try:
            cand = _http_get_json(url, timeout=timeout)
            if _is_valid_manifest(cand):
                with lock:
                    results.append(cand)
        except Exception as exc:
            with lock:
                errors.append(str(exc))

    def _fetch_api() -> None:
        cand, err = _resolve_github_api_manifest(timeout=timeout)
        with lock:
            if cand is not None:
                results.append(cand)
            elif err:
                errors.append(err)

    workers = [
        threading.Thread(
            target=_fetch_direct,
            args=(f"https://raw.githubusercontent.com/{REPO_SLUG}/main/update_manifest.json?t={ts}",),
            daemon=True,
        ),
        threading.Thread(target=_fetch_api, daemon=True),
        threading.Thread(
            target=_fetch_direct,
            args=(f"https://gh-proxy.com/https://raw.githubusercontent.com/{REPO_SLUG}/main/update_manifest.json?t={ts}",),
            daemon=True,
        ),
    ]
    for w in workers:
        w.start()
    deadline = time.monotonic() + max(timeout * 1.5, 4.0)
    for w in workers:
        remaining = max(0.0, deadline - time.monotonic())
        w.join(timeout=remaining)

    with lock:
        for cand in results:
            best = _pick_higher_manifest(best, cand)
        if errors:
            last_err = errors[-1]

    return _build_check_result(best, cur, exe, last_err)


def _allowed_url(url: str) -> bool:
    """Strictly allow only official VCS repository hosts/paths (or local dev override)."""
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""

    if scheme == "http":
        return _dev_override_allowed() and host in ("127.0.0.1", "localhost")
    if scheme != "https":
        return False

    slug_low = REPO_SLUG.lower()
    path_low = path.lower()
    if host == "raw.githubusercontent.com":
        return path_low.startswith(f"/{slug_low}/")
    if host == "cdn.jsdelivr.net":
        return path_low.startswith(f"/gh/{slug_low}@")
    if host == "github.com":
        return path_low.startswith(f"/{slug_low}/")
    if host == "api.github.com":
        return path_low.startswith(f"/repos/{slug_low}/")
    if host == "gh-proxy.com":
        return (
            path_low.startswith(f"/https://raw.githubusercontent.com/{slug_low}/")
            or path_low.startswith(f"/https://github.com/{slug_low}/")
        )
    return False


def _file_candidate_urls(rel: str, version: str, meta: dict[str, Any], commit_sha: str = "") -> list[str]:
    """Build verified download candidate URLs. Never trusts manifest meta['url'] (R-01)."""
    del meta  # Explicitly ignored to prevent arbitrary host hijacking.
    urls: list[str] = []
    if _dev_override_allowed():
        env_base = os.environ.get("VCS_UPDATE_FILE_BASE", "").strip().rstrip("/")
        if env_base and _allowed_url(env_base):
            urls.append(f"{env_base}/{rel}")
            return urls
    ts = int(time.time())
    if len(commit_sha) == 40 and re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        urls.append(f"https://cdn.jsdelivr.net/gh/{REPO_SLUG}@{commit_sha}/{rel}")
    urls.extend(
        [
            f"https://raw.githubusercontent.com/{REPO_SLUG}/main/{rel}?t={ts}",
            f"https://gh-proxy.com/https://raw.githubusercontent.com/{REPO_SLUG}/main/{rel}?t={ts}",
            f"https://gh-proxy.com/https://raw.githubusercontent.com/{REPO_SLUG}/v{version}/{rel}?t={ts}",
            f"https://raw.githubusercontent.com/{REPO_SLUG}/v{version}/{rel}",
            f"https://cdn.jsdelivr.net/gh/{REPO_SLUG}@v{version}/{rel}",
        ]
    )
    return [u for u in urls if _allowed_url(u)]


def _match_verified_bytes(data: bytes, rel: str, expected_sha: str) -> bytes | None:
    if _sha256_bytes(data) == expected_sha:
        return data
    if rel.endswith((".py", ".json")) and b"\r\n" in data:
        lf_data = data.replace(b"\r\n", b"\n")
        if _sha256_bytes(lf_data) == expected_sha:
            return lf_data
    return None


def _replace_with_retry(src: str, dst: str, retries: int = 4, delay: float = 0.05) -> None:
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except (PermissionError, OSError):
            if attempt == retries - 1:
                raise
            time.sleep(delay)


def _try_local_delta_copy(rel: str, expected_sha: str, root: str) -> bytes | None:
    candidates = [
        os.path.join(root, "hotpatch", rel),
        resource_path(rel),
    ]
    for cand in candidates:
        if os.path.isfile(cand) and not os.path.islink(cand):
            try:
                with open(cand, "rb") as fp:
                    raw = fp.read()
                verified = _match_verified_bytes(raw, rel, expected_sha)
                if verified is not None:
                    return verified
            except OSError:
                continue
    return None


def _sync_user_gamedata(staged_gd_path: str, root: str) -> None:
    if not os.path.isfile(staged_gd_path):
        return
    with _get_file_lock():
        with open(staged_gd_path, "r", encoding="utf-8") as fp:
            factory_db = json.load(fp)
        if not isinstance(factory_db, dict):
            return
        user_gd_path = os.path.join(root, "gamedata.json")
        if os.path.isfile(user_gd_path):
            try:
                with open(user_gd_path, "r", encoding="utf-8") as fp:
                    user_db = json.load(fp)
            except (OSError, json.JSONDecodeError):
                user_db = {}
        else:
            user_db = {}
        merged = merge_user_gamedata(factory_db, user_db if isinstance(user_db, dict) else {})
        if os.path.abspath(root) == os.path.abspath(app_dir()):
            save_gamedata(merged)
        else:
            fd, tmp = tempfile.mkstemp(prefix=".tmp_gd_", suffix=".json", dir=root)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fp:
                    json.dump(merged, fp, ensure_ascii=False, separators=(",", ":"))
                _replace_with_retry(tmp, user_gd_path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError as unlink_exc:
                        sys.stderr.write(f"[VCS-OTA] temp cleanup failed: {unlink_exc}\n")


def _cleanup_extra_hotpatch_entries(target: str, keep_names: set[str]) -> None:
    """Remove all non-whitelisted files, symlinks, or subdirectories inside hotpatch/."""
    try:
        names = os.listdir(target)
    except OSError:
        return
    for name in names:
        if name in keep_names:
            continue
        full = os.path.join(target, name)
        try:
            if os.path.islink(full) or os.path.isfile(full):
                os.unlink(full)
            elif os.path.isdir(full):
                shutil.rmtree(full, ignore_errors=True)
        except OSError:
            continue


def apply_hotpatch(
    manifest: dict[str, Any],
    base_dir: str | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    timeout: float = 8.0,
) -> tuple[bool, str]:
    if not _is_valid_manifest(manifest, verify_sig=True):
        return False, "更新清单签名无效或格式错误"
    root = os.path.abspath(base_dir or app_dir())
    version = str(manifest["version"]).strip()
    commit_sha = str(manifest.get("_commit_sha") or "").strip().lower()
    files: dict[str, dict[str, Any]] = manifest["files"]
    staging = os.path.join(root, "hotpatch_staging")
    target = os.path.join(root, "hotpatch")
    backup = os.path.join(root, "hotpatch_bak")

    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)
    total = len(files)
    try:
        for idx, (rel, meta) in enumerate(files.items(), 1):
            expected_sha = str(meta["sha256"]).strip().lower()
            if progress_cb:
                progress_cb(idx, total, rel)
            data = _try_local_delta_copy(rel, expected_sha, root)
            if data is None:
                last_err = ""
                for url in _file_candidate_urls(rel, version, meta, commit_sha=commit_sha):
                    try:
                        cand = _http_get_bytes(url, timeout=timeout)
                    except Exception as exc:
                        last_err = str(exc)
                        continue
                    verified = _match_verified_bytes(cand, rel, expected_sha)
                    if verified is not None:
                        data = verified
                        break
                    last_err = f"SHA-256 校验失败: {rel}"
                if data is None:
                    raise RuntimeError(last_err or f"下载失败: {rel}")
            out_file = os.path.join(staging, rel)
            with open(out_file, "wb") as fp:
                fp.write(data)

        clean_manifest = {k: v for k, v in manifest.items() if not str(k).startswith("_")}
        manifest_out = os.path.join(staging, "update_manifest.json")
        with open(manifest_out, "w", encoding="utf-8", newline="\n") as fp:
            json.dump(clean_manifest, fp, ensure_ascii=False, indent=2)

        shutil.rmtree(backup, ignore_errors=True)
        had_old = os.path.isdir(target)
        dir_swapped = False
        swap_err: Exception | None = None
        try:
            if had_old:
                _replace_with_retry(target, backup)
            _replace_with_retry(staging, target)
            dir_swapped = True
        except (PermissionError, OSError) as exc:
            swap_err = exc
            if had_old and os.path.isdir(backup) and not os.path.isdir(target):
                try:
                    _replace_with_retry(backup, target)
                except OSError as rb_exc:
                    swap_err = rb_exc
        if not dir_swapped:
            try:
                os.makedirs(target, exist_ok=True)
                for rel in files:
                    _replace_with_retry(os.path.join(staging, rel), os.path.join(target, rel))
                _replace_with_retry(manifest_out, os.path.join(target, "update_manifest.json"))
                keep_names = set(files.keys()) | {"update_manifest.json", ".boot_guard"}
                _cleanup_extra_hotpatch_entries(target, keep_names)
                shutil.rmtree(staging, ignore_errors=True)
            except (PermissionError, OSError) as fallback_exc:
                raise RuntimeError(f"替换热更新目录失败: {fallback_exc}") from swap_err

        shutil.rmtree(backup, ignore_errors=True)

        # Only sync root gamedata.json AFTER the hotpatch swap has succeeded (R-05).
        target_gd = os.path.join(target, "gamedata.json")
        if os.path.isfile(target_gd):
            _sync_user_gamedata(target_gd, root)
        return True, version
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return False, str(exc)


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _build_apply_zip_ps_script(
    pid_to_wait: int,
    pkg_path: str,
    dst_dir: str,
    exe_path: str,
    err_log_path: str | None = None,
    launch_exe: bool = True,
) -> str:
    """Build a PowerShell script using -LiteralPath, strict error handling, and self-cleanup."""
    log_path = err_log_path or os.path.join(dst_dir, "update_error.log")
    unpack_dir = os.path.join(tempfile.gettempdir(), f"vcs_zip_unpack_{pid_to_wait}")
    launch_block = (
        f"    Start-Process -FilePath {_ps_quote(exe_path)} -WorkingDirectory $dst\n"
        if launch_exe
        else ""
    )
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$pidToWait = {int(pid_to_wait)}\n"
        f"$pkg = {_ps_quote(pkg_path)}\n"
        f"$dst = {_ps_quote(dst_dir)}\n"
        f"$tmp = {_ps_quote(unpack_dir)}\n"
        f"$errLog = {_ps_quote(log_path)}\n"
        "$hp = Join-Path $dst 'hotpatch'\n"
        "try {\n"
        "    if ($pidToWait -gt 0) {\n"
        "        try { Wait-Process -Id $pidToWait -Timeout 20 -ErrorAction SilentlyContinue } catch {}\n"
        "    }\n"
        "    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }\n"
        "    Expand-Archive -LiteralPath $pkg -DestinationPath $tmp -Force\n"
        "    $inner = Join-Path $tmp 'VCS'\n"
        "    $src = if (Test-Path -LiteralPath $inner) { $inner } else { $tmp }\n"
        "    $items = Get-ChildItem -LiteralPath $src -Force | Where-Object { $_.Name -notin @('config.json','current_run.json','ui_prefs.json','gamedata.json') }\n"
        "    foreach ($item in $items) {\n"
        "        $copied = $false\n"
        "        $lastErr = $null\n"
        "        for ($i = 0; $i -lt 5; $i++) {\n"
        "            try {\n"
        "                Copy-Item -LiteralPath $item.FullName -Destination $dst -Recurse -Force\n"
        "                $copied = $true\n"
        "                break\n"
        "            } catch {\n"
        "                $lastErr = $_\n"
        "                Start-Sleep -Milliseconds 500\n"
        "            }\n"
        "        }\n"
        "        if (-not $copied) { throw $lastErr }\n"
        "    }\n"
        "    # Only clean hotpatch and zip AFTER extraction and all copies succeeded.\n"
        "    if (Test-Path -LiteralPath $hp) { Remove-Item -LiteralPath $hp -Recurse -Force }\n"
        "    if (Test-Path -LiteralPath $pkg) { Remove-Item -LiteralPath $pkg -Force }\n"
        "    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }\n"
        + launch_block
        + "} catch {\n"
        "    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'\n"
        "    $msg = \"[$ts] VCS full update failed: $($_.Exception.Message)`r`n\"\n"
        "    try { Add-Content -LiteralPath $errLog -Value $msg -Encoding UTF8 } catch {}\n"
        "    try {\n"
        "        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }\n"
        "    } catch {}\n"
        "    exit 1\n"
        "} finally {\n"
        "    if ($PSCommandPath -and (Test-Path -LiteralPath $PSCommandPath)) {\n"
        "        Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue\n"
        "    }\n"
        "}\n"
    )


def _zip_candidate_urls(zip_url: str) -> list[str]:
    clean = zip_url.strip()
    if not clean or not _allowed_url(clean):
        return []
    urls: list[str] = []
    if clean.startswith(f"https://github.com/{REPO_SLUG}/") or clean.startswith(
        f"https://raw.githubusercontent.com/{REPO_SLUG}/"
    ):
        urls.append(f"https://gh-proxy.com/{clean}")
    urls.append(clean)
    return [u for u in urls if _allowed_url(u)]


def apply_full_zip_or_open(
    manifest: dict[str, Any],
    base_dir: str | None = None,
    timeout: float = 15.0,
    progress_cb: Callable[[int, int], None] | None = None,
) -> tuple[bool, str]:
    root = os.path.abspath(base_dir or app_dir())
    release_url = str(manifest.get("release_url") or RELEASE_PAGE_URL).strip()
    if not _allowed_url(release_url):
        release_url = RELEASE_PAGE_URL
    zip_url = str(manifest.get("zip_url") or "").strip()
    zip_sha = str(manifest.get("zip_sha256") or "").strip().lower()
    if verify_manifest_signature(manifest) and zip_url and len(zip_sha) == 64 and _allowed_url(zip_url):
        pkg_path = os.path.join(root, "update_pkg.zip")
        downloaded = False
        for url in _zip_candidate_urls(zip_url):
            ok, _ = _download_file_stream(
                url,
                pkg_path,
                expected_sha=zip_sha,
                progress_cb=progress_cb,
                timeout=timeout,
            )
            if ok:
                downloaded = True
                break
        if downloaded:
            ps_script = os.path.join(tempfile.gettempdir(), f"vcs_apply_zip_{os.getpid()}.ps1")
            exe_path = os.path.join(root, "VCS.exe")
            body = _build_apply_zip_ps_script(os.getpid(), pkg_path, root, exe_path)
            with open(ps_script, "w", encoding="utf-8-sig") as fp:
                fp.write(body)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_script],
                creationflags=flags,
            )
            return True, "zip_launched"
    webbrowser.open(release_url)
    return False, release_url


def spawn_relaunch() -> bool:
    root = app_dir()
    frozen = bool(getattr(sys, "frozen", False))
    try:
        if frozen:
            cmd = [sys.executable, "--wait-pid", str(os.getpid())]
        else:
            cmd = [sys.executable, os.path.join(root, "vcs_boot.py"), "--wait-pid", str(os.getpid())]
        subprocess.Popen(cmd, cwd=root)
        return True
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", 0) == 740:
            try:
                if frozen:
                    params = f"--wait-pid {os.getpid()}"
                else:
                    params = f'"{os.path.join(root, "vcs_boot.py")}" --wait-pid {os.getpid()}'
                rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, root, 1)
                return int(rc) > 32
            except (OSError, AttributeError):
                return False
        return False
    except Exception:
        return False
