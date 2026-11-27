"""Tokenisation and lexical utilities shared by BM25, the judge and validators."""

from __future__ import annotations

import re
import unicodedata

STOPWORDS = frozenset(
    """a an the and or but if then else of to in on at by for with without from into onto over under about as is are was
    were be been being am do does did done have has had having i me my we our you your he she it its they them their
    this that these those there here what which who whom whose when where why how can could should would will shall may
    might must not no nor so than too very just also only any all each every some such more most other own same both few
    s t up down out off again further once per via vs etc please tell know give get want need like let say said""".split()
)
_TOKEN = re.compile(r"[a-z0-9]+(?:[\-_/.][a-z0-9]+)*")
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?%?")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return text.replace("’", "'").replace("–", "-").replace("—", "-")


def tokenize(text: str, *, keep_stopwords: bool = False) -> list[str]:
    out: list[str] = []
    for tok in _TOKEN.findall(normalize(text)):
        parts = re.split(r"[\-_/.]", tok) if any(c in tok for c in "-_/.") else []
        for t in [tok, *parts]:
            if not t:
                continue
            if not keep_stopwords and (t in STOPWORDS or (len(t) == 1 and not t.isdigit())):
                continue
            out.append(_stem(t))
    return out


_SUFFIXES = ("ational", "ations", "ation", "ments", "ment", "ness", "ities", "ity", "ings", "ing", "ies", "ied", "ed", "es", "er", "ly", "al", "s")


def _stem(t: str) -> str:
    """Light suffix stripping (keeps numbers and codes intact): entitled/entitlement -> entitl."""
    if any(c.isdigit() for c in t) or len(t) <= 4:
        return t
    for suf in _SUFFIXES:
        if suf == "es" and t.endswith("es") and not t[:-2].endswith(("s", "x", "z", "ch", "sh")):
            suf = "s"  # leaves -> leave, not leav
        if t.endswith(suf) and len(t) - len(suf) >= 4:
            t = t[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
            break
    if t.endswith("e") and len(t) > 5:
        t = t[:-1]
    return t


def content_terms(text: str) -> set[str]:
    return set(tokenize(text))


def numbers_in(text: str) -> set[str]:
    """Normalised numeric tokens ("1,200" -> "1200", "12.50" -> "12.5")."""
    out = set()
    for m in _NUMBER.findall(text):
        n = m.replace(",", "").rstrip("%").lstrip("+")
        try:
            f = float(n)
        except ValueError:
            continue
        out.add(str(int(f)) if f == int(f) else str(round(f, 4)))
    return out


def term_coverage(needle: str, haystack: str) -> float:
    """Fraction of ``needle``'s content terms that occur in ``haystack``."""
    terms = content_terms(needle)
    if not terms:
        return 1.0
    hay = content_terms(haystack)
    return len(terms & hay) / len(terms)


def fuzzy_contains(quote: str, text: str, threshold: float = 0.8) -> bool:
    """True if ``quote`` appears in ``text`` verbatim or with >= threshold token overlap
    inside a window of similar length (tolerates whitespace/punctuation drift)."""
    q = normalize(quote).strip()
    if not q:
        return False
    t = normalize(text)
    squash = lambda s: re.sub(r"[^a-z0-9]+", " ", s).strip()  # noqa: E731
    if squash(q) and squash(q) in squash(t):
        return True
    q_tokens = tokenize(q, keep_stopwords=True)
    t_tokens = tokenize(t, keep_stopwords=True)
    if not q_tokens or not t_tokens:
        return False
    n = len(q_tokens)
    qset = set(q_tokens)
    best = 0.0
    window = max(n, int(n * 1.3))
    for i in range(0, max(1, len(t_tokens) - n + 1)):
        seg = set(t_tokens[i : i + window])
        best = max(best, len(qset & seg) / len(qset))
        if best >= threshold:
            return True
    return False
