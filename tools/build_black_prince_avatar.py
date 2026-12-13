"""Rebuild the pinned Black Prince desktop VRM from the protected Blender Master."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from core.avatar_asset import (
    BLACK_PRINCE_LIVE_FULL_SHA256, BLACK_PRINCE_LIVE_SHA256, BLACK_PRINCE_V1_SHA256,
    BREATH_EXPRESSION, DEFAULT_AVATAR, FULL_LIVE_AVATAR, LIVE_AVATAR,
)
from tools.pack_avatar_vrm import _MAX_INPUT, _parse, encode_glb, pack_avatar


MASTER = DEFAULT_AVATAR.parents[2] / "BlackPrince" / "BlackPrince_Master.blend"
MASTER_SHA256 = "bdb655639f4514927a978b94711f48c469ff0434c6cd743868a4ea064b5bda74"
BLENDER = Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe")
EXPORT = """
import bpy
import os
import sys
rig, = [obj for obj in bpy.context.scene.objects if obj.type == 'ARMATURE']
if os.environ['MK37_BLACK_PRINCE_LIVE'] == '1':
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.environ['MK37_REPOSITORY'])
    from BlackPrince.core_body.surface import CoreBreathingSurface
    CoreBreathingSurface(rig, tuple(bpy.data.objects[name] for name in ('body', 'cloth1')))
result = bpy.ops.export_scene.vrm(filepath=os.environ['MK37_BLACK_PRINCE_EXPORT'],
                                  armature_object_name=rig.name)
assert result == {'FINISHED'}, result
"""


def with_breath_expression(raw):
    document, binary = _parse(raw)
    morphs = []
    for name in ("body", "cloth1"):
        (node_index,) = (i for i, node in enumerate(document["nodes"]) if node.get("name") == name)
        mesh = document["meshes"][document["nodes"][node_index]["mesh"]]
        (shape,) = (i for i, label in enumerate(mesh["extras"]["targetNames"])
                    if label.startswith("UES Core breathing"))
        if any("POSITION" not in part["targets"][shape] for part in mesh["primitives"]):
            raise ValueError(f"The breathing target for {name} is missing geometry.")
        morphs.append({"node": node_index, "index": shape, "weight": 1.0})
    expressions = document["extensions"]["VRMC_vrm"]["expressions"]
    expressions.setdefault("custom", {})[BREATH_EXPRESSION] = {"morphTargetBinds": morphs}
    return encode_glb(document, bytes(binary) + bytes(-len(binary) % 4))


def _reindex(document, name, references):
    indices = sorted({entry[field] for entry, field in references})
    remap = {old: new for new, old in enumerate(indices)}
    document[name] = [document[name][index] for index in indices]
    for entry, field in references:
        entry[field] = remap[entry[field]]


def compact_live_morphs(payload):
    """Keep every runtime expression, and omit the Master-only indexed shapes."""
    document, binary = _parse(payload)
    nodes = document["nodes"]
    expressions = document["extensions"]["VRMC_vrm"]["expressions"]
    binds = [bind for group in ("preset", "custom") for expression in expressions.get(group, {}).values()
             for bind in expression.get("morphTargetBinds", ())]
    for mesh_index, mesh in enumerate(document["meshes"]):
        primitives = mesh["primitives"]
        if any(part.get("extensions") for part in primitives):
            raise ValueError("A compressed or extended mesh needs an explicit runtime compaction adapter.")
        if "targets" not in primitives[0]:
            continue
        if any(channel["target"].get("path") == "weights"
               and nodes[channel["target"]["node"]].get("mesh") == mesh_index
               for animation in document.get("animations", ()) for channel in animation["channels"]):
            raise ValueError("An animated morph needs explicit sampler remapping.")
        references = [bind for bind in binds if nodes[bind["node"]].get("mesh") == mesh_index]
        indices = sorted({bind["index"] for bind in references})
        remap = {old: new for new, old in enumerate(indices)}
        for bind in references:
            bind["index"] = remap[bind["index"]]
        for part in primitives:
            if indices:
                part["targets"] = [part["targets"][index] for index in indices]
            else:
                part.pop("targets", None)
        names = mesh.get("extras", {}).get("targetNames")
        if names is not None:
            mesh["extras"]["targetNames"] = [names[index] for index in indices]
        for owner in (mesh, *(node for node in nodes if node.get("mesh") == mesh_index)):
            if "weights" in owner:
                if indices:
                    owner["weights"] = [owner["weights"][index] for index in indices]
                else:
                    del owner["weights"]

    accessors = []
    for mesh in document["meshes"]:
        for part in mesh["primitives"]:
            if "indices" in part:
                accessors.append((part, "indices"))
            for channels in (part["attributes"], *part.get("targets", ())):
                accessors.extend((channels, name) for name in channels)
    accessors.extend((skin, "inverseBindMatrices") for skin in document.get("skins", ()) if "inverseBindMatrices" in skin)
    accessors.extend((sampler, name) for animation in document.get("animations", ()) for sampler in animation["samplers"]
                     for name in ("input", "output"))
    _reindex(document, "accessors", accessors)
    views = [(entry, "bufferView") for entry in (*document["accessors"], *document.get("images", ()))
             if "bufferView" in entry]
    for entry in document["accessors"]:
        if "sparse" in entry:
            views.extend((entry["sparse"][name], "bufferView") for name in ("indices", "values"))
    _reindex(document, "bufferViews", views)
    return encode_glb(document, bytes(binary) + bytes(-len(binary) % 4))


def build(blender, output, *, live=False, compact=False):
    if output.exists():
        raise ValueError(f"Choose a new output path. It already exists: {output}")
    with MASTER.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != MASTER_SHA256:
            raise ValueError("The Master differs from the pinned v1 source.")

    with TemporaryDirectory(prefix="mk37-vrm-export-") as scratch:
        export = Path(scratch) / "export.vrm"
        env = dict(os.environ, MK37_BLACK_PRINCE_EXPORT=str(export),
                   MK37_BLACK_PRINCE_LIVE=str(int(live)), MK37_REPOSITORY=str(MASTER.parents[1]))
        subprocess.run(
            [str(blender), "-b", str(MASTER), "--disable-autoexec", "-t", "3",
             "--python-exit-code", "19", "--python-expr", EXPORT],
            check=True, timeout=90, env=env,
        )
        with export.open("rb") as raw:
            # Bound the export before passing it to the existing packer's validator.
            source = raw.read(_MAX_INPUT + 1)
        if live:
            source = with_breath_expression(source)
        if compact:
            source = compact_live_morphs(source)
        payload, proof = pack_avatar(source)

    expected = (BLACK_PRINCE_LIVE_SHA256 if compact else
                BLACK_PRINCE_LIVE_FULL_SHA256 if live else BLACK_PRINCE_V1_SHA256)
    if proof["output_sha256"] != expected:
        raise ValueError("The export does not reproduce the pinned v1 runtime bytes.")
    with MASTER.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != MASTER_SHA256:
            raise ValueError("The Master changed during export.")
    with output.open("xb") as destination:
        destination.write(payload)
    return {"source_sha256": MASTER_SHA256, **proof}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, default=BLENDER)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--live", action="store_true", help="Include the UES breathing shape from the pinned source.")
    parser.add_argument("--full-live", action="store_true", help="Build the untrimmed live profiling reference.")
    args = parser.parse_args()
    live = args.live or args.full_live
    default = FULL_LIVE_AVATAR if args.full_live else LIVE_AVATAR if live else DEFAULT_AVATAR
    print(json.dumps(build(args.blender, args.output or default, live=live,
                           compact=live and not args.full_live), indent=2))


if __name__ == "__main__":
    main()
