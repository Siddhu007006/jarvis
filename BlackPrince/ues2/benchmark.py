"""Windows portable performance witness. Use the existing project environment."""
from math import ceil
import os
import platform
from random import Random
from statistics import median
from time import perf_counter,process_time

for name in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS"):
    os.environ[name]="1"

import numpy as np
import psutil
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json
from BlackPrince.ues1.motion import ContinuousMotor
from .anatomical import feedback, requested, sweep, templates
from .publication import EVIDENCE


def memory(proc):
    record=proc.memory_info()
    return {"working_set_bytes":record.rss,"private_bytes":getattr(record,"private",record.vms),
            "threads":proc.num_threads()}


def marks(items):
    return {"n":len(items),"p50_ms":median(items),"p95_ms":sorted(items)[ceil(.95*len(items))-1],"max_ms":max(items)}


def main():
    proc=psutil.Process()
    before=memory(proc)
    body=load_anatomy()
    motor=ContinuousMotor(body)
    profiles=templates(body)
    after_init=memory(proc)
    run=Random(37020)
    compile_time,tick_time,samples=[],[],[]
    cpu,wall=process_time(),perf_counter()
    for _ in range(5):
        for profile in profiles.values():
            target=next(sweep(profile,tuple(profile.axes)))
            goals={k:v*run.uniform(-1.,1.) for k,v in target.items()}
            start=perf_counter()
            move=requested(profile,goals).compile(motor,profiles)
            compile_time.append((perf_counter()-start)*1000)
            result=motor.submit("bench",move)
            assert result.status=="accepted",result
            while motor.active:
                start=perf_counter()
                result=motor.tick(1/30)
                feedback(profile,motor.state)
                tick_time.append((perf_counter()-start)*1000)
            assert result.status=="reached",result
            samples.append(memory(proc))
    report={"platform":platform.platform(),"python":platform.python_version(),"numpy":np.__version__,
            "conditions":"Existing Windows workstation. Deterministic virtual 30 Hz, unpaced. No renderer or Jarvis.",
            "compile":marks(compile_time),"motor_tick_plus_anatomical_feedback":marks(tick_time),
            "cpu_seconds":process_time()-cpu,"wall_seconds":perf_counter()-wall,
            "memory_after_import":before,"memory_after_initialization":after_init,"memory_samples":samples}
    atomic_json(EVIDENCE/"benchmark.json",report)
    print(report["compile"],report["motor_tick_plus_anatomical_feedback"],samples[-1])


if __name__=="__main__":
    main()
