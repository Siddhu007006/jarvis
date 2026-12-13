"""Build four-view evidence boards from the independently rendered review files."""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parent
REVIEW=ROOT/"review_handoff"
VIEWS=("front","rear","side","3q")


def board(case,angle,kind):
    labels=("Same bones, old skinning","Structural shoulder")
    image=Image.new("RGB",(4*300,2*303),(33,36,40))
    draw=ImageDraw.Draw(image)
    for y,mode in enumerate(("matched_baseline","corrected")):
        for x,view in enumerate(VIEWS):
            f=REVIEW/f"{case}_{angle:03}_{mode}_{kind}_{view}.png"
            with Image.open(f) as raw:
                tile=raw.convert("RGB")
            tile.thumbnail((290,269))
            draw.text((x*300+8,y*303+4),f"{labels[y]} | {angle} deg | {view}",fill="white")
            image.paste(tile,(x*300+(300-tile.width)//2,y*303+24))
    image.save(REVIEW/f"{case}_{angle:03}_{kind}_comparison.jpg",quality=90)


for case,angle in (("left_forward",95),("left_forward",170),("right_forward",160),("both_lateral",175)):
    for kind in ("skin","dressed"):
        board(case,angle,kind)
print("M1A_COMPARISON_SHEETS",8)
