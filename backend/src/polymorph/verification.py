"""Versioned verifier protocol. Only the HTTP transport can return real evidence."""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import suppress
from typing import Annotated, Any, Literal, Protocol, Self
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .hashing import digest

Files = dict[str, str]
Identifier = Annotated[
    str,
    Field(pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$"),
]
Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=200)]
Notes = Annotated[list[Annotated[str, Field(max_length=2048)]], Field(max_length=50)]
Ratio = Annotated[float, Field(ge=0, le=1)]
Millis = Annotated[float, Field(ge=1e-9, le=86_400_000)]
Count = Annotated[int, Field(ge=0, le=10**9)]
CheckState = Literal[
    "passed",
    "failed",
    "partial",
    "not_requested",
    "not_evaluated",
    "unsupported",
    "unavailable",
    "timeout",
    "error",
]
Target = Literal["original", "rust", "blood", "rattle"]


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Limits(Wire):
    timeout_seconds: int = Field(default=120, gt=0, le=3600)
    memory_mb: int = Field(default=512, gt=0, le=16384)
    cpus: int = Field(default=1, gt=0, le=8)


class Benchmark(Wire):
    samples: int = Field(default=30, ge=1, le=10000)
    warmup: Count = 3
    include_boundary: Literal[True] = True


class Binding(Wire):
    schema_version: Literal["1.0"]
    request_id: Identifier
    project_id: Identifier
    module_id: Identifier
    candidate_id: Identifier
    attempt: int = Field(ge=0, lt=10**6)
    original_source_hash: Digest
    artifact_hash: Digest
    target_language: Target
    target_version: Label
    verification_scope: Literal["module", "whole_project"]
    contract_hash: Digest


class Request(Binding):
    interface: dict[str, Any]
    test_fixtures: list[Label] = Field(min_length=1, max_length=100)
    requested_checks: list[
        Literal[
            "compilation",
            "behavior",
            "performance",
            "safety",
            "interface",
            "integration",
            "formal_verification",
        ]
    ]
    resource_limits: Limits
    benchmark: Benchmark


class Compilation(Wire):
    status: CheckState
    duration_ms: Millis | None = None
    diagnostics: Notes = Field(default_factory=list)
    error_code: (
        Literal[
            "SYNTAX_ERROR",
            "TYPE_ERROR",
            "UNSUPPORTED_FEATURE",
            "INTERFACE_MISMATCH",
            "COMPILATION_FAILED",
        ]
        | None
    ) = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.error_code and self.status != "failed":
            raise ValueError("compilation error code without a failed compilation")
        return self


class Behavior(Wire):
    status: CheckState
    total: Count
    passed: Count
    failed: Count
    skipped: Count

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.passed + self.failed + self.skipped != self.total or (
            self.status == "passed" and (not self.total or self.passed != self.total)
        ):
            raise ValueError("inconsistent behavioral test counts")
        return self


class Performance(Wire):
    median_runtime_ms: Millis
    p95_runtime_ms: Millis
    peak_memory_bytes: int = Field(gt=0, le=2**50)
    sample_count: Count = Field(gt=0)
    uncertainty_fraction: Ratio
    boundary_overhead_ms: float = Field(ge=0)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (
            not self.boundary_overhead_ms
            <= self.median_runtime_ms
            <= self.p95_runtime_ms
        ):
            raise ValueError("inconsistent latency distribution")
        return self


class Formal(Wire):
    status: CheckState
    properties: Notes
    assumptions: Notes
    coverage: Ratio | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.status == "passed" and (
            not self.properties
            or not self.coverage
            or not all(prop.strip() for prop in self.properties)
        ):
            raise ValueError("missing proof scope")
        return self


class Safety(Wire):
    status: CheckState
    findings: Notes
    coverage: Ratio | None = None


class Environment(Wire):
    toolchain_version: Label
    hardware_id: Label
    configuration_hash: Digest
    fixture_hash: Digest


class Maintenance(Wire):
    """Counts for the integrated build under the configured review rubric."""

    extra_toolchains: Count
    extra_dependencies: Count
    extra_build_steps: Count
    reviewed_pass_fraction: Ratio


class Result(Binding):
    status: Literal["completed", "unavailable", "timeout", "unsupported", "error"]
    evidence_source: Literal["real", "simulated", "client"]
    compilation: Compilation
    behavior: Behavior
    performance: Performance | None = None
    formal_verification: Formal
    safety: Safety
    interface_status: CheckState
    integration_status: CheckState
    environment: Environment | None = None
    maintenance: Maintenance | None = None


class Verifier(Protocol):
    async def verify(
        self, request: Request, original: Files, files: Files
    ) -> Result: ...
    async def health_check(self) -> dict[str, Any]: ...
    async def capabilities(self) -> dict[str, Any]: ...


def make_request(
    project_id: str,
    module_id: str,
    candidate_id: str,
    attempt: int,
    original: Files,
    files: Files,
    target: str,
    interface: dict[str, Any],
    version: str,
) -> Request:
    checks = [
        "compilation",
        "behavior",
        "performance",
        "safety",
        "interface",
        "integration",
    ]
    if target == "rattle":
        checks.append("formal_verification")
    fixtures = ["module:" + module_id]
    return Request.model_validate(
        {
            "schema_version": "1.0",
            "request_id": str(uuid4()),
            "project_id": project_id,
            "module_id": module_id,
            "candidate_id": candidate_id,
            "attempt": attempt,
            "original_source_hash": digest(original),
            "artifact_hash": digest(files),
            "target_language": target,
            "target_version": version,
            "interface": interface,
            "test_fixtures": fixtures,
            "requested_checks": checks,
            "resource_limits": Limits(),
            "benchmark": Benchmark(),
            "verification_scope": "module",
            "contract_hash": digest([interface, fixtures]),
        }
    )


def validate_result(request: Request, result: Result, source: str) -> Result:
    if result.evidence_source != source or any(
        getattr(request, key) != getattr(result, key) for key in Binding.model_fields
    ):
        raise ValueError(
            "verification identity, scope, revision or provenance mismatch"
        )
    if (
        source == "real"
        and result.environment
        and "simulated"
        in (
            result.environment.hardware_id.lower(),
            result.environment.toolchain_version.lower(),
        )
    ):
        raise ValueError("simulation marker in live response")
    return result


def check_files(request: Request, original: Files, files: Files) -> None:
    if (
        request.original_source_hash != digest(original)
        or request.artifact_hash != digest(files)
        or request.contract_hash != digest([request.interface, request.test_fixtures])
    ):
        raise ValueError("verification payload hash mismatch")


def failure(result: Result) -> str | None:
    states = [
        result.status,
        result.compilation.status,
        result.behavior.status,
        result.interface_status,
        result.integration_status,
        result.safety.status,
        result.formal_verification.status,
    ]
    if result.safety.findings:
        return "SAFETY_VIOLATION"
    if "timeout" in states:
        return "VERIFICATION_TIMEOUT"
    if "unsupported" in states:
        return "UNSUPPORTED_FEATURE"
    if "unavailable" in states or "error" in states:
        return "ENVIRONMENT_ERROR"
    if result.compilation.status == "failed":
        return result.compilation.error_code or "COMPILATION_FAILED"
    if result.compilation.status != "passed":
        return "ENVIRONMENT_ERROR"
    if result.interface_status == "failed":
        return "INTERFACE_MISMATCH"
    if result.behavior.status == "failed" or result.integration_status == "failed":
        return "BEHAVIOR_MISMATCH"
    if result.formal_verification.status == "failed":
        return "PROOF_FAILED"
    if (
        result.safety.findings
        or any(state != "passed" for state in states[1:6])
        or (result.target_language == "rattle" and states[-1] != "passed")
    ):
        return "ENVIRONMENT_ERROR"
    return None


def empty_result(request: Request, status: str, source: str) -> Result:
    return Result.model_validate(
        {
            **request.model_dump(include=set(Binding.model_fields)),
            "status": status,
            "evidence_source": source,
            "compilation": {"status": "not_evaluated"},
            "behavior": {
                "status": "not_evaluated",
                "total": 0,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
            },
            "formal_verification": {
                "status": "not_requested",
                "properties": [],
                "assumptions": [],
            },
            "safety": {"status": "not_evaluated", "findings": []},
            "interface_status": "not_evaluated",
            "integration_status": "not_evaluated",
        }
    )


SCENARIOS = {
    "success",
    "compilation_failure",
    "behavior_mismatch",
    "missing_compiler",
    "timeout",
    "regression",
    "improved",
    "proof_failed",
    "proof_passed",
    "missing_measurements",
    "stale",
    "unsupported",
    "unavailable",
}


class MockVerificationProvider:
    """Synthetic fixtures for application tests. No compiler or proof tool runs."""

    def __init__(self, scenario: str = "success"):
        if scenario not in SCENARIOS:
            raise ValueError("unknown simulated verification scenario")
        self.scenario = scenario

    async def health_check(self) -> dict[str, Any]:
        return {
            "status": "unavailable" if self.scenario == "unavailable" else "ok",
            "simulated": True,
        }

    async def capabilities(self) -> dict[str, Any]:
        return {"targets": ["original", "rust", "blood", "rattle"], "simulated": True}

    async def verify(self, request: Request, original: Files, files: Files) -> Result:
        check_files(request, original, files)
        case = (
            self.scenario
            if request.target_language != "original" or self.scenario == "unavailable"
            else "success"
        )
        if case in {"timeout", "unsupported", "unavailable"}:
            return empty_result(request, case, "simulated")
        response = empty_result(request, "completed", "simulated")
        if case in {"missing_compiler", "compilation_failure"}:
            response.compilation = Compilation(
                status="failed" if case == "compilation_failure" else "unavailable",
                diagnostics=["simulated " + case],
            )
            return response
        response.compilation = Compilation(status="passed", duration_ms=150)
        bad = int(case == "behavior_mismatch")
        response.behavior = Behavior(
            status="failed" if bad else "passed",
            total=10,
            passed=10 - bad,
            failed=bad,
            skipped=0,
        )
        response.interface_status = response.integration_status = "passed"
        response.safety = Safety(status="passed", findings=[], coverage=1)
        response.environment = Environment(
            toolchain_version="simulated",
            hardware_id="simulated",
            configuration_hash=digest("simulation"),
            fixture_hash=digest(request.test_fixtures),
        )
        if case != "missing_measurements":
            ms = {"regression": 14, "improved": 7}.get(case, 10)
            response.performance = Performance(
                median_runtime_ms=ms,
                p95_runtime_ms=ms + 1,
                peak_memory_bytes=4096,
                sample_count=30,
                uncertainty_fraction=0.01,
                boundary_overhead_ms=0,
            )
        if request.target_language == "rattle" or case.startswith("proof_"):
            response.formal_verification = Formal(
                status="failed" if case == "proof_failed" else "passed",
                properties=["synthetic property"],
                assumptions=["simulation only"],
                coverage=1,
            )
        if case == "stale":
            response.attempt += 1
        return validate_result(request, response, "simulated")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate verification response key")
    return obj


def _validate_messages(result: Result) -> Result:
    # Do not persist raw workstation paths, secret fields or terminal escapes.
    messages = [
        *result.compilation.diagnostics,
        *result.safety.findings,
        *result.formal_verification.properties,
        *result.formal_verification.assumptions,
    ]
    if result.environment:
        messages.extend(
            (result.environment.hardware_id, result.environment.toolchain_version)
        )
    if any(
        re.search(
            r"(?i)(?:^|[\s=])(?:/|[A-Z]:\\)|\x1b|(?:bearer |password=|token=|api[_-]?key=|BEGIN .*PRIVATE KEY)",
            text,
        )
        for text in messages
    ):
        raise ValueError("unredacted verifier output")
    return result


class HTTPVerifier:
    def __init__(
        self,
        url: str,
        token: str,
        timeout: int,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        parsed = urlsplit(url)
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.scheme != "https"
            and not (
                parsed.scheme == "http"
                and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            )
        ):
            raise ValueError("use trusted HTTPS or local HTTP verifier")
        self.url = url.rstrip("/") + "/v1"
        self.timeout = timeout
        self.transport = transport
        self.headers = {"Accept-Encoding": "identity"}
        if token:
            self.headers["Authorization"] = "Bearer " + token

    async def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        async with (
            httpx.AsyncClient(
                transport=self.transport,
                trust_env=False,
                timeout=self.timeout,
                headers=self.headers,
            ) as client,
            client.stream(method, self.url + path, **kwargs) as response,
        ):
            response.raise_for_status()
            if response.status_code == 204:
                return {}
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("unexpected compressed verifier response")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 1024**2:
                    raise ValueError("oversize verification response")
            body = json.loads(data, object_pairs_hook=_unique_keys)
            if not isinstance(body, dict):
                raise ValueError("invalid verification response")  # noqa: TRY004 - malformed wire data
            return body

    async def health_check(self) -> dict[str, Any]:
        body = await asyncio.wait_for(self._call("GET", "/health"), self.timeout)
        return {"status": "ok" if body.get("status") == "ok" else "unavailable"}

    async def capabilities(self) -> dict[str, Any]:
        body = await asyncio.wait_for(self._call("GET", "/capabilities"), self.timeout)
        targets = body.get("targets")
        if not isinstance(targets, list) or any(
            name not in ("original", "rust", "blood", "rattle") for name in targets
        ):
            raise ValueError("invalid verifier capabilities")
        return {"targets": targets}

    async def verify(self, request: Request, original: Files, files: Files) -> Result:
        check_files(request, original, files)
        payload = json.dumps(
            {"request": request.model_dump(), "original": original, "files": files},
            ensure_ascii=False,
        ).encode()
        if len(payload) > 24 * 1024**2:
            raise ValueError("verification payload exceeds 24 MiB")
        tickets = "/verification-jobs"
        ticket = None
        try:
            async with asyncio.timeout(self.timeout):
                response = await self._call(
                    "POST",
                    tickets,
                    content=payload,
                    headers={
                        "Content-Type": "application/json",
                        "Idempotency-Key": request.request_id,
                    },
                )
                if "job_id" in response:
                    job = response["job_id"]
                    if not isinstance(job, str) or not re.fullmatch(
                        r"[a-zA-Z0-9_-]{1,100}", job
                    ):
                        raise ValueError("unsafe verification ticket")
                    ticket = tickets + "/" + job
                    while True:
                        response = await self._call("GET", ticket)
                        if response.get("status") not in ("queued", "running"):
                            break
                        await asyncio.sleep(0.5)
                return _validate_messages(
                    validate_result(request, Result.model_validate(response), "real")
                )
        except (asyncio.CancelledError, TimeoutError, httpx.TimeoutException) as exc:
            if ticket:
                with suppress(Exception):
                    await asyncio.wait_for(self._call("POST", ticket + "/cancel"), 2)
            if isinstance(exc, asyncio.CancelledError):
                raise
            return empty_result(request, "timeout", "client")
        except httpx.HTTPError:
            return empty_result(request, "unavailable", "client")
