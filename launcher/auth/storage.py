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

"""Account persistence: accounts.json under the launcher data directory.

Token storage: when token_encryption=False, tokens are saved in plaintext (same as
mainstream open-source launchers); when enabled, they are encrypted with a password
(cryptography Fernet + PBKDF2, see launcher.auth.secure), and a Microsoft account's
tokens field is replaced by tokens_enc (enc:v1:<b64> ciphertext).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from pydantic import ValidationError

from launcher import paths
from launcher.auth import secure
from launcher.auth.models import Account

ACCOUNTS_FILENAME = "accounts.json"


class AccountStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.launcher_dir() / ACCOUNTS_FILENAME

    def load(self) -> dict[str, Account]:
        with secure.vault_lock:
            return self._load()

    def _load(self) -> dict[str, Account]:
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "accounts" in raw:
            raw = raw["accounts"]
        if not isinstance(raw, dict):
            return {}
        accounts: dict[str, Account] = {}
        for key, value in raw.items():
            if not isinstance(value, dict):
                continue
            entry = dict(value)
            if "tokens_enc" in entry and entry.get("tokens") is None:
                from launcher.auth.secure import VaultError, decrypt_token_blob
                from launcher.i18n import tr_core

                try:
                    entry["tokens"] = json.loads(
                        decrypt_token_blob(str(entry["tokens_enc"]))
                    )
                except VaultError as exc:
                    raise VaultError(
                        tr_core("vault.account_decrypt_failed", key, str(exc))
                    ) from exc
            entry.pop("tokens_enc", None)
            try:
                accounts[str(key)] = Account.model_validate(entry)
            except ValidationError:
                logging.getLogger(__name__).warning("忽略损坏的账号记录: %s", key)
        return accounts

    def save(self, accounts: dict[str, Account]) -> Path:
        with secure.vault_lock:
            secure._vault_path(for_write=True)
            return self._save(accounts)

    def change_password(self, current: str, new: str) -> None:
        """Commit the new ciphertext and its vault selector in one accounts.json replace."""
        if self.path != paths.launcher_dir() / ACCOUNTS_FILENAME:
            raise ValueError("Only the launcher account store can rotate the shared vault")
        with secure.vault_lock:
            if not secure.unlock_vault(current):
                from launcher.i18n import tr_core

                raise secure.VaultError(tr_core("vault.wrong_password"))
            accounts = self._load()
            vault = secure._vault_path(for_write=True)
            pending = vault.with_name(vault.name + ".pending")
            key, salt = secure._write_vault(pending, new)
            self._save(accounts, key=key, vault_salt=salt)
            secure.set_password(new)
            secure._vault_path()  # promote now or finish on the next read after a lock

    def _save(
        self, accounts: dict[str, Account], *, key: bytes | None = None, vault_salt: str = ""
    ) -> Path:
        from launcher import config as config_mod
        from launcher.auth.secure import encrypt_token_blob

        cfg, _ = config_mod.load()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload_accounts: dict[str, dict] = {}
        for account_id, account in accounts.items():
            dump = account.model_dump(mode="json")
            if (
                (cfg.token_encryption or key is not None)
                and account.type == "microsoft"
                and account.tokens is not None
            ):
                blob = json.dumps(dump.pop("tokens"), ensure_ascii=False)
                dump["tokens_enc"] = encrypt_token_blob(blob, key=key)
            else:
                dump.pop("tokens_enc", None)
            payload_accounts[account_id] = dump
        payload = {"version": 1, "accounts": payload_accounts}
        if vault_salt:
            payload["vault_salt"] = vault_salt
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("w", encoding="utf-8", newline="") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(self.path)
        return self.path
