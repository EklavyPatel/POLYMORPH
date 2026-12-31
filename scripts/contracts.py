"""Export wire schemas and example responses from a real in-process mock run."""

import asyncio
import json

from polymorph.ai import Candidate
from polymorph.config import ROOT
from polymorph.demo import demo
from polymorph.main import Progress, app
from polymorph.verification import Request, Result

folder = ROOT / "contracts"
for name, obj in [
    ("openapi", app.openapi()),
    ("progress-event.schema", Progress.model_json_schema()),
    ("migration-candidate.schema", Candidate.model_json_schema()),
    ("verification-request.schema", Request.model_json_schema()),
    ("verification-response.schema", Result.model_json_schema()),
]:
    (folder / (name + ".json")).write_text(
        json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    )
asyncio.run(demo(folder / "examples"))
