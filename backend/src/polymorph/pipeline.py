"""Generate, verify, repair and checkpoint a single module and language."""

import asyncio

from .ai import PROMPT_VERSION, TARGETS, Candidate
from .ai_targets import ProviderError
from .decision import decide
from .hashing import digest
from .ingestion import SECRET, read, save
from .verification import Request, Result, failure, make_request, validate_result

REPAIRABLE = {
    "SYNTAX_ERROR",
    "TYPE_ERROR",
    "INTERFACE_MISMATCH",
    "COMPILATION_FAILED",
    "BEHAVIOR_MISMATCH",
    "PROOF_FAILED",
}


def rank(r, jid, mid, preferences):
    results = {}
    missing = {}
    for c in r.rows("candidates", jobs=jid, digest=mid):
        if c.get("result_id"):
            stored = r.get("results", c["result_id"])
            req = r.get("requests", stored["requests"])
            attempt = r.get("attempts", req["attempts"])
            if (
                attempt["candidates"] != c["id"]
                or attempt["artifact_hash"] != c["artifact_hash"]
            ):
                raise ValueError("stale artifact")
            result = Result.model_validate(stored["evidence"])
            provenance = (
                "simulated"
                if c["simulated"]
                else "client"
                if result.evidence_source == "client"
                else "real"
            )
            results[c["language"]] = validate_result(
                Request.model_validate(req["payload"]), result, provenance
            )
        if c.get("failure"):
            missing[c["language"]] = c["failure"]
    decision = decide(results, **preferences)
    for language, reason in missing.items():
        decision["rejected"].setdefault(language, reason)
        decision["eligibility"][language] = False
    if r.get("jobs", jid)["simulated"]:
        decision["simulated"] = True
        decision["selected"] = "original"
    return dict(
        **decision,
        module_id=mid,
        digest=mid,
        failures=missing,
        preferences=preferences,
    )


def artifacts(obj):
    return {x["relative_path"]: x["content"] for x in obj["files"]}


class Pipeline:
    def __init__(self, worker, job, files):
        self.w = worker
        self.cfg = worker.cfg
        self.job = job
        self.files = files

    async def generate(self, module, target, previous, diagnostics):
        async with self.w.slots, asyncio.timeout(self.cfg.ai_timeout_seconds):
            if previous:
                return await self.w.ai.repair_candidate(
                    module, target, previous, diagnostics
                )
            return await self.w.ai.generate_candidate(module, target)

    async def run(self, m, target):
        mid = m["id"]
        jid = self.job["id"]
        original = target == "original"
        version = "source" if original else TARGETS[target].version
        cache_key = digest(
            [
                self.job["projects"],
                mid,
                m["fingerprint"],
                target,
                version,
                PROMPT_VERSION,
                self.job["provider_hash"],
            ]
        )
        with self.w.repo() as r:
            c = next(
                (
                    x
                    for x in r.rows("candidates", jobs=jid, digest=mid)
                    if x["language"] == target
                ),
                None,
            )
            if c and c.get("finished"):
                return not c.get("failure")
            if not c:
                c = r.put(
                    "candidates",
                    {
                        "module_id": mid,
                        "digest": mid,
                        "language": target,
                        "simulated": self.job["simulated"],
                        "experimental": target in ("blood", "rattle"),
                    },
                    jobs=jid,
                )
            history = r.rows("attempts", candidates=c["id"])
        interrupted = (
            history[-1]
            if history and history[-1]["status"] == "GENERATED_UNVERIFIED"
            else None
        )
        seen = {a.get("artifact_hash") for a in history if a is not interrupted}
        errors = {a.get("error_hash") for a in history}
        previous = None
        diagnostics = ""
        reason: str | None = "ATTEMPT_LIMIT"
        if history and not original and history[-1].get("artifact"):
            previous = Candidate.model_validate(read(self.cfg, history[-1]["artifact"]))
            diagnostics = history[-1].get("failure") or "Interrupted verification"
        for num in range(
            len(history) - int(bool(interrupted)), 1 + self.cfg.max_correction_attempts
        ):
            self.w.stage("CORRECTING" if num else "GENERATING")
            with self.w.repo() as r:
                job = r.get("jobs", jid)
                cached = (
                    r.one("attempts", digest=cache_key, status="ACCEPTED")
                    if not original
                    and not num
                    and not job["retry"]
                    and (self.cfg.codex_model or job["simulated"])
                    else None
                )
                if interrupted:
                    cached = interrupted
                call = not original and not cached
                if call and job["ai_calls"] >= self.cfg.max_ai_calls_per_job:
                    reason = "AI_CALL_LIMIT"
                    break
                if call:
                    r.update("jobs", job, ai_calls=job["ai_calls"] + 1)
                a = interrupted or r.put(
                    "attempts",
                    {
                        "number": num + 1,
                        "digest": cache_key,
                        "job_id": jid,
                        "language": target,
                        "module_id": mid,
                        "cached": bool(cached),
                        "usage": {},
                    },
                    candidates=c["id"],
                )
            try:
                usage = a["usage"]
                if original:
                    files = self.files
                    artifact = save(self.cfg, files)
                else:
                    if cached:
                        generated = Candidate.model_validate(
                            read(self.cfg, cached["artifact"])
                        )
                    else:
                        generated = await self.generate(
                            m, target, previous, diagnostics
                        )
                        usage = await self.w.ai.get_usage()
                    files = artifacts(generated.model_dump())
                    if (
                        any(SECRET.search(s) for s in files.values())
                        or generated.unsupported_features
                    ):
                        raise ProviderError("INVALID_OUTPUT")
                    artifact = save(self.cfg, generated.model_dump())
                    previous = generated
                request = make_request(
                    self.job["projects"],
                    mid,
                    c["id"],
                    num + 1,
                    self.files,
                    files,
                    target,
                    m["interface"],
                    version,
                )
                with self.w.repo() as r:
                    a = r.update(
                        "attempts",
                        a,
                        artifact=artifact,
                        artifact_hash=request.artifact_hash,
                        usage=usage,
                        status="GENERATED_UNVERIFIED",
                    )
                    c = r.update(
                        "candidates",
                        c,
                        artifact=artifact,
                        artifact_hash=request.artifact_hash,
                        result_id=None,
                        status="GENERATED_UNVERIFIED",
                    )
                    r.emit(
                        r.get("jobs", jid),
                        "candidate.generated",
                        message="Artifact prepared",
                        module_id=mid,
                        language=target,
                    )
                    if request.artifact_hash in seen:
                        raise ProviderError("REPEATED_ARTIFACT")
                    req = r.one("requests", attempts=a["id"]) or r.put(
                        "requests",
                        {"id": request.request_id, "payload": request.model_dump()},
                        attempts=a["id"],
                    )
                request = Request.model_validate(req["payload"])
                interrupted = None
                seen.add(request.artifact_hash)
                if target == "rattle" and not self.job["simulated"]:
                    raise ProviderError("SPECIFICATION_REVIEW_REQUIRED")
                self.w.stage("VERIFYING")
                result = await self.w.verifier.verify(request, self.files, files)
                reason = failure(result)
                diagnostics = (
                    str(reason) + "\n" + "\n".join(result.compilation.diagnostics)
                )[:4096]
                err = digest(diagnostics)
                with self.w.repo() as r:
                    res = r.put(
                        "results",
                        {"evidence": result.model_dump(), "status": result.status},
                        requests=req["id"],
                    )
                    a = r.update(
                        "attempts",
                        a,
                        status="REJECTED" if reason else "ACCEPTED",
                        failure=reason,
                        error_hash=err,
                        result_id=res["id"],
                    )
                    c = r.update("candidates", c, result_id=res["id"])
                if not reason or original or reason not in REPAIRABLE or err in errors:
                    break
                errors.add(err)
            except (ProviderError, TimeoutError, ValueError) as exc:
                reason = (
                    str(exc)
                    if isinstance(exc, ProviderError)
                    else "PROVIDER_ERROR"
                    if isinstance(exc, TimeoutError)
                    else "INVALID_EVIDENCE"
                )
                with self.w.repo() as r:
                    a = r.get("attempts", a["id"])
                    c = r.get("candidates", c["id"])
                    r.update("attempts", a, status="FAILED", failure=reason)
                if reason == "RATE_LIMIT" and num < self.cfg.max_correction_attempts:
                    await asyncio.sleep(min(2**num, 10))
                    continue
                if reason == "INVALID_OUTPUT" and num == 0:
                    continue
                break
        with self.w.repo() as r:
            status = (
                "GENERATED_UNVERIFIED"
                if reason == "SPECIFICATION_REVIEW_REQUIRED"
                else "FAILED"
                if reason
                else "SIMULATED"
                if self.job["simulated"]
                else "MODULE_VERIFIED"
            )
            r.update(
                "candidates",
                c,
                finished=True,
                failure=reason,
                status=status,
            )
        return not reason
