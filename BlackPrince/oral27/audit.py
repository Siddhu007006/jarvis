"""Inspect actual mouth islands and authored keys of the protected Blender source."""
from collections import Counter
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent))
from BlackPrince.face26r2.audit import components
from BlackPrince.face26r1.surface_study import DETACH
from BlackPrince.ues.publication import atomic_json,read,sha

OUT=ROOT/"staging/UES-2.7/verification"
KEYS=("大開口","あ","い","う","え","お","舌出し大","舌出し小","口角上げ","口角下げ",
      "vrc.v_pp","vrc.v_th","vrc.v_dd","vrc.v_aa","vrc.v_ou","vrc.v_ih")


def render(ctx,name,angles=("front","quarter","side"),*,dressed=False):
    scene=ctx.scene
    scene.render.engine="BLENDER_WORKBENCH"
    shade=scene.display.shading
    shade.light="STUDIO"
    shade.color_type="TEXTURE"
    shade.show_cavity=False
    for obj in scene.objects:
        if obj.type=="MESH":
            obj.hide_render=obj.name!="body" and not (dressed and not obj.hide_get())
    for material in bpy.data.materials:
        if material.node_tree:
            node=next((n for n in material.node_tree.nodes if n.type=="TEX_IMAGE" and n.image),None)
            if node is not None:
                material.node_tree.nodes.active=node
    scene.render.resolution_x,scene.render.resolution_y=496,350
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG"
    if scene.camera is None or scene.camera.name!="Oral diagnostic":
        c=bpy.data.objects.new("Oral diagnostic",bpy.data.cameras.new("Oral diagnostic"))
        scene.collection.objects.link(c)
        scene.camera=c
        c.data.type="ORTHO"
        c.data.ortho_scale=.145
    center=Vector((0.,-.090,1.490))
    views={"front":(0.,-1.,.04),"quarter":(.50,-1.,.04),"side":(.95,-.38,.07),
           "inside":(.24,-1.,-.32)}
    for view in angles:
        camera=scene.camera
        camera.location=center+Vector(views[view])
        camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath=str(OUT/"renders"/f"{name}-{view}.png")
        bpy.ops.render.render(write_still=True)


def main():
    ctx=bpy.context
    rig=DETACH(ctx.scene)
    skin=bpy.data.objects["body"]
    shapekeys=skin.data.shape_keys.key_blocks
    for k in list(shapekeys)[1:]:
        k.value=0.
    body=np.asarray([tuple(v.co) for v in shapekeys[0].data])
    source=sha(bpy.data.filepath)
    manifest=read(ROOT/"capabilities/ues_body_v1.json")
    assert source==manifest["source"]["master_sha256"]
    groups={g.index:g.name for g in skin.vertex_groups}
    xyz={k:np.asarray([tuple(v.co) for v in shapekeys[k].data]) for k in KEYS}
    islands=[]
    x,y,z=body.T
    oral=(abs(x)<.036)&(y<-.053)&(z>1.467)&(z<1.531)
    for ids in components(skin):
        mask=oral[ids]
        if not mask.any():
            continue
        positions=body[ids]
        if len(ids)<2 and mask.sum()<2:
            continue
        selection=set(ids)
        polys=[p for p in skin.data.polygons if p.vertices[0] in selection]
        weights=Counter(groups[g.group] for i in ids for g in skin.data.vertices[i].groups if g.weight>.05)
        islands.append({"ids":ids,"bounds":[positions.min(axis=0).tolist(),positions.max(axis=0).tolist()],
               "centre":positions.mean(axis=0).tolist(),"oral_vertices":int(mask.sum()),
               "weights":dict(weights),"materials":dict(Counter(skin.material_slots[p.material_index].name for p in polys)),
               "deltas":{name:{"peak_mm":float(1000*np.linalg.norm(coords[ids]-positions,axis=1).max()),
                  "mean_pos_mm":(coords[ids].mean(axis=0)*1000).tolist(),
                  "min_pos_mm":(coords[ids].min(axis=0)*1000).tolist(),
                  "max_pos_mm":(coords[ids].max(axis=0)*1000).tolist()}
                        for name,coords in xyz.items()}})
    keys={n:{"relative_to":shapekeys[n].relative_key.name,
             "moved_oral_vertices":int(np.sum(np.linalg.norm(c[oral]-body[oral],axis=1)>.00015))}
          for n,c in xyz.items()}
    info={"schema":"mk37.ues2.oral_source/1","master_sha256":source,
          "jaw_bones":[b.name for b in rig.data.bones if "jaw" in b.name.lower()],
          "oral_bones":[s for s in manifest["segments"] if "tongue" in s["id"] or "jaw" in s["id"]],
          "source_visemes":{k:v["morphs"] for k,v in manifest["expressions"]["vrm1"].items()
                             if k in ("aa","ih","ou","ee","oh")},"source_keys":keys,"islands":islands}
    atomic_json(OUT/"source.json",info)
    (OUT/"renders").mkdir(exist_ok=True)
    render(ctx,"source-neutral")
    for n,label in (("大開口","source-open"),("舌出し大","source-tongue"),("vrc.v_th","source-teeth-witness"),
                    ("vrc.v_pp","source-lip-press")):
        shapekeys[n].value=1.
        ctx.view_layer.update()
        render(ctx,label,("front","quarter","inside"))
        shapekeys[n].value=0.
    print("UES27_SOURCE",[(len(a["ids"]),a["oral_vertices"]) for a in islands],flush=True)


if __name__=="__main__":
    main()
