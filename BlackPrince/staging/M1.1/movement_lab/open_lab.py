"""Register the BP8 add-on for this diagnostic Blender session only."""
import sys
from pathlib import Path

import bpy

sys.dont_write_bytecode=True
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here))
from black_prince_movement_lab import register, usable, _select_first

register()
if not usable(bpy.context.scene):
    raise RuntimeError("The loaded file is not a BP8 diagnostic blend")
_select_first(bpy.context.scene.bp8_state,bpy.context)


attempts=0


def open_sidebar():
    global attempts
    attempts+=1
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type=="VIEW_3D":
                area.spaces.active.show_region_ui=True
                sidebar=next((r for r in area.regions if r.type=="UI"),None)
                if sidebar:
                    try:
                        sidebar.active_panel_category="Black Prince"
                    except TypeError:
                        return .25 if attempts<8 else None
                area.tag_redraw()
    return None


if not bpy.app.background:
    bpy.app.timers.register(open_sidebar,first_interval=.5)

