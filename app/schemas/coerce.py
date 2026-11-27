"""Lenient input coercion for model-generated JSON.

Small models drift from the requested shape in predictable ways: capitalised enum values,
a single object instead of ``{"items": [...]}``, a string where a list is expected, a list where
a string is expected, or the list under a different key. These helpers normalise such drift
before strict Pydantic validation, so a recoverable formatting slip does not cost a retry or
silently produce an empty result.
"""

from __future__ import annotations

import re


def as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        parts = [p.strip(" -•*\t") for p in re.split(r"\n|;", v)]
        return [p for p in parts if p]
    return [v]


def as_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return "; ".join(as_str(x) for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{k}: {as_str(x)}" for k, x in v.items())
    return str(v)


def enum_token(v, allowed: tuple[str, ...], default: str | None = None):
    """'Partially Supported' -> 'partially_supported'; 'yes' stays for bool fields."""
    if not isinstance(v, str):
        return v
    t = re.sub(r"[\s\-]+", "_", v.strip().lower())
    if t in allowed:
        return t
    for a in allowed:
        if t.startswith(a) or a.startswith(t):
            return a
    return default if default is not None else v


def wrap_items(data, item_key: str = "question", list_key: str = "items"):
    """Accept ``[...]``, ``{"items": [...]}``, ``{"questions": [...]}`` or a single item object."""
    if isinstance(data, list):
        return {list_key: data}
    if isinstance(data, dict):
        if list_key in data:
            return data
        if item_key in data:
            return {list_key: [data]}
        lists = [v for v in data.values() if isinstance(v, list)]
        if len(lists) == 1:
            return {list_key: lists[0]}
    return data
