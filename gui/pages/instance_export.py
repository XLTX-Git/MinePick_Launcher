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

"""Modpack export form, file selection, presets and scan results."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from gui import (
    i18n,
    inwindow_dialog,
)
from gui.pages.export_selection import ExportCategoryCheck, ExportFilePanel
from gui.tasks import task_center_of
from gui.widgets import (
    ElidedLabel,
    EmptyState,
    build_download_progress,
    set_app_status,
    style_form,
)
from gui.workers import run_in_background
from launcher import config
from launcher.modpack import (
    CATEGORIES as EXPORT_CATEGORIES,
)
from launcher.modpack import (
    DEFAULT_CATEGORIES as DEFAULT_EXPORT_CATEGORIES,
)
from launcher.modpack import (
    FORMAT_CURSEFORGE,
    FORMAT_MODRINTH,
)

tr = i18n.tr


def human_size(size: int) -> str:
    """Format a byte count with the launcher's unit strings."""
    if size >= 1 << 30:
        return f"{size / (1 << 30):.1f} " + tr("unit.gb")
    if size >= 1 << 20:
        return f"{size / (1 << 20):.1f} " + tr("unit.mb")
    if size >= 1 << 10:
        return f"{size / (1 << 10):.0f} " + tr("unit.kb")
    return f"{size} " + tr("unit.bytes")


def _safe_export_filename(name: str) -> str:
    """An instance name as a Windows-legal file name for the save dialog's suggestion.

    The dialog's suggestion is the only place this matters: the user still picks the real path, and
    a name with ``:`` or ``/`` in it would otherwise make the prefilled dialog unusable.
    """
    cleaned = "".join(
        "-" if char in '<>:"/\\|?*' or ord(char) < 32 else char for char in str(name or "")
    )
    return cleaned.strip(" .") or "modpack"


class ExportMixin:
    def _build_export(self) -> QWidget:
        """导出: the whole instance as a zip, or a standard modpack other launchers can import.

        Two products on purpose, in one card divided by a rule. The zip is a backup of this folder
        and only this launcher can read it back as an instance; the 整合包 is the portable artifact
        (``.mrpack`` / CurseForge zip). The pack half is the same shape PCL's page has: a name and a
        version, one checkbox per content category with its file count and size, an arrow that opens
        the category's per-file list, one advanced option (打包资源文件), the destination it will use,
        and one primary button. Nothing here opens a wizard: the page decides, then the export runs
        as a task with progress and 取消 in place.
        """
        from launcher.modpack import CATEGORIES

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        card, card_layout = self._make_card()
        card_layout.addWidget(self._card_heading("instances.detail.nav.export"))
        self.export_hint = QLabel(tr("instances.detail.export.hint"))
        self.export_hint.setObjectName("hint")
        self.export_hint.setWordWrap(True)
        card_layout.addWidget(self.export_hint)

        # Lazily filled: the placeholder is what the tab shows before _fill_export has data, instead
        # of the blank page a slow first scan used to leave behind.
        self.export_loading = EmptyState(tr("instances.detail.loading"))
        card_layout.addWidget(self.export_loading)

        self.export_button = QPushButton(tr("instances.detail.export.button"))
        self.export_button.setObjectName("secondaryButton")
        self.export_button.setCursor(Qt.CursorShape.PointingHandCursor)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        buttons.addWidget(self.export_button)
        buttons.addStretch(1)
        card_layout.addLayout(buttons)

        # A sentence, not a link: the zip has no document to point at. It says what the archive is
        # *for*, because the difference from the modpack below is the whole point of this page.
        self.export_zip_note = QLabel(tr("instances.detail.export.zip_note"))
        self.export_zip_note.setObjectName("hint")
        self.export_zip_note.setWordWrap(True)
        card_layout.addWidget(self.export_zip_note)
        card_layout.addWidget(self._modify_separator())

        self.export_pack_hint = QLabel(tr("instances.detail.export.pack.hint"))
        self.export_pack_hint.setObjectName("hint")
        self.export_pack_hint.setWordWrap(True)
        card_layout.addWidget(self.export_pack_hint)

        self.export_pack_format = QComboBox()
        self.export_pack_format.addItem(
            tr("instances.detail.export.pack.format.modrinth"), FORMAT_MODRINTH
        )
        self.export_pack_format.addItem(
            tr("instances.detail.export.pack.format.curseforge"), FORMAT_CURSEFORGE
        )
        # The combo shows the format's own name; its field label is not announced with it, so the
        # accessible name carries the question the control answers.
        self.export_pack_format.setAccessibleName(
            tr("instances.detail.export.pack.format")
        )
        self.export_pack_format.currentIndexChanged.connect(self._on_export_format_changed)
        name_form = QFormLayout()
        style_form(name_form)
        format_label = QLabel(tr("instances.detail.export.pack.format"))
        format_label.setObjectName("hint")
        name_form.addRow(format_label, self.export_pack_format)

        self.export_name_edit = QLineEdit()
        self.export_name_edit.setMaxLength(120)
        self.export_name_edit.setAccessibleName(tr("instances.detail.export.name"))
        self.export_name_edit.textChanged.connect(self._on_export_name_changed)
        name_label = QLabel(tr("instances.detail.export.name"))
        name_label.setObjectName("hint")
        name_form.addRow(name_label, self.export_name_edit)

        self.export_version_edit = QLineEdit()
        self.export_version_edit.setMaxLength(40)
        self.export_version_edit.setAccessibleName(tr("instances.detail.export.version"))
        self.export_version_edit.textChanged.connect(self._on_export_name_changed)
        version_label = QLabel(tr("instances.detail.export.version"))
        version_label.setObjectName("hint")
        name_form.addRow(version_label, self.export_version_edit)
        card_layout.addLayout(name_form)

        content_label = QLabel(tr("instances.detail.export.content"))
        content_label.setObjectName("instanceCardTitle")
        card_layout.addWidget(content_label)
        self.export_category_rows: dict[str, tuple[QCheckBox, ElidedLabel]] = {}
        for category in CATEGORIES:
            line = QWidget()
            line.setObjectName("exportCategoryRow")
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 2, 0, 2)
            row.setSpacing(8)
            # The arrow has its own fixed-width slot: an empty category hides the arrow (there is
            # nothing to expand) while every checkbox in the column still starts at the same x.
            arrow_slot = QWidget()
            arrow_slot.setFixedWidth(24)
            arrow_layout = QHBoxLayout(arrow_slot)
            arrow_layout.setContentsMargins(0, 0, 0, 0)
            arrow_layout.setSpacing(0)
            arrow = QPushButton("▸")
            arrow.setObjectName("iconButton")
            arrow.setFixedWidth(24)
            arrow.setCursor(Qt.CursorShape.PointingHandCursor)
            arrow.clicked.connect(partial(self._toggle_export_category, category))
            arrow_layout.addWidget(arrow)
            check = ExportCategoryCheck(tr(f"instances.detail.export.category.{category}"))
            check.setTristate(True)
            check.setCursor(Qt.CursorShape.PointingHandCursor)
            check.setChecked(category in DEFAULT_EXPORT_CATEGORIES)
            check.stateChanged.connect(
                partial(self._on_export_category_changed, category)
            )
            stats = ElidedLabel("", elide_mode=Qt.TextElideMode.ElideRight)
            stats.setObjectName("hint")
            stats.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            # The label takes the rest of the row and paints itself right-aligned: a fixed width put
            # it past the row's right edge (measured: geometry x == row width), so nothing showed.
            stats.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            row.addWidget(arrow_slot)
            row.addWidget(check)
            row.addWidget(stats, 1)
            self.export_category_rows[category] = (check, stats)
            self.export_category_arrows[category] = arrow
            card_layout.addWidget(line)

            # Built now, filled when the category is expanded: constructing one container per
            # category is cheap, while its 25 file rows only exist for the page actually shown.
            panel = ExportFilePanel(
                category,
                human_size,
                self._on_export_file_toggled,
                self._on_export_category_bulk,
            )
            panel.setVisible(False)
            self.export_file_panels[category] = panel
            card_layout.addWidget(panel)

        advanced_label = QLabel(tr("instances.detail.export.advanced"))
        advanced_label.setObjectName("instanceCardTitle")
        card_layout.addWidget(advanced_label)
        self.export_embed_check = QCheckBox(tr("instances.detail.export.embed"))
        self.export_embed_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_embed_check.toggled.connect(self._on_export_embed_changed)
        card_layout.addWidget(self.export_embed_check)
        self.export_embed_hint = QLabel("")
        self.export_embed_hint.setObjectName("hint")
        self.export_embed_hint.setWordWrap(True)
        card_layout.addWidget(self.export_embed_hint)

        destination_row = QHBoxLayout()
        destination_row.setContentsMargins(0, 0, 0, 0)
        destination_row.setSpacing(8)
        self.export_destination = ElidedLabel("", elide_mode=Qt.TextElideMode.ElideMiddle)
        self.export_destination.setObjectName("hint")
        self.export_dest_button = QPushButton(tr("instances.detail.export.change_dest"))
        self.export_dest_button.setObjectName("secondaryButton")
        self.export_dest_button.setAccessibleName(tr("instances.detail.export.change_dest"))
        self.export_dest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_dest_button.clicked.connect(self.choose_export_folder)
        destination_row.addWidget(self.export_destination, 1)
        destination_row.addWidget(self.export_dest_button)
        card_layout.addLayout(destination_row)

        config_row = QHBoxLayout()
        config_row.setContentsMargins(0, 0, 0, 0)
        config_row.setSpacing(6)
        self.export_save_button = QPushButton(tr("instances.detail.export.config.save"))
        self.export_save_button.setObjectName("secondaryButton")
        self.export_save_button.setAccessibleName(
            tr("instances.detail.export.config.save")
        )
        self.export_save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_save_button.clicked.connect(self.save_export_config)
        self.export_load_button = QPushButton(tr("instances.detail.export.config.load"))
        self.export_load_button.setObjectName("secondaryButton")
        self.export_load_button.setAccessibleName(
            tr("instances.detail.export.config.load")
        )
        self.export_load_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_load_button.clicked.connect(self.load_export_config)
        config_row.addWidget(self.export_save_button)
        config_row.addWidget(self.export_load_button)
        config_row.addStretch(1)
        card_layout.addLayout(config_row)

        self.export_pack_summary = QLabel(tr("instances.detail.export.pack.summary.none"))
        self.export_pack_summary.setObjectName("hint")
        self.export_pack_summary.setWordWrap(True)
        card_layout.addWidget(self.export_pack_summary)

        self.export_pack_button = QPushButton(tr("instances.detail.export.start"))
        self.export_pack_button.setObjectName("modifyResetButton")
        self.export_pack_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_pack_button.setAccessibleName(tr("instances.detail.export.start"))
        self.export_pack_button.setEnabled(False)
        self.export_pack_open_button = QPushButton(
            tr("instances.detail.export.pack.open_folder")
        )
        self.export_pack_open_button.setObjectName("secondaryButton")
        self.export_pack_open_button.setAccessibleName(
            tr("instances.detail.export.pack.open_folder")
        )
        self.export_pack_open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_pack_open_button.setVisible(False)
        pack_buttons = QHBoxLayout()
        pack_buttons.setContentsMargins(0, 0, 0, 0)
        pack_buttons.setSpacing(6)
        pack_buttons.addWidget(self.export_pack_button)
        pack_buttons.addWidget(self.export_pack_open_button)
        pack_buttons.addStretch(1)
        card_layout.addLayout(pack_buttons)

        # The same two-place progress the 修改 switch uses: a sentence plus a bar and 取消 in this
        # card, and the identical numbers in the window's task list (one ProgressBridge feeds both).
        # It sits above the explanatory note so the window's floating task button (bottom-right
        # corner) can never cover 取消, which is the control the user needs while it runs.
        self.export_pack_state = QLabel("")
        self.export_pack_state.setObjectName("hint")
        self.export_pack_state.setWordWrap(True)
        self.export_pack_state.setVisible(False)
        card_layout.addWidget(self.export_pack_state)
        (
            self.export_pack_progress_row,
            self.export_pack_progress_bar,
            self.export_pack_progress_text,
        ) = build_download_progress("packExportProgress")
        self.export_pack_cancel_button = QPushButton(
            tr("instances.detail.export.pack.cancel")
        )
        self.export_pack_cancel_button.setObjectName("secondaryButton")
        self.export_pack_cancel_button.setAccessibleName(
            tr("instances.detail.export.pack.cancel")
        )
        self.export_pack_cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_pack_cancel_button.clicked.connect(self.cancel_export_pack)
        progress_row = QWidget()
        progress_layout = QHBoxLayout(progress_row)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.setSpacing(8)
        progress_layout.addWidget(self.export_pack_progress_row, 1)
        progress_layout.addWidget(self.export_pack_cancel_button)
        progress_row.setVisible(False)
        self.export_pack_progress_container = progress_row
        card_layout.addWidget(progress_row)

        self.export_pack_note = QLabel(tr("instances.detail.export.pack.note"))
        self.export_pack_note.setObjectName("hint")
        self.export_pack_note.setWordWrap(True)
        card_layout.addWidget(self.export_pack_note)

        # The finished archive, in place: the path stays on screen (a status line is overwritten by
        # the next message) and 打开所在文件夹 is the next thing a person wants to do.
        self.export_pack_result = QLabel("")
        self.export_pack_result.setObjectName("hint")
        self.export_pack_result.setWordWrap(True)
        self.export_pack_result.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.export_pack_result.setVisible(False)
        card_layout.addWidget(self.export_pack_result)

        layout.addWidget(card)
        layout.addStretch(1)
        self.export_button.clicked.connect(self.export)
        self.export_pack_button.clicked.connect(self.export_pack)
        self.export_pack_open_button.clicked.connect(self.open_exported_pack_folder)
        # Nothing selected yet: _fill_export is what enables these once an instance is loaded.
        self.export_pack_format.setEnabled(False)
        self.export_name_edit.setEnabled(False)
        self.export_version_edit.setEnabled(False)
        self.export_save_button.setEnabled(False)
        self.export_load_button.setEnabled(False)
        self.export_dest_button.setEnabled(False)
        return page

    # ---------- 导出为整合包: a standard pack Modrinth App / Prism / HMCL can import ----------

    # ---------- 导出: state ----------

    def _pack_format(self) -> str:
        """The format the combo selects (the Modrinth one is the default and the fallback)."""
        return str(self.export_pack_format.currentData() or FORMAT_MODRINTH)

    def _on_export_format_changed(self, _index: int = 0) -> None:
        """A different format is a different pack: recount before the user commits."""
        self._fill_export()

    def export_pack_name(self) -> str:
        """The name the page will write into the pack (the field is authoritative)."""
        return self.export_name_edit.text().strip()

    def export_pack_version(self) -> str:
        return self.export_version_edit.text().strip()

    def _export_selected_files(self) -> frozenset[str]:
        """The ticked files, as instance-relative paths - exactly what the archive may carry."""
        return frozenset(self._export_selected or ())

    def _export_selection(self) -> frozenset[str]:
        """The categories that still have at least one ticked file (derived from the file set)."""
        plan = self._export_plan
        selected = self._export_selected_files()
        if plan is None:
            return frozenset()
        return frozenset(
            entry.category for entry in plan.all_entries if entry.relative in selected
        )

    def _entries_for_category(self, category: str) -> list:
        """The scanned files of one category, in scan order (the rows keep a stable order)."""
        plan = self._export_plan
        if plan is None:
            return []
        return [entry for entry in plan.all_entries if entry.category == category]

    def _selected_count(self, entries) -> int:
        selected = self._export_selected_files()
        return sum(1 for entry in entries if entry.relative in selected)

    # ---------- 导出: per-file selection ----------

    def _set_export_category_selected(self, category: str, select: bool) -> None:
        """全选 / 全不选 one category, then repaint the tri-state and the summary."""
        entries = self._entries_for_category(category)
        if not entries:
            return
        chosen = set(self._export_selected or ())
        for entry in entries:
            if select:
                chosen.add(entry.relative)
            else:
                chosen.discard(entry.relative)
        self._export_selected = chosen
        self._refresh_export_selection()

    def _on_export_file_toggled(self, relative: str, checked: bool) -> None:
        """One file box: the panel only reports it, this method owns the selection."""
        chosen = set(self._export_selected or ())
        if checked:
            chosen.add(relative)
        else:
            chosen.discard(relative)
        self._export_selected = chosen
        self._refresh_export_selection()

    def _on_export_category_bulk(self, category: str, select: bool) -> None:
        """The panel's 全选/全不选 button."""
        self._set_export_category_selected(category, select)

    def _on_export_category_changed(self, category: str, _state: int = 0) -> None:
        """A category box was clicked (or setChecked called): it means 全选 / 全不选.

        The partial state is only ever set programmatically, with signals blocked, so reaching it
        here means a caller set it without a selection to match; leaving the files alone is the
        honest answer instead of silently clearing them.
        """
        row = self.export_category_rows.get(category)
        if row is None:
            return
        state = row[0].checkState()
        if state == Qt.CheckState.PartiallyChecked:
            return
        self._set_export_category_selected(category, state == Qt.CheckState.Checked)

    def _toggle_export_category(self, category: str, _checked: bool = False) -> None:
        """The arrow: expand or collapse one category's paged file list."""
        if not self._entries_for_category(category):
            return
        if category in self._export_expanded:
            self._export_expanded.discard(category)
        else:
            self._export_expanded.add(category)
        self._refresh_export_selection()

    def _sync_export_arrow(self, category: str) -> None:
        """The arrow's direction, name and visibility (an empty category keeps no arrow)."""
        arrow = self.export_category_arrows.get(category)
        if arrow is None:
            return
        if not self._entries_for_category(category):
            arrow.setVisible(False)
            return
        expanded = category in self._export_expanded
        arrow.setVisible(True)
        arrow.setText("▾" if expanded else "▸")
        key = (
            "instances.detail.export.files.collapse"
            if expanded
            else "instances.detail.export.files.expand"
        )
        arrow.setAccessibleName(tr(key))
        arrow.setToolTip(tr(key))

    def _refresh_export_selection(self) -> None:
        """Repaint everything that depends on the file set: tri-states, arrows, panels, summary.

        One place owns the derivation (``selected files -> category state``), which is what keeps the
        summary, the nine category boxes and the expanded lists from ever disagreeing.
        """
        plan = self._export_plan
        if plan is None:
            return
        selected = self._export_selected_files()
        for category, (check, _stats) in self.export_category_rows.items():
            entries = self._entries_for_category(category)
            total = len(entries)
            chosen = self._selected_count(entries)
            if not total or not chosen:
                state = Qt.CheckState.Unchecked
            elif chosen == total:
                state = Qt.CheckState.Checked
            else:
                state = Qt.CheckState.PartiallyChecked
            check.blockSignals(True)
            check.setCheckState(state)
            check.setEnabled(total > 0)
            check.blockSignals(False)
            arrow = self.export_category_arrows.get(category)
            if arrow is not None:
                arrow.setVisible(total > 0)
            panel = self.export_file_panels.get(category)
            if panel is not None:
                panel.set_entries(
                    [(entry.relative, entry.size) for entry in entries]
                )
                expanded = total > 0 and category in self._export_expanded
                if not expanded and not total:
                    self._export_expanded.discard(category)
                panel.setVisible(expanded)
                if expanded:
                    panel.refresh(selected)
                self._sync_export_arrow(category)
        self._sync_export_summary()

    def _embed_files(self, fmt: str) -> bool:
        """打包资源文件 only means something for Modrinth (CurseForge has no URL list)."""
        return fmt == FORMAT_MODRINTH and self.export_embed_check.isChecked()

    def _export_preset(self):
        """The saved 导出 settings for this instance, or None."""
        if self.instance_id is None:
            return None
        cfg, _ = config.load()
        return cfg.export_presets.get(self.instance_id)

    def _store_export_preset(self, preset) -> None:
        if self.instance_id is None:
            return
        cfg, _ = config.load()
        cfg.export_presets[self.instance_id] = preset
        config.save(cfg)

    def _remember_export_folder(self, folder: Path) -> None:
        """Remember where this instance's pack was written (PCL's ``configPackPath``)."""
        from launcher.config import ExportPreset

        self._export_dest = Path(folder)
        self._export_dest_invalid = ""
        preset = self._export_preset() or ExportPreset()
        self._store_export_preset(preset.model_copy(update={"folder": str(folder)}))
        self._sync_export_destination()

    def _ensure_export_defaults(self) -> None:
        """First fill for this instance: the name, version and categories start from the defaults.

        Only the *destination folder* is restored automatically; the form itself waits for 读取配置.
        That is what makes the two config buttons mean something, and it keeps a saved preset from
        silently deciding what a later export contains.
        """
        if self._export_instance == self.instance_id:
            return
        self._export_instance = self.instance_id
        self._export_dest = None
        self._export_dest_invalid = ""
        self._export_plan = None
        # A new instance answers the file-level question from scratch: the first scan of this
        # instance selects the default categories' files. The panels are emptied here so no row of
        # the previous instance can be ticked against this one's plan.
        self._export_selected = None
        self._export_expanded.clear()
        for panel in self.export_file_panels.values():
            panel.clear()
        for arrow in self.export_category_arrows.values():
            arrow.setText("▸")
            arrow.setVisible(False)
        display = ""
        if self.instance is not None:
            display = self.instance.name or self.instance.id
        elif self.instance_id:
            display = self.instance_id
        self.export_name_edit.blockSignals(True)
        self.export_version_edit.blockSignals(True)
        try:
            self.export_name_edit.setText(_safe_export_filename(display) or "pack")
            self.export_version_edit.setText("1.0.0")
        finally:
            self.export_name_edit.blockSignals(False)
            self.export_version_edit.blockSignals(False)
        self.export_embed_check.blockSignals(True)
        self.export_embed_check.setChecked(False)
        self.export_embed_check.blockSignals(False)
        preset = self._export_preset()
        if preset is not None and preset.folder:
            folder = Path(preset.folder)
            if folder.is_dir():
                self._export_dest = folder
            else:
                self._export_dest_invalid = preset.folder

    def _reconcile_export_selection(self, previous, plan) -> None:
        """Carry the ticked files from one scan to the next; the first scan starts from the defaults.

        A file that disappeared is dropped (the disk is authoritative), and one that appeared in a
        category the user had fully ticked is added - otherwise a reload would silently leave new
        content out of a pack the user already described as "all of it". A category that was only
        partly ticked keeps exactly the remaining ticks.
        """
        present = {entry.relative for entry in plan.all_entries}
        if self._export_selected is None:
            self._export_selected = {
                entry.relative
                for entry in plan.all_entries
                if entry.category in DEFAULT_EXPORT_CATEGORIES
            }
            return
        old_selected = self._export_selected
        complete: set[str] = set()
        if previous is not None:
            old_by_category: dict[str, list[str]] = {}
            for entry in previous.all_entries:
                old_by_category.setdefault(entry.category, []).append(entry.relative)
            complete = {
                category
                for category, relatives in old_by_category.items()
                if relatives and all(path in old_selected for path in relatives)
            }
        kept = {path for path in old_selected if path in present}
        for entry in plan.all_entries:
            if entry.category in complete:
                kept.add(entry.relative)
        self._export_selected = kept

    def _sync_export_categories(self, plan) -> None:
        """One line per category: how many files and how much space the category holds."""
        stats = plan.category_stats()
        for key, (check, stats_label) in self.export_category_rows.items():
            stat = stats.get(key)
            files = stat.files if stat is not None else 0
            text = (
                tr(
                    "instances.detail.export.category.stat",
                    files,
                    human_size(stat.bytes if stat is not None else 0),
                )
                if files
                else tr("instances.detail.export.category.empty")
            )
            stats_label.setText(text)
            check.setAccessibleName(f"{check.text()} · {text}")
        self._refresh_export_selection()

    def _sync_export_advanced(self, fmt: str) -> None:
        embeddable = fmt == FORMAT_MODRINTH
        self.export_embed_check.setEnabled(embeddable)
        self.export_embed_hint.setText(
            tr(
                "instances.detail.export.embed.hint"
                if embeddable
                else "instances.detail.export.embed.curseforge"
            )
        )

    def _sync_export_note(self) -> None:
        fmt = self._pack_format()
        if self._embed_files(fmt):
            key = "instances.detail.export.pack.note.embed"
        elif fmt == FORMAT_CURSEFORGE:
            key = "instances.detail.export.pack.note.curseforge"
        else:
            key = "instances.detail.export.pack.note"
        self.export_pack_note.setText(tr(key))

    def _sync_export_summary(self) -> None:
        plan = self._export_plan
        if plan is None:
            self.export_pack_button.setEnabled(False)
            return
        selected = self._export_selected_files()
        chosen = [entry for entry in plan.all_entries if entry.relative in selected]
        if not chosen:
            self.export_pack_summary.setText(
                tr("instances.detail.export.pack.summary.none")
            )
            self.export_pack_button.setEnabled(False)
            self._sync_export_note()
            return
        self.export_pack_summary.setText(
            tr(
                "instances.detail.export.pack.summary.selected",
                len(chosen),
                human_size(sum(entry.size for entry in chosen)),
            )
        )
        self.export_pack_button.setEnabled(True)
        self._sync_export_note()

    def _sync_export_destination(self) -> None:
        dest = self._export_dest
        if dest is not None and dest.is_dir():
            self.export_destination.setText(
                tr("instances.detail.export.destination", str(dest))
            )
            self.export_destination.setToolTip(str(dest))
        else:
            invalid = self._export_dest_invalid or (
                str(self._export_dest) if self._export_dest is not None else ""
            )
            if invalid:
                self.export_destination.setText(
                    tr("instances.detail.export.destination.invalid", invalid)
                )
                self.export_destination.setToolTip(invalid)
            else:
                self.export_destination.setText(
                    tr("instances.detail.export.destination.none")
                )
                self.export_destination.setToolTip("")

    def _on_export_name_changed(self, _text: str = "") -> None:
        self._sync_export_summary()

    def _on_export_embed_changed(self, _checked: bool = False) -> None:
        self._sync_export_note()

    def choose_export_folder(self) -> None:
        """更改位置…: pick the destination folder this instance's pack is written into."""
        start = str(self._export_dest) if self._export_dest is not None else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(
            self, tr("instances.detail.export.change_dest"), start
        )
        if not chosen:
            return
        self._remember_export_folder(Path(chosen))

    def _suggested_pack_name(self, fmt: str) -> str:
        """``名称 版本.mrpack`` (PCL's file name rule: a space, and no version when it is empty)."""
        suffix = ".mrpack" if fmt == FORMAT_MODRINTH else ".zip"
        fallback = ""
        if self.instance is not None:
            fallback = self.instance.name or self.instance.id
        name = self.export_pack_name() or fallback or (self.instance_id or "pack")
        version = self.export_pack_version()
        base = " ".join(
            part for part in (_safe_export_filename(name), version) if part
        )
        return base + suffix

    def _export_running(self) -> bool:
        """True while *this instance* already has an export task (the page's own or another one)."""
        task = self._pack_task
        if task is not None and task.is_running():
            return True
        center = task_center_of(self)
        if center is None or self.instance_id is None:
            return False
        expected = tr("tasks.title.export", self.instance_id)
        for other in center.tasks():
            if other is task or other.kind != "export" or not other.is_running():
                continue
            if other.title() == expected:
                return True
        return False

    def _warn_export_running(self) -> None:
        """PCL refuses a second export of the same instance instead of starting a duplicate."""
        text = tr("instances.detail.export.busy")
        set_app_status(self, text, "warning")
        inwindow_dialog.information(
            self, tr("instances.detail.export.busy.title"), text
        )

    # ---------- 导出: config ----------

    def save_export_config(self) -> None:
        """保存配置: store this form for this instance (name, version, files, embed, folder).

        The category list stays what the old preset had (the categories that carry at least one
        ticked file); the file-level part is written as the *exceptions* inside those categories.
        A preset therefore stays small when only one screenshot was left out, and a preset written
        before this field existed (``excluded_files == []``) still means "every file of the ticked
        categories" - the exact old behaviour.
        """
        from launcher.config import ExportPreset

        if self.instance_id is None:
            return
        plan = self._export_plan
        entries = list(plan.all_entries) if plan is not None else []
        selected = self._export_selected_files()
        categories = sorted(
            {entry.category for entry in entries if entry.relative in selected}
        )
        active = set(categories)
        excluded = sorted(
            entry.relative
            for entry in entries
            if entry.category in active and entry.relative not in selected
        )
        self._store_export_preset(
            ExportPreset(
                name=self.export_pack_name(),
                version=self.export_pack_version(),
                categories=categories,
                excluded_files=excluded,
                embed_files=self.export_embed_check.isChecked(),
                folder=str(self._export_dest) if self._export_dest else "",
            )
        )
        set_app_status(self, tr("instances.detail.export.config.saved"))

    def load_export_config(self) -> None:
        """读取配置: apply the stored form to this page (nothing is exported)."""
        preset = self._export_preset()
        if preset is None:
            set_app_status(
                self, tr("instances.detail.export.config.none"), "warning"
            )
            return
        self.export_name_edit.setText(preset.name)
        self.export_version_edit.setText(preset.version)
        if self._export_plan is None:
            # The tab was not filled yet (the buttons are enabled from the instance, not from the
            # plan): scan once so the saved file selection has something to land on.
            self._fill_export()
        plan = self._export_plan
        if plan is not None:
            categories = set(preset.categories)
            excluded = set(preset.excluded_files)
            self._export_selected = {
                entry.relative
                for entry in plan.all_entries
                if entry.category in categories and entry.relative not in excluded
            }
            self._refresh_export_selection()
        self.export_embed_check.blockSignals(True)
        self.export_embed_check.setChecked(preset.embed_files)
        self.export_embed_check.blockSignals(False)
        if preset.folder:
            folder = Path(preset.folder)
            self._export_dest = folder if folder.is_dir() else None
            self._export_dest_invalid = "" if folder.is_dir() else preset.folder
        self._sync_export_summary()
        self._sync_export_destination()
        set_app_status(self, tr("instances.detail.export.config.loaded"))

    # ---------- 导出: filling ----------

    def _fill_export(self, *, sync: bool = True) -> None:
        """Show the pack the current selection would write: category counts and the total.

        ``sync=False`` runs the inventory walk on a worker. The walk covers every packable folder, and
        a real instance can hold tens of thousands of files outside the named categories (Xaero's
        waypoints alone were 44k, ~3.7 GB), so doing it on the GUI thread froze the window for over a
        minute. The synchronous form stays for callers that need the plan before their next statement
        (the format change, the tests).

        The scan is local (counts and sizes only), so this runs on the GUI thread without a network
        round trip or a pause - the same reason the page can afford to refresh it on every format
        change. It scans *all* categories at once so every checkbox can show its size even while it
        is unticked; the summary only counts the ticked files. The previous scan is carried into the
        new one so a format change (which only changes override trees) does not lose the file ticks;
        the first scan starts from the default categories.
        """
        from launcher.modpack import plan_export

        if self.instance_id is None or self.resolved is None:
            self._export_ready = False
            self.export_loading.setText(tr("instances.msg.need_select"))
            self.export_loading.setVisible(True)
            self.export_pack_summary.setText(tr("instances.detail.value.none"))
            self.export_pack_button.setEnabled(False)
            self.export_pack_format.setEnabled(False)
            for widget in (
                self.export_name_edit,
                self.export_version_edit,
                self.export_save_button,
                self.export_load_button,
                self.export_dest_button,
            ):
                widget.setEnabled(False)
            return
        self._export_ready = True
        self.export_loading.setVisible(False)
        previous = self._export_plan
        self._ensure_export_defaults()
        fmt = self._pack_format()
        busy = self._export_running()
        self.export_pack_format.setEnabled(not busy)
        for widget in (
            self.export_name_edit,
            self.export_version_edit,
            self.export_save_button,
            self.export_dest_button,
        ):
            widget.setEnabled(not busy)
        self.export_load_button.setEnabled(not busy and self._export_preset() is not None)
        if self._pack_task is not None and self._pack_task.is_running():
            return
        if not sync:
            self._start_export_scan(previous, fmt)
            return
        try:
            plan = plan_export(
                self.instance_id,
                self.game_dir,
                fmt=fmt,
                categories=EXPORT_CATEGORIES,
            )
        except Exception as exc:  # noqa: BLE001 - a broken instance must not break the page
            self._export_plan = None
            self.export_pack_summary.setText(
                tr("instances.detail.export.pack.summary.failed", str(exc))
            )
            self.export_pack_button.setEnabled(False)
            return
        self._apply_export_plan(previous, fmt, plan)

    def _start_export_scan(self, previous, fmt: str) -> None:
        """Plan the inventory on a worker; the placeholder stays up until the plan lands."""
        instance_id = self.instance_id
        game_dir = self.game_dir
        generation = self._export_generation = self._export_generation + 1
        self.export_loading.setText(tr("instances.detail.export.pack.scanning"))
        self.export_loading.setVisible(True)
        self.export_pack_button.setEnabled(False)

        def do_scan():
            from launcher.modpack import plan_export

            return plan_export(instance_id, game_dir, fmt=fmt, categories=EXPORT_CATEGORIES)

        def done(plan) -> None:
            if generation != self._export_generation or instance_id != self.instance_id:
                return  # the user left this instance while the walk was running
            self.export_loading.setVisible(False)
            self._apply_export_plan(previous, fmt, plan)

        def failed(message: str) -> None:
            if generation != self._export_generation or instance_id != self.instance_id:
                return
            self.export_loading.setVisible(False)
            self._export_plan_failed(message)

        run_in_background(do_scan, on_result=done, on_error=failed)

    def _apply_export_plan(self, previous, fmt: str, plan) -> None:
        """Publish a finished inventory: the summary, the checkboxes and the file rows."""
        self._export_plan = plan
        self._reconcile_export_selection(previous, plan)
        self._sync_export_categories(plan)
        self._sync_export_advanced(fmt)
        self._sync_export_destination()

    def _export_plan_failed(self, error: object) -> None:
        """A scan that could not read the instance: say so and keep the export button off."""
        self._export_plan = None
        self.export_pack_summary.setText(
            tr("instances.detail.export.pack.summary.failed", str(error))
        )
        self.export_pack_button.setEnabled(False)
