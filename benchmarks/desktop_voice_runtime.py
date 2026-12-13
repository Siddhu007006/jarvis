"""Profile native desktop wake, local speech routing and Windows output without cloud calls."""

import argparse
import base64
from contextlib import ExitStack
from functools import wraps
import json
import os
from pathlib import Path
import re
import subprocess
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Event, Thread, current_thread
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
import wave

from BlackPrince.ues.publication import atomic_json
from benchmarks.black_prince_live import cadence_by_pressure
from benchmarks.dxgi_memory import DxgiMemory
from core.telemetry import ResourceTelemetry


def synthesis_failure_signals(*payloads):
    """Persist native codes and known error identifiers only, never process output."""
    message = "\n".join(value.decode("utf-8", "replace").replace("\0", "") for value in payloads)
    return {
        "native_codes": sorted(set(re.findall(r"\b(?:0x)?[89a-fA-F][0-9a-fA-F]{7}\b", message))),
        "script_entered": "MK37_WINRT_SCRIPT_ENTERED" in message,
        "clr_startup_failed": bool(re.search(r"starting the CLR failed|loading managed Windows PowerShell failed", message, re.I)),
        "shell_initialization_failed": "A failure occurred during initialization" in message,
        "exception_types": sorted(set(re.findall(r"\b(?:System\.|Microsoft\.)[\w.]+Exception\b", message))),
    }


def observe_synthesis_process(records, *, synthetic_only=False):
    """Benchmark-only subprocess boundary for the existing WinRT provider."""
    def run(command, *, input, stdout, stderr, check, timeout, creationflags):
        import psutil

        command = list(command)
        script = base64.b64decode(command[-1]).decode("utf-16-le")
        script = "[Console]::Error.WriteLine('MK37_WINRT_SCRIPT_ENTERED')\n" + script
        command[-1] = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        with TemporaryFile() as errors, subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=stdout, stderr=errors, creationflags=creationflags,
        ) as process:
            record = {"pid": process.pid, "provider": "Windows.Media.SpeechSynthesis", "image": Path(command[0]).name,
                      "thread": current_thread().name}
            records.append(record)
            try:
                record["private_bytes_at_spawn"] = psutil.Process(process.pid).memory_info().private
            except psutil.Error:
                pass
            try:
                process.communicate(input, timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                record["timeout"] = True
                raise
            record["exit_code"] = process.returncode
            record["stderr_bytes"] = errors.tell()
            errors.seek(0)
            diagnostics = errors.read(8192)
            record.update(synthesis_failure_signals(diagnostics))
            if process.returncode:
                with Path(stdout.name).open("rb") as output:
                    record["stdout_bytes"] = os.fstat(output.fileno()).st_size
                    record.update(synthesis_failure_signals(diagnostics, output.read(8192)))
                if synthetic_only and not record["script_entered"]:
                    # This run sends a fixed diagnostic command and never sends
                    # owner speech. Preserve the host's specific startup error.
                    message = diagnostics.decode("utf-8", "replace").replace("\0", "").strip()
                    record["startup_diagnostic"] = re.sub(r'(?i)[a-z]:\\[^\r\n<>"|]*', '<local path>', message)[:2048]
            result = subprocess.CompletedProcess(command, process.returncode)
            if check:
                result.check_returncode()
            return result

    return SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL, CREATE_NO_WINDOW=subprocess.CREATE_NO_WINDOW,
                           TimeoutExpired=subprocess.TimeoutExpired, CalledProcessError=CalledProcessError)


def synthetic_command(path):
    import numpy as np

    with wave.open(str(path), "rb") as stream:
        if stream.getsampwidth() != 2 or stream.getnchannels() != 1:
            raise ValueError("Expected Windows mono PCM16 synthesis.")
        pcm = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
        points = np.arange(int(len(pcm) * 16000 / stream.getframerate())) * stream.getframerate() / 16000
    return np.interp(points, np.arange(len(pcm)), pcm).astype("<i2").tobytes()


def run(destination, *, avatar=False, owner_voice=False, soak_seconds=0, sample_nvidia=False,
        require_live_ready=False, synthesis_candidate=False, allow_turn=lambda: True):
    destination.mkdir(parents=True, exist_ok=False)
    if soak_seconds:
        from benchmarks.wake_word_compare import safe_to_start

        sample, permitted = safe_to_start()
        if not permitted:
            record = {"status": "BLOCKED_START_HEADROOM", "physical_mib": sample.available_mib,
                      "commit_headroom_bytes": sample.commit_headroom_bytes,
                      "soak_seconds_requested": soak_seconds}
            atomic_json(destination / "runtime.json", record)
            print(json.dumps(record))
            return 1
    if avatar or not owner_voice:
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication
    from core.conversation_ports import _play_wav, play_windows_runtime, preferred_tts, write_windows_speech
    from core.desktop_tools import DesktopTools
    from core.desktop_wake import DesktopWake
    from core.speech_input import NoSpeechDetected, SpeechTurn, local_speech, record_microphone
    from main import main
    from ui import dynamic_island
    from ui.desktop_mvp import DesktopChat

    app = QApplication(["jarvis-desktop-voice-profile"])
    telemetry = ResourceTelemetry(os.getpid())
    graphics = DxgiMemory()
    start = perf_counter()
    report = {"status": "TIMEOUT", "voice_input": "OWNER_MIC" if owner_voice else "SYNTHETIC_COMMAND",
              "avatar_requested": avatar, "rows": [], "stages": [], "startup_baseline": telemetry.sample(),
              "soak_seconds_requested": soak_seconds, "nvidia_adapter_samples": [], "synthesis_processes": [],
              "synthesis_binding": "PyWinRT candidate" if synthesis_candidate else "PowerShell"}
    islands = []
    frame_swaps = []
    watched_view = None
    phase_started = start
    step = 0
    turn_sent = False
    injected = False
    started_playback = False
    succeeded_playback = False
    playback_ended_at = None
    original_island = dynamic_island.DynamicIslandQt
    stop_gpu = Event()

    def gpu_series():
        from benchmarks.nvml_activity import NvmlActivity

        reader = NvmlActivity(os.getpid())
        try:
            for _ in range(1 + (65 + soak_seconds) // 2):
                if stop_gpu.is_set():
                    break
                report["nvidia_adapter_samples"].append(
                    {"elapsed_ms": round((perf_counter() - start) * 1000), "activity": reader.sample()}
                )
                if stop_gpu.wait(2.):
                    break
        finally:
            reader.close()

    def sample(island, label):
        controller = getattr(island, "_avatar_controller", None)
        runtime = island._runtime_manager.snapshot()
        report["rows"].append({
            "elapsed_ms": round((perf_counter() - start) * 1000),
            "stage": label,
            "render": controller.status().mode if controller else "disabled",
            "pressure": controller.status().pressure if controller else None,
            "resource": telemetry.sample(),
            "dxgi": graphics.sample(),
            "runtime": runtime,
        })

    def timed(name, invoke):
        @wraps(invoke)
        def call(*args, **kwargs):
            began = perf_counter()
            result = "interrupted"
            exit_code = None
            try:
                value = invoke(*args, **kwargs)
            except Exception as error:
                result = type(error).__name__
                if isinstance(error, CalledProcessError):
                    exit_code = error.returncode
                raise
            else:
                result = getattr(value, "status", "returned")
                return value
            finally:
                stage = {"name": name, "ms": round((perf_counter() - began) * 1000, 2), "result": result}
                if exit_code is not None:
                    stage["exit_code"] = exit_code
                report["stages"].append(stage)
        return call

    def factory():
        island = original_island()
        islands.append(island)
        return island

    def stop(status):
        report["status"] = status
        poll.stop()
        collect.stop()
        if islands:
            islands[0].destroy()
        else:
            app.exit(1)

    def playback(text, cancel, on_playback, **options):
        nonlocal started_playback, succeeded_playback, playback_ended_at

        def playing():
            nonlocal started_playback
            started_playback = True
            on_playback()

        timed("windows_synthesis_and_playback", play_windows_runtime)(text, cancel, playing, **options)
        playback_ended_at = perf_counter()
        succeeded_playback = True

    def capture(cancel, **options):
        nonlocal injected
        if not owner_voice:
            if injected:
                raise NoSpeechDetected("Synthetic one-turn input completed.")
            injected = True
            return SpeechTurn(pcm)
        return record_microphone(cancel, **options)

    def acquire():
        if islands and getattr(islands[0], "_runtime_manager", None):
            sample(islands[0], ("desktop_start", "wake_start", "wake_idle", "voice_turn", "soak")[step])

    def advance():
        nonlocal step, phase_started, turn_sent, watched_view
        if not islands:
            return
        panel = islands[0].findChild(DesktopChat)
        if panel is None:
            return
        controller = getattr(islands[0], "_avatar_controller", None)
        if controller is not None and controller.view is not None and controller.view is not watched_view:
            watched_view = controller.view
            watched_view.frameSwapped.connect(
                lambda: frame_swaps.append((perf_counter(), f"{step}:{controller.status().pressure}"))
            )
        seconds = perf_counter() - phase_started
        if step == 0 and seconds >= 6.:
            if require_live_ready and (controller is None or controller.status().mode != "live_3d"):
                if seconds >= 18. or (controller is not None and controller.status().phase == "unavailable"):
                    stop("BLOCKED_RENDER_READINESS")
                return
            if soak_seconds:
                from benchmarks.wake_word_compare import safe_to_start

                headroom, permitted = safe_to_start()
                report["wake_start_headroom"] = {"physical_mib": headroom.available_mib,
                                                 "commit_bytes": headroom.commit_headroom_bytes}
                if not permitted:
                    stop("BLOCKED_WAKE_HEADROOM")
                    return
            panel.wake.setChecked(True)
            step, phase_started = 1, perf_counter()
        elif step == 1:
            if panel.wake_state.text() == "Wake microphone ready":
                report["wake_ready_ms_after_enable"] = round(seconds * 1000)
                step, phase_started = 2, perf_counter()
            elif seconds > 16.:
                stop("BLOCKED_WAKE_READINESS")
        elif step == 2 and seconds >= 5.:
            if not allow_turn():
                return
            step, phase_started = 3, perf_counter()
            if owner_voice:
                panel.open_chat()
                print("Say Jarvis. Wait for SPEAK in chat, then say Battery status.", flush=True)
            elif not panel._begin_voice(None):
                stop("VOICE_BUSY")
            else:
                turn_sent = True
                if controller is not None and controller.status().mode == "live_3d":
                    report["concurrent_motion"] = controller.request_stance("step-forward 4")
        elif step == 3:
            if (owner_voice and started_playback and controller is not None
                    and controller.status().mode == "live_3d" and "concurrent_motion" not in report):
                report["concurrent_motion"] = controller.request_stance("step-forward 4")
            if succeeded_playback:
                panel._conversation.cancel()
                report["playback_started"] = started_playback
                # Route success can also be a spoken explanation. Require the
                # operation's read-only response, without retaining any text.
                battery = any(line.startswith(("Jarvis: Battery:", "Jarvis: No battery detected"))
                              for line in panel.transcript.toPlainText().splitlines())
                report["battery_reply_verified"] = battery
                if "concurrent_motion" in report:
                    report["concurrent_motion_result"] = controller.status().movement
                if not battery:
                    stop("PARTIAL")
                elif avatar and (controller is None or controller.status().mode != "live_3d"):
                    stop("VOICE_PASS_RENDER_UNAVAILABLE")
                elif avatar and "reached" not in report.get("concurrent_motion_result", ""):
                    if perf_counter() - playback_ended_at >= 8.:
                        stop("VOICE_PASS_MOTION_UNVERIFIED")
                elif soak_seconds:
                    step, phase_started = 4, perf_counter()
                else:
                    stop("PASS")
            elif (turn_sent and not panel.cancel.isEnabled()) or seconds > 32.:
                stop("VOICE_TURN_UNVERIFIED")
        elif step == 4 and seconds >= soak_seconds:
            retained = [row for row in report["rows"] if row["stage"] == "soak"]
            report["soak_seconds_observed"] = round(seconds, 2)
            report["wake_ready_after_soak"] = panel.wake_state.text() == "Wake microphone ready"
            live = retained and all(row["render"] == "live_3d" for row in retained)
            stop("PASS" if report["wake_ready_after_soak"] and (not avatar or live) else "SOAK_INTERRUPTED")

    def checked(callback):
        def invoke():
            try:
                callback()
            except Exception as error:
                report["diagnostic"] = type(error).__name__
                stop("BENCHMARK_ERROR")
        return invoke

    with TemporaryDirectory(prefix="mk37-voice-profile-") as directory, ExitStack() as stack:
        stack.callback(graphics.close)
        stack.callback(telemetry.close)
        stack.enter_context(patch("core.conversation_ports.subprocess", observe_synthesis_process(
            report["synthesis_processes"], synthetic_only=not owner_voice)))
        folder = Path(directory)
        if not owner_voice:
            wav = folder / "command.wav"
            write_windows_speech("Battery status.", wav, female_only=True)
            pcm = synthetic_command(wav)
        args = ["main.py", "--desktop-mvp"]
        if avatar:
            args += ["--avatar", "--avatar-lightweight"]
        for symbol, options in (
            ("sys.argv", {"new": args}),
            ("system.single_instance.ensure_single_instance", {"return_value": True}),
            ("ui.dynamic_island.DynamicIslandQt", {"side_effect": factory}),
            ("ui.dynamic_island.POSITION_PATH", {"new": folder / "island.json"}),
            ("ui.desktop_mvp.default_task_store_path", {"return_value": folder / "tasks.sqlite3"}),
            ("core.task_store.default_task_store_path", {"return_value": folder / "tasks.sqlite3"}),
            ("ui.desktop_mvp.configured_groq_reply", {"side_effect": AssertionError("cloud disabled")}),
            ("ui.desktop_mvp.configured_groq_microphone_speech", {"side_effect": AssertionError("cloud disabled")}),
            ("core.engine._get_flogger", {"return_value": None}),
            ("core.desktop_conversation.record_microphone", {"new": timed("command_capture", capture)}),
            ("core.desktop_conversation.local_speech", {"new": timed("admitted_local_stt", local_speech)}),
            ("core.desktop_wake.DesktopWake.recognize_keywords", {"new": timed("local_keyword_stt", DesktopWake.recognize_keywords)}),
            ("core.desktop_tools.DesktopTools.handle", {"new": timed("local_reply", DesktopTools.handle)}),
            ("core.conversation_ports.play_windows_runtime", {"new": playback}),
            ("core.conversation_ports.write_windows_speech", {"new": timed("windows_synthesis", write_windows_speech)}),
            ("core.conversation_ports._play_wav", {"new": timed("audio_playback", _play_wav)}),
            ("ui.desktop_mvp.preferred_tts", {"new": lambda tell, **options: preferred_tts(tell, windows_only=True, **options)}),
        ):
            stack.enter_context(patch(symbol, **options))
        phase_started = perf_counter()
        poll = QTimer(interval=100)
        collect = QTimer(interval=500)
        poll.timeout.connect(checked(advance))
        collect.timeout.connect(checked(acquire))
        poll.start()
        collect.start()
        watchdog = QTimer(interval=(65 + soak_seconds) * 1_000, singleShot=True)
        watchdog.timeout.connect(lambda: stop("TIMEOUT"))
        watchdog.start()
        gpu_worker = Thread(target=gpu_series, name="mk37-benchmark-nvidia", daemon=True)
        if sample_nvidia:
            gpu_worker.start()
        try:
            report["qt_exit"] = main()
        finally:
            stop_gpu.set()
            if sample_nvidia:
                gpu_worker.join(4.)
                report["nvidia_sampler_stopped"] = not gpu_worker.is_alive()
                if gpu_worker.is_alive() and report["status"] == "PASS":
                    report["status"] = "GPU_SAMPLER_TIMEOUT"
        poll.stop()
        collect.stop()
        watchdog.stop()
        if islands:
            sample(islands[0], "shutdown")
    report["frame_interval_ms_by_stage_and_pressure"] = cadence_by_pressure(frame_swaps)
    atomic_json(destination / "runtime.json", report)
    print(json.dumps({key: report.get(key) for key in ("status", "wake_ready_ms_after_enable", "stages")}))
    return int(report["status"] != "PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--avatar", action="store_true")
    parser.add_argument("--owner-voice", action="store_true")
    parser.add_argument("--soak-seconds", type=int, choices=range(601), default=0, metavar="0..600")
    parser.add_argument("--sample-nvidia", action="store_true")
    options = parser.parse_args()
    raise SystemExit(run(options.destination, avatar=options.avatar, owner_voice=options.owner_voice,
                         soak_seconds=options.soak_seconds, sample_nvidia=options.sample_nvidia))
