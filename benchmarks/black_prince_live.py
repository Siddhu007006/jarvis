"""Run a bounded native Jarvis desktop session with synthetic presence cues."""

import argparse
from contextlib import ExitStack
import json
from math import ceil, degrees, dist
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from threading import Event as StopEvent, Thread
from time import perf_counter
from unittest.mock import patch

from benchmarks.avatar_runtime import gpu_snapshot
from benchmarks.dxgi_memory import DxgiMemory
from BlackPrince.ues.anatomy import IDENTITY_Q
from BlackPrince.ues.motor import angle
from BlackPrince.ues.publication import atomic_json
from core.avatar_asset import BREATH_EXPRESSION
from core.events import Event
from core.telemetry import ResourceTelemetry


def summary(values):
    ordered = sorted(values)
    return ({"count": len(ordered), "median": round(median(ordered), 2),
             "p95": round(ordered[ceil(.95 * len(ordered)) - 1], 2)} if ordered else None)


def cadence_by_pressure(samples):
    intervals = {}
    for (begin, before), (end, after) in zip(samples, samples[1:]):
        if before == after:
            intervals.setdefault(after, []).append((end - begin) * 1000.)
    return {pressure: summary(spacing) for pressure, spacing in intervals.items()}


def sampled_adapter(sample, selected):
    rows = sample["adapters"]
    return next((row for row in rows if row["index"] == selected and not row["software"]), None)


def dominant_graphics_adapter(before, active):
    def usage(row):
        return sum(row.get(segment, {}).get("usage_bytes", 0) for segment in ("local", "non_local"))

    baseline = {row["luid"]: usage(row) for row in before["adapters"]}
    changes = [(usage(row) - baseline.get(row["luid"], 0), row["luid"])
               for row in active["adapters"] if not row["software"]]
    if not changes:
        return None
    peak, luid = max(changes)
    return luid if peak > 0 and sum(value == peak for value, _ in changes) == 1 else None


def _morph_readback(view, entries):
    names = (BREATH_EXPRESSION, "aa", "blink")
    changes = {name: [] for name in names}
    for target, bindings in entries:
        selected = [name for name, _ in bindings if name in changes]
        if not selected:
            continue
        weight = target.property("weight")
        try:
            target.setProperty("weight", 0.)
            before = view.grabWindow()
            target.setProperty("weight", 1.)
            after = view.grabWindow()
            difference = sum(before.pixel(x, y) != after.pixel(x, y)
                             for y in range(0, before.height(), 2) for x in range(0, before.width(), 2))
            for name in selected:
                changes[name].append(difference)
        finally:
            target.setProperty("weight", weight)
    return changes


def run(destination, asset=None, seconds=12, adapter=None, compact_start=False, visual_review=False,
        stance_review=False, step_review=False, *, precise_timer=False):
    from PyQt6.QtCore import QObject, QTimer, Qt
    from PyQt6.QtWidgets import QApplication
    from main import main
    from ui import dynamic_island
    from ui.avatar import AvatarController, AvatarWindow
    from ui.desktop_mvp import DesktopChat

    destination.mkdir(parents=True, exist_ok=False)
    real_island = dynamic_island.DynamicIslandQt
    real_update = AvatarController._apply_ues_pose
    real_controller_init = AvatarController.__init__
    app = QApplication(["jarvis-native-presence-test"])
    telemetry = ResourceTelemetry(os.getpid())
    graphics_memory = DxgiMemory()
    started = perf_counter()
    report = {"schema": "mk37.black_prince_live/2", "status": "TIMEOUT",
              "inputs": "synthetic local presence and playback envelope", "rows": [], "resource_series": [],
              "steady_seconds_requested": seconds, "startup_samples": [], "startup_ms": {},
              "compact_start_requested": compact_start, "visual_sequence": [], "stance_sequence": [],
              "size_samples": [], "step_sequence": []}

    def make_controller(controller, *args, **kwargs):
        real_controller_init(controller, *args, **kwargs)
        if precise_timer:
            controller._frames.setTimerType(Qt.TimerType.PreciseTimer)
        report["frame_timer_type"] = controller._frames.timerType().name
    islands, swaps, updates = [], [], []
    timings = {}
    render_times = {}
    writes = {"possible_rotations": 0, "written_rotations": 0, "possible_morph_weights": 0, "written_morph_weights": 0}
    stage = {}
    gpu_before = gpu_snapshot()
    report["before"] = telemetry.sample()
    report["dxgi_before"] = graphics_memory.sample()
    selected = sampled_adapter(report["dxgi_before"], adapter) if adapter is not None else None
    report["requested_adapter"] = selected if selected else adapter
    if adapter is not None and selected is None:
        report.update(status="ADAPTER_UNAVAILABLE", diagnostic="DXGI did not enumerate the requested hardware adapter.")
        telemetry.close()
        graphics_memory.close()
        atomic_json(destination / "runtime.json", report)
        print(report["diagnostic"])
        return 2

    def instrument(fn, name, *, startup=False):
        def timed(*args, **kwargs):
            start = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                end = perf_counter()
                if startup:
                    report["startup_ms"][name] = {"begin": round((start - started) * 1000., 2),
                                                  "duration": round((end - start) * 1000., 2)}
                else:
                    timings.setdefault(name, []).append((end - start) * 1000.)
        return timed

    cold_done = StopEvent()

    def sample_startup():
        collector = ResourceTelemetry(os.getpid())
        try:
            for _ in range(100):
                report["startup_samples"].append(collector.sample())
                if cold_done.wait(.1):
                    break
        except Exception as error:
            report["startup_sample_error"] = type(error).__name__
        finally:
            collector.close()

    cold_sampler = Thread(target=sample_startup, name="jarvis-render-startup-probe", daemon=True)

    real_view = AvatarWindow.__init__

    def make_view(view, controller):
        real_view(view, controller)
        configuration = view.graphicsConfiguration()
        configuration.setTimestamps(True)
        view.setGraphicsConfiguration(configuration)

        def frame_swapped():
            pressure = controller._quality_pressure.value
            swaps.append((perf_counter(), pressure))
            stats = stage.get("stats")
            if stats is not None:
                by_pressure = render_times.setdefault(pressure, {})
                for field in ("renderTime", "syncTime", "lastCompletedGpuTime"):
                    value = stats.property(field).toNumber()
                    if 0. < value < float("inf"):
                        by_pressure.setdefault(field, []).append(value)

        view.frameSwapped.connect(frame_swapped)

    real_bind_presence = AvatarController._bind_presence

    def bind_presence(controller, named):
        real_bind_presence(controller, named)
        # Hook only after production creates the motor. An inadmissible cold
        # start must never initialize NumPy for the benefit of the benchmark.
        presence_type = type(controller._presence)
        hair_type = type(controller._presence.motor.hair)
        substitutes.enter_context(patch.object(presence_type, "update",
                                                instrument(presence_type.update, "motor_and_presence")))
        substitutes.enter_context(patch.object(hair_type, "frame", instrument(hair_type.frame, "hair_frame")))

    real_show_view = AvatarController._show_view

    def show_view(controller):
        status = controller.status()
        report["admission"] = {"physical_mib": status.available_mib, "commit_headroom_mib": status.commit_headroom_mib,
                               "pressure": status.pressure, "load_attempts": status.load_attempts}
        report["openblas_num_threads_requested"] = os.environ.get("OPENBLAS_NUM_THREADS")
        report["compact_start_active"] = controller._compact_start
        report["startup_lease_during_show"] = bool(controller._startup_lease and controller._startup_lease.active)
        instrument(real_show_view, "show_view", startup=True)(controller)

    def timed_update(avatar, root):
        rotations = avatar._last_rotations.copy()
        weights = avatar._last_weights.copy()
        start = perf_counter()
        dirty = real_update(avatar, root)
        end = perf_counter()
        updates.append((end, (end - start) * 1000., avatar._quality_pressure.value))
        writes["possible_rotations"] += len(avatar._pose_bindings)
        writes["possible_morph_weights"] += len(avatar._morphs)
        writes["written_rotations"] += sum(value is not rotations.get(node) for node, value in avatar._last_rotations.items())
        writes["written_morph_weights"] += sum(value != weights.get(node) for node, value in avatar._last_weights.items())
        return dirty

    def stop(status):
        report["status"] = status
        timer.stop()
        if islands:
            islands[0].destroy()
        else:
            app.exit(88)

    def view_dimensions(view):
        viewport = view.rootObject().findChild(QObject, "avatarViewport")
        size = viewport.property("effectiveTextureSize")
        return {"logical": [view.width(), view.height()], "dpr": view.devicePixelRatio(),
                "internal_pixels": [size.width(), size.height()],
                "supersampling": view.rootObject().property("supersample")}

    def review_stance(avatar, panel):
        view = avatar.view
        cases = (("turn your body 10 degrees left", "turn"), ("shift your weight right", "shift"),
                 ("lean forward", "lean"), ("stand centered", "center"))
        landmarks = {name: avatar._rig[name][0] for name in ("hips", "leftFoot", "rightFoot")}

        def xyz(node):
            value = node.property("scenePosition")
            return value.x(), value.y(), value.z()

        if "stance_origin" not in stage:
            avatar.set_camera_angle("Front")
            stage["stance_origin"] = {name: xyz(node) for name, node in landmarks.items()}
            stage["stance_i"] = 0
            stage["stance_wait"] = None
            view.grabWindow().save(str(destination / "stance-00-front.png"))
        index = stage["stance_i"]
        if index < len(cases):
            message, label = cases[index]
            if stage["stance_wait"] is None:
                if not panel._submit(message):
                    raise RuntimeError("Jarvis could not submit the local standing request.")
                stage["stance_wait"] = perf_counter()
                stage["stance_motion_seen"] = False
                stage["stance_peak_foot"] = 0.
                return False
            elapsed = perf_counter() - stage["stance_wait"]
            status = avatar.status().movement
            if elapsed > 10. or "could not" in status:
                raise RuntimeError(f"Standing request did not reach its target: {label} ({status}).")
            if "queued" in status or "in progress" in status:
                stage["stance_motion_seen"] = True
            drift = max(dist(xyz(landmarks[name]), stage["stance_origin"][name]) for name in ("leftFoot", "rightFoot"))
            actor_scale = view.rootObject().property("actorScale")
            stage["stance_peak_foot"] = max(stage["stance_peak_foot"], drift / actor_scale * 1000.)
            if stage["stance_motion_seen"] and "reached" in status and not panel.cancel.isEnabled():
                goal = avatar._presence.stance
                canonical = avatar._presence.motor.state.pose.transforms
                rendered = {name: xyz(node) for name, node in landmarks.items()}
                hips, rest = avatar._rig["hips"]
                rotation = rest.inverted() * hips.property("rotation")
                crop = view.grabWindow()
                filename = f"stance-{index + 1:02d}-{label}.png"
                if not crop.save(str(destination / filename)):
                    raise RuntimeError("Could not save the standing movement frame.")
                report["stance_sequence"].append({"case": label, "status": status, "goal": goal.to_wire(),
                    "camera_yaw": view.rootObject().property("cameraYaw"), "elapsed_s": round(elapsed, 3),
                    "rendered_hips": rendered["hips"], "rendered_hip_rotation_deg": degrees(angle(
                        (rotation.x(), rotation.y(), rotation.z(), rotation.scalar()), IDENTITY_Q)),
                    "peak_rendered_foot_drift_mm": round(stage["stance_peak_foot"], 4),
                    "canonical_feet_held": all(canonical[f"joint.{side}_foot"] == avatar._presence.anatomy.bind[f"joint.{side}_foot"]
                                               for side in ("left", "right")), "image": filename})
                stage["stance_wait"] = None
                stage["stance_i"] += 1
            return False
        sizes = ("Small", "Medium", "Large")
        index = len(report["size_samples"])
        if index == len(sizes):
            return True
        size = sizes[index]
        if avatar._size != size:
            avatar.set_size(size)
            return False
        frame = view.grabWindow()
        name = f"size-{size.lower()}.png"
        frame.save(str(destination / name))
        report["size_samples"].append({"size": size, **view_dimensions(view), "image": name,
                                      "display_pixels": [frame.width(), frame.height()]})
        return False

    def review_steps(avatar, panel):
        cases = ("Take a step forward 6 cm", "Take a step backward 6 cm")
        index = len(report["step_sequence"])
        if index == len(cases):
            return True
        view = avatar.view
        feet = {side: avatar._rig[f"{side}Foot"][0] for side in ("left", "right")}
        scale = view.rootObject().property("actorScale")

        def measured():
            return {side: [(value := node.property("scenePosition")).x() / scale,
                           value.y() / scale, value.z() / scale] for side, node in feet.items()}

        if "step_run" not in stage:
            avatar.set_camera_angle("Right three-quarter")
            path = destination / f"step-{index}-start.png"
            if not view.grabWindow().save(str(path)) or not panel._submit(cases[index]):
                raise RuntimeError("Could not begin the integrated foot placement review.")
            stage["step_run"] = {"origin": measured(), "started": perf_counter(), "samples": [], "lifts": {}}
            return False
        run = stage["step_run"]
        status = avatar.status().movement
        elapsed = perf_counter() - run["started"]
        if elapsed > 17. or "could not" in status or "halted" in status:
            raise RuntimeError(f"Foot placement review failed ({status}).")
        current = measured()
        delta = {side: [round((a - b) * 1000., 3) for a, b in zip(current[side], run["origin"][side], strict=True)]
                 for side in feet}
        run["samples"].append({"ms": round(elapsed * 1000.), "status": status, "ankle_delta_mm": delta})
        for side, vector in delta.items():
            if side not in run["lifts"] and vector[1] > 10.:
                image = f"step-{index}-{side}-lift.png"
                if not view.grabWindow().save(str(destination / image)):
                    raise RuntimeError("Could not capture the raised foot.")
                run["lifts"][side] = image
        if "Foot placement reached" in status and run["lifts"] and not panel.cancel.isEnabled():
            if "settled" not in run:
                run["settled"] = elapsed
                return False
            if elapsed - run["settled"] < .26:
                return False
            if not view.grabWindow().save(str(destination / f"step-{index}-landed.png")):
                raise RuntimeError("Could not capture the landed feet.")
            del run["started"]
            report["step_sequence"].append({**run, "input": cases[index], "result": status, "last_delta_mm": delta,
                                            "camera_yaw": view.rootObject().property("cameraYaw")})
            del stage["step_run"]
        return False

    def probe():
        try:
            if not islands:
                return
            island = islands[0]
            avatar = getattr(island, "_avatar_controller", None)
            if avatar is None:
                return
            view = avatar.view
            panel = island.findChild(DesktopChat)
            if view is None:
                status = avatar.status()
                if status.phase in {"deferred", "suspended", "unavailable"}:
                    report.update(diagnostic=status.describe(), admission={
                        "physical_mib": status.available_mib, "commit_headroom_mib": status.commit_headroom_mib,
                        "pressure": status.pressure, "load_attempts": status.load_attempts,
                    })
                    stop("DEFERRED" if status.phase != "unavailable" else "VIEW_UNAVAILABLE")
                return
            if stage.get("local_submitted"):
                if not panel.cancel.isEnabled():
                    reply = panel.transcript.toPlainText()
                    report["local_battery_reply"] = any(
                        line.startswith(("Jarvis: Battery:", "Jarvis: No battery detected"))
                        for line in reply.splitlines()
                    )
                    if ((not stance_review or review_stance(avatar, panel))
                            and (not step_review or review_steps(avatar, panel))):
                        stop("RENDERED")
                return
            now = perf_counter()
            if avatar._presence is None:
                return
            if "bound" not in stage:
                cold_done.set()
                stage["bound"] = now
                viewport = view.rootObject().findChild(QObject, "avatarViewport")
                render_stats = view.engine().newQObject(viewport).property("renderStats")
                stage["stats"] = render_stats if render_stats.isObject() else None
                loader = view.rootObject().findChild(QObject, "avatarRigLoader")
                materials = [obj for obj in loader.findChildren(QObject) if obj.metaObject().className() == "QQuick3DPrincipledMaterial"]
                report.update(bound_ms=round((now - started) * 1000, 2),
                              asset=avatar._path.name, platform=app.platformName(),
                              graphics=view.rendererInterface().graphicsApi().name,
                              rig_bindings=len(avatar._rig), live_pose_bindings=len(avatar._pose_bindings),
                              embodiment_mode=avatar.status().mode, asset_variant=avatar.status().asset_variant,
                              render_scale=view.rootObject().property("effectiveRenderScale"),
                              lit_materials=view.rootObject().property("litMaterialCount"), dpr=view.devicePixelRatio(),
                              render_dimensions=view_dimensions(view),
                              target_size=[viewport.property("explicitTextureWidth"), viewport.property("explicitTextureHeight")],
                              material_lighting={mat.objectName(): view.engine().newQObject(mat).property("lighting").toInt()
                                                 for mat in materials})
            elapsed = now - stage["bound"]
            cue = ("IDLE" if elapsed < 4.5 else "LISTENING" if elapsed < 6.5 else
                   "PROCESSING" if elapsed < 8.5 else "SPEAKING" if elapsed < 10.5 else "IDLE")
            if cue != stage.get("cue"):
                panel._conversation._state.set_state(cue)
                stage["cue"] = cue
            if cue == "SPEAKING":
                avatar._bus.emit(Event.SPEECH_OUTPUT_LEVEL, .82)
            def degrees_moved(binding):
                node, rest, _ = binding
                q = rest.inverted() * node.property("rotation")
                return degrees(angle((q.x(), q.y(), q.z(), q.scalar()), IDENTITY_Q))
            motion = {p.segment: degrees_moved((node, rest, p)) for node, rest, p in avatar._pose_bindings}
            weights = {}
            for target, binds in avatar._morphs:
                for name, _ in binds:
                    weights[name] = max(weights.get(name, 0.), target.property("weight"))
            report["rows"].append({"seconds": round(elapsed, 3), "cue": cue,
                                   "revision": avatar._presence.motor.state.revision,
                                   "pressure": avatar._quality_pressure.value,
                                   "weights": {k: weights.get(k) for k in ("uesBreath", "aa", "blink")},
                                   "degrees": {k: motion[k] for k in ("joint.head", "joint.neck",
                                                                      "joint.left_upper_arm", "joint.left_eye")},
                                   "peak_hair_deg": max(v for k, v in motion.items() if k.startswith("helper.hair"))})
            if elapsed >= stage.get("next_sample", 0.):
                stage["next_sample"] = elapsed + 5.
                report["resource_series"].append({
                    "seconds": round(elapsed, 3), "pressure": avatar._quality_pressure.value,
                    "render_scale": view.rootObject().property("effectiveRenderScale"),
                    "multisample": view.rootObject().property("multisample"),
                    "timer_interval_ms": avatar._frames.interval(), "resources": telemetry.sample(),
                    "dxgi": graphics_memory.sample(),
                })
            if elapsed >= 4.35 and "rest_frame" not in stage:
                stage["rest_frame"] = view.grabWindow().save(str(destination / "rest.png"))
                if stance_review:
                    scene = view.rootObject()
                    scene.setProperty("colorManaged", False)
                    try:
                        view.grabWindow().save(str(destination / "rest-linear-output.png"))
                    finally:
                        scene.setProperty("colorManaged", True)
                report["during"] = telemetry.sample()
            if elapsed >= 9.55 and "speech_frame" not in stage:
                stage["speech_frame"] = view.grabWindow().save(str(destination / "speaking.png"))
            if visual_review:
                shots = ((1.5, "settling"), (3.9, "rest"), (5.6, "listening"), (7.9, "thinking"),
                         (9.7, "speaking"), (10.95, "left-view"), (11.55, "right-view"))
                index = len(report["visual_sequence"])
                if index < len(shots) and elapsed >= shots[index][0]:
                    _, name = shots[index]
                    if name.endswith("-view"):
                        avatar.set_camera_angle(name.split("-")[0].title() + " three-quarter")
                    frame = view.grabWindow()
                    filename = f"review-{index + 1:02d}-{name}.png"
                    path = destination / filename
                    if not frame.save(str(path)):
                        raise RuntimeError(f"Could not capture {filename}")
                    report["visual_sequence"].append({"path": filename, "elapsed_s": round(elapsed, 3),
                        "cue": cue, "mode": avatar.status().mode, "pressure": avatar._quality_pressure.value,
                        "camera_yaw": view.rootObject().property("cameraYaw"),
                        "dimensions": [frame.width(), frame.height()]})
            if elapsed >= seconds - .15:
                report["active"] = telemetry.sample()
                report["morph_readback_changed_pixels"] = _morph_readback(view, avatar._morphs)
                report["gpu_active_adapter"] = gpu_snapshot()
                report["dxgi_active"] = graphics_memory.sample()
                panel.open_chat()
                panel.speak.setChecked(False)
                # Resolve the engine patch only for its local battery request.
                # Resolving it at launch imports numerical libraries early.
                substitutes.enter_context(patch("core.engine._get_flogger", return_value=None))
                stage["local_submitted"] = panel._submit("Battery status")
                if not stage["local_submitted"]:
                    stop("PROBE_ERROR")
        except Exception as error:
            report["diagnostic"] = f"{type(error).__name__}: {error}"
            stop("PROBE_ERROR")

    def window():
        island = real_island()
        islands.append(island)
        return island

    with TemporaryDirectory(prefix="mk37-native-presence-") as scratch, ExitStack() as substitutes:
        folder = Path(scratch)
        argv = ["main.py", "--desktop-mvp", "--avatar"]
        if compact_start:
            argv.append("--avatar-lightweight")
        if asset is not None:
            argv.extend(("--avatar-file", str(asset)))
        substitutes.enter_context(patch("sys.argv", argv))
        substitutes.enter_context(patch("system.single_instance.ensure_single_instance", return_value=True))
        substitutes.enter_context(patch("ui.dynamic_island.DynamicIslandQt", side_effect=window))
        substitutes.enter_context(patch("ui.dynamic_island.POSITION_PATH", folder / "island.json"))
        substitutes.enter_context(patch("ui.desktop_mvp.default_task_store_path", return_value=folder / "tasks.sqlite3"))
        substitutes.enter_context(patch.object(AvatarController, "_apply_ues_pose", timed_update))
        substitutes.enter_context(patch.object(AvatarController, "__init__", make_controller))
        substitutes.enter_context(patch.object(AvatarWindow, "__init__", make_view))
        substitutes.enter_context(patch.object(AvatarController, "_show_view", show_view))
        substitutes.enter_context(patch.object(AvatarController, "_bind_rig",
                                                instrument(AvatarController._bind_rig, "bind_rig", startup=True)))
        substitutes.enter_context(patch.object(AvatarController, "_bind_presence", bind_presence))
        if visual_review:
            def review_attention(_controller):
                return {"LISTENING": (.85, .18), "PROCESSING": (-.90, .12),
                        "SPEAKING": (.45, .12)}.get(stage.get("cue"), (0., 0.))

            substitutes.enter_context(patch.object(AvatarController, "_pointer_attention", review_attention))
        if adapter is not None:
            substitutes.enter_context(patch.dict(os.environ, {"QT_D3D_ADAPTER_INDEX": str(adapter),
                                                                "QSG_RHI_BACKEND": "d3d11"}))
        timer = QTimer(interval=80)
        timer.timeout.connect(probe)
        timer.start()
        watchdog = QTimer(interval=(seconds + 15 + 33 * stance_review + 34 * step_review) * 1000, singleShot=True)
        watchdog.timeout.connect(lambda: stop("TIMEOUT"))
        watchdog.start()
        try:
            started = perf_counter()
            cold_sampler.start()
            report["qt_exit"] = main()
        finally:
            cold_done.set()
            cold_sampler.join(2.)
            report["startup_sampler_stopped"] = not cold_sampler.is_alive()
            stage.pop("stats", None)
            timer.stop()
            watchdog.stop()
            report["after"] = telemetry.sample()
            telemetry.close()
            report["dxgi_after"] = graphics_memory.sample()
            graphics_memory.close()
    if islands:
        avatar = islands[0]._avatar_controller
        report["released"] = avatar.view is None and avatar._presence is None and not avatar._frames.isActive()
        report["runtime_stopped"] = islands[0]._runtime_shutdown_snapshot["shutdown_complete"]
        if compact_start:
            report["startup_lease_released"] = avatar._manager.active_lease_count == 0
    bound = stage.get("bound", float("inf"))
    steady_tiers = [(t, pressure) for t, pressure in swaps if bound + 2. <= t <= bound + seconds - .2]
    callback_tiers = [(t, pressure) for t, _, pressure in updates if bound + 2. <= t <= bound + seconds - .2]
    steady = [t for t, _ in steady_tiers]
    callbacks = [t for t, _ in callback_tiers]
    report["frame_interval_ms"] = summary([(b - a) * 1000. for a, b in zip(steady, steady[1:])])
    report["frame_interval_by_pressure_ms"] = cadence_by_pressure(steady_tiers)
    report["first_observed_swap_ms"] = round((swaps[0][0] - started) * 1000., 2) if swaps else None
    report["update_ms"] = summary([ms for _, ms, _ in updates])
    report["pose_callback_interval_ms"] = summary([(b - a) * 1000. for a, b in zip(callbacks, callbacks[1:])])
    report["pose_callback_by_pressure_ms"] = cadence_by_pressure(callback_tiers)
    report["pose_components_ms"] = {name: summary(values) for name, values in timings.items()}
    report["render_stats_by_pressure_ms"] = {
        pressure: {name: summary(values) for name, values in fields.items()} for pressure, fields in render_times.items()
    }
    report["pose_property_writes"] = writes
    report["gpu_adapter_before_after"] = [gpu_before, gpu_snapshot()]
    report["render_images"] = {key: stage.get(key, False) for key in ("rest_frame", "speech_frame")}
    if report["status"] == "RENDERED":
        by_cue = report["rows"]
        pixels = report["morph_readback_changed_pixels"]
        checks = {
            "lowered_arm": by_cue[-1]["degrees"]["joint.left_upper_arm"] > 50.,
            "mouth_during_speech": max(row["weights"]["aa"] for row in by_cue if row["cue"] == "SPEAKING") > .3,
            "mouth_after_speech": by_cue[-1]["weights"]["aa"] < .02,
            "breathing_changes_skin_and_clothing": len(pixels[BREATH_EXPRESSION]) == 2 and all(pixels[BREATH_EXPRESSION]),
            "visible_blink_and_mouth": all(any(pixels[name]) for name in ("blink", "aa")),
            "chat_works_during_embodiment": report.get("local_battery_reply", False),
            "images_saved": all(report["render_images"].values()),
        }
        report["checks"] = checks
        if visual_review:
            checks["visual_sequence_captured"] = len(report["visual_sequence"]) == 7
            checks["opaque_character_surfaces_lit"] = report.get("lit_materials", 0) == 3
        if stance_review:
            standing = report["stance_sequence"]
            checks["standing_compound_motion_with_fixed_camera"] = (
                len(standing) == 4 and standing[0]["rendered_hip_rotation_deg"] >= 8.
                and all(row["canonical_feet_held"] and row["camera_yaw"] == 0 for row in standing)
            )
            checks["standing_foot_transport"] = len(standing) == 4 and max(
                row["peak_rendered_foot_drift_mm"] for row in standing
            ) <= 2.
            checks["size_samples"] = len(report["size_samples"]) == 3
        if step_review:
            steps = report["step_sequence"]
            checks["foot_placement_seen_in_fixed_angle"] = len(steps) == 2 and all(
                row["camera_yaw"] == 32. and len(row["lifts"]) == 2 for row in steps
            )
            checks["both_rendered_feet_land_at_requested_depth"] = len(steps) == 2 and all(
                abs(vector[2] - depth) < 2. and abs(vector[1]) < 2.
                for row, depth in zip(steps, (60., -60.), strict=True) for vector in row["last_delta_mm"].values()
            )
        if selected:
            active_luid = dominant_graphics_adapter(report["dxgi_before"], report["dxgi_active"])
            checks["requested_hardware_has_dominant_live_allocations"] = (
                report["graphics"] == "Direct3D11Rhi" and active_luid == selected["luid"]
            )
        if compact_start:
            checks["compact_start_lease"] = all(report.get(key) for key in (
                "compact_start_active", "startup_lease_during_show", "startup_lease_released",
            ))
        if not all(checks.values()) or not report["startup_sampler_stopped"]:
            report["status"] = "PARTIAL"
    atomic_json(destination / "runtime.json", report)
    print(json.dumps({key: report.get(key) for key in
                      ("status", "diagnostic", "graphics", "released", "runtime_stopped",
                       "bound_ms", "frame_interval_ms", "update_ms")}))
    return int(report["status"] != "RENDERED" or not report.get("released") or not report.get("runtime_stopped"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--asset", type=Path)
    parser.add_argument("--adapter", choices=range(16), type=int, metavar="DXGI_INDEX")
    parser.add_argument("--compact-start", action="store_true")
    parser.add_argument("--visual-review", action="store_true")
    parser.add_argument("--stance-review", action="store_true")
    parser.add_argument("--step-review", action="store_true")
    parser.add_argument("--precise-timer", action="store_true", help="Compare a precise frame timer at unchanged settings.")
    parser.add_argument("--seconds", type=int, default=12, choices=range(12, 91), metavar="12..90")
    args = parser.parse_args()
    os.environ.pop("QT_QPA_PLATFORM", None)
    os.environ.setdefault("QSG_RENDER_LOOP", "basic")
    raise SystemExit(run(args.destination, args.asset, args.seconds, args.adapter, args.compact_start, args.visual_review,
                         args.stance_review, args.step_review, precise_timer=args.precise_timer))
