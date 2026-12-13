"""Stage shared core-body control in the existing Movement Lab."""
from datetime import datetime, timezone
from pathlib import Path
import os
import sys
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bpy
from bpy.props import EnumProperty, FloatProperty, FloatVectorProperty, PointerProperty, StringProperty
from mathutils import Vector

from BlackPrince.core_body.profile import CoreGoal, CoreMotor
from BlackPrince.core_body.surface import CoreBreathingSurface
from BlackPrince.hair28 import lab as review
from BlackPrince.ues.anatomy import load_anatomy
from BlackPrince.ues.publication import atomic_json, read

OWNER = "ues-core"
CASES = {
    "breath": (CoreGoal(breath=.85), {}),
    "trunk": (CoreGoal(chest_deg=(-4., 3., 0.), spine_deg=(7., -3., 2.)), {"head_deg": (4., 0., -3.)}),
    "hips": (CoreGoal(pelvis_deg=(2., 4., 0.), left_hip_deg=(13., 3., 2.), right_hip_deg=(-5., 4., 0.)), {}),
    "combined": (CoreGoal(chest_deg=(3., -2., 1.), spine_deg=(-6., 3., -1.), pelvis_deg=(3., 4., 0.),
                         left_hip_deg=(10., 4., 0.), right_hip_deg=(-5., 6., 2.), breath=.52),
                 {"neck_deg": (4., 2., 2.), "head_deg": (-8., 7., 0.)}),
}
FIELDS = ("chest_deg", "spine_deg", "pelvis_deg", "left_hip_deg", "right_hip_deg")
LABELS = ("Chest", "Spine", "Pelvis", "Left hip", "Right hip")


class CoreControls(bpy.types.PropertyGroup):
    guide: EnumProperty(items=[(k, label, "") for k, label in zip(CASES, ("Breathing", "Bend and turn",
                                    "Bilateral hips", "Combined motion"))])
    breath: FloatProperty(name="Breath", min=0, max=1, default=0)
    speed: FloatProperty(name="Speed", min=.15, max=.50, default=.35)
    verdict: EnumProperty(items=[(k, k, "") for k in ("NOT TESTED", "PASS", "FAIL")])
    note: StringProperty(name="Notes", maxlen=400)


for field, label in zip(FIELDS, LABELS):
    CoreControls.__annotations__[field] = FloatVectorProperty(name=label, size=3, min=-18, max=18)


class CoreReview(review.Review):
    def __init__(self, ctx):
        self.breathing = None
        self.garments = {}
        super().__init__(ctx)
        try:
            self.garments = {obj: obj.hide_get() for obj in bpy.data.objects if obj.name in ("cloth1", "metal")}
            self.motor = CoreMotor(load_anatomy())
            self.model = self.motor.kinematics.anatomy
            self.breathing = CoreBreathingSurface(self.rig, (self.skin, bpy.data.objects["cloth1"]))
            self.trace = None
            self.case = None
            self.paused = False
            self.status = "Neutral core body"
            self.owner_file = Path(os.environ["BLACKPRINCE_CORE_OWNER"]) / f"core-{uuid4().hex}.json"
            self.apply(ctx)
        except BaseException:
            self.close()
            raise

    def focus(self, ctx):
        for area in ctx.screen.areas if ctx.screen else ():
            if area.type == "VIEW_3D":
                region = area.spaces.active.region_3d
                region.view_location = Vector((0., -.01, 1.06))
                region.view_rotation = Vector(review.VIEWS[self.view]).to_track_quat("Z", "Y")
                region.view_distance = 1.33
                region.view_perspective = "ORTHO"

    def apply(self, ctx):
        if self.breathing:
            self.breathing.update(self.motor)
        super().apply(ctx)

    def begin(self, ctx, kind):
        settings = ctx.scene.ues_core
        if kind == "guide":
            goal, options = CASES[settings.guide]
            case = settings.guide
        else:
            goal = CoreGoal(**{name: tuple(getattr(settings, name)) for name in FIELDS},
                            breath=settings.breath)
            options, case = {}, "manual"
        result = self.motor.submit(OWNER, goal.compile(speed=settings.speed, **options))
        if result.status != "accepted":
            raise ValueError(result.reason or result.status)
        self.trace = None
        self.case = case
        self.paused = False
        self.status = "Moving"
        self.wake()

    def advance(self, ctx):
        now = monotonic()
        dt, self.clock = min(.05, now - self.clock), now
        if not self.motor.active:
            return None
        if self.paused:
            return .1
        result = self.motor.tick(dt)
        self.apply(ctx)
        self.status = f"{result.status.title()} {result.progress:.0%}"
        if result.status == "reached":
            self.trace = {"trace_id": uuid4().hex, "case": self.case, "command": result.to_wire(),
                          "pose_revision": self.motor.state.revision,
                          "breath": self.model.breath(self.motor.state)}
        return 1./30. if self.motor.active else None

    def save_verdict(self, ctx):
        settings = ctx.scene.ues_core
        trace = self.trace
        if (not trace or self.motor.active or trace["pose_revision"] != self.motor.state.revision
                or (trace["case"] != "manual" and trace["case"] != settings.guide)):
            raise ValueError("Finish the selected movement before saving a verdict.")
        initial = {"schema": "mk37.ues.core_body_owner/1",
                   "publication_sha256": os.environ["BLACKPRINCE_CORE_PUBLICATION"], "observations": []}
        data = read(self.owner_file) if self.owner_file.exists() else initial
        data["observations"].append({"verdict": settings.verdict, "note": settings.note, "trace": trace,
                                     "view": self.view, "recorded_utc": datetime.now(timezone.utc).isoformat()})
        atomic_json(self.owner_file, data)
        self.status = f"Saved {settings.verdict}"

    def close(self):
        if self.breathing:
            self.breathing.close()
        for garment, was_hidden in self.garments.items():
            garment.hide_set(was_hidden)
        super().close()


class CoreCommand(bpy.types.Operator):
    bl_idname = "uescore.control"
    bl_label = "Core-body movement"
    action: StringProperty()

    def execute(self, ctx):
        current = review.CURRENT
        try:
            if self.action == "enter":
                if current or review.FACE.ARM.SESSION:
                    return {"CANCELLED"}
                review.FACE.ARM.enter(ctx)
                try:
                    review.CURRENT = CoreReview(ctx)
                except BaseException:
                    review.FACE.ARM.leave(ctx)
                    raise
            elif not isinstance(current, CoreReview):
                return {"CANCELLED"}
            elif self.action == "leave":
                if bpy.app.timers.is_registered(review.tick):
                    bpy.app.timers.unregister(review.tick)
                current.close()
                review.CURRENT = None
                review.FACE.ARM.leave(ctx)
            elif self.action == "reset":
                current.motor.reset(OWNER)
                current.trace = None
                current.paused = False
                for field in FIELDS:
                    setattr(ctx.scene.ues_core, field, (0., 0., 0.))
                ctx.scene.ues_core.breath = 0.
                current.apply(ctx)
                current.status = "Neutral core body"
            elif self.action == "cancel":
                current.trace = None
                current.paused = False
                current.motor.cancel(OWNER)
            elif self.action == "pause" and current.motor.active:
                current.paused = not current.paused
                current.status = "Paused" if current.paused else "Moving"
            elif self.action == "verdict":
                current.save_verdict(ctx)
                self.report({"INFO"}, current.status)
            elif self.action in ("skin", "dressed"):
                for garment, was_hidden in current.garments.items():
                    garment.hide_set(self.action == "skin" or was_hidden)
            elif self.action in review.VIEWS:
                current.view = self.action
                current.focus(ctx)
            elif self.action in ("manual", "guide") and not current.motor.active:
                current.begin(ctx, self.action)
            else:
                return {"CANCELLED"}
        except (ValueError, RuntimeError, OSError) as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        finally:
            review.FACE.HEAD.SHOULDER.redraw()
        return {"FINISHED"}


class CorePanel(bpy.types.Panel):
    bl_idname = "UESCORE_PT_review"
    bl_label = "UES Core-body Anatomy Lab"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Black Prince"
    bl_order = -32

    @classmethod
    def poll(cls, ctx):
        return review.Command.poll(ctx) and (review.CURRENT is None or isinstance(review.CURRENT, CoreReview))

    def draw(self, ctx):
        def button(layout, label, action):
            layout.operator(CoreCommand.bl_idname, text=label).action = action
        layout = self.layout
        current = review.CURRENT
        if current is None:
            button(layout, "Open Core-body Lab", "enter")
            return
        layout.label(text=current.status)
        row = layout.row(align=True)
        for name in review.VIEWS:
            button(row, name.title(), name)
        row = layout.row(align=True)
        button(row, "Skin", "skin")
        button(row, "Dressed", "dressed")
        settings = ctx.scene.ues_core
        layout.prop(settings, "guide", text="")
        layout.prop(settings, "speed", slider=True)
        button(layout, "Run Guide", "guide")
        for name in FIELDS:
            layout.prop(settings, name)
        layout.prop(settings, "breath", slider=True)
        button(layout, "Apply Controls", "manual")
        row = layout.row(align=True)
        if current.motor.active:
            button(row, "Resume" if current.paused else "Pause", "pause")
        button(row, "Cancel", "cancel")
        button(row, "Reset", "reset")
        layout.prop(settings, "verdict")
        layout.prop(settings, "note")
        button(layout, "Save Owner Verdict", "verdict")
        button(layout, "Exit Core-body Lab", "leave")


def main():
    previous = review.Panel.poll
    review.Panel.poll = classmethod(
        lambda cls, ctx: not isinstance(review.CURRENT, CoreReview) and previous(ctx)
    )
    review.main()
    for cls in (CoreControls, CoreCommand, CorePanel):
        bpy.utils.register_class(cls)
    bpy.types.Scene.ues_core = PointerProperty(type=CoreControls)
    sys.modules["ues_core_lab"] = SimpleNamespace(review=review, CoreReview=CoreReview)


if __name__ == "__main__":
    main()
