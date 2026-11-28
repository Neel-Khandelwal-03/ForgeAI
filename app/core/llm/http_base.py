"""Shared HTTP plumbing for remote providers: timeouts, retries, rate limits."""

from __future__ import annotations

import random
import re
import time

import httpx

from app.core.errors import LLMProviderError
from app.core.logging import get_logger

log = get_logger(__name__)

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


def post_with_retries(
    client: httpx.Client,
    url: str,
    *,
    json: dict,
    headers: dict | None = None,
    max_retries: int = 4,
    base_delay: float = 1.5,
    max_delay: float = 30.0,
    provider: str = "llm",
) -> httpx.Response:
    """POST with exponential backoff + jitter; honours ``Retry-After`` on 429."""
    last_error = "unknown error"
    for attempt in range(max_retries + 1):
        try:
            resp = client.post(url, json=json, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = f"{type(exc).__name__}"
            log.warning("%s request failed (%s), attempt %d/%d", provider, last_error, attempt + 1, max_retries + 1)
        else:
            if resp.status_code < 400:
                return resp
            if resp.status_code not in RETRYABLE_STATUS:
                # Non-retryable (bad request, auth). Surface a sanitized message.
                reason = _provider_message(resp)
                raise LLMProviderError(
                    f"{provider} rejected the request (HTTP {resp.status_code})" + (f": {reason}" if reason else ""),
                    details={"status": resp.status_code, "body": _safe_body(resp)},
                )
            last_error = f"HTTP {resp.status_code}"
            retry_after = _retry_after(resp)
            log.warning("%s returned %s, attempt %d/%d", provider, last_error, attempt + 1, max_retries + 1)
            if attempt < max_retries and retry_after is not None:
                time.sleep(min(retry_after, max_delay))
                continue
        if attempt < max_retries:
            delay = min(max_delay, base_delay * (2**attempt)) * (0.75 + random.random() / 2)
            time.sleep(delay)
    raise LLMProviderError(f"{provider} unavailable after {max_retries + 1} attempts ({last_error})")


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _provider_message(resp: httpx.Response) -> str:
    """The provider's own error message (e.g. 'model ... does not exist'), never key material."""
    if resp.status_code in (401, 403):
        return "authentication failed - check LLM_API_KEY"
    try:
        data = resp.json()
    except Exception:
        return ""
    err = data.get("error") if isinstance(data, dict) else None
    msg = err.get("message") if isinstance(err, dict) else (err if isinstance(err, str) else "")
    msg = str(msg or "")
    # redact anything that looks like a credential
    msg = re.sub(r"\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{16,}\b", "[redacted]", msg)
    return msg[:240]


def _safe_body(resp: httpx.Response) -> str:
    try:
        text = resp.text
    except Exception:  # pragma: no cover - defensive
        return ""
    return text[:6000]
