"""Shared clinical-axis controls for the BP8 diagnostic scene."""
from math import radians

import bpy
import numpy as np
from mathutils import Quaternion, Vector

DIGITS=("thumb","index","middle","ring","little")
SIDES=("L","R")
UP=(0,0,1)
FRONT=(0,-1,0)
PALMAR=(0,0,-1)
IDENTITY=(1.,0.,0.,0.)
PREFIX="BP7_R6_Armhole_"
PAIRS={"L":((4213,41),(4356,137),(4223,81),(4355,136)),
       "R":((4436,245),(4566,340),(4446,283),(4565,339))}
LIMITS={
    "elev":(-8,23,0),"pro":(-15,18,0),"abd":(8,160,25),"flex":(-35,165,0),"horiz":(-28,65,0),
    "roll":(-55,65,0),"elbow":(0,130,12),"twist":(-65,65,0),
    "wrist":(-50,55,0),"dev":(-18,27,0),"cup":(0,30,0),"curl":(0,1,0),"opp":(0,1,0),
    "thumb1":(-10,42,0),"thumb2":(0,48,0),"thumb3":(0,58,0),
    "thumb_spread":(-20,25,0),"thumb_roll":(-12,30,0),
}
for _digit in DIGITS[1:]:
    LIMITS.update({_digit+"1":(-12,78,0),_digit+"2":(0,88,0),_digit+"3":(0,60,0),
                   _digit+"_spread":(-18,18,0)})
JOINT_LABELS={
    "elev":"Clavicle elevation","pro":"Clavicle protraction","abd":"Shoulder abduction",
    "flex":"Shoulder flexion","horiz":"Horizontal adduction","roll":"Humeral rotation",
    "elbow":"Elbow flexion","twist":"Forearm pronation","wrist":"Wrist flexion",
    "dev":"Ulnar deviation","cup":"Palm cup (via MCPs)","curl":"Coupled finger curl",
    "opp":"Thumb opposition (approx.)","thumb_spread":"Thumb CMC adduction","thumb_roll":"Thumb CMC roll",
}
for _digit in DIGITS:
    for _joint,_name in enumerate(("CMC","MCP","IP") if _digit=="thumb" else ("MCP","PIP","DIP"),1):
        JOINT_LABELS[_digit+str(_joint)]=f"{_digit.title()} {_name} flexion"
    if _digit!="thumb":
        JOINT_LABELS[_digit+"_spread"]=f"{_digit.title()} MCP spread"


def bound(k,v):
    lo,hi,_=LIMITS[k]
    return min(hi,max(lo,float(v)))


def smooth(t):
    t=min(1.,max(0.,t))
    return (3-2*t)*t*t


def control_bones(rig):
    stems=("shoulder","arm_Upper","arm_Lower","arm_LowerS","hand")+tuple(d+str(j) for d in DIGITS for j in (1,2,3))
    return [rig.pose.bones[f"{stem}_{side}"] for side in SIDES for stem in stems]


def readco(seq):
    raw=np.empty(len(seq)*3,dtype=np.float32)
    seq.foreach_get("co",raw)
    return raw.reshape(-1,3)


def palmar_axis(direction):
    a=direction.cross(Vector(PALMAR))
    if a.length<1e-7:
        raise ValueError("Invalid longitudinal finger axis")
    return a.normalized()


class Motion:
    """Drive pose channels and live armhole values on a diagnostic copy."""
    def __init__(self,rig,body,cloth):
        self.rig=rig
        self.body=body
        self.cloth=cloth
        self.bones={b.name:b for b in control_bones(rig)}
        self.rest={n:p.bone.matrix_local.to_quaternion() for n,p in self.bones.items()}
        self.inverse={n:q.inverted() for n,q in self.rest.items()}
        self.forward={n:(p.bone.tail_local-p.bone.head_local).normalized() for n,p in self.bones.items()}
        self.block=body.data.shape_keys.key_blocks
        self.corrective={s:[k for k in self.block if k.name.startswith(PREFIX+s+"_")] for s in SIDES}
        self.original_morphs=[k for k in self.block if k.name.startswith("BP7_joint_corrective_") or k.name.startswith(PREFIX)]
        basis=readco(body.data.shape_keys.reference_key.data)
        shape_ids={"L":(4213,4356,4223,4341,4148),"R":(4436,4566,4446,4551,4379)}
        self.fit={}
        self.skin={}
        for side,ids in shape_ids.items():
            if len(self.corrective[side])!=4:
                raise ValueError("Expected four approved R6 local morphs on each armhole")
            mat=np.column_stack([(readco(k.data)[list(ids)]-basis[list(ids)]).ravel() for k in self.corrective[side]])
            self.fit[side]=np.linalg.pinv(mat,rcond=.001)
            for i in ids:
                group=[]; total=0.
                for g in body.data.vertices[i].groups:
                    name=body.vertex_groups[g.group].name
                    b=rig.pose.bones.get(name)
                    if b and b.bone.use_deform:
                        group.append((b,b.bone.matrix_local.inverted(),g.weight))
                        total+=g.weight
                self.skin[i]=[(b,rest,w/total) for b,rest,w in group]
        self.axes={}
        for name in self.bones:
            direction=self.forward[name]
            self.axes[name]=(self.inverse[name]@palmar_axis(direction),
                             self.inverse[name]@Vector(PALMAR))

    def hand_angles(self,side,config):
        sign=1 if side=="L" else -1
        result={}
        for digit in DIGITS:
            for joint in (1,2,3):
                name=f"{digit}{joint}_{side}"
                flex=float(config[digit+str(joint)])
                if digit=="thumb":
                    flex+=config["opp"]*(26,15,12)[joint-1]
                else:
                    flex+=config["curl"]*(63,76,48)[joint-1]
                    if joint==1 and digit in ("ring","little"):
                        flex+=config["cup"]*(.25 if digit=="ring" else .40)
                flex=bound(digit+str(joint),flex)
                local_bend,local_spread=self.axes[name]
                spread=0.
                if joint==1:
                    if digit=="thumb":
                        spread=(config["thumb_spread"]+config["opp"]*20)*-sign
                    else:
                        spread=config[digit+"_spread"]*sign
                        spread+=config["cup"]*(.18 if digit in ("ring","little") else -.05)*sign
                new=Quaternion(local_spread,radians(spread))@Quaternion(local_bend,radians(flex))
                if digit=="thumb" and joint==1:
                    new @= Quaternion((0,1,0),radians(sign*(config["thumb_roll"]+config["opp"]*16)))
                result[name]=new
        return result

    def rotations(self,params):
        poses={}
        for side in SIDES:
            cfg={k:bound(k,params.get(side,{}).get(k,default)) for k,(_,_,default) in LIMITS.items()}
            sign=1 if side=="L" else -1
            shoulder,upper,lower,helper,hand=(f"{stem}_{side}" for stem in
                                              ("shoulder","arm_Upper","arm_Lower","arm_LowerS","hand"))
            scaption=max(0.,cfg["abd"]-68)*.17+max(0.,cfg["flex"]-60)*.13
            clav=Quaternion(UP,radians(-sign*cfg["pro"]))@Quaternion(FRONT,radians(sign*bound("elev",cfg["elev"]+scaption)))
            poses[shoulder]=self.inverse[shoulder]@clav@self.rest[shoulder]
            lateral=Quaternion(FRONT,radians(sign*(cfg["abd"]-90)))
            flex=Quaternion((1,0,0),radians(-cfg["flex"]))
            horizontal=Quaternion(UP,radians(-sign*cfg["horiz"]))
            swing=horizontal@flex@lateral
            poses[upper]=self.inverse[upper]@swing@self.rest[upper]@Quaternion((0,1,0),radians(sign*cfg["roll"]))
            hinge=self.inverse[lower]@self.forward[lower].cross(Vector(FRONT)).normalized()
            poses[lower]=Quaternion(hinge,radians(cfg["elbow"]))@Quaternion((0,1,0),radians(sign*cfg["twist"]))
            protected_sample=bool(params.get(side,{}).get("distributed"))
            poses[helper]=Quaternion((0,1,0),radians(-sign*cfg["twist"]*.24)) if protected_sample else Quaternion()
            bend,dev=self.axes[hand]
            poses[hand]=Quaternion(dev,radians(-sign*cfg["dev"]))@Quaternion(bend,radians(cfg["wrist"]))
            poses.update(self.hand_angles(side,cfg))
        return poses

    def apply(self,params):
        for name,q in self.rotations(params).items():
            self.bones[name].rotation_quaternion=q.normalized()
        self.close_armholes()

    def raw(self,pose,morphs):
        for name,b in self.bones.items():
            b.rotation_quaternion=pose.get(name,IDENTITY)
        for key in self.original_morphs:
            key.value=morphs.get(key.name,0.)
        bpy.context.view_layer.update()

    def close_armholes(self):
        for key in self.original_morphs:
            key.value=0.
        bpy.context.view_layer.update()
        eligible={}
        for side in SIDES:
            pb=self.bones[f"arm_Upper_{side}"]
            z=(pb.tail-pb.head).normalized().z
            eligible[side]=smooth((z+.40)/.355)
        if not any(eligible.values()):
            return
        dg=bpy.context.evaluated_depsgraph_get()
        posed=readco(self.body.evaluated_get(dg).data.vertices)
        cloth=readco(self.cloth.evaluated_get(dg).data.vertices)
        for side,pairs in PAIRS.items():
            if not eligible[side]:
                continue
            gaps=np.stack([cloth[j]-posed[i] for i,j in pairs[:3]])
            activation=eligible[side]*smooth((-gaps[2,2]-.0012)/.0028)
            if not activation:
                continue
            targets=[]
            support=(4341,4148) if side=="L" else (4551,4379)
            for i,v in zip([i for i,_ in pairs[:3]]+list(support),
                           [*gaps[:3],(0,0,.16*gaps[2,2]+.12*gaps[1,2]),(0,0,.29*gaps[2,2])]):
                matrix=sum((w*np.asarray((b.matrix@rest).to_3x3()) for b,rest,w in self.skin[i]),np.zeros((3,3)))
                targets.append(np.linalg.lstsq(matrix,np.asarray(v)*activation,rcond=.05)[0])
            coeff=self.fit[side]@np.asarray(targets).ravel()
            for shape,v in zip(self.corrective[side],coeff):
                shape.value=float(np.clip(v,-1,1))
        bpy.context.view_layer.update()


def get_motion():
    return Motion(bpy.data.objects["Armature"],bpy.data.objects["body"],bpy.data.objects["cloth1"])

