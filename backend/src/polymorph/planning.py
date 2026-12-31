"""Snapshot-bound analysis, conservative invalidation and deterministic plans."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .ai import TARGETS
from .config import ROOT
from .db import Problem, Repo
from .decision import policy_weights
from .hashing import digest
from .ingestion import SUFFIX, read, save


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    policy: Literal[
        "BALANCED",
        "PERFORMANCE_FIRST",
        "MEMORY_FIRST",
        "SAFETY_FIRST",
        "VERIFICATION_FIRST",
        "LOW_MAINTENANCE",
        "CUSTOM",
    ] = "BALANCED"
    weights: dict[str, float] | None = None
    threshold: float = Field(default=0.05, ge=0, le=1)

    def checked(self):
        try:
            policy_weights(self.policy, self.weights)
        except ValueError:
            raise Problem("Invalid policy weights")
        return self.model_dump(include={"policy", "weights", "threshold"})


class Selection(Policy):
    mode: Literal["manual", "automatic", "comparison"] = "automatic"
    module_ids: list[str] = Field(default_factory=list, max_length=100)
    targets: list[Literal["rust", "blood", "rattle"]] = Field(
        default_factory=list, max_length=3
    )
    include_dependencies: bool = False
    incremental: bool = False


def trusted(key: str) -> bool:
    folder_root = ROOT / "examples/trusted-c-projects"
    if not folder_root.is_dir():
        return False
    for folder in folder_root.iterdir():
        files = {
            p.relative_to(folder).as_posix(): p.read_text()
            for p in folder.rglob("*")
            if p.suffix in SUFFIX
        }
        if digest(files) == key:
            return True
    return False


def current(r: Repo, pid: str, field: str) -> str:
    key = r.get("projects", pid)[field]
    if not key:
        raise Problem("Project requires upload or analysis", 409)
    return key


def store_analysis(r, cfg, job, result):
    snap = r.get("snapshots", job["snapshots"])
    p = r.get("projects", job["projects"])
    old = snap["previous_analysis"]
    previous = (
        {x["module_id"]: x for x in r.rows("modules", analyses=old)} if old else {}
    )
    modules = {m["id"]: m for m in result.pop("modules")}
    allowed = trusted(snap["digest"])
    changed = set(previous) ^ set(modules)
    for k, m in modules.items():
        m["supported_targets"] = [
            t
            for t in m["supported_targets"]
            if m["category"] in TARGETS[t].categories and (t != "rattle" or allowed)
        ]
        context = [
            m["source_hash"],
            m.get("context_hash"),
            m["interface"],
            m["required_declarations"],
            m["dependencies"],
            m["status"],
        ]
        m["revision"] = digest(context)
        if previous.get(k, {}).get("revision") != m["revision"]:
            changed.add(k)
    affected = set(changed)
    for k, m in modules.items():
        if m["confidence"] == "LOW":
            affected.add(k)
        if k in changed or m["confidence"] == "LOW":
            affected.update(m["impact"]["affected_modules"])
    for k in changed:
        if k in previous:
            affected.update(previous[k]["affected"])
    analysis = r.put(
        "analyses",
        dict(
            **result,
            changed=sorted(changed),
            invalidated=sorted(affected),
            trusted_example=allowed,
            status="COMPLETED",
        ),
        snapshots=snap["id"],
    )
    for k, m in modules.items():
        deps = m["impact"]["downstream_dependencies"]
        m["fingerprint"] = digest(
            [
                m["revision"],
                sorted(modules[x]["revision"] for x in deps),
                snap["digest"] if k in affected and old and k not in changed else None,
            ]
        )
        m["invalidated"] = k in affected
        r.put(
            "modules",
            {
                "module_id": k,
                "digest": k,
                "artifact": save(cfg, m),
                "revision": m["revision"],
                "affected": m["impact"]["affected_modules"],
                "status": m["status"],
            },
            analyses=analysis["id"],
        )
        for dep in m["dependencies"]:
            r.put("dependencies", {"caller": k, "callee": dep}, analyses=analysis["id"])
    if p["snapshot_id"] == snap["id"]:
        r.update("projects", p, analysis_id=analysis["id"], status="ANALYZED")


def modules(r, cfg, aid):
    return {
        x["module_id"]: read(cfg, x["artifact"])
        for x in r.rows("modules", analyses=aid)
    }


def module(r, cfg, key):
    row = r.one("modules", digest=key)
    if not row:
        raise Problem("Unknown module", 404)
    a = r.get("analyses", row["analyses"])
    pid = r.get("snapshots", a["snapshots"])["projects"]
    if current(r, pid, "analysis_id") != a["id"]:
        raise Problem("Stale module", 409)
    return read(cfg, row["artifact"])


def plan(r, cfg, pid: str, selection: Selection):
    aid = current(r, pid, "analysis_id")
    a = r.get("analyses", aid)
    units = modules(r, cfg, aid)
    chosen = set(selection.module_ids)
    if not chosen <= units.keys():
        raise Problem("Unknown module selection")
    if selection.mode != "automatic" and not chosen:
        raise Problem("Select modules")
    if selection.mode == "manual" and len(selection.targets) != 1:
        raise Problem("Choose one target")
    if selection.mode == "automatic" and selection.targets:
        raise Problem("Use comparison for alternatives")
    if selection.include_dependencies:
        for k in list(chosen):
            chosen.update(units[k]["impact"]["downstream_dependencies"])
    targets: list[str] = list(selection.targets) or (
        ["rust"] if selection.mode == "automatic" else list(TARGETS)
    )
    tasks: list[dict] = []
    warnings = []
    for k in a["order"]:
        m = units[k]
        if chosen and k not in chosen or selection.incremental and not m["invalidated"]:
            continue
        langs = list(dict.fromkeys(t for t in targets if t in m["supported_targets"]))[
            : cfg.max_candidates_per_module
        ]
        if not langs:
            if k in chosen:
                raise Problem("Unsupported or blocked selection")
            warnings.append({"module_id": k, "reason": m["status"]})
            continue
        if len(tasks) >= cfg.max_modules_per_demo_job:
            if chosen:
                raise Problem("Module limit exceeded")
            warnings.append({"module_id": k, "reason": "MODULE_LIMIT"})
            continue
        tasks.append(
            {
                "module_id": k,
                "targets": langs,
                "affected": m["impact"]["affected_modules"],
                "dependencies": m["dependencies"],
            }
        )
    if not tasks:
        raise Problem("No eligible modules")
    obj = {
        "mode": selection.mode,
        "tasks": tasks,
        "warnings": warnings,
        "preferences": selection.checked(),
        "estimated_initial_calls": sum(len(t["targets"]) for t in tasks),
        "max_calls": cfg.max_ai_calls_per_job,
        "increased_cost": selection.mode == "comparison",
        "status": "PLANNED",
    }
    key = digest([aid, obj])
    return r.one("plans", digest=key) or r.put(
        "plans", dict(**obj, digest=key), analyses=aid, projects=pid
    )
