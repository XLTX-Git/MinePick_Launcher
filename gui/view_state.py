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

"""Per-view UI state: table column widths survive a restart."""

from __future__ import annotations

from PySide6.QtCore import QSettings

from launcher import paths

STATE_FILENAME = "ui_state.ini"


def _settings() -> QSettings:
    return QSettings(str(paths.launcher_dir() / STATE_FILENAME), QSettings.Format.IniFormat)


def remember_column_widths(view, key: str) -> None:
    """Restore this table's saved column widths and store them again when they change.

    ``QHeaderView::saveState`` carries more than widths: it also stores the sort indicator (its
    section, its order and whether it is shown). Restoring it therefore re-showed a sort chevron on
    a table that had deliberately turned sorting off - the mods table - whenever the ``ui_state.ini``
    had been written while sorting was still on. Widths are what this function is for, so the
    widget's own indicator decision is captured and put back after the restore.
    """
    header = view.horizontalHeader()
    indicator_shown = header.isSortIndicatorShown()
    settings = _settings()
    saved = settings.value(f"columns/{key}")
    if saved is not None:
        try:
            header.restoreState(saved)
        except (TypeError, ValueError):
            pass  # stale state from an older column layout: keep the defaults
        header.setSortIndicatorShown(indicator_shown)
    header.sectionResized.connect(
        lambda *_: settings.setValue(f"columns/{key}", header.saveState())
    )


def apply_current_sort(view, model) -> None:
    """Re-apply the header's sort indicator after the rows were rebuilt."""
    header = view.horizontalHeader()
    section = header.sortIndicatorSection()
    if section >= 0 and header.isSortIndicatorShown():
        model.sort(section, header.sortIndicatorOrder())

def remember_index(key: str, index: int) -> None:
    """Store a small integer choice (which settings tab was open) for the next run."""
    _settings().setValue(f"view/{key}", int(index))


def load_index(key: str, default: int = 0) -> int:
    """The stored index, or ``default`` when nothing valid was saved."""
    value = _settings().value(f"view/{key}")
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

