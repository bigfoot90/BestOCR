"""Layout (PP-DocLayout on onnxruntime) and classic line OCR (RapidOCR)."""
import hashlib
import logging
import threading

import cv2
import httpx
import numpy as np

from . import config
from .messages import msg

log = logging.getLogger("bestocr")
_lock = threading.Lock()
_layouts = {}
_lines = None


MODELS = {
    "v4": ("PP-DocLayoutV4", "https://huggingface.co/PaddlePaddle/PP-DocLayoutV4_onnx/resolve/"
           "beb3488e0d7f3a3610d5dc9c2277de8fbdf40d1c/inference.onnx",
           "47e158c877ba082674a00463e01a52aa84917f3ba5a2c77731688c85eb4b6e75"),
    "v3": ("PP-DocLayoutV3", "https://huggingface.co/PaddlePaddle/PP-DocLayoutV3_onnx/resolve/"
           "46bbdf188bb0a772c08aed74882ce7e51a8f1ea6/inference.onnx",
           "45bf71750b00739a41fc209f132eb104a4d6b5bb29483c9078164d8b87cf28ba"),
}
LABELS = ("abstract algorithm aside_text chart content display_formula doc_title figure_title footer footer_image "
             "footnote formula_number header header_image image inline_formula number paragraph_title reference "
             "reference_content seal table text vertical_text vision_footnote").split()


def _download(version):
    """Downloads the official ONNX model once and checks its hash."""
    name, url, sha = MODELS[version]
    path = config.DATA / "models" / f"{name}.onnx"
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp, h = path.with_suffix(".tmp"), hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(20, read=120)) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                h.update(chunk)
                f.write(chunk)
    if h.hexdigest() != sha:
        tmp.unlink()
        raise RuntimeError("layout model hash mismatch")
    tmp.replace(path)
    return path


class DocLayout:
    def __init__(self, path):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads, o.log_severity_level = config.THREADS, 3
        self.s = ort.InferenceSession(str(path), o, providers=["CPUExecutionProvider"])

    def __call__(self, img):
        h, w = img.shape[:2]
        x = cv2.resize(img, (800, 800), interpolation=cv2.INTER_CUBIC).astype(np.float32) / 255
        out = self.s.run(None, {"im_shape": np.array([[800, 800]], np.float32), "image": x.transpose(2, 0, 1)[None],
                                "scale_factor": np.array([[800 / h, 800 / w]], np.float32)})
        det = out[0]
        keep = np.flatnonzero((det[:, 1] > 0.35) & (det[:, 0] >= 0))
        det = det[keep]
        if det.shape[1] == 7:  # V3: x1, y1, x2, y2 and position in the reading order
            return [(d[2:6], LABELS[int(d[0])], d[1]) for d in det[np.argsort(det[:, 6], kind="stable")]]
        # V4: four corners per block. The order comes from pairwise comparisons between blocks:
        # the one with fewer blocks before it is read first (reduced form of the PaddleX decoder).
        q = out[2][0][keep].astype(int)
        uniq = np.unique(q)
        rel = np.clip(out[3][0][np.ix_(uniq, uniq)].astype(np.float64), -50, 50)
        p = 1 / (1 + np.exp(-rel))
        np.fill_diagonal(p, 0)
        votes = dict(zip(uniq, p.sum(axis=0)))
        res = []
        for i in np.argsort([votes[v] for v in q], kind="stable"):
            xs, ys = det[i, 2::2], det[i, 3::2]
            res.append(((xs.min(), ys.min(), xs.max(), ys.max()), LABELS[int(det[i, 0])], det[i, 1]))
        return res


class Cdla:
    def __init__(self):
        from rapid_layout import EngineType, ModelType, RapidLayout
        self.m = RapidLayout(model_type=ModelType.PP_LAYOUT_CDLA, conf_thresh=0.4, engine_type=EngineType.ONNXRUNTIME,
                             engine_cfg={"intra_op_num_threads": config.THREADS})

    def __call__(self, img):
        r = self.m(img)
        return list(zip(r.boxes, r.class_names, r.scores)) if r.boxes is not None else []


def _get_layout(version):
    """Returns (detector, name, warning). If the download fails, the fallback model is used."""
    with _lock:
        if version not in _layouts:
            try:
                _layouts[version] = (DocLayout(_download(version)), MODELS[version][0], None)
            except Exception as e:
                log.warning("%s not available (%s): using the fallback model", MODELS[version][0], e)
                if "cdla" not in _layouts:
                    _layouts["cdla"] = Cdla()
                return _layouts["cdla"], "layout_cdla", msg("layout_fallback", model=MODELS[version][0])
        return _layouts[version]


def detect(img, version):
    """Blocks [{type, raw, bbox, score}] in reading order, detector name, warning."""
    H, W = img.shape[:2]
    out = []
    model, name, warning = _get_layout(version)
    for box, raw, score in model(img):
        kind = config.LABELS.get(raw, "text")
        if kind is None:
            continue
        x1, y1, x2, y2 = (float(v) for v in box[:4])
        box = [max(0, x1), max(0, y1), min(W, x2), min(H, y2)]
        if box[2] - box[0] < 6 or box[3] - box[1] < 6:
            continue
        out.append({"type": kind, "raw": raw, "bbox": box, "score": float(score)})
    return dedupe(out), name, warning


def inside(a, b):
    """Fraction of a covered by b."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy / max(1.0, (a[2] - a[0]) * (a[3] - a[1]))


def dedupe(blocks):
    keep = []
    for b in sorted(blocks, key=lambda b: -(b["bbox"][2] - b["bbox"][0]) * (b["bbox"][3] - b["bbox"][1])):
        dup = next((k for k in keep if inside(b["bbox"], k["bbox"]) > 0.8), None)
        if dup is None:
            keep.append(b)
        elif inside(dup["bbox"], b["bbox"]) > 0.8 and b["score"] > dup["score"]:
            keep[keep.index(dup)] = b
    order = {id(b): i for i, b in enumerate(blocks)}
    return sorted(keep, key=lambda b: order[id(b)])


def ocr_lines(img):
    """Text lines [{bbox, text, score}] read with PP-OCRv6 small, included in the package."""
    global _lines
    with _lock:
        if _lines is None:
            from rapidocr import RapidOCR
            _lines = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": config.THREADS,
                                      "Global.log_level": "warning"})
    r = _lines(img, use_cls=False)
    if r.boxes is None:
        return []
    return [{"bbox": [float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 0].max()), float(b[:, 1].max())],
             "text": t, "score": float(s)} for b, t, s in zip(r.boxes, r.txts, r.scores)]
