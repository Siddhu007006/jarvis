"""Caller-clocked spring endpoints with pinned scalp and bounded rotation."""
from dataclasses import dataclass, replace, asdict
from math import cos, radians, sin
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import numpy as np

from BlackPrince.head24.profile import CHEST, HEAD, NECK
from BlackPrince.oral27.profile import OralAnatomy, OralMotor
from BlackPrince.ues.anatomy import Transform, inverse, multiply, rotate, sub
from BlackPrince.ues.motor import PoseState, finite_between, shortest_rotation
from BlackPrince.ues.publication import read

OUT=Path(__file__).resolve().parents[1]/"staging/UES-2.8/verification"
H=1./100.
MAX_SPAN=.080

REGIONS={
    "bangs":("hair1","hair4","hair6","hair9"),
    "locks":("hair2","hair3","hair5","hair7","hair8","hairside1","hairside2"),
    "rear":tuple([f"hairback{i}_{s}" for i in range(1,5) for s in ("L","R")]+["hairback5","hairback6"]),
    "ribbons":("hairribbon1","hairribbon2"),
}


@dataclass(frozen=True)
class Settings:
    gravity:float=1.
    stiffness:float=1.
    elasticity:float=.65
    damping:float=1.
    force:float=0.
    airflow:float=0.
    direction:float=0.
    region:str="all"
    enabled:bool=True
    collision:bool=True

    def __post_init__(self):
        for v in (self.gravity,self.stiffness,self.damping):
            finite_between(v,.25,2.)
        for v in (self.force,self.airflow,self.elasticity):
            finite_between(v,0.,1.)
        finite_between(self.direction,-180.,180.)
        if self.region not in (*REGIONS,"all") or type(self.enabled) is not bool or type(self.collision) is not bool:
            raise ValueError("Unsupported hair settings")

    def to_wire(self):
        return {"schema":"mk37.ues2.hair_settings/1",**asdict(self)}


@dataclass(frozen=True)
class Capsule:
    region:str
    segment:str
    start:tuple
    end:tuple
    radius:float


# Rig-space bind calibration. Capsules are deliberately inset from the
# visible envelope. The actual face, ear, clothing and hair meshes are
# independently tested by the Blender diagnostic.
CAPSULES=(
    Capsule("scalp",HEAD,(0.,.009,1.567),(0.,.006,1.613),.071),
    Capsule("face",HEAD,(0.,-.063,1.519),(0.,-.061,1.574),.049),
    Capsule("left_cheek",HEAD,(.038,-.066,1.507),(.045,-.062,1.552),.036),
    Capsule("right_cheek",HEAD,(-.038,-.066,1.507),(-.045,-.062,1.552),.036),
    Capsule("left_ear",HEAD,(.070,-.039,1.546),(.074,-.037,1.562),.014),
    Capsule("right_ear",HEAD,(-.070,-.039,1.546),(-.074,-.037,1.562),.014),
    Capsule("neck",NECK,(0.,.004,1.424),(0.,-.003,1.496),.036),
    Capsule("chest",CHEST,(-.073,-.024,1.387),(.073,-.024,1.387),.068),
    Capsule("left_shoulder","joint.left_upper_arm",(.100,-.002,1.422),(.155,-.002,1.411),.040),
    Capsule("right_shoulder","joint.right_upper_arm",(-.100,-.002,1.422),(-.155,-.002,1.411),.040),
    Capsule("left_arm","joint.left_upper_arm",(.155,-.002,1.411),(.249,-.002,1.368),.036),
    Capsule("right_arm","joint.right_upper_arm",(-.155,-.002,1.411),(-.249,-.002,1.368),.036),
)


def unit(rows):
    return rows/np.maximum(np.linalg.norm(rows,axis=-1,keepdims=True),1e-10)


def closest(points,a,b):
    line=b-a
    t=np.sum((points[:,None,:]-a)*line,axis=2)/np.maximum(np.sum(line*line,axis=1),1.e-10)
    return a+np.clip(t,0.,1.)[:,:,None]*line


class HairAnatomy(OralAnatomy):
    def __init__(self,body,source):
        super().__init__(body)
        if source["master_sha256"]!=body.source_sha256:
            raise ValueError("Hair binding is for a different Master")
        self.hair_ids=tuple(source["bones"][name]["id"] for names in REGIONS.values() for name in names)
        self.visual |= frozenset(self.hair_ids)


class HairPhysics:
    def __init__(self,anatomy,source):
        names=tuple(n for names in REGIONS.values() for n in names)
        self.ids=anatomy.hair_ids
        self.regions=np.array([r for r,ns in REGIONS.items() for _ in ns])
        self.bind=anatomy.bind
        self.bind_levers=[]
        for key,name in zip(self.ids,names):
            row=source["bones"][name]
            measure=source["lever_samples"].get(name)
            offset=sub(row["tail"],row["head"]) if measure is None else measure["tip_from_anchor"]
            if np.linalg.norm(offset)<.019:
                offset=sub(row["tail"],row["head"])
            self.bind_levers.append(rotate(inverse(self.bind[key].orientation_xyzw),offset))
        self.length=np.linalg.norm(self.bind_levers,axis=1)[:,None]
        medium=self.regions=="locks"
        long=self.regions=="rear"
        ribbon=self.regions=="ribbons"
        # The source sections are blends of fixed cap vertices and weighted
        # ends. A wider bang cone broke up their overlap in the stress render.
        self.cap=np.deg2rad(np.select((medium,long,ribbon),(15.,18.,8.),default=8.))[:,None]
        self.spring=np.select((medium,long,ribbon),(88.,67.,140.),default=160.)[:,None]
        self.drag=np.select((medium,long,ribbon),(11.,10.,14.),default=15.)[:,None]
        self.inertia=np.select((medium,long,ribbon),(.96,1.04,.60),default=.68)[:,None]
        self.gravity=np.array((0.,0.,-2.6))
        self.local_grav=[rotate(inverse(self.bind[k].orientation_xyzw),self.gravity) for k in self.ids]
        self.colliders=[]
        for c in CAPSULES:
            transform=self.bind[c.segment]
            self.colliders.append((c,tuple(rotate(inverse(transform.orientation_xyzw),
                sub(v,transform.position_m)) for v in (c.start,c.end))))
        ref=self.sample(self.bind)
        self.witness_weights=(1.,.62)
        self.radius=np.array([self.collision_radii(ref, weight) for weight in self.witness_weights])
        pairwise=np.linalg.norm(ref[1][:,None,:]-ref[1][None,:,:],axis=2)
        self.hair_spacing=np.minimum(.012,np.maximum(0.,pairwise-.001))
        np.fill_diagonal(self.hair_spacing,0.)
        self.discontinuities=0
        self.serial=0
        self.reset(ref)

    def collision_radii(self,sample,weight):
        roots,tips,_,a,b=sample
        probes=roots+(tips-roots)*weight
        distance=np.linalg.norm(probes[:,None,:]-closest(probes,a,b),axis=2)
        return np.minimum(np.array([c.radius+.003 for c in CAPSULES])[None,:],
                          np.maximum(0.,distance-.0008))

    def sample(self,pose):
        anchors=np.array([pose[k].position_m for k in self.ids])
        points=np.array([pose[k].point(v) for k,v in zip(self.ids,self.bind_levers)])
        gravity=np.array([rotate(pose[k].orientation_xyzw,v) for k,v in zip(self.ids,self.local_grav)])
        a,b=np.array([[pose[c.segment].point(v) for v in local] for c,local in self.colliders]).transpose(1,0,2)
        return anchors,points,gravity,a,b

    def reset(self,sample):
        self.input=self.origin=sample
        self.points=sample[1].copy()
        self.velocity=np.zeros_like(self.points)
        self.remainder=0.
        self.contacts=0
        self.neighbor_contacts=0

    def project(self,point,a,rest,check):
        direction=unit(point-a)
        axis=unit(rest-a)
        dot=np.sum(direction*axis,axis=1,keepdims=True)
        cone=self.cap*(.7+.3*check)
        c=np.cos(cone)
        tangent=unit(direction-axis*dot)
        direction=np.where(dot<c,axis*c+tangent*np.sin(cone),direction)
        return a+self.length*direction

    def advance(self,pose,dt,settings):
        self.serial+=1
        sample=self.sample(pose)
        a,rest,*_=sample
        if not settings.enabled or dt>MAX_SPAN or np.max(np.linalg.norm(a-self.input[0],axis=1))>.075:
            self.discontinuities+=int(settings.enabled)
            self.reset(sample)
            return rest
        if dt==0.:
            return self.project(self.points,a,rest,settings.elasticity)
        active=((self.regions==settings.region) | (settings.region=="all"))[:,None]
        heading=radians(settings.direction)
        wind=np.array((cos(heading),sin(heading),0.))
        accel=wind*(settings.airflow*3.1+settings.force*4.8)
        accel+=np.array((0.,0.,.7))*settings.airflow
        carry=self.remainder
        steps=int((carry+dt+1e-12)/H)
        self.remainder=carry+dt-steps*H
        self.contacts=self.neighbor_contacts=0
        for i in range(steps):
            alpha=float(np.clip(((i+1)*H-carry)/dt,0.,1.))
            now=tuple(u+(v-u)*alpha for u,v in zip(self.input,sample))
            # Correct the interpolated rest lever to its bind length.
            origin,target,bias,ca,cb=now
            target=origin+unit(target-origin)*self.length
            oldbase=self.origin[0]
            previous=self.points
            force=(target-previous)*self.spring*settings.stiffness*(.84+.26*settings.elasticity)
            force+=self.gravity*settings.gravity-bias+accel
            vel=(self.velocity+H*force)*np.exp(-H*self.drag*settings.damping)
            proposed=previous+H*vel+(origin-oldbase)*(1.-self.inertia)
            proposed=self.project(proposed,origin,target,settings.elasticity)
            if settings.collision:
                for weight,radius in zip(self.witness_weights,self.radius):
                    probes=origin+(proposed-origin)*weight
                    diff=probes[:,None,:]-closest(probes,ca,cb)
                    depth=np.maximum(0.,radius-np.linalg.norm(diff,axis=2))*active
                    self.contacts+=int(np.count_nonzero(depth>1e-6))
                    # Avg projected correction avoids multiplying an impulse
                    # wherever two body capsules cover the same area.
                    amount=np.sum(unit(diff)*depth[:,:,None],axis=1)
                    count=np.maximum(1,np.count_nonzero(depth>1e-6,axis=1))[:,None]
                    proposed+=amount/(weight*count)
                    proposed=self.project(proposed,origin,target,settings.elasticity)
                sep=proposed[:,None,:]-proposed[None,:,:]
                hit=np.maximum(0.,self.hair_spacing-np.linalg.norm(sep,axis=2))*active
                self.neighbor_contacts+=int(np.count_nonzero(hit>1e-6))
                proposed+=.40*np.sum(unit(sep)*hit[:,:,None],axis=1)
                proposed=self.project(proposed,origin,target,settings.elasticity)
            proposed=np.where(active,proposed,target)
            self.velocity=np.where(active,(proposed-previous)/H,0.)
            # Explicit endpoint speed bound also limits impulses from combined contacts.
            speed=np.linalg.norm(self.velocity,axis=1,keepdims=True)
            self.velocity*=np.minimum(1.,1.5/np.maximum(speed,1e-8))
            self.points=proposed
            self.origin=now
        self.input=sample
        point=self.project(self.points,a,rest,settings.elasticity)
        return np.where(active,point,rest)

    def frame(self,state,dt,settings):
        pose=state.pose.transforms
        points=self.advance(pose,dt,settings)
        anchors,destination,*_=self.input
        transforms=dict(pose)
        for k, p, root, rest in zip(self.ids,points,anchors,destination):
            base=pose[k]
            q=shortest_rotation(tuple(map(float,rest-root)),tuple(map(float,p-root)))
            if q is not None and np.linalg.norm(p-rest)>1.e-8:
                transforms[k]=Transform(base.position_m,multiply(q,base.orientation_xyzw))
        distance=np.linalg.norm(points-destination,axis=1)
        start,end=self.input[3:]
        overlap=[]
        for weight,radius in zip(self.witness_weights,self.radius):
            probe=anchors+(points-anchors)*weight
            overlap.append(np.maximum(0.,radius-np.linalg.norm(probe[:,None,:]-closest(probe,start,end),axis=2)))
        names=tuple(c.region for c in CAPSULES)
        metrics={"schema":"mk37.ues2.hair_feedback/1","body_revision":state.revision,"sample":self.serial,
                 "deflection_mm":{r:float(distance[self.regions==r].max()*1000.) for r in REGIONS},
                 "proxy_contacts":self.contacts,"neighbor_projections":self.neighbor_contacts,
                 "residual_proxy_mm":{n:float(x*1000.) for n,x in zip(names,np.max(overlap,axis=(0,1)))},
                 "discontinuities":self.discontinuities}
        return HairFrame(replace(state,pose=PoseState(MappingProxyType(transforms))),metrics,points,anchors,
                         tuple((c.region,x,y,c.radius) for c,x,y in zip(CAPSULES,start,end)))


@dataclass(frozen=True)
class HairFrame:
    body:object
    feedback:dict
    points:np.ndarray
    roots:np.ndarray
    colliders:tuple


class HairMotor(OralMotor):
    """Compose the secondary layer once with the UES-owned committed body."""
    def __init__(self,body,source):
        anatomy=HairAnatomy(body,source)
        super().__init__(anatomy)
        self.hair=HairPhysics(anatomy,source)
        self.settings=Settings()
        self.frame=self.hair.frame(self.state,0.,self.settings)

    def tick(self,dt):
        with self._lock:
            result=super().tick(dt)
            self.frame=self.hair.frame(self.state,dt,self.settings)
            return result

    def reset(self,owner):
        with self._lock:
            result=super().reset(owner)
            self.hair.reset(self.hair.sample(self.state.pose.transforms))
            self.frame=self.hair.frame(self.state,0.,self.settings)
            return result

    def rig_frame(self):
        # The existing Blender adapter consumes this same frame for body and hair.
        return SimpleNamespace(kinematics=self.kinematics,state=self.frame.body)


def engine(body):
    return HairMotor(body,read(OUT/"source.json"))
