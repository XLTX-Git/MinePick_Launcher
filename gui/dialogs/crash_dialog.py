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

"""Crash / launch-failure diagnosis dialog, drawn on the blurred in-window overlay.

The content comes from the Qt-free knowledge base (`launcher.diagnostics`): the
engine decides the error code and the findings, `render_lines()` turns them into
localized text, and this module only lays that out and wires the actions. Nothing
here talks to the network, and the exported report is sanitized by the core
before it is written.

Buttons: the actions the matched rule suggests (open the mods folder, disable the mod, show help)
as real buttons, then dismiss / open the log / export a report / copy the summary. Clicking the
backdrop never dismisses the dialog; Esc does.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from gui import diagnosis_actions, i18n, inwindow_dialog
from gui.overlay import BlurOverlay
from gui.widgets import set_app_status
from launcher.diagnostics import (
    Diagnosis,
    export_report,
    render_lines,
)

# Phases that mean "the launcher itself failed" rather than "the game crashed"
LAUNCHER_PHASES = ("launcher",)


class CrashDiagnosisDialog:
    """Owns one overlay + card for a single diagnosis. Create, then `show()`."""

    def __init__(
        self,
        window: QWidget,
        diagnosis: Diagnosis,
        *,
        log_path: Path | None = None,
    ) -> None:
        self._window = window
        self._diagnosis = diagnosis
        self._log_path = log_path
        self._overlay = BlurOverlay(window, severity=self._severity())
        # Buttons below carry the actions, so the body leaves them out; the copied summary keeps
        # them so a pasted report still says what to do.
        self._body_lines = render_lines(
            diagnosis, i18n.tr, include_title=False, include_actions=False
        )
        self._copy_lines = render_lines(diagnosis, i18n.tr, include_title=False)
        self._build()

    # ---------- public ----------

    @property
    def overlay(self) -> BlurOverlay:
        return self._overlay

    @property
    def diagnosis(self) -> Diagnosis:
        return self._diagnosis

    @property
    def body_label(self) -> QLabel:
        return self._body_label

    @property
    def environment_label(self) -> QLabel:
        """The compact Java / heap / mods / exit-code strip above the body."""
        return self._environment_label

    def show(self) -> None:
        # The buttons connect to this object's methods, so it has to outlive the call that created it.
        # It used to be dropped on return (the launch page ignored the return value), the bound slots died
        # with it, and 关闭 then did nothing at all - the overlay stayed on screen forever.
        self._retain()
        self._overlay.dismissed.connect(self._release)
        self._overlay.show_overlay()

    def close(self) -> None:
        self._overlay.hide_overlay()

    # ---------- lifetime ----------

    def _retain(self) -> None:
        keep = getattr(self._window, "_diagnosis_dialogs", None)
        if keep is None:
            keep = []
            self._window._diagnosis_dialogs = keep
        if self not in keep:
            keep.append(self)

    def _release(self) -> None:
        keep = getattr(self._window, "_diagnosis_dialogs", None)
        if keep and self in keep:
            keep.remove(self)

    # ---------- construction ----------

    def _environment_summary(self) -> str:
        """``Java 17 · 4 GB · 12 mods · exit 1`` - only the facts that are actually known."""
        facts = self._diagnosis.facts
        unknown = i18n.tr("diagnosis.fact.unknown")
        segments: list[str] = []
        for key, value in (
            ("diagnosis.fact.java", facts.java_text),
            ("diagnosis.fact.memory", facts.memory_text),
            ("diagnosis.fact.mods_count", facts.mods_text),
            (
                "diagnosis.fact.exit_code",
                "" if facts.exit_code is None else str(facts.exit_code),
            ),
        ):
            if value and value != unknown and value != "-":
                segments.append(f"{i18n.tr(key)} {value}")
        return " · ".join(segments)

    def _severity(self) -> str:
        """Red scrim for launcher-side failures; plain dim for everything else."""
        if self._diagnosis.phase in LAUNCHER_PHASES:
            return "error"
        low = self._diagnosis.confidence == "low" or not self._diagnosis.analysable
        return "warning" if low else "error"

    def _build(self) -> None:
        layout: QVBoxLayout = self._overlay.content_layout

        self._title_label = QLabel(i18n.tr("diagnosis.dialog.title"))
        self._title_label.setObjectName("title")
        layout.addWidget(self._title_label)

        # The facts the diagnosis used (Java, heap, mods, exit code) lived only in the exported text
        # file, so the dialog showed a conclusion without the environment it was drawn from. The strip
        # is one muted line and hides itself when nothing is known.
        self._environment_label = QLabel(self._environment_summary())
        self._environment_label.setObjectName("hint")
        self._environment_label.setWordWrap(True)
        self._environment_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._environment_label.setAccessibleName(i18n.tr("diagnosis.fact.java"))
        self._environment_label.setVisible(bool(self._environment_label.text()))
        layout.addWidget(self._environment_label)

        self._body_label = QLabel("\n".join(self._body_lines))
        self._body_label.setObjectName("overlayBody")
        self._body_label.setWordWrap(True)
        self._body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._body_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        area = QScrollArea()
        area.setObjectName("overlayScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(self._body_label)
        area.setMinimumHeight(160)
        area.setMaximumHeight(320)
        layout.addWidget(area, 1)

        self._action_buttons: list[QPushButton] = []
        self._actions_row = QHBoxLayout()
        self._actions_row.setSpacing(8)
        self._actions_row.addStretch(1)
        layout.addLayout(self._actions_row)
        for action in self._diagnosis.primary.actions:
            button = self._action_button(action)
            if button is not None:
                self._actions_row.insertWidget(self._actions_row.count() - 1, button)
                self._action_buttons.append(button)

        buttons = QGridLayout()
        buttons.setSpacing(8)
        self._log_button = QPushButton(i18n.tr("diagnosis.dialog.open_log"))
        self._log_button.setObjectName("secondaryButton")
        self._log_button.setEnabled(self._log_path is not None and Path(self._log_path).exists())
        self._log_button.clicked.connect(self._open_log)
        self._export_button = QPushButton(i18n.tr("diagnosis.dialog.export"))
        self._export_button.setObjectName("secondaryButton")
        self._export_button.clicked.connect(self._export)
        self._copy_button = QPushButton(i18n.tr("diagnosis.dialog.copy"))
        self._copy_button.setObjectName("secondaryButton")
        self._copy_button.clicked.connect(self._copy)
        dismiss = QPushButton(i18n.tr("diagnosis.dialog.dismiss"))
        dismiss.setObjectName("primaryButton")
        dismiss.clicked.connect(self.close)
        for index, button in enumerate(
            (self._log_button, self._export_button, self._copy_button, dismiss)
        ):
            # Two columns: four long localized labels never fit on one line inside the card
            buttons.addWidget(button, index // 2, index % 2)
        layout.addLayout(buttons)

    # ---------- actions ----------

    def _mods_dir(self) -> Path | None:
        raw = self._diagnosis.facts.mods_dir
        return Path(raw) if raw else None

    def _action_button(self, action) -> QPushButton | None:
        """A rule's suggestion as a button that actually does it.

        ``set_memory`` writes the instance sidecar and says a restart is needed; nothing else can make
        it take effect while the game is not running.
        """
        label = i18n.tr(action.i18n_key, *action.args)
        if action.kind == "disable_mod":
            target = diagnosis_actions.mod_file(self._mods_dir(), action.param("mod"))
            if target is None:
                return None
            button = QPushButton(label)
            button.setObjectName("secondaryButton")
            button.setAccessibleName(label)
            button.clicked.connect(
                lambda _checked=False, path=target, btn=button: self._disable_mod(path, btn)
            )
            return button
        if action.kind == "open_mods":
            if self._mods_dir() is None and not self._diagnosis.facts.launch_dir:
                return None
            button = QPushButton(label)
            button.setObjectName("secondaryButton")
            button.setAccessibleName(label)
            button.clicked.connect(self._open_mods)
            return button
        if action.kind == "set_memory":
            suggested = action.param("memory")
            button = QPushButton(label)
            button.setObjectName("secondaryButton")
            button.setAccessibleName(label)
            button.clicked.connect(
                lambda _checked=False, btn=button: self._apply_memory(suggested, btn)
            )
            return button
        if action.kind == "open_help":
            button = QPushButton(label)
            button.setObjectName("secondaryButton")
            button.setAccessibleName(label)
            button.clicked.connect(self._show_help)
            return button
        return None

    def _open_mods(self) -> None:
        target = self._mods_dir()
        if target is None or not target.is_dir():
            raw = self._diagnosis.facts.launch_dir
            target = Path(raw) if raw else None
        if target is None or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            set_app_status(
                self._window,
                i18n.tr("instances.detail.diagnosis.open_failed", str(target or "")),
                "error",
            )

    def _disable_mod(self, target: Path, button: QPushButton) -> None:
        if not inwindow_dialog.question(
            self._window,
            i18n.tr("instances.detail.diagnosis.disable.title"),
            i18n.tr("instances.detail.diagnosis.disable.msg", target.name),
        ):
            return
        try:
            diagnosis_actions.disable_mod_file(target)
        except OSError as exc:
            set_app_status(
                self._window,
                i18n.tr("instances.detail.diagnosis.disable_failed", str(exc)),
                "error",
            )
            return
        set_app_status(
            self._window, i18n.tr("instances.detail.diagnosis.disabled", target.name)
        )
        # The file is gone from the loader's point of view: offering the same rename again would fail.
        button.setEnabled(False)

    def _apply_memory(self, value: str, button: QPushButton) -> None:
        """Write the suggested memory into the instance sidecar; it applies on the next launch."""
        try:
            memory = float(value)
        except (TypeError, ValueError):
            return
        from launcher.instances import InstancesError, set_instance_settings

        facts = self._diagnosis.facts
        try:
            set_instance_settings(
                facts.instance_id,
                game_dir=Path(facts.game_dir) if facts.game_dir else None,
                memory_gb=memory,
            )
        except (InstancesError, OSError) as exc:
            set_app_status(
                self._window,
                i18n.tr("instances.detail.diagnosis.memory_failed", str(exc)),
                "error",
            )
            return
        set_app_status(
            self._window, i18n.tr("instances.detail.diagnosis.memory_set", f"{memory:g}")
        )
        button.setEnabled(False)

    def _show_help(self) -> None:
        primary = self._diagnosis.primary
        advice = "\n".join(i18n.tr(key, *args) for key, args in primary.advice)
        text = i18n.tr(primary.cause) + (("\n\n" + advice) if advice else "")
        inwindow_dialog.information(
            self._window, i18n.tr("instances.detail.diagnosis.help.title"), text
        )

    def _open_log(self) -> None:
        if self._log_path is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._log_path)))

    def _copy(self) -> None:
        summary = "\n".join(self._copy_lines)
        QGuiApplication.clipboard().setText(summary)
        set_app_status(self._window, i18n.tr("diagnosis.dialog.copied"))

    def _export(self) -> None:
        import time

        suggested = f"MinePick-report-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        target, _selected = QFileDialog.getSaveFileName(
            self._window, i18n.tr("diagnosis.dialog.export"), suggested, "*.zip"
        )
        if not target:
            return
        try:
            export_report(Path(target), self._diagnosis, translate=i18n.tr)
        except OSError as exc:  # the report is best-effort: never block the dialog on it
            from gui.errors import show_fatal

            show_fatal(self._window, i18n.tr("diagnosis.dialog.export_failed", str(exc)))
            return
        set_app_status(self._window, i18n.tr("diagnosis.dialog.exported", target))


def diagnose_after_exit(
    window: QWidget,
    context,
    *,
    log_path: Path | None = None,
    auto_analyse: bool = True,
) -> CrashDiagnosisDialog | None:
    """Run the knowledge base for a finished launch and show the dialog.

    Returns None when automatic analysis is switched off in the settings, and also
    when nothing was analysable *and* the process exited cleanly (or never ran):
    a normal game exit must never pop a dialog. A non-zero exit with no logs at all
    still gets the "nothing to analyse" message, because that failure is worth
    showing even when there is nothing to read.
    """
    if not auto_analyse:
        return None
    from launcher.diagnostics import diagnose

    diagnosis = diagnose(context)
    if not diagnosis.analysable and diagnosis.exit_code in (0, None):
        return None
    dialog = CrashDiagnosisDialog(window, diagnosis, log_path=log_path)
    dialog.show()
    return dialog


RECORD_FILENAME = "diagnosis.json"


def record_diagnosis(instance_dir: Path, diagnosis: Diagnosis) -> Path | None:
    """Store a compact summary of the last diagnosis inside the instance folder.

    Only the code, phase, confidence, time and the rendered lines are kept, so the
    instance's diagnostics tab can show what happened last without re-running the
    analysis. The rendered lines are written in the language active at the time: a
    later language change does not retranslate them (the fresh diagnosis always is,
    and a report export carries the details). Never raises: a failure to record must
    not break the dialog that is already on screen.
    """
    import json
    import logging
    import time

    folder = Path(instance_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        payload = {
            "phase": diagnosis.phase,
            "confidence": diagnosis.confidence,
            "recorded_at": time.time(),
            "lines": render_lines(diagnosis, i18n.tr),
        }
        target = folder / RECORD_FILENAME
        tmp = folder / (RECORD_FILENAME + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
        return target
    except OSError:
        logging.getLogger(__name__).warning(
            "diagnostics: could not record the diagnosis in %s", folder, exc_info=True
        )
        return None


def load_recorded_diagnosis(instance_dir: Path) -> dict | None:
    """Read a recorded diagnosis summary (None when absent, corrupt or unreadable)."""
    import json

    path = Path(instance_dir) / RECORD_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def context_for_launch(
    *,
    version_id: str = "",
    game_dir: Path | None = None,
    launch_dir: Path | None = None,
    exit_code: int | None = None,
    started: float | None = None,
    tail=(),
    instance=None,
    error_text: str = "",
    memory_gb: float | None = None,
    java_major: int | None = None,
    java_path: Path | None = None,
):
    """Build the knowledge-base context from what a page happens to know."""
    from launcher.diagnostics import DiagnosisContext

    return DiagnosisContext(
        version_id=version_id,
        game_dir=Path(game_dir) if game_dir else None,
        launch_dir=Path(launch_dir) if launch_dir else None,
        instance=instance,
        exit_code=exit_code,
        launch_started_at=started or 0.0,
        captured_output=tuple(tail or ()),
        error_text=error_text,
        memory_gb=memory_gb,
        java_major=java_major,
        java_path=Path(java_path) if java_path else None,
    )


__all__ = [
    "RECORD_FILENAME",
    "CrashDiagnosisDialog",
    "context_for_launch",
    "diagnose_after_exit",
    "load_recorded_diagnosis",
    "record_diagnosis",
]
