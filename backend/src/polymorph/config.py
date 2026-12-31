import json
import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, PositiveInt, SecretStr, model_validator

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseModel):
    data: Path = ROOT / "backend/data"
    database_url: str = ""
    app_env: str = "development"
    app_host: Literal["127.0.0.1"] = "127.0.0.1"
    app_port: PositiveInt = 8000
    allowed_origins: list[str] = ["http://localhost:5173"]
    workspace_root: Path | None = None
    retention: Literal["persistent", "session"] = "persistent"
    demo_mode: bool = False
    ai_provider: Literal["mock", "codex", "disabled"] = "disabled"
    verification_provider: Literal["mock", "http", "disabled"] = "disabled"
    mock_scenario: str = "success"
    enable_codex_provider: bool = False
    codex_binary: str = "codex"
    codex_model: str | None = None
    verification_base_url: str = "http://127.0.0.1:9000"
    verification_token: SecretStr = SecretStr("")
    verification_timeout_seconds: PositiveInt = 300
    ai_timeout_seconds: PositiveInt = 300
    max_concurrent_ai_jobs: PositiveInt = 1
    max_correction_attempts: int = 3
    max_candidates_per_module: PositiveInt = 3
    max_modules_per_demo_job: PositiveInt = 5
    max_ai_calls_per_job: PositiveInt = 12
    max_upload_mb: PositiveInt = 20
    max_extracted_mb: PositiveInt = 100
    max_files: PositiveInt = 1000
    max_source_mb: PositiveInt = 2

    @model_validator(mode="after")
    def validate_mode(self):
        if "*" in self.allowed_origins or self.max_correction_attempts < 0:
            raise ValueError("unsafe settings")
        if self.ai_provider == "codex" and (
            not self.enable_codex_provider
            or self.app_env != "development"
            or self.demo_mode
        ):
            raise ValueError("Codex requires private development opt-in")
        pair = (self.ai_provider, self.verification_provider)
        if "mock" in pair and (not self.demo_mode or pair != ("mock", "mock")):
            raise ValueError("mock pair requires demo mode")
        return self

    @property
    def url(self) -> str:
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        return self.database_url or f"sqlite:///{self.data.resolve()}/polymorph.db"

    @classmethod
    def load(cls):
        env = {**dotenv_values(ROOT / ".env"), **os.environ}
        values = {k: env[k.upper()] for k in cls.model_fields if k.upper() in env}
        if "allowed_origins" in values:
            values["allowed_origins"] = json.loads(str(values["allowed_origins"]))
        return cls.model_validate(values)
