"""Independent Blender BVH intersection screen, separated by surface category."""
import numpy as np
from mathutils.bvhtree import BVHTree
from mathutils import Vector

from black_prince_movement_lab.contact_motion import SIDES, ContactController
from black_prince_movement_lab.distal import Limb
from black_prince_movement_lab.distal_contract import NEUTRAL


def bind_controller(m):
    m.rig.animation_data.action = None
    m.body.animation_data.action = None
    m.body.data.shape_keys.animation_data.action = None
    m.raw(m.rotations({s:{"abd":31.,"elbow":15.} for s in SIDES}),{})
    for side in SIDES:
        Limb(m,side).pose(NEUTRAL)
    import bpy
    bpy.context.view_layer.update()
    return ContactController(m)


def choose(obj, selector):
    groups = {v.index for v in obj.vertex_groups if selector(v.name)}
    values = np.array([sum(g.weight for g in v.groups if g.group in groups)>.55 for v in obj.data.vertices])
    obj.data.calc_loop_triangles()
    return np.asarray([tuple(t.vertices) for t in obj.data.loop_triangles if all(values[i] for i in t.vertices)])


def get_points(ob):
    import bpy
    obj = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
    verts = np.empty(len(obj.data.vertices)*3,dtype=np.float32)
    obj.data.vertices.foreach_get("co",verts)
    matrix = np.asarray(obj.matrix_world)
    return verts.reshape((-1,3))@matrix[:3,:3].T+matrix[:3,3]


class Screen:
    def __init__(self, motion):
        self.motion = motion
        self.limbs = {s:choose(motion.body,lambda n:n.endswith("_"+s) and
                      n.startswith(("arm_Lower","hand","thumb","index","middle","ring","little"))) for s in SIDES}
        self.cloth = choose(motion.cloth,lambda g:g.startswith(("hips","skirt","spine","chest","breasts","chestribbon")))
        self.torso = choose(motion.body,lambda g:g.startswith(("hips","spine","chest","breasts","leg_Upper","shoulder")))
        assert len(self.cloth) and len(self.torso) and all(len(t) for t in self.limbs.values())

    def check(self):
        skin = get_points(self.motion.body)
        cloth = get_points(self.motion.cloth)
        # Use world-space render geometry rather than controller proxies.
        body = BVHTree.FromPolygons(skin,self.torso,all_triangles=True)
        garment = BVHTree.FromPolygons(cloth,self.cloth,all_triangles=True)
        arms = {s:BVHTree.FromPolygons(skin,self.limbs[s],all_triangles=True) for s in SIDES}
        results = {}
        for s in SIDES:
            for label, tree in (("body",body),("clothing",garment)):
                overlap = arms[s].overlap(tree)
                results[s+":"+label] = len(overlap)
                if overlap:
                    relevant = np.unique(self.limbs[s][[i for i,j in overlap]])
                    depths = []
                    # Open shells do not supply reliable inside signs. This is
                    # depth of locally behind-normal samples of crossing triangles.
                    for v in skin[relevant]:
                        position,normal,_,dist = tree.find_nearest(Vector(v))
                        if position and normal.dot(Vector(v)-position)<0:
                            depths.append(dist*1000)
                    results[s+":"+label+":depth_mm"] = round(max(depths,default=0.),3)
        results["opposing limbs"] = len(arms["L"].overlap(arms["R"]))
        return results

