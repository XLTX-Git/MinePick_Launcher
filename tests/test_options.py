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

"""options.txt writes: one key at a time, style-preserving, atomic, never fatal."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from launcher.launch import options
from launcher.launch.command import _ensure_options_lang
from launcher.launch.options import OptionWriteResult, ensure_option, option_present


def test_concurrent_feel_and_language_edits_share_a_path_lock(ws_tmp, monkeypatch):
    path = ws_tmp / "options.txt"
    path.write_text("lang:en_us\nfov:0.2\n", encoding="utf-8")
    (ws_tmp / "alias").mkdir()
    alias = ws_tmp / "alias" / ".." / "options.txt"
    first_read = threading.Event()
    second_started = threading.Event()
    second_finished = threading.Event()
    original_read = options._read_text

    def hold_first_snapshot(file):
        snapshot = original_read(file)
        if not first_read.is_set():
            first_read.set()
            # An unlocked writer can finish while the first still holds an old snapshot.
            assert second_started.wait(5)
            second_finished.wait(1)
        return snapshot

    def set_language():
        second_started.set()
        _ensure_options_lang(alias, "zh_cn")
        second_finished.set()

    monkeypatch.setattr(options, "_read_text", hold_first_snapshot)
    with ThreadPoolExecutor(max_workers=2) as pool:
        feel = pool.submit(options.apply_options, path, {"fov": "0.6"})
        assert first_read.wait(5)
        language = pool.submit(set_language)
        assert feel.result(timeout=8) is OptionWriteResult.WRITTEN
        language.result(timeout=8)
    assert path.read_text(encoding="utf-8") == "lang:zh_cn\nfov:0.6\n"
    assert (ws_tmp / "options.txt.bak").read_text(encoding="utf-8") == "lang:en_us\nfov:0.2\n"


def test_edit_retries_an_external_change_just_before_replace(ws_tmp, monkeypatch):
    path = ws_tmp / "options.txt"
    path.write_text("fov:0.2\n", encoding="utf-8")
    sync = options.os.fsync
    calls = []

    def external_edit(fd):
        sync(fd)
        if not calls:
            path.write_text("fov:0.7\n", encoding="utf-8")
        calls.append(fd)

    monkeypatch.setattr(options.os, "fsync", external_edit)
    assert ensure_option(path, "lang", "zh_cn") is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == "fov:0.7\nlang:zh_cn\n"
    assert not list(ws_tmp.glob("*.tmp"))


def test_continuous_external_edits_are_not_overwritten(ws_tmp, monkeypatch):
    path = ws_tmp / "options.txt"
    path.write_text("fov:0\n", encoding="utf-8")
    sync = options.os.fsync
    calls = []

    def external_edit(fd):
        sync(fd)
        calls.append(fd)
        path.write_text(f"fov:{len(calls)}\n", encoding="utf-8")

    monkeypatch.setattr(options.os, "fsync", external_edit)
    assert ensure_option(path, "lang", "zh_cn") is OptionWriteResult.FAILED
    assert 1 < len(calls) <= 5
    assert path.read_text(encoding="utf-8") == f"fov:{len(calls)}\n"
    assert not list(ws_tmp.glob("*.tmp"))


def test_option_present_matches_the_exact_key_and_missing_file_is_false(ws_tmp):
    path = ws_tmp / "options.txt"
    assert option_present(path, "onboardAccessibility") is False
    path.write_text("onboardAccessibility:true\nnarrator:1\n", encoding="utf-8")
    assert option_present(path, "onboardAccessibility") is True
    assert option_present(path, "narrator") is True
    assert option_present(path, "onboard") is False  # not a prefix match


def test_option_present_reads_a_bom_file_and_survives_a_read_failure(ws_tmp, monkeypatch):
    path = ws_tmp / "options.txt"
    path.write_bytes(b"\xef\xbb\xbfonboardAccessibility:true\r\n")
    assert option_present(path, "onboardAccessibility") is True

    def broken_read(_self, **_kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr(type(path), "read_text", broken_read)
    assert option_present(path, "narrator") is False


def test_key_with_space_after_colon_keeps_that_style(ws_tmp):
    path = ws_tmp / "options.txt"
    path.write_text("fov:70\nkey: 1\ngamma:1.0\n", encoding="utf-8")
    assert ensure_option(path, "key", "2") is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == "fov:70\nkey: 2\ngamma:1.0\n"


def test_only_the_target_key_is_replaced(ws_tmp):
    path = ws_tmp / "options.txt"
    path.write_text("key: 1\nkey_extra: 9\n", encoding="utf-8")
    assert ensure_option(path, "key", "2") is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == "key: 2\nkey_extra: 9\n"


def test_new_file_has_no_bom_and_ends_with_lf(ws_tmp):
    path = ws_tmp / "options.txt"
    assert ensure_option(path, "onboardAccessibility", "true") is OptionWriteResult.WRITTEN
    assert path.read_bytes() == b"onboardAccessibility:true\n"
    assert not path.with_name(path.name + ".bak").exists()


def test_bom_and_crlf_are_normalized_on_write(ws_tmp):
    path = ws_tmp / "options.txt"
    path.write_bytes(b"\xef\xbb\xbfkey: 1\r\nother: 2\r\n")
    assert ensure_option(path, "key", "2") is OptionWriteResult.WRITTEN
    assert path.read_bytes() == b"key: 2\nother: 2\n"


def test_same_value_is_unchanged_and_creates_no_backup(ws_tmp):
    path = ws_tmp / "options.txt"
    path.write_text("key: 1\n", encoding="utf-8")
    assert ensure_option(path, "key", "1") is OptionWriteResult.UNCHANGED
    assert path.read_text(encoding="utf-8") == "key: 1\n"
    assert not path.with_name(path.name + ".bak").exists()


def test_first_write_creates_one_backup_and_never_overwrites_it(ws_tmp):
    path = ws_tmp / "options.txt"
    backup = path.with_name(path.name + ".bak")
    path.write_text("key: 1\n", encoding="utf-8")
    assert ensure_option(path, "key", "2") is OptionWriteResult.WRITTEN
    assert backup.read_text(encoding="utf-8") == "key: 1\n"

    path.write_text("key: 2\n", encoding="utf-8")
    assert ensure_option(path, "key", "3") is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == "key: 3\n"
    assert backup.read_text(encoding="utf-8") == "key: 1\n"


def test_missing_final_newline_is_preserved_when_appending(ws_tmp):
    path = ws_tmp / "options.txt"
    path.write_text("fov:70", encoding="utf-8")
    assert ensure_option(path, "key", "1") is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == "fov:70\nkey:1"
    assert not path.read_text(encoding="utf-8").endswith("\n")


def test_missing_final_newline_is_preserved_when_replacing(ws_tmp):
    path = ws_tmp / "options.txt"
    path.write_text("key:1", encoding="utf-8")
    assert ensure_option(path, "key", "2") is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == "key:2"


def test_read_only_file_fails_without_raising_and_keeps_the_original(ws_tmp, caplog):
    path = ws_tmp / "options.txt"
    original = "key: 1\n"
    path.write_text(original, encoding="utf-8")
    path.chmod(0o444)
    try:
        with caplog.at_level(logging.WARNING, logger="launcher.launch.options"):
            result = ensure_option(path, "key", "2")
        assert result is OptionWriteResult.FAILED
        assert path.read_text(encoding="utf-8") == original
        assert not path.with_name(path.name + ".bak").exists()
        assert "read-only" in caplog.text
    finally:
        path.chmod(0o666)


def test_read_only_language_file_does_not_fail_the_launch(ws_tmp, caplog):
    path = ws_tmp / "options.txt"
    original = "fov:70\nlang:en_us\n"
    path.write_text(original, encoding="utf-8")
    path.chmod(0o444)
    try:
        with caplog.at_level(logging.WARNING):
            _ensure_options_lang(path, "zh_cn")  # must return, not raise
        assert path.read_text(encoding="utf-8") == original
        assert "continuing the launch" in caplog.text
    finally:
        path.chmod(0o666)


def test_language_write_swallows_an_unexpected_writer_error(ws_tmp, monkeypatch, caplog):
    path = ws_tmp / "options.txt"

    def _boom(*_args, **_kwargs):
        raise OSError("locked by another process")

    monkeypatch.setattr("launcher.launch.command.ensure_option", _boom)
    with caplog.at_level(logging.WARNING):
        _ensure_options_lang(path, "zh_cn")  # must return, not raise
    assert "continuing the launch" in caplog.text


def test_language_write_uses_the_same_option_writer(ws_tmp):
    path = ws_tmp / "options.txt"
    path.write_text("fov:70\nlang:en_us\n", encoding="utf-8")
    _ensure_options_lang(path, "zh_cn")
    assert path.read_text(encoding="utf-8") == "fov:70\nlang:zh_cn\n"
    # The new writer did the work, including the one-time backup.
    assert path.with_name(path.name + ".bak").read_text(encoding="utf-8") == (
        "fov:70\nlang:en_us\n"
    )


def test_apply_options_updates_several_keys_in_place_and_appends_the_rest(ws_tmp):
    from launcher.launch.options import apply_options

    path = ws_tmp / "options.txt"
    path.write_text("version:3700\nfov:70\nkey: 1\nmouseSensitivity:0.5\n", encoding="utf-8")
    result = apply_options(
        path, {"fov": "0.25", "key": "2", "mouseSensitivity": "0.5", "bobView": "false"}
    )
    assert result is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == (
        "version:3700\nfov:0.25\nkey: 2\nmouseSensitivity:0.5\nbobView:false\n"
    )
    # One backup, holding the whole pre-write file.
    assert path.with_name(path.name + ".bak").read_text(encoding="utf-8") == (
        "version:3700\nfov:70\nkey: 1\nmouseSensitivity:0.5\n"
    )


def test_apply_options_rewrites_every_duplicate_of_a_key(ws_tmp):
    from launcher.launch.options import apply_options

    path = ws_tmp / "options.txt"
    path.write_text("fov:70\ngamma:0.5\nfov:60\n", encoding="utf-8")
    assert apply_options(path, {"fov": "0.25"}) is OptionWriteResult.WRITTEN
    assert path.read_text(encoding="utf-8") == "fov:0.25\ngamma:0.5\nfov:0.25\n"


def test_apply_options_no_op_cases_do_not_touch_the_file(ws_tmp):
    from launcher.launch.options import apply_options

    path = ws_tmp / "options.txt"
    assert apply_options(path, {}) is OptionWriteResult.UNCHANGED
    assert not path.exists()
    path.write_text("fov:0.25\n", encoding="utf-8")
    assert apply_options(path, {"fov": "0.25"}) is OptionWriteResult.UNCHANGED
    assert not path.with_name(path.name + ".bak").exists()


def test_apply_options_rejects_newlines_and_reports_a_read_only_file(ws_tmp):
    from launcher.launch.options import apply_options

    path = ws_tmp / "options.txt"
    assert apply_options(path, {"bad\nkey": "1"}) is OptionWriteResult.FAILED
    assert apply_options(path, {"fov": "bad\nvalue"}) is OptionWriteResult.FAILED
    assert not path.exists()
    path.write_text("fov:70\n", encoding="utf-8")
    path.chmod(0o444)
    try:
        assert apply_options(path, {"fov": "0.25"}) is OptionWriteResult.FAILED
        assert path.read_text(encoding="utf-8") == "fov:70\n"
    finally:
        path.chmod(0o666)
