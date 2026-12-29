# -*- coding: utf-8 -*-
"""VCS v1.1.5 multi-source China-friendly OTA updater (pure stdlib)."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from typing import Any, Callable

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
_TAG_RE = re.compile(r"^v?(\d+\.\d+\.\d+)$")
_UA = f"VCS-Updater/{APP_VERSION}"


def bundled_exe_version() -> str:
    return os.environ.get("VCS_BUNDLED_VER", "").strip() or APP_VERSION


def clear_boot_guard(base_dir: str | None = None) -> None:
    root = base_dir or app_dir()
    guard = os.path.join(root, "hotpatch", ".boot_guard")
    if os.path.exists(guard):
        try:
            os.unlink(guard)
        except OSError:
            pass


def _ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def _http_get_bytes(url: str, timeout: float = 3.5) -> bytes:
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
        for chunk in iter(lambda: fp.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _is_valid_manifest(obj: Any) -> bool:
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
    return True


def _resolve_github_api_manifest(timeout: float) -> tuple[dict[str, Any] | None, str]:
    last_err = ""
    # Source A: Resolve exact main commit SHA -> immutable jsDelivr commit URL (zero tag cache lag)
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
    return {
        "ok": True,
        "has_update": has_update,
        "mode": mode if has_update else "none",
        "version": rem_ver,
        "min_exe_version": min_exe,
        "notes": str(manifest.get("notes") or "").strip(),
        "release_url": str(manifest.get("release_url") or RELEASE_PAGE_URL).strip(),
        "manifest": manifest,
        "error": "",
    }


def check_for_update(
    cur_ver: str | None = None,
    exe_ver: str | None = None,
    manual: bool = False,
    timeout: float = 3.5,
) -> dict[str, Any]:
    cur = cur_ver or APP_VERSION
    exe = exe_ver or bundled_exe_version()
    env_urls = os.environ.get("VCS_UPDATE_MANIFEST_URLS", "").strip()
    best: dict[str, Any] | None = None
    last_err = ""

    if env_urls:
        urls = [u.strip() for u in env_urls.split("|") if u.strip()]
        for url in urls:
            try:
                cand = _http_get_json(url, timeout=timeout)
                if _is_valid_manifest(cand):
                    if best is None or ver_tuple(cand["version"]) > ver_tuple(best["version"]):
                        best = cand
                    if ver_tuple(best["version"]) > ver_tuple(cur) or not manual:
                        break
            except Exception as exc:
                last_err = str(exc)
        return _build_check_result(best, cur, exe, last_err)

    ts = int(time.time())
    direct_urls = (
        f"https://gh-proxy.com/https://raw.githubusercontent.com/{REPO_SLUG}/main/update_manifest.json?t={ts}",
        f"https://raw.githubusercontent.com/{REPO_SLUG}/main/update_manifest.json?t={ts}",
    )
    for url in direct_urls:
        try:
            cand = _http_get_json(url, timeout=timeout)
            if _is_valid_manifest(cand):
                best = cand
                if ver_tuple(best["version"]) > ver_tuple(cur):
                    return _build_check_result(best, cur, exe)
                break
        except Exception as exc:
            last_err = str(exc)

    if best is None or manual:
        api_manifest, api_err = _resolve_github_api_manifest(timeout=timeout)
        if api_err:
            last_err = api_err
        if api_manifest is not None:
            if best is None or ver_tuple(api_manifest["version"]) > ver_tuple(best["version"]):
                best = api_manifest
            elif ver_tuple(api_manifest["version"]) == ver_tuple(best["version"]) and api_manifest.get("_commit_sha"):
                best["_commit_sha"] = api_manifest["_commit_sha"]

    return _build_check_result(best, cur, exe, last_err)


def _allowed_url(url: str) -> bool:
    low = url.lower()
    return (
        low.startswith("https://")
        or low.startswith("http://127.0.0.1:")
        or low.startswith("http://localhost:")
    )


def _file_candidate_urls(rel: str, version: str, meta: dict[str, Any], commit_sha: str = "") -> list[str]:
    urls: list[str] = []
    explicit_url = str(meta.get("url") or "").strip()
    if explicit_url and _allowed_url(explicit_url):
        urls.append(explicit_url)
    env_base = os.environ.get("VCS_UPDATE_FILE_BASE", "").strip().rstrip("/")
    if env_base and _allowed_url(env_base):
        urls.append(f"{env_base}/{rel}")
        return urls
    ts = int(time.time())
    if len(commit_sha) == 40 and re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        urls.append(f"https://cdn.jsdelivr.net/gh/{REPO_SLUG}@{commit_sha}/{rel}")
    urls.extend(
        [
            f"https://gh-proxy.com/https://raw.githubusercontent.com/{REPO_SLUG}/main/{rel}?t={ts}",
            f"https://gh-proxy.com/https://raw.githubusercontent.com/{REPO_SLUG}/v{version}/{rel}?t={ts}",
            f"https://raw.githubusercontent.com/{REPO_SLUG}/main/{rel}?t={ts}",
            f"https://raw.githubusercontent.com/{REPO_SLUG}/v{version}/{rel}",
            f"https://cdn.jsdelivr.net/gh/{REPO_SLUG}@v{version}/{rel}",
        ]
    )
    return urls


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
        if os.path.isfile(cand):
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
            os.replace(tmp, user_gd_path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def apply_hotpatch(
    manifest: dict[str, Any],
    base_dir: str | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    timeout: float = 8.0,
) -> tuple[bool, str]:
    if not _is_valid_manifest(manifest):
        return False, "更新清单格式或文件校验字段无效"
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

        staged_gd = os.path.join(staging, "gamedata.json")
        if os.path.isfile(staged_gd):
            _sync_user_gamedata(staged_gd, root)

        shutil.rmtree(backup, ignore_errors=True)
        had_old = os.path.isdir(target)
        dir_swapped = False
        try:
            if had_old:
                _replace_with_retry(target, backup)
            _replace_with_retry(staging, target)
            dir_swapped = True
        except (PermissionError, OSError):
            if had_old and os.path.isdir(backup) and not os.path.isdir(target):
                _replace_with_retry(backup, target)
        if not dir_swapped:
            os.makedirs(target, exist_ok=True)
            for rel in files:
                _replace_with_retry(os.path.join(staging, rel), os.path.join(target, rel))
            _replace_with_retry(manifest_out, os.path.join(target, "update_manifest.json"))
            keep_names = set(files.keys()) | {"update_manifest.json", ".boot_guard"}
            for name in os.listdir(target):
                if name not in keep_names and name.endswith(".py"):
                    try:
                        os.unlink(os.path.join(target, name))
                    except OSError:
                        pass
            shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)
        return True, version
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return False, str(exc)


def apply_full_zip_or_open(
    manifest: dict[str, Any],
    base_dir: str | None = None,
    timeout: float = 30.0,
) -> tuple[bool, str]:
    root = os.path.abspath(base_dir or app_dir())
    release_url = str(manifest.get("release_url") or RELEASE_PAGE_URL).strip()
    zip_url = str(manifest.get("zip_url") or "").strip()
    zip_sha = str(manifest.get("zip_sha256") or "").strip().lower()
    if zip_url and len(zip_sha) == 64 and _allowed_url(zip_url):
        pkg_path = os.path.join(root, "update_pkg.zip")
        candidates = [
            f"https://gh-proxy.com/{zip_url}" if zip_url.startswith("https://github.com/") else zip_url,
            zip_url,
        ]
        downloaded = False
        for url in candidates:
            try:
                blob = _http_get_bytes(url, timeout=timeout)
                if _sha256_bytes(blob) == zip_sha:
                    with open(pkg_path, "wb") as fp:
                        fp.write(blob)
                    downloaded = True
                    break
            except Exception:
                continue
        if downloaded:
            ps_script = os.path.join(tempfile.gettempdir(), f"vcs_apply_zip_{os.getpid()}.ps1")
            exe_path = os.path.join(root, "VCS.exe")
            body = (
                f"$pidToWait = {os.getpid()}\n"
                "try { Wait-Process -Id $pidToWait -Timeout 10 -ErrorAction SilentlyContinue } catch {}\n"
                f"$pkg = '{pkg_path.replace(chr(39), chr(39)*2)}'\n"
                f"$dst = '{root.replace(chr(39), chr(39)*2)}'\n"
                "$tmp = Join-Path $env:TEMP 'vcs_zip_unpack'\n"
                "if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }\n"
                "Expand-Archive -Path $pkg -DestinationPath $tmp -Force\n"
                "$src = if (Test-Path (Join-Path $tmp 'VCS')) { Join-Path $tmp 'VCS' } else { $tmp }\n"
                "Get-ChildItem -Path $src -Force | Where-Object { $_.Name -notin @('config.json','current_run.json','gamedata.json') } | "
                "ForEach-Object { Copy-Item -Path $_.FullName -Destination $dst -Recurse -Force }\n"
                "$hp = Join-Path $dst 'hotpatch'\n"
                "if (Test-Path $hp) { Remove-Item $hp -Recurse -Force }\n"
                "Remove-Item $pkg -Force -ErrorAction SilentlyContinue\n"
                "Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue\n"
                f"Start-Process -FilePath '{exe_path.replace(chr(39), chr(39)*2)}'\n"
            )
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
            except Exception:
                return False
        return False
    except Exception:
        return False
