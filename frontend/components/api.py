"""Thin client for the ForgeAI backend. The backend URL comes from the BACKEND_URL
environment variable or Streamlit secrets - never hard-coded to localhost in production."""

from __future__ import annotations

import os

import httpx
import streamlit as st


def backend_url() -> str:
    url = os.getenv("BACKEND_URL")
    if not url:
        try:
            url = st.secrets.get("BACKEND_URL")  # type: ignore[attr-defined]
        except Exception:
            url = None
    return (url or "http://localhost:8000").rstrip("/")


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details or {}

    def friendly(self) -> str:
        if self.status == 0:
            return f"Cannot reach the backend at {backend_url()}. It may be starting up (free hosting sleeps when idle) - wait ~1 minute and retry."
        extra = ""
        errs = self.details.get("errors")
        if errs:
            extra = " " + "; ".join(f"{e.get('filename') or e.get('loc')}: {e.get('error') or e.get('msg')}" for e in errs[:5])
        return f"{self.message}{extra}"


def _headers() -> dict:
    token = st.session_state.get("token")
    return {"Authorization": f"Bearer {token}"} if token else {}


def request(method: str, path: str, *, timeout: float = 30.0, **kw):
    try:
        r = httpx.request(method, backend_url() + path, headers=_headers(), timeout=timeout, **kw)
    except httpx.HTTPError as exc:
        raise APIError(0, "unreachable", str(exc)) from exc
    if r.status_code >= 400:
        try:
            err = r.json().get("error", {})
        except Exception:
            err = {}
        raise APIError(r.status_code, err.get("code", "http_error"), err.get("message", f"HTTP {r.status_code}"), err.get("details"))
    ctype = r.headers.get("content-type", "")
    return r.json() if "json" in ctype else r.text


def get(path: str, **kw):
    return request("GET", path, **kw)


def post(path: str, **kw):
    return request("POST", path, **kw)


def ensure_workspace() -> str:
    if not st.session_state.get("token"):
        data = post("/api/workspaces", json={"name": "streamlit"})
        st.session_state["token"] = data["token"]
        st.session_state["workspace_id"] = data["workspace_id"]
    return st.session_state["token"]


@st.cache_data(ttl=30, show_spinner=False)
def health() -> dict | None:
    try:
        return httpx.get(backend_url() + "/health", timeout=8).json()
    except Exception:
        return None


def artifact(run_id: str, name: str):
    return get(f"/api/runs/{run_id}/artifacts/{name}")
