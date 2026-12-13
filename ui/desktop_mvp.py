"""The opt-in conversation panel hosted by the native Dynamic Island."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
from threading import Event as ThreadEvent, Lock
from time import monotonic

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from core.conversation_ports import configured_groq_reply, preferred_tts
from core.desktop_conversation import DesktopConversation
from core.desktop_tools import CAPABILITIES, DesktopTools, observe_chat_origin, observe_foreground_app
from core.desktop_wake import DesktopWake
from core.events import Event, EventBus
from core.memory import ContextMemory
from core.runtime import RuntimeManager, ServiceSpec
from core.speech_input import configured_groq_microphone_speech
from core.state import StateManager
from core.task_store import default_task_store_path
from core.assistant_identity import get_identity


@dataclass
class _ApprovalPrompt:
    request_id: str
    label: str
    cancel: ThreadEvent
    answered: ThreadEvent = field(default_factory=ThreadEvent)
    choice: bool | None = None


class DesktopChat(QDialog):
    message = pyqtSignal(str, str)
    finished_turn = pyqtSignal()
    presence = pyqtSignal(str, str)
    screen_received = pyqtSignal(bytes)
    approval_requested = pyqtSignal(object)
    approval_closed = pyqtSignal(str)
    wake_detected = pyqtSignal()
    wake_unavailable = pyqtSignal(str)
    wake_ready = pyqtSignal(bool)
    voice_problem = pyqtSignal()

    def __init__(self, island, cloud_model):
        super().__init__(island)
        self._cloud_model = cloud_model
        self._finish_recording = None
        self._hands_free_turn = False
        self._approval = None
        self._screen_dialog = None
        self._app_observation = None
        self.chat_origin = None
        identity = get_identity()
        self.setWindowTitle(f"{identity.display_name} MK37")
        self.resize(560, 410)

        self.transcript = QPlainTextEdit(readOnly=True)
        self.transcript.setAccessibleName("Conversation")
        self.transcript.setMaximumBlockCount(160)
        self.input = QLineEdit(placeholderText=f"Message {identity.display_name}")
        self.input.setAccessibleName(f"Message {identity.display_name}")
        self.input.setMaxLength(2000)
        self.share = QCheckBox("Enable Groq text replies")
        self.share.setToolTip("Send this request and up to three recent conversation exchanges to Groq.")
        self.share_app = QCheckBox("Include a recent app name")
        self.share_app.setToolTip(
            "Send the name of a recently active supported app with the text request. "
            "Open chat from the app you want to reference. Window contents stay local."
        )
        self.share_app.setEnabled(False)
        self.share_audio = QCheckBox(f"Allow Groq audio ({cloud_model})")
        self.wake = QCheckBox(f"Listen for “{identity.wake_word}”")
        self.wake_state = QLabel("Wake word off")
        self.share_audio.setEnabled(bool(cloud_model))
        self.speak = QCheckBox("Speak replies")
        self.speak.setChecked(True)
        privacy = QLabel(
            "Groq text sends your typed message or transcript and up to three recent chat exchanges. Groq audio separately "
            "allows sending a completed microphone clip when local recognition is unavailable. "
            "The optional app setting shares only a recent app name. Other desktop observations stay local."
        )
        privacy.setWordWrap(True)
        self.status = QLabel("Idle")
        self.status.setWordWrap(True)
        self.send = QPushButton("Send")
        self.battery = QPushButton("Battery status")
        self.talk = QPushButton("Talk")
        self.cancel = QPushButton("Cancel turn")
        self.cancel.setEnabled(False)
        exit_button = QPushButton(f"Exit {identity.display_name}")
        for button in (self.send, self.battery, self.talk, self.cancel, exit_button):
            button.setAutoDefault(False)
        exit_button.clicked.connect(island.destroy)

        layout = QVBoxLayout(self)
        layout.addWidget(self.transcript, 1)
        entry = QHBoxLayout()
        entry.addWidget(self.input, 1)
        entry.addWidget(self.send)
        entry.addWidget(self.talk)
        layout.addLayout(entry)
        options = QHBoxLayout()
        options.addWidget(self.share)
        options.addWidget(self.speak)
        options.addWidget(self.wake)
        options.addStretch()
        layout.addLayout(options)
        layout.addWidget(self.wake_state)
        layout.addWidget(self.share_app)
        layout.addWidget(self.share_audio)
        layout.addWidget(privacy)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addWidget(self.battery)
        actions.addWidget(self.cancel)
        actions.addStretch()
        actions.addWidget(exit_button)
        layout.addLayout(actions)

        self.message.connect(self._append)
        self.finished_turn.connect(self._finish_turn)
        self.presence.connect(self._update_presence)
        self.screen_received.connect(self._show_screen)
        self.approval_requested.connect(self._show_approval)
        self.approval_closed.connect(self._close_approval)
        self.wake_detected.connect(self._start_hands_free)
        self.wake_unavailable.connect(self._wake_failed)
        self.wake_ready.connect(self._update_wake_ready)
        self.voice_problem.connect(self._show_voice_problem)

    def bind(self, conversation, wake):
        self._conversation = conversation
        self.send.clicked.connect(self._send)
        self.input.returnPressed.connect(self._send)
        self.battery.clicked.connect(self._read_battery)
        self.talk.clicked.connect(self._talk)
        self.cancel.clicked.connect(conversation.cancel)
        self.wake.toggled.connect(wake.set_enabled)
        self.wake.toggled.connect(self._wake_setting_changed)
        self.share.toggled.connect(self._update_app_consent)
        self.share_app.toggled.connect(self._clear_app_observation)

    def add_companion_controls(self, avatar):
        availability = QLabel(avatar.status().describe())
        availability.setWordWrap(True)
        avatar.status_changed.connect(availability.setText)
        self.layout().addWidget(availability)
        row = QHBoxLayout()
        toggle = QPushButton("Show or hide companion")
        toggle.setAutoDefault(False)
        toggle.clicked.connect(avatar.toggle)
        click_through = QCheckBox("Companion click-through")
        click_through.setChecked(avatar.click_through)
        click_through.toggled.connect(lambda enabled: avatar.set_window_preference("clickThrough", enabled))
        avatar.click_through_changed.connect(click_through.setChecked)
        row.addWidget(toggle)
        row.addWidget(click_through)
        row.addStretch()
        self.layout().addLayout(row)

    def open_chat(self):
        if not self.isVisible():
            self.chat_origin = observe_chat_origin()
            self._app_observation = self._observe_app()
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()

    def _clear_app_observation(self, enabled):
        if not enabled:
            self._app_observation = None

    def _update_app_consent(self, enabled):
        if not enabled:
            self.share_app.setChecked(False)
        self.share_app.setEnabled(enabled)

    def _observe_app(self, previous=None):
        if self.share.isChecked() and self.share_app.isChecked():
            return observe_foreground_app(previous)
        return None

    def _turn_observation(self):
        return self._observe_app(self._app_observation)

    def closeEvent(self, event):
        if self._hands_free_turn or (self._finish_recording is not None and not self._finish_recording.is_set()):
            self._conversation.cancel()
        self.hide()
        self.chat_origin = None
        event.ignore()

    def reject(self):
        self.close()

    @pyqtSlot(str, str)
    def _append(self, role, text):
        self.transcript.appendPlainText(f"{role}: {text}")

    @pyqtSlot()
    def _send(self):
        if self._submit(self.input.text()):
            self.input.clear()

    @pyqtSlot()
    def _read_battery(self):
        self._submit("Battery status")

    @pyqtSlot()
    def _talk(self):
        if self._finish_recording is not None:
            self._finish_recording.set()
            self.talk.setEnabled(False)
            return
        finish = ThreadEvent()
        if self._begin_voice(finish):
            self.talk.setText("Finish recording")

    @pyqtSlot()
    def _start_hands_free(self):
        if self.wake.isChecked() and not self.cancel.isEnabled():
            self._begin_voice(None)

    @pyqtSlot(bool)
    def _wake_setting_changed(self, enabled):
        self._update_wake_ready(False)
        if not enabled and self._hands_free_turn:
            self._conversation.cancel()

    @pyqtSlot(str)
    def _wake_failed(self, reason):
        self.wake.setChecked(False)
        self._append("Status", reason)
        self.status.setText("Wake listening unavailable")
        self.wake_state.setText("Wake listening unavailable")
        self._show_voice_problem()

    @pyqtSlot(bool)
    def _update_wake_ready(self, ready):
        if not self.wake.isChecked():
            self.wake_state.setText("Wake word off")
        else:
            self.wake_state.setText("Wake microphone ready" if ready else "Wake microphone starting or in use")

    @pyqtSlot()
    def _show_voice_problem(self):
        if not self.isVisible():
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            try:
                self.show()
            finally:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)

    def _begin_voice(self, finish):
        cloud_speech = None
        if self.share_audio.isChecked():
            def cloud_speech(audio, cancel):
                _, recognize = configured_groq_microphone_speech(authorized_model=self._cloud_model)
                return recognize(audio, cancel)
        if self._conversation.submit_voice(finish, allow_groq=self.share.isChecked(), speak=self.speak.isChecked(),
                                           cloud_speech=cloud_speech, app_observation=self._turn_observation()):
            self._finish_recording = finish
            self._hands_free_turn = finish is None
            self._set_busy(True)
            return True
        return False

    def confirm(self, request_id, label, cancel):
        prompt = _ApprovalPrompt(request_id, label, cancel)
        self.approval_requested.emit(prompt)
        deadline = monotonic() + 25
        try:
            while not cancel.is_set() and monotonic() < deadline:
                if prompt.answered.wait(.05):
                    return prompt.choice if not cancel.is_set() else None
            return None
        finally:
            prompt.answered.set()
            self.approval_closed.emit(request_id)

    @pyqtSlot(object)
    def _show_approval(self, prompt):
        if prompt.cancel.is_set() or prompt.answered.is_set():
            return
        box = QMessageBox(self)
        box.setWindowTitle("Approve desktop action")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(prompt.label)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.setEscapeButton(QMessageBox.StandardButton.No)
        self._approval = (prompt.request_id, box)

        def finished(result):
            if not prompt.answered.is_set():
                prompt.choice = result == int(QMessageBox.StandardButton.Yes)
                prompt.answered.set()
            if self._approval and self._approval[0] == prompt.request_id:
                self._approval = None
            box.deleteLater()

        box.finished.connect(finished)
        box.open()

    @pyqtSlot(str)
    def _close_approval(self, request_id):
        if self._approval and self._approval[0] == request_id:
            self._approval[1].reject()

    @pyqtSlot(bytes)
    def _show_screen(self, image):
        if self._screen_dialog is not None:
            self._screen_dialog.close()
        dialog = QDialog(self)
        dialog.setWindowTitle("Primary screen · local snapshot")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        pixmap = QPixmap()
        if not pixmap.loadFromData(image, "JPEG"):
            dialog.deleteLater()
            self._append("Status", "The screen snapshot could not be displayed.")
            return
        area = self.screen().availableGeometry().size() * .80
        view = QLabel()
        view.setPixmap(pixmap.scaled(area, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        layout = QVBoxLayout(dialog)
        layout.addWidget(view)
        self._screen_dialog = dialog
        dialog.destroyed.connect(lambda: setattr(self, "_screen_dialog", None) if self._screen_dialog is dialog else None)
        dialog.show()

    @pyqtSlot(str, str)
    def _update_presence(self, state, detail):
        self.status.setText(detail if state == "LISTENING" else {
            "PROCESSING": detail if detail in {"Recognizing speech", "Transcribing with Groq"} else "Thinking",
            "AWAITING_APPROVAL": "Awaiting approval",
        }.get(state, state.title()))
        if self._finish_recording is not None:
            self.talk.setEnabled(state == "LISTENING" and detail.startswith("SPEAK") and
                                 not self._finish_recording.is_set())

    def _submit(self, text):
        text = text.strip()
        if not self._conversation.submit(text, allow_groq=self.share.isChecked(), speak=self.speak.isChecked(),
                                         app_observation=self._turn_observation()):
            return False
        self._append("You", text)
        self._set_busy(True)
        return True

    @pyqtSlot()
    def _finish_turn(self):
        self._finish_recording = None
        self._hands_free_turn = False
        self.talk.setText("Talk")
        self._set_busy(False)

    def _set_busy(self, busy):
        self.send.setEnabled(not busy)
        self.battery.setEnabled(not busy)
        self.share.setEnabled(not busy)
        self.share_app.setEnabled(not busy and self.share.isChecked())
        self.share_audio.setEnabled(not busy and bool(self._cloud_model))
        self.talk.setEnabled(not busy)
        self.speak.setEnabled(not busy)
        self.cancel.setEnabled(busy)


def attach_desktop_mvp(island):
    """Wire the Island to one managed conversation worker and the action gateway."""
    from core import groq_stt, providers

    panel = DesktopChat(island, groq_stt.configured_model(providers._load_settings()))
    bus = EventBus()
    state = StateManager(ui=island, bus=bus, react_to_wake=False)
    bus.on(Event.STATE_CHANGED, lambda change: panel.presence.emit(change["new"], change["text"]))
    state_dir = default_task_store_path().parent / "desktop-mvp"
    memory = ContextMemory(memory_dir=state_dir, bus=bus)
    microphone = Lock()

    avatar_enabled = "--avatar" in sys.argv or "--avatar-file" in sys.argv
    if avatar_enabled:
        # The threaded Qt Quick render loop can stall when releasing a translucent window on Windows.
        os.environ.setdefault("QSG_RENDER_LOOP", "basic")
        from core.avatar_asset import DEFAULT_AVATAR, LIVE_AVATAR
        from ui.avatar import AvatarController

        static = "--avatar-static" in sys.argv
        path = DEFAULT_AVATAR if static else LIVE_AVATAR
        if "--avatar-file" in sys.argv:
            index = sys.argv.index("--avatar-file")
            if index + 1 >= len(sys.argv) or sys.argv[index + 1].startswith("--"):
                raise ValueError("--avatar-file requires the path of an approved local VRM 1.0 asset.")
            path = Path(sys.argv[index + 1])
        avatar = AvatarController(
            island, bus, state_dir / "avatar.ini", path,
            report=lambda text: panel.message.emit("Status", text), open_chat=panel.open_chat,
            talk=lambda: panel._begin_voice(None) if not panel.cancel.isEnabled() else None,
            cancel=lambda: conversation.cancel(),
            static_pose=static or path.resolve() == DEFAULT_AVATAR.resolve(),
            live_pose=path.resolve() == LIVE_AVATAR.resolve(),
            compact_start="--avatar-lightweight" in sys.argv,
        )
        island._avatar_controller = avatar
        panel.add_companion_controls(avatar)
        panel.wake_ready.connect(lambda ready: avatar.refresh_pressure() if ready else None,
                                 type=Qt.ConnectionType.QueuedConnection)
        panel.wake_unavailable.connect(lambda _reason: avatar.refresh_pressure(),
                                       type=Qt.ConnectionType.QueuedConnection)
    speech_animation = {"on_level": lambda level: bus.emit(Event.SPEECH_OUTPUT_LEVEL, level)} if avatar_enabled else {}
    conversation = DesktopConversation(
        state=state, memory=memory, tools=DesktopTools(
            state, panel.confirm, panel.screen_received.emit,
            embodiment_status=avatar.status if avatar_enabled else None,
            embodiment_stance=avatar.request_stance if avatar_enabled else None,
            chat_origin=lambda: panel.chat_origin,
        ),
        reply_factory=lambda: configured_groq_reply(desktop_capabilities=CAPABILITIES),
        speak=preferred_tts(lambda text: panel.message.emit("Status", text), female_only=True, **speech_animation),
        publish=panel.message.emit, complete=panel.finished_turn.emit, mic_lock=microphone,
        voice_problem=panel.voice_problem.emit,
    )
    wake = DesktopWake(bus, microphone, conversation.idle, panel.wake_unavailable.emit, panel.wake_ready.emit)
    conversation.set_wake_recognizer(wake.recognize_keywords)
    bus.on(Event.WAKE_WORD_DETECTED, lambda _: panel.wake_detected.emit())
    panel.bind(conversation, wake)
    runtime = island._runtime_manager = RuntimeManager()
    runtime.register(ServiceSpec("event_bus", bus))
    # Let the existing network and synthesis timeouts finish after cancellation.
    runtime.register(ServiceSpec("desktop_conversation", conversation, ("event_bus",), stop_timeout_s=65))
    runtime.register(ServiceSpec("desktop_wake", wake, ("desktop_conversation",), stop_timeout_s=5))
    runtime.start_all()
    island.set_conversation_opener(panel.open_chat)
    hands_free = "--hands-free" in sys.argv
    if hands_free:
        panel.wake.setChecked(True)
    if avatar_enabled:
        avatar.set_visible(True)
    if ((avatar_enabled and not avatar.available) or (not avatar_enabled and not hands_free)) and not panel.isVisible():
        QTimer.singleShot(0, panel.open_chat)
