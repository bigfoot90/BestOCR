import os
from pathlib import Path

import yaml

DATA = Path(os.environ.get("DATA", "/data"))
DMR_URL = os.environ.get("DMR_URL", "http://model-runner.docker.internal:12434").rstrip("/")
STRUCTURE_URL = os.environ.get("STRUCTURE_URL", "http://structure:8001").rstrip("/")
THREADS = int(os.environ.get("THREADS", "4"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "100"))
MAX_PAGES = int(os.environ.get("MAX_PAGES", "200"))
LAYOUT = os.environ.get("LAYOUT", "v4")  # v4 | v3, initial value in the interface
SIMILARITY = os.environ.get("SIMILARITY_METHOD", "image").strip().lower()  # image | ocr | jev
LANGUAGES = {"it": "it-IT", "pl": "pl-PL"}  # document languages, the first one is the default
DPI = 150  # initial value in the interface
LOCALE = "it"  # language of the interface and of the texts added to exported documents
STATIC = Path(__file__).resolve().parent.parent / "static"

_REGISTRY = yaml.safe_load((Path(__file__).parent / "models.yaml").read_text("utf-8"))
MODELS = {m["id"]: m for m in _REGISTRY["models"]}
DESCRIPTOR = dict(_REGISTRY["descriptor"])
DECIDER = dict(_REGISTRY["decider"])
HELPERS = {"descriptor": DESCRIPTOR, "decider": DECIDER}
for _var, _spec in (("DESCRIPTOR_MODEL", DESCRIPTOR), ("DECISION_MODEL", DECIDER)):
    if _ref := os.environ.get(_var):
        _spec.update(ref=_ref, name=_ref, size_gb=None)

# Kinds of content, in the order of the legend: box colour and internal types. Names are in the locale files.
GROUPS = {
    "titles": ("#e03131", ["title", "heading"]),
    "columns": ("#f59f00", ["column"]),
    "texts": ("#1c7ed6", ["text"]),
    "tables": ("#2f9e44", ["table"]),
    "images": ("#7048e8", ["image"]),
    "charts": ("#0c9aa8", ["chart"]),
    "captions": ("#94a800", ["caption"]),
    "formulas": ("#d6249f", ["formula"]),
    "signatures_stamps": ("#7a4a2b", ["signature", "stamp"]),
    "margins": ("#868e96", ["header", "footer"]),
    "page_numbers": ("#212529", ["page_number"]),
}
TYPES = [t for _, types in GROUPS.values() for t in types if t != "column"]  # a column is not a block
VISUAL = {"image", "chart", "signature", "stamp"}      # the original crop is kept
DESCRIBED = VISUAL | {"table", "formula"}               # everything that is not text
LABELS = {
    # PP-DocLayoutV3 and PP-StructureV3
    "doc_title": "title", "paragraph_title": "heading", "abstract": "text", "algorithm": "text",
    "aside_text": "text", "content": "text", "reference": "text", "reference_content": "text",
    "text": "text", "vertical_text": "text", "formula_number": "text", "footnote": "footer",
    "vision_footnote": "caption", "figure_title": "caption", "table_title": "caption",
    "chart_title": "caption", "figure_table_chart_title": "caption", "display_formula": "formula",
    "formula": "formula", "inline_formula": None, "image": "image", "header_image": "image",
    "footer_image": "image", "chart": "chart", "seal": "stamp", "table": "table",
    "header": "header", "footer": "footer", "number": "page_number",
    # layout_cdla (fallback included in the image)
    "title": "heading", "figure": "image", "figure_caption": "caption", "table_caption": "caption",
    "equation": "formula",
}
