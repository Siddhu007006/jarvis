"""Summarize the saved Workbench views without modifying their source PNGs."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
font = ImageFont.load_default(size=19)
rows = [
    ("Skirt probe - comparison, handling off","skirt_probe_raw_100"),
    ("Skirt probe - guarded alternative","skirt_probe_guarded_100"),
    ("Rear probe - comparison, handling off","rear_probe_raw_100"),
    ("Rear probe - guarded alternative","rear_probe_guarded_100"),
    ("Hands near hips - guarded","hips_guarded_100"),
    ("Forward reach across chest - guarded","across_guarded_100"),
    ("Behind-back route - one third","rear_guarded_33"),
    ("Behind-back route - two thirds","rear_guarded_67"),
    ("Behind-back route - endpoint","rear_guarded_100"),
]
for name,selected in (("guard_comparison",rows[:4]),("movement_review",rows[4:])):
    sheet = Image.new("RGB",(1130,303*len(selected)+36),"#232833")
    draw = ImageDraw.Draw(sheet)
    views=(("Front","front"),("Rear","rear"),("Side","side"),("Three-quarter","3q"))
    for j,(label,_) in enumerate(views):
        draw.text((22+280*j,10),label,font=font,fill="white")
    for i,(label,stem) in enumerate(selected):
        y = 40+303*i
        draw.text((16,y),label,font=font,fill="white")
        for j,(_,view) in enumerate(views):
            with Image.open(ROOT/"review"/f"{stem}_{view}.png") as img:
                sheet.paste(img.resize((270,261),Image.Resampling.LANCZOS),(280*j+10,y+27))
    sheet.save(ROOT/f"{name}.png")

