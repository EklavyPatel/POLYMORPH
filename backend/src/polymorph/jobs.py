"""Single-consumer persistent queue. Transactions do not cross await points."""

import asyncio
import logging
from contextlib import contextmanager
from enum import StrEnum

from .ai import CodexCLIProvider, MockAIProvider
from .analysis import analyze
from .config import Settings
from .db import Problem, Repo
from .hashing import digest
from .ingestion import read
from .pipeline import Pipeline, rank
from .planning import current, modules, store_analysis
from .verification import HTTPVerifier, MockVerificationProvider


class Stage(StrEnum):
    QUEUED = "QUEUED"
    ANALYZING = "ANALYZING"
    GENERATING = "GENERATING"
    CORRECTING = "CORRECTING"
    VERIFYING = "VERIFYING"
    SCORING = "SCORING"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"
    CANCELLED = "CANCELLED"


TERMINAL = {
    Stage.COMPLETED,
    Stage.PARTIALLY_COMPLETED,
    Stage.FAILED,
    Stage.INTERRUPTED,
    Stage.CANCELLED,
}


def transition(r, job, state, **changes):
    state = Stage(state)
    if job["status"] in TERMINAL and state != Stage.QUEUED:
        raise Problem("Job closed", 409)
    job = r.update("jobs", job, status=state, **changes)
    r.emit(job, "job." + state.lower(), message=state)
    return job


def provider_identity(cfg: Settings) -> list:
    return [
        cfg.ai_provider,
        cfg.verification_provider,
        cfg.codex_model,
        cfg.codex_binary,
        cfg.mock_scenario,
        cfg.verification_base_url,
    ]


def enqueue(r, cfg, pid, plan_id=None, retry=None):
    sid = current(r, pid, "snapshot_id")
    if plan_id:
        p = r.get("projects", pid)
        plan = r.get("plans", plan_id)
        if plan["status"] != "APPROVED" or plan["analyses"] != p["analysis_id"]:
            raise Problem("Approve a current plan", 409)
        if plan.get("provider_hash") != digest(provider_identity(cfg)):
            raise Problem("Provider changed. Approve again", 409)
        if not p["ai_consent"]:
            raise Problem("AI consent required", 403)
        if "disabled" in (cfg.ai_provider, cfg.verification_provider):
            raise Problem("Providers disabled", 503)
    providers = provider_identity(cfg)
    key = digest([sid, plan_id, retry, providers if plan_id else None])
    existing = r.one("jobs", digest=key)
    if existing:
        return existing
    job = r.put(
        "jobs",
        {
            "digest": key,
            "plan_id": plan_id,
            "retry": retry,
            "provider_hash": digest(providers),
            "simulated": cfg.demo_mode,
            "ai_calls": 0,
            "resumes": 0,
            "kind": "migration" if plan_id else "analysis",
            "status": "QUEUED",
        },
        projects=pid,
        snapshots=sid,
    )
    r.emit(job, "job.queued", message="Queued")
    return job


class Worker:
    def __init__(self, store, cfg: Settings):
        self.store = store
        self.cfg = cfg
        self.ai = (
            MockAIProvider()
            if cfg.ai_provider == "mock"
            else CodexCLIProvider(
                cfg.codex_binary, cfg.ai_timeout_seconds, cfg.codex_model
            )
            if cfg.ai_provider == "codex"
            else None
        )
        self.verifier = (
            MockVerificationProvider(cfg.mock_scenario)
            if cfg.verification_provider == "mock"
            else HTTPVerifier(
                cfg.verification_base_url,
                cfg.verification_token.get_secret_value(),
                cfg.verification_timeout_seconds,
            )
            if cfg.verification_provider == "http"
            else None
        )
        self.slots = asyncio.Semaphore(cfg.max_concurrent_ai_jobs)
        self.active: asyncio.Task | None = None
        self.key = ""

    @contextmanager
    def repo(self):
        with self.store.transaction() as c:
            yield Repo(c)

    def stage(self, state, **changes):
        with self.repo() as r:
            return transition(r, r.get("jobs", self.key), state, **changes)

    def recover(self):
        with self.repo() as r:
            for state in set(Stage) - TERMINAL - {Stage.QUEUED}:
                for job in r.rows("jobs", status=state):
                    transition(r, job, "INTERRUPTED")

    def control(self, r, key, action):
        job = r.get("jobs", key)
        if action == "cancel":
            if job["status"] in TERMINAL:
                return job
            if self.key == key and self.active:
                self.active.cancel()
            return transition(r, job, "CANCELLED")
        if job["status"] not in {"FAILED", "INTERRUPTED", "CANCELLED"}:
            raise Problem("Job cannot resume", 409)
        if current(r, job["projects"], "snapshot_id") != job["snapshots"]:
            raise Problem("Stale job", 409)
        return transition(r, job, "QUEUED", resumes=job["resumes"] + 1)

    async def run(self):
        while True:
            with self.repo() as r:
                jobs = r.rows("jobs", 1, status="QUEUED")
            if not jobs:
                await asyncio.sleep(0.15)
                continue
            self.key = jobs[0]["id"]
            self.stage("GENERATING" if jobs[0]["plan_id"] else "ANALYZING")
            self.active = asyncio.create_task(self.execute(jobs[0]))
            try:
                await self.active
            except asyncio.CancelledError:
                if (task := asyncio.current_task()) and task.cancelling():
                    with self.repo() as r:
                        job = r.get("jobs", self.key)
                        if job["status"] not in TERMINAL:
                            transition(r, job, "INTERRUPTED")
                    raise
            except Exception as exc:  # noqa: BLE001 - isolate failures at worker boundary
                logging.getLogger(__name__).error(
                    "Job %s failed (%s)", self.key, type(exc).__name__
                )
                self.stage("FAILED", error="Processing failed")
            finally:
                self.active = None

    async def parse(self, files, pid):
        from concurrent.futures import ThreadPoolExecutor

        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(analyze, files, pid)
            while not future.done():
                await asyncio.sleep(0.02)
            return future.result()
        finally:
            executor.shutdown(wait=False)

    async def execute(self, job):
        with self.repo() as r:
            snap = r.get("snapshots", job["snapshots"])
            pid = job["projects"]
            if current(r, pid, "snapshot_id") != snap["id"]:
                raise Problem("Stale")
        files = read(self.cfg, snap["digest"])
        if not job["plan_id"]:
            result = await self.parse(files, pid)
            with self.repo() as r:
                store_analysis(r, self.cfg, job, result)
            self.stage("COMPLETED")
            return
        with self.repo() as r:
            cfg = self.cfg
            if (
                job["provider_hash"] != digest(provider_identity(cfg))
                or not r.get("projects", pid)["ai_consent"]
            ):
                raise Problem("Configuration changed")
            plan = r.get("plans", job["plan_id"])
            units = modules(r, cfg, plan["analyses"])
            tasks = plan["tasks"]
            if job["retry"]:
                old = r.get("candidates", job["retry"])
                tasks = [
                    {
                        "module_id": old["module_id"],
                        "targets": [old["language"]]
                        if old["language"] != "original"
                        else [],
                    }
                ]
        pipeline = Pipeline(self, job, files)
        partial = False
        for item in tasks:
            mid = item["module_id"]
            for target in ["original", *item["targets"]]:
                await asyncio.sleep(0)
                if not await pipeline.run(units[mid], target):
                    partial = True
                    if target == "original":
                        break
            self.stage("SCORING")
            with self.repo() as r:
                if not r.one("decisions", jobs=self.key, digest=mid):
                    r.put(
                        "decisions",
                        rank(r, self.key, mid, plan["preferences"]),
                        jobs=self.key,
                    )
        self.stage("PARTIALLY_COMPLETED" if partial else "COMPLETED")
