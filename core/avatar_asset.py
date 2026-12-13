"""Bounded inspection of local, owner-approved VRM 1.0 assets before Qt import."""

from dataclasses import dataclass, replace
from hashlib import sha256
from io import RawIOBase, SEEK_CUR, SEEK_END, SEEK_SET
from itertools import product
import json
from math import inf, isfinite
from mmap import ACCESS_READ, mmap
from pathlib import Path
import struct


MAX_ASSET_BYTES = 24 * 1024 * 1024
DEFAULT_AVATAR = Path(__file__).resolve().parents[1] / "resources" / "avatar" / "black-prince-v1.vrm"
BLACK_PRINCE_V1_SHA256 = "2579b94c7253c14894985e966b1a07c74ec75dc2e4a6fac6533074aedf6b1950"
FULL_LIVE_AVATAR = (DEFAULT_AVATAR.parents[2] / "BlackPrince" / "runtime" / "verification"
                    / "black-prince-live-v1.vrm")
BLACK_PRINCE_LIVE_FULL_SHA256 = "3f27acafe4f12fa920b2e7d8653077da6f570bb19a62c2be0b4eb43752bba0bc"
LIVE_AVATAR = DEFAULT_AVATAR.with_name("black-prince-live-v2.vrm")
BLACK_PRINCE_LIVE_SHA256 = "a8ca54d98602a51ee5dfe97c006ffeee5e45d60809032849e9e621560c67aa7f"
BREATH_EXPRESSION = "uesBreath"
_PLACEHOLDER_SHA256 = "033c021076af4065a16d25ed6c5d9e4840441fa4edb0c59fe6ee3b77143f8405"
_SUPPORTED_REQUIRED = {
    "VRMC_vrm", "VRMC_springBone", "KHR_materials_unlit",
    "KHR_texture_transform", "KHR_materials_emissive_strength",
}


@dataclass(frozen=True)
class AvatarAsset:
    payload: bytes
    name: str
    bones: dict
    expressions: dict
    springs: tuple
    look_at: str
    bounds: tuple
    node_parents: dict
    desktop_profile: str | None = None
    desktop_variant: str | None = None
    desktop_lit_surfaces: tuple[str, ...] = ()


def load_avatar_asset(path):
    with Path(path).open("rb") as source:
        payload = source.read(MAX_ASSET_BYTES + 1)
    return validate_avatar_payload(payload)


def load_desktop_avatar(path, *, stage=None):
    """Apply the desktop asset policy before handing bytes to Qt."""
    path = Path(path).resolve()
    if stage is None:
        with path.open("rb") as source:
            payload = source.read(MAX_ASSET_BYTES + 1)
        asset, materials = _inspect_avatar_payload(payload, retain=True)
        return _desktop_policy(path, asset, materials, sha256(payload).hexdigest())
    # Copy in bounded chunks and fingerprint the exact file supplied to Qt.
    # Metadata validation then maps that copy without a full private byte buffer.
    digest = sha256()
    size = 0
    with path.open("rb") as source, Path(stage).open("x+b") as target:
        while chunk := source.read(256 * 1024):
            size += len(chunk)
            if size > MAX_ASSET_BYTES:
                raise ValueError("The local avatar exceeds the 24 MiB asset limit or is incomplete.")
            digest.update(chunk)
            target.write(chunk)
        if size < 28:
            raise ValueError("The local avatar exceeds the 24 MiB asset limit or is incomplete.")
        target.flush()
        with mmap(target.fileno(), 0, access=ACCESS_READ) as payload:
            asset, materials = _inspect_avatar_payload(payload, retain=False)
            return _desktop_policy(path, asset, materials, digest.hexdigest())


def _desktop_policy(path, asset, materials, digest):
    if digest == _PLACEHOLDER_SHA256 or asset.name == "Jarvis development avatar":
        raise ValueError("That character is reserved for internal regression tests.")
    pinned = {DEFAULT_AVATAR.resolve(): BLACK_PRINCE_V1_SHA256, LIVE_AVATAR.resolve(): BLACK_PRINCE_LIVE_SHA256,
              FULL_LIVE_AVATAR.resolve(): BLACK_PRINCE_LIVE_FULL_SHA256}
    expected = pinned.get(path)
    if expected and digest != expected:
        raise ValueError("The installed Black Prince asset failed its integrity check.")
    if digest in (BLACK_PRINCE_LIVE_SHA256, BLACK_PRINCE_LIVE_FULL_SHA256):
        # This renderer reuses the imported base texture. Only the pinned
        # opaque materials with an identical authored shade map qualify.
        shades = []
        for material in materials:
            toon = material.get("extensions", {}).get("VRMC_materials_mtoon", {})
            base = material.get("pbrMetallicRoughness", {}).get("baseColorTexture")
            if (material.get("alphaMode", "OPAQUE") == "OPAQUE" and base
                    and base == toon.get("shadeMultiplyTexture")):
                shades.append(material["name"])
        variant = "compact" if digest == BLACK_PRINCE_LIVE_SHA256 else "full"
        return replace(asset, desktop_profile="black-prince-live", desktop_variant=variant,
                       desktop_lit_surfaces=tuple(shades))
    if digest == BLACK_PRINCE_V1_SHA256:
        return replace(asset, desktop_profile="black-prince-bind", desktop_variant="bind pose")
    return asset


def validate_avatar_payload(payload, *, retain=True):
    asset, _ = _inspect_avatar_payload(payload, retain=retain)
    return asset


def _inspect_avatar_payload(payload, *, retain):
    if not 28 <= len(payload) <= MAX_ASSET_BYTES:
        raise ValueError("The local avatar exceeds the 24 MiB asset limit or is incomplete.")
    if struct.unpack_from("<4sII", payload) != (b"glTF", 2, len(payload)):
        raise ValueError("Expected a binary glTF VRM file.")
    json_size, marker = struct.unpack_from("<I4s", payload, 12)
    if marker != b"JSON" or not 0 < json_size <= min(len(payload) - 28, 2 * 1024 * 1024):
        raise ValueError("The VRM metadata chunk is invalid.")
    meta_end = 20 + json_size
    document = json.loads(payload[20:meta_end])
    binary_size, marker = struct.unpack_from("<I4s", payload, meta_end)
    binary_start = meta_end + 8
    if marker != b"BIN\0" or len(payload) - binary_start != binary_size:
        raise ValueError("The VRM must have one complete embedded binary chunk.")
    if any("uri" in value for collection in ("buffers", "images") for value in document.get(collection, [])):
        raise ValueError("The avatar must embed all its geometry and images.")
    buffers = document.get("buffers", [])
    if len(buffers) != 1 or not 0 < buffers[0]["byteLength"] <= binary_size:
        raise ValueError("The avatar must contain one embedded buffer.")
    for view in document.get("bufferViews", []):
        offset, length = view.get("byteOffset", 0), view["byteLength"]
        if view.get("buffer", 0) != 0 or offset < 0 or length <= 0 or offset + length > binary_size:
            raise ValueError("The avatar contains an invalid buffer view.")
    vrm = document.get("extensions", {}).get("VRMC_vrm", {})
    if vrm.get("specVersion") != "1.0":
        raise ValueError("The desktop avatar requires VRM 1.0.")
    required = set(document.get("extensionsRequired", []))
    if required - _SUPPORTED_REQUIRED:
        raise ValueError("The avatar requires unsupported glTF or VRM extensions.")
    nodes = document.get("nodes", [])
    meshes = document.get("meshes", [])
    accessors = document.get("accessors", [])
    if len(nodes) > 512 or len(meshes) > 256 or len(accessors) > 1400:
        raise ValueError("The avatar scene exceeds the desktop limits.")
    primitives = [primitive for mesh in meshes for primitive in mesh.get("primitives", [])]
    if len(primitives) > 256:
        raise ValueError("The avatar exceeds the 256 draw-part limit.")
    vertex_count = sum(accessors[p["attributes"]["POSITION"]]["count"] for p in primitives)
    triangle_count = sum(
        accessors[p["indices"]]["count"] // 3 if "indices" in p else accessors[p["attributes"]["POSITION"]]["count"] // 3
        for p in primitives
    )
    if not 0 < vertex_count <= 120_000 or not 0 < triangle_count <= 120_000:
        raise ValueError("The avatar exceeds the desktop geometry limit.")
    with memoryview(payload)[binary_start:] as binary:
        _check_texture_sizes(document, binary)

    def node_name(index):
        if not isinstance(index, int) or not 0 <= index < len(nodes):
            raise ValueError("An avatar rig references a missing node.")
        return nodes[index].get("name", "")

    bones = {label: node_name(node["node"]) for label, node in vrm["humanoid"]["humanBones"].items()}
    expression_data = vrm.get("expressions", {})
    presets = dict(expression_data.get("preset", {}))
    breath = expression_data.get("custom", {}).get(BREATH_EXPRESSION)
    if breath:
        presets[BREATH_EXPRESSION] = breath
    expressions = {
        label: tuple((node_name(bind["node"]), bind["index"], float(bind["weight"]))
                     for bind in preset.get("morphTargetBinds", []))
        for label, preset in presets.items()
    }
    spring_definition = document.get("extensions", {}).get("VRMC_springBone", {})
    springs = tuple(
        (node_name(joints[0]["node"]), float(joints[0].get("stiffness", 1)), float(joints[0].get("dragForce", .4)))
        for spring in spring_definition.get("springs", []) if (joints := spring.get("joints"))
    )
    bounds = _rest_bounds(document)
    node_parents = {node_name(child): node.get("name", "") for node in nodes for child in node.get("children", ())}
    return (AvatarAsset(payload if retain else b"", vrm.get("meta", {}).get("name", "Desktop avatar"),
                        bones, expressions, springs, vrm.get("lookAt", {}).get("type", "bone"), bounds, node_parents),
            document.get("materials", ()))


def _rest_bounds(document):
    nodes = document["nodes"]
    meshes = document["meshes"]
    accessors = document["accessors"]
    identity = ((1., 0., 0., 0.), (0., 1., 0., 0.), (0., 0., 1., 0.), (0., 0., 0., 1.))
    scene = document["scenes"][document.get("scene", 0)]
    pending = [(idx, identity) for idx in scene["nodes"]]
    visited = set()
    low, high = [inf] * 3, [-inf] * 3
    while pending:
        index, parent = pending.pop()
        if index in visited or not 0 <= index < len(nodes):
            raise ValueError("The avatar contains an invalid scene hierarchy.")
        visited.add(index)
        node = nodes[index]
        if "matrix" in node:
            # glTF stores explicit node matrices in column-major order.
            matrix = node["matrix"]
            if len(matrix) != 16:
                raise ValueError("The avatar contains an invalid node matrix.")
            local = tuple(tuple(matrix[row::4]) for row in range(4))
        else:
            x, y, z, w = node.get("rotation", [0, 0, 0, 1])
            sx, sy, sz = node.get("scale", [1, 1, 1])
            tx, ty, tz = node.get("translation", [0, 0, 0])
            local = (
                ((1 - 2 * (y*y + z*z)) * sx, 2 * (x*y - z*w) * sy, 2 * (x*z + y*w) * sz, tx),
                (2 * (x*y + z*w) * sx, (1 - 2 * (x*x + z*z)) * sy, 2 * (y*z - x*w) * sz, ty),
                (2 * (x*z - y*w) * sx, 2 * (y*z + x*w) * sy, (1 - 2 * (x*x + y*y)) * sz, tz),
                identity[3],
            )
        columns = tuple(zip(*local))
        world = tuple(tuple(sum(a * b for a, b in zip(row, column)) for column in columns)
                      for row in parent)
        pending.extend((child, world) for child in node.get("children", []))
        if "mesh" not in node:
            continue
        for part in meshes[node["mesh"]]["primitives"]:
            bounds = accessors[part["attributes"]["POSITION"]]
            lo, hi = bounds["min"], bounds["max"]
            for x, y, z in product(*zip(lo, hi)):
                for axis, (a, b, c, d) in enumerate(world[:3]):
                    value = a*x + b*y + c*z + d
                    if not isfinite(value):
                        raise ValueError("The avatar has invalid rest-pose dimensions.")
                    low[axis] = min(low[axis], value)
                    high[axis] = max(high[axis], value)
    if not .01 <= high[1] - low[1] <= 1_000:
        raise ValueError("The avatar has invalid rest-pose dimensions.")
    return tuple(low), tuple(high)


class _TextureView(RawIOBase):
    """Seek/read within one texture without copying its compressed payload."""

    def __init__(self, view):
        self._view = view
        self._position = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._position

    def seek(self, offset, whence=SEEK_SET):
        position = {SEEK_SET: 0, SEEK_CUR: self._position, SEEK_END: len(self._view)}[whence] + offset
        if position < 0:
            raise ValueError("Cannot seek before an embedded texture.")
        self._position = position
        return position

    def read(self, size=-1):
        start = min(self._position, len(self._view))
        end = len(self._view) if size < 0 else min(start + size, len(self._view))
        self._position += end - start
        return self._view[start:end].tobytes()


def _check_texture_sizes(document, binary):
    images = document.get("images", [])
    if not images:
        return
    from PIL import Image

    if len(images) > 32:
        raise ValueError("The avatar contains too many texture images.")
    total = 0
    for source in images:
        view = document["bufferViews"][source["bufferView"]]
        offset, length = view.get("byteOffset", 0), view["byteLength"]
        if view.get("buffer", 0) != 0 or offset < 0 or length <= 0 or offset + length > len(binary):
            raise ValueError("An embedded texture has an invalid byte range.")
        with binary[offset:offset + length] as texture, _TextureView(texture) as stream, Image.open(stream) as image:
            if image.format not in {"PNG", "JPEG"} or max(image.size) > 2048:
                raise ValueError("Desktop avatars require PNG or JPEG textures at most 2048 pixels per side.")
            total += image.width * image.height * 4
    if total > 64 * 1024 * 1024:
        raise ValueError("The avatar exceeds the 64 MiB decoded texture budget.")
