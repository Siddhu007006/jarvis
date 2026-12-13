"""Project pinned arm pose and evaluate a localized soft-tissue corrective."""
from mathutils import Quaternion
import numpy as np

from BlackPrince.shoulder21.profile import physical_local
from BlackPrince.shoulder21.surface import normals, triangles
from BlackPrince.ues2.blender_surface import coordinates

SHAPE = "UES-2.2 elbow and forearm surface"
CAP_M = .007


def ease(u):
    t = np.clip(u, 0., 1.)
    return t*t*(3.-2.*t)


def magnitude(points):
    return np.linalg.norm(points, axis=1)


def turn(points, axis, angle_deg):
    angle = np.radians(angle_deg)[:, None]
    return (points*np.cos(angle) + np.cross(axis, points)*np.sin(angle)
            + np.outer(points @ axis, axis)*(1.-np.cos(angle)))


def mirror(rig, motor):
    model, poses = motor.kinematics.anatomy, motor.state.pose.transforms
    for key in model.visual:
        segment = model.segments[key]
        x,y,z,w = physical_local(poses[segment.parent].orientation_xyzw,
                                 segment.rest.orientation_xyzw, poses[key].orientation_xyzw)
        rig.pose.bones[segment.bone].rotation_quaternion = Quaternion((w,x,y,z))


def bone_map(bone, inv):
    return bone.matrix @ inv


def safe_scale(current, offset, faces, indices):
    """Bound adverse normal-projected area loss, continuously in pose."""
    normal = normals(current, faces).astype(float)
    candidate = current.astype(float)
    candidate[indices] += offset
    positive = normals(candidate, faces)
    candidate[indices] -= 2.*offset
    negative = normals(candidate, faces)
    linear = (positive-negative)*.5
    quadratic = (positive+negative)*.5-normal
    loss = np.maximum(0., -np.einsum("ij,ij->i", normal, linear))
    loss += np.maximum(0., -np.einsum("ij,ij->i", normal, quadratic))
    magnitude2 = np.einsum("ij,ij->i", normal, normal)
    # Tiny local faces can be meaningful, but zero-area bind aliases have no normal.
    valid = (loss>1e-20) & (magnitude2>1e-17)
    return float(np.min(.44*magnitude2[valid]/loss[valid], initial=1.))


class ArmPatch:
    def __init__(self, body, rig, model, frame, basis, faces):
        self.frame = frame
        shaft = np.array(frame.axis)
        self.axis = shaft
        vectors = basis - frame.origin
        axial = vectors @ shaft
        radial = vectors - axial[:, None]*shaft
        distance = magnitude(radial)
        self.lower = rig.pose.bones[model.segments[frame.lower].bone]
        self.upper = rig.pose.bones[model.segments[frame.upper].bone]
        self.lower_inv = self.lower.bone.matrix_local.inverted()
        self.upper_inv = self.upper.bone.matrix_local.inverted()
        side = frame.lower.split(".")[1][0]
        distal = {model.segments[k].bone for k in (frame.lower,frame.twist,frame.hand)}
        allowed = distal | {self.upper.name,model.segments[f"helper.arm_upper_s_{side}"].bone}
        names = {g.index:g.name for g in body.vertex_groups}
        weights = {}
        for i in np.flatnonzero((axial>-.10)&(axial<frame.length+.034)&(distance<.074)):
            w = {names[g.group]:g.weight for g in body.data.vertices[int(i)].groups if g.weight>0
                 and (bone:=rig.pose.bones.get(names[g.group])) is not None and bone.bone.use_deform}
            total = sum(w.values())
            if total and sum(w.get(k,0.) for k in allowed)/total > .92:
                weights[i] = {k:v/total for k,v in w.items()}
        self.indices = np.array(sorted(weights))
        if not len(self.indices):
            raise ValueError("No audited arm surface")
        self.s = axial[self.indices]
        self.radial = radial[self.indices]
        self.vectors = vectors[self.indices]
        self.basis = basis[self.indices]
        self.faces = faces[np.isin(faces,self.indices).any(axis=1)]
        self.bones = [rig.pose.bones[n] for n in sorted({k for row in weights.values() for k in row})]
        self.inverse = [bone.bone.matrix_local.inverted() for bone in self.bones]
        self.weights = np.array([[weights[i].get(bone.name,0.) for bone in self.bones] for i in self.indices])
        self.distal_weight = self.weights[:, [b.name in distal for b in self.bones]].sum(axis=1)
        self.guard = ease((.074-distance[self.indices])/.031)
        self.elbow = self.guard * ease((self.s+.076)/.047)*ease((.072-self.s)/.045)
        self.shaft = self.guard * ease((self.s-.019)/.060)*ease((frame.length+.034-self.s)/.033)
        self.front = np.clip((self.radial @ np.array((0.,-1.,0.)))/.04,-1.,1.)
        self.belly = self.guard * ease((self.s+.10)/.031)*ease((-.015-self.s)/.031)
        _, self.alias = np.unique(np.round(self.basis,6), axis=0, return_inverse=True)
        self.count = np.bincount(self.alias)[:, None]

    def target(self, current, goal):
        bend = goal.flexion_deg
        roll = self.frame.roll(goal)
        if abs(bend)<1e-7 and abs(roll)<1e-7:
            return np.zeros((len(self.indices),3)),1.
        upper = bone_map(self.upper,self.upper_inv)
        lower = bone_map(self.lower,self.lower_inv)
        upper_r, lower_r = np.asarray(upper.to_3x3()), np.asarray(lower.to_3x3())
        point = current[self.indices]
        # Approximate the radius crossing the ulna with an axial gradient.
        # Skeletal helper inherits a share. This surface layer avoids LBS radial collapse.
        shaft_angle = roll * ease(self.s/self.frame.length)
        radial = turn(self.radial,self.axis,shaft_angle)
        shaft_points = np.asarray(self.frame.origin)+self.s[:,None]*self.axis+radial
        shaft_points = shaft_points @ lower_r.T + np.asarray(lower.translation)
        shaft_gain = .84*self.shaft*ease(abs(roll)/24.)
        offset = (shaft_points-point)*shaft_gain[:, None]

        # Reconstruct local flexion about a common epicondylar-axis proxy rather
        # than the chord between upper and lower linear-skin transforms.
        elbow_roll = self.vectors + radial - self.radial
        arc = turn(elbow_roll,np.array(self.frame.hinge),bend*self.distal_weight)
        arc = (arc+self.frame.origin) @ upper_r.T+np.asarray(upper.translation)
        elbow_gain = .74*self.elbow*ease((bend-28.)/90.)
        offset += (arc-point)*elbow_gain[:, None]

        # Bounded artistic approximation of anterior contraction and posterior
        # lengthening. The amplitudes are rig controls, not physiological data.
        activation = self.belly*ease((bend-19.)/91.)
        longitudinal = (np.maximum(self.front,0.)*.0015 - np.maximum(-self.front,0.)*.0008)*activation
        bulge = np.maximum(self.front,0.)*.0022*activation
        tissue = np.outer(longitudinal,self.axis) + np.outer(bulge,(0.,-1.,0.))
        offset += tissue @ upper_r.T

        # Retain the visible elbow tip. Limit the outward radial component
        # while leaving the in-plane relief of compressed faces available.
        sleeve = point - np.asarray(self.lower.head)
        unit = sleeve / np.maximum(magnitude(sleeve),1e-10)[:,None]
        excess = np.maximum(0.,np.einsum("ij,ij->i",offset,unit)-.0021)
        offset -= (excess*ease((.053-abs(self.s))/.036))[:,None]*unit

        average = np.zeros((len(self.count),3))
        np.add.at(average,self.alias,offset)
        offset = (average/self.count)[self.alias]
        offset *= np.minimum(1.,CAP_M/np.maximum(magnitude(offset),1e-12))[:, None]
        scale = safe_scale(current,offset,self.faces,self.indices)
        return offset*scale,scale

    def local_offsets(self, corrections):
        matrices = [np.asarray(bone_map(bone,inv).to_3x3()) for bone,inv in zip(self.bones,self.inverse)]
        jac = np.einsum("ik,kab->iab",self.weights,matrices)
        # A near-singular skin map is flagged and receives only a heavily damped inverse.
        transpose = jac.transpose(0,2,1)
        delta = np.linalg.solve(transpose@jac + np.eye(3)*.000025,
                                transpose@corrections[...,None])[...,0]
        capped = np.minimum(1.,.022/np.maximum(magnitude(delta),1e-12))
        # Keep the desired world displacement below the tested cap.
        return delta*capped[:,None]


class ArmCorrective:
    def __init__(self, body, rig, model):
        self.body = body
        mods = [m for m in body.modifiers if m.show_viewport]
        if (len(mods)!=1 or mods[0].type!="ARMATURE" or mods[0].object!=rig or
                mods[0].use_deform_preserve_volume or mods[0].use_bone_envelopes):
            raise ValueError("Expected the pinned linear armature deformation")
        for ob in (body,rig):
            if not np.allclose(np.asarray(ob.matrix_world),np.eye(4),atol=2e-6,rtol=0.):
                raise ValueError("Arm correction requires the pinned rig-space transform")
        if body.data.shape_keys.key_blocks.get(SHAPE) is not None:
            raise ValueError("The scratch shape already exists")
        basis = body.data.shape_keys.reference_key.data
        self.basis = np.empty((len(basis),3),dtype=np.float32)
        basis.foreach_get("co",self.basis.reshape(-1))
        faces = triangles(body)
        self.patches = {side:ArmPatch(body,rig,model,frame,self.basis,faces)
                        for side,frame in model.arms.items()}
        if np.intersect1d(*(p.indices for p in self.patches.values())).size:
            raise ValueError("Left and right corrective supports overlap")
        self.shape = body.shape_key_add(name=SHAPE,from_mix=False)
        self.last = {}

    def update(self, context, goals):
        self.shape.value = 0.
        context.view_layer.update()
        if self.shape.mute:
            return
        current = coordinates(self.body)
        coords = self.basis.copy()
        self.last = {}
        for side,patch in self.patches.items():
            offset,scale = patch.target(current,goals[side])
            delta = patch.local_offsets(offset)
            coords[patch.indices] += delta
            self.last[side] = {"support":len(patch.indices),"safety_scale":scale,
                               "target_peak_m":float(magnitude(offset).max())}
        if not np.array_equal(coords,self.basis):
            self.shape.data.foreach_set("co",coords.reshape(-1))
            self.shape.value = 1.
            context.view_layer.update()

    def close(self):
        self.body.shape_key_remove(self.shape)
