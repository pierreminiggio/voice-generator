# voice-generator

Public GitHub Action that turns a text into speech with a cloned voice, using free public-runner minutes.

The code, the reference clips and the model settings live in a **private** repository (`voice-cloner`). This public repository only holds the workflow. At run time it clones the private repository with a token stored in the repository secrets, synthesizes the text on the runner (CPU), and hands the audio back **inside the private repository**.

```
run workflow ──► clone private repo (token) ──► validate inputs ──► voice-cloner say ──► release in the private repo
```

## One-time setup

1. **Private repository.** Apply the latest `voice-cloner` increment, then commit and push `voices/<name>/reference.wav` (for example `voices/pierre/`) to the private repository. Only the ~10 s reference clip is needed, never the dataset or the videos.
2. **Token.** GitHub → Settings → Developer settings → Fine-grained personal access tokens. Repository access: *only* the private repository. Permission: *Contents: Read and write*. Nothing else.
3. **Secrets** in this repository (Settings → Secrets and variables → Actions):

   | Secret | Value |
   | --- | --- |
   | `VOICE_CLONER_TOKEN` | the token from step 2 |
   | `VOICE_CLONER_REPO` | `owner/voice-cloner` (the private repository) |
   | `VOICE_CLONER_ARTIFACT_PASSPHRASE` | optional, only for `delivery = encrypted-artifact` |

4. Optional: Settings → Actions → General → require approval for outside collaborators. Only people with write access can run a `workflow_dispatch` workflow anyway.

## Running it

Actions → **Generate voice** → Run workflow.

| Input | Default | Meaning |
| --- | --- | --- |
| `voice` | `pierre` | folder `voices/<name>` of the private repository |
| `text_file` | | path of a `.txt` / `.md` file **in the private repository**, e.g. `texts/tuto.md` |
| `text` | | the text itself (**public**, see below). Use either `text_file` or `text` |
| `language` | `fr` | one of the 23 Chatterbox languages |
| `exaggeration` | `0.7` | expressiveness, 0.25 to 2 |
| `cfg_weight` | `0.3` | pace and reference adherence, 0 to 1 (0 limits accent transfer in other languages) |
| `temperature` | `0.8` | sampling randomness, 0.05 to 5 |
| `seed` | random | integer to reproduce a take; the value used is in the run summary |
| `pause_sentence` | `0.35` | seconds of silence between sentences |
| `pause_paragraph` | `0.8` | seconds of silence between paragraphs |
| `loudness` | `-16` | target LUFS, -30 to -5 |
| `chunk_max_chars` | `200` | max characters per synthesized chunk, 50 to 400 |
| `format` | `mp3` | `mp3` or `wav` |
| `delivery` | `private-release` | `private-release` or `encrypted-artifact` |
| `retention_days` | `7` | retention of the encrypted artifact, 1 to 90 |
| `private_ref` | default branch | branch, tag or commit of the private repository |
| `output_name` | `<voice>-<date>` | file name without extension |

Invalid values stop the run in a few seconds, before anything heavy is installed, and every problem is listed at once.

## Batch generation

Actions → **Generate voice batch** → Run workflow. Give a JSON list, one entry per audio file:

```json
[
  "A plain string is a text using all the shared settings.",
  {"text": "This one is in English.", "language": "en", "voice": "pierre", "seed": 42},
  {"text_file": "texts/tuto.md", "format": "wav", "output_name": "tuto"}
]
```

| Input | Default | Meaning |
| --- | --- | --- |
| `items` | | the list itself (**public**). Use either `items` or `items_file` |
| `items_file` | | path of a `.json` file holding the list, **in the private repository** |

The other inputs have the same meaning and defaults as for a single generation:

- **Defaults for every item**, each of which an item may override: `voice`, `language`, `exaggeration`, `cfg_weight`, `temperature`, `seed`, `pause_sentence`, `pause_paragraph`, `loudness`, `chunk_max_chars`, `format`. An empty `seed` gives each item its own random seed.
- **Item only:** `text` or `text_file` (one is required) and `output_name`.
- **Whole batch only:** `delivery`, `retention_days`, `private_ref`. Here `output_name` names the batch (default `batch-<date>`); items without their own name are called `<batch>-001`, `<batch>-002`, ...

An invalid or failing item does not stop the others. `report.json` lists what succeeded (item number, file, seed) and what failed (item number, errors), and is delivered with the audio: as files of one private release, or inside one encrypted zip (`gpg --decrypt file.zip.gpg > file.zip`). The run is green if at least one item succeeded, with a warning per failed item, and red if none did. A problem with the batch itself (bad JSON, bad shared setting) stops it before anything heavy is installed.

The `items` input is limited by GitHub's size limit on workflow inputs (about 65,000 characters); use `items_file` for more. The job times out after 6 hours, and nothing is delivered if it does, so split very large batches.

## Getting the audio

- **`private-release`** (default): a release named `voice-<name>-<run id>` appears in the private repository, with the audio attached. Download it from there. Delete old releases from time to time.
- **`encrypted-artifact`**: the run artifact is an AES-256 encrypted `.gpg` file. Decrypt with `gpg --decrypt file.mp3.gpg > file.mp3`, using `VOICE_CLONER_ARTIFACT_PASSPHRASE`. Never upload plain audio as an artifact of a public repository: artifacts of public repositories can be downloaded by any signed-in GitHub user.

## What is public, what is not

Public: this repository, the inputs of every run (including `text`, `items` and `output_name`), the logs, the step summary (settings only, never the text), the file name.

Private: the reference clip, the private repository, the content of `text_file`, the generated audio.

So: put anything sensitive in a file of the private repository and pass `text_file`. Inline `text` triggers a warning. Synthetic audio of a real voice should be labelled as such when published.

## Good to know

- First run: about 10 to 20 minutes (torch CPU, the ~3 GB of Chatterbox models, ffmpeg). Later runs reuse the cache of the models only; the synthesized audio is never cached.
- Speed on a public runner (4 vCPU) is an estimate, roughly 10 to 15 times real time. The job times out at 120 minutes.
- Public repositories have free Actions minutes; check the current limits on GitHub if you generate a lot.

## Development

```
pip install -r requirements-dev.txt
python -m pytest
```

Rules for contributors and agents are in [AGENTS.md](AGENTS.md): TDD, and every increment delivered as a zip plus the list of `rm` commands.
