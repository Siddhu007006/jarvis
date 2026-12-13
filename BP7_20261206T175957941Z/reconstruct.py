"""Build the BP7 diagnostic candidate from the original FourIssue preview in Blender."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

OUT = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
SOURCE = Path(bpy.data.filepath).resolve()
EXPECTED = "43cd75a3188235e2fdf422308cd66193eb879e5d3392cc1266b0484846790201"
SCENE = bpy.context.scene
RIG = bpy.data.objects["Armature"]
BODY = bpy.data.objects["body"]
CLOTH = bpy.data.objects["cloth1"]
SIDES = ("L", "R")
FRAMES = (1, 19, 28, 37, 46, 55, 64, 73, 85, 97, 109, 118, 127, 136,
          145, 157, 169, 181, 190, 199, 208, 217, 223, 229, 235, 241,
          247, 253, 259, 265, 274, 283, 301, 310, 319, 328, 337)
WRIST_CONTACT = (229, 253, 265)
MODE = next(iter(sys.argv[sys.argv.index("--") + 2:]), "r1")
if MODE not in {"r1", "r2", "r3", "r4"}:
    raise ValueError(f"Unknown reconstruction revision: {MODE}")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bone(kind, side):
    return RIG.pose.bones[f"{kind}_{side}"]


def at(frame):
    SCENE.frame_set(frame)
    bpy.context.view_layer.update()


def vecs(vertices, field="co"):
    result = np.empty(len(vertices) * 3, dtype=np.float32)
    vertices.foreach_get(field, result)
    return result.reshape(-1, 3).astype(np.float64)


def evaluated(obj):
    evaluated_obj = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated_obj.to_mesh()
    try:
        if len(mesh.vertices) != len(obj.data.vertices):
            raise ValueError(f"Unexpected evaluated topology on {obj.name}")
        coords = vecs(mesh.vertices)
        return coords, vecs(mesh.vertices, "normal")
    finally:
        evaluated_obj.to_mesh_clear()


def unit(v):
    return v / np.linalg.norm(v)


def smooth(v):
    v = np.clip(v, 0, 1)
    return v * v * (3 - 2 * v)


class Skin:
    def __init__(self, obj):
        self.obj = obj
        self.base = vecs(obj.data.vertices)
        self.bind = np.array(RIG.matrix_world.inverted() @ obj.matrix_world)
        self.xyz = self.base @ self.bind[:3, :3].T + self.bind[:3, 3]
        self.names = [g.name for g in obj.vertex_groups if (b := RIG.data.bones.get(g.name)) and b.use_deform]
        self.idx = {name: i for i, name in enumerate(self.names)}
        self.w = np.array(list(self.read_weights()))
        self.old = self.w.copy()
        self.adj = [set() for _ in self.xyz]
        self.edges = np.array([tuple(edge.vertices) for edge in obj.data.edges], dtype=int)
        for a, b in self.edges:
            self.adj[a].add(b)
            self.adj[b].add(a)
        # UV seams are duplicated in this asset. Keep coincident bind coordinates
        # continuous when reconstructing a shared shoulder or elbow contour.
        _, self.seam = np.unique(np.round(self.xyz / 0.000002).astype(int), axis=0, return_inverse=True)
        self.seam = self.seam.ravel()
        self.seam_counts = np.bincount(self.seam)
        self.patch = {
            side: np.array([next((g.weight for g in v.groups
                                 if obj.vertex_groups[g.group].name == f"BP4_ShoulderVolume_{side}"), 0.)
                            for v in obj.data.vertices])
            for side in SIDES
        }

    def read_weights(self):
        groups = [self.idx.get(g.name) for g in self.obj.vertex_groups]
        for v in self.obj.data.vertices:
            row = [0.] * len(self.names)
            for g in v.groups:
                i = groups[g.group]
                if i is not None:
                    row[i] = g.weight
            yield row

    def axial(self, side, joint):
        pb = bone(joint, side)
        origin = np.asarray(pb.bone.head_local)
        axis = unit(np.asarray(pb.bone.tail_local) - origin)
        offset = self.xyz - origin
        x = offset @ axis
        radius = np.linalg.norm(offset - x[:, None] * axis, axis=1)
        return origin, axis, x, radius

    def polish_shoulder(self):
        # BP6 shoulder_090 seed, restricted to the anatomical shoulder mask.
        masks = {}
        for side in SIDES:
            _, _, x, radius = self.axial(side, "arm_Upper")
            tubular = (np.abs(x) < .075) & (radius < .080) & (self.xyz[:, 0] * (1 if side == "L" else -1) > .045)
            if self.obj == BODY:
                masks[side] = (self.patch[side] > .15) & tubular
            else:
                # Only sleeve seam vertices with an actual proximal arm contribution.
                masks[side] = tubular & (self.w[:, self.idx[f"arm_Upper_{side}"]] > .035)
        ids = np.flatnonzero(masks["L"] | masks["R"])
        neighbors = []
        for i in ids:
            ids_at_seam = np.flatnonzero(self.seam == self.seam[i])
            links = sorted(set().union(*(self.adj[k] for k in ids_at_seam)) - set(ids_at_seam))
            if links:
                weights = 1 / np.maximum(.001364, np.linalg.norm(self.xyz[links] - self.xyz[i], axis=1))
                neighbors.append((i, links, weights / weights.sum()))
        for _ in range(12):
            nxt = self.w.copy()
            for i, links, blend in neighbors:
                nxt[i] = .1 * self.old[i] + .9 * (blend @ self.w[links])
            self.w = nxt
        return masks

    def polish_elbow(self):
        masks = {}
        for side in SIDES:
            _, _, x, radius = self.axial(side, "arm_Lower")
            upper = [self.idx[name + "_" + side] for name in ("arm_Upper", "arm_UpperS") if name + "_" + side in self.idx]
            lower = [self.idx[name + "_" + side] for name in ("arm_Lower", "arm_LowerS") if name + "_" + side in self.idx]
            ids = upper + lower
            if not ids:
                masks[side] = np.zeros(len(self.xyz))
                continue
            band = .066
            width = .048
            mask = (1 - smooth((np.abs(x) - width) / (band - width))) * (1 - smooth((radius - .045) / .02))
            influenced = self.w[:, ids].sum(axis=1)
            mask *= smooth((influenced - .65) / .28)
            masks[side] = mask
            active = np.flatnonzero(mask > 1e-5)
            # Restore a continuous flexion gradient across the elbow. Keep existing
            # distal, proximal and non-arm influences at the outer boundary.
            fraction = smooth((x[active] + width) / (2 * width))
            scale = mask[active, None]
            self.w[np.ix_(active, ids)] *= 1 - scale
            self.w[active, self.idx[f"arm_Upper_{side}"]] += influenced[active] * (1 - fraction) * scale[:, 0]
            self.w[active, self.idx[f"arm_Lower_{side}"]] += influenced[active] * fraction * scale[:, 0]
        return masks

    def write_weights(self):
        touched = np.max(np.abs(self.old - self.w), axis=1) > 1e-7
        for i in np.flatnonzero(touched):
            row = self.w[i]
            row[np.argsort(row)[:-4]] = 0
            row *= self.old[i].sum() / max(1e-12, row.sum())
            for j in np.flatnonzero(np.abs(row - self.old[i]) > 1e-7):
                group = self.obj.vertex_groups[self.names[j]]
                if row[j] <= 1e-8:
                    group.remove([int(i)])
                else:
                    group.add([int(i)], float(row[j]), "REPLACE")
        return int(touched.sum())

    def transform(self, name):
        pb = RIG.pose.bones[name]
        return np.array(pb.matrix @ pb.bone.matrix_local.inverted())

    def matrices(self, ids):
        transforms = np.array([self.transform(n) for n in self.names])
        weights = self.w[ids]
        return np.einsum("ij,jkl->ikl", weights / weights.sum(axis=1)[:, None], transforms)

    def correction(self, shoulder, elbow, contact_pads=None):
        posed, _ = evaluated(self.obj)
        actual = posed @ self.bind[:3, :3].T + self.bind[:3, 3]
        deltas = np.zeros_like(actual)
        active = np.zeros(len(actual), dtype=bool)
        for side in SIDES:
            for joint, parent, half, mask, strength in (
                ("arm_Upper", "shoulder", .039, shoulder[side], .55 if MODE == "r1" else .71),
                ("arm_Lower", "arm_Upper", .055, elbow[side], .78 if MODE == "r1" else .89),
            ):
                pb = bone(joint, side)
                before = self.transform(f"{parent}_{side}")
                after = self.transform(pb.name)
                rot0, rot1 = (Matrix(m[:3, :3].tolist()).to_quaternion() for m in (before, after))
                angle = rot0.rotation_difference(rot1).angle
                angle = min(angle, math.tau - angle)
                if angle < .04:
                    continue
                pivot, axis, x, radius = self.axial(side, joint)
                ids = np.flatnonzero((mask > 0) & (np.abs(x) < half))
                if not len(ids):
                    continue
                tangent0 = before[:3, :3] @ axis
                tangent1 = after[:3, :3] @ axis
                joint_center = np.asarray(pb.head)
                # Integrate the eased tangent around the actual joint. The centerline
                # reaches the rigid bone segments with matching boundary tangents.
                t = (x[ids] + half) / (2 * half)
                turn = .5 * t * t
                center = joint_center + (x[ids] - 2 * half * turn)[:, None] * tangent0
                center += (2 * half * turn)[:, None] * tangent1
                if joint == "arm_Upper":
                    # Preserve chest-side anchoring and put the small contour relief
                    # lateral to the existing axillary fold.
                    center = joint_center + x[ids, None] * (tangent0 + smooth(t)[:, None] * (tangent1-tangent0))
                q = np.array([np.array(rot0.slerp(rot1, float(k)).to_matrix()) for k in smooth(t)])
                radial = self.xyz[ids] - pivot - x[ids, None] * axis
                target = center + np.einsum("ijk,ik->ij", q, radial)
                delta = target - actual[ids]
                limit = .021 if joint == "arm_Upper" else .024
                norm = np.linalg.norm(delta, axis=1)
                envelope = (np.sin(np.pi*t)**2) * mask[ids] * strength * float(smooth(angle/.85))
                if self.obj == CLOTH:
                    envelope *= .62
                if MODE in {"r3", "r4"} and joint == "arm_Upper":
                    # The overhead render exposed excess contour relief from the
                    # two-transform estimate. Retain the BP6 weight solution there.
                    height = (pb.tail - pb.head).normalized().z
                    envelope *= 1 - .85 * smooth((height - .15) / .50)
                delta *= (envelope * np.minimum(1, limit / np.maximum(norm, 1e-8)))[:, None]
                deltas[ids] += delta
                active[ids] = True
        if MODE != "r1":
            # Limit compression at the flexor crease. Only under-length edges
            # inside the elbow support move, with outer endpoints anchored.
            compliance = np.maximum(elbow["L"], elbow["R"])
            pairs = self.edges[(compliance[self.edges].max(axis=1) > .1)]
            u, v = pairs.T
            base = self.xyz[v] - self.xyz[u]
            length = np.linalg.norm(base, axis=1)
            for _ in range(8):
                shape = actual + deltas
                direction = shape[v] - shape[u]
                size = np.linalg.norm(direction, axis=1)
                short = (size < .42 * length) & (length > .00010)
                if not short.any():
                    break
                a, b = u[short], v[short]
                axis = direction[short] / np.maximum(1e-9, size[short, None])
                amount = np.minimum(.0012, (.52 * length[short] - size[short]) * .55)
                added = np.zeros_like(deltas)
                np.add.at(added, a, -axis * (amount * compliance[a])[:, None])
                np.add.at(added, b, axis * (amount * compliance[b])[:, None])
                deltas += added
                active[np.concatenate((a, b))] = True
        if contact_pads:
            for side, samples in contact_pads.items():
                sign = 1 if side == "L" else -1
                ids = np.asarray(samples, dtype=int)
                depth = sign * actual[ids, 0]
                # Pad compression near the shared contact plane. Preserve a
                # positive bilateral gap and taper off inside the pad footprint.
                tapered = smooth((.014-depth)/.009)
                travel = np.minimum(.006, np.maximum(0., depth-.00055)) * tapered
                deltas[ids, 0] -= sign * travel
                active[ids] = True
        ids = np.flatnonzero(active)
        result = np.zeros_like(actual)
        if len(ids):
            inverse = np.linalg.pinv(self.matrices(ids)[:, :3, :3], rcond=.1)
            result[ids] = np.einsum("ijk,ik->ij", inverse, deltas[ids]) @ np.linalg.inv(self.bind[:3, :3]).T
            # Paired seam vertices receive the same corrective offset.
            sums = np.stack([np.bincount(self.seam, weights=result[:, k]) for k in range(3)], axis=1)
            result = sums[self.seam] / self.seam_counts[self.seam, None]
        return result


def orient(pb, q):
    location, scale = pb.location.copy(), pb.scale.copy()
    matrix = q.to_matrix().to_4x4()
    matrix.translation = pb.head
    pb.matrix = matrix
    pb.location, pb.scale = location, scale
    bpy.context.view_layer.update()


def hand_samples(skin):
    points, normals = evaluated(BODY)
    points = points @ skin.bind[:3, :3].T + skin.bind[:3, 3]
    normals = normals @ skin.bind[:3, :3].T
    result = {}
    for side in SIDES:
        h = bone("hand", side)
        inverse = np.array(h.matrix.inverted())
        local = points @ inverse[:3, :3].T + inverse[:3, 3]
        axis = np.asarray(h.matrix.to_3x3() @ Vector((0, 0, -1)))
        w = skin.old[:, skin.idx[f"hand_{side}"]]
        all_hand = np.flatnonzero((w > .12) & (local[:, 1] > .008) & (local[:, 1] < .145))
        pad = np.flatnonzero((w > .54) & (normals @ axis > .54) & (local[:, 1] > .018) & (local[:, 1] < .079))
        if len(pad) < 30:
            raise ValueError(f"Could not localize palmar surface for {side}: {len(pad)}")
        _, _, vh = np.linalg.svd(local[pad] - local[pad].mean(axis=0), full_matrices=False)
        n = vh[-1]
        if n[2] > 0:
            n = -n
        digits = [i for name, i in skin.idx.items()
                  if name.endswith("_" + side) and name.startswith(("index", "ring", "middle", "little", "thumb"))]
        hand_surface = np.flatnonzero((w > .25) | (skin.old[:, digits].sum(axis=1) > .20))
        result[side] = {"local": local, "pad": pad, "all": all_hand, "normal": n, "surface": hand_surface}
    return result


def hand_rotation(side, pad, front_tilt):
    sign = 1 if side == "L" else -1
    n = Vector(pad["normal"])
    long_axis = Vector((0, 1, 0))
    long_axis = (long_axis - n * long_axis.dot(n)).normalized()
    local_tangent = n.cross(long_axis)
    world_n = Vector((-sign, 0, 0))
    world_long = Vector((0, -math.sin(front_tilt), math.cos(front_tilt)))
    world_x = world_n.cross(world_long)
    return (Matrix([world_x, world_long, world_n]).transposed()
            @ Matrix([local_tangent, long_axis, n])).to_quaternion()


def clap(skin):
    original = RIG.animation_data.action
    action = original.copy()
    action.name = "BP7 Upper Limb Motion"
    RIG.animation_data.action = action
    at(229)
    pads = hand_samples(skin)
    first, last = 199, 283
    kinds = ("arm_Upper", "arm_Lower", "hand")
    fingers = ("index1", "middle1", "ring1", "little1") if MODE != "r1" else ()
    keyed = kinds + fingers
    original_rot = {}
    for frame in range(first, last+1):
        at(frame)
        original_rot[frame] = {(side, kind): bone(kind, side).rotation_quaternion.copy()
                               for side in SIDES for kind in keyed}
    at(229)
    upper = {}
    reference = {}
    offsets = {}
    orientations = {}
    for side in SIDES:
        sign = 1 if side == "L" else -1
        up = bone("arm_Upper", side)
        lower = bone("arm_Lower", side)
        reference[side] = (up.matrix.to_quaternion(), lower.matrix.to_quaternion())
        shoulder = up.head
        x = {"r1": .151, "r2": .198, "r3": .216, "r4": .216}[MODE]
        y = -.166 if MODE == "r1" else -.151
        horizontal = Vector((sign*x - shoulder.x, y - shoulder.y, 0))
        elbow_aim = horizontal + Vector((0, 0, -math.sqrt(up.length**2 - horizontal.length_squared)))
        upper[side] = (up.tail-up.head).rotation_difference(elbow_aim) @ up.matrix.to_quaternion()
        q = hand_rotation(side, pads[side], math.radians(18 if MODE == "r1" else 27))
        orientations[side] = q
        posed = pads[side]["local"][pads[side]["all"]] @ np.array(q.to_matrix()).T
        offsets[side] = float(np.min(sign * posed[:,0]))
    samples = []
    last_key = {}
    for frame in range(first, last+1):
        at(frame)
        mix = float(smooth((frame - 199) / 18) * smooth((283 - frame) / 18))
        # Cadence consists of two repeated closing arcs and a prayer hold.
        spread = .067 if MODE in {"r3", "r4"} else .082
        separation = spread * (.5 + .5 * math.cos(math.pi * (frame - 217) / 12)) if frame < 253 else 0.
        for side in SIDES:
            sign = 1 if side == "L" else -1
            u, l, h = (bone(kind, side) for kind in kinds)
            orient(u, upper[side])
            elbow = l.head.copy()
            wrist_x = sign * (-offsets[side] + .00075 + separation)
            old_lower = reference[side][1]
            angle = math.radians({"r1": 25, "r2": 28, "r3": 34, "r4": 34}[MODE])

            def position_hand(x):
                dx = x - elbow.x
                available = math.sqrt(max(.0001, l.length**2 - dx**2))
                wrist = elbow + Vector((dx, -math.sin(angle)*available, math.cos(angle)*available))
                desired_lower = (old_lower @ Vector((0, 1, 0))).rotation_difference(wrist-elbow) @ old_lower
                orient(l, desired_lower)
                orient(h, orientations[side])

            position_hand(wrist_x)
            for name in fingers:
                digit = bone(name, side)
                forward = (digit.tail-digit.head).normalized()
                extension = {"index1":14,"middle1":10,"ring1":12,"little1":16}[name]
                extended = (forward + math.tan(math.radians(extension))*Vector((sign,0,0))).normalized()
                orient(digit, forward.rotation_difference(extended) @ digit.matrix.to_quaternion())
            if fingers:
                posed,_ = evaluated(BODY)
                points = posed @ skin.bind[:3,:3].T + skin.bind[:3,3]
                min_x = float(np.min(sign * points[pads[side]["surface"],0]))
                # The closed target is solved against the entire hand, including
                # finger tips, rather than a single wrist or nominal palm point.
                wrist_x += sign * max(0., .00045 + separation - min_x)
                position_hand(wrist_x)
            desired = {kind: bone(kind, side).rotation_quaternion.copy() for kind in keyed}
            for kind in keyed:
                b = bone(kind, side)
                q = original_rot[frame][side, kind].slerp(desired[kind], mix)
                if (prior := last_key.get((side, kind))) is not None and q.dot(prior) < 0:
                    q.negate()
                last_key[side, kind] = q.copy()
                b.rotation_quaternion = q
                b.keyframe_insert(data_path="rotation_quaternion", frame=frame, group=b.name)
        if frame in WRIST_CONTACT:
            samples.append({"frame": frame, "wrist_x": {s: bone("hand", s).head.x for s in SIDES}})
    if MODE == "r4":
        # R3 mixed the original in-between with a moving clap target. Use one
        # eased quaternion segment per entry/exit, fixed at the approved ends.
        for start, end in ((199, 217), (265, 283)):
            endpoints = []
            for frame in (start, end):
                at(frame)
                endpoints.append({(s,k):bone(k,s).rotation_quaternion.copy() for s in SIDES for k in keyed})
            for frame in range(start+1, end):
                t = float(smooth((frame-start)/(end-start)))
                at(frame)
                for (side,kind), a in endpoints[0].items():
                    pb = bone(kind,side)
                    q = a.slerp(endpoints[1][side,kind],t)
                    if q.dot(pb.rotation_quaternion)<0:
                        q.negate()
                    pb.rotation_quaternion = q
                    pb.keyframe_insert(data_path="rotation_quaternion",frame=frame,group=pb.name)
    for bag in action.layers[0].strips[0].channelbags:
        for fc in bag.fcurves:
            if any(fc.data_path == bone(kind, side).path_from_id("rotation_quaternion") for side in SIDES for kind in keyed):
                for point in fc.keyframe_points:
                    if first <= point.co.x < last:
                        point.interpolation = "LINEAR"
    return {"pad_vertices": {s: pads[s]["pad"].tolist() for s in SIDES},
            "sampled_hand_vertices": {s: pads[s]["all"].tolist() for s in SIDES},
            "palmar_normals_local": {s: pads[s]["normal"].tolist() for s in SIDES},
            "contact": samples, "action": action.name}


def morphs(skin, shoulder, elbow, clap_pads):
    obj = skin.obj
    keys = []
    for i, frame in enumerate(FRAMES):
        at(frame)
        pads = clap_pads if MODE != "r1" and obj == BODY and frame in WRIST_CONTACT else None
        correction = skin.correction(shoulder, elbow, pads)
        if i in (0, len(FRAMES) - 1) or np.max(np.abs(correction)) < .00005:
            continue
        if obj.data.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
        key = obj.shape_key_add(name=f"BP7_joint_corrective_{frame:03d}", from_mix=False)
        key.data.foreach_set("co", (skin.base + correction).astype(np.float32).ravel())
        for when, value in ((FRAMES[i-1], 0.), (frame, 1.), (FRAMES[i+1], 0.)):
            key.value = value
            key.keyframe_insert(data_path="value", frame=when, group="BP7 Joint Correctives")
        key.value = 0.
        keys.append({"name": key.name, "frame": frame, "vertices": int(np.count_nonzero(np.linalg.norm(correction,axis=1)>1e-6)),
                     "max_bind_delta_mm": float(1000*np.linalg.norm(correction,axis=1).max())})
    if not keys:
        return keys
    for bag in obj.data.shape_keys.animation_data.action.layers[0].strips[0].channelbags:
        for fc in bag.fcurves:
            if "BP7_joint_corrective_" in fc.data_path:
                for p in fc.keyframe_points:
                    p.interpolation = "LINEAR"
    return keys


def main():
    if digest(SOURCE) != EXPECTED:
        raise RuntimeError("Input identity does not match BP6 original preview")
    at(1)
    skins = [Skin(obj) for obj in (BODY, CLOTH)]
    # The source file contains the earlier unsuccessful BP4 geometry modifiers.
    # Remove exactly those four before staging portable corrective shape keys.
    for mod in list(BODY.modifiers):
        if mod.name.startswith(("BP4 Shoulder contour ", "BP4 Shoulder flesh ")):
            BODY.modifiers.remove(mod)
    if any(mod.use_deform_preserve_volume for skin in skins for mod in skin.obj.modifiers if mod.type=="ARMATURE"):
        raise RuntimeError("This reconstruction requires linear skinning")
    info = {"source_sha256": EXPECTED, "variant": MODE, "analysis": {}}
    info["clap"] = clap(skins[0])
    masks = []
    for skin in skins:
        shoulder = skin.polish_shoulder()
        elbow = skin.polish_elbow()
        info["analysis"][skin.obj.name] = {"weight_vertices": skin.write_weights(),
                                            "shoulder_vertices": {s: int(shoulder[s].sum()) for s in SIDES},
                                            "elbow_vertices": {s: int((elbow[s] > 0).sum()) for s in SIDES}}
        masks.append((shoulder, elbow))
    bpy.context.view_layer.update()
    for skin, (shoulder, elbow) in zip(skins, masks):
        info["analysis"][skin.obj.name]["correctives"] = morphs(skin, shoulder, elbow, info["clap"]["pad_vertices"])
    at(1)
    bpy.context.preferences.filepaths.save_version = 0
    candidate = OUT / f"BlackPrince_BP7_{MODE}_Diagnostic.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(candidate), compress=True)
    info["candidate"] = candidate.name
    info["candidate_sha256"] = digest(candidate)
    (OUT / f"build_{MODE}.json").write_text(json.dumps(info, indent=2, allow_nan=False), encoding="utf-8")
    print("BP7_BUILT", candidate, flush=True)


if __name__ == "__main__":
    main()

