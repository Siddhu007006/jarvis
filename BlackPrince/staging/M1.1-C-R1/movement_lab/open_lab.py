"""Register the Movement Lab in this Blender session only."""
import sys
from pathlib import Path

import bpy

sys.dont_write_bytecode = True
here = Path(__file__).resolve().parent
sys.path.insert(0,str(here))
from black_prince_movement_lab import register, usable, _select_first

register()
if not usable(bpy.context.scene):
    raise RuntimeError("The loaded asset is not the verified Movement Lab")
_select_first(bpy.context.scene.bp8_state,bpy.context)
attempts = 0


def open_sidebar():
    global attempts
    attempts += 1
    pending = False
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type!="VIEW_3D":
                continue
            if not area.spaces.active.show_region_ui:
                area.spaces.active.show_region_ui = True
                area.tag_redraw()
                pending = True
                continue
            region = next((r for r in area.regions if r.type=="UI"),None)
            if region is None or region.width<=1:
                pending = True
                continue
            if region.active_panel_category=="Black Prince":
                continue
            try:
                with bpy.context.temp_override(window=window,area=area,region=region):
                    region.active_panel_category = "Black Prince"
            except (AttributeError, TypeError):
                pending = True
            area.tag_redraw()
    return .25 if pending and attempts<32 else None


if not bpy.app.background:
    bpy.app.timers.register(open_sidebar,first_interval=.20)

