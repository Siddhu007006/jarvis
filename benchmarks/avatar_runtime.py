"""Measure the existing Qt companion in a bounded, resource-admitted Windows run."""
import argparse
from collections import deque
import json
from math import ceil
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter


def gpu_snapshot():
    """NVIDIA adapter-wide reading. It includes every process on the workstation."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        memory, utilization = result.stdout.splitlines()[0].split(",")
        return {"adapter_vram_mib": int(memory), "adapter_gpu_percent": int(utilization)}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def probe_motion(controller, surface, neutral):
    """Exercise two real Qt bindings and check the affected render target."""
    from PyQt6.QtGui import QQuaternion

    def changed(first, second):
        if first.size() != second.size() or first.isNull():
            raise ValueError("Mismatched frame readbacks.")
        return sum(first.pixel(x, y) != second.pixel(x, y)
                   for y in range(0, first.height(), 2) for x in range(0, first.width(), 2))

    probe = {}
    arm = controller._rig.get("leftLowerArm")
    if arm and isinstance(arm[1], QQuaternion):
        node, rest = arm
        try:
            controller._rotate("leftLowerArm", 0, 0, 24)
            probe["arm_binding_changed"] = node.property("rotation") != rest
            probe["arm_changed_pixels"] = changed(neutral, surface.grabWindow())
        finally:
            node.setProperty("rotation", rest)
    targets = [(target, target.property("weight"), sum(f for name, f in binds if name == "aa"))
               for target, binds in controller._morphs if any(name == "aa" for name, _ in binds)]
    if targets:
        try:
            for node, _, weight in targets:
                node.setProperty("weight", weight)
            probe["mouth_weights_changed"] = sum(node.property("weight") != rest for node, rest, _ in targets)
            probe["mouth_changed_pixels"] = changed(neutral, surface.grabWindow())
        finally:
            for node, rest, _ in targets:
                node.setProperty("weight", rest)
    probe["restored_changed_pixels"] = changed(neutral, surface.grabWindow())
    return probe


def run(asset, static, seconds, motion_probe=False):
    import psutil
    from PyQt6.QtCore import QObject, QTimer
    from PyQt6.QtWidgets import QApplication

    from core.avatar_asset import load_avatar_asset
    from core.events import EventBus
    from core.resource_manager import get_resource_manager
    from ui.avatar import AvatarController

    app = QApplication(["mk37-avatar-benchmark"])
    manager = get_resource_manager()
    proc = psutil.Process()
    parent = QObject()
    report = {
        "schema": "mk37.avatar_runtime_benchmark/1", "mode": "static" if static else "animated",
        "platform": app.platformName(), "messages": [],
    }
    frames = deque(maxlen=16_384)
    frame_count = 0
    first_frame = None
    with TemporaryDirectory(prefix="mk37-avatar-measure-") as temp:
        def resource():
            memory = proc.memory_info()
            time = proc.cpu_times()
            return {"working_set_mib": round(memory.rss / 2**20, 2),
                    "private_mib": round(getattr(memory, "private", memory.vms) / 2**20, 2),
                    "cpu_s": time.user + time.system, "wall_s": perf_counter(),
                    "available_system_mib": round(psutil.virtual_memory().available / 2**20, 2),
                    "pressure": manager.sample().pressure.value}

        controller = AvatarController(
            parent, EventBus(), Path(temp) / "avatar.ini", asset, manager=manager, static_pose=static,
            asset_loader=load_avatar_asset,
            report=report["messages"].append, open_chat=lambda: None, talk=lambda: None, cancel=lambda: None,
        )
        report["gpu_before"] = gpu_snapshot()
        report["before"] = resource()
        started = perf_counter()
        controller.set_visible(True)
        surface = controller.view
        if surface is None:
            controller.close()
            report["status"] = "UNAVAILABLE"
            return report, 3
        def record_frame():
            nonlocal frame_count, first_frame
            timestamp = perf_counter()
            if first_frame is None:
                first_frame = timestamp
            frame_count += 1
            frames.append(timestamp)

        surface.frameSwapped.connect(record_frame)
        report["show_return_ms"] = round((perf_counter() - started) * 1000, 2)

        def warm_snapshot():
            report["warm_start"] = resource()

        def steady():
            report["during"] = resource()
            if "warm_start" in report:
                first, last = report["warm_start"], report["during"]
                elapsed = last["wall_s"] - first["wall_s"]
                if elapsed > 0:
                    report["warm_process_cpu_percent"] = round((last["cpu_s"] - first["cpu_s"]) / elapsed * 100, 2)
            recorded = tuple(frames)
            if controller.view is surface and controller._rig:
                report["driver"] = surface.rendererInterface().graphicsApi().name
                report["rig_bindings"] = len(controller._rig)
                report["morph_bindings"] = len(controller._morphs)
                report["frame_timer_active"] = controller._frames.isActive()
                frame = surface.grabWindow()
                report["frame_dimensions"] = [frame.width(), frame.height()]
                report["sampled_visible_pixels"] = sum(
                    frame.pixelColor(x, y).alpha() != 0
                    for y in range(0, frame.height(), 8) for x in range(0, frame.width(), 8)
                )
                if motion_probe:
                    try:
                        report["motion_probe"] = probe_motion(controller, surface, frame)
                    except (RuntimeError, ValueError) as error:
                        report["motion_probe_error"] = type(error).__name__
            report["frames"] = frame_count
            report["frames_retained"] = len(recorded)
            if first_frame is not None:
                report["first_swap_ms"] = round((first_frame - started) * 1000, 2)
            # Exclude cold initialization and the final readback from steady timing.
            warm = [f for f in recorded if f >= started + min(2.0, seconds / 2)]
            if not static and len(warm) > 1:
                spans = sorted((b - a) * 1000 for a, b in zip(warm, warm[1:]))
                report["steady_frame_interval_ms"] = {
                    "samples": len(spans), "median": round(median(spans), 2),
                    "p95": round(spans[ceil(.95 * len(spans)) - 1], 2),
                }
            report["gpu_during"] = gpu_snapshot()
            controller.close()
            report["released"] = controller.view is None and not controller._frames.isActive()
            QTimer.singleShot(1400, finish)

        def finish():
            report["after"] = resource()
            report["gpu_after"] = gpu_snapshot()
            motion = report.get("motion_probe", {})
            motion_ok = (motion.get("arm_binding_changed") and motion.get("arm_changed_pixels", 0) > 0
                         and motion.get("mouth_weights_changed", 0) > 0 and motion.get("mouth_changed_pixels", 0) > 0
                         and motion.get("restored_changed_pixels") == 0)
            usable = (report.get("sampled_visible_pixels", 0) > 0 and report["released"]
                      and (not motion_probe or motion_ok))
            report["status"] = "RENDERED" if usable else "INCOMPLETE"
            app.exit(0 if usable else 2)

        QTimer.singleShot(round(min(4.0, seconds / 2) * 1000), warm_snapshot)
        QTimer.singleShot(round(seconds * 1000), steady)
        code = app.exec()
        return report, code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asset", type=Path)
    parser.add_argument("--static", action="store_true")
    parser.add_argument("--motion-probe", action="store_true", help="Check bone and mouth binding on a static render.")
    parser.add_argument("--seconds", type=int, default=10, choices=range(5, 61), metavar="5..60")
    args = parser.parse_args()
    if args.motion_probe and not args.static:
        parser.error("--motion-probe requires --static")
    os.environ.setdefault("QSG_RENDER_LOOP", "basic")
    result, code = run(args.asset, args.static, args.seconds, args.motion_probe)
    print(json.dumps(result, indent=2), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
