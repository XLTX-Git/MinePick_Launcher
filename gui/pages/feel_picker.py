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

"""The "choose a source instance" page behind 设置 › 游戏 › 新实例默认手感.

A full-height page inside the settings page's own stack - not a dialog and not a second combo
box. It is also the list the instance page uses, so there is one wording for a source everywhere.
"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gui import i18n
from gui.widgets import add_page_top_inset, style_page_layout
from launcher import config, paths
from launcher.launch import feel

tr = i18n.tr

INSTANCE_ROLE = Qt.ItemDataRole.UserRole


class FeelSourcePickerPage(QWidget):
    """One picker for both entry points: emits ``chosen(instance_id)`` or ``cancelled``."""

    chosen = Signal(str)
    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("feelPickerPage")
        self._exclude = ""
        self._sources: tuple[feel.FeelSource, ...] = ()

        self.back_button = QPushButton("‹ " + tr("versions.install.back"))
        self.back_button.setObjectName("secondaryButton")
        self.back_button.clicked.connect(self.cancelled.emit)
        self.title_label = QLabel(tr("settings.feel.pick.title"))
        self.title_label.setObjectName("sectionTitle")
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)
        header.addWidget(self.back_button)
        header.addWidget(self.title_label, 1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("settings.feel.pick.search"))
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName(tr("settings.feel.pick.search"))
        self.search_edit.textChanged.connect(self._filter)

        self.list_widget = QListWidget()
        self.list_widget.setObjectName("feelPickerList")
        self.list_widget.setAccessibleName(tr("settings.feel.pick.title"))
        self.list_widget.setUniformItemSizes(False)
        self.list_widget.itemClicked.connect(self._on_item_chosen)
        self.list_widget.itemActivated.connect(self._on_item_chosen)

        self.empty_label = QLabel("")
        self.empty_label.setObjectName("hint")
        self.empty_label.setWordWrap(True)
        self.hint_label = QLabel(tr("settings.feel.pick.hint"))
        self.hint_label.setObjectName("hint")
        self.hint_label.setWordWrap(True)

        card = QWidget()
        card.setObjectName("settingsCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 8, 16, 16)
        card_layout.setSpacing(10)
        card_layout.addLayout(header)
        card_layout.addWidget(self.search_edit)
        card_layout.addWidget(self.empty_label)
        card_layout.addWidget(self.list_widget, 1)
        card_layout.addWidget(self.hint_label)

        outer = QVBoxLayout(self)
        style_page_layout(outer)
        add_page_top_inset(outer)
        outer.addWidget(card)

    # -- data -----------------------------------------------------------------------------------

    def open(self, *, exclude: str = "") -> None:
        """Reload the list each time the page is shown (instances may have come and gone)."""
        self._exclude = exclude
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.reload()

    def reload(self) -> None:
        cfg, _ = config.load()
        game_dir = cfg.game_dir or paths.default_game_dir()
        self._sources = feel.feel_sources(cfg=cfg, game_dir=game_dir, exclude=self._exclude)
        self.list_widget.clear()
        for source in self._sources:
            when = (
                time.strftime("%Y-%m-%d %H:%M", time.localtime(source.last_played))
                if source.last_played
                else tr("settings.feel.pick.never")
            )
            parts = [source.name]
            if source.version_id and source.version_id != source.name:
                parts.append(source.version_id)
            parts.append(when)
            parts.append(
                tr("settings.feel.pick.items", source.feel_count)
                if source.available
                else tr("settings.feel.pick.unavailable")
            )
            item = QListWidgetItem(" · ".join(parts))
            item.setData(INSTANCE_ROLE, source.instance_id)
            if source.available:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            else:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                item.setForeground(QColor("#8b9099"))
            self.list_widget.addItem(item)
        self._filter(self.search_edit.text())

    # -- actions --------------------------------------------------------------------------------

    def _filter(self, text: str) -> None:
        needle = text.strip().casefold()
        visible = 0
        for row in range(self.list_widget.count()):
            item = self.list_widget.item(row)
            hidden = bool(needle) and needle not in item.text().casefold()
            item.setHidden(hidden)
            if not hidden:
                visible += 1
        if not self._sources:
            self.empty_label.setText(tr("settings.feel.pick.empty"))
            self.empty_label.setVisible(True)
        elif visible == 0:
            self.empty_label.setText(tr("settings.feel.pick.no_match"))
            self.empty_label.setVisible(True)
        else:
            self.empty_label.setVisible(False)
        self.list_widget.setVisible(bool(self._sources))

    def _on_item_chosen(self, item: QListWidgetItem) -> None:
        instance_id = item.data(INSTANCE_ROLE)
        if not instance_id:
            return
        if not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        self.chosen.emit(str(instance_id))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(event)
