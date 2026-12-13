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

"""Crash / launch-failure knowledge base — the Qt-free core (design §2).

Layering::

    launcher/diagnostics/
      collector.py  find the candidate logs of one launch (freshness gate)
      prepare.py    classify + window + de-duplicate + decode (BOM/UTF-8/GB18030)
      logset.py     CrashLogSet: kinds, mtimes, line numbers, newest-only matching
      modindex.py   CrashModIndex: jar metadata, package/name maps, mods anomalies
      stack.py      CrashStackAnalyzer: exception chain, frames, mixin failures
      rules.py      load and validate data/rules.json (plain data, strict schema)
      facts.py      environment facts (exit code, Java, memory, loader, mods)
      engine.py     phase ladder -> merge by cause -> rank -> fallback
      report.py     keys + arguments only, sanitize(), export zip
      data/rules.json  the knowledge base (readable rule ids)

**The GUI's entry point.** A later phase calls :func:`diagnose` with what it
knows about the launch it just ran::

    from launcher.diagnostics import DiagnosisContext, diagnose, render_lines

    context = DiagnosisContext(
        version_id=prepared.version.id,
        game_dir=game_dir,                    # shared game directory
        launch_dir=prepared.command.cwd,       # effective working directory
        exit_code=exit_code,                   # process exit code (None = never started)
        launch_started_at=started,             # freshness gate: mtime >= started
        captured_output=tail,                  # run_process(..., capture_tail=True).tail
        instance=resolved,                     # launcher.instances.ResolvedInstance
        error_text=message,                    # launcher-side failure text, when any
        memory_gb=resolved.memory_gb,
        java_major=prepared.java.major,
        java_path=prepared.java.path,
    )
    diagnosis = diagnose(context)
    lines = render_lines(diagnosis, gui.i18n.tr)      # fully localized text
    export_report(dest_zip, diagnosis, translate=gui.i18n.tr)

Everything is local: no network, no upload, no telemetry. `diagnose()` always
returns a diagnosis whose id is ``unknown`` when the knowledge base has no answer (nothing
analysable, or nothing matched; ``Diagnosis.analysable`` says which).
"""

from __future__ import annotations

from launcher.diagnostics.causes import CAUSE_KEYS, CAUSES, cause_key
from launcher.diagnostics.collector import (
    LogCandidate,
    collect_candidates,
)
from launcher.diagnostics.context import DiagnosisContext
from launcher.diagnostics.engine import (
    CONFIDENCE_CERTAINTY,
    PHASES,
    Diagnosis,
    Evidence,
    Finding,
    ResolvedAction,
    diagnose,
)
from launcher.diagnostics.facts import (
    EnvironmentFacts,
    ModFact,
    collect_facts,
    derive_version_facts,
)
from launcher.diagnostics.logset import (
    CrashLogSet,
    build_virtual_logs,
    environment_logs,
    virtual_log,
)
from launcher.diagnostics.modindex import CrashModIndex, JarMod, ModAnomaly
from launcher.diagnostics.prepare import (
    KIND_CRASH_REPORT,
    KIND_DEBUG,
    KIND_EXTRA,
    KIND_GAME,
    KIND_HS_ERR,
    KIND_LAUNCHER,
    KIND_MODS,
    KIND_STACK,
    KINDS,
    MATCHABLE_KINDS,
    VIRTUAL_KINDS,
    WINDOWS,
    PreparedLog,
    decode_bytes,
    prepare_logs,
)
from launcher.diagnostics.report import (
    CLUES_FILENAME,
    ENV_FILENAME,
    INDEX_FILENAME,
    MODS_FILENAME,
    environment_lines,
    export_report,
    mods_lines,
    register_secret,
    render_lines,
    sanitize,
)
from launcher.diagnostics.rule_ids import RESERVED_IDS, UNKNOWN_ID
from launcher.diagnostics.rules import (
    ACTION_TYPES,
    RULE_FILE,
    Matcher,
    Rule,
    RuleAction,
    RulesError,
    load_rules,
    referenced_keys,
    validate_rules,
)
from launcher.diagnostics.stack import (
    CrashException,
    CrashStack,
    CrashStackAnalyzer,
    MixinFailure,
    StackFrame,
)

__all__ = [
    "ACTION_TYPES",
    "CAUSES",
    "CAUSE_KEYS",
    "CLUES_FILENAME",
    "CONFIDENCE_CERTAINTY",
    "ENV_FILENAME",
    "INDEX_FILENAME",
    "KINDS",
    "KIND_CRASH_REPORT",
    "KIND_DEBUG",
    "KIND_EXTRA",
    "KIND_GAME",
    "KIND_HS_ERR",
    "KIND_LAUNCHER",
    "KIND_MODS",
    "KIND_STACK",
    "MATCHABLE_KINDS",
    "MODS_FILENAME",
    "PHASES",
    "RESERVED_IDS",
    "RULE_FILE",
    "UNKNOWN_ID",
    "VIRTUAL_KINDS",
    "WINDOWS",
    "CrashException",
    "CrashLogSet",
    "CrashModIndex",
    "CrashStack",
    "CrashStackAnalyzer",
    "Diagnosis",
    "DiagnosisContext",
    "EnvironmentFacts",
    "Evidence",
    "Finding",
    "JarMod",
    "LogCandidate",
    "Matcher",
    "MixinFailure",
    "ModAnomaly",
    "ModFact",
    "PreparedLog",
    "ResolvedAction",
    "Rule",
    "RuleAction",
    "RulesError",
    "StackFrame",
    "build_virtual_logs",
    "cause_key",
    "collect_candidates",
    "collect_facts",
    "decode_bytes",
    "derive_version_facts",
    "diagnose",
    "environment_lines",
    "environment_logs",
    "export_report",
    "load_rules",
    "mods_lines",
    "prepare_logs",
    "referenced_keys",
    "register_secret",
    "render_lines",
    "sanitize",
    "validate_rules",
    "virtual_log",
]
