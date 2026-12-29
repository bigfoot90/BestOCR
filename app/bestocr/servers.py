"""The servers of the models: Docker Model Runner (DMR), or the one written before a model in its variable.

There are three kinds, told apart by their answers. DMR and a llama.cpp server started without a model, such as the container "jev",
download the models when they are told to and keep in memory those in use. Any other server with the chat of OpenAI, such as vLLM or a
llama.cpp server started with its model, is used as it is.
"""
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from . import config
from .messages import AppError, msg

log = logging.getLogger("bestocr")


class ModelError(AppError):
    pass


class Unreachable(ModelError):
    pass


class Cancelled(RuntimeError):
    pass


@dataclass
class Server:
    kind: str  # "dmr", "router" (llama.cpp without a model) or "other"
    models: dict  # {name: its state, if the server tells it}
    named: bool = True  # whether it looks at the name of the model in a request

    @property
    def pulls(self):
        return self.kind != "other"


_seen = {}  # address -> how the server was, the last time it answered
pulls = {}  # (address, model) -> {"state": "running" | "done" | "error", "percent", "error"}. No address for the models of the app


def _local(url):
    """Whether a server is on this computer: a container, or the computer itself."""
    host = httpx.URL(url).host
    return "." not in host or host.endswith(".internal") or host.startswith("127.")


def call(method, url, path, timeout, **more):
    """Answer of a server. An error of the server, or its silence, is a ModelError."""
    try:
        r = httpx.request(method, url + path, timeout=timeout, trust_env=not _local(url), **more)
    except httpx.HTTPError as e:
        raise unreachable(url, e) from e
    if r.status_code >= 400:
        raise refused(url, r)
    return r


def unreachable(url, e):
    return Unreachable("server_unreachable", server=config.shown(url), detail=str(e) or type(e).__name__)


def refused(url, r):
    return ModelError("server_status", server=config.shown(url), status=r.status_code, detail=r.text[:300])


def stream(method, url, path, timeout, **more):
    return httpx.stream(method, url + path, timeout=httpx.Timeout(30, read=timeout), trust_env=not _local(url), **more)


def look(url):
    """What a server is and which models it has, or None if it does not answer."""
    def get(path):
        try:
            return call("GET", url, path, 3).json()
        except Unreachable:
            raise
        except (ModelError, ValueError):
            return None  # it does not have this page

    try:
        found = get("/models")
        if isinstance(found, list):
            seen = Server("dmr", {t: None for m in found for t in m.get("tags") or []})
        else:
            listed = found.get("data") if isinstance(found, dict) else None
            if listed and "status" in listed[0] or listed == [] and (get("/props") or {}).get("role") == "router":
                seen = Server("router", {m["id"]: m["status"]["value"] for m in listed})
            else:
                listed = get("/v1/models")["data"]
                seen = Server("other", {m["id"]: None for m in listed}, any(m.get("owned_by") != "llamacpp" for m in listed))
    except (Unreachable, KeyError, TypeError, AttributeError):
        _seen.pop(url, None)
        return None
    _seen[url] = seen
    return seen


def look_at(specs):
    """{address: look(address)} of the servers of these models, all at once: one that does not answer takes seconds."""
    urls = list({s["url"] for s in specs if s.get("model")})
    with ThreadPoolExecutor(max(1, len(urls))) as pool:
        return dict(zip(urls, pool.map(look, urls)))


def _tagged(ref):
    ref = re.sub(r"^((index\.)?docker\.io)/", "", ref.lower()).replace("huggingface.co/", "hf.co/")
    return ref if ":" in ref.rsplit("/", 1)[-1] else ref + ":latest"


def _same(asked, name):
    """Whether a name of the list is the reference asked for. llama.cpp adds the tag if there was none, and takes "UD-" off."""
    (repo, _, tag), (other, _, its) = (config.plain(x).partition(":") for x in (asked, name))
    return repo == other and (not tag or tag.removeprefix("ud-") == its.removeprefix("ud-"))


def find(spec, seen):
    """Name of a model on its server, or None if it is not there."""
    ready = [n for n, state in seen.models.items() if state not in ("downloading", "incomplete")]  # incomplete: its download stopped halfway
    if seen.kind == "dmr":
        return spec["model"] if _tagged(spec["model"]) in map(_tagged, ready) else None
    if name := next((n for n in ready if any(_same(r, n) for r in (spec["model"], spec.get("hf")) if r)), None):
        return name
    # Who starts a server gives the names: "PaddleOCR-VL-1.8-Q8_0.gguf" will do for paddleocr-vl. A repository tells exactly which model it is.
    kin = config.family(spec["model"])
    named = next((n for n in ready if kin and config.family(n) == kin and (seen.kind == "other" or "/" not in n)), None)
    return named or (ready[0] if len(ready) == 1 and not seen.named else None)


def ready(spec):
    """Whether a model can be used now."""
    seen = look(spec["url"])
    return seen is not None and find(spec, seen) is not None


def require(spec):
    """Raises the error to show if a model cannot be used now."""
    if not spec.get("model"):  # it runs inside the app
        return
    if (seen := look(spec["url"])) is None:
        raise Unreachable("server_silent", server=config.shown(spec["url"]))
    if find(spec, seen) is None:
        raise ModelError("model_missing" if seen.pulls else "model_not_served", model=spec["name"], server=config.shown(spec["url"]))


def where(spec):
    """(path of the chat, name of the model) on its server."""
    url, dmr = spec["url"], "/engines/llama.cpp/v1/chat/completions"
    if url == config.DMR_URL:
        return dmr, spec["model"]
    if (seen := _seen.get(url) or look(url)) is None:
        raise Unreachable("server_silent", server=config.shown(url))
    return dmr if seen.kind == "dmr" else "/v1/chat/completions", find(spec, seen) or spec["model"]


# ---- Downloads ----
def pull(spec):
    """Downloads a model in the background: `pulls` tells how far it is."""
    if (seen := look(spec["url"])) is None:
        raise Unreachable("server_silent", server=config.shown(spec["url"]))
    if not seen.pulls:
        raise ModelError("model_not_served", model=spec["name"], server=config.shown(spec["url"]))

    def job(state):
        (_pull_dmr if seen.kind == "dmr" else _pull_router)(spec, state)
        if not ready(spec):
            raise ModelError("pull_missing")

    return background((spec["url"], spec["model"]), job)


def background(key, job):
    """Starts job(state), which downloads a model, unless it is already going on. Returns its state."""
    if pulls.get(key, {}).get("state") == "running":
        return pulls[key]
    state = pulls[key] = {"state": "running", "percent": 0, "error": None}

    def work():
        try:
            job(state)
            state.update(state="done", percent=100)
        except Cancelled:
            pass
        except ModelError as e:
            state.update(state="error", error=e.message)
        except Exception as e:  # otherwise it would look as if it were still going on
            log.exception("Download of %s failed", key[1])
            state.update(state="error", error=msg("unexpected", detail=str(e) or type(e).__name__))
        if state.get("stopped"):
            pulls.pop(key, None)

    threading.Thread(target=work, daemon=True).start()
    return state


def stop(spec):
    """Stops the download of a model. llama.cpp keeps what has arrived and goes on from there the next time, the others start again."""
    url = spec.get("url") if spec.get("model") else None
    state = pulls.get((url, spec["model"] if url else spec["name"]), {})
    if state.get("state") != "running":
        return
    state["stopped"] = True  # DMR stops when nobody listens any more, and so do the downloads of the app
    if url and (seen := look(url)) and seen.kind == "router":
        try:
            call("POST", url, "/models/unload", 60, json={"model": _on_hugging_face(spec)})
        except ModelError:
            pass  # it has just ended


def _on_hugging_face(spec):
    """Name of a model for llama.cpp, which knows Hugging Face only."""
    return re.sub(r"^(hf\.co|huggingface\.co)/", "", spec.get("hf") or spec["model"])


def _pull_dmr(spec, state):
    layers, url = {}, spec["url"]
    try:
        with stream("POST", url, "/models/create", 900, json={"from": spec["model"]}) as r:
            if r.status_code >= 400:
                r.read()
                raise refused(url, r)
            for line in r.iter_lines():
                if state.get("stopped"):
                    break
                try:
                    last = json.loads(line.replace("&#34;", '"'))
                except ValueError:
                    continue
                if last.get("type") == "error":
                    raise ModelError("server_error", server=config.shown(url), detail=last.get("message", ""))
                lay = last.get("layer") or {}
                if lay.get("id"):
                    layers[lay["id"]] = lay.get("current", 0)
                if last.get("total"):
                    state["percent"] = min(99, round(100 * sum(layers.values()) / last["total"]))
    except httpx.HTTPError as e:
        raise unreachable(url, e) from e


def _pull_router(spec, state):
    url, ref = spec["url"], _on_hugging_face(spec)
    try:
        # It listens before asking, so that not even the shortest download can end unseen.
        with stream("GET", url, "/models/sse", 120) as r:
            if look(url).models.get(ref) != "downloading":  # otherwise it goes on from before the app was restarted
                call("POST", url, "/models", 60, json={"model": ref})
            for line in r.iter_lines():
                e = json.loads(line[5:]) if line.startswith("data:") else {}
                if e.get("model") != ref:
                    continue
                if e["event"] == "download_progress":
                    files = e["data"]["progress"].values()
                    if total := sum(f["total"] for f in files):
                        state["percent"] = min(99, round(100 * sum(f["done"] for f in files) / total))
                elif e["event"].startswith("download_"):  # finished or failed
                    break
    except httpx.HTTPError as e:
        raise unreachable(url, e) from e


# ---- Memory ----
def prepare(spec, tries=5):
    """Sets context and threads of a model of DMR right before use. Returns a warning, or None on success.

    It is repeated at every run because DMR forgets the values when it restarts. The other servers were given theirs at start.
    """
    url, why = spec["url"], ""
    if url != config.DMR_URL and (url not in _seen or _seen[url].kind != "dmr"):
        return None
    body = {"model": spec["model"], "context-size": spec["context"],
            # Without a limit llama.cpp keeps up to 8 GB of past requests, in case one comes again: here every image is new.
            "runtime-flags": ["--threads", str(config.THREADS), "--parallel", "1", "--cache-ram", "0"]}
    for i in range(tries):
        try:
            call("POST", url, "/engines/_configure", 300, json=body)
            return None
        except Unreachable as e:
            why = e.message["args"]["detail"]
            break
        except ModelError as e:
            status = e.message["args"]["status"]
            why = f"HTTP {status}"
            if status != 409:  # 409: the model is still serving a request
                break
        time.sleep(2)
    return msg("context_not_set", model=spec["name"], detail=why, command=f"docker model configure --context-size {spec['context']} {spec['model']}")


def make_room(keep, specs):
    """Takes these models off the memory of this computer, except those to keep. The other computers may be working for someone else."""
    for url in {s["url"] for s in specs if s.get("model") and _local(s["url"])}:
        kept, all_ = ({s["model"]: s for s in group if s.get("url") == url} for group in (keep, specs))
        _unload(url, [s for ref, s in sorted(all_.items()) if ref not in kept])


def free(spec):
    """Takes a model off the memory at once, if it was in a llama.cpp server of this computer. DMR is left to make_room."""
    if spec["url"] != config.DMR_URL and _local(spec["url"]):
        _unload(spec["url"], [spec])


def _unload(url, specs):
    if url == config.DMR_URL or url in _seen and _seen[url].kind == "dmr":
        tell = [("/engines/unload", {"models": [s["model"] for s in specs]})]  # it would keep each of them for five minutes after its last answer
    else:
        seen = look(url)
        busy = {n for n, state in seen.models.items() if state not in ("unloaded", "downloading")} if seen and seen.kind == "router" else set()
        tell = [("/models/unload", {"model": n}) for n in sorted(busy & {find(s, seen) for s in specs if busy})]
    for path, body in tell:
        try:
            call("POST", url, path, 60, json=body)
        except ModelError:
            pass  # they leave the memory by themselves, later
