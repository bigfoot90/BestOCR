"""The requests to the models that look at images: with the chat of OpenAI, or with the endpoint of llama.cpp for decision models."""
import base64
import json
import math
import re
import time

import cv2
import httpx

from . import config, servers
from .servers import Cancelled, ModelError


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
    path, name = servers.where(spec)
    body = {"model": name, "temperature": 0, "max_tokens": 3, "logprobs": True, "top_logprobs": 20,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": data_url(spec, img)}}, {"type": "text", "text": prompt}]}]}
    try:
        tokens = servers.call("POST", spec["url"], path, 300, json=body).json()["choices"][0]["logprobs"]["content"]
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


def judge(spec, text, original, copy):
    """Probability that a text and its rebuilt image say the same as the original one. The model takes no question: the only one it knows is built in."""
    body = {"model": servers.where(spec)[1], "state": text, "files": [data_url(spec, x) for x in (original, copy)], "questions": {"same": {"type": "noul"}}}
    try:
        return servers.call("POST", spec["url"], "/v1/systemone", 300, json=body).json()["answers"]["same"]["noul"]
    except (ValueError, KeyError, TypeError) as e:
        raise ModelError("no_probabilities") from e


def chat(spec, img, prompt, max_tokens=2048, cancelled=lambda: False, loops=looping, heard=lambda tokens, text: None):
    """Returns the text and the real measures of a request. heard: told now and then how many tokens have arrived and the text so far."""
    path, name = servers.where(spec)
    body = {
        "model": name, "temperature": 0, "max_tokens": max_tokens, "stream": True,
        "stream_options": {"include_usage": True},
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": data_url(spec, img)}}, {"type": "text", "text": prompt}]}],
    }
    if spec.get("no_thinking"):
        body["chat_template_kwargs"] = {"enable_thinking": False}
    t0, out, n, finish, timings, usage, loop = time.perf_counter(), [], 0, None, {}, {}, False
    try:
        with servers.stream("POST", spec["url"], path, 900, json=body) as r:
            if r.status_code >= 400:
                r.read()
                raise servers.refused(spec["url"], r)
            for line in r.iter_lines():
                if cancelled():
                    raise Cancelled()
                if not line.startswith("data:") or line.strip() == "data: [DONE]":
                    continue
                d = json.loads(line[5:])
                if d.get("error"):
                    raise ModelError("server_error", server=config.shown(spec["url"]), detail=str(d["error"])[:300])
                timings = d.get("timings") or timings
                usage = d.get("usage") or usage
                for c in d.get("choices", []):
                    finish = c.get("finish_reason") or finish
                    piece = (c.get("delta") or {}).get("content")
                    if piece:
                        out.append(piece)
                        n += 1
                        if n % 5 == 0:
                            heard(n, re.sub(r"<think>.*?(</think>|$)", "", "".join(out), flags=re.S).strip())
                if loops and n and n % 40 == 0 and loops("".join(out)):
                    loop = True
                    break
    except httpx.HTTPError as e:
        raise servers.unreachable(spec["url"], e) from e
    text = "".join(out)
    if loop:
        text = re.sub(r"(.{2,300}?)\1{4,}$", r"\1", text, flags=re.S)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    return {"text": text, "secs": time.perf_counter() - t0,
            "tokens": usage.get("completion_tokens") or n,
            "gen_secs": (timings.get("predicted_ms") or 0) / 1000,
            "truncated": finish == "length", "loop": loop}
