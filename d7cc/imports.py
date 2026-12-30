"""Imported models: which joint is which, the fit to a body of the game, and the folder they are kept in.

An imported model is a Source like the game's own ones, so all of it or single pieces can be added to
a character. It has no face or hair of its own: every piece counts as body.
"""
import base64
import json
import math
import re
import shutil
import struct
import types
from array import array

from . import looks
from .archive import DAMAGE, AssetError
from .model import Mesh
from .texture import Texture, write_bc1

SPINE = ("Root_M", "Spine1_M", "Chest_M", "Neck_M", "Head_M")
LIMBS = (("Scapula", "Shoulder", "Elbow", "Wrist"), ("Hip", "Knee", "Ankle", "Toes"))
JOINTS = SPINE + tuple("%s_%s" % (name, side) for side in "RL" for limb in LIMBS for name in limb)  # app.js has names
FINGERS = tuple("%sFinger%d_%s" % (name, n, side) for side in "RL"
                for name in ("Thumb", "Index", "Middle", "Ring", "Pinky") for n in (1, 2, 3))
FACINGS = (0, 90, 180, 270)
MAX_IMPORTS, MAX_SETS = 200, 13
SIDES = tuple(1 << n for n in range(3, 13))  # of textures
HEIGHT = 1.35  # of a usual character

WORDS = {"Scapula": ("clavicle", "collar", "collarbone", "scapula"),
         "Shoulder": ("upperarm", "uparm", "armupper", "bicep"),
         "Elbow": ("forearm", "lowerarm", "lowarm", "loarm", "armlower", "elbow"), "Wrist": ("hand", "wrist"),
         "Hip": ("upleg", "upperleg", "thigh", "legupper", "hip"), "Knee": ("lowerleg", "lowleg", "leglower", "calf", "shin", "knee"),
         "Ankle": ("foot", "ankle"), "Toes": ("toe", "toes", "toebase", "ball"),
         "Root_M": ("hips", "hip", "pelvis"), "Neck_M": ("neck",), "Head_M": ("head",)}


# ---------------------------------------------------------------- which joint is which

def _plain(name):
    """(word, side) of a joint name: "mixamorig:LeftForeArm" -> ("forearm", "L")."""
    name = re.sub(r"^.*:|^(ValveBiped\.)?Bip\d* ?|^mixamorig\d*|^(DEF|ORG|MCH)-|^J_Bip_", "", name)
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)
    side, rest = "", []
    for word in (w.lower() for w in words):
        if word in ("l", "left", "r", "right") and not side:
            side = word[0].upper()
        elif word not in ("m", "c", "bip", "bone", "jnt", "joint", "def"):
            rest.append(word)
    return "".join(rest), side


def _by_name(joints):
    found, spines, plain = {}, [], [_plain(j["name"]) for j in joints]
    have = {(re.sub(r"\d+$", "", word), side) for word, side in plain}
    for n, (word, side) in enumerate(plain):
        base = re.sub(r"\d+$", "", word)
        finger = re.fullmatch(r"(?:hand|f)?(thumb|index|middle|ring|pinky|little)(?:finger)?"
                              r"(?:0?([123])|(proximal|intermediate|distal))?(?:[0l])*", word)
        if side and finger and (finger[2] or finger[3]):
            number = int(finger[2] or 1 + ("proximal", "intermediate", "distal").index(finger[3]))
            name = {"little": "Pinky"}.get(finger[1], finger[1].capitalize())
            found.setdefault("%sFinger%d_%s" % (name, number, side), n)
            continue
        for joint, words in WORDS.items():
            if joint.endswith("_M") != (not side):
                continue
            if base in words:
                found.setdefault(joint if joint.endswith("_M") else "%s_%s" % (joint, side), n)
                break
        else:
            if side and base == "shoulder":
                both = any((w, side) in have for w in WORDS["Shoulder"] + ("arm",))
                found.setdefault("%s_%s" % ("Scapula" if both else "Shoulder", side), n)
            elif side and base == "arm":
                found.setdefault("Shoulder_" + side, n)
            elif side and base == "leg":
                both = any((w, side) in have for w in WORDS["Hip"])
                found.setdefault("%s_%s" % ("Knee" if both else "Hip", side), n)
            elif not side and base in ("spine", "chest", "upperchest", "torso", "abdomen", "waist"):
                spines.append(n)
    spines = [n for n in spines if n not in found.values()]
    if spines:
        found["Chest_M"] = spines[-1]
        if len(spines) > 1:
            found["Spine1_M"] = spines[0]
    return found


def _by_shape(joints, places, used):
    """From where the joints are. used: joints that move something."""
    found, up = {}, lambda n: joints[n]["parent"]

    def line(n):
        out = [n]
        while up(out[-1]) >= 0:
            out.append(up(out[-1]))
        return out[::-1]
    alive = sorted({a for n in used for a in line(n)})
    if len(alive) < 5:
        return found
    tall = max(places[n][1] for n in alive) - min(places[n][1] for n in alive)
    sides = {"R": [n for n in alive if places[n][0] < -.01 * tall], "L": [n for n in alive if places[n][0] > .01 * tall]}
    if not tall or not all(sides.values()):
        return found

    def pair(best):
        """The way to the outermost joint of both sides, from where they part."""
        ends = {side: line(max(some, key=best)) for side, some in sides.items()}
        same = 0
        while same < min(map(len, ends.values())) and ends["R"][same] == ends["L"][same]:
            same += 1
        return (ends["R"][same - 1] if same else None), {side: way[same:] for side, way in ends.items()}
    root, legs = pair(lambda n: -places[n][1])
    chest, arms = pair(lambda n: abs(places[n][0]) + .2 * places[n][1])
    for side in "RL":
        leg, arm = legs[side], arms[side]
        if len(leg) > 3 and places[leg[-2]][1] - places[leg[-1]][1] < .08 * tall:
            found["Toes_" + side] = leg[-1]
            leg = leg[:-1]
        if len(leg) >= 3:
            half = (places[leg[0]][1] + places[leg[-1]][1]) / 2
            found.update({"Hip_" + side: leg[0], "Ankle_" + side: leg[-1],
                          "Knee_" + side: min(leg[1:-1], key=lambda n: abs(places[n][1] - half))})
        names = ("Shoulder", "Elbow", "Wrist") if len(arm) == 3 else ("Scapula", "Shoulder", "Elbow", "Wrist")
        if len(arm) >= 3:
            found.update({"%s_%s" % (name, side): n for name, n in zip(names, arm)})
    if root is not None:
        found["Root_M"] = root
    if chest is not None and chest != root:
        found["Chest_M"] = chest
        between = [n for n in line(chest) if root in line(n) and n not in (root, chest)]
        if between:
            found["Spine1_M"] = between[0]
        middle = [n for n in alive if chest in line(n) and n != chest and abs(places[n][0]) < .05 * tall
                  and n not in arms["R"] + arms["L"]]
        if middle:
            way = line(max(middle, key=lambda n: places[n][1]))
            way = way[way.index(chest) + 1:]
            found.update({"Neck_M": way[0], "Head_M": way[1]} if len(way) > 1 else {"Head_M": way[0]})
    return found


def _faced(spot, facing):
    x, y, z = spot
    return {0: (x, y, z), 90: (-z, y, x), 180: (-x, y, -z), 270: (z, y, -x)}[facing]


def match(joints, used):
    """(which joint is which, which way the model looks): a first guess, to be corrected by hand."""
    if not joints:
        return {}, 0
    named, facing = _by_name(joints), 0
    across = {side: [joints[n]["place"] for name, n in named.items() if name.endswith("_" + side)] for side in "RL"}
    if all(across.values()):
        gap = [sum(p[k] for p in across["L"]) / len(across["L"]) - sum(p[k] for p in across["R"]) / len(across["R"])
               for k in (0, 2)]
        facing = max(FACINGS, key=lambda f: _faced((gap[0], 0, gap[1]), f)[0])
    shaped = _by_shape(joints, [_faced(j["place"], facing) for j in joints], used)
    if ("Root_M" not in named or "Head_M" not in named) and {"Root_M", "Head_M"} <= set(shaped):
        # Some name the whole line from the hips to the head "spine".
        named = {name: n for name, n in named.items() if name not in SPINE}
    taken = set(named.values())
    for name, n in shaped.items():
        if name not in named and n not in taken:
            named[name] = n
            taken.add(n)
    return named, facing


# ---------------------------------------------------------------- the fit

def _sub(a, b):
    return [p - q for p, q in zip(a, b)]


def _dot(a, b):
    return sum(p * q for p, q in zip(a, b))


def _towards(a, b):
    """The shortest turn from one direction to another, as three rows."""
    x, y, z = a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]
    c = _dot(a, b)
    if c < -.9999:  # the opposite way: half a turn around anything that is square to it
        side = looks._unit([a[1], -a[0], 0] if abs(a[2]) < .9 else [0, a[2], -a[1]])
        return [[2 * side[r] * side[k] - (r == k) for k in range(3)] for r in range(3)]
    d = 1 / (1 + c)
    return [[c + x * x * d, x * y * d - z, x * z * d + y], [x * y * d + z, c + y * y * d, y * z * d - x],
            [x * z * d - y, y * z * d + x, c + z * z * d]]


SAME = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


class _Bone:
    """Moves what hangs on one joint: from the imported skeleton to the game's."""

    def __init__(self, start, end, goal, goal_end, size, rigid):
        self.start, self.goal, self.size, self.turn = start, goal, size, SAME
        self.way = None
        if end and goal_end:
            way, to = _sub(end, start), _sub(goal_end, goal)
            long, reach = math.sqrt(_dot(way, way)) * size, math.sqrt(_dot(to, to))
            if long > .004 and reach > .004:
                way, to = looks._unit(way), looks._unit(to)
                if not rigid:
                    self.turn = _towards(way, to)
                # Along the bone everything is stretched, so that the next joint lands on its place.
                self.way, self.to, self.long, self.more = way, to, long, reach - long
        self.sole = None  # factor for the height below the joint
        self.wide = 1  # factor for the width

    def spot(self, v):
        off = [c * self.size for c in _sub(v, self.start)]
        off[0] *= self.wide
        if self.sole and off[1] < 0:
            off[1] *= self.sole
        out = [_dot(row, off) for row in self.turn]
        if self.way:
            along = _dot(off, self.way)
            share = min(1, max(0, along / self.long))
            straight = [_dot(row, self.way) for row in self.turn]  # differs from "to" only for the spine
            out = [o + (t - s) * share * self.long + t * share * self.more for o, t, s in zip(out, self.to, straight)]
        return [g + o for g, o in zip(self.goal, out)]

    def normal(self, n):
        return [_dot(row, n) for row in self.turn]


def _follows(name, have):
    """The next joint down the same bone, among those we have."""
    if name in SPINE:
        return next((n for n in SPINE[SPINE.index(name) + 1:] if n in have), None)
    base, side = name.rsplit("_", 1)
    if base in ("Ankle", "Toes"):
        return None
    if base == "Wrist":
        return next((n + side for n in ("MiddleFinger1_", "IndexFinger1_") if n + side in have), None)
    if "Finger" in base:
        after = "%s%d_%s" % (base[:-1], int(base[-1]) + 1, side)
        return after if after in have else None
    limb = next(l for l in LIMBS if base in l)
    return next((n + "_" + side for n in limb[limb.index(base) + 1:] if n + "_" + side in have), None)


class ImportedModel:
    """Looks like a Model to looks.py, as far as that needs."""

    def __init__(self, data, pictures):
        self.data, self.pictures = data, pictures
        self.head, self.joints, self.joint_names, self.joint_parents = None, {}, [], {}
        self.materials = [{"params": [(10, b"", name.encode())]} for name in pictures]
        count = len(data["spots"]) // 3
        facing = data["facing"]
        spots, normals = data["spots"], data["normals"]
        self.places = [_faced(j["place"], facing) for j in data["joints"]]
        turned = lambda values: array("f", [c for k in range(0, count * 3, 3) for c in _faced(values[k:k + 3], facing)])
        self.streams = [turned(spots).tobytes(), b"", turned(normals).tobytes(),
                        struct.pack("<%de" % (count * 2), *data["uvs"]), bytes(count * 8), bytes(count * 4)]
        self.meshes = [Mesh(self.streams, [], b"", 0x3B)]
        self.indices, self.draws = [array("I")], []
        for number, corners in enumerate(data["triangles"]):
            self.draws.append((number, 0, number, len(corners), len(self.indices[0])))
            self.indices[0].extend(corners)
        self.mesh_draws = [(0, len(self.draws))]
        self.box = [f(self.streams_axis(1)) for f in (min, max)]

    def streams_axis(self, k):
        return array("f", self.streams[0])[k::3]

    def texture_of(self, material):
        return self.pictures[material]

    def shaped_names(self):
        return []

    def _bones(self, target):
        """({imported joint: (_Bone, number of the game's joint)}, the one for everything else)."""
        goal = {name: list(looks._invert(bind)[12:15]) for name, (_, _, bind) in target.joints.items()}
        have = {name: n for name, n in self.data["map"].items() if name in goal and n < len(self.places)}
        place = {name: list(self.places[n]) for name, n in have.items()}
        main = "Root_M" if "Root_M" in goal else target.joint_names[0]
        size, middle = 0, lambda names, where: [sum(where[n][k] for n in names) / len(names) for k in range(3)]
        for top, low in (("Head_M", "Ankle"), ("Chest_M", "Ankle"), ("Head_M", "Hip"), ("Chest_M", "Hip")):
            lows = [n for n in (low + "_R", low + "_L") if n in have]
            if top in have and lows and not size:
                gap = math.dist(place[top], middle(lows, place))
                size = math.dist(goal[top], middle(lows, goal)) / gap if gap > 1e-9 else 0
        if not size:
            # Nothing to go by: as large as a usual character, on the ground.
            low = self.box[0]
            across = max(max(self.streams_axis(k)) - min(self.streams_axis(k)) for k in range(3))
            size = HEIGHT / (across or 1)
            bone = _Bone([0, low, 0], None, [0, 0, 0], None, size, True)
            return self._others({n: (bone, target.joints[name][0]) for name, n in have.items()}, (bone, target.joints[main][0]))
        hips = [n for n in ("Hip_R", "Hip_L") if n in have]
        if "Root_M" in have and hips:
            # The hips decide where the middle is. Skeletons put their first joint anywhere.
            off = _sub(goal["Root_M"], middle(hips, goal))
            place["Root_M"] = [h + o / size for h, o in zip(middle(hips, place), off)]
        soles, out = {}, {}
        for name, n in have.items():
            base, after = name.rsplit("_", 1)[0], _follows(name, have)
            start, to = place[name], goal[name]
            if base == "Toes" and "Ankle" + name[4:] in have:  # the foot keeps its shape
                start, to = place["Ankle" + name[4:]], goal["Ankle" + name[4:]]
            bone = _Bone(start, place.get(after), to, goal.get(after), size, name in SPINE)
            if base in ("Ankle", "Toes"):
                soles.setdefault(start[1], []).append((bone, to[1]))
            out[n] = (bone, target.joints[name][0])
        for name, n in have.items():
            # The last joint of an arm or finger turns with the one before it.
            base, side = name.rsplit("_", 1)
            if not out[n][0].way and name not in SPINE and base not in ("Ankle", "Toes", "Scapula"):
                before = "Elbow_" + side if base == "Wrist" else "Shoulder_" + side if base == "Elbow" else \
                    "%s%d_%s" % (base[:-1], int(base[-1]) - 1, side) if base[-1] in "23" else "Wrist_" + side
                if before in have:
                    out[n][0].turn = out[have[before]][0].turn
        if "Shoulder_L" in have and "Shoulder_R" in have:
            # The chest reaches as far as the arms. The belly goes half of the way.
            own, wanted = (abs(where["Shoulder_L"][0] - where["Shoulder_R"][0]) for where in (place, goal))
            wide = min(1.8, max(.8, wanted / (own * size))) if own * size > .01 else 1
            for name, factor in (("Chest_M", wide), ("Spine1_M", (1 + wide) / 2)):
                if name in have:
                    out[have[name]][0].wide = factor
        low = self.box[0]
        for start, bones in soles.items():
            for bone, height in bones:
                deep = (start - low) * size
                if deep > .01:
                    bone.sole = min(2.0, max(.4, height / deep))
        rest = out.get(have.get("Root_M")) or (_Bone(place[next(iter(have))], None, goal[next(iter(have))], None, size, True),
                                              target.joints[main][0])
        return self._others(out, rest)

    def _others(self, out, rest):
        """Joints without a match go with the nearest one above them."""
        known = dict(out)
        for n in range(len(self.places)):
            above = n
            while above >= 0 and above not in known:
                above = self.data["joints"][above]["parent"]
            out[n] = known[above] if above >= 0 else rest
        return out, rest

    def place_on(self, target, used, streams, start):
        """Fit the last vertices of a new mesh, which are ours, to a body of the game."""
        bones, rest = self._bones(target)
        spots, normals, weights, joints = streams[0], streams[2], bytearray(), bytearray()
        own_joints, own_weights = self.data["bones"], self.data["weights"]
        for n, v in enumerate(used):
            at = (start + n) * 12
            spot, normal = struct.unpack_from("<3f", spots, at), struct.unpack_from("<3f", normals, at)
            four = [(bones[own_joints[k]], own_weights[k]) for k in range(v * 4, v * 4 + 4) if own_weights[k] > 0] or [(rest, 1)]
            total, sums = sum(w for _, w in four), {}
            place, way, seen = [0, 0, 0], [0, 0, 0], {}
            for (bone, joint), weight in four:
                if id(bone) not in seen:
                    seen[id(bone)] = bone.spot(spot), bone.normal(normal)
                where, turn = seen[id(bone)]
                share = weight / total
                place = [p + c * share for p, c in zip(place, where)]
                way = [p + c * share for p, c in zip(way, turn)]
                sums[joint] = sums.get(joint, 0) + share
            struct.pack_into("<3f", spots, at, *place)
            struct.pack_into("<3f", normals, at, *looks._unit(way))
            four = list(sums.items()) + [(0, 0)] * (4 - len(sums))
            weights += struct.pack("<4e", *(w for _, w in four))
            joints += bytes(j for j, _ in four)
        streams[4][start * 8:] = weights
        streams[5][start * 4:] = joints


class Imported(looks.Source):
    """An imported model with one of its sets of pictures."""

    def __init__(self, data, textures):
        self.model = ImportedModel(data, list(textures))
        self.textures = {name: t for name, t in textures.items()}
        self.face_meshes = []
        self.pieces = [(n, 0, looks.BODY, n, self.model.indices[0][start:start + count])
                       for n, (_, _, _, count, start) in enumerate(self.model.draws)]
        self.small = 0
        self._find_bits()
        if len(self.bits) > 400:
            self.small = looks.SMALL
            self._find_bits()
        if len(self.bits) > 2000:
            raise AssetError("This model has too many loose pieces. Join them first.")
        self._regions()


# ---------------------------------------------------------------- the folder

class Library:
    """The folder d7cc_imports: a folder per model with model.json and its textures."""

    def __init__(self, folder, write):
        self.folder, self.write = folder, write

    def ids(self):
        if not self.folder.is_dir():
            return []
        return sorted(int(p.name) for p in self.folder.iterdir() if p.name.isdecimal() and (p / "model.json").is_file())

    def info(self, ident):
        """model.json. The shape stays packed until somebody needs it."""
        try:
            data = json.loads((self.folder / str(ident) / "model.json").read_text("utf-8"))
            if data["version"] != 1:
                raise ValueError
            return data
        except (OSError, ValueError, KeyError, TypeError):
            raise AssetError("An imported model is missing or damaged. Import it again.") from None

    def list(self):
        out = []
        for ident in self.ids():
            try:
                data = self.info(ident)
                out.append({"id": ident, "ref": "import%d" % ident, **{key: data[key] for key in (
                    "name", "map", "facing", "sets", "pieces", "clear", "points", "missing")},
                    "joints": [j["name"] for j in data["joints"]]})
            except (AssetError, KeyError):
                out.append({"id": ident, "ref": "import%d" % ident, "damaged": True, "name": "Damaged model"})
        return out

    def source(self, ident, number):
        data = self.info(ident)
        try:
            if not 0 <= number < len(data["sets"]):
                number = 0
            shape = data.pop("shape")
            count = data["points"]
            for key, kind, width in (("spots", "f", 3), ("normals", "f", 3), ("uvs", "f", 2), ("bones", "H", 4), ("weights", "f", 4)):
                data[key] = array(kind, base64.b64decode(shape[key]))
                if len(data[key]) != count * width:
                    raise ValueError
            data["triangles"] = [array("I", base64.b64decode(t)) for t in shape["triangles"]]
            if any(max(t) >= count for t in data["triangles"]) or max(data["bones"], default=0) > max(0, len(data["joints"]) - 1):
                raise ValueError
            textures = {}
            for n in range(len(data["triangles"])):
                name = "import%d_%d.nltx" % (ident, n)
                textures[name] = Texture((self.folder / str(ident) / ("%d_%d.nltx" % (number, n))).read_bytes())
            return Imported(data, textures)
        except (OSError,) + DAMAGE:
            raise AssetError("An imported model is missing or damaged. Import it again.") from None

    def add(self, name, made, slots, sets):
        """made: from importer.read. slots: from slots(). sets: [(name, [(width, height, mips, data, clear)])]."""
        ids = self.ids()
        if len(ids) >= MAX_IMPORTS:
            raise AssetError("There are %d imported models. Remove one first." % MAX_IMPORTS)
        ident = ids[-1] + 1 if ids else 1
        used = {n for n, w in zip(made["bones"], made["weights"]) if w > 0}
        joints, facing = match(made["joints"], used)
        pack = lambda kind, values: base64.b64encode(array(kind, values).tobytes()).decode("ascii")
        blobs = []
        for number, (_, textures) in enumerate(sets):
            for n, (width, height, mips, data, _) in enumerate(textures):
                blob = write_bc1(types.SimpleNamespace(width=width, height=height, mips=mips), data)
                if Texture(blob).data != data:
                    raise AssetError("A picture of this model could not be used.")
                blobs.append(("%d_%d.nltx" % (number, n), blob))
        data = {"version": 1, "name": name, "points": len(made["spots"]) // 3, "joints": made["joints"], "map": joints,
                "facing": facing, "sets": [s[0] for s in sets], "missing": sorted({s["missing"] for s in slots if s["missing"]}),
                "pieces": [], "clear": [],
                "shape": {**{key: pack(kind, made[key]) for key, kind in
                             (("spots", "f"), ("normals", "f"), ("uvs", "f"), ("bones", "H"), ("weights", "f"))},
                          "triangles": [pack("I", s["triangles"]) for s in slots]}}
        folder = self.folder / str(ident)
        try:
            for file, blob in blobs:
                self.write(folder / file, blob)
            self._save(ident, data)
            source = self.source(ident, 0)
            clear = {n for n, texture in enumerate(sets[0][1]) if texture[4]}
            solid = {source.bits[o][0] for piece, owners in zip(source.pieces, source.owners) if piece[3] not in clear for o in owners}
            data["pieces"] = [b[0] for b in source.bits if b[0] in solid] or [b[0] for b in source.bits]
            data["clear"] = [b[0] for b in source.bits if b[0] not in data["pieces"]]
            self._save(ident, data)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return ident

    def _save(self, ident, data):
        self.write(self.folder / str(ident) / "model.json", json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def change(self, ident, name, joints, facing):
        data = self.info(ident)
        amount = len(data["joints"])
        if not isinstance(joints, dict) or facing not in FACINGS or type(facing) is not int or not all(
                key in JOINTS + FINGERS and type(n) is int and 0 <= n < amount for key, n in joints.items()):
            raise AssetError("The joints of this model could not be read.")
        data.update(name=name, map=joints, facing=facing)
        self._save(ident, data)

    def remove(self, ident):
        self.info(ident)
        folder = self.folder / str(ident)
        for path in list(folder.iterdir()):
            if path.name == "model.json" or re.fullmatch(r"\d+_\d+\.nltx", path.name):
                path.unlink()
        for path in (folder, self.folder):
            try:
                path.rmdir()
            except OSError:
                pass  # holds something that is not ours, or other models


def slots(made):
    """The textures a model needs: materials that look the same share one.

    [{picture, mirror, color, missing, triangles, samples}]. samples: places in the texture that are seen.
    """
    out = {}
    for material, corners in zip(made["materials"], made["triangles"]):
        key = material["picture"], tuple(material["mirror"]), tuple(material["color"])
        slot = out.setdefault(key, {**{k: material[k] for k in ("picture", "mirror", "color")}, "missing": "",
                                    "triangles": [], "samples": []})
        slot["missing"] = slot["missing"] or material["missing"]
        slot["triangles"] += corners
    uvs = made["uvs"]
    for slot in out.values():
        some = slot["triangles"]
        step = max(1, len(some) // 3 // 400)
        for k in range(0, len(some), 3 * step):
            for shares in ((1 / 3, 1 / 3, 1 / 3), (.7, .15, .15), (.15, .7, .15), (.15, .15, .7)):
                spot = [sum(uvs[v * 2 + axis] * s for v, s in zip(some[k:k + 3], shares)) for axis in (0, 1)]
                slot["samples"].append([round(c - math.floor(c), 4) for c in spot])
    return list(out.values())
