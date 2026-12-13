"""Reopen both candidates and prove authored R6 and historical BP8 playback preservation."""
import hashlib
import json
import sys
from pathlib import Path

import bpy

STAGE=Path(__file__).resolve().parents[1]
PROJECT=STAGE.parents[1]
BACKUP=PROJECT/"backups"/"M1.1-A_before"
sys.dont_write_bytecode=True
sys.path.insert(0,str(PROJECT/"verification"))
import verify_foundation as verify

KEY="M1_1A_StructuralShoulders"
WELD="M1_1A_ShoulderSurfaceNormals"


def fingerprint():
    s=bpy.data.objects["body"]
    canonical=[[sorted((s.vertex_groups[g.group].name,g.weight) for g in v.groups
                 if s.vertex_groups[g.group].name!=WELD)] for v in s.data.vertices]
    return verify.digest(canonical)


def read():
    d=verify.inspect()
    char=verify.character(d)
    body=char["meshes"]["body"]
    body["weight_counts"]=dict(body["weight_counts"])
    body["morphs"]=dict(body["morphs"])
    body.pop("weights")
    body["weight_counts"].pop(WELD,None)
    shape=body["morphs"].pop(KEY,None)
    if shape:
        assert shape["relative"]=="Basis" and shape["xyz"]==body["morphs"]["Basis"]["xyz"]
        key=bpy.data.objects["body"].data.shape_keys.key_blocks[KEY]
        assert key.value==0.
        w=bpy.data.objects["body"].modifiers[WELD]
        assert not w.show_viewport and not w.show_render and w.vertex_group==WELD
    body["modifier_stack"]=[[name,kind,{k:v for k,v in opts.items() if k!="is_active"}]
                              for name,kind,opts in body["modifier_stack"] if name!=WELD]
    return char,fingerprint(),d["actions"]


def main():
    master=STAGE/"BlackPrince_Master.blend"
    lab=STAGE/"BlackPrince_MovementLab.blend"
    master_base=BACKUP/"staging/M1.1/BlackPrince_Master.blend"
    lab_base=BACKUP/"staging/M1.1/BlackPrince_MovementLab.blend1"
    protected=verify.load(BACKUP/"manifest.json")
    for row in protected:
        assert verify.sha(PROJECT/row["file"])==verify.sha(BACKUP/row["file"])==row["sha256"]
    verify.open_blend(master_base)
    inspect_master=read()
    authored=verify.evaluated_hashes()
    verify.open_blend(master)
    candidate=read()
    if candidate!=inspect_master:
        for k,v in candidate[0].items():
            if v!=inspect_master[0][k]:
                print("CHARACTER_DIFF",k,flush=True)
                if isinstance(v,dict):
                    for sub in v:
                        if v[sub]!=inspect_master[0][k].get(sub):
                            if k=="meshes":
                                print("MESH_DIFF",sub,[n for n,vv in v[sub].items() if vv!=inspect_master[0][k][sub].get(n)],flush=True)
                            else:
                                print("DIFF",sub,str(v[sub])[:300],flush=True)
        print("SIGNATURES",candidate[1]==inspect_master[1],candidate[2]==inspect_master[2],flush=True)
        raise RuntimeError("Unexpected stored changes")
    evaluated=verify.evaluated_hashes()
    assert evaluated==authored, [i+1 for i,(a,b) in enumerate(zip(evaluated,authored)) if a!=b][:40]
    print("M1A_MASTER_EXACT",len(authored),flush=True)
    verify.open_blend(lab_base)
    inspect_lab=read()
    verify.open_blend(lab)
    assert read()==inspect_lab
    frames=verify.verify_bp8()
    verify.approved_binding()
    assert verify.evaluated_hashes()==authored
    checked={"status":"PASS","blender":bpy.app.version_string,"r6_frames_exact":len(authored),
             "bp8":frames,"protected_files":{row["file"]:row["sha256"] for row in protected},
             "preserved_master_actions":list(inspect_master[2]),"preserved_lab_actions":list(inspect_lab[2]),
             "predecessor_asset_sha256":verify.sha(lab_base),
             "verified": ["bind geometry and topology","unmodified original skin weights","shape keys","UV maps",
                          "materials and packed textures","rest bones and hierarchy","authored actions and slots"],
             "master_sha256":verify.sha(master),"lab_sha256":verify.sha(lab)}
    verify.store(STAGE/"verification"/"regression.json",checked)
    verify.store(STAGE/"movement_lab"/"binding.json",{
        "master":checked["master_sha256"],"lab":checked["lab_sha256"],"character":verify.digest(inspect_master[0])})
    print("M1A_PRESERVED",json.dumps(checked),flush=True)


if __name__=="__main__":
    main()
