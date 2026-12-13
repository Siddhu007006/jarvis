"""Bounded position fitting and diagnostic hand contact in the palm frame.

These endpoint probes never publish a pose and do not simulate grasp forces.
"""
from dataclasses import dataclass, replace
from math import degrees

import numpy as np

from BlackPrince.hand23.profile import DIGITS, FINGER_LIMITS, THUMB_LIMITS, WRIST_LIMITS, curl
from BlackPrince.ues.anatomy import inverse, multiply, quaternion, vector
from BlackPrince.ues1.kinematics import rotation_vector

TIP_TOL_M = .002
PEN_TOL_M = .001
# Engineering proxy radii, independently of the visible-mesh survey.
RADII = {"index":.0047,"middle":.005,"ring":.0046,"little":.004,"thumb":.0056}
AXIAL = np.linspace(0.,1.,7)


@dataclass(frozen=True)
class Primitive:
    kind: str
    center: tuple
    radius: float
    half_length: float = .045
    orientation: tuple = (0.,0.,0.,1.)

    def __post_init__(self):
        from BlackPrince.ues.motor import finite_between
        if self.kind not in ("sphere","cylinder","box"):
            raise ValueError("Expected a sphere, finite cylinder or box")
        object.__setattr__(self,"center",vector(self.center,3))
        if np.linalg.norm(self.center)>.40:
            raise ValueError("Object center exceeds the palm diagnostic envelope")
        finite_between(self.radius,.008,.12)
        finite_between(self.half_length,.008,.16)
        object.__setattr__(self,"orientation",quaternion(self.orientation))

    def distance(self, points):
        from BlackPrince.ues.anatomy import rotate
        points = np.asarray(points)-self.center
        frame = np.column_stack([rotate(self.orientation,v)
                                 for v in ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))])
        local = points @ frame
        if self.kind=="sphere":
            return np.linalg.norm(local,axis=-1)-self.radius
        if self.kind=="cylinder":
            d = np.stack((np.linalg.norm(local[...,::2],axis=-1)-self.radius,
                          abs(local[...,1])-self.half_length),axis=-1)
        else:
            d = np.abs(local)-(self.radius,self.half_length,self.radius)
        return np.linalg.norm(np.maximum(d,0.),axis=-1)+np.minimum(d.max(axis=-1),0.)

    def normal(self,p):
        basis = np.eye(3)*.00008
        v = self.distance(p+basis)-self.distance(p-basis)
        size = np.linalg.norm(v)
        return v/size if size>1e-9 else np.array((1.,0.,0.))

    def project(self,p):
        return p-self.normal(np.asarray(p))*self.distance(p)

    def wire(self):
        return {"kind":self.kind,"center_m":self.center,"radius_m":self.radius,
                "half_length_m":self.half_length,"orientation_xyzw":self.orientation}


def finger_setting(goal,digit):
    return goal.thumb if digit=="thumb" else goal.fingers[DIGITS.index(digit)]


def set_digit(goal,digit,values):
    source=tuple(float(v) for v in values)
    return replace(goal,thumb=source) if digit=="thumb" else goal.finger(digit,*source)


def fit(residual, seed, limits, *, budget=24, project=None):
    lo,hi = np.array(limits,dtype=float).T
    clip = lambda x: np.clip(x,lo,hi)
    shape = clip if project is None else lambda x: project(clip(x))
    x = shape(np.asarray(seed,dtype=float))
    loss = residual(x)
    for _ in range(budget):
        if np.linalg.norm(loss)<.00035:
            break
        cols=[]
        for axis in range(len(x)):
            trial = x.copy()
            trial[axis] += -.12 if x[axis]+.12>hi[axis] else .12
            sampled=shape(trial)
            step=sampled[axis]-x[axis]
            cols.append((residual(sampled)-loss)/step if abs(step)>1e-8 else np.zeros_like(loss))
        j = np.column_stack(cols)
        direction=np.linalg.lstsq(np.vstack((j,np.eye(len(x))*.00022)),
                                  np.concatenate((-loss,np.zeros(len(x)))),rcond=None)[0]
        direction*=min(1.,18./max(.001,float(np.linalg.norm(direction))))
        for gain in (1.,.45,.18):
            candidate = shape(x+gain*direction)
            new = residual(candidate)
            if np.dot(new,new)<np.dot(loss,loss)-1e-12:
                x,loss=candidate,new
                break
        else:
            break
    return x,float(np.linalg.norm(loss))


def fingertip(frame,goal,digit,target_m):
    if digit not in frame.digits:
        raise ValueError("Unknown target digit")
    target=np.asarray(vector(target_m,3))
    if np.linalg.norm(target)>.27:
        raise ValueError("Finger target is outside the palm diagnostic envelope")
    limits=THUMB_LIMITS if digit=="thumb" else FINGER_LIMITS
    residual=lambda x:np.array(frame.tip(digit,set_digit(goal,digit,x)))-target
    x,_=fit(residual,finger_setting(goal,digit),limits)
    pose=set_digit(goal,digit,x)
    error=float(np.linalg.norm(residual(x)))
    return pose,{"digit":digit,"error_m":error,"target_palm_m":target.tolist(),
                 "status":"REACHED" if error<=TIP_TOL_M else "UNREACHED"}


def palm_orientation(frame,goal,upstream_xyzw,target_xyzw):
    local=multiply(inverse(quaternion(upstream_xyzw)),quaternion(target_xyzw))
    def project(x):
        size=np.linalg.norm([v/abs(l[0] if v<0 else l[1]) for v,l in zip(x,WRIST_LIMITS)])
        return x/max(1.,size)
    def residual(x):
        candidate=replace(goal,wrist=tuple(float(a) for a in x))
        return np.asarray(rotation_vector(multiply(local,inverse(frame.wrist_delta(candidate)))))
    angles,err=fit(residual,goal.wrist,WRIST_LIMITS,project=project)
    return replace(goal,wrist=tuple(float(v) for v in angles)),{
        "error_deg":degrees(err),"status":"REACHED" if degrees(err)<.8 else "UNREACHED"}


def segments(frame,goal,digit):
    chain=frame.chain(digit,goal)
    start=np.array([p.position_m for p in chain])
    end=np.array([p.point((0.,frame.body.segments[k].length_m,0.))
                  for p,k in zip(chain,frame.digits[digit])])
    return start,end


def closest_distance(a,b,c,d):
    u,v=b-a,d-c
    w=a-c
    uu,vv,uv=np.dot(u,u),np.dot(v,v),np.dot(u,v)
    uw,vw=np.dot(u,w),np.dot(v,w)
    determinant=uu*vv-uv*uv
    estimates=[(0.,np.clip(vw/vv,0.,1.)),(1.,np.clip((vw+uv)/vv,0.,1.)),
               (np.clip(-uw/uu,0.,1.),0.),(np.clip((uv-uw)/uu,0.,1.),1.)]
    if determinant>1e-14:
        s,t=(uv*vw-vv*uw)/determinant,(uu*vw-uv*uw)/determinant
        if 0.<=s<=1. and 0.<=t<=1.:
            estimates.append((s,t))
    return min(float(np.linalg.norm(w+s*u-t*v)) for s,t in estimates)


def proxy_pairs(frame,goal):
    limbs={d:segments(frame,goal,d) for d in frame.digits}
    digits=tuple(limbs)
    strikes=[]
    for i,d in enumerate(digits):
        for e in digits[i+1:]:
            aa,bb=limbs[d]
            cc,dd=limbs[e]
            minimum=RADII[d]+RADII[e]
            pairs=[]
            for j,(a,b) in enumerate(zip(aa,bb)):
                for k,(c,q) in enumerate(zip(cc,dd)):
                    depth=minimum-closest_distance(a,b,c,q)
                    if depth>PEN_TOL_M:
                        pairs.append({"a_segment":j,"b_segment":k,"proxy_overlap_m":depth})
            if pairs:
                strikes.append({"digit_a":d,"digit_b":e,"segments":pairs})
    return strikes


def oppose(frame,goal,digit,*,clearance_m=.00045):
    if digit not in DIGITS:
        raise ValueError("Thumb opposition targets a non-thumb digit")
    from BlackPrince.ues.motor import finite_between
    clearance_m=finite_between(clearance_m,0.,.007)
    limits=(*THUMB_LIMITS,*FINGER_LIMITS)
    # Use the radially facing/palmar fingertip surface of the opposing digit.
    def build(v):
        return set_digit(set_digit(goal,"thumb",v[:5]),digit,v[5:])
    original=(*goal.thumb,*finger_setting(goal,digit))
    seeds=(original,(40.,43.,23.,28.,12.,59.,65.,29.,-5.),
           (49.,-9.,51.,35.,49.,44.,85.,40.,-10.))
    best=None
    # A rounded pad affords multiple approach directions. Prefer a clear
    # approach before ranking positional residual; retain failed witnesses.
    directions=((.66,.75,0.),(.85,.50,0.),(.15,.40,-.90))
    if clearance_m>TIP_TOL_M:
        directions=(directions[1],directions[0],directions[2])
        seeds=seeds[1:]
    for radial,palmar,longitudinal in directions:
        normal=np.array(frame.radial)*radial+np.array(frame.palmar)*palmar+np.array(frame.axis)*longitudinal
        offset=normal/np.linalg.norm(normal)*(RADII["thumb"]+RADII[digit]+clearance_m)
        def residual(x):
            pose=build(x)
            return np.array(frame.tip("thumb",pose))-frame.tip(digit,pose)-offset
        for seed in seeds:
            values,_=fit(residual,seed,limits,budget=30)
            pose=build(values)
            report=opposition_feedback(frame,pose,digit,pad_offset=offset)
            if report["static_status"] in ("PROXY_CONTACT","PROXY_CLEARANCE_TARGET"):
                return pose,report
            score=(bool(report["self_overlap"]),report["error_m"])
            if best is None or score<best[0]:
                best=(score,pose,report)
    return best[1],best[2]


def opposition_feedback(frame,pose,digit,*,pad_offset=None):
    q=np.asarray(frame.tip(digit,pose))
    p=np.asarray(frame.tip("thumb",pose))
    pad_gap=RADII["thumb"]+RADII[digit]
    if pad_offset is None:
        pad_offset=np.array(frame.radial)*(.66*pad_gap)+np.array(frame.palmar)*(.75*pad_gap)
    check=proxy_pairs(frame,pose)
    pair=[v for v in check if {v["digit_a"],v["digit_b"]}=={digit,"thumb"}]
    error=float(np.linalg.norm(p-q-pad_offset))
    gap=float(np.linalg.norm(p-q)-pad_gap)
    reached="PROXY_CONTACT" if gap<=TIP_TOL_M else "PROXY_CLEARANCE_TARGET"
    return {"kind":"tip_opposition","digit":digit,"error_m":error,"target_offset_palm_m":list(pad_offset),
            "pad_gap_m":gap,"pair_penetration":pair,
            "self_overlap":check,"static_status":reached if error<=TIP_TOL_M and not check
            else "PROXY_OVERLAP" if check else "UNREACHED"}


def object_feedback(frame,pose,obj):
    rows={}
    for digit in frame.digits:
        a,b=segments(frame,pose,digit)
        points=(a[:,None,:]+(b-a)[:,None,:]*AXIAL[None,:,None]).reshape(-1,3)
        minimum=float(np.min(obj.distance(points)))-RADII[digit]
        skin_distance=float(obj.distance(frame.tip(digit,pose)))-RADII[digit]
        rows[digit]={"tip_surface_distance_m":skin_distance,"proxy_penetration_m":max(0.,-minimum)}
    overlaps=proxy_pairs(frame,pose)
    contact=[d for d,v in rows.items() if -PEN_TOL_M<=v["tip_surface_distance_m"]<=TIP_TOL_M]
    return {"object":obj.wire(),"digits":rows,"static_contact_digits":contact,"self_overlap":overlaps,
            "static_status":"PROXY_OVERLAP" if overlaps or any(v["proxy_penetration_m"]>PEN_TOL_M for v in rows.values())
            else "STATIC_CONTACT" if contact else "UNREACHED"}


def object_pose(frame,goal,obj):
    # Seed from an anatomically coordinated curl, fit each digit to the same
    # object frame and record residual contacts and overlaps independently.
    pose=goal
    for digit in frame.digits:
        start=np.asarray(frame.tip(digit,pose))
        pad=RADII[digit]
        surface=obj.project(start)
        target=surface+obj.normal(surface)*pad
        limits=THUMB_LIMITS if digit=="thumb" else FINGER_LIMITS
        def residual(x):
            sample=set_digit(pose,digit,x)
            a,b=segments(frame,sample,digit)
            points=(a[:,None,:]+(b-a)[:,None,:]*AXIAL[None,:,None]).reshape(-1,3)
            cut=np.maximum(0.,pad-obj.distance(points))
            return np.concatenate((np.asarray(frame.tip(digit,sample))-target,cut*1.35))
        x,_=fit(residual,finger_setting(pose,digit),limits,budget=19)
        pose=set_digit(pose,digit,x)
    return pose,object_feedback(frame,pose,obj)


def fixture(frame,kind,radius,extension=.068):
    center=np.array(frame.axis)*(.079+extension)+np.array(frame.palmar)*(.029+radius*.27)
    center+=np.array(frame.radial)*.007
    # Object length follows the palm transverse axis. The origin stays palm-relative.
    from BlackPrince.ues.motor import shortest_rotation
    orientation=shortest_rotation((0.,1.,0.),frame.radial)
    return Primitive(kind,tuple(float(x) for x in center),radius,.048,orientation)


def preshape(radius, *, wrist=(0.,0.)):
    from BlackPrince.hand23.profile import HandGoal
    amount=float(np.clip(.77-(radius-.02)*7.,.27,.88))
    return HandGoal(wrist,(10.,5.),curl(amount,splay=3.),(23.,21.,24.,23.,21.))
