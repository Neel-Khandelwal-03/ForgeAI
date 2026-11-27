"""Object storage for files and large JSON artifacts.

``LocalObjectStore`` is for development; ``SupabaseObjectStore`` uses a
*private* Supabase Storage bucket through its REST API so uploaded documents
and generated artifacts survive Render restarts and redeploys.
"""

from __future__ import annotations

import json
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from urllib.parse import quote

import httpx

from app.core.config import Settings, get_settings
from app.core.errors import ForgeError, NotFound
from app.core.logging import get_logger

log = get_logger(__name__)


def _validate_key(key: str) -> str:
    key = key.replace("\\", "/").lstrip("/")
    parts = key.split("/")
    if not key or any(p in ("", ".", "..") for p in parts):
        raise ForgeError(f"invalid storage key: {key!r}")
    return key


class ObjectStore(ABC):
    @abstractmethod
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str: ...

    @abstractmethod
    def get_bytes(self, key: str) -> bytes: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def list(self, prefix: str) -> list[str]: ...

    def put_json(self, key: str, obj) -> str:
        return self.put_bytes(key, json.dumps(obj, indent=2, ensure_ascii=False, default=str).encode(), "application/json")

    def get_json(self, key: str):
        return json.loads(self.get_bytes(key).decode("utf-8"))

    def put_text(self, key: str, text: str, content_type: str = "text/markdown") -> str:
        return self.put_bytes(key, text.encode("utf-8"), content_type)

    def get_text(self, key: str) -> str:
        return self.get_bytes(key).decode("utf-8")


class LocalObjectStore(ObjectStore):
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, key: str) -> Path:
        p = (self.root / _validate_key(key)).resolve()
        if self.root not in p.parents and p != self.root:
            raise ForgeError("storage key escapes the storage root")
        return p

    def put_bytes(self, key, data, content_type="application/octet-stream"):
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        with self._lock:
            tmp.write_bytes(data)
            tmp.replace(p)
        return key

    def get_bytes(self, key):
        p = self._path(key)
        if not p.exists():
            raise NotFound(f"object not found: {key}")
        return p.read_bytes()

    def exists(self, key):
        return self._path(key).exists()

    def list(self, prefix):
        base = self._path(prefix) if prefix.strip("/") else self.root
        if not base.exists():
            return []
        return sorted(str(p.relative_to(self.root)).replace("\\", "/") for p in base.rglob("*") if p.is_file())


class SupabaseObjectStore(ObjectStore):
    """Supabase Storage via REST (private bucket, service-role key on the server only)."""

    def __init__(self, url: str, key: str, bucket: str, timeout_s: float = 60.0):
        self.base = url.rstrip("/") + "/storage/v1"
        self.bucket = bucket
        self._headers = {"Authorization": f"Bearer {key}", "apikey": key}
        self._client = httpx.Client(timeout=timeout_s)
        self._ensure_bucket()

    def _ensure_bucket(self) -> None:
        try:
            r = self._client.get(f"{self.base}/bucket/{self.bucket}", headers=self._headers)
            if r.status_code == 200:
                return
            r = self._client.post(
                f"{self.base}/bucket", headers=self._headers, json={"id": self.bucket, "name": self.bucket, "public": False}
            )
            if r.status_code not in (200, 201, 409):
                log.warning("could not create Supabase bucket %s: HTTP %s", self.bucket, r.status_code)
        except httpx.HTTPError as exc:
            log.warning("Supabase Storage unreachable at startup: %s", type(exc).__name__)

    def _url(self, key: str) -> str:
        return f"{self.base}/object/{self.bucket}/{quote(_validate_key(key))}"

    def put_bytes(self, key, data, content_type="application/octet-stream"):
        headers = {**self._headers, "Content-Type": content_type, "x-upsert": "true"}
        r = self._client.post(self._url(key), headers=headers, content=data)
        if r.status_code >= 400:
            raise ForgeError(f"storage upload failed (HTTP {r.status_code})")
        return key

    def get_bytes(self, key):
        r = self._client.get(self._url(key), headers=self._headers)
        if r.status_code in (400, 404):
            raise NotFound(f"object not found: {key}")
        if r.status_code >= 400:
            raise ForgeError(f"storage download failed (HTTP {r.status_code})")
        return r.content

    def exists(self, key):
        try:
            self.get_bytes(key)
            return True
        except NotFound:
            return False

    def list(self, prefix):
        prefix = prefix.strip("/")
        out: list[str] = []
        stack = [prefix]
        while stack:
            p = stack.pop()
            r = self._client.post(
                f"{self.base}/object/list/{self.bucket}", headers=self._headers, json={"prefix": p, "limit": 1000}
            )
            if r.status_code >= 400:
                break
            for item in r.json():
                name = f"{p}/{item['name']}" if p else item["name"]
                if item.get("id") is None:  # folder
                    stack.append(name)
                else:
                    out.append(name)
        return sorted(out)


_store: ObjectStore | None = None
_store_lock = threading.Lock()


def get_object_store(settings: Settings | None = None) -> ObjectStore:
    global _store
    with _store_lock:
        if _store is None:
            s = settings or get_settings()
            if s.STORAGE_BACKEND == "supabase":
                _store = SupabaseObjectStore(s.SUPABASE_URL, s.SUPABASE_KEY, s.SUPABASE_STORAGE_BUCKET)
            else:
                _store = LocalObjectStore(s.LOCAL_STORAGE_DIR)
        return _store


def set_object_store(store: ObjectStore | None) -> None:
    global _store
    _store = store
