from __future__ import annotations

import sys
from pathlib import Path

import pytest

from maistro_evolve.providers import CodexCliProvider


def _fake_codex(tmp_path: Path) -> tuple[str, ...]:
    script = tmp_path / "fake_codex.py"
    script.write_text(
        """
import pathlib
import sys

args = sys.argv[1:]
output = pathlib.Path(args[args.index("--output-last-message") + 1])
prompt = sys.stdin.read()
output.write_text(f"ANSWER:{prompt}", encoding="utf-8")
""".strip(),
        encoding="utf-8",
    )
    return sys.executable, str(script)


@pytest.mark.asyncio
async def test_codex_provider_matches_evolve_llm_call_shape(tmp_path: Path) -> None:
    provider = CodexCliProvider(command_prefix=_fake_codex(tmp_path))

    response = await provider("hello", temperature=0.0, max_tokens=20)

    assert response == "ANSWER:hello"


@pytest.mark.asyncio
async def test_codex_provider_passes_model_and_read_only_flags(tmp_path: Path) -> None:
    script = tmp_path / "inspect_args.py"
    script.write_text(
        """
import pathlib
import sys

args = sys.argv[1:]
output = pathlib.Path(args[args.index("--output-last-message") + 1])
output.write_text("|".join(args), encoding="utf-8")
""".strip(),
        encoding="utf-8",
    )
    provider = CodexCliProvider(model="gpt-5.4-mini", command_prefix=(sys.executable, str(script)))

    response = await provider("hello")

    assert "--sandbox|read-only" in response
    assert "--skip-git-repo-check" in response
    assert "--model|gpt-5.4-mini" in response


@pytest.mark.asyncio
async def test_codex_provider_mutation_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # L19 (*, -> /,) and L21 (default timeout_seconds == 120.0)
    with pytest.raises(TypeError):
        CodexCliProvider("gpt-5")  # type: ignore[misc]
    default_p = CodexCliProvider()
    assert default_p._timeout_seconds == 120.0

    # L93: list[dict] conversation prompt concatenation + ensure_ascii=True (escapes non-ASCII café -> \u00e9)
    p_echo = CodexCliProvider(command_prefix=_fake_codex(tmp_path))
    conv_resp = await p_echo([{"role": "user", "content": "caf\u00e9"}])
    assert conv_resp.startswith("ANSWER:Respond to the following conversation.")
    assert "\\u00e9" in conv_resp
    assert "caf\u00e9" not in conv_resp

    # L58: OSError (non-FileNotFoundError, e.g. PermissionError) mapped to RuntimeError
    async def raise_perm(*_a: object, **_kw: object) -> object:
        raise PermissionError("denied")

    monkeypatch.setattr("asyncio.create_subprocess_exec", raise_perm)
    with pytest.raises(RuntimeError, match="Codex CLI is unavailable"):
        await default_p("hi")
    monkeypatch.undo()

    # L69: TimeoutError kills subprocess and raises TimeoutError with timeout message
    slow_script = tmp_path / "slow.py"
    slow_script.write_text("import time; time.sleep(5)\n", encoding="utf-8")
    p_slow = CodexCliProvider(
        timeout_seconds=0.05, command_prefix=(sys.executable, str(slow_script))
    )
    with pytest.raises(TimeoutError, match=r"exceeded 0\.05 seconds"):
        await p_slow("hi")

    # L76 & L77: non-zero exit (positive exit 2 AND negative returncode -9) + exact 2000-char stderr tail
    err_script = tmp_path / "err.py"
    err_script.write_text(
        "import sys; sys.stderr.write('A' * 50 + 'B' * 2000); sys.exit(2)\n",
        encoding="utf-8",
    )
    p_err = CodexCliProvider(command_prefix=(sys.executable, str(err_script)))
    with pytest.raises(RuntimeError) as ei_err:
        await p_err("hi")
    msg_err = str(ei_err.value)
    assert "exit 2: " in msg_err
    tail_err = msg_err.split("exit 2: ", 1)[1]
    assert len(tail_err) == 2000
    assert tail_err == "B" * 2000

    # Negative returncode (-9) kills L76 (returncode != 0 -> returncode > 0)
    class _NegProc:
        returncode = -9

        async def communicate(self, _data: bytes | None = None) -> tuple[bytes, bytes]:
            return b"", b"killed"

    async def fake_neg(*_a: object, **_kw: object) -> _NegProc:
        return _NegProc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_neg)
    with pytest.raises(RuntimeError, match="exit -9: killed"):
        await default_p("hi")
    monkeypatch.undo()

    # L82: missing output file includes exact last 2000 chars of stdout
    no_out_script = tmp_path / "no_out.py"
    no_out_script.write_text(
        "import sys; sys.stdout.write('X' * 50 + 'Y' * 2000)\n",
        encoding="utf-8",
    )
    p_no_out = CodexCliProvider(command_prefix=(sys.executable, str(no_out_script)))
    with pytest.raises(RuntimeError) as ei_no_out:
        await p_no_out("hi")
    tail_out = str(ei_no_out.value).split("final message: ", 1)[1]
    assert len(tail_out) == 2000
    assert tail_out == "Y" * 2000
