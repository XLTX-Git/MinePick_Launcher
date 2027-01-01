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

"""Component rows, staged changes and version pickers for the Modify tab."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from gui import (
    block_icons,
    i18n,
    inwindow_dialog,
    theme,
)
from gui.pages.versions_page import (
    _GROUP_ORDER as VERSION_GROUP_ORDER,
)
from gui.pages.versions_page import (
    _GROUP_TITLE_KEYS as VERSION_GROUP_TITLE_KEYS,
)
from gui.pages.versions_page import (
    _group_of as version_group_of,
)
from gui.pages.versions_page import (
    _GroupHeader as VersionGroupHeader,
)
from gui.pages.versions_page import (
    _LatestCard as VersionLatestCard,
)
from gui.pages.versions_page import (
    human_datetime as version_human_datetime,
)
from gui.widgets import (
    ElidedLabel,
    EmptyState,
    build_download_progress,
    set_app_status,
    widget_alive,
)
from launcher import paths
from launcher.instances import (
    SWITCH_LOADER,
    core_profile_id,
    instance_dir,
    profile_identity,
    switch_candidates,
)
from launcher.meta import block_textures, version_category
from launcher.meta.version import version_json_path
from launcher.mods.loaders import display_loader_name

tr = i18n.tr


#: A Fabric API jar's name, as Modrinth and CurseForge write it: ``fabric-api-0.92.6+1.20.1.jar``.
#: The task's own rule also accepts the underscore spelling older builds/files used.
FABRIC_API_PATTERN = re.compile(r"fabric[-_]api[-_](?P<version>.+)\.jar$", re.IGNORECASE)


def fabric_api_jar(mods_dir: Path) -> Path | None:
    """The Fabric API jar in ``mods_dir``, or None - the one fact the 修改 row is built from.

    Case-insensitive because a modpack may carry ``Fabric-API-....jar``; both spellings are accepted.
    The first match in name order is returned: two copies cannot both be loaded, and picking one
    deterministically keeps the row stable across reloads.
    """
    try:
        if not mods_dir.is_dir():
            return None
        candidates = [
            entry
            for entry in mods_dir.iterdir()
            if entry.is_file()
            and entry.name.casefold().endswith(".jar")
            and (
                entry.name.casefold().startswith("fabric-api")
                or entry.name.casefold().startswith("fabric_api")
            )
        ]
    except OSError:
        return None
    return min(candidates, key=lambda entry: entry.name.casefold()) if candidates else None


def fabric_api_version(filename: str) -> str:
    """``fabric-api-0.92.6+1.20.1.jar`` -> ``0.92.6+1.20.1``; the filename when it does not parse."""
    name = Path(filename).name
    match = FABRIC_API_PATTERN.search(name)
    if match is not None:
        version = match.group("version").strip()
        if version:
            return version
    return name


#: The switch pickers: one 56px card per installed version, the same shape the versions page gives a
#: loader choice (a painted button), because it is the same kind of decision - pick one row, go.
CHOICE_ROW_HEIGHT = 56
CHOICE_ROW_PADDING = 16
CHOICE_ROW_RADIUS = 8
CHOICE_ROW_CHEVRON = 12
#: The block icon the picker paints at the left of a row (the versions page uses the same size).
CHOICE_ROW_ICON = 24
#: The picker's list scrolls instead of growing the card past the window.
CHOICE_LIST_MAX_HEIGHT = 320
#: Catalog rows built at a time. The official manifest holds ~900 versions; building one widget per
#: entry in a dialog would repeat the stall the versions page fixes with its batches. Search reads the
#: whole catalog, and the "load more" row appends the next batch, so no version is unreachable.
CHOICE_PAGE = 60

#: Version category -> the label the chooser prints under the id.
_VERSION_TYPE_LABELS = {
    "release": "versions.type.release",
    "snapshot": "versions.type.snapshot",
    "old_beta": "versions.type.old_beta",
    "old_alpha": "versions.type.old_alpha",
    "april_fools": "versions.group.april",
}

#: What the chooser rows stand for. ``installed`` means "point at it"; ``loader_version`` means
#: "download this loader through its own installer, then point at the profile it creates".
@dataclass(frozen=True)
class _SwitchChoice:
    version_id: str
    minecraft: str
    loader: str = ""
    #: The API identifier behind ``loader`` (fabric / forge / neoforge / quilt). Empty for vanilla.
    #: A staged plan needs it: "who owns this row" is a different question from "what does its label
    #: say", and matching a translated sentence would be wrong the day a label changes.
    loader_id: str = ""
    installed: bool = False
    meta: str = ""
    loader_version: object | None = None

    @property
    def label(self) -> str:
        """``1.21.11 · Fabric 0.19.3`` - what the row's first line says."""
        loader = self.loader or tr("instances.detail.modify.vanilla")
        return f"{self.minecraft} · {loader}"

    @property
    def needs_install(self) -> bool:
        """True for anything this game folder cannot point at yet."""
        return not self.installed

    @property
    def is_loader_install(self) -> bool:
        return self.loader_version is not None

    def installer_identity(self) -> str:
        """The id or loader name the progress line can name before the profile exists."""
        if self.loader_version is not None:
            return self.loader
        return self.version_id


# ---------- 修改: the component rows ----------

#: The four components 修改 edits, in PCL's order. Only these four are supported: OptiFine,
#: LiteLoader, Cleanroom and the rest of PCL's list are deliberately absent.
MODIFY_MC = "minecraft"
MODIFY_LOADERS: tuple[str, ...] = ("fabric", "forge", "neoforge")
#: Fabric API is not a loader component in this launcher: it is an ordinary jar in ``mods/``, so it
#: gets a row of its own after Fabric instead of being folded into the loader choice. The key is
#: deliberately outside ``MODIFY_LOADERS``: a plan stages loader switches, and this jar's actions are
#: immediate (see the 修改 methods below).
MODIFY_FABRIC_API = "fabric_api"
MODIFY_ROW_ORDER: tuple[str, ...] = (MODIFY_MC, "fabric", MODIFY_FABRIC_API, "forge", "neoforge")
#: Loader id -> the proper noun the row shows. Loader names are names, not translated words.
LOADER_TITLES: dict[str, str] = {
    "fabric": "Fabric",
    "forge": "Forge",
    "neoforge": "NeoForge",
    "quilt": "Quilt",
}
#: The overview's row geometry: a 44px header line, and the expanded body starts indented under the
#: value column so a build row reads as belonging to its loader.
MODIFY_ROW_HEIGHT = 44
MODIFY_ROW_NAME_WIDTH = 112
MODIFY_ICON_SIZE = 18
#: The summary's loader mark: the planned loader's logo, or the grass block for a loader-free core.
MODIFY_SUMMARY_ICON = 24
#: One loader build row inside an expanded row: 34px, the versions page's compact-row rhythm.
LOADER_BUILD_ROW_HEIGHT = 34
#: Groups expanded in the Minecraft picker build their rows a batch at a time (snapshots alone are
#: ~800 entries); the manifest is never turned into widgets all at once.
PICKER_BATCH = 50


def _pencil_pixmap(color: str, size: int = 14) -> QPixmap:
    """A small pencil glyph for 修改, drawn rather than taken from the font (no tofu risk)."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.2, size / 11.0))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    # The body is one slanted stroke; the nib is a short cross stroke at its lower-left end.
    painter.drawLine(
        QPointF(size * 0.28, size * 0.72), QPointF(size * 0.76, size * 0.24)
    )
    painter.drawLine(
        QPointF(size * 0.24, size * 0.76), QPointF(size * 0.36, size * 0.64)
    )
    painter.drawLine(
        QPointF(size * 0.28, size * 0.72), QPointF(size * 0.24, size * 0.76)
    )
    painter.end()
    return pixmap


def _reset_pixmap(color: str, size: int = 16) -> QPixmap:
    """A small circular-arrow glyph for 开始重置 (PCL's rotate-ccw), drawn, not from the font."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.3, size / 10.0))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    box = QRectF(size * 0.20, size * 0.20, size * 0.60, size * 0.60)
    # Three quarters of a circle, then the arrow head at the open end (top left).
    painter.drawArc(box, 40 * 16, 280 * 16)
    head = size * 0.14
    tip = QPointF(size * 0.20, size * 0.30)
    painter.drawLine(tip, QPointF(tip.x() + head, tip.y() - head * 0.2))
    painter.drawLine(tip, QPointF(tip.x() + head * 0.2, tip.y() + head))
    painter.end()
    return pixmap


class _RowGlyphButton(QAbstractButton):
    """A 26px icon button that paints its own chevron or cross.

    Painted for the reason the versions page paints its chevrons: the UI font has no guaranteed
    U+203A/U+2715, and a missing glyph would be a tofu box in the middle of the row. It is still a
    real button - one Tab stop, Space/Enter activate it, and assistive technology reads the name the
    caller gives it.
    """

    SIZE = 26

    def __init__(self, shape: str, *, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._shape = shape  # "chevron" | "up" | "cross"
        self._hover = False
        self.setObjectName("modifyRowGlyph")
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(name)
        self.setToolTip(name)

    def shape(self) -> str:
        return self._shape

    def set_shape(self, shape: str) -> None:
        if self._shape != shape:
            self._shape = shape
            self.update()

    def sizeHint(self) -> QSize:
        return QSize(self.SIZE, self.SIZE)

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event) -> None:
        tokens = theme.current_tokens() or theme.theme_palette("light")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._hover and self.isEnabled():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens.get("BG_HOVER", "#e6eaf0")))
            painter.drawRoundedRect(
                QRectF(0, 0, self.SIZE, self.SIZE), 6.0, 6.0
            )
        if self.hasFocus() and bool(self.property("keyboardFocus")):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens.get("FOCUS_RING", "#3b82f6")), 1.0))
            painter.drawRoundedRect(
                QRectF(0.5, 0.5, self.SIZE - 1.0, self.SIZE - 1.0), 6.0, 6.0
            )
        color = QColor(
            tokens.get("FG_HINT", "#4f6070")
            if self.isEnabled()
            else tokens.get("FG_DISABLED", "#9aa7b4")
        )
        pen = QPen(color)
        pen.setWidthF(1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        middle = self.SIZE / 2.0
        if self._shape == "cross":
            arm = self.SIZE * 0.20
            painter.drawLine(
                QPointF(middle - arm, middle - arm), QPointF(middle + arm, middle + arm)
            )
            painter.drawLine(
                QPointF(middle - arm, middle + arm), QPointF(middle + arm, middle - arm)
            )
        elif self._shape == "up":
            arm = self.SIZE * 0.18
            painter.drawPolyline(
                QPolygonF(
                    [
                        QPointF(middle - arm, middle + arm * 0.7),
                        QPointF(middle, middle - arm * 0.7),
                        QPointF(middle + arm, middle + arm * 0.7),
                    ]
                )
            )
        else:
            arm = self.SIZE * 0.18
            painter.drawPolyline(
                QPolygonF(
                    [
                        QPointF(middle - arm * 0.7, middle - arm),
                        QPointF(middle + arm * 0.7, middle),
                        QPointF(middle - arm * 0.7, middle + arm),
                    ]
                )
            )
        painter.end()


class _ComponentRow(QWidget):
    """One component of the core: a name, its version (or why it cannot be chosen), and its actions.

    The row is a summary line, not a control: the whole row is not clickable (a mis-click would
    change a loader). The actions are the two small buttons on the right (修改 for Minecraft, ✕/›
    for a loader), each a real focusable button with its own accessible name.

    A loader row owns an expandable body. Expanding it lists that loader's compatible builds in
    place (``›`` becomes ``⌃``); the list is built by the page, because only the page knows which
    builds are installed and how to reach the loader source.
    """

    def __init__(self, key: str, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName("modifyComponentRow")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QWidget()
        header.setObjectName("modifyComponentHeader")
        header.setMinimumHeight(MODIFY_ROW_HEIGHT)
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 4, 0, 4)
        row.setSpacing(8)
        self.name_label = QLabel(title)
        self.name_label.setObjectName("modifyRowName")
        self.name_label.setFixedWidth(MODIFY_ROW_NAME_WIDTH)
        self.icon_label = QLabel()
        self.icon_label.setObjectName("modifyRowIcon")
        self.icon_label.setFixedSize(MODIFY_ICON_SIZE, MODIFY_ICON_SIZE)
        self.icon_label.setVisible(False)
        self.value_label = ElidedLabel("", elide_mode=Qt.TextElideMode.ElideRight)
        self.value_label.setObjectName("modifyRowValue")
        self.edit_button = QPushButton(tr("instances.detail.modify.edit"))
        self.edit_button.setObjectName("modifyRowAction")
        self.edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_button.setIcon(QIcon(_pencil_pixmap(theme.current_tokens().get("FG_HINT", "#4f6070"))))
        self.edit_button.setIconSize(QSize(14, 14))
        self.edit_button.setVisible(False)
        self.change_button = _RowGlyphButton(
            "chevron", name=tr("instances.detail.modify.row.change")
        )
        self.change_button.setVisible(False)
        self.remove_button = _RowGlyphButton(
            "cross", name=tr("instances.detail.modify.row.remove")
        )
        self.remove_button.setVisible(False)
        row.addWidget(self.name_label)
        row.addWidget(self.icon_label)
        row.addWidget(self.value_label, 1)
        row.addWidget(self.edit_button)
        row.addWidget(self.remove_button)
        row.addWidget(self.change_button)
        outer.addWidget(header)
        self._header = header

        self.body = QWidget()
        self.body.setObjectName("modifyComponentBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(MODIFY_ROW_NAME_WIDTH, 0, 0, 8)
        self.body_layout.setSpacing(4)
        self.body.setVisible(False)
        outer.addWidget(self.body)
        self._expanded = False

    # ---------- data ----------

    def value_text(self) -> str:
        return self.value_label.text()

    def value_muted(self) -> bool:
        return bool(self.value_label.property("muted"))

    def set_value(
        self,
        text: str,
        *,
        muted: bool = False,
        icon: QPixmap | None = None,
        tooltip: str = "",
    ) -> None:
        """One line: the version with its loader mark, or the reason this component cannot be used."""
        self.value_label.setText(text)
        self.value_label.setToolTip(tooltip or text)
        if bool(self.value_label.property("muted")) != muted:
            self.value_label.setProperty("muted", muted)
            style = self.value_label.style()
            if style is not None:
                style.unpolish(self.value_label)
                style.polish(self.value_label)
        if icon is None or icon.isNull():
            self.icon_label.clear()
            self.icon_label.setVisible(False)
        else:
            self.icon_label.setPixmap(
                icon.scaled(
                    MODIFY_ICON_SIZE,
                    MODIFY_ICON_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.icon_label.setVisible(True)

    def set_actions(self, *, edit: bool = False, change: bool = False, remove: bool = False) -> None:
        self.edit_button.setVisible(edit)
        self.change_button.setVisible(change)
        self.remove_button.setVisible(remove)

    def set_busy(self, busy: bool) -> None:
        for button in (self.edit_button, self.change_button, self.remove_button):
            button.setEnabled(not busy)

    def set_remove_name(self, name: str) -> None:
        self.remove_button.setAccessibleName(name)
        self.remove_button.setToolTip(name)

    # ---------- expansion ----------

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool, *, shape: str | None = None) -> None:
        self._expanded = expanded
        self.body.setVisible(expanded)
        self.change_button.set_shape(shape or ("up" if expanded else "chevron"))
        self.setProperty("expanded", expanded)
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def clear_body(self) -> None:
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()


class _LoaderBuildRow(QAbstractButton):
    """One loader build inside an expanded row: version, stability and what choosing it does.

    Compact (34px, one line) on purpose: this list sits *inside* the card, under the row that owns
    it, so it must read as a sub-list rather than a second page. ``当前`` marks the build the
    instance runs now; every other row applies the normal switch flow when clicked.
    """

    def __init__(
        self,
        choice: _SwitchChoice,
        *,
        title: str,
        stability: str,
        current: bool,
        status: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.choice = choice
        self.title = title
        self.stability = stability
        self.current = current
        self.status = status
        self._hover = False
        self.setObjectName("loaderBuildRow")
        self.setFixedHeight(LOADER_BUILD_ROW_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setEnabled(not current)
        parts = [title, stability, status]
        self.setAccessibleName(" · ".join(part for part in parts if part))
        self.setToolTip(self.accessibleName())

    def title_text(self) -> str:
        return self.title

    def stability_text(self) -> str:
        return self.stability

    def status_text(self) -> str:
        return self.status

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event) -> None:
        tokens = theme.current_tokens() or theme.theme_palette("light")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if (self._hover and self.isEnabled()) or self.current:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(
                QColor(
                    tokens.get(
                        "ACCENT_TINT" if self.current else "BG_HOVER", "#eef2f7"
                    )
                )
            )
            painter.drawRoundedRect(
                QRectF(0, 0, self.width(), self.height()), 6.0, 6.0
            )
        if self.hasFocus() and bool(self.property("keyboardFocus")):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens.get("FOCUS_RING", "#3b82f6")), 1.0))
            painter.drawRoundedRect(
                QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), 6.0, 6.0
            )
        title_font = QFont(self.font())
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        meta_font = QFont(self.font())
        meta_font.setPixelSize(12)
        title_metrics = QFontMetrics(title_font)
        meta_metrics = QFontMetrics(meta_font)
        right = self.width() - 10 - meta_metrics.horizontalAdvance(self.status) - 12
        title_width = max(0, right - 10)
        text_color = QColor(
            tokens.get("FG_TEXT", "#1f2a36")
            if self.isEnabled()
            else tokens.get("FG_HINT", "#4f6070")
        )
        painter.setFont(title_font)
        painter.setPen(text_color)
        title = self.title_text()
        stability_width = (
            meta_metrics.horizontalAdvance(self.stability) + 10 if self.stability else 0
        )
        painter.drawText(
            QRectF(10, 0, max(0, title_width - stability_width), self.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            title_metrics.elidedText(
                title, Qt.TextElideMode.ElideRight, max(0, title_width - stability_width)
            ),
        )
        if self.stability:
            painter.setFont(meta_font)
            painter.setPen(QColor(tokens.get("FG_HINT", "#4f6070")))
            painter.drawText(
                QRectF(
                    10 + max(0, title_width - stability_width) + 8,
                    0,
                    stability_width,
                    self.height(),
                ),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                self.stability,
            )
        painter.setFont(meta_font)
        painter.setPen(
            QColor(
                tokens.get("ACCENT_TEXT", "#2f7d5b")
                if self.status
                else tokens.get("FG_HINT", "#4f6070")
            )
        )
        painter.drawText(
            QRectF(right, 0, self.width() - right - 10, self.height()),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            meta_metrics.elidedText(
                self.status, Qt.TextElideMode.ElideRight, max(0, self.width() - right - 10)
            ),
        )
        painter.end()


def _version_block_pixmap(
    version_id: str, version_type: str, *, installed: bool, game_dir: Path
) -> QPixmap:
    """The block the versions page would draw for this version, or an empty pixmap.

    Same function the versions page uses, so a row here and the same row there cannot disagree about
    what 26.3 looks like. Only an installed version can read its own texture from the game folder;
    everything else falls back to the drawn block.
    """
    from gui import block_icons
    from launcher.meta import block_textures

    try:
        category = block_textures.icon_category(version_id, version_type)
        block = block_textures.block_name_for_category(category)
        return block_icons.block_pixmap(
            block,
            CHOICE_ROW_ICON,
            game_dir=game_dir if installed else None,
            version_id=version_id,
            cache_root=block_textures.texture_cache_root(paths.launcher_dir()),
        )
    except Exception:  # noqa: BLE001 - an icon is decoration; a failure must not empty the row
        return QPixmap()


class _VersionChoiceRow(QAbstractButton):
    """One version the instance can be pointed at: its identity, its state and its profile id.

    A real ``QAbstractButton``: it is one Tab stop, Space/Enter activate it and assistive technology
    reads both lines as the button's name. Painted rather than composed for the reason the versions
    page paints its loader rows: the text has to elide on one line instead of reporting an unwrapped
    width, which would widen the dialog for the longest id.

    ``installed`` frames the row as "point here"; a catalog entry says "未安装 · 将下载" and the page
    treats it as a request to install first. The state is painted, not a second widget, so a list of
    hundreds of manifest entries stays one widget each.
    """

    def __init__(self, choice: _SwitchChoice, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.identity = choice
        self.choice = choice
        self.setObjectName("versionChoiceRow")
        self.setFixedHeight(CHOICE_ROW_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._hover = False
        #: The block standing for this version's type, when one could be drawn. Painted at the row's
        #: left edge; the text starts to its right.
        self._icon: QPixmap | None = None
        self.setAccessibleName(f"{self.label_text()} · {self.status_text()}")
        self.setAccessibleDescription(self.meta_text())
        self.setToolTip(self.meta_text())

    def set_block_icon(self, pixmap: QPixmap | None) -> None:
        """Give the row the same block the versions page would show for this version."""
        self._icon = pixmap if pixmap is not None and not pixmap.isNull() else None
        self.update()

    def label_text(self) -> str:
        """``1.21.11 · Fabric 0.19.3`` - what the instance would run, in one line."""
        return self.choice.label

    def status_text(self) -> str:
        if not self.choice.installed:
            return tr("instances.detail.modify.status.download")
        return tr("instances.detail.modify.status.installed")

    def meta_text(self) -> str:
        """The second line: the profile id, or the catalog's type/date for a version to download."""
        return self.choice.meta or self.choice.version_id or self.choice.loader

    # ---------- interaction ----------

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()

    # ---------- painting ----------

    def paintEvent(self, event) -> None:
        tokens = theme.current_tokens() or theme.theme_palette("light")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        card = QRectF(0.5, 0.5, self.width() - 1.0, CHOICE_ROW_HEIGHT - 1.0)
        border = QColor(tokens.get("BORDER_TABLE", "#dfe4ea"))
        background = QColor(tokens.get("BG_LIST", "#ffffff"))
        if self._hover:
            border = QColor(tokens.get("BORDER_HOVER", border.name()))
        if self.hasFocus() and bool(self.property("keyboardFocus")):
            border = QColor(tokens.get("FOCUS_RING", border.name()))
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(background)
        painter.drawRoundedRect(card, CHOICE_ROW_RADIUS, CHOICE_ROW_RADIUS)

        chevron_left = self.width() - CHOICE_ROW_PADDING - CHOICE_ROW_CHEVRON
        text_left = CHOICE_ROW_PADDING
        if self._icon is not None:
            icon_size = CHOICE_ROW_ICON
            painter.drawPixmap(
                CHOICE_ROW_PADDING,
                (CHOICE_ROW_HEIGHT - icon_size) // 2,
                icon_size,
                icon_size,
                self._icon,
            )
            text_left = CHOICE_ROW_PADDING + icon_size + 10
        title_font = QFont(self.font())
        title_font.setPixelSize(15)
        title_font.setWeight(QFont.Weight.DemiBold)
        meta_font = QFont(self.font())
        meta_font.setPixelSize(12)
        status_font = QFont(self.font())
        status_font.setPixelSize(12)
        status_metrics = QFontMetrics(status_font)
        status_text = self.status_text()
        status_width = min(
            status_metrics.horizontalAdvance(status_text) + 2,
            max(0, chevron_left - text_left - 60),
        )
        status_left = chevron_left - 12 - status_width
        text_width = max(0, status_left - 12 - text_left)

        painter.setFont(title_font)
        painter.setPen(QColor(tokens.get("FG_TEXT", "#1f2a36")))
        painter.drawText(
            QRectF(text_left, 8, text_width, 20),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QFontMetrics(title_font).elidedText(
                self.label_text(), Qt.TextElideMode.ElideRight, int(text_width)
            ),
        )
        painter.setFont(meta_font)
        painter.setPen(QColor(tokens.get("FG_HINT", "#4f6070")))
        painter.drawText(
            QRectF(text_left, 28, text_width, 18),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QFontMetrics(meta_font).elidedText(
                self.meta_text(), Qt.TextElideMode.ElideMiddle, int(text_width)
            ),
        )

        status_colour = (
            tokens.get("ACCENT_TEXT", tokens.get("FG_HINT", "#4f6070"))
            if self.choice.needs_install
            else tokens.get("FG_HINT", "#4f6070")
        )
        painter.setFont(status_font)
        painter.setPen(QColor(status_colour))
        painter.drawText(
            QRectF(status_left, 0, status_width, CHOICE_ROW_HEIGHT),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            status_metrics.elidedText(status_text, Qt.TextElideMode.ElideRight, int(status_width)),
        )

        # A drawn chevron: the UI font has no guaranteed U+203A, and a missing glyph would be a tofu
        # box in the middle of the row.
        pen = QPen(QColor(tokens.get("FG_HINT", "#4f6070")))
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        middle = CHOICE_ROW_HEIGHT / 2.0
        inset = CHOICE_ROW_CHEVRON * 0.28
        painter.drawPolyline(
            QPolygonF(
                [
                    QPointF(chevron_left + inset, middle - inset * 1.6),
                    QPointF(chevron_left + CHOICE_ROW_CHEVRON - inset, middle),
                    QPointF(chevron_left + inset, middle + inset * 1.6),
                ]
            )
        )
        painter.end()


class _SwitchConfirmDialog(inwindow_dialog.InWindowDialog):
    """The second confirmation: what changes, what stays, and the backup option.

    The backup is checked by default and lives inside the question rather than in a settings page:
    the user asked for one switch, and the copy that protects it belongs to that one answer. Enter
    activates 取消 on purpose - re-pointing a working instance is not something a stray Return should
    do, so the safe answer is the default one.

    A target that is not installed yet gets the longer body: the core is downloaded and written to
    ``versions/`` before the pointer moves, so "what happens" is more than one field this time.
    """

    def __init__(
        self, parent: QWidget | None, *, current: str, target: str, needs_install: bool = False
    ) -> None:
        super().__init__(
            parent,
            title=tr("instances.detail.modify.confirm.title"),
            severity="question",
        )
        body_key = (
            "instances.detail.modify.confirm.body_install"
            if needs_install
            else "instances.detail.modify.confirm.body"
        )
        self.add_body(tr(body_key, target, current))
        self.backup_check = QCheckBox(tr("instances.detail.modify.confirm.backup"))
        self.backup_check.setChecked(True)
        self.backup_check.setAccessibleName(tr("instances.detail.modify.confirm.backup"))
        self.backup_check.setToolTip(tr("instances.detail.modify.confirm.backup"))
        self.card_layout.addWidget(self.backup_check)
        accept_key = (
            "instances.detail.modify.confirm.accept_install"
            if needs_install
            else "instances.detail.modify.confirm.accept"
        )
        self.add_buttons(
            [
                (tr("dialog.cancel"), inwindow_dialog.Outcome.REJECTED),
                (tr(accept_key), inwindow_dialog.Outcome.ACCEPTED),
            ],
            default=inwindow_dialog.Outcome.REJECTED,
        )

    @property
    def wants_backup(self) -> bool:
        return self.backup_check.isChecked()


class ModifyMixin:
    def _build_modify(self) -> QWidget:
        """修改: the core as one summary line plus one row per component.

        Two views live in this panel and the sidebar never notices which one is showing:

        * the overview (this method's card) - instance summary, four component rows and 开始重置;
        * the version picker (``_build_modify_picker``) - what 修改 on the Minecraft row opens, with
          a 返回 button that changes nothing.

        A loader row does not switch views at all: its ``›`` expands the compatible builds *inside*
        the row (``›`` becomes ``⌃``), so comparing two loaders keeps the summary in sight.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # A Fabric instance without Fabric API is the state in which "the mods do not work" is the
        # next thing the user will report. The strip is above the card, in the page's own column, and
        # is shown only for that exact state (see _refresh_fabric_api).
        self.modify_warning = QLabel(tr("instances.detail.fabric_api.warning"))
        self.modify_warning.setObjectName("modifyWarning")
        self.modify_warning.setWordWrap(True)
        self.modify_warning.setVisible(False)
        layout.addWidget(self.modify_warning)

        self.modify_stack = QStackedWidget()
        self.modify_stack.setObjectName("instanceModifyStack")
        # 0 = overview, 1 = version picker. The order is also the default the page opens on.
        self.modify_stack.addWidget(self._build_modify_overview())
        self.modify_stack.addWidget(self._build_modify_picker())
        layout.addWidget(self.modify_stack)
        return page

    @staticmethod
    def _modify_separator() -> QFrame:
        """The 1px rule between component rows (QSS paints it from BORDER_LIST)."""
        line = QFrame()
        line.setObjectName("modifySeparator")
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Plain)
        line.setFixedHeight(1)
        return line

    def _build_modify_overview(self) -> QWidget:
        """The overview card: what runs now, what can be changed, and 开始重置."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        card, card_layout = self._make_card()
        summary = QWidget()
        summary.setObjectName("modifySummary")
        summary_row = QHBoxLayout(summary)
        summary_row.setContentsMargins(0, 0, 0, 0)
        summary_row.setSpacing(12)
        self.modify_summary_icon = QLabel()
        self.modify_summary_icon.setObjectName("modifySummaryIcon")
        self.modify_summary_icon.setFixedSize(MODIFY_SUMMARY_ICON, MODIFY_SUMMARY_ICON)
        self.modify_summary_icon.setVisible(False)
        self.modify_summary_title = QLabel(tr("instances.detail.value.none"))
        self.modify_summary_title.setObjectName("modifySummaryTitle")
        self.modify_summary_subtitle = QLabel("")
        self.modify_summary_subtitle.setObjectName("hint")
        summary_row.addWidget(self.modify_summary_icon)
        summary_row.addWidget(self.modify_summary_title)
        summary_row.addWidget(self.modify_summary_subtitle, 1)
        card_layout.addWidget(summary)
        card_layout.addWidget(self._modify_separator())

        # The page used to paint nothing at all while the instance was being read: an EmptyState is
        # the honest placeholder, and it is what the tab shows until _fill_modify has real data.
        self.modify_loading = EmptyState(tr("instances.detail.loading"))
        card_layout.addWidget(self.modify_loading)

        self.modify_rows_container = QWidget()
        self.modify_rows_container.setObjectName("modifyRows")
        rows_layout = QVBoxLayout(self.modify_rows_container)
        rows_layout.setContentsMargins(0, 0, 0, 0)
        rows_layout.setSpacing(0)
        self.modify_rows: dict[str, _ComponentRow] = {}
        self._fabric_api_separator_before: QFrame | None = None
        self._fabric_api_separator_after: QFrame | None = None
        for index, key in enumerate(MODIFY_ROW_ORDER):
            title = "Minecraft" if key == MODIFY_MC else (
                "Fabric API" if key == MODIFY_FABRIC_API else LOADER_TITLES[key]
            )
            row = _ComponentRow(key, title)
            if index:
                separator = self._modify_separator()
                rows_layout.addWidget(separator)
                if key == MODIFY_FABRIC_API:
                    self._fabric_api_separator_before = separator
                elif MODIFY_ROW_ORDER[index - 1] == MODIFY_FABRIC_API:
                    self._fabric_api_separator_after = separator
            rows_layout.addWidget(row)
            self.modify_rows[key] = row
        card_layout.addWidget(self.modify_rows_container)

        self.modify_rows[MODIFY_MC].edit_button.clicked.connect(self.change_game_version)
        for loader_key in MODIFY_LOADERS:
            row = self.modify_rows[loader_key]
            row.change_button.clicked.connect(
                partial(self.toggle_loader_row, loader_key)
            )
            row.remove_button.clicked.connect(partial(self.remove_loader, loader_key))
        fabric_api_row = self.modify_rows[MODIFY_FABRIC_API]
        fabric_api_row.change_button.clicked.connect(self.toggle_fabric_api_row)
        fabric_api_row.remove_button.clicked.connect(self.remove_fabric_api)

        self.modify_hint = QLabel(tr("instances.detail.modify.hint"))
        self.modify_hint.setObjectName("hint")
        self.modify_hint.setWordWrap(True)
        card_layout.addWidget(self.modify_hint)

        #: The last failure, in place: a status line is overwritten by the next message, and "the
        #: instance still runs the old core because the download failed" is information to keep.
        self.modify_error = QLabel("")
        self.modify_error.setObjectName("hint")
        self.modify_error.setWordWrap(True)
        self.modify_error.setVisible(False)
        card_layout.addWidget(self.modify_error)
        self.modify_result = QLabel("")
        self.modify_result.setObjectName("hint")
        self.modify_result.setWordWrap(True)
        self.modify_result.setVisible(False)
        card_layout.addWidget(self.modify_result)

        card_layout.addWidget(self._modify_separator())
        self.reset_button = QPushButton(tr("instances.detail.modify.reset.start"))
        self.reset_button.setObjectName("modifyResetButton")
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.setAccessibleName(tr("instances.detail.modify.reset.start"))
        self.reset_button.setEnabled(False)
        self.reset_button.clicked.connect(self._on_modify_button)
        #: Completes a folder that other launchers left half-installed; sits next to 重置 because both
        #: answer "this instance does not run, make it run" - one rebuilds the core, one fetches the
        #: files that are simply absent. It never rewrites the profile.
        self.verify_button = QPushButton(tr("instances.detail.modify.verify"))
        self.verify_button.setObjectName("secondaryButton")
        self.verify_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.verify_button.setAccessibleName(tr("instances.detail.modify.verify"))
        self.verify_button.setEnabled(False)
        self.verify_button.clicked.connect(self._verify_files)
        reset_row = QHBoxLayout()
        reset_row.setContentsMargins(0, 4, 0, 0)
        reset_row.setSpacing(8)
        reset_row.addStretch(1)
        reset_row.addWidget(self.verify_button)
        reset_row.addWidget(self.reset_button)
        reset_row.addStretch(1)
        card_layout.addLayout(reset_row)

        # The core job reports in two places: this row (what the next second is doing, with a cancel
        # button) and the window's task list (the same numbers, surviving a page change). Both read
        # the one ProgressBridge, so they cannot disagree.
        self.switch_state_label = QLabel("")
        self.switch_state_label.setObjectName("hint")
        self.switch_state_label.setWordWrap(True)
        self.switch_state_label.setVisible(False)
        card_layout.addWidget(self.switch_state_label)
        self.switch_progress_row, self.switch_progress_bar, self.switch_progress_text = (
            build_download_progress("switchProgress")
        )
        self.switch_cancel_button = QPushButton(tr("instances.detail.modify.cancel"))
        self.switch_cancel_button.setObjectName("secondaryButton")
        self.switch_cancel_button.setAccessibleName(tr("instances.detail.modify.cancel"))
        self.switch_cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.switch_cancel_button.clicked.connect(self.cancel_switch)
        progress_row = QWidget()
        progress_layout = QHBoxLayout(progress_row)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.setSpacing(8)
        progress_layout.addWidget(self.switch_progress_row, 1)
        progress_layout.addWidget(self.switch_cancel_button)
        progress_row.setVisible(False)
        self.switch_progress_container = progress_row
        card_layout.addWidget(progress_row)

        layout.addWidget(card)
        layout.addStretch(1)
        return page

    def _build_modify_picker(self) -> QWidget:
        """The Minecraft version picker, shown in place of the overview (never a dialog).

        It reuses the versions page's own grouped-list widgets - the fold header and the latest-
        version card - so the two screens cannot drift apart. Rows are built per expanded fold, a
        batch at a time: the official manifest is ~900 entries and the picker is inside the panel,
        not a page of its own.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        card, card_layout = self._make_card()
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.picker_back_button = QPushButton("← " + tr("instances.detail.modify.back"))
        self.picker_back_button.setObjectName("backButton")
        self.picker_back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.picker_back_button.setAccessibleName(tr("instances.detail.modify.back"))
        self.picker_back_button.clicked.connect(self._show_modify_overview)
        self.picker_title = QLabel("")
        self.picker_title.setObjectName("instanceCardTitle")
        header.addWidget(self.picker_back_button)
        header.addWidget(self.picker_title, 1)
        card_layout.addLayout(header)

        self.picker_subtitle = QLabel("")
        self.picker_subtitle.setObjectName("hint")
        self.picker_subtitle.setWordWrap(True)
        card_layout.addWidget(self.picker_subtitle)
        self.picker_status = QLabel("")
        self.picker_status.setObjectName("hint")
        self.picker_status.setWordWrap(True)
        self.picker_status.setVisible(False)
        card_layout.addWidget(self.picker_status)

        self.picker_body = QWidget()
        self.picker_body.setObjectName("modifyPickerBody")
        self.picker_body_layout = QVBoxLayout(self.picker_body)
        self.picker_body_layout.setContentsMargins(0, 0, 0, 0)
        self.picker_body_layout.setSpacing(8)
        card_layout.addWidget(self.picker_body)

        layout.addWidget(card)
        layout.addStretch(1)
        return page

    # ---------- 修改: reading and rendering ----------

    def _fill_modify(self) -> None:
        """Read the core the launch path really resolves and render the four component rows.

        The rows show a *plan* when one is staged: choosing a build, or removing a loader, only
        records what 开始修改 would do. ``_plan`` is the one piece of staged state; it is cleared when
        the plan is applied, when the instance changes, and when it would change nothing.
        """
        ready = self.instance is not None and self.resolved is not None
        self._modify_ready = ready
        self.modify_loading.setText(
            tr("instances.detail.loading")
            if self.instance_id
            else tr("instances.msg.need_select")
        )
        self.modify_loading.setVisible(not ready)
        self.modify_rows_container.setVisible(ready)
        self.modify_hint.setVisible(ready)
        self._collapse_loader_row()
        self._collapse_fabric_api_row()
        for row in self.modify_rows.values():
            row.clear_body()
            row.set_expanded(False)
        self._identity = None
        if not ready:
            self.modify_summary_title.setText(tr("instances.detail.value.none"))
            self.modify_summary_subtitle.setText("")
            self._remove_target = None
            self._reset_fabric_api_state()
            self.modify_warning.setVisible(False)
            for row in self.modify_rows.values():
                row.set_value(tr("instances.detail.value.none"), muted=True)
                row.set_actions()
            self._sync_modify_summary()
            self._sync_modify_button()
            return
        version_id = self.resolved.version_id
        identity = profile_identity(self.game_dir, version_id)
        core_folder = instance_dir(self.game_dir, core_profile_id(self.game_dir, version_id))
        self._core_known = version_json_path(core_folder) is not None
        self._identity = identity if self._core_known else None
        self._identity_minecraft = identity.minecraft
        # Safe removal: a loader that is unreadable, or a game version with no loader-free profile,
        # has no safe target - the cross is then simply not shown rather than pretending.
        self._remove_target = (
            self._safe_removal_target(version_id) if identity.loader_id else None
        )
        self.modify_summary_title.setText(self.instance.name)
        self._render_modify_rows()
        self._sync_modify_button()

    def _render_modify_rows(self) -> None:
        """Paint the rows from the staged plan when there is one, else from the current core.

        Compatibility is a property of the *planned* core: with NeoForge staged on a Fabric
        instance, Fabric's own row says "与 NeoForge 不兼容" - the row describes what applying the
        plan would mean, not what is on disk this second.
        """
        unknown = tr("instances.detail.modify.unknown")
        plan = self._plan
        identity = self._identity
        planned_loader = plan.loader_id if plan is not None else (
            identity.loader_id if identity is not None else ""
        )
        planned_loader_label = (
            LOADER_TITLES.get(planned_loader, planned_loader) if planned_loader else ""
        )
        planned_minecraft = (
            plan.minecraft
            if plan is not None and plan.minecraft
            else (identity.minecraft if identity is not None else "")
        )
        mc_row = self.modify_rows[MODIFY_MC]
        if identity is None:
            mc_row.set_value(unknown, muted=True)
            mc_row.set_actions(edit=True)
        else:
            mc_row.set_value(planned_minecraft or unknown, tooltip=planned_minecraft)
            mc_row.set_actions(edit=True)
        accent = (theme.current_tokens() or theme.theme_palette("light")).get(
            "ACCENT", "#35a06a"
        )
        for key in MODIFY_LOADERS:
            row = self.modify_rows[key]
            if identity is None:
                row.set_value(unknown, muted=True)
                row.set_actions()
                continue
            if key == planned_loader:
                if plan is not None and plan.loader_id == key:
                    build = self._loader_build(plan.loader) or plan.loader_version or key
                else:
                    build = self._loader_build(identity.loader) or identity.loader
                row.set_value(build, icon=block_icons.loader_pixmap(key, accent, MODIFY_ICON_SIZE))
                row.set_actions(change=True, remove=self._remove_target is not None)
                row.set_remove_name(
                    tr(
                        "instances.detail.modify.row.remove.named",
                        LOADER_TITLES.get(key, key),
                    )
                )
            elif planned_loader:
                # Another loader owns the plan: this row names it instead of offering a replacement
                # that would silently discard the staged one.
                row.set_value(
                    tr("instances.detail.modify.incompatible", planned_loader_label),
                    muted=True,
                )
                row.set_actions()
            elif self._loader_availability.get((key, planned_minecraft)) is False:
                # The fourth state: this loader has no build for the planned game version at all.
                # Distinct from 不兼容 - no other loader is in the way, the game version is unsupported.
                row.set_value(tr("instances.detail.modify.no_versions"), muted=True)
                row.set_actions()
            else:
                row.set_value(tr("instances.detail.modify.can_add"), muted=True)
                row.set_actions(change=True)
        self._sync_modify_summary()
        self._set_modify_busy(self._switch_busy)
        self._render_fabric_api_row()
        self._refresh_loader_availability(planned_minecraft)

    def _sync_modify_summary(self) -> None:
        """The first line: the current core, and - when a plan is staged - what it would become."""
        identity = self._identity
        if identity is None:
            self.modify_summary_icon.clear()
            self.modify_summary_icon.setVisible(False)
            if self.instance is not None:
                self.modify_summary_subtitle.setText(
                    tr("instances.detail.loading")
                )
            return
        vanilla = tr("instances.detail.modify.vanilla")
        current = f"{identity.minecraft or tr('instances.detail.modify.unknown')} · {identity.loader or vanilla}"
        plan = self._plan
        if plan is None:
            self.modify_summary_subtitle.setText(current)
            target_loader = identity.loader_id
            tooltip = current
        else:
            target = f"{plan.minecraft or identity.minecraft} · {plan.loader or vanilla}"
            self.modify_summary_subtitle.setText(f"{current} → {target}")
            target_loader = plan.loader_id
            tooltip = self.modify_summary_subtitle.text()
        self.modify_summary_subtitle.setToolTip(tooltip)
        pixmap = self._summary_icon(target_loader)
        if pixmap is None:
            self.modify_summary_icon.clear()
            self.modify_summary_icon.setVisible(False)
        else:
            self.modify_summary_icon.setPixmap(pixmap)
            self.modify_summary_icon.setVisible(True)

    def _summary_icon(self, loader_id: str):
        """The planned loader's own mark, or the grass block for a loader-free core."""
        try:
            if loader_id:
                accent = (theme.current_tokens() or theme.theme_palette("light")).get(
                    "ACCENT", "#35a06a"
                )
                pixmap = block_icons.loader_pixmap(loader_id, accent, MODIFY_SUMMARY_ICON)
            else:
                pixmap = block_icons.rule_icon_pixmap(
                    "grass",
                    MODIFY_SUMMARY_ICON,
                    game_dir=self.game_dir,
                    cache_root=block_textures.texture_cache_root(paths.launcher_dir()),
                )
        except Exception:  # noqa: BLE001 - a missing texture must not break the summary
            return None
        if pixmap is None or pixmap.isNull():
            return None
        return pixmap

    def _sync_modify_button(self) -> None:
        """One primary button: 开始重置 with no plan, 开始修改 with one."""
        has_plan = self._plan is not None
        text = tr(
            "instances.detail.modify.start.modify"
            if has_plan
            else "instances.detail.modify.reset.start"
        )
        self.reset_button.setText(text)
        self.reset_button.setAccessibleName(text)
        colour = (theme.current_tokens() or theme.theme_palette("light")).get(
            "FG_SELECTED", "#ffffff"
        )
        pixmap = _pencil_pixmap(colour, 16) if has_plan else _reset_pixmap(colour, 16)
        self.reset_button.setIcon(QIcon(pixmap))
        self.reset_button.setIconSize(QSize(16, 16))
        self.reset_button.setEnabled(self._modify_ready and not self._switch_busy)
        # Completing files needs the same "an instance is loaded and no core job is running" gate as
        # the primary button: both download into the same folder.
        self.verify_button.setEnabled(self._modify_ready and not self._switch_busy)

    def _set_modify_busy(self, busy: bool) -> None:
        """One core job at a time: the primary button and every row action follow the same flag."""
        self.reset_button.setEnabled(not busy and self._modify_ready)
        self.verify_button.setEnabled(not busy and self._modify_ready)
        for row in self.modify_rows.values():
            row.set_busy(busy)

    # ---------- 修改: the staged plan ----------

    def _plan_is_current(self, choice: _SwitchChoice) -> bool:
        """True when the target is the profile (or the core profile) the instance runs now.

        A thin instance folder runs a profile it only inherits, so "is this the current core?" has
        two right answers: the instance's own id and the profile the chain reads the core from.
        """
        if not choice.installed or self.resolved is None:
            return False
        current = self.resolved.version_id
        return choice.version_id in {
            current,
            core_profile_id(self.game_dir, current),
        }

    def _set_plan(self, choice: _SwitchChoice | None) -> None:
        """Stage (or clear) the plan a 开始修改 click would apply. Never touches the disk."""
        if choice is not None and self._plan_is_current(choice):
            choice = None
        self._plan = choice
        self._collapse_loader_row()
        self._show_modify_overview()
        self._render_modify_rows()
        self._sync_modify_button()

    def planned_target(self) -> _SwitchChoice | None:
        """The staged target, for tests and for the apply step."""
        return self._plan

    @staticmethod
    def _loader_build(label: str) -> str:
        """``Fabric 0.19.3`` -> ``0.19.3`` (the row already names the loader)."""
        text = str(label or "").strip()
        if not text:
            return ""
        _name, _sep, build = text.partition(" ")
        return build.strip() or text

    def _current_minecraft(self) -> str:
        if self.resolved is None:
            return ""
        return profile_identity(self.game_dir, self.resolved.version_id).minecraft

    def _planned_minecraft(self) -> str:
        """The game version the rows describe: the staged one when there is a plan, else current."""
        if self._plan is not None and self._plan.minecraft:
            return self._plan.minecraft
        return self._current_minecraft()

    def _on_loader_availability(self, key: str, minecraft: str, builds) -> None:
        if not widget_alive(self):
            return
        builds = list(builds or [])
        self._loader_availability[(key, minecraft)] = bool(builds)
        self._loader_builds[(key, minecraft)] = (builds, "")
        if minecraft == self._planned_minecraft():
            self._render_modify_rows()
            if self._expanded_loader == key:
                self._fill_loader_body(key)

    def _on_loader_availability_failed(self, key: str, minecraft: str, message: str) -> None:
        if not widget_alive(self):
            return
        self._loader_availability[(key, minecraft)] = "error"
        if minecraft == self._planned_minecraft():
            self._render_modify_rows()

    def _safe_removal_target(self, version_id: str):
        """The loader-free profile of this game version, or None when there is no safe way out.

        Removing a loader is a pointer move to an *installed* profile that carries no loader (the
        vanilla ``1.21.11`` next to a Fabric instance). When no such profile exists, the cross is not
        shown: this page does not offer deletions it cannot perform.
        """
        for candidate in switch_candidates(self.game_dir, version_id, SWITCH_LOADER):
            if not candidate.loader:
                return candidate
        return None

    def change_loader(self, key: str | None = None) -> None:
        """Expand the build list of ``key`` (default: the loader in use, else Fabric).

        The list is in the row, not in a dialog and not on another page: it is the same row the
        user just looked at, and the summary above it keeps showing the current core.
        """
        if self._switch_busy or not self._modify_ready or self.resolved is None:
            return
        identity = profile_identity(self.game_dir, self.resolved.version_id)
        target = key or identity.loader_id or MODIFY_LOADERS[0]
        if target not in self.modify_rows:
            return
        self._show_modify_overview()
        self.expand_loader_row(target)

    # ---------- 修改: loader row expansion ----------

    def toggle_loader_row(self, key: str) -> None:
        """``›`` expands the compatible builds in place; ``⌃`` collapses the row again."""
        if key not in self.modify_rows or self._switch_busy or not self._modify_ready:
            return
        row = self.modify_rows[key]
        if row.is_expanded():
            self._collapse_loader_row(key)
            return
        self._collapse_loader_row()
        row.set_expanded(True)
        self._expanded_loader = key
        self._fill_loader_body(key)

    def expand_loader_row(self, key: str) -> None:
        """Open a row without toggling it shut (the programmatic form of ``›``)."""
        row = self.modify_rows.get(key)
        if row is None:
            return
        if row.is_expanded():
            self._fill_loader_body(key)
            return
        self.toggle_loader_row(key)

    def _collapse_loader_row(self, key: str | None = None) -> None:
        target = key or self._expanded_loader
        if target is None:
            return
        row = self.modify_rows.get(target)
        if row is not None and row.is_expanded():
            row.set_expanded(False)
            row.clear_body()
        if self._expanded_loader == target:
            self._expanded_loader = None

    def _fill_loader_body(self, key: str) -> None:
        """Paint the builds of one loader inside its row (cached answer, or a background probe)."""
        row = self.modify_rows.get(key)
        if row is None:
            return
        row.clear_body()
        minecraft = self._planned_minecraft()
        cached = self._loader_builds.get((key, minecraft))
        if cached is None:
            label = QLabel(tr("instances.detail.modify.loading_builds"))
            label.setObjectName("hint")
            label.setWordWrap(True)
            row.body_layout.addWidget(label)
            self._probe_loader_builds(key, minecraft)
            return
        builds, failure = cached
        items = self._loader_build_items(key, minecraft, builds)
        if not items:
            # Installed profiles are listed even when the source could not answer; only a row with
            # neither an installed profile nor a downloadable build has nothing to show.
            label = QLabel(
                tr("instances.detail.modify.builds_failed", failure)
                if failure
                else tr("instances.detail.modify.builds_none")
            )
            label.setObjectName("hint")
            label.setWordWrap(True)
            row.body_layout.addWidget(label)
            return
        for choice, title, stability, current, status in items:
            button = _LoaderBuildRow(
                choice, title=title, stability=stability, current=current, status=status
            )
            button.clicked.connect(partial(self._pick_loader_build, choice))
            row.body_layout.addWidget(button)

    def _on_loader_builds(self, key: str, minecraft: str, builds) -> None:
        if not widget_alive(self):
            return
        self._loader_builds[(key, minecraft)] = (list(builds or []), "")
        if self._expanded_loader == key and self._current_minecraft() == minecraft:
            self._fill_loader_body(key)

    def _on_loader_builds_failed(self, key: str, minecraft: str, message: str) -> None:
        if not widget_alive(self):
            return
        self._loader_builds[(key, minecraft)] = ([], str(message))
        if self._expanded_loader == key and self._current_minecraft() == minecraft:
            self._fill_loader_body(key)

    def _loader_build_items(self, key: str, minecraft: str, builds) -> list[tuple]:
        """(choice, title, stability, is_current, status) for one loader's expanded list.

        Installed profiles of this loader come first (choosing one only moves the pointer); the
        downloadable builds follow, and a build that is already installed is not offered twice.
        """
        version_id = self.resolved.version_id if self.resolved is not None else ""
        installed = [
            candidate
            for candidate in switch_candidates(self.game_dir, version_id, SWITCH_LOADER)
            if candidate.loader_id == key and candidate.minecraft == minecraft
        ]
        items: list[tuple] = []
        for candidate in installed:
            choice = replace(self._choice_for_identity(candidate), loader_id=key)
            is_current = self._plan_is_current(choice)
            items.append(
                (
                    choice,
                    self._loader_build(candidate.loader) or candidate.version_id,
                    "",
                    is_current,
                    tr(
                        "instances.detail.modify.build.current"
                        if is_current
                        else "instances.detail.modify.status.installed"
                    ),
                )
            )
        labels = {candidate.loader for candidate in installed}
        for build in builds:
            label = f"{display_loader_name(key)} {build.version}"
            if label in labels:
                continue
            choice = _SwitchChoice(
                version_id="",
                minecraft=minecraft,
                loader=label,
                loader_id=key,
                installed=False,
                meta=str(build.version),
                loader_version=build,
            )
            items.append(
                (
                    choice,
                    str(build.version),
                    tr(
                        "instances.detail.modify.build.stable"
                        if getattr(build, "stable", True)
                        else "instances.detail.modify.build.beta"
                    ),
                    False,
                    tr("instances.detail.modify.build.download"),
                )
            )
        return items

    def _pick_loader_build(self, choice: _SwitchChoice, _checked: bool = False) -> None:
        if self._switch_busy:
            return
        planned = self._planned_minecraft()
        if not choice.installed and planned:
            # A loader build is bound to its game version: staging it on the planned core (which may
            # be a different Minecraft version) is what makes one plan out of the two choices.
            choice = replace(choice, minecraft=planned)
        self._set_plan(choice)

    def remove_loader(self, key: str) -> None:
        """``✕``: stage a pointer move to the loader-free profile of the same game version."""
        if self._switch_busy or not self._modify_ready or self.resolved is None:
            return
        identity = profile_identity(self.game_dir, self.resolved.version_id)
        target = self._remove_target
        if target is None or identity.loader_id != key:
            return
        self._set_plan(replace(self._choice_for_identity(target), loader_id=""))

    # ---------- 修改: Fabric API (a jar in mods/, not a loader) ----------

    def _reset_fabric_api_state(self) -> None:
        """Forget the jar and the fetched list (a new instance, or no instance at all)."""
        self._fabric_api_generation += 1
        self._fabric_api_jar = None
        self._fabric_api_versions = []
        self._fabric_api_failure = ""
        self._fabric_api_loading = False
        self._fabric_api_busy = False
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is not None:
            row.setVisible(False)
        for separator in (
            self._fabric_api_separator_before,
            self._fabric_api_separator_after,
        ):
            if separator is not None:
                separator.setVisible(False)
        if hasattr(self, "modify_warning"):
            self.modify_warning.setVisible(False)

    def _fabric_api_relevant(self) -> bool:
        """Only a Fabric instance gets the row: Fabric API means nothing to Forge or vanilla."""
        return self._identity is not None and self._identity.loader_id == "fabric"

    def _fabric_api_jar_path(self) -> Path | None:
        if self.resolved is None:
            return None
        return fabric_api_jar(self.resolved.mods_dir)

    def _render_fabric_api_row(self) -> None:
        """Show the Fabric API row (and its warning) for the current, not the staged, loader.

        The row is about a jar that exists on disk right now. A staged plan that would switch this
        instance to Fabric has not created anything yet, so it must not make the row appear; after
        开始修改 the page re-reads the instance and the row follows. Nothing here calls
        ``_sync_modify_summary`` or ``_sync_modify_button``: this row is outside the plan.
        """
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is None:
            return
        relevant = self._fabric_api_relevant() and self.instance is not None
        row.setVisible(relevant)
        for separator in (
            self._fabric_api_separator_before,
            self._fabric_api_separator_after,
        ):
            if separator is not None:
                separator.setVisible(relevant)
        if not relevant:
            self._collapse_fabric_api_row()
            self._fabric_api_jar = None
            if hasattr(self, "modify_warning"):
                self.modify_warning.setVisible(False)
            return
        jar = self._fabric_api_jar_path()
        self._fabric_api_jar = jar
        if jar is not None:
            row.set_value(
                fabric_api_version(jar.name),
                tooltip=jar.name,
            )
            row.set_actions(remove=True)
            row.set_remove_name(
                tr("instances.detail.fabric_api.remove")
            )
        else:
            row.set_value(tr("instances.detail.modify.can_add"), muted=True)
            row.set_actions(change=True)
        self.modify_warning.setVisible(jar is None)
        if self._fabric_api_busy:
            row.set_busy(True)

    def toggle_fabric_api_row(self) -> None:
        """``›`` opens the Modrinth builds under the row, exactly like a loader's build list."""
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is None or not self._modify_ready or self._switch_busy or self._fabric_api_busy:
            return
        if not self._fabric_api_relevant():
            return
        if row.is_expanded():
            self._collapse_fabric_api_row()
            return
        self._collapse_loader_row()
        self._collapse_fabric_api_row()
        row.set_expanded(True)
        self._probe_fabric_api_versions()

    def _collapse_fabric_api_row(self) -> None:
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is not None and row.is_expanded():
            row.set_expanded(False)
            row.clear_body()

    def _on_fabric_api_versions(self, generation: int, versions) -> None:
        if not widget_alive(self) or generation != self._fabric_api_generation:
            return
        self._fabric_api_loading = False
        self._fabric_api_versions = list(versions or [])
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is not None and row.is_expanded():
            self._fill_fabric_api_body()

    def _on_fabric_api_failed(self, generation: int, message: str) -> None:
        if not widget_alive(self) or generation != self._fabric_api_generation:
            return
        self._fabric_api_loading = False
        self._fabric_api_failure = str(message)
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is not None and row.is_expanded():
            self._fill_fabric_api_body()

    def _fill_fabric_api_body(self) -> None:
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is None:
            return
        row.clear_body()
        if self._fabric_api_busy:
            label = QLabel(tr("instances.detail.fabric_api.downloading"))
            label.setObjectName("hint")
            label.setWordWrap(True)
            row.body_layout.addWidget(label)
            return
        if self._fabric_api_loading:
            label = QLabel(tr("instances.detail.fabric_api.loading"))
            label.setObjectName("hint")
            label.setWordWrap(True)
            row.body_layout.addWidget(label)
            return
        if self._fabric_api_failure:
            label = QLabel(
                tr("instances.detail.fabric_api.failed", self._fabric_api_failure)
            )
            label.setObjectName("hint")
            label.setWordWrap(True)
            row.body_layout.addWidget(label)
            retry = QPushButton(tr("instances.detail.fabric_api.retry"))
            retry.setObjectName("secondaryButton")
            retry.setAccessibleName(retry.text())
            retry.clicked.connect(self._probe_fabric_api_versions)
            row.body_layout.addWidget(retry)
            return
        if not self._fabric_api_versions:
            label = QLabel(
                tr(
                    "instances.detail.fabric_api.none",
                    self._current_minecraft() or "?",
                )
            )
            label.setObjectName("hint")
            label.setWordWrap(True)
            row.body_layout.addWidget(label)
            return
        caption = QLabel(tr("instances.detail.fabric_api.versions"))
        caption.setObjectName("hint")
        row.body_layout.addWidget(caption)
        for version in self._fabric_api_versions:
            date = str(getattr(version, "date_published", "") or "")[:10]
            choice = _SwitchChoice(
                version_id="",
                minecraft=self._current_minecraft(),
                loader="Fabric API",
                loader_id="fabric",
                installed=False,
                meta=str(getattr(version, "version_number", "") or ""),
            )
            item = _LoaderBuildRow(
                choice,
                title=str(getattr(version, "version_number", "") or "?"),
                stability="",
                current=False,
                status=date,
            )
            item.clicked.connect(
                partial(self._install_fabric_api_version, version)
            )
            row.body_layout.addWidget(item)

    def _on_fabric_api_installed(self, version, _info) -> None:
        if not widget_alive(self):
            return
        self._fabric_api_busy = False
        self._collapse_fabric_api_row()
        self._render_fabric_api_row()
        set_app_status(
            self,
            tr(
                "instances.detail.fabric_api.downloaded",
                str(getattr(version, "version_number", "") or ""),
            ),
        )

    def _on_fabric_api_install_failed(self, message: str) -> None:
        if not widget_alive(self):
            return
        self._fabric_api_busy = False
        self._fabric_api_failure = str(message)
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is not None:
            row.set_busy(False)
        self._fill_fabric_api_body()
        set_app_status(
            self, tr("instances.detail.fabric_api.failed", str(message)), "error"
        )

    def remove_fabric_api(self) -> None:
        """``✕``: delete the jar immediately. Destructive, so the safe button is the default."""
        if self._fabric_api_busy or not self._modify_ready or self.resolved is None:
            return
        jar = self._fabric_api_jar or self._fabric_api_jar_path()
        if jar is None:
            self._render_fabric_api_row()
            return
        outcome = inwindow_dialog.confirm(
            self,
            tr("instances.detail.fabric_api.remove.title"),
            tr("instances.detail.fabric_api.remove.body", jar.name),
            accept_text=tr("instances.detail.fabric_api.remove"),
            reject_text=tr("dialog.cancel"),
            default=inwindow_dialog.Outcome.REJECTED,
            severity="critical",
        )
        if outcome is not inwindow_dialog.Outcome.ACCEPTED:
            return
        try:
            jar.unlink()
        except OSError as exc:
            set_app_status(
                self,
                tr("instances.detail.fabric_api.delete_failed", str(exc)),
                "error",
            )
            self._render_fabric_api_row()
            return
        self._collapse_fabric_api_row()
        self._render_fabric_api_row()
        set_app_status(self, tr("instances.detail.fabric_api.deleted"))

    # ---------- 修改: the Minecraft version picker ----------

    def _show_modify_overview(self) -> None:
        self._collapse_loader_row()
        self.modify_stack.setCurrentIndex(0)

    def _clear_picker_body(self) -> None:
        while self.picker_body_layout.count():
            item = self.picker_body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _set_picker_status(self, text: str) -> None:
        self.picker_status.setText(text)
        self.picker_status.setVisible(bool(text))

    def _on_catalog_ready(self, generation: int, versions) -> None:
        if not widget_alive(self) or generation != self._picker_generation:
            return
        if self._picker_kind != MODIFY_MC or self.modify_stack.currentIndex() != 1:
            return
        self._set_picker_status("")
        self._fill_version_picker(list(versions or []))

    def _on_catalog_failed(self, generation: int, message: str) -> None:
        if not widget_alive(self) or generation != self._picker_generation:
            return
        self._set_picker_status(
            tr("instances.detail.modify.loading_failed", str(message))
        )

    def _fill_version_picker(self, versions: list) -> None:
        """Latest cards plus the versions page's four folds, with the installed state per row."""
        self._picker_versions = list(versions)
        self._picker_choices = {}
        self._clear_picker_body()
        layout = self.picker_body_layout
        latest: dict = {}
        for version in versions:
            kind = str(getattr(version, "type", "") or "")
            if kind in ("release", "snapshot") and kind not in latest:
                latest[kind] = version
        if latest:
            caption = QLabel(tr("instances.detail.modify.latest"))
            caption.setObjectName("hint")
            layout.addWidget(caption)
            holder = QWidget()
            holder_layout = QHBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.setSpacing(8)
            for kind in ("release", "snapshot"):
                version = latest.get(kind)
                if version is None:
                    continue
                card = VersionLatestCard(
                    kind,
                    tr(f"versions.latest.{kind}"),
                    on_click=partial(
                        self._pick_catalog_version, str(getattr(version, "id", ""))
                    ),
                )
                card.set_version(
                    str(getattr(version, "id", "")),
                    kind,
                    version_human_datetime(
                        str(getattr(version, "release_time", "") or "")
                    ),
                    _version_block_pixmap(
                        str(getattr(version, "id", "")),
                        str(getattr(version, "type", "") or kind),
                        installed=version_json_path(
                            instance_dir(self.game_dir, str(getattr(version, "id", "")))
                        )
                        is not None,
                        game_dir=self.game_dir,
                    ),
                )
                holder_layout.addWidget(card, 1)
            layout.addWidget(holder)
        buckets: dict[str, list] = {key: [] for key in VERSION_GROUP_ORDER}
        for version in versions:
            buckets[version_group_of(version)].append(version)
        for key in VERSION_GROUP_ORDER:
            entries = buckets[key]
            expanded = bool(self._picker_group_state.get(key, False))
            header = VersionGroupHeader(
                key,
                tr(VERSION_GROUP_TITLE_KEYS[key]),
                len(entries),
                expanded,
                on_toggle=self._toggle_picker_group,
            )
            layout.addWidget(header)
            if not expanded or not entries:
                continue
            limit = self._picker_limits.get(key, PICKER_BATCH)
            for version in entries[:limit]:
                choice = self._choice_for_catalog(version)
                self._picker_choices[choice.version_id] = choice
                row = _VersionChoiceRow(choice)
                row.set_block_icon(
                    _version_block_pixmap(
                        choice.version_id,
                        str(getattr(version, "type", "") or "release"),
                        installed=choice.installed,
                        game_dir=self.game_dir,
                    )
                )
                row.clicked.connect(partial(self._pick_choice, choice))
                layout.addWidget(row)
            if len(entries) > limit:
                more = QPushButton(tr("versions.group.more", len(entries) - limit))
                more.setObjectName("secondaryButton")
                more.setAccessibleName(more.text())
                more.clicked.connect(partial(self._load_more_picker, key))
                layout.addWidget(more)
        layout.addStretch(1)

    def _toggle_picker_group(self, key: str) -> None:
        self._picker_group_state[key] = not self._picker_group_state.get(key, False)
        self._picker_limits.pop(key, None)
        self._fill_version_picker(self._picker_versions)

    def _load_more_picker(self, key: str) -> None:
        self._picker_limits[key] = self._picker_limits.get(key, PICKER_BATCH) + PICKER_BATCH
        self._fill_version_picker(self._picker_versions)

    def _choice_for_catalog(self, version) -> _SwitchChoice:
        """One manifest entry as a choice: installed profiles point, everything else downloads."""
        version_id = str(getattr(version, "id", "") or "")
        if version_json_path(instance_dir(self.game_dir, version_id)) is not None:
            identity = profile_identity(self.game_dir, version_id)
            return _SwitchChoice(
                version_id=version_id,
                minecraft=identity.minecraft or version_id,
                loader=identity.loader,
                loader_id=identity.loader_id,
                installed=True,
                meta=version_id,
            )
        category = version_category(
            version_id, str(getattr(version, "type", "release") or "release")
        )
        type_label = tr(_VERSION_TYPE_LABELS.get(category, "versions.type.release"))
        released = str(getattr(version, "release_time", "") or "")[:10]
        return _SwitchChoice(
            version_id=version_id,
            minecraft=version_id,
            installed=False,
            meta=" · ".join(part for part in (type_label, released) if part),
        )

    def _pick_catalog_version(self, version_id: str, _checked: bool = False) -> None:
        version = next(
            (
                item
                for item in self._picker_versions
                if str(getattr(item, "id", "")) == version_id
            ),
            None,
        )
        if version is None:
            return
        self._pick_choice(self._choice_for_catalog(version))

    def _pick_choice(self, choice: _SwitchChoice, _checked: bool = False) -> None:
        if self._switch_busy:
            return
        self._set_plan(choice)

    def _identity_text(self, version_id: str) -> str:
        """``1.21.11 · Fabric 0.19.3`` for one profile id (the sentence the dialogs read)."""
        identity = profile_identity(self.game_dir, version_id)
        loader = identity.loader or tr("instances.detail.modify.vanilla")
        return f"{identity.minecraft} · {loader}"

    @staticmethod
    def _choice_for_identity(identity) -> _SwitchChoice:
        """An installed profile as a chooser row: the pointer move is the whole operation."""
        return _SwitchChoice(
            version_id=identity.version_id,
            minecraft=identity.minecraft,
            loader=identity.loader,
            loader_id=identity.loader_id,
            installed=True,
            meta=identity.version_id,
        )
