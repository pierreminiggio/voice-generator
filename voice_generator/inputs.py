"""Validation of the workflow inputs and construction of the voice-cloner command.

Everything here is pure (no network, no subprocess) so it can be unit-tested.
All inputs arrive as strings from GitHub Actions; empty means "use the default".
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

LANGUAGES = (
    "ar", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi", "it", "ja",
    "ko", "ms", "nl", "no", "pl", "pt", "ru", "sv", "sw", "tr", "zh",
)
FORMATS = ("mp3", "wav")
DELIVERIES = ("private-release", "encrypted-artifact")
MAX_INLINE_TEXT = 60000
TEXT_SUFFIXES = (".txt", ".md", ".markdown")

# Defaults as the workflow declares them (strings, like every workflow input).
DEFAULTS: dict[str, str] = {
    "voice": "pierre",
    "text_file": "",
    "text": "",
    "language": "fr",
    "exaggeration": "0.7",
    "cfg_weight": "0.3",
    "temperature": "0.8",
    "seed": "",
    "pause_sentence": "0.35",
    "pause_paragraph": "0.8",
    "loudness": "-16",
    "chunk_max_chars": "200",
    "format": "mp3",
    "delivery": "private-release",
    "retention_days": "7",
    "private_ref": "",
    "output_name": "",
}

# Batch: settings of the whole run, then the settings each item may override.
RUN_KEYS = ("delivery", "retention_days", "private_ref")
ITEM_KEYS = (
    "text_file", "text", "voice", "language", "exaggeration", "cfg_weight", "temperature", "seed",
    "pause_sentence", "pause_paragraph", "loudness", "chunk_max_chars", "format", "output_name",
)
ITEM_TEXT_KEYS = ("text_file", "text", "voice", "language", "format", "output_name")
BATCH_DEFAULTS: dict[str, str] = {
    "items": "",
    "items_file": "",
    **{key: value for key, value in DEFAULTS.items() if key not in ("text", "text_file")},
}

_VOICE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_OUTPUT_NAME = re.compile(r"[A-Za-z0-9._-]{1,80}")
_REF = re.compile(r"[A-Za-z0-9._/][A-Za-z0-9._/-]*")


class InputError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Request:
    voice: str
    text: str | None
    text_file: str | None
    language: str
    exaggeration: float
    cfg_weight: float
    temperature: float
    seed: int | None
    pause_sentence: float
    pause_paragraph: float
    loudness: float
    chunk_max_chars: int
    format: str
    delivery: str
    retention_days: int
    private_ref: str
    output_name: str | None


@dataclass(frozen=True)
class Plan:
    file_name: str
    tag: str
    seed: int


def _get(raw: dict, key: str) -> str:
    value = raw.get(key)
    text = "" if value is None else str(value).strip()
    return text if text != "" else DEFAULTS.get(key, "")


def _float(raw, key, low, high, problems) -> float:
    text = _get(raw, key)
    try:
        value = float(text)
        if not math.isfinite(value):
            raise ValueError
    except ValueError:
        problems.append(f"{key}: '{text}' is not a number")
        return float(DEFAULTS[key] or 0)
    if not low <= value <= high:
        problems.append(f"{key}: {text} is out of range ({low} to {high})")
    return value


def _int(raw, key, low, high, problems) -> int:
    text = _get(raw, key)
    try:
        value = int(float(text)) if re.fullmatch(r"-?\d+(\.0+)?", text) else int("x")
    except ValueError:
        problems.append(f"{key}: '{text}' is not a whole number")
        return low
    if not low <= value <= high:
        problems.append(f"{key}: {text} is out of range ({low} to {high})")
    return value


def parse_inputs(raw: dict) -> Request:
    problems: list[str] = []

    text = _get(raw, "text")
    text_file = _get(raw, "text_file")
    if text and text_file:
        problems.append("text / text_file: give only one of them")
    elif not text and not text_file:
        problems.append("text_file: give a text_file (path in the private repo) or a text")
    if len(text) > MAX_INLINE_TEXT:
        problems.append(f"text: too long ({len(text)} characters, max {MAX_INLINE_TEXT}); use text_file")

    voice = _get(raw, "voice")
    if not _VOICE.fullmatch(voice):
        problems.append(f"voice: '{voice}' is not a valid voice name (a-z, 0-9, _ and -)")

    language = _get(raw, "language")
    if language not in LANGUAGES:
        problems.append(f"language: '{language}' is not supported ({', '.join(LANGUAGES)})")

    exaggeration = _float(raw, "exaggeration", 0.25, 2.0, problems)
    cfg_weight = _float(raw, "cfg_weight", 0.0, 1.0, problems)
    temperature = _float(raw, "temperature", 0.05, 5.0, problems)
    pause_sentence = _float(raw, "pause_sentence", 0.0, 5.0, problems)
    pause_paragraph = _float(raw, "pause_paragraph", 0.0, 5.0, problems)
    loudness = _float(raw, "loudness", -30.0, -5.0, problems)
    chunk = _int(raw, "chunk_max_chars", 50, 400, problems)
    retention = _int(raw, "retention_days", 1, 90, problems)

    seed = None
    if _get(raw, "seed"):
        seed = _int(raw, "seed", 0, 2**31 - 1, problems)

    fmt = _get(raw, "format")
    if fmt not in FORMATS:
        problems.append(f"format: '{fmt}' must be one of {', '.join(FORMATS)}")
    delivery = _get(raw, "delivery")
    if delivery not in DELIVERIES:
        problems.append(f"delivery: '{delivery}' must be one of {', '.join(DELIVERIES)}")

    output_name = _get(raw, "output_name") or None
    if output_name is not None:
        for suffix in (".mp3", ".wav"):
            if output_name.lower().endswith(suffix):
                output_name = output_name[: -len(suffix)]
        if not _OUTPUT_NAME.fullmatch(output_name or "") or output_name.startswith("."):
            problems.append("output_name: use only letters, digits, . _ - (max 80)")

    private_ref = _get(raw, "private_ref")
    if private_ref and (not _REF.fullmatch(private_ref) or ".." in private_ref):
        problems.append(f"private_ref: '{private_ref}' is not a valid branch, tag or commit")

    if problems:
        raise InputError(problems)
    return Request(
        voice=voice, text=text or None, text_file=text_file or None, language=language,
        exaggeration=exaggeration, cfg_weight=cfg_weight, temperature=temperature, seed=seed,
        pause_sentence=pause_sentence, pause_paragraph=pause_paragraph, loudness=loudness,
        chunk_max_chars=chunk, format=fmt, delivery=delivery, retention_days=retention,
        private_ref=private_ref, output_name=output_name,
    )


def resolve_text_file(private_root: Path, relative: str) -> Path:
    return resolve_private_file(private_root, relative, TEXT_SUFFIXES, "text_file")


def resolve_private_file(private_root: Path, relative: str, suffixes: tuple[str, ...], field: str) -> Path:
    def refuse(why: str) -> InputError:
        return InputError([f"{field}: {why}"])

    if not relative or relative.startswith("/") or "\\" in relative or relative.endswith("/"):
        raise refuse("must be a relative path with forward slashes")
    if ".." in relative.split("/"):
        raise refuse("'..' is not allowed")
    if not relative.lower().endswith(suffixes):
        raise refuse(f"only {', '.join(suffixes)} files are accepted")
    root = private_root.resolve()
    path = (root / relative).resolve()
    if root != path and root not in path.parents:
        raise refuse("resolves outside the private repository")
    if not path.is_file():
        raise refuse(f"'{relative}' not found in the private repository")
    return path


def check_voice_exists(private_root: Path, voice: str) -> None:
    voices = private_root / "voices"
    if (voices / voice / "reference.wav").is_file():
        return
    available = sorted(
        d.name for d in voices.iterdir()
        if d.is_dir() and d.name != "candidates" and (d / "reference.wav").is_file()
    ) if voices.is_dir() else []
    listing = ", ".join(available) if available else "none"
    raise InputError([f"voice: '{voice}' has no reference clip; available voices: {listing}"])


def make_plan(request: Request, now: datetime, run_id: str, seed: int) -> Plan:
    stem = request.output_name or f"{request.voice}-{now:%Y%m%d-%H%M%S}"
    tag = f"voice-{stem}-{run_id}"
    return Plan(file_name=f"{stem}.{request.format}", tag=tag,
                seed=request.seed if request.seed is not None else seed)


def build_argv(request: Request, private_root: Path, text_path: Path, out_file: Path, seed: int) -> list[str]:
    return [
        "voice-cloner", "--root", str(private_root), "say", "--file", str(text_path),
        "--voice", request.voice, "--language", request.language, "--backend", "chatterbox",
        "--exaggeration", str(request.exaggeration), "--cfg-weight", str(request.cfg_weight),
        "--temperature", str(request.temperature), "--seed", str(seed),
        "--pause-sentence", str(request.pause_sentence), "--pause-paragraph", str(request.pause_paragraph),
        "--loudness", str(request.loudness), "--chunk-max-chars", str(request.chunk_max_chars),
        "--out", str(out_file),
    ]
