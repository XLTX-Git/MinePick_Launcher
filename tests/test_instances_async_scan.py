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

"""The instances page reads its folder on a worker, with a placeholder and a scan generation.

Building the page and entering it used to call ``list_instances`` (and per-row version/mod/save
counts) synchronously on the GUI thread. Now the scan runs on the pool, the pane shows the
loading hint until the answer arrives, and a superseded scan is dropped instead of overwriting a
newer one (the fast page-switch case).
"""

from __future__ import annotations

import json
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import QApplication

from gui import i18n
from launcher import config as config_mod
from launcher.instances import INSTANCE_META_FILENAME, Instance


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


@pytest.fixture(autouse=True)
def _zh_cn():
    i18n.set_language("zh_cn")
    yield
    i18n.set_language("zh_cn")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    def _fail(**kw):
        raise RuntimeError("offline test")

    monkeypatch.setattr("gui.pages.versions_page.fetch_manifest", _fail)
    monkeypatch.setattr("launcher.mods.modrinth._client", _fail)
    monkeypatch.setattr("gui.pages.java_page.list_java", lambda *a, **kw: [])


def _wait_for_workers(app, timeout_ms: int = 5000) -> None:
    QThreadPool.globalInstance().waitForDone(timeout_ms)
    for _ in range(8):
        app.processEvents()


def _wait_until(app, predicate, timeout_s: float = 3.0) -> bool:
    """Pump the GUI loop until the worker has visibly started/finished (events, not just the pool)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        app.processEvents()
        time.sleep(0.01)
    return bool(predicate())


def _make_instance(game, version_id: str, *, version_type: str = "release") -> None:
    folder = game / "versions" / version_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{version_id}.json").write_text(
        json.dumps({"id": version_id, "type": version_type, "mainClass": "x"}), encoding="utf-8"
    )
    meta = Instance(id=version_id, display_name=version_id, note="", created_at=1.0)
    (folder / INSTANCE_META_FILENAME).write_text(
        json.dumps(meta.model_dump(mode="json")), encoding="utf-8"
    )


def _game_with_two_instances(ws_tmp):
    game = ws_tmp / "mc"
    _make_instance(game, "1.20.1")
    _make_instance(game, "26w02a", version_type="snapshot")
    return game


def _configure(monkeypatch, ws_tmp, game):
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data"))
    monkeypatch.setenv("MINECRAFT_GAME_DIR", str(game))
    cfg, cfg_path = config_mod.load()
    cfg.game_dir = game
    cfg.ui_language = "zh_cn"
    config_mod.save(cfg, cfg_path)


@pytest.fixture
def delayed_scan(monkeypatch, ws_tmp):
    """Hold the first scan's reply until after the navigation request."""
    from gui.pages import instances_page

    current, other = ws_tmp / "main", ws_tmp / "other"
    for game in (current, other):
        _make_instance(game, "shared")
    _make_instance(other, "only-other")
    _configure(monkeypatch, ws_tmp, current)
    cfg, path = config_mod.load()
    cfg.add_game_folder(other)
    cfg.selected_instance = "shared"
    config_mod.save(cfg, path)
    replies = []
    original = instances_page.run_in_background

    def delay(task, *args, **kwargs):
        if task.__name__ == "_scan_task":
            replies.append(lambda: kwargs["on_result"](task(*args)))
            return None
        return original(task, *args, **kwargs)

    monkeypatch.setattr(instances_page, "run_in_background", delay)
    return current, other, replies


@pytest.mark.parametrize("method", ["select_instance", "reveal_instance"])
def test_delayed_first_scan_prefers_the_current_folder(app, delayed_scan, method):
    from gui.pages.instances_page import InstancesPage

    current, other, replies = delayed_scan
    page = InstancesPage()
    try:
        assert replies and not page.cards()
        assert getattr(page, method)("shared")
        assert config_mod.active_game_dir() == current
        assert page.detail.game_dir == current
        replies.pop()()
        assert page.detail.instance_id == "shared"
        assert page._game_dir == current
        # An unqualified lookup can still switch after confirming a real miss.
        assert page.select_instance("only-other")
        assert page.detail.game_dir == other
    finally:
        page.deleteLater()
        _wait_for_workers(app)


@pytest.mark.parametrize("source", ["list", "settings", "versions"])
def test_cross_page_request_keeps_the_source_folder(app, delayed_scan, monkeypatch, source):
    from gui.main_window import MainWindow

    current, other, replies = delayed_scan
    window = MainWindow()
    try:
        if source == "versions":
            versions = window.pages["versions"]
            monkeypatch.setattr(versions, "_selected_id", lambda: "shared")
            request = versions.open_instance_selected
        else:
            launch = window.pages["launch"]
            launch.set_version_id("shared")
            button = launch.select_instance_button if source == "list" else launch.instance_settings_button
            request = button.click

        # The source still shows current/shared when the active folder changes.
        cfg, path = config_mod.load()
        assert cfg.set_active_game_folder(other)
        config_mod.save(cfg, path)
        page = window.pages["instances"]
        page.refresh()
        assert page._game_dir == other and page.card_for("shared") is not None
        request()
        assert replies
        for deliver in replies:
            deliver()
        assert page.detail.instance_id == "shared"
        assert page.detail.game_dir == current
        assert config_mod.active_game_dir() == current
    finally:
        window.close()
        window.deleteLater()
        _wait_for_workers(app)


def test_explicit_folder_never_substitutes_another_copy(app, delayed_scan, monkeypatch):
    from gui.pages import instances_page

    current, other, _ = delayed_scan
    page = instances_page.InstancesPage()
    try:
        assert not page.reveal_instance("only-other", game_dir=current)
        assert config_mod.active_game_dir() == current
        monkeypatch.setattr(instances_page, "folder_switch_block_reason", lambda window: "busy")
        assert not page.open_instance("shared", game_dir=other)
        assert config_mod.active_game_dir() == current
        assert page.detail.instance_id is None
    finally:
        page.deleteLater()
        _wait_for_workers(app)


def test_failed_scan_cannot_trigger_another_folder(app, delayed_scan, monkeypatch):
    from gui.pages import instances_page

    current, _, _ = delayed_scan
    original = instances_page.list_instances

    def unreadable(game_dir):
        if game_dir == current:
            raise PermissionError("unreadable")
        return original(game_dir)

    monkeypatch.setattr(instances_page, "list_instances", unreadable)
    page = instances_page.InstancesPage()
    try:
        assert not page.select_instance("shared")
        assert config_mod.active_game_dir() == current
    finally:
        page.deleteLater()


def test_stale_use_button_cannot_select_another_folders_copy(app, delayed_scan):
    from gui.main_window import MainWindow

    _, other, _ = delayed_scan
    window = MainWindow()
    try:
        page = window.pages["instances"]
        page.refresh()
        cfg, path = config_mod.load()
        assert cfg.set_active_game_folder(other)
        cfg.selected_instance = "only-other"
        config_mod.save(cfg, path)
        page.card_for("shared").use_button.click()
        assert config_mod.load()[0].selected_instance == "only-other"
        assert config_mod.active_game_dir() == other
    finally:
        window.close()
        window.deleteLater()
        _wait_for_workers(app)


def test_construction_starts_a_background_scan_with_a_visible_placeholder(
    app, monkeypatch, ws_tmp
):
    game = _game_with_two_instances(ws_tmp)
    _configure(monkeypatch, ws_tmp, game)

    from gui.pages import instances_page

    release = threading.Event()
    original = instances_page.InstancesPage._scan_task
    calls: list[int] = []

    def slow_scan(self, generation, *args, **kwargs):
        calls.append(generation)
        release.wait(5.0)
        return original(self, generation, *args, **kwargs)

    monkeypatch.setattr(instances_page.InstancesPage, "_scan_task", slow_scan)

    # A previous test may have left work in the shared pool; without a free worker the constructor
    # would look slow for the wrong reason.
    from PySide6.QtCore import QThreadPool

    QThreadPool.globalInstance().waitForDone(5000)
    started = time.monotonic()
    page = instances_page.InstancesPage()
    elapsed = time.monotonic() - started
    # The claim is "construction does not wait for the scan", not "construction is instant": building
    # the whole page with the shipped sheet applied costs a second or two on a loaded machine, while
    # the scan it must not wait for is held here for five. The blocked event is the sharper witness.
    assert elapsed < 4.5, (
        f"InstancesPage() blocked for {elapsed:.2f}s; the directory scan must run on a worker"
    )
    assert not release.is_set(), "construction waited for the scan to finish" 
    assert _wait_until(app, lambda: bool(calls)), "the constructor never started the background scan"

    # The in-between state is a real hint, not an empty pane and not made-up rows.
    assert page.list_stack.currentWidget() is page.loading_state
    assert page.loading_state.isVisibleTo(page)
    assert page.loading_state.text() == i18n.tr("instances.loading")
    assert page.cards() == [], "a placeholder must not present fake instance rows"

    release.set()
    _wait_for_workers(app)

    assert page.list_stack.currentWidget() is page.content_scroll
    assert set(page.card_ids()) == {"1.20.1", "26w02a"}
    assert page.loading_state.text() == i18n.tr("instances.loading")


def test_a_superseded_scan_cannot_overwrite_the_newer_one(app, monkeypatch, ws_tmp):
    game = _game_with_two_instances(ws_tmp)
    _configure(monkeypatch, ws_tmp, game)

    from gui.pages import instances_page

    gate_first = threading.Event()
    original = instances_page.InstancesPage._scan_task
    generations: list[int] = []

    def controlled_scan(self, generation, *args, **kwargs):
        generations.append(generation)
        if len(generations) == 1:
            gate_first.wait(5.0)  # the first scan is still running when the user comes back
        return original(self, generation, *args, **kwargs)

    monkeypatch.setattr(instances_page.InstancesPage, "_scan_task", controlled_scan)

    page = instances_page.InstancesPage()  # generation 1, blocked
    assert _wait_until(app, lambda: generations == [1]), generations

    applied: list[int] = []
    original_apply = page._apply_scan

    def spy(scan):
        applied.append(scan.generation)
        original_apply(scan)

    monkeypatch.setattr(page, "_apply_scan", spy)

    page.refresh_in_background()  # generation 2: the page was re-entered
    gate_first.set()  # generation 1 finishes late (before or after generation 2, both are valid)
    _wait_for_workers(app)
    assert applied == [2], (
        f"the stale scan overwrote the newer one (applied generations: {applied})"
    )
    assert set(page.card_ids()) == {"1.20.1", "26w02a"}


def test_every_page_entry_starts_a_new_scan(app, monkeypatch, ws_tmp):
    game = _game_with_two_instances(ws_tmp)
    _configure(monkeypatch, ws_tmp, game)

    from gui.pages import instances_page

    original = instances_page.InstancesPage._scan_task
    generations: list[int] = []

    def counting_scan(self, generation, *args, **kwargs):
        generations.append(generation)
        return original(self, generation, *args, **kwargs)

    monkeypatch.setattr(instances_page.InstancesPage, "_scan_task", counting_scan)

    from gui.main_window import NAV_KEYS, MainWindow

    window = MainWindow()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.show()
    try:
        window.sidebar.setCurrentRow(NAV_KEYS.index("instances"))
        _wait_for_workers(app)
        assert len(generations) == 1
        assert set(window.pages["instances"].card_ids()) == {"1.20.1", "26w02a"}

        window.sidebar.setCurrentRow(NAV_KEYS.index("settings"))
        app.processEvents()
        window.sidebar.setCurrentRow(NAV_KEYS.index("instances"))
        _wait_for_workers(app)
        assert len(generations) == 2, "returning to the page did not start a fresh scan"
        assert set(window.pages["instances"].card_ids()) == {"1.20.1", "26w02a"}
        assert window.pages["instances"].list_stack.currentWidget() is (
            window.pages["instances"].content_scroll
        )
    finally:
        window.close()
        app.processEvents()
