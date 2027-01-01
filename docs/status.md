English | [简体中文](status_zh.md)

# Project status

> Snapshot taken on **2026-12-04**, at commit `6a04ddd` on `main`. This file records a moment, not a
> promise: once `main` moves, re-run the commands below and update the date, the commit and the numbers
> instead of trusting what is written here.

## Where the repository is

| | |
|---|---|
| Branch | `main`, identical to `origin/main` (0 ahead, 0 behind) |
| Working tree | clean; only the untracked `tmp/` scratch directory |
| Last ten commits | UI fixes and documentation: honest screenshot data, Chinese names gated to Simplified Chinese, Qt traps moved into the contributing guide, the UI glossary, README trim, screenshot layout |
| Commits since the last full gate | **39** (the full `ui_regression.py --quick` last ran at `b41bef6`) |

## Version and release state

| | |
|---|---|
| `launcher.__version__` | **0.5.0** |
| `pyproject.toml` | **0.5.0** |
| Nine README banners | **0.4.2** |
| Newest tag | **v0.4.2** |
| `Releases/` | built 2026-10-17 (EXE 65.2 MB, `Source_code.zip` 3.7 MB) |
| `dist/` | EXE built 2026-11-22, signature `Valid` (66.4 MB); `Source_code.zip` still the 2026-10-17 one |
| `CHANGELOG.md` | has a `0.5.0 (unreleased, in development)` section |
| `docs/release_notes_v0.5.0.md` | written, bilingual, including the known-issues section |

So the 0.5.0 work is in the tree and described, and nothing has been published: banner, tag and release
artifacts all still say 0.4.2. The release steps live in [`github_release.md`](github_release.md).

## CI

The last run on `main` (`6a04ddd`) is green: `lint`, `test (ubuntu-latest)` and `test (windows-latest)`.
That run covered the 66-file subset in `@.github/ci-tests.txt`.

Fast CI continues to run the subset on pushes to `main`, pull requests and manual
dispatch. The separate **Full tests** workflow runs `python -m pytest -q tests` on Windows and Ubuntu
daily at 19:17 UTC and on manual dispatch. Fast CI cannot cancel those runs.

## Test evidence

- The whole suite last ran green at `b41bef6`; the 39 commits after it have not had a full run.
- Since then: the CI subset (820 tests) was reproduced locally, and the suites a change touched were run
  individually (the Chinese-name gate 26, the mods/content/i18n group 114, documentation checks 30).
- A green CI plus green targeted suites is not the same claim as a green full gate; the release checklist
  asks for the full run before publishing.

## Documentation

| | |
|---|---|
| Agent guide | `AGENTS.md`; `CLAUDE.md` is a one-line `@AGENTS.md` import |
| Contributing | `CONTRIBUTING.md` + `CONTRIBUTING_zh.md`, including the Qt traps and the product invariants |
| UI glossary | `docs/glossary.md`, 51 labels, checked against the language tables by a test |
| Technical docs | `docs/code_signing.md`, `docs/github_release.md`, `docs/theming.md`, each with a `_zh` twin |
| READMEs | nine, about 150 lines each after the trim, screenshots in a three-row two-column grid |
| Screenshots | 20 files under `docs/screenshots/`, re-rendered from data verified against Mojang's manifest and the Modrinth API |

## Known gaps

- **Full gate on the current commit** has not been run (see Test evidence).
- **Release actions** are pending by design: the README banners, `tests/test_release_version.py`, the
  tag, `Releases/` and the GitHub release all wait for the maintainer.

## Refreshing this file

```powershell
git log --oneline -10                     # what moved
git rev-list --count b41bef6..main        # commits since the last full gate
python tools/ui_regression.py --quick     # the gate (about 35 minutes)
python -m pytest -q                       # the full suite (about 22 minutes)
```

Then update the date and commit at the top, the two tables, and the test evidence. Do not add a second
status document: this is the one.
