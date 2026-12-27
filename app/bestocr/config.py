import logging
import os
import re
from pathlib import Path

import yaml

log = logging.getLogger("bestocr")
os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # onnxruntime would send usage data to Microsoft. Read when it starts, so before any import of it
DATA = Path(os.environ.get("DATA", "/data"))
DMR_URL = os.environ.get("DMR_URL", "http://model-runner.docker.internal:12434").rstrip("/")
STRUCTURE_URL = os.environ.get("STRUCTURE_URL", "http://structure:8001").rstrip("/")
THREADS = int(os.environ.get("THREADS", "4"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "100"))
MAX_PAGES = int(os.environ.get("MAX_PAGES", "200"))
SIMILARITY = os.environ.get("SIMILARITY_METHOD", "image").strip().lower()  # image | ocr | jev
LANGUAGES = {"it": "it-IT", "pl": "pl-PL"}  # document languages, the first one is the default
SHEETS = {"A4": (210, 297), "A3": (297, 420), "A5": (148, 210), "letter": (216, 279), "legal": (216, 356)}  # mm, the first is the default
SHEET = next(iter(SHEETS))
DPI = 150  # initial value in the interface
LOCALE = "it"  # language of the interface and of the texts added to exported documents
STATIC = Path(__file__).resolve().parent.parent / "static"

_REGISTRY = yaml.safe_load((Path(__file__).parent / "models.yaml").read_text("utf-8"))
DECIDER = dict(_REGISTRY["decider"])
if _ref := os.environ.get("DECISION_MODEL"):
    DECIDER.update(ref=_ref, name=_ref, size_gb=None)


def _listed(value):
    return list(dict.fromkeys(v.strip() for v in value.split(",") if v.strip()))


def _unknown(ref):
    """What can be said of a model that is not in the registry."""
    return {"ref": ref, "name": ref.removeprefix("ai/").removeprefix("hf.co/"), "size_gb": None}


def ocr_models(value=""):
    """Models that read the text {id: spec}. value: short names of the registry or DMR references, separated by commas, in place of the whole registry."""
    known, out = _REGISTRY["models"], {}
    for v in _listed(value) or [m["id"] for m in known]:
        name = v.lower()
        spec = next((m for m in known if name in (m["id"], m.get("ref", "").lower())), None)
        if not spec:  # another version of a known model is asked in the same way
            family = next((m for m in known if m.get("ref") and m["id"] in name), _REGISTRY["unlisted"])
            spec = {**family, **_unknown(v), "id": re.sub(r"[^a-z0-9]+", "-", name).strip("-")}
        out[spec["id"]] = spec
    return out


def descriptors(value=""):
    """Models that can describe pictures {reference: spec}. value: references separated by commas, in place of those of the registry."""
    known = {d["ref"]: d for d in _REGISTRY["descriptors"]}
    return {r: {**_REGISTRY["descriptor"], **known.get(r, _unknown(r)), "id": f"descriptor-{i}"} for i, r in enumerate(_listed(value) or known)}


def layouts(value=""):
    """Models that find the boxes {id: spec}. value: names of the registry separated by commas, in place of the whole registry."""
    known = {m["id"]: m for m in _REGISTRY["layouts"]}
    asked = [v.lower() for v in _listed(value)]
    if unknown := [v for v in asked if v not in known]:
        log.warning("LAYOUT_MODELS: %s ignored. The names are %s", ", ".join(unknown), ", ".join(known))
    return {v: known[v] for v in asked if v in known} or known


def layout(model):
    """Settings of a layout model. If it is not in the list, those of the first one."""
    return LAYOUTS.get(model) or next(iter(LAYOUTS.values()))


ORDERED = {m["name"] for m in _REGISTRY["layouts"] if m.get("ordered")}  # layout models that also give the reading order
LAYOUTS = layouts(os.environ.get("LAYOUT_MODELS", ""))
MODELS = ocr_models(os.environ.get("OCR_MODELS", ""))
DESCRIPTORS = descriptors(os.environ.get("DESCRIPTION_MODELS", ""))
DESCRIPTOR = next(iter(DESCRIPTORS.values()))  # initial value in the interface
# The model that judges the text with SIMILARITY_METHOD=jev: the decision model, or the one made for OCR.
JUDGE = {**_REGISTRY["judge"], "url": os.environ.get("SIMILARITY_URL", _REGISTRY["judge"]["url"]).rstrip("/")} if os.environ.get("SIMILARITY_MODEL", "").strip() else None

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
