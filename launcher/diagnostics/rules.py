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

"""The knowledge base: load and validate ``data/rules.json``.

The rules are **plain data** — adding a finding never touches code. Loading is
strict on purpose: a typo in an id, a source or a regex must fail loudly at
startup/test time instead of silently disabling a rule.

Validation raises :class:`RulesError` for

* a duplicate id, an id that is not lower_snake_case, or the reserved ``unknown``;
* an unknown phase, source, confidence or key (anywhere in the file);
* an uncompilable regex;
* a rule whose matcher is empty;
* a malformed advice list.

Matching stays bounded: every matcher is applied to single lines of an already
windowed log (see ``prepare.py``), so a regex never sees an unbounded input.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from launcher import paths
from launcher.diagnostics.causes import is_known_cause
from launcher.diagnostics.prepare import MATCHABLE_KINDS
from launcher.diagnostics.rule_ids import validate_id

_LOGGER = logging.getLogger(__name__)

RULE_RELATIVE_PATH = "launcher/diagnostics/data/rules.json"
#: Default knowledge base (packaging-aware: bundled data under PyInstaller).
RULE_FILE: Path = paths.resource_path(RULE_RELATIVE_PATH)

PHASES = ("launcher", "fatal", "primary", "secondary")
CONFIDENCES = ("high", "medium", "low")
SOURCES = MATCHABLE_KINDS

#: Action types a rule may hand to the UI (the core only describes them).
#: name -> required parameter names (``{}`` placeholders are resolved from facts).
ACTION_TYPES: dict[str, frozenset[str]] = {
    "disable_mod": frozenset({"mod"}),
    "open_mods": frozenset(),
    "set_memory": frozenset({"memory"}),
    "open_help": frozenset({"topic"}),
}
ACTION_KEYS = frozenset({"type"}) | frozenset().union(*ACTION_TYPES.values())

RULE_KEYS = frozenset(
    {"id", "phase", "source", "sources", "match", "cause", "advice", "confidence", "stop", "actions"}
)
MATCH_KEYS = frozenset({"all", "any", "none"})
TOP_KEYS = frozenset({"version", "rules"})
MATCHER_KEYS = frozenset({"regex", "captures"})
#: A pure ``{name}`` entry in an advice list is an argument for the previous key.
_PLACEHOLDER_RE = re.compile(r"^\{[a-z_][a-z0-9_]*\}$")


class RulesError(ValueError):
    """The rule file is missing, unreadable or invalid."""


@dataclass(frozen=True)
class Matcher:
    """One matching primitive: a literal substring or a compiled regex."""

    pattern: str
    regex: bool = False
    #: Turn the named groups of the regex into ``{name}`` placeholders for advice and actions.
    captures: bool = False
    _compiled: re.Pattern[str] | None = field(default=None, repr=False, compare=False)

    def hits(self, line: str) -> bool:
        """Whether one (already clipped) line matches this primitive."""
        if self.regex:
            compiled = self._compiled
            if compiled is None:  # pragma: no cover - only for hand-built matchers
                compiled = re.compile(self.pattern)
            return bool(compiled.search(line))
        return self.pattern in line

    def find_line(self, lines: Iterable[str]) -> str | None:
        """First line matching this primitive (bounded: lines are already clipped)."""
        for line in lines:
            if self.hits(line):
                return line
        return None

    def captures_in(self, line: str) -> dict[str, str]:
        """The regex's named groups for this line (empty when it does not capture)."""
        if not (self.regex and self.captures):
            return {}
        compiled = self._compiled
        if compiled is None:  # pragma: no cover - hand-built matcher
            compiled = re.compile(self.pattern)
        match = compiled.search(line)
        if match is None:
            return {}
        return {key: value.strip() for key, value in match.groupdict().items() if value}


@dataclass(frozen=True)
class RuleAction:
    """One suggested action: a type plus ``{}``-placeholder parameters."""

    kind: str
    params: tuple[tuple[str, str], ...] = ()

    def param(self, name: str) -> str:
        for key, value in self.params:
            if key == name:
                return value
        return ""

    @property
    def i18n_key(self) -> str:
        return f"diagnosis.action.{self.kind}"


@dataclass(frozen=True)
class Rule:
    """One knowledge-base entry (immutable; `order` is the file order)."""

    id: str
    phase: str
    sources: tuple[str, ...]
    cause: str
    advice: tuple[str, ...]
    confidence: str
    stop: bool
    order: int
    actions: tuple[RuleAction, ...] = ()
    all: tuple[Matcher, ...] = ()
    any: tuple[Matcher, ...] = ()
    none: tuple[Matcher, ...] = ()

    @property
    def source(self) -> str:
        """The first source (back-compat for callers that only know one)."""
        return self.sources[0]

    def match_with_captures(self, lines: Sequence[str]) -> tuple[list[str], dict[str, str]] | None:
        """Evidence lines plus every named group the matching regexes captured."""
        found = self.match_lines(lines)
        if found is None:
            return None
        captures: dict[str, str] = {}
        for matcher in (*self.all, *self.any):
            if not matcher.captures:
                continue
            line = matcher.find_line(lines)
            if line is not None:
                # First matcher wins: a precise pattern listed before a looser one must not have its
                # capture overwritten by the looser group (it would shorten "Sodium Extra" to "Sodium").
                for key, value in matcher.captures_in(line).items():
                    captures.setdefault(key, value)
        return found, captures

    def match_lines(self, lines: Sequence[str]) -> list[str] | None:
        """Evidence lines when the rule matches, else None.

        ``all`` must be satisfied by every matcher, ``any`` by at least one and
        ``none`` by no matcher at all — each against the same windowed log.
        """
        hits: list[str] = []
        for matcher in self.all:
            line = matcher.find_line(lines)
            if line is None:
                return None
            hits.append(line)
        if self.any:
            matched_any = False
            for matcher in self.any:
                line = matcher.find_line(lines)
                if line is not None:
                    matched_any = True
                    hits.append(line)
            if not matched_any:
                return None
        for matcher in self.none:
            if matcher.find_line(lines) is not None:
                return None
        # Keep the evidence short and stable (the report shows at most a few lines).
        unique: dict[str, None] = {}
        for line in hits:
            unique.setdefault(line, None)
        return list(unique)


def _fail(message: str) -> None:
    raise RulesError(message)


def _build_matcher(raw: object, where: str) -> Matcher:
    if isinstance(raw, str):
        if not raw:
            _fail(f"{where}: empty matcher")
        return Matcher(pattern=raw)
    if isinstance(raw, dict):
        unknown = set(raw) - MATCHER_KEYS
        if unknown:
            _fail(f"{where}: unknown matcher keys {sorted(unknown)}")
        pattern = raw.get("regex")
        if not isinstance(pattern, str) or not pattern:
            _fail(f"{where}: regex matcher needs a non-empty 'regex' string")
        captures = raw.get("captures", False)
        if not isinstance(captures, bool):
            _fail(f"{where}: 'captures' must be true or false")
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            _fail(f"{where}: uncompilable regex {pattern!r}: {exc}")
        if captures and not compiled.groupindex:
            _fail(f"{where}: 'captures' needs at least one named group in the regex")
        return Matcher(pattern=pattern, regex=True, captures=captures, _compiled=compiled)
    _fail(f"{where}: a matcher must be a string or {{'regex': ...}}")
    raise AssertionError("unreachable")  # pragma: no cover


def _build_matchers(raw: object, where: str) -> tuple[Matcher, ...]:
    if not isinstance(raw, list):
        _fail(f"{where}: expected a list of matchers")
    return tuple(_build_matcher(item, f"{where}[{index}]") for index, item in enumerate(raw))


def _build_rule(raw: object, order: int) -> Rule:
    where = f"rule #{order + 1}"
    if not isinstance(raw, dict):
        _fail(f"{where}: expected an object")
    rule_id = raw.get("id")
    if not isinstance(rule_id, str) or not rule_id:
        _fail(f"{where}: missing 'id'")
    where = f"rule {rule_id}"

    unknown = set(raw) - RULE_KEYS
    if unknown:
        _fail(f"{where}: unknown keys {sorted(unknown)}")

    phase = raw.get("phase")
    if phase not in PHASES:
        _fail(f"{where}: unknown phase {phase!r} (expected one of {list(PHASES)})")
    sources = _build_sources(raw, where)
    confidence = raw.get("confidence")
    if confidence not in CONFIDENCES:
        _fail(f"{where}: unknown confidence {confidence!r} (expected one of {list(CONFIDENCES)})")

    problem = validate_id(rule_id)
    if problem:
        _fail(f"{where}: {problem}")

    cause = raw.get("cause")
    if not isinstance(cause, str) or not cause:
        _fail(f"{where}: missing 'cause' i18n key")
    if not is_known_cause(cause):
        _fail(f"{where}: unknown cause {cause!r} (not declared in causes.py)")
    advice_raw = raw.get("advice")
    if not isinstance(advice_raw, list) or not advice_raw:
        _fail(f"{where}: 'advice' must be a non-empty list of i18n keys")
    for item in advice_raw:
        if not isinstance(item, str) or not item:
            _fail(f"{where}: 'advice' entries must be non-empty strings")
    actions = _build_actions(raw.get("actions", []), where)

    match = raw.get("match")
    if not isinstance(match, dict):
        _fail(f"{where}: missing 'match' object")
    unknown = set(match) - MATCH_KEYS
    if unknown:
        _fail(f"{where}: unknown match keys {sorted(unknown)}")

    all_matchers = _build_matchers(match.get("all", []), f"{where}.match.all")
    any_matchers = _build_matchers(match.get("any", []), f"{where}.match.any")
    none_matchers = _build_matchers(match.get("none", []), f"{where}.match.none")
    if not all_matchers and not any_matchers:
        _fail(f"{where}: empty matcher (needs at least one entry in 'all' or 'any')")

    stop = raw.get("stop", False)
    if not isinstance(stop, bool):
        _fail(f"{where}: 'stop' must be true or false")

    return Rule(
        id=rule_id,
        phase=phase,
        sources=sources,
        cause=cause,
        advice=tuple(advice_raw),
        confidence=confidence,
        stop=stop,
        order=order,
        actions=actions,
        all=all_matchers,
        any=any_matchers,
        none=none_matchers,
    )


def _build_sources(raw: dict, where: str) -> tuple[str, ...]:
    """``source`` (one) or ``sources`` (many) — both name log kinds the rule may read."""
    has_source = "source" in raw
    has_sources = "sources" in raw
    if has_source == has_sources:
        _fail(f"{where}: requires exactly one of 'source' or 'sources'")
    if has_source:
        values = [raw.get("source")]
    else:
        values = raw.get("sources")
        if not isinstance(values, list) or not values:
            _fail(f"{where}: 'sources' must be a non-empty list")
    out: list[str] = []
    for value in values:
        if value not in SOURCES:
            _fail(f"{where}: unknown source {value!r} (expected one of {list(SOURCES)})")
        if value not in out:
            out.append(value)
    return tuple(out)


def _build_actions(raw: object, where: str) -> tuple[RuleAction, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        _fail(f"{where}: 'actions' must be a list")
    actions: list[RuleAction] = []
    for index, item in enumerate(raw):
        at = f"{where}.actions[{index}]"
        if not isinstance(item, dict):
            _fail(f"{at}: expected an object")
        kind = item.get("type")
        if kind not in ACTION_TYPES:
            _fail(f"{at}: unknown action type {kind!r} (expected one of {list(ACTION_TYPES)})")
        unknown = set(item) - ACTION_KEYS
        if unknown:
            _fail(f"{at}: unknown keys {sorted(unknown)}")
        required = ACTION_TYPES[kind]
        params: list[tuple[str, str]] = []
        for key, value in item.items():
            if key == "type":
                continue
            if key not in required:
                _fail(f"{at}: action {kind!r} does not take {key!r}")
            if not isinstance(value, str) or not value:
                _fail(f"{at}: parameter {key!r} must be a non-empty string")
            params.append((key, value))
        for key in required:
            if key not in dict(params):
                _fail(f"{at}: action {kind!r} requires parameter {key!r}")
        actions.append(RuleAction(kind=kind, params=tuple(params)))
    return tuple(actions)


def validate_rules(data: object) -> tuple[Rule, ...]:
    """Validate a parsed rule document; raise :class:`RulesError` when invalid."""
    if not isinstance(data, dict):
        _fail("the rule file must contain a JSON object")
    unknown = set(data) - TOP_KEYS
    if unknown:
        _fail(f"unknown top-level keys {sorted(unknown)}")
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list):
        _fail("the rule file needs a 'rules' list")
    rules: list[Rule] = []
    seen: set[str] = set()
    for order, raw in enumerate(raw_rules):
        rule = _build_rule(raw, order)
        if rule.id in seen:
            _fail(f"duplicate rule id {rule.id}")
        seen.add(rule.id)
        rules.append(rule)
    if not rules:
        _fail("the rule file contains no rules")
    return tuple(rules)


def load_rules(path: Path | None = None) -> tuple[Rule, ...]:
    """Load and validate the knowledge base (default: the bundled ``rules.json``)."""
    rule_path = Path(path) if path is not None else RULE_FILE
    try:
        text = rule_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise RulesError(f"cannot read the rule file {rule_path}: {exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise RulesError(f"the rule file {rule_path} is not valid JSON: {exc}") from exc
    rules = validate_rules(data)
    _LOGGER.debug("diagnostics: loaded %d rule(s) from %s", len(rules), rule_path)
    return rules


def referenced_keys(rules: Sequence[Rule]) -> list[str]:
    """Every i18n key a rule file can produce (cause + advice, in file order)."""
    keys: list[str] = []
    seen: set[str] = set()
    for rule in rules:
        for key in (rule.cause, *rule.advice):
            if key in seen or _PLACEHOLDER_RE.match(key):
                continue
            seen.add(key)
            keys.append(key)
    return keys


def split_advice(advice: Sequence[str]) -> list[tuple[str, tuple[str, ...]]]:
    """Group an advice list into (key, argument placeholders) pairs.

    ``["diagnosis.oom.advice", "{memory}"]`` becomes
    ``[("diagnosis.oom.advice", ("{memory}",))]`` — the design's way of passing
    facts into an advice sentence without putting prose in the core.
    """
    grouped: list[tuple[str, tuple[str, ...]]] = []
    for item in advice:
        if _PLACEHOLDER_RE.match(item):
            if not grouped:
                _fail(f"advice argument {item!r} has no preceding advice key")
            key, args = grouped[-1]
            grouped[-1] = (key, (*args, item))
            continue
        grouped.append((item, ()))
    return grouped
