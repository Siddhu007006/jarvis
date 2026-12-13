"""Measure fixed Jarvis workloads under explicit Windows Job Object commit caps."""

import argparse
from contextlib import ExitStack
from ctypes import byref, sizeof
import faulthandler
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, perf_counter, process_time, sleep
from types import SimpleNamespace
from unittest.mock import patch
import wave

import psutil

from core.isolated_worker import containment
from core.resource_manager import MemoryPressure, ResourceManager


MIB = 2**20
ROOT = Path(__file__).resolve().parents[1]
WORKLOADS = ("desktop", "desktop-speech", "engine-import", "asset", "motor", "qt-timing", "synthesis", "speech-parity", "tts-denial", "envelope", "playback", "integrated", "voice-vad-default", "voice-vad-single", "desktop-vad-default", "desktop-vad-native", "stt-probe-torch", "stt-probe-ctranslate", "stt-probe-production")


def atomically(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def trace():
    process = psutil.Process()
    memory = process.memory_info()
    times = process.cpu_times()
    return {"working_set_bytes": memory.rss, "private_bytes": memory.private,
            "cpu_s": times.user + times.system, "threads": process.num_threads()}


def run_asset(folder):
    from hashlib import file_digest
    from core.avatar_asset import BLACK_PRINCE_LIVE_SHA256, LIVE_AVATAR, load_desktop_avatar

    staged = folder / "avatar.glb"
    asset = load_desktop_avatar(LIVE_AVATAR, stage=staged)
    with staged.open("rb") as source:
        digest = file_digest(source, "sha256").hexdigest()
    return {"status": "FUNCTIONAL" if digest == BLACK_PRINCE_LIVE_SHA256 else "CHECK_FAILED",
            "staged_digest": digest, "bounds": asset.bounds, "numpy_loaded": "numpy" in sys.modules,
            "ready": trace()}


def run_motor(folder):
    from core.avatar_asset import LIVE_AVATAR, load_desktop_avatar
    from BlackPrince.runtime.presence import DesktopPresence

    asset = load_desktop_avatar(LIVE_AVATAR, stage=folder / "avatar.glb")
    controller = DesktopPresence()
    controller.settle_initial_pose()
    digest = sha256()
    durations = []
    ready = trace()
    # Identical authored asset, UES hair solver and pose/face outputs for every cap.
    for state, speech in (("IDLE", 0.), ("LISTENING", 0.), ("SPEAKING", .35)):
        for _ in range(32):
            started = perf_counter()
            pose, expression = controller.update(.05, state, (.2, -.1), speech, hair_enabled=True)
            durations.append((perf_counter() - started) * 1000)
            digest.update(json.dumps(([tuple(t.position_m + t.orientation_xyzw) for t in pose.values()],
                                      expression), separators=(",", ":")).encode())
    ordered = sorted(durations)
    checks = {"breath_bindings": len(asset.expressions["uesBreath"]) == 2, "speech_motion": expression["aa"] > 0.}
    return {"status": "FUNCTIONAL" if all(checks.values()) else "CHECK_FAILED", "checks": checks,
            "pose_digest": digest.hexdigest(), "update_p95_ms": ordered[int(.95 * len(ordered))],
            "controller_ready": ready}


def run_voice_vad():
    """Synthetic command-boundary workload, with no audio devices or personal content."""
    from array import array
    from math import sin
    from core.speech_input import command_speech_bounds

    data = array("h", (int(1800*sin(i*.071)) if 22_400 <= i < 70_400 else 0
                       for i in range(96_000))).tobytes()
    boundaries, times = [], []
    for _ in range(20):
        started = perf_counter()
        boundaries.append(command_speech_bounds(data, 20_000))
        times.append((perf_counter()-started)*1000)
    ordered = sorted(times)
    valid = all(item == boundaries[0] and item is not None for item in boundaries)
    return {"status": "FUNCTIONAL" if valid else "CHECK_FAILED", "bounds": boundaries[0],
            "median_ms": ordered[len(ordered)//2], "p95_ms": ordered[18], "ready": trace(),
            "numpy_loaded": "numpy" in sys.modules}


def run_stt_device_probe(mode):
    """Compare device selection after the same faster-whisper import; no model."""
    from faster_whisper import WhisperModel  # noqa: F401

    before_probe = trace()
    started = perf_counter()
    if mode == "stt-probe-torch":
        import torch
        cuda = bool(torch.cuda.is_available())
    elif mode == "stt-probe-ctranslate":
        import ctranslate2
        try:
            cuda = (ctranslate2.get_cuda_device_count() > 0 and
                    "float16" in ctranslate2.get_supported_compute_types("cuda"))
        except (RuntimeError, ValueError):
            cuda = False
    else:
        from core.stt import _whisper_device
        cuda = _whisper_device() == ("cuda", "float16")
    return {"status": "FUNCTIONAL", "route": "cuda-float16" if cuda else "cpu-int8",
            "probe_ms": round((perf_counter()-started)*1000, 3),
            "before_probe": before_probe, "after_probe": trace(), "torch_loaded": "torch" in sys.modules}


def run_desktop(folder, packages=None, *, allow_turn=lambda: True, voice_vad=None):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication
    from ui import dynamic_island
    from ui.desktop_mvp import DesktopChat
    from main import main

    speak = packages is not None

    app = QApplication(["mk37-budget-desktop"])
    island_type = dynamic_island.DynamicIslandQt
    islands = []
    evidence = {"status": "TIMEOUT", "checks": {}}

    def factory():
        island = island_type()
        islands.append(island)
        return island

    def exercise():
        try:
            if not islands:
                return
            panel = islands[0].findChild(DesktopChat)
            if panel is None:
                return
            if "ready" not in evidence:
                if not allow_turn():
                    return
                panel.speak.setChecked(speak)
                evidence["ready"] = trace()
                if voice_vad is None:
                    if not panel._submit("Battery status" if speak else "What can you do?"):
                        raise ValueError("Could not submit local capability request.")
                else:
                    panel.talk.click()
            elif not panel.cancel.isEnabled():
                transcript = panel.transcript.toPlainText()
                evidence["checks"] = {
                    "local_response": any(line.startswith(("Jarvis: Battery:", "Jarvis: No battery detected"))
                                          for line in transcript.splitlines()) if speak else "I can check battery" in transcript,
                    "wake_opt_in": not panel.wake.isChecked(),
                    "cloud_transport_still_lazy": "httpx" not in sys.modules,
                }
                if voice_vad is not None:
                    evidence["checks"]["synthetic_voice_turn"] = "You (voice): what can you do" in transcript
                    evidence["checks"]["native_detector_without_numpy"] = "numpy" not in sys.modules
                if speak:
                    evidence["checks"]["playback_api_drained"] = bool(evidence.get("playback_api_drained"))
                evidence["status"] = ("FUNCTIONAL" if evidence["checks"]["local_response"]
                                      and evidence["checks"]["wake_opt_in"]
                                      and (voice_vad is None or evidence["checks"]["synthetic_voice_turn"])
                                      and (not speak or evidence["checks"]["playback_api_drained"]) else "CHECK_FAILED")
                timer.stop()
                islands[0].destroy()
        except Exception as exc:
            evidence["status"] = "CHECK_FAILED"
            evidence["error"] = type(exc).__name__
            app.exit(1)

    with ExitStack() as patches:
        if voice_vad is not None:
            from array import array
            from math import sin
            from types import SimpleNamespace
            from core.speech_input import SpeechResult

            pcm = array("h", (int(1800*sin(i*.071)) if 22400 <= i < 70400 else 0
                              for i in range(96000))).tobytes()
            audio = SimpleNamespace(query_devices=lambda *_a, **_k: {"name": "synthetic benchmark"},
                                    check_input_settings=lambda **_k: None, PortAudioError=RuntimeError)
            patches.enter_context(patch.dict(sys.modules, sounddevice=audio))
            patches.enter_context(patch("core.speech_input.capture_with_ready",
                                        return_value=(pcm, {"frames_at_speak": 20000})))
            patches.enter_context(patch("core.desktop_conversation.local_speech",
                                        return_value=SpeechResult("what can you do", "ok")))
            if voice_vad == "numpy":
                patches.enter_context(patch("core.native_speech_vad._function", return_value=None))
        if speak:
            from core import conversation_ports, windows_speech

            actual_play = conversation_ports._play_wav

            def observe_play(*args, **kwargs):
                started = perf_counter()
                actual_play(*args, **kwargs)
                evidence.update(playback_api_drained=True, playback_wall_ms=round((perf_counter() - started) * 1000, 2))

            patches.enter_context(patch.object(windows_speech, "available", return_value=True))
            patches.enter_context(patch.object(windows_speech, "worker_command", return_value=benchmark_winrt_command(packages)))
            patches.enter_context(patch.object(conversation_ports, "write_windows_speech", side_effect=AssertionError("native fallback")))
            patches.enter_context(patch.object(conversation_ports, "_play_wav", side_effect=observe_play))
            patches.enter_context(patch("ui.desktop_mvp.preferred_tts", new=lambda tell, **opts:
                                        conversation_ports.preferred_tts(tell, windows_only=True, **opts)))
        for symbol, options in (
            ("sys.argv", {"new": ["main.py", "--desktop-mvp"]}),
            ("system.single_instance.ensure_single_instance", {"return_value": True}),
            ("ui.dynamic_island.DynamicIslandQt", {"side_effect": factory}),
            ("ui.dynamic_island.POSITION_PATH", {"new": folder / "island.json"}),
            ("ui.desktop_mvp.default_task_store_path", {"return_value": folder / "tasks.sqlite3"}),
            ("core.task_store.default_task_store_path", {"return_value": folder / "tasks.sqlite3"}),
        ):
            patches.enter_context(patch(symbol, **options))
        timer = QTimer(interval=75)
        timer.timeout.connect(exercise)
        timer.start()
        watchdog = QTimer(interval=18_000 if speak else 8_000, singleShot=True)
        watchdog.timeout.connect(lambda: app.exit(2))
        watchdog.start()
        evidence["qt_exit"] = main()
        watchdog.stop()
        timer.stop()
    evidence["checks"]["runtime_stopped"] = bool(islands and
        islands[0]._runtime_manager.snapshot()["state"] == "STOPPED")
    if not evidence["checks"]["runtime_stopped"] or evidence["qt_exit"] not in (0, None):
        evidence["status"] = "CHECK_FAILED" if evidence["status"] == "FUNCTIONAL" else evidence["status"]
    return evidence


def run_qt_timing():
    from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer, Qt
    from BlackPrince.runtime.presence import DesktopPresence
    from benchmarks.black_prince_live import summary

    app = QCoreApplication(["mk37-budget-qt-timing"])
    cases = []
    for loaded in (False, True):
        for timer_type in (Qt.TimerType.CoarseTimer, Qt.TimerType.PreciseTimer):
            presence = DesktopPresence() if loaded else None
            if presence is not None:
                presence.settle_initial_pose()
            loop = QEventLoop(app)
            timer = QTimer(app, interval=33)
            timer.setTimerType(timer_type)
            ticks = []
            motor = []
            digest = sha256()
            failures = []

            def frame():
                began = perf_counter()
                ticks.append(began)
                try:
                    if presence is not None and len(ticks) % 2 == 0:
                        pose, expressions = presence.update(.066, "SPEAKING", (.2, -.1), .35, hair_enabled=True)
                        motor.append(1000. * (perf_counter() - began))
                        digest.update(repr(([t.orientation_xyzw for t in pose.values()], expressions)).encode())
                except Exception as error:
                    failures.append(type(error).__name__)
                if failures or len(ticks) >= 72:
                    loop.quit()

            timer.timeout.connect(frame)
            cpu = process_time()
            timer.start()
            loop.exec()
            timer.stop()
            timer.timeout.disconnect(frame)
            cases.append({"timer": timer_type.name, "motor_enabled": loaded, "cpu_seconds": process_time() - cpu,
                          "callback_interval_ms": summary([1000. * (b - a) for a, b in zip(ticks, ticks[1:])]),
                          "motor_update_ms": summary(motor), "pose_digest": digest.hexdigest() if loaded else None,
                          "failures": failures})
    passed = not any(case["failures"] for case in cases) and cases[2]["pose_digest"] == cases[3]["pose_digest"]
    return {"status": "FUNCTIONAL" if passed else "CHECK_FAILED",
            "cases": cases, "callback_target_ms": 33, "includes_native_frame_swaps": False}


def run_playback(folder):
    import tracemalloc
    from core.conversation_ports import _play_wav

    wav = folder / "synthetic.wav"
    with wave.open(str(wav), "wb") as target:
        target.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        block = b"\x00\x30\x00\xd0" * 48000
        for _ in range(60):
            target.writeframes(block)
    del block
    digest = sha256()

    class OutputComplete(Exception):
        pass

    class Stream:
        latency = .01

        def __init__(self, callback, finished_callback, **_options):
            self.callback = callback
            self.finished = finished_callback

        def start(self):
            output = bytearray(4096)
            while True:
                try:
                    self.callback(output, 1024, None, False)
                except OutputComplete:
                    digest.update(output)
                    self.finished()
                    return
                digest.update(output)

        def abort(self):
            raise ValueError("Expected the output to drain.")

        def close(self, **_options):
            pass

    backend = SimpleNamespace(RawOutputStream=Stream, CallbackStop=OutputComplete, PortAudioError=OSError)
    with patch.dict(sys.modules, sounddevice=backend):
        tracemalloc.start()
        try:
            _play_wav(wav, Event(), lambda: None)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    return {"status": "FUNCTIONAL", "playback_witness": "simulated output callback delivering real PCM bytes",
            "traced_python_peak_bytes": peak, "output_digest": digest.hexdigest()}


def run_envelope():
    from core.conversation_ports import _speech_level

    pcm = b"\x23\x00\xd0\x00\xe1\x0f\x42\xf1" * 4000
    started = perf_counter()
    digest = sha256()
    for frame in range(0, 8000, 20):
        level = _speech_level(pcm, frame, 16000, 2)
        digest.update(f"{level:.6f},".encode())
    return {"status": "FUNCTIONAL", "calls": 400, "digest_six_decimals": digest.hexdigest(),
            "elapsed_ms": round((perf_counter() - started) * 1000, 2),
            "numpy_loaded": "numpy" in sys.modules}


def run_tts_denial():
    from core.conversation_ports import preferred_tts

    manager = SimpleNamespace(request_admission=lambda _request: SimpleNamespace(
        admitted=False, lease=None, reason="benchmark denial"))
    started = perf_counter()
    calls = []
    with patch("core.resource_manager.get_resource_manager", return_value=manager), \
            patch("core.conversation_ports.play_windows_runtime", side_effect=lambda *_a, **_kw: calls.append("windows")):
        preferred_tts(lambda _message: None, female_only=True)("Synthetic reply", Event(), lambda: None)
    return {"status": "FUNCTIONAL" if calls == ["windows"] else "CHECK_FAILED",
            "kokoro_module_loaded": "core.tts" in sys.modules, "asyncio_loaded": "asyncio" in sys.modules,
            "elapsed_ms": round((perf_counter() - started) * 1000, 2)}


def run_engine_import():
    started = perf_counter()
    before = trace()
    from core.engine import JarvisEngine

    engine = JarvisEngine(SimpleNamespace(set_state=lambda *_: None))
    result = {"status": "FUNCTIONAL" if engine.ui else "CHECK_FAILED", "before_import": before,
              "ready": trace(), "elapsed_ms": round((perf_counter() - started) * 1000, 2),
              "loaded_modules": {name: name in sys.modules for name in ("numpy", "sounddevice", "pyautogui")}}
    return result


def benchmark_winrt_command(packages):
    from core import windows_speech

    return windows_speech.worker_command(projection_path=packages)


def run_synthesis(folder, packages=None, *, play=False):
    from concurrent.futures import ThreadPoolExecutor
    from hashlib import file_digest
    from benchmarks.desktop_voice_runtime import observe_synthesis_process
    from core import windows_speech
    from core.conversation_ports import write_windows_speech

    records = []
    provider = observe_synthesis_process(records, synthetic_only=True)

    def render(name):
        target = folder / f"{name}.wav"
        started = perf_counter()
        try:
            if packages:
                windows_speech.synthesize("Battery status.", target, female_only=True)
            else:
                write_windows_speech("Battery status.", target, female_only=True)
        except provider.CalledProcessError:
            return None
        except (OSError, ValueError, windows_speech.NativeSpeechUnavailable) as error:
            records.append({"error": type(error).__name__, "winerror": getattr(error, "winerror", None)})
            return None
        synthesis_ms = round((perf_counter() - started) * 1000, 2)
        with wave.open(str(target), "rb") as wav:
            format = [wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes()]
            pcm_digest = sha256(wav.readframes(wav.getnframes())).hexdigest()
        with target.open("rb") as stream:
            return {"format": format, "sha256": file_digest(stream, "sha256").hexdigest(),
                    "pcm_sha256": pcm_digest, "synthesis_ms": synthesis_ms}

    with ExitStack() as stack:
        stack.enter_context(patch("core.conversation_ports.subprocess", provider))
        if packages:
            stack.enter_context(patch.object(windows_speech, "worker_command", return_value=benchmark_winrt_command(packages)))
        main = render("main")
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-synthesis-control") as worker:
            background = worker.submit(render, "worker").result()
    playback = None
    if play and background:
        from core.conversation_ports import _play_wav

        playback = {"api_started": False, "api_drained": False}
        started = perf_counter()
        try:
            _play_wav(folder / "worker.wav", Event(), lambda: playback.update(api_started=True))
        except Exception as error:
            playback["error"] = type(error).__name__
        else:
            playback["api_drained"] = True
        playback["duration_ms"] = round((perf_counter() - started) * 1000, 2)
    passed = bool(main and background and (not play or (playback and playback["api_drained"])))
    return {"status": "FUNCTIONAL" if passed else "CHECK_FAILED", "playback": playback,
            "binding": "PyWinRT" if packages else "PowerShell", "main": main, "worker": background,
            "synthesis_processes": records}


def run_speech_parity(folder, packages):
    from hashlib import file_digest
    from benchmarks.desktop_voice_runtime import observe_synthesis_process
    from core import windows_speech
    from core.conversation_ports import write_windows_speech

    prompts = ("Battery status.", "Is three point five greater than two? Yes, it is.",
               "The café opens at nine. Please check the calendar.",
               "Here is the first item, followed by a brief pause. Here is the second item.")
    commands = {"powershell": write_windows_speech, "direct": windows_speech.synthesize}
    records, cases = [], []
    with patch("core.conversation_ports.subprocess", observe_synthesis_process(records, synthetic_only=True)), \
            patch.object(windows_speech, "worker_command", return_value=benchmark_winrt_command(packages)):
        for female_only in (False, True):
            for index, phrase in enumerate(prompts):
                result = {}
                # Alternate order to avoid attributing all first-call OS cost to one backend.
                for name in (tuple(commands) if index % 2 == 0 else tuple(reversed(commands))):
                    destination = folder / f"{name}-{int(female_only)}-{index}.wav"
                    started = perf_counter()
                    try:
                        commands[name](phrase, destination, female_only=female_only)
                    except Exception as error:
                        result[name] = {"error": type(error).__name__}
                        continue
                    elapsed_ms = round((perf_counter() - started) * 1000, 2)
                    with wave.open(str(destination), "rb") as audio:
                        info = [audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getnframes()]
                    with destination.open("rb") as stream:
                        digest = file_digest(stream, "sha256").hexdigest()
                    result[name] = {"format": info, "digest": digest, "synthesis_ms": elapsed_ms}
                matched = bool(result["direct"].get("digest") and result["direct"]["digest"] == result["powershell"].get("digest"))
                cases.append({"prompt_id": index + 1, "female_only": female_only, "matched": matched, **result})
    return {"status": "FUNCTIONAL" if all(c["matched"] for c in cases) else "CHECK_FAILED",
            "cases": cases, "powershell_processes": records}


def child(workload, folder):
    if workload in ("voice-vad-default", "desktop-vad-default", "desktop-vad-native"):
        os.environ.pop("OPENBLAS_NUM_THREADS", None)
    else:
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("USERPROFILE", str(Path(os.environ["SystemDrive"]) / "Users" / "Default"))
    os.environ.setdefault("PATH", str(Path(os.environ["SystemRoot"]) / "System32"))
    atomically(folder / "ready.json", {"pid": os.getpid()})
    wait = monotonic() + 10.
    while not (folder / "start").exists():
        if monotonic() >= wait:
            return
        sleep(.025)
    settings = json.loads((folder / "start").read_bytes())

    def allow_turn():
        if not settings.get("turn_cap_dip"):
            return True
        (folder / "turn-ready").touch(exist_ok=True)
        return (folder / "turn-cap-applied").is_file()

    logging.disable(logging.INFO)
    before = trace()
    started = perf_counter()
    if workload == "desktop":
        result = run_desktop(folder)
    elif workload in ("desktop-vad-default", "desktop-vad-native"):
        result = run_desktop(folder, voice_vad="numpy" if workload.endswith("default") else "native")
    elif workload == "desktop-speech":
        result = run_desktop(folder, settings["winrt_packages"], allow_turn=allow_turn)
    elif workload == "engine-import":
        result = run_engine_import()
    elif workload == "asset":
        result = run_asset(folder)
    elif workload == "motor":
        result = run_motor(folder)
    elif workload in ("voice-vad-default", "voice-vad-single"):
        result = run_voice_vad()
    elif workload in ("stt-probe-torch", "stt-probe-ctranslate", "stt-probe-production"):
        result = run_stt_device_probe(workload)
    elif workload == "qt-timing":
        result = run_qt_timing()
    elif workload == "playback":
        result = run_playback(folder)
    elif workload == "envelope":
        result = run_envelope()
    elif workload == "tts-denial":
        result = run_tts_denial()
    elif workload == "synthesis":
        result = run_synthesis(folder, settings.get("winrt_packages"), play=settings.get("play_synthesis", False))
    elif workload == "speech-parity":
        result = run_speech_parity(folder, settings["winrt_packages"])
    else:
        from benchmarks.desktop_voice_runtime import run

        os.environ["VOSK_MODEL_PATH"] = settings["wake_model"]
        os.environ["QT_D3D_ADAPTER_INDEX"] = str(settings["d3d_adapter_index"])
        packages = settings.get("winrt_packages")
        report_dir = folder / "integrated"
        with (folder / "watchdog.txt").open("wb") as watchdog, ExitStack() as overrides:
            if packages:
                from core import windows_speech

                overrides.enter_context(patch.object(windows_speech, "worker_command", return_value=benchmark_winrt_command(packages)))
                overrides.enter_context(patch.object(windows_speech, "available", return_value=True))
            faulthandler.dump_traceback_later(35., repeat=True, file=watchdog)
            try:
                run(report_dir, avatar=True, soak_seconds=10, sample_nvidia=True, require_live_ready=True,
                    synthesis_candidate=bool(packages), allow_turn=allow_turn)
            finally:
                faulthandler.cancel_dump_traceback_later()
        evidence = json.loads((report_dir / "runtime.json").read_bytes())
        result = {"status": integrated_verdict(evidence), "full_evidence": evidence}
    result.update(before=before, after=trace(), elapsed_s=round(perf_counter() - started, 3))
    atomically(folder / "result.json", result)


def integrated_verdict(evidence):
    if evidence["status"].startswith("BLOCKED_"):
        return "RUNTIME_ADMISSION_BLOCKED"
    if evidence["status"] != "PASS":
        return evidence["status"]
    rows = [row for row in evidence["rows"] if row["stage"] in ("voice_turn", "soak")]
    if not rows:
        return "FIDELITY_UNVERIFIED"
    if any(row["render"] != "live_3d" or row["pressure"] not in ("normal", "moderate") for row in rows):
        return "FUNCTIONAL_WITH_ADAPTATION"
    return "FUNCTIONAL_WITH_FULL_RENDER_PATH"


def headroom(snapshot, cap_bytes):
    # Host protection is independent of the experiment budget. Denial says
    # nothing about the tested workload's intrinsic requirement.
    reserve = ResourceManager._ENTER_MIB[MemoryPressure.CRITICAL]
    return (snapshot.available_mib >= reserve and snapshot.commit_headroom_bytes is not None
            and snapshot.commit_headroom_bytes >= cap_bytes + reserve * MIB)


def set_trial_cap(job, cap):
    limits, _ = containment._read_limits(job.api, job.job.value)
    limits.job_mem = cap
    job.api.checked("SetInformationJobObject", job.job.value, 9, byref(limits), sizeof(limits))
    containment._job_limits(job.api, job.job.value, cap)


def trial(workload, cap_mib, *, d3d_adapter_index=1, winrt_packages=None, play_synthesis=False, turn_dip_mib=None):
    manager = ResourceManager()
    available = manager.sample()
    cap = cap_mib * MIB
    metadata = {"workload": workload, "job_cap_mib": cap_mib, "physical_start_mib": available.available_mib,
                "host_commit_headroom_bytes": available.commit_headroom_bytes}
    if turn_dip_mib is not None:
        metadata["requested_turn_dip_mib"] = turn_dip_mib
    if not headroom(available, cap):
        return {**metadata, "status": "HOST_SAFETY_BLOCKED"}
    wake_model = None
    if workload == "integrated":
        metadata["requested_d3d_adapter_index"] = d3d_adapter_index
        metadata["requested_synthesis_binding"] = "PyWinRT candidate" if winrt_packages else "PowerShell"
        if reason := manager.compact_avatar_block(available, startup=True):
            return {**metadata, "status": "RUNTIME_ADMISSION_BLOCKED", "reason": reason}
        from core.desktop_wake import local_wake_model

        wake_model = local_wake_model()
        if wake_model is None:
            return {**metadata, "status": "MISSING_LOCAL_MODEL"}
    with TemporaryDirectory(prefix="mk37-budget-") as directory:
        folder = Path(directory)
        deadline = monotonic() + (90. if workload == "integrated" else 25.)
        argv = ["-B", "-m", "benchmarks.runtime_budget", "_child", workload, str(folder)]
        job = containment.launch(sys.executable, argv, ROOT, containment.LaunchGuard(deadline), commit_cap=cap)
        worker_ready = False
        result = {"status": "TIMEOUT"}
        series = []
        changes = []
        restore_at = None
        started = monotonic()
        try:
            while monotonic() < deadline:
                ready = folder / "ready.json"
                if not worker_ready and ready.is_file():
                    identity = json.loads(ready.read_bytes())
                    job.verify_worker(identity["pid"], sys._base_executable)
                    worker_ready = True
                    atomically(folder / "start", {"wake_model": str(wake_model) if wake_model else None,
                                                   "d3d_adapter_index": d3d_adapter_index,
                                                   "winrt_packages": str(winrt_packages) if winrt_packages else None,
                                                   "play_synthesis": play_synthesis,
                                                   "turn_cap_dip": turn_dip_mib is not None})
                if job.root.ended():
                    output = folder / "result.json"
                    result = (json.loads(output.read_bytes()) if output.is_file()
                              else {"status": "INCOMPLETE_EXIT", "exit_code": job.root.exit_code()})
                    break
                if worker_ready:
                    members = job.track_inventory(deadline)
                    snapshots = []
                    for pid in members:
                        try:
                            snapshots.append(psutil.Process(pid).memory_info())
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass
                    if snapshots:
                        series.append({"working_set_bytes": sum(r.rss for r in snapshots),
                                       "private_bytes": sum(r.private for r in snapshots)})
                current = manager.sample()
                if not headroom(current, 0):
                    result = {"status": "HOST_SAFETY_REVOKED", "physical_mib": current.available_mib,
                              "host_commit_headroom_bytes": current.commit_headroom_bytes}
                    break
                if turn_dip_mib is not None and worker_ready and (folder / "turn-ready").is_file():
                    next_cap = None
                    if not changes:
                        next_cap = turn_dip_mib * MIB
                    elif restore_at is not None and monotonic() >= restore_at:
                        if not headroom(current, cap):
                            result = {"status": "CAP_RESTORE_HOST_BLOCKED", "physical_mib": current.available_mib,
                                      "host_commit_headroom_bytes": current.commit_headroom_bytes}
                            break
                        next_cap = cap
                    if next_cap is not None:
                        try:
                            set_trial_cap(job, next_cap)
                        except (OSError, containment.ContainmentError) as error:
                            result = {"status": "CAP_CHANGE_FAILED", "error": type(error).__name__,
                                      "winerror": getattr(error, "winerror", None)}
                            break
                        changes.append({"cap_mib": next_cap // MIB, "elapsed_s": round(monotonic() - started, 3)})
                        if len(changes) == 1:
                            restore_at = monotonic() + 2.
                            (folder / "turn-cap-applied").touch()
                        else:
                            restore_at = None
                sleep(.1)
        finally:
            try:
                job.track_inventory(monotonic() + 2.)
                peak = containment._read_limits(job.api, job.job.value)[0].peak_job_mem
            finally:
                try:
                    job.job.close()
                    end = monotonic() + 5.
                    reaped = [process.ended(end) for process in job.processes.values()]
                finally:
                    for handle in (job.stdin, job.stdout, job.stderr, *(p.handle for p in job.processes.values())):
                        handle.close()
        if result["status"] == "TIMEOUT" and (folder / "watchdog.txt").is_file():
            with (folder / "watchdog.txt").open(encoding="utf-8", errors="replace") as stream:
                stack = stream.read(16_384)
            result["watchdog"] = re.sub(r'File "[^"]*[\\/](?=[^"\\/]+")', 'File "', stack)
        if turn_dip_mib is not None and result["status"].startswith("FUNCTIONAL") and len(changes) != 2:
            result = {**result, "status": "CAP_SEQUENCE_INCOMPLETE"}
        return {**result, **metadata, "native_peak_job_commit_bytes": peak, "verified_cap_changes": changes,
                "worker_identity_verified": worker_ready, "owned_processes_exited": all(reaped),
                "samples": series}


def main():
    if len(sys.argv) == 8 and sys.argv[1] == "_child" and sys.argv[4] == "--pipe-handles":
        child(sys.argv[2], Path(sys.argv[3]))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workload", choices=WORKLOADS)
    parser.add_argument("output", type=Path)
    parser.add_argument("--caps", type=int, nargs="+", required=True, metavar="MIB")
    parser.add_argument("--d3d-adapter-index", type=int, help="Request a DXGI adapter for an integrated trial.")
    parser.add_argument("--winrt-packages", type=Path, help="Path to staged PyWinRT packages for a synthesis trial.")
    parser.add_argument("--play-synthesis", action="store_true", help="Play the synthesized control on the default device.")
    parser.add_argument("--turn-dip-mib", type=int, help="Apply a lower job cap for two seconds at turn ingress.")
    options = parser.parse_args()
    if (not 1 <= len(options.caps) <= 8 or any(not 24 <= cap <= 2048 for cap in options.caps)
            or len(set(options.caps)) != len(options.caps)):
        parser.error("Pass 1–8 distinct Job Object caps from 24 to 2048 MiB.")
    adapter = options.d3d_adapter_index
    if adapter is not None and (options.workload != "integrated" or not 0 <= adapter < 16):
        parser.error("The integrated workload accepts DXGI adapter indices from 0 to 15.")
    if options.winrt_packages is not None and (options.workload not in ("desktop-speech", "synthesis", "speech-parity", "integrated")
                                              or not options.winrt_packages.is_dir()):
        parser.error("Supply an existing WinRT package directory with a speech workload.")
    if options.workload in ("desktop-speech", "speech-parity") and options.winrt_packages is None:
        parser.error("This workload requires the staged WinRT projection packages.")
    if options.play_synthesis and options.workload != "synthesis":
        parser.error("Use --play-synthesis with the synthesis workload.")
    if options.turn_dip_mib is not None and (options.workload not in ("desktop-speech", "integrated")
                                             or not 24 <= options.turn_dip_mib < min(options.caps)):
        parser.error("Use a cap of at least 24 MiB below all initial caps on a desktop-speech or integrated trial.")
    with options.output.open("x", encoding="utf-8") as output:
        for cap in options.caps:
            report = trial(options.workload, cap, d3d_adapter_index=1 if adapter is None else adapter,
                           winrt_packages=options.winrt_packages.resolve() if options.winrt_packages else None,
                           play_synthesis=options.play_synthesis, turn_dip_mib=options.turn_dip_mib)
            output.write(json.dumps(report) + "\n")
            output.flush()
            print(cap, report["status"], report.get("native_peak_job_commit_bytes"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
