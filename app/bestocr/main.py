import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager, contextmanager
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit

import cv2
from fastapi import FastAPI, Form, HTTPException, Path, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import boxes, config, content, engine, export, imaging, layout, pages, render, servers, verify
from .messages import msg

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
MIME = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "doc": "application/msword", "pdf": "application/pdf", "zip": "application/zip",
        "md": "text/markdown; charset=utf-8", "json": "application/json"}


@asynccontextmanager
async def life(_):
    engine.load_all()
    engine.start_queue()
    yield


app = FastAPI(title="BestOCR", lifespan=life)


@app.middleware("http")
async def guard(request: Request, call_next):
    # An external site open in the same browser must not be able to use the app.
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": msg("origin_not_allowed")}, 403)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' blob: data:; "
                                            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
    return r


def fail(status, key, **args):
    raise HTTPException(status, msg(key, **args))


@contextmanager
def usable():
    """The errors of the servers of the models, as answers of the API."""
    try:
        yield
    except servers.Unreachable as e:
        raise HTTPException(503, e.message) from e
    except servers.ModelError as e:
        raise HTTPException(409, e.message) from e


def get_doc(i):
    return engine.DOCS.get(i) or fail(404, "document_not_found")


def get_run(i):
    return engine.RUNS.get(i) or fail(404, "run_not_found")


def get_done(i):
    r = get_run(i)
    return r if r["status"] == "done" else fail(409, "run_not_done")


def get_boxed(i):
    """Completed result made from the boxes: only this can be compared with the original."""
    r = get_done(i)
    return fail(409, "content_only") if engine.whole(r) else r


def get_composed(i):
    """Result as saved after the last complete step: the descriptions may still be on their way."""
    r = get_run(i)
    if r["status"] != "done" and not r.get("composed"):
        fail(409, "run_not_done")
    r = json.loads((engine.run_dir(r) / "run.json").read_text("utf-8"))
    engine.settle(r)
    return r


def get_layout(i):
    get_doc(i)
    return boxes.LAYOUTS.get(i) or fail(404, "layout_not_found")


def get_page(i, n):
    """Layout of a document, once its page n has been analysed."""
    lay = get_layout(i)
    return lay if 1 <= n <= len(lay["pages"]) else fail(404, "page_not_found")


def check_sheet(name):
    try:
        pages.sheet_size(name)
    except ValueError:
        fail(422, "sheet_not_valid")
    return name


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def conf():
    seen = servers.look_at([m for group in config.lists().values() for m in group.values()])

    def model(group, m):
        """up: its server answers. ready: the model can be used. pulls: it can be downloaded from here."""
        url, name = (m["url"], m["model"]) if m.get("model") else (None, m.get("name"))
        if url:
            server = seen.get(url)
            up, there, pulls = server is not None, server is not None and servers.find(m, server) is not None, server is not None and server.pulls
        else:  # what runs without a server is always there, but the layout models have to arrive
            up, there, pulls = True, group != "layouts" or layout.path_of(m).exists(), group == "layouts"
        return {"id": m["id"], "list": group, "name": m.get("name"), "kind": m.get("kind"), "engine": m.get("engine"), "page": bool(m.get("page")),
                "size_gb": m["size_mb"] / 1000 if "size_mb" in m else m.get("size_gb"), "ref": m.get("ref") or name, "server": url and config.shown(url),
                "up": up, "ready": there, "pulls": pulls, "pull": servers.pulls.get((url, name))}

    return {"dmr": seen.get(config.DMR_URL, True) is not None, "dmr_url": config.DMR_URL, "problems": config.PROBLEMS, "locale": config.LOCALE,
            **{name: [model(name, m) for m in group.values()] for name, group in _groups().items()},
            "groups": [{"id": k, "color": c, "types": types} for k, (c, types) in config.GROUPS.items()],
            "languages": list(config.LANGUAGES), "default_dpi": config.DPI, "sheets": config.SHEETS}


Group = Literal["layouts", "models", "formulas", "descriptors", "deciders", "similarities"]


def _groups():
    return {"layouts": config.LAYOUTS, **config.lists()}


def _listed(group, mid):
    """A model of one of the lists of /api/config: the same one may be on different servers in two of them."""
    return next((m for m in _groups()[group].values() if m["id"] == mid and (m.get("model") or group == "layouts")), None) or fail(404, "model_not_found")


@app.post("/api/{group}/{mid}/pull")
def pull(group: Group, mid: str):
    spec = _listed(group, mid)
    with usable():
        return layout.pull(spec) if group == "layouts" else servers.pull(spec)


@app.delete("/api/{group}/{mid}/pull")
def stop_pull(group: Group, mid: str):
    servers.stop(_listed(group, mid))
    return {"ok": True}


@app.post("/api/documents")
def upload(file: UploadFile, sheet: Annotated[str, Form()] = config.SHEET):
    check_sheet(sheet)
    name = re.sub(r"[\x00-\x1f/\\]", "_", file.filename or "document")[-150:]
    did = uuid.uuid4().hex[:12]
    d = engine.doc_dir(did)
    d.mkdir(parents=True)
    path, size = d / "original", 0
    try:
        with open(path, "wb") as f:
            while chunk := file.file.read(1 << 20):
                size += len(chunk)
                if size > config.MAX_UPLOAD_MB << 20:
                    fail(413, "file_too_large", mb=config.MAX_UPLOAD_MB)
                f.write(chunk)
        with open(path, "rb") as f:
            head = f.read(8)
        if not (head.startswith(b"%PDF-") or head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff")):
            fail(415, "format_not_supported")
        try:
            count = imaging.page_count(path)
        except Exception:
            fail(422, "file_unreadable")
        if count > config.MAX_PAGES:
            fail(413, "too_many_pages", pages=config.MAX_PAGES)
    except HTTPException:
        path.unlink(missing_ok=True)
        d.rmdir()
        raise
    doc = {"id": did, "name": name, "file": "original", "size": size, "pages": count, "created": time.time(),
           "resolution": engine.safe_resolution(path, sheet)}
    engine.save_doc(doc)
    engine.DOCS[did] = doc
    return doc


def _summary(r):
    return {k: r.get(k) for k in ("id", "doc", "model", "model_name", "options", "status", "phase", "progress", "created",
                                  "metrics", "error", "warnings", "layout_model", "hidden", "composed", "boxes")} \
        | {"undescribed": 0 if engine.active(r) else engine.undescribed(r)}


def _state(lay):
    """Layout without its pages. boxes: signature to tell which results were made with the present boxes."""
    return {**{k: lay[k] for k in ("doc", "options", "status", "phase", "progress", "model", "warnings", "error")},
            "ready": len(lay["pages"]), "boxes": boxes.signature(lay)}


def _page(p):
    return {**{k: p[k] for k in ("n", "w", "h", "dpi", "angle", "turn", "cut", "whole", "image", "blocks", "columns")}, "edited": p.get("edited", False)}


@app.get("/api/documents")
def docs():
    return [{**d, "layout": boxes.LAYOUTS.get(d["id"]) and _state(boxes.LAYOUTS[d["id"]]), "runs": [_summary(r) for r in sorted(engine.RUNS.values(), key=lambda r: r["created"]) if r["doc"] == d["id"]]}
            for d in sorted(engine.DOCS.values(), key=lambda d: -d["created"])]


@app.delete("/api/documents/{i}")
def remove(i: str):
    get_doc(i)
    engine.delete_doc(i)
    return {"ok": True}


@app.get("/api/documents/{i}/preview/{n}")
def preview(i: str, n: int):
    d = get_doc(i)
    if not 1 <= n <= d["pages"]:
        fail(404, "page_not_found")
    return Response(imaging.preview(engine.doc_dir(i) / d["file"], n - 1), media_type="image/jpeg")


class LayoutOptions(BaseModel):
    dpi: int = Field(config.DPI, ge=72, le=600)
    language: Literal[tuple(config.LANGUAGES)] = "it"
    layout: str = ""  # the first of the list
    sheet: str = config.SHEET


@app.post("/api/documents/{i}/layout")
def detect(i: str, o: LayoutOptions):
    """Straightens the pages and looks for the boxes. Corrections made before are lost."""
    get_doc(i)
    check_sheet(o.sheet)
    if (old := boxes.LAYOUTS.get(i)) and boxes.active(old):
        fail(409, "layout_busy")
    return _state(engine.detect(i, {**o.model_dump(), "layout": config.layout(o.layout)["id"]}))


@app.get("/api/documents/{i}/layout")
def layout_state(i: str):
    lay = get_layout(i)
    return {**_state(lay), "pages": [_page(p) for p in list(lay["pages"])]}


@app.post("/api/documents/{i}/layout/cancel")
def layout_stop(i: str):
    if boxes.active(get_layout(i)):
        engine.cancel(i)
    return {"ok": True}


class Box(BaseModel):
    id: str = Field(max_length=40)
    type: Literal[tuple(config.TYPES)]
    bbox: tuple[float, float, float, float]

    @field_validator("bbox")
    @classmethod
    def finite(cls, v):
        if not all(abs(x) < 1e6 for x in v):
            raise ValueError("coordinates out of range")
        return v


class Boxes(BaseModel):
    blocks: list[Box] = Field(max_length=1000)


@app.put("/api/documents/{i}/layout/pages/{n}")
def edit_page(i: str, n: int, new: Boxes):
    """Boxes of a page as corrected by the user."""
    lay = get_page(i, n)
    if len({b.id for b in new.blocks}) < len(new.blocks):
        fail(422, "box_repeated")
    page = boxes.replace(lay, n, [b.model_dump() for b in new.blocks])
    return {"boxes": boxes.signature(lay), "page": _page(page)}


class Again(BaseModel):
    turn: int | None = Field(None, ge=0, le=3)  # quarter turns clockwise, None: found by the app
    cut: bool = True  # False: the whole image, with what is around the sheet


@app.post("/api/documents/{i}/layout/pages/{n}/detect")
def detect_page(i: str, n: int, o: Again):
    lay = get_page(i, n)
    if boxes.active(lay):
        fail(409, "layout_busy")
    return _state(engine.detect_page(i, n, o.turn, o.cut))


@app.get("/api/documents/{i}/layout/pages/{n}.png")
def layout_image(i: str, n: int):
    get_page(i, n)
    return FileResponse(boxes.image(i, n))


@app.get("/api/documents/{i}/layout/thumbs/{n}.jpg")
def layout_thumb(i: str, n: int):
    get_page(i, n)
    return Response(boxes.thumbnail(i, n), media_type="image/jpeg")


class Options(BaseModel):
    model: str = next(iter(config.MODELS))
    descriptions: bool = True
    descriptor: str = config.DESCRIPTOR["ref"]
    decider: str = config.DECIDER["ref"]  # looks for the captions of the pictures to describe
    similarity: str = config.SIMILARITY["id"]  # how the words are checked
    tables: str = ""  # with the classic OCR only: the model that reads tables and formulas, one of the same list. Empty: they stay pictures
    formula: str = ""  # with PP-StructureV3 only. Empty: the first of the list
    comparison: bool = False  # made for the comparison: it does not replace the result on screen
    mode: Literal["faithful", "content"] = "faithful"  # content: whole pages, only their Markdown


class Reference(BaseModel):
    text: str = Field(max_length=2_000_000)


@app.post("/api/documents/{i}/runs")
def process(i: str, o: Options):
    """Reads the document with a model: its boxes, once they are all found, or its whole pages, as soon as they are ready."""
    lay, whole = get_layout(i), o.mode == "content"
    if lay["status"] != "done" and not (whole and boxes.active(lay)):
        fail(409, "layout_not_done")
    if not whole and not any(p["blocks"] for p in lay["pages"]):
        fail(409, "no_boxes")
    spec = config.MODELS.get(o.model) or fail(404, "model_not_found")
    if whole and not spec.get("page"):
        fail(422, "model_needs_boxes", model=spec["name"])
    other = spec
    if spec["engine"] == "ocr" and o.tables:
        other = config.MODELS.get(o.tables) or fail(404, "model_not_found")
    if o.formula not in config.FORMULAS:
        o.formula = next(iter(config.FORMULAS))
    with usable():
        servers.require(other)
        if other["engine"] == "structure":
            servers.require(config.formula(o.formula, other))
    return _summary(engine.start(i, o.model, o.model_dump(exclude={"model"})))


@app.get("/api/runs/{i}")
def run(i: str):
    r = get_run(i)
    ids = {b["id"] for p in r["pages"] for b in engine.pictures(p)}
    known = lambda blocks: [{k: v for k, v in b.items() if k not in ("desc_made", "desc_doubt", "caption_made")} | {"picture": b["id"] in ids} for b in blocks]
    return {**_summary(r), "pages": [{k: p[k] for k in ("n", "w", "h", "dpi", "angle", "image", "columns")}
                                     | {"ready": p.get("ready", True), "seen": engine.seen(p), "compare": p.get("compare"), "blocks": known(p["blocks"]), "figures": known(p.get("figures", []))} for p in r["pages"]]}


def get_describable(i, ref=None, seeker=None, ids=None, write=True):
    """Result whose descriptions can change. The models that write them and look for the captions have to be there only if they have something to do."""
    r = get_run(i)
    if not r["composed"] and not engine.active(r):
        fail(409, "run_not_done")
    spec, other = config.DESCRIPTORS.get(ref) or engine.descriptor(r), config.DECIDERS.get(seeker)
    again = other is not None and other is not engine.decider(r) and not engine.whole(r)
    needed = [spec] * engine.lacking(r, spec["ref"], ids, again) + [other] * again if write else []
    with usable():
        for m in needed:
            servers.require(m)
    return r


class Descriptions(BaseModel):
    descriptions: bool
    descriptor: str | None = None  # None: the same as before
    decider: str | None = None


@app.put("/api/runs/{i}/descriptions")
def descriptions(i: str, o: Descriptions):
    """Describes every picture that needs it, or takes off the descriptions added in this way. The text is not read again."""
    r = get_describable(i, o.descriptor, o.decider, write=o.descriptions)
    engine.set_descriptions(r, o.descriptions, o.descriptor, o.decider)
    return _summary(r)


class Pictures(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=1000)
    describe: bool


@app.post("/api/runs/{i}/pictures")
def pictures(i: str, o: Pictures):
    """Describes some pictures, or takes their description off."""
    r = get_describable(i, ids=o.ids, write=o.describe)
    if set(o.ids) - {b["id"] for p in r["pages"] for b in engine.pictures(p)}:
        fail(422, "not_a_picture")
    engine.set_pictures(r, set(o.ids), o.describe)
    return _summary(r)


@app.post("/api/runs/{i}/reference")
def reference(i: str, ref: Reference):
    r = get_boxed(i)
    res = verify.against_reference(r["pages"], ref.text) or fail(422, "reference_empty")
    r["metrics"].update(cer=res["cer"], wer=res["wer"])
    engine.save(r)
    return res


class Check(BaseModel):
    hidden: list[str] = Field([], max_length=len(config.TYPES))
    similarity: str | None = None  # None: the same as before


@app.post("/api/runs/{i}/verify")
def check(i: str, c: Check):
    r = get_boxed(i)
    if bad := set(c.hidden) - set(config.TYPES):
        fail(422, "unknown_type", type=sorted(bad)[0])
    engine.recheck(r, set(c.hidden), c.similarity)
    return _summary(r)


@app.get("/api/runs/{i}/compare/{n}/{view}.jpg")
def compare_image(i: str, n: int, view: Annotated[str, Path(pattern=r"^(original|result|overlay|missing-\d+)$")]):
    p = engine.run_dir(get_run(i)) / f"compare-{n}-{view}.jpg"
    return FileResponse(p, headers={"Cache-Control": "no-cache"}) if p.exists() else fail(404, "comparison_not_found")


@app.post("/api/runs/{i}/cancel")
def stop(i: str):
    if engine.active(get_run(i)):
        engine.cancel(i)
    return {"ok": True}


@app.get("/api/runs/{i}/pages/{n}.png")
def page_image(i: str, n: int):
    p = engine.run_dir(get_run(i)) / f"page-{n}.png"
    return FileResponse(p) if p.exists() else fail(404, "page_not_found")


@app.get("/api/runs/{i}/crops/{b}.png")
def crop(i: str, b: str):
    r = get_run(i)
    for p in r["pages"]:
        for x in p["blocks"] + p.get("figures", []):
            if x["id"] == b:
                img = cv2.imread(str(engine.run_dir(r) / f"page-{p['n']}.png"))
                return Response(imaging.png(imaging.crop(img, x["bbox"], 4)), media_type="image/png")
    fail(404, "block_not_found")


@app.get("/api/runs/{i}/pages/{n}.html")
def formatted(i: str, n: int):
    r = get_run(i)
    p = next((p for p in r["pages"] if p["n"] == n), None) or fail(404, "page_not_found")
    if not p.get("ready", True):
        p = engine.preview(p)
    return Response(content.page_html(p) if engine.whole(r) else render.page_html(p, f"/api/runs/{i}/crops/"), media_type="text/html")


@app.get("/api/runs/{i}/markdown")
def md(i: str):
    r = get_run(i)
    return render.markdown_pages({**r, "pages": [p if p.get("ready", True) else {**p, "blocks": []} for p in r["pages"]]})  # the others are still being written


@app.get("/api/runs/{i}/download/{fmt}")
def download(i: str, fmt: str):
    r = get_composed(i)
    rdir = engine.run_dir(r)
    if engine.whole(r) and fmt not in ("markdown", "json"):
        fail(409, "content_only")
    try:
        if fmt == "markdown":
            if any(render.needs_crop(b) for p in r["pages"] for b in p["blocks"]):
                data, ext = export.markdown_zip(r, rdir), "zip"
            else:
                data, ext = render.markdown(r).encode(), "md"
        elif fmt in ("docx", "doc", "pdf"):
            data, ext = export.docx(r, rdir), "docx"
            if fmt != "docx":
                data, ext = export.office(data, fmt, r["pages"]), fmt
        elif fmt == "json":
            data, ext = json.dumps(run(i), ensure_ascii=False, indent=1).encode(), "json"
        else:
            fail(404, "format_not_available")
    except export.ExportError as e:
        raise HTTPException(500, e.message) from e
    stem = engine.DOCS[r["doc"]]["name"].rsplit(".", 1)[0]
    return Response(data, media_type=MIME[ext], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{stem} - {r['model']}.{ext}', safe='')}"})


app.mount("/", StaticFiles(directory=config.STATIC, html=True))
