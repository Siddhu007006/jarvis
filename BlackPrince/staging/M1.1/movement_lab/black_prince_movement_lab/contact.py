"""Sampled collision and intended contact on the rig's evaluated surfaces."""
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .motion import readco
from .motor_contract import DIGITS, SIDES

PENETRATION_M = .003
CONTACT_M = .005
OBJECT_DEPTH_M = .0008


def signed_distance(x, target):
    relative = np.asarray(x)-np.asarray(target.center)
    if target.shape == "sphere":
        return np.linalg.norm(relative, axis=-1)-target.radius
    axial = relative@np.asarray(target.axis)
    radial = relative-axial[...,None]*np.asarray(target.axis)
    d = np.stack((np.linalg.norm(radial,axis=-1)-target.radius, np.abs(axial)-target.half_length),axis=-1)
    return np.linalg.norm(np.maximum(d,0),axis=-1)+np.minimum(d.max(axis=-1),0)


def pair_gap(a, b):
    return float(np.min(np.linalg.norm(a[:,None,:]-b[None,:,:],axis=2)))


class Surface:
    def __init__(self, triangles):
        self.ids, inv = np.unique(triangles, return_inverse=True)
        self.triangles = inv.reshape(-1,3).tolist()

    def tree(self, coordinates):
        return BVHTree.FromPolygons(coordinates[self.ids].tolist(), self.triangles, all_triangles=True)


def crossing(first, ids, first_tree, other_tree):
    # This deliberately avoids assuming a closed skin volume for the skirt.
    if not first_tree.overlap(other_tree):
        return 0.
    maximum = 0.
    for coord in first[ids]:
        location, normal, _, distance = other_tree.find_nearest(coord, .025)
        if location is not None and normal.dot(location-Vector(coord)) > 1e-7:
            maximum = max(maximum, distance)
    return maximum


class ContactGeometry:
    def __init__(self, motion):
        self.motion = motion
        skin, cloth = motion.body.data, motion.cloth.data
        skin.calc_loop_triangles()
        cloth.calc_loop_triangles()
        t = np.asarray([tuple(f.vertices) for f in skin.loop_triangles])
        c = np.asarray([tuple(f.vertices) for f in cloth.loop_triangles])
        bind = readco(skin.vertices)
        group_names = [g.name for g in motion.body.vertex_groups]
        rows = [[(group_names[g.group], g.weight) for g in v.groups] for v in skin.vertices]
        dominant = np.asarray([max(row,key=lambda p:p[1])[0] if row else "" for row in rows])
        arm_prefix = ("arm_","hand",*DIGITS)
        fore_prefix = ("arm_Lower","hand",*DIGITS)
        arm_weight = np.asarray([sum(w for group,w in row if group.startswith(arm_prefix)) for row in rows])
        torso = arm_weight < .12
        self.torso = Surface(t[torso[t].all(axis=1)])
        self.clothing = Surface(c)
        self.hands, self.forearms, self.pads, self.fingers = {},{},{},{}
        self.digit_surfaces = {}
        for side in SIDES:
            same = np.char.endswith(dominant,"_"+side)
            hand = same & np.logical_or.reduce([np.char.startswith(dominant,p) for p in ("hand",*DIGITS)])
            fore = same & np.logical_or.reduce([np.char.startswith(dominant,p) for p in fore_prefix])
            self.hands[side] = Surface(t[hand[t].all(axis=1)])
            self.forearms[side] = Surface(t[fore[t].all(axis=1)])
            palm = (dominant==f"hand_{side}") & (bind[:,2]<motion.rig.data.bones[f"hand_{side}"].head_local.z)
            self.pads[side,"palms"] = np.flatnonzero(palm)
            for digit in DIGITS:
                b = motion.rig.data.bones[f"{digit}3_{side}"]
                ray = bind-np.asarray(b.head_local)
                projected = ray@np.asarray((b.tail_local-b.head_local).normalized())
                ids = np.flatnonzero((dominant==b.name) & (projected>b.length*.62) & (ray[:,2]<.004))
                self.pads[side,digit] = ids if len(ids) else np.flatnonzero(dominant==b.name)
                df = same & np.char.startswith(dominant,digit)
                self.fingers[side,digit] = np.flatnonzero(df)
                self.digit_surfaces[side,digit] = Surface(t[df[t].all(axis=1)])
        if not all(len(ids) for ids in self.pads.values()):
            raise RuntimeError("Expected nonempty mapped pads for each hand")

    def evaluated(self, include_cloth=True):
        graph = bpy.context.evaluated_depsgraph_get()
        m = self.motion
        def transformed(obj):
            evaluated = obj.evaluated_get(graph)
            raw = readco(evaluated.data.vertices)
            matrix = np.asarray(evaluated.matrix_world)
            return raw@matrix[:3,:3].T+matrix[:3,3]
        skin = transformed(m.body)
        cloth = transformed(m.cloth) if include_cloth else None
        return skin, cloth

    def collisions(self, skin, cloth, grips, pinches=None):
        body_tree = self.torso.tree(skin)
        cloth_tree = self.clothing.tree(cloth)
        hands = {s:self.hands[s].tree(skin) for s in SIDES}
        result = {}
        for side, forearm in self.forearms.items():
            tree = forearm.tree(skin)
            result[f"{side}:body"] = crossing(skin,forearm.ids,tree,body_tree)
            result[f"{side}:clothing"] = crossing(skin,forearm.ids,tree,cloth_tree)
            if side in grips:
                result[f"{side}:object"] = max(0.,-float(signed_distance(skin[self.hands[side].ids],grips[side]).min()))
        result["hands"] = max(crossing(skin,self.hands["L"].ids,hands["L"],hands["R"]),
                              crossing(skin,self.hands["R"].ids,hands["R"],hands["L"]))
        for side,digit in (pinches or {}).items():
            a,b = self.digit_surfaces[side,"thumb"], self.digit_surfaces[side,digit]
            tree_a,tree_b = a.tree(skin),b.tree(skin)
            result[f"{side}:pinch"] = max(crossing(skin,a.ids,tree_a,tree_b),
                                          crossing(skin,b.ids,tree_b,tree_a))
        return {k:round(v*1000,4) for k,v in result.items()}

    def feedback(self, skin, cmd):
        results = {}
        for side, obj in cmd.grips.items():
            digits = {}
            for digit in DIGITS:
                pad = signed_distance(skin[self.pads[side,digit]],obj)
                surface = signed_distance(skin[self.fingers[side,digit]],obj)
                digits[digit] = {"gap_mm":round(float(np.abs(pad).min())*1000,4),
                                 "inside_mm":round(max(0.,-float(surface.min()))*1000,4)}
            results[f"{side}:grip"] = digits
        for side,digit in cmd.pinches.items():
            gap = pair_gap(skin[self.pads[side,"thumb"]],skin[self.pads[side,digit]])
            results[f"{side}:thumb:{digit}"] = {"gap_mm":round(gap*1000,4)}
        if cmd.bilateral_contact != "none":
            gap = pair_gap(skin[self.pads["L",cmd.bilateral_contact]],skin[self.pads["R",cmd.bilateral_contact]])
            results[f"both:{cmd.bilateral_contact}"] = {"gap_mm":round(gap*1000,4)}
        return results
