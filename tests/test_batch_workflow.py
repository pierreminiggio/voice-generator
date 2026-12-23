import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from voice_generator.inputs import BATCH_DEFAULTS, LANGUAGES

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "generate-batch.yml"


@pytest.fixture(scope="module")
def wf():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def steps(wf):
    return wf["jobs"]["generate"]["steps"]


def trigger(wf):
    return wf.get("on", wf.get(True))


def index(steps, needle):
    return next(i for i, s in enumerate(steps)
                if any(needle in str(s.get(k, "")) for k in ("run", "uses", "name")))


def test_manual_only_and_read_only(wf):
    assert list(trigger(wf)) == ["workflow_dispatch"]
    assert wf["permissions"] == {"contents": "read"}


def test_inputs_match_the_python_defaults_and_the_readme(wf):
    inputs = trigger(wf)["workflow_dispatch"]["inputs"]
    assert len(inputs) <= 25 and set(inputs) == set(BATCH_DEFAULTS)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name, spec in inputs.items():
        assert str(spec.get("default", "")) == BATCH_DEFAULTS[name], name
        assert spec.get("description") and f"`{name}`" in readme, name
    assert inputs["language"]["options"] == list(LANGUAGES)


def test_safe_shell_scripts_and_pinned_actions(steps):
    for step in steps:
        assert not re.search(r"\$\{\{\s*(inputs|secrets|github\.event)", step.get("run", ""))
        if "uses" in step:
            assert re.fullmatch(r"[\w./-]+@v\d+", step["uses"])
            if "checkout" in step["uses"]:
                assert step["with"]["persist-credentials"] is False


def test_validation_comes_before_the_heavy_install_then_generation(steps):
    assert index(steps, "voice_generator validate-batch") < index(steps, "pip install")
    assert index(steps, "pip install") < index(steps, "voice_generator batch")


def test_the_audio_and_report_are_only_delivered_privately_or_encrypted(steps):
    release = steps[index(steps, "gh release create")]
    assert "private-release" in release["if"] and "secrets.VOICE_CLONER_REPO" in release["env"]["PRIVATE_REPO"]
    upload = steps[index(steps, "upload-artifact")]
    assert "encrypted-artifact" in upload["if"] and upload["with"]["path"].endswith(".gpg")


def test_a_batch_with_no_success_fails_after_the_report_is_delivered(steps):
    fail = index(steps, "Fail if nothing was generated")
    assert fail > index(steps, "gh release create") and fail > index(steps, "upload-artifact")
    assert steps[fail]["if"] == "steps.gen.outputs.succeeded == '0'"


def test_the_job_can_run_longer_than_a_single_generation(wf):
    assert wf["jobs"]["generate"]["timeout-minutes"] == 360


@pytest.mark.skipif(shutil.which("actionlint") is None, reason="actionlint not installed")
def test_actionlint_is_happy():
    result = subprocess.run(["actionlint", str(WORKFLOW)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
