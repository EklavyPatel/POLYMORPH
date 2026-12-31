"""Build portable previews. Assembly selection is an optimistic project pointer."""

import difflib
import io
import json
import zipfile

from .boundary import boundary
from .db import Problem
from .ingestion import read, save
from .pipeline import artifacts
from .planning import modules

BANNER = "SIMULATED EVIDENCE — NOT A VERIFIED MIGRATION"


def migration(r, key, complete=False):
    job = r.get("jobs", key)
    if not job["plan_id"]:
        raise Problem("Expected migration", 404)
    if complete and job["status"] not in {"COMPLETED", "PARTIALLY_COMPLETED"}:
        raise Problem("Migration not complete", 409)
    return job


def attempts(r, key):
    return [
        a
        for c in r.rows("candidates", jobs=key)
        for a in r.rows("attempts", candidates=c["id"])
    ]


def changes(r, cfg, c):
    job = migration(r, c["jobs"])
    aid = r.get("plans", job["plan_id"])["analyses"]
    m = modules(r, cfg, aid)[c["module_id"]]
    prev = m["source"]
    output = []
    if c["language"] != "original":
        for a in r.rows("attempts", candidates=c["id"]):
            if a.get("artifact"):
                data = artifacts(read(cfg, a["artifact"]))
                content = "\n".join(k + "\n" + v for k, v in sorted(data.items()))
                output.append(
                    {
                        "attempt": a["number"],
                        "diff": "\n".join(
                            difflib.unified_diff(
                                prev.splitlines(), content.splitlines(), lineterm=""
                            )
                        ),
                    }
                )
                prev = content
    return {"changes": output}


def assemble(r, cfg, key):
    job = migration(r, key, True)
    p = r.get("projects", job["projects"])
    if job["snapshots"] != p["snapshot_id"]:
        raise Problem("Snapshot changed", 409)
    if p["assembly_id"]:
        active = r.get("assemblies", p["assembly_id"])
        if active["jobs"] == key:
            return active
    selected = {}
    for d in r.rows("decisions", jobs=key):
        selected[d["module_id"]] = d["selected"]
    units = modules(r, cfg, r.get("plans", job["plan_id"])["analyses"])
    entries = {}
    for c in r.rows("candidates", jobs=key):
        mid = c["module_id"]
        if c["language"] == "original" or not c.get("artifact"):
            continue
        if job["simulated"] or (
            selected[mid] == c["language"] and c["status"] == "MODULE_VERIFIED"
        ):
            entries[c["id"]] = {
                "language": c["language"],
                "module_id": mid,
                "interface": units[mid]["interface"],
                "boundary": boundary(units[mid]["interface"]),
                "artifact": c["artifact"],
                "artifact_hash": c["artifact_hash"],
            }
    a = r.put(
        "assemblies",
        {
            "previous": p["assembly_id"],
            "status": "ASSEMBLED_UNVERIFIED",
            "snapshot_id": p["snapshot_id"],
            "entries": entries,
            "selected": selected,
            "simulated": job["simulated"],
            "requirements": [
                "Review interface and numeric bounds",
                "Supply isolated JSON adapter and build configuration",
                "Verify complete application externally",
            ],
        },
        jobs=key,
    )
    r.update("projects", p, assembly_id=a["id"])
    return a


def rollback(r, key):
    job = migration(r, key, True)
    p = r.get("projects", job["projects"])
    if not p["assembly_id"]:
        raise Problem("No active assembly", 409)
    a = r.get("assemblies", p["assembly_id"])
    if a["jobs"] != key:
        raise Problem("Assembly is not current", 409)
    r.update("projects", p, assembly_id=a["previous"])
    return r.put(
        "rollbacks",
        {"status": "ROLLED_BACK", "restored": a["previous"], "assembly_id": a["id"]},
        jobs=key,
    )


def report(r, cfg, key):
    job = migration(r, key, True)
    p = r.get("projects", job["projects"])
    plan = r.get("plans", job["plan_id"])
    analysis = r.get("analyses", plan["analyses"])
    units = modules(r, cfg, analysis["id"])
    runs = attempts(r, key)
    results = []
    for a in runs:
        if a.get("result_id"):
            evidence = r.get("results", a["result_id"])["evidence"]
            evidence["compilation"]["diagnostics"] = []
            evidence["safety"]["findings"] = []
            results.append(evidence)
    decisions = r.rows("decisions", jobs=key)
    replaced = {d["module_id"] for d in decisions if d["selected"] != "original"}
    assembly = r.one("assemblies", jobs=key)
    status = "GENERATED"
    if assembly:
        status = (
            assembly["status"] if p["assembly_id"] == assembly["id"] else "INACTIVE"
        )
        if r.one("rollbacks", jobs=key) and status == "INACTIVE":
            status = "ROLLED_BACK"
    data = {
        "notice": BANNER
        if job["simulated"]
        else "Whole-project integration unverified",
        "job": job,
        "project": p["name"],
        "snapshot": r.get("snapshots", job["snapshots"]),
        "stats": analysis["stats"],
        "diagnostics": analysis["diagnostics"],
        "modules": [
            {
                k: m[k]
                for k in ("id", "name", "category", "status", "blockers", "confidence")
            }
            for m in units.values()
        ],
        "plan": plan,
        "candidates": r.rows("candidates", jobs=key),
        "attempts": runs,
        "evidence": results,
        "decisions": decisions,
        "retained_original": sorted(units.keys() - replaced),
        "integration_status": status,
        "assembly": assembly,
        "limitations": [
            "Static metrics are approximate",
            "Module evidence cannot establish application correctness",
            "Diagnostics omitted from export",
        ],
    }
    obj = save(cfg, data)
    if not r.one("reports", jobs=key, digest=obj):
        r.put("reports", {"digest": obj}, jobs=key)
    return data


def markdown(data):
    return (
        "# PolyMorph migration report\n\n**"
        + data["notice"]
        + "**\n\nIntegration "
        + data["integration_status"]
        + "\n\n"
        + "\n".join(
            "- " + d["module_id"] + " → " + d["selected"] + " — " + d["reason"]
            for d in data["decisions"]
        )
        + "\n\n## Evidence and history\n\n"
        + "\n".join(
            "    " + s
            for s in json.dumps(data, indent=2, ensure_ascii=False).splitlines()
        )
    )


def export(r, cfg, key):
    data = report(r, cfg, key)
    a = data["assembly"]
    if data["integration_status"] != "ASSEMBLED_UNVERIFIED":
        raise Problem("Assemble first", 409)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.json", json.dumps(data, ensure_ascii=False))
        z.writestr("report.md", markdown(data))
        z.writestr("manifest.json", json.dumps(a))
        for path, content in read(cfg, data["snapshot"]["digest"]).items():
            z.writestr("original/" + path, content)
        for cid, item in a["entries"].items():
            prefix = ("simulation/" if a["simulated"] else "selected/") + cid + "/"
            z.writestr(prefix + "interface.json", json.dumps(item["interface"]))
            if item["boundary"]:
                z.writestr(prefix + "boundary.json", json.dumps(item["boundary"]))
            for path, content in artifacts(read(cfg, item["artifact"])).items():
                z.writestr(prefix + path, content)
    return buffer.getvalue()
