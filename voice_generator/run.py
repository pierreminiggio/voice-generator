"""Entry points used by the GitHub Actions workflow.

Inputs come from the INPUTS_JSON environment variable (never interpolated in shell).
Nothing here prints the text to synthesize or the command line: the logs of a public
repository are public.
"""
from __future__ import annotations

import json
import random
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping

from .inputs import (
    InputError, Request, build_argv, check_voice_exists, make_plan, parse_inputs, resolve_text_file,
)

Out = Callable[[str], None]

INLINE_WARNING = (
    "inline 'text' is visible in the public workflow inputs; "
    "use text_file (a file in the private repository) for anything private"
)


def _load(env: Mapping[str, str]) -> Request:
    return parse_inputs(_load_raw(env))


def _load_raw(env: Mapping[str, str]) -> dict:
    try:
        raw = json.loads(env.get("INPUTS_JSON") or "{}")
    except json.JSONDecodeError as error:
        raise InputError(["inputs: INPUTS_JSON is not valid JSON"]) from error
    if not isinstance(raw, dict):
        raise InputError(["inputs: INPUTS_JSON must be an object"])
    return raw


def _check(env: Mapping[str, str], request: Request) -> Path | None:
    private = Path(env["PRIVATE_DIR"])
    problems: list[str] = []
    text_path = None
    try:
        check_voice_exists(private, request.voice)
    except InputError as error:
        problems += error.problems
    if request.text_file:
        try:
            text_path = resolve_text_file(private, request.text_file)
        except InputError as error:
            problems += error.problems
    if problems:
        raise InputError(problems)
    return text_path


def _report(error: InputError, out: Out) -> int:
    for problem in error.problems:
        out(f"::error::{problem}")
    return 1


def validate(env: Mapping[str, str], out: Out = print) -> int:
    try:
        request = _load(env)
        _check(env, request)
    except InputError as error:
        return _report(error, out)
    if request.text is not None:
        out(f"::warning::{INLINE_WARNING}")
    return 0


def _append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def _run(argv: list[str]) -> int:
    return subprocess.run(argv, check=False).returncode  # list argv: no shell


def generate(
    env: Mapping[str, str],
    runner: Callable[[list[str]], int] = _run,
    now: datetime | None = None,
    rand: Callable[[], int] = lambda: random.randrange(2**31),
    out: Out = print,
) -> int:
    try:
        request = _load(env)
        text_path = _check(env, request)
    except InputError as error:
        return _report(error, out)

    if request.text is not None:
        out(f"::warning::{INLINE_WARNING}")
        text_path = Path(env["RUNNER_TEMP"]) / "inline-text.md"
        text_path.write_text(request.text, encoding="utf-8")

    plan = make_plan(request, now=now or datetime.now(), run_id=env.get("GITHUB_RUN_ID", "0"), seed=rand())
    out_dir = Path(env["OUT_DIR"])
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / plan.file_name
    argv = build_argv(request, Path(env["PRIVATE_DIR"]), text_path, out_file, plan.seed)

    code = runner(argv)
    if code != 0 or not out_file.is_file():
        out(f"::error::voice synthesis failed (exit code {code}); see the log above")
        return 1

    _append(env.get("GITHUB_OUTPUT"), "\n".join([
        f"file={out_file}", f"name={plan.file_name}", f"tag={plan.tag}",
        f"seed={plan.seed}", f"retention_days={request.retention_days}", "",
    ]))
    _append(env.get("GITHUB_STEP_SUMMARY"), _summary(request, plan.seed, plan.file_name))
    return 0


def _summary(request: Request, seed: int, name: str) -> str:
    rows = [
        ("voice", request.voice), ("language", request.language),
        ("exaggeration", request.exaggeration), ("cfg_weight", request.cfg_weight),
        ("temperature", request.temperature), ("seed", seed),
        ("pause_sentence", request.pause_sentence), ("pause_paragraph", request.pause_paragraph),
        ("loudness (LUFS)", request.loudness), ("chunk_max_chars", request.chunk_max_chars),
        ("format", request.format), ("delivery", request.delivery),
    ]
    lines = [f"### Voice generated: `{name}`", "", "| setting | value |", "| --- | --- |"]
    lines += [f"| {key} | {value} |" for key, value in rows]
    lines += ["", "Re-run with the same `seed` and settings to get the same take.", ""]
    return "\n".join(lines)


def main(argv: list[str], env: Mapping[str, str]) -> int:
    from .batch import generate_batch, validate_batch  # batch imports this module

    commands = {
        "validate": validate, "generate": generate,
        "validate-batch": validate_batch, "batch": generate_batch,
    }
    if len(argv) != 1 or argv[0] not in commands:
        print(f"usage: python -m voice_generator {'|'.join(commands)}")
        return 2
    return commands[argv[0]](env)
