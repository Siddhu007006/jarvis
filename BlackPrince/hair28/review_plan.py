"""Generated motor targets for compact hair review guides."""
from dataclasses import dataclass

from BlackPrince.eye25.profile import EyeGoal, OcularMove
from BlackPrince.face26.profile import FaceMove, FaceSide
from BlackPrince.head24.profile import CervicalMove
from BlackPrince.oral27.profile import OralGoal, OralMove
from BlackPrince.oral27.review_plan import compiled
from BlackPrince.hair28.dynamics import Settings


CASES=(
    ("slow","Slow head turn","Watch bangs and long locks lag behind the head"),
    ("rapid","Quick turn and stop","Watch the longest sections continue after the head stops"),
    ("tilt","Head tilt and return","Compare the left and right locks during tilt"),
    ("reversal","Repeated direction changes","Watch for jumps and uncontrolled oscillation"),
    ("body","Head and upper body together","Watch shoulders and upper chest beside the longer sections"),
    ("air","Airflow and external force","Compare airflow directions on a stationary body"),
    ("contact","Hair near the face and shoulder","Use the proxy overlay and compare at the same body pose"),
    ("settle","Settling and neutral restoration","Inspect the return to the original hairstyle"),
)


@dataclass(frozen=True)
class Step:
    neck:tuple
    head:tuple
    chest:tuple=(0.,0.,0.)
    hold:float=.65
    pace:float=1.
    airflow:float|None=None
    direction:float|None=None
    force:float|None=None
    combined:bool=False

    def move(self,anatomy,speed):
        speed=max(.15,min(.50,speed*self.pace))
        target=CervicalMove(self.neck,self.head,self.chest,speed)
        if not self.combined:
            return target.compile()
        eyes=OcularMove(EyeGoal(3.,2.,.14),EyeGoal(3.,2.,.10))
        face=FaceMove(FaceSide(inner_raise=.60,cheek_raise=.38),FaceSide(outer_raise=.36))
        mouth=OralGoal(opening=.26,left_corner=.54)
        return compiled((OralMove(mouth,speed),face,eyes,target),anatomy)

    def settings(self,base):
        from dataclasses import replace
        values=dict(airflow=self.airflow,direction=self.direction,force=self.force)
        return replace(base,**{k:v for k,v in values.items() if v is not None})


ZERO=(0.,0.,0.)
GUIDES={
    "slow":(Step((0.,7.,0.),(0.,25.,0.),hold=1.,pace=.40),),
    "rapid":(Step((1.,-9.,0.),(3.,-29.,0.),hold=1.55,pace=1.75),),
    "tilt":(Step((5.,0.,12.),(4.,0.,9.),hold=.85),Step(ZERO,ZERO,hold=1.35)),
    "reversal":(Step((0.,7.,-3.),(3.,22.,0.),hold=.12,pace=1.65),
                Step((0.,-7.,3.),(-3.,-22.,0.),hold=.12,pace=1.65),
                Step((0.,6.,0.),(0.,18.,0.),hold=1.1,pace=1.65)),
    "body":(Step((5.,-7.,4.),(8.,17.,-4.),(4.,-4.,2.),hold=1.05,combined=True),),
    "air":(Step(ZERO,ZERO,hold=1.05,airflow=.85,direction=13.),
           Step(ZERO,ZERO,hold=1.25,airflow=.72,direction=166.,force=.38)),
    "contact":(Step((-10.,7.,-7.),(-14.,12.,-5.),(4.,3.,0.),hold=1.05,
                    airflow=.91,direction=93.,force=.50),),
    "settle":(Step((4.,7.,-4.),(8.,17.,-6.),hold=.38,pace=1.55,airflow=.55,direction=8.),
              Step(ZERO,ZERO,hold=3.,airflow=0.,force=0.)),
}
