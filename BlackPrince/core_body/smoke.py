"""Run a visible Blender core-body Lab verification on its disposable copy."""
import os
from pathlib import Path
from time import monotonic

import bpy
import numpy as np
import ues_core_lab as lab

from BlackPrince.ues.publication import atomic_json
from BlackPrince.ues2.blender_surface import coordinates

STARTED = monotonic()
STATE = {"step": 0, "results": {}}
CASES = ("breath", "trunk", "hips", "combined")
EVIDENCE = Path(__file__).resolve().parents[1] / "staging/UES-Core/verification"


def verify():
    try:
        if monotonic()-STARTED > 38:
            raise TimeoutError("Core-body viewport smoke expired.")
        window = bpy.context.window_manager.windows[0]
        area = next(area for area in window.screen.areas if area.type == "VIEW_3D")
        region = next(region for region in area.regions if region.type == "WINDOW")
        with bpy.context.temp_override(window=window, area=area, region=region):
            def invoke(action):
                return bpy.ops.uescore.control(action=action)
            if "mesh" not in STATE:
                assert invoke("enter") == {"FINISHED"}
                assert isinstance(lab.review.CURRENT, lab.CoreReview)
                STATE["mesh"] = coordinates(bpy.data.objects["cloth1"])
                assert invoke("quarter") == {"FINISHED"}
                assert invoke("skin") == {"FINISHED"} and bpy.data.objects["cloth1"].hide_get()
                assert invoke("dressed") == {"FINISHED"} and not bpy.data.objects["cloth1"].hide_get()
            current = lab.review.CURRENT
            case = CASES[STATE["step"]]
            if current.case != case:
                bpy.context.scene.ues_core.guide = case
                assert invoke("guide") == {"FINISHED"}
                if case == "breath":
                    assert invoke("pause") == {"FINISHED"} and current.paused
                    STATE["paused_revision"] = current.motor.state.revision
                return .12
            if current.paused:
                assert current.motor.state.revision == STATE["paused_revision"]
                assert invoke("pause") == {"FINISHED"} and not current.paused
                return .12
            if current.motor.active:
                return .12
            assert current.trace is not None
            delta = float(np.linalg.norm(coordinates(bpy.data.objects["cloth1"])-STATE["mesh"],axis=1).max())
            assert delta > .001
            assert invoke("verdict") == {"FINISHED"} and current.owner_file.is_file()
            assert invoke("reset") == {"FINISHED"}
            assert np.array_equal(coordinates(bpy.data.objects["cloth1"]), STATE["mesh"])
            STATE["results"][case] = delta
            STATE["step"] += 1
            if STATE["step"] < len(CASES):
                return .12
            assert invoke("leave") == {"FINISHED"} and lab.review.CURRENT is None
            evidence = {"status": "PASS", "cloth_travel_m": STATE["results"], "automated_only": True}
    except Exception as error:
        evidence = {"status": str(error) or type(error).__name__}
    evidence.update(publication=os.environ["BLACKPRINCE_CORE_PUBLICATION"],
                    scratch=str(Path(bpy.data.filepath).parent))
    atomic_json(EVIDENCE/"movement_lab.json", evidence)
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None,first_interval=.1)
    return None


bpy.app.timers.register(verify,first_interval=.6)
