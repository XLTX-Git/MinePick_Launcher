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

"""Token encryption vault and AccountStore encryption/decryption tests."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from launcher import config as config_mod
from launcher.auth import secure
from launcher.auth.models import Account, MicrosoftTokens
from launcher.auth.storage import AccountStore


def test_vault_roundtrip(ws_tmp, monkeypatch):
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data"))
    monkeypatch.delenv(secure.ENV_PASSWORD, raising=False)
    secure.forget_password()
    secure.create_vault("secret")
    assert secure.vault_exists()
    assert secure.verify_password("secret")
    assert not secure.verify_password("wrong")
    blob = secure.encrypt_token_blob('{"a":1}')
    assert blob.startswith(secure.CIPHER_PREFIX)
    assert secure.decrypt_token_blob(blob) == '{"a":1}'


def test_vault_env_password(ws_tmp, monkeypatch):
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data2"))
    monkeypatch.setenv(secure.ENV_PASSWORD, "pw")
    secure.forget_password()
    secure.create_vault("pw")
    secure.forget_password()  # relies only on the environment variable
    blob = secure.encrypt_token_blob("hello")
    assert secure.decrypt_token_blob(blob) == "hello"


def test_account_store_encryption_roundtrip(ws_tmp, monkeypatch):
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data3"))
    monkeypatch.delenv(secure.ENV_PASSWORD, raising=False)
    secure.forget_password()
    cfg, cfg_path = config_mod.load()
    cfg.token_encryption = True
    config_mod.save(cfg, cfg_path)
    secure.create_vault("pw")
    store = AccountStore()
    account = Account(
        id="id1",
        type="microsoft",
        username="Steve",
        uuid="u-1",
        created_at=1.0,
        tokens=MicrosoftTokens(ms_access_token="ms-tok", mc_access_token="mc-tok"),
    )
    store.save({"id1": account})
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    entry = raw["accounts"]["id1"]
    assert "tokens" not in entry
    assert entry["tokens_enc"].startswith(secure.CIPHER_PREFIX)
    loaded = store.load()
    assert loaded["id1"].tokens is not None
    assert loaded["id1"].tokens.ms_access_token == "ms-tok"
    # after disabling encryption, writes back plaintext
    cfg.token_encryption = False
    config_mod.save(cfg, cfg_path)
    store.save(loaded)
    raw2 = json.loads(store.path.read_text(encoding="utf-8"))
    assert raw2["accounts"]["id1"]["tokens"]["ms_access_token"] == "ms-tok"


@pytest.mark.parametrize(
    "failure", ["locked", "before_commit", "after_commit", "vault_locked", "none"]
)
def test_password_change_keeps_a_readable_account_after_restart(ws_tmp, monkeypatch, failure):
    """The accounts replacement is the commit point, even if the process dies on either side."""
    from gui.pages import settings_page

    class Interrupted(BaseException):
        pass

    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp))
    monkeypatch.delenv(secure.ENV_PASSWORD, raising=False)
    monkeypatch.setattr(secure, "_password", None)
    monkeypatch.setattr(settings_page, "set_app_status", lambda *args: None)
    cfg, path = config_mod.load()
    cfg.token_encryption = True
    config_mod.save(cfg, path)
    secure.create_vault("old")
    store = AccountStore()
    account = Account(
        id="one", type="microsoft", username="Steve", uuid="u", created_at=1.0,
        tokens=MicrosoftTokens(mc_access_token="example-token"),
    )
    store.save({account.id: account})
    page = SimpleNamespace(
        _prompt_current_password=lambda: "old", _prompt_new_password=lambda: "new"
    )
    replace = Path.replace
    attempted = []

    def interrupt(source, target):
        if failure == "vault_locked" and target.name == secure.VAULT_FILENAME:
            raise PermissionError("accounts.key is busy")
        if target == store.path:
            attempted.append(True)
            if failure == "locked":
                raise PermissionError("accounts.json is busy")
            if failure == "before_commit":
                raise Interrupted
            if failure == "after_commit":
                replace(source, target)
                raise Interrupted
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", interrupt)
        if failure in ("before_commit", "after_commit"):
            with pytest.raises(Interrupted):
                settings_page.SettingsPage._change_password(page)
        else:
            settings_page.SettingsPage._change_password(page)
        if failure == "vault_locked":
            secure.forget_password()
            assert secure.unlock_vault("new")
            assert store.load() == {account.id: account}
    assert attempted
    if failure == "locked":
        assert store.load() == {account.id: account}
    secure.forget_password()
    expected = "old" if failure in ("locked", "before_commit") else "new"
    assert secure.unlock_vault(expected)
    assert not secure.verify_password("new" if expected == "old" else "old")
    assert AccountStore().load() == {account.id: account}
    assert "example-token" not in store.path.read_text(encoding="utf-8")


def test_cli_vault_error_no_traceback(ws_tmp, monkeypatch, capsys):
    """When token encryption is on but no password is provided, the CLI prints a friendly error and returns 1 (no traceback)."""
    from launcher import config as config_mod
    from launcher.auth.models import Account, MicrosoftTokens
    from launcher.cli import main

    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data5"))
    monkeypatch.delenv(secure.ENV_PASSWORD, raising=False)
    secure.forget_password()
    cfg, cfg_path = config_mod.load()
    cfg.token_encryption = True
    config_mod.save(cfg, cfg_path)
    secure.create_vault("pw")
    store = AccountStore()
    account = Account(
        id="id1",
        type="microsoft",
        username="Steve",
        uuid="u-1",
        created_at=1.0,
        tokens=MicrosoftTokens(ms_access_token="ms-tok"),
    )
    store.save({"id1": account})
    secure.forget_password()  # simulate the locked state

    code = main(["whoami"])
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert "错误" in captured.err


def test_offline_account_stays_plaintext(ws_tmp, monkeypatch):
    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data4"))
    monkeypatch.delenv(secure.ENV_PASSWORD, raising=False)
    secure.forget_password()
    cfg, cfg_path = config_mod.load()
    cfg.token_encryption = True
    config_mod.save(cfg, cfg_path)
    secure.create_vault("pw")
    store = AccountStore()
    offline = Account(
        id="off", type="offline", username="Player", uuid="u-2", created_at=1.0
    )
    store.save({"off": offline})
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert "tokens_enc" not in raw["accounts"]["off"]
    loaded = store.load()
    assert loaded["off"].username == "Player"

def test_cli_offline_login_locked(ws_tmp, monkeypatch, capsys):
    """Offline login is blocked by the gate: exit code 1 + a friendly message (no account created)."""
    from launcher import config as config_mod
    from launcher.cli import main

    monkeypatch.setenv("MCLAUNCHER_DATA_DIR", str(ws_tmp / "data6"))
    monkeypatch.setattr(config_mod, "offline_mode_allowed", lambda: False)
    code = main(["login", "--offline", "Steve"])
    captured = capsys.readouterr()
    assert code == 1
    assert "离线模式" in captured.err
    assert AccountStore().load() == {}  # no account created

