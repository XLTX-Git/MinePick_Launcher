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

## CR-3 - Cover crashes no rule recognises (P1)

**Today** a complete vanilla crash report (`tests/data/crash_samples/vanilla_crash_report.txt`) falls
through to "unknown": every rule matches a specific signature, and nothing handles a plain exception.

**Done** a general tier: stack frames inside `mods/<jar>` produce a medium-confidence "suspect mod"
finding; vanilla `NullPointerException` / render / state exceptions get their own advice. The dialog
also surfaces up to two secondary candidates instead of one winner.

## CR-4 - Advice that can be followed (P2)

**Today** the dialog can run an action button (set memory, disable the mod, open the mods folder,
view help), but most rules still give a single advice sentence.

**Done** high-frequency rules carry two or three ordered steps with values interpolated.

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

**Progress 2026-12-13** the four tabs exist (Appearance / Game / Downloads / Advanced): labels in
nine languages, the tools page QSS reused, the last tab remembered, `open_tab(key)` for jumps.
The first step - the grid - is still open.

**Done 2026-12-13** the four tabs, the hints in the label column and the editable memory
field (spin box <-> slider) are in. The Java page merged into the Game tab, the rail went
from nine entries to eight, and every published screenshot was re-rendered.
