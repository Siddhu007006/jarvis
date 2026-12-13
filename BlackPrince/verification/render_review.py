"""Render scoped upper-limb review images from the verified Master."""
from pathlib import Path

import bpy
from mathutils import Vector


def main():
    if Path(bpy.data.filepath).name != "BlackPrince_Master.blend":
        raise RuntimeError("Open the consolidated character Master")
    folder = Path(__file__).resolve().parent / "master_review"
    folder.mkdir(exist_ok=True)
    scene = bpy.context.scene
    rig = bpy.data.objects["Armature"]
    camera = bpy.data.objects.new("Review camera", bpy.data.cameras.new("Review camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 1.17
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = 480
    scene.render.resolution_y = 450
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    look = scene.display.shading
    look.light = "STUDIO"
    look.color_type = "TEXTURE"
    look.show_cavity = True
    look.background_type = "WORLD"
    for frame in (37, 85, 157, 229, 265, 283):
        scene.frame_set(frame)
        camera.data.ortho_scale = 1.39 if frame == 37 else 1.17
        head = rig.pose.bones["head"].head
        focus = rig.matrix_world @ Vector((0, 0, head.z - .12))
        for view, direction in {
            "front": (0, -1, 0), "side": (1, 0, 0), "three_quarter": (.67, -1, .12),
        }.items():
            camera.location = focus + Vector(direction).normalized() * 3
            camera.rotation_euler = (focus-camera.location).to_track_quat("-Z", "Y").to_euler()
            scene.render.filepath = str(folder / f"{frame:03d}_{view}.png")
            bpy.ops.render.render(write_still=True)
    print("MASTER_REVIEW_RENDERED", 18, flush=True)


if __name__ == "__main__":
    main()
