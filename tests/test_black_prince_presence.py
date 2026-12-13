from math import dist, radians, sqrt
import unittest

from BlackPrince.runtime.presence import BoneProjection, DesktopPresence
from BlackPrince.runtime.locomotion import StepGoal, plan_steps
from BlackPrince.runtime.stance import StanceGoal
from BlackPrince.ues.anatomy import IDENTITY_Q, Transform, dot, inverse, multiply, rotate
from BlackPrince.ues1.kinematics import rotation


class BlackPrincePresenceTests(unittest.TestCase):
    def test_procedural_step_has_single_support_and_can_continue_from_landed_anchors(self):
        presence = DesktopPresence()
        presence.settle_initial_pose()
        base = presence.anatomy.bind
        names = ("joint.left_foot", "joint.right_foot")
        for command, shift in (("step-forward 6", -.06), ("step-forward 6", -.12),
                               ("step-backward 4", -.08)):
            peaks = [0., 0.]
            prior = presence.motor.state.pose.transforms
            presence.request_stance(command)
            for _ in range(190):
                pose, _ = presence.update(.066, "LISTENING", (.2, 0.), 0., hair_enabled=False)
                heights = [pose[name].position_m[2] - base[name].position_m[2] for name in names]
                peaks = list(map(max, peaks, heights))
                self.assertAlmostEqual(min(heights), 0., places=8)
                for i, height in enumerate(heights):
                    if height > 1.e-7:
                        support = names[1 - i]
                        self.assertLess(dist(pose[support].position_m, prior[support].position_m), 1.e-8)
                        self.assertLess(abs(pose["joint.hips"].position_m[0] - pose[support].position_m[0]), .008)
                prior = pose
                if "reached" in presence.stance_status:
                    break
            else:
                self.fail(presence.stance_status)
            self.assertGreater(min(peaks), .015)
            for name in names:
                self.assertAlmostEqual(pose[name].position_m[1] - base[name].position_m[1], shift)
                self.assertAlmostEqual(pose[name].position_m[2], base[name].position_m[2])
            if shift == -.12:
                with self.assertRaises(ValueError):
                    plan_steps(presence.anatomy, presence.motor.state.joints, StepGoal(0., .065, "left"))

    def test_stop_during_swing_plants_before_stopping(self):
        presence = DesktopPresence()
        presence.settle_initial_pose()
        presence.request_stance("step-right 2")
        for _ in range(150):
            pose, _ = presence.update(.1, "IDLE", (0., 0.), 0., hair_enabled=False)
            if presence.stance_status.endswith("lift right."):
                break
        else:
            self.fail(presence.stance_status)
        with self.assertRaisesRegex(ValueError, "already active"):
            presence.request_stance("step-left 1")
        presence.request_stance("stop-steps")
        for _ in range(150):
            pose, _ = presence.update(.1, "IDLE", (0., 0.), 0., hair_enabled=False)
            if "stopped with both feet" in presence.stance_status:
                break
        else:
            self.fail(presence.stance_status)
        base = presence.anatomy.bind
        self.assertEqual(pose["joint.left_foot"], base["joint.left_foot"])
        self.assertAlmostEqual(pose["joint.right_foot"].position_m[0], base["joint.right_foot"].position_m[0] - .02)
        self.assertAlmostEqual(pose["joint.right_foot"].position_m[2], base["joint.right_foot"].position_m[2])

    def test_standing_requests_change_the_body_and_preserve_foot_transforms(self):
        presence = DesktopPresence()
        presence.settle_initial_pose()
        base = presence.anatomy.bind
        feet = ("joint.left_foot", "joint.right_foot", "joint.left_toes", "joint.right_toes")
        for command, target in (("turn-left 11", StanceGoal(lowering_m=.010, yaw_deg=11.)),
                                ("shift-right", StanceGoal(lateral_m=-.025, lowering_m=.012)),
                                ("lean-forward", StanceGoal(forward_m=.027, lowering_m=.012)),
                                ("center", StanceGoal(lowering_m=.006))):
            with self.subTest(command=command):
                presence.request_stance(command)
                for _ in range(130):
                    pose, _ = presence.update(.066, "LISTENING", (.3, 0.), 0., hair_enabled=False)
                    for foot in feet:
                        self.assertEqual(pose[foot], base[foot])
                    if "reached" in presence.stance_status:
                        break
                else:
                    self.fail(f"{command} did not reach")
                self.assertEqual(presence.stance, target)
                hips = pose["joint.hips"]
                expected = tuple(a + b for a, b in zip(base["joint.hips"].position_m,
                                                        (target.lateral_m, -target.forward_m, -target.lowering_m)))
                self.assertLess(dist(hips.position_m, expected), 1.e-8)
                yaw = multiply(hips.orientation_xyzw, inverse(base["joint.hips"].orientation_xyzw))
                self.assertAlmostEqual(abs(dot(yaw, rotation((0., 0., radians(target.yaw_deg))))), 1., places=7)

    def test_standing_requests_fail_closed_outside_blend_scope(self):
        with self.assertRaises(ValueError):
            StanceGoal(lateral_m=.015, lowering_m=0.)
        with self.assertRaises(ValueError):
            StanceGoal(lowering_m=.020, yaw_deg=18.)

    def test_presence_uses_cumulative_motor_for_rest_breath_gaze_and_speech(self):
        presence = DesktopPresence()
        pose, expressions = presence.update(.1, "IDLE", (0., 0.), .9, hair_enabled=True)
        self.assertEqual(expressions["aa"], 0.)
        breath = []
        blink = []
        for _ in range(90):
            pose, expressions = presence.update(.1, "LISTENING", (.7, -.55), 0., hair_enabled=True)
            breath.append(expressions["uesBreath"])
            blink.append(expressions["blink"])
        self.assertGreater(max(breath) - min(breath), .3)
        self.assertGreater(max(blink), .55)
        model = presence.anatomy
        for side in ("left", "right"):
            arm = pose[f"joint.{side}_upper_arm"].orientation_xyzw
            self.assertLess(rotate(arm, (0., 1., 0.))[2], -.6)
        eye = "joint.left_eye"
        parent = model.segments[eye].parent
        eye_local = multiply(inverse(pose[parent].orientation_xyzw), pose[eye].orientation_xyzw)
        self.assertLess(abs(dot(eye_local, model.segments[eye].rest.orientation_xyzw)), .99999)
        self.assertGreater(presence.motor.state.revision, 1)

        for _ in range(5):
            _, expressions = presence.update(.1, "SPEAKING", (0., 0.), .9, hair_enabled=False)
        self.assertGreater(expressions["aa"], .5)
        self.assertFalse(presence.motor.settings.enabled)
        for _ in range(8):
            _, expressions = presence.update(.1, "IDLE", (0., 0.), .9, hair_enabled=False)
        self.assertLess(expressions["aa"], .005)

    def test_projection_preserves_rest_and_rebases_canonical_delta(self):
        presence = DesktopPresence()
        body = presence.anatomy
        name = "joint.head"
        parent = body.segments[name].parent
        world = rotation((.2, .4, .1))
        mapping = BoneProjection.from_binding(body, name, world)
        self.assertAlmostEqual(abs(dot(mapping.delta(body.bind), IDENTITY_Q)), 1., places=7)

        sample = dict(body.bind)
        delta = rotation((radians(9.), 0., 0.))
        head = body.bind[name]
        sample[name] = Transform(head.position_m, multiply(head.orientation_xyzw, delta))
        expected = multiply(multiply((-sqrt(.5), 0., 0., sqrt(.5)), head.orientation_xyzw), delta)
        expected = multiply(expected, multiply(inverse(head.orientation_xyzw), (sqrt(.5), 0., 0., sqrt(.5))))
        actual = multiply(multiply(world, mapping.delta(sample)), inverse(world))
        self.assertAlmostEqual(abs(dot(expected, actual)), 1., places=7)
        self.assertIs(sample[parent], body.bind[parent])

    def test_resting_arms_have_bilateral_elbow_and_wrist_goals_and_gaze_turns_torso(self):
        presence = DesktopPresence()
        presence.settle_initial_pose()
        self.assertFalse(presence.motor.active)
        self.assertEqual(presence.motor.feedback.status, "reached")
        for gaze, state in (((-.9, .1), "PROCESSING"), ((.9, .1), "LISTENING")):
            for _ in range(65):
                pose, _ = presence.update(.066, state, gaze, 0., hair_enabled=False)
            spine = "joint.spine"
            parent = presence.anatomy.segments[spine].parent
            local = multiply(inverse(pose[parent].orientation_xyzw), pose[spine].orientation_xyzw)
            if state == "PROCESSING":
                first = local
            else:
                self.assertLess(abs(dot(first, local)), .998)
        for side in ("left", "right"):
            elbow = presence.anatomy.arms[side]
            goal = elbow.decode(presence.motor.state.joints[elbow.lower].orientation_xyzw)
            self.assertGreater(goal.flexion_deg, 6.)
            self.assertLess(goal.flexion_deg, 18.)
            hand = presence.anatomy.hand_goals(presence.motor.state)[side]
            self.assertGreater(hand.wrist[0], 2.)
