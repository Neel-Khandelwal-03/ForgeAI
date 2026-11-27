"""Loader for the versioned prompt files in ``prompts/``.

Each file holds one or more named sections::

    === system ===
    You are ...
    === user ===
    Brief: {{brief}}

Placeholders use ``{{name}}`` so JSON examples with braces need no escaping.
Every prompt the factory sends to a model lives in these files (the assignment
requires the eval-generation prompts to be committed).
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
_SECTION = re.compile(r"^===\s*([\w\-.]+)\s*===\s*$", re.MULTILINE)
_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")


@lru_cache(maxsize=64)
def load_prompt_file(name: str) -> dict[str, str]:
    path = PROMPTS_DIR / f"{name}.txt"
    if not path.exists():
        raise FileNotFoundError(f"prompt file not found: {path}")
    text = path.read_text(encoding="utf-8")
    parts = _SECTION.split(text)
    sections: dict[str, str] = {}
    # parts = [preamble, name1, body1, name2, body2, ...]
    for i in range(1, len(parts), 2):
        sections[parts[i]] = parts[i + 1].strip("\n")
    if not sections:
        raise ValueError(f"prompt file {path} has no '=== section ===' headers")
    return sections


def render(name: str, section: str, /, **variables) -> str:
    sections = load_prompt_file(name)
    if section not in sections:
        raise KeyError(f"section '{section}' missing from prompts/{name}.txt")
    template = sections[section]

    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in variables:
            raise KeyError(f"prompt variable '{key}' not provided for {name}.{section}")
        return str(variables[key])

    return _VAR.sub(sub, template).strip()


def pair(name: str, prefix: str = "", /, **variables) -> tuple[str, str]:
    """Render the ``<prefix>system`` and ``<prefix>user`` sections of a prompt file."""
    sys_key = f"{prefix}system" if prefix else "system"
    user_key = f"{prefix}user" if prefix else "user"
    return render(name, sys_key, **variables), render(name, user_key, **variables)
