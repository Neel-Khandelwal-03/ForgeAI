"""REST endpoints. Long-running work is queued on background workers; clients poll
``GET /api/runs/{run_id}`` for stage-by-stage status."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse

from app.api.deps import Services, optional_workspace, require_run_owner, require_workspace, services
from app.core.errors import Conflict, DocumentError, NotFound, ValidationFailed
from app.ingestion.extract import detect_file_type, extract, profile, sanitize_filename
from app.schemas.api import (
    ChatRequest, CreateAgentRequest, GenerateRequest, InterviewAnswerRequest, InterviewStartRequest, RunAccepted,
    RunStageRequest, WorkspaceCreate, WorkspaceCreated,
)

router = APIRouter()

ARTIFACT_NAMES = {
    "documents.json", "interview.json", "requirements.json", "requirements.md", "groundability.json", "groundability.md",
    "agent_v1.json", "agent_final.json", "generation_notes.json", "eval_dataset.json", "optimization_log.json", "report.json", "report.md",
}


def _accepted(run_id: str, status: str = "queued") -> RunAccepted:
    return RunAccepted(run_id=run_id, status=status, poll=f"/api/runs/{run_id}")


def _check_docs(svc: Services, ws: str, doc_ids: list[str]) -> None:
    for d in doc_ids:
        svc.repo.get_document(d, ws)  # raises NotFound / Forbidden


# ---- health & workspaces ----------------------------------------------------------------
@router.get("/health")
def health(request: Request):
    svc = services(request)
    s = svc.settings
    try:
        svc.repo.stats(None)
        db_ok = True
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "env": s.APP_ENV, "llm_provider": s.LLM_PROVIDER, "llm_model": s.LLM_MODEL,
            "judge_model": s.judge_model, "embedding_provider": s.EMBEDDING_PROVIDER, "storage": s.STORAGE_BACKEND,
            "vector_backend": s.VECTOR_BACKEND, "database": "ok" if db_ok else "unreachable"}


@router.get("/health/llm")
def health_llm(request: Request):
    return services(request).chat_llm.provider.healthcheck()


@router.post("/api/workspaces", response_model=WorkspaceCreated, status_code=201)
def create_workspace(body: WorkspaceCreate, request: Request):
    ws, secret = services(request).repo.create_workspace(body.name)
    return WorkspaceCreated(workspace_id=ws, token=f"{ws}.{secret}")


@router.get("/api/stats")
def stats(request: Request, ws: str | None = Depends(optional_workspace)):
    svc = services(request)
    out = svc.repo.stats(ws)
    out["recent_runs"] = svc.repo.list_runs(ws, limit=8)
    out["recent_agents"] = svc.repo.list_agents(ws, limit=8)
    return out


# ---- documents ----------------------------------------------------------------------------
@router.post("/api/documents/upload", status_code=201)
async def upload_documents(request: Request, files: list[UploadFile] = File(...), ws: str = Depends(require_workspace)):
    svc = services(request)
    s = svc.settings
    if not files:
        raise ValidationFailed("no files uploaded")
    if len(files) > s.MAX_FILES_PER_UPLOAD:
        raise ValidationFailed(f"at most {s.MAX_FILES_PER_UPLOAD} files per upload")
    out, errors = [], []
    for f in files:
        name = sanitize_filename(f.filename or "upload")
        data = await f.read(s.max_upload_bytes + 1)
        if len(data) > s.max_upload_bytes:
            errors.append({"filename": name, "error": f"larger than {s.MAX_UPLOAD_MB:g} MB"})
            continue
        try:
            ftype = detect_file_type(name, data)
            ext = await run_in_threadpool(extract, "pending", name, data)
            prof = profile(ext, len(data), data).model_dump()
        except DocumentError as exc:
            errors.append({"filename": name, "error": exc.message})
            continue
        rec = svc.repo.save_document(ws, name, ftype, data, prof)
        out.append({k: rec[k] for k in ("doc_id", "filename", "file_type", "size_bytes", "sha256")} | {"profile": rec["profile"]})
    if not out:
        raise DocumentError("no valid documents were uploaded", details={"errors": errors})
    return {"documents": out, "errors": errors}


@router.get("/api/documents")
def list_documents(request: Request, ws: str = Depends(require_workspace)):
    return {"documents": services(request).repo.list_documents(ws)}


# ---- factory runs ----------------------------------------------------------------------------
@router.post("/api/agents/create", response_model=RunAccepted, status_code=202)
def create_agent(body: CreateAgentRequest, request: Request, ws: str = Depends(require_workspace)):
    """Create a factory run. ``unattended=true`` runs the whole pipeline with default
    assumptions for interview questions; otherwise it stops after the interview."""
    svc = services(request)
    _check_docs(svc, ws, body.document_ids)
    run_id = svc.repo.create_run(ws, body.brief, body.document_ids, {"unattended": body.unattended, "require_approval": body.require_approval})
    if body.unattended:
        svc.jobs.submit(run_id, lambda: svc.factory.run_all(run_id, answers=body.answers))
    else:
        svc.jobs.submit(run_id, lambda: svc.factory.stage_interview(run_id))
    return _accepted(run_id)


@router.post("/api/interview/start", response_model=RunAccepted, status_code=202)
def interview_start(body: InterviewStartRequest, request: Request, ws: str = Depends(require_workspace)):
    svc = services(request)
    _check_docs(svc, ws, body.document_ids)
    run_id = svc.repo.create_run(ws, body.brief, body.document_ids, {"unattended": False, "require_approval": body.require_approval})
    svc.jobs.submit(run_id, lambda: svc.factory.stage_interview(run_id))
    return _accepted(run_id)


@router.post("/api/interview/answer", response_model=RunAccepted, status_code=202)
def interview_answer(body: InterviewAnswerRequest, request: Request, ws: str = Depends(require_workspace)):
    svc = services(request)
    run = require_run_owner(svc, body.run_id, ws)
    if run["status"] != "awaiting_input":
        raise Conflict(f"run is '{run['status']}', not awaiting interview answers")

    def job():
        _, ground = svc.factory.stage_requirements(body.run_id, body.answers)
        if body.auto_continue and not ground.blocking and not run["options"].get("require_approval"):
            svc.factory.run_all(body.run_id, start_at="generate")
    svc.jobs.submit(body.run_id, job)
    return _accepted(body.run_id, "running")


@router.post("/api/agents/generate", response_model=RunAccepted, status_code=202)
def generate(body: GenerateRequest, request: Request, ws: str = Depends(require_workspace)):
    svc = services(request)
    run = require_run_owner(svc, body.run_id, ws)
    if not svc.repo.has_artifact(body.run_id, "requirements.json"):
        raise Conflict("requirements are not ready yet; answer the interview first")
    if run["status"] == "running" or svc.jobs.is_active(body.run_id):
        raise Conflict("run is busy")

    def job():
        svc.factory.approve_requirements(body.run_id, body.requirements_edits)
        if body.auto_continue:
            svc.factory.stage_generate(body.run_id, force=body.force)
            svc.factory.run_all(body.run_id, start_at="eval_generate", force=body.force)
        else:
            svc.factory.stage_generate(body.run_id, force=body.force)
    svc.jobs.submit(body.run_id, job)
    return _accepted(body.run_id, "running")


def _stage_endpoint(svc: Services, run_id: str, ws: str, needs: str, fn):
    require_run_owner(svc, run_id, ws)
    if not svc.repo.has_artifact(run_id, needs):
        raise Conflict(f"prerequisite artifact '{needs}' is missing for this run")
    svc.jobs.submit(run_id, fn)
    return _accepted(run_id, "running")


@router.post("/api/evaluations/generate", response_model=RunAccepted, status_code=202)
def evaluations_generate(body: RunStageRequest, request: Request, ws: str = Depends(require_workspace)):
    svc = services(request)
    return _stage_endpoint(svc, body.run_id, ws, "agent_v1.json", lambda: svc.factory.stage_eval_generate(body.run_id))


@router.post("/api/evaluations/run", response_model=RunAccepted, status_code=202)
def evaluations_run(body: RunStageRequest, request: Request, ws: str = Depends(require_workspace)):
    svc = services(request)
    return _stage_endpoint(svc, body.run_id, ws, "eval_dataset.json", lambda: svc.factory.stage_evaluate(body.run_id))


@router.post("/api/agents/optimize", response_model=RunAccepted, status_code=202)
def optimize(body: RunStageRequest, request: Request, ws: str = Depends(require_workspace)):
    svc = services(request)
    return _stage_endpoint(svc, body.run_id, ws, "scorecard_iter0.json", lambda: svc.factory.stage_optimize(body.run_id))


@router.get("/api/runs")
def list_runs(request: Request, ws: str | None = Depends(optional_workspace), limit: int = Query(50, ge=1, le=200)):
    return {"runs": services(request).repo.list_runs(ws, limit)}


@router.get("/api/runs/{run_id}")
def get_run(run_id: str, request: Request, ws: str | None = Depends(optional_workspace)):
    svc = services(request)
    run = svc.repo.get_run(run_id, ws)
    run["artifacts"] = svc.repo.list_artifacts(run_id)
    run["job_active"] = svc.jobs.is_active(run_id)
    return run


@router.get("/api/runs/{run_id}/artifacts/{name}")
def get_artifact(run_id: str, name: str, request: Request, ws: str | None = Depends(optional_workspace)):
    svc = services(request)
    svc.repo.get_run(run_id, ws)  # access check
    allowed = name in ARTIFACT_NAMES or (name.startswith(("scorecard_iter", "agent_v")) and name.endswith((".json", ".md")) and "/" not in name)
    if not allowed:
        raise NotFound("unknown artifact")
    if name.endswith(".md"):
        return PlainTextResponse(svc.repo.load_artifact(run_id, name, text=True), media_type="text/markdown")
    return JSONResponse(svc.repo.load_artifact(run_id, name))


@router.get("/api/reports/{run_id}")
def get_report(run_id: str, request: Request, ws: str | None = Depends(optional_workspace), format: str = Query("json", pattern="^(json|md)$")):
    svc = services(request)
    svc.repo.get_run(run_id, ws)
    if not svc.repo.has_artifact(run_id, "report.json"):
        raise NotFound("the report for this run is not ready")
    if format == "md":
        return PlainTextResponse(svc.repo.load_artifact(run_id, "report.md", text=True), media_type="text/markdown",
                                 headers={"Content-Disposition": f'attachment; filename="forgeai_report_{run_id}.md"'})
    return JSONResponse(svc.repo.load_artifact(run_id, "report.json"))


# ---- agents ----------------------------------------------------------------------------------
@router.get("/api/agents")
def list_agents(request: Request, ws: str | None = Depends(optional_workspace)):
    return {"agents": services(request).repo.list_agents(ws)}


@router.get("/api/agents/{agent_id}")
def get_agent(agent_id: str, request: Request, ws: str | None = Depends(optional_workspace)):
    return services(request).repo.get_agent(agent_id, ws)


@router.post("/api/agents/{agent_id}/chat")
async def chat(agent_id: str, body: ChatRequest, request: Request, ws: str | None = Depends(optional_workspace)):
    svc = services(request)
    agent = svc.repo.get_agent(agent_id, ws)
    history = [t.model_dump() for t in body.history if t.role in ("user", "assistant")]

    def answer():
        rt = svc.runtime(agent["definition"])
        return rt.ask(body.message, history)

    resp = await run_in_threadpool(answer)
    data = resp.model_dump(exclude={"context_text"})
    data["agent"] = {"agent_id": agent_id, "name": agent["name"], "version": agent["version"], "tools": agent["tools"]}
    return data
