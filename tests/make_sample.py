"""Creates two synthetic scans: one (PNG and PDF without text) with every type of element, one (JPG) with formatted text and nested lists.

The documents are in Italian; the reference of the first text is in samples/reference.txt. Requires Chromium, matplotlib and scikit-image.
Usage: python make_sample.py /path/to/chrome
"""
import base64, io, subprocess, sys, tempfile
from pathlib import Path

import cv2, matplotlib, numpy as np
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image
from skimage import data

OUT = Path(__file__).parent / "samples"
TITLE = "Relazione annuale sul consumo energetico"
COL1 = ("Nel corso dell'anno la sede principale ha ridotto i consumi elettrici del 12 per cento rispetto "
        "all'esercizio precedente. Il risultato dipende soprattutto dalla sostituzione dell'impianto di "
        "illuminazione e da una gestione più attenta degli orari di accensione.")
COL2 = ("La temperatura media degli uffici è stata mantenuta tra 19 e 21 gradi durante l'inverno. "
        "Le verifiche periodiche hanno evidenziato perdite di calore lungo la facciata nord, dove sono "
        "previsti nuovi interventi di isolamento entro la primavera.")
ROWS = [("Trimestre", "Consumo (kWh)", "Costo (€)"), ("Primo", "18.450", "4.612,50"), ("Secondo", "14.200", "3.550,00"),
         ("Terzo", "12.980", "3.245,00"), ("Quarto", "16.730", "4.182,50")]


FORMATTING = """<h1>Regolamento della biblioteca comunale</h1>
<p class=j>La biblioteca è aperta a tutti i cittadini <b>dal lunedì al sabato</b>, con orario continuato. L'iscrizione è <i>gratuita</i> e si effettua al banco con un documento valido; la tessera ha durata di <b>dodici mesi</b> e può essere rinnovata <i>anche per telefono</i> prima della scadenza indicata.</p>
<p>I volumi segnati con il bollino rosso sono <b>esclusi dal prestito</b> e si leggono solo in sala. Per le opere antiche serve una <b><i>richiesta scritta</i></b> al direttore, come previsto dalla <i>Carta dei servizi</i>.</p>
<p class=c>Il silenzio nelle sale di lettura<br>è un segno di <b>rispetto</b> verso gli altri lettori<br>e verso chi lavora</p>
<h2>1. Servizi disponibili</h2>
<ul>
<li>Prestito di libri e riviste<ul>
<li><b>Narrativa</b> per adulti</li>
<li>Libri per ragazzi, divisi per fascia di età e disposti negli scaffali bassi vicino all'ingresso, così che anche i più piccoli possano sceglierli da soli<ul>
<li>da tre a sei anni</li>
<li>da sette a <i>dieci anni</i></li></ul></li>
<li>Riviste e quotidiani</li></ul></li>
<li>Sala studio con quaranta posti</li>
<li>Postazioni per la consultazione di <i>Internet</i></li></ul>
<h2>2. Come chiedere un prestito</h2>
<ol>
<li>Cercare il titolo nel catalogo</li>
<li>Compilare il modulo con:<ol type=a>
<li>nome e cognome</li>
<li><b>numero della tessera</b>, riportato sul retro sotto il codice a barre, oppure in alternativa il codice fiscale del titolare dell'iscrizione<ol type=i>
<li>per i minori</li>
<li>per le scuole</li></ol></li>
<li>firma leggibile</li></ol></li>
<li>Consegnare il modulo al banco</li></ol>
<p class=s>Biblioteca comunale<br>Via dei Tigli 14<br>Aperta anche la prima domenica di ogni mese, escluso agosto<br>Tel. 02 5550134</p>
<p class=r>Il direttore<br><i>Paolo Ferri</i></p>"""


def uri(b):
    return "data:image/png;base64," + base64.b64encode(b).decode()


def main(chrome):
    OUT.mkdir(exist_ok=True)
    fig, ax = plt.subplots(figsize=(4, 2.4), dpi=170)
    ax.bar(["Primo", "Secondo", "Terzo", "Quarto"], [18450, 14200, 12980, 16730], color="#33658a")
    ax.set_title("Consumo per trimestre"); ax.set_ylabel("kWh"); fig.tight_layout()
    b = io.BytesIO(); fig.savefig(b); chart = b.getvalue()
    b = io.BytesIO(); Image.fromarray(data.chelsea()).save(b, "PNG"); photo = b.getvalue()
    table = "".join("<tr>" + "".join(f"<{'th' if i == 0 else 'td'}>{c}</{'th' if i == 0 else 'td'}>" for c in r) + "</tr>"
                    for i, r in enumerate(ROWS))
    html = f"""<meta charset=utf-8><style>*{{box-sizing:border-box}}body{{margin:0;width:794px;height:1123px;padding:52px 60px;
    font:14.5px/1.42 'Liberation Serif';position:relative}}h1{{font-size:29px;text-align:center;margin:0 0 16px}}h2{{font-size:19px;margin:14px 0 6px}}
    .c{{display:grid;grid-template-columns:1fr 1fr;gap:30px;text-align:justify}}table{{width:100%;border-collapse:collapse}}
    td,th{{border:1px solid #222;padding:4px 10px;text-align:left}}.cap{{font-size:12px;text-align:center;font-style:italic;margin:4px 0}}</style>
    <h1>{TITLE}</h1><div class=c><div>{COL1}</div><div>{COL2}</div></div>
    <h2>1. Dati per trimestre</h2><table>{table}</table>
    <div class=c style="margin-top:22px"><div><img src="{uri(chart)}" style="width:100%"><div class=cap>Figura 1. Andamento dei consumi</div></div>
    <div><img src="{uri(photo)}" style="width:100%;height:194px;object-fit:cover"><div class=cap>Figura 2. La mascotte della sede</div></div></div>
    <h2>2. Formula di calcolo</h2><div>Il costo totale si ottiene sommando i consumi moltiplicati per il prezzo unitario:</div>
    <div style="text-align:center;margin:16px 0"><math display=block style="font-size:23px"><mi>C</mi><mo>=</mo><munderover><mo>∑</mo><mrow><mi>i</mi><mo>=</mo><mn>1</mn></mrow><mn>4</mn></munderover>
    <msub><mi>k</mi><mi>i</mi></msub><mo>·</mo><mi>p</mi><mo>+</mo><mfrac><mi>F</mi><mn>12</mn></mfrac></math></div>
    <div style="position:absolute;left:470px;top:930px">Il responsabile</div>
    <svg style="position:absolute;left:440px;top:950px" width=240 height=80 fill=none stroke="#1b2f8a" stroke-width=2.2>
    <path d="M8 55C22 10 40 4 34 38S16 74 30 58 56 24 60 46s8 12 16-4 12-14 13 2 9 10 17-3 9-26 16-28-6 54-9 58 10-34 24-32 6 18 16 10 10-16 20-10 14 8 40-6M14 66C70 56 150 58 226 50"/></svg>
    <svg style="position:absolute;left:90px;top:905px" width=150 height=150 fill=none stroke="#b3202c"><circle cx=75 cy=75 r=66 stroke-width=4 />
    <circle cx=75 cy=75 r=44 stroke-width=2 /><path id=p d="M75 75m-51 0a51 51 0 1 1 102 0a51 51 0 1 1-102 0"/>
    <text fill="#b3202c" stroke=none font-family="Liberation Sans" font-size=14 font-weight=700><textPath href="#p">UFFICIO TECNICO • MILANO •</textPath></text>
    <text x=75 y=80 text-anchor=middle fill="#b3202c" stroke=none font-family="Liberation Sans" font-size=15 font-weight=700>APPROVATO</text></svg>"""
    im = scan(chrome, html)
    im.save(OUT / "report.png", dpi=(200, 200))
    im.save(OUT / "report.pdf", resolution=200)
    parts = [TITLE, COL1, COL2, "1. Dati per trimestre", *(" ".join(r) for r in ROWS), "Figura 1. Andamento dei consumi",
             "Figura 2. La mascotte della sede", "2. Formula di calcolo",
             "Il costo totale si ottiene sommando i consumi moltiplicati per il prezzo unitario:", "Il responsabile"]
    (OUT / "reference.txt").write_text("\n".join(parts), "utf-8")
    scan(chrome, """<meta charset=utf-8><style>*{box-sizing:border-box}body{margin:0;width:794px;height:1123px;padding:50px 64px;
    font:15px/1.4 'Liberation Serif'}h1{font-size:27px;text-align:center;margin:0 0 14px}h2{font-size:18px;margin:16px 0 6px}p{margin:0 0 12px}
    .j{text-align:justify}.c{text-align:center}.r{text-align:right}.s{margin-top:16px}ul,ol{margin:0;padding-left:28px}</style>""" + FORMATTING
         ).save(OUT / "formatting.jpg", dpi=(200, 200), quality=88)


def scan(chrome, html):
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "p.html").write_text(html, "utf-8")
        subprocess.run([chrome, "--headless=new", "--no-sandbox", "--hide-scrollbars", "--window-size=794,1123",
                        "--force-device-scale-factor=2.0833", f"--screenshot={t}/p.png", f"file://{t}/p.html"], check=True, capture_output=True)
        img = cv2.imread(f"{t}/p.png")
    h, w = img.shape[:2]
    # Scanned look: slight rotation, blur, off-white paper and noise.
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 0.7, 1)
    img = cv2.GaussianBlur(cv2.warpAffine(img, m, (w, h), borderValue=(255, 255, 255)), (3, 3), 0.7)
    rng = np.random.default_rng(1)
    img = np.clip(img * 0.96 + rng.normal(4, 4, img.shape), 0, 255).astype(np.uint8)
    return Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))


if __name__ == "__main__":
    main(sys.argv[1])
