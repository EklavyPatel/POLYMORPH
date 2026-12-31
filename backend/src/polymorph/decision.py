"""Deterministic comparison of current, request-validated module evidence."""

from __future__ import annotations

from math import isfinite
from typing import Any

from .verification import Result, failure

VERSION = "1.0"
METRICS = ("runtime", "safety", "memory", "formal", "maintainability", "compilation")
POLICIES = {
    "BALANCED": (30, 25, 15, 15, 10, 5),
    "PERFORMANCE_FIRST": (55, 15, 10, 10, 5, 5),
    "SAFETY_FIRST": (15, 50, 10, 15, 5, 5),
    "MEMORY_FIRST": (15, 15, 50, 10, 5, 5),
    "VERIFICATION_FIRST": (15, 20, 5, 50, 5, 5),
    "LOW_MAINTENANCE": (15, 20, 10, 10, 40, 5),
}
LOWER_BETTER = {"runtime", "memory", "compilation"}


def policy_weights(
    policy: str, weights: dict[str, float] | None = None
) -> dict[str, float]:
    if policy == "CUSTOM":
        if (
            not weights
            or weights.keys() - set(METRICS)
            or any(
                type(x) not in (int, float) or not isfinite(x) or x < 0 or x > 1e6
                for x in weights.values()
            )
            or not any(weights.values())
        ):
            raise ValueError("invalid policy weights")
        return {key: weights.get(key, 0) for key in METRICS}
    if policy not in POLICIES or weights is not None:
        raise ValueError("invalid policy")
    return dict(zip(METRICS, POLICIES[policy], strict=True))


def exclusion(name: str, item: Result, baseline: Result | None) -> str | None:
    if name != item.target_language:
        return "target mismatch"
    if item.evidence_source == "client":
        return failure(item) or "no verifier response"
    if not baseline:
        return "missing baseline"
    if baseline.artifact_hash != baseline.original_source_hash:
        return "original artifact differs from source"
    if baseline.evidence_source != item.evidence_source:
        return "mixed provenance"
    if any(
        getattr(baseline, key) != getattr(item, key)
        for key in (
            "project_id",
            "module_id",
            "original_source_hash",
            "contract_hash",
            "verification_scope",
        )
    ):
        return "incompatible subject or verification scope"
    if item.safety.findings:
        return "unresolved safety findings"
    if error := failure(item):
        return error
    env, reference = item.environment, baseline.environment
    if not env or not reference or not env.toolchain_version.strip():
        return "missing environment"
    if item.evidence_source == "real" and "simulated" in (
        env.hardware_id.lower(),
        env.toolchain_version.lower(),
    ):
        return "simulation marker"
    if not env.hardware_id.strip():
        return "missing hardware"
    if (
        env.hardware_id != reference.hardware_id
        or env.configuration_hash != reference.configuration_hash
        or env.fixture_hash != reference.fixture_hash
        or item.behavior.total != baseline.behavior.total
    ):
        return "incompatible environment or test suite"
    p = item.performance
    if not p:
        return "measurements unavailable"
    if p.sample_count < 30 or p.uncertainty_fraction > 0.10:
        return "insufficient repeatability"
    return None


def measurements(item: Result) -> dict[str, float]:
    p = item.performance
    assert p is not None
    values: dict[str, float] = {
        "runtime": p.median_runtime_ms,
        "memory": p.peak_memory_bytes,
    }
    optional = {
        "compilation": item.compilation.duration_ms,
        "safety": item.safety.coverage,
        "formal": item.formal_verification.coverage
        if item.formal_verification.status == "passed"
        else None,
        "maintainability": item.maintenance.reviewed_pass_fraction
        if item.maintenance
        else None,
    }
    values.update({k: v for k, v in optional.items() if v is not None})
    return values


def decide(
    results: dict[str, Result],
    policy: str = "BALANCED",
    weights: dict[str, float] | None = None,
    threshold: float = 0.05,
) -> dict[str, Any]:
    configured = policy_weights(policy, weights)
    if not 0 <= threshold <= 1:
        raise ValueError("invalid performance threshold")
    baseline = results.get("original")
    simulated = any(r.evidence_source == "simulated" for r in results.values())
    rejected: dict[str, str] = {}
    eligible: dict[str, dict[str, float]] = {}
    references = {}
    overhead = {}
    for target, item in sorted(results.items()):
        references[target] = {
            key: getattr(item, key)
            for key in (
                "request_id",
                "candidate_id",
                "attempt",
                "artifact_hash",
                "evidence_source",
            )
        }
        if issue := exclusion(target, item, baseline):
            rejected[target] = issue
            continue
        eligible[target] = measurements(item)
        overhead[target] = (
            item.performance.boundary_overhead_ms if item.performance else None
        )
    limitations = [
        "Module evidence cannot establish whole-project correctness.",
        "Review toolchain, dependency and maintenance costs before approving a change.",
    ]
    if simulated:
        limitations.insert(0, "SIMULATED EVIDENCE — NOT A VERIFIED MIGRATION")
    report: dict[str, Any] = {
        "selected": "original",
        "baseline": "original",
        "status": "INSUFFICIENT_EVIDENCE",
        "reason": "A comparable baseline and eligible alternative are required.",
        "policy": policy,
        "policy_version": VERSION,
        "weights": configured,
        "threshold": threshold,
        "confidence": "LOW",
        "human_approval_required": True,
        "limitations": limitations,
        "rejected": rejected,
        "eligibility": {key: key in eligible for key in sorted(results)},
        "evidence": references,
        "integration_overhead_ms": overhead,
        "simulated": simulated,
        "comparisons": eligible,
        "scores": {},
        "maintenance": {
            name: r.maintenance.model_dump()
            for name, r in sorted(results.items())
            if r.maintenance
        },
    }
    if len({r.evidence_source for r in results.values()} & {"simulated", "real"}) > 1:
        report["reason"] = "Mixed real and simulated evidence cannot be ranked."
        return report
    if "original" not in eligible or len(eligible) < 2 or not baseline:
        return report
    common = [
        metric
        for metric in METRICS
        if configured[metric] > 0 and all(metric in row for row in eligible.values())
    ]
    missing = [
        metric for metric in METRICS if configured[metric] > 0 and metric not in common
    ]
    if missing:
        limitations.append("Unavailable for common comparison: " + ", ".join(missing))
    if not common:
        report["reason"] = "No weighted evidence shared by all eligible candidates."
        return report
    total = sum(configured[k] for k in common)
    effective = {k: configured[k] / total for k in common}
    report["effective_weights"] = effective
    best = {
        k: min(v[k] for v in eligible.values()) for k in common if k in LOWER_BETTER
    }
    scores = report["scores"]
    for name, row in eligible.items():
        portions = {
            k: effective[k] * (best[k] / row[k] if k in best else row[k])
            for k in common
        }
        scores[name] = {
            "contributions": portions,
            "total": round(sum(portions.values()), 12),
        }
    winners = ["original"]
    gains = {}
    p0 = baseline.performance
    assert p0 is not None
    for name in eligible:
        if name == "original":
            continue
        p = results[name].performance
        assert p is not None
        lower_gain = 1 - p.median_runtime_ms * (1 + p.uncertainty_fraction) / (
            p0.median_runtime_ms * (1 - p0.uncertainty_fraction)
        )
        gains[name] = lower_gain
        if scores[name]["total"] <= scores["original"]["total"]:
            rejected[name] = "does not outscore original"
        elif lower_gain + 1e-12 < threshold and not any(
            scores[name]["contributions"][k] > scores["original"]["contributions"][k]
            for k in common
            if k != "runtime"
        ):
            rejected[name] = (
                "runtime improvement below integration threshold after uncertainty"
            )
        else:
            winners.append(name)
    chosen = max(winners, key=lambda name: scores[name]["total"])
    for alternative in winners:
        if alternative != chosen:
            rejected[alternative] = "lower rank after deterministic tie break"
    report.update(
        runtime_gain_lower_bound=gains,
        confidence="LOW" if simulated else "MODERATE",
        reason="No candidate clears both ranking and integration policy."
        if chosen == "original"
        else f"{chosen} has the highest eligible weighted score after integration checks.",
    )
    if simulated:
        report.update(status="SIMULATED", simulated_selection=chosen)
    else:
        report.update(
            status="RETAIN_ORIGINAL" if chosen == "original" else "RECOMMENDED",
            selected=chosen,
        )
    return report
