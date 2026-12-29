"""The ground and the sky behind a skill scene, for the preview only.

A battle map (.ced, "DISGAEA6MAPVER10") is a list of chunks: a name of 8 bytes, a u32 count
and that many records of a fixed size. Every record starts with an id and the offset of a
name in the text at the end (STRBUFFS). Used here:
  MATERIAL  +8 picture
  DIS6GND   one cell of the ground, 1 x 1: +4 height and +10 a change of it, both in tenths;
            bytes: +12 z, +13 x, +15 material of the top, +18 material of the sides, 255 is none
  PRIMPLAN  a flat piece: +12 place, +24 turn, +36 width and length, +44 material, +64 and +72
            how often the picture repeats. Unturned it lies flat and faces up.
  MODEL3D   a model: +12 place, +24 turn, +40 size, +56 file, +80 color
"""
import math
import posixpath
import struct
from array import array

from . import effects
from .archive import DAMAGE, AssetError, unpack
from .texture import raw_levels

MAGIC = b"DISGAEA6MAPVER10"
NAMES = [name.ljust(8, b"\0") for name in (
    b"TIMELINE", b"ENVBG", b"MATERIAL", b"POST_CC", b"POSTFOG", b"POSTGLAR", b"POSTHBAO", b"POSTSSAO", b"POSTSSLR",
    b"POSTTONE", b"LIGHTAMB", b"LIGHTDIR", b"LIGHTPOT", b"LIGHTSPT", b"PRIMPLAN", b"PRIMBOX", b"PRIMCYL", b"MODEL3D",
    b"DIS6UNIT", b"FFEECT", b"DIS6GND", b"DIS6GNDG", b"STRBUFFS")]
SIZES = {"MATERIAL": 92, "PRIMPLAN": 88, "MODEL3D": 112, "DIS6GND": 40}
MAX_RECORDS = 40000
MAX_MODELS = 80


def game_path(name, end):
    """Maps name the files they were made from: artwork\\model\\x.tga is data/model/x.nltx."""
    return posixpath.splitext(name.replace("\\", "/").replace("artwork", "data"))[0] + end


def turned(spot, turn):
    """Around x, then y, then z, like everywhere in the game."""
    x, y, z = spot
    a, b, c = (math.radians(t) for t in turn)
    y, z = y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)
    x, z = x * math.cos(b) + z * math.sin(b), z * math.cos(b) - x * math.sin(b)
    return x * math.cos(c) - y * math.sin(c), x * math.sin(c) + y * math.cos(c), z


def chunks(data):
    if data[:16] != MAGIC:
        raise AssetError("not a battle map")
    out, at = {}, 16
    while at + 12 <= len(data) and data[at:at + 8] in NAMES:
        name, count = data[at:at + 8].rstrip(b"\0").decode("ascii"), struct.unpack_from("<I", data, at + 8)[0]
        if name == "STRBUFFS":
            out[name] = [data[at + 12:]]
            return out
        first = at + 12
        if count > MAX_RECORDS:
            raise AssetError("damaged battle map")
        if name in SIZES:
            at = first + count * SIZES[name]
        elif count:  # nothing in it is needed
            at = min((spot for spot in (data.find(n, first) for n in NAMES) if spot >= 0), default=len(data))
        else:
            at = first
        out[name] = [data[k:k + SIZES[name]] for k in range(first, at, SIZES[name])] if name in SIZES else [b""] * count
    raise AssetError("a battle map of a kind the tool does not know")


class Surface:
    """Collects flat pieces by material."""

    def __init__(self):
        self.pieces = {}

    def add(self, material, corners, normal, uvs):
        self.pieces.setdefault(material, []).append((corners, normal, uvs))


def _ground(cells, surface, count):
    tops = {}
    for r in cells:
        high, change = struct.unpack_from("<h4xh", r, 4)
        if r[15] < count:
            tops[r[12], r[13]] = (high + (change if change != -1 else 0)) / 10
    for r in cells:
        z, x = r[12], r[13]
        if (z, x) not in tops:  # flat pieces are there instead
            continue
        y = tops[z, x]
        surface.add(r[15], ((x, y, z), (x, y, z + 1), (x + 1, y, z + 1), (x + 1, y, z)), (0, 1, 0),
                    ((0, 0), (0, 1), (1, 1), (1, 0)))
        if r[18] >= count:
            continue
        for dz, dx, one, two in ((0, 1, (1, 1), (1, 0)), (0, -1, (0, 0), (0, 1)),
                                 (1, 0, (0, 1), (1, 1)), (-1, 0, (1, 0), (0, 0))):
            low = tops.get((z + dz, x + dx), 0)
            if low < y:
                (ax, az), (bx, bz) = one, two
                surface.add(r[18], ((x + ax, y, z + az), (x + ax, low, z + az), (x + bx, low, z + bz), (x + bx, y, z + bz)),
                            (dx, 0, dz), ((0, 0), (0, y - low), (1, y - low), (1, 0)))


def _planes(rows, surface, count):
    for r in rows:
        place, turn, (wide, long) = (struct.unpack_from("<%df" % n, r, at) for at, n in ((12, 3), (24, 3), (36, 2)))
        material, (across,), (along,) = struct.unpack_from("<I", r, 44)[0], *(struct.unpack_from("<f", r, k) for k in (64, 72))
        if material < count:
            corners = [[a + b for a, b in zip(turned((x * wide, 0, z * long), turn), place)]
                       for x, z in ((-.5, -.5), (-.5, .5), (.5, .5), (.5, -.5))]
            surface.add(material, corners, turned((0, 1, 0), turn), ((0, 0), (0, along), (across, along), (across, 0)))


def _half(value):
    return struct.pack("<e", min(max(value, -60000), 60000))


def _drawn(assets, surface, pictures):
    """The surfaces as something the page draws like the effects of a scene."""
    spots, normals, uvs, indices, draws, materials = [], [], [], array("I"), [], []
    textures, numbers, missing = [], {}, set()
    for material, pieces in sorted(surface.pieces.items()):
        path = pictures[material]
        if path not in numbers:
            numbers[path] = None
            try:
                textures.append(raw_levels(assets.read(path), effects.MAX_TEXTURE))
                numbers[path] = len(textures) - 1
            except AssetError:
                missing.add(path)
        start, low, high = len(indices), [1e9] * 3, [-1e9] * 3
        for corners, normal, places in pieces:
            first = len(spots)
            for corner, place in zip(corners, places):
                spots.append(struct.pack("<3f", *corner))
                normals.append(struct.pack("<3f", *normal))
                uvs.append(b"".join(map(_half, place)))
                low, high = list(map(min, low, corner)), list(map(max, high, corner))
            indices.extend(first + k for k in (0, 1, 2, 0, 2, 3))
        draws.append({"node": 0, "material": len(materials), "start": start, "count": len(indices) - start,
                      "middle": [(a + b) / 2 for a, b in zip(low, high)], "size": math.dist(low, high) / 2})
        materials.append({"kind": "opaque", "bothSides": False, "outline": False, "clear": 0, "offset": [0, 0],
                          "color": [1, 1, 1], "glow": 0, "changes": {}, "texture": numbers[path]})
    pack, rest = effects.pack, struct.pack("<14f", 1, 1, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1)
    return {"positions": pack(b"".join(spots)), "normals": pack(b"".join(normals)), "uvs": pack(b"".join(uvs)),
            "colors": pack(b"\xff" * 4 * len(spots)), "weights": "", "bones": "", "indices": pack(indices.tobytes()),
            "draws": draws, "materials": materials, "missing": len(missing), "move": effects.STILL, "switches": [],
            "skeleton": {"parents": [-1], "joints": [-1], "rest": pack(rest), "binds": "", "head": -1, "root": 0},
            "textures": effects.packed(textures)}


def read_map(assets, path):
    """[(drawable, [{place, turn, size, tint}])] of a battle map, and how many models were left out."""
    data = assets.read(path)
    try:
        return _read_map(assets, unpack(data)[1] if data[:16] != MAGIC else data)
    except DAMAGE:
        raise AssetError("damaged battle map") from None


def _read_map(assets, data):
    parts = chunks(data)
    texts = parts["STRBUFFS"][0]

    def text(offset):
        return texts[offset:texts.index(b"\0", offset)].decode("utf-8", "replace")
    pictures = [game_path(text(struct.unpack_from("<I", r, 8)[0]), ".nltx") for r in parts.get("MATERIAL", ())]
    surface = Surface()
    _ground(parts.get("DIS6GND", ()), surface, len(pictures))
    _planes(parts.get("PRIMPLAN", ()), surface, len(pictures))
    out = [(_drawn(assets, surface, pictures), [None])] if surface.pieces else []
    lost, places = len(parts.get("PRIMBOX", ())) + len(parts.get("PRIMCYL", ())), {}
    for r in parts.get("MODEL3D", ()):
        name = text(struct.unpack_from("<I", r, 56)[0])
        place, turn, size, tint = (list(struct.unpack_from("<3f", r, at)) for at in (12, 24, 40, 80))
        if not all(map(math.isfinite, place + turn + size + tint)):
            raise AssetError("damaged battle map")
        places.setdefault(game_path(name, ".nmbm"), []).append({"place": place, "turn": turn, "size": size, "tint": tint})
    for number, (name, spots) in enumerate(places.items()):
        try:
            if number >= MAX_MODELS:
                raise AssetError("too many models")
            out.append((effects.read(assets, name, None), spots))
        except AssetError:
            lost += len(spots)
    return out, lost


def read_model(assets, row, picture):
    """A model that a script adds, nearly always the sky. picture: which of its pictures to use."""
    info = next((t for t in row["textureInfo"] if t["part"] == 0), None)
    names = [n for n in info["fileName"] if n] if info else []
    swap = info["folderName"] + names[picture] if picture < len(names) else None
    move = row["animeFileName"]
    made = effects.read(assets, row["modelFileName"], move if move and assets.has(move) else None, swap)
    if "SPHERE" in row["enumName"]:  # the light of the scene does not fall on the sky
        for material in made["materials"]:
            material["glow"] = 1
    return made
