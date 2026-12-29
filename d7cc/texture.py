"""NLTX textures: reading, recoloring and writing.

Header (0x80 bytes): "NMPLTEX1", byte 0x14 format (2 = BC1, 3 = BC3, 6 = BC7),
byte 0x17 = 2 for plain BGRA pixels, u32 width, u32 height, byte 0x25 mip count,
u32 0x2C unpacked size, u32 0x30 packed size, u32 0x34 = 0x80. Then YKCMP data.

Colors are changed on the two end colors of each BC1 block. Nothing is compressed
again, so shapes and shading stay exactly as they were.
"""
import struct
from array import array

from .archive import AssetError, pack, unpack

BC1, BC3, BC7 = 2, 3, 6


def rgb565(color):
    r, g, b = color >> 11, color >> 5 & 63, color & 31
    return r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2


def to565(r, g, b):
    return (r * 31 + 127) // 255 << 11 | (g * 63 + 127) // 255 << 5 | (b * 31 + 127) // 255


class Texture:
    """A BC1 texture. BC7 and BC3 sources are converted when read."""

    def __init__(self, blob):
        if blob[:8] != b"NMPLTEX1":
            raise AssetError("not a texture")
        head, data = unpack(blob)
        if len(head) < 0x40:
            raise AssetError("not a texture")
        self.width, self.height = struct.unpack_from("<2I", head, 0x18)
        self.mips = max(head[0x25], 1)
        if head[0x17] & 2 or not 4 <= self.width <= 8192 or not 4 <= self.height <= 8192:
            raise AssetError("unsupported texture")
        kind = head[0x14]
        size = self._size(8 if kind == BC1 else 16)
        if kind not in (BC1, BC3, BC7) or len(data) < size:
            raise AssetError("unsupported texture format %d" % kind)
        self.data = {BC1: bytes, BC3: _bc3_to_bc1, BC7: _bc7_to_bc1}[kind](data[:size])

    def _size(self, block):
        total, w, h = 0, self.width, self.height
        for _ in range(self.mips):
            total += max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block
            w, h = max(1, w // 2), max(1, h // 2)
        return total

    def level(self, number):
        """(width, height, BC1 data) of one mip level."""
        at, w, h = 0, self.width, self.height
        for _ in range(min(number, self.mips - 1)):
            at += (w + 3) // 4 * ((h + 3) // 4) * 8
            w, h = max(1, w // 2), max(1, h // 2)
        return w, h, self.data[at:at + (w + 3) // 4 * ((h + 3) // 4) * 8]

    def at(self, u, v):
        """Color (r, g, b) at a texture coordinate."""
        x, y = int(u % 1 * self.width), int(v % 1 * self.height)
        c0, c1, bits = struct.unpack_from("<HHI", self.data, ((y >> 2) * ((self.width + 3) // 4) + (x >> 2)) * 8)
        pick = bits >> 2 * ((y & 3) * 4 + (x & 3)) & 3
        a = rgb565(c0)
        if pick == 0:
            return a
        b = rgb565(c1)
        if pick == 1:
            return b
        if c0 <= c1:
            return tuple((p + q) // 2 for p, q in zip(a, b)) if pick == 2 else (0, 0, 0)
        return tuple((2 * p + q) // 3 if pick == 2 else (p + 2 * q) // 3 for p, q in zip(a, b))

    def recolored(self, labels, changes):
        """BC1 data with changes applied.

        labels has one byte per block of the largest level and changes maps such a
        byte to {old color: new color}, both as RGB565.
        """
        words = array("H", self.data)
        across, down = (self.width + 3) // 4, (self.height + 3) // 4
        at = 0
        for level in range(self.mips):
            wide = max(1, (max(1, self.width >> level) + 3) // 4)
            high = max(1, (max(1, self.height >> level) + 3) // 4)
            for y in range(high):
                line = min(y << level, down - 1) * across
                for x in range(wide):
                    change = changes.get(labels[line + min(x << level, across - 1)])
                    if change:
                        a, b = words[at], words[at + 1]
                        new_a, new_b = change.get(a, a), change.get(b, b)
                        if new_a != a or new_b != b:
                            _set_ends(words, at, a > b, new_a, new_b)
                    at += 4
        return words.tobytes()


def raw_levels(blob, largest):
    """(format name, [(width, height, data)]) of the levels up to a size, as they are stored."""
    if blob[:8] != b"NMPLTEX1":
        raise AssetError("not a texture")
    head, data = unpack(blob)
    if len(head) < 0x40:
        raise AssetError("not a texture")
    width, height = struct.unpack_from("<2I", head, 0x18)
    kind = {BC1: "bc1", BC3: "bc3", BC7: "bc7"}.get(head[0x14])
    if head[0x17] & 2 or not kind or not 4 <= width <= 8192 or not 4 <= height <= 8192 or width % 4 or height % 4:
        raise AssetError("unsupported texture")
    out, at = [], 0
    for level in range(max(head[0x25], 1)):
        w, h = max(1, width >> level), max(1, height >> level)
        size = (w + 3) // 4 * ((h + 3) // 4) * (8 if kind == "bc1" else 16)
        if at + size > len(data):
            raise AssetError("damaged texture")
        out.append((w, h, data[at:at + size]))
        at += size
        if w == h == 1:
            break
    while len(out) > 1 and max(out[0][:2]) > largest and not (out[1][0] % 4 or out[1][1] % 4):
        del out[0]
    return kind, out


def _set_ends(words, at, four, a, b):
    """Store new end colors. Their order selects the block mode, so it must not change."""
    if four and a == b:
        words[at + 2] = words[at + 3] = 0  # one color left: use it for all 16 pixels
    elif four and a < b:
        a, b = b, a
        words[at + 2] ^= 0x5555
        words[at + 3] ^= 0x5555
    elif not four and a > b:
        a, b = b, a
        for spot in (at + 2, at + 3):
            words[spot] ^= ~(words[spot] >> 1) & 0x5555
    words[at], words[at + 1] = a, b


def _bc3_to_bc1(data):
    out = bytearray(len(data) // 2)
    for index in range(len(data) // 16):
        c0, c1, bits = struct.unpack_from("<HHI", data, index * 16 + 8)
        if c0 < c1:  # BC3 always uses four colors
            c0, c1, bits = c1, c0, bits ^ 0x55555555
        elif c0 == c1:
            bits = 0
        struct.pack_into("<HHI", out, index * 8, c0, c1, bits)
    return bytes(out)


def _bc1_block(pixels):
    """Encode 16 (r, g, b) as BC1. Made for flat, cel-shaded art."""
    first = pixels[0]
    if pixels.count(first) == 16:
        color = to565(*first)
        return struct.pack("<HHI", color, color, 0)
    # End colors: the pixel farthest from the first, then the one farthest from that.
    far = lambda p: max(pixels, key=lambda q: (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2)
    a = far(first)
    b = far(a)
    c0, c1 = to565(*a), to565(*b)
    if c0 == c1:
        return struct.pack("<HHI", c0, c0, 0)
    if c0 < c1:
        c0, c1 = c1, c0
    a, b = rgb565(c0), rgb565(c1)
    line = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    length = line[0] ** 2 + line[1] ** 2 + line[2] ** 2
    bits = 0
    for index, p in enumerate(pixels):
        spot = ((p[0] - a[0]) * line[0] + (p[1] - a[1]) * line[1] + (p[2] - a[2]) * line[2]) / length
        bits |= (0 if spot < 1 / 6 else 2 if spot < .5 else 3 if spot < 5 / 6 else 1) << 2 * index
    return struct.pack("<HHI", c0, c1, bits)


# ---- BC7 (see the "BC7 format mode reference" in the Direct3D 11 documentation)

# mode: subsets, partition bits, rotation bits, index selection, color bits, alpha bits,
#       own p-bits, shared p-bits, index bits, second index bits
_MODES = ((3, 4, 0, 0, 4, 0, 1, 0, 3, 0), (2, 6, 0, 0, 6, 0, 0, 1, 3, 0), (3, 6, 0, 0, 5, 0, 0, 0, 2, 0),
          (2, 6, 0, 0, 7, 0, 1, 0, 2, 0), (1, 0, 2, 1, 5, 6, 0, 0, 2, 3), (1, 0, 2, 0, 7, 8, 0, 0, 2, 2),
          (1, 0, 0, 0, 7, 7, 1, 0, 4, 0), (2, 6, 0, 0, 5, 5, 1, 0, 2, 0))
_WEIGHTS = {2: (0, 21, 43, 64), 3: (0, 9, 18, 27, 37, 46, 55, 64),
            4: (0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64)}
# Bit n of an entry is the subset of pixel n.
_TWO = (0xCCCC, 0x8888, 0xEEEE, 0xECC8, 0xC880, 0xFEEC, 0xFEC8, 0xEC80, 0xC800, 0xFFEC, 0xFE80, 0xE800,
        0xFFE8, 0xFF00, 0xFFF0, 0xF000, 0xF710, 0x008E, 0x7100, 0x08CE, 0x008C, 0x7310, 0x3100, 0x8CCE,
        0x088C, 0x3110, 0x6666, 0x366C, 0x17E8, 0x0FF0, 0x718E, 0x399C, 0xAAAA, 0xF0F0, 0x5A5A, 0x33CC,
        0x3C3C, 0x55AA, 0x9696, 0xA55A, 0x73CE, 0x13C8, 0x324C, 0x3BDC, 0x6996, 0xC33C, 0x9966, 0x0660,
        0x0272, 0x04E4, 0x4E40, 0x2720, 0xC936, 0x936C, 0x39C6, 0x639C, 0x9336, 0x9CC6, 0x817E, 0xE718,
        0xCCF0, 0x0FCC, 0x7744, 0xEE22)
_THREE = ("0011001102212222 0001001122112221 0000200122112211 0222002200110111 0000000011221122 "
          "0011001100220022 0022002211111111 0011001122112211 0000000011112222 0000111111112222 "
          "0000111122222222 0012001200120012 0112011201120112 0122012201220122 0011011211221222 "
          "0011200122002220 0001001101121122 0111001120012200 0000112211221122 0022002200221111 "
          "0111011102220222 0001000122212221 0000001101220122 0000110022102210 0122012200110000 "
          "0012001211222222 0110122112210110 0000011012211221 0022110211020022 0110011020022222 "
          "0011012201220011 0000200022112221 0000000211221222 0222002200120011 0011001200220222 "
          "0120012001200120 0000111122220000 0120120120120120 0120201212010120 0011220011220011 "
          "0011112222000011 0101010122222222 0000000021212121 0022112200221122 0022001100220011 "
          "0220122102201221 0101222222220101 0000212121212121 0101010101012222 0222011102220111 "
          "0002111200021112 0000211221122112 0222011101110222 0002111211120002 0110011001102222 "
          "0000000021122112 0110011022222222 0022001100110022 0022112211220022 0000000000002112 "
          "0002000100020001 0222122202221222 0101222222222222 0111201122012220").split()
_ANCHOR2 = (15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 2, 8, 2, 2, 8, 8, 15,
            2, 8, 2, 2, 8, 8, 2, 2, 15, 15, 6, 8, 2, 8, 15, 15, 2, 8, 2, 2, 2, 15, 15, 6,
            6, 2, 6, 8, 15, 15, 2, 2, 15, 15, 15, 15, 15, 2, 2, 15)
_ANCHOR3A = (3, 3, 15, 15, 8, 3, 15, 15, 8, 8, 6, 6, 6, 5, 3, 3, 3, 3, 8, 15, 3, 3, 6, 10,
             5, 8, 8, 6, 8, 5, 15, 15, 8, 15, 3, 5, 6, 10, 8, 15, 15, 3, 15, 5, 15, 15, 15, 15,
             3, 15, 5, 5, 5, 8, 5, 10, 5, 10, 8, 13, 15, 12, 3, 3)
_ANCHOR3B = (15, 8, 8, 3, 15, 15, 3, 8, 15, 15, 15, 15, 15, 15, 15, 8, 15, 8, 15, 3, 15, 8, 15, 8,
             3, 15, 6, 10, 15, 15, 10, 8, 15, 3, 15, 10, 10, 8, 9, 10, 6, 15, 8, 15, 3, 6, 6, 8,
             15, 3, 15, 15, 15, 15, 15, 15, 15, 15, 15, 15, 3, 15, 15, 8)


def _bc7_pixels(block):
    """Decode one BC7 block to 16 (r, g, b)."""
    bits = int.from_bytes(block, "little")
    mode = next((m for m in range(8) if bits >> m & 1), None)
    if mode is None:
        return [(0, 0, 0)] * 16
    subsets, pbits, rbits, sbits, cbits, abits, own, shared, ibits, ibits2 = _MODES[mode]
    bits >>= mode + 1

    def take(count):
        nonlocal bits
        value = bits & (1 << count) - 1
        bits >>= count
        return value

    part, rotation, select = take(pbits), take(rbits), take(sbits)
    ends = [[take(cbits) for _ in range(subsets * 2)] for _ in range(3)]
    if abits:
        ends.append([take(abits) for _ in range(subsets * 2)])
    extra = [take(1) for _ in range(subsets * 2)] if own else \
        [bit for bit in [take(1) for _ in range(subsets)] for _ in (0, 1)] if shared else None
    for channel, values in enumerate(ends):
        width = abits if channel == 3 else cbits
        for n, value in enumerate(values):
            size = width
            if extra:
                value, size = value << 1 | extra[n], width + 1
            value <<= 8 - size
            values[n] = value | value >> size
    if subsets == 1:
        which, anchors = (0,) * 16, (0,)
    elif subsets == 2:
        which, anchors = [_TWO[part] >> n & 1 for n in range(16)], (0, _ANCHOR2[part])
    else:
        which, anchors = [int(c) for c in _THREE[part]], (0, _ANCHOR3A[part], _ANCHOR3B[part])
    color = [take(ibits - (n in anchors)) for n in range(16)]
    weights = _WEIGHTS[ibits]
    alpha, alpha_weights = color, weights
    if ibits2:
        alpha, alpha_weights = [take(ibits2 - (n == 0)) for n in range(16)], _WEIGHTS[ibits2]
        if select:
            color, weights, alpha, alpha_weights = alpha, alpha_weights, color, weights
    red, green, blue = ends[:3]
    cache, out = {}, []
    for n in range(16):
        key = (which[n], color[n], alpha[n] if rotation else 0)
        pixel = cache.get(key)
        if pixel is None:
            a, w = key[0] * 2, weights[key[1]]
            pixel = [((64 - w) * c[a] + w * c[a + 1] + 32) >> 6 for c in (red, green, blue)]
            if rotation:
                w = alpha_weights[key[2]]
                pixel[rotation - 1] = ((64 - w) * ends[3][a] + w * ends[3][a + 1] + 32) >> 6
            pixel = cache[key] = tuple(pixel)
        out.append(pixel)
    return out


def _bc7_to_bc1(data):
    done, out = {}, []
    for at in range(0, len(data), 16):
        block = data[at:at + 16]
        new = done.get(block)
        if new is None:
            new = done[block] = _bc1_block(_bc7_pixels(block))
        out.append(new)
    return b"".join(out)


# ---- writing

def _header(kind, plain, width, height, mips, size, packed):
    head = bytearray(0x80)
    struct.pack_into("<8s", head, 0, b"NMPLTEX1")
    struct.pack_into("<I", head, 0x10, 0x66)
    head[0x14:0x18] = bytes((kind, 0, 0, 2)) if plain else bytes((kind, 0, 0x40, 0))
    struct.pack_into("<2I", head, 0x18, width, height)
    head[0x20:0x28] = bytes((4, 0, 0xFF, 0xFF, 0, mips, 1, 0))
    struct.pack_into("<3I", head, 0x2C, size, packed, 0x80)
    return bytes(head)


def write_bc1(texture, data):
    body = pack(data, 9)
    return _header(BC1, False, texture.width, texture.height, texture.mips, len(data), len(body)) + body


def write_pixels(width, height, bgra):
    """An uncompressed texture, as Overlord uses for its shared portraits."""
    if len(bgra) != width * height * 4:
        raise AssetError("wrong image size")
    body = pack(bgra, 9)
    return _header(BC1, True, width, height, 1, len(bgra), len(body)) + body


def swap_red_blue(data):
    out = bytearray(data)
    out[0::4], out[2::4] = data[2::4], data[0::4]
    return bytes(out)


def write_cells(size, bgra, wide, columns, top):
    """A transparent texture with copies of one picture next to each other."""
    width, height = size
    out = bytearray(width * height * 4)
    for y in range(len(bgra) // (wide * 4)):
        line = bgra[y * wide * 4:(y + 1) * wide * 4]
        for x in columns:
            at = ((top + y) * width + x) * 4
            out[at:at + wide * 4] = line
    return write_pixels(width, height, bytes(out))


def read_pixels(blob, edge, wide, high):
    """RGBA of a picture in a texture that write_pixels made."""
    _, data = unpack(blob)
    width, height = struct.unpack_from("<2I", blob, 0x18)
    if len(data) != width * height * 4 or edge + wide > width or edge + high > height:
        raise AssetError("unsupported texture")
    rows = (((edge + y) * width + edge) * 4 for y in range(high))
    return swap_red_blue(b"".join(data[at:at + wide * 4] for at in rows))
