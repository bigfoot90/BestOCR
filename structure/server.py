"""PP-StructureV3 as an HTTP service. The pipeline is loaded at the first request."""
import gc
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


def load(lang):
    global pipe, loaded
    key = "it" if lang in LATIN else lang
    if pipe is None or loaded != key:
        pipe = None
        gc.collect()
        from paddleocr import PPStructureV3
        pipe = PPStructureV3(
            lang=key, device="cpu",
            cpu_threads=int(os.environ.get("THREADS", "4")),
            formula_recognition_model_name=os.environ.get("FORMULA_MODEL", "PP-FormulaNet_plus-S"),
            use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False,
            use_chart_recognition=False)
        loaded = key
    return pipe


def reaper():
    """Frees the RAM when the service is not used."""
    global pipe
    while True:
        time.sleep(30)
        with lock:
            if pipe is not None and time.time() - last > IDLE:
                pipe = None
                gc.collect()


threading.Thread(target=reaper, daemon=True).start()


@app.get("/health")
def health():
    return {"status": "ok", "loaded": pipe is not None}


@app.post("/analyze")
def analyze(file: UploadFile, language: str = Form("it")):
    global last
    img = cv2.imdecode(np.frombuffer(file.file.read(), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(415, "Invalid image")
    with lock:
        try:
            res = next(iter(load(language).predict(img, format_block_content=False)))
        except Exception as e:
            raise HTTPException(500, f"{type(e).__name__}: {e}") from e
        finally:
            last = time.time()
    d = res.json["res"]
    scores = {tuple(round(v) for v in b["coordinate"]): b["score"] for b in d.get("layout_det_res", {}).get("boxes", [])}
    blocks = []
    for b in d["parsing_res_list"]:
        box = [float(v) for v in b["block_bbox"]]
        blocks.append({"label": b["block_label"], "bbox": box, "content": b.get("block_content") or "",
                       "score": scores.get(tuple(round(v) for v in box))})
    return {"blocks": blocks}
