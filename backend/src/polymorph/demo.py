"""Offline reproducible walkthrough using the same ASGI endpoints as the dashboard."""

import asyncio
import io
import json
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from .config import ROOT, Settings
from .jobs import TERMINAL
from .main import create_app


def example(name="arithmetic"):
    base = ROOT / "examples/trusted-c-projects" / name
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p in sorted(base.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(base))
    return buf.getvalue()


async def wait(client, job):
    async with asyncio.timeout(20):
        while True:
            response = await client.get("jobs/" + job["id"])
            response.raise_for_status()
            current = response.json()
            if current["status"] in TERMINAL:
                return current
            await asyncio.sleep(0.05)


async def walkthrough(c, folder=None):
    async def post(path, **kwargs):
        res = await c.post(path, **kwargs)
        res.raise_for_status()
        return res.json()

    async def get(path):
        res = await c.get(path)
        res.raise_for_status()
        return res.json()

    pid = (await post("projects", json={"name": "Arithmetic", "ai_consent": True}))[
        "id"
    ]
    project = "projects/" + pid
    await post(project + "/upload", files={"file": ("math.zip", example())})
    analysis = await wait(c, await post(project + "/analyze"))
    assert analysis["status"] == "COMPLETED", analysis
    graph = await get(project + "/graph")
    assert graph["edges"]
    modules = (await get(project + "/modules"))["items"]
    module = next(m for m in modules if m["name"] == "add")
    plan = await post(
        project + "/plans",
        json={"mode": "manual", "module_ids": [module["id"]], "targets": ["rust"]},
    )
    await post("plans/" + plan["id"] + "/approve")
    job = await wait(c, await post("plans/" + plan["id"] + "/migrate"))
    assert job["status"] == "COMPLETED", job
    key = "migrations/" + job["id"]
    await post(key + "/assemble")
    report = await get(key + "/report")
    decision = report["decisions"][0]
    assert decision["selected"] == "original" and decision["simulated"]
    archive = await c.get(key + "/export")
    archive.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert "report.md" in z.namelist() and any(
            k.endswith("lib.rs") for k in z.namelist()
        )
        assert not any(".env" in k for k in z.namelist())
    events = await c.get("jobs/" + job["id"] + "/events")
    progress = [
        json.loads(s[6:]) for s in events.text.splitlines() if s.startswith("data: ")
    ]
    assert progress[-1]["stage"] == "COMPLETED"
    if folder:
        for name, obj in {
            "project": await get(project),
            "graph": graph,
            "module": module,
            "plan": plan,
            "progress": progress,
            "comparison": report["evidence"],
            "decision": decision,
            "report": report,
        }.items():
            (folder / (name + ".json")).write_text(
                json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
            )
    await post(key + "/rollback")
    assert (await get(project))["assembly_id"] is None
    return report


async def demo(folder=None):
    with TemporaryDirectory() as temp:
        app = create_app(
            Settings(
                data=Path(temp),
                ai_provider="mock",
                demo_mode=True,
                verification_provider="mock",
                mock_scenario="improved",
            )
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver/api/v1/",
            ) as c,
        ):
            data = await walkthrough(c, folder)
            print(data["notice"])
            print(data["stats"])
            print(
                "Simulated preference", data["decisions"][0].get("simulated_selection")
            )
            print("Export and rollback complete")


if __name__ == "__main__":
    asyncio.run(demo())
