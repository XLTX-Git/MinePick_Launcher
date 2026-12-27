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

"""Carry the player's "hands-on feel" settings from one instance to another.

"Feel" is a fixed whitelist of ``options.txt`` keys: every key binding (vanilla and modded), the
pointer and look options, a handful of control toggles and the sound volumes. Everything that
belongs to the machine, the launcher or the game version - video settings, resource packs,
language, the options format version, tutorial and onboarding flags, skin parts - is deliberately
left behind. The launcher already owns language, accessibility and onboarding writes; copying
those here would fight it.

The module is UI-free so the picker, the settings page and the install hooks all share one
definition of "feel" and one merge routine.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from launcher.launch.options import OptionWriteResult, apply_options

if TYPE_CHECKING:
    from launcher.config import LauncherConfig

_LOGGER = logging.getLogger(__name__)

OPTIONS_FILENAME = "options.txt"

#: Whole keys that belong to the feel: pointer/look, control toggles.
FEEL_KEYS: frozenset[str] = frozenset(
    {
        "mouseSensitivity",
        "invertYMouse",
        "rawMouseInput",
        "mouseWheelSensitivity",
        "discrete_mouse_scroll",
        "fov",
        "fovEffectScale",
        "screenEffectScale",
        "bobView",
        "autoJump",
        "toggleCrouch",
        "toggleSprint",
        "mainHand",
        "attackIndicator",
    }
)

#: Prefixes: every key binding (including mod-added ones) and every sound category volume.
FEEL_PREFIXES: tuple[str, ...] = ("key_", "soundCategory_")

#: The game writes this binding for "unbound"; a dozen of those are not key conflicts.
UNBOUND_SUFFIX = ".unknown"


def is_feel_key(key: str) -> bool:
    """Whether ``key`` is part of the feel whitelist."""
    return key in FEEL_KEYS or key.startswith(FEEL_PREFIXES)


def _option_items(text: str) -> list[tuple[str, str]]:
    """Parse ``options.txt`` into ``(key, value)`` pairs, first occurrence wins."""
    items: list[tuple[str, str]] = []
    for line in text.splitlines():
        colon = line.find(":")
        if colon < 0:
            continue
        key = line[:colon].strip()
        if key:
            items.append((key, line[colon + 1 :].strip()))
    return items


def _read_text(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError) as exc:
        _LOGGER.warning("could not read options file %s: %s", path, exc)
        return ""


def read_feel(path: Path) -> dict[str, str]:
    """The feel entries of one ``options.txt``; missing or unreadable means no entries."""
    values: dict[str, str] = {}
    for key, value in _option_items(_read_text(path)):
        if is_feel_key(key) and key not in values:
            values[key] = value
    return values


def feel_conflicts(values: Mapping[str, str]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Key bindings that would share one physical key after the merge.

    Unbound entries (``key.keyboard.unknown`` and friends) are not conflicts. The check only sees
    the inherited values - the target's own default table is not available here - so it reports
    what the player will find in Controls, not a promise about which entries are new.
    """
    bindings: dict[str, list[str]] = {}
    for key, value in values.items():
        if not key.startswith("key_") or not value or value.endswith(UNBOUND_SUFFIX):
            continue
        bindings.setdefault(value, []).append(key)
    conflicts = [
        (binding, tuple(sorted(actions)))
        for binding, actions in bindings.items()
        if len(actions) > 1
    ]
    conflicts.sort()
    return tuple(conflicts)


@dataclass(frozen=True)
class FeelSource:
    """One candidate in the instance picker."""

    instance_id: str
    name: str
    version_id: str
    last_played: float
    feel_count: int
    isolated: bool

    @property
    def available(self) -> bool:
        return self.feel_count > 0


@dataclass(frozen=True)
class FeelResult:
    """What an inheritance attempt did (or why it did nothing)."""

    ok: bool = False
    #: ok / nothing / no_source / not_isolated / missing / failed
    reason: str = "failed"
    source_id: str = ""
    written: int = 0
    added: int = 0
    unchanged: int = 0
    conflicts: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def total(self) -> int:
        """How many feel entries the source offered."""
        return self.written + self.unchanged


def _resolve(instance_id: str, cfg, game_dir: Path | None):
    from launcher.instances import resolve_instance

    try:
        return resolve_instance(instance_id, cfg, game_dir)
    except Exception as exc:  # noqa: BLE001 - a gone instance is an ordinary "not available"
        _LOGGER.debug("cannot resolve instance %s: %s", instance_id, exc)
        return None


def feel_sources(
    *, cfg=None, game_dir: Path | None = None, exclude: str = ""
) -> tuple[FeelSource, ...]:
    """Instances that could donate their feel, most recently played first."""
    from launcher.instances import list_instances

    root = game_dir
    if root is None and cfg is not None:
        root = cfg.game_dir
    try:
        instances = list_instances(root)
    except Exception as exc:  # noqa: BLE001 - the picker degrades to an empty list
        _LOGGER.warning("cannot list instances for the feel picker: %s", exc)
        return ()
    sources: list[FeelSource] = []
    for instance_id, instance in instances.items():
        if exclude and instance_id == exclude:
            continue
        resolved = _resolve(instance_id, cfg, game_dir)
        if resolved is None:
            continue
        sources.append(
            FeelSource(
                instance_id=instance_id,
                name=instance.name,
                version_id=instance.version_id,
                last_played=float(instance.last_played or 0.0),
                feel_count=len(read_feel(resolved.launch_dir / OPTIONS_FILENAME)),
                isolated=bool(resolved.isolated),
            )
        )
    sources.sort(key=lambda source: (-source.last_played, source.name.casefold(), source.instance_id))
    return tuple(sources)


def most_recent_source(sources: tuple[FeelSource, ...]) -> str:
    """The most recently played source that actually has something to give."""
    for source in sources:
        if source.available:
            return source.instance_id
    return ""


def resolve_default_source(
    cfg=None, *, game_dir: Path | None = None, exclude: str = ""
) -> str:
    """The instance a brand-new instance should inherit its feel from (``""`` = none)."""
    if cfg is None:
        from launcher import config

        cfg, _ = config.load()
    mode = getattr(cfg, "new_instance_feel_mode", "none") or "none"
    if mode == "last":
        return most_recent_source(feel_sources(cfg=cfg, game_dir=game_dir, exclude=exclude))
    if mode == "instance":
        wanted = (getattr(cfg, "new_instance_feel_source", "") or "").strip()
        if not wanted or wanted == exclude:
            return ""
        resolved = _resolve(wanted, cfg, game_dir)
        if resolved is None:
            return ""
        return wanted if read_feel(resolved.launch_dir / OPTIONS_FILENAME) else ""
    return ""


def apply_feel(
    source_id: str, target_id: str, *, cfg=None, game_dir: Path | None = None
) -> FeelResult:
    """Copy the feel entries of ``source_id`` into ``target_id``'s options.txt.

    Only isolated targets are written: a non-isolated instance shares the common
    ``.minecraft/options.txt``, so "inheriting" there would change every other shared instance.
    """
    source = _resolve(source_id, cfg, game_dir)
    target = _resolve(target_id, cfg, game_dir)
    if source is None or target is None:
        return FeelResult(reason="missing", source_id=source_id)
    if not target.isolated:
        return FeelResult(reason="not_isolated", source_id=source_id)
    values = read_feel(source.launch_dir / OPTIONS_FILENAME)
    if not values:
        return FeelResult(reason="nothing", source_id=source_id)
    target_path = target.launch_dir / OPTIONS_FILENAME
    existing = {key: value for key, value in _option_items(_read_text(target_path))}
    added = sum(1 for key in values if key not in existing)
    unchanged = sum(1 for key, value in values.items() if existing.get(key) == value)
    written = len(values) - unchanged
    result = apply_options(target_path, values)
    if result is OptionWriteResult.FAILED:
        return FeelResult(reason="failed", source_id=source_id)
    return FeelResult(
        ok=True,
        reason="ok",
        source_id=source_id,
        written=written,
        added=added,
        unchanged=unchanged,
        conflicts=feel_conflicts(values),
    )


def _record_source(instance_id: str, source_id: str, game_dir: Path | None) -> None:
    from launcher.instances import update_instance

    try:
        update_instance(instance_id, game_dir=game_dir, feel_from=source_id)
    except Exception as exc:  # noqa: BLE001 - the copy already happened; the record is best effort
        _LOGGER.warning("could not record feel source for %s: %s", instance_id, exc)


@dataclass(frozen=True)
class FeelInheritance:
    """The source and destination chosen when the creation job was submitted."""

    game_dir: Path
    instance_id: str
    source_id: str
    cfg: LauncherConfig

    def apply(self) -> FeelResult:
        if not self.source_id:
            return FeelResult(reason="no_source")
        result = apply_feel(
            self.source_id, self.instance_id, cfg=self.cfg, game_dir=self.game_dir
        )
        if result.ok:
            _record_source(self.instance_id, self.source_id, self.game_dir)
        return result


def plan_inheritance(instance_id: str, *, cfg: LauncherConfig, game_dir: Path) -> FeelInheritance:
    """Resolve even 'last played' now, before another folder or source can become active."""
    snapshot = cfg.model_copy(deep=True)
    source_id = resolve_default_source(snapshot, game_dir=game_dir, exclude=instance_id)
    return FeelInheritance(game_dir, instance_id, source_id, snapshot)


def inherit_for_new_instance(
    instance_id: str, *, cfg=None, game_dir: Path | None = None
) -> FeelResult:
    """Apply the configured default source to a just-created instance."""
    from launcher import paths

    if cfg is None:
        from launcher import config

        cfg, _ = config.load()
    root = game_dir or cfg.game_dir or paths.default_game_dir()
    return plan_inheritance(instance_id, cfg=cfg, game_dir=root).apply()


def sync_instance_feel(
    instance_id: str, source_id: str = "", *, cfg=None, game_dir: Path | None = None
) -> FeelResult:
    """Copy the instance's recorded source (or an explicit one) into it, then record it."""
    if not source_id:
        from launcher.instances import get_instance

        try:
            instance = get_instance(instance_id, game_dir)
        except Exception:  # noqa: BLE001
            instance = None
        source_id = instance.feel_from if instance is not None else ""
    if not source_id:
        return FeelResult(reason="no_source")
    result = apply_feel(source_id, instance_id, cfg=cfg, game_dir=game_dir)
    if result.ok:
        _record_source(instance_id, source_id, game_dir)
    return result
