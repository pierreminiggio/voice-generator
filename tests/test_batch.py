import json
from datetime import datetime
from pathlib import Path

import pytest

from voice_generator.batch import generate_batch, validate_batch
from voice_generator.inputs import BATCH_DEFAULTS, ITEM_KEYS
from voice_generator.run import main

NOW = datetime(2026, 12, 20, 23, 15, 0)
STEM = "batch-20261220-231500"


@pytest.fixture
def env(tmp_path):
    private = tmp_path / "private"
    (private / "texts").mkdir(parents=True)
    (private / "texts" / "a.md").write_text("Bonjour.", encoding="utf-8")
    for voice in ("pierre", "marie"):
        (private / "voices" / voice).mkdir(parents=True)
        (private / "voices" / voice / "reference.wav").write_bytes(b"x")
    (tmp_path / "temp").mkdir()
    return {
        "PRIVATE_DIR": str(private),
        "OUT_DIR": str(tmp_path / "out"),
        "RUNNER_TEMP": str(tmp_path / "temp"),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "GITHUB_RUN_ID": "123",
    }


def inputs(env, items, **shared):
    env["INPUTS_JSON"] = json.dumps({"items": json.dumps(items), **shared})


class Runner:
    """Fake voice-cloner: fails when the text to read contains FAIL."""

    def __init__(self):
        self.calls, self.texts = [], []

    def __call__(self, argv):
        self.calls.append(argv)
        text = Path(option(argv, "--file")).read_text(encoding="utf-8")
        self.texts.append(text)
        if "FAIL" in text:
            return 2, "Traceback\nRuntimeError: boom"
        if "CRASH" in text:
            raise OSError("cannot start")
        Path(option(argv, "--out")).write_bytes(b"audio")
        return 0, ""


def option(argv, name):
    return argv[argv.index(name) + 1]


def run(env, runner=None):
    messages = []
    seeds = iter(range(100, 200))
    code = generate_batch(env, runner or Runner(), now=NOW, rand=lambda: next(seeds), out=messages.append)
    return code, messages


def report(env):
    return json.loads((Path(env["OUT_DIR"]) / "report.json").read_text(encoding="utf-8"))


def outputs(env):
    return dict(l.split("=", 1) for l in Path(env["GITHUB_OUTPUT"]).read_text(encoding="utf-8").splitlines())


def test_a_list_of_plain_texts_generates_one_file_each(env):
    inputs(env, ["Un.", "Deux."])
    runner = Runner()
    code, _ = run(env, runner)
    assert code == 0 and runner.texts == ["Un.", "Deux."]
    assert [s["file"] for s in report(env)["succeeded"]] == [f"{STEM}-001.mp3", f"{STEM}-002.mp3"]
    assert (Path(env["OUT_DIR"]) / f"{STEM}-002.mp3").is_file()
    assert report(env)["failed"] == []


def test_every_generation_setting_can_be_set_per_item(env):
    item = {
        "text_file": "texts/a.md", "voice": "marie", "language": "en", "exaggeration": 0.9,
        "cfg_weight": 0.1, "temperature": 0.5, "seed": 7, "pause_sentence": 0.1,
        "pause_paragraph": 1.5, "loudness": -20, "chunk_max_chars": 100, "format": "wav",
        "output_name": "intro",
    }
    assert set(item) | {"text"} == set(ITEM_KEYS)
    inputs(env, [item])
    runner = Runner()
    run(env, runner)
    argv = runner.calls[0]
    for name, value in {
        "--voice": "marie", "--language": "en", "--exaggeration": "0.9", "--cfg-weight": "0.1",
        "--temperature": "0.5", "--seed": "7", "--pause-sentence": "0.1", "--pause-paragraph": "1.5",
        "--loudness": "-20.0", "--chunk-max-chars": "100",
    }.items():
        assert option(argv, name) == value, name
    assert report(env)["succeeded"] == [{"item": 1, "file": "intro.wav", "seed": 7}]


def test_shared_inputs_are_defaults_that_items_override(env):
    inputs(env, [{"text": "a"}, {"text": "b", "language": "de"}, {"text": "c", "language": ""}],
           language="en", exaggeration="1.2")
    runner = Runner()
    run(env, runner)
    assert [option(a, "--language") for a in runner.calls] == ["en", "de", "en"]
    assert {option(a, "--exaggeration") for a in runner.calls} == {"1.2"}


def test_each_item_gets_its_own_random_seed(env):
    inputs(env, ["a", "b"])
    run(env)
    assert [s["seed"] for s in report(env)["succeeded"]] == [100, 101]


def test_failures_are_listed_and_do_not_stop_the_others(env):
    inputs(env, [
        "ok one", {"text": "x", "exaggeration": 50}, "FAIL", {"text": "x", "voice": "nobody"},
        {"text_file": "texts/nope.md"}, {"text": "x", "speed": 2}, {}, 42, "CRASH", "ok two",
    ])
    code, messages = run(env)
    assert code == 0
    result = report(env)
    assert [s["item"] for s in result["succeeded"]] == [1, 10]
    errors = {f["item"]: " ".join(f["errors"]) for f in result["failed"]}
    assert list(errors) == [2, 3, 4, 5, 6, 7, 8, 9]
    assert "exaggeration" in errors[2]
    assert "exit code 2" in errors[3] and "RuntimeError: boom" in errors[3]
    assert "nobody" in errors[4] and "not found" in errors[5] and "speed" in errors[6]
    assert "text_file" in errors[7] and "cannot start" in errors[9]
    assert outputs(env)["succeeded"] == "2" and outputs(env)["failed"] == "8"
    assert sum(m.startswith("::warning::item ") for m in messages) == 8


@pytest.mark.parametrize("key", ["delivery", "retention_days", "private_ref"])
def test_run_wide_settings_cannot_be_set_per_item(env, key):
    inputs(env, [{"text": "a", key: "x"}])
    run(env)
    assert "whole batch" in report(env)["failed"][0]["errors"][0]


@pytest.mark.parametrize("item", [{"text": ["a"]}, {"text": "a", "seed": {}}])
def test_values_of_the_wrong_type_are_refused(env, item):
    inputs(env, [item])
    runner = Runner()
    run(env, runner)
    assert runner.calls == [] and report(env)["failed"]


def test_two_items_cannot_write_the_same_file(env):
    inputs(env, [{"text": "a", "output_name": "x"}, {"text": "b", "output_name": "X"},
                 {"text": "c", "output_name": "x", "format": "wav"}])
    run(env)
    assert [f["item"] for f in report(env)["failed"]] == [2]


def test_nothing_private_reaches_the_public_log_or_summary(env):
    inputs(env, [{"text": "SECRET-TEXT", "output_name": "SECRET-NAME"},
                 {"text": "x", "language": "SECRET-VALUE"}, {"text": "FAIL SECRET"}])
    _, messages = run(env)
    public = "\n".join(messages) + Path(env["GITHUB_STEP_SUMMARY"]).read_text(encoding="utf-8")
    assert "SECRET" not in public and "boom" not in public
    assert "language" in public


def test_items_can_come_from_a_private_json_file(env):
    (Path(env["PRIVATE_DIR"]) / "texts" / "batch.json").write_text('["Un."]', encoding="utf-8")
    env["INPUTS_JSON"] = json.dumps({"items_file": "texts/batch.json"})
    code, messages = run(env)
    assert code == 0 and len(report(env)["succeeded"]) == 1
    assert not any("public" in m for m in messages)


@pytest.mark.parametrize("raw", [
    {}, {"items": "not json"}, {"items": "{}"}, {"items": "[]"},
    {"items": '["a"]', "items_file": "texts/b.json"}, {"items_file": "../b.json"},
    {"items_file": "texts/a.md"}, {"items": '["a"]', "language": "xx"},
    {"items": '["a"]', "delivery": "public"}, {"items": '["a"]', "output_name": "a b"},
])
def test_problems_with_the_whole_batch_stop_everything(env, raw):
    env["INPUTS_JSON"] = json.dumps(raw)
    runner, messages = Runner(), []
    assert validate_batch(env, out=messages.append) == 1
    assert run(env, runner)[0] == 1 and runner.calls == []
    assert messages and all(m.startswith("::error::") for m in messages)


def test_validate_leaves_item_problems_to_the_generation_and_warns_about_inline_items(env):
    inputs(env, [{"text": "a", "exaggeration": 50}])
    messages = []
    assert validate_batch(env, out=messages.append) == 0
    assert any(m.startswith("::warning::") and "public" in m for m in messages)


def test_outputs_and_a_report_exist_even_when_everything_fails(env):
    inputs(env, ["FAIL"], output_name="lot")
    code, _ = run(env)
    assert code == 0  # the report must still be delivered; the workflow fails afterwards
    assert outputs(env) == {"tag": "voice-lot-123", "succeeded": "0", "failed": "1", "retention_days": "7"}
    assert report(env)["failed"][0]["item"] == 1


def test_main_dispatches_the_batch_commands(env):
    inputs(env, ["a"])
    assert main(["validate-batch"], env) == 0
    assert set(BATCH_DEFAULTS) >= {"items", "items_file"}
