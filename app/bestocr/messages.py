"""Messages for the user.

The backend never writes sentences: it returns a key and its arguments, {"key": ..., "args": {...}}, and the interface
turns them into text. Texts live in static/locales/<language>.json, the only place to translate. A few of them end up
inside exported documents, so they are also read here.
"""
import json
from functools import lru_cache

from . import config


def msg(key, **args):
    return {"key": key, "args": args} if args else {"key": key}


class AppError(RuntimeError):
    """Error that can be shown to the user."""

    def __init__(self, key, **args):
        self.message = msg(key, **args)
        super().__init__(f"{key} {args}" if args else key)


@lru_cache
def _catalog(locale):
    return json.loads((config.STATIC / "locales" / f"{locale}.json").read_text("utf-8"))


def text(path, locale=config.LOCALE):
    """Text of the catalog, for example text("types.table")."""
    out = _catalog(locale)
    for part in path.split("."):
        out = out[part]
    return out
