# -*- coding: utf-8 -*-
"""VCS v1.0.7 pure-ONNXRuntime + NumPy + Pillow OCR engine (PP-OCRv5 mobile).

Pure-local offline OCR engine built solely on onnxruntime, NumPy, and Pillow.
Thread-safe lazy singleton loading bundled PP-OCRv5 mobile det & rec models.
"""

from __future__ import annotations

import os
import re
import sys
import threading
from typing import Any

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageFilter, ImageOps

_DET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_DET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_SPACE_RE = re.compile(r"\s+")

_DET_REL = os.path.join("models", "ch_PP-OCRv5_det_mobile.onnx")
_REC_REL = os.path.join("models", "ch_PP-OCRv5_rec_mobile.onnx")

_INIT_LOCK = threading.Lock()
_RUN_LOCK = threading.Lock()
_DET_SESS: ort.InferenceSession | None = None
_REC_SESS: ort.InferenceSession | None = None
_DET_IN = ""
_REC_IN = ""
_CHARS: list[str] = []
_INIT_DONE = False


def resource_path(rel_path: str) -> str:
    """Resolve bundled resource path for both source run and PyInstaller _MEIPASS."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


def strip_cjk_spaces(s: str) -> str:
    return _SPACE_RE.sub("", s or "").strip()


def _init_sessions() -> bool:
    global _DET_SESS, _REC_SESS, _DET_IN, _REC_IN, _CHARS, _INIT_DONE
    if _INIT_DONE:
        return _DET_SESS is not None and _REC_SESS is not None
    with _INIT_LOCK:
        if _INIT_DONE:
            return _DET_SESS is not None and _REC_SESS is not None
        det_path = resource_path(_DET_REL)
        rec_path = resource_path(_REC_REL)
        try:
            if not (os.path.isfile(det_path) and os.path.isfile(rec_path)):
                _INIT_DONE = True
                return False
            so = ort.SessionOptions()
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            so.enable_mem_pattern = False
            n_cpu = os.cpu_count() or 4
            so.intra_op_num_threads = max(2, min(4, n_cpu // 2))
            so.inter_op_num_threads = 1
            det_s = ort.InferenceSession(det_path, sess_options=so, providers=["CPUExecutionProvider"])
            rec_s = ort.InferenceSession(rec_path, sess_options=so, providers=["CPUExecutionProvider"])
            raw_lines = rec_s.get_modelmeta().custom_metadata_map.get("character", "").splitlines()
            chars = ["blank"] + raw_lines + [" "]
            _DET_SESS = det_s
            _REC_SESS = rec_s
            _DET_IN = det_s.get_inputs()[0].name
            _REC_IN = rec_s.get_inputs()[0].name
            _CHARS = chars
        except Exception:
            _DET_SESS = None
            _REC_SESS = None
        _INIT_DONE = True
        return _DET_SESS is not None and _REC_SESS is not None


def is_ocr_ready() -> bool:
    return _init_sessions()


def get_ocr_backend() -> str:
    return "ppocrv5" if _init_sessions() else ""


_WIDTH_BUCKETS = (64, 128, 192, 256, 384, 512, 768, 960)


def _snap_bucket(w: int, max_w: int = 960) -> int:
    for b in _WIDTH_BUCKETS:
        if w <= b:
            return min(b, max_w)
    return max_w


def warmup_ocr_async() -> None:
    """Warm up ONNXRuntime det & rec kernels in a daemon thread to avoid first-frame spikes."""
    def _work() -> None:
        if not _init_sessions() or _DET_SESS is None or _REC_SESS is None:
            return
        with _RUN_LOCK:
            try:
                _DET_SESS.run(None, {_DET_IN: np.zeros((1, 3, 512, 960), dtype=np.float32)})
                _REC_SESS.run(None, {_REC_IN: np.zeros((2, 3, 48, 128), dtype=np.float32)})
                _REC_SESS.run(None, {_REC_IN: np.zeros((2, 3, 48, 256), dtype=np.float32)})
            except Exception:
                pass
    threading.Thread(target=_work, daemon=True, name="vcs-ocr-warmup").start()


# ---------------------------------------------------------------------------
# Pure-NumPy / PIL morphological & connected-component helpers
# ---------------------------------------------------------------------------

def _as_bool(mask: np.ndarray) -> np.ndarray:
    return mask.astype(bool, copy=False)


def _odd_k(ksize: int) -> int:
    k = max(3, int(ksize))
    return k if (k % 2 == 1) else k + 1


def np_morph_dilate(mask: np.ndarray, ksize: int = 3) -> np.ndarray:
    im = Image.fromarray((_as_bool(mask) * 255).astype(np.uint8), mode="L")
    return np.asarray(im.filter(ImageFilter.MaxFilter(_odd_k(ksize)))) > 127


def np_morph_erode(mask: np.ndarray, ksize: int = 3) -> np.ndarray:
    im = Image.fromarray((_as_bool(mask) * 255).astype(np.uint8), mode="L")
    return np.asarray(im.filter(ImageFilter.MinFilter(_odd_k(ksize)))) > 127


def np_morph_close(mask: np.ndarray, ksize: int = 3) -> np.ndarray:
    k = _odd_k(ksize)
    im = Image.fromarray((_as_bool(mask) * 255).astype(np.uint8), mode="L")
    im = im.filter(ImageFilter.MaxFilter(k)).filter(ImageFilter.MinFilter(k))
    return np.asarray(im) > 127


def np_connected_components(
    mask: np.ndarray,
    connectivity: int = 8,
) -> tuple[int, np.ndarray, list[tuple[int, int, int, int, int]], list[tuple[float, float]]]:
    """Pure-NumPy run-length union-find connected components.

    Returns (num_labels, labels, stats, centroids) with index 0 = background.
    stats[i] = (x, y, w, h, area), centroids[i] = (cx, cy).
    """
    bmask = _as_bool(mask)
    h, w = bmask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    if h == 0 or w == 0 or not bmask.any():
        return 1, labels, [(0, 0, w, h, h * w)], [(w * 0.5, h * 0.5)]

    parent: list[int] = [0]
    nxt = 1
    eight = connectivity >= 8

    for y in range(h):
        row = bmask[y]
        if not row.any():
            continue
        padded = np.empty(w + 2, dtype=np.int8)
        padded[0] = 0
        padded[1:-1] = row
        padded[-1] = 0
        diff = padded[1:] - padded[:-1]
        starts = np.flatnonzero(diff == 1)
        ends = np.flatnonzero(diff == -1)
        prev = labels[y - 1] if y > 0 else None
        for s, e in zip(starts.tolist(), ends.tolist()):
            if prev is not None:
                xs0 = s - 1 if (eight and s > 0) else s
                xs1 = e + 1 if (eight and e < w) else e
                ov = prev[xs0:xs1]
                nz = ov[ov > 0]
                if nz.size:
                    u = np.unique(nz)
                    roots = []
                    for rv in u.tolist():
                        r = rv
                        while parent[r] != r:
                            parent[r] = parent[parent[r]]
                            r = parent[r]
                        roots.append(r)
                    lab = min(roots)
                    for r in roots:
                        parent[r] = lab
                    labels[y, s:e] = lab
                    continue
            labels[y, s:e] = nxt
            parent.append(nxt)
            nxt += 1

    # Flatten union-find and compact IDs
    lut = np.zeros(nxt, dtype=np.int32)
    nid = 1
    for i in range(1, nxt):
        r = i
        while parent[r] != r:
            r = parent[r]
        parent[i] = r
        if lut[r] == 0:
            lut[r] = nid
            nid += 1
        lut[i] = lut[r]
    labels = lut[labels]

    # Vectorized stats & centroids
    flat = labels.ravel()
    counts = np.bincount(flat, minlength=nid)
    ys, xs = np.nonzero(labels)
    ls = labels[ys, xs]

    min_x = np.full(nid, w, dtype=np.int32)
    max_x = np.zeros(nid, dtype=np.int32)
    min_y = np.full(nid, h, dtype=np.int32)
    max_y = np.zeros(nid, dtype=np.int32)
    np.minimum.at(min_x, ls, xs)
    np.maximum.at(max_x, ls, xs)
    np.minimum.at(min_y, ls, ys)
    np.maximum.at(max_y, ls, ys)

    sum_x = np.bincount(ls, weights=xs.astype(np.float64), minlength=nid)
    sum_y = np.bincount(ls, weights=ys.astype(np.float64), minlength=nid)

    stats: list[tuple[int, int, int, int, int]] = [(0, 0, w, h, int(counts[0]))]
    centroids: list[tuple[float, float]] = [(w * 0.5, h * 0.5)]
    for i in range(1, nid):
        area = int(counts[i])
        if area <= 0:
            stats.append((0, 0, 0, 0, 0))
            centroids.append((0.0, 0.0))
        else:
            x0, x1 = int(min_x[i]), int(max_x[i]) + 1
            y0, y1 = int(min_y[i]), int(max_y[i]) + 1
            stats.append((x0, y0, x1 - x0, y1 - y0, area))
            centroids.append((float(sum_x[i] / area), float(sum_y[i] / area)))
    return nid, labels, stats, centroids


def np_border_clear(mask: np.ndarray) -> np.ndarray:
    """Remove all foreground components touching the image border."""
    bmask = _as_bool(mask)
    h, w = bmask.shape
    if h == 0 or w == 0 or not bmask.any():
        return np.zeros((h, w), dtype=bool)
    n, labels, _, _ = np_connected_components(bmask, connectivity=4)
    if n <= 1:
        return np.zeros((h, w), dtype=bool)
    border_ids = np.unique(np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]]))
    drop = np.zeros(n, dtype=bool)
    drop[border_ids] = True
    drop[0] = True
    return ~drop[labels]


# ---------------------------------------------------------------------------
# PP-OCRv5 Recognition (batched, width-bucketed) & Detection
# ---------------------------------------------------------------------------

def _ctc_decode(probs: np.ndarray) -> tuple[str, float]:
    idx = probs.argmax(axis=1)
    mx = probs.max(axis=1)
    out: list[str] = []
    scs: list[float] = []
    prev = -1
    n_chars = len(_CHARS)
    for k, s in zip(idx.tolist(), mx.tolist()):
        if k != 0 and k != prev and k < n_chars:
            out.append(_CHARS[k])
            scs.append(float(s))
        prev = k
    if not out:
        return "", 0.0
    return "".join(out), float(sum(scs) / len(scs))


def ocr_rec_batch(crops: list[Image.Image], max_w: int = 960) -> list[tuple[str, float]]:
    """Recognize a batch of RGB line crops using width-bucketed PP-OCRv5 rec."""
    if not crops or not _init_sessions() or _REC_SESS is None:
        return [("", 0.0)] * len(crops)

    prepared: list[tuple[int, int, np.ndarray]] = []
    results: list[tuple[str, float]] = [("", 0.0)] * len(crops)
    for i, c in enumerate(crops):
        rgb = c.convert("RGB") if c.mode != "RGB" else c
        cw, ch = rgb.size
        if cw < 2 or ch < 2:
            continue
        rw = max(32, min(max_w, int(round(48.0 * cw / float(ch)))))
        arr = np.asarray(rgb.resize((rw, 48), Image.Resampling.BILINEAR), dtype=np.float32)
        bgr = (arr[:, :, ::-1] / 255.0 - 0.5) / 0.5
        prepared.append((i, rw, np.transpose(bgr, (2, 0, 1))))

    if not prepared:
        return results

    # Group by snapped fixed width bucket to eliminate ORT arena re-allocation stalls
    buckets: dict[int, list[tuple[int, int, np.ndarray]]] = {}
    for item in prepared:
        bw = _snap_bucket(item[1], max_w=max_w)
        buckets.setdefault(bw, []).append(item)
    batch_size = 6
    with _RUN_LOCK:
        for bw in sorted(buckets):
            items = buckets[bw]
            for s_idx in range(0, len(items), batch_size):
                group = items[s_idx:s_idx + batch_size]
                batch = np.zeros((len(group), 3, 48, bw), dtype=np.float32)
                for bi, (_, rw, chw) in enumerate(group):
                    batch[bi, :, :, :rw] = chw
                preds = _REC_SESS.run(None, {_REC_IN: batch})[0]
                for bi, (orig_i, _, _) in enumerate(group):
                    results[orig_i] = _ctc_decode(preds[bi])
    return results


def ocr_rec_line(crop: Image.Image) -> tuple[str, float]:
    if crop is None:
        return "", 0.0
    txt, sc = ocr_rec_batch([crop])[0]
    return strip_cjk_spaces(txt), sc


def ocr_detect_and_read(
    img: Image.Image,
    max_side: int = 960,
    box_thresh: float = 0.45,
    min_score: float = 0.45,
    thresh: float = 0.30,
) -> list[dict[str, Any]]:
    """Detect text regions and recognize all lines in a single batched pass."""
    if img is None or not _init_sessions() or _DET_SESS is None:
        return []

    rgb = img.convert("RGB") if img.mode != "RGB" else img
    w, h = rgb.size
    if w < 8 or h < 8:
        return []

    ratio = min(1.0, float(max_side) / float(max(w, h)))
    nw = max(32, int(round(w * ratio / 32.0)) * 32)
    nh = max(32, int(round(h * ratio / 32.0)) * 32)

    resized = rgb if (nw == w and nh == h) else rgb.resize((nw, nh), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.float32)
    bgr = (arr[:, :, ::-1] / 255.0 - _DET_MEAN) / _DET_STD
    inp = np.transpose(bgr, (2, 0, 1))[None, ...]

    with _RUN_LOCK:
        prob = _DET_SESS.run(None, {_DET_IN: inp})[0][0, 0]

    mask = prob > thresh
    if not mask.any():
        return []

    n, labels, stats, _ = np_connected_components(mask, connectivity=8)
    if n <= 1:
        return []

    flat_l = labels.ravel()
    prob_sum = np.bincount(flat_l, weights=prob.ravel().astype(np.float64), minlength=n)
    sx = float(w) / float(nw)
    sy = float(h) / float(nh)

    coords: list[tuple[int, int, int, int]] = []
    crops: list[Image.Image] = []
    for i in range(1, n):
        bx, by, bw, bh, area = stats[i]
        if area < 4 or bw < 2 or bh < 2:
            continue
        if (prob_sum[i] / float(area)) < box_thresh:
            continue
        ux = max(4, int(round(bh * 0.42)))
        uy = max(3, int(round(bh * 0.35)))
        cx0 = max(0, int(round((bx - ux) * sx)))
        cy0 = max(0, int(round((by - uy) * sy)))
        cx1 = min(w, int(round((bx + bw + ux) * sx)))
        cy1 = min(h, int(round((by + bh + uy) * sy)))
        if (cx1 - cx0) < 6 or (cy1 - cy0) < 6:
            continue
        coords.append((cx0, cy0, cx1, cy1))
        crops.append(rgb.crop((cx0, cy0, cx1, cy1)))

    if not crops:
        return []

    recs = ocr_rec_batch(crops)
    inv_w = 1.0 / float(w)
    inv_h = 1.0 / float(h)
    out: list[dict[str, Any]] = []
    for (cx0, cy0, cx1, cy1), (raw_t, sc) in zip(coords, recs):
        if sc < min_score:
            continue
        clean = strip_cjk_spaces(raw_t)
        if not clean:
            continue
        bw = cx1 - cx0
        bh = cy1 - cy0
        out.append({
            "text": raw_t,
            "clean": clean,
            "score": round(float(sc), 3),
            "x": cx0,
            "y": cy0,
            "w": bw,
            "h": bh,
            "rx": (cx0 + bw * 0.5) * inv_w,
            "ry": (cy0 + bh * 0.5) * inv_h,
            "rx0": cx0 * inv_w,
            "ry0": cy0 * inv_h,
            "rx1": cx1 * inv_w,
            "ry1": cy1 * inv_h,
        })

    out.sort(key=lambda b: (round(b["ry0"] * 40), b["rx0"]))
    return out


def ocr_roi(
    img: Image.Image,
    roi: tuple[float, float, float, float],
    scale: float = 1.0,
    autocontrast: bool = False,
    min_score: float = 0.35,
    max_side: int = 960,
    pad: int = 4,
) -> list[dict[str, Any]]:
    """Run det+rec on a normalized ROI and map boxes back to full-image coords."""
    iw, ih = img.size
    rx0, ry0, rx1, ry1 = roi
    x0 = max(0, min(iw - 1, int(round(rx0 * iw))))
    y0 = max(0, min(ih - 1, int(round(ry0 * ih))))
    x1 = max(x0 + 1, min(iw, int(round(rx1 * iw))))
    y1 = max(y0 + 1, min(ih, int(round(ry1 * ih))))
    crop = img.crop((x0, y0, x1, y1)).convert("RGB")
    if autocontrast:
        crop = ImageOps.autocontrast(crop, cutoff=1)
    if scale != 1.0:
        crop = crop.resize(
            (max(8, int(round(crop.width * scale))), max(8, int(round(crop.height * scale)))),
            Image.Resampling.BICUBIC,
        )
    up_w, up_h = crop.size
    if pad > 0:
        canvas = Image.new("RGB", (up_w + pad * 2, up_h + pad * 2), (245, 245, 245))
        canvas.paste(crop, (pad, pad))
        work = canvas
    else:
        work = crop
    boxes = ocr_detect_and_read(work, max_side=max_side, box_thresh=0.40, min_score=min_score)
    cw, ch = float(x1 - x0), float(y1 - y0)
    ww, wh = float(work.width), float(work.height)
    remapped: list[dict[str, Any]] = []
    for b in boxes:
        bx0 = max(0.0, min(1.0, (b["rx0"] * ww - pad) / float(up_w)))
        by0 = max(0.0, min(1.0, (b["ry0"] * wh - pad) / float(up_h)))
        bx1 = max(0.0, min(1.0, (b["rx1"] * ww - pad) / float(up_w)))
        by1 = max(0.0, min(1.0, (b["ry1"] * wh - pad) / float(up_h)))
        nrx0 = (x0 + bx0 * cw) / float(iw)
        nry0 = (y0 + by0 * ch) / float(ih)
        nrx1 = (x0 + bx1 * cw) / float(iw)
        nry1 = (y0 + by1 * ch) / float(ih)
        remapped.append({
            **b,
            "x": int(round(nrx0 * iw)),
            "y": int(round(nry0 * ih)),
            "w": max(1, int(round((nrx1 - nrx0) * iw))),
            "h": max(1, int(round((nry1 - nry0) * ih))),
            "rx": (nrx0 + nrx1) * 0.5,
            "ry": (nry0 + nry1) * 0.5,
            "rx0": nrx0,
            "ry0": nry0,
            "rx1": nrx1,
            "ry1": nry1,
        })
    return remapped
