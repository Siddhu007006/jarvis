"""Anatomical palm goals over the existing Black Prince wrist trajectory controller."""
from dataclasses import dataclass, replace
from itertools import product
from math import degrees, isfinite, radians
from time import perf_counter

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from .collision import Collider, Hit, SIDES
from .contact_motion import ContactController, Pose, Route, tri_sample
from .distal_contract import bounded
from .motion import LIMITS as FINGER_LIMITS
from .motor_contract import point
from .surface_collision import EvaluatedCollision

# Coordinates are normalized intent directions. The heights are measured from
# skeleton landmarks rather than a fixed wrist position in the scene.
REGIONS = {
    "rear": ("Behind the lower back","hips",.078,(.0,1.),(-.94,0.,-.35),(.48,.51,-1.),.15),
    "hips": ("Hands on upper hips","hips",.076,(1.,-.30),(.0,-.98,-.16),(1.,.45,-.67),.04),
    "across": ("Opposite upper chest","arm_Upper",-.082,(.63,-1.),(-.93,0.,.36),(.62,-1.,-.51),.06),
    "skirt": ("Palms against skirt","hips",-.060,(.74,-1.),(.0,0.,-1.),(.66,-.31,-1.),.04),
    "waist": ("Palms on waist","spine",.066,(1.,-.53),(.0,-.98,-.25),(1.,.40,-.71),.02),
    "pelvis": ("Outer garment over pelvis","hips",.012,(1.,-.68),(-.17,-.48,-.85),(.87,-.28,-1.),.02),
}
# This garment is asymmetric. Each site stays in the same anatomical band
# and selects a nearby facing patch on its evaluated outer mesh.
SITE_OFFSETS = {
    ("hips","R"):(.020,-10.,None),
    ("waist","L"):(0.,-8.,(0.,-.80,-.60)),
    ("waist","R"):(-.014,5.,(0.,-1.,-.05)),
    ("pelvis","R"):(.016,4.,(0.,-.90,-.29)),
}
ORIENTATION_LIMIT_DEG = 24.
PALM_PATCH_LIMIT_M = .010
SURFACE_GAP_M = .002
# Pose/contact tolerances report approximation explicitly rather than granting contact.
PALM_CENTER = .045
PAD_SAMPLES = ((.045,0.),(.057,0.),(.036,0.),(.045,.009),(.045,-.009))
DOWN = Vector((0,0,-1))
BODY_NAMES = ("hips","spine","chest","breasts","leg_Upper","shoulder","neck")
CLOTH_NAMES = ("hips","skirt","spine","chest","breasts","chestribbon")


@dataclass(frozen=True)
class SurfaceIntent:
    side: str
    region: str
    height_offset_m: float = 0.
    azimuth_offset_deg: float = 0.
    palm_direction: tuple | None = None
    finger_direction: tuple | None = None
    curl: float | None = None
    elbow_direction: tuple | None = None

    def __post_init__(self):
        if self.side not in SIDES or self.region not in REGIONS:
            raise ValueError("Unknown anatomical side or surface region")
        if not isfinite(self.height_offset_m) or abs(self.height_offset_m)>.06:
            raise ValueError("Target height offset must be within 60 mm")
        if not isfinite(self.azimuth_offset_deg) or abs(self.azimuth_offset_deg)>30:
            raise ValueError("Target surface angle offset must be within 30 degrees")
        for key in ("palm_direction","finger_direction","elbow_direction"):
            val = getattr(self,key)
            if val is not None:
                xyz = Vector(point(val))
                if xyz.length < 1e-6:
                    raise ValueError(f"{key} needs a nonzero direction")
                object.__setattr__(self,key,tuple(xyz.normalized()))
        if self.curl is not None and (not isfinite(self.curl) or not 0.<=self.curl<=.35):
            raise ValueError("Contact fingers require a relaxed curve between 0 and 0.35")


@dataclass(frozen=True)
class SurfaceTarget:
    side: str
    region: str
    surface: str
    location: Vector
    normal: Vector
    palm: Vector
    finger: Vector
    elbow: Vector
    curl: float


def tangent(direction, normal):
    result = direction-normal*direction.dot(normal)
    if result.length<1e-5:
        raise ValueError("Finger direction is parallel to the palm normal")
    return result.normalized()


def axes(direction, normal):
    return Matrix((direction,normal.cross(direction),normal)).transposed()


class MeshSurface:
    def __init__(self, name, mesh, prefix):
        source = tri_sample(mesh,lambda name:name.startswith(prefix))
        self.name = name
        vertices = source.reshape((-1,3))
        polygons = np.arange(len(vertices)).reshape((-1,3))
        self.tree = BVHTree.FromPolygons(vertices,polygons,all_triangles=True)

    def cast(self, origin, outward):
        hit,normal,index,dist = self.tree.ray_cast(origin+outward*.53,-outward,.58)
        if not hit or normal.dot(outward)<.12:
            return None
        return hit,normal

    def pad_distance(self, point, outward, maximum=.065):
        # Directional distance from the pad to outward-facing mesh. Back
        # faces and inner skirt layers cannot satisfy intended contact.
        start = point+outward*maximum
        hit,normal,index,distance = self.tree.ray_cast(start,-outward,maximum*2)
        if hit is None or normal.dot(outward)<.12:
            return None
        return float((point-hit).dot(outward))

    def sweep_point(self, a,b):
        direction = b-a
        if direction.length<1e-8:
            return None
        hit,normal,index,distance = self.tree.ray_cast(a,direction,direction.length)
        if hit is not None and normal.dot(direction)<0:
            return distance/direction.length,hit,normal
        return None


class AnatomicalController(ContactController):
    def __init__(self, motion):
        super().__init__(motion)
        self.surfaces = {"body":MeshSurface("body",motion.body,BODY_NAMES),
                         "garment":MeshSurface("garment",motion.cloth,CLOTH_NAMES)}
        arm = self.arms["L"]
        # The broad outer cover is conservative around pleats. Exact-shell
        # probes refine distal contacts without removing any upper-arm tests
        # or the opposed-arm sweep.
        adjacent = [(side,part,solid.name) for side in SIDES for part in arm.members for solid in self.solids
                    if part.startswith(("palm","digit","forearm")) or solid.category in ("skirt","bodice") or
                    part=="upper root" and solid.name.startswith(("shoulder","chest"))]
        self.refined = Collider(self.solids,arm.radii,arm.members,adjacent)
        self.mesh_check = EvaluatedCollision(motion,SIDES)
        self.modeled_route = False
        self.last_targets = {}
        self.last_anatomy = {}
        self.finger_defaults = {key: spec[2] for key,spec in FINGER_LIMITS.items()}
        self.pads = self.palm_samples(motion)

    def display(self, poses):
        super().display(poses)
        for side, pose in zip(SIDES,poses):
            if pose.curl:
                config = {**self.finger_defaults,"curl":pose.curl}
                for name,rotation in self.motion.hand_angles(side,config).items():
                    self.motion.bones[name].rotation_quaternion = rotation
        bpy.context.view_layer.update()

    def resolve(self, intent, bilateral=False):
        label,bone,dz,(azx,azy),(fx,fy,fz),(ex,ey,ez),curl = REGIONS[intent.region]
        arm = self.arms[intent.side]
        sign = arm.sign
        rig = self.motion.rig
        anchor = rig.pose.bones[f"arm_Upper_{intent.side}"] if bone=="arm_Upper" else rig.pose.bones[bone]
        center = rig.matrix_world@anchor.head
        center.x = 0.
        site_z,site_angle,site_finger = SITE_OFFSETS.get((intent.region,intent.side),(0.,0.,None))
        center.z += dz+site_z+intent.height_offset_m
        if intent.region=="rear":
            # Offset each relaxed hand so the pads settle next to each other
            # near the lower back without requiring grip or finger interlock.
            center.x = sign*(.087 if bilateral else .069)
            if bilateral:
                center.z += sign*.013
        if intent.region=="across" and bilateral:
            center.z += .051 if sign==1 else -.068
        outward = Vector(((-sign if intent.region=="across" else sign)*azx,azy,0.)).normalized()
        outward.rotate(Quaternion((0,0,1),radians(sign*(site_angle+intent.azimuth_offset_deg))))
        hits = []
        for name,surface in self.surfaces.items():
            candidate = surface.cast(center,outward)
            if candidate:
                hits.append((name,*candidate))
        if not hits:
            return None
        name, loc, normal = max(hits,key=lambda row:(row[1]-center).dot(outward))
        # Averaging close rays downweights individual pleat and trim normals
        # while the center and clearance stay tied to the actual outer mesh.
        sideward = Vector((outward.y,-outward.x,0.))
        near = []
        surface = self.surfaces[name]
        for shift_x,shift_z in product((-.010,0.,.010),repeat=2):
            cand = surface.cast(center+sideward*shift_x+Vector((0,0,shift_z)),outward)
            if cand and (cand[0]-loc).length<.045 and cand[1].dot(outward)>.45:
                near.append(cand[1])
        smooth = sum(near,normal.copy()).normalized()
        normal = (smooth*.78+outward*.22).normalized()
        palm = Vector(intent.palm_direction) if intent.palm_direction is not None else -normal
        finger = tangent(Vector(intent.finger_direction or site_finger or (fx*sign,fy,fz)),palm)
        elbow = Vector(intent.elbow_direction or (ex*sign,ey,ez)).normalized()
        return SurfaceTarget(intent.side,intent.region,name,loc,normal,palm,finger,elbow,
                             curl if intent.curl is None else intent.curl)

    def align(self, arm, pose, target):
        limb = arm.limb
        hand_q = (axes(target.finger,target.palm) @ axes(limb.axis,limb.palm).transposed()).to_quaternion()
        forearm = arm.matrices(pose)[0][1]
        relative = Quaternion(limb.axis,radians(-limb.offset)) @ forearm.inverted() @ hand_q
        f = limb.axis.cross(limb.palm).normalized()
        d = limb.axis.cross(-limb.radial).normalized()
        z = f.cross(d)
        frame = Matrix((f,d,z)).transposed()
        angles = (frame.transposed() @ relative.to_matrix() @ frame).to_euler("XYZ")
        desired = bounded({"elbow":degrees(pose.flex),"twist":degrees(angles.z)*z.dot(limb.axis)*limb.pron_sign,
                           "wrist":degrees(angles.x),"dev":degrees(angles.y)})
        return replace(pose,twist=desired["twist"],wrist=desired["wrist"],deviation=desired["dev"],curl=target.curl)

    def palm_frame(self, side, pose):
        arm = self.arms[side]
        frames,pivots = arm.matrices(pose)
        q = frames[2]
        wrist = pivots[2]
        tf = arm.limb.rig.matrix_world
        q = tf.to_quaternion()@q
        return tf@wrist,q@arm.limb.axis,q@arm.limb.radial,q@arm.limb.palm

    def palm_samples(self, motion):
        data = motion.body.data
        data.calc_loop_triangles()
        bind = data.shape_keys.reference_key.data
        tree = BVHTree.FromPolygons([v.co for v in bind],[tuple(t.vertices) for t in data.loop_triangles],
                                    all_triangles=True)
        samples = {}
        for side,arm in self.arms.items():
            limb = arm.limb
            found = []
            for f,r in PAD_SAMPLES:
                start = limb.hand.bone.head_local+limb.axis*f+limb.radial*r+limb.palm*.055
                hit,n,_,dist = tree.ray_cast(start,-limb.palm,.08)
                if hit is None or n.dot(limb.palm)<.3 or not .002<.055-dist<.04:
                    raise ValueError("Unable to bind palm samples to the source skin")
                found.append((f,r,.055-dist))
            samples[side] = found
        return samples

    def probes(self, side, pose):
        """Skin envelope samples on the palm and finger chains, in world space."""
        wrist,finger,radial,palm = self.palm_frame(side,pose)
        arm = self.arms[side]
        points = [wrist+finger*f+radial*u+palm*v
                  for f,u,v in ((.015,0.,.016),(.038,0.,.019),(.050,0.,.014),
                                (.062,.019,.010),(.057,-.023,.013),(.062,-.014,-.010),
                                (.052,.020,-.010),(.035,.027,.012),(.039,-.029,.013),
                                (.045,0.,-.010),(.058,0.,-.010))]
        base = axes(finger,palm)@axes(arm.limb.axis,arm.limb.palm).transposed()
        for digit in ("thumb","index","middle","ring","little"):
            tip = None
            world_q = base.to_quaternion()
            for segment in range(1,4):
                name = f"{digit}{segment}_{side}"
                bone = self.motion.bones[name]
                # World parent rotation and local bind landmarks match the
                # existing Motion.hand_angles curl controls.
                if tip is None:
                    tip = wrist+world_q@(bone.bone.head_local-arm.limb.hand.bone.head_local)
                config = (0,0,0) if digit=="thumb" else (63,76,48)
                bq = bone.bone.matrix_local.to_quaternion()
                bend = bq@self.motion.axes[name][0]
                world_q = world_q @ Quaternion(bend,radians(config[segment-1]*pose.curl))
                delta = world_q@(bone.bone.tail_local-bone.bone.head_local)
                points.append(tip+delta*.60+world_q@arm.limb.palm*.005)
                tip += delta
            points.append(tip)
        return points

    def covering_probes(self, side, pose):
        arm = self.arms[side]
        q,pivots = arm.matrices(pose)
        tf = arm.limb.rig.matrix_world
        skin = self.probes(side,pose)
        for part,position,count,radius in ((0,pivots[0],4,.025),(1,pivots[1],5,.020)):
            direction = arm.original_upper if part==0 else arm.limb.axis*arm.limb.length
            for t in np.linspace(.56 if part==0 else .12,1.,count):
                center = position+q[part]@(direction*t)
                for phase in range(6):
                    radial = Quaternion(direction,radians(phase*60))@arm.limb.radial
                    skin.append(tf@(center+q[part]@(radial*radius)))
        return skin

    def static_clear(self, poses):
        points = self.centers(poses)
        if self.refined.sweep(points,points,margin=.001) is not None:
            return False
        previous,retreat = self.current,self.retreat
        try:
            self.display(poses)
            return not any(self.mesh_check.collisions().values())
        finally:
            self.display(previous)
            self.retreat = retreat

    def refinement(self, a,b):
        for side,p,q in zip(SIDES,a,b):
            if p is q or p.span(q)<1e-7:
                continue
            # The compact skin cover limits exact tests to the distal hand.
            # Broad limb and relative-motion sweeps run independently.
            previous = self.covering_probes(side,p)
            following = self.covering_probes(side,q)
            for surface in self.surfaces.values():
                for x,y in zip(previous,following):
                    block = surface.sweep_point(x,y)
                    if block:
                        t,loc,n = block
                        return Hit(side,"hand",surface.name,surface.name,t,tuple(loc),0.,tuple(n))
        return None

    def segment(self, start,end,handling):
        if not self.modeled_route:
            return super().segment(start,end,handling)
        from math import ceil
        limit = radians(3.)
        count = max(1,ceil(max(a.span(b) for a,b in zip(start,end))/limit))
        samples = [start]
        centers = self.centers(start)
        for i in range(1,count+1):
            pose = tuple(a.mix(b,i/count) for a,b in zip(start,end))
            ending = self.centers(pose)
            hit = self.refined.sweep(centers,ending,margin=.0015) if handling else None
            if hit is None and handling:
                hit = self.refinement(samples[-1],pose)
            if hit:
                return samples,hit,False
            samples.append(pose)
            centers = ending
        return samples,None,True

    def evaluate_pose(self, side, pose, target, digits=True):
        wrist,finger,radial,palm = self.palm_frame(side,pose)
        pads = [wrist+finger*f+radial*r+palm*h for f,r,h in self.pads[side]]
        pad = pads[0]
        surface = self.surfaces[target.surface]
        gaps = [surface.pad_distance(p,target.normal) for p in pads]
        fingers = self.probes(side,pose)[11:] if digits else ()
        digit_gaps = [surface.pad_distance(p,target.normal) for p in fingers]
        gap = gaps[0]
        near = sum(x is not None and -.001<=x<=PALM_PATCH_LIMIT_M for x in gaps)
        clearance = min((x for x in gaps if x is not None),default=.09)
        tangent_error = ((pad-target.location)-target.normal*(pad-target.location).dot(target.normal)).length
        angles = (degrees(palm.angle(target.palm)),degrees(finger.angle(target.finger)))
        elbow = self.arms[side].matrices(pose)[1][1]
        return {"surface":target.surface,"location_m":tuple(target.location),"palm_m":tuple(pad),
                "palm_gap_mm":None if gap is None else gap*1000,"patch_depth_mm":max(0.,-clearance*1000),
                "patch_points_near":near,"finger_probe_gaps_mm":[None if x is None else x*1000 for x in digit_gaps],
                "palm_angle_deg":angles[0],"finger_angle_deg":angles[1],"surface_error_mm":tangent_error*1000,
                "wrist_m":tuple(wrist),"elbow_m":tuple(elbow),**pose.angles(),
                "target_wrist_error_mm":(wrist-(target.location+target.normal*SURFACE_GAP_M
                    -target.finger*PALM_CENTER-target.palm*self.pads[side][0][2])).length*1000}

    @staticmethod
    def achieved(target, evidence):
        gap = evidence["palm_gap_mm"]
        limit = {"across":32.,"rear":54.}.get(target.region,10.)
        return (gap is not None and -1.<=gap<=limit and evidence["patch_depth_mm"]<=1. and
                max(evidence["palm_angle_deg"],evidence["finger_angle_deg"])<=ORIENTATION_LIMIT_DEG and
                evidence["surface_error_mm"]<=23. and (target.region in ("across","rear") or evidence["patch_points_near"]>=2))

    def candidates(self, target, start):
        arm = self.arms[target.side]
        h = self.pads[target.side][0][2]
        center = target.location+target.normal*SURFACE_GAP_M
        candidates = []
        rad = target.palm.cross(target.finger).normalized()
        swivels = (0.,18.,-18.,36.,-36.,60.,-60.,88.,-88.,120.,-120.,151.,-151.)
        planes = (0.,8.,16.,22.,-8.,-16.)
        aims = [(t,0.) for t in planes]+[(t,r) for t,r in product((0.,10.,18.),(-12.,12.))]
        for tilt,roll in aims:
            q = Quaternion(rad,radians(tilt)) @ Quaternion(target.finger,radians(roll))
            aim = replace(target,palm=q@target.palm,finger=q@target.finger)
            base = center-aim.finger*PALM_CENTER-aim.palm*h
            ray = (base-arm.shoulder).normalized()
            gaps = (.0,.004,.007,.009,.013,.020,.031,.044) if target.region!="rear" else (.006,.013,.021,.029,.038,.049,.060)
            for distance,swivel in product(gaps,swivels):
                pole = Quaternion(ray,radians(swivel))@target.elbow
                raw = arm.solve(base+target.normal*distance,pole_hint=pole)
                if raw is None:
                    continue
                pose = self.align(arm,raw,aim)
                e = self.evaluate_pose(target.side,pose,target,digits=False)
                gap = e["palm_gap_mm"]
                if gap is None or e["patch_depth_mm"]>2.:
                    continue
                score = (not self.achieved(target,e),max(0.,gap-2)*.74+e["surface_error_mm"]*.7+
                         (e["palm_angle_deg"]+e["finger_angle_deg"])*.43+abs(swivel)*.072+
                         (abs(tilt)+abs(roll))*.12+abs(pose.wrist)*.045+abs(pose.deviation)*.11+pose.span(start)*1.4)
                if target.region=="rear":
                    lowering = max(0.,e["elbow_m"][2]-float(arm.shoulder.z)+.15)*90
                    score = (score[0],score[1]+lowering)
                candidates.append((score,pose,e))
        candidates.sort(key=lambda x:x[0])
        return candidates

    def pick_safe(self, side, initial, candidates, handling):
        if not handling:
            return candidates[:10]
        index = SIDES.index(side)
        previous,retreat = self.current,self.retreat
        selected = []
        seen = set()
        # Keep several distinct safe endpoints for paired/staggered planning.
        # Search limits bound time and leave late candidates visible as unresolved.
        try:
            for score,pose,evidence in candidates[:135]:
                elbow = evidence["elbow_m"]
                rough = tuple(round(x/.016) for x in elbow)+(round(evidence["palm_gap_mm"]/5),round(pose.wrist/10))
                if rough in seen:
                    continue
                seen.add(rough)
                trial = list(initial)
                trial[index] = pose
                centers = self.centers(trial)
                if self.refined.sweep(centers,centers,margin=.001):
                    continue
                self.display(trial)
                if not any(self.mesh_check.collisions().values()):
                    selected.append((score,pose,evidence))
                    if len(selected)>=6:
                        break
            return selected
        finally:
            self.display(previous)
            self.retreat = retreat
    def screen_path(self, frames):
        previous,retreat = self.current,self.retreat
        try:
            # Check exact evaluated triangles at every stored route checkpoint.
            # The swept probes still run between the checkpoints.
            for i,poses in enumerate(frames):
                self.display(poses)
                collisions = self.mesh_check.collisions()
                for label,count in collisions.items():
                    if count:
                        side = label[0] if ":" in label else "L"
                        location = self.arms[side].wrist(poses[SIDES.index(side)])
                        return Hit(side,"evaluated skin",label,"mesh intersection",i/max(1,len(frames)-1),
                                   tuple(location),0.,(0.,0.,0.))
            return None
        finally:
            self.display(previous)
            self.retreat = retreat

    def alternating_reach(self, intents, handling):
        # One arm crosses at a time. The first returns along its swept and
        # evaluated approach before the opposite hand starts.
        start = self.current
        plans = []
        targets = {}
        evidence = {}
        for side in SIDES:
            intent = next(i for i in intents if i.side==side)
            route = self.plan_intents((intent,),handling)
            targets.update(self.last_targets)
            evidence.update(self.last_anatomy)
            if route.status not in ("ANATOMICAL CONTACT","ANATOMICAL REACH","UNGUARDED COMPARISON"):
                self.last_targets = targets
                self.last_anatomy = {}
                return Route([start],"UNREACHABLE",route.hit,False,{}, {},sum(p.runtime_ms for p in plans)+route.runtime_ms,
                             "alternating",())
            plans.append(route)
        first, second = plans
        apex = len(first.poses)-1
        # Preserve the reversal endpoints and both leg transitions for easing.
        stops = (*first.stops,*(2*apex-i for i in reversed((0,*first.stops[:-1]))),
                 *(2*apex+i for i in second.stops))
        frames = first.poses + list(reversed(first.poses[:-1])) + second.poses[1:]
        self.last_targets = targets
        self.last_anatomy = evidence
        return Route(frames,"ALTERNATING REACH" if handling else "UNGUARDED COMPARISON",first.hit or second.hit,True,
                     {**first.contacts,**second.contacts},{**first.errors_mm,**second.errors_mm},
                     first.runtime_ms+second.runtime_ms,"alternating",stops,{"L":apex,"R":len(frames)-1})

    def plan_intents(self, intents, handling=True):
        clock = perf_counter()
        intents = tuple(intents)
        if {intent.side for intent in intents}==set(SIDES) and len(intents)==2 and all(i.region=="across" for i in intents):
            return self.alternating_reach(intents,handling)
        self.last_targets = {i.side:t for i in intents if (t:=self.resolve(i,len(intents)==2)) is not None}
        self.last_anatomy = {}
        if len(self.last_targets)!=len(intents) or len(set(i.side for i in intents))!=len(intents):
            return Route([self.current],"SURFACE UNAVAILABLE",None,False,{}, {},0.,"anatomical",())
        self.modeled_route = True
        initial = self.current
        first_hit = None
        mesh_trials = 0
        goals = {}
        try:
            for side,t in self.last_targets.items():
                index = SIDES.index(side)
                options = self.candidates(t,initial[index])
                goals[side] = self.pick_safe(side,initial,options,handling)
            if any(not options for options in goals.values()):
                return Route([initial],"UNREACHABLE",None,False,{}, {},(perf_counter()-clock)*1000,"anatomical",())
            candidates = sorted(product(*(goals[s] if s in goals else [((False,0.),initial[i],None)]
                                          for i,s in enumerate(SIDES))),
                                key=lambda row:(sum(x[0][0] for x in row),sum(x[0][1] for x in row)))
            for pair in candidates[:26]:
                final = tuple(x[1] for x in pair)
                feedback = {s:self.evaluate_pose(s,entry[1],self.last_targets[s]) for s,entry in zip(SIDES,pair) if s in goals}
                if handling and not self.static_clear(final):
                    continue
                for path,label in self.approaches(initial,final):
                    frames,hit,done,stops = self.evaluate(initial,path,handling)
                    if hit and first_hit is None:
                        first_hit=hit
                    if done:
                        if handling:
                            mesh_trials += 1
                            exact_hit = self.screen_path(frames)
                            if exact_hit:
                                first_hit = exact_hit
                                if mesh_trials>=9:
                                    return Route([initial],"UNREACHABLE",first_hit,False,{}, {},
                                                 (perf_counter()-clock)*1000,"anatomical",())
                                continue
                        if not handling:
                            return self.result(frames,stops,label,feedback,first_hit,clock,"UNGUARDED COMPARISON")
                        if all(self.achieved(self.last_targets[s],e) for s,e in feedback.items()):
                            status = "ANATOMICAL CONTACT" if all(e["palm_gap_mm"]<=10. for e in feedback.values()) else "ANATOMICAL REACH"
                            return self.result(frames,stops,label,feedback,first_hit,clock,status)
                        return self.result(frames,stops,label,feedback,first_hit,clock,"POSE INCOMPLETE")
            return Route([initial],"UNREACHABLE",first_hit,False,{}, {},(perf_counter()-clock)*1000,"anatomical",())
        finally:
            self.modeled_route = False

    def result(self, frames, stops,label,feedback,hit,clock,status):
        self.last_anatomy = feedback
        contacts = {}
        errors = {}
        for side,value in feedback.items():
            errors[side] = round(value["target_wrist_error_mm"],2)
            if self.achieved(self.last_targets[side],value) and value["palm_gap_mm"]<=10.:
                contacts[side] = (value["palm_gap_mm"]/1000.,
                                  self.last_targets[side].surface,value["location_m"])
        return Route(frames,status,hit,label!="direct",contacts,errors,(perf_counter()-clock)*1000,label,stops)

    def exterior_waypoint(self, side, policy):
        reach,fore,rise,pole = policy
        arm = self.arms[side]
        z = self.last_targets[side].location.z+rise
        return arm.solve((arm.sign*reach,fore,max(1.025,z)),pole_index=pole)

    def approaches(self, start, final):
        yield [final],"direct"
        if self.retreat:
            yield [*self.retreat,final],"reverse approach"
        paths = ((.30,.13,-.11,2),(.29,.19,-.07,2),(.28,-.20,-.08,1),
                 (.35,.10,-.035,0),(.29,-.27,-.025,5),(.32,.19,.064,2))
        for policy in paths:
            path = tuple(self.exterior_waypoint(s,policy) if s in self.last_targets else p
                         for s,p in zip(SIDES,start))
            if all(p is not None for p in path):
                yield [path,final],"exterior waypoint"
        if len(self.last_targets)==2:
            yield [(final[0],start[1]),final],"left first"
            yield [(start[0],final[1]),final],"right first"
            for i in range(2):
                j=1-i
                for policy in paths[:3]:
                    mid_i=self.exterior_waypoint(SIDES[i],policy)
                    mid_j=self.exterior_waypoint(SIDES[j],policy)
                    if mid_i is None or mid_j is None:
                        continue
                    a=list(start); a[i]=mid_i
                    b=list(start); b[i]=final[i]
                    c=list(final); c[j]=mid_j
                    yield [tuple(a),tuple(b),tuple(c),final],"staggered exterior"
