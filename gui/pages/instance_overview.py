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

"""Instance overview, settings controls, icon and feel choosers."""

from __future__ import annotations

import time
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import (
    QIcon,
    QImage,
    QPixmap,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gui import (
    block_icons,
    i18n,
    inwindow_dialog,
)
from gui.widgets import (
    ElidedLabel,
    NoWheelDoubleSpinBox,
    set_app_status,
    style_form,
)
from launcher import config, paths
from launcher.instances import (
    ISOLATION_FOLLOW,
    ISOLATION_OFF,
    ISOLATION_ON,
    InstancesError,
    core_profile_id,
    display_version_name,
    get_instance,
    instance_dir,
    legacy_instances_dir,
    profile_identity,
    set_instance_icon,
    update_instance,
)
from launcher.meta import block_textures
from launcher.meta.version import version_json_path

tr = i18n.tr


#: The overview's icon control: a 40px tile inside a 50px icon button (the stylesheet's 4px padding
#: plus its 1px border leave exactly the 40px the cards use, so the two surfaces show the same size).
DETAIL_ICON_SIZE = 40
DETAIL_ICON_BUTTON_SIZE = 50

#: The picker's rule tiles: 48px icons in 64px buttons, four per row (two rows of four in the card).
ICON_PICKER_ICON = 48
ICON_PICKER_TILE = 64
ICON_PICKER_COLUMNS = 4


def save_custom_icon(source: Path, folder: Path) -> str:
    """Copy a picture into the instance folder as ``icon.<ext>``, scaled to at most 512px.

    The launcher owns this copy: the picture is re-encoded instead of being referenced in place, so
    moving or deleting the original does not break the icon. A picture larger than
    :data:`gui.block_icons.CUSTOM_ICON_MAX_EDGE` is scaled down proportionally first, so a camera
    JPEG cannot put megabytes into the instance folder. The write goes through a ``.tmp`` file and
    ``Path.replace``, so an interrupted save cannot leave a truncated picture behind.

    Returns the stored value (``custom:icon.png``). Raises ``ValueError`` with a user-facing reason
    when the file is not a readable PNG/JPEG/WebP; the caller shows it in the launcher's own dialog.
    """
    source = Path(source)
    suffix = source.suffix.lower()
    if suffix not in block_icons.CUSTOM_ICON_SUFFIXES:
        raise ValueError(tr("instances.icon.error.format"))
    image = QImage(str(source))
    if image.isNull():
        raise ValueError(tr("instances.icon.error.corrupt"))
    if max(image.width(), image.height()) > block_icons.CUSTOM_ICON_MAX_EDGE:
        image = image.scaled(
            block_icons.CUSTOM_ICON_MAX_EDGE,
            block_icons.CUSTOM_ICON_MAX_EDGE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    target_suffix = ".jpg" if suffix in (".jpg", ".jpeg") else suffix
    fmt = target_suffix[1:].upper()  # png -> PNG, jpg -> JPG, webp -> WEBP
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ("icon" + target_suffix)
    tmp = folder / (target.name + ".tmp")
    try:
        saved = image.save(str(tmp), fmt, 90 if fmt == "JPG" else -1)
        if not saved and fmt == "WEBP":
            # A Qt build without the WebP writer: store PNG pixels instead of failing the whole
            # upload (the value follows the file name, so the choice keeps working).
            fmt, target = "PNG", folder / "icon.png"
            tmp = folder / (target.name + ".tmp")
            saved = image.save(str(tmp), fmt)
        if not saved:
            raise ValueError(tr("instances.icon.error.write"))
        tmp.replace(target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return block_icons.CUSTOM_ICON_PREFIX + target.name


class _IconChooserDialog(inwindow_dialog.InWindowDialog):
    """The instance-icon picker: eight rule tiles, then 恢复自动 and 从文件选择….

    A tile applies its rule on the click (the callback writes the metadata), so the preview in the
    card and the card behind the backdrop change immediately; Esc closes and keeps what was applied.
    "Restore automatic" applies the empty value and closes. "Choose from file…" closes the card and
    returns ``wants_file``: the page then opens the native ``QFileDialog``, so a native window is
    never stacked inside this blocking in-window card.

    Keyboard: every tile and both bottom buttons are ordinary tab stops, and Tab stays trapped
    inside the card by :class:`InWindowDialog`. Focus starts on the tile currently in force.
    """

    def __init__(
        self,
        parent: QWidget | None,
        *,
        current: str,
        previews: dict[str, QPixmap],
        auto_pixmap: QPixmap,
        current_pixmap: QPixmap,
        on_pick,
    ) -> None:
        super().__init__(parent, title=tr("instances.icon.title"), severity="question")
        self.current = str(current or "")
        self.wants_file = False
        self._previews = dict(previews)
        self._auto_pixmap = auto_pixmap
        self._current_pixmap = current_pixmap
        self._on_pick = on_pick
        self.add_body(tr("instances.icon.hint"))

        preview_row = QHBoxLayout()
        preview_row.setContentsMargins(0, 0, 0, 0)
        preview_row.setSpacing(12)
        self.preview = QLabel()
        self.preview.setFixedSize(ICON_PICKER_ICON, ICON_PICKER_ICON)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setAccessibleName(tr("instances.icon.title"))
        self.preview_caption = QLabel("")
        self.preview_caption.setObjectName("overlayBody")
        self.preview_caption.setWordWrap(True)
        preview_row.addWidget(self.preview)
        preview_row.addWidget(self.preview_caption, 1)
        self.card_layout.addLayout(preview_row)

        self.rule_buttons: dict[str, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        for index, rule in enumerate(block_icons.RULE_ICON_NAMES):
            button = QPushButton()
            button.setObjectName("iconButton")
            button.setCheckable(True)
            # Inside a QDialog every QPushButton is autoDefault by default, which would make Enter
            # activate an arbitrary tile with an invisible default ring. Enter closes the card; Space
            # activates the focused tile.
            button.setAutoDefault(False)
            button.setDefault(False)
            button.setFixedSize(ICON_PICKER_TILE, ICON_PICKER_TILE)
            button.setIconSize(QSize(ICON_PICKER_ICON, ICON_PICKER_ICON))
            button.setIcon(QIcon(previews[rule]))
            label = tr("instances.icon.rule." + rule)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(partial(self._pick_rule, rule))
            self._group.addButton(button)
            self.rule_buttons[rule] = button
            grid.addWidget(
                button,
                index // ICON_PICKER_COLUMNS,
                index % ICON_PICKER_COLUMNS,
                Qt.AlignmentFlag.AlignCenter,
            )
        self.card_layout.addLayout(grid)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self.auto_button = QPushButton(tr("instances.icon.auto"))
        self.auto_button.setObjectName("secondaryButton")
        self.auto_button.setAutoDefault(False)
        self.auto_button.setDefault(False)
        self.auto_button.clicked.connect(self._choose_auto)
        self.file_button = QPushButton(tr("instances.icon.file"))
        self.file_button.setObjectName("primaryButton")
        self.file_button.setAutoDefault(False)
        self.file_button.setDefault(False)
        self.file_button.clicked.connect(self._choose_file)
        row.addWidget(self.auto_button)
        row.addWidget(self.file_button)
        self.card_layout.addLayout(row)
        self._sync_preview()

    # ---------- behaviour ----------

    def _pick_rule(self, rule: str) -> None:
        """Apply a rule now; the preview only follows when the write really happened."""
        if self._on_pick(rule):
            self.current = rule
            self._sync_preview()

    def _choose_auto(self) -> None:
        if self._on_pick(""):
            self.current = ""
            self._sync_preview()
            self.accept()

    def _choose_file(self) -> None:
        self.wants_file = True
        self.accept()

    def _sync_preview(self) -> None:
        """Mark the tile in force and show what it looks like, plus its name."""
        self._group.setExclusive(False)
        for rule, button in self.rule_buttons.items():
            button.setChecked(rule == self.current)
        self._group.setExclusive(True)
        if not self.current:
            caption = tr("instances.icon.auto.name")
            pixmap = self._auto_pixmap
        elif self.current in self._previews:
            caption = tr("instances.icon.rule." + self.current)
            pixmap = self._previews[self.current]
        elif self.current.startswith(block_icons.CUSTOM_ICON_PREFIX):
            caption = tr("instances.icon.custom")
            pixmap = self._current_pixmap
        else:
            # A rule name this build does not know: the reader shows the automatic rule, so the
            # preview says "automatic" rather than silently pretending it is a custom picture.
            caption = tr("instances.icon.auto.name")
            pixmap = self._auto_pixmap
        self.preview.setPixmap(pixmap)
        text = tr("instances.icon.current", caption)
        self.preview_caption.setText(text)
        self.preview.setAccessibleName(text)

    def _focus_initial(self) -> None:
        """Start on the rule currently in force, not on a button the user has to hunt for."""
        target = self.rule_buttons.get(self.current)
        if target is None:
            target = next(iter(self.rule_buttons.values()), None)
        if target is not None:
            target.setFocus(Qt.FocusReason.TabFocusReason)


class _FeelChooserDialog(inwindow_dialog.InWindowDialog):
    """Pick the instance whose hands-on feel this instance should inherit.

    A card over the window, like the crash and icon dialogs: the launcher's own frame, a real
    keyboard trap, and no system list dialog that could fall behind the window.
    """

    def __init__(
        self,
        parent: QWidget | None,
        *,
        choices: list[tuple[str, str]],
        current: str = "",
    ) -> None:
        super().__init__(
            parent, title=tr("instances.detail.feel.pick_title"), severity="question"
        )
        self.add_body(tr("instances.detail.feel.pick_hint"))
        self.list_widget = QListWidget()
        self.list_widget.setObjectName("feelPickerList")
        self.list_widget.setAccessibleName(tr("instances.detail.feel.pick_title"))
        self.list_widget.setMinimumHeight(200)
        for instance_id, label in choices:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, instance_id)
            self.list_widget.addItem(item)
            if instance_id == current:
                self.list_widget.setCurrentItem(item)
        self._card_layout.addWidget(self.list_widget)
        self.add_buttons(
            [
                (tr("dialog.cancel"), inwindow_dialog.Outcome.REJECTED),
                (tr("dialog.ok"), inwindow_dialog.Outcome.ACCEPTED),
            ],
            inwindow_dialog.Outcome.ACCEPTED,
        )

    def chosen_id(self) -> str:
        item = self.list_widget.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")


class OverviewMixin:
    def _build_header(self) -> QWidget:
        """This page's header: the instance name over its id and directory.

        The second level keeps the heading type: the name and the two hint lines are styled by the
        same sheet rule as the launch version block (through their own object names). The header
        paints no coloured block and no card. The back control lives above it in
        :class:`InstanceDetailPage`; top-level pages no longer draw a header at all.
        """
        box = QWidget()
        self.name_label = QLabel(tr("instances.detail.value.none"))
        self.name_label.setObjectName("instanceDetailTitle")
        self.id_label = QLabel("")
        self.id_label.setObjectName("instanceDetailHint")
        # Paths read better elided on the left: the tail (folder name) is the informative part
        self.dir_label = ElidedLabel("", elide_mode=Qt.TextElideMode.ElideLeft)
        self.dir_label.setObjectName("instanceDetailHint")
        self.launch_button = QPushButton(tr("instances.launch"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.name_label)
        row.addWidget(self.id_label)
        row.addStretch(1)
        row.addWidget(self.launch_button)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addLayout(row)
        layout.addWidget(self.dir_label)
        return box

    def _build_overview(self) -> QWidget:
        """Overview and instance settings, merged into one page with two cards."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        card, card_layout = self._make_card()
        self.overview_card = card
        # The icon is the card's one picture and its change control: a 40px tile in a real button
        # (keyboard reachable, named for screen readers), with the card title beside it.
        self.icon_button = QPushButton()
        self.icon_button.setObjectName("iconButton")
        self.icon_button.setFixedSize(DETAIL_ICON_BUTTON_SIZE, DETAIL_ICON_BUTTON_SIZE)
        # 40px icon in a 50px square: #iconButton's 4px padding and 1px border already frame it.
        # The base QPushButton rule's text padding (4px 12px) otherwise claims a 54px minimum for a
        # control that has no label, so zero it out; the fixed square is the design.
        self.icon_button.setStyleSheet("padding: 0;")
        self.icon_button.setIconSize(QSize(DETAIL_ICON_SIZE, DETAIL_ICON_SIZE))
        self.icon_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.icon_button.setAccessibleName(tr("instances.icon.change"))
        self.icon_button.setToolTip(tr("instances.icon.change"))
        self.icon_button.setEnabled(False)
        self.icon_button.clicked.connect(self.choose_icon)
        heading_row = QHBoxLayout()
        heading_row.setContentsMargins(0, 0, 0, 0)
        heading_row.setSpacing(12)
        heading_row.addWidget(self.icon_button, 0, Qt.AlignmentFlag.AlignVCenter)
        heading_row.addWidget(
            self._card_heading("instances.detail.card.overview"), 1, Qt.AlignmentFlag.AlignVCenter
        )
        card_layout.addLayout(heading_row)
        form = QFormLayout()
        style_form(form)
        self.overview_values: dict[str, QLabel] = {}
        for key, label_key in (
            ("version", "instances.detail.row.version"),
            ("profile", "instances.detail.row.profile"),
            ("loader", "instances.detail.row.loader"),
            ("core_dir", "instances.detail.row.core_dir"),
            ("game_dir", "instances.detail.row.game_dir"),
            ("isolation", "instances.detail.row.isolation"),
            ("java", "instances.detail.row.java"),
            ("memory", "instances.detail.row.memory"),
            ("last_played", "instances.detail.row.last_played"),
            ("note", "instances.detail.row.note"),
        ):
            title = QLabel(tr(label_key))
            title.setObjectName("hint")
            value = ElidedLabel(
                tr("instances.detail.value.none"),
                elide_mode=(
                    Qt.TextElideMode.ElideLeft
                    if key in ("game_dir", "core_dir")
                    else Qt.TextElideMode.ElideMiddle
                ),
            )
            self.overview_values[key] = value
            form.addRow(title, value)
        card_layout.addLayout(form)

        self.legacy_label = QLabel("")
        self.legacy_label.setObjectName("hint")
        self.legacy_label.setWordWrap(True)
        self.legacy_label.setVisible(False)
        card_layout.addWidget(self.legacy_label)

        self.open_folder_button = QPushButton(tr("instances.open_folder"))
        self.open_folder_button.setObjectName("secondaryButton")
        self.open_logs_button = QPushButton(tr("instances.detail.open_logs"))
        self.open_logs_button.setObjectName("secondaryButton")
        self.crash_button = QPushButton(tr("crash.viewer"))
        self.crash_button.setObjectName("secondaryButton")
        self.rename_button = QPushButton(tr("instances.rename"))
        self.rename_button.setObjectName("secondaryButton")
        self.delete_button = QPushButton(tr("instances.delete"))
        self.delete_button.setObjectName("dangerButton")
        files_row = QHBoxLayout()
        files_row.setContentsMargins(0, 0, 0, 0)
        files_row.setSpacing(6)
        for button in (self.open_folder_button, self.open_logs_button, self.crash_button):
            files_row.addWidget(button)
        files_row.addStretch(1)
        manage_row = QHBoxLayout()
        manage_row.setContentsMargins(0, 0, 0, 0)
        manage_row.setSpacing(6)
        for button in (self.rename_button, self.delete_button):
            manage_row.addWidget(button)
        manage_row.addStretch(1)
        card_layout.addLayout(files_row)
        card_layout.addLayout(manage_row)
        layout.addWidget(card)

        # The former 设置 tab is now the second card of 概览: one destination, no duplicate navigation.
        layout.addWidget(self._build_settings())
        layout.addStretch(1)

        self.open_folder_button.clicked.connect(self.open_instance_folder)
        self.open_logs_button.clicked.connect(self.open_logs_folder)
        self.rename_button.clicked.connect(self.rename)
        self.delete_button.clicked.connect(self.delete)
        return page

    def _build_settings(self) -> QWidget:
        card, layout = self._make_card()
        self.settings_card = card
        layout.addWidget(self._card_heading("instances.detail.card.settings"))
        form = QFormLayout()
        style_form(form)

        self.isolation_combo = QComboBox()
        # Long option texts must not dictate the page width (German/French labels otherwise push the
        # whole window's minimum width past a 1024px screen): show a bounded number of characters
        # and let the popup list size itself.
        self.isolation_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.isolation_combo.setMinimumContentsLength(14)
        self.isolation_combo.addItem(tr("instances.detail.settings.follow_global"), ISOLATION_FOLLOW)
        self.isolation_combo.addItem(tr("instances.detail.settings.isolation.on"), ISOLATION_ON)
        self.isolation_combo.addItem(tr("instances.detail.settings.isolation.off"), ISOLATION_OFF)

        # A checkbox label doubles as its click target, so it must stay readable rather than elide: the
        # visible text is a short noun phrase and the full sentence moves to the tooltip. Spanish made
        # this checkbox 354px wide, which was the floor under the whole window's minimum width.
        self.java_follow_check = QCheckBox(tr("instances.detail.settings.java.follow.short"))
        self.java_follow_check.setToolTip(tr("instances.detail.settings.java.follow"))
        self.java_edit = QLineEdit()
        self.java_edit.setPlaceholderText(tr("instances.detail.java.follow_auto"))
        # WCAG 4.1.2: the four fields below sit inside a box or an ElidedLabel row instead of in a
        # QFormLayout row of their own, so the form never handed the label over and each was announced
        # as an unnamed edit box / spinner. They are named after the form row they appear in, which is
        # the label a sighted user reads next to them.
        self.java_edit.setAccessibleName(tr("instances.detail.row.java"))
        self.java_browse_button = QPushButton(tr("settings.browse"))
        self.java_browse_button.setObjectName("secondaryButton")
        java_box = QWidget()
        java_layout = QVBoxLayout(java_box)
        java_layout.setContentsMargins(0, 0, 0, 0)
        java_layout.setSpacing(4)
        java_row = QHBoxLayout()
        java_row.setContentsMargins(0, 0, 0, 0)
        java_row.setSpacing(6)
        java_row.addWidget(self.java_edit, 1)
        java_row.addWidget(self.java_browse_button)
        java_layout.addWidget(self.java_follow_check)
        java_layout.addLayout(java_row)

        self.memory_follow_check = QCheckBox(tr("instances.detail.settings.follow_global.short"))
        self.memory_follow_check.setToolTip(tr("instances.detail.settings.follow_global"))
        self.memory_spin = NoWheelDoubleSpinBox()
        self.memory_spin.setRange(1.0, 64.0)
        self.memory_spin.setSingleStep(0.5)
        # The number is the value; the row label carries the unit, so no suffix here.
        self.memory_spin.setAccessibleName(
            tr("instances.detail.row.memory") + tr("unit.gb.label")
        )
        memory_box = QWidget()
        memory_layout = QVBoxLayout(memory_box)
        memory_layout.setContentsMargins(0, 0, 0, 0)
        memory_layout.setSpacing(4)
        memory_layout.addWidget(self.memory_follow_check)
        memory_layout.addWidget(self.memory_spin)

        self.jvm_args_edit = QLineEdit()
        self.jvm_args_edit.setPlaceholderText(tr("instances.detail.settings.jvm_args"))
        self.jvm_args_edit.setAccessibleName(tr("instances.detail.settings.jvm_args"))
        self.game_args_edit = QLineEdit()
        self.game_args_edit.setPlaceholderText(tr("instances.detail.settings.game_args"))
        self.game_args_edit.setAccessibleName(tr("instances.detail.settings.game_args"))
        # Direct connect is the only way to hand the game a --server, and it is per instance: the launch
        # page no longer shows a field (it read as an advanced duplicate of a normal launch), so the value
        # lives here with the other per-instance settings and the launch page reads it when it launches.
        self.server_edit = QLineEdit()
        self.server_edit.setPlaceholderText(tr("launch.server.placeholder"))
        self.server_edit.setAccessibleName(tr("launch.server"))

        # Feel inheritance, per instance: source label + pick (which syncs once right away) + sync.
        self.feel_label = QLabel("")
        self.feel_label.setObjectName("hint")
        self.feel_label.setWordWrap(True)
        self.feel_pick_button = QPushButton(tr("instances.detail.feel.pick"))
        self.feel_pick_button.setObjectName("secondaryButton")
        self.feel_sync_button = QPushButton(tr("instances.detail.feel.sync"))
        self.feel_sync_button.setObjectName("secondaryButton")
        self.feel_hint = QLabel(tr("instances.detail.feel.hint"))
        self.feel_hint.setObjectName("hint")
        self.feel_hint.setWordWrap(True)
        feel_buttons = QHBoxLayout()
        feel_buttons.setContentsMargins(0, 0, 0, 0)
        feel_buttons.setSpacing(6)
        feel_buttons.addWidget(self.feel_label, 1)
        feel_buttons.addWidget(self.feel_pick_button)
        feel_buttons.addWidget(self.feel_sync_button)
        feel_box = QWidget()
        feel_layout = QVBoxLayout(feel_box)
        feel_layout.setContentsMargins(0, 0, 0, 0)
        feel_layout.setSpacing(4)
        feel_layout.addLayout(feel_buttons)
        feel_layout.addWidget(self.feel_hint)

        form.addRow(tr("instances.detail.row.isolation"), self.isolation_combo)
        form.addRow(tr("instances.detail.row.feel"), feel_box)
        form.addRow(tr("instances.detail.row.java"), java_box)
        form.addRow(
            tr("instances.detail.row.memory") + tr("unit.gb.label"), memory_box
        )
        # Direct connect: the row label is a plain label, not an ElidedLabel. The form measures its label
        # column before the stylesheet's 13px font reaches the widget (the fallback font measures this
        # string ~40% narrower), so an eliding label either collapsed to nothing or, with a minimum width,
        # overlapped its own field. _fill_settings re-measures this one in the painted font and lets the
        # form re-run its column sizing, which keeps the label beside the field instead of under it.
        self.server_label = QLabel(tr("launch.server"))
        form.addRow(self.server_label, self.server_edit)
        self.settings_form = form
        # These two used to be ElidedLabels. Their horizontal size policy is Ignored so a value can
        # shrink, but QFormLayout then measured the label column before the stylesheet font arrived and
        # reserved zero width for both, which made "JVM 参数" and "游戏参数" disappear entirely. A plain
        # wrapping label is the correct control here: the full sentence stays readable even in the long
        # languages, and it never asks the form for a minimum width that would compete with the fields.
        self.jvm_args_label = QLabel(tr("instances.detail.settings.jvm_args"))
        self.jvm_args_label.setWordWrap(True)
        self.jvm_args_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.game_args_label = QLabel(tr("instances.detail.settings.game_args"))
        self.game_args_label.setWordWrap(True)
        self.game_args_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        form.addRow(self.jvm_args_label, self.jvm_args_edit)
        form.addRow(self.game_args_label, self.game_args_edit)
        layout.addLayout(form)

        self.settings_save_button = QPushButton(tr("instances.detail.settings.save"))
        self.settings_reset_button = QPushButton(tr("instances.detail.settings.reset"))
        self.settings_reset_button.setObjectName("dangerButton")
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        buttons.addWidget(self.settings_save_button)
        buttons.addWidget(self.settings_reset_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.java_follow_check.toggled.connect(self._on_java_follow_toggled)
        self.memory_follow_check.toggled.connect(self._on_memory_follow_toggled)
        self.isolation_combo.currentIndexChanged.connect(self._on_isolation_changed)
        self.java_browse_button.clicked.connect(self._browse_java)
        self.feel_pick_button.clicked.connect(self._pick_feel_source)
        self.feel_sync_button.clicked.connect(self._sync_feel)
        self.settings_save_button.clicked.connect(self._save_settings)
        self.settings_reset_button.clicked.connect(self._reset_settings)
        self._on_java_follow_toggled(True)
        self._on_memory_follow_toggled(True)
        return card

    def _build_share_banner(self) -> tuple[QWidget, QLabel]:
        """Warning strip shown on the mods/resources tabs of a non-isolated instance."""
        box = QWidget()
        label = QLabel("")
        label.setObjectName("hint")
        label.setWordWrap(True)
        button = QPushButton(tr("instances.detail.share.enable"))
        button.setObjectName("secondaryButton")
        button.clicked.connect(self.enable_isolation)
        layout = QHBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(label, 1)
        layout.addWidget(button)
        box.setVisible(False)
        return box, label

    def _fill_header(self) -> None:
        inst = self.instance
        self.name_label.setText(inst.name)
        self.id_label.setText(tr("instances.detail.header.id", inst.id))
        self.dir_label.setText(tr("instances.detail.header.dir", str(self.resolved.launch_dir)))

    def _fill_overview(self) -> None:
        inst = self.instance
        cfg, _ = config.load()
        values = self.overview_values
        version_id = self.resolved.version_id
        values["version"].setText(version_id)
        values["profile"].setText(display_version_name(version_id))
        values["loader"].setText(self._loader_text(version_id))
        core_folder = instance_dir(self.game_dir, core_profile_id(self.game_dir, version_id))
        values["core_dir"].setText(str(core_folder))
        values["core_dir"].setToolTip(str(core_folder))
        values["game_dir"].setText(str(self.resolved.launch_dir))
        state = tr("common.on") if self.resolved.isolated else tr("common.off")
        values["isolation"].setText(state + " — " + self._isolation_reason())
        values["java"].setText(self._java_text(cfg))
        values["memory"].setText(
            tr("instances.detail.memory.value", f"{self.resolved.memory_gb:g}")
            + " — "
            + (
                tr("instances.detail.memory.source.instance")
                if self.resolved.memory_from_instance
                else tr("instances.detail.settings.follow_global")
            )
        )
        if inst.last_played:
            values["last_played"].setText(
                time.strftime("%Y-%m-%d %H:%M", time.localtime(inst.last_played))
            )
        else:
            values["last_played"].setText(tr("instances.detail.value.never"))
        values["note"].setText(inst.note or tr("instances.detail.value.no_note"))
        self._fill_icon()
        legacy = legacy_instances_dir(self.game_dir)
        if legacy is not None:
            self.legacy_label.setText(tr("instances.detail.legacy.notice", str(legacy)))
            self.legacy_label.setVisible(True)
        else:
            self.legacy_label.setVisible(False)

    def _isolation_reason(self) -> str:
        """Why the instance ended up isolated or not (the documented three-step rule)."""
        inst = self.instance
        if inst.isolated in (ISOLATION_ON, ISOLATION_OFF):
            return tr("instances.detail.isolation.reason.forced")
        folder = instance_dir(self.game_dir, inst.id)
        for sub in ("mods", "saves"):
            directory = folder / sub
            try:
                if directory.is_dir() and any(directory.iterdir()):
                    return tr("instances.detail.isolation.reason.auto")
            except OSError:
                continue
        return tr("instances.detail.isolation.reason.follow")

    def _java_text(self, cfg) -> str:
        pinned = self.instance.settings.java
        if pinned:
            return pinned
        global_java = getattr(cfg, "java_path", None)
        if global_java:
            return tr("instances.detail.java.follow_global", str(global_java))
        return tr("instances.detail.java.follow_auto")

    def _loader_text(self, version_id: str) -> str:
        """The loader a profile runs, or the honest "cannot read it" for a missing/broken profile."""
        if version_json_path(instance_dir(self.game_dir, version_id)) is None:
            return tr("instances.detail.modify.unknown")
        identity = profile_identity(self.game_dir, version_id)
        return identity.loader or tr("instances.detail.modify.vanilla")

    def _fill_banners(self) -> None:
        isolated = bool(self.resolved and self.resolved.isolated)
        shared = str(self.resolved.game_dir) if self.resolved else ""
        for banner, label in (
            (self.mods_banner, self.mods_banner_label),
            (self.res_banner, self.res_banner_label),
            (self.shader_banner, self.shader_banner_label),
        ):
            if isolated:
                banner.setVisible(False)
                continue
            label.setText(tr("instances.detail.share.banner", shared))
            banner.setVisible(True)

    def _fill_settings(self) -> None:
        inst = self.instance
        settings = inst.settings
        self._filling = True
        try:
            index = self.isolation_combo.findData(inst.isolated)
            self.isolation_combo.setCurrentIndex(max(index, 0))
            self.java_follow_check.setChecked(not settings.java)
            self.java_edit.setText(settings.java or "")
            self.memory_follow_check.setChecked(settings.memory_gb is None)
            memory = settings.memory_gb
            if memory is None and self.resolved is not None:
                memory = self.resolved.memory_gb
            self.memory_spin.setValue(min(max(float(memory or 1.0), 1.0), 64.0))
            self.jvm_args_edit.setText(settings.jvm_args)
            self.game_args_edit.setText(settings.game_args)
            self.server_edit.setText(settings.server)
        finally:
            self._filling = False
        self._on_java_follow_toggled(self.java_follow_check.isChecked())
        self._on_memory_follow_toggled(self.memory_follow_check.isChecked())
        self._sync_server_label_width()
        self._update_feel_row()

    def _sync_server_label_width(self) -> None:
        """Size the direct-connect label in the font that is actually painted.

        ``_build_settings`` explains why: QFormLayout measured this label before the stylesheet's 13px UI
        font reached the widget, and the fallback font measures the string about 40% narrower, so the
        column it reserved clipped the text. ``ensurePolished`` puts that font in force before measuring
        (it is also what makes this work when the page is filled before it is first shown), and
        invalidating the form once makes the reserved column and the painted text agree. Idempotent: the
        width is only written when it changes, so a reload does not churn the layout.
        """
        self.server_label.ensurePolished()
        width = self.server_label.fontMetrics().horizontalAdvance(self.server_label.text()) + 2
        if self.server_label.minimumWidth() != width:
            self.server_label.setMinimumWidth(width)
            self.settings_form.invalidate()

    def _on_java_follow_toggled(self, follow: bool) -> None:
        self.java_edit.setEnabled(not follow)
        self.java_browse_button.setEnabled(not follow)

    def _on_memory_follow_toggled(self, follow: bool) -> None:
        self.memory_spin.setEnabled(not follow)

    def _fill_icon(self) -> None:
        """Show the effective icon: the chosen rule / picture, else the automatic rule."""
        if self.instance is None:
            self.icon_button.setIcon(QIcon())
            self.icon_button.setEnabled(False)
            return
        pixmap = block_icons.instance_icon_pixmap(
            self.instance,
            instance_dir(self.game_dir, self.instance.id),
            DETAIL_ICON_SIZE,
            game_dir=self.game_dir,
            cache_root=block_textures.texture_cache_root(paths.launcher_dir()),
        )
        self.icon_button.setIcon(QIcon(pixmap))
        self.icon_button.setEnabled(True)

    def choose_icon(self) -> None:
        """Open the in-window icon picker: eight rules, 恢复自动 and 从文件选择…."""
        if self._require_instance() is None or self.instance is None:
            return
        cache_root = block_textures.texture_cache_root(paths.launcher_dir())
        folder = instance_dir(self.game_dir, self.instance.id)
        dialog = _IconChooserDialog(
            self,
            current=self.instance.icon,
            # The eight tiles are rendered once for the whole card instead of on every repaint.
            previews={
                rule: block_icons.rule_icon_pixmap(
                    rule, ICON_PICKER_ICON, game_dir=self.game_dir, cache_root=cache_root
                )
                for rule in block_icons.RULE_ICON_NAMES
            },
            auto_pixmap=block_icons.automatic_icon_pixmap(
                self.instance.id, ICON_PICKER_ICON, game_dir=self.game_dir, cache_root=cache_root
            ),
            current_pixmap=block_icons.instance_icon_pixmap(
                self.instance,
                folder,
                ICON_PICKER_ICON,
                game_dir=self.game_dir,
                cache_root=cache_root,
            ),
            on_pick=self._apply_icon,
        )
        dialog.ask()
        wants_file = dialog.wants_file
        dialog.deleteLater()
        if wants_file:
            # The native picker opens after the in-window card has closed: two modal surfaces must
            # never be stacked, and the card's job here is only to ask what comes next.
            self._choose_icon_file()

    def _apply_icon(self, value: str) -> bool:
        """Store one icon choice and refresh the page; False when it could not be saved."""
        if self.instance_id is None:
            return False
        try:
            inst = set_instance_icon(self.instance_id, value, self.game_dir)
        except InstancesError as exc:
            set_app_status(self, tr("instances.icon.msg.fail", str(exc)), "error")
            return False
        # Only the icon changed: repaint the one control and let the list rebuild itself. A full
        # reload here would re-scan the mods folder on every tile click, and the list's own refresh
        # (triggered by the signal below) already re-reads the instance.
        self.instance = inst
        self._fill_icon()
        self.changed.emit()  # the card list shows the new icon immediately
        if not value:
            set_app_status(self, tr("instances.icon.msg.auto", inst.name))
        elif value.startswith(block_icons.CUSTOM_ICON_PREFIX):
            set_app_status(self, tr("instances.icon.msg.saved", tr("instances.icon.custom")))
        else:
            set_app_status(
                self, tr("instances.icon.msg.saved", tr("instances.icon.rule." + value))
            )
        return True

    def _choose_icon_file(self) -> None:
        """Pick a picture with the native dialog, then store a copy inside the instance folder."""
        if self.instance_id is None:
            return
        chosen, _selected_filter = QFileDialog.getOpenFileName(
            self,
            tr("instances.icon.file"),
            "",
            tr("instances.icon.file_filter"),
        )
        if not chosen:
            return
        folder = instance_dir(self.game_dir, self.instance_id)
        try:
            value = save_custom_icon(Path(chosen), folder)
        except (ValueError, OSError) as exc:
            inwindow_dialog.warning(
                self, tr("instances.icon.title"), tr("instances.icon.error.invalid", str(exc))
            )
            return
        self._apply_icon(value)

    # ---------- feel inheritance ----------

    def _feel_is_isolated(self) -> bool:
        return bool(self.resolved.isolated) if self.resolved is not None else True

    def _update_feel_row(self) -> None:
        if self.instance is None:
            return
        isolated = self._feel_is_isolated()
        source = self.instance.feel_from
        if not isolated:
            self.feel_label.setText(tr("instances.detail.feel.not_isolated"))
        elif source:
            try:
                name = get_instance(source, self.game_dir).name
            except Exception:  # noqa: BLE001 - a deleted source is shown as missing
                name = ""
            self.feel_label.setText(
                tr("instances.detail.feel.from", name) if name else tr("settings.feel.missing")
            )
        else:
            self.feel_label.setText(tr("instances.detail.feel.none"))
        self.feel_pick_button.setEnabled(isolated)
        self.feel_sync_button.setEnabled(isolated and bool(source))

    def _pick_feel_source(self) -> None:
        """Pick a source instance in a list, then sync its feel into this instance once."""
        if self.instance is None:
            return
        from launcher.launch import feel

        sources = feel.feel_sources(game_dir=self.game_dir, exclude=self.instance_id)
        usable = [source for source in sources if source.available]
        if not usable:
            set_app_status(self, tr("instances.detail.feel.nothing"), "warning")
            return
        labels = [
            " · ".join(
                [
                    source.name,
                    source.version_id,
                    tr("settings.feel.pick.items", source.feel_count),
                ]
            )
            for source in usable
        ]
        dialog = _FeelChooserDialog(
            self,
            choices=[(source.instance_id, label) for source, label in zip(usable, labels)],
            current=self.instance.feel_from,
        )
        if dialog.ask() is not inwindow_dialog.Outcome.ACCEPTED:
            return
        source_id = dialog.chosen_id()
        if not source_id:
            return
        self._report_feel_result(
            feel.apply_feel(source_id, self.instance_id, game_dir=self.game_dir)
        )

    def _sync_feel(self) -> None:
        if self.instance is None:
            return
        from launcher.launch import feel

        result = feel.sync_instance_feel(self.instance_id, game_dir=self.game_dir)
        if result.reason == "no_source":
            set_app_status(self, tr("instances.detail.feel.no_source"), "warning")
            return
        self._report_feel_result(result)

    def _report_feel_result(self, result) -> None:
        if result.ok:
            try:
                update_instance(self.instance_id, game_dir=self.game_dir, feel_from=result.source_id)
            except InstancesError:
                pass
            self.reload()
            self.changed.emit()
            set_app_status(self, tr("instances.detail.feel.synced", result.source_id, result.total))
            return
        if result.reason == "not_isolated":
            set_app_status(self, tr("instances.detail.feel.not_isolated"), "warning")
        elif result.reason == "nothing":
            set_app_status(self, tr("instances.detail.feel.nothing"), "warning")
        elif result.reason == "missing":
            set_app_status(self, tr("settings.feel.missing"), "warning")
        else:
            set_app_status(self, tr("instances.detail.feel.failed"), "error")
