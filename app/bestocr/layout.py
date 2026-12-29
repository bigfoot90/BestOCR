"""Layout models on onnxruntime (see models.yaml) and classic line OCR (RapidOCR)."""
import hashlib
import logging
import threading

import cv2
import httpx
import numpy as np

from . import config, servers
from .messages import msg

log = logging.getLogger("bestocr")
_lock = threading.Lock()
_fetching = threading.Lock()  # one download at a time: they write the same file
_loaded = {}  # the detector in memory: {id, detector}
_lines = None


def path_of(spec):
    return config.DATA / "models" / f"{spec['name']}.onnx"


def pull(spec):
    """Downloads a model in the background, as servers.pull does with those of the servers."""
    def job(state):
        def progress(percent):
            state["percent"] = min(99, percent)
            if state.get("stopped"):
                raise servers.Cancelled
        _download(spec, progress)
    return servers.background((None, spec["name"]), job)


def _download(spec, progress=lambda percent: None):
    """Downloads the ONNX model once and checks its hash."""
    with _fetching:
        return _fetch(spec, progress)


def _fetch(spec, progress):
    path = path_of(spec)
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp, h, got = path.with_suffix(".tmp"), hashlib.sha256(), 0
    with httpx.stream("GET", spec["url"], follow_redirects=True, timeout=httpx.Timeout(20, read=120)) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or spec["size_mb"] * 1e6)
        with open(tmp, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                h.update(chunk)
                f.write(chunk)
                got += len(chunk)
                progress(min(100, round(100 * got / total)))
    if h.hexdigest() != spec["sha256"]:
        tmp.unlink()
        raise RuntimeError("layout model hash mismatch")
    tmp.replace(path)
    return path


class Detector:
    """A layout model on onnxruntime. Returns [(box, label, score)], in reading order if the model gives one.

    `family` in the registry says how the model is asked and how it answers.
    """

    def __init__(self, spec, path):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads, o.log_severity_level = config.THREADS, 3
        self.s = ort.InferenceSession(str(path), o, providers=["CPUExecutionProvider"])
        self.spec, self.inputs = spec, {i.name: i.type for i in self.s.get_inputs()}

    def __call__(self, img):
        rows = getattr(self, "_" + self.spec["family"])(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        names = self.spec["labels"]
        return [(box, names[int(k)], float(score)) for box, k, score in rows if 0 <= k < len(names) and names[int(k)]]

    def _square(self, img, interpolation=cv2.INTER_LINEAR):
        side = self.spec["side"]
        return cv2.resize(img, (side, side), interpolation=interpolation).transpose(2, 0, 1)[None]

    def _paddle(self, img):
        (h, w), side, least = img.shape[:2], self.spec["side"], self.spec["score"]
        x = self._square(img, cv2.INTER_CUBIC).astype(np.float32) / 255
        feed = {"image": x, "im_shape": np.array([[side, side]], np.float32), "scale_factor": np.array([[side / h, side / w]], np.float32)}
        out = self.s.run(None, {k: v for k, v in feed.items() if k in self.inputs})
        keep = np.flatnonzero((out[0][:, 1] > least) & (out[0][:, 0] >= 0))
        det = out[0][keep]
        if det.shape[1] == 10:
            return self._quads(det, out[2][0][keep].astype(int), out[3][0])
        if det.shape[1] == 8:  # V2: position in the reading order, in two values
            det = det[np.lexsort((-det[:, 7], det[:, 6]))]
        elif det.shape[1] == 7:  # V3: in one value
            det = det[np.argsort(det[:, 6], kind="stable")]
        return [(d[2:6], d[0], d[1]) for d in det]

    @staticmethod
    def _quads(det, q, relations):
        """V4: four corners per block. The order comes from pairwise comparisons between blocks:
        the one with fewer blocks before it is read first (reduced form of the PaddleX decoder)."""
        uniq = np.unique(q)
        rel = np.clip(relations[np.ix_(uniq, uniq)].astype(np.float64), -50, 50)
        p = 1 / (1 + np.exp(-rel))
        np.fill_diagonal(p, 0)
        votes = dict(zip(uniq, p.sum(axis=0)))
        xs, ys = det[:, 2::2], det[:, 3::2]
        return [((xs[i].min(), ys[i].min(), xs[i].max(), ys[i].max()), det[i, 0], det[i, 1])
                for i in np.argsort([votes[v] for v in q], kind="stable")]

    def _docling(self, img):
        h, w = img.shape[:2]
        x = self._square(img)
        if "uint8" not in self.inputs["images"]:
            x = x.astype(np.float32) / 255
        labels, boxes, scores = (o[0] for o in self.s.run(["labels", "boxes", "scores"], {"images": x, "orig_target_sizes": np.array([[w, h]], np.int64)}))
        return [(boxes[i], labels[i], scores[i]) for i in np.flatnonzero(scores > self.spec["score"])]

    def _dfine(self, img):
        h, w = img.shape[:2]
        scores, boxes = (o[0] for o in self.s.run(["scores", "boxes"], {"pixel_values": self._square(img).astype(np.float32) / 255}))
        best = scores.argmax(axis=1)
        out = []
        for i in np.flatnonzero(scores.max(axis=1) > self.spec["score"]):
            x, y, bw, bh = boxes[i] * (w, h, w, h)
            out.append(((x - bw / 2, y - bh / 2, x + bw / 2, y + bh / 2), best[i], scores[i, best[i]]))
        return out

    def _yolo(self, img):
        h, w = img.shape[:2]
        k = self.spec["side"] / max(h, w)
        small = cv2.resize(img, (round(w * k), round(h * k)), interpolation=cv2.INTER_LINEAR)
        px, py = -small.shape[1] % 32, -small.shape[0] % 32  # sides in multiples of 32
        x = cv2.copyMakeBorder(small, py // 2, py - py // 2, px // 2, px - px // 2, cv2.BORDER_CONSTANT, value=(114, 114, 114))
        det = self.s.run(None, {"images": x[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255})[0][0]
        return [((d[:4] - (px // 2, py // 2) * 2) / k, d[5], d[4]) for d in det[det[:, 4] > self.spec["score"]]]


class Cdla:
    def __init__(self):
        from rapid_layout import EngineType, ModelType, RapidLayout
        self.m = RapidLayout(model_type=ModelType.PP_LAYOUT_CDLA, conf_thresh=0.4, engine_type=EngineType.ONNXRUNTIME,
                             engine_cfg={"intra_op_num_threads": config.THREADS})

    def __call__(self, img):
        r = self.m(img)
        return list(zip(r.boxes, r.class_names, r.scores)) if r.boxes is not None else []


def load(model, progress=lambda percent: None):
    """Returns (detector, name, warning). Only the last one used stays in memory. If the download fails, the fallback model is used."""
    spec = config.layout(model)
    with _lock:
        if _loaded.get("id") != spec["id"]:
            try:
                path = _download(spec, progress)
                _loaded.clear()
                _loaded.update(id=spec["id"], detector=Detector(spec, path))
            except servers.Cancelled:
                raise
            except Exception as e:
                log.warning("%s not available (%s): using the fallback model", spec["name"], e)
                if _loaded.get("id") != "cdla":
                    _loaded.clear()
                    _loaded.update(id="cdla", detector=Cdla())
                return _loaded["detector"], "layout_cdla", msg("layout_fallback", model=spec["name"])
        return _loaded["detector"], spec["name"], None


def detect(img, model, progress=lambda percent: None):
    """Blocks [{type, raw, bbox, score}] in reading order, detector name, warning. progress: percentage of the download, if there is one."""
    H, W = img.shape[:2]
    out = []
    detector, name, warning = load(model, progress)
    for box, raw, score in detector(img):
        x1, y1, x2, y2 = (float(v) for v in box[:4])
        if raw == "margin":  # headers and footers in one class
            raw = "header" if y1 + y2 < H else "footer"
        kind = config.LABELS.get(raw, "text")
        if kind is None:
            continue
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


def _reader():
    """PP-OCRv6 small, included in the package."""
    global _lines
    with _lock:
        if _lines is None:
            from rapidocr import RapidOCR
            _lines = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": config.THREADS,
                                      "Global.log_level": "warning"})
        return _lines


def text_boxes(img):
    """Boxes of the text lines, not read."""
    r = _reader()(img, use_det=True, use_cls=False, use_rec=False)
    return [] if r.boxes is None else [[float(f(b[:, k])) for f, k in ((np.min, 0), (np.min, 1), (np.max, 0), (np.max, 1))] for b in r.boxes]


def read_line(line):
    """Text of a cropped line, and how sure the reader is of it."""
    r = _reader()(line, use_det=False, use_cls=False, use_rec=True)
    return (r.txts[0].strip(), float(r.scores[0])) if r.scores else ("", 0.0)


def reading_score(line):
    """Low when the line is upside down."""
    text, score = read_line(line)
    return score if text else 0.0


def ocr_lines(img):
    """Text lines [{bbox, text, score}]."""
    r = _reader()(img, use_det=True, use_cls=False, use_rec=True)  # the reader remembers the options of the last call
    if r.boxes is None:
        return []
    return [{"bbox": [float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 0].max()), float(b[:, 1].max())],
             "text": t, "score": float(s)} for b, t, s in zip(r.boxes, r.txts, r.scores)]
