"""Compose before/after visual comparisons from the actual Blender review exports."""
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

HERE=Path(__file__).resolve().parent
evidence={row["case"]:row for row in json.loads((HERE/"anatomical_verification.json").read_text(encoding="utf-8"))["cases"]}
small=ImageFont.load_default(size=16)
large=ImageFont.load_default(size=22)
views=(("Front","front"),("Side","side"),("Rear","rear"),("Three-quarter","quarter"))
rows={
   "rear":("Behind the lower back","L","LR"),
   "hips":("Hands on upper hips","L","LR"),
   "across":("Contralateral reach","L","R"),
   "skirt":("Palms against skirt","L","LR"),
   "waist":("Palms on waist","R","LR"),
   "pelvis":("Outer garment over pelvis","L","LR"),
}
for key,(title,side,alternate) in rows.items():
    primary=evidence[f"{key}_{side}"]["pose_status"].title()
    other=evidence[f"{key}_{alternate}"]["pose_status"].title()
    picks=(("M1.1-C endpoint",f"{key}_before"),("R1 approach midpoint",f"{key}_{side}_mid"),
           (f"R1 {side} endpoint - {primary}",f"{key}_{side}_final"),(f"R1 {alternate} endpoint - {other}",f"{key}_{alternate}_final"))
    sheet=Image.new("RGB",(1200,1250),"#202636")
    d=ImageDraw.Draw(sheet)
    d.text((12,6),title,font=large,fill="white")
    for x,(name,_) in enumerate(views):
        d.text((14+300*x,37),name,font=small,fill="#dbe4f3")
    for y,(label,stem) in enumerate(picks):
        top=62+298*y
        d.text((12,top),label,font=small,fill="#e7eaff")
        for x,(_,view) in enumerate(views):
            name=HERE/"views"/f"{stem}_{view}.png"
            if not name.is_file():
                d.text((12+300*x,top+40),"View unavailable",font=small,fill="#dbe4f3")
                continue
            with Image.open(name) as src:
                sheet.paste(src.resize((283,273),Image.Resampling.LANCZOS),(8+x*300,top+20))
    sheet.save(HERE/f"{key}_comparison.png")

