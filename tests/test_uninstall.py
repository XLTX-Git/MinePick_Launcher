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

"""Version uninstall (uninstall_version / list_installed_versions / dependents)."""

import json

import pytest

from launcher.install import (
    find_version_dependents,
    list_installed_versions,
    uninstall_version,
)
from launcher.meta import MetaError


def _prepare(ws_tmp):
    game = ws_tmp / "mc"
    versions = game / "versions"
    vdir = versions / "1.20.1"
    vdir.mkdir(parents=True)
    (vdir / "1.20.1.json").write_text(json.dumps({"id": "1.20.1"}), encoding="utf-8")
    (vdir / "1.20.1.jar").write_bytes(b"jar")
    # a Fabric profile that depends on 1.20.1
    fab = versions / "fabric-loader-0.19.3-1.20.1"
    fab.mkdir(parents=True)
    (fab / "fabric-loader-0.19.3-1.20.1.json").write_text(
        json.dumps({"id": "fabric-loader-0.19.3-1.20.1", "inheritsFrom": "1.20.1"}),
        encoding="utf-8",
    )
    # an empty directory without a json is not considered installed
    (versions / "empty-dir").mkdir()
    return game, versions, vdir, fab


def test_list_and_dependents(ws_tmp):
    game, _versions, _vdir, _fab = _prepare(ws_tmp)
    assert list_installed_versions(game) == ["1.20.1", "fabric-loader-0.19.3-1.20.1"]
    assert find_version_dependents(game, "1.20.1") == ["fabric-loader-0.19.3-1.20.1"]
    assert find_version_dependents(game, "fabric-loader-0.19.3-1.20.1") == []


def test_delete_warning_includes_switched_and_inherited_profiles_once(ws_tmp):
    from launcher.instances import update_instance

    game, versions, _, fab = _prepare(ws_tmp)
    other = versions / "Other"
    other.mkdir()
    (other / "Other.json").write_text('{"id":"Other"}', encoding="utf-8")
    update_instance("Other", game_dir=game, base_version="1.20.1")
    update_instance(fab.name, game_dir=game, base_version="1.20.1")
    assert find_version_dependents(game, "1.20.1") == ["Other", fab.name]


def test_unconfirmed_instance_delete_refuses_both_kinds_of_dependency(ws_tmp):
    from launcher.instances import InstancesError, delete_instance, update_instance

    game, versions, original, fab = _prepare(ws_tmp)
    other = versions / "Other"
    other.mkdir()
    (other / "Other.json").write_text('{"id":"Other"}', encoding="utf-8")
    update_instance("Other", game_dir=game, base_version="1.20.1")
    with pytest.raises(InstancesError) as error:
        delete_instance("1.20.1", game)
    assert fab.name in str(error.value) and "Other" in str(error.value)
    assert original.is_dir()


def test_uninstall_removes_dir_and_reports_dependents(ws_tmp):
    game, _versions, vdir, fab = _prepare(ws_tmp)
    deps = uninstall_version("1.20.1", game)
    assert deps == ["fabric-loader-0.19.3-1.20.1"]
    assert not vdir.exists()
    assert fab.exists()  # other profile directories are kept
    assert list_installed_versions(game) == ["fabric-loader-0.19.3-1.20.1"]
    with pytest.raises(MetaError):
        uninstall_version("1.20.1", game)  # already uninstalled


def test_renamed_profile_counts_as_installed_and_as_a_dependent(ws_tmp):
    game, versions, _vdir, _fab = _prepare(ws_tmp)
    hand = versions / "我的整合包"
    hand.mkdir()
    (hand / "version.json").write_text(
        json.dumps({"id": "我的整合包", "inheritsFrom": "1.20.1"}), encoding="utf-8"
    )

    assert list_installed_versions(game) == [
        "1.20.1",
        "fabric-loader-0.19.3-1.20.1",
        "我的整合包",
    ]
    assert find_version_dependents(game, "1.20.1") == [
        "fabric-loader-0.19.3-1.20.1",
        "我的整合包",
    ]
