# -*- coding: utf-8 -*-
"""VCS v1.0.1 offline video/screenshot batch wiki ingester (PP-OCRv5 + Upsert)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import solver
import store
import vision_ocr

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm"}


def _thumb(img: Image.Image) -> bytes:
    return img.convert("L").resize((64, 36)).tobytes()


def _diff(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / (max(1, len(a)) * 255.0)


def _extract_video_frames(video_path: Path, fps: float, out_dir: Path) -> list[Path]:
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-vf", f"fps={fps}",
        str(out_dir / "frame_%05d.png"),
    ]
    subprocess.run(cmd, check=True)
    return sorted(out_dir.glob("frame_*.png"))


def _collect_inputs(target: Path, fps: float, tmp_dir: Path) -> list[Path]:
    if target.is_file():
        ext = target.suffix.lower()
        if ext in VIDEO_EXTS:
            return _extract_video_frames(target, fps, tmp_dir)
        if ext in IMAGE_EXTS:
            return [target]
        raise ValueError(f"Unsupported file extension: {ext}")
    if target.is_dir():
        imgs = sorted(p for p in target.rglob("*") if p.suffix.lower() in IMAGE_EXTS)
        if imgs:
            return imgs
        vids = sorted(p for p in target.rglob("*") if p.suffix.lower() in VIDEO_EXTS)
        out: list[Path] = []
        for idx, v in enumerate(vids):
            sub = tmp_dir / f"vid_{idx}"
            sub.mkdir(parents=True, exist_ok=True)
            out.extend(_extract_video_frames(v, fps, sub))
        return out
    raise FileNotFoundError(f"Path not found: {target}")


def ingest_path(target_path: str, fps: float = 2.0, dry_run: bool = False, min_diff: float = 0.04) -> dict[str, Any]:
    target = Path(target_path)
    tmp_dir = Path(tempfile.mkdtemp(prefix="vcs_ingest_"))
    db = store.load_gamedata()
    changed_labels: list[str] = []
    stream_updates = 0
    frames_scanned = 0
    frames_skipped = 0
    last_t: bytes | None = None

    try:
        paths = _collect_inputs(target, fps, tmp_dir)
        for p in paths:
            with Image.open(p) as im:
                rgb = im.convert("RGB")
            th = _thumb(rgb)
            if last_t is not None and _diff(th, last_t) < min_diff:
                frames_skipped += 1
                continue
            last_t = th
            frames_scanned += 1
            ss = vision_ocr.extract_screen_state(rgb, db)
            patch = solver.auto_harvest_gamedata(ss, db)

            # Also harvest new stream drop_card observations into db["streams"]
            if ss.get("scene") == "CHAR_SCHEDULE":
                streams_seen = (ss.get("schedule") or {}).get("streams") or []
                for st in streams_seen:
                    title = str(st.get("title") or "").strip()
                    fans = int(st.get("fans") or 0)
                    pts = int(st.get("pt") or 0)
                    card = str(st.get("card") or "").strip()
                    if title and (fans > 0 or card):
                        existing = [e for e in db.get("streams", []) if e.get("title") == title and e.get("fans") == fans]
                        if existing:
                            if card and not existing[0].get("drop_card"):
                                existing[0]["drop_card"] = card
                                stream_updates += 1
                        else:
                            db.setdefault("streams", []).append({
                                "title": title,
                                "req": [0, 0, 0, 0],
                                "fans": fans or None,
                                "pts": pts or None,
                                "common": list(st.get("common_bonus") or [0, 0, 0]),
                                "extra": list(st.get("host_bonus") or [0, 0, 0]),
                                "drop_card": card,
                            })
                            stream_updates += 1

            if patch and not dry_run:
                changed_labels.extend(store.upsert_gamedata(patch))
                db = store.load_gamedata()
            elif patch:
                for sec, ents in patch.items():
                    if isinstance(ents, dict):
                        changed_labels.extend(f"[dry]{sec}:{k}" for k in ents.keys())

        if stream_updates and not dry_run:
            store.save_gamedata(db)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "frames_scanned": frames_scanned,
        "frames_skipped": frames_skipped,
        "stream_updates": stream_updates,
        "changed_labels": sorted(set(changed_labels)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch-ingest Virtual Circle wiki screenshots/videos into gamedata.json")
    parser.add_argument("path", help="Video file (.mp4/.mkv/...) or screenshot directory/file")
    parser.add_argument("--fps", type=float, default=2.0, help="Frame sampling FPS for videos (default: 2.0)")
    parser.add_argument("--dry-run", action="store_true", help="Preview extracted updates without writing gamedata.json")
    args = parser.parse_args()

    res = ingest_path(args.path, fps=args.fps, dry_run=args.dry_run)
    print(f"Scanned frames: {res['frames_scanned']} (skipped duplicates: {res['frames_skipped']})")
    print(f"Stream template updates: {res['stream_updates']}")
    print(f"Upserted entries ({len(res['changed_labels'])}):")
    for lbl in res["changed_labels"]:
        print(f"  - {lbl}")


if __name__ == "__main__":
    main()
