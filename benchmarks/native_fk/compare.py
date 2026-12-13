"""Compare isolated native FK with the existing UES skeleton and pose objects.

Build fk.dll with the x64 MSVC toolchain. This experiment does not change the
production pose pipeline or load the visual asset.
"""
import argparse
import ctypes
import json
import math
from pathlib import Path
import statistics
import time

from BlackPrince.ues.anatomy import Transform, load_anatomy, multiply


def inputs(anatomy, phase):
    names = list(anatomy.segments)
    indices = {name: i for i, name in enumerate(names)}
    parents, local, rotations = [], [], {}
    for name in names:
        segment = anatomy.segments[name]
        parents.append(-1 if segment.parent is None else indices[segment.parent])
        rest = segment.rest
        q = rest.orientation_xyzw
        if name in anatomy.preview:
            angle = .04 * math.sin(phase + indices[name] * .1)
            delta = (math.sin(angle / 2), 0., 0., math.cos(angle / 2))
            rotations[name] = delta
            q = Transform(rest.position_m, multiply(q, delta)).orientation_xyzw
        local.extend((*rest.position_m, *q))
    return names, parents, local, rotations


def load_native(path):
    lib = ctypes.CDLL(str(Path(path).resolve()))
    fn = lib.ues_fk
    fn.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_double),
                   ctypes.POINTER(ctypes.c_double), ctypes.c_size_t]
    fn.restype = ctypes.c_int
    return lib, fn


def compare(path, repeats=100):
    anatomy = load_anatomy()
    _, fn = load_native(path)
    datasets = [inputs(anatomy, i * .31) for i in range(12)]
    prepared = []
    max_error = 0.
    for names, parents, local, rotations in datasets:
        n = len(names)
        p = (ctypes.c_int * n)(*parents)
        values = (ctypes.c_double * (7*n))(*local)
        result = (ctypes.c_double * (7*n))()
        if fn(p, values, result, n):
            raise RuntimeError("native FK rejected valid skeleton")
        expected = anatomy.fk(rotations)
        for index, name in enumerate(names):
            original = expected[name]
            actual = result[index*7:index*7+7]
            max_error = max(max_error, *(abs(a-b) for a,b in zip(
                actual, original.position_m + original.orientation_xyzw)))
        prepared.append((names, p, values, result, rotations))
    if max_error > 1e-12:
        raise AssertionError(f"FK parity exceeded tolerance: {max_error}")

    python_ms, native_ms, materialized_ms, full_ms = [], [], [], []
    for i in range(repeats):
        names, parents, values, result, rotations = prepared[i % len(prepared)]
        started = time.perf_counter_ns()
        anatomy.fk(rotations)
        python_ms.append((time.perf_counter_ns()-started)/1e6)
        started = time.perf_counter_ns()
        if fn(parents, values, result, len(names)):
            raise RuntimeError("native FK failed")
        native_ms.append((time.perf_counter_ns()-started)/1e6)
        started = time.perf_counter_ns()
        if fn(parents, values, result, len(names)):
            raise RuntimeError("native FK failed")
        _pose = {name: Transform(tuple(result[j*7:j*7+3]), tuple(result[j*7+3:j*7+7]))
                 for j, name in enumerate(names)}
        materialized_ms.append((time.perf_counter_ns()-started)/1e6)
        started = time.perf_counter_ns()
        fresh_names, fresh_parents, fresh_values, _ = inputs(anatomy, (i % 12) * .31)
        n = len(fresh_names)
        fresh_p = (ctypes.c_int * n)(*fresh_parents)
        fresh_local = (ctypes.c_double * (7*n))(*fresh_values)
        fresh_result = (ctypes.c_double * (7*n))()
        if fn(fresh_p, fresh_local, fresh_result, n):
            raise RuntimeError("native FK failed")
        _pose = {name: Transform(tuple(fresh_result[j*7:j*7+3]), tuple(fresh_result[j*7+3:j*7+7]))
                 for j, name in enumerate(fresh_names)}
        full_ms.append((time.perf_counter_ns()-started)/1e6)
    return {"segments": len(prepared[0][0]), "distinct_poses": len(datasets), "samples": repeats,
            "max_component_abs_error": max_error,
            "median_ms": {"python_fk": statistics.median(python_ms),
                          "native_prepared_input": statistics.median(native_ms),
                          "native_with_python_transforms": statistics.median(materialized_ms),
                          "native_with_input_and_output_construction": statistics.median(full_ms)},
            "limitations": "Microbenchmark only; production integration, full motor update and rendering are not tested."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dll", type=Path)
    parser.add_argument("--repeats", type=int, default=100, choices=range(1, 1001))
    args = parser.parse_args()
    print(json.dumps(compare(args.dll, args.repeats), indent=2))
