"""Blender implementation of dynamic bounded arm, grip and contact requests."""
from dataclasses import asdict

import bpy
import numpy as np

from .contact import CONTACT_M, OBJECT_DEPTH_M, PENETRATION_M, ContactGeometry, pair_gap, signed_distance
from .motion import DIGITS, LIMITS, SIDES, bound
from .motor_contract import Command, Feedback, GripTarget
from .shoulder import ArmholeResidual

IK = ("abd","flex","horiz","elbow")
WRIST_TOLERANCE_M = .015


def normalized(values):
    if set(values).difference(SIDES):
        raise ValueError("Unknown side")
    result = {}
    for side in SIDES:
        cfg = values.get(side,{})
        if set(cfg).difference(set(LIMITS)|{"distributed"}):
            raise ValueError("Unknown anatomical control")
        if any(not np.isfinite(v) for v in cfg.values()):
            raise ValueError("Command has a nonfinite joint input")
        result[side] = {k:bound(k,cfg.get(k,default)) for k,(_,_,default) in LIMITS.items()}
        result[side]["distributed"] = bool(cfg.get("distributed"))
    return result


def interpolated(a,b,fraction):
    return {s: {k:(a[s][k]+(b[s][k]-a[s][k])*fraction if k!="distributed"
                    else b[s][k] if fraction>0 else a[s][k]) for k in a[s]} for s in SIDES}


class Controller:
    def __init__(self, motion):
        self.motion = motion
        self.geometry = ContactGeometry(motion)
        self.residual = ArmholeResidual(motion)
        self.reset_state()

    def reset_state(self):
        self.previous = normalized({})
        self.residual.reset()

    def pose(self, values):
        for name,q in self.motion.rotations(values).items():
            self.motion.bones[name].rotation_quaternion = q.normalized()
        bpy.context.view_layer.update()

    def wrist(self, side):
        return np.asarray(self.motion.rig.matrix_world@self.motion.bones[f"hand_{side}"].head, dtype=float)

    def target_wrist(self, values, side, goal):
        controls = values[side]
        goal = np.asarray(goal)
        self.pose(values)
        for _ in range(16):
            position = self.wrist(side)
            vector = goal-position
            if np.linalg.norm(vector) < .005:
                break
            start = [controls[key] for key in IK]
            columns = []
            for key, angle in zip(IK,start):
                test = bound(key,angle+1)
                if test == angle:
                    test = bound(key,angle-1)
                controls[key] = test
                self.pose(values)
                columns.append((self.wrist(side)-position)/(test-angle))
                controls[key] = angle
            j = np.stack(columns,axis=1)
            step = np.linalg.lstsq(np.vstack((j,np.eye(len(IK))*.0025)),np.r_[vector,np.zeros(len(IK))],rcond=None)[0]
            base_error = float(vector@vector)
            accepted = False
            for approach in (1.,.5,.25):
                for key,angle,move in zip(IK,start,step):
                    controls[key] = bound(key,angle+approach*float(np.clip(move,-21,21)))
                self.pose(values)
                delta = self.wrist(side)-goal
                if float(delta@delta) < base_error-1e-9:
                    accepted = True
                    break
            if not accepted:
                for key,angle in zip(IK,start):
                    controls[key] = angle
                self.pose(values)
                break

    def auto_target(self, side, shape, radius):
        self.pose(self.previous)
        self.motion.rig.update_tag()
        bpy.context.view_layer.update()
        m = self.motion
        hand = m.bones[f"hand_{side}"]
        wrist = m.rig.matrix_world@hand.head
        long = (m.rig.matrix_world.to_3x3()@(hand.tail-hand.head)).normalized()
        from mathutils import Vector
        # Transport the bind palmar normal through the bone deformation, not its arbitrary local Z basis.
        deform = m.rig.matrix_world @ hand.matrix @ hand.bone.matrix_local.inverted()
        inward = (deform.to_3x3() @ Vector((0,0,-1))).normalized()
        axis = long.cross(inward).normalized()
        opened = self.geometry.evaluated(False)[0]
        skin_open = opened[self.geometry.hands[side].ids]
        opened_pads = [opened[self.geometry.pads[side,digit]].mean(axis=0) for digit in DIGITS[1:]]
        span = np.mean((np.asarray(opened_pads)-np.asarray(wrist))@np.asarray(long))
        # Sample the reachable pad envelope only. Object motion is finished before finger fitting starts.
        curls = []
        for level in (.22,.43,.65,.87):
            values = {s:dict(v) for s,v in self.previous.items()}
            values[side].update(curl=level,opp=.4+level*.43)
            self.pose(values)
            curls.append(self.geometry.evaluated(False)[0])
        self.pose(self.previous)
        probes = {d:np.stack([v[self.geometry.pads[side,d]] for v in curls]) for d in DIGITS}
        best, result = float("inf"),None
        for along in (.29,.41,.53,.65,.77,.89,1.01):
            for depth in (.65,.85,1.05,1.25,1.45):
                for width in (-.012,0.,.012):
                    center = wrist+long*float(span*along)+inward*(depth*radius+.007)+axis*width
                    for angle in ((-.35,0.,.35) if shape=="cylinder" else (0.,)):
                        axis_option = (axis+long*angle).normalized()
                        obj = GripTarget(shape,tuple(center),radius,tuple(axis_option),.085)
                        initial = max(0.,-float(signed_distance(skin_open,obj).min()))
                        score = 18*initial+sum(float(np.abs(signed_distance(probes[d],obj)).min()) for d in DIGITS)
                        if score<best:
                            best,result=score,obj
        return result

    def variation(self, values, side, keys, score, steps):
        cfg = values[side]
        self.pose(values)
        best = score(self.geometry.evaluated(False)[0])
        for factor in (1.,.5,.22):
            for key,step in zip(keys,steps):
                start = cfg[key]
                winner = start
                for direction in (-1,1):
                    test = bound(key,start+step*factor*direction)
                    if test == start:
                        continue
                    cfg[key] = test
                    self.pose(values)
                    candidate = score(self.geometry.evaluated(False)[0])
                    if candidate < best-1e-9:
                        best,winner = candidate,test
                cfg[key] = winner
        self.pose(values)

    def fit_grip(self, values, side, obj):
        config = values[side]
        config["curl"] = config["cup"] = 0.
        config["opp"] = .55
        for d in DIGITS:
            keys = (d+"1",d+"2",d+"3",d+"_spread")
            config[d+"1"],config[d+"2"],config[d+"3"] = (17,14,8) if d=="thumb" else (35,48,29)
            if d=="thumb":
                config["thumb_roll"] = 12
                keys += ("thumb_roll","opp")
            def score(skin):
                nearest = signed_distance(skin[self.geometry.pads[side,d]],obj)
                depth = max(0.,-float(signed_distance(skin[self.geometry.fingers[side,d]],obj).min()))
                return float(np.abs(nearest).min())+7*depth
            self.variation(values,side,keys,score,(26,29,23,13,17,.42))

    def fit_pinch(self, values, side, digit):
        config = values[side]
        config.update(opp=.65,curl=0.,thumb_roll=14,thumb_spread=6)
        config[digit+"1"],config[digit+"2"],config[digit+"3"] = (29,45,18)
        thumb_pad = self.geometry.pads[side,"thumb"]
        tip_pad = self.geometry.pads[side,digit]
        def score(skin):
            # Preserve roughly one mm pad clearance; a gap alone does not establish pressure or alignment.
            gap=pair_gap(skin[thumb_pad],skin[tip_pad])
            return abs(gap-.001)
        self.variation(values,side,("thumb1","thumb2","thumb3","thumb_roll","thumb_spread",
                                    digit+"1",digit+"2",digit+"3",digit+"_spread","opp","cup"),
                                    score,(22,22,23,15,13,20,26,20,13,.45,16))

    def fit_bilateral(self, values, kind, fixed_targets):
        from .contact import crossing
        from mathutils import Vector
        self.pose(values)
        lp = self.geometry.pads["L",kind]
        rp = self.geometry.pads["R",kind]
        seed = self.geometry.evaluated(False)[0]
        midpoint = (seed[lp].mean(axis=0)+seed[rp].mean(axis=0))/2
        def score(skin):
            left,right = skin[lp],skin[rp]
            a,b = (self.geometry.hands[s] for s in SIDES)
            ta,tb = a.tree(skin),b.tree(skin)
            depth = max(crossing(skin,a.ids,ta,tb),crossing(skin,b.ids,tb,ta))
            center = (left.mean(axis=0)+right.mean(axis=0))/2
            displacement = np.linalg.norm(center-midpoint)
            error = abs(pair_gap(left,right)-.0015)+5*depth+.25*displacement
            if kind=="palms":
                normals=[]
                for s in SIDES:
                    hand = self.motion.bones[f"hand_{s}"]
                    deform = self.motion.rig.matrix_world @ hand.matrix @ hand.bone.matrix_local.inverted()
                    normals.append((deform.to_3x3()@Vector((0,0,-1))).normalized())
                error += .018*max(0.,normals[0].dot(normals[1])+.7)
                error += .32*np.linalg.norm(left.mean(axis=0)-right.mean(axis=0))
            return error
        keys=("wrist","dev","twist") if fixed_targets else ("horiz","elbow","wrist","dev","twist","flex","abd")
        steps=(25,18,26) if fixed_targets else (23,24,32,23,30,19,17)
        for sides in (SIDES,tuple(reversed(SIDES))):
            for side in sides:
                self.variation(values,side,keys,score,steps)

    def safe_fraction(self, goal, grips, start=None, pinches=None):
        start = self.previous if start is None else start
        neutral_floor = PENETRATION_M*1000
        def inspect(fraction):
            values = interpolated(start,goal,fraction)
            self.pose(values)
            b,c = self.geometry.evaluated()
            return self.geometry.collisions(b,c,grips,pinches), values
        base, _ = inspect(0.)
        # Preserve unavoidable baseline points, and reject newly deep/increasing penetration.
        floor = {key:max(neutral_floor,value) for key,value in base.items()}
        # A new target may not already pierce the last accepted hand.
        for key in floor:
            if key.endswith(":object"):
                floor[key]=OBJECT_DEPTH_M*1000
        def safe(measured):
            return all(value<=floor.get(key,neutral_floor) for key,value in measured.items())
        if not safe(base):
            return 0., start, base, base
        movement = max(abs(goal[s][k]-start[s][k]) for s in SIDES for k in LIMITS)
        resolution = int(np.clip(np.ceil(movement/12),4,16))
        low, accepted, held = 0., start, base
        for fraction in np.linspace(1/resolution,1,resolution):
            report, values = inspect(fraction)
            if safe(report):
                low, accepted, held = fraction, values, report
                continue
            blocked = report
            high = fraction
            for _ in range(6):
                mid = (low+high)/2
                report, values = inspect(mid)
                if safe(report):
                    low, accepted, held = mid, values, report
                else:
                    high = mid
            return low, accepted, held, blocked
        return 1., accepted, held, {}

    def execute(self, command: Command):
        desired = normalized(command.joints)
        self.residual.reset()
        for key in self.motion.original_morphs:
            key.value = 0.
        for side, target in command.wrist_targets.items():
            self.target_wrist(desired,side,target)
        for side, target in command.grips.items():
            self.fit_grip(desired,side,target)
        for side, digit in command.pinches.items():
            self.fit_pinch(desired,side,digit)
        if command.bilateral_contact != "none":
            self.fit_bilateral(desired,command.bilateral_contact,bool(command.wrist_targets))
        fraction, chosen, sampled, rejected = self.safe_fraction(desired,command.grips,pinches=command.pinches)
        # Try rotating/lifting before closing the horizontal approach, instead of forcing one colliding interpolation.
        routed = False
        direct = fraction
        if fraction<1 and command.bilateral_contact!="none" and not command.grips:
            for approach in (0.,.25,.5):
                waypoint = {s:dict(desired[s]) for s in SIDES}
                for side in SIDES:
                    start = self.previous[side]["horiz"]
                    waypoint[side]["horiz"] = start+(desired[side]["horiz"]-start)*approach
                first, intermediate, _, _ = self.safe_fraction(waypoint,{},pinches=command.pinches)
                if first<1:
                    continue
                second, alternate, observed, _ = self.safe_fraction(desired,{},start=intermediate,pinches=command.pinches)
                if second==1:
                    fraction,chosen,sampled,routed=1.,alternate,observed,True
                    break
        # A shared sweep may stop all fingers when one reaches the object first.
        # Continue the remaining digits individually with the same collision gate.
        if 0.<fraction<1 and command.grips:
            for side in command.grips:
                for digit in DIGITS:
                    next_pose={s:dict(v) for s,v in chosen.items()}
                    keys=[digit+str(i) for i in (1,2,3)]+[digit+"_spread"]
                    if digit=="thumb":
                        keys += ["opp","thumb_roll"]
                    for key in keys:
                        next_pose[side][key]=desired[side][key]
                    _,chosen,sampled,_=self.safe_fraction(next_pose,command.grips,start=chosen)
        self.pose(chosen)
        self.motion.close_armholes()
        corrective = self.residual.evaluate()
        skin,_ = self.geometry.evaluated(False)
        contacts = self.geometry.feedback(skin,command)
        wrists = {s:tuple(self.wrist(s)) for s in SIDES}
        errors = {s:round(float(np.linalg.norm(np.asarray(wrists[s])-target))*1000,3)
                  for s,target in command.wrist_targets.items()}
        missed_contact = any(
            (value["gap_mm"] > CONTACT_M*1000 if "gap_mm" in value else
             any(d["gap_mm"] > CONTACT_M*1000 or d["inside_mm"] > OBJECT_DEPTH_M*1000 for d in value.values()))
            for value in contacts.values())
        unreachable = any(e>WRIST_TOLERANCE_M*1000 for e in errors.values())
        solved_grip = bool(command.grips) and not missed_contact and not unreachable
        status = ("BLOCKED" if fraction==0 else "LIMITED" if fraction<1 and not solved_grip else
                  "UNREACHABLE" if unreachable else "CONTACT_MISSED" if missed_contact else "REACHED")
        note = ("Resolved by an approach waypoint and checked closing path.",) if routed else (
            (f"Requested sweep exceeded depth limit: {rejected}",) if rejected else ())
        if solved_grip and 0.<direct<1:
            note += ("Individual finger sweeps completed contact after the shared sweep stopped.",)
        self.previous = chosen
        return asdict(Feedback(status,chosen,wrists,errors,sampled,contacts,
                               round(float(fraction),6),corrective,note))
