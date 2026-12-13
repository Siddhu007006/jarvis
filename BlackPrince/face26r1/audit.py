"""Read the prior owner trace and check the shared motor's physical ranges."""
from math import degrees
from pathlib import Path

import numpy as np

from BlackPrince.head24.profile import HEAD,NECK,CervicalMove,decode,engine as neck_engine
from BlackPrince.shoulder21.profile import ShoulderGoal,ShoulderMove,engine as shoulder_engine,key
from BlackPrince.ues.anatomy import inverse,load_anatomy,multiply
from BlackPrince.ues.publication import atomic_json,read,sha
from BlackPrince.ues1.kinematics import AXIS_BOUND_RAD,rotation_vector
from BlackPrince.ues1.motion import MAX_DT_S

ROOT=Path(__file__).resolve().parents[1]
PREVIOUS=ROOT/"staging/UES-2.6"
OUT=ROOT/"staging/UES-2.6-R1/verification"


def settle(motor,move):
    assert motor.submit("audit",move).status=="accepted"
    for _ in range(220):
        if not motor.active:
            break
        motor.tick(.035)
    assert motor.feedback.status=="reached"


def main():
    files=tuple((PREVIOUS/"owner").glob("ues26-*.json"))
    assert len(files)==1
    owner=read(files[0])
    assert owner["publication_sha256"]==sha(PREVIOUS/"publication.json")
    rows=[]
    for row in owner["observations"]:
        saved=row["trace"]
        assert saved is not None and saved["case"]==row["case"]
        data=[]
        for stage in saved["segments"]:
            assert stage["motor"]["status"]=="reached"
            requested={s:stage["face"][s] for s in ("left","right")}
            output=stage["activation"]["requested"]
            error=max(abs(goal[k]-output[s][k]) for s,goal in requested.items() for k in goal)
            assert error<1e-7
            data.append({"command_id":stage["motor"]["command_id"],"requested":requested,
                         "motor_achieved":output,"resolved":stage["activation"]["effective"],
                         "max_intensity_error":error,"local_peak_mm":stage["local_peak_mm"]})
        assert saved["revision"]==saved["segments"][-1]["motor"]["pose_revision"]
        rows.append({"case":row["case"],"verdict":row["verdict"],"revision":saved["revision"],
                     "corrective_enabled":row["corrective_enabled"],"segments":data})

    body=load_anatomy()
    motor=neck_engine(body)
    model=motor.kinematics.anatomy
    angles={}
    for label,segment,goal in (("guided_pitch",HEAD,(21.16,0.,0.)),("guided_yaw",HEAD,(0.,32.2,0.)),
                               ("guided_tilt",HEAD,(0.,0.,11.96)),("guided_neck",NECK,(17.,6.,-4.)),
                               ("chart_yaw_boundary",HEAD,(0.,35.,0.))):
        motor.reset("audit")
        move=CervicalMove(**{segment.split(".")[1]+"_deg":goal})
        settle(motor,move.compile())
        state=motor.state
        q=state.joints[segment].orientation_xyzw
        native=multiply(inverse(model.bind[segment].orientation_xyzw),state.pose.transforms[segment].orientation_xyzw)
        native_head=multiply(inverse(model.bind[HEAD].orientation_xyzw),state.pose.transforms[HEAD].orientation_xyzw)
        angles[label]={"request_deg":goal,"decoded_deg":decode(segment,q),
                       "carrier_excursion_deg":degrees(np.linalg.norm(rotation_vector(q))),
                       "physical_excursion_deg":degrees(np.linalg.norm(rotation_vector(native))),
                       "skull_rig_excursion_deg":degrees(np.linalg.norm(rotation_vector(native_head)))}
    shoulder=shoulder_engine(body)
    chart=shoulder.kinematics.anatomy
    lifts={}
    for side,sgn in (("left",1.),("right",-1.)):
        move=ShoulderMove(**{side:ShoulderGoal(90.,90.,0.,6.*sgn,7.*sgn,5.*sgn)})
        shoulder.reset("audit")
        settle(shoulder,move.compile(shoulder))
        k=key(side,"upper_arm")
        left=chart.feedback(shoulder.state)["sides"][side]
        position=np.asarray(shoulder.state.pose.transforms[k].position_m)
        lifts[side]={"upper_arm_pivot_travel_mm":float(1000.*np.linalg.norm(position-chart.bind[k].position_m)),
                     "decoded_feedback":left}
    atomic_json(OUT/"audit.json",{"owner_path":str(files[0].relative_to(ROOT)),
                 "owner_sha256":sha(files[0]),"publication_sha256":owner["publication_sha256"],
                 "owner_saved":rows,"owner_reported_all_six_moved":True,
                 "carrier_axis_bound_deg":degrees(AXIS_BOUND_RAD),"max_clock_step_s":MAX_DT_S,
                 "cervical":angles,"shoulder_girdle":lifts})


if __name__=="__main__":
    main()
