"""Build an original, uncompressed UnityFS fixture from standard-library bytes.

The serialized Texture2D uses the Unity 2019.4 release layout. All pixels and
identifiers are synthetic. No game files or UnityPy writer APIs are used.
"""
import struct

ENGINE = b"2019.4.40f1"
PIXELS = bytes((255, 0, 0, 255, 0, 255, 0, 255,
                0, 0, 255, 255, 255, 255, 0, 255))

def pack(fmt, *values):
    return struct.pack(fmt, *values)

def padded(data, boundary=4):
    return data + bytes((-len(data)) % boundary)

def aligned_string(value):
    raw = value.encode("utf-8")
    return padded(pack("<i", len(raw)) + raw)

def texture_bytes(stream_path=None):
    data = aligned_string("sion_synthetic_rgba")
    data += pack("<i", 0)                       # forced fallback format
    data = padded(data + bytes((0,)))           # downscale fallback
    data += pack("<5i", 2, 2, 16, 4, 1)         # size, format RGBA32, mip count
    data = padded(data + bytes((1, 0, 0, 0)))   # readable and three flags
    data += pack("<3i", 0, 1, 2)                 # streaming priority, images, dimension
    data += pack("<iifiii", 1, 1, 0.0, 0, 0, 0)
    data += pack("<2i", 0, 1)                    # lightmap and color space
    embedded = b"" if stream_path else PIXELS
    data = padded(data + pack("<i", len(embedded)) + embedded)
    data += pack("<II", 0, len(PIXELS) if stream_path else 0)
    data += aligned_string(stream_path or "")
    return data

def serialized_texture(stream_path=None):
    payload = texture_bytes(stream_path)
    meta = ENGINE + b"\0" + pack("<i", 19) + bytes((0,))
    meta += pack("<i", 1)                       # one serialized type
    meta += pack("<iBh", 28, 0, -1) + bytes(16)  # Texture2D, no type tree
    meta += pack("<i", 1)                       # one object
    meta += bytes((-(20 + len(meta))) % 4)
    meta += pack("<qIIi", 1, 0, len(payload), 0)  # path ID, offset, size, type index
    meta += pack("<ii", 0, 0) + b"\0"            # scripts, externals, user info
    data_offset = (20 + len(meta) + 15) & ~15
    file_size = data_offset + len(payload)
    header = pack(">IIIIB3s", len(meta), file_size, 17, data_offset, 0, bytes(3))
    return header + meta + bytes(data_offset - 20 - len(meta)) + payload

def unityfs(stream_path=None):
    payload = serialized_texture(stream_path)
    node = b"CAB-SION-SYNTHETIC\0"
    blocks = bytes(16) + pack(">iIIH", 1, len(payload), len(payload), 0)
    blocks += pack(">iqqI", 1, 0, len(payload), 4) + node
    prefix = b"UnityFS\0" + pack(">I", 7) + b"5.x.x\0" + ENGINE + b"\0"
    header_size = (len(prefix) + 20 + 15) & ~15
    total = header_size + len(blocks) + len(payload)
    header = prefix + pack(">qIII", total, len(blocks), len(blocks), 0x40)
    return padded(header, 16) + blocks + payload
