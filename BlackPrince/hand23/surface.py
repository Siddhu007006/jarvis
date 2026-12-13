"""Apply the motor's native hand pose and a scratch-only palm transport shape."""
from mathutils import Quaternion
import numpy as np

from BlackPrince.arm22.surface import CAP_M, bone_map, magnitude, safe_scale, turn
from BlackPrince.shoulder21.profile import physical_local
from BlackPrince.shoulder21.surface import triangles
from BlackPrince.ues.anatomy import inverse, rotate, sub
from BlackPrince.ues2.blender_surface import coordinates

SHAPE = "UES-2.3 palm continuity"
MAX_SHIFT_M = .006


def mirror(rig,motor):
    anatomy,snapshot=motor.kinematics.anatomy,motor.state.pose.transforms
    for key in anatomy.visual:
        part=anatomy.segments[key]
        pose,parent=snapshot[key],snapshot[part.parent]
        rest=part.rest
        x,y,z,w=physical_local(parent.orientation_xyzw,rest.orientation_xyzw,pose.orientation_xyzw)
        b=rig.pose.bones[part.bone]
        b.rotation_quaternion=Quaternion((w,x,y,z))
        local=rotate(inverse(parent.orientation_xyzw),sub(pose.position_m,parent.position_m))
        b.location=rotate(inverse(rest.orientation_xyzw),sub(local,rest.position_m))


def smooth(values):
    t=np.clip(values,0.,1.)
    return t*t*(3.-2.*t)


class PalmPatch:
    def __init__(self,body,rig,frame,basis,faces):
        self.frame=frame
        q=frame.base.orientation_xyzw
        to_hand=np.array([rotate(q,a) for a in ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))]).T
        xyz=(basis-frame.base.position_m) @ to_hand
        s=xyz @ frame.axis
        lateral=xyz @ frame.radial
        h=xyz @ frame.palmar
        wrist=frame.body.segments[frame.wrist].bone
        eligible=(s>.007)&(s<frame.palm_length+.012)&(abs(lateral)<.043)&(abs(h)<.040)
        rows={}
        hand_weights=[]
        for i in np.flatnonzero(eligible):
            row={body.vertex_groups[g.group].name:g.weight for g in body.data.vertices[int(i)].groups
                 if (b:=rig.pose.bones.get(body.vertex_groups[g.group].name)) is not None and b.bone.use_deform}
            total=sum(row.values())
            if total and row.get(wrist,0.)/total>.55:
                rows[i]={k:w/total for k,w in row.items()}
                hand_weights.append(row[wrist]/total)
        self.ids=np.array(list(rows),dtype=int)
        if not len(self.ids):
            raise ValueError("The pinned palm support is missing")
        self.xyz=xyz[self.ids]
        self.faces=faces[np.isin(faces,self.ids).any(axis=1)]
        self.bones=[rig.pose.bones[k] for k in sorted({k for r in rows.values() for k in r})]
        self.inv=[b.bone.matrix_local.inverted() for b in self.bones]
        self.weights=np.array([[rows[i].get(b.name,0.) for b in self.bones] for i in self.ids])
        self.gain=np.asarray(hand_weights)*smooth((s[self.ids]-.007)/.020)*smooth(
            (frame.palm_length+.012-s[self.ids])/.020)
        self.along=s[self.ids]
        self.side=lateral[self.ids]
        self.reach=np.clip(self.along/frame.palm_length,0.,1.)
        self.gains=(.84*np.clip(-self.side/.032,0.,1.)+.29*np.clip(self.side/.024,0.,1.))
        self.axis=np.asarray(frame.axis)
        self.hinge=self.axis*frame.palm_length*.23
        self.cup_axis=np.cross(frame.radial,frame.palmar)
        self.center=np.outer(self.along,self.axis)

    def evaluate(self,current,goal,wrist):
        f=self.frame
        transverse,longitudinal=goal.palm
        q=wrist.orientation_xyzw
        matrix=np.array([rotate(q,a) for a in ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))]).T
        lateral=self.center+turn(self.xyz-self.center,self.cup_axis,
                                 transverse*self.gains*self.reach*np.sign(self.side))
        warped=self.hinge+turn(lateral-self.hinge,np.array(f.wrist_axes[0]),longitudinal*self.reach)
        # The LBS palm already receives some rays' movement. Adjust the hand-
        # dominated vertices only, from their observed position toward the same chart.
        target=warped@matrix.T+np.array(wrist.position_m)
        delta=(target-current[self.ids])*self.gain[:,None]
        delta*=np.minimum(1.,MAX_SHIFT_M/np.maximum(magnitude(delta),1e-9))[:,None]
        delta*=safe_scale(current,delta,self.faces,self.ids)
        values=[np.asarray(bone_map(b,i).to_3x3()) for b,i in zip(self.bones,self.inv)]
        jac=np.einsum("vk,kab->vab",self.weights,values)
        tr=jac.transpose(0,2,1)
        return np.linalg.solve(tr@jac+np.eye(3)*.0001,tr@delta[...,None])[...,0]


class PalmCorrective:
    def __init__(self,body,rig,anatomy):
        self.body=body
        if body.data.shape_keys.key_blocks.get(SHAPE):
            raise ValueError("The scratch palm shape already exists")
        basis=body.data.shape_keys.reference_key.data
        self.basis=np.empty((len(basis),3),dtype=np.float32)
        basis.foreach_get("co",self.basis.reshape(-1))
        for ob in (rig,body):
            if not np.allclose(np.array(ob.matrix_world),np.eye(4),atol=2e-6,rtol=0.):
                raise ValueError("The pinned rig coordinates changed")
        faces=triangles(body)
        self.patches={s:PalmPatch(body,rig,h,self.basis,faces) for s,h in anatomy.hands.items()}
        if np.intersect1d(*(p.ids for p in self.patches.values())).size:
            raise ValueError("Palm patch supports overlap")
        self.shape=body.shape_key_add(name=SHAPE,from_mix=False)

    def update(self,context,motor):
        self.shape.value=0.
        context.view_layer.update()
        if self.shape.mute:
            return
        states=motor.kinematics.anatomy.hand_goals(motor.state)
        if all(h.palm==(0.,0.) for h in states.values()):
            return
        coords=self.basis.copy()
        live=coordinates(self.body)
        for side,patch in self.patches.items():
            if states[side].palm!=(0.,0.):
                wrist=motor.state.pose.transforms[patch.frame.wrist]
                coords[patch.ids]+=patch.evaluate(live,states[side],wrist)
        self.shape.data.foreach_set("co",coords.reshape(-1))
        self.shape.value=1.
        context.view_layer.update()

    def close(self):
        self.body.shape_key_remove(self.shape)
