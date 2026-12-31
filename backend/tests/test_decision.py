from uuid import uuid4

import pytest

from polymorph.decision import decide
from polymorph.verification import MockVerificationProvider, make_request


@pytest.fixture
async def pair():
    project, module = str(uuid4()), str(uuid4())
    results = {}
    for target in ("original", "rust"):
        original = {"add.c": "int add(int x){return x+1;}"}
        files = (
            original
            if target == "original"
            else {"src/lib.rs": "pub fn add(x:i32)->i32{x+1}"}
        )
        req = make_request(
            project, module, str(uuid4()), 1, original, files, target, {}, "test"
        )
        results[target] = await MockVerificationProvider("improved").verify(
            req, original, files
        )
    return results


def test_demo_isolation(pair):
    d = decide(pair)
    assert (
        d["selected"] == "original"
        and d["simulated_selection"] == "rust"
        and d["status"] == "SIMULATED"
    )
    pair["rust"].evidence_source = "real"
    assert decide(pair)["status"] == "INSUFFICIENT_EVIDENCE"


@pytest.fixture
def real_shape(pair):
    for item in pair.values():
        item.evidence_source = "real"
        item.environment.hardware_id = "test-fixture"
        item.environment.toolchain_version = "test-fixture"
    return pair


def test_ties_noise_and_threshold(real_shape):
    assert decide(real_shape)["selected"] == "rust"
    improved = real_shape["rust"].performance
    improved.uncertainty_fraction = 0.5
    assert decide(real_shape)["status"] == "INSUFFICIENT_EVIDENCE"
    improved.uncertainty_fraction = 0.01
    improved.median_runtime_ms = 9.4
    assert decide(real_shape)["selected"] == "original"
    assert decide(real_shape, threshold=0.02)["selected"] == "rust"
    real_shape["rust"].performance = real_shape["original"].performance
    assert decide(real_shape)["selected"] == "original"
    assert decide(real_shape) == decide(dict(reversed(list(real_shape.items()))))


def test_gates(real_shape):
    assert decide({})["status"] == "INSUFFICIENT_EVIDENCE"
    assert decide({"rust": real_shape["rust"]})["selected"] == "original"
    candidate = real_shape["rust"]
    candidate.safety.status = "failed"
    assert "rust" in decide(real_shape)["rejected"]
    candidate.safety.status = "passed"
    candidate.environment.hardware_id = "different"
    assert decide(real_shape)["status"] == "INSUFFICIENT_EVIDENCE"
    candidate.environment.hardware_id = "test-fixture"
    candidate.performance = None
    assert decide(real_shape)["status"] == "INSUFFICIENT_EVIDENCE"


def test_policy(real_shape):
    real_shape["rust"].performance.peak_memory_bytes = 8000
    assert decide(real_shape, "PERFORMANCE_FIRST")["selected"] == "rust"
    assert decide(real_shape, "MEMORY_FIRST")["selected"] == "original"
    assert decide(real_shape, "CUSTOM", {"memory": 100})["selected"] == "original"
    with pytest.raises(ValueError):
        decide(real_shape, "CUSTOM", {"energy": 1})
    with pytest.raises(ValueError):
        decide(real_shape, "CUSTOM", {"memory": float("nan")})
    with pytest.raises(ValueError):
        decide(real_shape, "CUSTOM", {"memory": -1})
    with pytest.raises(ValueError):
        decide(real_shape, threshold=-0.1)


def test_proof_required(real_shape):
    candidate = real_shape.pop("rust")
    real_shape["rattle"] = candidate
    candidate.target_language = "rattle"
    assert decide(real_shape)["selected"] == "original"
    candidate.formal_verification.status = "passed"
    candidate.formal_verification.coverage = 0.5
    candidate.formal_verification.properties = ["range"]
    assert decide(real_shape)["selected"] == "rattle"
    candidate.formal_verification.status = "failed"
    assert decide(real_shape)["selected"] == "original"


def test_missing_and_incompatible_evidence(real_shape):
    original = real_shape["original"]
    candidate = real_shape["rust"]
    assert (
        decide(real_shape, "CUSTOM", {"formal": 1})["status"] == "INSUFFICIENT_EVIDENCE"
    )
    candidate.safety.findings = ["unresolved"]
    assert decide(real_shape)["selected"] == "original"
    candidate.safety.findings = []
    candidate.interface_status = "failed"
    assert decide(real_shape)["rejected"]["rust"] == "INTERFACE_MISMATCH"
    candidate.interface_status = "passed"
    candidate.contract_hash = "f" * 64
    assert decide(real_shape)["selected"] == "original"
    candidate.contract_hash = original.contract_hash
    candidate.performance.sample_count = 5
    assert decide(real_shape)["selected"] == "original"
    candidate.performance.sample_count = 30
    original.environment = None
    assert decide(real_shape)["selected"] == "original"


def test_maintainability(real_shape):
    from polymorph.verification import Maintenance

    for result in real_shape.values():
        result.maintenance = Maintenance(
            extra_toolchains=0,
            extra_dependencies=0,
            extra_build_steps=0,
            reviewed_pass_fraction=1,
        )
    real_shape["rust"].maintenance.extra_toolchains = 1
    real_shape["rust"].maintenance.reviewed_pass_fraction = 0.5
    decision = decide(real_shape, "LOW_MAINTENANCE")
    assert decision["selected"] == "original"
    assert decision["maintenance"]["rust"]["extra_toolchains"] == 1


def test_artifact_identity(real_shape):
    real_shape["original"].artifact_hash = "0" * 64
    report = decide(real_shape)
    assert report["status"] == "INSUFFICIENT_EVIDENCE"
    assert not any(report["eligibility"].values())
