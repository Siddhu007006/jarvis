"""Lower-leg controls on the existing cumulative Movement Lab."""

from datetime import datetime, timezone
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import uuid4

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bpy
from bpy.props import EnumProperty, FloatProperty, PointerProperty, StringProperty
from mathutils import Vector

from BlackPrince.core_body import lab as core
from BlackPrince.lower_leg.profile import GUIDES, MAX_FLEXION, KneeGoal, LowerLegMotor
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, read


class KneeControls(bpy.types.PropertyGroup):
    side: EnumProperty(items=[(s, s.title(), "") for s in ("both", "left", "right")])
    left_deg: FloatProperty(name="Left knee flexion", min=0., max=MAX_FLEXION)
    right_deg: FloatProperty(name="Right knee flexion", min=0., max=MAX_FLEXION)
    guide: EnumProperty(items=[(case, label, "") for case, label in zip(
        GUIDES, ("Left knee", "Right knee", "Both knees", "Hip and knee")
    )])
    verdict: EnumProperty(items=[(name, name, "") for name in ("NOT TESTED", "PASS", "FAIL")])
    note: StringProperty(name="Notes", maxlen=400)


class KneeReview(core.CoreReview):
    def __init__(self, ctx):
        super().__init__(ctx)
        try:
            self.motor = LowerLegMotor(load_anatomy())
            self.model = self.motor.kinematics.anatomy
            self.knee_owner = Path(os.environ["BLACKPRINCE_KNEE_OWNER"]) / f"knee-{uuid4().hex}.json"
            self.knee_goal = None
            self.status = "Neutral lower legs"
            self.apply(ctx)
        except BaseException:
            self.close()
            raise

    def focus(self, ctx):
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type == "VIEW_3D":
                region = area.spaces.active.region_3d
                region.view_location = Vector((0., .06, .52))
                region.view_rotation = Vector(core.review.VIEWS[self.view]).to_track_quat("Z", "Y")
                region.view_distance = .93
                region.view_perspective = "ORTHO"

    def move_knees(self, ctx, operation):
        if self.motor.active:
            raise ValueError("Finish or cancel the current movement first.")
        config = ctx.scene.ues_knee
        if operation == "guide":
            goal, torso = GUIDES[config.guide]
            case = config.guide
        elif operation == "extend":
            goal, torso, case = KneeGoal(0., 0.), None, "extend"
        else:
            goal = KneeGoal(config.left_deg if config.side != "right" else None,
                            config.right_deg if config.side != "left" else None)
            torso, case = None, "manual"
        feedback = self.motor.submit(core.OWNER, goal.compile(core=torso, speed=ctx.scene.ues_core.speed))
        if feedback.status != "accepted":
            raise ValueError(feedback.reason or feedback.status)
        self.trace = None
        self.knee_goal = goal
        self.case = f"knee-{case}"
        self.paused = False
        self.status = "Moving"
        self.wake()

    def advance(self, ctx):
        delay = super().advance(ctx)
        if self.trace and self.trace["case"].startswith("knee-"):
            self.trace.update(knee_goal=self.knee_goal.to_wire(), knee_angles_deg=self.model.knees(self.motor.state))
        return delay

    def save_knee_verdict(self, ctx):
        config = ctx.scene.ues_knee
        if (not self.trace or "knee_goal" not in self.trace or self.motor.active
                or self.trace["pose_revision"] != self.motor.state.revision):
            raise ValueError("Finish a knee movement before saving a verdict.")
        record = read(self.knee_owner) if self.knee_owner.exists() else {
            "schema": "mk37.ues2.knee_owner/1",
            "publication_sha256": os.environ["BLACKPRINCE_KNEE_PUBLICATION"],
            "observations": [],
        }
        record["observations"].append({"verdict": config.verdict, "note": config.note,
                                       "view": self.view, "trace": self.trace,
                                       "recorded_utc": datetime.now(timezone.utc).isoformat()})
        atomic_json(self.knee_owner, record)
        self.status = f"Saved {config.verdict}"


class KneeCommand(bpy.types.Operator):
    bl_idname = "uesknee.control"
    bl_label = "Lower-leg movement"
    action: StringProperty()

    def execute(self, ctx):
        session = core.review.CURRENT
        try:
            if self.action == "enter":
                if session is not None or core.review.FACE.ARM.SESSION:
                    return {"CANCELLED"}
                core.review.FACE.ARM.enter(ctx)
                try:
                    core.review.CURRENT = KneeReview(ctx)
                except BaseException:
                    core.review.FACE.ARM.leave(ctx)
                    raise
            elif not isinstance(session, KneeReview):
                return {"CANCELLED"}
            elif self.action == "verdict":
                session.save_knee_verdict(ctx)
                self.report({"INFO"}, session.status)
            elif self.action in {"guide", "manual", "extend"}:
                session.move_knees(ctx, self.action)
            else:
                return {"CANCELLED"}
        except (ValueError, RuntimeError, OSError) as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        finally:
            core.review.FACE.HEAD.SHOULDER.redraw()
        return {"FINISHED"}


class KneePanel(bpy.types.Panel):
    bl_idname = "UESKNEE_PT_review"
    bl_label = "UES Lower-leg Anatomy Lab"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Black Prince"
    bl_order = -33

    @classmethod
    def poll(cls, ctx):
        return core.CorePanel.poll(ctx) and (core.review.CURRENT is None or isinstance(core.review.CURRENT, KneeReview))

    def draw(self, ctx):
        layout = self.layout
        session = core.review.CURRENT

        def button(owner, label, action, *, core_action=False):
            actor = core.CoreCommand if core_action else KneeCommand
            owner.operator(actor.bl_idname, text=label).action = action

        if session is None:
            button(layout, "Open Lower-leg Lab", "enter")
            return
        layout.label(text=session.status)
        config = ctx.scene.ues_knee
        row = layout.row(align=True)
        for direction in core.review.VIEWS:
            button(row, direction.title(), direction, core_action=True)
        row = layout.row(align=True)
        button(row, "Skin", "skin", core_action=True)
        button(row, "Dressed", "dressed", core_action=True)
        layout.prop(config, "guide", text="")
        button(layout, "Run Guide", "guide")
        layout.prop(config, "side")
        if config.side != "right":
            layout.prop(config, "left_deg", slider=True)
        if config.side != "left":
            layout.prop(config, "right_deg", slider=True)
        layout.prop(ctx.scene.ues_core, "speed", slider=True)
        button(layout, "Apply Knees", "manual")
        button(layout, "Extend Smoothly", "extend")
        row = layout.row(align=True)
        if session.motor.active:
            button(row, "Resume" if session.paused else "Pause", "pause", core_action=True)
        button(row, "Cancel", "cancel", core_action=True)
        button(row, "Reset", "reset", core_action=True)
        layout.prop(config, "verdict")
        layout.prop(config, "note")
        button(layout, "Save Owner Verdict", "verdict")
        button(layout, "Exit Lower-leg Lab", "leave", core_action=True)


def main():
    core.main()
    for cls in (KneeControls, KneeCommand, KneePanel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues_knee = PointerProperty(type=KneeControls)
    sys.modules["ues_knee_lab"] = SimpleNamespace(core=core, KneeReview=KneeReview)


if __name__ == "__main__":
    main()
