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

"""Identifiers for the rules in the knowledge base.

A rule is named after what it means (``out_of_memory``, ``mixin_failure``,
``java_missing``), not numbered. A name survives everything a number does not:
reordering the rule file, adding a rule in the middle, retiring one without
leaving a hole that asks "what was 0104?", and a log line somebody reads months
later without the table beside them. It is also the reason no identifier is
rendered anywhere: a name is for the people who add rules, the user gets the
cause in their own language.

``unknown`` is the one reserved id: the engine synthesises it when the
knowledge base has no answer (nothing analysable, or nothing matched).
"""

from __future__ import annotations

import re

UNKNOWN_ID = "unknown"

RESERVED_IDS = frozenset({UNKNOWN_ID})

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


def validate_id(rule_id: str) -> str | None:
    """Return an error message when `rule_id` is unusable, else None."""
    if not isinstance(rule_id, str) or not _ID_RE.match(rule_id):
        return (
            f"invalid rule id {rule_id!r}: expected lower_snake_case letters and digits, "
            "starting with a letter"
        )
    if rule_id in RESERVED_IDS:
        return f"rule id {rule_id!r} is reserved for the engine"
    return None
