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

"""Archive admission and publication at the three public installation entry points."""

import hashlib
import json
import shutil
import stat
import zipfile
from types import SimpleNamespace

import pytest

from launcher import instances
from launcher.java import install as java
from launcher.meta.rules import Platform
from launcher.mods import modpacks
from tests.test_instances import _write_version


def _java_install(root, archive, monkeypatch):
    downloads = root / "downloads"
    downloads.mkdir(parents=True)
    shutil.copyfile(archive, downloads / "test.zip")
    asset = java.JavaAsset(
        "test", "windows", "x64", "jre", "https://example.invalid/test.zip",
        "test.zip", archive.stat().st_size, hashlib.sha256(archive.read_bytes()).hexdigest(),
    )
    monkeypatch.setattr(java, "fetch_assets", lambda *a, **kw: [asset])
    monkeypatch.setattr(java, "probe_java_major", lambda *a, **kw: None)
    return java.install_java(
        21, runtime_dir=root, platform=Platform(os="windows", arch="x64", version="10")
    )


def _install_pack(game, archive, monkeypatch):
    _write_version(game, "1.20.1")
    candidate = SimpleNamespace(version_id="v", version_number="1", game_versions=["1.20.1"])
    monkeypatch.setattr(modpacks, "fetch_versions", lambda slug: [candidate])
    monkeypatch.setattr(modpacks, "pick_file", lambda version: SimpleNamespace(url="mock"))

    def download(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(archive, dest)

    monkeypatch.setattr(modpacks, "_download_direct", download)
    return modpacks.install_modpack(
        "pack", game_dir=game, cache_dir=game / "cache", mod_version_id="v"
    )


def _index(path="mods/item.jar"):
    return json.dumps({
        "name": "Pack",
        "dependencies": {"minecraft": "1.20.1"},
        "files": [{"path": path, "downloads": ["https://example.invalid/item.jar"]}],
    })


@pytest.mark.parametrize("entry", ["instance", "mrpack", "java"])
@pytest.mark.parametrize("bad", ["../outside", r"..\outside", "/absolute", "C:drive", "link"])
def test_archive_rejected_before_extracting_the_first_member(ws_tmp, monkeypatch, entry, bad):
    archive = ws_tmp / "input.zip"
    prefix = {"instance": "", "mrpack": "overrides/", "java": "jdk/"}[entry]
    with zipfile.ZipFile(archive, "w") as zf:
        if entry == "instance":
            zf.writestr("minepick.json", '{"id":"Pack"}')
        if entry == "mrpack":
            zf.writestr("modrinth.index.json", _index())
        zf.writestr(prefix + "first.txt", "must not be extracted")
        member = zipfile.ZipInfo(prefix + bad)
        if bad == "link":
            member.create_system = 3
            member.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(member, "outside")

    original = zipfile.ZipFile.open

    def checked_open(self, member, *args, **kwargs):
        name = getattr(member, "filename", member)
        if name.endswith("first.txt"):
            pytest.fail("opened a payload before rejecting a later unsafe member")
        return original(self, member, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "open", checked_open)
    if entry == "instance":
        with pytest.raises(instances.InstancesError):
            instances.import_instance(archive, ws_tmp)
    elif entry == "mrpack":
        with pytest.raises(modpacks.ModsError):
            _install_pack(ws_tmp, archive, monkeypatch)
    else:
        with pytest.raises(java.JavaError):
            _java_install(ws_tmp, archive, monkeypatch)
    assert not (ws_tmp / "versions" / "Pack").exists()
    assert not (ws_tmp / "java-21").exists()


def test_instance_metadata_cannot_move_an_external_jar(ws_tmp):
    archive = ws_tmp / "input.zip"
    versions = ws_tmp / "versions"
    versions.mkdir()
    sentinel = versions / "original.jar"
    sentinel.write_bytes(b"keep")
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("minepick.json", '{"id":"../original","display_name":"Pack"}')
    with pytest.raises(instances.InstancesError):
        instances.import_instance(archive, ws_tmp)
    assert sentinel.read_bytes() == b"keep"
    assert not (versions / "Pack").exists()


def test_instance_interrupted_during_extraction_stays_unpublished(ws_tmp, monkeypatch):
    archive = ws_tmp / "input.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("minepick.json", '{"id":"Pack"}')
        zf.writestr("first.txt", "first")
        zf.writestr("last.txt", "last")
    original = zipfile.ZipFile.open

    def fail_last(self, member, *args, **kw):
        if getattr(member, "filename", member) == "last.txt":
            raise PermissionError("busy")
        return original(self, member, *args, **kw)

    monkeypatch.setattr(zipfile.ZipFile, "open", fail_last)
    with pytest.raises((OSError, instances.InstancesError)):
        instances.import_instance(archive, ws_tmp)
    assert not list((ws_tmp / "versions").iterdir())


def test_pack_checks_index_before_creating_instance_or_downloading_files(ws_tmp, monkeypatch):
    archive = ws_tmp / "input.mrpack"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("modrinth.index.json", _index("../outside.jar"))
    monkeypatch.setattr(
        modpacks.Downloader, "download", lambda *a, **kw: pytest.fail("unsafe task submitted")
    )
    with pytest.raises(modpacks.ModsError):
        _install_pack(ws_tmp, archive, monkeypatch)
    assert not (ws_tmp / "versions" / "Pack").exists()


@pytest.mark.parametrize("fail", [False, True])
def test_pack_only_publishes_complete_contents(ws_tmp, monkeypatch, fail):
    archive = ws_tmp / "input.mrpack"
    target = ws_tmp / "versions" / "Pack"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("modrinth.index.json", _index())
        zf.writestr("overrides/config/test.txt", "custom")

    def download(self, tasks, **kw):
        assert not target.exists()
        dest = tasks[0].dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"item")
        return SimpleNamespace(failed=["item"] if fail else [])

    monkeypatch.setattr(modpacks.Downloader, "download", download)
    if fail:
        with pytest.raises(modpacks.ModsError):
            _install_pack(ws_tmp, archive, monkeypatch)
        assert not target.exists()
        assert {p.name for p in target.parent.iterdir()} == {"1.20.1"}
    else:
        _install_pack(ws_tmp, archive, monkeypatch)
        assert (target / "mods/item.jar").read_bytes() == b"item"
        assert (target / "config/test.txt").read_text() == "custom"
        assert (target / "Pack.json").is_file()


def test_bad_java_archive_does_not_discard_the_previous_tree(ws_tmp, monkeypatch):
    old = ws_tmp / "java-21" / "bin" / "java.exe"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"previous")
    archive = ws_tmp / "input.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("jdk/bin/java.exe", "candidate")
    with pytest.raises(java.JavaError):
        _java_install(ws_tmp, archive, monkeypatch)
    assert old.read_bytes() == b"previous"
