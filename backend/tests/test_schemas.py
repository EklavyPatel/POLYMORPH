"""Contract drift must fail a test before a dashboard or verifier release."""

import json

from polymorph.ai import Candidate
from polymorph.config import ROOT
from polymorph.main import Progress, Report, app
from polymorph.verification import Request, Result


def test_schemas_match():
    root = ROOT / "contracts"
    assert json.loads((root / "openapi.json").read_bytes()) == app.openapi()
    for name, model in [
        ("migration-candidate", Candidate),
        ("progress-event", Progress),
        ("verification-request", Request),
        ("verification-response", Result),
    ]:
        assert (
            json.loads((root / (name + ".schema.json")).read_bytes())
            == model.model_json_schema()
        )
    report = Report.model_validate_json((root / "examples/report.json").read_bytes())
    assert report.job["simulated"] and report.notice.startswith("SIMULATED")
    assert all(
        Result.model_validate(data).evidence_source == "simulated"
        for data in report.evidence
    )
    for item in json.loads((root / "examples/progress.json").read_bytes()):
        assert Progress.model_validate(item).job_id == report.job["id"]
