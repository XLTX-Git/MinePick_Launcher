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

"""Instance detail page: a 200px, ten-entry sidebar next to the instance content.

The panel owns everything that acts on one instance (launching, mods, resource
packs, shaders, saves, screenshots, servers, settings, diagnosis). It never touches widgets from a
worker thread: every background job reports through @gui.workers.run_in_background with
bound-method callbacks, so a result that arrives after the page was torn down is
dropped by the owner guard instead of dereferencing a freed C++ object.

The tab mixins have no QObject base or constructor. InstanceDetail owns the Qt
signals, shared state and worker entry points. Imports here preserve the original
module's names for callers of the page and its widgets.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from gui import (
    block_icons,
    diagnosis_actions,
    i18n,
    inwindow_dialog,
    nav_icons,
    paint_utils,
    theme,
)
from gui.accessibility_launch import (
    prepare_launch_accessibility,
    trigger_source_for_click,
)
from gui.errors import show_fatal
from gui.image_retry import IconRetrier
from gui.pages.export_selection import ExportCategoryCheck, ExportFilePanel
from gui.pages.instance_content import (  # noqa: F401 - re-export existing detail page names
    CARD_BADGE_FONT,
    CARD_DETAIL_FONT,
    CARD_TAG_FONT,
    CARD_TEXT_FONT,
    CONTENT_BADGE_HEIGHT,
    CONTENT_CHECK_SIZE,
    CONTENT_ICON_SIZE,
    CONTENT_ROW_GAP,
    CONTENT_ROW_HEIGHT,
    CONTENT_ROW_PADDING,
    CONTENT_ROW_RADIUS,
    CONTENT_ROW_SLOT,
    CONTENT_TAG_HEIGHT,
    ContentMixin,
    _ContentList,
    _ContentRow,
    _ContentTabs,
    _elided,
    _scaled_icon_pixmap,
    content_icon,
    pixmap_from_image_bytes,
)
from gui.pages.instance_diagnosis import (  # noqa: F401 - re-export existing detail page names
    _LOG_TAIL_CHARS,
    DiagnosisMixin,
    _analyze_instance_data,
    _diagnosis_payload,
    _DiagnosisPayload,
    _DiagnosisTarget,
    log,
)
from gui.pages.instance_export import (  # noqa: F401 - re-export existing detail page names
    ExportMixin,
    _safe_export_filename,
    human_size,
)
from gui.pages.instance_files import (
    backup_save,
    display_file_name,
    format_day,
    mod_icon_bytes,
    pack_icon_bytes,
    read_enabled_resource_packs,
    scan_content_files,
    scan_saves,
)
from gui.pages.instance_modify import (  # noqa: F401 - re-export existing detail page names
    _VERSION_TYPE_LABELS,
    CHOICE_LIST_MAX_HEIGHT,
    CHOICE_PAGE,
    CHOICE_ROW_CHEVRON,
    CHOICE_ROW_HEIGHT,
    CHOICE_ROW_ICON,
    CHOICE_ROW_PADDING,
    CHOICE_ROW_RADIUS,
    FABRIC_API_PATTERN,
    LOADER_BUILD_ROW_HEIGHT,
    LOADER_TITLES,
    MODIFY_FABRIC_API,
    MODIFY_ICON_SIZE,
    MODIFY_LOADERS,
    MODIFY_MC,
    MODIFY_ROW_HEIGHT,
    MODIFY_ROW_NAME_WIDTH,
    MODIFY_ROW_ORDER,
    MODIFY_SUMMARY_ICON,
    PICKER_BATCH,
    ModifyMixin,
    _ComponentRow,
    _LoaderBuildRow,
    _pencil_pixmap,
    _reset_pixmap,
    _RowGlyphButton,
    _SwitchChoice,
    _SwitchConfirmDialog,
    _version_block_pixmap,
    _VersionChoiceRow,
    fabric_api_jar,
    fabric_api_version,
)
from gui.pages.instance_overview import (  # noqa: F401 - re-export existing detail page names
    DETAIL_ICON_BUTTON_SIZE,
    DETAIL_ICON_SIZE,
    ICON_PICKER_COLUMNS,
    ICON_PICKER_ICON,
    ICON_PICKER_TILE,
    OverviewMixin,
    _FeelChooserDialog,
    _IconChooserDialog,
    save_custom_icon,
)
from gui.pages.screenshots_page import ScreenshotsPage
from gui.pages.servers_page import ServersPage
from gui.pages.versions_install_flow import install_selection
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
from gui.tasks import CANCELLED, task_center_of
from gui.view_state import STATE_FILENAME
from gui.widgets import (
    PAGE_HEADER_GAP,
    ElidedLabel,
    EmptyState,
    NoWheelDoubleSpinBox,
    add_search_icon,
    apply_no_focus_outline,
    build_download_progress,
    disable_keeping_focus,
    set_app_status,
    style_form,
    style_page_layout,
    widget_alive,
)
from gui.workers import ProgressBridge, RateTracker, run_in_background
from launcher import config, paths
from launcher.accessibility import TriggerSource
from launcher.auth import AccountStore
from launcher.instances import (
    ISOLATION_FOLLOW,
    ISOLATION_OFF,
    ISOLATION_ON,
    SWITCH_LOADER,
    InstancesError,
    SwitchOutcome,
    core_profile_id,
    delete_instance,
    display_version_name,
    export_instance,
    get_instance,
    instance_dir,
    legacy_instances_dir,
    profile_identity,
    rename_instance,
    reset_instance_settings,
    resolve_instance,
    set_instance_icon,
    set_instance_settings,
    switch_candidates,
    switch_instance_version,
    update_instance,
    update_instance_note,
)
from launcher.launch import (
    find_new_crash_reports,
    prepare_launch,
    resolve_launch_account,
    run_process,
)
from launcher.meta import block_textures, fetch_manifest, version_category
from launcher.meta.version import version_json_path
from launcher.modpack import (
    CATEGORIES as EXPORT_CATEGORIES,
)
from launcher.modpack import (
    DEFAULT_CATEGORIES as DEFAULT_EXPORT_CATEGORIES,
)
from launcher.modpack import (
    FORMAT_CURSEFORGE,
    FORMAT_MODRINTH,
    export_modpack,
)
from launcher.mods import identity
from launcher.mods.loaders import display_loader_name, list_loader_versions
from launcher.mods.local import install_mod_file, scan_mods, set_mod_enabled
from launcher.mods.modrinth import (
    delete_installed_content,
    resolve_content_dir,
)
from launcher.mods.modrinth import (
    fetch_versions as fetch_modrinth_versions,
)
from launcher.mods.modrinth import (
    install_mod as install_modrinth_project,
)
from launcher.mods.modrinth import (
    pick_file as pick_modrinth_file,
)
from launcher.mods.zh_names import zh_name
from launcher.net import downloader, http_cache
from launcher.net.downloader import DownloadCancelled
from launcher.schematic import SchematicFile, scan_schematics, schematic_folder
from launcher.schematic.litematic import SUFFIX as SCHEMATIC_SUFFIX
from launcher.schematic.scan import schematic_dirs
from launcher.screenshots import SUPPORTED_SUFFIXES as SCREENSHOT_SUFFIXES
from launcher.servers import read_servers

# Keep the original public namespace, including previously imported widgets and helpers.
__all__ = [
    "CANCELLED", "CARD_BADGE_FONT", "CARD_DETAIL_FONT", "CARD_TAG_FONT", "CARD_TEXT_FONT",
    "CHOICE_LIST_MAX_HEIGHT", "CHOICE_PAGE", "CHOICE_ROW_CHEVRON", "CHOICE_ROW_HEIGHT",
    "CHOICE_ROW_ICON", "CHOICE_ROW_PADDING", "CHOICE_ROW_RADIUS", "CONTENT_BADGE_HEIGHT",
    "CONTENT_CHECK_SIZE", "CONTENT_ICON_SIZE", "CONTENT_ROW_GAP", "CONTENT_ROW_HEIGHT",
    "CONTENT_ROW_PADDING", "CONTENT_ROW_RADIUS", "CONTENT_ROW_SLOT", "CONTENT_TAG_HEIGHT",
    "DEFAULT_EXPORT_CATEGORIES", "DETAIL_ICON_BUTTON_SIZE", "DETAIL_ICON_SIZE", "EXPORT_CATEGORIES",
    "FABRIC_API_PATTERN", "FORMAT_CURSEFORGE", "FORMAT_MODRINTH", "ICON_PICKER_COLUMNS",
    "ICON_PICKER_ICON", "ICON_PICKER_TILE", "ISOLATION_FOLLOW", "ISOLATION_OFF", "ISOLATION_ON",
    "LOADER_BUILD_ROW_HEIGHT", "LOADER_TITLES", "MODIFY_FABRIC_API", "MODIFY_ICON_SIZE",
    "MODIFY_LOADERS", "MODIFY_MC", "MODIFY_ROW_HEIGHT", "MODIFY_ROW_NAME_WIDTH", "MODIFY_ROW_ORDER",
    "MODIFY_SUMMARY_ICON", "PAGE_HEADER_GAP", "PICKER_BATCH", "SCHEMATIC_SUFFIX",
    "SCREENSHOT_SUFFIXES", "SIDEBAR_ACCENT_BAR", "SIDEBAR_GROUP_HEIGHT", "SIDEBAR_ICON_GAP",
    "SIDEBAR_ICON_SIZE", "SIDEBAR_ITEM_HEIGHT", "SIDEBAR_PADDING_X", "SIDEBAR_WIDTH",
    "STATE_FILENAME", "SWITCH_LOADER", "TAB_DIAGNOSIS", "TAB_EXPORT", "TAB_MODIFY", "TAB_MODS",
    "TAB_OVERVIEW", "TAB_RESOURCEPACKS", "TAB_RESOURCES", "TAB_SAVES", "TAB_SCHEMATICS",
    "TAB_SCREENSHOTS", "TAB_SERVERS", "TAB_SETTINGS", "TAB_SHADERPACKS", "VERSION_GROUP_ORDER",
    "VERSION_GROUP_TITLE_KEYS", "AccountStore", "DownloadCancelled", "ElidedLabel", "EmptyState",
    "ExportCategoryCheck", "ExportFilePanel", "IconRetrier", "InstanceDetail", "InstanceDetailPage",
    "InstancesError", "NoWheelDoubleSpinBox", "Path", "ProgressBridge", "QAbstractButton",
    "QAbstractItemView", "QButtonGroup", "QCheckBox", "QColor", "QComboBox", "QDesktopServices",
    "QEvent", "QFileDialog", "QFont", "QFontMetrics", "QFormLayout", "QFrame", "QGridLayout",
    "QGuiApplication", "QHBoxLayout", "QIcon", "QImage", "QLabel", "QLineEdit", "QListWidget",
    "QListWidgetItem", "QPainter", "QPainterPath", "QPen", "QPixmap", "QPlainTextEdit", "QPointF",
    "QPolygonF", "QPushButton", "QRectF", "QScrollArea", "QSize", "QSizePolicy", "QStackedWidget",
    "QTimer", "QUrl", "QVBoxLayout", "QWidget", "Qt", "RateTracker", "SchematicFile",
    "ScreenshotsPage", "ServersPage", "Signal", "SwitchOutcome", "TriggerSource",
    "VersionGroupHeader", "VersionLatestCard", "add_search_icon", "annotations",
    "apply_no_focus_outline", "backup_save", "block_icons", "block_textures",
    "build_download_progress", "config", "content_icon", "core_profile_id", "dataclass",
    "delete_installed_content", "delete_instance", "diagnosis_actions", "disable_keeping_focus",
    "display_file_name", "display_loader_name", "display_version_name", "downloader",
    "export_instance", "export_modpack", "fabric_api_jar", "fabric_api_version", "fetch_catalog",
    "fetch_manifest", "fetch_modrinth_versions", "find_new_crash_reports", "format_day",
    "get_instance", "http_cache", "human_size", "i18n", "identity", "install_mod_file",
    "install_modrinth_project", "install_selection", "instance_dir", "inwindow_dialog",
    "legacy_instances_dir", "list_loader_versions", "log", "logging", "mod_icon_bytes", "nav_icons",
    "online_identity_enabled", "os", "pack_icon_bytes", "paint_utils", "partial", "paths",
    "pick_modrinth_file", "pixmap_from_image_bytes", "prepare_launch",
    "prepare_launch_accessibility", "profile_identity", "re", "read_enabled_resource_packs",
    "read_servers", "rename_instance", "replace", "reset_instance_settings", "resolve_content_dir",
    "resolve_instance", "resolve_launch_account", "run_in_background", "run_process",
    "save_custom_icon", "scan_content_files", "scan_mods", "scan_saves", "scan_schematics",
    "schematic_dirs", "schematic_folder", "set_app_status", "set_instance_icon",
    "set_instance_settings", "set_mod_enabled", "show_fatal", "shutil", "style_form",
    "style_page_layout", "switch_candidates", "switch_instance_version", "task_center_of", "theme",
    "threading", "time", "tr", "trigger_source_for_click", "update_instance",
    "update_instance_note", "version_category", "version_group_of", "version_human_datetime",
    "version_json_path", "widget_alive", "zh_name",
]

tr = i18n.tr

# Stacked-page order. The sidebar owns the visual order; the stack is a sequence of pages only.
TAB_OVERVIEW = 0
TAB_MODS = 1
TAB_RESOURCEPACKS = 2
TAB_SHADERPACKS = 3
TAB_SCHEMATICS = 4
TAB_SAVES = 5
TAB_SCREENSHOTS = 6
TAB_SERVERS = 7
TAB_MODIFY = 8
TAB_EXPORT = 9
TAB_DIAGNOSIS = 10
# Compatibility aliases for callers that predate the split of resources and the merge of settings
# into the overview. New code should use the explicit constants above.
TAB_RESOURCES = TAB_RESOURCEPACKS
TAB_SETTINGS = TAB_OVERVIEW

_RESOURCE_TABS = (TAB_RESOURCEPACKS, TAB_SHADERPACKS)
_CONTENT_SUBDIRS = ("resourcepacks", "shaderpacks")

#: Sidebar metrics are product constants, not layout accidents: the width gate in
#: tests/test_instance_navigation.py measures every translated label against them.
SIDEBAR_WIDTH = 200
SIDEBAR_ITEM_HEIGHT = 36
SIDEBAR_GROUP_HEIGHT = 20
SIDEBAR_PADDING_X = 12
SIDEBAR_ICON_SIZE = 18
SIDEBAR_ICON_GAP = 8
SIDEBAR_ACCENT_BAR = 3

# One entry per stacked page. (key, stack index, icon name, translation key)
_SECTIONS = (
    ("overview", TAB_OVERVIEW, "overview", "instances.detail.nav.overview"),
    ("mods", TAB_MODS, "mods", "instances.detail.nav.mods"),
    ("resourcepacks", TAB_RESOURCEPACKS, "resourcepacks", "instances.detail.nav.resourcepacks"),
    ("shaderpacks", TAB_SHADERPACKS, "shaderpacks", "instances.detail.nav.shaderpacks"),
    ("schematics", TAB_SCHEMATICS, "schematic", "instances.detail.card.schematic"),
    ("saves", TAB_SAVES, "saves", "instances.detail.nav.saves"),
    # 截图 / 服务器 are instance data (the game writes both into launch_dir), so they sit with the
    # other game resources rather than in a third group: two groups keep the rail short enough for
    # the 610px floor. Their labels are the old top-level nav keys, still translated everywhere.
    ("screenshots", TAB_SCREENSHOTS, "screenshots", "nav.screenshots"),
    ("servers", TAB_SERVERS, "servers", "nav.servers"),
    ("modify", TAB_MODIFY, "modify", "instances.detail.nav.modify"),
    ("export", TAB_EXPORT, "export", "instances.detail.nav.export"),
    ("diagnosis", TAB_DIAGNOSIS, "diagnosis", "instances.detail.nav.diagnosis"),
)
#: Group headers in the sidebar: (translation key, item key that starts the group).
_GROUPS = (
    ("instances.detail.nav.group.resources", "mods"),
    ("instances.detail.nav.group.actions", "modify"),
)
_SEPARATOR_BEFORE = "diagnosis"
#: Sections that show a count beside their label. Every content section is counted, not only the two
#: whose tables used to be loaded first: a number that appears only after visiting a tab reads as a bug,
#: and the counts come from one directory listing each, so they cost nothing on an instance switch.
_BADGED_SECTIONS = (
    "mods",
    "resourcepacks",
    "shaderpacks",
    "schematics",
    "saves",
    "screenshots",
    "servers",
)

#: Name filters for the two sections whose folder holds more than the page lists as rows. Only the
#: name is inspected: a badge must never stat a file, let alone walk a tree.
_MOD_SUFFIXES = (".jar", ".jar.disabled")


def _count_names(folder: Path, *, dirs: bool = False, keep: tuple[str, ...] | None = None) -> int:
    """Count the entries of one folder, by name only, and never raise.

    ``dirs`` counts sub-folders (存档 are directories), otherwise files - filtered by ``keep`` when it is
    given. One listing, no recursion, no stat: this runs on every instance switch.
    """
    try:
        with os.scandir(folder) as entries:
            total = 0
            for entry in entries:
                try:
                    if dirs:
                        if entry.is_dir():
                            total += 1
                    elif entry.is_file() and (keep is None or entry.name.lower().endswith(keep)):
                        total += 1
                except OSError:
                    continue
            return total
    except OSError:
        return 0


def _count_schematics(launch_dir: Path) -> int:
    """Every ``.litematic`` in the folders Litematica has shipped (see launcher.schematic.scan)."""
    return sum(
        _count_names(folder, keep=(SCHEMATIC_SUFFIX,)) for folder in schematic_dirs(launch_dir)
    )


def _count_servers(launch_dir: Path) -> int:
    """The entries of ``servers.dat``; a file that cannot be read reads as zero, never as an error."""
    try:
        return len(read_servers(launch_dir / "servers.dat").entries)
    except Exception:  # noqa: BLE001 - a badge must not raise for a damaged file
        return 0
def online_identity_enabled() -> bool:
    """The user's online-recognition switch, default on, stored beside the column widths.

    It is read here rather than from :mod:`launcher.config` because the setting belongs to the
    interface (it only decides whether a page may talk to Modrinth), and because a QSettings file is
    the one store the settings page can write without changing the on-disk config schema. Any failure
    to read it means "on": a missing preference file must not silently disable a feature.
    """
    try:
        from PySide6.QtCore import QSettings

        settings = QSettings(
            str(paths.launcher_dir() / STATE_FILENAME), QSettings.Format.IniFormat
        )
        value = settings.value(identity.ONLINE_SETTING_KEY, True)
    except Exception:  # noqa: BLE001 - a broken settings file must not break the page
        return True
    if isinstance(value, str):
        return value.strip().casefold() not in ("false", "0", "off", "no", "")
    return bool(value)


def _delete_content_file(resolved, subdir: str, name: str) -> int:
    """Delete one resource file; a locked file must not stop the rest of the batch."""
    try:
        delete_installed_content(
            resolved.game_dir, subdir, name, version_id=resolved.id, isolated=resolved.isolated
        )
    except Exception:  # a locked file must not stop the batch; reported as a smaller count
        logging.getLogger(__name__).warning("Cannot delete %s/%s", subdir, name, exc_info=True)
        return 0
    return 1


def _catalog_cache_path() -> Path:
    return paths.launcher_dir() / "cache" / "version_manifest.json"


#: The official manifest of this session, once a page or this dialog has read it.
_CATALOG_CACHE: list | None = None


def _catalog_from_cache() -> list | None:
    """The manifest entries when they are already on disk; never waits for the network.

    The choices dialog opens synchronously, so a cold cache must not block it on a 278KB request.
    The caller fills the installed profiles at once and asks a worker for the catalog; a warm cache
    (the normal case after the versions page has ever been opened) answers here instead, which is
    what makes the list complete on the first paint and deterministic in tests.
    """
    global _CATALOG_CACHE
    if _CATALOG_CACHE is not None:
        return _CATALOG_CACHE
    cache = _catalog_cache_path()
    if not cache.is_file():
        return None
    try:
        manifest = fetch_manifest(cache_path=cache)
    except Exception:  # noqa: BLE001 - any unreadable cache falls back to the background fetch
        return None
    _CATALOG_CACHE = list(manifest.versions)
    return _CATALOG_CACHE


def fetch_catalog() -> list:
    """Fetch (or read) the official manifest for the chooser; the worker half of the same seam."""
    global _CATALOG_CACHE
    manifest = fetch_manifest(cache_path=_catalog_cache_path())
    _CATALOG_CACHE = list(manifest.versions)
    return _CATALOG_CACHE


class _FitStack(QStackedWidget):
    """A stack whose height is the page on screen, not the tallest page it holds.

    ``QStackedWidget.sizeHint()`` is the maximum over every page, and the detail page puts this stack
    straight inside a ``QScrollArea``: a short tab therefore inherited the tall tab's height and could
    be scrolled far past its own content, into empty space. Reporting the current page keeps the
    scrollbar's range exactly as long as what is on screen.
    """

    def sizeHint(self) -> QSize:
        """The current page's height at the width this stack is actually drawn at.

        ``page.sizeHint().height()`` answers for an ideal width; the export tab is a card of word-wrapped
        labels and over-reports by ~150px there, which the scroll area then turns into scrollable blank
        space below the card. Layouts that can answer for a width are asked directly.
        """
        page = self.currentWidget()
        if page is None:
            return super().sizeHint()
        hint = page.sizeHint()
        layout = page.layout()
        if layout is not None and layout.hasHeightForWidth() and self.width() > 0:
            return QSize(hint.width(), layout.heightForWidth(self.width()))
        return QSize(hint.width(), hint.height())

    def minimumSizeHint(self) -> QSize:
        page = self.currentWidget()
        if page is None:
            return super().minimumSizeHint()
        return page.minimumSizeHint()


@dataclass(frozen=True)
class _SwitchRun:
    """The result of one install-then-point job (what the page announces when it is done)."""

    outcome: SwitchOutcome
    backup_path: Path | None
    installed_profile: str


@dataclass(frozen=True)
class _ResetRun:
    """What one 开始重置 left on disk (the profile it verified, and whether the loader was skipped)."""

    profile_id: str
    #: True when the current loader build is no longer offered by its source: only the vanilla core
    #: was re-installed, and the existing loader files were deliberately left untouched.
    loader_kept: bool = False


def _perform_reset(
    minecraft: str,
    loader_id: str,
    loader_version: str,
    game_dir: Path,
    *,
    stop: threading.Event,
    report: ProgressBridge,
    cache_dir: Path | None,
    runtime_dir: Path | None,
    concurrency: int,
) -> _ResetRun:
    """Re-install the core this instance already runs, through the versions page's install path.

    The vanilla core is installed first (``install_base=True``: that is what re-downloads and
    verifies the jar, the libraries and the assets). The loader is re-installed only when its source
    still lists the exact build currently in use - a reset must not silently move the instance to a
    different loader build, so a build the source no longer offers means "keep the files" and the
    caller says so. ``base_version`` is never touched: there is no pointer to get wrong.
    """
    loader = None
    loader_kept = False
    if loader_id and loader_version:
        try:
            builds = list_loader_versions(loader_id, minecraft)
        except Exception:  # noqa: BLE001 - an unreachable source means "keep the loader files"
            builds = []
        loader = next(
            (build for build in builds if str(build.version) == str(loader_version)),
            None,
        )
        loader_kept = loader is None
    if stop.is_set():
        raise DownloadCancelled("cancelled")
    outcome = install_selection(
        minecraft,
        game_dir=game_dir,
        loader_version=loader,
        install_base=True,
        cache_dir=cache_dir,
        runtime_dir=runtime_dir,
        concurrency=concurrency,
        auto_install_java=True,
        progress=lambda progress: report(("install", progress)),
        should_stop=stop.is_set,
    )
    if stop.is_set():
        raise DownloadCancelled("cancelled")
    return _ResetRun(profile_id=outcome.profile_id, loader_kept=loader_kept)


def _perform_switch(
    instance_id: str,
    choice: _SwitchChoice,
    game_dir: Path,
    *,
    backup_dir: Path | None,
    stop: threading.Event,
    report: ProgressBridge,
    cache_dir: Path | None,
    runtime_dir: Path | None,
    concurrency: int,
) -> _SwitchRun:
    """Back up (optionally), install what is missing, then move the pointer - in that order.

    The order is the failure contract: the zip exists before a byte is written, the profile exists
    before ``base_version`` names it, and anything that fails leaves the pointer where it was. A
    cancelled transfer never reaches the last step, so 取消 cannot half-switch an instance.

    This runs on a worker thread. ``report`` is a ``ProgressBridge`` (its call is queued to the main
    thread), and every path that touches Qt-owned state stays out of here.
    """
    backup_path: Path | None = None
    if backup_dir is not None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_path = Path(backup_dir) / f"{instance_id}-{stamp}.zip"
        try:
            export_instance(
                instance_id,
                backup_path,
                game_dir,
                on_progress=lambda done, total: report(("backup", done, total)),
                should_stop=stop.is_set,
            )
        except Exception as exc:  # any backup failure must stop before the install
            if stop.is_set():
                raise DownloadCancelled("cancelled") from exc
            raise InstancesError(
                tr("instances.detail.modify.backup_failed", str(exc))
            ) from exc
    if stop.is_set():
        raise DownloadCancelled("cancelled")

    if choice.installed:
        # The pointer move is the whole operation: no download, no copy. This is the behaviour the
        # page had before the chooser learned to offer the official catalog.
        profile_id = choice.version_id
    else:
        if choice.is_loader_install:
            base_id = choice.minecraft
            # A loader installer inherits from the game version; installing its files again would only
            # download the same version JSON and skip every verified file.
            install_base = version_json_path(instance_dir(game_dir, base_id)) is None
        else:
            base_id = choice.version_id
            install_base = True
        installed = install_selection(
            base_id,
            loader_version=choice.loader_version,
            install_base=install_base,
            game_dir=game_dir,
            cache_dir=cache_dir,
            runtime_dir=runtime_dir,
            concurrency=concurrency,
            auto_install_java=True,
            progress=lambda progress: report(("install", progress)),
            should_stop=stop.is_set,
        )
        if stop.is_set():
            raise DownloadCancelled("cancelled")
        profile_id = installed.profile_id
    outcome = switch_instance_version(instance_id, profile_id, game_dir)
    return _SwitchRun(
        outcome=outcome,
        backup_path=backup_path,
        installed_profile=profile_id,
    )


class InstanceDetail(
    QWidget, ContentMixin, OverviewMixin, ModifyMixin, ExportMixin, DiagnosisMixin
):
    """Right-hand column of the instances page: everything about one instance."""

    changed = Signal()  # metadata shown in the list changed (name / note / isolation / icon)
    deleted = Signal(str)  # the instance folder is gone
    #: One lookup arrived: (row key, launcher.mods.identity.Identity | None). A signal, not a direct
    #: callback, because the worker runs on its own thread and a widget may only be painted here.
    identity_ready = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # Scopes the light sheet's paper-painted scroll viewport to this panel. The panel itself stays
        # transparent on purpose: it is a tabbed inspector, not a card, so its tables keep being the
        # white surfaces floating on the page paper.
        self.setObjectName("instanceDetail")
        self.instance_id: str | None = None
        self.instance = None  # launcher.instances.Instance
        self.resolved = None  # launcher.instances.ResolvedInstance
        self.game_dir: Path = paths.default_game_dir()

        # Working state
        self._mods: list = []
        self._filling = False  # a widget fill is running: ignore the change signals it fires
        self._isolation_warned = False
        self._loaded_tabs: set[int] = set()
        self._content_items: dict[str, list] = {sub: [] for sub in _CONTENT_SUBDIRS}
        #: The normal empty-state text per content page, restored after a failed read replaced it
        #: with the error message (an unreadable folder must not keep looking like a load failure).
        self._content_empty_text: dict[str, str] = {}
        self._saves: list = []
        #: 投影: the last scan's files, its request generation and the event that interrupts the
        #: running scan (set when the page is reloaded or cleared).
        self._schematic_stop: threading.Event | None = None
        self._schematic_generation = 0
        self._badge_counts: dict[str, int] = {key: 0 for key in _BADGED_SECTIONS}
        #: 修改: one switch runs at a time, and its two buttons stay disabled while it does.
        self._switch_busy = False
        #: The running switch's task (the window's download list), its progress bridge, its stop
        #: event and its rate tracker. All None between switches.
        self._switch_task = None
        self._switch_bridge: ProgressBridge | None = None
        self._switch_stop: threading.Event | None = None
        self._switch_rate: RateTracker | None = None
        self._switch_cancelled = False
        #: The last core job's success sentence, kept on screen after the progress row is hidden.
        self._switch_result_text = ""
        #: 修改's staged plan: the _SwitchChoice a 开始修改 click would apply. None means 开始重置.
        self._plan: _SwitchChoice | None = None
        self._identity = None
        self._identity_minecraft = ""
        self._core_known = False
        self._remove_target = None
        self._modify_ready = False
        self._expanded_loader: str | None = None
        #: Fabric API (a jar in mods/, not a loader): the file the row currently shows, the fetched
        #: Modrinth versions, and the one background job's state. These actions are immediate and
        #: never staged into ``_plan``.
        self._fabric_api_jar: Path | None = None
        self._fabric_api_versions: list = []
        self._fabric_api_failure = ""
        self._fabric_api_loading = False
        self._fabric_api_busy = False
        self._fabric_api_generation = 0
        #: Loader builds by (loader, minecraft), and - under the same key - whether that loader has
        #: any build for that game version at all (True / False / None while a probe is running).
        self._loader_builds: dict[tuple[str, str], tuple[list, str]] = {}
        self._loader_availability: dict[tuple[str, str], object] = {}
        self._picker_kind = ""
        self._picker_versions: list = []
        self._picker_choices: dict[str, _SwitchChoice] = {}
        self._picker_group_state: dict[str, bool] = {}
        self._picker_limits: dict[str, int] = {}
        self._picker_generation = 0
        #: 导出 / 诊断 own a lazily loaded body; these flags are what the tab's placeholder reads.
        self._export_ready = False
        self._diagnosis_ready = False
        self._diagnosis_pending = False
        self._diagnosis_generation = 0
        #: 导出: the running export's task, its progress bridge, its stop flag and its destination.
        self._export_task = None
        self._export_bridge: ProgressBridge | None = None
        self._export_stop: threading.Event | None = None
        self._export_rate: RateTracker | None = None
        self._export_dest: Path | None = None
        #: 导出为整合包: same shape as the zip export above, kept apart so one cancel can never
        #: stop the other. ``_pack_last`` is the finished archive the "open folder" button reveals.
        self._pack_task = None
        self._pack_bridge: ProgressBridge | None = None
        self._pack_stop: threading.Event | None = None
        self._pack_rate: RateTracker | None = None
        self._pack_dest: Path | None = None
        self._pack_last: Path | None = None
        self._pack_fmt: str | None = None
        self._pack_embed = False
        #: 导出's last scan (all categories), the form's instance and the destination it remembers.
        self._export_plan = None
        #: Bumped for every scan; a result whose number is stale belongs to an instance the user left.
        self._export_generation = 0
        self._export_instance: str | None = None
        self._export_dest: Path | None = None
        self._export_dest_invalid = ""
        #: The per-file selection (instance-relative paths) and the categories whose file list is
        #: expanded. None means "not initialized for this instance yet"; the first scan fills it with
        #: the default categories' files.
        self._export_selected: set[str] | None = None
        self._export_expanded: set[str] = set()
        self.export_category_arrows: dict[str, QPushButton] = {}
        self.export_file_panels: dict[str, ExportFilePanel] = {}

        # The four card lists, keyed like the pages that own them.
        self.content_lists: dict[str, _ContentList] = {}
        self.content_rows: dict[str, list[_ContentRow]] = {}
        self.content_empty: dict[str, EmptyState] = {}
        self.content_tabs: dict[str, _ContentTabs] = {}
        #: One lookup per row key: the answered ones (a cached None included) so a refill paints what
        #: is known without touching the network again, and the ones still queued in the worker.
        self._identity_cache: dict[str, identity.Identity | None] = {}
        self._identity_pending: set[str] = set()
        self._identity_queue = identity.LookupQueue()
        #: Project icons by URL, for this page only: the disk cache is the persistent store, this map
        #: only saves decoding the same image again when a list is refilled.
        self._icon_pixmaps: dict[str, QPixmap] = {}
        self._icon_pending: set[str] = set()
        #: Same retry contract as the mods page: a cold icon that failed comes back on its own.
        self._icon_retry = IconRetrier(self, self._request_remote_icon)
        self.identity_ready.connect(self._on_identity_ready)

        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self.tabs: list[QPushButton] = []
        self.nav_buttons: dict[str, QPushButton] = {}
        self.nav_labels: dict[str, QLabel] = {}
        self.nav_icon_labels: dict[str, QLabel] = {}
        self.nav_badges: dict[str, QLabel] = {}
        self.nav_group_labels: list[QLabel] = []

        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(16)
        self.sidebar = self._build_sidebar()
        main.addWidget(self.sidebar)

        content = QWidget()
        content.setObjectName("instanceContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        # Exactly PAGE_HEADER_GAP below the header, like every top-level page: this layout holds only
        # the header and the section stack, so its spacing is that one distance.
        content_layout.setSpacing(PAGE_HEADER_GAP)
        content_layout.addWidget(self._build_header())

        self.stack = _FitStack()
        self.stack.setObjectName("instanceContentStack")
        for builder in (
            self._build_overview,
            self._build_mods,
            self._build_resourcepacks_page,
            self._build_shaderpacks_page,
            self._build_schematic_page,
            self._build_saves,
            self._build_screenshots,
            self._build_servers,
            self._build_modify,
            self._build_export,
            self._build_diagnosis,
        ):
            self.stack.addWidget(builder())

        self.content_scroll = QScrollArea()
        self.content_scroll.setObjectName("instanceContentScroll")
        # WCAG 4.1.2: a QScrollArea is a keyboard stop of its own and must say what it scrolls.
        self.content_scroll.setAccessibleName(tr("a11y.instance_content"))
        # Not widgetResizable: that mode lets the scroll area grow its widget but never shrink it,
        # so a short tab kept the tall tab's height and could be scrolled into empty space.
        self.content_scroll.setWidgetResizable(False)
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.content_scroll.setWidget(self.stack)
        self.content_scroll.viewport().installEventFilter(self)
        self._sync_content_geometry()
        content_layout.addWidget(self.content_scroll, 1)
        main.addWidget(content, 1)

        self.tab_group.idClicked.connect(self._on_tab_clicked)
        self.launch_button.clicked.connect(self._on_launch_clicked)
        self.crash_button.clicked.connect(self.open_crash_viewer)
        self.tabs[TAB_OVERVIEW].setChecked(True)
        self._sync_sidebar()

    # ---------- construction ----------

    def _build_sidebar(self) -> QScrollArea:
        """The ten-entry sidebar: 200px wide, 36px items, 20px group headings, scrollable.

        Items are real checkable buttons (a screen reader announces the label and the badge, and the
        keyboard can reach every section). Labels are QLabels rather than button text so the 12px
        horizontal padding, 18px icon, 8px gap and badge can be measured against a fixed width; the
        corresponding gate lives in tests/test_instance_navigation.py.
        """
        scroll = QScrollArea()
        scroll.setObjectName("instanceNavScroll")
        scroll.setAccessibleName(tr("a11y.instance_sidebar"))
        scroll.setFixedWidth(SIDEBAR_WIDTH)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        body = QWidget()
        body.setObjectName("instanceNavBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        group_starts = {item_key: title_key for title_key, item_key in _GROUPS}
        for section in _SECTIONS:
            key, index, _icon, label_key = section
            if key in group_starts:
                group = QLabel(tr(group_starts[key]))
                group.setObjectName("instanceNavGroup")
                group.setMinimumHeight(SIDEBAR_GROUP_HEIGHT)
                group.setWordWrap(False)
                body_layout.addSpacing(8)
                body_layout.addWidget(group)
                self.nav_group_labels.append(group)
            if key == _SEPARATOR_BEFORE:
                body_layout.addSpacing(8)
                separator = QFrame()
                separator.setObjectName("instanceNavSeparator")
                separator.setFixedHeight(1)
                body_layout.addWidget(separator)
                body_layout.addSpacing(8)
            body_layout.addWidget(self._build_nav_item(key, index, label_key))
        body_layout.addStretch(1)
        scroll.setWidget(body)
        self.sidebar_body = body
        return scroll

    def _build_nav_item(self, key: str, index: int, label_key: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName("instanceNavItem")
        button.setCheckable(True)
        button.setFixedHeight(SIDEBAR_ITEM_HEIGHT)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setAccessibleName(tr(label_key))
        button.setToolTip(tr(label_key))

        row = QHBoxLayout(button)
        row.setContentsMargins(SIDEBAR_PADDING_X, 0, SIDEBAR_PADDING_X, 0)
        row.setSpacing(SIDEBAR_ICON_GAP)

        icon = QLabel()
        icon.setObjectName("instanceNavIcon")
        icon.setFixedSize(SIDEBAR_ICON_SIZE, SIDEBAR_ICON_SIZE)
        # The whole line belongs to the button: child labels must not swallow its click.
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        label = QLabel(tr(label_key))
        label.setObjectName("instanceNavLabel")
        label.setWordWrap(False)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        badge = QLabel("")
        badge.setObjectName("instanceNavBadge")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setMinimumHeight(18)
        badge.setVisible(False)
        badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(icon)
        row.addWidget(label, 1)
        row.addWidget(badge)

        self.tab_group.addButton(button, index)
        self.tabs.append(button)
        self.nav_buttons[key] = button
        self.nav_labels[key] = label
        self.nav_icon_labels[key] = icon
        if key in _BADGED_SECTIONS:
            self.nav_badges[key] = badge
        else:
            badge.deleteLater()
        return button

    def _nav_colors(self) -> tuple[str, str]:
        tokens = theme.current_tokens() or theme.theme_palette("light")
        return tokens["FG_HINT"], tokens["ACCENT"]

    def _sync_sidebar(self) -> None:
        """Update icon colours, selected-label properties and the keyboard focus cue."""
        resting, selected = self._nav_colors()
        for key, _index, icon_name, _label_key in _SECTIONS:
            button = self.nav_buttons[key]
            active = button.isChecked()
            color = selected if active else resting
            self.nav_icon_labels[key].setPixmap(
                nav_icons.nav_icon(icon_name, color, SIDEBAR_ICON_SIZE).pixmap(
                    SIDEBAR_ICON_SIZE, SIDEBAR_ICON_SIZE
                )
            )
            label = self.nav_labels[key]
            if bool(label.property("active")) != active:
                label.setProperty("active", active)
                label.style().unpolish(label)
                label.style().polish(label)
            badge = self.nav_badges.get(key)
            if badge is not None and bool(badge.property("active")) != active:
                badge.setProperty("active", active)
                badge.style().unpolish(badge)
                badge.style().polish(badge)

    def _on_tab_clicked(self, index: int) -> None:
        self._show_section(index)

    def _sync_content_geometry(self) -> None:
        """Size the stack, and the page inside it, to the tab that is on screen.

        The scroll area is not widgetResizable, so this decides the scrollable size: viewport width and the
        current page's height at that width. The page is resized with the stack because it otherwise keeps
        its children at the old width - the export tab's file panel stayed 911px wide inside a 731px page
        and poked out of it.
        """
        viewport = self.content_scroll.viewport()
        if viewport is None or self.stack is None:
            return
        page = self.stack.currentWidget()
        width = viewport.width()
        wanted = self.stack.sizeHint().height()
        if page is not None and page.layout() is not None and page.layout().hasHeightForWidth():
            wanted = page.layout().heightForWidth(width)
        height = max(viewport.height(), wanted)
        if self.stack.size() != QSize(width, height):
            self.stack.resize(width, height)
        if page is not None and page.size() != QSize(width, height):
            page.resize(width, height)

    def eventFilter(self, watched, event) -> bool:
        """Re-size the stack when the scroll area changes width.

        Without this the geometry is only recomputed on a tab switch, so resizing the window left the
        stack at its old width - wider than the viewport, with the page's children laid out past its edge.
        """
        viewport = getattr(self.content_scroll, "viewport", lambda: None)()
        if watched is viewport and event.type() == QEvent.Type.Resize:
            self._sync_content_geometry()
        return super().eventFilter(watched, event)

    def _show_section(self, index: int) -> None:
        if index != TAB_MODIFY:
            # The version picker is a sub-view of 修改, not a tab: leaving the tab returns to the
            # overview, and the sidebar's checked row is untouched either way.
            self._show_modify_overview()
        self.stack.setCurrentIndex(index)
        self._sync_content_geometry()
        # The stack's size hint follows the current page (see _FitStack); the scrollable size follows it.
        self.stack.updateGeometry()
        self._sync_sidebar()
        self._ensure_tab_data(index)

    def set_tab(self, index: int) -> None:
        """Activate a section programmatically (used by tests and cross-page jumps)."""
        index = max(0, min(index, len(self.tabs) - 1))
        self.tabs[index].setChecked(True)
        self._show_section(index)

    def _make_card(self) -> tuple[QWidget, QVBoxLayout]:
        """One white detail card, with the shared 16px inset and 12px inner rhythm."""
        card = QWidget()
        card.setObjectName("instanceCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        return card, layout

    def _card_heading(self, key: str) -> QLabel:
        label = QLabel(tr(key))
        label.setObjectName("instanceCardTitle")
        label.setWordWrap(False)
        return label

    # ---------- schematic scans and selection ----------

    def reload_schematics(self) -> None:
        """Read every schematic header off the GUI thread; the old rows stay until it answers."""
        if self.resolved is None:
            return
        if self._schematic_stop is not None:
            self._schematic_stop.set()
        stop = threading.Event()
        self._schematic_stop = stop
        self._schematic_generation += 1
        set_app_status(self, tr("instances.detail.schematic.loading"))
        run_in_background(
            self._read_schematics,
            self.resolved.launch_dir,
            self._schematic_generation,
            stop,
            on_result=self._fill_schematics,
            on_error=self._on_schematics_failed,
        )

    def _read_schematics(
        self, root: Path, generation: int, stop: threading.Event
    ) -> tuple[int, list[SchematicFile]]:
        """Worker-thread side: the pure scan, tagged with the request it belongs to.

        The generation tag is what keeps two overlapping requests in order: a page that was reloaded
        (or an instance the user left) must not paint the answer of the scan it superseded.
        """
        return generation, scan_schematics(root, stop=stop)

    def _fill_schematics(self, payload: tuple[int, list[SchematicFile]]) -> None:
        generation, files = payload
        if generation != self._schematic_generation:
            return
        self._schematics = files
        self.schematic_list.clear_rows()
        self.schematic_rows = []
        for item in files:
            row = self._make_schematic_row(item)
            self.schematic_rows.append(row)
            self.schematic_list.add_row(row)
        count = len(files)
        # Height follows the row count: the list itself cannot scroll (see _build_schematic_card),
        # so every row has to be inside it. The overview's own scroll area takes care of a long list.
        self.schematic_list.setFixedHeight(max(1, count) * CONTENT_ROW_SLOT + 2)
        self.schematic_list.setVisible(count > 0)
        self.schematic_empty.setVisible(count == 0)
        # With rows but no selection, the panel below would be an empty gap: say what to do instead.
        self.schematic_hint.setVisible(count > 0)
        self.schematic_meta.setVisible(False)
        for value in self.schematic_values.values():
            value.setText("")
        set_app_status(self, tr("instances.detail.schematic.count", count))

    def _on_schematics_failed(self, message: str) -> None:
        set_app_status(self, tr("instances.detail.schematic.load_fail", message), "error")
        self._clear_schematics()

    def _make_schematic_row(self, item: SchematicFile) -> _ContentRow:
        """One card for one file: its name, then size, block kinds and modified time (or 无法读取)."""
        if item.info is None:
            row = _ContentRow(item.file_name, key=str(item.path))
            row.apply(detail=tr("instances.detail.schematic.unreadable"))
            if item.error:
                row.setToolTip(row.toolTip() + "\n" + item.error)
            return row
        row = _ContentRow(item.file_name, key=str(item.path))
        row.apply(detail=self._schematic_detail(item))
        return row

    @staticmethod
    def _schematic_detail(item: SchematicFile) -> str:
        """The second line: ``128×64×96 · 42 种方块 · 2026/08/09 12:30``."""
        info = item.info
        parts = ["×".join(str(value) for value in info.dimensions)]
        if info.block_kinds is not None:
            parts.append(tr("instances.detail.schematic.kinds", info.block_kinds))
        parts.append(InstanceDetail._schematic_stamp(item.modified))
        return " · ".join(part for part in parts if part)

    @staticmethod
    def _schematic_stamp(timestamp: float) -> str:
        """A calendar day and a time of day; empty when the timestamp is out of range."""
        try:
            return time.strftime("%Y/%m/%d %H:%M", time.localtime(timestamp))
        except (OverflowError, OSError, ValueError):
            return ""

    @staticmethod
    def _schematic_created(milliseconds: int | None) -> str:
        if not milliseconds:
            return tr("instances.detail.value.none")
        return InstanceDetail._schematic_stamp(milliseconds / 1000.0) or tr(
            "instances.detail.value.none"
        )

    def _on_schematic_selected(self, index: int) -> None:
        """Show the selected file's metadata; hide the panel again when the selection is gone."""
        item = self._schematics[index] if 0 <= index < len(self._schematics) else None
        info = item.info if item is not None else None
        self.schematic_meta.setVisible(info is not None)
        self.schematic_hint.setVisible(info is None and bool(self._schematics))
        values = self.schematic_values
        if info is None:
            for value in values.values():
                value.setText("")
            return
        none = tr("instances.detail.value.none")
        values["name"].setText(info.name or item.path.stem)
        values["author"].setText(info.author or none)
        values["created"].setText(self._schematic_created(info.created_ms))
        values["description"].setText(info.description or none)
        # A .litematic saved without metadata is common (the file may carry nothing but Regions), so a
        # panel of 名称 / （无） / （无） says less than one that shows only what the file actually has.
        form = self.schematic_meta.layout()
        for value in values.values():
            empty = not value.text().strip() or value.text() == none
            if isinstance(form, QFormLayout):
                form.setRowVisible(value, not empty)

    def _selected_schematic(self) -> SchematicFile | None:
        index = self.schematic_list.currentRow()
        if 0 <= index < len(self._schematics):
            return self._schematics[index]
        return None

    def open_schematic_folder(self) -> None:
        """Open the selected file's folder, or the instance's schematic folder when none is selected."""
        if self._require_instance() is None:
            return
        item = self._selected_schematic()
        target = item.path.parent if item is not None else schematic_folder(self.resolved.launch_dir)
        self._open_path(target)
        set_app_status(self, tr("instances.msg.folder_opened", str(target)))

    def _clear_schematics(self) -> None:
        """Drop the rows and cancel the running scan (instance switched, or gone)."""
        if self._schematic_stop is not None:
            self._schematic_stop.set()
            self._schematic_stop = None
        self._schematic_generation += 1
        self._schematics = []
        self.schematic_rows = []
        self.schematic_list.clear_rows()
        self.schematic_list.setVisible(False)
        self.schematic_empty.setVisible(True)
        self.schematic_hint.setVisible(False)
        self.schematic_meta.setVisible(False)
        for value in self.schematic_values.values():
            value.setText("")

    # ---------- diagnosis actions and background analysis ----------

    def _apply_suggested_memory(self, value: str) -> None:
        if self._require_instance() is None:
            return
        try:
            memory = float(value)
        except ValueError:
            return
        try:
            set_instance_settings(
                self.instance_id, game_dir=self.game_dir, memory_gb=memory
            )
        except (InstancesError, OSError) as exc:
            set_app_status(
                self, tr("instances.detail.diagnosis.memory_failed", str(exc)), "error"
            )
            return
        set_app_status(self, tr("instances.detail.diagnosis.memory_set", f"{memory:g}"))
        self.reload()

    def refresh_diagnosis(self) -> None:
        """Analyse this instance's logs off the GUI thread, showing a placeholder meanwhile.

        The analysis reads every log, scans the mods folder and runs the knowledge base: on a big
        instance that is seconds of work, and doing it on the GUI thread is what left the tab blank
        while the window stopped painting. The placeholder is painted first, the worker computes a
        plain-data payload, and the result is rendered back on this thread.
        """
        self._invalidate_diagnosis()
        if self.instance_id is None:
            return
        target = self._diagnosis_target()
        self._diagnosis_pending = True
        self.diagnosis_loading.setText(tr("instances.detail.loading"))
        self.diagnosis_loading.setVisible(True)
        run_in_background(
            partial(
                _diagnosis_payload,
                target.instance_id,
                target.game_dir,
                self.instance,
                self.resolved,
            ),
            on_result=partial(self._on_diagnosis_payload, target),
            on_error=partial(self._on_diagnosis_failed, target),
        )

    # ---------- selection ----------

    def set_instance(self, instance_id: str | None) -> None:
        """Show the given instance (None clears the panel)."""
        if instance_id != self.instance_id:
            self._isolation_warned = False
            # A plan belongs to the instance it was staged on, and the picker to the core it listed.
            self._plan = None
            self._loader_builds.clear()
            self._loader_availability.clear()
            self._reset_fabric_api_state()
            self._show_modify_overview()
            # The finished archive's path belongs to the instance that was shown a moment ago.
            self._forget_exported_pack()
        self.instance_id = instance_id
        if instance_id is None:
            self._invalidate_diagnosis()
            self.instance = None
            self.resolved = None
            self._mods = []
            self.mods_list.clear_rows()
            self.mods_rows = []
            for subdir in _CONTENT_SUBDIRS:
                self._content_items[subdir] = []
                list_widget = self.content_lists.get(subdir)
                if list_widget is not None:
                    list_widget.clear_rows()
                self.content_rows[subdir] = []
            self._saves = []
            self.saves_list.clear_rows()
            self.saves_rows = []
            for key in _BADGED_SECTIONS:
                self._set_badge_count(key, 0)
            self._cancel_identity_work(clear_cache=True)
            self._clear_rows()
            return
        self.reload()

    def _cancel_identity_work(self, *, clear_cache: bool = False) -> None:
        """Stop the queued lookups and drop the in-memory answers (an instance switch invalidates them).

        The disk cache is what makes a revisit instant; this only cancels the queue so a result for
        the instance the user just left cannot paint a row of the instance now shown.
        """
        self._identity_queue.cancel_all()
        self._identity_pending.clear()
        if clear_cache:
            self._identity_cache.clear()
            self._icon_pixmaps.clear()
            self._icon_pending.clear()

    def _set_badge_count(self, key: str, count: int) -> None:
        """Store a sidebar badge count; zero hides the badge (and its width)."""
        self._badge_counts[key] = max(0, int(count))
        badge = self.nav_badges[key]
        badge.setText(str(self._badge_counts[key]))
        badge.setVisible(self._badge_counts[key] > 0)
        label_key = next(
            label_key for section_key, _i, _icon, label_key in _SECTIONS if section_key == key
        )
        name = tr(label_key)
        if self._badge_counts[key]:
            name += f" ({self._badge_counts[key]})"
        self.nav_buttons[key].setAccessibleName(name)

    def _refresh_badge_counts(self) -> None:
        """Count every content section: one directory listing each, no recursion, no stat.

        These numbers used to exist only for 模组 and 存档, and the rest were filled by whichever scan
        happened to run - so sections that clearly had content showed no number until their tab had been
        opened at least once, which reads as a bug.
        """
        if self.resolved is None:
            for key in _BADGED_SECTIONS:
                self._set_badge_count(key, 0)
            return
        launch = self.resolved.launch_dir
        self._set_badge_count("mods", _count_names(self.resolved.mods_dir, keep=_MOD_SUFFIXES))
        self._set_badge_count("resourcepacks", _count_names(launch / "resourcepacks"))
        self._set_badge_count("shaderpacks", _count_names(launch / "shaderpacks"))
        self._set_badge_count("schematics", _count_schematics(launch))
        self._set_badge_count("saves", _count_names(launch / "saves", dirs=True))
        self._set_badge_count(
            "screenshots", _count_names(launch / "screenshots", keep=tuple(SCREENSHOT_SUFFIXES))
        )
        self._set_badge_count("servers", _count_servers(launch))
        self._sync_sidebar()

    def reload(self) -> None:
        """Re-read the instance, resolve it and refresh every part of the panel."""
        self._invalidate_diagnosis()
        if self.instance_id is None:
            return
        cfg, _ = config.load()
        self.game_dir = cfg.game_dir or paths.default_game_dir()
        self.instance = get_instance(self.instance_id, self.game_dir)
        if self.instance is None:
            self.resolved = None
            self._clear_rows()
            return
        try:
            self.resolved = resolve_instance(self.instance_id, cfg, self.game_dir)
        except InstancesError:
            self.resolved = None
            self._clear_rows()
            return
        # The master switch is read on every reload, so a user who turned it off sees only local
        # information on the next visit even if the settings page was never rebuilt.
        identity.set_enabled(online_identity_enabled())
        # A switch that was turned off must not keep showing answers this page already holds: the
        # memory caches are dropped together with the queued work, so the next fill is local-only.
        self._cancel_identity_work(clear_cache=not identity.is_enabled())
        self._fill_header()
        self._fill_overview()
        self._fill_settings()
        self._fill_banners()
        self._fill_modify()
        # The export inventory walks every packable folder and a real instance can hold tens of
        # thousands of files there (Xaero's waypoints alone: 44k). Planning it on the page open froze
        # the window for over a minute; the tab now scans itself when it is opened, and its placeholder
        # says what it is doing.
        self._export_ready = False
        self._export_plan = None
        self._export_generation += 1
        self._refresh_badge_counts()
        self._sync_instance_pages()
        self._loaded_tabs = set()
        self._reload_mods()
        # 投影 is a card of this page, not a lazily loaded tab, so it refreshes with the instance.
        self.reload_schematics()
        if self.stack.currentIndex() in (*_RESOURCE_TABS, TAB_SAVES, TAB_DIAGNOSIS, TAB_EXPORT):
            self._ensure_tab_data(self.stack.currentIndex(), force=True)

    def _clear_rows(self) -> None:
        self.name_label.setText(tr("instances.detail.value.none"))
        self.id_label.setText("")
        self.dir_label.setText("")
        self.icon_button.setIcon(QIcon())
        self.icon_button.setEnabled(False)
        for value in self.overview_values.values():
            value.setText(tr("instances.detail.value.none"))
        self.legacy_label.setVisible(False)
        self.mods_banner.setVisible(False)
        self.res_banner.setVisible(False)
        self.shader_banner.setVisible(False)
        self.log_path_label.setText("")
        self.log_view.clear()
        self.log_view.setVisible(False)
        self.log_empty.setVisible(True)
        self.mods_list.clear_rows()
        self.mods_rows = []
        self.mods_list.setVisible(False)
        self.mods_empty.update_for(0)
        for subdir, list_widget in self.content_lists.items():
            list_widget.clear_rows()
            list_widget.setVisible(False)
            self.content_rows[subdir] = []
            empty = self.content_empty.get(subdir)
            if empty is not None:
                empty.setText(self._content_empty_text.get(subdir, ""))
                empty.setVisible(True)
        self.saves_list.clear_rows()
        self.saves_rows = []
        self.saves_list.setVisible(False)
        self.saves_empty.setText(self.saves_empty_text)
        self.saves_empty.setVisible(True)
        self._clear_schematics()
        self._plan = None
        self.modify_error.setText("")
        self.modify_error.setVisible(False)
        self.modify_result.setText("")
        self.modify_result.setVisible(False)
        self.switch_progress_row.setVisible(False)
        self.switch_progress_container.setVisible(False)
        self.switch_state_label.setVisible(False)
        self._fill_modify()
        for key in _BADGED_SECTIONS:
            self._set_badge_count(key, 0)
        # The two media sections are hidden as well; their rows and scope labels must not outlive
        # the instance they belong to. (Guarded: this can run while the page is being torn down.)
        screenshots_page = getattr(self, "screenshots_page", None)
        if screenshots_page is not None:
            screenshots_page.clear_instance()
        servers_page = getattr(self, "servers_page", None)
        if servers_page is not None:
            servers_page.clear_instance()

    # ---------- catalog, loader and Fabric API jobs ----------

    def _refresh_loader_availability(self, minecraft: str) -> None:
        """Ask each loader source whether it has *any* build for the planned game version.

        Only a *changed* game version is probed. The current one needs no request: its loader is
        installed, and with no loader at all the three rows are addable by definition (the original
        rule for a vanilla instance), so the common path costs nothing and cannot stall on a network
        timeout. A loader that answers with an empty list is `无可用版本`; a failed request is not an
        empty answer, and the row stays addable (its expansion retries and reports the error).
        """
        if not minecraft or minecraft == self._current_minecraft():
            return
        for key in MODIFY_LOADERS:
            if (key, minecraft) in self._loader_availability:
                continue
            self._loader_availability[(key, minecraft)] = None
            run_in_background(
                partial(list_loader_versions, key, minecraft),
                on_result=partial(self._on_loader_availability, key, minecraft),
                on_error=partial(self._on_loader_availability_failed, key, minecraft),
            )

    def change_game_version(self) -> None:
        """The Minecraft row's 修改: open the grouped version picker *inside* this panel."""
        if self._switch_busy or not self._modify_ready or self.resolved is None:
            return
        self._collapse_loader_row()
        self._picker_generation += 1
        generation = self._picker_generation
        self._picker_kind = MODIFY_MC
        self._picker_versions = []
        self._picker_choices = {}
        self._picker_group_state = {}
        self._picker_limits = {}
        self.picker_title.setText(tr("instances.detail.modify.pick.version"))
        self.picker_subtitle.setText(
            tr("instances.detail.modify.pick.version.hint", self._current_minecraft())
        )
        self._clear_picker_body()
        self.modify_stack.setCurrentIndex(1)
        versions = _catalog_from_cache()
        if versions is None:
            self._set_picker_status(tr("instances.detail.modify.loading_versions"))
            run_in_background(
                fetch_catalog,
                on_result=partial(self._on_catalog_ready, generation),
                on_error=partial(self._on_catalog_failed, generation),
            )
            return
        self._fill_version_picker(versions)

    def _probe_loader_builds(self, key: str, minecraft: str) -> None:
        """Ask the loader's own source for its builds of this game version (one request)."""
        run_in_background(
            partial(list_loader_versions, key, minecraft),
            on_result=partial(self._on_loader_builds, key, minecraft),
            on_error=partial(self._on_loader_builds_failed, key, minecraft),
        )

    def _probe_fabric_api_versions(self) -> None:
        """Ask Modrinth for the ``fabric-api`` builds of this instance's game version."""
        if self._fabric_api_loading or self._fabric_api_busy:
            return
        game_version = self._current_minecraft()
        if not game_version:
            return
        self._fabric_api_generation += 1
        generation = self._fabric_api_generation
        self._fabric_api_loading = True
        self._fabric_api_failure = ""
        self._fill_fabric_api_body()
        run_in_background(
            partial(
                fetch_modrinth_versions,
                "fabric-api",
                game_version=game_version,
            ),
            on_result=partial(self._on_fabric_api_versions, generation),
            on_error=partial(self._on_fabric_api_failed, generation),
        )

    def _install_fabric_api_version(self, version, _checked: bool = False) -> None:
        """Download one Fabric API build straight into the instance's mods folder.

        This is deliberately **not** part of the staged 修改 plan: a jar in ``mods/`` is ordinary
        content, and PCL's plan exists for loader/core switches. The download starts now, the row is
        the only thing refreshed at the end, and 开始重置 / 开始修改 keep describing the core.
        """
        if (
            self._fabric_api_busy
            or self._switch_busy
            or not self._modify_ready
            or self.resolved is None
        ):
            return
        file = pick_modrinth_file(version)
        if file is None or not file.url:
            set_app_status(self, tr("instances.detail.fabric_api.failed", ""), "error")
            return
        destination = self.resolved.mods_dir / file.filename
        self._fabric_api_busy = True
        row = self.modify_rows.get(MODIFY_FABRIC_API)
        if row is not None:
            row.set_busy(True)
        self._fill_fabric_api_body()
        run_in_background(
            partial(
                install_modrinth_project,
                "fabric-api",
                game_dir=self.game_dir,
                game_version=self._current_minecraft(),
                mod_version=version,
                dest=destination,
            ),
            on_result=partial(self._on_fabric_api_installed, version),
            on_error=self._on_fabric_api_install_failed,
        )

    # ---------- 修改: the one primary button ----------

    def _verify_files(self) -> None:
        """Complete an instance that is missing files, without rebuilding its core.

        A folder another launcher left half-installed has a readable profile and no client jar; the game
        then dies in the class loader naming nothing. This is the manual half of the pre-launch repair
        the launch page runs - same planner, so it fetches exactly the files that are absent and leaves
        the profile, the loader and everything that checks out alone.
        """
        if not (self._modify_ready and self.instance_id and self.resolved):
            return
        from gui.workers import run_in_background

        version_id = self.resolved.version_id
        game_dir = self.game_dir
        self.verify_button.setEnabled(False)
        self.verify_button.setText(tr("instances.detail.modify.verify.checking"))
        self.modify_result.setVisible(True)
        self.modify_result.setText(tr("instances.detail.modify.verify.checking"))

        def work() -> str:
            from launcher.repair import repair

            plan = repair(version_id, game_dir=game_dir)
            if not plan.tasks:
                return tr("instances.detail.modify.verify.ok")
            megabytes = plan.total_bytes / (1024 * 1024) if plan.total_bytes else 0.0
            return tr(
                "instances.detail.modify.verify.done", len(plan.tasks), f"{megabytes:.0f}"
            )

        def done(message) -> None:
            self.modify_result.setText(str(message))
            self.verify_button.setText(tr("instances.detail.modify.verify"))
            self.verify_button.setEnabled(True)
            self._fill_modify()

        def failed(message) -> None:
            self.modify_result.setText(
                tr("instances.detail.modify.verify.failed", str(message))
            )
            self.verify_button.setText(tr("instances.detail.modify.verify"))
            self.verify_button.setEnabled(True)

        run_in_background(work, on_result=done, on_error=failed)

    def _on_modify_button(self) -> None:
        """开始重置 with no plan, 开始修改 with one."""
        if self._plan is None:
            self.reset_core()
        else:
            self.apply_plan()

    def apply_plan(self) -> None:
        """Apply the staged plan through the existing switch flow (backup, install, pointer)."""
        plan = self._plan
        if plan is None or self._switch_busy or self.resolved is None:
            return
        self._confirm_switch(plan)

    def reset_core(self) -> None:
        """开始重置: re-install the core this instance already runs (PCL's Reset).

        A reset never moves ``base_version``. It re-downloads and verifies the files the launch path
        resolves: the vanilla core of the game version, and the loader build only when the loader's
        source still offers exactly that build (otherwise the existing loader files are left alone
        and the result says so). A failure therefore cannot point the instance somewhere else - the
        page reloads, the pointer is unchanged, and the error stays on screen.
        """
        if self._switch_busy or not self._modify_ready or self.resolved is None:
            return
        identity = profile_identity(self.game_dir, self.resolved.version_id)
        if not identity.minecraft:
            set_app_status(self, tr("instances.detail.modify.reset.no_core"), "warning")
            return
        loader = identity.loader or tr("instances.detail.modify.vanilla")
        name = f"{identity.minecraft} · {loader}"
        accepted = inwindow_dialog.confirm(
            self,
            tr("instances.detail.modify.reset.confirm.title"),
            tr("instances.detail.modify.reset.confirm.body", name),
            accept_text=tr("instances.detail.modify.reset.start"),
        )
        if accepted is not inwindow_dialog.Outcome.ACCEPTED:
            return
        self._start_reset(identity)

    def _start_reset(self, identity) -> None:
        build = self._loader_build(identity.loader)

        def make_worker(stop, bridge, cfg):
            return partial(
                _perform_reset,
                identity.minecraft,
                identity.loader_id,
                build,
                self.game_dir,
                stop=stop,
                report=bridge,
                cache_dir=paths.launcher_dir() / "cache",
                runtime_dir=paths.launcher_dir() / "runtime",
                concurrency=cfg.max_concurrent_downloads,
            )

        self._begin_core_job(
            tr("instances.detail.modify.reset.running", identity.minecraft),
            make_worker,
            identity=identity.minecraft,
            on_result=self._on_reset_done,
            on_error=self._on_reset_failed,
        )

    def _on_reset_done(self, result) -> None:
        task, self._switch_task = self._switch_task, None
        if task is not None and task.is_running():
            task.finish()
        self.modify_error.setVisible(False)
        self.reload()
        self.changed.emit()
        name = self._identity_text(self.resolved.version_id) if self.resolved else ""
        key = (
            "instances.detail.modify.reset.done_loader_kept"
            if getattr(result, "loader_kept", False)
            else "instances.detail.modify.reset.done"
        )
        self.modify_result.setText(tr(key, name))
        self.modify_result.setVisible(True)
        set_app_status(self, self.modify_result.text())

    def _on_reset_failed(self, message: str) -> None:
        task = self._switch_task
        cancelled = bool(
            (self._switch_stop is not None and self._switch_stop.is_set())
            or downloader.is_user_cancelled()
            or (task is not None and task.state == CANCELLED)
        )
        self.reload()
        if cancelled:
            text = tr("instances.detail.modify.cancelled")
            self.modify_error.setText(text)
            self.modify_error.setVisible(True)
            if task is not None and task.state == CANCELLED:
                set_app_status(self, tr("tasks.status.cancelled", task.title()))
            else:
                set_app_status(self, text)
            return
        if task is not None:
            task.fail(message)
        text = tr("instances.detail.modify.reset.failed", message)
        self.modify_error.setText(text)
        self.modify_error.setVisible(True)
        set_app_status(self, text, "error")

    def _confirm_switch(self, target) -> bool:
        """The second question: what the switch does, and whether to back the instance up first."""
        if self._require_instance() is None or self.resolved is None:
            return
        if not isinstance(target, _SwitchChoice):
            # ``VersionIdentity`` is the core's installed-profile record; tests and older callers
            # hand one straight to this method, and it means the same installed row.
            target = _SwitchChoice(
                version_id=target.version_id,
                minecraft=target.minecraft,
                loader=target.loader,
                installed=True,
                meta=target.version_id,
            )
        dialog = _SwitchConfirmDialog(
            self,
            current=self._identity_text(self.resolved.version_id),
            target=target.label,
            needs_install=target.needs_install,
        )
        outcome = dialog.ask()
        wants_backup = dialog.wants_backup
        dialog.deleteLater()
        if outcome is not inwindow_dialog.Outcome.ACCEPTED:
            return False
        self._start_switch(target, backup=wants_backup)
        return True

    def _start_switch(self, target, *, backup: bool) -> None:
        """Run the install/switch (and the optional backup) in the background, never on the UI thread."""
        instance_id = self.instance_id
        if instance_id is None or self._switch_busy or self.resolved is None:
            return
        if isinstance(target, str):
            target = _SwitchChoice(
                version_id=target,
                minecraft=profile_identity(self.game_dir, target).minecraft,
                installed=True,
                meta=target,
            )
        if not isinstance(target, _SwitchChoice):
            raise TypeError(f"unsupported switch target: {target!r}")
        backup_dir = (paths.launcher_dir() / "backups") if backup else None

        def make_worker(stop, bridge, cfg):
            return partial(
                _perform_switch,
                instance_id,
                target,
                self.game_dir,
                backup_dir=backup_dir,
                stop=stop,
                report=bridge,
                cache_dir=paths.launcher_dir() / "cache",
                runtime_dir=paths.launcher_dir() / "runtime",
                concurrency=cfg.max_concurrent_downloads,
            )

        self._begin_core_job(
            tr(
                "instances.detail.modify.installing"
                if target.needs_install
                else "instances.detail.modify.switching",
                target.label,
            ),
            make_worker,
            identity=target.installer_identity(),
            on_result=self._on_switched,
            on_error=self._on_switch_failed,
        )

    def _begin_core_job(self, state_text, make_worker, *, identity, on_result, on_error) -> bool:
        """Start one core job (a switch or a reset): busy flag, inline progress, task-center row.

        Both jobs share this because they must be indistinguishable to the user: one at a time, the
        same progress row with 取消, the same row in the window's task list, and the same rollback
        contract (the pointer is only written by the switch, after its own last check).
        """
        if self._switch_busy or self.resolved is None:
            return False
        self._switch_busy = True
        self._switch_cancelled = False
        self._switch_result_text = ""
        self._set_modify_busy(True)
        self.modify_error.setVisible(False)
        self.modify_result.setVisible(False)
        self._switch_stop = threading.Event()
        self._switch_rate = RateTracker()
        self._switch_bridge = ProgressBridge()
        self._switch_bridge.progress.connect(self._on_switch_progress)
        self.switch_state_label.setText(state_text)
        self.switch_state_label.setVisible(True)
        self.switch_progress_bar.setRange(0, 0)
        self.switch_progress_text.setVisible(False)
        self.switch_progress_row.setVisible(True)
        self.switch_progress_container.setVisible(True)
        self.switch_cancel_button.setEnabled(True)
        cfg, _ = config.load()
        center = task_center_of(self)
        self._switch_task = (
            center.add_task(
                "tasks.title.install", identity, cancel=self._cancel_switch_job
            )
            if center is not None
            else None
        )
        set_app_status(self, state_text)
        run_in_background(
            make_worker(self._switch_stop, self._switch_bridge, cfg),
            on_result=on_result,
            on_error=on_error,
            on_finished=self._on_switch_finished,
        )
        return True

    def _on_switch_progress(self, payload) -> None:
        """A progress tick from the worker: the inline row and the task list see the same numbers."""
        task = self._switch_task
        phase = payload[0] if isinstance(payload, (tuple, list)) and payload else ""
        if phase == "backup":
            try:
                _done, done, total = payload
            except (TypeError, ValueError):
                return
            self.switch_progress_bar.setRange(0, 0)
            self.switch_progress_text.setVisible(False)
            self.switch_state_label.setText(tr("instances.detail.modify.backing_up"))
            if task is not None:
                task.set_progress(int(done), int(total))
            return
        if phase != "install" or len(payload) < 2:
            return
        progress = payload[1]
        total_files = int(getattr(progress, "total_files", 0) or 0)
        done_files = int(getattr(progress, "done_files", 0) or 0)
        if total_files:
            self.switch_progress_bar.setRange(0, 1000)
            self.switch_progress_bar.setValue(int(done_files * 1000 / total_files))
            self.switch_progress_text.setVisible(True)
            self.switch_state_label.setText(
                tr(
                    "instances.detail.modify.downloading",
                    done_files,
                    total_files,
                    getattr(progress, "current", ""),
                )
            )
        else:
            self.switch_progress_bar.setRange(0, 0)
        if task is not None:
            rate = 0.0
            rate_tracker = self._switch_rate
            if rate_tracker is not None:
                rate_tracker.set_total(int(getattr(progress, "total_bytes", 0) or 0))
                rate, _eta = rate_tracker.update(int(getattr(progress, "done_bytes", 0) or 0))
            task.set_progress(
                int(getattr(progress, "done_bytes", 0) or 0),
                int(getattr(progress, "total_bytes", 0) or 0),
                rate,
            )

    def cancel_switch(self) -> None:
        """The inline 取消: stop the transfer, or wait out an installer that cannot be interrupted."""
        task = self._switch_task
        if task is not None and task.is_running():
            task.cancel()
            return
        if self._switch_stop is not None:
            self._cancel_switch_job(task)

    def _cancel_switch_job(self, task) -> None:
        """Stop whatever the switch is doing; the pointer is only written after the last check."""
        self._switch_cancelled = True
        if self._switch_stop is not None:
            self._switch_stop.set()
        downloader.cancel_current_downloads()
        self.switch_cancel_button.setEnabled(False)
        self.switch_state_label.setText(tr("instances.detail.modify.cancelling"))
        if task is not None:
            set_app_status(self, tr("tasks.status.cancelled", task.title()))

    def _on_switched(self, result) -> None:
        """The switch is on disk: rebuild this page and let the instance cards follow."""
        if isinstance(result, _SwitchRun):
            outcome = result.outcome
            backup_path = result.backup_path
        else:  # a bare SwitchOutcome (kept for callers that only re-point an installed profile)
            outcome = result
            backup_path = outcome.backup_path
        target = outcome.target
        loader = target.loader or tr("instances.detail.modify.vanilla")
        task = self._switch_task
        if task is not None and task.is_running():
            task.finish()
        self.modify_error.setVisible(False)
        self._plan = None
        self.reload()
        self.changed.emit()  # the card list shows the new profile immediately, no restart
        name = f"{target.minecraft} · {loader}"
        if backup_path is not None:
            set_app_status(
                self,
                tr("instances.detail.modify.switched_backup", name, str(backup_path)),
            )
        else:
            set_app_status(self, tr("instances.detail.modify.switched", name))

    def _on_switch_failed(self, message: str) -> None:
        """The switch failed; the launcher's message already says whether the pointer was restored."""
        task = self._switch_task
        cancelled = bool(
            (self._switch_stop is not None and self._switch_stop.is_set())
            or downloader.is_user_cancelled()
            or (task is not None and task.state == CANCELLED)
        )
        self.reload()
        if cancelled:
            text = tr("instances.detail.modify.cancelled")
            self.modify_error.setText(text)
            self.modify_error.setVisible(True)
            if task is not None and task.state == CANCELLED:
                set_app_status(self, tr("tasks.status.cancelled", task.title()))
            else:
                set_app_status(self, text)
            return
        if task is not None:
            task.fail(message)
        current = self._identity_text(self.resolved.version_id) if self.resolved else ""
        text = tr("instances.detail.modify.failed", current, message)
        self.modify_error.setText(text)
        self.modify_error.setVisible(True)
        set_app_status(self, text, "error")

    def _on_switch_finished(self) -> None:
        self._switch_busy = False
        self._switch_bridge = None
        self._switch_stop = None
        self._switch_rate = None
        self._switch_task = None
        if self._switch_cancelled:
            # Only a cancellation this switch asked for is ours to clear; another page's running
            # download shares the downloader's process-wide flag and must keep its own stop request.
            downloader.clear_cancellation()
        self._switch_cancelled = False
        self.switch_progress_row.setVisible(False)
        self.switch_progress_container.setVisible(False)
        self.switch_cancel_button.setEnabled(True)
        self._fill_modify()
        if self._switch_result_text:
            self.switch_state_label.setText(self._switch_result_text)
            self.switch_state_label.setVisible(True)
        else:
            self.switch_state_label.setVisible(False)

    def _ensure_tab_data(self, index: int, force: bool = False) -> None:
        """Load what the tab shows, or leave its placeholder up until the data arrives.

        Every tab here is filled from data that is read, scanned or downloaded; a tab that is shown
        before any of it exists used to paint an empty content area (the reported several-second
        blank on 修改). The three lazy tabs therefore paint their placeholder first, and only the
        diagnosis tab really blocks on work - which is why its work runs on a worker thread.
        """
        if index == TAB_MODIFY:
            if force or not self._modify_ready:
                self._fill_modify()
            return
        if index == TAB_EXPORT:
            if force or not self._export_ready:
                self._fill_export(sync=False)
            return
        if index == TAB_DIAGNOSIS:
            if force or not self._diagnosis_ready:
                self.refresh_diagnosis()
            return
        if index not in (*_RESOURCE_TABS, TAB_SAVES):
            return
        if not force and index in self._loaded_tabs:
            return
        self._loaded_tabs.add(index)
        if index in _RESOURCE_TABS:
            self.reload_resources()
        else:
            self.reload_saves()

    # ---------- overview actions ----------

    def _require_instance(self) -> str | None:
        if self.instance_id is None or self.resolved is None:
            set_app_status(self, tr("instances.msg.need_select"), "warning")
            return None
        return self.instance_id

    def effective_version_id(self) -> str:
        """The profile the next launch will resolve (the pointer's target when 修改 set one).

        One accessor for the fact the launch path depends on, so a test can assert what 启动 would
        use without starting a process.
        """
        return self.resolved.version_id if self.resolved is not None else ""

    @staticmethod
    def _open_path(target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def open_instance_folder(self) -> None:
        """Open the instance folder (third-party mods can be dropped in directly)."""
        if self._require_instance() is None:
            return
        target = instance_dir(self.game_dir, self.instance_id)
        self._open_path(target)
        set_app_status(self, tr("instances.msg.folder_opened", str(target)))

    def open_logs_folder(self) -> None:
        if self._require_instance() is None:
            return
        target = self.resolved.launch_dir / "logs"
        self._open_path(target)
        set_app_status(self, tr("instances.detail.msg.logs_opened", str(target)))

    def open_mods_folder(self) -> None:
        if self._require_instance() is None:
            return
        self._open_path(self.resolved.mods_dir)
        set_app_status(self, tr("mods.msg.folder_opened", str(self.resolved.mods_dir)))

    def open_content_folder(self, subdir: str) -> None:
        if self._require_instance() is None:
            return
        target = resolve_content_dir(
            self.resolved.game_dir,
            subdir,
            version_id=self.resolved.id,
            isolated=self.resolved.isolated,
        )
        self._open_path(target)
        set_app_status(self, tr("instances.msg.folder_opened", str(target)))

    def open_saves_folder(self) -> None:
        if self._require_instance() is None:
            return
        target = self.resolved.launch_dir / "saves"
        self._open_path(target)
        set_app_status(self, tr("instances.msg.folder_opened", str(target)))

    def open_crash_viewer(self) -> None:
        """Open the crash report viewer for this instance (or the global game dir)."""
        from gui.crash_viewer import CrashViewerDialog

        base = self.resolved.launch_dir if self.resolved is not None else self.game_dir
        CrashViewerDialog(base, self).exec()

    def rename(self) -> None:
        if self._require_instance() is None:
            return
        old_id = self.instance_id
        new_id, ok = inwindow_dialog.get_text(
            self,
            tr("instances.rename.dialog"),
            tr("instances.rename.prompt"),
            value=old_id,
        )
        new_id = new_id.strip()
        if not ok or not new_id or new_id == old_id:
            return
        try:
            rename_instance(old_id, new_id, self.game_dir)
        except InstancesError as exc:
            set_app_status(self, tr("instances.msg.rename_fail", str(exc)), "error")
            return
        self.instance_id = new_id
        self.reload()
        self.changed.emit()
        set_app_status(self, tr("instances.msg.renamed", old_id, new_id))

    def edit_note(self) -> None:
        if self._require_instance() is None:
            return
        # multiline: a note is free text. The old getMultiLineText() returned "" for an emptied box
        # with ok=True, which clears the note - get_text() keeps that.
        text, ok = inwindow_dialog.get_text(
            self,
            tr("instances.note"),
            tr("instances.note.prompt"),
            value=self.instance.note if self.instance else "",
            multiline=True,
        )
        if not ok:
            return
        try:
            update_instance_note(self.instance_id, text, self.game_dir)
        except InstancesError as exc:
            set_app_status(self, tr("instances.msg.note_fail", str(exc)), "error")
            return
        self.reload()
        self.changed.emit()
        set_app_status(self, tr("instances.msg.note_saved", self.instance_id))

    def export(self) -> None:
        """导出为 zip: ask where with the native dialog, then hand the work to a task."""
        if self._require_instance() is None:
            return
        instance_id = self.instance_id
        dest, _filter = QFileDialog.getSaveFileName(
            self,
            tr("instances.detail.nav.export"),
            instance_id + ".zip",
            tr("instances.detail.export.filter"),
        )
        if not dest:
            return
        path = Path(dest)
        if path.suffix.lower() != ".zip":
            path = path.with_name(path.name + ".zip")
        self.export_to(path)

    def export_to(self, dest: Path) -> None:
        """Start one export into ``dest``: a task on the download page, with its real byte count."""
        instance_id = self.instance_id
        if instance_id is None:
            return
        if self._export_task is not None and self._export_task.is_running():
            return  # one export at a time; the running row owns 取消
        center = task_center_of(self)
        self._export_dest = Path(dest)
        self._export_stop = threading.Event()
        self._export_rate = RateTracker()
        self._export_bridge = ProgressBridge()
        self._export_bridge.progress.connect(self._on_export_progress)
        self._export_task = (
            center.add_task(
                "tasks.title.export",
                instance_id,
                kind="export",
                cancel=self._cancel_export,
            )
            if center is not None
            else None
        )
        set_app_status(self, tr("instances.detail.export.running", str(self._export_dest)))
        bridge = self._export_bridge

        def report(done: int, total: int) -> None:
            """Worker-thread hook: one queued signal per call, never a widget touch from here."""
            bridge((done, total))

        run_in_background(
            partial(
                export_instance,
                instance_id,
                self._export_dest,
                self.game_dir,
                on_progress=report,
                should_stop=self._export_stop.is_set,
            ),
            on_result=self._on_exported,
            on_error=self._on_export_failed,
            on_finished=self._on_export_finished,
        )

    def _on_export_progress(self, payload) -> None:
        """The worker's ``(done, total)`` pair, with the rate the tracker measured between them."""
        task = self._export_task
        rate_tracker = self._export_rate
        if task is None or rate_tracker is None:
            return
        try:
            done, total = payload
            done_bytes, total_bytes = int(done), int(total)
        except (TypeError, ValueError):
            return
        rate_tracker.set_total(total_bytes)
        rate, _eta = rate_tracker.update(done_bytes)
        task.set_progress(done_bytes, total_bytes, rate)

    def _cancel_export(self, task) -> None:
        """The row's 取消: ask the exporter to stop at its next file, and say so at once."""
        if self._export_stop is not None:
            self._export_stop.set()
        set_app_status(self, tr("tasks.status.cancelled", task.title()))

    def _on_exported(self, path) -> None:
        task, self._export_task = self._export_task, None
        if task is not None:
            task.finish()
        try:
            size = Path(path).stat().st_size
        except OSError:
            size = 0
        set_app_status(
            self, tr("instances.detail.export.done", str(path), human_size(size))
        )

    def _on_export_failed(self, message: str) -> None:
        task, self._export_task = self._export_task, None
        if task is not None and task.state == CANCELLED:
            # The user stopped it: the export raising on purpose is not a failure to report.
            set_app_status(self, tr("tasks.status.cancelled", task.title()))
            return
        if task is not None:
            task.fail(message)
        set_app_status(self, tr("instances.msg.export_fail", message), "error")

    def _on_export_finished(self) -> None:
        """The worker is gone: drop the bridge so a late queued tick cannot touch it."""
        self._export_bridge = None
        self._export_stop = None

    # ---------- 导出: running ----------

    def export_pack(self) -> None:
        """开始导出: write the pack where the remembered folder says, else ask once."""
        if self._require_instance() is None:
            return
        if self._export_running():
            self._warn_export_running()
            return
        if not self._export_selected_files():
            self._sync_export_summary()
            set_app_status(self, tr("instances.detail.export.pack.summary.none"), "warning")
            return
        fmt = self._pack_format()
        dest: Path | None = None
        if self._export_dest is not None and self._export_dest.is_dir():
            dest = self._export_dest / self._suggested_pack_name(fmt)
            if dest.exists():
                accepted = inwindow_dialog.confirm(
                    self,
                    tr("instances.detail.export.overwrite.title"),
                    tr("instances.detail.export.overwrite.body", str(dest)),
                    accept_text=tr("instances.detail.export.overwrite.accept"),
                )
                if accepted is not inwindow_dialog.Outcome.ACCEPTED:
                    return
        else:
            suffix = ".mrpack" if fmt == FORMAT_MODRINTH else ".zip"
            filter_key = (
                "instances.detail.export.pack.filter.modrinth"
                if fmt == FORMAT_MODRINTH
                else "instances.detail.export.pack.filter.curseforge"
            )
            chosen, _selected = QFileDialog.getSaveFileName(
                self,
                tr("instances.detail.export.pack.title"),
                self._suggested_pack_name(fmt),
                tr(filter_key),
            )
            if not chosen:
                return
            dest = Path(chosen)
            if dest.suffix.lower() != suffix:
                dest = dest.with_name(dest.name + suffix)
        self._remember_export_folder(dest.parent)
        self.export_pack_to(dest, fmt=fmt)

    def export_pack_to(
        self,
        dest: Path,
        *,
        fmt: str | None = None,
        name: str | None = None,
        version: str | None = None,
        categories: frozenset[str] | None = None,
        embed_files: bool | None = None,
        files: frozenset[str] | None = None,
    ) -> None:
        """Start one pack export into ``dest``: worker thread, task row and inline progress.

        ``categories``/``files`` exist for callers that want a different selection than the form's;
        the default is the page's own file-level selection. Passing categories only keeps the old
        category-level meaning (every file of those categories), which is what an existing caller of
        this method expects.
        """
        instance_id = self.instance_id
        if instance_id is None or self.resolved is None:
            return
        if self._export_running():
            self._warn_export_running()
            return  # one pack export at a time; the running row owns 取消
        chosen = fmt or self._pack_format()
        plan_entries = (
            self._export_plan.all_entries if self._export_plan is not None else ()
        )
        selected_files = (
            self._export_selected_files() if files is None else frozenset(files)
        )
        if categories is None:
            if files is None:
                selected = self._export_selection()
            else:
                selected = frozenset(
                    entry.category
                    for entry in plan_entries
                    if entry.relative in selected_files
                )
        else:
            selected = frozenset(categories)
            if files is None:
                selected_files = frozenset(
                    entry.relative
                    for entry in plan_entries
                    if entry.category in selected
                )
        embed = self._embed_files(chosen) if embed_files is None else bool(embed_files)
        pack_name = self.export_pack_name() if name is None else name
        pack_version = self.export_pack_version() if version is None else version
        center = task_center_of(self)
        self._pack_fmt = chosen
        self._pack_embed = embed
        self._pack_dest = Path(dest)
        self._pack_stop = threading.Event()
        self._pack_rate = RateTracker()
        self._pack_bridge = ProgressBridge()
        self._pack_bridge.progress.connect(self._on_pack_progress)
        self._pack_task = (
            center.add_task(
                "tasks.title.export",
                instance_id,
                kind="export",
                cancel=self._cancel_pack_export,
            )
            if center is not None
            else None
        )
        self.export_pack_button.setEnabled(False)
        self.export_pack_format.setEnabled(False)
        self.export_open_folder_visible = False
        self.export_pack_open_button.setVisible(False)
        self.export_pack_result.setVisible(False)
        self.export_pack_state.setText(
            tr(
                "instances.detail.export.pack.state.match.curseforge"
                if chosen == FORMAT_CURSEFORGE
                else "instances.detail.export.pack.state.hash"
            )
        )
        self.export_pack_state.setVisible(True)
        self.export_pack_progress_bar.setRange(0, 0)
        self.export_pack_progress_text.setVisible(False)
        self.export_pack_progress_row.setVisible(True)
        self.export_pack_progress_container.setVisible(True)
        self.export_pack_cancel_button.setEnabled(True)
        set_app_status(self, tr("instances.detail.export.running", str(self._pack_dest)))
        bridge = self._pack_bridge
        run_in_background(
            partial(
                export_modpack,
                instance_id,
                self._pack_dest,
                self.game_dir,
                fmt=chosen,
                name=pack_name,
                version=pack_version,
                categories=selected,
                files=selected_files,
                embed_files=embed,
                on_progress=bridge,
                should_stop=self._pack_stop.is_set,
            ),
            on_result=self._on_pack_exported,
            on_error=self._on_pack_export_failed,
            on_finished=self._on_pack_export_finished,
        )

    def _on_pack_progress(self, progress) -> None:
        """One export tick: the inline row and the task list are fed from the same numbers."""
        from launcher.modpack import FORMAT_CURSEFORGE, PHASE_MATCH, PHASE_WRITE

        task = self._pack_task
        rate_tracker = self._pack_rate
        if task is None or rate_tracker is None:
            return
        phase = str(getattr(progress, "phase", "") or "")
        done_bytes = int(getattr(progress, "done_bytes", 0) or 0)
        total_bytes = int(getattr(progress, "total_bytes", 0) or 0)
        done_files = int(getattr(progress, "done_files", 0) or 0)
        total_files = int(getattr(progress, "total_files", 0) or 0)
        if phase == PHASE_WRITE:
            if total_bytes:
                self.export_pack_progress_bar.setRange(0, 1000)
                self.export_pack_progress_bar.setValue(
                    max(0, min(1000, round(done_bytes * 1000 / total_bytes)))
                )
                self.export_pack_progress_text.setVisible(True)
            self.export_pack_state.setText(
                tr(
                    "instances.detail.export.pack.state.write",
                    done_files,
                    total_files,
                )
            )
        elif phase == PHASE_MATCH:
            self.export_pack_progress_bar.setRange(0, 0)
            self.export_pack_progress_text.setVisible(False)
            self.export_pack_state.setText(
                tr(
                    "instances.detail.export.pack.state.match.curseforge"
                    if self._pack_fmt == FORMAT_CURSEFORGE
                    else "instances.detail.export.pack.state.match.modrinth"
                )
            )
        else:
            # Hash phase, or the first tick before a phase is named: an indeterminate bar is the
            # honest shape while the total is not yet meaningful.
            self.export_pack_progress_bar.setRange(0, 0)
            self.export_pack_progress_text.setVisible(False)
            self.export_pack_state.setText(tr("instances.detail.export.pack.state.hash"))
        rate_tracker.set_total(total_bytes)
        rate, _eta = rate_tracker.update(done_bytes)
        task.set_progress(done_bytes, total_bytes, rate)

    def cancel_export_pack(self) -> None:
        """The inline 取消: cancel the task, which is what flips its state and asks us to stop.

        The state has to change through :meth:`gui.tasks.Task.cancel` (not by setting the stop flag
        directly): the failure handler distinguishes "the user stopped it" from "it broke" by that
        state, and a directly-set flag would leave the row running until it failed.
        """
        task = self._pack_task
        if task is not None:
            task.cancel()
        elif self._pack_stop is not None:
            self._pack_stop.set()

    def _cancel_pack_export(self, task) -> None:
        if self._pack_stop is not None:
            self._pack_stop.set()
        self.export_pack_cancel_button.setEnabled(False)
        if task is not None:
            set_app_status(self, tr("tasks.status.cancelled", task.title()))
            if self.export_pack_state.isVisible():
                self.export_pack_state.setText(tr("instances.detail.modify.cancelling"))

    def _hide_pack_progress(self) -> None:
        self.export_pack_state.setVisible(False)
        self.export_pack_progress_container.setVisible(False)

    def _on_pack_exported(self, result) -> None:
        task, self._pack_task = self._pack_task, None
        self._pack_fmt = None
        if task is not None:
            task.finish()
        self._hide_pack_progress()
        self.export_pack_button.setEnabled(True)
        self.export_pack_format.setEnabled(True)
        path = Path(result.path)
        self._pack_last = path
        self._remember_export_folder(path.parent)
        self.export_pack_open_button.setVisible(True)
        lines = [
            str(path),
            tr(
                "instances.detail.export.pack.report",
                result.files,
                result.overrides,
            ),
        ]
        if getattr(result, "embedded", False):
            lines.append(tr("instances.detail.export.pack.report.embedded"))
        if getattr(result, "missing", 0):
            # Ticked, but gone from disk by the time the export ran: the pack is still valid, and
            # saying how many were skipped is the difference between "it worked" and "where is it?".
            lines.append(
                tr("instances.detail.export.pack.report.skip", int(result.missing))
            )
        if result.degraded:
            lines.append(tr("instances.detail.export.pack.offline"))
        self.export_pack_result.setText("\n".join(lines))
        self.export_pack_result.setVisible(True)
        set_app_status(
            self, tr("instances.detail.export.done", str(path), human_size(result.size))
        )

    def _on_pack_export_failed(self, message: str) -> None:
        task, self._pack_task = self._pack_task, None
        self._pack_fmt = None
        self._hide_pack_progress()
        self.export_pack_button.setEnabled(True)
        self.export_pack_format.setEnabled(True)
        if task is not None and task.state == CANCELLED:
            # The user stopped it: the exporter raising on purpose is not a failure to report.
            self.export_pack_state.setText(tr("instances.detail.export.pack.cancelled"))
            self.export_pack_state.setVisible(True)
            set_app_status(self, tr("tasks.status.cancelled", task.title()))
            return
        if task is not None:
            task.fail(message)
        text = tr("instances.msg.export_fail", message)
        self.export_pack_state.setText(text)
        self.export_pack_state.setVisible(True)
        set_app_status(self, text, "error")

    def _on_pack_export_finished(self) -> None:
        """The worker is gone: drop the bridge so a late queued tick cannot touch it."""
        self._pack_bridge = None
        self._pack_stop = None

    def _forget_exported_pack(self) -> None:
        """A different instance's archive must not stay on screen (the path would be a lie)."""
        self._pack_last = None
        self.export_pack_result.setVisible(False)
        self.export_pack_result.setText("")
        self.export_pack_open_button.setVisible(False)

    def open_exported_pack_folder(self) -> None:
        """打开所在文件夹: reveal the archive this page just wrote."""
        target = self._pack_last
        if target is None:
            return
        folder = target.parent
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            set_app_status(
                self, tr("instances.detail.diagnosis.open_failed", str(folder)), "error"
            )

    def delete(self) -> None:
        if self._require_instance() is None:
            return
        instance_id = self.instance_id
        message = tr("instances.delete.msg", instance_id)
        # A version other profiles inherit from cannot be removed without breaking them:
        # say so before the confirmation, not after the loss.
        from launcher.install import find_version_dependents

        try:
            dependents = find_version_dependents(self.game_dir, instance_id)
        except OSError as exc:
            set_app_status(self, tr("instances.msg.delete_fail", str(exc)), "error")
            return
        if dependents:
            message += "\n\n" + tr("instances.detail.delete.dependents", ", ".join(dependents))
        # No default_yes: delete_instance() cannot be undone, so the safe answer stays the default
        # one, exactly as the old box's "No" default button did.
        if not inwindow_dialog.question(
            self,
            tr("instances.delete.dialog"),
            message,
        ):
            return
        try:
            delete_instance(instance_id, self.game_dir, confirmed_dependents=dependents)
        except (InstancesError, OSError) as exc:
            set_app_status(self, tr("instances.msg.delete_fail", str(exc)), "error")
            return
        self.instance_id = None
        self.instance = None
        self.resolved = None
        self.deleted.emit(instance_id)

    # ---------- isolation ----------

    def _on_isolation_changed(self, _index: int) -> None:
        if self._filling or self.instance is None or self._isolation_warned:
            return
        if self.isolation_combo.currentData() == self.instance.isolated:
            return
        if not inwindow_dialog.question(
            self,
            tr("instances.detail.settings.isolation.title"),
            tr("instances.detail.settings.isolation.msg"),
        ):
            self._isolation_warned = True
            return
        self._filling = True
        try:
            index = self.isolation_combo.findData(self.instance.isolated)
            self.isolation_combo.setCurrentIndex(max(index, 0))
        finally:
            self._filling = False

    def enable_isolation(self) -> None:
        """One-click isolation for a shared instance: never moves any file."""
        if self._require_instance() is None:
            return
        instance_id = self.instance_id
        try:
            update_instance(instance_id, game_dir=self.game_dir, isolated=ISOLATION_ON)
        except InstancesError as exc:
            set_app_status(self, tr("instances.detail.share.fail", str(exc)), "error")
            return
        self.reload()
        self.changed.emit()
        set_app_status(
            self,
            tr("instances.detail.share.enabled", str(instance_dir(self.game_dir, instance_id))),
        )

    # ---------- settings ----------

    def _browse_java(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self, tr("instances.detail.settings.browse_java"), self.java_edit.text()
        )
        if chosen:
            self.java_edit.setText(chosen)

    def _save_settings(self) -> None:
        if self._require_instance() is None:
            return
        instance_id = self.instance_id
        isolated = self.isolation_combo.currentData()
        try:
            set_instance_settings(
                instance_id,
                game_dir=self.game_dir,
                java="" if self.java_follow_check.isChecked() else self.java_edit.text().strip(),
                memory_gb=(
                    None if self.memory_follow_check.isChecked() else float(self.memory_spin.value())
                ),
                jvm_args=self.jvm_args_edit.text().strip(),
                game_args=self.game_args_edit.text().strip(),
                server=self.server_edit.text().strip(),
            )
            if self.instance is not None and isolated != self.instance.isolated:
                update_instance(instance_id, game_dir=self.game_dir, isolated=isolated)
        except InstancesError as exc:
            set_app_status(self, tr("instances.detail.settings.fail", str(exc)), "error")
            return
        self.reload()
        self.changed.emit()
        set_app_status(self, tr("instances.detail.settings.saved", instance_id))

    def _reset_settings(self) -> None:
        if self._require_instance() is None:
            return
        instance_id = self.instance_id
        if not inwindow_dialog.question(
            self,
            tr("instances.detail.settings.reset.title"),
            tr("instances.detail.settings.reset.msg", instance_id),
        ):
            return
        try:
            reset_instance_settings(instance_id, self.game_dir)
        except InstancesError as exc:
            set_app_status(self, tr("instances.detail.settings.fail", str(exc)), "error")
            return
        self._isolation_warned = False
        self.reload()
        self.changed.emit()
        set_app_status(self, tr("instances.detail.settings.reset.done", instance_id))

    def _selected_row(self, list_widget: _ContentList, rows: list[_ContentRow]) -> _ContentRow | None:
        """The card the keyboard or the mouse selected, or None when nothing is selected.

        The list's current row is the selection: a card cannot hold the selection itself without
        becoming a focus stop of its own (sixty mods would then be sixty Tab stops). The row's ``key``
        is the untouched on-disk name, so a delete never resolves a name through display stripping.
        """
        index = list_widget.currentRow()
        if 0 <= index < len(rows):
            return rows[index]
        return None

    # ---------- online identity ----------

    def _game_version(self) -> str:
        """The Minecraft version the instance runs, or "" when the profile cannot be read."""
        if self.resolved is None:
            return ""
        try:
            return profile_identity(self.resolved.game_dir, self.effective_version_id()).minecraft
        except Exception:  # noqa: BLE001 - recognition is optional; a broken profile just means ""
            return ""

    def _all_rows(self):
        yield from self.mods_rows
        for rows in self.content_rows.values():
            yield from rows
        yield from self.saves_rows

    def _request_identity(
        self,
        key: str,
        *,
        name: str,
        modid: str,
        kind: str,
        loader: str = "",
        path: Path | str | None = None,
    ) -> None:
        """Queue one lookup unless it is already known or already queued (and the switch is on)."""
        if not online_identity_enabled() or not identity.is_enabled() or self.resolved is None:
            return
        if key in self._identity_cache or key in self._identity_pending:
            return
        request = identity.LookupRequest(
            key=key,
            name=name,
            modid=modid,
            kind=kind,
            game_version=self._game_version(),
            loader=loader,
            # The file itself, when the row knows it: a hash match names the project exactly, where the
            # search below can match the wrong project or none at all after a rename.
            path=str(path) if path else "",
        )
        self._identity_pending.add(key)
        if not self._identity_queue.submit(request, self._identity_arrived):
            self._identity_pending.discard(key)

    def _identity_arrived(self, request: identity.LookupRequest, result: object) -> None:
        """Worker-thread callback: hop to the widget thread with a signal, never touch a widget here."""
        self.identity_ready.emit(request.key, result)

    def _on_identity_ready(self, key: str, result: object) -> None:
        self._identity_pending.discard(key)
        if self.resolved is None:
            return
        value = result if isinstance(result, identity.Identity) else None
        self._identity_cache[key] = value
        for row in self._all_rows():
            if row.key == key:
                self._apply_identity(row, value)
        # The tab counts are a summary of these answers, so they have to move when one arrives -
        # without rebuilding the list the user is reading.
        self._refresh_tab_counts(key)

    def _refresh_tab_counts(self, key: str) -> None:
        """Update the 全部/可更新 numbers after a late identity; refill only when that is the tab shown."""
        if key.startswith("mod:"):
            if self._mods:
                updates = sum(1 for mod in self._mods if self._mod_updatable(mod))
                self.mods_tabs.set_counts(len(self._mods), updates)
                if self.mods_tabs.mode() == "updates":
                    self._refill_mods()
            return
        for subdir in _CONTENT_SUBDIRS:
            kind = "resourcepack" if subdir == "resourcepacks" else "shader"
            if not key.startswith(kind + ":"):
                continue
            items = self._content_items.get(subdir, [])
            if items:
                updates = sum(1 for item in items if self._content_updatable(subdir, item))
                tabs = self.content_tabs[subdir]
                tabs.set_counts(len(items), updates)
                if tabs.mode() == "updates":
                    self._refill_content(subdir)
            return

    def _apply_identity(self, row: _ContentRow, value: identity.Identity | None) -> None:
        """Paint one row's online half: title/tags/summary, the update marker and the project icon."""
        row.icon_url = value.icon_url if value is not None else ""
        if value is None:
            row.apply(tags=(), description="", badge="", detail=tr("instances.detail.identity.unknown"))
            return
        title = row.title
        chinese = zh_name(value.slug)
        if chinese:
            title = chinese
        elif value.title:
            title = value.title
        updatable = bool(row.installed_version) and value.is_updatable(row.installed_version)
        row.apply(
            title=title,
            tags=value.categories[:2],
            description=value.description,
            detail="",
            badge=tr("instances.detail.badge.update") if updatable else "",
        )
        if value.icon_url:
            self._apply_remote_icon(row, value.icon_url)

    def _apply_remote_icon(self, row: _ContentRow, url: str) -> None:
        """Show the project icon: page cache, then the disk cache (read only), then a download.

        The disk cache is the store :mod:`launcher.net.http_cache` already owns for project icons, so
        a recognized row usually paints its real picture in the same pass that builds it. Only a miss
        starts a worker; the row keeps the neutral cube until the bytes arrive, and that arrival
        repaints this row alone (see :meth:`_on_icon_ready`) so the scroll position and the selection
        survive it.
        """
        if not url or row.artwork_is_local:
            return
        pixmap = self._icon_pixmaps.get(url)
        if pixmap is None:
            data = http_cache.cached_icon_bytes(url)
            if data:
                pixmap = pixmap_from_image_bytes(data)
                if pixmap is None:
                    # Not an image: drop the broken entry so the download can replace it.
                    identity.forget_cached_icon(url)
                else:
                    self._icon_pixmaps[url] = pixmap
        if pixmap is not None:
            row.set_icon_pixmap(pixmap)
            return
        self._request_remote_icon(url)

    def _request_remote_icon(self, url: str) -> None:
        """Download one project icon in the background; identical URLs share one request."""
        if url in self._icon_pending or not online_identity_enabled() or not identity.is_enabled():
            return
        self._icon_pending.add(url)
        run_in_background(
            lambda: http_cache.fetch_icon_bytes(url),
            on_result=lambda data, url=url: self._on_icon_ready(url, data),
            on_error=lambda _message, url=url: self._on_icon_failed(url),
            on_finished=lambda url=url: self._icon_pending.discard(url),
        )

    def _on_icon_failed(self, url: str) -> None:
        """Clear the in-flight mark and try again later; a failed icon must not stay a cube forever."""
        self._icon_pending.discard(url)
        self._icon_retry.failed(url)

    def _on_icon_ready(self, url: str, data: object) -> None:
        """One download arrived: repaint the rows that asked for that URL, and only those rows."""
        try:
            self._icon_pending.discard(url)
            self._icon_retry.succeeded(url)
        except RuntimeError:  # the page was torn down while the worker ran
            return
        if not isinstance(data, (bytes, bytearray)):
            return
        pixmap = pixmap_from_image_bytes(bytes(data))
        if pixmap is None:
            identity.forget_cached_icon(url)
            return
        self._icon_pixmaps[url] = pixmap
        for row in self._all_rows():
            if row.icon_url != url or row.artwork_is_local:
                continue
            try:
                row.set_icon_pixmap(pixmap)
            except RuntimeError:  # the row went away with its list
                continue

    # ---------- mods ----------

    def _reload_mods(self) -> None:
        if self.resolved is None:
            return
        set_app_status(self, tr("instances.mods.loading"))
        run_in_background(
            partial(scan_mods, self.resolved.mods_dir),
            on_result=self._fill_mods,
            on_error=self._on_mods_failed,
        )

    def _on_mods_failed(self, message: str) -> None:
        set_app_status(self, tr("instances.mods.msg.load_fail", message), "error")

    def _fill_mods(self, mods: list) -> None:
        self._mods = mods
        self._set_badge_count("mods", len(mods))
        self._sync_sidebar()
        self._refill_mods()

    @staticmethod
    def _mod_key(mod) -> str:
        """Stable row key for a mod: the file name (with ``.disabled``) is what delete acts on."""
        return "mod:" + mod.file

    def _mod_updatable(self, mod) -> bool:
        if not identity.is_enabled():
            return False
        value = self._identity_cache.get(self._mod_key(mod))
        return bool(value is not None and value.is_updatable(mod.version))

    def _refill_mods(self) -> None:
        want = self.mods_filter.currentData()
        needle = self.mods_search.text().strip().lower()
        show_updates = self.mods_tabs.mode() == "updates"
        shown = []
        for mod in self._mods:
            if want == "enabled" and not mod.enabled:
                continue
            if want == "disabled" and mod.enabled:
                continue
            if needle and needle not in (
                mod.name + " " + mod.mod_id + " " + mod.file
            ).lower():
                continue
            if show_updates and not self._mod_updatable(mod):
                continue
            shown.append(mod)
        self.mods_list.clear_rows()
        self.mods_rows = []
        for mod in shown:
            row = self._make_mod_row(mod)
            self.mods_rows.append(row)
            self.mods_list.add_row(row)
        updates = sum(1 for mod in self._mods if self._mod_updatable(mod))
        self.mods_tabs.set_counts(len(self._mods), updates)
        self.mods_list.setVisible(True)
        if not shown:
            if show_updates and self._mods:
                self.mods_empty.setText(tr("instances.detail.tab.updatable.empty"))
            elif needle or want != "all":
                self.mods_empty.setText(tr("instances.mods.search.none"))
            else:
                self.mods_empty.setText(tr("instances.detail.mods.empty"))
            self.mods_empty.update_for(0)
        else:
            self.mods_empty.setVisible(False)
        if not shown and self._mods:
            set_app_status(self, tr("instances.mods.search.none"))
        else:
            set_app_status(self, tr("instances.mods.count", len(self._mods)))

    def _make_mod_row(self, mod) -> _ContentRow:
        title = zh_name(mod.mod_id) or mod.name
        meta = " · ".join(part for part in (mod.mod_id, mod.version) if part)
        row = _ContentRow(title, key=self._mod_key(mod), meta=meta)
        row.kind = "mod"
        row.installed_version = mod.version
        local_icon = pixmap_from_image_bytes(mod_icon_bytes(mod.path))
        if local_icon is not None:
            row.set_icon_pixmap(local_icon, local=True)
        else:
            row.set_icon_pixmap(None)
        row.add_checkbox(
            mod.enabled,
            lambda checked, mod=mod, row=row: self._toggle_mod(mod, checked, row),
        )
        display = display_file_name(mod.file)
        if display != mod.file:
            row.raw_name = mod.file
        if identity.is_enabled() and row.key in self._identity_cache:
            self._apply_identity(row, self._identity_cache[row.key])
        elif not identity.is_enabled():
            row.apply(detail=tr("instances.detail.identity.off"))
        else:
            self._request_identity(
                row.key,
                name=display_file_name(mod.file),
                modid=mod.mod_id,
                kind="mod",
                loader=mod.loader,
                path=getattr(mod, "path", None),
            )
        return row

    def _toggle_mod(self, mod, want: bool, row: _ContentRow) -> None:
        if mod.enabled == want:
            return
        try:
            set_mod_enabled(mod, want)
        except OSError as exc:
            set_app_status(self, tr("instances.mods.msg.toggle_fail", exc), "error")
            if row.check is not None:
                row.check.blockSignals(True)
                row.check.setChecked(mod.enabled)
                row.check.blockSignals(False)

    def _toggle_current_mod(self) -> None:
        """Space on the mods list: flip the current row, the keyboard route to the checkbox."""
        row = self._selected_row(self.mods_list, self.mods_rows)
        if row is None:
            return
        mod = next((item for item in self._mods if self._mod_key(item) == row.key), None)
        if mod is None or row.check is None:
            return
        row.check.setChecked(not mod.enabled)

    def delete_selected_mods(self) -> None:
        row = self._selected_row(self.mods_list, self.mods_rows)
        if row is None:
            set_app_status(self, tr("instances.mods.msg.need_select"), "warning")
            return
        mod = next((item for item in self._mods if self._mod_key(item) == row.key), None)
        if mod is None:
            return
        files = [mod.file]
        if not inwindow_dialog.question(
            self,
            tr("instances.mods.delete"),
            tr("instances.mods.delete.confirm", len(files)),
        ):
            return
        deleted = 0
        try:
            mod.path.unlink()
            deleted = 1
        except OSError:
            deleted = 0
        set_app_status(self, tr("instances.mods.msg.deleted", deleted))
        self._reload_mods()

    def choose_mod_files(self) -> None:
        """Install mods picked in a file dialog - the keyboard route to what dropping a jar does.

        WCAG 2.5.1 / 2.5.7: dragging must never be the only way to do something. This hands the
        chosen files to :meth:`install_dropped`, so both routes share one implementation, one set of
        status messages and one failure behaviour.
        """
        if self.resolved is None:
            set_app_status(self, tr("instances.mods.hint"))
            return
        chosen, _filter = QFileDialog.getOpenFileNames(
            self, tr("instances.mods.install"), "", "Jar (*.jar)"
        )
        if chosen:
            self.install_dropped([Path(path) for path in chosen])

    def install_dropped(self, jars: list[Path]) -> None:
        if self.resolved is None:
            set_app_status(self, tr("instances.mods.hint"))
            return
        errors = []
        for src in jars:
            try:
                install_mod_file(src, self.resolved.mods_dir)
            except OSError as exc:
                errors.append(str(exc))
        if errors:
            set_app_status(self, tr("instances.mods.msg.import_fail", "; ".join(errors)), "error")
        else:
            set_app_status(
                self, tr("instances.mods.msg.imported", ", ".join(j.name for j in jars))
            )
        self._reload_mods()

    # ---------- resources ----------

    def reload_resources(self) -> None:
        if self.resolved is None:
            return
        resolved = self.resolved
        set_app_status(self, tr("instances.detail.res.loading"))

        def work() -> dict:
            # The game records the enabled packs in the options file of the directory it runs in;
            # for an isolated instance that is the instance folder, otherwise the shared game root.
            enabled = read_enabled_resource_packs(resolved.launch_dir / "options.txt")
            return {
                subdir: scan_content_files(
                    resolve_content_dir(
                        resolved.game_dir,
                        subdir,
                        version_id=resolved.id,
                        isolated=resolved.isolated,
                    ),
                    enabled=enabled if subdir == "resourcepacks" else None,
                )
                for subdir in _CONTENT_SUBDIRS
            }

        run_in_background(work, on_result=self._fill_resources, on_error=self._on_content_failed)

    def _on_content_failed(self, message: str) -> None:
        """Report an unreadable folder in the status line *and* where the list would be.

        A failed read must not look like an empty instance: the list is hidden and the empty-state
        overlay carries the reason until the next successful read restores its normal text.
        """
        text = tr("instances.detail.res.msg.load_fail", message)
        set_app_status(self, text, "error")
        for subdir in _CONTENT_SUBDIRS:
            list_widget = self.content_lists.get(subdir)
            if list_widget is not None:
                list_widget.clear_rows()
            self.content_rows[subdir] = []
            empty = self.content_empty.get(subdir)
            if empty is not None:
                empty.setText(text)
                empty.setVisible(True)

    def _fill_resources(self, payload: dict) -> None:
        for subdir, items in payload.items():
            self._content_items[subdir] = items
            self._refill_content(subdir)
        # Both lists load in one pass (they live on two sibling pages), but the status line must not
        # mix them into one meaningless total: say each count, so either page reads correctly.
        set_app_status(
            self,
            tr(
                "instances.detail.res.counts",
                len(payload.get("resourcepacks", [])),
                len(payload.get("shaderpacks", [])),
            ),
        )

    def _content_updatable(self, subdir: str, item) -> bool:
        if not identity.is_enabled():
            return False
        kind = "resourcepack" if subdir == "resourcepacks" else "shader"
        value = self._identity_cache.get(f"{kind}:{item.name}")
        installed = identity.version_from_filename(item.name)
        return bool(value is not None and value.is_updatable(installed))

    def _refill_content(self, subdir: str) -> None:
        items = self._content_items.get(subdir, [])
        tabs = self.content_tabs[subdir]
        show_updates = tabs.mode() == "updates"
        shown = [
            item for item in items if not show_updates or self._content_updatable(subdir, item)
        ]
        list_widget = self.content_lists[subdir]
        list_widget.clear_rows()
        rows: list[_ContentRow] = []
        for item in shown:
            row = self._make_content_row(subdir, item)
            rows.append(row)
            list_widget.add_row(row)
        self.content_rows[subdir] = rows
        updates = sum(1 for item in items if self._content_updatable(subdir, item))
        tabs.set_counts(len(items), updates)
        list_widget.setVisible(True)
        empty = self.content_empty[subdir]
        empty.setText(self._content_empty_text.get(subdir, empty.text()))
        empty.update_for(len(shown))
        if not shown and show_updates and items:
            empty.setText(tr("instances.detail.tab.updatable.empty"))

    def _make_content_row(self, subdir: str, item) -> _ContentRow:
        kind = "resourcepack" if subdir == "resourcepacks" else "shader"
        display = display_file_name(item.name)
        row = _ContentRow(display, key=f"{kind}:{item.name}", meta=human_size(item.size))
        row.kind = kind
        row.installed_version = identity.version_from_filename(item.name)
        if subdir == "resourcepacks" and item.enabled is not None:
            state = "enabled" if item.enabled else "disabled"
            row.apply(status=tr("instances.detail.res.status." + state))
        local_icon = pixmap_from_image_bytes(pack_icon_bytes(item.path))
        row.set_icon_pixmap(local_icon, local=local_icon is not None)
        if display != item.name:
            row.raw_name = item.name
        if identity.is_enabled() and row.key in self._identity_cache:
            self._apply_identity(row, self._identity_cache[row.key])
        elif not identity.is_enabled():
            row.apply(detail=tr("instances.detail.identity.off"))
        else:
            query = identity.pack_search_name(item.name)
            self._request_identity(
                row.key, name=query, modid="", kind=kind, path=item.path
            )
        return row

    def delete_selected_content(self, subdir: str) -> None:
        if self._require_instance() is None:
            return
        row = self._selected_row(self.content_lists[subdir], self.content_rows[subdir])
        if row is None:
            set_app_status(self, tr("instances.detail.res.msg.need_select"), "warning")
            return
        names = [row.key.split(":", 1)[1]]
        # A destructive question: Enter must keep the safe answer, so the default is the cancel
        # button and only an explicit click on 删除所选 removes anything.
        outcome = inwindow_dialog.confirm(
            self,
            tr("instances.mods.delete"),
            tr("instances.detail.res.delete.confirm", len(names)),
            accept_text=tr("instances.mods.delete"),
            reject_text=tr("dialog.cancel"),
            default=inwindow_dialog.Outcome.REJECTED,
            severity="critical",
        )
        if outcome is not inwindow_dialog.Outcome.ACCEPTED:
            return
        resolved = self.resolved

        def work() -> int:
            return sum(_delete_content_file(resolved, subdir, name) for name in names)

        run_in_background(
            work,
            on_result=self._on_content_deleted,
            on_error=self._on_content_delete_failed,
        )

    def _on_content_deleted(self, deleted: int) -> None:
        self.reload_resources()
        set_app_status(self, tr("instances.detail.res.msg.deleted", deleted))

    def _on_content_delete_failed(self, message: str) -> None:
        set_app_status(self, tr("instances.detail.res.msg.delete_fail", message), "error")

    # ---------- saves ----------

    def reload_saves(self) -> None:
        if self.resolved is None:
            return
        target = self.resolved.launch_dir / "saves"
        set_app_status(self, tr("instances.detail.saves.loading"))

        run_in_background(
            partial(scan_saves, target),
            on_result=self._fill_saves,
            on_error=self._on_saves_failed,
        )

    def _on_saves_failed(self, message: str) -> None:
        text = tr("instances.detail.saves.msg.load_fail", message)
        set_app_status(self, text, "error")
        self.saves_list.clear_rows()
        self.saves_rows = []
        self.saves_empty.setText(text)
        self.saves_empty.setVisible(True)

    def _fill_saves(self, saves: list) -> None:
        self._saves = saves
        self._set_badge_count("saves", len(saves))
        self._sync_sidebar()
        self.saves_list.clear_rows()
        self.saves_rows = []
        for save in saves:
            row = self._make_save_row(save)
            self.saves_rows.append(row)
            self.saves_list.add_row(row)
        self.saves_list.setVisible(True)
        self.saves_empty.setText(self.saves_empty_text)
        self.saves_empty.update_for(len(saves))
        set_app_status(self, tr("instances.detail.saves.count", len(saves)))

    def _make_save_row(self, save) -> _ContentRow:
        row = _ContentRow(save.world_name, key=save.folder, detail=self._save_detail(save))
        row.kind = "save"
        row.set_icon_pixmap(pixmap_from_image_bytes(save.icon), local=save.icon is not None)
        if save.world_name != save.folder:
            # The folder is what delete/backup act on, so keep it discoverable when level.dat
            # renamed the world away from it.
            row.setToolTip(row.toolTip() + "\n" + save.folder)
        return row

    @staticmethod
    def _save_detail(save) -> str:
        """The second line: when the world was created, when it was last written, and its size."""
        created = format_day(save.created) if save.created else ""
        modified = format_day(save.modified)
        if created:
            times = tr("instances.detail.saves.times", created, modified)
        else:
            times = tr("instances.detail.saves.modified", modified)
        return times + " · " + human_size(save.size)

    def _selected_save_folders(self) -> list[str]:
        row = self._selected_row(self.saves_list, self.saves_rows)
        return [row.key] if row is not None else []

    def delete_selected_saves(self) -> None:
        if self._require_instance() is None:
            return
        folders = self._selected_save_folders()
        if not folders:
            set_app_status(self, tr("instances.detail.saves.msg.need_select"), "warning")
            return
        outcome = inwindow_dialog.confirm(
            self,
            tr("instances.detail.saves.delete.title"),
            tr("instances.detail.saves.delete.confirm", len(folders)),
            accept_text=tr("instances.mods.delete"),
            reject_text=tr("dialog.cancel"),
            default=inwindow_dialog.Outcome.REJECTED,
            severity="critical",
        )
        if outcome is not inwindow_dialog.Outcome.ACCEPTED:
            return
        base = self.resolved.launch_dir / "saves"

        def work() -> tuple[int, str]:
            deleted = 0
            errors: list[str] = []
            for folder in folders:
                try:
                    shutil.rmtree(base / folder)
                    deleted += 1
                except OSError as exc:
                    errors.append(f"{folder}: {exc}")
            return deleted, "; ".join(errors)

        run_in_background(
            work,
            on_result=self._on_saves_deleted,
            on_error=self._on_saves_delete_failed,
        )

    def _on_saves_deleted(self, result: tuple[int, str]) -> None:
        deleted, errors = result
        self.reload_saves()
        if errors:
            set_app_status(self, tr("instances.detail.saves.msg.delete_fail", errors), "error")
        else:
            set_app_status(self, tr("instances.detail.saves.msg.deleted", deleted))

    def _on_saves_delete_failed(self, message: str) -> None:
        set_app_status(self, tr("instances.detail.saves.msg.delete_fail", message), "error")

    def backup_selected_save(self) -> None:
        """Zip one selected world, after asking where the archive should go."""
        if self._require_instance() is None:
            return
        folders = self._selected_save_folders()
        if len(folders) != 1:
            set_app_status(self, tr("instances.detail.saves.backup.need_one"), "warning")
            return
        folder = folders[0]
        saved_dir = self.resolved.launch_dir / "saves"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        destination, _filter = QFileDialog.getSaveFileName(
            self,
            tr("instances.detail.saves.backup.title"),
            str(saved_dir / f"{folder}-{stamp}.zip"),
            "Zip (*.zip)",
        )
        if not destination:
            return
        set_app_status(self, tr("instances.detail.saves.msg.backing_up", folder))
        run_in_background(
            partial(backup_save, saved_dir / folder, Path(destination)),
            on_result=self._on_save_backed_up,
            on_error=self._on_save_backup_failed,
        )

    def _on_save_backed_up(self, path) -> None:
        set_app_status(self, tr("instances.detail.saves.msg.backed_up", str(path)))

    def _on_save_backup_failed(self, message: str) -> None:
        set_app_status(self, tr("instances.detail.saves.msg.backup_fail", message), "error")

    # ---------- launch ----------

    def _on_launch_clicked(self, _checked: bool = False) -> None:
        """A real button click: classify it, then take the same path as every other entry."""
        self.launch(trigger_source_for_click(self.launch_button))

    def launch(self, trigger_source: TriggerSource | str = TriggerSource.UNKNOWN) -> None:
        if self._require_instance() is None:
            return
        instance_id = self.instance_id
        cfg, _ = config.load()
        if not cfg.selected_account:
            from launcher.config import offline_mode_allowed

            if not offline_mode_allowed():
                set_app_status(self, tr("launch.msg.offline_locked"), "warning")
                return
        resolved = self.resolved
        if resolved is None:
            set_app_status(self, tr("instances.msg.need_select"), "warning")
            return
        disable_keeping_focus(self.launch_button)
        set_app_status(self, tr("instances.msg.preparing", instance_id))

        prepare_launch_accessibility(
            parent=self.window(),
            instance_id=instance_id,
            game_dir=resolved.game_dir,
            launch_dir=resolved.launch_dir,
            trigger_source=trigger_source,
            launch_button=self.launch_button,
            on_continue=lambda: self._launch_now(instance_id, cfg, resolved),
        )

    def _launch_now(self, instance_id: str, cfg, resolved) -> None:
        """The actual launch worker, reached only through the single pre-launch accessibility gate."""
        def do_prepare() -> object:
            try:
                resolved.validate_launch_version()
                version_id = resolved.version_id
                account = resolve_launch_account(AccountStore(), cfg.selected_account, None)
                prepared = prepare_launch(
                    version_id,
                    game_dir=resolved.game_dir,
                    cache_dir=paths.launcher_dir() / "cache",
                    account=account,
                    memory_gb=resolved.memory_gb,
                    language=cfg.game_language or None,
                    launch_dir=resolved.launch_dir,
                    java_path=resolved.java_path,
                    jvm_args=resolved.jvm_args or None,
                    game_args=resolved.game_args,
                )
                return ("ok", prepared, resolved)
            except Exception as exc:  # noqa: BLE001 - reported as a launch failure
                return ("error", str(exc))

        run_in_background(
            do_prepare,
            on_result=self._on_prepared,
            on_finished=self._on_launch_finished,
        )

    def _on_launch_finished(self) -> None:
        self.launch_button.setEnabled(True)

    def _on_prepared(self, result) -> None:
        kind = result[0]
        if kind == "error":
            text = tr("instances.msg.launch_fail", str(result[1]))
            set_app_status(self, text, "error")
            show_fatal(self, text)  # fatal error dialog
            return
        _kind, prepared, resolved = result
        version_id = prepared.version.id
        command = prepared.command
        set_app_status(self, tr("instances.msg.running", prepared.version.id, str(command.cwd)))

        # After-launch behavior (keep / hide / exit) via a signal bridge.
        cfg2, _ = config.load()
        start_bridge = ProgressBridge()
        if cfg2.after_launch_behavior != "keep":
            start_bridge.progress.connect(self._on_game_started)

        def do_run() -> object:
            started = time.time()
            run = run_process(
                command.argv,
                command.cwd,
                on_started=start_bridge if cfg2.after_launch_behavior != "keep" else None,
                capture_tail=True,  # keeps the last lines when the game dies before logging
            )
            crashes = find_new_crash_reports(command.cwd, started)
            return run, crashes, started, version_id, resolved

        run_in_background(
            do_run,
            on_result=self._on_exit,
            on_error=self._on_run_failed,
        )

    def _on_run_failed(self, message: str) -> None:
        text = tr("instances.msg.run_error", message)
        set_app_status(self, text, "error")
        show_fatal(self, text)

    def _on_exit(self, result) -> None:
        run, crashes, started, version_id, resolved = result
        code = getattr(run, "exit_code", run)
        tail = list(getattr(run, "tail", ()) or ())
        message = tr("launch.msg.exit", code)
        if crashes:
            message += tr("launch.msg.crash", len(crashes))
        set_app_status(self, message)
        self._diagnose(code, tail, started, version_id, resolved)

    def _diagnose(self, code, tail, started, version_id, resolved) -> None:
        """Run the knowledge base for a finished launch and show the diagnosis overlay."""
        cfg, _ = config.load()
        if not cfg.auto_crash_analysis:
            return
        from gui.dialogs.crash_dialog import context_for_launch, diagnose_after_exit

        context = context_for_launch(
            version_id=version_id,
            game_dir=resolved.game_dir,
            launch_dir=resolved.launch_dir,
            exit_code=code,
            started=started,
            tail=tail,
            instance=resolved,
        )
        from launcher.launch.runner import save_captured_output

        captured = save_captured_output(resolved.launch_dir, tail)
        game_log = resolved.launch_dir / "logs" / "latest.log"
        dialog = diagnose_after_exit(
            self.window(),
            context,
            log_path=captured or (game_log if game_log.exists() else None),
        )
        if dialog is not None:
            # Remember it inside the instance so the diagnostics tab can show it later
            from gui.dialogs.crash_dialog import record_diagnosis

            record_diagnosis(instance_dir(resolved.game_dir, resolved.id), dialog.diagnosis)

    def _on_game_started(self, _value=None) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        cfg, _ = config.load()
        if cfg.trim_memory_on_launch:
            from launcher.launch.memory import trim_working_set

            trim_working_set()
        set_app_status(self, tr("launch.msg.auto_closing"))
        if cfg.after_launch_behavior == "keep":
            return
        if cfg.after_launch_behavior == "hide":
            # Hide the window but keep the launcher running in the background.
            self.window().hide()
            return
        # Exit: hide first so no stale window remains while the app quits.
        self.window().hide()
        QTimer.singleShot(600, QApplication.instance().quit)


class InstanceDetailPage(QWidget):
    """Full-page host for :class:`InstanceDetail`, with the exit back to the instance grid.

    The instances page owns both this page and the card grid in one internal QStackedWidget. Keeping the
    back control here means the detail page can be reached from anywhere (the card grid, the launch page
    or the versions page) without making the main sidebar grow a ninth entry.
    """

    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("instanceDetailPage")
        layout = QVBoxLayout(self)
        style_page_layout(layout)
        layout.setSpacing(8)

        self.back_button = QPushButton("← " + tr("instances.detail.back"), self)
        self.back_button.setObjectName("backButton")
        self.back_button.setAccessibleName(tr("instances.detail.back"))
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(lambda: self.back_requested.emit())

        self.detail = InstanceDetail(self)
        self.no_selection = QLabel(tr("instances.select.hint"), self)
        self.no_selection.setObjectName("emptyState")
        self.no_selection.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.no_selection.setWordWrap(True)
        self.detail_stack = QStackedWidget(self)
        self.detail_stack.addWidget(self.detail)
        self.detail_stack.addWidget(self.no_selection)

        layout.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.detail_stack, 1)

    def set_instance(self, instance_id: str | None) -> None:
        """Load one instance, or show the empty hint when there is none."""
        if instance_id is None:
            self.detail_stack.setCurrentWidget(self.no_selection)
            self.detail.set_instance(None)
            return
        self.detail_stack.setCurrentWidget(self.detail)
        self.detail.set_instance(instance_id)

    def set_back_origin(self, origin: str) -> None:
        """Name the page the back control leads to: the card grid, or the launch page."""
        key = "instances.detail.back.launch" if origin == "launch" else "instances.detail.back"
        self.back_button.setText("← " + tr(key))
        self.back_button.setAccessibleName(tr(key))

    def focus_back_button(self) -> None:
        """Keyboard users land on the way back, not on a card that is now hidden."""
        self.back_button.setFocus(Qt.FocusReason.OtherFocusReason)
