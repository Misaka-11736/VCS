# -*- coding: utf-8 -*-
"""Fast CV2 + ONNXRuntime PP-OCRv5 mobile OCR engine with LRU memoization."""
from collections import OrderedDict
import contextlib, os, re, sys, threading
import cv2, numpy as np, onnxruntime as ort
_M = np.array([0.485, 0.456, 0.406], np.float32)
_S = np.array([0.229, 0.224, 0.225], np.float32)
_SP, _BKT = re.compile(r"\s+"), (128, 256, 512)
_K2 = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
_IL, _RL, _CL = threading.Lock(), threading.Lock(), threading.Lock()
_C: OrderedDict = OrderedDict()
_ST = {"d": None, "r": None, "di": "", "ri": "", "c": [], "ok": False}
def resource_path(rel):
    hp = os.environ.get("VCS_HOTPATCH_DIR", "")
    if hp:
        cand = os.path.join(hp, rel)
        if os.path.exists(cand):
            return cand
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)
def strip_cjk_spaces(s): return _SP.sub("", s or "").strip()
def _rgb(x): return np.asarray(x.convert("RGB") if hasattr(x, "convert") and x.mode != "RGB" else x)
def _init():
    if _ST["ok"]: return bool(_ST["d"] and _ST["r"])
    with _IL:
        if _ST["ok"]: return bool(_ST["d"] and _ST["r"])
        dp, rp = resource_path("models/ch_PP-OCRv5_det_mobile.onnx"), resource_path("models/ch_PP-OCRv5_rec_mobile.onnx")
        with contextlib.suppress(Exception):
            if os.path.isfile(dp) and os.path.isfile(rp):
                so = ort.SessionOptions()
                so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                so.enable_mem_pattern, so.enable_cpu_mem_arena = True, True
                so.intra_op_num_threads, so.inter_op_num_threads = min(8, os.cpu_count() or 4), 1
                pv = ["DmlExecutionProvider"] if "DmlExecutionProvider" in ort.get_available_providers() else ["CPUExecutionProvider"]
                d, r = ort.InferenceSession(dp, so, providers=pv), ort.InferenceSession(rp, so, providers=pv)
                ch = ["blank"] + r.get_modelmeta().custom_metadata_map.get("character", "").splitlines() + [" "]
                _ST.update(d=d, r=r, di=d.get_inputs()[0].name, ri=r.get_inputs()[0].name, c=ch)
        _ST["ok"] = True
        return bool(_ST["d"] and _ST["r"])
is_ocr_ready = _init
def get_ocr_backend(): return "ppocrv5" if _init() else ""
def warmup_ocr_async():
    def _w():
        if not _init(): return
        with _RL, contextlib.suppress(Exception):
            _ST["d"].run(None, {_ST["di"]: np.zeros((1, 3, 512, 960), np.float32)})
            [_ST["r"].run(None, {_ST["ri"]: np.zeros((2, 3, 48, b), np.float32)}) for b in (128, 256)]
    threading.Thread(target=_w, daemon=True, name="vcs-ocr-warmup").start()
def _ctc(p):
    i, m, ch = p.argmax(1), p.max(1), _ST["c"]
    k = (i != 0) & (i < len(ch)) & np.r_[True, i[1:] != i[:-1]]
    return ("".join(ch[x] for x in i[k].tolist()), float(m[k].mean())) if k.any() else ("", 0.0)
def ocr_rec_batch(crops, max_w=512):
    if not crops or not _init(): return [("", 0.0)] * len(crops)
    res, bkts = [("", 0.0)] * len(crops), {}
    for i, c in enumerate(crops):
        a = _rgb(c)
        if min(a.shape[:2]) < 2: continue
        rw = max(32, min(512, max_w, int(round(48.0 * a.shape[1] / a.shape[0]))))
        interp = cv2.INTER_CUBIC if a.shape[0] < 36 else cv2.INTER_LINEAR
        rs = (cv2.resize(a, (rw, 48), interpolation=interp).astype(np.float32)[:, :, ::-1] / 127.5 - 1.0).transpose(2, 0, 1)
        bkts.setdefault(next((b for b in _BKT if rw <= b), 512), []).append((i, rw, rs))
    with _RL:
        for bw, its in sorted(bkts.items()):
            for s in range(0, len(its), 16):
                g, bat = its[s:s + 16], np.zeros((min(16, len(its) - s), 3, 48, bw), np.float32)
                for bi, (_, rw, chw) in enumerate(g): bat[bi, :, :, :rw] = chw
                pr = _ST["r"].run(None, {_ST["ri"]: bat})[0]
                for bi, (oi, _, _) in enumerate(g): res[oi] = _ctc(pr[bi])
    return res
def ocr_rec_line(c):
    if c is None: return "", 0.0
    txt, sc = ocr_rec_batch([c])[0]
    return strip_cjk_spaces(txt), sc
def ocr_detect_and_read(img, max_side=960, box_thresh=0.45, min_score=0.45, thresh=0.30):
    if img is None or not _init() or min((rgb := _rgb(img)).shape[:2]) < 8: return []
    h, w, rt = *rgb.shape[:2], min(1.0, float(max_side) / max(rgb.shape[:2]))
    nw, nh = max(32, int(round(w * rt / 32)) * 32), max(32, int(round(h * rt / 32)) * 32)
    rs = rgb if (nw, nh) == (w, h) else cv2.resize(rgb, (nw, nh))
    inp = ((rs[:, :, ::-1].astype(np.float32) / 255.0 - _M) / _S).transpose(2, 0, 1)[None]
    with _RL: prob = _ST["d"].run(None, {_ST["di"]: inp})[0][0, 0]
    n, lbl, st, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx((prob > thresh).astype(np.uint8), cv2.MORPH_CLOSE, _K2), 8)
    ps, sx, sy, iw, ih = np.bincount(lbl.ravel(), prob.ravel(), n), w / nw, h / nh, 1.0 / w, 1.0 / h
    meta, mc, mk, mi = [], [], [], []
    with _CL:
        for i in range(1, n):
            bx, by, bw, bh, ar = st[i]
            if ar < 4 or bw < 2 or bh < 2 or ps[i] / ar < box_thresh: continue
            ux, uy = max(4, int(round(bh * 0.42))), max(3, int(round(bh * 0.35)))
            x0, y0 = max(0, int((bx - ux) * sx)), max(0, int((by - uy) * sy))
            x1, y1 = min(w, int((bx + bw + ux) * sx)), min(h, int((by + bh + uy) * sy))
            cw, ch, rx, ry, rw = x1 - x0, y1 - y0, (x0 + x1) * 0.5 * iw, (y0 + y1) * 0.5 * ih, (x1 - x0) * iw
            if cw < 6 or ch < 6 or rx < 0.018 or cw * ch < 120: continue
            crop = rgb[y0:y1, x0:x1]
            k = (int(rx * 200), int(ry * 200), int(rw * 200), int(ch * ih * 200),
                 (cv2.resize(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), (32, 16), interpolation=cv2.INTER_AREA) >> 1).tobytes())
            hit = _C.get(k)
            if hit is not None: _C.move_to_end(k)
            else: mi.append(len(meta)), mc.append(crop), mk.append(k)
            meta.append((x0, y0, cw, ch, rx, ry, x0 * iw, y0 * ih, x1 * iw, y1 * ih, hit))
    if mc:
        recs = ocr_rec_batch(mc)
        with _CL:
            for oi, k, r in zip(mi, mk, recs):
                _C[k], meta[oi] = r, meta[oi][:-1] + (r,)
                if len(_C) > 4096: _C.popitem(False)
    out = [{"text": t, "clean": strip_cjk_spaces(t), "score": round(float(sc), 3), "x": x0, "y": y0, "w": cw, "h": ch,
            "rx": rx, "ry": ry, "rx0": a, "ry0": b, "rx1": c, "ry1": d}
           for x0, y0, cw, ch, rx, ry, a, b, c, d, (t, sc) in meta if sc >= min_score and strip_cjk_spaces(t)]
    return sorted(out, key=lambda b: (round(b["ry0"] * 40), b["rx0"]))
def ocr_roi(img, roi, scale=1.0, autocontrast=False, min_score=0.35, max_side=960, pad=4):
    rgb, (ih, iw) = (r := _rgb(img)), r.shape[:2]
    x0, y0, x1, y1 = max(0, int(roi[0] * iw)), max(0, int(roi[1] * ih)), min(iw, int(roi[2] * iw)), min(ih, int(roi[3] * ih))
    c = rgb[y0:max(y0 + 1, y1), x0:max(x0 + 1, x1)]
    if autocontrast: c = np.clip((c - (lo := np.percentile(c, 1))) * (255.0 / max(1.0, np.percentile(c, 99) - lo)), 0, 255).astype(np.uint8)
    if scale != 1.0: c = cv2.resize(c, (max(8, int(c.shape[1] * scale)), max(8, int(c.shape[0] * scale))), cv2.INTER_CUBIC)
    wk = cv2.copyMakeBorder(c, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(245, 245, 245)) if pad > 0 else c
    uh, uw, wh, ww, cw, ch = *c.shape[:2], *wk.shape[:2], float(max(1, x1 - x0)), float(max(1, y1 - y0))
    _m = lambda v, o, u, d, t: o + float(np.clip((v * d - pad) / u, 0.0, 1.0)) * t
    return [{**b, "x": int(a), "y": int(d), "w": max(1, int(cc - a)), "h": max(1, int(e - d)),
             "rx": (a + cc) * 0.5 / iw, "ry": (d + e) * 0.5 / ih, "rx0": a / iw, "ry0": d / ih, "rx1": cc / iw, "ry1": e / ih}
            for b in ocr_detect_and_read(wk, max_side, 0.40, min_score)
            for a, cc, d, e in [(_m(b["rx0"], x0, uw, ww, cw), _m(b["rx1"], x0, uw, ww, cw), _m(b["ry0"], y0, uh, wh, ch), _m(b["ry1"], y0, uh, wh, ch))]]
