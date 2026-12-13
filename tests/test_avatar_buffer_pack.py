import json
from pathlib import Path
import struct
import unittest

from core.avatar_asset import FULL_LIVE_AVATAR, LIVE_AVATAR, validate_avatar_payload
from tools.build_black_prince_avatar import compact_live_morphs
from tools.pack_avatar_vrm import _parse, _view_bytes, pack_avatar

ASSET = Path(__file__).with_name("fixtures") / "development.vrm"


def encode(metadata, binary):
    meta=json.dumps(metadata).encode()
    meta+=b" "*((-len(meta))%4)
    binary=bytes(binary)+bytes((-len(binary))%4)
    size=28+len(meta)+len(binary)
    return (struct.pack("<4sIII4s",b"glTF",2,size,len(meta),b"JSON")+meta
            +struct.pack("<I4s",len(binary),b"BIN\0")+binary)


class AvatarPackTests(unittest.TestCase):
    def test_desktop_morph_compaction_preserves_every_bound_channel(self):
        full = FULL_LIVE_AVATAR.read_bytes()
        compact = LIVE_AVATAR.read_bytes()
        self.assertEqual(pack_avatar(compact_live_morphs(full))[0], compact)

        def signature(payload):
            document, buffer = _parse(payload)
            result = {}
            for index, image in enumerate(document["images"]):
                result["image", index] = bytes(_view_bytes(document["bufferViews"][image["bufferView"]], buffer))
            for index, skin in enumerate(document["skins"]):
                access = document["accessors"][skin["inverseBindMatrices"]]
                result["skin", index] = bytes(_view_bytes(document["bufferViews"][access["bufferView"]], buffer))
            for node in document["nodes"]:
                if "mesh" not in node:
                    continue
                mesh = document["meshes"][node["mesh"]]
                labels = mesh.get("extras", {}).get("targetNames", ())
                for i, part in enumerate(mesh["primitives"]):
                    geometry = dict(part["attributes"], indices=part["indices"])
                    for name, index in geometry.items():
                        access = document["accessors"][index]
                        result[node["name"], i, "", name] = bytes(_view_bytes(
                            document["bufferViews"][access["bufferView"]], buffer))
                    for label, channels in zip(labels, part.get("targets", ())):
                        for name, index in channels.items():
                            access = document["accessors"][index]
                            result[node["name"], i, label, name] = bytes(_view_bytes(
                                document["bufferViews"][access["bufferView"]], buffer))
            bindings = validate_avatar_payload(payload).expressions
            named = {label: [(node, document["meshes"][next(n["mesh"] for n in document["nodes"]
                                                          if n["name"] == node)]["extras"]["targetNames"][index],
                              weight) for node, index, weight in binds]
                     for label, binds in bindings.items()}
            return result, named, document["materials"]

        original, original_binds, original_materials = signature(full)
        acting, acting_binds, acting_materials = signature(compact)
        self.assertEqual(acting_binds, original_binds)
        self.assertEqual(acting_materials, original_materials)
        self.assertTrue(all(original[key] == value for key, value in acting.items()))
        self.assertLess(len(compact), len(full))

    def test_duplicate_view_ranges_are_verified_and_metadata_survives(self):
        doc, buf=_parse(ASSET.read_bytes())
        duplicate=dict(doc["bufferViews"][0],byteOffset=len(buf))
        original=encode(doc,buf)  # keep the fixture's original byte ranges for the comparison
        source=bytearray(buf)
        source.extend(_view_bytes(doc["bufferViews"][0],buf))
        doc["bufferViews"].append(duplicate)
        doc["buffers"][0]["byteLength"]=len(source)
        noisy=encode(doc,source)
        packed,evidence=pack_avatar(noisy)
        self.assertEqual(pack_avatar(noisy),(packed,evidence))
        got,dest=_parse(packed)
        self.assertEqual(evidence["verified_views"],len(doc["bufferViews"]))
        self.assertLess(evidence["unique_ranges"],evidence["verified_views"])
        for a,b in zip(doc["bufferViews"],got["bufferViews"],strict=True):
            self.assertEqual(_view_bytes(a,source),_view_bytes(b,dest))
        self.assertEqual(validate_avatar_payload(packed).bones,validate_avatar_payload(original).bones)
        self.assertEqual(validate_avatar_payload(packed).expressions,validate_avatar_payload(original).expressions)
        del got["bufferViews"],doc["bufferViews"],got["buffers"],doc["buffers"]
        self.assertEqual(got,doc)

    def test_invalid_ranges_and_offset_extensions_fail_closed(self):
        doc,buf=_parse(ASSET.read_bytes())
        doc["bufferViews"][0]["byteOffset"]=len(buf)
        with self.assertRaisesRegex(ValueError,"binary buffer view"):
            pack_avatar(encode(doc,buf))
        doc,buf=_parse(ASSET.read_bytes())
        doc["extensionsUsed"].append("EXT_meshopt_compression")
        with self.assertRaisesRegex(ValueError,"offset extensions"):
            pack_avatar(encode(doc,buf))
