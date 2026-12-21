import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from voice_generator.inputs import DEFAULTS, LANGUAGES

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "generate.yml"


@pytest.fixture(scope="module")
def wf():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def steps(wf):
    return wf["jobs"]["generate"]["steps"]


def trigger(wf):
    return wf.get("on", wf.get(True))  # PyYAML reads the bare key `on` as True


def step_index(steps, needle):
    for i, step in enumerate(steps):
        if needle in str(step.get("run", "")) or needle in str(step.get("uses", "")) or needle in str(step.get("name", "")):
            return i
    raise AssertionError(f"no step matching {needle!r}")


def test_only_manual_runs_can_start_it(wf):
    assert list(trigger(wf)) == ["workflow_dispatch"]


def test_the_token_of_the_workflow_itself_is_read_only(wf):
    assert wf["permissions"] == {"contents": "read"}


def test_inputs_match_the_python_defaults_and_stay_under_the_github_limit(wf):
    inputs = trigger(wf)["workflow_dispatch"]["inputs"]
    assert len(inputs) <= 25
    assert set(inputs) == set(DEFAULTS)
    for name, spec in inputs.items():
        assert str(spec.get("default", "")) == DEFAULTS[name], name
        assert spec.get("description"), name


def test_voice_defaults_to_pierre_and_voice_settings_to_the_agreed_values(wf):
    inputs = trigger(wf)["workflow_dispatch"]["inputs"]
    assert inputs["voice"]["default"] == "pierre"
    assert (inputs["exaggeration"]["default"], inputs["cfg_weight"]["default"]) == ("0.7", "0.3")


def test_language_is_a_choice_of_every_supported_language(wf):
    spec = trigger(wf)["workflow_dispatch"]["inputs"]["language"]
    assert spec["type"] == "choice" and spec["options"] == list(LANGUAGES)


def test_no_untrusted_expression_is_ever_interpolated_in_a_shell_script(steps):
    for step in steps:
        script = step.get("run", "")
        assert not re.search(r"\$\{\{\s*(inputs|secrets|github\.event)", script), step.get("name")


def test_the_private_repository_is_checked_out_with_the_secret_and_no_persisted_credentials(steps):
    step = next(s for s in steps if s.get("with", {}).get("path") == "private")
    assert "secrets.VOICE_CLONER_TOKEN" in step["with"]["token"]
    assert "secrets.VOICE_CLONER_REPO" in step["with"]["repository"]
    assert step["with"]["persist-credentials"] is False
    own = next(s for s in steps if "actions/checkout" in s.get("uses", "") and s is not step)
    assert own["with"]["persist-credentials"] is False


def test_actions_are_pinned_to_a_major_version(steps):
    for step in steps:
        if "uses" in step:
            assert re.fullmatch(r"[\w./-]+@v\d+", step["uses"]), step["uses"]


def test_inputs_are_validated_before_the_heavy_install(steps):
    assert step_index(steps, "voice_generator validate") < step_index(steps, "pip install")


def test_the_secrets_are_checked_first_with_a_clear_message(steps):
    assert step_index(steps, "VOICE_CLONER_TOKEN") < step_index(steps, "Check out the private")


def test_torch_is_installed_from_the_cpu_index_before_the_project(steps):
    text = "\n".join(s.get("run", "") for s in steps)
    assert text.index("download.pytorch.org/whl/cpu") < text.index("[chatterbox]")
    assert "setuptools<82" in text


def test_only_the_model_caches_are_persisted_never_the_synthesized_audio(steps):
    cache = next(s for s in steps if "actions/cache" in s.get("uses", ""))
    paths = cache["with"]["path"]
    assert ".cache/huggingface" in paths and "private" not in paths and "out" not in paths


def test_audio_is_never_uploaded_in_the_clear(steps):
    uploads = [s for s in steps if "upload-artifact" in s.get("uses", "")]
    assert uploads
    for step in uploads:
        assert step["with"]["path"].endswith(".gpg")
        assert "encrypted-artifact" in step["if"]


def test_the_private_release_step_uses_the_secret_through_the_environment(steps):
    step = next(s for s in steps if "gh release create" in s.get("run", ""))
    assert "private-release" in step["if"]
    assert "secrets.VOICE_CLONER_TOKEN" in step["env"]["GH_TOKEN"]
    assert "secrets.VOICE_CLONER_REPO" in step["env"]["PRIVATE_REPO"]
    assert "${{" not in step["run"]


def test_the_passphrase_is_passed_through_the_environment_only(steps):
    step = next(s for s in steps if "gpg" in s.get("run", ""))
    assert "VOICE_CLONER_ARTIFACT_PASSPHRASE" in step["env"]["PASSPHRASE"]
    assert "PASSPHRASE" in step["run"] and "secrets." not in step["run"]


def test_the_job_has_a_timeout_and_telemetry_is_off(wf):
    job = wf["jobs"]["generate"]
    assert job["timeout-minutes"] <= 120
    env = job["env"]
    assert env["HF_HUB_DISABLE_TELEMETRY"] == "1" and env["GRADIO_ANALYTICS_ENABLED"] == "False"


@pytest.mark.skipif(shutil.which("actionlint") is None, reason="actionlint not installed")
def test_actionlint_is_happy():
    result = subprocess.run(["actionlint", str(WORKFLOW)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
