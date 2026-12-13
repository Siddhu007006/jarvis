"""Headless Windows feasibility for the canonical skeleton and optional engine candidates."""
import argparse
import ctypes
from importlib.metadata import version
from math import ceil, cos, sin
import platform
import os
from statistics import median
from time import perf_counter_ns, process_time_ns
from xml.etree.ElementTree import Element, SubElement, tostring

from .anatomy import load_anatomy
from .publication import STAGE, atomic_json


def memory():
    if platform.system()!="Windows":
        return None
    class Counts(ctypes.Structure):
        _fields_ = [("size",ctypes.c_uint32),("faults",ctypes.c_uint32)]+[
            (x,ctypes.c_size_t) for x in ("peak_ws","ws","peak_paged","paged","peak_nonpaged","nonpaged",
                                         "commit","peak_commit","private")]
    get_process = ctypes.windll.kernel32.GetCurrentProcess
    get_process.restype = ctypes.c_void_p
    query = ctypes.windll.psapi.GetProcessMemoryInfo
    query.argtypes = (ctypes.c_void_p,ctypes.POINTER(Counts),ctypes.c_uint32)
    query.restype = ctypes.c_int
    counters = Counts(size=ctypes.sizeof(Counts))
    if not query(get_process(),ctypes.byref(counters),counters.size):
        raise OSError("GetProcessMemoryInfo failed")
    return {"working_set_bytes":counters.ws,"peak_working_set_bytes":counters.peak_ws,
            "private_bytes":counters.private}


def quantify(samples,cpu_ns):
    return {"count":len(samples),"p50_ms":median(samples),"p95_ms":sorted(samples)[ceil(.95*len(samples))-1],
            "max_ms":max(samples),"batch_cpu_ms":cpu_ns/1e6}


def trials(function, signals):
    elapsed = []
    cpu = process_time_ns()
    for datum in signals:
        t = perf_counter_ns()
        function(datum)
        elapsed.append((perf_counter_ns()-t)/1e6)
    return quantify(elapsed,process_time_ns()-cpu)


def sample_signals():
    return [[.15*sin(j*.031+i*.37) for i in range(14)] for j in range(300)]


def local_matrices(model,np):
    local = []
    parents = []
    order = {x:i for i,x in enumerate(model.segments)}
    for seg in model.segments.values():
        x,y,z,w = seg.rest.orientation_xyzw
        m = np.eye(4)
        m[:3,:3] = ((1-2*(y*y+z*z),2*(x*y-w*z),2*(x*z+w*y)),
                    (2*(x*y+w*z),1-2*(x*x+z*z),2*(y*z-w*x)),
                    (2*(x*z-w*y),2*(y*z+w*x),1-2*(x*x+y*y)))
        m[:3,3] = seg.rest.position_m
        local.append(m)
        parents.append(order.get(seg.parent,-1))
    return np.asarray(local),parents,order


def references(model,signals,result):
    controls = sorted(model.preview)
    def make_delta(q):
        return {key:(sin(x*.5),0.,0.,cos(x*.5)) for key,x in zip(controls,q)}

    result["standard_library_fk"] = trials(lambda q:model.fk(make_delta(q)),signals)
    result["memory_after_stdlib"] = memory()
    import numpy as np
    result["versions"]["numpy"] = np.__version__
    local,parents,order = local_matrices(model,np)
    indices = [order[key] for key in controls]
    output = np.empty_like(local)
    def numpy_fk(q):
        poses = local.copy()
        for index,x in zip(indices,q):
            c,s = cos(x),sin(x)
            poses[index,:3,:3] = poses[index,:3,:3] @ ((1.,0.,0.),(0.,c,-s),(0.,s,c))
        for i,parent in enumerate(parents):
            output[i] = poses[i] if parent<0 else output[parent]@poses[i]
    numpy_fk(signals[0])
    expected = model.fk(make_delta(signals[0]))
    delta = max(np.linalg.norm(output[order[k],:3,3]-p.position_m) for k,p in expected.items())
    assert delta<3e-7,delta
    result["numpy_fk"] = {**trials(numpy_fk,signals),"position_parity_m":float(delta)}
    result["memory_after_numpy"] = memory()
    return controls


def mjcf(model):
    scene = Element("mujoco",model="UES0 kinematic fixture")
    SubElement(scene,"compiler",angle="radian",fusestatic="false")
    SubElement(scene,"option",gravity="0 0 0")
    nodes = {None:SubElement(scene,"worldbody")}
    sites = {"joint.head","joint.left_hand","joint.right_foot"}
    numbers = lambda x:" ".join(f"{v:.15g}" for v in x)
    for key,seg in model.segments.items():
        x,y,z,w = seg.rest.orientation_xyzw
        current = SubElement(nodes[seg.parent],"body",name=key,pos=numbers(seg.rest.position_m),
                             quat=numbers((w,x,y,z)))
        nodes[key] = current
        if key in model.preview:
            # Disposable engine compilation requires positive articulated
            # inertia. These fixture values never leave this benchmark.
            SubElement(current,"inertial",pos="0 0 0",mass=".05",diaginertia=".0001 .0001 .0001")
            SubElement(current,"joint",name=key,type="hinge",axis="1 0 0",limited="true",range="-.21 .21")
        if key in sites:
            SubElement(current,"site",name=key,pos="0 .05 0",size=".005")
    return tostring(scene,encoding="unicode"),sorted(sites)


def external(model,controls,signals,result):
    import mujoco as mj
    import numpy as np
    result["versions"]["mujoco"] = version("mujoco")
    result["memory_after_mujoco_import"] = memory()
    source,sites = mjcf(model)
    start = perf_counter_ns()
    compiled = mj.MjModel.from_xml_string(source)
    data = mj.MjData(compiled)
    qaddr = [compiled.joint(s).qposadr[0] for s in controls]
    ids = {s:compiled.body(s).id for s in model.segments}
    result["mujoco_compile_ms"] = (perf_counter_ns()-start)/1e6
    def forward(q):
        data.qpos[qaddr]=q
        mj.mj_kinematics(compiled,data)
    forward(signals[0])
    expected=model.fk({key:(sin(x*.5),0.,0.,cos(x*.5)) for key,x in zip(controls,signals[0])})
    diff=max(np.linalg.norm(data.xpos[ids[name]]-pose.position_m) for name,pose in expected.items())
    assert diff<3e-7,diff
    result["mujoco_fk"]={**trials(forward,signals),"body_count":compiled.nbody-1,
                         "hinge_count":compiled.njnt,"position_parity_m":float(diff)}
    result["memory_after_mujoco_fk"]=memory()

    import mink
    result["versions"].update({key:version(key) for key in ("mink","qpsolvers","daqp","scipy")})
    result["memory_after_mink_import"]=memory()
    configuration=mink.Configuration(compiled)
    tasks=[mink.FrameTask(s,"site",position_cost=1.,orientation_cost=.2,lm_damping=.001) for s in sites]
    wanted=configuration.q.copy()
    wanted[qaddr]=signals[60]
    configuration.update(wanted)
    for task in tasks:
        task.set_target_from_configuration(configuration)
    configuration.update(np.zeros(compiled.nq))

    def solve(_):
        vel=mink.solve_ik(configuration,tasks,.01,"daqp",damping=1e-6)
        configuration.integrate_inplace(vel,.01)

    result["mink_three_objective_step"]=trials(solve,range(180))
    errors={s:float(np.linalg.norm(task.compute_error(configuration))) for s,task in zip(sites,tasks)}
    assert max(errors.values())<.001,errors
    result["mink_final_task_error_norm"]=errors
    result["memory_after_mink_solve"]=memory()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--external",action="store_true")
    p.add_argument("--blas-one",action="store_true")
    flags=p.parse_args()
    if flags.blas_one:
        for key in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS"):
            os.environ[key]="1"
    result={"platform":platform.platform(),"python":platform.python_version(),"architecture":platform.machine(),
            "versions":{},"memory_initial":memory(),"external_scope":"synthetic joints/inertia, no rendering, contacts or stepping"}
    model=load_anatomy()
    signals=sample_signals()
    controls=references(model,signals,result)
    if flags.external:
        external(model,controls,signals,result)
    result["blas_one_requested"]=flags.blas_one
    flavor="external" if flags.external else "reference"
    suffix="_blas1" if flags.blas_one else ""
    name=f"engine_{flavor}{suffix}.json"
    atomic_json(STAGE/"verification"/name,result)
    print(result,flush=True)


if __name__=="__main__":
    main()

