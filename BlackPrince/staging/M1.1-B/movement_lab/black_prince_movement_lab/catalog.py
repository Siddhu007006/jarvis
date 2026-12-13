"""BP8 movement recipes. All angles are diagnostic controls in degrees."""
from random import Random
from .motion import DIGITS, SIDES

CATEGORIES=(
    ("shoulders","Shoulder and upper arm"),("forearms","Elbow and forearm"),
    ("wrists","Wrist"),("left_fingers","Left finger articulation"),("right_fingers","Right finger articulation"),
    ("gestures","Functional hand gestures"),("bilateral","Coordinated bilateral movement"),("stress","Combined stress"),
)
H={"abd":47,"flex":18,"elbow":74}
OPEN={d+str(i):0 for d in DIGITS for i in (1,2,3)}
RELAX={"index1":8,"middle1":11,"ring1":16,"little1":20,"index2":6,"middle2":9,"ring2":13,"little2":16,"cup":5}


def shape(curl,open_digits=(),thumb=None):
    values={}
    for digit in DIGITS[1:]:
        group=(0,0,0) if digit in open_digits else curl
        for i,angle in enumerate(group,1):
            values[digit+str(i)]=angle
    if thumb:
        values.update(thumb)
    return values


def compose(proximal=None,digits=None):
    return {**(proximal or H),**(digits or {})}


def spec():
    entries=[]
    def add(cat,name,side,positions,profile="direct",contact=None,reference=None):
        ident=f"{cat}.{side}."+name.lower().replace(" ","_").replace("–","-").replace("/","-")
        entries.append({"id":ident,"category":cat,"title":name,"side":side,"waypoints":positions,
                        "profile":profile,"contact":contact,"reference":reference})

    shoulder=(
        ("Elevation",{"elev":21}),("Depression",{"elev":-8}),("Protraction",{"pro":18}),
        ("Retraction",{"pro":-15}),("Flexion",{"abd":8,"flex":147}),("Extension",{"abd":14,"flex":-33}),
        ("Abduction",{"abd":145}),("Adduction",{"abd":8}),("Internal rotation",{"abd":70,"elbow":75,"roll":61}),
        ("External rotation",{"abd":70,"elbow":75,"roll":-51}),
        ("Horizontal adduction",{"abd":74,"horiz":62,"elbow":18}),("Horizontal abduction",{"abd":73,"horiz":-27,"elbow":16}),
        ("Overhead reach",{"abd":157,"horiz":24,"elev":8,"elbow":9}),
        ("Forward reach",{"abd":10,"flex":92,"elbow":16}),("Lateral reach",{"abd":90,"elbow":14}),
        ("Backward reach",{"abd":15,"flex":-33,"elbow":30}),("Across-body reach",{"abd":62,"horiz":61,"elbow":49}),
        ("Behind-torso reach",{"abd":15,"flex":-29,"horiz":-14,"elbow":65,"roll":50}),
    )
    for side in SIDES:
        for title,cfg in shoulder:
            add("shoulders",title,side,[{side:cfg}],"approx" if title in
                {"Protraction","Retraction","Behind-torso reach","Elevation","Depression"} else "direct")
        add("shoulders","Circumduction",side,[{side:v} for v in
            ({"abd":22,"flex":82},{"abd":32,"flex":125},{"abd":106,"flex":83},
             {"abd":116},{"abd":78,"horiz":-21},{"abd":26,"flex":-24})],"approx")

    add("shoulders","Bilateral overhead","B",[{s:{"abd":154,"horiz":18,"elev":6,"elbow":12} for s in SIDES}])
    add("shoulders","Asymmetric scapular coordination","B",[{"L":{"abd":124,"elev":10},"R":{"flex":-25,"pro":-12}}],"approx")
    for side in SIDES:
        for title,angles in (("Elbow flexion", [35,84,128]),("Elbow extension",[105,58,0]),
                             ("Repeated bend and straighten",[45,112,8,112,8])):
            add("forearms",title,side,[{side:{"abd":39,"elbow":e}} for e in angles])
        for bend in (15,60,95,120):
            for title,twist in (("Pronation",62),("Supination",-62)):
                add("forearms",f"{title} at elbow {bend} degrees",side,
                    [{side:{"abd":39,"elbow":bend,"twist":v}} for v in (0,twist*.5,twist)],"approx")
        add("forearms","Distributed twist helper",side,
            [{side:{"abd":45,"elbow":85,"twist":t,"distributed":True}} for t in (-58,0,58)],"approx")
        add("forearms","Shoulder elbow and forearm combination",side,
            [{side:{"abd":a,"elbow":e,"twist":t}} for a,e,t in [(39,62,0),(66,91,-52),(88,110,39)]],"approx")

        for name,params in (("Wrist flexion",{"wrist":53}),("Wrist extension",{"wrist":-47}),
                            ("Radial deviation",{"dev":-17}),("Ulnar deviation",{"dev":26}),
                            ("Wrist with curled fingers",{"wrist":40,"curl":.8}),
                            ("Wrist with partly curled fingers",{"wrist":-37,"curl":.43}),
                            ("Wrist with extended fingers",{"wrist":-40,**OPEN}),
                            ("Wrist with forearm rotation",{"wrist":42,"dev":17,"twist":-47})):
            add("wrists",name,side,[{side:compose({**H,**params})}],"approx" if "forearm" in name else "direct")
        add("wrists","Wrist circumduction",side,[{side:{**H,"wrist":w,"dev":d}}
            for w,d in [(42,0),(24,17),(0,23),(-30,15),(-42,0),(-26,-12),(0,-16),(22,-11),(42,0)]])

        cat="left_fingers" if side=="L" else "right_fingers"
        for digit in DIGITS:
            joint_names=("CMC","MCP","IP") if digit=="thumb" else ("MCP","PIP","DIP")
            maxima=(39,46,55) if digit=="thumb" else (74,84,56)
            for i,(joint,mx) in enumerate(zip(joint_names,maxima),1):
                for motion,angles in (("flexion",(mx*.45,mx)),("extension",(mx*.60,-8 if i==1 else 0))):
                    add(cat,f"{digit.title()} {joint} {motion}",side,
                        [{side:{**H,digit+str(i):v}} for v in angles])
            full={"thumb1":35,"thumb2":37,"thumb3":39} if digit=="thumb" else {
                digit+"1":62,digit+"2":76,digit+"3":46}
            add(cat,f"{digit.title()} curl and straighten",side,[{side:compose(H,full)},{side:{**H,**OPEN}}])
            key="thumb_spread" if digit=="thumb" else digit+"_spread"
            add(cat,f"{digit.title()} spread and close",side,
                [{side:{**H,key:v}} for v in (15,0,-12,0)],"approx" if digit=="thumb" else "direct")
        add(cat,"Sequential curling",side,[{side:compose(H,shape((55,66,37),DIGITS[i+1:]))}
                                          for i in range(1,5)],"approx")
        add(cat,"Simultaneous curling",side,[{side:{**H,"curl":v}} for v in (.35,.66,1)],"approx")
        add(cat,"Tendon-coupled ring and little curl",side,
            [{side:{**H,"ring1":58,"ring2":69,"ring3":43,"little1":v*.5,"little2":v,"little3":v*.4,
                    "middle2":v*.18}} for v in (14,32,51)],"approx")
        add(cat,"Thumb opposition and reposition",side,[{side:{**H,"opp":v}} for v in (.45,1,0)],"approx")
        add(cat,"Thumb circumduction",side,[{side:{**H,"thumb1":f,"thumb_spread":s,"thumb_roll":r}} for f,s,r
            in [(8,16,0),(30,16,10),(36,-10,17),(15,-15,5),(-7,0,0)]],"approx")
        add(cat,"Independent metacarpal cupping",side,[{side:{**H,"cup":25}}],"unsupported")
        add(cat,"Palm cup via MCPs",side,[{side:{**H,"cup":c,"curl":.18,"opp":.27}} for c in (12,23,30)],"approx")
        for digit,tpr in zip(DIGITS[1:],(.85,.9,1,1)):
            posture={"opp":tpr,"thumb_spread":10,"thumb_roll":10,digit+"1":37,digit+"2":53,digit+"3":24}
            add(cat,f"Thumb contact with {digit}",side,[{side:compose(H,posture)}],"contact",f"{side}:thumb:{digit}")
        add(cat,"Independent wrist and partial finger curl",side,
            [{side:{**H,"wrist":w,"index1":20,"middle2":32,"little3":36}} for w in (30,-28)])

        fist=shape((65,77,46),thumb={"opp":.62,"thumb2":14})
        hook=shape((8,79,51),thumb={"thumb2":17})
        straight=shape((68,43,8),thumb={"opp":.43})
        table=shape((69,0,0))
        tip={"opp":1.,"thumb_spread":11,"thumb_roll":9,"index1":37,"index2":53,"index3":24}
        gestures=(
            ("Relaxed hand",RELAX,"direct",None),("Open palm",OPEN,"direct",None),
            ("Full fist",fist,"approx",None),("Hook fist",hook,"direct",None),
            ("Straight fist",straight,"direct",None),("Tabletop",table,"direct",None),
            ("Thumbs up",{**fist,"opp":0,"thumb1":-8,"thumb2":0,"thumb3":0},"direct",None),
            ("Thumbs down",{**fist,"opp":0,"thumb1":-8,"thumb2":0,"thumb3":0,"roll":-51,"twist":-60},"approx",None),
            ("Victory",shape((65,69,39),("index","middle"),{"opp":.45})|{"index_spread":12,"middle_spread":-11},"direct",None),
            ("OK sign",tip|{"middle1":10,"ring1":13,"little1":18},"contact",f"{side}:thumb:index"),
            ("Finger heart",shape((61,74,38),("index",))|tip|{"index_spread":10,"index2":25,"thumb_roll":18},"contact",f"{side}:thumb:index"),
            ("Crossed fingers",shape((62,75,45),("index","middle"),{"opp":.3})|
             {"index_spread":-15,"index1":10,"middle_spread":17,"middle1":4},"approx",None),
            ("Stop gesture",{**OPEN,"wrist":-32,"flex":57,"elbow":40},"direct",None),
            ("Precision pinch",tip,"contact",f"{side}:thumb:index"),
            ("Tripod grip",tip|{"middle1":33,"middle2":43,"middle3":25,"ring1":38,"little1":48},"contact",f"{side}:thumb:middle"),
            ("Power grip",shape((59,61,35),thumb={"opp":.64}),"approx",None),
            ("Spherical grip",shape((26,39,27),thumb={"opp":.46})|
             {"index_spread":-14,"little_spread":14,"cup":20},"approx",None),
            ("Cylindrical grip",shape((53,63,35),thumb={"opp":.61}),"approx",None),
        )
        for name,digits,profile,contact in gestures:
            add("gestures",name,side,[{side:compose(H,digits)}],profile,contact)
        for digit in DIGITS:
            pose=shape((63,66,38),(digit,),{"opp":.42} if digit!="thumb" else {"opp":0.})
            add("gestures",f"Point with {digit}",side,[{side:compose(H,pose)}],"approx" if digit=="thumb" else "direct")
        for i in range(6):
            pose=shape((63,66,43),DIGITS[1:1+i],{"opp":0 if i==5 else .55})
            add("gestures",f"Count {i}",side,[{side:compose(H,pose)}],"direct")
        for name,digit,shape_seq in (
            ("Beckoning","index",[(15,0),(61,46),(12,5),(61,46)]),
            ("Snapping","middle",[(35,45),(55,61),(8,7)]),
            ("Tapping","index",[(10,10),(38,34),(10,10),(38,34)]),
        ):
            add("gestures",name,side,[{side:{**H,"opp":.68 if name=="Snapping" else .2,digit+"1":x,digit+"2":y}}
                                      for x,y in shape_seq],"approx")
        add("gestures","Keyboard typing",side,[{side:{**H,**RELAX,"wrist":-17,d+"1":39,d+"2":25}}
                                               for d in DIGITS[1:]+("index",)],"approx")

    add("bilateral","Chest-level clap","B",[],"authored",reference=(199,254))
    add("bilateral","Prayer","B",[],"authored",reference=(253,267))
    add("bilateral","Absolute Cinema","B",[],"authored",reference=(265,301))
    add("bilateral","Alternating waves","B",[],"authored",reference=(55,191))
    wave={"abd":83,"elbow":94,"horiz":11,"wrist":-9,**OPEN}
    add("bilateral","Simultaneous waves","B",[{s:{**wave,"dev":d} for s in SIDES} for d in (0,22,-15,22,0)])
    bilateral=(
        ("Hands on hips",{"abd":31,"flex":-9,"elbow":83,"horiz":5,"roll":48,"wrist":-19},
                        {"abd":31,"flex":-9,"elbow":83,"horiz":5,"roll":48,"wrist":-19},None),
        ("Crossed arms",{"abd":45,"flex":45,"elbow":103,"horiz":45},{"abd":41,"flex":34,"elbow":98,"horiz":45},"B:palms"),
        ("Hands behind back",{"abd":18,"flex":-30,"elbow":65,"horiz":-21},{"abd":20,"flex":-28,"elbow":74,"horiz":-21},None),
        ("Hands on head",{"abd":87,"flex":86,"elbow":122,"horiz":24},{"abd":87,"flex":86,"elbow":122,"horiz":24},None),
        ("Facepalm",{"abd":37,"flex":82,"elbow":112,"horiz":37,"wrist":29},{"abd":20,"elbow":25},None),
        ("Two-hand heart",{"abd":41,"flex":52,"horiz":56,"elbow":96,"opp":.67,"index2":46},
                          {"abd":41,"flex":52,"horiz":56,"elbow":96,"opp":.67,"index2":46},"B:index"),
        ("Interlocked fingers",{"abd":43,"flex":48,"horiz":59,"elbow":100,"curl":.52},
                               {"abd":43,"flex":48,"horiz":59,"elbow":98,"curl":.52},"B:palms"),
        ("Clasped hands",{"abd":34,"flex":43,"horiz":54,"elbow":95,"curl":.65},
                         {"abd":36,"flex":38,"horiz":54,"elbow":98,"curl":.49},"B:palms"),
        ("Holding",{"abd":29,"flex":47,"elbow":82,"twist":-50,"curl":.3},
                   {"abd":29,"flex":47,"elbow":82,"twist":-50,"curl":.3},None),
        ("Independent asymmetric joints",{"abd":68,"flex":35,"elbow":99,"index1":61,"wrist":29},
                                         {"abd":36,"flex":-20,"elbow":32,"ring2":60,"dev":-12},None),
    )
    for name,left,right,contact in bilateral:
        add("bilateral",name,"B",[{"L":left,"R":right}],"contact" if contact else "approx",contact)
    for name,steps in (
        ("Pushing",[(36,82,70),(26,89,21)]),("Pulling",[(27,78,30),(35,34,101)]),
        ("Lifting",[(26,25,45),(32,60,74),(34,86,69)]),
        ("Conversational gestures",[(37,25,70),(61,23,91),(43,34,58)]),
        ("Explanatory gestures",[(63,33,88),(78,12,63),(45,37,74)]),
    ):
        add("bilateral",name,"B",[{s:{"abd":a-(5 if s=="R" else 0),"flex":p,"elbow":e,
                                    "wrist":-20 if name=="Pushing" else 6,"curl":.24} for s in SIDES}
                                   for a,p,e in steps],"approx")

    rng=Random(8072026)
    for i in range(20):
        samples={}
        for s in SIDES:
            abd=rng.uniform(20,98)
            flex=rng.uniform(-16,80 if abd<50 else 48)
            values={"abd":round(abd,2),"flex":round(flex,2),"elbow":round(rng.uniform(24,111),2),
                    "twist":round(rng.uniform(-42,42),2),"wrist":round(rng.uniform(-31,34),2),
                    "dev":round(rng.uniform(-12,17),2),"curl":round(rng.uniform(.1,.85),2),"opp":round(rng.uniform(0,.5),2)}
            samples[s]=values
        add("stress",f"Deterministic mixed sample {i+1:02d}","B",[samples],"approx")
    return entries

