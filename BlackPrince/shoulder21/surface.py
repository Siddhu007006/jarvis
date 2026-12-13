"""Blender mirror and a bounded, reversible correction of the known R6 front rim."""
from mathutils import Quaternion
import numpy as np

from BlackPrince.ues2.blender_surface import coordinates
from .profile import SIDES, key, physical_local

RIM = {"left": ((4213,41),(4356,137),(4223,81)),
       "right": ((4436,245),(4566,340),(4446,283))}
SHAPE = "UES-2.1 localized front rim"
MAX_M = .005


def mirror(rig, motor):
    """Mirror only rotations published by the motor, never raw chart coordinates."""
    anatomy = motor.kinematics.anatomy
    poses = motor.state.pose.transforms
    for name in anatomy.preview:
        segment = anatomy.segments[name]
        x,y,z,w = physical_local(poses[segment.parent].orientation_xyzw,
                                 segment.rest.orientation_xyzw, poses[name].orientation_xyzw)
        rig.pose.bones[segment.bone].rotation_quaternion = Quaternion((w,x,y,z))


def triangles(obj):
    obj.data.calc_loop_triangles()
    return np.array([tuple(t.vertices) for t in obj.data.loop_triangles])


def normals(coords, faces):
    p = coords[faces]
    return np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])


def rim_gaps(body, cloth):
    return {side:[float(np.linalg.norm(body[a]-cloth[b])) for a,b in pairs]
            for side,pairs in RIM.items()}


class RimCorrective:
    def __init__(self, body, cloth, rig):
        self.body, self.cloth, self.rig = body,cloth,rig
        self.pairs = tuple(pair for side in SIDES for pair in RIM[side])
        self.indices = np.array([a for a,_ in self.pairs])
        faces = triangles(body)
        self.faces = faces[np.isin(faces,self.indices).any(axis=1)]
        self.used = np.unique(self.faces)
        self.bind_gaps = np.array([g for gaps in rim_gaps(coordinates(body),coordinates(cloth)).values()
                                   for g in gaps])
        if body.data.shape_keys is None or body.data.shape_keys.key_blocks.get(SHAPE) is not None:
            raise ValueError("Expected original body shape keys")
        if float(self.bind_gaps.max())>.00008:
            raise ValueError(f"R6 front rim binding mismatch: {self.bind_gaps}")
        mods = [m for m in body.modifiers if m.show_viewport]
        if (len(mods)!=1 or mods[0].type!="ARMATURE" or mods[0].object!=rig
                or mods[0].use_deform_preserve_volume or mods[0].use_bone_envelopes):
            raise ValueError("Expected original linear armature deformation")
        self.influences = []
        for index in self.indices:
            influence = []
            for g in body.data.vertices[int(index)].groups:
                name = body.vertex_groups[g.group].name
                bone = rig.pose.bones.get(name)
                if bone and bone.bone.use_deform and g.weight>0.:
                    influence.append((bone,g.weight))
            if not influence:
                raise ValueError("Incomplete front rim skin weights")
            total=sum(w for _,w in influence)
            self.influences.append([(b,np.float64(w/total)) for b,w in influence])
        self.shape = body.shape_key_add(name=SHAPE,from_mix=False)
        self.original = [self.shape.data[int(i)].co.copy() for i in self.indices]
        self.relative_base = self.shape.relative_key
        self.last = {"applied":0,"scale":0.}

    def update(self, context, neutral=False):
        context.view_layer.update()
        self.shape.value=0.
        if neutral:
            self.last={"applied":0,"scale":0.}
            context.view_layer.update()
            return
        context.view_layer.update()
        skin,cloth=coordinates(self.body),coordinates(self.cloth)
        offsets=[]
        for k,(a,b) in enumerate(self.pairs):
            delta=cloth[b].astype(float)-skin[a]
            distance=np.linalg.norm(delta)
            offsets.append(delta*(min(MAX_M,max(0.,distance-self.bind_gaps[k]-.0004))/distance)
                           if distance>1e-9 else np.zeros(3))
        offsets=np.array(offsets)
        orig=normals(skin,self.faces)
        # Test original-pose orientation and area before writing any mirror shape coordinates.
        # Existing compression outside this tiny front rim remains a diagnostic outcome.
        pose=skin.astype(float)
        pose[self.indices]=skin[self.indices]+offsets
        plus=normals(pose,self.faces)
        pose[self.indices]=skin[self.indices]-offsets
        minus=normals(pose,self.faces)
        linear=(plus-minus)*.5
        quadratic=(plus+minus)*.5-orig
        loss=np.maximum(0.,-np.einsum("ij,ij->i",orig,linear))
        loss+=np.maximum(0.,-np.einsum("ij,ij->i",orig,quadratic))
        size2=np.einsum("ij,ij->i",orig,orig)
        # The adverse quadratic term can lose at most f times its full value
        # over f in [0,1]. Use a continuous weighted cap rather than step changes.
        limiting=np.maximum(0.,.40*size2[loss>1e-20])/loss[loss>1e-20]
        factor=float(np.min(limiting,initial=1.))
        if factor<=0. or not np.any(factor*np.linalg.norm(offsets,axis=1)>2e-7):
            self.last={"applied":0,"scale":0.}
            return
        convert=self.rig.matrix_world.inverted()@self.body.matrix_world
        rig_rot=np.asarray(self.rig.matrix_world.to_3x3())
        body_to_rig=np.asarray(convert.to_3x3())
        local=[]
        for offset,influences in zip(offsets,self.influences):
            deform=sum(w*np.asarray((bone.matrix@bone.bone.matrix_local.inverted()).to_3x3())
                       for bone,w in influences)
            mapping=rig_rot@deform@body_to_rig
            if abs(np.linalg.det(mapping))<.15:
                self.last={"applied":0,"scale":0.}
                return
            local.append(np.linalg.solve(mapping,offset*factor))
        for index,original,delta in zip(self.indices,self.original,local):
            point=self.shape.data[int(index)]
            point.co=tuple(float(a+b) for a,b in zip(original,delta))
        self.shape.value=1.
        context.view_layer.update()
        self.last={"applied":int(np.sum(np.linalg.norm(offsets,axis=1)>2e-7)),"scale":factor}

    def close(self):
        self.body.shape_key_remove(self.shape)
