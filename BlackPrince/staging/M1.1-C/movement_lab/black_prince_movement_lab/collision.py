"""Swept collision queries for articulated limb proxies, in metres and seconds.

Static proxies are convex pieces. A sphere is swept against their radius-expanded
planes, a conservative approximation at convex edges. Moving sphere pairs use
relative motion. The evaluator supplies joint-arc subdivisions and their error bound.
"""
from dataclasses import dataclass
from itertools import pairwise

import numpy as np

SIDES = ("L", "R")
EPS = 1e-8
SKIN = .001
CONTACT_GAP = .012


@dataclass(frozen=True)
class Solid:
    name: str
    category: str
    normals: np.ndarray
    offsets: np.ndarray
    outline: np.ndarray
    floor: float
    ceiling: float


@dataclass(frozen=True)
class Hit:
    limb: str
    member: str
    obstacle: str
    category: str
    fraction: float
    point_m: tuple
    depth_m: float
    normal: tuple


def hull(points):
    """Convex perimeter, counterclockwise."""
    unique = sorted(set(map(tuple, points)))
    if len(unique) < 3:
        raise ValueError("A collision section requires three distinct points")

    def chain(ordered):
        result = []
        for point in ordered:
            while len(result) >= 2:
                a, b = result[-2:]
                turn = (b[0]-a[0])*(point[1]-a[1])-(b[1]-a[1])*(point[0]-a[0])
                if turn > 1e-9:
                    break
                result.pop()
            result.append(point)
        return result[:-1]

    return np.asarray(chain(unique)+chain(reversed(unique)))


def section(name, category, points, floor, ceiling):
    outline = hull(points)
    edges = np.roll(outline, -1, axis=0)-outline
    xy = np.column_stack((edges[:, 1], -edges[:, 0]))
    xy /= np.linalg.norm(xy, axis=1)[:, None]
    normals = np.vstack((np.column_stack((xy, np.zeros(len(xy)))), [(0, 0, -1), (0, 0, 1)]))
    offsets = np.r_[np.sum(xy*outline, axis=1), -floor, ceiling]
    return Solid(name, category, normals, offsets, outline, floor, ceiling)


class Collider:
    def __init__(self, solids, radii, members, adjacent=(), skin=SKIN):
        self.solids = tuple(solids)
        self.radii = np.asarray(radii)
        self.members = tuple(members)
        self.skin = skin
        width = max((len(x.offsets) for x in solids), default=0)
        self.normals = np.zeros((len(solids), width, 3))
        self.offsets = np.full((len(solids), width), 100.)
        self.valid = np.ones((2, len(radii), len(solids)), dtype=bool)
        for i, solid in enumerate(solids):
            self.normals[i, :len(solid.offsets)] = solid.normals
            self.offsets[i, :len(solid.offsets)] = solid.offsets
            for side_index, side in enumerate(SIDES):
                for member_index, member in enumerate(members):
                    if (side, member, solid.name) in adjacent:
                        self.valid[side_index, member_index, i] = False

    def sweep(self, start, end, margin=0., skin=None):
        """First entry and deepest sampled depth for the limiting pair on this segment."""
        hits = []
        skin = self.skin if skin is None else skin
        radius = self.radii + skin + margin
        if self.solids:
            a = np.einsum("qmc,spc->qmsp", start, self.normals) - self.offsets
            b = np.einsum("qmc,spc->qmsp", end, self.normals) - self.offsets
            a -= radius[None, :, None, None]
            b -= radius[None, :, None, None]
            delta = b - a
            with np.errstate(divide="ignore", invalid="ignore"):
                root = np.divide(-a, delta, out=np.zeros_like(a), where=abs(delta)>EPS)
            enters = np.max(np.where(delta < -EPS, root, 0.), axis=-1)
            leaves = np.min(np.where(delta > EPS, root, 1.), axis=-1)
            parallel_outside = np.any((abs(delta) <= EPS) & (a >= -EPS), axis=-1)
            live = (enters < leaves-EPS) & ~parallel_outside & self.valid
            if np.any(live):
                side, member, solid = np.unravel_index(np.argmin(np.where(live, enters, 2.)), live.shape)
                frac = float(enters[side, member, solid])
                plane = np.argmax(a[side, member, solid]+frac*delta[side, member, solid])
                normal = self.normals[solid, plane]
                center = start[side, member] + frac*(end[side, member]-start[side, member])
                # The lower envelope of inward distances peaks at an intersection
                # of two planes or at an interval boundary.
                left = a[side, member, solid]
                rate = delta[side, member, solid]
                numerator = left[:, None]-left
                denominator = rate-rate[:, None]
                ts = np.divide(numerator, denominator, out=np.zeros_like(denominator), where=abs(denominator)>EPS)
                ts = np.r_[ts.ravel(), frac, leaves[side, member, solid]]
                ts = ts[(ts>=frac)&(ts<=leaves[side, member, solid])]
                depth = max(0., -float(np.max(left+ts[:, None]*rate, axis=1).min())-skin-margin)
                proxy = self.solids[solid]
                hits.append(Hit(SIDES[side], self.members[member], proxy.name, proxy.category, frac,
                                tuple(center-normal*radius[member]), depth, tuple(normal)))
        relative = start[0, :, None]-start[1, None, :]
        velocity = end[0, :, None]-end[1, None, :]-relative
        rr = self.radii[:, None]+self.radii[None, :]
        aa = np.einsum("ijc,ijc->ij", velocity, velocity)
        bb = np.einsum("ijc,ijc->ij", relative, velocity)
        cc = np.einsum("ijc,ijc->ij", relative, relative)-(rr+skin+margin)**2
        disc = bb*bb-aa*cc
        root = np.divide(-bb-np.sqrt(np.maximum(0.,disc)), aa, out=np.full_like(aa,2.), where=aa>EPS)
        first = np.where(cc < -EPS, 0., np.where((disc>EPS**2)&(root>=0.)&(root<1.),root,2.))
        i,j = np.unravel_index(np.argmin(first),first.shape)
        t = float(first[i,j])
        if t<1.:
            normal = relative[i,j]+t*velocity[i,j]
            length = np.linalg.norm(normal)
            normal = normal/length if length>EPS else np.array([1.,0.,0.])
            nearest = float(np.clip(-bb[i,j]/aa[i,j],0.,1.)) if aa[i,j]>EPS else 0.
            depth = max(0.,float(rr[i,j]-np.linalg.norm(relative[i,j]+nearest*velocity[i,j])))
            point = start[0,i]+t*(end[0,i]-start[0,i])-normal*self.radii[i]
            hits.append(Hit("L/R", self.members[i],self.members[j],"opposing limb",t,tuple(point),depth,tuple(normal)))
        return min(hits, key=lambda hit: hit.fraction, default=None)

    def contact(self, centers, side, expected):
        """Closest intended hand contact to a named surface, without permitting entry."""
        best = None
        i = SIDES.index(side)
        for j, solid in enumerate(self.solids):
            if solid.category != expected and solid.name != expected:
                continue
            values = centers[i]@solid.normals.T-solid.offsets-self.radii[:,None]
            planes = np.argmax(values, axis=1)
            distances = values[np.arange(len(planes)), planes]
            for member, gap in enumerate(distances):
                if not self.members[member].startswith(("palm","digit")) or not -EPS<=gap<=CONTACT_GAP:
                    continue
                if best is None or gap<best[0]:
                    normal = solid.normals[planes[member]]
                    best = (float(gap),solid.name,tuple(centers[i,member]-normal*(self.radii[member]+gap)))
        return best


def walk_segments(samples, collide, margin):
    """Return the safe prefix and first blocked segment."""
    for index, (current, next_pose) in enumerate(pairwise(samples)):
        hit = collide(current, next_pose, margin=margin)
        if hit is not None:
            return index+1, hit
    return len(samples), None

