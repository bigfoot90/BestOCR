"""Processing queue: one run at a time, so that runs do not compete for the CPU cores."""
import json
import logging
import queue
import re
import shutil
import threading
import time
import uuid

import httpx

from . import captions, compare, config, dmr, formatting, imaging, layout, recon, similarity, textfmt, verify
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
PAGE_NUMBER = re.compile(r"\W*(?:(?:pagina|pag|page|p|strona|str)\b\.?)?\s*\d{1,4}(?:\s*(?:/|-|di|of|z)\s*\d{1,4})?\W*", re.I)
RETYPED = {"chart", "signature", "stamp"}  # types an image can turn into after its description


def load_all():
    config.DATA.mkdir(parents=True, exist_ok=True)
    for f in config.DATA.glob("*/doc.json"):
        try:
            d = json.loads(f.read_text("utf-8"))
            if "resolution" not in d:  # documents uploaded with an earlier version
                d["resolution"] = safe_resolution(f.parent / d.get("file", "original"))
            DOCS[d["id"]] = d
            for g in f.parent.glob("runs/*/run.json"):
                r = json.loads(g.read_text("utf-8"))
                if r["status"] in ("queued", "running"):
                    r.update(status="error", error=msg("interrupted"))
                    _settle(r)
                RUNS[r["id"]] = r
        except (ValueError, KeyError) as e:
            log.warning("Unreadable data in %s: %s", f, e)
    threading.Thread(target=_worker, daemon=True).start()


def safe_resolution(path):
    """Resolution of the file; if it cannot be read, no option is hidden."""
    try:
        return imaging.resolution(path)
    except Exception as e:
        log.warning("Resolution not detected for %s: %s", path, e)
        return {"dpi": None, "estimated": False}


def doc_dir(doc_id):
    return config.DATA / doc_id


def run_dir(run):
    return doc_dir(run["doc"]) / "runs" / run["id"]


def save(run):
    with _save_lock:
        d = run_dir(run)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "run.tmp"
        tmp.write_text(json.dumps(run, ensure_ascii=False), "utf-8")
        tmp.replace(d / "run.json")


def start(doc_id, model, options):
    run = {"id": uuid.uuid4().hex[:12], "doc": doc_id, "model": model, "model_name": config.MODELS[model]["name"],
           "options": options, "status": "queued", "phase": msg("queued"), "progress": 0, "created": time.time(),
           "pages": [], "metrics": {}, "error": None, "warnings": []}
    RUNS[run["id"]] = run
    save(run)
    _q.put(run["id"])
    return run


def recheck(run, hidden):
    """Queues the verification only, with the box types to leave out."""
    run.update(status="queued", phase=msg("verify_queued"), progress=0)
    _q.put((run["id"], sorted(hidden)))


def cancel(run_id):
    _cancel.add(run_id)


def delete_doc(doc_id):
    for r in [r for r in RUNS.values() if r["doc"] == doc_id]:
        cancel(r["id"])
        RUNS.pop(r["id"], None)
    DOCS.pop(doc_id, None)
    shutil.rmtree(doc_dir(doc_id), ignore_errors=True)


def _worker():
    while True:
        job = _q.get()
        run_id, hidden = job if isinstance(job, tuple) else (job, None)
        run = RUNS.get(run_id)
        if not run:
            continue
        if hidden is not None:
            _recheck(run, hidden)
            continue
        try:
            _process(run)
            run.update(status="done", phase=msg("completed"), progress=100)
        except dmr.Cancelled:
            run.update(status="cancelled", phase=msg("cancelled"))
        except AppError as e:
            log.exception("Run %s failed", run["id"])
            run.update(status="error", phase=msg("failed"), error=e.message)
        except Exception as e:
            log.exception("Run %s failed", run["id"])
            run.update(status="error", phase=msg("failed"), error=msg("unexpected", detail=str(e) or type(e).__name__))
        _settle(run)
        _cancel.discard(run["id"])
        if run["id"] in RUNS:
            save(run)


def _settle(run):
    """No description is on its way any more."""
    for p in run.get("pages", []):
        for b in p["blocks"]:
            b.pop("desc_pending", None)


def _recheck(run, hidden):
    run["status"] = "running"
    try:
        _verify(run, hidden, lambda phase, p: _tick(run, phase, p), 0)
        run["metrics"].update(compare.summary(run["pages"]))
    except dmr.Cancelled:
        run["warnings"].append(msg("verify_cancelled"))
    _cancel.discard(run["id"])
    run.update(status="done", phase=msg("completed"), progress=100)
    if run["id"] in RUNS:
        save(run)


def _tick(run, phase, p):
    run["phase"], run["progress"] = phase, int(p)
    if run["id"] in _cancel:
        raise dmr.Cancelled()


def _verify(run, hidden, tick, base, end=100):
    """Compares each rebuilt page with the original. An error here does not invalidate the recognition."""
    run["hidden"] = list(hidden)
    run["warnings"] = [w for w in run["warnings"] if not w["key"].startswith("verify_")]
    n = len(run["pages"])
    judge = _judge(run)
    for i, p in enumerate(run["pages"]):
        at = lambda k, m: tick(msg("phase_verify_jev", page=i + 1, pages=n, item=k + 1, items=m), base + (end - base) * (i + k / m) / n)
        tick(msg("phase_verify", page=i + 1, pages=n), base + (end - base) * i / n)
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
    spec = config.DECIDER
    if not dmr.has(spec["ref"], dmr.available()):
        run["warnings"].append(msg("verify_jev_missing", model=spec["name"]))
        return None
    if note := dmr.configure(spec):
        run["warnings"].append(msg("verify_context", detail=note))
    return lambda *a: similarity.judge(spec, *a)


def _process(run):
    spec, opt = config.MODELS[run["model"]], run["options"]
    doc = DOCS[run["doc"]]
    src = doc_dir(doc["id"]) / doc["file"]
    stop = lambda: run["id"] in _cancel
    t_start = time.perf_counter()
    T = {"preparation": 0.0, "layout": 0.0, "lines": 0.0, "ocr": 0.0, "descriptions": 0.0, "verification": 0.0}
    n = doc["pages"]
    run["status"] = "running"
    if spec["engine"] == "dmr":
        run["phase"], run["context"] = msg("phase_prepare", model=spec["name"]), spec["context"]
        note = dmr.configure(spec)
        if note:
            run["warnings"].append(note)
    out = run_dir(run)
    out.mkdir(parents=True, exist_ok=True)
    images = []
    # Progress: pages up to `share`, verification up to `top`, then the descriptions.
    share, top = (55, 60) if opt["descriptions"] else (92, 100)
    describe = opt["descriptions"] and dmr.has(config.DESCRIPTOR["ref"], dmr.available())

    tick = lambda phase, p: _tick(run, phase, p)

    for i in range(n):
        base = share * i / n
        tick(msg("phase_layout", page=i + 1, pages=n), base)
        t = time.perf_counter()
        img, dpi, native = imaging.load_page(src, i, opt["dpi"])
        angle = imaging.skew_angle(img)
        if angle:
            img = imaging.rotate(img, angle)
        path = out / f"page-{i + 1}.png"
        path.write_bytes(imaging.png(img))
        images.append(path)
        T["preparation"] += time.perf_counter() - t
        page = {"n": i + 1, "w": img.shape[1], "h": img.shape[0], "dpi": round(dpi, 2), "angle": round(angle, 2),
                "ready": False, "native": native, "lines": [], "blocks": [], "columns": [], "ref_text": ""}

        t = time.perf_counter()
        lines = layout.ocr_lines(img)
        page["lines"] = [{"text": l["text"], "bbox": [round(v, 1) for v in l["bbox"]]} for l in lines]
        T["lines"] += time.perf_counter() - t
        t = time.perf_counter()
        if spec["engine"] == "structure":
            tick(msg("phase_structure", page=i + 1, pages=n), base)
            blocks = _structure(path, opt.get("language", "it"))
            run["layout_model"] = "PP-StructureV3"
            T["ocr"] += time.perf_counter() - t
        else:
            blocks, run["layout_model"], warn = layout.detect(img, opt["layout"])
            if warn and warn not in run["warnings"]:
                run["warnings"].append(warn)
            T["layout"] += time.perf_counter() - t
        blocks = _complete(img, blocks, lines, spec)
        # The order given by PP-StructureV3 mixed columns and headings in the tests: geometry is used instead.
        model_order = run["layout_model"].startswith("PP-DocLayoutV")
        blocks = _place(blocks, page, model_order)
        for j, b in enumerate(blocks):
            b.update(id=f"p{i + 1}b{j + 1}", status=b.get("status", "pending"), text=b.get("text", ""),
                     table=b.get("table"), description="", secs=0, tokens=0)
        page["blocks"] = blocks
        run["pages"].append(page)

        if spec["engine"] == "dmr":
            for j, b in enumerate(blocks):
                tick(msg("phase_block", page=i + 1, pages=n, item=j + 1, items=len(blocks)),
                     base + share / n * (0.1 + 0.9 * j / max(1, len(blocks))))
                t = time.perf_counter()
                _recognize(spec, img, b, stop, blocks)
                T["ocr"] += time.perf_counter() - t
        page["ref_text"] = " ".join(l["text"] for l in lines if l["score"] > 0.8)
        _finish_page(img, page)
        if describe:
            _own_captions(page)
            for b in page["blocks"]:
                # Pictures that may have a caption on the sheet wait for the decision model: no loader until it is known.
                doubtful = b["type"] in ("image", "chart") and not b.get("caption") and captions.candidates(b, page["blocks"], page)
                if _no_description(page, b) is None and not doubtful:
                    b["desc_pending"] = True
        page["ready"] = True  # can be looked at while the rest goes on
        save(run)

    t = time.perf_counter()
    _verify(run, [], tick, share, top)
    T["verification"] = time.perf_counter() - t
    save(run)
    if opt["descriptions"]:
        try:
            _describe_all(run, images, T, tick, stop, top, 100)
        except dmr.Cancelled:
            if run["id"] not in RUNS:  # the document was deleted
                raise
            run["warnings"].append(msg("descriptions_cancelled"))  # the pages are complete: they are kept
    run["metrics"] = metrics(run, T, time.perf_counter() - t_start)


def _structure(path, language):
    try:
        r = httpx.post(config.STRUCTURE_URL + "/analyze", files={"file": path.read_bytes()}, data={"language": language},
                       timeout=httpx.Timeout(10, read=1800), trust_env=False)
        if r.status_code != 200:
            raise dmr.ModelError("structure_status", detail=r.text[:300])
    except httpx.HTTPError as e:
        raise dmr.Unreachable("structure_unreachable", detail=str(e) or type(e).__name__) from e
    blocks = []
    for b in r.json()["blocks"]:
        kind = config.LABELS.get(b["label"], "text")
        if not kind:
            continue
        nb = {"type": kind, "raw": b["label"], "bbox": b["bbox"], "score": b.get("score"), "status": "ok"}
        content = b.get("content") or ""
        if kind == "table":
            nb["table"] = textfmt.parse_table(content)
            if not nb["table"]:
                nb.update(status="failed", notes=[msg("table_not_parsed")], text=content)
        elif kind == "formula":
            _set_formula(nb, content)
        else:
            nb["text"] = textfmt.reflow(content)
        blocks.append(nb)
    return blocks


def _complete(img, blocks, lines, spec):
    """Fixes the cases the layout does not cover: stamps, signatures and lines left out."""
    for b in blocks:
        if b["type"] == "image" and imaging.looks_like_stamp(img, b["bbox"]):
            b["type"] = "stamp"
        elif b["type"] == "image" and imaging.looks_like_signature(img, b["bbox"]):
            b["type"] = "signature"
    for b in blocks:
        if b["type"] in ("image", "signature"):
            b["text"] = ""  # scattered text read inside a picture: the crop is kept
    good = [l for l in lines if l["score"] > 0.85]
    weak = [b for b in blocks if b["type"] in config.TYPES and b["type"] not in config.DESCRIBED
            and not any(layout.inside(l["bbox"], b["bbox"]) > 0.4 for l in good)]
    solid = [b["bbox"] for b in blocks if b not in weak] + [l["bbox"] for l in good]
    marks = imaging.find_marks(img, solid)
    for m in marks:
        blocks = [b for b in blocks if not (b in weak and layout.inside(b["bbox"], m["bbox"]) > 0.3)]
        blocks.append({**m, "raw": "heuristic", "score": None, "status": "ok" if spec["engine"] == "structure" else "pending"})
    for l in recon.attach_lines(blocks, lines):
        if l["score"] > 0.85 and len(l["text"].strip()) > 1:
            blocks.append({"type": "text", "raw": "uncovered_line", "bbox": l["bbox"], "score": None,
                           "lines": [l], **({"status": "ok", "text": l["text"]} if spec["engine"] == "structure" else {})})
    return blocks


def _place(blocks, page, model_order):
    """Reading order. Blocks added after the layout are placed by geometry."""
    W, H = page["w"], page["h"]
    geo = recon.reading_order(blocks, W, H, False)
    if model_order:
        added = [b for b in geo if b.get("score") is None and b["raw"] in ("heuristic", "uncovered_line")]
        main = [b for b in blocks if b not in added]
        for b in added:
            k = geo.index(b)
            prev = next((p for p in reversed(geo[:k]) if p in main), None)
            main.insert(main.index(prev) + 1 if prev is not None else 0, b)
        ordered = main
    else:
        ordered = geo
    for f in recon.bands(blocks, W, H):
        if len(f["cols"]) > 1:
            for c in f["cols"]:
                if any(b["type"] in ("text", "heading") for b in c["blocks"]):
                    page["columns"].append([c["x1"], min(b["bbox"][1] for b in c["blocks"]),
                                            c["x2"], max(b["bbox"][3] for b in c["blocks"])])
    return ordered


def _recognize(spec, img, b, stop, blocks=()):
    kind = b["type"]
    key = kind if kind in ("table", "formula", "chart", "stamp") else "text"
    if kind in ("image", "signature") or key not in spec["prompt"]:
        b["status"] = "ok"  # the original crop is kept
        return
    try:
        r = dmr.chat(spec, imaging.crop(img, recon.text_area(b, blocks) if key == "text" else b["bbox"], 0 if key == "text" else 8), spec["prompt"][key],
                     4096 if key in ("table", "chart") else 2048, stop, stop_loops=key != "table")
    except dmr.ModelError as e:
        b.update(status="failed", notes=[e.message])
        _fallback(b)
        if isinstance(e, dmr.Unreachable):
            raise
        return
    b.update(status="ok", secs=round(r["secs"], 2), tokens=r["tokens"], gen_secs=round(r["gen_secs"], 3))
    if r["truncated"] or r["loop"]:
        b["notes"] = [msg("answer_truncated" if r["truncated"] else "loop_stopped")]
    if key in ("table", "chart"):
        b["table"] = textfmt.parse_table(r["text"])
        if not b["table"]:
            b["text"] = r["text"]
            if key == "table":
                b.update(status="failed", notes=[msg("table_not_parsed")])
    elif key == "formula":
        _set_formula(b, r["text"], cut=r["truncated"] or r["loop"])
    else:
        t = textfmt.reflow(r["text"])
        b["text"] = re.sub(r"^#{1,6}\s+", "", t, flags=re.M)
        if re.fullmatch(r"\$[^$]*[\\^_=][^$]*\$|\$\$[^$]+\$\$", b["text"]):
            b.update(type="formula", text=textfmt.clean_formula(b["text"]))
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
        if b["type"] in ("header", "footer") and PAGE_NUMBER.fullmatch(b["text"]):
            b["type"] = "page_number"  # the layout model does not always tell it from a footer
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
    heads = [b for b in page["blocks"] if b["type"] == "heading"]
    if page["n"] == 1 and heads and not any(b["type"] == "title" for b in page["blocks"]):
        top = max(heads, key=lambda b: b["style"]["size"])  # the document title stands out from the others
        rest = [b["style"]["size"] for b in page["blocks"] if b is not top and b.get("style", {}).get("size")]
        if top["bbox"][1] < page["h"] * 0.35 and rest and top["style"]["size"] >= 1.25 * max(rest):
            top["type"] = "title"
    for b in page["blocks"]:
        b.pop("lines", None)
    page["ink"] = verify.ink_coverage(img, page["blocks"])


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
    figs = [(p, b) for p, b in figs if not b.get("caption") and captions.candidates(b, p["blocks"], p)]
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


def _describe(spec, img, b, stop):
    """Type, description and seconds. A generic image that turns out to be something else is described again as such."""
    kind, secs = b["type"], 0
    while True:
        context, length = CAPTION[kind]
        if kind in ("chart", "table") and b.get("table"):
            context += " Use these data, already extracted:\n" + textfmt.table_md(b["table"])[:3000]
        answer = ANSWER_WITH_TYPE if kind == "image" else ANSWER
        r = dmr.chat(spec, img, DESCRIBE.format(context=context, length=length, answer=answer), 300, stop)
        secs += r["secs"]
        found, description = _parse(r["text"], r["truncated"])
        if kind != "image" or found not in RETYPED:
            return kind, description, secs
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


def _describe_all(run, images, T, tick, stop, share, top):
    import cv2
    t = time.perf_counter()
    _find_captions(run, images, tick, share)
    T["captions"] = time.perf_counter() - t
    todo = []
    for p in run["pages"]:
        for b in p["blocks"]:
            why = _no_description(p, b)
            if why is None:
                todo.append((p, b))
            else:
                b.pop("desc_pending", None)
                if why:
                    b["desc_note"] = why
    if not todo:
        return
    spec = config.DESCRIPTOR
    if not dmr.has(spec["ref"], dmr.available()):
        run["warnings"].append(msg("descriptions_skipped", detail=msg("model_missing", model=spec["name"])))
        return
    for _, b in todo:
        b["desc_pending"] = True
    note = dmr.configure(spec)
    if note:
        run["warnings"].append(note)
    t, cur, img, failed = time.perf_counter(), None, None, 0
    for k, (p, b) in enumerate(todo):
        tick(msg("phase_describe", item=k + 1, items=len(todo)), share + (top - share) * k / len(todo))
        if cur != p["n"]:
            cur, img = p["n"], cv2.imread(str(images[p["n"] - 1]))
        try:
            b["type"], b["description"], secs = _describe(spec, imaging.crop(img, b["bbox"], 12), b, stop)
        except dmr.ModelError as e:
            b["desc_note"], failed = e.message, failed + 1
            b.pop("desc_pending", None)
            continue
        b["desc_secs"] = round(secs, 2)
        b.pop("desc_pending", None)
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
        "noted": sum(bool(b.get("notes")) for b in blocks),
        "words": len(textfmt.words(text)), "chars": len(text),
        "layout_conf": rnd(sum(scores) / len(scores)) if scores else None,
        "agreement": rnd(textfmt.word_f1(text, " ".join(p["ref_text"] for p in run["pages"]))),
        "native_f1": rnd(textfmt.word_f1(text, native)),
        **verify.summary(run["pages"]), **compare.summary(run["pages"]),
        "described": sum(bool(b["description"]) for b in blocks),
    }
