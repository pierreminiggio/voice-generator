"""Batch generation: a list of items, each with its own settings.

A problem with the batch itself stops the run. A problem with one item is recorded in
report.json and the other items are still generated. The report goes out with the audio
(private or encrypted), so it may hold details; the public log only gets item numbers and
setting names, never a text, a value or a file name.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping

from .inputs import (
    BATCH_DEFAULTS, ITEM_KEYS, ITEM_TEXT_KEYS, RUN_KEYS, InputError, Request, build_argv,
    make_plan, parse_inputs, resolve_private_file,
)
from .run import Out, _append, _check, _load_raw, _report

INLINE_WARNING = (
    "inline 'items' are visible in the public workflow inputs; "
    "use items_file (a .json file in the private repository) for anything private"
)
REPORT_NAME = "report.json"

BatchRunner = Callable[[list[str]], tuple[int, str]]


def _run_and_capture(argv: list[str]) -> tuple[int, str]:
    """Run voice-cloner, streaming its output to the log and keeping the last lines."""
    tail: deque[str] = deque(maxlen=15)
    with subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
    ) as process:
        for line in process.stdout:
            sys.stdout.write(line)
            tail.append(line)
    return process.returncode, "".join(tail).strip()


def _load_batch(env: Mapping[str, str]) -> tuple[dict, Request, list]:
    """Return the shared settings, their validated form and the raw items."""
    raw = _load_raw(env)
    shared = {key: str(raw.get(key) or "").strip() or BATCH_DEFAULTS[key] for key in BATCH_DEFAULTS}
    inline, items_file = shared.pop("items"), shared.pop("items_file")
    # Same rules as a single generation; the placeholder stands for the items' texts.
    request = parse_inputs({**shared, "text": "placeholder"})

    if inline and items_file:
        raise InputError(["items / items_file: give only one of them"])
    if not inline and not items_file:
        raise InputError(["items_file: give an items_file (path in the private repo) or items"])
    field = "items_file" if items_file else "items"
    if items_file:
        path = resolve_private_file(Path(env["PRIVATE_DIR"]), items_file, (".json",), field)
    try:
        items = json.loads(path.read_text(encoding="utf-8-sig") if items_file else inline)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise InputError([f"{field}: not valid JSON"]) from error
    if not isinstance(items, list) or not items:
        raise InputError([f"{field}: must be a non-empty JSON list"])
    return shared, request, items


def validate_batch(env: Mapping[str, str], out: Out = print) -> int:
    try:
        _load_batch(env)
    except InputError as error:
        return _report(error, out)
    if _load_raw(env).get("items"):
        out(f"::warning::{INLINE_WARNING}")
    return 0


def _item_request(env: Mapping[str, str], shared: dict, item: object) -> tuple[Request, Path | None]:
    if isinstance(item, str):
        item = {"text": item}
    if not isinstance(item, dict):
        raise InputError(["item: must be a text or an object"])
    problems = []
    for key, value in item.items():
        if key in RUN_KEYS:
            problems.append(f"{key}: applies to the whole batch, set it as a workflow input")
        elif key not in ITEM_KEYS:
            problems.append(f"{key}: unknown setting")
        elif value is not None and (
            isinstance(value, bool)
            or not isinstance(value, str if key in ITEM_TEXT_KEYS else (str, int, float))
        ):
            problems.append(f"{key}: wrong type of value")
    if problems:
        raise InputError(problems)
    # output_name names the whole batch: it is never inherited by the items.
    defaults = {key: value for key, value in shared.items() if key != "output_name"}
    overrides = {key: value for key, value in item.items() if value is not None and str(value).strip()}
    request = parse_inputs({**defaults, **overrides})
    return request, _check(env, request)


def _public_reason(problems: list[str]) -> str:
    """Setting names only: values and details may come from a private file."""
    known = (*ITEM_KEYS, *RUN_KEYS, "text / text_file")
    names = [p.split(":")[0] for p in problems]
    return ", ".join(dict.fromkeys(n for n in names if n in known)) or "see report.json"


def generate_batch(
    env: Mapping[str, str],
    runner: BatchRunner = _run_and_capture,
    now: datetime | None = None,
    rand: Callable[[], int] = lambda: random.randrange(2**31),
    out: Out = print,
) -> int:
    try:
        shared, request, items = _load_batch(env)
    except InputError as error:
        return _report(error, out)

    now = now or datetime.now()
    run_id = env.get("GITHUB_RUN_ID", "0")
    stem = request.output_name or f"batch-{now:%Y%m%d-%H%M%S}"
    out_dir = Path(env["OUT_DIR"])
    out_dir.mkdir(parents=True, exist_ok=True)
    succeeded: list[dict] = []
    failed: list[dict] = []
    taken: set[str] = set()

    for number, item in enumerate(items, start=1):
        out(f"item {number}/{len(items)}")
        try:
            item_request, text_path = _item_request(env, shared, item)
            plan = make_plan(item_request, now=now, run_id=run_id, seed=rand())
            name = plan.file_name if item_request.output_name else f"{stem}-{number:03d}.{item_request.format}"
            if name.lower() in taken:
                raise InputError(["output_name: already used by an earlier item"])
            taken.add(name.lower())
            if item_request.text is not None:
                text_path = Path(env["RUNNER_TEMP"]) / f"inline-text-{number:03d}.md"
                text_path.write_text(item_request.text, encoding="utf-8")
            out_file = out_dir / name
            argv = build_argv(item_request, Path(env["PRIVATE_DIR"]), text_path, out_file, plan.seed)
            code, log = runner(argv)
            if code != 0 or not out_file.is_file():
                out_file.unlink(missing_ok=True)
                raise InputError([f"synthesis failed (exit code {code})", *([log] if log else [])])
        except InputError as error:
            failed.append({"item": number, "errors": error.problems})
            out(f"::warning::item {number} failed: {_public_reason(error.problems)}")
        except Exception as error:  # one broken item must not lose the others
            failed.append({"item": number, "errors": [f"{type(error).__name__}: {error}"]})
            out(f"::warning::item {number} failed: see report.json")
        else:
            succeeded.append({"item": number, "file": name, "seed": plan.seed})

    (out_dir / REPORT_NAME).write_text(
        json.dumps({"succeeded": succeeded, "failed": failed}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _append(env.get("GITHUB_OUTPUT"), "\n".join([
        f"tag=voice-{stem}-{run_id}", f"succeeded={len(succeeded)}", f"failed={len(failed)}",
        f"retention_days={request.retention_days}", "",
    ]))
    numbers = ", ".join(str(f["item"]) for f in failed) or "none"
    _append(env.get("GITHUB_STEP_SUMMARY"), "\n".join([
        "### Batch finished", "",
        f"- generated: {len(succeeded)} of {len(items)}",
        f"- failed items: {numbers}", "",
        f"Details, file names and seeds are in `{REPORT_NAME}`, delivered with the audio.", "",
    ]))
    return 0
