"""Deterministic review scenarios shared by the lab and regression runs."""
from .motor_contract import Command


def presets():
    tests = {}
    for side in ("L","R"):
        for axis in ("abd","flex"):
            for angle in (110,145,153,160):
                key = f"shoulder.{side}.{axis}.{angle}"
                tests[key] = (f"{side} shoulder {axis} {angle}°", "joints", side, {axis:angle,"elbow":20,"roll":15})
        for shape in ("sphere","cylinder"):
            for radius in (.022,.035):
                key = f"grip.{side}.{shape}.{radius}"
                tests[key] = (f"{side} {shape} {radius*1000:.0f} mm radius", "grip", side, (shape,radius))
        for digit in ("index","middle","ring","little"):
            tests[f"pinch.{side}.{digit}"] = (f"{side} thumb to {digit}", "pinch", side, digit)
    tests["shoulder.asymmetric"] = ("Combined raised-arm movement","joints","B",
        {"L":{"abd":159,"elbow":10,"roll":-9},"R":{"flex":87,"elbow":62}})
    tests["guard.skirt"] = ("Reach toward hips and skirt","joints","L",{"abd":8,"flex":-17,"elbow":11,"horiz":33})
    tests["guard.rear"] = ("Reach behind hips","joints","R",{"abd":13,"flex":-35,"elbow":65,"horiz":35})
    tests["guard.crossed"] = ("Crossed arms","joints","B",
        {s:{"abd":24,"flex":70,"horiz":64,"elbow":72} for s in ("L","R")})
    crossing_base={"abd":41.945,"flex":67.178,"elbow":95.501,"horiz":53.299,"roll":.520,"twist":16.585}
    tests["guard.intersect"] = ("Opposing hands across midline","joints","B",{
        "L":{**crossing_base,"dev":.806,"wrist":3.639},"R":{**crossing_base,"dev":3.567,"wrist":6.254}})
    tests["bilateral.clasp"] = ("Dynamic clasped hands","clasp","B",None)
    tests["bilateral.palms"] = ("Dynamic palm contact","bilateral","B","palms")
    tests["bilateral.index"] = ("Dynamic fingertip contact","bilateral","B","index")
    tests["target.reach"] = ("Single-hand wrist target","target","L",(.37,-.24,1.27))
    tests["target.outside"] = ("Out-of-range wrist target","target","L",(0,-3,1.4))
    return tests


def command_for(controller, key):
    name, kind, side, data = presets()[key]
    controller.reset_state()
    if kind=="joints":
        return Command(joints={side:data} if side!="B" else data)
    if kind=="target":
        return Command(wrist_targets={side:data})
    if kind=="grip":
        return grip_command(controller,side,*data)
    if kind=="pinch":
        return Command(joints={side:{"abd":50,"flex":20,"elbow":70}},pinches={side:data})
    if kind=="clasp":
        return Command(joints={"L":{"abd":34,"flex":43,"horiz":54,"elbow":95,"curl":.65},
                               "R":{"abd":36,"flex":38,"horiz":54,"elbow":98,"curl":.49}},bilateral_contact="palms")
    values = ({s:{"abd":36,"flex":49,"horiz":46,"elbow":63,"wrist":9} for s in ("L","R")} if data=="palms" else
              {s:{"abd":39,"flex":48,"horiz":44,"elbow":72,"wrist":14} for s in ("L","R")})
    return Command(joints=values,bilateral_contact=data)


def grip_command(controller,side,kind,radius):
    joints = {side:{"abd":47,"flex":24,"elbow":63}}
    feedback = controller.execute(Command(joints=joints))
    if feedback["status"]!="REACHED":
        raise RuntimeError("Open hand could not reach the grip workspace")
    return Command(joints=joints,grips={side:controller.auto_target(side,kind,radius)})
