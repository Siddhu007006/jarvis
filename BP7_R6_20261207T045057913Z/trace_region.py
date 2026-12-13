"""Trace the visible notch from screen samples to bind-space mesh faces."""
import json
import sys
from collections import Counter
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
from mathutils.bvhtree import BVHTree

OUT=Path(sys.argv[sys.argv.index("--")+1])
LABEL=sys.argv[sys.argv.index("--")+2]
sys.dont_write_bytecode=True
sys.path.insert(0,str(OUT))
from render_r6 import SC, setup, target_view

VIEWS={
    "three_quarter":[(192,261),(197,271),(202,285),(207,295),(213,307),(199,279),
                      (188,279),(220,290),(276,309),(280,336),(287,351),(279,372),(275,390)],
    "front":[(232,270),(246,277),(255,289),(264,302),(273,316),(283,325),(303,310),(306,320)],
    "side":[(303,367),(307,385),(312,400),(330,420),(315,335)],
}


def wire(obj):
    graph=Counter()
    for face in obj.data.polygons:
        graph.update(tuple(sorted(e)) for e in face.edge_keys)
    return graph


def main():
    camera=setup()
    objects=[bpy.data.objects[name] for name in ("body","cloth1","hair","metal")]
    topology={o.name:wire(o) for o in objects}
    observations=[]
    for f in (19,37,73,283):
        SC.frame_set(f)
        dg=bpy.context.evaluated_depsgraph_get()
        meshes={}
        for o in objects:
            e=o.evaluated_get(dg)
            verts=[e.matrix_world@v.co for v in e.data.vertices]
            meshes[o.name]=(verts,BVHTree.FromPolygons(verts,[tuple(p.vertices) for p in e.data.polygons]))
        for view,pixels in VIEWS.items():
            target_view(camera,"L",view)
            basis=camera.rotation_euler.to_quaternion()
            forward=basis@Vector((0,0,-1))
            paper=camera.data.ortho_scale/SC.render.resolution_x
            for x,y in pixels:
                start=camera.location+basis@Vector(((x+.5-325)*paper,(300-y-.5)*paper,0.))
                result=[]
                for o in objects:
                    coords,bvh=meshes[o.name]
                    origin=start.copy()
                    for layer in range(2):
                        p,n,i,ds=bvh.ray_cast(origin,forward,3.)
                        if p is None:
                            break
                        poly=o.data.polygons[i]
                        result.append({"object":o.name,"layer":layer,"face":i,"material":o.data.materials[poly.material_index].name,
                                       "witness_m":list(p),"distance_m":(p-start).length,
                                       "vertices":[{"id":v,"rest":list(o.data.vertices[v].co),
                                                    "posed":list(coords[v]),"screen":list(world_to_camera_view(SC,camera,coords[v])),
                                                    "weights":{o.vertex_groups[s.group].name:s.weight for s in o.data.vertices[v].groups if s.weight>.01}}
                                                   for v in poly.vertices],
                                       "boundary_edges":[list(edge) for edge in poly.edge_keys
                                                         if topology[o.name][tuple(sorted(edge))]==1]})
                        origin=p+forward*.00005
                observations.append({"frame":f,"view":view,"pixel":[x,y],"hits":sorted(result,key=lambda r:r["distance_m"])})
    name="region_trace.json" if LABEL=="r5" else f"region_trace_{LABEL}.json"
    (OUT/name).write_text(json.dumps(observations,indent=2))
    print("TRACED_RAYS",len(observations),flush=True)


if __name__=="__main__":
    main()

