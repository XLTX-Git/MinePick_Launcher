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

"""Instance log analysis, diagnosis results and suggested actions."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QGuiApplication,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gui import (
    diagnosis_actions,
    i18n,
    inwindow_dialog,
)
from gui.widgets import (
    ElidedLabel,
    EmptyState,
    set_app_status,
    widget_alive,
)
from launcher import config
from launcher.instances import (
    instance_dir,
)

tr = i18n.tr
log = logging.getLogger("gui.pages.instance_detail")


_LOG_TAIL_CHARS = 64 * 1024


@dataclass(frozen=True)
class _DiagnosisTarget:
    generation: int
    instance_id: str | None
    game_dir: Path
    launch_dir: Path


@dataclass(frozen=True)
class _DiagnosisPayload:
    """Everything the 诊断 tab renders, computed on a worker thread.

    The tab used to compute this inline: reading every log, scanning the mods folder and running the
    knowledge base froze the window for seconds, and the user saw an empty page while it happened.
    The payload is plain data, so the worker never touches a widget.
    """

    record: object | None
    live: object | None
    log_path: str
    log_text: str
    reports: int


def _analyze_instance_data(instance_id, game_dir, instance, resolved):
    """Run the local knowledge base over one instance's logs (never raises)."""
    if resolved is None or instance_id is None:
        return None
    from launcher.diagnostics import (
        CrashLogSet,
        CrashModIndex,
        CrashStackAnalyzer,
        DiagnosisContext,
        diagnose,
    )

    try:
        context = DiagnosisContext(
            version_id=instance_id,
            game_dir=resolved.game_dir,
            launch_dir=resolved.launch_dir,
            instance=instance,
            mods_dir=resolved.mods_dir,
            memory_gb=resolved.memory_gb,
            java_path=resolved.java_path,
            # Only this instance's own logs: the launcher's shared log would otherwise explain a
            # crash that happened in another instance.
            launcher_logs_dir=instance_dir(game_dir, instance_id) / ".no-launcher-logs",
        )
        log_set = CrashLogSet.from_context(context)
        index = CrashModIndex.scan(resolved.mods_dir)
        stack = CrashStackAnalyzer(index).analyze(log_set.logs)
        return diagnose(
            context,
            logs=list(log_set.logs),
            mod_index=index,
            stack=stack,
        )
    except Exception:
        log.exception("diagnostics: the instance analysis failed")
        return None


def _diagnosis_payload(instance_id, game_dir, instance, resolved) -> _DiagnosisPayload:
    """Read the logs, run the analysis and count crash reports - all off the GUI thread."""
    from gui.crash_viewer import collect_crash_reports
    from gui.dialogs.crash_dialog import load_recorded_diagnosis

    record = load_recorded_diagnosis(instance_dir(game_dir, instance_id))
    live = _analyze_instance_data(instance_id, game_dir, instance, resolved)
    folder = resolved.launch_dir if resolved is not None else game_dir
    log_path = ""
    text = ""
    if resolved is not None:
        path = resolved.launch_dir / "logs" / "latest.log"
        if not path.is_file():
            # A crash report is the other raw log the diagnosis points into; when latest.log is
            # already rotated away, show the newest report instead.
            reports = sorted(
                (resolved.launch_dir / "crash-reports").glob("crash-*.txt"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
            if reports:
                path = reports[0]
        log_path = str(path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if len(text) > _LOG_TAIL_CHARS:
            text = text[-_LOG_TAIL_CHARS:]
    try:
        count = len(collect_crash_reports(folder))
    except OSError:
        count = 0
    return _DiagnosisPayload(
        record=record, live=live, log_path=log_path, log_text=text, reports=count
    )


class DiagnosisMixin:
    def _build_diagnosis(self) -> QWidget:
        """Diagnosis and the live latest.log, merged into one page (two cards).

        The result card shows the cause, the three-step certainty, at most three
        evidence lines (file + line number) and the rule's action buttons. The raw
        log card starts collapsed while a result is shown — the evidence is the
        entry point, the full text is one click away.
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        card, card_layout = self._make_card()
        card_layout.addWidget(self._card_heading("instances.detail.tab.diagnosis"))
        self.diagnosis_empty = EmptyState(tr("instances.detail.diagnosis.none"))
        card_layout.addWidget(self.diagnosis_empty)
        # Painted before the (seconds-long) analysis starts, so switching to the tab shows a
        # sentence instead of a blank content area.
        self.diagnosis_loading = EmptyState(tr("instances.detail.loading"))
        card_layout.addWidget(self.diagnosis_loading)

        self.diagnosis_time = QLabel("")
        self.diagnosis_time.setObjectName("hint")
        self.diagnosis_cause = QLabel("")
        self.diagnosis_cause.setObjectName("title")
        self.diagnosis_cause.setWordWrap(True)
        self.diagnosis_cause.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.diagnosis_confidence = QLabel("")
        self.diagnosis_confidence.setObjectName("hint")
        self.diagnosis_suspect = QLabel("")
        self.diagnosis_suspect.setObjectName("hint")
        self.diagnosis_suspect.setWordWrap(True)
        self.diagnosis_suspect.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.diagnosis_evidence = QLabel("")
        self.diagnosis_evidence.setObjectName("hint")
        self.diagnosis_evidence.setWordWrap(True)
        self.diagnosis_evidence.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.diagnosis_evidence.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.diagnosis_evidence_title = QLabel(tr("diagnosis.section.evidence"))
        self.diagnosis_evidence_title.setObjectName("hint")
        self.diagnosis_evidence_title.setVisible(False)
        self.diagnosis_body = QLabel("")
        self.diagnosis_body.setObjectName("hint")
        self.diagnosis_body.setWordWrap(True)
        self.diagnosis_body.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.diagnosis_body.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.diagnosis_actions = QWidget()
        self.diagnosis_actions_layout = QHBoxLayout(self.diagnosis_actions)
        self.diagnosis_actions_layout.setContentsMargins(0, 0, 0, 0)
        self.diagnosis_actions_layout.setSpacing(6)
        self.diagnosis_actions_layout.addStretch(1)
        self.diagnosis_action_buttons: list[QPushButton] = []

        self._diagnosis_result_widgets = (
            self.diagnosis_time,
            self.diagnosis_cause,
            self.diagnosis_confidence,
            self.diagnosis_suspect,
            self.diagnosis_evidence_title,
            self.diagnosis_evidence,
            self.diagnosis_body,
            self.diagnosis_actions,
        )
        for widget in self._diagnosis_result_widgets:
            widget.setVisible(False)
            card_layout.addWidget(widget)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.diagnosis_copy_button = QPushButton(tr("instances.detail.diagnosis.copy"))
        self.diagnosis_copy_button.setObjectName("secondaryButton")
        self.diagnosis_copy_button.clicked.connect(self.copy_diagnosis)
        self.raw_toggle = QPushButton(tr("instances.detail.diagnosis.raw_show"))
        self.raw_toggle.setObjectName("secondaryButton")
        self.raw_toggle.setAccessibleName(tr("instances.detail.diagnosis.raw_show"))
        self.raw_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.raw_toggle.clicked.connect(self.toggle_raw_log)
        self.raw_toggle.setVisible(False)
        self.diagnosis_reports_label = QLabel("")
        self.diagnosis_reports_label.setObjectName("hint")
        row.addWidget(self.diagnosis_copy_button)
        row.addWidget(self.raw_toggle)
        row.addWidget(self.diagnosis_reports_label)
        row.addStretch(1)
        card_layout.addLayout(row)
        layout.addWidget(card)

        log_card, log_layout = self._make_card()
        self.log_card = log_card
        log_layout.addWidget(self._card_heading("instances.detail.log.title"))
        self.log_path_label = ElidedLabel("", elide_mode=Qt.TextElideMode.ElideLeft)
        self.log_path_label.setObjectName("hint")
        self.log_empty = QLabel(tr("instances.detail.log.empty"))
        self.log_empty.setObjectName("emptyState")
        self.log_empty.setWordWrap(True)
        self.log_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("instanceLogView")
        self.log_view.setReadOnly(True)
        self.log_view.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.log_view.setAccessibleName(tr("instances.detail.log.title"))
        self.log_view.setMinimumHeight(240)
        self.log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_view.setVisible(False)
        log_layout.addWidget(self.log_path_label)
        log_layout.addWidget(self.log_empty)
        log_layout.addWidget(self.log_view, 1)
        layout.addWidget(log_card)
        layout.addStretch(1)

        self._diagnosis_lines: list[str] = []
        self._live_diagnosis = None
        self.diagnosis_copy_button.setEnabled(False)
        card.setAccessibleName(tr("instances.detail.tab.diagnosis"))
        return page

    def toggle_raw_log(self) -> None:
        """Reveal or hide the raw log card (collapsed by default while a result shows)."""
        showing = self.log_card.isVisible()
        self.log_card.setVisible(not showing)
        key = (
            "instances.detail.diagnosis.raw_show"
            if showing
            else "instances.detail.diagnosis.raw_hide"
        )
        self.raw_toggle.setText(tr(key))
        self.raw_toggle.setAccessibleName(tr(key))

    def _clear_diagnosis_actions(self) -> None:
        for button in self.diagnosis_action_buttons:
            self.diagnosis_actions_layout.removeWidget(button)
            button.hide()
            button.setParent(None)
            button.deleteLater()
        self.diagnosis_action_buttons.clear()

    def _render_live_diagnosis(self, diagnosis) -> None:
        """Fill the result card from a diagnosis (cause / certainty / evidence / actions)."""
        primary = diagnosis.primary
        self._live_diagnosis = diagnosis
        self.diagnosis_actions.setVisible(False)
        self._clear_diagnosis_actions()
        self.diagnosis_cause.setText(tr(primary.cause))
        self.diagnosis_confidence.setText(
            tr("diagnosis.confidence", tr(f"diagnosis.certainty.{primary.certainty}"))
        )
        suspect = diagnosis.facts.suspect_text
        if suspect and suspect != "-":
            file = diagnosis.facts.suspect_file
            name = f"{suspect} · {file}" if file and file != "-" else suspect
            self.diagnosis_suspect.setText(tr("instances.detail.diagnosis.suspect", name))
            self.diagnosis_suspect.setVisible(True)
        else:
            self.diagnosis_suspect.clear()
            self.diagnosis_suspect.setVisible(False)

        evidence_lines = []
        ordered = sorted(primary.evidence, key=lambda item: item.line_number or 0)
        for item in ordered[:3]:
            text = item.line.strip()
            if len(text) > 220:
                text = text[:217] + "…"
            evidence_lines.append(f"{item.location}  {text}")
        self.diagnosis_evidence.setText("\n".join(evidence_lines))
        self.diagnosis_evidence.setVisible(bool(evidence_lines))
        self.diagnosis_evidence_title.setVisible(bool(evidence_lines))

        for action in primary.actions:
            button = self._action_button(action, primary)
            if button is not None:
                self.diagnosis_actions_layout.insertWidget(
                    self.diagnosis_actions_layout.count() - 1, button
                )
                self.diagnosis_action_buttons.append(button)
        self.diagnosis_actions.setVisible(bool(self.diagnosis_action_buttons))

        self._diagnosis_lines = []
        from launcher.diagnostics import render_lines

        try:
            self._diagnosis_lines = list(render_lines(diagnosis, tr))
        except Exception:
            log.exception("diagnostics: could not render the diagnosis summary")
        self.diagnosis_body.clear()
        self.diagnosis_body.setVisible(False)
        self.diagnosis_time.clear()
        self.diagnosis_time.setVisible(False)
        self.diagnosis_empty.setVisible(False)
        self.diagnosis_copy_button.setEnabled(bool(self._diagnosis_lines))

    def _action_button(self, action, primary) -> QPushButton | None:
        """One clickable action; the knowledge base only describes it, this runs it."""
        label = tr(action.i18n_key, *action.args)
        owner = self._diagnosis_target()
        if action.kind == "disable_mod":
            target = self._mod_action_target(action.param("mod"))
            if target is None:
                return None
            callback = partial(self._disable_mod, target, owner)
        elif action.kind == "open_mods":
            callback = self._open_mods_folder
        elif action.kind == "set_memory":
            callback = partial(self._apply_suggested_memory, action.param("memory"))
        elif action.kind == "open_help":
            callback = partial(self._show_help, primary)
        else:
            return None

        def apply_if_current() -> None:
            if self._matches_diagnosis(owner):
                callback()

        button = QPushButton(label)
        button.setObjectName("secondaryButton")
        button.setAccessibleName(label)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(apply_if_current)
        return button

    def _mod_action_target(self, name: str) -> Path | None:
        if self.resolved is None:
            return None
        return diagnosis_actions.mod_file(self.resolved.mods_dir, name)

    def _open_mods_folder(self) -> None:
        if self.resolved is None:
            return
        target = self.resolved.mods_dir
        if not target.is_dir():
            target = self.resolved.launch_dir
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            set_app_status(
                self, tr("instances.detail.diagnosis.open_failed", str(target)), "error"
            )

    def _disable_mod(self, target: Path, owner: _DiagnosisTarget) -> None:
        if not inwindow_dialog.question(
            self,
            tr("instances.detail.diagnosis.disable.title"),
            tr("instances.detail.diagnosis.disable.msg", target.name),
        ):
            return
        # The confirmation runs a nested event loop. The selection can change inside it.
        if not self._matches_diagnosis(owner) or self._mod_action_target(target.name) != target:
            return
        try:
            diagnosis_actions.disable_mod_file(target)
        except OSError as exc:
            set_app_status(
                self, tr("instances.detail.diagnosis.disable_failed", str(exc)), "error"
            )
            return
        set_app_status(self, tr("instances.detail.diagnosis.disabled", target.name))
        self.reload()

    def _show_help(self, primary) -> None:
        """Local help: the rule's own cause + advice, never a web request."""
        advice = "\n".join(tr(key, *args) for key, args in primary.advice)
        text = tr(primary.cause) + (("\n\n" + advice) if advice else "")
        inwindow_dialog.information(
            self, tr("instances.detail.diagnosis.help.title"), text
        )

    def _apply_log(self, payload: _DiagnosisPayload) -> None:
        self.log_path_label.setText(payload.log_path)
        self.log_view.setPlainText(payload.log_text)
        self.log_view.setVisible(bool(payload.log_text))
        self.log_empty.setVisible(not payload.log_text)

    def _diagnosis_target(self) -> _DiagnosisTarget:
        return _DiagnosisTarget(
            self._diagnosis_generation, self.instance_id, self.game_dir, self.effective_dir()
        )

    def _matches_diagnosis(self, target: _DiagnosisTarget) -> bool:
        if not widget_alive(self) or target.instance_id is None or target != self._diagnosis_target():
            return False
        if not config.same_game_folder(target.game_dir, config.active_game_dir()):
            # A folder change can precede the lazy detail page's next reload.
            self._invalidate_diagnosis()
            return False
        return True

    def _invalidate_diagnosis(self) -> None:
        """Retire workers, displayed logs and queued actions together, even on a lazy tab."""
        self._diagnosis_generation += 1
        self._diagnosis_ready = False
        self._diagnosis_pending = False
        self._live_diagnosis = None
        self._diagnosis_lines.clear()
        self._clear_diagnosis_actions()
        self.diagnosis_copy_button.setEnabled(False)
        self.diagnosis_loading.hide()
        self.diagnosis_empty.hide()
        self.diagnosis_reports_label.clear()
        for widget in self._diagnosis_result_widgets:
            widget.hide()
            if isinstance(widget, QLabel):
                widget.clear()
        self.raw_toggle.hide()
        self.log_path_label.setText("")
        self.log_view.clear()
        self.log_view.hide()
        self.log_empty.hide()

    def _on_diagnosis_payload(self, target: _DiagnosisTarget, payload) -> None:
        if not self._matches_diagnosis(target):
            return
        self._diagnosis_pending = False
        self._diagnosis_ready = True
        self.diagnosis_loading.setVisible(False)
        self._render_diagnosis(payload)

    def _on_diagnosis_failed(self, target: _DiagnosisTarget, message: str) -> None:
        if not self._matches_diagnosis(target):
            return
        self._diagnosis_pending = False
        self._diagnosis_ready = False
        self.diagnosis_loading.setText(
            tr("instances.detail.loading_failed", str(message))
        )
        self.diagnosis_loading.setVisible(True)

    def _render_diagnosis(self, payload: _DiagnosisPayload) -> None:
        """Render one payload (the rendering half of the old synchronous refresh)."""
        record = payload.record
        has_record = bool(record and record.get("lines"))
        live = payload.live
        has_live = bool(
            live is not None and live.analysable and not live.primary.fallback
        )

        self._apply_log(payload)
        if has_live:
            self._render_live_diagnosis(live)
            self.diagnosis_empty.setVisible(False)
            for widget in (
                self.diagnosis_cause,
                self.diagnosis_confidence,
                self.diagnosis_evidence,
                self.diagnosis_actions,
            ):
                widget.setVisible(True)
            self.diagnosis_confidence.setVisible(True)
            has_log = bool(payload.log_text)
            # A crash report / hs_err is the "raw log" a result points into, so it starts
            # collapsed. A diagnosis made from latest.log alone keeps the log card open:
            # there is no crash report to expand, and the log is the only source shown.
            from launcher.diagnostics import KIND_CRASH_REPORT, KIND_HS_ERR

            collapse = any(
                entry.kind in (KIND_CRASH_REPORT, KIND_HS_ERR) for entry in live.logs
            )
            self.log_card.setVisible(not (has_log and collapse))
            self.raw_toggle.setVisible(has_log and collapse)
            self.raw_toggle.setText(tr("instances.detail.diagnosis.raw_show"))
            self.raw_toggle.setAccessibleName(
                tr("instances.detail.diagnosis.raw_show")
            )
        else:
            self._live_diagnosis = None
            self._clear_diagnosis_actions()
            for widget in self._diagnosis_result_widgets:
                widget.setVisible(False)
            self.diagnosis_empty.setVisible(not has_record)
            self.log_card.setVisible(True)
            self.raw_toggle.setVisible(False)
            self.diagnosis_copy_button.setEnabled(has_record)
            self._diagnosis_lines = []
            if has_record:
                recorded_at = record.get("recorded_at")
                stamp = ""
                if recorded_at:
                    try:
                        stamp = time.strftime(
                            "%Y-%m-%d %H:%M", time.localtime(float(recorded_at))
                        )
                    except (TypeError, ValueError, OSError):
                        stamp = ""
                self.diagnosis_time.setText(tr("instances.detail.diagnosis.recorded", stamp))
                self._diagnosis_lines = [
                    str(line) for line in record.get("lines", []) if str(line)
                ]
                self.diagnosis_body.setText("\n".join(self._diagnosis_lines))
                for widget in (self.diagnosis_time, self.diagnosis_body):
                    widget.setVisible(True)
            else:
                self.diagnosis_time.clear()
                self.diagnosis_body.clear()
        self.diagnosis_reports_label.setText(
            tr("instances.detail.diagnosis.reports", payload.reports)
        )

    def effective_dir(self) -> Path:
        """The directory the game actually uses for this instance (its own folder when isolated)."""
        if self.resolved is not None:
            return self.resolved.launch_dir
        return self.game_dir

    def copy_diagnosis(self) -> None:
        if not self._diagnosis_lines:
            return
        summary = "\n".join(self._diagnosis_lines)
        QGuiApplication.clipboard().setText(summary)
        set_app_status(self, tr("instances.detail.diagnosis.copied"))
