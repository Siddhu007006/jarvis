"""Multi-segment static wrapping objectives, separate from UES pose authority."""
from dataclasses import dataclass, replace
from math import cos, radians, sin

import numpy as np

from BlackPrince.arm22.profile import ArmMove, ElbowGoal
from BlackPrince.hand23.contact import (
    RADII, Primitive, closest_distance, fit, finger_setting, palm_orientation, proxy_pairs,
    segments, set_digit,
)
from BlackPrince.hand23.profile import DIGITS,FINGER_LIMITS,THUMB_LIMITS,HandGoal,curl
from BlackPrince.shoulder21.profile import ShoulderGoal, about
from BlackPrince.ues.anatomy import Transform,inverse,multiply,rotate,sub,vector
from BlackPrince.ues.motor import finite_between,shortest_rotation
from BlackPrince.ues1.kinematics import rotation_vector

PROXY_MARGIN_M=.0009
NEAR_M=.004
TICKS=np.linspace(0.,1.,7)
CONTACT_SAMPLES=np.array((.70,.67,.88))


@dataclass(frozen=True)
class ObjectGoal:
    kind: str
    radius_m: float
    half_length_m: float
    angle_deg: float=0.
    offset_m: float=0.

    def __post_init__(self):
        Primitive(self.kind,(0.,0.,0.),self.radius_m,self.half_length_m)
        finite_between(self.angle_deg,-45.,45.)
        finite_between(self.offset_m,-.025,.055)


@dataclass(frozen=True)
class Anchored:
    """Fixed rig-space reference plus geometry defined in its seating wrist."""
    shape: Primitive
    anchor: Transform

    def at(self,wrist):
        q=inverse(wrist.orientation_xyzw)
        center=rotate(q,sub(self.anchor.point(self.shape.center),wrist.position_m))
        orientation=multiply(q,multiply(self.anchor.orientation_xyzw,self.shape.orientation))
        return replace(self.shape,center=center,orientation=orientation)

    def wire(self):
        return {"schema":"mk37.ues2.grasp_fixture/1","shape":self.shape.wire(),
                "world_center_m":self.anchor.point(self.shape.center),
                "world_orientation_xyzw":multiply(self.anchor.orientation_xyzw,self.shape.orientation)}


def seat(frame,spec):
    # Place the inner object surface near the palmar body at the MCP row.
    # All shapes follow the same seating and signed-distance rules.
    center=np.asarray(frame.axis)*(frame.palm_length*.93+spec.offset_m)
    center+=np.asarray(frame.palmar)*(spec.radius_m+.010)
    center-=np.asarray(frame.radial)*.001
    align=shortest_rotation((0.,1.,0.),frame.radial)
    axis=multiply(about(frame.palmar,spec.angle_deg),align)
    return Primitive(spec.kind,tuple(float(v) for v in center),spec.radius_m,spec.half_length_m,axis)


def surface_ray(obj, origin, direction):
    if float(obj.distance(origin))>1e-8:
        raise ValueError("Surface ray origin must be inside the object")
    low,high=0.,2.*(obj.radius+obj.half_length)
    for _ in range(19):
        mid=(low+high)*.5
        if obj.distance(origin+direction*mid)<=0.:
            low=mid
        else:
            high=mid
    return origin+direction*high


def lane(obj,base,axis):
    center=np.array(obj.center)
    lateral=float((base-center)@axis)
    scale=1.
    for _ in range(12):
        candidate=center+axis*(lateral*scale)
        if float(obj.distance(candidate))<-.001:
            return candidate
        scale*=.74
    return center


def wrap_targets(frame, pose, digit, obj):
    rad,front,palm=map(np.array,(frame.radial,frame.axis,frame.palmar))
    # Select the finger lane from its metacarpal and intersect a three-point
    # continuously curved approach with the actual shape, including rotated faces.
    root=np.array(frame.chain(digit,pose)[0].position_m)
    inner=lane(obj,root,rad)
    if digit=="thumb":
        basis=((-front*.82+rad*.73-palm*.24),(-front*.91+rad*.51+palm*.22),
               (-front*.89+rad*.27+palm*.51))
    else:
        basis=tuple(front*sin(radians(a))-palm*cos(radians(a)) for a in (54.,98.,142.))
    points=[]
    for direction in basis:
        unit=direction/np.linalg.norm(direction)
        on_surface=surface_ray(obj,inner,unit)
        normal=obj.normal(on_surface)
        points.append(on_surface+normal*(RADII[digit]+PROXY_MARGIN_M))
    return np.asarray(points)


def sample_segments(frame,pose,digit):
    a,b=segments(frame,pose,digit)
    diff=b-a
    return a,b,a[:,None,:]+diff[:,None,:]*TICKS[None,:,None]


def fit_digit(frame,pose,digit,obj,others,*,skin_fit=None):
    target=wrap_targets(frame,pose,digit,obj)
    radii=RADII[digit]
    previous=np.asarray(finger_setting(pose,digit))
    limits=THUMB_LIMITS if digit=="thumb" else FINGER_LIMITS
    estimate=skin_fit.prepare(digit,pose) if skin_fit is not None else None
    def residual(values):
        candidate=set_digit(pose,digit,values)
        a,b,points=sample_segments(frame,candidate,digit)
        samples=a+(b-a)*CONTACT_SAMPLES[:,None]
        pen=np.maximum(0.,radii+PROXY_MARGIN_M-obj.distance(points))
        # Guard inter-digit crossings with sampled distances to the other shafts.
        if len(others):
            aa,bb,clearance=others
            v=bb-aa
            u=(points.reshape(-1,3)[:,None,:]-aa[None,:,:])
            fraction=np.clip(np.einsum("vki,ki->vk",u,v)/np.sum(v*v,axis=1)[None,:],0.,1.)
            dist=np.linalg.norm(u-fraction[:,:,None]*v[None,:,:],axis=2)
            overlap=np.maximum(0.,clearance[None,:]-dist)
            blockers=2.2*overlap.max(axis=1)
        else:
            blockers=np.zeros(0)
        skin=np.maximum(0.,.0005-obj.distance(estimate(candidate))) if estimate else np.zeros(0)
        # Soften the tie between an ideal target and a bounded anatomical fit.
        return np.concatenate((((samples-target)*np.array((.66,.77,1.))[:,None]).ravel(),
                               4.*pen.ravel(),blockers,7.8*skin,(values-previous)*.00012))
    x,_=fit(residual,previous,limits,budget=19)
    return set_digit(pose,digit,x)


def palm_samples(frame,pose):
    axis,r,p=map(np.array,(frame.axis,frame.radial,frame.palmar))
    s=np.array((.49,.66,.83,.96))*frame.palm_length
    u=np.array((-.023,-.011,0.,.012,.022))
    base=(s[:,None,None]*axis+u[None,:,None]*r+np.array(.008)*p).reshape(-1,3)
    return frame.arch(base,pose.palm)[0]


def feedback(frame,pose,obj):
    palms=palm_samples(frame,pose)
    pd=obj.distance(palms)
    rows={}
    normals={}
    for digit in frame.digits:
        _,_,sampled=sample_segments(frame,pose,digit)
        d=obj.distance(sampled)-RADII[digit]
        contacts=np.nonzero((d.min(axis=1)<=NEAR_M)&(d.min(axis=1)>=-.001))[0]
        rows[digit]={"segment_clearance_m":[float(v) for v in d.min(axis=1)],
                     "near_segments":[int(n) for n in contacts],
                     "penetration_m":max(0.,-float(d.min()))}
        if len(contacts):
            idx,j=np.unravel_index(np.argmin(abs(d)),d.shape)
            normals[digit]=obj.normal(sampled[idx,j])
    opposed=[k for k in DIGITS if k in normals and "thumb" in normals and
             float(normals["thumb"]@normals[k])<-.25]
    wrapped=[k for k in DIGITS if len(rows[k]["near_segments"])>=2]
    overlap=proxy_pairs(frame,pose)
    collision=bool(overlap) or min(pd)<-.001 or max(r["penetration_m"] for r in rows.values())>.001
    spanning=bool(opposed) and len(wrapped)>=2 and float(min(abs(pd)))<=.006
    return {"schema":"mk37.ues2.wrap_feedback/1","object":obj.wire(),"digits":rows,"self_overlap":overlap,
            "opposed_digits":opposed,"wrapped_digits":wrapped,
            "palm_clearance_m":float(min(pd)),"palm_near_points":int((abs(pd)<=.006).sum()),
            "static_status":"PROXY_OVERLAP" if collision else "STATIC_CONTACT" if spanning else "UNREACHED"}


def prefigure(obj,frame):
    size=obj.radius
    curve=float(np.clip(.75-(size-.021)*9.,.36,.85))
    palm=(float(np.clip(13.-180.*(size-.021),6.,18.)),5.)
    return HandGoal(palm=palm,fingers=curl(curve,splay=2.),thumb=(35.,31.,32.,17.,18.))


def wrap(frame,obj,*,wrist=(0.,0.),skin_fit=None):
    goal=replace(prefigure(obj,frame),wrist=wrist)
    # First sweep positions all rays. The second adds their neighboring shafts
    # so adjacent fingers cannot quietly satisfy coincident targets.
    for digit in frame.digits:
        goal=fit_digit(frame,goal,digit,obj,[],skin_fit=skin_fit)
    for digit in frame.digits:
        a,b,c=[],[],[]
        for other in frame.digits:
            if other==digit:
                continue
            aa,bb=segments(frame,goal,other)
            a.extend(aa)
            b.extend(bb)
            c.extend([RADII[digit]+RADII[other]]*3)
        goal=fit_digit(frame,goal,digit,obj,(np.array(a),np.array(b),np.array(c)),skin_fit=skin_fit)
    result=feedback(frame,goal,obj)
    if skin_fit:
        result["predicted_bind_skin_min_sdf_m"]=skin_fit.clearance(goal,obj)
    return goal,result


def arm_wrist(model,side,shoulder,elbow):
    a,g=shoulder.encode()
    ids={f"joint.{side}_upper_arm":a,f"joint.{side}_shoulder":g,
         model.arms[side].lower:model.arms[side].encode(elbow)}
    return model.arms_only.fk(ids)[model.hands[side].wrist]


def place_wrist(model,side,target_m,orientation,shoulder,elbow):
    """Fit an anchored target with bounded existing shoulder/elbow coordinates."""
    target=np.array(vector(target_m,3))
    seed=(shoulder.elevation_deg,shoulder.plane_deg,elbow.flexion_deg)
    limits=((30.,137.),(5.,87.),(12.,128.))
    def goals(x):
        return replace(shoulder,elevation_deg=float(x[0]),plane_deg=float(x[1])),replace(elbow,flexion_deg=float(x[2]))
    def residual(x):
        p,e=goals(x)
        return np.asarray(arm_wrist(model,side,p,e).position_m)-target
    fit_q,error=fit(residual,seed,limits,budget=21)
    shoulder,elbow=goals(fit_q)
    upstream=arm_wrist(model,side,shoulder,elbow)
    arm=model.arms[side]
    frame=model.hands[side]
    original=elbow.pronation_deg
    wrist,_=palm_orientation(frame,HandGoal(),upstream.orientation_xyzw,orientation)
    limits=(arm.limits(elbow.flexion_deg),(-50.,58.),(-33.,20.))
    def project(x):
        divisors=np.where(x[1:]<0.,(50.,33.),(58.,20.))
        return np.array((x[0],*(x[1:]/max(1.,np.linalg.norm(x[1:]/divisors)))))
    def rotation_error(x):
        pronation,flexion,deviation=map(float,x)
        roll=about(arm.roll_local[arm.hand],arm.sign*(pronation-original))
        distal=multiply(upstream.orientation_xyzw,roll)
        q=multiply(distal,frame.wrist_delta(HandGoal(wrist=(flexion,deviation))))
        return np.asarray(rotation_vector(multiply(inverse(q),orientation)))
    solved,angle=fit(rotation_error,(original,*wrist.wrist),limits,project=project)
    pronation,flexion,deviation=map(float,solved)
    elbow=replace(elbow,pronation_deg=pronation)
    degrees=float(np.degrees(angle))
    return shoulder,elbow,(flexion,deviation),{"position_error_m":error,"orientation_error_deg":degrees,
            "status":"REACHED" if error<=.002 and degrees<.8 else "UNREACHABLE"}


@dataclass(frozen=True)
class Plan:
    fixture: Anchored
    approach: ArmMove
    approach_hand: HandGoal
    closure: ArmMove | None
    seat_hand: HandGoal | None
    hand: HandGoal | None
    placement: dict
    proxy: dict


def clear_closure(frame,skin_fit,open_hand,target,obj):
    """Advance each ray only within its sampled exterior path."""
    if skin_fit is None:
        return target
    current=open_hand
    for digit in ("middle","ring","index","little","thumb"):
        a=np.asarray(finger_setting(current,digit))
        b=np.asarray(finger_setting(target,digit))
        predict=skin_fit.prepare(digit,current)
        def candidate(t):
            return set_digit(current,digit,a+(b-a)*t)
        last=0.
        for t in np.linspace(.1,1.,10):
            pose=candidate(t)
            if float(obj.distance(predict(pose)).min())<.0002:
                hi=t
                for _ in range(7):
                    mid=(last+hi)*.5
                    if float(obj.distance(predict(candidate(mid))).min())<.0002:
                        hi=mid
                    else:
                        last=mid
                break
            last=t
        current=candidate(last)
    return current


def supported_plan(model,side,spec,*,skin_fit=None):
    """Fit the palm against a stationary object with bounded reseating."""
    shoulder=ShoulderGoal(62.,58.,8.)
    elbow=ElbowGoal(82.,26.)
    reference=arm_wrist(model,side,shoulder,elbow)
    frame=model.hands[side]
    fixture=Anchored(seat(frame,spec),reference)
    approach_target=reference.point(tuple(-.038*p-.015*a for p,a in zip(frame.palmar,frame.axis)))
    step_shoulder,step_elbow,step_wrist,start=place_wrist(model,side,approach_target,reference.orientation_xyzw,shoulder,elbow)
    first=ArmMove(**{side:step_elbow,f"{side}_shoulder":step_shoulder})
    open_hand=HandGoal(wrist=step_wrist,fingers=curl(.08),thumb=(-10.,9.,0.,6.,6.))
    best=None
    tried=[]
    # Vary only the wrist's separation from the fixed surface. The object
    # pose remains the same in every evaluation and during playback.
    for normal in (0.,.004,.008,.012,.016):
        target=reference.point(tuple(-normal*v for v in frame.palmar))
        aimed,flex,tilt,placement=place_wrist(model,side,target,reference.orientation_xyzw,shoulder,elbow)
        attempt=placement|{"reseat_m":normal}
        tried.append(attempt)
        if placement["status"]!="REACHED":
            continue
        upstream=arm_wrist(model,side,aimed,flex)
        wrist=Transform(upstream.position_m,multiply(upstream.orientation_xyzw,
                        frame.wrist_delta(HandGoal(wrist=tilt))))
        obj=fixture.at(wrist)
        shape=prefigure(obj,frame)
        stationary_open=HandGoal(wrist=tilt,palm=shape.palm,
                                 fingers=curl(0.,rest=.0),thumb=(-18.,-11.,0.,2.,3.))
        if skin_fit:
            opening=skin_fit.clearance(stationary_open,obj)
            opening["palm"]=skin_fit.palm_clearance(stationary_open,obj)
            attempt["open_skin_clearance_m"]=opening
            # A closure limiter cannot recover an already intersecting start.
            # Reseat before inviting the fingers to close.
            if min(opening.values())<.0006:
                continue
        target,_=wrap(frame,obj,wrist=tilt)
        hand=clear_closure(frame,skin_fit,stationary_open,target,obj)
        proxy=feedback(frame,hand,obj)
        if skin_fit:
            proxy["predicted_bind_skin_min_sdf_m"]=skin_fit.clearance(hand,obj)
            proxy["predicted_bind_skin_min_sdf_m"]["palm"]=skin_fit.palm_clearance(hand,obj)
        pen=max(0.,-proxy["palm_clearance_m"],*(v["penetration_m"] for v in proxy["digits"].values()))
        skin_depth=max([0., *(-v for v in proxy.get("predicted_bind_skin_min_sdf_m",{}).values())])
        score=(skin_depth>.001,proxy["static_status"]!="STATIC_CONTACT",len(proxy["self_overlap"]),
               skin_depth*2.+
               pen + .0015*max(0,3-len(proxy["wrapped_digits"]))+.002*int(not proxy["opposed_digits"]))
        if best is None or score<best[0]:
            arm=ArmMove(**{side:flex,f"{side}_shoulder":aimed})
            best=(score,arm,stationary_open,hand,proxy,placement)
        if (proxy["static_status"]=="STATIC_CONTACT" and skin_depth<=.001 or
                skin_fit and normal>=.008 and skin_depth<=.0003):
            break
    if best is None:
        return Plan(fixture,first,open_hand,None,None,None,{"status":"UNREACHABLE","approach":start,"attempts":tried},{})
    _,arm,stationary_open,hand,proxy,placement=best
    return Plan(fixture,first,open_hand,arm,stationary_open,hand,placement|{"approach":start,"attempts":tried},proxy)
