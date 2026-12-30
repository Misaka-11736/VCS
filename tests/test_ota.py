# -*- coding: utf-8 -*-
"""Unit tests for VCS OTA security, verification, hotpatch loader, and PowerShell updater."""
from __future__ import annotations

import hashlib
import http.server
import importlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import publish_update  # noqa: E402
import updater  # noqa: E402
import vcs_boot  # noqa: E402

try:
    import cryptography  # noqa: F401
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False


def _make_manifest(version: str = "1.1.6", files: dict[str, dict] | None = None, **extra) -> dict:
    m = {
        "version": version,
        "min_exe_version": "1.1.5",
        "released_at": "2026-12-30T12:00:00+08:00",
        "notes": "测试更新",
        "release_url": updater.RELEASE_PAGE_URL,
        "files": files or {"store.py": {"sha256": "0" * 64, "size": 1}},
    }
    m.update(extra)
    return m


class TestOTASignatureAndKeys(unittest.TestCase):
    def test_inline_public_keys_match_exactly(self) -> None:
        self.assertEqual(updater.OTA_PUBLIC_KEY_N, vcs_boot.OTA_PUBLIC_KEY_N)
        self.assertEqual(updater.OTA_PUBLIC_KEY_E, vcs_boot.OTA_PUBLIC_KEY_E)
        self.assertEqual(updater.OTA_PUBLIC_KEY_N.bit_length(), 2048)

    @unittest.skipUnless(HAS_CRYPTO, "cryptography not installed")
    def test_sign_and_verify_with_ephemeral_keypair(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            key_path = os.path.join(td, "priv.pem")
            priv_p, pub_n, pub_e = publish_update.generate_signing_keypair(key_path)
            self.assertTrue(os.path.isfile(priv_p))
            # Keygen must refuse to overwrite existing key
            with self.assertRaises(FileExistsError):
                publish_update.generate_signing_keypair(key_path)

            manifest = _make_manifest()
            signed = publish_update.sign_manifest_dict(manifest, private_key_path=priv_p)
            self.assertIn("signature", signed)
            self.assertTrue(updater.verify_manifest_signature(signed, pub_n=pub_n, pub_e=pub_e))
            self.assertTrue(vcs_boot.verify_manifest_signature(signed, pub_n=pub_n, pub_e=pub_e))

            # Tampered field must fail verification
            tampered = dict(signed)
            tampered["notes"] = "evil tamper"
            self.assertFalse(updater.verify_manifest_signature(tampered, pub_n=pub_n, pub_e=pub_e))
            self.assertFalse(vcs_boot.verify_manifest_signature(tampered, pub_n=pub_n, pub_e=pub_e))

            # Tampered sha256 must fail verification
            tampered_sha = json.loads(json.dumps(signed))
            tampered_sha["files"]["store.py"]["sha256"] = "f" * 64
            self.assertFalse(updater.verify_manifest_signature(tampered_sha, pub_n=pub_n, pub_e=pub_e))

            # Missing signature must fail verification
            unsigned = dict(manifest)
            self.assertFalse(updater.verify_manifest_signature(unsigned, pub_n=pub_n, pub_e=pub_e))
            self.assertFalse(vcs_boot.verify_manifest_signature(unsigned, pub_n=pub_n, pub_e=pub_e))

    @unittest.skipUnless(
        HAS_CRYPTO and os.path.isfile(publish_update.DEFAULT_PRIVATE_KEY_PATH),
        "local signing key or cryptography not available",
    )
    def test_local_signing_key_matches_inlined_public_key(self) -> None:
        manifest = _make_manifest(notes="inlined key cross-check")
        signed = publish_update.sign_manifest_dict(manifest, private_key_path=publish_update.DEFAULT_PRIVATE_KEY_PATH)
        self.assertTrue(updater.verify_manifest_signature(signed))
        self.assertTrue(vcs_boot.verify_manifest_signature(signed))
        self.assertTrue(updater._is_valid_manifest(signed))

        # Same-origin forged manifest without valid signature must be rejected
        forged = _make_manifest(version="9.9.9")
        self.assertFalse(updater._is_valid_manifest(forged))


class TestOTAUrlWhitelistAndEnvGuards(unittest.TestCase):
    def test_meta_url_is_ignored(self) -> None:
        urls = updater._file_candidate_urls(
            "store.py",
            "1.1.6",
            {"url": "https://evil.example/payload.py", "sha256": "0" * 64},
            commit_sha="a" * 40,
        )
        self.assertTrue(urls)
        for u in urls:
            self.assertNotIn("evil.example", u)
            self.assertTrue(updater._allowed_url(u), f"Unexpected disallowed URL: {u}")

    def test_allowed_url_whitelist(self) -> None:
        good = [
            "https://raw.githubusercontent.com/Misaka-11736/VCS/main/store.py",
            "https://cdn.jsdelivr.net/gh/Misaka-11736/VCS@v1.1.6/store.py",
            "https://github.com/Misaka-11736/VCS/releases/download/v1.1.6/VCS_v1.1.6_win64.zip",
            "https://gh-proxy.com/https://raw.githubusercontent.com/Misaka-11736/VCS/main/store.py",
            "https://gh-proxy.com/https://github.com/Misaka-11736/VCS/releases/download/v1.1.6/pkg.zip",
        ]
        bad = [
            "https://evil.example/payload.py",
            "https://raw.githubusercontent.com/OtherUser/VCS/main/store.py",
            "https://cdn.jsdelivr.net/gh/OtherUser/VCS@main/store.py",
            "https://gh-proxy.com/https://evil.example/store.py",
            "http://raw.githubusercontent.com/Misaka-11736/VCS/main/store.py",
            "file:///C:/Windows/System32/cmd.exe",
        ]
        for u in good:
            self.assertTrue(updater._allowed_url(u), f"Should allow: {u}")
        for u in bad:
            self.assertFalse(updater._allowed_url(u), f"Should block: {u}")

    def test_env_override_disabled_when_frozen_without_flag(self) -> None:
        with mock.patch.object(sys, "frozen", True, create=True):
            with mock.patch.dict(os.environ, {"VCS_ALLOW_DEV_OVERRIDE": "", "VCS_UPDATE_FILE_BASE": "http://127.0.0.1:9999"}):
                self.assertFalse(updater._dev_override_allowed())
                self.assertFalse(updater._allowed_url("http://127.0.0.1:9999/store.py"))
                urls = updater._file_candidate_urls("store.py", "1.1.6", {})
                self.assertTrue(all("127.0.0.1" not in u for u in urls))
            with mock.patch.dict(os.environ, {"VCS_ALLOW_DEV_OVERRIDE": "1", "VCS_UPDATE_FILE_BASE": "http://127.0.0.1:9999"}):
                self.assertTrue(updater._dev_override_allowed())
                self.assertTrue(updater._allowed_url("http://127.0.0.1:9999/store.py"))


class TestStaleCacheAndSwapIntegrity(unittest.TestCase):
    def test_check_for_update_races_past_stale_proxy_cache(self) -> None:
        stale = _make_manifest(version="1.1.5", signature="stale")
        newer = _make_manifest(version="1.1.6", signature="newer")

        def fake_get(url: str, timeout: float = 3.5):
            if "gh-proxy.com" in url:
                return stale
            if "api.github.com/repos/" in url and "/commits/main" in url:
                return {"sha": "a" * 40}
            if "cdn.jsdelivr.net" in url:
                return newer
            raise RuntimeError("unreachable")

        with mock.patch.object(updater, "_http_get_json", side_effect=fake_get), \
             mock.patch.object(updater, "verify_manifest_signature", return_value=True), \
             mock.patch.dict(os.environ, {"VCS_UPDATE_MANIFEST_URLS": ""}):
            res = updater.check_for_update(cur_ver="1.1.5", exe_ver="1.1.5", manual=False, timeout=2.0)
            self.assertTrue(res["ok"])
            self.assertTrue(res["has_update"])
            self.assertEqual(res["version"], "1.1.6")

    def test_swap_failure_does_not_modify_root_gamedata(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root_gd = os.path.join(td, "gamedata.json")
            with open(root_gd, "w", encoding="utf-8") as fp:
                json.dump({"version": "1.1.5", "equipped_protocol_skills": [], "protocols": {}, "card_icons": {}}, fp)

            payload = json.dumps(
                {"version": "1.1.6", "equipped_protocol_skills": [], "protocols": {}, "card_icons": {}},
                separators=(",", ":"),
            ).encode("utf-8")
            sha = hashlib.sha256(payload).hexdigest()
            manifest = _make_manifest(
                version="1.1.6",
                files={"gamedata.json": {"sha256": sha, "size": len(payload)}},
                signature="mocked",
            )
            with mock.patch.object(updater, "verify_manifest_signature", return_value=True), \
                 mock.patch.object(updater, "_http_get_bytes", return_value=payload), \
                 mock.patch.object(updater, "_replace_with_retry", side_effect=PermissionError("locked")):
                ok, err = updater.apply_hotpatch(manifest, base_dir=td)
                self.assertFalse(ok)
                self.assertIn("locked", err)

            with open(root_gd, "r", encoding="utf-8") as fp:
                after = json.load(fp)
            self.assertEqual(after["version"], "1.1.5")

    def test_cleanup_extra_hotpatch_entries_removes_non_py_files_and_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for name in ("store.py", "update_manifest.json", ".boot_guard", "evil.py", "evil.pyd", "evil.dll", "evil.pth"):
                Path(td, name).write_text("x", encoding="utf-8")
            sub = Path(td, "sub_pkg")
            sub.mkdir()
            (sub / "__init__.py").write_text("", encoding="utf-8")

            keep = {"store.py", "update_manifest.json", ".boot_guard"}
            updater._cleanup_extra_hotpatch_entries(td, keep)
            remaining = set(os.listdir(td))
            self.assertEqual(remaining, keep)


class TestVcsBootLoaderSecurity(unittest.TestCase):
    @unittest.skipUnless(HAS_CRYPTO, "cryptography not installed")
    def test_unsigned_or_tampered_manifest_rejected_and_purged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td, "hotpatch")
            hp.mkdir()
            payload = b"X = 1\n"
            (hp / "store.py").write_bytes(payload)
            unsigned = _make_manifest(
                version="1.1.6",
                files={"store.py": {"sha256": hashlib.sha256(payload).hexdigest()}},
            )
            (hp / "update_manifest.json").write_text(json.dumps(unsigned), encoding="utf-8")

            info = vcs_boot._activate_hotpatch(td, increment_guard=True)
            self.assertFalse(info["active"])
            self.assertEqual(info["reason"], "bad_signature")
            self.assertTrue(info["purged"])
            self.assertFalse(hp.exists())

    def test_evil_unlisted_module_cannot_be_imported_and_is_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td, "hotpatch")
            hp.mkdir()
            payload = b"X = 1\n"
            (hp / "store.py").write_bytes(payload)
            evil = hp / "evil_unlisted_vcs_test.py"
            evil.write_text("MARKER = 'boom'\n", encoding="utf-8")
            hp_ver = f"{vcs_boot._ver_tuple(vcs_boot.BUNDLED_EXE_VERSION)[0]}.{vcs_boot._ver_tuple(vcs_boot.BUNDLED_EXE_VERSION)[1]}.{vcs_boot._ver_tuple(vcs_boot.BUNDLED_EXE_VERSION)[2] + 1}"
            manifest = _make_manifest(
                version=hp_ver,
                files={"store.py": {"sha256": hashlib.sha256(payload).hexdigest()}},
                signature="mocked",
            )
            (hp / "update_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            orig_meta = list(sys.meta_path)
            orig_path = list(sys.path)
            orig_env = os.environ.get("VCS_HOTPATCH_DIR")
            try:
                with mock.patch.object(vcs_boot, "verify_manifest_signature", return_value=True):
                    info = vcs_boot._activate_hotpatch(td, increment_guard=True)
                self.assertTrue(info["active"])
                self.assertNotIn(str(hp), sys.path)
                self.assertNotIn(os.path.realpath(str(hp)), sys.path)
                self.assertFalse(evil.exists())
                with self.assertRaises(ModuleNotFoundError):
                    importlib.import_module("evil_unlisted_vcs_test")
            finally:
                sys.meta_path[:] = orig_meta
                sys.path[:] = orig_path
                sys.modules.pop("evil_unlisted_vcs_test", None)
                if orig_env is None:
                    os.environ.pop("VCS_HOTPATCH_DIR", None)
                else:
                    os.environ["VCS_HOTPATCH_DIR"] = orig_env

    @unittest.skipUnless(os.name == "nt", "Windows mutex test")
    def test_single_instance_mutex_blocks_second_acquire(self) -> None:
        import ctypes

        name = f"Local\\VCS_Test_Mutex_{os.getpid()}"
        k32 = ctypes.windll.kernel32
        orig_handle = vcs_boot._MUTEX_HANDLE
        try:
            self.assertTrue(vcs_boot._acquire_single_instance_mutex(name))
            first_h = vcs_boot._MUTEX_HANDLE
            self.assertFalse(vcs_boot._acquire_single_instance_mutex(name))
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle(ctypes.c_void_p(first_h))
        finally:
            vcs_boot._MUTEX_HANDLE = orig_handle


class TestStreamDownloadAndPowerShellScript(unittest.TestCase):
    def test_stream_download_chunks_sha_and_cleanup(self) -> None:
        data = (b"0123456789ABCDEF" * 8192)  # 128 KB (> 2 chunks)
        good_sha = hashlib.sha256(data).hexdigest()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format, *args):  # noqa: A002
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                url = f"http://127.0.0.1:{port}/pkg.zip"
                dst = os.path.join(td, "pkg.zip")
                progress = []
                ok, sha = updater._download_file_stream(
                    url,
                    dst,
                    expected_sha=good_sha,
                    progress_cb=lambda cur, tot: progress.append((cur, tot)),
                )
                self.assertTrue(ok)
                self.assertEqual(sha, good_sha)
                self.assertTrue(progress)
                self.assertEqual(progress[-1], (len(data), len(data)))
                self.assertFalse(os.path.exists(dst + ".part"))

                # Wrong SHA must remove .part and fail
                dst2 = os.path.join(td, "bad.zip")
                ok2, err2 = updater._download_file_stream(url, dst2, expected_sha="f" * 64)
                self.assertFalse(ok2)
                self.assertIn("sha_mismatch", err2)
                self.assertFalse(os.path.exists(dst2))
                self.assertFalse(os.path.exists(dst2 + ".part"))
        finally:
            srv.shutdown()
            srv.server_close()

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell test")
    def test_powershell_update_script_special_chars_and_failure_keeps_hotpatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "测试 [虚环]'s 应用" / "VCS"
            hp = dst / "hotpatch"
            hp.mkdir(parents=True)
            (hp / "marker.txt").write_text("keep-me", encoding="utf-8")
            (dst / "config.json").write_text('{"keep":true}', encoding="utf-8")
            (dst / "ui_prefs.json").write_text('{"x":1}', encoding="utf-8")
            (dst / "gamedata.json").write_text('{"v":"user"}', encoding="utf-8")
            (dst / "old.txt").write_text("old", encoding="utf-8")

            # 1) Failure path: invalid zip must log update_error.log, NOT delete hotpatch/, and delete script
            bad_zip = dst / "update_pkg.zip"
            bad_zip.write_bytes(b"not a zip")
            err_log = dst / "update_error.log"
            ps_fail = Path(td) / "vcs_test_fail.ps1"
            ps_fail.write_text(
                updater._build_apply_zip_ps_script(
                    pid_to_wait=0,
                    pkg_path=str(bad_zip),
                    dst_dir=str(dst),
                    exe_path=str(dst / "VCS.exe"),
                    err_log_path=str(err_log),
                    launch_exe=False,
                ),
                encoding="utf-8-sig",
            )
            def _fmt_ps_diag(label: str, res: subprocess.CompletedProcess[str]) -> str:
                el = err_log.read_text(encoding="utf-8-sig", errors="replace") if err_log.is_file() else "<missing>"
                return (
                    f"{label}: rc={res.returncode}\n"
                    f"stdout={res.stdout!r}\n"
                    f"stderr={res.stderr!r}\n"
                    f"err_log={el!r}"
                )

            ps_env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
            # GitHub Actions runs steps under pwsh (PS 7), whose PSModulePath leaks PS 7's
            # Microsoft.PowerShell.Archive into powershell.exe 5.1 (causing 3-arg ExtractToDirectory error).
            # Dropping PSModulePath lets powershell.exe 5.1 build its own clean default module path.
            res_fail = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_fail)],
                capture_output=True,
                text=True,
                errors="replace",
                env=ps_env,
            )
            self.assertNotEqual(res_fail.returncode, 0, _fmt_ps_diag("ps_fail", res_fail))
            self.assertTrue((hp / "marker.txt").is_file(), "hotpatch must NOT be deleted on failure")
            self.assertTrue(err_log.is_file(), "update_error.log must be written on failure")
            self.assertFalse(ps_fail.exists(), "temp PS script must self-delete in finally")

            # 2) Success path: valid zip must update files, preserve user files, delete hotpatch & zip & script
            good_zip = dst / "update_pkg.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("VCS/new_file.txt", "hello-v116")
                zf.writestr("VCS/config.json", '{"overwrite":true}')
                zf.writestr("VCS/ui_prefs.json", '{"overwrite":true}')
                zf.writestr("VCS/gamedata.json", '{"v":"factory"}')
            ps_ok = Path(td) / "vcs_test_ok.ps1"
            ps_ok.write_text(
                updater._build_apply_zip_ps_script(
                    pid_to_wait=0,
                    pkg_path=str(good_zip),
                    dst_dir=str(dst),
                    exe_path=str(dst / "VCS.exe"),
                    err_log_path=str(err_log),
                    launch_exe=False,
                ),
                encoding="utf-8-sig",
            )
            res_ok = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_ok)],
                capture_output=True,
                text=True,
                errors="replace",
                env=ps_env,
            )
            self.assertEqual(res_ok.returncode, 0, _fmt_ps_diag("ps_ok", res_ok))
            self.assertEqual((dst / "new_file.txt").read_text(encoding="utf-8"), "hello-v116")
            self.assertEqual((dst / "config.json").read_text(encoding="utf-8"), '{"keep":true}')
            self.assertEqual((dst / "ui_prefs.json").read_text(encoding="utf-8"), '{"x":1}')
            self.assertEqual((dst / "gamedata.json").read_text(encoding="utf-8"), '{"v":"user"}')
            self.assertFalse(hp.exists(), "hotpatch should be cleared after full zip upgrade succeeds")
            self.assertFalse(good_zip.exists(), "update_pkg.zip should be removed after success")
            self.assertFalse(ps_ok.exists(), "temp PS script must self-delete in finally")


class TestPublishSafetyAndCompat(unittest.TestCase):
    def test_secret_scanner_detects_secrets_and_user_paths(self) -> None:
        with self.assertRaises(RuntimeError):
            publish_update._scan_text_for_secrets("x.py", 'TOKEN = "ghp_' + 'a' * 24 + '"')
        with self.assertRaises(RuntimeError):
            publish_update._scan_text_for_secrets("x.py", r'p = "C:\Users\alice\secret.txt"')
        # Clean text passes
        publish_update._scan_text_for_secrets("x.py", "print('hello vcs')")

    def test_hotpatch_compat_checker_passes(self) -> None:
        checker = ROOT / "tools" / "check_hotpatch_compat.py"
        res = subprocess.run([sys.executable, str(checker)], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
