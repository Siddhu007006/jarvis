"""Reconstruct solved UES physical poses through native FK without publishing them."""
import argparse
import ctypes
import json
from math import dist
from pathlib import Path
from statistics import median
from time import perf_counter

import psutil
from BlackPrince.runtime.presence import DesktopPresence
from BlackPrince.ues.anatomy import inverse, load_anatomy, multiply, rotate, sub
from benchmarks.native_fk.persistent import PersistentFK


def run(dll, frames=30):
    anatomy = load_anatomy()
    controller = DesktopPresence()
    controller.settle_initial_pose()
    names = tuple(anatomy.segments)
    indices = {name: index for index, name in enumerate(names)}
    parents = (ctypes.c_int * len(names))(*(-1 if anatomy.segments[name].parent is None else
                                              indices[anatomy.segments[name].parent] for name in names))
    local = (ctypes.c_double * (7*len(names)))()
    output = (ctypes.c_double * (7*len(names)))()
    motor_times, transport_times = [], []
    position_error, quaternion_error, naive_error = 0., 0., 0.
    worst_name = None
    proc = psutil.Process()
    peak_private = peak_rss = 0
    with PersistentFK(anatomy, dll) as native:
        fn = native.library.ues_fk
        for i in range(frames):
            started = perf_counter()
            controller.update(.05, ("IDLE", "LISTENING", "SPEAKING")[i % 3], (.2, -.1), .35,
                              hair_enabled=True)
            motor_times.append(1000*(perf_counter()-started))
            state = controller.motor.state
            physical = state.pose.transforms
            direct = anatomy.fk({name: state.joints[name].orientation_xyzw
                                 for name in anatomy.preview if name in state.joints})
            started = perf_counter()
            for index, name in enumerate(names):
                item = physical[name]
                parent = anatomy.segments[name].parent
                if parent is None:
                    position, rotation = item.position_m, item.orientation_xyzw
                else:
                    p = physical[parent]
                    undo = inverse(p.orientation_xyzw)
                    position = rotate(undo, sub(item.position_m, p.position_m))
                    rotation = multiply(undo, item.orientation_xyzw)
                for offset, value in enumerate(position + rotation):
                    local[7*index+offset] = value
            if fn(parents, local, output, len(names)):
                raise ValueError("Native FK rejected reconstructed physical local pose")
            transport_times.append(1000*(perf_counter()-started))
            for index, name in enumerate(names):
                expected = physical[name]
                position_error = max(position_error, dist(output[7*index:7*index+3], expected.position_m))
                q = tuple(output[7*index+3:7*index+7])
                quaternion_error = max(quaternion_error,
                    min(dist(q, expected.orientation_xyzw), dist(q, tuple(-v for v in expected.orientation_xyzw))))
                delta = dist(direct[name].position_m, expected.position_m)
                if delta > naive_error:
                    naive_error, worst_name = delta, name
            mem = proc.memory_info()
            peak_private, peak_rss = max(peak_private, mem.private), max(peak_rss, mem.rss)
    return {"frames": frames, "segments": len(names),
            "motor_median_ms": median(motor_times), "physical_reconstruction_median_ms": median(transport_times),
            "physical_position_max_m": position_error, "physical_quaternion_max_l2_sign_invariant": quaternion_error,
            "direct_chart_as_rotation_max_m": naive_error, "direct_worst_segment": worst_name,
            "sampled_peak_private_bytes": peak_private, "sampled_peak_working_set_bytes": peak_rss,
            "scope": "Actual Python motor and native reconstruction; not a native motor or renderer transport."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dll", type=Path)
    parser.add_argument("--frames", type=int, default=30, choices=range(1, 101))
    args = parser.parse_args()
    print(json.dumps(run(args.dll, args.frames), indent=2))
