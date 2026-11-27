"""High-level persistence operations used by the API, pipeline and CLI.

Structured records go to the database; documents, knowledge-base indexes and
large artifacts go to object storage. Every read is scoped to a workspace so
one user's documents, agents and reports are not visible to another.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, or_, select

from app.core.errors import Forbidden, NotFound
from app.storage.db import AgentRow, ArtifactRow, DocumentRow, RunRow, Workspace, session_scope
from app.storage.objects import ObjectStore, get_object_store

PUBLIC_WORKSPACE_ID = "ws_public_demo"
_run_locks: dict[str, threading.Lock] = {}
_run_locks_guard = threading.Lock()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _run_lock(run_id: str) -> threading.Lock:
    with _run_locks_guard:
        return _run_locks.setdefault(run_id, threading.Lock())


class Repository:
    def __init__(self, store: ObjectStore | None = None):
        self.store = store or get_object_store()

    # ---- workspaces ------------------------------------------------------------
    def create_workspace(self, name: str = "workspace", *, workspace_id: str | None = None, public: bool = False) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        ws_id = workspace_id or new_id("ws")
        with session_scope() as s:
            s.add(Workspace(id=ws_id, name=name[:120], token_hash=_hash_token(token), is_public=public))
        return ws_id, token

    def ensure_public_workspace(self) -> str:
        with session_scope() as s:
            if s.get(Workspace, PUBLIC_WORKSPACE_ID) is None:
                s.add(Workspace(id=PUBLIC_WORKSPACE_ID, name="Public demos", token_hash=_hash_token(secrets.token_hex(32)), is_public=True))
        return PUBLIC_WORKSPACE_ID

    def authenticate(self, workspace_id: str, token: str) -> bool:
        with session_scope() as s:
            ws = s.get(Workspace, workspace_id)
            return bool(ws) and hmac.compare_digest(ws.token_hash, _hash_token(token))

    def readable_workspaces(self, workspace_id: str | None) -> list[str]:
        ids = [PUBLIC_WORKSPACE_ID]
        if workspace_id:
            ids.append(workspace_id)
        return ids

    # ---- documents ---------------------------------------------------------------
    def save_document(self, workspace_id: str, filename: str, file_type: str, data: bytes, profile: dict, doc_id: str | None = None) -> dict:
        doc_id = doc_id or new_id("doc")
        key = f"docs/{workspace_id}/{doc_id}/{filename}"
        self.store.put_bytes(key, data)
        sha = hashlib.sha256(data).hexdigest()
        profile = {**profile, "doc_id": doc_id, "sha256": sha}
        with session_scope() as s:
            s.add(
                DocumentRow(
                    id=doc_id, workspace_id=workspace_id, filename=filename, file_type=file_type, size_bytes=len(data),
                    sha256=sha, storage_key=key, profile=profile,
                )
            )
        return {"doc_id": doc_id, "filename": filename, "file_type": file_type, "size_bytes": len(data), "sha256": sha, "storage_key": key, "profile": profile}

    def get_document(self, doc_id: str, workspace_id: str | None) -> dict:
        with session_scope() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None:
                raise NotFound(f"document {doc_id} not found")
            if row.workspace_id not in self.readable_workspaces(workspace_id):
                raise Forbidden("document belongs to another workspace")
            return {
                "doc_id": row.id, "filename": row.filename, "file_type": row.file_type, "size_bytes": row.size_bytes,
                "sha256": row.sha256, "storage_key": row.storage_key, "profile": row.profile, "workspace_id": row.workspace_id,
            }

    def load_document_bytes(self, doc: dict) -> bytes:
        return self.store.get_bytes(doc["storage_key"])

    def list_documents(self, workspace_id: str) -> list[dict]:
        with session_scope() as s:
            rows = s.scalars(select(DocumentRow).where(DocumentRow.workspace_id == workspace_id).order_by(DocumentRow.created_at.desc())).all()
            return [{"doc_id": r.id, "filename": r.filename, "file_type": r.file_type, "size_bytes": r.size_bytes} for r in rows]

    # ---- runs -------------------------------------------------------------------------
    def create_run(self, workspace_id: str, brief: str, document_ids: list[str], options: dict | None = None, run_id: str | None = None) -> str:
        run_id = run_id or new_id("run")
        with session_scope() as s:
            s.add(RunRow(id=run_id, workspace_id=workspace_id, brief=brief, document_ids=document_ids, options=options or {}, state={"events": [], "stages": {}}))
        return run_id

    def get_run(self, run_id: str, workspace_id: str | None = None, *, check_access: bool = True) -> dict:
        with session_scope() as s:
            row = s.get(RunRow, run_id)
            if row is None:
                raise NotFound(f"run {run_id} not found")
            if check_access and row.workspace_id not in self.readable_workspaces(workspace_id):
                raise Forbidden("run belongs to another workspace")
            return _run_dict(row)

    def update_run(self, run_id: str, *, status: str | None = None, stage: str | None = None, error: str | None = None,
                   agent_id: str | None = None, final_score: float | None = None, state_patch: dict | None = None,
                   event: str | None = None, stage_status: tuple[str, str, str] | None = None) -> dict:
        with _run_lock(run_id), session_scope() as s:
            row = s.get(RunRow, run_id)
            if row is None:
                raise NotFound(f"run {run_id} not found")
            state = dict(row.state or {})
            state.setdefault("events", [])
            state.setdefault("stages", {})
            if state_patch:
                state.update(state_patch)
            now = datetime.now(timezone.utc).isoformat()
            if event:
                state["events"] = (state["events"] + [{"at": now, "message": event}])[-200:]
            if stage_status:
                name, st, detail = stage_status
                stages = dict(state["stages"])
                entry = dict(stages.get(name, {}))
                entry.update({"status": st, "detail": detail, "updated_at": now})
                if st == "running" and "started_at" not in entry:
                    entry["started_at"] = now
                stages[name] = entry
                state["stages"] = stages
            row.state = state
            if status:
                row.status = status
            if stage:
                row.stage = stage
            if error is not None:
                row.error = error
            if agent_id:
                row.agent_id = agent_id
            if final_score is not None:
                row.final_score = final_score
            row.updated_at = datetime.now(timezone.utc)
            return _run_dict(row)

    def list_runs(self, workspace_id: str | None, limit: int = 50) -> list[dict]:
        with session_scope() as s:
            rows = s.scalars(
                select(RunRow).where(RunRow.workspace_id.in_(self.readable_workspaces(workspace_id))).order_by(RunRow.created_at.desc()).limit(limit)
            ).all()
            return [_run_dict(r, light=True) for r in rows]

    def mark_interrupted_runs(self) -> int:
        """After a restart, runs left in 'running' can never finish: say so honestly."""
        with session_scope() as s:
            rows = s.scalars(select(RunRow).where(RunRow.status.in_(["running", "queued"]))).all()
            for r in rows:
                r.status = "interrupted"
                r.error = "The server restarted while this run was in progress. Start the stage again to resume."
            return len(rows)

    # ---- artifacts ----------------------------------------------------------------------
    def save_artifact(self, run_id: str, name: str, obj, *, text: bool = False) -> str:
        key = f"runs/{run_id}/{name}"
        if text:
            self.store.put_text(key, obj)
            ctype = "text/markdown"
        else:
            self.store.put_json(key, obj)
            ctype = "application/json"
        with session_scope() as s:
            existing = s.scalars(select(ArtifactRow).where(ArtifactRow.run_id == run_id, ArtifactRow.name == name)).first()
            if existing is None:
                s.add(ArtifactRow(run_id=run_id, name=name, storage_key=key, content_type=ctype))
        return key

    def load_artifact(self, run_id: str, name: str, *, text: bool = False):
        key = f"runs/{run_id}/{name}"
        return self.store.get_text(key) if text else self.store.get_json(key)

    def has_artifact(self, run_id: str, name: str) -> bool:
        return self.store.exists(f"runs/{run_id}/{name}")

    def list_artifacts(self, run_id: str) -> list[str]:
        with session_scope() as s:
            return [r.name for r in s.scalars(select(ArtifactRow).where(ArtifactRow.run_id == run_id).order_by(ArtifactRow.id)).all()]

    # ---- agents ---------------------------------------------------------------------------
    def save_agent(self, workspace_id: str, definition: dict, *, run_id: str | None, status: str = "draft", final_score: float | None = None,
                   reassign: bool = False) -> None:
        agent_id = definition["agent_id"]
        self.store.put_json(f"agents/{agent_id}/v{definition['version']}.json", definition)
        with session_scope() as s:
            row = s.get(AgentRow, agent_id)
            if row is None:
                row = AgentRow(id=agent_id, workspace_id=workspace_id, run_id=run_id, name=definition["name"], definition=definition)
                s.add(row)
            if reassign:
                row.workspace_id = workspace_id
            row.name = definition["name"]
            row.description = definition.get("description", "")
            row.version = definition["version"]
            row.definition = definition
            row.status = status
            if final_score is not None:
                row.final_score = final_score

    def get_agent(self, agent_id: str, workspace_id: str | None, *, check_access: bool = True) -> dict:
        with session_scope() as s:
            row = s.get(AgentRow, agent_id)
            if row is None:
                raise NotFound(f"agent {agent_id} not found")
            if check_access and row.workspace_id not in self.readable_workspaces(workspace_id):
                raise Forbidden("agent belongs to another workspace")
            return _agent_dict(row, full=True)

    def list_agents(self, workspace_id: str | None, limit: int = 100) -> list[dict]:
        with session_scope() as s:
            rows = s.scalars(
                select(AgentRow).where(AgentRow.workspace_id.in_(self.readable_workspaces(workspace_id))).order_by(AgentRow.updated_at.desc()).limit(limit)
            ).all()
            return [_agent_dict(r) for r in rows]

    def stats(self, workspace_id: str | None) -> dict:
        ws = self.readable_workspaces(workspace_id)
        with session_scope() as s:
            n_agents = s.scalar(select(func.count()).select_from(AgentRow).where(AgentRow.workspace_id.in_(ws))) or 0
            n_runs = s.scalar(select(func.count()).select_from(RunRow).where(RunRow.workspace_id.in_(ws))) or 0
            n_done = s.scalar(select(func.count()).select_from(RunRow).where(RunRow.workspace_id.in_(ws), RunRow.status == "completed")) or 0
            avg = s.scalar(select(func.avg(RunRow.final_score)).where(RunRow.workspace_id.in_(ws), or_(RunRow.final_score.is_not(None))))
        return {"total_agents": int(n_agents), "total_runs": int(n_runs), "completed_runs": int(n_done), "avg_final_score": round(float(avg), 4) if avg is not None else None}


def _run_dict(r: RunRow, light: bool = False) -> dict:
    d = {
        "run_id": r.id, "workspace_id": r.workspace_id, "status": r.status, "stage": r.stage, "brief": r.brief,
        "document_ids": r.document_ids, "options": r.options, "error": r.error, "agent_id": r.agent_id,
        "final_score": r.final_score, "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }
    state = r.state or {}
    if light:
        d["stages"] = state.get("stages", {})
        d["summary"] = state.get("summary", {})
    else:
        d["state"] = state
    return d


def _agent_dict(r: AgentRow, full: bool = False) -> dict:
    d = {
        "agent_id": r.id, "name": r.name, "description": r.description, "version": r.version, "status": r.status,
        "final_score": r.final_score, "run_id": r.run_id, "workspace_id": r.workspace_id,
        "tools": [t.get("name") for t in (r.definition or {}).get("tools", [])],
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }
    if full:
        d["definition"] = r.definition
    return d
