import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from polymorph.verification import (
    HTTPVerifier,
    MockVerificationProvider,
    Request,
    Result,
    failure,
    make_request,
)

SOURCE = {"add.c": "int add(int a,int b){return a+b;}"}
FILES = {"src/lib.rs": "pub fn add(a:i32,b:i32)->i32{a+b}"}


def request():
    return make_request(
        str(uuid4()),
        str(uuid4()),
        str(uuid4()),
        1,
        SOURCE,
        FILES,
        "rust",
        {"name": "add"},
        "2024",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("compilation_failure", "COMPILATION_FAILED"),
        ("behavior_mismatch", "BEHAVIOR_MISMATCH"),
        ("missing_compiler", "ENVIRONMENT_ERROR"),
        ("timeout", "VERIFICATION_TIMEOUT"),
        ("regression", None),
        ("improved", None),
        ("proof_failed", "PROOF_FAILED"),
        ("proof_passed", None),
        ("missing_measurements", None),
        ("unsupported", "UNSUPPORTED_FEATURE"),
        ("unavailable", "ENVIRONMENT_ERROR"),
    ],
)
async def test_scenarios(scenario, error):
    result = await MockVerificationProvider(scenario).verify(request(), SOURCE, FILES)
    assert failure(result) == error and result.evidence_source == "simulated"


@pytest.mark.asyncio
async def test_mismatch():
    with pytest.raises(ValueError):
        await MockVerificationProvider("stale").verify(request(), SOURCE, FILES)
    with pytest.raises(ValueError):
        await MockVerificationProvider().verify(request(), SOURCE, {})
    req = request()
    result = await MockVerificationProvider().verify(req, SOURCE, FILES)
    for key, value in [
        ("performance", {"peak_memory_bytes": -2}),
        ("behavior", {"total": 44}),
    ]:
        raw = result.model_dump()
        raw[key].update(value)
        with pytest.raises(ValidationError):
            Result.model_validate(raw)


@pytest.mark.asyncio
async def test_http():
    req = request()
    result = (await MockVerificationProvider().verify(req, SOURCE, FILES)).model_dump(
        mode="json"
    )
    result.update(evidence_source="real")
    result["environment"].update(
        hardware_id="test-fixture", toolchain_version="test-fixture"
    )
    calls = []

    def handle(r):
        calls.append(str(r.url))
        assert r.headers.get("authorization") == "Bearer test"
        if r.method == "POST":
            payload = json.loads(r.content)
            assert payload["original"] == SOURCE and payload["files"] == FILES
            assert r.headers["Idempotency-Key"] == payload["request"]["request_id"]
            return httpx.Response(202, json={"job_id": "test"})
        if r.url.path.endswith("/test"):
            return httpx.Response(200, json=result)
        if r.url.path.endswith("/capabilities"):
            return httpx.Response(
                200, json={"targets": ["rust"], "internal": "do not expose"}
            )
        return httpx.Response(200, json={"status": "ok", "internal": "do not expose"})

    client = HTTPVerifier(
        "http://localhost:9000", "test", 2, transport=httpx.MockTransport(handle)
    )
    assert await client.health_check() == {"status": "ok"}
    assert await client.capabilities() == {"targets": ["rust"]}
    assert (await client.verify(req, SOURCE, FILES)).evidence_source == "real"
    result["compilation"]["diagnostics"] = ["/workspace/private.c"]
    with pytest.raises(ValueError):
        await client.verify(req, SOURCE, FILES)
    result["compilation"]["diagnostics"] = []
    result["attempt"] = 2
    with pytest.raises(ValueError):
        await client.verify(req, SOURCE, FILES)
    result.update(attempt=1, evidence_source="simulated")
    with pytest.raises(ValueError):
        await client.verify(req, SOURCE, FILES)
    assert len(calls) == 10


@pytest.mark.asyncio
async def test_remote_cancellation():
    calls = []
    polled = asyncio.Event()

    async def handle(r):
        calls.append(r.url.path)
        if r.method == "POST":
            return httpx.Response(202, json={"job_id": "ticket"})
        polled.set()
        await asyncio.sleep(3)

    client = HTTPVerifier(
        "http://localhost:9000", "", 1, transport=httpx.MockTransport(handle)
    )
    task = asyncio.create_task(client.verify(request(), SOURCE, FILES))
    await asyncio.wait_for(polled.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls[-1].endswith("/ticket/cancel")


def test_published_contracts():
    folder = Path(__file__).resolve().parents[2] / "contracts"
    for kind, model in [("request", Request), ("response", Result)]:
        assert (
            json.loads((folder / f"verification-{kind}.schema.json").read_text())
            == model.model_json_schema()
        )
        model.model_validate_json(
            (folder / "examples" / f"verification-{kind}.json").read_text()
        )


@pytest.mark.skipif(
    not os.getenv("POLYMORPH_CONTRACT_URL"), reason="opt-in external service"
)
@pytest.mark.asyncio
async def test_live_contract():
    client = HTTPVerifier(
        os.environ["POLYMORPH_CONTRACT_URL"], os.getenv("VERIFICATION_TOKEN", ""), 300
    )
    assert (await client.health_check())["status"] == "ok"
    assert "rust" in (await client.capabilities())["targets"]
    req = request()
    first = await client.verify(req, SOURCE, FILES)
    assert first.status == "completed"
    assert first == await client.verify(req, SOURCE, FILES)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(202, json={"job_id": "../../home"}),
        httpx.Response(200, json=[]),
        httpx.Response(200, content=b"x" * (1024**2 + 1)),
        httpx.Response(200, json={"invalid": "result"}),
    ],
)
async def test_bad_wire_data(response):
    client = HTTPVerifier(
        "http://localhost", "", 1, transport=httpx.MockTransport(lambda _: response)
    )
    with pytest.raises(ValueError):
        await client.verify(request(), SOURCE, FILES)


@pytest.mark.asyncio
async def test_unavailable_wire_service():
    with pytest.raises(ValueError):
        HTTPVerifier("http://example.org", "", 5)
    for response, expected in [
        (httpx.Response(503), "ENVIRONMENT_ERROR"),
        (httpx.ReadTimeout("deadline"), "VERIFICATION_TIMEOUT"),
    ]:

        def handle(_r, value=response):
            if isinstance(value, Exception):
                raise value
            return value

        client = HTTPVerifier(
            "https://example.org", "", 1, transport=httpx.MockTransport(handle)
        )
        result = await client.verify(request(), SOURCE, FILES)
        assert failure(result) == expected and result.evidence_source == "client"


@pytest.mark.asyncio
async def test_uploaded_example():
    folder = Path(__file__).resolve().parents[2] / "contracts/examples"
    data = json.loads((folder / "verification-upload.json").read_text())
    req = Request.model_validate(data["request"])
    result = await MockVerificationProvider().verify(
        req, data["original"], data["files"]
    )
    assert result == Result.model_validate_json(
        (folder / "verification-response.json").read_text()
    )
