# SPDX-FileCopyrightText: 2026 WDNDXLTX
# SPDX-License-Identifier: GPL-3.0-only
#
# This file is part of MinePick Launcher.
#
# MinePick Launcher is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# MinePick Launcher is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with MinePick Launcher. If not, see <https://www.gnu.org/licenses/>.

"""Crash diagnosis dialog: opens on the overlay, never for a clean exit, Esc closes it."""

from __future__ import annotations

import gc
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from gui.dialogs.crash_dialog import (
    CrashDiagnosisDialog,
    context_for_launch,
    diagnose_after_exit,
)
from gui.overlay import EXIT_MS

SAMPLES = Path(__file__).parent / "data" / "crash_samples"


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


def _game_with_log(ws_tmp: Path, sample: str) -> Path:
    """A game directory whose logs/latest.log is one of the sample logs."""
    game = ws_tmp / "mc"
    logs = game / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SAMPLES / sample, logs / "latest.log")
    return game


def test_clean_exit_never_pops_a_dialog(app, ws_tmp):
    game = ws_tmp / "mc"
    game.mkdir(parents=True, exist_ok=True)
    window = QWidget()
    try:
        context = context_for_launch(game_dir=game, exit_code=0, started=0.0)
        assert diagnose_after_exit(window, context) is None
    finally:
        window.close()


def test_auto_analysis_off_never_pops_a_dialog(app, ws_tmp):
    game = _game_with_log(ws_tmp, "oom.latest.log")
    window = QWidget()
    try:
        context = context_for_launch(
            version_id="1.20.1", game_dir=game, exit_code=1, started=0.0
        )
        assert diagnose_after_exit(window, context, auto_analyse=False) is None
    finally:
        window.close()


def test_failing_exit_shows_the_diagnosis(app, ws_tmp):
    game = _game_with_log(ws_tmp, "oom.latest.log")
    window = QWidget()
    window.resize(800, 600)
    window.show()
    app.processEvents()
    dialog = None
    try:
        context = context_for_launch(
            version_id="1.20.1", game_dir=game, exit_code=1, started=0.0
        )
        dialog = diagnose_after_exit(window, context)
        assert dialog is not None
        app.processEvents()
        assert dialog.overlay.isVisible()
        # No identifier is rendered: the body carries the cause in the user's language.
        assert "MPL-" not in dialog.body_label.text()
        assert dialog.body_label.text()  # the localized explanation is not empty
        labels = {b.text() for b in dialog.overlay.findChildren(QPushButton)}
        # The four fixed buttons are always there; action buttons come from the matched rule.
        assert {"查看日志", "导出诊断报告", "复制摘要", "知道了"} <= labels
        assert not any(label.endswith(("-", "–")) for label in labels)
        QTest.keyClick(dialog.overlay, Qt.Key.Key_Escape)
        # The overlay fades out before it hides (S3), so wait for the exit animation to finish.
        QTest.qWait(EXIT_MS + 80)
        app.processEvents()
        assert not dialog.overlay.isVisible()
    finally:
        if dialog is not None:
            dialog.close()
        window.close()


def test_the_dialog_shows_the_environment_it_was_drawn_from(app, ws_tmp):
    """Java, heap, mod count and exit code were only in the exported file; they are on screen now."""
    game = _game_with_log(ws_tmp, "oom.latest.log")
    window = QWidget()
    window.resize(800, 600)
    window.show()
    app.processEvents()
    dialog = None
    try:
        context = context_for_launch(
            version_id="1.20.1",
            game_dir=game,
            exit_code=1,
            started=0.0,
            memory_gb=4.0,
            java_major=17,
        )
        dialog = diagnose_after_exit(window, context)
        assert dialog is not None
        app.processEvents()
        strip = dialog.environment_label
        assert strip.text()
        assert "4 GB" in strip.text()  # the heap the diagnosis reasoned about
        assert "17" in strip.text()  # the Java it ran on
        assert "1" in strip.text()  # exit code
        assert strip is not dialog.body_label
    finally:
        if dialog is not None:
            dialog.close()
        window.close()


def test_a_stale_blur_setting_cannot_turn_the_blur_off(app, ws_tmp, monkeypatch):
    """The "blur dialogs" setting is gone: the backdrop is always the blurred snapshot.

    A configuration file written by an older version still carries ``blur_dialogs: false`` (the key
    is deliberately left in the model, it is simply never read again and there is no migration), so
    this pins the accepted consequence: such a user gets the blur too.
    """
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data_stale_blur"))
    from launcher import config as config_mod

    cfg, cfg_path = config_mod.load()
    cfg.blur_dialogs = False
    config_mod.save(cfg, cfg_path)

    game = _game_with_log(ws_tmp, "oom.latest.log")
    window = QWidget()
    window.resize(800, 600)
    window.show()
    app.processEvents()
    dialog = None
    try:
        context = context_for_launch(
            version_id="1.20.1", game_dir=game, exit_code=1, started=0.0
        )
        dialog = diagnose_after_exit(window, context)
        assert dialog is not None
        app.processEvents()
        assert dialog.overlay.snapshot is not None  # a blurred backdrop, not the bare dimmed scrim
    finally:
        if dialog is not None:
            dialog.close()
        window.close()


def test_launch_instance_buttons_navigate(app, ws_tmp, monkeypatch):
    """实例选择 opens the card grid on the current instance; 实例设置 opens its settings tab."""
    import json

    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data_nav"))
    from launcher import config as config_mod

    game = ws_tmp / "mc"
    version_id = "1.20.1"
    folder = game / "versions" / version_id
    folder.mkdir(parents=True)
    (folder / (version_id + ".json")).write_text(
        json.dumps({"id": version_id}), encoding="utf-8"
    )
    cfg, cfg_path = config_mod.load()
    cfg.game_dir = game
    config_mod.save(cfg, cfg_path)

    from gui.main_window import MainWindow
    from gui.pages.instance_detail import TAB_SETTINGS

    window = None
    try:
        window = MainWindow()
        launch = window.pages["launch"]
        launch.set_version_id(version_id)
        instances = window.pages["instances"]

        launch.select_instance_button.click()
        app.processEvents()
        assert window.stack.currentWidget() is instances
        # 实例选择 now lands on the grid, scrolled to the current card - not on its detail page.
        assert instances.current_view() is instances.view_stack.widget(0)
        assert instances._current_name() == version_id
        assert instances.detail.instance_id == version_id

        launch.instance_settings_button.click()
        app.processEvents()
        assert window.stack.currentWidget() is instances
        assert instances.detail.stack.currentIndex() == TAB_SETTINGS

        launch.account_button.click()
        app.processEvents()
        assert window.stack.currentWidget() is window.pages["account"]
    finally:
        if window is not None:
            window.close()
            app.processEvents()


def test_record_and_load_diagnosis_roundtrip(app, ws_tmp):
    """The recorded summary survives a restart and tolerates a missing or corrupt file."""
    from gui.dialogs.crash_dialog import load_recorded_diagnosis, record_diagnosis
    from launcher.diagnostics import diagnose

    game = _game_with_log(ws_tmp, "oom.latest.log")
    diagnosis = diagnose(context_for_launch(game_dir=game, exit_code=1, started=0.0))
    folder = ws_tmp / "instance"
    written = record_diagnosis(folder, diagnosis)
    assert written is not None and written.is_file()

    record = load_recorded_diagnosis(folder)
    assert record is not None
    assert "code" not in record  # identifiers stay out of the recorded summary
    assert record["lines"] and record["recorded_at"]

    assert load_recorded_diagnosis(ws_tmp / "nothing-here") is None
    (folder / "diagnosis.json").write_text("{ not json", encoding="utf-8")
    assert load_recorded_diagnosis(folder) is None


def test_diagnostics_tab_shows_the_recorded_summary(app, ws_tmp, monkeypatch):
    """The instance's diagnosis tab reads diagnosis.json and shows the summary, never an id."""
    import json

    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data_diag"))
    from launcher import config as config_mod

    game = ws_tmp / "mc"
    version_id = "1.20.1"
    folder = game / "versions" / version_id
    folder.mkdir(parents=True)
    (folder / (version_id + ".json")).write_text(
        json.dumps({"id": version_id}), encoding="utf-8"
    )
    (folder / "diagnosis.json").write_text(
        json.dumps(
            {
                "phase": "fatal",
                "confidence": "high",
                "recorded_at": 1.0,
                "lines": ["可能原因：内存不足", "建议：调高内存上限"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cfg, cfg_path = config_mod.load()
    cfg.game_dir = game
    config_mod.save(cfg, cfg_path)

    from gui.main_window import MainWindow
    from gui.pages.instance_detail import TAB_DIAGNOSIS

    window = None
    try:
        window = MainWindow()
        page = window.pages["instances"]
        assert page.select_instance(version_id)
        app.processEvents()
        detail = page.detail
        detail.set_tab(TAB_DIAGNOSIS)
        # The tab reads diagnosis.json and the log tail on a worker now, so one processEvents is not
        # enough: pump until it renders (or let the assertion report what it saw).
        for _ in range(300):
            app.processEvents()
            if detail.diagnosis_body.text():
                break
            time.sleep(0.01)
        assert "内存不足" in detail.diagnosis_body.text()
        assert detail.diagnosis_empty.isVisible() is False
        assert detail.diagnosis_copy_button.isEnabled() is True
        detail.copy_diagnosis()
        copied = QApplication.clipboard().text()
        assert "内存不足" in copied and "java_class_version" not in copied
    finally:
        if window is not None:
            window.close()
            app.processEvents()


def test_dialog_renders_from_a_prepared_diagnosis(app, ws_tmp):
    """The dialog itself takes any diagnosis: build one directly from the knowledge base."""
    from launcher.diagnostics import diagnose

    game = _game_with_log(ws_tmp, "mixin_failure.latest.log")
    window = QWidget()
    window.resize(700, 500)
    window.show()
    app.processEvents()
    dialog = None
    try:
        diagnosis = diagnose(
            context_for_launch(version_id="1.20.1", game_dir=game, exit_code=1, started=0.0)
        )
        dialog = CrashDiagnosisDialog(window, diagnosis)
        dialog.show()
        app.processEvents()
        assert "MPL-" not in dialog.body_label.text()
        assert dialog.body_label.text().splitlines() == dialog._body_lines
    finally:
        if dialog is not None:
            dialog.close()
        window.close()

def test_the_dialog_offers_the_rules_action_as_a_button(app, ws_tmp):
    """A rule's suggestion becomes a button, and the body stops printing it as a bullet."""
    from gui import i18n
    from launcher.diagnostics import diagnose

    game = _game_with_log(ws_tmp, "wrong_java.latest.log")
    window = QWidget()
    window.show()
    app.processEvents()
    dialog = None
    try:
        diagnosis = diagnose(
            context_for_launch(version_id="1.20.1", game_dir=game, exit_code=1, started=0.0)
        )
        assert diagnosis.primary.actions, "this rule suggests viewing help"
        dialog = CrashDiagnosisDialog(window, diagnosis)
        dialog.show()
        app.processEvents()

        labels = [button.text() for button in dialog.overlay.findChildren(QPushButton)]
        assert i18n.tr("diagnosis.action.open_help") in labels
        assert "diagnosis.section.actions" not in dialog.body_label.text()
        assert i18n.tr("diagnosis.section.actions") in "\n".join(dialog._copy_lines)
    finally:
        if dialog is not None:
            dialog.close()
        window.close()
        app.processEvents()


def test_disabling_a_mod_renames_the_jar(ws_tmp):
    """The shared helper every disable button calls: the jar stays, the loader stops seeing it."""
    from gui.diagnosis_actions import disable_mod_file, mod_file

    jar = ws_tmp / "sodium.jar"
    jar.write_bytes(b"PK\x03\x04")
    target = mod_file(ws_tmp, "sodium.jar")
    assert target == jar
    disabled = disable_mod_file(target)
    assert disabled.name == "sodium.jar.disabled"
    assert disabled.is_file() and not jar.exists()
    assert mod_file(ws_tmp, "sodium.jar") is None


def _dismiss_button(overlay) -> QPushButton:
    """The 关闭 button inside a shown overlay (the only primary button on the card)."""
    for button in overlay.findChildren(QPushButton):
        if button.objectName() == "primaryButton":
            return button
    raise AssertionError("no dismiss button")


def test_dismissing_still_works_when_the_caller_kept_no_reference(app, ws_tmp):
    """The launch page used to drop the returned dialog; 关闭 then did nothing and the card stayed.

    The button connects to a method of the dialog object, so a dropped object used to mean a dead slot.
    The overlay now reports its own dismissal and the dialog keeps itself alive on the window until then.
    """
    game = _game_with_log(ws_tmp, "oom.latest.log")
    window = QWidget()
    window.resize(800, 600)
    window.show()
    app.processEvents()
    overlay = None
    try:
        context = context_for_launch(
            version_id="1.20.1", game_dir=game, exit_code=1, started=0.0
        )
        dialog = diagnose_after_exit(window, context)
        assert dialog is not None
        overlay = dialog.overlay
        del dialog  # exactly what `diagnose_after_exit(window, context)` alone did at the call site
        gc.collect()
        app.processEvents()
        assert overlay.isVisible()
        _dismiss_button(overlay).click()

        QTest.qWait(EXIT_MS + 120)
        app.processEvents()
        assert not overlay.isVisible()
    finally:
        if overlay is not None:
            overlay.hide()
        window.close()


def test_dismissing_during_the_entrance_animation_still_hides(app, ws_tmp):
    """A click right after the card appears must not leave the overlay stuck mid-fade."""
    game = _game_with_log(ws_tmp, "oom.latest.log")
    window = QWidget()
    window.resize(800, 600)
    window.show()
    app.processEvents()
    dialog = None
    try:
        context = context_for_launch(
            version_id="1.20.1", game_dir=game, exit_code=1, started=0.0
        )
        dialog = diagnose_after_exit(window, context)
        assert dialog is not None
        app.processEvents()  # the entrance fade has just started
        dialog.overlay._animate_out()  # what 关闭 does, before the entrance finished
        QTest.qWait(EXIT_MS + 120)
        app.processEvents()
        assert not dialog.overlay.isVisible()
        assert dialog.overlay._exit_animation is None
    finally:
        if dialog is not None:
            dialog.close()
        window.close()


def test_the_window_forgets_a_dismissed_dialog(app, ws_tmp):
    """The reference that keeps the slots alive has to go away again, or every crash leaks one."""
    game = _game_with_log(ws_tmp, "oom.latest.log")
    window = QWidget()
    window.resize(800, 600)
    window.show()
    app.processEvents()
    dialog = None
    try:
        context = context_for_launch(
            version_id="1.20.1", game_dir=game, exit_code=1, started=0.0
        )
        dialog = diagnose_after_exit(window, context)
        assert dialog is not None
        assert dialog in getattr(window, "_diagnosis_dialogs", [])
        QTest.keyClick(dialog.overlay, Qt.Key.Key_Escape)
        QTest.qWait(EXIT_MS + 120)
        app.processEvents()
        assert getattr(window, "_diagnosis_dialogs", []) == []
    finally:
        window.close()

@pytest.fixture
def diagnosis_detail(app, ws_tmp, monkeypatch):
    from gui.pages.instance_detail import InstanceDetail
    from launcher import config

    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data"))
    for game, name in (("one", "A"), ("one", "B"), ("two", "A")):
        folder = ws_tmp / game / "versions" / name
        folder.mkdir(parents=True)
        (folder / f"{name}.json").write_text('{"id":"' + name + '"}', encoding="utf-8")
    cfg, path = config.load()
    cfg.game_dir = ws_tmp / "one"
    config.save(cfg, path)
    detail = InstanceDetail()
    try:
        detail.set_instance("A")
        yield detail
    finally:
        detail.deleteLater()


@pytest.mark.parametrize("change", ["instance", "folder", "before_reload", "clear", "rerun"])
def test_old_analysis_cannot_publish_logs_or_errors(diagnosis_detail, ws_tmp, monkeypatch, change):
    from gui.pages import instance_detail as module
    from launcher import config

    detail = diagnosis_detail
    jobs = []
    monkeypatch.setattr(module, "run_in_background", lambda *args, **kw: jobs.append(kw))
    detail.refresh_diagnosis()
    old = jobs[-1]
    if change == "instance":
        detail.set_instance("B")
    elif change in ("folder", "before_reload"):
        cfg, path = config.load()
        cfg.game_dir = ws_tmp / "two"
        config.save(cfg, path)
        if change == "folder":
            detail.set_instance("A")
    elif change == "clear":
        detail.set_instance(None)
    else:
        detail.refresh_diagnosis()
    old["on_error"]("stale failure")
    status = detail.diagnosis_loading.text()
    old["on_result"](module._DiagnosisPayload(None, None, "A.log", "private A", 1))
    assert not detail._diagnosis_ready
    assert not detail.log_view.toPlainText()
    assert "stale failure" not in status
    assert detail._diagnosis_pending == (change == "rerun")
    if change == "rerun":
        jobs[-1]["on_result"](module._DiagnosisPayload(None, None, "new.log", "fresh", 0))
        assert detail.log_view.toPlainText() == "fresh"
        detail.refresh_diagnosis()
        assert not detail.log_view.toPlainText()
        assert not detail.log_path_label.text()


def test_diagnosis_repair_is_bound_to_the_original_instance(diagnosis_detail, monkeypatch):
    from gui.pages import instance_detail as module
    from launcher.diagnostics.engine import ResolvedAction

    detail = diagnosis_detail
    writes = []
    monkeypatch.setattr(module, "set_instance_settings", lambda *a, **kw: writes.append((a, kw)))
    button = detail._action_button(ResolvedAction("set_memory", (("memory", "4"),)), None)
    detail.set_instance("B")
    button.click()
    assert not writes
    detail._action_button(ResolvedAction("set_memory", (("memory", "4"),)), None).click()
    assert writes == [(("B",), {"game_dir": detail.game_dir, "memory_gb": 4.0})]


def test_diagnosis_rechecks_after_mod_confirmation(diagnosis_detail, monkeypatch):
    from gui.pages import instance_detail as module
    from launcher.diagnostics.engine import ResolvedAction

    detail = diagnosis_detail
    jar = detail.resolved.mods_dir / "bad.jar"
    jar.parent.mkdir(parents=True, exist_ok=True)
    jar.write_bytes(b"mod")
    button = detail._action_button(ResolvedAction("disable_mod", (("mod", jar.name),)), None)

    def switch(*args):
        detail.set_instance("B")
        return True

    monkeypatch.setattr(module.inwindow_dialog, "question", switch)
    button.click()
    assert jar.is_file()


@pytest.mark.parametrize("source", ["launch", "detail"])
def test_each_exit_keeps_its_own_log_and_diagnosis(app, ws_tmp, monkeypatch, source):
    from gui.dialogs import crash_dialog
    from gui.pages import instance_detail, launch_page
    from gui.workers import GameRunResult
    from launcher import config
    from launcher.launch.runner import CAPTURED_LOG_NAME

    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data"))
    cfg, path = config.load()
    cfg.auto_crash_analysis = True
    config.save(cfg, path)
    contexts = []
    monkeypatch.setattr(
        crash_dialog, "diagnose_after_exit", lambda parent, context, **kw: contexts.append(context)
    )
    page = launch_page.LaunchPage() if source == "launch" else instance_detail.InstanceDetail()
    threads, jobs = [], []
    monkeypatch.setattr(launch_page, "start_game_process", threads.append)
    monkeypatch.setattr(
        instance_detail, "run_in_background", lambda task, **kw: jobs.append((task, kw))
    )
    monkeypatch.setattr(
        instance_detail, "run_process",
        lambda argv, cwd, **kw: SimpleNamespace(exit_code=1, tail=[cwd.name]),
    )
    try:
        for name in ("A", "B"):
            game = ws_tmp / name
            resolved = SimpleNamespace(id=name, game_dir=game, launch_dir=game)
            prepared = SimpleNamespace(
                command=SimpleNamespace(argv=["java"], cwd=game),
                version=SimpleNamespace(id=name), java=SimpleNamespace(major=17),
                account=SimpleNamespace(username="Tester"), isolated=True,
            )
            page._on_prepared(("ok", prepared, resolved))
        for index, name in enumerate(("A", "B")):
            game = ws_tmp / name
            if source == "launch":
                threads[index].exited.emit(GameRunResult(1, [name], 1.0, game))
                threads[index].finished.emit()
            else:
                task, callbacks = jobs[index]
                callbacks["on_result"](task())
            context = contexts[index]
            assert (context.version_id, context.instance.id, context.launch_dir) == (name, name, game)
            assert context.captured_output == (name,)
            assert (game / "logs" / CAPTURED_LOG_NAME).read_text(encoding="utf-8").strip() == name
    finally:
        page.deleteLater()


def test_a_clean_exit_opens_no_dialog(app, ws_tmp):
    """Closing the game window is not a crash: exit 0 with logs must stay quiet."""

    from gui.pages.launch_page import LaunchPage

    page = LaunchPage()
    try:
        shown = []
        page._diagnose = lambda *args, **kwargs: shown.append(args)

        class _Run:
            exit_code = 0

            class cwd:
                pass

        run = _Run()
        page._game_closing = False
        page._on_game_exit((run, [], 0.0))
        assert shown == [], "a clean exit ran the diagnosis"
    finally:
        page.deleteLater()


def test_a_crash_still_opens_the_dialog(app, ws_tmp):
    from gui.pages.launch_page import LaunchPage

    page = LaunchPage()
    try:
        shown = []
        page._diagnose = lambda *args, **kwargs: shown.append(args)

        class _Run:
            exit_code = 1

            class cwd:
                pass

        page._game_closing = False
        page._on_game_exit((_Run(), [], 0.0))
        assert shown, "a non-zero exit no longer diagnoses"
    finally:
        page.deleteLater()

def test_a_non_zero_exit_with_a_shutdown_line_is_a_normal_quit(app, ws_tmp):
    """Minecraft can return non-zero when it is closed from its own window button.

    The log ends with its own shutdown line in that case, so the exit code alone must not decide.
    """
    from gui.pages.launch_page import LaunchPage

    class _Run:
        exit_code = 1
        cwd = ws_tmp

        def __init__(self, tail):
            self.tail = tail

    page = LaunchPage()
    try:
        shown: list[tuple] = []
        page._diagnose = lambda *args, **kwargs: shown.append(args)
        page._game_closing = False

        page._on_game_exit((_Run(["[Render thread/INFO]: crash"]), [], 0.0))
        assert shown, "a failure without a shutdown line must still diagnose"

        shown.clear()
        page._on_game_exit((_Run(["[Render thread/INFO]: Stopping!"]), [], 0.0))
        assert not shown, "a logged shutdown was still reported as a crash"
    finally:
        page.deleteLater()
