"""Tests without models: conversions, reconstruction, exports and API. Run: pytest tests

Italian and Polish strings are sample documents, not messages."""
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import types
import zipfile
from functools import partial
from pathlib import Path

import cv2
import numpy as np
import pytest

os.environ["DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))
from bestocr import additions, boxes, compare, config, content, engine, export, formatting, imaging, layout, llm, missing, pages, recon, render, servers, textfmt as T  # noqa: E402

SAMPLE = Path(__file__).parent / "samples"


def test_otsl_merged_cells():
    t = T.parse_table("<fcel>A<lcel><fcel>B<nl><fcel>1<fcel>2<ucel><nl>")
    assert (t[0][0]["cs"], t[0][1]["rs"], T.table_width(t)) == (2, 2, 3)
    assert "<table>" in T.table_md(t)


def test_hostile_html_is_neutralised():
    t = T.parse_table('<table><tr><td onclick="x()"><img src=x onerror=alert(1)>&lt;script&gt;a</td><td colspan="9999">b</td></tr></table>')
    h = T.table_html(t)
    assert "<script" not in h and "onerror" not in h and "onclick" not in h
    assert T.table_width(t) <= 101


def test_table_without_grid():
    assert T.parse_table("nessuna tabella") is None


def test_reflow():
    assert T.reflow("una riga abbastanza lun-\nga che prosegue qui\nfine") == "una riga abbastanza lunga che prosegue qui fine"
    assert T.reflow("- uno\n- due") == "- uno\n- due"


def test_prices_are_not_formulas():
    assert all(k == "text" for k, _ in T.inline("costa $5 oppure $10 al mese"))
    assert ("math", "x^2") in T.inline("dove $x^2$ vale")


def test_formula_digits_joined():
    assert T.clean_formula("$$\\frac {F}{1 2}$$") == "\\frac {F}{12}"


def test_looping():
    assert llm.looping("inizio " + "abc " * 100)
    assert not llm.looping(" ".join(str(i) for i in range(300)))


@pytest.mark.parametrize("piece, times, loop", [("abc ", 500, True), ("Una frase che si ripete sempre uguale, fino alla fine della risposta. ", 40, True), ("<ecel>", 80, False), ("." * 60, 3, False),
                                                ("<fcel>0,00", 60, False)])
def test_looping_pages(piece, times, loop):
    assert llm.endless("Un modulo da compilare. " + piece * times) == loop


def test_f1():
    assert T.word_f1("a b c", "a b c") == 1
    assert T.word_f1("a b", "c d") == 0
    assert T.word_f1("", "c") is None


def test_model_names():
    assert servers._tagged("huggingface.co/PaddlePaddle/X-GGUF:latest") == servers._tagged("hf.co/PaddlePaddle/X-GGUF")


JEV = "hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M"  # the first of the models that look for captions


def B(i, kind, box, text="", **k):
    return {"id": i, "type": kind, "bbox": box, "text": text, "table": None, "description": "", "raw": "", "score": 1,
            "status": "ok", "style": {"size": 11, "align": "left"}, **k}


def test_bands_and_columns():
    b = [B("t", "title", [100, 50, 900, 90]), B("a", "text", [100, 120, 480, 300]), B("b", "text", [520, 120, 900, 260]),
         B("c", "text", [520, 280, 900, 420]), B("d", "heading", [100, 450, 500, 480])]
    f = recon.bands(b, 1000, 1400)
    assert [len(x["cols"]) for x in f] == [1, 2, 1]
    assert [x["id"] for x in recon.reading_order(b[::-1], 1000, 1400, False)] == ["t", "a", "b", "c", "d"]


@pytest.fixture
def run(tmp_path):
    (tmp_path / "page-1.png").write_bytes(imaging.png(np.full((1400, 1000, 3), 255, np.uint8)))
    (tmp_path / "page-2.png").write_bytes(imaging.png(np.full((1400, 1000, 3), 255, np.uint8)))
    tab = T.parse_table("<table><tr><td colspan=2>A &amp; B</td></tr><tr><td>1</td><td>2</td></tr></table>")
    blocks = [B("p1b1", "title", [100, 50, 900, 90], "Titolo <b>&"), B("p1b2", "text", [100, 120, 480, 300], "colonna uno con $x^2$"),
              B("p1b3", "text", [520, 120, 900, 300], "colonna due \x0b"), B("p1b4", "table", [100, 320, 900, 420], table=tab, description="Una tabella."),
              B("p1b5", "formula", [100, 450, 900, 500], "E=mc^2"), B("p1b6", "formula", [100, 510, 900, 550], "\\frac{a"),
              B("p1b7", "image", [100, 600, 500, 900], description="Una <i>figura</i>.")]
    page = lambda n, bl: {"n": n, "w": 1000, "h": 1400, "dpi": 120, "blocks": bl, "columns": []}
    return {"pages": [page(1, blocks), page(2, [])]}, tmp_path


def test_docx(run):
    from docx import Document
    data = export.docx(*run)
    d = Document(io.BytesIO(data))
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    text = "\n".join(p.text for p in d.paragraphs)
    assert "colonna uno" in text and "Una tabella." in text and "\\frac{a" in text
    assert re.search(r'<w:cols[^>]*w:num="2"', xml) and "<m:oMath" in xml and 'w:type="column"' in xml
    assert len(d.tables) == 1 and "graphicData" in xml


@pytest.mark.parametrize("fmt,magic", [("pdf", b"%PDF"), ("doc", b"\xd0\xcf\x11\xe0")])
def test_office(run, fmt, magic):
    assert export.office(export.docx(*run), fmt, run[0]["pages"]).startswith(magic)


def test_html_and_markdown(run):
    h = render.page_html(run[0]["pages"][0], "/x/")
    assert "Titolo &lt;b&gt;&amp;" in h and "<i>figura" not in h
    assert h.count("data-y=") == len(run[0]["pages"][0]["blocks"]) == h.count("data-h=")
    z = zipfile.ZipFile(io.BytesIO(export.markdown_zip(*run)))
    assert "images/p1b7.png" in z.namelist() and "\n> Una <i>figura</i>.\n" in z.read("document.md").decode()


def test_markdown_of_each_page(run):
    r = {**run[0], "pages": run[0]["pages"][:1] * 2}
    first, second = render.markdown_pages(r)  # the interface shows them as pages
    assert first == second and render.markdown(r) == f"{first}\n\n---\n\n{second}\n"


def test_deskew():
    img, dpi, native, known = imaging.load_page(SAMPLE / "report.png", 0, 200)
    assert abs(imaging.skew_angle(img) + 0.7) < 0.15 and native == "" and round(dpi) == 200 and known
    assert abs(imaging.skew_angle(imaging.rotate(img, -0.7))) < 0.15


def test_dpi_shrinks_but_never_enlarges():
    a = imaging.load_page(SAMPLE / "report.png", 0, 100)[0].shape[0]
    b = imaging.load_page(SAMPLE / "report.png", 0, 400)[0].shape[0]
    assert round(b / a, 1) == 2.0


def test_signature_and_stamp():
    img = imaging.rotate(imaging.load_page(SAMPLE / "report.png", 0, 200)[0], -0.7)
    assert imaging.looks_like_signature(img, [922, 1997, 1394, 2133])
    assert imaging.looks_like_stamp(img, [196, 1897, 489, 2182])
    for box in ([855, 870, 1528, 1271], [144, 893, 779, 1253], [115, 229, 805, 444], [276, 121, 1373, 184]):
        assert not imaging.looks_like_signature(img, box) and not imaging.looks_like_stamp(img, box)


@pytest.fixture(scope="session")
def client():
    """One server for all the tests, because each start adds a thread that takes the jobs."""
    from fastapi.testclient import TestClient
    from bestocr.main import app
    with TestClient(app) as c:
        yield c


def test_api(client):
    up = lambda n, b: client.post("/api/documents", files={"file": (n, b)})
    assert up("a.txt", b"ciao").json() == {"detail": {"key": "format_not_supported"}}
    assert up("a.pdf", b"%PDF-rotto").status_code == 422
    r = up("../../x.png", (SAMPLE / "report.png").read_bytes())
    d = r.json()
    assert r.status_code == 200 and "/" not in d["name"] and d["pages"] == 1
    assert client.get(f"/api/documents/{d['id']}/preview/1").headers["content-type"] == "image/jpeg"
    assert client.post(f"/api/documents/{d['id']}/runs", json={"model": "glm-ocr"}).json()["detail"]["key"] == "layout_not_found"
    assert client.post(f"/api/documents/{d['id']}/layout", json={"dpi": 9000}).status_code == 422
    assert client.post(f"/api/documents/{d['id']}/layout", json={"sheet": "B52"}).json()["detail"]["key"] == "sheet_not_valid"
    assert client.delete(f"/api/documents/{d['id']}", headers={"origin": "http://hostile.example"}).status_code == 403
    assert client.delete(f"/api/documents/{d['id']}").status_code == 200
    assert not engine.doc_dir(d["id"]).exists()
    assert len(client.get("/api/config").json()["models"]) == 6


def test_restart_marks_interrupted_runs(client):
    d = engine.config.DATA / "doc1"
    (d / "runs/r1").mkdir(parents=True)
    (d / "doc.json").write_text(json.dumps({"id": "doc1", "created": 0}))
    (d / "runs/r1/run.json").write_text(json.dumps({"id": "r1", "doc": "doc1", "status": "running", "options": {}}))
    engine.load_all()
    assert engine.RUNS["r1"]["status"] == "error" and engine.RUNS["r1"]["error"] == {"key": "interrupted"}


def test_formula_and_columns_in_pdf(run):
    """The formula must appear in the PDF: without LibreOffice Math it silently disappears."""
    import pypdfium2 as pdfium
    r, d = run
    r["pages"][0]["blocks"] = [B("p1b1", "text", [100, 100, 480, 160], "primo lato"), B("p1b2", "image", [100, 170, 480, 300], description="Descritta."),
                               B("p1b3", "text", [520, 100, 900, 160], "secondo lato"), B("p1b4", "formula", [100, 500, 900, 560], "Q+W=Z")]
    r["pages"] = r["pages"][:1]
    pdf = pdfium.PdfDocument(export.office(export.docx(r, d), "pdf", r["pages"]))
    page = pdf[0].get_textpage()
    text = page.get_text_bounded()
    assert "primo lato" in text and "Descritta." in text and "Z" in text
    y = lambda s: page.get_charbox(page.search(s).get_next()[0])[3]
    assert abs(y("primo lato") - y("secondo lato")) < 2


def L(text, box):
    return {"text": text, "bbox": box, "score": 0.99}


def test_differences_between_readings():
    from bestocr import compare
    w = lambda *r: compare.words([L(t, [0, i * 30, 300, i * 30 + 20]) for i, t in enumerate(r)])
    assert compare.diff(w("impianto di illumi-", "nazione e di"), w("impianto di", "illuminazione e di")) == (0, [])
    d, f = compare.diff(w("costo del 12 per cento"), w("costo del12 per cento"))
    assert d == 1 and [(x["orig"], x["res"]) for x in f] == [("del 12", "del12")]
    assert compare.diff(w("a uno", "b due"), w("b due", "a uno"), table=True)[0] == 0


def _page(tmp_path, word):
    """Original with a paragraph and an image, result with a chosen word."""
    import cv2
    img = np.full((1400, 1000, 3), 255, np.uint8)
    cv2.putText(img, "Consumo totale 125 euro", (100, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 3)
    cv2.putText(img, "FUORI DAI RIQUADRI", (100, 1200), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 3)
    cv2.circle(img, (300, 500), 120, (200, 0, 0), -1)
    (tmp_path / "page-1.png").write_bytes(imaging.png(img))
    blocks = [B("p1b1", "text", [95, 115, 560, 160], f"Consumo totale {word} euro", style={"size": 20, "align": "left"}),
              B("p1b2", "image", [180, 380, 420, 620], description="Descrizione lunga. " * 200)]
    return {"n": 1, "w": 1000, "h": 1400, "dpi": 120, "blocks": blocks, "columns": []}


def test_comparison_with_original(tmp_path):
    ocr = config.similarities()["pp-ocrv6"]
    ok = compare.compare_page(_page(tmp_path, "125"), tmp_path, check=ocr)
    assert ok["text"] == 1 and ok["diffs"] == [] and ok["layout"] > 0.8  # descriptions do not count
    assert (tmp_path / "compare-1-overlay.jpg").exists()
    ko = compare.compare_page(_page(tmp_path, "725"), tmp_path, ("image",), ocr)
    assert ko["text"] < 1 and [(d["orig"], d["res"]) for d in ko["diffs"]] == [("125", "725")]
    assert compare.compare_page(_page(tmp_path, "125"), tmp_path, ("image", "text"), ocr) is None


def test_missing_pieces_are_found_without_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(compare.layout, "ocr_lines", lambda img: pytest.fail("nothing must be read again"))
    page = _page(tmp_path, "125")
    out = compare.compare_page(page, tmp_path)
    assert [m["block"] for m in out["missing"]] == [None] and out["found"] < 1 and out["text"] is None  # the line in no box
    x1, y1, x2, y2 = out["missing"][0]["bbox"]
    assert x1 < 110 and x2 > 400 and 1150 < y1 < y2 < 1220 and (tmp_path / "compare-1-missing-1.jpg").exists()
    page["blocks"][1]["bbox"] = [0, 0, 5, 5]  # now the image is in no box either
    assert len(compare.compare_page(page, tmp_path)["missing"]) == 2
    empty = compare.compare_page({**page, "blocks": []}, tmp_path)
    assert len(empty["missing"]) == 3 and empty["found"] == 0


def test_a_shorter_block_is_reported():
    a, b = np.zeros((1000, 800), bool), np.zeros((1000, 800), bool)
    blocks = [B(f"p1b{i}", "text", [100, i * 200, 700, i * 200 + 120], "x", style={"size": 11}) for i in range(4)]
    for i in range(4):
        for row in range(5):
            a[i * 200 + row * 24 + 4:i * 200 + row * 24 + 14, 100:700:2] = True
            b[i * 200 + row * 24 + 4:i * 200 + row * 24 + 14, 100:680:2] = i != 2 or row < 4  # the last row of one is lost
    a[900:903, 300:303] = a[950, 100:700] = True  # a speck and a line do not count
    pieces, found = missing.find(a, b, blocks, {k["id"]: k["bbox"] for k in blocks}, 150)
    assert [p["block"] for p in pieces] == ["p1b2"] and 0.7 < pieces[0]["found"] < 0.87 and 0.9 < found < 1


def test_layout_similarity():
    a = np.zeros((800, 800), bool)
    a[100:200, 100:400] = True
    assert compare.layout_similarity(a, a) == 1 and compare.layout_similarity(a, a[::-1]) == 0


def test_cer_wer():
    from bestocr import verify
    pages = [{"blocks": [B("a", "text", [0, 0, 1, 1], "il gatto nero")]}]
    assert verify.against_reference(pages, "il  gatto\nnero")["cer"] == 0
    r = verify.against_reference(pages, "il gatto vero")
    assert r["wer"] == round(1 / 3, 4) and 0 < r["cer"] < 0.1


@pytest.mark.parametrize("codes,calls,warn", [([202], 1, False), ([409, 202], 2, False), ([500], 1, True), ([409, 409], 2, True)])
def test_context(monkeypatch, codes, calls, warn):
    import httpx
    sent = []
    monkeypatch.setattr(servers.time, "sleep", lambda s: None)
    monkeypatch.setattr(servers.httpx, "request", lambda method, u, json, **k: sent.append(json) or httpx.Response(codes[len(sent) - 1]))
    spec = engine.config.MODELS["paddleocr-vl"]
    note = servers.prepare(spec, tries=2)
    assert len(sent) == calls and sent[0]["context-size"] == 16384 and bool(note) == warn


def test_unread_formula_stays_an_image():
    assert render.needs_crop(B("a", "formula", [0, 0, 1, 1], ""))


def test_recovered_space():
    assert export._absorb(40, 10) == (30, 0)
    assert export._absorb(10, 40) == (3, 33)
    assert export._absorb(0, 5) == (0, 5)


def test_own_captions():
    fig = lambda i, x1, x2, y1=100, y2=400, kind="image": B(i, kind, [x1, y1, x2, y2])
    cap = lambda box, text, kind="caption", **k: B("c", kind, box, text, **k)
    own = lambda *b: recon.own_captions(list(b), 1400)
    a = fig("a", 100, 500)
    assert own(a, cap([200, 410, 400, 430], "Figura 1. La sede centrale")) == {"a": "c"}
    assert own(a, cap([200, 70, 400, 95], "Veduta della sede")) == {"a": "c"}
    assert own(a, cap([200, 410, 400, 430], "Fig. 2: la sede centrale", "text")) == {"a": "c"}
    assert own(a, cap([200, 410, 400, 430], "Figura 1")) == {}  # bare label
    assert own(a, cap([200, 410, 400, 430], "Un paragrafo qualsiasi del testo", "text")) == {}
    assert own(a, cap([200, 800, 400, 830], "Figura 1. La sede centrale")) == {}  # too far
    assert own(a, cap([200, 410, 400, 430], "Tabella 1. Consumi per sede")) == {}
    assert own(a, cap([200, 410, 400, 430], "Fonte: archivio della sede", raw="vision_footnote")) == {}
    # The caption goes to the closest figure, not to the following one.
    assert own(a, cap([200, 410, 400, 430], "Figura 1. La sede centrale"), fig("b", 100, 500, 450, 700)) == {"a": "c"}
    assert own(a, fig("b", 520, 900), cap([150, 410, 850, 430], "Figura 1. Prima e dopo i lavori")) == {"a": "c", "b": "c"}


def test_caption_choice(monkeypatch):
    from bestocr import captions
    page = {"w": 1000, "h": 1400}
    f, body = B("f", "image", [500, 100, 900, 400]), B("p", "text", [60, 450, 940, 600], "Un paragrafo largo quanto la pagina")
    side, other = B("s", "text", [300, 200, 480, 260], "Il ponte dopo il restauro"), B("o", "caption", [500, 410, 900, 430], "La piazza vista da nord")
    bl = [f, body, side, other]
    assert [b["id"] for b in captions.candidates(f, bl, page, {"o"})] == ["s"]  # no paragraphs, no captions of other figures
    sent = []
    monkeypatch.setattr(llm, "choose", lambda spec, img, system, prompt, letters: sent.append((prompt, letters)) or {"A": 0.2, "B": 0.7, "C": 0.1})
    img = np.full((1400, 1000, 3), 255, np.uint8)
    cap, p = captions.find({}, img, f, bl, page)
    assert cap["id"] == "s" and p == 0.7 and sent[0][1] == "ABC" and "to the left" in sent[0][0]
    assert (img == 255).all()  # boxes are drawn on a copy
    monkeypatch.setattr(llm, "choose", lambda *a: {"C": 1.0})
    assert captions.find({}, img, f, bl, page) == (None, 1.0)


def test_letter_probabilities(monkeypatch):
    import httpx
    top = lambda *t: {"top_logprobs": [{"token": k, "logprob": np.log(v)} for k, v in t]}
    body = {"choices": [{"logprobs": {"content": [top(("\n", 0.9)), top(("A", 0.3), (" A", 0.3), ("B", 0.2), ("Z", 0.1))]}}]}
    monkeypatch.setattr(servers.httpx, "request", lambda *a, **k: httpx.Response(200, json=body))
    spec = engine.config.DECIDERS[JEV]
    p = llm.choose(spec, np.zeros((400, 400, 3), np.uint8), "s", "q", "AB")
    assert round(p["A"], 2) == 0.75 and set(p) == {"A", "B"}
    monkeypatch.setattr(servers.httpx, "request", lambda *a, **k: httpx.Response(200, json={"choices": []}))
    with pytest.raises(servers.ModelError):
        llm.choose(spec, np.zeros((400, 400, 3), np.uint8), "s", "q", "AB")


@pytest.mark.parametrize("ready", [True, False])
def test_caption_from_model_or_position(monkeypatch, tmp_path, ready):
    import cv2
    from bestocr import captions
    cv2.imwrite(str(tmp_path / "p.png"), np.full((1400, 1000, 3), 255, np.uint8))
    monkeypatch.setattr(servers, "ready", lambda spec: ready)
    monkeypatch.setattr(servers, "prepare", lambda spec: None)
    bl = [B("a", "image", [100, 100, 500, 400]), B("c", "caption", [200, 410, 400, 430], "Figura 1. La sede centrale"),
          B("b", "image", [500, 700, 900, 900]), B("s", "text", [300, 720, 480, 780], "Il ponte dopo il restauro")]
    monkeypatch.setattr(captions, "find", lambda spec, img, fig, *a: (bl[3], 0.9))
    r = {"model": "glm-ocr", "options": {"descriptions": True, "decider": JEV}, "pages": [{"n": 1, "w": 1000, "h": 1400, "blocks": bl}], "warnings": []}
    engine._own_captions(r["pages"][0])
    engine._plan(r)
    engine._find_captions(r, [tmp_path / "p.png"], lambda *a: None, 0)
    assert bl[0]["caption"] == "c" and "caption_conf" not in bl[0]
    assert bl[2].get("caption") == ("s" if ready else None) and bool(r["warnings"]) != ready


def test_descriptions_only_without_caption(monkeypatch, tmp_path):
    import cv2
    cv2.imwrite(str(tmp_path / "p.png"), np.full((1400, 1000, 3), 255, np.uint8))
    asked = []
    monkeypatch.setattr(servers, "look", lambda url: servers.Server("dmr", {}))
    monkeypatch.setattr(servers, "find", lambda spec, seen: spec["model"])
    monkeypatch.setattr(servers, "prepare", lambda spec: None)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: asked.append(1) or {"text": "TYPE: image\nDESCRIPTION: Una sede.", "secs": 1, "truncated": False})
    bl = [B("a", "image", [100, 100, 500, 400]), B("c", "caption", [200, 410, 400, 430], "Figura 1. La sede centrale"), B("b", "image", [100, 700, 500, 900])]
    r = {"id": "r", "doc": "d", "model": "glm-ocr", "boxes": "x", "options": {"descriptions": True, "decider": JEV}, "pages": [{"n": 1, "w": 1000, "h": 1400, "blocks": bl}], "warnings": []}
    monkeypatch.setattr(engine, "save", lambda run: None)
    engine._plan(r)
    engine._describe_all(r, [tmp_path / "p.png"], {}, lambda *a: None, lambda: False)
    assert len(asked) == 1 and bl[0]["description"] == "" and bl[0]["desc_note"]["key"] == "has_caption" and bl[2]["description"] == "Una sede."


def test_transcribed_tables_are_not_described():
    cells = T.parse_table("| A | B |\n|---|---|\n| 1 | 2 |")
    empty = T.parse_table("<table><tr><td></td><td></td></tr></table>")
    box = [100, 100, 500, 400]
    assert engine._table_read(B("a", "table", box, table=cells))
    assert not engine._table_read(B("b", "table", box, table=cells, notes=[{"key": "answer_truncated", "args": {}}]))
    assert not engine._table_read(B("c", "table", box, table=empty))
    assert not engine._table_read(B("d", "table", box, status="failed"))
    assert not engine._table_read(B("e", "chart", box, table=cells))


def test_only_unread_formulas_are_described(monkeypatch):
    answer = {"secs": 1, "tokens": 9, "gen_secs": 1, "truncated": False, "loop": False}
    spec = {"prompt": {"formula": "Formula:"}}
    for text, extra, read in (("$$C=\\frac{F}{12}$$", {}, True), ("\\left\\{ x \\right.", {}, True), ("a \\leftarrow b", {}, True),
                              ("\\frac{a", {}, False), ("\\begin{array}{l} x", {}, False), ("", {}, False),
                              ("x+x", {"loop": True}, False), ("x+x", {"truncated": True}, False)):
        monkeypatch.setattr(llm, "chat", lambda *a, **k: {**answer, "text": text, **extra})
        b = B("a", "formula", [0, 0, 9, 9])
        engine._recognize(spec, np.zeros((20, 20, 3), "uint8"), b, None)
        why = engine._no_description({"blocks": [b]}, b)
        assert render.needs_crop(b) != read and (b["status"] == "ok") == read, text
        assert (why or {}).get("key") == ("formula_transcribed" if read else None), text


def test_page_numbers():
    for text in ("3", "- 12 -", "Pagina 3 di 10", "pag. 4", "Strona 2 z 5", "3/10"):
        assert boxes.PAGE_NUMBER.fullmatch(text), text
    for text in ("", "2026 Rossi S.p.A.", "Via Roma 12", "Tel. 02 1234567", "p"):
        assert not boxes.PAGE_NUMBER.fullmatch(text), text


def test_side_by_side_starts_where_the_original_does(run):
    r = {**run[0], "pages": [{**run[0]["pages"][0], "columns": [], "blocks": [
        B("a", "text", [100, 100, 900, 200], "sopra"), B("b", "stamp", [200, 500, 350, 650]), B("c", "signature", [600, 520, 800, 600])]}]}
    assert "cqw 0 10.00cqw" in render.page_html(r["pages"][0], "/x/")
    xml = zipfile.ZipFile(io.BytesIO(export.docx(r, run[1]))).read("word/document.xml").decode()
    assert 'distL="0"' in xml
    pr = re.search(r"<w:tblPr>.*?</w:tblPr>", xml, re.S)[0]
    assert int(re.search(r'<w:tblInd w:w="(\d+)"', pr)[1]) > 0
    assert pr.index("w:tblW") < pr.index("w:tblInd") < pr.index("w:tblCellMar")


def test_lines_joined_across_columns_are_read_again(monkeypatch):
    monkeypatch.setattr(compare.layout, "ocr_lines", lambda part: [{"bbox": [20, 24, part.shape[1] - 20, part.shape[0] - 24], "text": str(part.shape[1])}])
    img, boxes = np.full((400, 1000, 3), 255, np.uint8), {"a": [50, 100, 500, 200], "b": [490, 100, 950, 200]}
    joined, single = {"bbox": [60, 110, 940, 130], "text": "x"}, {"bbox": [60, 140, 480, 160], "text": "y"}
    out = compare.unmerge(img, [joined, single], boxes)
    assert len(out) == 3 and out[2] is single
    assert out[0]["bbox"][2] <= 495 <= out[1]["bbox"][0] and out[0]["bbox"][1] == 110
    assert compare.unmerge(img, [joined], {"t": [50, 100, 950, 200]}) == [joined]


def test_description_answers():
    p = engine._parse
    assert p("Timbro rosso circolare con la scritta APPROVATO") == (None, "Timbro rosso circolare con la scritta APPROVATO.")
    assert p("TYPE: logo\nDESCRIPTION: Logo verde.") == ("logo", "Logo verde.")
    assert p("image\nun gatto con occhi verdi") == ("image", "Un gatto con occhi verdi.")
    assert p("L'immagine mostra un gatto.") == (None, "Un gatto.")
    assert p("Prima frase. Seconda interro", True)[1] == "Prima frase."
    assert p("Formula di calcolo del costo")[0] is None


def test_an_image_that_is_a_stamp_is_described_as_a_stamp(monkeypatch):
    answers = ["TYPE: stamp\nDESCRIPTION: COPIA CONFORME", "Timbro rosso ovale con la scritta COPIA CONFORME"]
    monkeypatch.setattr(llm, "chat", lambda *a, **k: {"text": answers.pop(0), "secs": 1, "truncated": False})
    assert engine._describe({}, None, B("a", "image", [0, 0, 9, 9]), None) == ("Timbro rosso ovale con la scritta COPIA CONFORME.", 2, "stamp")


def test_no_loader_for_captions_on_the_sheet(monkeypatch, tmp_path):
    """The loader is only for the texts written by the descriptor, never for captions read from the sheet."""
    import cv2
    cv2.imwrite(str(tmp_path / "p.png"), np.full((1400, 1000, 3), 255, np.uint8))
    bl = [B("a", "image", [100, 100, 500, 400]), B("c", "caption", [200, 410, 400, 430], "Figura 1. La sede centrale"), B("b", "image", [100, 700, 500, 900])]
    r = {"id": "r", "doc": "d", "model": "glm-ocr", "options": {"descriptions": True, "decider": JEV}, "pages": [{"n": 1, "w": 1000, "h": 1400, "dpi": 120, "columns": [], "blocks": bl}], "warnings": []}
    loaders = []
    monkeypatch.setattr(servers, "look", lambda url: servers.Server("dmr", {}))
    monkeypatch.setattr(servers, "find", lambda spec, seen: spec["model"])
    monkeypatch.setattr(servers, "prepare", lambda spec: None)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: loaders.append([b["id"] for b in bl if b.get("desc_pending")])
                        or {"text": "TYPE: image\nDESCRIPTION: Una sede.", "secs": 1, "truncated": False})
    monkeypatch.setattr(engine, "save", lambda run: None)
    engine._plan(r)
    engine._describe_all(r, [tmp_path / "p.png"], {}, lambda *a: None, lambda: False)
    assert loaders == [["b"]] and render.page_html(r["pages"][0], "/x/").count("spinner") == 0


def _finished(job):
    for _ in range(300):
        if job()["status"] not in ("queued", "running"):
            return job()
        time.sleep(0.1)
    pytest.fail("still running")


@pytest.fixture
def scanned(monkeypatch, client):
    """A document with two pictures and a text, analysed without models. Yields (client, id, layout url, prompts sent to the models)."""
    asked = []

    def chat(spec, img, prompt, *a, **k):
        asked.append((spec["name"], prompt))
        if spec in engine.config.DESCRIPTORS.values():
            return {"text": "TYPE: image\nDESCRIPTION: Una sede" + ("." if spec is engine.config.DESCRIPTOR else " grande."), "secs": 1, "truncated": False}
        return {"text": "testo", "secs": 1, "tokens": 1, "gen_secs": 1, "truncated": False, "loop": False}

    monkeypatch.setattr(servers, "look", lambda url: servers.Server("dmr", {}))
    monkeypatch.setattr(servers, "find", lambda spec, seen: spec["model"])
    monkeypatch.setattr(servers, "prepare", lambda spec: None)
    monkeypatch.setattr(llm, "chat", chat)
    found = [("image", [100, 100, 400, 300]), ("image", [100, 500, 400, 700]), ("text", [100, 800, 700, 860])]
    monkeypatch.setattr(boxes.layout, "detect", lambda *a: ([{"type": k, "raw": k, "bbox": b, "score": 0.9} for k, b in found], "PP-DocLayoutV4", None))
    monkeypatch.setattr(boxes, "complete", lambda img, blocks, *a: blocks)
    img = np.full((1100, 800, 3), 255, np.uint8)
    for _, (x1, y1, x2, y2) in found[:2]:
        cv2.rectangle(img, (x1 + 5, y1 + 5), (x2 - 5, y2 - 5), (90, 120, 160), -1)
    for y in (430, 840):  # the first one is in no box
        cv2.putText(img, "testo", (110, y), 0, 1, (0, 0, 0), 2)
    d = client.post("/api/documents", files={"file": ("a.png", imaging.png(img))}).json()
    url = f"/api/documents/{d['id']}/layout"
    client.post(url, json={"dpi": 100})
    assert _finished(lambda: client.get(url).json())["status"] == "done"
    yield client, d["id"], url, asked
    client.delete(f"/api/documents/{d['id']}")


def _read(client, doc, **options):
    r = client.post(f"/api/documents/{doc}/runs", json={"model": "glm-ocr", **options}).json()
    return _finished(lambda: engine.RUNS[r["id"]])


@pytest.mark.parametrize("stopped", [False, True])
def test_download_does_not_wait_for_the_descriptions(monkeypatch, scanned, stopped):
    client, doc, *_ = scanned
    seen, chat = [], llm.chat

    def look(spec, *a, **k):
        if spec is engine.config.DESCRIPTOR:
            run = next(r for r in engine.RUNS.values() if r["status"] == "running")
            got = client.get(f"/api/runs/{run['id']}/download/docx")
            seen.append((all(p["ready"] and p["compare"] for p in run["pages"]), client.get(f"/api/runs/{run['id']}/pages/1.html").text.count("spinner"),
                         got.status_code, "in arrivo" in zipfile.ZipFile(io.BytesIO(got.content)).read("word/document.xml").decode()))
            if stopped and len(seen) == 2:
                raise servers.Cancelled()
        return chat(spec, *a, **k)

    monkeypatch.setattr(llm, "chat", look)
    run = _read(client, doc)
    assert run["status"] == "done" and seen == [(True, 2, 200, False), (True, 1, 200, False)]
    assert not any("desc_pending" in b for b in run["pages"][0]["blocks"])
    assert [b["description"] for b in run["pages"][0]["blocks"][:2]] == ["Una sede.", "" if stopped else "Una sede."]
    assert ("extras_cancelled" in [w["key"] for w in run["warnings"]]) == stopped
    assert client.get(f"/api/runs/{run['id']}/download/docx").status_code == 200


def test_a_page_grows_while_it_is_read(monkeypatch, scanned):
    client, doc, url, _ = scanned
    page = boxes.LAYOUTS[doc]["pages"][0]
    _texts_at(client, doc, url, [[100, 400 + 100 * i, 700, 460 + 100 * i] for i in range(3)])
    monkeypatch.setitem(page, "lines", [{"text": f"riga {i}", "bbox": [110, 405 + 100 * i, 600, 440 + 100 * i], "score": 0.99} for i in range(3)])
    monkeypatch.setattr(imaging, "blank", lambda *a: False)
    looks = []

    def look():
        run = next(r for r in engine.RUNS.values() if r["status"] == "running")
        seen, html = client.get(f"/api/runs/{run['id']}").json()["pages"][0]["seen"], client.get(f"/api/runs/{run['id']}/pages/1.html").text
        looks.append((seen, re.findall(r">([^<>]*\w[^<>]*)<", html), html.count('class="waiting"'), html.count('class="waiting now"'), html.count("writing")))

    def chat(spec, img, prompt, *a, heard, **k):
        look()
        heard(20, "# Un testo\nche")
        look()
        return {"text": f"Testo {len(looks)}", "secs": 1, "tokens": 1, "gen_secs": 1, "truncated": False, "loop": False}

    monkeypatch.setattr(llm, "chat", chat)
    r = _read(client, doc, descriptions=False)
    assert [x[1:] for x in looks[:4]] == [([], 2, 1, 0), (["Un testo che"], 2, 0, 1), (["Testo 2"], 1, 1, 0), (["Testo 2", "Un testo che"], 1, 0, 1)]
    assert len({x[0] for x in looks}) == 6 and None not in {x[0] for x in looks}  # each time there is something new to show
    assert client.get(f"/api/runs/{r['id']}").json()["pages"][0]["seen"] is None and "reading" not in r["pages"][0]


def test_nothing_is_left_of_a_page_that_was_being_read(monkeypatch, scanned):
    client, doc, *_ = scanned

    def chat(spec, img, prompt, *a, heard, **k):
        heard(20, "Un testo a metà")
        raise servers.Cancelled()

    monkeypatch.setattr(llm, "chat", chat)
    for mode, model in (("faithful", "paddleocr-vl"), ("content", "xiaomi-ocr-0")):
        run = _read(client, doc, descriptions=False, mode=mode, model=model)
        assert run["status"] == "cancelled" and "metà" not in (engine.run_dir(run) / "run.json").read_text("utf-8")


def test_the_size_does_not_change_while_a_text_is_written():
    said = "Il comune ha approvato il piano delle opere per il prossimo triennio, con interventi su scuole, strade e illuminazione".split()
    lines = [{"text": " ".join(said[7 * i:7 * i + 7]), "bbox": [100, 100 + 40 * i, 560, 134 + 40 * i]} for i in range(3)]
    block = lambda status, text: {"id": "a", "type": "text", "bbox": [100, 100, 560, 214], "status": status, "text": text, "lines": lines}
    look = lambda b, **now: engine.preview({"w": 1240, "h": 1754, "dpi": 150, "blocks": [b], "reading": {"serif": False, **now}})["blocks"][0]
    whole = look(block("ok", " ".join(said)))
    for n in (1, 4, 11, 19):
        b = look(block("pending", ""), block="a", text=" ".join(said[:n]))
        assert b["text"] == " ".join(said[:n]) and b["style"] == whole["style"]


def test_a_whole_page_grows_while_it_is_read(monkeypatch, scanned):
    client, doc, *_ = scanned
    looks = []

    def chat(spec, img, prompt, *a, heard, **k):
        for text in ("# Titolo", "# Titolo\n\nPrimo capoverso\n\n<fcel>A<fc"):
            heard(20, text)
            run = next(r for r in engine.RUNS.values() if r["status"] == "running")
            looks.append((client.get(f"/api/runs/{run['id']}").json()["pages"][0]["seen"], client.get(f"/api/runs/{run['id']}/pages/1.html").text))
        return {"text": "# Titolo\n\nPrimo capoverso", "secs": 1, "tokens": 1, "gen_secs": 1, "truncated": False, "loop": False}

    monkeypatch.setattr(llm, "chat", chat)
    run = _read(client, doc, descriptions=False, mode="content", model="xiaomi-ocr-0")
    assert "Titolo" not in looks[0][1] and content.text("document.empty_page") not in looks[0][1]  # a paragraph is shown when it is complete
    assert all("spinner" in html for _, html in looks[:2]) and "spinner" not in client.get(f"/api/runs/{run['id']}/pages/1.html").text
    assert "<h1>Titolo</h1>" in looks[1][1] and "Primo capoverso" in looks[1][1] and "fcel" not in looks[1][1] and looks[0][0] != looks[1][0]


def test_pictures_have_the_same_descriptions_whatever_model_reads_the_text(scanned):
    client, doc, _, asked = scanned
    pictures = lambda r: [b["description"] for b in r["pages"][0]["blocks"][:2]]
    assert pictures(_read(client, doc)) == ["Una sede."] * 2
    asked.clear()
    assert pictures(_read(client, doc, model="minicpm-ocr", comparison=True)) == ["Una sede."] * 2
    assert [name for name, _ in asked] == [engine.config.MODELS["minicpm-ocr"]["name"]]  # only the text is read
    assert pictures(_read(client, doc, model="minicpm-ocr", descriptions=False)) == ["", ""]


@pytest.fixture
def two_writers(monkeypatch):
    """Two models for the descriptions, both in Docker Model Runner. Gives their references."""
    models = config.descriptors(f"{config.DMR_URL}@ai/qwen3-vl:2B-UD-Q4_K_XL,{config.DMR_URL}@ai/qwen3-vl:4B-UD-Q4_K_XL")
    monkeypatch.setattr(config, "DESCRIPTORS", models)
    monkeypatch.setattr(config, "DESCRIPTOR", next(iter(models.values())))
    return list(models)


def test_the_model_that_describes_is_chosen(two_writers, scanned):
    client, doc, _, asked = scanned
    pictures = lambda r: [b["description"] for b in r["pages"][0]["blocks"][:2]]
    small, large = two_writers
    assert [pictures(_read(client, doc, descriptor=ref)) for ref in (small, large, small)] == [["Una sede."] * 2, ["Una sede grande."] * 2, ["Una sede."] * 2]
    assert len(asked) == 1 + 2 + 2  # the text once, then the pictures once for each model
    assert pictures(_read(client, doc, descriptor="no longer listed")) == ["Una sede."] * 2


def test_failed_descriptions_are_asked_for_again(monkeypatch, scanned):
    client, doc, _, asked = scanned
    chat, down = llm.chat, [True]

    def failing(spec, *a, **k):
        if down[0] and spec in engine.config.DESCRIPTORS.values():
            raise servers.ModelError("dmr_status", status=500, detail="")
        return chat(spec, *a, **k)

    monkeypatch.setattr(llm, "chat", failing)
    read = lambda **o: client.get(f"/api/runs/{_read(client, doc, **o)['id']}").json()
    first = read()
    assert first["undescribed"] == 2 and [w["key"] for w in first["warnings"]] == ["descriptions_failed"]
    down[0] = False
    asked.clear()
    second = read()
    assert second["undescribed"] == 0 and not second["warnings"] and len(asked) == 2  # the text is not read again
    first = client.get(f"/api/runs/{first['id']}").json()
    assert first["undescribed"] == 0 and not first["warnings"]  # the previous result receives them too
    assert read(descriptions=False)["undescribed"] == 0


def test_unused_models_leave_the_memory(monkeypatch, two_writers, scanned):
    client, doc, _, _ = scanned
    freed, c = [], engine.config
    monkeypatch.setattr(servers, "_unload", lambda url, specs: url == c.DMR_URL and freed.append([s["model"] for s in specs]))
    small, large = two_writers
    _read(client, doc, model="glm-ocr", descriptor=large)
    ref = lambda name: c.MODELS[name]["ref"]
    assert len(freed) == 2 and freed[0] == freed[1]  # before reading and before describing
    assert {small, ref("paddleocr-vl"), *[k for k in c.DECIDERS if k != "position"], c.SIMILARITIES["jev-vision"]["ref"]} - {large} <= set(freed[0]) and not {large, ref("glm-ocr")} & set(freed[0])


def test_models_that_describe():
    refs = engine.config.descriptors(" ai/qwen3-vl:2B-UD-Q4_K_XL, hf.co/someone/New-Model:Q4 ,,ai/qwen3-vl:2B-UD-Q4_K_XL")
    assert [(d["name"], d["size_gb"], d["id"]) for d in refs.values()] == [("Qwen3-VL 2B", 1.95, "qwen3-vl-2b"), ("someone/New-Model:Q4", None, "hf-co-someone-new-model-q4")]
    assert all(d["context"] and d["pixels"] for d in refs.values())
    assert list(engine.config.descriptors("")) == [d["ref"] for d in engine.config._REGISTRY["descriptors"]]


def test_models_that_read_the_text():
    models = engine.config.ocr_models
    assert list(models("")) == [m["id"] for m in engine.config._REGISTRY["models"]]
    assert list(models(" PP-StructureV3, ai/glm-ocr:q8_0 ,,glm-ocr")) == ["pp-structurev3", "glm-ocr"]  # short name or reference, in the order given
    other = models("hf.co/openbmb/MiniCPM-OCR-1.0-gguf:Q4_K_M,ai/someone-vl:4B")
    assert list(other) == ["hf-co-openbmb-minicpm-ocr-1-0-gguf-q4-k-m", "ai-someone-vl-4b"]
    version, new = other.values()
    assert version["ref"].endswith(":Q4_K_M") and version["name"] == "openbmb/MiniCPM-OCR-1.0-gguf:Q4_K_M" and version["size_gb"] is None
    assert version["prompt"] == models("minicpm-ocr")["minicpm-ocr"]["prompt"]  # another version of a known model is asked in the same way
    assert new["prompt"] == engine.config._REGISTRY["unlisted"]["prompt"] and new["engine"] == "chat" and new["context"]


def test_models_that_find_the_boxes(monkeypatch, scanned):
    client, doc, url, _ = scanned
    c = engine.config
    every = [m["id"] for m in c._REGISTRY["layouts"]]
    assert list(c.layouts("")) == list(c.layouts("v5, other")) == every and every[:2] == ["pp-doclayoutv4", "pp-doclayoutv3"]
    assert list(c.layouts(" PP-DocLayoutV3,wrong,,docling-heron")) == ["pp-doclayoutv3", "docling-heron"]
    for m in c._REGISTRY["layouts"]:
        assert hasattr(layout.Detector, "_" + m["family"]) and re.search(r"/resolve/[0-9a-f]{40}/", m["url"]) and len(m["sha256"]) == 64
        assert {n for n in m["labels"] if n} <= set(c.LABELS) | {"margin"}
    monkeypatch.setattr(c, "LAYOUTS", c.layouts("docling-heron,pp-doclayoutv3"))
    assert [m["id"] for m in client.get("/api/config").json()["layouts"]] == ["docling-heron", "pp-doclayoutv3"]
    for asked, used in (("pp-doclayoutv3", "pp-doclayoutv3"), ("", "docling-heron"), ("v4", "docling-heron")):
        client.post(url, json={"dpi": 100, "layout": asked})
        assert _finished(lambda: client.get(url).json())["options"]["layout"] == used


@pytest.mark.parametrize("model,answer", [
    ("pp-doclayoutv2", {"fetch_name_0": np.float32([[22, .9, 200, 400, 600, 800, 2, 0], [6, .9, 200, 100, 600, 200, 1, 0], [22, .2, 0, 0, 90, 90, 0, 0]])}),
    ("pp-doclayoutv3", {"fetch_name_0": np.float32([[22, .9, 200, 400, 600, 800, 2], [6, .9, 200, 100, 600, 200, 1], [22, .2, 0, 0, 90, 90, 0]])}),
    ("docling-heron", {"labels": np.array([[10, 9, 9]]), "boxes": np.float32([[[200, 100, 600, 200], [200, 400, 600, 800], [0, 0, 90, 90]]]), "scores": np.float32([[.9, .9, .2]])}),
    ("tinylens-base", {"scores": np.eye(11, dtype=np.float32)[None, [10, 9]] * .9, "boxes": np.float32([[[.5, .15, .5, .1], [.5, .6, .5, .4]]])}),
    # The page is 768 x 1024 in a frame of the same size, 1024 being the side the model wants.
    ("doclayout-yolo", {"output0": np.float32([[[192, 102.4, 576, 204.8, .9, 0], [192, 409.6, 576, 819.2, .9, 1], [0, 0, 90, 90, .1, 1]]])}),
])
def test_answers_of_the_layout_models(model, answer):
    """Every family has its own way to answer, and all of them give the same boxes: a title at the top and a text below, on a page of 800 x 1000."""
    seen = {}

    class Session:
        def run(self, names, feed):
            seen.update(feed)
            return [answer[n] for n in names or answer]

    d = layout.Detector.__new__(layout.Detector)
    d.spec = next(m for m in engine.config._REGISTRY["layouts"] if m["id"] == model)
    d.s, d.inputs = Session(), {"image": "tensor(float)", "images": "tensor(uint8)" if model == "docling-heron" else "tensor(float)", "scale_factor": "tensor(float)", "im_shape": "tensor(float)"}
    h = 1000 if model != "doclayout-yolo" else 1067
    img = np.zeros((h, 800, 3), np.uint8)
    img[:, :, 0] = 255  # blue, in the order of OpenCV
    found = d(img)
    assert [engine.config.LABELS[label] for _, label, _ in found] == [{"doclayout-yolo": "heading"}.get(model, "title"), "text"]
    assert np.allclose([box for box, *_ in found], np.multiply([[200, 100, 600, 200], [200, 400, 600, 800]], [1, h / 1000] * 2), atol=1.5)
    x = next(v for k, v in seen.items() if k in ("image", "images", "pixel_values"))
    assert x[0, 2].mean() > 10 * max(1e-3, x[0, 0].mean()) or model == "doclayout-yolo"  # red, green, blue


def test_no_usage_data_leaves_the_computer():
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"


def test_layout_model_that_cannot_be_downloaded(monkeypatch):
    monkeypatch.setattr(layout, "_loaded", {})
    monkeypatch.setattr(layout, "Cdla", lambda: "fallback")
    monkeypatch.setattr(layout, "_download", lambda *a: (_ for _ in ()).throw(OSError("no network")))
    assert layout.load("pp-doclayoutv3") == ("fallback", "layout_cdla", {"key": "layout_fallback", "args": {"model": "PP-DocLayoutV3"}})
    monkeypatch.setattr(layout, "_download", lambda *a: (_ for _ in ()).throw(servers.Cancelled()))
    with pytest.raises(servers.Cancelled):  # stopped by the user during the download
        layout.load("pp-doclayoutv3")


def test_boxes_are_corrected_and_only_the_changed_ones_are_read_again(scanned):
    client, doc, url, asked = scanned
    first, page = _read(client, doc), client.get(url).json()["pages"][0]
    before, boxes_of = client.get(url).json()["boxes"], lambda p: [{k: b[k] for k in ("id", "type", "bbox")} for b in p["blocks"]]
    assert first["boxes"] == before and len(asked) == 3 and first["metrics"]["fidelity"] is not None
    put = lambda blocks: client.put(f"{url}/pages/1", json={"blocks": blocks})
    new = {"id": "new", "type": "heading", "bbox": [100, 400, 900, 440]}
    r = put([*boxes_of(page), new]).json()
    assert not page["edited"] and r["page"]["edited"]  # the interface asks before searching the boxes again
    assert [b["id"] for b in r["page"]["blocks"]] == ["p1b1", "new", "p1b2", "p1b3"] and r["boxes"] != before  # in its place in the reading order
    assert r["page"]["blocks"][1]["raw"] == "manual" and r["page"]["blocks"][1]["bbox"][2] == page["w"] and r["page"]["blocks"][0]["score"] == 0.9
    asked.clear()
    second = _read(client, doc)
    assert len(asked) == 1 and second["metrics"]["reused"] == 3 and second["boxes"] == r["boxes"]  # only the new box; the descriptions are kept
    assert [(b["type"], b["text"], b["description"]) for b in second["pages"][0]["blocks"]] == [("image", "", "Una sede."), ("heading", "testo", ""), ("image", "", "Una sede."), ("text", "testo", "")]
    asked.clear()
    other = _read(client, doc, model="minicpm-ocr", comparison=True)
    assert [name for name, _ in asked] == [engine.config.MODELS["minicpm-ocr"]["name"]] * 2  # another model reads the text, not the pictures
    assert [b["bbox"] for b in other["pages"][0]["blocks"]] == [b["bbox"] for b in second["pages"][0]["blocks"]]
    assert put(boxes_of(page)).json()["boxes"] == before  # as it was: the first result is up to date again
    assert put([new, new]).status_code == 422 and put([{**new, "type": "column"}]).status_code == 422 and put([{**new, "bbox": [0, 0, 1e9, 1]}]).status_code == 422
    assert client.put(f"{url}/pages/2", json={"blocks": []}).status_code == 404
    put([])
    assert client.post(f"/api/documents/{doc}/runs", json={"model": "glm-ocr"}).json()["detail"]["key"] == "no_boxes"


@pytest.fixture
def three_pages(scanned, monkeypatch, tmp_path):
    """The same page three times, with a different number on each. Yields (client, id, layout url, prompts, what is compared and judged)."""
    from PIL import Image
    client, doc, _, asked = scanned
    src, scans, work = cv2.imread(str(engine.doc_dir(doc) / "original")), [], []
    for n in range(3):
        img = cv2.copyMakeBorder(src, 0, 69, 0, 27, cv2.BORDER_CONSTANT, value=(255,) * 3)  # A4 at 100 DPI: the boxes stay where they are
        cv2.putText(img, str(n + 1), (300, 840), 0, 1, (0, 0, 0), 2)
        scans.append(Image.fromarray(img))
    scans[0].save(tmp_path / "x.pdf", resolution=100, save_all=True, append_images=scans[1:])
    d = client.post("/api/documents", files={"file": ("x.pdf", (tmp_path / "x.pdf").read_bytes())}).json()["id"]
    url = f"/api/documents/{d}/layout"
    client.post(url, json={"dpi": 100})
    assert len(_finished(lambda: client.get(url).json())["pages"]) == 3
    real = compare.compare_page
    monkeypatch.setattr(compare, "compare_page", lambda page, *a, **k: work.append(("page", page["n"])) or real(page, *a, **k))
    monkeypatch.setattr(engine.similarity, "judge", lambda spec, orig, made, blocks, boxes, tick=None: work.extend(("box", b["id"]) for b in blocks) or {b["id"]: 0.9 for b in blocks})
    yield client, d, url, asked, work
    client.delete(f"/api/documents/{d}")


@pytest.mark.parametrize("model", ["glm-ocr", "pp-structurev3"])
def test_pages_left_alone_are_not_worked_on_again(three_pages, monkeypatch, model):
    client, doc, url, asked, work = three_pages
    sent = []
    monkeypatch.setattr(engine, "_structure", lambda url, path, todo, *a: sent.extend(b["id"] for b in todo) or [b.update(status="ok", text="testo") for b in todo if b["type"] != "image"])
    styled, real = [], engine._finish_page
    monkeypatch.setattr(engine, "_finish_page", lambda img, page: styled.append(page["n"]) or real(img, page))
    options = dict(model=model, similarity="jev-vision", descriptions=False)
    first = _read(client, doc, **options)
    assert sorted(set(work)) == sorted([("page", n) for n in (1, 2, 3)] + [("box", f"p{n}b3") for n in (1, 2, 3)]) and styled == [1, 2, 3]
    blocks = [{k: b[k] for k in ("id", "type", "bbox")} for b in client.get(url).json()["pages"][1]["blocks"]]
    client.put(f"{url}/pages/2", json={"blocks": [*blocks, {"id": "new", "type": "heading", "bbox": [100, 400, 700, 440]}]})
    for seen in (asked, work, sent, styled):
        seen.clear()
    second = _read(client, doc, **options)
    changed = next(b["id"] for b in second["pages"][1]["blocks"] if b["type"] == "heading")
    assert styled == [2] and work == [("page", 2), ("box", changed)]  # its words only: the others have already been judged
    assert len(asked) == 1 if model == "glm-ocr" else [i for i in sent if i == changed] == [changed]
    assert second["metrics"]["fidelity"] is not None and [p["compare"]["judged"] for p in second["pages"]][::2] == [p["compare"]["judged"] for p in first["pages"]][::2]
    assert [[b["text"] for b in p["blocks"]] for p in second["pages"]] == [["", "", "testo"], ["", "testo", "", "testo"], ["", "", "testo"]]
    assert all(client.get(f"/api/runs/{second['id']}/compare/{n}/overlay.jpg").status_code == 200 for n in (1, 2, 3))
    client.post(f"/api/runs/{second['id']}/verify", json={"hidden": ["text"]})  # what was compared with something hidden does not hold for a new result
    _finished(lambda: client.get(f"/api/runs/{second['id']}").json())
    work.clear()
    client.put(f"{url}/pages/2", json={"blocks": blocks[:2]})
    _read(client, doc, **options)
    assert [w for w in work if w[0] == "page"] == [("page", n) for n in (1, 2, 3)]


def test_a_reading_stopped_halfway_loses_nothing(three_pages, monkeypatch):
    """Going back to correct a box while the document is still being read: what was read of the page in progress is kept too."""
    client, doc, url, asked, _ = three_pages
    client.put(f"{url}/pages/1", json={"blocks": [{"id": "a", "type": "text", "bbox": [100, 800, 700, 860]}, {"id": "b", "type": "heading", "bbox": [100, 400, 700, 440]}]})
    chat = llm.chat

    def stopped(*a, **k):
        if len(asked) == 1:
            raise servers.Cancelled()
        return chat(*a, **k)

    monkeypatch.setattr(llm, "chat", stopped)
    assert _read(client, doc, model="glm-ocr", descriptions=False)["status"] == "cancelled" and len(asked) == 1
    monkeypatch.setattr(llm, "chat", chat)
    asked.clear()
    assert _read(client, doc, model="glm-ocr", descriptions=False)["status"] == "done" and len(asked) == 3  # four texts, one of them already read


def test_a_picture_keeps_its_description_when_a_text_beside_it_changes(scanned):
    client, doc, url, asked = scanned
    _read(client, doc)
    page = client.get(url).json()["pages"][0]
    client.put(f"{url}/pages/1", json={"blocks": [{**{k: b[k] for k in ("id", "type")}, "bbox": [b["bbox"][0] - 10 * (b["type"] == "text"), *b["bbox"][1:]]} for b in page["blocks"]]})
    asked.clear()
    run = _read(client, doc)
    assert [b["description"] for b in run["pages"][0]["blocks"]] == ["Una sede.", "Una sede.", ""] and len(asked) == 1


def test_a_box_on_blank_paper_is_not_sent_to_the_model(scanned):
    client, doc, url, asked = scanned
    client.put(f"{url}/pages/1", json={"blocks": [{"id": "new", "type": "text", "bbox": [100, 900, 700, 960]}]})
    block = _read(client, doc)["pages"][0]["blocks"][0]
    assert asked == [] and block["text"] == "" and [n["key"] for n in block["notes"]] == ["blank_box"]


def test_a_page_can_be_turned(scanned):
    client, doc, url, _ = scanned
    old = client.get(url).json()["pages"][0]
    assert client.put(f"{url}/pages/1", json={"blocks": []}).json()["page"]["edited"]
    client.post(f"{url}/pages/1/detect", json={"turn": 1, "cut": False})
    new = _finished(lambda: client.get(url).json())["pages"][0]
    assert not new["edited"] and (new["w"], new["h"]) == (old["h"], old["w"]) and new["turn"] == 1 and new["whole"] and new["image"] != old["image"]
    assert client.get(f"{url}/pages/1.png").status_code == client.get(f"{url}/thumbs/1.jpg").status_code == 200


def test_restart_keeps_the_boxes(scanned):
    client, doc, url, _ = scanned
    engine.load_all()
    assert client.get(url).json()["status"] == "done"
    boxes.LAYOUTS[doc]["status"] = "running"
    boxes.save(boxes.LAYOUTS[doc])
    engine.load_all()
    lay = client.get(url).json()
    assert lay["status"] == "error" and lay["error"]["key"] == "interrupted" and len(lay["pages"]) == 1


# ---- Content only: whole pages, no boxes ----

def test_every_way_to_write_markdown():
    md = content.markdown("```markdown\n# Titolo\n\n<fcel>A<fcel>B<nl><fcel>1<fcel>2<nl>\n\nDove \\(x^2\\) vale\n\\[a = \\frac {1}{1 2}\\]\nfine\n```")
    assert md == "# Titolo\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\nDove $x^2$ vale\n\n$$\na = \\frac {1}{12}\n$$\n\nfine"
    assert "<table>" in content.markdown("<fcel>A<lcel><nl><fcel>1<fcel>2<nl>")  # Markdown has no merged cells
    assert content.markdown("costa $5 oppure $10") == "costa $5 oppure $10"
    assert content.markdown("- Libri\n\no Narrativa\n\noggi o Domani") == "- Libri\n\n  - Narrativa\n\noggi o Domani"


@pytest.mark.parametrize("answer", ["Characteristic | Ordini & gen | 42.0 & mar | 48", "| | Ordini |\n|---|---|\n| gen | 42 |\n| mar | 48 |",
                                    "<otsl><ecel><fcel>Ordini<nl><fcel>gen<fcel>42<nl><fcel>mar<fcel>48<nl></otsl>"])
def test_data_of_a_chart(answer):
    table = "|  | Ordini |\n| --- | --- |\n| gen | 42 |\n| mar | 48 |"
    assert content.chart(answer, ["100", "42", "48"]) == table  # printed on the chart
    assert content.chart(answer, ["100", "50", "0"]) == table + "\n\nValori stimati dal disegno: sul grafico non sono scritti."


def test_a_chart_without_data():
    assert content.chart("Non ci sono dati.") == content.chart("0.86 | 0.6 | 0.56") == ""


def _written(figure, description="Un gatto.", **more):
    """Two columns of text with a picture, and the caption below it."""
    line = lambda text, x, y: {"text": text, "bbox": [x, y, x + 300, y + 20], "score": 0.99}
    lines = [line("Relazione annuale", 100, 50), line("I consumi sono scesi del dodici per cento.", 100, 100), line("Le verifiche proseguono.", 500, 100),
             line("Figura 1. La mascotte", 100, 520), line("Prospettive per il futuro", 100, 700)]
    text = "# Relazione annuale\n\nI consumi sono scesi del dodici per cento.\n\nLe verifiche proseguono.\n\nFigura 1. La mascotte\n\n## Prospettive per il futuro"
    return {"n": 1, "w": 900, "h": 1200, "markdown": text, "lines": lines, "captions": [[100, 515, 400, 545]], "formulas": [],
            "figures": [{"id": "a", "type": "image", "bbox": figure, "description": description, **more}]}


@pytest.mark.parametrize("figure, before", [([100, 200, 400, 510], "Figura 1. La mascotte"), ([500, 200, 800, 510], "Le verifiche proseguono."),
                                            ([100, 760, 400, 900], "## Prospettive per il futuro"), ([100, 5, 400, 40], None)])
def test_descriptions_go_where_the_pictures_are(figure, before):
    parts = content.compose(_written(figure)).split("\n\n")
    assert len(parts) == 6 and parts[(parts.index(before) if before else -1) + 1] == "> Un gatto."


def test_a_stamp_after_a_formula():
    page = _written([100, 640, 400, 690], "Timbro rosso.")
    page["formulas"] = [[600, 600, 800, 630]]
    page["markdown"] = page["markdown"].replace("\n\n##", "\n\n$$\nC = \\sum k_i\n$$\n\n##")
    assert "$$\n\n> Timbro rosso.\n\n## Prospettive" in content.compose(page)
    page["formulas"] = []  # it is elsewhere
    assert "> Timbro rosso.\n\n$$" in content.compose(page)


def test_a_description_with_data_is_one_quote():
    md = content.compose(_written([100, 200, 400, 510], "Grafico a barre.\n\n| | kWh |\n| --- | --- |\n| Primo | 12 |"))
    assert "\n\n> Grafico a barre.\n>\n> | | kWh |\n> | --- | --- |\n> | Primo | 12 |\n\n" in md
    assert re.search(r"<blockquote[^>]*>.*<table>.*Primo.*</table>.*</blockquote>", content.page_html(_written([100, 200, 400, 510], "Barre.\n\n| | kWh |\n| --- | --- |\n| Primo | 12 |")), re.S)
    waiting = _written([100, 200, 400, 510], "", desc_pending=True)
    assert "in arrivo" in content.compose(waiting) and content.page_html(waiting).count("spinner") == 1


def test_written_page_is_safe_html():
    page = {"markdown": "<script>x()</script> *forte* costa $5 e $10\n\n$$\na < b\n$$\n\nvale $x^2$\n\n<table><tr><td onclick=\"x()\" colspan=\"2\">A</td></tr><tr><td>1</td><td>2</td></tr></table>\n\n[qui](javascript:x())"}
    h = content.page_html(page)
    assert "<script" not in h and "onclick" not in h and 'href="javascript' not in h
    assert "<em>forte</em>" in h and '<div class="tex display">a &lt; b</div>' in h and '<span class="tex">x^2</span>' in h and 'colspan="2"' in h and "costa $5 e $10" in h


def test_large_differences_with_the_quick_reading():
    page = _written([100, 200, 400, 510])
    assert content.check(page) == (0, 0)
    page["markdown"] = page["markdown"].replace("I consumi sono scesi del dodici per cento.", "")
    lost, odd = content.check(page)
    assert 0.2 < lost < 0.5 and odd == 0
    page["markdown"] += "\n\nQualcosa che nella pagina manca completamente, inventato oggi."
    assert content.check(page)[1] > 0.25


def test_whole_pages_are_read_in_one_request(scanned):
    client, doc, _, asked = scanned
    run = _read(client, doc, mode="content", model="xiaomi-ocr-0")
    page, spec = run["pages"][0], engine.config.MODELS["xiaomi-ocr-0"]
    assert run["status"] == "done" and run["composed"] and asked[0] == (spec["name"], spec["page"]["prompt"]) and len(asked) == 3
    assert page["markdown"] == "testo" and [f["description"] for f in page["figures"]] == ["Una sede."] * 2 and not page["blocks"]
    written = "> Una sede.\n\ntesto\n\n> Una sede."  # the first picture is above the text
    assert client.get(f"/api/runs/{run['id']}/markdown").json() == [written]
    got = client.get(f"/api/runs/{run['id']}/download/markdown")
    assert got.text == written + "\n" and got.headers["content-type"].startswith("text/markdown")
    assert "Una sede." in client.get(f"/api/runs/{run['id']}/pages/1.html").text
    for r in (client.get(f"/api/runs/{run['id']}/download/docx"), client.post(f"/api/runs/{run['id']}/verify", json={}), client.post(f"/api/runs/{run['id']}/reference", json={"text": "a"})):
        assert r.status_code == 409 and r.json()["detail"]["key"] == "content_only"
    asked.clear()
    again = _read(client, doc, mode="content", model="xiaomi-ocr-0", descriptions=False)
    assert not asked and again["pages"][0]["markdown"] == "testo"  # already read
    assert not any(f["description"] for f in again["pages"][0]["figures"])
    assert client.get(f"/api/runs/{again['id']}/markdown").json() == ["testo"]
    boxed = _read(client, doc, model="xiaomi-ocr-0")
    assert boxed["pages"][0]["blocks"] and boxed["metrics"]["fidelity"] and len(asked) == 3  # the two modes do not share results


def test_only_some_models_read_whole_pages(scanned):
    client, doc, *_ = scanned
    can = {m["id"] for m in client.get("/api/config").json()["models"] if m["page"]}
    assert can == {k for k, m in engine.config.MODELS.items() if "page" in m} and "pp-structurev3" not in can and "xiaomi-ocr-0" in can
    r = client.post(f"/api/documents/{doc}/runs", json={"model": "pp-structurev3", "mode": "content"})
    assert r.status_code == 422 and r.json()["detail"]["key"] == "model_needs_boxes"


@pytest.mark.parametrize("stopped", [False, True])
def test_reading_can_be_asked_before_the_pages_are_ready(monkeypatch, scanned, stopped):
    client, doc, url, _ = scanned
    prepare = boxes.pages.prepare
    monkeypatch.setattr(boxes.pages, "prepare", lambda *a, **k: time.sleep(0.5) or prepare(*a, **k))
    client.post(url, json={"dpi": 100})
    ask = lambda mode: client.post(f"/api/documents/{doc}/runs", json={"model": "xiaomi-ocr-0", "mode": mode})
    assert ask("faithful").status_code == 409  # its boxes have to be confirmed first
    run = ask("content").json()
    if stopped:
        client.post(f"{url}/cancel")
    end = _finished(lambda: client.get(f"/api/runs/{run['id']}").json())
    assert end["status"] == ("cancelled" if stopped else "done") and len(end["pages"]) == (0 if stopped else 1)


def test_doubtful_pages_are_reported(monkeypatch, scanned):
    client, doc, *_ = scanned
    answer = {"text": "Un lungo discorso che non esiste nel documento originale.", "secs": 1, "tokens": 9, "gen_secs": 1, "truncated": False, "loop": False}
    monkeypatch.setattr(llm, "chat", lambda *a, **k: answer)
    assert _read(client, doc, mode="content", model="xiaomi-ocr-0", descriptions=False)["warnings"] == [{"key": "pages_doubtful", "args": {"pages": "1"}}]


def test_a_page_that_fails_does_not_stop_the_others(monkeypatch, scanned):
    client, doc, *_ = scanned

    def broken(*a, **k):
        raise servers.ModelError("dmr_status", status=500, detail="")

    monkeypatch.setattr(llm, "chat", broken)
    run = _read(client, doc, mode="content", model="xiaomi-ocr-0", descriptions=False)
    assert run["status"] == "done" and [w["key"] for w in run["warnings"]] == ["page_not_read"] and run["pages"][0]["markdown"] == ""


# ---- Descriptions asked for, or taken off, when the document is already there ----

MODES = pytest.mark.parametrize("mode, model", [("faithful", "glm-ocr"), ("content", "xiaomi-ocr-0")])


def _texts(run):
    """Descriptions of the two pictures of the document."""
    return [x["description"] for x in run["pages"][0]["figures"] or run["pages"][0]["blocks"] if x["type"] == "image"]


@pytest.fixture
def result(scanned):
    """Reads the document and gives what can be done with its result: see(), option(on), ask(*ids), drop(*ids). Each returns the run at the end of its work."""
    client, doc, _, asked = scanned

    def read(**options):
        run = _read(client, this.doc, **options)["id"]
        asked.clear()
        see = lambda i=run: _finished(lambda: client.get(f"/api/runs/{i}").json())

        def call(method, path, body):
            r = client.request(method, f"/api/runs/{run}/{path}", json=body)
            return see() if r.status_code == 200 else r

        return types.SimpleNamespace(id=run, see=see, option=lambda on, **o: call("PUT", "descriptions", {"descriptions": on, **o}),
                                     check=lambda model: call("POST", "verify", {"similarity": model}),
                                     ask=lambda *ids: call("POST", "pictures", {"ids": ids, "describe": True}), drop=lambda *ids: call("POST", "pictures", {"ids": ids, "describe": False}))

    this = types.SimpleNamespace(read=read, client=client, doc=doc, asked=asked)
    return this


@MODES
def test_descriptions_can_be_asked_for_later(result, mode, model):
    r = result.read(mode=mode, model=model, descriptions=False)
    assert _texts(r.see()) == ["", ""] and r.see()["metrics"]["described"] == 0
    run = r.option(True)
    assert run["status"] == "done" and _texts(run) == ["Una sede."] * 2 and run["options"]["descriptions"] and run["metrics"]["described"] == 2
    assert [name for name, _ in result.asked] == [engine.config.DESCRIPTOR["name"]] * 2  # the text is not read again
    md = result.client.get(f"/api/runs/{r.id}/download/markdown").content
    assert (zipfile.ZipFile(io.BytesIO(md)).read("document.md") if md[:2] == b"PK" else md).count(b"Una sede.") == 2


@MODES
def test_descriptions_are_taken_off_and_put_back_at_once(result, mode, model):
    r = result.read(mode=mode, model=model)
    run = r.option(False)
    assert _texts(run) == ["", ""] and run["status"] == "done" and run["metrics"]["described"] == 0 and not run["undescribed"]
    assert "Una sede" not in result.client.get(f"/api/runs/{r.id}/download/json").text + result.client.get(f"/api/runs/{r.id}/pages/1.html").text
    assert _texts(r.option(True)) == ["Una sede."] * 2 and not result.asked  # they were kept


@MODES
def test_only_the_chosen_pictures_are_described(result, mode, model):
    r = result.read(mode=mode, model=model, descriptions=False)
    assert _texts(r.ask("p1b2")) == ["", "Una sede."] and len(result.asked) == 1
    assert _texts(r.option(True)) == ["Una sede."] * 2 and len(result.asked) == 2
    assert _texts(r.option(False)) == ["", "Una sede."]  # the option takes off only what it has added
    assert _texts(r.drop("p1b2")) == ["", ""] and len(result.asked) == 2


@MODES
def test_the_description_of_one_picture_is_taken_off(result, mode, model):
    r = result.read(mode=mode, model=model)
    run = r.drop("p1b1")
    assert _texts(run) == ["", "Una sede."] and not run["undescribed"]  # it is not missing: it is not wanted
    assert _texts(r.option(True)) == ["", "Una sede."]
    assert _texts(r.ask("p1b1")) == ["Una sede."] * 2 and not result.asked
    r.drop("p1b1"); r.option(False)
    assert _texts(r.option(True)) == ["Una sede."] * 2  # switched on again, it is for all the pictures


@MODES
def test_the_choices_on_the_pictures_outlive_a_new_reading(result, mode, model):
    result.read(mode=mode, model=model).drop("p1b1")
    assert _texts(result.read(mode=mode, model=model).see()) == ["", "Una sede."]
    r = result.read(mode=mode, model=model, descriptions=False)
    r.ask("p1b1")
    assert _texts(result.read(mode=mode, model=model, descriptions=False).see()) == ["Una sede.", ""]


def test_every_version_of_the_document_follows(result):
    first, other = result.read(descriptions=False), result.read(model="minicpm-ocr", descriptions=False, comparison=True)
    first.ask("p1b1")
    assert _texts(other.see()) == ["Una sede.", ""]
    first.option(True)
    assert _texts(other.see()) == ["Una sede."] * 2 and other.see()["options"]["descriptions"] and len(result.asked) == 2
    first.drop("p1b2")
    assert _texts(other.see()) == ["Una sede.", ""]
    third = result.read(model="paddleocr-vl", comparison=True)
    assert _texts(third.see()) == ["Una sede.", ""]
    result.read(model="minicpm-ocr", descriptions=False)  # a new main result without them
    assert _texts(first.see()) == _texts(third.see()) == ["Una sede.", ""] and not first.see()["options"]["descriptions"]


@MODES
def test_another_model_writes_the_descriptions_again(two_writers, result, mode, model):
    small, large = two_writers
    r = result.read(mode=mode, model=model)
    assert _texts(r.option(True, descriptor=large)) == ["Una sede grande."] * 2 and len(result.asked) == 2
    assert _texts(r.option(True, descriptor=small)) == ["Una sede."] * 2 and len(result.asked) == 2  # the first ones were kept
    r.option(False, descriptor=large)
    r.ask("p1b1")
    assert _texts(r.option(False, descriptor=small)) == ["Una sede grande.", ""]  # asked for one by one, it stays as it is
    assert _texts(r.option(True)) == ["Una sede."] * 2  # with the option on, they are all by the same model


@MODES
def test_the_option_is_followed_while_the_work_is_going_on(monkeypatch, result, mode, model):
    chat, put, seen = llm.chat, lambda on: result.client.put(f"/api/runs/{running()['id']}/descriptions", json={"descriptions": on}), []
    running = lambda: next(r for r in engine.RUNS.values() if r["status"] == "running")

    def during(spec, img, prompt, *a, **k):
        reading = spec not in engine.config.DESCRIPTORS.values()
        seen.append("read" if reading else "described")
        if reading or len(seen) == 2:
            assert put(reading).status_code == 200  # switched on during the reading, and off at the first description
        return chat(spec, img, prompt, *a, **k)

    monkeypatch.setattr(llm, "chat", during)
    r = result.read(mode=mode, model=model, descriptions=False)
    run = r.see()
    assert run["status"] == "done" and _texts(run) == ["", ""] and seen == ["read", "described"] and not run["warnings"] and not run["undescribed"]
    assert _texts(r.option(True)) == ["Una sede."] * 2 and len(seen) == 3  # the first one had been written meanwhile


def test_a_picture_asked_for_comes_before_the_others(monkeypatch, result):
    chat, order = llm.chat, []

    def during(spec, img, *a, **k):
        order.append(img.shape[0])
        if len(order) == 1:
            run = next(r for r in engine.RUNS.values() if r["status"] == "running")
            for b in run["pages"][0]["blocks"][:2]:
                assert b["desc_pending"]
            assert result.client.post(f"/api/runs/{run['id']}/pictures", json={"ids": ["p1b3"], "describe": True}).status_code == 200
        return chat(spec, img, *a, **k)

    found = [("image", [100, 100, 400, 300]), ("image", [100, 500, 400, 700]), ("image", [100, 800, 700, 860])]
    url = f"/api/documents/{result.doc}/layout"
    monkeypatch.setattr(boxes.layout, "detect", lambda *a: ([{"type": k, "raw": k, "bbox": b, "score": 0.9} for k, b in found], "PP-DocLayoutV4", None))
    result.client.post(url, json={"dpi": 100})
    assert _finished(lambda: result.client.get(url).json())["status"] == "done"
    monkeypatch.setattr(llm, "chat", during)
    assert _texts(result.read().see()) == ["Una sede."] * 3
    assert order[0] == order[2] > 2 * order[1]  # the third picture is the low one


def test_what_cannot_be_described(monkeypatch, result):
    r = result.read(descriptions=False)
    assert r.ask("p1b3").json()["detail"]["key"] == r.ask("nothing").json()["detail"]["key"] == "not_a_picture"
    monkeypatch.setattr(servers, "find", lambda spec, seen: None)
    for no in (r.ask("p1b1"), r.option(True)):
        assert no.status_code == 409 and no.json()["detail"]["key"] == "model_missing"
    assert _texts(r.see()) == ["", ""] and not r.see()["options"]["descriptions"]
    assert r.option(False)["status"] == "done"  # nothing to write: no model is needed
    engine.RUNS[r.id].update(status="cancelled", composed=False)
    assert r.option(False).json()["detail"]["key"] == "run_not_done"


def test_what_is_described_on_request():
    """Pictures with a caption of their own can be, texts that were read cannot."""
    bl = [B("a", "image", [100, 100, 500, 400]), B("c", "caption", [200, 410, 400, 430], "Figura 1. La sede centrale"), B("f", "formula", [0, 0, 9, 9], "x^2"),
          B("g", "formula", [0, 0, 9, 9], status="failed"), B("t", "table", [0, 0, 9, 9], table=T.parse_table("<table><tr><td>1</td></tr></table>")), B("u", "table", [0, 0, 9, 9])]
    assert [b["id"] for b in engine.pictures({"blocks": bl})] == ["a", "g", "u"]


@MODES
def test_after_a_stop_the_missing_ones_can_be_asked_for(monkeypatch, result, mode, model):
    chat, stop = llm.chat, [True]

    def stopping(spec, *a, **k):
        if stop and spec in engine.config.DESCRIPTORS.values() and stop.pop():
            result.client.post(f"/api/runs/{next(r for r in engine.RUNS.values() if r['status'] == 'running')['id']}/cancel")
            raise servers.Cancelled()
        return chat(spec, *a, **k)

    r = result.read(mode=mode, model=model, descriptions=False)
    monkeypatch.setattr(llm, "chat", stopping)
    run = r.option(True)
    assert run["status"] == "done" and _texts(run) == ["", ""] and run["undescribed"] == 2 and [w["key"] for w in run["warnings"]] == ["extras_cancelled"]
    run = r.option(True)
    assert _texts(run) == ["Una sede."] * 2 and not run["warnings"] and not run["undescribed"]


@MODES
def test_descriptions_of_earlier_versions_can_be_taken_off_and_put_back(result, mode, model):
    r = result.read(mode=mode, model=model)
    for b in engine.RUNS[r.id]["pages"][0]["figures" if mode == "content" else "blocks"]:
        b.pop("desc_made", None)  # they only had the text
    engine.save(engine.RUNS[r.id])
    engine.load_all()
    assert _texts(r.option(False)) == ["", ""]
    assert _texts(r.option(True)) == ["Una sede."] * 2 and not result.asked


def test_a_restart_during_the_descriptions_keeps_the_document(result):
    r = result.read(descriptions=False)
    run = engine.RUNS[r.id]
    run.update(status="running", options={**run["options"], "descriptions": True})
    engine._plan(run)
    engine.save(run)
    engine.load_all()
    run = r.see()
    assert run["status"] == "done" and [w["key"] for w in run["warnings"]] == ["extras_cancelled"] and run["undescribed"] == 2
    assert not any("desc_pending" in b for b in run["pages"][0]["blocks"])
    assert _texts(r.option(True)) == ["Una sede."] * 2


def test_pictures_of_whole_pages_can_be_pointed_at(result):
    r = result.read(mode="content", model="xiaomi-ocr-0")
    html = result.client.get(f"/api/runs/{r.id}/pages/1.html").text
    assert re.findall(r'<blockquote data-id="(\w+)">\s*<p>Una sede.</p>', html) == ["p1b1", "p1b2"]
    assert result.client.get(f"/api/runs/{r.id}/crops/p1b2.png").headers["content-type"] == "image/png"


def _texts_at(client, doc, url, places):
    """The page of `scanned` with these texts in place of its own."""
    client.put(f"{url}/pages/1", json={"blocks": [{"id": f"n{i}", "bbox": b, "type": "text"} for i, b in enumerate(places)]})


def test_a_text_that_the_model_does_not_read_stays_a_picture(monkeypatch, scanned):
    client, doc, *_ = scanned
    broken = servers.ModelError("server_status", server="http://gpu", status=500, detail="Unsupported device")
    monkeypatch.setattr(llm, "chat", lambda *a, **k: (_ for _ in ()).throw(broken))
    r = _read(client, doc, descriptions=False)
    shown = client.get(f"/api/runs/{r['id']}").json()
    b = shown["pages"][0]["blocks"][2]
    assert (b["status"], b["text"], b["notes"]) == ("failed", "", [broken.message])  # no other OCR reads in its place
    assert shown["warnings"] == [{"key": "model_failed", "args": {"model": "GLM-OCR", "count": 1, "total": 1, "detail": broken.message}}]
    assert f"crops/{b['id']}.png" in client.get(f"/api/runs/{r['id']}/pages/1.html").text
    assert f"images/{b['id']}.png" in zipfile.ZipFile(io.BytesIO(client.get(f"/api/runs/{r['id']}/download/markdown").content)).namelist()
    assert (b["id"], 0) in [(m["block"], m["found"]) for m in shown["pages"][0]["compare"]["missing"]]  # as a text it is not there
    monkeypatch.setattr(llm, "chat", lambda *a, **k: {"text": "testo", "secs": 1, "tokens": 1, "gen_secs": 1, "truncated": False, "loop": False})
    assert not _read(client, doc, descriptions=False)["warnings"]


@pytest.mark.parametrize("good, end", [(0, "error"), (1, "done")])
def test_a_model_that_never_reads_stops_at_once(monkeypatch, scanned, good, end):
    client, doc, url, _ = scanned
    _texts_at(client, doc, url, [[100, 400 + 100 * i, 700, 460 + 100 * i] for i in range(5)])
    broken, asked = servers.ModelError("server_status", server="http://gpu", status=500, detail="Unsupported device"), []

    def chat(*a, **k):
        asked.append(a)
        if len(asked) > good:
            raise broken
        return {"text": "testo", "secs": 1, "tokens": 1, "gen_secs": 1, "truncated": False, "loop": False}

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(imaging, "blank", lambda *a: False)
    r = _read(client, doc, descriptions=False)
    assert r["status"] == end and len(asked) == (3 if end == "error" else 5)
    if end == "error":
        assert r["error"] == {"key": "model_refuses", "args": {"model": "GLM-OCR", "detail": broken.message}} and not r["composed"] and not r["warnings"]


def test_the_classic_ocr_is_a_model_like_the_others(monkeypatch, scanned):
    client, doc, url, asked = scanned
    page = boxes.LAYOUTS[doc]["pages"][0]
    pieces = [("letto", [155, 819, 200, 843]), ("Testo", [110, 820, 150, 844])]  # one line, not in order
    monkeypatch.setitem(page, "lines", [{"text": t, "bbox": b, "score": 0.99} for t, b in pieces])
    monkeypatch.setitem(page, "lines_s", 7.0)
    kinds = ["table", "formula", "text"]
    client.put(f"{url}/pages/1", json={"blocks": [{"id": b["id"], "bbox": b["bbox"], "type": k} for b, k in zip(page["blocks"], kinds)]})
    listed = client.get("/api/config").json()["models"][0]  # chosen at start: it is always there
    assert listed["id"] == "pp-ocrv6"
    assert listed["ready"] and listed["server"] is None and listed["kind"] == "pipeline"
    r = _read(client, doc, model="pp-ocrv6", descriptions=False)
    table, formula, text = r["pages"][0]["blocks"]
    assert r["status"] == "done" and not r["warnings"] and not asked
    assert text["text"] == "Testo letto"
    assert r["metrics"]["ocr_page_s"] == 7 and r["metrics"]["total_s"] >= 7  # it did its work while the boxes were being found
    assert [b["status"] for b in (table, formula, text)] == ["ok"] * 3 and not table["table"] and not formula["text"]
    assert client.get(f"/api/runs/{r['id']}/pages/1.html").text.count("<img") == 2  # what it cannot read stays a picture
    again = client.post(f"/api/documents/{doc}/runs", json={"descriptions": False}).json()["id"]
    assert _finished(lambda: engine.RUNS[again])["metrics"]["reused"] == 3  # the same without naming it


@pytest.fixture
def mixed(monkeypatch, scanned):
    """A page with a table, a formula and a text, read by the classic OCR and, only for the first two, by another model."""
    client, doc, url, asked = scanned
    monkeypatch.setitem(boxes.LAYOUTS[doc]["pages"][0], "lines", [{"text": "Testo letto", "bbox": [110, 820, 200, 844], "score": 0.99}])

    def chat(spec, img, prompt, *a, **k):
        asked.append((spec["name"], prompt))
        text = "<table><tr><td>1</td></tr></table>" if "Table" in prompt or "table" in prompt else "x^2"
        return {"text": text, "secs": 1, "tokens": 10, "gen_secs": 1, "truncated": False, "loop": False}

    monkeypatch.setattr(llm, "chat", chat)
    page = client.get(url).json()["pages"][0]["blocks"]
    client.put(f"{url}/pages/1", json={"blocks": [{"id": b["id"], "bbox": b["bbox"], "type": k} for b, k in zip(page, ["table", "formula", "text"])]})
    yield client, doc, asked, lambda **o: _read(client, doc, **{"model": "pp-ocrv6", "descriptions": False, **o})


def test_tables_and_formulas_can_be_read_by_another_model(monkeypatch, mixed):
    client, doc, asked, read = mixed
    kept, room = [], servers.make_room
    monkeypatch.setattr(servers, "make_room", lambda keep, specs: kept.append([s.get("name") for s in keep]) or room(keep, []))
    r = read(tables="glm-ocr")
    table, formula, text = r["pages"][0]["blocks"]
    assert r["status"] == "done" and not r["warnings"] and r["model_name"] == "PP-OCRv6 + GLM-OCR"
    assert (table["table"][0][0]["text"], formula["text"], text["text"]) == ("1", "x^2", "Testo letto")
    assert asked == [("GLM-OCR", "Table Recognition:"), ("GLM-OCR", "Formula Recognition:")]  # the text is not asked to it
    assert kept[0][0] == "GLM-OCR"  # it is the one that takes the memory
    assert r["metrics"]["tokens"] == 20
    assert read(tables="glm-ocr")["metrics"]["reused"] == 3 and len(asked) == 2
    r = read(tables="paddleocr-vl")
    assert [name for name, _ in asked[2:]] == ["PaddleOCR-VL 1.8"] * 2 and r["metrics"]["reused"] == 1  # only what the other one had read
    r = read()  # without it they stay pictures, as before
    assert r["model_name"] == "PP-OCRv6" and not r["pages"][0]["blocks"][0]["table"] and len(asked) == 4
    r = read(model="glm-ocr", tables="paddleocr-vl")  # a model that reads everything does not need it
    assert r["model_name"] == "GLM-OCR" and {name for name, _ in asked[4:]} == {"GLM-OCR"} and len(asked) == 7


def test_the_model_for_tables_and_formulas_has_to_be_there(monkeypatch, mixed):
    client, doc, asked, _ = mixed
    ask = lambda **o: client.post(f"/api/documents/{doc}/runs", json={"model": "pp-ocrv6", "descriptions": False, **o})
    assert ask(tables="gone").status_code == 404
    monkeypatch.setattr(servers, "find", lambda spec, seen: None)
    r = ask(tables="glm-ocr")
    assert r.status_code >= 400 and "GLM-OCR" in r.text and not asked
    assert ask().status_code == 200 and ask(tables="pp-ocrv6").status_code == 200  # it needs no server


def test_tables_and_formulas_can_be_read_by_structure(monkeypatch, mixed):
    client, doc, asked, read = mixed
    sent = []

    def post(url, data, **k):
        wanted = [b["label"] for b in json.loads(data["boxes"])]
        sent.append((data["formula"], wanted))
        return types.SimpleNamespace(status_code=200, json=lambda: {"contents": ["y^2" if w == "formula" else "<table><tr><td>2</td></tr></table>" for w in wanted]})

    monkeypatch.setattr(engine.httpx, "post", post)
    table, formula, text = read(tables="pp-structurev3", formula="unimernet")["pages"][0]["blocks"]
    assert (table["table"][0][0]["text"], formula["text"], text["text"]) == ("2", "y^2", "Testo letto") and not asked
    read(tables="pp-structurev3", formula="pp-formulanet-s")
    assert sent == [("UniMERNet", ["table", "formula"]), ("PP-FormulaNet-S", ["formula"])]


def test_models_that_read_the_formulas_of_structure(monkeypatch, scanned):
    client, doc, url, _ = scanned
    c, sent = engine.config, []
    every = [m["id"] for m in c._REGISTRY["formulas"]]
    assert list(c.formulas("")) == list(c.formulas("wrong")) == every and every[0] == "pp-formulanet-s"
    assert list(c.formulas("PP-FormulaNet_plus-M, wrong,,unimernet")) == ["pp-formulanet-plus-m", "unimernet"]  # the names of PaddleOCR are good too
    assert {"key": "name_not_known", "args": {"variable": "FORMULA_MODELS", "model": "wrong", "names": ", ".join(every)}} in c.PROBLEMS
    monkeypatch.setattr(c, "FORMULAS", c.formulas("pp-formulanet-plus-m,unimernet"))
    assert [(m["id"], m["name"]) for m in client.get("/api/config").json()["formulas"]] == [("pp-formulanet-plus-m", "PP-FormulaNet_plus-M"), ("unimernet", "UniMERNet")]

    class Answer:
        status_code = 200

        def __init__(self, data):
            self.contents = ["x^2" if b["label"] == "formula" else "testo" for b in json.loads(data["boxes"])]
            sent.append((data["formula"], self.contents))

        def json(self):
            return {"contents": self.contents}

    monkeypatch.setattr(engine.httpx, "post", lambda url, data, **k: Answer(data))
    page = client.get(url).json()["pages"][0]["blocks"]
    client.put(f"{url}/pages/1", json={"blocks": [{"id": b["id"], "bbox": b["bbox"], "type": "formula" if i == 0 else b["type"]} for i, b in enumerate(page)]})
    read = lambda **o: _read(client, doc, model="pp-structurev3", descriptions=False, **o)
    assert read()["options"]["formula"] == "pp-formulanet-plus-m" and sent == [("PP-FormulaNet_plus-M", ["x^2", "testo"])]
    read(formula="unimernet")
    assert sent[1:] == [("UniMERNet", ["x^2"])]  # only the formulas are read again
    assert read(formula="pp-formulanet-plus-m")["metrics"]["reused"] == 3 and len(sent) == 2
    assert read(formula="gone")["options"]["formula"] == "pp-formulanet-plus-m"


def test_structure_reads_the_confirmed_boxes(monkeypatch, tmp_path):
    sent = {}

    class Answer:
        status_code = 200
        json = staticmethod(lambda: {"contents": ["Titolo", "<table><tr><td>1</td></tr></table>", None]})

    monkeypatch.setattr(engine.httpx, "post", lambda url, data, **k: sent.update(data, url=url) or Answer)
    (tmp_path / "p.png").write_bytes(b"x")
    line = {"text": "dal vecchio OCR", "bbox": [0, 60, 50, 70], "score": 1}
    bl = [B("a", "title", [0, 0, 50, 10], status="pending"), B("i", "image", [0, 10, 50, 20], status="pending"), B("t", "table", [0, 20, 50, 40], status="pending"),
          B("x", "text", [0, 60, 50, 70], status="pending", lines=[line])]
    engine._structure("http://structure:8001", tmp_path / "p.png", bl, "it", "UniMERNet")
    assert sent["language"] == "it" and sent["formula"] == "UniMERNet"
    assert [x["label"] for x in json.loads(sent["boxes"])] == ["doc_title", "table", "text"] and sent["url"].endswith("/read")
    assert [b["status"] for b in bl] == ["ok", "ok", "ok", "failed"] and bl[2]["table"][0][0]["text"] == "1" and not bl[3]["text"]


# ---- Pages: sheet, orientation and trimming ----

def test_sheet_sizes():
    assert [round(v * 25.4) for v in pages.sheet_size("A4")] == [210, 297] and [round(v * 25.4) for v in pages.sheet_size("300x200")] == [200, 300]
    for name in ("", "A9", "20x300", "210x9999", "axb"):
        with pytest.raises(ValueError):
            pages.sheet_size(name)


@pytest.mark.parametrize("turns", [0, 1, 2, 3])
def test_pages_end_up_upright_straight_and_trimmed(tmp_path, turns):
    """A sheet turned and tilted on the dark bed of the scanner."""
    sheet = cv2.imread(str(SAMPLE / "report.png"))
    h, w = sheet.shape[:2]
    bed = np.full((h + 500, w + 700, 3), 45, np.uint8)
    bed[200:200 + h, 300:300 + w] = sheet
    m = cv2.getRotationMatrix2D((bed.shape[1] / 2, bed.shape[0] / 2), 3, 1)
    bed = cv2.warpAffine(bed, m, bed.shape[1::-1], borderValue=(45, 45, 45))
    cv2.imwrite(str(tmp_path / "bed.png"), np.rot90(bed, turns))
    p = pages.prepare(tmp_path / "bed.png", 0, 150, "A4")
    assert p["turn"] == turns and p["cut"] and abs(imaging.skew_angle(p["img"])) < 0.2
    assert abs(p["img"].shape[0] / p["img"].shape[1] - 297 / 210) < 0.02 and p["dpi"] > 135
    assert p["img"][:20].mean() > 200 and p["img"][:, -20:].mean() > 200  # nothing left of the bed
    whole = pages.prepare(tmp_path / "bed.png", 0, 150, "A4", turn=turns, cut=False)
    assert not whole["cut"] and whole["img"][700:900, :10].mean() < 120


def test_the_rest_of_the_sheet_has_the_colour_of_the_paper():
    img = np.full((1000, 1000, 3), 235, np.uint8)
    img[60:940, 60:940] = 20  # a dark picture that covers most of the scan
    out = pages.fit(img, 1000 / 210 * 25.4, "A4")
    assert abs(out.shape[0] / out.shape[1] - 297 / 210) < 0.01 and out[-1].min() == 235 and out[300:1100, 60:940].max() == 20


@pytest.mark.parametrize("sheet, body", [("A5", 8), ("A4", 11.5), ("A3", 16.5)])
def test_tables_and_formulas_grow_with_the_sheet(tmp_path, sheet, body):
    """The same scan on another sheet: every text changes size in the same way, in Word and in the PDF."""
    page = {"n": 1, "columns": [], **{k: v for k, v in pages.prepare(SAMPLE / "report.png", 0, 150, sheet).items() if k in ("img", "dpi")}}
    img = page.pop("img")
    page["h"], page["w"] = img.shape[:2]
    cv2.imwrite(str(tmp_path / "page-1.png"), img)
    at = lambda *v: [page["w"] * v[0], page["h"] * v[1], page["w"] * v[2], page["h"] * v[3]]
    page["blocks"] = [B("a", "text", at(.065, .1, .49, .2), "Nel corso dell'anno la sede principale ha ridotto i consumi elettrici del 12 per cento rispetto all'esercizio precedente. "
                        "Il risultato dipende soprattutto dalla sostituzione dell'impianto di illuminazione e da una gestione più attenta degli orari di accensione."),
                      B("t", "table", at(.07, .228, .925, .354)), B("f", "formula", at(.36, .63, .59, .685), "C = p + 1")]
    page["blocks"][1]["table"] = T.parse_html("<table>" + "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in
                                              [("Trimestre", "Consumo"), ("Primo", "18.450"), ("Secondo", "14.200"), ("Terzo", "12.980"), ("Quarto", "16.730")]) + "</table>")
    recon.attach_lines(page["blocks"], layout.ocr_lines(img))
    engine._finish_page(img, page)
    size = {b["id"]: b["style"]["size"] for b in page["blocks"]}
    assert abs(size["a"] - body) <= 0.1 * body and abs(size["t"] - body) <= 0.12 * body and size["f"] == size["a"]
    from docx import Document
    doc = Document(io.BytesIO(export.docx({"pages": [page]}, tmp_path)))
    xml = doc.element.xml
    assert f'<w:sz w:val="{round(size["f"] * 2)}"/>' in xml.split("<m:oMath>")[1].split("</m:oMath>")[0]
    assert [e.tag.split("}")[1] for e in doc.tables[0]._tbl.tblPr][:3] == ["tblStyle", "tblW", "tblInd"]  # Word wants this order


def test_a_line_shared_by_two_boxes_is_read_once():
    lines = [{"text": f"riga {i}", "bbox": [100, 100 + i * 30, 500, 120 + i * 30], "score": 1} for i in range(6)]
    bl = [B("a", "text", [95, 95, 505, 185]), B("b", "text", [95, 155, 505, 275])]  # the third line is in both
    areas = recon.read_areas(bl, lines)
    assert areas["a"][3] <= areas["b"][1] + 1
    assert missing.twice(bl, areas) == {} and [b["bbox"] for b in bl] == [[95, 95, 505, 185], [95, 155, 505, 275]]


def test_page_number_and_title_are_named_before_the_reading():
    line = lambda text, y, h: {"lines": [{"text": text, "bbox": [100, y, 400, y + h], "score": 1}]}
    bl = [B("a", "heading", [100, 50, 400, 90], **line("Relazione", 50, 40)), B("b", "text", [100, 200, 400, 220], **line("testo", 200, 20)),
          B("c", "footer", [100, 1300, 400, 1320], **line("Pagina 2", 1300, 20)), B("d", "footer", [100, 1330, 400, 1350], **line("Via Roma 12", 1330, 20))]
    boxes.rename(bl, {"n": 1, "w": 1000, "h": 1400})
    assert [b["type"] for b in bl] == ["title", "text", "page_number", "footer"]


def test_pieces_in_excess_are_reported():
    a, b = np.zeros((1000, 800), bool), np.zeros((1000, 800), bool)
    blocks = [B(f"p1b{i}", "text", [100, i * 200, 700, i * 200 + 120], "x", style={"size": 11}) for i in range(4)]
    for i in range(4):
        for row in range(3):
            a[i * 200 + row * 24 + 4:i * 200 + row * 24 + 14, 100:700:2] = True
        for row in range(5 if i == 1 else 3):  # one has two rows that the original does not have
            b[i * 200 + row * 24 + 4:i * 200 + row * 24 + 14, 100:700:2] = True
    places = {k["id"]: k["bbox"] for k in blocks}
    pieces, found = missing.find(a, b, blocks, places, 150)
    assert [p["block"] for p in pieces] == ["p1b1"] and 1.5 < pieces[0]["extra"] < 1.8 and 0.8 < found < 0.9
    inner = B("in", "text", [120, 210, 400, 260], "x", style={"size": 11})
    assert missing.twice([*blocks, inner]) == {"in": "p1b1"} and missing.twice(blocks) == {}
    assert missing.twice([blocks[0], B("s", "stamp", [120, 10, 200, 90])]) == {}  # a stamp on a text is not a repetition


def _reading(rows, score=0.98):
    """Lines of the quick reading, and their ink: one line of text for each row."""
    ink, lines = np.zeros((1000, 800), bool), []
    for i, row in enumerate(rows):
        lines.append({"text": row, "bbox": [100, 100 + i * 30, 700, 120 + i * 30], "score": score})
        ink[102 + i * 30:118 + i * 30, 100:700:3] = True
    return lines, ink


def test_words_added_by_the_model_are_found():
    lines, ink = _reading(["La temperatura media degli uffici", "e stata mantenuta tra 19 e 21 gradi", "con perdite di calorelungo la facciata"])
    look = lambda text, **k: additions.find([B("a", "text", [95, 95, 705, 185], text)], k.get("lines", lines), k.get("ink", ink), 150).get("a", {}).get("added")
    right = "La temperatura media degli uffici è stata mantenuta tra 19 e 21 gradi con perdite di calore lungo la facciata"
    assert look(right) is None  # accents, and words that the quick reading joined, are not additions
    assert look(right.replace("temperatura", "temperatara")) is None
    assert look(right.replace("uffici è", "uffici non è")) == ["non"]
    assert look(right + ". Documento riservato.") == ["Documento riservato."]
    assert len(look(right + " lungo la facciata")[0].split()) == 3  # repeated: either copy can be the added one
    assert look(right.replace("con perdite di calore lungo la facciata", "il presente contratto scade domani")) is not None  # invented
    skipped = ink.copy()
    skipped[192:208, 100:700:3] = True  # a line that the quick reading did not see
    assert additions.find([B("a", "text", [95, 95, 705, 215], right + " Documento riservato.")], lines, skipped, 150) == {}
    assert look(right + ". Documento riservato.", lines=_reading([l["text"] for l in lines], 0.5)[0]) is None


def test_rows_added_to_a_table_are_found():
    lines, ink = _reading(["Trimestre Consumo", "Primo 18.450", "Secondo 14.200"])
    cell = lambda x, s: {"text": s, "rs": 1, "cs": 1, "head": False, "x": x}
    table = [[cell(0, a), cell(1, b)] for a, b in (("Trimestre", "Consumo"), ("Primo", "18.450"), ("Secondo", "14.200"))]
    look = lambda t: additions.find([B("t", "table", [95, 95, 705, 185], table=t)], lines, ink, 150).get("t", {}).get("added")
    assert look(table) is None
    assert look([*table, [cell(0, "Totale"), cell(1, "32.650")]]) == ["Totale", "32.650"]
    assert look([*table, table[2]]) == ["Secondo", "14.200"]


def test_an_addition_is_a_piece_in_excess_and_is_told_to_the_interface():
    lines, ink = _reading(["riga uno", "riga due", "riga tre"])
    block = B("a", "text", [95, 95, 705, 185], "riga uno riga due riga tre aggiunta", style={"size": 11})
    added = additions.find([block], lines, ink, 150)
    pieces, found = missing.find(ink, ink, [block], {"a": block["bbox"]}, 150, added=added)
    assert pieces[0]["added"] == ["aggiunta"] and pieces[0]["extra"] > 1.3 and found < 0.8
    page = {"n": 1, "w": 800, "h": 1000, "dpi": 150, "blocks": [block], "compare": {"missing": pieces}}
    assert 'data-added="[&quot;aggiunta&quot;]"' in render.page_html(page, "")
    assert "data-added" not in render.page_html({**page, "compare": None}, "")


def test_the_place_of_the_added_words_in_the_rebuilt_page(tmp_path):
    cv2.imwrite(str(tmp_path / "page-1.png"), np.full((1754, 1240, 3), 255, np.uint8))
    page = {"n": 1, "w": 1240, "h": 1754, "dpi": 150, "blocks": [B("a", "text", [100, 200, 1100, 260], "Prima parola e poi aggiunta finale", style={"size": 11})]}
    _, pos, spots = compare.render(page, tmp_path, ["aggiunta finale"])
    assert len(spots) == 1 and spots[0][0] > pos["a"][0] + 50 and abs(spots[0][1] - pos["a"][1]) < 40


def test_charts_stay_pictures(monkeypatch, tmp_path):
    read = B("c", "chart", [100, 100, 500, 400], status="")
    monkeypatch.setattr(llm, "chat", lambda *a, **k: pytest.fail("a chart must not be read"))
    engine._recognize(config.MODELS["xiaomi-ocr-0"], None, read, None)  # it has a request for charts, used only for the content
    assert read["status"] == "ok" and not read["table"]
    cells = [[{"text": "Primo", "rs": 1, "cs": 1, "head": True, "x": 0}, {"text": "18000", "rs": 1, "cs": 1, "head": True, "x": 1}]]
    cv2.imwrite(str(tmp_path / "page-1.png"), np.full((1000, 800, 3), 255, np.uint8))
    page = {"n": 1, "w": 800, "h": 1000, "dpi": 150, "blocks": [B("a", "chart", [100, 100, 500, 400], table=cells)]}  # read by an older version
    word = zipfile.ZipFile(io.BytesIO(export.docx({"pages": [page]}, tmp_path))).read("word/document.xml").decode()
    assert "18000" not in render.page_html(page, "") + render.markdown({"pages": [page]}) + word


def test_a_blank_box_is_not_read():
    img = np.random.default_rng(1).integers(244, 252, (400, 400, 3), np.uint8)  # paper with some noise
    assert imaging.blank(img, [50, 50, 300, 200])
    cv2.putText(img, "a", (100, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (190,) * 3, 1, cv2.LINE_AA)  # faint, but there
    assert not imaging.blank(img, [50, 50, 300, 200])


def _pdf(tmp_path, dpi=None, text=False):
    """A4 PDF with a scan at the given resolution and, optionally, real text."""
    from PIL import Image
    img = Image.open(SAMPLE / "report.png").convert("RGB")
    out = tmp_path / "x.pdf"
    img.resize((round(8.27 * dpi), round(11.69 * dpi))).save(out, resolution=dpi)
    if text:
        import ctypes
        import pypdfium2 as pdfium
        import pypdfium2.raw as raw
        doc = pdfium.PdfDocument(out)
        page = doc[0]
        o = raw.FPDFPageObj_NewTextObj(doc.raw, b"Helvetica", 12)
        raw.FPDFText_SetText(o, (ctypes.c_ushort * 5)(*map(ord, "Ciao"), 0))
        raw.FPDFPage_InsertObject(page.raw, o)
        page.gen_content()
        doc.save(tmp_path / "y.pdf")
        out = tmp_path / "y.pdf"
    return out


def test_detected_resolution(tmp_path):
    assert imaging.resolution(SAMPLE / "report.png") == {"dpi": 200, "estimated": False}
    assert abs(imaging.resolution(_pdf(tmp_path, 150))["dpi"] - 150) <= 1
    assert imaging.resolution(_pdf(tmp_path, 150, text=True))["dpi"] is None  # vector text: no limit


def test_scan_in_pdf_is_not_enlarged(tmp_path):
    img, dpi, *_ = imaging.load_page(_pdf(tmp_path, 150), 0, 300)
    assert abs(dpi - 150) <= 1 and abs(img.shape[1] - 1240) <= 2


def test_scan_at_600_dpi(tmp_path, client):
    scan = _pdf(tmp_path, 600)
    assert abs(imaging.resolution(scan)["dpi"] - 600) <= 1 and "400, 600]" in client.get("/js/app.js").text
    img, dpi, *_ = imaging.load_page(scan, 0, 600)
    assert abs(dpi - 600) <= 1 and abs(img.shape[1] - 4962) <= 2
    d = client.post("/api/documents", files={"file": ("x.pdf", scan.read_bytes())}).json()
    assert client.post(f"/api/documents/{d['id']}/layout", json={"dpi": 600}).status_code == 200
    assert client.post(f"/api/documents/{d['id']}/layout", json={"dpi": 601}).status_code == 422


@pytest.mark.parametrize("mode, name", [("1", "x.png"), ("L", "x.png"), ("P", "x.png"), ("RGBA", "x.png"), ("L", "x.jpg"), ("RGB", "x.jpg")])
def test_image_at_a_very_high_resolution(tmp_path, monkeypatch, mode, name):
    """A page at 2400 DPI has 557 million pixels: it is opened, and made smaller before anything else."""
    from PIL import Image
    assert 2 * Image.MAX_IMAGE_PIXELS > 21000 * 29000  # Pillow refuses an image with twice as many
    img = Image.open(SAMPLE / "report.png").convert("RGB").resize((4960, 7016)).convert(mode)  # as if the sheet were smaller
    img.save(tmp_path / name, dpi=(2400, 2400))
    seen, convert = [], Image.Image.convert
    monkeypatch.setattr(Image.Image, "convert", lambda im, *a, **k: seen.append(im.size) or convert(im, *a, **k))
    out, dpi, *_ = imaging.load_page(tmp_path / name, 0, 300)
    assert abs(dpi - 300) < 1 and abs(out.shape[1] - 620) <= 1 and abs(out.shape[0] - 877) <= 1 and out.shape[2] == 3
    assert mode in ("1", "P", "RGBA") or max(max(s) for s in seen) < 1000  # colours are only made once the image is small
    small = cv2.resize(cv2.imread(str(SAMPLE / "report.png")), (out.shape[1], out.shape[0]), interpolation=cv2.INTER_AREA)
    assert np.abs(small.astype(int) - out).mean() < 6
    exif = Image.Exif()
    exif[0x0112] = 6  # turned by the camera
    img.save(tmp_path / ("turned-" + name), dpi=(2400, 2400), exif=exif)
    assert imaging.load_page(tmp_path / ("turned-" + name), 0, 300)[0].shape[:2] == (out.shape[1], out.shape[0])


def test_document_language(tmp_path, client):
    page = {"n": 1, "w": 1000, "h": 1400, "dpi": 120, "columns": [], "blocks": []}
    cv2.imwrite(str(tmp_path / "page-1.png"), np.full((1400, 1000, 3), 255, np.uint8))
    data = export.docx({"pages": [page], "options": {"language": "pl"}}, tmp_path)
    styles = zipfile.ZipFile(io.BytesIO(data)).read("word/styles.xml").decode()
    assert 'w:val="pl-PL"' in styles and "en-US" not in styles.split("w:eastAsia")[0]
    assert client.post("/api/documents/x/layout", json={"language": "xx"}).status_code == 422
    assert recon.LABEL.match("Rysunek 1. Sprzedaż") and recon.LABEL.match("Fot. 3 Widok") and recon.LABEL.match("Tabela 2.")
    assert T.reflow("Umowa została podpi-\nsana przez obie stro\u0144-\nśród nich") == "Umowa została podpisana przez obie strońśród nich"


def test_similarity_with_decision_model(monkeypatch):
    from bestocr import similarity
    img = np.full((400, 600, 3), 255, np.uint8)
    cv2.putText(img, "testo", (20, 60), 0, 1, (0, 0, 0), 2)
    seen, spec = [], config.similarities()["jev-vision"]
    monkeypatch.setattr(similarity.llm, "choose", lambda model, im, *a: seen.append((model, im.shape)) or {"A": 0.3, "B": 0.7})
    blocks = [{"id": "a", "bbox": [10, 20, 200, 80]}, {"id": "b", "bbox": [10, 200, 200, 260]}]
    assert similarity.judge(spec, img, img, blocks, {"a": [0, 10, 300, 390]}) == {"a": 0.3, "b": 0.0}
    assert len(seen) == 1 and seen[0][0] is spec and seen[0][1][0] < 260  # the missing block asks nothing, the white below is trimmed
    done = [{"compare": {"chars": 10, "dist": 0, "layout": 1.0, "diffs": [], "judged": {"a": 0.3, "b": 0.5}, **more}} for more in ({}, {"same": 0.8})]
    assert [compare.summary([p])["jev_sim"] for p in done] == [0.5, 0]  # each model has its own threshold


def test_the_last_word_is_not_cut_where_the_next_box_starts():
    from bestocr import similarity
    img = np.full((400, 600, 3), 255, np.uint8)
    for x1, x2 in ((30, 110), (120, 170), (173, 226)):  # two words, and a letter gap in the second
        img[30:50, x1:x2] = 0
    img[100:380, 240:580] = 0  # a chart, lower down in the next box
    boxes = {"a": [20, 10, 200, 390], "b": [205, 10, 590, 390]}
    assert 226 <= similarity._whole(img, "a", boxes)[2] < 240
    img[30:50, 180:226] = 255  # now the word ends before
    assert similarity._whole(img, "a", boxes)[2] <= 205


def test_rebuilt_crop_leaves_out_the_line_above():
    from bestocr import similarity
    img = np.full((60, 300, 3), 255, np.uint8)
    img[0:4, 40:160] = 0  # feet of the letters of the line above: the box starts a little before its own line
    img[14:30, 20:180] = 0
    crop = similarity._cut(img, (0, 0, 300, 60), trim=True)
    assert crop[:, :, 0].min(axis=1)[0] == 255 and (crop[:, 20:180] == 0).all(axis=(1, 2)).sum() == 16
    img[0:4] = 255
    img[0:16, 20:180] = 0  # its own line, very close to the edge
    assert (similarity._cut(img, (0, 0, 300, 60), trim=True)[:, 20:180] == 0).all(axis=(1, 2)).sum() == 30
    img[14:30] = 255
    img[0:3, 90:100] = 0
    img[3:16] = 255  # nothing else in the box
    assert similarity._cut(img, (0, 0, 300, 60), trim=True)[:3, 90:100].max() == 0


@pytest.fixture
def server(monkeypatch):
    """A llama.cpp server that starts without a model, as in the container "jev", or one of another kind. Yields what it holds and the requests it receives."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    seen = types.SimpleNamespace(models={}, asked=[], refuses=False, stops=False, pages=None)  # pages: answers of the other kinds {path: body}

    class Handler(BaseHTTPRequestHandler):
        log_message = lambda *a: None

        def answer(self, body, code=200):
            self.send_response(code)
            self.end_headers()
            self.wfile.write(body.encode() if isinstance(body, str) else json.dumps(body).encode())

        def do_GET(self):
            if seen.pages is not None:
                return self.answer(seen.pages.get(self.path, "not here"), 200 if self.path in seen.pages else 404)
            if self.path == "/models":
                return self.answer({"data": [{"id": k, "status": {"value": v}} for k, v in seen.models.items()]})
            if self.path == "/props":
                return self.answer({"role": "router"})
            self.send_response(200)
            self.end_headers()
            say = lambda model, event, **data: (self.wfile.write(f"data: {json.dumps({'model': model, 'event': event, **data})}\n\n".encode()), self.wfile.flush())
            say("other", "download_finished")
            while not seen.models:
                time.sleep(0.01)
            ref = next(iter(seen.models))
            say(ref, "download_progress", data={"progress": {"mmproj": {"done": 100, "total": 100}, "model": {"done": 50, "total": 300}}})
            time.sleep(0.3)
            seen.models[ref] = "incomplete" if seen.stops else "unloaded"
            say(ref, "download_failed" if seen.stops else "download_finished")

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.asked.append((self.path, body))
            if self.path == "/models" and seen.refuses:
                return self.answer({"error": {"message": "resolves no file to download"}}, 400)
            if self.path == "/models":
                seen.models[body["model"]] = "downloading"
            if self.path == "/models/unload" and "downloading" in seen.models.values():
                seen.stops = True
            if self.path.endswith("/chat/completions"):
                return self.answer('data: {"choices": [{"delta": {"content": "testo"}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')
            self.answer({"answers": {"same": {"noul": 0.12345}}} if self.path == "/v1/systemone" else {"success": True})

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    threading.Thread(target=http.serve_forever, daemon=True).start()
    seen.url = f"http://127.0.0.1:{http.server_port}"
    monkeypatch.setitem(config.SIMILARITIES, "minicpm-ocr-jev", config.similarities(seen.url + "@minicpm-ocr-jev")["minicpm-ocr-jev"])
    monkeypatch.setattr(servers, "_seen", {})
    monkeypatch.setattr(servers, "pulls", {})
    yield seen
    http.shutdown()


def test_the_server_of_each_model(monkeypatch):
    monkeypatch.setattr(config, "PROBLEMS", [])
    where = lambda models: [(m["id"], m["url"], m["model"], m["name"]) for m in models.values()]
    dmr, jev_vision, qwen = config.DMR_URL, "hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M", "ai/qwen3-vl:2B-UD-Q4_K_XL"
    assert where(config.deciders(f"{jev_vision},http://jev:8002@{qwen},https://remoto.com:5000@minicpm-ocr-jev")) == [
        ("jev-vision", dmr, jev_vision, "Jev-Vision 2B"), ("qwen3-vl-2b", "http://jev:8002", qwen, "Qwen3-VL 2B")]
    assert config.PROBLEMS == [{"key": "model_not_suitable", "args": {"variable": "DECISION_MODELS", "model": "minicpm-ocr-jev"}}]  # it cannot look for captions
    assert config.similarities("https://remoto.com:5000@minicpm-ocr-jev")["minicpm-ocr-jev"]["url"] == "https://remoto.com:5000"
    # Without a server: DMR, except the models that have their own container.
    assert {m["url"] for m in config.ocr_models().values() if m["engine"] == "chat"} == {dmr} and config.ocr_models()["pp-structurev3"]["url"] == "http://structure:8001"
    assert config.similarities()["minicpm-ocr-jev"]["url"] == "http://jev:8002" and "url" not in config.similarities()["image"]
    assert config.ocr_models("gpu:8001/@pp-structurev3")["pp-structurev3"]["url"] == "http://gpu:8001"
    # The same model on two servers can be told apart, also in the results.
    assert {m["url"] for m in (config.DESCRIPTOR, config.deciders()[qwen])} == {"http://llama-cpu:8003"}
    two = config.descriptors(f"qwen3-vl-2b,http://gpu.lan:8000/v1/@{qwen},http://gpu.lan:8000@{qwen}")
    assert where(two) == [("qwen3-vl-2b", "http://llama-cpu:8003", qwen, "Qwen3-VL 2B"), ("qwen3-vl-2b-gpu-lan-8000", "http://gpu.lan:8000", qwen, "Qwen3-VL 2B (gpu.lan:8000)")]
    assert list(two) == [qwen, qwen + "@gpu.lan:8000"]
    # A version of a known model is asked in the same way wherever it is, a digest is not a server, a password is not shown.
    other = config.ocr_models("https://me:secret@gpu.lan@PaddlePaddle/PaddleOCR-VL-1.8,http://gpu.lan@ai/some@sha256:ab12,ai/some@sha256:ab12").values()
    assert [(m["url"], m["model"]) for m in other] == [("https://me:secret@gpu.lan", "PaddlePaddle/PaddleOCR-VL-1.8"), ("http://gpu.lan", "ai/some@sha256:ab12"), (dmr, "ai/some@sha256:ab12")]
    assert next(iter(other))["prompt"] == config.ocr_models()["paddleocr-vl"]["prompt"] and "secret" not in str([m["id"] + m["name"] for m in other])
    config.PROBLEMS.clear()
    assert list(config.ocr_models("http://gpu.lan:8000,https://me:secret@@glm-ocr,ftp://gpu.lan@glm-ocr,minicpm-ocr-jev")) == list(config.ocr_models())  # nothing can be used
    assert [p["key"] for p in config.PROBLEMS] == ["entry_not_valid"] * 3 + ["model_not_suitable"] and "secret" not in str(config.PROBLEMS)


def test_one_server_for_several_models(server):
    """The container "llama-cpu" has the models under the names of Hugging Face, and loads the one that each request asks for."""
    server.models = {"unsloth/Qwen3-VL-2B-Instruct-GGUF:UD-Q4_K_XL": "unloaded", "unsloth/Qwen3-VL-4B-Instruct-GGUF:UD-Q4_K_XL": "unloaded"}
    small, large = config.DESCRIPTORS.values()
    for spec in (small, large, config.deciders()[small["ref"]]):
        assert spec["url"] == "http://llama-cpu:8003"
        spec = {**spec, "url": server.url}
        assert servers.ready(spec) and servers.prepare(spec) is None  # context and threads are in the command of the container
        assert llm.chat(spec, np.zeros((300, 300, 3), np.uint8), "Describe it")["text"] == "testo"
        path, body = server.asked[-1]
        assert path == "/v1/chat/completions" and body["model"] == spec["hf"]


LISTED = lambda *ids, by="vllm": {"/v1/models": {"data": [{"id": i, "owned_by": by} for i in ids]}}


@pytest.mark.parametrize("pages,asked,kind,name", [
    ({"/models": [{"tags": ["docker.io/ai/glm-ocr:q8_0"]}]}, "glm-ocr", "dmr", "ai/glm-ocr:q8_0"),
    ({"/models": []}, "glm-ocr", "dmr", None),
    ({"/models": {"data": []}, "/props": {"role": "router"}}, "glm-ocr", "router", None),
    ({"/models": {"data": [{"id": "ggml-org/GLM-OCR-GGUF:Q8_0", "status": {"value": "unloaded"}}]}}, "glm-ocr", "router", "ggml-org/GLM-OCR-GGUF:Q8_0"),  # not from Docker Hub
    ({"/models": {"data": [{"id": "ggml-org/GLM-OCR-GGUF:Q8_0", "status": {"value": "downloading"}}]}}, "glm-ocr", "router", None),
    ({"/models": {"data": [{"id": "ggml-org/GLM-OCR-GGUF:Q8_0", "status": {"value": "incomplete"}}]}}, "glm-ocr", "router", None),  # its download stopped halfway
    ({"/models": {"data": [{"id": "a/PaddleOCR-VL-GGUF:Q4", "status": {"value": "unloaded"}}, {"id": "PaddleOCR-VL-1.8", "status": {"value": "loaded"}}]}}, "paddleocr-vl", "router", "PaddleOCR-VL-1.8"),
    ({"/models": {"data": [{"id": "PaddlePaddle/PaddleOCR-VL-1.8-GGUF:F16", "status": {"value": "loaded"}}]}}, "paddleocr-vl", "router", "PaddlePaddle/PaddleOCR-VL-1.8-GGUF:F16"),
    (LISTED("PaddlePaddle/PaddleOCR-VL-1.8"), "paddleocr-vl", "other", "PaddlePaddle/PaddleOCR-VL-1.8"),
    ({"/models": "<html>", **LISTED("a/MiniCPM-OCR-Jev", "a/MiniCPM-OCR-1.0")}, "minicpm-ocr", "other", "a/MiniCPM-OCR-1.0"),
    (LISTED("mio"), "mio", "other", "mio"),
    (LISTED("another"), "glm-ocr", "other", None),
    (LISTED("/models/model.gguf", by="llamacpp"), "glm-ocr", "other", "/models/model.gguf"),  # its only model answers to any name
])
def test_kinds_of_servers(server, pages, asked, kind, name):
    server.pages, spec = pages, next(iter(config.ocr_models(f"{server.url}@{asked}").values()))
    seen = servers.look(server.url)
    assert seen.kind == kind and servers.find(spec, seen) == name and servers.ready(spec) == bool(name)
    if name:
        assert llm.chat(spec, np.zeros((300, 300, 3), np.uint8), "OCR:")["text"] == "testo"
        path, body = server.asked[-1]
        assert body["model"] == name and path == ("/engines/llama.cpp" if kind == "dmr" else "") + "/v1/chat/completions"
        servers.prepare(spec)
        assert (server.asked[-1][0] == "/engines/_configure") == (kind == "dmr")


def test_a_server_that_cannot_download_its_model(monkeypatch, client, server):
    server.pages = LISTED("another")
    monkeypatch.setattr(config, "MODELS", config.ocr_models(server.url.replace("//", "//me:secret@") + "@glm-ocr"))
    answer = client.get("/api/config")
    m = answer.json()["models"][0]
    assert m["up"] and not m["ready"] and not m["pulls"] and m["server"] == server.url and "secret" not in answer.text
    r = client.post("/api/models/glm-ocr/pull")
    assert r.status_code == 409 and r.json()["detail"] == {"key": "model_not_served", "args": {"model": "GLM-OCR", "server": server.url}}
    assert client.post("/api/models/other/pull").status_code == 404 and client.post("/api/similarities/image/pull").status_code == 404


def test_only_this_computer_is_told_to_free_the_memory(monkeypatch, server):
    told = []
    call = servers.call
    monkeypatch.setattr(servers, "call", lambda method, url, *a, **k: told.append(url) or call(method, url, *a, **k))
    glm, paddle, far = (next(iter(config.ocr_models(x).values())) for x in (server.url + "@glm-ocr", server.url + "@paddleocr-vl", "https://gpu.lan@glm-ocr"))
    server.models = {"ggml-org/GLM-OCR-GGUF:Q8_0": "loaded", "PaddlePaddle/PaddleOCR-VL-1.8-GGUF:F16": "sleeping", "someone/else:Q4": "loaded"}
    servers.make_room([paddle], [glm, paddle, far])
    assert server.asked == [("/models/unload", {"model": "ggml-org/GLM-OCR-GGUF:Q8_0"})]
    server.models["ggml-org/GLM-OCR-GGUF:Q8_0"] = "unloaded"
    servers.free(glm); servers.free(far)
    assert len(server.asked) == 1 and set(told) == {server.url}
    servers.free(paddle)
    assert server.asked[1:] == [("/models/unload", {"model": "PaddlePaddle/PaddleOCR-VL-1.8-GGUF:F16"})]


def test_similarity_with_the_model_made_for_ocr(server):
    from bestocr import similarity
    spec = config.SIMILARITIES["minicpm-ocr-jev"]
    img = np.full((400, 600, 3), 255, np.uint8)
    cv2.putText(img, "testo", (20, 60), 0, 1, (0, 0, 0), 2)
    cell = {"text": "12", "rs": 1, "cs": 1, "head": False, "x": 0}
    blocks = [{"id": "a", "type": "formula", "text": "x^2", "bbox": [10, 20, 200, 80]}, {"id": "b", "type": "table", "text": "", "table": [[cell]], "bbox": [10, 20, 200, 80]}]
    places = {b["id"]: [0, 10, 300, 390] for b in blocks}
    assert similarity.judge(spec, img, img, blocks, places) == {"a": 0.123, "b": 0.123}
    assert [b["state"] for _, b in server.asked] == ["x^2", T.table_html([[cell]])] and server.asked[0][0] == "/v1/systemone"
    assert all(b["model"] == spec["ref"] and len(b["files"]) == 2 and b["questions"] == {"same": {"type": "noul"}} for _, b in server.asked)  # it accepts no instructions


def test_the_model_made_for_ocr_is_downloaded_from_the_interface(monkeypatch, client, server):
    ref = config.SIMILARITIES["minicpm-ocr-jev"]["ref"]
    shown = lambda: next(m for m in client.get("/api/config").json()["similarities"] if m["id"] == "minicpm-ocr-jev")

    def ended():
        for _ in range(100):
            if (m := shown())["pull"]["state"] != "running":
                return m
            seen.add(m["pull"]["percent"])
            time.sleep(0.02)

    seen = set()
    assert not shown()["ready"] and shown()["up"] and shown()["pull"] is None
    assert client.post("/api/similarities/minicpm-ocr-jev/pull").status_code == 200
    m = ended()
    assert m["ready"] and m["pull"]["state"] == "done" and 38 in seen and server.asked == [("/models", {"model": ref})]
    server.models.clear()
    server.stops = True
    client.post("/api/similarities/minicpm-ocr-jev/pull")
    assert ended()["pull"]["error"]["key"] == "pull_missing" and not shown()["ready"]
    server.refuses = True
    client.post("/api/similarities/minicpm-ocr-jev/pull")
    assert "resolves no file" in ended()["pull"]["error"]["args"]["detail"]
    monkeypatch.setitem(config.SIMILARITIES, "minicpm-ocr-jev", {**config.SIMILARITIES["minicpm-ocr-jev"], "url": "http://127.0.0.1:9"})
    assert not shown()["ready"] and not shown()["up"] and client.post("/api/similarities/minicpm-ocr-jev/pull").status_code == 503


def test_a_download_can_be_stopped(monkeypatch, client, server):
    from contextlib import contextmanager
    jev, dmr = config.SIMILARITIES["minicpm-ocr-jev"], next(iter(config.ocr_models("glm-ocr").values()))
    address, pull = "/api/similarities/minicpm-ocr-jev/pull", lambda: servers.pulls.get((jev["url"], jev["model"]))

    def until(test):
        for _ in range(150):
            if test():
                return True
            time.sleep(0.02)

    assert client.delete(address).status_code == 200 and not server.asked  # nothing to stop
    client.post(address)
    assert until(lambda: pull()["percent"] == 38)
    client.delete(address)
    assert until(lambda: pull() is None) and ("/models/unload", {"model": jev["ref"]}) in server.asked and not servers.ready(jev)  # no error to show

    @contextmanager
    def stream(*_, **__):  # Docker Model Runner goes on as long as someone listens
        def lines():
            for i in range(1000):
                time.sleep(0.01)
                yield json.dumps({"type": "progress", "total": 1000, "layer": {"id": "a", "current": i}})
            raise AssertionError("not stopped")
        yield types.SimpleNamespace(status_code=200, iter_lines=lines)

    monkeypatch.setattr(servers, "stream", stream)
    monkeypatch.setattr(servers, "look", lambda url: servers.Server("dmr", {}))
    servers.pull(dmr)
    assert until(lambda: servers.pulls[dmr["url"], dmr["model"]]["percent"] > 0)
    servers.stop(dmr)
    assert until(lambda: not servers.pulls)


def test_layout_models_are_downloaded_when_asked(monkeypatch, client, tmp_path):
    from contextlib import contextmanager
    data, going = b"a model" * 100, threading.Event()
    spec = {**config.LAYOUTS["pp-doclayoutv3"], "sha256": hashlib.sha256(data).hexdigest()}
    monkeypatch.setattr(config, "LAYOUTS", {spec["id"]: spec})
    monkeypatch.setattr(config, "DATA", tmp_path)

    @contextmanager
    def stream(*_, **__):
        def parts(size):
            yield data[:70]
            going.wait(5)
            yield data[70:]
        yield types.SimpleNamespace(raise_for_status=lambda: None, headers={"content-length": str(len(data))}, iter_bytes=parts)

    def until(test):
        for _ in range(150):
            if test(shown()):
                return True
            time.sleep(0.02)

    monkeypatch.setattr(layout.httpx, "stream", stream)
    shown, address = lambda: client.get("/api/config").json()["layouts"][0], "/api/layouts/pp-doclayoutv3/pull"
    m = shown()
    assert (m["name"], m["list"], m["size_gb"], m["up"], m["pulls"], m["ready"], m["pull"]) == ("PP-DocLayoutV3", "layouts", 0.131, True, True, False, None)
    client.post(address)
    assert until(lambda m: m["pull"]["percent"] == 10) and not shown()["ready"]
    client.delete(address)
    going.set()
    assert until(lambda m: m["pull"] is None) and not shown()["ready"]  # stopped, no error to show
    client.post(address)
    assert until(lambda m: m["ready"]) and layout._download(spec).read_bytes() == data
    layout._download(spec).unlink()
    monkeypatch.setitem(spec, "sha256", "another")
    client.post(address)
    assert until(lambda m: m["pull"]["state"] == "error") and not shown()["ready"]


@pytest.fixture
def structure(monkeypatch, tmp_path):
    """The service "structure" on a free port, with a program in place of the one that downloads its models. Yields its module and its address."""
    import importlib.util
    import uvicorn
    spec = importlib.util.spec_from_file_location("structure_server", Path(__file__).parents[1] / "structure" / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.look, module.find = servers.look, servers.find
    monkeypatch.setattr(module, "HOME", tmp_path)
    monkeypatch.setattr(module, "SIZES", {name: 1000 for name in module.SIZES})
    monkeypatch.setattr(module, "FETCH", """
import os, pathlib, sys, time
for name in sys.argv[1:]:
    new = pathlib.Path(os.environ["TMPDIR"], name)
    new.mkdir()
    (new / "half").write_bytes(b"0" * 500)
    while not pathlib.Path(os.environ["HOME_OF_MODELS"], "go").exists():
        time.sleep(0.01)
    if name == "UniMERNet":
        sys.exit("no network")
    (new / "rest").write_bytes(b"0" * 500)
    new.rename(pathlib.Path(os.environ["HOME_OF_MODELS"], "official_models", name))
""")
    monkeypatch.setenv("HOME_OF_MODELS", str(tmp_path))
    (tmp_path / "official_models").mkdir()
    service = uvicorn.Server(uvicorn.Config(module.app, port=0, log_level="warning"))
    threading.Thread(target=service.run, daemon=True).start()
    while not service.started:
        time.sleep(0.01)
    yield module, f"http://127.0.0.1:{service.servers[0].sockets[0].getsockname()[1]}"
    for p in module.downloads.values():
        p.kill()
    service.should_exit = service.force_exit = True


def test_the_models_of_structure_are_downloaded_when_asked(monkeypatch, client, structure, scanned, tmp_path):
    module, url = structure
    monkeypatch.setattr(servers, "look", module.look); monkeypatch.setattr(servers, "find", module.find)  # the real ones
    monkeypatch.setattr(config, "MODELS", config.ocr_models(f"{url}@pp-structurev3"))
    shown = lambda group="models", i=0: client.get("/api/config").json()[group][i]

    def until(test, *which):
        for _ in range(300):
            if test(shown(*which)):
                return True
            time.sleep(0.02)

    m, f = shown(), shown("formulas")
    assert (m["up"], m["pulls"], m["ready"], m["size_gb"]) == (True, True, False, 0.9) and (f["name"], f["up"], f["pulls"], f["ready"], f["size_gb"]) == ("PP-FormulaNet-S", True, True, False, 0.24)
    client.post("/api/models/pp-structurev3/pull"); client.post("/api/formulas/pp-formulanet-s/pull"); client.post("/api/formulas/unimernet/pull")
    parts = len(module.PARTS["PP-StructureV3"])
    assert until(lambda m: m["pull"]["percent"] == round(50 / parts)) and until(lambda m: m["pull"]["percent"] == 50, "formulas")
    client.delete("/api/formulas/pp-formulanet-s/pull")
    assert until(lambda m: m["pull"] is None, "formulas") and not shown("formulas")["ready"] and "PP-FormulaNet-S" not in os.listdir(module.HOME / "official_models")
    (tmp_path / "go").touch()
    assert until(lambda m: m["ready"]) and until(lambda m: (m["pull"] or {}).get("state") == "error", "formulas", 5) and not shown("formulas", 5)["ready"]
    _, doc, *_ = scanned
    r = client.post(f"/api/documents/{doc}/runs", json={"model": "pp-structurev3"})  # it lacks the model of the formulas
    assert r.status_code == 409 and r.json()["detail"]["args"]["model"] == "PP-FormulaNet-S"
    client.post("/api/formulas/pp-formulanet-s/pull")
    assert until(lambda m: m["ready"], "formulas")


def test_models_that_look_for_captions_and_check_the_words():
    assert list(config.deciders())[:2] == ["position", JEV] and config.DECIDER["ref"] == "position" and "url" not in config.DECIDER
    assert all(d["context"] and d["pixels"] for d in config.deciders().values()) and list(config.deciders("position,position")) == ["position"]
    assert "position" not in config.descriptors() and config.descriptors("position")["position"]["engine"] == "chat"  # only a job of the first list
    assert [(d["id"], d["ref"], d["name"]) for d in config.deciders("ai/qwen3-vl:2B-UD-Q4_K_XL, hf.co/a/B:Q4").values()] == [
        ("qwen3-vl-2b", "ai/qwen3-vl:2B-UD-Q4_K_XL", "Qwen3-VL 2B"), ("hf-co-a-b-q4", "hf.co/a/B:Q4", "a/B:Q4")]
    every = config.similarities()
    assert list(every) == ["image", "pp-ocrv6", "minicpm-ocr-jev", "jev-vision"] and config.SIMILARITY["id"] == "image" and every["jev-vision"]["ref"] == JEV
    some = list(config.similarities(" PP-OCRv6,hf.co/openbmb/MiniCPM-OCR-Jev-gguf:Q8_0 ,ai/qwen3-vl:2B-UD-Q4_K_XL,,pp-ocrv6").values())
    assert [m["engine"] for m in some] == ["ocr", "jev", "chat"] and some[1]["ref"] == "hf.co/openbmb/MiniCPM-OCR-Jev-gguf:Q8_0" and some[2]["name"] == "Qwen3-VL 2B"
    assert [m.get("same") for m in some] == [None, 0.8, 0.4] and some[2]["context"] and len({m["id"] for m in some}) == 3


def test_models_to_choose_from(monkeypatch, client):
    monkeypatch.setattr(servers, "look", lambda url: servers.Server("dmr", {JEV: None}) if url == config.DMR_URL else servers.Server("router", {}))
    c = client.get("/api/config").json()
    assert [(m["ref"], m["ready"]) for m in c["deciders"]] == [(ref, ref in ("position", JEV)) for ref in config.DECIDERS]
    assert [(m["id"], m["ready"]) for m in c["similarities"]] == [("image", True), ("pp-ocrv6", True), ("minicpm-ocr-jev", False), ("jev-vision", True)]


@pytest.fixture
def judges(monkeypatch):
    """Both kinds of decision models, with their opinions. Yields the questions, and the models taken off the memory."""
    seen = types.SimpleNamespace(asked=[], freed=[], ready=True)
    monkeypatch.setattr(llm, "choose", lambda spec, *a: seen.asked.append(spec["id"]) or {"A": 0.5, "B": 0.5})
    monkeypatch.setattr(servers, "ready", lambda spec: seen.ready or spec["id"] != "minicpm-ocr-jev")
    monkeypatch.setattr(llm, "judge", lambda spec, *a: seen.asked.append(spec["id"]) or 0.5)
    monkeypatch.setattr(servers, "_unload", lambda url, specs: seen.freed.append((url, [s["id"] for s in specs])))
    return seen


def test_the_model_that_checks_the_words_is_chosen(result, judges):
    r = result.read(similarity="jev-vision")
    run, page = r.see(), lambda run: run["pages"][0]["compare"]
    assert page(run)["judged"] == {"p1b3": 0.5} and page(run)["check"] == "jev-vision" and run["metrics"]["jev_sim"] == 1 and judges.asked == ["jev-vision"]
    run = r.check("minicpm-ocr-jev")
    assert page(run)["judged"] == {"p1b3": 0.5} and page(run)["check"] == "minicpm-ocr-jev" and run["metrics"]["jev_sim"] == 0  # it has another threshold
    assert run["options"]["similarity"] == "minicpm-ocr-jev" and not result.asked and judges.asked == ["jev-vision", "minicpm-ocr-jev"]
    assert judges.freed[-1] == ("http://jev:8002", ["minicpm-ocr-jev"])  # it leaves the memory at once
    run = r.check("jev-vision")
    assert run["metrics"]["jev_sim"] == 1 and len(judges.asked) == 2  # its opinions were kept
    run = r.check("pp-ocrv6")
    assert page(run)["text"] is not None and run["metrics"]["text_sim"] is not None and run["metrics"]["jev_sim"] is None and "judged" not in page(run)
    run = r.check("image")
    assert page(run)["text"] is None and run["metrics"]["text_sim"] is None and page(run)["check"] == "image"
    assert r.check(None)["options"]["similarity"] == "image" and result.read(similarity="no longer listed").see()["options"]["similarity"] == "image"


def test_a_check_that_could_not_be_done_can_be_asked_for_again(result, judges):
    judges.ready = False
    r = result.read(similarity="minicpm-ocr-jev")
    run = r.see()
    assert [w["key"] for w in run["warnings"]] == ["verify_not_judged"] and run["metrics"]["fidelity"] is not None and run["pages"][0]["compare"]["check"] is None
    assert [w["key"] for w in r.check("minicpm-ocr-jev")["warnings"]] == ["verify_not_judged"]  # only once
    judges.ready = True
    run = r.check("minicpm-ocr-jev")
    assert not run["warnings"] and run["pages"][0]["compare"]["check"] == "minicpm-ocr-jev" and judges.asked == ["minicpm-ocr-jev"]


def test_the_images_are_compared_even_if_the_model_fails(monkeypatch, result, judges):
    monkeypatch.setattr(llm, "judge", lambda *a: (_ for _ in ()).throw(servers.ModelError("no_probabilities")))
    run = result.read(similarity="minicpm-ocr-jev").see()
    c = run["pages"][0]["compare"]
    assert [w["key"] for w in run["warnings"]] == ["verify_judge_failed"] and c["fidelity"] is not None and c["check"] is None and "judged" not in c


@pytest.fixture
def captioned(monkeypatch, result):
    """A short text beside each picture. The first decision model takes the first one for a caption, the second model the other one."""
    monkeypatch.setattr(config, "DECIDERS", {k: m for k, m in config.DECIDERS.items() if k != "position"})
    monkeypatch.setattr(config, "DECIDER", config.DECIDERS[JEV])
    result.read = partial(result.read, decider=JEV)
    found = [("image", [100, 100, 400, 300]), ("text", [420, 180, 620, 220]), ("image", [100, 500, 400, 700]), ("text", [420, 580, 620, 620])]
    monkeypatch.setattr(boxes.layout, "detect", lambda *a: ([{"type": k, "raw": k, "bbox": b, "score": 0.9} for k, b in found], "PP-DocLayoutV4", None))
    img = np.full((1100, 800, 3), 255, np.uint8)
    for k, (x1, y1, x2, y2) in found:
        cv2.rectangle(img, (x1 + 5, y1 + 5), (x2 - 5, y2 - 5), (90, 120, 160), -1) if k == "image" else cv2.putText(img, "Una didascalia", (x1, y2 - 10), 0, 0.7, (0, 0, 0), 2)
    chat, result.sought = llm.chat, []
    monkeypatch.setattr(llm, "chat", lambda spec, *a, **k: chat(spec, *a, **k) if spec in config.DESCRIPTORS.values() else {**chat(spec, *a, **k), "text": "La sede vista da nord"})

    def find(spec, img, fig, blocks, page, taken=()):
        result.sought.append((spec["id"], fig["id"]))
        caption = {"jev-vision": ("p1b1", "p1b2"), "qwen3-vl-2b": ("p1b3", "p1b4")}[spec["id"]]
        return next((b for b in blocks if caption == (fig["id"], b["id"])), None), 0.9

    monkeypatch.setattr(engine.captions, "find", find)
    result.doc = result.client.post("/api/documents", files={"file": ("a.png", imaging.png(img))}).json()["id"]
    url = f"/api/documents/{result.doc}/layout"
    result.client.post(url, json={"dpi": 100})
    assert _finished(lambda: result.client.get(url).json())["status"] == "done"
    return result


def test_the_model_that_looks_for_captions_is_chosen(captioned):
    first, second = config.DECIDERS
    assert _texts(captioned.read(decider=second).see()) == ["Una sede.", ""] and captioned.sought == [("qwen3-vl-2b", "p1b1"), ("qwen3-vl-2b", "p1b3")]
    captioned.sought.clear()
    r = captioned.read(decider=first)
    assert _texts(r.see()) == ["", "Una sede."] and captioned.sought == [("jev-vision", "p1b1"), ("jev-vision", "p1b3")]
    captioned.sought.clear()
    assert _texts(r.option(True, decider=second)) == ["Una sede.", ""] and r.see()["options"]["decider"] == second
    assert _texts(r.option(True, decider=first)) == ["", "Una sede."] and not captioned.sought and not captioned.asked  # both had answered already


def test_captions_can_be_told_by_their_position_only(monkeypatch, captioned):
    monkeypatch.setattr(config, "DECIDERS", config.deciders())
    r = captioned.read(decider="position")
    assert _texts(r.see()) == ["Una sede."] * 2 and not captioned.sought and not r.see()["warnings"]  # neither text says that it is a caption
    assert _texts(r.option(True, decider=JEV)) == ["", "Una sede."] and captioned.sought
    captioned.sought.clear()
    assert _texts(r.option(True, decider="position")) == ["Una sede."] * 2 and not captioned.sought


def test_the_models_that_help_take_turns_in_the_memory(monkeypatch, captioned, judges):
    freed, first, second = [], *config.DECIDERS
    monkeypatch.setattr(servers, "_unload", lambda url, specs: url == config.DMR_URL and freed.append([s["model"] for s in specs]))
    r, reader = captioned.read(decider=first, similarity="pp-ocrv6"), config.MODELS["glm-ocr"]["ref"]
    all_ = {m["ref"] for group in (config.MODELS, config.DESCRIPTORS, config.DECIDERS) for m in group.values() if m.get("url") == config.DMR_URL}
    kept = lambda: [all_ - set(refs) for refs in freed]
    assert kept() == [{reader}, {reader, first}, {reader}]  # to read, to look for the captions, to describe: who describes has its own container
    freed.clear()
    r.check("jev-vision"); r.check("minicpm-ocr-jev")
    assert kept() == [{reader, first}, {reader}]  # the last one is on another server


def test_captions_are_looked_for_again_beside_the_result(captioned):
    first, second = config.DECIDERS
    r, other = captioned.read(), captioned.read(model="minicpm-ocr", comparison=True)
    assert _texts(r.see()) == _texts(other.see()) == ["", "Una sede."] and len(captioned.sought) == 2
    run = r.option(True, decider=second)
    assert _texts(run) == ["Una sede.", ""] and [b.get("caption") for b in run["pages"][0]["blocks"]] == [None, None, "p1b4", None]
    assert run["status"] == "done" and not run["undescribed"] and not run["warnings"] and len(captioned.sought) == 4 and len(captioned.asked) == 1  # only a picture is described
    assert _texts(other.see()) == ["Una sede.", ""] and other.see()["options"]["decider"] == second and len(captioned.sought) == 4
    r.option(False, decider=first)
    assert _texts(r.option(True)) == ["", "Una sede."] and len(captioned.sought) == 4
    assert _texts(captioned.read().see()) == ["", "Una sede."] and len(captioned.sought) == 4


def test_the_caption_model_can_change_during_the_work(monkeypatch, captioned):
    find, second = engine.captions.find, list(config.DECIDERS)[1]
    running = lambda: next(r for r in engine.RUNS.values() if r["status"] == "running")

    def during(spec, *a, **k):
        if not captioned.sought:
            assert captioned.client.put(f"/api/runs/{running()['id']}/descriptions", json={"descriptions": True, "decider": second}).status_code == 200
        return find(spec, *a, **k)

    monkeypatch.setattr(engine.captions, "find", during)
    run = captioned.read().see()
    assert run["status"] == "done" and _texts(run) == ["Una sede.", ""] and captioned.sought == [("jev-vision", "p1b1"), ("qwen3-vl-2b", "p1b1"), ("qwen3-vl-2b", "p1b3")]


def test_captions_need_their_model(monkeypatch, captioned):
    r, second = captioned.read(), list(config.DECIDERS)[1]
    monkeypatch.setattr(servers, "find", lambda spec, seen: None if spec["ref"] == second else spec["model"])
    no = r.option(True, decider=second)
    assert no.status_code == 409 and no.json()["detail"]["key"] == "model_missing" and r.see()["options"]["decider"] == config.DECIDER["ref"]
    assert r.option(False, decider=second)["status"] == "done"  # without descriptions it is not used


def test_captions_of_earlier_versions_are_kept(captioned):
    r = captioned.read()
    run = engine.RUNS[r.id]
    del run["options"]["decider"], run["options"]["similarity"]
    for b in run["pages"][0]["blocks"]:
        b.pop("caption_made", None)  # they did not tell which model had answered
    del run["pages"][0]["compare"]["check"]
    engine.save(run)
    engine.load_all()
    assert r.see()["options"]["similarity"] == r.see()["pages"][0]["compare"]["check"] == "image"  # not to be checked again
    captioned.sought.clear()
    assert _texts(r.option(False)) == ["", ""] and _texts(r.option(True)) == ["", "Una sede."] and not captioned.sought
    assert _texts(r.option(True, decider=list(config.DECIDERS)[1])) == ["Una sede.", ""] and _texts(r.option(True, decider=config.DECIDER["ref"])) == ["", "Una sede."]


def test_documented_variables():
    root = Path(__file__).parent.parent
    if not (root / "compose.yaml").exists():
        pytest.skip("only from the project folder")
    used = dict(re.findall(r"\$\{([A-Z_]+):-([^}]*)\}", (root / "compose.yaml").read_text("utf-8")))
    example = (root / ".env.example").read_text("utf-8")
    active = dict(re.findall(r"^([A-Z_]+)=(.*)$", example, re.M))
    assert set(used) == set(active) and not any(v.startswith("BESTOCR") for v in used)
    assert not re.search(r"^#\s*[A-Z_]+=", example, re.M)  # it can be copied as it is
    assert not any(v.endswith("_URL") for v in used)  # the server of a model is written in its list
    lists = {"LAYOUT_MODELS": config.layouts, "FORMULA_MODELS": config.formulas, "OCR_MODELS": config.ocr_models, "DESCRIPTION_MODELS": config.descriptors,
             "DECISION_MODELS": config.deciders, "SIMILARITY_MODELS": config.similarities}
    assert {k: v for k, v in active.items() if k not in lists} == {k: v for k, v in used.items() if k not in lists}  # copying it changes nothing
    for name, read in lists.items():
        assert list(read(active[name]).items()) == list(read().items()) and not used[name]  # all the models, in the same order as the interface
        # Those that have their own container show how a server is written.
        assert set(re.findall(r"http://[a-z-]+:\d+@[\w-]+", active[name])) == {f"{m['url']}@{m['id']}" for m in read().values() if "engine" in m and m.get("url", config.DMR_URL) != config.DMR_URL}


def test_every_message_has_a_text():
    root = Path(__file__).parent.parent / "app"
    catalog = json.loads((root / "static/locales/it.json").read_text("utf-8"))
    code = "".join(f.read_text("utf-8") for f in (root / "bestocr").glob("*.py"))
    used = set(re.findall(r'(?:msg|Error|Unreachable)\("(\w+)"', code)) | set(re.findall(r'fail\(\d+, "(\w+)"', code))
    assert used and used <= set(catalog["messages"])
    shown = set(re.findall(r'data-i18n(?:-title)?="(\w+)"', (root / "static/index.html").read_text("utf-8")))
    for f in (root / "static/js").glob("*.js"):
        for call in re.findall(r"\bt\(((?:[^(){}]|\((?:[^()]|\([^()]*\))*\))+)", f.read_text("utf-8")):  # the first argument, which may be a choice between two keys
            shown |= set(re.findall(r'"(\w+)"', re.sub(r'(?:===|!==|\()\s*"\w+"', "", call)))
    assert len(shown) > 150 and shown <= set(catalog["ui"]), shown - set(catalog["ui"])
    assert set(catalog["types"]) == set(engine.config.TYPES) and set(catalog["groups"]) == set(engine.config.GROUPS) and set(catalog["languages"]) == set(engine.config.LANGUAGES)
    assert set(catalog["sheets"]) == set(engine.config.SHEETS)


# ---- Formatting: bold, italic, alignment and lists ----

def _sheet(rows, serif, size=11, dpi=150, worn=False, uneven=0, justified=False, beyond=0, picture=None):
    """Page set in type, and its lines as the classic OCR gives them. Row: (x or "c"/"r", [(text, style)], mark, new block, size).

    worn: as scanned from a photocopy, with thick and blurred strokes and only four shades of grey. uneven: how much the strokes of a worn
    page change from an area to another, some letters wide. justified: every row that goes on in the next one reaches the right side.
    beyond: how much something else sticks out of the text, on the right. picture: its box, that rows beside it do not cross."""
    from PIL import Image, ImageDraw
    finer = 3 if worn and dpi < 300 else 1  # the shades are those of the scan, before the page is reduced
    dpi *= finer
    W, margin, y = round(8.27 * dpi), round(dpi * 2 / 3), 100
    im, blocks = Image.new("L", (W, round(11.69 * dpi)), 255), []
    draw = ImageDraw.Draw(im)
    for n, (x, parts, mark, new, *own) in enumerate(rows):
        px = round((own or [size])[0] * dpi / 72)
        font = lambda s: recon.font(serif, "b" in s, px, "i" in s)
        width = sum(font(s).getlength(t) for t, s in parts)
        x = {"c": (W - width) / 2, "r": W - margin - width}.get(x) or x * dpi / 150
        start, gap = x, 0
        if justified and n + 1 < len(rows) and not rows[n + 1][3]:
            side = picture[0] * dpi / 150 - 20 if picture and y < picture[3] * dpi / 150 else W - margin
            gap = (side - x - width) / sum(t.count(" ") for t, _ in parts)
        if mark == "square":
            draw.rectangle((x - 22, y + 10, x - 16, y + 16), 0)
        elif mark.endswith(")"):  # a number set apart, that nothing has read
            draw.text((x - px * 1.8, y), mark, 0, font(""))
        elif mark:
            draw.ellipse((x - 22, y + 9, x - 15, y + 16), 0 if mark == "disc" else 255, 0)
        for t, s in parts:
            for piece in re.findall(r"\S+ *| +", t) if gap else [t]:
                draw.text((x, y), piece, 0, font(s))
                x += (font(s).getlength(piece) + gap * piece.count(" ")) if gap else 0
            if "u" in s:
                base = y + font(s).getmetrics()[0] + round(0.1 * px)
                draw.rectangle((x, base, x + font(s).getlength(t), base + max(1, round(0.05 * px)) - 1), 0)
            x += 0 if gap else font(s).getlength(t)
        line = {"text": "".join(t for t, _ in parts), "bbox": [start - 2, y - 1, x + 2, y + px + 5], "score": 0.99}
        if new:
            blocks.append(B(f"p1b{len(blocks) + 1}", "text", line["bbox"][:], line["text"], lines=[line]))
            if mark.endswith(")"):  # the box has it
                blocks[-1]["bbox"][0] = start - px * 1.8 - 2
        else:
            b = blocks[-1]
            b["lines"].append(line)
            b["text"] += " " + line["text"]
            b["bbox"] = [min(b["bbox"][0], line["bbox"][0]), b["bbox"][1], max(b["bbox"][2], line["bbox"][2]), line["bbox"][3]]
        y += round(px * 1.4) + (14 if new else 0)
    img, rng = np.asarray(im), np.random.default_rng(1)
    if worn:
        wear = 1.8
        if uneven:
            areas = cv2.GaussianBlur(rng.normal(size=[round(v / size / dpi * 72) + 4 for v in img.shape]).astype("float32"), (0, 0), 1.5)
            wear = wear * np.exp(uneven * cv2.resize(areas / areas.std(), img.shape[::-1], interpolation=cv2.INTER_CUBIC))
        img = 255 * (cv2.GaussianBlur(img, (0, 0), 0.12 * dpi / 25.4).astype("float32") / 255) ** wear
        img = (np.round(np.clip(img * 0.86 + rng.normal(22, 9, img.shape), 0, 255) / 85) * 85).astype("uint8")
        W, dpi, margin = W // finer, dpi // finer, margin // finer
        img = cv2.resize(img, (W, im.height // finer), interpolation=cv2.INTER_AREA)
        for box in [b for b in blocks] + [l for b in blocks for l in b["lines"]]:
            box["bbox"] = [v / finer for v in box["bbox"]]
    else:
        img = np.clip(cv2.GaussianBlur(img, (3, 3), 0.7) * 0.95 + rng.normal(4, 3, img.shape), 0, 255).astype("uint8")
    page = {"n": 1, "w": W, "h": len(img), "dpi": dpi, "blocks": blocks + ([B("p1b99", "image", list(picture))] if picture else [])}
    img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    formatting.format_page(img, page, serif, {b["id"]: (margin, W - margin + beyond) for b in blocks})
    return img, page


TEXT = [
    (100, [("I volumi con il bollino rosso sono ", ""), ("esclusi dal prestito", "b"), (" e si leggono solo in sala, vicino alla ", ""), ("porta centrale", "i")], "", True),
    (100, [("oppure in giardino, con una ", ""), ("richiesta scritta", "bi"), (" al direttore.", "")], "", False),
    ("c", [("Il silenzio nelle sale di lettura", "")], "", True),
    ("c", [("è un segno di ", ""), ("rispetto", "b"), (" verso gli altri lettori", "")], "", False),
    ("r", [("Il direttore", "")], "", True),
    ("r", [("Paolo Ferri Bianchi", "i")], "", False),
]
LIST = [
    (150, [("Prestito di libri e riviste", "")], "disc", True),
    (200, [("Narrativa", "b"), (" per adulti", "")], "ring", False),
    (200, [("Libri per ragazzi, divisi per fascia di età e disposti negli scaffali bassi vicino alla sala grande", "")], "ring", True),
    (200, [("indipendentemente dall'aiuto dei genitori possano sceglierli da soli", "")], "", False),
    (250, [("da tre a sei anni", "")], "square", True),
    (250, [("da sette a dieci anni", "")], "square", True),
    (150, [("Sala studio con quaranta posti", "")], "disc", True),
    (130, [("1. Cercare il titolo", "")], "", True),
    (130, [("2. Compilare il modulo", "")], "", False),
    (180, [("a) nome e cognome", "")], "", False),
    (180, [("b) numero della tessera", "")], "", False),
    (130, [("3. Consegnare il modulo", "")], "", False),
]


@pytest.mark.parametrize("serif", [True, False])
def test_bold_italic_and_alignment(serif):
    _, page = _sheet(TEXT, serif)
    text, center, right = (b["paras"] for b in page["blocks"])
    assert len(text) == 1 and text[0]["align"] == "left"
    styled = {t.strip(): s for t, s in text[0]["runs"] if s}
    assert styled == {"esclusi dal prestito": "b", "porta centrale": "i", "richiesta scritta": "bi"}
    assert [q["align"] for q in center] == ["center"] * 2 and center[1]["runs"][1] == ["rispetto", "b"]
    assert [q["align"] for q in right] == ["right"] * 2 and right[1]["runs"] == [["Paolo Ferri Bianchi", "i"]]


def _notice(serif):
    """Paragraphs of 2, 3, 5 and 2 rows, the second and the third with a number, and a title in the middle."""
    words = ("la persona interessata può chiedere copia dei documenti depositati presso la segreteria nelle ore di apertura, con un appuntamento preso "
             "per tempo, e farsi assistere da un consulente di fiducia che nomina per iscritto prima della visita ").split() * 6
    rows = []
    for many, first in ((2, ""), (3, "1) "), (5, "2) "), (2, "")):
        for i in range(many):
            line = first if i == 0 else ""
            while recon.text_width(line + words[0], 11, serif) < (230 if i == many - 1 else 480):
                line += words.pop(0) + " "
            rows.append((100, [(line.strip(), "")], "", i == 0))
    return rows[:5] + [("c", [("Il responsabile informa", "")], "", True)] + rows[5:]


@pytest.mark.parametrize("beyond", [0, 12, 60])
@pytest.mark.parametrize("serif", [True, False])
def test_justified_text(serif, beyond):
    """Whatever the number of rows, with a number or without, and when a wider box or a stamp sticks out on the right."""
    for justified in (True, False):
        _, page = _sheet(_notice(serif), serif, justified=justified, beyond=beyond, worn=True)
        usual = "justify" if justified else "left"
        assert [[q["align"] for q in b["paras"]] for b in page["blocks"]] == [[usual], [usual], ["center"], [usual], [usual]]


@pytest.mark.parametrize("justified", [True, False])
def test_text_around_a_picture_is_one_paragraph(justified):
    words, rows = [w for r in _notice(True) for w in r[1][0][0].split() if ")" not in w] * 2, []
    for i in range(9):
        line = ""
        while recon.text_width(line + words[0], 11, True) < (250 if i < 5 else 480 if i < 8 else 200):
            line += words.pop(0) + " "
        rows.append((100, [(line.strip(), "")], "", i == 0))
    _, page = _sheet(rows, True, justified=justified, picture=(660, 20, 1140, 172), worn=True)
    assert [q["align"] for q in page["blocks"][0]["paras"]] == ["justify" if justified else "left"]


def test_a_sentence_that_goes_on_is_not_a_new_paragraph():
    """In a box narrower than the others, and with a number at the start of a row."""
    wide = _notice(True)[2:5]
    narrow = [(100, [("La domanda va consegnata alla segreteria entro", "")], "", True), (100, [("la fine del mese, con gli allegati.", "")], "", False)]
    broken = [*wide[:1], (100, [("prima della visita, con la domanda e gli allegati,", "")], "", False), (100, [("assistita da:", "")], "", False)]
    number = [(100, [("Le spese restano a carico di chi presenta la domanda, come è già stabilito dalle norme dell'art. 12, co. 2, n.", "")], "", True),
              (100, [("1) del regolamento comunale, e vanno pagate prima della visita.", "")], "", False)]
    _, page = _sheet(wide + narrow + number + broken, True, worn=True)
    assert [[q["marker"] for q in b["paras"]] for b in page["blocks"]] == [[None]] * 3 + [[None, None]]  # the last box is as wide as the others


def test_justified_text_of_a_bent_sheet():
    """The right side moves by one letter from the first row to the last."""
    rows = [{"x1": 100, "x2": 1100 + 25 * i / 11, "y1": 40 * i, "beside": None, "words": [{"x1": 100, "x2": 300}, {"x1": 310, "x2": 1100}]} for i in range(12)]
    p = {"rows": rows + [{**rows[0], "x2": 500, "y1": 480}], "align": "left", "limit": 1130, "em": 22, "space": 0.25}
    formatting._justify([p])
    assert p["align"] == "justify"


@pytest.mark.parametrize("serif", [True, False])
def test_nested_lists(serif, tmp_path):
    from docx import Document
    img, page = _sheet(LIST, serif)
    items = [q for b in page["blocks"] for q in b["paras"]]
    assert [(q["marker"], q["level"]) for q in items] == [("•", 0), ("◦", 1), ("◦", 1), ("▪", 2), ("▪", 2), ("•", 0),
                                                          ("1.", 0), ("2.", 0), ("a)", 1), ("b)", 1), ("3.", 0)]
    assert items[1]["runs"][0] == ["Narrativa", "b"] and items[2]["runs"][0][0].endswith("da soli")
    cv2.imwrite(str(tmp_path / "page-1.png"), img)
    run = {"pages": [page]}
    md = render.markdown(run)
    assert "- Prestito di libri e riviste\n    - **Narrativa** per adulti\n    - Libri" in md
    assert "\n        - da tre a sei anni\n" in md and "\n2. Compilare il modulo\n    - a) nome e cognome\n" in md
    assert '<span class="marker"' in render.page_html(page, "") and "<b>Narrativa</b>" in render.page_html(page, "")
    d = Document(io.BytesIO(export.docx(run, tmp_path)))
    native = [(p.text, p._p.pPr.numPr.ilvl.val, p._p.pPr.numPr.numId.val) for p in d.paragraphs if p._p.pPr is not None and p._p.pPr.numPr is not None]
    assert len(native) == 11 and native[6][0] == "Cercare il titolo" and native[6][2] == native[7][2] == native[10][2]  # one numbered list
    assert len({n for _, _, n in native}) == 5 and any(r.bold and r.text == "Narrativa" for p in d.paragraphs for r in p.runs)


@pytest.mark.parametrize("serif", [True, False])
def test_regular_words_stay_regular_at_low_resolution(serif):
    """Strokes are one pixel wide at 100 DPI, whether regular or bold: the amount of ink tells them apart."""
    _, page = _sheet(TEXT, serif, dpi=100)
    runs = [r for b in page["blocks"] for q in b["paras"] for r in q["runs"]]
    assert [t.strip() for t, s in runs if "b" in s] == ["esclusi dal prestito", "richiesta scritta", "rispetto"]


def _styles(page):
    """{style: words that have it}"""
    out = {}
    for b in page["blocks"]:
        for q in b["paras"]:
            for t, s in q["runs"]:
                out.setdefault(s, []).extend(t.split())
    return out


NOTICE = [
    ("c", [("Ufficio del Registro", "b")], "", True, 20),
    ("c", [("presso la Prefettura di Roccaverde", "b")], "", False, 13),
    ("c", [("AVVISO AL RICHIEDENTE DELLA CHIUSURA DELLE VERIFICHE", "b")], "", True),
    ("c", [("INFORMAZIONE DI RITO E SUL DIRITTO DI REPLICA", "b")], "", False),
    (100, [("Il Responsabile del Servizio,", "b")], "", True),
    (100, [("Visti gli atti della pratica in epigrafe, nei confronti di:", "")], "", True),
    (100, [("-BRUNELLI Tazio Ovidio, nato a Montefosco il 14.02.1971, domicilio eletto presso", "b")], "", True),
    (100, [("lo studio del consulente d'ufficio Irma Valloni del Foro di Roccaverde,", "b")], "", False),
    (100, [("assistito da:", "")], "", False),
    (100, [("1) della violazione di cui agli artt. 118, 324 perché, in accordo tra loro e previa", "b")], "", True),
    (100, [("intesa, in modo coordinato e con ripartizione dei compiti, si impossessavano,", "b")], "", False),
    (100, [("al fine di trarne vantaggio, di beni che si trovavano nella predetta struttura.", "b")], "", False),
    ("c", [("AVVISA", "b")], "", True),
]
PLAIN = [
    (100, [("che è obbligato a retribuire il consulente che le viene nominato, ad eccezione dei", "")], "", True),
    (100, [("casi in cui le condizioni lo consentono, salvo i casi previsti dall'art. 407 c. 2 lett. a,", "")], "", False),
    (100, [("e che in caso di insolvenza si procederà per il recupero delle spese; la nomina è", "")], "", False),
    (100, [("fatta con dichiarazione resa di persona o per mezzo di posta, e ha effetto da quel", "")], "", False),
    (100, [("giorno. ", ""), ("Che il presente avviso vale anche quale informazione di rito", "bu"), (" ai sensi", "")], "", False),
    (100, [("degli artt. 552 e 601, ed è previa registrazione al ", ""), ("sistema di prenotazione", "u"), (" della", "")], "", False),
    (100, [("sede; il termine è ", ""), ("perentorio", "b"), (" e decorre ", ""), ("ipso iure", "i"), (" da oggi.", "")], "", False),
    ("c", [("INVITA", "b")], "", True),
]


@pytest.mark.parametrize("dpi", [150, 400])
@pytest.mark.parametrize("worn", [False, True])
def test_a_page_mostly_in_bold(worn, dpi):
    """The usual weight of the page is the bold one: it must not be taken for the regular one."""
    _, page = _sheet(NOTICE, True, dpi=dpi, worn=worn)
    assert _styles(page) == {"": "Visti gli atti della pratica in epigrafe, nei confronti di: assistito da:".split(),
                             "b": [w for r in NOTICE for t, s in r[1] if s for w in t.split()]}


@pytest.mark.parametrize("dpi", [150, 400])
@pytest.mark.parametrize("worn", [False, True])
def test_short_words_do_not_change_style_on_their_own(worn, dpi):
    _, page = _sheet(PLAIN, True, dpi=dpi, worn=worn)
    want = {}
    for r in PLAIN:
        for t, s in r[1]:
            want.setdefault(s, []).extend(t.split())
    assert _styles(page) == want


PLAIN_LONG = [("c", [(t, "b")], "", True) if t.isupper() else (100, [(t, "")], "", i % 4 == 1) for i, t in enumerate([
    "INVITA",
    "che la persona interessata ha facoltà di presentare memorie entro il termine di venti", "giorni dalla notifica del presente avviso e di chiedere copia dei documenti depositati",
    "presso la segreteria nelle ore di apertura, previo appuntamento;", "AVVISA", "che qualora non comprenda la lingua italiana ha diritto alla traduzione degli atti, salvo i",
    "casi previsti, e che nel corso delle verifiche può farsi assistere da un consulente di", "fiducia, la cui nomina deve essere comunicata per iscritto;", "INFORMA",
    "che in caso di mancata comparizione si procede ugualmente nei confronti del richiedente, il", "quale è obbligato a sostenere le spese, eccetto quelle condizioni economiche che",
    "consentono la riduzione degli importi dovuti secondo le tabelle in vigore;"] * 3)]


@pytest.mark.parametrize("dpi", [150, 400])
@pytest.mark.parametrize("rows, known", [(PLAIN_LONG, True), (NOTICE, True), (PLAIN_LONG, False)])
def test_darker_areas_of_a_photocopy_are_not_bold(monkeypatch, rows, known, dpi):
    """known: whether the font of the page is one of ours, so that the widths of the words tell something."""
    if not known:
        monkeypatch.setattr(formatting, "_bold_rows", lambda rows, serif: [r.update(wider=0) for r in rows] and None)
    _, page = _sheet(rows, True, dpi=dpi, worn=True, uneven=0.3)
    letters = lambda runs: [(c, "b" in s) for t, s in runs for c in t if c.isalpha()]
    want, got = letters([x for r in rows for x in r[1]]), letters([x for b in page["blocks"] for q in b["paras"] for x in q["runs"]])
    assert len(got) == len(want) and sum(a != b for a, b in zip(got, want)) <= 0.05 * len(want)


@pytest.mark.parametrize("dpi", [150, 400])
def test_rows_of_different_size_in_one_box(dpi, tmp_path):
    from docx import Document
    img, page = _sheet(NOTICE, True, dpi=dpi)
    title = page["blocks"][0]
    assert [q.get("size") or title["style"]["size"] for q in title["paras"]] == [pytest.approx(20, abs=0.5), pytest.approx(13, abs=0.5)]
    assert all(abs(b["style"]["size"] - 11) <= 0.5 and not any(q.get("size") for q in b["paras"]) for b in page["blocks"][1:])
    cv2.imwrite(str(tmp_path / "page-1.png"), img)
    assert re.search(r"font-size:1\.5\d?em[^>]*>(<b>)?Ufficio", render.page_html(page, ""))
    sizes = {p.text: p.runs[0].font.size.pt for p in Document(io.BytesIO(export.docx({"pages": [page]}, tmp_path))).paragraphs if p.runs}
    assert sizes["Ufficio del Registro"] == pytest.approx(20, abs=0.5) and sizes["presso la Prefettura di Roccaverde"] == pytest.approx(13, abs=0.5)


def test_underlined_words(tmp_path):
    from docx import Document
    img, page = _sheet(PLAIN, True)
    cv2.imwrite(str(tmp_path / "page-1.png"), img)
    assert "<u>sistema di prenotazione</u>" in render.page_html(page, "") and "<u>sistema di prenotazione</u>" in render.markdown({"pages": [page]})
    d = Document(io.BytesIO(export.docx({"pages": [page]}, tmp_path)))
    under = [r for p in d.paragraphs for r in p.runs if r.underline]
    assert " ".join(r.text.strip() for r in under) == "Che il presente avviso vale anche quale informazione di rito sistema di prenotazione"
    assert [bool(r.bold) for r in under] == [True, False]


def test_the_edge_of_a_frame_is_not_an_underline():
    from PIL import Image
    img, page = _sheet([(200, [("Totale da pagare entro il mese", "")], "", True)], True)
    y = int(page["blocks"][0]["bbox"][3]) - 4
    img = img.copy()
    img[y:y + 2, 120:900] = 0
    formatting.format_page(img, page, True, {"p1b1": (100, 1140)})
    assert _styles(page) == {"": "Totale da pagare entro il mese".split()}


def test_the_foot_of_a_number_is_not_a_bullet():
    """The rows are close and the number stands apart: its parenthesis goes down into the next row."""
    img, page = _sheet([(150, [("che ha facoltà di farsi assistere da un consulente di fiducia e di presentare memorie, e di", "")], "", True), (150, [("chiedere nuove verifiche entro il termine;", "")], "", False)], True)
    b, second = page["blocks"][0], page["blocks"][0]["lines"][1]["bbox"]
    img = img.copy()
    top = int(second[1])
    img[top - 6:top + 3, 104:108] = 0
    b["text"] = b["lines"][0]["text"] + " " + b["lines"][1]["text"]
    formatting.format_page(img, page, True, {"p1b1": (100, b["bbox"][2] + 5)})
    assert [q["marker"] for q in b["paras"]] == [None]


@pytest.mark.parametrize("dpi", [150, 400])
def test_the_number_of_an_item_that_was_not_read(dpi):
    """The model can leave out the number of an item: its ink is read again on its own, and goes back to its place."""
    text = ["che è obbligato a retribuire il consulente nominato dalla sede;", "che ha diritto di chiedere copia del registro delle notizie;",
            "che ha facoltà di farsi assistere da un esperto di fiducia;"]
    _, page = _sheet([(150, [(t, "")], f"{i})", True) for i, t in enumerate(text, 4)] + [(150, [("che non ha un numero, ma solo un rientro;", "")], "", True)], True, dpi=dpi)
    paras = [q for b in page["blocks"] for q in b["paras"]]
    assert [q["marker"] for q in paras] == ["4)", "5)", "6)", None]
    assert [q["runs"] for q in paras[:3]] == [[[t, ""]] for t in text] and page["blocks"][0]["text"] == "4) " + text[0]


def test_letters_joined_by_blur_do_not_look_larger():
    """In a blurred scan whole words are one piece of ink, as high as their highest letter: the font is not larger for this."""
    text = "della violazione di cui agli articoli perché in accordo tra loro e previa intesa si"
    rows = [(100, [(text, "b")], "", i == 0) for i in range(7)]
    clean, page = _sheet(rows, True)
    blurred = cv2.GaussianBlur(clean, (0, 0), 1.8).astype("float32")
    pieces, share = missing.find(compare.verify.ink(255 - np.clip((255 - blurred) * 2.2, 0, 255).astype("uint8")), compare.verify.ink(clean), page["blocks"],
                                 {b["id"]: b["bbox"] for b in page["blocks"]}, 150)
    assert pieces == [] and share == 1


def test_an_indented_paragraph_is_not_centred():
    img, page = _sheet([(170, [("depositarsi presso la segreteria di cui sopra) per rilasciare dichiarazioni o per chiedere", "")], "", True),
                        (170, [("copia degli atti presso la segreteria di cui sopra;", "")], "", False)], True)
    formatting.format_page(img, page, True, {"p1b1": (100, page["blocks"][0]["bbox"][2] + 30)})  # as far from the right edge as from the left one
    assert [q["align"] for q in page["blocks"][0]["paras"]] == ["left"] and page["blocks"][0]["paras"][0]["x"] == pytest.approx(170, abs=5)


def test_every_way_to_write_a_bullet():
    assert all(c in formatting.GLYPHS and compare.BULLETS.match(c) for c in "•◦∘⚬∙▪·●○")


def test_long_and_short_lines_stay_apart():
    rows = [(100, [(t, "")], "", i == 0) for i, t in enumerate(
        ("Biblioteca comunale", "Via dei Tigli 14", "Aperta anche la prima domenica di ogni mese, escluso agosto", "Tel. 02 5550134"))]
    _, page = _sheet(rows, True)
    assert page["blocks"][0]["text"].split("\n") == [t for _, [(t, _)], _, _ in rows]


def test_overlapping_boxes_are_not_read_twice():
    line = lambda y: {"text": "x", "bbox": [100, y, 500, y + 25], "score": 1}
    a, b = B("a", "text", [100, 100, 500, 150], lines=[line(100)]), B("b", "text", [100, 130, 500, 160], lines=[line(131)])
    assert recon.text_area(a, [a, b])[3] <= 131 and recon.text_area(b, [a, b])[1] >= 125


def test_text_that_does_not_match_the_lines_keeps_its_own_breaks():
    b = B("a", "text", [100, 100, 500, 150], "prima riga **forte**\nseconda", style={"size": 10, "align": "center"})
    assert [(q["align"], q["runs"]) for q in formatting.paragraphs(b)] == [("center", [["prima riga ", ""], ["forte", "b"]]), ("center", [["seconda", ""]])]
    assert formatting.rows_of(["tutto", "diverso"], ["1234 5678 90"]) is None


def test_letters_and_roman_numbers():
    p = formatting._parse
    assert p("i.", None)[0] == "lowerRoman" and p("c.", {"format": "lowerLetter", "value": 2})[:1] == ("lowerLetter",)
    assert p("i)", {"format": "lowerLetter", "value": 8}) == ("lowerLetter", "%)", 9) and p("iv.", None)[2] == 4 and p("1.2", None)[0] == "bullet"
