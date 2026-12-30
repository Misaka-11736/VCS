"""Check hotpatch compatibility of the 9 VCS runtime files against v1.1.5 exe.

Verifies:
1. All imports inside the 8 runtime .py files are present in tools/v115_packed_modules.json
   (or are one of the 8 runtime modules themselves).
2. No runtime .py file imports a local module outside the 8 allowed runtime modules
   (including relative imports).
3. PySide6 imports are restricted to packed submodules (QtCore/QtGui/QtWidgets).
4. gamedata.json stays compact single-line JSON with required top-level keys intact.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = Path(__file__).resolve().parent / "v115_packed_modules.json"

RUNTIME_PY_FILES = [
    "store.py",
    "ocr_engine.py",
    "vision_ocr.py",
    "corebox_solver.py",
    "schedule_solver.py",
    "solver.py",
    "xuhuan_advisor.py",
    "updater.py",
]
REQUIRED_GAMEDATA_KEYS = (
    "version",
    "protocols",
    "equipped_protocol_skills",
    "card_icons",
)
# Third-party packages whose internal pure-python submodules live in _internal or PYZ
PKG_PREFIX_ALLOW = {"PIL", "cv2", "numpy", "onnxruntime", "mss", "keyboard", "psutil", "shiboken6"}


def load_manifest(path: Path = MANIFEST_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _local_non_runtime_modules(root: Path, runtime_tops: set[str]) -> set[str]:
    found = set()
    for p in root.glob("*.py"):
        if p.stem not in runtime_tops:
            found.add(p.stem)
    return found


def check_imports(root: Path = ROOT, manifest: dict | None = None) -> list[str]:
    if manifest is None:
        manifest = load_manifest()
    allowed_mods = set(manifest["modules"])
    runtime_tops = set(manifest["runtime_modules"])
    pyside_subs = set(manifest.get("pyside6_submodules", ["QtCore", "QtGui", "QtWidgets"]))
    forbidden_locals = _local_non_runtime_modules(root, runtime_tops)

    errors: list[str] = []
    for rel in RUNTIME_PY_FILES:
        fp = root / rel
        if not fp.is_file():
            errors.append(f"[MISSING] Runtime file not found: {rel}")
            continue
        source = fp.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source, filename=rel)
        except SyntaxError as exc:
            errors.append(f"[SYNTAX] {rel}:{exc.lineno}: {exc.msg}")
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    _validate_module(rel, node.lineno, alias.name, allowed_mods, runtime_tops, pyside_subs, forbidden_locals, errors)
            elif isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    errors.append(f"[IMPORT] {rel}:{node.lineno}: relative import not allowed in hotpatch runtime")
                    continue
                mod = node.module or ""
                _validate_module(rel, node.lineno, mod, allowed_mods, runtime_tops, pyside_subs, forbidden_locals, errors)
                # Catch `from PySide6 import QtNetwork` style imports
                if mod == "PySide6":
                    for alias in node.names:
                        if alias.name != "*" and alias.name not in pyside_subs:
                            errors.append(f"[PYSIDE6] {rel}:{node.lineno}: PySide6.{alias.name} is not packed in v1.1.5 exe")
    return errors


def _validate_module(
    rel: str,
    lineno: int,
    mod: str,
    allowed_mods: set[str],
    runtime_tops: set[str],
    pyside_subs: set[str],
    forbidden_locals: set[str],
    errors: list[str],
) -> None:
    if not mod:
        return
    top = mod.split(".", 1)[0]
    if top in runtime_tops:
        return
    if top in forbidden_locals:
        errors.append(f"[LOCAL] {rel}:{lineno}: imports non-runtime local module '{mod}'")
        return
    if top == "PySide6":
        parts = mod.split(".")
        if len(parts) >= 2 and parts[1] not in pyside_subs:
            errors.append(f"[PYSIDE6] {rel}:{lineno}: '{mod}' is not packed in v1.1.5 exe (allowed: {sorted(pyside_subs)})")
        return
    if top in PKG_PREFIX_ALLOW:
        return
    if mod in allowed_mods:
        return
    # Allow importing a submodule only if the exact submodule is in allowed_mods
    if top in allowed_mods:
        # Special case: stdlib packages like urllib/http/concurrent/ctypes/xml have submodules listed explicitly
        errors.append(f"[SUBMOD] {rel}:{lineno}: submodule '{mod}' is not listed in v1.1.5 packed modules")
        return
    errors.append(f"[UNPACKED] {rel}:{lineno}: module '{mod}' is not packed in v1.1.5 exe")


def check_gamedata(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    gp = root / "gamedata.json"
    if not gp.is_file():
        return ["[MISSING] gamedata.json not found"]
    raw = gp.read_text(encoding="utf-8")
    stripped = raw.rstrip("\r\n")
    if "\n" in stripped or "\r" in stripped:
        errors.append("[GAMEDATA] gamedata.json must remain compact single-line JSON")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return [f"[GAMEDATA] invalid JSON: {exc}"]
    if not isinstance(data, dict):
        return ["[GAMEDATA] root JSON value must be an object"]
    for key in REQUIRED_GAMEDATA_KEYS:
        if key not in data:
            errors.append(f"[GAMEDATA] missing required top-level key '{key}'")
    if not isinstance(data.get("protocols"), dict):
        errors.append("[GAMEDATA] 'protocols' must be a dict")
    if not isinstance(data.get("equipped_protocol_skills"), list):
        errors.append("[GAMEDATA] 'equipped_protocol_skills' must be a list")
    if not isinstance(data.get("card_icons"), dict):
        errors.append("[GAMEDATA] 'card_icons' must be a dict")
    return errors


def main() -> int:
    manifest = load_manifest()
    errors = check_imports(ROOT, manifest)
    errors.extend(check_gamedata(ROOT))
    if errors:
        print(f"HOTPATCH COMPAT CHECK FAILED ({len(errors)} issue(s)):")
        for err in errors:
            print("  " + err)
        return 1
    print(
        f"HOTPATCH COMPAT CHECK OK: {len(RUNTIME_PY_FILES)} runtime .py files + gamedata.json "
        f"(allowed manifest: {len(manifest['modules'])} modules)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
