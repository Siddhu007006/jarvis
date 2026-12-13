"""Scoped shoulder transport and a clinical elevation controller for the Blender Lab."""
from math import acos, cos, degrees, isfinite, radians, sin

import bpy
import numpy as np
from mathutils import Quaternion, Vector

from .motion import PAIRS, SIDES, readco, smooth

KEY="M1_1A_StructuralShoulders"
WELD="M1_1A_ShoulderSurfaceNormals"
UP=Vector((0,0,1))
DOWN=-UP
MIN_ELEVATION=0.
MAX_ELEVATION=175.


def bound(x, lo, hi):
    if not isfinite(x):
        raise ValueError("Expected a finite shoulder angle")
    return min(hi,max(lo,float(x)))


def array_smooth(x):
    t=np.clip(x,0.,1.)
    return t*t*(3-2*t)


def geometric_vertices(points):
    """Use bind-coincident indices as one computational vertex without changing Blender topology."""
    _, first, mapped=np.unique(np.round(points,6),axis=0,return_index=True,return_inverse=True)
    return first,mapped


def averaged_rotations(rotations,weights):
    reference=rotations[np.argmax(weights,axis=1)]
    signed=np.where(np.einsum("vi,ki->vk",reference,rotations)<0,-weights,weights)
    q=signed@rotations
    return q / np.maximum(1e-12,np.linalg.norm(q,axis=1,keepdims=True))


def rotate(q, x):
    t=2*np.cross(q[:,1:],x)
    return x+q[:,:1]*t+np.cross(q[:,1:],t)


def dual_transport(rotations, translations, weights, x):
    refs=rotations[np.argmax(weights,axis=1)]
    signed=np.where(np.einsum("vi,ki->vk",refs,rotations)<0,-weights,weights)
    vector=rotations[:,1:]
    dual=.5*np.column_stack((-np.sum(translations*vector,axis=1),
                             rotations[:,:1]*translations+np.cross(translations,vector)))
    real=signed@rotations
    part=signed@dual
    scale=np.maximum(1e-8,np.linalg.norm(real,axis=1,keepdims=True))
    real,part=real/scale,part/scale
    shift=2.*(-part[:,:1]*real[:,1:]+real[:,:1]*part[:,1:]-np.cross(part[:,1:],real[:,1:]))
    return rotate(real,x)+shift


class Patch:
    def __init__(self, motion, side, bind, first, mapped):
        self.side=side
        self.motion=motion
        self.socket=np.array(motion.rig.data.bones["arm_Upper_"+side].head_local)
        distance=np.linalg.norm(bind[first]-self.socket,axis=1)
        # Eliminate untouched points from the solve. The outer annulus has zero boundary motion.
        selected=(distance<.118)&((1 if side=="L" else -1)*bind[first,0]>.033)
        self.unique=np.flatnonzero(selected)
        self.original=np.flatnonzero(np.isin(mapped,self.unique))
        self.point=bind[first[self.unique]]
        self.interior=array_smooth((.118-distance[self.unique])/.055)*array_smooth((np.abs(bind[first[self.unique],0])-.033)/.041)
        self.index=np.full(len(first),-1)
        self.index[self.unique]=np.arange(len(self.unique))
        self.target_index=self.index[mapped[self.original]]
        self.orig_weights,self.names=self.weights(first[self.unique])
        self.actual=np.asarray(self.orig_weights)
        self.rest=[motion.rig.data.bones[name].matrix_local.inverted() for name in self.names]
        self.bones=[motion.rig.pose.bones[name] for name in self.names]
        mesh=motion.body.data
        edges=np.array([e.vertices[:] for e in mesh.edges])
        edges=self.index[mapped[edges]]
        edges=np.unique(np.sort(edges[(edges>=0).all(axis=1)],axis=1),axis=0)
        self.edges=edges[edges[:,0]!=edges[:,1]]
        self.rest_length=np.linalg.norm(self.point[self.edges[:,0]]-self.point[self.edges[:,1]],axis=1)
        mesh.calc_loop_triangles()
        triangles=self.index[mapped[np.array([f.vertices[:] for f in mesh.loop_triangles])]]
        triangles=triangles[(triangles>=0).all(axis=1)]
        points=self.point[triangles]
        cross=np.cross(points[:,1]-points[:,0],points[:,2]-points[:,0])
        area=np.linalg.norm(cross,axis=1)*.5
        keep=area>1e-8
        self.triangles=triangles[keep]
        self.area=area[keep]
        self.face_valence=np.maximum(1,np.bincount(self.triangles.ravel(),minlength=len(self.unique)))
        self.contribution=np.zeros(len(self.unique))
        np.add.at(self.contribution,self.edges.ravel(),1)
        self.contribution=np.maximum(1.,self.contribution)
        self.smoothed=self.diffuse(self.actual)
        # Locate the two real open edges. Copies sharing bind coordinates are solved together.
        self.rim=[(int(self.index[mapped[i]]),j) for i,j in PAIRS[side][:3]]
        # Empirical shaft blending center at the socket. Move along the humerus only in the outer cap.
        self.center=np.tile(self.socket,(len(self.unique),1))
        sign=1 if side=="L" else -1
        self.center[:,0]+=sign*np.clip(sign*(self.point[:,0]-self.socket[0])*.38,-.008,.024)

    def weights(self, ids):
        m=self.motion
        mesh=m.body.data
        groups=[g.name for g in m.body.vertex_groups]
        rows=[{groups[g.group]:g.weight for g in mesh.vertices[int(i)].groups
               if groups[g.group] in m.rig.pose.bones and m.rig.pose.bones[groups[g.group]].bone.use_deform}
              for i in ids]
        names=sorted({key for row in rows for key in row})
        arr=np.array([[row.get(key,0.) for key in names] for row in rows])
        if np.any(arr.sum(axis=1)<1e-9):
            raise RuntimeError("Missing deform weights in axilla")
        return arr/arr.sum(axis=1,keepdims=True),names

    def diffuse(self, weights):
        # Local weight gradient regularization on the geometrically connected skin.
        i,j=self.edges.T
        result=weights.copy()
        blend=(.38*self.interior)[:,None]
        scale=1/np.maximum(.003,self.rest_length)
        totals=np.zeros(len(weights))
        np.add.at(totals,i,scale)
        np.add.at(totals,j,scale)
        for _ in range(4):
            average=np.zeros_like(weights)
            np.add.at(average,i,scale[:,None]*result[j])
            np.add.at(average,j,scale[:,None]*result[i])
            norm=average/np.maximum(1e-12,totals[:,None])
            result=np.where(totals[:,None]>0,(1-blend)*result+blend*norm,result)
        return result

    def transport(self, skin, cloth, mix=1., strain=True, align_rim=True):
        bone=self.motion.bones["arm_Upper_"+self.side]
        rig_local=bone.matrix@bone.bone.matrix_local.inverted()
        torso=bone.parent.parent
        torso_base=torso.matrix.to_quaternion()@torso.bone.matrix_local.to_quaternion().inverted()
        down=torso_base@DOWN
        elevation=degrees(acos(bound((bone.tail-bone.head).normalized().dot(down),-1.,1.)))
        # At lowered/intermediate poses the raw skin already looked smoother.
        # Ramp the patch in only as the measured shoulder moves into the affected range.
        strength=smooth((elevation-92.)/45.)*smooth((degrees(rig_local.to_quaternion().angle)-20)/53)*mix
        rim_strength=max(strength,.88*smooth((elevation-76.)/24.)*mix) if align_rim else 0.
        if max(strength,rim_strength)<1e-8:
            return np.zeros((len(self.original),3)),{"support":len(self.original),"strength":0.,
                                                    "rim_strength":0.,"maximum_bind_offset_mm":0.}
        matrices=[b.matrix @ r for b,r in zip(self.bones,self.rest)]
        a=np.array([np.asarray(m.to_3x3()) for m in matrices])
        t=np.array([list(m.translation) for m in matrices])
        quats=np.array([list(m.to_quaternion()) for m in matrices])
        original=skin[self.original]
        # Select the mean of co-located copies, which can differ under a prior morph.
        current=np.zeros_like(self.point)
        counts=np.bincount(self.target_index,minlength=len(current))[:,None]
        np.add.at(current,self.target_index,original)
        current/=counts
        w=self.actual+(self.smoothed-self.actual)*(.50*strength*self.interior[:,None])
        r=averaged_rotations(quats,w)
        applied_center=np.einsum("vk,kij,vj->vi",w,a,self.center)+w@t
        target=applied_center+rotate(r,self.point-self.center)
        target=.32*target+.68*dual_transport(quats,t,w,self.point)
        fade=(strength*self.interior)[:,None]
        x=current+(target-current)*fade

        if strain and strength>0:
            i,j=self.edges.T
            # Recover a finite amount of local surface length before curvature repair.
            free=fade[:,0]
            for _ in range(7):
                d=x[j]-x[i]
                length=np.linalg.norm(d,axis=1)
                error=length-np.clip(length,self.rest_length*.78,self.rest_length*1.35)
                pull=d*(error*.60/np.maximum(1e-8,length))[:,None]
                delta=np.zeros_like(x)
                np.add.at(delta,i,pull)
                np.add.at(delta,j,-pull)
                x+=delta*(free/self.contribution)[:,None]

            # Smooth high-frequency folds with paired Laplacian steps. Taper to
            # the transported surface at the boundary and bound actual movement.
            provisional=x.copy()
            rr=(strength*self.interior**1.4)[:,None]
            for _ in range(8):
                for factor in (.46,-.435):
                    neighbors=np.zeros_like(x)
                    np.add.at(neighbors,i,x[j])
                    np.add.at(neighbors,j,x[i])
                    step=(neighbors/self.contribution[:,None]-x)*(factor*rr)
                    x+=step
            extra=x-provisional
            maximum=np.linalg.norm(extra,axis=1)
            x=provisional+extra*np.minimum(1.,.014/np.maximum(1e-8,maximum))[:,None]

        if align_rim:
            for ix,j in self.rim:
                if ix<0:
                    continue
                # The open costume rim is a separate condition from the skin's shoulder volume.
                gap=cloth[j]-x[ix]
                length=np.linalg.norm(gap)
                x[ix]+=gap*min(.86, .010/max(1e-8,length))*rim_strength

        if strain and strength>0:
            # Distribute extreme triangle compression/stretch to the incident patch.
            # Existing garment rim anchors retain most of their constrained displacement.
            mobility=(strength*self.interior**.8).copy()
            for ix,_ in self.rim:
                if ix>=0 and align_rim:
                    mobility[ix]*=.12
            face=self.triangles
            local=mobility[face]
            for _ in range(16):
                v=x[face]
                normal=np.cross(v[:,1]-v[:,0],v[:,2]-v[:,0])
                size=np.linalg.norm(normal,axis=1)
                n=normal/np.maximum(1e-12,size)[:,None]
                achieved=size*.5
                goal=np.clip(achieved,self.area*.60,self.area*1.62)
                edge=v[:,[1,2,0]]-v[:,[2,0,1]]
                grad=.5*np.cross(edge,n[:,None,:])
                denominator=(local*np.sum(grad**2,axis=2)).sum(axis=1)
                multiplier=(goal-achieved)/np.maximum(1e-10,denominator)
                change=grad*(multiplier[:,None]*local)[:,:,None]
                moved=np.linalg.norm(change,axis=2,keepdims=True)
                change*=np.minimum(1.,.003/np.maximum(1e-9,moved))
                dx=np.zeros_like(x)
                np.add.at(dx,face.ravel(),change.reshape(-1,3))
                x+=.82*dx/self.face_valence[:,None]

        desired=x[self.target_index]-original
        skin_matrix=np.einsum("vk,kij->vij",self.actual,a)[self.target_index]
        transpose=skin_matrix.transpose(0,2,1)
        # Regularize near the singular configurations identified in the old skin.
        lhs=transpose@skin_matrix+np.eye(3)*.0025
        delta=np.linalg.solve(lhs,(transpose@desired[...,None]))[...,0]
        limit=.040
        lengths=np.linalg.norm(delta,axis=1)
        delta*=np.minimum(1.,limit/np.maximum(1e-10,lengths))[:,None]
        return delta,{"support":len(self.original),"strength":strength,"rim_strength":rim_strength,
                      "maximum_bind_offset_mm":float(np.linalg.norm(delta,axis=1).max()*1000)}


class Structure:
    def __init__(self, motion):
        self.motion=motion
        self.key=motion.block[KEY]
        self.weld=motion.body.modifiers[WELD]
        self.basis=readco(motion.body.data.shape_keys.reference_key.data)
        first,mapped=geometric_vertices(self.basis)
        self.patches={s:Patch(motion,s,self.basis,first,mapped) for s in SIDES}

    def disable(self):
        self.key.value=0.
        self.weld.show_viewport=False
        self.weld.show_render=False

    def apply(self, *, mix=1., strain=True, weld=True, align_rim=True):
        self.disable()
        bpy.context.view_layer.update()
        m=self.motion
        graph=bpy.context.evaluated_depsgraph_get()
        b=readco(m.body.evaluated_get(graph).data.vertices)
        c=readco(m.cloth.evaluated_get(graph).data.vertices)
        points=self.basis.copy()
        report={}
        for side,patch in self.patches.items():
            delta,report[side]=patch.transport(b,c,mix,strain,align_rim)
            points[patch.original]+=delta
        self.key.data.foreach_set("co",points.ravel())
        self.key.value=1.
        active=any(r["strength"]>1e-6 for r in report.values())
        self.weld.show_viewport=weld and active
        self.weld.show_render=weld and active
        bpy.context.view_layer.update()
        return report


def shoulder_angles(motion, side, angle, plane, roll):
    """Exact thorax-relative elevation, with bounded clavicle contribution and axial rotation."""
    angle=bound(angle,MIN_ELEVATION,MAX_ELEVATION)
    plane=bound(plane,0,90)
    sign=1 if side=="L" else -1
    lateral=Vector((sign,0,0))
    forward=Vector((0,-1,0))
    effective_plane=plane+(44.-plane)*.52*smooth((angle-104)/71)
    horizontal=forward*cos(radians(effective_plane))+lateral*sin(radians(effective_plane))
    axis=DOWN.cross(horizontal).normalized()
    clav=motion.bones["shoulder_"+side]
    arm=motion.bones["arm_Upper_"+side]
    torso=clav.parent
    base=torso.matrix.to_quaternion() @ torso.bone.matrix_local.to_quaternion().inverted()
    lift=22.*smooth((angle-24)/141)
    retraction=7.*smooth((angle-65)/101)*(1.-cos(radians(plane))*.72)
    posterior=7.*smooth((angle-85)/80)
    # This rig has no scapular articulation. Distribute a small contribution through its clavicle joint.
    # Rotate the clavicle about its frontal lifting axis. Using the humeral
    # forward sweep axis lowered the acromion because the bind clavicle extends posteriorly.
    lifting=Vector((0,-sign,0))
    global_clav=Quaternion(UP,radians(sign*retraction))@Quaternion(lifting,radians(lift))
    rest_clav=clav.bone.matrix_local.to_quaternion()
    clav.rotation_quaternion=rest_clav.inverted()@global_clav@rest_clav@Quaternion((0,1,0),radians(-sign*posterior))
    neutral=Quaternion(forward,radians(-90*sign))
    swing=Quaternion(axis,radians(angle))@neutral
    axial=16.*smooth((angle-72)/93)+bound(roll,-35.,40.)
    rest_arm=arm.bone.matrix_local.to_quaternion()
    target=base@swing@rest_arm@Quaternion((0,1,0),radians(sign*axial))
    return arm,target,lift,effective_plane


def drive(motion, structure, request, **kwargs):
    targets={s:shoulder_angles(motion,s,*request.get(s,(0.,90.,0.))) for s in SIDES}
    bpy.context.view_layer.update()
    for b,target,_,_ in targets.values():
        parent=b.parent.matrix.to_quaternion()@b.parent.bone.matrix_local.to_quaternion().inverted()
        rest=b.bone.matrix_local.to_quaternion()
        b.rotation_quaternion=(parent@rest).inverted()@target
    m=motion
    for shape in m.original_morphs:
        shape.value=0.
    m.block["M1_1_Armhole_Residual"].value=0.
    bpy.context.view_layer.update()
    report=structure.apply(**kwargs)
    for side,(bone,_,lift,plane) in targets.items():
        parent=bone.parent.parent
        reference=parent.matrix.to_quaternion()@parent.bone.matrix_local.to_quaternion().inverted()
        down=reference@DOWN
        measured=(bone.tail-bone.head).normalized().dot(down)
        report[side]["elevation_deg"]=degrees(acos(bound(measured,-1,1)))
        report[side]["clavicle_contribution_deg"]=lift
        report[side]["effective_plane_deg"]=plane
    return report
