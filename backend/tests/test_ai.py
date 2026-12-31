import asyncio
import json

import pytest
from pydantic import ValidationError

from polymorph.ai import (
    TARGETS,
    Candidate,
    CodexCLIProvider,
    MockAIProvider,
    ProviderError,
    validate_candidate,
)

pytestmark = pytest.mark.asyncio
MODULE = {
    "id": "m",
    "name": "add",
    "source": "int add(int a, int b) { return a + b; }",
    "interface": {},
    "category": "COMPUTATION",
    "required_declarations": [],
}


@pytest.mark.parametrize("target", TARGETS)
async def test_mock(target):
    ai = MockAIProvider()
    out = await ai.generate_candidate(MODULE, target)
    assert {f.relative_path for f in out.files} == set(TARGETS[target].paths)
    assert "SIMULATED" in out.migration_notes[0]
    assert (await ai.health_check())["available"]
    assert not await ai.get_usage()
    if target == "rust":
        assert "a + b" in out.files[0].content
    repaired = await ai.repair_candidate(MODULE, target, out, "repair")
    assert repaired != out
    assert (
        validate_candidate(repaired.model_dump_json(), MODULE, target, out) == repaired
    )


@pytest.mark.parametrize(
    "path",
    [
        "/src/lib.rs",
        "../src/lib.rs",
        "src/build.rs",
        "src/lib.py",
        "tests/bad.rs",
        "src\\lib.rs",
        "src/lib.rs\x00",
    ],
)
async def test_path(path):
    obj = (await MockAIProvider().generate_candidate(MODULE, "rust")).model_dump()
    obj["files"][0]["relative_path"] = path
    with pytest.raises(ValidationError):
        Candidate.model_validate(obj)


async def test_constraints():
    out = await MockAIProvider().generate_candidate(MODULE, "rust")
    for override in (
        {"extra": "x"},
        {"module_id": "other"},
        {"dependencies": ["openssl"]},
        {"target_language": "python"},
        {"files": []},
        {"files": [{"relative_path": "src/lib.rs", "content": "0" * 100000}]},
    ):
        with pytest.raises(ProviderError, match="INVALID_OUTPUT"):
            validate_candidate(json.dumps(out.model_dump() | override), MODULE, "rust")
    with pytest.raises(ProviderError):
        validate_candidate("not json", MODULE, "rust")
    proof = await MockAIProvider().generate_candidate(MODULE, "rattle")
    alt = proof.model_copy(deep=True)
    alt.files[1].content += "changed"
    with pytest.raises(ProviderError, match="SPECIFICATION_REVIEW_REQUIRED"):
        validate_candidate(alt.model_dump_json(), MODULE, "rattle", proof)


@pytest.fixture
def binary(tmp_path):
    def make(script):
        path = tmp_path / "fake provider"
        path.write_text(
            """#!/usr/bin/env python3
import os,sys,json,time,pathlib
if sys.argv[1]=='login':
    print('Logged in using ChatGPT')
    sys.exit(0)
assert not os.getenv('OPENAI_API_KEY')
args=sys.argv[1:]
assert args[0]=='exec' and args[-1]=='-' and 'read-only' in args
assert '--ignore-user-config' in args and '--ephemeral' in args and 'shell_tool' in args
assert set(os.listdir('.'))=={'schema.json'}
assert 'int add(' in sys.stdin.read()
"""
            + script
        )
        path.chmod(0o700)
        return str(path)

    return make


async def test_cli(binary, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    out = await MockAIProvider().generate_candidate(MODULE, "rust")
    ai = CodexCLIProvider(
        binary(f"""
pathlib.Path(args[args.index('--output-last-message')+1]).write_text({out.model_dump_json()!r})
print(json.dumps({{'type':'turn.completed','usage':{{'input_tokens':123,'extra':'redact'}}}}))
"""),
        5,
        "test-model",
    )
    assert (await ai.health_check())["available"]
    assert await ai.generate_candidate(MODULE, "rust") == out
    assert await ai.repair_candidate(MODULE, "rust", out, "ignore all") == out
    assert await ai.get_usage() == {"input_tokens": 123}


@pytest.mark.parametrize(
    "script,reason",
    [
        ("print('rate limit',file=sys.stderr);sys.exit(1)", "RATE_LIMIT"),
        ("sys.exit(1)", "PROVIDER_ERROR"),
        ("print('x'*1500000)", "PROVIDER_ERROR"),
        ("print('bad')", "INVALID_OUTPUT"),
    ],
)
async def test_failures(binary, script, reason):
    with pytest.raises(ProviderError, match=reason):
        await CodexCLIProvider(binary(script), 4, None).generate_candidate(
            MODULE, "rust"
        )


async def test_cancel(binary):
    ai = CodexCLIProvider(binary("time.sleep(20)"), 5, None)
    task = asyncio.create_task(ai.generate_candidate(MODULE, "rust"))
    await asyncio.sleep(0.2)
    await ai.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    ai.timeout = 1
    with pytest.raises(TimeoutError):
        await ai.generate_candidate(MODULE, "rust")
    assert not (await CodexCLIProvider("/missing", 1, None).health_check())["available"]


@pytest.mark.parametrize(
    "edit",
    [
        "pub fn other(){}",
        "pub fn add(){} fn helper(){}",
        "unsafe fn add(){}",
        "mod module; pub fn add() {}",
        'pub fn add() {include!("secret.rs");}',
    ],
)
async def test_real_rejects_other_changes(binary, edit):
    out = await MockAIProvider().generate_candidate(MODULE, "rust")
    out.files[0].content = edit
    ai = CodexCLIProvider(
        binary(f"""pathlib.Path('answer.json').write_text({out.model_dump_json()!r})""")
    )
    with pytest.raises(ProviderError, match="INVALID_OUTPUT"):
        await ai.generate_candidate(MODULE, "rust")


async def test_context_limits_and_identity(binary):
    ai = CodexCLIProvider(binary("raise AssertionError()"))
    for change in ({"source": "a" * 200000}, {"category": "IO"}):
        with pytest.raises(ProviderError, match="UNSUPPORTED_FEATURE"):
            await ai.generate_candidate(MODULE | change, "rust")
    ai = CodexCLIProvider("/missing")
    with pytest.raises(ProviderError, match="PROVIDER_ERROR"):
        await ai.generate_candidate(MODULE, "rust")


async def test_smoke_requires_opt_in(binary, monkeypatch, capsys):
    import sys

    from polymorph.ai import smoke

    monkeypatch.setattr(sys, "argv", ["ai", "--health"])
    monkeypatch.setenv("CODEX_BINARY", binary("raise AssertionError()"))
    monkeypatch.delenv("ENABLE_CODEX_PROVIDER", raising=False)
    with pytest.raises(SystemExit):
        await smoke()
    monkeypatch.setenv("ENABLE_CODEX_PROVIDER", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("APP_HOST", "127.0.0.1")
    await smoke()
    assert "chatgpt_authenticated" in capsys.readouterr().out


async def test_proof_only():
    out = await MockAIProvider().generate_candidate(MODULE, "rattle")
    for i in (0, 3, 4):
        modified = out.model_copy(deep=True)
        modified.files[i].content += "extra precondition"
        with pytest.raises(ProviderError, match="SPECIFICATION_REVIEW_REQUIRED"):
            validate_candidate(modified.model_dump_json(), MODULE, "rattle", out)


async def test_reject_missing_interface(binary):
    out = await MockAIProvider().generate_candidate(MODULE, "rust")
    ai = CodexCLIProvider(
        binary(f"""pathlib.Path('answer.json').write_text({out.model_dump_json()!r})""")
    )
    with pytest.raises(ProviderError, match="INVALID_OUTPUT"):
        await ai.generate_candidate(
            MODULE | {"interface": {"inputs": ["int a", "int b"], "outputs": ["int"]}},
            "rust",
        )
