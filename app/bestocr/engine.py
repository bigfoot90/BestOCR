"""Processing queue: one job at a time, so that jobs do not compete for the CPU cores.

A document goes through two kinds of job: the layout (boxes.py), then one run for each OCR model, all with the same boxes.
"""
import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
from functools import partial

import httpx

from . import boxes, captions, compare, config, content, dmr, formatting, imaging, layout, pages, recon, similarity, textfmt
from .messages import AppError, msg

log = logging.getLogger("bestocr")
RUNS = {}
DOCS = {}
_q = queue.Queue()
_cancel = set()
_save_lock = threading.Lock()

DESCRIBE = (
    "Write the caption of an element of a scanned document, in Italian. {context}\n"
    "Write {length}. Start directly with the subject: never write \"L'immagine mostra\", \"Il grafico mostra\" or similar. "
    "Do not comment on the background, the legibility or the quality of the scan. Do not identify people.\n{answer}")
ANSWER = "Answer with the caption only, entirely in Italian."
ANSWER_WITH_TYPE = ("Answer with two lines and nothing else:\nTYPE: a single word among image, chart, signature, stamp, logo\n"
                    "DESCRIPTION: the caption, entirely in Italian")
# Type -> what the element is, and the caption wanted. The examples in Italian fix style and language.
CAPTION = {
    "image": ("The element is an image.",
              "one or two sentences on the subject, its colours and what surrounds it, "
              "such as 'Facciata di un palazzo giallo con persiane verdi, affacciata su una piazza alberata'"),
    "chart": ("The element is a chart.",
              "one or two sentences: kind of chart, title, unit of measure, which item is the highest and which is the lowest, "
              'such as "Grafico a linee Vendite annuali, in euro: il massimo è nel 2021, il minimo nel 2019"'),
    "signature": ("The element is a handwritten signature: do not guess the name.",
                  'a few words, such as "Firma a mano in inchiostro nero"'),
    "stamp": ('The element is an ink stamp, in Italian "timbro".',
              "one short phrase with colour, shape and all its words copied exactly, "
              'such as "Timbro blu rettangolare con la scritta PAGATO - COMUNE DI ROMA"'),
    "formula": ("The element is a formula.",
                "one sentence that says in words what the formula computes and with which operations, "
                'such as "Calcola A come prodotto di pi greco per il quadrato di r"'),
    "table": ("The element is a table.", "one or two sentences on what the table contains, with its column headings"),
}
# With the data of the chart in a table, small models would only contradict it.
CAPTION_BESIDE_DATA = {**CAPTION, "chart": ("The element is a chart. Its numbers are given separately.",
                                            "one short sentence with the kind of chart, its title and what it compares, without numbers and without "
                                            'saying which item is the highest or the lowest, such as "Grafico a linee Vendite annuali, in euro, per negozio"')}
RETYPED = {"chart", "signature", "stamp"}  # an image that turns out to be one of these is captioned as such


def load_all():
    config.DATA.mkdir(parents=True, exist_ok=True)
    for f in config.DATA.glob("*/doc.json"):
        try:
            d = json.loads(f.read_text("utf-8"))
            if "resolution" not in d:  # documents uploaded with an earlier version
                d["resolution"] = safe_resolution(f.parent / d.get("file", "original"), config.SHEET)
            DOCS[d["id"]] = d
            if (f.parent / "layout.json").exists():
                boxes.load(f.parent / "layout.json")
            for g in f.parent.glob("runs/*/run.json"):
                r = json.loads(g.read_text("utf-8"))
                r["options"].setdefault("descriptor", config.DESCRIPTOR["ref"])  # results of earlier versions do not name it
                if r["status"] in ("queued", "running"):
                    r.update(status="error", error=msg("interrupted"))
                    settle(r)
                RUNS[r["id"]] = r
        except (ValueError, KeyError) as e:
            log.warning("Unreadable data in %s: %s", f, e)


def start_queue():
    """One thread only: the jobs are done in the order in which they are asked."""
    threading.Thread(target=_worker, daemon=True).start()


def safe_resolution(path, sheet):
    """Resolution of the file; if it cannot be read, no option is hidden."""
    try:
        return imaging.resolution(path, pages.sheet_size(sheet))
    except Exception as e:
        log.warning("Resolution not detected for %s: %s", path, e)
        return {"dpi": None, "estimated": False}


def doc_dir(doc_id):
    return config.DATA / doc_id


def save_doc(doc):
    (doc_dir(doc["id"]) / "doc.json").write_text(json.dumps(doc, ensure_ascii=False), "utf-8")


def run_dir(run):
    return doc_dir(run["doc"]) / "runs" / run["id"]


def save(run):
    with _save_lock:
        d = run_dir(run)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "run.tmp"
        tmp.write_text(json.dumps(run, ensure_ascii=False), "utf-8")
        tmp.replace(d / "run.json")


def detect(doc_id, options):
    """Queues the search of the boxes. Any previous correction is lost."""
    _stop_all(doc_id)
    doc = DOCS[doc_id]
    if doc["resolution"]["estimated"]:  # from the size of the sheet, which may have changed
        doc["resolution"] = safe_resolution(doc_dir(doc_id) / doc["file"], options["sheet"])
        save_doc(doc)
    lay = boxes.create(doc_id, options)
    _q.put(("layout", doc_id, None))
    return lay


def detect_page(doc_id, n, turn, cut):
    """Queues a single page, turned or uncut as asked."""
    lay = boxes.LAYOUTS[doc_id]
    lay.update(status="queued", phase=msg("queued"), progress=0)
    _q.put(("layout", doc_id, (n, turn, cut)))
    return lay


def _stop_all(doc_id):
    for r in RUNS.values():
        if r["doc"] == doc_id and r["status"] in ("queued", "running"):
            cancel(r["id"])


def start(doc_id, model, options):
    """Queues the recognition of a document. A new main result stops what is still going on for it.

    The boxes are the confirmed ones. With mode "content" they are not needed, so the pages may still be in preparation."""
    lay = boxes.LAYOUTS[doc_id]
    if not options["comparison"]:
        _stop_all(doc_id)
    run = {"id": uuid.uuid4().hex[:12], "doc": doc_id, "model": model, "model_name": config.MODELS[model]["name"],
           "options": {**lay["options"], **options}, "boxes": None, "layout_model": None,
           "status": "queued", "composed": False, "phase": msg("queued"), "progress": 0, "created": time.time(),
           "pages": [], "metrics": {}, "error": None, "warnings": []}
    run_dir(run).mkdir(parents=True, exist_ok=True)
    if not whole(run):
        _take_pages(run)
    RUNS[run["id"]] = run
    save(run)
    _q.put(("run", run["id"], None))
    return run


def whole(run):
    """Whether the pages are read whole, for their content only."""
    return run["options"].get("mode") == "content"


def _take_pages(run):
    """Gives a run the pages of its document as they are now."""
    doc_id, folder = run["doc"], run_dir(run)
    lay = boxes.LAYOUTS[doc_id]
    run.update(boxes=boxes.signature(lay), layout_model=lay["model"], pages=boxes.for_run(lay))
    for p in run["pages"]:
        source, target = boxes.image(doc_id, p["n"]), folder / f"page-{p['n']}.png"
        try:
            os.link(source, target)  # the same file: no space is taken
        except OSError:
            shutil.copyfile(source, target)


def recheck(run, hidden):
    """Queues the verification only, with the box types to leave out."""
    run.update(status="queued", phase=msg("verify_queued"), progress=0)
    _q.put(("check", run["id"], sorted(hidden)))


def cancel(job):
    """Stops a run or the layout of a document, given its id."""
    _cancel.add(job)


def delete_doc(doc_id):
    for r in [r for r in RUNS.values() if r["doc"] == doc_id]:
        cancel(r["id"])
        RUNS.pop(r["id"], None)
    DOCS.pop(doc_id, None)
    if (lay := boxes.LAYOUTS.pop(doc_id, None)) and boxes.active(lay):
        cancel(doc_id)
    shutil.rmtree(doc_dir(doc_id), ignore_errors=True)


def _worker():
    while True:
        kind, key, detail = _q.get()
        if kind == "layout":
            if key in boxes.LAYOUTS:
                _layout(boxes.LAYOUTS[key], detail)
        elif key in RUNS:
            _recheck(RUNS[key], detail) if kind == "check" else _run(RUNS[key])
        _cancel.discard(key)


def _guarded(job, work):
    """Runs a job and writes how it ended."""
    try:
        work()
        job.update(status="done", phase=msg("completed"), progress=100)
    except dmr.Cancelled:
        job.update(status="cancelled", phase=msg("cancelled"))
    except AppError as e:
        log.exception("Job failed")
        job.update(status="error", phase=msg("failed"), error=e.message)
    except Exception as e:
        log.exception("Job failed")
        job.update(status="error", phase=msg("failed"), error=msg("unexpected", detail=str(e) or type(e).__name__))


def _layout(lay, page):
    doc = DOCS[lay["doc"]]
    src, tick = doc_dir(doc["id"]) / doc["file"], lambda phase, p: _tick(lay, phase, p)
    lay.update(status="running", error=None)
    if page:
        n, turn, cut = page
        tick(msg("phase_page", page=n, pages=doc["pages"]), 10)
        try:
            boxes.detect_again(lay, src, n, turn, cut)
        except Exception as e:  # the other pages, and the old boxes of this one, are still good
            log.exception("Page %s not analysed again", n)
            lay["warnings"].append(msg("page_failed", page=n, detail=str(e) or type(e).__name__))
        lay.update(status="done", phase=msg("completed"), progress=100)
    else:
        _guarded(lay, lambda: boxes.detect(lay, src, doc["pages"], tick))
    boxes.save(lay)


def _run(run):
    if run["id"] in _cancel:
        run.update(status="cancelled", phase=msg("cancelled"))
    else:
        _guarded(run, lambda: (_read_pages if whole(run) else _process)(run))
    settle(run)
    if run["id"] in RUNS:
        save(run)


def settle(run):
    """No description is on its way any more."""
    for p in run.get("pages", []):
        for b in p["blocks"] + p.get("figures", []):
            b.pop("desc_pending", None)


def _recheck(run, hidden):
    run["status"] = "running"
    try:
        _verify(run, hidden, lambda phase, p: _tick(run, phase, p))
        run["metrics"].update(compare.summary(run["pages"]))
    except dmr.Cancelled:
        run["warnings"].append(msg("verify_cancelled"))
    run.update(status="done", phase=msg("completed"), progress=100)
    if run["id"] in RUNS:
        save(run)


def _tick(job, phase, p):
    job["phase"], job["progress"] = phase, int(p)
    if job.get("id", job["doc"]) in _cancel:
        raise dmr.Cancelled()


def _verify(run, hidden, tick):
    """Compares each rebuilt page with the original. An error here does not invalidate the recognition."""
    run["hidden"] = list(hidden)
    run["warnings"] = [w for w in run["warnings"] if not w["key"].startswith("verify_")]
    n = len(run["pages"])
    judge = _judge(run)
    for i, p in enumerate(run["pages"]):
        at = lambda k, m: tick(msg("phase_verify_jev", page=i + 1, pages=n, item=k + 1, items=m), 100 * (i + k / m) / n)
        tick(msg("phase_verify", page=i + 1, pages=n), 100 * i / n)
        try:
            p["compare"] = compare.compare_page(p, run_dir(run), hidden, judge and (lambda *a: judge(*a, at)))
        except dmr.Cancelled:
            raise
        except Exception as e:
            log.exception("Verification of page %s failed", p["n"])
            p["compare"] = None
            run["warnings"].append(msg("verify_failed", page=p["n"], detail=str(e)))


def _judge(run):
    """Function that asks the decision model, if SIMILARITY_METHOD=jev and the model is ready."""
    if config.SIMILARITY != "jev":
        return None
    if config.JUDGE:
        if not similarity.ready():
            run["warnings"].append(msg("judge_unreachable", model=config.JUDGE["name"], url=config.JUDGE["url"]))
            return None
        return partial(similarity.judge, similarity.by_judge)
    spec = config.DECIDER
    if not dmr.has(spec["ref"], dmr.available()):
        run["warnings"].append(msg("verify_jev_missing", model=spec["name"]))
        return None
    if note := dmr.configure(spec):
        run["warnings"].append(msg("verify_context", detail=note))
    return partial(similarity.judge, similarity.by_decision)


def _process(run):
    """Reads the confirmed boxes and rebuilds the pages. Then, with the document already available, verification and descriptions."""
    import cv2
    spec, opt = config.MODELS[run["model"]], run["options"]
    stop = lambda: run["id"] in _cancel
    t_start, n = time.perf_counter(), len(run["pages"])
    T = {"ocr": 0.0, "descriptions": 0.0, "verification": 0.0}
    run["status"] = "running"
    tick = lambda phase, p: _tick(run, phase, p)
    tick(msg("phase_prepare", model=spec["name"]), 0)
    _make_room(run)
    if spec["engine"] == "dmr":
        run["context"] = spec["context"]
        if note := dmr.configure(spec):
            run["warnings"].append(note)
    images = [run_dir(run) / f"page-{p['n']}.png" for p in run["pages"]]
    describe = opt["descriptions"] and dmr.has(descriptor(run)["ref"], dmr.available())
    known, told, run["reads"] = _known(run), _told(run) if opt["descriptions"] else {}, {}

    for i, page in enumerate(run["pages"]):
        img, blocks, t = cv2.imread(str(images[i])), page["blocks"], time.perf_counter()
        recon.attach_lines(blocks, page["lines"])
        for b in blocks:  # a box drawn where the classic OCR had seen nothing
            if not b.get("lines") and b["type"] not in config.DESCRIBED:
                b["lines"] = _lines_in(img, b["bbox"])
                page["lines"] += b["lines"]  # the search for additions needs them too
        keys = {b["id"]: _key(page, b, blocks) for b in blocks}
        todo = []
        for b in blocks:
            if b["type"] not in config.VISUAL and imaging.blank(img, b["bbox"]):
                b.update(status="failed", notes=[msg("blank_box")])  # a model can write something even about a blank paper
            elif old := known.get(keys[b["id"]]):
                b.update(old, reused=True)
            else:
                todo.append(b)
        if spec["engine"] == "structure":
            tick(msg("phase_structure", page=i + 1, pages=n), 100 * i / n)
            _structure(images[i], todo, opt["language"], blocks)
        else:
            for j, b in enumerate(todo):
                tick(msg("phase_block", page=i + 1, pages=n, item=j + 1, items=len(todo)), 100 * (i + j / len(todo)) / n)
                _recognize(spec, img, b, stop, blocks)
        for b in blocks:
            if b["status"] == "ok" and not b.get("notes"):
                run["reads"][keys[b["id"]]] = {k: b[k] for k in READ if k in b}
        T["ocr"] += time.perf_counter() - t
        _finish_page(img, page)
        _own_captions(page)
        _recall(page, told)
        if describe:
            for b in page["blocks"]:
                # Pictures that may have a caption on the sheet wait for the decision model: no loader until it is known.
                doubtful = b["type"] in ("image", "chart") and not b.get("caption") and captions.candidates(b, page["blocks"], page)
                if _no_description(page, b) is None and not doubtful and not b["description"]:
                    b["desc_pending"] = True
        page["ready"] = True  # can be looked at while the rest goes on
        save(run)

    run["composed"], run["metrics"] = True, metrics(run, T, time.perf_counter() - t_start)
    save(run)  # from here on it can be downloaded
    t = time.perf_counter()
    try:
        _verify(run, [], tick)
        T["verification"] = time.perf_counter() - t
        run["metrics"] = metrics(run, T, time.perf_counter() - t_start)
        save(run)
        if opt["descriptions"]:
            _describe_all(run, images, T, tick, stop)
    except dmr.Cancelled:
        if run["id"] not in RUNS:  # the document was deleted
            raise
        run["warnings"].append(msg("extras_cancelled"))  # the pages are complete: they are kept
    run["metrics"] = metrics(run, T, time.perf_counter() - t_start)


def _read_pages(run):
    """Content only: the model reads each page in one request. Then, with the Markdown already available, the pictures are described."""
    import cv2
    spec, opt, lay = config.MODELS[run["model"]], run["options"], boxes.LAYOUTS.get(run["doc"])
    if not lay or lay["status"] != "done":  # stopped by the user, or failed with an error of its own
        raise dmr.Cancelled()
    stop = lambda: run["id"] in _cancel
    t_start, T = time.perf_counter(), {"ocr": 0.0, "descriptions": 0.0}
    run["status"] = "running"
    tick = lambda phase, p: _tick(run, phase, p)
    _take_pages(run)
    n = len(run["pages"])
    for p in run["pages"]:
        content.prepare(p)
    tick(msg("phase_prepare", model=spec["name"]), 0)
    _make_room(run)
    run["context"] = spec["context"]
    if note := dmr.configure(spec):
        run["warnings"].append(note)
    known = {p["image"]: p for r in _others(run) if r["model"] == run["model"] for p in r["pages"] if p.get("ready") and p.get("whole_read")}
    images = [run_dir(run) / f"page-{p['n']}.png" for p in run["pages"]]
    told = _told_figures(run)
    for i, page in enumerate(run["pages"]):
        img, t = cv2.imread(str(images[i])), time.perf_counter()
        phase, expected = msg("phase_whole", page=i + 1, pages=n), max(80, sum(len(l["text"]) for l in page["lines"]) / 2.5)  # tokens
        tick(phase, 100 * i / n)
        if old := known.get(page["image"]):
            page.update({k: old[k] for k in ("markdown", "tokens", "gen_secs", "whole_read")}, reused=True)
        elif not imaging.blank(img, [0, 0, page["w"], page["h"]]):
            try:
                _read_page(run, spec, img, page, stop, lambda tokens: tick(phase, 100 * (i + min(0.95, tokens / expected)) / n))
            except dmr.Unreachable:
                raise
            except dmr.ModelError as e:
                run["warnings"].append(msg("page_not_read", page=page["n"], detail=e.message))
        T["ocr"] += time.perf_counter() - t
        if page.get("whole_read"):
            _check_page(run, page)
        for f in page["figures"] if opt["descriptions"] else []:
            f["description"] = told.get((page["image"], *f["bbox"]), "")
            if not f["description"]:
                f["desc_pending"] = True
        page["ready"] = True
        save(run)
    run["composed"], run["metrics"] = True, _content_metrics(run, T, time.perf_counter() - t_start)
    save(run)
    if opt["descriptions"]:
        try:
            _describe_figures(run, images, T, tick, stop)
        except dmr.Cancelled:
            if run["id"] not in RUNS:
                raise
            run["warnings"].append(msg("extras_cancelled"))
    run["metrics"] = _content_metrics(run, T, time.perf_counter() - t_start)


def _read_page(run, spec, img, page, stop, heard):
    r = dmr.chat({**spec, "pixels": spec["page"]["pixels"]}, img, spec["page"]["prompt"], 6000, stop, loops=dmr.endless, heard=heard)
    page.update(markdown=content.markdown(r["text"]), tokens=r["tokens"], gen_secs=round(r["gen_secs"], 3))
    if r["truncated"] or r["loop"]:
        run["warnings"].append(msg("page_cut", page=page["n"]))
    else:
        page["whole_read"] = True  # it can be used again


def _check_page(run, page):
    """Compares the Markdown with the quick reading made to find the boxes, and tells of the pages with large differences, all in one warning."""
    page["lost"], page["odd"] = (round(v, 3) for v in content.check(page))
    if doubtful := [str(p["n"]) for p in run["pages"] if p.get("lost", 0) > 0.15 or p.get("odd", 0) > 0.25]:
        run["warnings"] = [w for w in run["warnings"] if w["key"] != "pages_doubtful"] + [msg("pages_doubtful", pages=", ".join(doubtful))]


def _told_figures(run):
    """Descriptions by the same models already found for the same pictures: {(page image, *box): text}."""
    return {(p["image"], *f["bbox"]): f["description"] for r in _others(run) if descriptor(r) is descriptor(run) and r["model"] == run["model"]
            for p in r["pages"] for f in p.get("figures", []) if f["description"]}


def _describe_figures(run, images, T, tick, stop):
    """Every picture of the pages, also with a caption of its own: who has only the Markdown cannot see it. Of a chart, its data too."""
    import cv2
    todo = [(p, f) for p in run["pages"] for f in p["figures"] if not f["description"]]
    if not todo:
        return
    t, reader, spec = time.perf_counter(), config.MODELS[run["model"]], descriptor(run)
    if not dmr.has(spec["ref"], dmr.available()):
        run["warnings"].append(msg("descriptions_skipped", detail=msg("model_missing", model=spec["name"])))
        return
    if note := dmr.configure(spec):
        run["warnings"].append(note)
    cur, img, failed = None, None, 0
    for k, (p, f) in enumerate(todo):
        tick(msg("phase_describe", item=k + 1, items=len(todo)), 100 * k / len(todo))
        if cur != p["n"]:
            cur, img = p["n"], cv2.imread(str(images[p["n"] - 1]))
        crop = imaging.crop(img, f["bbox"], 12)
        try:
            f["description"], _, kind = _describe(spec, crop, f, stop, CAPTION_BESIDE_DATA)
            if kind == "chart" and (table := _chart_data(reader, crop, f["numbers"], stop)):
                f["description"] += "\n\n" + table
        except dmr.ModelError as e:
            log.warning("Page %s, picture %s: %s", p["n"], f["id"], e.message)
            failed += 1
        f.pop("desc_pending", None)
        save(run)
    if failed:
        run["warnings"].append(msg("descriptions_failed", count=failed))
    T["descriptions"] = time.perf_counter() - t


def _chart_data(spec, crop, numbers, stop):
    """Data of a chart as a Markdown table, "" if the model does not find them."""
    r = dmr.chat(spec, crop, spec["prompt"]["chart"], 1500, stop) if "chart" in spec["prompt"] else None
    return content.chart(r["text"], numbers) if r and not r["truncated"] and not r["loop"] else ""


def _content_metrics(run, T, total):
    done, n = [p for p in run["pages"] if p.get("ready")], max(1, len(run["pages"]))
    tokens, gen = (sum(p.get(k) or 0 for p in done) for k in ("tokens", "gen_secs"))
    lost = [p["lost"] for p in done if "lost" in p]
    return {"total_s": round(total, 1), "page_s": round(total / n, 1), "ocr_page_s": round(T["ocr"] / n, 1), "times": {k: round(v, 1) for k, v in T.items()},
            "pages": n, "tokens": tokens or None, "tok_s": round(tokens / gen, 1) if gen else None, "words": sum(len(textfmt.words(p["markdown"])) for p in done),
            "kept": round(1 - sum(lost) / len(lost), 3) if lost else None, "described": sum(bool(f["description"]) for p in done for f in p["figures"])}


READ = ("status", "text", "table", "secs", "tokens", "gen_secs")  # what a model gives for a box


def _others(run):
    """Previous results of the same document and kind, the latest last."""
    return sorted((r for r in RUNS.values() if r["doc"] == run["doc"] and r["id"] != run["id"] and whole(r) == whole(run)), key=lambda r: r["created"])


def _known(run):
    """Boxes already read by the same model. After a correction only the boxes that changed are read again."""
    return {k: v for r in _others(run) if r["model"] == run["model"] for k, v in r.get("reads", {}).items() if ":chart:" not in k}


def descriptor(run):
    """The model that describes the pictures of a run. If it is no longer in the list, the first one takes its place."""
    return config.DESCRIPTORS.get(run["options"].get("descriptor")) or config.DESCRIPTOR


def _make_room(run):
    """Only the model that reads and the one that describes stay in memory: with a third one, 16-20 GB may not be enough."""
    refs = {s["ref"] for s in (*config.MODELS.values(), *config.DESCRIPTORS.values(), config.DECIDER) if s.get("ref")}
    dmr.unload(sorted(refs - {config.MODELS[run["model"]].get("ref"), descriptor(run)["ref"]}))


def _told(run):
    """Descriptions by the same model, and captions chosen by the decision model, already found for the same boxes: they do not depend on the OCR model."""
    out = {}
    for r in _others(run):
        same = descriptor(r) is descriptor(run)
        for p in r["pages"]:
            for b in p["blocks"]:
                caption = next((c["bbox"] for c in p["blocks"] if b.get("caption_conf") and c["id"] == b.get("caption")), None)
                text, key = b.get("description") if same else "", _figure_key(p, b)
                if text or caption and not out.get(key, {}).get("description"):
                    out[key] = {"description": text, "caption": caption, "caption_conf": b.get("caption_conf")}
    return out


def _recall(page, told):
    for b in page["blocks"]:
        if b["type"] not in config.DESCRIBED or _no_description(page, b) is not None or not (old := told.get(_figure_key(page, b))):
            continue
        if old["description"]:
            b["description"] = old["description"]
        elif caption := next((c for c in page["blocks"] if c["bbox"] == old["caption"]), None):
            b.update(caption=caption["id"], caption_conf=old["caption_conf"])


def undescribed(run):
    """Pictures without the description they should have: the model failed, was not there or was stopped."""
    if whole(run):
        return sum(not f["description"] for p in run["pages"] for f in p.get("figures", [])) if run["options"]["descriptions"] else 0
    return sum(_no_description(p, b) is None and not b["description"] for p in run["pages"] for b in p["blocks"]) if run["options"]["descriptions"] else 0


def _share(run, page, b):
    """Gives a new description to the other results with the same boxes that lack it, for example after a stop."""
    for r in _others(run):
        if r.get("boxes") != run["boxes"] or not r["composed"] or not r["options"]["descriptions"] or descriptor(r) is not descriptor(run):
            continue
        other = r["pages"][page["n"] - 1]
        for x in other["blocks"]:
            if (x["type"], x["bbox"]) == (b["type"], b["bbox"]) and not x["description"] and _no_description(other, x) is None:
                x["description"] = b["description"]
                x.pop("desc_note", None)
                if not undescribed(r):
                    r["warnings"] = [w for w in r["warnings"] if w["key"] not in ("descriptions_failed", "descriptions_skipped")]
                save(r)


def _figure_key(page, b):
    """A picture together with the texts around it, because one of them may be its caption."""
    box = lambda x: tuple(round(v) for v in x["bbox"])
    near = [box(x) for x in page["blocks"] if x["type"] in captions.TEXT and captions.distance(x["bbox"], b["bbox"]) < captions.FAR * page["h"]]
    return page.get("image"), b["type"], box(b), tuple(sorted(near)) if b["type"] in ("image", "chart") else ()


def _key(page, b, blocks):
    area = b["bbox"] if b["type"] in config.DESCRIBED else recon.text_area(b, blocks)
    kind = b["type"] if b["type"] in config.DESCRIBED else "text"
    return ":".join([page["image"], kind, *(str(round(v)) for v in area)])


def _lines_in(img, box):
    x, y = max(0, int(box[0]) - 4), max(0, int(box[1]) - 4)
    found = layout.ocr_lines(imaging.crop(img, box, 4))
    return [{**l, "bbox": [l["bbox"][0] + x, l["bbox"][1] + y, l["bbox"][2] + x, l["bbox"][3] + y]} for l in found]


# How PP-StructureV3 calls our types.
STRUCTURE = {"title": "doc_title", "heading": "paragraph_title", "table": "table", "formula": "formula", "stamp": "seal",
             "caption": "figure_title", "header": "header", "footer": "footer", "page_number": "number"}


def _structure(path, blocks, language, page=()):
    """Reads some boxes of a page with PP-StructureV3. Pictures keep their original crop. page: all the boxes, which may overlap."""
    for b in blocks:
        if b["type"] in ("image", "chart", "signature"):
            b["status"] = "ok"
    blocks = [b for b in blocks if b["status"] == "pending"]
    if not blocks:
        return
    area = lambda b: b["bbox"] if b["type"] in config.DESCRIBED else recon.text_area(b, page, 0)
    wanted = [{"label": STRUCTURE.get(b["type"], "text"), "bbox": area(b)} for b in blocks]
    try:
        r = httpx.post(config.STRUCTURE_URL + "/read", files={"file": path.read_bytes()}, data={"language": language, "boxes": json.dumps(wanted)},
                       timeout=httpx.Timeout(10, read=1800), trust_env=False)
        if r.status_code != 200:
            raise dmr.ModelError("structure_status", detail=r.text[:300])
    except httpx.HTTPError as e:
        raise dmr.Unreachable("structure_unreachable", detail=str(e) or type(e).__name__) from e
    for b, content in zip(blocks, r.json()["contents"]):
        content, b["status"] = content or "", "ok"
        if b["type"] == "table":
            b["table"] = textfmt.parse_table(content)
            if not b["table"]:
                b.update(status="failed", notes=[msg("table_not_parsed")], text=content)
        elif b["type"] == "formula":
            _set_formula(b, content)
        else:
            b["text"] = textfmt.reflow(content)
            if not b["text"] and b["type"] != "stamp":
                b.update(status="failed", notes=[msg("no_text")])
                _fallback(b)


def _recognize(spec, img, b, stop, blocks=()):
    kind = b["type"]
    key = kind if kind in ("table", "formula", "stamp") else "text"
    if kind in ("image", "chart", "signature") or key not in spec["prompt"]:
        b["status"] = "ok"  # the original crop is kept
        return
    try:
        r = dmr.chat(spec, imaging.crop(img, recon.text_area(b, blocks) if key == "text" else b["bbox"], 0 if key == "text" else 8), spec["prompt"][key],
                     4096 if key == "table" else 2048, stop, loops=None if key == "table" else dmr.looping)
    except dmr.ModelError as e:
        b.update(status="failed", notes=[e.message])
        _fallback(b)
        if isinstance(e, dmr.Unreachable):
            raise
        return
    b.update(status="ok", secs=round(r["secs"], 2), tokens=r["tokens"], gen_secs=round(r["gen_secs"], 3))
    if r["truncated"] or r["loop"]:
        b["notes"] = [msg("answer_truncated" if r["truncated"] else "loop_stopped")]
    if key == "table":
        b["table"] = textfmt.parse_table(r["text"])
        if not b["table"]:
            b.update(text=r["text"], status="failed", notes=[msg("table_not_parsed")])
    elif key == "formula":
        _set_formula(b, r["text"], cut=r["truncated"] or r["loop"])
    else:
        t = textfmt.reflow(r["text"])
        b["text"] = re.sub(r"^#{1,6}\s+", "", t, flags=re.M)
    if not b["text"] and not b.get("table") and b["status"] == "ok":
        b.update(status="failed", notes=[msg("no_text")])
        _fallback(b)


def _set_formula(b, answer, cut=False):
    """A formula read only in part counts as not read: the document keeps its image."""
    text = textfmt.clean_formula(answer)
    if text and not cut and textfmt.complete_formula(text):
        b["text"] = text
    else:
        b.update(text="", status="failed", notes=[msg("formula_not_read")])


def _fallback(b):
    """If the model fails on a text, the classic OCR is used and declared."""
    if b.get("lines") and b["type"] not in config.DESCRIBED:
        b["text"] = textfmt.reflow("\n".join(l["text"] for l in sorted(b["lines"], key=lambda l: l["bbox"][1])))
        b["status"] = "fallback"
        b["notes"] = [*b.get("notes", []), msg("classic_ocr")]


def _finish_page(img, page):
    for b in page["blocks"]:
        if b["type"] not in config.DESCRIBED:
            b["style"] = imaging.ink_style(img, b["bbox"])
    strokes = [b["style"]["stroke"] / max(1, _line_h(b)) for b in page["blocks"]
               if b["type"] == "text" and b.get("style", {}).get("stroke") and b.get("lines")]
    ref = sorted(strokes)[len(strokes) // 2] if len(strokes) >= 3 else None
    serif, spans = recon.page_serif(img, page["blocks"]), {}
    for f in recon.bands(page["blocks"], page["w"], page["h"]):
        for c in f["cols"]:
            for b in c["blocks"]:
                if b["type"] in config.DESCRIBED:
                    continue
                st = b["style"]
                if ref and b.get("lines") and st.get("stroke") and b["type"] == "text":
                    st["bold"] = st["stroke"] / _line_h(b) > ref * 1.35
                alone = len(f["cols"]) == 1
                span = (min(x["bbox"][0] for x in page["blocks"]), max(x["bbox"][2] for x in page["blocks"])) \
                    if alone else (c["x1"], c["x2"])
                recon.style_text(b, span, page["dpi"], serif)
                spans[b["id"]] = span
    formatting.format_page(img, page, serif, spans)
    recon.harmonize(page["blocks"])
    for b in page["blocks"]:
        if b["type"] == "table" and b["table"]:
            b["style"] = {"size": formatting.table_size(img, b, page["dpi"], serif), "serif": serif}
        elif b["type"] == "formula":
            b["style"] = {"size": recon.body_size(page["blocks"])}
        b.pop("lines", None)


def _line_h(b):
    hs = sorted(l["bbox"][3] - l["bbox"][1] for l in b["lines"])
    return hs[len(hs) // 2]


def _own_captions(page):
    own = recon.own_captions(page["blocks"], page["h"])
    for b in page["blocks"]:
        if b["id"] in own:
            b["caption"] = own[b["id"]]


def _find_captions(run, images, tick, at):
    """Links each image or chart to its caption: b['caption'] = box id."""
    import cv2
    figs = [(p, b) for p in run["pages"] for b in p["blocks"] if b["type"] in ("image", "chart")]
    if not figs:
        return
    for p in run["pages"]:
        _own_captions(p)
    figs = [(p, b) for p, b in figs if not b.get("caption") and not b["description"] and captions.candidates(b, p["blocks"], p)]
    if not figs:
        return
    spec, why = config.DECIDER, None
    if not dmr.has(spec["ref"], dmr.available()):
        why = msg("model_missing", model=spec["name"])
    elif note := dmr.configure(spec):
        run["warnings"].append(note)
    for k, (p, b) in enumerate(figs):
        if why:
            break
        tick(msg("phase_caption", item=k + 1, items=len(figs)), at)
        try:
            cap, prob = captions.find(spec, cv2.imread(str(images[p["n"] - 1])), b, p["blocks"], p, {x.get("caption") for x in p["blocks"]})
        except dmr.ModelError as e:
            why = e.message
            break
        b["caption"], b["caption_conf"] = cap and cap["id"], round(prob, 3)
    if why:
        run["warnings"].append(msg("captions_by_position", detail=why))


def _table_read(b):
    """A table transcribed in full: its cells are in the document, so a description would only repeat them."""
    return (b["type"] == "table" and b["status"] == "ok" and not b.get("notes")
            and any(c["text"].strip() for row in b.get("table") or [] for c in row))


def _no_description(page, b):
    """Why a block gets no description; None if it needs one."""
    if b["type"] not in config.DESCRIBED:
        return ""
    if b.get("caption") and recon.says_something(textfmt.plain(next(x["text"] for x in page["blocks"] if x["id"] == b["caption"]) or "")):
        return msg("has_caption")
    if b["type"] == "formula" and b["text"]:
        return msg("formula_transcribed")
    return msg("table_transcribed") if _table_read(b) else None


def _describe(spec, img, b, stop, captions=CAPTION):
    """Description, seconds and type. A generic image that turns out to be something else is described again as such."""
    kind, secs = b["type"], 0
    while True:
        context, length = captions[kind]
        if kind == "table" and b.get("table"):
            context += " Use these data, already extracted:\n" + textfmt.table_md(b["table"])[:3000]
        answer = ANSWER_WITH_TYPE if kind == "image" else ANSWER
        r = dmr.chat(spec, img, DESCRIBE.format(context=context, length=length, answer=answer), 300, stop)
        secs += r["secs"]
        found, description = _parse(r["text"], r["truncated"])
        if kind != "image" or found not in RETYPED:
            return description, secs, kind
        kind = found


def _parse(answer, truncated=False):
    """Type, if any, and caption. The model does not always write the two labels."""
    m = re.match(r"\W*(?:TYPE\W*)?(image|chart|table|formula|signature|stamp|logo)\b\W*?(?:\n|$)", answer, re.I)
    d = answer[m.end():] if m else answer
    d = re.sub(r"\s+", " ", re.sub(r"^\W*DESCRIPTION\W+", "", d, flags=re.I).replace("*", "")).strip()
    d = re.sub(r"^(?:l['’]immagine|il grafico|il timbro|la foto(?:grafia)?|l['’]elemento) (?:mostra|raffigura|rappresenta|contiene) ", "", d, flags=re.I)
    if truncated and "." in d:
        d = d.rsplit(".", 1)[0]
    d = d[:1].upper() + d[1:]
    return m and m[1].lower(), d + "." if d and d[-1] not in ".!?" else d


def _describe_all(run, images, T, tick, stop):
    import cv2
    t = time.perf_counter()
    _find_captions(run, images, tick, 0)
    T["captions"] = time.perf_counter() - t
    todo = []
    for p in run["pages"]:
        for b in p["blocks"]:
            why = _no_description(p, b)
            if why is None and not b["description"]:
                todo.append((p, b))
            else:
                b.pop("desc_pending", None)
                if why:
                    b["desc_note"], b["description"] = why, ""
    if not todo:
        return
    spec = descriptor(run)
    if not dmr.has(spec["ref"], dmr.available()):
        run["warnings"].append(msg("descriptions_skipped", detail=msg("model_missing", model=spec["name"])))
        return
    for _, b in todo:
        b["desc_pending"] = True
    _make_room(run)
    note = dmr.configure(spec)
    if note:
        run["warnings"].append(note)
    t, cur, img, failed = time.perf_counter(), None, None, 0
    for k, (p, b) in enumerate(todo):
        tick(msg("phase_describe", item=k + 1, items=len(todo)), 100 * k / len(todo))
        if cur != p["n"]:
            cur, img = p["n"], cv2.imread(str(images[p["n"] - 1]))
        try:
            b["description"], secs, _ = _describe(spec, imaging.crop(img, b["bbox"], 12), b, stop)
        except dmr.ModelError as e:
            b["desc_note"], failed = e.message, failed + 1
            b.pop("desc_pending", None)
            continue
        b["desc_secs"] = round(secs, 2)
        b.pop("desc_pending", None)
        save(run)  # downloads take what is on disk
        _share(run, p, b)
    if failed:
        run["warnings"].append(msg("descriptions_failed", count=failed))
    T["descriptions"] = time.perf_counter() - t


def page_text(page):
    out = []
    for b in page["blocks"]:
        if b.get("table") and b["type"] == "table":
            out += [c["text"] for r in b["table"] for c in r]
        elif b["type"] not in ("formula", "chart", "image", "signature", "stamp"):
            out.append(b["text"])
    return " ".join(out)


def metrics(run, T, total):
    blocks = [b for p in run["pages"] for b in p["blocks"]]
    n = max(1, len(run["pages"]))
    text = " ".join(page_text(p) for p in run["pages"])
    gen = sum(b.get("gen_secs", 0) for b in blocks)
    tok = sum(b.get("tokens", 0) for b in blocks)
    count = {}
    for b in blocks:
        count[b["type"]] = count.get(b["type"], 0) + 1
    scores = [b["score"] for b in blocks if b.get("score") is not None]
    native = " ".join(p["native"] for p in run["pages"])
    rnd = lambda v, d=3: None if v is None else round(v, d)
    return {
        "total_s": round(total, 1), "page_s": round(total / n, 1), "ocr_page_s": round(T["ocr"] / n, 1),
        "times": {k: round(v, 1) for k, v in T.items()}, "pages": n,
        "tokens": tok or None, "tok_s": round(tok / gen, 1) if gen else None,
        "blocks": len(blocks), "by_type": count,
        "failed": sum(b["status"] == "failed" for b in blocks),
        "fallback": sum(b["status"] == "fallback" for b in blocks),
        "reused": sum(bool(b.get("reused")) for b in blocks) or None,
        "noted": sum(bool(b.get("notes")) for b in blocks),
        "words": len(textfmt.words(text)), "chars": len(text),
        "layout_conf": rnd(sum(scores) / len(scores)) if scores else None,
        "agreement": rnd(textfmt.word_f1(text, " ".join(p["ref_text"] for p in run["pages"]))),
        "native_f1": rnd(textfmt.word_f1(text, native)),
        **compare.summary(run["pages"]),
        "described": sum(bool(b["description"]) for b in blocks),
    }
