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

"""Instance model: version folders as instances, sidecar metadata, isolation, resolution."""

from __future__ import annotations

import json
import zipfile

import pytest

from launcher import config as config_mod
from launcher.instances import (
    INSTANCE_META_FILENAME,
    ISOLATION_OFF,
    ISOLATION_ON,
    InstancesError,
    create_instance,
    default_instance_name,
    delete_instance,
    export_instance,
    import_instance,
    instance_dir,
    isolation_enabled,
    legacy_instances_dir,
    list_instances,
    profile_identity,
    rename_instance,
    reset_instance_settings,
    resolve_instance,
    set_instance_settings,
    switch_instance_version,
    unique_instance_name,
    update_instance_note,
    validate_name,
)


def _write_version(
    game, version_id: str, *, jar: bool = True, file_name: str | None = None
) -> None:
    folder = game / "versions" / version_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (file_name or (version_id + ".json"))).write_text(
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
    if jar:
        (folder / (version_id + ".jar")).write_bytes(b"jar")


def _cfg(game, **overrides):
    data = {"game_dir": game, "memory_gb": 6.0, "jvm_args": "-Dglobal=1"}
    data.update(overrides)
    return config_mod.LauncherConfig(**data)


def test_default_instance_name():
    assert default_instance_name("1.20.1") == "1.20.1"  # vanilla: just the version number
    assert default_instance_name("fabric-loader-0.19.3-1.21.11") == "1.21.11_fabric_0.19.3"
    assert default_instance_name("1.20.1-forge-47.4.22") == "1.20.1_forge_47.4.22"
    assert default_instance_name("neoforge-20.2.93") == "1.20.2_neoforge_20.2.93"


def test_validate_name():
    assert validate_name(" 红石 测试 ") == "红石 测试"
    for bad in ("", "  ", "a/b", "a\\b", "x" * 40):
        with pytest.raises(InstancesError):
            validate_name(bad)


def test_unique_instance_name_adds_a_suffix_and_keeps_the_charset():
    assert unique_instance_name("1.21.1", set()) == "1.21.1"
    assert unique_instance_name("1.21.1", {"1.21.1"}) == "1.21.1-2"
    assert unique_instance_name("1.21.1", {"1.21.1", "1.21.1-2"}) == "1.21.1-3"
    # Windows compares paths case-insensitively, so the name has to as well.
    assert unique_instance_name("Mine", {"mine"}) == "Mine-2"
    # The result must still pass validate_name, even when the base is at the length limit.
    long = unique_instance_name("x" * 40, {"x" * 32})
    assert len(long) <= 32
    assert validate_name(long) == long


def test_profile_identity_reads_a_renamed_loader_profile(ws_tmp):
    """The versions page names a loader instance after the user; its JSON still says what it runs."""
    game = ws_tmp / "mc"
    folder = game / "versions" / "my pack"
    folder.mkdir(parents=True)
    (folder / "my pack.json").write_text(
        json.dumps(
            {
                "id": "my pack",
                "inheritsFrom": "1.20.1",
                "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient",
                "libraries": [
                    {"name": "net.fabricmc:fabric-loader:0.16.9"},
                    {"name": "net.fabricmc:intermediary:1.20.1"},
                ],
            }
        ),
        encoding="utf-8",
    )
    identity = profile_identity(game, "my pack")
    assert identity.loader_id == "fabric"
    assert identity.loader == "Fabric 0.16.9"
    assert identity.minecraft == "1.20.1"
    assert identity.is_loader is True


def test_a_copied_vanilla_profile_keeps_its_minecraft_version(ws_tmp):
    """A duplicate folder id cannot say the version; the tag launcher.install writes still can."""
    from launcher.instances import INSTANCE_MINECRAFT_FIELD

    game = ws_tmp / "mc"
    folder = game / "versions" / "1.21.1-2"
    folder.mkdir(parents=True)
    (folder / "1.21.1-2.json").write_text(
        json.dumps({"id": "1.21.1-2", INSTANCE_MINECRAFT_FIELD: "1.21.1"}),
        encoding="utf-8",
    )
    identity = profile_identity(game, "1.21.1-2")
    assert identity.minecraft == "1.21.1"
    assert identity.loader_id == ""
    assert identity.is_loader is False


def test_list_instances_only_counts_version_folders(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    (game / "versions" / "broken").mkdir(parents=True)  # no <id>.json -> not an instance
    (game / "instances" / "legacy").mkdir(parents=True)  # pre-0.3.0 layout is ignored

    found = list_instances(game)
    assert list(found) == ["1.20.1"]
    inst = found["1.20.1"]
    assert inst.id == "1.20.1"
    assert inst.version_id == "1.20.1"  # version id == instance id
    assert inst.name == "1.20.1"  # display name falls back to the id


def test_sidecar_roundtrip_and_corrupt_tolerance(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    update_instance_note("1.20.1", "红石测试", game)
    sidecar = instance_dir(game, "1.20.1") / INSTANCE_META_FILENAME
    assert json.loads(sidecar.read_text(encoding="utf-8"))["note"] == "红石测试"

    sidecar.write_text("{ not json", encoding="utf-8")
    inst = list_instances(game)["1.20.1"]  # corrupt metadata must not hide the instance
    assert inst.id == "1.20.1" and inst.note == ""


def test_isolation_tri_state_and_auto_rule(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    folder = instance_dir(game, "1.20.1")
    inst = list_instances(game)["1.20.1"]

    assert isolation_enabled(inst, folder, True) is True  # follow -> default policy
    assert isolation_enabled(inst, folder, False) is False
    (folder / "mods").mkdir()
    (folder / "mods" / "a.jar").write_bytes(b"x")
    assert isolation_enabled(inst, folder, False) is True  # existing mods -> own folder

    shared = inst.model_copy(update={"isolated": ISOLATION_OFF})
    assert isolation_enabled(shared, folder, True) is False  # explicit off wins
    forced = inst.model_copy(update={"isolated": ISOLATION_ON})
    assert isolation_enabled(forced, folder, False) is True  # explicit on wins


def test_resolve_instance_paths_and_overrides(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    cfg = _cfg(game)
    resolved = resolve_instance("1.20.1", cfg, game)
    assert resolved.launch_dir == instance_dir(game, "1.20.1")  # isolated by default
    assert resolved.mods_dir == instance_dir(game, "1.20.1") / "mods"
    assert resolved.memory_gb == 6.0 and resolved.memory_from_instance is False
    assert resolved.java_path is None and resolved.jvm_args == "-Dglobal=1"

    java = ws_tmp / "java" / "bin" / "java.exe"
    java.parent.mkdir(parents=True)
    java.write_bytes(b"exe")
    set_instance_settings(
        "1.20.1",
        game_dir=game,
        java=str(java),
        memory_gb=12.0,
        jvm_args="-Dinst=1",
        game_args="--width 800",
    )
    resolved2 = resolve_instance("1.20.1", cfg, game)
    assert resolved2.java_path == java
    assert resolved2.memory_gb == 12.0 and resolved2.memory_from_instance is True
    assert resolved2.jvm_args == "-Dglobal=1 -Dinst=1"
    assert resolved2.game_args == "--width 800"

    set_instance_settings("1.20.1", game_dir=game, java=str(ws_tmp / "missing-java.exe"))  # gone -> auto-detect
    assert resolve_instance("1.20.1", cfg, game).java_path is None

    reset_instance_settings("1.20.1", game)
    resolved3 = resolve_instance("1.20.1", cfg, game)
    assert resolved3.memory_gb == 6.0 and resolved3.jvm_args == "-Dglobal=1"
    assert resolved3.java_path is None

    with pytest.raises(InstancesError):
        resolve_instance("nope", cfg, game)


def test_shared_launch_dir_when_not_isolated(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    resolved = resolve_instance("1.20.1", _cfg(game, default_isolation=False), game)
    assert resolved.isolated is False
    assert resolved.launch_dir == game
    assert resolved.mods_dir == game / "mods"


def test_create_rename_delete(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    inst = create_instance("红石测试", "1.20.1", game)
    target = instance_dir(game, "红石测试")
    assert inst.id == "红石测试" and inst.display_name == "红石测试"
    assert json.loads((target / "红石测试.json").read_text(encoding="utf-8"))["id"] == "红石测试"
    assert list(target.glob("*.jar"))
    with pytest.raises(InstancesError):
        create_instance("红石测试", "1.20.1", game)  # duplicate id
    with pytest.raises(InstancesError):
        create_instance("x", "missing-version", game)  # source not installed

    renamed = rename_instance("红石测试", "生存档", game)
    assert renamed.id == "生存档"
    assert not target.exists()
    moved = instance_dir(game, "生存档")
    assert json.loads((moved / "生存档.json").read_text(encoding="utf-8"))["id"] == "生存档"
    assert list(moved.glob("*.jar"))
    with pytest.raises(InstancesError):
        rename_instance("生存档", "生存档", game)

    delete_instance("生存档", game)
    assert list(list_instances(game)) == ["1.20.1"]  # only the copied instance is gone
    with pytest.raises(InstancesError):
        delete_instance("生存档", game)


def test_renaming_profile_updates_every_switched_instance_only_in_that_folder(ws_tmp):
    game, other = ws_tmp / "game", ws_tmp / "other"
    for root in (game, other):
        for name in ("One", "Two", "Zulu"):
            _write_version(root, name)
        for name in ("One", "Two"):
            switch_instance_version(name, "Zulu", root)
    update_instance_note("One", "keep this", game)
    rename_instance("Zulu", "Renamed", game)
    for name in ("One", "Two"):
        assert resolve_instance(name, _cfg(game), game).version_id == "Renamed"
        assert resolve_instance(name, _cfg(other), other).version_id == "Zulu"
    assert list_instances(game)["One"].note == "keep this"


def test_blocked_dependent_keeps_original_profile_and_pointers(ws_tmp, monkeypatch):
    from pathlib import Path

    game = ws_tmp / "game"
    for name in ("One", "Two", "Zulu"):
        _write_version(game, name)
    for name in ("One", "Two"):
        switch_instance_version(name, "Zulu", game)
    blocked = instance_dir(game, "Two") / INSTANCE_META_FILENAME
    replace = Path.replace

    def fail_second(source, destination):
        if destination == blocked:
            raise PermissionError("busy")
        return replace(source, destination)

    monkeypatch.setattr(Path, "replace", fail_second)
    with pytest.raises(InstancesError):
        rename_instance("Zulu", "Renamed", game)
    assert (instance_dir(game, "Zulu") / "Zulu.json").is_file()
    assert not instance_dir(game, "Renamed").exists()
    assert [list_instances(game)[name].base_version for name in ("One", "Two")] == ["Zulu"] * 2


def test_export_import_roundtrip(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    create_instance("note-test", "1.20.1", game)
    update_instance_note("note-test", "红石测试", game)
    saves = instance_dir(game, "note-test") / "saves"
    saves.mkdir(parents=True)
    (saves / "world.txt").write_text("data", encoding="utf-8")

    dest = export_instance("note-test", ws_tmp / "out.zip", game)
    import zipfile as _zip

    with _zip.ZipFile(dest) as zf:
        assert INSTANCE_META_FILENAME in zf.namelist()
    delete_instance("note-test", game)

    imported = import_instance(dest, game)
    assert imported.id == "note-test" and imported.note == "红石测试"
    world = instance_dir(game, "note-test") / "saves" / "world.txt"
    assert world.read_text(encoding="utf-8") == "data"
    with pytest.raises(InstancesError):
        import_instance(dest, game)  # already exists

    bad = ws_tmp / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("readme.txt", "nothing")
    with pytest.raises(InstancesError):
        import_instance(bad, game)


def test_import_corrupt_metadata(ws_tmp):
    game = ws_tmp / "mc"
    game.mkdir(parents=True)
    bad = ws_tmp / "corrupt.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr(INSTANCE_META_FILENAME, "{ not json")
    with pytest.raises(InstancesError):
        import_instance(bad, game)


def test_legacy_instances_dir_is_only_reported(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1")
    legacy = game / "instances" / "old"
    legacy.mkdir(parents=True)
    (legacy / "saves").mkdir()

    assert legacy_instances_dir(game) == game / "instances"
    assert list(list_instances(game)) == ["1.20.1"]  # never merged automatically
    assert not (game / "versions" / "old").exists()


# ---------------------------------------------------------------------------
# Version profiles that are not named <folder>.json
# ---------------------------------------------------------------------------


def test_instance_with_a_version_json_is_usable(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "1.20.1", file_name="version.json")

    assert list(list_instances(game)) == ["1.20.1"]
    assert resolve_instance("1.20.1", _cfg(game), game).id == "1.20.1"

    # A copy is normalised to the official layout: folder name and profile file agree again.
    copied = create_instance("副本", "1.20.1", game)
    assert copied.id == "副本"
    target = instance_dir(game, "副本")
    assert json.loads((target / "副本.json").read_text(encoding="utf-8"))["id"] == "副本"
    assert not (target / "version.json").exists()


def test_arbitrarily_named_profile_survives_a_rename(ws_tmp):
    game = ws_tmp / "mc"
    _write_version(game, "handpack", file_name="我的整合包.json")

    assert list(list_instances(game)) == ["handpack"]
    renamed = rename_instance("handpack", "生存档", game)

    assert renamed.id == "生存档"
    moved = instance_dir(game, "生存档")
    assert json.loads((moved / "生存档.json").read_text(encoding="utf-8"))["id"] == "生存档"
    assert not (moved / "我的整合包.json").exists()


def test_jar_only_instance_is_visible_and_reports_the_missing_json(ws_tmp):
    game = ws_tmp / "mc"
    folder = game / "versions" / "26.3-snapshot-8"
    folder.mkdir(parents=True)
    (folder / "26.3-snapshot-8.jar").write_bytes(b"jar")

    # Not hidden: the user has to be able to see and delete the damaged install.
    assert list(list_instances(game)) == ["26.3-snapshot-8"]
    assert resolve_instance("26.3-snapshot-8", _cfg(game), game).id == "26.3-snapshot-8"

    with pytest.raises(InstancesError) as raised:
        create_instance("copy", "26.3-snapshot-8", game)
    assert ".jar" in str(raised.value) and "json" in str(raised.value)


def test_renaming_a_folder_without_a_profile_does_not_crash(ws_tmp):
    game = ws_tmp / "mc"
    folder = game / "versions" / "broken"
    folder.mkdir(parents=True)
    (folder / "broken.jar").write_bytes(b"jar")

    renamed = rename_instance("broken", "broken-renamed", game)
    assert renamed.id == "broken-renamed"
    moved = instance_dir(game, "broken-renamed")
    assert (moved / "broken-renamed.jar").is_file()  # the jar follows the folder name
    assert list(list_instances(game)) == ["broken-renamed"]


def test_our_sidecar_keeps_a_folder_visible_without_a_profile(ws_tmp):
    game = ws_tmp / "mc"
    folder = game / "versions" / "lost"
    folder.mkdir(parents=True)
    (folder / INSTANCE_META_FILENAME).write_text(
        json.dumps({"id": "lost", "note": "红石测试"}), encoding="utf-8"
    )

    found = list_instances(game)
    assert list(found) == ["lost"]
    assert found["lost"].note == "红石测试"

def test_instances_are_found_when_the_folder_is_the_versions_dir(ws_tmp) -> None:
    """A picker pointed at `versions/` (or at a plain container) must still see its instances."""
    from launcher.instances import list_instances

    versions = ws_tmp / "versions"
    instance = versions / "1.21.4"
    instance.mkdir(parents=True)
    (instance / "1.21.4.json").write_text('{"id": "1.21.4"}', encoding="utf-8")

    by_versions_dir = list_instances(versions)
    assert list(by_versions_dir) == ["1.21.4"]

    container = ws_tmp / "my-library"
    other = container / "1.20.1"
    other.mkdir(parents=True)
    (other / "1.20.1.json").write_text('{"id": "1.20.1"}', encoding="utf-8")

    by_container = list_instances(container)
    assert list(by_container) == ["1.20.1"]


def test_adding_a_versions_folder_registers_its_parent(ws_tmp) -> None:
    """`add_game_folder` stores a game directory, not whatever folder the dialog returned."""
    from launcher.config import LauncherConfig

    versions = ws_tmp / ".minecraft" / "versions"
    instance = versions / "1.21.4"
    instance.mkdir(parents=True)
    (instance / "1.21.4.json").write_text('{"id": "1.21.4"}', encoding="utf-8")

    cfg = LauncherConfig()
    folder, created = cfg.add_game_folder(versions)
    assert created is True
    assert folder.path == ws_tmp / ".minecraft"
