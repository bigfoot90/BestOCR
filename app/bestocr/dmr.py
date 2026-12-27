"""Client for Docker Model Runner (OpenAI-compatible API on llama.cpp)."""
import base64
import json
import math
import re
import threading
import time

import cv2
import httpx

from . import config
from .messages import AppError, msg


class ModelError(AppError):
    pass


class Unreachable(ModelError):
    pass


class Cancelled(RuntimeError):
    pass


pulls = {}  # ref -> {"state": "running" | "done" | "error", "percent", "error"}


def _norm(ref):
    ref = ref.lower()
    for p in ("docker.io/", "index.docker.io/"):
        ref = ref.removeprefix(p)
    ref = ref.replace("huggingface.co/", "hf.co/")
    return ref if ":" in ref.rsplit("/", 1)[-1] else ref + ":latest"


def available():
    """Models already pulled in DMR, or None if DMR does not answer."""
    try:
        r = httpx.get(config.DMR_URL + "/models", timeout=3, trust_env=False)
        r.raise_for_status()
        return {_norm(t) for m in r.json() for t in (m.get("tags") or [])}
    except (httpx.HTTPError, ValueError):
        return None


def has(ref, tags):
    return tags is not None and _norm(ref) in tags


def pull(ref):
    if pulls.get(ref, {}).get("state") == "running":
        return
    pulls[ref] = {"state": "running", "percent": 0, "error": None}

    def work():
        st, layers, last = pulls[ref], {}, {}
        try:
            with httpx.stream("POST", config.DMR_URL + "/models/create", json={"from": ref},
                              timeout=httpx.Timeout(30, read=900), trust_env=False) as r:
                if r.status_code >= 400:
                    r.read()
                    raise ModelError("dmr_status", status=r.status_code, detail=r.text[:300])
                for line in r.iter_lines():
                    try:
                        last = json.loads(line.replace("&#34;", '"'))
                    except ValueError:
                        continue
                    if last.get("type") == "error":
                        raise ModelError("dmr_error", detail=last.get("message", ""))
                    lay = last.get("layer") or {}
                    if lay.get("id"):
                        layers[lay["id"]] = lay.get("current", 0)
                    if last.get("total"):
                        st["percent"] = min(99, round(100 * sum(layers.values()) / last["total"]))
            if not has(ref, available()):
                raise ModelError("pull_missing")
            st.update(state="done", percent=100)
        except ModelError as e:
            st.update(state="error", error=e.message)
        except httpx.HTTPError as e:
            st.update(state="error", error=msg("dmr_unreachable", detail=str(e) or type(e).__name__))

    threading.Thread(target=work, daemon=True).start()


def configure(spec, tries=5):
    """Sets context and threads of the model right before use. Returns a warning, or None on success.

    It is repeated at every run because DMR forgets the values when it restarts.
    """
    body = {"model": spec["ref"], "context-size": spec["context"],
            # Without a limit llama.cpp keeps up to 8 GB of past requests, in case one comes again: here every image is new.
            "runtime-flags": ["--threads", str(config.THREADS), "--parallel", "1", "--cache-ram", "0"]}
    why = ""
    for i in range(tries):
        try:
            r = httpx.post(config.DMR_URL + "/engines/_configure", json=body, timeout=300, trust_env=False)
        except httpx.HTTPError as e:
            why = str(e) or type(e).__name__
            break
        if r.status_code < 300:
            return None
        why = f"HTTP {r.status_code}"
        if r.status_code != 409:  # 409: the model is still serving a request
            break
        time.sleep(2)
    return msg("context_not_set", model=spec["name"], detail=why,
               command=f"docker model configure --context-size {spec['context']} {spec['ref']}")


def unload(refs):
    """Frees the memory of these models. DMR would keep each of them for five minutes after its last answer."""
    try:
        httpx.post(config.DMR_URL + "/engines/unload", json={"models": refs}, timeout=60, trust_env=False)
    except httpx.HTTPError:
        pass  # they leave the memory by themselves, later


def fit_pixels(img, lo, hi):
    h, w = img.shape[:2]
    n = h * w
    s = (hi / n) ** 0.5 if n > hi else (lo / n) ** 0.5 if n < lo else 1.0
    if s == 1.0:
        return img
    interp = cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC
    return cv2.resize(img, (max(28, round(w * s)), max(28, round(h * s))), interpolation=interp)


def looping(t):
    """True if the end of the text repeats the same fragment: a typical failure of small models."""
    tail = t[-600:]
    return len(tail) >= 240 and re.search(r"(.{2,60}?)\1{9,}$", tail, re.S) is not None


def endless(t):
    """The same for a whole page, where empty cells, equal numbers and dotted lines are repeated for good reasons: the fragment has to fill a lot of text."""
    m = re.search(r"(.{2,300}?)\1{4,}$", t[-1800:], re.S)
    return m is not None and len(m[0]) >= 1500


def data_url(spec, img):
    ok, png = cv2.imencode(".png", fit_pixels(img, *spec["pixels"]))
    if not ok:
        raise ModelError("crop_not_encodable")
    return "data:image/png;base64," + base64.b64encode(png).decode()


def choose(spec, img, system, prompt, letters):
    """Decision among options: probability of each letter, read from the first useful token of the answer."""
    body = {"model": spec["ref"], "temperature": 0, "max_tokens": 3, "logprobs": True, "top_logprobs": 20,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": data_url(spec, img)}}, {"type": "text", "text": prompt}]}]}
    try:
        r = httpx.post(config.DMR_URL + "/engines/llama.cpp/v1/chat/completions", json=body, timeout=300, trust_env=False)
        if r.status_code >= 400:
            raise ModelError("dmr_status", status=r.status_code, detail=r.text[:300])
        tokens = r.json()["choices"][0]["logprobs"]["content"]
    except httpx.HTTPError as e:
        raise Unreachable("dmr_unreachable", detail=str(e) or type(e).__name__) from e
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise ModelError("no_probabilities") from e
    for t in tokens:
        p = {}
        for x in t.get("top_logprobs") or []:
            k = x["token"].strip()
            if len(k) == 1 and k in letters:
                p[k] = p.get(k, 0) + math.exp(x["logprob"])
        if p:
            return {k: v / sum(p.values()) for k, v in p.items()}
    raise ModelError("no_option_chosen")


def chat(spec, img, prompt, max_tokens=2048, cancelled=lambda: False, loops=looping, heard=lambda tokens: None):
    """Returns the text and the real measures of a request. heard: told how many tokens have arrived."""
    url = data_url(spec, img)
    body = {
        "model": spec["ref"], "temperature": 0, "max_tokens": max_tokens, "stream": True,
        "stream_options": {"include_usage": True},
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": prompt}]}],
    }
    if spec.get("no_thinking"):
        body["chat_template_kwargs"] = {"enable_thinking": False}
    t0, out, n, finish, timings, usage, loop = time.perf_counter(), [], 0, None, {}, {}, False
    try:
        with httpx.stream("POST", config.DMR_URL + "/engines/llama.cpp/v1/chat/completions", json=body,
                          timeout=httpx.Timeout(30, read=900), trust_env=False) as r:
            if r.status_code >= 400:
                r.read()
                raise ModelError("dmr_status", status=r.status_code, detail=r.text[:300])
            for line in r.iter_lines():
                if cancelled():
                    raise Cancelled()
                if not line.startswith("data:") or line.strip() == "data: [DONE]":
                    continue
                d = json.loads(line[5:])
                if d.get("error"):
                    raise ModelError("dmr_error", detail=str(d["error"])[:300])
                timings = d.get("timings") or timings
                usage = d.get("usage") or usage
                for c in d.get("choices", []):
                    finish = c.get("finish_reason") or finish
                    piece = (c.get("delta") or {}).get("content")
                    if piece:
                        out.append(piece)
                        n += 1
                        if n % 20 == 0:
                            heard(n)
                if loops and n and n % 40 == 0 and loops("".join(out)):
                    loop = True
                    break
    except httpx.HTTPError as e:
        raise Unreachable("dmr_unreachable", detail=str(e) or type(e).__name__) from e
    text = "".join(out)
    if loop:
        text = re.sub(r"(.{2,300}?)\1{4,}$", r"\1", text, flags=re.S)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    return {"text": text, "secs": time.perf_counter() - t0,
            "tokens": usage.get("completion_tokens") or n,
            "gen_secs": (timings.get("predicted_ms") or 0) / 1000,
            "truncated": finish == "length", "loop": loop}
