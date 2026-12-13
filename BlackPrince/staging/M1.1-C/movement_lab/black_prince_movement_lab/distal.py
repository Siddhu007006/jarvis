"""Live bilateral hinge, axial transport and two-axis wrist on the accepted rig."""
from math import atan2, degrees, radians

import bpy
import numpy as np
from mathutils import Quaternion, Vector

from .distal_contract import LIMITS, NEUTRAL, TARGET_TOLERANCE_M, bounded, requests
from .motion import readco
from .motor_contract import SIDES

KEY="M1_1B_DistalShape"
FRONT=Vector((0,-1,0))
UP=Vector((0,0,1))


def smooth(t):
    t=np.clip(t,0.,1.)
    return t*t*(3-2*t)


def norm(x):
    return np.linalg.norm(x,axis=-1)


def quat_rotate(q,x):
    t=2*np.cross(q[:,1:],x)
    return x+q[:,:1]*t+np.cross(q[:,1:],t)


def dual_skin(weights, matrices, points):
    rotations=np.asarray([list(d.to_quaternion()) for d in matrices])
    translation=np.asarray([list(d.translation) for d in matrices])
    reference=rotations[np.argmax(weights,axis=1)]
    signed=np.where(np.einsum("vi,ki->vk",reference,rotations)<0,-weights,weights)
    real=signed@rotations
    half=.5*np.column_stack((-np.sum(translation*rotations[:,1:],axis=1),
                             rotations[:,:1]*translation+np.cross(translation,rotations[:,1:])))
    dual=signed@half
    scale=np.maximum(1e-8,norm(real))[:,None]
    real,dual=real/scale,dual/scale
    shift=2.*(-dual[:,:1]*real[:,1:]+real[:,:1]*dual[:,1:]-np.cross(dual[:,1:],real[:,1:]))
    return quat_rotate(real,points)+shift


def vector_in_plane(v,axis):
    return (v-axis*v.dot(axis)).normalized()


class Limb:
    def __init__(self,motion,side):
        rig=motion.rig
        self.rig=rig
        self.side=side
        self.upper,self.lower,self.helper,self.hand=(rig.pose.bones[f"{stem}_{side}"] for stem in
                                                    ("arm_Upper","arm_Lower","arm_LowerS","hand"))
        self.axis=(self.hand.bone.head_local-self.lower.bone.head_local).normalized()
        self.length=(self.hand.bone.head_local-self.lower.bone.head_local).length
        self.hinge=self.axis.cross(FRONT).normalized()
        self.radial=vector_in_plane(rig.data.bones["index1_"+side].head_local-
                                    rig.data.bones["little1_"+side].head_local,self.axis)
        self.palm=self.axis.cross(self.radial).normalized()
        if self.palm.dot(UP)>0:
            self.palm.negate()
        raised=vector_in_plane(UP,self.axis)
        self.offset=degrees(atan2(self.axis.dot(self.radial.cross(raised)),self.radial.dot(raised)))
        self.pron_sign=1. if self.offset<0 else -1.
        self.angles=dict(NEUTRAL)

    def axial(self,angles):
        return self.offset+self.pron_sign*angles["twist"]

    def bend_world(self):
        return self.upper.matrix @ self.upper.bone.matrix_local.inverted()

    def wrist_local(self,angles):
        # Bind radial/ulnar axis is identified by the index/little MCP landmarks.
        # Flexion moves toward the palmar side. Deviation never rotates about the forearm axis.
        return (Quaternion(self.axis.cross(-self.radial),radians(angles["dev"])) @
                Quaternion(self.axis.cross(self.palm),radians(angles["wrist"])))

    def pose(self,angles):
        inv=self.lower.bone.matrix_local.to_quaternion().inverted()
        self.lower.rotation_quaternion=Quaternion(inv@self.hinge,radians(angles["elbow"]))
        axial=self.axial(angles)
        self.helper.rotation_quaternion=Quaternion(
            self.helper.bone.matrix_local.to_quaternion().inverted()@self.axis,radians(axial*.56))
        rest=self.hand.bone.matrix_local.to_quaternion()
        self.hand.rotation_quaternion=rest.inverted()@Quaternion(self.axis,radians(axial))@self.wrist_local(angles)@rest
        self.angles=dict(angles)

    def solve_wrist(self,world):
        # Only one positional DOF is authorized here. Project onto the elbow arc under a fixed humerus.
        target=self.rig.matrix_world.inverted()@Vector(world)
        base=self.bend_world()
        pivot=base@self.lower.bone.head_local
        goal=base.to_3x3().inverted()@(target-pivot)
        inward=self.hinge.cross(self.axis)
        theta=degrees(atan2(goal.dot(inward),goal.dot(self.axis)))
        options=(min(LIMITS["elbow"][1],max(0.,theta)),0.,LIMITS["elbow"][1])
        dist=lambda angle: (Quaternion(self.hinge,radians(angle))@(self.axis*self.length)-goal).length_squared
        return min(options,key=dist)

    def feedback(self):
        base=self.bend_world().to_quaternion()
        lower=self.lower.matrix.to_quaternion()@self.lower.bone.matrix_local.to_quaternion().inverted()
        shaft=lower@self.axis
        axial_frame=(self.hand.matrix.to_quaternion()@self.hand.bone.matrix_local.to_quaternion().inverted()
                     @self.wrist_local(self.angles).inverted())
        radial=axial_frame@self.radial
        neutral=lower@(Quaternion(self.axis,radians(self.offset))@self.radial)
        twist=degrees(atan2(shaft.dot(neutral.cross(radial)),neutral.dot(radial)))*self.pron_sign
        forward=base@self.axis
        hinge=base@self.hinge
        flex=degrees(atan2(hinge.dot(forward.cross(shaft)),forward.dot(shaft)))
        hand_deform=self.hand.matrix.to_quaternion()@self.hand.bone.matrix_local.to_quaternion().inverted()
        unroll=Quaternion(self.axis,radians(-self.axial(self.angles)))
        longitudinal=(unroll@lower.inverted()@hand_deform)@self.axis
        wrist_flex=degrees(atan2(longitudinal.dot(self.palm),
                                 (longitudinal.dot(self.axis)**2+longitudinal.dot(self.radial)**2)**.5))
        wrist_dev=degrees(atan2(-longitudinal.dot(self.radial),longitudinal.dot(self.axis)))
        world=self.rig.matrix_world@self.hand.head
        return {"joint_values_deg":dict(self.angles),"elbow_measured_deg":flex,"pronation_measured_deg":twist,
                "wrist_flex_measured_deg":wrist_flex,"wrist_dev_measured_deg":wrist_dev,"wrist_m":list(world),"wrist_axis_world":list((self.rig.matrix_world.to_3x3()@
                    (self.hand.tail-self.hand.head)).normalized())}


class Surface:
    """A coordinate-matched patch; all other evaluated points are unchanged."""
    def __init__(self,motion,limb,basis):
        self.limb=limb
        self.motion=motion
        skin=motion.body
        group_names=[g.name for g in skin.vertex_groups]
        pose=motion.rig.pose.bones
        roots={f"{n}_{limb.side}" for n in ("arm_Upper","arm_UpperS","arm_Lower","arm_LowerS","hand")}
        origin=np.asarray(limb.lower.bone.head_local)
        axis=np.asarray(limb.axis)
        s=(basis-origin)@axis
        radial=basis-origin-s[:,None]*axis
        rows={i:{group_names[g.group]:g.weight for g in skin.data.vertices[i].groups
                    if (b:=pose.get(group_names[g.group])) is not None and b.bone.use_deform}
              for i in np.flatnonzero((s>=-.088)&(s<=limb.length+.048)&(norm(radial)<.072))}
        self.ids=np.asarray([i for i,row in rows.items() if sum(row.get(k,0.) for k in roots)>.82])
        self.basis=basis[self.ids]
        first,mapped=np.unique(np.round(self.basis,6),axis=0,return_index=True,return_inverse=True)[1:]
        self.first,self.mapping=first,mapped
        self.count=np.bincount(mapped)[:,None]
        self.s=s[self.ids]
        self.radial=radial[self.ids]
        self.axis=axis
        self.origin=origin
        self.names=sorted({n for i in self.ids for n in rows[i]})
        self.weights=np.array([[rows[i].get(n,0.) for n in self.names] for i in self.ids])
        self.weights/=self.weights.sum(axis=1,keepdims=True)
        self.rest=[pose[n].bone.matrix_local.inverted() for n in self.names]
        self.bones=[pose[n] for n in self.names]
        self.seam_ids=self.ids[self.count[mapped,0]>1]
        axial_wrist=self.s-limb.length
        self.elbow_fade=smooth((self.s+.081)/.054)*smooth((.061-self.s)/.045)
        self.wrist_fade=smooth((axial_wrist+.056)/.038)*smooth((.043-axial_wrist)/.028)
        self.shaft_fade=smooth((self.s-.010)/.048)*smooth((.040-axial_wrist)/.026)
        # Avoid finger roots. Wardrobe meshes are outside the patch.
        self.guard=smooth((.072-norm(self.radial))/.024)
        self.support=np.maximum.reduce((self.elbow_fade,self.wrist_fade,self.shaft_fade))*self.guard
        mesh=skin.data
        mesh.calc_loop_triangles()
        ids=np.full(len(basis),-1)
        ids[self.ids]=mapped
        triangles=ids[np.asarray([f.vertices[:] for f in mesh.loop_triangles])]
        triangles=triangles[(triangles>=0).all(axis=1)]
        triangles=triangles[(np.diff(np.sort(triangles,axis=1),axis=1)>0).all(axis=1)]
        q=self.basis[first][triangles]
        area=norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]))*.5
        self.tris=triangles[area>7e-9]
        self.area=area[area>7e-9]
        self.inner_elbow=(np.abs(self.s[first][self.tris])<.068).all(axis=1)
        self.elbow_blend=smooth((.076-self.s)/.024)*smooth((self.s+.084)/.023)
        self.valence=np.maximum(1,np.bincount(self.tris.ravel(),minlength=len(first)))[:,None]
        pairs=ids[np.asarray([edge.vertices[:] for edge in mesh.edges])]
        pairs=pairs[(pairs>=0).all(axis=1) & (pairs[:,0]!=pairs[:,1])]
        self.edges=np.unique(np.sort(pairs,axis=1),axis=0)
        self.edge_count=np.maximum(1,np.bincount(self.edges.ravel(),minlength=len(first)))[:,None]


    def target(self,current,angles):
        limb=self.limb
        matrices=[bone.matrix@inv for bone,inv in zip(self.bones,self.rest)]
        points=current[self.ids]
        lower=limb.lower.matrix@limb.lower.bone.matrix_local.inverted()
        a=np.asarray(lower.to_3x3())
        t=np.asarray(lower.translation)
        shaft=self.s/limb.length
        # The axial angle continues through the wrist seam. The hand and forearm
        # use the same wrist pivot, with the hand's bend faded in locally.
        phi=radians(limb.axial(angles))*smooth((shaft-.045)/.955)
        axial=(self.radial*np.cos(phi[:,None]) + np.cross(self.axis,self.radial)*np.sin(phi[:,None]))
        desired_shaft=(self.origin+self.s[:,None]*self.axis+axial)@a.T+t
        wrist_dist=self.s-limb.length
        articulate=smooth((wrist_dist+.037)/.065)
        wrist_origin=np.asarray(limb.hand.bone.head_local)
        d=self.basis-wrist_origin
        rotations=np.tile(np.asarray(limb.wrist_local(angles)),(len(points),1))
        rotations[:,1:]*=articulate[:,None]
        rotations[:,0]=1.+(rotations[:,0]-1.)*articulate
        rotations/=np.maximum(1e-8,norm(rotations))[:,None]
        bend=quat_rotate(rotations,d)-d
        roll=np.asarray((lower.to_quaternion()@Quaternion(limb.axis,radians(limb.axial(angles)))).to_matrix())
        desired_shaft+=bend@roll.T
        desired_dq=dual_skin(self.weights,matrices,self.basis)
        elbow=self.elbow_fade*(.64*smooth((angles["elbow"]-37)/83))
        bend=self.guard[:,None]*elbow[:,None]*(desired_dq-points)
        bend*=np.minimum(1.,.0065/np.maximum(1e-9,norm(bend)))[:,None]
        desired=points + self.guard[:,None]*self.shaft_fade[:,None]*.86*(desired_shaft-points)+bend
        group=np.zeros((len(self.first),3))
        np.add.at(group,self.mapping,desired)
        group/=self.count
        if angles["elbow"]>45 or hypot_angles(angles)>24:
            self.recover_areas(group)
            self.round_folds(group,angles)
        target=group[self.mapping]
        target=self.retain_elbow_profile(points,target)
        transforms=np.asarray([np.asarray(d.to_3x3()) for d in matrices])
        jac=np.einsum("vk,kij->vij",self.weights,transforms)
        jt=jac.transpose(0,2,1)
        delta=np.linalg.solve(jt@jac+np.eye(3)*.00003,jt@(target-points)[...,None])[...,0]
        limit=.048
        delta*=np.minimum(1.,limit/np.maximum(1e-9,norm(delta)))[:,None]
        return delta

    def retain_elbow_profile(self,points,target):
        # Keep the raw contour wherever adding the local correction would deepen a fold.
        # Use a continuous merit curve over the correction strength to avoid toggling at a frame.
        first=self.first
        tris=self.tris[self.inner_elbow]
        bind=self.area[self.inner_elbow]
        if not len(bind):
            return target
        base=points[first]
        change=(target-points)[first]*self.elbow_blend[first,None]
        start=target[first]-change
        def score(x):
            v=x[tris]
            rho=norm(np.cross(v[:,1]-v[:,0],v[:,2]-v[:,0]))*.5/bind
            small=np.maximum(0.,np.log(.47/np.maximum(.03,rho)))
            large=np.maximum(0.,np.log(np.maximum(.03,rho)/1.72))
            return float(np.mean(small**2+.45*large**2))
        neutral=score(start)
        options=np.array([0.,.25,.5,.75,1.])
        evidence=np.array([neutral-score(start+u*change) for u in options])
        weight=np.expm1(np.clip(evidence,0.,.1)*110)
        preferred=float(options@weight/(.9+sum(weight)))
        fell_back=(1.-preferred)*self.elbow_blend[:,None]
        return target-fell_back*(target-points)

    def recover_areas(self,x):
        # Compress the inner crease naturally and avoid rapid area collapse in its neighbours.
        face=self.tris
        mobility=(self.support[self.first]*np.maximum(self.elbow_fade,self.wrist_fade)[self.first])[face]
        for _ in range(5):
            v=x[face]
            normal=np.cross(v[:,1]-v[:,0],v[:,2]-v[:,0])
            twice=norm(normal)
            n=normal/np.maximum(1e-10,twice)[:,None]
            achieved=twice*.5
            aim=np.clip(achieved,self.area*.43,self.area*1.86)
            edge=v[:,[1,2,0]]-v[:,[2,0,1]]
            grad=.5*np.cross(edge,n[:,None,:])
            denom=(mobility*np.sum(grad**2,axis=2)).sum(axis=1)
            move=grad*((aim-achieved)/np.maximum(1e-10,denom))[:,None,None]*mobility[:,:,None]
            move*=np.minimum(1.,.0009/np.maximum(1e-8,norm(move)))[:,:,None]
            dx=np.zeros_like(x)
            np.add.at(dx,face.ravel(),move.reshape(-1,3))
            x+=.76*dx/self.valence


    def round_folds(self,x,angles):
        i,j=self.edges.T
        # Local paired steps retain the shoulder/upper arm and the hand boundary.
        base=x.copy()
        weight=np.maximum(self.elbow_fade*smooth((angles["elbow"]-50)/60.),
                          self.wrist_fade*smooth(hypot_angles(angles)/60.))[self.first,None]
        for _ in range(4):
            for gain in (.37,-.28):
                accum=np.zeros_like(x)
                np.add.at(accum,i,x[j])
                np.add.at(accum,j,x[i])
                x+=gain*weight*(accum/self.edge_count-x)
        delta=x-base
        x[:]=base+delta*np.minimum(1.,.0025/np.maximum(.000001,norm(delta)))[:,None]


def hypot_angles(angles):
    return float(np.hypot(angles["wrist"],angles["dev"]))


class DistalController:
    def __init__(self,motion):
        self.motion=motion
        self.basis=readco(motion.body.data.shape_keys.reference_key.data)
        self.key=motion.block.get(KEY)
        self.limbs={s:Limb(motion,s) for s in SIDES}
        self.surfaces={s:Surface(motion,l,self.basis) for s,l in self.limbs.items()}
        self.active=set()

    def disable(self):
        self.active.clear()
        if self.key:
            self.key.value=0.

    def geometry(self):
        self.key.value=0.
        bpy.context.view_layer.update()
        body=self.motion.body
        return readco(body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)

    def execute(self,command,*,correct=True):
        desired=requests(command)
        error={}
        clamp={}
        for side,angles in desired.items():
            limb=self.limbs[side]
            given=command.joints.get(side,{})
            clamp[side]=[name for name in given if abs(float(given[name])-angles[name])>1e-7]
            if side in command.wrist_targets:
                angles["elbow"]=limb.solve_wrist(command.wrist_targets[side])
            limb.pose(angles)
        self.active.update(desired)
        current=self.geometry()
        offsets={}
        if correct:
            points=self.basis.copy()
            for side in sorted(self.active):
                surf=self.surfaces[side]
                delta=surf.target(current,self.limbs[side].angles)
                points[surf.ids]+=delta
                offsets[side]=float(norm(delta).max()*1000)
            self.key.data.foreach_set("co",points.ravel())
            self.key.value=1.
        bpy.context.view_layer.update()
        state={s:self.limbs[s].feedback() for s in desired}
        for side,target in command.wrist_targets.items():
            error[side]=float(norm(np.asarray(state[side]["wrist_m"])-target)*1000)
        status="UNREACHABLE" if any(v>TARGET_TOLERANCE_M*1000 for v in error.values()) else (
               "LIMITED" if any(clamp.values()) else "REACHED")
        return {"status":status,"sides":state,"target_errors_mm":error,"limited_axes":clamp,
                "corrective_bind_delta_mm":offsets,"shoulder_context":"Fixed upstream pose"}
