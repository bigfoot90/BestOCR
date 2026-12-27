import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit

import cv2
from fastapi import FastAPI, HTTPException, Path, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, dmr, engine, export, imaging, layout, render, similarity, verify
from .messages import msg

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
MIME = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "doc": "application/msword", "pdf": "application/pdf", "zip": "application/zip",
        "md": "text/markdown; charset=utf-8", "json": "application/json"}


@asynccontextmanager
async def life(_):
    engine.load_all()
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


def get_doc(i):
    return engine.DOCS.get(i) or fail(404, "document_not_found")


def get_run(i):
    return engine.RUNS.get(i) or fail(404, "run_not_found")


def get_done(i):
    r = get_run(i)
    return r if r["status"] == "done" else fail(409, "run_not_done")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def conf():
    tags = dmr.available()

    def model(m):
        ref = m.get("ref")
        return {"id": m.get("id"), "name": m["name"], "engine": m.get("engine", "dmr"), "size_gb": m.get("size_gb"),
                "ref": ref, "ready": not ref or dmr.has(ref, tags), "pull": dmr.pulls.get(ref)}

    return {"dmr": tags is not None, "dmr_url": config.DMR_URL, "locale": config.LOCALE,
            "models": [model(m) for m in config.MODELS.values()],
            "helpers": {k: {**model(m), "id": k} for k, m in config.HELPERS.items()},
            "groups": [{"id": k, "color": c, "types": types} for k, (c, types) in config.GROUPS.items()],
            "layouts": [{"id": k, "name": v[0]} for k, v in layout.MODELS.items()],
            "default_layout": config.LAYOUT if config.LAYOUT in layout.MODELS else "v4",
            "languages": list(config.LANGUAGES), "default_dpi": config.DPI,
            "similarity": config.SIMILARITY, "jev_threshold": similarity.SAME}


@app.post("/api/models/{mid}/pull")
def pull(mid: str):
    spec = config.HELPERS.get(mid) or config.MODELS.get(mid)
    if not spec or not spec.get("ref"):
        fail(404, "model_not_found")
    if dmr.available() is None:
        fail(503, "dmr_unreachable", detail=config.DMR_URL)
    dmr.pull(spec["ref"])
    return dmr.pulls[spec["ref"]]


@app.post("/api/documents")
def upload(file: UploadFile):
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
            pages = imaging.page_count(path)
        except Exception:
            fail(422, "file_unreadable")
        if pages > config.MAX_PAGES:
            fail(413, "too_many_pages", pages=config.MAX_PAGES)
    except HTTPException:
        path.unlink(missing_ok=True)
        d.rmdir()
        raise
    doc = {"id": did, "name": name, "file": "original", "size": size, "pages": pages, "created": time.time(), "resolution": engine.safe_resolution(path)}
    (d / "doc.json").write_text(json.dumps(doc, ensure_ascii=False), "utf-8")
    engine.DOCS[did] = doc
    return doc


def _summary(r):
    return {k: r.get(k) for k in ("id", "doc", "model", "model_name", "options", "status", "phase", "progress", "created",
                                  "metrics", "error", "warnings", "layout_model", "context", "hidden")}


@app.get("/api/documents")
def docs():
    return [{**d, "runs": [_summary(r) for r in sorted(engine.RUNS.values(), key=lambda r: r["created"]) if r["doc"] == d["id"]]}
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


class Options(BaseModel):
    model: str = "paddleocr-vl"
    dpi: int = Field(config.DPI, ge=72, le=400)
    language: Literal[tuple(config.LANGUAGES)] = "it"
    descriptions: bool = True
    layout: str = Field("v4", pattern="^v[34]$")
    comparison: bool = False  # made for the comparison: it does not replace the result on screen


class Reference(BaseModel):
    text: str = Field(max_length=2_000_000)


@app.post("/api/documents/{i}/runs")
def process(i: str, o: Options):
    get_doc(i)
    spec = config.MODELS.get(o.model) or fail(404, "model_not_found")
    if spec["engine"] == "dmr":
        tags = dmr.available()
        if tags is None:
            fail(503, "dmr_unreachable", detail=config.DMR_URL)
        if not dmr.has(spec["ref"], tags):
            fail(409, "model_missing", model=spec["name"])
    return _summary(engine.start(i, o.model, o.model_dump(exclude={"model"})))


@app.get("/api/runs/{i}")
def run(i: str):
    r = get_run(i)
    pages = [{k: p[k] for k in ("n", "w", "h", "dpi", "angle", "blocks", "columns")} | {"ready": p.get("ready", True), "compare": p.get("compare")} for p in r["pages"]]
    return {**_summary(r), "pages": pages}


@app.post("/api/runs/{i}/reference")
def reference(i: str, ref: Reference):
    r = get_done(i)
    res = verify.against_reference(r["pages"], ref.text) or fail(422, "reference_empty")
    r["metrics"].update(cer=res["cer"], wer=res["wer"])
    engine.save(r)
    return res


class Check(BaseModel):
    hidden: list[str] = Field([], max_length=len(config.TYPES))


@app.post("/api/runs/{i}/verify")
def check(i: str, c: Check):
    r = get_done(i)
    if bad := set(c.hidden) - set(config.TYPES):
        fail(422, "unknown_type", type=sorted(bad)[0])
    engine.recheck(r, set(c.hidden))
    return _summary(r)


@app.get("/api/runs/{i}/compare/{n}/{view}.jpg")
def compare_image(i: str, n: int, view: Annotated[str, Path(pattern=r"^(original|result|overlay|missing-\d+)$")]):
    p = engine.run_dir(get_run(i)) / f"compare-{n}-{view}.jpg"
    return FileResponse(p, headers={"Cache-Control": "no-cache"}) if p.exists() else fail(404, "comparison_not_found")


@app.post("/api/runs/{i}/cancel")
def stop(i: str):
    get_run(i)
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
        for x in p["blocks"]:
            if x["id"] == b:
                img = cv2.imread(str(engine.run_dir(r) / f"page-{p['n']}.png"))
                return Response(imaging.png(imaging.crop(img, x["bbox"], 4)), media_type="image/png")
    fail(404, "block_not_found")


@app.get("/api/runs/{i}/pages/{n}.html")
def formatted(i: str, n: int):
    r = get_run(i)
    p = next((p for p in r["pages"] if p["n"] == n), None) or fail(404, "page_not_found")
    return Response(render.page_html(p, f"/api/runs/{i}/crops/"), media_type="text/html")


@app.get("/api/runs/{i}/markdown", response_class=PlainTextResponse)
def md(i: str):
    return render.markdown(get_run(i))


@app.get("/api/runs/{i}/download/{fmt}")
def download(i: str, fmt: str):
    r = get_done(i)
    rdir = engine.run_dir(r)
    try:
        if fmt == "markdown":
            if any(render.needs_crop(b) for p in r["pages"] for b in p["blocks"]):
                data, ext = export.markdown_zip(r, rdir), "zip"
            else:
                data, ext = render.markdown(r).encode(), "md"
        elif fmt in ("docx", "doc", "pdf"):
            data, ext = export.docx(r, rdir), "docx"
            if fmt != "docx":
                data, ext = export.office(data, fmt), fmt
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
