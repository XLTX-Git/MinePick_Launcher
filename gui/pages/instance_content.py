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

"""Card widgets and layouts for the instance content and media tabs."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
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
    i18n,
    paint_utils,
    theme,
)
from gui.pages.instance_files import (
    pack_icon_bytes,
)
from gui.pages.screenshots_page import ScreenshotsPage
from gui.pages.servers_page import ServersPage
from gui.widgets import (
    ElidedLabel,
    EmptyState,
    add_search_icon,
    apply_no_focus_outline,
    style_form,
)
from launcher.schematic import SchematicFile

tr = i18n.tr


#: One icon slot per resource/shader row: the pack's own pack.png when it has one, otherwise the
#: bundled Lucide "package" cube. Both are drawn into the same 32px square, so a row without artwork
#: never shifts its name left.
CONTENT_ICON_SIZE = 32

#: The four content lists are two-line cards, not tables: a 64px card holds one 32px icon, a title
#: line and a detail line, with an 8px gap between two cards (the list slot is therefore 72px). The
#: numbers are the design's, not derived from a font: a translated title may elide, the row height
#: stays put, which is what keeps the list from re-flowing between languages.
CONTENT_ROW_HEIGHT = 64
CONTENT_ROW_SLOT = CONTENT_ROW_HEIGHT + 8
CONTENT_ROW_RADIUS = 8
CONTENT_ROW_PADDING = 12
CONTENT_ROW_GAP = 12
CONTENT_BADGE_HEIGHT = 20
CONTENT_TAG_HEIGHT = 18
#: The mods list's enable switch: 20px, vertically centred, at the right edge of the card.
CONTENT_CHECK_SIZE = 20
#: The list a two-line card lives in never scrolls sideways; the text elides instead.
CARD_TEXT_FONT = 14
CARD_DETAIL_FONT = 12
CARD_TAG_FONT = 11
CARD_BADGE_FONT = 11


def _scaled_icon_pixmap(image: QImage) -> QPixmap:
    """Centre one pack.png in an exact :data:`CONTENT_ICON_SIZE` square, DPR-aware."""
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    ratio = max(1.0, float(screen.devicePixelRatio()) if screen is not None else 1.0)
    box = max(1, round(CONTENT_ICON_SIZE * ratio))
    scaled = image.scaled(
        box,
        box,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    # The scaled raster is in device pixels; tagging it with the ratio makes drawImage place it at its
    # logical size (a 32px slot), which keeps the icon sharp instead of upscaling it again.
    scaled.setDevicePixelRatio(ratio)
    pixmap = QPixmap(box, box)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(ratio)
    painter = QPainter(pixmap)
    painter.drawImage(
        QPointF(
            (box - scaled.width()) / (2.0 * ratio),
            (box - scaled.height()) / (2.0 * ratio),
        ),
        scaled,
    )
    painter.end()
    return pixmap


def content_icon(path: Path) -> QIcon:
    """The row icon for one resource or shader pack: its own pack.png, else a neutral cube.

    Reading is local (:func:`gui.pages.instance_files.pack_icon_bytes`): one zip entry or the folder's
    sibling ``pack.png``, never the network. A missing, corrupt or non-image pack.png falls back to
    :func:`gui.paint_utils.wire_cube_pixmap` - a thin FG_HINT outline, deliberately not a letter tile
    and not the accent colour, because it is a "no artwork" placeholder, not a status.
    """
    data = pack_icon_bytes(path)
    if data:
        image = QImage.fromData(data)
        if not image.isNull():
            return QIcon(_scaled_icon_pixmap(image))
    return QIcon(paint_utils.wire_cube_pixmap(CONTENT_ICON_SIZE))


def pixmap_from_image_bytes(data: bytes | None) -> QPixmap | None:
    """Decode stored/online image bytes into the 32px row slot, or None when they are not an image.

    This is also the corruption guard of the icon cache: bytes that Qt refuses to decode are treated
    exactly like "no icon" by the caller, which then asks for a fresh download instead of painting a
    blank square.
    """
    if not data:
        return None
    image = QImage.fromData(data)
    if image.isNull():
        return None
    return _scaled_icon_pixmap(image)


def _elided(metrics: QFontMetrics, text: str, width: float) -> str:
    """Elide on the right; a non-positive width yields an empty string instead of a Qt warning."""
    return metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, int(width)))


class _ContentRow(QWidget):
    """One two-line card in a content list: 32px icon, title line, detail line, right-aligned marks.

    Painted rather than composed of labels for the reason the resource rows on the mods page are: a
    list of a hundred files must elide its text on one line (a QLabel either wraps or reports a width
    wider than it paints, which the overflow audit flags), and one widget per row keeps a theme swap
    cheap. The row itself takes no focus - the list is the single keyboard stop and the arrow keys
    move its current row - so a page with sixty mods does not add sixty Tab stops.

    The first line is the display name plus the local identity (mod id, installed version); the
    second is the online identity (tag pills and the summary) or the state that replaced it ("not
    recognized", "online recognition is off"). The right edge carries the "updatable" marker, and the
    resource list's enabled state; the mods list additionally owns a checkbox that renames the jar,
    exactly like the checkable column it replaces.
    """

    def __init__(
        self,
        title: str,
        *,
        key: str = "",
        meta: str = "",
        detail: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.title = title
        self.meta = meta
        self.detail = detail
        self.tags: tuple[str, ...] = ()
        self.description = ""
        self.badge = ""
        self.status = ""
        self.kind = ""
        self.installed_version = ""
        self.icon_url = ""
        #: The untouched on-disk name when the title had Minecraft formatting codes stripped; the
        #: tooltip carries it so the file a delete acts on stays readable.
        self.raw_name = ""
        #: True when the picture came from the file on disk (a jar's own logo, a pack.png, a world's
        #: screenshot): that artwork then wins over anything the online lookup could offer.
        self.artwork_is_local = False
        self.check: QCheckBox | None = None
        self._icon: QPixmap | None = None
        self._selected = False
        self._hover = False
        self._select_handler = None
        self._check_handler = None
        #: The list item this row is installed on (set by _ContentList.add_row), so a late online
        #: answer can also refresh the text a screen reader reads from the item.
        self.item: QListWidgetItem | None = None
        self.setFixedHeight(CONTENT_ROW_SLOT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self._sync_accessible_text()

    # ---------- data ----------

    def _sync_accessible_text(self) -> None:
        parts = [self.title]
        if self.meta:
            parts.append(self.meta)
        if self.detail:
            parts.append(self.detail)
        text = " · ".join(part for part in parts if part)
        self.setAccessibleName(text)
        tooltip = text
        if self.raw_name and self.raw_name != self.title:
            tooltip += "\n" + self.raw_name
        self.setToolTip(tooltip)
        if self.item is not None:
            try:
                # The item paints nothing (the widget paints the card), so its visible text stays
                # empty; the accessible text is what a screen reader reads from the item.
                self.item.setData(Qt.ItemDataRole.AccessibleTextRole, self.accessible_text())
            except RuntimeError:  # the item is already gone with its list
                self.item = None

    def accessible_text(self) -> str:
        """What a list item (and a screen reader reading the item) says about this row."""
        lines = [self.title]
        if self.meta:
            lines.append(self.meta)
        if self.tags:
            lines.append(" ".join(self.tags))
        if self.description:
            lines.append(self.description)
        elif self.detail:
            lines.append(self.detail)
        return "\n".join(line for line in lines if line)

    def apply(
        self,
        *,
        title: str | None = None,
        meta: str | None = None,
        detail: str | None = None,
        tags: tuple[str, ...] | None = None,
        description: str | None = None,
        badge: str | None = None,
        status: str | None = None,
    ) -> None:
        """Replace only the fields the caller names, then repaint once."""
        changed = False
        for name, value in (
            ("title", title),
            ("meta", meta),
            ("detail", detail),
            ("description", description),
            ("badge", badge),
            ("status", status),
        ):
            if value is not None and getattr(self, name) != value:
                setattr(self, name, value)
                changed = True
        if tags is not None and self.tags != tags:
            self.tags = tags
            changed = True
        if changed:
            self._sync_accessible_text()
            self.update()

    def set_icon_pixmap(self, pixmap: QPixmap | None, *, local: bool = False) -> None:
        self._icon = pixmap
        if local and pixmap is not None:
            self.artwork_is_local = True
        self.update()

    def icon_pixmap(self) -> QPixmap | None:
        """The artwork currently drawn (the online/local picture), or None for the neutral cube."""
        return self._icon

    def painted_icon_pixmap(self) -> QPixmap:
        """What the row actually draws in its 32px slot: the artwork, else the neutral wire cube."""
        return self._icon or paint_utils.wire_cube_pixmap(CONTENT_ICON_SIZE)

    def set_select_handler(self, handler) -> None:
        self._select_handler = handler

    def add_checkbox(self, checked: bool, handler) -> QCheckBox:
        """Give the row its own enable switch (the mods list); the list stays the focus stop."""
        self.check = QCheckBox(self)
        self.check.setObjectName("contentRowCheck")
        self.check.setFixedSize(CONTENT_CHECK_SIZE, CONTENT_CHECK_SIZE)
        self.check.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.check.setChecked(bool(checked))
        self.check.setToolTip(self.title)
        self._check_handler = handler
        self.check.toggled.connect(self._on_check_toggled)
        self._place_checkbox()
        return self.check

    def _on_check_toggled(self, checked: bool) -> None:
        if self._check_handler is not None:
            self._check_handler(checked)

    def _place_checkbox(self) -> None:
        if self.check is None:
            return
        self.check.move(
            max(0, self.width() - CONTENT_ROW_PADDING - CONTENT_CHECK_SIZE),
            (CONTENT_ROW_HEIGHT - CONTENT_CHECK_SIZE) // 2,
        )

    def set_selected(self, selected: bool) -> None:
        if self._selected != selected:
            self._selected = selected
            self.update()

    def is_selected(self) -> bool:
        return self._selected

    # ---------- interaction ----------

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._select_handler is not None:
            self._select_handler(self)
            event.accept()
            return
        super().mousePressEvent(event)

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_checkbox()

    # ---------- painting ----------

    def _tokens(self) -> dict[str, str]:
        return theme.current_tokens() or theme.theme_palette("light")

    @staticmethod
    def _pill_width(metrics: QFontMetrics, text: str) -> int:
        return metrics.horizontalAdvance(text) + 16

    def _paint_pill(
        self,
        painter: QPainter,
        rect: QRectF,
        text: str,
        background: QColor,
        foreground: QColor,
        font: QFont,
    ) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
        painter.setFont(font)
        painter.setPen(foreground)
        metrics = QFontMetrics(font)
        painter.drawText(
            rect,
            int(Qt.AlignmentFlag.AlignCenter),
            _elided(metrics, text, rect.width() - 10),
        )

    def paintEvent(self, event) -> None:
        tokens = self._tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        card = QRectF(0.5, 0.5, max(1.0, self.width() - 1.0), CONTENT_ROW_HEIGHT - 1.0)
        background = QColor(tokens.get("BG_LIST", "#ffffff"))
        border = QColor(tokens.get("BORDER_LIST", "#c9d2dc"))
        if self._selected:
            border = QColor(tokens.get("ACCENT", "#35a06a"))
            background = QColor(tokens.get("ACCENT_TINT", background.name()))
        elif self._hover:
            background = QColor(tokens.get("ACCENT_TINT", background.name()))
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(background)
        painter.drawRoundedRect(card, CONTENT_ROW_RADIUS, CONTENT_ROW_RADIUS)

        icon_rect = QRectF(
            CONTENT_ROW_PADDING,
            (CONTENT_ROW_HEIGHT - CONTENT_ICON_SIZE) / 2.0,
            CONTENT_ICON_SIZE,
            CONTENT_ICON_SIZE,
        )
        clip = QPainterPath()
        clip.addRoundedRect(icon_rect, 6, 6)
        painter.save()
        painter.setClipPath(clip)
        painter.drawPixmap(
            icon_rect.toRect(),
            self._icon or paint_utils.wire_cube_pixmap(CONTENT_ICON_SIZE),
        )
        painter.restore()

        text_left = CONTENT_ROW_PADDING + CONTENT_ICON_SIZE + CONTENT_ROW_GAP
        right = float(self.width() - CONTENT_ROW_PADDING)
        if self.check is not None:
            right = self.check.x() - CONTENT_ROW_GAP

        text_color = QColor(tokens.get("FG_TEXT", "#1f2a36"))
        hint_color = QColor(tokens.get("FG_HINT", "#4f6070"))
        section = QColor(tokens.get("BG_SECTION", "#f1f3f6"))

        badge_metrics = QFontMetrics(self._font(CARD_BADGE_FONT))
        badge_font = self._font(CARD_BADGE_FONT)
        update_background = QColor(tokens.get("ACCENT_BUTTON", "#35a06a"))
        update_foreground = QColor(tokens.get("FG_SELECTED", "#ffffff"))
        for text, background, foreground in (
            (self.badge, update_background, update_foreground),
            (self.status, section, hint_color),
        ):
            if not text:
                continue
            width = self._pill_width(badge_metrics, text)
            if right - width < text_left:
                continue
            rect = QRectF(right - width, (CONTENT_ROW_HEIGHT - CONTENT_BADGE_HEIGHT) / 2.0, width,
                          CONTENT_BADGE_HEIGHT)
            self._paint_pill(painter, rect, text, background, foreground, badge_font)
            right -= width + 6

        width = right - text_left
        if width <= 4:
            painter.end()
            return

        title_font = self._font(CARD_TEXT_FONT, bold=True)
        title_metrics = QFontMetrics(title_font)
        meta_font = self._font(CARD_DETAIL_FONT)
        meta_metrics = QFontMetrics(meta_font)
        meta = self.meta
        meta_width = min(
            float(meta_metrics.horizontalAdvance(meta)) if meta else 0.0,
            max(0.0, width * 0.55),
        )
        title_room = max(0.0, width - (meta_width + 8 if meta else 0.0))
        painter.setFont(title_font)
        painter.setPen(text_color)
        title = _elided(title_metrics, self.title, title_room)
        painter.drawText(
            QRectF(text_left, 8, title_room, 20),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            title,
        )
        if meta and title_room < width:
            title_width = title_metrics.horizontalAdvance(title)
            meta_room = max(0.0, width - title_width - 8)
            painter.setFont(meta_font)
            painter.setPen(hint_color)
            painter.drawText(
                QRectF(text_left + title_width + 8, 10, meta_room, 18),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                _elided(meta_metrics, meta, meta_room),
            )

        cursor = float(text_left)
        tag_font = self._font(CARD_TAG_FONT)
        tag_metrics = QFontMetrics(tag_font)
        for tag in self.tags[:2]:
            tag_width = self._pill_width(tag_metrics, tag)
            if cursor + tag_width > right:
                break
            rect = QRectF(cursor, 36, tag_width, CONTENT_TAG_HEIGHT)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(section)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setFont(tag_font)
            painter.setPen(hint_color)
            painter.drawText(
                rect,
                int(Qt.AlignmentFlag.AlignCenter),
                _elided(tag_metrics, tag, tag_width - 10),
            )
            cursor += tag_width + 6

        detail = self.description or self.detail
        if self.tags and detail:
            cursor += 2
        if detail and cursor < right:
            detail_metrics = QFontMetrics(meta_font)
            painter.setFont(meta_font)
            painter.setPen(hint_color)
            painter.drawText(
                QRectF(cursor, 36, right - cursor, 18),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                _elided(detail_metrics, detail, right - cursor),
            )
        painter.end()

    @staticmethod
    def _font(pixel_size: int, *, bold: bool = False) -> QFont:
        font = QFont()
        font.setPixelSize(pixel_size)
        if bold:
            font.setWeight(QFont.Weight.DemiBold)
        return font


class _ContentList(QListWidget):
    """The scrollable card list behind all four content pages.

    ``objectName("resourceList")`` reuses the stylesheet the mods page already defines for a card
    list: a transparent, borderless viewport whose cards paint themselves, plus a focus ring on the
    view. ``setItemWidget`` gives every row its own card; the list remains the single focus stop, so
    Up/Down move the selection and Space (in the mods list) toggles the current mod.

    A list that is laid out before its final width hands older item widgets a stale width; the
    viewport width is therefore re-applied on every resize. The empty-state label is an overlay over
    the viewport, so "this list is empty" is centred where the rows would be.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("resourceList")
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        apply_no_focus_outline(self)
        self._rows: list[_ContentRow] = []
        self._empty_overlay: QLabel | None = None
        self._space_handler = None
        self.jar_drop_handler = None
        self.setAcceptDrops(True)
        self.currentRowChanged.connect(self._sync_selection)

    # ---------- rows ----------

    def rows(self) -> list[_ContentRow]:
        return list(self._rows)

    def add_row(self, row: _ContentRow) -> None:
        index = len(self._rows)
        self._rows.append(row)
        item = QListWidgetItem("")
        item.setData(Qt.ItemDataRole.AccessibleTextRole, row.accessible_text())
        item.setData(Qt.ItemDataRole.UserRole, row.key)
        item.setSizeHint(QSize(0, CONTENT_ROW_SLOT))
        self.addItem(item)
        self.setItemWidget(item, row)
        row.item = item
        row.set_select_handler(lambda _row, index=index: self.setCurrentRow(index))

    def clear_rows(self) -> None:
        # Drop the Python references before clear(): clear() destroys the item widgets, and a
        # currentRowChanged(-1) handler must not walk a list of already-deleted widgets.
        self._rows = []
        self.blockSignals(True)
        try:
            self.clear()
        finally:
            self.blockSignals(False)

    def set_space_handler(self, handler) -> None:
        self._space_handler = handler

    def set_jars_dropped_handler(self, handler) -> None:
        self.jar_drop_handler = handler

    def _sync_selection(self, current: int) -> None:
        for index, row in enumerate(self._rows):
            row.set_selected(index == current)

    # ---------- keyboard / drag and drop ----------

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Space,) and self._space_handler is not None and self.count():
            self._space_handler()
            event.accept()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _jar_urls(event) -> bool:
        data = event.mimeData()
        if not data.hasUrls():
            return False
        return any(
            url.isLocalFile() and url.toLocalFile().lower().endswith(".jar")
            for url in data.urls()
        )

    def dragEnterEvent(self, event) -> None:
        if self.jar_drop_handler is not None and self._jar_urls(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self.jar_drop_handler is not None and self._jar_urls(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        jars = [
            Path(url.toLocalFile())
            for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".jar")
        ]
        if jars and self.jar_drop_handler is not None:
            self.jar_drop_handler(jars)
            event.acceptProposedAction()
        else:
            event.ignore()

    # ---------- empty state / widths ----------

    def attach_empty_overlay(self, label: QLabel) -> None:
        self._empty_overlay = label
        label.setParent(self.viewport())
        label.setGeometry(self.viewport().rect())
        label.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.sync_item_widths()
        if self._empty_overlay is not None:
            self._empty_overlay.setGeometry(self.viewport().rect())

    def sync_item_widths(self) -> None:
        width = self.viewport().width()
        for index in range(self.count()):
            widget = self.itemWidget(self.item(index))
            if widget is not None and widget.width() != width:
                widget.resize(width, widget.height())


class _ContentTabs(QWidget):
    """The two tabs above a content list: ``全部 (N)`` and ``可更新 (M)``.

    Two checkable buttons in an exclusive group, the same ``categoryTab`` pill the versions page
    uses, so no stylesheet rule had to be added for them. ``M`` is always shown, including zero: the
    number is the answer to "is anything outdated?", and hiding the tab would hide the answer.
    """

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.all_button = QPushButton()
        self.update_button = QPushButton()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for button in (self.all_button, self.update_button):
            button.setObjectName("categoryTab")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(button)
        self.all_button.setChecked(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.all_button)
        row.addWidget(self.update_button)
        row.addStretch(1)
        self.all_button.toggled.connect(self._on_toggled)
        self.update_button.toggled.connect(self._on_toggled)
        self.set_counts(0, 0)

    def _on_toggled(self, checked: bool) -> None:
        if checked:
            self.changed.emit()

    def mode(self) -> str:
        return "updates" if self.update_button.isChecked() else "all"

    def set_mode(self, mode: str) -> None:
        button = self.update_button if mode == "updates" else self.all_button
        if not button.isChecked():
            button.setChecked(True)

    def set_counts(self, total: int, updates: int) -> None:
        self.all_button.setText(tr("instances.detail.tab.all", total))
        self.update_button.setText(tr("instances.detail.tab.updatable", updates))
        self.all_button.setAccessibleName(tr("instances.detail.tab.all", total))
        self.update_button.setAccessibleName(tr("instances.detail.tab.updatable", updates))


class ContentMixin:
    def _build_mods(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        banner, self.mods_banner_label = self._build_share_banner()
        self.mods_banner = banner
        layout.addWidget(banner)

        self.mods_tabs = _ContentTabs()
        self.mods_list = _ContentList()
        # WCAG 4.1.2: the list is a focus stop of its own and has no text; the name says what it is.
        self.mods_list.setAccessibleName(tr("a11y.instance_mods"))
        self.mods_list.set_jars_dropped_handler(self.install_dropped)
        self.mods_list.set_space_handler(self._toggle_current_mod)
        self.mods_empty = EmptyState(tr("instances.mods.search.none"))
        self.mods_list.attach_empty_overlay(self.mods_empty)
        # A compatibility alias: gui/pages/instances_page.py re-exports the old table under this name
        # for callers that predate the card list. New code reads mods_list.
        self.mods_table = self.mods_list
        self.mods_rows: list[_ContentRow] = []

        self.mods_search = QLineEdit()
        add_search_icon(self.mods_search)
        self.mods_search.setPlaceholderText(tr("instances.mods.search.placeholder"))
        self.mods_search.setAccessibleName(tr("instances.mods.search.placeholder"))  # WCAG 4.1.2
        self.mods_search.setClearButtonEnabled(True)
        self.mods_filter = QComboBox()
        self.mods_filter.addItem(tr("instances.mods.filter.all"), "all")
        self.mods_filter.addItem(tr("instances.mods.filter.enabled"), "enabled")
        self.mods_filter.addItem(tr("instances.mods.filter.disabled"), "disabled")
        # WCAG 4.1.2: it appears nowhere near a QFormLayout row, so nothing supplied a name for it.
        self.mods_filter.setAccessibleName(tr("a11y.mods_filter"))
        self.mods_refresh_button = QPushButton(tr("instances.mods.refresh"))
        self.mods_refresh_button.setObjectName("secondaryButton")
        self.mods_folder_button = QPushButton(tr("instances.mods.open_folder"))
        self.mods_folder_button.setObjectName("secondaryButton")
        self.mods_delete_button = QPushButton(tr("instances.mods.delete"))
        self.mods_delete_button.setObjectName("dangerButton")
        # Dragging jars onto the list is a pointer gesture with no keyboard equivalent, which fails
        # WCAG 2.5.1 and 2.5.7. This button is that equivalent: it opens a file picker and feeds the
        # very same install path the drop handler uses, so both routes behave identically.
        self.mods_install_button = QPushButton(tr("instances.mods.install"))
        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(6)
        tools.addWidget(self.mods_search, 1)
        tools.addWidget(self.mods_filter)
        tools.addWidget(self.mods_refresh_button)
        tools.addWidget(self.mods_folder_button)
        tools.addWidget(self.mods_delete_button)
        layout.addLayout(tools)
        # Its own row on purpose: inside the tools row this button raised the window's own minimum
        # width by up to 173px depending on the language (measured), because every fixed widget in a
        # row adds to that row's minimum. Alone in a row it costs height, which the layout can spare.
        install_row = QHBoxLayout()
        install_row.setContentsMargins(0, 0, 0, 0)
        install_row.addWidget(self.mods_install_button)
        install_row.addStretch(1)
        layout.addLayout(install_row)
        layout.addWidget(self.mods_tabs)
        layout.addWidget(self.mods_list, 1)

        # Debounce: refill only after 200ms of typing inactivity
        self._mods_search_timer = QTimer(self)
        self._mods_search_timer.setSingleShot(True)
        self._mods_search_timer.timeout.connect(self._refill_mods)
        self.mods_search.textChanged.connect(lambda _t: self._mods_search_timer.start(200))
        self.mods_filter.currentIndexChanged.connect(lambda _i: self._refill_mods())
        self.mods_tabs.changed.connect(self._refill_mods)
        self.mods_refresh_button.clicked.connect(self._reload_mods)
        self.mods_folder_button.clicked.connect(self.open_mods_folder)
        self.mods_delete_button.clicked.connect(self.delete_selected_mods)
        self.mods_install_button.clicked.connect(self.choose_mod_files)
        return page

    def _build_resourcepacks_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        banner, self.res_banner_label = self._build_share_banner()
        self.res_banner = banner
        layout.addWidget(banner)
        box = self._build_content_section(
            "resourcepacks",
            tr("instances.detail.nav.resourcepacks"),
            tr("instances.detail.resourcepacks.empty"),
            with_status=True,
        )
        layout.addWidget(box, 1)
        return page

    def _build_shaderpacks_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        banner, self.shader_banner_label = self._build_share_banner()
        self.shader_banner = banner
        layout.addWidget(banner)
        box = self._build_content_section(
            "shaderpacks",
            tr("instances.detail.nav.shaderpacks"),
            tr("instances.detail.shaderpacks.empty"),
        )
        layout.addWidget(box, 1)
        return page

    def _build_content_section(
        self, subdir: str, title: str, empty_text: str, *, with_status: bool = False
    ) -> QWidget:
        """One file list: title, 全部/可更新 tabs, open/delete, and the two-line card list.

        The icon is the pack's own ``pack.png`` when the file has one, the project's cached online
        icon when Modrinth recognized it, and the same 32px neutral cube otherwise. Resource packs
        carry the enabled state the game recorded, shown as a status mark on the row; shader packs do
        not have one in options.txt, so their rows carry no status instead of a fake "off".
        """
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        title_label = QLabel(title)
        title_label.setObjectName("title")
        tabs = _ContentTabs()
        list_widget = _ContentList()
        list_widget.setAccessibleName(title)
        empty = EmptyState(empty_text)
        list_widget.attach_empty_overlay(empty)
        self.content_lists[subdir] = list_widget
        self.content_rows[subdir] = []
        self.content_empty[subdir] = empty
        self.content_tabs[subdir] = tabs
        self._content_empty_text[subdir] = empty_text
        open_button = QPushButton(tr("instances.detail.open_folder"))
        open_button.setObjectName("secondaryButton")
        delete_button = QPushButton(tr("instances.mods.delete"))
        delete_button.setObjectName("dangerButton")
        open_button.clicked.connect(partial(self.open_content_folder, subdir))
        delete_button.clicked.connect(partial(self.delete_selected_content, subdir))
        tabs.changed.connect(partial(self._refill_content, subdir))
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        buttons.addWidget(open_button)
        buttons.addWidget(delete_button)
        buttons.addStretch(1)
        layout.addWidget(title_label)
        layout.addWidget(tabs)
        layout.addLayout(buttons)
        layout.addWidget(list_widget, 1)
        return box

    def _build_saves(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.saves_empty = EmptyState(tr("instances.detail.saves.empty"))
        self.saves_empty_text = tr("instances.detail.saves.empty")
        self.saves_list = _ContentList()
        self.saves_list.setAccessibleName(tr("a11y.instance_saves"))
        self.saves_list.attach_empty_overlay(self.saves_empty)
        # Compatibility alias for the same reason as mods_table (instances_page re-exports it).
        self.saves_table = self.saves_list
        self.saves_rows: list[_ContentRow] = []
        self.saves_refresh_button = QPushButton(tr("instances.mods.refresh"))
        self.saves_refresh_button.setObjectName("secondaryButton")
        self.saves_folder_button = QPushButton(tr("instances.detail.saves.open_folder"))
        self.saves_folder_button.setObjectName("secondaryButton")
        self.saves_backup_button = QPushButton(tr("instances.detail.saves.backup"))
        self.saves_backup_button.setObjectName("secondaryButton")
        self.saves_delete_button = QPushButton(tr("instances.mods.delete"))
        self.saves_delete_button.setObjectName("dangerButton")
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        for button in (
            self.saves_refresh_button,
            self.saves_folder_button,
            self.saves_backup_button,
            self.saves_delete_button,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addWidget(self.saves_list, 1)
        self.saves_refresh_button.clicked.connect(self.reload_saves)
        self.saves_folder_button.clicked.connect(self.open_saves_folder)
        self.saves_backup_button.clicked.connect(self.backup_selected_save)
        self.saves_delete_button.clicked.connect(self.delete_selected_saves)
        return page

    # ---------- 截图 / 服务器 (instance media sections) ----------
    #
    # Both used to be top-level pages and are embedded here unchanged (embedded=True): they own the
    # content edge to edge, like the mods and saves sections beside them. The scope is pushed by
    # _sync_instance_pages() on every reload; the pages read the instance's *effective* launch_dir,
    # so an isolated instance shows its own screenshots/servers.dat and a shared one shows the
    # global pair. Each page refreshes on show and, while it is the visible tab, when the instance
    # changes (set_instance checks isVisible()), so no extra lazy-load bookkeeping is needed here.

    def _build_screenshots(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.screenshots_page = ScreenshotsPage(embedded=True)
        layout.addWidget(self.screenshots_page, 1)
        return page

    def _build_servers(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.servers_page = ServersPage(embedded=True)
        layout.addWidget(self.servers_page, 1)
        return page

    def _sync_instance_pages(self) -> None:
        """Hand the shown instance (or none) to the two media sections.

        Nothing is scanned here unless the section is on screen: ``set_instance`` only refreshes a
        visible page, and the page's own ``showEvent`` covers the first visit. That is what keeps a
        detail page on 概览 from decoding a folder of screenshots or reading servers.dat.
        """
        if self.resolved is None:
            self.screenshots_page.clear_instance()
            self.servers_page.clear_instance()
            return
        name = self.instance.name if self.instance is not None else self.resolved.id
        self.screenshots_page.set_instance(
            self.resolved.id, name, self.resolved.launch_dir, self.resolved.game_dir
        )
        self.servers_page.set_instance(
            self.resolved.id, name, self.resolved.launch_dir, self.resolved.isolated
        )

    # ---------- 投影 / Litematica schematics ----------
    #
    # One self-contained block: the card, its background read, the row builder, the selection and the
    # folder button. It is a card of the 概览 page, so nothing else had to be re-ordered; the page's
    # life cycle reaches it through reload_schematics() and _clear_schematics() only.

    def _build_schematic_page(self) -> QWidget:
        """The 投影原理图 tab: the same card, on its own page instead of the bottom of 概览.

        PCL puts it in the sidebar beside 存档 / 截图 / 服务器, and it belongs there for the same
        reason those do: the files are instance data the user comes back to on purpose.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(self._build_schematic_card())
        layout.addStretch(1)
        return page

    def _build_schematic_card(self) -> QWidget:
        """The 投影 card: one row per ``.litematic`` file, the selected file's metadata, one button.

        Read-only on purpose: the files belong to the game and to Litematica, and this launcher does
        not render the build (no 3D view). The row's size line plus the metadata panel are the whole
        feature. The list is a ``_ContentList`` so a schematic row looks like every other file row on
        this page; it shows no block thumbnail, because the launcher does not read block data and a
        made-up picture would be worse than none.
        """
        card, card_layout = self._make_card()
        self.schematic_card = card
        card_layout.addWidget(self._card_heading("instances.detail.card.schematic"))

        # The empty state is a block rather than the list's centred overlay: it carries a second line
        # that says where the files belong, and an overlay would clip it against the card edge.
        self.schematic_empty = QWidget()
        empty_layout = QVBoxLayout(self.schematic_empty)
        empty_layout.setContentsMargins(0, 4, 0, 4)
        empty_layout.setSpacing(4)
        self.schematic_empty_title = EmptyState(
            tr("instances.detail.schematic.empty"), self.schematic_empty
        )
        # Shown here, unlike the list overlays elsewhere: this label is not an overlay, and a
        # parentless widget must never be made visible (it would be a top-level window for a frame).
        self.schematic_empty_title.setVisible(True)
        self.schematic_empty_hint = QLabel(tr("instances.detail.schematic.empty_hint"))
        self.schematic_empty_hint.setObjectName("hint")
        self.schematic_empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.schematic_empty_hint.setWordWrap(True)
        empty_layout.addWidget(self.schematic_empty_title)
        empty_layout.addWidget(self.schematic_empty_hint)
        card_layout.addWidget(self.schematic_empty)

        self.schematic_list = _ContentList()
        # WCAG 4.1.2: the list is a focus stop with no text of its own; the name says what it holds.
        self.schematic_list.setAccessibleName(tr("a11y.instance_schematics"))
        # The card sits in the overview's scroll area, so the list never scrolls by itself: a nested
        # scrollbar inside a scrolling page is one wheel event away from trapping the pointer.
        self.schematic_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.schematic_list.currentRowChanged.connect(self._on_schematic_selected)
        self.schematic_list.setVisible(False)
        self.schematic_rows: list[_ContentRow] = []
        self._schematics: list[SchematicFile] = []
        card_layout.addWidget(self.schematic_list)

        self.schematic_hint = QLabel(tr("instances.detail.schematic.select"))
        self.schematic_hint.setObjectName("hint")
        self.schematic_hint.setWordWrap(True)
        self.schematic_hint.setVisible(False)
        card_layout.addWidget(self.schematic_hint)

        self.schematic_meta = QWidget()
        meta_form = QFormLayout(self.schematic_meta)
        style_form(meta_form)
        self.schematic_values: dict[str, QLabel] = {}
        self.schematic_titles: dict[str, QLabel] = {}
        for key, label_key in (
            ("name", "instances.detail.schematic.meta.name"),
            ("author", "instances.detail.schematic.meta.author"),
            ("created", "instances.detail.schematic.meta.created"),
            ("description", "instances.detail.schematic.meta.description"),
        ):
            title = QLabel(tr(label_key))
            title.setObjectName("hint")
            if key == "description":
                # Prose wraps instead of eliding: it is the one field the user actually reads.
                value = QLabel("")
                value.setWordWrap(True)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            else:
                value = ElidedLabel("")
            self.schematic_values[key] = value
            self.schematic_titles[key] = title
            meta_form.addRow(title, value)
        self.schematic_meta.setVisible(False)
        card_layout.addWidget(self.schematic_meta)

        self.schematic_refresh_button = QPushButton(tr("instances.mods.refresh"))
        self.schematic_refresh_button.setObjectName("secondaryButton")
        self.schematic_folder_button = QPushButton(tr("instances.detail.schematic.open_folder"))
        self.schematic_folder_button.setObjectName("secondaryButton")
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        buttons.addWidget(self.schematic_refresh_button)
        buttons.addWidget(self.schematic_folder_button)
        buttons.addStretch(1)
        card_layout.addLayout(buttons)
        self.schematic_refresh_button.clicked.connect(self.reload_schematics)
        self.schematic_folder_button.clicked.connect(self.open_schematic_folder)
        return card
