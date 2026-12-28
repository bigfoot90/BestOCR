"""PP-StructureV3 as an HTTP service. The pipeline is loaded at the first request.

The boxes come from the request: they are the ones confirmed by the user, the same for every model. The layout detector of the
pipeline is replaced by a stand-in that returns them, so tables, formulas and text are read where the user wants.
"""
import ctypes
import gc
import json
import os
import threading
import time

import cv2
import numpy as np
from fastapi import FastAPI, Form, HTTPException, UploadFile

app = FastAPI(title="PP-StructureV3")
lock = threading.Lock()
pipe = None
loaded = None
last = 0.0
IDLE = int(os.environ.get("STRUCTURE_IDLE_S", "600"))


LATIN = {"it", "pl"}  # same recognition model: switching between these needs no reload


def drop():
    """Takes the pipeline off the memory and gives it back to the system, or the C library would keep a good part of it."""
    global pipe
    pipe = None
    gc.collect()
    ctypes.CDLL(None).malloc_trim(0)


def load(lang, formula):
    global pipe, loaded
    key = "it" if lang in LATIN else lang, formula
    if pipe is None or loaded != key:
        drop()
        from paddleocr import PPStructureV3
        pipe = PPStructureV3(
            lang=key[0], device="cpu",
            cpu_threads=int(os.environ.get("THREADS", "4")),
            formula_recognition_model_name=formula,
            use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False,
            use_chart_recognition=False)
        loaded = key
    return pipe


def reaper():
    """Frees the RAM when the service is not used."""
    while True:
        time.sleep(30)
        with lock:
            if pipe is not None and time.time() - last > IDLE:
                drop()


threading.Thread(target=reaper, daemon=True).start()


@app.get("/health")
def health():
    return {"status": "ok", "loaded": pipe is not None}


class GivenLayout:
    """Takes the place of the layout detector and returns the boxes received with the page."""
    boxes = []

    def __call__(self, images, **_):
        from paddlex.inference.models.object_detection.result import DetResult
        return [DetResult({"input_path": None, "page_index": None, "input_img": img, "boxes": [dict(b) for b in self.boxes]}) for img in images]

    def close(self):
        pass


def read(pipeline, img, boxes):
    """Content of each box, None for those the pipeline drops because they overlap another one."""
    inner = pipeline.paddlex_pipeline
    inner = getattr(inner, "_pipeline", inner)
    if not isinstance(inner.layout_det_model, GivenLayout):
        inner.layout_det_model = GivenLayout()
    out = [None] * len(boxes)
    for _ in range(3):  # dropped boxes are read on their own
        todo = [i for i, content in enumerate(out) if content is None]
        if not todo:
            break
        inner.layout_det_model.boxes = [
            {"cls_id": 0, "label": boxes[i]["label"], "score": 1.0, "coordinate": [float(v) for v in boxes[i]["bbox"]]} for i in todo]
        res = next(iter(pipeline.predict(img.copy(), format_block_content=False)))
        answer = res.json["res"]  # a formula appears twice in the text of its block: here it comes from its own list
        formulas = {tuple(round(float(v)) for v in f["dt_polys"]): f["rec_formula"] for f in answer.get("formula_res_list") or []}
        for b in answer["parsing_res_list"]:
            near = min((i for i in todo if out[i] is None), default=None,
                       key=lambda i: sum(abs(v - w) for v, w in zip(b["block_bbox"], boxes[i]["bbox"])))
            if near is not None and all(abs(v - w) < 3 for v, w in zip(b["block_bbox"], boxes[near]["bbox"])):
                out[near] = formulas.get(tuple(round(v) for v in boxes[near]["bbox"])) or b.get("block_content") or ""
    return out


@app.post("/read")
def read_boxes(file: UploadFile, boxes: str = Form(), language: str = Form("it"), formula: str = Form("PP-FormulaNet_plus-S")):
    """boxes: JSON list of {label, bbox}. formula: name of the model that reads the formulas. Returns their contents in the same order."""
    global last
    img = cv2.imdecode(np.frombuffer(file.file.read(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(415, "Invalid image")
    with lock:
        try:
            return {"contents": read(load(language, formula), img, json.loads(boxes))}
        except Exception as e:
            raise HTTPException(500, f"{type(e).__name__}: {e}") from e
        finally:
            last = time.time()
