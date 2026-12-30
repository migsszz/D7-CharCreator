"""Reads models made elsewhere: COLLADA (.dae) and glTF (.glb, .gltf), alone, with pictures or in a zip.

The result is one mesh in the pose the file shows, y up, z to the front:

    joints     [{name, parent (a number or -1), place [x, y, z]}]
    spots, normals   three numbers per vertex
    uvs        two numbers per vertex, 0 0 is the upper left corner
    bones, weights   four numbers per vertex. Without joints every weight is 0
    triangles  per material, three vertices each
    materials  [{name, picture (a file name or None), color [r, g, b], mirror [bool, bool]}]
    pictures   {file name: bytes}
    sets       [{name, pictures: {file name: bytes}}]  other colors: the same file names in other folders

Matrices here are lists of 12: three rows of four, for columns of x, y, z, 1.
"""
import base64
import binascii
import io
import json
import math
import posixpath
import re
import struct
import zipfile
import zlib
from urllib.parse import unquote
from xml.etree import ElementTree

from .archive import AssetError

MODELS = (".dae", ".glb", ".gltf")
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
MAX_BYTES = 200 << 20  # unpacked
MAX_FILES = 2000
MAX_VERTICES = 120000
MAX_JOINTS = 2000
MAX_MATERIALS = 60
SAME = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
DAMAGE = (struct.error, IndexError, KeyError, ValueError, TypeError, AttributeError, RecursionError, OverflowError,
          ZeroDivisionError)


# ---------------------------------------------------------------- files

def unpack_files(files):
    """[(name, bytes)] with every zip opened. Names use / and are safe to show."""
    out, total = {}, 0
    for name, data in files:
        if not name.lower().endswith(".zip"):
            out[_clean(name)] = data
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as box:
                for info in box.infolist():
                    kind = posixpath.splitext(info.filename.lower())[1]
                    if info.is_dir() or kind not in MODELS + PICTURES + (".bin",) or "__MACOSX" in info.filename:
                        continue
                    total += info.file_size
                    if total > MAX_BYTES or len(out) >= MAX_FILES:
                        raise AssetError("This zip is too large.")
                    with box.open(info) as file:
                        data = file.read(info.file_size + 1)
                    if len(data) > info.file_size:
                        raise AssetError("This zip is damaged.")
                    out[_clean(info.filename)] = data
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError, ValueError):
            raise AssetError("This zip could not be opened. Unpack it and choose the files inside.") from None
    return out


def _clean(name):
    return "/".join(p for p in name.replace("\\", "/").split("/") if p not in ("", ".", ".."))


def model_names(files):
    return sorted(n for n in files if n.lower().endswith(MODELS))


def read(files, name):
    """files: from unpack_files. name: one of model_names."""
    try:
        reader = (Collada if name.lower().endswith(".dae") else Gltf)(files, name)
        return reader.finish()
    except DAMAGE:
        raise AssetError("%s could not be read. It may be damaged, or made by a program that writes it differently."
                         % posixpath.basename(name)) from None


# ---------------------------------------------------------------- numbers

def multiply(a, b):
    return [sum(a[r * 4 + k] * b[k * 4 + c] for k in range(3)) + (a[r * 4 + 3] if c == 3 else 0)
            for r in range(3) for c in range(4)]


def moved(m, spot):
    x, y, z = spot
    return [m[k] * x + m[k + 1] * y + m[k + 2] * z + m[k + 3] for k in (0, 4, 8)]


def _spin(axis, angle):
    x, y, z = axis
    long = math.sqrt(x * x + y * y + z * z)
    if not long:
        return SAME
    x, y, z, c, s = x / long, y / long, z / long, math.cos(angle), math.sin(angle)
    d = 1 - c
    return [x * x * d + c, x * y * d - z * s, x * z * d + y * s, 0, y * x * d + z * s, y * y * d + c, y * z * d - x * s, 0,
            z * x * d - y * s, z * y * d + x * s, z * z * d + c, 0]


def _numbers(values, amount=None):
    out = [float(v) for v in values]
    if not all(map(math.isfinite, out)) or amount is not None and len(out) != amount:
        raise ValueError
    return out


def _way(m):
    """How a matrix turns normals: the cofactors, which also work for uneven sizes."""
    a, b, c, _, d, e, f, _, g, h, i, _ = m
    out = [e * i - f * h, f * g - d * i, d * h - e * g, c * h - b * i, a * i - c * g, b * g - a * h,
           b * f - c * e, c * d - a * f, a * e - b * d]
    return out, a * out[0] + b * out[1] + c * out[2] < 0


class _Reader:
    """Collects what both formats have in common."""

    def __init__(self, files, name):
        self.files, self.name = files, name
        self.folder = posixpath.dirname(name)
        self.joints, self.materials, self.pictures, self.known = [], [], {}, {}
        self.spots, self.normals, self.uvs, self.bones, self.weights, self.triangles = [], [], [], [], [], []
        self.turn = SAME  # to y up
        self._read()

    def _picture(self, path):
        """The file name of a picture among the files, or None."""
        path = _clean(unquote(path.split("://", 1)[-1]))
        base, lower = posixpath.basename(path).lower(), {n.lower(): n for n in self.files}
        near = _clean(posixpath.join(self.folder, path)).lower()
        found = lower.get(near) or lower.get(_clean(posixpath.join(self.folder, base)).lower())
        if not found and base:
            stem = posixpath.splitext(base)[0]
            some = [n for n in self.files if n.lower().endswith(PICTURES)]
            same = [n for n in some if posixpath.basename(n).lower() == base] or \
                [n for n in some if posixpath.splitext(posixpath.basename(n).lower())[0] == stem]
            found = min(same, key=lambda n: (n.count("/"), n), default=None)
        if found:
            name = posixpath.basename(found)
            self.pictures.setdefault(name, self.files[found])
            self.known.setdefault(name, found)
            return name
        return None

    def _material(self, name, picture, color, mirror=(False, False), clamp=(False, False), both=False):
        if len(self.materials) >= MAX_MATERIALS:
            raise AssetError("This model has more than %d materials. Join some of them first." % MAX_MATERIALS)
        self.materials.append({"name": str(name or "")[:80], "picture": picture, "mirror": list(mirror),
                               "color": [min(1.0, max(0.0, c)) for c in _numbers(color, 3)],
                               "clamp": clamp, "both": both, "missing": ""})
        self.triangles.append([])
        return len(self.materials) - 1

    def _add(self, material, corners, spots, normals, uvs, skin, place):
        """corners: per corner (spot, normal or None, uv or None). skin: per spot [(joint, weight, matrix)] or None.

        place: matrix without a skin. All of it ends up in the pose of the file.
        """
        places, ways = {}, {}

        def put(spot):
            if spot not in places:
                if skin is None:
                    m, four = place, []
                else:
                    four = [f for f in skin[spot] if f[1] > 0]
                    total = sum(f[1] for f in four)
                    if total > 0:
                        m = [sum(f[2][k] * f[1] for f in four) / total for k in range(12)]
                        merged = {}
                        for joint, weight, _ in four:
                            merged[joint] = merged.get(joint, 0) + weight
                        four = sorted(merged.items(), key=lambda f: -f[1])[:4]
                    else:
                        m, four = place, []
                m = multiply(self.turn, m)
                turn, flipped = _way(m)
                places[spot] = (moved(m, spots[spot]), turn, four, flipped)
            return places[spot]

        triangles, flat = self.triangles[material], []
        for k in range(0, len(corners) - 2, 3):
            three = []
            for spot, normal, uv in corners[k:k + 3]:
                if spot < 0 or (normal is not None and normal < 0) or (uv is not None and uv < 0):
                    raise ValueError
                key = (spot, normal, uv) if normal is not None else (spot, k, uv)  # no normals: flat
                if key not in ways:
                    where, turn, four, _ = put(spot)
                    if len(self.spots) >= MAX_VERTICES:
                        raise AssetError("This model has more than {:,} points. Make it simpler first, for example with "
                                         "the Decimate modifier in Blender.".format(MAX_VERTICES))
                    ways[key] = len(self.spots)
                    self.spots.append(_numbers(where, 3))
                    way = (0, 0, 0)
                    if normal is not None:
                        x, y, z = normals[normal]
                        way = [turn[r] * x + turn[r + 1] * y + turn[r + 2] * z for r in (0, 3, 6)]
                    self.normals.append(way)
                    self.uvs.append(_numbers(uvs[uv], 2) if uv is not None else [0.0, 0.0])
                    self.bones.append([f[0] for f in four] + [0] * (4 - len(four)))
                    total = sum(f[1] for f in four)
                    self.weights.append([f[1] / total for f in four] + [0.0] * (4 - len(four)))
                    if normal is None:
                        flat.append(ways[key])
                three.append(ways[key])
            if put(corners[k][0])[3]:
                three.reverse()
            triangles.extend(three)
        fresh = set(flat)
        if fresh:
            for k in range(0, len(triangles), 3):
                if triangles[k] in fresh:
                    a, b, c = (self.spots[v] for v in triangles[k:k + 3])
                    u, v = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
                    way = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
                    for corner in triangles[k:k + 3]:
                        self.normals[corner] = way

    # ---- the end

    def finish(self):
        if not any(self.triangles):
            raise AssetError("There is no 3D shape in %s." % posixpath.basename(self.name))
        for n, way in enumerate(self.normals):
            long = math.sqrt(sum(c * c for c in way))
            self.normals[n] = [c / long for c in way] if long > 1e-20 and math.isfinite(long) else [0.0, 0.0, 1.0]
        self._both_sides()
        for material, corners in zip(self.materials, self.triangles):
            used = set(corners)
            for axis in (0, 1):
                values = [self.uvs[v][axis] for v in used]
                if material["clamp"][axis]:
                    for v in used:
                        self.uvs[v][axis] = min(1.0, max(0.0, self.uvs[v][axis]))
                elif material["mirror"][axis] and values and min(values) > -.01 and max(values) < 1.01:
                    material["mirror"][axis] = False
            for axis in (0, 1):
                if material["mirror"][axis]:  # the page makes a picture with its mirror image next to it
                    for v in used:
                        self.uvs[v][axis] /= 2
        # The game's numbers for texture places are small: keep them near 0.
        for corners in self.triangles:
            for axis in (0, 1):
                low = min((self.uvs[v][axis] for v in corners), default=0)
                if abs(low) > 8:
                    for v in set(corners):
                        self.uvs[v][axis] -= math.floor(low)
        keep = [n for n, corners in enumerate(self.triangles) if corners]
        join = lambda rows: [v for row in rows for v in row]
        return {"joints": self.joints, "spots": join(self.spots), "normals": join(self.normals), "uvs": join(self.uvs),
                "bones": join(self.bones), "weights": join(self.weights),
                "triangles": [self.triangles[n] for n in keep],
                "materials": [{key: self.materials[n][key] for key in ("name", "picture", "mirror", "color", "missing")}
                              for n in keep],
                "pictures": self.pictures, "sets": self._sets()}

    def _both_sides(self):
        """The game draws only the front. Open surfaces that are seen from both sides get a back."""
        for number, material in enumerate(self.materials):
            corners = self.triangles[number]
            if not material["both"] or not corners:
                continue
            first, edges, above = {}, {}, {}
            spot = {v: first.setdefault(tuple(round(c, 6) for c in self.spots[v]), v) for v in set(corners)}

            def top(v):
                while above.get(v, v) != v:
                    v = above[v] = above.get(above[v], above[v])
                return v
            for k in range(0, len(corners), 3):
                three = [spot[v] for v in corners[k:k + 3]]
                for a, b in zip(three, three[1:] + three[:1]):
                    edges[min(a, b), max(a, b)] = edges.get((min(a, b), max(a, b)), 0) + 1
                    above[top(a)] = top(b)
            loose = {top(edge[0]) for edge, count in edges.items() if count == 1}
            backs, extra = {}, []
            for k in range(0, len(corners), 3):
                if top(spot[corners[k]]) in loose:
                    for v in reversed(corners[k:k + 3]):
                        if v not in backs:
                            if len(self.spots) >= MAX_VERTICES:
                                return
                            backs[v] = len(self.spots)
                            for rows in (self.spots, self.uvs, self.bones, self.weights):
                                rows.append(list(rows[v]))
                            self.normals.append([-c for c in self.normals[v]])
                        extra.append(backs[v])
            corners.extend(extra)

    def _sets(self):
        """Folders that have pictures with the names of ours."""
        found = {}
        for path, data in self.files.items():
            name, folder = posixpath.basename(path), posixpath.dirname(path)
            for own, home in self.known.items():
                if name.lower() == own.lower() and folder != posixpath.dirname(home):
                    found.setdefault(folder, {})[own] = data
        return [{"name": posixpath.basename(folder)[:40] or "Other", "pictures": some}
                for folder, some in sorted(found.items())][:12]


# ---------------------------------------------------------------- COLLADA

class Collada(_Reader):
    def _read(self):
        data = self.files[self.name]
        # Tricks with entities can make a small file huge. No exporter needs them.
        if re.search(rb"<!\s*(DOCTYPE|ENTITY)", data, re.I) or b"\0" in data[:200]:
            raise AssetError("This .dae file has a form the tool does not read.")
        try:
            root = ElementTree.fromstring(data)
        except (ElementTree.ParseError, LookupError):
            raise ValueError from None
        self.ids, self.texts = {}, {}
        for node in root.iter():
            if isinstance(node.tag, str):
                node.tag = node.tag.rsplit("}", 1)[-1]
            if node.get("id"):
                self.ids.setdefault(node.get("id"), node)
        axis = (root.findtext("asset/up_axis") or "Y_UP").strip()
        self.turn = {"Z_UP": [1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0], "X_UP": [0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0]}.get(axis, SAME)
        scene = self._to(root.find("scene/instance_visual_scene"))
        if scene is None:
            scene = root.find("library_visual_scenes/visual_scene")
        self.places, self.numbers, uses = {}, {}, []
        for node in scene.findall("node"):
            self._walk(node, SAME, -1, uses, 0)
        self.made = {}
        for node, instance, place, joint in uses:
            if instance.tag == "instance_geometry":
                self._geometry(self._to(instance), instance, None, place, joint)
            else:
                self._controller(self._to(instance), instance, place, joint)

    def _to(self, node, key="url"):
        return self.ids.get((node.get(key) or "").lstrip("#")) if node is not None else None

    def _walk(self, node, above, parent, uses, depth):
        if depth > 300:
            raise ValueError
        m = above
        for step in node:
            if step.tag in ("matrix", "translate", "rotate", "scale"):
                v = _numbers((step.text or "").split())
                if step.tag == "matrix":
                    m = multiply(m, v[:12]) if len(v) == 16 else self._bad()
                elif step.tag == "translate":
                    m = multiply(m, [1, 0, 0, v[0], 0, 1, 0, v[1], 0, 0, 1, v[2]])
                elif step.tag == "rotate":
                    m = multiply(m, _spin(v[:3], math.radians(v[3])))
                else:
                    m = multiply(m, [v[0], 0, 0, 0, 0, v[1], 0, 0, 0, 0, v[2], 0])
        self.places[id(node)] = m
        if node.get("type") == "JOINT":
            if len(self.joints) >= MAX_JOINTS:
                raise AssetError("This model has too many joints.")
            self.numbers[id(node)] = len(self.joints)
            self.joints.append({"name": (node.get("name") or node.get("sid") or node.get("id") or "")[:80], "parent": parent,
                                "place": _numbers(moved(multiply(self.turn, m), (0, 0, 0)), 3)})
            parent = len(self.joints) - 1
        for step in node:
            if step.tag in ("instance_geometry", "instance_controller"):
                uses.append((node, step, m, parent))
            elif step.tag == "node":
                self._walk(step, m, parent, uses, depth + 1)
            elif step.tag == "instance_node" and self._to(step) is not None:
                self._walk(self._to(step), m, parent, uses, depth + 1)

    @staticmethod
    def _bad():
        raise ValueError

    def _floats(self, source, size):
        """The rows of a <source>, cut to a size."""
        key = id(source), size
        if key not in self.texts:
            values = _numbers((source.findtext("float_array") or "").split())
            reach = source.find("technique_common/accessor")
            step = int(reach.get("stride") or 1) if reach is not None else size
            first = int(reach.get("offset") or 0) if reach is not None else 0
            if step < size or first < 0:
                raise ValueError
            self.texts[key] = [values[k:k + size] for k in range(first, len(values) - size + 1, step)]
        return self.texts[key]

    def _controller(self, control, instance, place, joint, depth=0):
        skin = control.find("skin") if control is not None else None
        if skin is None:
            morph = control.find("morph") if control is not None else None
            if morph is not None:  # expressions: the plain shape
                self._geometry(self._to(morph, "source"), instance, None, place, joint)
            return
        shape = self._to(skin, "source")
        if shape is not None and shape.tag == "controller":
            shape = self._to(shape.find("morph"), "source")
        text = skin.findtext("bind_shape_matrix")
        bind = _numbers(text.split(), 16)[:12] if text and text.strip() else SAME
        inputs = {i.get("semantic"): self._to(i, "source") for i in skin.findall("joints/input")}
        names = inputs["JOINT"].findtext("Name_array") or inputs["JOINT"].findtext("IDREF_array") or ""
        above = [self._to(s) if s.text is None else self.ids.get(s.text.strip().lstrip("#")) for s in instance.findall("skeleton")]
        nodes = {}
        for top in [a for a in above if a is not None] + [n for n in self.ids.values() if n.tag == "node"]:
            for node in top.iter("node"):
                if id(node) in self.numbers:
                    for key in ("id", "sid", "name"):
                        if node.get(key):
                            nodes.setdefault((key, node.get(key)), node)
        own, binds = [], self._floats(inputs["INV_BIND_MATRIX"], 16)
        for name, back in zip(names.split(), binds):
            node = nodes.get(("sid", name)) or nodes.get(("id", name)) or nodes.get(("name", name))
            if node is None:
                own.append(None)
            else:
                own.append((self.numbers[id(node)], multiply(self.places[id(node)], multiply(back[:12], bind))))
        table = skin.find("vertex_weights")
        spot = {i.get("semantic"): (int(i.get("offset")), self._to(i, "source")) for i in table.findall("input")}
        step = max(int(i.get("offset")) for i in table.findall("input")) + 1
        sizes = [int(v) for v in table.findtext("vcount").split()]
        pairs = [int(v) for v in table.findtext("v").split()]
        amounts = [w[0] for w in self._floats(spot["WEIGHT"][1], 1)]
        joints, weights, at, rows = spot["JOINT"][0], spot["WEIGHT"][0], 0, []
        if step < 1 or min(joints, weights) < 0:
            raise ValueError
        for size in sizes:
            row = []
            for _ in range(size):
                number = pairs[at + joints]
                if number >= 0 and own[number]:
                    row.append((own[number][0], amounts[pairs[at + weights]], own[number][1]))
                at += step
            rows.append(row)
        self._geometry(shape, instance, rows, multiply(place, bind), joint)

    def _geometry(self, shape, instance, skin, place, joint):
        mesh = shape.find("mesh") if shape is not None else None
        if mesh is None:
            return
        bound = {i.get("symbol"): i.get("target") for i in instance.iter("instance_material")}
        for some in mesh:
            if some.tag not in ("triangles", "polylist", "polygons", "tristrips", "trifans"):
                continue
            offsets, sources = {}, {}
            for i in sorted(some.findall("input"), key=lambda i: int(i.get("set") or 0)):
                kind, source = i.get("semantic"), self._to(i, "source")
                if kind == "VERTEX":
                    for inner in source.findall("input"):
                        offsets.setdefault(inner.get("semantic"), int(i.get("offset")))
                        sources.setdefault(inner.get("semantic"), self._to(inner, "source"))
                elif kind in ("NORMAL", "TEXCOORD") and kind not in sources:
                    offsets[kind], sources[kind] = int(i.get("offset")), source
            step = max(int(i.get("offset")) for i in some.findall("input")) + 1
            spots = self._floats(sources["POSITION"], 3)
            normals = self._floats(sources["NORMAL"], 3) if "NORMAL" in sources else None
            uvs = [[u, 1 - v] for u, v in self._floats(sources["TEXCOORD"], 2)] if "TEXCOORD" in sources else None
            a, b, c = (offsets.get(k, -1) for k in ("POSITION", "NORMAL", "TEXCOORD"))
            corners = []
            lists = [[int(v) for v in (p.text or "").split()] for p in some.findall("p")]
            lists += [[int(v) for v in (p.text or "").split()] for p in some.findall("ph/p")]
            if some.tag == "polylist":
                sizes, at = [int(v) for v in (some.findtext("vcount") or "").split()], 0
                flat, lists = lists[0] if lists else [], []
                for size in sizes:
                    lists.append(flat[at:at + size * step])
                    at += size * step
            for flat in lists:
                own = [(flat[k + a], flat[k + b] if normals else None, flat[k + c] if uvs else None)
                       for k in range(0, len(flat) - step + 1, step)]
                if some.tag == "triangles":
                    corners += own[:len(own) // 3 * 3]
                elif some.tag == "tristrips":
                    for k in range(len(own) - 2):
                        corners += [own[k], own[k + 1], own[k + 2]] if k % 2 == 0 else [own[k + 1], own[k], own[k + 2]]
                else:
                    for k in range(1, len(own) - 1):
                        corners += [own[0], own[k], own[k + 1]]
            if corners:
                target = bound.get(some.get("material")) or some.get("material") or ""
                rows = skin
                if rows is None and joint >= 0:  # hangs on a joint
                    rows = [[(joint, 1.0, place)]] * len(spots)
                self._add(self._look(target.lstrip("#")), corners, spots, normals, uvs, rows, place)

    def _look(self, ident):
        if ident in self.made:
            return self.made[ident]
        material = self.ids.get(ident)
        effect = self._to(material.find("instance_effect")) if material is not None else None
        name = material.get("name") or ident if material is not None else ident
        picture, color, both, missing, wraps = None, [.8, .8, .8], False, "", ["", ""]
        if effect is not None:
            both = any((n.text or "").strip() == "1" for n in effect.iter("double_sided"))
            both = both or any((n.text or "").strip() == "1" for n in material.iter("double_sided"))
            params = {p.get("sid"): p for p in effect.iter("newparam")}
            diffuse = next(effect.iter("diffuse"), None)
            found = diffuse.find("texture") if diffuse is not None else None
            if found is not None:
                ref, color = found.get("texture"), [1, 1, 1]
                for _ in range(3):
                    param = params.get(ref)
                    if param is None:
                        break
                    sampler = param.find("sampler2D")
                    if sampler is not None:
                        wraps = [(sampler.findtext(w) or "").strip() for w in ("wrap_s", "wrap_t")]
                    ref = (param.findtext("sampler2D/source") or param.findtext("surface/init_from") or "").strip()
                    instance = param.find("sampler2D/instance_image")
                    if instance is not None:
                        ref = (instance.get("url") or "").lstrip("#")
                image = self.ids.get(ref)
                path = (image.findtext("init_from") or image.findtext("init_from/ref") or "").strip() if image is not None else ref or ""
                picture = self._picture(path) if path else None
                missing = "" if picture else posixpath.basename(_clean(unquote(path)))[:80] or "?"
            elif diffuse is not None and diffuse.find("color") is not None:
                color = _numbers(diffuse.findtext("color").split()[:3], 3)
        number = self._material(name, picture, color, [w == "MIRROR" for w in wraps], [w in ("CLAMP", "BORDER") for w in wraps], both)
        self.materials[number]["missing"] = missing
        self.made[ident] = number
        return number


# ---------------------------------------------------------------- glTF

KINDS = {5120: ("b", 127), 5121: ("B", 255), 5122: ("h", 32767), 5123: ("H", 65535), 5125: ("I", 1), 5126: ("f", 1)}
WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
HINTS = {"KHR_draco_mesh_compression": "Draco compression", "EXT_meshopt_compression": "mesh compression",
         "KHR_mesh_quantization": ""}


class Gltf(_Reader):
    def _read(self):
        data, self.bin = self.files[self.name], None
        if data[:4] == b"glTF":
            version, _ = struct.unpack_from("<2I", data, 4)
            if version != 2:
                raise AssetError("This .glb file has an old format. Export it as glTF 2.0.")
            at, text = 12, None
            while at + 8 <= len(data):
                size, kind = struct.unpack_from("<2I", data, at)
                if kind == 0x4E4F534A and text is None:
                    text = data[at + 8:at + 8 + size]
                elif kind == 0x004E4942 and self.bin is None:
                    self.bin = data[at + 8:at + 8 + size]
                at += 8 + size + -size % 4
            data = text
        self.d = d = json.loads(data.decode("utf-8-sig"))
        for name in d.get("extensionsRequired", []):
            if HINTS.get(name, name):
                raise AssetError("This file uses %s, which the tool does not read. Export it again without it."
                                 % HINTS.get(name, name)[:80])
        self.buffers, self.lists, self.made = {}, {}, {}
        nodes = d["nodes"]
        self.places, parents = [None] * len(nodes), {}
        for n, node in enumerate(nodes):
            for child in node.get("children", []):
                parents[child] = n
        for n in range(len(nodes)):
            self._place(n, parents, 0)
        order = {j for skin in d.get("skins", []) for j in skin["joints"]}
        self.numbers = {}
        if len(order) > MAX_JOINTS:
            raise AssetError("This model has too many joints.")

        def number(n):
            """Joints get their numbers after their parents."""
            if n in self.numbers:
                return self.numbers[n]
            above = parents.get(n)
            while above is not None and above not in order:
                above = parents.get(above)
            parent = -1 if above is None else number(above)
            self.numbers[n] = len(self.joints)
            self.joints.append({"name": str(nodes[n].get("name") or "joint%d" % n)[:80], "parent": parent,
                                "place": _numbers([self.places[n][k] for k in (3, 7, 11)], 3)})
            return self.numbers[n]
        for n in sorted(order):
            number(n)
        scene = d.get("scenes", [{}])[d.get("scene", 0)].get("nodes") if d.get("scenes") else None
        shown, ahead = set(), list(scene if scene is not None else range(len(nodes)))
        while ahead:
            n = ahead.pop()
            if n not in shown:
                shown.add(n)
                ahead += nodes[n].get("children", [])
        for n in sorted(shown):
            if "mesh" in nodes[n]:
                self._mesh(nodes[n], n, parents)

    def _place(self, n, parents, depth):
        if self.places[n] is None:
            if depth > 300:
                raise ValueError
            node = self.d["nodes"][n]
            if "matrix" in node:
                v = _numbers(node["matrix"], 16)
                own = [v[c * 4 + r] for r in range(3) for c in range(4)]
            else:
                x, y, z, w = _numbers(node.get("rotation", (0, 0, 0, 1)), 4)
                s, t = _numbers(node.get("scale", (1, 1, 1)), 3), _numbers(node.get("translation", (0, 0, 0)), 3)
                own = [(1 - 2 * (y * y + z * z)) * s[0], 2 * (x * y - z * w) * s[1], 2 * (x * z + y * w) * s[2], t[0],
                       2 * (x * y + z * w) * s[0], (1 - 2 * (x * x + z * z)) * s[1], 2 * (y * z - x * w) * s[2], t[1],
                       2 * (x * z - y * w) * s[0], 2 * (y * z + x * w) * s[1], (1 - 2 * (x * x + y * y)) * s[2], t[2]]
            self.places[n] = multiply(self._place(parents[n], parents, depth + 1), own) if n in parents else own
        return self.places[n]

    def _uri(self, uri):
        """(bytes or None, file name) of a link."""
        if uri.startswith("data:"):
            try:
                return base64.b64decode(uri.split(",", 1)[1]), ""
            except binascii.Error:
                raise ValueError from None
        path = _clean(posixpath.join(self.folder, unquote(uri))).lower()
        found = next((n for n in self.files if n.lower() == path), None) or \
            next((n for n in self.files if posixpath.basename(n).lower() == posixpath.basename(path)), None)
        return (self.files[found] if found else None), posixpath.basename(path)

    def _view(self, number):
        view = self.d["bufferViews"][number]
        which = view["buffer"]
        if which not in self.buffers:
            uri = self.d["buffers"][which].get("uri")
            data, name = self._uri(uri) if uri else (self.bin, "")
            if data is None:
                raise AssetError("The file %s belongs to this model. Choose both together." % (name[:80] or "with its data"))
            self.buffers[which] = data
        start = view.get("byteOffset", 0)
        if start < 0 or view["byteLength"] < 0:
            raise ValueError
        return self.buffers[which][start:start + view["byteLength"]], view.get("byteStride")

    def _rows(self, number):
        """The rows of an accessor."""
        if number not in self.lists:
            a = self.d["accessors"][number]
            if "sparse" in a or "bufferView" not in a:
                raise AssetError("This file saves its shapes in a rare way (sparse). Export it again with other settings.")
            kind, most = KINDS[a["componentType"]]
            width, (data, step) = WIDTHS[a["type"]], self._view(a["bufferView"])
            form = struct.Struct("<%d%s" % (width, kind))
            step, start, count = step or form.size, a.get("byteOffset", 0), a["count"]
            if count > MAX_VERTICES * 12:
                raise AssetError("This model has more than {:,} points. Make it simpler first, for example with "
                                 "the Decimate modifier in Blender.".format(MAX_VERTICES))
            if step < form.size or start < 0 or count < 0:
                raise ValueError
            rows = [form.unpack_from(data, start + n * step) for n in range(count)]
            if a.get("normalized") and kind != "f":
                rows = [[max(v / most, -1) for v in row] for row in rows]
            self.lists[number] = rows
        return self.lists[number]

    def _mesh(self, node, number, parents):
        skin, place, own = None, self.places[number], None
        if "skin" in node:
            skin = self.d["skins"][node["skin"]]
            backs = self._rows(skin["inverseBindMatrices"]) if "inverseBindMatrices" in skin else None
            own = []
            for k, joint in enumerate(skin["joints"]):
                back = [backs[k][c * 4 + r] for r in range(3) for c in range(4)] if backs else SAME
                own.append((self.numbers[joint], multiply(self.places[joint], back)))
        above = number
        while above is not None and above not in self.numbers:
            above = parents.get(above)
        for some in self.d["meshes"][node["mesh"]]["primitives"]:
            mode, a = some.get("mode", 4), some["attributes"]
            if mode not in (4, 5, 6) or "POSITION" not in a:
                continue
            if "KHR_draco_mesh_compression" in some.get("extensions", {}):
                raise AssetError("This file uses Draco compression, which the tool does not read. Export it again without it.")
            spots = self._rows(a["POSITION"])
            normals = self._rows(a["NORMAL"]) if "NORMAL" in a else None
            order = [r[0] for r in self._rows(some["indices"])] if "indices" in some else list(range(len(spots)))
            if mode == 5:
                order = [v for k in range(len(order) - 2) for v in
                         (order[k:k + 3] if k % 2 == 0 else (order[k + 1], order[k], order[k + 2]))]
            elif mode == 6:
                order = [v for k in range(1, len(order) - 1) for v in (order[0], order[k], order[k + 1])]
            material, layer, change = self._look(some.get("material"))
            uvs = self._rows(a["TEXCOORD_%d" % layer]) if "TEXCOORD_%d" % layer in a else None
            if uvs and change:
                (sx, sy), (ox, oy), r = change
                c, s = math.cos(r), math.sin(r)
                uvs = [(u * sx * c + v * sy * s + ox, v * sy * c - u * sx * s + oy) for u, v in uvs]
            rows = None
            if own and "JOINTS_0" in a:
                sets = [(self._rows(a["JOINTS_%d" % n]), self._rows(a["WEIGHTS_%d" % n])) for n in (0, 1) if "JOINTS_%d" % n in a]
                rows = [[(own[j][0], w, own[j][1]) for joints, weights in sets for j, w in zip(joints[v], weights[v]) if w > 0]
                        for v in range(len(spots))]
            elif above is not None:
                rows = [[(self.numbers[above], 1.0, place)]] * len(spots)
            corners = [(v, v if normals else None, v if uvs else None) for v in order[:len(order) // 3 * 3]]
            self._add(material, corners, spots, normals, uvs, rows, place)

    def _look(self, number):
        """(material, number of its texture places, change of them)."""
        if number not in self.made:
            m = self.d["materials"][number] if number is not None else {}
            basic = m.get("pbrMetallicRoughness", {})
            old = m.get("extensions", {}).get("KHR_materials_pbrSpecularGlossiness", {})
            info = basic.get("baseColorTexture") or old.get("diffuseTexture") or m.get("emissiveTexture")
            color = (basic.get("baseColorFactor") or old.get("diffuseFactor") or [1, 1, 1])[:3]
            color = [max(0.0, c) ** (1 / 2.2) for c in _numbers(color, 3)]  # the file has linear light
            picture, missing, wraps, layer, change = None, "", (10497, 10497), 0, None
            if info:
                layer = int(info.get("texCoord", 0))
                turn = info.get("extensions", {}).get("KHR_texture_transform")
                if turn:
                    layer = int(turn.get("texCoord", layer))
                    change = (_numbers(turn.get("scale", (1, 1)), 2), _numbers(turn.get("offset", (0, 0)), 2),
                              _numbers([turn.get("rotation", 0)])[0])
                sampled = self.d["textures"][info["index"]]
                sampler = self.d["samplers"][sampled["sampler"]] if "sampler" in sampled else {}
                wraps = sampler.get("wrapS", 10497), sampler.get("wrapT", 10497)
                source = sampled.get("source", sampled.get("extensions", {}).get("EXT_texture_webp", {}).get("source"))
                picture = self._image(source) if source is not None else None
                if not picture:
                    missing = str(self.d["images"][source].get("uri") or "?")[:80] if source is not None else "?"
            made = self._material(m.get("name"), picture, color, [w == 33648 for w in wraps], [w == 33071 for w in wraps],
                                  m.get("doubleSided", False) is True)
            self.materials[made]["missing"] = missing
            self.made[number] = made, layer, change
        return self.made[number]

    def _image(self, number):
        image = self.d["images"][number]
        if "uri" in image and not image["uri"].startswith("data:"):
            return self._picture(image["uri"])
        data = self._view(image["bufferView"])[0] if "bufferView" in image else self._uri(image["uri"])[0]
        kind = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp"}
        end = next((e for start, e in kind.items() if data.startswith(start)), ".png")
        name = re.sub(r"[^\w .-]", "_", str(image.get("name") or ""))[:60] or "picture%d" % number
        name = posixpath.splitext(name)[0] + "_%d%s" % (number, end)
        self.pictures[name] = data
        return name
