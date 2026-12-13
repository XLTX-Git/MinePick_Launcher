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

"""The diagnosis engine: phase ladder -> merge by cause -> ranking -> fallback.

The ladder is the cheap, explainable priority order of the design
(``launcher`` -> ``fatal`` -> ``primary`` -> ``secondary``): every phase runs in
order and a phase that produced a hit which says ``stop`` ends the walk.

Within a phase the candidates are ranked by (confidence, rule order); findings
that share a cause are merged into one entry with the union of their evidence.
A diagnosis is **always** produced: the id is ``unknown`` when nothing matched
and when there was nothing analysable (``Diagnosis.analysable`` tells the two
apart) — the dialog never opens empty and never has to invent wording of its own.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from launcher.diagnostics.causes import cause_key
from launcher.diagnostics.context import DiagnosisContext
from launcher.diagnostics.facts import EnvironmentFacts, collect_facts
from launcher.diagnostics.logset import (
    CrashLogSet,
    build_virtual_logs,
    environment_logs,
)
from launcher.diagnostics.modindex import CrashModIndex
from launcher.diagnostics.prepare import PreparedLog, prepare_logs
from launcher.diagnostics.rule_ids import UNKNOWN_ID
from launcher.diagnostics.rules import (
    Rule,
    RulesError,
    load_rules,
    split_advice,
)
from launcher.diagnostics.stack import CrashStack, CrashStackAnalyzer

_LOGGER = logging.getLogger(__name__)

#: Ordered phase ladder (the launcher side always runs first).
PHASES = ("launcher", "fatal", "primary", "secondary")
CONFIDENCE_RANK = {"high": 0, "medium": 1, "low": 2}
#: Rule confidence -> the three certainty steps the UI shows (certain / suspected / info).
CONFIDENCE_CERTAINTY = {"high": "certain", "medium": "suspected", "low": "info"}

MAX_EVIDENCE_LINES = 3

# Fallback keys (also used by the report; always present in the i18n tables).
UNKNOWN_CAUSE_KEY = "diagnosis.unknown.cause"
UNKNOWN_ADVICE_KEY = "diagnosis.unknown.advice"
NOTHING_CAUSE_KEY = "diagnosis.nothing.cause"
NOTHING_ADVICE_KEY = "diagnosis.nothing.advice"

#: (i18n key, resolved placeholder arguments)
AdviceItem = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class Evidence:
    """One matched line and the log kind it came from."""

    log_name: str
    log_kind: str
    line: str
    matched: str  # the substring / regex that hit this line
    line_number: int | None = None  # 1-based line in the original file

    @property
    def location(self) -> str:
        """``crash-….txt:37`` when the line number is known, else the file name."""
        if self.line_number:
            return f"{self.log_name}:{self.line_number}"
        return self.log_name


@dataclass(frozen=True)
class ResolvedAction:
    """An action a rule suggests, with its ``{}`` placeholders resolved."""

    kind: str
    params: tuple[tuple[str, str], ...] = ()

    @property
    def i18n_key(self) -> str:
        return f"diagnosis.action.{self.kind}"

    def param(self, name: str) -> str:
        for key, value in self.params:
            if key == name:
                return value
        return ""

    @property
    def args(self) -> tuple[str, ...]:
        """The parameter values in the order the language templates use them."""
        return tuple(self.param(name) for name in ("mod", "memory", "topic") if self.param(name))


@dataclass(frozen=True)
class Finding:
    """One possible cause, ready for the report (keys + arguments only)."""

    id: str
    phase: str
    confidence: str
    cause: str
    advice: tuple[AdviceItem, ...]
    evidence: tuple[Evidence, ...]
    ids: tuple[str, ...]  # every merged rule id (the first one is `id`)
    order: int  # best rule order inside the phase, for stable sorting
    fallback: bool = False
    captures: tuple[tuple[str, str], ...] = ()
    actions: tuple[ResolvedAction, ...] = ()

    @property
    def rules_merged(self) -> bool:
        return len(self.ids) > 1

    @property
    def certainty(self) -> str:
        """The three-step user-facing certainty (certain / suspected / info)."""
        return CONFIDENCE_CERTAINTY.get(self.confidence, "info")


@dataclass(frozen=True)
class Diagnosis:
    """The result of one diagnosis request."""

    id: str
    phase: str
    confidence: str
    findings: tuple[Finding, ...]
    logs: tuple[PreparedLog, ...]
    facts: EnvironmentFacts
    exit_code: int | None
    analysable: bool
    rules_evaluated: int = 0
    mod_index: CrashModIndex | None = None
    stack: CrashStack | None = None

    @property
    def primary(self) -> Finding:
        """The best candidate (always present)."""
        return self.findings[0]

    @property
    def alternatives(self) -> tuple[Finding, ...]:
        """Every other candidate, in ranked order."""
        return self.findings[1:]

    @property
    def log_kinds(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(log.kind for log in self.logs))


@dataclass(frozen=True)
class _Hit:
    rule: Rule
    log: PreparedLog
    lines: tuple[str, ...]
    captures: tuple[tuple[str, str], ...] = ()


def _sort_key(hit: _Hit) -> tuple[int, int, int]:
    return (PHASES.index(hit.rule.phase), CONFIDENCE_RANK[hit.rule.confidence], hit.rule.order)


def _evidence_of(hit: _Hit) -> list[Evidence]:
    matchers = (*hit.rule.all, *hit.rule.any)
    out: list[Evidence] = []
    for line in hit.lines:
        matched = ""
        for matcher in matchers:
            if matcher.hits(line):
                matched = matcher.pattern
                break
        index = next(
            (position for position, text in enumerate(hit.log.lines) if text == line), -1
        )
        out.append(
            Evidence(
                log_name=hit.log.name,
                log_kind=hit.log.kind,
                line=line,
                matched=matched,
                line_number=hit.log.number_at(index) if index >= 0 else None,
            )
        )
    return out


def _run_ladder(rules: tuple[Rule, ...], logs: tuple[PreparedLog, ...]) -> list[_Hit]:
    """Walk the phase ladder; stop after a phase whose hit asked to stop."""
    hits: list[_Hit] = []
    for phase in PHASES:
        phase_hits: list[_Hit] = []
        for rule in rules:
            if rule.phase != phase:
                continue
            for log in logs:
                if log.kind not in rule.sources:
                    continue
                matched = rule.match_with_captures(log.lines)
                if matched is None:
                    continue
                lines, captures = matched
                phase_hits.append(
                    _Hit(
                        rule=rule,
                        log=log,
                        lines=tuple(lines[:MAX_EVIDENCE_LINES]),
                        captures=tuple(sorted(captures.items())),
                    )
                )
        hits.extend(phase_hits)
        if phase_hits and any(hit.rule.stop for hit in phase_hits):
            _LOGGER.debug(
                "diagnostics: phase %s asked to stop after %d hit(s)", phase, len(phase_hits)
            )
            break
    return hits


def _placeholder(name: str, facts: EnvironmentFacts, captures: dict[str, str]) -> str:
    """A ``{name}`` value: what the matched line captured, else the environment fact."""
    if name in captures:
        return captures[name]
    return facts.placeholder(name)


def _resolve_actions(
    rule: Rule, facts: EnvironmentFacts, captures: dict[str, str]
) -> tuple[ResolvedAction, ...]:
    resolved: list[ResolvedAction] = []
    seen: set[tuple[str, tuple[tuple[str, str], ...]]] = set()
    for action in rule.actions:
        params = tuple(
            (key, value.format_map(_FactMap(facts, captures)))
            for key, value in action.params
        )
        # "-" is the unknown-value marker: an action whose subject is unknown would render as
        # "disable -", which is worse than not offering it at all.
        if any(value in ("", "-") for _key, value in params):
            continue
        key = (action.kind, params)
        if key in seen:
            continue
        seen.add(key)
        resolved.append(ResolvedAction(kind=action.kind, params=params))
    return tuple(resolved)


class _FactMap(dict):
    """Lazy placeholder map: captures first, then the environment facts."""

    def __init__(self, facts: EnvironmentFacts, captures: dict[str, str]) -> None:
        super().__init__(captures)
        self._facts = facts

    def __missing__(self, key: str) -> str:
        return self._facts.placeholder(key)


def _merge(hits: list[_Hit], facts: EnvironmentFacts) -> tuple[Finding, ...]:
    """Merge hits that share a cause (union of evidence) and rank the candidates."""
    groups: dict[str, list[_Hit]] = {}
    for hit in hits:
        groups.setdefault(cause_key(hit.rule.cause), []).append(hit)

    findings: list[Finding] = []
    for cause, group in groups.items():
        best = min(group, key=_sort_key)
        ids: dict[str, None] = {}
        captures: dict[str, str] = {}
        evidence: list[Evidence] = []
        seen_evidence: set[tuple[str, str]] = set()
        seen_locations: set[tuple[str, int | str]] = set()
        for hit in sorted(group, key=_sort_key):
            ids.setdefault(hit.rule.id, None)
            for key, value in hit.captures:
                captures.setdefault(key, value)
            for item in _evidence_of(hit):
                key = (item.log_name, item.line)
                if key in seen_evidence:
                    continue
                # A real line and its synthesized stack view share the same file:line;
                # show that location once, preferring the real text (it comes first).
                location: tuple[str, int | str] = (
                    (item.log_name, item.line_number)
                    if item.line_number
                    else (item.log_name, item.line)
                )
                if location in seen_locations:
                    continue
                seen_evidence.add(key)
                seen_locations.add(location)
                evidence.append(item)
        advice: list[AdviceItem] = []
        for key, args in split_advice(best.rule.advice):
            resolved = tuple(_placeholder(arg[1:-1], facts, captures) for arg in args)
            advice.append((key, resolved))
        findings.append(
            Finding(
                id=best.rule.id,
                phase=best.rule.phase,
                confidence=best.rule.confidence,
                cause=cause_key(cause),
                advice=tuple(advice),
                evidence=tuple(evidence),
                ids=tuple(ids),
                captures=tuple(sorted(captures.items())),
                actions=_resolve_actions(best.rule, facts, captures),
                order=best.rule.order,
            )
        )
    findings.sort(
        key=lambda item: (
            PHASES.index(item.phase),
            CONFIDENCE_RANK[item.confidence],
            item.order,
        )
    )
    return tuple(findings)


# --------------------------------------------------------------------------- #
# The general tier: shapes the knowledge base does not name
# --------------------------------------------------------------------------- #
# A vanilla crash report names its exception but no rule matches a plain Java exception, so the answer
# used to be "unknown" even though the report said exactly what happened. These patterns read the
# exception shape and its message; they run only when no rule matched, so a specific rule always wins.

@dataclass(frozen=True)
class _GeneralPattern:
    """One exception shape: what it means and what to do about it."""

    id: str
    cause: str
    advice: tuple[AdviceItem, ...]
    exception_kinds: tuple[str, ...] = ()
    markers: tuple[str, ...] = ()
    confidence: str = "medium"


GENERAL_PATTERNS: tuple[_GeneralPattern, ...] = (
    _GeneralPattern(
        "null_pointer",
        "diagnosis.crash.null_pointer.cause",
        (("diagnosis.crash.null_pointer.advice", ()),),
        exception_kinds=("NullPointerException",),
    ),
    _GeneralPattern(
        "illegal_state",
        "diagnosis.crash.java_state.cause",
        (("diagnosis.crash.java_state.advice", ()),),
        exception_kinds=("IllegalStateException",),
    ),
    _GeneralPattern(
        "mod_init",
        "diagnosis.crash.mod_init.cause",
        (("diagnosis.crash.mod_init.advice", ()),),
        exception_kinds=(
            "ExceptionInInitializerError",
            "NoClassDefFoundError",
            "ClassNotFoundException",
        ),
    ),
    _GeneralPattern(
        "java_version",
        "diagnosis.crash.java_required.cause",
        (("diagnosis.crash.java_required.advice", ()),),
        exception_kinds=("UnsupportedClassVersionError",),
        markers=("class file version",),
    ),
    _GeneralPattern(
        "graphics",
        "diagnosis.crash.opengl.cause",
        (("diagnosis.crash.opengl.advice", ()),),
        markers=(
            "Pixel format not accelerated",
            "GLFW error",
            "EXCEPTION_ACCESS_VIOLATION",
            "OpenGL",
        ),
    ),
)


def _matching_general_pattern(stack: CrashStack) -> _GeneralPattern | None:
    """The pattern naming this exception, or ``None`` when its shape is unfamiliar."""
    root = stack.root_exception
    if root is None:
        return None
    text = f"{root.kind}: {root.message}"
    lowered = text.lower()
    for pattern in GENERAL_PATTERNS:
        if any(kind in root.kind for kind in pattern.exception_kinds):
            return pattern
        if any(marker.lower() in lowered for marker in pattern.markers):
            return pattern
    return None


def _general_findings(
    stack: CrashStack, facts: EnvironmentFacts
) -> tuple[Finding, ...]:
    """Candidates derived from the stack itself, when no rule could name the crash.

    Two independent questions: does the stack run inside a mod (the most actionable answer), and does
    the exception's own shape say what kind of failure it is? Both may apply; the mod answer is ranked
    first because disabling one jar is something the reader can do immediately.
    """
    findings: list[Finding] = []
    suspect = facts.suspect_name
    suspect_file = facts.suspect_file
    if suspect and suspect != "-":
        frames = [frame for frame in stack.mod_frames if not suspect_file or frame.mod_file == suspect_file]
        evidence = tuple(
            Evidence(
                log_name=frame.log_name,
                log_kind="game",
                line=frame.describe(),
                matched="frame",
                line_number=frame.log_line,
            )
            for frame in (frames or list(stack.mod_frames))[:MAX_EVIDENCE_LINES]
        )
        actions: list[ResolvedAction] = []
        if suspect_file and suspect_file != "-":
            actions.append(ResolvedAction(kind="disable_mod", params=(("mod", suspect_file),)))
        actions.append(ResolvedAction(kind="open_mods"))
        findings.append(
            Finding(
                id="suspect_mod_from_stack",
                phase="fatal",
                confidence="medium",
                cause="diagnosis.crash.suspected_mod.stack_cause",
                advice=(("diagnosis.crash.suspected_mod.stack_advice", (suspect,)),),
                evidence=evidence,
                ids=("suspect_mod_from_stack",),
                order=0,
                actions=tuple(actions),
            )
        )
    pattern = _matching_general_pattern(stack)
    root = stack.root_exception
    if pattern is not None and root is not None:
        header = f"{root.kind}: {root.message}" if root.message else root.kind
        findings.append(
            Finding(
                id=pattern.id,
                phase="fatal",
                confidence=pattern.confidence,
                cause=pattern.cause,
                advice=pattern.advice,
                evidence=(
                    Evidence(
                        log_name=root.log_name,
                        log_kind="game",
                        line=header[:400],
                        matched=root.kind,
                        line_number=root.log_line,
                    ),
                ),
                ids=(pattern.id,),
                order=1,
            )
        )
    return tuple(findings)


def _fallback(
    *,
    analysable: bool,
    stack: CrashStack | None = None,
    logs: tuple[PreparedLog, ...] = (),
) -> Finding:
    """The answer when the knowledge base has none.

    A bare "unknown" reads like the launcher did nothing, so the analysable case still carries what the
    earlier layers already knew: the deepest exception header and the first stack frames, tagged with the
    file and line they came from. The dialog renders them as evidence, and ``render_lines`` adds a
    "checked" summary (how many logs, mods and rules were looked at) for the same reason.
    """
    if analysable:
        return Finding(
            id=UNKNOWN_ID,
            phase="fatal",
            confidence="low",
            cause=UNKNOWN_CAUSE_KEY,
            advice=((UNKNOWN_ADVICE_KEY, ()),),
            evidence=_fallback_evidence(stack, logs),
            ids=(UNKNOWN_ID,),
            order=-1,
            fallback=True,
        )
    return Finding(
        id=UNKNOWN_ID,
        phase="fatal",
        confidence="low",
        cause=NOTHING_CAUSE_KEY,
        advice=((NOTHING_ADVICE_KEY, ()),),
        evidence=(),
        ids=(UNKNOWN_ID,),
        order=-1,
        fallback=True,
    )


def _fallback_evidence(
    stack: CrashStack | None, logs: tuple[PreparedLog, ...]
) -> tuple[Evidence, ...]:
    """The exception header and the first frames, as evidence a reader can act on."""
    if stack is None:
        return ()
    kinds = {log.name: log.kind for log in logs}
    items: list[Evidence] = []
    seen: set[tuple[str, int]] = set()

    def add(log_name: str, log_line: int, text: str, matched: str) -> None:
        key = (log_name, log_line)
        if key in seen or len(items) >= 4:
            return
        seen.add(key)
        items.append(
            Evidence(
                log_name=log_name,
                log_kind=kinds.get(log_name, "game"),
                line=text[:400],
                matched=matched,
                line_number=log_line,
            )
        )

    root = stack.root_exception
    if root is not None:
        header = f"{root.kind}: {root.message}" if root.message else root.kind
        add(root.log_name, root.log_line, header, root.kind)
    for frame in stack.frames[:3]:
        add(frame.log_name, frame.log_line, frame.describe(), "frame")
    return tuple(items)


def _log_findings(findings: tuple[Finding, ...], logs: list[PreparedLog]) -> None:
    """Every finding goes to the launcher log with its evidence (never silently swallowed)."""
    _LOGGER.info(
        "diagnosis: %d analysable log(s): %s",
        len(logs),
        ", ".join(f"{log.name}[{log.kind}]={len(log.lines)}" for log in logs) or "none",
    )
    for index, finding in enumerate(findings, start=1):
        evidence = "; ".join(
            f"{item.log_kind}/{item.log_name}: {item.line[:160]}" for item in finding.evidence
        )
        _LOGGER.info(
            "diagnosis candidate %d: id=%s phase=%s confidence=%s cause=%s ids=%s evidence=%s",
            index,
            finding.id,
            finding.phase,
            finding.confidence,
            finding.cause,
            ",".join(finding.ids),
            evidence or "none",
        )


def diagnose(
    context: DiagnosisContext,
    *,
    rules: tuple[Rule, ...] | None = None,
    facts: EnvironmentFacts | None = None,
    logs: list[PreparedLog] | None = None,
    mod_index: CrashModIndex | None = None,
    stack: CrashStack | None = None,
) -> Diagnosis:
    """Diagnose one launch (pure, local, no Qt and no network).

    `rules` / `facts` / `logs` / `mod_index` / `stack` are injection points for
    tests; production callers pass only the context. The three analysis layers
    run in a fixed order: logs -> mod index -> stack -> virtual logs -> rules.
    """
    resolved_rules: tuple[Rule, ...]
    if rules is not None:
        resolved_rules = rules
    else:
        try:
            resolved_rules = load_rules(context.rules_path)
        except RulesError as exc:
            # A broken or missing knowledge base must never break the crash dialog:
            # log it loudly and degrade to "no rules" (the fallback still answers).
            _LOGGER.error("diagnostics: the rule file could not be loaded: %s", exc)
            resolved_rules = ()
    resolved_facts = facts if facts is not None else collect_facts(context)
    resolved_logs = logs if logs is not None else prepare_logs(context)

    resolved_index = mod_index if mod_index is not None else CrashModIndex.from_context(context)
    resolved_stack = (
        stack if stack is not None else CrashStackAnalyzer(resolved_index).analyze(resolved_logs)
    )
    resolved_facts = replace(
        resolved_facts,
        suspect_id=resolved_stack.suspect_id,
        suspect_name=resolved_stack.suspect_name,
        suspect_file=resolved_stack.suspect_file,
        suspect_frame=(
            resolved_stack.suspect_frame.describe() if resolved_stack.suspect_frame else ""
        ),
    )
    log_set = CrashLogSet.from_prepared(
        resolved_logs,
        virtual_logs=(
            *build_virtual_logs(resolved_index, resolved_stack),
            *environment_logs(context),
        ),
    )

    real_logs = log_set.real_matching_logs()
    hits = _run_ladder(resolved_rules, log_set.matching_logs())
    findings = _merge(hits, resolved_facts)
    analysable = bool(real_logs)
    if not findings and resolved_stack.exceptions:
        # No rule matched, but the stack itself may still name the failure: a mod frame, or an
        # exception shape the patterns know. Only when that finds nothing does "unknown" stand.
        findings = _general_findings(resolved_stack, resolved_facts)
    if not findings:
        findings = (
            _fallback(
                analysable=analysable,
                stack=resolved_stack,
                logs=tuple(resolved_logs),
            ),
        )

    _log_findings(findings, real_logs)
    return Diagnosis(
        id=findings[0].id,
        phase=findings[0].phase,
        confidence=findings[0].confidence,
        findings=findings,
        logs=tuple(resolved_logs),
        facts=resolved_facts,
        exit_code=context.exit_code,
        analysable=analysable,
        rules_evaluated=len(resolved_rules),
        mod_index=resolved_index,
        stack=resolved_stack,
    )
