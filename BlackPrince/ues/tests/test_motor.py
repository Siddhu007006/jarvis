import dataclasses
import json
from math import cos, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest

from BlackPrince.ues.anatomy import IDENTITY_Q, Anatomy, INVENTORY, load_anatomy
from BlackPrince.ues.motor import Command, ControlAction, FrameGoal, JointGoal, Motor, ReservedGoal, Status
from BlackPrince.ues.publication import LAB, SOURCES, pinned_sources, prepare, recipe, sha


def rotation(axis,degrees):
    angle = radians(degrees)/2
    return tuple(sin(angle) if i==axis else 0. for i in range(3))+(cos(angle),)


class MotorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = load_anatomy()

    def setUp(self):
        self.motor = Motor(self.a)

    def execute(self, *goals):
        cmd = Command("request",goals)
        self.assertIs(self.motor.submit("tester",cmd).status,Status.ACCEPTED)
        self.assertIs(self.motor.begin("tester","request").status,Status.EXECUTING)
        return self.motor.finish("tester","request")

    def test_complete_inventory(self):
        self.assertEqual(len(self.a.segments),166)
        self.assertEqual(len(self.a.fk()),166)
        self.assertEqual(len({v.region for v in self.a.segments.values()}),11)
        payload=json.loads(INVENTORY.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["humanoid"]["vrm1"]),53)
        for segment in payload["segments"]:
            self.assertIsNone(segment["anatomical_limits_rad"])
            self.assertEqual(segment["qualification"],"NOT QUALIFIED")

    def test_bad_hierarchy(self):
        data = json.loads(INVENTORY.read_text(encoding="utf-8"))
        data["segments"][0]["parent"] = "unavailable"
        with self.assertRaises(ValueError):
            Anatomy(data)

    def test_full_pose_immutable(self):
        snap = self.motor.state
        with self.assertRaises(TypeError):
            snap.joints["joint.head"] = None
        with self.assertRaises(TypeError):
            snap.pose.transforms["joint.head"] = None
        with self.assertRaises(dataclasses.FrozenInstanceError):
            snap.revision = 8

    def test_direct_relative_parent_delta_and_reset(self):
        original = self.motor.state.pose.transforms["joint.left_hand"]
        report=self.execute(JointGoal("joint.left_upper_arm",rotation(2,8)))
        self.assertIs(report.status,Status.REACHED)
        self.assertNotEqual(self.motor.state.pose.transforms["joint.left_hand"],original)
        fresh = self.motor.reset()
        self.assertEqual(fresh.pose.transforms["joint.left_hand"],original)
        self.assertEqual(fresh.revision,2)

    def test_combined_position_and_orientation_across_regions(self):
        desired=self.a.fk({"joint.head":rotation(0,7),"joint.right_foot":rotation(1,6)})
        foot = desired["joint.right_foot"]
        local = (0.,.05,0.)
        result = self.execute(FrameGoal("joint.head",orientation_xyzw=desired["joint.head"].orientation_xyzw),
                              FrameGoal("joint.right_foot",foot.point(local),foot.orientation_xyzw,local),
                              JointGoal("joint.left_index_proximal",rotation(2,-6)))
        self.assertIs(result.status,Status.REACHED)
        self.assertLess(result.details[1][1],1e-6)
        self.assertEqual(len(result.to_wire()["residuals"]),3)

    def test_position_only_with_point(self):
        p=(0.,.06,0.)
        wanted = self.a.fk({"joint.left_foot":rotation(0,5)})["joint.left_foot"].point(p)
        result=self.execute(FrameGoal("joint.left_foot",wanted,local_point_m=p))
        self.assertIs(result.status,Status.REACHED)
        self.assertLess(result.details[0][1],1e-6)

    def test_unreachable_atomic_for_conflicting_position(self):
        before=self.motor.state
        result=self.execute(JointGoal("joint.left_upper_arm",rotation(0,8)),
                            FrameGoal("joint.head",(5.,0.,0.)))
        self.assertIs(result.status,Status.UNREACHABLE)
        self.assertIs(self.motor.state,before)

    def test_creation_rejects_bad_transforms(self):
        for q in ((0,0,0,3),(0,0,float("nan"),1),(False,0,0,1),(0,0,1)):
            with self.subTest(q=q),self.assertRaises(ValueError):
                JointGoal("joint.head",q)
        with self.assertRaises(ValueError):
            FrameGoal("joint.head",(0,float("inf"),1))
        with self.assertRaises(ValueError):
            FrameGoal("joint.head")

    def test_unknown_joint_and_inspection_only(self):
        for key in ("joint.nonexistent","joint.hips"):
            with self.subTest(joint=key),self.assertRaises(ValueError):
                self.motor.submit("tester",Command("bad",(JointGoal(key,IDENTITY_Q),)))

    def test_reserved_objectives_are_typed_and_unavailable(self):
        objective=ReservedGoal("contact","joint.left_hand",{
            "landmark":"palm.l","surface":"skirt","point_m":[0,0,0],"normal":[1,0,0],"tolerance_m":.004})
        with self.assertRaises(ValueError):
            self.motor.submit("tester",Command("test",(objective,)))
        with self.assertRaises(ValueError):
            ReservedGoal("expression","smile",{"weight":2.})
        with self.assertRaises(ValueError):
            ReservedGoal("relative","joint.head",{})

    def test_conflicting_subject_or_frame_dependency_rejected(self):
        for goals in (
                (JointGoal("joint.head",IDENTITY_Q),JointGoal("joint.head",IDENTITY_Q)),
                (JointGoal("joint.neck",IDENTITY_Q),FrameGoal("joint.head",orientation_xyzw=IDENTITY_Q))):
            with self.subTest(goals=goals),self.assertRaises(ValueError):
                self.motor.submit("tester",Command("conflict",goals))

    def test_clip_to_preview_bound(self):
        report=self.execute(JointGoal("joint.head",rotation(0,80)))
        self.assertIs(report.status,Status.LIMITED)
        self.assertAlmostEqual(self.motor.state.joints["joint.head"].orientation_xyzw[0],sin(radians(6)),places=6)

    def test_motor_ownership_and_cancel_lifecycle(self):
        command = Command("one",(JointGoal("joint.head",rotation(0,7)),))
        self.motor.submit("A",command)
        with self.assertRaises(PermissionError):
            self.motor.submit("B",command)
        with self.assertRaises(PermissionError):
            self.motor.begin("B","one")
        with self.assertRaises(PermissionError):
            self.motor.reset()
        self.motor.begin("A","one")
        self.assertIs(self.motor.cancel("A","one").status,Status.CANCELLED)
        self.assertEqual(self.motor.state.revision,0)
        with self.assertRaises(PermissionError):
            self.motor.finish("A","one")
        self.assertIs(self.execute(*command.objectives).status,Status.REACHED)

    def test_late_backend_cannot_publish_after_cancellation(self):
        started,release = Event(),Event()
        class Backend:
            def solve(self,command,state):
                started.set()
                if not release.wait(2):
                    raise TimeoutError
                return Status.REACHED,{"joint.head":rotation(0,8)},()
        motor = Motor(self.a,backend=Backend())
        command=Command("work",(JointGoal("joint.head",rotation(0,8)),))
        motor.submit("tester",command)
        motor.begin("tester","work")
        out=[]
        t=Thread(target=lambda:out.append(motor.finish("tester","work")))
        t.start()
        try:
            self.assertTrue(started.wait(1))
            motor.cancel("tester","work")
            motor.reset()
        finally:
            release.set()
            t.join(2)
        self.assertFalse(t.is_alive())
        self.assertIs(out[0].status,Status.CANCELLED)
        self.assertEqual(motor.state.revision,1)
        self.assertEqual(motor.state.joints["joint.head"].orientation_xyzw,IDENTITY_Q)

    def test_backend_failure_and_unauthorized_write(self):
        for mode in ("raise","foreign","excess"):
            class Backend:
                def solve(self,command,state):
                    if mode=="raise":
                        raise RuntimeError
                    if mode=="foreign":
                        return Status.REACHED,{"joint.left_upper_arm":rotation(0,4)},()
                    return Status.REACHED,{"joint.head":rotation(0,40)},()
            self.motor=Motor(self.a,backend=Backend())
            self.assertIs(self.execute(JointGoal("joint.head",IDENTITY_Q)).status,Status.FAILED)
            self.assertEqual(self.motor.state.revision,0)

    def test_wire_round_trip_and_version_rejection(self):
        wire={"schema":"mk37.ues.command/1","frame":"rig_m","command_id":"test","priority":"interaction",
              "objectives":[{"kind":"joint","joint":"joint.head","orientation_xyzw":[0,0,0,1]}]}
        cmd=Command.from_wire(wire)
        self.assertIs(self.execute(*cmd.objectives).status,Status.REACHED)
        self.assertEqual(json.loads(json.dumps(self.motor.state.to_wire()))["schema"],"mk37.ues.state/1")
        for key,bad in (("schema","2"),("frame","camera"),("priority","unsafe")):
            with self.subTest(field=key),self.assertRaises(ValueError):
                Command.from_wire({**wire,key:bad})

    def test_control_action_wire_and_recovery(self):
        response = self.motor.control("tester",ControlAction.from_wire({"schema":"mk37.ues.action/1",
                                         "operation":"reset","command_id":None}))
        self.assertEqual(response.revision,1)
        for op,identifier in (("cancel",None),("reset","test"),("pause",None)):
            with self.assertRaises(ValueError):
                ControlAction(op,identifier)

    def test_determinism(self):
        reference = self.a.fk({"joint.head":rotation(2,8)})
        self.assertEqual(reference,self.a.fk({"joint.head":rotation(2,8)}))
        self.assertNotEqual(reference,self.a.fk())


class PublicationTests(unittest.TestCase):
    def test_saved_preview_cannot_contaminate_inputs(self):
        first=pinned_sources()
        with TemporaryDirectory() as work:
            restored=prepare(Path(work),recipe())
            self.assertEqual(sha(restored),first[LAB])
            restored.write_bytes(b"simulated saved private preview")
        with TemporaryDirectory() as another:
            reconstructed=prepare(Path(another),recipe())
            self.assertEqual(sha(reconstructed),first[LAB])
        self.assertEqual(first,{name:sha(path) for name,path in SOURCES.items()})

    def test_refuses_stale_recipe_or_nonempty_output(self):
        with TemporaryDirectory() as work:
            destination=Path(work)
            altered=recipe()
            altered["assets"][LAB]="0"*64
            with self.assertRaises(ValueError):
                prepare(destination,altered)
            (destination/"prior-scratch").touch()
            with self.assertRaises(ValueError):
                prepare(destination,recipe())


if __name__=="__main__":
    unittest.main()

