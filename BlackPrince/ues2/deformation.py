"""Pose-driven deformation signals and reusable surface measurements."""
from dataclasses import dataclass
from math import isfinite

import numpy as np

from BlackPrince.ues.motor import finite_between, name

SIGNALS = frozenset(("compression","stretch","volume","twist","activation"))


@dataclass(frozen=True)
class Corrective:
    profile: str
    channel: str
    semantic: str
    sink: str
    start_rad: float
    full_rad: float
    weight: float

    def __post_init__(self):
        for value in (self.profile,self.channel,self.sink):
            name(value)
        if (self.semantic not in SIGNALS or not isfinite(self.start_rad)
                or not isfinite(self.full_rad) or not 0<=self.start_rad<abs(self.full_rad)):
            raise ValueError("Invalid corrective curve")
        finite_between(self.weight,0.,1.)

    def evaluate(self, angle):
        direction = 1. if self.full_rad>0 else -1.
        u = min(1.,max(0.,(angle*direction-self.start_rad)/(abs(self.full_rad)-self.start_rad)))
        return self.weight*u*u*(3.-2.*u)


def corrective_outputs(rules, anatomical_state):
    """Evaluate owner-scoped shape weights or renderer-side soft-tissue signals."""
    weights = {}
    for rule in rules:
        value = anatomical_state.get(rule.profile,{}).get(rule.channel,0.)
        if not isfinite(value):
            raise ValueError("Invalid deformation sample")
        weights[rule.sink] = max(weights.get(rule.sink,0.),rule.evaluate(value))
    return weights


def mesh_topology(triangles):
    t = np.asarray(triangles,dtype=int)
    edges = np.concatenate((t[:,[0,1]],t[:,[1,2]],t[:,[2,0]]))
    signs = np.where(edges[:,0]<edges[:,1],1,-1)
    indexed,reverse,counts = np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
    winding = np.bincount(reverse,weights=signs,minlength=len(indexed))
    return indexed, int(np.sum(counts==1)), int(np.sum(counts>2)), bool(np.all(counts==2) and np.all(winding==0))


class Surface:
    """Compare matching, explicitly scoped vertices and triangles."""
    def __init__(self, reference, triangles):
        self.reference = np.asarray(reference,dtype=float).copy()
        self.triangles = np.asarray(triangles,dtype=int).copy()
        if (self.reference.ndim!=2 or self.reference.shape[1]!=3 or self.triangles.ndim!=2
                or self.triangles.shape[1]!=3 or not len(self.triangles) or not np.isfinite(self.reference).all()
                or self.triangles.min()<0 or self.triangles.max()>=len(self.reference)):
            raise ValueError("Malformed surface")
        self.edges,self.open_edges,self.nonmanifold_edges,self.oriented_closed = mesh_topology(self.triangles)
        self._area,self._volume,self._length,self._normals = self._measures(self.reference)
        used = np.unique(self.triangles)
        self.used = used
        self._bounds = np.ptp(self.reference[used],axis=0)

    def _measures(self, coords):
        p = coords[self.triangles]
        cross = np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])
        area = np.linalg.norm(cross,axis=1)*.5
        volume = float(np.einsum("ij,ij->",p[:,0],np.cross(p[:,1],p[:,2]))/6)
        edge = np.linalg.norm(coords[self.edges[:,1]]-coords[self.edges[:,0]],axis=1)
        return area,volume,edge,cross

    def compare(self, pose):
        p = np.asarray(pose,dtype=float)
        if p.shape!=self.reference.shape or not np.isfinite(p).all():
            raise ValueError("Surface pose does not match its reference")
        area,volume,edges,normals = self._measures(p)
        valid = self._length>1e-9
        ratio = edges[valid]/self._length[valid]
        displacement = np.linalg.norm((p-self.reference)[self.used],axis=1)
        change = np.ptp(p[self.used],axis=0)-self._bounds
        signed = self.oriented_closed and abs(self._volume)>1e-12
        return {"vertices":len(self.used),"triangles":len(self.triangles),"open_boundary_edges":self.open_edges,
                "nonmanifold_edges":self.nonmanifold_edges,"oriented_closed_surface":self.oriented_closed,
                "max_displacement_m":float(np.max(displacement,initial=0)),
                "p95_displacement_m":float(np.percentile(displacement,95)),
                "edge_ratio_min":float(np.min(ratio)) if len(ratio) else None,
                "edge_ratio_max":float(np.max(ratio)) if len(ratio) else None,
                "area_change_m2":float(np.sum(area-self._area)),
                "collapsed_triangles":int(np.sum((self._area>1e-12)&(area<1e-12))),
                "normal_reversal_candidates":int(np.sum(np.einsum("ij,ij->i",self._normals,normals)<0)),
                "projected_extent_delta_m":{"front_xz":[float(change[0]),float(change[2])],
                                             "side_yz":[float(change[1]),float(change[2])]},
                "signed_enclosed_volume_change_ratio":float((volume-self._volume)/abs(self._volume)) if signed else None}

    def silhouettes(self, pose, resolution=96):
        """Rasterize a patch's triangle coverage in common front and side frames."""
        pose = np.asarray(pose,dtype=float)
        if (type(resolution) is not int or not 16<=resolution<=256 or pose.shape!=self.reference.shape
                or not np.isfinite(pose).all()):
            raise ValueError("Invalid silhouette sample or resolution")
        result = {}
        for label,pair in (("front_xz",(0,2)),("side_yz",(1,2))):
            combined = np.concatenate((self.reference[self.used][:,pair],pose[self.used][:,pair]))
            low,high = combined.min(axis=0),combined.max(axis=0)
            span = float(np.max(high-low))
            if span<=1e-12:
                result[label] = {"reference_pixels":0,"pose_pixels":0,"iou":None}
                continue
            scale = (resolution-2)/span
            before = self._raster((self.reference[:,pair]-low)*scale+.5,resolution)
            after = self._raster((pose[:,pair]-low)*scale+.5,resolution)
            union = int(np.count_nonzero(before|after))
            result[label] = {"reference_pixels":int(np.count_nonzero(before)),
                             "pose_pixels":int(np.count_nonzero(after)),
                             "iou":float(np.count_nonzero(before&after)/union) if union else None}
        return {"resolution":resolution,"views":result}

    def _raster(self, coords, resolution):
        result = np.zeros((resolution,resolution),dtype=bool)
        for triangle in coords[self.triangles]:
            lo = np.maximum(0,np.floor(triangle.min(axis=0)).astype(int))
            hi = np.minimum(resolution-1,np.ceil(triangle.max(axis=0)).astype(int))
            a,b,c = triangle
            u,v = b-a,c-a
            det = u[0]*v[1]-u[1]*v[0]
            if abs(det)<1e-9 or np.any(hi<lo):
                continue
            x,y = np.meshgrid(np.arange(lo[0],hi[0]+1)+.5,np.arange(lo[1],hi[1]+1)+.5)
            s = ((x-a[0])*v[1]-(y-a[1])*v[0])/det
            t = (u[0]*(y-a[1])-u[1]*(x-a[0]))/det
            result[lo[1]:hi[1]+1,lo[0]:hi[0]+1] |= (s>=0)&(t>=0)&(s+t<=1)
        return result


def mirrored_displacement(left, right, *, normal_axis=0):
    delta = np.asarray(right,dtype=float).copy()
    left = np.asarray(left,dtype=float)
    if left.shape!=delta.shape or left.shape[-1:]!=(3,) or not left.size:
        raise ValueError("Expected corresponding bilateral displacement vectors")
    delta[...,normal_axis] *= -1
    return float(np.max(np.linalg.norm(left-delta,axis=-1)))


def paired_surface_gaps(reference, pose, vertex_pairs):
    """Measure declared paired seams. Automatic pairing needs author confirmation."""
    pairs = np.asarray(vertex_pairs,dtype=int)
    if pairs.ndim!=2 or pairs.shape[1]!=2 or not len(pairs):
        raise ValueError("Expected explicit paired seam indices")
    def gaps(coords):
        return np.linalg.norm(coords[pairs[:,0]]-coords[pairs[:,1]],axis=1)
    rest,posed = gaps(np.asarray(reference)),gaps(np.asarray(pose))
    return {"pair_count":len(pairs),"max_gap_m":float(np.max(posed)),
            "max_added_gap_m":float(np.max(posed-rest))}
