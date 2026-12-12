English | [简体中文](backlog_zh.md)

# Backlog

> Accepted work, as of **2026-12-12**, commit `b714a7e`. This is not a wish list: every item names
> something that is wrong or missing today, what "done" looks like, and where it lives. Delete an
> item when it ships; do not let it drift into a second status page (`status.md` is the snapshot of
> where the project stands, this file is what it still owes).

## This round - settings and Java (planned, nothing started)

Scope is UI-1 plus UI-2 and nothing else. Crash-report work (CR-*) and the release (REL-1) stay parked.

**Order** each of the first four steps can be rendered and judged on its own; the screenshots come last:

1. The settings grid: one two-column layout, hints moved into the label column, numbers as spin boxes
   with units, the memory slider beside an editable value, row actions in one column.
2. The four tabs (Appearance / Game / Downloads / Advanced), `QTabWidget` plus the QSS overrides the
   tools page already has, labels in nine languages, last tab remembered.
3. The Java inventory as a section inside the Game tab: runtimes ordered by version, source (managed or
   system), path, instances using each, with install and delete in the same section.
4. Delete `gui/pages/java_page.py`, drop `java` from `NAV_KEYS` and the icon table, and add the
   "install Java N" action to the launch-failure card, opening settings on the Game tab.
5. Re-render all twenty published pictures (twelve pages plus eight title-bar shots): the sidebar
   changed, so every one of them is stale.
6. Run the gate and the settings/navigation tests.

**Files** `gui/pages/settings_page.py`, `gui/pages/java_page.py` (removed), `gui/main_window.py`,
`gui/nav_icons.py`, `gui/pages/launch_page.py`, `gui/resources/style.qss`,
`gui/resources/style_light.qss`, `gui/i18n.py`, `gui/i18n_langs.py`, `tools/shot_pages.py`,
`docs/glossary.md`, `docs/screenshots/`, plus the navigation and settings tests.

**Risks** the settings page is one large builder, so the tab split is where a regression would hide;
the navigation tests that walk `NAV_KEYS` assert on a list that shrinks from nine to eight; the twenty
re-rendered pictures must match the new sidebar or the README contradicts the build.

## CR-2 - An unanswered crash must still say something (P0)

**Today** the fallback finding has no evidence, no suspect mod and no statement of what was read: the
dialog shows four short lines. Measured over the eleven crash samples, both the "unknown" and the
"nothing analysable" cases carry zero evidence lines.

**Done** the fallback carries the suspect mod and jar (both already computed by `CrashStack` /
`CrashModIndex`), the top stack frame, and a "checked" summary: which logs were read, how many lines,
how many mods, how many rules were evaluated.

## CR-3 - Cover crashes no rule recognises (P1)

**Today** a complete vanilla crash report (`tests/data/crash_samples/vanilla_crash_report.txt`) falls
through to "unknown": every rule matches a specific signature, and nothing handles a plain exception.

**Done** a general tier: stack frames inside `mods/<jar>` produce a medium-confidence "suspect mod"
finding; vanilla `NullPointerException` / render / state exceptions get their own advice. The dialog
also surfaces up to two secondary candidates instead of one winner.

## CR-4 - Advice that can be followed (P2)

**Today** 36 of 39 rules carry exactly one advice sentence; the placeholder mechanism supports
arguments but no rule uses one. Thirty rules define `actions`, yet the dialog renders them as body
text - no button.

**Done** high-frequency rules carry two or three ordered steps with values interpolated (allocated
memory, required versus current Java); `actions` become buttons (disable this mod, open the mods
folder, raise memory).

## CR-5 - An export someone can navigate (P3)

**Today** the zip holds the environment file, the mod list and the selected logs. The reader cannot
tell when it was captured, which files were included, whether a log was truncated, or where the
launcher saw its evidence.

**Done** an index at the top (capture time, included files with line counts, truncation note, exit
code) and a clue file quoting the matched lines as `latest.log:128: ...`, explicitly marked as the
launcher's observation rather than a conclusion.

**Also** hardening the sanitizer: key names `token`, `password`, `secret`, `cookie` currently escape
the pattern; a registry of the tokens this session actually received would catch values that are
logged in an unexpected shape; UUIDs, player names and server addresses are untouched.

## CR-6 - The dialog should show its environment (P4)

**Today** memory, Java, mod count and exit code exist in the facts but appear only in the exported
text file.

**Done** a compact environment strip in the dialog, and `diagnosis_zh.png` / `diagnosis_en.png`
re-rendered after CR-1 and this item land (both show the identifier today).

## DEF-1 - `guess_version_type()` misses the new snapshot names

The fallback regex is `^\d{2}w\d{2}`, so `26.4-snapshot-10` and `26.4-pre-2` are treated as releases
when a version JSON carries no `type` and no manifest entry exists. Effect: a wrong label and the
release block icon. Fix: a second pattern plus a test.

## DEF-2 - An unverified known issue sits in the release notes

`docs/release_notes_v0.5.0.md` states that closing the launcher during a download can crash it. That
sentence was carried over from an older README; `MainWindow.closeEvent` now asks
`_confirm_quit_while_downloading` and `tests/test_input_experience.py` covers it. Either confirm the
crash still happens or remove the line - a release note must not warn about a bug that is gone.

## DOC-1 - Two numbers are stale

`AGENTS.md` says "~2 180 tests" (the suite is about 2 215) and `CONTRIBUTING.md` / `CONTRIBUTING_zh.md`
say "~20 minutes" for a full run (measured: about 24).

## DOC-2 - `status.md` needs a refresh at release time

It is a dated snapshot by design; the commit count and the CI/run numbers in it expire quickly. Update
it in the release commit rather than adding a second status page.

## UNV-1 - NeoForge 21.1.5 is unverified

The demo data in `tools/shot_pages.py` lists it; the NeoForge Maven host was unreachable and its
GitHub tags did not show that build. It appears in no published screenshot, so nothing is wrong on
screen - but the value is a guess.

## REL-1 - Release 0.5.0 (maintainer only)

Version banners in the nine READMEs, `tests/test_release_version.LAST_RELEASED`, a full `pytest -q`, the
`ui_regression.py --quick` gate, `MINE_PICK_SLOW_TESTS=1`, a rebuilt and signed EXE with an elevated
smoke run, a regenerated `Source_code.zip`, refreshed `Releases/`, the `v0.5.0` tag and the GitHub
release. Steps live in [`github_release.md`](github_release.md).

## UI-1 - The Java page

**Today** the page is two cards: "managed Java (downloaded by the launcher)" and "detected Java". The
second one is empty in the demo data and takes a third of the screen; the first shows a preview path
and a 118 B runtime, so the capture cannot be published as it stands. The managed runtime shows only a
path and a size; a red "delete" button sits on every row; the version badge repeats the version in the
title.

**The bigger question** why is Java a top-level destination at all? None of its jobs start there:
choosing Java for a version already lives in the instance settings, installing missing Java is a
launch-failure action, and deleting a runtime is rare housekeeping. HMCL has no Java entry in its
navigation (game settings → game Java, plus a "download Java" dialog); PCL CE keeps it under settings.

**Decided 2026-12-12 - option A: fold it into settings.** The Java page leaves `NAV_KEYS` (nine rows
become eight) and the runtime inventory becomes a section inside the settings "Game" tab, with the
install and delete actions in the same section. What stays where it is: the per-instance Java override
in the instance settings, and the version-level Java choice in the version page. The free-text "Java
path" row stays as the manual override, but the list becomes the first thing a reader sees, ordered by
version with the source (managed / system) and the number of instances using each runtime.

Two entry points must exist, because that is how people actually arrive: the failure card for a launch
that could not find a Java gets an "install Java N" action, and that action opens settings on the Game
tab with the install row focused.

**Cost** the sidebar changes, so all twenty published screenshots need re-rendering; the nav key and
icon table, `shot_pages.py` (it calls `window.pages["java"].refresh()`), the settings page, the
glossary (the nav label disappears), and the tests that walk the nav.

## UI-2 - The settings page layout

**Today** one long form with no grouping, and two grids fighting each other: the game-directory row
puts label, value and buttons on three columns, while every other row is a two-column label/control
pair whose control starts at a different edge. Explanations ("leave empty to auto-detect", "the
machine limit is 8 GB", "1 means single-threaded") hang under their controls, so row heights differ
row by row. Action buttons sit in three different places (top-right, far right, and inside the content
column). Numeric settings (download concurrency, chunk count, speed limit) are plain text boxes; the
memory slider shows its value as a separate number instead of an editable field.

**Done** grouped sections with headings (game and instances / Java and memory / downloads), one
two-column grid, explanations as a secondary line in the label column, numbers as spin boxes with
units, the memory slider paired with an editable value, and every row action in the same column.

**Decided 2026-12-12** instead of headings on one long scroll, the page splits into four tabs, reusing
the `QTabWidget` the tools page already styles - so the tab strip costs about ten lines of QSS rather
than a new component:

| Tab | Rows | Contents |
|---|---|---|
| Appearance | 7 | window mode, theme, accent, title-bar colour, radius, font, UI language |
| Game | 7 | game folders, version isolation, Java path, memory, auto memory, game language, after-launch |
| Downloads | 7 | concurrency, chunks, speed limit, meta source, asset source, proxy, CurseForge key |
| Advanced | 3 | online identity, password encryption, icon cache |

The fourth tab keeps the name "advanced": the three rows are real settings an ordinary user never
opens, which is exactly what the word describes. Tab labels must exist in all nine languages; the page
remembers the last tab, and a jump from elsewhere (an instance's Java button, for example) names the
tab it wants.

**Order of work** two steps, each reviewable on its own render:

1. **The grid** - one two-column layout, hints moved into the label column, numbers as spin boxes,
   the memory slider next to an editable value, row actions in one column. No tabs yet, so a render
   already shows whether the form reads properly.
2. **The tabs** - wrap the four groups in a `QTabWidget` (object name `settingsTabs`, QSS mirroring the
   tools page's overrides), add the four labels in nine languages, remember the last tab.

Files: `gui/pages/settings_page.py`, `gui/resources/style.qss`, `gui/resources/style_light.qss`,
`gui/i18n.py`, `gui/i18n_langs.py`, and the settings tests. The page is not among the published
screenshots, so no README picture depends on it.

**Interaction with UI-1** if option A is chosen there, the Java inventory becomes a section inside the
Game tab rather than a page of its own; do not build that section twice.
