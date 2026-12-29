"""Effects and props of skill scenes, for the preview only.

A scene is a model file next to its animation file. Unlike characters, most of its meshes
move with a node instead of joints, and its materials are see-through. The animation also has
  TRSA track 18  whether a node is shown, with everything below it
  SHDA           per material the changes of its transparency, texture offset and color
"""
import base64
import posixpath
import re
import struct
from array import array

from . import motion
from .archive import DAMAGE, AssetError, unpack
from .model import Model
from .texture import raw_levels

# What a shader does with the picture behind it
BLENDS = (("_ADD", "add"), ("_SUB", "sub"), ("_BLEND", "blend"), ("_ALPHA_TEST", "test"))
CHANGES = {"p_transparency": "clear", "p_uvOffset-0": "offset0", "p_uvOffset-1": "offset1",
           "p_surfaceColor-0": "color0", "p_surfaceColor-1": "color1", "p_surfaceColor-2": "color2"}
# Stand-ins for the ground and the sky of the battle map. The game hides or repaints them.
STAND_IN = re.compile(r"_000000_default_", re.I)
MAX_TEXTURE = 512
TARGET = re.compile(r"(?<=\|Target\d\d)\|ActTarget$")
STILL = {"frames": 1, "tracks": [], "keys": "", "shown": [], "showing": "", "faces": [], "strengths": ""}
FULL = (12, 4, 12, 4, 8, 4)  # position, color, normal, uv, weights, bones


def pack(data):
    return base64.b64encode(data).decode("ascii")


def _material(material):
    values, texture = {}, ""
    for kind, name, value in material["params"]:
        if kind == 10:
            texture = value.decode("utf-8", "replace").replace("\\", "/")
        else:
            values[name] = struct.unpack("<%df" % (len(value) // 4), value)
    technique = material["technique"].decode("ascii", "replace")
    first = lambda name, size: list(values[name]) if len(values.get(name, ())) == size else [float(size == 3)] * size
    return {"kind": next((kind for part, kind in BLENDS if part in technique), "opaque"),
            "bothSides": "DISABLE_FACE_CULLING" in technique, "outline": "WITH_OUTLINE" in technique,
            "clear": first(b"p_transparency", 1)[0], "offset": first(b"p_uvOffset", 2),
            "color": first(b"p_surfaceColor", 3), "glow": first(b"p_emissive", 1)[0], "changes": {}}, texture


def packed(textures):
    return [{"kind": kind, "levels": [[w, h, pack(d)] for w, h, d in levels]} for kind, levels in textures]


def read(assets, model_file, move_file, picture=None, nodes=()):
    """Everything the page needs to draw the effects of one scene.

    picture: the path of a picture to use instead of a stand-in or, if the model has only one, of that.
    nodes: [frame, path or name of a node, whether to show it] from the script.
    """
    try:
        return _read(assets, model_file.replace("\\", "/"), move_file, picture, nodes)
    except DAMAGE:
        raise AssetError("these effects have a layout the tool does not know") from None


def read_targets(assets, model_file, move_file, nodes=()):
    """Where a scene has its enemies.

    Every enemy follows a node "Target01|ActTarget". The node "SeqTarget" below it says what the
    enemy does: it stands while its place is 0, and shows its damage move while y is something else.
    """
    try:
        model = Model(unpack(assets.read(model_file.replace("\\", "/")))[1], scene=True)
        paths = motion.paths(model.nodes)
        found = {TARGET.sub("", path): n for n, path in enumerate(paths) if TARGET.search(path)}
        exact, keep, targets = {path: n for n, path in enumerate(paths)}, set(), []
        for path in sorted(found, key=lambda p: int(p[-2:])):
            place = found[path]
            sign = exact.get(paths[place] + "|SeqTarget", -1)
            targets.append((place, sign))
            for node in (place, sign):
                while node >= 0:
                    keep.add(node)
                    node = model.nodes[node][1]
        keep = sorted(keep)
        number = {node: n for n, node in enumerate(keep)}
        number[-1] = -1
        names = [paths[n] for n in keep]
        move = motion.read_move(unpack(assets.read(move_file))[1], names, [])
    except DAMAGE:
        raise AssetError("this scene has a layout the tool does not know") from None
    return {"skeleton": {"parents": [number[model.nodes[n][1]] for n in keep], "joints": [-1] * len(keep), "binds": "",
                         "rest": pack(b"".join(struct.pack("<14f", *model.nodes[n][3]) for n in keep)), "head": -1, "root": 0},
            "move": {key: move[key] for key in STILL}, "switches": _switches(nodes, names),
            "targets": [[number[place], number[sign]] for place, sign in targets]}


def _switches(nodes, paths):
    exact = {path: n for n, path in enumerate(paths)}
    loose = {path.rsplit("|", 1)[-1]: n for path, n in reversed(list(exact.items()))}
    found = ((frame, exact.get(path, loose.get(path)), shown) for frame, path, shown in nodes)
    return [[frame, node, shown] for frame, node, shown in found if node is not None]


def _read(assets, model_file, move_file, picture, nodes):
    model = Model(unpack(assets.read(model_file))[1], scene=True)
    move, changes, paths = STILL, {}, motion.paths(model.nodes)
    if move_file:
        data = unpack(assets.read(move_file))[1]
        move = motion.read_move(data, paths, [])
        changes = motion.read_changes(data, move["frames"])
    materials, textures, numbers, missing, kept = [], [], {}, set(), []
    used = {draw[2] for draw in model.draws}
    for number, raw in enumerate(model.materials):
        material, name = _material(raw)
        if picture and (len(used) == 1 or STAND_IN.search(name)):
            path, name = picture.replace("\\", "/").lower(), picture
        else:
            path = posixpath.normpath(posixpath.join(posixpath.dirname(model_file), name)).lower()
        ready = number in used and bool(name) and not STAND_IN.search(name)
        if ready and path not in numbers:
            numbers[path] = None
            try:
                textures.append(raw_levels(assets.read(path), MAX_TEXTURE))
                numbers[path] = len(textures) - 1
            except AssetError:
                missing.add(path)
        material["texture"] = numbers.get(path) if ready else None
        if material["texture"] is not None:
            for (owner, value), keys in changes.items():
                if owner == raw["name"] and value in CHANGES:
                    material["changes"][CHANGES[value]] = pack(keys)
        kept.append(material["texture"] is not None)
        materials.append(material)
    streams, indices, draws, first = [[] for _ in FULL], array("I"), [], 0
    for mesh, corners, (begin, amount) in zip(model.meshes, model.indices, model.mesh_draws):
        wanted = [d for d in model.draws[begin:begin + amount] if kept[d[2]]]
        if not wanted:
            continue
        for _, node, material, count, start in wanted:
            if not 0 <= node < len(model.nodes) or start + count > len(corners) or count % 3:
                raise AssetError("damaged effects")
            box = struct.unpack_from("<6f", mesh.info, 4)
            draws.append({"node": node, "material": material, "start": len(indices), "count": count,
                          "middle": [(box[k] + box[k + 3]) / 2 for k in range(3)],
                          "size": sum((box[k + 3] - box[k]) ** 2 for k in range(3)) ** .5 / 2})
            indices.extend([v + first for v in corners[start:start + count]])
        for n, (out, size) in enumerate(zip(streams, FULL)):
            out.append(mesh.streams[n] or (b"\xff" if n == 1 else b"\0") * (size * mesh.count))
        first += mesh.count
    streams = [b"".join(parts) for parts in streams]
    if not any(streams[4]):
        streams[4] = streams[5] = b""
    skeleton = {"parents": [n[1] for n in model.nodes], "joints": [n[2] for n in model.nodes],
                "rest": pack(b"".join(struct.pack("<14f", *n[3]) for n in model.nodes)),
                "binds": pack(b"".join(struct.pack("<16f", *m) for m in model.binds)), "head": -1, "root": 0}
    names = ("positions", "colors", "normals", "uvs", "weights", "bones")
    return {**dict(zip(names, map(pack, streams))), "indices": pack(indices.tobytes()), "draws": draws,
            "materials": materials, "skeleton": skeleton, "missing": len(missing), "switches": _switches(nodes, paths),
            "move": {key: move[key] for key in ("frames", "tracks", "keys", "shown", "showing", "faces", "strengths")},
            "textures": packed(textures)}
