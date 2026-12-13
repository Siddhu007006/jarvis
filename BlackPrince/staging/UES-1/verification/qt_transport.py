"""Exercise the installed Qt loader with the existing development VRM, outside Jarvis startup."""
import faulthandler
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

import psutil
from PyQt6.QtCore import QObject, PYQT_VERSION_STR, QTimer, qVersion
from PyQt6.QtGui import QQuaternion
from PyQt6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from core.avatar_asset import load_avatar_asset
from core.events import EventBus
from core.resource_manager import MemoryPressure
from ui.avatar import AvatarController
from BlackPrince.ues.publication import atomic_json
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.motor import JointGoal
from BlackPrince.ues1.kinematics import Target, rotation
from BlackPrince.ues1.motion import ContinuousMotor, Move


def transport_one_joint(controller):
    # Exercise transport on the compiled development asset with its own rest basis.
    # Black Prince-to-VRM anatomical calibration and deformation remain separate.
    controller._frames.stop()
    motor = ContinuousMotor(load_anatomy())
    goal = Target(JointGoal("joint.head",rotation((0.,.058,0.))))
    assert motor.submit("qt-witness",Move("one-head-joint",(goal,))).status=="accepted"
    while motor.active:
        motor.tick(.025)
    joint = motor.state.joints["joint.head"].orientation_xyzw
    x,y,z,w = joint
    node, rest = controller._rig["head"]
    applied = rest*QQuaternion(w,x,y,z)
    assert node.setProperty("rotation",applied)
    got = node.property("rotation")
    components = lambda q: (q.scalar(),q.x(),q.y(),q.z())
    error = max(abs(a-b) for a,b in zip(components(applied),components(got)))
    assert error<1e-6
    return {"canonical_joint":"joint.head","renderer_node":node.objectName(),
            "native_rotation_property_error":error,"morph_binding_count":len(controller._morphs)}


def memory(proc):
    info = proc.memory_info()
    return {"working_set_bytes": info.rss, "private_bytes": info.private,
            "threads": proc.num_threads()}


class DiagnosticAdmission:
    def sample(self):
        return self

    pressure = MemoryPressure.NORMAL


def main():
    app = QApplication(["ues-qt-transport"])
    parent = QObject()
    proc = psutil.Process()
    result = {"qt": qVersion(), "pyqt": PYQT_VERSION_STR, "before_view": memory(proc),
              "conditions": "existing development VRM, native Windows event loop, diagnostic admission",
              "historical_assets": {}}
    for asset in sorted(Path("BP7_20261206T175957941Z").glob("*.vrm")):
        try:
            load_avatar_asset(asset)
        except ValueError as exc:
            result["historical_assets"][asset.name] = str(exc)
        else:
            result["historical_assets"][asset.name] = "accepted by existing parser"
    errors = []
    mode = sys.argv[2]
    result["render_loop_request"] = mode
    evidence = Path(__file__).with_name(f"qt_{mode}.json")
    with TemporaryDirectory(prefix="blackprince-qt-witness-") as scratch:
        controller = AvatarController(
            parent, EventBus(), Path(scratch)/"avatar.ini",
            report=errors.append, open_chat=lambda: None, talk=lambda: None, cancel=lambda: None,
            manager=DiagnosticAdmission(),
        )
        timer = QTimer()
        timer.setInterval(40)
        start = monotonic()
        ready_at = None

        def finish(status):
            timer.stop()
            result["errors"] = errors
            result["cleanup_pending"] = True
            atomic_json(evidence,result)
            temp = Path(controller._temporary.name) if controller._temporary else None
            controller.close()
            result["closed"] = controller.view is None and not controller._frames.isActive()
            result["temporary_render_input_removed"] = temp is not None and not temp.exists()
            app.exit(status)

        def check():
            nonlocal ready_at
            try:
                view = controller.view
                if errors or not view or monotonic()-start > 8:
                    if not errors:
                        errors.append("Qt asset did not reach successful load within 8 seconds")
                    finish(1)
                    return
                if ready_at is None and controller._rig is not None and view.isExposed():
                    ready_at = monotonic()
                if ready_at is not None and monotonic()-ready_at >= 1:
                    frame = view.grabWindow()
                    result["nonempty_frame"] = not frame.isNull()
                    if not frame.isNull():
                        pixels = frame.convertToFormat(frame.Format.Format_RGBA8888)
                        data = pixels.constBits().asstring(pixels.sizeInBytes())
                        result["nontransparent_pixels"] = sum(alpha > 0 for alpha in data[3::4])
                    result["joint_transport"] = transport_one_joint(controller)
                    result.update(load_and_bind_ms=(ready_at-start)*1000,
                                  active_view=memory(proc),
                                  graphics_api=view.rendererInterface().graphicsApi().name,
                                  morph_bindings=len(controller._morphs))
                    finish(0 if result.get("nontransparent_pixels", 0) else 1)
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
                finish(1)

        controller.set_visible(True)
        timer.timeout.connect(check)
        timer.start()
        status = app.exec()
    result["after_close"] = memory(proc)
    result["errors"] = errors
    result["exit_code"] = status
    result["cleanup_pending"] = False
    atomic_json(evidence,result)
    print(result)
    return status or int(not result["closed"] or not result["temporary_render_input_removed"])


def run_witness(mode):
    try:
        with TemporaryDirectory(prefix="qt-runtime-",dir=Path(__file__).parent) as scratch:
            env = dict(os.environ, TEMP=scratch, TMP=scratch, TMPDIR=scratch, OPENBLAS_NUM_THREADS="1")
            if mode=="basic":
                env["QSG_RENDER_LOOP"] = "basic"
            else:
                env.pop("QSG_RENDER_LOOP",None)
            witness = subprocess.run([sys.executable,"-B","-u",__file__,"--child",mode],env=env,
                                     capture_output=True,timeout=22)
        stdout,stderr,status = witness.stdout,witness.stderr,witness.returncode
    except subprocess.TimeoutExpired as exc:
        stdout,stderr,status = exc.stdout,exc.stderr,124
    logs = (stdout or b"").decode(errors="replace") + (stderr or b"").decode(errors="replace")
    Path(__file__).with_name(f"qt_{mode}_console.txt").write_text(logs,encoding="utf-8")
    print(mode,status,logs)
    return status


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--child":
        faulthandler.dump_traceback_later(16,repeat=False)
        try:
            sys.exit(main())
        finally:
            faulthandler.cancel_dump_traceback_later()
    statuses = {mode:run_witness(mode) for mode in ("default","basic")}
    atomic_json(Path(__file__).with_name("qt_experiment.json"),statuses)
