"""Character looks: model parts, color groups, recolors and combined models.

A model is split into three parts. The face is the mesh with the expression
shapes. Hair is every other triangle that moves with the head, hats and ears
included. The rest is the body. A combined model keeps the body character's
skeleton and animations and takes hair or face from someone else.
"""
import base64
import copy
import struct
from array import array

from .archive import DAMAGE, AssetError, unpack
from .model import HEAD, KINDS, PARTS, Mesh, Model
from .texture import Texture, rgb565, to565

BODY, HAIR, FACE = range(3)
MAX_GROUPS = 8
FULL_KIND = 0x3B


# ---------------------------------------------------------------- colors
# app.js has the same three functions. Keep them the same, or the preview lies.

def to_hsv(rgb):
    r, g, b = (c / 255 for c in rgb)
    v, low = max(r, g, b), min(r, g, b)
    span = v - low
    if not span:
        return 0.0, 0.0, v
    if v == r:
        h = ((g - b) / span) % 6
    elif v == g:
        h = (b - r) / span + 2
    else:
        h = (r - g) / span + 4
    return h, span / v, v


def from_hsv(h, s, v):
    def channel(n):
        k = (n + h) % 6
        return int((v - v * s * max(0.0, min(k, 4 - k, 1.0))) * 255 + .5)
    return channel(5), channel(3), channel(1)


def shift(rgb, old, new):
    """Move a color the way old moves to new, keeping lighter and darker shades."""
    h, s, v = to_hsv(rgb)
    oh, os, ov = to_hsv(old)
    nh, ns, nv = to_hsv(new)

    def scale(x, a, b):
        if x <= a:
            return x * b / a if a else b
        return 1 - (1 - x) * (1 - b) / (1 - a)
    if os < .08 or s < .08 or ns < .08:
        turn, amount = 0.0, ns * (min(1.0, s / os) if os >= .08 else 1.0)
    else:
        turn, amount = (h - oh + 3) % 6 - 3, scale(s, os, ns)
    return from_hsv((nh + turn) % 6, amount, scale(v, ov, nv))


def _spot(rgb):
    """A point where distance is close to how different two paint colors look."""
    r, g, b = (c / 255 for c in rgb)
    h, s, v = to_hsv(rgb)
    s *= min(1.0, v / .3)
    # Hue as a hexagon: plenty for telling groups apart.
    x = s * ((r - (g + b) / 2) / ((v - min(r, g, b)) or 1))
    y = s * ((g - b) * .866 / ((v - min(r, g, b)) or 1))
    return x, y, v * .75


def hex_color(rgb):
    return "#%02x%02x%02x" % tuple(rgb)


def parse_color(text):
    if not isinstance(text, str) or len(text) != 7 or text[0] != "#":
        raise ValueError(text)
    value = int(text[1:], 16)
    if value < 0 or "_" in text or "+" in text or " " in text:
        raise ValueError(text)
    return value >> 16, value >> 8 & 255, value & 255


def _near(p, q):
    return (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2


def group_colors(weights, wanted=()):
    """Group {RGB565: weight} into paint colors.

    Colors in wanted get a group of their own even when they cover little.
    Returns [(r, g, b)] with the largest group first, {RGB565: group number} and
    the group number of each wanted color (None if it is not used).
    """
    total = sum(weights.values())
    if not total:
        return [], {}, [None for _ in wanted]
    buckets = {}
    for color, weight in weights.items():
        bucket = buckets.setdefault(color & 0xE79C, [0, 0, 0])  # weight, heaviest color and its weight
        bucket[0] += weight
        if weight > bucket[2]:
            bucket[1:] = color, weight
    coarse = {color: weight for weight, color, _ in buckets.values()}
    points = {c: _spot(rgb565(c)) for c in coarse}
    seeds, sizes = [], []
    for color in sorted(coarse, key=lambda c: (-coarse[c], c)):
        best = min(range(len(seeds)), key=lambda n: _near(points[color], points[seeds[n]]), default=None)
        if best is None or _near(points[color], points[seeds[best]]) > .075:
            seeds.append(color)
            sizes.append(coarse[color])
        else:
            sizes[best] += coarse[color]
    order = sorted((n for n in range(len(seeds)) if sizes[n] >= total * .012), key=lambda n: -sizes[n])
    centers = [points[seeds[n]] for n in order[:MAX_GROUPS - len(wanted)] or [0]]
    spots, found = {c: _spot(rgb565(c)) for c in weights}, []
    for color in wanted:
        spot = _spot(color)
        close = [c for c in weights if _near(spots[c], spot) < .006]
        if sum(weights[c] for c in close) < total * .003:
            found.append(None)
            continue
        same = [n for n, center in enumerate(centers) if _near(center, spot) < .001]
        if not same:
            same = [len(centers)]
            centers.append(spot)
        found.append(same[0])
    member = {c: min(range(len(centers)), key=lambda n: _near(spots[c], centers[n])) for c in weights}
    out = []
    for n in range(len(centers)):
        own = [c for c in weights if member[c] == n] or [to565(*from_hsv(0, 0, 0))]
        most = max(weights.get(c, 0) for c in own)
        # The lightest of the common colors: the paint without its shadow.
        out.append(rgb565(max((c for c in own if weights.get(c, 0) >= most * .3),
                              key=lambda c: (max(rgb565(c)), weights.get(c, 0), c))))
    return out, member, found


# ---------------------------------------------------------------- one character's model

def _uvs(mesh):
    return struct.unpack("<%de" % (mesh.count * 2), mesh.streams[3])


def _raster(label, grid, across, down, uvs, triangles):
    """Mark every texture block a triangle touches."""
    for n in range(0, len(triangles), 3):
        points = [(uvs[v * 2] * across, uvs[v * 2 + 1] * down) for v in triangles[n:n + 3]]
        ys = [p[1] for p in points]
        low, high = min(ys), max(ys)
        if not high - low <= down * 2:  # also drops NaN
            continue
        edges = [(points[k], points[k - 1]) for k in range(3)]
        for y in range(int(low // 1), int(high // 1) + 1):
            left, right = 1e9, -1e9
            for (x0, y0), (x1, y1) in edges:
                if y0 > y1:
                    x0, y0, x1, y1 = x1, y1, x0, y0
                if y1 < y or y0 > y + 1:
                    continue
                if y1 > y0:
                    slope = (x1 - x0) / (y1 - y0)
                    a = x0 + slope * (y - y0) if y0 < y else x0
                    b = x1 - slope * (y1 - y - 1) if y1 > y + 1 else x1
                else:
                    a, b = x0, x1
                left, right = min(left, a, b), max(right, a, b)
            if left > right or right - left > across * 2:
                continue
            row = y % down * across
            for x in range(int(left // 1), int(right // 1) + 1):
                grid[row + x % across] = label


def _flood(grid, across, down):
    """Give unused blocks the label of the nearest used one, for the smaller mip levels."""
    front = [n for n, value in enumerate(grid) if value != 255]
    if not front:
        return bytes(len(grid))
    while front:
        ahead = []
        for n in front:
            value, x = grid[n], n % across
            for m in (n - 1 if x else -1, n + 1 if x < across - 1 else -1, n - across, n + across):
                if 0 <= m < len(grid) and grid[m] == 255:
                    grid[m] = value
                    ahead.append(m)
        front = ahead
    return bytes(grid)


class Source:
    """A model with its textures for one color variant."""

    def __init__(self, assets, row, variant):
        try:
            self._load(assets, row, variant)
        except DAMAGE:
            raise AssetError("this model has a layout the tool does not know") from None

    def _load(self, assets, row, variant):
        model_file = row["modelFileName"].replace("\\", "/")
        self.model = Model(unpack(assets.read(model_file))[1])
        folder = model_file.rsplit("/", 1)[0] + "/"
        named = {}
        for info in row["textureInfo"]:
            first, wanted = info["fileName"][0], info["fileName"][variant] or info["fileName"][0]
            if first:
                named[first.lower()] = info["folderName"].rstrip("/\\") + "/" + wanted
        self.textures = {}
        for number in range(len(self.model.materials)):
            name = self.model.texture_of(number)
            if name and name not in self.textures:
                self.textures[name] = Texture(assets.read(named.get(name.lower(), folder + name)))
        self._split()
        self._regions()

    def _split(self):
        """pieces: (draw number, mesh number, part, material, triangle corners)."""
        model = self.model
        meshes = {}
        for number, (first, count) in enumerate(model.mesh_draws):
            for draw in range(first, first + count):
                meshes[draw] = number
        if sorted(meshes) != list(range(len(model.draws))):
            raise AssetError("this model has a layout the tool does not know")
        head = model.head or ()
        corners = []
        for draw, (_, _, _, count, start) in enumerate(model.draws):
            triangles = model.indices[meshes[draw]][start:start + count]
            if len(triangles) != count or count % 3:
                raise AssetError("this model has a layout the tool does not know")
            corners.append(triangles)
        on_head = []
        for mesh in model.meshes:
            weights, bones = memoryview(mesh.streams[4]).cast("H"), mesh.streams[5]
            flags = bytearray(mesh.count)
            for v in range(mesh.count):
                four = weights[v * 4:v * 4 + 4]
                flags[v] = bones[v * 4 + max(range(4), key=four.__getitem__)] in head
            on_head.append(flags)
        shaped = [n for n, mesh in enumerate(model.meshes) if any(mesh.shapes)]
        if not shaped and head:
            # No expressions: the face is a mesh that is all head, if there is one.
            shaped = [n for n, flags in enumerate(on_head) if flags and sum(flags) > .95 * len(flags)][:1]
        self.face_meshes = shaped if head and len(shaped) < len(model.meshes) else []
        self.pieces = []
        for draw, triangles in enumerate(corners):
            mesh, material = meshes[draw], model.draws[draw][2]
            if mesh in self.face_meshes:
                self.pieces.append((draw, mesh, FACE, material, triangles))
                continue
            body, hair, flags = array("I"), array("I"), on_head[mesh]
            for n in range(0, len(triangles), 3):
                a, b, c = triangles[n:n + 3]
                # Triangles that cross from the neck to the head stay with the body.
                (hair if flags[a] and flags[b] and flags[c] else body).extend((a, b, c))
            for part, some in ((BODY, body), (HAIR, hair)):
                if some:
                    self.pieces.append((draw, mesh, part, material, some))

    def _regions(self):
        """labels: texture name -> part of every block. groups: part -> paint colors."""
        uvs = [_uvs(mesh) for mesh in self.model.meshes]
        self.labels, weights = {}, {part: {} for part in range(3)}
        for name, texture in self.textures.items():
            across, down = (texture.width + 3) // 4, (texture.height + 3) // 4
            grid = bytearray(b"\xff" * (across * down))
            for wanted in (BODY, HAIR, FACE):
                for _, mesh, part, material, triangles in self.pieces:
                    if part == wanted and self.model.texture_of(material) == name:
                        _raster(part, grid, across, down, uvs[mesh], triangles)
            words = array("H", texture.data[:across * down * 8])
            for block, part in enumerate(grid):
                if part != 255:
                    # Odd pixel numbers are nearer to the second end color.
                    second = (bin(words[block * 4 + 2] & 0x5555) + bin(words[block * 4 + 3] & 0x5555)).count("1")
                    count = weights[part]
                    a, b = words[block * 4], words[block * 4 + 1]
                    count[a] = count.get(a, 0) + 16 - second
                    count[b] = count.get(b, 0) + second
            self.labels[name] = _flood(grid, across, down)
        self.groups, self.members = {}, {}
        white = (255, 255, 255)
        self.groups[FACE], self.members[FACE], _ = group_colors(weights[FACE], (white,))
        # Skin is the main color of the face, wherever else it shows up.
        self.skin = {FACE: 0}
        skin = self.groups[FACE][:1]
        for part in (BODY, HAIR):
            self.groups[part], self.members[part], found = group_colors(weights[part], skin)
            self.skin[part] = found[0] if found else None

    def has(self, part):
        return any(piece[2] == part for piece in self.pieces)

    def recolored(self, name, colors):
        """BC1 data of a texture. colors: part number -> {group number: new color}."""
        changes = {}
        for part, wanted in colors.items():
            change = changes[part] = {}
            for color, group in self.members[part].items():
                if group in wanted:
                    change[color] = to565(*shift(rgb565(color), self.groups[part][group], wanted[group]))
        return self.textures[name].recolored(self.labels[name], changes)


# ---------------------------------------------------------------- combining

def _multiply(a, b):
    return [sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4)]


def _invert(m):
    """Inverse of a matrix whose last column is 0 0 0 1 (translation in the last row)."""
    a, b, c, d, e, f, g, h, i = m[0], m[1], m[2], m[4], m[5], m[6], m[8], m[9], m[10]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-9:
        raise AssetError("this model has a skeleton the tool does not know")
    r = [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det,
         (f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det,
         (d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det]
    x, y, z = m[12], m[13], m[14]
    t = [-(x * r[k] + y * r[3 + k] + z * r[6 + k]) for k in range(3)]
    return [r[0], r[1], r[2], 0, r[3], r[4], r[5], 0, r[6], r[7], r[8], 0, *t, 1]


class _Builder:
    """Collects triangles from one or more meshes into a new mesh."""

    def __init__(self, target, shapes):
        self.target = target
        self.streams = [bytearray() for _ in KINDS[FULL_KIND]]
        self.shapes = [[] for _ in shapes]
        self.shape_names = shapes
        self.indices = array("I")
        self.maps = {}
        self.count = 0

    def add(self, source, number, pieces, foreign):
        """Append pieces of one mesh. Returns the (start, count) of each piece."""
        model, mesh = source.model, source.model.meshes[number]
        used = sorted(set().union(*pieces))
        place = {v: self.count + n for n, v in enumerate(used)}
        for stream, data, size in zip(self.streams, mesh.streams, KINDS[FULL_KIND]):
            if not data:
                stream += b"\xff" * (size * len(used))  # a model without vertex colors: white
            else:
                stream += b"".join([data[v * size:v * size + size] for v in used])
        move = None
        if foreign:
            move = self._move(model, len(used))
        self._add_shapes(model, mesh, place, move)
        out = []
        for piece in pieces:
            out.append((len(self.indices), len(piece)))
            self.indices.extend([place[v] for v in piece])
        self.count += len(used)
        return out

    def _move(self, model, amount):
        """Move the last vertices from the other head to ours and rename their bones."""
        target = self.target
        m = _multiply(model.joints[HEAD][2], _invert(target.joints[HEAD][2]))
        bones = []
        for name in model.joint_names:
            while name is not None and name not in target.joints:
                name = model.joint_parents[name]
            bones.append(target.joints[name or HEAD][0])
        bones = bytes((bones + [target.joints[HEAD][0]] * 256)[:256])
        start = self.count
        spots, normals = self.streams[0], self.streams[2]
        turn = lambda x, y, z: (x * m[0] + y * m[4] + z * m[8], x * m[1] + y * m[5] + z * m[9],
                                x * m[2] + y * m[6] + z * m[10])
        for v in range(start, start + amount):
            x, y, z = turn(*struct.unpack_from("<3f", spots, v * 12))
            struct.pack_into("<3f", spots, v * 12, x + m[12], y + m[13], z + m[14])
            struct.pack_into("<3f", normals, v * 12, *turn(*struct.unpack_from("<3f", normals, v * 12)))
        self.streams[5][start * 4:] = self.streams[5][start * 4:].translate(bones)
        return turn

    def _add_shapes(self, model, mesh, place, turn):
        names = model.shaped_names()
        for out, name in zip(self.shapes, self.shape_names):
            if name not in names:
                continue
            for vertex, change in mesh.shapes[names.index(name)]:
                if vertex in place:
                    if turn:
                        d = struct.unpack("<9f", change)
                        change = struct.pack("<9f", *turn(*d[:3]), *turn(*d[3:6]), *turn(*d[6:]))
                    out.append((place[vertex], change))

    def mesh(self, info):
        spots = struct.unpack("<%df" % (self.count * 3), self.streams[0])
        axes = [spots[k::3] for k in range(3)]
        box = struct.pack("<6f", *map(min, axes), *map(max, axes))
        return Mesh([bytes(s) for s in self.streams], self.shapes, info[:4] + box + info[28:], FULL_KIND)


class Look:
    """What a character looks like: body, hair and face, each from a Source.

    textures: file name -> (source, name in source).
    """

    def __init__(self, body, hair, face):
        try:
            self._combine(body, hair, face)
        except DAMAGE:
            raise AssetError("These parts cannot be combined.") from None

    def _combine(self, body, hair, face):
        self.sources = {BODY: body, HAIR: hair, FACE: face}
        self.changed = hair is not body or face is not body
        if not self.changed:
            self.model = body.model
            self.textures = {name: (body, name) for name in body.textures}
            return
        target = body.model
        for source, part in ((hair, HAIR), (face, FACE)):
            if source is not body:
                if not target.head or not source.model.head:
                    raise AssetError("This body has no head joint the tool knows, so its parts cannot be "
                                     "changed.")
                if not source.has(part):
                    raise AssetError("That character has no separate %s." % PARTS[part])
        if face is not body and not body.face_meshes:
            raise AssetError("This body has no separate face, so the face cannot be changed.")
        self.textures = {}
        model = self.model = copy.copy(target)
        model.materials, model.draws, model.meshes = [], [], []
        model.indices, model.mesh_draws = [], []
        shapes = target.shaped_names()
        materials = {}

        def material(source, number, part):
            key = (id(source), number)
            if key not in materials:
                record = dict(source.model.materials[number])
                name = source.model.texture_of(number)
                if name:
                    new = name if source is body else "d7cc_%s_%s" % (PARTS[part], name)
                    self.textures[new] = (source, name)
                    record["params"] = [(p[0], p[1], new.encode("utf-8")) if p[0] == 10 else p
                                        for p in record["params"]]
                materials[key] = len(model.materials)
                model.materials.append(record)
            return materials[key]

        hair_done = hair is body
        for number, mesh in enumerate(target.meshes):
            build = _Builder(target, shapes)
            node = target.draws[target.mesh_draws[number][0]][1]
            first = len(model.draws)

            def append(source, wanted, mesh_number, part_of):
                pieces = [p for p in source.pieces if p[1] == mesh_number and p[2] in wanted]
                if pieces:
                    spans = build.add(source, mesh_number, [p[4] for p in pieces], source is not body)
                    for piece, (start, count) in zip(pieces, spans):
                        number = material(source, piece[3], part_of(piece))
                        last = model.draws[-1] if len(model.draws) > first else None
                        if last and last[2] == number and last[4] + last[3] == start:
                            model.draws[-1] = (last[0], node, number, last[3] + count, last[4])
                        else:
                            model.draws.append((len(model.draws), node, number, count, start))

            if number in body.face_meshes:
                if number == body.face_meshes[0] or face is body:
                    for other in face.face_meshes if face is not body else [number]:
                        append(face, (FACE,), other, lambda p: FACE)
            else:
                append(body, (BODY, HAIR) if hair is body else (BODY,), number, lambda p: p[2])
                if not hair_done:
                    hair_done = True
                    for other in range(len(hair.model.meshes)):
                        append(hair, (HAIR,), other, lambda p: HAIR)
            if not build.count:
                raise AssetError("Nothing would be left of one part of this body. Choose another one.")
            if mesh.shapes and any(mesh.shapes):
                # The game may look every expression up, so none is left empty.
                for shape in build.shapes:
                    if not shape:
                        shape.append((0, bytes(36)))
            new = build.mesh(mesh.info)
            wide = "H" if build.count <= 0xFFFF else "I"
            model.meshes.append(new)
            model.indices.append(array(wide, build.indices))
            model.mesh_draws.append((first, len(model.draws) - first))

    def write(self):
        return self.model.write()

    def recolored(self, name, colors):
        """colors: part number -> {group number: new color}, for the parts this texture is used for."""
        source, original = self.textures[name]
        return source.textures[original], source.recolored(
            original, {p: c for p, c in colors.items() if self.sources[p] is source})

    def swatches(self):
        """The colors to offer. Skin is one swatch although every part has some."""
        out = []
        for part, source in self.sources.items():
            if not source.has(part):
                continue
            for group, color in enumerate(source.groups[part]):
                out.append({"part": PARTS[part], "group": group, "color": hex_color(color),
                            "skin": group == source.skin[part]})
        return out

    def preview(self):
        """Geometry and textures for the page. Binary data is base64."""
        model = self.model
        pack = lambda data: base64.b64encode(bytes(data)).decode("ascii")
        names = list(self.textures)
        spots, normals, uvs, indices, draws, first = [], [], [], array("I"), [], 0
        for number, mesh in enumerate(model.meshes):
            begin, count = model.mesh_draws[number]
            for _, _, material, amount, start in model.draws[begin:begin + count]:
                name = model.texture_of(material)
                draws.append({"texture": names.index(name) if name in names else -1,
                              "start": len(indices), "count": amount})
                indices.extend([v + first for v in model.indices[number][start:start + amount]])
            spots.append(mesh.streams[0])
            normals.append(mesh.streams[2])
            uvs.append(mesh.streams[3])
            first += mesh.count
        textures = []
        for name in names:
            source, original = self.textures[name]
            texture = source.textures[original]
            level = 0
            while max(texture.width, texture.height) >> level > 1024 and level < texture.mips - 1:
                level += 1
            wide, high, data = texture.level(level)
            across, down = (texture.width + 3) // 4, (texture.height + 3) // 4
            labels = source.labels[original]
            if level:
                labels = b"".join(labels[line:line + across:1 << level][:(wide + 3) // 4] for line in
                                  (min(y << level, down - 1) * across for y in range((high + 3) // 4)))
            parts = [p for p in range(3) if self.sources[p] is source]
            textures.append({"width": wide, "height": high, "data": pack(data), "labels": pack(labels), "parts": parts})
        groups = {}
        for part, source in self.sources.items():
            table = bytearray(65536)
            for color, group in source.members[part].items():
                table[color] = group
            groups[PARTS[part]] = pack(table)
        shapes, first = [{"spots": [], "moves": []} for _ in model.shape_ids], 0
        for mesh in model.meshes:
            for shape, moved in zip(shapes, mesh.shapes):
                shape["spots"] += [struct.pack("<I", first + vertex) for vertex, _ in moved]
                shape["moves"] += [change[:12] for _, change in moved]
            first += mesh.count
        binds = [struct.pack("<16f", *model.joints[name][2]) for name in model.joint_names]
        skeleton = {"parents": [n[1] for n in model.nodes], "joints": [n[2] for n in model.nodes],
                    "rest": pack(b"".join(struct.pack("<14f", *n[3]) for n in model.nodes)),
                    "binds": pack(b"".join(binds)),
                    "head": model.joints[HEAD][0] if model.head else -1,
                    "root": next((n for n, node in enumerate(model.nodes) if node[2] >= 0), -1)}
        head = None
        if model.head:
            head = _invert(model.joints[HEAD][2])[12:15]
        return {"positions": pack(b"".join(spots)), "normals": pack(b"".join(normals)), "uvs": pack(b"".join(uvs)),
                "indices": pack(indices.tobytes()), "draws": draws, "textures": textures, "groups": groups,
                "swatches": self.swatches(), "head": head, "skeleton": skeleton,
                "weights": pack(b"".join(m.streams[4] for m in model.meshes)),
                "bones": pack(b"".join(m.streams[5] for m in model.meshes)),
                "shapes": [{key: pack(b"".join(parts)) for key, parts in shape.items()} for shape in shapes]}
