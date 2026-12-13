"""Verify evaluated distal skin against actual wearer and garment triangles."""
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


def chosen(obj, predicate):
    groups = {group.index for group in obj.vertex_groups if predicate(group.name)}
    vertices = np.array([sum(w.weight for w in v.groups if w.group in groups)>.55 for v in obj.data.vertices])
    obj.data.calc_loop_triangles()
    return [tuple(t.vertices) for t in obj.data.loop_triangles if all(vertices[i] for i in t.vertices)]


def coords(obj, graph):
    evaluated = obj.evaluated_get(graph)
    array = np.empty(len(evaluated.data.vertices)*3,dtype=np.float32)
    evaluated.data.vertices.foreach_get("co",array)
    tf = np.asarray(evaluated.matrix_world)
    return array.reshape((-1,3)) @ tf[:3,:3].T + tf[:3,3]


class EvaluatedCollision:
    def __init__(self, motion, sides):
        self.motion = motion
        self.arms = {s:chosen(motion.body,lambda n:n.endswith("_"+s) and
                     n.startswith(("arm_Lower","hand","thumb","index","middle","ring","little"))) for s in sides}
        self.body = chosen(motion.body,lambda g:g.startswith(("hips","spine","chest","breasts","leg_Upper","shoulder")))
        self.garment = chosen(motion.cloth,lambda g:g.startswith(("hips","skirt","spine","chest","breasts","chestribbon")))
        if not self.body or not self.garment or not all(self.arms.values()):
            raise ValueError("Evaluated collision surface topology is missing")
        graph = bpy.context.evaluated_depsgraph_get()
        self.fixed = {"body":BVHTree.FromPolygons(coords(motion.body,graph),self.body,all_triangles=True),
                      "garment":BVHTree.FromPolygons(coords(motion.cloth,graph),self.garment,all_triangles=True)}

    def collisions(self):
        skin = coords(self.motion.body,bpy.context.evaluated_depsgraph_get())
        arms = {s:BVHTree.FromPolygons(skin,tri,all_triangles=True) for s,tri in self.arms.items()}
        return {**{s+":"+key:len(arm.overlap(tree)) for s,arm in arms.items() for key,tree in self.fixed.items()},
                "opposing":len(arms["L"].overlap(arms["R"]))}

