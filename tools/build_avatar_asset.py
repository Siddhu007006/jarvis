"""Build the original CC0 Jarvis development avatar as a self-contained VRM 1.0."""

import json
import math
from pathlib import Path
import struct

import numpy as np


def ellipsoid(radii, *, rings=14, steps=24, end=math.pi, jaw=False):
    points, normals, indices = [], [], []
    for ring in range(rings + 1):
        theta = end * ring / rings
        for step in range(steps):
            phi = 2 * math.pi * step / steps
            normal = (math.sin(theta) * math.cos(phi), math.cos(theta), math.sin(theta) * math.sin(phi))
            taper = 1 + min(normal[1], 0) * .24 if jaw else 1
            points.append((radii[0] * normal[0] * taper, radii[1] * normal[1], radii[2] * normal[2]))
            vector = np.asarray(normal) / radii
            normals.append(vector / np.linalg.norm(vector))
    for ring in range(rings):
        for step in range(steps):
            a = ring * steps + step
            b = ring * steps + (step + 1) % steps
            indices.extend((a, b, a + steps, b, b + steps, a + steps))
    return np.asarray(points), normals, indices


def build_avatar(destination):
    nodes, meshes, accessors, views, materials = [], [], [], [], []
    buffers = bytearray()
    material_indices = {}

    def accessor(data, kind, component):
        dtype = {5126: "<f4", 5123: "<u2"}[component]
        array = np.array(data, dtype=dtype)
        while len(buffers) % 4:
            buffers.append(0)
        payload = array.tobytes()
        views.append({"buffer": 0, "byteOffset": len(buffers), "byteLength": len(payload),
                      "target": 34963 if component == 5123 else 34962})
        buffers.extend(payload)
        index = len(accessors)
        item = {"bufferView": len(views) - 1, "componentType": component, "count": len(array), "type": kind}
        if kind == "VEC3" and component == 5126:
            item.update(min=array.min(axis=0).tolist(), max=array.max(axis=0).tolist())
        accessors.append(item)
        return index

    def node(name, parent=None, position=(0, 0, 0), **properties):
        index = len(nodes)
        nodes.append({"name": name, "translation": position, **properties})
        if parent is not None:
            nodes[parent].setdefault("children", []).append(index)
        return index

    def material(color):
        if color not in material_indices:
            material_indices[color] = len(materials)
            components = tuple(int(color[i:i+2], 16) / 255 for i in (0, 2, 4))
            linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in components]
            materials.append({"pbrMetallicRoughness": {
                "baseColorFactor": [*linear, 1], "metallicFactor": 0, "roughnessFactor": .86,
            }, "doubleSided": True, "alphaMode": "OPAQUE"})
        return material_indices[color]

    def ball(name, parent, pos, size, color, *, jaw=False, rot=0, end=math.pi, morph=None, detail=12):
        points, normals, indices = ellipsoid(size, rings=detail, steps=detail + 6, end=end, jaw=jaw)
        attrs = {"POSITION": accessor(points, "VEC3", 5126), "NORMAL": accessor(normals, "VEC3", 5126)}
        part = {"attributes": attrs, "indices": accessor(indices, "SCALAR", 5123), "material": material(color)}
        mesh = {"primitives": [part]}
        if morph:
            targets = []
            for deformation in morph:
                targets.append({"POSITION": accessor(deformation(points) - points, "VEC3", 5126)})
            part["targets"] = targets
            mesh["weights"] = [0] * len(targets)
        index = len(meshes)
        meshes.append(mesh)
        rotation = (0, 0, math.sin(rot / 2), math.cos(rot / 2))
        return node(name, parent, pos, mesh=index, rotation=rotation)

    skin, hair, hair_deep = "f3c9b5", "4e344e", "39273d"
    dress, jacket, trim = "3a4058", "a799cf", "ede2f2"
    root = node("DevelopmentAvatar")
    hips = node("Hips", root, (0, .84, 0))
    spine = node("Spine", hips, (0, .15, 0))
    chest = node("Chest", spine, (0, .15, 0))
    neck = node("Neck", chest, (0, .14, 0))
    head = node("Head", neck, (0, .27, 0))
    bones = {"hips": hips, "spine": spine, "chest": chest, "neck": neck, "head": head}
    ball("Skirt", hips, (0, -.085, 0), (.216, .213, .117), dress)
    ball("SkirtHem", hips, (0, -.198, .002), (.207, .059, .117), "4a506b")
    ball("Cardigan", spine, (0, .049, 0), (.187, .239, .119), jacket)
    ball("Shirt", chest, (0, -.048, .088), (.078, .151, .046), trim)
    ball("LeftCollar", chest, (-.060, .061, .107), (.082, .029, .021), trim, rot=-.38)
    ball("RightCollar", chest, (.060, .061, .107), (.082, .029, .021), trim, rot=.38)
    ball("ScarfKnot", chest, (0, .015, .139), (.047, .041, .029), "688f93")
    ball("ScarfTail", chest, (.023, -.032, .134), (.044, .065, .023), "789fa0", rot=-.35)
    ball("NeckSkin", neck, (0, .04, 0), (.062, .091, .061), skin)
    ball("Face", head, (0, 0, 0), (.235, .253, .204), skin, jaw=True, detail=24)
    ball("HairBack", head, (0, -.016, -.089), (.245, .266, .164), hair_deep, detail=18)
    ball("HairCrown", head, (0, .052, -.020), (.25, .221, .219), hair, end=1.37, detail=19)
    ball("FringePart", head, (-.090, .161, .145), (.151, .062, .105), hair, rot=.45)
    ball("FringeSweep", head, (.073, .153, .149), (.158, .057, .097), hair, rot=-.36)
    ball("FringeTip", head, (.154, .107, .135), (.074, .091, .067), hair, rot=.35)

    eyes, hair_joints = [], []
    for side, sign in (("left", 1), ("right", -1)):
        tag = side.title()
        ball(f"{tag}Ear", head, (sign * .216, -.025, .023), (.043, .065, .036), skin)
        ball(f"{tag}Earring", head, (sign * .237, -.076, .043), (.013, .023, .011), "e5b979")
        joint = node(f"{tag}HairSpring", head, (sign * .19, .063, -.035))
        tip = node(f"{tag}HairTip", joint, (0, -.235, 0))
        hair_joints.append((joint, tip))
        ball(f"{tag}SideLock", joint, (sign * .031, -.100, -.011), (.065, .191, .089), hair, rot=sign*.14)
        ball(f"{tag}SideCurl", tip, (0, .027, .012), (.058, .072, .069), "5b3e57", rot=sign*.22)
        eye = node(f"{tag}Eye", head, (sign * .086, .009, .171))
        bones[side + "Eye"] = eye
        def blink(points):
            return points * (1, .06, 1)
        eyes.extend([
            ball(f"{tag}Lashes", eye, (0, .004, .002), (.071, .050, .032), "342833", morph=[blink]),
            ball(f"{tag}EyeWhite", eye, (0, 0, .012), (.064, .043, .031), "fff4ed", morph=[blink]),
            ball(f"{tag}Iris", eye, (0, .001, .039), (.036, .038, .021), "559e9c", morph=[blink]),
            ball(f"{tag}Pupil", eye, (0, .001, .057), (.018, .026, .010), "273b48", morph=[blink]),
            ball(f"{tag}EyeGlint", eye, (-.011, .017, .064), (.009, .011, .006), "fff6eb", morph=[blink]),
        ])
        ball(f"{tag}Brow", head, (sign * .089, .084, .178), (.065, .012, .024), "63424d", rot=sign * -.15)
        ball(f"{tag}Cheek", head, (sign * .117, -.066, .157), (.054, .022, .023), "e9a4a5")
        upper_arm = node(tag + "UpperArm", chest, (sign * .158, .025, 0))
        lower_arm = node(tag + "LowerArm", upper_arm, (sign * .171, 0, 0))
        hand = node(tag + "Hand", lower_arm, (sign * .156, 0, 0))
        bones.update({side+"UpperArm": upper_arm, side+"LowerArm": lower_arm, side+"Hand": hand})
        ball(tag + "UpperSleeve", upper_arm, (sign * .077, 0, 0), (.111, .067, .067), jacket)
        ball(tag + "LowerSleeve", lower_arm, (sign * .066, 0, 0), (.102, .051, .049), jacket)
        ball(tag + "Cuff", lower_arm, (sign * .131, 0, 0), (.042, .048, .047), trim)
        ball(tag + "Palm", hand, (sign * .032, 0, .003), (.052, .033, .026), skin)
        upper_leg = node(tag + "UpperLeg", hips, (sign * .094, -.104, 0))
        lower_leg = node(tag + "LowerLeg", upper_leg, (0, -.308, 0))
        foot = node(tag + "Foot", lower_leg, (0, -.322, 0))
        bones.update({side+"UpperLeg": upper_leg, side+"LowerLeg": lower_leg, side+"Foot": foot})
        ball(tag + "UpperLegMesh", upper_leg, (0, -.145, 0), (.067, .187, .066), skin)
        ball(tag + "Stocking", lower_leg, (0, -.145, -.002), (.052, .193, .054), trim)
        ball(tag + "Shoe", foot, (0, -.050, .042), (.065, .065, .108), dress)
        ball(tag + "Sole", foot, (0, -.087, .055), (.065, .028, .108), "323043")
    ball("Nose", head, (0, -.046, .191), (.026, .032, .037), skin)
    ball("HairClip", head, (-.160, .112, .181), (.070, .012, .020), "e5b979", rot=.32)

    def smile(points):
        shape = points.copy()
        shape[:, 1] += .016 * (abs(points[:, 0]) / .046) ** 2
        return shape
    mouth = ball("Mouth", head, (0, -.112, .174), (.046, .011, .021), "9c5365",
                 morph=[lambda p: p * (.83, 3.3, 1), smile])
    expressions = {
        "blink": {"morphTargetBinds": [{"node": i, "index": 0, "weight": 1} for i in eyes]},
        "aa": {"morphTargetBinds": [{"node": mouth, "index": 0, "weight": 1}]},
        "happy": {"morphTargetBinds": [{"node": mouth, "index": 1, "weight": 1}]},
    }
    for expression, mould in (("relaxed", .35), ("surprised", .72)):
        expressions[expression] = {"morphTargetBinds": [{"node": mouth, "index": int(expression == "relaxed"), "weight": mould}]}
    springs = [{
        "name": "Side lock",
        "joints": [{"node": id, "stiffness": .85, "dragForce": .43, "gravityPower": .1,
                    "gravityDir": [0, -1, 0], "hitRadius": .01} for id in chain],
    } for chain in hair_joints]
    gltf = {
        "asset": {"version": "2.0", "generator": "Jarvis original development avatar builder"},
        "scene": 0, "scenes": [{"nodes": [root]}], "nodes": nodes,
        "meshes": meshes, "materials": materials, "accessors": accessors, "bufferViews": views,
        "buffers": [{"byteLength": len(buffers)}],
        "extensionsUsed": ["VRMC_vrm", "VRMC_springBone"],
        "extensions": {
            "VRMC_vrm": {
                "specVersion": "1.0",
                "meta": {"name": "Jarvis development avatar", "version": "1.0",
                         "authors": ["Jarvis MK37 contributors"], "avatarPermission": "everyone",
                         "commercialUsage": "corporation", "allowRedistribution": True,
                         "modification": "allowModificationRedistribution",
                         "licenseUrl": "https://vrm.dev/licenses/1.0/",
                         "otherLicenseUrl": "https://creativecommons.org/publicdomain/zero/1.0/"},
                "humanoid": {"humanBones": {label: {"node": idx} for label, idx in bones.items()}},
                "lookAt": {"type": "bone", "offsetFromHeadBone": [0, .01, .17]},
                "expressions": {"preset": expressions},
            },
            "VRMC_springBone": {"specVersion": "1.0", "springs": springs},
        },
    }
    body = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    body += b" " * (-len(body) % 4)
    buffers.extend(b"\0" * (-len(buffers) % 4))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(
        struct.pack("<4sII", b"glTF", 2, 28 + len(body) + len(buffers))
        + struct.pack("<I4s", len(body), b"JSON") + body
        + struct.pack("<I4s", len(buffers), b"BIN\0") + buffers
    )


if __name__ == "__main__":
    build_avatar(Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "development.vrm")
