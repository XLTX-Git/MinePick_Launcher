English | [简体中文](backlog_zh.md)

# Backlog

> Accepted work, as of **2026-12-13**, commit `981119b`. This is not a wish list: every item names
> something that is wrong or missing today, what "done" looks like, and where it lives. Delete an
> item when it ships; do not let it drift into a second status page (`status.md` is the snapshot of
> where the project stands, this file is what it still owes).

## This round - settings and Java (done 2026-12-13)

Four tabs (Appearance / Game / Downloads / Advanced), the grid with hints in the label column,
an editable memory value, the Java manager folded into the Game tab, the rail down from nine
entries to eight, and all twelve published screenshots re-rendered. Full suite and gate green.
What is left is listed below.

## CR-4 - Advice that can be followed (P2)

**Today** the dialog can run an action button (set memory, disable the mod, open the mods folder,
view help), but most rules still give a single advice sentence.

**Done** high-frequency rules carry two or three ordered steps with values interpolated.

## CR-6 - The dialog should show its environment (P4)

**Today** memory, Java, mod count and exit code exist in the facts but appear only in the exported
text file.

**Done** a compact environment strip in the dialog, and `diagnosis_zh.png` / `diagnosis_en.png`
re-rendered once it lands (the identifier is already gone from both).

## DOC-2 - `status.md` needs a refresh at release time

It is a dated snapshot by design; the commit count and the CI/run numbers in it expire quickly. Update
it in the release commit rather than adding a second status page.

## REL-1 - Release 0.5.0 (maintainer only)

Version banners in the nine READMEs, `tests/test_release_version.LAST_RELEASED`, a full `pytest -q`, the
`ui_regression.py --quick` gate, `MINE_PICK_SLOW_TESTS=1`, a rebuilt and signed EXE with an elevated
smoke run, a regenerated `Source_code.zip`, refreshed `Releases/`, the `v0.5.0` tag and the GitHub
release. Steps live in [`github_release.md`](github_release.md).

