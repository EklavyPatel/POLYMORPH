import httpx
import pytest

from polymorph.config import Settings
from polymorph.db import Problem, Repo, Store
from polymorph.demo import example, wait
from polymorph.ingestion import read
from polymorph.jobs import Worker, enqueue, transition
from polymorph.main import create_app
from polymorph.verification import MockVerificationProvider


@pytest.fixture
async def client(tmp_path):
    app = create_app(
        Settings(
            data=tmp_path,
            demo_mode=True,
            ai_provider="mock",
            verification_provider="mock",
        )
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as c,
    ):
        c.base_url = "http://testserver/api/v1/"
        yield c


async def test_health(client):
    assert (await client.get("health")).json()["status"] == "ok"
    assert (await client.get("/projects")).json()["items"] == []
    assert (await client.post("projects", json={"name": "test"})).status_code == 201
    assert (await client.get("projects")).json()["total"] == 1


async def test_walkthrough(client):
    from polymorph.demo import walkthrough

    await walkthrough(client)


async def prepare(c, consent=True, source=None):
    pid = (
        await c.post("projects", json={"name": "Demo", "ai_consent": consent})
    ).json()["id"]
    path = "projects/" + pid
    file = ("lib.c", source) if source else ("a.zip", example())
    first = (await c.post(path + "/upload", files={"file": file})).json()
    assert first == (await c.post(path + "/upload", files={"file": file})).json()
    job = (await c.post(path + "/analyze")).json()
    assert (await wait(c, job))["status"] == "COMPLETED"
    return path, (await c.get(path + "/modules")).json()["items"]


async def approved(c, path, **body):
    res = await c.post(path + "/plans", json=body)
    res.raise_for_status()
    plan = "plans/" + res.json()["id"]
    assert (await c.post(plan + "/migrate")).status_code == 409
    assert (await c.post(plan + "/approve")).json()["status"] == "APPROVED"
    return plan


async def test_consent_and_errors(client):
    path, _units = await prepare(client, False)
    assert (
        await client.post(path + "/plans", json={"mode": "manual"})
    ).status_code == 422
    assert (
        await client.post(path + "/plans", json={"policy": "CUSTOM"})
    ).status_code == 422
    p = await approved(client, path)
    assert (await client.post(p + "/migrate")).status_code == 403
    assert (await client.post(path + "/local", json={"path": "."})).status_code == 403
    assert (await client.get("modules/missing")).status_code == 404
    assert (await client.get("projects?limit=0")).status_code == 422
    res = await client.post(
        "projects", headers={"origin": "https://bad.invalid"}, json={"name": "test"}
    )
    assert res.status_code == 403
    assert (await client.get("providers/status")).json()["simulated"]
    assert (await client.get("capabilities")).json()["targets"]["blood"]["experimental"]


async def test_comparison_and_retry(client):
    c = client
    path, units = await prepare(c)
    key = next(m["id"] for m in units if m["name"] == "add")
    assert (await c.get("modules/" + key + "/impact")).json()["direct_callers"]
    p = await approved(c, path, mode="comparison", module_ids=[key])
    assert (await c.get(p)).json()["estimated_initial_calls"] == 3
    job = (await c.post(p + "/migrate")).json()
    assert (await c.post(p + "/migrate")).json()["id"] == job["id"]
    assert (await wait(c, job))["status"] == "COMPLETED"
    base = "migrations/" + job["id"]
    assert (await c.get(base)).json()["ai_calls"] == 3
    decisions = (await c.get(base + "/decisions")).json()
    assert decisions["items"][0]["selected"] == "original"
    res = await c.post(
        base + "/reevaluate", json={"policy": "CUSTOM", "weights": {"runtime": 1}}
    )
    assert res.json()["items"][0]["preferences"]["policy"] == "CUSTOM"
    assert decisions == (await c.get(base + "/decisions")).json()
    assert (await c.get(base + "/export")).status_code == 409
    assert "SIMULATED EVIDENCE" in (await c.get(base + "/report?markdown=true")).text
    candidates = (await c.get(base + "/candidates")).json()["items"]
    assert len(candidates) == 4
    rust = "candidates/" + next(x["id"] for x in candidates if x["language"] == "rust")
    assert (await c.get(rust)).json()["output"]["files"]
    assert (await c.get(rust + "/diff")).json()["changes"]
    retry = (await c.post(rust + "/retry")).json()
    assert (await wait(c, retry))["ai_calls"] == 1
    replay = await c.get(
        "jobs/" + job["id"] + "/events", headers={"last-event-id": "99999"}
    )
    assert replay.text == ""


@pytest.mark.parametrize(
    "scenario,calls",
    [
        ("compilation_failure", 2),
        ("missing_compiler", 1),
        ("timeout", 1),
        ("stale", 1),
        ("behavior_mismatch", 2),
    ],
)
async def test_correction(client, scenario, calls):
    client._transport.app.state.worker.verifier = MockVerificationProvider(scenario)
    path, _units = await prepare(client, source="int add(int x,int y){return x+y;}")
    p = await approved(client, path)
    job = await wait(client, (await client.post(p + "/migrate")).json())
    assert job["status"] == "PARTIALLY_COMPLETED"
    assert job["ai_calls"] == calls
    base = "migrations/" + job["id"]
    assert (await client.get(base + "/attempts")).json()["total"] == calls + 1
    assert (await client.get(base + "/decisions")).json()["items"][0][
        "selected"
    ] == "original"


async def test_incremental(client):
    source = "int twice(int x){return x+x;}\nint four(int x){return twice(twice(x));}\nint noop(int x){return x;}"
    path, units = await prepare(client, source=source)
    cfg = client._transport.app.state.worker.cfg
    old = (await client.get(path + "/snapshots")).json()["items"][0]
    assert (await client.get(path + "/files")).json()["items"][0]["path"] == "lib.c"
    p = await approved(client, path)
    assert (await wait(client, (await client.post(p + "/migrate")).json()))[
        "status"
    ] == "COMPLETED"
    await client.post(
        path + "/upload", files={"file": ("lib.c", source.replace("x+x", "x+x+1"))}
    )
    assert read(cfg, old["digest"]) == {"lib.c": source}
    assert (await client.post(p + "/migrate")).status_code == 409
    await wait(client, (await client.post(path + "/analyze")).json())
    changed = (await client.get(path + "/analysis")).json()["invalidated"]
    assert {m["name"] for m in units if m["id"] in changed} == {"twice", "four"}
    p2 = await approved(client, path, incremental=True)
    assert len((await client.get(p2)).json()["tasks"]) == 2
    p3 = await approved(client, path)
    job = await wait(client, (await client.post(p3 + "/migrate")).json())
    assert job["ai_calls"] == 2


async def test_cancel_resume(client):
    path, _ = await prepare(client)
    p = await approved(client, path)
    job = (await client.post(p + "/migrate")).json()
    key = "jobs/" + job["id"]
    assert (await client.post(key + "/cancel")).json()["status"] == "CANCELLED"
    assert (await client.post(key + "/resume")).status_code == 202
    assert (await wait(client, job))["status"] == "COMPLETED"
    assert (await client.post(key + "/resume")).status_code == 409


def test_recovery_and_concurrency(tmp_path):
    cfg = Settings(data=tmp_path)
    db = Store(cfg.url)
    with db.transaction() as conn:
        r = Repo(conn)
        p = r.put("projects", {"name": "demo"})
        snap = r.put("snapshots", {}, projects=p["id"])
        r.update("projects", p, snapshot_id=snap["id"])
        with pytest.raises(Problem):
            r.update("projects", p, name="bad")
        job = enqueue(r, cfg, p["id"])
        transition(r, job, "ANALYZING")
    db.engine.dispose()
    db = Store(cfg.url)
    Worker(db, cfg).recover()
    with db.transaction() as conn:
        assert Repo(conn).get("jobs", job["id"])["status"] == "INTERRUPTED"
    db.engine.dispose()


async def test_api_schema(client):
    assert (await client.get("http://testserver/docs")).status_code == 200
    schema = (await client.get("http://testserver/openapi.json")).json()
    assert "/api/v1/jobs/{id}/events" in schema["paths"]
    assert (await client.post("projects", content=b"0" * 65537)).status_code == 413
    assert (await client.get("bad-route")).json()["error"]["code"] == 404


async def test_session_retention(tmp_path):
    cfg = Settings(data=tmp_path, retention="session")
    app = create_app(cfg)
    async with app.router.lifespan_context(app):
        directory = app.state.worker.cfg.data
        assert directory != tmp_path and directory.exists()
    assert not directory.exists() and tmp_path.is_dir()


def test_boundary():
    from polymorph.boundary import boundary, pack, unpack

    interface = boundary({"inputs": ["int x", "int y"], "outputs": ["int"]})
    assert unpack(interface, {"version": "1.0", "y": 1, "x": 2}) == [2, 1]
    assert pack(3) == {"version": "1.0", "result": 3}
    assert boundary({"inputs": ["char *str"], "outputs": ["int"]}) is None
    with pytest.raises(ValueError):
        unpack(interface, {"version": "1.0", "x": True, "y": 0})
    with pytest.raises(ValueError):
        pack(2**31)


async def test_budget(client):
    w = client._transport.app.state.worker
    w.cfg.max_ai_calls_per_job = 1
    path, _ = await prepare(client)
    p = await approved(client, path)
    job = await wait(client, (await client.post(p + "/migrate")).json())
    assert job["ai_calls"] == 1 and job["status"] == "PARTIALLY_COMPLETED"
    results = (await client.get("migrations/" + job["id"] + "/candidates")).json()[
        "items"
    ]
    assert any(x.get("failure") == "AI_CALL_LIMIT" for x in results)


async def test_unavailable_baseline_saves_calls(client):
    client._transport.app.state.worker.verifier = MockVerificationProvider(
        "unavailable"
    )
    path, _ = await prepare(client)
    p = await approved(client, path)
    job = await wait(client, (await client.post(p + "/migrate")).json())
    assert job["ai_calls"] == 0
    report = (await client.get("migrations/" + job["id"] + "/report")).json()
    assert all(
        d["status"] == "INSUFFICIENT_EVIDENCE" and d["simulated"]
        for d in report["decisions"]
    )


async def test_active_cancel_and_checkpoint(client):
    import asyncio

    w = client._transport.app.state.worker
    original = w.verifier
    entered = asyncio.Event()

    class BlockOnce:
        async def verify(self, request, files, artifacts):
            if request.target_language == "rust":
                entered.set()
                await asyncio.Event().wait()
            return await original.verify(request, files, artifacts)

    w.verifier = BlockOnce()
    path, _ = await prepare(client, source="int add(int x,int y){return x+y;}")
    p = await approved(client, path)
    job = (await client.post(p + "/migrate")).json()
    await asyncio.wait_for(entered.wait(), 3)
    route = "jobs/" + job["id"]
    await client.post(route + "/cancel")
    w.verifier = original
    await client.post(route + "/resume")
    done = await wait(client, job)
    assert done["ai_calls"] == 1 and done["status"] == "COMPLETED"


async def test_provider_approval(client):
    path, _ = await prepare(client)
    p = await approved(client, path)
    client._transport.app.state.worker.cfg.codex_model = "different"
    assert (await client.post(p + "/migrate")).status_code == 409
    assert (await client.post(p + "/approve")).status_code == 200


def test_providers_require_opt_in():
    with pytest.raises(ValueError):
        Settings(ai_provider="codex")
    with pytest.raises(ValueError):
        Settings(app_env="public", ai_provider="codex", enable_codex_provider=True)
    with pytest.raises(ValueError):
        Settings(ai_provider="mock", verification_provider="http", demo_mode=True)
