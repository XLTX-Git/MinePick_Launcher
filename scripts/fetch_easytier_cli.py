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

"""Fetch the EasyTier CLI that the packaged EXE carries.

Run once before ``pyinstaller build_exe.spec`` (and again after bumping the pinned version in
``launcher/link/easytier.py``):

    python scripts/fetch_easytier_cli.py                 # official release asset
    python scripts/fetch_easytier_cli.py --archive X.zip # reuse a measured copy

The archive is verified against the pinned size and SHA-256 before it is opened, the extracted CLI is
verified against its own size and SHA-256, and only then is it written to ``build/easytier/``. That
directory is git-ignored: the binary is a build input, not a source file, and the release build is the
only thing that redistributes it (with the LGPL-3.0 notice in THIRD_PARTY_NOTICES.md).

Without this step the spec still builds: the EXE simply has no bundled CLI and falls back to the
on-demand download at runtime.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from launcher.link.easytier import (
    EASYTIER_MIRRORS,
    EASYTIER_PACKAGE,
    verify_archive,
)

OUTPUT_DIR = ROOT / "build" / "easytier"
METADATA_NAME = "installed.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _already_valid(target: Path) -> bool:
    if not target.is_file():
        return False
    package = EASYTIER_PACKAGE
    return (
        target.stat().st_size == package.executable_size
        and sha256_file(target) == package.executable_sha256
    )


def _download(destination: Path) -> None:
    import httpx

    package = EASYTIER_PACKAGE
    errors: list[str] = []
    for mirror in EASYTIER_MIRRORS:
        url = mirror.url(package.version, package.asset)
        try:
            with (
                httpx.Client(timeout=180.0, follow_redirects=True) as client,
                client.stream("GET", url) as response,
                destination.open("wb") as handle,
            ):
                response.raise_for_status()
                for chunk in response.iter_bytes(1 << 16):
                    handle.write(chunk)
            if verify_archive(destination, package):
                return
            errors.append(f"{mirror.key}: hash or size mismatch")
        except Exception as exc:  # noqa: BLE001 - every mirror failure is just a reason to try the next
            errors.append(f"{mirror.key}: {type(exc).__name__}: {exc}")
        finally:
            destination.unlink(missing_ok=True)
    raise SystemExit("could not fetch the EasyTier archive:\n  " + "\n  ".join(errors))


def _extract(archive: Path, target: Path) -> None:
    package = EASYTIER_PACKAGE
    with zipfile.ZipFile(archive) as bundle:
        members = [item for item in bundle.infolist() if item.filename.endswith(package.executable)]
        if len(members) != 1:
            raise SystemExit(f"expected exactly one {package.executable} in the archive, found {len(members)}")
        target.write_bytes(bundle.read(members[0]))
    if target.stat().st_size != package.executable_size:
        target.unlink(missing_ok=True)
        raise SystemExit("the extracted CLI has the wrong size")
    if sha256_file(target) != package.executable_sha256:
        target.unlink(missing_ok=True)
        raise SystemExit("the extracted CLI has the wrong SHA-256")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, help="reuse this archive instead of downloading")
    parser.add_argument("--force", action="store_true", help="re-extract even when the CLI is valid")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUTPUT_DIR / EASYTIER_PACKAGE.executable
    if _already_valid(target) and not args.force:
        print(f"cached: {target} ({target.stat().st_size} bytes)")
        return 0

    if args.archive is not None:
        archive = args.archive
        if not verify_archive(archive, EASYTIER_PACKAGE):
            raise SystemExit(f"{archive} does not match the pinned size and SHA-256")
    else:
        archive = OUTPUT_DIR / EASYTIER_PACKAGE.asset
        print(f"downloading {EASYTIER_PACKAGE.asset} ...")
        _download(archive)

    _extract(archive, target)
    (OUTPUT_DIR / METADATA_NAME).write_text(
        json.dumps(
            {"version": EASYTIER_PACKAGE.version, "source": EASYTIER_PACKAGE.asset},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"ready: {target} ({target.stat().st_size} bytes, v{EASYTIER_PACKAGE.version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
