import json
from datetime import datetime
from pathlib import Path

import pytest

from voice_generator.run import generate, main, validate

NOW = datetime(2026, 12, 20, 23, 15, 0)


@pytest.fixture
def env(tmp_path):
    private = tmp_path / "private"
    (private / "texts").mkdir(parents=True)
    (private / "texts" / "a.md").write_text("Bonjour tout le monde.", encoding="utf-8")
    (private / "voices" / "pierre").mkdir(parents=True)
    (private / "voices" / "pierre" / "reference.wav").write_bytes(b"x")
    (tmp_path / "temp").mkdir()
    for name in ("output", "summary"):
        (tmp_path / name).write_text("", encoding="utf-8")
    return {
        "INPUTS_JSON": json.dumps({"text_file": "texts/a.md"}),
        "PRIVATE_DIR": str(private),
        "OUT_DIR": str(tmp_path / "out"),
        "RUNNER_TEMP": str(tmp_path / "temp"),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "GITHUB_RUN_ID": "123",
    }


class FakeRunner:
    def __init__(self, code=0, write=True):
        self.calls, self.code, self.write = [], code, write

    def __call__(self, argv):
        self.calls.append(argv)
        if self.write:
            out = Path(argv[argv.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"audio")
        return self.code


def outputs(env) -> dict:
    lines = Path(env["GITHUB_OUTPUT"]).read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines)


def run(env, runner=None, rand=lambda: 4242):
    messages = []
    code = generate(env, runner or FakeRunner(), now=NOW, rand=rand, out=messages.append)
    return code, messages


def test_validate_accepts_a_good_request(env):
    messages = []
    assert validate(env, out=messages.append) == 0
    assert messages == []


def test_validate_reports_every_problem_as_a_github_error(env):
    env["INPUTS_JSON"] = json.dumps({"text_file": "texts/a.md", "language": "xx", "voice": "marie"})
    messages = []
    assert validate(env, out=messages.append) == 1
    assert all(m.startswith("::error::") for m in messages) and len(messages) >= 1
    assert any("language" in m for m in messages)


def test_validate_checks_the_voice_and_the_text_file_in_the_private_repo(env):
    env["INPUTS_JSON"] = json.dumps({"text_file": "texts/a.md", "voice": "marie"})
    messages = []
    assert validate(env, out=messages.append) == 1
    assert any("marie" in m and "pierre" in m for m in messages)
    env["INPUTS_JSON"] = json.dumps({"text_file": "texts/nope.md"})
    messages.clear()
    assert validate(env, out=messages.append) == 1
    assert any("not found" in m for m in messages)


def test_validate_with_inline_text_warns_that_it_is_public(env):
    env["INPUTS_JSON"] = json.dumps({"text": "Bonjour"})
    messages = []
    assert validate(env, out=messages.append) == 0
    assert any(m.startswith("::warning::") and "public" in m for m in messages)


def test_generate_runs_voice_cloner_with_the_agreed_defaults(env):
    runner = FakeRunner()
    code, _ = run(env, runner)
    assert code == 0
    argv = runner.calls[0]
    assert argv[:4] == ["voice-cloner", "--root", env["PRIVATE_DIR"], "say"]
    assert argv[argv.index("--exaggeration") + 1] == "0.7"
    assert argv[argv.index("--cfg-weight") + 1] == "0.3"
    assert argv[argv.index("--language") + 1] == "fr"
    assert argv[argv.index("--voice") + 1] == "pierre"
    assert argv[argv.index("--seed") + 1] == "4242"


def test_generate_reports_outputs_for_the_next_steps(env):
    run(env)
    result = outputs(env)
    assert result["name"] == "pierre-20261220-231500.mp3"
    assert result["file"] == str(Path(env["OUT_DIR"]) / "pierre-20261220-231500.mp3")
    assert result["tag"] == "voice-pierre-20261220-231500-123"
    assert result["seed"] == "4242" and result["retention_days"] == "7"


def test_a_seed_given_by_the_user_is_used_and_reported(env):
    env["INPUTS_JSON"] = json.dumps({"text_file": "texts/a.md", "seed": "7"})
    runner = FakeRunner()
    run(env, runner)
    assert runner.calls[0][runner.calls[0].index("--seed") + 1] == "7"
    assert outputs(env)["seed"] == "7"


def test_inline_text_goes_through_a_temporary_file_never_the_command_line(env):
    env["INPUTS_JSON"] = json.dumps({"text": "Un secret ; rm -rf / $(x)"})
    runner = FakeRunner()
    code, messages = run(env, runner)
    assert code == 0
    argv = runner.calls[0]
    assert "Un secret" not in " ".join(argv)
    assert Path(argv[argv.index("--file") + 1]).read_text(encoding="utf-8") == "Un secret ; rm -rf / $(x)"
    assert any(m.startswith("::warning::") for m in messages)


def test_the_text_and_the_command_are_never_printed_or_summarized(env):
    env["INPUTS_JSON"] = json.dumps({"text": "PHRASE-CONFIDENTIELLE"})
    _, messages = run(env)
    summary = Path(env["GITHUB_STEP_SUMMARY"]).read_text(encoding="utf-8")
    assert "PHRASE-CONFIDENTIELLE" not in "\n".join(messages) + summary
    assert "0.7" in summary and "fr" in summary and "4242" in summary


def test_the_summary_for_a_text_file_does_not_show_the_path(env):
    run(env)
    assert "texts/a.md" not in Path(env["GITHUB_STEP_SUMMARY"]).read_text(encoding="utf-8")


def test_a_failing_synthesis_is_an_error_without_leaking_anything(env):
    code, messages = run(env, FakeRunner(code=2, write=False))
    assert code == 1
    assert any(m.startswith("::error::") for m in messages)
    assert "file=" not in Path(env["GITHUB_OUTPUT"]).read_text(encoding="utf-8")


def test_a_missing_output_file_is_an_error(env):
    code, messages = run(env, FakeRunner(code=0, write=False))
    assert code == 1 and any("::error::" in m for m in messages)


def test_invalid_inputs_stop_generate_before_running_anything(env):
    env["INPUTS_JSON"] = json.dumps({"text_file": "texts/a.md", "exaggeration": "50"})
    runner = FakeRunner()
    code, _ = run(env, runner)
    assert code == 1 and runner.calls == []


def test_main_dispatches_the_two_commands(env):
    assert main(["validate"], env) == 0
    assert main(["nope"], env) == 2
