"""Measure persistent FK and shadow it against actual UES desktop motor updates."""
import argparse
import json
from math import sin, cos, sqrt
from pathlib import Path
from statistics import median
from time import perf_counter, process_time

import psutil
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.runtime.presence import DesktopPresence
from benchmarks.native_fk.persistent import PersistentFK


def run(dll, frames=48):
    process = psutil.Process()
    before = process.memory_info()
    anatomy = load_anatomy()
    selected = sorted(anatomy.preview)
    rotations = []
    for i in range(frames):
        angle = .08*sin(i*.1)
        rotations.append({key: (sin(angle/2), 0., 0., cos(angle/2)) for key in selected[i % 3::3]})
    python_ms, native_ms = [], []
    max_error = 0.
    cpu = process_time()
    with PersistentFK(anatomy, dll) as native:
        loaded = process.memory_info()
        for batch in rotations:
            start = perf_counter(); expected = anatomy.fk(batch); python_ms.append(1000*(perf_counter()-start))
            start = perf_counter(); result = native.forward(batch); native_ms.append(1000*(perf_counter()-start))
            for key in expected:
                e, a = expected[key], result[key]
                max_error = max(max_error, *(abs(x-y) for x, y in zip(
                    e.position_m + e.orientation_xyzw, a.position_m + a.orientation_xyzw)))
        controller = DesktopPresence()
        controller.settle_initial_pose()
        motor_ms, shadow_ms, mismatch = [], [], 0.
        peak_private, peak_working = loaded.private, loaded.rss
        for i in range(frames):
            start = perf_counter()
            controller.update(.05, ("IDLE", "LISTENING", "SPEAKING")[i % 3], (.2, -.1), .35,
                              hair_enabled=True)
            motor_ms.append(1000*(perf_counter()-start))
            state = controller.motor.state
            batch = {name: state.joints[name].orientation_xyzw for name in selected if name in state.joints}
            start = perf_counter(); shadow = native.forward(batch); shadow_ms.append(1000*(perf_counter()-start))
            for key in shadow:
                if key in state.pose.transforms:
                    a, b = shadow[key].position_m, state.pose.transforms[key].position_m
                    mismatch = max(mismatch, sqrt(sum((x-y)**2 for x, y in zip(a, b))))
            memory = process.memory_info()
            peak_private = max(peak_private, memory.private)
            peak_working = max(peak_working, memory.rss)
    return {"frames": frames, "canonical_max_component_error": max_error,
            "canonical_python_median_ms": median(python_ms), "canonical_persistent_median_ms": median(native_ms),
            "actual_motor_median_ms": median(motor_ms), "shadow_fk_median_ms": median(shadow_ms),
            "shadow_max_position_difference_m": mismatch,
            "memory_before_private": before.private, "memory_after_native_state_private": loaded.private,
            "sampled_peak_private_including_full_python_motor": peak_private,
            "sampled_peak_working_set_including_full_python_motor": peak_working,
            "process_cpu_seconds": process_time()-cpu,
            "scope": "The shadow uses canonical FK, not UES's anatomical charts; it is not an equivalent motor or renderer."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dll", type=Path)
    parser.add_argument("--frames", type=int, default=48, choices=range(1, 501))
    args = parser.parse_args()
    print(json.dumps(run(args.dll, args.frames), indent=2))
