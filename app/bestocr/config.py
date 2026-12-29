import logging
import os
import re
from collections import Counter
from pathlib import Path

import yaml

log = logging.getLogger("bestocr")
os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # onnxruntime would send usage data to Microsoft. Read when it starts, so before any import of it
DATA = Path(os.environ.get("DATA", "/data"))
DMR_URL = "http://model-runner.docker.internal:12434"  # Docker Model Runner, for the models of the variables written without a server
THREADS = int(os.environ.get("THREADS", "4"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "100"))
MAX_PAGES = int(os.environ.get("MAX_PAGES", "200"))
LANGUAGES = {"it": "it-IT", "pl": "pl-PL"}  # document languages, the first one is the default
SHEETS = {"A4": (210, 297), "A3": (297, 420), "A5": (148, 210), "letter": (216, 279), "legal": (216, 356)}  # mm, the first is the default
SHEET = next(iter(SHEETS))
DPI = 150  # initial value in the interface
LOCALE = "it"  # language of the interface and of the texts added to exported documents
STATIC = Path(__file__).resolve().parent.parent / "static"

_REGISTRY = yaml.safe_load((Path(__file__).parent / "models.yaml").read_text("utf-8"))
_HELPERS = [m for m in [*_REGISTRY["deciders"], *_REGISTRY["descriptors"]] if m.get("ref")]
_FAMILIES = {m["id"] for group in ("models", "descriptors", "deciders", "similarities") for m in _REGISTRY[group] if m.get("ref")}
JUDGE = "minicpm-ocr-jev"  # it can only tell whether two crops hold the same text
PROBLEMS = []  # what cannot be used in the variables of the models, shown in the interface: [{"key", "args"}]


def _problem(key, **args):
    log.warning("%s %s", key, args)
    if {"key": key, "args": args} not in PROBLEMS:
        PROBLEMS.append({"key": key, "args": args})


def shown(url):
    """An address without the user name and the password it may hold."""
    return re.sub(r"(?<=://)[^/@]*@", "", url)


def plain(ref):
    """A reference as it can be compared, without the site it comes from."""
    return re.sub(r"^((index\.)?docker\.io|hf\.co|huggingface\.co)/", "", ref.lower())


def short(ref):
    return re.sub(r"[^a-z0-9]+", "-", ref.lower()).strip("-")


def family(name):
    """Short name of the known model that this is a version of, or None. The longest one: a MiniCPM-OCR Jev is not a MiniCPM-OCR."""
    return max((i for i in _FAMILIES if i in short(name)), key=len, default=None)


def _listed(value):
    return list(dict.fromkeys(v.strip() for v in value.split(",") if v.strip()))


def _entries(variable, value):
    """[(address or None, model)] of a list such as "model,http://server:8000@model"."""
    out = []
    for v in _listed(value):
        url, model = re.fullmatch(r"(?:(.*)@)?((?!sha256:)[^@]*(?:@sha256:.*)?)", v).groups()  # the last @, but not that of a digest
        if url:
            url = (url if "://" in url else "http://" + url).rstrip("/").removesuffix("/v1")
        if not model or "://" in model or url and not re.match(r"https?://[^/@]+", shown(url)):
            _problem("entry_not_valid", variable=variable, entry=shown(v) if v.count("@") > 1 else v)
        else:
            out.append((url or None, model))
    return out


def _find(models, name):
    return next((m for m in models if name.lower() == m["id"] or plain(name) in (plain(m.get("ref", "")), plain(m.get("hf", "")))), None)


def _models(variable, value, known, other):
    """Models of a variable {short name: spec}. known: those of the registry, all of them when the value is empty. other(name): settings of a
    model that is not among them, or None if it cannot do this job.

    In a spec url is the server and model what to ask it for. ref is the name in the results, which tells the server too when the same model
    is on more than one.
    """
    found = {}
    for url, name in _entries(variable, value) or [(None, m["id"]) for m in known]:
        spec = _find(known, name)
        if not spec:
            if (settings := other(name)) is None:
                _problem("model_not_suitable", variable=variable, model=name)
                continue
            spec = {"id": short(name), "ref": name, "name": name.removeprefix("ai/").removeprefix("hf.co/"), "size_gb": None, **settings}
        if spec.get("ref"):  # the others run inside the app
            spec = {**spec, "url": url or spec.get("url") or DMR_URL, "model": spec.get("ref")}
        found.setdefault((spec["id"], spec.get("url")), (url, spec))
    out, times = {}, Counter(i for i, _ in found)
    for url, spec in found.values():
        if url and times[spec["id"]] > 1:
            host = shown(url).split("://")[1]
            spec = {**spec, "id": f"{spec['id']}-{short(host)}", "name": f"{spec['name']} ({host})", "ref": spec.get("ref") and f"{spec['ref']}@{host}"}
        out[spec["id"]] = spec
    return out or _models(variable, "", known, other)


def _settings(spec):
    """What a version of a known model takes from it."""
    return {k: v for k, v in spec.items() if k not in ("id", "ref", "hf", "name", "size_gb")}


def ocr_models(value=""):
    """Models that read the text {short name: spec}."""
    def other(name):
        same = family(name)  # another version of a known model is asked in the same way
        return None if same == JUDGE else _settings(next((m for m in _REGISTRY["models"] if m["id"] == same), _REGISTRY["unlisted"]))
    return _models("OCR_MODELS", value, _REGISTRY["models"], other)


def _helpers(variable, value, job):
    """Models that describe the pictures or decide {reference: spec}."""
    common = _REGISTRY[job]
    other = lambda name: None if family(name) == JUDGE else {**common, **(_find(_HELPERS, name) or {})}
    found = _models(variable, value, [{**common, **m} for m in _REGISTRY[job + "s"]], other).values()
    return {m["ref"]: m for m in ({**m, "ref": m.get("ref") or m["id"]} for m in found)}


def descriptors(value=""):
    """Models that can describe pictures."""
    return _helpers("DESCRIPTION_MODELS", value, "descriptor")


def deciders(value=""):
    """Decision models that can tell which text is the caption of a picture."""
    return _helpers("DECISION_MODELS", value, "decider")


def similarities(value=""):
    """Ways to check the words {short name: spec}."""
    known = [{**_REGISTRY["decider"], **m} if m["engine"] == "chat" else m for m in _REGISTRY["similarities"]]
    other = lambda name: _settings(_find(known, JUDGE)) if family(name) == JUDGE else {**_REGISTRY["decider"], **(_find(_HELPERS, name) or {})}
    return _models("SIMILARITY_MODELS", value, known, other)


def _named(variable, value, group):
    """Models that only have a name {id: spec}. value: names of the registry separated by commas, in place of the whole registry."""
    known, asked = {m["id"]: m for m in _REGISTRY[group]}, _listed(value)
    for v in asked:
        if short(v) not in known:
            _problem("name_not_known", variable=variable, model=v, names=", ".join(known))
    return {short(v): known[short(v)] for v in asked if short(v) in known} or known


def layouts(value=""):
    """Models that find the boxes, inside the app."""
    return _named("LAYOUT_MODELS", value, "layouts")


def formulas(value=""):
    """Models that read the formulas for PP-StructureV3."""
    return _named("FORMULA_MODELS", value, "formulas")


def layout(model):
    """Settings of a layout model. If it is not in the list, those of the first one."""
    return LAYOUTS.get(model) or next(iter(LAYOUTS.values()))


ORDERED = {m["name"] for m in _REGISTRY["layouts"] if m.get("ordered")}  # layout models that also give the reading order
LAYOUTS = layouts(os.environ.get("LAYOUT_MODELS", ""))
FORMULAS = formulas(os.environ.get("FORMULA_MODELS", ""))
MODELS = ocr_models(os.environ.get("OCR_MODELS", ""))
DESCRIPTORS = descriptors(os.environ.get("DESCRIPTION_MODELS", ""))
DECIDERS = deciders(os.environ.get("DECISION_MODELS", ""))
SIMILARITIES = similarities(os.environ.get("SIMILARITY_MODELS", ""))
DESCRIPTOR, DECIDER, SIMILARITY = (next(iter(models.values())) for models in (DESCRIPTORS, DECIDERS, SIMILARITIES))  # initial values in the interface


def formula(model, server=None):
    """A formula model, on the server of a model that uses it: without one, the first of the list."""
    spec = FORMULAS.get(model) or next(iter(FORMULAS.values()))
    server = server or next((m for m in MODELS.values() if m["engine"] == "structure"), None)
    return {**spec, "url": server["url"], "model": spec["name"]} if server else spec


def lists():
    """The models of the servers, by the job they are listed for."""
    return {"models": MODELS, "formulas": {k: formula(k) for k in FORMULAS}, "descriptors": DESCRIPTORS, "deciders": DECIDERS, "similarities": SIMILARITIES}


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
