"""Robust structured (JSON) generation for small, imperfect open models.

Small local models frequently wrap JSON in prose or code fences, leave trailing
commas, or drift from the schema. :func:`generate_structured` extracts the
first JSON value, applies conservative repairs, validates with Pydantic, and
on failure re-prompts the model with the validation error (bounded retries).
"""

from __future__ import annotations

import json
import re
from typing import Literal, TypeVar

from pydantic import BaseModel, ValidationError

from app.core.errors import StructuredOutputError
from app.core.llm.base import LLMClient, Message
from app.core.logging import get_logger

log = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)

_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def extract_json(text: str):
    """Return the first parseable JSON object/array found in ``text``."""
    if not text or not text.strip():
        raise ValueError("empty response")
    candidates: list[str] = []
    for m in _FENCE.finditer(text):
        candidates.append(m.group(1))
    candidates.append(text)
    for cand in candidates:
        for blob in _balanced_blobs(cand):
            for variant in (blob, _repair(blob)):
                try:
                    return json.loads(variant)
                except json.JSONDecodeError:
                    continue
    raise ValueError("no valid JSON object found in model output")


def _balanced_blobs(text: str):
    """Yield balanced {...} / [...] substrings, outermost first, respecting strings."""
    for start, ch in enumerate(text):
        if ch not in "{[":
            continue
        close = "}" if ch == "{" else "]"
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            c = text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == ch:
                depth += 1
            elif c == close:
                depth -= 1
                if depth == 0:
                    yield text[start : i + 1]
                    break
        else:
            # Unterminated: attempt to close it (common when max_tokens truncates).
            yield _close_truncated(text[start:])


def _repair(blob: str) -> str:
    s = _TRAILING_COMMA.sub(r"\1", blob)
    s = s.replace("“", '"').replace("”", '"').replace("’", "'")
    s = re.sub(r"\bTrue\b", "true", s)
    s = re.sub(r"\bFalse\b", "false", s)
    s = re.sub(r"\bNone\b", "null", s)
    return s


def _close_truncated(s: str) -> str:
    stack: list[str] = []
    in_str = False
    esc = False
    for c in s:
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c in "{[":
            stack.append("}" if c == "{" else "]")
        elif c in "}]" and stack:
            stack.pop()
    out = s + ('"' if in_str else "")
    out = _TRAILING_COMMA.sub(r"\1", out.rstrip().rstrip(","))
    return out + "".join(reversed(stack))


def generate_structured(
    llm: LLMClient,
    *,
    system: str,
    user: str,
    schema: type[T],
    retries: int = 2,
    temperature: float = 0.0,
    max_tokens: int | None = 2048,
    role: Literal["worker", "judge"] = "worker",
    stage: str | None = None,
) -> T:
    messages = [Message("system", system), Message("user", user)]
    last_err = ""
    for attempt in range(retries + 1):
        result = llm.chat(
            messages, temperature=temperature, max_tokens=max_tokens, json_mode=True, role=role, stage=stage
        )
        try:
            data = extract_json(result.text)
            if isinstance(data, list) and _wants_object_with_single_list(schema):
                data = {_single_list_field(schema): data}
            return schema.model_validate(data)
        except (ValueError, ValidationError) as exc:
            last_err = _short_error(exc)
            log.info("structured output invalid for %s (attempt %d): %s", schema.__name__, attempt + 1, last_err)
            messages = messages[:2] + [
                Message("assistant", result.text[:4000]),
                Message(
                    "user",
                    "Your previous reply was not valid. Problem: "
                    f"{last_err}\nReply again with ONLY one valid JSON object that follows the required format. "
                    "No prose, no code fences.",
                ),
            ]
    raise StructuredOutputError(
        f"Model output did not match {schema.__name__} after {retries + 1} attempts", details={"error": last_err}
    )


def _short_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for e in exc.errors()[:5]:
            loc = ".".join(str(x) for x in e.get("loc", ()))
            parts.append(f"{loc}: {e.get('msg')}")
        return "; ".join(parts)
    return str(exc)[:300]


def _list_fields(schema: type[BaseModel]) -> list[str]:
    out = []
    for name, f in schema.model_fields.items():
        ann = str(f.annotation)
        if ann.startswith("list") or "List" in ann:
            out.append(name)
    return out


def _wants_object_with_single_list(schema: type[BaseModel]) -> bool:
    required = [n for n, f in schema.model_fields.items() if f.is_required()]
    lists = _list_fields(schema)
    return len(lists) == 1 and (not required or required == lists)


def _single_list_field(schema: type[BaseModel]) -> str:
    return _list_fields(schema)[0]
