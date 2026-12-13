"""Blender mesh evaluation and a scratch-only corrective transport witness."""
from math import radians

import bpy
import numpy as np

from .deformation import Corrective, Surface, corrective_outputs, paired_surface_gaps

WITNESS = "UES-2.0 wrist transport witness"
RULE = Corrective("left_wrist","flexion","compression",WITNESS,radians(1),radians(4),1.)


def coordinates(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    vertices = evaluated.data.vertices
    data = np.empty(len(vertices)*3,dtype=np.float32)
    vertices.foreach_get("co",data)
    coords = data.reshape((-1,3))
    matrix = np.asarray(evaluated.matrix_world,dtype=np.float32)
    return coords@matrix[:3,:3].T+matrix[:3,3]


def group_weights(obj,names):
    groups = {g.index for g in obj.vertex_groups if g.name in names}
    return np.array([sum(w.weight for w in v.groups if w.group in groups) for v in obj.data.vertices])


class Patch:
    """Capture an explicit supported skin patch in full mesh index space."""
    def __init__(self, obj, bone_names, *, threshold=.04):
        self.obj = obj
        self.reference = coordinates(obj)
        obj.data.calc_loop_triangles()
        triangles = np.array([tuple(t.vertices) for t in obj.data.loop_triangles])
        weighted = group_weights(obj,bone_names)>=threshold
        triangles = triangles[np.any(weighted[triangles],axis=1)]
        self.surface = Surface(self.reference,triangles)
        aliases = {}
        self.seams = []
        for index in self.surface.used:
            key = tuple(np.rint(self.reference[index]*1e5).astype(int))
            if key in aliases:
                self.seams.append((aliases[key],index))
            else:
                aliases[key]=index

    def measure(self, *, deep=False):
        pose = coordinates(self.obj)
        result = self.surface.compare(pose)
        result["coincident_vertex_candidates"] = (
            paired_surface_gaps(self.reference,pose,self.seams) if self.seams else None)
        if deep:
            result["orthographic_patch_silhouettes"] = self.surface.silhouettes(pose)
        return result


class Witness:
    """An opt-in quantity-limited scratch shape. It proves transport and cleanup."""
    def __init__(self, obj, wrist_name):
        if obj.data.shape_keys.key_blocks.get(WITNESS) is not None:
            raise ValueError("Scratch witness already exists")
        self.obj = obj
        self.key = obj.shape_key_add(name=WITNESS,from_mix=False)
        self.key.slider_min,self.key.slider_max = 0.,1.
        self.support = []
        weights = group_weights(obj,{wrist_name})
        for index,vert in enumerate(obj.data.vertices):
            if weights[index]>.35:
                self.key.data[index].co += vert.normal*(.0006*min(1.,weights[index]))
                self.support.append(index)
        if not self.support:
            self.close()
            raise ValueError("No left-wrist support vertices")

    def update(self, state):
        value = corrective_outputs((RULE,),state)[WITNESS]
        self.key.value = value
        return value

    def close(self):
        if self.key is not None:
            self.obj.shape_key_remove(self.key)
            self.key = None
