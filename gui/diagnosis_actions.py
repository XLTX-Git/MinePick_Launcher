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

"""The two file operations a diagnosis action can perform.

Kept out of the pages because both the crash dialog and the instance detail card offer the same
buttons, and "disable this mod" has to mean exactly one thing: a jar renamed to ``<name>.disabled``,
which every loader ignores without the file disappearing.
"""

from __future__ import annotations

from pathlib import Path


def mod_file(mods_dir: Path | str | None, name: str) -> Path | None:
    """The jar a ``disable_mod`` action points at, or None when it is unknown or gone."""
    if not mods_dir or not name or name == "-":
        return None
    target = Path(mods_dir) / name
    try:
        return target if target.is_file() else None
    except OSError:
        return None


def disable_mod_file(target: Path) -> Path:
    """Rename a jar so the loader stops reading it; returns the new path.

    ``Path.replace`` is atomic on the same volume, so a crash mid-rename cannot leave a half-written
    jar behind - the file is either still active or already disabled. Raises ``OSError`` when the
    rename fails (the caller turns that into a status message).
    """
    disabled = target.with_name(target.name + ".disabled")
    target.replace(disabled)
    return disabled
