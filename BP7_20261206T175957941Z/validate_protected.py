"""Compare evaluated head and lower-body vertices across the complete timeline."""
import json
import sys
from pathlib import Path

import bpy
import numpy as np

SOURCE, CANDIDATE, OUT=sys.argv[sys.argv.index("--")+1:][:3]
OUT=Path(OUT)


def fetch():
    o=bpy.data.objects["body"]
    scene=bpy.context.scene
    scene.frame_set(1)
    z=np.array([(o.matrix_world@v.co).z for v in o.data.vertices])
    regions={"head_above_1_50m":z>1.50,"lower_body_below_1_15m":z<1.15}
    shape=(scene.frame_end-scene.frame_start+1,len(z),3)
    results=np.empty(shape,dtype=np.float32)
    for f in range(scene.frame_start,scene.frame_end+1):
        scene.frame_set(f)
        mesh=o.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh.data.vertices.foreach_get("co",results[f-scene.frame_start].ravel())
    return results,regions


def main():
    bpy.ops.wm.open_mainfile(filepath=SOURCE, use_scripts=False)
    reference, regions=fetch()
    bpy.ops.wm.open_mainfile(filepath=CANDIDATE, use_scripts=False)
    candidate, found=fetch()
    if candidate.shape!=reference.shape or candidate.shape[0]!=337:
        raise ValueError("Mismatched protected geometry or timeline")
    report={}
    for name,mask in regions.items():
        if not np.array_equal(mask,found[name]):
            raise ValueError(f"Changed rest region: {name}")
        delta=np.linalg.norm(reference[:,mask]-candidate[:,mask],axis=2)
        report[name]={"vertices":int(mask.sum()),"frames":len(delta),
                      "peak_evaluated_delta_m":float(delta.max())}
    (OUT/"protected_geometry.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    if any(v["peak_evaluated_delta_m"]>1e-6 for v in report.values()):
        raise ValueError("Protected evaluated geometry changed")


if __name__=="__main__":
    main()

