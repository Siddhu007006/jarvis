"""Bounded transport of the weighted cervical skin band in the disposable Lab."""
import numpy as np

from BlackPrince.arm22.surface import bone_map, safe_scale
from BlackPrince.head24.profile import HEAD, NECK
from BlackPrince.shoulder21.surface import triangles

SHAPE = "UES-2.4 cervical skin transport"
CAP_M = .0024


def smooth(t):
    t = np.clip(t, 0., 1.)
    return t*t*(3. - 2.*t)


class CervicalSurface:
    def __init__(self, skin, rig):
        if skin.data.shape_keys.key_blocks.get(SHAPE):
            raise ValueError("The cervical shape already has an owner")
        if not np.allclose(np.asarray(skin.matrix_world),np.asarray(rig.matrix_world)):
            raise ValueError("Cervical support requires common bind coordinates")
        self.skin = skin
        self.basis = np.array([tuple(v.co) for v in skin.data.shape_keys.key_blocks[0].data])
        neck, head = (np.asarray(rig.data.bones[k].head_local) for k in ("neck","head"))
        z = self.basis[:,2]
        fade = smooth((z-neck[2]+.009)/.019)*smooth((head[2]+.015-z)/.016)
        fade *= smooth((.058-np.abs(self.basis[:,0]))/.019)
        names = {g.index:g.name for g in skin.vertex_groups}
        rows = {}
        for i in np.flatnonzero(fade>.001):
            row = {names[v.group]:v.weight for v in skin.data.vertices[int(i)].groups if
                   (b := rig.data.bones.get(names[v.group])) is not None and b.use_deform and v.weight>0}
            total = sum(row.values())
            if total and row.get("neck",0.)/total>.04 and max(row.values())/total<.996:
                rows[i] = {k:v/total for k,v in row.items()}
        if not rows:
            raise ValueError("Pinned neck ring has no blended skin support")
        self.ids = np.array(list(rows),dtype=int)
        self.fade = fade[self.ids,None]
        self.bones = [rig.pose.bones[n] for n in sorted({k for row in rows.values() for k in row})]
        self.inv = [b.bone.matrix_local.inverted() for b in self.bones]
        self.weights = np.array([[row.get(b.name,0.) for b in self.bones] for row in rows.values()])
        axis = head-neck
        fraction = np.clip((self.basis[self.ids]-neck)@axis/float(axis@axis),0.,1.)
        self.axis_points = neck+np.outer(fraction,axis)
        self.radial = self.basis[self.ids]-self.axis_points
        faces = triangles(skin)
        self.faces = faces[np.isin(faces,self.ids).any(axis=1)]
        self.face_vertex_ids = np.unique(self.faces)
        self.coords = np.asarray(self.basis,dtype=np.float32).copy()
        self.shape = skin.shape_key_add(name=SHAPE,from_mix=False)
        self.shape.slider_min,self.shape.slider_max = 0.,1.

    def update(self, context, motor):
        self.shape.value = 0.
        active = any(abs(v)>1e-8 for k in (NECK,HEAD)
                     for v in motor.state.joints[k].orientation_xyzw[:3])
        if self.shape.mute or not active:
            return 0.
        context.view_layer.update()
        bones = [bone_map(b, inv) for b,inv in zip(self.bones,self.inv)]
        m = np.array([np.asarray(b) for b in bones])
        linear = np.einsum("ib,bjk->ijk",self.weights,m[:,:3,:3])
        translation = self.weights @ m[:,:3,3]
        current = np.einsum("ijk,ik->ij",linear,self.basis[self.ids])+translation
        blend_pivot = np.einsum("ijk,ik->ij",linear,self.axis_points)+translation
        q = np.array([tuple(b.to_quaternion()) for b in bones])
        q[q@q[0]<0] *= -1.
        averages = self.weights @ q
        averages /= np.linalg.norm(averages,axis=1)[:,None]
        imaginary = averages[:,1:]
        cross = 2.*np.cross(imaginary,self.radial)
        rigid_radial = self.radial + averages[:,:1]*cross + np.cross(imaginary,cross)
        delta = (blend_pivot+rigid_radial-current)*self.fade
        cap = np.minimum(1.,CAP_M/np.maximum(np.linalg.norm(delta,axis=1),1e-10))
        delta *= cap[:,None]
        # Back-project through local linear skinning. Fade the correction when
        # other soft-tissue changes would drive face normals toward collapse.
        offset = np.linalg.solve(linear,delta[...,None])[...,0]
        posed = self.basis.copy()
        evaluated = self.skin.evaluated_get(context.evaluated_depsgraph_get())
        posed[self.face_vertex_ids] = [tuple(evaluated.data.vertices[int(i)].co) for i in self.face_vertex_ids]
        scale = safe_scale(posed,np.einsum("ijk,ik->ij",linear,offset),self.faces,self.ids)
        self.coords[self.ids] = self.basis[self.ids]+scale*offset
        self.shape.data.foreach_set("co",self.coords.ravel())
        self.shape.value = 1.
        return float(np.linalg.norm(delta,axis=1).max()*scale)

    def close(self):
        if self.shape is not None:
            self.skin.shape_key_remove(self.shape)
            self.shape = None
