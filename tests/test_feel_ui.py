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

"""The settings › game feel rows, the source picker page and its back/cancel paths."""

from __future__ import annotations

import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from launcher.instances import update_instance

SOURCE_OPTIONS = (
    "version:3465\nlang:zh_cn\nfullscreen:true\nkey_key.attack:key.keyboard.f\n"
    "mouseSensitivity:0.35\nfov:0.25\nsoundCategory_master:0.3\n"
)


@pytest.fixture()
def app():
    application = QApplication.instance() or QApplication([])
    from gui.theme import apply_theme

    apply_theme("dark", None, None, "default")
    return application


def _write_version(game, version_id: str) -> None:
    folder = game / "versions" / version_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (version_id + ".json")).write_text(
        json.dumps(
            {
                "id": version_id,
                "type": "release",
                "mainClass": "net.minecraft.client.main.Main",
                "assetIndex": {"id": "5", "url": "https://example.invalid/5.json"},
                "assets": "5",
                "libraries": [],
                "downloads": {
                    "client": {
                        "url": "https://example.invalid/c.jar",
                        "sha1": "0" * 40,
                        "size": 1,
                        "path": "c.jar",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (folder / (version_id + ".jar")).write_bytes(b"jar")


def _prepare(ws_tmp, monkeypatch):
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data_feel"))
    game = ws_tmp / "mc"
    for name in ("old", "fresh"):
        _write_version(game, name)
    (game / "versions" / "old" / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
    update_instance("old", game_dir=game, last_played=50.0)
    update_instance("fresh", game_dir=game, last_played=500.0)
    from launcher import config

    cfg, cfg_path = config.load()
    cfg.game_dir = game
    config.save(cfg, cfg_path)
    return game


def _page(app):
    from gui.pages.settings_page import SettingsPage

    window = QWidget()
    window.resize(1000, 700)
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    page = SettingsPage()
    layout.addWidget(page)
    window.show()
    app.processEvents()
    return window, page


def test_settings_feel_row_offers_three_modes_and_defaults_to_none(app, ws_tmp, monkeypatch):
    _prepare(ws_tmp, monkeypatch)
    window, page = _page(app)
    try:
        assert [page.feel_combo.itemData(i) for i in range(page.feel_combo.count())] == [
            "none",
            "last",
            "instance",
        ]
        assert page.feel_combo.currentData() == "none"
        assert page._feel_mode == "none" and page._feel_source == ""
        assert page.feel_source_row.isHidden()
    finally:
        window.close()


def test_choosing_specific_instance_opens_the_picker_and_stores_the_pick(app, ws_tmp, monkeypatch):
    _prepare(ws_tmp, monkeypatch)
    window, page = _page(app)
    try:
        page.feel_combo.setCurrentIndex(2)  # 继承指定实例…
        app.processEvents()
        assert page._settings_stack.currentWidget() is page.feel_picker
        picker = page.feel_picker
        assert picker.list_widget.count() == 2
        # The most recently played ("fresh") has no options.txt -> disabled; "old" is pickable.
        items = [picker.list_widget.item(i) for i in range(picker.list_widget.count())]
        by_id = {item.data(Qt.ItemDataRole.UserRole): item for item in items}
        assert not by_id["fresh"].flags() & Qt.ItemFlag.ItemIsEnabled
        assert by_id["old"].flags() & Qt.ItemFlag.ItemIsEnabled
        picker._on_item_chosen(by_id["old"])
        app.processEvents()
        assert page._settings_stack.currentWidget() is not page.feel_picker
        assert page._feel_mode == "instance" and page._feel_source == "old"
        assert page.feel_combo.currentData() == "instance"
        assert "old" in page.feel_source_label.text()
        assert not page.feel_source_row.isHidden()
        from launcher import config

        cfg, _ = config.load()
        assert cfg.new_instance_feel_mode == "instance"
        assert cfg.new_instance_feel_source == "old"
    finally:
        window.close()


def test_cancelling_the_picker_restores_the_previous_mode(app, ws_tmp, monkeypatch):
    _prepare(ws_tmp, monkeypatch)
    window, page = _page(app)
    try:
        page.feel_combo.setCurrentIndex(2)
        app.processEvents()
        assert page._settings_stack.currentWidget() is page.feel_picker
        page.feel_picker.cancelled.emit()
        app.processEvents()
        assert page._settings_stack.currentIndex() == 0
        assert page.feel_combo.currentData() == "none"
        assert page._feel_mode == "none" and page._feel_source == ""
        from launcher import config

        cfg, _ = config.load()
        assert cfg.new_instance_feel_mode == "none"
    finally:
        window.close()


def test_clear_and_last_modes_persist_without_a_source(app, ws_tmp, monkeypatch):
    _prepare(ws_tmp, monkeypatch)
    window, page = _page(app)
    try:
        page.feel_combo.setCurrentIndex(1)  # inherit from the last played instance
        app.processEvents()
        from launcher import config

        cfg, _ = config.load()
        assert (cfg.new_instance_feel_mode, cfg.new_instance_feel_source) == ("last", "")
        assert not page.feel_source_row.isVisible()

        page._on_feel_picked("old")  # simulate a stored specific source
        assert page._feel_mode == "instance"
        page.feel_clear_button.click()
        app.processEvents()
        cfg, _ = config.load()
        assert cfg.new_instance_feel_mode == "none"
        assert cfg.new_instance_feel_source == ""
        assert page.feel_combo.currentData() == "none"
        assert page.feel_source_row.isHidden()
    finally:
        window.close()


def test_picker_search_filters_and_reports_no_match(app, ws_tmp, monkeypatch):
    _prepare(ws_tmp, monkeypatch)
    window, page = _page(app)
    try:
        page._open_feel_picker()
        app.processEvents()
        picker = page.feel_picker
        assert picker.list_widget.isVisibleTo(picker)
        picker.search_edit.setText("old")
        app.processEvents()
        visible = [
            picker.list_widget.item(i).text()
            for i in range(picker.list_widget.count())
            if not picker.list_widget.item(i).isHidden()
        ]
        assert len(visible) == 1 and "old" in visible[0]
        picker.search_edit.setText("zzz-nothing")
        app.processEvents()
        assert picker.empty_label.isVisible()
        assert "zzz-nothing" not in picker.empty_label.text()
    finally:
        window.close()


@pytest.mark.parametrize("operation", ["install", "create"])
def test_pending_inheritance_keeps_original_folder_and_source(app, ws_tmp, monkeypatch, operation):
    from types import SimpleNamespace

    from gui.pages import instances_page, versions_page
    from launcher import config
    from launcher.instances import get_instance

    game = _prepare(ws_tmp, monkeypatch)
    other = ws_tmp / "other"
    for name in ("old", "fresh", "new"):
        _write_version(other, name)
    other_target = other / "versions" / "new" / "options.txt"
    other_target.write_text("fov:0.7\n", encoding="utf-8")
    (other / "versions" / "fresh" / "options.txt").write_text("fov:0.8\n", encoding="utf-8")
    cfg, path = config.load()
    cfg.new_instance_feel_mode = "last"
    config.save(cfg, path)

    pending = {}
    if operation == "install":
        page = versions_page.VersionsPage()
        page._pending_instance_id = "new"
        module = versions_page
    else:
        page = instances_page.InstancesPage()
        module = instances_page
        dialog = SimpleNamespace(
            exec=lambda: instances_page.QDialog.DialogCode.Accepted,
            values=lambda: ("new", "old"),
        )
        monkeypatch.setattr(module, "_CreateDialog", lambda parent: dialog)
    monkeypatch.setattr(module, "run_in_background", lambda *args, **kw: pending.update(kw))
    try:
        if operation == "install":
            page.install_version_id("1.20.1")
        else:
            page._create()
        _write_version(game, "new")
        # A different instance becomes the most recent viable source while the worker runs.
        (game / "versions" / "fresh" / "options.txt").write_text("fov:0.9\n", encoding="utf-8")
        cfg.game_dir = other
        cfg.new_instance_feel_mode = "instance"
        cfg.new_instance_feel_source = "fresh"
        config.save(cfg, path)
        if operation == "install":
            pending["on_result"]((SimpleNamespace(failed=[], downloaded=1, skipped=0), None))
        else:
            pending["on_result"](get_instance("new", game))
        assert other_target.read_text(encoding="utf-8") == "fov:0.7\n"
        assert not get_instance("new", other).feel_from
        assert get_instance("new", game).feel_from == "old"
        target = game / "versions" / "new" / "options.txt"
        assert "mouseSensitivity:0.35" in target.read_text(encoding="utf-8")
    finally:
        page.close()
        page.deleteLater()
        app.processEvents()


def test_the_versions_changed_hook_inherits_after_a_clean_install(app, ws_tmp, monkeypatch):
    game = _prepare(ws_tmp, monkeypatch)
    _write_version(game, "new")
    from launcher import config

    cfg, cfg_path = config.load()
    cfg.new_instance_feel_mode = "instance"
    cfg.new_instance_feel_source = "old"
    config.save(cfg, cfg_path)

    from gui.pages import versions_page

    messages: list[str] = []
    monkeypatch.setattr(
        versions_page, "set_app_status", lambda _widget, text, _level=None: messages.append(text)
    )

    from launcher.launch import feel

    class _Stub:
        _installing_instance = "new"
        _installing_feel = feel.plan_inheritance("new", cfg=cfg, game_dir=game)
        _installing_failed = False

    stub = _Stub()
    versions_page.VersionsPage._inherit_feel_after_install(stub)

    written = (game / "versions" / "new" / "options.txt").read_text(encoding="utf-8")
    assert "key_key.attack:key.keyboard.f" in written
    assert "mouseSensitivity:0.35" in written
    assert "fullscreen" not in written  # never part of the feel whitelist
    assert stub._installing_instance == ""
    assert stub._installing_feel is None
    assert len(messages) == 1 and "old" in messages[0]

    # A partial download keeps its own error message: the feel still lands, but no status override.
    _write_version(game, "partial")
    _Stub._installing_instance = "partial"
    _Stub._installing_feel = feel.plan_inheritance("partial", cfg=cfg, game_dir=game)
    _Stub._installing_failed = True
    stub2 = _Stub()
    versions_page.VersionsPage._inherit_feel_after_install(stub2)
    assert "key_key.attack:key.keyboard.f" in (
        game / "versions" / "partial" / "options.txt"
    ).read_text(encoding="utf-8")
    assert messages == [messages[0]]
    assert stub2._installing_failed is False

    # No pending instance: the hook (e.g. a signal emitted by something else) is a no-op.
    messages.clear()
    stub3 = _Stub()
    stub3._installing_instance = ""
    versions_page.VersionsPage._inherit_feel_after_install(stub3)
    assert messages == []


def test_the_in_window_feel_chooser_preselects_the_recorded_source(app):
    """The instance page's picker is an in-window card (the codebase keeps no QInputDialog here)."""
    from gui.pages.instance_detail import _FeelChooserDialog

    parent = QWidget()
    parent.resize(900, 700)
    parent.show()
    dialog = _FeelChooserDialog(
        parent,
        choices=[("old", "old · 4 项手感"), ("fresh", "fresh · 1 项手感")],
        current="old",
    )
    try:
        assert dialog.list_widget.count() == 2
        assert dialog.chosen_id() == "old"
        dialog.list_widget.setCurrentRow(1)
        assert dialog.chosen_id() == "fresh"
        assert dialog.list_widget.currentItem().data(Qt.ItemDataRole.UserRole) == "fresh"
    finally:
        dialog.deleteLater()
        parent.close()
        app.processEvents()
