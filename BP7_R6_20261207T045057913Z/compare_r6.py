"""Create matched close-up boards from independently reopened R5 and R6 renders."""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parent
POSES=(("037","L","Overhead"),("037","R","Overhead"),("073","L","Left wave"),("145","R","Right wave"),
       ("283","L","Absolute Cinema"),("283","R","Absolute Cinema"),("274","L","Rise from prayer"))
VIEWS=(("front","Front"),("side","Side"),("three_quarter","Three-quarter"))
COLS=3
WIDTH,HEIGHT=440,430


def read(label,frame,side,view):
    return Image.open(ROOT/"renders"/label/f"{frame}_{side}_{view}.png").convert("RGB")


def pose_comparison(frame,side,title):
    board=Image.new("RGB",(COLS*WIDTH,2*HEIGHT),(26,26,30))
    draw=ImageDraw.Draw(board)
    for row,label in enumerate(("r5","r6")):
        for col,(view,view_name) in enumerate(VIEWS):
            tile=read(label,frame,side,view)
            tile.thumbnail((WIDTH,HEIGHT-25))
            x,y=col*WIDTH,row*HEIGHT
            board.paste(tile,(x+(WIDTH-tile.width)//2,y+25))
            draw.text((x+7,y+6),f"{label.upper()} / {title} frame {frame} / {view_name}",fill="white")
    board.save(ROOT/"comparisons"/f"{frame}_{side}.png")


def seam_details():
    frames=(("037","L",(140,210,367,431)),("073","L",(140,210,367,431)),
            ("145","R",(280,210,507,431)),("283","L",(140,210,367,431)))
    width,height=285,303
    board=Image.new("RGB",(len(frames)*width,2*height),(26,26,30))
    draw=ImageDraw.Draw(board)
    for row,label in enumerate(("r5","r6")):
        for col,(frame,side,box) in enumerate(frames):
            tile=read(label,frame,side,"three_quarter").crop(box)
            tile.thumbnail((width,height-25))
            x,y=col*width,row*height
            board.paste(tile,(x+(width-tile.width)//2,y+25))
            draw.text((x+6,y+7),f"{label.upper()} / Frame {frame} / {side}",fill="white")
    board.save(ROOT/"comparisons"/"armhole_detail.png")


def main():
    (ROOT/"comparisons").mkdir(exist_ok=True)
    for frame,side,title in POSES:
        pose_comparison(frame,side,title)
    seam_details()
    print("R6_COMPARISONS",len(POSES)+1)


if __name__=="__main__":
    main()

