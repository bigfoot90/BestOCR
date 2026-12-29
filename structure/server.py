"""PP-StructureV3 as an HTTP service. The pipeline is loaded at the first request.

The boxes come from the request: they are the ones confirmed by the user, the same for every model. The layout detector of the
pipeline is replaced by a stand-in that returns them, so tables, formulas and text are read where the user wants.

The models are downloaded when they are asked for, with the same requests of a llama.cpp server started without a model: the app
treats them alike.
"""
import asyncio
import ctypes
import gc
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from fastapi import Body, FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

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


# ---- Models ----
HOME = Path.home() / ".paddlex"
SIZES = {  # bytes of the models that the pipeline loads with the settings above, by their names in PaddleX
    "PP-DocBlockLayout": 129_936_646, "PP-DocLayout_plus-L": 130_407_871, "PP-LCNet_x1_0_table_cls": 6_866_523,
    "PP-OCRv5_server_det": 88_358_289, "RT-DETR-L_wired_table_cell_det": 129_947_392, "RT-DETR-L_wireless_table_cell_det": 129_948_130,
    "SLANeXt_wired": 365_753_977, "SLANet_plus": 8_007_690, "latin_PP-OCRv5_mobile_rec": 8_218_505}
FORMULAS = {"PP-FormulaNet-S": 238_399_241, "PP-FormulaNet_plus-S": 263_572_004, "PP-FormulaNet_plus-M": 624_417_432,
            "PP-FormulaNet_plus-L": 735_470_548, "PP-FormulaNet-L": 732_322_634, "UniMERNet": 1_643_918_632}
PARTS = {"PP-StructureV3": list(SIZES), **{name: [name] for name in FORMULAS}}  # what is asked for -> the models it is made of
SIZES |= FORMULAS
FETCH = "import sys; from paddlex.inference.utils.official_models import official_models as m; [m[name] for name in sys.argv[1:]]"
downloads = {}  # what is asked for -> the program that is downloading it, or has done it


def present(name):
    return all((HOME / "official_models" / part).exists() for part in PARTS[name])


def running(name):
    return name in downloads and downloads[name].poll() is None


def arriving(name):
    """Where a download is kept until each of its models is whole: PaddleX moves it from here."""
    return HOME / "arriving" / name


def known(name):
    return name if name in PARTS else (_ for _ in ()).throw(HTTPException(404, "Unknown model"))


def progress(name):
    """The bytes that have arrived. A file can disappear while it is looked at: it has just been moved."""
    def size(folder):
        total = 0
        for path in folder.rglob("*"):
            try:
                total += path.stat().st_size if path.is_file() else 0
            except OSError:
                pass
        return total

    total = sum(SIZES[part] for part in PARTS[name])
    return {"done": min(total, size(arriving(name)) + sum(SIZES[part] for part in PARTS[name] if (HOME / "official_models" / part).exists())), "total": total}


@app.get("/models")
def models():
    state = lambda name: "downloading" if running(name) else "unloaded" if present(name) else "incomplete"
    return {"data": [{"id": name, "status": {"value": state(name)}} for name in PARTS]}


@app.post("/models")
def download(model: str = Body(embed=True)):
    if not running(known(model)):
        shutil.rmtree(arriving(model), ignore_errors=True)  # left by a download that was stopped
        arriving(model).mkdir(parents=True)
        # A program of its own can be stopped at any time, and gives back all its memory.
        downloads[model] = subprocess.Popen([sys.executable, "-c", FETCH, *PARTS[model]], env={**os.environ, "TMPDIR": str(arriving(model))})
    return {"success": True}


@app.post("/models/unload")
def stop(model: str = Body(embed=True)):
    """Stops a download. The models that are already whole are kept."""
    if running(known(model)):
        downloads[model].kill()
        downloads[model].wait()
        shutil.rmtree(arriving(model), ignore_errors=True)
    return {"success": True}


@app.get("/models/sse")
def follow():
    told = [p for p in downloads.values() if p.poll() is not None]  # ended before

    async def events():
        while True:
            yield ": here\n\n"
            for name, program in list(downloads.items()):
                if program in told:
                    continue
                if program.poll() is None:
                    event = {"event": "download_progress", "data": {"progress": {name: progress(name)}}}
                else:
                    told.append(program)
                    event = {"event": "download_finished" if present(name) else "download_failed"}
                yield f"data: {json.dumps({'model': name, **event})}\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(events(), media_type="text/event-stream")


# ---- Reading ----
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
def read_boxes(file: UploadFile, boxes: str = Form(), language: str = Form("it"), formula: str = Form("PP-FormulaNet-S")):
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
