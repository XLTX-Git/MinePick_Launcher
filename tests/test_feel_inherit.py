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

"""Hands-on feel inheritance: whitelist, merge, source choice and new-instance wiring."""

from __future__ import annotations

import json
import os

import pytest

from launcher import config as config_mod
from launcher.instances import (
    ISOLATION_OFF,
    get_instance,
    update_instance,
)
from launcher.launch.feel import (
    FEEL_KEYS,
    apply_feel,
    feel_conflicts,
    feel_sources,
    inherit_for_new_instance,
    is_feel_key,
    most_recent_source,
    read_feel,
    resolve_default_source,
    sync_instance_feel,
)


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


def _cfg(game, **overrides):
    data = {"game_dir": game}
    data.update(overrides)
    return config_mod.LauncherConfig(**data)


SOURCE_OPTIONS = """version:3465
lang:zh_cn
fullscreen:true
guiScale:2
renderDistance:12
resourcePacks:["file/foo.zip"]
tutorialStep:movement
onboardAccessibility:true
narrator:0
modelPart_hat:false
soundDevice:""
mouseSensitivity:0.35
invertYMouse:true
rawMouseInput:true
mouseWheelSensitivity:2.0
discrete_mouse_scroll:true
fov:0.25
fovEffectScale:0.5
screenEffectScale:0.5
bobView:false
autoJump:true
toggleCrouch:true
toggleSprint:true
mainHand:"left"
attackIndicator:2
key_key.attack:key.keyboard.f
key_key.use:key.mouse.right
key_key.jump:key.keyboard.space
key_key.spectatorOutlines:key.keyboard.unknown
key_key.spectatorOutlines2:key.keyboard.unknown
key_key.dupA:key.keyboard.k
key_key.dupB:key.keyboard.k
soundCategory_master:0.3
soundCategory_music:0.0
"""


def test_whitelist_covers_keys_pointer_controls_volumes_and_nothing_machine_bound():
    for key in (
        "key_key.attack",
        "key_key.sodium.toggle",
        "soundCategory_master",
        "soundCategory_voice",
        "mouseSensitivity",
        "fov",
        "bobView",
        "autoJump",
        "toggleSprint",
        "mainHand",
        "attackIndicator",
    ):
        assert is_feel_key(key), key
    for key in (
        "version",
        "lang",
        "fullscreen",
        "guiScale",
        "renderDistance",
        "simulationDistance",
        "maxFps",
        "graphicsMode",
        "resourcePacks",
        "incompatibleResourcePacks",
        "tutorialStep",
        "joinedFirstServer",
        "onboardAccessibility",
        "narrator",
        "modelPart_hat",
        "soundDevice",
        "touchscreen",
        "chatColors",
        "mouse",  # prefix-like but not a key binding
    ):
        assert not is_feel_key(key), key
    # Sanity: the whitelist is not empty and includes the pointer/look set.
    assert {"mouseSensitivity", "fov", "bobView"} <= FEEL_KEYS


def test_read_feel_keeps_only_the_whitelist_and_tolerates_missing_files(ws_tmp):
    path = ws_tmp / "options.txt"
    assert read_feel(path) == {}
    path.write_text(SOURCE_OPTIONS, encoding="utf-8")
    values = read_feel(path)
    assert values["key_key.attack"] == "key.keyboard.f"
    assert values["soundCategory_music"] == "0.0"
    assert values["mouseSensitivity"] == "0.35"
    assert "fullscreen" not in values
    assert "lang" not in values
    assert "tutorialStep" not in values
    assert "onboardAccessibility" not in values
    assert "version" not in values
    assert "modelPart_hat" not in values

    bom = ws_tmp / "bom.txt"
    bom.write_bytes(b"\xef\xbb\xbffov:0.1\r\nresetKey:f\r\n")
    assert read_feel(bom) == {"fov": "0.1"}


def test_conflicts_report_shared_bindings_but_not_unbound_entries():
    values = {
        "key_key.attack": "key.keyboard.f",
        "key_key.use": "key.keyboard.f",
        "key_key.jump": "key.keyboard.space",
        "key_key.spectatorOutlines": "key.keyboard.unknown",
        "key_key.other": "key.keyboard.unknown",
        "mouseSensitivity": "0.5",
    }
    conflicts = feel_conflicts(values)
    assert conflicts == (("key.keyboard.f", ("key_key.attack", "key_key.use")),)


def test_apply_feel_writes_only_feel_keys_and_keeps_the_targets_own_lines(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "old")
    _write_version(game, "new")
    source_dir = game / "versions" / "old"
    target_dir = game / "versions" / "new"
    (source_dir / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
    target_dir.joinpath("options.txt").write_text(
        "version:3700\nlang:en_us\nfullscreen:false\nguiScale:3\nmodelPart_hat:true\n"
        "key_key.attack:key.mouse.left\nkey_key.use:key.mouse.right\n",
        encoding="utf-8",
    )
    result = apply_feel("old", "new", cfg=_cfg(game), game_dir=game)

    assert result.ok is True
    assert result.reason == "ok"
    assert result.source_id == "old"
    text = (target_dir / "options.txt").read_text(encoding="utf-8")
    lines = text.splitlines()
    # Target-owned settings are untouched...
    assert "version:3700" in lines
    assert "lang:en_us" in lines
    assert "fullscreen:false" in lines
    assert "guiScale:3" in lines
    assert "modelPart_hat:true" in lines
    # ...and none of the source's machine-bound lines arrived.
    assert "lang:zh_cn" not in lines
    assert "fullscreen:true" not in lines
    assert 'resourcePacks:["file/foo.zip"]' not in lines
    assert "version:3465" not in lines
    assert "onboardAccessibility:true" not in lines
    assert "tutorialStep:movement" not in lines
    assert 'soundDevice:""' not in lines
    # In-place rewrite keeps the target's line position.
    assert lines.index("key_key.attack:key.keyboard.f") > lines.index("modelPart_hat:true")
    assert lines[:5] == [
        "version:3700",
        "lang:en_us",
        "fullscreen:false",
        "guiScale:3",
        "modelPart_hat:true",
    ]
    # New feel keys are appended.
    assert "key_key.jump:key.keyboard.space" in lines
    assert "mouseSensitivity:0.35" in lines
    assert "soundCategory_master:0.3" in lines
    # The .bak keeps the pre-write file.
    backup = target_dir / "options.txt.bak"
    assert "key_key.attack:key.mouse.left" in backup.read_text(encoding="utf-8")
    # Counts: two entries already existed (attack changed, use same), the rest were added.
    assert result.unchanged == 1
    assert result.added == result.written - 1
    assert result.written + result.unchanged == len(read_feel(source_dir / "options.txt"))
    assert result.conflicts == (("key.keyboard.k", ("key_key.dupA", "key_key.dupB")),)


def test_apply_feel_refuses_a_non_isolated_target(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "old")
    _write_version(game, "new")
    (game / "versions" / "old" / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
    update_instance("new", game_dir=game, isolated=ISOLATION_OFF)
    shared_options = game / "options.txt"
    shared_options.write_text("version:1\n", encoding="utf-8")

    result = apply_feel("old", "new", cfg=_cfg(game), game_dir=game)

    assert result.ok is False
    assert result.reason == "not_isolated"
    assert not (game / "versions" / "new" / "options.txt").exists()
    assert shared_options.read_text(encoding="utf-8") == "version:1\n"


def test_apply_feel_treats_an_empty_source_as_nothing(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "old")
    _write_version(game, "new")
    (game / "versions" / "old" / "options.txt").write_text("lang:zh_cn\n", encoding="utf-8")
    result = apply_feel("old", "new", cfg=_cfg(game), game_dir=game)
    assert result.ok is False and result.reason == "nothing"
    assert not (game / "versions" / "new" / "options.txt").exists()


@pytest.mark.parametrize("shared", [False, True])
def test_last_source_uses_the_game_log_in_the_actual_launch_directory(ws_tmp, shared):
    game = ws_tmp / "mc"
    for name, stamp in (("Alpha", 1_700_000_000), ("Zulu", 1_700_000_600)):
        _write_version(game, name)
        folder = game / "versions" / name
        if name == "Zulu" and shared:
            update_instance(name, game_dir=game, isolated=ISOLATION_OFF)
            folder = game
        (folder / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
        log = folder / "logs" / "latest.log"
        log.parent.mkdir()
        log.write_text("Game started", encoding="utf-8")
        os.utime(log, (stamp, stamp))

    cfg = _cfg(game, new_instance_feel_mode="last")
    assert resolve_default_source(cfg, game_dir=game) == "Zulu"
    assert [source.last_played for source in feel_sources(cfg=cfg)] == [
        1_700_000_600, 1_700_000_000,
    ]


def test_feel_sources_are_sorted_by_last_played_and_mark_missing_options(ws_tmp):
    game = ws_tmp / "mc"
    for name in ("old", "fresh", "newest"):
        _write_version(game, name)
    (game / "versions" / "old" / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
    (game / "versions" / "newest" / "options.txt").write_text("fov:0.5\n", encoding="utf-8")
    update_instance("old", game_dir=game, last_played=50.0)
    update_instance("fresh", game_dir=game, last_played=100.0)
    update_instance("newest", game_dir=game, last_played=200.0)

    sources = feel_sources(cfg=_cfg(game), game_dir=game)
    assert [s.instance_id for s in sources] == ["newest", "fresh", "old"]
    by_id = {s.instance_id: s for s in sources}
    assert by_id["old"].feel_count == len(read_feel(game / "versions" / "old" / "options.txt"))
    assert by_id["newest"].available is True
    assert by_id["fresh"].available is False
    excluded = feel_sources(cfg=_cfg(game), game_dir=game, exclude="newest")
    assert "newest" not in [s.instance_id for s in excluded]
    # "Most recent" skips the instance with nothing to give.
    assert most_recent_source(sources) == "newest"
    assert most_recent_source((by_id["fresh"], by_id["old"])) == "old"


def test_resolve_default_source_modes(ws_tmp):
    game = ws_tmp / "mc"
    for name in ("old", "fresh"):
        _write_version(game, name)
    (game / "versions" / "old" / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
    update_instance("old", game_dir=game, last_played=50.0)
    update_instance("fresh", game_dir=game, last_played=500.0)

    assert resolve_default_source(_cfg(game), game_dir=game) == ""
    assert resolve_default_source(_cfg(game, new_instance_feel_mode="last"), game_dir=game) == "old"
    assert (
        resolve_default_source(_cfg(game, new_instance_feel_mode="last"), game_dir=game, exclude="old")
        == ""
    )
    assert (
        resolve_default_source(
            _cfg(game, new_instance_feel_mode="instance", new_instance_feel_source="old"),
            game_dir=game,
        )
        == "old"
    )
    # A fixed source without options, or pointing at the target itself, means none.
    assert (
        resolve_default_source(
            _cfg(game, new_instance_feel_mode="instance", new_instance_feel_source="fresh"),
            game_dir=game,
        )
        == ""
    )
    assert (
        resolve_default_source(
            _cfg(game, new_instance_feel_mode="instance", new_instance_feel_source="ghost"),
            game_dir=game,
        )
        == ""
    )
    assert (
        resolve_default_source(
            _cfg(game, new_instance_feel_mode="instance", new_instance_feel_source="old"),
            game_dir=game,
            exclude="old",
        )
        == ""
    )


def test_config_normalizes_an_unknown_feel_mode_to_none():
    assert config_mod.LauncherConfig(new_instance_feel_mode="bogus").new_instance_feel_mode == "none"
    assert config_mod.LauncherConfig(new_instance_feel_mode=" LAST ").new_instance_feel_mode == "last"


def test_inherit_for_new_instance_uses_the_default_and_records_the_source(ws_tmp):
    game = ws_tmp / "mc"
    for name in ("old", "new"):
        _write_version(game, name)
    (game / "versions" / "old" / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
    update_instance("old", game_dir=game, last_played=50.0)
    cfg = _cfg(game, new_instance_feel_mode="last")

    result = inherit_for_new_instance("new", cfg=cfg, game_dir=game)

    assert result.ok is True
    assert result.source_id == "old"
    assert (game / "versions" / "new" / "options.txt").exists()
    assert get_instance("new", game).feel_from == "old"

    # A second new instance with the default off records nothing and writes nothing.
    _write_version(game, "another")
    off = inherit_for_new_instance("another", cfg=_cfg(game), game_dir=game)
    assert off.ok is False and off.reason == "no_source"
    assert not (game / "versions" / "another" / "options.txt").exists()
    assert get_instance("another", game).feel_from == ""


def test_sync_instance_feel_reuses_the_recorded_source(ws_tmp):
    game = ws_tmp / "mc"
    for name in ("old", "new"):
        _write_version(game, name)
    (game / "versions" / "old" / "options.txt").write_text(SOURCE_OPTIONS, encoding="utf-8")
    update_instance("new", game_dir=game, feel_from="old")

    result = sync_instance_feel("new", cfg=_cfg(game), game_dir=game)

    assert result.ok is True
    assert "key_key.attack:key.keyboard.f" in (game / "versions" / "new" / "options.txt").read_text(
        encoding="utf-8"
    )
    # An explicit source overrides the record and updates it.
    update_instance("new", game_dir=game, feel_from="")
    again = sync_instance_feel("new", "old", cfg=_cfg(game), game_dir=game)
    assert again.ok is True
    assert get_instance("new", game).feel_from == "old"
    # Nothing recorded, nothing explicit -> no source.
    update_instance("new", game_dir=game, feel_from="")
    assert sync_instance_feel("new", cfg=_cfg(game), game_dir=game).reason == "no_source"
