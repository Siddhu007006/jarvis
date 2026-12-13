"""Exercise the real Windows desktop recovery loop with stricter injected pressure."""

import argparse
from contextlib import ExitStack
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from benchmarks.avatar_runtime import gpu_snapshot
from BlackPrince.ues.publication import atomic_json
from core.resource_manager import MemoryPressure, ResourceManager
from core.telemetry import ResourceTelemetry


class ControlledPressure:
    """Never grant a tier that the real ResourceManager currently denies."""

    _AVAILABLE_MIB = {
        MemoryPressure.HIGH: 1100, MemoryPressure.CRITICAL: 620,
    }

    def __init__(self):
        self.manager = ResourceManager()
        self.requested = MemoryPressure.HIGH
        self.actual = None
        self.count = 0

    def sample(self):
        self.actual = self.manager.sample()
        self.count += 1
        if ResourceManager._severity(self.requested) <= ResourceManager._severity(self.actual.pressure):
            return self.actual
        return replace(self.actual, pressure=self.requested,
                       available_mib=min(self.actual.available_mib,
                                         self._AVAILABLE_MIB.get(self.requested, self.actual.available_mib)))


def run(destination):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication
    from main import main
    from ui import dynamic_island
    from ui.desktop_mvp import DesktopChat

    destination.mkdir(parents=True, exist_ok=False)
    app = QApplication(["jarvis-native-recovery-test"])
    pressure = ControlledPressure()
    telemetry = ResourceTelemetry(os.getpid())
    original = dynamic_island.DynamicIslandQt
    instances, checks = [], {}
    step, after_sample = 0, 0
    start = monotonic()
    report = {"status": "TIMEOUT", "checks": checks, "samples": {},
              "control": "injected pressure can only be stricter than the real Windows resource tier",
              "before": telemetry.sample(), "gpu_before": gpu_snapshot()}

    def factory():
        island = original()
        instances.append(island)
        return island

    def stop(status):
        timer.stop()
        report["status"] = status
        if instances:
            instances[0].destroy()
        else:
            app.exit(88)

    def record(label, avatar, chat):
        report["samples"][label] = {
            "seconds": round(monotonic() - start, 2), "actual_pressure": pressure.actual.pressure.value,
            "requested_pressure": pressure.requested.value, "status": asdict(avatar.status()),
            "chat_visible": chat.isVisible(), "frame_interval_ms": avatar._frames.interval(),
            "frame_timer": avatar._frames.isActive(), "resources": telemetry.sample(),
        }

    def advance(next_pressure):
        nonlocal step, after_sample
        pressure.requested = next_pressure
        after_sample = pressure.count
        step += 1

    def check():
        nonlocal step
        try:
            if not instances:
                return
            island = instances[0]
            avatar = getattr(island, "_avatar_controller", None)
            chat = island.findChild(DesktopChat)
            if avatar is None or chat is None:
                return
            status = avatar.status()
            if step == 0:
                checks["cold_high_no_3d_attempt"] = (
                    status.phase == "deferred" and status.load_attempts == 0 and avatar.view is None
                )
                checks["portrait_primary"] = bool(avatar._portrait and avatar._portrait.isVisible()
                                                   and not avatar._frames.isActive() and not chat.isVisible())
                record("cold_high", avatar, chat)
                assert all(checks.values())
                avatar._portrait.grab().save(str(destination / "high-portrait.png"))
                chat.open_chat()
                chat.speak.setChecked(False)
                assert chat._submit("Where is Black Prince?")
                step = 1
            elif step == 1 and not chat.cancel.isEnabled():
                content = chat.transcript.toPlainText()
                checks["local_status"] = "high memory pressure" in content and "checks every 5 seconds" in content
                assert checks["local_status"]
                chat.close()
                advance(MemoryPressure.MODERATE)
            elif step == 2 and status.phase == "recovering":
                checks["recovery_waits_for_second_sample"] = status.load_attempts == 0 and avatar.view is None
                record("first_safe_sample", avatar, chat)
                step = 3
            elif step == 3 and status.renderer_active:
                frame = avatar.view.grabWindow()
                checks["automatically_loaded"] = (status.load_attempts == 1 and not status.portrait_visible
                                                   and not frame.isNull())
                frame.save(str(destination / "recovered-3d.png"))
                report["graphics"] = avatar.view.rendererInterface().graphicsApi().name
                record("moderate_3d", avatar, chat)
                advance(MemoryPressure.NORMAL)
            elif step == 4 and pressure.count > after_sample:
                record("normal_requested", avatar, chat)
                checks["normal_or_host_tier_retained"] = (status.loaded and status.load_attempts == 1
                                                          and avatar._frames.interval() in (33, 66))
                advance(MemoryPressure.HIGH)
            elif step == 5 and pressure.count > after_sample:
                checks["resident_high_low_power"] = (status.renderer_active and status.load_attempts == 1
                                                     and avatar._frames.interval() == 125)
                record("resident_high", avatar, chat)
                advance(MemoryPressure.CRITICAL)
            elif step == 6 and status.phase == "suspended":
                checks["critical_releases_3d"] = (avatar.view is None and avatar._portrait is None
                                                  and not avatar._frames.isActive() and status.load_attempts == 1)
                record("critical", avatar, chat)
                advance(MemoryPressure.MODERATE)
            elif step == 7 and status.phase == "recovering":
                checks["critical_recovery_waits"] = status.load_attempts == 1
                record("critical_recovering", avatar, chat)
                step = 8
            elif step == 8 and status.renderer_active:
                record("restored_3d", avatar, chat)
                checks["no_duplicate_renderer"] = status.load_attempts == 2 and avatar._portrait is None
                checks["chat_continued"] = "Where is Black Prince?" in chat.transcript.toPlainText()
                stop("PASS" if all(checks.values()) else "FAIL")
        except Exception as error:
            report["diagnostic"] = f"{type(error).__name__}: {error}"
            stop("FAIL")

    with TemporaryDirectory(prefix="mk37-avatar-recovery-") as directory, ExitStack() as stack:
        folder = Path(directory)
        for target, options in (
            ("sys.argv", {"new": ["main.py", "--desktop-mvp", "--avatar"]}),
            ("system.single_instance.ensure_single_instance", {"return_value": True}),
            ("ui.dynamic_island.DynamicIslandQt", {"side_effect": factory}),
            ("ui.dynamic_island.POSITION_PATH", {"new": folder / "island.json"}),
            ("ui.desktop_mvp.default_task_store_path", {"return_value": folder / "tasks.sqlite3"}),
            ("ui.desktop_mvp.preferred_tts", {"return_value": lambda *_: None}),
            ("ui.desktop_mvp.configured_groq_reply", {"side_effect": AssertionError("unexpected cloud request")}),
            ("ui.avatar.get_resource_manager", {"return_value": pressure}),
        ):
            stack.enter_context(patch(target, **options))
        timer = QTimer(interval=120)
        timer.timeout.connect(check)
        timer.start()
        watchdog = QTimer(interval=54_000, singleShot=True)
        watchdog.timeout.connect(lambda: stop("BLOCKED_HOST_PRESSURE" if pressure.actual and
                                                pressure.actual.pressure in (MemoryPressure.HIGH, MemoryPressure.CRITICAL)
                                                else "TIMEOUT"))
        watchdog.start()
        try:
            report["qt_exit"] = main()
        finally:
            timer.stop()
            watchdog.stop()
            report["after"] = telemetry.sample()
            telemetry.close()
    report["gpu_after"] = gpu_snapshot()
    if instances:
        island = instances[0]
        avatar = island._avatar_controller
        report["released"] = not avatar.available and not avatar._pressure.isActive() and not avatar._frames.isActive()
        report["runtime_stopped"] = island._runtime_shutdown_snapshot["shutdown_complete"]
    atomic_json(destination / "runtime.json", report)
    print(json.dumps({key: report.get(key) for key in ("status", "checks", "diagnostic", "released", "runtime_stopped")}))
    return int(report["status"] != "PASS" or not report.get("released") or not report.get("runtime_stopped"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    opts = parser.parse_args()
    os.environ.pop("QT_QPA_PLATFORM", None)
    os.environ.setdefault("QSG_RENDER_LOOP", "basic")
    raise SystemExit(run(opts.destination))
