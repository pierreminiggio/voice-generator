from datetime import datetime
from pathlib import Path

import pytest

from voice_generator.inputs import (
    DEFAULTS,
    LANGUAGES,
    InputError,
    build_argv,
    check_voice_exists,
    make_plan,
    parse_inputs,
    resolve_text_file,
)


def parse(**raw):
    return parse_inputs({"text_file": "texts/a.md", **raw})


def problems_of(**raw) -> list[str]:
    with pytest.raises(InputError) as error:
        parse_inputs(raw)
    return error.value.problems


def test_defaults_match_the_agreed_voice_settings():
    request = parse()
    assert request.voice == "pierre"
    assert request.language == "fr"
    assert (request.exaggeration, request.cfg_weight, request.temperature) == (0.7, 0.3, 0.8)
    assert request.seed is None
    assert (request.pause_sentence, request.pause_paragraph, request.loudness) == (0.35, 0.8, -16.0)
    assert request.chunk_max_chars == 200
    assert (request.format, request.delivery, request.retention_days) == ("mp3", "private-release", 7)
    assert request.private_ref == "" and request.output_name is None
    assert request.text is None and request.text_file == "texts/a.md"


def test_empty_values_fall_back_to_defaults():
    raw = {key: "" for key in DEFAULTS}
    raw["text_file"] = "texts/a.md"
    assert parse_inputs(raw) == parse()


def test_numbers_may_arrive_as_numbers_or_strings():
    request = parse(exaggeration=0.9, cfg_weight="0.1", seed=12, chunk_max_chars=150, retention_days="30")
    assert (request.exaggeration, request.cfg_weight, request.seed) == (0.9, 0.1, 12)
    assert (request.chunk_max_chars, request.retention_days) == (150, 30)


def test_inline_text_is_accepted_alone():
    request = parse_inputs({"text": "Un texte court."})
    assert request.text == "Un texte court." and request.text_file is None


def test_exactly_one_text_source_is_required():
    assert any("text_file" in p for p in problems_of())
    assert any("only one" in p for p in problems_of(text="a", text_file="b.md"))


@pytest.mark.parametrize(
    "field, value",
    [
        ("language", "xx"), ("exaggeration", "3"), ("exaggeration", "0.1"), ("cfg_weight", "-0.1"),
        ("cfg_weight", "1.5"), ("temperature", "0"), ("temperature", "9"), ("seed", "abc"), ("seed", "-1"),
        ("pause_sentence", "10"), ("pause_paragraph", "-1"), ("loudness", "5"), ("loudness", "-80"),
        ("chunk_max_chars", "10"), ("chunk_max_chars", "5000"), ("retention_days", "0"),
        ("retention_days", "91"), ("format", "ogg"), ("delivery", "public-artifact"), ("voice", "../x"),
        ("voice", "Pierre"), ("output_name", "a b"), ("output_name", "../x"), ("private_ref", "x y"),
        ("private_ref", "--upload-pack=x"), ("exaggeration", "nan"), ("exaggeration", "inf"),
    ],
)
def test_each_invalid_value_is_reported_with_its_field_name(field, value):
    problems = problems_of(text_file="texts/a.md", **{field: value})
    assert any(field in p for p in problems), problems


def test_all_problems_are_reported_at_once():
    problems = problems_of(language="xx", exaggeration="9", format="ogg")
    assert len(problems) >= 4  # missing text + 3 bad values


def test_every_chatterbox_language_is_accepted():
    for code in LANGUAGES:
        assert parse(language=code).language == code
    assert len(LANGUAGES) == 23


def test_overlong_inline_text_is_refused():
    assert any("text" in p and "long" in p for p in problems_of(text="x" * 60001))


# ---------------------------------------------------------------- text file and voice on disk

@pytest.fixture
def private(tmp_path):
    root = tmp_path / "private"
    (root / "texts").mkdir(parents=True)
    (root / "texts" / "a.md").write_text("Bonjour", encoding="utf-8")
    (root / "voices" / "pierre").mkdir(parents=True)
    (root / "voices" / "pierre" / "reference.wav").write_bytes(b"x")
    return root


def test_a_text_file_inside_the_private_repository_is_resolved(private):
    assert resolve_text_file(private, "texts/a.md") == (private / "texts" / "a.md").resolve()


@pytest.mark.parametrize("bad", ["/etc/passwd", "../a.md", "texts/../../a.md", "texts\\a.md", "texts/a.sh", "texts/"])
def test_unsafe_or_unsupported_text_paths_are_refused(private, bad):
    with pytest.raises(InputError):
        resolve_text_file(private, bad)


def test_a_missing_text_file_is_explained(private):
    with pytest.raises(InputError, match="not found"):
        resolve_text_file(private, "texts/nope.md")


def test_a_symlink_escaping_the_repository_is_refused(private, tmp_path):
    outside = tmp_path / "secret.md"
    outside.write_text("secret", encoding="utf-8")
    (private / "texts" / "link.md").symlink_to(outside)
    with pytest.raises(InputError):
        resolve_text_file(private, "texts/link.md")


def test_the_voice_must_have_a_reference_clip_and_the_error_lists_the_others(private):
    check_voice_exists(private, "pierre")
    (private / "voices" / "candidates").mkdir()
    (private / "voices" / "candidates" / "reference.wav").write_bytes(b"x")
    with pytest.raises(InputError) as error:
        check_voice_exists(private, "marie")
    message = " ".join(error.value.problems)
    assert "marie" in message and "pierre" in message and "candidates" not in message


# ---------------------------------------------------------------- plan and command

NOW = datetime(2026, 12, 20, 23, 15, 0)


def test_the_plan_names_the_output_and_the_release_tag():
    plan = make_plan(parse(), now=NOW, run_id="123", seed=42)
    assert plan.file_name == "pierre-20261220-231500.mp3"
    assert plan.tag == "voice-pierre-20261220-231500-123"
    assert plan.seed == 42


def test_a_custom_output_name_is_used():
    plan = make_plan(parse(output_name="tuto-php", format="wav", voice="marie"), now=NOW, run_id="9", seed=1)
    assert plan.file_name == "tuto-php.wav"
    assert plan.tag == "voice-tuto-php-9"


def test_the_seed_given_by_the_user_wins_over_the_random_one():
    assert make_plan(parse(seed="5"), now=NOW, run_id="1", seed=99).seed == 5


def test_the_command_carries_every_setting_and_never_goes_through_a_shell():
    request = parse(language="en", exaggeration="0.8", cfg_weight="0.2", temperature="0.7",
                    pause_sentence="0.2", pause_paragraph="1", loudness="-18", chunk_max_chars="150")
    argv = build_argv(request, private_root=Path("private"), text_path=Path("private/texts/a.md"),
                      out_file=Path("out/x.mp3"), seed=7)
    assert argv == [
        "voice-cloner", "--root", "private", "say", "--file", str(Path("private/texts/a.md")),
        "--voice", "pierre", "--language", "en", "--backend", "chatterbox",
        "--exaggeration", "0.8", "--cfg-weight", "0.2", "--temperature", "0.7", "--seed", "7",
        "--pause-sentence", "0.2", "--pause-paragraph", "1.0", "--loudness", "-18.0",
        "--chunk-max-chars", "150", "--out", str(Path("out/x.mp3")),
    ]
