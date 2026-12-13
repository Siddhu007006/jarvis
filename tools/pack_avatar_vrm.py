"""Losslessly coalesce identical buffer views in an embedded VRM 1.0 export."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from core.avatar_asset import validate_avatar_payload

_MAX_INPUT = 64 * 1024 * 1024


def _parse(payload):
    if not 28 <= len(payload) <= _MAX_INPUT or struct.unpack_from("<4sII", payload) != (
        b"glTF", 2, len(payload)
    ):
        raise ValueError("Expected a bounded binary glTF export.")
    length, tag = struct.unpack_from("<I4s", payload, 12)
    end = 20 + length
    if tag != b"JSON" or not 0 < length <= 2 * 1024 * 1024 or length % 4 or end + 8 > len(payload):
        raise ValueError("Invalid glTF JSON chunk.")
    size, kind = struct.unpack_from("<I4s", payload, end)
    if kind != b"BIN\0" or size != len(payload) - end - 8 or size % 4:
        raise ValueError("Expected one aligned glTF BIN chunk.")
    document = json.loads(payload[20:end])
    if not isinstance(document, dict):
        raise ValueError("Invalid glTF document.")
    buffers = document.get("buffers", [])
    if len(buffers) != 1 or "uri" in buffers[0]:
        raise ValueError("Expected one embedded buffer.")
    used = buffers[0].get("byteLength")
    if type(used) is not int or not 0 < used <= size or size - used > 3:
        raise ValueError("Invalid embedded buffer length.")
    return document, memoryview(payload)[end + 8:end + 8 + used]


def _view_bytes(view, buffer):
    start = view.get("byteOffset", 0)
    size = view.get("byteLength")
    if (view.get("extensions") or view.get("buffer") != 0 or type(start) is not int
            or type(size) is not int or start < 0 or size <= 0 or start + size > len(buffer)):
        raise ValueError("Unsupported or invalid binary buffer view.")
    return buffer[start:start + size]


def encode_glb(document, binary):
    meta = json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    meta += b" " * (-len(meta) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 28 + len(meta) + len(binary))
            + struct.pack("<I4s", len(meta), b"JSON") + meta
            + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def pack_avatar(payload):
    """Return the packed VRM and a deterministic, byte-level proof summary."""
    document, source = _parse(payload)
    # Offset-based extension payloads need their own relocation rule.
    extensions = set(document.get("extensionsUsed", ())) | set(document.get("extensionsRequired", ()))
    if extensions & {"EXT_meshopt_compression", "KHR_meshopt_compression"}:
        raise ValueError("Compressed offset extensions require a separate packing adapter.")
    views = document.get("bufferViews", [])
    if not views:
        raise ValueError("Avatar has no supported buffer views.")
    if any("uri" in image for image in document.get("images", [])):
        raise ValueError("Avatar images must be embedded.")

    binary = bytearray()
    ranges = {}
    proof = []
    for view in views:
        data = _view_bytes(view, source)
        key = (len(data), sha256(data).digest())
        if key not in ranges:
            binary.extend(bytes((-len(binary)) % 4))
            ranges[key] = len(binary)
            binary.extend(data)
        offset = ranges[key]
        if data != memoryview(binary)[offset:offset + len(data)]:
            raise ValueError("Binary view verification failed.")
        proof.append((len(data), key[1]))
        view["byteOffset"] = offset

    document["buffers"][0]["byteLength"] = len(binary)
    binary.extend(bytes((-len(binary)) % 4))
    result = encode_glb(document, binary)
    packed_document, packed_binary = _parse(result)
    for view, (length, digest) in zip(packed_document["bufferViews"], proof, strict=True):
        data = _view_bytes(view, packed_binary)
        if len(data) != length or sha256(data).digest() != digest:
            raise ValueError("Packed file failed byte verification.")
    validate_avatar_payload(result)
    return result, {
        "schema": "mk37.avatar_buffer_pack/1",
        "input_sha256": sha256(payload).hexdigest(),
        "output_sha256": sha256(result).hexdigest(),
        "input_bytes": len(payload), "output_bytes": len(result),
        "verified_views": len(views), "unique_ranges": len(ranges),
    }


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("source", type=Path)
    args.add_argument("destination", type=Path)
    opts = args.parse_args()
    if opts.source.resolve() == opts.destination.resolve():
        args.error("The destination must be a separate, new file.")
    with opts.source.open("rb") as f:
        result, evidence = pack_avatar(f.read(_MAX_INPUT + 1))
    with opts.destination.open("xb") as f:
        f.write(result)
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
