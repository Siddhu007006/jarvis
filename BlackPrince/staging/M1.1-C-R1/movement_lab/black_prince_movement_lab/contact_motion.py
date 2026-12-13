"""Bind swept proxies and collision-aware wrist commands to the existing rig."""
from dataclasses import dataclass, field
from itertools import pairwise
from math import acos, ceil, cos, radians, sin, sqrt
from time import perf_counter

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

from .collision import Collider, SIDES, section
from .distal import DistalController, Limb
from .distal_contract import LIMITS, NEUTRAL, bounded
from .motor_contract import Command, DIGITS

STEP = radians(3.5)
# For one slerp, chord error <= r*(1-cos(theta/2)). Two nested
# rotations and their cross term are bounded here using total limb reach.
ARC_BOUND = .001
REACH_TOLERANCE = .006
DOWN = Vector((0, 0, -1))
POSES = {
    "hips": ("Hands on hips", (.203, -.035, 1.135), "skirt"),
    "rear": ("Behind the back", (.144, .171, 1.137), ""),
    "rest": ("Arms beside body", (.306, -.061, 1.011), ""),
    "across": ("Reach across torso", (.035, -.310, 1.340), ""),
    "skirt": ("Hands against skirt", (.244, -.113, 1.042), "skirt"),
    "waist": ("Reach near waist", (.159, -.145, 1.125), ""),
    "pelvis": ("Reach near pelvis", (.226, -.156, 1.004), "skirt"),
    "skirt_probe": ("Skirt penetration probe", (.148, -.075, 1.010), ""),
    "hip_probe": ("Hip penetration probe", (.092, -.026, 1.044), ""),
    "rear_probe": ("Rear penetration probe", (.085, .062, 1.070), ""),
}


def preset(key, sides):
    _, (x,y,z), surface = POSES[key]
    return Command(wrist_targets={side: ((x if side=="L" else -x),y,z) for side in sides}), {
        side:surface for side in sides if surface}


def tri_sample(obj, allowed):
    """Use evaluated triangles of the surface selected by vertex-group semantics."""
    src = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    data = src.data
    if len(data.vertices) != len(obj.data.vertices):
        raise ValueError(f"{obj.name} evaluated topology differs from proxy binding")
    data.calc_loop_triangles()
    tri = np.asarray([tuple(t.vertices) for t in data.loop_triangles])
    world = np.asarray([tuple(src.matrix_world@v.co) for v in data.vertices])
    group_ids = {g.index for g in obj.vertex_groups if allowed(g.name)}
    mask = np.array([sum(g.weight for g in v.groups if g.group in group_ids)>=.45 for v in obj.data.vertices])
    return world[tri[np.sum(mask[tri],axis=1)>=2]]


def slab_points(tri, low, high, ymin=-1., ymax=1.):
    """Clip surface triangles at slab borders before building a conservative envelope."""
    bounds = ((2,low,True),(2,high,False),(1,ymin,True),(1,ymax,False))
    live = np.ones(len(tri),dtype=bool)
    for axis, value, above in bounds:
        live &= (tri[:,:,axis].max(axis=1)>=value if above else tri[:,:,axis].min(axis=1)<=value)
    tri = tri[live]
    for axis, value, above in bounds:
        verts = tri.reshape(-1,3)
        # Include exact triangle/plane edge intersections, also for triangles
        # that are too large to have vertices inside the thin slab.
        a, b = tri, np.roll(tri,-1,axis=1)
        crosses = (a[:,:,axis]<value)!=(b[:,:,axis]<value)
        a,b = a[crosses],b[crosses]
        cuts = a+(b-a)*((value-a[:,axis])/(b[:,axis]-a[:,axis]))[:,None]
        valid = verts[:,axis]>=value if above else verts[:,axis]<=value
        verts = np.r_[verts[valid], cuts]
        # The independent half-space clips below preserve extrema even at the
        # front/rear split. Empty extrema are handled by the caller.
        if axis == 2:
            if above:
                floor = verts
            else:
                zs = np.r_[floor[floor[:,2]<=high+1e-8],verts[verts[:,2]>=low-1e-8]]
    return zs[(zs[:,1]>=ymin-1e-8)&(zs[:,1]<=ymax+1e-8),:2]


def model_solids(motion):
    body = tri_sample(motion.body, lambda name: name in ("hips","spine","chest","root","neck") or
                      name.startswith(("breasts","leg_Upper","shoulder")))
    fabric = tri_sample(motion.cloth, lambda name: name.startswith(("skirt","hips","spine","chest","breasts","chestribbon")))
    pieces = []
    for label, category, source, low, high, y0,y1 in (
        ("pelvis","body",body,.81,.99,-1.,1.),
        ("hip","body",body,.99,1.097,-1.,.037),
        ("rear","rear",body,.97,1.151,.037,1.),
        ("waist","body",body,1.097,1.187,-1.,1.),
        ("abdomen","body",body,1.187,1.257,-1.,1.),
        ("chest","body",body,1.257,1.388,-1.,1.),
        ("shoulder-girdle","body",body,1.388,1.443,-1.,1.),
        ("skirt","skirt",fabric,.812,1.124,-1.,1.),
        ("bodice","bodice",fabric,1.124,1.430,-1.,1.),
    ):
        edges = np.linspace(low,high,ceil((high-low)/.044)+1)
        for index,(floor,ceiling) in enumerate(pairwise(edges)):
            points = slab_points(source,floor,ceiling,y0,y1)
            if len(points)<3:
                continue
            # A twelve-plane support polygon bounds every selected point. It
            # avoids a large array of near-duplicate edge normals from pleats.
            phases = np.arange(12)*np.pi/6
            axes = np.column_stack((np.cos(phases), np.sin(phases)))
            support = np.max(points@axes.T,axis=0)+.001
            poly = [np.linalg.solve(np.vstack((axes[i-1],axes[i])), [support[i-1],support[i]]) for i in range(12)]
            pieces.append(section(f"{label}/{index+1}",category,poly,floor,ceiling))
    return pieces


@dataclass(frozen=True)
class Pose:
    upper: Quaternion
    flex: float
    twist: float = 0.
    wrist: float = 0.
    deviation: float = 0.
    curl: float = 0.

    def mix(self, other, t):
        return Pose(self.upper.slerp(other.upper,t),self.flex+(other.flex-self.flex)*t,
                    self.twist+(other.twist-self.twist)*t,self.wrist+(other.wrist-self.wrist)*t,
                    self.deviation+(other.deviation-self.deviation)*t,self.curl+(other.curl-self.curl)*t)

    def span(self, other):
        dot = min(1.,abs(self.upper.dot(other.upper)))
        return max(2*acos(dot),abs(self.flex-other.flex),radians(abs(self.twist-other.twist)),
                   radians(abs(self.wrist-other.wrist)),radians(abs(self.deviation-other.deviation)),
                   radians(76*abs(self.curl-other.curl)))

    def angles(self):
        return {"elbow":float(np.degrees(self.flex)),"twist":self.twist,"wrist":self.wrist,"dev":self.deviation}


def basis(axis, hinge):
    return Matrix((axis,hinge,axis.cross(hinge))).transposed()


class Arm:
    def __init__(self,motion,side):
        self.limb = Limb(motion,side)
        limb = self.limb
        self.sign = 1 if side=="L" else -1
        self.rest = limb.upper.bone.matrix_local.to_quaternion()
        self.parent = limb.upper.parent.matrix.to_quaternion() @ limb.upper.parent.bone.matrix_local.to_quaternion().inverted()
        self.shoulder = limb.upper.head.copy()
        self.original_upper = (limb.lower.bone.head_local-limb.upper.bone.head_local)
        self.length = self.original_upper.length
        self.frame = basis(self.original_upper.normalized(),limb.hinge)
        self.offsets = []
        self.members, self.radii = [], []
        for fraction in (.32,.45,.58,.71,.84,1.):
            self._add("upper root" if fraction<.55 else "upper", .028 if fraction<.84 else .024, self.original_upper*fraction)
        for fraction in (.14,.28,.42,.56,.70,.84,1.):
            self._add("forearm", .026-.011*fraction, limb.axis*(limb.length*fraction))
        for forward,width,radius in ((.022,0,.021),(.043,.013,.022),(.043,-.013,.022),(.067,.018,.020),(.067,-.018,.020)):
            self._add("palm",radius,limb.axis*forward+limb.radial*width)
        for digit in DIGITS:
            for joint in (2,3):
                db = limb.rig.data.bones[f"{digit}{joint}_{side}"]
                offset = db.head_local.lerp(db.tail_local,.64)-limb.hand.bone.head_local
                self._add("digit "+digit, .011 if digit=="thumb" else .010, offset)

    def _add(self, part, radius, offset):
        self.members.append(part)
        self.radii.append(radius)
        self.offsets.append(offset)

    def actual_pose(self, distal_angles):
        return Pose(self.limb.bend_world().to_quaternion(),radians(distal_angles["elbow"]),distal_angles["twist"])

    def solve(self, world, pole_index=0, twist=0., pole_hint=None):
        goal = self.limb.rig.matrix_world.inverted() @ Vector(world)-self.shoulder
        near = sqrt(self.length**2+self.limb.length**2 + 2*self.length*self.limb.length*cos(radians(LIMITS["elbow"][1])))
        length = min(self.length+self.limb.length-.0008,max(near+.0008,goal.length))
        direction = goal.normalized() if goal.length>1e-7 else DOWN
        hints = ((.88,.16,-1.),(1.,-.67,-.50),(1.,.75,-.50),(.35,-1.,-.20),(.30,1.,-.38),(.25,-1.,.25),(.35,-1.,.72),(.65,-1.,.40))
        x,y,z = hints[pole_index]
        anchor = Vector((self.sign*x,y,z)) if pole_hint is None else Vector(pole_hint)
        pole = anchor-direction*anchor.dot(direction)
        if pole.length < 1e-5:
            pole = direction.cross(Vector((0,1,0)))
        pole.normalize()
        along = (self.length**2+length**2-self.limb.length**2)/(2*length)
        upper = direction*along+pole*sqrt(max(0.,self.length**2-along**2))
        lower = direction*length-upper
        axis = upper.normalized()
        # Keep this contact controller out of the deferred high-elevation regime.
        if axis.dot(DOWN)<cos(radians(125)):
            return None
        forearm = lower.normalized()
        hinge = axis.cross(forearm).normalized()
        rot = (basis(axis,hinge) @ self.frame.transposed()).to_quaternion()
        return Pose(rot,axis.angle(forearm),twist)

    def matrices(self, pose):
        q = pose.upper
        forearm = q @ Quaternion(self.limb.hinge,pose.flex)
        hand = (forearm @ Quaternion(self.limb.axis,radians(self.limb.axial(pose.angles())))
                @ self.limb.wrist_local(pose.angles()))
        elbow = self.shoulder+q@self.original_upper
        wrist = elbow+forearm@(self.limb.axis*self.limb.length)
        return (q,forearm,hand),(self.shoulder,elbow,wrist)

    def points(self, pose):
        frames, pivots = self.matrices(pose)
        world = self.limb.rig.matrix_world
        output = []
        for k, offset in enumerate(self.offsets):
            index = 0 if k<6 else 1 if k<13 else 2
            output.append(tuple(world@(pivots[index]+frames[index]@offset)))
        return output

    def wrist(self, pose):
        return np.asarray(self.limb.rig.matrix_world@self.matrices(pose)[1][2])

    def apply(self, pose):
        self.limb.upper.rotation_quaternion = self.rest.inverted()@self.parent.inverted()@pose.upper@self.rest
        self.limb.pose(pose.angles())


@dataclass
class Route:
    poses: list
    status: str
    hit: object
    adjusted: bool
    contacts: dict
    errors_mm: dict
    runtime_ms: float
    policy: str
    stops: tuple
    witness: dict = field(default_factory=dict)

    def index_at(self, fraction):
        """Ease into and out of route corners inside already certified arcs."""
        if len(self.poses)==1 or fraction>=1.:
            return float(len(self.poses)-1)
        progress = max(0.,fraction)*(len(self.poses)-1)
        lo,hi = next((a,b) for a,b in pairwise((0,*self.stops)) if a<=progress<b)
        phase = (progress-lo)/(hi-lo)
        return lo+phase*phase*(3-2*phase)*(hi-lo)

    def pose_at(self, fraction):
        value = self.index_at(fraction)
        index = int(value)
        if index==len(self.poses)-1:
            return self.poses[-1]
        return tuple(a.mix(b,value-index) for a,b in zip(self.poses[index],self.poses[index+1]))


class ContactController:
    """A bounded, deterministic wrist-command planner for the existing body interface."""
    def __init__(self,motion):
        self.motion = motion
        self.arms = {s:Arm(motion,s) for s in SIDES}
        self.seed = tuple(self.arms[s].actual_pose(NEUTRAL) for s in SIDES)
        self.solids = model_solids(motion)
        arm = self.arms["L"]
        adjacent = [(side,"upper root",solid.name) for side in SIDES for solid in self.solids
                    if solid.name.startswith(("shoulder","chest"))]
        self.collider = Collider(self.solids,arm.radii,arm.members,adjacent)
        self.current = self.seed
        self.retreat = ()
        self.stationary = {name:bone.matrix_basis.copy() for name,bone in motion.bones.items()
                           if not name.startswith(("arm_Upper_","arm_Lower_","arm_LowerS_","hand_"))}
        self.distal = DistalController(motion)

    def display(self, poses):
        for name, value in self.stationary.items():
            self.motion.bones[name].matrix_basis = value
        for side, pose in zip(SIDES,poses):
            self.arms[side].apply(pose)
        self.motion.close_armholes()
        self.distal.execute(Command(joints={s:p.angles() for s,p in zip(SIDES,poses)}))
        self.current = poses
        self.retreat = ()

    def follow(self, route, fraction=1.):
        self.display(route.pose_at(fraction))
        if route.policy!="comparison":
            at = route.index_at(fraction)
            passed = [i for i in (0,*route.stops) if i<at-1e-6]
            self.retreat = tuple(route.poses[i] for i in reversed(passed[-2:]))

    def centers(self, poses):
        return np.asarray([self.arms[s].points(p) for s,p in zip(SIDES,poses)])

    def segment(self, start, end, handling):
        steps = max(1,ceil(max(a.span(b) for a,b in zip(start,end))/STEP))
        frames = [start]
        last = self.centers(start)
        for index in range(1,steps+1):
            next_pose = tuple(a.mix(b,index/steps) for a,b in zip(start,end))
            centers = self.centers(next_pose)
            hit = self.collider.sweep(last,centers,margin=ARC_BOUND)
            if hit and handling:
                # Keep the closest safe point on the blocked arc. The bounded
                # search rechecks the sweep and never skips across the blocker.
                previous = frames[-1]
                low, high = 0., 1.
                for _ in range(6):
                    fraction = (low+high)*.5
                    mid = tuple(a.mix(b,fraction) for a,b in zip(previous,next_pose))
                    if self.collider.sweep(last,self.centers(mid),margin=ARC_BOUND):
                        high = fraction
                    else:
                        low = fraction
                if low>0.:
                    frames.append(tuple(a.mix(b,low) for a,b in zip(previous,next_pose)))
                return frames, hit, False
            frames.append(next_pose)
            last = centers
        return frames, None, True

    def evaluate(self, start, legs, handling=True):
        frames = [start]
        stops = []
        for end in legs:
            samples,hit,done = self.segment(frames[-1],end,handling)
            frames.extend(samples[1:])
            if len(samples)>1:
                stops.append(len(frames)-1)
            if not done:
                return frames,hit,False,tuple(stops)
        return frames,None,True,tuple(stops)

    def goals(self, start, targets, pole):
        return tuple(self.arms[s].solve(targets[s],pole) if s in targets else p for s,p in zip(SIDES,start))

    def plan(self, command, *, contacts=None, handling=True):
        if not isinstance(command,Command) or command.joints or command.grips or command.pinches or command.bilateral_contact!="none":
            raise ValueError("Collision planning accepts body Command wrist targets only")
        now = perf_counter()
        targets = command.wrist_targets
        expected = contacts or {}
        start = self.current
        marker = None
        best = [start]
        best_key = (len(expected)+1,float("inf"))
        policy = "direct"
        first_hit = None
        complete = False
        selected_stops = ()

        def score(frames):
            pose = frames[-1]
            errors = {s:float(np.linalg.norm(self.arms[s].wrist(pose[SIDES.index(s)])-xyz)) for s,xyz in targets.items()}
            center = self.centers(pose)
            touched = {s:c for s,label in expected.items() if (c:=self.collider.contact(center,s,label))}
            return (len(expected)-len(touched),sum(errors.values())),errors,touched

        def trial(waypoints, variant):
            nonlocal best,best_key,marker,policy,first_hit,complete,selected_stops
            if any(any(p is None for p in leg) for leg in waypoints):
                return False
            frames, hit, done, stops = self.evaluate(start, waypoints, handling)
            if hit is not None and first_hit is None:
                first_hit = hit
            quality,errors,touched = score(frames)
            if quality<best_key:
                best,best_key,marker,policy,complete,selected_stops = frames,quality,hit,variant,done,stops
            if done and (not handling or len(touched)==len(expected) and max(errors.values(),default=0)<REACH_TOLERANCE):
                best,best_key,marker,policy,complete,selected_stops = frames,quality,hit,variant,done,stops
                return True
            return handling and bool(expected) and len(touched)==len(expected) and max(errors.values(),default=0)<.055

        initial = self.goals(start,targets,0)
        if not handling and all(p is not None for p in initial):
            trial([initial],"comparison")
            # In comparison mode still report the first swept crossing.
            for a,b in pairwise(best):
                first_hit = self.collider.sweep(self.centers(a),self.centers(b),margin=ARC_BOUND)
                if first_hit:
                    break
        elif not (trial([initial],"direct") or
                  self.retreat and trial([*self.retreat,initial],"reverse approach")):
            # Try a different natural elbow plane and a bounded set of
            # waypoint families. Never run a search in an unbounded loop.
            for pole in range(1,8):
                if trial([self.goals(start,targets,pole)],"elbow redirection"):
                    break
            else:
                for outward, y, raise_by, pole in ((.34,-.21,.04,0),(.36,.13,.03,2),(.32,-.28,.10,1),
                                                     (.31,.21,.08,2),(.29,-.23,.0,3),(.19,-.33,.10,5),(.19,-.33,.05,6),(.19,-.33,.10,7)):
                    waypoint = {s: (self.arms[s].sign*outward,y,min(1.55,max(1.00,xyz[2]+raise_by))) for s,xyz in targets.items()}
                    if trial([self.goals(start,waypoint,pole),self.goals(start,targets,pole)],"clearance waypoint"):
                        break
                else:
                    if len(targets)==2 and all(p is not None for p in initial):
                        for index in range(2):
                            mixed = tuple(initial[i] if i==index else start[i] for i in range(2))
                            if trial([mixed,initial],"staggered bilateral"):
                                break
        _,errors,touched = score(best)
        final_error = max(errors.values(), default=0.)
        if not handling and first_hit is not None:
            status = "COMPARISON PENETRATION"
        elif expected and len(touched)==len(expected) and final_error<.055:
            status = "CONTACT"
        elif complete and final_error<REACH_TOLERANCE:
            status = "REACHED"
        elif first_hit is not None and len(best)>1:
            status = "LIMITED"
        else:
            status = "UNREACHABLE"
        return Route(best,status,first_hit or marker,policy not in ("direct","comparison") or status=="LIMITED",
                     touched,{k:round(v*1000,3) for k,v in errors.items()},(perf_counter()-now)*1000,policy,selected_stops)

