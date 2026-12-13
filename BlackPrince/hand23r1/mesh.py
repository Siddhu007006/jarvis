"""Native skin evidence for staged UES hand objectives."""
from itertools import combinations

import numpy as np
from mathutils.bvhtree import BVHTree

from BlackPrince.shoulder21.surface import normals, triangles
from BlackPrince.ues.anatomy import rotate
from BlackPrince.hand23.profile import HandGoal


def axes(q):
    return np.array([rotate(q,x) for x in ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))]).T


class MeshProbe:
    def __init__(self,skin,frame,bind):
        self.frame=frame
        self.bind=bind
        self.axes=axes(frame.base.orientation_xyzw)
        self.basis=(bind-frame.base.position_m) @ self.axes
        self.s,self.u,self.v=(self.basis @ a for a in (frame.axis,frame.radial,frame.palmar))
        self.groups={}
        all_faces=triangles(skin)
        owners={}
        for digit,chain in frame.digits.items():
            for i,k in enumerate(chain):
                owners[frame.body.segments[k].bone]=(digit,i)
        names={g.index:g.name for g in skin.vertex_groups}
        weight=np.zeros((len(bind),len(owners)))
        columns={g:i for i,g in enumerate(owners)}
        for v in skin.data.vertices:
            for w in v.groups:
                j=columns.get(names[w.group])
                if j is not None:
                    weight[v.index,j]=w.weight
        dominant=weight.argmax(axis=1)
        valid=weight.max(axis=1)>.47
        bones={k:i for i,k in enumerate(owners.values())}
        for digit in frame.digits:
            self.groups[digit]={}
            for part in (0,1,2):
                selected=(dominant==bones[digit,part]) & valid
                self.groups[digit][part]=all_faces[np.sum(selected[all_faces],axis=1)>=2]
        mask=(self.s>.021)&(self.s < frame.palm_length*.91)&(abs(self.u)<.041)&(abs(self.v)<.028)
        self.palm_faces=all_faces[mask[all_faces].all(axis=1)]
        self.section=mask
        self.digit_faces={d:np.unique(np.concatenate(list(parts.values())),axis=0)
                          for d,parts in self.groups.items()}
        self.contact_regions={"palm":self.palm_faces, **{
            f"{d}_{part}":f for d,bands in self.groups.items() for part,f in bands.items()}}
        self.region_indices=np.unique(np.concatenate(list(self.contact_regions.values())))
        self.skin_fit=SkinFit(skin,self)

    def local(self,coords,wrist):
        return (coords-wrist.position_m) @ axes(wrist.orientation_xyzw)

    def thickness(self,coords,wrist):
        local=self.local(coords,wrist)
        z=local @ self.frame.palmar
        rows=[]
        for lo,hi in ((.39,.57),(.60,.78),(.79,.91)):
            for ul,uh in ((-.033,-.014),(-.009,.009),(.014,.032)):
                use=(self.s>=lo*self.frame.palm_length)&(self.s<=hi*self.frame.palm_length)&(
                     self.u>=ul)&(self.u<=uh)&self.section
                if use.sum()>=4:
                    ref=np.percentile(self.v[use],[10,50,90])
                    now=np.percentile(z[use],[10,50,90])
                    rows.append({"axial_fraction":[lo,hi],"across_m":[ul,uh],"samples":int(use.sum()),
                      "bind_thickness_m":float(ref[2]-ref[0]),"thickness_m":float(now[2]-now[0]),
                      "palmar_center_delta_m":float(now[1]-ref[1])})
        return rows

    def palm(self,coords,wrist):
        a=np.linalg.norm(normals(self.bind,self.palm_faces),axis=1)
        b=np.linalg.norm(normals(coords,self.palm_faces),axis=1)
        valid=a>1e-10
        ratio=b[valid]/a[valid]
        return {"palm_faces":len(ratio),"triangle_area_p05":float(np.percentile(ratio,5)),
                "triangles_below_half":int((ratio<.5).sum()),
                "sections":self.thickness(coords,wrist)}

    def collision_pairs(self,coords):
        trees={}
        for digit,faces in self.digit_faces.items():
            ids,indices=np.unique(faces,return_inverse=True)
            trees[digit]=BVHTree.FromPolygons(coords[ids].tolist(),indices.reshape(-1,3).tolist(),all_triangles=True)
        output={}
        for a,b in combinations(trees,2):
            faces_a,faces_b=self.digit_faces[a],self.digit_faces[b]
            ra,rb=self.bind[faces_a],self.bind[faces_b]
            count=0
            for i,j in trees[a].overlap(trees[b]):
                # Adjacent topology and bind-coincident seams are not
                # counted as new cross-digit surface candidates.
                if float(np.linalg.norm(ra[i][:,None]-rb[j][None,:],axis=2).min())>2e-5:
                    count+=1
            if count:
                output[f"{a}-{b}"]=count
        return output

    def minimum(self,coords,wrist,obj):
        points=self.local(coords[self.region_indices],wrist)
        return float(obj.distance(points).min())

    def contact(self,coords,wrist,obj):
        local=self.local(coords,wrist)
        sections={}
        for region,faces in self.contact_regions.items():
            unique=local[np.unique(faces)]
            tris=local[faces]
            # Supplement existing vertices with triangle centers and edge midpoints.
            points=np.vstack((unique,tris.mean(axis=1),.5*(tris[:,[0,1,2]]+tris[:,[1,2,0]]).reshape(-1,3)))
            dist=obj.distance(points)
            near=(dist>=-.001)&(dist<=.003)
            sections[region]={"minimum_sdf_m":float(dist.min()),"near_samples":int(near.sum()),
                              "below_minus_1mm":int((dist<-.001).sum()),"samples":len(dist)}
        pairs=self.collision_pairs(coords)
        depth=max(0., *(-s["minimum_sdf_m"] for s in sections.values()))
        wrapped=[d for d in self.groups if d!="thumb" and sum(
                sections[f"{d}_{i}"]["near_samples"]>=3 for i in (0,1,2))>=2]
        thumb=any(sections[f"thumb_{i}"]["near_samples"]>=3 for i in (1,2))
        palm=sections["palm"]["near_samples"]>=3
        return {"sections":sections,"cross_digit_bvh_candidates":pairs,"max_sampled_penetration_m":depth,
                "near_palm":palm,"near_thumb":thumb,"near_multiple_sections":wrapped,
                "status":"MESH_INTERFERENCE" if depth>.001 or pairs else
                         "SAMPLED_STATIC_WRAP" if palm and thumb and len(wrapped)>=2 else "MESH_CONTACT_INCOMPLETE"}


class SkinFit:
    """Evaluate sampled LBS vertices from read-only FK, without posing Blender."""
    def __init__(self,skin,probe):
        self.frame=probe.frame
        self.bind=probe.basis
        self.names=(self.frame.wrist,*self.frame.parents)
        columns={self.frame.body.segments[k].bone:i for i,k in enumerate(self.names)}
        g={v.index:columns[v.name] for v in skin.vertex_groups if v.name in columns}
        self.weights=np.zeros((len(self.bind),len(self.names)))
        for i in probe.region_indices:
            for w in skin.data.vertices[int(i)].groups:
                if w.group in g:
                    self.weights[i,g[w.group]]=w.weight
        neutral=HandGoal()
        self.rest={k:p for d,chain in self.frame.digits.items()
                   for k,p in zip(chain,self.frame.chain(d,neutral))}
        self.samples={}
        self.palm=self.bind[np.unique(probe.palm_faces)]
        for d,faces in probe.digit_faces.items():
            ids=np.unique(faces)
            good=self.weights[ids].sum(axis=1)>.90
            ids=ids[good]
            if not len(ids):
                raise ValueError("Insufficient deform weights to calibrate hand contact")
            self.samples[d]=self.group(ids)

    def group(self,ids):
        points=self.bind[ids]
        links=[]
        for i,k in enumerate(self.names):
            w=self.weights[ids,i]
            if not np.any(w):
                continue
            if i:
                p=self.rest[k]
                local=(points-p.position_m)@axes(p.orientation_xyzw)
            else:
                local=points
            links.append((k,w[:,None],local))
        total=self.weights[ids].sum(axis=1)[:,None]
        return links,total

    def prepare(self,digit,pose):
        links,total=self.samples[digit]
        frame=self.frame
        chain=set(frame.digits[digit])
        constant=np.zeros((len(total),3))
        movable=[]
        poses={k:p for d,c in frame.digits.items() if d!=digit
               for k,p in zip(c,frame.chain(d,pose))}
        for key,weights,points in links:
            if key in chain:
                movable.append((key,weights,points))
            elif key==frame.wrist:
                constant+=points*weights
            else:
                p=poses[key]
                constant+=(points@axes(p.orientation_xyzw).T+p.position_m)*weights
        def estimate(candidate):
            xyz=constant.copy()
            changed=dict(zip(frame.digits[digit],frame.chain(digit,candidate)))
            for key,weights,points in movable:
                p=changed[key]
                xyz+=(points@axes(p.orientation_xyzw).T+p.position_m)*weights
            return xyz/total
        return estimate

    def clearance(self,pose,obj):
        return {d:float(obj.distance(self.prepare(d,pose)(pose)).min()) for d in self.samples}

    def palm_clearance(self,pose,obj):
        warped=self.frame.arch(self.palm,pose.palm)[0]
        return float(obj.distance(warped).min())
