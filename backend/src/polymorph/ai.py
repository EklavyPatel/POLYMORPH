"""Private single-worker providers. No commands originate from project inputs."""

import argparse
import asyncio
import json
import os
import re
import signal
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol

from .ai_targets import (
    PROMPT_VERSION,
    TARGETS,
    Candidate,
    ProviderError,
    build_prompt,
    validate_candidate,
    validate_scope,
)

__all__ = [
    "PROMPT_VERSION",
    "TARGETS",
    "AIProvider",
    "Candidate",
    "CodexCLIProvider",
    "MockAIProvider",
    "ProviderError",
    "validate_candidate",
]


class AIProvider(Protocol):
    async def generate_candidate(self, module: dict, target: str) -> Candidate: ...
    async def repair_candidate(
        self, module: dict, target: str, previous: Candidate, diagnostics: str
    ) -> Candidate: ...
    async def get_usage(self) -> dict[str, int]: ...
    async def cancel(self) -> None: ...
    async def health_check(self) -> dict: ...


class MockAIProvider:
    """Simulate the artifact lifecycle. Only translate trivial integer expressions."""

    async def generate_candidate(self, module: dict, target: str) -> Candidate:
        adapter = TARGETS[target]
        files = {p: "SIMULATED artifact only: " + p for p in adapter.paths}
        match = re.fullmatch(
            r"\s*int\s+(\w+)\s*\(\s*int\s+(\w+)\s*,\s*int\s+(\w+)\s*\)\s*\{\s*return\s+(\w+)\s*([-+*])\s*(\w+)\s*;\s*\}\s*",
            module["source"],
        )
        if target == "rust" and match:
            name, x, y, a, op, b = match.groups()
            if {a, b} <= {x, y}:
                files["src/lib.rs"] = (
                    f"// SIMULATED, bounded i32 inputs only\npub fn {name}({x}: i32, {y}: i32) -> i32 {{ {a} {op} {b} }}"
                )
        return Candidate.model_validate(
            {
                "schema_version": "1.0",
                "module_id": module["id"],
                "target_language": target,
                "files": [{"relative_path": p, "content": c} for p, c in files.items()],
                "interface": {
                    k: module.get("interface", {}).get(k, [])
                    for k in ("inputs", "outputs")
                },
                "dependencies": [],
                "assumptions": [],
                "known_limitations": ["Simulation only. May contain non-code."],
                "unsupported_features": [],
                "verification_requirements": list(adapter.checks),
                "migration_notes": ["SIMULATED ARTIFACT. Never compile or select."],
            }
        )

    async def repair_candidate(
        self, module: dict, target: str, previous: Candidate, diagnostics: str
    ) -> Candidate:
        new = previous.model_copy(deep=True)
        path = "proofs/Lib.antt" if target == "rattle" else TARGETS[target].paths[0]
        next(
            f for f in new.files if f.relative_path == path
        ).content += "\n// SIMULATED repair"
        return validate_candidate(new.model_dump_json(), module, target, previous)

    async def health_check(self) -> dict:
        return {"available": True, "simulated": True}

    async def cancel(self) -> None:
        # Mock generation has no persistent subprocess or background work.
        await asyncio.sleep(0)

    async def get_usage(self) -> dict[str, int]:
        return {}


DISABLE = (
    "apps",
    "plugins",
    "hooks",
    "shell_tool",
    "unified_exec",
    "browser_use",
    "computer_use",
    "image_generation",
    "view_image",
    "skill_mcp_dependency_install",
    "multi_agent_v2",
    "mcp_connection_sharing",
)


def arguments(model: str | None) -> list[str]:
    args = [
        "exec",
        "--ignore-user-config",
        "--ephemeral",
        "--skip-git-repo-check",
        "--no-read-memories",
        "--no-subagents",
        "--web-search",
        "disabled",
        "--sandbox",
        "read-only",
        "--json",
        "--output-schema",
        "schema.json",
        "--output-last-message",
        "answer.json",
    ]
    for feature in DISABLE:
        args.extend(["--disable", feature])
    if model:
        args.extend(["--model", model])
    return [*args, "-"]


async def _read(stream: asyncio.StreamReader) -> bytes:
    data = bytearray()
    while chunk := await stream.read(65536):
        data.extend(chunk)
        if len(data) > 1048576:
            raise ProviderError("PROVIDER_ERROR")
    return bytes(data)


async def _run(
    binary: str, args: list[str], prompt: bytes, cwd: Path, timeout: int
) -> tuple[int, bytes]:
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "LANG", "CODEX_HOME", "XDG_RUNTIME_DIR")
        if k in os.environ
    }
    proc = await asyncio.create_subprocess_exec(
        binary,
        *args,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdin and proc.stdout and proc.stderr
    readers = [
        asyncio.create_task(_read(stream)) for stream in (proc.stdout, proc.stderr)
    ]
    try:
        async with asyncio.timeout(timeout):
            proc.stdin.write(prompt)
            proc.stdin.close()
            stdout, stderr = await asyncio.gather(*readers)
            return await proc.wait(), stdout + b"\n" + stderr
    except BaseException:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        # Drain the pipes after stopping the group. A paused pipe can block wait().
        await asyncio.gather(*readers, return_exceptions=True)
        await asyncio.gather(
            proc.stdout.read(), proc.stderr.read(), return_exceptions=True
        )
        await proc.wait()
        raise


class CodexCLIProvider:
    def __init__(
        self, binary: str = "codex", timeout: int = 300, model: str | None = None
    ):
        self.binary = binary
        self.timeout = timeout
        self.model = model
        self._usage: dict[str, int] = {}
        self._active: asyncio.Task[Any] | None = None

    async def health_check(self) -> dict:
        try:
            with TemporaryDirectory(prefix="polymorph-auth-") as tmp:
                code, output = await _run(
                    self.binary,
                    ["login", "status"],
                    b"",
                    Path(tmp),
                    min(self.timeout, 10),
                )
                available = code == 0 and b"logged in using chatgpt" in output.lower()
        except (OSError, ProviderError):
            available = False
        return {
            "available": available,
            "simulated": False,
            "chatgpt_authenticated": available,
        }

    async def get_usage(self) -> dict[str, int]:
        return self._usage.copy()

    async def cancel(self) -> None:
        if self._active:
            self._active.cancel()

    async def generate_candidate(self, module: dict, target: str) -> Candidate:
        return await self._generate(module, target, None, "")

    async def repair_candidate(
        self, module: dict, target: str, previous: Candidate, diagnostics: str
    ) -> Candidate:
        return await self._generate(module, target, previous, diagnostics)

    async def _generate(
        self, module: dict, target: str, previous: Candidate | None, diagnostics: str
    ) -> Candidate:
        self._usage = {}
        prompt = build_prompt(module, target, previous, diagnostics)
        self._active = asyncio.current_task()
        try:
            if not (await self.health_check())["available"]:
                raise ProviderError("PROVIDER_ERROR")
            with TemporaryDirectory(prefix="polymorph-gen-") as tmp:
                root = Path(tmp)
                schema = TARGETS[target].schema(module["id"])
                (root / "schema.json").write_text(json.dumps(schema))
                code, events = await _run(
                    self.binary, arguments(self.model), prompt, root, self.timeout
                )
                self._record(events)
                if code:
                    if re.search(
                        rb"rate[ _-]?limit|usage limit|too many requests|\b429\b",
                        events,
                        re.IGNORECASE,
                    ):
                        raise ProviderError("RATE_LIMIT")
                    raise ProviderError("PROVIDER_ERROR")
                path = root / "answer.json"
                if (
                    path.is_symlink()
                    or not path.is_file()
                    or path.stat().st_size > 524288
                ):
                    raise ProviderError("INVALID_OUTPUT")
                candidate = validate_candidate(
                    path.read_text(encoding="utf8"), module, target, previous
                )
                validate_scope(candidate, module)
                return candidate
        except UnicodeError:
            raise ProviderError("INVALID_OUTPUT") from None
        except TimeoutError:
            raise
        except OSError:
            raise ProviderError("PROVIDER_ERROR") from None
        finally:
            self._active = None

    def _record(self, events: bytes) -> None:
        for line in events.splitlines():
            with suppress(ValueError, RecursionError):
                obj = json.loads(line)
                if (
                    isinstance(obj, dict)
                    and obj.get("type") == "turn.completed"
                    and isinstance(obj.get("usage"), dict)
                ):
                    for key in (
                        "input_tokens",
                        "cached_input_tokens",
                        "output_tokens",
                        "reasoning_output_tokens",
                    ):
                        value = obj["usage"].get(key)
                        if type(value) is int and value >= 0:
                            self._usage[key] = value


async def smoke() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate", action="store_true")
    mode.add_argument("--health", action="store_true")
    args = parser.parse_args()
    if (
        os.getenv("ENABLE_CODEX_PROVIDER") != "true"
        or os.getenv("APP_ENV") != "development"
        or os.getenv("APP_HOST") != "127.0.0.1"
    ):
        raise SystemExit("Enable private localhost development explicitly")
    provider = CodexCLIProvider(
        os.getenv("CODEX_BINARY", "codex"),
        int(os.getenv("AI_TIMEOUT_SECONDS", "300")),
        os.getenv("CODEX_MODEL"),
    )
    if args.generate:
        out = await provider.generate_candidate(
            {
                "id": "demo",
                "name": "identity",
                "source": "int identity(int x){return x;}",
                "interface": {"inputs": ["int x"], "outputs": ["int"]},
                "required_declarations": [],
            },
            "rust",
        )
        print("GENERATED_UNVERIFIED", len(out.files), await provider.get_usage())
    else:
        print(await provider.health_check())


if __name__ == "__main__":
    asyncio.run(smoke())
