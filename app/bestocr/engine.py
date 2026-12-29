"""Processing queue: one job at a time, so that jobs do not compete for the CPU cores.

A document goes through two kinds of job: the layout (boxes.py), then one run for each OCR model, all with the same boxes.
"""
import copy
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
from functools import lru_cache, partial

import httpx

from . import boxes, captions, compare, config, content, formatting, imaging, layout, llm, pages, recon, servers, similarity, textfmt
from .messages import AppError, msg

log = logging.getLogger("bestocr")
RUNS = {}
DOCS = {}
_q = queue.Queue()
_cancel = set()
_save_lock = threading.Lock()
_choice_lock = threading.RLock()  # the user can change what is described while the queue is at work

GIVE_UP = 3  # boxes refused one after the other, from the first one, before saying that a model cannot run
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
                for k, spec in (("descriptor", config.DESCRIPTOR), ("decider", config.DECIDER)):
                    r["options"].setdefault(k, spec["ref"])  # results of earlier versions do not name it
                r["options"].setdefault("similarity", config.SIMILARITY["id"])
                for p in r.get("pages", []):
                    if p.get("compare"):
                        p["compare"].setdefault("check", r["options"]["similarity"])
                for b in (b for p in r.get("pages", []) for b in p.get("figures") or p["blocks"]):
                    if b["description"]:
                        b.setdefault("desc_made", {descriptor(r)["ref"]: b["description"]})
                    if b.get("caption_conf") is not None:
                        b.setdefault("caption_made", {decider(r)["ref"]: [b["caption"], b["caption_conf"]]})
                if active(r):
                    settle(r)
                    if r.get("composed"):
                        r.update(status="done", phase=msg("completed"), progress=100, warnings=r["warnings"] + [msg("extras_cancelled")])
                    else:
                        r.update(status="error", error=msg("interrupted"))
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


def active(job):
    return job["status"] in ("queued", "running")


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
        if r["doc"] == doc_id and active(r):
            cancel(r["id"])


def start(doc_id, model, options):
    """Queues the recognition of a document. A new main result stops what is still going on for it.

    The boxes are the confirmed ones. With mode "content" they are not needed, so the pages may still be in preparation."""
    lay = boxes.LAYOUTS[doc_id]
    if not options["comparison"]:
        _stop_all(doc_id)
    run = {"id": uuid.uuid4().hex[:12], "doc": doc_id, "model": model, "options": {**lay["options"], **options}, "boxes": None, "layout_model": None,
           "status": "queued", "composed": False, "phase": msg("queued"), "progress": 0, "created": time.time(),
           "pages": [], "metrics": {}, "error": None, "warnings": []}
    run["model_name"] = " + ".join(dict.fromkeys((config.MODELS[model]["name"], reader(run)["name"])))
    run_dir(run).mkdir(parents=True, exist_ok=True)
    if not whole(run):
        _take_pages(run)
    RUNS[run["id"]] = run
    save(run)
    _q.put(("run", run["id"], None))
    if not options["comparison"] and not whole(run):
        for r in _versions(run):
            _switch(r, options["descriptions"], options["descriptor"], options["decider"])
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


def recheck(run, hidden, similarity=None):
    """Queues the verification only, with the box types to leave out and another way to check the words, if given."""
    if similarity:
        run["options"]["similarity"] = similarity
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
            _recheck(RUNS[key], detail) if kind == "check" else _describe_later(RUNS[key]) if kind == "describe" else _run(RUNS[key])
        _cancel.discard(key)


def _guarded(job, work):
    """Runs a job and writes how it ended."""
    try:
        work()
        job.update(status="done", phase=msg("completed"), progress=100)
    except servers.Cancelled:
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
    _close(run)


def _close(run):
    """End of a job. Descriptions asked for when it was about to end have a job of their own, already in the queue."""
    with _choice_lock:
        if run["status"] != "done":
            settle(run)
        elif _waiting(run):
            run.update(status="queued", phase=msg("describe_queued"), progress=0)
    if run["id"] in RUNS:
        save(run)


def settle(run):
    """No text and no description is on its way any more."""
    for p in run.get("pages", []):
        p.pop("reading", None)
        for b in p["blocks"] + p.get("figures", []):
            b.pop("desc_pending", None)
            b.pop("desc_doubt", None)


def _recheck(run, hidden):
    run["status"] = "running"
    try:
        _verify(run, hidden, lambda phase, p: _tick(run, phase, p))
        run["metrics"].update(compare.summary(run["pages"]))
    except servers.Cancelled:
        run["warnings"].append(msg("verify_cancelled"))
    run.update(status="done", phase=msg("completed"), progress=100)
    _close(run)


def _tick(job, phase, p):
    job["phase"], job["progress"] = phase, int(p)
    if job.get("id", job["doc"]) in _cancel:
        raise servers.Cancelled()


def _verify(run, hidden, tick, kept=()):
    """Compares each rebuilt page with the original. An error here does not invalidate the recognition. kept: numbers of the pages compared before and not changed since."""
    run["hidden"] = list(hidden)
    run["warnings"] = [w for w in run["warnings"] if not w["key"].startswith("verify_")]
    spec = config.SIMILARITIES.get(run["options"].get("similarity")) or config.SIMILARITY
    run["options"]["similarity"], n = spec["id"], len(run["pages"])
    todo = [(i, p) for i, p in enumerate(run["pages"]) if p["n"] not in kept or p["compare"]["check"] != spec["id"]]
    judge = asked = _judge(run, spec) if todo else None
    try:
        for i, p in todo:
            at = lambda k, m: tick(msg("phase_verify_jev", page=i + 1, pages=n, model=spec["name"], item=k + 1, items=m), 100 * (i + k / m) / n)
            tick(msg("phase_verify", page=i + 1, pages=n), 100 * i / n)
            try:
                try:
                    p["compare"] = compare.compare_page(p, run_dir(run), hidden, spec, judge and (lambda *a: judge(*a, at)))
                except servers.ModelError as e:  # the images can still be compared
                    run["warnings"].append(msg("verify_judge_failed", model=spec["name"], detail=e.message))
                    judge, p["compare"] = None, compare.compare_page(p, run_dir(run), hidden, spec)
            except servers.Cancelled:
                raise
            except Exception as e:
                log.exception("Verification of page %s failed", p["n"])
                p["compare"] = None
                run["warnings"].append(msg("verify_failed", page=p["n"], detail=str(e)))
    finally:
        if asked:
            servers.free(spec)


def _judge(run, spec):
    """Function that asks the model that checks the words, if it is a decision model and it is ready."""
    if spec["engine"] not in ("chat", "jev"):
        return None
    if not servers.ready(spec):
        run["warnings"].append(msg("verify_not_judged", model=spec["name"]))
        return None
    _make_room(run, spec)
    if note := servers.prepare(spec):
        run["warnings"].append(msg("verify_context", detail=note))
    return partial(similarity.judge, spec)


def _process(run):
    """Reads the confirmed boxes and rebuilds the pages. Then, with the document already available, verification and descriptions."""
    import cv2
    spec, opt, other = config.MODELS[run["model"]], run["options"], reader(run)  # other: for tables and formulas, usually the same
    stop = lambda: run["id"] in _cancel
    t_start, n = time.perf_counter(), len(run["pages"])
    T = {"ocr": 0.0, "descriptions": 0.0, "verification": 0.0}
    run["status"] = "running"
    tick = lambda phase, p: _tick(run, phase, p)
    tick(msg("phase_prepare", model=other["name"]), 0)
    images = [run_dir(run) / f"page-{p['n']}.png" for p in run["pages"]]
    known, told, judged, run["reads"] = _known(run), _told(run), _judged(run), {}
    writer = servers.ready(descriptor(run))  # without it, no loader
    formula = config.FORMULAS[opt["formula"]]["name"] if other["engine"] == "structure" else ""  # PP-StructureV3 can use more than one
    by = {"formula": formula} if other is spec else {"table": other["id"], "formula": f"{other['id']} {formula}".strip()}  # who reads them, for the keys

    def show(page):
        """A finished page can be looked at while the rest goes on."""
        _own_captions(page)
        for b in pictures(page):
            _recall(run, page, b, told, choices=True)
        page.pop("reading", None)
        page["ready"] = True
        if writer:
            _plan(run, page)
        save(run)

    finished, kept = _finished(run), []
    for page in run["pages"]:  # those where no box has changed are taken as they are, before the others are read
        page["key"] = _page_key(page, by)
        if old := finished.get(page["key"]):
            kept += _take_over(run, page, *old)
            run["reads"].update({b["key"]: known[b["key"]] for b in page["blocks"] if b.get("key") in known})
            show(page)
    if not all(p["ready"] for p in run["pages"]):
        _make_room(run)
        if other["engine"] == "chat":
            if note := servers.prepare(other):
                run["warnings"].append(note)

    asked, refused = 0, []
    for i, page in enumerate(run["pages"]):
        if page["ready"]:
            continue
        img, blocks, t = cv2.imread(str(images[i])), page["blocks"], time.perf_counter()
        recon.attach_lines(blocks, page["lines"])
        page["reading"] = {"serif": recon.page_serif(img, blocks)}  # from here on it can be looked at while it grows
        for b in blocks:  # a box drawn where the classic OCR had seen nothing
            if not b.get("lines") and b["type"] not in config.DESCRIBED:
                b["lines"] = _lines_in(img, b["bbox"])
                page["lines"] += b["lines"]  # the search for additions needs them too
        for b in blocks:
            b["key"] = _key(page, b, blocks, by)
        todo = []

        def remember(read):
            """At once: if the user goes back to correct a box, what has been read of this page is not lost."""
            run["reads"].update({b["key"]: {k: b[k] for k in READ if k in b} for b in read if b["status"] == "ok" and not b.get("notes")})

        for b in blocks:
            if b["type"] not in config.VISUAL and imaging.blank(img, b["bbox"]):
                b.update(status="failed", notes=[msg("blank_box")])  # a model can write something even about a blank paper
            elif old := known.get(b["key"]):
                b.update(old, reused=True)
            else:
                todo.append(b)
        aside = [b for b in todo if other is not spec and b["type"] in ("table", "formula")]
        rest = [b for b in todo if b["type"] not in ("table", "formula")] if aside else todo
        for model, mine in [(spec, rest), (other, aside)][:1 + bool(aside)]:
            if model["engine"] == "structure":
                tick(msg("phase_structure", page=i + 1, pages=n), 100 * i / n)
                _structure(model["url"], images[i], mine, opt["language"], formula, blocks)
            elif model["engine"] == "ocr":
                spent = page.get("lines_s", 0)  # its work was done while looking for the boxes
                T["ocr"], t_start = T["ocr"] + spent, t_start - spent
                for b in mine:
                    _join_lines(b)
            else:
                remember(blocks)
                for j, b in enumerate(mine):
                    tick(msg("phase_block", page=i + 1, pages=n, item=j + 1, items=len(mine)), 100 * (i + j / len(mine)) / n)
                    asked += _prompt(model, b) is not None
                    heard = lambda _, text: page["reading"].update(block=b["id"], text=text)
                    heard(0, "")
                    if why := _recognize(model, img, b, stop, blocks, heard):
                        refused.append(why)
                        run["warnings"] = [w for w in run["warnings"] if w["key"] != "model_failed"]
                        if len(refused) == asked == GIVE_UP:  # it cannot run: a document made of pictures is no use
                            raise servers.ModelError("model_refuses", model=model["name"], detail=why)
                        run["warnings"] += [msg("model_failed", model=model["name"], count=len(refused), total=asked, detail=refused[0])]
                    remember([b])
        remember(blocks)
        for b in blocks:
            for ref, answer in judged.get((b["key"], _words(b)), {}).items():
                page.setdefault("opinions", {}).setdefault(ref, {})[b["id"]] = answer
        T["ocr"] += time.perf_counter() - t
        _finish_page(img, page)
        show(page)

    run["composed"], run["metrics"] = True, metrics(run, T, time.perf_counter() - t_start)
    save(run)  # from here on it can be downloaded
    t = time.perf_counter()
    try:
        _verify(run, [], tick, kept)
        T["verification"] = time.perf_counter() - t
        run["metrics"] = metrics(run, T, time.perf_counter() - t_start)
        save(run)
        _plan(run)
        _describe_all(run, images, T, tick, stop)
    except servers.Cancelled:
        if run["id"] not in RUNS:  # the document was deleted
            raise
        settle(run)
        run["warnings"].append(msg("extras_cancelled"))  # the pages are complete: they are kept
    run["metrics"] = metrics(run, T, time.perf_counter() - t_start)


def _read_pages(run):
    """Content only: the model reads each page in one request. Then, with the Markdown already available, the pictures are described."""
    import cv2
    spec, lay = config.MODELS[run["model"]], boxes.LAYOUTS.get(run["doc"])
    if not lay or lay["status"] != "done":  # stopped by the user, or failed with an error of its own
        raise servers.Cancelled()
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
    if note := servers.prepare(spec):
        run["warnings"].append(note)
    known = {p["image"]: p for r in _others(run) if r["model"] == run["model"] for p in r["pages"] if p.get("ready") and p.get("whole_read")}
    images = [run_dir(run) / f"page-{p['n']}.png" for p in run["pages"]]
    told, writer = _told(run), servers.ready(descriptor(run))
    for i, page in enumerate(run["pages"]):
        img, t = cv2.imread(str(images[i])), time.perf_counter()
        phase, expected = msg("phase_whole", page=i + 1, pages=n), max(80, sum(len(l["text"]) for l in page["lines"]) / 2.5)  # tokens
        tick(phase, 100 * i / n)
        page["reading"] = {"text": ""}

        def heard(tokens, text):
            tick(phase, 100 * (i + min(0.95, tokens / expected)) / n)
            page["reading"]["text"] = text

        if old := known.get(page["image"]):
            page.update({k: old[k] for k in ("markdown", "tokens", "gen_secs", "whole_read")}, reused=True)
        elif not imaging.blank(img, [0, 0, page["w"], page["h"]]):
            try:
                _read_page(run, spec, img, page, stop, heard)
            except servers.Unreachable:
                raise
            except servers.ModelError as e:
                run["warnings"].append(msg("page_not_read", page=page["n"], detail=e.message))
        T["ocr"] += time.perf_counter() - t
        if page.get("whole_read"):
            _check_page(run, page)
        for f in page["figures"]:
            _recall(run, page, f, told, choices=True)
        del page["reading"]
        page["ready"] = True
        if writer:
            _plan(run, page)
        save(run)
    run["composed"], run["metrics"] = True, _content_metrics(run, T, time.perf_counter() - t_start)
    save(run)
    try:
        _plan(run)
        _describe_all(run, images, T, tick, stop)
    except servers.Cancelled:
        if run["id"] not in RUNS:
            raise
        settle(run)
        run["warnings"].append(msg("extras_cancelled"))
    run["metrics"] = _content_metrics(run, T, time.perf_counter() - t_start)


def _read_page(run, spec, img, page, stop, heard):
    r = llm.chat({**spec, "pixels": spec["page"]["pixels"]}, img, spec["page"]["prompt"], 6000, stop, loops=llm.endless, heard=heard)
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


def _chart_data(spec, crop, numbers, stop):
    """Data of a chart as a Markdown table, "" if the model does not find them."""
    r = llm.chat(spec, crop, spec["prompt"]["chart"], 1500, stop) if "chart" in spec["prompt"] else None
    return content.chart(r["text"], numbers) if r and not r["truncated"] and not r["loop"] else ""


def _content_metrics(run, T, total):
    done, n = [p for p in run["pages"] if p.get("ready")], max(1, len(run["pages"]))
    tokens, gen = (sum(p.get(k) or 0 for p in done) for k in ("tokens", "gen_secs"))
    lost = [p["lost"] for p in done if "lost" in p]
    return {"total_s": round(total, 1), "page_s": round(total / n, 1), "ocr_page_s": round(T["ocr"] / n, 1), "times": {k: round(v, 1) for k, v in T.items()},
            "pages": n, "tokens": tokens or None, "tok_s": round(tokens / gen, 1) if gen else None, "words": sum(len(textfmt.words(p["markdown"])) for p in done),
            "kept": round(1 - sum(lost) / len(lost), 3) if lost else None, "described": _described(run)}


READ = ("status", "text", "table", "secs", "tokens", "gen_secs")  # what a model gives for a box


def _others(run):
    """Previous results of the same document and kind, the latest last."""
    return sorted((r for r in RUNS.values() if r["doc"] == run["doc"] and r["id"] != run["id"] and whole(r) == whole(run)), key=lambda r: r["created"])


def _known(run):
    """Boxes already read by the same model. After a correction only the boxes that changed are read again."""
    return {k: v for r in _others(run) if r["model"] == run["model"] for k, v in r.get("reads", {}).items() if ":chart:" not in k}


def _page_key(page, by):
    """Tells whether a page has the same boxes, in the same order, and would be read by the same models."""
    kinds = [[b["type"], *(round(v) for v in b["bbox"])] for b in page["blocks"]]
    data = [page["n"], page["image"], kinds, " ".join(by[k] for k in sorted({k[0] for k in kinds}) if by.get(k))]
    return hashlib.md5(json.dumps(data).encode()).hexdigest()[:12]


def _finished(run):
    """Pages already rebuilt from the reading of the same model, the latest first to be found: {key: (run, page)}. Not those with something to ask again."""
    good = lambda b: b["type"] in config.VISUAL or b["status"] == "ok" and not b.get("notes") or [n["key"] for n in b.get("notes") or []] == ["blank_box"]
    return {p["key"]: (r, p) for r in _others(run) if r["model"] == run["model"] for p in r["pages"] if p.get("ready") and "key" in p and all(map(good, p["blocks"]))}


def _take_over(run, page, source, old):
    """Gives a page what another result has for it, except descriptions and captions, which have rules of their own. Returns its number in a list if its comparison holds too."""
    for b, was in zip(page["blocks"], old["blocks"]):
        b.update({k: copy.deepcopy(v) for k, v in was.items() if not k.startswith(("desc", "caption"))}, reused=True)
    page.update({k: copy.deepcopy(old[k]) for k in ("lines", "opinions") if k in old})
    if not old.get("compare") or source.get("hidden"):
        return []
    page["compare"] = copy.deepcopy(old["compare"])
    for f in run_dir(source).glob(f"compare-{page['n']}-*.jpg"):
        shutil.copyfile(f, run_dir(run) / f.name)  # not a link: a new comparison writes over it
    return [page["n"]]


def _words(b):
    return json.dumps([b["text"], b.get("table")])


def _judged(run):
    """What the decision models said of the boxes already read: {(key of the box, its words): {model: answer}}."""
    out = {}
    for r in _others(run):
        for p in r["pages"] if r["model"] == run["model"] else ():
            for b in p["blocks"]:
                for ref, answers in p.get("opinions", {}).items():
                    if "key" in b and b["id"] in answers:
                        out.setdefault((b["key"], _words(b)), {})[ref] = answers[b["id"]]
    return out


def reader(run):
    """The model that reads the tables and the formulas of a run: another one of the list, if it was chosen for the classic OCR, which does not know them."""
    spec = config.MODELS.get(run["model"], {})
    return config.MODELS.get(run["options"].get("tables"), spec) if spec.get("engine") == "ocr" else spec


def descriptor(run):
    """The model that describes the pictures of a run. If it is no longer in the list, the first one takes its place."""
    return config.DESCRIPTORS.get(run["options"].get("descriptor")) or config.DESCRIPTOR


def decider(run):
    """The model that looks for the captions of a run, with the same rule."""
    return config.DECIDERS.get(run["options"].get("decider")) or config.DECIDER


def _make_room(run, spec=None):
    """Only the model that reads and the one about to work, usually the one that describes, stay in memory: with a third one, 16-20 GB may not be enough."""
    keep = [reader(run), spec or descriptor(run)]
    servers.make_room(keep, [s for group in config.lists().values() for s in group.values()])


def _picture_key(page, b):
    return page.get("image"), b["type"], tuple(round(v) for v in b["bbox"])


def _figure_key(page, b):
    """A picture together with the texts around it, because one of them may be its caption."""
    box = lambda x: tuple(round(v) for v in x["bbox"])
    near = [box(x) for x in page["blocks"] if x["type"] in captions.TEXT and captions.distance(x["bbox"], b["bbox"]) < captions.FAR * page["h"]]
    return *_picture_key(page, b), tuple(sorted(near)) if b["type"] in ("image", "chart") else ()


def _key(page, b, blocks, by={}):
    area = b["bbox"] if b["type"] in config.DESCRIBED else recon.text_area(b, blocks)
    kind = b["type"] if b["type"] in config.DESCRIBED else "text"
    return ":".join([page["image"], kind, *(str(round(v)) for v in area), *([by[kind]] if by.get(kind) else [])])


def _lines_in(img, box):
    x, y = max(0, int(box[0]) - 4), max(0, int(box[1]) - 4)
    found = layout.ocr_lines(imaging.crop(img, box, 4))
    return [{**l, "bbox": [l["bbox"][0] + x, l["bbox"][1] + y, l["bbox"][2] + x, l["bbox"][3] + y]} for l in found]


# How PP-StructureV3 calls our types.
STRUCTURE = {"title": "doc_title", "heading": "paragraph_title", "table": "table", "formula": "formula", "stamp": "seal",
             "caption": "figure_title", "header": "header", "footer": "footer", "page_number": "number"}


def _structure(url, path, blocks, language, formula, page=()):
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
        r = httpx.post(url + "/read", files={"file": path.read_bytes()}, data={"language": language, "formula": formula, "boxes": json.dumps(wanted)},
                       timeout=httpx.Timeout(10, read=1800), trust_env=False)
        if r.status_code != 200:
            raise servers.ModelError("structure_status", detail=r.text[:300])
    except httpx.HTTPError as e:
        raise servers.Unreachable("structure_unreachable", server=config.shown(url), detail=str(e) or type(e).__name__) from e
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


def _join_lines(b):
    """Reads a box with the classic OCR: its lines are those that found the boxes. Tables and formulas, which it does not know, stay pictures if no other model reads them."""
    b["status"] = "ok"
    if b["type"] in config.DESCRIBED:
        return
    rows = [sorted(r, key=lambda l: l["bbox"][0]) for r in recon.visual_rows(b.get("lines") or [])]
    b["text"] = textfmt.reflow("\n".join(" ".join(l["text"] for l in r) for r in rows))
    if not b["text"]:
        b.update(status="failed", notes=[msg("no_text")])


def _task(b):
    return b["type"] if b["type"] in ("table", "formula", "stamp") else "text"


def _prompt(spec, b):
    """What a model is asked about a box, or None if it is not asked anything."""
    return None if b["type"] in ("image", "chart", "signature") else spec["prompt"].get(_task(b))


def _said(answer):
    return re.sub(r"^#{1,6}\s+", "", textfmt.reflow(answer), flags=re.M)


def _recognize(spec, img, b, stop, blocks=(), heard=lambda tokens, text: None):
    """Reads a box with the model. If its server refuses, the reason is returned."""
    if (prompt := _prompt(spec, b)) is None:
        b["status"] = "ok"  # the original crop is kept
        return
    key = _task(b)
    try:
        r = llm.chat(spec, imaging.crop(img, recon.text_area(b, blocks) if key == "text" else b["bbox"], 0 if key == "text" else 8), prompt,
                     4096 if key == "table" else 2048, stop, loops=None if key == "table" else llm.looping, heard=heard)
    except servers.ModelError as e:
        b.update(status="failed", notes=[e.message])
        if isinstance(e, servers.Unreachable):
            raise
        return e.message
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
        b["text"] = _said(r["text"])
    if not b["text"] and not b.get("table") and b["status"] == "ok":
        b.update(status="failed", notes=[msg("no_text")])


def _set_formula(b, answer, cut=False):
    """A formula read only in part counts as not read: the document keeps its image."""
    text = textfmt.clean_formula(answer)
    if text and not cut and textfmt.complete_formula(text):
        b["text"] = text
    else:
        b.update(text="", status="failed", notes=[msg("formula_not_read")])


def _spans(page):
    """Left and right side of the column of each text {block id: (left, right)}."""
    out, sides = {}, (min((b["bbox"][0] for b in page["blocks"]), default=0), max((b["bbox"][2] for b in page["blocks"]), default=0))
    for f in recon.bands(page["blocks"], page["w"], page["h"]):
        for c in f["cols"]:
            out.update({b["id"]: sides if len(f["cols"]) == 1 else (c["x1"], c["x2"]) for b in c["blocks"] if b["type"] not in config.DESCRIBED})
    return out


def seen(page):
    """How far the page at work has been read: it changes when there is more to show. None if it is not at work."""
    now = page.get("reading")
    return None if now is None else f"{sum(b['status'] != 'pending' for b in page['blocks'])}-{now.get('block', '')}-{len(now.get('text', ''))}"


@lru_cache(300)
def _quick_look(block, span, dpi, serif):
    """Kept because a page at work is asked for every second, and the model needs the processor. block: as JSON."""
    b = json.loads(block)
    recon.style_text(b, span, dpi, serif)
    return b["style"]


def preview(page):
    """A page at work as far as it has been read. Its look is a quick estimate from its lines: the real one is measured when it is complete."""
    now = page.get("reading") or {}
    if "markdown" in page:  # read whole: the paragraph being written may be half a table
        return {**page, "markdown": content.markdown(now.get("text", "").rpartition("\n\n")[0])}
    page = {**page, "blocks": [{**b, "style": {}} for b in page["blocks"]]}
    spans = _spans(page)
    for b in page["blocks"]:
        measure = b["text"]
        if b["status"] == "pending":
            mine = b["id"] == now.get("block")
            b["text"] = _said(now.get("text", "")) if mine and b["id"] in spans else ""
            b["waiting"] = "writing" if b["text"] else "waiting now" if mine else "waiting"
            measure = " ".join(l["text"] for l in b.get("lines", []))  # so that the size does not change at each word
        if b["id"] in spans and b["text"]:
            known = {"type": b["type"], "bbox": b["bbox"], "text": measure, "lines": b.get("lines", [])}
            b["style"] = dict(_quick_look(json.dumps(known), tuple(spans[b["id"]]), page["dpi"], now.get("serif", False)))
    recon.harmonize(page["blocks"])
    for b in page["blocks"]:
        if b["type"] in ("table", "formula"):
            b["style"] = {"size": recon.body_size(page["blocks"]), "serif": now.get("serif", False)}
    return page


def _finish_page(img, page):
    for b in page["blocks"]:
        if b["type"] not in config.DESCRIBED:
            b["style"] = imaging.ink_style(img, b["bbox"])
    strokes = [b["style"]["stroke"] / max(1, _line_h(b)) for b in page["blocks"]
               if b["type"] == "text" and b.get("style", {}).get("stroke") and b.get("lines")]
    ref = sorted(strokes)[len(strokes) // 2] if len(strokes) >= 3 else None
    serif, spans = recon.page_serif(img, page["blocks"]), _spans(page)
    for b in page["blocks"]:
        if b["id"] in spans:
            st = b["style"]
            if ref and b.get("lines") and st.get("stroke") and b["type"] == "text":
                st["bold"] = st["stroke"] / _line_h(b) > ref * 1.35
            recon.style_text(b, spans[b["id"]], page["dpi"], serif)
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
    """Links each image or chart in doubt to its caption: b['caption'] = box id."""
    import cv2
    for p in run["pages"]:
        _own_captions(p)
    figs, spec, why = [(p, b) for p, b in _waiting(run, "desc_doubt") if not b.get("caption")], decider(run), None
    if not figs:
        return
    if not servers.ready(spec):
        why = msg("model_missing", model=spec["name"])
    else:
        _make_room(run, spec)
        if note := servers.prepare(spec):
            run["warnings"].append(note)
    for k, (p, b) in enumerate(figs):
        if why or decider(run) is not spec:  # the user has chosen another one meanwhile
            break
        tick(msg("phase_caption", item=k + 1, items=len(figs)), at)
        try:
            cap, prob = captions.find(spec, cv2.imread(str(images[p["n"] - 1])), b, p["blocks"], p, {x.get("caption") for x in p["blocks"]})
        except servers.ModelError as e:
            why = e.message
            break
        b.setdefault("caption_made", {})[spec["ref"]] = [cap and cap["id"], round(prob, 3)]
        _answer(run, b)
    if why:
        run["warnings"].append(msg("captions_by_position", detail=why))


# ---- Descriptions ----
# Every picture keeps what the app knows about its description, also when it is not shown:
#   description   the text in the document
#   desc_made     every text written for it, {model: text}, so that it can be taken off and put back at once
#   desc_hand     asked for by the user for this picture, with this model: it stays when the option is switched off
#   desc_off      taken off by the user from this picture, while the option is on
#   desc_pending  it is about to be written: the document shows a loader in its place
#   desc_doubt    the sheet may have a caption for it: a model has to look for it before, without a loader
#   caption_made  every answer about its caption, {decision model: [box id or None, confidence]}. The one of the model of the run is also in
#                 caption and caption_conf; a caption found by its position has no confidence, and no model is asked

def pictures(page):
    """What can have a description: everything that stays an image in the document."""
    return page["figures"] if "figures" in page else [b for b in page["blocks"] if b["type"] in config.DESCRIBED and not _transcribed(b)]


def _transcribed(b):
    return _table_read(b) or b["type"] == "formula" and bool(b["text"])


def _described(run):
    return sum(bool(b["description"]) for p in run["pages"] for b in p.get("figures") or p["blocks"])


def _writer(run, b):
    """Reference of the model that describes a picture: with the option on, the same for all."""
    return not run["options"].get("descriptions") and b.get("desc_hand") or descriptor(run)["ref"]


def _wanted(run, page, b):
    """Whether a picture should have a description: asked for by itself, or by the option for all those that need one."""
    if b.get("desc_hand"):
        return not _transcribed(b)
    return run["options"].get("descriptions", False) and not b.get("desc_off") and (whole(run) or _no_description(page, b) is None)


def _decide(run, page, b, sure=False):
    """Gives a picture the description it should have now: the one already written, or the place for the one to write."""
    state = {"description": ""}
    if _wanted(run, page, b):
        state["description"] = b.get("desc_made", {}).get(_writer(run, b), "")
        # A picture already described is in doubt only if its caption was looked for in another way.
        doubt = (not sure and not whole(run) and (not state["description"] or b.get("caption_made")) and not b.get("desc_hand") and b["type"] in ("image", "chart")
                 and not b.get("caption") and b.get("caption_conf") is None and captions.candidates(b, page["blocks"], page))
        if doubt and decider(run)["engine"] == "position":  # the rule has not found it: that is the answer
            b.setdefault("caption_made", {})["position"] = [None, None]
            doubt = False
        if doubt:
            state["desc_doubt"] = True
        elif not state["description"]:
            state["desc_pending"] = True
    elif run["options"].get("descriptions") and not whole(run) and not b.get("desc_off") and (why := _no_description(page, b)):
        state["desc_note"] = why
    b.update(state)
    for k in {"desc_pending", "desc_doubt", "desc_note"} - set(state):
        b.pop(k, None)


def _plan(run, page=None):
    """Decides on every picture of the pages already read, or of one."""
    with _choice_lock:
        for p in [page] if page else run["pages"]:
            if p.get("ready", True):
                for b in p["figures"] if "figures" in p else [b for b in p["blocks"] if b["type"] in config.DESCRIBED]:
                    _decide(run, p, b)


def _waiting(run, *kinds):
    """Pictures whose description has to be written, with their page."""
    return [(p, b) for p in run["pages"] for b in p.get("figures") or p["blocks"] if any(b.get(k) for k in kinds or ("desc_pending", "desc_doubt"))]


def undescribed(run):
    """Pictures without the description they should have: the model failed, was not there or was stopped."""
    return sum(_wanted(run, p, b) and not b["description"] for p in run["pages"] for b in pictures(p))


def lacking(run, ref, ids=None, again=False):
    """Whether a model has something to write for a result: for these pictures, or for all. again: their captions will be looked for again."""
    if ids is None and not run["composed"]:
        return True
    needs = lambda p, b: whole(run) or _no_description(p, b) is None or again and b.get("caption_conf") is not None
    return any(ref not in b.get("desc_made", {}) for p in run["pages"] for b in pictures(p) if (b["id"] in ids if ids is not None else needs(p, b)))


def _versions(run):
    """The other results made from the same boxes: a picture has the same description in all of them."""
    return [r for r in _others(run) if r.get("boxes") == run["boxes"] and (r["composed"] or active(r))]


def set_descriptions(run, wanted, ref=None, seeker=None):
    """Switches the descriptions of a result on or off, has them written by another model or their captions looked for by another one."""
    ref = ref if ref in config.DESCRIPTORS else descriptor(run)["ref"]
    seeker = seeker if seeker in config.DECIDERS else decider(run)["ref"]
    for r in (run, *_versions(run)):
        _switch(r, wanted, ref, seeker)


def _switch(run, wanted, ref, seeker):
    opt = run["options"]
    with _choice_lock:
        if bool(opt.get("descriptions")) != wanted:  # it is for all the pictures again
            for _, b in _all_pictures(run):
                b.pop("desc_off", None)
        opt.update(descriptions=wanted, descriptor=ref, decider=seeker)
        for _, b in _all_pictures(run):
            _answer(run, b)
        _plan(run)
        _ask(run)


def set_pictures(run, ids, wanted):
    """Has some pictures described, or takes their description off, whatever the option says of the others."""
    ref = descriptor(run)["ref"]
    with _choice_lock:
        chosen = {(p["n"], b["type"], *b["bbox"]) for p, b in _all_pictures(run) if b["id"] in ids}
        for r in (run, *_versions(run)):
            for p, b in _all_pictures(r):
                if (p["n"], b["type"], *b["bbox"]) not in chosen:
                    continue
                b.pop("desc_hand", None)
                b.pop("desc_off", None)
                if wanted:
                    b["desc_hand"] = ref
                elif r["options"].get("descriptions"):
                    b["desc_off"] = True
                if p.get("ready", True):
                    _decide(r, p, b)
            _ask(r)


def _all_pictures(run):
    return [(p, b) for p in run["pages"] for b in pictures(p)]


def _ask(run):
    """Queues what is still to be written, after a choice of the user. A run already at work takes care of it by itself, if it is in time."""
    if _waiting(run):
        run["warnings"] = [w for w in run["warnings"] if w["key"] not in DESCRIBING]
        if not active(run):
            run.update(status="queued", phase=msg("describe_queued"), progress=0)
        _q.put(("describe", run["id"], None))
    else:
        if not undescribed(run):
            run["warnings"] = [w for w in run["warnings"] if w["key"] not in DESCRIBING]
        if run["status"] == "queued" and run["phase"]["key"] == "describe_queued":
            run.update(status="done", phase=msg("completed"), progress=100)
    if run["metrics"]:
        run["metrics"]["described"] = _described(run)
    save(run)


DESCRIBING = {"descriptions_failed", "descriptions_skipped", "captions_by_position", "extras_cancelled"}  # warnings that a new attempt makes old


def _describe_later(run):
    """Job for the descriptions asked for when the document was already there. The text is not read again."""
    if _waiting(run):
        T, t = {}, time.perf_counter()
        run.update(status="running", error=None)
        images = [run_dir(run) / f"page-{p['n']}.png" for p in run["pages"]]
        try:
            _describe_all(run, images, T, lambda phase, p: _tick(run, phase, p), lambda: run["id"] in _cancel)
        except servers.Cancelled:
            settle(run)
            run["warnings"].append(msg("extras_cancelled"))
        except Exception as e:  # the document is still good
            log.exception("Descriptions failed")
            settle(run)
            run["warnings"].append(msg("descriptions_skipped", detail=e.message if isinstance(e, AppError) else msg("unexpected", detail=str(e) or type(e).__name__)))
        m, spent = run["metrics"], time.perf_counter() - t
        m.update(described=_described(run), total_s=round(m["total_s"] + spent, 1), page_s=round((m["total_s"] + spent) / m["pages"], 1),
                 times={**m["times"], **{k: round(m["times"].get(k, 0) + v, 1) for k, v in T.items()}})
    elif not (run["status"] == "queued" and run["phase"]["key"] == "describe_queued"):
        return  # already done by another job
    run.update(status="done", phase=msg("completed"), progress=100)
    _close(run)


def _told(run):
    """What other results of the document know about the same pictures: texts, captions found by the decision model and choices of the user.

    None of it depends on the OCR model, except the data of a chart, which are only used with whole pages."""
    out = {}
    for r in _others(run):
        if whole(run) and r["model"] != run["model"]:
            continue
        for p, b in _all_pictures(r):
            if not p.get("ready", True):
                continue
            old = out.setdefault(_picture_key(p, b), {"made": {}})
            old["made"].update(b.get("desc_made", {}))
            old.update(hand=b.get("desc_hand"), off=b.get("desc_off") and r["options"].get("descriptions"))  # the latest result wins
            for ref, (caption, conf) in b.get("caption_made", {}).items():
                out.setdefault(_figure_key(p, b), {})[ref] = next((c["bbox"] for c in p["blocks"] if c["id"] == caption), None), conf
    return out


def _recall(run, page, b, told, choices=False):
    """Gives a picture what is already known about it. choices: also those of the user."""
    if not (old := told.get(_picture_key(page, b))):
        return
    if old["made"]:
        b["desc_made"] = {**old["made"], **b.get("desc_made", {})}
    for k in ("hand", "off") if choices else ():
        if old[k]:
            b[f"desc_{k}"] = old[k]
    for ref, (place, conf) in told.get(_figure_key(page, b), {}).items():
        caption = next((c["id"] for c in page["blocks"] if c["bbox"] == place), None)
        if caption or not place:
            b.setdefault("caption_made", {}).setdefault(ref, [caption, conf])
    _answer(run, b)


def _answer(run, b):
    """Gives a picture the caption chosen by the decision model of the run, if it has already answered. One found by its position wins."""
    if (made := b.get("caption_made")) and not (b.get("caption") and b.get("caption_conf") is None):
        b["caption"], b["caption_conf"] = made.get(decider(run)["ref"], [None, None])


def _share(run, page, b, ref):
    """Gives a new description to the other results with the same picture."""
    for r in _others(run):
        if r.get("boxes") != run["boxes"] or len(r["pages"]) < page["n"] or whole(run) and r["model"] != run["model"]:
            continue
        other = r["pages"][page["n"] - 1]
        for x in pictures(other):
            if (x["type"], x["bbox"]) != (b["type"], b["bbox"]):
                continue
            with _choice_lock:
                x.setdefault("desc_made", {})[ref] = b["desc_made"][ref]
                if other.get("ready", True) and not x["description"] and _writer(r, x) == ref and _wanted(r, other, x):
                    _decide(r, other, x)
                    if r["metrics"]:
                        r["metrics"]["described"] = _described(r)
                    if not undescribed(r):
                        r["warnings"] = [w for w in r["warnings"] if w["key"] not in ("descriptions_failed", "descriptions_skipped")]
            save(r)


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
        r = llm.chat(spec, img, DESCRIBE.format(context=context, length=length, answer=answer), 300, stop)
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
    """Writes the descriptions that are waiting. The user can ask for others meanwhile, or take some off: the list is made again after each one."""
    import cv2
    if not _waiting(run):
        return
    told, t, done, failed, ready, cur, img = _told(run), time.perf_counter(), 0, 0, None, None, None
    with _choice_lock:
        for p, b in _waiting(run):
            _recall(run, p, b, told)
            _decide(run, p, b)
    while True:
        if doubtful := _waiting(run, "desc_doubt"):
            begin, seeker = time.perf_counter(), decider(run)
            _find_captions(run, images, tick, 0)
            with _choice_lock:
                for p, b in doubtful:
                    if b.get("desc_doubt"):  # still wanted
                        _decide(run, p, b, sure=decider(run) is seeker)
            T["captions"] = T.get("captions", 0) + time.perf_counter() - begin
            continue
        if not (todo := _waiting(run, "desc_pending")):
            break
        p, b = next((x for x in todo if x[1].get("desc_hand")), todo[0])  # first those the user has pointed at
        ref = _writer(run, b)
        spec = config.DESCRIPTORS.get(ref) or config.DESCRIPTOR
        if spec is not ready:
            if not servers.ready(spec):
                run["warnings"].append(msg("descriptions_skipped", detail=msg("model_missing", model=spec["name"])))
                settle(run)
                break
            _make_room(run, spec)
            if note := servers.prepare(spec):
                run["warnings"].append(note)
            ready = spec
        tick(msg("phase_describe", item=done + 1, items=done + len(todo)), 100 * done / (done + len(todo)))
        if cur != p["n"]:
            cur, img = p["n"], cv2.imread(str(images[p["n"] - 1]))
        wanted, why, done = lambda: b.get("desc_pending") and _writer(run, b) == ref, None, done + 1
        try:
            text, secs = _write(run, spec, imaging.crop(img, b["bbox"], 12), b, lambda: stop() or not wanted())
        except servers.Cancelled:
            if stop() or wanted():
                raise
            continue  # taken off while it was being written
        except servers.ModelError as e:
            log.warning("Page %s, picture %s: %s", p["n"], b["id"], e.message)
            text, why, failed = "", e.message, failed + 1
        with _choice_lock:
            if text:
                b.setdefault("desc_made", {})[ref] = text
                b["desc_secs"] = round(secs, 2)
            if wanted():
                b["description"] = text
                b.pop("desc_pending")
                if why:
                    b["desc_note"] = why
        save(run)  # downloads take what is on disk
        if text:
            _share(run, p, b, ref)
    if failed:
        run["warnings"].append(msg("descriptions_failed", count=failed))
    T["descriptions"] = time.perf_counter() - t - T.get("captions", 0)


def _write(run, spec, crop, b, stop):
    """Description of a picture, and seconds. Who has only the Markdown cannot see a chart: there, its data too."""
    if not whole(run):
        return _describe(spec, crop, b, stop)[:2]
    text, secs, kind = _describe(spec, crop, b, stop, CAPTION_BESIDE_DATA)
    reader = config.MODELS.get(run["model"])
    if kind == "chart" and reader and (table := _chart_data(reader, crop, b["numbers"], stop)):
        text += "\n\n" + table
    return text, secs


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
        "reused": sum(bool(b.get("reused")) for b in blocks) or None,
        "noted": sum(bool(b.get("notes")) for b in blocks),
        "words": len(textfmt.words(text)), "chars": len(text),
        "layout_conf": rnd(sum(scores) / len(scores)) if scores else None,
        "agreement": rnd(textfmt.word_f1(text, " ".join(p["ref_text"] for p in run["pages"]))),
        "native_f1": rnd(textfmt.word_f1(text, native)),
        **compare.summary(run["pages"]),
        "described": _described(run),
    }
