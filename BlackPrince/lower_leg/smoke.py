"""Exercise knee controls, mesh updates and verdict writes in a reopened Blender window."""

import os
from pathlib import Path
from time import monotonic

import bpy
import numpy as np
import ues_knee_lab as lab

from BlackPrince.lower_leg.profile import GUIDES
from BlackPrince.ues.publication import atomic_json, read
from BlackPrince.ues2.blender_surface import coordinates


STARTED = monotonic()
STATE = {"results": {}, "step": 0}
EVIDENCE = Path(__file__).resolve().parents[1] / "staging/UES-2.12/verification"


def verify():
    try:
        if monotonic() - STARTED > 55:
            raise TimeoutError("Native knee UI verification expired.")
        window = bpy.context.window_manager.windows[0]
        area = next(area for area in window.screen.areas if area.type == "VIEW_3D")
        region = next(region for region in area.regions if region.type == "WINDOW")
        body = bpy.data.objects["body"]
        with bpy.context.temp_override(window=window, area=area, region=region):
            def knee(action):
                assert bpy.ops.uesknee.control(action=action) == {"FINISHED"}, action

            def core(action):
                assert bpy.ops.uescore.control(action=action) == {"FINISHED"}, action

            if "rest" not in STATE:
                knee("enter")
                assert isinstance(lab.core.review.CURRENT, lab.KneeReview)
                core("side")
                core("skin")
                assert bpy.data.objects["cloth1"].hide_get()
                core("dressed")
                assert not bpy.data.objects["cloth1"].hide_get()
                STATE["rest"] = coordinates(body)
            current = lab.core.review.CURRENT
            case = tuple(GUIDES)[STATE["step"]]
            if current.case != f"knee-{case}":
                bpy.context.scene.ues_knee.guide = case
                knee("guide")
                if case == "left":
                    core("pause")
                    STATE["paused"] = current.motor.state.revision
                return .12
            if current.paused:
                assert current.motor.state.revision == STATE["paused"]
                core("pause")
                return .12
            if current.motor.active:
                return .12
            delta = float(np.linalg.norm(coordinates(body) - STATE["rest"], axis=1).max())
            assert delta > .07
            knee("verdict")
            observations = read(current.knee_owner)["observations"]
            assert len(observations) == STATE["step"] + 1 and observations[-1]["trace"]["case"] == f"knee-{case}"
            core("reset")
            assert np.array_equal(coordinates(body), STATE["rest"])
            STATE["results"][case] = delta
            STATE["step"] += 1
            if STATE["step"] < len(GUIDES):
                return .12
            core("leave")
            assert lab.core.review.CURRENT is None
            evidence = {"status": "PASS", "skin_travel_m": STATE["results"], "automated_only": True}
    except Exception as error:
        evidence = {"status": str(error) or type(error).__name__, "cases_completed": STATE["results"]}
    evidence.update(publication=os.environ["BLACKPRINCE_KNEE_PUBLICATION"],
                    scratch=str(Path(bpy.data.filepath).parent))
    atomic_json(EVIDENCE / "movement_lab.json", evidence)
    bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None, first_interval=.1)
    return None


bpy.app.timers.register(verify, first_interval=.6)
