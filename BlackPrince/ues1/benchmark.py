"""Portable UES-1 generated workload. Run with the existing Windows project Python."""
import os
from pathlib import Path
import platform
from statistics import median
from time import perf_counter_ns, process_time_ns

for flag in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS"):
    os.environ[flag] = "1"

import numpy as np
import psutil

from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.motor import FrameGoal
from BlackPrince.ues.publication import atomic_json, sha
from .kinematics import Target
from .motion import ContinuousMotor, Move
from .publication import STAGE


def memory(proc):
    m = proc.memory_info()
    return {"working_set_bytes":m.rss,"private_bytes":getattr(m,"private",m.vms),
            "threads":proc.num_threads()}


def summary(values):
    ranked = sorted(values)
    index = (95 * len(ranked) + 99) // 100
    return {"count":len(values),"p50_ms":median(values),"p95_ms":ranked[index-1],"max_ms":ranked[-1]}


def request(motor, index):
    tested = motor.kinematics.bind()
    links = (("joint.left_upper_arm","joint.left_hand"),("joint.right_upper_leg","joint.right_foot"))
    for i,(parent,end) in enumerate(links):
        args = (np.sin(index*.7+i),np.cos(index*.4+i),np.sin(index*.5+i))
        tested[motor.kinematics.indices[parent]] = np.radians(np.array(args)*4.)
        tested[motor.kinematics.indices[end]] = np.radians(np.array(args)*-2.)
    poses = motor.kinematics.forward(tested)
    point = (0.,.075,0.)
    goals = tuple(Target(FrameGoal(end,poses[end].point(point),poses[end].orientation_xyzw,point),(parent,end))
                  for parent,end in links)
    return Move(str(index),goals,.65 + .19*(index%4))


def main():
    proc = psutil.Process()
    import_only = memory(proc)
    motor = ContinuousMotor(load_anatomy())
    prepared = memory(proc)
    plan_times,tick_times,refusals = [],[],[]
    state_history = []
    maxp = maxr = 0.
    start_cpu,start_wall = process_time_ns(),perf_counter_ns()
    for i in range(30):
        move = request(motor,i)
        start = perf_counter_ns()
        out = motor.submit("benchmark",move)
        plan_times.append((perf_counter_ns()-start)/1e6)
        if out.status!="accepted":
            refusals.append(out.to_wire())
            continue
        while motor.active:
            start = perf_counter_ns()
            out = motor.tick(1/30)
            tick_times.append((perf_counter_ns()-start)/1e6)
        if out.status!="reached":
            refusals.append(out.to_wire())
        else:
            maxp = max(maxp,*(r.position_m for r in out.residuals))
            maxr = max(maxr,*(r.orientation_rad for r in out.residuals))
        if i%5==0:
            state_history.append(memory(proc))
    elapsed_cpu = (process_time_ns()-start_cpu)/1e6
    elapsed_wall = (perf_counter_ns()-start_wall)/1e6
    before_reset = memory(proc)
    motor.reset("benchmark")
    result = {"platform":platform.platform(),"python":platform.python_version(),"numpy":np.__version__,
              "clock":"deterministic virtual 30 Hz; batch ran without frame pacing","conditions":"CPU only, no Blender, Qt or Jarvis",
              "thread_limit_requests":{k:os.environ[k] for k in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS")},
              "anatomy_sha256":sha(Path("BlackPrince/capabilities/ues_body_v1.json")),
              "planner":summary(plan_times),"tick":summary(tick_times),"noncompletion":refusals,
              "batch_cpu_ms":elapsed_cpu,"batch_wall_ms":elapsed_wall,
              "memory":{"after_imports":import_only,"after_engine":prepared,"running_samples":state_history,
                        "before_bind_reset":before_reset,"after_bind_reset":memory(proc)},
              "max_endpoint_position_error_m":maxp,"max_endpoint_orientation_error_rad":maxr,
              "reset_revision":motor.state.revision}
    atomic_json(STAGE/"verification/portable_benchmark.json",result)
    print(f"Portable plans={len(plan_times)}, ticks={len(tick_times)}, refusals={len(refusals)}, "
          f"P95 plan={result['planner']['p95_ms']:.2f} ms, P95 tick={result['tick']['p95_ms']:.2f} ms")
    return int(bool(refusals))


if __name__=="__main__":
    raise SystemExit(main())
