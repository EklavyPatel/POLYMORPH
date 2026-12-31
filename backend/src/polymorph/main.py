import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi import APIRouter, FastAPI, Header, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import reports
from .ai import TARGETS
from .config import Settings
from .db import Problem, Repo, Store, uid
from .hashing import digest
from .ingestion import MB, local, read, snapshot, upload
from .jobs import TERMINAL, Worker, enqueue, provider_identity
from .pipeline import rank
from .planning import Policy, Selection, current, module, plan


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Project(Input):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[\w .-]+$")
    ai_consent: bool = False


class Resource(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    created: str
    version: int
    status: str


class Overview(Resource):
    name: str
    ai_consent: bool
    snapshot_id: str | None
    assembly_id: str | None


class Page(BaseModel):
    items: list[dict[str, Any]]
    total: int
    offset: int


def page(r, name, limit, offset, **filters):
    return Page(
        items=r.rows(name, limit, offset, **filters),
        total=r.count(name, **filters),
        offset=offset,
    )


def create_app(settings: Settings | None = None):
    cfg = settings.model_copy() if settings else Settings.load()

    @asynccontextmanager
    async def lifespan(app):
        temporary = (
            TemporaryDirectory(prefix="polymorph-session-")
            if cfg.retention == "session"
            else None
        )
        if temporary:
            cfg.data = Path(temporary.name)
            cfg.database_url = ""
        db = Store(cfg.url)
        app.state.db = db
        worker = Worker(db, cfg)
        app.state.worker = worker
        worker.recover()
        task = asyncio.create_task(worker.run())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            db.engine.dispose()
            if temporary:
                temporary.cleanup()

    app = FastAPI(title="PolyMorph", version="1.0", lifespan=lifespan)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Last-Event-ID"],
        expose_headers=["X-Request-ID"],
    )

    def error(req, code, message):
        return JSONResponse(
            {"error": {"code": code, "message": message}, "request_id": req.state.id},
            status_code=code,
            headers={"X-Request-ID": req.state.id},
        )

    @app.middleware("http")
    async def guard(req: Request, call_next):
        req.state.id = uid()
        if not req.client or req.client.host not in {"127.0.0.1", "::1", "testclient"}:
            return error(req, 403, "Local clients only")
        if req.method == "POST":
            length = req.headers.get("content-length", "")
            if (
                not length.isascii()
                or not length.isdecimal()
                or "transfer-encoding" in req.headers
            ):
                return error(req, 411, "Content-Length required")
            limit = (
                cfg.max_upload_mb * MB + 65536
                if req.url.path.endswith("/upload")
                else 65536
            )
            if len(length) > 12 or int(length) > limit:
                return error(req, 413, "Request too large")
        if req.headers.get("origin") not in [
            None,
            *cfg.allowed_origins,
            "http://127.0.0.1:" + str(cfg.app_port),
            "http://localhost:" + str(cfg.app_port),
        ]:
            return error(req, 403, "Origin denied")
        try:
            res = await call_next(req)
        except Exception:  # noqa: BLE001 - sanitize provider and request boundaries
            res = error(req, 500, "Internal error")
        res.headers["X-Request-ID"] = req.state.id
        return res

    @app.exception_handler(HTTPException)
    async def http_error(req, exc):
        return error(req, exc.status_code, "Request rejected")

    @app.exception_handler(Problem)
    async def problem(req, exc):
        return error(req, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation(req, exc):
        return error(req, 422, "Invalid request fields")

    router = APIRouter(prefix="/api/v1")

    def transaction():
        return app.state.db.transaction()

    @router.get("/health")
    async def health() -> dict[str, str]:
        with transaction() as c:
            Repo(c).count("projects")
        return {"status": "ok"}

    @router.post("/projects", status_code=201)
    async def create(body: Project) -> Overview:
        with transaction() as c:
            return Overview(
                **Repo(c).put(
                    "projects",
                    dict(
                        **body.model_dump(),
                        snapshot_id=None,
                        assembly_id=None,
                        analysis_id=None,
                    ),
                )
            )

    @router.get("/projects")
    async def projects(
        limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)
    ) -> Page:
        with transaction() as c:
            return page(Repo(c), "projects", limit, offset)

    @router.get("/capabilities")
    async def capabilities() -> dict:
        return {
            "demo_mode": cfg.demo_mode,
            "targets": {
                k: {
                    "experimental": v.experimental,
                    "version": v.version,
                    "paths": v.paths,
                    "categories": v.categories,
                    "checks": v.checks,
                }
                for k, v in TARGETS.items()
            },
            "max_upload_mb": cfg.max_upload_mb,
            "max_ai_calls_per_job": cfg.max_ai_calls_per_job,
        }

    @router.get("/providers/status")
    async def providers() -> dict:
        w = app.state.worker

        async def status(provider):
            if not provider:
                return {"status": "disabled"}
            try:
                return await provider.health_check()
            except Exception:  # noqa: BLE001 - sanitize provider and request boundaries
                return {"status": "unavailable"}

        return {
            "ai": await status(w.ai),
            "verification": await status(w.verifier),
            "simulated": cfg.demo_mode,
        }

    @router.get("/projects/{id}")
    async def project(id: str) -> Overview:
        with transaction() as c:
            return Overview(**Repo(c).get("projects", id))

    @router.post("/projects/{id}/upload", status_code=201)
    async def ingest(id: str, file: UploadFile) -> Resource:
        with transaction() as c:
            Repo(c).get("projects", id)
        raw = await file.read(cfg.max_upload_mb * MB + 1)
        parsed = upload(cfg, file.filename or "", raw)
        with transaction() as c:
            return Resource(**snapshot(Repo(c), cfg, id, parsed))

    @router.post("/projects/{id}/local", status_code=201)
    async def register(id: str, body: Local) -> Resource:
        parsed = local(cfg, body.path)
        with transaction() as c:
            return Resource(**snapshot(Repo(c), cfg, id, parsed))

    @router.get("/projects/{id}/files")
    async def files(
        id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)
    ) -> Page:
        with transaction() as c:
            return page(
                Repo(c),
                "files",
                limit,
                offset,
                snapshots=current(Repo(c), id, "snapshot_id"),
            )

    @router.get("/projects/{id}/snapshots")
    async def snapshots(
        id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)
    ) -> Page:
        with transaction() as c:
            r = Repo(c)
            r.get("projects", id)
            return page(r, "snapshots", limit, offset, projects=id)

    @router.post("/projects/{id}/analyze", status_code=202)
    async def analyze(id: str) -> Job:
        with transaction() as c:
            return Job(**enqueue(Repo(c), cfg, id))

    @router.get("/projects/{id}/analysis")
    async def analysis(id: str) -> Resource:
        with transaction() as c:
            r = Repo(c)
            return Resource(**r.get("analyses", current(r, id, "analysis_id")))

    @router.get("/projects/{id}/graph")
    async def graph(id: str) -> Graph:
        return Graph(**(await analysis(id)).model_dump()["graph"])

    @router.get("/projects/{id}/modules")
    async def units(
        id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)
    ) -> Page:
        with transaction() as c:
            r = Repo(c)
            result = page(
                r, "modules", limit, offset, analyses=current(r, id, "analysis_id")
            )
            result.items = [read(cfg, x["artifact"]) for x in result.items]
            return result

    @router.get("/modules/{id}")
    async def detail(id: str) -> Module:
        with transaction() as c:
            return Module(**module(Repo(c), cfg, id))

    @router.get("/modules/{id}/impact")
    async def impact(id: str) -> dict:
        return (await detail(id)).impact

    @router.post("/projects/{id}/plans", status_code=201)
    async def create_plan(id: str, body: Selection) -> Plan:
        with transaction() as c:
            return Plan(**plan(Repo(c), cfg, id, body))

    @router.get("/plans/{id}")
    async def get_plan(id: str) -> Plan:
        with transaction() as c:
            return Plan(**Repo(c).get("plans", id))

    @router.post("/plans/{id}/approve")
    async def approve(id: str) -> Plan:
        with transaction() as c:
            r = Repo(c)
            obj = r.get("plans", id)
            if current(r, obj["projects"], "analysis_id") != obj["analyses"]:
                raise Problem("Stale plan", 409)
            return Plan(
                **(
                    obj
                    if obj["status"] == "APPROVED"
                    and obj.get("provider_hash") == digest(provider_identity(cfg))
                    else r.update(
                        "plans",
                        obj,
                        status="APPROVED",
                        provider_hash=digest(provider_identity(cfg)),
                    )
                )
            )

    @router.post("/plans/{id}/migrate", status_code=202)
    async def migrate(id: str) -> Job:
        with transaction() as c:
            r = Repo(c)
            return Job(**enqueue(r, cfg, r.get("plans", id)["projects"], id))

    @router.get("/jobs/{id}")
    async def job(id: str) -> Job:
        with transaction() as c:
            return Job(**Repo(c).get("jobs", id))

    @router.get("/migrations/{id}")
    async def migration(id: str) -> Job:
        with transaction() as c:
            return Job(**reports.migration(Repo(c), id))

    @router.post("/jobs/{id}/cancel")
    async def cancel(id: str) -> Job:
        with transaction() as c:
            return Job(**app.state.worker.control(Repo(c), id, "cancel"))

    @router.post("/jobs/{id}/resume", status_code=202)
    async def resume(id: str) -> Job:
        with transaction() as c:
            return Job(**app.state.worker.control(Repo(c), id, "resume"))

    @router.get(
        "/jobs/{id}/events",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def events(id: str, last_event_id: int = Header(0, ge=0)):
        await job(id)

        async def stream():
            last = last_event_id
            while True:
                with transaction() as c:
                    r = Repo(c)
                    rows = r.replay(id, last)
                    done = r.get("jobs", id)["status"] in TERMINAL
                for row in rows:
                    last = row["event_id"]
                    yield f"id: {last}\ndata: {Progress(**row).model_dump_json()}\n\n"
                if done and len(rows) < 100:
                    break
                await asyncio.sleep(0.25)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/migrations/{id}/candidates")
    async def candidates(id: str) -> Page:
        with transaction() as c:
            r = Repo(c)
            reports.migration(r, id)
            return page(r, "candidates", None, 0, jobs=id)

    @router.get("/candidates/{id}")
    async def candidate(id: str) -> Resource:
        with transaction() as c:
            r = Repo(c)
            obj = r.get("candidates", id)
            if obj.get("artifact") and obj["language"] != "original":
                obj["output"] = read(cfg, obj["artifact"])
            return Resource(**obj)

    @router.get("/candidates/{id}/diff")
    async def diff(id: str) -> dict:
        with transaction() as c:
            r = Repo(c)
            return reports.changes(r, cfg, r.get("candidates", id))

    @router.post("/candidates/{id}/retry", status_code=202)
    async def retry(id: str) -> Job:
        with transaction() as c:
            r = Repo(c)
            old = reports.migration(r, r.get("candidates", id)["jobs"], True)
            return Job(**enqueue(r, cfg, old["projects"], old["plan_id"], id))

    @router.get("/migrations/{id}/attempts")
    async def attempts(
        id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)
    ) -> Page:
        with transaction() as c:
            r = Repo(c)
            reports.migration(r, id)
            items = reports.attempts(r, id)
            return Page(
                items=items[offset : offset + limit], total=len(items), offset=offset
            )

    @router.get("/migrations/{id}/decisions")
    async def decisions(id: str) -> Page:
        with transaction() as c:
            r = Repo(c)
            reports.migration(r, id)
            return page(r, "decisions", None, 0, jobs=id)

    @router.post("/migrations/{id}/reevaluate")
    async def dry_run(id: str, body: Policy) -> Page:
        with transaction() as c:
            r = Repo(c)
            reports.migration(r, id, True)
            items = [
                rank(r, id, d["module_id"], body.checked())
                for d in r.rows("decisions", jobs=id)
            ]
            return Page(items=items, total=len(items), offset=0)

    @router.post("/migrations/{id}/assemble")
    async def assemble(id: str) -> Resource:
        with transaction() as c:
            return Resource(**reports.assemble(Repo(c), cfg, id))

    @router.post("/migrations/{id}/rollback")
    async def rollback(id: str) -> Resource:
        with transaction() as c:
            return Resource(**reports.rollback(Repo(c), id))

    @router.get(
        "/migrations/{id}/report",
        response_model=Report,
        responses={200: {"content": {"text/markdown": {}}}},
    )
    async def report(id: str, markdown: bool = False):
        with transaction() as c:
            data = reports.report(Repo(c), cfg, id)
        return (
            PlainTextResponse(reports.markdown(data), media_type="text/markdown")
            if markdown
            else data
        )

    @router.get(
        "/migrations/{id}/export",
        responses={200: {"content": {"application/zip": {}}}},
        response_class=Response,
    )
    async def export(id: str):
        with transaction() as c:
            data = reports.export(Repo(c), cfg, id)
        return Response(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": "attachment; filename=polymorph.zip"},
        )

    app.include_router(router)
    return app


class Report(BaseModel):
    model_config = ConfigDict(extra="allow")
    notice: str
    job: dict
    project: str
    snapshot: dict
    stats: dict
    modules: list[dict]
    plan: dict
    candidates: list[dict]
    attempts: list[dict]
    evidence: list[dict]
    decisions: list[dict]
    integration_status: str
    limitations: list[str]


class Local(Input):
    path: str = Field(min_length=1, max_length=512)


class Module(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    name: str
    interface: dict
    status: str
    impact: dict
    supported_targets: list[str]


class Plan(Resource):
    tasks: list[dict]
    mode: str
    preferences: dict


class Graph(BaseModel):
    nodes: list[dict]
    edges: list[dict]


class Job(Resource):
    kind: str
    simulated: bool
    projects: str
    snapshots: str
    ai_calls: int


class Progress(BaseModel):
    event_id: int
    job_id: str
    type: str
    stage: str
    message: str
    timestamp: str
    module_id: str | None = None
    language: str | None = None


app = create_app()
