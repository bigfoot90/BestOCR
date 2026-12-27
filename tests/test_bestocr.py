"""Tests without models: conversions, reconstruction, exports and API. Run: pytest tests

Italian and Polish strings are sample documents, not messages."""
import io
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest

os.environ["DATA"] = tempfile.mkdtemp()
os.environ["DMR_URL"] = "http://127.0.0.1:9"
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))
from bestocr import compare, dmr, engine, export, formatting, imaging, recon, render, textfmt as T  # noqa: E402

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
    assert dmr.looping("inizio " + "abc " * 100)
    assert not dmr.looping(" ".join(str(i) for i in range(300)))


def test_f1():
    assert T.word_f1("a b c", "a b c") == 1
    assert T.word_f1("a b", "c d") == 0
    assert T.word_f1("", "c") is None


def test_model_names():
    assert dmr._norm("huggingface.co/PaddlePaddle/X-GGUF:latest") == dmr._norm("hf.co/PaddlePaddle/X-GGUF")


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
    assert export.office(export.docx(*run), fmt).startswith(magic)


def test_html_and_markdown(run):
    h = render.page_html(run[0]["pages"][0], "/x/")
    assert "Titolo &lt;b&gt;&amp;" in h and "<i>figura" not in h
    assert h.count("data-y=") == len(run[0]["pages"][0]["blocks"]) == h.count("data-h=")
    z = zipfile.ZipFile(io.BytesIO(export.markdown_zip(*run)))
    assert "images/p1b7.png" in z.namelist() and "\n> Una <i>figura</i>.\n" in z.read("document.md").decode()


def test_deskew():
    img, dpi, native = imaging.load_page(SAMPLE / "report.png", 0, 200)
    assert abs(imaging.skew_angle(img) + 0.7) < 0.15 and native == "" and round(dpi) == 200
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


@pytest.fixture
def client():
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
    assert client.post(f"/api/documents/{d['id']}/runs", json={"model": "glm-ocr"}).status_code == 503
    assert client.post(f"/api/documents/{d['id']}/runs", json={"model": "glm-ocr", "dpi": 9000}).status_code == 422
    assert client.delete(f"/api/documents/{d['id']}", headers={"origin": "http://hostile.example"}).status_code == 403
    assert client.delete(f"/api/documents/{d['id']}").status_code == 200
    assert not engine.doc_dir(d["id"]).exists()
    assert len(client.get("/api/config").json()["models"]) == 5


def test_restart_marks_interrupted_runs(client):
    d = engine.config.DATA / "doc1"
    (d / "runs/r1").mkdir(parents=True)
    (d / "doc.json").write_text(json.dumps({"id": "doc1", "created": 0}))
    (d / "runs/r1/run.json").write_text(json.dumps({"id": "r1", "doc": "doc1", "status": "running"}))
    engine.load_all()
    assert engine.RUNS["r1"]["status"] == "error" and engine.RUNS["r1"]["error"] == {"key": "interrupted"}


def test_formula_and_columns_in_pdf(run):
    """The formula must appear in the PDF: without LibreOffice Math it silently disappears."""
    import pypdfium2 as pdfium
    r, d = run
    r["pages"][0]["blocks"] = [B("p1b1", "text", [100, 100, 480, 160], "primo lato"), B("p1b2", "image", [100, 170, 480, 300], description="Descritta."),
                               B("p1b3", "text", [520, 100, 900, 160], "secondo lato"), B("p1b4", "formula", [100, 500, 900, 560], "Q+W=Z")]
    r["pages"] = r["pages"][:1]
    pdf = pdfium.PdfDocument(export.office(export.docx(r, d), "pdf"))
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


def test_comparison_with_original(tmp_path, monkeypatch):
    monkeypatch.setattr(compare.config, "SIMILARITY", "ocr")
    ok = compare.compare_page(_page(tmp_path, "125"), tmp_path)
    assert ok["text"] == 1 and ok["diffs"] == [] and ok["layout"] > 0.8  # descriptions do not count
    assert (tmp_path / "compare-1-overlay.jpg").exists()
    ko = compare.compare_page(_page(tmp_path, "725"), tmp_path, ("image",))
    assert ko["text"] < 1 and [(d["orig"], d["res"]) for d in ko["diffs"]] == [("125", "725")]
    assert compare.compare_page(_page(tmp_path, "125"), tmp_path, ("image", "text")) is None


def test_missing_pieces_are_found_without_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(compare.config, "SIMILARITY", "image")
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
    from bestocr import missing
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
    monkeypatch.setattr(dmr.time, "sleep", lambda s: None)
    monkeypatch.setattr(dmr.httpx, "post", lambda u, json, **k: sent.append(json) or httpx.Response(codes[len(sent) - 1]))
    spec = engine.config.MODELS["paddleocr-vl"]
    note = dmr.configure(spec, tries=2)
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
    monkeypatch.setattr(dmr, "choose", lambda spec, img, system, prompt, letters: sent.append((prompt, letters)) or {"A": 0.2, "B": 0.7, "C": 0.1})
    img = np.full((1400, 1000, 3), 255, np.uint8)
    cap, p = captions.find({}, img, f, bl, page)
    assert cap["id"] == "s" and p == 0.7 and sent[0][1] == "ABC" and "to the left" in sent[0][0]
    assert (img == 255).all()  # boxes are drawn on a copy
    monkeypatch.setattr(dmr, "choose", lambda *a: {"C": 1.0})
    assert captions.find({}, img, f, bl, page) == (None, 1.0)


def test_letter_probabilities(monkeypatch):
    import httpx
    top = lambda *t: {"top_logprobs": [{"token": k, "logprob": np.log(v)} for k, v in t]}
    body = {"choices": [{"logprobs": {"content": [top(("\n", 0.9)), top(("A", 0.3), (" A", 0.3), ("B", 0.2), ("Z", 0.1))]}}]}
    monkeypatch.setattr(dmr.httpx, "post", lambda u, **k: httpx.Response(200, json=body))
    spec = engine.config.DECIDER
    p = dmr.choose(spec, np.zeros((400, 400, 3), np.uint8), "s", "q", "AB")
    assert round(p["A"], 2) == 0.75 and set(p) == {"A", "B"}
    monkeypatch.setattr(dmr.httpx, "post", lambda u, **k: httpx.Response(200, json={"choices": []}))
    with pytest.raises(dmr.ModelError):
        dmr.choose(spec, np.zeros((400, 400, 3), np.uint8), "s", "q", "AB")


@pytest.mark.parametrize("ready", [True, False])
def test_caption_from_model_or_position(monkeypatch, tmp_path, ready):
    import cv2
    from bestocr import captions
    cv2.imwrite(str(tmp_path / "p.png"), np.full((1400, 1000, 3), 255, np.uint8))
    monkeypatch.setattr(dmr, "available", lambda: set())
    monkeypatch.setattr(dmr, "has", lambda *a: ready)
    monkeypatch.setattr(dmr, "configure", lambda *a: None)
    bl = [B("a", "image", [100, 100, 500, 400]), B("c", "caption", [200, 410, 400, 430], "Figura 1. La sede centrale"),
          B("b", "image", [500, 700, 900, 900]), B("s", "text", [300, 720, 480, 780], "Il ponte dopo il restauro")]
    monkeypatch.setattr(captions, "find", lambda spec, img, fig, *a: (bl[3], 0.9))
    r = {"pages": [{"n": 1, "w": 1000, "h": 1400, "blocks": bl}], "warnings": []}
    engine._find_captions(r, [tmp_path / "p.png"], lambda *a: None, 60)
    assert bl[0]["caption"] == "c" and "caption_conf" not in bl[0]
    assert bl[2].get("caption") == ("s" if ready else None) and bool(r["warnings"]) != ready


def test_descriptions_only_without_caption(monkeypatch, tmp_path):
    import cv2
    cv2.imwrite(str(tmp_path / "p.png"), np.full((1400, 1000, 3), 255, np.uint8))
    asked = []
    monkeypatch.setattr(dmr, "available", lambda: set())
    monkeypatch.setattr(dmr, "has", lambda *a: True)
    monkeypatch.setattr(dmr, "configure", lambda *a: None)
    monkeypatch.setattr(dmr, "chat", lambda *a, **k: asked.append(1) or {"text": "TYPE: image\nDESCRIPTION: Una sede.", "secs": 1, "truncated": False})
    bl = [B("a", "image", [100, 100, 500, 400]), B("c", "caption", [200, 410, 400, 430], "Figura 1. La sede centrale"), B("b", "image", [100, 700, 500, 900])]
    r = {"pages": [{"n": 1, "w": 1000, "h": 1400, "blocks": bl}], "warnings": []}
    engine._describe_all(r, [tmp_path / "p.png"], {}, lambda *a: None, lambda: False, 60, 92)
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
        monkeypatch.setattr(dmr, "chat", lambda *a, **k: {**answer, "text": text, **extra})
        b = B("a", "formula", [0, 0, 9, 9])
        engine._recognize(spec, np.zeros((20, 20, 3), "uint8"), b, None)
        why = engine._no_description({"blocks": [b]}, b)
        assert render.needs_crop(b) != read and (b["status"] == "ok") == read, text
        assert (why or {}).get("key") == ("formula_transcribed" if read else None), text


def test_page_numbers():
    for text in ("3", "- 12 -", "Pagina 3 di 10", "pag. 4", "Strona 2 z 5", "3/10"):
        assert engine.PAGE_NUMBER.fullmatch(text), text
    for text in ("", "2026 Rossi S.p.A.", "Via Roma 12", "Tel. 02 1234567", "p"):
        assert not engine.PAGE_NUMBER.fullmatch(text), text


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
    monkeypatch.setattr(dmr, "chat", lambda *a, **k: {"text": answers.pop(0), "secs": 1, "truncated": False})
    assert engine._describe({}, None, B("a", "image", [0, 0, 9, 9]), None) == ("stamp", "Timbro rosso ovale con la scritta COPIA CONFORME.", 2)


def test_no_loader_for_captions_on_the_sheet(monkeypatch, tmp_path):
    """The loader is only for the texts written by the descriptor, never for captions read from the sheet."""
    import cv2
    cv2.imwrite(str(tmp_path / "p.png"), np.full((1400, 1000, 3), 255, np.uint8))
    bl = [B("a", "image", [100, 100, 500, 400]), B("c", "caption", [200, 410, 400, 430], "Figura 1. La sede centrale"), B("b", "image", [100, 700, 500, 900])]
    r = {"pages": [{"n": 1, "w": 1000, "h": 1400, "dpi": 120, "columns": [], "blocks": bl}], "warnings": []}
    loaders = []
    monkeypatch.setattr(dmr, "available", lambda: set())
    monkeypatch.setattr(dmr, "has", lambda *a: True)
    monkeypatch.setattr(dmr, "configure", lambda *a: None)
    monkeypatch.setattr(dmr, "chat", lambda *a, **k: loaders.append([b["id"] for b in bl if b.get("desc_pending")])
                        or {"text": "TYPE: image\nDESCRIPTION: Una sede.", "secs": 1, "truncated": False})
    engine._describe_all(r, [tmp_path / "p.png"], {}, lambda *a: None, lambda: False, 60, 92)
    assert loaders == [["b"]] and render.page_html(r["pages"][0], "/x/").count("spinner") == 0


@pytest.mark.parametrize("stopped", [False, True])
def test_descriptions_arrive_after_the_pages(monkeypatch, client, stopped):
    seen = []

    def chat(spec, img, prompt, *a, **k):
        if spec is not engine.config.DESCRIPTOR:
            return {"text": "testo", "secs": 1, "tokens": 1, "gen_secs": 1, "truncated": False, "loop": False}
        run = next(r for r in engine.RUNS.values() if r["status"] == "running")
        seen.append((all(p["ready"] and p["compare"] for p in run["pages"]),
                     client.get(f"/api/runs/{run['id']}/pages/1.html").text.count("spinner"),
                     client.get(f"/api/runs/{run['id']}/download/docx").status_code))
        if stopped and len(seen) == 2:
            raise dmr.Cancelled()
        return {"text": "TYPE: image\nDESCRIPTION: Una sede.", "secs": 1, "truncated": False}

    monkeypatch.setattr(dmr, "available", lambda: set())
    monkeypatch.setattr(dmr, "has", lambda *a: True)
    monkeypatch.setattr(dmr, "configure", lambda *a: None)
    monkeypatch.setattr(dmr, "chat", chat)
    monkeypatch.setattr(engine, "_find_captions", lambda *a: None)
    monkeypatch.setattr(engine.layout, "detect", lambda *a: ([
        {"type": "image", "raw": "image", "bbox": [100, 100, 400, 300], "score": 1.0},
        {"type": "image", "raw": "image", "bbox": [100, 500, 400, 700], "score": 1.0}], "PP-DocLayoutV4", None))
    monkeypatch.setattr(engine, "_complete", lambda img, blocks, *a: blocks)
    d = client.post("/api/documents", files={"file": ("a.png", imaging.png(np.full((1100, 800, 3), 255, np.uint8)))}).json()
    r = client.post(f"/api/documents/{d['id']}/runs", json={"model": "glm-ocr", "dpi": 100}).json()
    for _ in range(300):
        if engine.RUNS[r["id"]]["status"] not in ("queued", "running"):
            break
        time.sleep(0.1)
    run = engine.RUNS[r["id"]]
    assert run["status"] == "done" and seen == [(True, 2, 409), (True, 1, 409)]
    assert not any("desc_pending" in b for b in run["pages"][0]["blocks"])
    assert [b["description"] for b in run["pages"][0]["blocks"]] == ["Una sede.", "" if stopped else "Una sede."]
    assert ("descriptions_cancelled" in [w["key"] for w in run["warnings"]]) == stopped
    assert client.get(f"/api/runs/{r['id']}/download/docx").status_code == 200
    client.delete(f"/api/documents/{d['id']}")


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
    img, dpi, _ = imaging.load_page(_pdf(tmp_path, 150), 0, 300)
    assert abs(dpi - 150) <= 1 and abs(img.shape[1] - 1240) <= 2


def test_document_language(tmp_path, client):
    page = {"n": 1, "w": 1000, "h": 1400, "dpi": 120, "columns": [], "blocks": []}
    cv2.imwrite(str(tmp_path / "page-1.png"), np.full((1400, 1000, 3), 255, np.uint8))
    data = export.docx({"pages": [page], "options": {"language": "pl"}}, tmp_path)
    styles = zipfile.ZipFile(io.BytesIO(data)).read("word/styles.xml").decode()
    assert 'w:val="pl-PL"' in styles and "en-US" not in styles.split("w:eastAsia")[0]
    assert client.post("/api/documents/x/runs", json={"language": "xx"}).status_code == 422
    assert recon.LABEL.match("Rysunek 1. Sprzedaż") and recon.LABEL.match("Fot. 3 Widok") and recon.LABEL.match("Tabela 2.")
    assert T.reflow("Umowa została podpi-\nsana przez obie stro\u0144-\nśród nich") == "Umowa została podpisana przez obie strońśród nich"


def test_similarity_with_decision_model(monkeypatch):
    from bestocr import similarity
    img = np.full((400, 600, 3), 255, np.uint8)
    cv2.putText(img, "testo", (20, 60), 0, 1, (0, 0, 0), 2)
    seen = []
    monkeypatch.setattr(similarity.dmr, "choose", lambda spec, im, *a: seen.append(im.shape) or {"A": 0.3, "B": 0.7})
    blocks = [{"id": "a", "bbox": [10, 20, 200, 80]}, {"id": "b", "bbox": [10, 200, 200, 260]}]
    assert similarity.judge({}, img, img, blocks, {"a": [0, 10, 300, 390]}) == {"a": 0.3, "b": 0.0}
    assert len(seen) == 1 and seen[0][0] < 260  # the missing block asks nothing, the white below is trimmed
    done = [{"compare": {"chars": 10, "dist": 0, "layout": 1.0, "diffs": [], "judged": {"a": 0.3, "b": 0.8}}}]
    assert compare.summary(done)["jev_sim"] == 0.5


def test_documented_variables():
    root = Path(__file__).parent.parent
    if not (root / "compose.yaml").exists():
        pytest.skip("only from the project folder")
    text = (root / "compose.yaml").read_text("utf-8")
    used = set(re.findall(r"\$\{([A-Z_]+)", text))
    documented = set(re.findall(r"^# ([A-Z_]+)=", (root / ".env.example").read_text("utf-8"), re.M))
    assert used == documented and not any(v.startswith("BESTOCR") for v in used)


def test_every_message_has_a_text():
    root = Path(__file__).parent.parent / "app"
    catalog = json.loads((root / "static/locales/it.json").read_text("utf-8"))
    code = "".join(f.read_text("utf-8") for f in (root / "bestocr").glob("*.py"))
    used = set(re.findall(r'(?:msg|Error|Unreachable)\("(\w+)"', code)) | set(re.findall(r'fail\(\d+, "(\w+)"', code))
    assert used and used <= set(catalog["messages"])
    page = "".join((root / "static" / f).read_text("utf-8") for f in ("index.html", "js/app.js", "js/ui.js"))
    assert set(re.findall(r'data-i18n(?:-title)?="(\w+)"|\bt\("(\w+)"', page)) and all(
        a in catalog["ui"] for pair in re.findall(r'data-i18n(?:-title)?="(\w+)"|\bt\("(\w+)"', page) for a in pair if a)
    assert set(catalog["types"]) == set(engine.config.TYPES) and set(catalog["groups"]) == set(engine.config.GROUPS) and set(catalog["languages"]) == set(engine.config.LANGUAGES)


# ---- Formatting: bold, italic, alignment and lists ----

def _sheet(rows, serif, size=11, dpi=150):
    """Page set in type, and its lines as the classic OCR gives them. Row: (x or "c"/"r", [(text, style)], mark, new block)."""
    from PIL import Image, ImageDraw
    px, W, margin, y = round(size * dpi / 72), round(8.27 * dpi), round(dpi * 2 / 3), 100
    im, blocks = Image.new("L", (W, 1754), 255), []
    draw = ImageDraw.Draw(im)
    font = lambda s: recon.font(serif, "b" in s, px, "i" in s)
    for x, parts, mark, new in rows:
        width = sum(font(s).getlength(t) for t, s in parts)
        x = {"c": (W - width) / 2, "r": W - margin - width}.get(x) or x * dpi / 150
        start = x
        if mark == "square":
            draw.rectangle((x - 22, y + 10, x - 16, y + 16), 0)
        elif mark:
            draw.ellipse((x - 22, y + 9, x - 15, y + 16), 0 if mark == "disc" else 255, 0)
        for t, s in parts:
            draw.text((x, y), t, 0, font(s))
            x += font(s).getlength(t)
        line = {"text": "".join(t for t, _ in parts), "bbox": [start - 2, y - 1, x + 2, y + px + 5], "score": 0.99}
        if new:
            blocks.append(B(f"p1b{len(blocks) + 1}", "text", line["bbox"][:], line["text"], lines=[line]))
        else:
            b = blocks[-1]
            b["lines"].append(line)
            b["text"] += " " + line["text"]
            b["bbox"] = [min(b["bbox"][0], line["bbox"][0]), b["bbox"][1], max(b["bbox"][2], line["bbox"][2]), line["bbox"][3]]
        y += round(px * 1.4) + (14 if new else 0)
    img = np.asarray(im)
    img = np.clip(cv2.GaussianBlur(img, (3, 3), 0.7) * 0.95 + np.random.default_rng(1).normal(4, 3, img.shape), 0, 255).astype("uint8")
    page = {"n": 1, "w": W, "h": 1754, "dpi": dpi, "blocks": blocks}
    img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    formatting.format_page(img, page, serif, {b["id"]: (margin, W - margin) for b in blocks})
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
