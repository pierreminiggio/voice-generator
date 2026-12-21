# AGENTS.md

Rules for anyone (human or AI agent) working on this repository. Follow them for every increment.

## Delivery requirements

Every increment is delivered as:

1. **A zip file** containing all the created and edited files, each at its correct path relative to the repository root, so the content can be dragged and dropped onto the repository folder as is. The zip has no wrapper folder. Deliver a zip even if only one file changed.
2. **A list of `rm` commands in the chat** for every file that must be deleted to apply the increment (paths relative to the repository root). If nothing needs to be deleted, say so explicitly.

## Development requirements

Every new feature and every bug fix follows **TDD**:

1. Write a failing test that describes the expected behavior (for a bug: a test that reproduces it).
2. Run it and confirm it fails for the right reason.
3. Write the minimum code that makes it pass.
4. Refactor with the tests green.
5. Run the whole suite before delivering (`python -m pytest`).

Workflow changes are covered too: `tests/test_workflow.py` parses `.github/workflows/generate.yml` and runs `actionlint` when it is installed. Change the test first, then the workflow.

Tests must not need network access, secrets, the private repository or any model.

## Repository facts

- This repository is **PUBLIC**. It contains only the generic wrapper: input validation (`voice_generator/`), the workflow and its tests. It relies on a PRIVATE repository (`voice-cloner`, with the voices) cloned at run time using the secrets `VOICE_CLONER_TOKEN` and `VOICE_CLONER_REPO`.
- Never commit anything private: no voice or reference clip, no text to synthesize, no name of the private repository, no token. Test fixtures use fake data only.
- Everything a run prints is public: logs, workflow inputs, file names, step summary. Never print the text or the full command line.
- In workflows, never write `${{ inputs.* }}`, `${{ secrets.* }}` or `${{ github.event.* }}` inside a `run:` script. Pass them through `env:` or `with:`. Python helpers call subprocesses with a list, never through a shell.
- Triggers: `workflow_dispatch` only. The token of the workflow stays `contents: read`. Actions are pinned to a major version.
- Any new workflow input goes in three places at once: `voice_generator/inputs.py` (`DEFAULTS` and validation), `generate.yml` (same default), and the README. The tests fail if they drift.
- Python >= 3.11, standard library only at run time, `pathlib`, UTF-8 everywhere.
