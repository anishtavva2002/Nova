"""Optional PySide6 desktop shell. Core and CLI remain usable without Qt."""
from __future__ import annotations


def launch_desktop(unified: bool = True) -> int:
    try:
        from PySide6.QtCore import QThread, Signal
        from PySide6.QtWidgets import (
            QApplication,
            QCheckBox,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QMainWindow,
            QPushButton,
            QTextEdit,
            QVBoxLayout,
            QWidget,
        )
    except ImportError as exc:
        raise RuntimeError('Install desktop extras with: pip install -e ".[desktop]"') from exc

    from nova.app import NovaApp
    from nova.orchestrator import NovaEngine
    from nova.speech import SpeechOutput, VoiceController, VoiceSettings

    class CommandWorker(QThread):
        completed = Signal(str)
        def __init__(self, command, handler):
            super().__init__()
            self.command, self.handler = command, handler
        def run(self):
            try:
                self.completed.emit(str(self.handler(self.command)))
            except Exception as exc:
                self.completed.emit(f"Nova error: {exc}")

    class VoiceWorker(QThread):
        captured = Signal(str)
        failed = Signal(str)
        def __init__(self, controller, wake_mode=False):
            super().__init__()
            self.controller, self.wake_mode = controller, wake_mode
        def run(self):
            try:
                if self.wake_mode:
                    self.controller.listen_for_wake_word(self.captured.emit)
                else:
                    self.captured.emit(self.controller.push_to_talk())
            except Exception as exc:
                self.failed.emit(str(exc))

    class SpeechWorker(QThread):
        failed = Signal(str)
        def __init__(self, speaker, message):
            super().__init__()
            self.speaker, self.message = speaker, message
        def run(self):
            try:
                self.speaker.speak(self.message)
            except Exception as exc:
                self.failed.emit(str(exc))

    qt_app = QApplication.instance() or QApplication([])
    core = NovaApp()
    engine = NovaEngine(personal_app=core) if unified else None
    handler = engine.handle if engine else core.handle
    speaker = SpeechOutput()
    push_controller = VoiceController()

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Nova — Local Assistant")
            self.resize(760, 620)
            self.output = QTextEdit()
            self.output.setReadOnly(True)
            self.entry = QLineEdit()
            self.entry.setPlaceholderText("Ask Nova or enter a command…")
            self.send = QPushButton("Send")
            self.ptt = QPushButton("Push to talk")
            self.speak = QCheckBox("Speak responses offline")
            self.speak.setChecked(True)
            self.wake = QCheckBox("Enable local wake-word listener (experimental)")
            self.status = QLabel("Ready · Local-first · LLM-free")
            buttons = QHBoxLayout()
            buttons.addWidget(self.send)
            buttons.addWidget(self.ptt)
            layout = QVBoxLayout()
            layout.addWidget(QLabel("NOVA"))
            layout.addWidget(self.output)
            layout.addWidget(self.entry)
            layout.addLayout(buttons)
            layout.addWidget(self.speak)
            layout.addWidget(self.wake)
            layout.addWidget(self.status)
            root = QWidget()
            root.setLayout(layout)
            self.setCentralWidget(root)
            self.send.clicked.connect(self.submit)
            self.entry.returnPressed.connect(self.submit)
            self.ptt.clicked.connect(self.capture_voice)
            self.wake.toggled.connect(self.toggle_wake)
            self.command_worker = self.voice_worker = self.wake_worker = self.speech_worker = None
            self.wake_controller = None

        def submit(self):
            command = self.entry.text().strip()
            if not command:
                return
            self.entry.clear()
            self.output.append(f"You: {command}")
            self.send.setEnabled(False)
            self.command_worker = CommandWorker(command, handler)
            self.command_worker.completed.connect(self.respond)
            self.command_worker.start()

        def respond(self, message):
            self.output.append(f"Nova: {message}")
            self.send.setEnabled(True)
            if self.speak.isChecked():
                self.speech_worker = SpeechWorker(speaker, message)
                self.speech_worker.failed.connect(self.on_voice_error)
                self.speech_worker.start()

        def capture_voice(self):
            if self.voice_worker and self.voice_worker.isRunning():
                return
            self.ptt.setEnabled(False)
            self.status.setText("Listening once locally…")
            self.voice_worker = VoiceWorker(push_controller)
            self.voice_worker.captured.connect(self.on_voice_command)
            self.voice_worker.failed.connect(self.on_voice_error)
            self.voice_worker.finished.connect(lambda: self.ptt.setEnabled(True))
            self.voice_worker.start()

        def on_voice_command(self, command):
            if command:
                self.entry.setText(command)
                self.submit()
            else:
                self.status.setText("No speech detected")

        def on_voice_error(self, message):
            self.status.setText(message)

        def toggle_wake(self, enabled):
            if enabled:
                if self.wake_worker and self.wake_worker.isRunning():
                    return
                self.status.setText("Wake-word listener active locally. Say 'Nova' to activate.")
                self.wake_controller = VoiceController(VoiceSettings(wake_word_enabled=True))
                self.wake_worker = VoiceWorker(self.wake_controller, wake_mode=True)
                self.wake_worker.captured.connect(self.on_voice_command)
                self.wake_worker.failed.connect(self.on_wake_error)
                self.wake_worker.finished.connect(self.on_wake_finished)
                self.wake_worker.start()
            else:
                if self.wake_controller:
                    self.wake_controller.stop()
                self.status.setText("Wake-word listener stopping…")

        def on_wake_error(self, message):
            self.status.setText(message)
            self.wake.blockSignals(True)
            self.wake.setChecked(False)
            self.wake.blockSignals(False)

        def on_wake_finished(self):
            if self.wake.isChecked():
                self.wake.blockSignals(True)
                self.wake.setChecked(False)
                self.wake.blockSignals(False)
            self.status.setText("Wake-word listener stopped")

        def closeEvent(self, event):
            if self.wake_controller:
                self.wake_controller.stop()
            push_controller.stop()
            for worker in (self.command_worker, self.voice_worker, self.wake_worker, self.speech_worker):
                if worker and worker.isRunning():
                    worker.wait(1500)
            core.running = False
            event.accept()

    window = Window()
    window.show()
    return qt_app.exec()
