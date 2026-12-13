"""Generate the movement matrix, evidence boards and owner result template."""
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw

OUT=Path(__file__).resolve().parent
D=json.loads((OUT/"clips.json").read_text())
AUTO=json.loads((OUT/"automated_qualification.json").read_text())
PICS=json.loads((OUT/"endpoint_renders.json").read_text())
WIT=json.loads((OUT/"witness_renders.json").read_text())
FAILURES=json.loads((OUT/"failure_closeups.json").read_text())
EXACT=json.loads((OUT/"exact_failure_witnesses.json").read_text())


def jwrite(name,value):
    (OUT/name).write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def boards(cases):
    board_dir=OUT/"contact_sheets"
    board_dir.mkdir(exist_ok=True)
    for section in D["sections"]:
        ordered=[x for x in cases if x["id"].partition(".")[0]==section["id"]]
        for page,first in enumerate(range(0,len(ordered),20),1):
            cols=4
            w,h=260,244
            subset=ordered[first:first+20]
            canvas=Image.new("RGB",(w*cols,h*((len(subset)+cols-1)//cols)),(21,23,28))
            draw=ImageDraw.Draw(canvas)
            for i,case in enumerate(subset):
                older=PICS[case["id"]]
                path=OUT/(FAILURES[case["id"]]["render"] if case["id"] in FAILURES else older["render"])
                image=Image.open(path).convert("RGB")
                image.thumbnail((w-4,h-43))
                ox,oy=i%cols*w,i//cols*h
                canvas.paste(image,(ox+(w-image.width)//2,oy+3))
                color={"PASS":"#88d8aa","FAIL":"#ffaeab","APPROXIMATED":"#f4d389","UNSUPPORTED":"#ccb5ff"}[case["verdict"]]
                draw.text((ox+7,oy+h-39),f"{case['side']}  {case['title'][:32]}",fill="white")
                draw.text((ox+7,oy+h-22),f"{case['verdict']}    F{case['witness_frame']}",fill=color)
            canvas.save(board_dir/f"{section['id']}_{page}.png")


def audit_files():
    source=Path(D["source_path"])
    recorded=D["source_sha256"]
    assert recorded==sha(source)
    audit=json.loads((OUT/"reopened_assets.json").read_text())
    count=sum(d["frames"][1]-d["frames"][0]+1 for d in audit.values())
    assert count==D["frames"]==AUTO["total_frames"]
    assert sha(OUT/D["master"])==AUTO["asset_sha256"]
    for filename,data in audit.items():
        assert sha(OUT/filename)==data["sha256"]
    jwrite("source_integrity.json",{"path":str(source),"before_sha256":recorded,"after_sha256":sha(source),
                                    "unchanged":True,"historical_reference":str(source.parent/"trial_inner_support"/source.name),
                                    "verified_saved_diagnostics":len(audit)+1})


def main():
    audit_files()
    path=OUT/"manual_verification.json"
    if not path.exists():
        seed={"origin":"Owner visual verification","source_sha256":D["source_sha256"],"results":{
            case["id"]:{"verdict":"NOT TESTED","observation":"","observed_frame":None,"mode":None,"joint_degrees":None}
            for case in D["catalog"]}}
        jwrite(path.name,seed)
    manual=json.loads(path.read_text(encoding="utf-8"))
    readiness=[]
    cases=AUTO["cases"]
    for case in cases:
        owner=manual["results"].get(case["id"],{})
        manual_result=owner.get("verdict","NOT TESTED")
        readiness.append({"id":case["id"],"movement":case["title"],"side":case["side"],"automated":case["verdict"],
                          "owner":manual_result,"qualified":case["verdict"]==manual_result=="PASS",
                          "witness_frame":case["witness_frame"],"witness_joint":case["witness_joint"],
                          "automated_reason":case["reason"],"owner_observation":owner.get("observation",""),
                          "endpoint_image":PICS[case["id"]]["render"],
                          "witness_images":WIT.get(case["id"],{}).get("renders",[])+
                              ([FAILURES[case["id"]]["render"]] if case["id"] in FAILURES else []),
                          "exact_geometry_witness":EXACT.get(case["id"],{}).get("geometry",{})})
    jwrite("readiness_matrix.json",readiness)
    with (OUT/"readiness_matrix.csv").open("w",newline="",encoding="utf-8-sig") as dest:
        csv_writer=csv.DictWriter(dest,fieldnames=list(readiness[0]))
        csv_writer.writeheader()
        for row in readiness:
            csv_writer.writerow({**row,"witness_images":", ".join(row["witness_images"]),
                                 "exact_geometry_witness":json.dumps(row["exact_geometry_witness"])})
    boards(cases)
    summary={}
    for section in D["sections"]:
        summary[section["id"]]=dict(Counter(c["verdict"] for c in cases if c["id"].startswith(section["id"]+".")))
    jwrite("chapter_results.json",summary)
    print("SUMMARY",AUTO["counts"],"owner qualified",sum(r["qualified"] for r in readiness), "chapters",summary)


if __name__=="__main__":
    main()

